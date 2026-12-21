"""Trade-journal: MT5 -> /mt5/journal -> Telegram-knapper, påminnelser og rapporter."""
import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import journal, main, registry, telegram_bot
from app.db import SessionLocal
from app.models import JournalEntry, JournalTrade, Setting

OSLO = ZoneInfo("Europe/Oslo")
CALLS: list[tuple[str, dict]] = []


async def fake_call(method, **payload):
    CALLS.append((method, payload))
    return {"ok": True, "result": {"message_id": 1000 + len(CALLS)}}


def oslo(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=OSLO).astimezone(timezone.utc)


MON_15 = oslo(2026, 12, 14, 15, 30)   # mandag 15:30
SAT_12 = oslo(2026, 12, 19, 12, 0)    # lørdag


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(telegram_bot, "call", fake_call)
    monkeypatch.setattr(telegram_bot, "setup_webhook", lambda: asyncio.sleep(0))
    monkeypatch.setattr(journal, "schedule_alert", lambda tid: None)  # testene styrer tiden selv
    monkeypatch.setenv("JOURNAL_KEY", "jkey")
    registry.set_registry(registry.load())
    CALLS.clear()
    with TestClient(main.app) as c:
        with SessionLocal() as s:
            s.query(JournalTrade).delete()
            s.query(JournalEntry).delete()
            s.query(Setting).filter(Setting.key.like("journal%")).delete()
            s.commit()
        CALLS.clear()
        yield c


def payload(event="close", pos="111", profit=-120.0, magic=0, when=MON_15, **kw):
    d = {"event": event, "login": "1515466555", "server": "FTMO-Demo", "position": pos, "symbol": "US100.cash",
         "side": "SELL", "volume": 2.0, "entry": 21000.5, "sl": 21030, "tp": 20950, "magic": magic,
         "open_time": int((when - timedelta(minutes=14)).timestamp()), "comment": ""}
    if event == "close":
        d.update(exit=20980.0, profit=profit, commission=-4.0, swap=0, reason="SL",
                 close_time=int(when.timestamp()))
    d.update(kw)
    return d


def post(c, data, key="jkey"):
    return c.post("/mt5/journal", json=data, headers={"X-Journal-Key": key})


def sent(method="sendMessage"):
    return [p for m, p in CALLS if m == method]


def run(coro):
    return asyncio.run(coro)


def trade(pos="111") -> JournalTrade:
    with SessionLocal() as s:
        return s.query(JournalTrade).filter_by(position_id=pos).one()


def entry(tid) -> JournalEntry:
    with SessionLocal() as s:
        return s.get(JournalEntry, tid)


def tap(tid, action, chat="42"):
    cq = {"id": "cq", "data": f"jr:{tid}:{action}", "message": {"message_id": 5, "chat": {"id": chat}}}
    run(telegram_bot.handle_update({"callback_query": cq}))


def buttons(p) -> list[str]:
    return [b["callback_data"] for row in (p.get("reply_markup") or {}).get("inline_keyboard", []) for b in row]


# ---------- fase 1: mottak og lagring ----------

def test_wrong_key_is_rejected(setup):
    assert post(setup, payload(), key="feil").status_code == 401
    assert post(setup, payload(), key="").status_code == 401


def test_open_then_close_is_one_trade_with_net_pl_and_account(setup):
    c = setup
    r = post(c, payload("open"))
    assert r.status_code == 200 and r.json()["status"] == "open"
    r = post(c, payload("close"))
    assert r.json()["status"] == "closed" and r.json()["journal"] == "pending"
    t = trade()
    assert t.profit == -124.0  # -120 + provisjon -4
    assert t.source == "MANUAL" and t.side == "SELL" and t.volume == 2.0 and t.sl == 21030
    assert t.account_id == "ftmo1"  # login 1515466555 i strategies.yaml
    with SessionLocal() as s:
        assert s.query(JournalTrade).count() == 1


def test_duplicate_close_does_not_reopen_or_realert(setup):
    c = setup
    post(c, payload())
    with SessionLocal() as s:
        s.query(JournalTrade).update({"journal_status": "done"})
        s.commit()
    r = post(c, payload())
    assert r.json()["journal"] == "done"


def test_ea_key_works_and_magic_marks_ea_with_strategy_name(setup):
    post(setup, payload(magic=26113001), key="ftmo-key")
    t = trade()
    assert t.source == "EA" and t.strategy_name and t.account_id == "ftmo1"


