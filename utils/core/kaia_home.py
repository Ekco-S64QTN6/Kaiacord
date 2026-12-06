"""Her home kept straight: its standing facts, beside a message that mentions them.

The persona describes her apartment in a paragraph. Asked about the tank again
and again, she filled in what the paragraph left open differently each time:
which fish were in it, what was on the bottom. `knowledge_base/kaia_home.md`
holds the facts settled in conversation, one section per thing with the words
that bring it up, and a message that uses one gets that section beside it,
where she reads it. Only the sections the message mentions are sent, so a turn
about nothing at home costs nothing.

Pure Python, no model call. Read the speaker's own words.
"""
from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

HOME = Path(__file__).resolve().parents[2] / "knowledge_base" / "kaia_home.md"
FRAME = ("[the standing facts of your home, as settled with the people here; they hold whatever "
         "day it is. answer what they asked from these and leave the rest unsaid. ")


@dataclass(frozen=True)
class Section:
    name: str
    words: tuple
    unless: tuple
    facts: tuple


def _phrases(line: str) -> tuple:
    return tuple(p.strip().lower() for p in line.split(",") if p.strip())


def parse(text: str) -> list:
    """The sections of a home sheet; one with no words or no facts is dropped."""
    blocks: list = []                    # [name, words, unless, facts] per "## " heading
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.startswith("## "):
            blocks.append([line[3:].strip(), (), (), []])
        elif not blocks:
            continue
        elif line.lower().startswith("words:"):
            blocks[-1][1] = _phrases(line[6:])
        elif line.lower().startswith("unless:"):
            blocks[-1][2] = _phrases(line[7:])
        elif line.startswith("- ") and line[2:].strip():
            blocks[-1][3].append(line[2:].strip())
    return [Section(name, words, unless, tuple(facts))
            for name, words, unless, facts in blocks if words and facts]


_cache: dict = {}
_lock = threading.Lock()


def sections(path: Optional[Path] = None) -> list:
    """The sheet's sections, re-read when the file changes; [] when it is missing."""
    path = Path(path or HOME)
    try:
        st = os.stat(path)
    except OSError:
        return []
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache.get("key") != key:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return []
            _cache.update(key=key, sections=parse(text))
        return _cache["sections"]


def _pattern(phrases: tuple):
    if not phrases:
        return None
    alts = "|".join(r"\s+".join(map(re.escape, p.split())) for p in sorted(phrases, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.IGNORECASE)


def mentioned(own_words: str, secs: Optional[list] = None) -> list:
    """The sections the speaker's words bring up, in the sheet's order."""
    text = " ".join((own_words or "").replace("’", "'").split())
    if not text:
        return []
    hits = []
    for s in (sections() if secs is None else secs):
        words, unless = _pattern(s.words), _pattern(s.unless)
        masked = unless.sub(" ", text) if unless else text
        if words and words.search(masked):
            hits.append(s)
    return hits


def home_note(own_words: str, secs: Optional[list] = None) -> str:
    """The note for this message, or "" when it mentions nothing at home."""
    hits = mentioned(own_words, secs)
    if not hits:
        return ""
    body = " ".join(f"{s.name}: " + " ".join(f.rstrip(".") + "." for f in s.facts) for s in hits)
    return FRAME + body + "]"
