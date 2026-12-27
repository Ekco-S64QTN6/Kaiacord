"""What someone has told her, beside their question about it.

Asked "what's my favorite food?" with the answer four pages up in her prompt, she
named another, or answered for herself: "my sister worked at a big accounting firm"
was the asker's sister. A passage of a log is a page of mixed chat. The one or two
lines that answer, put next to the question, are what she reads, the latest last, since
she goes by the one she read last. They are put as she would say them: she answers in the person a sentence is written in, so "my uncle
worked at lockheed" came back as her own uncle (`whos_who` has the same of "she"). When
nothing the person said is near the question, the note sends her to what else she was
given ("dog" finds no "greyhound"), and has her say so if it isn't there either.

Pure Python, no model call. The lines come from the passages the search found in that
person's own history (`kaia_rag_query._person_candidates`).
"""
from __future__ import annotations

import calendar
import math
import re
from typing import Callable, Iterable, List, Tuple

#: How many lines are quoted, and how much of a long one.
MAX_LINES = 3
MAX_CHARS = 200
LEAD_CHARS = 90
#: The share of the question's own weight a line must hold: rare words weigh more.
MIN_SHARE = 0.45
#: A further line is quoted when it is this near as good as the best.
NEAR_BEST = 0.7
#: Words that put the question and say nothing of its subject.
_ASKING = frozenset("""
    my me mine i you your we us our what who where when which whose how why do does did was were is are am be been has
    had that this those these it in on off from so got get used tell told remember recall one by with about or want
    wanted like liked time think thought believe many much still ever
    she her hers he him his they them their it's there here up doing lately today now just really right please
""".split())
_LINE = re.compile(r"(?m)^\[(\d{4}-(\d\d)-\d\d [\d:]{8})\] ([^:\n]{1,40}):(?: |$)")
#: "what do i drive these days" asks about now, not about days.
_NOWADAYS = re.compile(r"\b(?:these\s+days|nowadays|at\s+the\s+moment|right\s+now|currently)\b", re.I)
#: A question typed without its mark: it is asking too, and holds no answer.
_ASKS = re.compile(r"^\W*(?:kaia\W+)?(?:what|who|where|when|which|why|how|do|does|did|is|are|can|could|would|will)"
                   r"(?:['\u2019]?s)?\b", re.I)
#: Asked what she thinks, likes or would do, she is not being asked what she was told.
_HER_VIEW = re.compile(r"\b(?:do|did|would|are|have|can|could|will|should|don['\u2019]?t)\s+(?:you|u)\b"
                       r"(?!\s+(?:even\s+|still\s+)?(?:remember|recall|know)\b)|\byour?\s+(?:opinion|thoughts|take|view)\b", re.I)


def _lines(passage: str) -> Iterable[Tuple[str, str, str]]:
    """(when, speaker, words) of each line of a log passage."""
    heads = list(_LINE.finditer(passage))
    for head, after in zip(heads, heads[1:] + [None]):
        words = passage[head.end():after.start() if after else len(passage)]
        if 1 <= int(head[2]) <= 12:
            yield head[1], head[3].strip(), " ".join(words.split())


_SAYS = re.compile(r"\b(?:is|was|are|were|am|be|been|have|has|had|love[ds]?|like[ds]?|hate[ds]?|got|get|went|lives?|lived|"
                   r"works?|worked|moved|bought|made|play(?:s|ed)?|used)\b|['\u2019](?:m|s|re|ve|d)\b", re.I)
_LINK = re.compile(r"<?https?://\S+")


def _stated(words: str) -> str:
    """What a turn states: without its links and the questions in it. "My favorite fruit
    is pear. What about you?" says as much as the same line alone."""
    said = []
    for sentence in re.split(r"(?<=[.!?])\s+", words.strip()):
        bare = _LINK.sub("", sentence)
        # "my favorite food blog <link>" is the link's caption, not something said of them.
        if (re.search(r"\w", bare) and not bare.rstrip(" \"')\u201d").endswith("?") and not _ASKS.match(bare)
                and (bare == sentence or _SAYS.search(bare))):
            said.append(bare)
    return " ".join(" ".join(said).split())


