"""EA/MT5-varsler: ett OFFLINE først etter 10 min i åpent marked, ONLINE bare etter et OFFLINE."""
import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import config, ea_bridge, guards, market, registry
from app.db import SessionLocal, get_setting, set_setting
from app.models import EAState
from tests.test_system import SENT, hb2, setup  # noqa: F401

NY = ZoneInfo("America/New_York")


def ny(*a):
    return market.index_open_secs(datetime(*a, tzinfo=NY))


def watch():
    asyncio.run(ea_bridge.check_eas())


def silent(minutes, *eids):
    with SessionLocal() as s:
        for e in eids or ("x1r",):
            s.get(EAState, e).last_seen = guards.now_utc() - timedelta(minutes=minutes)
        s.commit()


def bye(c, reason, eid="x1r"):
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": eid, "reason": reason})


def started(c, eid="x1r"):
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": eid,
                                 "text": "X1R v3.40 startet paa konto 1515466555. Leste 5999/6000 1M-bars, siste x."})


@pytest.fixture
def opened(monkeypatch):
    """Styr hvor lenge markedet har vært åpent (0 = stengt)."""
    return lambda secs: monkeypatch.setattr(market, "open_secs", lambda symbols, now=None: secs)


def test_index_hours():
    assert ny(2026, 12, 18, 16, 59) and not ny(2026, 12, 18, 17, 0)   # fredag kveld
    assert not ny(2026, 12, 19, 12, 0) and not ny(2026, 12, 20, 17, 59)
    assert ny(2026, 12, 20, 18, 5) == 300                             # åpner søndag 18:00
    assert not ny(2026, 12, 21, 17, 30) and ny(2026, 12, 21, 18, 1) == 60  # daglig pause


def test_index_holidays():
    assert ny(2026, 12, 24, 12, 59) and not ny(2026, 12, 24, 13, 0)   # julaften: kort dag
    assert not ny(2026, 12, 24, 19, 0) and not ny(2026, 12, 25, 10, 0)
    assert not ny(2026, 12, 27, 12, 0) and ny(2026, 12, 27, 18, 0)
    assert ny(2026, 12, 31, 16, 0) and not ny(2026, 12, 31, 18, 30) and not ny(2027, 1, 1, 10, 0)
    assert not ny(2027, 3, 26, 10, 0)                                 # langfredag
    assert not ny(2026, 11, 26, 14, 0) and ny(2026, 11, 26, 18, 30)   # Thanksgiving: åpner igjen om kvelden
    assert not ny(2027, 12, 24, 10, 0)                                # 1. juledag på lørdag tas ut fredag
    assert ny(2027, 1, 19, 14, 0) and not ny(2027, 1, 18, 14, 0)      # MLK


def test_crypto_is_always_open():
    sat = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
    assert market.open_secs(("BTCUSD",), sat) and not market.open_secs(("NAS100",), sat)


def test_short_drops_and_restarts_are_silent(setup):  # noqa: F811
    """Natta med mange deployer og omstarter: EA-ene er borte et par minutter om gangen, ingen meldinger."""
    c = setup
    hb2(c, "x1r"); hb2(c, "nyod2")
    SENT.clear()
    for i in range(15):
        for e in ("x1r", "nyod2"):
            bye(c, "9", e)
        silent(1 + i % 8, "x1r", "nyod2")
        watch()
        for e in ("x1r", "nyod2"):
            started(c, e)
            hb2(c, e)
        watch()
    assert SENT == []


def test_one_offline_with_reason_and_one_online(setup):  # noqa: F811
    c = setup
    hb2(c, "x1r"); hb2(c, "nyod2")
    SENT.clear()
    silent(11, "x1r", "nyod2")
    bye(c, "9"); bye(c, "9", "nyod2")
    assert SENT == []
    watch(); watch()
    silent(60, "x1r", "nyod2")
    watch()
    assert len(SENT) == 1 and "🔴 OFFLINE\nSMT-EMA-4 + NY-OD-3" in SENT[0] and "MT5 ble lukket" in SENT[0]
    SENT.clear()
    started(c); hb2(c, "x1r"); started(c, "nyod2"); hb2(c, "nyod2")
    assert len(SENT) == 1 and "🟢 ONLINE\nSMT-EMA-4 + NY-OD-3" in SENT[0] and "Var borte i" in SENT[0]


