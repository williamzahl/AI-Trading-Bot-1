import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_db = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_db}"
os.environ["WEBHOOK_SECRET"] = "hemmelig"
os.environ["EXECUTION_ENABLED"] = "on"
os.environ["TELEGRAM_BOT_TOKEN"] = "x"
os.environ["TELEGRAM_CHAT_ID"] = "42"
os.environ["EA_KEY_FTMO1"] = "ftmo-key"
os.environ["EA_KEY_KONTO2"] = "nyod-key"
os.environ["EA_KEY_KONTO3"] = "x1r3-key"
os.environ["DAILY_SUMMARY_TIME"] = ""
os.environ["INTEL_ENABLED"] = "off"
