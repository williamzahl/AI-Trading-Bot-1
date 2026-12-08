"""Fundamental Intelligence: samler nyheter, kalender og markedsdata, regner ut
bias for NAS100 og US500 (intraday / swing / lang sikt), og låser dagens bias kl. 09:00
New York-tid (15:00 norsk tid det meste av året, 14:00 i ukene da USA og Europa bytter sommertid ulikt). trade_bias() er handels-BIAS-en EA-ene på konto 3 følger.
Telegram-varsler (med lyd) kun for superviktige hendelser, maks INTEL_MAX_ALERTS_PER_DAY per dag.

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
from app.models import BiasSnapshot, IntelBlob, IntelItem, TradeBiasLog

log = logging.getLogger("smt-bot")
OSLO = ZoneInfo("Europe/Oslo")
NY = ZoneInfo("America/New_York")
UTC = timezone.utc

ENABLED = os.getenv("INTEL_ENABLED", "on").strip().lower() in ("on", "true", "1")
ALERTS = os.getenv("INTEL_ALERTS", "on").strip().lower() in ("on", "true", "1")
LOCK_NY = os.getenv("INTEL_LOCK_NY", "09:00").strip()  # låsing i New York-tid (NY-OD-rangen starter 09:00 NY)
POLL_SECONDS = int(os.getenv("INTEL_POLL_SECONDS", "30"))  # hver kilde har eget intervall i feeds.py
MAX_ALERTS_PER_DAY = int(os.getenv("INTEL_MAX_ALERTS_PER_DAY", "6"))  # bare superviktige varsler, med lyd
RESET_HM = (22, 15)
SNAPSHOT_DAYS = int(os.getenv("INTEL_SNAPSHOT_DAYS", "400"))  # hvor lenge BIAS-loggen (bias_snapshot) beholdes
SCORED_NEWS_DAYS = int(os.getenv("INTEL_SCORED_NEWS_DAYS", "120"))  # nyheter med tydelig score (/biastreff per kilde)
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


def _word(x: float) -> str:
    return "bullish" if x > 0 else "bearish" if x < 0 else "nøytral"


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
            if hz == "intraday":
                qw = (1 - AI_WEIGHT) if ai_val is not None else 1.0
                parts = []
                if m_why and tot:
                    parts.append((abs(m_score) * wm / tot * qw, f"Marked {_word(m_score)}: {m_why[0]}"))
                if n_stories and tot:
                    parts.append((abs(n_score) * wn / tot * qw, f"Nyheter {_word(n_score)} ({n_stories} saker"
                                  + (f": {', '.join(n_why[:2])})" if n_why else ")")))
                for e in cal:
                    parts.append((abs(e["surprise"]) * wc / tot * qw if tot else 0,
                                  f"{e['title']} {e['actual']} mot forv. {e['forecast']} ({_word(e['surprise'])})"))
                if ai_val is not None:
                    parts.append((abs(ai_val) * AI_WEIGHT, f"Haiku {_word(ai_val)}"
                                  + (f": {ai['headline']}" if ai.get("headline") else "")))
                res[hz]["reasons"] = [t[:110] for w_, t in sorted(parts, key=lambda p: -p[0]) if w_ > 0.005][:3]
                res[hz]["confidence"] = None if ai_val is None else confidence(ai[ai_key].get("confidence", 0.5), quant, ai_val)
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


def _lock_hm() -> tuple[int, int] | None:
    try:
        hh, mm = (int(x) for x in LOCK_NY.split(":"))
        return hh, mm
    except ValueError:
        return None


def lock_time(now: datetime | None = None) -> str:
    """Låsetidspunktet i norsk tid for dagen, f.eks. «15:00 (09:00 NY)»."""
    now = now or datetime.now(UTC)
    hm = _lock_hm()
    if not hm:
        return "av"
    ny = now.astimezone(NY).replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
    return f"{ny.astimezone(OSLO).strftime('%H:%M')} ({ny.strftime('%H:%M')} NY)"


def brief_due(now: datetime | None = None) -> bool:
    """Låsing kl. 09:00 New York-tid, frem til nullstilling 22:15 norsk tid."""
    now = now or datetime.now(UTC)
    hm = _lock_hm()
    if not hm:
        return False
    ny, osl = now.astimezone(NY), now.astimezone(OSLO)
    # NY-datoen må være handelsdagen: etter midnatt norsk tid er det fortsatt kveld (gårsdagen) i NY,
    # og da skal ikke neste dags BIAS låses (feil 7.-8.12.2026: låst 00:00 norsk tid).
    return (ny.weekday() < 5 and ny.date().isoformat() == trading_day(now)
            and hm <= (ny.hour, ny.minute) and (osl.hour, osl.minute) < RESET_HM)


def valid_lock(locked_at: str | None, day: str) -> bool:
    """En lås teller bare hvis den ble satt på handelsdagens NY-dato etter låsetidspunktet."""
    hm = _lock_hm()
    if not locked_at or not hm:
        return False
    t = datetime.fromisoformat(locked_at).astimezone(NY)
    return t.date().isoformat() == day and (t.hour, t.minute) >= hm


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
        "locked": bool(brief), "brief_time": lock_time(now),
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
             f"Handelsdagen startet {session_start(now).strftime('%a %H:%M')}. NY åpner 09:30 NY-tid, bias låses {lock_time(now)}."]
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
        head += f"\n🔒 Låst {lock_time(now)} (dagens fasit før NY-åpning)"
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
            lines.append(f"🔒 Låst {lock_time(now)}: {_line(lb)}")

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


def calendar_alert_text(e: dict, analysis: dict | None = None) -> str:
    s = e["surprise"]
    word = "bearish" if s < 0 else "bullish" if s > 0 else "nøytral"
    return (f"📊 <b>{html.escape(e['title'])}</b> ({_oslo(e['time'])})\n"
            f"Faktisk {e['actual']} · forventet {e['forecast']} · forrige {e.get('previous') or '-'}\n"
            f"→ {word} for indeksene ({s:+.2f})")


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

ALERT_MIN = float(os.getenv("INTEL_ALERT_MIN", "0.6"))  # «høy viktighet» på siden og i /bias
LOG_MIN = float(os.getenv("INTEL_LOG_MIN", "0.35"))      # «middels viktighet»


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


# ---------------- handels-BIAS (det EA-ene på konto 3 følger) ----------------
# Bygger på intraday-scoren fra compute_bias(). LONG >= +0,25, SHORT <= -0,25, ellers NEUTRAL.
# En ny merkelapp gjelder først når den har holdt seg i 10 min (hysterese), unntatt rett etter en
# superviktig nyhet, da den kan snu straks. «locked» settes 09:00 NY, alt nullstilles 22:15 Oslo.
#
# Sikker regel (7.12.2026): bare en klar MOTSATT bias blokkerer. NEUTRAL og stale (gamle data / feil)
# tillater begge retninger, så strategiene faller tilbake til det backtesten har vist.
# INTEL_BIAS_MODE=shadow (standard): ingenting blokkeres, men «would_block» viser hva filteret ville gjort.
# INTEL_BIAS_MODE=filter: «allow» følger regelen over. EA-er leser allow.long / allow.short.

TRADE_THRESHOLD = float(os.getenv("INTEL_TRADE_THRESHOLD", "0.25"))
TRADE_HOLD = timedelta(minutes=int(os.getenv("INTEL_TRADE_HOLD_MINUTES", "10")))
OVERRIDE_WINDOW = timedelta(minutes=int(os.getenv("INTEL_OVERRIDE_MINUTES", "30")))  # superviktig nyhet kan snu straks
STALE_AFTER = timedelta(minutes=10)


def bias_mode() -> str:
    return "filter" if os.getenv("INTEL_BIAS_MODE", "shadow").strip().lower() == "filter" else "shadow"


def allow_for(label: str, stale: bool, mode: str | None = None) -> tuple[dict, str | None]:
    """(allow, would_block): bare en klar motsatt bias blokkerer; NEUTRAL og stale tillater alt."""
    mode = mode or bias_mode()
    rule = {"long": stale or label != "SHORT", "short": stale or label != "LONG"}
    would = None if stale else "LONG" if label == "SHORT" else "SHORT" if label == "LONG" else None
    return (rule if mode == "filter" else {"long": True, "short": True}), would
RISK_EVENTS = r"\b(cpi|non-farm|nfp|fomc|federal funds|ppi|retail sales)\b"
ALIASES = {"NAS100": "NAS100", "NQ": "NAS100", "US100": "NAS100", "USTEC": "NAS100", "NDX": "NAS100",
           "US500": "US500", "ES": "US500", "SPX500": "US500", "SPX": "US500"}


def trade_label(x: float) -> str:
    return "LONG" if x >= TRADE_THRESHOLD else "SHORT" if x <= -TRADE_THRESHOLD else "NEUTRAL"


def _new_trade(now: datetime) -> dict:
    start = session_start(now).astimezone(UTC).isoformat()
    return {"day": trading_day(now), "updated_at": None, "override_until": None, "override_reason": None,
            "symbols": {s: {"live": {"label": "NEUTRAL", "score": 0.0, "since": start, "confidence": None},
                            "pending": None, "locked": None, "reasons": []} for s in SYMBOLS}}


def update_trade(trade: dict | None, bias: dict, now: datetime, override: str | None = None) -> tuple[dict, list[dict]]:
    """Oppdaterer live-merkelappen med hysterese. Returnerer (ny tilstand, endringer)."""
    if not trade or trade.get("day") != trading_day(now):
        trade = _new_trade(now)
    if override:
        trade["override_until"], trade["override_reason"] = (now + OVERRIDE_WINDOW).isoformat(), override
    ov_until = trade.get("override_until")
    ov = bool(ov_until and now < datetime.fromisoformat(ov_until))
    changes = []
    for sym in SYMBOLS:
        r = (bias.get(sym) or {}).get("intraday") or {}
        t = trade["symbols"][sym]
        score = float(r.get("score") or 0.0)
        raw = trade_label(score)
        reasons = list(r.get("reasons") or [])[:3]
        if ov and trade.get("override_reason"):
            reasons = [f"Superviktig: {trade['override_reason']}"[:110]] + reasons[:2]
        live = t["live"]
        live["score"], live["confidence"], t["reasons"] = round(score, 3), r.get("confidence"), reasons
        if raw == live["label"]:
            t["pending"] = None
            continue
        if not ov:
            p = t.get("pending")
            if not p or p["label"] != raw:
                t["pending"] = {"label": raw, "since": now.isoformat()}
                continue
            if now - datetime.fromisoformat(p["since"]) < TRADE_HOLD:
                continue
        prev = live["label"]
        live["label"], live["since"], t["pending"] = raw, now.isoformat(), None
        changes.append({"symbol": sym, "kind": "live", "from": prev, "label": raw, "score": live["score"],
                        "reasons": reasons, "override": ov})
    trade["updated_at"] = now.isoformat()
    return trade, changes


def lock_trade(trade: dict, now: datetime) -> list[dict]:
    """09:00 NY: låser dagens handels-BIAS (én gang per handelsdag)."""
    changes = []
    for sym, t in trade["symbols"].items():
        if t.get("locked") and valid_lock(t["locked"].get("locked_at"), trade.get("day") or trading_day(now)):
            continue
        t["locked"] = {"label": t["live"]["label"], "score": t["live"]["score"], "locked_at": now.isoformat()}
        changes.append({"symbol": sym, "kind": "locked", "from": None, "label": t["locked"]["label"],
                        "score": t["locked"]["score"], "reasons": t.get("reasons", []), "override": False})
    return changes


def log_trade_changes(changes: list[dict], day: str, now: datetime) -> None:
    if not changes:
        return
    with SessionLocal() as s:
        for c in changes:
            s.add(TradeBiasLog(at=now, day=day, symbol=c["symbol"], kind=c["kind"], label=c["label"],
                               score=c["score"], reasons=" | ".join(c.get("reasons") or [])[:500] or None))
        s.commit()


def trade_history(days: int = 90, now: datetime | None = None) -> list[TradeBiasLog]:
    now = now or datetime.now(UTC)
    with SessionLocal() as s:
        return list(s.scalars(select(TradeBiasLog).where(TradeBiasLog.at >= now - timedelta(days=days))
                              .order_by(TradeBiasLog.at, TradeBiasLog.id)))


def _key_events(events: list[dict]) -> list[tuple[datetime, dict]]:
    return sorted(((datetime.fromisoformat(e["time"]), e) for e in events
                   if re.search(RISK_EVENTS, e.get("title", ""), re.I)), key=lambda x: x[0])


def trade_bias(symbol: str = "NAS100", now: datetime | None = None) -> dict:
    """Dagens handels-BIAS for EA-ene. Kaster aldri unntak: ved feil er stale=true og label NEUTRAL."""
    now = now or datetime.now(UTC)
    sym = ALIASES.get(str(symbol or "").upper().strip(), str(symbol or "").upper().strip())
    try:
        day = trading_day(now)
        if sym not in SYMBOLS:
            raise ValueError(f"ukjent symbol {symbol!r}")
        trade = get_blob("trade") or {}
        state = get_blob("state", {}) or {}
        fresh_day = trade.get("day") == day
        t = (trade.get("symbols") or {}).get(sym) if fresh_day else None
        if not t:
            t = _new_trade(now)["symbols"][sym]
            t["reasons"] = ["Ny handelsdag: venter på første beregning"]
        updated = trade.get("updated_at") if fresh_day else None
        stale = not updated or now - datetime.fromisoformat(updated) > STALE_AFTER
        keys = _key_events(state.get("events", []))
        risk = any(abs(now - tm) <= timedelta(minutes=15) for tm, _ in keys)
        nxt = next(((tm, e) for tm, e in keys if tm > now), None)
        allow, would = allow_for(t["live"]["label"], bool(stale))
        return {
            "day": day, "symbol": sym,
            "live": dict(t["live"]),
            "locked": dict(t["locked"]) if t.get("locked") and valid_lock(t["locked"].get("locked_at"), day) else None,
            "pending": dict(t["pending"]) if t.get("pending") else None,
            "risk_now": risk,
            "next_event": {"title": nxt[1]["title"], "time": nxt[0].astimezone(UTC).isoformat()} if nxt else None,
            "reasons": list(t.get("reasons") or [])[:3],
            "updated_at": updated, "stale": bool(stale),
            "mode": bias_mode(), "allow": allow, "would_block": would,
        }
    except Exception as e:  # aldri unntak ut til trading-boten
        log.warning("trade_bias feilet: %s", e)
        try:
            day = trading_day(now)
        except Exception:
            day = None
        return {"day": day, "symbol": sym, "live": {"label": "NEUTRAL", "score": 0.0, "since": None, "confidence": None},
                "locked": None, "pending": None, "risk_now": False, "next_event": None,
                "reasons": [f"Intel-feil: {type(e).__name__}"[:110]], "updated_at": None, "stale": True,
                "mode": bias_mode(), "allow": {"long": True, "short": True}, "would_block": None}


# ---------------- superviktige varsler (de eneste med lyd) ----------------

VIP_SOURCES = ("trump", "trump_news", "whitehouse", "fed", "musk", "musk_news", "vip_news")
VIP = (r"\b(trump|white house|elon musk|musk|powell|fed chair|federal reserve|fomc|dimon|jpmorgan|bessent|"
       r"treasury secretary|lutnick|commerce secretary|jensen huang|nvidia ceo|huang)\b")
VIP_MIN_MOVE = float(os.getenv("INTEL_VIP_MIN_MOVE", "0.5"))  # Haiku: minst ca. 0,5 % i NQ/ES
VIP_MAX_AGE = timedelta(minutes=60)
CLEAR_MISS = ((r"\bcpi\b", 0.1), (r"non-farm", 50.0), (r"federal funds rate", 0.01))  # «klart» over/under forventet
FF_LINK = "https://www.forexfactory.com/calendar"


def is_vip(i: IntelItem) -> bool:
    return i.source in VIP_SOURCES or bool(re.search(VIP, i.title or "", re.I))


def vip_hits(new: list[IntelItem], state: dict, now: datetime) -> list[IntelItem]:
    """Nye VIP-poster/uttalelser som Haiku tror kan flytte NQ/ES minst ca. 0,5 %. Én per sak (6 t)."""
    cand = [i for i in new if is_vip(i) and (i.move_pct or 0) >= VIP_MIN_MOVE
            and now - _aware(i.published_at) <= VIP_MAX_AGE]
    if not cand:
        return []
    rows = [r for r in (state.get("vip_alerted") or []) if now - datetime.fromisoformat(r[1]) < timedelta(hours=6)]
    sent = [(stories.tokens(r[0]), r[2]) for r in rows]
    out = []
    for g in stories.cluster(sorted(cand, key=lambda i: -(i.move_pct or 0))):
        lead = max(g, key=lambda i: i.move_pct or 0)
        tk, tp = stories.tokens(lead.title), stories.topic_of(lead)
        if any((tp and tp == stp) or (stories.similar(tk, stk) and not (tp and stp)) for stk, stp in sent):
            continue
        out.append(lead)
        sent.append((tk, tp))
        rows.append([lead.title, now.isoformat(), tp])
    state["vip_alerted"] = rows[-100:]
    return out


def clear_miss(e: dict) -> bool:
    a, f = calendar.num(e.get("actual")), calendar.num(e.get("forecast"))
    if a is None or f is None:
        return False
    for pat, step in CLEAR_MISS:
        if re.search(pat, e.get("title", ""), re.I):
            return abs(a - f) >= step - 1e-9
    return False


def _dir(x: float | None) -> str:
    x = x or 0
    return "↑ opp" if x >= 0.15 else "↓ ned" if x <= -0.15 else "→ uklart"


def _bias_change(before: dict, after: dict) -> str:
    return "BIAS " + " · ".join(f"{s} {DOT[before[s]]} {before[s]} → {DOT[after[s]]} {after[s]}" for s in SYMBOLS)


def vip_alert_text(i: IntelItem, before: dict, after: dict) -> str:
    link = f' <a href="{html.escape(i.url)}">lenke</a>' if i.url else ""
    t = _aware(i.published_at).astimezone(OSLO).strftime("%H:%M")
    return (f"🚨 <b>{html.escape(i.source_name or i.source)}</b> {t}: {html.escape(i.title[:220])}{link}\n"
            f"Forventet: NQ {_dir(i.score_nq)} · ES {_dir(i.score_es)} (ca. {i.move_pct:.1f} %)"
            + (f"\n<i>{html.escape(i.ai_note)}</i>" if i.ai_note else "")
            + f"\n{_bias_change(before, after)}")


async def release_text(evs: list[dict], state: dict, before: dict, after: dict) -> str:
    """CPI/NFP/FOMC klart over/under forventet: faktisk mot forventet, retning for NQ/ES og BIAS før → etter."""
    lines = []
    for e in evs:
        lines.append(f"📊 <b>{html.escape(e['title'])}</b> {_oslo(e['time'])}: faktisk <b>{html.escape(e['actual'])}</b> · "
                     f"forv. {html.escape(e.get('forecast') or '-')}{_deviation(e)}")
    lines[-1] += f' <a href="{FF_LINK}">lenke</a>'
    ai = None
    if llm.enabled():
        mline = re.sub(r"<[^>]+>", "", _market_line(state.get("market", {}), state.get("fear_greed")))
        try:
            ai = await llm.interpret_release("\n".join(
                f"{e['title']}: faktisk {e['actual']}, forventet {e.get('forecast') or '-'}, forrige {e.get('previous') or '-'}"
                for e in evs) + f"\nMarked før tallet: {mline}")
        except Exception as ex:
            log.warning("interpret_release feilet: %s", ex)
    if ai:
        lines.append(f"Forventet: NQ {_dir(ai['nq'])} · ES {_dir(ai['es'])}\n🤖 {html.escape(ai['meaning'])}")
    else:
        surp = [e["surprise"] for e in evs if e.get("surprise") is not None]
        s_ = sum(surp) / len(surp) if surp else 0.0
        lines.append(f"Forventet: NQ {_dir(s_)} · ES {_dir(s_ * 0.85)}")
    lines.append(_bias_change(before, after))
    return "\n".join(lines)


def flip_text(trade: dict, before: dict, after: dict) -> str:
    sc = {s: trade["symbols"][s]["live"]["score"] for s in SYMBOLS}
    return (f"↩️ <b>Handels-BIAS snudd</b> etter: {html.escape(trade.get('override_reason') or 'superviktig nyhet')}\n"
            f"Forventet: NQ {_dir(sc['NAS100'])} ({sc['NAS100']:+.2f}) · ES {_dir(sc['US500'])} ({sc['US500']:+.2f})\n"
            f"{_bias_change(before, after)}")


def _alert_budget(state: dict, day: str) -> int:
    a = state.get("alerts") or {}
    return MAX_ALERTS_PER_DAY - (a.get("n", 0) if a.get("day") == day else 0)


async def _push(state: dict, day: str, text: str) -> bool:
    if not ALERTS or _alert_budget(state, day) <= 0:
        if ALERTS:
            log.info("Intel: dagens varselgrense (%d) nådd", MAX_ALERTS_PER_DAY)
        return False
    a = state.get("alerts") or {}
    state["alerts"] = {"day": day, "n": (a.get("n", 0) if a.get("day") == day else 0) + 1}
    await _send(text)
    return True


# ---------------- løkke ----------------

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

    # superviktige hendelser: VIP-uttalelser (Haiku ≥ ca. 0,5 %) og CPI/NFP/FOMC klart over/under forventet
    vips = [] if first else vip_hits(new, state, now)
    cal_hits = [g for g in group_by_time(cal_events) if any(clear_miss(e) for e in g)]
    mark_alerted(new)
    override = None
    if cal_hits:
        e = next(e for e in cal_hits[0] if clear_miss(e))
        override = f"{e['title']} {e['actual']} mot forv. {e.get('forecast') or '-'}"
    elif vips:
        override = f"{vips[0].source_name or vips[0].source}: {vips[0].title[:80]}"

    # bias først med siste analyse, så ny Haiku-analyse når den står for tur (og rett før låsing / etter store tall)
    day = trading_day(now)
    _brief = get_blob(f"brief:{day}")
    locking = brief_due(now) and not (_brief and valid_lock(_brief.get("locked_at"), day)) and not first
    state["bias"] = compute_bias(state.get("market", {}), events, now, state.get("analysis"))
    state["risk_windows"] = risk_windows(events, now)
    failed = state.get("analysis_failed_at")
    recently_failed = failed and now - datetime.fromisoformat(failed) < timedelta(minutes=ANALYSIS_MINUTES)
    if not first and not recently_failed and analysis_due(state, now, force=bool(cal_events or vips) or locking):
        await run_analysis(state, now, sources)
        state["bias"] = compute_bias(state.get("market", {}), events, now, state.get("analysis"))
    elif not llm.enabled():
        sources["AI-analyse"] = "av (ANTHROPIC_API_KEY mangler)"
    state["sources"] = sources
    state["updated"] = now.isoformat()

    # handels-BIAS: hysterese, unntak for superviktige nyheter, låsing 15:00, logg av hver endring
    trade = get_blob("trade")
    if not trade or trade.get("day") != day:
        trade = _new_trade(now)
    before = {s: trade["symbols"][s]["live"]["label"] for s in SYMBOLS}
    trade, changes = update_trade(trade, state["bias"], now, override)
    if brief_due(now):
        changes += lock_trade(trade, now)
    after = {s: trade["symbols"][s]["live"]["label"] for s in SYMBOLS}
    set_blob("trade", trade)
    log_trade_changes(changes, day, now)
    set_blob("state", state)
    try:  # skyggemodus: lagre biasen hvert 2. minutt, så hver trade kan kobles til den i /biasstats
        from app.intel import biasstats
        biasstats.record(trade, state["bias"], now, state.get("market"))
    except Exception:
        log.exception("BIAS-logg feilet")

    if not first:
        # ENESTE meldinger med lyd: superviktige hendelser (maks MAX_ALERTS_PER_DAY per dag)
        for g in cal_hits:
            await _push(state, day, await release_text(g, state, before, after))
        for i in vips:
            await _push(state, day, vip_alert_text(i, before, after))
        flipped = [c for c in changes if c["kind"] == "live" and c["override"]]
        if flipped and not (cal_hits or vips):
            await _push(state, day, flip_text(trade, before, after))
        set_blob("state", state)

    if not first:  # ukentlig /biasstats (fredag kveld, uten lyd)
        try:
            from app.intel import biasstats
            if biasstats.weekly_due(state, now):
                state["biasstats_week"] = biasstats.week_key(now)
                set_blob("state", state)
                await _send(biasstats.report_text(now), silent=True)
                from app.intel import biaseval
                await _send(biaseval.report_text(now), silent=True)
        except Exception:
            log.exception("Ukentlig /biasstats feilet")

    # 09:00 NY-låsing av /bias-teksten: én gang per handelsdag, stille (vises bare på /bias)
    if locking:
        brief = {"day": day, "locked_at": now.isoformat(), "bias": state["bias"],
                 "risk_windows": state["risk_windows"], "analysis": state.get("analysis")}
        set_blob(f"brief:{day}", brief)
        set_blob("last_bias", {"text": brief_text(now), "at": now.isoformat()})
    return state


def prune(now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    with SessionLocal() as s:
        # Vanlige nyheter i 30 dager. Nyheter med tydelig score (|NQ| >= 0,20) beholdes lenger, så
        # /biastreff kan måle hver kilde over hele testperioden; oppsummeringen fjernes for å spare plass.
        old = IntelItem.published_at < now - timedelta(days=30)
        clear = (IntelItem.score_nq >= 0.2) | (IntelItem.score_nq <= -0.2)
        s.execute(delete(IntelItem).where(old, ~clear))
        s.execute(IntelItem.__table__.update().where(old, clear, IntelItem.summary.is_not(None)).values(summary=None))
        s.execute(delete(IntelItem).where(IntelItem.published_at < now - timedelta(days=SCORED_NEWS_DAYS)))
        s.execute(delete(BiasSnapshot).where(BiasSnapshot.at < now - timedelta(days=SNAPSHOT_DAYS)))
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
