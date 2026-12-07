"""/biastreff: hvilke deler av nyhets-BIAS-en treffer faktisk markedet, og hvilke kilder?

Bygger på BIAS-loggen (bias_snapshot, hvert 2. minutt, med NQ/ES-pris) og nyhetene (intel_item).
Tre spørsmål, så BIAS-en kan forbedres med tall i stedet for magefølelse:

1. Delene: når marked, nyheter, kalender, Haiku, regler uten Haiku og samlet score peker en vei
   (|verdi| >= 0,10), går NAS100 samme vei neste 60 minutter og frem til dagens slutt (22:15 norsk tid)?
   Én måling per halvtime, så samme time ikke telles 15 ganger.
2. Kildene: for hver nyhetskilde, går NAS100 samme vei som nyhetens score de neste 60 minuttene?
   (Nyheter lagres i 30 dager, så dette er alltid de siste 30 dagene eller mindre.)
3. Kontoene: konto 3 (med BIAS-filter) mot konto 1 og 2 (uten), i R.

Prisene er Yahoo-futures som oppdateres ca. hvert 5. minutt, så tallene er grove for korte vinduer.
Ingenting her påvirker ordreflyten: modulen leser bare tabellene.
"""
import bisect
import html
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import SessionLocal
from app.intel.biasstats import OSLO, _aware, trades
from app.models import BiasSnapshot, IntelItem

UTC = timezone.utc
MIN_ABS = 0.10          # delen må peke tydelig en vei for å telle
NEWS_MIN_ABS = 0.20     # nyheten må ha en tydelig score
HORIZON = timedelta(minutes=60)
SLACK = timedelta(minutes=15)  # pris må finnes innen 15 min etter målepunktet
MIN_N = 20              # under dette står det «for lite data»
PARTS = (("Samlet score", "score"), ("Regler uten Haiku", "quant"), ("Marked", "market"),
         ("Nyheter", "news"), ("Kalender", "calendar"), ("Haiku (AI)", "ai"))


class Prices:
    """Prisserie for ett symbol fra BIAS-loggen."""

    def __init__(self, rows: list[tuple[datetime, float, str]]):
        rows = sorted(rows)
        self.t = [r[0] for r in rows]
        self.p = [r[1] for r in rows]
        self.last = {r[2]: r[1] for r in rows}  # siste pris per handelsdag

    def at(self, when: datetime) -> float | None:
        """Første pris ved eller etter tidspunktet (innen SLACK)."""
        i = bisect.bisect_left(self.t, when)
        if i < len(self.t) and self.t[i] - when <= SLACK:
            return self.p[i]
        return None

    def close(self, day: str) -> float | None:
        """Siste pris i handelsdagen."""
        return self.last.get(day)


def load(since: datetime, now: datetime, symbol: str = "NAS100") -> tuple[list[BiasSnapshot], Prices]:
    with SessionLocal() as s:
        rows = list(s.scalars(select(BiasSnapshot).where(BiasSnapshot.symbol == symbol, BiasSnapshot.at >= since,
                                                         BiasSnapshot.at <= now).order_by(BiasSnapshot.at)))
        s.expunge_all()
    prices = Prices([(_aware(r.at), r.price, r.day) for r in rows if r.price])
    return rows, prices


def _ret_bp(a: float | None, b: float | None) -> float | None:
    return None if not a or not b else (b / a - 1) * 1e4


