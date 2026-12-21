"""Trade-journal: MT5 melder hver posisjon (WZ_TradeJournal.mq5), Telegram ber om journal med en gang.

Flyt per lukket trade (alt med knapper, under 30 sek):
  Fulgte planen? -> Setup -> Følelse -> Karakter 1-5 -> (valgfritt) tekst / talemelding / skjermbilde

Påminnelser: 15 min og 1 time etter varselet. Tapere mases videre hvert JOURNAL_LOSER_REPEAT_MIN
til de er journalført, og kan ikke hoppes over. Kl. JOURNAL_LIST_TIME (22:00) kommer en liste over alt
som mangler. Ingen varsler lørdag/søndag eller i stilletiden (JOURNAL_QUIET), bortsett fra ukesrapporten
søndag kl. JOURNAL_WEEKLY_TIME. Alle tider er Europe/Oslo.
"""
import asyncio
import html
import logging
import os
import re
import secrets
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import update

from app import config, registry
from app.db import SessionLocal, cas_setting, get_setting, set_setting
from app.models import JournalEntry, JournalTrade

log = logging.getLogger("smt-bot")
OSLO = ZoneInfo("Europe/Oslo")
_tasks: set = set()


def _env(name: str, default: str) -> str:
    return (os.getenv(name) or default).strip()


def journal_key() -> str:
    return _env("JOURNAL_KEY", "")


def setups() -> list[str]:
    return [s.strip() for s in _env("JOURNAL_SETUPS", "SMT,NY-OD,Manuell,Annet").split(",") if s.strip()]


EMOTIONS = {"calm": "😌 Rolig", "fomo": "😱 FOMO", "revenge": "😤 Hevn", "fear": "😨 Redd", "greed": "🤑 Grådig"}
REMINDER_GAPS_MIN = (15, 45)  # 15 min etter varselet, og 1 time etter varselet (15 + 45)


def loser_repeat() -> timedelta:
    return timedelta(minutes=int(_env("JOURNAL_LOSER_REPEAT_MIN", "120")))


def _hhmm(s: str) -> time | None:
    try:
        h, m = (int(x) for x in s.split(":"))
        return time(h, m)
    except ValueError:
        return None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def weekend(now: datetime) -> bool:
    return now.astimezone(OSLO).weekday() >= 5


def quiet_hours(now: datetime) -> bool:
    """Stilletid, f.eks. «23:00-07:00» (norsk tid). Tom = ingen."""
    spec = _env("JOURNAL_QUIET", "23:00-07:00")
    if "-" not in spec:
        return False
    a, b = (_hhmm(x) for x in spec.split("-", 1))
    if not a or not b:
        return False
    t = now.astimezone(OSLO).time()
    return (a <= t < b) if a < b else (t >= a or t < b)


def may_notify(now: datetime | None = None) -> bool:
    now = now or now_utc()
    return not weekend(now) and not quiet_hours(now)


# ---------------- mottak fra MT5 ----------------

def check_key(key: str | None) -> registry.Account | bool:
    """JOURNAL_KEY (felles for alle terminaler) eller en konto sin EA-nøkkel. Returnerer kontoen
    hvis en EA-nøkkel ble brukt, True for JOURNAL_KEY, False ellers."""
    key = (key or "").replace(" ", "+").strip()
    if not key:
        return False
    jk = journal_key()
    if jk and secrets.compare_digest(key, jk):
        return True
    acc = registry.get().account_for_key(key)
    return acc or False


def _f(v) -> float | None:
    try:
        x = float(v)
        return x if x == x else None  # NaN
    except (TypeError, ValueError):
        return None


def _ts(v) -> datetime | None:
    x = _f(v)
    return datetime.fromtimestamp(x, tz=timezone.utc) if x and x > 0 else None


def _account_for_login(login: str) -> registry.Account | None:
    for acc in registry.get().accounts.values():
        if acc.login and str(acc.login) == login:
            return acc
    return None


