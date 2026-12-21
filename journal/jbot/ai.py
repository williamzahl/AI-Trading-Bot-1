"""AI-vurdering per trade med Claude.

Leser trade-data, svarene dine, stegtekstene og ATAS-skjermbildene, og skiller
mellom fakta, din forklaring og AI-ens egen vurdering. Vurderer beslutningen,
ikke resultatet. Hoppes stille over når ANTHROPIC_API_KEY mangler.
"""
import base64
import json
import logging
import os

from jbot import texts as T

log = logging.getLogger("journal")

DEFAULT_MODEL = "claude-opus-5-5"
last_error = ""  # siste feil fra Claude, vises i svaret til sync-skriptet
MAX_IMAGES = 10

SYSTEM = """Du er en streng, rettferdig trading-coach som går gjennom én trade i William sin journal.
Han trader NQ/MNQ og ES/MES (orderflow i ATAS: value area, LVN, absorpsjon, heatmap, MES vs MNQ) og har
EA-er (SMT, NY-OD) på FTMO-kontoer i MT5.

Regler:
- Vurder BESLUTNINGEN og prosessen, ikke resultatet. En taper kan være en god trade, og en vinner kan være
  en dårlig trade. Disiplin-scoren skal ikke påvirkes av P/L.
- Hold tre ting helt adskilt: «fakta» er bare det som står i trade-dataene eller er tydelig synlig i bildene.
  «din_forklaring» er Williams egen begrunnelse, gjengitt nøytralt. «ai_vurdering» er din egen vurdering.
- Ikke finn på noe. Hvis noe ikke kan avgjøres (manglende bilder, tekst, stop osv.), skriv det i «mangler».
- Bildene er ATAS-skjermbilder der William kan ha tegnet sirkler, piler og forklaringer. Les tegningene.
- Skriv på norsk, kort og konkret, uten fyllord. Ingen tankestreker.
"""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["oppsummering", "fakta", "din_forklaring", "ai_vurdering", "fulgte_plan", "disiplin",
                 "styrker", "feil", "neste_gang", "mangler"],
    "properties": {
        "oppsummering": {"type": "string", "description": "Én setning om traden og beslutningen."},
        "fakta": {"type": "array", "items": {"type": "string"},
                  "description": "Objektive fakta fra data og bilder."},
        "din_forklaring": {"type": "string", "description": "Williams begrunnelse, gjengitt nøytralt."},
        "ai_vurdering": {"type": "string", "description": "Din vurdering av beslutningen, 3 til 6 setninger."},
        "fulgte_plan": {"type": "string", "enum": ["ja", "delvis", "nei", "uklart"]},
        "disiplin": {"type": "integer", "description": "1 til 10, uavhengig av P/L."},
        "styrker": {"type": "array", "items": {"type": "string"}},
        "feil": {"type": "array", "items": {"type": "string"}},
        "neste_gang": {"type": "string", "description": "Én konkret ting å gjøre likt eller annerledes."},
        "mangler": {"type": "array", "items": {"type": "string"}},
    },
}

PLAN_LABEL = {"ja": "Ja", "delvis": "Delvis", "nei": "Nei", "uklart": "Uklart"}


def _err(e) -> None:
    """Husk en kort, sikker feiltekst (ingen nøkler) så den kan vises til brukeren."""
    global last_error
    msg = getattr(e, "message", None) or str(e)
    last_error = f"{type(e).__name__}: {msg}"[:300] if not isinstance(e, str) else e[:300]


def api_key() -> str:
    return os.getenv("ANTHROPIC_API_KEY", "").strip()


def enabled() -> bool:
    return bool(api_key())


def model() -> str:
    return os.getenv("JOURNAL_AI_MODEL", "").strip() or DEFAULT_MODEL


def effort() -> str:
    e = os.getenv("JOURNAL_AI_EFFORT", "").strip().lower()
    return e if e in ("low", "medium", "high", "xhigh", "max") else "high"


def _v(x) -> str:
    return "-" if x is None or x == "" else str(x)


