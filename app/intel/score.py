"""Regelbasert klassifisering av nyheter: kategori og retning for NAS100 og US500.

Score er -1 (bearish) til +1 (bullish). Teknologi-fiender (toll, eksportkontroll,
antitrust, Kina) treffer NAS100 hardere enn US500. Reglene er enkle og
gjennomsiktige: hver nyhet viser hvilken regel som slo til.
"""
import re
from dataclasses import dataclass

EASING = r"\b(pause[sd]?|paus(es|ing)|delay(s|ed)?|exempt(s|ion|ions)?|truce|deal|agreement|lift(s|ed)?|eas(e|es|ed|ing)|" \
         r"roll(s|ed)? back|suspend(s|ed)?|cut(s)? tariffs?|lower(s|ed)? tariffs?|reduc(e|es|ed))\b"


@dataclass
class Rule:
    category: str
    label: str            # norsk navn vist på siden
    pattern: str
    nq: float
    es: float
    flip_on_easing: bool = False  # «toll pauset» = bullish
    key: bool = False             # viktig nok for breaking-varsel


RULES: list[Rule] = [
    Rule("export", "Eksportkontroll/chips",
         r"export (control|curb|restriction|ban|licen[cs]e)|entity list|chip (ban|curb|restriction)s?|"
         r"\bBIS\b|bureau of industry|restrict\w* (chip|semiconductor|ai)|(nvidia|amd|chips?) .{0,40}china .{0,20}(ban|curb|restrict)",
         -0.7, -0.35, True, True),
    Rule("tariff", "Toll/handelskrig",
         r"tariff|trade war|import (tax|dut)|duties on|section 232|section 301|reciprocal",
         -0.6, -0.5, True, True),
    Rule("antitrust", "Antitrust/regulering",
         r"antitrust|anti-trust|break ?up|monopol|\bFTC\b|\bDOJ\b sues|justice department sues|digital (markets|services) (act|tax)|"
         r"eu (fine|fines|probe)|competition probe",
         -0.4, -0.15, False, False),
    Rule("china", "Kina/geopolitikk",
         r"taiwan|rare earth|china (retaliat|sanction|ban)|beijing (retaliat|bans|curbs)|sanction",
         -0.5, -0.4, True, True),
    Rule("war", "Krig/konflikt",
         r"\b(missile|airstrike|invasion|invade|war with|military strike|attack on)\b",
         -0.35, -0.35, False, True),
    Rule("fed_hawk", "Fed hauk/renter opp",
         r"rate hike|hawkish|higher for longer|raise rates|no (rate )?cuts?|yields? (surge|jump|spike|soar)|bond selloff",
         -0.5, -0.4, False, True),
    Rule("fed_dove", "Fed due/rentekutt",
         r"rate cut|cuts? rates|dovish|easing cycle|yields? (fall|drop|tumble|slide)",
         0.4, 0.35, False, True),
    Rule("infl_hot", "Inflasjon varm",
         r"(hotter|higher)[- ]than[- ]expected (inflation|cpi|pce|ppi)|inflation (accelerat|jumps|surges|heats)|(cpi|pce|ppi) (jumps|surges|tops)",
         -0.5, -0.45, False, True),
    Rule("infl_cool", "Inflasjon kald",
         r"(cooler|softer|lower)[- ]than[- ]expected (inflation|cpi|pce|ppi)|inflation (cools|eases|slows)|(cpi|pce|ppi) (cools|eases|slows)",
         0.45, 0.4, False, True),
    Rule("earn_up", "Megacap sterke tall",
         r"(nvidia|apple|microsoft|alphabet|google|amazon|meta|tesla|broadcom|netflix).{0,60}"
         r"(beats?|tops estimates|raises (guidance|forecast|outlook)|record (revenue|sales)|blowout)",
         0.4, 0.2, False, False),
    Rule("earn_down", "Megacap svake tall",
         r"(nvidia|apple|microsoft|alphabet|google|amazon|meta|tesla|broadcom|netflix).{0,60}"
         r"(miss(es)? estimates|cuts? (guidance|forecast|outlook)|weak (guidance|forecast|outlook)|disappoint)",
         -0.4, -0.2, False, False),
    Rule("fiscal", "Budsjett/shutdown/gjeld",
         r"government shutdown|debt ceiling|credit downgrade|downgrades? (us|u\.s\.) (credit|debt)|default",
         -0.3, -0.3, False, False),
    Rule("ai_up", "AI-investering",
         r"(ai|data ?cent(er|re)) (spending|capex|investment|deal|buildout)|stargate|hyperscaler",
         0.2, 0.1, False, False),
]

POS = r"\b(rall(y|ies|ied)|surg(e|es|ed)|soar(s|ed)?|record high|all-time high|jump(s|ed)?|gain(s|ed)?|bull(ish)?|rebound(s|ed)?|upgrade[sd]?|overweight|raises? (target|forecast))\b"
NEG = r"\b(plunge[sd]?|tumble[sd]?|sell-?off|slump(s|ed)?|crash(es|ed)?|sink(s)?|sank|slide[sd]?|bear(ish)?|recession|downgrade[sd]?|underweight|cuts? (target|forecast)|fear[s]?)\b"


@dataclass
class Scored:
    category: str | None
    label: str
    nq: float
    es: float
    tags: list[str]
    key: bool


def score_text(text: str, weight: float = 1.0) -> Scored:
    t = text.lower()
    hits = [r for r in RULES if re.search(r.pattern, t, re.I)]
    easing = bool(re.search(EASING, t, re.I))
    nq = es = 0.0
    tags = []
    for r in hits:
        sign = -1 if (r.flip_on_easing and easing) else 1
        nq += sign * r.nq
        es += sign * r.es
        tags.append(r.label + (" (lettelse)" if sign < 0 else ""))
    pos = len(re.findall(POS, t, re.I))
    neg = len(re.findall(NEG, t, re.I))
    if pos or neg:
        tone = 0.15 * (pos - neg)
        nq += tone
        es += tone
        if pos != neg:
            tags.append("Tone +" if pos > neg else "Tone −")
    clip = lambda x: max(-1.0, min(1.0, round(x * weight, 3)))
    main = max(hits, key=lambda r: abs(r.nq)) if hits else None
    return Scored(main.category if main else None, main.label if main else "Marked",
                  clip(nq), clip(es), tags, any(r.key for r in hits))


def is_breaking(sc: Scored, priority_source: bool) -> bool:
    big = max(abs(sc.nq), abs(sc.es))
    return (sc.key and big >= 0.5) or (priority_source and sc.key and big >= 0.35) or big >= 0.8
