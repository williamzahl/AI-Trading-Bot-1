"""Nyhets-BIAS som retningsfilter paa konto 3 (news_bias: filter): heartbeat-svar og /status."""
import dataclasses

import pytest

from app import newsbias, registry, telegram_bot
from app.intel import service
from tests.test_system import setup  # noqa: F401


def tb(label="NEUTRAL", score=0.0, stale=False, locked=None):
    return {"day": "2026-12-08", "symbol": "NAS100",
            "live": {"label": label, "score": score, "since": "2026-12-08T13:52:00+00:00", "confidence": None},
            "locked": locked, "pending": None, "risk_now": False, "next_event": None, "reasons": [],
            "updated_at": "2026-12-08T14:00:00+00:00", "stale": stale, "mode": "shadow",
            "allow": {"long": True, "short": True}, "would_block": None}


@pytest.fixture
def filtered(setup, monkeypatch):  # noqa: F811
    """konto3 med news_bias: filter, x1r3 bruker laast BIAS (som NY-OD) bare naar testen ber om det."""
    reg = registry.get()
    acc = dataclasses.replace(reg.accounts["konto3"], news_bias="filter")
    new = dataclasses.replace(reg, accounts={**reg.accounts, "konto3": acc})
    registry.set_registry(new)
    state = {"tb": tb()}
    monkeypatch.setattr(service, "trade_bias", lambda symbol="NAS100", now=None: state["tb"])
    yield setup, state
    registry.set_registry(reg)


def hb3(c, nb="1"):
    return c.get("/mt5/heartbeat", params={"key": "x1r3-key", "strategy": "x1r3", "account": "62161681",
                                           "algo": "1", "vps": "1", "balance": 50000, "equity": 50000,
                                           "pos": 0, "ver": "3.57", "nb": nb}).text


def test_heartbeat_sends_direction_only_on_filter_account(filtered):
    c, state = filtered
    assert hb3(c) == "NONE;bias=NEUTRAL"                       # nøytral = begge veier
    state["tb"] = tb("LONG", 0.41)
    assert hb3(c) == "NONE;bias=LONG;only=long"
    state["tb"] = tb("SHORT", -0.33)
    assert hb3(c) == "NONE;bias=SHORT;only=short"
    state["tb"] = tb("SHORT", -0.33, stale=True)
    assert hb3(c) == "NONE;bias=STALE"                         # utdatert = begge veier
    # konto 1 merker ingenting
    r = c.get("/mt5/heartbeat", params={"key": "ftmo-key", "strategy": "x1r", "account": "1515466555",
                                        "algo": "1", "balance": 50000, "equity": 50000, "pos": 0})
    assert r.text == "NONE"


def test_locked_bias_for_nyod_style_strategy(filtered):
    c, state = filtered
    reg = registry.get()
    s = dataclasses.replace(reg.strategies["x1r3"], bias_locked=True)
    registry.set_registry(dataclasses.replace(reg, strategies={**reg.strategies, "x1r3": s}))
    state["tb"] = tb("LONG", 0.5, locked={"label": "SHORT", "score": -0.3, "locked_at": "2026-12-08T14:00:00+00:00"})
    assert hb3(c) == "NONE;bias=SHORT;only=short"
    state["tb"] = tb("LONG", 0.5)                               # ikke laast ennå: løpende
    assert hb3(c) == "NONE;bias=LONG;only=long"


def test_intel_error_never_blocks(filtered, monkeypatch):
    c, _ = filtered
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(service, "trade_bias", boom)
    assert hb3(c) == "NONE;bias=STALE"


def test_status_shows_bias_and_ea_warning(filtered):
    c, state = filtered
    state["tb"] = tb("SHORT", -0.41, locked={"label": "NEUTRAL", "score": 0.1, "locked_at": "2026-12-08T14:00:00+00:00"})
    hb3(c, nb="0")
    txt = telegram_bot.status_text()
    assert "Nyhets-BIAS: 🔴 <b>SHORT</b> (−0,41)".replace("−", "-") in txt
    assert "SMT-EMA: bare salg" in txt
    assert "NY-OD (låst 15:00): ⚪ NEUTRAL · begge veier" in txt
    assert "🧭 BIAS: 🔴 SHORT · bare salg" in txt
    assert "InpNewsBias er AV" in txt
    hb3(c, nb="1")
    assert "InpNewsBias er AV" not in telegram_bot.status_text()
    assert "Nyhets-BIAS" not in telegram_bot.account_text(registry.get().accounts["ftmo1"])


def test_registry_news_bias_validation():
    base = {"accounts": {"a": {"ea_key_env": "K", "symbols": {"NAS100": "X"}, "news_bias": "filter"}},
            "strategies": {"s": {"account": "a", "magic": 1, "risk_pct": 1, "symbols": ["NAS100"], "bias_locked": True}}}
    reg = registry.parse(base)
    assert reg.accounts["a"].news_bias == "filter" and reg.strategies["s"].bias_locked
    base["accounts"]["a"]["news_bias"] = "kanskje"
    with pytest.raises(registry.RegistryError, match="news_bias"):
        registry.parse(base)


def test_real_strategies_file_has_konto3_filter():
    reg = registry.load("strategies.yaml")
    assert reg.accounts["konto3"].news_bias == "filter"
    assert {s.id for s in reg.strategies_for("konto3")} == {"smt3", "nyod3"}
    assert reg.strategies["nyod3"].bias_locked and not reg.strategies["smt3"].bias_locked
    assert not reg.accounts["ftmo1"].news_bias and not reg.accounts["konto2"].news_bias
