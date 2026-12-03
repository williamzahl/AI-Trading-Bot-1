"""Økonomisk kalender: forventning (ForexFactory sin gratis ukefil) og faktisk tall
(BLS sitt gratis API) for CPI, PPI, NFP, ledighet og timelønn.

Overraskelse = faktisk − forventning. Varm inflasjon/sterke jobbtall gir høyere
renter og er bearish for indeksene (tech mest). Fortegnet er regimeavhengig,
men dette er hovedregelen i dagens marked.
"""
import logging
import re
from datetime import datetime, timezone

import httpx

from app.intel.feeds import UA

log = logging.getLogger("smt-bot")
FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"

# ForexFactory-tittel -> (BLS-serie, beregning, skala for «én overraskelse», følsomhet for aksjer)
BLS_MAP = {
    "cpi m/m": ("CUSR0000SA0", "mom", 0.1, -1.0),
    "core cpi m/m": ("CUSR0000SA0L1E", "mom", 0.1, -1.0),
    "cpi y/y": ("CUUR0000SA0", "yoy", 0.1, -0.8),
    "ppi m/m": ("WPSFD4", "mom", 0.2, -0.5),
    "core ppi m/m": ("WPSFD49104", "mom", 0.2, -0.5),
    "non-farm employment change": ("CES0000000001", "diff", 50.0, -0.5),
    "unemployment rate": ("LNS14000000", "level", 0.1, 0.3),
    "average hourly earnings m/m": ("CES0500000003", "mom", 0.1, -0.6),
}


def num(s) -> float | None:
    if s is None:
        return None
    m = re.search(r"-?\d+(\.\d+)?", str(s).replace(",", ""))
    if not m:
        return None
    v = float(m.group())
    if str(s).strip().upper().endswith("M"):
        v *= 1000  # millioner -> tusen
    return v


async def fetch_ff() -> list[dict]:
    async with httpx.AsyncClient() as c:
        r = await c.get(FF_URL, headers=UA, timeout=15)
        r.raise_for_status()
        rows = r.json()
    out = []
    for e in rows:
        if e.get("country") != "USD" or e.get("impact") not in ("High", "Medium"):
            continue
        try:
            when = datetime.fromisoformat(e["date"]).astimezone(timezone.utc)
        except (KeyError, ValueError):
            continue
        out.append({"title": e.get("title", ""), "time": when.isoformat(), "impact": e["impact"],
                    "forecast": e.get("forecast") or None, "previous": e.get("previous") or None,
                    "actual": e.get("actual") or None})
    return sorted(out, key=lambda x: x["time"])


def _bls_value(series: list[dict], how: str, release: datetime) -> float | None:
    rows = sorted((d for d in series if d["period"].startswith("M") and d["period"] != "M13"),
                  key=lambda d: (int(d["year"]), int(d["period"][1:])), reverse=True)
    if len(rows) < 2:
        return None
    y, m = int(rows[0]["year"]), int(rows[0]["period"][1:])
    exp_y, exp_m = (release.year, release.month - 1) if release.month > 1 else (release.year - 1, 12)
    if (y, m) != (exp_y, exp_m):
        return None  # tallet for denne måneden er ikke publisert ennå
    v = [float(d["value"]) for d in rows]
    if how == "mom":
        return round((v[0] / v[1] - 1) * 100, 1)
    if how == "yoy":
        return round((v[0] / v[12] - 1) * 100, 1) if len(v) > 12 else None
    if how == "diff":
        return round(v[0] - v[1], 0)
    return v[0]


async def fill_actuals(events: list[dict], now: datetime | None = None) -> None:
    """Henter faktisk tall fra BLS for publiserte hendelser som mangler det."""
    now = now or datetime.now(timezone.utc)
    todo = [e for e in events if not e.get("actual") and e["title"].lower() in BLS_MAP
            and datetime.fromisoformat(e["time"]) <= now]
    if not todo:
        return
    ids = sorted({BLS_MAP[e["title"].lower()][0] for e in todo})
    async with httpx.AsyncClient() as c:
        r = await c.post(BLS_URL, json={"seriesid": ids}, headers=UA, timeout=20)
        r.raise_for_status()
        res = r.json()
    series = {s["seriesID"]: s.get("data", []) for s in (res.get("Results") or {}).get("series", [])}
    for e in todo:
        sid, how, *_ = BLS_MAP[e["title"].lower()]
        val = _bls_value(series.get(sid, []), how, datetime.fromisoformat(e["time"]))
        if val is not None:
            unit = "K" if how == "diff" else "%"
            e["actual"] = f"{val:g}{unit}"
            e["actual_source"] = "BLS"


def surprise(e: dict) -> float | None:
    """-1..+1 for aksjer: negativ = bearish overraskelse."""
    a, f = num(e.get("actual")), num(e.get("forecast"))
    m = BLS_MAP.get(e["title"].lower())
    if a is None or f is None or not m:
        return None
    _, _, scale, sens = m
    return max(-1.0, min(1.0, round(sens * (a - f) / scale * 0.5, 2)))
