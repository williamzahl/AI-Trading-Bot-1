"""Fundamental Intelligence: parsing, scoring, kalender, bias, 15:00-låsing, varsler og API."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.intel import calendar, feeds, market, score, service
from app.models import IntelBlob, IntelItem
from app.db import SessionLocal
from tests.test_system import SENT, setup  # noqa: F401  (gjenbruker fixture og falsk Telegram)

UTC = timezone.utc

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>US expands chip export controls on Nvidia sales to China - Reuters</title>
<link>https://x/1</link><pubDate>{d}</pubDate><description>New BIS rule</description></item>
<item><title>Trump pauses tariffs on chips for 90 days</title><link>https://x/2</link><pubDate>{d}</pubDate></item>
<item><title>Weather is nice</title><link>https://x/3</link><pubDate>{d}</pubDate></item>
</channel></rss>"""


def rss(now):
    from email.utils import format_datetime
    return RSS.replace(b"{d}", format_datetime(now).encode())


def test_parse_and_score():
    src = feeds.SOURCES[0]
    items = feeds.parse_rss(src, rss(datetime.now(UTC)))
    assert len(items) == 3
    s1 = score.score_text(items[0].title + " " + items[0].summary)
    assert s1.category == "export" and s1.nq < -0.5 and s1.nq < s1.es and s1.key
    s2 = score.score_text(items[1].title)
    assert s2.category == "tariff" and s2.nq > 0  # pause = lettelse
    assert score.score_text(items[2].title).nq == 0
    assert feeds.item_key("Fed cuts rates - CNBC") == feeds.item_key("Fed cuts rates - Reuters")


def test_calendar_surprise_and_bls():
    rel = datetime(2026, 12, 10, 13, 30, tzinfo=UTC)
    data = [{"year": "2026", "period": "M11", "value": "320.32"}, {"year": "2026", "period": "M10", "value": "319.0"}]
    assert calendar._bls_value(data, "mom", rel) == 0.4
    assert calendar._bls_value(data[1:] + [{"year": "2026", "period": "M09", "value": "318"}], "mom", rel) is None
    e = {"title": "CPI m/m", "actual": "0.4%", "forecast": "0.3%"}
    assert calendar.surprise(e) == -0.5
    e = {"title": "Non-Farm Employment Change", "actual": "100K", "forecast": "150K"}
    assert calendar.surprise(e) == 0.25


def test_session_and_brief_time():
    osl = service.OSLO
    wed15 = datetime(2026, 12, 2, 15, 0, tzinfo=osl)
    assert service.trading_day(wed15) == "2026-12-02"
    assert service.session_start(wed15).strftime("%a %H:%M") == "Tue 22:15"
    mon = datetime(2026, 11, 30, 9, 0, tzinfo=osl)
    assert service.session_start(mon).strftime("%a") == "Fri"
    assert service.trading_day(datetime(2026, 12, 4, 23, 0, tzinfo=osl)) == "2026-12-07"  # fre kveld -> mandag
    assert service.brief_due(wed15) and not service.brief_due(wed15 - timedelta(minutes=1))
    assert not service.brief_due(datetime(2026, 12, 5, 15, 0, tzinfo=osl))  # lørdag


def fake_market():
    def mk(last, prev, n=250, drift=1.0):
        return {"last": last, "prev_close": prev, "chg": last - prev, "chg_pct": (last / prev - 1) * 100,
                "ret5": 1.0 * drift, "ret20": 3.0 * drift, "ema20": last * (1 - 0.01 * drift),
                "ema50": last * (1 - 0.02 * drift), "ema200": last * (1 - 0.05 * drift)}
    return {"NQ": mk(21200, 21000), "ES": mk(6050, 6000), "VIX": mk(15, 16), "TNX": mk(4.20, 4.25), "DXY": mk(100, 100)}


@pytest.fixture
def fakes(monkeypatch):
    now = datetime.now(UTC)
    with SessionLocal() as s:
        s.query(IntelItem).delete()
        s.query(IntelBlob).delete()
        s.commit()
    service._alert_times.clear()
    service.OUTBOX.clear()
    state = {"rss": rss(now - timedelta(minutes=5))}

    async def fetch_all(sources=None):
        src = feeds.SOURCES[0]
        return feeds.parse_rss(src, state["rss"]), {src.id: "ok"}

    async def fetch_market():
        return fake_market(), {"NQ": "ok"}

    async def fetch_ff():
        t = (now - timedelta(minutes=10)).isoformat()
        return [{"title": "CPI m/m", "time": t, "impact": "High", "forecast": "0.3%", "previous": "0.3%", "actual": "0.2%"}]

    async def fill_actuals(events, now=None):
        return None

    monkeypatch.setattr(feeds, "fetch_all", fetch_all)
    monkeypatch.setattr(market, "fetch_market", fetch_market)
    monkeypatch.setattr(calendar, "fetch_ff", fetch_ff)
    monkeypatch.setattr(calendar, "fill_actuals", fill_actuals)
    return state


