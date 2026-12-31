"""Strangers' web pages, read in a disposable child process.

A page can be shaped so that parsing it takes minutes and most of the memory:
the network timeout has passed by then, and a thread cannot be stopped. Like a
PDF (`pdf_worker`), a page is read in a child with limits on time, processor
and memory, and the child is killed and collected on a timeout or when whoever
asked has gone.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Optional

from utils.core.pdf_worker import acquire_slot, cancellation_requested, run_child

ROOT = Path(__file__).resolve().parents[2]

PAGE_SECONDS = 10
PAGE_MEMORY = 512 * 1024 * 1024
DOCUMENT_SECONDS = 45
DOCUMENT_MEMORY = 1024 * 1024 * 1024
QUEUE_WAIT_SECONDS = 20
MAX_TEXT_CHARS = 4_000_000

#: Two at a time: one hostile link must not hold up every other page.
_SLOTS = threading.BoundedSemaphore(2)

_CHILD = """
import resource, sys
resource.setrlimit(resource.RLIMIT_AS, ({memory}, {memory}))
resource.setrlimit(resource.RLIMIT_CPU, ({seconds}, {seconds} + 1))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
sys.path.insert(0, {root!r})
from utils.core import html_worker
html_worker.child_main({job!r})
"""


def child_main(job: str) -> None:
    """In the child: one line of JSON, then the page, on stdin; JSON on stdout."""
    head, _, body = sys.stdin.buffer.read().partition(b"\n")
    url = json.loads(head)["url"]
    out: str | list
    if job == "page":
        from utils.core import link_readers
        out = link_readers.page_text(url, body.decode("utf-8", errors="replace"))[:MAX_TEXT_CHARS]
    else:
        from utils.core import html_document
        title, text, meta = html_document.convert(body, url)
        out = [title, text[:MAX_TEXT_CHARS], meta]
    sys.stdout.buffer.write(json.dumps(out).encode("utf-8"))


def _read(job: str, url: str, body: bytes, seconds: int, memory: int):
    """What the child made of the page, or None when it was stopped or failed."""
    if cancellation_requested() or not acquire_slot(_SLOTS, QUEUE_WAIT_SECONDS):
        return None
    try:
        script = _CHILD.format(memory=int(memory), seconds=int(seconds), root=str(ROOT), job=job)
        done = run_child(json.dumps({"url": url}).encode("utf-8") + b"\n" + body, script,
                         timeout_seconds=seconds + 5, env={"LANG": "C.UTF-8"})
    finally:
        _SLOTS.release()
    if done is None or done.returncode != 0:
        return None
    try:
        return json.loads(done.stdout.decode("utf-8"))
    except ValueError:
        return None


def page_text(url: str, html: str) -> Optional[str]:
    """`link_readers.page_text` in a child. None when the page could not be read
    inside the limits, "" when it was read and holds next to nothing.

    Blocking: call it through `pdf_worker.run_cancellable_in_thread`."""
    out = _read("page", url, html.encode("utf-8", errors="replace"), PAGE_SECONDS, PAGE_MEMORY)
    return out if isinstance(out, str) else None


def document(raw: bytes, url: str) -> Optional[tuple]:
    """`html_document.convert` in a child: (title, body, meta), or None. Blocking."""
    out = _read("document", url, raw, DOCUMENT_SECONDS, DOCUMENT_MEMORY)
    return tuple(out) if isinstance(out, list) and len(out) == 3 else None
