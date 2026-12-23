"""How Kaia refers to the people she talks about.

The model guesses a pronoun from a name when it is told nothing, and guessed
wrong: the inner monologue called Starkind "he" in five thoughts over ten days.
`people.pronouns` (kaia.yaml) lists the ones people have said, by the name
they go by here; anyone not listed is "they", by name where she can. One line,
built here, goes into every prompt that has her speak about someone.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional
from utils.infrastructure.logging.swallowed import swallowed


def known() -> dict:
    """{lowercase name: pronouns} from `people.pronouns`."""
    try:
        from utils.infrastructure.system.yaml_config import config
        raw = config.get("people.pronouns", {}) or {}
    except Exception as _lost:
        swallowed(_lost)
        raw = {}
    return {str(k).strip().lower(): str(v).strip() for k, v in dict(raw).items() if str(v).strip()}


def of(name: str) -> Optional[str]:
    if not name:
        return None
    table = known()
    key = name.strip().lower()
    return table.get(key) or table.get(key.split()[0] if key.split() else key)


def line(names: Optional[Iterable[str]] = None) -> str:
    """The instruction: the listed people's pronouns (those named, or all of
    them), and "they" for everyone else."""
    table = known()
    wanted = {n.strip().lower() for n in names or [] if n and n.strip()}
    rows = [(k, v) for k, v in table.items() if not wanted or k in wanted or k.split()[0] in {w.split()[0] for w in wanted}]
    listed = "; ".join(f"{k} — {v}" for k, v in rows)
    return ((f"People's pronouns: {listed}. " if listed else "")
            + "Anyone else: they/them, never a guess from their name — or just use their name.")


_ADVERB = (r"(?:(?:always|really|just|often|usually|never|also|still|sometimes|probably|actually|"
           r"definitely|genuinely|clearly|only|already|\w+ly)\s+)?")
_VERB_BE = {"is": "are", "was": "were", "has": "have", "does": "do", "isn't": "aren't", "wasn't": "weren't",
            "hasn't": "haven't", "doesn't": "don't"}
_INVARIANT = frozenset(("us", "this", "yes", "as", "thus", "his", "its", "is", "was", "has", "does", "always",
                        "sometimes", "perhaps", "besides", "towards", "across", "less", "unless"))
#: After "he's": a participle makes it "he has".
_PARTICIPLE = r"(?=\s+(?:\w+ly\s+|just\s+|always\s+|never\s+|already\s+)?(?:been|got|gotten|had|gone|done|made|said|\w{3,}ed)\b)"


def _verb(word: str) -> str:
    w = word.lower().replace("’", "'")
    if w in _VERB_BE:
        return _VERB_BE[w]
    if w in _INVARIANT or not w.endswith("s") or w.endswith("ss"):
        return word
    if w.endswith("ies") and len(w) > 4:
        return word[:-3] + "y"
    if re.search(r"(?:ss|sh|ch|x|zz|o)es$", w):
        return word[:-2]
    return word[:-1]


def neutral(text: str) -> str:
    """`text` with he/she said as they, verbs agreeing ("he always checks" ->
    "they always check")."""
    out = re.sub(r"\b(?:he|she)['’]s\b" + _PARTICIPLE, "they've", text or "", flags=re.I)
    out = re.sub(r"\b(?:he|she)['’]s\b", "they're", out, flags=re.I)
    out = re.sub(r"\b(?:he|she)['’](ll|d)\b", r"they'\1", out, flags=re.I)
    out = re.sub(r"\b(" + "|".join(sorted(_VERB_BE, key=len, reverse=True)) + r")\s+(?:he|she)\b",
                 lambda m: f"{_VERB_BE[m[1].lower()]} they", out.replace("n’t", "n't"), flags=re.I)
    out = re.sub(r"\b(?:he|she)\b(\s+" + _ADVERB + r")([\w’']+)",
                 lambda m: "they" + m[1] + _verb(m[2]), out, flags=re.I)
    out = re.sub(r"\b(?:he|she)\b", "they", out, flags=re.I)
    out = re.sub(r"\b(?:himself|herself)\b", "themselves", out, flags=re.I)
    out = re.sub(r"\bhim\b", "them", out, flags=re.I)
    out = re.sub(r"\b(?:his|hers)\b(?=\s*(?:[.,;:!?)]|$)|\s+(?:is|was|are|were)\b)", "theirs", out, flags=re.I)
    out = re.sub(r"\bhis\b", "their", out, flags=re.I)
    # "her" before a noun is theirs; before a pause or a small word it is them.
    out = re.sub(r"\bher\b(?=\s*(?:[.,;:!?)]|$)|\s+(?:to|for|with|about|and|or|but|in|on|at|from|when|because|as|"
                 r"the|an?|this|that|these|those|my|some)\b)",
                 "them", out, flags=re.I)
    return re.sub(r"\bher\b", "their", out, flags=re.I)


_GENDERED = re.compile(r"\b(?:he|she|him|his|her|hers|himself|herself)\b", re.I)


def settle(text: str, names: Iterable[str] = (), about: str = "") -> str:
    """`text` with no guessed pronoun: the people of `names` it mentions are
    "they" unless one of them is listed, as is the one it is all `about`. Being told so in the prompt does not
    hold — a third of a week's thoughts about Starkind said "he" with the
    instruction there."""
    if not text or not _GENDERED.search(text):
        return text
    low = text.lower()
    there = [n for n in names if n and len(n) > 2 and re.search(rf"(?<!\w){re.escape(n.lower())}(?!\w)", low)]
    there += [about] if about else []
    if not there or any(of(n) for n in there):
        return text
    return neutral(text)
