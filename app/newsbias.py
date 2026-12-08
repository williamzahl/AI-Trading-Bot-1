"""Nyhets-BIAS som retningsfilter for EA-ene paa en konto (news_bias: filter i strategies.yaml).

Regel (fra planen «Handels-BIAS: trygg regel», 7.12.2026): bare en KLAR motsatt BIAS blokkerer.
LONG = bare kjoep, SHORT = bare salg, NEUTRAL eller utdatert (stale) = begge veier.
SMT-EMA bruker loepende BIAS. NY-OD (bias_locked: true) bruker BIAS laast 09:00 NY naar den finnes.
Gjelder uansett INTEL_BIAS_MODE (den styrer bare /intel-svaret til andre EA-er).
Kontoer uten news_bias merker ingenting: heartbeat-svaret er som foer.
"""
import html
import logging
from datetime import datetime, timezone

from app.db import get_setting, set_setting

log = logging.getLogger("smt-bot")
SYMBOL = "NAS100"


def decision(acc, strat=None) -> dict | None:
    """None hvis kontoen ikke har filteret. Ellers label, score, kilde, allow og stale."""
    if getattr(acc, "news_bias", "") != "filter":
        return None
    try:
        from app.intel import service
        tb = service.trade_bias(SYMBOL)
        cur = tb.get("live") or {}
        src = "løpende"
        if strat is not None and strat.bias_locked and tb.get("locked"):
            cur, src = tb["locked"], "låst 09:00 NY"
        label = str(cur.get("label") or "NEUTRAL").upper()
        stale = bool(tb.get("stale"))
        allow, _ = service.allow_for(label, stale, mode="filter")
        return {"label": label, "score": cur.get("score"), "since": cur.get("since") or cur.get("locked_at"),
                "src": src, "stale": stale, "allow": allow, "locked": tb.get("locked"),
                "reasons": list(tb.get("reasons") or [])[:2]}
    except Exception as e:  # aldri stopp heartbeat: ingen data = begge veier
        log.warning("newsbias feilet: %s", e)
        return {"label": "NEUTRAL", "score": None, "since": None, "src": "feil", "stale": True,
                "allow": {"long": True, "short": True}, "locked": None, "reasons": []}


def only(d: dict | None) -> str:
    """"long", "short" eller "" (begge)."""
    if not d:
        return ""
    a = d["allow"]
    return "" if a["long"] and a["short"] else "long" if a["long"] else "short" if a["short"] else ""


def suffix(acc, strat=None) -> str:
    """Tillegg til heartbeat-svaret: ";bias=LONG;only=long". Tomt for kontoer uten filter."""
    d = decision(acc, strat)
    if not d:
        return ""
    o = only(d)
    return f";bias={'STALE' if d['stale'] else d['label']}" + (f";only={o}" if o else "")


def note_ea(strat, flag: str) -> None:
    """EA-en melder om InpNewsBias er paa (nb=1/0). Lagres for /status."""
    if not strat or flag not in ("0", "1"):
        return
    key = f"newsbias_ea:{strat.id}"
    if get_setting(key) != flag:
        set_setting(key, flag)


def ea_flag(strat) -> str | None:
    return get_setting(f"newsbias_ea:{strat.id}")


def _hm(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        from zoneinfo import ZoneInfo
        t = datetime.fromisoformat(iso)
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        return t.astimezone(ZoneInfo("Europe/Oslo")).strftime("%H:%M")
    except Exception:
        return ""


ICON = {"LONG": "🟢", "SHORT": "🔴", "NEUTRAL": "⚪"}


def ea_warning(acc, strat) -> str:
    """Advarsel i /status hvis EA-en paa en filterkonto ikke har InpNewsBias = true."""
    if getattr(acc, "news_bias", "") == "filter" and ea_flag(strat) == "0":
        return "   ⚠️ InpNewsBias er AV i EA-en: handler begge veier"
    return ""


def _dir(o: str) -> str:
    return "bare longs" if o == "long" else "bare shorts" if o == "short" else "begge veier"


def status_lines(acc) -> list[str]:
    """Linjer til /status for en konto med filteret (Williams oppsett 07.12.2026)."""
    d = decision(acc)
    if not d:
        return []
    out = ["🧭 Nyhets-BIAS: "]
    if d["stale"]:
        out += ["⚠️ utdatert", "      SMT-EMA: begge veier"]
    else:
        sc = f" ({d['score']:+.2f})".replace(".", ",") if isinstance(d["score"], (int, float)) else ""
        since = _hm(d["since"])
        out += [f"{ICON.get(d['label'], '')} <b>{d['label']}</b>{sc}" + (f" siden {since}" if since else ""),
                f"      SMT-EMA: {_dir(only(d))}"]
    out.append("")
    lk = d.get("locked")
    if lk:
        from app.intel import service
        ll = str(lk.get("label") or "NEUTRAL").upper()
        lo = only({"allow": service.allow_for(ll, False, mode="filter")[0]})
        out += [f"      NY-OD (låst {_hm(lk.get('locked_at'))}): ", f"{ICON.get(ll, '')} {ll} · {_dir(lo)}"]
    else:
        out += ["      NY-OD: ", "låses 09:00 NY (15:00 norsk tid)"]
    return out


def overview_line(acc) -> str:
    """Én kort linje til oversikten i /status."""
    d = decision(acc)
    if not d:
        return ""
    if d["stale"]:
        return "   🧭 BIAS: ⚠️ utdatert · begge veier"
    o = only(d)
    return (f"   🧭 BIAS: {ICON.get(d['label'], '')} {d['label']} · "
            + _dir(o))


def trade_lines(acc, strat) -> str:
    """BIAS i «TRADE TATT»-meldingen på en filterkonto (Williams oppsett 08.12.2026)."""
    d = decision(acc, strat)
    if not d:
        return ""
    if d["stale"]:
        return "🧭 Nyhets-BIAS: \n⚠️ utdatert\n -Kan trade begge veier"
    sc = f" ({d['score']:+.2f})".replace(".", ",") if isinstance(d["score"], (int, float)) else ""
    since = _hm(d["since"])
    o = only(d)
    rule = " -Bare longs" if o == "long" else " -Bare shorts" if o == "short" else " -Kan trade begge veier"
    lines = [f"🧭 Nyhets-BIAS ({d['src']}): ",
             f"{ICON.get(d['label'], '')} {d['label']}{sc}" + (f" siden {since} " if since else ""), rule]
    return "\n".join(lines + [f"• {html.escape(str(r))}" for r in d.get("reasons") or []])
