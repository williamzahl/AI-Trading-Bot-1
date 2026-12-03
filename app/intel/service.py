"""Fundamental Intelligence: samler nyheter, kalender og markedsdata, regner ut
bias for NAS100 og US500 (intraday / swing / lang sikt), varsler på Telegram og
låser dagens bias kl. 15:00 norsk tid (før NY-åpning 15:30).

Handelsdagen nullstilles 22:15 norsk tid (etter US-stengning). Mandag tar med
nyheter fra helgen. Feil her påvirker aldri ordreflyten: alt kjøres isolert.
"""
import asyncio
import html
import logging
import math
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from app.db import SessionLocal
from app.intel import calendar, feeds, llm, market, score
from app.models import IntelBlob, IntelItem

log = logging.getLogger("smt-bot")
OSLO = ZoneInfo("Europe/Oslo")
UTC = timezone.utc

ENABLED = os.getenv("INTEL_ENABLED", "on").strip().lower() in ("on", "true", "1")
ALERTS = os.getenv("INTEL_ALERTS", "on").strip().lower() in ("on", "true", "1")
BRIEF_TIME = os.getenv("INTEL_BRIEF_TIME", "15:00").strip()
POLL_SECONDS = int(os.getenv("INTEL_POLL_SECONDS", "120"))
MAX_ALERTS_PER_HOUR = int(os.getenv("INTEL_MAX_ALERTS_PER_HOUR", "8"))
RESET_HM = (22, 15)
SYMBOLS = {"NAS100": "NQ", "US500": "ES"}
HORIZONS = {"intraday": "1 dag", "swing": "1 uke", "long": "Lang sikt (uker)"}
THRESHOLD = 0.2


# ---------------- lagring ----------------

def get_blob(key: str, default=None):
    with SessionLocal() as s:
        row = s.get(IntelBlob, key)
        return row.data if row else default


def set_blob(key: str, data) -> None:
    with SessionLocal() as s:
        row = s.get(IntelBlob, key)
        if row:
            row.data, row.updated_at = data, datetime.now(UTC)
        else:
            s.add(IntelBlob(key=key, data=data, updated_at=datetime.now(UTC)))
        s.commit()


def store_items(raw: list[feeds.RawItem], silent: bool = False) -> list[IntelItem]:
    """Lagrer nye nyheter med score. Returnerer de nye. silent=True: ingen varsler (oppstart)."""
    now = datetime.now(UTC)
    new: list[IntelItem] = []
    seen: set[str] = set()
    with SessionLocal() as s:
        keys = [r.key for r in raw]
        existing = set(s.scalars(select(IntelItem.id).where(IntelItem.id.in_(keys)))) if keys else set()
        for r in raw:
            if r.key in existing or r.key in seen:
                continue
            seen.add(r.key)
            pub = min(r.published_at.astimezone(UTC), now)
            if now - pub > timedelta(days=14):
                continue
            sc = score.score_text(f"{r.title}. {r.summary}", r.source.weight)
            it = IntelItem(id=r.key, source=r.source.id, source_name=r.source.name, title=r.title[:500],
                           summary=r.summary[:1000] or None, url=r.url[:1000] or None, published_at=pub,
                           fetched_at=now, category=sc.category, tags=", ".join(sc.tags)[:250] or None,
                           score_nq=sc.nq, score_es=sc.es, breaking=score.is_breaking(sc, r.source.priority),
                           alerted=silent)
            s.add(it)
            new.append(it)
        s.commit()
    return new


def items_since(since: datetime, limit: int = 500) -> list[IntelItem]:
    with SessionLocal() as s:
        return list(s.scalars(select(IntelItem).where(IntelItem.published_at >= since)
                              .order_by(IntelItem.published_at.desc()).limit(limit)))


# ---------------- tid ----------------

def session_start(now: datetime | None = None) -> datetime:
    """Start på gjeldende handelsdag: forrige 22:15 norsk tid, helg hoppes over."""
    now = (now or datetime.now(UTC)).astimezone(OSLO)
    start = now.replace(hour=RESET_HM[0], minute=RESET_HM[1], second=0, microsecond=0)
    if now < start:
        start -= timedelta(days=1)
    while start.weekday() >= 5:  # lør/søn -> fredag
        start -= timedelta(days=1)
    return start


def trading_day(now: datetime | None = None) -> str:
    d = session_start(now) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.date().isoformat()


# ---------------- bias ----------------

def _label(x: float) -> str:
    return "LONG" if x >= THRESHOLD else "SHORT" if x <= -THRESHOLD else "NEUTRAL"