def _stem(word: str) -> str:
    """"moving" and "move", "lives" and "living": one word to look for."""
    for end in ("ing", "ies", "ied", "ed", "es", "s", "e", "y"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[:-len(end)]
    return word


def _cut(line: str, wanted: Iterable[str]) -> str:
    """`line`, or the part of a long one around the first of the `wanted` stems in it."""
    line = re.sub(r'"([^"]*)"', "\u201c\\1\u201d", line).replace('"', "'").replace("[", "(").replace("]", ")")
    if len(line) <= MAX_CHARS:
        return line
    first = re.search(r"\b(?:" + "|".join(map(re.escape, wanted)) + ")", line, re.I)
    start = max(0, (first.start() if first else 0) - LEAD_CHARS)
    return ("…" if start else "") + line[start:start + MAX_CHARS].strip() + "…"


def subject(asked: str, tokenize: Callable[[str], List[str]]) -> set:
    """The words of the fact `asked` is after; empty when it is after none: "who is
    cara?", "what do you know about me?", or anything that asks for her own view."""
    return set() if _HER_VIEW.search(asked) else {w for w in tokenize(_NOWADAYS.sub(" ", asked)) if w not in _ASKING}


def pick(passages: Iterable[str], asked: str, tokenize: Callable[[str], List[str]],
         weight: Callable[[str], float]) -> List[Tuple[str, str]]:
    """(words, month) of the lines nearest the question, in the order they were said: of
    two answers the later one holds. `weight` is how rare a word is. Her own lines and questions
    answer nothing."""
    wanted: dict = {}
    for word in subject(asked, tokenize):
        wanted[_stem(word)] = max(weight(word), wanted.get(_stem(word), 0.0))
    total = sum(wanted.values())
    if total <= 0:
        return []
    found: dict = {}
    for passage in passages:
        for when, speaker, words in _lines(passage):
            words = "" if speaker.lower() == "kaia" else _stated(words)
            if not words:
                continue
            here = {_stem(w) for w in tokenize(words)}
            share = sum(wanted[w] for w in wanted.keys() & here) / total
            if share >= MIN_SHARE:
                # Said again, it holds from the last time; of two as near, the newer is kept.
                score = share / (1 + 0.15 * math.log(1 + len(here)))
                found[words] = max((score, when), found.get(words, (score, "")))
    best = sorted(found, key=lambda words: found[words], reverse=True)[:MAX_LINES]
    near = [words for words in best if found[words][0] >= NEAR_BEST * found[best[0]][0]]
    near.sort(key=lambda words: found[words][1])
    return [(_cut(words, wanted), calendar.month_name[int(found[words][1][5:7])].lower()) for words in near]


_TURNS = [(re.compile(rf"\b(?:{was})\b", re.I), now) for was, now in (
    (r"am\s+i", "are you"), (r"was\s+i", "were you"), (r"i\s+am", "you are"), (r"i\s+was", "you were"),
    (r"i\s+wasn['\u2019]?t", "you weren't"), (r"i['\u2019]?m", "you're"), (r"i['\u2019]?ve", "you've"),
    (r"i['\u2019]d", "you'd"), (r"i['\u2019]ll", "you'll"), (r"myself", "yourself"), (r"mine", "yours"), (r"my", "your"),
    (r"i|me", "you"))]


def said_to_them(line: str) -> str:
    """A line somebody said of themselves, as it is said to them. What it quotes stays
    as it is: the "I" in it is whoever said that."""
    parts = re.split(r"(\A[^\u201c]*\u201d|\u201c[^\u201d]*(?:\u201d|\Z))", line)
    for i in range(0, len(parts), 2):
        for was, now in _TURNS:
            parts[i] = was.sub(now, parts[i])
    return "".join(parts)


def note(told) -> str:
    """The note for `RetrievalResults.told`, or "" when the question is after nothing
    anybody told her. About somebody else with no line of theirs found, none either:
    others may have said it, or she may have seen it herself.

    It says whose life it is as "they": named, the model spoke of the person it was
    talking to as somebody else ("you'd have to check with her"). It asks for a line
    because what came after the fact was made up."""
    if not told:
        return ""
    about, lines = told.get("about") or "", told.get("lines")
    if not lines:
        return "" if about else ("[this is about their life, not yours. the answer is in what they told you, in the conversation "
                                 "history you have here, maybe in other words. if it isn't there, say in a line that you don't "
                                 "remember, and don't guess.]")
    whose = f"{about}'s" if about else "their"
    said = " / ".join(f'"{words}" ({month})' if about else f"{said_to_them(words)} ({month})" for words, month in lines)
    order, latest = (", oldest first", "where two of them differ, the last one is how it is now. ") if len(lines) > 1 else ("", "")
    return (f"[this is about {whose} life, not yours. "
            f"what you remember {f'{about} saying' if about else 'them telling you'}{order}: {said}. "
            f"{latest}that is everything you know about it: tell them that much in a line, and stop there.]")
