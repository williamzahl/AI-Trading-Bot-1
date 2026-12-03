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
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from app.db import SessionLocal
from app.intel import calendar, feeds, llm, market, score, stories
from app.models import IntelBlob, IntelItem

log = logging.getLogger("smt-bot")
OSLO = ZoneInfo("Europe/Oslo")
UTC = timezone.utc

ENABLED = os.getenv("INTEL_ENABLED", "on").strip().lower() in ("on", "true", "1")
ALERTS = os.getenv("INTEL_ALERTS", "on").strip().lower() in ("on", "true", "1")
BRIEF_TIME = os.getenv("INTEL_BRIEF_TIME", "15:00").strip()
POLL_SECONDS = int(os.getenv("INTEL_POLL_SECONDS", "30"))  # hver kilde har eget intervall i feeds.py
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
            sc = score.score_text(f"{r.title}. {r.summary}", r.source.weight * feeds.outlet_factor(r.source.url, r.title))
            it = IntelItem(id=r.key, source=r.source.id, source_name=r.source.name, title=r.title[:500],
                           summary=r.summary[:1000] or None, url=r.url[:1000] or None, published_at=pub,
                           fetched_at=now, category=sc.category, tags=", ".join(sc.tags)[:250] or None,
                           score_nq=sc.nq, score_es=sc.es, breaking=score.is_breaking(sc, r.source.priority),
                           alerted=silent)
            s.add(it)
            new.append(it)
        s.commit()
    return new


AI_BACKFILL = int(os.getenv("INTEL_AI_BACKFILL", "75"))  # gamle nyheter uten AI-vurdering per syklus
_SRC = {s.id: s for s in feeds.SOURCES}


def item_weight(it: IntelItem) -> float:
    src = _SRC.get(it.source)
    return (src.weight if src else 1.0) * (feeds.outlet_factor(src.url, it.title) if src else 1.0)


def unscored(now: datetime, exclude: set[str], hours: int = 36) -> list[IntelItem]:
    with SessionLocal() as s:
        rows = s.scalars(select(IntelItem).where(IntelItem.published_at >= now - timedelta(hours=hours),
                                                 IntelItem.topic.is_(None))
                         .order_by(IntelItem.published_at.desc()).limit(AI_BACKFILL + len(exclude)))
        return [r for r in rows if r.id not in exclude][:AI_BACKFILL]


def recent_topics(now: datetime, hours: int = 48, n: int = 60) -> list[str]:
    with SessionLocal() as s:
        rows = s.execute(select(IntelItem.topic).where(IntelItem.published_at >= now - timedelta(hours=hours),
                                                      IntelItem.topic.is_not(None), IntelItem.topic != "misc")
                         .order_by(IntelItem.published_at.desc()).limit(600)).all()
    counts: dict[str, int] = {}
    for (t,) in rows:
        counts[t] = counts.get(t, 0) + 1
    return [t for t, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:n]]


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

AI_WEIGHT = float(os.getenv("INTEL_AI_BIAS_WEIGHT", "0.30"))  # hvor mye Haiku-analysen teller i 1 dag / 1 uke
AI_MAX_AGE = timedelta(minutes=int(os.getenv("INTEL_AI_MAX_AGE_MINUTES", "60")))
COMBINED = "COMBINED"  # samlet NQ+ES


def _label(x: float) -> str:
    return "LONG" if x >= THRESHOLD else "SHORT" if x <= -THRESHOLD else "NEUTRAL"


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def news_component(items: list[IntelItem], field: str, now: datetime, half_life_h: float, conf_k: float):
    """Nyhetsscore som vektet snitt av SAKER (ikke sum av artikler).

    Samme sak fra mange medier telles én gang (litt ekstra vekt for bred dekning).
    Snittet ganges med en sikkerhet som øker med mengden ferske saker, så én enkelt
    nyhet gir lav score, mens mange nyheter ikke lenger presser scoren mot ±1.
    Returnerer (score, antall saker, antall artikler, hoveddrivere).
    """
    scored = [i for i in items if getattr(i, field)]
    groups = stories.cluster(scored)
    num = den = 0.0
    drivers: dict[str, float] = {}
    for g in groups:
        v = sum(getattr(i, field) for i in g) / len(g)
        newest = max(_aware(i.published_at) for i in g)
        age_h = max(0.0, (now - newest).total_seconds() / 3600)
        w = 0.5 ** (age_h / half_life_h) * (1 + 0.25 * math.log(len(g))) * (0.5 + abs(v))
        num += w * v
        den += w
        lead = max(g, key=lambda i: abs(getattr(i, field)))
        cat = lead.tags.split(",")[0].strip() if lead.tags else "Marked"
        drivers[cat] = drivers.get(cat, 0.0) + w * v
    if not den:
        return 0.0, 0, 0, []
    score = (num / den) * (1 - math.exp(-den / conf_k))
    top = sorted(drivers.items(), key=lambda kv: -abs(kv[1]))[:3]
    why = [f"{k} {'+' if v > 0 else '−'}" for k, v in top if abs(v) / den >= 0.05]
    return score, len(groups), len(scored), why


def confidence(ai_conf: float, quant: float, ai_val: float) -> float:
    """Sikkerhet 0-1: Haiku sin egen vurdering (hvor enige marked, nyheter og kalender er, og om store tall gjenstår),
    trukket ned når modellen og Haiku peker hver sin vei."""
    if abs(quant) >= 0.1 and abs(ai_val) >= 0.1 and (quant > 0) != (ai_val > 0):
        ai_conf *= 0.6
    return round(max(0.0, min(1.0, ai_conf)), 2)


