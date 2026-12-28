"""Konto-livssyklus (FTMO-fase, mål, 10017), samlet lukkemelding (MC + påfyll), /varsler og /handler."""
from datetime import datetime, timedelta, timezone

from app import ea_bridge, guards, lifecycle, registry, telegram_bot
from app.db import SessionLocal
from app.models import AccountRun, Signal
from tests.test_system import SENT, hb2, setup  # noqa: F401  (fixture)


def _opened(c, pos, days_ago=0, kind="", strategy="x1r", lot=1, risk=250, key="ftmo-key", sym="US100.cash"):
    params = {"key": key, "strategy": strategy, "symbol": sym, "side": "BUY", "position": pos,
              "price": 27000, "sl": 26900, "tp": 27300, "lot": lot, "risk": risk}
    if kind:
        params["kind"] = kind
    c.post("/mt5/opened", params=params)
    if days_ago:
        with SessionLocal() as s:
            r = s.query(Signal).filter(Signal.exec_order_id == pos).one()
            r.exec_at = r.received_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
            s.commit()


def _closed(c, pos, profit, reason="TP", key="ftmo-key"):
    c.post("/mt5/closed", params={"key": key, "id": "", "position": pos, "price": 27100,
                                  "profit": profit, "reason": reason})


def test_ftmo_trial_passes_and_trade_disabled_ends_it_once(setup):
    c = setup
    hb2(c, "x1r")
    run = lifecycle.current("ftmo1")
    assert run.kind == "ftmo_trial" and run.status == "active" and run.login == "1515466555"
    _opened(c, "T1", days_ago=1)
    _closed(c, "T1", 1500)
    _opened(c, "T2")
    _closed(c, "T2", 1300)
    SENT.clear()
    hb2(c, "x1r", balance=52800, equity=52800)
    assert lifecycle.current("ftmo1").status == "passed"
    assert any("🎉 BESTÅTT · FTMO Free Trial 1" in m and "✅ Profit target 2 500 $" in m for m in SENT)
    assert any("🎯 <b>+5 % NÅDD</b>" in m and "Dette er målet for denne kontoen" in m for m in SENT)
    assert "Free Trial 1 er bestått" in (guards.account_block(registry.get().account("ftmo1")) or "")
    r = hb2(c, "x1r", balance=52800, equity=52800)
    assert r.text.startswith("block=")
    SENT.clear()
    for _ in range(3):
        c.post("/mt5/event", params={"key": "ftmo-key", "strategy": "x1r",
                                     "text": "Signal KJOEP 2026.12.03 19:10 ble ikke tatt: Ordren feilet: retcode 10017 trade disabled"})
    assert SENT == []  # bestått er alt meldt: 10017 etterpå gir ikke nytt kort
    assert lifecycle.current("ftmo1").ended_at is not None
    txt = lifecycle.accounts_text()
    assert "📚 <b>HISTORIKK</b>" in txt and "FTMO Free Trial: <b>1</b> (1 bestått)" in txt
    assert "✅ Min. 2 handelsdager: 2" in txt
    # /fase starter ny periode (Challenge fase 1)
    msg = lifecycle.set_phase(registry.get().account("ftmo1"), "p1")
    assert "ny periode" in msg and lifecycle.current("ftmo1").kind == "ftmo_p1"
    assert guards.account_block(registry.get().account("ftmo1")) is None


def test_new_login_starts_new_run(setup):
    c = setup
    hb2(c, "x1r")
    first = lifecycle.current("ftmo1").id
    from app.db import SessionLocal as S
    from app.models import AccountState
    with S() as s:
        s.get(AccountState, "ftmo1").login = "999"
        s.commit()
    lifecycle.ensure(registry.get().account("ftmo1"))
    with SessionLocal() as s:
        assert s.query(AccountRun).filter(AccountRun.account_id == "ftmo1").count() == 2
    assert lifecycle.current("ftmo1").id != first


def test_breach_marks_failed(setup):
    c = setup
    hb2(c, "x1r")
    hb2(c, "x1r", balance=50000, equity=44000, pos=1)
    assert lifecycle.current("ftmo1").status == "failed"
    assert any("❌ STRØKET" in m for m in SENT)


