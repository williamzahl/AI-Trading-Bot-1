"""WZ Trade Journal: egen Render-tjeneste. Krasjer den, påvirker det ikke SMT-boten eller EA-ene."""
import asyncio
import io
import logging
import os
import secrets
import zipfile
from urllib.parse import parse_qsl

from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from sqlalchemy import text

from jbot import bot, loop, store
from jbot.db import cas_setting, engine, get_setting, init_db
from jbot.web import router as web_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("journal")
# httpx logger hele URL-en, og Telegram-URL-er inneholder bot-tokenet: ikke logg dem
logging.getLogger("httpx").setLevel(logging.WARNING)


RESET_KEY = "jr_reset_2026_12_26"
# William 26.12 06:46: «reset trade journal» (en uke pause, ny plan) -> alt som ble lagt inn før dette skjules
RESET_FROM = datetime(2026, 12, 26, 6, 47, tzinfo=store.OSLO)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    # Nullstilling, kjøres én gang: alt som ble lagt inn før RESET_FROM skjules, unntatt importerte PDF-er.
    if get_setting(RESET_KEY) is None and cas_setting(RESET_KEY, None, "1"):
        n = store.reset_before(RESET_FROM, created=True, keep_pdf=True)
        log.info("Journal nullstilt: %s eldre trades skjult", n)
    try:
        await bot.setup_webhook()
    except Exception:  # Telegram-feil skal ikke stoppe mottaket fra MT5
        log.exception("Kunne ikke sette opp journalboten")
    task = asyncio.create_task(loop.journal_loop())
    yield
    task.cancel()


app = FastAPI(title="WZ Trade Journal", lifespan=lifespan)
router = app
app.include_router(web_router)


@app.get("/")
def root():
    return RedirectResponse("/app", status_code=303)


@app.get("/health")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


def journal_key() -> str:
    return os.getenv("JOURNAL_KEY", "").strip()


def check_key(value: str | None) -> None:
    if value:
        value = str(value).replace(" ", "+")
    if not journal_key() or not value or not secrets.compare_digest(str(value), journal_key()):
        raise HTTPException(status_code=401, detail="Feil eller manglende JOURNAL_KEY")


@router.post("/journal/mt5", response_class=PlainTextResponse)
async def journal_mt5(request: Request, background: BackgroundTasks):
    """Trade_Journal.mq5 sender hver deal hit (form-body eller query). Svar OK / DUP / ERR."""
    body = (await request.body()).decode("utf-8", errors="replace")
    p = dict(request.query_params)
    p.update(dict(parse_qsl(body, keep_blank_values=True)))
    check_key(p.get("key"))
    t, just_closed = store.ingest_deal(p)
    if not t:
        return "ERR"
    if store.just_opened(t, p, just_closed):
        log.info("JOURNAL #%s åpnet %s %s", t.id, t.symbol, t.side)
        background.add_task(bot.notify_opened, t.id)
    if just_closed:
        log.info("JOURNAL #%s lukket %s %s %s", t.id, t.symbol, t.side, t.pnl)
        background.add_task(bot.notify_closed, t.id)
    return "OK"


@router.post(bot.WEBHOOK_PATH)
async def journal_telegram_webhook(request: Request,
                                   x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    if not bot.enabled() or not x_telegram_bot_api_secret_token or not secrets.compare_digest(
            x_telegram_bot_api_secret_token, bot.webhook_secret()):
        raise HTTPException(status_code=401)
    try:
        await bot.handle_update(await request.json())
    except Exception:
        log.exception("Feil i journalboten")
    return {"ok": True}


@router.get("/journal/export.zip")
def journal_export(key: str = Query(...), month: str = Query("")):
    """Alle journal-PDF-er som zip, én mappe per måned (2026-12/...). ?month=2026-12 for én måned."""
    check_key(key)
    months = [month] if month else store.pdf_months()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for m in months:
            for t in store.pdfs_for_month(m):
                got = store.pdf_bytes(t.id)
                if got:
                    z.writestr(f"{m}/{got[0]}", got[1])
    name = f"trade-journal-{month or 'alle'}.zip"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/journal/pdf")
async def journal_pdf(request: Request, x_journal_key: str | None = Header(None), key: str | None = Query(None),
                      x_filename: str | None = Header(None)):
    """PDF fra mappen på PC-en (sync-skriptet): les traden med Claude og legg den inn i journalen."""
    check_key(x_journal_key or key)
    data = await request.body()
    if len(data) > 40 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF-en er for stor (maks 40 MB)")
    from jbot import importer
    from urllib.parse import unquote
    tid, status = await importer.import_pdf(data, unquote(x_filename or ""))
    if status in ("matched", "created"):
        await bot.notify_import(tid, status)
    code = {"not_pdf": 400, "no_ai": 503, "failed": 422}.get(status, 200)
    from fastapi.responses import JSONResponse
    from jbot import ai
    body = {"status": status, "trade": tid}
    if status == "failed":
        body["error"] = ai.last_error or "ukjent feil"
    return JSONResponse(body, status_code=code)


@router.get("/journal/reset")
async def journal_reset(key: str = Query(...)):
    """Setter Telegram-webhooken for journalboten på nytt og viser status."""
    check_key(key)
    await bot.setup_webhook()
    info = {"token_satt": bot.enabled(), "eier_chat_id": bot.owner_chat_id()}
    if bot.enabled():
        wh = (await bot.call("getWebhookInfo")).get("result") or {}
        info["webhook"] = wh.get("url")
        info["siste_feil"] = wh.get("last_error_message")
    return info