def ai_fresh(analysis: dict | None, now: datetime) -> dict | None:
    if not analysis or not analysis.get("at"):
        return None
    return analysis if now - datetime.fromisoformat(analysis["at"]) <= AI_MAX_AGE else None


def compute_bias(mkt: dict, events: list[dict], now: datetime | None = None, analysis: dict | None = None) -> dict:
    now = now or datetime.now(UTC)
    start = session_start(now).astimezone(UTC)
    day_items = items_since(start)
    swing_items = items_since(now - timedelta(days=7), 1000)
    long_items = items_since(now - timedelta(days=14), 2000)
    ai = ai_fresh(analysis, now)

    cal_today = [e for e in events if e.get("surprise") is not None
                 and datetime.fromisoformat(e["time"]) >= start]
    cal_3d = [e for e in events if e.get("surprise") is not None
              and datetime.fromisoformat(e["time"]) >= now - timedelta(days=7)]

    out = {}
    for name, sym in SYMBOLS.items():
        field = "score_nq" if sym == "NQ" else "score_es"
        tech = market.factors(mkt, sym)
        res = {}
        for hz, items, hl, ck, cal, w, ai_key in (
            ("intraday", day_items, 6, 3.0, cal_today, (0.45, 0.35, 0.20), "intraday"),
            ("swing", swing_items, 48, 6.0, cal_3d, (0.60, 0.30, 0.10), "week"),
            ("long", long_items, 120, 10.0, [], (0.75, 0.25, 0.0), None),
        ):
            m_score, m_why = tech[hz]
            n_score, n_stories, n_items, n_why = news_component(items, field, now, hl, ck)
            c_score = max(-1.0, min(1.0, sum(e["surprise"] * (1.0 if sym == "NQ" else 0.85) for e in cal)))
            wm, wn, wc = w if m_why else (0.0, w[1], w[2])
            if not cal:
                wc = 0.0
            tot = wm + wn + wc
            quant = (m_score * wm + n_score * wn + c_score * wc) / tot if tot else 0.0
            why = list(m_why)
            if n_stories:
                why.append(f"{n_stories} saker ({n_items} artikler): {n_score:+.2f}"
                           + (f" ({', '.join(n_why)})" if n_why else ""))
            for e in cal:
                why.append(f"{e['title']}: {e['actual']} vs {e['forecast']} ({e['surprise']:+.2f})")
            ai_val = None
            if ai and ai_key and ai.get(ai_key):
                ai_val = ai[ai_key][sym.lower()]
                why.append(f"AI (Haiku): {ai_val:+.2f}")
            val = quant if ai_val is None else (1 - AI_WEIGHT) * quant + AI_WEIGHT * ai_val
            res[hz] = {"score": round(val, 3), "label": _label(val), "quant": round(quant, 3),
                       "ai": None if ai_val is None else round(ai_val, 3), "market": round(m_score, 3),
                       "news": round(n_score, 3), "news_stories": n_stories, "news_items": n_items,
                       "calendar": round(c_score, 3) if cal else None, "why": why}
        out[name] = res

    comb = {}
    for hz, ai_key in (("intraday", "intraday"), ("swing", "week"), ("long", None)):
        quant = sum(out[n][hz]["quant"] for n in SYMBOLS) / len(SYMBOLS)
        ai_val = ai[ai_key]["combined"] if ai and ai_key and ai.get(ai_key) else None
        val = quant if ai_val is None else (1 - AI_WEIGHT) * quant + AI_WEIGHT * ai_val
        comb[hz] = {"score": round(val, 3), "label": _label(val), "quant": round(quant, 3),
                    "ai": None if ai_val is None else round(ai_val, 3),
                    "confidence": None if ai_val is None else confidence(ai[ai_key]["confidence"], quant, ai_val),
                    "why": [f"NQ {out['NAS100'][hz]['score']:+.2f} · ES {out['US500'][hz]['score']:+.2f}"]}
    out[COMBINED] = comb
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
        "analysis": state.get("analysis"), "fear_greed": state.get("fear_greed"),
        "risk_windows": state.get("risk_windows", []),
        "events": state.get("events", []), "market": state.get("market", {}),
        "sources": state.get("sources", {}),
    }


# ---------------- Haiku-analyse: kontekst ----------------

TRUMP_SOURCES = ("trump", "trump_news", "whitehouse")
TRUMP_PRIMARY = ("trump", "whitehouse")  # egne poster og beslutninger (ikke mediedekning)
ANALYSIS_MINUTES = int(os.getenv("INTEL_AI_ANALYSIS_MINUTES", "15"))


def _fmt_mkt(mkt: dict, fg: dict | None) -> list[str]:
    out = []
    names = {"NQ": "NQ-futures", "ES": "ES-futures", "VIX": "VIX", "TNX": "10-års rente", "DXY": "Dollar (DXY)"}
    for k, label in names.items():
        m = mkt.get(k) or {}
        if not m.get("last"):
            continue
        if k == "TNX":
            bps = m["chg"] * 100 if m.get("chg") is not None and m["last"] < 20 else (m.get("chg") or 0) * 10
            lvl = m["last"] if m["last"] < 20 else m["last"] / 10
            out.append(f"10-års rente: {lvl:.2f} % ({bps:+.1f} bp i dag; NIVÅ høyt/lavt er swing-faktor, "
                       f"ENDRINGEN i bp er intraday-faktor: fallende rente er bullish)")
            continue
        s = f"{label}: {m['last']:,.2f} ({(m.get('chg_pct') or 0):+.2f}% siden oppgjør"
        if m.get("ret5") is not None:
            s += f", 5d {m['ret5']:+.1f}%"
        if m.get("ema20"):
            s += f", {(m['last'] / m['ema20'] - 1) * 100:+.1f}% fra EMA20"
        if m.get("ema200"):
            s += f", {(m['last'] / m['ema200'] - 1) * 100:+.1f}% fra EMA200"
        out.append(s + ")")
    if fg:
        out.append(f"Fear & Greed (CNN): {fg['score']:.0f} ({fg.get('rating') or '-'}), i går {fg.get('prev_close') or '-'}, "
                   f"for en uke siden {fg.get('week_ago') or '-'}")
    return out


