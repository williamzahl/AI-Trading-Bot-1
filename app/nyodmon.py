"""NY-OD-monitor: følger åpningsrangen og NY-OD-bruddene før og etter 23/5-handelen (7.12.2026).

Fra 7.12.2026 handles amerikanske aksjer nesten døgnet rundt (Nasdaq/NYSE Arca 23/5). Frykten er at mer
prisoppdagelse om natta gjør boksen 09:00-09:29 NY mindre og bruddene ved 09:30 svakere. Denne modulen
regner ut hver handelsdag på 1m-data fra Yahoo (NQ=F og ES=F, futures nesten døgnet rundt):

- boksen 09:00-09:29 NY (pkt og % av prisen), natt-rangen 18:00-09:29 og de første 30 min etter åpning
- om det kom et brudd (sweep 09:30/09:31 + close utenfor innen 5 min), og om NY-OD-3 hadde tatt det
  (US500 ikke først, NAS > 6 bp sterkere, uke- eller 08:00-09:29-bias, ingen CPI/FOMC)
- simulert R med v4.31-styring (TP 10R, påfyll ½ ved +2R med SL til entry, trailing fra +5R 3R bak, 16:00)
- faktiske NY-OD-handler fra EA-ene (signals-tabellen)

Historikken (des. 2021-nov. 2026) er regnet ut med samme kode på Pepperstone NAS100/US500 M1 og ligger i
app/data/nyod_baseline.csv. /nyod i Telegram sammenligner, og rapporten sendes fredag kveld.

Leser bare data. Endrer ingenting i ordreflyten eller EA-ene.
"""
import asyncio
import csv
import html
import logging
import os
import statistics
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger("smt-bot")
UTC = timezone.utc
NY = ZoneInfo("America/New_York")
OSLO = ZoneInfo("Europe/Oslo")
CUTOVER = date(2026, 12, 7)        # første dag med 23/5-handel
EVAL_DAY = date(2027, 2, 12)       # Williams evalueringsdato
BASELINE = Path(__file__).resolve().parent / "data" / "nyod_baseline.csv"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1m&period1={p1}&period2={p2}&includePrePost=true"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
BLOB = "nyodday:"
BACKFILL_DAYS = 28                 # Yahoo gir 1m-data ca. 30 dager bakover
WEEKLY_AT = (4, 22, 35)            # fredag 22:35 norsk tid, rett etter /biasstats
NYOD_STRATS = ("nyod", "nyod2", "nyod3")

# Samme regler som NY_OD.mq5 v4.42 / backtest/nyod_plus
RANGE_MIN, OPEN_MIN, BREAK_WINDOW, CONFIRM_WAIT, EXIT_MIN = 30, 570, 2, 5, 960
MIN_RS_BP, MIN_SL_PCT = 6.0, 0.025
SLIP = 1.5
TP_R, TRAIL_START, TRAIL_DIST, ADD_AT, ADD_SIZE = 10.0, 5.0, 3.0, 2.0, 0.5

# CPI- og FOMC-dager (NY-dato), som NEWS_SKIP i NY_OD.mq5 + historikken i backtest/news/news_calendar.csv
SKIP_DAYS = {date(int(s[:4]), int(s[4:6]), int(s[6:])) for s in (
    "20261014 20261028 20261110 20261209 20261210 20270113 20270211 20270310 20270413 20270512 20270610 20270714 20270811 20270914 "
    "20271014 20271110 20271210 20270127 20270317 20270428 20270609 20270728 20270915 20271027 20271117").split()}


# ---------------- beregning av én dag ----------------

def _ny(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC).astimezone(NY).replace(tzinfo=None)


def bars_by_minute(bars: list[tuple], day: date) -> dict[int, tuple]:
    """Bars (ny_datetime, o, h, l, c) for én NY-dato -> {minutt etter midnatt: (o, h, l, c)}."""
    return {b[0].hour * 60 + b[0].minute: b[1:] for b in bars if b[0].date() == day}


