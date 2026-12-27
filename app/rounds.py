"""Runder fra WZ_DCA (krypto, konto 4): flere ordre med felles stopp, vist som ÉN handel.

EA-en sender hele tilstanden til runden hver gang noe endrer seg (/mt5/round), og prøver igjen til den
får svar. Én runde = én rad i signals. I Telegram blir det to meldinger per runde: én når den åpner
(oppdateres stille ved flere ordre og trailing) og én med resultatet.
"""
from datetime import datetime, timedelta, timezone

from app import ea_bridge, guards, registry, telegram_bot
from app.db import SessionLocal
from app.models import Signal
from app.registry import Account

FIELDS = ("n", "max", "lot", "avg", "stop", "stop_usd", "trail", "base", "target", "equity")


def is_round(sig: Signal) -> bool:
    return (sig.raw or {}).get("kind") == "round"


def _num(sig: Signal, key: str) -> float | None:
    return ea_bridge._f((sig.raw or {}).get(key))


def _side(sig: Signal) -> str:
    return "🟢 LONG" if sig.signal == "BUY" else "🔴 SHORT"


def _money(v: float) -> str:
    return telegram_bot._money(v, True) + " $"


def _open_lines(sig: Signal) -> list[str]:
    n, mx = _num(sig, "n") or 1, _num(sig, "max") or 1
    lines = [f"📦 {n:.0f} av {max(n, mx):.0f} ordre · {sig.exec_lot or 0:g} lot",
             f"📍 Snitt: {telegram_bot._fmt_price(sig.exec_price)}"]
    usd = _num(sig, "stop_usd")
    at = f" ({_money(usd)})" if usd is not None else ""
    icon = "📈 Trailing" if (sig.raw or {}).get("trail") == "1" else "🛑 Stopp"
    lines.append(f"{icon}: {telegram_bot._fmt_price(sig.cur_sl)}{at}")
    if sig.exec_risk and n < mx:
        lines.append(f"⚠️ Verst hvis alle ordrene fylles: {_money(-sig.exec_risk)}")
    return lines


def open_text(strat, acc: Account, sig: Signal) -> str:
    return "\n".join([ea_bridge.trade_head(strat, acc), "",
                      f"{_side(sig)} {ea_bridge._e(sig.mt5_symbol)} · <b>RUNDE ÅPEN #{sig.id}</b>", ""] + _open_lines(sig))


def _done_text(strat, acc: Account, sig: Signal) -> str:
    """Åpningsmeldingen etter at runden er lukket."""
    res = _money(sig.close_profit) if sig.close_profit is not None else "ukjent resultat"
    return "\n".join([ea_bridge.trade_head(strat, acc), "",
                      f"{_side(sig)} {ea_bridge._e(sig.mt5_symbol)} · runde #{sig.id} lukket: <b>{res}</b>"])


WHY = {"SL": "Stoppen ble tatt", "tSL": "Trailing", "MC": "Lukket manuelt", "EA": "Lukket av EA-en",
       "SO": "Stop out (margin)", "?": "Ikke meldt av EA-en"}


def close_text(strat, acc: Account, sig: Signal) -> str:
    p = sig.close_profit
    icon = "💰" if (p or 0) > 0 else "❌" if (p or 0) < 0 else "➖"
    n = _num(sig, "n") or 1
    lines = [ea_bridge.trade_head(strat, acc), "",
             f"{icon} <b>RUNDE LUKKET #{sig.id}</b> · {_side(sig)}", ""]
    est = " (beregnet fra balansen)" if (sig.raw or {}).get("estimated") else ""
    lines.append(f"Resultat: <b>{_money(p)}</b>{est}" if p is not None
                 else "Resultat: <b>ukjent</b> (sjekk MT5-historikken)")
    lines.append(f"{n:.0f} ordre · {sig.exec_lot or 0:g} lot · {telegram_bot._fmt_price(sig.exec_price)} → "
                 f"{telegram_bot._fmt_price(sig.close_price)}")
    lines.append(f"Grunn: {WHY.get(ea_bridge.outcome(sig.close_reason, p), 'Lukket')}")
    if sig.exec_at and sig.closed_at:
        mins = (guards.aware(sig.closed_at) - guards.aware(sig.exec_at)).total_seconds() / 60
        lines.append(f"Varighet: {mins:.0f} min" if mins < 120 else f"Varighet: {mins / 60:.1f} t")
    base, target, eq = _num(sig, "base"), _num(sig, "target"), _num(sig, "equity")
    if base and target and eq:
        lines += ["", f"🎯 Mot målet: <b>{(eq / base - 1) * 100:+.1f} %</b> av {target:g} %"]
    return "\n".join(lines)