def _story_lines(items: list[IntelItem], n: int) -> list[str]:
    groups = stories.cluster([i for i in items if i.score_nq or i.score_es])
    groups.sort(key=lambda g: -max(max(abs(i.score_nq), abs(i.score_es)) for i in g))
    out = []
    for g in groups[:n]:
        lead = max(g, key=lambda i: abs(i.score_nq))
        t = lead.published_at.astimezone(OSLO).strftime("%a %H:%M")
        extra = f" [+{len(g) - 1} kilder]" if len(g) > 1 else ""
        note = f" | AI: {lead.ai_note}" if lead.ai_note else ""
        out.append(f"- {t} ({lead.source_name}) NQ {lead.score_nq:+.1f} ES {lead.score_es:+.1f}: {lead.title[:200]}{extra}{note}")
    return out


def analysis_context(state: dict, now: datetime) -> str:
    start = session_start(now).astimezone(UTC)
    osl = now.astimezone(OSLO)
    day_items = items_since(start)
    parts = [f"Tid nå: {DAYS_NO[osl.weekday()]} {osl.strftime('%d.%m.%Y %H:%M')} norsk tid. "
             f"Handelsdagen startet {session_start(now).strftime('%a %H:%M')}. NY åpner 15:30, bias låses {BRIEF_TIME}."]
    parts.append("\n## Marked\n" + ("\n".join(_fmt_mkt(state.get("market", {}), state.get("fear_greed"))) or "ingen data"))

    bias = state.get("bias") or {}
    if bias:
        lines = []
        for n in SYMBOLS:
            for hz in ("intraday", "swing"):
                r = (bias.get(n) or {}).get(hz) or {}
                lines.append(f"{n} {hz}: modell {r.get('quant', r.get('score', 0)):+.2f} (marked {r.get('market', 0):+.2f}, "
                             f"nyheter {r.get('news', 0):+.2f})")
        parts.append("\n## Modellens bias (regelbasert)\n" + "\n".join(lines))

    trump = [i for i in items_since(now - timedelta(hours=36), 300)
             if i.source in TRUMP_PRIMARY or (i.source in TRUMP_SOURCES and importance(i) != "lav")][:15]
    parts.append("\n## Trump og Det hvite hus (siste 36 t, nyeste først)\n" + ("\n".join(
        f"- {i.published_at.astimezone(OSLO).strftime('%a %H:%M')} ({i.source_name}) NQ {i.score_nq:+.1f}: {i.title[:300]}"
        + (f" — {i.summary[:300]}" if i.summary and i.summary[:60] not in i.title else "")
        for i in trump) or "ingen"))

    parts.append("\n## Viktigste nyhetssaker siden i går kveld\n" + ("\n".join(_story_lines(day_items, 25)) or "ingen"))
    week = [i for i in items_since(now - timedelta(days=7), 1000) if _aware(i.published_at) < start]
    parts.append("\n## Viktigste saker tidligere denne uka\n" + ("\n".join(_story_lines(week, 12)) or "ingen"))

    ev_lines = []
    for e in state.get("events", []):
        t = datetime.fromisoformat(e["time"])
        if t < start - timedelta(days=3):
            continue
        when = t.astimezone(OSLO).strftime("%a %d.%m %H:%M")
        status = (f"FAKTISK {e['actual']}" + (f" (overraskelse {e['surprise']:+.2f})" if e.get("surprise") is not None else "")
                  if e.get("actual") else ("KOMMER" if t > now else "venter på tall"))
        ev_lines.append(f"- {when} [{e['impact']}] {e['title']}: forventet {e.get('forecast') or '-'}, "
                        f"forrige {e.get('previous') or '-'}, {status}")
    parts.append("\n## Økonomisk kalender USA (ForexFactory, norsk tid)\n" + ("\n".join(ev_lines) or "ingen"))
    parts.append("\nGi din vurdering: bias for i dag og for uka, for NQ, ES og samlet.")
    return "\n".join(parts)


def analysis_due(state: dict, now: datetime, force: bool = False) -> bool:
    if not llm.enabled():
        return False
    last = (state.get("analysis") or {}).get("at")
    if force or not last:
        return True
    return now - datetime.fromisoformat(last) >= timedelta(minutes=ANALYSIS_MINUTES)


async def run_analysis(state: dict, now: datetime, sources: dict) -> None:
    res = await llm.analyze(analysis_context(state, now))
    if res:
        res["at"] = now.isoformat()
        state["analysis"] = res
        state.pop("analysis_failed_at", None)
        sources["AI-analyse"] = f"ok ({_oslo(res['at'])}, {res.get('model')})"
    else:
        sources["AI-analyse"] = "feilet eller tak nådd (bruker modellen alene)"
        state["analysis_failed_at"] = now.isoformat()  # ikke prøv igjen hvert 30. sekund


# ---------------- tekster ----------------

ARROW = {"LONG": "🟢 LONG", "SHORT": "🔴 SHORT", "NEUTRAL": "⚪ NØYTRAL"}
DOT = {"LONG": "🟢", "SHORT": "🔴", "NEUTRAL": "⚪"}
DAYS_NO = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]
KEY_EVENTS = r"\b(cpi|ppi|pce|non-farm|nfp|fomc|federal funds|fed chair|powell|unemployment rate|average hourly)\b"


