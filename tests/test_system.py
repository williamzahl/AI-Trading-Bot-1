"""Ende-til-ende: TradingView -> Render -> EA, med risikovakter og Telegram."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import main, registry, telegram_bot
from app.db import SessionLocal
from app.models import AccountState, Setting, Signal

SENT: list[str] = []


async def fake_call(method, **payload):
    if method == "sendMessage":
        SENT.append(payload.get("text", ""))
    return {"ok": True, "result": {"message_id": len(SENT)}}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(telegram_bot, "call", fake_call)
    monkeypatch.setattr(telegram_bot, "setup_webhook", lambda: asyncio.sleep(0))
    registry.set_registry(registry.load())
    SENT.clear()
    with TestClient(main.app) as c:
        with SessionLocal() as s:
            s.query(Signal).delete()
            s.query(AccountState).delete()
            s.query(Setting).filter(Setting.key != "telegram_owner_chat_id").delete()
            s.commit()
        yield c


def x1r(event="entry", side="BUY", price=21000.0, sl=20950.0, strategy="SMT-X1R"):
    return {"secret": "hemmelig", "indicator": "SMT-X1R", "strategy": strategy, "event": event,
            "instrument": "NAS100", "signal": side, "price": price, "smt_level": sl, "sl": sl,
            "rr": 2.5, "trend_aligned": True, "timeframe": "1"}


def poll(c, key="ftmo-key", login="1515452918", balance=50000, equity=None, pos=0):
    equity = balance if equity is None else equity
    r = c.get("/mt5/next", params={"key": key, "account": login, "algo": "1", "vps": "1",
                                   "balance": balance, "equity": equity, "pos": pos, "ver": "2.00"})
    return r


def fields(body):
    return dict(p.split("=", 1) for p in body.split(";"))


def test_registry_file_is_valid():
    reg = registry.load()
    assert "x1r" in reg.strategies and reg.strategies["x1r"].account_id == "ftmo1"
    assert reg.accounts["ftmo1"].mt5_symbol("NAS100") == "US100.cash"


def test_x1r_entry_routes_to_ftmo_with_symbol_map_and_pct_risk(setup):
    c = setup
    poll(c)  # EA melder balanse 50 000
    r = c.post("/webhook/tradingview", json=x1r())
    assert r.json()["strategy"] == "x1r" and r.json()["status"] == "NEW"
    body = poll(c).text
    f = fields(body)
    assert f["symbol"] == "US100.cash" and f["side"] == "BUY"
    assert f["magic"] == "26113001" and f["rr"] == "2.5" and f["buffer"] == "0"
    assert float(f["risk_usd"]) == 250.0  # 0.5 % av 50 000
    assert float(f["smt_level"]) == 20950.0
    assert any("[SMT-X1R · FTMO 50k]" in t for t in SENT)


def test_exit_and_plain_alerts_never_become_orders(setup):
    c = setup
    poll(c)
    for ev in ("exit_tp", "exit_sl", "move_sl_to_entry", ""):
        r = c.post("/webhook/tradingview", json=x1r(event=ev))
        assert r.json()["status"] == "INFO"
    assert poll(c).text == "NONE"


def test_unknown_strategy_is_info_and_notified(setup):
    c = setup
    r = c.post("/webhook/tradingview", json=x1r(strategy="NOE-ANNET") | {"indicator": "NOE-ANNET"})
    assert r.json()["strategy"] is None and r.json()["status"] == "INFO"
    assert any("Ukjent strategi" in t for t in SENT)


def test_wrong_key_and_wrong_login(setup):
    c = setup
    assert poll(c, key="feil").status_code == 401
    poll(c)
    c.post("/webhook/tradingview", json=x1r())
    assert poll(c, login="999").text == "NONE"
    assert any("feil" in t.lower() or "999" in t for t in SENT)
    assert poll(c).text.startswith("id=")  # riktig terminal faar ordren


def test_fill_close_and_max_losses_per_day(setup):
    c = setup
    poll(c)
    for i in range(3):
        c.post("/webhook/tradingview", json=x1r())
        f = fields(poll(c).text)
        c.post("/mt5/result", params={"key": "ftmo-key", "id": f["id"], "ok": 1, "ticket": f"T{i}",
                                      "price": 21000, "sl": 20950, "tp": 21125, "lot": 5, "risk": 250})
        c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": f"T{i}", "price": 20950,
                                      "profit": -250, "reason": "SL"})
    assert any("3 tap i dag" in t for t in SENT)
    r = c.post("/webhook/tradingview", json=x1r())
    assert poll(c).text == "NONE"
    with SessionLocal() as s:
        sig = s.get(Signal, r.json()["id"])
        assert sig.exec_status == "SKIPPED" and "3 tap" in sig.exec_message


def test_one_open_position_per_account(setup):
    c = setup
    poll(c)
    c.post("/webhook/tradingview", json=x1r())
    r2 = c.post("/webhook/tradingview", json=x1r())
    with SessionLocal() as s:
        assert s.get(Signal, r2.json()["id"]).exec_status == "SKIPPED"


def test_daily_stop_and_flatten(setup):
    c = setup
    poll(c, balance=50000)  # dagsstart 50 000
    # equity ned 2 100 (4.2 % av 50k): dagsstopp (4 %) men ikke lukking (4.5 %)
    assert poll(c, balance=50000, equity=47900, pos=1).text == "NONE"
    assert any("Dagsstopp" in t for t in SENT)
    c.post("/webhook/tradingview", json=x1r())
    assert poll(c, balance=50000, equity=47900, pos=1).text == "NONE"
    # equity ned 2 300 (4.6 %): lukk alt
    assert poll(c, balance=50000, equity=47700, pos=1).text.startswith("cmd=close_all")
    assert poll(c, balance=47700, equity=47700, pos=0).text == "NONE"


def test_risk_room_blocks_trade_near_limit(setup):
    c = setup
    poll(c, balance=50000)
    # dagstap 3.6 % -> 200 $ igjen til 4 %-stoppen, X1R vil risikere ~241 $
    poll(c, balance=48200, equity=48200)
    r = c.post("/webhook/tradingview", json=x1r())
    with SessionLocal() as s:
        sig = s.get(Signal, r.json()["id"])
        assert sig.exec_status == "SKIPPED" and "rom" in sig.exec_message


def test_pause_resume_via_telegram(setup):
    c = setup
    poll(c)
    hdr = {"x-telegram-bot-api-secret-token": telegram_bot.webhook_secret()}

    def tg(text):
        c.post("/telegram/webhook", headers=hdr, json={"message": {"chat": {"id": 42}, "text": text}})

    tg("/pause x1r")
    c.post("/webhook/tradingview", json=x1r())
    assert poll(c).text == "NONE"
    tg("/resume x1r")
    c.post("/webhook/tradingview", json=x1r())
    assert poll(c).text.startswith("id=")
    for cmd in ("/status", "/status ftmo1", "/pnl", "/strategier", "/siste", "/siste x1r", "/hjelp"):
        n = len(SENT)
        tg(cmd)
        assert len(SENT) == n + 1, cmd
    assert "FTMO 50k" in SENT[-7] and "SMT-X1R" in SENT[-7]
    tg("/lukk ftmo1 ja")
    assert poll(c, pos=1).text.startswith("cmd=close_all")
    assert poll(c, pos=0).text == "NONE"
    assert poll(c, pos=0).text == "NONE"


def test_daily_summary_text(setup):
    c = setup
    poll(c)
    assert "FTMO 50k" in telegram_bot.daily_summary_text()


def test_registry_validation_errors():
    base = {"accounts": {"a": {"ea_key_env": "K", "symbols": {"NAS100": "X"}}},
            "strategies": {"s": {"account": "a", "magic": 1, "risk_pct": 1, "symbols": ["NAS100"]}}}
    registry.parse(base)
    import copy
    for mutate, msg in [
        (lambda d: d["strategies"]["s"].update(account="b"), "finnes ikke"),
        (lambda d: d["strategies"]["s"].update(risk_usd=5), "enten"),
        (lambda d: d["strategies"]["s"].update(symbols=["US500"]), "mangler"),
        (lambda d: d["strategies"].update(t={"account": "a", "magic": 1, "risk_pct": 1}), "magic"),
        (lambda d: d["strategies"]["s"].update(rsk=1), "ukjente"),
    ]:
        d = copy.deepcopy(base)
        mutate(d)
        with pytest.raises(registry.RegistryError, match=msg):
            registry.parse(d)
