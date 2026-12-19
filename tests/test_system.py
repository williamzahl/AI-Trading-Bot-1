"""Ende-til-ende: TradingView -> Render -> EA, med risikovakter og Telegram."""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main, registry, telegram_bot
from app.db import SessionLocal
from app.models import AccountRun, AccountState, EAState, Setting, Signal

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
            s.query(AccountRun).delete()
            s.query(EAState).delete()
            s.query(Setting).filter(Setting.key != "telegram_owner_chat_id").delete()
            s.commit()
        yield c


def x1r(event="entry", side="BUY", price=21000.0, sl=20950.0, strategy="SMT-X1R"):
    return {"secret": "hemmelig", "indicator": "SMT-X1R", "strategy": strategy, "event": event,
            "instrument": "NAS100", "signal": side, "price": price, "smt_level": sl, "sl": sl,
            "rr": 2.5, "trend_aligned": True, "timeframe": "1"}


def poll(c, key="ftmo-key", login="1515466555", balance=50000, equity=None, pos=0):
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
    assert f["magic"] == "26113001" and f["rr"] == "3" and f["buffer"] == "0"
    assert float(f["risk_usd"]) == 250.0  # 0.5 % av 50 000
    assert float(f["smt_level"]) == 20950.0
    assert any("[SMT-EMA-4 · FTMO 50k]" in t for t in SENT)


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
    assert any("Maks tap nådd: 3 av 3 i dag" in t for t in SENT)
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
    for cmd in ("/stats", "/accounts", "/trades", "/trades ftmo1 2"):
        n = len(SENT)
        tg(cmd)
        assert len(SENT) == n + 1, cmd   # /stats: bare én melding
    for cmd in ("/status", "/status ftmo1", "/pnl", "/strategier", "/siste", "/siste x1r", "/hjelp"):
        n = len(SENT)
        tg(cmd)
        assert len(SENT) == n + 1, cmd
    assert "FTMO 50k" in SENT[-7] and "SMT-EMA-4" in SENT[-7] and "OVERSIKT" in SENT[-7]
    tg("/lukk ftmo1 ja")
    assert poll(c, pos=1).text.startswith("cmd=close_all")
    assert poll(c, pos=0).text == "NONE"
    assert poll(c, pos=0).text == "NONE"


def test_daily_summary_text(setup):
    c = setup
    poll(c)
    assert "FTMO 50 000$" in telegram_bot.daily_summary_text()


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


# ---------------- frittstaaende EA (SMT_X1R.mq5) ----------------

def hb(c, balance=50000, equity=None, pos=0, strategy="x1r"):
    equity = balance if equity is None else equity
    return c.get("/mt5/heartbeat", params={"key": "ftmo-key", "strategy": strategy, "account": "1515466555",
                                           "algo": "1", "vps": "1", "balance": balance, "equity": equity,
                                           "pos": pos, "ver": "3.00"})


def test_standalone_ea_heartbeat_open_close_reaches_telegram_and_counts(setup):
    c = setup
    assert hb(c).text == "NONE"
    r = c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash", "side": "SELL",
                                      "position": "777", "price": "26000.0", "sl": "26065.0", "tp": "25837.5",
                                      "lot": "3.8", "risk": "247", "strength": "72", "sweeper": "US500"})
    assert r.text.startswith("id=")
    sig_id = int(r.text[3:])
    # samme handel meldt paa nytt -> ingen dobbel
    r2 = c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash", "side": "SELL",
                                       "position": "777", "price": "26000.0"})
    assert r2.text == f"id={sig_id}"
    assert any("✅ TRADE TATT" in m and "1️⃣ SMT-EMA-4 · [FTMO 50k]" in m for m in SENT)
    c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "price": "26065", "profit": "-247",
                                  "reason": "SL", "position": "777"})
    assert any("❌ TRADE LUKKET" in m and "1 SL" in m and "<b>-247 $</b>" in m for m in SENT)
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        assert sig.strategy_id == "x1r" and sig.instrument == "NAS100" and sig.close_profit == -247


def test_standalone_ea_heartbeat_guard_and_pause(setup):
    c = setup
    hb(c, balance=50000)
    assert hb(c, balance=50000, equity=47700, pos=1).text.startswith("cmd=close_all")
    assert "block=" in hb(c, balance=47700, equity=47700, pos=0).text  # dagsstopp
    c2 = c
    c2.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r", "text": "Hoppet over: 3 tap i dag"})
    assert any("Hoppet over" in m for m in SENT)


def test_standalone_ea_strategy_pause_blocks(setup):
    from app import guards
    c = setup
    hb(c)
    guards.set_paused("strat", "x1r", True)
    assert hb(c).text.startswith("block=")
    guards.set_paused("strat", "x1r", False)
    assert hb(c).text == "NONE"
    assert c.get("/mt5/heartbeat", params={"key": "feil"}).status_code == 401


def test_early_loss_warning_algo_off_and_ea_down(setup):
    import asyncio as aio
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb(c, balance=50000)
    hb(c, balance=50000, equity=48900)            # 2.2 % tap: halvveis mot 4 %
    assert sum("Dagens tap er 2.20 %" in m for m in SENT) == 1
    hb(c, balance=50000, equity=48900)            # samme nivaa: ingen ny melding
    assert sum("Dagens tap er" in m for m in SENT) == 1
    hb(c, balance=50000, equity=48400)            # 3.2 %: tre fjerdedeler
    assert any("Dagens tap er 3.20 %" in m for m in SENT)
    c.get("/mt5/heartbeat", params={"key": "ftmo-key", "strategy": "x1r", "account": "1515466555",
                                    "algo": "0", "vps": "1", "balance": 50000, "equity": 48400, "pos": 0})
    assert any("Algo Trading er slått AV i MT5" in m for m in SENT)
    with SessionLocal() as s:
        st = s.get(EAState, "x1r")
        st.last_seen = guards.now_utc() - timedelta(minutes=10)
        s.commit()

    ea_bridge.WATCHDOG_STARTUP_GRACE = 0

    async def one_round():
        task = aio.create_task(ea_bridge.ea_watchdog_loop())
        await aio.sleep(0.2)
        task.cancel()
    aio.run(one_round())
    ea_bridge.WATCHDOG_STARTUP_GRACE = 60
    assert any("Ingen kontakt på" in m and "🔴 OFFLINE" in m for m in SENT)
    hb(c, balance=50000, equity=48400)
    assert any("🟢 ONLINE" in m and "Var borte i" in m for m in SENT)
    assert any("Algo Trading er på igjen" in m for m in SENT)


def test_nyod_trade_message_has_setup_info(setup):
    c = setup
    r = c.post("/mt5/opened", params={"key": "nyod-key", "strategy": "nyod", "symbol": "NAS100", "side": "BUY",
                                      "position": "555", "price": "27000", "sl": "26900", "tp": "27800", "lot": "1",
                                      "risk": "300", "rs_bp": "7.2", "risk_pct": "0.30", "halved": "1",
                                      "range_lo": "26900.0", "range_hi": "26990.0"})
    assert r.text.startswith("id=")
    msg = SENT[-1]
    assert "TRADE TATT" in msg and "Range: 26900.0 – 26990.0" in msg and "+7.2 bp" in msg and "Halvert risiko" in msg