def _oslo(iso: str, fmt: str = "%H:%M") -> str:
    return datetime.fromisoformat(iso).astimezone(OSLO).strftime(fmt)


def _conf(c: float | None) -> str:
    if c is None:
        return ""
    return " · sikkerhet " + ("høy" if c >= 0.67 else "middels" if c >= 0.4 else "lav")


def _line(r: dict) -> str:
    return f"{ARROW.get(r.get('label'), '-')} {r.get('score', 0):+.2f}"


def _ai_view(analysis: dict | None, title: str) -> str | None:
    """Haiku sin vurdering av en kalenderhendelse (matcher på tittel)."""
    if not analysis:
        return None
    evs = analysis.get("events", [])
    for e in evs:
        if e.get("title", "").strip().lower() == title.strip().lower():
            return e.get("view")
    tk = stories.tokens(title)
    for e in evs:
        if tk and tk == stories.tokens(e.get("title", "")):
            return e.get("view")
    return None


def _market_line(mkt: dict, fg: dict | None) -> str:
    bits = []
    nq, vix, tnx, dxy = (mkt.get(k) or {} for k in ("NQ", "VIX", "TNX", "DXY"))
    if nq.get("chg_pct") is not None:
        bits.append(f"NQ {nq['chg_pct']:+.2f}%")
    es = mkt.get("ES") or {}
    if es.get("chg_pct") is not None:
        bits.append(f"ES {es['chg_pct']:+.2f}%")
    if vix.get("last"):
        bits.append(f"VIX {vix['last']:.1f} ({(vix.get('chg_pct') or 0):+.1f}%)")
    if tnx.get("chg") is not None:
        bps = tnx["chg"] * 100 if tnx["last"] < 20 else tnx["chg"] * 10
        lvl = tnx["last"] if tnx["last"] < 20 else tnx["last"] / 10
        bits.append(f"10 år {lvl:.2f}% ({bps:+.1f} bp)")
    if dxy.get("chg_pct") is not None:
        bits.append(f"DXY {dxy['chg_pct']:+.2f}%")
    if fg:
        bits.append(f"Fear &amp; Greed {fg['score']:.0f} ({html.escape(fg.get('rating_no') or '')})")
    return " · ".join(bits)


def day_notes(snap: dict, ai: dict | None, now: datetime) -> list[str]:
    """«Husk i dag»: nyhetsvinduer, volatilitet og Haiku sine praktiske påminnelser."""
    out = []
    for w in snap.get("risk_windows", []):
        if datetime.fromisoformat(w["to"]) >= now:
            out.append(f"{_oslo(w['from'])}–{_oslo(w['to'])}: nyhetsvindu {w['title']}, stå over eller ha tight risiko")
    vix = (snap.get("market") or {}).get("VIX") or {}
    if vix.get("last") and vix["last"] >= 20:
        out.append(f"VIX {vix['last']:.0f}: større svingninger enn normalt, vurder mindre størrelse")
    if snap.get("locked") and snap.get("brief"):
        lb = ((snap["brief"]["bias"].get(COMBINED) or {}).get("intraday") or {}).get("label")
        lv = ((snap["live"].get(COMBINED) or {}).get("intraday") or {}).get("label")
        if lb and lv and lb != lv:
            out.append(f"Live ({lv}) har snudd fra låst bias ({lb}): vær forsiktig med å følge låst retning")
    for n in (ai or {}).get("notes", []):
        out.append(n)
    return out[:5]