def trade_text(t) -> str:
    """Alt vi vet om traden, som tekst. Bildene sendes separat."""
    setups = dict(T.SETUPS)
    emos = {k: v.split(" ", 1)[-1] for k, v in T.EMOTIONS}
    checks = {k: no for k, no, _ in T.CHECKLIST}
    lines = [
        "TRADE-DATA (fakta fra MT5/manuell registrering)",
        f"Symbol: {_v(t.symbol)}  Retning: {_v(t.side)}  Lot: {_v(t.lot)}  Kilde: {_v(t.source)}"
        f"{' (EA magic ' + str(t.magic) + ')' if t.is_ea else ''}",
        f"Entry: {_v(t.entry)}  Exit: {_v(t.exit)}  SL: {_v(t.sl)}  TP: {_v(t.tp)}",
        f"P/L: {_v(t.pnl)} {t.currency or ''}",
        f"Åpnet: {_v(t.opened_at)}  Lukket: {_v(t.closed_at)} (UTC)",
    ]
    if t.entry and t.sl and t.exit:
        risk = abs(t.entry - t.sl)
        if risk:
            r = (t.exit - t.entry) / risk * (1 if (t.side or "").upper() == "LONG" else -1)
            lines.append(f"Resultat i R (fra første SL): {r:+.2f}R")
    lines += [
        "",
        "WILLIAMS SVAR",
        f"Fulgte planen: {'ja' if t.followed_plan else 'nei' if t.followed_plan is False else '-'}",
        f"Setup: {setups.get(t.setup, _v(t.setup))}",
        f"Følelse: {emos.get(t.emotion, _v(t.emotion))}",
        f"Egen karakter (1-5): {_v(t.grade)}",
        "Sjekkliste: " + (", ".join(f"{checks.get(k, k)}={'ja' if v else 'nei'}"
                                     for k, v in (t.checklist or {}).items()) or "-"),
    ]
    steps = t.steps or {}
    for i in range(1, 6):
        s = steps.get(str(i)) or {}
        txt = [x for x in (s.get("texts") or []) + (s.get("captions") or []) if x]
        n = len(s.get("photos") or [])
        if txt or n:
            lines.append(f"Steg {i} ({T.STEPS[i][1]}): {n} bilde(r). " + " | ".join(txt))
    if t.wrong or t.broke or t.differently:
        broke = dict((k, no) for k, no, _ in T.CHECKLIST).get(t.broke, t.broke)
        lines += [f"Hva gikk galt: {_v(t.wrong)}", f"Sjekkpunkt brutt: {_v(broke)}",
                  f"Gjør annerledes: {_v(t.differently)}"]
    for th in t.thoughts or []:
        lines.append(f"Tanke ({th.get('about', '')}): {th.get('text', '')}")
    if t.notes:
        lines.append(f"Notater: {t.notes}")
    return "\n".join(lines)


def _media_type(b: bytes) -> str:
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def build_content(t, photos: dict[str, list[bytes]]) -> list:
    content: list = []
    used = 0
    for k in sorted(photos, key=lambda x: int(x) if str(x).isdigit() else 99):
        for b in photos[k]:
            if used >= MAX_IMAGES:
                break
            i = int(k) if str(k).isdigit() else 0
            content.append({"type": "text", "text": f"Bilde, steg {k}" + (f" ({T.STEPS[i][1]})" if i in T.STEPS else "")})
            content.append({"type": "image", "source": {"type": "base64", "media_type": _media_type(b),
                                                        "data": base64.b64encode(b).decode()}})
            used += 1
    content.append({"type": "text", "text": trade_text(t) +
                    "\n\nGi vurderingen etter skjemaet. Husk: beslutningen, ikke resultatet."})
    return content


def _client():
    import anthropic
    return anthropic.AsyncAnthropic(api_key=api_key(), timeout=300, max_retries=2)


FABLE_MODEL = "claude-fable-5-2"


async def review(t, photos: dict[str, list[bytes]] | None = None, use_model: str | None = None) -> dict | None:
    """Returnerer vurderingen som dict, eller None (ingen nøkkel, avslag eller feil)."""
    if not enabled():
        return None
    try:
        client = _client()
        async with client.beta.messages.stream(
            model=use_model or model(),
            max_tokens=16000,
            system=SYSTEM,
            thinking={"type": "adaptive"},
            output_config={"effort": effort(), "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": build_content(t, photos or {})}],
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            msg = await stream.get_final_message()
    except Exception as e:
        log.exception("AI-vurdering feilet for #%s", t.id)
        _err(e)
        return None
    if msg.stop_reason == "refusal":
        log.warning("AI-vurdering avslått for #%s", t.id)
        return None
    raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    try:
        data = json.loads(raw)
    except ValueError:
        log.warning("AI-vurdering for #%s var ikke gyldig JSON (stop_reason=%s)", t.id, msg.stop_reason)
        return None
    data["_model"] = getattr(msg, "model", None) or use_model or model()
    return data


