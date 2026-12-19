"""Her old answer to the question she is being asked again is not shown to her.

With her last answer to "status kaia" in the history beside the message, the
model writes that answer again, word for word. The rest of the conversation is
continuity; that one exchange is a template.

Asked how she is, she is shown only the conversation they are in. After a gap,
the last thing said is hours old, and a bare "status kaia" beside it reads as
its continuation: she answers yesterday's question, or takes what somebody else
was off to do for what she did.

Otherwise only a short message counts, only one that asks the same thing (a check-in
after a check-in, or nearly the same words), and only an exchange old enough
to belong to another conversation: the question before this one is context.
The logs and channel memory are untouched. Pure Python, no model call.
"""
from __future__ import annotations

import re
import time
from typing import Optional

#: A message longer than this says what it wants; its answer is not a habit.
MAX_WORDS = 8
#: An exchange newer than this is still the conversation they are in.
SETTLED_S = 20 * 60
#: Asked how she is, turns older than this are another conversation.
CURRENT_S = 2 * 3600
#: Share of their words two short messages have in common to be the same one.
SAME = 0.5

_WORD = re.compile(r"[a-z0-9]+")
_FILLER = frozenset(("kaia", "hey", "hi", "the", "a", "an", "that", "this", "is", "was", "it", "so", "and", "to", "of",
                     "on", "in", "for", "good", "nice", "great", "decent", "awesome", "amazing", "job", "work", "one"))
PRAISE = re.compile(r"\b(?:nice|good|great|decent|awesome|amazing|sick|love(?:d|ly)?)\b", re.IGNORECASE)
#: What she is praised for here: her sets. "nice mix" and "good djing" are one remark.
HER_SET = re.compile(r"\b(?:mix(?:ing|es)?|dj(?:ing|s)?|set|blend|transition)\b", re.IGNORECASE)


def _words(text: str) -> set:
    return set(_WORD.findall((text or "").lower())) - _FILLER


def same_ask(a: str, b: str) -> bool:
    """Whether two messages ask or say the same small thing."""
    from utils.core.her_set import is_praise
    if is_praise(a) and is_praise(b):
        return True
    if max(len((a or "").split()), len((b or "").split())) > MAX_WORDS:
        return False
    from utils.core.kaia_day import asks_after_her
    if asks_after_her(a) and asks_after_her(b):
        return True
    left, right = _words(a), _words(b)
    return bool(left and right) and len(left & right) / len(left | right) >= SAME


def _said(turn: dict) -> str:
    """A user turn's words, without the name they are filed under."""
    content = str(turn.get("content", ""))
    return content.split(": ", 1)[1] if ": " in content else content


def without_old_answers(history: list, own_words: str, now: Optional[float] = None) -> list:
    """`history` without earlier exchanges that asked the same as `own_words`."""
    from utils.core.her_set import is_praise
    if not own_words or (len(own_words.split()) > MAX_WORDS and not is_praise(own_words)):
        return history
    from utils.core.kaia_day import is_check_in
    now = time.time() if now is None else now
    out, i, turns = [], 0, list(history or [])
    if is_check_in(own_words):
        turns = [t for t in turns if isinstance(t, dict) and now - float(t.get("timestamp") or now) <= CURRENT_S]
    while i < len(turns):
        turn, nxt = turns[i], turns[i + 1] if i + 1 < len(turns) else None
        if (isinstance(turn, dict) and turn.get("role") == "user" and isinstance(nxt, dict)
                and nxt.get("role") == "assistant" and not nxt.get("unprompted")
                and now - float(turn.get("timestamp") or now) > SETTLED_S and same_ask(_said(turn), own_words)):
            i += 2
            continue
        out.append(turn)
        i += 1
    return out
