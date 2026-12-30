"""Which document "that podcast transcript" is.

Somebody who gave her something to read asks about it by its kind, not by its name, and a
search for "podcast", "read" and "chance" finds whichever transcripts use those words. What
is meant is the one its words name ("the lighthouse podcast"), or what the room has been
talking about, or else the newest of that kind.

Pure Python, no model call.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

#: The words for a kind of document, and the folder of the library it is filed under.
KINDS = {
    "transcripts": r"transcripts?|podcasts?|episodes?|interviews?",
    "documents": r"articles?|papers?|whitepapers?|essays?|reports?|write-?ups?|pdfs?|documents?|docs?",
}
_KIND = {folder: re.compile(
    rf"\b(?:that|the|this|those|these|my)\s+(?:[\w'’-]+\s+){{0,3}}?(?:{words})\b", re.I) for folder, words in KINDS.items()}

#: What stands where a name would: "the LIGHTHOUSE podcast", "that transcript about LIGHTHOUSES".
_BEFORE = {folder: re.compile(
    rf"\b(?:that|the|this|those|these|my)\s+((?:[\w'’-]+\s+){{1,4}}?)(?:{words})\b", re.I) for folder, words in KINDS.items()}
_AFTER = {folder: re.compile(
    rf"\b(?:{words})\s+(?:about|on|with|by|called|named|titled)\s+([^.,;:!?\n]{{1,70}})", re.I) for folder, words in KINDS.items()}
#: Said of any document, these name none.
_DESCRIBES = frozenset("""
    last latest newest recent recently current other another same first second next old older whole full entire long longer
    short quick big little small great awesome amazing cool crazy weird wild funny interesting fascinating excellent nice best
    favorite favourite random actual damn fucking whole youtube video videos audio channel link show episode episodes interview
    interviews podcasts articles papers essay essays reports pdf pdfs docs documents whitepaper whitepapers write ups writeup
    writeups her him them me us you yours mine ours his your ours today yesterday tonight week month morning night earlier
    before after yet again already lately while ago gave sent dropped added uploaded downloaded shared posted linked mentioned
    told talked talking listened watched finished started request purpose
""".split())

#: She is asked whether she read it, or told that she has it.
_HERS_TO_READ = re.compile(
    r"\b(?:did|have|has|had|do)\s+(?:you|u|ya|kaia)\b.{0,60}?\b(?:read|look(?:ed)?|listen(?:ed)?|watch(?:ed)?|check(?:ed)?|"
    r"see|seen|get|got|gotten|finish(?:ed)?|chance|time|start(?:ed)?)\b"
    r"|\b(?:you|u)\s+(?:have|got|read|finished|'ve\s+got|should\s+have)\b"
    r"|\bfor\s+(?:you|u|kaia)\b"
    r"|\b(?:gave|sent|got|added|downloaded|uploaded|dropped)\s+(?:you|u|kaia)\b"
    r"|\b(?:your|ur)\s+(?:data\s*banks?|library|knowledge(?:\s+base)?|files|folder)\b", re.I)

#: Longest message read as being about a document she was given.
MAX_WORDS = 45
#: How long after it was given one is still "that transcript".
SPOKEN_OF_DAYS = 14
#: And how long when nobody has spoken of it.
UNSPOKEN_DAYS = 3
#: Given within this long of each other, neither is the newest.
TOGETHER_HOURS = 12


@dataclass
class Meant:
    """`path`: the document meant. `among`: the ones it could be, when nothing tells which."""
    path: str = ""
    days: Optional[float] = None        # since it was filed
    among: List[str] = field(default_factory=list)


def title_of(path: str) -> str:
    return re.sub(r"^(?:Transcript|Engineering|Blog|Research|Report)\s+-\s+", "", os.path.splitext(os.path.basename(path))[0])


def kind_asked_for(own_words: str) -> str:
    """The library folder of the document a turn speaks of as hers to read, or ""."""
    text = own_words or ""
    if "://" in text or len(text.split()) > MAX_WORDS or not _HERS_TO_READ.search(text):
        return ""
    return next((folder for folder, kind in _KIND.items() if kind.search(text)), "")


def _title_words(text: str) -> Set[str]:
    """What tells one title from the next, an episode's number included."""
    from utils.core.kaia_rag_query import _name_words
    return (_name_words(text) | set(re.findall(r"\d+", text))) - _DESCRIBES


