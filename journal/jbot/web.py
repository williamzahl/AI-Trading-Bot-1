"""Nettsiden for journalen: dashboard, trade-liste med filter og én side per trade.

Innlogging med passord (JOURNAL_WEB_PASSWORD, ellers JOURNAL_KEY). Bildene hentes fra Telegram
via serveren, så bot-tokenet aldri havner i nettleseren.
"""
import hashlib
import hmac
import html
import os
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from jbot import bot, store, texts as T
from jbot.db import SessionLocal
from jbot.models import JournalTrade

router = APIRouter()
COOKIE = "wzj"
_img_cache: "OrderedDict[str, bytes]" = OrderedDict()


# ---------------------------------------------------------------- innlogging

def password() -> str:
    return os.getenv("JOURNAL_WEB_PASSWORD", "").strip() or os.getenv("JOURNAL_KEY", "").strip()


def _token() -> str:
    return hmac.new(password().encode(), b"wz-journal-web", hashlib.sha256).hexdigest()


def logged_in(request: Request) -> bool:
    return bool(password()) and hmac.compare_digest(request.cookies.get(COOKIE, ""), _token())


def _login_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse("/login?next=" + request.url.path, status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(next: str = "/app", error: str = ""):
    msg = '<p class="err">Feil passord</p>' if error else ""
    body = f"""<div class="login"><div class="bar"></div><p class="label">WZ TRADE JOURNAL</p>
<h1>Logg inn</h1>{msg}
<form method="post" action="/login"><input type="hidden" name="next" value="{esc(next)}">
<input type="password" name="password" placeholder="Passord" autofocus>
<button type="submit">Logg inn</button></form></div>"""
    return page("Logg inn", body, nav=False)


@router.post("/login")
async def login(request: Request):
    form = dict(parse_qsl((await request.body()).decode("utf-8", errors="replace")))
    nxt = form.get("next") or "/app"
    if not nxt.startswith("/app"):
        nxt = "/app"
    if not password() or not hmac.compare_digest(form.get("password", ""), password()):
        return RedirectResponse("/login?error=1&next=" + nxt, status_code=303)
    r = RedirectResponse(nxt, status_code=303)
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    r.set_cookie(COOKIE, _token(), max_age=60 * 60 * 24 * 90, httponly=True, secure=https, samesite="lax")
    return r


@router.get("/logout")
def logout():
    r = RedirectResponse("/login", status_code=303)
    r.delete_cookie(COOKIE)
    return r


# ---------------------------------------------------------------- hjelpere

def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def money(x, cur: str = "") -> str:
    if x is None:
        return "-"
    s = f"{'+' if x > 0 else ''}{x:,.2f}".replace(",", " ")
    return s + (f" {esc(cur)}" if cur else "")


def num(x, nd=5) -> str:
    if x is None:
        return "-"
    return f"{x:.{nd}f}".rstrip("0").rstrip(".")


def cls(x) -> str:
    return "pos" if (x or 0) > 0 else "neg" if (x or 0) < 0 else ""


def all_trades() -> list[JournalTrade]:
    with SessionLocal() as s:
        return list(s.execute(select(JournalTrade).where(
            JournalTrade.status == "closed", JournalTrade.jstate != "deleted")
            .order_by(JournalTrade.closed_at.desc())).scalars())


def stats(trades: list) -> dict:
    pnl = [t.pnl or 0 for t in trades]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    return {
        "n": len(trades), "pnl": sum(pnl), "wins": len(wins),
        "wr": len(wins) / len(trades) * 100 if trades else None,
        "avg_win": sum(wins) / len(wins) if wins else None,
        "avg_loss": sum(losses) / len(losses) if losses else None,
        "pf": sum(wins) / -sum(losses) if losses else None,
        "done": sum(t.jstate == "done" for t in trades),
    }


def equity_svg(trades: list) -> str:
    """Kumulativ P/L, eldste til nyeste, tegnet på serveren (ingen eksterne skript)."""
    pts = sorted(trades, key=lambda t: store.aware(t.closed_at))
    if len(pts) < 2:
        return '<p class="muted">Kurven kommer når du har minst 2 trades.</p>'
    cum, run = [], 0.0
    for t in pts:
        run += t.pnl or 0
        cum.append(run)
    w, h, pad = 760, 220, 28
    lo, hi = min(0.0, *cum), max(0.0, *cum)
    span = (hi - lo) or 1
    x = lambda i: pad + i * (w - 2 * pad) / (len(cum) - 1)
    y = lambda v: h - pad - (v - lo) * (h - 2 * pad) / span
    path = " ".join(f"{'M' if i == 0 else 'L'}{x(i):.1f} {y(v):.1f}" for i, v in enumerate(cum))
    dots = "".join(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="3" class="{cls(pts[i].pnl)}"><title>#{pts[i].id} '
                   f'{esc(pts[i].symbol)} {money(pts[i].pnl)}</title></circle>' for i, v in enumerate(cum))
    return (f'<svg viewBox="0 0 {w} {h}" class="eq" role="img" aria-label="Kumulativ P/L">'
            f'<line x1="{pad}" x2="{w - pad}" y1="{y(0):.1f}" y2="{y(0):.1f}" class="zero"/>'
            f'<text x="{pad}" y="{y(0) - 6:.1f}" class="axis">0</text>'
            f'<text x="{w - pad}" y="14" text-anchor="end" class="axis">Nå: {money(cum[-1])}</text>'
            f'<path d="{path}" class="line"/>{dots}</svg>')


def group_table(trades: list, key: str, labels, title: str) -> str:
    g = defaultdict(list)
    for t in trades:
        if t.followed_plan is not None:
            g[getattr(t, key) or "?"].append(t)
    if not g:
        return ""
    rows = sorted(((sum(t.pnl or 0 for t in v), k, v) for k, v in g.items()), reverse=True)
    body = "".join(f"<tr><td>{esc(T.label(labels, k) if labels else k)}</td><td>{len(v)}</td>"
                   f"<td>{stats(v)['wr']:.0f} %</td><td class='{cls(p)}'>{money(p)}</td></tr>" for p, k, v in rows)
    small = '<p class="muted small">Under 20 trades i en gruppe er for lite til å konkludere.</p>' \
        if any(len(v) < 20 for _, _, v in rows) else ""
    return (f"<div class='card'><h3>{esc(title)}</h3><table><tr><th></th><th>Trades</th><th>Vinn</th><th>P/L</th></tr>"
            f"{body}</table>{small}</div>")


def state_badge(t) -> str:
    return {"done": '<span class="badge ok">Journalført</span>',
            "skipped": '<span class="badge">Hoppet over</span>'}.get(
        t.jstate, '<span class="badge warn">Mangler</span>')


# ---------------------------------------------------------------- sider

@router.get("/app", response_class=HTMLResponse)
def dashboard(request: Request):
    if not logged_in(request):
        return _login_redirect(request)
    trades = all_trades()
    s = stats(trades)
    now = store.now_utc().astimezone(store.OSLO)
    week = [t for t in trades if store.oslo(t.closed_at).date() >= now.date() - timedelta(days=now.weekday())]
    sw = stats(week)
    j = [t for t in trades if t.followed_plan is not None]
    yes, no = [t for t in j if t.followed_plan], [t for t in j if t.followed_plan is False]
    sy, sn = stats(yes), stats(no)

    def tile(label, value, sub="", c=""):
        return f'<div class="tile"><p class="label">{label}</p><p class="big {c}">{value}</p><p class="muted">{sub}</p></div>'

    pf = f"{s['pf']:.2f}" if s["pf"] is not None else "-"
    tiles = "".join([
        tile("TOTAL P/L", money(s["pnl"]), f"{s['n']} trades", cls(s["pnl"])),
        tile("VINN-RATE", f"{s['wr']:.0f} %" if s["wr"] is not None else "-", f"{s['wins']} av {s['n']}"),
        tile("PROFIT FACTOR", pf, "gevinst / tap"),
        tile("DENNE UKA", money(sw["pnl"]), f"{sw['n']} trades", cls(sw["pnl"])),
        tile("JOURNALFØRT", f"{s['done']}/{s['n']}", f"{len(trades) - s['done']} mangler"),
    ])
    plan = f"""<div class="card"><h3>Fulgte planen</h3><table>
<tr><th></th><th>Trades</th><th>Vinn</th><th>P/L</th></tr>
<tr><td>Ja</td><td>{sy['n']}</td><td>{f"{sy['wr']:.0f} %" if sy['wr'] is not None else '-'}</td><td class="{cls(sy['pnl'])}">{money(sy['pnl'])}</td></tr>
<tr><td>Nei</td><td>{sn['n']}</td><td>{f"{sn['wr']:.0f} %" if sn['wr'] is not None else '-'}</td><td class="{cls(sn['pnl'])}">{money(sn['pnl'])}</td></tr>
</table></div>"""
    recent = "".join(row(t) for t in trades[:10])
    body = f"""<div class="bar"></div><p class="label">01 · DASHBOARD</p><h1>Oversikt</h1>
<div class="tiles">{tiles}</div>
<div class="card"><h3>Utvikling (kumulativ P/L)</h3>{equity_svg(trades)}</div>
<div class="grid">{plan}{group_table(trades, 'setup', T.SETUPS, 'Per setup')}{group_table(trades, 'emotion', T.EMOTIONS, 'Per følelse')}</div>
<div class="card"><h3>Siste trades</h3><table class="list">{head_row()}{recent or '<tr><td colspan=8 class=muted>Ingen trades ennå</td></tr>'}</table>
<p><a href="/app/trades">Alle trades →</a></p></div>"""
    return page("Dashboard", body)


def head_row() -> str:
    return ("<tr><th>#</th><th>Lukket</th><th>Marked</th><th>Retning</th><th>Setup</th>"
            "<th>Plan</th><th>P/L</th><th>Journal</th></tr>")


def row(t) -> str:
    when = store.oslo(t.closed_at)
    plan = {True: "Ja", False: "Nei", None: "-"}[t.followed_plan]
    return (f'<tr onclick="location.href=\'/app/trade/{t.id}\'"><td><a href="/app/trade/{t.id}">{t.id}</a></td>'
            f"<td>{when.strftime('%d.%m.%y %H:%M') if when else '-'}</td><td>{esc(t.symbol)}</td><td>{esc(t.side)}</td>"
            f"<td>{esc(T.label(T.SETUPS, t.setup) if t.setup else '-')}</td><td>{plan}</td>"
            f"<td class='{cls(t.pnl)}'>{money(t.pnl)}</td><td>{state_badge(t)}</td></tr>")


@router.get("/app/trades", response_class=HTMLResponse)
def trades_page(request: Request, symbol: str = "", setup: str = "", result: str = "", plan: str = "",
                journal: str = "", start: str = "", end: str = ""):
    if not logged_in(request):
        return _login_redirect(request)
    allt = all_trades()
    tr = allt
    if symbol:
        tr = [t for t in tr if t.symbol == symbol]
    if setup:
        tr = [t for t in tr if t.setup == setup]
    if result == "win":
        tr = [t for t in tr if (t.pnl or 0) > 0]
    elif result == "loss":
        tr = [t for t in tr if (t.pnl or 0) < 0]
    if plan in ("y", "n"):
        tr = [t for t in tr if t.followed_plan is (plan == "y")]
    if journal == "missing":
        tr = [t for t in tr if t.jstate in store.OPEN_STATES]
    elif journal == "done":
        tr = [t for t in tr if t.jstate == "done"]
    for val, op in ((start, "ge"), (end, "le")):
        try:
            d = date.fromisoformat(val)
        except ValueError:
            continue
        tr = [t for t in tr if (store.oslo(t.closed_at).date() >= d if op == "ge" else store.oslo(t.closed_at).date() <= d)]

    def select_(name, options, cur):
        opts = "".join(f'<option value="{esc(v)}"{" selected" if v == cur else ""}>{esc(lbl)}</option>' for v, lbl in options)
        return f'<select name="{name}">{opts}</select>'

    symbols = sorted({t.symbol for t in allt if t.symbol})
    form = (f'<form class="filters" method="get">'
            f'{select_("symbol", [("", "Alle markeder")] + [(x, x) for x in symbols], symbol)}'
            f'{select_("setup", [("", "Alle setups")] + T.SETUPS, setup)}'
            f'{select_("result", [("", "Alle resultater"), ("win", "Vinnere"), ("loss", "Tapere")], result)}'
            f'{select_("plan", [("", "Plan: alle"), ("y", "Fulgte planen"), ("n", "Brøt planen")], plan)}'
            f'{select_("journal", [("", "Journal: alle"), ("missing", "Mangler"), ("done", "Journalført")], journal)}'
            f'<input type="date" name="start" value="{esc(start)}"><input type="date" name="end" value="{esc(end)}">'
            f'<button type="submit">Filtrer</button> <a href="/app/trades">Nullstill</a></form>')
    s = stats(tr)
    wr = f"{s['wr']:.0f} %" if s["wr"] is not None else "-"
    summary = (f'<p class="muted">{s["n"]} trades · P/L <span class="{cls(s["pnl"])}">{money(s["pnl"])}</span>'
               f' · vinn-rate {wr}</p>')
    rows = "".join(row(t) for t in tr) or "<tr><td colspan=8 class=muted>Ingen trades med dette filteret</td></tr>"
    body = (f'<div class="bar"></div><p class="label">02 · TRADE HISTORY</p><h1>Alle trades</h1>{form}{summary}'
            f'<div class="card"><table class="list">{head_row()}{rows}</table></div>')
    return page("Trades", body)


@router.get("/app/trade/{tid}", response_class=HTMLResponse)
def trade_page(request: Request, tid: int):
    if not logged_in(request):
        return _login_redirect(request)
    t = store.get(tid)
    if not t or t.jstate == "deleted":
        return page("Fant ikke", '<h1>Fant ikke traden</h1><p><a href="/app/trades">Tilbake</a></p>')
    opened, closed = store.oslo(t.opened_at), store.oslo(t.closed_at)
    src = (f"EA (magic {t.magic})" if t.is_ea else "Manuell i MT5" if t.source == "mt5" else "Manuell (/trade)")
    facts = [("Konto", t.account if t.source == "mt5" else "Manuell"), ("Kilde", src), ("Marked", t.symbol),
             ("Retning", t.side), ("Lot", num(t.lot, 2)), ("Entry", num(t.entry)), ("Exit", num(t.exit)),
             ("Stop", num(t.sl)), ("Target", num(t.tp)),
             ("Åpnet", opened.strftime("%d.%m.%Y %H:%M") if opened else "-"),
             ("Lukket", closed.strftime("%d.%m.%Y %H:%M") if closed else "-")]
    facts_html = "".join(f"<tr><th>{k}</th><td>{esc(v)}</td></tr>" for k, v in facts)
    jr = [("Fulgte planen", {True: "Ja", False: "Nei", None: "-"}[t.followed_plan]),
          ("Setup", T.label(T.SETUPS, t.setup) if t.setup else "-"),
          ("Følelse", T.label(T.EMOTIONS, t.emotion) if t.emotion else "-"),
          ("Utførelse", f"{t.grade} / 5" if t.grade else "-")]
    jr_html = "".join(f"<tr><th>{k}</th><td>{esc(v)}</td></tr>" for k, v in jr)
    cl = "".join(f'<li class="{"yes" if (t.checklist or {}).get(k) else "no"}">'
                 f'{"✓" if (t.checklist or {}).get(k) else "✗"} {esc(no)}</li>' for k, no, _ in T.CHECKLIST)
    steps = ""
    for i in range(1, 6):
        s = (t.steps or {}).get(str(i))
        if not s:
            continue
        imgs = "".join(
            f'<figure><a href="/app/img/{esc(fid)}" target="_blank"><img src="/app/img/{esc(fid)}" loading="lazy"></a>'
            f'<figcaption>{esc(cap)}</figcaption></figure>'
            for fid, cap in zip(s.get("photos", []), list(s.get("captions") or []) + [""] * 10))
        lines = [ln for x in s.get("texts", []) for ln in x.split("\n") if ln.strip()]
        tbl = ""
        if lines:
            tbl = "<table><tr><th>Hva jeg så</th><th>Hva det betyr</th></tr>" + "".join(
                f"<tr><td>{esc(a)}</td><td>{esc(b)}</td></tr>" for a, b in (T.split_point(ln) for ln in lines)) + "</table>"
        voice = f'<p class="muted small">{s["voices"]} talemelding(er) i Telegram</p>' if s.get("voices") else ""
        steps += f'<div class="card"><p class="label">STEG {i} · {esc(T.STEPS[i][3])}</p><h3>{esc(T.STEPS[i][1])}</h3>{imgs}{tbl}{voice}</div>'
    review = ""
    if t.wrong or t.differently or t.broke:
        broke = "Ingen" if t.broke == "none" else T.check_no(t.broke) if t.broke else "-"
        review = (f'<div class="card loss"><h3>Hva gikk galt</h3><table><tr><th>Hva gikk galt</th><td>{esc(t.wrong) or "-"}</td></tr>'
                  f'<tr><th>Brøt sjekkpunkt</th><td>{esc(broke)}</td></tr>'
                  f'<tr><th>Gjør annerledes</th><td>{esc(t.differently) or "-"}</td></tr></table></div>')
    notes = f'<div class="card"><h3>Notater</h3><p>{esc(t.notes).replace(chr(10), "<br>")}</p></div>' if t.notes else ""
    ai_html = ai_card(t, request.query_params.get("ai", ""))
    pdf = f'<a class="btn" href="/app/pdf/{t.id}">Last ned PDF</a>' if t.pdf_name else \
        '<span class="muted">PDF lages når journalen er ferdig i Telegram</span>'
    body = f"""<p><a href="/app/trades">← Alle trades</a></p><div class="bar"></div>
<p class="label">TRADE #{t.id} · {esc(t.symbol)} · {closed.strftime('%d.%m.%Y') if closed else ''}</p>
<h1>{esc(T.label(T.SETUPS, t.setup) if t.setup else t.symbol)} {esc((t.side or '').lower())}
<span class="{cls(t.pnl)}">{money(t.pnl, t.currency)}</span></h1>
<p>{state_badge(t)} {pdf}</p>
<div class="grid"><div class="card"><h3>Handelsdata</h3><table>{facts_html}</table></div>
<div class="card"><h3>Journal</h3><table>{jr_html}</table><h3>Sjekkliste</h3><ul class="check">{cl}</ul></div></div>
{ai_html}{steps}{review}{notes}"""
    return page(f"#{t.id}", body)


def _li(items) -> str:
    return "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in items or []) + "</ul>" if items else "<p class=\"muted\">-</p>"


def ai_card(t, flag: str = "") -> str:
    from jbot import ai
    btns = ""
    if ai.enabled():
        btns = (f'<form method="post" action="/app/trade/{t.id}/ai" class="inline">'
                f'<button name="m" value="opus">{"Ny Opus-vurdering" if t.ai_review else "Lag AI-vurdering"}</button> '
                f'<button name="m" value="fable" class="alt">Få Fable sin vurdering</button></form>')
    note = ('<p class="badge warn">AI jobber. Last siden på nytt om 1 til 2 minutter. '
            'Svaret kommer også i Telegram.</p>') if flag == "started" else ""
    d = t.ai_review
    if not d:
        why = "" if ai.enabled() else '<p class="muted">Slå på ved å legge inn ANTHROPIC_API_KEY i Render.</p>'
        return f'<div class="card ai"><h3>🤖 AI-vurdering</h3>{note}<p class="muted">Ingen AI-vurdering ennå.</p>{why}{btns}</div>'
    who = "Fable" if "fable" in (t.ai_model or "") else "Opus" if "opus" in (t.ai_model or "") else esc(t.ai_model)
    when = store.oslo(t.ai_at).strftime("%d.%m %H:%M") if t.ai_at else ""
    return f"""<div class="card ai"><p class="label">AI-VURDERING · {who} · {when}</p>
<h3>{esc(d.get("oppsummering", ""))}</h3>{note}
<div class="tiles"><div class="tile"><p class="muted small">Disiplin (uavhengig av P/L)</p><p class="big">{esc(d.get("disiplin", "-"))} / 10</p></div>
<div class="tile"><p class="muted small">Fulgte planen (AI)</p><p class="big">{esc(ai.PLAN_LABEL.get(d.get("fulgte_plan"), "-"))}</p></div></div>
<div class="grid"><div><h3>Fakta</h3>{_li(d.get("fakta"))}</div>
<div><h3>Din forklaring</h3><p>{esc(d.get("din_forklaring", "-"))}</p></div>
<div><h3>AI-vurdering</h3><p>{esc(d.get("ai_vurdering", "-"))}</p></div></div>
<div class="grid"><div><h3>Styrker</h3>{_li(d.get("styrker"))}</div><div><h3>Feil</h3>{_li(d.get("feil"))}</div>
<div><h3>Neste gang</h3><p>{esc(d.get("neste_gang", "-"))}</p></div></div>
{('<p class="muted small">Mangler data: ' + esc("; ".join(d.get("mangler") or [])) + "</p>") if d.get("mangler") else ""}
{btns}</div>"""


@router.post("/app/trade/{tid}/ai")
async def trade_ai(request: Request, tid: int):
    from jbot import ai
    if not logged_in(request):
        return _login_redirect(request)
    t = store.get(tid)
    if not t or t.jstate == "deleted" or not ai.enabled():
        return RedirectResponse(f"/app/trade/{tid}", status_code=303)
    form = dict(parse_qsl((await request.body()).decode()))
    bot.spawn(bot.rerun_ai(tid, ai.FABLE_MODEL if form.get("m") == "fable" else None))
    return RedirectResponse(f"/app/trade/{tid}?ai=started", status_code=303)


@router.get("/app/img/{file_id}")
async def image(request: Request, file_id: str):
    if not logged_in(request):
        return Response(status_code=401)
    data = _img_cache.get(file_id)
    if data is None:
        data = await bot.download(file_id)
        if not data:
            return Response(status_code=404)
        _img_cache[file_id] = data
        while len(_img_cache) > 60:
            _img_cache.popitem(last=False)
    else:
        _img_cache.move_to_end(file_id)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/app/pdf/{tid}")
def pdf_download(request: Request, tid: int):
    if not logged_in(request):
        return _login_redirect(request)
    got = store.pdf_bytes(tid)
    if not got:
        return Response("Ingen PDF ennå", status_code=404)
    return Response(got[1], media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{got[0]}"'})


# ---------------------------------------------------------------- layout

CSS = """
*{box-sizing:border-box}body{margin:0;background:#111418;color:#e8eaed;font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif}
a{color:#F5A623;text-decoration:none}a:hover{text-decoration:underline}
nav{display:flex;gap:20px;align-items:center;padding:12px 28px;background:#0b0d10;border-bottom:1px solid #222831}
nav b{letter-spacing:.08em;font-size:12px;margin-right:12px}nav a{color:#c9ced6}nav .sp{flex:1}
main{max-width:1180px;margin:0 auto;padding:24px 28px 60px}
.bar{width:44px;height:4px;background:#F5A623;margin-top:8px}
.label{color:#F5A623;font-weight:700;font-size:11px;letter-spacing:.08em;margin:6px 0 2px}
h1{font-size:26px;margin:2px 0 16px}h3{font-size:14px;margin:0 0 10px;color:#fff}
.muted{color:#8a919b}.small{font-size:12px}.pos{color:#3ecf8e}.neg{color:#ff6b6b}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:14px}
.tile,.card{background:#1b2027;border-radius:10px;padding:16px 18px;border-top:2px solid #F5A623}
.tile .big{font-size:24px;font-weight:700;margin:2px 0}.tile p{margin:0}
.card{margin-bottom:14px;border-top-color:#2a313b}.card.loss{border-top-color:#ff6b6b}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid #2a313b;vertical-align:top}
th{color:#8a919b;font-weight:600;font-size:12px}table.list tr:hover td{background:#222831;cursor:pointer}
.badge{font-size:11px;padding:2px 8px;border-radius:10px;background:#2a313b;color:#c9ced6}
.badge.ok{background:#173a2b;color:#3ecf8e}.badge.warn{background:#3d2a12;color:#F5A623}
.filters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
select,input,button{background:#1b2027;color:#e8eaed;border:1px solid #2f3742;border-radius:6px;padding:7px 10px;font:inherit}
button,.btn{background:#F5A623;color:#111;border:0;font-weight:700;cursor:pointer;padding:7px 14px;border-radius:6px}
.btn:hover{text-decoration:none;opacity:.9}
figure{margin:0 0 12px}figure img{max-width:100%;border-radius:6px;border:1px solid #2a313b}figcaption{color:#8a919b;font-size:12px;margin-top:4px}
ul.check{list-style:none;padding:0;margin:0}ul.check li{padding:3px 0}ul.check .yes{color:#3ecf8e}ul.check .no{color:#8a919b}
svg.eq{width:100%;height:auto}svg .line{fill:none;stroke:#F5A623;stroke-width:2}svg .zero{stroke:#2f3742;stroke-dasharray:4 4}
svg circle.pos{fill:#3ecf8e}svg circle.neg{fill:#ff6b6b}svg circle{fill:#8a919b}svg .axis{fill:#8a919b;font-size:11px}
.card.ai{border-top-color:#8b7cf6}.card.ai ul{margin:0;padding-left:18px}form.inline{display:inline;margin-top:8px}
button.alt{background:#8b7cf6;color:#fff}
.login{max-width:340px;margin:12vh auto}.login form{display:flex;flex-direction:column;gap:10px}.err{color:#ff6b6b}
@media(max-width:640px){main{padding:16px}nav{padding:10px 16px;gap:12px}table.list td:nth-child(5),table.list th:nth-child(5){display:none}}
"""


def page(title: str, body: str, nav: bool = True) -> HTMLResponse:
    menu = ('<nav><b>WZ TRADE JOURNAL</b><a href="/app">Dashboard</a><a href="/app/trades">Trades</a>'
            '<a href="/app/trades?journal=missing">Mangler journal</a><span class="sp"></span>'
            '<a href="/logout">Logg ut</a></nav>') if nav else ""
    return HTMLResponse(f"""<!DOCTYPE html><html lang="no"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>{esc(title)} · WZ Trade Journal</title><style>{CSS}</style></head>
<body>{menu}<main>{body}</main></body></html>""")
