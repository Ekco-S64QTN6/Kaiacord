"""Links whose page says nothing until a browser has run it.

X, Reddit and Instagram answer a plain request with status 200 and a page whose
whole text is the site's name; YouTube's is a title and a footer. Scraped as an
ordinary page each counts as read, and she is handed "X" as the post somebody
asked her about. A post is read from the endpoint that holds its text, a video
from the details in its page, and any other page with next to nothing on it is
one that did not load.

Nothing here fetches: `sources` says where to ask and how to read the answer,
`page_text` reads HTML, and `context_enricher` does the requests with its own
limits and address checks.
"""
from __future__ import annotations

import html as _html
import json
import re
from datetime import datetime
from typing import Callable, List, NamedTuple
from urllib.parse import parse_qs, quote, urlparse

#: X itself, and the mirrors people paste so that Discord shows the post.
_X_HOSTS = frozenset(
    "x.com twitter.com fixupx.com fxtwitter.com vxtwitter.com fixvx.com twittpr.com girlcockx.com".split())
_X_PATH = re.compile(r"^/(?:i/(?:web/)?status|[A-Za-z0-9_]{1,20}/status(?:es)?)/(\d{5,25})(?:/|$)")
_BSKY_PATH = re.compile(r"^/profile/([A-Za-z0-9.:_-]{3,253})/post/([A-Za-z0-9]{5,20})/?$")
_YOUTUBE_HOSTS = frozenset("youtube.com m.youtube.com music.youtube.com youtube-nocookie.com".split())
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

