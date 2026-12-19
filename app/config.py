"""Globale innstillinger fra miljoevariabler (settes i Render).

Alt som gjelder én konto eller én strategi (risiko, RR, SL, symboler, grenser)
ligger i strategies.yaml, se app/registry.py.
"""
import os
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./local.db")
# Render gir "postgres://..." / "postgresql://..."; SQLAlchemy trenger driver-navn.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgres://"):]
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgresql://"):]

WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
TV_IP_ALLOWLIST = os.getenv("TV_IP_ALLOWLIST", "off").lower() in ("on", "true", "1")

# Offisielle TradingView webhook-IP-er:
# https://www.tradingview.com/support/solutions/43000529348
TRADINGVIEW_IPS = {"52.89.214.238", "34.212.75.30", "54.218.53.128", "52.32.178.7"}

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
# Valgfritt: laas boten til én chat. Hvis tom, blir foerste som sender /start eier.
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
# Render setter RENDER_EXTERNAL_URL automatisk (f.eks. https://smt-webhook-xxxx.onrender.com)
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")

# Noedstopp for ALT: ingen ordre sendes uten EXECUTION_ENABLED=on
EXECUTION_ENABLED = os.getenv("EXECUTION_ENABLED", "off").strip().lower() in ("on", "true", "1")

# Kontoer og strategier
STRATEGIES_FILE = os.getenv("STRATEGIES_FILE") or str(Path(__file__).resolve().parent.parent / "strategies.yaml")

# Tid vist i Telegram, og naar dagsrapporten sendes (HH:MM, norsk tid). Tom = av.
TIMEZONE = "Europe/Oslo"
DAILY_SUMMARY_TIME = os.getenv("DAILY_SUMMARY_TIME", "23:00").strip()

# EA regnes som frakoblet naar den ikke har spurt paa saa mange sekunder
EA_STALE_SECONDS = 120
EA_DOWN_ALERT_SECONDS = int(os.getenv("EA_DOWN_ALERT_SECONDS", "20"))  # varsel når EA-en er borte (MT5 krasjet uten å si fra)
WEEKEND_ALERT_SECONDS = int(os.getenv("WEEKEND_ALERT_SECONDS", "86400"))  # helg: EA/MT5-varsel bare etter så lang stillhet
CONN_LOST_ALERT_SECONDS = int(os.getenv("CONN_LOST_ALERT_SECONDS", "60"))  # MT5 uten megler-forbindelse

# TradingView-navn -> felles navn brukt i strategies.yaml
SYMBOL_ALIASES = {"US100": "NAS100", "USTEC": "NAS100", "NAS100USD": "NAS100", "US100.CASH": "NAS100",
                  "SPX500": "US500", "SPX500USD": "US500", "US500.CASH": "US500"}