def test_ea_bye_reason_and_broker_connection(setup, monkeypatch):
    from app import config
    c = setup
    hb(c)
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "5"})  # innstillinger endret
    assert not any("🔴 OFFLINE" in m for m in SENT)
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "1"})
    assert any("❓ EA-en ble fjernet fra chartet" in m for m in SENT)
    hb(c)
    assert any("🟢 ONLINE" in m and "Var borte i" in m for m in SENT)
    monkeypatch.setattr(config, "CONN_LOST_ALERT_SECONDS", 0)
    p = {"key": "ftmo-key", "strategy": "x1r", "account": "1515466555", "algo": "1", "vps": "1",
         "balance": 50000, "equity": 50000, "pos": 0, "conn": "0"}
    c.get("/mt5/heartbeat", params=p)
    c.get("/mt5/heartbeat", params=p)
    assert sum("mistet forbindelsen til megleren" in m for m in SENT) == 1
    c.get("/mt5/heartbeat", params=dict(p, conn="1"))
    assert any("Forbindelsen til megleren er tilbake" in m for m in SENT)


def test_startup_message_becomes_online_once(setup):
    from datetime import timedelta
    from app import guards
    c = setup
    hb(c)
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                 "text": "X1R v3.01 startet paa konto 1515466555. Leste 5999/6000 1M-bars, siste x. Handler US100.cash."})
    assert sum("🟢 ONLINE" in m and "Startet på nytt" in m for m in SENT) == 1
    with SessionLocal() as s:
        st = s.get(AccountState, "ftmo1")
        st.last_poll = guards.now_utc() - timedelta(minutes=6)
        s.commit()
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "9"})
    hb(c)
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r", "text": "X1R v3.01 startet paa konto 1."})
    assert sum("Var borte i" in m for m in SENT) == 1


def hb2(c, strategy, key="ftmo-key", login="1515466555", **kw):
    params = {"key": key, "strategy": strategy, "account": login, "algo": "1", "vps": "1",
              "balance": 50000, "equity": 50000, "pos": 0, "ver": "x", "conn": "1"} | kw
    return c.get("/mt5/heartbeat", params=params)


def test_two_eas_on_same_ftmo_account_are_tracked_separately(setup):
    c = setup
    import asyncio as aio
    from datetime import timedelta
    from app import ea_bridge, guards
    assert hb2(c, "x1r", ver="3.10").text == "NONE"
    assert hb2(c, "nyod2", ver="4.20").text == "NONE"
    # NYSE-OD alene paa Pepperstone med sin egen noekkel
    assert hb2(c, "nyod", key="nyod-key", login="62161676", ver="4.20").text == "NONE"
    assert not any("FEIL KONTO" in m for m in SENT)
    # Handler fra begge EA-ene paa FTMO havner paa riktig strategi
    for strat, pos in (("x1r", "1001"), ("nyod2", "2002")):
        r = c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": strat, "symbol": "US100.cash",
                                          "side": "BUY", "position": pos, "price": 27000, "sl": 26950,
                                          "tp": 27125, "lot": 1, "risk": 250})
        assert r.text.startswith("id=")
    assert any("SMT-EMA-4 · [FTMO 50k]" in m for m in SENT)
    assert any("NY-OD-3 · [FTMO 50k]" in m for m in SENT)
    c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": "2002", "price": 26950,
                                  "profit": -250, "reason": "SL"})
    with SessionLocal() as s:
        rows = {r.strategy_id: r for r in s.query(Signal).filter(Signal.account_id == "ftmo1").all()}
        assert rows["nyod2"].close_profit == -250 and rows["x1r"].closed_at is None
    # /status: én blokk for FTMO med begge EA-ene, egen blokk for Pepperstone
    txt = telegram_bot.status_text()
    assert txt.count("🏦 <b>FTMO 50 000$</b> · Free Trial\n   · 1515466555") == 1 and "1️⃣\n🏦 <b>FTMO 50 000$" in txt and "NY-OD-3" in txt and "Pepperstone 1" in txt
    assert "v3.10" in txt and "v4.20" in txt
    # Bare NY-OD-3 forsvinner: OFFLINE gjelder bare den
    with SessionLocal() as s:
        s.get(EAState, "nyod2").last_seen = guards.now_utc() - timedelta(minutes=10)
        s.commit()
    SENT.clear()
    aio.run(ea_bridge.check_eas())
    offline = [m for m in SENT if "OFFLINE" in m]
    assert len(offline) == 1 and "NY-OD-3" in offline[0] and "FTMO 50k · 1515466555" in offline[0]
    SENT.clear()
    hb2(c, "nyod2", ver="4.20")
    assert len(SENT) == 1 and "🟢 ONLINE · NY-OD-3" in SENT[0] and "Var borte" in SENT[0]


def test_wrong_strategy_id_or_account_warns_once(setup):
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.10")
    assert hb2(c, "nyod").text.startswith("block=")  # FTMO-noekkel, men Pepperstone-strategien
    hb2(c, "nyod")
    assert sum("InpStrategyId" in m for m in SENT) == 1
    with SessionLocal() as s:
        assert s.get(EAState, "ftmo1") is None  # ingen falsk «konto-EA» som senere meldes OFFLINE
        # En gammel konto-rad fra foer rettingen slettes av EA-vakta i stedet for aa gi OFFLINE
        s.add(EAState(id="ftmo1", account_id="ftmo1", last_seen=guards.now_utc() - timedelta(minutes=10),
                      login_warned=False))
        s.commit()
    SENT.clear()
    asyncio.run(ea_bridge.check_eas())
    assert not any("OFFLINE" in m for m in SENT)
    with SessionLocal() as s:
        assert s.get(EAState, "ftmo1") is None
    SENT.clear()
    assert hb2(c, "nyod", key="nyod-key", login="1515466555").text.startswith("block=")
    # Den ekte NY-OD-3 paa Pepperstone og en feilkonfigurert kopi paa FTMO sender om hverandre:
    # varselet kommer likevel bare én gang, og kopien roter ikke til statusen til den ekte
    for _ in range(5):
        hb2(c, "nyod", key="nyod-key", login="62161676", ver="4.20")
        hb2(c, "nyod", key="nyod-key", login="1515466555")
    warn = [m for m in SENT if "MT5 er logget inn på konto 1515466555" in m]
    assert len(warn) == 1 and "Pepperstone 1" in warn[0]
    with SessionLocal() as s:
        assert s.get(EAState, "nyod").login == "62161676"


def test_same_magic_allowed_on_different_accounts_only():
    base = {"accounts": {"a": {"ea_key_env": "K"}, "b": {"ea_key_env": "L"}},
            "strategies": {"s": {"account": "a", "magic": 7, "risk_pct": 1},
                           "t": {"account": "b", "magic": 7, "risk_pct": 1}}}
    registry.parse(base)
    base["strategies"]["t"]["account"] = "a"
    with pytest.raises(registry.RegistryError, match="magic"):
        registry.parse(base)


def test_x1r_alone_on_konto3(setup):
    c = setup
    assert hb2(c, "x1r3", key="x1r3-key", login="62161681", ver="3.10").text == "NONE"
    r = c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "SELL",
                                      "position": "9", "price": 27000, "sl": 27050, "tp": 26875, "lot": 1,
                                      "risk": 250})
    assert r.text.startswith("id=")
    assert any("3️⃣ SMT-EMA-1 · [Pepperstone 2]" in m for m in SENT)
    txt = telegram_bot.status_text()
    assert "3️⃣\n🏦 <b>Pepperstone 2</b> · [Demo]\n   · 62161681" in txt and "4️⃣\n🏦 <b>Pepperstone 3</b> · [Demo]\n   · 62161682" in txt
    assert "🟢 SMT-EMA-1: 1 trade\n      I dag: <b>+0 $</b> · 0/3 tap" in txt and "SMT-EMA-2: 0 trades" in txt