def summary_text(now: datetime | None = None, locked_view: bool = False) -> str:
    """/bias i nyhetsboten (og 15:00-meldingen): konklusjon først, så hvorfor, kalender, nyheter og «husk i dag»."""
    now = now or datetime.now(UTC)
    snap = snapshot(now)
    bias = snap["brief"]["bias"] if locked_view and snap["brief"] else snap["live"]
    ai = ai_fresh(snap.get("analysis"), now) or (snap.get("analysis") if locked_view else None)
    osl = now.astimezone(OSLO)
    start = session_start(now).astimezone(UTC)
    head = f"🧭 <b>Bias {DAYS_NO[osl.weekday()]} {osl.strftime('%d.%m')}</b> · {osl.strftime('%H:%M')}"
    if locked_view:
        head += f"\n🔒 Låst {BRIEF_TIME} (dagens fasit før NY-åpning)"
    lines = [head]
    if not bias:
        lines.append("\nIngen data ennå. Første innsamling kjører et par minutter etter oppstart.")
        return "\n".join(lines)

    comb = bias.get(COMBINED) or {}
    d, w = comb.get("intraday") or {}, comb.get("swing") or {}
    lines.append(f"\n<b>SAMLET NQ + ES</b>"
                 f"\nI dag: {_line(d)}{_conf(d.get('confidence'))}"
                 f"\nUke: {_line(w)}{_conf(w.get('confidence'))}")
    if snap["locked"] and not locked_view:
        lb = (snap["brief"]["bias"].get(COMBINED) or {}).get("intraday")
        if lb:
            lines.append(f"🔒 Låst {BRIEF_TIME}: {_line(lb)}")

    for name in SYMBOLS:
        res = bias.get(name) or {}
        d, w = res.get("intraday") or {}, res.get("swing") or {}
        sub = f"  <i>(regler {d.get('quant', 0):+.2f} · Haiku {d['ai']:+.2f})</i>" if d.get('ai') is not None else ""
        lines.append(f"\n<b>{name}</b>"
                     f"\n1 dag: {DOT.get(d.get('label'), '⚪')} {d.get('score', 0):+.2f}{sub}"
                     f"\n1 uke: {DOT.get(w.get('label'), '⚪')} {w.get('score', 0):+.2f}")

    if ai:
        lines.append(f"\n🤖 <b>{html.escape(ai.get('headline', ''))}</b>")
        for x in ai.get("drivers", [])[:3]:
            lines.append(f"• {html.escape(x)}")
        if ai.get("trump"):
            lines.append(f"\n🗣 <b>Trump:</b> {html.escape(ai['trump'])}")
        if ai.get("flip"):
            lines.append(f"\n↩️ <b>Kan snu:</b> {html.escape(ai['flip'])}")

    mline = _market_line(snap["market"], snap.get("fear_greed"))
    if mline:
        bits = mline.split(" · ")
        lines.append("\n📈 <b>Marked</b>\n" + "\n".join(" · ".join(bits[i:i + 2]) for i in range(0, len(bits), 2)))

    trump = [i for i in items_since(start) if i.source in TRUMP_PRIMARY and importance(i) == "høy"]
    for i in sorted(trump, key=lambda i: -abs(i.score_nq))[:2]:
        lines.append(f"🗣 {DOT[_label(i.score_nq)]} {i.published_at.astimezone(OSLO).strftime('%H:%M')} {html.escape(i.title[:140])}")

    events = snap["events"]
    day_end = start + timedelta(days=1)
    today = [e for e in events if now <= datetime.fromisoformat(e["time"]) < day_end]
    done = [e for e in events if start <= datetime.fromisoformat(e["time"]) < now and e.get("actual")]
    week = [e for e in events if datetime.fromisoformat(e["time"]) >= day_end and e["impact"] == "High"]
    lines.append("\n📅 <b>Kommer i dag</b>")
    if not today:
        lines.append("Ingen viktige tall igjen i dag.")
    for e in today:
        mark = "🔴" if e["impact"] == "High" else "🟠"
        fc = []
        if e.get("forecast"):
            fc.append(f"forv. {html.escape(e['forecast'])}")
        if e.get("previous"):
            fc.append(f"forr. {html.escape(e['previous'])}")
        lines.append(f"{mark} {_oslo(e['time'])} {html.escape(e['title'])}" + (f" ({', '.join(fc)})" if fc else ""))
        view = _ai_view(ai, e["title"])
        if view and e["impact"] == "High":
            lines.append(f"   🤖 <i>{html.escape(view)}</i>")
    for e in done:
        s_ = e.get("surprise")
        eff = "" if s_ is None else f" → {'bearish' if s_ < 0 else 'bullish' if s_ > 0 else 'nøytral'}"
        lines.append(f"✅ {_oslo(e['time'])} {html.escape(e['title'])}: {html.escape(e['actual'])} "
                     f"vs {html.escape(e.get('forecast') or '-')}{eff}")
    if week:
        lines.append("\n🗓 <b>Resten av uka (høy impact)</b>")
        for e in week:
            dd = datetime.fromisoformat(e["time"]).astimezone(OSLO)
            fc = f" (forv. {html.escape(e['forecast'])})" if e.get("forecast") else ""
            lines.append(f"{DAYS_NO[dd.weekday()][:3]} {dd.strftime('%H:%M')} {html.escape(e['title'])}{fc}")

    groups = stories.cluster([i for i in items_since(start) if importance(i) != "lav"])
    groups.sort(key=lambda g: -max(max(abs(i.score_nq), abs(i.score_es)) for i in g))
    lines.append("\n📰 <b>Viktigste nyheter siden i går kveld</b>")
    if not groups:
        lines.append("Ingen viktige nyheter.")
    for g in groups[:4]:
        i = max(g, key=lambda x: abs(x.score_nq))
        extra = f" <i>(+{len(g) - 1})</i>" if len(g) > 1 else ""
        lines.append(f"{DOT[_label(i.score_nq)] if abs(i.score_nq) >= THRESHOLD else '⚪'} "
                     f"{i.published_at.astimezone(OSLO).strftime('%H:%M')} {html.escape(i.title[:150])}{extra}")

    notes = day_notes(snap, ai, now)
    if notes:
        lines.append("\n💡 <b>Husk i dag</b>")
        lines += [f"<i>• {html.escape(n)}</i>" for n in notes]
    lines.append("\n<i>Regler = beregnet fra marked, nyheter og kalender. Haiku = AI-vurdering. Bias = 70 % regler + 30 % Haiku.\n"
                 "Sikkerhet = hvor enige signalene er og om store tall gjenstår; lavere når regler og Haiku peker hver sin vei.</i>")
    return "\n".join(lines)


def brief_text(now: datetime | None = None) -> str:
    return summary_text(now, locked_view=True)


def bias_text() -> str:
    return summary_text()


def alert_text(groups: list[list[IntelItem]]) -> str:
    parts = []
    for g in groups[:5]:
        it = max(g, key=lambda i: abs(i.score_nq))
        arrow = "🔴" if it.score_nq < 0 else "🟢"
        link = f' <a href="{html.escape(it.url)}">lenke</a>' if it.url else ""
        extra = f" (+{len(g) - 1} kilder)" if len(g) > 1 else ""
        parts.append(f"{arrow} <b>{html.escape(it.source_name or it.source)}</b>{extra} · NQ {it.score_nq:+.1f} ES {it.score_es:+.1f}\n"
                     f"{html.escape(it.title[:300])}\n<i>{html.escape(it.ai_note or it.tags or '')}</i>{link}")
    return "🚨 <b>BREAKING</b>\n\n" + "\n\n".join(parts)


