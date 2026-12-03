"""Valgfri AI-vurdering av nyheter med Claude Haiku 5.5 (billigste modell).

Er av til ANTHROPIC_API_KEY er satt i Render. Da vurderes nye overskrifter i
grupper: retning for NAS100 og US500, kategori, om det er breaking, og en kort
begrunnelse på norsk. Ord-reglene i score.py brukes hvis nøkkelen mangler eller
kallet feiler. Kostnaden holdes nede med et tak per dag (INTEL_AI_MAX_PER_DAY).
"""
import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic

from app.intel.score import RULES

log = logging.getLogger("smt-bot")
MODEL = os.getenv("INTEL_AI_MODEL", "claude-haiku-5-5")
MAX_PER_DAY = int(os.getenv("INTEL_AI_MAX_PER_DAY", "1500"))
BATCH = 25
OSLO = ZoneInfo("Europe/Oslo")

LABELS = {r.category: r.label for r in RULES} | {"macro": "Makro", "other": "Marked"}

SYSTEM = """Du vurderer nyhetsoverskrifter for en daytrader som handler Nasdaq-100 (NQ/NAS100) og S&P 500 (ES/US500).
For hver nyhet: hvilken retning trekker den sannsynligvis indeksene de neste timene?
- nq og es: tall fra -1 (klart bearish) til +1 (klart bullish). 0 = irrelevant eller uklart. De fleste nyheter er 0 eller små.
- Størrelsen er viktigheten: |score| >= 0.6 BARE når nyheten faktisk kan flytte NQ/ES merkbart innen timer (høy).
  0.35-0.6 = middels (relevant, men begrenset effekt). Under 0.35 = lav/støy (analyser, kommentarer, småselskaper, ting som allerede er priset inn).
- En produktlansering, et intervju eller en gjentakelse av kjente standpunkter er lav, selv om teksten nevner toll eller eksportkontroll.
- Teknologifiender (toll, eksportkontroll på chips, antitrust, Kina/Taiwan) treffer NQ hardere enn ES.
- Varm inflasjon, sterke jobbtall og hauk-Fed er bearish (høyere renter). Lettelser (toll utsatt, avtale) er bullish.
- Gamle nyheter, kommentarer og meningsartikler gir lav score. Konkrete beslutninger og overraskende tall gir høy score.
- breaking = true bare hvis nyheten er ny, konkret og sannsynligvis flytter NQ/ES merkbart innen en time.
- note: maks 12 ord på norsk, hvorfor.
- category: velg den som passer best."""

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "nq": {"type": "number"},
                    "es": {"type": "number"},
                    "category": {"type": "string", "enum": sorted(LABELS)},
                    "breaking": {"type": "boolean"},
                    "note": {"type": "string"},
                },
                "required": ["id", "nq", "es", "category", "breaking", "note"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

_used: dict[str, int] = {}
_client: anthropic.AsyncAnthropic | None = None


def enabled() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


def _budget_left() -> int:
    day = datetime.now(OSLO).date().isoformat()
    for k in list(_used):
        if k != day:
            del _used[k]
    return MAX_PER_DAY - _used.get(day, 0)


def _spend(n: int) -> None:
    day = datetime.now(OSLO).date().isoformat()
    _used[day] = _used.get(day, 0) + n


def _clip(x) -> float:
    try:
        return max(-1.0, min(1.0, round(float(x), 2)))
    except (TypeError, ValueError):
        return 0.0


async def classify(batch: list[dict]) -> dict[int, dict]:
    """batch: [{id, source, title, summary}] -> {id: {nq, es, category, label, breaking, note}}"""
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(max_retries=2, timeout=60)
    lines = "\n".join(
        f"[{b['id']}] ({b['source']}) {b['title']}" + (f" — {b['summary'][:300]}" if b.get("summary") else "")
        for b in batch)
    resp = await _client.messages.create(
        model=MODEL,
        max_tokens=4000,
        system=SYSTEM,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": f"Nyheter:\n{lines}"}],
    )
    if resp.stop_reason in ("refusal", "max_tokens"):
        log.info("Intel-AI: stop_reason=%s, bruker ord-regler", resp.stop_reason)
        return {}
    text = next((b.text for b in resp.content if b.type == "text"), "")
    out = {}
    for r in json.loads(text).get("items", []):
        cat = r.get("category") if r.get("category") in LABELS else "other"
        out[int(r["id"])] = {"nq": _clip(r.get("nq")), "es": _clip(r.get("es")), "category": cat,
                             "label": LABELS[cat], "breaking": bool(r.get("breaking")),
                             "note": str(r.get("note") or "")[:280]}
    return out


async def rescore(items: list, weight_of) -> int:
    """Overskriver ord-regel-score med AI-score på nye nyheter. Returnerer antall vurdert."""
    from app.db import SessionLocal
    from app.models import IntelItem

    if not enabled() or not items:
        return 0
    todo = sorted(items, key=lambda i: i.published_at, reverse=True)[:max(0, _budget_left())]
    done = 0
    for start in range(0, len(todo), BATCH):
        chunk = todo[start:start + BATCH]
        batch = [{"id": n, "source": i.source_name or i.source, "title": i.title, "summary": i.summary or ""}
                 for n, i in enumerate(chunk)]
        try:
            res = await classify(batch)
        except anthropic.AuthenticationError:
            log.warning("Intel-AI: ANTHROPIC_API_KEY avvist, bruker ord-regler")
            return done
        except (anthropic.APIError, ValueError, KeyError) as e:
            log.warning("Intel-AI feilet (%s), bruker ord-regler", type(e).__name__)
            continue
        _spend(len(chunk))
        with SessionLocal() as s:
            for n, it in enumerate(chunk):
                r = res.get(n)
                if not r:
                    continue
                w = weight_of(it.source)
                it.score_nq, it.score_es = _clip(r["nq"] * w), _clip(r["es"] * w)
                it.category = r["category"] if r["category"] != "other" else None
                it.tags = r["label"] if r["category"] != "other" else None
                it.breaking = r["breaking"] and max(abs(it.score_nq), abs(it.score_es)) >= 0.35
                it.ai_note = r["note"] or None
                row = s.get(IntelItem, it.id)
                if row:
                    row.score_nq, row.score_es, row.category = it.score_nq, it.score_es, it.category
                    row.tags, row.breaking, row.ai_note = it.tags, it.breaking, it.ai_note
                done += 1
            s.commit()
    return done


# ---------------- samlet analyse (Haiku som analytiker) ----------------

ANALYSIS_MAX_PER_DAY = int(os.getenv("INTEL_AI_ANALYSIS_MAX_PER_DAY", "150"))
_analysis_used: dict[str, int] = {}

ANALYST = """Du er en erfaren makro- og nyhetsanalytiker for en daytrader som handler Nasdaq-100 (NQ/NAS100) og S&P 500 (ES/US500) fra Norge.
Du får markedsdata, Fear & Greed, en modellberegnet bias, Trump-poster, de viktigste nyhetssakene og den økonomiske kalenderen (ForexFactory).
Lag din egen helhetlige vurdering. Modellbiasen er bare ett innspill: vær uenig når nyhetene, Trump eller kalenderen tilsier det.

Regler:
- Retning er et tall fra -1 (klart bearish) til +1 (klart bullish). 0 = ingen klar retning. Bruk sjelden mer enn ±0,7.
- intraday = resten av dagens handelsdag (NY-sesjonen). week = de neste 5 handelsdagene.
- combined = samlet bias for NQ og ES sammen (ikke bare snittet hvis én av dem er tydeligere).
- confidence 0-1: hvor sikker du er. Lav ved motstridende signaler eller når store tall kommer senere i dag.
- Mange artikler om samme sak er ÉN sak. Gamle saker som markedet allerede har priset inn teller lite.
- Trump: vurder om postene er nye konkrete beslutninger (toll, Fed, Kina, selskaper) eller bare retorikk. Retorikk teller lite.
- Kalender: for hver kommende viktig hendelse i dag og resten av uka, si kort hva et varmt/sterkt og et kaldt/svakt tall betyr for NQ/ES,
  sett mot forventning og forrige. Varm inflasjon og sterke jobbtall er normalt bearish (høyere renter), men vurder regimet.
- Fear & Greed: ekstrem frykt kan gi rekyl opp, ekstrem grådighet gjør markedet sårbart. Bruk det som kontekst, ikke som signal alene.
- Skriv kort og konkret på norsk, uten fyllord. Ingen anbefaling om kjøp/salg, bare bias."""

BIAS_SCHEMA = {
    "type": "object",
    "properties": {"nq": {"type": "number"}, "es": {"type": "number"}, "combined": {"type": "number"},
                   "confidence": {"type": "number"}},
    "required": ["nq", "es", "combined", "confidence"],
    "additionalProperties": False,
}

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "intraday": BIAS_SCHEMA,
        "week": BIAS_SCHEMA,
        "headline": {"type": "string", "description": "Én setning: dagens bilde og bias."},
        "drivers": {"type": "array", "items": {"type": "string"}, "description": "3-5 viktigste årsaker, korte."},
        "trump": {"type": "string", "description": "Vurdering av Trump siden i går kveld. Tom hvis ingenting viktig."},
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "when": {"type": "string"},
                               "view": {"type": "string", "description": "Varmt/sterkt vs kaldt/svakt tall: effekt på NQ/ES."}},
                "required": ["title", "when", "view"],
                "additionalProperties": False,
            },
        },
        "flip": {"type": "string", "description": "Hva kan snu biasen i dag."},
        "week_view": {"type": "string", "description": "1-2 setninger om uka."},
    },
    "required": ["intraday", "week", "headline", "drivers", "trump", "events", "flip", "week_view"],
    "additionalProperties": False,
}


