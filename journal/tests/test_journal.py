"""Trade-journalen: MT5-deals, Telegram-flyt, påminnelser, rapport og PDF."""
import asyncio
import io
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from jbot.db import init_db, set_setting
from jbot import bot, loop, reports, store
from jbot.models import JournalTrade
from jbot.db import Setting

CHAT = "99"


@pytest.fixture(autouse=True)
def journal_env(monkeypatch):
    init_db()
    from jbot.db import SessionLocal
    with SessionLocal() as s:
        s.query(JournalTrade).delete()
        s.query(Setting).filter(Setting.key.like("jr_%")).delete(synchronize_session=False)
        s.commit()
    set_setting(bot.ACTIVE_KEY, "")
    monkeypatch.setenv("JOURNAL_TELEGRAM_BOT_TOKEN", "jt")
    monkeypatch.setenv("JOURNAL_TELEGRAM_CHAT_ID", CHAT)
    monkeypatch.setenv("JOURNAL_KEY", "jkey")
    sent = []

    async def fake_call(method, files=None, **payload):
        sent.append((method, payload, files))
        return {"ok": True, "result": {"file_path": "x.png"}}

    png = io.BytesIO()
    Image.new("RGB", (320, 180), (30, 30, 40)).save(png, "PNG")

    async def fake_download(file_id):
        return png.getvalue()

    monkeypatch.setattr(bot, "call", fake_call)
    monkeypatch.setattr(bot, "download", fake_download)
    return sent


def run(coro):
    return asyncio.run(coro)


def texts(sent, method="sendMessage"):
    return [p.get("text", "") for m, p, _ in sent if m == method]


def deal(**kw):
    base = {"account": "1515466555", "position": "777", "symbol": "US100.cash", "currency": "USD", "magic": "0"}
    base.update(kw)
    return base


def close_trade(pnl_out=-60.0, pos="777"):
    t0 = datetime(2026, 12, 21, 14, 30, tzinfo=timezone.utc).timestamp()
    store.ingest_deal(deal(position=pos, deal=f"{pos}1", entry="in", type="sell", volume="1.0", price="21500",
                           profit="-3", sl="21520", tp="21440", time=str(t0)))
    t, closed = store.ingest_deal(deal(position=pos, deal=f"{pos}2", entry="out", type="buy", volume="1.0",
                                       price="21506", profit=str(pnl_out), time=str(t0 + 600), final="1"))
    return t, closed


def cb(tid, action):
    return {"callback_query": {"id": "c", "data": f"j:{tid}:{action}",
                               "message": {"chat": {"id": int(CHAT)}, "message_id": 5, "text": "q"}}}


def msg(**kw):
    return {"message": {"chat": {"id": int(CHAT)}, **kw}}


def test_ingest_partial_close_and_dedupe():
    t0 = datetime(2026, 12, 21, 14, 30, tzinfo=timezone.utc).timestamp()
    store.ingest_deal(deal(deal="1", entry="in", type="buy", volume="2", price="100", profit="-2", time=str(t0)))
    t, c = store.ingest_deal(deal(deal="2", entry="out", type="sell", volume="1", price="110", profit="10",
                                  time=str(t0 + 60), final="0"))
    assert not c and t.status == "open"
    t, c = store.ingest_deal(deal(deal="3", entry="out", type="sell", volume="1", price="120", profit="20",
                                  time=str(t0 + 120), final="1"))
    assert c and t.status == "closed" and t.side == "LONG"
    assert t.exit == pytest.approx(115) and t.pnl == pytest.approx(28) and t.lot == 2
    t2, c2 = store.ingest_deal(deal(deal="3", entry="out", type="sell", volume="1", price="120", profit="20", final="1"))
    assert not c2 and t2.pnl == pytest.approx(28)  # samme deal to ganger teller ikke


def test_sl_update_keeps_first_stop():
    store.ingest_deal(deal(position="4", deal="41", entry="in", type="buy", volume="1", price="100", sl="0"))
    store.ingest_deal(deal(position="4", entry="sl", sl="95", tp="120"))
    t, _ = store.ingest_deal(deal(position="4", entry="sl", sl="100", tp="125"))  # flyttet til break-even
    assert t.sl == 95 and t.tp == 125


def test_out_only_fills_from_position_fields():
    t, c = store.ingest_deal(deal(position="9", deal="91", entry="out", type="sell", volume="0.5", price="105",
                                  profit="5", pos_side="buy", pos_price="100", pos_volume="0.5", final="1"))
    assert c and t.side == "LONG" and t.entry == 100 and t.lot == 0.5