def _strategy_name(magic: int | None, account_id: str | None) -> str | None:
    if not magic:
        return None
    hits = [s for s in registry.get().strategies.values() if s.magic == magic]
    hit = next((s for s in hits if s.account_id == account_id), hits[0] if hits else None)
    return hit.name if hit else None


def ingest(data: dict, acc: registry.Account | None = None) -> tuple[JournalTrade, bool]:
    """Lagre open/close fra EA-en. Returnerer (trade, nylig_lukket). Samme melding to ganger
    (ny sending etter nettfeil, eller historikk ved EA-start) gir ingen ny trade og intet nytt varsel."""
    event = str(data.get("event") or "").lower()
    if event not in ("open", "close"):
        raise ValueError("event må være open eller close")
    login = str(data.get("login") or "").strip()
    pos = str(data.get("position") or "").strip()
    if not login or not pos:
        raise ValueError("login og position mangler")
    acc = acc or _account_for_login(login)
    magic = int(_f(data.get("magic")) or 0)
    with SessionLocal() as s:
        t = s.query(JournalTrade).filter_by(login=login, position_id=pos).one_or_none()
        if t is None:
            t = JournalTrade(login=login, position_id=pos, status="open", journal_status="none", reminders_sent=0)
            s.add(t)
        t.account_id = acc.id if acc else t.account_id
        t.account_name = (acc.name if acc else None) or t.account_name or str(data.get("server") or "")[:64] or None
        t.server = str(data.get("server") or t.server or "")[:64] or None
        for col, key in (("symbol", "symbol"), ("comment", "comment")):
            if data.get(key):
                setattr(t, col, str(data[key])[:64 if col == "comment" else 32])
        side = str(data.get("side") or "").upper()
        if side in ("BUY", "SELL"):
            t.side = side
        for col, key in (("volume", "volume"), ("entry_price", "entry"), ("sl", "sl"), ("tp", "tp")):
            v = _f(data.get(key))
            if v is not None and (v != 0 or col == "volume"):
                setattr(t, col, v)
        t.magic = magic
        t.source = "EA" if magic else "MANUAL"
        t.strategy_name = _strategy_name(magic, t.account_id)
        t.opened_at = _ts(data.get("open_time")) or t.opened_at or now_utc()
        newly_closed = False
        if event == "close":
            t.exit_price = _f(data.get("exit")) or t.exit_price
            t.commission = _f(data.get("commission")) or 0.0
            t.swap = _f(data.get("swap")) or 0.0
            gross = _f(data.get("profit")) or 0.0
            t.profit = round(gross + t.commission + t.swap, 2)
            t.close_reason = str(data.get("reason") or "")[:16].upper() or None
            t.closed_at = _ts(data.get("close_time")) or now_utc()
            if t.status != "closed":
                newly_closed = True
                t.status = "closed"
                t.journal_status = "pending"
        t.raw = {k: (str(v)[:80] if not isinstance(v, (int, float)) else v) for k, v in data.items()}
        s.commit()
        if s.get(JournalEntry, t.id) is None:
            s.add(JournalEntry(trade_id=t.id))
            s.commit()
        s.refresh(t)
    return t, newly_closed


# ---------------- tekst ----------------

def _local(dt: datetime | None, fmt: str = "%H:%M") -> str:
    return aware(dt).astimezone(OSLO).strftime(fmt) if dt else "-"


def _when(dt: datetime | None, now: datetime | None = None) -> str:
    if not dt:
        return "-"
    now = now or now_utc()
    same_day = aware(dt).astimezone(OSLO).date() == now.astimezone(OSLO).date()
    return _local(dt, "%H:%M" if same_day else "%d.%m %H:%M")


def _px(p) -> str:
    if not isinstance(p, (int, float)) or p == 0:
        return "-"
    return f"{p:,.2f}".replace(",", " ")


def _usd(v) -> str:
    if not isinstance(v, (int, float)):
        return "-"
    return f"{v:+,.2f} $".replace(",", " ")


def is_loser(t: JournalTrade) -> bool:
    return (t.profit or 0) < 0


