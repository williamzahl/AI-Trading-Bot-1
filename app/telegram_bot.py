"""Telegram: varsler per strategi/konto, kommandoer og dagsrapport.

Alle meldinger om en trade er merket [Strategi · Konto].
"""
import asyncio
import hashlib
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from app import config, executor, guards, lifecycle, registry
from app.db import SessionLocal, get_setting, set_setting
from app.models import AccountState, EAState, Signal

log = logging.getLogger("smt-bot")
_tasks: set = set()  # holder bakgrunnsjobber i live

API = "https://api.telegram.org/bot{token}/{method}"
WEBHOOK_PATH = "/telegram/webhook"
OSLO = ZoneInfo(config.TIMEZONE)

HELP = ("Kommandoer:\n"
        "/status – alle kontoer og strategier\n"
        "/status <id> – én konto eller strategi\n"
        "/pnl – resultat i dag, 7 og 30 dager\n"
        "/strategier – alle strategier med aktiv risikokontroll\n"
        "/stats – kort statistikk per strategi (én melding)\n"
        "/accounts – alle kontoer noen gang, også fjernede og ferdige\n"
        "/trades [konto|strategi] [side] – alle handler noen gang, nyeste først\n"
        "/konto [konto] – bare kontoene: type, status og mål\n"
        "/handler [strategi|konto] – siste lukkede handler: utfall (TP/SL/tSL/MC/EA), P/L og R\n"
        "/handel <nr> – alt om én handel\n"
        "/varsler – velg hvilke varsler du får\n"
        "/rett <nr> <mc|tp|sl|ea> [beløp] – rett utfall (og P/L) på en handel som står med «?»\n"
        "/new ftmoFT | ftmoCP1 | ftmoCP2 | ftmoF – ny FTMO-konto (logg så MT5 inn på den)\n"
        "/avslutt <konto> <bestått|strøket|avsluttet> – avslutt perioden manuelt\n"
        "/siste [strategi] – siste signaler\n"
        "/pause <strategi|konto|alle> – stopp nye ordre\n"
        "/resume <strategi|konto|alle> – start igjen (opphever også kontostopp)\n"
        "/lukk <konto> ja – lukk alle posisjoner på kontoen\n"
        "/nullstill <konto> – start dagens tall og stopp på nytt (ny konto eller endret strategi)\n"
        "/nystart <konto> – start kontoen helt på nytt fra i dag (resultat, mål og /stats fra nå)\n"
        "/innskudd <konto> <beløp> – innskudd (minus = uttak), teller ikke som gevinst\n"
        "/nyod [dager] – NY-OD-monitor: åpningsrange og brudd før og etter 23/5-handelen (7.12.2026)")


# Kommandomenyen i Telegram («/»-knappen)
COMMANDS = [
    {"command": "status", "description": "Alle kontoer og strategier nå"},
    {"command": "stats", "description": "Statistikk per strategi"},
    {"command": "accounts", "description": "Alle kontoer noen gang, også fjernede"},
    {"command": "trades", "description": "Alle handler noen gang"},
    {"command": "pnl", "description": "Resultat i dag, 7 og 30 dager"},
    {"command": "handler", "description": "Siste lukkede handler"},
    {"command": "konto", "description": "Aktive kontoer: type, status og mål"},
    {"command": "strategier", "description": "Strategier og risikokontroll"},
    {"command": "nyod", "description": "NY-OD: åpningsrange og brudd før/etter 7.12"},
    {"command": "varsler", "description": "Velg hvilke varsler du får"},
    {"command": "hjelp", "description": "Alle kommandoer"},
]


def enabled() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN)


def webhook_secret() -> str:
    """Hemmelighet Telegram sender i headeren, avledet fra WEBHOOK_SECRET."""
    return hashlib.sha256(("tg:" + config.WEBHOOK_SECRET).encode()).hexdigest()


_last_send = 0.0
_send_lock = None


async def call(method: str, **payload) -> dict:
    """Kall Telegram. Meldinger sendes med minst 1,1 s mellomrom (Telegram tillater ca. 1 per sek
    i samme chat), og ved «Too Many Requests» (429) ventes det og prøves igjen."""
    import asyncio
    import time
    global _last_send, _send_lock
    if method == "sendMessage":
        if _send_lock is None:
            _send_lock = asyncio.Lock()
        async with _send_lock:
            gap = 1.1 - (time.monotonic() - _last_send)
            if gap > 0:
                await asyncio.sleep(gap)
            try:
                return await _call(method, **payload)
            finally:
                _last_send = time.monotonic()
    return await _call(method, **payload)


async def _call(method: str, **payload) -> dict:
    import asyncio
    url = API.format(token=config.TELEGRAM_BOT_TOKEN, method=method)
    data: dict = {"ok": False}
    for attempt in range(4):
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.post(url, json=payload)
            data = r.json()
        except Exception as e:  # nett-feil: prøv igjen
            data = {"ok": False, "description": str(e)}
            await asyncio.sleep(1 + attempt)
            continue
        if data.get("ok"):
            return data
        wait = (data.get("parameters") or {}).get("retry_after")
        if data.get("error_code") == 429 and wait:
            await asyncio.sleep(min(float(wait), 30) + 0.5)
            continue
        break
    log.warning("Telegram %s feilet: %s", method, data.get("description"))
    try:
        set_setting("tg_last_error", f"{oslo(datetime.now(timezone.utc))} {method}: {data.get('description')}"[:200])
    except Exception:
        pass
    return data


def owner_chat_id() -> str | None:
    return config.TELEGRAM_CHAT_ID or get_setting("telegram_owner_chat_id")


# Varseltyper som kan slås av/på med /varsler (tom type = alltid på)
NOTIFY = {
    "handel": "📈 Handler (tatt, lukket, påfyll)",
    "hopp": "⏭ Signal ikke tatt / ingen trade i dag",
    "sl": "✋ SL/TP flyttet manuelt",
    "risiko": "🛑 Risikovakter (dagsstopp, kontostopp)",
    "ea": "🖥 EA/MT5 borte over 10 min i åpent marked",
    "konto": "🏁 Konto: mål nådd, bestått, stengt",
    "milepael": "🏆 Milepæler",
    "rapport": "🗓 Dagsrapport",
}


def _notify_off() -> set[str]:
    return {k for k in (get_setting("notify_off") or "").split(",") if k}


def wants(kind: str) -> bool:
    """False hvis varseltypen er slått av i /varsler."""
    return not kind or kind not in _notify_off()


def toggle_notify(kind: str) -> bool:
    off = _notify_off()
    off.symmetric_difference_update({kind})
    set_setting("notify_off", ",".join(sorted(off)))
    return kind not in off


def notify_view() -> tuple[str, dict]:
    off = _notify_off()
    lines = ["🔔 <b>VARSLER</b>", "", "Trykk for å slå av/på:", ""]
    for k, label in NOTIFY.items():
        lines.append(f"{'✅' if k not in off else '🔕'} {label}")
    lines += ["", "<i>Feil, kontoer og kommandosvar kommer alltid</i>"]
    kb = [[{"text": f"{'✅' if k not in off else '🔕'} {label.split(' ', 1)[1]}", "callback_data": f"nv:{k}"}]
          for k, label in NOTIFY.items()]
    return "\n".join(lines), {"inline_keyboard": kb}


async def send(text: str, kind: str = "", **extra) -> dict | None:
    chat = owner_chat_id()
    if not (enabled() and chat) or not wants(kind):
        return None
    return await call("sendMessage", chat_id=chat, text=text, **extra)


async def setup_webhook() -> None:
    if not enabled():
        log.info("Telegram ikke konfigurert (TELEGRAM_BOT_TOKEN mangler)")
        return
    if not config.PUBLIC_URL:
        log.warning("PUBLIC_URL/RENDER_EXTERNAL_URL mangler; kan ikke sette Telegram-webhook")
        return
    res = await call("setWebhook", url=config.PUBLIC_URL + WEBHOOK_PATH, secret_token=webhook_secret(),
                     allowed_updates=["message", "callback_query"])
    log.info("Telegram-webhook satt: %s", res.get("ok"))
    res = await call("setMyCommands", commands=COMMANDS)
    log.info("Telegram-kommandomeny satt: %s", res.get("ok"))