def analysis_budget_left() -> int:
    day = datetime.now(OSLO).date().isoformat()
    for k in list(_analysis_used):
        if k != day:
            del _analysis_used[k]
    return ANALYSIS_MAX_PER_DAY - _analysis_used.get(day, 0)


def _bias(b) -> dict:
    b = b if isinstance(b, dict) else {}
    conf = _clip(b.get("confidence"))
    return {"nq": _clip(b.get("nq")), "es": _clip(b.get("es")), "combined": _clip(b.get("combined")),
            "confidence": max(0.0, conf)}


def _s(x, n: int) -> str:
    return str(x or "").strip()[:n]


async def analyze(context: str) -> dict | None:
    """Haiku leser hele bildet og gir sin egen bias (intraday, uke, samlet) med begrunnelse."""
    global _client
    if not enabled() or analysis_budget_left() <= 0:
        return None
    if _client is None:
        _client = anthropic.AsyncAnthropic(max_retries=2, timeout=60)
    try:
        resp = await _client.with_options(timeout=120).messages.create(
            model=MODEL,
            max_tokens=16000,
            system=ANALYST,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}},
            messages=[{"role": "user", "content": context}],
        )
    except anthropic.APIError as e:
        log.warning("Intel-AI analyse feilet (%s)", type(e).__name__)
        return None
    day = datetime.now(OSLO).date().isoformat()
    _analysis_used[day] = _analysis_used.get(day, 0) + 1
    if resp.stop_reason in ("refusal", "max_tokens"):
        log.info("Intel-AI analyse: stop_reason=%s", resp.stop_reason)
        return None
    try:
        r = json.loads(next((b.text for b in resp.content if b.type == "text"), ""))
    except ValueError:
        return None
    return {
        "intraday": _bias(r.get("intraday")), "week": _bias(r.get("week")),
        "headline": _s(r.get("headline"), 300),
        "drivers": [_s(d, 200) for d in (r.get("drivers") or [])[:5] if d],
        "trump": _s(r.get("trump"), 400),
        "events": [{"title": _s(e.get("title"), 80), "when": _s(e.get("when"), 30), "view": _s(e.get("view"), 250)}
                   for e in (r.get("events") or [])[:8] if isinstance(e, dict)],
        "flip": _s(r.get("flip"), 300), "week_view": _s(r.get("week_view"), 400),
        "model": MODEL,
    }
