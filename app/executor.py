"""Legger godkjente signaler i koe for riktig kontos EA, etter alle risikosjekker.

Flyt: TradingView -> Render (strategi -> konto) -> sjekker -> koe -> EA paa kontoen.
Sjekkene kjoeres her og paa nytt naar EA-en henter ordren.
"""
import logging
from datetime import datetime, timezone

from app import guards, registry
from app.db import SessionLocal
from app.models import Signal
from app.registry import Account, Strategy

log = logging.getLogger("smt-bot")


class Skip(Exception):
    pass


def tag(strat: Strategy | None, acc: Account | None = None) -> str:
    if not strat:
        return "[ukjent]"
    acc = acc or registry.get().account(strat.account_id)
    return f"[{strat.name} · {acc.name if acc else strat.account_id}]"


def mt5_symbol(sig: Signal, strat: Strategy, acc: Account) -> str:
    canon = registry.canonical_symbol(sig.instrument)
    if strat.symbols and canon not in strat.symbols:
        raise Skip(f"{sig.instrument} er ikke blant symbolene til {strat.id} ({', '.join(strat.symbols)})")
    sym = acc.mt5_symbol(canon or "")
    if not sym:
        raise Skip(f"{canon} mangler i symbolkartet til kontoen {acc.id}")
    return sym


def check_all(sig: Signal, strat: Strategy, acc: Account, *, at_fetch: bool = False) -> None:
    """Kaster Skip med grunnen hvis ordren ikke skal sendes."""
    why = guards.account_block(acc) or guards.strategy_block(strat, acc)
    if why:
        raise Skip(why)
    received = guards.aware(sig.received_at)
    age_min = (datetime.now(timezone.utc) - received).total_seconds() / 60
    if age_min > strat.max_signal_age_min:
        raise Skip(f"signalet er {age_min:.0f} min gammelt (maks {strat.max_signal_age_min:g})")
    if at_fetch:
        return
    others = [o for o in guards.open_orders(acc.id) if o.id != sig.id]
    st = guards.get_state(acc.id)
    n_open = max(len(others), (st.open_positions or 0) if st else 0)  # EA teller ogsaa manuelle
    if n_open >= acc.max_open_positions:
        raise Skip(f"kontoen har allerede {n_open} åpen(e) posisjon(er)/ordre (maks {acc.max_open_positions})")
    mine = [o for o in others if o.strategy_id == strat.id]
    if len(mine) >= strat.max_open:
        raise Skip(f"strategien har allerede {len(mine)} åpen(e) ordre (maks {strat.max_open})")


async def queue_signal(sig_id: int) -> tuple[str, str]:
    """Returnerer (exec_status, tekst til Telegram)."""
    reg = registry.get()
    with SessionLocal() as s:
        sig = s.get(Signal, sig_id)
        if not sig:
            return "FAILED", "Fant ikke signalet."
        if sig.exec_status in ("SENDING", "QUEUED", "FILLED"):
            return sig.exec_status, f"Ordre for #{sig.id} er allerede {sig.exec_status}."
        strat, acc = reg.resolve(sig.strategy_id)
        if not strat or not acc:
            return "SKIPPED", f"⛔ #{sig.id}: ukjent strategi, ingen ordre."
        try:
            sig.mt5_symbol = mt5_symbol(sig, strat, acc)
            check_all(sig, strat, acc)
            risk, risk_txt = guards.planned_risk(strat, acc)
            if not risk:
                raise Skip(f"kan ikke regne risiko: {risk_txt}")
            room = guards.risk_room(acc)
            if room is not None and risk > room:
                raise Skip(f"risiko {risk:.0f} $ er mer enn det er rom for før stoppgrensen ({max(room, 0):.0f} $)")
            sig.magic = strat.magic
            sig.exec_risk = risk
            sig.exec_status = "QUEUED"
            text = (f"📨 {tag(strat, acc)} Ordre #{sig.id} {sig.signal} {sig.mt5_symbol} i kø "
                    f"(risiko {risk_txt}, 1:{strat.rr:g}). Venter på MT5...")
        except Skip as e:
            sig.exec_status = "SKIPPED"
            text = f"⏭ {tag(strat, acc)} INGEN TRADE #{sig.id} ({sig.signal})\nGrunn: {e}"
        sig.exec_message = text[:500]
        sig.exec_at = datetime.now(timezone.utc)
        s.commit()
        log.info("Ordre #%s: %s %s", sig_id, sig.exec_status, text.replace("\n", " | "))
        return sig.exec_status, text