def oslo(dt: datetime | None, fmt: str = "%d.%m.%Y %H:%M:%S") -> str:
    """Vis tid i norsk tid (tar hensyn til sommertid)."""
    if not dt:
        return "-"
    return guards.aware(dt).astimezone(OSLO).strftime(fmt)


def _money(v, sign: bool = False) -> str:
    if not isinstance(v, (int, float)):
        return "-"
    return (f"{v:+,.0f}" if sign else f"{v:,.0f}").replace(",", " ")


def _fmt_price(p) -> str:
    return f"{p:,.2f}".replace(",", " ") if isinstance(p, (int, float)) else "-"


# ---------------- signaler ----------------

def signal_text(sig: Signal) -> str:
    reg = registry.get()
    strat, acc = reg.resolve(sig.strategy_id)
    side = (sig.signal or "").upper()
    icon = "🟢" if side in ("BUY", "LONG") else "🔴" if side in ("SELL", "SHORT") else "ℹ️"
    raw = sig.raw if isinstance(sig.raw, dict) else {}
    lines = [f"{icon} <b>{side or '?'}</b> {html.escape(sig.instrument or '?')}  "
             f"{html.escape(executor.tag(strat, acc))}"]
    if sig.event:
        lines.append(f"Hendelse: {html.escape(sig.event)}")
    if raw.get("message"):
        lines.append(f"Melding: {html.escape(str(raw['message'])[:500])}")
    lines += [f"Pris: {_fmt_price(sig.price)}", f"Tid: {oslo(sig.received_at)}", f"Signal #{sig.id}"]
    lvl = raw.get("smt_level")
    if isinstance(lvl, (int, float)):
        lines.append(f"SL-nivå: {_fmt_price(lvl)}")
    if "bias" in raw:
        trend = {"UP": "OPP 📈", "DOWN": "NED 📉"}.get(raw["bias"], "INGEN ➖")
        lines.append(f"Trend: {trend}")
    if not strat:
        lines.append(f"⚠️ Ukjent strategi «{html.escape(str(sig.indicator or '-'))}»: "
                     "legg den inn i strategies.yaml for å handle den")
    elif raw.get("info_reason"):
        lines.append(f"ℹ️ {html.escape(raw['info_reason'])}")
    if sig.status in ("APPROVED", "REJECTED"):
        if sig.status == "APPROVED" and strat and strat.mode == "auto":
            lines.append("\n🤖 <b>Auto-handel</b>")
        else:
            mark = "✅ GODKJENT" if sig.status == "APPROVED" else "❌ AVVIST"
            lines.append(f"\n<b>{mark}</b> {oslo(sig.decided_at, '%H:%M:%S')}")
    return "\n".join(lines)


def _keyboard(sig_id: int) -> dict:
    return {"inline_keyboard": [[
        {"text": "✅ APPROVE", "callback_data": f"approve:{sig_id}"},
        {"text": "❌ REJECT", "callback_data": f"reject:{sig_id}"},
    ]]}


async def notify_signal(sig_id: int) -> None:
    """Kjoeres i bakgrunnen etter at TradingView har faatt svar.

    NEW + auto   -> godkjennes og legges i koe (sjekker kjoeres), Telegram faar signal + resultat
    NEW + manual -> APPROVE/REJECT-knapper
    INFO         -> vises bare hvis strategien har notify_info, eller strategien er ukjent
    """
    reg = registry.get()
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        if not sig:
            return
        strat = reg.strategy(sig.strategy_id)
        auto = sig.status == "NEW" and strat is not None and strat.mode == "auto"
        if auto:
            sig.status = "APPROVED"
            sig.decided_at = datetime.now(timezone.utc)
            s.commit()
        show = sig.status != "INFO" or strat is None or strat.notify_info
        msg_id = None
        if show and enabled() and owner_chat_id():
            extra = {"reply_markup": _keyboard(sig.id)} if sig.status == "NEW" else {}
            res = await send(signal_text(sig), kind="" if sig.status == "NEW" else "handel", parse_mode="HTML", **extra)
            if res and res.get("ok"):
                msg_id = sig.telegram_message_id = res["result"]["message_id"]
                s.commit()
    if auto:
        await _queue_and_report(sig_id, msg_id)


async def _queue_and_report(sig_id: int, reply_to: int | None) -> None:
    try:
        status, text = await executor.queue_signal(sig_id)
    except Exception as e:
        log.exception("Ordre for #%s krasjet", sig_id)
        status, text = "FAILED", f"⚠️ Ordre for #{sig_id} feilet: {e}"[:400]
    if status == "QUEUED":
        return  # EA-en melder "TRADE TATT" / "INGEN TRADE" om noen sekunder
    extra = {"reply_to_message_id": reply_to} if reply_to else {}
    await send(text, kind="handel" if status == "FILLED" else "hopp" if status == "SKIPPED" else "", **extra)


# ---------------- status / pnl ----------------

NUM = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
LINE = "━━━━━━━━━━━━━━━"


def _ea_status(st) -> str:
    """Status for én EA (EAState) eller, for gammel bro-EA, kontoen (AccountState)."""
    if st is None:
        return "🔴 EA: aldri sett"
    seen = getattr(st, "last_seen", None) or getattr(st, "last_poll", None)
    ver_v = getattr(st, "version", None) or getattr(st, "ea_version", None)
    if not seen:
        return "🔴 EA: aldri sett"
    age = (datetime.now(timezone.utc) - guards.aware(seen)).total_seconds()
    ver = f" v{ver_v}" if ver_v else ""
    if age > config.EA_STALE_SECONDS:
        ago = f"{age / 60:.0f} min" if age < 3600 else f"{age / 3600:.1f} t"
        return f"🔴 EA{ver}: ikke sett på {ago}"
    where = {"1": "MQL5-VPS", "0": "PC (VPS)"}.get(st.vps or "", "?")
    algo = {"1": "Algo PÅ", "0": "Algo AV ❌"}.get(st.algo or "", "Algo ?")
    return f"🟢 EA{ver}: {where} · {algo}"


def _ea_for(strat: registry.Strategy, acc: registry.Account):
    """EA-tilstanden til strategien; faller tilbake paa kontoen for gammel bro-EA."""
    with SessionLocal() as s:
        st = s.get(EAState, strat.id)
        if st and st.account_id == acc.id:
            return st
        if st is None and s.query(EAState).filter(EAState.account_id == acc.id,
                                                  EAState.strategy_id.isnot(None)).count() == 0:
            return s.get(EAState, acc.id)  # gammel bro-EA (/mt5/next) melder per konto
        return None


def _account_head(acc: registry.Account) -> str:
    """«🏦 FTMO 50k · Phase 1» og MT5-nummeret på egen linje under."""
    tag = lifecycle.tag(acc)
    st = guards.get_state(acc.id)
    login = (st.login if st and st.login else None) or acc.login
    name = acc.name
    if lifecycle.is_ftmo(lifecycle.default_kind(acc)) or "ftmo" in name.lower():
        # «FTMO 50k» -> «FTMO 50 000$»
        name = re.sub(r"(\d+)k\b", lambda m: f"{int(m[1]) * 1000:,}".replace(",", " ") + "$", name)
    head = f"🏦 <b>{html.escape(name)}</b>" + (f" · {html.escape(tag)}" if tag else "")
    return head + (f"\n   · {html.escape(login)}" if login else "")


def _num(n: int) -> str:
    return NUM[n - 1] if 0 < n <= len(NUM) else f"{n}."


