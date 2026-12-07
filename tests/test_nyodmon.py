from datetime import date, datetime, timezone

from app import nyodmon as N


def _flat(price=100.0, start=0, end=960, width=0.2):
    return {m: (price, price + width, price - width, price) for m in range(start, end)}


def _day(breakout=True, up=True):
    nq = _flat(20000.0, width=2.0)   # boks 09:00-09:29: 19998-20002
    es = _flat(6000.0, width=1.0)
    if breakout:
        d = 1 if up else -1
        # 09:30: sweep og close utenfor, så en jevn trend i bruddretningen (NAS sterkere enn US500)
        for i, m in enumerate(range(570, 960)):
            p = 20000.0 + d * (20 + i * 2.0)
            nq[m] = (p - d * 1, p + 1, p - 1, p)
    return nq, es


def test_breakout_up_wins_and_is_ny3():
    nq, es = _day()
    nq[479] = (19900.0, 19901.0, 19899.0, 19900.0)  # 08:00-pris under 09:29 -> pre-bias opp
    r = N.analyze_day(nq, es, {}, week_open=19950.0)
    assert r["box_pts"] == 4.0
    assert r["sweep"] == 1 and r["brk"] == 1 and r["v4"] and r["ny3"]
    assert r["R"] > 5
    assert r["bias"] == "uke+pre"


def test_bias_against_and_skip_day():
    nq, es = _day()
    nq[479] = (20100.0, 20101.0, 20099.0, 20100.0)
    r = N.analyze_day(nq, es, {}, week_open=20100.0)
    assert r["v4"] and not r["ny3"] and r["why"] == "uke og 08:00-09:29 mot"
    nq[479] = (19900.0, 19901.0, 19899.0, 19900.0)
    r = N.analyze_day(nq, es, {}, week_open=19950.0, skip_day=True)
    assert not r["ny3"] and r["why"] == "CPI/FOMC-dag"


def test_us500_first_blocks():
    nq, es = _day()
    es[570] = (6000.0, 6010.0, 5999.0, 6005.0)  # US500 bryter i 09:30, NAS sweeper også i 09:30 -> ikke først
    nq[570] = (20000.0, 20001.0, 19999.0, 20000.0)   # NAS venter til 09:31
    r = N.analyze_day(nq, es, {}, week_open=19950.0)
    assert r["brk"] == 1 and not r["v4"] and r["why"] == "US500 brøt først"


def test_no_breakout_and_missing_data():
    nq, es = _day(breakout=False)
    r = N.analyze_day(nq, es, {}, week_open=None)
    assert r["sweep"] == 0 and r["brk"] == 0 and r["R"] is None
    assert N.analyze_day({}, es, {}, None) is None


def test_parse_chart_skips_none():
    data = {"chart": {"result": [{"timestamp": [1796650200, 1796650260],
                                  "indicators": {"quote": [{"open": [1, None], "high": [2, 3], "low": [0, 1], "close": [1, 2]}]}}]}}
    bars = N.parse_chart(data)
    assert len(bars) == 1 and bars[0][1:] == (1.0, 2.0, 0.0, 1.0)


def test_baseline_matches_backtest():
    b = N.baseline()
    ny3 = [r for r in b if r["ny3"]]
    assert len(b) > 1200 and 400 < len(ny3) < 470
    assert 0.6 < sum(r["R"] for r in ny3) / len(ny3) < 1.0


def test_report_and_weekly():
    from app.db import init_db
    init_db()
    nq, es = _day()
    nq[479] = (19900.0, 19901.0, 19899.0, 19900.0)
    row = N.analyze_day(nq, es, {}, week_open=19950.0)
    N.save({"2026-12-04": dict(row), "2026-12-08": dict(row)})
    txt = N.report_text(datetime(2026, 12, 9, 22, tzinfo=timezone.utc))
    assert "NY-OD-monitor" in txt and "Etter" in txt and "for få" in txt
    fri = datetime(2026, 12, 11, 21, 40, tzinfo=timezone.utc)  # 22:40 norsk tid
    assert N.weekly_due(fri, None) and not N.weekly_due(fri, N.week_key(fri))
    assert not N.weekly_due(datetime(2026, 12, 10, 21, 40, tzinfo=timezone.utc), None)


def test_actual_trades_includes_add():
    from app.db import SessionLocal, init_db
    from app.models import Signal
    init_db()
    t = datetime(2026, 12, 8, 14, 35, tzinfo=timezone.utc)
    with SessionLocal() as s:
        s.add(Signal(received_at=t, raw={}, strategy_id="nyod", exec_risk=500.0, close_profit=1500.0, closed_at=t, event="entry"))
        s.add(Signal(received_at=t, raw={"kind": "add"}, strategy_id="nyod", exec_risk=250.0, close_profit=500.0,
                     closed_at=t, event="entry"))
        s.commit()
    assert ("2026-12-08", "nyod", 4.0) in N.actual_trades(date(2026, 12, 7))
