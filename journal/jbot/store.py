"""Lagring: MT5-deals og manuelle /trade blir til JournalTrade-rader."""
import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from jbot.db import SessionLocal
from jbot.models import JournalTrade

log = logging.getLogger("journal")
OSLO = ZoneInfo("Europe/Oslo")
OPEN_STATES = ("pending", "active")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def oslo(dt: datetime | None) -> datetime | None:
    dt = aware(dt)
    return dt.astimezone(OSLO) if dt else None


def fnum(v) -> float | None:
    try:
        x = float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    return x


def _ts(v) -> datetime | None:
    x = fnum(v)
    if not x or x <= 0:
        return None
    return datetime.fromtimestamp(x, tz=timezone.utc)


def get(trade_id: int) -> JournalTrade | None:
    with SessionLocal() as s:
        return s.get(JournalTrade, trade_id)


def save(trade_id: int, **fields) -> JournalTrade | None:
    with SessionLocal() as s:
        t = s.get(JournalTrade, trade_id)
        if not t:
            return None
        for k, v in fields.items():
            setattr(t, k, v)
        s.commit()
        s.refresh(t)
        return t


def ingest_deal(p: dict) -> tuple[JournalTrade | None, bool]:
    """Én MT5-deal fra Trade_Journal.mq5. Returnerer (trade, akkurat_lukket).

    Felt: account, position, deal, entry (in/out/inout/out_by), type (buy/sell), symbol, volume, price,
    profit (inkl. swap og kommisjon), sl, tp, magic, comment, time (unix UTC), final (1 = posisjonen er
    helt lukket), currency, og for ut-deals pos_side, pos_price, pos_time, pos_volume (fra åpnings-dealen).
    """
    account = str(p.get("account") or "").strip()[:64]
    position = str(p.get("position") or "").strip()[:64]
    deal = str(p.get("deal") or "").strip()
    entry = str(p.get("entry") or "").lower()
    if entry == "sl":  # SL/TP flyttet på en åpen posisjon
        return update_sltp(account, position, fnum(p.get("sl")), fnum(p.get("tp"))), False
    if not account or not position or not deal:
        return None, False
    dtype = str(p.get("type") or "").lower()
    vol = fnum(p.get("volume")) or 0.0
    price = fnum(p.get("price"))
    profit = fnum(p.get("profit")) or 0.0
    when = _ts(p.get("time")) or now_utc()
    final = str(p.get("final") or "0") in ("1", "true")

    with SessionLocal() as s:
        t = s.execute(select(JournalTrade).where(JournalTrade.account == account,
                                                 JournalTrade.position == position)).scalar_one_or_none()
        if t is None:
            t = JournalTrade(source="mt5", account=account, position=position, deals=[], exit_volume=0.0,
                             lot=0.0, checklist={}, steps={})
            s.add(t)
        if deal in (t.deals or []):
            return t, False
        t.deals = list(t.deals or []) + [deal]
        t.symbol = t.symbol or str(p.get("symbol") or "")[:32]
        t.currency = t.currency or str(p.get("currency") or "")[:8]
        mg = int(fnum(p.get("magic")) or 0)
        t.magic = t.magic or mg
        if p.get("comment") and not t.comment:
            t.comment = str(p["comment"])[:64]
        sl, tp = fnum(p.get("sl")), fnum(p.get("tp"))
        if sl and not t.sl:  # første SL = opprinnelig risiko (flyttet SL endrer den ikke)
            t.sl = sl
        if tp:
            t.tp = tp
        t.pnl = (t.pnl or 0.0) + profit

        if entry == "in":
            t.side = t.side or ("LONG" if dtype == "buy" else "SHORT")
            old = t.lot or 0.0
            if price:
                t.entry = price if not t.entry or old <= 0 else (t.entry * old + price * vol) / (old + vol)
            t.lot = old + vol
            t.opened_at = t.opened_at or when
        else:  # out / inout / out_by
            if not t.side:
                ps = str(p.get("pos_side") or "").lower()
                t.side = "LONG" if ps == "buy" else "SHORT" if ps == "sell" else ("SHORT" if dtype == "buy" else "LONG")
            if not t.entry:
                t.entry = fnum(p.get("pos_price"))
            if not t.lot:
                t.lot = fnum(p.get("pos_volume")) or vol
            t.opened_at = t.opened_at or _ts(p.get("pos_time"))
            if price:
                ev = t.exit_volume or 0.0
                t.exit = price if not t.exit or ev <= 0 else (t.exit * ev + price * vol) / (ev + vol)
                t.exit_volume = ev + vol
            if entry == "inout":
                final = True
        just_closed = False
        if final and t.status != "closed":
            t.status = "closed"
            t.closed_at = when
            just_closed = True
        s.commit()
        s.refresh(t)
        return t, just_closed


