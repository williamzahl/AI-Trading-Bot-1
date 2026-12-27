"""Bro mellom Render og EA-ene i MT5 (én EA per konto/terminal).

EA-en spoer GET /mt5/next hvert par sekund med sin egen noekkel. Noekkelen
avgjoer hvilken konto den er, og EA-en faar bare ordre for den kontoen.
Hver spoerring melder ogsaa balanse, equity og antall aapne posisjoner, som
risikovaktene bruker. Svar:
- "NONE"                                ingenting aa gjoere
- "cmd=close_all;reason=..."            lukk alle posisjoner (risikovakt / /lukk)
- "id=..;symbol=..;side=..;magic=..;.." ny ordre
"""
import json
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app import config, guards, lifecycle, market, newsbias, registry, rounds, telegram_bot
from app.db import SessionLocal, cas_setting, get_setting, set_setting, update_setting
from app.executor import Skip, check_all, tag
from app.models import EAState, Signal
from app.registry import Account

log = logging.getLogger("smt-bot")


async def _tell(text: str, reply_to: int | None = None, html_mode: bool = False, kind: str = "") -> dict | None:
    """Send til Telegram. kind = varseltype (se telegram_bot.NOTIFY); av i /varsler -> sendes ikke."""
    chat = telegram_bot.owner_chat_id()
    if not (telegram_bot.enabled() and chat) or not telegram_bot.wants(kind):
        return None
    extra = {"reply_to_message_id": reply_to} if reply_to else {}
    if html_mode:
        extra["parse_mode"] = "HTML"
    return await telegram_bot.call("sendMessage", chat_id=chat, text=text, **extra)


def _e(v) -> str:
    return html.escape(str(v))


def trade_head(strat, acc: Account) -> str:
    """«1️⃣ SMT-EMA-1 · [FTMO 50k]» (nummeret er kontoens plass i /status)."""
    accs = list(registry.get().accounts)
    n = accs.index(acc.id) + 1 if acc.id in accs else 0
    num = telegram_bot.NUM[n - 1] if 0 < n <= len(telegram_bot.NUM) else ""
    name = strat.name if strat else "?"
    return f"{num} {_e(name)} · [{_e(acc.name)}]".strip()


def outcome(reason: str | None, profit: float | None) -> str:
    """TP / SL / tSL / MC (manuell close) / EA / SO / ? / annet (se guards.outcome_code)."""
    return guards.outcome_code(reason, profit)


def _usd(v: float, sign: bool = True) -> str:
    return (f"{v:+,.2f}" if sign else f"{v:,.2f}").replace(",", " ")


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _smt_level(sig: Signal) -> str:
    raw = sig.raw if isinstance(sig.raw, dict) else {}
    v = _f(raw.get("smt_level"))
    return repr(v) if v else ""


# MQL5 OnDeinit-grunner
DEINIT = {
    "0": "EA-en stoppet seg selv",
    "1": "EA-en ble fjernet fra chartet",
    "2": "EA-en ble kompilert på nytt",
    "3": "symbol eller tidsramme på chartet ble byttet",
    "4": "chartet med EA-en ble lukket",
    "5": "innstillingene til EA-en ble endret",
    "6": "MT5 byttet konto eller logget inn på nytt",
    "7": "en ny mal ble lagt på chartet",
    "8": "EA-en klarte ikke å starte",
    "9": "MT5 ble lukket",
}


# Risikokontroll (trade management) som EA-en melder i heartbeat (SMT-X1R v3.30+, InpMgmt).
MGMT = {
    "off": "Av: fast SL og TP 3R",
    "trail2": "Trailing SL fra +2R, 1,5R bak, TP 3R",
    "trail3": "Trailing SL fra +3R, 1R bak, ingen TP",
    "trail25": "Trailing SL fra +2,5R, 1R bak, ingen TP",
    "be2tp5": "BE ved +2R, TP 5R",
}


def mgmt_of(eid: str) -> str:
    """Valget EA-en sist meldte, som tekst ("" hvis EA-en ikke melder det)."""
    code = get_setting(f"mgmt:{eid}") or ""
    return MGMT.get(code, code)


def abc_of(eid: str) -> tuple[bool, tuple[float, float, float]] | None:
    """A/B/C-risiko som EA-en sist meldte: (på?, (A, B, C)-faktorer), None hvis EA-en ikke melder det."""
    raw = get_setting(f"abc:{eid}") or ""
    if not raw:
        return None
    on, _, rest = raw.partition(":")
    try:
        a, b, c = (float(x) for x in rest.split(":")) if rest else (1.5, 1.0, 0.5)
    except ValueError:
        a, b, c = 1.5, 1.0, 0.5
    return on == "1", (a, b, c)


async def _note_abc(acc: Account, strat, abc: str) -> None:
    if not abc or not strat:
        return
    abc = abc[:32]
    old = get_setting(f"abc:{strat.id}") or ""
    if old == abc:
        return
    set_setting(f"abc:{strat.id}", abc)
    if old and old[:1] != abc[:1]:
        names, account_line = _who(acc, strat)
        await _tell("\n".join([f"⚖️ A/B/C-RISIKO {'PÅ' if abc[:1] == '1' else 'AV'} · {names}", account_line]), kind="ea")


async def _note_mgmt(acc: Account, strat, mgmt: str) -> None:
    if not mgmt or not strat:
        return
    mgmt = mgmt[:16]
    old = get_setting(f"mgmt:{strat.id}") or ""
    if old == mgmt:
        return
    set_setting(f"mgmt:{strat.id}", mgmt)
    if old:
        names, account_line = _who(acc, strat)
        await _tell("\n".join([f"⚙️ RISIKOKONTROLL ENDRET · {names}", account_line, "",
                               f"Før: {MGMT.get(old, old)}", f"Nå: {MGMT.get(mgmt, mgmt)}"]), kind="ea")