def test_close_notification_loser_has_no_skip(journal_env):
    t, closed = close_trade(-60)
    assert closed and t.loser
    run(bot.notify_closed(t.id))
    run(bot.notify_closed(t.id))  # bare ett varsel
    msgs = [p for m, p, _ in journal_env if m == "sendMessage"]
    assert len(msgs) == 1 and "Taper" in msgs[0]["text"] and "manuell i MT5" in msgs[0]["text"]
    labels = [b["text"] for b in msgs[0]["reply_markup"]["inline_keyboard"][0]]
    assert "⏭ Hopp over" not in labels
    run(bot.handle_update(cb(t.id, "skip")))
    assert store.get(t.id).jstate == "pending"


def test_winner_can_be_skipped(journal_env):
    t, _ = close_trade(+80)
    run(bot.handle_update(cb(t.id, "skip")))
    assert store.get(t.id).jstate == "skipped"


def test_full_flow_loser_to_pdf(journal_env):
    t, _ = close_trade(-60)
    tid = t.id
    for a in ["start", "plan:n", "setup:fa", "emo:fomo", "grade:2", "chk:outside", "chk:tries", "chk:tries",
              "chkdone", "full:y"]:
        run(bot.handle_update(cb(tid, a)))
    t = store.get(tid)
    assert t.stage == "step1" and t.followed_plan is False and t.setup == "fa" and t.emotion == "fomo"
    assert t.grade == 2 and t.checklist["outside"] is True and t.checklist["tries"] is False
    run(bot.handle_update(msg(photo=[{"file_id": "small"}, {"file_id": "big"}], caption="MNQ 15 min")))
    run(bot.handle_update(msg(text="LVN over balansen -> tynt område\nPush opp -> ekte kjøpere")))
    run(bot.handle_update(msg(voice={"file_id": "v1"})))
    s1 = store.get(tid).steps["1"]
    assert s1["photos"] == ["big"] and s1["captions"] == ["MNQ 15 min"] and len(s1["texts"]) == 1 and s1["voices"] == 1
    for n in range(1, 6):
        run(bot.handle_update(cb(tid, f"stepnext:{n}")))
    assert store.get(tid).stage == "wrong"
    run(bot.handle_update(msg(text="Gikk inn før triggercandle")))
    run(bot.handle_update(cb(tid, "broke:trigger")))
    run(bot.handle_update(msg(text="Vent på close inni")))
    run(bot.handle_update(msg(text="Ny sesjon, for tidlig")))
    run(bot.handle_update(cb(tid, "finish")))
    t = store.get(tid)
    assert t.jstate == "done" and t.wrong.startswith("Gikk") and t.broke == "trigger" and t.notes
    assert t.pdf_month == "2026-12" and t.pdf_name.endswith(".pdf")
    docs = [f for m, _, f in journal_env if m == "sendDocument"]
    assert docs and docs[0]["document"][1][:4] == b"%PDF"
    name, data = store.pdf_bytes(tid)
    assert data[:4] == b"%PDF"


def test_short_flow_winner(journal_env):
    t, _ = close_trade(+80)
    for a in ["start", "plan:y", "setup:smt", "emo:rolig", "grade:5", "chkdone", "full:n"]:
        run(bot.handle_update(cb(t.id, a)))
    assert store.get(t.id).stage == "notes"  # vinnere hopper over taper-feltene
    run(bot.handle_update(cb(t.id, "finish")))
    assert store.get(t.id).jstate == "done"


def test_reminders_schedule(journal_env):
    t, _ = close_trade(-60)  # lukket mandag 21.12 14:40 UTC (15:40 Oslo)
    run(bot.notify_closed(t.id))
    closed = store.aware(store.get(t.id).closed_at)

    def reminders_at(minutes):
        before = len(texts(journal_env))
        run(loop.tick(closed + timedelta(minutes=minutes)))
        return [x for x in texts(journal_env)[before:] if "journal" in x.lower() or "Påminnelse" in x]

    assert reminders_at(10) == []
    assert len(reminders_at(16)) == 1
    assert reminders_at(30) == []
    assert len(reminders_at(61)) == 1
    assert reminders_at(120) == []
    assert len(reminders_at(185)) == 1  # taper: fortsetter hver 2. time
    assert store.get(t.id).reminders == 3


def test_old_trade_caught_up_is_not_spammed(journal_env):
    t, _ = close_trade(-60)  # lukket for lenge siden, men hentet inn nå
    found = store.aware(store.get(t.id).created_at)
    store.save(t.id, closed_at=found - timedelta(hours=5))
    run(bot.notify_closed(t.id))
    for m in (1, 2, 3):
        run(loop.tick(found + timedelta(minutes=m)))
    assert store.get(t.id).reminders == 0
    run(loop.tick(found + timedelta(minutes=16)))
    run(loop.tick(found + timedelta(minutes=17)))
    assert store.get(t.id).reminders == 1


def test_delete_test_trade(journal_env):
    t, _ = close_trade(-0.05)
    run(bot.handle_update(msg(text=f"/slett {t.id}")))
    assert store.get(t.id).jstate == "deleted"
    assert t.id not in [x.id for x in store.missing()]
    assert "Ingen lukkede" in reports.weekly_text(datetime(2026, 12, 27, 17, 0, tzinfo=timezone.utc))


