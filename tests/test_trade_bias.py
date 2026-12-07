"""Handels-BIAS for EA-ene: terskel, hysterese, superviktige nyheter, låsing 15:00, nullstilling, stale,
superviktige varsler (og at vanlige nyheter er stille), logg og CSV."""
import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from app.intel import feeds, service
from app.models import TradeBiasLog
from app.db import SessionLocal
from tests.test_intel import fakes  # noqa: F401  (falske kilder, marked og kalender)
from tests.test_system import SENT, setup  # noqa: F401

UTC = timezone.utc
OSLO = service.OSLO


def bias(nq: float, es: float | None = None) -> dict:
    es = nq if es is None else es
    out = {}
    for name, v in (("NAS100", nq), ("US500", es), ("COMBINED", (nq + es) / 2)):
        r = {"score": v, "label": service._label(v), "quant": v, "ai": None, "why": [], "reasons": [f"Marked {v:+.2f}"],
             "confidence": None}
        out[name] = {"intraday": r, "swing": dict(r), "long": dict(r)}
    return out


@pytest.fixture
def score(monkeypatch, fakes):  # noqa: F811
    st = {"nq": 0.0, "es": 0.0}
    monkeypatch.setattr(service, "compute_bias", lambda mkt, events, now=None, analysis=None: bias(st["nq"], st["es"]))
    return st


def test_threshold():
    assert service.trade_label(0.25) == "LONG" and service.trade_label(0.41) == "LONG"
    assert service.trade_label(0.249) == "NEUTRAL" and service.trade_label(-0.249) == "NEUTRAL"
    assert service.trade_label(-0.25) == "SHORT"


def test_hysteresis_10_minutes():
    t0 = datetime(2026, 12, 8, 10, 0, tzinfo=OSLO).astimezone(UTC)
    tr, ch = service.update_trade(None, bias(0.4), t0)
    nq = tr["symbols"]["NAS100"]
    assert nq["live"]["label"] == "NEUTRAL" and nq["pending"]["label"] == "LONG" and not ch
    tr, ch = service.update_trade(tr, bias(0.4), t0 + timedelta(minutes=9, seconds=30))
    assert tr["symbols"]["NAS100"]["live"]["label"] == "NEUTRAL" and not ch
    tr, ch = service.update_trade(tr, bias(0.4), t0 + timedelta(minutes=10))
    nq = tr["symbols"]["NAS100"]
    assert nq["live"]["label"] == "LONG" and nq["pending"] is None
    assert nq["live"]["since"] == (t0 + timedelta(minutes=10)).isoformat() and len(ch) == 2
    # kort dypp under terskelen: venter, og forsvinner når scoren kommer tilbake
    tr, ch = service.update_trade(tr, bias(0.1), t0 + timedelta(minutes=11))
    assert tr["symbols"]["NAS100"]["pending"]["label"] == "NEUTRAL" and not ch
    tr, ch = service.update_trade(tr, bias(0.3), t0 + timedelta(minutes=15))
    assert tr["symbols"]["NAS100"]["pending"] is None and tr["symbols"]["NAS100"]["live"]["label"] == "LONG"
    # ny retning må holde seg sammenhengende: SHORT -> NEUTRAL -> SHORT starter klokka på nytt
    tr, _ = service.update_trade(tr, bias(-0.5), t0 + timedelta(minutes=20))
    tr, _ = service.update_trade(tr, bias(0.0), t0 + timedelta(minutes=25))
    tr, ch = service.update_trade(tr, bias(-0.5), t0 + timedelta(minutes=31))
    assert tr["symbols"]["NAS100"]["live"]["label"] == "LONG" and tr["symbols"]["NAS100"]["pending"]["label"] == "SHORT"