def test_no_account_logged_in_is_silent(setup):
    c = setup
    hb(c)
    n = len(SENT)
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                 "text": "X1R v3.10 startet paa konto 0. Leste 5999/5999 1M-bars, siste x. Handler US100.cash."})
    r = hb2(c, "x1r", login="0")
    assert r.text.startswith("block=")
    assert len(SENT) == n  # verken ONLINE eller «feil MT5-konto»


def test_skipped_signal_message_is_formatted(setup):
    c = setup
    hb(c)
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                 "text": "Signal SALG 2026.12.01 16:04 ble ikke tatt: 3 tap i dag (maks 3)"})
    m = SENT[-1]
    assert m.startswith("🛑 SMT-EMA-4 · FTMO 50k\n") and "🔴 SALG-signal kl. 15:04 ble ikke tatt" in m
    assert "⛔ Maks tap nådd: 3 av 3 i dag" in m and "▶️ Handler igjen fra kl. " in m
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                 "text": "Signal KJOEP 2026.12.01 16:04 ble ikke tatt: signalet er for gammelt"})
    m = SENT[-1]
    assert m.startswith("⏭ SMT-EMA-4 · FTMO 50k") and "🟢 KJØP-signal 01.12 kl. 15:04 ble ikke tatt" in m
    assert "❓ Signalet er for gammelt" in m


def test_x1r_restart_time_is_22_utc_in_oslo():
    from app import ea_bridge
    assert ea_bridge.x1r_restart_oslo(datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)) == "23:00"
    assert ea_bridge.x1r_restart_oslo(datetime(2026, 7, 1, 23, 0, tzinfo=timezone.utc)) == "00:00"


def test_status_outcomes_in_italics_and_no_loss_text_without_trades(setup):
    c = setup
    hb2(c, "x1r", ver="3.10")
    hb2(c, "nyod2", ver="4.20")
    txt = telegram_bot.status_text()
    assert "🟢 NY-OD-3: 0 trades\n" in txt and "🟢 SMT-EMA-4: 0 trades\n" in txt
    assert "   I dag: 0 trades · 0/3 tap" in txt  # kontoblokken viser tapsgrensen til SMT
    assert "━\n\n💰 <b>Sum totalt:</b>\n💵 <b>P/L i dag: +0 $</b>" in txt and "━\n📊 <b>OVERSIKT I DAG</b>" in txt and "✅ Konto: Åpen" in txt
    # TP, SL og trailing SL i pluss
    for pos, profit, reason in (("A1", 750, "TP"), ("A2", -250, "SL"), ("A3", 375, "SL")):
        c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash",
                                      "side": "BUY", "position": pos, "price": 27000, "sl": 26950,
                                      "tp": 27150, "lot": 1, "risk": 250})
        c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": pos, "price": 27000,
                                      "profit": profit, "reason": reason})
    txt = telegram_bot.status_text()
    assert "🟢 SMT-EMA-4: 3 trades\n      I dag: <b>+875 $</b> · 1/3 tap\n      <i>1 SL / 1 TP / 1 tSL</i>" in txt
    assert "   <b>+875 $</b> · <i>1 SL / 1 TP / 1 tSL</i>" in txt
    assert any(m.startswith("1️⃣ SMT-EMA-4 · [FTMO 50k]\n   MT5 · 1515466555\n\n💵 TRADE LUKKET") and "<b>tSL</b>" in m
               and "Trailing SL 💵" in m for m in SENT)
    assert any("💰 TRADE LUKKET" in m and "<b>+750.00 USD</b>" in m for m in SENT)


def test_week_and_month_pnl_skip_reset_account(setup):
    from datetime import timedelta
    from app import guards
    c = setup
    hb2(c, "x1r3", key="x1r3-key", login="62161681", ver="3.10")
    c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "SELL",
                                  "position": "77", "price": 27000, "sl": 27050, "tp": 26875, "lot": 1, "risk": 245})
    c.post("/mt5/closed", params={"key": "x1r3-key", "id": "", "position": "77", "price": 27050,
                                  "profit": -245, "reason": "SL"})
    now = datetime.now(timezone.utc)
    rows = lambda: telegram_bot.pnl_rows(now - timedelta(days=7), now + timedelta(seconds=5))
    assert rows()["x1r3"][3] == -245
    guards.reset_account(registry.get().account("konto3"))
    assert "x1r3" not in rows()
    assert "P/L siste 7 dager: +0 $" in telegram_bot.status_text()


def test_mt5_closed_gives_one_message_per_account(setup):
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.10")
    hb2(c, "nyod2", ver="4.20")
    SENT.clear()
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "9"})
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "nyod2", "reason": "9"})
    assert len(SENT) == 1 and "SMT-EMA-4 + NY-OD-3" in SENT[0] and "MT5 ble lukket på VPS-en" in SENT[0]
    with SessionLocal() as s:
        for eid in ("x1r", "nyod2"):
            s.get(EAState, eid).last_seen = guards.now_utc() - timedelta(minutes=5)
        s.commit()
    asyncio.run(ea_bridge.check_eas())
    assert len(SENT) == 1  # alt meldt
    # Krasj uten bye: watchdog samler begge EA-ene på kontoen i én melding
    hb2(c, "x1r", ver="3.10")
    hb2(c, "nyod2", ver="4.20")
    with SessionLocal() as s:
        for eid in ("x1r", "nyod2"):
            s.get(EAState, eid).last_seen = guards.now_utc() - timedelta(minutes=5)
        s.commit()
    SENT.clear()
    asyncio.run(ea_bridge.check_eas())
    assert len(SENT) == 1 and "🔴 OFFLINE\nSMT-EMA-4 + NY-OD-3" in SENT[0] and "Ingen kontakt på" in SENT[0]



def test_account_switch_gives_one_clear_message(setup):
    """Begge EA-ene bytter til en annen konto: én FEIL KONTO-melding, ingen ONLINE, ingen falsk OFFLINE."""
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.10"); hb2(c, "nyod2", ver="4.20")
    SENT.clear()
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "6"})
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "nyod2", "reason": "6"})
    for strat in ("x1r", "nyod2"):
        c.post("/mt5/event", params={"key": "ftmo-key", "strategy": strat,
                                     "text": "X1R v3.10 startet paa konto 1515452918. Leste 5999/5999 1M-bars, siste x."})
        assert hb2(c, strat, login="1515452918").text == "block=feil MT5-konto for denne noekkelen"
    assert len(SENT) == 1 and "FEIL KONTO · SMT-EMA-4 + NY-OD-3" in SENT[0] and "1515452918" in SENT[0]
    assert "feil konto (1515452918)" in telegram_bot.status_text()
    # 10 min senere: EA-vakta sier ikke «ingen kontakt», fordi EA-ene lever paa feil konto
    with SessionLocal() as s:
        for e in ("x1r", "nyod2"):
            s.get(EAState, e).last_seen = guards.now_utc() - timedelta(minutes=10)
        s.commit()
    from app.db import set_setting
    for e in ("x1r", "nyod2"):  # byttet konto rett etter siste kontakt
        set_setting(f"offacct_first:{e}", str(int((guards.now_utc() - timedelta(minutes=10)).timestamp())))
    hb2(c, "x1r", login="1515452918"); hb2(c, "nyod2", login="1515452918")
    asyncio.run(ea_bridge.check_eas())
    assert len(SENT) == 1
    # Tilbake paa riktig konto: én samlet ONLINE for begge EA-ene
    hb2(c, "x1r", ver="3.10"); hb2(c, "nyod2", ver="4.20")
    on = [m for m in SENT if "🟢 ONLINE" in m]
    assert len(on) == 1 and "SMT-EMA-4 + NY-OD-3" in on[0]


