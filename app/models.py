"""Databasetabeller."""
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Signal(Base):
    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    instrument: Mapped[str | None] = mapped_column(String(64), index=True)
    indicator: Mapped[str | None] = mapped_column(String(128), index=True)
    signal: Mapped[str | None] = mapped_column(String(64))
    price: Mapped[float | None] = mapped_column(Float)
    timeframe: Mapped[str | None] = mapped_column(String(16))
    bar_time: Mapped[str | None] = mapped_column(String(64))
    source_ip: Mapped[str | None] = mapped_column(String(64))
    # NEW -> APPROVED / REJECTED (settes fra Telegram)
    status: Mapped[str] = mapped_column(String(16), default="NEW", index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    telegram_message_id: Mapped[int | None] = mapped_column(Integer)
    raw: Mapped[dict] = mapped_column(JSON)
    # Ordre til MT5: SENDING / FILLED / FAILED / SKIPPED
    exec_status: Mapped[str | None] = mapped_column(String(16))
    exec_message: Mapped[str | None] = mapped_column(String(512))
    exec_order_id: Mapped[str | None] = mapped_column(String(64))
    exec_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exec_price: Mapped[float | None] = mapped_column(Float)
    exec_lot: Mapped[float | None] = mapped_column(Float)
    exec_sl: Mapped[float | None] = mapped_column(Float)
    exec_tp: Mapped[float | None] = mapped_column(Float)
    # Etter at traden er lukket (meldt av EA-en)
    close_price: Mapped[float | None] = mapped_column(Float)
    close_profit: Mapped[float | None] = mapped_column(Float)
    close_reason: Mapped[str | None] = mapped_column(String(32))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Manuelle endringer i MT5 (meldt av EA-en): antall SL/TP-flytt og gjeldende SL/TP
    manual_moves: Mapped[int | None] = mapped_column(Integer)
    cur_sl: Mapped[float | None] = mapped_column(Float)
    cur_tp: Mapped[float | None] = mapped_column(Float)
    # Ruting (strategies.yaml)
    strategy_id: Mapped[str | None] = mapped_column(String(32), index=True)
    account_id: Mapped[str | None] = mapped_column(String(32), index=True)
    event: Mapped[str | None] = mapped_column(String(32))
    mt5_symbol: Mapped[str | None] = mapped_column(String(32))
    magic: Mapped[int | None] = mapped_column(Integer)
    exec_risk: Mapped[float | None] = mapped_column(Float)  # risiko i USD (planlagt, saa faktisk)
    login: Mapped[str | None] = mapped_column(String(32), index=True)  # MT5-kontoen handelen ble tatt paa

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "strategy_id": self.strategy_id,
            "account_id": self.account_id,
            "event": self.event,
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "instrument": self.instrument,
            "indicator": self.indicator,
            "signal": self.signal,
            "price": self.price,
            "timeframe": self.timeframe,
            "bar_time": self.bar_time,
            "status": self.status,
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
            "source_ip": self.source_ip,
            "exec_status": self.exec_status,
            "exec_message": self.exec_message,
            "exec_order_id": self.exec_order_id,
            "exec_price": self.exec_price,
            "exec_sl": self.exec_sl,
            "exec_tp": self.exec_tp,
            "close_price": self.close_price,
            "close_profit": self.close_profit,
            "close_reason": self.close_reason,
            "closed_at": self.closed_at.isoformat() if self.closed_at else None,
        }


class Setting(Base):
    """Enkle noekkel/verdi-innstillinger, f.eks. hvilken Telegram-chat som eier boten."""
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(512))


