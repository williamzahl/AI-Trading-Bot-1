"""Konto-livssyklus: hvilken type konto (FTMO-fase / Pepperstone), status, mål og historikk.

Hver konto i strategies.yaml har en «periode» (AccountRun) om gangen. En ny periode starter
når MT5-login-en for kontoen endres (ny FTMO-konto), eller med /fase i Telegram.

Status:
  active  – handler
  passed  – alle mål nådd (bestått), ingen nye handler på FTMO-fasen
  failed  – brøt maks dagstap eller maks tap
  ended   – avsluttet uten at målene var nådd (f.eks. FTMO stengte kontoen)

MT5 svarer «retcode 10017 trade disabled» når FTMO har stengt kontoen (bestått eller strøket).
Da avsluttes perioden med én melding, i stedet for en feilmelding per signal.
"""
from __future__ import annotations

import html
import re
from datetime import datetime

from app import guards, registry
from app.db import SessionLocal, get_setting, set_setting
from app.models import AccountRun, AccountState, Signal
from app.registry import Account

# type -> (navn, ikon, profit target %, min handelsdager)
KINDS = {
    "ftmo_trial": ("FTMO Free Trial", "🧪", 5.0, 2),
    "ftmo_p1": ("FTMO Challenge · fase 1", "🏁", 10.0, 4),
    "ftmo_p2": ("FTMO Verification · fase 2", "🥈", 5.0, 4),
    "ftmo_funded": ("FTMO Funded", "🏆", None, None),
    "pepperstone": ("Pepperstone", "🏦", None, None),
    "demo": ("Demo", "🏦", None, None),
}
ALIASES = {"trial": "ftmo_trial", "free": "ftmo_trial", "prøve": "ftmo_trial", "p1": "ftmo_p1", "fase1": "ftmo_p1",
           "1": "ftmo_p1", "challenge": "ftmo_p1", "p2": "ftmo_p2", "fase2": "ftmo_p2", "2": "ftmo_p2",
           "verification": "ftmo_p2", "funded": "ftmo_funded", "finansiert": "ftmo_funded",
           "pepperstone": "pepperstone", "pepper": "pepperstone", "demo": "demo"}
STATUS = {"active": "🟢 Aktiv", "passed": "✅ Bestått", "failed": "❌ Strøket", "ended": "⏹ Avsluttet"}
DISABLED = re.compile(r"10017|trade disabled|trading disabled|handel er deaktivert", re.I)


def is_ftmo(kind: str | None) -> bool:
    return (kind or "").startswith("ftmo")


def kind_name(kind: str | None) -> str:
    return KINDS.get(kind or "", (kind or "?",))[0]


def default_kind(acc: Account) -> str:
    t = (acc.program or {}).get("type")
    if t:
        return t
    name = (acc.name or "").lower()
    return "pepperstone" if "pepper" in name else "ftmo_p1" if "ftmo" in name else "demo"


def targets(acc: Account, run: AccountRun) -> tuple[float | None, float | None]:
    """(profit target %, min handelsdager) for perioden. strategies.yaml vinner når typen er den samme."""
    _, _, tgt, days = KINDS.get(run.kind, ("", "", None, None))
    prog = acc.program or {}
    if prog.get("type") == run.kind:
        tgt = prog.get("profit_target_pct", tgt)
        days = prog.get("min_trading_days", days)
    return tgt, days


def _start_of(acc: Account) -> datetime | None:
    s = (acc.program or {}).get("start")
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d.replace(tzinfo=acc.tz) if d.tzinfo is None else d


SIZES = (10_000, 25_000, 50_000, 100_000, 200_000)   # FTMO sine kontostørrelser


def size_of(run: AccountRun) -> int:
    """Kontostørrelsen perioden hører til. Startbalansen kan avvike litt (/nystart, /innskudd), så nærmeste
    størrelse brukes. Perioder uten startbalanse er fra da alle kontoene var 50k."""
    bal = run.initial_balance or 50_000
    return min(SIZES, key=lambda x: abs(x - bal))


def ordinals_of(runs) -> dict[int, int]:
    """{periode-id: forsøk nr.}. Telles for seg per type OG størrelse: første 10k er 1 selv om det har vært 50k før."""
    seen: dict[tuple[str, int], int] = {}
    out: dict[int, int] = {}
    for r in sorted(runs, key=lambda r: r.id):
        key = (r.kind, size_of(r))
        out[r.id] = seen[key] = seen.get(key, 0) + 1
    return out


def ordinal(run: AccountRun) -> int:
    """Nr. på perioden blant alle av samme type og størrelse (FTMO Free Trial 1, 2 ...)."""
    with SessionLocal() as s:
        runs = s.query(AccountRun).filter(AccountRun.kind == run.kind, AccountRun.id <= run.id).all()
        return ordinals_of(runs).get(run.id, 1)


def run_name(run: AccountRun) -> str:
    """«FTMO Free Trial 1» / «FTMO Challenge · fase 1 2»; Pepperstone/demo uten nummer."""
    name = kind_name(run.kind)
    return f"{name} {ordinal(run)}" if is_ftmo(run.kind) else name


SHORT = {"ftmo_trial": "Free Trial", "ftmo_p1": "Challenge", "ftmo_p2": "Verification", "ftmo_funded": "Funded"}


def short_name(acc: Account) -> str:
    """« Free Trial 1» / « Challenge 2» bak kontonavnet i /status (tomt for Pepperstone)."""
    run = current(acc.id)
    return f" {SHORT[run.kind]} · {ordinal(run)}" if run and run.kind in SHORT else ""


