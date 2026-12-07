"""Curiosity she follows up: one night's dream goes to a question she keeps asking.

Her open threads (`open_threads`) are ideas she has wondered about on more than
one day. They were only shown back to her as something she was turning over;
nothing ever looked into them, so "what did you find out?" had no true answer.
Each night the dream cycle now gives one of its sources to the strongest
thread: the passage in her library that best answers it, found by keyword
search over the knowledge index (no model call, no network). Then the thread
closes and her day records what she looked up and where.

What counts as an answer is strict on purpose: the passage must hold the
thread's topic word and a fair share of what it asks
(`SimpleBM25Retriever.on_topic`). Nothing in her library on it means she does
not look it up that night and the thread stays open. Only her own wonderings
are followed, never a belief someone is arguing with her about, and never
anyone's conversation: user logs, her dreams, her notes and her home are not
sources. A document she dreamed on in the last `FRESH_DAYS` is passed over:
the wondering often came from it.

    memory/closed_threads.json   what she has looked into (`open_threads.close`)
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from utils.infrastructure.logging.kaia_logger import log_debug, log_info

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
        log_debug(f"[curiosity] open threads unreadable: {type(e).__name__}: {e}")
        return None
    if not threads or rag is None:
        return None
    try:
        bm25 = await rag.bm25_for("knowledge")
    except Exception as e:
        log_debug(f"[curiosity] no keyword index: {type(e).__name__}: {e}")
        return None
    if bm25 is None:
        return None
    from utils.core.rag_utils import get_node_metadata, get_node_text
    fresh = _recently_dreamed(history or {}, now)
    for thread in threads:
        query = thread.get("text") or ""
        hits = await asyncio.to_thread(bm25.retrieve, query, TOP_K)
        for node, _score in hits:
            path = str((get_node_metadata(node) or {}).get("file_path") or "")
            if not path or not _allowed(path) or _rel(path) in fresh:
                continue
            if not bm25.on_topic(query, node):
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