def test_new_login_or_nullstill_resets_today(setup):
    from app import guards, registry as rg
    c = setup
    acc = rg.get().account("ftmo1"); strat = rg.get().strategy("x1r")
    hb2(c, "x1r", balance=52324, equity=52324)
    for pos in ("11", "12", "13"):
        c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash", "side": "SELL",
                                      "position": pos, "price": 27000, "sl": 27050, "tp": 26850, "lot": 1, "risk": 250})
        c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": pos, "price": 27050,
                                      "profit": -250, "reason": "SL"})
    assert guards.strategy_counts(strat, acc)[:2] == (3, 3)
    st = guards.reset_account(acc)
    assert st.day_start_balance == 52324 and guards.strategy_counts(strat, acc) == (0, 0, 0.0)
    # Ny MT5-konto med 50 000: dagsstart foelger den nye balansen automatisk
    acc2 = rg.get().account("ftmo1")
    guards.update_state(acc2, login="1515466555", balance=52324, equity=52324)
    guards.update_state(acc2, login="9999999", balance=50000, equity=50000)
    assert guards.get_state("ftmo1").day_start_balance == 50000


def test_mgmt_reported_and_listed_in_strategier(setup):
    c = setup
    hb2(c, "x1r", ver="3.30", mgmt="trail2")
    txt = telegram_bot.strategies_text()
    assert "<b>SMT-EMA-4</b> · x1r · ✅ PÅ" in txt
    assert "📈 Trailing SL fra +2R, 1,5R bak" in txt and "🎯 TP 3R" in txt
    assert "🛑 Maks 3 tap per dag" in txt and "💰 Risiko: 0.5 % per handel" in txt
    assert "🛡 Kontovakt stopper nye: 4 % dag / 9 % totalt" in txt
    assert "➕ Påfyll 0,5x ved +2R (SL til entry)" in txt          # NYSE-OD fra strategies.yaml
    assert "🔂 Kun 1 handel per dag (NY-åpningen)" in txt
    assert "5 risikostyringer" in txt
    assert "⚖️ <b>A/B/C-risiko</b>" in txt and "🟢 <b>A</b> · 0.75 % (1.5x)" in txt   # SMT-EMA-2
    assert "🟡 <b>B</b> · 0.5 % (1x)" in txt and "🟠 <b>C</b> · 0.25 % (0.5x)" in txt
    assert "Ikke meldt av EA-en ennå" in txt      # X1R2 har ikke meldt valget ennå
    SENT.clear()
    hb2(c, "x1r", ver="3.30", mgmt="trail2")
    assert not SENT
    hb2(c, "x1r", ver="3.30", mgmt="off")
    assert len(SENT) == 1 and "RISIKOKONTROLL ENDRET · SMT-EMA-4" in SENT[0] and "Nå: Av: fast SL og TP 3R" in SENT[0]
    assert "🎯 Av: fast SL og TP 3R" in telegram_bot.strategies_text()


def test_trade_without_tp_message(setup):
    c = setup
    hb2(c, "x1r", ver="3.30", mgmt="trail3")
    r = c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash", "side": "BUY",
                                      "position": "88", "price": 27000, "sl": 26950, "tp": "0.00", "lot": 1,
                                      "risk": 250})
    assert r.text.startswith("id=")
    assert "Ingen fast TP (trailing SL)" in SENT[-1] and "TP: ingen" in SENT[-1]



def test_manual_sl_tp_move_and_manual_close_and_stats(setup):
    c = setup
    hb2(c, "x1r", ver="3.40")
    c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash", "side": "BUY",
                                  "position": "55", "price": 27000, "sl": 26900, "tp": 27300, "lot": 1, "risk": 250})
    SENT.clear()
    r = c.post("/mt5/modified", params={"key": "ftmo-key", "strategy": "x1r", "position": "55",
                                        "sl": "27000", "tp": "27300", "old_sl": "26900", "old_tp": "27300"})
    assert r.text == "OK"
    m = SENT[-1]
    assert "✋ SL/TP FLYTTET MANUELT" in m and "🛑 SL: 26900 → <b>27000</b> (BE)" in m and "TP:" not in m
    c.post("/mt5/modified", params={"key": "ftmo-key", "strategy": "x1r", "position": "55", "sl": "27000", "tp": "27500"})
    assert "🎯 TP: 27300 → <b>27500</b> (+5.00 R)" in SENT[-1]
    c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": "55", "price": 27100,
                                  "profit": "250", "reason": "MANUAL"})
    m = SENT[-1]
    assert "✋ TRADE LUKKET" in m and "Lukket manuelt ✋" in m and "flyttet manuelt: 2 ganger" in m
    txt = telegram_bot.stats_text()
    assert "1 trade · 100 % vunnet" in txt and "1 MC" in txt and "✋ Grep inn: 1 · +250 $" in txt
    assert "Ingen lukkede handler ennå" in txt   # NYSE-OD
    assert "1️⃣ <b>SMT-EMA-4</b>\n<i>FTMO 50k</i>\n\n📈 " in txt and "\n📅 Fra " in txt
    assert len(txt) < 4000 and "/accounts" in txt and "/trades" in txt
    trades = telegram_bot.all_trades_text([])
    assert "📜 <b>ALLE HANDLER</b>" in trades and "<b>#" in trades and "🎯 MC · <b>+250 $</b> · +1.00 R · ✋" in trades
    assert "Fant ingen" in telegram_bot.all_trades_text(["finnesikke"])
    assert "#" in telegram_bot.all_trades_text(["x1r", "9"])   # for høy side: siste side
    # /nullstill: handler foer reset telles ikke i /stats
    from app import guards, registry
    guards.reset_account(registry.get().account("ftmo1"))
    txt = telegram_bot.stats_text()
    assert "⏳ <b>Ingen lukkede handler ennå</b>\n• SMT-EMA-4 · <i>FTMO 50k</i>" in txt
    assert "ALLE HANDLER" in telegram_bot.all_trades_text([])   # /trades viser alt, også før reset


def test_pnl_respects_reset_even_without_account_id(setup):
    from app import guards, registry
    from app.db import SessionLocal
    from app.models import Signal
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        s.add(Signal(raw={}, strategy_id="x1r", account_id=None, closed_at=now - timedelta(hours=1), close_profit=750.0))
        s.commit()
    assert telegram_bot.pnl_rows(now - timedelta(days=7), now)["x1r"][3] == 750.0
    guards.reset_account(registry.get().account("ftmo1"))
    assert "x1r" not in telegram_bot.pnl_rows(now - timedelta(days=7), now + timedelta(seconds=1))


