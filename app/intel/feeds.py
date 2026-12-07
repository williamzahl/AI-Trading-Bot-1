"""Gratis nyhetskilder (RSS/JSON) og henting av dem.

Alle kilder er gratis og uten nøkkel. X/Twitter og Truth Social sitt offisielle
API koster penger, så Trump-poster hentes fra et gratis arkiv (trumpstruth.org)
og Google News-søk som fanger opp det mediene skriver om postene i løpet av minutter.
Legg til eller fjern kilder i SOURCES.
"""
import asyncio
import os
import hashlib
import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import httpx
from defusedxml import ElementTree as ET

log = logging.getLogger("smt-bot")
UA = {"User-Agent": "Mozilla/5.0 (compatible; FundamentalIntel/1.0)"}


FAST = int(os.getenv("INTEL_FAST_SECONDS", "30"))       # Trump, Fed, Det hvite hus
GNEWS_EVERY = int(os.getenv("INTEL_GNEWS_SECONDS", "600"))  # hvert Google News-søk (spres utover)


def gnews(q: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(q + ' when:1d')}&hl=en-US&gl=US&ceid=US:en"


@dataclass
class Source:
    id: str
    name: str
    url: str
    weight: float = 1.0      # viktighet: ganges med nyhetsscoren
    priority: bool = False   # kan gi breaking-varsel alene
    kind: str = "rss"        # rss | fedreg
    every: int = 120         # sekunder mellom hver sjekk (Google News: sjeldnere for å unngå 429)
    offset: int = 0          # forskyvning av første sjekk (sekunder)


SOURCES: list[Source] = [
    # Trump: Truth Social-arkiv + mediedekning av postene
    Source("trump", "Trump (Truth Social)", "https://trumpstruth.org/feed", 1.5, True, every=FAST),
    Source("trump_news", "Trump i media", gnews('Trump "Truth Social" (tariff OR stocks OR China OR Fed OR chips)'), 1.0, True),
    Source("whitehouse", "Det hvite hus", "https://www.whitehouse.gov/presidential-actions/feed/", 1.3, True, every=FAST),
    # Elon Musk (X): X sitt API koster penger og Nitter/xcancel blir stengt jevnlig, så hovedkilden er
    # Google News-søk på det mediene skriver om postene hans (typisk 5-20 min forsinkelse).
    # Sett INTEL_MUSK_RSS til en RSS-bro (f.eks. https://xcancel.com/elonmusk/rss) for direkte poster.
    Source("musk_news", "Elon Musk (X) i media",
           gnews('"Elon Musk" (posted OR wrote OR tweet OR "on X") (Tesla OR tariffs OR Trump OR AI OR stocks OR DOGE OR Fed)'),
           1.0, True),
    # Øvrige VIP-er: finansminister, handelsminister, Dimon, Jensen Huang
    Source("vip_news", "VIP-uttalelser",
           gnews('("Treasury Secretary" OR Bessent OR "Commerce Secretary" OR Lutnick OR "Jamie Dimon" OR "Jensen Huang") '
                 '(says OR said OR warns OR announces)'), 1.0, True),
    # Regulering / eksportkontroll mot amerikansk teknologi
    Source("bis", "Federal Register (BIS)",
           "https://www.federalregister.gov/api/v1/documents.json?conditions[agencies][]=industry-and-security-bureau"
           "&order=newest&per_page=20", 1.3, True, "fedreg", every=300),
    Source("export_news", "Eksportkontroll/chips", gnews('export controls (Nvidia OR chips OR semiconductor OR AMD)'), 1.2, True),
    Source("tariff_news", "Toll", gnews('tariffs (Nasdaq OR stocks OR tech OR semiconductors)'), 1.2, True),
    Source("antitrust", "Antitrust/regulering",
           gnews('(antitrust OR FTC OR DOJ OR "EU fine") (Apple OR Google OR Alphabet OR Meta OR Amazon OR Microsoft OR Nvidia)'), 1.0),
    # Fed og makro
    Source("fed", "Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml", 1.3, True, every=FAST),
    Source("fed_news", "Fed i media", gnews('(Powell OR FOMC OR "Fed officials") rates'), 1.0),
    # Storbanker
    Source("jpm", "JPMorgan", gnews('JPMorgan (strategist OR Dimon OR outlook) (stocks OR "S&P 500" OR Nasdaq)'), 1.0),
    Source("banks", "Wall Street-hus", gnews('(Goldman OR "Morgan Stanley" OR "Bank of America") strategist "S&P 500"'), 0.8),
    # Generelle markedsnyheter
    Source("cnbc", "CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html", 1.0),
    Source("cnbc_mkts", "CNBC Markets", "https://www.cnbc.com/id/20910258/device/rss/rss.html", 1.0),
    Source("marketwatch", "MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories", 1.0),
    Source("futures_news", "Futures i media", gnews('("Nasdaq futures" OR "stock futures" OR "S&P 500 futures")'), 1.0),
    Source("megacaps", "Megacaps", gnews('(Nvidia OR Apple OR Microsoft OR Alphabet OR Amazon OR Meta OR Tesla OR Broadcom) shares'), 0.8),
]

