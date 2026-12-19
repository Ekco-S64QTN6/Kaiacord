"""Somebody says her set is good, and she answers about the set that is on.

"nice mix kaia" used to search the logs, where the nearest match is the last
time somebody said it, and her answer to that came back word for word. What
answers it is what she is playing, read from the running session. With nothing
playing there is no note: she is not told of a set she cannot see.
"""
from __future__ import annotations

import re
import sys

from utils.core.asked_before import HER_SET, PRAISE

#: Longer than this, a message says more than that the set is good.
MAX_WORDS = 12


def is_praise(own_words: str) -> bool:
    text = own_words or ""
    return (len(text.split()) <= MAX_WORDS and "?" not in text
            and bool(PRAISE.search(text) and HER_SET.search(text)))


def _plain(name: str) -> str:
    """A record's name as words: a title can't close or open a note."""
    return " ".join(re.sub(r"[\[\]\n\r]", " ", str(name or "")).split())[:90]


def playing() -> list:
    """The last two records of the set that is on, the current one last; []."""
    records = sys.modules.get("utils.audio.records")      # not loaded, nothing is on
    for session in list(getattr(records, "_sessions", {}).values()):
        names = [_plain(n) for n in list(getattr(session, "names", []) or [])[-2:]]
        if any(names) and not getattr(session, "_closing", False):
            return [n for n in names if n]
    return []


def note(own_words: str) -> str:
    if not is_praise(own_words):
        return ""
    on = playing()
    if not on:
        return ""
    before = f", and before it {on[-2]}" if len(on) > 1 else ""
    return f"[your set is on right now: you are playing {on[-1]}{before}.]"