def test_super_important_news_flips_at_once():
    t0 = datetime(2026, 12, 8, 10, 0, tzinfo=OSLO).astimezone(UTC)
    tr, _ = service.update_trade(None, bias(0.0), t0)
    tr, ch = service.update_trade(tr, bias(-0.6), t0 + timedelta(minutes=1), override="Trump: ny toll på chips")
    nq = tr["symbols"]["NAS100"]
    assert nq["live"]["label"] == "SHORT" and ch[0]["override"] and nq["reasons"][0].startswith("Superviktig: Trump")
    # innen vinduet kan den snu straks igjen; etterpå gjelder 10 min igjen
    tr, ch = service.update_trade(tr, bias(0.0), t0 + timedelta(minutes=20))
    assert tr["symbols"]["NAS100"]["live"]["label"] == "NEUTRAL"
    tr, ch = service.update_trade(tr, bias(0.5), t0 + timedelta(minutes=40))
    assert tr["symbols"]["NAS100"]["live"]["label"] == "NEUTRAL" and tr["symbols"]["NAS100"]["pending"]["label"] == "LONG"


def test_lock_at_15_reset_at_2215_and_log(score, setup):  # noqa: F811
    score["nq"], score["es"] = 0.5, 0.1
    t = datetime(2026, 12, 8, 14, 40, tzinfo=OSLO).astimezone(UTC)
    asyncio.run(service.cycle(first=True, now=t))
    asyncio.run(service.cycle(first=False, now=t + timedelta(minutes=10)))
    tb = service.trade_bias("NAS100", now=t + timedelta(minutes=10))
    assert tb["day"] == "2026-12-08" and tb["live"]["label"] == "LONG" and tb["locked"] is None
    assert tb["live"]["score"] == 0.5 and not tb["stale"] and tb["updated_at"] and tb["reasons"] == ["Marked +0.50"]
    assert service.trade_bias("US500", now=t + timedelta(minutes=10))["live"]["label"] == "NEUTRAL"
    t15 = datetime(2026, 12, 8, 15, 0, 20, tzinfo=OSLO).astimezone(UTC)
    asyncio.run(service.cycle(first=False, now=t15))
    tb = service.trade_bias("NAS100", now=t15)
    assert tb["locked"] == {"label": "LONG", "score": 0.5, "locked_at": t15.isoformat()}
    # live kan snu etter 15:00, låst står
    score["nq"] = -0.5
    asyncio.run(service.cycle(first=False, now=t15 + timedelta(minutes=5)))
    asyncio.run(service.cycle(first=False, now=t15 + timedelta(minutes=16)))
    tb = service.trade_bias("NQ", now=t15 + timedelta(minutes=16))
    assert tb["live"]["label"] == "SHORT" and tb["locked"]["label"] == "LONG" and tb["symbol"] == "NAS100"
    assert not service.OUTBOX  # vanlig snu gir ingen varsel
    # 22:15: ny handelsdag, NEUTRAL og ikke låst
    t22 = datetime(2026, 12, 8, 22, 16, tzinfo=OSLO).astimezone(UTC)
    tb = service.trade_bias("NAS100", now=t22)
    assert tb["day"] == "2026-12-09" and tb["live"]["label"] == "NEUTRAL" and tb["locked"] is None and tb["stale"]
    asyncio.run(service.cycle(first=False, now=t22))
    tb = service.trade_bias("NAS100", now=t22)
    assert tb["day"] == "2026-12-09" and tb["live"]["label"] == "NEUTRAL" and tb["pending"]["label"] == "SHORT"
    assert tb["locked"] is None and not tb["stale"]
    # logg: LONG (live), LONG/NEUTRAL (låst), SHORT (live)
    rows = [(r.symbol, r.kind, r.label) for r in service.trade_history(90, now=t22)]
    assert rows == [("NAS100", "live", "LONG"), ("NAS100", "locked", "LONG"), ("US500", "locked", "NEUTRAL"),
                    ("NAS100", "live", "SHORT")]
    csv = setup.get("/intel/trade_bias_history.csv?days=3650").text.splitlines()
    assert csv[0] == "time_utc,day,symbol,kind,label,score,reasons" and len(csv) == 5
    assert csv[1].split(",")[2:6] == ["NAS100", "live", "LONG", "0.500"]


