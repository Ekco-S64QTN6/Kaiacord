"""The older half of a channel's talk, condensed into a note she is shown.

The note is her memory of what was said, so it has to keep who said it. Asked to
condense "user:" and "assistant:" lines, a model writes "the user shared links" and
"the ai, presenting as kaia", and from then on nobody in it has a name. Here every line
carries its speaker, what she said is "you", and the note is asked for the same way:
she answers in the person a sentence is written in.

No model call here: that is `MessageProcessor._summarize_history`.
"""
from __future__ import annotations

import re
from typing import Iterable, List

#: How much of one turn is shown, and of an earlier note: that one is already short,
#: and what is cut from it is gone for good.
TURN_CHARS = 400
NOTE_CHARS = 1200

_NOTE = re.compile(r"^\[summary of earlier conversation:\s*(.*?)\]?\s*$", re.S)
#: What a model puts in front of what it was asked for.
_PREAMBLE = re.compile(r"^\s*(?:here(?:['\u2019]s| is| are)[^\n:]{0,80}:|summary:|note:)\s*", re.I)
_MARKS = re.compile(r"(?m)^\s*(?:[-*\u2022]|\d+[.)]|#+)\s+|\*\*")


def _cut(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def transcript(turns: Iterable[dict]) -> str:
    """The turns, oldest first, each with who said it; hers as "you"."""
    lines: List[str] = []
    for turn in turns:
        content = str(turn.get("content") or "").strip()
        if not content:
            continue
        role = turn.get("role")
        if role == "system":
            note = _NOTE.match(content)
            lines.append(f"(before that: {_cut(note[1], NOTE_CHARS)})" if note else f"({_cut(content.strip('[]'), TURN_CHARS)})")
        elif role == "assistant":
            # An event ("[i played records …]") is a thing she did, not a line she said.
            did = turn.get("event") or re.match(r"^\[i \w+ ", content)
            lines.append(f"(you did: {_cut(content.strip('[]'), TURN_CHARS)})" if did else f"you: {_cut(content, TURN_CHARS)}")
        else:
            lines.append(_cut(content, TURN_CHARS))          # stored as "Name: words"
    return "\n".join(lines)


def prompt(turns: Iterable[dict]) -> str:
    return ("You are kaia. Below is the older part of a conversation you were in. Write the note you will remember it by: at most four "
            "sentences, lowercase, plain prose. Say who said or asked what, by the names in front of the lines, and call "
            "yourself \"you\", also where they call you kaia. Keep facts, plans, numbers and anything promised. Say only what is there.\n\n"
            + transcript(turns))


def speakers(turns: Iterable[dict]) -> List[str]:
    """Who else talks in `turns`, by the names in front of their lines."""
    said = (str(t.get("content") or "").split(":", 1) for t in turns if t.get("role") == "user")
    return sorted({part[0].strip() for part in said if len(part) == 2 and 0 < len(part[0].strip()) <= 40})


def clean(note: str, names: Iterable[str] = ()) -> str:
    """The note as it is kept: one paragraph, no preamble, no markdown, and nobody of
    `names` given a pronoun they did not give themselves. Never her own output guards:
    they are for what she says, and one of them drops every sentence that has her name
    for its subject."""
    text = _MARKS.sub("", _PREAMBLE.sub("", (note or "").strip()))
    text = " ".join(text.split()).strip().strip('"').strip()
    ends = [m.end() for m in re.finditer(r"[.!?\u2026](?=\s|$)", text)]
    if ends and not re.search(r"[.!?\u2026]$", text):
        text = text[:ends[-1]]                      # stopped by the token limit inside a sentence
    from utils.core import pronouns
    return pronouns.settle_prose(text.replace("[", "(").replace("]", ")").lower(), names)
