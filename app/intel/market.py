"""Markedsdata (gratis Yahoo Finance chart-API) og tekniske bias-faktorer.

NQ=F / ES=F (futures, handles nesten døgnet rundt), ^VIX, ^TNX (10-års rente),
DX-Y.NYB (dollar). Brukes til intraday (endring siden gårsdagens oppgjør),
swing (EMA20, 5 dager) og lang sikt (EMA50/200, 20 dager).
"""
import asyncio
import logging

import httpx

from app.intel.feeds import UA

log = logging.getLogger("smt-bot")
SYMBOLS = {"NQ": "NQ=F", "ES": "ES=F", "VIX": "^VIX", "TNX": "^TNX", "DXY": "DX-Y.NYB"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1y&interval=1d"


def ema(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    k = 2 / (n + 1)
    e = sum(values[:n]) / n
    for v in values[n:]:
        e = v * k + e * (1 - k)
    return e


def summarize(data: dict) -> dict:
    res = data["chart"]["result"][0]
    meta = res["meta"]
    closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
    last = meta.get("regularMarketPrice") or closes[-1]
    # Siste daglige bar er dagens (pågående) bar; forrige oppgjør er nest siste close.
    prev = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
    hist = closes[:-1] + [last]
    pct = lambda a, b: (a / b - 1) * 100 if a and b else None
    return {
        "last": last, "prev_close": prev, "chg": last - prev if prev else None, "chg_pct": pct(last, prev),
        "ret5": pct(last, hist[-6]) if len(hist) > 6 else None,
        "ret20": pct(last, hist[-21]) if len(hist) > 21 else None,
        "ema20": ema(hist, 20), "ema50": ema(hist, 50), "ema200": ema(hist, 200),
        "time": meta.get("regularMarketTime"),
    }


async def fetch_market() -> tuple[dict, dict[str, str]]:
    out, status = {}, {}
    async with httpx.AsyncClient() as client:
        async def one(name, sym):
            try:
                r = await client.get(URL.format(sym=sym), headers=UA, timeout=15)
                r.raise_for_status()
                out[name] = summarize(r.json())
                status[name] = "ok"
            except Exception as e:
                status[name] = f"{type(e).__name__}: {str(e)[:100]}"
        await asyncio.gather(*(one(n, s) for n, s in SYMBOLS.items()))
    return out, status


def _clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def _avg(parts: list[tuple[float, float]]) -> float:
    w = sum(p[1] for p in parts)
    return sum(p[0] * p[1] for p in parts) / w if w else 0.0


def factors(mkt: dict, sym: str) -> dict[str, tuple[float, list[str]]]:
    """Tekniske faktorer per horisont for NQ eller ES: (score, begrunnelser)."""
    m = mkt.get(sym) or {}
    vix, tnx, dxy = mkt.get("VIX") or {}, mkt.get("TNX") or {}, mkt.get("DXY") or {}
    name = "NQ" if sym == "NQ" else "ES"
    rate_w = 1.0 if sym == "NQ" else 0.7  # tech er mer rentesensitiv

    intra, why_i = [], []
    if m.get("chg_pct") is not None:
        intra.append((_clip(m["chg_pct"] / 0.8), 3))
        why_i.append(f"{name}-futures {m['chg_pct']:+.2f}% siden oppgjør")
    if vix.get("chg_pct") is not None:
        intra.append((_clip(-vix["chg_pct"] / 8), 1.5))
        why_i.append(f"VIX {vix['chg_pct']:+.1f}% ({vix['last']:.1f})")
    if tnx.get("chg") is not None:
        bps = tnx["chg"] * 100 if tnx["last"] < 20 else tnx["chg"] * 10  # ^TNX i prosent (eller x10)
        intra.append((_clip(-bps / 6) * rate_w, 1.5))
        why_i.append(f"10-års rente {bps:+.1f} bp")
    if dxy.get("chg_pct") is not None:
        intra.append((_clip(-dxy["chg_pct"] / 0.5), 0.5))
        why_i.append(f"Dollar {dxy['chg_pct']:+.2f}%")

    swing, why_s = [], []
    if m.get("ema20"):
        d = (m["last"] / m["ema20"] - 1) * 100
        swing.append((_clip(d / 2), 2))
        why_s.append(f"{name} {d:+.1f}% fra EMA20")
    if m.get("ret5") is not None:
        swing.append((_clip(m["ret5"] / 3), 1.5))
        why_s.append(f"5 dager {m['ret5']:+.1f}%")
    if vix.get("last"):
        swing.append((_clip((18 - vix["last"]) / 8), 1))
        why_s.append(f"VIX-nivå {vix['last']:.1f}")

    long, why_l = [], []
    if m.get("ema200"):
        d = (m["last"] / m["ema200"] - 1) * 100
        long.append((_clip(d / 6), 2))
        why_l.append(f"{name} {d:+.1f}% fra EMA200")
    if m.get("ema50") and m.get("ema200"):
        up = m["ema50"] > m["ema200"]
        long.append((0.6 if up else -0.6, 1.5))
        why_l.append("EMA50 over EMA200" if up else "EMA50 under EMA200")
    if m.get("ret20") is not None:
        long.append((_clip(m["ret20"] / 6), 1))
        why_l.append(f"20 dager {m['ret20']:+.1f}%")

    return {"intraday": (_avg(intra), why_i), "swing": (_avg(swing), why_s), "long": (_avg(long), why_l)}


# ---------------- Fear & Greed (CNN) ----------------

FG_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
FG_NO = {"extreme fear": "ekstrem frykt", "fear": "frykt", "neutral": "nøytral", "greed": "grådighet",
         "extreme greed": "ekstrem grådighet"}


def parse_fear_greed(data: dict) -> dict | None:
    fg = data.get("fear_and_greed") or {}
    if fg.get("score") is None:
        return None
    r = lambda k: round(float(fg[k]), 1) if fg.get(k) is not None else None
    rating = str(fg.get("rating") or "").lower()
    return {"score": r("score"), "rating": rating, "rating_no": FG_NO.get(rating, rating),
            "prev_close": r("previous_close"), "week_ago": r("previous_1_week"), "month_ago": r("previous_1_month")}


async def fetch_fear_greed() -> tuple[dict | None, str]:
    """CNN Fear & Greed (0 = ekstrem frykt, 100 = ekstrem grådighet). Gratis, uten nøkkel."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/124.0 Safari/537.36", "Referer": "https://edition.cnn.com/", "Accept": "application/json"}
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(FG_URL, headers=headers, timeout=15)
            r.raise_for_status()
            fg = parse_fear_greed(r.json())
        return fg, "ok" if fg else "tomt svar"
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:100]}"
