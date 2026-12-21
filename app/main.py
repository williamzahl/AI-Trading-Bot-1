"""SMT-bot: webhook-mottaker for TradingView."""
import asyncio
import json
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import text

from app import config, ea_bridge, journal, nyodmon, registry, telegram_bot
from app.db import engine, init_db
from app.intel import newsbot, service as intel
from app.intel.web import router as intel_router
from app.signals import latest_signals, parse_text, save_signal

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("smt-bot")


@asynccontextmanager
async def lifespan(_: FastAPI):
    reg = registry.get()  # feil i strategies.yaml stopper oppstarten her
    log.info("Kontoer: %s | strategier: %s", ", ".join(reg.accounts),
             ", ".join(f"{s.id}->{s.account_id}" for s in reg.strategies.values()))
    for acc in reg.accounts.values():
        if not acc.ea_key():
            log.warning("Konto %s: %s er ikke satt i Render, EA-en kan ikke koble til", acc.id, acc.ea_key_env)
    init_db()
    from app import lifecycle
    lifecycle.apply_overrides()  # /new: ny konto satt fra Telegram
    lifecycle.repair_runs()
    lifecycle.repair_deposits()
    log.info("Database klar. IP-allowlist=%s", config.TV_IP_ALLOWLIST)
    try:
        await telegram_bot.setup_webhook()
    except Exception:  # Telegram-feil skal aldri stoppe mottakeren
        log.exception("Kunne ikke sette opp Telegram")
    try:
        await newsbot.setup_webhook()
    except Exception:
        log.exception("Kunne ikke sette opp nyhetsboten")
    summary = asyncio.create_task(telegram_bot.daily_summary_loop())
    watchdog = asyncio.create_task(ea_bridge.ea_watchdog_loop())
    intel_task = asyncio.create_task(intel.intel_loop())
    nyod_task = asyncio.create_task(nyodmon.monitor_loop())
    journal_task = asyncio.create_task(journal.loop())
    yield
    journal_task.cancel()
    nyod_task.cancel()
    summary.cancel()
    watchdog.cancel()
    intel_task.cancel()


app = FastAPI(title="SMT Bot", lifespan=lifespan)
app.include_router(intel_router)


def client_ip(request: Request) -> str | None:
    # Render staar bak en proxy; ekte avsender-IP er foerste i X-Forwarded-For.
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else None


def check_secret(value: str | None) -> None:
    # "+" i en URL blir til mellomrom; Render-noekler kan inneholde "+".
    if value:
        value = str(value).replace(" ", "+")
    if not config.WEBHOOK_SECRET or not value or not secrets.compare_digest(
        str(value), config.WEBHOOK_SECRET
    ):
        raise HTTPException(status_code=401, detail="Feil eller manglende secret")


@app.get("/")
def root():
    return {"service": "smt-bot", "status": "ok"}


@app.get("/health")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@app.post("/webhook/tradingview")
async def tradingview_webhook(request: Request, background: BackgroundTasks):
    ip = client_ip(request)
    if config.TV_IP_ALLOWLIST and ip not in config.TRADINGVIEW_IPS:
        log.warning("Avvist IP %s", ip)
        raise HTTPException(status_code=403, detail="IP ikke tillatt")

    body = await request.body()
    params = request.query_params
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        # Ren tekst, f.eks. fra eksisterende alert()-kall i egne indikatorer.
        # Da maa noekkelen ligge i URL-en: ...?key=SECRET&indicator=SMT-5M
        text_msg = body.decode("utf-8", errors="replace").strip()
        data = parse_text(text_msg)

    # URL-parametre fyller inn det meldingen mangler (indicator, instrument, ...)
    for k in ("indicator", "instrument", "timeframe", "signal"):
        if params.get(k) and not data.get(k):
            data[k] = params[k]

    check_secret(data.get("secret") or params.get("key"))
    sig = save_signal(data, ip, params.get("strategy"))
    background.add_task(telegram_bot.notify_signal, sig.id)
    log.info("SIGNAL #%s [%s] %s %s %s %s @ %s", sig.id, sig.strategy_id or "?", sig.instrument,
             sig.indicator, sig.signal, sig.event or "", sig.price)
    return {"ok": True, "id": sig.id, "strategy": sig.strategy_id, "status": sig.status}


@app.get("/signals")
def signals(key: str = Query(...), limit: int = Query(20, ge=1, le=200)):
    check_secret(key)
    return latest_signals(limit)


