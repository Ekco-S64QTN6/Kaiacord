"""A line that speaks of her as "she" or "kaia", as she should read it: "you".

Told that a webcam was set up "so kaia can look around", she wonders what "she"
will see; asked "is she single?" by way of somebody else, she says to go and ask
her. The persona says "they are you, you are i", and notes beside the message
saying who "she" is change nothing: the model answers in the person the sentence
is written in. Put to her as "you", the same line is answered as herself.

Only plain cases are turned: "she" in a line about her that the speaker passes
on, and her name as the subject of a sentence, not to call her. It is the
prompt's wording for this one turn; what is kept is what was typed.
Pure Python, no model call.
"""
from __future__ import annotations

import re

_QUOTED = re.compile(r"[\"“][^\n]*[\"”]")

#: Her name as who a sentence is about: "can you make it where kaia can look
#: around", "my coworker says kaia is just a chatbot". Only after a word that
#: leads into a subject: "what we see with our eyes kaia is the light" and "are
#: you sure kaia is right" differ by nothing else. Nor when a question follows:
#: "so kaia is it raining" calls her, and so may "so kaia is the light on".
_LEADS_IN = (r"(?:(?P<opens>so|how|why|what|and|but)|where|that|if|when|while|because|whether|than|says?|said|thinks?|"
             r"thought|hopes?|bet|wish|guess|sure|seen|see|saw|watch|heard|let|make|made|have|until|till)")
_ASKED_OF = r"(?:you|u|i|we|it|that|this|there|these|those|he|she|they|any\w*|some\w*)"
_THING = r"(?:the|a|an|my|your|our|his|her|their)"
_NAMED = re.compile(
    rf"\b{_LEADS_IN}\s+(?P<her>kaia)(?:['’]s)?\s+(?!\w+\s+{_ASKED_OF}\b)"
    rf"(?(opens)(?!\w+\s+{_THING}\b))"
    r"(?:is|was|can|could|will|would|does|did|has|had|might|should|gets?|looks?|says?|said|thinks?|knows?|likes?|seems?)\b",
    re.IGNORECASE)
#: A pasted page or log is not somebody talking about her.
MAX_WORDS = 90
#: Somebody else's words about her are being passed on.
_PASSED_ON = re.compile(
    r"\b(?:ask(?:s|ed|ing)?|sa(?:id|ys|ying)|wr(?:ote|ites)|thinks?|thought|wonder(?:s|ed|ing)?|told|posted|commented)\b",
    re.IGNORECASE)
_SHE = re.compile(r"\b(?:she|her|hers|herself)(?:['’]s)?\b", re.IGNORECASE)
#: The words around a quotation that make it one about her. Her name alone does
#: not: "kaia, my sister said 'she's never coming back'" is about somebody else.
_ABOUT_HER = re.compile(
    r"\babout\s+(?:you|kaia)\b|\b(?:if|whether|that|when)\s+you(?:['’]re|\s+are)\b|\b(?:call(?:s|ed)?|describ\w+)\s+you\b"
    r"|\b(?:is|was)\s+(?:that|it|this)\s+(?:true|right|fair|accurate)\W+kaia\b", re.IGNORECASE)
#: "somebody on twitch asked me if she's single". A stranger in a public place,
#: asking about her: a friend, a sister or someone at work may be the "she".
_STRANGER_ASKED = re.compile(
    r"\b(?:some(?:body|one)|people|they|a\s+(?:viewer|stranger|guy|user|\w+\s+user))\s+"
    r"(?:on|in|over\s+on)\s+(?:the\s+|my\s+)?(?:twitch|discord|bluesky|reddit|youtube|stream|chat|forums?|server|x)\s+"
    r"(?:just\s+|keeps?\s+|also\s+)?ask\w*\s+(?:me\s+)?(?:if|whether|what|how|why|when|where)\s+(?=(?:she|her)\b)",
    re.IGNORECASE)


def speaks_of_her_as_she(own_words: str) -> bool:
    """A line about her, passed on, in which she is "she"."""
    text = own_words or ""
    if len(text.split()) > MAX_WORDS:
        return False
    if _STRANGER_ASKED.search(text):
        return True
    return bool(_PASSED_ON.search(text)) and any(
        _SHE.search(q) and _ABOUT_HER.search(text.replace(q, " ")) for q in _QUOTED.findall(text))


