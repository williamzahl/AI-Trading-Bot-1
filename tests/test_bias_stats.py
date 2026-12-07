"""Sikker BIAS-regel, låsing 09:00 New York-tid, skyggemodus (minutt-logg) og /biasstats."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.db import SessionLocal
from app.intel import biasstats, newsbot, service
from app.models import BiasSnapshot, Signal
from tests.test_intel import fakes  # noqa: F401
from tests.test_system import setup  # noqa: F401
from tests.test_trade_bias import bias, score  # noqa: F401

UTC = timezone.utc
OSLO = service.OSLO


@pytest.fixture
def clean():
    with SessionLocal() as s:
        s.query(BiasSnapshot).delete()
        s.query(Signal).delete()
        s.commit()
    biasstats._last_minute = None
    yield


def test_safe_rule_only_opposite_bias_blocks(monkeypatch):
    f = lambda label, stale=False: service.allow_for(label, stale, "filter")
    assert f("LONG") == ({"long": True, "short": False}, "SHORT")
    assert f("SHORT") == ({"long": False, "short": True}, "LONG")
    assert f("NEUTRAL") == ({"long": True, "short": True}, None)  # NEUTRAL stopper ingenting
    assert f("LONG", stale=True) == ({"long": True, "short": True}, None)  # gamle data: som uten filter
    # skygge (standard): ingenting blokkeres, men would_block viser hva filteret ville gjort
    monkeypatch.delenv("INTEL_BIAS_MODE", raising=False)
    assert service.bias_mode() == "shadow"
    assert service.allow_for("LONG", False) == ({"long": True, "short": True}, "SHORT")
    monkeypatch.setenv("INTEL_BIAS_MODE", "filter")
    assert service.bias_mode() == "filter"


def test_lock_follows_new_york_time():
    # desember: 6 timer forskjell, 09:00 NY = 15:00 Oslo
    dec = datetime(2026, 12, 8, 15, 0, tzinfo=OSLO)
    assert service.brief_due(dec) and not service.brief_due(dec - timedelta(minutes=1))
    assert service.lock_time(dec) == "15:00 (09:00 NY)"
    # 15.03.2027: USA har sommertid, Europa ikke ennå -> 09:00 NY = 14:00 Oslo (før NY-OD-inngangen 14:30)
    mar = datetime(2027, 3, 15, 14, 0, tzinfo=OSLO)
    assert service.brief_due(mar) and not service.brief_due(mar - timedelta(minutes=1))
    assert service.lock_time(mar) == "14:00 (09:00 NY)"
    assert not service.brief_due(datetime(2026, 12, 8, 22, 16, tzinfo=OSLO))  # etter nullstilling
    assert not service.brief_due(datetime(2026, 12, 12, 15, 0, tzinfo=OSLO))  # lørdag


def test_cycle_logs_bias_and_trade_bias_has_allow(score, clean, monkeypatch):  # noqa: F811
    monkeypatch.delenv("INTEL_BIAS_MODE", raising=False)
    score["nq"], score["es"] = 0.5, 0.1
    t = datetime(2026, 12, 8, 10, 0, tzinfo=OSLO).astimezone(UTC)
    asyncio.run(service.cycle(first=True, now=t))
    asyncio.run(service.cycle(first=False, now=t + timedelta(seconds=30)))  # samme 2-minutters vindu: ingen ny rad
    asyncio.run(service.cycle(first=False, now=t + timedelta(minutes=11)))
    with SessionLocal() as s:
        rows = s.query(BiasSnapshot).order_by(BiasSnapshot.id).all()
    assert len(rows) == 4 and {r.symbol for r in rows} == {"NAS100", "US500"}
    nq = [r for r in rows if r.symbol == "NAS100"]
    assert nq[0].label == "NEUTRAL" and nq[1].label == "LONG" and nq[1].score == 0.5 and nq[1].quant == 0.5
    tb = service.trade_bias("NAS100", now=t + timedelta(minutes=11))
    assert tb["mode"] == "shadow" and tb["allow"] == {"long": True, "short": True} and tb["would_block"] == "SHORT"
    monkeypatch.setenv("INTEL_BIAS_MODE", "filter")
    tb = service.trade_bias("NAS100", now=t + timedelta(minutes=11))
    assert tb["allow"] == {"long": True, "short": False}
    assert service.trade_bias("US500", now=t + timedelta(minutes=11))["allow"] == {"long": True, "short": True}


def _snap(at, label, sc, market=None, news=None, ai=None, sym="NAS100"):
    return BiasSnapshot(at=at, day="2026-12-08", symbol=sym, label=label, score=sc, quant=sc,
                        market=sc if market is None else market, news=news, calendar=None, ai=ai, override=False)


def _trade(at, side, r, name="SMT-EMA-4", sym="NAS100", add=False):
    return Signal(instrument=sym, indicator=name, signal=side, raw={"kind": "add"} if add else {}, strategy_id="x",
                  account_id="ftmo1", exec_at=at, closed_at=at + timedelta(hours=1), close_profit=r * 250.0,
                  exec_risk=250.0, status="APPROVED")


def test_biasstats_report(setup, clean):  # noqa: F811
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
    with SessionLocal() as s:
        s.add_all([_snap(t0, "LONG", 0.4, news=-0.3), _snap(t0 + timedelta(hours=1), "NEUTRAL", 0.1),
                   _snap(t0 + timedelta(hours=2), "SHORT", -0.3, market=0.2)])
        s.add_all([
            _trade(t0 + timedelta(minutes=2), "BUY", 2.0),            # med LONG
            _trade(t0 + timedelta(minutes=3), "SELL", -1.0),          # mot LONG
            _trade(t0 + timedelta(minutes=4), "SELL", 1.0, add=True),  # påfyll: telles ikke
            _trade(t0 + timedelta(hours=1, minutes=1), "BUY", -1.0),  # nøytral
            _trade(t0 + timedelta(hours=2, minutes=1), "BUY", -1.0, name="NY-OD-3"),  # mot SHORT
            _trade(t0 + timedelta(hours=3), "BUY", 3.0),              # ingen logg innen 5 min
        ])
        s.commit()
    now = t0 + timedelta(days=1)
    ts = biasstats.trades(now=now)
    assert [biasstats.bucket(t) for t in ts] == ["with", "against", "neutral", "against", "none"]
    assert [t["family"] for t in ts] == ["SMT-EMA"] * 3 + ["NY-OD", "SMT-EMA"]
    known = [t for t in ts if t.get("label")]
    assert biasstats.saved(known, 0.25) == (2, 2.0)
    assert biasstats.saved(known, 0.35) == (1, 1.0)  # bare score 0,4 er over 0,35
    assert biasstats.saved(known, 0.25, "market") == (1, 1.0)  # markedsdelen alene: NY-OD-traden var ikke mot
    assert biasstats.saved(known, 0.25, "news") == (1, -2.0)  # nyhetene alene hadde stoppet vinneren
    txt = biasstats.report_text(now)
    assert "<b>SMT-EMA</b> · 4 trades (1 uten BIAS-data)" in txt and "<b>NY-OD</b> · 1 trades" in txt
    assert "✅ Med: 1 · 100 % · snitt +2.00 R" in txt and "❌ Mot: 1 · 0 % · snitt −1.00 R" in txt
    assert "Filteret hadde spart +1.00 R" in txt and "0.25: blokkerer 2 · sparer +2.00 R" in txt
    assert "Bare marked: blokkerer 1 · sparer +1.00 R" in txt and "skygge" in txt and "For lite data" in txt
    assert "Ingen lukkede trades" in biasstats.report_text(t0 - timedelta(days=1), days=1)


def test_weekly_report_friday_evening(setup, clean, monkeypatch):  # noqa: F811
    fri = datetime(2026, 12, 11, 22, 30, tzinfo=OSLO)
    assert not biasstats.weekly_due({}, fri - timedelta(minutes=1))
    assert biasstats.weekly_due({}, fri)
    assert biasstats.weekly_due({}, fri + timedelta(days=1))  # misset fredag: lørdag
    assert not biasstats.weekly_due({"biasstats_week": biasstats.week_key(fri)}, fri + timedelta(days=1))
    assert not biasstats.weekly_due({"biasstats_week": biasstats.week_key(fri)}, fri + timedelta(days=2))
    assert biasstats.weekly_due({"biasstats_week": biasstats.week_key(fri)}, fri + timedelta(days=7))


def test_biasstats_command(setup, clean, monkeypatch):  # noqa: F811
    sent = []

    async def send(text, chat_id=None, silent=False):
        sent.append(text)
    monkeypatch.setattr(newsbot, "send", send)
    monkeypatch.setattr(newsbot, "owner_chat_id", lambda: "7")
    asyncio.run(newsbot.handle_update({"message": {"chat": {"id": 7}, "text": "/biasstats 30"}}))
    assert sent and "BIAS-STATISTIKK" in sent[0] and "siste 30 dager" in sent[0]