def _strategy_lines(strat: registry.Strategy, acc: registry.Account) -> list[str]:
    why = guards.strategy_block(strat, acc) or guards.ea_halt(strat)
    ea = _ea_for(strat, acc)
    lines = [f"<b>{html.escape(strat.name)}</b> · <code>{strat.magic}</code>",
             "   " + ("✅ Handel: PÅ" if not why else f"⛔ Handel: {html.escape(why)}"),
             "   " + _ea_status(ea)]
    if ea is not None and getattr(ea, "login", None) and acc.login and ea.login != acc.login:
        lines.append(f"   ⚠️ EA kjører på feil konto ({ea.login})")
    from app.ea_bridge import off_account  # lokal import: ea_bridge importerer denne modulen
    off = off_account(strat.id)
    seen = getattr(ea, "last_seen", None) if ea is not None else None
    if off and (datetime.now(timezone.utc).timestamp() - off[1] < config.EA_STALE_SECONDS
                and (seen is None or off[1] > guards.aware(seen).timestamp())):
        lines.append("   ⚠️ MT5 er ikke logget inn på noen konto" if off[0] == "0"
                     else f"   ⚠️ MT5 er logget inn på feil konto ({html.escape(off[0])})")
    if strat.rounds:
        from app import rounds  # lokal import: rounds importerer denne modulen
        lines += rounds.status_lines(strat)
    risk = _risk_lines(strat)
    if risk:  # egen blokk med luft over og under (bare SMT-EMA-2)
        lines += [""] + risk + [""]
    trades, losses, pnl = guards.strategy_counts(strat, acc)
    lines.append("   I dag: " + _trades(trades) + _losses(strat, trades, losses, always=True))
    money, out = f"<b>{_money(pnl, True)} $</b>", _outcomes(strat, acc)
    plain = len(f"{_money(pnl, True)} $ · " + " / ".join(f"{n} {k}" for k, n in guards.strategy_outcomes(strat, acc).items()))
    if out and plain > 30:  # for lang for mobil: fordelingen på egen linje under
        lines += [f"   {money}", "   " + out[3:]]
    else:
        lines.append(f"   {money}" + out)
    return lines