@app.get("/accounts")
def accounts(key: str = Query(...)):
    """Kontoer, strategier og risikostatus som JSON (feilsoeking)."""
    check_secret(key)
    from app import guards
    reg = registry.get()
    out = []
    for acc in reg.accounts.values():
        st = guards.get_state(acc.id)
        lv = guards.levels(acc, st)
        out.append({
            "id": acc.id, "name": acc.name, "login": acc.login, "ea_key_satt": bool(acc.ea_key()),
            "ea_sist_sett_sek": guards.ea_age_seconds(st), "balance": st.balance if st else None,
            "equity": lv.equity, "dag_pnl": lv.day_pnl, "dagstap_pct": round(lv.day_loss_pct, 3),
            "totaltap_pct": round(lv.total_loss_pct, 3), "blokkert": guards.account_block(acc),
            "strategier": [{"id": s.id, "name": s.name, "magic": s.magic,
                            "blokkert": guards.strategy_block(s, acc)} for s in reg.strategies_for(acc.id)],
        })
    return out


@app.post(telegram_bot.WEBHOOK_PATH)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    if not telegram_bot.enabled() or not x_telegram_bot_api_secret_token or not secrets.compare_digest(
        x_telegram_bot_api_secret_token, telegram_bot.webhook_secret()
    ):
        raise HTTPException(status_code=401)
    update = await request.json()
    try:
        await telegram_bot.handle_update(update)
    except Exception:
        log.exception("Feil ved behandling av Telegram-oppdatering")
    return {"ok": True}


@app.post(newsbot.WEBHOOK_PATH)
async def news_telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    if not newsbot.enabled() or not x_telegram_bot_api_secret_token or not secrets.compare_digest(
        x_telegram_bot_api_secret_token, newsbot.webhook_secret()
    ):
        raise HTTPException(status_code=401)
    try:
        await newsbot.handle_update(await request.json())
    except Exception:
        log.exception("Feil i nyhetsboten")
    return {"ok": True}


@app.get("/telegram/status")
async def telegram_status(key: str = Query(...)):
    """Feilsoeking: viser om Telegram er satt opp riktig (uten aa vise token)."""
    check_secret(key)
    info: dict = {
        "token_satt": telegram_bot.enabled(),
        "public_url": config.PUBLIC_URL or None,
        "forventet_webhook": (config.PUBLIC_URL + telegram_bot.WEBHOOK_PATH) if config.PUBLIC_URL else None,
        "eier_chat_id": telegram_bot.owner_chat_id(),
    }
    if telegram_bot.enabled():
        me = await telegram_bot.call("getMe")
        info["bot"] = (me.get("result") or {}).get("username") or me.get("description")
        wh = await telegram_bot.call("getWebhookInfo")
        r = wh.get("result") or {}
        info["telegram_webhook"] = {
            "url": r.get("url"),
            "ventende_meldinger": r.get("pending_update_count"),
            "siste_feil": r.get("last_error_message"),
        }
    return info


@app.get("/telegram/reset")
async def telegram_reset(key: str = Query(...)):
    """Setter Telegram-webhooken paa nytt."""
    check_secret(key)
    await telegram_bot.setup_webhook()
    return await telegram_status(key)


def ea_account(key: str | None):
    """EA-noekkelen avgjoer hvilken konto EA-en tilhoerer."""
    acc = registry.get().account_for_key(key)
    if not acc:
        raise HTTPException(status_code=401, detail="Feil EA-noekkel")
    return acc


@app.get("/mt5/next", response_class=PlainTextResponse)
async def mt5_next(key: str = Query(...), account: str = Query(""), algo: str = Query(""),
                   vps: str = Query(""), balance: str = Query(""), equity: str = Query(""),
                   pos: str = Query(""), ver: str = Query("")):
    """EA-en henter neste ordre for sin konto og melder balanse/equity/posisjoner."""
    acc = ea_account(key)
    return await ea_bridge.next_order(acc, login=account, algo=algo, vps=vps, balance=balance,
                                      equity=equity, positions=pos, version=ver)


@app.post("/mt5/result", response_class=PlainTextResponse)
async def mt5_result(key: str = Query(...), id: int = Query(...), ok: int = Query(0),
                     ticket: str = Query(""), price: str = Query(""), sl: str = Query(""),
                     tp: str = Query(""), msg: str = Query(""), lot: str = Query(""),
                     risk: str = Query("")):
    """EA-en melder resultatet av en ordre her."""
    acc = ea_account(key)
    await ea_bridge.record_result(acc, id, bool(ok), ticket, price, sl, tp, msg[:300], lot, risk)
    return "OK"