def _source(t: JournalTrade) -> str:
    if t.source == "EA":
        return f"🤖 EA: {html.escape(t.strategy_name)}" if t.strategy_name else f"🤖 EA (magic {t.magic})"
    return "✋ Manuell"


REASONS = {"SL": "SL", "TP": "TP", "MANUAL": "manuelt", "SO": "stop out", "EA": "EA"}


def trade_card(t: JournalTrade) -> str:
    if t.status != "closed":
        head = "⚪ ÅPEN"
    elif is_loser(t):
        head = "🔴 TAP"
    elif (t.profit or 0) > 0:
        head = "🟢 GEVINST"
    else:
        head = "⚪ BREAKEVEN"
    acc = html.escape(t.account_name or "") or "Konto"
    mins = ""
    if t.opened_at and t.closed_at:
        m = int((aware(t.closed_at) - aware(t.opened_at)).total_seconds() // 60)
        mins = f" ({m} min)" if m < 600 else f" ({m // 60} t)"
    lines = [
        f"<b>{head} · Trade J{t.id}</b>",
        f"{acc} ({html.escape(t.login)})",
        f"<b>{html.escape(t.symbol or '?')} {t.side or ''}</b> {t.volume or 0:g} lot · {_source(t)}",
        f"Entry {_px(t.entry_price)} → Exit {_px(t.exit_price)}",
        f"SL {_px(t.sl)} · TP {_px(t.tp)}",
    ]
    if t.status == "closed":
        why = REASONS.get(t.close_reason or "", "")
        lines.append(f"P/L: <b>{_usd(t.profit)}</b>" + (f" · lukket {why}" if why else ""))
    lines.append(f"Åpnet {_when(t.opened_at)} · Lukket {_when(t.closed_at)}{mins}")
    return "\n".join(lines)


def _answers(e: JournalEntry) -> list[str]:
    out = []
    if e.followed_plan is not None:
        out.append(f"Plan: {'✅ Ja' if e.followed_plan else '❌ Nei'}")
    if e.setup:
        out.append(f"Setup: {html.escape(e.setup)}")
    if e.emotion:
        out.append(f"Følelse: {EMOTIONS.get(e.emotion, e.emotion)}")
    if e.grade:
        out.append(f"Utførelse: {'⭐' * e.grade} ({e.grade}/5)")
    if e.note:
        out.append(f"📝 {html.escape(e.note[:300])}")
    extra = []
    if e.voice_file_ids:
        extra.append(f"🎤 {len(e.voice_file_ids)}")
    if e.photo_file_ids:
        extra.append(f"📷 {len(e.photo_file_ids)}")
    if extra:
        out.append(" · ".join(extra))
    return out


def setup_options(t: JournalTrade) -> list[str]:
    opts = setups()
    if t.strategy_name and t.strategy_name not in opts:
        opts = [t.strategy_name] + opts
    return opts


def _rows(buttons: list[dict], per: int) -> list[list[dict]]:
    return [buttons[i:i + per] for i in range(0, len(buttons), per)]


def step(e: JournalEntry) -> str:
    if e.followed_plan is None:
        return "plan"
    if not e.setup:
        return "setup"
    if not e.emotion:
        return "emotion"
    if not e.grade:
        return "grade"
    return "extra"


def view(t: JournalTrade, e: JournalEntry, prefix: str = "") -> tuple[str, dict | None]:
    """Teksten og knappene for neste steg i journalen."""
    cb = f"jr:{t.id}:"
    parts = ([prefix, ""] if prefix else []) + [trade_card(t)]
    ans = _answers(e)
    if ans:
        parts += ["", *ans]
    if t.journal_status == "skipped":
        parts += ["", "<i>⏭ Hoppet over</i>"]
        return "\n".join(parts), {"inline_keyboard": [[{"text": "📝 Journalfør likevel", "callback_data": cb + "edit"}]]}
    st = step(e)
    if st == "plan":
        q = "<b>Fulgte du planen?</b>"
        kb = [[{"text": "✅ Ja", "callback_data": cb + "p:1"}, {"text": "❌ Nei", "callback_data": cb + "p:0"}]]
        if not is_loser(t):
            kb.append([{"text": "⏭ Hopp over", "callback_data": cb + "skip"}])
    elif st == "setup":
        q = "<b>Setup?</b>"
        kb = _rows([{"text": s, "callback_data": f"{cb}s:{i}"} for i, s in enumerate(setup_options(t))], 3)
    elif st == "emotion":
        q = "<b>Følelse?</b>"
        kb = _rows([{"text": v, "callback_data": f"{cb}e:{k}"} for k, v in EMOTIONS.items()], 3)
    elif st == "grade":
        q = "<b>Karakter på utførelsen (1–5)?</b>"
        kb = [[{"text": str(i), "callback_data": f"{cb}g:{i}"} for i in range(1, 6)]]
    else:
        q = ("✅ <b>Journalført.</b>\nValgfritt: send tekst, 🎤 talemelding eller 📷 skjermbilde nå "
             f"(eller svar på denne meldingen senere).")
        kb = [[{"text": "✔️ Ferdig", "callback_data": cb + "done"}, {"text": "✏️ Endre", "callback_data": cb + "edit"}]]
    parts += ["", q]
    return "\n".join(parts), {"inline_keyboard": kb}


# ---------------- Telegram ----------------

def _tg():
    from app import telegram_bot
    return telegram_bot


async def _send_card(t: JournalTrade, prefix: str = "") -> int | None:
    tg = _tg()
    with SessionLocal() as s:
        e = s.get(JournalEntry, t.id) or JournalEntry(trade_id=t.id)
    text, kb = view(t, e, prefix)
    extra = {"reply_markup": kb} if kb else {}
    res = await tg.send(text, parse_mode="HTML", **extra)
    mid = ((res or {}).get("result") or {}).get("message_id")
    if mid:
        with SessionLocal() as s:
            s.execute(update(JournalTrade).where(JournalTrade.id == t.id).values(alert_message_id=mid))
            s.commit()
        set_setting("journal_note_target", f"{t.id}|{(now_utc() + timedelta(minutes=30)).isoformat()}")
    return mid


async def alert_closed(trade_id: int, now: datetime | None = None) -> bool:
    """Første varsel om en lukket trade. Bare én prosess vinner (last_reminder_at settes atomisk)."""
    now = now or now_utc()
    if not may_notify(now):
        return False
    with SessionLocal() as s:
        res = s.execute(update(JournalTrade)
                        .where(JournalTrade.id == trade_id, JournalTrade.journal_status == "pending",
                               JournalTrade.last_reminder_at.is_(None))
                        .values(last_reminder_at=now, reminders_sent=0))
        s.commit()
        if res.rowcount != 1:
            return False
        t = s.get(JournalTrade, trade_id)
    await _send_card(t)
    return True


def _due(t: JournalTrade, now: datetime) -> bool:
    last = aware(t.last_reminder_at)
    if last is None:
        return False
    n = t.reminders_sent or 0
    if n < len(REMINDER_GAPS_MIN):
        return now - last >= timedelta(minutes=REMINDER_GAPS_MIN[n])
    return is_loser(t) and now - last >= loser_repeat()


async def run_reminders(now: datetime | None = None) -> int:
    """Første varsel for trades som ikke fikk det (helg/stilletid), og påminnelser som har forfalt."""
    now = now or now_utc()
    if not may_notify(now):
        return 0
    with SessionLocal() as s:
        rows = s.query(JournalTrade).filter(JournalTrade.journal_status == "pending").order_by(JournalTrade.id).all()
    sent = 0
    for t in rows:
        if t.last_reminder_at is None:
            sent += await alert_closed(t.id, now)
            continue
        if not _due(t, now):
            continue
        n = t.reminders_sent or 0
        with SessionLocal() as s:
            res = s.execute(update(JournalTrade)
                            .where(JournalTrade.id == t.id, JournalTrade.reminders_sent == n,
                                   JournalTrade.journal_status == "pending")
                            .values(reminders_sent=n + 1, last_reminder_at=now))
            s.commit()
        if res.rowcount != 1:
            continue
        if is_loser(t) and n >= 1:
            prefix = f"🔴 <b>Taperen er fortsatt ikke journalført</b> (påminnelse {n + 1})"
        else:
            prefix = f"⏰ <b>Påminnelse {n + 1}: journal mangler</b>"
        await _send_card(t, prefix)
        sent += 1
    return sent


def missing_text(now: datetime | None = None) -> tuple[str, dict | None]:
    now = now or now_utc()
    with SessionLocal() as s:
        rows = (s.query(JournalTrade).filter(JournalTrade.journal_status == "pending")
                .order_by(JournalTrade.closed_at).all())
    if not rows:
        return "✅ <b>Alle trades er journalført.</b>", None
    lines = [f"📋 <b>{len(rows)} trade(s) mangler journal</b>", ""]
    kb = []
    for t in rows:
        icon = "🔴" if is_loser(t) else "🟢" if (t.profit or 0) > 0 else "⚪"
        lines.append(f"{icon} J{t.id} · {_local(t.closed_at, '%d.%m %H:%M')} · {html.escape(t.symbol or '?')} "
                     f"{t.side or ''} · <b>{_usd(t.profit)}</b> · {'EA' if t.source == 'EA' else 'manuell'}")
        if len(kb) < 20:
            kb.append({"text": f"📝 J{t.id}", "callback_data": f"jr:{t.id}:open"})
    if any(is_loser(t) for t in rows):
        lines += ["", "<i>Tapere kan ikke hoppes over.</i>"]
    return "\n".join(lines), {"inline_keyboard": _rows(kb, 4)}


def _closed_between(start: datetime, end: datetime) -> list[tuple[JournalTrade, JournalEntry]]:
    with SessionLocal() as s:
        rows = (s.query(JournalTrade).filter(JournalTrade.status == "closed", JournalTrade.closed_at >= start,
                                             JournalTrade.closed_at < end)
                .order_by(JournalTrade.closed_at).all())
        return [(t, s.get(JournalEntry, t.id) or JournalEntry(trade_id=t.id)) for t in rows]


def _day_bounds(day) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), OSLO)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def today_text(now: datetime | None = None) -> tuple[str, dict | None]:
    """/journal: dagens trades (norsk dato) med journal."""
    now = now or now_utc()
    day = now.astimezone(OSLO).date()
    rows = _closed_between(*_day_bounds(day))
    if not rows:
        return f"📓 <b>Journal {day:%d.%m.%Y}</b>\n\nIngen lukkede trades i dag.", None
    pnl = sum(t.profit or 0 for t, _ in rows)
    done = sum(t.journal_status == "done" for t, _ in rows)
    lines = [f"📓 <b>Journal {day:%d.%m.%Y}</b>",
             f"{len(rows)} trades · <b>{_usd(pnl)}</b> · journalført {done}/{len(rows)}", ""]
    kb = []
    for t, e in rows:
        st = {"done": "✅", "skipped": "⏭", "pending": "⏳"}.get(t.journal_status, "·")
        lines.append(f"{st} <b>J{t.id}</b> {_local(t.closed_at)} {html.escape(t.symbol or '?')} {t.side or ''} "
                     f"{t.volume or 0:g} · <b>{_usd(t.profit)}</b> · {'EA' if t.source == 'EA' else 'manuell'}")
        ans = _answers(e)
        if ans:
            lines.append("    " + " · ".join(ans))
        if t.journal_status == "pending":
            kb.append({"text": f"📝 J{t.id}", "callback_data": f"jr:{t.id}:open"})
        lines.append("")
    return "\n".join(lines).rstrip(), ({"inline_keyboard": _rows(kb, 4)} if kb else None)


