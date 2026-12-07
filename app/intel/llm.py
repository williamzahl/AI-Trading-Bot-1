"""Valgfri AI-vurdering av nyheter med Claude Haiku 5.5 (billigste modell).

Er av til ANTHROPIC_API_KEY er satt i Render. Da vurderes nye overskrifter i
grupper: retning for NAS100 og US500, kategori, om det er breaking, og en kort
begrunnelse på norsk. Ord-reglene i score.py brukes hvis nøkkelen mangler eller
kallet feiler. Kostnaden holdes nede med et tak per dag (INTEL_AI_MAX_PER_DAY).
"""
import json
import logging
import os
import re
from datetime import datetime, timezone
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
- category: velg den som passer best.
- topic: kort nøkkel på engelsk for den underliggende saken, små bokstaver med bindestrek, 2-5 ord
  (f.eks. "nvidia-china-export-controls", "trump-tariffs-eu", "fed-powell-speech", "us-cpi-november").
  Samme sak fra ulike medier og vinkler skal få SAMME topic. Gjenbruk en eksisterende topic fra listen når den passer.
- move: hvor mye (i prosent, absolutt verdi) nyheten alene sannsynligvis flytter NQ/ES de neste 1-2 timene.
  De aller fleste er 0-0.2. 0.5 eller mer BARE for konkrete, nye beslutninger eller uttalelser som markedet ikke har priset
  (ny toll, rentesignal fra Powell, eksportforbud, uventet avtale). Gjentakelser, intervjuer og meninger er under 0.3.
- Ukjente eller små nettsteder (blogger, kjendis-, krypto- og innholdsfarmer) som bare gjengir eller kommenterer: lav score."""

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
                    "topic": {"type": "string"},
                    "move": {"type": "number"},
                },
                "required": ["id", "nq", "es", "category", "breaking", "note", "topic", "move"],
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


def _topic(x) -> str:
    t = re.sub(r"[^a-z0-9-]+", "-", str(x or "").lower()).strip("-")
    return re.sub(r"-+", "-", t)[:60] or "misc"


def _move(x) -> float | None:
    try:
        return max(0.0, min(10.0, round(abs(float(x)), 2)))
    except (TypeError, ValueError):
        return None


async def classify(batch: list[dict], topics: list[str] | None = None) -> dict[int, dict]:
    """batch: [{id, source, title, summary}] -> {id: {nq, es, category, label, breaking, note, topic}}"""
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
        messages=[{"role": "user", "content": (f"Eksisterende topics (gjenbruk ved samme sak): {', '.join(topics)}\n\n"
                                                if topics else "") + f"Nyheter:\n{lines}"}],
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
                             "note": str(r.get("note") or "")[:280], "topic": _topic(r.get("topic")),
                             "move": _move(r.get("move"))}
    return out


async def rescore(items: list, weight_of, topics: list[str] | None = None) -> int:
    """Overskriver ord-regel-score med AI-score. weight_of(item) gir kilde- og utgivervekt. Returnerer antall vurdert."""
    from app.db import SessionLocal
    from app.models import IntelItem

    if not enabled() or not items:
        return 0
    todo = sorted(items, key=lambda i: i.published_at.replace(tzinfo=None) if i.published_at.tzinfo is None
                  else i.published_at.astimezone(timezone.utc).replace(tzinfo=None), reverse=True)[:max(0, _budget_left())]
    done = 0
    for start in range(0, len(todo), BATCH):
        chunk = todo[start:start + BATCH]
        batch = [{"id": n, "source": i.source_name or i.source, "title": i.title, "summary": i.summary or ""}
                 for n, i in enumerate(chunk)]
        try:
            res = await classify(batch, topics)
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
                w = weight_of(it)
                it.score_nq, it.score_es = _clip(r["nq"] * w), _clip(r["es"] * w)
                it.category = r["category"] if r["category"] != "other" else None
                it.tags = r["label"] if r["category"] != "other" else None
                it.breaking = r["breaking"] and max(abs(it.score_nq), abs(it.score_es)) >= 0.35
                it.ai_note = r["note"] or None
                it.topic = r.get("topic") or "misc"
                it.move_pct = r.get("move")
                if topics is not None and it.topic not in topics:
                    topics.append(it.topic)
                row = s.get(IntelItem, it.id)
                if row:
                    row.score_nq, row.score_es, row.category = it.score_nq, it.score_es, it.category
                    row.tags, row.breaking, row.ai_note, row.topic = it.tags, it.breaking, it.ai_note, it.topic
                    row.move_pct = it.move_pct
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
- Tenk grundig gjennom alt før du svarer, men SKRIV LITE: bare det viktigste av det viktigste. En scalper skal kunne lese alt på 15 sekunder.
  headline maks 15 ord. drivers: 2-3 punkter, maks 10 ord hver. trump, flip og week_view maks 15 ord hver (trump tom hvis ingenting nytt).
  events: bare røde (High) hendelser i dag og i morgen, view maks 15 ord. notes: 2-3 korte, praktiske påminnelser for dagen.
- confidence: høy (0.7+) bare når marked, nyheter og kalender peker samme vei og ingen store tall gjenstår. Middels (0.4-0.7) ved
  noe motstrid. Lav (under 0.4) ved klar motstrid, eller når et stort tall senere i dag kan snu alt.
- Vær ærlig om usikkerhet: motstridende signaler = lav confidence og bias nær 0, ikke en tvungen retning.
- Skriv på norsk, uten fyllord. Ingen anbefaling om kjøp/salg, bare bias."""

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
        "notes": {"type": "array", "items": {"type": "string"},
                  "description": "2-3 praktiske ting en scalper bør huske i dag (tidspunkter, nivåer, hva som kan gi spikes). Maks 10 ord hver."},
        "week_view": {"type": "string", "description": "1-2 setninger om uka."},
    },
    "required": ["intraday", "week", "headline", "drivers", "trump", "events", "flip", "week_view", "notes"],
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