def test_bad_json_is_400(setup):
    assert post(setup, {"event": "x"}).status_code == 400


# ---------- fase 2: varsel og knapper ----------

def test_close_alert_has_card_and_plan_buttons_loser_cannot_skip(setup):
    post(setup, payload())
    t = trade()
    assert run(journal.alert_closed(t.id, MON_15)) is True
    msg = sent()[-1]
    assert "TAP · Trade J" in msg["text"] and "-124.00 $" in msg["text"] and "Manuell" in msg["text"]
    assert f"jr:{t.id}:p:1" in buttons(msg) and f"jr:{t.id}:skip" not in buttons(msg)
    assert run(journal.alert_closed(t.id, MON_15)) is False  # bare ett første varsel


def test_winner_can_be_skipped_loser_cannot(setup):
    post(setup, payload(pos="1", profit=200))
    post(setup, payload(pos="2", profit=-50))
    w, l = trade("1"), trade("2")
    tap(l.id, "skip")
    assert trade("2").journal_status == "pending"
    assert any(m == "answerCallbackQuery" and p.get("show_alert") for m, p in CALLS)
    tap(w.id, "skip")
    assert trade("1").journal_status == "skipped"


def test_full_button_flow_then_note_voice_and_photo(setup):
    post(setup, payload())
    t = trade()
    tap(t.id, "p:0")
    tap(t.id, "s:0")
    tap(t.id, "e:revenge")
    assert trade().journal_status == "pending"
    tap(t.id, "g:2")
    assert trade().journal_status == "done"
    e = entry(t.id)
    assert e.followed_plan is False and e.setup == "SMT" and e.emotion == "revenge" and e.grade == 2
    last_edit = [p for m, p in CALLS if m == "editMessageText"][-1]
    assert "Journalført" in last_edit["text"] and "Hevn" in last_edit["text"]
    # notat rett etterpå (uten å svare på meldingen)
    run(telegram_bot.handle_update({"message": {"message_id": 9, "chat": {"id": 42}, "text": "Gikk inn for tidlig"}}))
    run(telegram_bot.handle_update({"message": {"message_id": 10, "chat": {"id": 42}, "voice": {"file_id": "V1"}}}))
    run(telegram_bot.handle_update({"message": {"message_id": 11, "chat": {"id": 42},
                                                "photo": [{"file_id": "small"}, {"file_id": "P1"}]}}))
    e = entry(t.id)
    assert e.note == "Gikk inn for tidlig" and e.voice_file_ids == ["V1"] and e.photo_file_ids == ["P1"]


def test_note_by_reply_to_older_journal_message(setup):
    post(setup, payload(pos="1"))
    post(setup, payload(pos="2"))
    t1 = trade("1")
    msg = {"message_id": 9, "chat": {"id": 42}, "text": "Hevn etter forrige tap",
           "reply_to_message": {"text": f"🔴 TAP · Trade J{t1.id}\n..."}}
    run(telegram_bot.handle_update({"message": msg}))
    assert entry(t1.id).note == "Hevn etter forrige tap"


def test_random_text_without_target_is_ignored(setup):
    run(telegram_bot.handle_update({"message": {"message_id": 9, "chat": {"id": 42}, "text": "hei"}}))
    assert not sent()


def test_stranger_cannot_tap(setup):
    post(setup, payload())
    t = trade()
    tap(t.id, "p:1", chat="999")
    assert entry(t.id).followed_plan is None


# ---------- fase 3: påminnelser, helg, tapere ----------

def test_weekend_no_alert_until_monday(setup):
    post(setup, payload(when=SAT_12))
    t = trade()
    assert run(journal.alert_closed(t.id, SAT_12)) is False
    assert run(journal.run_reminders(SAT_12 + timedelta(hours=5))) == 0
    assert not sent()
    monday = oslo(2026, 12, 21, 8, 0)
    assert run(journal.run_reminders(monday)) == 1
    assert "Trade J" in sent()[-1]["text"]


def test_quiet_hours(setup):
    assert journal.quiet_hours(oslo(2026, 12, 14, 23, 30)) and journal.quiet_hours(oslo(2026, 12, 15, 6, 59))
    assert not journal.quiet_hours(oslo(2026, 12, 14, 22, 0))


