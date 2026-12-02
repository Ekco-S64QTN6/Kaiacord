"""The daily brief, written from public news feeds.

Every bullet is a publisher's own headline and the opening of its own summary,
with the publisher named: nothing here is generated. The output is the Markdown
`utils.news.brief` reads.
"""
from __future__ import annotations

import html
import re
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from utils.news.brief import _salient

#: (section, publisher, feed). Sections appear in the brief in this order, and a
#: publisher listed earlier in a section breaks ties there.
FEEDS: Tuple[Tuple[str, str, str], ...] = (
    ("GENERAL_NEWS", "BBC News", "https://feeds.bbci.co.uk/news/rss.xml"),
    ("GENERAL_NEWS", "NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("US_POLITICS", "NPR", "https://feeds.npr.org/1014/rss.xml"),
    ("US_POLITICS", "The New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/Politics.xml"),
    ("US_POLITICS", "The Guardian", "https://www.theguardian.com/us-news/us-politics/rss"),
    ("GLOBAL_GEOPOLITICS", "BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("GLOBAL_GEOPOLITICS", "Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("GLOBAL_GEOPOLITICS", "The New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"),
    ("CULTURE_AND_ENTERTAINMENT", "The Guardian", "https://www.theguardian.com/culture/rss"),
    ("CULTURE_AND_ENTERTAINMENT", "NPR", "https://feeds.npr.org/1008/rss.xml"),
    ("CULTURE_AND_ENTERTAINMENT", "BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"),
    ("SCIENCE_AND_HEALTH", "BBC News", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"),
    ("SCIENCE_AND_HEALTH", "NPR", "https://feeds.npr.org/1128/rss.xml"),
    ("SCIENCE_AND_HEALTH", "The Guardian", "https://www.theguardian.com/science/rss"),
    ("SCIENCE_AND_HEALTH", "NASA", "https://www.nasa.gov/news-release/feed/"),
    ("BUSINESS_AND_ECONOMY", "BBC News", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("BUSINESS_AND_ECONOMY", "The New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml"),
    ("BUSINESS_AND_ECONOMY", "The Guardian", "https://www.theguardian.com/business/rss"),
    ("TECHNOLOGY_AND_INFRASTRUCTURE", "Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
    ("TECHNOLOGY_AND_INFRASTRUCTURE", "The Verge", "https://www.theverge.com/rss/index.xml"),
    ("TECHNOLOGY_AND_INFRASTRUCTURE", "TechCrunch", "https://techcrunch.com/feed/"),
    ("TECHNOLOGY_AND_INFRASTRUCTURE", "Phoronix", "https://www.phoronix.com/rss.php"),
    ("SECURITY_INCIDENTS", "BleepingComputer", "https://www.bleepingcomputer.com/feed/"),
    ("SECURITY_INCIDENTS", "The Record", "https://therecord.media/feed/"),
    ("SECURITY_INCIDENTS", "The Hacker News", "https://thehackernews.com/feeds/posts/default"),
    ("SECURITY_INCIDENTS", "Krebs on Security", "https://krebsonsecurity.com/feed/"),
    ("HACKER_CULTURE", "404 Media", "https://www.404media.co/rss/"),
    ("HACKER_CULTURE", "Hackaday", "https://hackaday.com/blog/feed/"),
    ("HACKER_CULTURE", "Hacker News", "https://hnrss.org/frontpage?points=200"),
)
SECTIONS: Tuple[str, ...] = tuple(dict.fromkeys(s for s, _, _ in FEEDS))

#: TechCrunch answers a browser string with 403 and a feed reader with the feed.
USER_AGENT = "feed-reader/1.0"
TIMEOUT_S = 20
MAX_FEED_BYTES = 4_000_000
#: The brief is filed once a day; a little over a day so nothing falls between two.
WINDOW = timedelta(hours=28)
PER_SECTION = 6
PER_SOURCE = 3
SUMMARY_CHARS = 280
#: Two headlines sharing this many uncommon words, a name among them, are one story.
SAME_STORY = 3

#: Not a report of something that happened.
_NOT_NEWS = re.compile(
    r"\b(?:quiz|crossword|podcast|newsletter|horoscope|opinion|editorial|sponsored|webinar|giveaway|coupon|promo codes?"
    r"|best (?:black friday|cyber monday|deals)|black friday|cyber monday|gift guide|deals?\s+(?:of|on|for)|% off"
    r"|as it happened|in pictures|photos? of the (?:day|week)|watch:|listen:|video:|live updates?|links? for"
    r"|hackaday (?:links|podcast)|week in (?:security|review)|stormcast)\b"
    r"|\breview\s*[–—-]|\s[–—-]\s*(?:live|video|review)\b|\b(?:live|watch|listen|review|photos?):"
    r"|\$\d+ off\b|^['\"‘“].{0,40}['\"’”]\s+review\b", re.I)


@dataclass(frozen=True)
class Item:
    section: str
    source: str
    title: str
    summary: str
    published: datetime
    rank: int                       # its place in its own feed: the publisher's order


def _text(raw: Optional[str]) -> str:
    """A feed field as one plain line."""
    s = html.unescape(raw or "")
    s = re.sub(r"<(?:br|/p|/li|/h\d)[^>]*>", " ", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\s+", " ", s.replace("​", "").replace("\xa0", " ")).strip()


_ABBREV = re.compile(r"(?:\b(?:[A-Z]|Mr|Mrs|Ms|Dr|St|Gov|Sen|Rep|Gen|Lt|Col|Jr|Sr|Inc|Corp|Ltd|Co|vs|No|[ap]\.m)|\b[A-Z]\.[A-Z])\.$")


def opening(text: str, limit: int = SUMMARY_CHARS) -> str:
    """The whole sentences a summary opens on, up to `limit` characters; "" when
    even the first one does not fit (a cut sentence reads as a claim it isn't)."""
    out: List[str] = []
    sentence = ""
    for part in re.split(r"(?<=[.!?])(?=\s)", text):
        sentence += part
        stripped = sentence.strip()
        if _ABBREV.search(stripped):
            continue
        if not re.search(r"[.!?]['\"’”)]*$", stripped) or re.search(r"(?:…|\.\.\.)$", stripped):
            break
        if len(" ".join(out + [stripped])) > limit:
            break
        out.append(stripped)
        sentence = ""
    return " ".join(out)


def _when(raw: Optional[str]) -> Optional[datetime]:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        at = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        try:
            at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def parse(data: bytes, section: str, source: str) -> List[Item]:
    """The dated stories in one RSS or Atom feed."""
    if b"<!ENTITY" in data:
        raise ValueError("feed declares entities")
    root = ET.fromstring(data)
    items: List[Item] = []
    entries = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] in ("item", "entry")]
    for rank, entry in enumerate(entries):
        field: Dict[str, str] = {}
        for child in entry:
            name = child.tag.rsplit("}", 1)[-1]
            field.setdefault(name, "".join(child.itertext()))
        title = _text(field.get("title"))
        at = _when(field.get("pubDate") or field.get("published") or field.get("date") or field.get("updated"))
        if not title or at is None or _NOT_NEWS.search(title):
            continue
        body = _text(field.get("description") or field.get("summary") or field.get("content"))
        if source == "Hacker News":
            body = ""                       # its description is links and a score
        items.append(Item(section, source, title.rstrip(". "), opening(body), at, rank))
    return items


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        data = r.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("feed is larger than the limit")
    return data


def gather(fetcher: Callable[[str], bytes] = fetch,
           feeds: Iterable[Tuple[str, str, str]] = FEEDS) -> Tuple[List[Item], List[str]]:
    """Every feed's stories, and a line for each feed that could not be read."""
    feeds = list(feeds)

    def one(feed):
        section, source, url = feed
        try:
            return parse(fetcher(url), section, source), None
        except Exception as e:
            return [], f"{source} ({section}): {type(e).__name__}: {str(e)[:120]}"

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(one, feeds))
    return [i for items, _ in results for i in items], [p for _, p in results if p]


def _names(title: str) -> Set[str]:
    return {w.lower() for w in re.findall(r"\b[A-Z][A-Za-z'’-]{2,}", title)}


def _same(a: Item, b: Item) -> bool:
    shared = _salient(a.title) & _salient(b.title)
    return len(shared) >= SAME_STORY and bool(shared & _names(a.title) & _names(b.title))


def choose(items: Iterable[Item], now: datetime) -> Dict[str, List[Item]]:
    """The stories for each section: what several publishers carry first, then each
    publisher's own order, every story once."""
    recent = [i for i in items if now - WINDOW <= i.published <= now + timedelta(hours=1)]
    carried = {i: len({o.source for o in recent if o.source != i.source and _same(i, o)}) for i in set(recent)}
    chosen: List[Item] = []
    out: Dict[str, List[Item]] = {}
    for section in SECTIONS:
        here = sorted((i for i in recent if i.section == section), key=lambda i: (-carried[i], i.rank))
        taken: List[Item] = []
        for item in here:
            if len(taken) >= PER_SECTION:
                break
            if sum(t.source == item.source for t in taken) >= PER_SOURCE:
                continue
            if any(_same(item, c) or item.title.lower() == c.title.lower() for c in chosen):
                continue
            taken.append(item)
            chosen.append(item)
        out[section] = taken
    return out


def bullet(item: Item) -> str:
    title = item.title if re.search(r"[.!?]['\"’”)]*$", item.title) else item.title + "."
    said = item.summary if item.summary and item.summary.lower().rstrip(".") != item.title.lower() else ""
    return f"- {title} {said}".rstrip() + f" - *{item.source}*"


#: The sections the overview opens with, one lead story each.
_LEADS = ("GENERAL_NEWS", "GLOBAL_GEOPOLITICS", "US_POLITICS", "BUSINESS_AND_ECONOMY",
          "TECHNOLOGY_AND_INFRASTRUCTURE", "SECURITY_INCIDENTS")


def write_brief(stories: Dict[str, List[Item]], date: str) -> str:
    leads = [stories[s][0] for s in _LEADS if stories.get(s)]
    summary = " ".join((i.title if re.search(r"[.!?]$", i.title) else i.title + ".") for i in leads)
    lines = [f"# NEWS_BRIEF: {date}", "", "## EXECUTIVE_SUMMARY", summary or "No verified developments today."]
    for section in SECTIONS:
        lines += ["", f"## {section}"]
        lines += [bullet(i) for i in stories.get(section, [])] or ["No verified developments today."]
    return "\n".join(lines) + "\n"
