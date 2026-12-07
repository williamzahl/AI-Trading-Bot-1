"""Skyggemodus for handels-BIAS: lagrer biasen hvert 2. minutt og måler om den hjelper strategiene.

Hver lukkede trade (alle kontoer, uten påfyll) kobles til biasen for symbolet like før den åpnet
(siste logg, maks 5 min gammel). Så sammenlignes R for trades MED, MOT og NØYTRAL bias.
Fordi alle delene av scoren lagres (marked, nyheter, kalender, Haiku), kan andre terskler og
vekter regnes ut i ettertid: «hva hadde filteret spart med terskel 0,15 eller bare markedsdelen?».

Ingenting her påvirker ordreflyten: den leser bare tabellene.
"""
import html
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db import SessionLocal
from app.models import BiasSnapshot, Signal

log = logging.getLogger("smt-bot")
UTC = timezone.utc
OSLO = ZoneInfo("Europe/Oslo")
SYMBOLS = ("NAS100", "US500")
MATCH_WINDOW = timedelta(minutes=5)
THRESHOLDS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.40)
MIN_TRADES = 30  # under dette er tallene for usikre til å konkludere
WEEKLY_AT = (4, 22, 30)  # fredag 22:30 norsk tid
EVERY_MIN = max(1, int(os.getenv("INTEL_SNAPSHOT_MINUTES", "2")))  # 2 min, hverdager: ca. 60 MB per år i databasen
_last_minute: str | None = None


# ---------------- lagring ----------------

PRICE_SYM = {"NAS100": "NQ", "US500": "ES"}


def record(trade: dict, bias: dict, now: datetime, market: dict | None = None) -> bool:
    """Lagrer én rad per symbol hvert EVERY_MIN minutt (hverdager). Returnerer True hvis noe ble skrevet."""
    global _last_minute
    u = now.astimezone(UTC)
    minute = f"{u:%Y-%m-%dT%H}:{u.minute // EVERY_MIN}"
    if minute == _last_minute or not trade or not bias or now.astimezone(OSLO).weekday() >= 5:
        return False
    ov_until = trade.get("override_until")
    ov = bool(ov_until and now < datetime.fromisoformat(ov_until))
    with SessionLocal() as s:
        for sym in SYMBOLS:
            t = (trade.get("symbols") or {}).get(sym)
            r = (bias.get(sym) or {}).get("intraday")
            if not t or not r:
                continue
            s.add(BiasSnapshot(at=now, day=trade.get("day") or "", symbol=sym, label=t["live"]["label"],
                               locked=(t.get("locked") or {}).get("label"), score=float(r.get("score") or 0.0),
                               quant=r.get("quant"), market=r.get("market"), news=r.get("news"),
                               calendar=r.get("calendar"), ai=r.get("ai"), confidence=r.get("confidence"),
                               override=ov, price=((market or {}).get(PRICE_SYM[sym]) or {}).get("last")))
        s.commit()
    _last_minute = minute
    return True


def _aware(d: datetime | None) -> datetime | None:
    return None if d is None else d if d.tzinfo else d.replace(tzinfo=UTC)


def family(name: str | None) -> str:
    return "NY-OD" if "NY-OD" in (name or "").upper() or "NYSE-OD" in (name or "").upper() else "SMT-EMA"


def trades(since: datetime | None = None, now: datetime | None = None) -> list[dict]:
    """Lukkede trades (uten påfyll) med biasen ved inngang."""
    now = now or datetime.now(UTC)
    with SessionLocal() as s:
        first = s.scalar(select(BiasSnapshot.at).order_by(BiasSnapshot.at.asc()).limit(1))
        if first is None:
            return []
        start = max(_aware(first) - MATCH_WINDOW, since) if since else _aware(first) - MATCH_WINDOW
        rows = (s.query(Signal).filter(Signal.closed_at.isnot(None), Signal.exec_at.isnot(None),
                                       Signal.exec_at >= start, Signal.exec_at <= now)
                .order_by(Signal.exec_at.asc()).all())
        out = []
        for sig in rows:
            if (sig.raw or {}).get("kind") == "add" or not sig.exec_risk or sig.close_profit is None:
                continue
            sym = sig.instrument if sig.instrument in SYMBOLS else "NAS100"
            at = _aware(sig.exec_at)
            snap = s.scalars(select(BiasSnapshot).where(BiasSnapshot.symbol == sym, BiasSnapshot.at <= at,
                                                        BiasSnapshot.at >= at - MATCH_WINDOW)
                             .order_by(BiasSnapshot.at.desc()).limit(1)).first()
            side = 1 if (sig.signal or "").upper() == "BUY" else -1
            d = {"id": sig.id, "strategy": sig.strategy_id, "name": sig.indicator, "family": family(sig.indicator),
                 "side": side, "r": sig.close_profit / sig.exec_risk, "at": at}
            if snap:
                d.update(label=snap.label, locked=snap.locked, score=snap.score, quant=snap.quant,
                         market=snap.market, news=snap.news, calendar=snap.calendar, ai=snap.ai)
            out.append(d)
    return out


# ---------------- regning ----------------