def _group(rows, key) -> list[tuple[str, int, int, float]]:
    out: dict[str, list] = {}
    for t, e in rows:
        k = key(t, e)
        if k is None:
            continue
        g = out.setdefault(k, [0, 0, 0.0])
        g[0] += 1
        g[1] += (t.profit or 0) > 0
        g[2] += t.profit or 0
    return sorted(((k, n, w, p) for k, (n, w, p) in out.items()), key=lambda r: r[3])


def _wr(n: int, w: int) -> str:
    return f"{100 * w / n:.0f} %" if n else "-"


def weekly_text(now: datetime | None = None, days: int = 7) -> str:
    now = now or now_utc()
    end_day = now.astimezone(OSLO).date()
    start = _day_bounds(end_day - timedelta(days=days - 1))[0]
    end = _day_bounds(end_day)[1]
    rows = _closed_between(start, end)
    head = f"📊 <b>UKESRAPPORT</b> {(end_day - timedelta(days=days - 1)):%d.%m}–{end_day:%d.%m.%Y}"
    if not rows:
        return head + "\n\nIngen lukkede trades denne uka."
    n = len(rows)
    wins = sum((t.profit or 0) > 0 for t, _ in rows)
    pnl = sum(t.profit or 0 for t, _ in rows)
    done = sum(t.journal_status == "done" for t, _ in rows)
    lines = [head, "", f"{n} trades · vinn-rate {_wr(n, wins)} · <b>{_usd(pnl)}</b>",
             f"Journalført: {done}/{n}" + (f" · <b>{n - done} mangler</b>" if done < n else " ✅"), ""]

    lines.append("<b>Fulgte planen?</b>")
    for k, cnt, w, p in sorted(_group(rows, lambda t, e: None if e.followed_plan is None else
                                       ("✅ Ja" if e.followed_plan else "❌ Nei")), key=lambda r: r[0], reverse=True):
        lines.append(f"  {k}: {cnt} trades · vinn-rate {_wr(cnt, w)} · {_usd(p)}")
    lines.append("")

    lines.append("<b>P/L per følelse</b>")
    for k, cnt, w, p in _group(rows, lambda t, e: EMOTIONS.get(e.emotion, e.emotion) if e.emotion else None):
        lines.append(f"  {k}: {cnt} · {_wr(cnt, w)} · {_usd(p)}")
    lines.append("")

    lines.append("<b>P/L per setup</b>")
    for k, cnt, w, p in _group(rows, lambda t, e: e.setup):
        lines.append(f"  {html.escape(k)}: {cnt} · {_wr(cnt, w)} · {_usd(p)}")
    lines.append("")

    lines.append("<b>EA vs manuell</b>")
    for k, cnt, w, p in _group(rows, lambda t, e: "🤖 EA" if t.source == "EA" else "✋ Manuell"):
        lines.append(f"  {k}: {cnt} · {_wr(cnt, w)} · {_usd(p)}")
    grades = [e.grade for _, e in rows if e.grade]
    if grades:
        lines += ["", f"Snittkarakter utførelse: {sum(grades) / len(grades):.1f}/5"]

    worst = sorted((r for r in rows if (r[0].profit or 0) < 0), key=lambda r: r[0].profit or 0)[:3]
    if worst:
        lines += ["", "<b>Verste trades</b>"]
        for t, e in worst:
            lines.append(f"🔴 J{t.id} {_local(t.closed_at, '%d.%m %H:%M')} {html.escape(t.symbol or '?')} "
                         f"{t.side or ''} · <b>{_usd(t.profit)}</b>")
            ans = _answers(e)
            lines.append("    " + (" · ".join(ans) if ans else "<i>ikke journalført</i>"))
    return "\n".join(lines)