LONG = {"ftmo_trial": "Free Trial", "ftmo_p1": "Challenge, Phase 1", "ftmo_p2": "Verification, Phase 2",
        "ftmo_funded": "Funded"}


def head_lines(acc: Account) -> tuple[str, str]:
    """(navn, type-linje) til /status: «FTMO 50k Swing Account» + «Challenge, Phase 1 · x1»."""
    run = current(acc.id)
    if run and run.kind in LONG:
        swing = (acc.program or {}).get("swing", True)  # program.swing: false i fila = vanlig (Standard) konto
        return f"{acc.name} Swing Account" if swing else acc.name, f"{LONG[run.kind]} · x{ordinal(run)}"
    return acc.name, ""


TAG = {"ftmo_trial": "Free Trial", "ftmo_p1": "Phase 1", "ftmo_p2": "Phase 2", "ftmo_funded": "Funded",
       "pepperstone": "[Demo]", "demo": "[Demo]"}


def tag(acc: Account) -> str:
    """Kort type bak kontonavnet i kontoblokken: «Phase 1», «[Demo]»."""
    run = current(acc.id)
    return TAG.get(run.kind if run else default_kind(acc), "")


def ea_live(acc: Account, seconds: int = 300) -> bool:
    """Har kontoen en EA som har meldt seg nylig (balansen er fersk)?"""
    from app.models import EAState
    with SessionLocal() as s:
        rows = s.query(EAState.last_seen).filter(EAState.account_id == acc.id).all()
    now = guards.now_utc()
    return any(r[0] and (now - guards.aware(r[0])).total_seconds() <= seconds for r in rows)


def _shift_balance(s, acc: Account, run: AccountRun | None, amount: float) -> None:
    """Uten EA er balansen gammel: legg innskuddet til den også, så det ikke ser ut som tap."""
    row = s.get(AccountState, acc.id)
    if row:
        for f in ("balance", "equity"):
            if getattr(row, f) is not None:
                setattr(row, f, getattr(row, f) + amount)
    if run and run.last_balance is not None:
        s.get(AccountRun, run.id).last_balance = run.last_balance + amount


def repair_deposits() -> None:
    """Engangs (07.12.2026): /innskudd på konto uten EA ble vist som tap.
    Uten EA og uten handler i perioden kan balansen bare ha endret seg med innskudd:
    sett balansen lik periodens startbalanse (P/L 0) og dagsstarten likt."""
    if get_setting("dep_fix_0712b") == "1":
        return
    reg = registry.get()
    for aid, acc in reg.accounts.items():
        if reg.strategies_for(aid) or ea_live(acc) or not get_setting(f"initial_override:{aid}"):
            continue
        run = current(aid)
        if not run or not run.initial_balance or run.status != "active":
            continue
        if any(r.closed_at and r.close_profit for r in _trades(acc, run)):
            continue
        with SessionLocal() as s:
            row = s.get(AccountState, aid)
            if row:
                row.balance = row.equity = row.day_start_balance = run.initial_balance
            s.get(AccountRun, run.id).last_balance = run.initial_balance
            s.commit()
    set_setting("dep_fix_0712b", "1")


def current(acc_id: str) -> AccountRun | None:
    with SessionLocal() as s:
        return s.query(AccountRun).filter(AccountRun.account_id == acc_id).order_by(AccountRun.id.desc()).first()


def _first_start(s, acc: Account) -> datetime:
    """Start for kontoens første periode: tidligste av start i fila, da login sist ble byttet, og første handel.
    (En handel åpnet kvelden før «start»-datoen hører også til kontoen.)"""
    cands = [d for d in (_start_of(acc), guards.count_from(acc)) if d]
    first = s.query(Signal.exec_at).filter(Signal.account_id == acc.id, Signal.exec_status == "FILLED",
                                           Signal.exec_at.isnot(None)).order_by(Signal.exec_at.asc()).first()
    if not cands and first:
        cands.append(guards.aware(first[0]))
    return min(guards.aware(c) for c in cands) if cands else guards.now_utc()


def repair_runs() -> None:
    """Ved oppstart: rett første periode per konto (start og startbalanse fra fila)."""
    reg = registry.get()
    with SessionLocal() as s:
        for acc in reg.accounts.values():
            run = s.query(AccountRun).filter(AccountRun.account_id == acc.id).order_by(AccountRun.id.asc()).first()
            if not run:
                continue
            start = _first_start(s, acc)
            if start < guards.aware(run.started_at):
                run.started_at = start
            if acc.initial_balance and s.query(AccountRun).filter(AccountRun.account_id == acc.id).count() == 1:
                run.initial_balance = acc.initial_balance
        s.commit()


def _new_run(s, acc: Account, login: str | None, kind: str | None = None, balance: float | None = None) -> AccountRun:
    first = s.query(AccountRun).filter(AccountRun.account_id == acc.id).count() == 0
    start = _first_start(s, acc) if first else guards.now_utc()
    run = AccountRun(account_id=acc.id, login=login, kind=kind or default_kind(acc), status="active",
                     started_at=start, initial_balance=acc.initial_balance or balance, last_balance=balance)
    s.add(run)
    s.flush()
    return run


