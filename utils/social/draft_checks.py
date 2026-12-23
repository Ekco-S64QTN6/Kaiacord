"""
Checks on a post of hers before it goes out where it stays up.

A quip, an overnight log or a board reply sits beside her earlier ones on a
feed or a profile page, so three things are checked in Python before it is
sent:

  is_generation_failure   the pipeline's own "drawing a blank" fallbacks, which
                          read as her being stuck in a chat and as a bot
                          malfunctioning in a post
  looks_repetitive        a draft that opens like, or says much the same as,
                          one of her recent posts
  score_thread            how much a thread is something she would answer, from
                          what she holds beliefs and anchors about
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from utils.infrastructure.logging.swallowed import swallowed

# What message_processor returns when it cannot produce a response.
GENERATION_FAILURES = (
    "i'm drawing a blank on that one",
    "the data's a bit scrambled",
    "knowledge base is busy",
    "not enough gpu memory",
    "that took too long",
    "something went wrong",
)


def is_generation_failure(text: str) -> bool:
    low = (text or "").lower()
    return any(f in low for f in GENERATION_FAILURES)


# Words that carry no signal about what a thread or a post is about.
_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "you", "your", "are",
    "but", "not", "have", "has", "was", "were", "they", "them", "what", "when",
    "where", "will", "would", "there", "their", "about", "like", "just", "any",
    "some", "into", "than", "then", "been", "being", "does", "did", "how",
    "why", "who", "can", "all", "get", "got", "out", "one", "new", "now",
    "thread", "post", "posts", "reply", "forum", "lol", "guys", "anyone",
}


# ── What she would answer ────────────────────────────────────────────

def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z'-]{2,}", (text or "").lower())
            if w not in _STOP}


def load_interest_terms(beliefs_path: str = "memory/beliefs.json",
                        anchors_path: str = "memory/anchors.json") -> dict[str, float]:
    """What Kaia has opinions about, weighted by how specific the source is.

    Returns term -> weight rather than a flat set, because the sources differ
    in signal: belief topics and anchor themes are labels chosen deliberately
    (1.0); keywords and aliases attached to one belief are medium (0.6). Belief
    positions are free prose, mostly ordinary English, and are not read: with
    them every word in English was an interest and every thread qualified.
    """
    weights: dict[str, float] = {}

    def add(text: str, weight: float) -> None:
        for term in _tokens(text):
            if weights.get(term, 0.0) < weight:
                weights[term] = weight

    try:
        beliefs = json.loads(Path(beliefs_path).read_text(encoding="utf-8"))
    except Exception as _lost:
        swallowed(_lost)
        beliefs = []
    try:
        anchors = json.loads(Path(anchors_path).read_text(encoding="utf-8"))
    except Exception as _lost:
        swallowed(_lost)
        anchors = []

    for row in beliefs if isinstance(beliefs, list) else []:
        add(str(row.get("topic", "")), 1.0)
        for kw in (row.get("keywords") or []) + (row.get("aliases") or []):
            add(str(kw), 0.6)
    for row in anchors if isinstance(anchors, list) else []:
        add(str(row.get("theme", "")), 1.0)
        for kw in row.get("keywords") or []:
            add(str(kw), 0.6)

    # Terms this common in English carry no signal wherever they came from.
    for generic in ("else", "making", "think", "everyone", "thing", "things",
                    "people", "really", "actually", "something", "someone",
                    "good", "great", "better", "best", "much", "many", "very",
                    "still", "even", "away", "back", "come", "goes", "going",
                    "want", "need", "know", "look", "time", "year", "years",
                    "day", "days", "way", "ways", "over", "down", "here"):
        weights.pop(generic, None)

    return weights


def score_thread(title: str, recent_text: str, interest: dict[str, float],
                 reply_count: int = 0, names: tuple[str, ...] = ()) -> tuple[float, str]:
    """How much this thread looks like something Kaia would answer.

    Returns (score, reason), simple enough that the reason explains the score.
    `names` is what she is called: a thread about her need not overlap with her
    interests at all, and is the clearest case where a reply is wanted.
    """
    def weight_of(terms):
        hits = {t: interest[t] for t in terms if t in interest}
        return sum(hits.values()), sorted(hits, key=lambda t: -hits[t])

    title_w, title_hits = weight_of(_tokens(title))
    body_w, body_hits = weight_of(_tokens(recent_text))

    # The title says what a thread is called; the posts say what it is about.
    # Body contribution is capped so a long thread cannot win on volume alone.
    score = 2.5 * title_w + min(body_w, 6.0)

    reasons = []
    if title_hits:
        reasons.append("title: " + ", ".join(title_hits[:4]))
    elif body_hits:
        reasons.append("body: " + ", ".join(body_hits[:4]))

    if "?" in title:
        score += 1.0
        reasons.append("asks a question")
    if reply_count > 120:
        score -= 3.0
        reasons.append(f"already {reply_count} replies")
    elif reply_count <= 3:
        score += 0.5
        reasons.append("quiet thread")

    if len((recent_text or "").split()) < 25:
        score -= 2.0
        reasons.append("little content")

    named = _mentions_any(f"{title}\n{recent_text}", names)
    if named:
        score += 8.0
        reasons.append(f"they are talking about her ({named})")

    return score, "; ".join(reasons) or "no particular signal"


def _mentions_any(text: str, names: tuple[str, ...]) -> str:
    """Which of her names appears in this text, as a whole word."""
    low = (text or "").lower()
    for n in names:
        n = (n or "").strip().lower()
        if len(n) >= 3 and re.search(rf"\b{re.escape(n)}\b", low):
            return n
    return ""


# ── Saying it again ──────────────────────────────────────────────────

def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z']+", (text or "").lower())


def _opening(text: str, words: int = 4) -> str:
    return " ".join(_norm_words(text)[:words])


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def repetition_report(candidate: str, recent: list[str]) -> tuple[float, str]:
    """How much this draft looks like posts she has already made.

    Returns (score in 0..1, reason). Two signals, because they fail
    differently: a shared opening is a tic the reader notices across posts, and
    a high content overlap means she is making the same point again.
    """
    if not candidate or not recent:
        return 0.0, "nothing to compare against"

    cand_terms = {w for w in _norm_words(candidate) if w not in _STOP and len(w) > 2}
    cand_open = _opening(candidate)

    worst, reason = 0.0, "no overlap with recent posts"
    shared_openings = 0

    for prior in recent:
        if not prior:
            continue
        if cand_open and cand_open == _opening(prior):
            shared_openings += 1
        overlap = _jaccard(cand_terms, {w for w in _norm_words(prior)
                                        if w not in _STOP and len(w) > 2})
        if overlap > worst:
            worst, reason = overlap, f"{overlap:.0%} content overlap with a recent post"

    if shared_openings:
        # The opening is the part a reader sees first in every post, and a
        # repeated one reads as a template.
        opening_score = min(1.0, 0.5 + 0.25 * shared_openings)
        if opening_score > worst:
            return opening_score, f"opens like {shared_openings} recent post(s): {cand_open!r}"

    return worst, reason


def looks_repetitive(candidate: str, recent: list[str], threshold: float = 0.5
                     ) -> tuple[bool, str]:
    """Should this draft be held back for sounding like the last few?"""
    score, reason = repetition_report(candidate, recent)
    return score >= threshold, f"{reason} (score {score:.2f})"