# ---------------- knapper og notater ----------------

async def handle_callback(cq: dict) -> None:
    tg = _tg()
    chat_id = str(cq["message"]["chat"]["id"])
    mid = cq["message"]["message_id"]
    try:
        _, tid, rest = cq.get("data", "").split(":", 2)
        trade_id = int(tid)
    except ValueError:
        return
    action, _, val = rest.partition(":")
    toast = ""
    with SessionLocal() as s:
        t = s.get(JournalTrade, trade_id)
        if not t:
            await tg.call("answerCallbackQuery", callback_query_id=cq["id"], text="Fant ikke traden")
            return
        e = s.get(JournalEntry, trade_id)
        if e is None:
            e = JournalEntry(trade_id=trade_id)
            s.add(e)
        if action == "open":
            s.commit()
            await tg.call("answerCallbackQuery", callback_query_id=cq["id"])
            await _send_card(t)
            return
        if action == "skip":
            if is_loser(t):
                await tg.call("answerCallbackQuery", callback_query_id=cq["id"], show_alert=True,
                              text="Tapere kan ikke hoppes over. Ta de 30 sekundene.")
                return
            t.journal_status = "skipped"
            toast = "Hoppet over"
        elif action == "edit":
            e.followed_plan, e.setup, e.emotion, e.grade, e.completed_at = None, None, None, None, None
            t.journal_status = "pending" if t.status == "closed" else t.journal_status
        elif action == "p":
            e.followed_plan = val == "1"
        elif action == "s":
            opts = setup_options(t)
            if val.isdigit() and int(val) < len(opts):
                e.setup = opts[int(val)]
        elif action == "e":
            if val in EMOTIONS:
                e.emotion = val
        elif action == "g":
            if val in {"1", "2", "3", "4", "5"}:
                e.grade = int(val)
        elif action == "done":
            pass
        if step(e) == "extra" and t.journal_status != "done" and action not in ("skip",):
            t.journal_status = "done"
            e.completed_at = now_utc()
            toast = "Journalført ✅"
        s.commit()
        s.refresh(t)
        s.refresh(e)
        if action == "done":
            text, _ = view(t, e)
            text = text.rsplit("\n\n", 1)[0]
            kb = None
        else:
            text, kb = view(t, e)
            if step(e) == "extra" and t.journal_status == "done":
                set_setting("journal_note_target", f"{t.id}|{(now_utc() + timedelta(minutes=15)).isoformat()}")
    await tg.call("answerCallbackQuery", callback_query_id=cq["id"], **({"text": toast} if toast else {}))
    extra = {"reply_markup": kb} if kb else {}
    await tg.call("editMessageText", chat_id=chat_id, message_id=mid, text=text, parse_mode="HTML", **extra)