def short_text(d: dict) -> str:
    """Kort versjon for Telegram (HTML)."""
    from html import escape as e
    out = [f"🤖 <b>AI-vurdering</b>  ·  disiplin {d.get('disiplin', '-')}/10  ·  fulgte plan: "
           f"{PLAN_LABEL.get(d.get('fulgte_plan'), '-')}", "", e(d.get("ai_vurdering", ""))]
    if d.get("feil"):
        out += ["", "<b>Feil:</b>"] + [f"• {e(x)}" for x in d["feil"][:4]]
    if d.get("neste_gang"):
        out += ["", f"<b>Neste gang:</b> {e(d['neste_gang'])}"]
    if d.get("mangler"):
        out += ["", "<i>Mangler: " + e("; ".join(d["mangler"][:3])) + "</i>"]
    return "\n".join(out)[:3900]


# ---------------------------------------------------------------- PDF-import

IMPORT_SYSTEM = SYSTEM + """
Du får en trade-case-PDF som William har laget (ofte på engelsk). Les ut traden og gi samtidig vurderingen.
Bruk bare det som står i PDF-en. Tall du ikke finner settes til null. Tid oppgis i Oslo-tid som ISO 8601
(f.eks. 2026-12-21T04:31:00+01:00). Stegene er 1=15 min kontekst, 2=5 min struktur, 3=1 min MES vs MNQ,
4=heatmap, 5=entry/risiko/target. Hver tekstlinje skrives som «What I saw -> What it means» på språket i PDF-en.
"""

_NUM = {"anyOf": [{"type": "number"}, {"type": "null"}]}
_STR = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_BOOL = {"anyOf": [{"type": "boolean"}, {"type": "null"}]}
TRADE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["symbol", "side", "entry", "exit", "stop", "target", "pnl", "currency", "opened_at", "closed_at",
                 "setup", "title", "followed_plan", "notes", "steps", "checklist"],
    "properties": {
        "symbol": {"type": "string"}, "side": {"type": "string", "enum": ["LONG", "SHORT"]},
        "entry": _NUM, "exit": _NUM, "stop": _NUM, "target": _NUM, "pnl": _NUM, "currency": _STR,
        "opened_at": _STR, "closed_at": _STR,
        "setup": {"type": "string", "enum": [k for k, _ in T.SETUPS]},
        "title": {"type": "string"}, "followed_plan": _BOOL, "notes": {"type": "string"},
        "steps": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["step", "lines"],
            "properties": {"step": {"type": "integer"}, "lines": {"type": "array", "items": {"type": "string"}}}}},
        "checklist": {"type": "object", "additionalProperties": False,
                      "required": [k for k, _, _ in T.CHECKLIST],
                      "properties": {k: _BOOL for k, _, _ in T.CHECKLIST}},
    },
}
IMPORT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["trade", "review"],
                 "properties": {"trade": TRADE_SCHEMA, "review": SCHEMA}}


async def read_pdf(data: bytes) -> dict | None:
    """Les en trade-case-PDF: {"trade": {...}, "review": {...}} eller None."""
    if not enabled():
        return None
    try:
        client = _client()
        async with client.beta.messages.stream(
            model=model(),
            max_tokens=16000,
            system=IMPORT_SYSTEM,
            thinking={"type": "adaptive"},
            output_config={"effort": effort(), "format": {"type": "json_schema", "schema": IMPORT_SCHEMA}},
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.b64encode(data).decode()}},
                {"type": "text", "text": "Les ut traden og gi vurderingen etter skjemaet."}]}],
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            msg = await stream.get_final_message()
    except Exception as e:
        log.exception("PDF-import feilet")
        _err(e)
        return None
    if msg.stop_reason == "refusal":
        _err("Claude avslo forespørselen (refusal)")
        return None
    raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    try:
        d = json.loads(raw)
    except ValueError:
        _err(f"ugyldig JSON (stop_reason={msg.stop_reason})")
        return None
    d["review"]["_model"] = getattr(msg, "model", None) or model()
    return d


