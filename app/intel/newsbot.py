"""Egen Telegram-bot kun for nyheter og bias (helt adskilt fra trading-boten).

Lag boten hos @BotFather og sett NEWS_TELEGRAM_BOT_TOKEN i Render.
Første som sender /start blir eier (eller sett NEWS_TELEGRAM_CHAT_ID).
Kommandoer: /bias, /biasstats, /nyheter, /hjelp.
"""
import hashlib
import logging
import os

import httpx

from app import config
from app.db import get_setting, set_setting

log = logging.getLogger("smt-bot")
API = "https://api.telegram.org/bot{token}/{method}"
WEBHOOK_PATH = "/telegram/news/webhook"
OWNER_KEY = "news_owner_chat_id"
HELP = ("📰 Nyhetsbot for NAS100 og US500\n\n"
        "/bias – bias for 1 dag og 1 uke, viktigste nyheter og hva som kommer i dag\n"
        "/confirm – Haiku dobbeltsjekker siste /bias mot ferske data\n"
        "/nyheter – siste nyheter med middels/høy viktighet\n"
        "/biasstats – hjelper BIAS-filteret? R med/mot/nøytral, terskler og vekter\n"
        "/biastreff [dager] – hvilke deler og kilder treffer markedet, og konto 3 mot 1 og 2\n\n"
        "Varsel med lyd KUN for superviktige hendelser (maks 6 per dag):\n"
        "• ny uttalelse fra Trump, Musk, Powell/Fed, Dimon, finans-/handelsminister eller Jensen Huang som kan flytte NQ/ES ≈0,5 %\n"
        "• CPI, NFP eller FOMC klart over/under forventet\n"
        "• handels-BIAS snur på grunn av en slik nyhet\n"
        "Alt annet er stille. Låst bias (09:00 NY) ser du med /bias.\n"
        "/biasstats og /biastreff kommer også av seg selv fredag kveld, uten lyd.")


def token() -> str:
    return os.getenv("NEWS_TELEGRAM_BOT_TOKEN", "").strip()


def enabled() -> bool:
    return bool(token())


def webhook_secret() -> str:
    return hashlib.sha256(("news:" + config.WEBHOOK_SECRET).encode()).hexdigest()


def owner_chat_id() -> str | None:
    return os.getenv("NEWS_TELEGRAM_CHAT_ID", "").strip() or get_setting(OWNER_KEY)


async def call(method: str, **payload) -> dict:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(API.format(token=token(), method=method), json=payload)
    data = r.json()
    if not data.get("ok"):
        log.warning("Nyhetsbot %s feilet: %s", method, data.get("description"))
    return data


def split(text: str, limit: int = 3900) -> list[str]:
    """Deler lange meldinger på avsnitt (aldri midt i en HTML-tagg) under Telegram-grensen."""
    out, cur = [], ""
    for para in text.split("\n\n"):
        while len(para) > limit:  # ett avsnitt alene er for langt: del på linjer
            cut = para.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            out.append(para[:cut])
            para = para[cut:].lstrip("\n")
        if cur and len(cur) + 2 + len(para) > limit:
            out.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        out.append(cur)
    return out


async def send(text: str, chat_id: str | None = None, silent: bool = False) -> None:
    chat = chat_id or owner_chat_id()
    if not (enabled() and chat):
        return
    for part in split(text):
        await call("sendMessage", chat_id=chat, text=part, parse_mode="HTML", disable_web_page_preview=True,
                   disable_notification=silent)


async def setup_webhook() -> None:
    if not enabled():
        log.info("Nyhetsbot ikke konfigurert (NEWS_TELEGRAM_BOT_TOKEN mangler)")
        return
    if not config.PUBLIC_URL:
        log.warning("PUBLIC_URL mangler; kan ikke sette webhook for nyhetsboten")
        return
    res = await call("setWebhook", url=config.PUBLIC_URL + WEBHOOK_PATH, secret_token=webhook_secret(),
                     allowed_updates=["message"])
    log.info("Nyhetsbot-webhook satt: %s", res.get("ok"))
    await call("setMyCommands", commands=[
        {"command": "bias", "description": "Bias 1 dag og 1 uke + viktigste nyheter"},
        {"command": "confirm", "description": "Haiku dobbeltsjekker siste /bias"},
        {"command": "biasstats", "description": "Hjelper BIAS-filteret? (R med/mot)"},
        {"command": "biastreff", "description": "Hvilke deler og kilder treffer best"},
        {"command": "nyheter", "description": "Siste nyheter (middels/høy)"},
        {"command": "hjelp", "description": "Hjelp"}])


async def handle_update(update: dict) -> None:
    from app.intel import service

    msg = update.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    parts = (msg.get("text") or "").strip().split()
    cmd = parts[0].split("@")[0].lower() if parts else ""
    owner = owner_chat_id()

    if cmd == "/start":
        if not owner:
            set_setting(OWNER_KEY, chat_id)
            await send("✅ Du er registrert som eier av nyhetsboten.\n\n" + HELP, chat_id)
        elif owner == chat_id:
            await send(HELP, chat_id)
        else:
            await send("Ingen tilgang.", chat_id)
        return
    if owner != chat_id:
        return
    if cmd == "/bias":
        text = service.summary_text()
        service.set_blob("last_bias", {"text": text, "at": service.datetime.now(service.UTC).isoformat()})
        await send(text, chat_id)
    elif cmd == "/confirm":
        await send("🔎 Haiku dobbeltsjekker siste /bias …", chat_id, silent=True)
        await send(await service.confirm_text(), chat_id)
    elif cmd == "/biasstats":
        from app.intel import biasstats
        days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        await send(biasstats.report_text(days=days), chat_id)
    elif cmd == "/biastreff":
        from app.intel import biaseval
        days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 30
        await send(biaseval.report_text(days=max(1, min(days, 3650))), chat_id)
    elif cmd in ("/nyheter", "/news"):
        await send(service.news_text(), chat_id)
    else:
        await send(HELP, chat_id)
