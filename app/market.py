"""Åpningstider per bot. EA/MT5-varsler (OFFLINE/ONLINE, Algo av, megler borte) sendes bare når boten
faktisk kan handle.

Indeks-CFD (NAS100/US500) følger CME: søndag–fredag 18:00–17:00 NY-tid, med pause 17–18 hver dag,
helligdager og korte dager. Krypto er åpent hele døgnet, hele uka.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
CRYPTO = ("BTC", "ETH")
ALWAYS = 1e9  # «har vært åpent lenge»


def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(y, month, day + 1)


def _nth(y: int, month: int, weekday: int, n: int) -> date:
    first = date(y, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _observed(d: date) -> date:
    return d + timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))


@lru_cache(maxsize=8)
def holidays(y: int) -> tuple[frozenset, frozenset]:
    """(stengt hele dagen, stenger 13:00 NY) for året."""
    closed = {_easter(y) - timedelta(days=2), _observed(date(y, 12, 25))}
    if date(y, 1, 1).weekday() != 5:  # nyttårsdag på lørdag flyttes ikke
        closed.add(_observed(date(y, 1, 1)))
    thanksgiving = _nth(y, 11, 3, 4)
    memorial = date(y, 5, 31) - timedelta(days=date(y, 5, 31).weekday())
    early = {_nth(y, 1, 0, 3), _nth(y, 2, 0, 3), memorial, _observed(date(y, 6, 19)),
             date(y, 7, 3), _observed(date(y, 7, 4)), _nth(y, 9, 0, 1),
             thanksgiving, thanksgiving + timedelta(days=1), date(y, 12, 24)}
    return frozenset(closed), frozenset(early - closed)


def index_open_secs(now: datetime) -> float:
    """Sekunder siden indeksmarkedet åpnet for denne handelsdagen (18:00 NY kvelden før). 0 = stengt."""
    ny = now.astimezone(NY)
    if ny.hour == 17:
        return 0.0
    day = ny.date() + timedelta(days=1 if ny.hour >= 18 else 0)  # handelsdagen økten hører til
    closed, early = holidays(day.year)
    if day.weekday() >= 5 or day in closed or (day in early and day == ny.date() and ny.hour >= 13):
        return 0.0
    start = datetime.combine(day - timedelta(days=1), time(18), tzinfo=NY)
    return max(1.0, now.timestamp() - start.timestamp())


def open_secs(symbols, now: datetime | None = None) -> float:
    """Hvor lenge markedet til en bot har vært åpent (sek). 0 = stengt: ingen EA/MT5-varsler."""
    if any(str(s).upper().startswith(CRYPTO) for s in symbols or ()):
        return ALWAYS
    return index_open_secs(now or datetime.now(timezone.utc))