def ensure(acc: Account) -> AccountRun | None:
    """Sørg for at kontoen har en periode for gjeldende MT5-login."""
    acc = registry.get().account(acc.id) or acc  # /new kan ha byttet login/type siden kallet startet
    st = guards.get_state(acc.id)
    login = (st.login if st else None) or acc.login
    with SessionLocal() as s:
        run = s.query(AccountRun).filter(AccountRun.account_id == acc.id).order_by(AccountRun.id.desc()).first()
        if run is None or (login and run.login and run.login != login):
            run = _new_run(s, acc, login, balance=st.balance if st else None)
        elif login and not run.login:
            run.login = login
        s.commit()
        return run


# ---------------- tall for perioden ----------------

def _trades(acc: Account, run: AccountRun) -> list[Signal]:
    """Handlene i perioden: merket med periodens MT5-login, ellers (eldre handler uten login) etter tid."""
    from sqlalchemy import and_, or_
    with SessionLocal() as s:
        # Eldre handler uten login: med hvis åpnet ELLER lukket i perioden (FTMO teller på lukkedato,
        # og en handel åpnet kvelden før startdatoen hører til kontoen)
        window = and_(Signal.login.is_(None),
                      or_(Signal.exec_at >= run.started_at, Signal.closed_at >= run.started_at),
                      *([Signal.exec_at <= run.ended_at] if run.ended_at else []))
        if run.login:
            same = Signal.login == run.login
            # Samme MT5-login i flere perioder (/nystart): bare handler i denne periodens tidsrom
            if s.query(AccountRun.id).filter(AccountRun.account_id == acc.id, AccountRun.id != run.id,
                                             AccountRun.login == run.login).first():
                same = and_(Signal.login == run.login,
                            or_(Signal.exec_at >= run.started_at, Signal.closed_at >= run.started_at),
                            *([Signal.exec_at <= run.ended_at] if run.ended_at else []))
            mine = or_(same, window)
        else:
            mine = window
        q = s.query(Signal).filter(Signal.account_id == acc.id, Signal.exec_status == "FILLED", mine)
        rows = q.order_by(Signal.exec_at.asc()).all()
        s.expunge_all()
    return rows


def _day(dt: datetime, acc: Account) -> str:
    return guards.aware(dt).astimezone(acc.tz).strftime("%Y-%m-%d")


def _peak(profits) -> float:
    """Høyeste gevinst underveis (sum av lukkede handler), minst 0."""
    t = best = 0.0
    for x in profits:
        t += x
        best = max(best, t)
    return best


def numbers(acc: Account, run: AccountRun) -> dict:
    """Alt /stats og målene trenger, regnet fra handlene i perioden og siste tall fra EA-en."""
    rows = _trades(acc, run)
    st = guards.get_state(acc.id)
    live = run.status == "active" and st is not None and (not run.login or st.login in (None, run.login))
    init = run.initial_balance or acc.initial_balance or (st.initial_balance if st else None)
    bal = (st.balance if live and st.balance is not None else None) or run.last_balance
    closed = [r for r in rows if r.closed_at and r.close_profit is not None]
    if bal is None and init is not None:
        bal = init + sum(r.close_profit for r in closed)
    days_traded = sorted({_day(r.exec_at, acc) for r in rows if r.exec_at})
    per_day: dict[str, float] = {}
    for r in closed:
        k = _day(r.closed_at, acc)
        per_day[k] = per_day.get(k, 0.0) + r.close_profit
    mains = [r for r in closed if (r.raw or {}).get("kind") != "add"]
    wins = [r.close_profit for r in closed if r.close_profit > 0]
    losses = [r.close_profit for r in closed if r.close_profit < 0]
    worst_day = max([run.worst_day_loss or 0.0] + [-v for v in per_day.values()])
    min_eq = run.min_equity
    max_loss = max(0.0, init - min_eq) if init and min_eq is not None else 0.0
    if init and bal is not None:
        max_loss = max(max_loss, init - bal)
    return {
        "initial": init, "balance": bal, "profit": (bal - init) if init and bal is not None else None,
        "days": len(days_traded), "per_day": per_day, "trades": len(mains), "all_closed": len(closed),
        "win_rate": (sum(1 for r in mains if r.close_profit > 0) / len(mains) * 100) if mains else None,
        "pf": (sum(wins) / -sum(losses)) if losses else None, "avg_win": sum(wins) / len(wins) if wins else None,
        "avg_loss": sum(losses) / len(losses) if losses else None, "worst_day": worst_day, "max_loss": max_loss,
        "best_day": max(per_day.values()) if per_day else None,
        "peak_profit": _peak(r.close_profit for r in sorted(closed, key=lambda x: guards.aware(x.closed_at))),
        "wins": sum(1 for r in mains if r.close_profit > 0),
        "unknown": sum(1 for r in rows if (r.close_reason or "").upper() == "UKJENT" and r.close_profit is None),
        "lots": sum((r.exec_lot or 0) for r in rows),
    }


def objectives(acc: Account, run: AccountRun, n: dict | None = None) -> list[tuple[str, str, bool | None]]:
    """[(mål, resultat, ok)] slik FTMO viser dem. ok=None: ikke avgjort ennå."""
    n = n or numbers(acc, run)
    init = n["initial"]
    if not init:
        return []
    tgt, min_days = targets(acc, run)
    g = acc.guards
    out = []
    if min_days:
        out.append((f"Min. {min_days:g} handelsdager", f"{n['days']}", n["days"] >= min_days or None))
    if g.daily_loss_pct is not None:
        lim = init * g.daily_loss_pct / 100
        out.append(("Dagstap", f"{_neg(n['worst_day'])} $ (−{_usd(lim)} $ max)", n["worst_day"] < lim))
    if g.max_loss_pct is not None:
        lim = init * g.max_loss_pct / 100
        out.append(("Totalt tap", f"{_neg(n['max_loss'])} $ (−{_usd(lim)} $ max)", n["max_loss"] < lim))
    if tgt:
        goal = init * tgt / 100
        p = n["profit"] or 0.0
        out.append((f"Profit target {_usd(goal)} $", f"\n     {_usd(p, True)} $ ({p / init * 100:+.1f} %)", p >= goal or None))
    return out