_REF = re.compile(r"Trade J(\d+)")


def _note_target(msg: dict) -> int | None:
    """Hvilken trade et notat hører til: svar på en journalmelding, ellers siste trade som ble
    journalført (innen 15-30 min)."""
    reply = msg.get("reply_to_message") or {}
    m = _REF.search(reply.get("text") or reply.get("caption") or "")
    if m:
        return int(m.group(1))
    raw = get_setting("journal_note_target") or ""
    if "|" in raw:
        tid, until = raw.split("|", 1)
        try:
            if tid.isdigit() and now_utc() < datetime.fromisoformat(until):
                return int(tid)
        except ValueError:
            pass
    return None


async def handle_note(msg: dict) -> bool:
    """Tekst, talemelding eller bilde fra eieren som ikke er en kommando. True hvis brukt i journalen."""
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text.startswith("/"):
        return False
    voice = (msg.get("voice") or msg.get("audio") or msg.get("video_note") or {}).get("file_id")
    photo = msg["photo"][-1]["file_id"] if msg.get("photo") else None
    doc = msg.get("document") or {}
    if not photo and str(doc.get("mime_type", "")).startswith("image/"):
        photo = doc.get("file_id")
    if not (text or voice or photo):
        return False
    tid = _note_target(msg)
    if tid is None:
        return False
    with SessionLocal() as s:
        t = s.get(JournalTrade, tid)
        if not t:
            return False
        e = s.get(JournalEntry, tid)
        if e is None:
            e = JournalEntry(trade_id=tid)
            s.add(e)
        got = []
        if text:
            e.note = (e.note + "\n" + text) if e.note else text
            got.append("📝 notat")
        if voice:
            e.voice_file_ids = list(e.voice_file_ids or []) + [voice]
            got.append("🎤 talemelding")
        if photo:
            e.photo_file_ids = list(e.photo_file_ids or []) + [photo]
            got.append("📷 skjermbilde")
        s.commit()
    set_setting("journal_note_target", f"{tid}|{(now_utc() + timedelta(minutes=15)).isoformat()}")
    tg = _tg()
    await tg.call("sendMessage", chat_id=str(msg["chat"]["id"]), reply_to_message_id=msg.get("message_id"),
                  text=f"Lagret {' + '.join(got)} på Trade J{tid} ✅")
    return True


