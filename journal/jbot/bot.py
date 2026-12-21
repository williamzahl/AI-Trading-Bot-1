"""Telegram-boten for trade-journalen (egen bot, egen token).

Lag boten hos @BotFather og sett JOURNAL_TELEGRAM_BOT_TOKEN i Render.
Første som sender /start blir eier (eller sett JOURNAL_TELEGRAM_CHAT_ID).

Flyt for én trade (knapper, under 30 sek for det obligatoriske):
  plan -> setup -> følelse -> karakter -> sjekkliste -> [steg 1-5 med bilde/tekst/tale]
  -> [taper: hva gikk galt, hvilket punkt brøt jeg, hva gjør jeg annerledes] -> notat -> PDF
"""
import asyncio
import hashlib
import html
import json
import logging
import os
from datetime import timedelta

import httpx

from jbot import config
from jbot.db import get_setting, set_setting
from jbot import store, texts as T

log = logging.getLogger("journal")
API = "https://api.telegram.org/bot{token}/{method}"
FILE_API = "https://api.telegram.org/file/bot{token}/{path}"
WEBHOOK_PATH = "/telegram/webhook"
OWNER_KEY = "journal_owner_chat_id"
ACTIVE_KEY = "journal_active_trade"

HELP = ("📒 <b>Trade-journal</b>\n\n"
        "Når en trade lukkes i MT5 får du en melding med en gang. Trykk <b>📝 Journal nå</b> og svar med knappene.\n"
        "Tapere kan ikke hoppes over: jeg maser til de er journalført.\n"
        "Du kan skrive egne tanker når som helst mellom knappene, f.eks. etter «rolig». De lagres med traden.\n\n"
        "/journal – dagens trades og status\n"
        "/mangler – alle trades uten journal\n"
        "/trade SYMBOL long|short ENTRY EXIT P/L – manuell trade (ATAS, MNQ, MES …), f.eks.\n"
        "   <code>/trade MNQ short 21512 21480 +64 sl=21525 tp=21440 lot=2</code>\n"
        "/uke – ukesrapport nå (kommer også søndag 18:00)\n"
        "/pdf NR – send PDF-en for en trade på nytt\n"
        "/pdfer [ÅÅÅÅ-MM] – alle PDF-er for en måned\n"
        "/avbryt – sett journalen du holder på med på vent\n"
        "/slett NR – fjern en testtrade fra journalen\n"
        "/ai NR [fable] – ny AI-vurdering av en trade (Fable = grundigere)\n\n"
        "Påminnelser: etter 15 min og 1 time, liste kl. 22:00 over det som mangler. Ingen mas i helgen.")


# ---------------------------------------------------------------- Telegram

def token() -> str:
    return os.getenv("JOURNAL_TELEGRAM_BOT_TOKEN", "").strip()


def enabled() -> bool:
    return bool(token())


def webhook_secret() -> str:
    return hashlib.sha256(("journal:" + os.getenv("JOURNAL_KEY", "") + token()).encode()).hexdigest()


def owner_chat_id() -> str | None:
    return os.getenv("JOURNAL_TELEGRAM_CHAT_ID", "").strip() or get_setting(OWNER_KEY)


async def call(method: str, files: dict | None = None, **payload) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        if files:
            data = {k: (v if isinstance(v, str) else json.dumps(v)) for k, v in payload.items()}
            r = await client.post(API.format(token=token(), method=method), data=data, files=files)
        else:
            r = await client.post(API.format(token=token(), method=method), json=payload)
    try:
        data = r.json()
    except ValueError:
        data = {"ok": False, "description": r.text[:200]}
    if not data.get("ok"):
        log.warning("Journalbot %s feilet: %s", method, data.get("description"))
    return data


async def send(text: str, buttons: list | None = None, chat_id: str | None = None, silent: bool = False) -> dict:
    chat = chat_id or owner_chat_id()
    if not (enabled() and chat):
        return {}
    payload = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True,
               "disable_notification": silent}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    return await call("sendMessage", **payload)


async def edit(chat_id, message_id, text: str, buttons: list | None = None) -> None:
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text[:4000], "parse_mode": "HTML"}
    payload["reply_markup"] = {"inline_keyboard": buttons or []}
    await call("editMessageText", **payload)