def _usd(v: float | None, sign: bool = False) -> str:
    if v is None:
        return "-"
    return (f"{v:+,.0f}" if sign else f"{v:,.0f}").replace(",", " ")


def _neg(v: float) -> str:
    """Tap som negativt tall, «0» uten minus."""
    return f"−{_usd(v)}" if v >= 0.5 else "0"


def _passed(objs: list) -> bool:
    return bool(objs) and all(ok is True for _, _, ok in objs)


def _breached(objs: list) -> bool:
    return any(ok is False for _, _, ok in objs)


# ---------------- prop firm-mål: +5 % og +10 % ----------------

# Profittmålene i en FTMO 2-step (av startbalansen): 5 % (Free Trial / Verification) og 10 % (Challenge).
# Vises for ALLE kontoer, også Pepperstone: «ville denne perioden bestått?»
PROP_TARGETS = ((5.0, "Free Trial / Verification (fase 2)"), (10.0, "Challenge (fase 1)"))


def _profit(acc: Account, run: AccountRun) -> tuple[float | None, float | None]:
    """(startbalanse, realisert resultat i perioden). Regnet fra lukkede handler, så det er riktig
    i lukkemeldingen selv om balansen fra EA-en ikke er oppdatert ennå."""
    st = guards.get_state(acc.id)
    init = run.initial_balance or acc.initial_balance or (st.initial_balance if st else None)
    if not init:
        return None, None
    closed = [r.close_profit for r in _trades(acc, run) if r.closed_at and r.close_profit is not None]
    return init, sum(closed)


def period_pnl(acc: Account) -> tuple[float, str] | None:
    """(P/L, startdato) for kontoens aktive periode. MT5-balansen er fasit: balanse − startbalanse."""
    run = current(acc.id)
    if not run:
        return None
    st = guards.get_state(acc.id)
    init, p = _profit(acc, run)
    if init and st and st.balance is not None and (not run.login or st.login == run.login):
        p = st.balance - init          # samme MT5-konto (aktiv eller bestått): balansen er fasit
    elif init and run.last_balance is not None:
        p = run.last_balance - init    # kontoen er byttet: siste balanse vi så
    return (p, _date(run.started_at, acc)) if p is not None else None


def gap(acc: Account, run: AccountRun) -> float | None:
    """MT5-resultat minus summen av registrerte handler (når kontoen er flat). ≠ 0: en handel mangler."""
    st = guards.get_state(acc.id)
    init, p = _profit(acc, run)
    if not init or p is None or not st or st.balance is None or (st.open_positions or 0) or \
            (run.login and st.login != run.login):
        return None
    d = (st.balance - init) - p
    return d if abs(d) >= 1 else None


def progress_line(acc: Account) -> str:
    """Til lukkemeldingen: «🏁 Siden start: −278 $» og «   (−0.54 %) · Mål: 10 %» (mål bare for FTMO-faser)."""
    run = current(acc.id)
    if not run:
        return ""
    init, p = _profit(acc, run)
    if p is None or not init:
        return ""
    target = KINDS.get(run.kind, (None, None, None))[2] if is_ftmo(run.kind) else None
    goal = f" · Mål: {target:g} %" if target else ""
    return f"🏁 Siden start: <b>{_usd(p, True)} $</b>\n   ({p / init * 100:+.2f} %){goal}"


def _target_alerts(acc: Account, run: AccountRun) -> list[str]:
    """Egen melding første gang perioden passerer +5 % og +10 % (ny periode = nye meldinger)."""
    init, p = _profit(acc, run)
    if p is None or not init:
        return []
    out = []
    for pct, label in PROP_TARGETS:
        goal = init * pct / 100
        key = f"target_told:{run.id}:{pct:g}"
        if p < goal or get_setting(key) == "1":
            continue
        set_setting(key, "1")
        name, icon, own, _ = KINDS.get(run.kind, (run.kind, "🏦", None, None))
        tgt, _days = targets(acc, run)
        own_line = ("✅ Dette er målet for denne kontoen" if tgt and abs(tgt - pct) < 1e-9
                    else "ℹ️ Ville holdt til FTMO-målet") if is_ftmo(run.kind) else "ℹ️ Ville holdt til FTMO-målet"
        out.append("\n".join([
            f"🎯 <b>+{pct:g} % NÅDD</b> · {_usd(goal)} $", f"🏦 {html.escape(acc.name)}"
            + (f" · {html.escape(run.login)}" if run.login else "") + f" · {html.escape(name)}", "",
            f"💰 Siden start: <b>{_usd(p, True)} $</b> ({p / init * 100:+.2f} %)",
            f"{own_line}: FTMO {label}",
            f"📅 Startet {_date(run.started_at, acc)}"]))
    return out


# ---------------- oppdatering fra EA-en ----------------