def just_opened(t: JournalTrade, p: dict, just_closed: bool) -> bool:
    """Første inn-deal på en ny posisjon, nylig (ikke gamle deals hentet inn etter omstart)."""
    if just_closed or t.status != "open" or str(p.get("entry") or "").lower() != "in" or len(t.deals or []) != 1:
        return False
    opened = aware(t.opened_at)
    return bool(opened) and now_utc() - opened < timedelta(minutes=15)


def update_sltp(account: str, position: str, sl: float | None, tp: float | None) -> JournalTrade | None:
    if not account or not position:
        return None
    with SessionLocal() as s:
        t = s.execute(select(JournalTrade).where(JournalTrade.account == account,
                                                 JournalTrade.position == position)).scalar_one_or_none()
        if t is None or t.status == "closed":
            return t
        if sl and not t.sl:
            t.sl = sl
        if tp:
            t.tp = tp
        s.commit()
        s.refresh(t)
        return t


def parse_manual(args: list[str]) -> dict:
    """/trade MNQ short 21500 21480 -40 [sl=21520 tp=21400 lot=2]"""
    pos = [a for a in args if "=" not in a]
    kv = dict(a.split("=", 1) for a in args if "=" in a)
    if len(pos) < 5:
        raise ValueError("Skriv: /trade SYMBOL long|short ENTRY EXIT P/L  (valgfritt sl= tp= lot=)")
    sym, side, entry, exit_, pnl = pos[:5]
    side = side.lower()
    if side in ("long", "buy", "kjøp", "l"):
        side = "LONG"
    elif side in ("short", "sell", "salg", "s"):
        side = "SHORT"
    else:
        raise ValueError("Retning må være long eller short")
    vals = {k: fnum(v) for k, v in (("entry", entry), ("exit", exit_), ("pnl", pnl))}
    if None in vals.values():
        raise ValueError("Entry, exit og P/L må være tall")
    return {"symbol": sym.upper()[:32], "side": side, **vals,
            "sl": fnum(kv.get("sl")), "tp": fnum(kv.get("tp")), "lot": fnum(kv.get("lot"))}


def add_manual(d: dict) -> JournalTrade:
    now = now_utc()
    with SessionLocal() as s:
        t = JournalTrade(source="manual", account="manuell", position=f"m{now.timestamp():.6f}",
                         symbol=d["symbol"], side=d["side"], entry=d["entry"], exit=d["exit"], pnl=d["pnl"],
                         sl=d.get("sl"), tp=d.get("tp"), lot=d.get("lot"), status="closed", closed_at=d.get("closed_at") or now,
                         opened_at=None, deals=[], checklist={}, steps={}, notified=True)
        s.add(t)
        s.commit()
        s.refresh(t)
        return t


def oslo_day_bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time(0), OSLO).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def closed_between(start: datetime, end: datetime) -> list[JournalTrade]:
    with SessionLocal() as s:
        return list(s.execute(select(JournalTrade).where(
            JournalTrade.status == "closed", JournalTrade.jstate != "deleted",
            JournalTrade.closed_at >= start, JournalTrade.closed_at < end)
            .order_by(JournalTrade.closed_at)).scalars())


