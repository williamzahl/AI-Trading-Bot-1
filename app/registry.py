"""Register over kontoer og strategier, lest fra strategies.yaml.

En ny konto eller strategi = noen linjer i strategies.yaml, ingen kodeendring.
Fila valideres ved oppstart; feil gir en tydelig melding og stopper deployen.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

import yaml

from app import config

SL_MODES = ("level", "level_buffer", "lookback")
MODES = ("auto", "manual")


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Guards:
    daily_loss_pct: float | None = None
    max_loss_pct: float | None = None
    stop_daily_pct: float | None = None
    stop_max_pct: float | None = None
    flatten_daily_pct: float | None = None
    flatten_max_pct: float | None = None

    def any(self) -> bool:
        return any(v is not None for v in self.__dict__.values())


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    ea_key_env: str
    login: str | None = None
    broker: str | None = None
    initial_balance: float | None = None
    day_tz: str = "Europe/Oslo"
    max_open_positions: int = 1
    symbols: dict = field(default_factory=dict)
    guards: Guards = field(default_factory=Guards)
    enabled: bool = True
    program: dict = field(default_factory=dict)  # konto-type og mål (FTMO-fase), se app/lifecycle.py
    news_bias: str = ""  # "filter" = EA-ene paa kontoen faar bare handle med nyhets-BIAS (app/newsbias.py)

    def ea_key(self) -> str:
        return os.getenv(self.ea_key_env, "").strip()

    def mt5_symbol(self, canonical: str) -> str | None:
        return self.symbols.get(canonical)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.day_tz)


@dataclass(frozen=True)
class Strategy:
    id: str
    name: str
    account_id: str
    magic: int
    match: tuple = ()
    enabled: bool = True
    mode: str = "auto"
    symbols: tuple = ()
    entry_events: tuple | None = None
    require_trend: bool = False
    risk_pct: float | None = None
    risk_usd: float | None = None
    rr: float = 2.0
    sl_mode: str = "level"
    sl_buffer: dict = field(default_factory=dict)
    lookback: int = 6
    min_sl: float = 0.0
    max_sl_pct: float = 1.0
    max_lot: float = 20.0
    max_margin_pct: float = 0.0
    max_open: int = 1
    max_losses_per_day: int | None = None
    max_trades_per_day: int | None = None
    max_signal_age_min: float = 15.0
    notify_info: bool = False
    abc: bool = False  # A/B/C-risiko (SMT-EMA-2): vises som «Risiko: A/B/C» i /status
    atr_risk: bool = False  # ATR-risiko (SMT-EMA-4): x0,5 i rolig marked, x1,25 ellers, vises i /status
    rounds: bool = False  # EA-en handler i runder med flere ordre (WZ_DCA): én handel og én melding per runde, se app/rounds.py
    bias_locked: bool = False  # nyhets-BIAS: bruk BIAS laast 09:00 NY (NY-OD) i stedet for loepende
    mgmt: str = ""  # risikokontroll i EA-en, vises i /strategier (X1R melder sitt eget valg)
    report_every: int = 0  # milepæl-melding i Telegram etter hver N. lukkede trade (0 = av)
    backtest: dict = field(default_factory=dict)  # forventning fra backtesten: win, avg_r, p10, p50, p90 (R per N trades)

    def buffer(self, canonical: str) -> float:
        if self.sl_mode == "level":
            return 0.0
        return float(self.sl_buffer.get(canonical, self.sl_buffer.get("*", 0.0)))


MANUAL = "manual"  # strategy=manual fra EA-en: handel tatt for hånd


@dataclass
class Registry:
    accounts: dict[str, Account]
    strategies: dict[str, Strategy]
    planned: tuple = ()  # navn paa kontoer som ikke er satt opp ennaa (vises i /status)

    def account(self, account_id: str | None) -> Account | None:
        return self.accounts.get(account_id or "")

    def strategy(self, strategy_id: str | None) -> Strategy | None:
        sid = (strategy_id or "").lower()
        if sid.startswith(MANUAL + "-"):
            return self.manual(sid[len(MANUAL) + 1:])
        return self.strategies.get(sid)

    def manual(self, account_id: str | None) -> Strategy | None:
        """Manuelle handler på kontoen (tatt for hånd i MT5) som en egen «strategi». Ingen EA, ingen
        heartbeat og ikke med i strategies_for, men handlene lagres og vises som alle andre."""
        acc = next((a for a in self.accounts.values() if a.id.lower() == (account_id or "").lower()), None)
        if not acc:
            return None
        return Strategy(id=f"{MANUAL}-{acc.id.lower()}", name="✋ Manuelt", account_id=acc.id, magic=0, mode="manual")

    def strategies_for(self, account_id: str) -> list[Strategy]:
        return [s for s in self.strategies.values() if s.account_id == account_id]

    def account_for_key(self, key: str | None) -> Account | None:
        import secrets
        if not key:
            return None
        key = key.replace(" ", "+")  # "+" i URL blir mellomrom
        for acc in self.accounts.values():
            k = acc.ea_key()
            if k and secrets.compare_digest(k, key):
                return acc
        return None

    def find_strategy(self, data: dict, url_strategy: str | None = None) -> Strategy | None:
        """URL ?strategy=<id>, ellers "strategy"/"indicator" i varselet mot match-listene."""
        if url_strategy:
            s = self.strategy(url_strategy)
            if s:
                return s
        for key in ("strategy_id", "strategy", "indicator"):
            val = str(data.get(key) or "").strip().upper()
            if not val:
                continue
            for s in self.strategies.values():
                if val == s.id.upper() or val in (m.upper() for m in s.match):
                    return s
        return None

    def resolve(self, strategy_id: str | None) -> tuple[Strategy | None, Account | None]:
        s = self.strategy(strategy_id)
        return s, (self.account(s.account_id) if s else None)


def canonical_symbol(instrument: str | None) -> str | None:
    """'PEPPERSTONE:NAS100' / 'NAS100.P' / 'US100' -> 'NAS100'."""
    if not instrument:
        return None
    sym = str(instrument).split(":")[-1].strip().upper()
    if sym.endswith(".P"):
        sym = sym[:-2]
    return config.SYMBOL_ALIASES.get(sym, sym)


# ---------------- lasting og validering ----------------

_ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def _opt_float(v, where: str) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise RegistryError(f"{where}: '{v}' er ikke et tall")


def _parse_account(aid: str, d: dict) -> Account:
    where = f"accounts.{aid}"
    if not _ID.match(aid):
        raise RegistryError(f"{where}: id maa vaere smaa bokstaver/tall/_ (f.eks. ftmo1)")
    if not d.get("ea_key_env"):
        raise RegistryError(f"{where}: mangler ea_key_env")
    g = d.get("guards") or {}
    unknown = set(g) - set(Guards.__dataclass_fields__)
    if unknown:
        raise RegistryError(f"{where}.guards: ukjente felt {sorted(unknown)}")
    guards = Guards(**{k: _opt_float(v, f"{where}.guards.{k}") for k, v in g.items()})
    syms = {str(k).upper(): str(v) for k, v in (d.get("symbols") or {}).items()}
    tz = d.get("day_tz", "Europe/Oslo")
    try:
        ZoneInfo(tz)
    except Exception:
        raise RegistryError(f"{where}: ukjent tidssone '{tz}'")
    return Account(
        id=aid, name=str(d.get("name") or aid), ea_key_env=str(d["ea_key_env"]),
        login=str(d["login"]) if d.get("login") not in (None, "") else None,
        broker=str(d["broker"]) if d.get("broker") else None,
        initial_balance=_opt_float(d.get("initial_balance"), f"{where}.initial_balance"),
        day_tz=tz, max_open_positions=int(d.get("max_open_positions", 1)),
        symbols=syms, guards=guards, enabled=bool(d.get("enabled", True)),
        program=_parse_program(d.get("program"), where),
        news_bias=_parse_news_bias(d.get("news_bias"), where),
    )


NEWS_BIAS = ("off", "filter")


def _parse_news_bias(v, where: str) -> str:
    if v in (None, "", False):
        return ""
    v = str(v).strip().lower()
    if v not in NEWS_BIAS:
        raise RegistryError(f"{where}.news_bias: '{v}' (bruk {' eller '.join(NEWS_BIAS)})")
    return "" if v == "off" else v


PROGRAM_TYPES = ("ftmo_trial", "ftmo_p1", "ftmo_p2", "ftmo_funded", "pepperstone", "demo")


def _parse_program(p, where: str) -> dict:
    """program: {type: ftmo_trial, start: 2026-12-01, profit_target_pct: 5, min_trading_days: 2}"""
    if not p:
        return {}
    if isinstance(p, str):
        p = {"type": p}
    if not isinstance(p, dict):
        raise RegistryError(f"{where}.program: må være type eller {{type: ...}}")
    out = {"type": str(p.get("type") or "demo")}
    if out["type"] not in PROGRAM_TYPES:
        raise RegistryError(f"{where}.program.type: '{out['type']}' (bruk {', '.join(PROGRAM_TYPES)})")
    if p.get("start"):
        out["start"] = str(p["start"])
    for k in ("profit_target_pct", "min_trading_days"):
        if p.get(k) is not None:
            out[k] = _opt_float(p[k], f"{where}.program.{k}")
    if p.get("swing") is not None:
        if not isinstance(p["swing"], bool):
            raise RegistryError(f"{where}.program.swing: må være true eller false")
        out["swing"] = p["swing"]
    unknown = set(p) - {"type", "start", "profit_target_pct", "min_trading_days", "swing"}
    if unknown:
        raise RegistryError(f"{where}.program: ukjente felt {sorted(unknown)}")
    return out


def _parse_strategy(sid: str, d: dict, accounts: dict) -> Strategy:
    where = f"strategies.{sid}"
    if not _ID.match(sid):
        raise RegistryError(f"{where}: id maa vaere smaa bokstaver/tall/_ (f.eks. x1r)")
    known = set(Strategy.__dataclass_fields__) - {"id", "account_id"} | {"account"}
    unknown = set(d) - known
    if unknown:
        raise RegistryError(f"{where}: ukjente felt {sorted(unknown)}")
    acc = d.get("account")
    if acc not in accounts:
        raise RegistryError(f"{where}: kontoen '{acc}' finnes ikke under accounts")
    if d.get("magic") is None:
        raise RegistryError(f"{where}: mangler magic (unikt tall)")
    mode = d.get("mode", "auto")
    if mode not in MODES:
        raise RegistryError(f"{where}: mode maa vaere {MODES}")
    sl_mode = d.get("sl_mode", "level")
    if sl_mode not in SL_MODES:
        raise RegistryError(f"{where}: sl_mode maa vaere en av {SL_MODES}")
    if (d.get("risk_pct") is None) == (d.get("risk_usd") is None):
        raise RegistryError(f"{where}: sett enten risk_pct eller risk_usd (ikke begge)")
    symbols = tuple(str(s).upper() for s in (d.get("symbols") or []))
    for s in symbols:
        if s not in accounts[acc].symbols:
            raise RegistryError(f"{where}: symbolet {s} mangler i accounts.{acc}.symbols")
    buf = d.get("sl_buffer") or {}
    if not isinstance(buf, dict):
        buf = {"*": buf}
    ev = d.get("entry_events")
    kw = {k: d[k] for k in ("enabled", "require_trend", "notify_info") if k in d}
    if d.get("mgmt"):
        kw["mgmt"] = str(d["mgmt"])
    if d.get("abc"):
        kw["abc"] = bool(d["abc"])
    if d.get("atr_risk"):
        kw["atr_risk"] = bool(d["atr_risk"])
    if d.get("rounds"):
        kw["rounds"] = bool(d["rounds"])
    if d.get("bias_locked"):
        kw["bias_locked"] = bool(d["bias_locked"])
    if d.get("report_every"):
        kw["report_every"] = int(d["report_every"])
    if d.get("backtest"):
        if not isinstance(d["backtest"], dict):
            raise RegistryError(f"{where}: backtest maa vaere en liste med felt (win, avg_r, p10, p50, p90)")
        kw["backtest"] = {str(k): float(v) for k, v in d["backtest"].items()}
    for k in ("rr", "min_sl", "max_sl_pct", "max_lot", "max_margin_pct", "max_signal_age_min"):
        if k in d:
            kw[k] = float(d[k])
    for k in ("lookback", "max_open"):
        if k in d:
            kw[k] = int(d[k])
    for k in ("max_losses_per_day", "max_trades_per_day"):
        if d.get(k) is not None:
            kw[k] = int(d[k])
    if kw.get("rr", 2.0) <= 0:
        raise RegistryError(f"{where}: rr maa vaere stoerre enn 0")
    return Strategy(
        id=sid, name=str(d.get("name") or sid), account_id=acc, magic=int(d["magic"]),
        match=tuple(str(m) for m in (d.get("match") or [])), mode=mode, symbols=symbols,
        entry_events=tuple(str(e).lower() for e in ev) if ev else None,
        risk_pct=_opt_float(d.get("risk_pct"), f"{where}.risk_pct"),
        risk_usd=_opt_float(d.get("risk_usd"), f"{where}.risk_usd"),
        sl_mode=sl_mode, sl_buffer={str(k).upper() if k != "*" else k: float(v) for k, v in buf.items()},
        **kw,
    )


def parse(doc: dict) -> Registry:
    if not isinstance(doc, dict):
        raise RegistryError("strategies.yaml er tom eller ugyldig")
    accounts = {str(k): _parse_account(str(k), v or {}) for k, v in (doc.get("accounts") or {}).items()}
    strategies = {str(k): _parse_strategy(str(k), v or {}, accounts)
                  for k, v in (doc.get("strategies") or {}).items()}
    seen_magic: dict[tuple, str] = {}
    seen_match: dict[str, str] = {}
    for s in strategies.values():
        # Samme EA (samme magic) kan kjoere paa flere kontoer, men aldri to ganger paa én konto
        if (s.account_id, s.magic) in seen_magic:
            raise RegistryError(f"strategies.{s.id}: magic {s.magic} brukes allerede av "
                                f"{seen_magic[(s.account_id, s.magic)]} paa kontoen {s.account_id}")
        seen_magic[(s.account_id, s.magic)] = s.id
        for m in s.match:
            if m.upper() in seen_match:
                raise RegistryError(f"strategies.{s.id}: match '{m}' brukes allerede av {seen_match[m.upper()]}")
            seen_match[m.upper()] = s.id
    envs: dict[str, str] = {}
    for a in accounts.values():
        if a.ea_key_env in envs:
            raise RegistryError(f"accounts.{a.id}: ea_key_env {a.ea_key_env} brukes allerede av {envs[a.ea_key_env]}")
        envs[a.ea_key_env] = a.id
    planned = tuple(str(p) for p in (doc.get("planned") or []))
    return Registry(accounts=accounts, strategies=strategies, planned=planned)


def load(path: str | None = None) -> Registry:
    path = path or config.STRATEGIES_FILE
    with open(path, encoding="utf-8") as f:
        return parse(yaml.safe_load(f))


_registry: Registry | None = None


def get() -> Registry:
    global _registry
    if _registry is None:
        _registry = load()
    return _registry


def set_registry(reg: Registry) -> None:
    """Brukes av tester."""
    global _registry
    _registry = reg