def update(acc: Account) -> list[str]:
    """Kalles ved hver kontakt fra EA-en. Oppdaterer tallene og returnerer nye varsler (HTML)."""
    run = ensure(acc)
    st = guards.get_state(acc.id)
    if run is None or st is None:
        return []
    lv = guards.levels(acc, st)
    alerts: list[str] = []
    with SessionLocal() as s:
        r = s.get(AccountRun, run.id)
        if r.status != "active":
            return []
        if st.balance is not None:
            r.last_balance = st.balance
        if lv.equity is not None:
            r.min_equity = lv.equity if r.min_equity is None else min(r.min_equity, lv.equity)
        if lv.day_pnl is not None and lv.day_pnl < 0:
            r.worst_day_loss = max(r.worst_day_loss or 0.0, -lv.day_pnl)
        s.commit()
        run = r
    alerts += _target_alerts(acc, run)
    if not is_ftmo(run.kind):
        return alerts
    objs = objectives(acc, run)
    if _breached(objs):
        alerts.append(_end(acc, run, "failed", "brøt en FTMO-grense"))
    elif _passed(objs) and (st.open_positions or 0) == 0:
        alerts.append(_end(acc, run, "passed", "alle mål nådd", ended=False))
    return [a for a in alerts if a]


def _end(acc: Account, run: AccountRun, status: str, reason: str, ended: bool = True) -> str:
    now = guards.now_utc()
    with SessionLocal() as s:
        r = s.get(AccountRun, run.id)
        if r.status == status and (r.ended_at or not ended):
            return ""
        r.status = status
        r.end_reason = reason[:256]
        if status == "passed" and not r.target_hit_at:
            r.target_hit_at = now
        if ended or status != "passed":
            r.ended_at = now
        s.commit()
        run = r
    return summary_text(acc, run, headline=True)


def trade_disabled(acc: Account) -> str | None:
    """MT5 svarte «trade disabled» (10017): kontoen er stengt av megleren/FTMO.

    Avslutter perioden (bestått hvis målene er nådd) og gir én melding første gang, ellers None.
    """
    run = ensure(acc)
    if run is None:
        return None
    key = f"disabled_told:{run.id}"
    if get_setting(key) == "1":
        return None
    set_setting(key, "1")
    if run.status != "active":
        # Bestått/strøket er alt meldt med eget kort: bare avslutt perioden stille, ingen nytt kort
        with SessionLocal() as s:
            r = s.get(AccountRun, run.id)
            if not r.ended_at:
                r.ended_at = guards.now_utc()
                r.end_reason = "MT5: trade disabled (10017), kontoen er stengt"
                s.commit()
        return None
    objs = objectives(acc, run)
    status = "passed" if _passed(objs) or run.status == "passed" else "failed" if _breached(objs) else "ended"
    with SessionLocal() as s:
        r = s.get(AccountRun, run.id)
        r.status, r.ended_at = status, r.ended_at or guards.now_utc()
        r.end_reason = "MT5: trade disabled (10017), kontoen er stengt"
        s.commit()
        run = r
    return summary_text(acc, run, headline=True, disabled=True)


def block_reason(acc: Account) -> str | None:
    """Ingen nye handler når en FTMO-fase er bestått, strøket eller avsluttet."""
    run = current(acc.id)
    if not run or not is_ftmo(run.kind) or run.status == "active":
        return None
    st = guards.get_state(acc.id)
    if st and st.login and run.login and st.login != run.login:
        return None  # ny konto: ny periode starter ved neste kontakt
    word = {"passed": "bestått", "failed": "strøket", "ended": "avsluttet"}[run.status]
    return f"{run_name(run)} er {word} (ny konto: /new ftmoFT, ftmoCP1 eller ftmoCP2)"


# ---------------- Telegram-tekst ----------------

def _date(dt: datetime | None, acc: Account) -> str:
    return guards.aware(dt).astimezone(acc.tz).strftime("%d.%m.%Y") if dt else "-"


def summary_text(acc: Account, run: AccountRun, headline: bool = False, disabled: bool = False) -> str:
    """Kontoblokk: status og navn med nr., konto, periode, balanse, mål og handler (HTML)."""
    n = numbers(acc, run)
    login = f" · {html.escape(run.login)}" if run.login else ""
    big = {"passed": "🎉 BESTÅTT", "failed": "❌ STRØKET", "ended": "⏹ AVSLUTTET"}.get(run.status, "🟢 AKTIV")
    lines = [f"<b>{big} · {html.escape(run_name(run))}</b>", f"🏦 {html.escape(acc.name)}{login}", ""]
    if disabled:
        lines += ["🔒 MT5 sier «trade disabled» (10017)", "Kontoen er stengt, ingen nye handler her", ""]
    end = _date(run.ended_at, acc) if run.ended_at else "nå"
    days = (guards.aware(run.ended_at or guards.now_utc()) - guards.aware(run.started_at)).days + 1
    lines.append(f"📅 {_date(run.started_at, acc)} – {end} ({days} dag{'er' if days != 1 else ''})")
    pp = period_pnl(acc) if run.status == "active" or run.id == getattr(current(acc.id), "id", None) else None
    if pp:
        lines.append(f"💵 P/L denne kontoen: <b>{_usd(pp[0], True)} $</b>")
    if n["balance"] is not None:
        lines.append(f"💰 Balanse {_usd(n['balance'])} $")
        p = n["profit"]
        if p is not None and n["initial"]:
            lines.append(f"     ({_usd(p, True)} $, {p / n['initial'] * 100:+.2f} %)")
    objs = objectives(acc, run, n)
    if objs and is_ftmo(run.kind):
        lines += ["", "🎯 <b>Mål</b>"]
        for label, val, ok in objs:
            mark = "✅" if ok else "❌" if ok is False else "⏳"
            lines.append(f"{mark} {label}: {val}")
    if n["trades"]:
        lines += ["", "📈 <b>Handler</b>", f"{n['trades']} trade{'s' if n['trades'] != 1 else ''} · "
                  f"{n['days']} handelsdag{'er' if n['days'] != 1 else ''}"]
        if n["win_rate"] is not None:
            lines.append(f"WR: {n['win_rate']:.0f} % ({n['wins']} av {n['trades']} vunnet)")
        lines.append(f"PF: {n['pf']:.2f}" if n["pf"] is not None else "PF: – (ingen tap)")
        if n["avg_win"] is not None:
            lines.append(f"Snitt vinn: {_usd(n['avg_win'], True)} $")
        if n["avg_loss"] is not None:
            lines.append(f"Snitt tap: {_usd(n['avg_loss'], True)} $")
        if n["per_day"]:
            lines.append(f"Beste dag: {_usd(n['best_day'], True)} $ · verste: {_usd(min(n['per_day'].values()), True)} $")
        g = gap(acc, run)
        if g:
            lines.append(f"⚠️ {_usd(g, True)} $ i MT5 er ikke registrert som handel (swap/gebyr eller manglende handel)")
        if n["unknown"]:
            lines.append(f"❔ {n['unknown']} handel{'er' if n['unknown'] != 1 else ''} uten meldt resultat (/rett)")
    if run.status != "active" and is_ftmo(run.kind):
        lines += ["", "👉 Ny konto: /new ftmoFT, /new ftmoCP1 eller /new ftmoCP2, og logg MT5 inn på den"]
    return "\n".join(lines)