MUSK_RSS = os.getenv("INTEL_MUSK_RSS", "").strip()
if MUSK_RSS:
    SOURCES.insert(0, Source("musk", "Elon Musk (X)", MUSK_RSS, 1.2, True, every=60))

FAST_GNEWS = ("trump_news", "musk_news")  # VIP-er: Google-søket kjøres dobbelt så ofte

for _i, _s in enumerate(s for s in SOURCES if "news.google.com" in s.url):
    _s.every = GNEWS_EVERY // 2 if _s.id in FAST_GNEWS else GNEWS_EVERY
    _s.offset = _i * 67  # spre Google-kallene utover (ca. ett kall i minuttet)


# Google News gir mange små nettsteder (blogger, innholdsfarmer). Kjente utgivere får full vekt,
# ukjente får lavere vekt slik at de ikke styrer bias eller gir varsler alene.
TRUSTED = ("reuters", "bloomberg", "cnbc", "wall street journal", "wsj", "financial times", "ft.com", "marketwatch",
           "associated press", "ap news", "barron", "yahoo finance", "fox business", "new york times", "washington post",
           "axios", "politico", "the information", "nikkei", "south china morning post", "scmp", "investing.com",
           "business insider", "fortune", "the guardian", "bbc", "cnn", "nbc", "abc news", "cbs news", "semafor",
           "the hill", "seeking alpha", "forbes", "the economist", "kitco", "fxstreet", "federal reserve", "white house")
UNKNOWN_OUTLET = float(os.getenv("INTEL_UNKNOWN_OUTLET_WEIGHT", "0.5"))


def outlet(title: str) -> str | None:
    m = re.search(r"\s+-\s+([^-]{2,60})$", title or "")
    return m.group(1).strip() if m else None


def outlet_factor(source_url: str, title: str) -> float:
    if "news.google.com" not in source_url:
        return 1.0
    o = (outlet(title) or "").lower()
    return 1.0 if any(t in o for t in TRUSTED) else UNKNOWN_OUTLET


@dataclass
class RawItem:
    source: Source
    title: str
    summary: str
    url: str
    published_at: datetime

    @property
    def key(self) -> str:
        return item_key(self.title)


def item_key(title: str) -> str:
    t = re.sub(r"\s+-\s+[^-]{2,60}$", "", title)  # Google News: "Tittel - Utgiver"
    t = re.sub(r"[^a-z0-9 ]", "", t.lower())
    return hashlib.sha1(re.sub(r"\s+", " ", t).strip().encode()).hexdigest()


def clean(text: str | None, limit: int = 1000) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()[:limit]