_BE = {"is": "are", "was": "were", "has": "have", "does": "do", "isn't": "aren't", "wasn't": "weren't",
       "hasn't": "haven't", "doesn't": "don't"}
#: Third-person verbs end in s; these words after "she" do too and are no verb.
_NOT_A_VERB = frozenset(("always", "sometimes", "perhaps", "besides", "as", "this", "thus", "its", "us", "yes", "plus"))
_SHE_IS = re.compile(r"\b(?:she|kaia)['’]s\s+(got|been|had|never\s+been)\b", re.IGNORECASE)
_SUBJECT = re.compile(r"\b(?:she)\s+((?:\w+ly|just|always|never|still|really|also|even|sometimes)\s+)?([a-z]+(?:n['’]t)?)\b",
                      re.IGNORECASE)


def _verb(word: str) -> str:
    """"gets" as it goes with "you"."""
    low = word.lower().replace("’", "'")
    if low in _BE:
        return _BE[low]
    if low in _NOT_A_VERB or not low.endswith("s") or low.endswith("ss") or len(low) < 4:
        return word
    if low.endswith("ies") and len(low) > 4:
        return word[:-3] + "y"
    if low.endswith(("sses", "shes", "ches", "xes", "oes", "zzes")):
        return word[:-2]
    return word[:-1]


def _she_to_you(text: str) -> str:
    """A line about "she", said to her."""
    text = _SHE_IS.sub(lambda m: f"you've {m.group(1)}", text)
    text = re.sub(r"\bshe['’]s\b", "you're", text, flags=re.IGNORECASE)
    text = re.sub(r"\bshe['’](d|ll)\b", r"you'\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(is|was|has|does)\s+she\b", lambda m: f"{_BE[m.group(1).lower()]} you", text, flags=re.IGNORECASE)
    text = _SUBJECT.sub(lambda m: f"you {m.group(1) or ''}{_verb(m.group(2))}", text)
    text = re.sub(r"\bshe\b", "you", text, flags=re.IGNORECASE)
    text = re.sub(r"\bherself\b", "yourself", text, flags=re.IGNORECASE)
    text = re.sub(r"\bhers\b", "yours", text, flags=re.IGNORECASE)
    text = re.sub(r"\bher\b(?=\s*(?:[.,!?;:\"”)]|$|(?:and|or|but|to|at|in|on|off|up|out|about|if|when|who|what|for|with|"
                  r"from|again|now|too|that|this|a|an|the|is|was)\b))", "you", text, flags=re.IGNORECASE)
    return re.sub(r"\bher\b", "your", text, flags=re.IGNORECASE)


def _quote_about_her(quoted: str) -> str:
    """A question a stranger put to the speaker about her, as the speaker would
    put it to her: "how do you tell if she's lying" is "how do i tell if you're
    lying". Words quoted inside it are left alone."""
    inner = quoted[1:-1]
    parts = re.split(r"([\"“][^\"”]*[\"”])", inner)
    for i in range(0, len(parts), 2):
        asked = re.sub(r"\b(do|did|can|could|would|should|will)\s+you\b", r"\1 i", parts[i], flags=re.IGNORECASE)
        parts[i] = _she_to_you(asked)
    return quoted[0] + "".join(parts) + quoted[-1]


def to_her(own_words: str) -> str:
    """The speaker's words as she should read them: a line that speaks of her as
    "she" or "kaia" turned to "you". Anything else comes back unchanged."""
    text = own_words or ""
    if len(text.split()) > MAX_WORDS:
        return text
    if speaks_of_her_as_she(text):
        quotes = [q for q in _QUOTED.findall(text) if _SHE.search(q)]
        for q in quotes:
            text = text.replace(q, _quote_about_her(q), 1)
        if not quotes:
            at = _STRANGER_ASKED.search(text)
            if at:
                text = text[:at.end()] + _she_to_you(text[at.end():])
        return text
    quoted = [(m.start(), m.end()) for m in _QUOTED.finditer(text)]

    def you(m):
        if any(a <= m.start() < b for a, b in quoted):
            return m.group(0)
        lead, rest = text[m.start():m.start("her")], text[m.end("her"):m.end()]
        if re.match(r"['’]s\b", rest):
            return f"{lead}your{rest[2:]}"
        gap, verb = re.match(r"(\s+)(\S+)", rest).groups()
        return f"{lead}you{gap}{_verb(verb)}"
    return _NAMED.sub(you, text)
