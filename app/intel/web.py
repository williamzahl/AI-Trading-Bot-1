"""Nettside og API for Fundamental Intelligence.

/intel             nettsiden (mobilvennlig, oppdateres av seg selv)
/intel/bias.json   all bias, kalender og risikovinduer (maskinlesbart)
/intel/bias.txt    én linje for EA-er: LABEL;score;LOCKED|LIVE;dag;risiko_nå (symbol NAS100, US500 eller COMBINED)
/intel/news.json   siste vurderte nyheter
/intel/trade_bias.json?symbol=NAS100   handels-BIAS for EA-ene (samme som service.trade_bias())
/intel/trade_bias_history.csv?days=90  hver endring av handels-BIAS, for etterkontroll
/intel/bias_snapshots.csv?days=30      BIAS hvert 2. minutt med alle delene (skyggemodus, for analyse)
Sett INTEL_PAGE_KEY i Render for å kreve ?key=... (valgfritt).
"""
import csv
import html
import io
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from app.intel import service
from app.intel.service import HORIZONS, OSLO, SYMBOLS

router = APIRouter()
UTC = timezone.utc


def _check(key: str | None) -> None:
    need = os.getenv("INTEL_PAGE_KEY", "").strip()
    if need and not (key and secrets.compare_digest(key.replace(" ", "+"), need)):
        raise HTTPException(status_code=401, detail="Feil eller manglende key")


def _item(i) -> dict:
    return {"time": i.published_at.astimezone(UTC).isoformat(), "source": i.source, "source_name": i.source_name,
            "title": i.title, "url": i.url, "category": i.category, "tags": i.tags,
            "nq": i.score_nq, "es": i.score_es, "breaking": i.breaking, "ai_note": i.ai_note}


@router.get("/intel/bias.json")
def bias_json(key: str | None = Query(None)):
    _check(key)
    snap = service.snapshot()
    snap["now_in_risk_window"] = _in_window(snap["risk_windows"])
    return snap


@router.get("/intel/news.json")
def news_json(key: str | None = Query(None), hours: int = Query(24, ge=1, le=336), only_scored: bool = True):
    _check(key)
    items = service.items_since(datetime.now(UTC) - timedelta(hours=hours))
    return [_item(i) for i in items if not only_scored or i.score_nq or i.score_es]


@router.get("/intel/trade_bias.json")
def trade_bias_json(symbol: str = Query("NAS100"), key: str | None = Query(None)):
    _check(key)
    if service.ALIASES.get(symbol.upper().strip()) not in SYMBOLS:
        raise HTTPException(status_code=400, detail=f"symbol {list(SYMBOLS)}")
    return service.trade_bias(symbol)


@router.get("/intel/trade_bias_history.csv")
def trade_bias_history_csv(days: int = Query(90, ge=1, le=3650), key: str | None = Query(None)):
    _check(key)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["time_utc", "day", "symbol", "kind", "label", "score", "reasons"])
    for r in service.trade_history(days):
        at = r.at if r.at.tzinfo else r.at.replace(tzinfo=UTC)
        w.writerow([at.astimezone(UTC).isoformat(), r.day, r.symbol, r.kind, r.label, f"{r.score:.3f}", r.reasons or ""])
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=trade_bias_history.csv"})


@router.get("/intel/bias_snapshots.csv")
def bias_snapshots_csv(days: int = Query(30, ge=1, le=3650), key: str | None = Query(None)):
    _check(key)
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import BiasSnapshot
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["day", "symbol", "label", "locked", "score", "quant", "market", "news", "calendar", "ai", "confidence", "override", "price"]
    w.writerow(["time_utc"] + cols)
    with SessionLocal() as s:
        for r in s.scalars(select(BiasSnapshot).where(BiasSnapshot.at >= datetime.now(UTC) - timedelta(days=days))
                           .order_by(BiasSnapshot.at, BiasSnapshot.id)):
            at = r.at if r.at.tzinfo else r.at.replace(tzinfo=UTC)
            w.writerow([at.astimezone(UTC).isoformat()] + ["" if getattr(r, c) is None else getattr(r, c) for c in cols])
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=bias_snapshots.csv"})