def named_in(own_words: str, folder: str) -> Set[str]:
    """The words a turn names the document by, or none: "that long podcast" names nothing."""
    spans = [m.group(1) for pattern in (_BEFORE[folder], _AFTER[folder]) for m in pattern.finditer(own_words or "")]
    return set().union(*(_title_words(span) for span in spans))


def find(own_words: str, said_lately: Iterable[str], given: Dict[str, float], now: float) -> Meant:
    """`given`: when each document of the library was filed, by path."""
    from utils.core.kaia_rag_query import _name_words
    folder = kind_asked_for(own_words)
    if not folder:
        return Meant()
    days = {path: (now - when) / 86400 for path, when in given.items() if f"/{folder}/" in path and when <= now}
    names = {path: _name_words(title_of(path)) for path in days}
    lately = {path: name for path, name in names.items() if days[path] <= SPOKEN_OF_DAYS}

    def best(text: str, least: int, among: Dict[str, set]) -> List[str]:
        words = _name_words(text)
        shared = {path: len(words & name) for path, name in among.items()}
        most = max(shared.values(), default=0)
        return [path for path, n in shared.items() if n == most] if most >= least else []

    def one(found: List[str]) -> Meant:
        return Meant(found[0], days[found[0]])

    # Its own words may name one of any age; the room's talk, only one it was given lately.
    named = named_in(own_words, folder)
    if named:
        shared = {path: len(named & _title_words(title_of(path))) for path in days}
        most = max(shared.values(), default=0)
        fit = sorted((path for path, n in shared.items() if n == most and n), key=lambda path: days[path])
        if len(fit) == 1:
            return one(fit)
        if fit:     # several of that name: the one it was given lately, or she asks
            new = [path for path in fit if path in lately]
            return one(new) if len(new) == 1 else Meant(among=(new or fit)[:4])
    for found in (best(own_words, 1, lately), best(own_words, 2, names)):
        if len(found) == 1:
            return one(found)
    if named:       # it names one she has none of: the newest is not it
        return Meant()
    spoken_of = best(" ".join(said_lately), 2, lately)
    if len(spoken_of) == 1:
        return one(spoken_of)
    newest = sorted((path for path, age in days.items() if age <= UNSPOKEN_DAYS), key=lambda path: days[path])
    together = [path for path in newest if (days[path] - days[newest[0]]) * 24 <= TOGETHER_HOURS]
    return Meant(together[0], days[together[0]]) if len(together) == 1 else Meant(among=together[:4])


def names_a_file(own_words: str) -> bool:
    """A turn that ends on a file's name, with no request for a summary or a look: it
    says which document, and is no passing remark."""
    return bool(re.fullmatch(r"\W*(?:kaia\W+)?[\w'\"][^\n/]*\.(?:md|txt|pdf|epub)\W*", own_words or "", re.I)
                and not re.search(r"\b(?:summar\w+|read|check|look|what|tell|explain|review|can|could)\b", own_words, re.I))


def in_hand(meant: Optional[Meant], own_words: str, nodes: Iterable) -> Meant:
    """`meant` as far as retrieval bore it out: a document whose text did not come is not
    one she can be told she has. A turn that ends on a file's name means that file."""
    came = [str((node.get("metadata") or {}).get("file_path") or "") for node in nodes or [] if isinstance(node, dict)
            and (node.get("metadata") or {}).get("retrieval_method") == "summarization"
            and (node.get("metadata") or {}).get("source_type") != "missing_document"]
    if meant and meant.path:
        return meant if meant.path in came else Meant()
    if came and names_a_file(own_words):
        return Meant(came[0])
    return meant or Meant()


def _ago(days: float) -> str:
    return "today" if days < 0.5 else "yesterday" if days < 1.5 else "this week" if days < 7 else "a while ago"


def note(meant: Meant) -> str:
    """What goes beside the message: that she has it, or which ones it could be."""
    if meant.path:
        kind = "transcript" if f"{os.sep}transcripts{os.sep}" in meant.path else "document"
        given = f" it was given to you {_ago(meant.days)}, and" if meant.days is not None else ""
        return (f"[the {kind} they mean is \"{title_of(meant.path)}\".{given} you have read it: its text is in front of you. "
                "say what you make of it, with something from it, and only what the text itself says happened in it. "
                "don't ask what it was about, and don't put it off.]")
    if meant.among:
        titles = "; ".join(f"\"{title_of(path)}\"" for path in meant.among)
        return (f"[you have these, and it could be any of them: {titles}. you can't tell which one they mean: ask, naming them shortly. "
                "don't say what is in them.]")
    return ""
