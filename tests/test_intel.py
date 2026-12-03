"""Fundamental Intelligence: parsing, scoring, kalender, bias, 15:00-låsing, varsler og API."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.intel import calendar, feeds, market, score, service, stories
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
    service.PUSHES.clear()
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

    async def fetch_fear_greed():
        return {"score": 28.0, "rating": "fear", "rating_no": "frykt", "prev_close": 31.0, "week_ago": 45.0}, "ok"

    async def analyze(context):
        state["contexts"] = state.get("contexts", []) + [context]
        return state.get("analysis")

    monkeypatch.setattr(feeds, "fetch_all", fetch_all)
    monkeypatch.setattr(market, "fetch_market", fetch_market)
    monkeypatch.setattr(calendar, "fetch_ff", fetch_ff)
    monkeypatch.setattr(calendar, "fill_actuals", fill_actuals)
    monkeypatch.setattr(market, "fetch_fear_greed", fetch_fear_greed)
    from app.intel import llm
    monkeypatch.setattr(llm, "analyze", analyze)
    return state


def test_cycle_bias_alerts(fakes, monkeypatch):
    monkeypatch.setattr(service, "NEWS_ALERTS", True)
    st = asyncio.run(service.cycle(first=True))
    assert not service.OUTBOX  # oppstart: ingen varsler på gammel backlog
    b = st["bias"]["NAS100"]["intraday"]
    assert set(st["bias"]) == {"NAS100", "US500", "COMBINED"} and b["label"] in ("LONG", "SHORT", "NEUTRAL")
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
    assert len(briefs) == 1 and "Låst 15:00" in briefs[0]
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

    async def classify(batch, topics=None):
        calls.append(batch)
        return {b["id"]: {"nq": -0.9, "es": -0.4, "category": "export", "label": "Eksportkontroll/chips",
                          "breaking": True, "note": "Nye chip-restriksjoner mot Kina"} for b in batch}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "classify", classify)
    monkeypatch.setattr(service, "NEWS_ALERTS", True)
    fakes["rss"] = fakes["rss"].replace(b"Weather is nice", b"Commerce bars Nvidia H20 sales to China")
    st = asyncio.run(service.cycle(first=False))
    titles = [b["title"] for b in calls[0]]
    assert "Commerce bars Nvidia H20 sales to China" in titles  # ny nyhet + gamle uten AI-vurdering (etter omstart)
    asyncio.run(service.cycle(first=False))
    assert len(calls) == 1 or not calls[-1]  # alle er vurdert: ingenting sendes på nytt
    assert st["sources"]["AI (Claude)"].startswith("ok (")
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
    monkeypatch.setattr(service, "NEWS_ALERTS", True)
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


# ---------------- v2: normalisering, Haiku-analyse, varsler, kilder ----------------

class _It:
    def __init__(self, title, nq, es=None, hours=1.0, tags="Eksportkontroll/chips", source="cnbc"):
        self.title, self.score_nq, self.score_es, self.tags, self.source = title, nq, nq if es is None else es, tags, source
        self.published_at = datetime.now(UTC) - timedelta(hours=hours)


def test_stories_cluster():
    a = "US expands chip export controls on Nvidia sales to China - Reuters"
    b = "U.S. expands export controls on Nvidia chip sales to China - Bloomberg"
    c = "Fed's Powell signals patience on rate cuts"
    groups = stories.cluster([_It(a, -0.7), _It(b, -0.6), _It(c, 0.2)])
    assert sorted(len(g) for g in groups) == [1, 2]


def test_news_score_does_not_saturate():
    now = datetime.now(UTC)
    same = [_It(f"China opposes US chip export controls - Outlet {n}", -0.6) for n in range(80)]
    other = [_It(f"Unrelated story number {w} about markets {w}x", -0.3, tags="Marked") for w in
             ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel")]
    pos = [_It("Microsoft beats estimates and raises guidance on cloud demand", 0.5, tags="Megacap sterke tall")]
    score, n_stories, n_items, why = service.news_component(same + other + pos, "score_nq", now, 6, 3.0)
    assert n_items == 89 and n_stories <= 12
    assert -0.75 < score < -0.1  # tidligere: tanh(sum) = -1.00
    one, *_ = service.news_component([_It("Single big headline about tariffs today", -0.8)], "score_nq", now, 6, 3.0)
    assert -0.5 < one < 0  # én nyhet alene gir lav sikkerhet


ANALYSIS = {"intraday": {"nq": -0.6, "es": -0.4, "combined": -0.5, "confidence": 0.7},
            "week": {"nq": 0.2, "es": 0.3, "combined": 0.25, "confidence": 0.5},
            "headline": "Chip-restriksjoner presser tech før åpning", "drivers": ["Ny eksportkontroll", "VIX opp"],
            "trump": "Ingen nye beslutninger, bare retorikk.", "flip": "Kald CPI kan snu dagen",
            "week_view": "Uka avhenger av NFP fredag.", "model": "claude-haiku-5-5",
            "events": [{"title": "CPI m/m", "when": "tor 14:30", "view": "Over 0.3 % = bearish NQ"}],
            "notes": ["Ikke jag brudd før 15:30"]}


def test_ai_analysis_blends_and_shows(fakes, setup, monkeypatch):  # noqa: F811
    from app.intel import newsbot
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    async def classify(batch, topics=None):
        return {}
    from app.intel import llm
    monkeypatch.setattr(llm, "classify", classify)
    fakes["analysis"] = dict(ANALYSIS)
    asyncio.run(service.cycle(first=True))
    st = asyncio.run(service.cycle(first=False))
    ctx = fakes["contexts"][-1]
    assert "Fear & Greed" in ctx and "CPI m/m" in ctx and "Trump" in ctx and "forventet 0.3%" in ctx
    nq = st["bias"]["NAS100"]["intraday"]
    assert nq["ai"] == -0.6 and abs(nq["score"] - (0.7 * nq["quant"] + 0.3 * -0.6)) < 0.002
    comb = st["bias"]["COMBINED"]
    assert comb["intraday"]["ai"] == -0.5 and comb["swing"]["ai"] == 0.25 and comb["intraday"]["confidence"] == 0.42  # modell og Haiku uenige: 0.7 x 0.6
    # ikke ny analyse før det har gått 15 min
    n = len(fakes["contexts"])
    asyncio.run(service.cycle(first=False))
    assert len(fakes["contexts"]) == n
    t = service.summary_text()
    for want in ("SAMLET NQ + ES", "Chip-restriksjoner", "Kan snu", "Fear &amp; Greed 28",
                 "1 dag", "1 uke", "Viktigste nyheter", "Kommer i dag"):
        assert want in t, want
    txt = setup.get("/intel/bias.txt?symbol=COMBINED&horizon=swing").text
    assert txt.split(";")[0] in ("LONG", "SHORT", "NEUTRAL")
    page = setup.get("/intel").text
    assert "Haiku" in page and "Fear" in page and "Samlet" in page


def test_ai_failure_backs_off(fakes, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    from app.intel import llm

    async def classify(batch, topics=None):
        return {}
    monkeypatch.setattr(llm, "classify", classify)
    fakes["analysis"] = None
    asyncio.run(service.cycle(first=True))
    asyncio.run(service.cycle(first=False))
    asyncio.run(service.cycle(first=False))
    assert len(fakes["contexts"]) == 1  # feilet: venter før neste forsøk
    st = service.get_blob("state")
    assert "feilet" in st["sources"]["AI-analyse"] and "ai" in st["bias"]["NAS100"]["intraday"]


def test_pre_event_alert_once(fakes, monkeypatch):
    now = datetime.now(UTC)

    async def fetch_ff():
        t = (now + timedelta(minutes=8)).isoformat()
        return [{"title": "Non-Farm Employment Change", "time": t, "impact": "High", "forecast": "150K", "previous": "120K",
                 "actual": None},
                {"title": "ISM Services PMI", "time": t, "impact": "High", "forecast": "54.6", "previous": "52", "actual": None}]
    monkeypatch.setattr(calendar, "fetch_ff", fetch_ff)
    asyncio.run(service.cycle(first=True))
    asyncio.run(service.cycle(first=False))
    asyncio.run(service.cycle(first=False))
    pre = [m for m in service.OUTBOX if m.startswith("⏰")]
    assert len(pre) == 1 and "Non-Farm" in pre[0] and "forv. 150K" in pre[0] and "ISM" not in pre[0]


def test_alert_same_story_once(fakes, monkeypatch):
    monkeypatch.setattr(service, "NEWS_ALERTS", True)
    asyncio.run(service.cycle(first=True))
    fakes["rss"] = fakes["rss"].replace(b"Weather is nice", b"Commerce adds Nvidia to entity list, export ban on AI chips")
    asyncio.run(service.cycle(first=False))
    n = len([m for m in service.OUTBOX if "BREAKING" in m])
    assert n == 1
    # samme sak fra et annet medie: ingen nytt varsel
    fakes["rss"] = fakes["rss"].replace(b"Commerce adds Nvidia to entity list, export ban on AI chips",
                                        b"Commerce adds Nvidia to the entity list with export ban on AI chips - Bloomberg")
    asyncio.run(service.cycle(first=False))
    assert len([m for m in service.OUTBOX if "BREAKING" in m]) == 1


def test_feed_schedule_and_429_backoff(monkeypatch):
    import httpx
    feeds._next.clear()
    feeds._penalty.clear()
    now = datetime.now(UTC)
    due = {s.id for s in feeds.due(now)}
    assert "trump" in due and "trump_news" in due and "megacaps" not in due  # Google spres utover
    g = next(s for s in feeds.SOURCES if s.id == "trump_news")
    fast = next(s for s in feeds.SOURCES if s.id == "trump")
    assert fast.every == 30 and g.every >= 300

    def handler(req):
        return httpx.Response(429, headers={"retry-after": "900"}) if "google" in str(req.url) else \
            httpx.Response(200, content=rss(now))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await feeds.fetch_source(c, g), await feeds.fetch_source(c, fast)
    (items, err), (ok_items, ok_err) = asyncio.run(run())
    assert "429" in err and not items and ok_items and ok_err is None
    assert feeds._next["trump_news"] >= now + timedelta(seconds=890)
    feeds._next.clear()
    feeds._penalty.clear()


def test_fear_greed_parse():
    fg = market.parse_fear_greed({"fear_and_greed": {"score": 27.6, "rating": "fear", "previous_close": 30.1,
                                                     "previous_1_week": 44.0}})
    assert fg["score"] == 27.6 and fg["rating_no"] == "frykt" and fg["week_ago"] == 44.0
    assert market.parse_fear_greed({}) is None


def test_long_message_is_split(monkeypatch):
    from app.intel import newsbot
    sent = []

    async def call(method, **p):
        sent.append(p["text"])
        return {"ok": True}
    monkeypatch.setenv("NEWS_TELEGRAM_BOT_TOKEN", "news")
    monkeypatch.setattr(newsbot, "call", call)
    text = "\n\n".join(f"<b>Del {n}</b>\n" + "x" * 900 for n in range(10))
    asyncio.run(newsbot.send(text, "7"))
    assert len(sent) >= 3 and all(len(t) <= 4000 for t in sent) and all(t.count("<b>") == t.count("</b>") for t in sent)


# ---------------- runde 2: kun røde tall med lyd, /confirm, temaer, utgivere ----------------

def test_only_red_releases_push(fakes, monkeypatch):
    from app.intel import llm
    now = datetime.now(UTC)
    st = {"actual": None}

    async def fetch_ff():
        t = (now - timedelta(minutes=1)).isoformat()
        return [{"title": "Non-Farm Employment Change", "time": t, "impact": "High", "forecast": "92K", "previous": "119K",
                 "actual": st["actual"]},
                {"title": "Unemployment Rate", "time": t, "impact": "High", "forecast": "4.1%", "previous": "4.1%",
                 "actual": "4.2%" if st["actual"] else None},
                {"title": "ISM Services PMI", "time": t, "impact": "Medium", "forecast": "54.6", "previous": "54.5",
                 "actual": "52.0" if st["actual"] else None}]

    async def interpret(text):
        assert "Non-Farm" in text and "forventet 92K" in text
        return {"nq": 0.5, "es": 0.4, "meaning": "Svake jobbtall gir rentelette, bullish NQ."}

    async def classify(batch, topics=None):
        return {}
    monkeypatch.setattr(calendar, "fetch_ff", fetch_ff)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "interpret_release", interpret)
    monkeypatch.setattr(llm, "classify", classify)
    asyncio.run(service.cycle(first=True))
    fakes["rss"] = fakes["rss"].replace(b"Weather is nice", b"Commerce adds Nvidia to entity list, export ban on AI chips")
    asyncio.run(service.cycle(first=False))
    assert not service.PUSHES  # breaking-nyheter gir ikke lenger lyd
    st["actual"] = "50K"
    monkeypatch.setattr(service, "_needs_calendar", lambda state, now: True)
    asyncio.run(service.cycle(first=False))
    assert len(service.PUSHES) == 1
    p = service.PUSHES[0]
    assert "Non-Farm Employment Change + Unemployment Rate" in p and "faktisk <b>50K</b>" in p and "under forventet" in p
    assert "bullish" in p and "rentelette" in p and "ISM" not in p and "Bias nå" in p
    asyncio.run(service.cycle(first=False))
    assert len(service.PUSHES) == 1  # én gang


def test_confirm(fakes, setup, monkeypatch):  # noqa: F811
    from app.intel import llm, newsbot
    sent = []

    async def call(method, **p):
        if method == "sendMessage":
            sent.append(p["text"])
        return {"ok": True}

    async def confirm(previous, context):
        assert "SAMLET NQ + ES" in previous and "<b>" not in previous and "Marked" in context
        return {"verdict": "JUSTERT", "intraday": {"nq": -0.2, "es": -0.1, "combined": -0.15, "confidence": 0.4},
                "reasons": ["Renten faller, demper presset", "Chip-saken er priset inn"]}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("NEWS_TELEGRAM_BOT_TOKEN", "news")
    monkeypatch.setenv("NEWS_TELEGRAM_CHAT_ID", "7")
    monkeypatch.setattr(newsbot, "call", call)
    monkeypatch.setattr(llm, "confirm", confirm)
    asyncio.run(service.cycle(first=True))
    hdr = {"X-Telegram-Bot-Api-Secret-Token": newsbot.webhook_secret()}
    setup.post(newsbot.WEBHOOK_PATH, json={"message": {"chat": {"id": 7}, "text": "/bias"}}, headers=hdr)
    setup.post(newsbot.WEBHOOK_PATH, json={"message": {"chat": {"id": 7}, "text": "/confirm"}}, headers=hdr)
    assert "JUSTERT" in sent[-1] and "NØYTRAL -0.15" in sent[-1] and "Renten faller" in sent[-1]


def test_topic_grouping_and_outlets():
    a = _It("Nvidia lawyer contradicts Huang on export controls - CASRAI", -0.4)
    b = _It("Lutnick grilled over Nvidia China chip sales in Senate hearing - Reuters", -0.5)
    c = _It("Malaysia mandates US export controls for data center chips", -0.4)
    a.topic = b.topic = "nvidia-china-export-controls"
    c.topic = "malaysia-chip-export-rules"
    groups = stories.cluster([a, b, c])
    assert sorted(len(g) for g in groups) == [1, 2]
    g = "https://news.google.com/rss/search?q=x"
    assert feeds.outlet_factor(g, "Steel Shares Slide in Brazil - Wisevoter") == 0.5
    assert feeds.outlet_factor(g, "Fed holds rates - Reuters") == 1.0
    assert feeds.outlet_factor("https://trumpstruth.org/feed", "anything") == 1.0


def test_no_lock_on_first_cycle_after_restart(fakes, monkeypatch):
    t = datetime(2026, 12, 2, 15, 40, tzinfo=service.OSLO).astimezone(UTC)
    monkeypatch.setattr(service, "items_since", lambda since, limit=500: [])
    asyncio.run(service.cycle(first=True, now=t))
    assert not service.get_blob("brief:2026-12-02")
    asyncio.run(service.cycle(first=False, now=t + timedelta(seconds=30)))
    assert service.get_blob("brief:2026-12-02") and not service.PUSHES  # 15:00-meldingen er stille
