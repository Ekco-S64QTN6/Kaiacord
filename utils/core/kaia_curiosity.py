"""Curiosity she follows up: one night's dream goes to a question she keeps asking.

Her open threads (`open_threads`) are ideas she has wondered about on more than
one day. They were only shown back to her as something she was turning over;
nothing ever looked into them, so "what did you find out?" had no true answer.
Each night the dream cycle now gives one of its sources to the strongest
thread: the passage in her library that best answers it, found by keyword
search over the knowledge index (no model call, no network). Then the thread
closes and her day records what she looked up and where.

What counts as an answer is strict on purpose: the question must be one a book
could answer (`question_in`), and the passage must hold two of its rare words
and a fair share of what it asks (`SimpleBM25Retriever.on_topic`). Nothing in her library on it means she does
not look it up that night and the thread stays open. Only her own wonderings
are followed, never a belief someone is arguing with her about, and never
anyone's conversation: user logs, her dreams, her notes and her home are not
sources. A document she dreamed on in the last `FRESH_DAYS` is passed over:
the wondering often came from it.

    memory/closed_threads.json   what she has looked into (`open_threads.close`)
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from utils.infrastructure.logging.kaia_logger import log_debug, log_info
from utils.infrastructure.logging.swallowed import swallowed

#: How much of the passage she reads.
PASSAGE_CHARS = 2500
#: Candidates looked at per thread.
TOP_K = 12
#: A document dreamed on this recently is not "looking it up".
FRESH_DAYS = 14
#: Not sources: other people's words, her own writing, her home.
_NOT_SOURCES = ("user_logs/", "kaia_dreams/", "kaia_notes/", "_ingress/", "_quarantine/", "runtime/")
_NOT_FILES = ("kaia_home.md", "kaia_persona.md", "README.md")


def _rel(path) -> str:
    """A knowledge-base path from where the corpus starts ("documents/X.md")."""
    rel = str(path).replace("\\", "/")
    return rel.split("knowledge_base/", 1)[1] if "knowledge_base/" in rel else rel


def _allowed(path: str) -> bool:
    rel = _rel(path)
    return not rel.startswith(_NOT_SOURCES) and Path(rel).name not in _NOT_FILES


def _recently_dreamed(history: dict, now: float) -> set:
    """The documents dreamed on in the last FRESH_DAYS (the dream history's keys
    are absolute or relative paths)."""
    out = set()
    for path, when in (history or {}).items():
        try:
            if now - datetime.fromisoformat(str(when)).timestamp() < FRESH_DAYS * 86400:
                out.add(_rel(path))
        except ValueError:
            continue
    return out


#: What only says that she is wondering: the subject may stand before it ("raspberry pi,
#: i wonder what…"), and the question comes after.
_WONDERING = re.compile(
    r"(?:\b(?:makes?|made|got|has|had)\s+)?\b(?:i(?:['’]m|\s+am|['’]ve\s+been)?|me|always|just|been|still|keep)\s+"
    r"(?:\w+\s+)?wonder(?:ing|ed|s)?\b\s*(?:if|whether|about)?\s*", re.I)
_ABOUT_ME = re.compile(r"\b(?:i|i['’](?:m|ve|d|ll)|me|my|mine|myself)\b", re.I)
#: Words of the question a passage has to hold, and how rare each is at least, as a share
#: of the rarest. One proves nothing: "webcam" alone found a podcast on cults.
TOPIC_WORDS, TOPIC_SHARE = 2, 0.4


def question_in(text: str) -> str:
    """What a book could answer in a wondering of hers, or "". Whether she should move
    the lamp, or how often she has looked round the room, is not in a library."""
    said = " ".join((text or "").split())
    m = _WONDERING.search(said)
    asked = said[m.end():] if m else said
    if _ABOUT_ME.search(asked):
        return ""
    return " ".join(f"{said[:m.start()]} {asked}".split()) if m else said


def lead_in(thread: dict, title: str) -> str:
    return (f"(You have wondered about this on {thread.get('days', 2)} different days: "
            f"\"{thread.get('text', '')}\". Tonight you went looking, and this is what you found, "
            f"in {title}.)\n\n")


async def tonight(rag, history: Optional[dict] = None, now: Optional[float] = None) -> Optional[tuple]:
    """(path, passage, thread, title) for the strongest open thread her library
    answers, or None. Reads the index; changes nothing."""
    from utils.core import kaia_day, open_threads
    now = time.time() if now is None else now
    try:
        threads = [t for t in open_threads.threads(now) if t.get("kind") == "wondering"]
    except Exception as e:
        swallowed(e)
        return None
    if not threads or rag is None:
        return None
    try:
        bm25 = await rag.bm25_for("knowledge")
    except Exception as e:
        swallowed(e)
        return None
    if bm25 is None:
        return None
    await bm25.initialize_async()
    from utils.core.rag_utils import get_node_metadata, get_node_text
    fresh = _recently_dreamed(history or {}, now)
    for thread in threads:
        query = question_in(thread.get("text") or "")
        asked = bm25.rare_words(query, TOPIC_SHARE)
        if len(asked) < TOPIC_WORDS:
            continue
        hits = await asyncio.to_thread(bm25.retrieve, query, TOP_K)
        for node, _score in hits:
            path = str((get_node_metadata(node) or {}).get("file_path") or "")
            if not path or not _allowed(path) or _rel(path) in fresh:
                continue
            if not bm25.on_topic(query, node) or len(asked & set(bm25._tokenize_node(node))) < TOPIC_WORDS:
                continue
            text = " ".join(str(get_node_text(node) or "").split())
            if len(text) < 200:
                continue
            title, _ = kaia_day.source_title(path)
            return Path(path), lead_in(thread, title) + text[:PASSAGE_CHARS], thread, title
    log_debug(f"[curiosity] nothing in her library answers any of {len(threads)} open threads tonight")
    return None


def looked_into(thread: dict, title: str) -> None:
    """She dreamed on what she found: the thread closes and her day says so."""
    from utils.core import kaia_day, open_threads
    question = " ".join(str(thread.get("text") or "").split()).strip()
    open_threads.close(thread)
    kaia_day.record("curiosity", f'went looking into "{question}" and read {title}')
    log_info(f"🔎 Looked into an open thread: \"{question[:80]}\" in {title}")