def test_reminders_15m_1h_then_only_losers_keep_going(setup):
    post(setup, payload(pos="L", profit=-80))
    post(setup, payload(pos="W", profit=90))
    for p in ("L", "W"):
        run(journal.alert_closed(trade(p).id, MON_15))
    CALLS.clear()
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=10))) == 0
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=15))) == 2
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=40))) == 0
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=60))) == 2
    # etter 1 time: bare taperen, hvert 2. time
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=170))) == 0
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=180))) == 1
    assert "Taperen er fortsatt ikke journalført" in sent()[-1]["text"]
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=300))) == 1
    # journalført = ingen flere
    t = trade("L")
    for a in ("p:1", "s:1", "e:calm", "g:4"):
        tap(t.id, a)
    assert run(journal.run_reminders(MON_15 + timedelta(minutes=500))) == 0


def test_22_list_once_on_weekdays_and_not_when_nothing_missing(setup):
    post(setup, payload())
    run(journal.alert_closed(trade().id, MON_15))
    CALLS.clear()
    run(journal.tick(oslo(2026, 12, 14, 21, 59)))
    assert not any("mangler journal" in p["text"] for p in sent())
    run(journal.tick(oslo(2026, 12, 14, 22, 0)))
    run(journal.tick(oslo(2026, 12, 14, 22, 1)))
    lists = [p for p in sent() if "mangler journal" in p["text"]]
    assert len(lists) == 1 and "Tapere kan ikke hoppes over" in lists[0]["text"]


# ---------- fase 4: /journal og ukesrapport ----------

def _journal(pos, profit, plan, setup_i, emo, grade, when, note=None):
    post_c = pytest.current_client
    post(post_c, payload(pos=pos, profit=profit, when=when))
    t = trade(pos)
    for a in (f"p:{plan}", f"s:{setup_i}", f"e:{emo}", f"g:{grade}"):
        tap(t.id, a)
    if note:
        with SessionLocal() as s:
            s.get(JournalEntry, t.id).note = note
            s.commit()
    return t


def test_journal_today_and_weekly_report(setup, monkeypatch):
    pytest.current_client = setup
    now = oslo(2026, 12, 20, 18, 0)  # søndag
    _journal("1", 300, 1, 0, "calm", 5, oslo(2026, 12, 14, 15, 0))
    _journal("2", -200, 0, 1, "revenge", 1, oslo(2026, 12, 15, 16, 0), note="Hevn etter SL")
    _journal("3", 150, 1, 0, "calm", 4, oslo(2026, 12, 16, 15, 30))
    _journal("4", -60, 1, 0, "fear", 3, oslo(2026, 12, 17, 15, 30))
    post(setup, payload(pos="5", profit=-500, when=oslo(2026, 12, 18, 17, 0)))  # ikke journalført
    text = journal.weekly_text(now)
    assert "5 trades" in text and "Journalført: 4/5" in text
    assert "✅ Ja: 3 trades · vinn-rate 67 %" in text
    assert "❌ Nei: 1 trades · vinn-rate 0 %" in text
    assert "Hevn: 1 · 0 % · -204.00 $" in text
    assert "Verste trades" in text and "Hevn etter SL" in text and "ikke journalført" in text
    worst = text.split("Verste trades", 1)[1]
    assert worst.index("-504.00") < worst.index("-204.00") < worst.index("-64.00")  # verste først

    today, kb = journal.today_text(oslo(2026, 12, 15, 20, 0))
    assert "J" in today and "Hevn" in today and kb is None

    CALLS.clear()
    run(journal.tick(now))
    run(journal.tick(now + timedelta(minutes=5)))
    assert len([p for p in sent() if "UKESRAPPORT" in p["text"]]) == 1


def test_journal_command(setup):
    post(setup, payload(when=datetime.now(timezone.utc)))
    run(telegram_bot.handle_update({"message": {"message_id": 1, "chat": {"id": 42}, "text": "/journal"}}))
    assert "Journal" in sent()[-1]["text"] and "jr:" in str(sent()[-1].get("reply_markup"))
    run(telegram_bot.handle_update({"message": {"message_id": 2, "chat": {"id": 42}, "text": "/journal uke"}}))
    assert "UKESRAPPORT" in sent()[-1]["text"]
    run(telegram_bot.handle_update({"message": {"message_id": 3, "chat": {"id": 42}, "text": f"/journal J{trade().id}"}}))
    assert f"Trade J{trade().id}" in sent()[-1]["text"]