def test_stale_and_never_raises(score, monkeypatch):
    t = datetime(2026, 12, 8, 10, 0, tzinfo=OSLO).astimezone(UTC)
    asyncio.run(service.cycle(first=True, now=t))
    assert not service.trade_bias("NAS100", now=t + timedelta(minutes=9))["stale"]
    assert service.trade_bias("NAS100", now=t + timedelta(minutes=11))["stale"]
    bad = service.trade_bias("XYZ", now=t)
    assert bad["stale"] and bad["live"]["label"] == "NEUTRAL"

    def boom(*a, **k):
        raise RuntimeError("db nede")
    monkeypatch.setattr(service, "get_blob", boom)
    r = service.trade_bias("NAS100", now=t)
    assert r["stale"] and r["live"]["label"] == "NEUTRAL" and r["day"] == "2026-12-08"
    assert set(r) == {"day", "symbol", "live", "locked", "pending", "risk_now", "next_event", "reasons", "updated_at", "stale",
                      "mode", "allow", "would_block"}
    assert r["allow"] == {"long": True, "short": True}  # feil gir aldri stans


def test_api_trade_bias(score, setup, monkeypatch):  # noqa: F811
    asyncio.run(service.cycle(first=True))
    j = setup.get("/intel/trade_bias.json?symbol=NAS100").json()
    assert j["symbol"] == "NAS100" and j["live"]["label"] in ("LONG", "SHORT", "NEUTRAL") and "stale" in j
    assert setup.get("/intel/trade_bias.json?symbol=XYZ").status_code == 400
    monkeypatch.setenv("INTEL_PAGE_KEY", "abc")
    assert setup.get("/intel/trade_bias.json").status_code == 401
    assert setup.get("/intel/trade_bias.json?key=abc").json()["symbol"] == "NAS100"
    assert setup.get("/intel/trade_bias_history.csv").status_code == 401


# ---------------- superviktige varsler ----------------

@pytest.fixture
def news(monkeypatch, score):
    """Styrer nyhetene (kilde + tittel) og Haiku sin vurdering (retning og forventet bevegelse i %)."""
    from app.intel import llm
    st = {"items": [], "ai": {}}
    src = {s.id: s for s in feeds.SOURCES}

    async def fetch_all(sources=None):
        now = format_datetime(datetime.now(UTC) - timedelta(minutes=2))
        return [feeds.RawItem(src[sid], title, "", f"https://x/{n}", feeds._date(now))
                for n, (sid, title) in enumerate(st["items"])], {}

    async def classify(batch, topics=None):
        out = {}
        for b in batch:
            nq, move = st["ai"].get(b["title"], (0.0, 0.0))
            out[b["id"]] = {"nq": nq, "es": nq * 0.8, "category": "tariff", "label": "Toll/handelskrig",
                            "breaking": abs(nq) >= 0.6, "note": "Haiku sier", "topic": b["title"][:30].lower().replace(" ", "-"),
                            "move": move}
        return out

    async def analyze(context):
        return None

    async def interpret(text):
        return None
    monkeypatch.setattr(llm, "interpret_release", interpret)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(feeds, "fetch_all", fetch_all)
    monkeypatch.setattr(llm, "classify", classify)
    monkeypatch.setattr(llm, "analyze", analyze)
    return st