def _date(s: str | None) -> datetime:
    if s:
        try:
            d = parsedate_to_datetime(s)
        except (TypeError, ValueError):
            try:
                d = datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                d = None
        if d:
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_rss(src: Source, body: bytes) -> list[RawItem]:
    root = ET.fromstring(body)
    out = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        f = {}
        for c in el:
            name = _local(c.tag)
            if name == "link" and c.get("href"):
                f.setdefault("link", c.get("href"))
            elif c.text:
                f.setdefault(name, c.text)
        title = clean(f.get("title"), 500)
        summary = clean(f.get("description") or f.get("summary") or f.get("content"))
        if not title or title.lower().startswith("[no title]"):
            title = summary[:300]  # Truth Social-poster har ofte ingen tittel
        if not title:
            continue
        date = f.get("pubDate") or f.get("published") or f.get("updated") or f.get("date")
        out.append(RawItem(src, title, summary, (f.get("link") or "").strip(), _date(date)))
    return out


def parse_fedreg(src: Source, data: dict) -> list[RawItem]:
    out = []
    for d in data.get("results", []):
        out.append(RawItem(src, clean(d.get("title"), 500), clean(d.get("abstract")),
                           d.get("html_url") or "", _date(d.get("publication_date"))))
    return out


class RateLimited(Exception):
    def __init__(self, retry_after: int | None):
        super().__init__(f"429 Too Many Requests (venter {retry_after or 'auto'} s)")
        self.retry_after = retry_after


async def fetch_source(client: httpx.AsyncClient, src: Source) -> tuple[list[RawItem], str | None]:
    try:
        r = await client.get(src.url, headers=UA, timeout=15, follow_redirects=True)
        if r.status_code == 429:
            ra = r.headers.get("retry-after", "")
            raise RateLimited(int(ra) if ra.isdigit() else None)
        r.raise_for_status()
        items = parse_fedreg(src, r.json()) if src.kind == "fedreg" else parse_rss(src, r.content)
        return items, None
    except RateLimited as e:
        _backoff(src, e.retry_after)
        return [], str(e)
    except Exception as e:  # én død kilde skal aldri stoppe resten
        return [], f"{type(e).__name__}: {str(e)[:120]}"


# ---------------- tidsplan per kilde ----------------
# Hver kilde har sitt eget intervall. Ved 429 dobles ventetiden (maks 1 time),
# og den går tilbake til normalt etter første vellykkede kall.

_next: dict[str, datetime] = {}
_penalty: dict[str, int] = {}


def _backoff(src: Source, retry_after: int | None = None) -> None:
    wait = max(retry_after or 0, min(3600, max(src.every, 300) * 2 ** _penalty.get(src.id, 0)))
    _penalty[src.id] = _penalty.get(src.id, 0) + 1
    _next[src.id] = datetime.now(timezone.utc) + timedelta(seconds=wait)


def due(now: datetime | None = None, sources: list[Source] | None = None) -> list[Source]:
    now = now or datetime.now(timezone.utc)
    out = []
    for s in sources or SOURCES:
        if s.id not in _next:
            _next[s.id] = now + timedelta(seconds=s.offset)
        if now >= _next[s.id]:
            out.append(s)
    return out


def _done(src: Source, ok: bool, now: datetime) -> None:
    if ok:
        _penalty.pop(src.id, None)
        _next[src.id] = now + timedelta(seconds=src.every)
    elif src.id not in _penalty or _next.get(src.id, now) <= now:
        _next[src.id] = now + timedelta(seconds=max(src.every, 120))  # vanlig feil: prøv igjen litt senere


async def fetch_all(sources: list[Source] | None = None) -> tuple[list[RawItem], dict[str, str | None]]:
    """Henter kildene som står for tur (eller alle oppgitte kilder)."""
    now = datetime.now(timezone.utc)
    sources = sources or due(now)
    if not sources:
        return [], {}
    async with httpx.AsyncClient() as client:
        res = await asyncio.gather(*(fetch_source(client, s) for s in sources))
    items, status = [], {}
    for src, (its, err) in zip(sources, res):
        items.extend(its)
        status[src.id] = err or f"ok ({len(its)})"
        _done(src, not err, now)
        if err:
            log.info("Intel-kilde %s feilet: %s", src.id, err)
    return items, status