@app.post("/mt5/closed", response_class=PlainTextResponse)
async def mt5_closed(key: str = Query(...), id: str = Query(""), price: str = Query(""),
                     profit: str = Query(""), reason: str = Query(""), position: str = Query("")):
    """EA-en melder at en trade er lukket (TP/SL/manuelt)."""
    acc = ea_account(key)
    sig_id = int(id) if id.isdigit() else None
    await ea_bridge.record_close(acc, sig_id, price, profit, reason, position)
    return "OK"


@app.post("/mt5/modified", response_class=PlainTextResponse)
async def mt5_modified(key: str = Query(...), strategy: str = Query(""), position: str = Query(""),
                       sl: str = Query(""), tp: str = Query(""), old_sl: str = Query(""), old_tp: str = Query("")):
    """EA-en melder at SL/TP ble flyttet manuelt i MT5."""
    acc = ea_account(key)
    await ea_bridge.record_modified(acc, strategy=strategy, position=position, sl=sl, tp=tp,
                                    old_sl=old_sl, old_tp=old_tp)
    return "OK"


# ---------------- frittstaaende EA-er (handler selv, melder hit) ----------------

@app.get("/mt5/heartbeat", response_class=PlainTextResponse)
async def mt5_heartbeat(key: str = Query(...), strategy: str = Query(""), account: str = Query(""),
                        algo: str = Query(""), vps: str = Query(""), balance: str = Query(""),
                        equity: str = Query(""), pos: str = Query(""), ver: str = Query(""),
                        conn: str = Query(""), mgmt: str = Query(""), abc: str = Query(""),
                        nb: str = Query("")):
    """Status fra en EA som handler selv. Svar: NONE, cmd=close_all;reason=.. eller block=<grunn>,
    pluss ";bias=..;only=long|short" paa kontoer med nyhets-BIAS-filter."""
    acc = ea_account(key)
    return await ea_bridge.heartbeat(acc, strategy=strategy, login=account, algo=algo, vps=vps,
                                     balance=balance, equity=equity, positions=pos, version=ver, conn=conn,
                                     mgmt=mgmt, abc=abc, nb=nb)


@app.post("/mt5/bye", response_class=PlainTextResponse)
async def mt5_bye(key: str = Query(...), strategy: str = Query(""), reason: str = Query("")):
    """EA-en stopper (OnDeinit). reason = MQL5 deinit-kode."""
    acc = ea_account(key)
    await ea_bridge.record_bye(acc, strategy=strategy, reason=reason)
    return "OK"


@app.post("/mt5/opened", response_class=PlainTextResponse)
async def mt5_opened(request: Request, key: str = Query(...), strategy: str = Query(...),
                     symbol: str = Query(""), side: str = Query(""), position: str = Query(""),
                     price: str = Query(""), sl: str = Query(""), tp: str = Query(""), lot: str = Query(""),
                     risk: str = Query("")):
    """EA-en har aapnet en handel selv. Ekstra felt (strength, level, sweeper, bar_time) lagres i raw."""
    acc = ea_account(key)
    known = {"key", "strategy", "symbol", "side", "position", "price", "sl", "tp", "lot", "risk"}
    extra = {k: v[:64] for k, v in request.query_params.items() if k not in known}
    sig_id = await ea_bridge.record_opened(acc, strategy=strategy, symbol=symbol, side=side, position=position,
                                           price=price, sl=sl, tp=tp, lot=lot, risk=risk, extra=extra)
    return f"id={sig_id}" if sig_id else "IGNORED"


@app.post("/mt5/event", response_class=PlainTextResponse)
async def mt5_event(key: str = Query(...), strategy: str = Query(""), text: str = Query(...)):
    """Infomelding fra EA-en til Telegram."""
    acc = ea_account(key)
    await ea_bridge.record_event(acc, strategy=strategy, text=text[:800])
    return "OK"


# ---------------- trade-journal (mt5/WZ_TradeJournal.mq5) ----------------

@app.post("/mt5/journal")
async def mt5_journal(request: Request, key: str = Query(""),
                      x_journal_key: str | None = Header(default=None)):
    """Hver åpnet og lukket posisjon fra WZ_TradeJournal.mq5 (JSON). Nøkkel: JOURNAL_KEY eller en EA-nøkkel."""
    ok = journal.check_key(x_journal_key or key)
    if not ok:
        raise HTTPException(status_code=401, detail="Feil journal-noekkel")
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError
        trade, newly_closed = journal.ingest(data, ok if ok is not True else None)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e) or "Ugyldig JSON")
    log.info("JOURNAL %s %s pos %s %s %s P/L %s", data.get("event"), trade.login, trade.position_id,
             trade.symbol, trade.side, trade.profit)
    if newly_closed:
        journal.schedule_alert(trade.id)
    return {"ok": True, "id": trade.id, "status": trade.status, "journal": trade.journal_status}
