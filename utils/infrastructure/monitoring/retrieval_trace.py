"""A short in-memory history of RAG retrievals, for `!explain N`.

`KaiaRAG` keeps exactly one retrieval per channel — `_last_retrieval_results` —
so the turn worth investigating is gone the moment anyone says anything else.
By the time an answer looks wrong and someone types `!explain`, it is reporting
the sources for whatever was asked after it.

This is deliberately in memory and deliberately small. Retrieval traces quote
corpus text and user queries, so writing them to disk would put user content in
a second place that nobody prunes; a restart clearing the trace is the correct
trade.

`!explain 3` reads the third-most-recent entry. Each entry carries the channel
it was retrieved for, and `!explain` and `!flag` read only their own channel's:
the trace quotes the question, and one channel should not see what was asked in
another. Background retrievals have no channel and are never shown.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import deque
from contextvars import ContextVar
from typing import Any, Dict, List
from utils.infrastructure.logging.swallowed import swallowed

#: Roughly an evening of conversation. Each entry holds trimmed heads, not whole
#: documents, so the whole buffer is a few tens of kilobytes.
MAX_TRACES = 25

#: How much of a node's text is kept. Enough to recognise the passage, not
#: enough to be a copy of it.
HEAD_CHARS = 300

#: How long a passage's whole text is kept for `fitted` to compare with: a reply's
#: prompt is put together within seconds of its searches.
TEXT_KEPT_S = 120

_traces: deque = deque(maxlen=MAX_TRACES)
_lock = threading.Lock()

#: The turn a search belongs to. Two people can be answered at once in one channel,
#: and one turn can search more than once.
_turn: ContextVar = ContextVar("retrieval_turn", default="")


def begin_turn() -> None:
    """Searches from here on, in this task and what it starts, belong to one turn."""
    _turn.set(uuid.uuid4().hex)


def _source_of(metadata: Dict[str, Any]) -> str:
    """A readable source label — the path relative to knowledge_base if possible."""
    path = metadata.get("file_path") or ""
    if not path:
        return "unknown"
    parts = os.path.normpath(path).split(os.sep)
    if "knowledge_base" in parts:
        rel = parts[parts.index("knowledge_base") + 1:]
        if rel:
            return "/".join(rel)
    return os.path.basename(path)


def _head(content: Any) -> str:
    """The opening of a node's text, after any frontmatter block.

    For most files the first HEAD_CHARS are nothing but `summary:` and
    `keywords:`, which identifies no passage at all.
    """
    text = str(content or "").lstrip()
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    return " ".join(text.split())[:HEAD_CHARS]


def _flat(content: Any) -> str:
    return " ".join(str(content or "").split())


def record(query: str, confidence: float, nodes: List[Dict[str, Any]], channel: Any = None) -> None:
    """Append one retrieval to the trace. Never raises."""
    try:
        entry = {
            "ts": time.time(),
            "turn": _turn.get(),
            "channel": str(channel) if channel not in (None, "", "global") else None,
            "query": str(query or "")[:300],
            "confidence": round(float(confidence or 0.0), 3),
            "n": len(nodes or []),
            "nodes": [
                {
                    "id": node.get("node_id"),
                    "score": float(node.get("score", 0.0) or 0.0),
                    "source": _source_of(node.get("metadata") or {}),
                    "category": (node.get("metadata") or {}).get("source_type", "unknown"),
                    "method": (node.get("metadata") or {}).get("retrieval_method", ""),
                    "flags": list((node.get("metadata") or {}).get("audit_flags") or []),
                    "head": _head(node.get("content", "")),
                    "_text": _flat(node.get("content", "")),       # until `fitted` has looked at it
                }
                for node in (nodes or [])[:8]
            ],
        }
    except Exception as _lost:
        swallowed(_lost)
        return
    with _lock:
        for older in _traces:
            if entry["ts"] - older["ts"] > TEXT_KEPT_S:
                for node in older["nodes"]:
                    node.pop("_text", None)
        _traces.appendleft(entry)


def fitted(channel: Any, passages: Any, since: float) -> None:
    """Which passages of this turn's searches (made after `since`) had room in the prompt, as
    [(path, the text as it went in)]: what was only found is not behind the reply, and of
    one that was cut to size, what is shown is what she read."""
    shown: Dict[str, List[str]] = {}
    for path, text in passages or ():
        # Under its label ("[CONVERSATION HISTORY: ...]"), which no node has.
        first, _, rest = str(text or "").partition("\n")
        shown.setdefault(_source_of({"file_path": path}), []).append(
            _flat(rest if first.startswith("[") and first.endswith("]") else text))
    with _lock:
        turn = _turn.get()
        here = [t for t in _traces if t.get("channel") == str(channel)]
        for entry in [t for t in here if t["turn"] == turn] if turn else here[:1]:
            if entry["ts"] < since:
                continue
            for node in entry["nodes"]:
                found = node.pop("_text", None) or node["head"]
                read = next((t for t in shown.get(node["source"], ())
                             if t and (t[-200:] in found or t[:200] in found or found[:200] in t)), None)
                node["fitted"] = read is not None or node["source"] == "unknown"
                if read and found not in read:
                    node["head"] = _head(read)


def recent(count: int = 1, channel_id: Any = None) -> List[Dict[str, Any]]:
    """The `count` most recent retrievals, newest first; one channel's if given."""
    want = None if channel_id is None else str(channel_id)
    with _lock:
        rows = [t for t in _traces if want is None or t.get("channel") == want]
    return rows[:max(0, int(count))]


def clear() -> None:
    """Drop the trace. Used by tests; there is no operational reason to call it."""
    with _lock:
        _traces.clear()