def test_winner_stops_after_two_and_weekend_is_quiet(journal_env):
    t, _ = close_trade(+50)
    run(bot.notify_closed(t.id))
    closed = store.aware(store.get(t.id).closed_at)
    for m in (16, 61, 200, 400):
        run(loop.tick(closed + timedelta(minutes=m)))
    assert store.get(t.id).reminders == 2
    t2, _ = close_trade(-50, pos="888")
    run(bot.notify_closed(t2.id))
    saturday = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    run(loop.tick(saturday))
    assert store.get(t2.id).reminders == 0


def test_evening_list_once(journal_env):
    t, _ = close_trade(-60)
    run(bot.notify_closed(t.id))
    ev = datetime(2026, 12, 21, 21, 1, tzinfo=timezone.utc)  # 22:01 Oslo
    run(loop.tick(ev))
    run(loop.tick(ev + timedelta(minutes=5)))
    assert sum("Mangler journal i kveld" in x for x in texts(journal_env)) == 1


def test_manual_trade_command(journal_env):
    run(bot.handle_update(msg(text="/trade MNQ short 21512 21480 +64 sl=21525 lot=2")))
    t = store.missing()[-1]
    assert t.source == "manual" and t.side == "SHORT" and t.pnl == 64 and t.sl == 21525 and t.lot == 2
    assert t.jstate == "active" and t.stage == "plan"
    run(bot.handle_update(msg(text="/trade MNQ sideways 1 2 3")))
    assert "Retning" in texts(journal_env)[-1]


def test_weekly_report(journal_env):
    t, _ = close_trade(-60)
    for a in ["start", "plan:n", "setup:fa", "emo:hevn", "grade:1", "chkdone", "full:n"]:
        run(bot.handle_update(cb(t.id, a)))
    run(bot.handle_update(msg(text="Hevntrade etter tap")))
    t2, _ = close_trade(+90, pos="555")
    text = reports.weekly_text(datetime(2026, 12, 27, 17, 0, tzinfo=timezone.utc))
    assert "Fulgte planen" in text and "P/L per følelse" in text and "😤 hevn" in text
    assert "Failed auction" in text and "Verste trades" in text and "Hevntrade" in text


def test_http_endpoint_and_export(journal_env):
    from fastapi.testclient import TestClient
    from jbot import main
    with TestClient(main.app) as c:
        r = c.post("/journal/mt5", content="account=1&position=5&deal=51&entry=in&type=buy&volume=1&price=10")
        assert r.status_code == 401
        r = c.post("/journal/mt5?key=jkey", content="account=1&position=5&deal=51&entry=in&type=buy&volume=1&price=10",
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert r.text == "OK"
        r = c.post("/journal/mt5?key=jkey", content="account=1&position=5&deal=52&entry=out&type=sell&volume=1"
                                                    "&price=9&profit=-1&final=1")
        assert r.text == "OK"
        t = store.missing()[-1]
        assert t.loser and t.notified
        store.save(t.id, pdf=b"%PDF-1.4 test", pdf_name="a.pdf", pdf_month="2026-12")
        r = c.get("/journal/export.zip?key=jkey")
        assert r.status_code == 200
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert z.namelist() == ["2026-12/a.pdf"]


def test_website_login_and_pages(journal_env):
    from fastapi.testclient import TestClient
    from jbot import main
    t, _ = close_trade(-60)
    for a in ["start", "plan:n", "setup:fa", "emo:fomo", "grade:2", "chk:outside", "chkdone", "full:y"]:
        run(bot.handle_update(cb(t.id, a)))
    run(bot.handle_update(msg(photo=[{"file_id": "big"}], caption="15 min <b>")))
    run(bot.handle_update(msg(text="LVN -> tynt")))
    close_trade(+90, pos="555")
    with TestClient(main.app) as c:
        r = c.get("/app", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
        r = c.post("/login", content="password=feil&next=/app", follow_redirects=False)
        assert "error=1" in r.headers["location"]
        r = c.post("/login", content="password=jkey&next=/app", follow_redirects=False)
        assert r.headers["location"] == "/app"
        r = c.get("/app")
        assert r.status_code == 200 and "Oversikt" in r.text and "+24.00" in r.text  # -63 + 87
        r = c.get("/app/trades?result=loss")
        assert f"/app/trade/{t.id}" in r.text and "Failed auction" in r.text
        r = c.get(f"/app/trade/{t.id}")
        assert "LVN" in r.text and "tynt" in r.text and "/app/img/big" in r.text and "&lt;b&gt;" in r.text
        assert c.get("/app/img/big").status_code == 200
        c.get("/logout")
        c.cookies.clear()
        assert c.get("/app/img/big").status_code == 401