def test_restart_after_silent_close_says_how_long(setup):
    from datetime import timedelta
    from app import guards
    from app.models import EAState
    c = setup
    hb2(c, "x1r")
    with SessionLocal() as s:
        st = s.get(EAState, "x1r")
        st.last_seen = guards.now_utc() - timedelta(minutes=3)
        s.commit()
    SENT.clear()
    hb2(c, "x1r")   # MT5 er startet igjen uten at «MT5 ble lukket» kom fram
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                 "text": "X1R v3.40 startet paa konto 1515466555. Leste 5999/6000 1M-bars, siste x."})
    m = [x for x in SENT if "🟢 ONLINE" in x]
    assert len(m) == 1 and "Startet på nytt etter 3 min uten kontakt" in m[0] and "MT5 ble trolig lukket" in m[0]


def test_restart_gap_when_startup_message_comes_before_heartbeat(setup):
    from datetime import timedelta
    from app import guards
    from app.models import EAState
    c = setup
    hb2(c, "x1r")
    with SessionLocal() as s:
        st = s.get(EAState, "x1r")
        st.last_seen = guards.now_utc() - timedelta(minutes=2)
        s.commit()
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                 "text": "X1R v3.40 startet paa konto 1515466555. Leste 5999/6000 1M-bars, siste x."})
    m = [x for x in SENT if "🟢 ONLINE" in x]
    assert len(m) == 1 and "Startet på nytt etter 2 min uten kontakt" in m[0]


def _open_close(c, strategy, pos, profit, reason="SL", kind=None, key="ftmo-key"):
    p = {"key": key, "strategy": strategy, "symbol": "US100.cash", "side": "BUY", "position": str(pos),
         "price": 27000, "sl": 26900, "tp": 27300, "lot": 1, "risk": 250}
    if kind:
        p["kind"] = kind
    c.post("/mt5/opened", params=p)
    if profit is not None:
        c.post("/mt5/closed", params={"key": key, "id": "", "position": str(pos), "price": 27000,
                                      "profit": str(profit), "reason": reason})


def test_milestone_after_100_smt_trades(setup):
    c = setup
    hb2(c, "x1r", ver="3.40")
    for i in range(99):
        _open_close(c, "x1r", 1000 + i, 500 if i % 3 == 0 else -250, "TP" if i % 3 == 0 else "SL")
    assert not any("MILEPÆL" in m for m in SENT)
    _open_close(c, "x1r", 2000, 500, "TP")
    m = [x for x in SENT if "MILEPÆL" in x]
    assert len(m) == 1
    t = m[0]
    assert "100 TRADES" in t and "SMT-EMA-4 · [FTMO 50k]" in t and "Trade 1–100" in t
    assert "Treff: 34 % (backtest 37 %)" in t and "(backtest +0,13 R)" in t
    assert "Resultat: <b>+0 $</b>" in t or "Resultat: <b>" in t
    assert "🟡 <b>Under forventet, men innenfor det normale</b>" in t   # +2 R: under realistisk +5 R
    assert "Forventning skrevet ned 02.12.2026" in t and "<b>+5,0 R</b> ≈ +1 250 $" in t
    assert "8 av 10 mellom -14,5 R og +18,5 R" in t or "mellom −14,5 R og +18,5 R" in t
    assert "Totalt siden start: 100 trades" in t
    _open_close(c, "x1r", 2001, -250)
    assert len([x for x in SENT if "MILEPÆL" in x]) == 1   # bare ved 100, 200, ...


def test_milestone_nyod_waits_for_add_and_includes_it(setup):
    c = setup
    hb2(c, "nyod2", ver="4.30")
    for i in range(29):
        _open_close(c, "nyod2", 3000 + i, -250)
    _open_close(c, "nyod2", 4000, None)                  # hovedtrade åpen
    _open_close(c, "nyod2", 4001, None, kind="add")      # påfyll åpent
    c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": "4000", "price": 27000, "profit": "2500", "reason": "TP"})
    assert not any("MILEPÆL" in m for m in SENT)         # venter på påfyllet
    c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": "4001", "price": 27000, "profit": "1000", "reason": "TP"})
    m = [x for x in SENT if "MILEPÆL" in x]
    assert len(m) == 1 and "30 TRADES" in m[0] and "NY-OD-3" in m[0]
    # 29 × −250 + 2500 + 1000 = −3750 $ = −15 R
    assert "−3 750 $" in m[0] or "-3 750 $" in m[0]
    assert "−15,0 R" in m[0] and "🔴" in m[0]   # NY-OD-3: r10 = −9 R per 30 trades


def test_abc_setup_shown_on_trade(setup):
    c = setup
    hb2(c, "x1r3", key="x1r3-key", login="62161681", ver="3.50")
    SENT.clear()
    c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "BUY",
                                  "position": "77", "price": 27000, "sl": 26950, "tp": 27150, "lot": 1, "risk": 375,
                                  "setup": "A", "bias": "1", "zone": "0", "abc": "1", "risk_pct": "0.75"})
    m = [x for x in SENT if "TRADE TATT" in x][0]
    assert "Oppsett: A (SMT-bias)" in m and "💰 Risiko: <b>375 $</b> (0.75 %)\n🏁 Mål: <b>1125 $</b> (1:3)" in m
    SENT.clear()
    c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "BUY",
                                  "position": "78", "price": 27000, "sl": 26950, "tp": 27150, "lot": 1, "risk": 125,
                                  "setup": "C", "bias": "1", "zone": "0", "lon": "1", "abc": "1", "risk_pct": "0.25"})
    m = [x for x in SENT if "TRADE TATT" in x][0]
    assert "Oppsett: C (SMT-bias + London)" in m
    # Vanlig EMA (uten A/B/C, som konto 3): ingen oppsett-linje
    SENT.clear()
    c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "SELL",
                                  "position": "79", "price": 26996.7, "sl": 27064.2, "tp": 26794.2, "lot": 3.7,
                                  "risk": 250, "setup": "C", "zone": "1", "abc": "0", "risk_pct": "0.50"})
    m = [x for x in SENT if "TRADE TATT" in x][0]
    assert "Oppsett" not in m and "lik risiko" not in m and "(0.50 %)" in m


def test_status_shows_abc_and_mgmt(setup):
    c = setup
    c.get("/mt5/heartbeat", params={"key": "x1r3-key", "strategy": "x1r3", "account": "62161681", "algo": "1",
                                    "vps": "0", "balance": 50000, "equity": 50000, "pos": 0, "ver": "3.53",
                                    "mgmt": "trail2", "abc": "0:1.5:1:0.5"})
    txt = telegram_bot.status_text()
    assert "\n\n   ⚖️ Risiko: A/B/C\n      A 0.75 % · B 0.5 % · C 0.25 %\n\n   I dag:" in txt
    assert txt.count("Risiko: A/B/C") == 3 and "🎯" not in txt   # x1r og x1r2 (SMT-EMA-4) og x1r4 (SMT-EMA-2)


def test_no_trade_today_message_is_clean(setup):
    c = setup
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2",
                                 "text": "Ingen NY-OD-trade i dag: ingen sweep av range innen vinduet"})
    m = [x for x in SENT if "Ingen trade i dag" in x][0]
    assert m.startswith("1️⃣\n📭 NY-OD-3 · FTMO 50k\n\nIngen trade i dag\nGrunn: ingen sweep av range innen vinduet")