def test_unstable_ea_alerts_at_most_once_an_hour(setup):  # noqa: F811
    c = setup
    hb2(c, "x1r")
    SENT.clear()
    for _ in range(4):
        silent(11); watch(); hb2(c, "x1r")
    assert [("OFFLINE" in m, "ONLINE" in m) for m in SENT] == [(True, False), (False, True)]
    # Timen er ute og den er fortsatt borte: nytt varsel
    silent(11)
    set_setting("offline_told:x1r", f"{guards.now_utc().timestamp() - config.OFFLINE_REPEAT_SECONDS - 1:.0f}")
    watch()
    assert len(SENT) == 3 and "OFFLINE" in SENT[2]


def test_closed_market_is_silent_and_alert_comes_after_open(setup, opened):  # noqa: F811
    c = setup
    hb2(c, "x1r")
    SENT.clear()
    opened(0)
    bye(c, "9"); silent(60 * 40); watch()          # borte i 40 timer i helga: heller ikke da noe varsel
    hb2(c, "nyod2", algo="0", conn="0")
    for k in ("algo_off", "conn_lost"):
        set_setting(f"{k}:nyod2", f"{guards.now_utc().timestamp() - 7200:.0f}")
    hb2(c, "nyod2", algo="0", conn="0")
    hb2(c, "nyod2", login="999")
    opened(300); watch(); hb2(c, "nyod2", algo="0", conn="0")
    assert SENT == []
    opened(700); watch()
    assert len(SENT) == 1 and "OFFLINE · SMT-EMA-4" in SENT[0]


def test_back_while_closed_is_silent(setup, opened):  # noqa: F811
    c = setup
    hb2(c, "x1r"); silent(11); watch()
    SENT.clear()
    opened(0); hb2(c, "x1r")
    assert SENT == [] and get_setting("ea_down:x1r") == "0"


@pytest.mark.parametrize("field,key,text", [("algo", "algo_off", "Algo Trading er slått AV"),
                                            ("conn", "conn_lost", "mistet forbindelsen til megleren")])
def test_algo_and_broker_fault_once_per_account(setup, field, key, text):  # noqa: F811
    c = setup
    both = lambda v: [hb2(c, e, **{field: v}) for e in ("x1r", "nyod2")]
    both("1"); SENT.clear()
    both("0"); both("1")
    assert SENT == []                               # kort brudd
    both("0")
    for e in ("x1r", "nyod2"):
        set_setting(f"{key}:{e}", f"{guards.now_utc().timestamp() - 660:.0f}")
    both("0"); both("0")
    assert len(SENT) == 1 and text in SENT[0] and "SMT-EMA-4 + NY-OD-3" in SENT[0], SENT
    both("1"); both("1")
    assert len(SENT) == 2 and "🟢 ONLINE" in SENT[1] and "SMT-EMA-4 + NY-OD-3" in SENT[1], SENT
    # Samme feil igjen innen en time: ingen nye meldinger
    set_setting(f"fault_told:ftmo1:{key}:av", f"{guards.now_utc().timestamp() - 900:.0f}")
    for e in ("x1r", "nyod2"):
        set_setting(f"{key}:{e}", f"{guards.now_utc().timestamp() - 660:.0f}")
    both("0"); both("1")
    assert len(SENT) == 2, SENT


def test_render_downtime_is_not_ea_offline(setup, monkeypatch):  # noqa: F811
    hb2(setup, "x1r"); silent(30)
    SENT.clear()
    monkeypatch.setattr(ea_bridge, "_STARTED", guards.now_utc().timestamp() - 20)
    watch()
    assert SENT == []


def test_real_strategies_file_symbols():
    reg = registry.load()
    assert all(s.symbols for s in reg.strategies.values() if s.enabled and s.mode != "manual")
