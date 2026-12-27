"""Which line of hers a message answers, when it isn't the last thing she said.

A Discord reply can go to something she said hours ago, with later posts of
hers in between. The model takes the turn nearest the message for the one being
answered, so she replied about her newest post instead of the quoted one. And a
turn kept as it was typed ("i'll need to check back up on that") belongs to
whatever she happened to post last, so the next replies ran the two together.

- `up_to_the_line`: this turn's history without the other posts of hers that
  nobody answered.
- `mark`: what is kept with the turn, the line it answered. Only her own line,
  from the same channel; the words the person typed stay as they are.
- `with_answered_lines`: history as the prompt shows it, each marked turn with
  the line it answered.

Pure Python, no model call.
"""
from __future__ import annotations

import re
from typing import Optional

#: The key a kept turn carries its answered line under.
ANSWERS = "answers"
#: Enough of the line to know it by.
SHOWN_CHARS = 160

_WHO_SAID = re.compile(r"\A[^\n:]{1,80}:\s*")                       # "Kaia (replying to x): "
_POST_LABEL = re.compile(r"\A\W{0,4}\*\*[^*\n]{1,40}:\*\*\s*")      # "🧵 **Train of thought:** "


def quoted(parent_context: Optional[str]) -> str:
    """Her line out of the quoted message, without who said it or a post's label."""
    text = _WHO_SAID.sub("", (parent_context or "").strip(), count=1)
    return _POST_LABEL.sub("", text, count=1).strip()


def _flat(text) -> str:
    return " ".join(str(text or "").lower().split())


def _hers(turn) -> bool:
    return isinstance(turn, dict) and turn.get("role") == "assistant"


def place(history: list, line: str) -> Optional[int]:
    """Where in `history` she said `line`, latest first, or None."""
    want = _flat(line)
    for i in range(len(history or []) - 1, -1, -1):
        said = _flat(history[i].get("content")) if _hers(history[i]) else ""
        # A long reply goes out as several messages, and any one can be quoted.
        if want and said and (said == want or (len(want) > 20 and want in said) or (len(said) > 20 and said in want)):
            return i
    return None


def is_older(history: list, line: str) -> bool:
    """She has said something else since `line` (or it is too old to be in `history`)."""
    if not line:
        return False
    at = place(history, line)
    return any(_hers(t) for t in (history or [])[0 if at is None else at + 1:])


def _unanswered(history: list, i: int) -> bool:
    """`history[i]` is a post of her own that nobody spoke after."""
    after = history[i + 1] if i + 1 < len(history) else None
    return bool(_hers(history[i]) and history[i].get("unprompted")
                and not (isinstance(after, dict) and after.get("role") == "user"))


def fewer_posts(history: list, keep: int = 2) -> list:
    """`history` with only the last `keep` of her own posts that nobody answered."""
    alone = [i for i in range(len(history or [])) if _unanswered(history, i)]
    drop = set(alone[:-keep] if keep else alone)
    return [t for i, t in enumerate(history or []) if i not in drop]


def up_to_the_line(history: list, line: str) -> list:
    """`history` without her other unprompted posts that nobody spoke after: they
    are lines on their own, and any of them can be taken for the one answered."""
    if not is_older(history, line):
        return history
    at = place(history, line)
    return [t for i, t in enumerate(history) if i == at or not _unanswered(history, i)]


def mark(history: list, line: str) -> dict:
    """What to keep with a turn that answers `line`: nothing when it was her last one."""
    from utils.core.sanitizer import excerpt
    return {ANSWERS: excerpt(line, SHOWN_CHARS)} if is_older(history, line) else {}


def with_answered_lines(history: list) -> list:
    """History as the prompt shows it: a marked turn says which line of hers it answered."""
    out = []
    for t in history or []:
        line = t.get(ANSWERS) if isinstance(t, dict) and t.get("role") == "user" else None
        if isinstance(line, str) and line:
            who, sep, said = str(t.get("content", "")).partition(": ")
            if sep:
                t = {**t, "content": f"{who}: [answering your earlier line \"{line}\"] {said}"}
        out.append(t)
    return out


def note(speaker: str, line: str, older: bool) -> str:
    """The reminder beside a message that answers a line of hers."""
    since = " You have said other things since, and their message is not about those." if older else ""
    return (f"{speaker} is answering the line of yours below. \"that\", \"it\" and \"they\" in their message "
            f"point to it.{since}\n{line}")