def manage(bars: list[tuple], d: int, e: float, sl: float) -> tuple[float, float]:
    """v4.31-styring fra baren etter entry. bars = [(o, h, l, c, nymin)]. Returnerer (R, MFE i R)."""
    risk = abs(e - sl)
    stop, added, e2, mfe = sl, False, 0.0, 0.0
    for o, h, l, c, nm in bars:
        ss = SLIP if nm < 575 else 0.5
        if (d > 0 and l <= stop) or (d < 0 and h >= stop):
            x = stop - d * ss
            r = d * (x - e) / risk + (ADD_SIZE * d * (x - e2) / risk if added else 0.0)
            return r, mfe
        fav = (h - e) if d > 0 else (e - l)
        if fav >= TP_R * risk:
            tp = e + d * TP_R * risk
            return TP_R + (ADD_SIZE * d * (tp - e2) / risk if added else 0.0), max(mfe, TP_R)
        if not added and fav >= ADD_AT * risk:
            added, e2, stop = True, e + d * ADD_AT * risk + d * 1.0, e
        mfe = max(mfe, fav / risk)
        if mfe >= TRAIL_START:
            ns = e + d * (mfe - TRAIL_DIST) * risk
            if (d > 0 and ns > stop) or (d < 0 and ns < stop):
                stop = ns
    if not bars:
        return 0.0, 0.0
    x = bars[-1][3]
    return d * (x - e) / risk + (ADD_SIZE * d * (x - e2) / risk if added else 0.0), mfe


def analyze_day(nq: dict[int, tuple], es: dict[int, tuple], prev_nq: dict[int, tuple], week_open: float | None,
                skip_day: bool = False) -> dict | None:
    """nq/es: {NY-minutt: (o, h, l, c)} for dagen, prev_nq: forrige kalenderdag (for natt-rangen 18:00-).
    Returnerer None hvis boksen mangler data (helligdag, halv dag, hull)."""
    a, b = OPEN_MIN - RANGE_MIN, OPEN_MIN
    box = [nq[m] for m in range(a, b) if m in nq]
    sbox = [es[m] for m in range(a, b) if m in es]
    if len(box) < RANGE_MIN // 2 or len(sbox) < RANGE_MIN // 2 or (OPEN_MIN not in nq) or (EXIT_MIN - 30 not in nq):
        return None
    rH, rL = max(x[1] for x in box), min(x[2] for x in box)
    sH, sL = max(x[1] for x in sbox), min(x[2] for x in sbox)
    px = nq.get(OPEN_MIN - 1, box[-1])[3]
    mid = (rH + rL) / 2
    night = [v for m, v in prev_nq.items() if m >= 18 * 60] + [nq[m] for m in range(0, b) if m in nq]
    nH, nL = max(x[1] for x in night), min(x[2] for x in night)
    first30 = [nq[m] for m in range(b, b + 30) if m in nq]
    day_bars = [nq[m] for m in range(b, EXIT_MIN) if m in nq]
    out = {
        "px": round(px, 2), "box_pts": round(rH - rL, 2), "box_pct": round((rH - rL) / mid * 100, 4),
        "night_pct": round((nH - nL) / mid * 100, 4),
        "first30_pct": round((max(x[1] for x in first30) - min(x[2] for x in first30)) / mid * 100, 4) if first30 else None,
        "day_pct": round((max(x[1] for x in day_bars) - min(x[2] for x in day_bars)) / mid * 100, 4),
        "sweep": 0, "brk": 0, "v4": False, "ny3": False, "why": "", "R": None, "mfe": None,
    }
    # sweep innen 09:30/09:31
    k = side = None
    for m in range(b, b + BREAK_WINDOW):
        x = nq.get(m)
        if not x:
            continue
        up, dn = x[1] > rH, x[2] < rL
        if up and dn:
            out["why"] = "samme candle tok begge sider"
            return out
        if up or dn:
            k, side = m, (1 if up else -1)
            break
    if k is None:
        out["why"] = "ingen sweep 09:30-09:31"
        return out
    out["sweep"] = side
    q = None
    for m in range(k, k + CONFIRM_WAIT + 1):
        x = nq.get(m)
        if x and ((side > 0 and x[3] > rH) or (side < 0 and x[3] < rL)):
            q = m
            break
    if q is None:
        out["why"] = "ingen close utenfor innen 5 min"
        return out
    out["brk"] = side
    d = side
    us_first = any((es.get(m) and ((d > 0 and es[m][1] > sH) or (d < 0 and es[m][2] < sL))) for m in range(b, k))
    n0, s0 = nq.get(a, box[0])[3], es.get(a, sbox[0])[3]
    sq = es.get(q)
    rs = d * ((nq[q][3] / n0 - 1) - (sq[3] / s0 - 1)) * 1e4 if sq else None
    out["rs"] = round(rs, 1) if rs is not None else None
    out["v4"] = (not us_first) and rs is not None and rs > MIN_RS_BP
    pre = nq.get(479)
    wk_ok = week_open is not None and (px - week_open) * d > 0
    pre_ok = pre is not None and (px - pre[3]) * d > 0
    out["bias"] = "uke+pre" if wk_ok and pre_ok else "uke" if wk_ok else "pre" if pre_ok else "mot"
    if us_first:
        out["why"] = "US500 brøt først"
    elif not out["v4"]:
        out["why"] = f"NAS ikke sterk nok ({rs:.1f} bp)" if rs is not None else "mangler US500"
    elif skip_day:
        out["why"] = "CPI/FOMC-dag"
    elif not (wk_ok or pre_ok):
        out["why"] = "uke og 08:00-09:29 mot"
    out["ny3"] = out["v4"] and not skip_day and (wk_ok or pre_ok)
    # simulert R for alle brudd (også de som ble filtrert bort), så filtrene kan sammenlignes
    e = nq[q][3] + d * SLIP
    sl = rL if d > 0 else rH
    mn = MIN_SL_PCT / 100 * nq[q][3]
    sl = min(sl, e - mn) if d > 0 else max(sl, e + mn)
    rest = [nq[m] + (m,) for m in range(q + 1, EXIT_MIN) if m in nq]
    r, mfe = manage(rest, d, e, sl)
    out["R"], out["mfe"] = round(r, 2), round(mfe, 2)
    return out


