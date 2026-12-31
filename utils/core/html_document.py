"""A downloaded web page as markdown for the knowledge base (`!download`).

Pure text work with nothing of the bot in it: `html_worker` runs `convert` in a
disposable child process, because the page is a stranger's.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

_NOISE = ["script", "style", "nav", "footer", "header", "aside", "iframe", "noscript", "form"]
_LEFTOVER_TAGS = ("<div", "<span", "<script", "<style", "<nav", "<footer", "<header")
_RULE = re.compile(r"[\s|\-*+_#=]+")


def title_from_url(url: str) -> str:
    """Extract a readable title from a URL path."""
    path = urlparse(url).path
    segments = [s for s in path.rstrip('/').split('/') if s]
    if segments:
        segment = Path(segments[-1]).stem
        segment = segment.replace('-', ' ').replace('_', ' ')
        # If segment is just digits or too short (e.g. "1.pdf" from versioned download), prepend previous segment
        if (len(segment.strip()) <= 2 or segment.strip().isdigit()) and len(segments) > 1:
            prev = Path(segments[-2]).stem.replace('-', ' ').replace('_', ' ')
            if len(prev.strip()) > 2:
                segment = f"{prev} {segment}".strip()
        return segment.title()
    
    # Fall back to domain
    return urlparse(url).netloc


def _meta(soup, *wanted: tuple) -> str:
    for attr, name in wanted:
        tag = soup.find("meta", attrs={attr: name})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return ""


def convert(raw: bytes, url: str) -> tuple:
    """(title, markdown body, what the page says of itself)."""
    from bs4 import BeautifulSoup
    from markdownify import markdownify
    try:
        html = raw.decode("utf-8")
    except UnicodeDecodeError:
        html = raw.decode("latin-1")
    soup = BeautifulSoup(html, "html.parser")

    meta: dict = {}
    if summary := _meta(soup, ("name", "description"), ("property", "og:description")):
        meta["summary"] = summary
    if author := _meta(soup, ("name", "author"), ("property", "article:author"), ("name", "twitter:creator")):
        meta["author"] = author
    if keywords := _meta(soup, ("name", "keywords")):
        meta["keywords"] = [k.strip() for k in keywords.split(",") if k.strip()]

    title = _meta(soup, ("property", "og:title"))
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()
    if not title and (h1 := soup.find("h1")):
        title = h1.get_text(strip=True)
    title = title or title_from_url(url)

    for tag in soup.find_all(_NOISE):
        tag.decompose()
    target = soup.find("main") or soup.find("article") or soup.find(role="main") or soup.find("body") or soup
    body = markdownify(str(target), heading_style="ATX", strip=["img", "a"], newline_style="backslash")
    return title, re.sub(r"\n{3,}", "\n\n", body).strip(), meta


def is_link_line(line: str) -> bool:
    """A line that is one markdown link and nothing else: a menu entry. Read
    with `find`, not a pattern: a pattern over `](](](` tries every pair."""
    middle = line.find("](", 1)
    return line.startswith("[") and line.endswith(")") and middle > 0 and len(line) > middle + 2


def clean_markdown(text: str) -> str:
    """Drop menu links, rules, leftover tags and lines the page repeats."""
    lines = text.split("\n")
    short = Counter(s for line in lines if 0 < len(s := line.strip()) < 60)

    def keep(line: str) -> bool:
        s = line.strip()
        low = line.lower()
        return not (any(tag in low for tag in _LEFTOVER_TAGS) or is_link_line(s)
                    or (s and _RULE.fullmatch(s)) or (0 < len(s) < 60 and short[s] > 3))

    kept = [line for line in lines if keep(line)]

    def edge_noise(line: str) -> bool:
        s = line.strip()
        return len(s) < 40 or is_link_line(s)

    start = 0
    while start < min(5, len(kept)) and edge_noise(kept[start]):
        start += 1
    kept = kept[start:]
    end = len(kept)
    while end > max(0, len(kept) - 5) and edge_noise(kept[end - 1]):
        end -= 1
    return re.sub(r"\n{4,}", "\n\n", "\n".join(kept[:end])).strip()