def bucket(t: dict) -> str:
    lab = t.get("label")
    if lab is None:
        return "none"
    if lab == "NEUTRAL":
        return "neutral"
    return "with" if (lab == "LONG") == (t["side"] > 0) else "against"


def _against(score: float | None, side: int, thr: float) -> bool:
    return score is not None and abs(score) >= thr and (score > 0) != (side > 0)


def saved(ts: list[dict], thr: float, key: str = "score") -> tuple[int, float]:
    """(antall blokkert, R spart) hvis bare trades mot biasen (|score| >= thr) var blokkert.
    Positivt = filteret hadde hjulpet."""
    blocked = [t for t in ts if _against(t.get(key), t["side"], thr)]
    return len(blocked), -sum(t["r"] for t in blocked)


VARIANTS = (("Nå (med Haiku)", "score"), ("Uten Haiku", "quant"), ("Bare marked", "market"),
            ("Bare nyheter", "news"), ("Bare Haiku", "ai"))


# ---------------- tekst ----------------

def _r(x: float) -> str:
    return f"{x:+.2f} R".replace("-", "−")


def _line(icon: str, label: str, ts: list[dict]) -> str:
    if not ts:
        return f"{icon} {label}: 0"
    tot = sum(t["r"] for t in ts)
    wins = sum(1 for t in ts if t["r"] > 0)
    return f"{icon} {label}: {len(ts)} · {wins / len(ts) * 100:.0f} % · snitt {_r(tot / len(ts))} · sum {_r(tot)}"


def _block(title: str, ts: list[dict]) -> list[str]:
    known = [t for t in ts if t.get("label")]
    b = {k: [t for t in known if bucket(t) == k] for k in ("with", "against", "neutral")}
    lines = [f"<b>{html.escape(title)}</b> · {len(ts)} trades" + (f" ({len(ts) - len(known)} uten BIAS-data)"
                                                                   if len(known) < len(ts) else ""),
             _line("✅", "Med", b["with"]), _line("❌", "Mot", b["against"]), _line("⚪", "Nøytral", b["neutral"])]
    if b["against"]:
        lines.append(f"➡️ Filteret hadde spart {_r(-sum(t['r'] for t in b['against']))}")
    return lines


def report_text(now: datetime | None = None, days: int | None = None) -> str:
    from app.intel import service
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days) if days else None
    ts = trades(since, now)
    mode = service.bias_mode()
    head = ["📐 <b>BIAS-STATISTIKK</b> · " + (f"siste {days} dager" if days else "alt siden loggen startet"),
            "Modus: " + ("<b>skygge</b> (blokkerer ingenting)" if mode == "shadow" else "<b>filter</b> (blokkerer mot-bias)")]
    if not ts:
        return "\n".join(head + ["", "Ingen lukkede trades med BIAS-data ennå. Loggen fylles hvert 2. minutt på hverdager."])
    parts = ["\n".join(head)]
    for fam in ("SMT-EMA", "NY-OD"):
        mine = [t for t in ts if t["family"] == fam]
        if mine:
            parts.append("\n".join(_block(fam, mine)))

    known = [t for t in ts if t.get("label")]
    thr_lines = ["<b>Terskel</b> (blokker bare mot-bias over terskelen)"]
    best = None
    for thr in THRESHOLDS:
        n, r = saved(known, thr)
        thr_lines.append(f"{thr:.2f}: blokkerer {n} · sparer {_r(r)}")
        if n and (best is None or r > best[1]):
            best = (thr, r)
    if best and best[1] > 0:
        thr_lines.append(f"Best så langt: {best[0]:.2f}")
    parts.append("\n".join(thr_lines))

    var_lines = [f"<b>Vekter</b> (terskel {service.TRADE_THRESHOLD:.2f})"]
    for name, key in VARIANTS:
        have = [t for t in known if t.get(key) is not None]
        if not have:
            continue
        n, r = saved(have, service.TRADE_THRESHOLD, key)
        var_lines.append(f"{name}: blokkerer {n} · sparer {_r(r)}")
    parts.append("\n".join(var_lines))

    smt = sum(1 for t in known if t["family"] == "SMT-EMA")
    nyod = sum(1 for t in known if t["family"] == "NY-OD")
    note = ("<i>Sparer &gt; 0 betyr at filteret hadde hjulpet. Terskel og vekter er regnet uten "
            "10 min hysterese.</i>")
    if smt < 100 or nyod < MIN_TRADES:
        note += (f"\n<i>For lite data til å slå på filteret ennå (SMT {smt}/100, NY-OD {nyod}/{MIN_TRADES}).</i>")
    parts.append(note)
    return "\n\n".join(parts)[:3900]


def week_key(now: datetime) -> str:
    y, w, _ = now.astimezone(OSLO).isocalendar()
    return f"{y}-W{w:02d}"


def weekly_due(state: dict, now: datetime) -> bool:
    """Fredag fra 22:30 norsk tid (eller lørdag/søndag hvis den ble misset), én gang per uke."""
    osl = now.astimezone(OSLO)
    wd, hh, mm = WEEKLY_AT
    after = osl.weekday() > wd or (osl.weekday() == wd and (osl.hour, osl.minute) >= (hh, mm))
    return after and state.get("biasstats_week") != week_key(now)