def news_component(items: list[IntelItem], field: str, now: datetime, half_life_h: float, scale: float):
    total, count, drivers = 0.0, 0, {}
    for it in items:
        v = getattr(it, field)
        if not v:
            continue
        age_h = max(0.0, (now - it.published_at.replace(tzinfo=it.published_at.tzinfo or UTC)).total_seconds() / 3600)
        w = v * 0.5 ** (age_h / half_life_h)
        total += w
        count += 1
        cat = it.tags.split(",")[0] if it.tags else "Marked"
        drivers[cat] = drivers.get(cat, 0.0) + w
    top = sorted(drivers.items(), key=lambda kv: -abs(kv[1]))[:3]
    why = [f"{k} {'+' if v > 0 else '−'}" for k, v in top if abs(v) >= 0.05]
    return math.tanh(total / scale), count, why


def compute_bias(mkt: dict, events: list[dict], now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    start = session_start(now).astimezone(UTC)
    day_items = items_since(start)
    swing_items = items_since(now - timedelta(days=7), 1000)
    long_items = items_since(now - timedelta(days=14), 2000)

    cal_today = [e for e in events if e.get("surprise") is not None
                 and datetime.fromisoformat(e["time"]) >= start]
    cal_3d = [e for e in events if e.get("surprise") is not None
              and datetime.fromisoformat(e["time"]) >= now - timedelta(days=7)]

    out = {}
    for name, sym in SYMBOLS.items():
        field = "score_nq" if sym == "NQ" else "score_es"
        tech = market.factors(mkt, sym)
        res = {}
        for hz, items, hl, sc, cal, w in (
            ("intraday", day_items, 6, 1.5, cal_today, (0.45, 0.35, 0.20)),
            ("swing", swing_items, 48, 3.0, cal_3d, (0.60, 0.30, 0.10)),
            ("long", long_items, 120, 6.0, [], (0.75, 0.25, 0.0)),
        ):
            m_score, m_why = tech[hz]
            n_score, n_count, n_why = news_component(items, field, now, hl, sc)
            c_score = max(-1.0, min(1.0, sum(e["surprise"] * (1.0 if sym == "NQ" else 0.85) for e in cal)))
            wm, wn, wc = w if m_why else (0.0, w[1], w[2])
            if not cal:
                wc = 0.0
            tot = wm + wn + wc
            val = (m_score * wm + n_score * wn + c_score * wc) / tot if tot else 0.0
            why = list(m_why)
            if n_count:
                why.append(f"{n_count} nyheter: {n_score:+.2f}" + (f" ({', '.join(n_why)})" if n_why else ""))
            for e in cal:
                why.append(f"{e['title']}: {e['actual']} vs {e['forecast']} ({e['surprise']:+.2f})")
            res[hz] = {"score": round(val, 3), "label": _label(val), "market": round(m_score, 3),
                       "news": round(n_score, 3), "calendar": round(c_score, 3) if cal else None, "why": why}
        out[name] = res
    return out


def risk_windows(events: list[dict], now: datetime | None = None, minutes: int = 15) -> list[dict]:
    """Høy-impact hendelser på dagens handelsdag: vinduer EA-en kan stå over."""
    start = session_start(now).astimezone(UTC)
    end = start + timedelta(days=1)
    out = []
    for e in events:
        t = datetime.fromisoformat(e["time"])
        if e["impact"] == "High" and start <= t < end:
            out.append({"title": e["title"], "time": e["time"],
                        "from": (t - timedelta(minutes=minutes)).isoformat(),
                        "to": (t + timedelta(minutes=minutes)).isoformat()})
    return out


def brief_due(now: datetime | None = None) -> bool:
    now = (now or datetime.now(UTC)).astimezone(OSLO)
    try:
        hh, mm = (int(x) for x in BRIEF_TIME.split(":"))
    except ValueError:
        return False
    return now.weekday() < 5 and (hh, mm) <= (now.hour, now.minute) < RESET_HM


def snapshot(now: datetime | None = None) -> dict:
    """Alt siden og EA-en trenger, samlet."""
    now = now or datetime.now(UTC)
    state = get_blob("state", {}) or {}
    day = trading_day(now)
    brief = get_blob(f"brief:{day}")
    return {
        "name": "NASDAQ & S&P500 Fundamental Intelligence",
        "updated": state.get("updated"), "day": day,
        "session_start": session_start(now).astimezone(UTC).isoformat(),
        "locked": bool(brief), "brief_time": BRIEF_TIME,
        "live": state.get("bias") or {}, "brief": brief,
        "risk_windows": state.get("risk_windows", []),
        "events": state.get("events", []), "market": state.get("market", {}),
        "sources": state.get("sources", {}),
    }


# ---------------- tekster ----------------

ARROW = {"LONG": "🟢 LONG", "SHORT": "🔴 SHORT", "NEUTRAL": "⚪ NØYTRAL"}


def _oslo(iso: str, fmt: str = "%H:%M") -> str:
    return datetime.fromisoformat(iso).astimezone(OSLO).strftime(fmt)


def brief_text(bias: dict, windows: list[dict], top: list[IntelItem], day: str) -> str:
    lines = [f"🧭 <b>Bias {datetime.fromisoformat(day).strftime('%d.%m.%Y')}</b> (låst {BRIEF_TIME})"]
    for name, res in bias.items():
        lines.append(f"\n<b>{name}</b>")
        for hz, label in HORIZONS.items():
            r = res.get(hz) or {}
            lines.append(f"{label}: {ARROW.get(r.get('label'), '-')} {r.get('score', 0):+.2f}")
        why = (res.get("intraday") or {}).get("why") or []
        if why:
            lines.append("   " + html.escape(" · ".join(why[:4])))
    if windows:
        lines.append("\n⚠️ <b>Høy-impact i dag</b>")
        for w in windows:
            lines.append(f"{_oslo(w['time'])} {html.escape(w['title'])}")
    if top:
        lines.append("\n📰 <b>Viktigst siden i går</b>")
        for it in top[:5]:
            lines.append(f"{it.score_nq:+.1f} {html.escape(it.title[:140])}")
    return "\n".join(lines)


def alert_text(items: list[IntelItem]) -> str:
    parts = []
    for it in items[:5]:
        arrow = "🔴" if it.score_nq < 0 else "🟢"
        link = f' <a href="{html.escape(it.url)}">lenke</a>' if it.url else ""
        parts.append(f"{arrow} <b>{html.escape(it.source_name or it.source)}</b> · NQ {it.score_nq:+.1f} ES {it.score_es:+.1f}\n"
                     f"{html.escape(it.title[:300])}\n<i>{html.escape(it.ai_note or it.tags or '')}</i>{link}")
    return "🚨 <b>BREAKING</b>\n\n" + "\n\n".join(parts)


def calendar_alert_text(e: dict) -> str:
    s = e["surprise"]
    word = "bearish" if s < 0 else "bullish" if s > 0 else "nøytral"
    return (f"📊 <b>{html.escape(e['title'])}</b> ({_oslo(e['time'])})\n"
            f"Faktisk {e['actual']} · forventet {e['forecast']} · forrige {e.get('previous') or '-'}\n"
            f"→ {word} for indeksene ({s:+.2f})")


def bias_text() -> str:
    snap = snapshot()
    bias = snap["live"]
    if not bias:
        return "Ingen bias ennå. Første innsamling kjører noen minutter etter oppstart."
    lines = [f"🧭 <b>Bias nå</b> (handelsdag {snap['day']}, {'låst ' + BRIEF_TIME if snap['locked'] else 'ikke låst ennå'})"]
    for name, res in bias.items():
        lines.append(f"\n<b>{name}</b>")
        for hz, label in HORIZONS.items():
            r = res.get(hz) or {}
            lines.append(f"{label}: {ARROW.get(r.get('label'), '-')} {r.get('score', 0):+.2f}")
    if snap["locked"]:
        b = snap["brief"]["bias"]
        lines.append("\nLåst 15:00: " + " · ".join(f"{n} {ARROW[b[n]['intraday']['label']]}" for n in b))
    for w in snap["risk_windows"]:
        lines.append(f"⚠️ {_oslo(w['time'])} {html.escape(w['title'])}")
    return "\n".join(lines)


DAYS_NO = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]