def test_overnight_trade_counts_and_day_start(setup):
    """En handel fra i går som lukkes i dag teller som trade i dag (aldri «2 trades · 3 tap»),
    påfyll er ikke egen trade, og tap meldt før første balanse i dag trekkes fra dagsstart."""
    from app import guards, registry as rg
    from app.models import Signal
    c = setup
    acc = rg.get().account("ftmo1"); strat = rg.get().strategy("x1r")
    hb2(c, "x1r", balance=50000, equity=50000)
    for pos in ("21", "22", "23"):
        c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "x1r", "symbol": "US100.cash", "side": "SELL",
                                      "position": pos, "price": 27000, "sl": 27050, "tp": 26850, "lot": 1, "risk": 250})
    _, start, _ = guards.day_window(acc)
    with SessionLocal() as s:  # handel 21 ble åpnet i går kveld
        s.query(Signal).filter(Signal.exec_order_id == "21").one().exec_at = start - timedelta(minutes=30)
        s.commit()
    for pos in ("21", "22", "23"):
        c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "position": pos, "price": 27050,
                                      "profit": -250, "reason": "SL"})
    assert guards.strategy_counts(strat, acc) == (3, 3, -750.0)
    assert guards.strategy_opened_today(strat, acc) == 2
    txt = telegram_bot.status_text()
    assert "3 trades · 3/3 tap" in txt and "2 trades" not in txt
    # Ny dag: første balanse kommer etter at et tap allerede er meldt i dag
    with SessionLocal() as s:
        st = s.get(AccountState, "ftmo1"); st.day_key = "2000-01-01"; s.commit()
    hb2(c, "x1r", balance=49250, equity=49250)
    assert guards.get_state("ftmo1").day_start_balance == 50000


def test_still_offline_reminder_once(setup):
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.10")
    with SessionLocal() as s:
        s.get(EAState, "x1r").last_seen = guards.now_utc() - timedelta(minutes=1)
        s.commit()
    SENT.clear()
    asyncio.run(ea_bridge.check_eas())
    assert len(SENT) == 1 and "🔴 OFFLINE" in SENT[0] and "ONLINE» når EA-en er tilbake" in SENT[0]
    with SessionLocal() as s:
        s.get(EAState, "x1r").last_seen = guards.now_utc() - timedelta(minutes=11)
        s.commit()
    asyncio.run(ea_bridge.check_eas())
    asyncio.run(ea_bridge.check_eas())
    assert len(SENT) == 2 and "FORTSATT OFFLINE" in SENT[1] and "US100-chartet" in SENT[1]
    SENT.clear()
    hb2(c, "x1r", ver="3.10")
    assert any("🟢 ONLINE" in m for m in SENT)


def test_wrong_strategy_id_after_readd_gives_clear_alert_and_no_online(setup):
    c = setup
    hb2(c, "x1r", ver="3.52")
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod",
                                 "text": "NY-OD v4.31 startet paa konto 1515466555. Modus CHALLENGE"})
    assert not any("ONLINE" in m for m in SENT)
    r = hb2(c, "nyod", ver="4.31")
    assert r.text.startswith("block=")
    assert any("FEIL STRATEGI-ID" in m and "InpStrategyId" in m and "nyod2" in m for m in SENT)


def test_mt5_closed_gives_one_offline_and_one_online_for_two_eas(setup):
    """FTMO med to EA-er: MT5 krasjer -> én OFFLINE, og én samlet ONLINE når begge er tilbake."""
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.52"); hb2(c, "nyod2", ver="4.31")
    with SessionLocal() as s:
        s.get(EAState, "x1r").last_seen = guards.now_utc() - timedelta(seconds=40)
        s.get(EAState, "nyod2").last_seen = guards.now_utc() - timedelta(seconds=25)
        s.commit()
    SENT.clear()
    asyncio.run(ea_bridge.check_eas())
    asyncio.run(ea_bridge.check_eas())
    off = [m for m in SENT if "OFFLINE" in m]
    assert len(off) == 1 and "SMT-EMA-4 + NY-OD-3" in off[0]
    SENT.clear()
    hb2(c, "x1r", ver="3.52")
    assert not any("ONLINE" in m for m in SENT)  # venter på NY-OD-3
    hb2(c, "nyod2", ver="4.31")
    on = [m for m in SENT if "ONLINE" in m]
    assert len(on) == 1 and "🟢 ONLINE\nSMT-EMA-4 + NY-OD-3" in on[0]
    assert "v3.52" in on[0] and "v4.31" in on[0] and "Ikke tilbake" not in on[0]
    # Bare én kommer tilbake: etter ventetiden sier meldingen hvem som mangler
    from app.db import set_setting
    for e in ("x1r", "nyod2"):  # forrige ONLINE var for lenge siden
        set_setting(f"ea_online_at:{e}", "0")
    with SessionLocal() as s:
        for e in ("x1r", "nyod2"):
            s.get(EAState, e).last_seen = guards.now_utc() - timedelta(minutes=2)
        s.commit()
    asyncio.run(ea_bridge.check_eas())
    SENT.clear()
    hb2(c, "x1r", ver="3.52")
    asyncio.run(ea_bridge.flush_online(force=True))
    on = [m for m in SENT if "ONLINE" in m]
    assert len(on) == 1 and "Ikke tilbake ennå: NY-OD-3" in on[0]


def test_offline_sent_even_if_mt5_restarts_without_login_first(setup):
    """MT5 krasjer, og starter igjen uten innlogget konto før vakta rekker en runde: OFFLINE skal likevel komme."""
    from datetime import timedelta
    from app import ea_bridge, guards
    from app.db import set_setting
    c = setup
    hb2(c, "x1r")
    with SessionLocal() as s:
        st = s.query(EAState).first()
        st.last_seen = guards.now_utc() - timedelta(minutes=2)
        eid = st.id
        s.commit()
    now = guards.now_utc().timestamp()
    set_setting(f"offacct:{eid}", f"0|{now:.3f}")
    set_setting(f"offacct_first:{eid}", str(int(now)))
    SENT.clear()
    asyncio.run(ea_bridge.check_eas())
    assert any("🔴 OFFLINE" in m for m in SENT)


def test_offline_is_retried_if_telegram_send_fails(setup, monkeypatch):
    """Telegram avviser OFFLINE (f.eks. 429): EA-en blir ikke stående som borte uten varsel, neste runde prøver igjen."""
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r")
    with SessionLocal() as s:
        s.get(EAState, "x1r").last_seen = guards.now_utc() - timedelta(seconds=40)
        s.commit()

    async def failing(method, **payload):
        return {"ok": False, "error_code": 500, "description": "x"}
    monkeypatch.setattr(telegram_bot, "call", failing)
    SENT.clear()
    asyncio.run(ea_bridge.check_eas())
    monkeypatch.setattr(telegram_bot, "call", fake_call)
    asyncio.run(ea_bridge.check_eas())
    assert sum("🔴 OFFLINE" in m for m in SENT) == 1


def test_close_all_terminals_in_order_gives_offline_for_each(setup, monkeypatch):
    """Krasjtest: MT5 på konto 1, 2 og 3 lukkes etter hverandre. Hver konto skal få sin OFFLINE,
    også med ekte Telegram-kø (1,1 s mellom meldinger)."""
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r"); hb2(c, "nyod2")
    hb2(c, "nyod", key="nyod-key", login="62161676")
    hb2(c, "x1r3", key="x1r3-key", login="62161681")

    async def fake_raw(method, **payload):
        return await fake_call(method, **payload)
    monkeypatch.setattr(telegram_bot, "call", telegram_bot.call.__wrapped__ if hasattr(telegram_bot.call, "__wrapped__") else telegram_bot.call)
    monkeypatch.setattr(telegram_bot, "_call", fake_raw)
    telegram_bot._send_lock = None
    telegram_bot._last_send = 0.0

    def age(eid, sec):
        with SessionLocal() as s:
            s.get(EAState, eid).last_seen = guards.now_utc() - timedelta(seconds=sec)
            s.commit()
    SENT.clear()
    age("x1r", 25); age("nyod2", 25)          # konto 1 lukket først
    asyncio.run(ea_bridge.check_eas())
    age("nyod", 22)                            # konto 2
    asyncio.run(ea_bridge.check_eas())
    age("x1r3", 21)                            # konto 3
    asyncio.run(ea_bridge.check_eas())
    asyncio.run(ea_bridge.check_eas())
    off = [m for m in SENT if "🔴 OFFLINE" in m]
    assert len(off) == 3, (off, get_setting_log())
    assert "FTMO 50k" in off[0] and "Pepperstone 1" in off[1] and "Pepperstone 2" in off[2]