def _short(x, words: int) -> str:
    """Første setning, maks `words` ord (Haiku skriver av og til for mye)."""
    t = re.sub(r"\s+", " ", str(x or "")).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    if m and len(m.group(1).split()) >= 4:
        t = m.group(1)
    w = t.split()
    return " ".join(w[:words]).rstrip(",;:") + ("…" if len(w) > words else "")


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
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}},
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
        "headline": _short(r.get("headline"), 20),
        "drivers": [_short(d, 14) for d in (r.get("drivers") or [])[:3] if d],
        "trump": _short(r.get("trump"), 18),
        "events": [{"title": _s(e.get("title"), 80), "when": _s(e.get("when"), 30), "view": _s(e.get("view"), 250)}
                   for e in (r.get("events") or [])[:8] if isinstance(e, dict)],
        "flip": _short(r.get("flip"), 22), "week_view": _short(r.get("week_view"), 20),
        "notes": [_short(n, 14) for n in (r.get("notes") or [])[:3] if n],
        "model": MODEL,
    }


# ---------------- røde tall: betydning med en gang ----------------

RELEASE = """Du tolker et nettopp publisert amerikansk nøkkeltall for en scalper i NQ og ES.
Sammenlign faktisk med forventet (og forrige, inkludert revisjon hvis oppgitt), og si hva det betyr for NQ og ES de neste minuttene/timene.
Hovedregel: varm inflasjon og sterke jobbtall/lønnsvekst = høyere renter = bearish (NQ mest). Svake tall = rentelette = bullish,
men svært svake tall kan bli lest som resesjonsfrykt. Tall nær forventning = liten effekt.
nq/es: -1 (klart bearish) til +1 (klart bullish). meaning: én setning på norsk, maks 20 ord."""

RELEASE_SCHEMA = {
    "type": "object",
    "properties": {"nq": {"type": "number"}, "es": {"type": "number"}, "meaning": {"type": "string"}},
    "required": ["nq", "es", "meaning"],
    "additionalProperties": False,
}


async def interpret_release(text: str) -> dict | None:
    global _client
    if not enabled():
        return None
    if _client is None:
        _client = anthropic.AsyncAnthropic(max_retries=2, timeout=60)
    try:
        resp = await _client.with_options(timeout=30).messages.create(
            model=MODEL, max_tokens=4000, system=RELEASE,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": RELEASE_SCHEMA}},
            messages=[{"role": "user", "content": text}],
        )
        if resp.stop_reason in ("refusal", "max_tokens"):
            return None
        r = json.loads(next((b.text for b in resp.content if b.type == "text"), ""))
    except (anthropic.APIError, ValueError) as e:
        log.warning("Intel-AI tolkning feilet (%s)", type(e).__name__)
        return None
    return {"nq": _clip(r.get("nq")), "es": _clip(r.get("es")), "meaning": _s(r.get("meaning"), 250)}


# ---------------- /confirm: dobbeltsjekk av siste /bias ----------------

CONFIRM = """Du er en kritisk second opinion for en scalper i NQ og ES. Du får forrige /bias-melding og ferske data.
Sjekk om biasen fortsatt holder: er retningen riktig, er noe overvurdert eller oversett, har noe endret seg siden?
Tenk grundig, skriv lite. verdict: BEKREFTET (holder), JUSTERT (samme retning, annen styrke) eller AVKREFTET (feil retning/bør være nøytral).
intraday: din bias for resten av dagen (-1 til +1) for nq, es og combined, og confidence 0-1.
reasons: 2-3 korte punkter (maks 12 ord hver), viktigst først. Norsk."""

CONFIRM_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["BEKREFTET", "JUSTERT", "AVKREFTET"]},
                   "intraday": BIAS_SCHEMA, "reasons": {"type": "array", "items": {"type": "string"}}},
    "required": ["verdict", "intraday", "reasons"],
    "additionalProperties": False,
}


async def confirm(previous: str, context: str) -> dict | None:
    global _client
    if not enabled():
        return None
    if _client is None:
        _client = anthropic.AsyncAnthropic(max_retries=2, timeout=60)
    try:
        resp = await _client.with_options(timeout=120).messages.create(
            model=MODEL, max_tokens=16000, system=CONFIRM,
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": CONFIRM_SCHEMA}},
            messages=[{"role": "user", "content": f"## Forrige /bias\n{previous}\n\n## Ferske data\n{context}"}],
        )
        if resp.stop_reason in ("refusal", "max_tokens"):
            return None
        r = json.loads(next((b.text for b in resp.content if b.type == "text"), ""))
    except (anthropic.APIError, ValueError) as e:
        log.warning("Intel-AI confirm feilet (%s)", type(e).__name__)
        return None
    v = r.get("verdict") if r.get("verdict") in ("BEKREFTET", "JUSTERT", "AVKREFTET") else "JUSTERT"
    return {"verdict": v, "intraday": _bias(r.get("intraday")), "reasons": [_s(x, 160) for x in (r.get("reasons") or [])[:3]]}
