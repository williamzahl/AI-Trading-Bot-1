"""Importer trade-case-PDF-er (fra mappen på PC-en eller nettsiden) inn i journalen og statistikken."""
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from jbot import ai, store
from jbot.db import SessionLocal
from jbot.models import JournalTrade

log = logging.getLogger("journal")
MATCH_WINDOW = timedelta(minutes=30)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_by_sha(h: str) -> JournalTrade | None:
    with SessionLocal() as s:
        return s.execute(select(JournalTrade).where(JournalTrade.pdf_sha == h)).scalars().first()


def _dt(x):
    if not x:
        return None
    try:
        d = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=store.OSLO)).astimezone(timezone.utc)


def find_mt5_match(side: str, closed_at) -> JournalTrade | None:
    """MT5-traden som PDF-en handler om: samme retning, lukket innen 30 min, ikke importert fra før."""
    if not closed_at:
        return None
    with SessionLocal() as s:
        rows = s.execute(select(JournalTrade).where(
            JournalTrade.source == "mt5", JournalTrade.side == side, JournalTrade.jstate != "deleted",
            JournalTrade.pdf_sha == "", JournalTrade.closed_at >= closed_at - MATCH_WINDOW,
            JournalTrade.closed_at <= closed_at + MATCH_WINDOW)).scalars().all()
    return min(rows, key=lambda t: abs(store.aware(t.closed_at) - closed_at), default=None)


def _steps(items) -> dict:
    out = {}
    for it in items or []:
        n = it.get("step")
        lines = [ln.strip() for ln in it.get("lines") or [] if ln and ln.strip()]
        if isinstance(n, int) and 1 <= n <= 5 and lines:
            out[str(n)] = {"photos": [], "captions": [], "texts": ["\n".join(lines)], "voices": 0}
    return out


async def import_pdf(data: bytes, filename: str = "") -> tuple[int | None, str]:
    """Returnerer (trade-id, status). Status: duplicate / matched / created / no_ai / failed / not_pdf."""
    if data[:4] != b"%PDF":
        return None, "not_pdf"
    h = sha(data)
    old = find_by_sha(h)
    if old:
        return old.id, "duplicate"
    if not ai.enabled():
        return None, "no_ai"
    d = await ai.read_pdf(data)
    if not d:
        return None, "failed"
    tr, review = d["trade"], d["review"]
    closed, opened = _dt(tr.get("closed_at")), _dt(tr.get("opened_at"))
    side = tr.get("side") or ""
    name = (filename or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1][:120] or f"import-{h[:8]}.pdf"
    when = closed or store.now_utc()
    common = dict(
        jstate="done", stage="", done_at=store.now_utc(), pdf=data, pdf_name=name, pdf_sha=h,
        pdf_month=store.oslo(when).strftime("%Y-%m"), setup=tr.get("setup") or "",
        title=(tr.get("title") or "")[:120], notes=tr.get("notes") or "", steps=_steps(tr.get("steps")),
        checklist={k: bool(v) for k, v in (tr.get("checklist") or {}).items() if v is not None},
        followed_plan=tr.get("followed_plan"), ai_review=review, ai_model=str(review.get("_model") or ""),
        ai_at=store.now_utc(), notified=True)
    match = find_mt5_match(side, closed)
    if match:
        # MT5-tallene er fasit; PDF-en gir journalen.
        store.save(match.id, **common)
        return match.id, "matched"
    t = store.add_manual({"symbol": (tr.get("symbol") or "?").upper()[:32], "side": side or "LONG",
                          "entry": tr.get("entry"), "exit": tr.get("exit"), "pnl": tr.get("pnl"),
                          "sl": tr.get("stop"), "tp": tr.get("target"), "closed_at": closed})
    store.save(t.id, opened_at=opened, currency=(tr.get("currency") or "USD")[:8], source="pdf", **common)
    return t.id, "created"
