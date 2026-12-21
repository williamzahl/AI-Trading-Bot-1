"""Innstillinger fra miljøvariabler (settes i Render på journal-tjenesten)."""
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./journal.db")
# Render gir "postgres://..." / "postgresql://..."; SQLAlchemy trenger driver-navn.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgres://"):]
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgresql://"):]

# Render setter RENDER_EXTERNAL_URL automatisk (https://<tjeneste>.onrender.com)
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")


def weekend(now: datetime | None = None) -> bool:
    """Markedet er stengt: fredag 17:00 til søndag 18:00 New York-tid (fre 23:00 til natt til man norsk tid)."""
    ny = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    wd, h = ny.weekday(), ny.hour
    return (wd == 4 and h >= 17) or wd == 5 or (wd == 6 and h < 18)


def reminders_on() -> bool:
    """Påminnelser, 22:00-liste og søndagsrapport er AV som standard (William vil bare ha melding ved trade).
    Sett JOURNAL_REMINDERS=1 i Render for å slå dem på igjen."""
    return os.getenv("JOURNAL_REMINDERS", "").strip().lower() in ("1", "true", "on", "ja")


def notify_accounts() -> set[str]:
    """MT5-kontoer som gir Telegram-melding (åpnet/lukket). Standard: Williams FTMO 50k (520367299).
    JOURNAL_ACCOUNTS=* gir alle kontoer."""
    v = os.getenv("JOURNAL_ACCOUNTS", "520367299").strip()
    return set() if v == "*" else {x.strip() for x in v.split(",") if x.strip()}


def notify_account(account: str) -> bool:
    accs = notify_accounts()
    return not accs or str(account) in accs
