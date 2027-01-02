"""What somebody said in a message, as against what they pasted into it.

A post of hers that starts from a remembered line quotes it as theirs. A benchmark
table, a page of somebody else's prose or a block of code is not something they said,
and "you were saying something about gatekeeper dipping power seventeen times" is what
became of one. Pure Python, no model call.
"""
from __future__ import annotations

import re

#: Longer than this, a message is a paste far more often than talk.
MAX_WORDS = 90
#: Share of the words that are numbers, past which it is a table or a log.
MAX_NUMBERS = 0.12

_FENCED = re.compile(r"```.*?(?:```|\Z)", re.S)
_QUOTED_LINE = re.compile(r"(?m)^\s*>.*$")
_LINK = re.compile(r"<?https?://\S+")
#: What a log keeps of a link, a picture or a file that came with the words.
_CAME_WITH = re.compile(r"<?https?://|\[(?:shared (?:link|embed|file|image|video|Discord message)\b|sticker\])", re.I)
_NUMBER = re.compile(r"^\W*\d[\d.,:%/]*\w{0,3}\W*$")


def about_something_shown(text: str) -> bool:
    """Whether the words came with a link, a picture or a file. They are a remark on
    it ("when your phone becomes jewish", over a photo), and mean nothing later
    without it."""
    return bool(_CAME_WITH.search(text or ""))


def spoken(text: str) -> str:
    """The words of `text` its author typed, on one line, or "" when it is a paste."""
    words = _LINK.sub(" ", _QUOTED_LINE.sub(" ", _FENCED.sub(" ", text or ""))).split()
    if not words or len(words) > MAX_WORDS:
        return ""
    if sum(bool(_NUMBER.match(w)) for w in words) / len(words) > MAX_NUMBERS:
        return ""
    return " ".join(words)
