"""Egen Telegram-bot kun for nyheter og bias (helt adskilt fra trading-boten).

Lag boten hos @BotFather og sett NEWS_TELEGRAM_BOT_TOKEN i Render.
Første som sender /start blir eier (eller sett NEWS_TELEGRAM_CHAT_ID).
Kommandoer: /bias, /nyheter, /hjelp.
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
        "/nyheter – siste vurderte nyheter\n\n"
        "Breaking-varsler og bias kl. 15:00 kommer automatisk.")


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


async def send(text: str, chat_id: str | None = None) -> None:
    chat = chat_id or owner_chat_id()
    if not (enabled() and chat):
        return
    await call("sendMessage", chat_id=chat, text=text[:4000], parse_mode="HTML", disable_web_page_preview=True)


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
        {"command": "nyheter", "description": "Siste vurderte nyheter"},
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
        await send(service.summary_text(), chat_id)
    elif cmd in ("/nyheter", "/news"):
        await send(service.news_text(), chat_id)
    else:
        await send(HELP, chat_id)