async def show_trade(chat_id: str, arg: str) -> None:
    """/journal J12: alt om én trade, med bilder og talemeldinger."""
    tg = _tg()
    tid = int(arg.lstrip("jJ#")) if arg.lstrip("jJ#").isdigit() else None
    with SessionLocal() as s:
        t = s.get(JournalTrade, tid) if tid else None
        e = s.get(JournalEntry, tid) if t else None
    if not t:
        await tg.call("sendMessage", chat_id=chat_id, text="Fant ikke traden. Skriv f.eks. /journal J12")
        return
    e = e or JournalEntry(trade_id=t.id)
    text, kb = view(t, e)
    await tg.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", **({"reply_markup": kb} if kb else {}))
    for fid in e.photo_file_ids or []:
        await tg.call("sendPhoto", chat_id=chat_id, photo=fid, caption=f"Trade J{t.id}")
    for fid in e.voice_file_ids or []:
        await tg.call("sendVoice", chat_id=chat_id, voice=fid, caption=f"Trade J{t.id}")


async def command(chat_id: str, parts: list[str]) -> None:
    tg = _tg()
    arg = parts[1].lower() if len(parts) > 1 else ""
    if arg in ("uke", "week"):
        await tg.call("sendMessage", chat_id=chat_id, text=weekly_text()[:4000], parse_mode="HTML")
    elif arg in ("mangler", "missing"):
        text, kb = missing_text()
        await tg.call("sendMessage", chat_id=chat_id, text=text[:4000], parse_mode="HTML", **({"reply_markup": kb} if kb else {}))
    elif arg:
        await show_trade(chat_id, arg)
    else:
        text, kb = today_text()
        await tg.call("sendMessage", chat_id=chat_id, text=text[:4000], parse_mode="HTML", **({"reply_markup": kb} if kb else {}))


