"""WZ_DCA på konto 4: runder i Telegram, pause, /lukk og EA-ens egne stopp (med ekte strategies.yaml)."""
import pytest

from app import config, registry, telegram_bot
from app.db import SessionLocal
from app.models import Signal
from tests.test_system import setup  # noqa: F401

LOG: list[tuple[str, dict]] = []
CHAT = {"X-Telegram-Bot-Api-Secret-Token": None}


@pytest.fixture
def bot(setup, monkeypatch):  # noqa: F811
    async def call(method, **p):
        LOG.append((method, p))
        return {"ok": True, "result": {"message_id": 1000 + len(LOG)}}
    monkeypatch.setattr(telegram_bot, "call", call)
    monkeypatch.setenv("EA_KEY_KONTO4", "dca-key")
    old = registry.get()
    registry.set_registry(registry.load(str(config.Path(__file__).resolve().parent.parent / "strategies.yaml")))
    LOG.clear()
    yield setup
    registry.set_registry(old)


def tg(c, text):
    n = len(LOG)
    c.post("/telegram/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": telegram_bot.webhook_secret()},
           json={"message": {"chat": {"id": 42}, "text": text}})
    return "\n".join(p.get("text", "") for _, p in LOG[n:])


def beat(c, pos=0, halt="", equity=50000):
    return c.get("/mt5/heartbeat", params={"key": "dca-key", "strategy": "dca", "account": "62161682", "algo": "1",
                                           "vps": "0", "conn": "1", "balance": 50000, "equity": equity, "pos": pos,
                                           "ver": "3.20", "halt": halt}).text


def rnd(c, rid="R100S", state="open", **kw):
    p = {"key": "dca-key", "strategy": "dca", "id": rid, "state": state, "symbol": "BTCUSD", "side": "SELL",
         "n": 1, "max": 2, "lot": "0.81", "avg": "49280.18", "base": "50031", "target": "10.0", "age": 0} | kw
    if state == "open":
        p = {"stop": "49921.90", "stop_usd": "-520", "risk": "870", "trail": "0"} | p
    r = c.post("/mt5/round", params=p)
    assert (r.status_code, r.text) == (200, "OK")


def sent():
    return [p["text"] for m, p in LOG if m == "sendMessage"]


def edits():
    return [p for m, p in LOG if m == "editMessageText"]


def test_one_message_when_opened_silent_edits_and_one_when_closed(bot):
    c = bot
    rnd(c)
    rnd(c)                                                    # EA-en prøver på nytt: ingenting nytt
    assert len(sent()) == 1 and not edits()
    assert "RUNDE ÅPEN" in sent()[0] and "🔴 SHORT BTCUSD" in sent()[0] and "1 av 2 ordre · 0.81 lot" in sent()[0]
    assert "🛑 Stopp: 49 921.90 (-520 $)" in sent()[0] and "-870 $" in sent()[0]
    rnd(c, n=2, lot="1.62", avg="49450.00")
    rnd(c, n=2, lot="1.62", avg="49450.00", trail="1", stop="49100", stop_usd="567")
    assert len(sent()) == 1 and len(edits()) == 2
    assert edits()[0]["message_id"] == 1001 and "2 av 2 ordre · 1.62 lot" in edits()[0]["text"]
    assert "📈 Trailing: 49 100.00 (+567 $)" in edits()[1]["text"]
    done = dict(n=2, lot="1.62", avg="49450.00", profit="567.00", exit="49100", reason="SL", equity="50598")
    rnd(c, state="closed", **done)
    rnd(c, state="closed", **done)                            # svaret kom ikke fram: ingen ny melding
    assert len(sent()) == 2
    last = sent()[1]
    assert "💰 <b>RUNDE LUKKET" in last and "+567 $" in last and "Grunn: Trailing" in last and "+1.1 %</b> av 10 %" in last
    assert "lukket: <b>+567 $</b>" in edits()[-1]["text"]
    rnd(c, n=2)                                               # gammel melding etter lukking
    with SessionLocal() as s:
        assert s.query(Signal).one().closed_at is not None
    assert "+567" in tg(c, "/handler") and "1 trade" in tg(c, "/status konto4") and "+567" in tg(c, "/stats")


def test_round_found_after_restart_closed_unseen_and_lost_close(bot):
    c = bot
    rnd(c, "R1S", age=7200)                                   # runden var åpen før EA-en ble koblet til
    with SessionLocal() as s:
        sig = s.query(Signal).one()
        assert (sig.received_at - sig.exec_at).total_seconds() > 7000
    rnd(c, "R2L", state="closed", side="BUY", profit="-340", exit="48000", reason="SL", equity="49690")
    assert len(sent()) == 2 and "❌ <b>RUNDE LUKKET" in sent()[1] and "Stoppen ble tatt" in sent()[1]
    rnd(c, "R3S")                                             # R1S ble aldri meldt lukket
    with SessionLocal() as s:
        assert s.query(Signal).filter(Signal.exec_order_id == "R1S").one().close_reason == "UKJENT"
        assert s.query(Signal).filter(Signal.closed_at.is_(None)).one().exec_order_id == "R3S"


def test_pause_resume_and_close_all(bot):
    c = bot
    assert beat(c) == "NONE"
    tg(c, "/pause dca")
    assert beat(c, 1) == "block=strategien er pauset (/resume dca)"
    tg(c, "/resume dca")
    assert beat(c, 1) == "NONE"
    tg(c, "/pause konto4")
    assert beat(c, 1).startswith("block=kontoen er pauset")
    tg(c, "/resume konto4")
    assert "satt på pause" in tg(c, "/lukk konto4 ja")
    assert beat(c, 1).startswith("cmd=close_all")
    assert beat(c, 1).startswith("cmd=close_all")              # til alt er lukket
    assert beat(c, 0) == "block=strategien er pauset (/resume dca)"   # åpner ikke igjen av seg selv


def test_status_shows_round_and_ea_halt(bot):
    c = bot
    beat(c, 1)
    rnd(c)
    txt = tg(c, "/status konto4")
    assert "WZ-DCA BTC" in txt and "🔴 SHORT runde" in txt and "49 921.90" in txt and "✅ Handel: PÅ" in txt
    assert "RUNDE ÅPEN" in tg(c, "/handel " + txt.split("runde #")[1].split("\n")[0])
    beat(c, 1, halt="day")
    assert "⛔ Handel: dagstap nådd" in tg(c, "/status konto4")
    beat(c, 1)
    assert "✅ Handel: PÅ" in tg(c, "/status konto4")
    assert "opptil 4.4 % per runde" in tg(c, "/strategier")


def test_alerts_for_stops_target_and_faults_only(bot):
    c = bot
    beat(c)
    for text, want in (("WZ_DCA v3.20 startet paa konto 62161682", None),
                       ("Dagsstopp: dagstap 4.5 %, ingen handel før midnatt norsk tid", "🛑 DAGSSTOPP"),
                       ("Kontostopp: totaltap 9.5 %", "🛑 KONTOSTOPP"),
                       ("Mål nådd: målet på 10.0 % er nådd", "🏆 MÅLET ER NÅDD"),
                       ("Feil: en SHORT-ordre mangler stopp hos megleren.", "⚠️ FEIL I EA-EN")):
        n = len(sent())
        c.post("/mt5/event", params={"key": "dca-key", "strategy": "dca", "text": text})
        assert (len(sent()) == n) if want is None else (len(sent()) == n + 1 and want in sent()[-1])