def summary_text(now: datetime | None = None) -> str:
    """/bias i nyhetsboten: bias 1 dag og 1 uke, viktigste nyheter og hva som kommer."""
    now = now or datetime.now(UTC)
    snap = snapshot(now)
    bias = snap["live"]
    osl = now.astimezone(OSLO)
    lines = [f"🧭 <b>Bias {DAYS_NO[osl.weekday()]} {osl.strftime('%d.%m')}</b>"
             + (f" (låst {BRIEF_TIME}, live nedenfor)" if snap["locked"] else "")]
    if not bias:
        lines.append("Ingen data ennå. Første innsamling kjører et par minutter etter oppstart.")
    for name, res in bias.items():
        d, w = res.get("intraday") or {}, res.get("swing") or {}
        lines.append(f"\n<b>{name}</b>\n1 dag: {ARROW.get(d.get('label'), '-')} {d.get('score', 0):+.2f}"
                     f"\n1 uke: {ARROW.get(w.get('label'), '-')} {w.get('score', 0):+.2f}")
    why = ((bias.get("NAS100") or {}).get("intraday") or {}).get("why") or []
    if why:
        lines.append("\n<i>" + html.escape(" · ".join(why[:5])) + "</i>")

    top = sorted((i for i in items_since(session_start(now).astimezone(UTC)) if i.score_nq or i.score_es),
                 key=lambda i: -max(abs(i.score_nq), abs(i.score_es)))[:6]
    lines.append("\n📰 <b>Viktigste nyheter siden i går kveld</b>")
    if not top:
        lines.append("Ingen viktige nyheter ennå.")
    for i in top:
        arrow = "🔴" if i.score_nq < 0 else "🟢"
        note = f"\n   <i>{html.escape(i.ai_note)}</i>" if i.ai_note else ""
        lines.append(f"{arrow} {i.published_at.astimezone(OSLO).strftime('%H:%M')} {html.escape(i.title[:160])}{note}")

    events = snap["events"]
    day_end = session_start(now).astimezone(UTC) + timedelta(days=1)
    today = [e for e in events if now <= datetime.fromisoformat(e["time"]) < day_end]
    done = [e for e in events if session_start(now).astimezone(UTC) <= datetime.fromisoformat(e["time"]) < now
            and e.get("actual")]
    week = [e for e in events if datetime.fromisoformat(e["time"]) >= day_end and e["impact"] == "High"]
    lines.append("\n📅 <b>Kommer i dag</b>")
    if not today:
        lines.append("Ingen viktige tall igjen i dag.")
    for e in today:
        mark = "🔴" if e["impact"] == "High" else "🟠"
        fc = f" (forv. {html.escape(e['forecast'])})" if e.get("forecast") else ""
        lines.append(f"{mark} {_oslo(e['time'])} {html.escape(e['title'])}{fc}")
    for e in done:
        s_ = e.get("surprise")
        eff = "" if s_ is None else f" → {'bearish' if s_ < 0 else 'bullish' if s_ > 0 else 'nøytral'}"
        lines.append(f"✅ {_oslo(e['time'])} {html.escape(e['title'])}: {html.escape(e['actual'])} vs {html.escape(e.get('forecast') or '-')}{eff}")
    if week:
        lines.append("\n🗓 <b>Resten av uka (høy impact)</b>")
        for e in week:
            d = datetime.fromisoformat(e["time"]).astimezone(OSLO)
            lines.append(f"{DAYS_NO[d.weekday()][:3]} {d.strftime('%H:%M')} {html.escape(e['title'])}")
    return "\n".join(lines)


