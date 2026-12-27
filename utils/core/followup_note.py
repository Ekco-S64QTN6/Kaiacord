"""A note beside a short follow-up that turns the last question on the speaker.

Cecily asked what was distinctive about someone's way of talking, got the
answer, and said "do me next". She analysed herself. Replayed against the live
model the turn was misread on every seed ("do you what?", "be the subject of
analysis?"), with the persona alone and on the code of a week earlier: the
model takes the "me" in a clipped request as its own. Saying who "me" is did
not help, and neither did the previous question alone. Both together did,
five seeds of five.

Pure Python, no model call. The note is written only when the message is a few
words that hand the last question to the speaker ("do me next", "what about
me?", "and me?", "my turn") and that speaker's own previous message was a
question; anything longer says what it means on its own.

The other short follow-up is "you lost me". She took it for a remark and agreed
with it, or wandered off. Told that they did not follow, she mostly asked which
part; given her own last line with it, she explains. That note is written only
when being lost is all the message says and her line is the one before it.
"""
from __future__ import annotations

import re

MAX_WORDS = 6
MAX_QUESTION_CHARS = 240

_ME = r"(?:me|myself|mine)"
_HANDOVER = re.compile(
    rf"^(?:(?:ok(?:ay)?|now|and|so|then|alright)[\s,]+)*"
    rf"(?:(?:do|try|analy[sz]e|read|rate|describe)\s+{_ME}(?:\s+(?:next|now|too|as\s+well|then))?"
    rf"|(?:what|how)\s+about\s+{_ME}"
    rf"|{_ME}(?:\s+(?:next|now|too|as\s+well))?"
    rf"|my\s+turn(?:\s+(?:next|now))?)$",
    re.IGNORECASE,
)
_LEADING_NAME = re.compile(r"^\s*(?:hey\s+)?@?kaia\b[\s,:]*|[\s,]*\bkaia\s*$", re.IGNORECASE)
_SENTENCE = re.compile(r"[^.!?\n]*\?")


MAX_OWN_LINE = 300
_VERY = r"(?:(?:so|very|really|just|still|a\s+(?:bit|little)|kind\s+of|kinda|pretty|honestly|totally|quite)\s+)*"
_IT = r"(?:that|this|it|you|(?:the|your|that)\s+(?:last\s+)?(?:answer|reply|message|one|part|bit)|what\s+(?:you|u)\s+(?:said|mean|meant|just\s+said))"
_LOST = re.compile(
    r"^(?!uh+\W*huh)(?:(?:sorry|wait|ok(?:ay)?|um+|uh+|hm+|lol|but|and|no|well|honestly|yeah)[\s,.]+)*"
    r"(?:huh|what|wh?[au]t|wdym|come\s+again"
    rf"|(?:i['’]?m|i\s+am)\s+{_VERY}(?:confused|lost)"
    rf"|i\s+{_VERY}(?:do(?:n['’]?t|\s+not)|did(?:n['’]?t|\s+not))\s+{_VERY}(?:understand|follow|get)(?:\s+{_IT})?"
    rf"|{_IT}(?:['’]?s|\s+(?:is|was|are))\s+(?:all\s+)?{_VERY}confusing(?:\s+me)?"
    rf"|{_IT}\s+(?:ma(?:kes?|de)\s+(?:no|zero)\s+sense|do(?:es)?n['’]?t\s+make\s+(?:any\s+)?sense)"
    r"|(?:you|u)(?:['’]?ve)?\s+(?:just\s+)?lost\s+me"
    r"|what\s+(?:do|did|are)\s+(?:you|u)\s+(?:mean|saying|talking\s+about|trying\s+to\s+say)(?:\s+by\s+(?:that|this|it))?"
    rf"|(?:(?:can|could|would)\s+(?:you|u)\s+(?:please\s+)?)?(?:explain|clarify|rephrase)(?:\s+(?:yourself|{_IT}))"
    r")(?:[\s,]+(?:lol|sorry|at\s+all|though|tbh|to\s+me|please|a\s+bit|now|here|there))*$",
    re.IGNORECASE,
)


def lost_note(own_words: str, speaker: str, history, answers=None) -> str:
    """The note for a message that only says they did not follow her last line, or "".
    `answers` is the line of hers it replies to, "" when it replies to somebody else's."""
    text = _LEADING_NAME.sub("", own_words or "").strip().strip(".!?… ").strip()
    if not text or not _LOST.match(" ".join(text.split())):
        return ""
    before = ({"role": "assistant", "content": answers} if answers is not None else
              next((t for t in reversed(list(history or [])) if t.get("role") != "system"), None))
    if before is None or before.get("role") != "assistant":
        return ""                                  # somebody else's line came between
    line = " ".join(str(before.get("content", "")).split())
    line = line.replace('"', "'").replace("[", "(").replace("]", ")")
    if len(line) > MAX_OWN_LINE:
        line = line[:MAX_OWN_LINE].rsplit(" ", 1)[0]
    if not line:
        return ""
    return (f'[{speaker} did not follow what you said last ("{line}"). they want you to say it again plainly: '
            f'what you meant, in other words.]')


def hands_over(own_words: str) -> bool:
    """Whether the message is only a clipped request to be the next subject."""
    text = _LEADING_NAME.sub("", own_words or "").strip().strip(".!?… ").strip()
    if not text or len(text.split()) > MAX_WORDS:
        return False
    return bool(_HANDOVER.match(text))


def last_question(history, speaker: str) -> str:
    """The speaker's previous message, if it was the last one before this and asked something."""
    prefix = f"{speaker}:".lower()
    for turn in reversed(list(history or [])):
        if turn.get("role") != "user":
            continue
        content = str(turn.get("content", "")).strip()
        if not content.lower().startswith(prefix):
            return ""                              # someone else spoke last: not theirs to continue
        body = content[len(prefix):].strip()
        asked = [s.strip() for s in _SENTENCE.findall(body) if s.strip()]
        if not asked:
            return ""
        question = " ".join(asked[-1].split())
        return question if len(question) <= MAX_QUESTION_CHARS else ""
    return ""


def note(own_words: str, speaker: str, history, answers=None) -> str:
    """The note for this turn, or an empty string. A Discord reply says what it is
    about (`answers`): what was said last in the room may be something else."""
    if not speaker:
        return ""
    lost = lost_note(own_words, speaker, history, answers)
    if lost:
        return lost
    if not hands_over(own_words):
        return ""
    if answers is not None:
        from utils.core.answered_line import place
        at = place(list(history or []), answers) if answers else None
        history = list(history)[:at] if at is not None else []
    question = last_question(history, speaker)
    if not question:
        return ""
    question = question.replace('"', "'")
    return (f'[{speaker} is asking the same thing they just asked ("{question}"), '
            f'this time about {speaker}. "me" is {speaker}, not you.]')