class AccountState(Base):
    """Siste tilstand per konto, meldt av EA-en hvert par sekund."""
    __tablename__ = "account_state"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # konto-id fra strategies.yaml
    login: Mapped[str | None] = mapped_column(String(32))
    balance: Mapped[float | None] = mapped_column(Float)
    equity: Mapped[float | None] = mapped_column(Float)
    open_positions: Mapped[int | None] = mapped_column(Integer)
    initial_balance: Mapped[float | None] = mapped_column(Float)
    day_key: Mapped[str | None] = mapped_column(String(16))
    day_start_balance: Mapped[float | None] = mapped_column(Float)
    last_poll: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    algo: Mapped[str | None] = mapped_column(String(1))
    vps: Mapped[str | None] = mapped_column(String(1))
    ea_version: Mapped[str | None] = mapped_column(String(16))
    # Risikovakter: stoppet for dagen (day_key) / stoppet til /resume (maks tap)
    halted_day: Mapped[str | None] = mapped_column(String(16))
    halted_max: Mapped[bool] = mapped_column(Boolean, default=False)
    halt_reason: Mapped[str | None] = mapped_column(String(256))
    flatten_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    login_warned: Mapped[bool] = mapped_column(Boolean, default=False)


class EAState(Base):
    """Siste kontakt per EA. Flere EA-er kan kjoere paa samme konto (én per strategi)."""
    __tablename__ = "ea_state"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # strategi-id, ellers konto-id
    account_id: Mapped[str] = mapped_column(String(32), index=True)
    strategy_id: Mapped[str | None] = mapped_column(String(32))
    login: Mapped[str | None] = mapped_column(String(32))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[str | None] = mapped_column(String(16))
    algo: Mapped[str | None] = mapped_column(String(1))
    vps: Mapped[str | None] = mapped_column(String(1))
    login_warned: Mapped[bool] = mapped_column(Boolean, default=False)


class IntelItem(Base):
    """Én nyhet/post samlet inn av Fundamental Intelligence (app/intel)."""
    __tablename__ = "intel_item"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # sha1 av normalisert tittel
    source: Mapped[str] = mapped_column(String(32), index=True)
    source_name: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(512))
    summary: Mapped[str | None] = mapped_column(String(1024))
    url: Mapped[str | None] = mapped_column(String(1024))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    category: Mapped[str | None] = mapped_column(String(32), index=True)
    tags: Mapped[str | None] = mapped_column(String(256))
    score_nq: Mapped[float] = mapped_column(Float, default=0.0)  # -1 (bearish) .. +1 (bullish)
    score_es: Mapped[float] = mapped_column(Float, default=0.0)
    breaking: Mapped[bool] = mapped_column(Boolean, default=False)
    alerted: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_note: Mapped[str | None] = mapped_column(String(300))  # kort begrunnelse fra Claude
    topic: Mapped[str | None] = mapped_column(String(64), index=True)  # sak/tema fra Claude (samme sak = samme tema)
    move_pct: Mapped[float | None] = mapped_column(Float)  # Haiku: forventet kortsiktig bevegelse i NQ/ES (%, absolutt)


class TradeBiasLog(Base):
    """Hver endring av handels-BIAS (live eller låst), for etterkontroll mot NAS100."""
    __tablename__ = "trade_bias_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # live | locked
    label: Mapped[str] = mapped_column(String(8))
    score: Mapped[float] = mapped_column(Float)
    reasons: Mapped[str | None] = mapped_column(String(512))


class BiasSnapshot(Base):
    """Handels-BIAS hvert 2. minutt per symbol, med alle delene (marked, nyheter, kalender, Haiku).
    Brukes av /biasstats: hver trade kobles til biasen den hadde da den åpnet, og andre
    terskler og vekter kan regnes ut i ettertid uten å vente på nye data."""
    __tablename__ = "bias_snapshot"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    day: Mapped[str] = mapped_column(String(10))
    symbol: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(8))          # live-merkelapp (med 10 min hysterese)
    locked: Mapped[str | None] = mapped_column(String(8))  # låst 09:00 NY, ellers tom
    score: Mapped[float] = mapped_column(Float)            # samlet intraday-score (det merkelappen bygger på)
    quant: Mapped[float | None] = mapped_column(Float)     # regler uten Haiku
    market: Mapped[float | None] = mapped_column(Float)
    news: Mapped[float | None] = mapped_column(Float)
    calendar: Mapped[float | None] = mapped_column(Float)
    ai: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)
    override: Mapped[bool] = mapped_column(Boolean, default=False)  # superviktig nyhet aktiv
    price: Mapped[float | None] = mapped_column(Float)  # NQ/ES-futures (Yahoo, ca. 5 min oppdatering), for /biastreff