# ---------------- planlagte jobber ----------------

async def tick(now: datetime | None = None) -> None:
    """Kjøres hvert 30. sek: påminnelser, 22:00-liste (man-fre) og ukesrapport (søndag)."""
    now = now or now_utc()
    tg = _tg()
    local = now.astimezone(OSLO)
    await run_reminders(now)
    lt = _hhmm(_env("JOURNAL_LIST_TIME", "22:00"))
    if lt and local.weekday() < 5 and local.time() >= lt and not quiet_hours(now):
        key = f"journal_list:{local.date().isoformat()}"
        if cas_setting(key, None, "1"):
            text, kb = missing_text(now)
            if kb:  # ingenting mangler: ingen melding
                await tg.send(text[:4000], parse_mode="HTML", reply_markup=kb)
    wt = _hhmm(_env("JOURNAL_WEEKLY_TIME", "18:00"))
    if wt and local.weekday() == 6 and local.time() >= wt:
        key = f"journal_week:{local.date().isoformat()}"
        if cas_setting(key, None, "1"):
            await tg.send(weekly_text(now)[:4000], parse_mode="HTML")


async def loop() -> None:
    while True:
        try:
            await tick()
        except Exception:
            log.exception("Journal-jobb feilet")
        await asyncio.sleep(30)


def schedule_alert(trade_id: int) -> None:
    task = asyncio.create_task(alert_closed(trade_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
