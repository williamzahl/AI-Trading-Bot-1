"""Bakgrunnsløkke: prøver lukkevarsler på nytt. Påminnelser, 22:00-liste og søndagsrapport bare med
JOURNAL_REMINDERS=1."""
import asyncio
import logging

from jbot.db import cas_setting, get_setting
from jbot.config import reminders_on, weekend
from jbot import bot, reports, store

log = logging.getLogger("journal")
EVENING = (22, 0)       # norsk tid: liste over trades uten journal (man-fre)
WEEKLY = (6, 18, 0)     # søndag 18:00 norsk tid: ukesrapport


def _once(key: str) -> bool:
    """Bare én prosess (og bare én gang) sender en planlagt melding."""
    return get_setting(key) is None and cas_setting(key, None, "1")


async def tick(now=None) -> None:
    if not (bot.enabled() and bot.owner_chat_id()):
        return
    now = now or store.now_utc()
    for t in store.unnotified():  # varselet feilet (f.eks. Telegram nede): prøv igjen
        await bot.notify_closed(t.id)
    if not reminders_on():
        return

    if not weekend(now):
        for t in store.missing():
            if t.notified and bot.reminder_due(t, now) and store.claim_reminder(t.id, t.reminders, now):
                await bot.remind(t)

    local = now.astimezone(store.OSLO)
    if local.weekday() < 5 and (local.hour, local.minute) >= EVENING and _once(f"jr_evening_{local.date()}"):
        if store.missing():
            text, buttons = reports.missing_text(evening=True)
            await bot.send(text, buttons)
    if (local.weekday(), local.hour, local.minute) >= WEEKLY and local.weekday() == 6 \
            and _once(f"jr_weekly_{local.date()}"):
        await bot.send(reports.weekly_text(now), silent=True)


async def journal_loop() -> None:
    while True:
        try:
            await tick()
        except Exception:
            log.exception("Journal-løkka feilet")
        await asyncio.sleep(60)