class IntelBlob(Base):
    """JSON-tilstand for intel (bias, kalender, markedsdata, 15:00-snapshot)."""
    __tablename__ = "intel_blob"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AccountRun(Base):
    """Én «periode» for en konto: én FTMO-fase (trial, fase 1, fase 2, funded) eller en Pepperstone-konto.

    Ny periode starter naar MT5-login-en for kontoen endres, eller med /fase. Brukes til maal,
    status (aktiv / bestått / feilet / avsluttet) og historikk i /stats.
    """
    __tablename__ = "account_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(String(32), index=True)
    login: Mapped[str | None] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))           # ftmo_trial / ftmo_p1 / ftmo_p2 / ftmo_funded / pepperstone / demo
    status: Mapped[str] = mapped_column(String(12), default="active")  # active / passed / failed / ended
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(256))
    initial_balance: Mapped[float | None] = mapped_column(Float)
    last_balance: Mapped[float | None] = mapped_column(Float)
    min_equity: Mapped[float | None] = mapped_column(Float)
    worst_day_loss: Mapped[float | None] = mapped_column(Float)   # USD, positivt tall (equity mot dagsstart)
    target_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------- trade-journal (app/journal.py) ----------------

class JournalTrade(Base):
    """Én posisjon i MT5, meldt av WZ_TradeJournal.mq5 (OnTradeTransaction) når den åpnes og lukkes.
    Nøkkel: (login, position_id) = MT5 sin posisjons-ID, den samme i alle deals for posisjonen."""
    __tablename__ = "journal_trade"
    __table_args__ = (UniqueConstraint("login", "position_id", name="uq_journal_login_pos"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    login: Mapped[str] = mapped_column(String(32), index=True)
    position_id: Mapped[str] = mapped_column(String(32))
    account_id: Mapped[str | None] = mapped_column(String(32))     # fra strategies.yaml, hvis kjent
    account_name: Mapped[str | None] = mapped_column(String(64))
    server: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str | None] = mapped_column(String(32))
    side: Mapped[str | None] = mapped_column(String(4))             # BUY | SELL
    volume: Mapped[float | None] = mapped_column(Float)
    entry_price: Mapped[float | None] = mapped_column(Float)
    exit_price: Mapped[float | None] = mapped_column(Float)
    sl: Mapped[float | None] = mapped_column(Float)
    tp: Mapped[float | None] = mapped_column(Float)
    profit: Mapped[float | None] = mapped_column(Float)              # netto: profit + provisjon + swap
    commission: Mapped[float | None] = mapped_column(Float)
    swap: Mapped[float | None] = mapped_column(Float)
    magic: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str | None] = mapped_column(String(8))            # EA | MANUAL
    strategy_name: Mapped[str | None] = mapped_column(String(64))    # EA-navn fra magic, hvis kjent
    comment: Mapped[str | None] = mapped_column(String(64))
    close_reason: Mapped[str | None] = mapped_column(String(16))     # SL | TP | MANUAL | SO | EA
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(8), default="open", index=True)          # open | closed
    journal_status: Mapped[str] = mapped_column(String(8), default="none", index=True)  # none | pending | done | skipped
    alert_message_id: Mapped[int | None] = mapped_column(Integer)
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0)
    last_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    raw: Mapped[dict | None] = mapped_column(JSON)


class JournalEntry(Base):
    """Journalen for én trade (1:1 med JournalTrade)."""
    __tablename__ = "journal_entry"

    trade_id: Mapped[int] = mapped_column(Integer, primary_key=True)  # JournalTrade.id
    followed_plan: Mapped[bool | None] = mapped_column(Boolean)
    setup: Mapped[str | None] = mapped_column(String(32))
    emotion: Mapped[str | None] = mapped_column(String(16))
    grade: Mapped[int | None] = mapped_column(Integer)                # 1-5, utførelse
    note: Mapped[str | None] = mapped_column(Text)
    voice_file_ids: Mapped[list | None] = mapped_column(JSON)         # Telegram file_id (talemeldinger)
    photo_file_ids: Mapped[list | None] = mapped_column(JSON)         # Telegram file_id (skjermbilder)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
