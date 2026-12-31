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
    first = key.split()[0] if key.split() else key
    # Listed by the whole name, spoken of by the first of it.
    return table.get(key) or table.get(first) or (
        next((v for k, v in table.items() if k.split()[0] == key), None) if len(key) >= 4 else None)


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
_PARTICIPLE = (r"(?=\s+(?:\w+ly\s+|just\s+|always\s+|never\s+|already\s+)?(?!(?:preoccupied|interested|tired|bored|worried|"
               r"excited|annoyed|supposed|confused|concerned|relaxed|focused|obsessed|fascinated|convinced|determined|"
               r"pleased|scared|surprised|used|married|embarrassed|disappointed|exhausted|stressed|involved)\b)"
               r"(?:been|got|gotten|had|gone|done|made|said|\w{3,}ed)\b)")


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


#: "her" that is him and not his: before a pause or a small word.
_HER_ALONE = (r"\bher\b(?=\s*(?:[.,;:!?)]|$)|\s+(?:to|for|with|about|and|or|but|in|on|at|from|when|because|as|"
              r"the|an?|this|that|these|those|my|some)\b)")
_HIS_ALONE = r"\bhis\b(?=\s*(?:[.,;:!?)]|$)|\s+(?:is|was|are|were)\b)"
_SWAPS = {
    "he": [(r"\bshe\b", "he"), (r"\bherself\b", "himself"), (r"\bhers\b", "his"), (_HER_ALONE, "him"), (r"\bher\b", "his")],
    "she": [(r"\bhe\b", "she"), (r"\bhimself\b", "herself"), (r"\bhim\b", "her"), (_HIS_ALONE, "hers"), (r"\bhis\b", "her")],
}
_SAID = {"he": re.compile(r"\b(?:he|him|his|himself)\b", re.I), "she": re.compile(r"\b(?:she|her|hers|herself)\b", re.I)}


def as_they_said(text: str, pronouns: str) -> str:
    """`text` about one person in the pronouns they go by ("she sang all of it" ->
    "he sang all of it"). Left alone when it has one of those already: the other
    is then somebody else's."""
    first = (pronouns or "").split("/")[0].strip().lower()
    if first == "they":
        return neutral(text)
    if first not in _SWAPS or _SAID[first].search(text):
        return text
    for pattern, word in _SWAPS[first]:
        def as_written(m: "re.Match[str]", w: str = word) -> str:
            return w.capitalize() if m[0][0].isupper() else w
        text = re.sub(pattern, as_written, text, flags=re.I)
    return text


_GENDERED = re.compile(r"\b(?:he|she|him|his|her|hers|himself|herself)\b", re.I)


def settle(text: str, names: Iterable[str] = (), about: str = "") -> str:
    """`text` with no guessed pronoun: the people of `names` it mentions, or the one
    it is all `about`, go by the pronouns they gave, and by "they" when they gave
    none. Left alone when it names people who go by different ones. Being told so in
    the prompt does not hold: a third of a week's thoughts about Starkind said "he"
    with the instruction there."""
    if not text or not _GENDERED.search(text):
        return text
    there = [n for n in names if n and len(n) > 2 and mentions(text, n)]
    there += [about] if about else []
    theirs = {of(n) for n in there}
    if len(theirs) != 1:
        return text
    given = theirs.pop()
    return as_they_said(text, given) if given else neutral(text)


def people_here() -> list:
    """The names of the people she knows on the server."""
    try:
        from utils.infrastructure.system.bot_state import bot_state
        return [str(rel.get("display_name")) for uid, rel in list(bot_state.relationships.items())
                if rel.get("display_name") and not str(uid).startswith("social_")]
    except Exception as _lost:
        swallowed(_lost)
        return []


def settle_prose(text: str, names: Iterable[str]) -> str:
    """`settle` for a page about several people: a stretch belongs to the last one named."""
    names = [n for n in names if n]
    out, about = [], None
    for part in re.split(r"(?<=[.!?;…])(\s+)", text or ""):
        here = [n for n in names if mentions(part, n)]
        if here:
            about = here[0] if len(here) == 1 else None
        out.append(settle(part, (), about=about) if about and part.strip() else part)
    return "".join(out)


def mentions(text: str, name: str) -> bool:
    """`name`, or the first word of it when that is long enough to be a name by itself."""
    low, name = (text or "").lower(), name.strip().lower()
    first = name.split()[0] if name.split() else name
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", low) for n in {name, first if len(first) >= 4 else name} if n)


#: Somebody else in the line the pronoun may belong to: kin, a pet, a stranger, a
#: character. Then nothing is touched.
_ANOTHER = re.compile(
    r"\b(?:m[ou]m(?:my|ma)?|mother|dad(?:dy)?|father|parents?|sister|brother|wife|husband|girlfriend|boyfriend|partner|daughter|son|"
    r"kids?|child(?:ren)?|baby|aunt|uncle|niece|nephew|cousin|grand\w+|girls?|boys?|wom[ae]n|m[ae]n|guys?|dude|lady|gentleman|"
    r"queen|king|princess|prince|goddess|god|saint|pope|president|minister|senator|actor|actress|singer|artist|author|writer|"
    r"poet|painter|director|character|hero(?:ine)?|villain|protagonist|host|boss|teacher|doctor|nurse|neighbou?r|friend|"
    r"co-?worker|roommate|landlord|customer|cats?|kittens?|dogs?|pupp(?:y|ies)|birds?|fish|lucky|nala|marley|pixel|kaia|"
    r"someone|somebody|anyone|person|who)\b", re.I)


def correct(text: str, members: Iterable[str], speaker: str = "", asked: str = "") -> str:
    """Her reply with a member of the server called by the pronoun they go by, not
    one she guessed. Only when the reply, or the question when the reply has no name,
    is about exactly one of them and there is nobody else for it to mean. What stands
    before the name is about something else."""
    if not text or not _GENDERED.search(text):
        return text
    others = [n for n in {str(n).strip().lower() for n in members if n} if not (speaker and mentions(speaker, n))]
    about = [n for n in others if mentions(text, n)] or [n for n in others if mentions(asked, n)]
    if len(about) != 1:
        return text
    given = of(about[0])
    # "kaia, who is …" calls her and asks: neither is somebody the answer could mean.
    asked = re.sub(r"\b(?:kaia|who)\b", " ", asked or "", flags=re.I)
    if _ANOTHER.search(text) or _ANOTHER.search(asked) or (not given and _GENDERED.search(asked)):
        return text
    parts = re.split(r"(?<=[.!?\n])(\s+)", text)
    start = next((i for i in range(0, len(parts), 2) if mentions(parts[i], about[0])), 0)
    before, rest = "".join(parts[:start]), "".join(parts[start:])
    return before + (as_they_said(rest, given) if given else neutral(rest) if _GENDERED.search(rest) else rest)