def missing() -> list[JournalTrade]:
    """Lukkede trades uten ferdig journal (eldste først)."""
    with SessionLocal() as s:
        return list(s.execute(select(JournalTrade).where(
            JournalTrade.status == "closed", JournalTrade.jstate.in_(OPEN_STATES))
            .order_by(JournalTrade.closed_at)).scalars())


def unnotified() -> list[JournalTrade]:
    with SessionLocal() as s:
        return list(s.execute(select(JournalTrade).where(
            JournalTrade.status == "closed", JournalTrade.notified.is_(False))).scalars())


def claim_reminder(trade_id: int, current: int, now: datetime | None = None) -> bool:
    """Atomisk: bare én prosess sender påminnelse nr. current+1."""
    with SessionLocal() as s:
        res = s.execute(update(JournalTrade).where(JournalTrade.id == trade_id, JournalTrade.reminders == current)
                        .values(reminders=current + 1, last_reminder_at=now or now_utc()))
        s.commit()
        return res.rowcount == 1


def claim_notify(trade_id: int) -> bool:
    with SessionLocal() as s:
        res = s.execute(update(JournalTrade).where(JournalTrade.id == trade_id, JournalTrade.notified.is_(False))
                        .values(notified=True))
        s.commit()
        return res.rowcount == 1


def reset_before(cutoff: datetime, created: bool = False, keep_pdf: bool = False) -> int:
    """Skjul (myk sletting) alle trades fra før cutoff (lukketid, eller lagt inn-tid med created=True).
    keep_pdf: trades som har en importert PDF beholdes (og hentes tilbake hvis de ble skjult). Kan angres (jstate)."""
    n = 0
    with SessionLocal() as s:
        for t in s.execute(select(JournalTrade)).scalars():
            when = aware(t.created_at) if created else aware(t.closed_at or t.opened_at or t.created_at)
            if not when or when >= cutoff:
                continue
            if keep_pdf and t.pdf_sha and t.pdf_name and t.ai_review:
                if t.jstate == "deleted":
                    t.jstate = "done"
                continue
            if t.jstate != "deleted":
                t.jstate, t.stage, t.notified = "deleted", "", True
                n += 1
        s.commit()
    return n


def pdfs_for_month(month: str) -> list[JournalTrade]:
    with SessionLocal() as s:
        return list(s.execute(select(JournalTrade).where(JournalTrade.pdf_month == month, JournalTrade.jstate != "deleted")
                              .order_by(JournalTrade.closed_at)).scalars())


def pdf_months() -> list[str]:
    with SessionLocal() as s:
        rows = s.execute(select(JournalTrade.pdf_month).where(JournalTrade.pdf_month != "", JournalTrade.jstate != "deleted").distinct()).scalars()
        return sorted(rows)


def pdf_bytes(trade_id: int) -> tuple[str, bytes] | None:
    with SessionLocal() as s:
        t = s.get(JournalTrade, trade_id)
        if not t or not t.pdf:
            return None
        return t.pdf_name, t.pdf


# ---------------------------------------------------------------- bilder fra nettsiden

MAX_SIDE = 2200


def shrink_image(raw: bytes) -> tuple[bytes, str]:
    """Skaler ned store skjermbilder og lagre som JPEG (skarpt nok for grafer, ~5x mindre enn PNG)."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(raw))
    im = im.convert("RGB")
    if max(im.size) > MAX_SIDE:
        im.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue(), "image/jpeg"


def add_image(trade_id: int, raw: bytes) -> str:
    """Lagrer bildet og returnerer en referanse ("db:ID") som brukes i steps[*].photos."""
    from jbot.models import JournalImage
    data, mime = shrink_image(raw)
    with SessionLocal() as s:
        im = JournalImage(trade_id=trade_id, data=data, mime=mime)
        s.add(im)
        s.commit()
        return f"db:{im.id}"


def image_bytes(ref: str) -> tuple[bytes, str] | None:
    from jbot.models import JournalImage
    if not ref.startswith("db:") or not ref[3:].isdigit():
        return None
    with SessionLocal() as s:
        im = s.get(JournalImage, int(ref[3:]))
        return (im.data, im.mime) if im else None
