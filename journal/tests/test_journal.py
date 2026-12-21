"""Trade-journalen: MT5-deals, Telegram-flyt, påminnelser, rapport og PDF."""
import asyncio
import json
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
    set_setting(bot.ENTRY_KEY, "")
    from jbot.main import RESET_KEY
    set_setting(RESET_KEY, "1")  # engangs-nullstillingen ved oppstart skal ikke skjule testtrades
    monkeypatch.setenv("JOURNAL_TELEGRAM_BOT_TOKEN", "jt")
    monkeypatch.setenv("JOURNAL_TELEGRAM_CHAT_ID", CHAT)
    monkeypatch.setenv("JOURNAL_KEY", "jkey")
    monkeypatch.setenv("JOURNAL_ACCOUNTS", "1515466555")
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


def test_reminders_schedule(journal_env, monkeypatch):
    monkeypatch.setenv("JOURNAL_REMINDERS", "1")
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


def test_old_trade_caught_up_is_not_spammed(journal_env, monkeypatch):
    monkeypatch.setenv("JOURNAL_REMINDERS", "1")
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


def test_winner_stops_after_two_and_weekend_is_quiet(journal_env, monkeypatch):
    monkeypatch.setenv("JOURNAL_REMINDERS", "1")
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


def test_evening_list_once(journal_env, monkeypatch):
    monkeypatch.setenv("JOURNAL_REMINDERS", "1")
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


# ---------------------------------------------------------------- AI-vurdering

AI_JSON = {"oppsummering": "Gikk inn før triggercandle.", "fakta": ["Short US100 1 lot", "Tap -63"],
           "din_forklaring": "Så LVN over balansen.", "ai_vurdering": "Entry var for tidlig.",
           "fulgte_plan": "nei", "disiplin": 4, "styrker": ["God kontekst"], "feil": ["Ventet ikke på trigger"],
           "neste_gang": "Vent på close inni value.", "mangler": ["Bilde av heatmap"]}