async def download(file_id: str) -> bytes | None:
    info = await call("getFile", file_id=file_id)
    path = (info.get("result") or {}).get("file_path")
    if not path:
        return None
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.get(FILE_API.format(token=token(), path=path))
    return r.content if r.status_code == 200 else None


async def image(ref: str) -> bytes | None:
    """Bilde fra databasen (lastet opp på nettsiden) eller fra Telegram."""
    if ref.startswith("db:"):
        got = store.image_bytes(ref)
        return got[0] if got else None
    return await download(ref)


async def setup_webhook() -> None:
    if not enabled():
        log.info("Journalbot ikke konfigurert (JOURNAL_TELEGRAM_BOT_TOKEN mangler)")
        return
    if not config.PUBLIC_URL:
        log.warning("PUBLIC_URL mangler; kan ikke sette webhook for journalboten")
        return
    res = await call("setWebhook", url=config.PUBLIC_URL + WEBHOOK_PATH, secret_token=webhook_secret(),
                     allowed_updates=["message", "callback_query"])
    log.info("Journalbot-webhook satt: %s", res.get("ok"))
    await call("setMyCommands", commands=[
        {"command": "journal", "description": "Dagens trades og status"},
        {"command": "mangler", "description": "Trades uten journal"},
        {"command": "trade", "description": "Manuell trade: SYMBOL long|short ENTRY EXIT P/L"},
        {"command": "uke", "description": "Ukesrapport"},
        {"command": "pdfer", "description": "PDF-er for en måned"},
        {"command": "avbryt", "description": "Sett journalen på vent"},
        {"command": "slett", "description": "Fjern en testtrade: /slett NR"},
        {"command": "hjelp", "description": "Hjelp"}])


# ---------------------------------------------------------------- tekst

def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def num(x, nd=5) -> str:
    if x is None:
        return "-"
    s = f"{x:.{nd}f}".rstrip("0").rstrip(".")
    return s


def money(t) -> str:
    if t.pnl is None:
        return "?"
    return f"{'+' if t.pnl >= 0 else ''}{t.pnl:,.2f}".replace(",", " ") + (f" {esc(t.currency)}" if t.currency else "")


def who(t) -> str:
    if t.source == "manual":
        return "manuell (/trade)"
    if t.magic:
        return f"EA magic {t.magic}" + (f" · {esc(t.comment)}" if t.comment else "")
    return "manuell i MT5"