def _pct(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _risk_lines(strat: registry.Strategy) -> list[str]:
    """Bare for A/B/C-strategien (abc: true i strategies.yaml): «⚖️ Risiko: A/B/C …» i /status."""
    if not strat.abc:
        return []
    from app.ea_bridge import abc_of  # lokal import: ea_bridge importerer denne modulen
    rep = abc_of(strat.id)
    on, (a, b, c) = rep if rep else (True, (1.5, 1.0, 0.5))
    rp = strat.risk_pct or 0.5
    if not on:
        return ["   ⚠️ Risiko: lik (A/B/C er AV i EA-en, sett InpABC = true)"]
    out = ["   ⚖️ Risiko: A/B/C", f"      A {_pct(rp * a)} % · B {_pct(rp * b)} % · C {_pct(rp * c)} %"]
    if strat.atr_risk:
        out.append("      📈 ATR: x 0,5 / 1,25")
    return out


def _trades(n: int) -> str:
    return f"{n} trade" if n == 1 else f"{n} trades"


def _losses(strat: registry.Strategy, trades: int, losses: int, always: bool = False) -> str:
    """« · 1/3 tap» bare når det er en handel (i kontoblokken alltid for strategier med tapsgrense)."""
    cap = strat.max_losses_per_day
    if trades or losses or (always and cap):
        return f" · {losses}/{cap} tap" if cap else f" · {losses} tap"
    return ""


def _manual(acc: registry.Account):
    """(strategi, trades, tap, P/L i dag) for manuelle handler på kontoen, eller None uten handler i dag."""
    m = registry.get().manual(acc.id)
    trades, losses, pnl = guards.strategy_counts(m, acc) if m else (0, 0, 0.0)
    return (m, trades, losses, pnl) if trades or pnl else None


def _manual_block(acc: registry.Account) -> list[str]:
    """Kontoblokken i /status: «✋ Manuelt» med dagens handler, tom uten manuelle handler i dag."""
    mt = _manual(acc)
    if not mt:
        return []
    m, trades, losses, pnl = mt
    money, out = f"<b>{_money(pnl, True)} $</b>", _outcomes(m, acc)
    return ["", f"<b>{html.escape(m.name)}</b>", "   I dag: " + _trades(trades) + _losses(m, trades, losses),
            f"   {money}" + out]


def _outcomes(strat: registry.Strategy, acc: registry.Account) -> str:
    """« · <i>1 SL / 1 TP / 1 tSL</i>», tomt hvis ingen handel er lukket i dag."""
    out = guards.strategy_outcomes(strat, acc)
    return f" · <i>{' / '.join(f'{n} {k}' for k, n in out.items())}</i>" if out else ""


def account_block(acc: registry.Account, n: int | None = None) -> str:
    """Én konto samlet: nummer, balanse, grenser og hver strategi (EA) på kontoen."""
    st = guards.get_state(acc.id)
    lv = guards.levels(acc, st)
    why = guards.account_block(acc)
    lines = []
    if n:
        lines.append(_num(n))
    lines += [_account_head(acc), "", "✅ Konto: Åpen" if not why else f"⛔ Konto: {html.escape(why)}"]
    if st and st.balance is not None:
        lines += ["", f"💰 Balanse: {_money(st.balance)} $",
                  f"📈 Equity: {_money(lv.equity)} $",
                  f"📂 Åpne posisjoner: {st.open_positions or 0}"]
    lines.append("")
    if lv.day_pnl is not None:
        # Lukkede handler (balanse) og åpen posisjon (equity − balanse) hver for seg, så tallet
        # stemmer med strategiens «I dag» under
        real = st.balance - lv.day_start if st.balance is not None and lv.day_start is not None else lv.day_pnl
        pct = f" ({real / lv.initial * 100:+.2f} %)" if lv.initial else ""
        lines.append(f"Konto i dag: <b>{_money(real, True)} $</b>{pct}")
        floating = lv.day_pnl - real
        if (st.open_positions or 0) and abs(floating) >= 0.5:
            lines.append(f"Åpen posisjon nå: {_money(floating, True)} $")
    g = acc.guards
    if g.daily_loss_pct is not None or g.max_loss_pct is not None:
        lines.append("")
    if g.daily_loss_pct is not None:
        stop = f" ({g.stop_daily_pct:g} %)" if g.stop_daily_pct is not None else ""
        lines.append(f"🛡 Dagstap: {lv.day_loss_pct:.2f} % av {g.daily_loss_pct:g} %{stop}")
    if g.max_loss_pct is not None:
        stop = f" ({g.stop_max_pct:g} %)" if g.stop_max_pct is not None else ""
        lines.append(f"🛡 Totalt: {lv.total_loss_pct:.2f} % av {g.max_loss_pct:g} %{stop}")
    from app import newsbias  # lokal import: holder telegram_bot fri for intel ved oppstart
    nb = newsbias.status_lines(acc)
    if nb:
        lines += [""] + nb
    strats = registry.get().strategies_for(acc.id)
    if not strats:
        lines += ["", NO_EA]
    for strat in strats:
        lines += [""] + _strategy_lines(strat, acc)
        warn = newsbias.ea_warning(acc, strat)
        if warn:
            lines.append(warn)
    lines += _manual_block(acc)
    return "\n".join(lines).replace("\n\n\n", "\n\n")


def account_text(acc: registry.Account) -> str:
    return account_block(acc)


NO_EA = "⏸ <i>Ingen EA nå (ny strategi kommer)</i>"
STATUS_SLOTS = 4  # antall kontoplasser i /status; ledige vises som «ledig plass»


def _light(strat: registry.Strategy, acc: registry.Account) -> str:
    if guards.account_block(acc) or guards.strategy_block(strat, acc) or guards.ea_halt(strat):
        return "⛔"
    ea = _ea_for(strat, acc)
    seen = (getattr(ea, "last_seen", None) or getattr(ea, "last_poll", None)) if ea is not None else None
    age = (datetime.now(timezone.utc) - guards.aware(seen)).total_seconds() if seen else None
    return "🟢" if age is not None and age <= config.EA_STALE_SECONDS else "🔴"


def _empty_slots(start: int) -> list[tuple[str, str]]:
    """[(nummer, navn)] for planlagte og ledige plasser etter de ekte kontoene."""
    planned = list(registry.get().planned)
    out = []
    for i in range(start, max(STATUS_SLOTS, start - 1 + len(planned)) + 1):
        out.append((_num(i), planned[i - start] if i - start < len(planned) else ""))
    return out


def overview_text(accounts: list) -> str:
    """Oversikt nummerert per konto, med strategiene på kontoen under."""
    lines = ["📊 <b>OVERSIKT I DAG</b>", ""]
    total = 0.0
    for n, acc in enumerate(accounts, 1):
        name, kind = lifecycle.head_lines(acc)
        lines.append(f"{_num(n)} 🏦 <b>{html.escape(name)}</b>")
        if kind:
            lines.append(f"   {html.escape(kind)}")
        st = guards.get_state(acc.id)
        login = (st.login if st and st.login else None) or acc.login
        if login:
            lines.append(f"   MT5 · {html.escape(login)}")
        pp = lifecycle.period_pnl(acc)
        if pp:
            lines.append(f"   💵 Siden {pp[1]}: <b>{_money(pp[0], True)} $</b>")
        lines.append("")
        if not registry.get().strategies_for(acc.id):
            lines.append("   " + NO_EA)
        for strat in registry.get().strategies_for(acc.id):
            trades, losses, pnl = guards.strategy_counts(strat, acc)
            total += pnl or 0
            # Korte linjer (mobil): navn + trades, så dagens P/L og tap, så utfallene
            lines += [f"   {_light(strat, acc)} {html.escape(strat.name)}: {_trades(trades)}",
                      f"      I dag: <b>{_money(pnl, True)} $</b>" + _losses(strat, trades, losses)]
            out = _outcomes(strat, acc)
            if out:
                lines.append("      " + out[3:])
        mt = _manual(acc)
        if mt:
            m, trades, losses, pnl = mt
            total += pnl
            lines += [f"   {html.escape(m.name)}: {_trades(trades)}",
                      f"      I dag: <b>{_money(pnl, True)} $</b>" + _losses(m, trades, losses)]
            out = _outcomes(m, acc)
            if out:
                lines.append("      " + out[3:])
        if lines[-1] == "":
            lines.pop()
        lines.append("")
    for num, name in _empty_slots(len(accounts) + 1):
        lines.append(f"{num} <i>{html.escape(name)} · ikke satt opp ennå</i>" if name
                     else f"{num} <i>Strategi ikke satt opp</i>")
    now = datetime.now(timezone.utc)
    sums = [sum(r[3] for r in pnl_rows(now - timedelta(days=d), now + timedelta(seconds=1)).values())
            for d in (7, 30)]
    lines += ["", LINE, "", "💰 <b>Sum totalt:</b>", f"💵 <b>P/L i dag: {_money(total, True)} $</b>",
              f"💵 P/L siste 7 dager: {_money(sums[0], True)} $",
              f"💵 P/L siste 30 dager: {_money(sums[1], True)} $",
              "", "🟢 kjører", "⛔ stoppet", "🔴 EA ikke sett"]
    return "\n".join(lines)


def status_text(target: str | None = None) -> str:
    return f"\n\n{LINE}\n\n".join(status_parts(target))


def status_parts(target: str | None = None) -> list[str]:
    """/status som egne meldinger: oversikten først, så én melding per konto."""
    reg = registry.get()
    accounts = list(reg.accounts.values())
    if target:
        strat = reg.strategy(target)
        acc = reg.account(strat.account_id) if strat else reg.account(target)
        if not acc:
            return [f"Fant ingen konto eller strategi «{html.escape(target)}». Se /strategier."]
        return [account_block(acc, accounts.index(acc) + 1)]
    head = [f"📋 <b>STATUS</b> · {datetime.now(OSLO).strftime('%d.%m.%Y - %H:%M')}"]
    if not config.EXECUTION_ENABLED:
        head.append("⛔ EXECUTION_ENABLED er AV i Render: ingen ordre sendes")
    elif guards.is_paused("all"):
        head.append("⛔ ALT ER PAUSET (/resume alle)")
    top = "\n".join(head + [LINE]) + "\n" + overview_text(accounts)
    parts = [top] + [account_block(a, n) for n, a in enumerate(accounts, 1)]
    for num, name in _empty_slots(len(accounts) + 1):
        parts.append(f"{num}\n<b>{html.escape(name) if name else 'Ledig plass'}</b>\n<i>Ikke satt opp ennå.</i>")
    return parts


def pnl_rows(start: datetime, end: datetime) -> dict[str, tuple[int, int, int, float]]:
    """{strategi: (trades lukket, vinn, tap, sum USD)}.
    Handler lukket før en konto ble nullstilt (/nullstill eller ny login) telles ikke med.
    """
    reg = registry.get()
    cuts = {a.id: guards.count_from(a) for a in reg.accounts.values()}
    with SessionLocal() as s:
        rows = (s.query(Signal.strategy_id, Signal.account_id, Signal.closed_at, Signal.close_profit)
                .filter(Signal.closed_at >= start, Signal.closed_at < end, Signal.strategy_id.isnot(None)).all())
    out: dict = {}
    for sid, aid, closed, profit in rows:
        strat = reg.strategy(sid)
        cut = cuts.get(strat.account_id if strat else aid)   # strategiens konto: account_id kan mangle paa EA-handler
        if cut and guards.aware(closed) < cut:
            continue
        n, w, l, total = out.get(sid, (0, 0, 0, 0.0))
        p = profit or 0.0
        out[sid] = (n + 1, w + (p > 0), l + (p < 0), total + p)
    return out


def pnl_text() -> str:
    reg = registry.get()
    now = datetime.now(timezone.utc)
    today0 = datetime.now(OSLO).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    periods = [("I dag", today0), ("7 dager", now - timedelta(days=7)), ("30 dager", now - timedelta(days=30))]
    data = {label: pnl_rows(start, now + timedelta(seconds=1)) for label, start in periods}
    lines = ["📊 <b>Resultat per strategi</b> (lukkede trades)"]
    manual = [m for a in reg.accounts.values() if (m := reg.manual(a.id))
              and any(m.id in data[label] for label, _ in periods)]  # bare kontoer med manuelle handler
    for strat in list(reg.strategies.values()) + manual:
        acc = reg.account(strat.account_id)
        lines.append(f"\n<b>{html.escape(strat.name)}</b> · {html.escape(acc.name)}")
        for label, _ in periods:
            n, w, l, total = data[label].get(strat.id, (0, 0, 0, 0.0))
            lines.append(f"  {label}: {_money(total, True)} $  ({n} trades, {w}V/{l}T)")
    return "\n".join(lines)


def _mgmt_line(strat: registry.Strategy) -> str:
    from app.ea_bridge import mgmt_of  # lokal import: ea_bridge importerer denne modulen
    reported = mgmt_of(strat.id)
    if reported:
        return reported
    return strat.mgmt or "ikke meldt av EA-en ennå (krever SMT-EMA v3.30)"


def stats_text() -> str:
    """/stats: én kort melding med statistikk per strategi (alle lukkede handler siden /nullstill).
    Kontoer og enkelthandler ligger i /accounts og /trades."""
    from app.ea_bridge import outcome  # lokal import: ea_bridge importerer denne modulen
    reg = registry.get()
    with SessionLocal() as s:
        rows = (s.query(Signal).filter(Signal.closed_at.isnot(None), Signal.strategy_id.isnot(None))
                .order_by(Signal.closed_at.asc()).all())
        data = [(r.strategy_id, r.closed_at, r.close_profit or 0.0, r.exec_risk, r.close_reason,
                 r.manual_moves or 0, (r.raw or {}).get("kind") == "add") for r in rows]
    parts = ["📊 <b>STATISTIKK</b> · alle handler"]
    order = list(reg.accounts)
    grand = 0.0
    empty: list[str] = []
    for strat in sorted(reg.strategies.values(), key=lambda x: order.index(x.account_id) if x.account_id in order else 99):
        acc = reg.account(strat.account_id)
        cut = guards.count_from(acc) if acc else None   # /nullstill: bare handler etter reset
        mine = [d for d in data if d[0] == strat.id and (cut is None or guards.aware(d[1]) >= cut)]
        n = order.index(acc.id) + 1 if acc and acc.id in order else 0
        lines = [f"{_num(n)} <b>{html.escape(strat.name)}</b>" if n else f"<b>{html.escape(strat.name)}</b>",
                 f"<i>{html.escape(acc.name if acc else '?')}</i>", ""]
        main = [d for d in mine if not d[6]]
        if not main:
            empty.append(f"• {html.escape(strat.name)} · <i>{html.escape(acc.name if acc else '?')}</i>")
            continue
        total = sum(d[2] for d in mine)
        grand += total
        wins = sum(1 for d in main if d[2] > 0)
        rs = [d[2] / d[3] for d in main if d[3]]
        outs: dict[str, int] = {}
        for d in main:
            k = outcome(d[4], d[2]); outs[k] = outs.get(k, 0) + 1
        o = " / ".join(f"{outs[k]} {k}" for k in guards.OUTCOME_ORDER if k in outs)
        touched = [d for d in main if d[5] or (d[4] or "").upper() == "MANUAL"]
        lines += [f"📈 {_trades(len(main))} · {wins / len(main) * 100:.0f} % vunnet",
                  f"💵 <b>{_money(total, True)} $</b>" + (f" · snitt {sum(rs) / len(rs):+.2f} R" if rs else ""),
                  f"🎯 {o}",
                  f"🏆 Beste {_money(max(d[2] for d in main), True)} $",
                  f"📉 Verste {_money(min(d[2] for d in main), True)} $"]
        if touched:
            lines.append(f"✋ Grep inn: {len(touched)} · {_money(sum(d[2] for d in touched), True)} $")
        lines.append(f"📅 Fra {guards.aware(main[0][1]).astimezone(OSLO).strftime('%d.%m.%Y')}")
        parts.append("\n".join(lines))
    if empty:
        parts.append("⏳ <b>Ingen lukkede handler ennå</b>\n" + "\n".join(empty))
    parts.append(f"💰 <b>Sum: {_money(grand, True)} $</b>\n\n<i>/accounts kontoer · /trades alle handler</i>")
    return f"\n\n{LINE}\n\n".join(parts)[:4000]


def trades_text(target: str | None = None, limit: int = 15) -> str:
    """/handler: siste lukkede handler med utfall (TP/SL/tSL/MC/EA), P/L og R. Påfyll er regnet inn."""
    from app.ea_bridge import _group, _is_add_sig, outcome  # lokal import: ea_bridge importerer denne modulen
    reg = registry.get()
    with SessionLocal() as s:
        q = s.query(Signal).filter(Signal.closed_at.isnot(None), Signal.exec_status == "FILLED")
        if target:
            if reg.account(target):
                q = q.filter(Signal.account_id == target)
            elif reg.strategy(target):
                q = q.filter(Signal.strategy_id == target)
            else:
                return f"Fant ingen konto eller strategi «{html.escape(target)}»."
        rows = [r for r in q.order_by(Signal.closed_at.desc()).limit(limit * 3).all() if not _is_add_sig(r)][:limit]
        groups = [_group(s, r) for r in rows]
        s.expunge_all()
    if not groups:
        return "Ingen lukkede handler ennå."
    lines = ["📜 <b>SISTE HANDLER</b>" + (f" · {html.escape(target)}" if target else ""), ""]
    for g in groups:
        m = g[0]
        strat = reg.strategy(m.strategy_id)
        acc = reg.account(m.account_id)
        p = sum(r.close_profit or 0 for r in g) if all(r.close_profit is not None for r in g) else None
        code = outcome(m.close_reason, m.close_profit if len(g) == 1 else p)
        rm = f" ({p / m.exec_risk:+.2f} R)" if p is not None and m.exec_risk else ""
        dot = "🟢" if (m.signal or "").upper() == "BUY" else "🔴"
        add = f" · ➕{len(g) - 1}" if len(g) > 1 else ""
        res = f"<b>{_money(p, True)} $</b>{rm}" if p is not None else "<b>?</b>"
        lines += [f"#{m.id} · {oslo(m.closed_at, '%d.%m %H:%M')} · {html.escape(strat.name if strat else '?')}"
                  f" · {html.escape(acc.name if acc else '?')}",
                  f"   {dot} <b>{code}</b> · {res}{add}" + (" · ✋" if any(r.manual_moves for r in g) else "")]
    lines += ["", "<i>TP take profit · SL stop loss · tSL trailing SL · MC manuell close · EA lukket av EA · "
              "? ikke meldt</i>", "<i>/handel &lt;nr&gt; for detaljer</i>"]
    return "\n".join(lines)


TRADES_PER_PAGE = 3


def _trade_groups(rows: list[Signal]) -> list[list[Signal]]:
    """Hovedhandel + påfyll (samme konto og strategi, i rekkefølge), regnet i minnet."""
    rows = sorted(rows, key=lambda r: (r.account_id or "", r.strategy_id or "", guards.aware(r.exec_at), r.id))
    groups: list[list[Signal]] = []
    for r in rows:
        add = (r.raw or {}).get("kind") == "add"
        if add and groups and groups[-1][0].account_id == r.account_id and groups[-1][0].strategy_id == r.strategy_id:
            groups[-1].append(r)
        else:
            groups.append([r])
    return groups


def _run_for(runs: list, sig: Signal):
    """Kontoperioden handelen hører til: samme MT5-login, ellers siste periode som startet før handelen."""
    mine = [r for r in runs if r.account_id == sig.account_id]
    if sig.login:
        hit = [r for r in mine if r.login == sig.login]
        if hit:
            return hit[-1]
    before = [r for r in mine if guards.aware(r.started_at) <= guards.aware(sig.exec_at)]
    return before[-1] if before else (mine[0] if mine else None)


def all_trades_text(args: list[str]) -> str:
    """/trades [konto|strategi] [side]: alle handler som noen gang er tatt, nyeste først, gruppert per konto."""
    from app.models import AccountRun
    reg = registry.get()
    target, page = None, 1
    for a in args:
        if a.isdigit():
            page = max(1, int(a))
        elif a:
            target = a.lower()
    with SessionLocal() as s:
        q = s.query(Signal).filter(Signal.exec_status == "FILLED", Signal.exec_at.isnot(None))
        if target:
            known = {r[0] for r in s.query(Signal.account_id).distinct()}
            if reg.account(target) or target in known:
                q = q.filter(Signal.account_id == target)
            elif reg.strategy(target) or s.query(Signal.id).filter(Signal.strategy_id == target).first():
                q = q.filter(Signal.strategy_id == target)
            else:
                return f"Fant ingen konto eller strategi «{html.escape(target)}»."
        rows = q.all()
        runs = s.query(AccountRun).order_by(AccountRun.id.asc()).all()
        s.expunge_all()
    groups = sorted(_trade_groups(rows), key=lambda g: (guards.aware(g[0].exec_at), g[0].id), reverse=True)
    if not groups:
        return "Ingen handler ennå."
    seen: dict[str, int] = {}
    ords: dict[int, int] = {}
    for r in runs:
        seen[r.kind] = seen.get(r.kind, 0) + 1
        ords[r.id] = seen[r.kind]
    pages = (len(groups) + TRADES_PER_PAGE - 1) // TRADES_PER_PAGE
    page = min(page, pages)
    closed = [g for g in groups if all(r.closed_at and r.close_profit is not None for r in g)]
    total = sum(r.close_profit for g in closed for r in g)
    wins = sum(1 for g in closed if sum(r.close_profit for r in g) > 0)
    lines = ["📜 <b>ALLE HANDLER</b>" + (f" · {html.escape(target)}" if target else ""),
             f"{_trades(len(groups))} · side {page}/{pages}"]
    if closed:
        lines.append(f"💵 <b>{_money(total, True)} $</b> · {wins / len(closed) * 100:.0f} % vunnet")
    head = None
    for g in groups[(page - 1) * TRADES_PER_PAGE:page * TRADES_PER_PAGE]:
        m = g[0]
        run = _run_for(runs, m)
        acc = reg.account(m.account_id)
        from app import lifecycle as lc
        if run and lc.is_ftmo(run.kind):
            title = lc.kind_name(run.kind) + f" {ords[run.id]}"
        else:
            title = acc.name if acc else (m.account_id or "?")
        login = m.login or (run.login if run else None)
        ids = list(reg.accounts)
        n = ids.index(m.account_id) + 1 if m.account_id in ids else 0
        num = f"{NUM[n - 1]} " if 0 < n <= len(NUM) else ""
        h = f"{num}🏦 <b>{html.escape(title)}</b>" + (f" · {html.escape(login)}" if login else "")
        if h != head:
            lines += ["", LINE, h]
            head = h
        strat = reg.strategy(m.strategy_id)
        dot = "🟢" if (m.signal or "").upper() == "BUY" else "🔴"
        lines += ["", f"<b>#{m.id}</b> · {dot} {html.escape((m.signal or '?').upper())} · "
                      f"{html.escape(strat.name if strat else (m.strategy_id or '?'))}"]
        lot = sum(r.exec_lot or 0 for r in g)
        if any(r.closed_at is None for r in g):
            lines += [f"🕒 {oslo(m.exec_at, '%d.%m.%y %H:%M')}", f"🟡 <b>Åpen</b> · {lot:g} lot"]
            continue
        p = sum(r.close_profit or 0 for r in g) if all(r.close_profit is not None for r in g) else None
        code = guards.outcome_code(m.close_reason, m.close_profit if len(g) == 1 else p)
        rm = f" · {p / m.exec_risk:+.2f} R" if p is not None and m.exec_risk else ""
        res = f"<b>{_money(p, True)} $</b>{rm}" if p is not None else "<b>?</b>"
        extra = (f" · ➕{len(g) - 1}" if len(g) > 1 else "") + (" · ✋" if any(r.manual_moves for r in g) else "")
        lines += [f"🕒 {oslo(m.exec_at, '%d.%m.%y %H:%M')} → {oslo(g[-1].closed_at, '%H:%M')}",
                  f"🎯 {code} · {res}{extra}"]
    nav = []
    if page < pages:
        nav.append(f"/trades {(target + ' ') if target else ''}{page + 1} → eldre")
    if page > 1:
        nav.append(f"/trades {(target + ' ') if target else ''}{page - 1} → nyere")
    lines += ["", LINE] + nav + ["<i>/handel &lt;nr&gt; for detaljer</i>"]
    return "\n".join(lines)


def _chunks(blocks: list[str], sep: str = f"\n\n{LINE}\n\n", limit: int = 3900) -> list[str]:
    """Slå sammen blokker til så få meldinger som mulig under Telegram-grensen (4096 tegn)."""
    out, cur = [], ""
    for b in blocks:
        b = b[:limit]
        if cur and len(cur) + len(sep) + len(b) > limit:
            out.append(cur)
            cur = b
        else:
            cur = cur + sep + b if cur else b
    if cur:
        out.append(cur)
    return out


_FIX = {"mc": "MANUAL", "manuell": "MANUAL", "tp": "TP", "sl": "SL", "tsl": "SL", "ea": "EA", "so": "SO"}


def fix_trade(arg: str, code: str, amount: str = "") -> str:
    """/rett 55 mc [2300]: sett utfall (hele handelen med påfyll) og ev. samlet P/L."""
    from app.ea_bridge import _group  # lokal import
    reason = _FIX.get(code.lower())
    try:
        sig_id = int(arg.lstrip("#"))
        total = float(amount.replace(",", ".").replace("$", "")) if amount else None
    except ValueError:
        reason = None
    if not reason:
        return "Skriv /rett <nr> <mc|tp|sl|ea> [beløp], f.eks. /rett 55 mc eller /rett 55 mc 2300"
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        if not sig or not sig.closed_at:
            return f"Fant ingen lukket handel #{sig_id} (se /handler)."
        group = _group(s, sig)
        for r in group:
            r.close_reason = reason
        if total is not None:
            lots = sum(r.exec_lot or 0 for r in group) or len(group)
            for r in group:
                r.close_profit = round(total * ((r.exec_lot or 0) or 1) / lots, 2)
                r.raw = dict(r.raw or {}, estimated=False)
        s.commit()
    return "✅ Rettet\n\n" + trade_text(str(group[0].id))


def trade_text(arg: str) -> str:
    """/handel <nr>: hele historien om én handel."""
    from app.ea_bridge import _close_text, _group  # lokal import
    try:
        sig_id = int(arg.lstrip("#"))
    except ValueError:
        return "Skriv /handel <nr>, f.eks. /handel 55 (se /handler)"
    reg = registry.get()
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        if not sig or sig.exec_status != "FILLED":
            return f"Fant ingen tatt handel #{sig_id}."
        group = _group(s, sig)
        s.expunge_all()
    strat, acc = reg.strategy(group[0].strategy_id), reg.account(group[0].account_id)
    if not acc:
        return f"Handel #{sig_id}: kontoen finnes ikke lenger."
    if any(r.closed_at is None for r in group):
        m = group[0]
        from app import rounds  # lokal import: rounds importerer denne modulen
        if rounds.is_round(m):
            return rounds.open_text(strat, acc, m)
        return (f"{html.escape(strat.name if strat else '?')} · {html.escape(acc.name)}\n"
                f"🟡 Handel #{m.id} er fortsatt åpen\n\n{html.escape(m.signal or '')} {m.exec_lot or 0:g} lot · "
                f"entry {m.exec_price} · SL {m.cur_sl if m.cur_sl is not None else m.exec_sl} · "
                f"TP {m.cur_tp if m.cur_tp is not None else m.exec_tp}")
    return _close_text(strat, acc, group) + f"\n🕒 Åpnet {oslo(group[0].exec_at)} · lukket {oslo(group[0].closed_at)}"


# Små forklaringer på hvorfor en innstilling finnes (vises i kursiv i /strategier).
_WHY = {
    "Kun 1 handel per dag": "kun åpningen har fordelen",
    "TP 10R": "lar de store dagene løpe",
    "påfyll": "mer på vinnerne, hovedtraden er da risikofri",
    "trailing SL fra +5R": "sikrer gevinst på store dager",
    "lukkes kl. 16:00": "ingen posisjon over natten",
    "halv risiko ved 5 % DD": "mindre tap i dårlige perioder",
    "Trailing SL fra +2R": "sikrer gevinst, lar vinnere gå",
}
_MGMT_ICON = {"Kun 1 handel": "🔂", "TP": "🎯", "påfyll": "➕", "trailing": "📈", "Trailing": "📈",
              "lukkes": "🕓", "halv risiko": "📉", "BE": "🎯", "Av:": "🎯"}


def _why(part: str) -> str:
    """Forklaringen på egen linje under regelen, så den ikke brekker midt i (mobil)."""
    for k, v in _WHY.items():
        if k.lower() in part.lower():
            return f"\n<i>({v})</i>"
    return ""


def _mgmt_lines(strat: registry.Strategy) -> list[str]:
    """Trade management som én linje per regel, med en kort forklaring der det hjelper."""
    text = _mgmt_line(strat)
    parts = [p.strip() for p in text.replace(" + ", ", ").split(", ") if p.strip()]
    # "Trailing SL fra +2R, 1,5R bak, TP 3R": "1,5R bak" hører til linjen over
    merged: list[str] = []
    for p in parts:
        if merged and p[0].isdigit() and "bak" in p:
            merged[-1] += f", {p}"
        else:
            merged.append(p)
    out = []
    for p in merged:
        icon = next((v for k, v in _MGMT_ICON.items() if p.startswith(k)), "•")
        p = p[0].upper() + p[1:]
        out.append(f"{icon} {html.escape(p)}{_why(p)}")
    return out


# Hva som gjør et oppsett til A, B eller C (SMT_EMA.mq5 v3.50+, InpMultA/B/C).
_ABC_WHY = {
    "A": "SMT-bias siste 4 t, ikke i 1H-sone, ikke London",
    "B": "resten",
    "C": "i 1H-sone eller i London-økta (02-08 NY)",
}


def _abc_lines(strat: registry.Strategy) -> list[str]:
    """A/B/C-kategoriene med risiko per kategori, for strategier med abc: true (/strategier)."""
    if not strat.abc:
        return []
    from app.ea_bridge import abc_of  # lokal import: ea_bridge importerer denne modulen
    rep = abc_of(strat.id)
    on, mults = rep if rep else (True, (1.5, 1.0, 0.5))
    if not on:
        return ["", "⚠️ A/B/C er AV i EA-en (lik risiko)", "<i>(sett InpABC = true)</i>"]
    rp = strat.risk_pct or 0.5
    out = ["", "⚖️ <b>A/B/C-risiko</b> (etter oppsett)"]
    for (cat, why), icon, m in zip(_ABC_WHY.items(), ("🟢", "🟡", "🟠"), mults):
        out += ["", f"{icon} <b>{cat}</b> · {_pct(rp * m)} % ({m:g}x)", f"<i>{why}</i>"]
    if strat.atr_risk:
        out += ["", "📈 <b>× ATR</b> (SMT-EMA-4)",
                "<i>H1-ATR over 1,1 × medianen siste 20 dager, eller 15–18 norsk tid: × 1,25. Ellers × 0,5.</i>"]
    return out


def strategies_text() -> str:
    """Alle strategiene per konto, med risikokontrollen som er aktiv. Kort og uten innrykk (mobil)."""
    reg = registry.get()
    parts = ["⚙️ <b>STRATEGIER</b>\n" + LINE]
    for n, acc in enumerate(reg.accounts.values(), 1):
        g = acc.guards
        lines = [f"{_num(n)} {_account_head(acc)}"]
        if g.daily_loss_pct is not None or g.max_loss_pct is not None:
            stop_d = f"{g.stop_daily_pct:g}" if g.stop_daily_pct is not None else "-"
            stop_m = f"{g.stop_max_pct:g}" if g.stop_max_pct is not None else "-"
            lines.append(f"🛡 Kontovakt stopper nye: {stop_d} % dag / {stop_m} % totalt")
            if g.flatten_daily_pct is not None or g.flatten_max_pct is not None:
                fd = f"{g.flatten_daily_pct:g}" if g.flatten_daily_pct is not None else "-"
                fm = f"{g.flatten_max_pct:g}" if g.flatten_max_pct is not None else "-"
                lines.append(f"🚨 Lukker alt: {fd} % / {fm} %")
            lines.append(f"📏 Grense: {g.daily_loss_pct or 0:g} % dag / {g.max_loss_pct or 0:g} % totalt")
            lines.append("<i>Vakta stopper før grensen nås</i>")
        else:
            lines.append("🛡 Kontovakt: av")
        strats = reg.strategies_for(acc.id)
        if not strats:
            lines += ["", NO_EA]
        for st in strats:
            on = "✅ PÅ" if st.enabled else "⛔ AV"
            risk = f"{st.risk_pct:g} %" if st.risk_pct is not None else f"{st.risk_usd:g} $"
            lines += ["", f"<b>{html.escape(st.name)}</b> · {st.id} · {on}",
                      "", f"💰 Risiko: opptil {risk} per runde" if st.rounds else f"💰 Risiko: {risk} per handel"]
            lines += _abc_lines(st)
            if st.max_losses_per_day:
                lines += ["", f"🛑 Maks {st.max_losses_per_day} tap per dag", "<i>(stopper dårlige dager)</i>"]
            lines += ["", "🧭 <b>Risikostyring</b>"] + _mgmt_lines(st)
            if st.report_every == 100 or "SMT" in st.name.upper():
                lines += ["", "⚙️ 5 risikostyringer å velge mellom", "<i>(i EA-en: InpMgmt)</i>"]
        parts.append("\n".join(lines))
    for num, name in _empty_slots(len(reg.accounts) + 1):
        parts.append(f"{num} <i>{html.escape(name) if name else 'Strategi ikke satt opp'}</i>")
    return "\n\n".join(parts[:1]) + "\n\n" + f"\n\n{LINE}\n\n".join(parts[1:])


PHASE = {"ftmo_trial": "Free Trial", "ftmo_p1": "Phase 1", "ftmo_p2": "Phase 2", "ftmo_funded": "Funded"}


def daily_summary_text() -> str:
    """Dagsrapport: én luftig blokk per konto (nummer, navn, fase/demo, i dag, siden start, EA-ene)."""
    reg = registry.get()
    blocks = [f"🗓 <b>Dagsrapport {datetime.now(OSLO).strftime('%d.%m.%Y')}</b>"]
    for i, acc in enumerate(reg.accounts.values()):
        st = guards.get_state(acc.id)
        lv = guards.levels(acc, st)
        num = NUM[i] if i < len(NUM) else "🏦"
        run = lifecycle.current(acc.id)
        ftmo = bool(run and lifecycle.is_ftmo(run.kind))
        init = (run.initial_balance if run else None) or acc.initial_balance
        if ftmo:
            name = f"FTMO {_money(init)}$" if init else acc.name
            dot = lifecycle.STATUS.get(run.status, "").split(" ")[0]
            head = f"{num} <b>{html.escape(name)}</b> · {dot}{PHASE.get(run.kind, '')}"
        else:
            head = f"{num} <b>{html.escape(acc.name)}</b> · [Demo]"
        lines = [head]
        if lv.day_pnl is not None:
            lines.append(f"   I dag: <b>{_money(lv.day_pnl, True)} $</b>")
        per = lifecycle.period_pnl(acc)
        if per is not None:
            pct = f" ({per[0] / init * 100:+.2f} %)" if init else ""
            lines.append(f"   Siden start: <b>{_money(per[0], True)} $</b>{pct}")
        if ftmo and run.status == "active" and acc.guards.daily_loss_pct is not None:
            lines += ["", f"   🛡 Dagstap {lv.day_loss_pct:.2f} / {acc.guards.daily_loss_pct:g} % · "
                          f"{lv.total_loss_pct:.2f} / {acc.guards.max_loss_pct or 0:g} %"]
        strat_lines = []
        for strat in reg.strategies_for(acc.id) + [reg.manual(acc.id)]:
            trades, losses, pnl = guards.strategy_counts(strat, acc)
            if not trades:
                continue
            stats = f"{_trades(trades)} · {losses} tap · <b>{_money(pnl, True)} $</b>"
            if ftmo:
                strat_lines += [f"   • {html.escape(strat.name)}:", f"     {stats}"]
            else:
                strat_lines.append(f"   • {html.escape(strat.name)}: {stats}")
        lines += [""] + (strat_lines or ["   Ingen trades i dag"])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


async def daily_summary_loop() -> None:
    """Sender dagsrapporten én gang per handelsdag (man-fre) kl. DAILY_SUMMARY_TIME (norsk tid)."""
    if not config.DAILY_SUMMARY_TIME:
        return
    try:
        hh, mm = (int(x) for x in config.DAILY_SUMMARY_TIME.split(":"))
    except ValueError:
        log.warning("Ugyldig DAILY_SUMMARY_TIME=%s", config.DAILY_SUMMARY_TIME)
        return
    while True:
        try:
            now = datetime.now(OSLO)
            key = f"daily_summary:{now.date().isoformat()}"
            if now.weekday() >= 5:
                pass  # lørdag/søndag: ingen handelsdag, ingen dagsrapport
            elif (now.hour, now.minute) >= (hh, mm) and get_setting(key) != "1":
                set_setting(key, "1")
                await send(daily_summary_text(), kind="rapport", parse_mode="HTML")
        except Exception:
            log.exception("Dagsrapport feilet")
        await asyncio.sleep(60)


# ---------------- kommandoer ----------------

async def handle_update(update: dict) -> None:
    if "callback_query" in update:
        await _handle_callback(update["callback_query"])
    elif "message" in update:
        await _handle_message(update["message"])


def _set_pause(target: str, value: bool) -> str:
    reg = registry.get()
    word = "PAUSET ⛔" if value else "STARTET ✅"
    if target in ("alle", "all", ""):
        guards.set_paused("all", "", value)
        if not value:
            for acc in reg.accounts.values():
                guards.set_paused("acc", acc.id, False)
            for s in reg.strategies.values():
                guards.set_paused("strat", s.id, False)
        return f"All handel {word}"
    if acc := reg.account(target):
        guards.set_paused("acc", acc.id, value)
        if not value:
            with SessionLocal() as s:
                st = s.get(AccountState, acc.id)
                if st and (st.halted_max or st.halted_day):
                    st.halted_max, st.halted_day = False, None
                    s.commit()
        return f"Konto {acc.name} ({acc.id}) {word}"
    if strat := reg.strategy(target):
        guards.set_paused("strat", strat.id, value)
        return f"Strategi {strat.name} ({strat.id}) {word}"
    return f"Fant ingen konto eller strategi «{target}». Se /strategier."


async def _reply(chat_id: str, text: str, html_mode: bool = False) -> None:
    extra = {"parse_mode": "HTML"} if html_mode else {}
    await call("sendMessage", chat_id=chat_id, text=text[:4000], **extra)


async def _handle_message(msg: dict) -> None:
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = (msg.get("text") or "").strip()
    owner = owner_chat_id()
    parts = text.split()
    cmd = parts[0].split("@")[0].lower() if parts else ""
    arg = parts[1].lower() if len(parts) > 1 else ""

    if cmd == "/start":
        if not owner:
            set_setting("telegram_owner_chat_id", chat_id)
            await _reply(chat_id, f"✅ Du er registrert som eier av boten.\nChat-ID: {chat_id}\n\n{HELP}")
            log.info("Telegram-eier registrert: %s", chat_id)
        elif owner == chat_id:
            await _reply(chat_id, f"Boten er aktiv. Du er eier.\n\n{HELP}")
        else:
            log.warning("Ukjent chat %s proevde /start", chat_id)
            await _reply(chat_id, "Ingen tilgang.")
        return

    if owner != chat_id:
        return

    if cmd in ("/hjelp", "/help"):
        await _reply(chat_id, HELP)
    elif cmd == "/status":
        await _reply(chat_id, status_text(arg or None), True)
    elif cmd == "/pnl":
        await _reply(chat_id, pnl_text(), True)
    elif cmd == "/nyod":
        from app import nyodmon
        days = int(arg) if arg.isdigit() else None
        await _reply(chat_id, nyodmon.report_text(days=days), True)
    elif cmd in ("/stats", "/statistikk"):
        await _reply(chat_id, stats_text(), True)
    elif cmd in ("/accounts", "/alle_kontoer"):
        for part in _chunks(lifecycle.all_accounts_blocks()):
            await _reply(chat_id, part, True)
    elif cmd in ("/trades", "/alle_handler"):
        await _reply(chat_id, all_trades_text(parts[1:]), True)
    elif cmd in ("/konto", "/kontoer"):
        acc = registry.get().account(arg) if arg else None
        if acc:
            await _reply(chat_id, lifecycle.summary_text(acc, lifecycle.ensure(acc)), True)
        else:
            await _reply(chat_id, lifecycle.accounts_text(), True)
    elif cmd in ("/handler", "/historikk"):
        await _reply(chat_id, trades_text(arg or None), True)
    elif cmd == "/handel":
        await _reply(chat_id, trade_text(arg), True)
    elif cmd == "/rett":
        await _reply(chat_id, fix_trade(arg, parts[2] if len(parts) > 2 else "",
                                        parts[3] if len(parts) > 3 else ""), True)
    elif cmd in ("/varsler", "/varsel"):
        text, kb = notify_view()
        await call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)
    elif cmd == "/vakt":
        from app import ea_bridge
        await _reply(chat_id, ea_bridge.vakt_text(), True)
    elif cmd == "/new":
        await _reply(chat_id, lifecycle.new_account(parts[1] if len(parts) > 1 else "",
                                                    parts[2] if len(parts) > 2 else ""))
    elif cmd == "/fase":
        acc = registry.get().account(arg)
        if not acc or len(parts) < 3:
            await _reply(chat_id, "Skriv /fase <konto> <trial|p1|p2|funded|pepperstone>, f.eks. /fase ftmo1 p1")
        else:
            await _reply(chat_id, lifecycle.set_phase(acc, parts[2]))
    elif cmd == "/avslutt":
        acc = registry.get().account(arg)
        if not acc or len(parts) < 3:
            await _reply(chat_id, "Skriv /avslutt <konto> bestått|strøket|avsluttet")
        else:
            await _reply(chat_id, lifecycle.end_manual(acc, parts[2]))
    elif cmd in ("/strategier", "/strategi", "/strategy", "/strategies", "/oppsett"):
        await _reply(chat_id, strategies_text(), True)
    elif cmd in ("/pause", "/stopp"):
        if cmd == "/pause" and not arg:
            await _reply(chat_id, "Skriv /pause <strategi|konto|alle>, f.eks. /pause x1r")
            return
        res = _set_pause(arg if cmd == "/pause" else "alle", True)
        await _reply(chat_id, res + "\nÅpne posisjoner beholder SL/TP.")
    elif cmd in ("/resume", "/handel_paa"):
        if cmd == "/resume" and not arg:
            await _reply(chat_id, "Skriv /resume <strategi|konto|alle>, f.eks. /resume x1r")
            return
        await _reply(chat_id, _set_pause(arg if cmd == "/resume" else "alle", False))
    elif cmd in ("/innskudd", "/uttak"):
        acc = registry.get().account(arg)
        try:
            amt = float(parts[2].replace(",", ".")) if acc and len(parts) > 2 else None
        except ValueError:
            amt = None
        if amt is None:
            await _reply(chat_id, "Skriv /innskudd <konto> <beløp>, f.eks. /innskudd konto2 200 (uttak: /uttak konto2 200)")
        else:
            await _reply(chat_id, lifecycle.deposit(acc, -abs(amt) if cmd == "/uttak" else amt), True)
    elif cmd == "/nystart":
        acc = registry.get().account(arg)
        if not acc:
            ids = ", ".join(registry.get().accounts)
            await _reply(chat_id, f"Skriv /nystart <konto>, f.eks. /nystart konto2 ({ids})")
        else:
            await _reply(chat_id, lifecycle.restart(acc), True)
    elif cmd in ("/nullstill", "/reset"):
        acc = registry.get().account(arg)
        if not acc:
            ids = ", ".join(registry.get().accounts)
            await _reply(chat_id, f"Skriv /nullstill <konto>, f.eks. /nullstill ftmo1 ({ids})")
        else:
            st = guards.reset_account(acc)
            bal = f"{_money(st.balance)} $" if st and st.balance is not None else "neste balanse fra EA-en"
            await _reply(chat_id, f"🔄 {acc.name} nullstilt\n\nDagsstart: {bal}\nTrades, tap og resultat i dag telles fra nå\nDagsstopp og kontostopp er opphevet")
    elif cmd == "/lukk":
        acc = registry.get().account(arg)
        if not acc:
            await _reply(chat_id, "Skriv /lukk <konto> ja, f.eks. /lukk ftmo1 ja")
        elif len(parts) < 3 or parts[2].lower() != "ja":
            await _reply(chat_id, f"Dette lukker ALLE posisjoner på {acc.name}. Skriv /lukk {acc.id} ja for å bekrefte.")
        else:
            guards.request_flatten(acc)
            res = f"🚨 {acc.name}: EA-en lukker alle posisjoner ved neste kontakt (innen sekunder)."
            for st in registry.get().strategies_for(acc.id):
                if st.rounds and st.enabled:  # ville ellers åpnet en ny runde med en gang
                    guards.set_paused("strat", st.id, True)
                    res += f"\n⛔ {st.name} er satt på pause. Start igjen med /resume {st.id}"
            await _reply(chat_id, res)
    elif cmd == "/siste":
        with SessionLocal() as s:
            q = s.query(Signal)
            if arg:
                q = q.filter(Signal.strategy_id == arg)
            rows = q.order_by(Signal.id.desc()).limit(8).all()
        if not rows:
            body = "Ingen signaler enda."
        else:
            body = "\n".join(
                f"#{r.id} {oslo(r.received_at, '%d.%m %H:%M')} {r.strategy_id or '?'} {r.signal} "
                f"{r.event or ''} {_fmt_price(r.price)} [{r.exec_status or r.status}]".replace("  ", " ")
                for r in rows)
        await _reply(chat_id, body)