def fake_claude(monkeypatch, calls, stop="end_turn", text=None):
    import json as _json
    from types import SimpleNamespace
    from jbot import ai

    class Stream:
        def __init__(self, kw):
            calls.append(kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get_final_message(self):
            body = text if text is not None else _json.dumps(AI_JSON, ensure_ascii=False)
            return SimpleNamespace(stop_reason=stop, model=calls[-1]["model"],
                                   content=[SimpleNamespace(type="thinking", thinking=""),
                                            SimpleNamespace(type="text", text=body)])

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: Stream(kw))))
    monkeypatch.setattr(ai, "_client", lambda: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")


def journal_loser():
    t, _ = close_trade(-60)
    for a in ["start", "plan:n", "setup:fa", "emo:fomo", "grade:2", "chk:outside", "chkdone", "full:y"]:
        run(bot.handle_update(cb(t.id, a)))
    run(bot.handle_update(msg(photo=[{"file_id": "big"}], caption="15 min")))
    run(bot.handle_update(msg(text="LVN -> tynt")))
    for n in range(1, 6):
        run(bot.handle_update(cb(t.id, f"stepnext:{n}")))
    run(bot.handle_update(msg(text="Gikk inn før triggercandle")))
    run(bot.handle_update(cb(t.id, "broke:trigger")))
    run(bot.handle_update(msg(text="Vent på close inni")))
    assert store.get(t.id).stage == "notes"
    return t.id


def test_ai_review_on_finish(journal_env, monkeypatch):
    calls = []
    fake_claude(monkeypatch, calls)
    tid = journal_loser()
    run(bot.handle_update(cb(tid, "finish")))
    t = store.get(tid)
    assert t.ai_review["disiplin"] == 4 and t.ai_model == "claude-opus-5-5" and t.ai_at
    kw = calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"]["format"]["type"] == "json_schema" and kw["fallbacks"] == "default"
    content = kw["messages"][0]["content"]
    assert any(c["type"] == "image" for c in content)
    assert "LVN -> tynt" in content[-1]["text"] and "Setup: Failed auction" in content[-1]["text"]
    caps = [p.get("caption", "") for m, p, _ in journal_env if m == "sendDocument"]
    assert any("AI-vurdering" in x and "disiplin 4/10" in x for x in caps)
    assert store.pdf_bytes(tid)[1][:4] == b"%PDF"


def test_ai_skipped_without_key_and_refusal(journal_env, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    tid = journal_loser()
    run(bot.handle_update(cb(tid, "finish")))
    assert store.get(tid).ai_review is None and store.get(tid).pdf_name
    calls = []
    fake_claude(monkeypatch, calls, stop="refusal", text="")
    run(bot.rerun_ai(tid))
    assert store.get(tid).ai_review is None and not any("feilet" in x for x in texts(journal_env))


def test_ai_fable_from_command_and_website(journal_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jbot import ai, main
    calls = []
    fake_claude(monkeypatch, calls)
    tid = journal_loser()
    run(bot.rerun_ai(tid, ai.FABLE_MODEL))
    assert calls[-1]["model"] == "claude-fable-5-2" and store.get(tid).ai_model == "claude-fable-5-2"
    with TestClient(main.app) as c:
        c.post("/login", content="password=jkey&next=/app", follow_redirects=False)
        r = c.get(f"/app/trade/{tid}")
        assert "AI-VURDERING · Fable" in r.text and "Ventet ikke på trigger" in r.text and "Få Fable sin vurdering" in r.text
        r = c.post(f"/app/trade/{tid}/ai", content="m=opus", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("?ai=started")


# ---------------------------------------------------------------- tanker, bilder fra PC, PDF-import

def test_free_thoughts_between_buttons(journal_env):
    t, _ = close_trade(+80)
    for a in ["start", "plan:y", "setup:abs", "emo:littrolig"]:
        run(bot.handle_update(cb(t.id, a)))
    run(bot.handle_update(msg(text="Litt stressa før entry, men holdt planen")))
    t = store.get(t.id)
    assert t.stage == "grade" and t.emotion == "littrolig"
    assert t.thoughts[0]["about"] == "Følelse" and "stressa" in t.thoughts[0]["text"]
    assert any("Notert (følelse)" in x for x in texts(journal_env))
    from jbot import ai
    assert "Tanke (Følelse): Litt stressa" in ai.trade_text(t)


def _login(c):
    c.post("/login", content="password=jkey&next=/app", follow_redirects=False)


def test_case_upload_and_manual_trade_from_website(journal_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jbot import main
    called = []

    async def fake_finish(tid):
        called.append(tid)
    monkeypatch.setattr(bot, "finish", fake_finish)
    png = io.BytesIO()
    Image.new("RGB", (3000, 1200), (20, 20, 30)).save(png, "PNG")
    with TestClient(main.app) as c:
        _login(c)
        r = c.post("/app/new", content="symbol=mnq&side=short&entry=28250&exit=28210&pnl=160&closed=2026-12-21T04:31",
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("/case")
        tid = int(r.headers["location"].split("/")[3])
        t = store.get(tid)
        assert t.symbol == "MNQ" and t.pnl == 160 and store.oslo(t.closed_at).hour == 4
        assert "Bilder og tekst" in c.get(f"/app/trade/{tid}/case").text
        r = c.post(f"/app/trade/{tid}/case", data={"title": "VAH rejection short", "setup": "abs",
                   "newcap_1_0": "15m VAH", "text_1": "VAH hit -> resistance", "finish": "on"},
                   files={"new_1_0": ("a.png", png.getvalue(), "image/png")}, follow_redirects=False)
        assert r.status_code == 303
        t = store.get(tid)
        ref = t.steps["1"]["photos"][0]
        assert ref.startswith("db:") and t.steps["1"]["captions"] == ["15m VAH"] and t.title == "VAH rejection short"
        img = c.get(f"/app/img/{ref}")
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert max(Image.open(io.BytesIO(img.content)).size) <= store.MAX_SIDE
        assert run(bot.image(ref))[:2] == b"\xff\xd8"
    assert called == [tid]


IMPORT = {"trade": {"symbol": "US100.cash", "side": "SHORT", "entry": 27962.5, "exit": 27928.5, "stop": None,
                    "target": None, "pnl": 300.0, "currency": "USD", "opened_at": "2026-12-21T15:30:00+01:00",
                    "closed_at": "2026-12-21T15:42:00+01:00", "setup": "abs", "title": "VAH rejection short",
                    "followed_plan": True, "notes": "SMT + delta flip",
                    "steps": [{"step": 2, "lines": ["Delta flips -> sellers take over"]}],
                    "checklist": {"outside": True, "tries": True, "absorb": True, "mes": True, "wall": None,
                                  "trigger": False}},
          "review": dict(AI_JSON, _model="claude-opus-5-5")}


def test_pdf_import_matches_mt5_and_dedupes(journal_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jbot import ai, main
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    calls = []

    async def fake_read(data):
        calls.append(len(data))
        return json.loads(json.dumps(IMPORT))
    monkeypatch.setattr(ai, "read_pdf", fake_read)
    t, _ = close_trade(-60)  # MT5-short lukket 14:40 UTC = 15:40 Oslo
    pdf = b"%PDF-1.4 test case"
    with TestClient(main.app) as c:
        assert c.post("/journal/pdf", content=pdf).status_code == 401
        r = c.post("/journal/pdf", content=pdf, headers={"X-Journal-Key": "jkey", "X-Filename": "VAH%20short.pdf"})
        assert r.json() == {"status": "matched", "trade": t.id}
        m = store.get(t.id)
        assert m.jstate == "done" and m.pnl == -63 and m.title == "VAH rejection short"  # MT5-tall beholdes
        assert m.pdf_name == "VAH short.pdf" and m.ai_review["disiplin"] == 4 and m.checklist["absorb"] is True
        assert "Delta flips" in m.steps["2"]["texts"][0]
        r = c.post("/journal/pdf", content=pdf, headers={"X-Journal-Key": "jkey"})
        assert r.json()["status"] == "duplicate" and len(calls) == 1
        # ingen MT5-trade i nærheten -> ny trade
        IMPORT["trade"]["closed_at"] = "2026-12-22T09:00:00+01:00"
        r = c.post("/journal/pdf", content=pdf + b"2", headers={"X-Journal-Key": "jkey"})
        IMPORT["trade"]["closed_at"] = "2026-12-21T15:42:00+01:00"
        new = store.get(r.json()["trade"])
        assert r.json()["status"] == "created" and new.source == "pdf" and new.pnl == 300 and new.pdf_month == "2026-12"
        assert c.post("/journal/pdf", content=b"nope", headers={"X-Journal-Key": "jkey"}).status_code == 400
        _login(c)
        page_ = c.get("/app").text
        assert "Strategiene mine" in page_ and "Absorpsjon" in page_
        assert "PDF-import" in c.get(f"/app/trade/{new.id}").text
    assert not any("PDF importert" in x for x in texts(journal_env))  # ingen støy i Telegram


def test_bot_pdf_is_not_reimported(journal_env, monkeypatch):
    from jbot import importer
    t, _ = close_trade(+80)
    for a in ["start", "plan:y", "setup:smt", "emo:rolig", "grade:5", "chkdone", "full:n", "finish"]:
        run(bot.handle_update(cb(t.id, a)))
    data = store.pdf_bytes(t.id)[1]
    assert run(importer.import_pdf(data, "x.pdf")) == (t.id, "duplicate")


def test_pc_scripts_download(journal_env):
    from fastapi.testclient import TestClient
    from jbot import main
    with TestClient(main.app) as c:
        assert c.get("/app/pc/Sync-Journal.ps1", follow_redirects=False).status_code == 303
        _login(c)
        r = c.get("/app/pc/Sync-Journal.ps1")
        assert r.status_code == 200 and b"X-Journal-Key" in r.content and "attachment" in r.headers["content-disposition"]
        assert c.get("/app/pc/..%2Fjbot%2Fbot.py").status_code == 404
        assert "/app/pc/Install-JournalSync.ps1" in c.get("/app/import").text


def test_pdf_import_failure_shows_reason(journal_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jbot import ai, main
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")

    async def boom(data):
        ai._err(RuntimeError("credit balance is too low"))
        return None
    monkeypatch.setattr(ai, "read_pdf", boom)
    with TestClient(main.app) as c:
        r = c.post("/journal/pdf", content=b"%PDF-1.4 x", headers={"X-Journal-Key": "jkey"})
    assert r.status_code == 422 and "credit balance" in r.json()["error"]


def test_no_reminders_by_default(journal_env):
    t, _ = close_trade(-60)
    run(bot.notify_closed(t.id))
    closed = store.aware(store.get(t.id).closed_at)
    before = len(texts(journal_env))
    for m in (16, 61, 185, 60 * 8):
        run(loop.tick(closed + timedelta(minutes=m)))
    run(loop.tick(datetime(2026, 12, 27, 17, 30, tzinfo=timezone.utc)))  # søndag 18:30 Oslo
    assert texts(journal_env)[before:] == []
    assert store.get(t.id).reminders == 0


def test_open_asks_why_then_close_reflects(journal_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jbot.main import app
    now = datetime.now(timezone.utc).timestamp()
    with TestClient(app) as c:
        body = "&".join(f"{k}={v}" for k, v in deal(key="jkey", deal="9001", position="900", entry="in",
                                                       type="sell", volume="1", price="21500", sl="21520",
                                                       time=str(now)).items())
        assert c.post("/journal/mt5", content=body,
                      headers={"content-type": "application/x-www-form-urlencoded"}).text == "OK"
        c.post("/journal/mt5", content=body, headers={"content-type": "application/x-www-form-urlencoded"})
    opened = [x for x in texts(journal_env) if "Trade åpnet" in x]
    assert len(opened) == 1 and "Hvorfor tok du traden" in opened[0]
    from jbot.db import SessionLocal
    from sqlalchemy import select
    with SessionLocal() as s:
        tid = s.execute(select(JournalTrade.id).where(JournalTrade.position == "900")).scalar_one()
    run(bot.handle_update(msg(text="VAH rejection + SMT ES/NQ, delta flippet")))
    run(bot.handle_update(msg(photo=[{"file_id": "p1"}], caption="entry")))
    t = store.get(tid)
    assert t.thoughts[0]["about"] == "Hvorfor jeg tok traden" and "VAH" in t.thoughts[0]["text"]
    assert t.steps["5"]["photos"] == ["p1"]
    # lukk: refleksjonsmelding viser grunnen, og nye meldinger går ikke lenger til entry
    t, closed = store.ingest_deal(deal(position="900", deal="9002", entry="out", type="buy", volume="1",
                                       price="21480", profit="40", time=str(now + 300), final="1"))
    run(bot.notify_closed(tid))
    last = texts(journal_env)[-1]
    assert "reflekter" in last and "VAH rejection" in last
    run(bot.handle_update(msg(text="target var imbalance under")))
    th = store.get(tid).thoughts
    assert len(th) == 3 and th[-1]["about"] == "Trade-idé"  # etter lukking: materiale til auto-case


def test_old_open_deal_is_quiet(journal_env):
    old = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc).timestamp()
    p = deal(deal="7001", position="700", entry="in", type="buy", volume="1", price="21500", time=str(old))
    t, closed = store.ingest_deal(p)
    assert not store.just_opened(t, p, closed)


def test_reset_hides_trades_before_today(journal_env):
    old, _ = close_trade(-30, pos="501")
    store.save(old.id, closed_at=datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc))  # 23:00 Oslo søndag
    new, _ = close_trade(-30, pos="502")
    assert store.reset_before(datetime(2026, 12, 21, tzinfo=store.OSLO)) == 1
    assert store.get(old.id).jstate == "deleted" and store.get(new.id).jstate != "deleted"
    assert [t.id for t in store.missing()] == [new.id]


def test_other_account_is_quiet(journal_env):
    t, _ = close_trade(-60)
    store.save(t.id, account="62161681")
    run(bot.notify_closed(t.id))
    assert texts(journal_env) == [] and store.get(t.id).notified


def test_auto_case_from_images_and_text(journal_env, monkeypatch):
    from jbot import ai, autocase
    t, _ = close_trade(-60)
    run(bot.notify_closed(t.id))
    assert f"j:{t.id}:auto" in json.dumps(journal_env[-1][1].get("reply_markup"))
    run(bot.handle_update(msg(photo=[{"file_id": "a"}], caption="15m VP, short fra VAH")))
    run(bot.handle_update(msg(photo=[{"file_id": "b"}])))
    run(bot.handle_update(msg(text="SMT ES/NQ, delta flippet -1168, target imbalance under")))
    seen = {}

    async def fake_case(tt, text, images):
        seen["text"], seen["n"] = text, len(images)
        return {"title": "VAH rejection short", "setup": "fa", "notes": "Short from VAH.",
                "images": [{"index": 0, "step": 1, "caption": "15m merged VP, VAH"},
                           {"index": 1, "step": 2, "caption": "Delta flips -1168"}],
                "steps": [{"step": 1, "points": ["Price at VAH -> sellers"]}],
                "checklist": [{"key": "absorb", "value": True}]}
    monkeypatch.setattr(ai, "auto_case", fake_case)
    monkeypatch.setattr(ai, "enabled", lambda: False)
    monkeypatch.setattr(bot, "spawn", lambda coro: coro.close())  # knappen starter jobben i bakgrunnen
    run(bot.handle_update(cb(t.id, "auto")))
    assert run(autocase.run(t.id))
    t = store.get(t.id)
    assert seen["n"] == 2 and "delta flippet" in seen["text"]
    assert t.steps["1"]["photos"] == ["a"] and t.steps["1"]["captions"] == ["15m merged VP, VAH"]
    assert t.steps["2"]["photos"] == ["b"] and "5" not in t.steps
    assert t.title == "VAH rejection short" and t.setup == "fa" and t.checklist == {"absorb": True}
    assert t.jstate == "done" and t.pdf_name


def test_auto_case_from_website(journal_env, monkeypatch):
    from fastapi.testclient import TestClient
    from jbot import ai
    from jbot.main import app
    t, _ = close_trade(-60)
    jobs = []
    monkeypatch.setattr(bot, "spawn", jobs.append)

    async def fake_case(tt, text, images):
        return {"title": "T", "setup": "", "notes": "", "images": [{"index": 0, "step": 4, "caption": "Wall"}],
                "steps": [], "checklist": []}
    monkeypatch.setattr(ai, "auto_case", fake_case)
    png = io.BytesIO()
    Image.new("RGB", (64, 64), (9, 9, 9)).save(png, "PNG")
    with TestClient(app) as c:
        _login(c)
        assert "⚡ Lag casen" in c.get(f"/app/trade/{t.id}/case").text
        r = c.post(f"/app/trade/{t.id}/auto", data={"idea": "heatmap vegg"},
                   files=[("files", ("a.png", png.getvalue(), "image/png"))], follow_redirects=False)
        assert r.status_code == 303
    assert run(jobs[0])
    t = store.get(t.id)
    assert t.steps["4"]["photos"][0].startswith("db:") and t.steps["4"]["captions"] == ["Wall"]
    assert any(x["text"] == "heatmap vegg" for x in t.thoughts)


def test_reset_by_created_hides_everything_already_in(journal_env):
    a, _ = close_trade(-30, pos="601")
    b, _ = close_trade(+30, pos="602")
    store.save(b.id, created_at=store.now_utc() + timedelta(minutes=5))  # lagt inn etter nullstillingen
    assert store.reset_before(store.now_utc() + timedelta(minutes=1), created=True) == 1
    assert store.get(a.id).jstate == "deleted" and store.get(b.id).jstate != "deleted"


def test_reset_keeps_imported_pdfs(journal_env):
    a, _ = close_trade(-30, pos="701")
    b, _ = close_trade(+30, pos="702")
    store.save(b.id, pdf_sha="x", pdf_name="case.pdf", ai_review={"disiplin": 5}, jstate="deleted")
    assert store.reset_before(store.now_utc() + timedelta(minutes=1), created=True, keep_pdf=True) == 1
    assert store.get(a.id).jstate == "deleted" and store.get(b.id).jstate == "done"