def test_manual_close_all_with_add_gives_one_message_with_mc(setup):
    c = setup
    hb2(c, "nyod2")
    _opened(c, "M1", strategy="nyod2", lot=5)
    _opened(c, "A1", strategy="nyod2", kind="add", lot=2.5)
    SENT.clear()
    _closed(c, "M1", 900, "MANUAL")
    assert SENT == []            # venter på påfyllet
    _closed(c, "A1", 334, "MANUAL")
    assert len(SENT) == 1
    m = SENT[0]
    assert "✋ TRADE LUKKET" in m and "<b>MC</b>" in m and "➕ Påfyll" in m and "+1 234.00 USD" in m
    assert "\n   MT5 · 1515466555\n" in m and "📊 I dag: 1 trade\n   2 MC | <b>+1 234 $</b>" in m and "🏁 Siden start: <b>+1 234 $</b>\n   (+2.47 %) · Mål: 5 %" in m and "Hoved +900.00 · påfyll +334.00" in m
    assert "🏁 Siden start" in m
    txt = telegram_bot.trades_text()
    assert "<b>MC</b> · <b>+1 234 $</b>" in txt and "➕1" in txt
    assert "Påfyll" in telegram_bot.trade_text("#" + txt.split("#")[1].split(" ")[0])


def test_unreported_close_waits_then_one_message(setup, monkeypatch):
    c = setup
    hb2(c, "nyod2")
    _opened(c, "M2", strategy="nyod2", days_ago=1)
    SENT.clear()
    hb2(c, "nyod2", pos=0)
    assert not any("TRADE LUKKET" in m for m in SENT)   # venter på lukkemeldingen fra EA-en
    monkeypatch.setattr(ea_bridge, "RECONCILE_GRACE", 0)
    hb2(c, "nyod2", pos=0)
    assert sum("TRADE LUKKET" in m for m in SENT) == 1, SENT
    assert any("<b>MC</b>" in m and "beregnet fra balansen" in m for m in SENT)
    # lukkingen kommer likevel: resultatet rettes
    _closed(c, "M2", 500, "MANUAL")
    assert "<b>MC</b>" in SENT[-1] and "+500.00 USD" in SENT[-1]


def test_add_event_and_notify_toggle(setup):
    c = setup
    hb2(c, "nyod")
    SENT.clear()
    c.post("/mt5/event", params={"key": "nyod-key", "strategy": "nyod",
                                 "text": "+2.0R naadd: paafyll 2.50 lot, SL flyttet til entry 27307.0"})
    m = SENT[-1]
    assert "📈 RISIKOSTYRING" in m and "➕ Påfyll: 2.50 lot" in m and "SL flyttet til entry: 27307.0" in m
    assert "🖥 MT5 · 62161676" in m
    assert telegram_bot.toggle_notify("handel") is False
    SENT.clear()
    c.post("/mt5/event", params={"key": "nyod-key", "strategy": "nyod",
                                 "text": "+2.0R naadd: paafyll 2.50 lot, SL flyttet til entry 27307.0"})
    assert SENT == []
    text, kb = telegram_bot.notify_view()
    assert "🔕 📈 Handler" in text and kb["inline_keyboard"][0][0]["callback_data"] == "nv:handel"
    telegram_bot.toggle_notify("handel")
    assert telegram_bot.wants("handel")



def test_unknown_result_is_estimated_from_balance_and_can_be_fixed(setup):
    c = setup
    hb2(c, "nyod2")
    _opened(c, "M9", strategy="nyod2", lot=5, days_ago=0)
    _opened(c, "A9", strategy="nyod2", kind="add", lot=2.5)
    now = datetime.now(timezone.utc)
    with SessionLocal() as s:     # slik det ble før: lukket som «ukjent» uten resultat
        for r in s.query(Signal).all():
            r.closed_at, r.close_reason = now, "UKJENT"
        s.commit()
    SENT.clear()
    hb2(c, "nyod2", balance=52400, equity=52400, pos=0)
    with SessionLocal() as s:
        prof = sorted(r.close_profit for r in s.query(Signal).all())
    assert prof == [800.0, 1600.0]
    assert SENT == []   # stille: ingen ekstra lukkemelding
    assert "1 trade\n      I dag: <b>+2 400 $</b> · 0 tap\n      <i>2 MC</i>" in telegram_bot.status_text()
    m = telegram_bot.fix_trade(str(min(r for r in [1, 2])), "mc")
    assert "✅ Rettet" in m and "<b>MC</b>" in m
    assert "<b>MC</b> · <b>+2 400 $</b>" in telegram_bot.trades_text()