def calendar_alert_text(e: dict, analysis: dict | None = None) -> str:
    s = e["surprise"]
    word = "bearish" if s < 0 else "bullish" if s > 0 else "nøytral"
    return (f"📊 <b>{html.escape(e['title'])}</b> ({_oslo(e['time'])})\n"
            f"Faktisk {e['actual']} · forventet {e['forecast']} · forrige {e.get('previous') or '-'}\n"
            f"→ {word} for indeksene ({s:+.2f})")


def pre_event_text(evs: list[dict], analysis: dict | None, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    lines = [f"⏰ <b>Om {max(1, round((datetime.fromisoformat(evs[0]['time']) - now).total_seconds() / 60))} min "
             f"({_oslo(evs[0]['time'])})</b>"]
    for e in evs:
        lines.append(f"🔴 {html.escape(e['title'])}: forv. {html.escape(e.get('forecast') or '-')}, "
                     f"forr. {html.escape(e.get('previous') or '-')}")
        view = _ai_view(analysis, e["title"])
        if view:
            lines.append(f"   🤖 <i>{html.escape(view)}</i>")
    lines.append("Nyhetsvindu ±15 min. Tallet kommer her med en gang det er ute.")
    return "\n".join(lines)


def news_text(n: int = 8) -> str:
    items = [i for i in items_since(datetime.now(UTC) - timedelta(hours=24)) if importance(i) != "lav"]
    groups = stories.cluster(items)[:n]
    if not groups:
        return "Ingen nyheter med middels/høy viktighet siste 24 timer. Alt ligger på nettsiden /intel."
    out = []
    for g in groups:
        i = g[0]
        extra = f" (+{len(g) - 1} kilder)" if len(g) > 1 else ""
        note = f"\n<i>{html.escape(i.ai_note)}</i>" if i.ai_note else ""
        out.append(f"{'🔴' if i.score_nq < 0 else '🟢'} {i.published_at.astimezone(OSLO).strftime('%H:%M')} "
                   f"<b>{html.escape(i.source_name or '')}</b>{extra} NQ {i.score_nq:+.1f}\n{html.escape(i.title[:200])}{note}")
    return "📰 <b>Siste nyheter (middels/høy viktighet)</b>\n\n" + "\n\n".join(out)


# ---------------- løkke ----------------

ALERT_MIN = float(os.getenv("INTEL_ALERT_MIN", "0.6"))  # 🚨 med lyd: bare høy viktighet
LOG_MIN = float(os.getenv("INTEL_LOG_MIN", "0.35"))      # 📰 stille logg på Telegram: middels og høy
NEWS_LOG = os.getenv("INTEL_NEWS_LOG", "on").strip().lower() in ("on", "true", "1")  # stille (uten lyd)
NEWS_ALERTS = os.getenv("INTEL_NEWS_ALERTS", "off").strip().lower() in ("on", "true", "1")  # breaking med lyd
NEWS_LOG_MINUTES = int(os.getenv("INTEL_NEWS_LOG_MINUTES", "10"))
PRE_EVENT_MINUTES = int(os.getenv("INTEL_PRE_EVENT_MINUTES", "10"))
_alert_times: list[datetime] = []


OUTBOX: list[str] = []  # siste meldinger (for egen varslingsbot og tester)
PUSHES: list[str] = []  # de av dem som ble sendt med lyd


def importance(i: IntelItem) -> str:
    big = max(abs(i.score_nq or 0), abs(i.score_es or 0))
    return "høy" if big >= ALERT_MIN else "middels" if big >= LOG_MIN else "lav"


async def _send(text: str, silent: bool = False) -> None:
    """Nyheter sendes ALDRI til trading-boten, bare til den egne nyhetsboten."""
    from app.intel import newsbot
    OUTBOX.append(text)
    del OUTBOX[:-50]
    if not silent:
        PUSHES.append(text)
        del PUSHES[:-50]
    await newsbot.send(text, silent=silent)


def news_log_text(groups: list[list[IntelItem]]) -> str:
    out = ["📰 <b>Nyhetslogg</b> (middels/høy)"]
    for g in groups[:10]:
        i = max(g, key=lambda x: abs(x.score_nq))
        extra = f" (+{len(g) - 1})" if len(g) > 1 else ""
        note = f"\n   <i>{html.escape(i.ai_note)}</i>" if i.ai_note else ""
        out.append(f"{'🔴' if i.score_nq < 0 else '🟢'} {i.published_at.astimezone(OSLO).strftime('%H:%M')} "
                   f"NQ {i.score_nq:+.1f} ES {i.score_es:+.1f} · {html.escape(i.title[:160])}{extra}{note}")
    return "\n".join(out)


async def send_news_log(state: dict, now: datetime) -> None:
    """Stille samlemelding (uten lyd) med nye saker av middels/høy viktighet, maks hvert 10. min."""
    last = state.get("news_log_at")
    if not (ALERTS and NEWS_LOG) or (last and now - datetime.fromisoformat(last) < timedelta(minutes=NEWS_LOG_MINUTES)):
        return
    since = datetime.fromisoformat(last) if last else now - timedelta(minutes=NEWS_LOG_MINUTES)
    with SessionLocal() as s:
        items = list(s.scalars(select(IntelItem).where(IntelItem.fetched_at > since)
                               .order_by(IntelItem.published_at.desc()).limit(300)))
    items = [i for i in items if importance(i) != "lav" and now - _aware(i.published_at) <= timedelta(hours=3)]
    state["news_log_at"] = now.isoformat()
    rows = [r for r in (state.get("logged_stories") or []) if now - datetime.fromisoformat(r[1]) < timedelta(hours=12)]
    logged = [(stories.tokens(r[0]), r[2] if len(r) > 2 else None) for r in rows]
    groups = []
    for g in stories.cluster(items):
        tk, tp = stories.tokens(g[0].title), stories.topic_of(g[0])
        if not any((tp and tp == ltp) or (stories.similar(tk, ltk) and not (tp and ltp)) for ltk, ltp in logged):
            groups.append(g)
    state["logged_stories"] = (rows + [[g[0].title, now.isoformat(), stories.topic_of(g[0])] for g in groups])[-200:]
    if groups:
        await _send(news_log_text(groups), silent=True)


async def send_alerts(new: list[IntelItem], now: datetime) -> bool:
    """Breaking-varsler: én melding per sak, aldri samme sak to ganger (6 t). Returnerer True hvis sendt."""
    fresh = [i for i in new if i.breaking and not i.alerted
             and now - _aware(i.published_at) <= timedelta(minutes=60)]
    if not fresh:
        return False
    with SessionLocal() as s:
        for i in fresh:
            row = s.get(IntelItem, i.id)
            if row:
                row.alerted = True
        s.commit()
    if not ALERTS:
        return False
    rows = [r for r in (get_blob("alert_stories", []) or []) if now - datetime.fromisoformat(r[1]) < timedelta(hours=6)]
    sent = [(stories.tokens(r[0]), r[2] if len(r) > 2 else None) for r in rows]
    groups = []
    for g in stories.cluster(sorted(fresh, key=lambda i: -abs(i.score_nq))):
        big = max(max(abs(i.score_nq), abs(i.score_es)) for i in g)
        tk, tp = stories.tokens(g[0].title), stories.topic_of(g[0])
        if big < ALERT_MIN or any((tp and tp == stp) or (stories.similar(tk, stk) and not (tp and stp))
                                  for stk, stp in sent):
            continue
        groups.append(g)
    if not groups:
        return False
    _alert_times[:] = [t for t in _alert_times if now - t < timedelta(hours=1)]
    if len(_alert_times) >= MAX_ALERTS_PER_HOUR:
        log.info("Intel: varselgrense nådd, hopper over %d", len(groups))
        return False
    _alert_times.append(now)
    set_blob("alert_stories", (rows + [[g[0].title, now.isoformat(), stories.topic_of(g[0])] for g in groups])[-100:])
    await _send(alert_text(groups))
    return True


def mark_alerted(new: list[IntelItem]) -> None:
    ids = [i.id for i in new if i.breaking and not i.alerted]
    if not ids:
        return
    with SessionLocal() as s:
        for i in ids:
            row = s.get(IntelItem, i)
            if row:
                row.alerted = True
        s.commit()


def group_by_time(events: list[dict]) -> list[list[dict]]:
    groups: dict[str, list[dict]] = {}
    for e in events:
        groups.setdefault(e["time"], []).append(e)
    return [groups[k] for k in sorted(groups)]


def _deviation(e: dict) -> str:
    a, f = calendar.num(e.get("actual")), calendar.num(e.get("forecast"))
    if a is None or f is None:
        return ""
    d = a - f
    return " · ✅ som forventet" if abs(d) < 1e-9 else f" · {'over' if d > 0 else 'under'} forventet ({d:+g})"


async def release_text(evs: list[dict], state: dict, now: datetime) -> str:
    """Pushvarsel for røde tall: faktisk mot forventet, hva det betyr for NQ/ES, og bias etterpå."""
    lines = [f"🔴 <b>{html.escape(' + '.join(e['title'] for e in evs))}</b> ({_oslo(evs[0]['time'])})"]
    for e in evs:
        lines.append(f"<b>{html.escape(e['title'])}</b>: faktisk <b>{html.escape(e['actual'])}</b> · forv. "
                     f"{html.escape(e.get('forecast') or '-')} · forr. {html.escape(e.get('previous') or '-')}{_deviation(e)}")
    ai = None
    if llm.enabled():
        mline = re.sub(r"<[^>]+>", "", _market_line(state.get("market", {}), state.get("fear_greed")))
        ai = await llm.interpret_release("\n".join(
            f"{e['title']}: faktisk {e['actual']}, forventet {e.get('forecast') or '-'}, forrige {e.get('previous') or '-'}"
            for e in evs) + f"\nMarked før tallet: {mline}")
    if ai:
        nq = ai["nq"]
        word = "bullish" if nq >= 0.2 else "bearish" if nq <= -0.2 else "nøytralt"
        lines.append(f"→ <b>{word}</b> NQ {nq:+.1f} · ES {ai['es']:+.1f}\n🤖 {html.escape(ai['meaning'])}")
    else:
        surp = [e["surprise"] for e in evs if e.get("surprise") is not None]
        if surp:
            s_ = sum(surp) / len(surp)
            lines.append(f"→ {'bearish' if s_ < 0 else 'bullish' if s_ > 0 else 'nøytral'} for indeksene ({s_:+.2f})")
    comb = ((state.get("bias") or {}).get(COMBINED) or {}).get("intraday")
    if comb:
        lines.append(f"Bias nå (NQ+ES): {_line(comb)}")
    return "\n".join(lines)


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


async def confirm_text(now: datetime | None = None) -> str:
    """/confirm: Haiku dobbeltsjekker siste /bias mot ferske data."""
    now = now or datetime.now(UTC)
    if not llm.enabled():
        return "AI er av (ANTHROPIC_API_KEY mangler), så /confirm er ikke tilgjengelig."
    last = get_blob("last_bias")
    if not last:
        text = summary_text(now)
        last = {"text": text, "at": now.isoformat()}
        set_blob("last_bias", last)
    state = get_blob("state", {}) or {}
    res = await llm.confirm(_plain(last["text"])[:6000], analysis_context(state, now))
    if not res:
        return "Haiku svarte ikke nå. Prøv igjen om et minutt."
    icon = {"BEKREFTET": "✅", "JUSTERT": "⚖️", "AVKREFTET": "❌"}[res["verdict"]]
    b = res["intraday"]
    lab = _label(b["combined"])
    lines = [f"{icon} <b>{res['verdict']}</b>: /bias fra {_oslo(last['at'])}",
             f"Haiku nå (NQ+ES i dag): {ARROW[lab]} {b['combined']:+.2f}{_conf(b['confidence'])}",
             f"NQ {b['nq']:+.2f} · ES {b['es']:+.2f}"]
    lines += [f"• {html.escape(r)}" for r in res["reasons"]]
    return "\n".join(lines)


def _needs_calendar(state: dict, now: datetime) -> bool:
    last = state.get("calendar_at")
    if not last:
        return True
    age = now - datetime.fromisoformat(last)
    if age >= timedelta(minutes=30):
        return True
    if age < timedelta(seconds=60):  # aldri oftere enn hvert minutt (ForexFactory/BLS har grenser)
        return False
    for e in state.get("events", []):  # rett etter en hendelse: sjekk hvert minutt til tallet er ute
        t = datetime.fromisoformat(e["time"])
        if timedelta(0) <= now - t <= timedelta(minutes=45) and not e.get("actual"):
            return True
    return False


def pre_event_due(events: list[dict], done: set[str], now: datetime) -> list[dict]:
    out = []
    for e in events:
        t = datetime.fromisoformat(e["time"])
        k = f"{e['title']}|{e['time']}"
        if (e["impact"] == "High" and k not in done and re.search(KEY_EVENTS, e["title"], re.I)
                and timedelta(0) < t - now <= timedelta(minutes=PRE_EVENT_MINUTES)):
            out.append(e)
    return out


async def cycle(first: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    state = get_blob("state", {}) or {}
    sources = dict(state.get("sources", {}))

    raw, st = await feeds.fetch_all()
    sources.update(st)
    new = store_items(raw, silent=first)
    if llm.enabled():
        # nye nyheter + de som aldri er vurdert av AI (etter omstart eller da nøkkelen manglet), nyeste først
        todo = new + [i for i in unscored(now, exclude={i.id for i in new})]
        n = await llm.rescore(todo[:AI_BACKFILL + len(new)], item_weight, recent_topics(now))
        if n or "AI (Claude)" not in sources:
            sources["AI (Claude)"] = f"ok ({n} vurdert sist, {llm.MODEL})"
    else:
        sources["AI (Claude)"] = "av (ANTHROPIC_API_KEY mangler, bruker ord-regler)"

    if not state.get("market_at") or now - datetime.fromisoformat(state["market_at"]) >= timedelta(minutes=5):
        mkt, mst = await market.fetch_market()
        sources.update({f"marked:{k}": v for k, v in mst.items()})
        if mkt:
            state["market"], state["market_at"] = mkt, now.isoformat()
    if not state.get("fg_at") or now - datetime.fromisoformat(state["fg_at"]) >= timedelta(minutes=15):
        fg, fst = await market.fetch_fear_greed()
        sources["fear_greed"] = fst
        state["fg_at"] = now.isoformat()
        if fg:
            state["fear_greed"] = fg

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
    cal_events = []
    for e in events:
        e["surprise"] = calendar.surprise(e)
        k = f"{e['title']}|{e['time']}"
        if e.get("actual") and k not in alerted:
            alerted.add(k)
            if not first and e["impact"] == "High":
                cal_events.append(e)
    state["cal_alerted"] = sorted(alerted)[-200:]
    state["events"] = events

    pre_done = set(state.get("pre_alerted", []))
    pre = [] if first else pre_event_due(events, pre_done, now)
    for e in pre:
        pre_done.add(f"{e['title']}|{e['time']}")
    state["pre_alerted"] = sorted(pre_done)[-100:]

    # bias først med siste analyse, så ny Haiku-analyse når den står for tur (og rett før låsing / etter store tall)
    day = trading_day(now)
    locking = brief_due(now) and not get_blob(f"brief:{day}") and not first
    state["bias"] = compute_bias(state.get("market", {}), events, now, state.get("analysis"))
    state["risk_windows"] = risk_windows(events, now)
    failed = state.get("analysis_failed_at")
    recently_failed = failed and now - datetime.fromisoformat(failed) < timedelta(minutes=ANALYSIS_MINUTES)
    if not first and not recently_failed and analysis_due(state, now, force=bool(cal_events) or locking):
        await run_analysis(state, now, sources)
        state["bias"] = compute_bias(state.get("market", {}), events, now, state.get("analysis"))
    elif not llm.enabled():
        sources["AI-analyse"] = "av (ANTHROPIC_API_KEY mangler)"
    state["sources"] = sources
    state["updated"] = now.isoformat()
    set_blob("state", state)

    if not first:
        if NEWS_ALERTS:
            await send_alerts(new, now)
        else:
            mark_alerted(new)
        await send_news_log(state, now)
        set_blob("state", state)
        if ALERTS:
            # ENESTE push med lyd: røde FF-tall, faktisk mot forventet og hva det betyr
            for group in group_by_time(cal_events):
                await _send(await release_text(group, state, now))
            if pre:
                await _send(pre_event_text(pre, ai_fresh(state.get("analysis"), now), now), silent=True)

    # 15:00-låsing: én gang per handelsdag, bare hverdager før reset (ikke i første syklus etter omstart)
    if locking and not first:
        brief = {"day": day, "locked_at": now.isoformat(), "bias": state["bias"],
                 "risk_windows": state["risk_windows"], "analysis": state.get("analysis")}
        set_blob(f"brief:{day}", brief)
        text = brief_text(now)
        set_blob("last_bias", {"text": text, "at": now.isoformat()})
        await _send(text, silent=True)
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
