"""Valg, sjekkliste og steg. Bot-tekst på norsk, PDF på engelsk (som malen «WZ Trade Case»)."""

SETUPS = [("smt", "SMT"), ("nyod", "NY-OD"), ("fa", "Failed auction"), ("abs", "Absorpsjon"),
          ("man", "Manuell"), ("annet", "Annet")]
EMOTIONS = [("sikker", "💪 Selvsikker"), ("littsikker", "🙂 Litt selvsikker"), ("usikker", "😕 Usikker"),
            ("revenge", "😤 Revenge trade")]
EMOTION_EN = {"sikker": "Confident", "littsikker": "Fairly confident", "usikker": "Unsure", "revenge": "Revenge trade",
              # eldre valg (før 21.12.2026)
              "rolig": "Calm", "littrolig": "Fairly calm", "fomo": "FOMO", "hevn": "Revenge", "redd": "Fear", "gradig": "Greed"}

# (nøkkel, norsk tekst i Telegram, engelsk tekst i PDF)
CHECKLIST = [
    ("outside", "Pris utenfor value", "Price outside value"),
    ("tries", "Mange feilede forsøk", "Many failed tries"),
    ("absorb", "Absorpsjon i ytterpunktet", "Absorption at the extreme"),
    ("mes", "MES er enig", "MES agrees"),
    ("wall", "Vegg truffet (heatmap/footprint)", "Wall hit on heatmap / footprint"),
    ("trigger", "Triggercandle tilbake inni", "Trigger candle back inside"),
]

# nr -> (kort navn, norsk overskrift, norsk hint, PDF-label, PDF-tittel, PDF-spørsmål, "hva jeg sjekker")
STEPS = {
    1: ("15 min", "15 min kontekst", "Value, LVN, siste move.",
        "15 MIN", "Step 1: Context on 15 min",
        "Where is value, where are the thin areas, and what did the last move look like?",
        "Big picture. Where is value? Where are the thin areas (LVN)?"),
    2: ("5 min", "5 min struktur", "Range, forsøk, imbalances, zero prints.",
        "5 MIN", "Step 2: Structure on 5 min",
        "What did the structure look like before the trade?",
        "Structure. Range, tries, imbalances."),
    3: ("1 min", "1 min MES vs MNQ", "Er MES og MNQ enige?",
        "1 MIN", "Step 3: MES vs MNQ on 1 min",
        "Does ES agree? If both fail at the same kind of level, the trade is stronger.",
        "MES vs MNQ. Does the move have support?"),
    4: ("Heatmap", "Heatmap", "Vegger truffet eller trukket?",
        "HEATMAP", "Step 4: Liquidity on the heatmap",
        "Where are the biggest resting orders, and are they really hit?",
        "Where is the most resting liquidity? Are walls hit?"),
    5: ("Entry", "Entry, stop, target, exit", "Trigger, entry, stop, target og hvordan du gikk ut.",
        "ENTRY", "Step 5: Entry, risk and target",
        "Trigger, entry, stop, target and exit.",
        "Trigger and risk."),
}
STEP_SUB = {1: "Context", 2: "Structure", 3: "MES vs MNQ", 4: "Liquidity", 5: "Entry"}


def label(pairs, key: str) -> str:
    return dict(pairs).get(key, key)


def check_no(key: str) -> str:
    return next((no for k, no, _ in CHECKLIST if k == key), key)


def check_en(key: str) -> str:
    return next((en for k, _, en in CHECKLIST if k == key), key)


def split_point(line: str) -> tuple[str, str]:
    """«hva jeg så -> hva det betyr» (også →, =>, //). Uten skille: alt er «hva jeg så»."""
    for sep in ("->", "→", "=>", "//"):
        if sep in line:
            a, b = line.split(sep, 1)
            return a.strip(), b.strip()
    return line.strip(), ""


# Hva en fri melding handler om, ut fra spørsmålet som står åpent (svaret på forrige knapp)
ENTRY_ABOUT = "Hvorfor jeg tok traden"
THOUGHT_ABOUT = {"plan": "Generelt", "setup": "Fulgte planen", "emotion": "Fulgte planen", "grade": "Følelse",
                 "checklist": "Utførelse", "full": "Sjekkliste", "broke": "Hva gikk galt"}
THOUGHT_ABOUT_EN = {"Generelt": "General", "Fulgte planen": "Followed plan", "Setup": "Setup", "Følelse": "Emotion",
                    "Utførelse": "Execution", "Sjekkliste": "Checklist", "Hva gikk galt": "What went wrong",
                    "Hvorfor jeg tok traden": "Why I took the trade"}
