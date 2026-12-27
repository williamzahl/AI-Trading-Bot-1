import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_db = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_db}"
# Testene bruker en fast kopi av strategies.yaml, saa kontooppsettet i prod kan endres uten aa knekke testene
os.environ["STRATEGIES_FILE"] = str(ROOT / "tests" / "fixtures" / "strategies.yaml")
os.environ["WEBHOOK_SECRET"] = "hemmelig"
os.environ["EXECUTION_ENABLED"] = "on"
os.environ["TELEGRAM_BOT_TOKEN"] = "x"
os.environ["TELEGRAM_CHAT_ID"] = "42"
os.environ["EA_KEY_FTMO1"] = "ftmo-key"
os.environ["EA_KEY_KONTO2"] = "nyod-key"
os.environ["EA_KEY_KONTO3"] = "x1r3-key"
os.environ["DAILY_SUMMARY_TIME"] = ""
os.environ["INTEL_ENABLED"] = "off"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _market_open(monkeypatch):
    """Testene skal gi samme svar uansett tid og dag: markedet er åpent med mindre en test sier noe annet."""
    from app import ea_bridge, market
    monkeypatch.setattr(ea_bridge, "_STARTED", 0.0)  # som om Render har vært oppe lenge
    real = market.open_secs
    monkeypatch.setattr(market, "open_secs", lambda symbols, now=None: real(symbols, now) if now else market.ALWAYS)