def history_text() -> str:
    """Hvor mange FTMO trials / challenges / kontoer som er kjørt, og hvordan det gikk."""
    reg = registry.get()
    with SessionLocal() as s:
        runs = s.query(AccountRun).order_by(AccountRun.started_at.asc()).all()
        s.expunge_all()
    if not runs:
        return ""
    ftmo = [r for r in runs if is_ftmo(r.kind)]
    lines = ["📚 <b>HISTORIKK</b>", "", f"FTMO-kontoer totalt: <b>{len(ftmo)}</b> "
             f"({sum(1 for r in ftmo if r.status == 'passed')} bestått)", ""]
    for kind, (name, icon, _, _) in KINDS.items():
        mine = [r for r in runs if r.kind == kind]
        if not mine:
            continue
        cnt = {k: sum(1 for r in mine if r.status == k) for k in STATUS}
        parts = [f"{cnt[k]} {w}" for k, w in (("passed", "bestått"), ("failed", "strøket"),
                                               ("ended", "avsluttet"), ("active", "aktiv")) if cnt[k]]
        lines.append(f"{icon} {html.escape(name)}: <b>{len(mine)}</b> ({', '.join(parts)})")
    done = [r for r in runs if r.status != "active"]
    if done:
        lines += ["", "<i>Ferdige perioder</i>"]
        for r in done[-8:]:
            acc = reg.account(r.account_id)
            if not acc:
                continue
            n = numbers(acc, r)
            lines.append(f"{STATUS[r.status].split()[0]} {_date(r.started_at, acc)[:5]}–{_date(r.ended_at, acc)} "
                         f"{html.escape(run_name(r))} · {html.escape(r.login or '')}: "
                         f"{_usd(n['profit'], True)} $")
    return "\n".join(lines)


def accounts_text() -> str:
    """Toppen av /stats: hver konto med type, status, mål og historikk."""
    reg = registry.get()
    parts = ["🏦 <b>KONTOER</b> · type, status og mål"]
    for i, acc in enumerate(reg.accounts.values(), 1):
        run = ensure(acc)
        num = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣"][i - 1] if i < 10 else f"{i}."
        parts.append(num + "\n" + summary_text(acc, run))
    hist = history_text()
    if hist:
        parts.append(hist)
    return "\n\n━━━━━━━━━━━━━━━\n\n".join(parts)


def _acc_or_stub(account_id: str):
    """Kontoen fra strategies.yaml, eller en enkel stand-in hvis den er fjernet fra fila."""
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo
    acc = registry.get().account(account_id)
    if acc:
        return acc, False
    return SimpleNamespace(id=account_id, name=account_id, tz=ZoneInfo("Europe/Oslo"), initial_balance=None,
                           program={}, login=None), True


def run_block(run: AccountRun, nr: int, ordinals: dict[int, int], status: str | None = None) -> str:
    """Kort, mobilvennlig blokk for én konto-periode i /accounts."""
    acc, removed = _acc_or_stub(run.account_id)
    n = numbers(acc, run)
    status = status or run.status
    name = kind_name(run.kind) + (f" {ordinals.get(run.id, 1)}" if is_ftmo(run.kind) else "")
    lines = [f"<b>{nr}. {html.escape(name)}</b>", STATUS.get(status, status)]
    login = f" · {html.escape(run.login)}" if run.login else ""
    lines.append(f"🏦 {html.escape(acc.name)}{login}" + (" <i>(fjernet)</i>" if removed else ""))
    end = _date(run.ended_at, acc) if run.ended_at else "nå"
    days = (guards.aware(run.ended_at or guards.now_utc()) - guards.aware(run.started_at)).days + 1
    lines.append(f"📅 {_date(run.started_at, acc)} – {end}")
    lines.append(f"     {days} dag{'er' if days != 1 else ''}")
    if n["initial"]:
        bal = f" → {_usd(n['balance'])} $" if n["balance"] is not None else ""
        lines.append(f"💰 {_usd(n['initial'])} ${bal}")
        if n["profit"] is not None:
            lines.append(f"💵 <b>{_usd(n['profit'], True)} $</b> ({n['profit'] / n['initial'] * 100:+.2f} %)")
    if n["trades"]:
        wr = f" · {n['win_rate']:.0f} % vunnet" if n["win_rate"] is not None else ""
        lines.append(f"📈 {n['trades']} trade{'s' if n['trades'] != 1 else ''}{wr}")
        lines.append(f"     {n['days']} handelsdag{'er' if n['days'] != 1 else ''}")
        lines.append(f"🔝 Topp {_usd(n['peak_profit'], True)} $")
        lines.append(f"📉 Maks dagstap {_neg(n['worst_day'])} $ · maks DD {_neg(n['max_loss'])} $")
    else:
        lines.append("📈 Ingen handler")
    reason = run.end_reason or ("byttet til ny MT5-konto" if status != run.status else "")
    if status != "active" and reason:
        lines.append(f"<i>{html.escape(reason)}</i>")
    return "\n".join(lines)