def get_setting_log():
    from app.db import get_setting
    return get_setting("vakt_log")


def test_two_processes_one_offline_and_one_online_per_account(setup, monkeypatch):
    """Render kjører to prosesser: bare én vakt, og hver overgang (OFFLINE/ONLINE) meldes nøyaktig én gang,
    også når heartbeat og startmelding kommer samtidig i hver sin prosess."""
    from datetime import timedelta
    from app import ea_bridge, guards, registry as reg
    c = setup
    hb2(c, "x1r"); hb2(c, "nyod2")
    hb2(c, "nyod", key="nyod-key", login="62161676")
    hb2(c, "x1r3", key="x1r3-key", login="62161681")

    async def slow_call(method, **payload):
        await asyncio.sleep(0.01)  # la andre oppgaver slippe til midt i sendingen
        return await fake_call(method, **payload)
    monkeypatch.setattr(telegram_bot, "call", slow_call)
    # Prosess B har vakta; prosess A får den ikke
    monkeypatch.setattr(ea_bridge, "_ME", "B")
    assert ea_bridge._hold_lease()
    monkeypatch.setattr(ea_bridge, "_ME", "A")
    assert not ea_bridge._hold_lease()
    monkeypatch.setattr(ea_bridge, "_ME", "B")

    with SessionLocal() as s:
        for e, sec in (("x1r", 30), ("nyod2", 30), ("nyod", 26), ("x1r3", 22)):
            s.get(EAState, e).last_seen = guards.now_utc() - timedelta(seconds=sec)
        s.commit()
    SENT.clear()

    async def run_watch():
        await asyncio.gather(ea_bridge.check_eas(), ea_bridge.check_eas())
    asyncio.run(run_watch())
    off = [m for m in SENT if "OFFLINE" in m]
    assert len(off) == 3, off

    # Alle kommer tilbake; hver EA melder seg to ganger samtidig (heartbeat + startmelding i hver sin prosess)
    SENT.clear()
    r = reg.get()

    async def back():
        jobs = []
        for sid in ("x1r", "nyod2", "nyod", "x1r3"):
            st = r.strategy(sid)
            acc = r.account(st.account_id)
            jobs += [ea_bridge._went_online(acc, st, "1.0"), ea_bridge._went_online(acc, st, "1.0")]
        await asyncio.gather(*jobs)
        await ea_bridge.flush_online(force=True)
    asyncio.run(back())
    on = [m for m in SENT if "ONLINE" in m]
    assert len(on) == 3, on
    assert sum("FTMO 50k" in m for m in on) == 1


def test_no_false_offline_right_after_online_from_startup_message(setup, monkeypatch):
    """Begge EA-ene fjernes fra chartet og legges på igjen. Mens samlet ONLINE sendes (Telegram-køen venter),
    kjører EA-vakta en runde: den skal ikke melde OFFLINE med gammel «sist sett» for EA-en som nettopp startet."""
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.54"); hb2(c, "nyod2", ver="4.32")
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "nyod2", "reason": "1"})
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "1"})
    with SessionLocal() as s:  # fjernet for 2,5 min siden
        for e in ("x1r", "nyod2"):
            s.get(EAState, e).last_seen = guards.now_utc() - timedelta(seconds=150)
        s.commit()
    hb2(c, "x1r", ver="3.54")  # SMT-EMA-1 tilbake først (venter på NY-OD-3 i samlet ONLINE)

    async def watch_while_sending(method, **payload):
        res = await fake_call(method, **payload)
        if "ONLINE" in payload.get("text", ""):
            await ea_bridge.check_eas()  # vakta slipper til mens ONLINE sendes
        return res
    monkeypatch.setattr(telegram_bot, "call", watch_while_sending)
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2",
                                 "text": "NY-OD v4.32 startet paa konto 1515466555. Modus CHALLENGE, risiko 1.00 %."})
    asyncio.run(ea_bridge.check_eas())
    assert any("🟢 ONLINE" in m for m in SENT), SENT
    assert not any("OFFLINE" in m for m in SENT), SENT


def test_render_blocks_ea_after_max_losses_and_flags_trade(setup):
    """3 tap i dag: heartbeat svarer block= (EA-en følger den), og en handel som likevel tas merkes."""
    c = setup
    kw = dict(key="x1r3-key", login="62161681")
    assert hb2(c, "x1r3", **kw).text == "NONE"
    for i in range(3):
        c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "SELL",
                                      "position": str(300 + i), "price": 27000, "sl": 27050, "tp": 26850,
                                      "lot": 1, "risk": 250})
        c.post("/mt5/closed", params={"key": "x1r3-key", "id": "", "position": str(300 + i), "price": 27050,
                                      "profit": "-50", "reason": "MANUAL" if i == 2 else "SL"})
    r = hb2(c, "x1r3", **kw)
    assert r.text == "block=3 tap i dag (maks 3)"
    c.post("/mt5/opened", params={"key": "x1r3-key", "strategy": "x1r3", "symbol": "NAS100", "side": "SELL",
                                  "position": "399", "price": 27000, "sl": 27050, "tp": 26850, "lot": 1, "risk": 250})
    assert "Tatt selv om grensen var nådd" in SENT[-1] and "3 tap i dag (maks 3)" in SENT[-1]


def test_status_splits_closed_and_open_pnl(setup):
    c = setup
    from app import guards, registry
    hb2(c, "x1r3", key="x1r3-key", login="62161681", balance=50000, equity=50000)
    guards.reset_account(registry.get().account("konto3"))
    hb2(c, "x1r3", key="x1r3-key", login="62161681", balance=50433, equity=50423, pos=1)
    txt = telegram_bot.status_text("konto3")
    assert "Konto i dag: <b>+433 $</b>" in txt and "Åpen posisjon nå: -10 $" in txt


def test_daily_summary_layout(setup):
    c = setup
    hb2(c, "x1r", balance=52805, equity=52805)
    txt = telegram_bot.daily_summary_text()
    print(txt)
    assert "1️⃣ <b>FTMO 50 000$</b> · 🟢Free Trial" in txt and "Siden start: <b>+2 805 $</b> (+5.61 %)" in txt
    assert "🛡 Dagstap 0.00 / 5 % · 0.00 / 10 %" in txt and "Ingen trades i dag" in txt
    assert "2️⃣ <b>Pepperstone 1</b> · [Demo]" in txt and "equity" not in txt