async def _handle_callback(cq: dict) -> None:
    chat_id = str(cq.get("message", {}).get("chat", {}).get("id", ""))
    if chat_id != owner_chat_id():
        await call("answerCallbackQuery", callback_query_id=cq["id"], text="Ingen tilgang")
        return
    data = cq.get("data", "")
    if data.startswith("nv:"):
        kind = data[3:]
        if kind in NOTIFY:
            on = toggle_notify(kind)
            text, kb = notify_view()
            await call("answerCallbackQuery", callback_query_id=cq["id"],
                       text=f"{NOTIFY[kind].split(' ', 1)[1]}: {'PÅ' if on else 'AV'}")
            await call("editMessageText", chat_id=chat_id, message_id=cq["message"]["message_id"],
                       text=text, parse_mode="HTML", reply_markup=kb)
        return
    try:
        action, sid = data.split(":", 1)
        sig_id = int(sid)
    except ValueError:
        return

    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        if not sig:
            await call("answerCallbackQuery", callback_query_id=cq["id"], text="Fant ikke signalet")
            return
        if sig.status != "NEW":
            await call("answerCallbackQuery", callback_query_id=cq["id"], text=f"Allerede {sig.status}")
            return
        sig.status = "APPROVED" if action == "approve" else "REJECTED"
        sig.decided_at = datetime.now(timezone.utc)
        s.commit()
        log.info("Signal #%s %s via Telegram", sig.id, sig.status)
        await call("answerCallbackQuery", callback_query_id=cq["id"],
                   text="Godkjent ✅" if sig.status == "APPROVED" else "Avvist ❌")
        await call("editMessageText", chat_id=chat_id, message_id=cq["message"]["message_id"],
                   text=signal_text(sig), parse_mode="HTML")
        approved = sig.status == "APPROVED"

    if approved:
        task = asyncio.create_task(_queue_and_report(sig_id, cq["message"]["message_id"]))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
