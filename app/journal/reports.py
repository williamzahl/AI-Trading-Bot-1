"""/journal, /mangler, 22:00-listen og ukesrapporten."""
from collections import defaultdict
from datetime import timedelta

from app.journal import store, texts as T
from app.journal.bot import esc, money


def _line(t) -> str:
    icon = {"done": "✅", "skipped": "⏭"}.get(t.jstate, "🔴" if t.loser else "📝")
    when = store.oslo(t.closed_at)
    return f"{icon} #{t.id} {when.strftime('%d.%m %H:%M') if when else ''} {esc(t.symbol)} {esc(t.side)} {money(t)}"


def _buttons(trades) -> list:
    todo = [t for t in trades if t.jstate in store.OPEN_STATES][:8]
    rows, row = [], []
    for t in todo:
        row.append({"text": f"📝 #{t.id}", "callback_data": f"j:{t.id}:start"})
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def today_text() -> tuple[str, list]:
    today = store.now_utc().astimezone(store.OSLO).date()
    trades = store.closed_between(*store.oslo_day_bounds(today))
    if not trades:
        return "📒 Ingen lukkede trades i dag.", []
    pnl = sum(t.pnl or 0 for t in trades)
    done = sum(t.jstate == "done" for t in trades)
    head = f"📒 <b>I dag</b>: {len(trades)} trades, P/L {pnl:+.2f}, {done} journalført\n"
    return head + "\n".join(_line(t) for t in trades), _buttons(trades)


def missing_text(evening: bool = False) -> tuple[str, list]:
    rows = store.missing()
    if not rows:
        return "✅ Alle trades er journalført.", []
    losers = sum(t.loser for t in rows)
    head = ("🌙 <b>Mangler journal i kveld</b>" if evening else "📝 <b>Mangler journal</b>") + \
           f": {len(rows)}" + (f" (🔴 {losers} tapere)" if losers else "") + "\n"
    return head + "\n".join(_line(t) for t in rows[-25:]), _buttons(rows)


def _wr(trades) -> str:
    if not trades:
        return "-"
    w = sum((t.pnl or 0) > 0 for t in trades)
    return f"{w / len(trades) * 100:.0f} % ({w}/{len(trades)})"


def weekly_text(now=None) -> str:
    now = now or store.now_utc()
    today = now.astimezone(store.OSLO).date()
    monday = today - timedelta(days=today.weekday())
    start, _ = store.oslo_day_bounds(monday)
    end = store.oslo_day_bounds(today)[1]
    trades = store.closed_between(start, end)
    head = f"📊 <b>Ukesrapport</b> {monday.strftime('%d.%m')}–{today.strftime('%d.%m')}\n"
    if not trades:
        return head + "Ingen lukkede trades denne uka."
    pnl = sum(t.pnl or 0 for t in trades)
    done = sum(t.jstate == "done" for t in trades)
    j = [t for t in trades if t.followed_plan is not None]  # har svart på journalen (ferdig eller på vei)
    out = [head + f"{len(trades)} trades · P/L {pnl:+.2f} · vinn-rate {_wr(trades)} · journalført {done}/{len(trades)}"]

    yes = [t for t in j if t.followed_plan is True]
    no = [t for t in j if t.followed_plan is False]
    out.append("<b>Fulgte planen</b>\n"
               f"Ja: vinn-rate {_wr(yes)}, P/L {sum(t.pnl or 0 for t in yes):+.2f}\n"
               f"Nei: vinn-rate {_wr(no)}, P/L {sum(t.pnl or 0 for t in no):+.2f}")

    def by(key, labels):
        g = defaultdict(list)
        for t in j:
            g[getattr(t, key) or "?"].append(t)
        lines = sorted(((sum(t.pnl or 0 for t in v), k, v) for k, v in g.items()), reverse=True)
        return "\n".join(f"{esc(T.label(labels, k))}: {p:+.2f} ({len(v)} trades, vinn {_wr(v)})" for p, k, v in lines) or "-"

    out.append("<b>P/L per følelse</b>\n" + by("emotion", T.EMOTIONS))
    out.append("<b>P/L per setup</b>\n" + by("setup", T.SETUPS))
    broke = defaultdict(int)
    for t in j:
        if t.broke and t.broke != "none":
            broke[t.broke] += 1
    if broke:
        out.append("<b>Sjekkpunkt brutt oftest</b>\n" + "\n".join(
            f"{esc(T.check_no(k))}: {n}" for k, n in sorted(broke.items(), key=lambda x: -x[1])))

    worst = sorted((t for t in trades if t.loser), key=lambda t: t.pnl)[:3]
    if worst:
        lines = []
        for t in worst:
            note = t.wrong or t.notes or ("(ikke journalført)" if t.jstate != "done" else "")
            nxt = f"\n   → {esc(t.differently)}" if t.differently else ""
            lines.append(f"🔴 #{t.id} {esc(t.symbol)} {esc(t.side)} {money(t)}\n   {esc(note[:300])}{nxt}")
        out.append("<b>Verste trades</b>\n" + "\n".join(lines))
    miss = [t for t in trades if t.jstate in store.OPEN_STATES]
    if miss:
        out.append(f"⚠️ {len(miss)} trades mangler fortsatt journal: /mangler")
    return "\n\n".join(out)