# ---------------------------------------------------------------- automatisk trade-case

CASE_SYSTEM = """Du lager William sin trade-case ut fra skjermbildene og teksten han sender (trade-idé, hvorfor han
tok traden, hva han så). Han vil IKKE fylle ut noe selv: du fordeler bildene på de 5 stegene og skriver tekstene.

Stegene (WZ Trade Case):
1 = 15 min kontekst (value area, VAH/VAL, POC, LVN, volumprofil, siste move)
2 = 5 min struktur (footprint, imbalances, delta, range, forsøk, zero prints)
3 = 1 min MES/ES vs MNQ/NQ (SMT, divergens, om indeksene er enige)
4 = Heatmap (likviditet, vegger, resting orders)
5 = Entry, stop, target og exit (entry-bilde, MT5/ATAS-chart med entry og SL/TP)

Regler:
- Skriv ALT på engelsk, kort og konkret, i Williams egne ord der han har gitt dem. Ikke finn på ting som ikke står i
  teksten eller synes på bildene. Er du usikker på hva et bilde viser, beskriv bare det du ser.
- Hvert bilde får nøyaktig ett steg og en caption (1-2 setninger under bildet). Hvis han har tegnet sirkler, piler
  eller linjer, si hva de markerer.
- points: 1-4 punkter per steg på formen «What I saw -> What it means». Tomme steg får tom liste.
- title: kort, f.eks. «VAH rejection short MNQ».
- notes: 2-4 setninger: hvorfor traden ble tatt og hvordan den ble styrt.
- checklist: bare punkter du faktisk kan se eller han nevner."""

CASE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["title", "setup", "notes", "images", "steps", "checklist"],
    "properties": {
        "title": {"type": "string"},
        "setup": {"type": "string", "enum": [k for k, _ in T.SETUPS] + [""]},
        "notes": {"type": "string"},
        "images": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["index", "step", "caption"],
            "properties": {"index": {"type": "integer"}, "step": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                           "caption": {"type": "string"}}}},
        "steps": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["step", "points"],
            "properties": {"step": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                           "points": {"type": "array", "items": {"type": "string"}}}}},
        "checklist": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["key", "value"],
            "properties": {"key": {"type": "string", "enum": [k for k, _, _ in T.CHECKLIST]},
                           "value": {"type": "boolean"}}}},
    },
}

MAX_CASE_IMAGES = 16


async def auto_case(t, text: str, images: list[tuple[bytes, str]]) -> dict | None:
    """images = [(bytes, hint)]. Returnerer {"title", "setup", "notes", "images", "steps", "checklist"} eller None."""
    if not enabled():
        _err("ANTHROPIC_API_KEY mangler")
        return None
    content: list = []
    for i, (b, hint) in enumerate(images[:MAX_CASE_IMAGES]):
        content.append({"type": "text", "text": f"Bilde {i}" + (f" (hans tekst: {hint})" if hint else "")})
        content.append({"type": "image", "source": {"type": "base64", "media_type": _media_type(b),
                                                    "data": base64.b64encode(b).decode()}})
    content.append({"type": "text", "text": trade_text(t) + "\n\nWILLIAMS TEKST OM TRADEN\n" + (text or "-")
                    + "\n\nLag casen etter skjemaet. Bilde-indeks = nummeret over."})
    try:
        async with _client().beta.messages.stream(
            model=model(), max_tokens=16000, system=CASE_SYSTEM, thinking={"type": "adaptive"},
            output_config={"effort": effort(), "format": {"type": "json_schema", "schema": CASE_SCHEMA}},
            messages=[{"role": "user", "content": content}],
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        ) as stream:
            msg = await stream.get_final_message()
    except Exception as e:
        log.exception("Auto-case feilet for #%s", t.id)
        _err(e)
        return None
    if msg.stop_reason == "refusal":
        _err("Claude avslo forespørselen (refusal)")
        return None
    raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    try:
        return json.loads(raw)
    except ValueError:
        _err(f"ugyldig JSON (stop_reason={msg.stop_reason})")
        return None
