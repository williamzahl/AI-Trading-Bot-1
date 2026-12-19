"""Risikovakter per konto og per strategi. Alt regnes ut paa serveren.

Konto (prop-firm-grenser, i % av startbalansen):
- stop_*    : ingen nye ordre (dagens tap -> resten av dagen, totaltap -> til /resume)
- flatten_* : EA-en faar beskjed om aa lukke alle posisjoner
- *_loss_pct: selve FTMO-grensen (vises i /status)
Dagens tap = equity - balansen ved dagsstart (kontoens tidssone, FTMO: Praha).

Strategi: av/paa, pause, maks tap per dag, maks trades per dag.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func

from app import config
from app.db import SessionLocal, get_setting, set_setting
from app.models import AccountState, Signal
from app.registry import Account, Strategy


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def weekend(now: datetime | None = None) -> bool:
    """Markedet er stengt i helga: fredag 17:00 til søndag 18:00 NY-tid (fre 23:00 til natt til man norsk tid).
    Da sendes ingen EA/MT5-varsler (OFFLINE, Algo av, megler borte ...) med mindre det har vart i over
    config.WEEKEND_ALERT_SECONDS (1 døgn). Er noe fortsatt galt når markedet åpner, kommer varselet da."""
    ny = (now or now_utc()).astimezone(ZoneInfo("America/New_York"))
    wd, h = ny.weekday(), ny.hour
    return (wd == 4 and h >= 17) or wd == 5 or (wd == 6 and h < 18)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


# ---------------- dag ----------------

def day_window(acc: Account, now: datetime | None = None) -> tuple[str, datetime, datetime]:
    """(dag-noekkel, start UTC, slutt UTC) for "i dag" i kontoens tidssone."""
    now = now or now_utc()
    local = now.astimezone(acc.tz)
    d = local.date()
    start = datetime.combine(d, time(0), tzinfo=acc.tz)
    end = datetime.combine(d + timedelta(days=1), time(0), tzinfo=acc.tz)
    return d.isoformat(), start.astimezone(timezone.utc), end.astimezone(timezone.utc)


# ---------------- pause ----------------

def _pause_key(kind: str, ident: str = "") -> str:
    return f"paused:{kind}:{ident}" if ident else f"paused:{kind}"


def is_paused(kind: str, ident: str = "") -> bool:
    return get_setting(_pause_key(kind, ident)) == "1"


def set_paused(kind: str, ident: str, value: bool) -> None:
    set_setting(_pause_key(kind, ident), "1" if value else "0")


# ---------------- kontotilstand ----------------

def get_state(acc_id: str) -> AccountState | None:
    with SessionLocal() as s:
        return s.get(AccountState, acc_id)


def _f(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def update_state(acc: Account, *, login: str = "", balance=None, equity=None, positions=None,
                 algo: str = "", vps: str = "", version: str = "") -> AccountState:
    """Lagrer det EA-en melder. Ny dag -> ny dagsstart-balanse og dagsstopp nullstilles."""
    now = now_utc()
    bal, eq, pos = _f(balance), _f(equity), _f(positions)
    key, _, _ = day_window(acc, now)
    with SessionLocal() as s:
        st = s.get(AccountState, acc.id)
        if st is None:
            st = AccountState(id=acc.id, halted_max=False, flatten_requested=False, login_warned=False)
            s.add(st)
        st.last_poll = now
        if login and st.login and login[:32] != st.login and login != "0":
            # Ny MT5-konto paa samme konto-id (f.eks. ny FTMO-challenge): start tallene paa nytt
            _reset_fields(st, acc, bal)
        if login and login != "0":
            st.login = login[:32]
        if algo in ("0", "1"):
            st.algo = algo
        if vps in ("0", "1"):
            st.vps = vps
        if version:
            st.ea_version = version[:16]
        if pos is not None:
            st.open_positions = int(pos)
        if bal is not None:
            st.balance = bal
            if st.initial_balance is None:
                st.initial_balance = acc.initial_balance or bal
            if st.day_key != key or st.day_start_balance is None:
                st.day_key = key
                st.day_start_balance = bal - _closed_today_before(s, acc, now)
        if eq is not None:
            st.equity = eq
        if acc.initial_balance:
            st.initial_balance = acc.initial_balance  # fila vinner
        s.commit()
        return st


def _closed_today_before(s, acc: Account, now: datetime) -> float:
    """Resultat av handler som allerede er meldt lukket i dag før første balanse i dag kom inn
    (EA-en var av/ble lagt inn på nytt ved midnatt). Uten dette havner tapet utenfor «Konto i dag»."""
    _, start, _ = day_window(acc, now)
    v = s.query(func.coalesce(func.sum(Signal.close_profit), 0.0)).filter(
        Signal.account_id == acc.id, Signal.closed_at >= start, Signal.closed_at <= now).scalar()
    return float(v or 0)


def _reset_fields(st: AccountState, acc: Account, bal: float | None) -> None:
    st.day_key = day_window(acc)[0]
    st.day_start_balance = bal if bal is not None else st.balance
    st.halted_day, st.halted_max, st.halt_reason = None, False, None
    set_setting(f"count_from:{acc.id}", now_utc().isoformat())


def reset_account(acc: Account) -> AccountState | None:
    """/nullstill: dagens tall og stopp starter paa nytt fra naa (ny konto eller endret strategi).
    Dagsstart = siste balanse fra EA-en, trades/tap/resultat i dag telles bare fra naa."""
    with SessionLocal() as s:
        st = s.get(AccountState, acc.id)
        if st is None:
            set_setting(f"count_from:{acc.id}", now_utc().isoformat())
            return None
        _reset_fields(st, acc, st.balance)
        s.commit()
        return st


def count_from(acc: Account) -> datetime | None:
    v = get_setting(f"count_from:{acc.id}")
    try:
        return aware(datetime.fromisoformat(v)) if v else None
    except ValueError:
        return None


def request_flatten(acc: Account) -> None:
    """/lukk: EA-en faar close_all ved neste kontakt."""
    with SessionLocal() as s:
        st = s.get(AccountState, acc.id)
        if st is None:
            st = AccountState(id=acc.id, halted_max=False, login_warned=False)
            s.add(st)
        st.flatten_requested = True
        s.commit()


def ea_age_seconds(st: AccountState | None) -> float | None:
    if not st or not st.last_poll:
        return None
    return (now_utc() - aware(st.last_poll)).total_seconds()


@dataclass
class Levels:
    initial: float | None = None
    day_start: float | None = None
    equity: float | None = None
    day_pnl: float | None = None        # equity - dagsstart
    total_pnl: float | None = None      # equity - startbalanse
    day_loss_pct: float = 0.0           # dagens tap i % av startbalansen (positivt tall)
    total_loss_pct: float = 0.0


def levels(acc: Account, st: AccountState | None) -> Levels:
    lv = Levels()
    if not st:
        return lv
    lv.initial = acc.initial_balance or st.initial_balance
    lv.equity = st.equity if st.equity is not None else st.balance
    lv.day_start = st.day_start_balance
    if lv.equity is not None and lv.day_start is not None:
        lv.day_pnl = lv.equity - lv.day_start
    if lv.equity is not None and lv.initial:
        lv.total_pnl = lv.equity - lv.initial
    if lv.initial:
        if lv.day_pnl is not None:
            lv.day_loss_pct = max(0.0, -lv.day_pnl / lv.initial * 100)
        if lv.total_pnl is not None:
            lv.total_loss_pct = max(0.0, -lv.total_pnl / lv.initial * 100)
    return lv


def evaluate_account(acc: Account) -> tuple[list[str], bool]:
    """Sjekk grensene mot siste equity. Setter stopp i databasen.

    Returnerer (nye varsler til Telegram, skal alt lukkes).
    """
    g = acc.guards
    alerts: list[str] = []
    with SessionLocal() as s:
        st = s.get(AccountState, acc.id)
        if not st:
            return alerts, False
        lv = levels(acc, st)
        flatten = bool(st.flatten_requested)
        if g.any() and lv.initial:
            if g.flatten_daily_pct is not None and lv.day_loss_pct >= g.flatten_daily_pct:
                flatten = True
            if g.flatten_max_pct is not None and lv.total_loss_pct >= g.flatten_max_pct:
                flatten = True
            if g.stop_daily_pct is not None and lv.day_loss_pct >= g.stop_daily_pct and st.halted_day != st.day_key:
                st.halted_day = st.day_key
                st.halt_reason = f"dagens tap {lv.day_loss_pct:.2f} % (stopp ved {g.stop_daily_pct:g} %)"
                alerts.append(f"🛑 Dagsstopp: {st.halt_reason}. Ingen nye ordre før i morgen.")
            if g.stop_max_pct is not None and lv.total_loss_pct >= g.stop_max_pct and not st.halted_max:
                st.halted_max = True
                st.halt_reason = f"totalt tap {lv.total_loss_pct:.2f} % (stopp ved {g.stop_max_pct:g} %)"
                alerts.append(f"🛑 Kontostopp: {st.halt_reason}. Ingen nye ordre før /resume {acc.id}.")
            # Tidlig varsel ved 50 % og 75 % av veien til stoppgrensene (hvert nivå én gang per dag)
            for limit, loss, label in ((g.stop_daily_pct, lv.day_loss_pct, "Dagens tap"),
                                       (g.stop_max_pct, lv.total_loss_pct, "Totalt tap")):
                if limit is None or loss >= limit:
                    continue
                hit = [f for f in (0.5, 0.75) if loss >= limit * f]
                keys = [f"warn:{acc.id}:{st.day_key}:{label}:{f}" for f in hit]
                if keys and any(get_setting(k) != "1" for k in keys):
                    for k in keys:
                        set_setting(k, "1")
                    alerts.append(f"⚠️ {label} er {loss:.2f} % (stopp ved {limit:g} %). "
                                  f"{limit - loss:.2f} % igjen.")
        if flatten and st.open_positions == 0 and st.flatten_requested:
            st.flatten_requested = False  # manuell /lukk er utfoert
            flatten = False
        s.commit()
        if flatten and (st.open_positions or 0) > 0:
            key = f"flatten_alert:{acc.id}:{st.day_key}"
            if get_setting(key) != "1":
                set_setting(key, "1")
                alerts.append(f"🚨 Lukker ALLE posisjoner (dagens tap {lv.day_loss_pct:.2f} %, "
                              f"totalt {lv.total_loss_pct:.2f} %).")
    return alerts, flatten and (st.open_positions or 0) > 0


def account_block(acc: Account) -> str | None:
    """Grunn til at kontoen ikke kan ta nye ordre, ellers None."""
    if not config.EXECUTION_ENABLED:
        return "EXECUTION_ENABLED er ikke 'on' i Render"
    if is_paused("all"):
        return "all handel er pauset (/resume alle)"
    if not acc.enabled:
        return f"kontoen {acc.id} er slått av i strategies.yaml"
    if is_paused("acc", acc.id):
        return f"kontoen er pauset (/resume {acc.id})"
    if not acc.ea_key():
        return f"{acc.ea_key_env} mangler i Render"
    st = get_state(acc.id)
    if st:
        if st.halted_max:
            return f"kontostopp: {st.halt_reason} (/resume {acc.id})"
        key, _, _ = day_window(acc)
        if st.halted_day and st.halted_day == key:
            return f"dagsstopp: {st.halt_reason}"
    from app import lifecycle  # lokal import: lifecycle importerer denne modulen
    return lifecycle.block_reason(acc)


def _today(acc: Account) -> tuple[datetime, datetime]:
    _, start, end = day_window(acc)
    cut = count_from(acc)
    if cut and cut > aware(start):
        start = cut
    return aware(start), aware(end)


def _is_add(sig: Signal) -> bool:
    """Påfyll (NY-OD ved +2R) er en del av samme handel: teller i resultatet, ikke som egen trade/tap."""
    return (sig.raw or {}).get("kind") == "add"


def _day_rows(strat: Strategy, acc: Account) -> tuple[list[Signal], datetime, datetime]:
    """Strategiens handler som ble åpnet ELLER lukket i dag (en handel fra i går som lukkes i dag er med)."""
    start, end = _today(acc)
    with SessionLocal() as s:
        rows = s.query(Signal).filter(
            Signal.strategy_id == strat.id,
            ((Signal.exec_status == "FILLED") & (Signal.exec_at >= start) & (Signal.exec_at < end))
            | ((Signal.closed_at >= start) & (Signal.closed_at < end))).all()
        s.expunge_all()
    return rows, start, end


def _in(dt: datetime | None, start: datetime, end: datetime) -> bool:
    return dt is not None and start <= aware(dt) < end


def strategy_counts(strat: Strategy, acc: Account) -> tuple[int, int, float]:
    """(trades i dag, tap i dag, resultat i dag USD) for strategien.

    Trades = handler åpnet eller lukket i dag, slik at «3 tap» aldri står ved «2 trades» når en handel
    fra kvelden før lukkes etter midnatt. Påfyll telles ikke som egne trades/tap, men er med i resultatet."""
    rows, start, end = _day_rows(strat, acc)
    mains = [r for r in rows if not _is_add(r)]
    closed = [r for r in rows if _in(r.closed_at, start, end)]
    trades = len(mains)
    losses = sum(1 for r in mains if _in(r.closed_at, start, end) and (r.close_profit or 0) < 0)
    pnl = sum(r.close_profit or 0 for r in closed)
    return trades, losses, float(pnl)


def strategy_opened_today(strat: Strategy, acc: Account) -> int:
    """Handler åpnet i dag (for maks trades per dag)."""
    rows, start, end = _day_rows(strat, acc)
    return sum(1 for r in rows if not _is_add(r) and r.exec_status == "FILLED" and _in(r.exec_at, start, end))


OUTCOME_ORDER = ("SL", "TP", "tSL", "MC", "EA", "SO", "?", "annet")
# Koder for hvordan en handel ble lukket (vises i Telegram):
OUTCOME_NAMES = {"TP": "take profit", "SL": "stop loss", "tSL": "trailing SL i pluss", "MC": "manuell close",
                 "EA": "lukket av EA-en", "SO": "stop out (margin)", "?": "ukjent (ikke meldt)", "annet": "annet"}


def outcome_code(reason: str | None, profit: float | None) -> str:
    """TP / SL / tSL (trailing SL i pluss) / MC (manuell close) / EA / SO / ? / annet."""
    r = (reason or "").upper()
    if r == "TP":
        return "TP"
    if r == "SL":
        return "tSL" if (profit or 0) > 0 else "SL"
    return {"MANUAL": "MC", "EA": "EA", "SO": "SO", "UKJENT": "?"}.get(r, "annet")


def strategy_outcomes(strat: Strategy, acc: Account) -> dict[str, int]:
    """Utfall i dag for strategien: {"SL": n, "TP": n, "tSL": n, ...}. tSL = trailing SL i pluss."""
    rows, start, end = _day_rows(strat, acc)
    out: dict[str, int] = {}
    for r in rows:
        if not _in(r.closed_at, start, end):
            continue  # påfyll telles med: close all med påfyll = 2 MC
        k = outcome_code(r.close_reason, r.close_profit)
        out[k] = out.get(k, 0) + 1
    return {k: out[k] for k in OUTCOME_ORDER if k in out}


def strategy_block(strat: Strategy, acc: Account) -> str | None:
    if not strat.enabled:
        return "strategien er slått av i strategies.yaml"
    if is_paused("strat", strat.id):
        return f"strategien er pauset (/resume {strat.id})"
    _, losses, _ = strategy_counts(strat, acc)
    if strat.max_losses_per_day and losses >= strat.max_losses_per_day:
        return f"{losses} tap i dag (maks {strat.max_losses_per_day})"
    trades = strategy_opened_today(strat, acc) if strat.max_trades_per_day else 0
    if strat.max_trades_per_day and trades >= strat.max_trades_per_day:
        return f"{trades} trades i dag (maks {strat.max_trades_per_day})"
    return None


def open_orders(acc_id: str) -> list[Signal]:
    """Ordre i koe/sendes + fylte som ikke er lukket, paa kontoen."""
    with SessionLocal() as s:
        return (s.query(Signal).filter(Signal.account_id == acc_id, Signal.closed_at.is_(None),
                                       Signal.exec_status.in_(("QUEUED", "SENDING", "FILLED"))).all())


def risk_room(acc: Account) -> float | None:
    """Hvor mange USD som kan tapes foer dags-/totalstopp naas, minus risiko i aapne handler."""
    g = acc.guards
    st = get_state(acc.id)
    lv = levels(acc, st)
    if not lv.initial or lv.equity is None:
        return None
    rooms = []
    if g.stop_daily_pct is not None and lv.day_start is not None:
        rooms.append(lv.equity - (lv.day_start - g.stop_daily_pct / 100 * lv.initial))
    if g.stop_max_pct is not None:
        rooms.append(lv.equity - lv.initial * (1 - g.stop_max_pct / 100))
    if not rooms:
        return None
    used = sum(o.exec_risk or 0 for o in open_orders(acc.id))
    return min(rooms) - used


def planned_risk(strat: Strategy, acc: Account) -> tuple[float | None, str]:
    """Risiko i USD for neste trade + forklaring."""
    if strat.risk_usd is not None:
        return strat.risk_usd, f"{strat.risk_usd:g} $"
    st = get_state(acc.id)
    bal = (st.balance if st and st.balance else None) or acc.initial_balance
    if not bal:
        return None, "ukjent balanse (EA har ikke meldt seg)"
    usd = round(bal * strat.risk_pct / 100, 2)
    return usd, f"{strat.risk_pct:g} % av {bal:,.0f} $ = {usd:,.0f} $".replace(",", " ")
