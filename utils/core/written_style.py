"""Cleaning for what she writes to herself: reflections, the identity stream,
the continuity file, the self-model.

That text is read back into prompts, so a habit left in it is the next night's
example. The repairs are the ones her replies get (`defuse_ellipsis_affect`,
`undash`): an ellipsis or a dash is a pause inside a sentence, and a full stop
put in its place cuts the sentence in half ("which is. odd").
"""
import re

from utils.core.response_filter import EmergencyContaminationFilter
from utils.infrastructure.logging.kaia_logger import log_warning


def whole_sentences(text: str, limit: int) -> str:
    """As much of `text` as fits in `limit`, ending where a sentence ends."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    ends = [m.end(1) for m in re.finditer(r"([.!?…][\"”’')]*)(?=\s|$)", text[:limit])]
    return text[:ends[-1]].strip() if ends else text[:limit].rsplit(" ", 1)[0].strip()


#: Words a sentence goes on after.
_GOES_ON = frozenset("the a an and or but nor of because if its my your their our".split())


#: The two-letter words a sentence can stop on. Any other is a word cut short.
_SHORT = frozenset("""me it us up on in so do go no to be is am we he by at if ok ai tv pc id uk eu hi oh ha ah um uh mm vr ny la
dj cd iq pi ox ad ya yo""".split())


def breaks_off(text: str) -> bool:
    """Whether `text` stops inside a sentence: on a letter that is no word, on one cut
    short ("a reminder that connection co"), or on a word that needs another."""
    last = re.search(r"([^\W_]+)\s*\Z", text or "")
    if not last:
        return False
    word = last[1]
    before = (text or "")[:last.start()]
    if len(word) == 1 and word.isalpha():
        return word.lower() != "i" and bool(re.search(r"\s\Z", before)) and word.islower()
    if len(word) == 2 and word.isalpha() and word.islower() and word not in _SHORT | _GOES_ON:
        return bool(re.search(r"\s\Z", before)) and not re.search(r"[.!?…\"”’)]\s*\Z", text)
    return word.lower() in _GOES_ON and word.islower() and bool(before.strip())


def sanitize_style_artifacts(text: str) -> str:
    """Dashes, ellipses and single-asterisk emphasis out; sentences and paragraphs kept."""
    if not text:
        return text
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline

    result = PostGenerationSafetyPipeline.undash(text)
    result = EmergencyContaminationFilter.defuse_ellipsis_affect(result)
    # *word* keeps the word; **bold** is a markdown heading's and stays.
    result = re.sub(r'(?<!\*)\*(?!\*)([^*\n]+?)(?<!\*)\*(?!\*)', r'\1', result)
    result = re.sub(r'[ \t]+([,.])(?=\s|$)', r'\1', result)      # not " .env"
    result = re.sub(r',[ \t]*(?=[,.](?:\s|$))', '', result)
    result = re.sub(r'[ \t]{2,}', ' ', result)
    result = re.sub(r'[ \t]+\n', '\n', result)
    result = re.sub(r'\n{3,}', '\n\n', result)
    return result.strip()


_SENTENCE_SPLIT = re.compile(r'(?<=[.!?])(\s+)')


def _prefix(sentence: str) -> str:
    words = sentence.split()[:2]
    return ' '.join(words).lower().rstrip(',;:') if len(words) == 2 else ''


def sanitize_repetitive_starts(text: str, max_ratio: float = 0.4) -> str:
    """Where more than `max_ratio` of the sentences open on the same two words,
    every one after the first loses them. A loop like "it's... it's..." in her own
    earlier writing otherwise sets the next entry's shape."""
    if not text:
        return text
    parts = _SENTENCE_SPLIT.split(text)              # sentence, gap, sentence, gap, ...
    sentences = parts[0::2]
    prefixes = [_prefix(s) for s in sentences]
    if len(sentences) < 4:
        return text
    counts: dict[str, int] = {}
    for p in prefixes:
        if p:
            counts[p] = counts.get(p, 0) + 1
    if not counts:
        return text
    dominant = max(counts, key=lambda p: counts[p])
    if counts[dominant] / len(sentences) <= max_ratio:
        return text

    log_warning(f"Repetitive start detected: '{dominant}' in {counts[dominant]}/{len(sentences)} "
                f"sentences ({counts[dominant] / len(sentences):.0%}). Sanitizing.")
    seen = 0
    for i, p in enumerate(prefixes):
        if p != dominant:
            continue
        seen += 1
        if seen == 1:
            continue
        rest = sentences[i].split(None, 2)[2:]
        rest = rest[0].lstrip(' ,;:—–-') if rest else ''
        if rest:
            sentences[i] = rest[0].lower() + rest[1:]
    parts[0::2] = sentences
    return ''.join(parts)