def news_text(n: int = 8) -> str:
    items = [i for i in items_since(datetime.now(UTC) - timedelta(hours=24)) if i.score_nq or i.score_es][:n]
    if not items:
        return "Ingen vurderte nyheter siste 24 timer."
    return "📰 <b>Siste vurderte nyheter</b>\n\n" + "\n\n".join(
        f"{'🔴' if i.score_nq < 0 else '🟢'} {i.published_at.astimezone(OSLO).strftime('%H:%M')} "
        f"<b>{html.escape(i.source_name or '')}</b> NQ {i.score_nq:+.1f}\n{html.escape(i.title[:200])}" for i in items)


# ---------------- løkke ----------------

_alert_times: list[datetime] = []


OUTBOX: list[str] = []  # siste meldinger (for egen varslingsbot og tester)


async def _send(text: str) -> None:
    """Nyheter sendes ALDRI til trading-boten, bare til den egne nyhetsboten."""
    from app.intel import newsbot
    OUTBOX.append(text)
    del OUTBOX[:-50]
    await newsbot.send(text)


async def send_alerts(new: list[IntelItem], now: datetime) -> None:
    fresh = [i for i in new if i.breaking and not i.alerted
             and now - i.published_at.replace(tzinfo=i.published_at.tzinfo or UTC) <= timedelta(minutes=60)]
    if not fresh:
        return
    with SessionLocal() as s:
        for i in fresh:
            row = s.get(IntelItem, i.id)
            if row:
                row.alerted = True
        s.commit()
    if not ALERTS:
        return
    _alert_times[:] = [t for t in _alert_times if now - t < timedelta(hours=1)]
    if len(_alert_times) >= MAX_ALERTS_PER_HOUR:
        log.info("Intel: varselgrense nådd, hopper over %d", len(fresh))
        return
    _alert_times.append(now)
    fresh.sort(key=lambda i: -abs(i.score_nq))
    await _send(alert_text(fresh))