def test_new_command_adopts_next_login(setup):
    c = setup
    hb2(c, "x1r")
    assert "Skriv /new" in lifecycle.new_account("tull")
    assert "Klar for ny konto: FTMO Challenge · fase 1" in lifecycle.new_account("ftmoCP1")
    SENT.clear()
    r = hb2(c, "x1r", login="1520012345")
    assert not r.text.startswith("block=")
    assert any("NY KONTO KOBLET PÅ" in m for m in SENT)
    assert registry.get().account("ftmo1").login == "1520012345"
    hb2(c, "x1r", login="1520012345")
    run = lifecycle.current("ftmo1")
    assert run.kind == "ftmo_p1" and run.login == "1520012345" and run.status == "active"
    assert "FTMO Challenge · fase 1 1" in lifecycle.accounts_text()
    assert "FTMO-kontoer totalt: <b>2</b>" in lifecycle.accounts_text()
    from app.db import set_setting
    set_setting("login_override:ftmo1", "")   # ikke la neste test arve den nye kontoen


def test_trade_before_start_date_counts_by_login_and_pnl_follows_mt5(setup):
    c = setup
    hb2(c, "x1r")
    _opened(c, "E1", days_ago=6)          # åpnet før «start: 2026-12-01» i fila, men på samme MT5-konto
    _closed(c, "E1", 750)
    _opened(c, "E2")
    _closed(c, "E2", 2054.6)
    hb2(c, "x1r", balance=52804.6, equity=52804.6)
    acc = registry.get().account("ftmo1")
    run = lifecycle.current("ftmo1")
    assert round(lifecycle._profit(acc, run)[1], 2) == 2804.6
    assert round(lifecycle.period_pnl(acc)[0], 2) == 2804.6 and lifecycle.gap(acc, run) is None
    blk = "\n".join(lifecycle.all_accounts_blocks())
    assert "🔝 Topp +2 805 $" in blk and "📉 Maks dagstap 0 $ · maks DD" in blk
    with SessionLocal() as s:
        assert {r.login for r in s.query(Signal).all()} == {"1515466555"}
    hb2(c, "x1r", balance=52900, equity=52900)   # 95.40 $ i MT5 uten registrert handel
    assert "⚠️ +95 $ i MT5 er ikke registrert" in lifecycle.summary_text(acc, lifecycle.current("ftmo1"))


def test_passed_account_pnl_uses_balance_and_old_trade_closed_in_period_counts(setup):
    c = setup
    hb2(c, "x1r")
    _opened(c, "O1", days_ago=6)
    with SessionLocal() as s:     # eldre handel uten login, åpnet før startdato, lukket i perioden
        r = s.query(Signal).filter(Signal.exec_order_id == "O1").one()
        r.login = None
        s.commit()
    _closed(c, "O1", 749.71)
    hb2(c, "x1r", balance=52804.6, equity=52804.6)
    acc = registry.get().account("ftmo1")
    assert lifecycle._profit(acc, lifecycle.current("ftmo1"))[1] == 749.71
    with SessionLocal() as s:
        s.query(AccountRun).update({AccountRun.status: "passed"})
        s.commit()
    assert round(lifecycle.period_pnl(acc)[0], 2) == 2804.6
    assert "💵 Siden " in telegram_bot.status_text()


def test_new_works_after_mt5_already_logged_in(setup):
    c = setup
    hb2(c, "x1r")
    r = hb2(c, "x1r", login="1530000001")      # MT5 logget inn på ny konto FØR /new
    assert r.text.startswith("block=")
    lifecycle.new_account("ftmoFT")
    SENT.clear()
    r = hb2(c, "x1r", login="1530000001")
    assert not r.text.startswith("block=") and any("NY KONTO KOBLET PÅ" in m for m in SENT)
    hb2(c, "x1r", login="1530000001")
    run = lifecycle.current("ftmo1")
    assert run.kind == "ftmo_trial" and run.login == "1530000001"
    assert "FTMO Free Trial 2" in lifecycle.accounts_text()
    blocks = lifecycle.all_accounts_blocks()
    txt = "\n\n".join(blocks)
    assert "FTMO Free Trial 2" in txt and "📚 <b>TIDLIGERE KONTOER</b>" in txt
    assert "byttet til ny MT5-konto" in txt     # gammel FTMO-konto vises fortsatt, som avsluttet
    assert all(len(p) < 3900 for p in telegram_bot._chunks(blocks))
    assert "1️⃣ 🏦 <b>FTMO 50k Swing Account</b>\n   Free Trial · x2" in telegram_bot.status_text()
    txt = telegram_bot.status_text()
    assert "   MT5 · 1530000001\n   💵 Siden " in txt and " $</b>\n\n   🟢 SMT-EMA-4" in txt
    from app.db import set_setting
    set_setting("login_override:ftmo1", "")