# ---------------- Yahoo ----------------

def parse_chart(data: dict) -> list[tuple]:
    res = (data.get("chart") or {}).get("result") or []
    if not res:
        return []
    r = res[0]
    q = (r.get("indicators") or {}).get("quote") or [{}]
    q = q[0]
    out = []
    for i, ts in enumerate(r.get("timestamp") or []):
        o, h, l, c = (q.get(k, [None])[i] if i < len(q.get(k, [])) else None for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        out.append((_ny(ts), float(o), float(h), float(l), float(c)))
    return out


async def fetch_1m(client: httpx.AsyncClient, sym: str, start: datetime, end: datetime) -> list[tuple]:
    """1m-bars [start, end) i biter på maks 7 dager (Yahoos grense for 1m)."""
    out, t = [], start
    while t < end:
        t2 = min(end, t + timedelta(days=7))
        r = await client.get(URL.format(sym=sym, p1=int(t.timestamp()), p2=int(t2.timestamp())), headers=UA, timeout=20)
        r.raise_for_status()
        out += parse_chart(r.json())
        t = t2
    seen, uniq = set(), []
    for b in sorted(out):
        if b[0] not in seen:
            seen.add(b[0])
            uniq.append(b)
    return uniq


def week_open_of(bars: list[tuple], day: date) -> float | None:
    """Åpningen av uka (første bar fra søndag 18:00 NY) for NY-datoen day."""
    sunday = day - timedelta(days=(day.weekday() + 1) % 7)
    start = datetime.combine(sunday, time(17, 0))
    for b in bars:
        if b[0] >= start:
            return b[1] if b[0].date() <= day else None
    return None


def analyze_range(nq: list[tuple], es: list[tuple], days: list[date]) -> dict[str, dict]:
    res = {}
    for d in days:
        if d.weekday() >= 5:
            continue
        row = analyze_day(bars_by_minute(nq, d), bars_by_minute(es, d), bars_by_minute(nq, d - timedelta(days=1)),
                          week_open_of(nq, d), d in SKIP_DAYS)
        if row:
            row["src"] = "yahoo"
            res[d.isoformat()] = row
    return res


# ---------------- lagring ----------------

def stored(since: date | None = None) -> dict[str, dict]:
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import IntelBlob
    with SessionLocal() as s:
        rows = s.execute(select(IntelBlob).where(IntelBlob.key.like(BLOB + "%"))).scalars().all()
    out = {r.key[len(BLOB):]: r.data for r in rows}
    return {k: v for k, v in out.items() if not since or k >= since.isoformat()}


def save(rows: dict[str, dict]) -> None:
    from app.intel.service import set_blob
    for day, row in rows.items():
        set_blob(BLOB + day, row)


async def update(now: datetime | None = None) -> int:
    """Regn ut alle ferdige handelsdager de siste BACKFILL_DAYS som mangler. Returnerer antall nye dager."""
    now = (now or datetime.now(UTC)).astimezone(NY)
    last = now.date() if now.time() >= time(16, 10) else now.date() - timedelta(days=1)
    first = last - timedelta(days=BACKFILL_DAYS)
    have = stored(first)
    want = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    want = [d for d in want if d.weekday() < 5 and d.isoformat() not in have]
    if not want:
        return 0
    start = datetime.combine(min(want) - timedelta(days=7), time(0), NY).astimezone(UTC)
    end = datetime.combine(last + timedelta(days=1), time(0), NY).astimezone(UTC)
    async with httpx.AsyncClient() as client:
        nq = await fetch_1m(client, "NQ=F", start, end)
        es = await fetch_1m(client, "ES=F", start, end)
    rows = analyze_range(nq, es, want)
    save(rows)
    return len(rows)


# ---------------- historikk ----------------

_baseline: list[dict] | None = None


def baseline() -> list[dict]:
    global _baseline
    if _baseline is None:
        rows = []
        if BASELINE.exists():
            with BASELINE.open() as f:
                for r in csv.DictReader(f):
                    for k in ("box_pct", "night_pct", "first30_pct", "day_pct", "R", "mfe"):
                        r[k] = float(r[k]) if r.get(k) not in (None, "") else None
                    for k in ("sweep", "brk"):
                        r[k] = int(r[k])
                    for k in ("v4", "ny3"):
                        r[k] = r[k] == "1"
                    rows.append(r)
        _baseline = rows
    return _baseline


# ---------------- faktiske handler ----------------

def actual_trades(since: date) -> list[tuple[str, str, float]]:
    """(NY-dato, strategi, R) for lukkede NY-OD-handler fra EA-ene. Påfyll (kind=add) regnes inn i
    handelen samme dag, R = samlet P/L / risikoen i første posisjon."""
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import Signal
    t0 = datetime.combine(since, time(0), NY).astimezone(UTC)
    with SessionLocal() as s:
        rows = s.execute(select(Signal).where(Signal.strategy_id.in_(NYOD_STRATS), Signal.received_at >= t0,
                                              Signal.closed_at.is_not(None))).scalars().all()
    groups: dict[tuple[str, str], list[float]] = {}
    for r in rows:
        if r.close_profit is None:
            continue
        rec = r.received_at if r.received_at.tzinfo else r.received_at.replace(tzinfo=UTC)
        g = groups.setdefault((rec.astimezone(NY).date().isoformat(), r.strategy_id), [0.0, 0.0])
        g[0] += r.close_profit
        if (r.raw or {}).get("kind") != "add" and r.exec_risk:
            g[1] = r.exec_risk
    return [(d, sid, pnl / risk) for (d, sid), (pnl, risk) in sorted(groups.items()) if risk]


# ---------------- rapport ----------------

def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {"n": 0}
    med = lambda k: statistics.median([r[k] for r in rows if r.get(k) is not None]) if any(r.get(k) is not None for r in rows) else None
    sig = [r for r in rows if r["v4"]]
    ny3 = [r for r in rows if r["ny3"]]
    ratio = [r["first30_pct"] / r["box_pct"] for r in rows if r.get("first30_pct") and r.get("box_pct")]
    bn = [r["box_pct"] / r["night_pct"] for r in rows if r.get("night_pct") and r.get("box_pct")]
    rr = lambda xs: [r["R"] for r in xs if r.get("R") is not None]
    return {
        "n": n, "box": med("box_pct"), "night": med("night_pct"), "first30": med("first30_pct"),
        "ratio": statistics.median(ratio) if ratio else None, "bn": statistics.median(bn) if bn else None,
        "sweep": sum(1 for r in rows if r["sweep"]) / n, "brk": sum(1 for r in rows if r["brk"]) / n,
        "v4": len(sig) / n, "ny3n": len(ny3), "ny3": len(ny3) / n,
        "ny3_R": sum(rr(ny3)) / len(rr(ny3)) if rr(ny3) else None, "ny3_sum": sum(rr(ny3)),
        "ny3_win": sum(1 for x in rr(ny3) if x > 0) / len(rr(ny3)) if rr(ny3) else None,
        "brk_R": sum(rr([r for r in rows if r["brk"]])) / max(1, len(rr([r for r in rows if r["brk"]]))),
    }


def _metric(r: dict, key: str) -> float | None:
    if key == "bn":
        return r["box_pct"] / r["night_pct"] if r.get("night_pct") and r.get("box_pct") else None
    if key == "ratio":
        return r["first30_pct"] / r["box_pct"] if r.get("first30_pct") and r.get("box_pct") else None
    return r.get(key)


def window_percentile(base: list[dict], n: int, key: str, value: float) -> float | None:
    """Andel av alle løpende n-dagers vinduer i historikken med lavere median enn value (0-100)."""
    vals = [v for v in (_metric(r, key) for r in base) if v is not None]
    if n < 5 or len(vals) < n + 20 or value is None:
        return None
    meds = [statistics.median(vals[i:i + n]) for i in range(0, len(vals) - n + 1)]
    return sum(1 for m in meds if m < value) / len(meds) * 100


def _p(x, d=2, pct=False) -> str:
    if x is None:
        return "-"
    return f"{x * 100:.0f} %" if pct else f"{x:.{d}f}".replace(".", ",")


def _col(s: dict) -> list[str]:
    if not s.get("n"):
        return ["-"] * 11
    return [str(s["n"]), _p(s["box"], 2) + "%", _p(s["night"], 2) + "%", _p(s["bn"], 2), _p(s["first30"], 2) + "%",
            _p(s["ratio"], 1) + "x", _p(s["sweep"], pct=True), _p(s["v4"], pct=True), _p(s["ny3"], pct=True),
            str(s["ny3n"]), (_p(s["ny3_R"]) + "R") if s.get("ny3_R") is not None else "-"]


def report_text(now: datetime | None = None, days: int | None = None) -> str:
    now = (now or datetime.now(UTC)).astimezone(NY)
    rows = stored()
    base = baseline()
    after = [rows[k] for k in sorted(rows) if k >= CUTOVER.isoformat()]
    before = [rows[k] for k in sorted(rows) if k < CUTOVER.isoformat()]
    if days:
        cut = (now.date() - timedelta(days=days)).isoformat()
        after = [rows[k] for k in sorted(rows) if k >= max(cut, CUTOVER.isoformat())]
    last_year = [r for r in base if r["day"] >= (CUTOVER - timedelta(days=365)).isoformat()]
    S = {"hist": summarize(base), "y1": summarize(last_year), "pre": summarize(before), "post": summarize(after)}
    labels = ["Dager", "Boks", "Natt", "Boks/natt", "30 min", "30m/boks", "Sweep", "Brudd", "NY-OD-3",
              "NY-OD-3 stk", "Snitt R"]
    cols = [_col(S[k]) for k in ("hist", "y1", "pre", "post")]
    left = max(len(x) for x in labels)
    head = f"{'':{left}} {'21-26':>6} {'1 år':>6} {'Før':>6} {'Etter':>6}"
    table = [head] + [f"{labels[i]:{left}} " + " ".join(f"{c[i]:>6}" for c in cols) for i in range(len(labels))]
    lines = ["🔭 <b>NY-OD-monitor</b> · 23/5-handel fra 7.12.2026",
             f"Evaluering {EVAL_DAY.strftime('%d.%m.%Y')} · {len(after)} handelsdager etter, {len(before)} før (Yahoo NQ/ES)",
             "", "<pre>" + html.escape("\n".join(table)) + "</pre>"]
    post = S["post"]
    if post.get("n"):
        notes = []
        for key, name, v in (("box_pct", "Boksen", post["box"]), ("bn", "Boks/natt", post["bn"]),
                             ("first30_pct", "De første 30 min", post["first30"])):
            p = window_percentile(base, post["n"], key, v)
            if p is not None:
                notes.append(f"{name} er mindre enn i {100 - p:.0f} % av alle like lange perioder siden 2021"
                             if p < 50 else f"{name} er større enn i {p:.0f} % av alle like lange perioder siden 2021")
        lines += [""] + [f"• {html.escape(n)}" for n in notes]
        act = actual_trades(CUTOVER)
        if act:
            by = {}
            for _, sid, r in act:
                by.setdefault(sid, []).append(r)
            lines.append("• Ekte EA-handler etter 7.12: " + ", ".join(
                f"{sid} {len(v)} stk, {sum(v):+.1f}R".replace(".", ",") for sid, v in sorted(by.items())))
        if post["n"] < 30:
            lines.append(f"<i>Bare {post['n']} dager etter 7.12: for få til å konkludere (trenger ca. 40, "
                         "dvs. rundt 12.02.2027).</i>")
    else:
        lines.append("\n<i>Ingen handelsdager etter 7.12 er regnet ut ennå.</i>")
    recent = sorted(rows)[-5:]
    if recent:
        lines += ["", "<b>Siste dager</b>"]
        for k in recent:
            r = rows[k]
            dd = date.fromisoformat(k)
            res = ("🟢 " if r["ny3"] else "⚪ ") + ("brudd " + ("opp" if r["brk"] > 0 else "ned") if r["brk"] else "ingen brudd")
            if r.get("R") is not None:
                res += f" {r['R']:+.1f}R".replace(".", ",")
            why = f" ({r['why']})" if r.get("why") and not r["ny3"] else ""
            lines.append(f"{dd.strftime('%d.%m')}: boks {r['box_pts']:.0f} pkt ({_p(r['box_pct'], 2)} %) · "
                         f"{html.escape(res + why)}")
    lines += ["", "<i>Median per dag. Boks = 09:00-09:29 NY, natt = 18:00-09:29, 30 min = 09:30-09:59, i % av prisen. "
                  "Boks/natt og 30m/boks tåler at markedet er roligere eller villere enn før. Sweep/brudd/NY-OD-3 = "
                  "andel dager. Snitt R = simulert NY-OD-3 med v4.31-styring. "
                  "Historikk = Pepperstone NAS100, nå = NQ-futures: samme regler, litt ulik kilde.</i>"]
    return "\n".join(lines)


def week_key(now: datetime) -> str:
    y, w, _ = now.astimezone(OSLO).isocalendar()
    return f"{y}-W{w:02d}"


def weekly_due(now: datetime, last: str | None) -> bool:
    osl = now.astimezone(OSLO)
    wd, hh, mm = WEEKLY_AT
    after = osl.weekday() > wd or (osl.weekday() == wd and (osl.hour, osl.minute) >= (hh, mm))
    return after and last != week_key(now)


async def monitor_loop() -> None:
    """Oppdaterer dagene hvert 15. min (Yahoo) og sender rapporten fredag kveld uten lyd."""
    if os.getenv("NYOD_MONITOR", "on").lower() in ("off", "0", "false"):
        return
    from app.db import cas_setting, get_setting
    from app import telegram_bot
    await asyncio.sleep(20)
    while True:
        try:
            n = await update()
            if n:
                log.info("NY-OD-monitor: %d nye dager", n)
            now = datetime.now(UTC)
            last = get_setting("nyodmon_week")
            if weekly_due(now, last) and cas_setting("nyodmon_week", last, week_key(now)):
                await telegram_bot.send(report_text(now), kind="rapport", parse_mode="HTML", disable_notification=True)
        except Exception:
            log.exception("NY-OD-monitor feilet")
        await asyncio.sleep(900)