def _in_window(windows: list[dict], now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return any(datetime.fromisoformat(w["from"]) <= now <= datetime.fromisoformat(w["to"]) for w in windows)


@router.get("/intel/bias.txt", response_class=PlainTextResponse)
def bias_txt(symbol: str = Query("NAS100"), horizon: str = Query("intraday"), key: str | None = Query(None)):
    """For MQL5 WebRequest. Eksempel: LONG;0.42;LOCKED;2026-12-03;0"""
    _check(key)
    symbol, horizon = symbol.upper(), horizon.lower()
    if symbol not in (*SYMBOLS, service.COMBINED) or horizon not in HORIZONS:
        raise HTTPException(status_code=400, detail=f"symbol {[*SYMBOLS, service.COMBINED]}, horizon {list(HORIZONS)}")
    snap = service.snapshot()
    src, mode = (snap["brief"]["bias"], "LOCKED") if snap["locked"] else (snap["live"], "LIVE")
    r = (src.get(symbol) or {}).get(horizon)
    if not r:
        return "NEUTRAL;0;NODATA;{};0".format(snap["day"])
    risk = 1 if _in_window(snap["risk_windows"]) else 0
    return f"{r['label']};{r['score']:.3f};{mode};{snap['day']};{risk}"


# ---------------- HTML ----------------

CSS = """
*{box-sizing:border-box}body{margin:0;font:15px/1.45 -apple-system,system-ui,Segoe UI,Roboto,sans-serif;background:#0d1117;color:#e6edf3}
header{padding:16px;border-bottom:1px solid #30363d}h1{font-size:18px;margin:0}h2{font-size:15px;margin:22px 0 8px;color:#8b949e;text-transform:uppercase;letter-spacing:.04em}
.sub{color:#8b949e;font-size:13px}main{padding:0 16px 40px;max-width:1100px;margin:auto}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}
.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:12px}
.row{display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-top:1px solid #21262d}.row:first-of-type{border-top:0}
.b{font-weight:700;border-radius:6px;padding:2px 8px;font-size:13px}.LONG{background:#1f6f3f}.SHORT{background:#8b1e24}.NEUTRAL{background:#3a3f47}
.why{color:#8b949e;font-size:12px;margin:2px 0 4px}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:6px 4px;border-top:1px solid #21262d;text-align:left}th{color:#8b949e;font-weight:500}
.High{color:#ff7b72}.Medium{color:#e3b341}.neg{color:#ff7b72}.pos{color:#56d364}
.news{padding:8px 0;border-top:1px solid #21262d}.news a{color:#e6edf3;text-decoration:none}.news .m{color:#8b949e;font-size:12px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}.chip{border:1px solid #30363d;border-radius:20px;padding:3px 10px;font-size:13px;cursor:pointer;background:#161b22;color:#e6edf3}.chip.on{background:#1f6feb;border-color:#1f6feb}
.brk{border-left:3px solid #ff7b72;padding-left:8px}.lock{color:#e3b341}
"""

JS = """
function f(c){document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('on',x.dataset.c===c));
document.querySelectorAll('.news').forEach(n=>{n.style.display=(c==='alle'||n.dataset.c===c||(c==='breaking'&&n.dataset.b==='1'))?'':'none'})}
setTimeout(()=>location.reload(),120000);
"""


DAYS = ["man", "tir", "ons", "tor", "fre", "lør", "søn"]


def _t(iso: str | None, fmt: str = "%H:%M") -> str:
    if not iso:
        return "-"
    d = datetime.fromisoformat(iso).astimezone(OSLO)
    return d.strftime(fmt.replace("%a", DAYS[d.weekday()]))


def _cls(x: float | None) -> str:
    return "pos" if (x or 0) > 0 else "neg" if (x or 0) < 0 else ""


def _bias_card(name: str, res: dict, title: str) -> str:
    rows = []
    for hz, label in HORIZONS.items():
        r = res.get(hz) or {}
        lab = r.get("label", "NEUTRAL")
        why = html.escape(" · ".join(r.get("why", [])[:8]))
        rows.append(f'<div class="row"><span>{label}</span><span class="b {lab}">{lab} {r.get("score", 0):+.2f}</span></div>'
                    f'<div class="why">{why}</div>')
    return f'<div class="card"><b>{name}</b> <span class="sub">{title}</span>{"".join(rows)}</div>'


@router.get("/intel", response_class=HTMLResponse)
def page(key: str | None = Query(None)):
    _check(key)
    snap = service.snapshot()
    now = datetime.now(UTC)
    parts = [f"<!doctype html><html lang=no><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<title>NASDAQ &amp; S&amp;P500 Fundamental Intelligence</title><style>{CSS}</style></head><body>",
             f"<header><h1>NASDAQ &amp; S&amp;P500 Fundamental Intelligence</h1>"
             f"<div class=sub>Handelsdag {snap['day']} · oppdatert {_t(snap['updated'], '%d.%m %H:%M')} · "
             f"nullstilles 22:15 · låses {snap['brief_time']}</div></header><main>"]

    if snap["brief"]:
        b = snap["brief"]
        parts.append(f"<h2 class=lock>🔒 Låst bias {_t(b['locked_at'])}</h2><div class=grid>"
                     + "".join(_bias_card(n, b["bias"].get(n, {}), "låst") for n in SYMBOLS) + "</div>")
    live = snap["live"]
    cards = [_bias_card(n, live.get(n, {}), "live") for n in SYMBOLS]
    if live.get(service.COMBINED):
        cards.insert(0, _bias_card("Samlet NQ + ES", live[service.COMBINED], "live"))
    parts.append("<h2>Live bias</h2><div class=grid>" + "".join(cards) + "</div>")

    ai = snap.get("analysis")
    if ai:
        stale = "" if service.ai_fresh(ai, now) else " (gammel)"
        drivers = "".join(f"<li>{html.escape(d)}</li>" for d in ai.get("drivers", []))
        evs = "".join(f"<div class=row><span>{html.escape(e.get('when', ''))} {html.escape(e.get('title', ''))}</span></div>"
                      f"<div class=why>{html.escape(e.get('view', ''))}</div>" for e in ai.get("events", []))
        bits = [f"<b>{html.escape(ai.get('headline', ''))}</b>", f"<ul style='margin:6px 0;padding-left:18px'>{drivers}</ul>"]
        for label, k in (("Trump", "trump"), ("Kan snu", "flip"), ("Uka", "week_view")):
            if ai.get(k):
                bits.append(f"<div class=why><b>{label}:</b> {html.escape(ai[k])}</div>")
        parts.append(f"<h2>🤖 Haiku-analyse {_t(ai.get('at'))}{stale}</h2><div class=card>{''.join(bits)}"
                     + (f"<div style='margin-top:8px'>{evs}</div>" if evs else "") + "</div>")
    if not snap["live"]:
        parts.append("<p class=sub>Ingen data ennå. Første innsamling kjører et par minutter etter oppstart.</p>")

    if snap["risk_windows"]:
        parts.append("<h2>⚠️ Høy-impact i dag</h2><div class=card>" + "".join(
            f"<div class=row><span>{html.escape(w['title'])}</span><span>{_t(w['time'])}</span></div>"
            for w in snap["risk_windows"]) + "</div>")

    ev = snap["events"]
    if ev:
        rows = "".join(
            f"<tr><td>{_t(e['time'], '%a %d.%m %H:%M')}</td><td class={e['impact']}>{html.escape(e['title'])}</td>"
            f"<td>{html.escape(e.get('actual') or '-')}</td><td>{html.escape(e.get('forecast') or '-')}</td>"
            f"<td>{html.escape(e.get('previous') or '-')}</td>"
            f"<td class={_cls(e.get('surprise'))}>{'' if e.get('surprise') is None else format(e['surprise'], '+.2f')}</td></tr>"
            for e in ev)
        parts.append("<h2>Kalender USA (denne uka)</h2><div class=card style='overflow-x:auto'><table>"
                     "<tr><th>Tid</th><th>Hendelse</th><th>Faktisk</th><th>Forv.</th><th>Forrige</th><th>Effekt</th></tr>"
                     f"{rows}</table></div>")

    m = snap["market"]
    if m:
        names = {"NQ": "NQ-futures", "ES": "ES-futures", "VIX": "VIX", "TNX": "10-års rente", "DXY": "Dollar"}
        parts.append("<h2>Marked</h2><div class=card>" + "".join(
            f"<div class=row><span>{names[k]}</span><span>{v['last']:,.2f} "
            f"<span class={_cls(v.get('chg_pct'))}>{(v.get('chg_pct') or 0):+.2f}%</span></span></div>"
            for k, v in m.items() if k in names and v.get("last"))
            + (f"<div class=row><span>Fear &amp; Greed (CNN)</span><span>{fg['score']:.0f} {html.escape(fg.get('rating_no') or '')}"
               f" <span class=sub>(i går {fg.get('prev_close') or '-'}, uke {fg.get('week_ago') or '-'})</span></span></div>"
               if (fg := snap.get("fear_greed")) else "") + "</div>")

    items = service.items_since(now - timedelta(hours=36), 300)
    cats = sorted({i.tags.split(",")[0] for i in items if i.tags})
    chips = "".join(f"<span class=chip data-c='{html.escape(c)}' onclick=\"f(this.dataset.c)\">{html.escape(c)}</span>" for c in cats)
    parts.append("<h2>Nyheter (36 t)</h2><div class=chips><span class='chip on' data-c=alle onclick=\"f('alle')\">Alle</span>"
                 f"<span class=chip data-c=breaking onclick=\"f('breaking')\">🚨 Breaking</span>{chips}</div><div class=card>")
    for i in items:
        c = i.tags.split(",")[0] if i.tags else ""
        title = html.escape(i.title)
        link = f"<a href='{html.escape(i.url)}' target=_blank rel=noopener>{title}</a>" if i.url else title
        imp = service.importance(i)
        score = "" if not (i.score_nq or i.score_es) else \
            f" · <span class={_cls(i.score_nq)}>NQ {i.score_nq:+.1f}</span> <span class={_cls(i.score_es)}>ES {i.score_es:+.1f}</span>" \
            f" · {'🔥 høy' if imp == 'høy' else '● middels' if imp == 'middels' else 'lav'}"
        parts.append(f"<div class='news{' brk' if i.breaking else ''}' data-c='{html.escape(c)}' data-b='{1 if i.breaking else 0}'>"
                     f"{link}<div class=m>{_t(i.published_at.astimezone(UTC).isoformat(), '%d.%m %H:%M')} · "
                     f"{html.escape(i.source_name or i.source)}{score}{' · ' + html.escape(i.tags) if i.tags else ''}"
                     f"{'<br>🤖 ' + html.escape(i.ai_note) if i.ai_note else ''}</div></div>")
    parts.append("</div>")

    src = snap["sources"]
    if src:
        parts.append("<h2>Kilder</h2><div class='card sub'>" + "<br>".join(
            f"{'✅' if str(v).startswith('ok') else '❌'} {html.escape(k)}: {html.escape(str(v))}" for k, v in sorted(src.items())) + "</div>")
    parts.append("<p class=sub>Bias er en regelbasert sammenstilling (marked + nyheter + kalender), ikke en anbefaling. "
                 "Maskinlesbart: <a href='/intel/bias.json' style='color:#58a6ff'>/intel/bias.json</a>, "
                 "<a href='/intel/bias.txt' style='color:#58a6ff'>/intel/bias.txt</a></p>")
    parts.append(f"</main><script>{JS}</script></body></html>")
    return "".join(parts)