def trade_card(t) -> str:
    icon = "🔴" if t.loser else "🟢" if (t.pnl or 0) > 0 else "⚪"
    when = store.oslo(t.closed_at)
    dur = ""
    if t.opened_at and t.closed_at:
        m = int((store.aware(t.closed_at) - store.aware(t.opened_at)).total_seconds() // 60)
        dur = f" · {m // 60} t {m % 60} min" if m >= 60 else f" · {m} min"
    acc = f"Konto {esc(t.account)} · " if t.source == "mt5" else ""
    return (f"{icon} <b>#{t.id} {esc(t.symbol)} {esc(t.side)}</b> {money(t)}\n"
            f"{acc}{who(t)}\n"
            f"Lot {num(t.lot, 2)} · entry {num(t.entry)} → exit {num(t.exit)}\n"
            f"SL {num(t.sl)} · TP {num(t.tp)}\n"
            f"Lukket {when.strftime('%d.%m %H:%M') if when else '-'}{dur}")


def close_buttons(t) -> list:
    row = [{"text": "📝 Journal nå", "callback_data": f"j:{t.id}:start"},
           {"text": "🕒 Senere", "callback_data": f"j:{t.id}:later"}]
    if not t.loser:
        row.append({"text": "⏭ Hopp over", "callback_data": f"j:{t.id}:skip"})
    return [row]


def _grid(items, prefix, per_row=3):
    rows, row = [], []
    for key, text in items:
        row.append({"text": text, "callback_data": f"{prefix}:{key}"})
        if len(row) == per_row:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


# ---------------------------------------------------------------- flyt

def _next_stage(t, after: str) -> str:
    order = ["plan", "setup", "emotion", "grade", "checklist", "full"]
    if after in order[:-1]:
        return order[order.index(after) + 1]
    if after == "full_yes":
        return "step1"
    if after.startswith("step") and after != "step5":
        return f"step{int(after[4:]) + 1}"
    if after in ("full_no", "step5"):
        return "wrong" if t.loser else "notes"
    if after == "wrong":
        return "broke"
    if after == "broke":
        return "differently"
    if after == "differently":
        return "notes"
    return "finish"


def _checklist_buttons(t) -> list:
    cl = t.checklist or {}
    rows = [[{"text": ("✅ " if cl.get(k) else "⬜ ") + no, "callback_data": f"j:{t.id}:chk:{k}"}]
            for k, no, _ in T.CHECKLIST]
    rows.append([{"text": "Ferdig ▶", "callback_data": f"j:{t.id}:chkdone"}])
    return rows


def _step_buttons(t, n: int) -> list:
    return [[{"text": "Neste ▶" if n < 5 else "Ferdig med stegene ▶", "callback_data": f"j:{t.id}:stepnext:{n}"},
             {"text": "Hopp over steg", "callback_data": f"j:{t.id}:stepnext:{n}"}]]


async def ask(t) -> None:
    """Send spørsmålet for t.stage."""
    tid, stg, head = t.id, t.stage, f"#{t.id} {esc(t.symbol)} {esc(t.side)} {money(t)}"
    if stg == "plan":
        await send(f"📝 {head}\n\n<b>Fulgte du planen?</b>",
                   [[{"text": "✅ Ja", "callback_data": f"j:{tid}:plan:y"}, {"text": "❌ Nei", "callback_data": f"j:{tid}:plan:n"}]])
    elif stg == "setup":
        await send("<b>Setup?</b>", _grid(T.SETUPS, f"j:{tid}:setup"))
    elif stg == "emotion":
        await send("<b>Følelse da du gikk inn?</b>", _grid(T.EMOTIONS, f"j:{tid}:emo"))
    elif stg == "grade":
        await send("<b>Karakter på utførelsen</b> (1 = dårlig, 5 = perfekt)",
                   _grid([(str(i), str(i)) for i in range(1, 6)], f"j:{tid}:grade", per_row=5))
    elif stg == "checklist":
        await send("<b>Sjekkliste</b>: trykk på det som var oppfylt, så Ferdig.", _checklist_buttons(t))
    elif stg == "full":
        await send("<b>Full case steg for steg?</b>\n15 min → 5 min → 1 min MES/MNQ → heatmap → entry, "
                   "med skjermbilde og kort tekst for hvert steg.",
                   [[{"text": "📷 Ja, full case", "callback_data": f"j:{tid}:full:y"},
                     {"text": "Nei, kort", "callback_data": f"j:{tid}:full:n"}]])
    elif stg.startswith("step"):
        n = int(stg[4:])
        _, heading, hint, *_ = T.STEPS[n]
        await send(f"📷 <b>Steg {n}/5 · {heading}</b>\n{hint}\n\n"
                   "Send skjermbilde (bildetekst = forklaring under bildet) og/eller tekst, "
                   "én linje per punkt: <i>hva jeg så -&gt; hva det betyr</i>. Talemelding går også.",
                   _step_buttons(t, n))
    elif stg == "wrong":
        await send("🔴 <b>Hva gikk galt?</b> Skriv kort (eller talemelding).")
    elif stg == "broke":
        items = [(k, no) for k, no, _ in T.CHECKLIST] + [("none", "Ingen, setupen var gyldig")]
        await send("<b>Hvilket punkt i sjekklisten brøt du?</b>", _grid(items, f"j:{tid}:broke", per_row=1))
    elif stg == "differently":
        await send("<b>Hva gjør du annerledes neste gang?</b>")
    elif stg == "notes":
        await send("<b>Noe mer?</b> Skriv et notat eller send talemelding/bilde, eller trykk Ferdig.",
                   [[{"text": "✅ Ferdig, lag PDF", "callback_data": f"j:{tid}:finish"}]])


async def advance(tid: int, after: str, **fields) -> None:
    t = store.get(tid)
    if not t:
        return
    stage = _next_stage(t, after)
    t = store.save(tid, stage=stage, last_activity_at=store.now_utc(), **fields)
    if stage == "finish":
        await finish(tid)
    else:
        await ask(t)


async def start_flow(tid: int) -> None:
    t = store.get(tid)
    if not t:
        await send("Fant ikke traden.")
        return
    if t.jstate == "done":
        await send(f"#{tid} er allerede journalført. /pdf {tid} sender PDF-en.")
        return
    set_setting(ACTIVE_KEY, str(tid))
    stage = t.stage if t.jstate == "active" and t.stage else "plan"
    t = store.save(tid, jstate="active", stage=stage, last_activity_at=store.now_utc())
    await ask(t)


_tasks: set = set()


def spawn(coro) -> None:
    """Bakgrunnsjobb som ikke blir søppelsamlet før den er ferdig."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _photos(t, per_step: int) -> dict[str, list[bytes]]:
    photos: dict[str, list[bytes]] = {}
    for k, s in (t.steps or {}).items():
        for fid in s.get("photos", [])[:per_step]:
            b = await image(fid)
            if b:
                photos.setdefault(k, []).append(b)
    return photos


async def _store_pdf(tid: int, photos: dict[str, list[bytes]]):
    """Bygg og lagre PDF-en. Returnerer (navn, data, måned) eller None."""
    from jbot import pdf as P
    t = store.get(tid)
    try:
        data = await asyncio.to_thread(P.build_pdf, t, {k: v[:3] for k, v in photos.items()})
    except Exception:
        log.exception("Journal-PDF feilet for #%s", tid)
        return None
    name = P.file_name(t)
    month = store.oslo(t.closed_at).strftime("%Y-%m") if t.closed_at else store.now_utc().strftime("%Y-%m")
    store.save(tid, pdf=data, pdf_name=name, pdf_month=month, pdf_sha=hashlib.sha256(data).hexdigest())
    return name, data, month


async def run_ai(tid: int, photos: dict[str, list[bytes]] | None = None, use_model: str | None = None):
    """Kjør AI-vurderingen og lagre den. Returnerer dict eller None."""
    from jbot import ai
    if not ai.enabled():
        return None
    t = store.get(tid)
    if photos is None:
        photos = await _photos(t, 4)
    d = await ai.review(t, photos, use_model=use_model)
    if d:
        store.save(tid, ai_review=d, ai_model=str(d.get("_model") or ""), ai_at=store.now_utc())
    return d


async def rerun_ai(tid: int, use_model: str | None = None) -> None:
    """/ai NR eller knappen på nettsiden: ny vurdering, ny PDF, kort svar i Telegram."""
    from jbot import ai
    t = store.get(tid)
    photos = await _photos(t, 4)
    d = await run_ai(tid, photos, use_model=use_model)
    if not d:
        await send(f"⚠️ AI-vurderingen for #{tid} feilet. Prøv igjen senere.", silent=True)
        return
    if store.get(tid).jstate == "done":
        await _store_pdf(tid, photos)
    await send(f"#{tid} {esc(t.symbol)} {money(t)}\n" + ai.short_text(d), silent=True)


async def finish(tid: int) -> None:
    from jbot import ai
    t = store.save(tid, jstate="done", stage="", done_at=store.now_utc())
    if get_setting(ACTIVE_KEY) == str(tid):
        set_setting(ACTIVE_KEY, "")
    await send(f"✅ #{tid} journalført. " + ("Lager AI-vurdering og PDF (ca. 1 min) …" if ai.enabled()
                                              else "Lager PDF …"), silent=True)
    photos = await _photos(t, 4)
    d = await run_ai(tid, photos)
    got = await _store_pdf(tid, photos)
    if not got:
        await send(f"⚠️ PDF-en for #{tid} feilet, men journalen er lagret.")
    else:
        name, data, month = got
        await send_pdf(tid, name, data, caption=f"📄 #{tid} {t.symbol} {t.side} {money(t)} · mappe {month}")
    if d:
        await send(ai.short_text(d), silent=True)


async def send_pdf(tid: int, name: str, data: bytes, caption: str = "") -> None:
    chat = owner_chat_id()
    if not (enabled() and chat):
        return
    await call("sendDocument", files={"document": (name, data, "application/pdf")}, chat_id=chat,
               caption=caption[:1000], parse_mode="HTML", disable_notification="true")


# ---------------------------------------------------------------- hendelser

async def notify_import(tid: int, status: str) -> None:
    """Kort melding når en PDF fra PC-en er lagt inn."""
    from jbot import ai
    t = store.get(tid)
    if not t:
        return
    how = "koblet til MT5-traden" if status == "matched" else "lagt inn som ny trade"
    text = f"📥 <b>PDF importert</b> ({esc(t.pdf_name)}), {how}\n" + trade_card(t)
    if t.ai_review:
        text += "\n\n" + ai.short_text(t.ai_review)
    await send(text[:4000], silent=True)


async def notify_closed(tid: int) -> None:
    """Kalles når en trade akkurat er lukket."""
    if not (enabled() and owner_chat_id()) or not store.claim_notify(tid):
        return
    t = store.get(tid)
    extra = "\n\n⚠️ <b>Taper: kan ikke hoppes over.</b>" if t.loser else ""
    await send("📒 <b>Trade lukket</b>\n" + trade_card(t) + extra, close_buttons(t))


async def on_callback(cq: dict) -> None:
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id, mid = msg.get("chat", {}).get("id"), msg.get("message_id")
    await call("answerCallbackQuery", callback_query_id=cq.get("id"))
    parts = data.split(":")
    if len(parts) < 3 or parts[0] != "j" or not parts[1].isdigit():
        return
    tid, act, arg = int(parts[1]), parts[2], (parts[3] if len(parts) > 3 else "")
    t = store.get(tid)
    if not t:
        return
    old_text = esc(msg.get("text") or "")

    async def done_q(answer: str):
        if chat_id and mid:
            await edit(chat_id, mid, f"{old_text}\n→ <b>{esc(answer)}</b>")

    if act == "start":
        await start_flow(tid)
    elif act == "later":
        await done_q("Senere")
        await send("🕒 OK, jeg minner deg på det.", silent=True)
    elif act == "skip":
        if t.loser:
            await send("🔴 Tapere kan ikke hoppes over. Trykk 📝 Journal nå.", close_buttons(t))
            return
        store.save(tid, jstate="skipped", stage="")
        await done_q("Hoppet over")
    elif t.jstate != "active":
        await start_flow(tid)  # knapp fra en gammel melding: fortsett der vi var
    elif act == "plan" and t.stage == "plan":
        await done_q("Ja" if arg == "y" else "Nei")
        await advance(tid, "plan", followed_plan=(arg == "y"))
    elif act == "setup" and t.stage == "setup":
        await done_q(T.label(T.SETUPS, arg))
        await advance(tid, "setup", setup=arg)
    elif act == "emo" and t.stage == "emotion":
        await done_q(T.label(T.EMOTIONS, arg))
        await advance(tid, "emotion", emotion=arg)
    elif act == "grade" and t.stage == "grade":
        await done_q(f"{arg}/5")
        await advance(tid, "grade", grade=int(arg) if arg.isdigit() else None)
    elif act == "chk" and t.stage == "checklist":
        cl = dict(t.checklist or {})
        cl[arg] = not cl.get(arg)
        t = store.save(tid, checklist=cl, last_activity_at=store.now_utc())
        await call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid,
                   reply_markup={"inline_keyboard": _checklist_buttons(t)})
    elif act == "chkdone" and t.stage == "checklist":
        cl = {k: bool((t.checklist or {}).get(k)) for k, _, _ in T.CHECKLIST}
        yes = sum(cl.values())
        await done_q(f"{yes}/{len(cl)} oppfylt")
        await advance(tid, "checklist", checklist=cl)
    elif act == "full" and t.stage == "full":
        await done_q("Full case" if arg == "y" else "Kort")
        await advance(tid, "full_yes" if arg == "y" else "full_no")
    elif act == "stepnext" and t.stage == f"step{arg}":
        if chat_id and mid:
            await call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid, reply_markup={"inline_keyboard": []})
        await advance(tid, f"step{arg}")
    elif act == "broke" and t.stage == "broke":
        await done_q("Ingen" if arg == "none" else T.check_no(arg))
        await advance(tid, "broke", broke=arg)
    elif act == "finish" and t.stage == "notes":
        if chat_id and mid:
            await call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid, reply_markup={"inline_keyboard": []})
        await finish(tid)


def _active():
    v = get_setting(ACTIVE_KEY)
    if not v or not v.isdigit():
        return None
    t = store.get(int(v))
    return t if t and t.jstate == "active" else None


async def on_content(msg: dict) -> None:
    """Tekst, bilde eller tale som svar i en journal-flyt."""
    t = _active()
    if not t:
        await send("Ingen journal er åpen nå. /mangler viser hva som venter, /hjelp for kommandoer.")
        return
    text = (msg.get("text") or msg.get("caption") or "").strip()
    photo = None
    if msg.get("photo"):
        photo = msg["photo"][-1]["file_id"]  # største versjon
    elif (msg.get("document") or {}).get("mime_type", "").startswith("image/"):
        photo = msg["document"]["file_id"]
    voice = bool(msg.get("voice") or msg.get("audio"))
    stg = t.stage
    now = store.now_utc()

    if stg.startswith("step"):
        n = stg[4:]
        steps = {k: dict(v) for k, v in (t.steps or {}).items()}
        s = steps.setdefault(n, {"texts": [], "captions": [], "photos": [], "voices": 0})
        if photo:
            s["photos"] = s.get("photos", []) + [photo]
            s["captions"] = s.get("captions", []) + [text if msg.get("caption") else ""]
        elif text:
            s["texts"] = s.get("texts", []) + [text]
        if voice:
            s["voices"] = s.get("voices", 0) + 1
            s["voice_ids"] = s.get("voice_ids", []) + [(msg.get("voice") or msg.get("audio"))["file_id"]]
        store.save(t.id, steps=steps, last_activity_at=now)
        got = f"{len(s.get('photos', []))} bilde, {sum(len(x.splitlines()) for x in s.get('texts', []))} punkt" \
              + (f", {s['voices']} tale" if s.get("voices") else "")
        await send(f"✓ Steg {n}: {got}", _step_buttons(t, int(n)), silent=True)
    elif stg in ("wrong", "differently"):
        val = text or ("(talemelding)" if voice else "")
        if not val:
            await send("Skriv kort tekst eller send en talemelding.")
            return
        old = getattr(t, stg)
        await advance(t.id, stg, **{stg: (old + "\n" + val).strip() if old else val})
    elif stg == "notes":
        notes = "\n".join(x for x in (t.notes, text) if x)
        steps = t.steps or {}
        if photo:  # bilde som notat legges på entry-steget
            steps = {k: dict(v) for k, v in steps.items()}
            s = steps.setdefault("5", {"texts": [], "captions": [], "photos": [], "voices": 0})
            s["photos"] = s.get("photos", []) + [photo]
            s["captions"] = s.get("captions", []) + [text]
            notes = t.notes
        store.save(t.id, notes=notes, steps=steps, voices=t.voices + (1 if voice else 0), last_activity_at=now)
        await send("✓ Lagt til. Mer, eller trykk Ferdig.",
                   [[{"text": "✅ Ferdig, lag PDF", "callback_data": f"j:{t.id}:finish"}]], silent=True)
    elif text or voice:
        # Fri tanke mellom knappene, f.eks. etter «rolig»: lagres og knyttes til forrige svar.
        about = T.THOUGHT_ABOUT.get(stg, "Generelt")
        th = list(t.thoughts or []) + [{"about": about, "text": text or "(talemelding)",
                                         "at": now.isoformat(timespec="seconds")}]
        store.save(t.id, thoughts=th, voices=t.voices + (1 if voice else 0), last_activity_at=now)
        await send(f"✓ Notert ({about.lower()}). Skriv mer, eller svar med knappene under.", silent=True)
        await ask(store.get(t.id))
    else:
        await send("Svar med knappene over 👆")
        await ask(t)


async def handle_update(update: dict) -> None:
    owner = owner_chat_id()
    if "callback_query" in update:
        cq = update["callback_query"]
        if str((cq.get("message") or {}).get("chat", {}).get("id", "")) != str(owner or ""):
            return
        await on_callback(cq)
        return
    msg = update.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    parts = (msg.get("text") or "").strip().split()
    cmd = parts[0].split("@")[0].lower() if parts and parts[0].startswith("/") else ""

    if cmd == "/start":
        if not owner:
            set_setting(OWNER_KEY, chat_id)
            await send("✅ Du er registrert som eier av journalboten.\n\n" + HELP, chat_id=chat_id)
        elif owner == chat_id:
            await send(HELP, chat_id=chat_id)
        else:
            await send("Ingen tilgang.", chat_id=chat_id)
        return
    if not owner or owner != chat_id:
        return
    from jbot import reports as R
    if not cmd:
        await on_content(msg)
    elif cmd == "/journal":
        text, buttons = R.today_text()
        await send(text, buttons)
    elif cmd == "/mangler":
        text, buttons = R.missing_text()
        await send(text, buttons)
    elif cmd == "/trade":
        try:
            d = store.parse_manual(parts[1:])
        except ValueError as e:
            await send(f"⚠️ {esc(e)}")
            return
        t = store.add_manual(d)
        await send("📒 <b>Manuell trade lagret</b>\n" + trade_card(t))
        await start_flow(t.id)
    elif cmd == "/uke":
        await send(R.weekly_text())
    elif cmd == "/pdf":
        n = parts[1] if len(parts) > 1 else ""
        got = store.pdf_bytes(int(n)) if n.isdigit() else None
        if not got:
            await send("Ingen PDF for den. Skriv /pdf NR (nummeret står i varselet, f.eks. #12).")
            return
        await send_pdf(int(n), got[0], got[1])
    elif cmd == "/pdfer":
        month = parts[1] if len(parts) > 1 else store.now_utc().astimezone(store.OSLO).strftime("%Y-%m")
        rows = store.pdfs_for_month(month)
        if not rows:
            months = ", ".join(store.pdf_months()) or "ingen ennå"
            await send(f"Ingen PDF-er for {esc(month)}. Måneder med PDF: {esc(months)}")
            return
        await send(f"📁 {esc(month)}: {len(rows)} PDF-er" + (" (sender de 20 siste)" if len(rows) > 20 else ""), silent=True)
        for t in rows[-20:]:
            got = store.pdf_bytes(t.id)
            if got:
                await send_pdf(t.id, got[0], got[1])
    elif cmd == "/slett":
        n = parts[1] if len(parts) > 1 else ""
        t = store.get(int(n)) if n.isdigit() else None
        if not t or t.jstate == "deleted":
            await send("Skriv /slett NR, f.eks. /slett 3 (nummeret står i varselet). Bruk det for testtrades.")
            return
        store.save(t.id, jstate="deleted", stage="")
        if get_setting(ACTIVE_KEY) == str(t.id):
            set_setting(ACTIVE_KEY, "")
        await send(f"🗑 #{t.id} {esc(t.symbol)} {money(t)} er slettet fra journalen og alle rapporter.")
    elif cmd == "/ai":
        from jbot import ai
        n = parts[1] if len(parts) > 1 else ""
        t = store.get(int(n)) if n.isdigit() else None
        if not ai.enabled():
            await send("AI er ikke slått på. Legg inn ANTHROPIC_API_KEY i Render (wz-journal → Environment).")
        elif not t or t.jstate == "deleted":
            await send("Skriv /ai NR, f.eks. /ai 3, eller /ai 3 fable for en grundigere vurdering.")
        else:
            use = ai.FABLE_MODEL if len(parts) > 2 and parts[2].lower() == "fable" else None
            await send(f"🤖 Vurderer #{t.id} med {'Fable' if use else 'Opus'} …", silent=True)
            spawn(rerun_ai(t.id, use))
    elif cmd == "/avbryt":
        t = _active()
        set_setting(ACTIVE_KEY, "")
        if t:
            await send(f"⏸ #{t.id} satt på vent. Trykk 📝 Journal nå i påminnelsen for å fortsette der du var.")
        else:
            await send("Ingen journal var åpen.")
    else:
        await send(HELP)


# ---------------------------------------------------------------- påminnelser

def reminder_due(t, now) -> bool:
    """15 min og 1 time etter lukking. Tapere: deretter hver 2. time 08-23 norsk tid til de er journalført."""
    closed = store.aware(t.closed_at)
    if not closed:
        return False
    if t.last_activity_at and now - store.aware(t.last_activity_at) < timedelta(minutes=10):
        return False  # du holder på med den akkurat nå
    if t.last_reminder_at and now - store.aware(t.last_reminder_at) < timedelta(minutes=15):
        return False  # aldri to påminnelser rett etter hverandre (gamle trades hentet ved oppstart)
    # regnes fra varselet: en trade som ble hentet inn i ettertid får også 15 min før første mas
    age = now - max(closed, store.aware(t.created_at) or closed)
    if t.reminders == 0:
        return age >= timedelta(minutes=15)
    if t.reminders == 1:
        return age >= timedelta(hours=1)
    if not t.loser:
        return False
    last = store.aware(t.last_reminder_at) or closed
    h = now.astimezone(store.OSLO).hour
    return now - last >= timedelta(hours=2) and 8 <= h < 23


async def remind(t) -> None:
    n = t.reminders + 1  # allerede økt i claim
    tag = "🔴 Taper uten journal" if t.loser else "⏰ Påminnelse"
    cont = f"\nDu stoppet på: {esc(t.stage)}" if t.jstate == "active" and t.stage else ""
    await send(f"{tag} ({n})\n" + trade_card(t) + cont, close_buttons(t))