def test_nystart_restarts_period_on_same_login(setup):
    c = setup
    hb2(c, "nyod", key="nyod-key", login="62161676", balance=48000, equity=48000)
    _opened(c, "OLD1", days_ago=2, strategy="nyod", key="nyod-key")
    _closed(c, "OLD1", -2000, reason="SL", key="nyod-key")
    acc = registry.get().account("konto2")
    assert lifecycle.period_pnl(acc)[0] == -2000
    msg = lifecycle.restart(acc)
    assert "startet på nytt" in msg and "48 000.00 $" in msg
    acc = registry.get().account("konto2")
    assert acc.initial_balance == 48000
    run = lifecycle.current("konto2")
    assert run.status == "active" and run.initial_balance == 48000 and run.login == "62161676"
    assert lifecycle.period_pnl(acc)[0] == 0
    assert lifecycle._trades(acc, run) == []          # gammel handel på samme login er ikke med
    hb2(c, "nyod", key="nyod-key", login="62161676", balance=48000, equity=48000)
    assert guards.levels(acc, guards.get_state("konto2")).total_pnl == 0
    with SessionLocal() as s:
        old = s.query(AccountRun).filter(AccountRun.account_id == "konto2").order_by(AccountRun.id).first()
    assert old.status == "ended" and len(lifecycle._trades(acc, old)) == 1
    # Ny handel etter nystart telles i den nye perioden
    _opened(c, "NEW1", strategy="nyod", key="nyod-key")
    assert len(lifecycle._trades(acc, lifecycle.current("konto2"))) == 1


def test_account_without_eas_shows_clean_line(setup, monkeypatch):
    reg = registry.get()
    for sid in [s for s, v in reg.strategies.items() if v.account_id == "konto3"]:
        monkeypatch.delitem(reg.strategies, sid)
    txt = telegram_bot.status_text()
    assert "Ingen EA nå (ny strategi kommer)" in txt
    assert "Ingen EA nå" in telegram_bot.status_text("konto3")


def test_removed_strategy_history_does_not_break_commands(setup, monkeypatch):
    c = setup
    _opened(c, "K3", days_ago=1, strategy="x1r3", key="x1r3-key")
    _closed(c, "K3", -250, reason="SL", key="x1r3-key")
    reg = registry.get()
    for sid in [s for s, v in reg.strategies.items() if v.account_id == "konto3"]:
        monkeypatch.delitem(reg.strategies, sid)
    hdr = {"x-telegram-bot-api-secret-token": telegram_bot.webhook_secret()}
    SENT.clear()
    for cmd in ["/status", "/stats", "/pnl", "/trades", "/trades konto3", "/handler", "/accounts", "/konto konto3",
                "/nystart konto3", "/nystart"]:
        r = c.post("/telegram/webhook", headers=hdr, json={"message": {"chat": {"id": 42}, "text": cmd}})
        assert r.status_code == 200, cmd
    assert len(SENT) >= 10
    assert not any("Traceback" in m or "Feil" in m[:10] for m in SENT)


def test_deposit_is_not_profit_and_ftmo_head(setup):
    c = setup
    hb2(c, "nyod", key="nyod-key", login="62161676", balance=50000, equity=50000)
    acc = registry.get().account("konto2")
    hb2(c, "nyod", key="nyod-key", login="62161676", balance=50200, equity=50200)
    assert lifecycle.period_pnl(acc)[0] == 200
    assert "Innskudd 200 $" in lifecycle.deposit(acc, 200)
    acc = registry.get().account("konto2")
    assert lifecycle.period_pnl(acc)[0] == 0
    assert guards.levels(acc, guards.get_state("konto2")).total_pnl == 0
    hb2(c, "x1r")
    lifecycle.set_phase(registry.get().account("ftmo1"), "p1")
    txt = telegram_bot.status_text()
    assert "🏦 <b>FTMO 50k Swing Account</b>\n   Challenge, Phase 1 · x1\n   MT5 · 1515466555" in txt