def status_lines(strat) -> list[str]:
    """Åpne runder i /status."""
    with SessionLocal() as s:
        rows = [r for r in s.query(Signal).filter(Signal.strategy_id == strat.id, Signal.exec_status == "FILLED",
                                                  Signal.closed_at.is_(None)).order_by(Signal.id).all() if is_round(r)]
        s.expunge_all()
    out: list[str] = []
    for r in rows:
        out += ["", f"   {_side(r)} runde #{r.id}"] + [f"   {x}" for x in _open_lines(r)] + [""]
    return out


async def _show(acc: Account, sig_id: int, new: bool) -> None:
    """Send åpningsmeldingen, eller oppdater den stille. Teksten lages fra databasen når den sendes."""
    chat = telegram_bot.owner_chat_id()
    if not (telegram_bot.enabled() and chat):
        return
    for attempt in range(2):
        with SessionLocal() as s:
            sig = s.get(Signal, sig_id)
            strat = registry.get().strategy(sig.strategy_id)
            text = (_done_text if sig.closed_at else open_text)(strat, acc, sig)
            msg_id, old = sig.telegram_message_id, sig.exec_message
        if msg_id:
            if text == old:
                return
            res = await telegram_bot.call("editMessageText", chat_id=chat, message_id=msg_id, text=text,
                                          parse_mode="HTML")
        elif new and attempt == 0 and not sig.closed_at and telegram_bot.wants("handel"):
            res = await telegram_bot.call("sendMessage", chat_id=chat, text=text, parse_mode="HTML")
        else:
            return
        if not (isinstance(res, dict) and res.get("ok")):
            return
        with SessionLocal() as s:
            row = s.get(Signal, sig_id)
            row.exec_message = text[:512]
            if not msg_id:
                row.telegram_message_id = res["result"]["message_id"]
            s.commit()
        if msg_id:
            return
        # Runden kan ha endret seg mens meldingen ble sendt: sjekk én gang til


async def _closed(acc: Account, sig_id: int, f: dict) -> None:
    await ea_bridge.record_close(acc, None, f.get("exit", ""), f.get("profit", ""), f.get("reason", ""), f["id"])
    await _show(acc, sig_id, False)


def record(acc: Account, strategy: str, rid: str, f: dict) -> tuple | None:
    """Lagre tilstanden til runden. Returnerer jobben som skal kjøres i bakgrunnen (Telegram)."""
    strat = ea_bridge._strat_for(acc, strategy)
    if not strat or not rid:
        return None
    num = ea_bridge._f
    now = datetime.now(timezone.utc)
    closed = f.get("state") == "closed"
    with SessionLocal() as s:
        sig = (s.query(Signal).filter(Signal.account_id == acc.id, Signal.exec_order_id == rid)
               .order_by(Signal.id.desc()).first())
        new = sig is None
        if new:
            symbol = f.get("symbol", "")
            start = now - timedelta(seconds=max(0.0, num(f.get("age")) or 0))
            sig = Signal(instrument=registry.canonical_symbol(symbol), indicator=strat.name, signal=f.get("side", "").upper(),
                         price=num(f.get("avg")), source_ip="mt5-ea", status="APPROVED", decided_at=now, raw={},
                         exec_status="FILLED", exec_order_id=rid, exec_at=start, strategy_id=strat.id,
                         account_id=acc.id, event="entry", mt5_symbol=symbol, magic=strat.magic,
                         login=ea_bridge._login_now(acc))
            s.add(sig)
            # En eldre runde i samme retning kan ikke være åpen lenger: lukkingen ble aldri meldt
            for old in s.query(Signal).filter(Signal.strategy_id == strat.id, Signal.account_id == acc.id,
                                              Signal.signal == sig.signal, Signal.exec_status == "FILLED",
                                              Signal.closed_at.is_(None), Signal.exec_order_id != rid).all():
                if is_round(old) and not closed:
                    old.closed_at, old.close_reason = now, "UKJENT"
        elif sig.closed_at and not closed:
            return None  # gammel melding
        sig.raw = dict(sig.raw or {}, kind="round", source="ea", **{k: f[k] for k in FIELDS if f.get(k)})
        sig.exec_lot, sig.exec_price = num(f.get("lot")), num(f.get("avg"))
        sig.exec_risk = num(f.get("risk")) or sig.exec_risk
        if not closed:
            sig.cur_sl = num(f.get("stop"))
            sig.exec_sl = sig.exec_sl or sig.cur_sl
        s.commit()
        sig_id = sig.id
    if closed:
        return _closed, acc, sig_id, dict(f, id=rid)
    return _show, acc, sig_id, new