def samples(rows: list[BiasSnapshot], prices: Prices) -> list[dict]:
    """Én måling per halvtime: delene + NAS-bevegelse neste 60 min og til dagens slutt (bp)."""
    out, seen = [], set()
    for r in rows:
        at = _aware(r.at)
        slot = (at.year, at.month, at.day, at.hour, at.minute // 30)
        if slot in seen or not r.price:
            continue
        seen.add(slot)
        d = {k: getattr(r, k) for _, k in PARTS}
        d.update(at=at, day=r.day, label=r.label,
                 h60=_ret_bp(r.price, prices.at(at + HORIZON)), close=_ret_bp(r.price, prices.close(r.day)))
        out.append(d)
    return out


def hit(ss: list[dict], key: str, horizon: str) -> tuple[int, float | None, float | None]:
    """(antall, treff %, snitt bp i pekt retning). Positivt bp = delen tjente penger."""
    xs = [(s[key], s[horizon]) for s in ss if s.get(key) is not None and abs(s[key]) >= MIN_ABS
          and s.get(horizon) is not None and s[horizon] != 0]
    if not xs:
        return 0, None, None
    hits = sum(1 for v, r in xs if (v > 0) == (r > 0))
    edge = sum((1 if v > 0 else -1) * r for v, r in xs) / len(xs)
    return len(xs), hits / len(xs) * 100, edge


def label_hits(ss: list[dict], horizon: str = "close") -> tuple[int, float | None]:
    xs = [s for s in ss if s["label"] in ("LONG", "SHORT") and s.get(horizon)]
    if not xs:
        return 0, None
    return len(xs), sum(1 for s in xs if (s["label"] == "LONG") == (s[horizon] > 0)) / len(xs) * 100


def sources(prices: Prices, since: datetime, now: datetime) -> list[tuple[str, int, float, float]]:
    """[(kilde, antall, treff %, snitt bp)] for nyheter med |score_nq| >= 0,20, sortert best først."""
    with SessionLocal() as s:
        items = list(s.scalars(select(IntelItem).where(IntelItem.published_at >= since,
                                                       IntelItem.published_at <= now - HORIZON)))
        s.expunge_all()
    by: dict[str, list[tuple[float, float]]] = {}
    for i in items:
        v = i.score_nq or 0.0
        if abs(v) < NEWS_MIN_ABS:
            continue
        t = _aware(i.published_at)
        r = _ret_bp(prices.at(t), prices.at(t + HORIZON))
        if r is None or r == 0:
            continue
        by.setdefault(i.source_name or i.source, []).append((v, r))
    out = []
    for name, xs in by.items():
        hits = sum(1 for v, r in xs if (v > 0) == (r > 0))
        edge = sum((1 if v > 0 else -1) * r for v, r in xs) / len(xs)
        out.append((name, len(xs), hits / len(xs) * 100, edge))
    return sorted(out, key=lambda x: (-(x[1] >= 5), -x[2], -x[1]))


def accounts(since: datetime | None, now: datetime) -> list[tuple[str, int, float]]:
    """[(kontonavn, trades, sum R)] for alle kontoer med trades i perioden."""
    from app import registry
    reg = registry.get()
    by: dict[str, list[float]] = {}
    for t in trades(since, now):
        strat = reg.strategy(t["strategy"]) if t.get("strategy") else None
        acc = reg.account(strat.account_id) if strat else None
        name = (acc.name + (" (BIAS-filter)" if acc.news_bias == "filter" else "")) if acc else "Ukjent"
        by.setdefault(name, []).append(t["r"])
    return sorted(((n, len(rs), sum(rs)) for n, rs in by.items()), key=lambda x: x[0])


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x:.0f} %"


def _bp(x: float | None) -> str:
    return "–" if x is None else f"{x:+.0f} bp".replace("-", "−")


def report_text(now: datetime | None = None, days: int = 30) -> str:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    rows, prices = load(since, now)
    ss = samples(rows, prices)
    head = [f"🎯 <b>BIAS-TREFF</b> · siste {days} dager (NAS100)",
            "<i>Treff = NAS gikk samme vei som delen pekte. 50 % = myntkast. bp = snittbevegelse i pekt retning.</i>"]
    if not ss:
        return "\n".join(head + ["", "Ingen BIAS-logg med pris ennå. Den fylles hvert 2. minutt på hverdager."])
    parts = ["\n".join(head)]

    lines = ["<b>Delene</b> (60 min · til dagens slutt)"]
    ranked = []
    for name, key in PARTS:
        n1, h1, e1 = hit(ss, key, "h60")
        n2, h2, e2 = hit(ss, key, "close")
        if n1 or n2:
            ranked.append((h2 if h2 is not None else -1, name, n1, h1, e1, n2, h2, e2))
    for _, name, n1, h1, e1, n2, h2, e2 in sorted(ranked, reverse=True):
        lines.append(f"{name}: {_pct(h1)} ({n1}) · {_pct(h2)} ({n2}) · {_bp(e2)}")
    n, h = label_hits(ss)
    if n:
        lines.append(f"LONG/SHORT-merkelappen til dagens slutt: {_pct(h)} ({n})")
    parts.append("\n".join(lines))

    src = sources(prices, since, now)
    if src:
        good = [x for x in src if x[1] >= 5]
        sl = ["<b>Kildene</b> (60 min etter nyheten, minst 5 nyheter)"]
        for name, k, hr, e in good[:5]:
            sl.append(f"👍 {html.escape(name)}: {hr:.0f} % ({k}) · {_bp(e)}")
        for name, k, hr, e in [x for x in good[5:] if x[2] < 50][-3:]:
            sl.append(f"👎 {html.escape(name)}: {hr:.0f} % ({k}) · {_bp(e)}")
        if not good:
            sl.append("For få nyheter per kilde ennå.")
        parts.append("\n".join(sl))

    acc = accounts(since, now)
    if acc:
        al = ["<b>Kontoene</b> (lukkede trades i perioden)"]
        for name, k, r in acc:
            al.append(f"{html.escape(name)}: {k} trades · sum {r:+.1f} R".replace("-", "−"))
        parts.append("\n".join(al))

    note = "<i>Hold vekter og terskel i ro til det er nok data. Del som treffer under 50 % over tid bør vektes ned.</i>"
    if len(ss) < MIN_N * 3:
        note += f"\n<i>For lite data ennå ({len(ss)} målinger). Vent noen uker.</i>"
    parts.append(note)
    return "\n\n".join(parts)[:3900]