def test_vip_alert_flips_bias_and_ordinary_news_is_silent(news, score):
    asyncio.run(service.cycle(first=True))
    # vanlige nyheter, selv store, og VIP-er under 0,5 %: stille
    news["items"] = [("cnbc", "Stocks tumble as chipmakers slide on export fears"),
                     ("fed_news", "Powell repeats Fed will stay patient on rates")]
    news["ai"] = {news["items"][0][1]: (-0.9, 1.2), news["items"][1][1]: (-0.3, 0.2)}
    asyncio.run(service.cycle(first=False))
    assert not service.OUTBOX
    # Musk-post Haiku tror flytter NQ ca. 0,9 %: varsel med lyd, og BIAS snur straks (uten 10 min)
    score["nq"], score["es"] = -0.6, -0.4
    news["items"].append(("musk_news", "Elon Musk says Tesla will halt all US AI chip purchases"))
    news["ai"][news["items"][-1][1]] = (-0.8, 0.9)
    asyncio.run(service.cycle(first=False))
    assert len(service.PUSHES) == 1
    p = service.PUSHES[0]
    assert "Elon Musk (X) i media" in p and "Tesla will halt" in p and "lenke" in p
    assert "NQ ↓ ned" in p and "ES ↓ ned" in p and "0.9 %" in p
    assert "NAS100 ⚪ NEUTRAL → 🔴 SHORT" in p and "US500 ⚪ NEUTRAL → 🔴 SHORT" in p
    tb = service.trade_bias("NAS100")
    assert tb["live"]["label"] == "SHORT" and tb["reasons"][0].startswith("Superviktig: Elon Musk")
    # samme sak igjen: ikke nytt varsel
    asyncio.run(service.cycle(first=False))
    assert len(service.PUSHES) == 1 and not SENT


def test_max_alerts_per_day(news, score, monkeypatch):
    monkeypatch.setattr(service, "MAX_ALERTS_PER_DAY", 2)
    asyncio.run(service.cycle(first=True))
    for n, who in enumerate(("Trump orders 100% tariff on Mexico", "Lutnick says chip export ban is coming",
                             "Jensen Huang says Nvidia stops China shipments")):
        news["items"].append(("vip_news", who))
        news["ai"][who] = (-0.7, 0.8)
        asyncio.run(service.cycle(first=False))
    assert len(service.PUSHES) == 2


def test_calendar_only_clear_miss_alerts(news, score, monkeypatch):
    from app.intel import calendar
    now = datetime.now(UTC)
    st = {"actual": None, "title": "CPI m/m"}

    async def fetch_ff():
        return [{"title": st["title"], "time": (now - timedelta(minutes=1)).isoformat(), "impact": "High",
                 "forecast": "0.3%", "previous": "0.3%", "actual": st["actual"]}]
    monkeypatch.setattr(calendar, "fetch_ff", fetch_ff)
    monkeypatch.setattr(service, "_needs_calendar", lambda state, now: True)
    asyncio.run(service.cycle(first=True))
    st["actual"] = "0.3%"  # som forventet: stille
    asyncio.run(service.cycle(first=False))
    assert not service.PUSHES
    assert not service.clear_miss({"title": "Retail Sales m/m", "actual": "1.5%", "forecast": "0.2%"})
    assert not service.clear_miss({"title": "Non-Farm Employment Change", "actual": "120K", "forecast": "150K"})
    assert service.clear_miss({"title": "Federal Funds Rate", "actual": "3.50%", "forecast": "3.75%"})
    st["title"], st["actual"] = "Core CPI m/m", "0.5%"  # klart over forventet
    score["nq"], score["es"] = -0.5, -0.4
    asyncio.run(service.cycle(first=False))
    assert len(service.PUSHES) == 1
    p = service.PUSHES[0]
    assert "Core CPI m/m" in p and "faktisk <b>0.5%</b>" in p and "over forventet" in p and "NQ ↓ ned" in p
    assert "NAS100 ⚪ NEUTRAL → 🔴 SHORT" in p
    assert service.trade_bias("US500")["live"]["label"] == "SHORT"
    assert service.trade_bias("US500")["reasons"][0].startswith("Superviktig: Core CPI")
    with SessionLocal() as s:
        assert s.query(TradeBiasLog).filter(TradeBiasLog.kind == "live").count() == 2