def _ago(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 3600:
        return f"{max(1, round(seconds / 60)):.0f} min"
    return f"{seconds / 3600:.1f} t"


def vlog(line: str) -> None:
    """Logg for EA-vakta (siste 40 linjer), vises med /vakt i Telegram."""
    try:
        stamp = datetime.now(ZoneInfo("Europe/Oslo")).strftime("%H:%M:%S")
        def add(old):
            lines = [l for l in (old or "").split("\n") if l][-29:] + [f"{stamp} {line[:120]}"]
            return "\n".join(lines)[-500:]
        update_setting("vakt_log", add)
    except Exception:
        log.exception("vakt-logg feilet")
    log.info("VAKT %s", line)


def vakt_text() -> str:
    """/vakt: tilstand per EA og siste hendelser fra EA-vakta."""
    now = guards.now_utc()
    out = ["🛰 <b>EA-VAKTA</b>", f"Grense: {config.OFFLINE_ALERT_SECONDS} s · vakt: {_e((get_setting('vakt_lease') or '').split('|')[0])} (denne: {_ME})", ""]
    with SessionLocal() as s:
        rows = s.query(EAState).order_by(EAState.account_id).all()
    for r in rows:
        age = f"{(now - guards.aware(r.last_seen)).total_seconds():.0f}s" if r.last_seen else "-"
        down = get_setting(f"ea_down:{r.id}") == "1"
        off = off_account(r.id)
        out.append(f"{'🔴' if down else '🟢'} {_e(r.id)} ({_e(r.account_id)}) · sist sett {age} siden"
                   + (f" · uten/feil konto {off[0]}" if off and now.timestamp() - off[1] < 60 else ""))
    err = get_setting("tg_last_error") or ""
    if err:
        out += ["", f"⚠️ Siste Telegram-feil: {_e(err)}"]
    out += ["", "<b>Siste hendelser</b>", "<code>" + _e(get_setting("vakt_log") or "(ingen)") + "</code>"]
    return "\n".join(out)[:4000]


def _eid(acc: Account, strat=None) -> str:
    """Id for én EA: strategi-id (flere EA-er per konto), ellers konto-id (gammel bro-EA)."""
    return strat.id if strat else acc.id


def _who(acc: Account, strat=None) -> tuple[str, str]:
    """(strateginavn, kontolinje) for status-meldinger."""
    names = strat.name if strat else (" + ".join(s.name for s in registry.get().strategies_for(acc.id)) or acc.name)
    login = (f" · {acc.broker} {acc.login}" if acc.broker and acc.login
             else f" · {acc.login}" if acc.login else "")
    return names, f"🏦 {acc.name}{login}"


def acc_num(acc: Account) -> str:
    """Kontoens nummer-emoji (plassen i /status), f.eks. «4️⃣»."""
    accs = list(registry.get().accounts)
    n = accs.index(acc.id) + 1 if acc.id in accs else 0
    return telegram_bot.NUM[n - 1] if 0 < n <= len(telegram_bot.NUM) else ""


def _status_msg(acc: Account, strat, online: bool, lines: list[str], names: str = "",
                at: float | None = None) -> str:
    who, account_line = _who(acc, strat)
    names = names or who
    head = f"{'🟢 ONLINE' if online else '🔴 OFFLINE'} · {names}"
    num = acc_num(acc)
    when = f"🕒 {'Tilbake' if online else 'Borte fra'} kl. {datetime.fromtimestamp(at or guards.now_utc().timestamp(), ZoneInfo('Europe/Oslo')):%H:%M}"
    return "\n".join(([num] if num else []) + [head, account_line, when, ""] + lines)


def _open_secs(acc: Account, strat=None) -> float:
    """Sekunder siden markedet til boten (eller kontoen) åpnet. 0 = stengt: ingen EA/MT5-varsler."""
    symbols = strat.symbols if strat and strat.symbols else [
        s for x in registry.get().strategies_for(acc.id) if x.enabled for s in x.symbols]
    return market.open_secs(symbols)


def _mark_down(eid: str, since_ts: float) -> None:
    set_setting(f"ea_down:{eid}", "1")
    set_setting(f"ea_down_since:{eid}", str(int(since_ts)))


def ea_state(eid: str) -> EAState | None:
    with SessionLocal() as s:
        return s.get(EAState, eid)


def _touch(acc: Account, strat, *, login: str = "", algo: str = "", vps: str = "",
           version: str = "") -> None:
    """Lagre kontakt fra én EA."""
    eid = _eid(acc, strat)
    with SessionLocal() as s:
        st = s.get(EAState, eid)
        if st is None:
            st = EAState(id=eid, account_id=acc.id, login_warned=False)
            s.add(st)
        st.account_id = acc.id
        st.strategy_id = strat.id if strat else None
        now = guards.now_utc()
        st.last_seen = now
        if login:
            st.login = login[:32]
        if algo in ("0", "1"):
            st.algo = algo
        if vps in ("0", "1"):
            st.vps = vps
        if version:
            st.version = version[:16]
        s.commit()


def off_account(eid: str) -> tuple[str, float] | None:
    """(login, tidspunkt) hvis EA-en nylig meldte seg fra feil eller ingen MT5-konto."""
    v = get_setting(f"offacct:{eid}") or ""
    if "|" not in v:
        return None
    login, ts = v.split("|", 1)
    try:
        return login, float(ts)
    except ValueError:
        return None


async def _check_login(acc: Account, strat, login: str) -> bool:
    """False hvis EA-en kjoerer paa en annen MT5-konto enn kontoen i fila, eller paa ingen konto (0).

    Da lagres ingenting fra den (den skal ikke blandes med den ekte EA-en). Varselet er felles for
    kontoen (én melding selv om flere EA-er bytter samtidig), og sendes én gang per 6 timer for samme
    feil konto, og bare når markedet er åpent. Ingen innlogget konto (0) varsles ikke her: varer det, sender
    EA-vakta OFFLINE med den grunnen.
    """
    if not login or not acc.login or (login == acc.login and login != "0"):
        return True
    msg = lifecycle.adopt_pending(acc, login)
    if msg:  # /new venter på denne kontoen
        await _tell(msg, html_mode=True, kind="konto")
        return True
    eid = _eid(acc, strat)
    now = guards.now_utc().timestamp()
    prev = off_account(eid)
    try:
        old_first = float(get_setting(f"offacct_first:{eid}") or 0)
    except ValueError:
        old_first = 0.0
    first = (old_first or prev[1]) if prev and prev[0] == login and now - prev[1] < 300 else now
    set_setting(f"offacct:{eid}", f"{login[:32]}|{now:.3f}")
    set_setting(f"offacct_first:{eid}", str(int(first)))
    if login == "0" or not _open_secs(acc):
        return False
    key = f"login_warn:{acc.id}:{login[:32]}"
    last = get_setting(key)
    try:
        recent = last is not None and now - float(last) < 6 * 3600
    except ValueError:
        recent = False
    if recent:
        return False
    set_setting(key, str(int(now)))
    set_setting(f"login_warn_last:{acc.id}", login[:32])
    names, account_line = _who(acc, None)
    await _tell("\n".join([f"⚠️ FEIL KONTO · {names}", account_line, "",
                           f"🖥 MT5 er logget inn på konto {login[:32]}",
                           f"⛔ Ingen nye handler før EA-ene kjører på {acc.login} igjen",
                           "👉 Logg inn på riktig konto, eller endre login for kontoen i strategies.yaml"]), kind="ea")
    return False


def _clear_login_warning(acc: Account) -> None:
    """Tilbake på riktig konto: neste kontobytte skal varsles igjen."""
    last_bad = get_setting(f"login_warn_last:{acc.id}")
    if last_bad:
        set_setting(f"login_warn:{acc.id}:{last_bad}", "")


async def _went_online(acc: Account, strat, version: str = "", extra: list[str] | None = None) -> None:
    """EA-en er i kontakt (heartbeat eller startmelding). ONLINE sendes bare hvis OFFLINE er sendt."""
    eid = _eid(acc, strat)
    # Atomisk overgang borte -> oppe: kommer heartbeat og startmelding samtidig (to prosesser),
    # får bare én av dem sende ONLINE.
    if not cas_setting(f"ea_down:{eid}", "1", "0"):
        return
    _clear_login_warning(acc)
    if not _open_secs(acc, strat):
        vlog(f"{eid}: tilbake mens markedet er stengt -> ingen melding")
        return
    vlog(f"{eid}: tilbake (var meldt borte)")
    since = get_setting(f"ea_down_since:{eid}") or ""
    lines = []
    if version:
        lines.append(f"⚙️ EA v{version} kjører")
    lines += extra or []
    if since:
        lines.append(f"⏱ Var borte i {_ago(guards.now_utc().timestamp() - float(since))}")
    siblings = [x for x in registry.get().strategies_for(acc.id) if x.enabled]
    if strat and len(siblings) > 1:
        # Flere EA-er i samme MT5: samle ONLINE til én melding for kontoen
        key = f"online_buf:{acc.id}"
        def add(raw):
            try:
                buf = json.loads(raw or "") or {}
            except ValueError:
                buf = {}
            buf.setdefault("t", guards.now_utc().timestamp())
            items = [i for i in buf.get("items", []) if i["id"] != strat.id]
            buf["items"] = items + [{"id": strat.id, "name": strat.name, "lines": lines}]
            return json.dumps(buf)
        update_setting(key, add)  # atomisk: to EA-er som melder seg samtidig mister ikke hverandre
        await flush_online()
        return
    lines.append("✅ Klar til å handle")
    await _tell(_status_msg(acc, strat, True, lines), kind="ea")


ONLINE_WAIT_DOWN = 60   # sek å vente på en annen EA som var OFFLINE


async def flush_online(force: bool = False) -> None:
    """Send samlet ONLINE for kontoer med flere EA-er når alle er tilbake (eller ventetiden er ute)."""
    reg = registry.get()
    now = guards.now_utc().timestamp()
    for acc in reg.accounts.values():
        key = f"online_buf:{acc.id}"
        raw = get_setting(key) or ""
        if not raw:
            continue
        try:
            buf = json.loads(raw)
        except ValueError:
            set_setting(key, "")
            continue
        items = buf.get("items", [])
        back = {i["id"] for i in items}
        missing = [x for x in reg.strategies_for(acc.id) if x.enabled and x.id not in back
                   and ea_state(x.id) and get_setting(f"ea_down:{x.id}") == "1"]
        age = now - float(buf.get("t", now))
        wait = missing and age < ONLINE_WAIT_DOWN  # vent på de andre som også var borte: én melding
        if not force and items and wait:
            continue
        if not cas_setting(key, raw, ""):
            continue  # en annen prosess sender (eller bufferen ble endret): tas i neste runde
        if not items:
            continue
        names, account_line = _who(acc, None)
        num = acc_num(acc)
        when = f"🕒 Tilbake kl. {datetime.now(ZoneInfo('Europe/Oslo')):%H:%M:%S}"
        joined = " + ".join(i["name"] for i in items)
        out = ([num] if num else []) + [f"🟢 ONLINE\n{joined}" if len(items) > 1 else f"🟢 ONLINE · {joined}",
                                        account_line, when]
        for i in items:
            out += ["", f"<b>{_e(i['name'])}</b>"] + [f"   {_e(l)}" for l in i["lines"]]
        out.append("")
        if missing:
            out.append(f"⚠️ Ikke tilbake ennå: {' + '.join(x.name for x in missing)}")
            out.append("✅ Resten er klar til å handle")
        else:
            out.append("✅ Klar til å handle")
        await _tell("\n".join(out), html_mode=True, kind="ea")


async def _fault(acc: Account, strat, key: str, bad: bool, why: list[str], fixed: str) -> None:
    """Feil som EA-en selv melder (Algo av, megler borte). Varsles én gang når den har vart i
    OFFLINE_ALERT_SECONDS i åpent marked. «Tilbake» sendes bare hvis feilen ble varslet.
    Verdien i databasen er starttidspunktet, med «!» bak når varselet er sendt."""
    eid = _eid(acc, strat)
    k = f"{key}:{eid}"
    val = get_setting(k) or ""
    now = guards.now_utc().timestamp()
    if bad and not val:
        set_setting(k, str(int(now)))
        return
    if not val:
        return
    told, start = val.endswith("!"), float(val.rstrip("!"))
    opened = _open_secs(acc, strat)
    if bad and (told or min(now - start, opened) < config.OFFLINE_ALERT_SECONDS):
        return
    once = f"fault_told:{acc.id}:{key}:{'av' if bad else 'på'}"
    last = get_setting(once)
    if bad and 120 <= now - float(last or 0) < config.OFFLINE_REPEAT_SECONDS:
        return  # ustabil: varslet nylig. Varer feilen til tiden er ute, kommer varselet da
    # EA-ene på samme MT5 melder den samme feilen: navngi alle i én melding
    names = " + ".join(x.name for x in registry.get().strategies_for(acc.id)
                       if x.id == eid or get_setting(f"{key}:{x.id}"))
    if not cas_setting(k, val, val + "!" if bad else ""):
        return  # en annen prosess tok overgangen
    if not bad and not (told and opened):
        return
    if now - float(last or 0) < 120 or not cas_setting(once, last, f"{now:.0f}"):
        return  # den andre EA-en på kontoen har nettopp meldt det
    lines = ([f"⏱ Har vart i {_ago(now - start)}"] + why if bad else
             [fixed, f"⏱ Var borte i {_ago(now - start)}", "✅ Klar til å handle"])
    res = await _tell(_status_msg(acc, strat, not bad, lines, names, start if bad else None), kind="ea")
    if bad and res is not None and not res.get("ok"):
        set_setting(once, "")
        cas_setting(k, val + "!", val)  # Telegram feilet: prøv igjen ved neste heartbeat


async def _ea_seen(acc: Account, strat, algo: str, conn: str = "") -> None:
    """Varsle når EA-en kommer tilbake, eller når Algo Trading er av / megleren er borte lenge."""
    eid = _eid(acc, strat)
    if get_setting(f"ea_down:{eid}") == "1":
        st = ea_state(eid)
        await _went_online(acc, strat, st.version if st and st.version else "")
    if algo in ("0", "1"):
        await _fault(acc, strat, "algo_off", algo == "0", [
            "❓ Grunn: Algo Trading er slått AV i MT5",
            "⛔ EA-en kan ikke handle før den slås på igjen"], "🔌 Algo Trading er på igjen")
    if conn in ("0", "1"):
        await _fault(acc, strat, "conn_lost", conn == "0", [
            "❓ Grunn: MT5 har mistet forbindelsen til megleren",
            "⛔ Ingen nye handler før forbindelsen er tilbake",
            "🛡 Åpne handler har SL/TP hos megleren"], "🔌 Forbindelsen til megleren er tilbake")


async def record_bye(acc: Account, *, strategy: str, reason: str) -> None:
    """EA-en sier fra i OnDeinit at den stopper. Ingen melding nå: MT5 er ofte oppe igjen etter et par
    minutter. Er den fortsatt borte etter OFFLINE_ALERT_SECONDS, sender EA-vakta OFFLINE med grunnen."""
    eid = _eid(acc, _strat_for(acc, strategy))
    text = DEINIT.get(reason, f"ukjent grunn ({reason})")
    vlog(f"{eid}: EA sa fra at den stopper (kode {reason}: {text})")
    set_setting(f"ea_bye:{eid}", f"{guards.now_utc().timestamp():.0f}|{text}")


def _why_down(eid: str, seen_ts: float) -> str:
    """Grunnen til at EA-en er borte, så langt vi vet."""
    off = off_account(eid)
    if off and off[0] == "0" and guards.now_utc().timestamp() - off[1] < 120:
        return "MT5 er ikke logget inn på noen konto"
    ts, _, text = (get_setting(f"ea_bye:{eid}") or "").partition("|")
    if text and ts.isdigit() and float(ts) >= seen_ts - 5:  # meldt etter siste kontakt
        return text[0].upper() + text[1:]
    return "MT5 krasjet, eller VPS-en mistet nett"


WATCHDOG_STARTUP_GRACE = 15  # sek etter oppstart av Render før EA-vakta starter
_STARTED = guards.now_utc().timestamp()  # når denne Render-prosessen startet: nedetid hos Render selv er ikke EA-ens feil


async def ea_watchdog_loop() -> None:
    """Varsle hvis en EA er borte i mer enn OFFLINE_ALERT_SECONDS i åpent marked (hver EA for seg)."""
    import asyncio
    # Etter en deploy/omstart av Render: gi EA-ene 15 s til å melde seg før noe regnes som OFFLINE.
    # Den gamle instansen tar imot heartbeats helt til den nye er live, så kort pause holder.
    await asyncio.sleep(WATCHDOG_STARTUP_GRACE)
    while True:
        try:
            await check_eas()
        except Exception:
            log.exception("EA-vakt feilet")
        await asyncio.sleep(5)


_ME = (f"{__import__('os').getenv('RENDER_SERVICE_NAME', '')}:" if __import__('os').getenv('RENDER_SERVICE_NAME') else "") + \
    f"{__import__('os').getpid()}-{__import__('uuid').uuid4().hex[:6]}"


def _hold_lease() -> bool:
    """Bare én EA-vakt om gangen. Kjører Render flere prosesser/instanser (f.eks. under deploy eller med
    flere workers), ville to vakter ellers sette «borte»-merker for hverandre og varsler forsvinne."""
    if not (telegram_bot.enabled() and telegram_bot.owner_chat_id()):
        return False  # denne prosessen/tjenesten kan ikke sende til Telegram: la en som kan, ta vakta
    now = guards.now_utc().timestamp()
    cur = get_setting("vakt_lease")
    owner, _, ts = (cur or "").partition("|")
    try:
        fresh = now - float(ts or 0) < 15
    except ValueError:
        fresh = False
    if owner and owner != _ME and fresh:
        return False
    return cas_setting("vakt_lease", cur, f"{_ME}|{now:.0f}")  # atomisk: bare én prosess får vakta


async def check_eas() -> None:
    if not _hold_lease():
        return
    await flush_online()
    reg = registry.get()
    with SessionLocal() as s:
        rows = s.query(EAState).all()
        # En konto-rad (uten strategi) er fra gammel bro-EA eller en EA med feil strategi-id.
        # Har kontoen EA-er per strategi, er den rada utdatert: slett den i stedet for aa melde OFFLINE.
        with_strats = {r.account_id for r in rows if r.strategy_id}
        stale = [r for r in rows if not r.strategy_id and r.account_id in with_strats]
        for r in stale:
            s.delete(r)
            set_setting(f"ea_down:{r.id}", "0")
        s.commit()
        rows = [r for r in rows if r not in stale]
    now_ts = guards.now_utc().timestamp()
    limit = config.OFFLINE_ALERT_SECONDS
    down: dict[str, list] = {}  # konto-id -> [(strategi, alder)] som falt ut i denne runden
    for st in rows:
        acc = reg.account(st.account_id)
        strat = reg.strategy(st.strategy_id) if st.strategy_id else None
        if not acc or not acc.enabled or (st.strategy_id and (not strat or strat.account_id != acc.id)):
            continue  # fjernet fra strategies.yaml
        if not st.strategy_id and not reg.strategies_for(acc.id):
            continue  # kontoen har ingen EA nå (fjernet med vilje): ingen OFFLINE
        if strat and not strat.enabled:
            continue
        age = (guards.now_utc() - guards.aware(st.last_seen)).total_seconds() if st.last_seen else None
        if age is None or get_setting(f"ea_down:{st.id}") == "1":
            continue  # aldri sett, eller alt meldt
        # Tell bare tid i åpent marked, og bare tid Render selv har vært oppe
        if min(age, _open_secs(acc, strat), now_ts - _STARTED) < limit:
            continue
        off = off_account(st.id)
        try:
            off_first = float(get_setting(f"offacct_first:{st.id}") or 0)
        except ValueError:
            off_first = 0.0
        seen_ts = guards.aware(st.last_seen).timestamp()
        if off and off[0] != "0" and now_ts - off[1] < 120 and off_first - seen_ts < limit:
            _mark_down(st.id, seen_ts)
            vlog(f"{st.id}: stille {age:.0f}s, men lever på konto {off[0]} -> ingen OFFLINE")
            continue  # EA-en lever, men på feil konto: det er alt varslet
        down.setdefault(acc.id, []).append((strat, age))
    for acc_id, items in list(down.items()):
        # Ta med søsken-EA-er som også er stille (de faller ut i neste runde ellers: to meldinger)
        have = {x.id for x, _ in items if x}
        for st in rows:
            if st.account_id != acc_id or not st.strategy_id or st.strategy_id in have or not st.last_seen:
                continue
            age = (guards.now_utc() - guards.aware(st.last_seen)).total_seconds()
            sib = reg.strategy(st.strategy_id)
            if (sib and sib.enabled and age >= limit - 60 and _open_secs(reg.account(acc_id), sib)
                    and get_setting(f"ea_down:{st.id}") != "1"):
                items.append((sib, age))

    def silent(eid: str) -> bool:
        """Les på nytt fra databasen: sendingen over kan ha tatt tid, og EA-en kan være tilbake."""
        cur = ea_state(eid)
        return bool(cur and cur.last_seen and get_setting(f"ea_down:{eid}") != "1" and
                    (guards.now_utc() - guards.aware(cur.last_seen)).total_seconds() >= limit - 60)

    def claim(eid: str) -> bool:
        """Høyst ett OFFLINE per EA per OFFLINE_REPEAT_SECONDS (ustabil EA), også med to vakter samtidig.
        Er den fortsatt borte når tiden er ute, kommer varselet da."""
        old = get_setting(f"offline_told:{eid}")
        return (now_ts - float(old or 0) >= config.OFFLINE_REPEAT_SECONDS
                and cas_setting(f"offline_told:{eid}", old, f"{now_ts:.0f}"))

    for acc_id, items in down.items():
        # Én melding per konto, selv om flere EA-er på samme MT5 forsvant samtidig
        acc = reg.account(acc_id)
        before = [x.id if x else acc_id for x, _ in items]
        items[:] = [(x, a) for x, a in items if silent(x.id if x else acc_id)]
        if not items:
            vlog(f"{acc_id}: {', '.join(before)} kom tilbake før OFFLINE ble sendt")
            continue  # kom tilbake mens andre varsler ble sendt
        items[:] = [(x, a) for x, a in items if claim(x.id if x else acc_id)]
        if not items:
            continue
        eids = [x.id if x else acc_id for x, _ in items]
        strats = [x for x, _ in items]
        names = " + ".join(x.name for x in strats if x) or acc.name
        _, account_line = _who(acc, None)
        num = acc_num(acc)
        longest = max(a for _, a in items)
        whys = list(dict.fromkeys(_why_down(e, guards.now_utc().timestamp() - a) for e, (_, a) in zip(eids, items)))
        head = f"🔴 OFFLINE\n{names}" if len(strats) > 1 else f"🔴 OFFLINE · {names}"
        res = await _tell("\n".join(([num] if num else []) + [
            head, account_line,
            f"🕒 Sist sett kl. {(guards.now_utc() - timedelta(seconds=longest)).astimezone(ZoneInfo('Europe/Oslo')):%H:%M}"
            f" ({_ago(longest)} siden)", "",
            *[f"❓ {w}" for w in whys],
            "⛔ Ingen nye handler",
            "🛡 Åpne handler har SL/TP hos megleren", "",
            "👉 Sjekk at MT5 kjører på VPS-en, og at EA-en ligger på chartet"]), kind="ea")
        if res is not None and not res.get("ok"):
            # Telegram feilet: prøv igjen i neste runde i stedet for å miste OFFLINE-varselet
            vlog(f"{acc_id}: OFFLINE feilet i Telegram ({res.get('description')}) -> prøver igjen")
            for e in eids:
                set_setting(f"offline_told:{e}", "")
            continue
        vlog(f"{acc_id}: OFFLINE sendt ({', '.join(x.id if x else acc_id for x, _ in items)})"
             + ((" [EA-varsler av i /varsler]" if not telegram_bot.wants("ea") else " [IKKE SENDT: mangler Telegram]")
               if res is None else ""))
        # Først etter at meldingen er sendt: marker EA-ene som borte. Stopper Render midt i
        # (deploy), er ingenting markert, og den nye instansen sender OFFLINE i stedet.
        for x, a in items:
            if silent(x.id if x else acc_id):
                _mark_down(x.id if x else acc_id, (guards.now_utc() - timedelta(seconds=a)).timestamp())


async def next_order(acc: Account, *, login: str = "", algo: str = "", vps: str = "", balance: str = "",
                     equity: str = "", positions: str = "", version: str = "") -> str:
    reg = registry.get()
    # Feil terminal: noekkelen tilhoerer en annen konto enn den MT5 er logget inn paa
    if not await _check_login(acc, None, login):
        return "NONE"
    _touch(acc, None, login=login, algo=algo, vps=vps, version=version)
    await _ea_seen(acc, None, algo)
    guards.update_state(acc, login=login, balance=balance, equity=equity, positions=positions,
                        algo=algo, vps=vps, version=version)

    if positions == "0":
        await _reconcile_closed(acc)

    alerts, flatten = guards.evaluate_account(acc)
    for a in alerts:
        await _tell(f"[{acc.name}] {a}", kind="risiko")
    await _lifecycle_update(acc)
    if flatten:
        return "cmd=close_all;reason=risk"

    if algo == "0":
        return "NONE"  # ordren blir liggende til Algo Trading er paa (eller gaar ut paa tid)

    now = datetime.now(timezone.utc)
    with SessionLocal() as s:
        rows = (s.query(Signal).filter(Signal.exec_status == "QUEUED", Signal.account_id == acc.id)
                .order_by(Signal.id.asc()).limit(10).all())
        for sig in rows:
            strat = reg.strategy(sig.strategy_id)
            try:
                if not strat:
                    raise Skip("strategien finnes ikke lenger i strategies.yaml")
                check_all(sig, strat, acc, at_fetch=True)
            except Skip as e:
                sig.exec_status = "SKIPPED"
                sig.exec_message = f"⏭ {tag(strat, acc)} INGEN TRADE #{sig.id} ({sig.signal})\nGrunn: {e}"
                sig.exec_at = now
                s.commit()
                await _tell(sig.exec_message, sig.telegram_message_id, kind="hopp")
                continue
            canon = registry.canonical_symbol(sig.instrument) or ""
            sig.exec_status = "SENDING"
            sig.exec_at = now
            s.commit()
            log.info("EA %s hentet ordre #%s %s %s", acc.id, sig.id, sig.signal, sig.mt5_symbol)
            return (f"id={sig.id};symbol={sig.mt5_symbol};side={sig.signal.upper()};magic={strat.magic};"
                    f"lot=0;max_pos={strat.max_open};risk_usd={sig.exec_risk:.2f};rr={strat.rr:g};"
                    f"lookback={strat.lookback};buffer={strat.buffer(canon):g};max_lot={strat.max_lot:g};"
                    f"max_sl_pct={strat.max_sl_pct:g};min_sl={strat.min_sl:g};"
                    f"max_margin_pct={strat.max_margin_pct:g};smt_level={_smt_level(sig)}")
    return "NONE"


RECONCILE_GRACE = 90  # sek med 0 posisjoner foer en uåpnet, umeldt lukking regnes som ukjent


async def _reconcile_closed(acc: Account) -> None:
    """EA-en har 0 posisjoner, men Render tror en trade er aapen (lukkingen ble aldri meldt,
    f.eks. EA-en var av). Vent RECONCILE_GRACE sek (lukkemeldingen fra EA-en kommer ofte litt etter
    heartbeaten), og marker den så lukket med ukjent resultat, saa den ikke blokkerer kontoen."""
    now = datetime.now(timezone.utc)
    reg = registry.get()
    with SessionLocal() as s:
        rows = s.query(Signal).filter(Signal.account_id == acc.id, Signal.exec_status == "FILLED",
                                      Signal.closed_at.is_(None)).all()
        stale = []
        for r in rows:
            if not r.exec_at or (now - guards.aware(r.exec_at)).total_seconds() <= 120:
                continue
            key = f"gone:{r.id}"
            try:
                first = float(get_setting(key) or 0)
            except ValueError:
                first = 0
            if not first or now.timestamp() - first > 600:
                set_setting(key, str(int(now.timestamp())))
                continue
            if now.timestamp() - first >= RECONCILE_GRACE:
                stale.append(r)
        for r in stale:
            r.closed_at, r.close_reason = now, "UKJENT"
        s.commit()
        done = [(r.id, r.strategy_id) for r in stale]
    told = await estimate_unknown(acc) if done else set()
    for sid, strat_id in done:
        with SessionLocal() as s:
            main_id = _group(s, s.get(Signal, sid))[0].id
        if main_id in told:
            continue
        told.add(main_id)
        await _send_close(acc, reg.strategy(strat_id), sid)


async def estimate_unknown(acc: Account) -> set:
    """Handler lukket i dag uten meldt resultat («?»): når kontoen er flat, er resten av dagens
    balanseendring deres. Fordeles etter lot og merkes som beregnet."""
    st = guards.get_state(acc.id)
    if not st or st.balance is None or st.day_start_balance is None or (st.open_positions or 0) != 0:
        return set()
    _, start, end = guards.day_window(acc)
    with SessionLocal() as s:
        rows = s.query(Signal).filter(Signal.account_id == acc.id, Signal.closed_at >= start,
                                      Signal.closed_at < end).all()
        # Beregnet tidligere (alle dager): en lukking EA-en ikke meldte, er gjort i MT5 for hånd (TP/SL/EA meldes alltid)
        for r in s.query(Signal).filter(Signal.account_id == acc.id, Signal.close_reason == "UKJENT",
                                        Signal.close_profit.isnot(None)).all():
            if (r.raw or {}).get("estimated"):
                r.close_reason = "MANUAL"
        unknown = [r for r in rows if r.close_profit is None and (r.close_reason or "").upper() == "UKJENT"]
        if not unknown:
            s.commit()
            return set()
        known = sum(r.close_profit for r in rows if r.close_profit is not None)
        rest = st.balance - st.day_start_balance - known
        lots = sum(r.exec_lot or 0 for r in unknown) or len(unknown)
        for r in unknown:
            r.close_profit = round(rest * ((r.exec_lot or 0) or 1) / lots, 2)
            r.close_reason = "MANUAL"
            r.raw = dict(r.raw or {}, estimated=True)
        s.commit()
    return set()  # stille: lukkemeldingen sendes bare når handelen faktisk lukkes (_reconcile_closed)


_NO = {"aapne": "åpne", "slaatt": "slått", "utfoert": "utført", "maa": "må", "paa": "på", "naermere": "nærmere",
       "foer": "før", "broet": "brøt", "hoey": "høy", "halvert": "halvert", "kjoep": "kjøp", "KJOEP": "KJØP", "SALG": "SALG"}


def _srv_to_oslo(srv: str) -> str:
    """MT5-servertid (New York + 7 t) -> norsk klokkeslett, f.eks. "01.12 kl. 15:04"."""
    try:
        t = datetime.strptime(srv, "%Y.%m.%d %H:%M") - timedelta(hours=7)
        t = t.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(ZoneInfo("Europe/Oslo"))
        return t.strftime("%d.%m kl. %H:%M")
    except ValueError:
        return srv


def x1r_restart_oslo(now: datetime | None = None) -> str:
    """Når en ny X1R-dag starter (22:00 UTC), som norsk klokkeslett, f.eks. "23:00"."""
    now = now or datetime.now(timezone.utc)
    nxt = now.replace(hour=22, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt.astimezone(ZoneInfo("Europe/Oslo")).strftime("%H:%M")


def _skip_msg(head: str, buy: bool, srv_time: str, why: str) -> str:
    side = "🟢 KJØP" if buy else "🔴 SALG"
    when = _srv_to_oslo(srv_time)
    head = head.strip("[]")
    cap = re.match(r"(\d+) tap i dag \(maks (\d+)\)", why)
    if cap:
        return "\n".join([f"🛑 {head}", "", f"{side}-signal kl. {when.split('kl. ')[-1]} ble ikke tatt", "",
                          f"⛔ Maks tap nådd: {cap.group(1)} av {cap.group(2)} i dag",
                          f"▶️ Handler igjen fra kl. {x1r_restart_oslo()}"])
    return "\n".join([f"⏭ {head}", "", f"{side}-signal {when} ble ikke tatt", "",
                      f"❓ {why[:1].upper() + why[1:]}"])


def _norsk(text: str) -> str:
    """EA-en sender ren ASCII; bytt til æ/ø/å foer det vises i Telegram."""
    return re.sub(r"\b(" + "|".join(_NO) + r")\b", lambda m: _NO[m.group(1)], text)


async def record_result(acc: Account, sig_id: int, ok: bool, ticket: str, price: str, sl: str, tp: str,
                        msg: str, lot: str = "", risk: str = "") -> None:
    reg = registry.get()
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        if not sig or sig.account_id != acc.id:
            return
        if not ok and lifecycle.DISABLED.search(msg or ""):
            sig.exec_status, sig.exec_message = "FAILED", "trade disabled (10017): kontoen er stengt"
            sig.exec_at = datetime.now(timezone.utc)
            s.commit()
            disabled = True
        else:
            disabled = False
    if disabled:
        await _trade_disabled(acc)
        return
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        strat = reg.strategy(sig.strategy_id)
        t = tag(strat, acc)
        if ok:
            sig.exec_status = "FILLED"
            sig.login = _login_now(acc)
            sig.exec_order_id = ticket[:64] or None
            sig.exec_price, sig.exec_sl, sig.exec_tp = _f(price), _f(sl), _f(tp)
            sig.exec_lot = _f(lot)
            r = _f(risk)
            if r:
                sig.exec_risk = r
            rr = strat.rr if strat else 0
            icon = "🟢" if (sig.signal or "").upper() == "BUY" else "🔴"
            risk_line = f"Risiko: {r:.0f} $ → Mål: {r * rr:.0f} $ (1:{rr:g})\n" if r else ""
            text = (f"✅ {t} TRADE TATT #{sig.id}\n"
                    f"{icon} {sig.signal} {sig.exec_lot or 0:g} lot {sig.mt5_symbol}\n"
                    f"Entry: {price}\nSL: {sl}\nTP: {tp}\n{risk_line}"
                    f"Ticket: {ticket or '-'}")
        else:
            sig.exec_status = "SKIPPED" if msg.startswith("SKIP") else "FAILED"
            reason = _norsk(msg[5:].strip() if msg.startswith("SKIP") else msg)
            head = "⏭ INGEN TRADE" if sig.exec_status == "SKIPPED" else "⚠️ TRADE FEILET"
            text = f"{head} {t} #{sig.id} ({sig.signal} {sig.mt5_symbol})\nGrunn: {reason}"
        sig.exec_message = text[:500]
        sig.exec_at = datetime.now(timezone.utc)
        s.commit()
        log.info("EA-resultat #%s: %s", sig_id, text.replace("\n", " | "))
        reply_to = sig.telegram_message_id
    await _tell(text, reply_to, kind="handel")


REASONS = {"TP": "Take profit 🎯", "SL": "Stop loss 🛑", "MANUAL": "Lukket manuelt",
           "EA": "Lukket av EA", "SO": "Stop out (margin)", "OTHER": "Lukket"}


def _login_now(acc: Account) -> str | None:
    """MT5-kontoen EA-en er logget inn på nå (lagres på hver handel, så hver FTMO-konto får sine handler)."""
    st = guards.get_state(acc.id)
    return (st.login if st and st.login else None) or acc.login


def mt5_line(acc: Account) -> str:
    """«🖥 MT5 1515466555» (kontonummeret i MT5), tomt hvis login mangler."""
    st = guards.get_state(acc.id)
    login = (st.login if st and st.login else None) or acc.login
    return f"🖥 MT5 · {_e(login)}" if login else ""


def _is_add_sig(sig: Signal) -> bool:
    return (sig.raw or {}).get("kind") == "add"


def _group(s, sig: Signal) -> list[Signal]:
    """Hovedtraden og påfyllene som hører til den (NY-OD), i rekkefølge. Lukkes de samtidig, blir det én melding."""
    q = (s.query(Signal).filter(Signal.account_id == sig.account_id, Signal.strategy_id == sig.strategy_id,
                                Signal.exec_status == "FILLED", Signal.exec_at.isnot(None))
         .order_by(Signal.exec_at.asc(), Signal.id.asc()))
    main = sig
    if _is_add_sig(sig) and sig.exec_at:
        before = [r for r in q.filter(Signal.exec_at <= sig.exec_at).all() if not _is_add_sig(r)]
        main = before[-1] if before else sig
    out = [main]
    if main.exec_at:
        for r in q.filter(Signal.exec_at >= main.exec_at).all():
            if r.id == main.id:
                continue
            if not _is_add_sig(r):
                break
            out.append(r)
    return out


def _close_text(strat, acc: Account, group: list[Signal]) -> str:
    """Én melding for en lukket handel (med påfyll): kode (TP/SL/tSL/MC/EA), P/L, R og varighet."""
    main, adds = group[0], group[1:]
    if rounds.is_round(main):
        return rounds.close_text(strat, acc, main)
    p = sum(r.close_profit or 0 for r in group) if all(r.close_profit is not None for r in group) else None
    out = outcome(main.close_reason, main.close_profit if not adds else p)
    icon = {"TP": "💰", "tSL": "💵", "SL": "❌" if (p or 0) < 0 else "➖", "MC": "✋", "?": "❔"}.get(
        out, "💰" if (p or 0) > 0 else "❌" if (p or 0) < 0 else "➖")
    reason = (main.close_reason or "").upper()
    why = ("Trailing SL 💵" if out == "tSL" else "Stop loss i BE ➖" if out == "SL" and (p or 0) >= 0
           else "Lukket manuelt ✋" if out == "MC" else "Ikke meldt av EA-en ❔" if out == "?"
           else REASONS.get(reason, reason or "-"))
    side = (main.signal or "").upper()
    dot = "🟢" if side == "BUY" else "🔴" if side == "SELL" else "•"
    head = [trade_head(strat, acc)]
    st_ = guards.get_state(acc.id)
    login = (main.login or (st_.login if st_ and st_.login else None) or acc.login)
    if login:
        head.append(f"   MT5 · {_e(login)}")
    lines = head + ["", f"{icon} TRADE LUKKET #{main.id} · <b>{out}</b>", "",
                    f"{dot} {_e(side)} {main.exec_lot or 0:g} lot {_e(main.mt5_symbol or main.instrument)}",
                    f"Entry {main.exec_price if main.exec_price is not None else '-'} → Exit "
                    f"{main.close_price if main.close_price is not None else '-'}"]
    for a in adds:
        lines.append(f"➕ Påfyll #{a.id}: {a.exec_lot or 0:g} lot · {a.exec_price if a.exec_price is not None else '-'}"
                     f" → {a.close_price if a.close_price is not None else '-'}")
    risk = main.exec_risk
    r_mult = f" ({p / risk:+.2f} R)" if p is not None and risk else ""
    lines.append("")
    if p is None:
        lines.append("Resultat: <b>ukjent</b> (sjekk MT5-historikken)")
    else:
        est = " (beregnet fra balansen)" if any((r.raw or {}).get("estimated") for r in group) else ""
        lines.append(f"Resultat: <b>{_usd(p)} USD</b>{r_mult}{est}")
        if adds:
            lines.append(f"   Hoved {_usd(main.close_profit or 0)} · påfyll {_usd(sum(a.close_profit or 0 for a in adds))}")
    lines += ["", f"Grunn: {_e(why)}"]
    opened = main.exec_at or main.received_at
    closed = max(guards.aware(r.closed_at) for r in group if r.closed_at)
    if opened:
        mins = (closed - guards.aware(opened)).total_seconds() / 60
        lines.append(f"⏱ Varighet: {mins:.0f} min" if mins < 120 else f"⏱ Varighet: {mins / 60:.1f} t")
    moves = sum(r.manual_moves or 0 for r in group)
    if moves:
        lines.append(f"✋ SL/TP flyttet manuelt: {moves} gang{'er' if moves > 1 else ''}")
    return "\n".join(lines)


async def _send_close(acc: Account, strat, sig_id: int) -> None:
    """Send lukkemeldingen når hele gruppen (hovedtrade + påfyll) er lukket."""
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        group = _group(s, sig)
        if any(r.closed_at is None for r in group):
            return  # resten av handelen er fortsatt åpen: én melding når alt er lukket
        s.expunge_all()
    text = _close_text(strat, acc, group)
    p = sum(r.close_profit or 0 for r in group)
    lines = [text]
    prog = "" if rounds.is_round(group[0]) else lifecycle.progress_line(acc)
    if strat:
        trades, losses, pnl = guards.strategy_counts(strat, acc)
        outs = guards.strategy_outcomes(strat, acc)
        o = " / ".join(f"{n} {k}" for k, n in outs.items())
        lines += ["", f"📊 I dag: {trades} trade{'s' if trades != 1 else ''}",
                  f"   {o + ' | ' if o else ''}<b>{telegram_bot._money(pnl, True)} $</b>"]
        if strat.max_losses_per_day and p < 0 and losses >= strat.max_losses_per_day:
            lines += ["", f"🛑 Maks tap nådd: {losses} av {strat.max_losses_per_day} i dag",
                      f"⛔ {_e(strat.name)} tar ingen flere handler i dag"]
    if prog:
        lines += ["", prog]
    text = "\n".join(lines)
    log.info("Lukket #%s: %s", group[0].id, text.replace("\n", " | "))
    await _tell(text, group[0].telegram_message_id, html_mode=True, kind="handel")
    if strat and strat.report_every:
        await check_milestone(strat, acc)


async def record_close(acc: Account, sig_id: int | None, price: str, profit: str, reason: str,
                       position: str = "") -> None:
    reg = registry.get()
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id) if sig_id else None
        if sig is None and position:
            # Megleren kan ha endret kommentaren; finn traden via ticket
            sig = (s.query(Signal).filter(Signal.account_id == acc.id, Signal.exec_order_id == position)
                   .order_by(Signal.id.desc()).first())
        if not sig or sig.account_id != acc.id:
            return
        if sig.closed_at and (sig.close_reason or "").upper() != "UKJENT" and not (sig.raw or {}).get("estimated"):
            return  # meldt før (en beregnet lukking rettes av den ekte meldingen)
        sig.close_price, sig.close_profit = _f(price), _f(profit)
        sig.close_reason = reason[:32]
        sig.closed_at = sig.closed_at or datetime.now(timezone.utc)
        s.commit()
        strat, sid = reg.strategy(sig.strategy_id), sig.id
    await _send_close(acc, strat, sid)


def _r(v: float, d: int = 2) -> str:
    return f"{v:+.{d}f}".replace(".", ",").replace("-", "−") + " R"


def milestone_text(strat, acc, block: list, adds: list, total: list, start_no: int, all_adds: list = ()) -> str:
    """Oppsummering av de siste N lukkede tradene, sammenlignet med backtesten."""
    def _m(v):
        return telegram_bot._money(v, True)
    n = len(block)
    risk = [b.exec_risk for b in block if b.exec_risk]
    r1 = sum(risk) / len(risk) if risk else 0.0                     # snitt-risiko per trade i $
    usd = sum(b.close_profit or 0 for b in block) + sum(a.close_profit or 0 for a in adds)
    sum_r = usd / r1 if r1 else 0.0
    wins = sum(1 for b in block if (b.close_profit or 0) > 0)
    outs: dict[str, int] = {}
    for b in block:
        k = outcome(b.close_reason, b.close_profit); outs[k] = outs.get(k, 0) + 1
    o = " / ".join(f"{outs[k]} {k}" for k in guards.OUTCOME_ORDER if k in outs)
    eq = peak = dd = 0.0; streak = worst_streak = 0
    for b in block:
        eq += (b.close_profit or 0) / r1 if r1 else 0
        peak = max(peak, eq); dd = max(dd, peak - eq)
        streak = streak + 1 if (b.close_profit or 0) < 0 else 0; worst_streak = max(worst_streak, streak)
    touched = [b for b in block if b.manual_moves or (b.close_reason or "").upper() == "MANUAL"]
    first, last = guards.aware(block[0].closed_at), guards.aware(block[-1].closed_at)
    bt = strat.backtest or {}
    lines = [f"📊 <b>MILEPÆL · {n} TRADES</b>", trade_head(strat, acc),
             f"Trade {start_no}–{start_no + n - 1} · {first.astimezone(telegram_bot.OSLO):%d.%m}–{last.astimezone(telegram_bot.OSLO):%d.%m.%Y}",
             telegram_bot.LINE,
             f"💵 Resultat: <b>{_m(usd)} $</b> ({_r(sum_r, 1)})",
             f"🎯 Treff: {wins / n * 100:.0f} %" + (f" (backtest {bt['win']:.0f} %)" if "win" in bt else ""),
             f"📈 Snitt: {_r(sum_r / n)} per trade" + (f" (backtest {_r(bt['avg_r'])})" if "avg_r" in bt else ""),
             f"📋 {o}",
             f"🏆 Beste <b>{_m(max(b.close_profit or 0 for b in block))} $</b> · verste "
             f"<b>{_m(min(b.close_profit or 0 for b in block))} $</b>",
             f"📉 Maks DD: {_r(-dd, 1)} · lengste taprekke: {worst_streak}",
             (f"✋ Manuelle inngrep: {len(touched)} trade{'s' if len(touched) != 1 else ''} · "
              f"<b>{_m(sum(b.close_profit or 0 for b in touched))} $</b>") if touched else "✋ Ingen manuelle inngrep",
             telegram_bot.LINE]
    if {"p10", "p50", "p90"} <= set(bt):
        real = {"r10", "r50", "r90"} <= set(bt)
        if sum_r >= bt["p50"]:
            lines.append("🟢 <b>Som eller bedre enn backtesten</b>")
        elif real and sum_r >= bt["r50"]:
            lines.append("🟢 <b>Bedre enn den realistiske forventningen</b>, under backtesten")
        elif sum_r >= (bt["r10"] if real else bt["p10"]):
            lines.append("🟡 <b>Under forventet, men innenfor det normale</b>")
        else:
            lines.append("🔴 <b>Svakere enn 9 av 10 perioder" + (" selv i det realistiske scenariet</b>" if real else " i backtesten</b>"))
            lines.append("Følg med, men ikke endre noe ut fra én periode.")
        if real:
            ex = f" ≈ {_m(bt['r50'] * r1)} $" if r1 else ""
            lines.append(f"📝 <b>Forventning skrevet ned 02.12.2026</b> (live = 1/3 av backtest): "
                         f"<b>{_r(bt['r50'], 1)}</b>{ex}, 8 av 10 mellom {_r(bt['r10'], 1)} og {_r(bt['r90'], 1)}")
        lines.append(f"<i>Backtest per {n} trades: median {_r(bt['p50'], 1)}, "
                     f"8 av 10 mellom {_r(bt['p10'], 1)} og {_r(bt['p90'], 1)}</i>")
    t_usd = sum(b.close_profit or 0 for b in total) + sum(a.close_profit or 0 for a in all_adds if a.closed_at)
    t_risk = [b.exec_risk for b in total if b.exec_risk]
    t_r1 = sum(t_risk) / len(t_risk) if t_risk else 0
    lines += ["", f"Totalt siden start: {len(total)} trades · <b>{_m(t_usd)} $</b>"
              + (f" · snitt {_r(t_usd / t_r1 / len(total))}" if t_r1 and total else "")]
    return "\n".join(lines)


async def check_milestone(strat, acc) -> None:
    """Send milepæl når antall lukkede trades (etter siste /nullstill) går opp i report_every.
    Påfyll (NYSE-OD) teller ikke som egne trades, men resultatet deres er med, og meldingen venter til de er lukket."""
    n_every = strat.report_every
    cut = guards.count_from(acc)
    with SessionLocal() as s:
        q = s.query(Signal).filter(Signal.strategy_id == strat.id, Signal.account_id == acc.id)
        if cut:
            q = q.filter(Signal.exec_at >= cut)
        rows = q.order_by(Signal.closed_at.asc(), Signal.id.asc()).all()
        mains = [r for r in rows if r.closed_at and (r.raw or {}).get("kind") != "add"]
        adds = [r for r in rows if (r.raw or {}).get("kind") == "add"]
        if not mains or len(mains) % n_every:
            return
        if any(a.closed_at is None and a.exec_at for a in adds):
            return  # påfyll er fortsatt åpent: vent til det er lukket
        key = f"milestone:{strat.id}:{len(mains)}:{cut.isoformat() if cut else ''}"
        if get_setting(key) == "1":
            return
        set_setting(key, "1")
        block = mains[-n_every:]
        t0 = guards.aware(block[0].exec_at or block[0].received_at)
        badds = [a for a in adds if a.closed_at and guards.aware(a.exec_at or a.received_at) >= t0]
        s.expunge_all()
    text = milestone_text(strat, acc, block, badds, mains, len(mains) - n_every + 1, adds)
    await _tell(text, None, html_mode=True, kind="milepael")


async def record_modified(acc: Account, *, strategy: str, position: str, sl: str, tp: str,
                          old_sl: str = "", old_tp: str = "") -> None:
    """Du har flyttet SL og/eller TP selv i MT5 (EA-en ser forskjell fra det den satte)."""
    reg = registry.get()
    with SessionLocal() as s:
        sig = (s.query(Signal).filter(Signal.account_id == acc.id, Signal.exec_order_id == position[:64])
               .order_by(Signal.id.desc()).first())
        if not sig or sig.closed_at:
            return
        strat = reg.strategy(sig.strategy_id) or _strat_for(acc, strategy)
        prev_sl = _f(old_sl) if old_sl else sig.cur_sl if sig.cur_sl is not None else sig.exec_sl
        prev_tp = _f(old_tp) if old_tp else sig.cur_tp if sig.cur_tp is not None else sig.exec_tp
        new_sl, new_tp = _f(sl), _f(tp)
        e, sl0 = sig.exec_price, sig.exec_sl
        d = 1 if (sig.signal or "").upper() == "BUY" else -1
        risk = abs(e - sl0) if e is not None and sl0 is not None else 0

        def r_of(x):
            if not x or not risk:
                return ""
            r = d * (x - e) / risk
            return " (BE)" if abs(r) < 0.02 else f" ({r:+.2f} R)"

        def px(x):
            return "ingen" if not x else f"{x:g}"
        rows = []
        if new_sl is not None and (prev_sl is None or abs((new_sl or 0) - (prev_sl or 0)) > 1e-9):
            rows.append(f"🛑 SL: {px(prev_sl)} → <b>{px(new_sl)}</b>{r_of(new_sl)}")
        if new_tp is not None and (prev_tp is None or abs((new_tp or 0) - (prev_tp or 0)) > 1e-9):
            rows.append(f"🎯 TP: {px(prev_tp)} → <b>{px(new_tp)}</b>{r_of(new_tp)}")
        if not rows:
            return
        sig.manual_moves = (sig.manual_moves or 0) + 1
        sig.cur_sl, sig.cur_tp = new_sl, new_tp
        s.commit()
        head = [trade_head(strat, acc)] + ([m] if (m := mt5_line(acc)) else [])
        text = "\n".join(head + ["", f"✋ SL/TP FLYTTET MANUELT #{sig.id}", ""] + rows)
        reply_to = sig.telegram_message_id
    await _tell(text, reply_to, html_mode=True, kind="sl")


# ---------------------------------------------------------------------------
# Frittstaaende EA-er (f.eks. SMT-X1R og NYSE-OD) finner signalene selv i MT5.
# De henter ingen ordre fra Render, men melder status og handler hit slik at
# Telegram, /status og risikovaktene fortsatt fungerer. Handelen avhenger ikke
# av at Render svarer.
# ---------------------------------------------------------------------------

async def heartbeat(acc: Account, *, strategy: str = "", login: str = "", algo: str = "", vps: str = "",
                    balance: str = "", equity: str = "", positions: str = "", version: str = "",
                    conn: str = "", mgmt: str = "", abc: str = "", nb: str = "", halt: str = "") -> str:
    """Svar: "NONE", "cmd=close_all;reason=risk" eller "block=<grunn>" (ingen nye handler).
    Konto med news_bias: filter faar i tillegg ";bias=LONG;only=long" (se app/newsbias.py)."""
    strat = _strat_for(acc, strategy)
    if strategy and not strat:
        # Feil InpStrategyId: lagre ingen status for den (ellers blir den en «konto-EA» som senere
        # meldes OFFLINE), og stopp nye handler til id-en er rettet.
        key = f"unknown_strat:{acc.id}:{strategy[:32]}"
        now = guards.now_utc().timestamp()
        try:
            last = float(get_setting(key) or 0)
        except ValueError:
            last = 0.0
        if now - last > 6 * 3600:   # minst hver 6. time til det er rettet (f.eks. EA lagt på på nytt med standardverdier)
            set_setting(key, f"{now:.0f}")
            right = [s.id for s in registry.get().strategies_for(acc.id)]
            names, account_line = _who(acc, None)
            await _tell("\n".join([
                f"⚠️ FEIL STRATEGI-ID · {acc.name}", account_line, "",
                f"En EA melder seg som «{strategy[:32]}», som ikke hører til denne kontoen",
                "⛔ Den får ikke handle", "",
                f"👉 Sett InpStrategyId i EA-en til: {' eller '.join(right)}"]), kind="ea")
        return "block=ukjent strategi-id for denne noekkelen"
    if not await _check_login(acc, strat, login):
        return "block=ingen MT5-konto innlogget" if login == "0" else "block=feil MT5-konto for denne noekkelen"
    _touch(acc, strat, login=login, algo=algo, vps=vps, version=version)
    await _ea_seen(acc, strat, algo, conn)
    await _note_mgmt(acc, strat, mgmt)
    await _note_abc(acc, strat, abc)
    if strat and strat.rounds and (get_setting(f"ea_halt:{strat.id}") or "") != halt[:8]:
        set_setting(f"ea_halt:{strat.id}", halt[:8])
    # Balanse/equity/posisjoner gjelder hele kontoen; alle EA-ene paa kontoen melder det samme
    guards.update_state(acc, login=login, balance=balance, equity=equity, positions=positions,
                        algo=algo, vps=vps, version=version)
    if positions == "0":
        await _reconcile_closed(acc)
        await estimate_unknown(acc)
    alerts, flatten = guards.evaluate_account(acc)
    for a in alerts:
        await _tell(f"[{acc.name}] {a}", kind="risiko")
    await _lifecycle_update(acc)
    if flatten:
        return "cmd=close_all;reason=risk"
    why = guards.account_block(acc)
    if not why and strat:
        # Samme regler som /status viser: av, pauset, maks tap og maks trades per dag
        why = guards.strategy_block(strat, acc)
    newsbias.note_ea(strat, nb)
    return (f"block={why}" if why else "NONE") + newsbias.suffix(acc, strat)


def _strat_for(acc: Account, strategy: str):
    if (strategy or "").lower() == registry.MANUAL:
        return registry.get().manual(acc.id)
    strat = registry.get().strategy(strategy)
    return strat if strat and strat.account_id == acc.id else None


async def record_opened(acc: Account, *, strategy: str, symbol: str, side: str, position: str, price: str,
                        sl: str, tp: str, lot: str, risk: str, extra: dict) -> int | None:
    """EA-en har aapnet en handel paa egen hand. Lagres som et signal (FILLED) og vises i Telegram."""
    strat = _strat_for(acc, strategy)
    if not strat or not position:
        return None
    side = side.upper()
    canon = next((k for k, v in acc.symbols.items() if v == symbol), None) or \
        registry.canonical_symbol(symbol) or symbol
    now = datetime.now(timezone.utc)
    # Var grensen alt nådd da EA-en tok handelen? (påfyll er en del av en åpen handel og teller ikke)
    manual = strat.mode == "manual"
    over = guards.strategy_block(strat, acc) if extra.get("kind") != "add" and not manual else None
    with SessionLocal() as s:
        old = (s.query(Signal).filter(Signal.account_id == acc.id, Signal.exec_order_id == position[:64])
               .order_by(Signal.id.desc()).first())
        if old:
            return old.id  # meldt foer (EA-en proevde paa nytt)
        sig = Signal(instrument=canon, indicator=strat.name, signal=side, price=_f(price), timeframe="1",
                     bar_time=str(extra.get("bar_time") or ""), source_ip="mt5-ea", status="APPROVED",
                     decided_at=now, raw=dict(extra, source="ea", strategy=strat.id, symbol=symbol),
                     exec_status="FILLED", exec_order_id=position[:64], exec_at=now, exec_price=_f(price),
                     exec_sl=_f(sl), exec_tp=_f(tp), exec_lot=_f(lot), exec_risk=_f(risk),
                     strategy_id=strat.id, account_id=acc.id, event="entry", mt5_symbol=symbol, magic=strat.magic,
                     login=_login_now(acc))
        s.add(sig)
        s.commit()
        sig_id = sig.id
        r = sig.exec_risk
        icon = "🟢" if side == "BUY" else "🔴"
        rr = strat.rr
        e_, sl_, tp_ = _f(price), _f(sl), _f(tp)
        if e_ and sl_ and tp_ and abs(e_ - sl_) > 0:
            rr = round(abs(tp_ - e_) / abs(e_ - sl_), 1)  # faktisk RR fra EA-ens SL/TP
        pct = f" ({_e(extra['risk_pct'])} %)" if extra.get("risk_pct") else ""
        half = "\n<i>Halvert risiko etter drawdown</i>" if extra.get("halved") == "1" else ""
        risk_line = f"💰 Risiko: <b>{r:.0f} $</b>{pct}\n🏁 Mål: <b>{r * rr:.0f} $</b> (1:{rr:g}){half}" if r else ""
        if r and tp_ == 0:
            risk_line = f"💰 Risiko: <b>{r:.0f} $</b>{pct}\n🏁 Ingen fast TP (trailing SL){half}"
            tp = "ingen"
        sig.cur_sl, sig.cur_tp = _f(sl), _f(tp) if tp != "ingen" else 0.0
        info = ""
        if extra.get("strength"):
            info += f"Styrke: {extra['strength']} %"
        if extra.get("sweeper"):
            info += f"{' | ' if info else ''}Sweep: {extra['sweeper']}"
        if extra.get("range_lo") and extra.get("range_hi"):
            info += f"{chr(10) if info else ''}Range: {extra['range_lo']} – {extra['range_hi']}"
        if extra.get("rs_bp"):
            info += f"{chr(10) if info else ''}NAS vs US500: {float(extra['rs_bp']):+.1f} bp"
        if extra.get("setup") in ("A", "B", "C") and extra.get("abc") == "1":  # bare EA-er med A/B/C-risiko
            why = [w for w, k in (("SMT-bias", "bias"), ("1H-sone", "zone"), ("London", "lon")) if extra.get(k) == "1"]
            info += (f"{chr(10) if info else ''}Oppsett: {extra['setup']}"
                     + (f" ({' + '.join(why)})" if why else ""))
        if extra.get("risk_pct") and not r:
            info += f"{chr(10) if info else ''}Risiko: {extra['risk_pct']} % av balansen"
        title = "➕ PÅFYLL" if extra.get("kind") == "add" else "✅ TRADE TATT"
        head = trade_head(strat, acc) + (f"\n{m}" if (m := mt5_line(acc)) else "")
        parts = [head, f"<b>{title} #{sig_id}</b>",
                 f"{icon} {side} {sig.exec_lot or 0:g} lot - <code>{_e(symbol)}</code>",
                 f"📍 Entry: {_e(price)}\n🛑 SL: {_e(sl)}\n🎯 TP: {_e(tp)}"]
        if extra.get("kind") == "add":
            parts.append("<i>Påfyll ved +2R: samme SL (entry) og TP som hovedtraden</i>")
        if risk_line:
            parts.append(risk_line)
        if info:
            parts.append(_e(info))
        if extra.get("kind") != "add" and not manual and (nbl := newsbias.trade_lines(acc, strat)):
            parts.append(nbl)
        parts.append(f"Ticket: {_e(position)}")
        if over:
            parts.append(f"⚠️ <b>Tatt selv om grensen var nådd</b>\n{_e(over)}")
        text = "\n\n".join(parts)
        sig.exec_message = text[:500]
        s.commit()
    log.info("EA-handel #%s: %s", sig_id, text.replace("\n", " | "))
    chat = telegram_bot.owner_chat_id()
    if telegram_bot.enabled() and chat and telegram_bot.wants("handel"):
        res = await telegram_bot.call("sendMessage", chat_id=chat, text=text, parse_mode="HTML")
        if isinstance(res, dict) and res.get("ok"):
            with SessionLocal() as s:
                row = s.get(Signal, sig_id)
                row.telegram_message_id = res["result"]["message_id"]
                s.commit()
    return sig_id


async def _config_change(acc: Account, strat, eid: str, text: str, version: str, login: str) -> bool:
    """EA-en startet med annen modus/risiko enn sist: «Endring i EA» med fra/til."""
    cfg = re.search(r"Modus (\w+), risiko ([\d.]+) %", text)
    if not cfg:
        return False
    now_cfg = f"{cfg.group(1)}, risiko {float(cfg.group(2)):g} %"
    old = get_setting(f"ea_cfg:{eid}")
    set_setting(f"ea_cfg:{eid}", now_cfg)
    if not old or old == now_cfg:
        return False
    ea = re.match(r"\s*([A-Za-z-]+) v", text)
    num = acc_num(acc)
    lines = [f"{num} <b>Endring i EA</b>".strip(), "",
             f"[{_e(strat.name if strat else '?')} · {_e(acc.name)}]", "",
             f"{_e(ea.group(1) if ea else 'EA')} v{_e(version)}",
             f"startet på konto {_e(login or acc.login or '?')}.", "",
             "Fra:", _e(old), "", "Til:", _e(now_cfg)]
    await _tell("\n".join(lines), html_mode=True, kind="ea")
    return True


async def record_event(acc: Account, *, strategy: str, text: str) -> None:
    """Fri tekst fra EA-en (oppstart, hoppet over signal, egen tapsgrense ...) til Telegram."""
    m = re.search(r"v([\d.]+)(?: \([^)]*\))? startet", text)
    k = re.search(r"startet paa konto (\d+)", text)
    if m and k and (k.group(1) == "0" or (acc.login and k.group(1) != acc.login)):
        return  # feil eller ingen konto: heartbeaten sier fra, ingen ONLINE
    if m and strategy and not _strat_for(acc, strategy):
        return  # feil InpStrategyId: heartbeaten sier fra, ingen ONLINE for hele kontoen
    if m:
        bars = re.search(r"Leste (\d+)/(\d+) 1M-bars", text)
        extra = [f"📊 Leste {bars.group(1)}/{bars.group(2)} 1M-bars"] if bars else []
        strat = _strat_for(acc, strategy)
        eid = _eid(acc, strat)
        await _config_change(acc, strat, eid, text, m.group(1), k.group(1) if k else "")
        _clear_login_warning(acc)
        # EA-en lever: oppdater «sist sett» FØR ONLINE sendes. _went_online fjerner «borte»-merket og venter
        # så på Telegram (kø med 1,1 s mellom meldinger). Ble «sist sett» oppdatert først etterpå, kunne
        # EA-vakta i mellomtiden melde en falsk OFFLINE rett etter ONLINE.
        with SessionLocal() as s:
            st = s.get(EAState, eid)
            if st:
                st.last_seen = guards.now_utc()
                s.commit()
        await _went_online(acc, strat, m.group(1), extra)
        return
    strat = _strat_for(acc, strategy)
    head = tag(strat, acc) if strat else f"[{acc.name}]"
    num = acc_num(acc)
    if lifecycle.DISABLED.search(text):
        await _trade_disabled(acc)
        return
    add = re.match(r"\+([\d.]+)R naadd: paafyll ([\d.]+) lot, SL flyttet til entry ([\d.]+)", text)
    if add:
        await _tell(_risk_event(acc, strat, "📈 RISIKOSTYRING", [
            f"🎯 +{add.group(1)}R nådd", "",
            f"➕ Påfyll: {add.group(2)} lot", f"🛡 SL flyttet til entry: {add.group(3)}", "",
            "<i>Hovedtraden er nå risikofri</i>"]), html_mode=True, kind="handel")
        return
    nb = re.match(r"SL flyttet til entry, men ikke paafyll: (.*)", text, re.S)
    if nb:
        await _tell(_risk_event(acc, strat, "📈 RISIKOSTYRING", [
            "🛡 SL flyttet til entry", f"⛔ Ikke påfyll: {_e(_norsk(nb.group(1)))}"]), html_mode=True, kind="handel")
        return
    stop = re.match(r"(Dagsstopp|Kontostopp|Lukker ALLE posisjoner): (.*)", text, re.S)
    if stop:
        icon = "🚨" if stop.group(1).startswith("Lukker") else "🛑"
        await _tell(_risk_event(acc, strat, f"{icon} {stop.group(1).upper()}",
                                [_e(_norsk(stop.group(2)))]), html_mode=True, kind="risiko")
        return
    goal = re.match(r"Mål nådd: (.*)", text, re.S)
    if goal:
        await _tell(_risk_event(acc, strat, "🏆 MÅLET ER NÅDD", [_e(goal.group(1))]), html_mode=True, kind="konto")
        return
    fault = re.match(r"Feil: (.*)", text, re.S)
    if fault:
        await _tell(_risk_event(acc, strat, "⚠️ FEIL I EA-EN", [_e(fault.group(1))]), html_mode=True, kind="ea")
        return
    nd = re.match(r"Ingen [\w-]+-trade i dag: (.*)", text, re.S)
    if nd:
        who = f"{strat.name} · {acc.name}" if strat else acc.name
        await _tell("\n".join(([num] if num else []) +
                               [f"📭 {who}", "", "Ingen trade i dag", f"Grunn: {_norsk(nd.group(1))}"])[:1000], kind="hopp")
        return
    sk = re.match(r"Signal (KJOEP|SALG) (\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}) ble ikke tatt: (.*)", text, re.S)
    if sk:
        await _tell(_skip_msg(head, sk.group(1) == "KJOEP", sk.group(2), _norsk(sk.group(3))), kind="hopp")
        return
    icon = "📭 " if text.startswith("Ingen") else "⏭ " if text.startswith("Signal hoppet over") else \
        "⚠️ " if text.startswith("Ordre feilet") else "🛑 " if text.startswith("Hard-stopp") else ""
    kind = "risiko" if icon == "🛑 " else "hopp" if icon in ("📭 ", "⏭ ", "⚠️ ") else ""
    await _tell((f"{num}\n" if num else "") + f"{icon}{head} {_norsk(text)}"[:1000], kind=kind)


def _risk_event(acc: Account, strat, title: str, body: list[str]) -> str:
    """Risikostyring fra EA-en (påfyll, SL til entry, stopp) i samme stil som handelsvarslene."""
    head = [trade_head(strat, acc)] if strat else [f"{acc_num(acc)} [{_e(acc.name)}]".strip()]
    if (m := mt5_line(acc)):
        head.append(m)
    return "\n".join(head + ["", f"<b>{title}</b>", ""] + body)


async def _trade_disabled(acc: Account) -> None:
    """MT5: «trade disabled» (10017). Kontoen er stengt (FTMO bestått/strøket): én melding, ingen feilspam."""
    msg = lifecycle.trade_disabled(acc)
    if msg:
        num = acc_num(acc)
        await _tell((f"{num}\n" if num else "") + msg, html_mode=True, kind="konto")


async def _lifecycle_update(acc: Account) -> None:
    for a in lifecycle.update(acc):
        num = acc_num(acc)
        await _tell((f"{num}\n" if num else "") + a, html_mode=True, kind="konto")