def test_ea_config_change_message(setup):
    c = setup
    hb2(c, "nyod2")
    t = "NY-OD v4.40 (NY-OD-3: bias + CPI/FOMC) startet paa konto 1515466555. Modus CHALLENGE, risiko {} %, NY = server - 7 t."
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2", "text": t.format("1.00")})
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2", "text": t.format("0.75")})
    m = [x for x in SENT if "Endring i EA" in x]
    assert len(m) == 1 and "]\n\nNY-OD v4.40\nstartet på konto 1515466555." in m[0] and "CPI/FOMC" not in m[0]
    assert "Fra:\nCHALLENGE, risiko 1 %" in m[0] and m[0].endswith("Til:\nCHALLENGE, risiko 0.75 %")
    assert not any("startet paa konto" in x for x in SENT)
    assert not any("ONLINE" in x for x in SENT)
    # også når siste ONLINE er over 2 min gammel: fortsatt bare «Endring i EA»
    from app.db import SessionLocal
    from app.models import Setting
    with SessionLocal() as s:
        for row in s.query(Setting).filter(Setting.key.like("ea_online_at:%")):
            row.value = "0"
        s.commit()
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2", "text": t.format("1.00")})
    assert any("Endring i EA" in x for x in SENT) and not any("ONLINE" in x for x in SENT)


def test_manual_trade_reported_as_own_strategy(setup):
    """Handel tatt for hånd i MT5 (magic 0): meldes som «✋ Manuelt», holdes utenfor EA-ens tall."""
    from app import telegram_bot as tb
    c = setup
    hb(c)
    r = c.post("/mt5/opened", params={"key": "ftmo-key", "strategy": "manual", "symbol": "US100.cash", "side": "BUY",
                                      "position": "900", "price": "26000.0", "sl": "25950.0", "tp": "26100.0",
                                      "lot": "1", "risk": "50"})
    assert r.text.startswith("id=")
    assert any("✅ TRADE TATT" in m and "1️⃣ ✋ Manuelt · [FTMO 50k]" in m for m in SENT)
    c.post("/mt5/closed", params={"key": "ftmo-key", "id": "", "price": "26100", "profit": "100",
                                  "reason": "MANUAL", "position": "900"})
    assert any("TRADE LUKKET" in m and "✋ Manuelt" in m and "MC" in m for m in SENT)
    with SessionLocal() as s:
        sig = s.get(Signal, int(r.text[3:]))
        assert sig.strategy_id == "manual-ftmo1" and sig.close_profit == 100
    status = tb.status_text()
    assert "✋ Manuelt: 1 trade" in status and "<b>✋ Manuelt</b>" in status
    assert "SMT-EMA-4: 0 trades" in status  # EA-ens tall er urørt
    assert "✋ Manuelt" in tb.daily_summary_text() and "✋ Manuelt" in tb.pnl_text()


def test_bye_on_process_without_telegram_still_gives_offline(setup, monkeypatch):
    """EA fjernet fra chartet, men bye-meldingen traff en prosess uten Telegram: EA-vakta skal melde OFFLINE."""
    from datetime import timedelta
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r"); hb2(c, "nyod2")
    on = telegram_bot.enabled
    monkeypatch.setattr(telegram_bot, "enabled", lambda: False)
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "x1r", "reason": "1"})
    monkeypatch.setattr(telegram_bot, "enabled", on)
    assert not any("OFFLINE" in m for m in SENT)
    with SessionLocal() as s:
        s.get(EAState, "x1r").last_seen = guards.now_utc() - timedelta(seconds=60)
        s.commit()
    hb2(c, "nyod2")
    asyncio.run(ea_bridge.check_eas())
    assert sum("🔴 OFFLINE" in m and "SMT-EMA-4" in m for m in SENT) == 1, SENT


def test_config_change_after_offline_also_gives_online(setup):
    """EA fjernet (OFFLINE meldt) og lagt på igjen med ny risiko: både «Endring i EA» og ONLINE."""
    c = setup
    hb2(c, "nyod2")
    t = "NY-OD v4.43 startet paa konto 1515466555. Modus CHALLENGE, risiko {} %."
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2", "text": t.format("0.75")})
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "nyod2", "reason": "1"})
    assert any("OFFLINE" in m for m in SENT)
    SENT.clear()
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2", "text": t.format("1.00")})
    assert any("Endring i EA" in m for m in SENT) and any("ONLINE" in m for m in SENT), SENT


def test_weekend_window():
    from app import guards
    ny = __import__("zoneinfo").ZoneInfo("America/New_York")
    w = lambda *a: guards.weekend(datetime(*a, tzinfo=ny))
    assert not w(2026, 12, 18, 16, 59)   # fredag før stenging
    assert w(2026, 12, 18, 17, 0)        # fredag 17:00 NY = 23:00 norsk tid
    assert w(2026, 12, 19, 12, 0)        # lørdag
    assert w(2026, 12, 20, 17, 59)       # søndag før åpning
    assert not w(2026, 12, 20, 18, 0)    # søndag 18:00 NY: markedet åpner
    assert not w(2026, 12, 21, 3, 0)     # mandag


def test_weekend_no_ea_alerts_unless_over_one_day(setup, monkeypatch):
    from app import ea_bridge, guards
    c = setup
    hb2(c, "x1r", ver="3.10")
    hb2(c, "nyod2", ver="4.20")
    SENT.clear()
    monkeypatch.setattr(guards, "weekend", lambda now=None: True)
    # MT5 lukkes, Algo slås av, megleren borte, EA stille i 10 min: ingen meldinger i helga
    hb2(c, "x1r", algo="0")
    hb2(c, "x1r", algo="0", conn="0")
    c.post("/mt5/bye", params={"key": "ftmo-key", "strategy": "nyod2", "reason": "9"})
    with SessionLocal() as s:
        s.get(EAState, "nyod2").last_seen = guards.now_utc() - timedelta(minutes=10)
        s.commit()
    asyncio.run(ea_bridge.check_eas())
    # Startet på nytt i helga: ingen «Startet på nytt»
    c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "nyod2",
                                 "text": "NY-OD v4.20 startet paa konto 1515466555"})
    assert SENT == [], SENT
    # Over 1 døgn uten kontakt: da varsles det, også i helga (én gang, uten påminnelse rett etter)
    with SessionLocal() as s:
        s.get(EAState, "nyod2").last_seen = guards.now_utc() - timedelta(hours=25)
        s.commit()
    asyncio.run(ea_bridge.check_eas())
    asyncio.run(ea_bridge.check_eas())
    off = [m for m in SENT if "OFFLINE" in m]
    assert len(SENT) == 1 and len(off) == 1 and "NY-OD-3" in off[0] and "Helg" in off[0]
    SENT.clear()
    # Markedet åpner med Algo fortsatt av: nå kommer varselet
    monkeypatch.setattr(guards, "weekend", lambda now=None: False)
    hb2(c, "x1r", algo="0", conn="1")
    assert any("Algo Trading er slått AV" in m for m in SENT), SENT
    SENT.clear()
    hb2(c, "x1r", algo="1")
    assert any("Algo Trading er på igjen" in m for m in SENT)


def test_weekend_algo_off_and_on_again_is_silent(setup, monkeypatch):
    from app import guards
    c = setup
    hb2(c, "x1r", ver="3.10")
    SENT.clear()
    monkeypatch.setattr(guards, "weekend", lambda now=None: True)
    hb2(c, "x1r", algo="0")
    monkeypatch.setattr(guards, "weekend", lambda now=None: False)
    hb2(c, "x1r", algo="1")  # slått på igjen rett etter at markedet åpnet: ingen «på igjen» uten «av»
    hb2(c, "x1r", algo="1")
    assert not any("Algo" in m for m in SENT), SENT
