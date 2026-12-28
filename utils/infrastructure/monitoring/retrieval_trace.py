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
from collections import deque
from typing import Any, Dict, List
from utils.infrastructure.logging.swallowed import swallowed

#: Roughly an evening of conversation. Each entry holds trimmed heads, not whole
#: documents, so the whole buffer is a few tens of kilobytes.
MAX_TRACES = 25

#: How much of a node's text is kept. Enough to recognise the passage, not
#: enough to be a copy of it.
HEAD_CHARS = 300

_traces: deque = deque(maxlen=MAX_TRACES)
_lock = threading.Lock()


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


def record(query: str, confidence: float, nodes: List[Dict[str, Any]], channel: Any = None) -> None:
    """Append one retrieval to the trace. Never raises."""
    try:
        entry = {
            "ts": time.time(),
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
                }
                for node in (nodes or [])[:8]
            ],
        }
    except Exception as _lost:
        swallowed(_lost)
        return
    with _lock:
        _traces.appendleft(entry)


def fitted(channel: Any, paths: Any, since: float) -> None:
    """Which files of the latest search (made after `since`) had room in the prompt:
    what was only found is not behind the reply."""
    names = {_source_of({"file_path": p}) for p in paths or () if p}
    with _lock:
        entry = next((t for t in _traces if t.get("channel") == str(channel)), None)
        if entry is not None and entry["ts"] >= since:
            for node in entry["nodes"]:
                node["fitted"] = node["source"] in names or node["source"] == "unknown"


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
