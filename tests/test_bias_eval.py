"""/biastreff: treff for delene, kildene og kontoene, og at prisen lagres i BIAS-loggen."""
import asyncio
from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.intel import biaseval, biasstats, newsbot
from app.models import BiasSnapshot, IntelItem, Signal
from tests.test_bias_stats import clean  # noqa: F401
from tests.test_system import setup  # noqa: F401

UTC = timezone.utc
T0 = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)


def snap(at, price, market, news, label="NEUTRAL"):
    return BiasSnapshot(at=at, day="2026-12-08", symbol="NAS100", label=label, score=market, quant=market,
                        market=market, news=news, calendar=None, ai=None, override=False, price=price)


def fill(s):
    # NAS stiger jevnt 14:00 -> 20:00: markedet peker opp (riktig), nyhetene ned (feil)
    for k in range(0, 361, 2):
        s.add(snap(T0 + timedelta(minutes=k), 20000 + k, 0.3, -0.3, "LONG"))
    for k, (src, sc) in enumerate([("Godkilde", 0.5)] * 6 + [("Daarligkilde", -0.5)] * 6):
        s.add(IntelItem(id=f"n{k}", source=src.lower(), source_name=src, title=f"t{k}",
                        published_at=T0 + timedelta(minutes=10 + 20 * k), score_nq=sc, score_es=sc))


def test_parts_sources_and_accounts(setup, clean):  # noqa: F811
    with SessionLocal() as s:
        s.query(IntelItem).delete()
        fill(s)
        s.add(Signal(instrument="NAS100", indicator="SMT-EMA-4 BIAS", signal="BUY", raw={}, strategy_id="x1r3",
                     account_id="konto3", exec_at=T0 + timedelta(minutes=31), closed_at=T0 + timedelta(hours=2),
                     close_profit=500.0, exec_risk=250.0, status="APPROVED"))
        s.commit()
    now = T0 + timedelta(days=1)
    rows, prices = biaseval.load(now - timedelta(days=30), now)
    ss = biaseval.samples(rows, prices)
    assert len(ss) == 13                                   # én per halvtime
    assert biaseval.hit(ss, "market", "h60")[1] == 100.0
    assert biaseval.hit(ss, "news", "h60")[1] == 0.0
    assert biaseval.hit(ss, "news", "close")[2] < 0      # nyhetene tapte penger
    src = biaseval.sources(prices, now - timedelta(days=30), now)
    assert src[0][0] == "Godkilde" and src[0][2] == 100.0 and src[-1][0] == "Daarligkilde"
    txt = biaseval.report_text(now)
    assert "Marked: 100 %" in txt and "Nyheter: 0 %" in txt
    assert txt.index("Marked:") < txt.index("Nyheter:")   # best først
    assert "👍 Godkilde: 100 % (6)" in txt
    assert "Pepperstone 2: 1 trades · sum +2.0 R" in txt
    assert "Ingen BIAS-logg" in biaseval.report_text(T0 - timedelta(days=40))


def test_record_stores_price(setup, clean):  # noqa: F811
    trade = {"day": "2026-12-08", "symbols": {s: {"live": {"label": "LONG"}} for s in ("NAS100", "US500")}}
    bias = {s: {"intraday": {"score": 0.3}} for s in ("NAS100", "US500")}
    biasstats.record(trade, bias, T0, {"NQ": {"last": 21000.5}, "ES": {"last": 6000.25}})
    with SessionLocal() as s:
        got = {r.symbol: r.price for r in s.query(BiasSnapshot)}
    assert got == {"NAS100": 21000.5, "US500": 6000.25}


def test_biastreff_command(setup, clean, monkeypatch):  # noqa: F811
    sent = []

    async def send(text, chat_id=None, silent=False):
        sent.append(text)
    monkeypatch.setattr(newsbot, "send", send)
    monkeypatch.setattr(newsbot, "owner_chat_id", lambda: "7")
    asyncio.run(newsbot.handle_update({"message": {"chat": {"id": 7}, "text": "/biastreff 14"}}))
    assert sent and "BIAS-TREFF" in sent[0] and "siste 14 dager" in sent[0]


def test_prune_keeps_scored_news_longer(setup, clean):  # noqa: F811
    from app.intel import service
    now = T0 + timedelta(days=60)
    with SessionLocal() as s:
        s.query(IntelItem).delete()
        for k, (age, sc) in enumerate([(40, 0.5), (40, 0.05), (10, 0.0), (130, -0.6)]):
            s.add(IntelItem(id=f"p{k}", source="x", source_name="X", title=f"p{k}", summary="lang tekst",
                            published_at=now - timedelta(days=age), score_nq=sc, score_es=sc))
        s.commit()
    service.prune(now)
    with SessionLocal() as s:
        left = {i.id: i.summary for i in s.query(IntelItem)}
    assert left == {"p0": None, "p2": "lang tekst"}
