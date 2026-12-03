"""Gratis nyhetskilder (RSS/JSON) og henting av dem.

Alle kilder er gratis og uten nøkkel. X/Twitter og Truth Social sitt offisielle
API koster penger, så Trump-poster hentes fra et gratis arkiv (trumpstruth.org)
og Google News-søk som fanger opp det mediene skriver om postene i løpet av minutter.
Legg til eller fjern kilder i SOURCES.
"""
import asyncio
import hashlib
import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import httpx
from defusedxml import ElementTree as ET

log = logging.getLogger("smt-bot")
UA = {"User-Agent": "Mozilla/5.0 (compatible; FundamentalIntel/1.0)"}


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


SOURCES: list[Source] = [
    # Trump: Truth Social-arkiv + mediedekning av postene
    Source("trump", "Trump (Truth Social)", "https://trumpstruth.org/feed", 1.5, True),
    Source("trump_news", "Trump i media", gnews('Trump "Truth Social" (tariff OR stocks OR China OR Fed OR chips)'), 1.3, True),
    Source("whitehouse", "Det hvite hus", "https://www.whitehouse.gov/presidential-actions/feed/", 1.3, True),
    # Regulering / eksportkontroll mot amerikansk teknologi
    Source("bis", "Federal Register (BIS)",
           "https://www.federalregister.gov/api/v1/documents.json?conditions[agencies][]=industry-and-security-bureau"
           "&order=newest&per_page=20", 1.3, True, "fedreg"),
    Source("export_news", "Eksportkontroll/chips", gnews('export controls (Nvidia OR chips OR semiconductor OR AMD)'), 1.2, True),
    Source("tariff_news", "Toll", gnews('tariffs (Nasdaq OR stocks OR tech OR semiconductors)'), 1.2, True),
    Source("antitrust", "Antitrust/regulering",
           gnews('(antitrust OR FTC OR DOJ OR "EU fine") (Apple OR Google OR Alphabet OR Meta OR Amazon OR Microsoft OR Nvidia)'), 1.0),
    # Fed og makro
    Source("fed", "Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml", 1.3, True),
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


async def fetch_source(client: httpx.AsyncClient, src: Source) -> tuple[list[RawItem], str | None]:
    try:
        r = await client.get(src.url, headers=UA, timeout=15, follow_redirects=True)
        r.raise_for_status()
        items = parse_fedreg(src, r.json()) if src.kind == "fedreg" else parse_rss(src, r.content)
        return items, None
    except Exception as e:  # én død kilde skal aldri stoppe resten
        return [], f"{type(e).__name__}: {str(e)[:120]}"


async def fetch_all(sources: list[Source] | None = None) -> tuple[list[RawItem], dict[str, str | None]]:
    sources = sources or SOURCES
    async with httpx.AsyncClient() as client:
        res = await asyncio.gather(*(fetch_source(client, s) for s in sources))
    items, status = [], {}
    for src, (its, err) in zip(sources, res):
        items.extend(its)
        status[src.id] = err or f"ok ({len(its)})"
        if err:
            log.info("Intel-kilde %s feilet: %s", src.id, err)
    return items, status