def all_accounts_blocks() -> list[str]:
    """/accounts: alle kontoer som noen gang har vært brukt (også fjernede/ferdige), aktive først."""
    for acc in registry.get().accounts.values():
        ensure(acc)
    with SessionLocal() as s:
        runs = s.query(AccountRun).order_by(AccountRun.started_at.asc(), AccountRun.id.asc()).all()
        s.expunge_all()
    ordinals = ordinals_of(runs)
    reg = registry.get()
    latest = {r.account_id: r.id for r in sorted(runs, key=lambda r: r.id)}
    # En periode som er erstattet av en nyere (ny login) eller hører til en fjernet konto, er ikke aktiv lenger
    eff = {r.id: ("ended" if r.status == "active" and (latest[r.account_id] != r.id or not reg.account(r.account_id))
                  else r.status) for r in runs}
    active = [r for r in runs if eff[r.id] == "active"]
    done = sorted((r for r in runs if eff[r.id] != "active"),
                  key=lambda r: guards.aware(r.ended_at or r.started_at), reverse=True)
    cnt = {k: sum(1 for r in runs if eff[r.id] == k) for k in STATUS}
    summary = " · ".join(f"{cnt[k]} {w}" for k, w in (("active", "aktive"), ("passed", "bestått"),
                                                       ("failed", "strøket"), ("ended", "avsluttet")) if cnt[k])
    head = f"🏦 <b>ALLE KONTOER</b> · {len(runs)}\n{summary}" if runs else "🏦 <b>ALLE KONTOER</b>\n\nIngen kontoer ennå."
    out = [head]
    for i, r in enumerate(active + done, 1):
        if i == len(active) + 1:
            out.append("📚 <b>TIDLIGERE KONTOER</b>")
        out.append(run_block(r, i, ordinals, eff[r.id]))
    return out


# ---------------- /new: ny konto fra Telegram ----------------

NEW_CODES = {"ftmoft": "ftmo_trial", "ft": "ftmo_trial", "ftmocp1": "ftmo_p1", "cp1": "ftmo_p1",
             "ftmocp2": "ftmo_p2", "cp2": "ftmo_p2", "ftmof": "ftmo_funded", "ftmofunded": "ftmo_funded"}


def apply_overrides() -> None:
    """Login og type satt med /new vinner over strategies.yaml (lagret i databasen, overlever deploy)."""
    import dataclasses
    reg = registry.get()
    for aid, acc in list(reg.accounts.items()):
        init = get_setting(f"initial_override:{aid}")
        if init:  # /nystart: ny startbalanse fra i dag
            try:
                acc = reg.accounts[aid] = dataclasses.replace(acc, initial_balance=float(init))
            except ValueError:
                pass
        login, kind = get_setting(f"login_override:{aid}"), get_setting(f"kind_override:{aid}")
        if not login:
            continue
        prog = dict(acc.program or {}, type=kind or (acc.program or {}).get("type", "demo"))
        prog.pop("start", None)
        reg.accounts[aid] = dataclasses.replace(acc, login=login, program=prog)


def _ftmo_account() -> Account | None:
    accs = list(registry.get().accounts.values())
    return next((a for a in accs if is_ftmo(default_kind(a))), None)


def new_account(code: str, login: str = "") -> str:
    """/new ftmoCP1 [login]: ny FTMO-konto. Uten login kobles den første nye MT5-kontoen EA-en melder seg fra."""
    kind = NEW_CODES.get(re.sub(r"\d+$", "", code.lower()) if code.lower().startswith("ftmoft") else code.lower())
    acc = _ftmo_account()
    if not kind or not acc:
        return ("Skriv /new ftmoFT (free trial), /new ftmoCP1 (challenge fase 1), /new ftmoCP2 (fase 2) "
                "eller /new ftmoF (funded). Legg til MT5-nr hvis du vil: /new ftmoCP1 1520012345")
    if login:
        _adopt(acc, login, kind)
        return f"🆕 Ny konto: {kind_name(kind)} · MT5 {login}\nLogg MT5 inn på den, så starter den nye perioden."
    set_setting(f"new_pending:{acc.id}", kind)
    return (f"🆕 Klar for ny konto: {kind_name(kind)}\n\n"
            "Logg MT5 inn på den nye FTMO-kontoen (samme EA-er og nøkkel).\n"
            "Den første nye kontoen EA-en melder seg fra, blir koblet på automatisk.")