def test_cycle_bias_alerts(fakes):
    st = asyncio.run(service.cycle(first=True))
    assert not service.OUTBOX  # oppstart: ingen varsler på gammel backlog
    b = st["bias"]["NAS100"]["intraday"]
    assert set(st["bias"]) == {"NAS100", "US500"} and b["label"] in ("LONG", "SHORT", "NEUTRAL")
    assert any("NQ-futures" in w for w in b["why"]) and any("CPI" in w for w in b["why"])
    # ny breaking-nyhet i neste syklus gir varsel
    fakes["rss"] = fakes["rss"].replace(b"Trump pauses", b"China retaliates with rare earth ban after Trump pauses")
    fakes["rss"] = fakes["rss"].replace(b"US expands chip", b"Commerce adds AI chip makers to entity list; US expands chip")
    asyncio.run(service.cycle(first=False))
    assert any("BREAKING" in m for m in service.OUTBOX)
    assert not SENT  # aldri til trading-boten


def test_brief_locks_once(fakes, monkeypatch):
    osl = service.OSLO
    t = datetime(2026, 12, 2, 15, 1, tzinfo=osl).astimezone(UTC)
    monkeypatch.setattr(service, "items_since", lambda since, limit=500: [])
    asyncio.run(service.cycle(first=True, now=t))
    asyncio.run(service.cycle(first=False, now=t + timedelta(minutes=2)))
    briefs = [m for m in service.OUTBOX if m.startswith("🧭")]
    assert not SENT
    assert len(briefs) == 1 and "låst 15:00" in briefs[0]
    assert service.get_blob("brief:2026-12-02")["bias"]["US500"]


def test_api(fakes, setup):  # noqa: F811
    asyncio.run(service.cycle(first=True))
    c = setup
    j = c.get("/intel/bias.json").json()
    assert j["live"]["NAS100"]["swing"]["label"] in ("LONG", "SHORT", "NEUTRAL")
    txt = c.get("/intel/bias.txt?symbol=US500&horizon=long").text
    label, sc, mode, day, risk = txt.split(";")
    assert label in ("LONG", "SHORT", "NEUTRAL") and mode in ("LIVE", "LOCKED") and risk in ("0", "1")
    assert c.get("/intel/bias.txt?symbol=XYZ").status_code == 400
    page = c.get("/intel")
    assert page.status_code == 200 and "Fundamental Intelligence" in page.text and "CPI m/m" in page.text
    assert c.get("/intel/news.json").json()


def test_page_key(setup, monkeypatch):  # noqa: F811
    monkeypatch.setenv("INTEL_PAGE_KEY", "abc")
    assert setup.get("/intel").status_code == 401
    assert setup.get("/intel?key=abc").status_code == 200


def test_ai_rescore(fakes, monkeypatch):
    from app.intel import llm
    asyncio.run(service.cycle(first=True))
    calls = []

    async def classify(batch):
        calls.append(batch)
        return {b["id"]: {"nq": -0.9, "es": -0.4, "category": "export", "label": "Eksportkontroll/chips",
                          "breaking": True, "note": "Nye chip-restriksjoner mot Kina"} for b in batch}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "classify", classify)
    fakes["rss"] = fakes["rss"].replace(b"Weather is nice", b"Commerce bars Nvidia H20 sales to China")
    st = asyncio.run(service.cycle(first=False))
    assert calls and len(calls[0]) == 1  # bare den nye nyheten sendes til AI
    assert "ok (1 vurdert" in st["sources"]["AI (Claude)"]
    assert any("Nye chip-restriksjoner" in m for m in service.OUTBOX)
    items = service.items_since(datetime.now(UTC) - timedelta(hours=1))
    it = next(i for i in items if "H20" in i.title)
    assert it.ai_note and it.score_nq <= -0.9 and it.breaking


def test_ai_off_without_key(fakes, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    st = asyncio.run(service.cycle(first=True))
    assert st["sources"]["AI (Claude)"].startswith("av")


def test_newsbot(fakes, setup, monkeypatch):  # noqa: F811
    from app.intel import newsbot
    sent = []

    async def call(method, **p):
        if method == "sendMessage":
            sent.append((p["chat_id"], p["text"]))
        return {"ok": True}

    monkeypatch.setenv("NEWS_TELEGRAM_BOT_TOKEN", "news")
    monkeypatch.setattr(newsbot, "call", call)
    hdr = {"X-Telegram-Bot-Api-Secret-Token": newsbot.webhook_secret()}
    asyncio.run(service.cycle(first=True))

    def msg(text, chat=7):
        return setup.post(newsbot.WEBHOOK_PATH, json={"message": {"chat": {"id": chat}, "text": text}}, headers=hdr)

    assert setup.post(newsbot.WEBHOOK_PATH, json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "feil"}).status_code == 401
    msg("/start")
    assert "eier av nyhetsboten" in sent[-1][1] and sent[-1][0] == "7"
    msg("/bias")
    t = sent[-1][1]
    assert "1 dag" in t and "1 uke" in t and "NAS100" in t and "US500" in t and "Viktigste nyheter" in t
    assert "Kommer i dag" in t
    n = len(sent)
    msg("/bias", chat=99)  # fremmed chat får ingenting
    assert len(sent) == n
    # breaking går til nyhetsboten, ikke trading-boten
    fakes["rss"] = fakes["rss"].replace(b"Weather is nice", b"Commerce adds Nvidia to entity list, export ban on AI chips")
    asyncio.run(service.cycle(first=False))
    assert any("BREAKING" in x[1] for x in sent) and not SENT