def _needs_calendar(state: dict, now: datetime) -> bool:
    last = state.get("calendar_at")
    if not last:
        return True
    age = now - datetime.fromisoformat(last)
    if age >= timedelta(minutes=30):
        return True
    for e in state.get("events", []):  # rett etter en hendelse: sjekk hvert kall til tallet er ute
        t = datetime.fromisoformat(e["time"])
        if timedelta(0) <= now - t <= timedelta(minutes=45) and not e.get("actual"):
            return True
    return False


async def cycle(first: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    state = get_blob("state", {}) or {}
    sources = dict(state.get("sources", {}))

    raw, st = await feeds.fetch_all()
    sources.update(st)
    new = store_items(raw, silent=first)
    if llm.enabled():
        if not first:
            weights = {src.id: src.weight for src in feeds.SOURCES}
            n = await llm.rescore(new, lambda sid: weights.get(sid, 1.0))
            sources["AI (Claude)"] = f"ok ({n} vurdert nå, {llm.MODEL})"
    else:
        sources["AI (Claude)"] = "av (ANTHROPIC_API_KEY mangler, bruker ord-regler)"

    if not state.get("market_at") or now - datetime.fromisoformat(state["market_at"]) >= timedelta(minutes=5):
        mkt, mst = await market.fetch_market()
        sources.update({f"marked:{k}": v for k, v in mst.items()})
        if mkt:
            state["market"], state["market_at"] = mkt, now.isoformat()

    events = state.get("events", [])
    if _needs_calendar(state, now):
        try:
            fresh = await calendar.fetch_ff()
            old = {(e["title"], e["time"]): e for e in events}
            for e in fresh:  # behold faktiske tall vi allerede har funnet
                prev = old.get((e["title"], e["time"]))
                if prev and prev.get("actual") and not e.get("actual"):
                    e["actual"], e["actual_source"] = prev["actual"], prev.get("actual_source")
            events = fresh
            sources["kalender"] = f"ok ({len(events)})"
        except Exception as ex:
            sources["kalender"] = f"{type(ex).__name__}: {str(ex)[:100]}"
        try:
            await calendar.fill_actuals(events, now)
            sources["bls"] = "ok"
        except Exception as ex:
            sources["bls"] = f"{type(ex).__name__}: {str(ex)[:100]}"
        state["calendar_at"] = now.isoformat()

    alerted = set(state.get("cal_alerted", []))
    cal_msgs = []
    for e in events:
        e["surprise"] = calendar.surprise(e)
        k = f"{e['title']}|{e['time']}"
        if e["surprise"] is not None and k not in alerted:
            alerted.add(k)
            if not first and e["impact"] == "High":
                cal_msgs.append(calendar_alert_text(e))
    state["cal_alerted"] = sorted(alerted)[-200:]
    state["events"] = events

    state["bias"] = compute_bias(state.get("market", {}), events, now)
    state["risk_windows"] = risk_windows(events, now)
    state["sources"] = sources
    state["updated"] = now.isoformat()
    set_blob("state", state)

    if not first:
        await send_alerts(new, now)
        if ALERTS:
            for m in cal_msgs:
                await _send(m)

    # 15:00-låsing: én gang per handelsdag, bare hverdager før reset
    day = trading_day(now)
    if brief_due(now) and not get_blob(f"brief:{day}"):
        top = sorted(items_since(session_start(now).astimezone(UTC)), key=lambda i: -abs(i.score_nq))[:5]
        brief = {"day": day, "locked_at": now.isoformat(), "bias": state["bias"],
                 "risk_windows": state["risk_windows"]}
        set_blob(f"brief:{day}", brief)
        await _send(brief_text(state["bias"], state["risk_windows"], top, day))
    return state


def prune(now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    with SessionLocal() as s:
        s.execute(delete(IntelItem).where(IntelItem.published_at < now - timedelta(days=30)))
        s.commit()


async def intel_loop() -> None:
    if not ENABLED:
        log.info("Fundamental Intelligence er av (INTEL_ENABLED)")
        return
    await asyncio.sleep(5)
    first, last_prune = True, None
    while True:
        try:
            await cycle(first)
            first = False
            today = datetime.now(OSLO).date()
            if last_prune != today:
                prune()
                last_prune = today
        except Exception:
            log.exception("Intel-syklus feilet")
        await asyncio.sleep(POLL_SECONDS)