#: A page of HTML with fewer words than this was not read.
MIN_PAGE_WORDS = 8
#: A page's <main> is taken for the whole of it when it holds this many.
MAIN_WORDS = 80
#: Tags that start a line of their own, and what stands for that line's start
#: until the page's own white space has been folded.
_BLOCKS = frozenset(["p", "div", "li", "ul", "ol", "dl", "dt", "dd", "tr", "table", "caption", "section", "article",
           "blockquote", "pre", "figure", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"])
_BREAK = "\x00"
#: How much of a video's own description is worth the room.
DESCRIPTION_CHARS = 1500


class Source(NamedTuple):
    url: str
    read: Callable[[dict], str]


def _host(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    for prefix in ("www.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host


def x_post_id(url: str) -> str:
    """The number of the post an X link (or a mirror of one) names, or ""."""
    if _host(url) not in _X_HOSTS:
        return ""
    m = _X_PATH.match(urlparse(url).path)
    return m.group(1) if m else ""


def youtube_id(url: str) -> str:
    """The video a YouTube link names, or ""."""
    host = _host(url)
    try:
        parts = urlparse(url)
    except ValueError:
        return ""
    found = ""
    if host == "youtu.be":
        found = parts.path.strip("/").split("/")[0]
    elif host in _YOUTUBE_HOSTS:
        first, _, rest = parts.path.strip("/").partition("/")
        found = parse_qs(parts.query).get("v", [""])[0] if first == "watch" else (
            rest.split("/")[0] if first in ("shorts", "live", "embed") else "")
    return found if _VIDEO_ID.match(found) else ""


def sources(url: str) -> List[Source]:
    """Where the text of the post at `url` can be asked for, best first; [] for
    a link that is an ordinary page."""
    post = x_post_id(url)
    if post:
        page = quote(f"https://x.com/i/status/{post}", safe="")
        return [Source(f"https://api.fxtwitter.com/status/{post}", _read_fxtwitter),
                Source(f"https://publish.twitter.com/oembed?omit_script=1&dnt=1&url={page}", _read_x_oembed)]
    if _host(url) == "bsky.app":
        m = _BSKY_PATH.match(urlparse(url).path)
        if m:
            uri = quote(f"at://{m.group(1)}/app.bsky.feed.post/{m.group(2)}", safe="")
            return [Source("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread"
                           f"?depth=0&parentHeight=1&uri={uri}", _read_bluesky)]
    return []


# ── posts ────────────────────────────────────────────────────────────────────

def _day(stamp) -> str:
    """`stamp` (epoch seconds or ISO text) as "24 December 2026", or ""."""
    try:
        when = (datetime.fromtimestamp(float(stamp)) if isinstance(stamp, (int, float))
                else datetime.fromisoformat(str(stamp).replace("Z", "+00:00")))
    except (ValueError, OverflowError, OSError):
        return ""
    return f"{when.day} {when:%B %Y}"


def _heading(kind: str, name: str, handle: str, when: str) -> str:
    who = f"{name} (@{handle})" if name and handle else name or (f"@{handle}" if handle else "somebody")
    return f"{kind} by {who}{', ' + when if when else ''}:"


def _attached(counts: dict, described: list) -> str:
    """What hangs off a post besides its words. Said outright, because a post
    that is only "look at this" otherwise invites a guess at the picture."""
    parts = [f"{n} {word}{'s' if n > 1 else ''}" for word, n in counts.items() if n]
    if not parts:
        return ""
    line = f"Attached to it, and not seen here: {', '.join(parts)}."
    told = [" ".join(str(d).split())[:400] for d in described if str(d or "").strip()]
    return line + ("\nDescribed by its author as: " + " / ".join(told) if told else "")


def _fx_post(post: dict, kind: str) -> str:
    text = str(post.get("text") or "").strip()
    author = post.get("author") or {}
    media = post.get("media") or {}
    photos, videos = media.get("photos") or [], media.get("videos") or []
    article = post.get("article") or {}
    extra = _attached({"picture": len(photos), "video": len(videos)}, [p.get("altText") for p in photos])
    body = [text] if text else []
    if article.get("title"):
        body.append(f"It links an article of theirs, \"{article['title']}\". {article.get('preview_text') or ''}".strip())
    if extra:
        body.append(extra)
    if not body:
        return ""
    when = _day(post.get("created_timestamp") or "")
    return "\n".join([_heading(kind, str(author.get("name") or ""), str(author.get("screen_name") or ""), when), *body])


def _read_fxtwitter(data: dict) -> str:
    post = data.get("tweet") or {}
    out = _fx_post(post, "A post on X")
    quoted = _fx_post(post.get("quote") or {}, "It quotes a post")
    return "\n\n".join(part for part in (out, quoted) if part)


def _read_x_oembed(data: dict) -> str:
    """X's own embed: the text, cut short when the post is a long one."""
    m = re.search(r"<p\b[^>]*>(.*?)</p>", str(data.get("html") or ""), re.DOTALL)
    if not m:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", m.group(1))
    text = _html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    if not text:
        return ""
    handle = urlparse(str(data.get("author_url") or "")).path.strip("/")
    return f"{_heading('A post on X', str(data.get('author_name') or ''), handle, '')}\n{text}"


def _bsky_post(post: dict, kind: str) -> str:
    record = post.get("record") or post.get("value") or {}
    author = post.get("author") or {}
    embed = record.get("embed") or {}
    media = embed.get("media") or embed
    pictures = media.get("images") or []
    extra = _attached({"picture": len(pictures), "video": 1 if media.get("video") else 0},
                      [p.get("alt") for p in pictures])
    card = media.get("external") or {}
    body = [part for part in (str(record.get("text") or "").strip(), extra) if part]
    if card.get("title"):
        body.append(f"It links \"{card['title']}\". {card.get('description') or ''}".strip())
    if not body:
        return ""
    return "\n".join([_heading(kind, str(author.get("displayName") or ""), str(author.get("handle") or ""),
                               _day(record.get("createdAt") or "")), *body])


def _read_bluesky(data: dict) -> str:
    thread = data.get("thread") or {}
    post = thread.get("post") or {}
    parent = (thread.get("parent") or {}).get("post") or {}
    quoted = (post.get("embed") or {}).get("record") or {}
    inner = quoted.get("record")
    quoted = inner if isinstance(inner, dict) else quoted
    parts = (_bsky_post(post, "A post on Bluesky"),
             _bsky_post(parent, "It answers a post") if parent else "",
             _bsky_post(quoted, "It quotes a post") if quoted.get("value") else "")
    return "\n\n".join(p for p in parts if p) if parts[0] else ""


# ── pages ────────────────────────────────────────────────────────────────────

def _meta(soup, *names: str) -> str:
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name}) \
            or soup.find("meta", attrs={"itemprop": name})
        text = " ".join(str(tag.get("content") or "").split()) if tag else ""
        if text:
            return text
    return ""


def _json_string(html: str, key: str) -> str:
    m = re.search(rf'"{key}":("(?:[^"\\]|\\.)*")', html)
    try:
        return str(json.loads(m.group(1))).strip() if m else ""
    except ValueError:
        return ""


def _youtube_text(soup, html: str) -> str:
    title = _meta(soup, "og:title", "title")
    if not title:
        return ""
    channel = _json_string(html, "ownerChannelName")
    seconds = _json_string(html, "lengthSeconds")
    about = _json_string(html, "shortDescription") or _meta(soup, "og:description")
    facts = [f"Channel: {channel}." if channel else ""]
    if seconds.isdigit() and int(seconds):
        minutes, rest = divmod(int(seconds), 60)
        facts.append(f"Length: {minutes // 60}:{minutes % 60:02d}:{rest:02d}." if minutes >= 60
                     else f"Length: {minutes}:{rest:02d}.")
    day = _day(_json_string(html, "publishDate"))
    if day:
        facts.append(f"Posted {day}.")
    if len(about) > DESCRIPTION_CHARS:
        about = about[:DESCRIPTION_CHARS].rsplit(" ", 1)[0] + " …"
    return "\n".join(part for part in (
        f"A YouTube video: {title}", " ".join(f for f in facts if f),
        f"Its description: {about}" if about else "",
        "Only the page around the video was read, so what is said and shown in it is not known here.") if part)


#: Parts of a page that are not its text.
_NOISE = frozenset(["script", "style", "nav", "footer", "header", "aside", "form", "noscript", "template"])


def _walk(root):
    """(opening, node) for everything under `root` but the noise, in order. One
    visit a node: marking or removing them in the tree looks each one up among
    its siblings, which on a long flat page costs the square of its length."""
    from bs4.element import Tag
    stack = [(True, child) for child in reversed(root.contents)]
    while stack:
        opening, node = stack.pop()
        if not isinstance(node, Tag):
            yield True, node
        elif not opening:
            yield False, node
        elif node.name not in _NOISE:
            yield True, node
            stack.append((False, node))
            stack.extend((True, child) for child in reversed(node.contents))


def _lines(root) -> str:
    """The text under `root`, a new line only where the page starts one. A break
    at every tag put "6 / ft 4 / in" on three lines, and a link in a sentence
    cut it in three."""
    from bs4.element import CData, NavigableString, Tag
    out, pre = [], 0
    for opening, node in _walk(root):
        if isinstance(node, Tag):
            pre += (1 if opening else -1) * (node.name == "pre")
            if node.name in _BLOCKS or (node.name == "br" and opening):
                out.append(_BREAK)
            elif node.name in ("td", "th") and not opening:
                out.append(" ")
        elif type(node) in (NavigableString, CData):        # not a comment or a doctype
            out.append(str(node).replace("\n", _BREAK) if pre else str(node))
    text = re.sub(r"\s+", " ", "".join(out))
    return re.sub(rf"\s*{_BREAK}[\s{_BREAK}]*", "\n", text).strip()


def page_text(url: str, html: str) -> str:
    """The readable text of an HTML page, or "" when there is next to none.

    `url` is where the page was finally served from. The page is a stranger's:
    the bot reads it through `html_worker.page_text`, in a child process."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    if youtube_id(url):
        return _youtube_text(soup, html)
    title, about = _meta(soup, "og:title", "title"), _meta(soup, "og:description", "description")
    main = role = None
    for opening, node in _walk(soup):
        if opening and getattr(node, "attrs", None) is not None:
            if node.name == "main":
                main = node
                break
            role = role or (node if node.get("role") == "main" else None)
    main = main or role
    text = _lines(main) if main else ""
    if len(text.split()) < MAIN_WORDS:              # no main part, or the page's text is outside it
        text = _lines(soup)
    if len(text.split()) >= MIN_PAGE_WORDS:
        # A headline often sits in the page's header, outside its main part.
        return text if not title or title.lower() in text[:600].lower() else f"{title}\n{text}"
    # What a page says of itself in its head is often the post it cannot show.
    return f"{title}\n{about}".strip() if len(about.split()) >= MIN_PAGE_WORDS else ""
