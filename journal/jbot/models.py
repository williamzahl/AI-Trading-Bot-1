"""Tabeller for trade-journalen (prefiks jr_)."""
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from jbot.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JournalTrade(Base):
    """Én trade (én MT5-posisjon eller én manuell /trade) og journalen for den."""
    __tablename__ = "jr_trades"
    __table_args__ = (UniqueConstraint("account", "position", name="uq_jr_account_position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source: Mapped[str] = mapped_column(String(16), default="mt5")          # mt5 / manual
    account: Mapped[str] = mapped_column(String(64), default="")             # MT5-login eller "manuell"
    position: Mapped[str] = mapped_column(String(64), default="")            # MT5 position id / manuell nr
    symbol: Mapped[str] = mapped_column(String(32), default="")
    side: Mapped[str] = mapped_column(String(8), default="")                 # LONG / SHORT
    lot: Mapped[float | None] = mapped_column(Float)
    entry: Mapped[float | None] = mapped_column(Float)
    exit: Mapped[float | None] = mapped_column(Float)
    sl: Mapped[float | None] = mapped_column(Float)
    tp: Mapped[float | None] = mapped_column(Float)
    pnl: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="")
    magic: Mapped[int] = mapped_column(Integer, default=0)                   # 0 = manuell i MT5
    comment: Mapped[str] = mapped_column(String(64), default="")
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(8), default="open")          # open / closed
    deals: Mapped[list] = mapped_column(JSON, default=list)                  # MT5 deal-tickets vi har sett
    exit_volume: Mapped[float] = mapped_column(Float, default=0.0)          # for snitt-exit ved delvis lukking

    # Journal
    jstate: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending/active/done/skipped
    stage: Mapped[str] = mapped_column(String(24), default="")              # hvor i flyten vi er
    reminders: Mapped[int] = mapped_column(Integer, default=0)
    last_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified: Mapped[bool] = mapped_column(Boolean, default=False)          # lukkevarselet er sendt
    followed_plan: Mapped[bool | None] = mapped_column(Boolean)
    setup: Mapped[str] = mapped_column(String(32), default="")
    emotion: Mapped[str] = mapped_column(String(16), default="")
    grade: Mapped[int | None] = mapped_column(Integer)
    checklist: Mapped[dict] = mapped_column(JSON, default=dict)              # nøkkel -> true/false
    steps: Mapped[dict] = mapped_column(JSON, default=dict)                  # "1".."5" -> {photos, texts, voices}
    title: Mapped[str] = mapped_column(String(120), default="")
    wrong: Mapped[str] = mapped_column(Text, default="")                     # tapere: hva gikk galt
    broke: Mapped[str] = mapped_column(String(32), default="")              # tapere: sjekkpunkt jeg brøt
    differently: Mapped[str] = mapped_column(Text, default="")              # tapere: hva gjør jeg annerledes
    notes: Mapped[str] = mapped_column(Text, default="")
    thoughts: Mapped[list | None] = mapped_column(JSON)                      # frie tanker skrevet mellom knappene
    voices: Mapped[int] = mapped_column(Integer, default=0)                  # antall talemeldinger (frie notater)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_review: Mapped[dict | None] = mapped_column(JSON)                    # AI-vurdering (se jbot/ai.py)
    ai_model: Mapped[str] = mapped_column(String(48), default="")
    ai_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pdf_sha: Mapped[str] = mapped_column(String(64), default="", index=True)  # importert PDF (dedupe)
    pdf: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    pdf_name: Mapped[str] = mapped_column(String(120), default="")
    pdf_month: Mapped[str] = mapped_column(String(7), default="", index=True)  # "2026-12" = mappe per måned

    @property
    def loser(self) -> bool:
        return self.pnl is not None and self.pnl < 0

    @property
    def is_ea(self) -> bool:
        return self.source == "mt5" and bool(self.magic)


class JournalImage(Base):
    """Skjermbilde lastet opp fra nettsiden (Telegram-bilder ligger hos Telegram)."""
    __tablename__ = "jr_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_id: Mapped[int] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    mime: Mapped[str] = mapped_column(String(32), default="image/jpeg")
    data: Mapped[bytes] = mapped_column(LargeBinary)
