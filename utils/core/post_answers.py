"""Which of her own posts people answer.

She posts unprompted many times a day (openers, quips, thoughts, observations,
the letter), and her logs keep only what people typed: a reply to one of her
posts reads like any other message there. So which kinds of post land was a
guess. This is the record.

    memory/post_answers.jsonl
      {"type": "post", "ids": [message ids], "channel": id, "source": "quip",
       "about": "book", "ts": …}
      {"type": "answer", "post": first message id, "source": …, "about": …,
       "delay_s": seconds after the post, "first": true for its first answer,
       "ts": …}

A post is answered when someone replies to it on Discord (the reply
reference names one of its messages) within `ANSWER_DAYS`. Who answered is not
kept, and nothing is recorded from a DM or a private thread: her unprompted
posts go to channels, and a reply is always in the post's own channel.

Python only: no model call. The bot writes it; KAIA // OPS reads it.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import threading
import time
from typing import Iterable, Optional

from utils.infrastructure.logging.kaia_logger import log_debug
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

FILE = "memory/post_answers.jsonl"
#: A reply later than this is to an old post, not an answer to it.
ANSWER_DAYS = 7
#: The file keeps this many rows (a post a day and its answers fit many months).
MAX_ROWS = 6000

_lock = threading.Lock()
#: message id -> {"post": first id, "ts", "source", "about", "answered"}, for the last ANSWER_DAYS.
_posts: dict = {}
_loaded_from: Optional[str] = None


def path() -> str:
    return telemetry_path(FILE)


def _rows(file: Optional[str] = None) -> list:
    try:
        with open(file or path(), encoding="utf-8") as f:
            out = []
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
            return out
    except OSError:
        return []


def _load(now: float) -> None:
    """The recent posts, read once from the file (a restart keeps them answerable)."""
    global _loaded_from
    file = path()
    if _loaded_from == file:
        return
    _posts.clear()
    since = now - ANSWER_DAYS * 86400
    answered = set()
    for row in _rows(file):
        if row.get("type") == "answer":
            answered.add(str(row.get("post")))
        elif row.get("type") == "post" and float(row.get("ts") or 0) >= since:
            _index(row)
    for entry in _posts.values():
        entry["answered"] = entry["post"] in answered
    _loaded_from = file


def _index(row: dict) -> None:
    ids = [str(i) for i in row.get("ids") or () if i]
    if not ids:
        return
    entry = {"post": ids[0], "ts": float(row.get("ts") or 0), "source": row.get("source") or "",
             "about": row.get("about") or "", "answered": False}
    for i in ids:
        _posts[i] = entry


def _append(row: dict) -> None:
    from utils.core.growth_log import append_growth_event
    append_growth_event(row, path(), max_entries=MAX_ROWS)


def about_of(trigger: str = "", brief: str = "") -> str:
    """What a post was about, in a word or two: the opener's trigger, or the quip's
    seed ("reading a book called …" is "book")."""
    if trigger:
        return str(trigger)[:40]
    b = " ".join(str(brief or "").split()).lower()
    if not b:
        return ""
    if b.startswith("reading a book"):
        return "book"
    if "dream" in b:
        return "dream"
    if "said before" in b:
        return "her own words"
    if b.startswith("thinking about "):
        b = b[len("thinking about "):]
    return b[:40]


def posted(message_ids: Iterable, channel_id, source: str, about: str = "",
           now: Optional[float] = None) -> None:
    """Remember one unprompted post. Never raises."""
    try:
        now = time.time() if now is None else now
        ids = [str(i) for i in message_ids if i]
        if not ids:
            return
        row = {"type": "post", "ids": ids, "channel": str(channel_id), "source": source,
               "about": about, "ts": now}
        with _lock:
            _load(now)
            _append(row)
            _index(row)
    except Exception as e:
        log_debug(f"[post answers] post not recorded: {type(e).__name__}: {e}")


def answered(reply_to, now: Optional[float] = None) -> bool:
    """A message replying to `reply_to` (a message id) arrived: record it when that
    is one of her recent posts. Returns whether it was. Never raises."""
    try:
        if not reply_to:
            return False
        now = time.time() if now is None else now
        with _lock:
            _load(now)
            entry = _posts.get(str(reply_to))
            if not entry or now - entry["ts"] > ANSWER_DAYS * 86400:
                return False
            first = not entry["answered"]
            _append({"type": "answer", "post": entry["post"], "source": entry["source"],
                     "about": entry["about"], "delay_s": round(max(0.0, now - entry["ts"])),
                     "first": first, "ts": now})
            entry["answered"] = True
        return True
    except Exception as e:
        log_debug(f"[post answers] answer not recorded: {type(e).__name__}: {e}")
        return False


def note_reply(msg) -> None:
    """For every message she sees in a server channel: a reply to one of her posts
    is recorded, off the event loop. A DM or private thread is never passed here."""
    reply_to = getattr(getattr(msg, "reference", None), "message_id", None)
    if not reply_to:
        return
    now = time.time()
    try:
        asyncio.get_running_loop().run_in_executor(None, answered, reply_to, now)
    except RuntimeError:
        answered(reply_to, now)


def summary(days: float = 14.0, now: Optional[float] = None, file: Optional[str] = None) -> list:
    """Per kind of post in the last `days`: [{source, about, posts, answered,
    replies, median_s}], most posts first. Posts newer than a day are counted;
    they may still be answered."""
    now = time.time() if now is None else now
    since = now - days * 86400
    groups: dict = {}
    by_post: dict = {}
    for row in _rows(file):
        if float(row.get("ts") or 0) < since:
            continue
        key = (row.get("source") or "", row.get("about") or "")
        g = groups.setdefault(key, {"source": key[0], "about": key[1], "posts": 0, "answered": 0,
                                    "replies": 0, "delays": []})
        if row.get("type") == "post":
            g["posts"] += 1
            for i in row.get("ids") or ():
                by_post[str(i)] = key
        elif row.get("type") == "answer" and str(row.get("post")) in by_post:
            g = groups[by_post[str(row.get("post"))]]
            g["replies"] += 1
            if row.get("first"):
                g["answered"] += 1
                g["delays"].append(float(row.get("delay_s") or 0))
    out = []
    for g in groups.values():
        delays = g.pop("delays")
        g["median_s"] = round(statistics.median(delays)) if delays else None
        if g["posts"]:
            out.append(g)
    return sorted(out, key=lambda g: (-g["posts"], g["source"], g["about"]))


def _reset_for_tests() -> None:
    global _loaded_from
    with _lock:
        _posts.clear()
        _loaded_from = None