def _adopt(acc: Account, login: str, kind: str) -> None:
    set_setting(f"login_override:{acc.id}", login)
    set_setting(f"kind_override:{acc.id}", kind)
    set_setting(f"new_pending:{acc.id}", "")
    apply_overrides()


def adopt_pending(acc: Account, login: str) -> str | None:
    """Kalles når EA-en melder en ny login. Venter /new på en konto, kobles den på; svar = melding."""
    kind = get_setting(f"new_pending:{acc.id}") or ""
    if not kind or not login or login == "0":
        return None
    _adopt(acc, login, kind)
    return f"🆕 <b>NY KONTO KOBLET PÅ</b>\n{kind_name(kind)} · MT5 {html.escape(login)}\n\nMål og tall telles fra nå. Se /stats"


def set_phase(acc: Account, word: str) -> str:
    """/fase <konto> <type>: endre typen på aktiv periode, eller start ny hvis forrige er ferdig."""
    kind = ALIASES.get(word.lower(), word.lower())
    if kind not in KINDS:
        return "Typer: trial, p1, p2, funded, pepperstone, demo. F.eks. /fase ftmo1 p2"
    run = ensure(acc)
    st = guards.get_state(acc.id)
    with SessionLocal() as s:
        r = s.get(AccountRun, run.id)
        if r.status == "active" and not r.ended_at:
            r.kind = kind
            s.commit()
            return f"✅ {acc.name}: perioden er nå {kind_name(kind)}"
        _new_run(s, acc, st.login if st else acc.login, kind, st.balance if st else None)
        s.commit()
    if st:
        guards.reset_account(acc)
    return (f"🆕 {acc.name}: ny periode startet som {kind_name(kind)}\n"
            "Mål, dagstall og stopp telles fra nå")


def restart(acc: Account) -> str:
    """/nystart <konto>: avslutt perioden og start en ny på samme MT5-konto fra nå.
    Startbalanse = siste balanse fra EA-en; dagstall, stopp og /stats telles også fra nå."""
    run = ensure(acc)
    st = guards.get_state(acc.id)
    bal = st.balance if st and st.balance is not None else None
    if bal is None:
        return f"{acc.name}: har ingen balanse fra EA-en ennå. Prøv igjen når EA-en er koblet til."
    now = guards.now_utc()
    set_setting(f"initial_override:{acc.id}", f"{bal:.2f}")
    apply_overrides()
    acc = registry.get().account(acc.id) or acc
    with SessionLocal() as s:
        r = s.get(AccountRun, run.id) if run else None
        if r and r.status == "active":
            r.status, r.ended_at, r.end_reason = "ended", now, "nullstilt med /nystart"
            r.last_balance = bal
        s.add(AccountRun(account_id=acc.id, login=(st.login if st else None) or acc.login,
                         kind=(r.kind if r else default_kind(acc)), status="active", started_at=now,
                         initial_balance=bal, last_balance=bal))
        s.commit()
    with SessionLocal() as s:
        row = s.get(AccountState, acc.id)
        if row:
            row.initial_balance = bal
            s.commit()
    guards.reset_account(acc)
    return (f"🔄 <b>{html.escape(acc.name)} startet på nytt</b>\n\n"
            f"💰 Startbalanse: {bal:,.2f} $\n".replace(",", " ")
            + f"📅 Telles fra {_date(now, acc)}\n"
            "Resultat, mål, dagstall, stopp og /stats telles fra nå.\n"
            "Den gamle perioden ligger i /accounts.")


def deposit(acc: Account, amount: float) -> str:
    """/innskudd <konto> <beløp>: innskudd (eller uttak med minus) teller ikke som gevinst.
    Legges til startbalansen for perioden og dagsstarten."""
    run = ensure(acc)
    base = (run.initial_balance if run and run.initial_balance else None) or acc.initial_balance
    if base is None:
        return f"{acc.name}: har ingen startbalanse ennå."
    new = base + amount
    set_setting(f"initial_override:{acc.id}", f"{new:.2f}")
    apply_overrides()
    live = ea_live(acc)
    with SessionLocal() as s:
        if run:
            s.get(AccountRun, run.id).initial_balance = new
        if not live:
            _shift_balance(s, acc, run, amount)
        row = s.get(AccountState, acc.id)
        if row:
            row.initial_balance = new
            if row.day_start_balance is not None:
                row.day_start_balance += amount
        s.commit()
    word = "Innskudd" if amount >= 0 else "Uttak"
    return (f"💳 {html.escape(acc.name)}: {word} {abs(amount):,.0f} $ registrert\n".replace(",", " ")
            + f"Ny startbalanse: {new:,.2f} $\n".replace(",", " ")
            + "Teller ikke som gevinst eller tap.")


def end_manual(acc: Account, word: str) -> str:
    """/avslutt <konto> bestått|strøket|avsluttet"""
    status = {"bestått": "passed", "bestatt": "passed", "passed": "passed", "strøket": "failed",
              "stroket": "failed", "failed": "failed", "avsluttet": "ended", "ended": "ended"}.get(word.lower())
    if not status:
        return "Skriv /avslutt <konto> bestått|strøket|avsluttet"
    run = ensure(acc)
    with SessionLocal() as s:
        r = s.get(AccountRun, run.id)
        r.status, r.ended_at, r.end_reason = status, r.ended_at or guards.now_utc(), "satt manuelt i Telegram"
        if status == "passed" and not r.target_hit_at:
            r.target_hit_at = r.ended_at
        s.commit()
    return f"{STATUS[status]}: {acc.name} ({kind_name(run.kind)})"