def test_deposit_without_ea_is_not_loss_and_repair(setup, monkeypatch):
    from app.db import get_setting, set_setting
    from app.models import AccountState, EAState
    c = setup
    hb2(c, "x1r3", key="x1r3-key", login="62161681", balance=49909, equity=49909)
    reg = registry.get()
    for sid in [s for s, v in reg.strategies.items() if v.account_id == "konto3"]:
        monkeypatch.delitem(reg.strategies, sid)
    with SessionLocal() as s:
        for r in s.query(EAState).filter(EAState.account_id == "konto3"):
            r.last_seen = datetime.now(timezone.utc) - timedelta(hours=2)
        s.commit()
    acc = registry.get().account("konto3")
    before = lifecycle.period_pnl(acc)[0]
    lifecycle.deposit(acc, 200)
    acc = registry.get().account("konto3")
    assert lifecycle.period_pnl(acc)[0] == before
    assert guards.get_state("konto3").balance == 50109
    # Engangsreparasjon: innskudd registrert uten at balansen ble flyttet
    with SessionLocal() as s:
        s.get(AccountState, "konto3").balance = 49909
        s.commit()
    set_setting("dep_fix_0712b", "")
    lifecycle.repair_deposits()
    st = guards.get_state("konto3")
    assert get_setting("dep_fix_0712b") == "1"
    assert lifecycle.period_pnl(acc)[0] == 0 and st.balance - st.day_start_balance == 0   # ingen handler: P/L 0


def test_new_account_with_other_size_counts_from_new_initial_balance(setup):
    """Fra 50k til 10k: med ny startbalanse i fila gir den nye kontoen verken kontostopp eller «lukk alt»."""
    import dataclasses
    from app.db import set_setting
    c = setup
    hb2(c, "x1r", balance=49413, equity=49413)
    reg = registry.get()
    old = reg.accounts["ftmo1"]
    prog = registry._parse_program({"type": "ftmo_trial", "swing": False}, "test")
    reg.accounts["ftmo1"] = dataclasses.replace(old, initial_balance=10000.0, name="FTMO 10k", program=prog)
    try:
        assert hb2(c, "x1r", login="1530000002", balance=10000, equity=10000).text.startswith("block=")
        lifecycle.new_account("ftmoCP1", "1530000002")
        for _ in range(2):
            r = hb2(c, "x1r", login="1530000002", balance=10000, equity=10000)
            assert not r.text.startswith("block=") and "close_all" not in r.text
        acc, run = reg.account("ftmo1"), lifecycle.current("ftmo1")
        assert run.initial_balance == 10000 and run.kind == "ftmo_p1" and run.status == "active"
        assert guards.account_block(acc) is None
        assert guards.levels(acc, guards.get_state("ftmo1")).total_loss_pct == 0
        # Forsøk telles per størrelse: første 10k er x1, neste 10k x2, og en ny 50k fortsetter 50k-tellingen
        with SessionLocal() as s:
            s.query(AccountRun).filter(AccountRun.login == "1515466555").update({AccountRun.kind: "ftmo_p1"})
            s.commit()
        assert lifecycle.ordinal(run) == 1
        assert "🏦 <b>FTMO 10k</b>\n   Challenge, Phase 1 · x1" in telegram_bot.status_text()
        assert "FTMO Challenge · fase 1 2" not in "\n".join(lifecycle.all_accounts_blocks())
        with SessionLocal() as s:
            for bal, want in ((10000, 2), (49413, 2)):
                n = AccountRun(account_id="gammel", login="x", kind="ftmo_p1", status="ended", initial_balance=bal)
                s.add(n)
                s.commit()
                assert lifecycle.ordinal(n) == want
        hb2(c, "x1r", login="1530000002", balance=9550, equity=9550)   # -4,5 % av 10 000
        assert guards.account_block(acc)
    finally:
        reg.accounts["ftmo1"] = old
        set_setting("login_override:ftmo1", "")
        set_setting("kind_override:ftmo1", "")
