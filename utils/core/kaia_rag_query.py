"""
RAG Query Mixin — Retrieval, Scoring & Search
===============================================

Contains:
- _route_retrieval_strategy: Strategy routing based on intent/category
- _get_summarization_nodes: Full-content retrieval for summarization  
- _target_indices: Index selection and count planning
- _execute_hybrid_retrieval: Vector + BM25 hybrid search
- _resolve_identity_mappings: The ids a user's records are filed under
- _score_and_filter_nodes: RRF scoring, boosting, and filtering
- get_context_for_hallucination_check: Context fetch for fact-checking
- retrieve: Main entry point for RAG queries
- get_recent_highlights: Log scanning for interesting events
- search_recent_events: Targeted event search
- detect_hallucination: Hallucination detection wrapper
"""

import os
import re
import asyncio
import time
import math
import random
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple, Set

from llama_index.core.schema import NodeWithScore

from utils.infrastructure.logging.kaia_logger import (
    log_success, log_info, log_warning, log_error, log_action, log_debug
)
from utils.infrastructure.logging.swallowed import swallowed
from utils.infrastructure.system.gc_quiet import no_collection
from utils.infrastructure.system.yaml_config import config
from utils.core.kaia_rag_retriever import (
    SimpleBM25Retriever, HybridRetriever, copy_node_with_retrieval_method,
    thread_safe_rag_operation,
)
from utils.core.context_optimizer import Intent
from utils.core.rag_utils import LINKED_ACCOUNTS, inside_folder, log_owner, log_speakers, name_now
from utils.core.private_turn import diagnostic_detail


# Knowledge candidates fetched for a news turn, so recency has a field to rank.
NEWS_CANDIDATE_POOL = 30


class RetrievalResults(list):
    """List-compatible nodes carrying metadata for this exact retrieval call."""

    def __init__(self, values=(), *, confidence: float = 0.0, node_count: Optional[int] = None):
        super().__init__(values)
        self.retrieval_confidence = float(confidence)
        self.retrieval_node_count = int(len(self) if node_count is None else node_count)
        #: On a question about somebody's life: whose, and their own lines near it (`told_note`).
        self.told: Optional[Dict[str, Any]] = None
        #: The search itself broke: nothing found is then not nothing there.
        self.failed = False
# The newest briefs offered to a news turn regardless of similarity.
LATEST_NEWS_FILES = 3
# A news turn asking for what is current, not for a period it names.
_FRESH_NEWS = re.compile(r"\b(?:latest|today|tonight|recent(?:ly)?|current|this week|now|new|yesterday|breaking)\b", re.I)
# "Thoughts on the news": the news as such is what is new, unless a period is named.
_THE_NEWS = re.compile(r"\b(?:the|any|this|that)\s+(?:\w+\s+)?(?:news|headlines?)\b", re.I)
# A question that names when, so age is not a reason to rank news down.
_NAMED_PERIOD = re.compile(
    r"\b(?:january|february|march|april|may|june|july|august|september|october|"
    r"november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|"
    r"last (?:week|month|year|spring|summer|autumn|fall|winter)|20\d\d|\d+ (?:days|weeks|months) ago)\b", re.I)


def _asks_for_newest(query_lower: str) -> bool:
    """Whether a news turn wants the newest briefs. Without them "thoughts on the news"
    found nothing to read, and the headlines in the answer were invented."""
    return bool(_FRESH_NEWS.search(query_lower)
                or (_THE_NEWS.search(query_lower) and not _NAMED_PERIOD.search(query_lower)))


_QUESTION_OPENER = re.compile(r"\s*(?:kaia[,\s]+)?(?:who|what|when|where|why|how|which|tell me|explain|define|describe)\b")
# Words of five letters or more that are small talk, not a topic.
_CHATTER = frozenset("""
hello there thanks thank sorry night morning evening today tonight doing going
really right sleep tired about think where which whats what's still again maybe
anyone anybody someone thoughts okay sounds guess
""".split())
# How much a chat log counts on a news turn, and the cue that restores it.
NEWS_TURN_LOG_WEIGHT = 0.6
_CONVERSATION_CUE = re.compile(r"\b(?:we|us|our|you said|i said|remember|talked|told)\b", re.I)
# Words in a news question that are not its topic.
_NEWS_FILLER = frozenset("""
news headlines headline latest today tonight recent recently current events this week now new
yesterday breaking what what's whats about any anything happening happened going with the
tell give show and for are there has have been kaia you your me some from over
interesting good big cool notable noteworthy important major exciting worth else lately
out there's stuff things much really world
thoughts thought think opinion take make did does seen see read heard hear brief briefs
""".split())


def _trace_whole_document(query: str, results: "RetrievalResults", channel=None) -> None:
    """Record a whole-document retrieval in the !explain trace.

    These paths return before the ordinary record, so `!explain` showed the
    previous retrieval under the next reply, with no question attached.
    """
    try:
        from utils.infrastructure.monitoring.retrieval_trace import record
        record(query, results.retrieval_confidence, results, channel=channel)
    except Exception as _lost:
        swallowed(_lost)


# Days for a source's weight to halve with age. A news brief is stale in
# weeks, a conversation in months, a dream's reflection slower still.
# `performance.rag_recency_half_life_days` sets the chat-log value;
# `performance.rag_recency_half_life_by_type` overrides any type.
RECENCY_HALF_LIFE_DAYS = {"user_logs": 90, "news": 30, "dream": 180, "kaia_reflection": 180}


#: A night's dream, and the documents her dreams are consolidated into.
DREAM_TYPES = ("dream", "kaia_reflection")


def recency_half_lives(config) -> dict:
    lives = dict(RECENCY_HALF_LIFE_DAYS)
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
    try:
        logs = config.get("performance.rag_recency_half_life_days", None)
        if number(logs):
            lives["user_logs"] = float(logs)
        by_type = config.get("performance.rag_recency_half_life_by_type", None)
        if isinstance(by_type, dict):
            lives.update({str(k): float(v) for k, v in by_type.items() if number(v)})
    except Exception as _lost:
        swallowed(_lost)
    return lives


#: A request that names a file outright ("… Linux Update October 2026.md").
_NAMED_FILE = re.compile(r"[\w'][\w ,'&()\-]*\.(?:md|txt|pdf|epub|html?)\b")
#: A question about the asker's own life. Anyone's logs answered these: asked
#: "what's my dog called?" she said the name of somebody else's cat, and "what does
#: my sister do?" was handed another person's sister.
_OWN_LIFE = re.compile(
    r"\b(?:what|who|where|when|which|whose)(?:['’]?s|\s+(?:is|are|was|were))\s+(?:the\s+\w+\s+of\s+)?my\b"
    r"|\b(?:what|who|where|when|which)\b[^.?!\n]{0,30}?\b(?:do|did|am|was|have|had)\s+i\b"
    r"|\b(?:do|did|don['’]?t|didn['’]?t|can|could)\s+you\s+(?:even\s+|still\s+)?(?:remember|know|recall)\s+"
    r"(?:my\b|me\b|(?:what|where|who|when|which)\s+(?:i|my)\b|anything\s+about\s+me\b)"
    r"|\bwho\s+am\s+i\b|\bwhat\s+do\s+you\s+(?:know|remember)\s+about\s+me\b"
    r"|\b(?:what|who|where|when|which|whose)\b[^.?!\n]{0,30}?\b(?:do|did|does|is|are|was|were|has|had)\s+my\b"
    r"|\b(?:what|who|where|when|which)\b[^.?!\n]{0,60}?\bi\s+(?:used\s+to|told\s+you|mentioned)\b"
    r"|\bhow\s+(?:old|many|long|far)\b[^.?!\n]{0,30}?\b(?:(?:do|did|have|am)\s+i|(?:is|are|was|were|has|have|did|does)\s+my)\b",
    re.I)
OWN_LIFE_MAX_WORDS = 25
OWN_LOG_POOL = 8
OWN_LINES_KEPT = 4
#: One person's passages are found by meaning and by words, and ranked by 1 / (this +
#: rank) in each, added up. Low, so that being first in one of the two is enough: a
#: passage is a page of mixed chat, and the one line that answers is often near
#: nothing by meaning.
OWN_RANK_K = 5


def asks_about_self(own_words: str) -> bool:
    """Whether the asker's own logs, and nobody else's, can answer this."""
    return len(own_words.split()) <= OWN_LIFE_MAX_WORDS and bool(_OWN_LIFE.search(own_words))


#: How often a name must head a line of someone's newest logs to be one they go by.
NAME_MIN_LINES = 3


def current_names(logs_dir: str, folders: List[str]) -> Dict[str, str]:
    """person's id -> the name they go by now."""
    return {uid: name_now(os.path.join(logs_dir, folder)) for folder in folders
            if (uid := folder.rpartition("_")[2]).isdigit() and not folder.startswith("Kaia-")}


def names_people_go_by(logs_dir: str, folders: List[str]) -> Dict[str, Set[str]]:
    """folder -> the lowercased names its person is called by: the folder's, the display
    names heading their newest logs, and the first word of a longer one when it is nobody
    else's. A folder keeps the name someone first had: "who is guardngnowm?" found no
    such person, and nobody types "tenno henka"."""
    names: Dict[str, Set[str]] = {}
    for folder in folders:
        stem, _, uid = folder.rpartition("_")
        known = {stem.replace("_", " ").lower()}
        if uid.isdigit() and not folder.startswith("Kaia-"):
            known |= {n.lower() for n, c in log_speakers(os.path.join(logs_dir, folder)).items()
                      if c >= NAME_MIN_LINES and len(n) >= 3}
        names[folder] = known
    firsts: Dict[str, Set[str]] = {}
    for folder, known in names.items():
        for n in known:
            if " " in n and len(n.split()[0]) >= 4:
                firsts.setdefault(n.split()[0], set()).add(folder)
    for first, owners in firsts.items():
        if len(owners) == 1:
            names[next(iter(owners))].add(first)
    return names


def _across(items: list, limit: int) -> list:
    """`limit` of `items` spread evenly from the first to the last: a week's
    recap covers the week, not its last evening."""
    if len(items) <= limit or limit < 2:
        return items[:limit]
    return [items[round(i * (len(items) - 1) / (limit - 1))] for i in range(limit)]


_LEADING_ASK = re.compile(r"^(?:(?:provide|give|me|us|do|a|an|the|quick|short|brief|of|on|for)\s+)+")
_DISK_CHUNK_CHARS = 4000          # about what the indexer's 1,000-token chunks hold
_DISK_READ_CHARS = 10_000_000     # of one document asked for by name: twelve long novels


def _missing_document_node(name: str) -> Dict[str, Any]:
    """What she is told when the file asked for is not in her knowledge base:
    otherwise ordinary retrieval runs, and she summarises a document she has
    never read from whatever it brought back."""
    return {
        "content": (f"The file the user asked for, \"{name}\", is not in your knowledge base. "
                    "You have not read it. Say you can't find it; do not describe its contents."),
        "metadata": {"source_type": "missing_document", "file_path": name,
                     "retrieval_method": "summarization"},
        "label": f"Not found: {name}",
        "score": 1.0,
    }


def _whole_document(chunks, query_words, path) -> List[Dict[str, Any]]:
    """A document's chunks, in order, for summarising. Over 16 chunks it keeps
    the opening eight, the four middle chunks most relevant to the request,
    and the last four."""
    selected = chunks
    if len(chunks) > 16:
        head, tail, middle = chunks[:8], chunks[-4:], chunks[8:-4]
        picked = []
        if query_words and middle:
            def _rel(c):
                txt = c[0].lower()
                return sum(1 for w in query_words if w in txt)
            picked = [c for c in sorted(middle, key=_rel, reverse=True)[:4] if _rel(c) > 0]
        if not picked:
            picked = middle[:4]
        keep = {id(c) for c in head + picked + tail}
        selected = [c for c in chunks if id(c) in keep]
    if len(selected) < len(chunks):
        at = {id(c): i for i, c in enumerate(chunks, 1)}
        selected = [(c[0], dict(c[1], part=at[id(c)], parts=len(chunks))) for c in selected]
        label = f"{len(selected)} of {len(chunks)} parts: {os.path.basename(path)}"
    else:
        label = f"Full Content: {os.path.basename(path)}"
    return [{"content": text, "metadata": meta, "label": label, "score": 1.0} for text, meta in selected]


def _document_results(nodes: List[Dict[str, Any]]) -> "RetrievalResults":
    """A whole document as a retrieval result. That a file is not there is an answer
    with nothing behind it: no passages, and no confidence in a match."""
    found = sum((n.get("metadata") or {}).get("source_type") != "missing_document" for n in nodes)
    return RetrievalResults(nodes, confidence=1.0 if found else 0.5, node_count=found)


#: Every chunk scores 0.8 or better on cosine alone, and the best keyword hit ranks first
#: however little it matched, so a top-k is always full: "yes." brought the Hitchhiker's
#: Guide. Found by both searches says no more than that: a cat and a keyboard brought a
#: novel. What was found has to be about the message (`SimpleBM25Retriever.on_topic`).
#: A question may still get the nearest two by meaning, since it may be asking in other
#: words than the document's, and (asked with or without its mark) a keyword hit on its topic.
NEAREST_ON_A_QUESTION = 2
_QUESTION = re.compile(
    r"\?|^\W*(?:(?:hey|hi|so|and|ok|okay)\W+)?(?:kaia\W+)?(?:who|whose|what|when|where|which|why|how|tell\s+me|talk\s+(?:to\s+me\s+)?about|"
    r"explain|describe|define)\b", re.I)


def without_padding(nodes: List[Dict[str, Any]], query: str, strategy=None) -> List[Dict[str, Any]]:
    """`nodes` without the documents that are only there to fill the top-k, on an
    ordinary turn. Needs a keyword hit somewhere to know keyword search is running;
    a turn with none is left as it is, and so is any turn asking for a document. A
    document the turn's own words name ("named": two words of its title, or a rare one;
    "stats" names nothing) is never padding."""
    if strategy not in (None, "", "GENERAL", "CONVERSATIONAL"):
        return nodes
    methods = [(n.get("metadata") or {}).get("retrieval_method") for n in nodes]
    if not any(m in ("hybrid", "bm25") for m in methods):
        return nodes
    asks = bool(_QUESTION.search(query))
    allowed = NEAREST_ON_A_QUESTION if "?" in query else 0
    kept = []
    for node, method in zip(nodes, methods):
        meta = node.get("metadata") or {}
        if meta.get("source_type") == "general_knowledge" and not node.get("named"):
            about = method != "vector" and meta.get("_on_topic", True)
            if method == "bm25" and not (asks and about):
                continue
            if not about:
                if allowed <= 0:
                    continue
                allowed -= 1
        kept.append(node)
    return kept


#: Words that name no document, in a question and in a file's name.
_QUERY_STOPS = {
    # Articles, prepositions, conjunctions
    "the", "a", "an", "of", "and", "or", "to", "in", "is", "for",
    "with", "on", "at", "by", "from", "not", "but", "so", "if",
    # Pronouns
    "i", "me", "my", "you", "your", "he", "she", "it", "its",
    "we", "our", "they", "them", "their", "this", "that", "who",
    # Common verbs (prevent spurious matches on titles like
    # "What is ChatGPT doing and why does it work")
    "do", "does", "doing", "did", "done", "have", "has", "had",
    "am", "are", "was", "were", "been", "being",
    "can", "could", "will", "would", "should", "may", "might",
    "get", "got", "go", "going", "gone", "come", "came",
    "make", "made", "take", "took", "give", "say", "said",
    "know", "think", "want", "need", "like", "feel", "seem",
    "work", "working", "use", "try", "find", "tell", "ask",
    # Question words (critical — appear in many document titles)
    "what", "why", "how", "when", "where", "which",
    # Common adverbs/adjectives
    "just", "about", "also", "still", "even", "very", "really",
    "much", "more", "well", "now", "then", "here", "there",
    "only", "some", "any", "all", "no", "yes", "up", "out",
    # Bot-specific
    "kaia", "file", "doc", "document", "check", "look", "read",
    "chance",
}
_FNAME_STOPS = {
    "the", "a", "an", "for", "and", "or", "of", "to", "in", "is",
    "what", "why", "how", "when", "where", "which", "who",
    "do", "does", "doing", "did", "it", "its", "not",
    "are", "was", "were", "been", "being", "has", "have", "had",
}
#: Shared with a file's name, these say nothing about it: "have you thought about that"
#: shares four words with "have you thought about everything yet", and a filename match
#: is worth more than anything else a chunk can score.
_FILENAME_NOISE = _QUERY_STOPS | _FNAME_STOPS | {
    "book", "books", "transcript", "transcripts", "podcast", "blog", "report", "article", "paper",
    "one", "two", "new", "there", "thing", "things", "people", "good", "real",
    "could", "never", "every", "more", "most", "behind", "entire", "day", "days", "part", "time", "back", "re"}


#: Her own reflections are filed under the person or book they are about, so a name alone
#: does not ask for one: "Robin will report back" is no request for "Robin.md".
_REFLECTIONS = "/kaia_dreams/"


def _name_words(text: str) -> Set[str]:
    """The words of a file's name, or of a request for one, that tell it from the next.

    Not what kind of file it is ("Transcript -", "Blog -"), nor a single letter or a number.
    """
    return {w for w in re.findall(r"[^\W_]+", text.lower())
            if len(w) > 1 and not w.isdigit()} - _FILENAME_NOISE


#: Words that ask and name nothing: a question made of them alone has no keywords.
_ASKING = _FNAME_STOPS | {"i", "me", "my", "you", "your", "he", "she", "they", "him", "her", "them", "tell", "about",
                          "know", "remember", "can", "could", "anything", "something", "more", "kaia", "am", "s", "re"}


class RAGQueryMixin:
    """Mixin class providing retrieval and query methods for KaiaRAG."""

    embed_model: Any    # set by KaiaRAG
    knowledge_base_dir: str
    _data_lock: Any

    #: One llama_index index per type; built by KaiaRAG.
    indices: Dict[str, Any]

    # Pre-compiled filename reference patterns for the fast path in retrieve().
    # Hoisted to class level to avoid list reconstruction on every call.
    _FILENAME_REF_PATTERNS = [
        # Explicit file mentions: "the file X", "file called X", "article named X"
        re.compile(r'\b(?:the\s+)?(?:file|doc|document|article|whitepaper|paper)\s+(?:called\s+|named\s+|is\s+|labeled\s+)?["\']?([\w\-\.]{4,})["\']?', re.IGNORECASE),
        # Action cues: "summarize/check/read/explain/review/look at/tell me about the file X"
        re.compile(r'(?:summarize|summary\s+of|tell\s+me\s+about|what\s+is\s+in|what\s+does\s+.*?\s+say|explain|review|check|read|look\s+at|open|breakdown\s+of|browse)\s+(?:the\s+)?(?:file\s+|doc\s+|document\s+|article\s+|paper\s+|whitepaper\s+)?(?:called\s+|named\s+)?["\']?([\w\-\.]{4,})["\']?', re.IGNORECASE),
        # Explicit filename with standard extension (.md, .txt, .pdf, .docx, .json, .yaml)
        re.compile(r'\b([\w\-]{4,}\.(?:md|txt|pdf|docx|json|yaml|yml))\b', re.IGNORECASE),
        # Date-prefixed slugs: "2026-09-01_apollo-ai-labor-market-impact"
        re.compile(r'\b(\d{4}-\d{2}-\d{2}[-_][\w\-]{4,})\b', re.IGNORECASE),
        # Multi-hyphenated or multi-underscore slugs: "the-rise-and-fall-of-agent-civilizations"
        re.compile(r'\b([a-zA-Z0-9]+(?:[-_][a-zA-Z0-9]+){2,})\b'),
        # Specific named research documents
        re.compile(r'\b((?:aquarium|setup|research|migration|report|apollo|backsliding|agent-civilizations|agent\s+civilizations)\s+(?:research|setup|for|doc|file|whitepaper|article|report)?)\s*(?:for\s+kaia)?\b', re.IGNORECASE),
    ]

    # Does this turn ask about a document at all? The filename patterns above
    # are loose on their own — "explain this", "state-of-the-art" and the bare
    # word "research" all match — and both shortcuts below replace retrieval
    # with one whole document at full confidence. On their own they fired on
    # idle quips ("ai" and "international" shared with a report title) and on
    # ordinary conversation. A turn has to name a document, or carry an
    # explicit filename, before either shortcut or summarisation routing runs.
    #: Longest message the manifest title fast path will treat as a request
    #: for a document by name.
    FAST_PATH_MAX_WORDS = 30

    _DOC_CUE = re.compile(
        r"\b(?:documents?|docs?|reports?|articles?|papers?|whitepapers?|files?|"
        r"transcripts?|essays?|books?|pdfs?|summar(?:y|ies|i[sz]e))\b"
        r"|\b[\w\-]{4,}\.(?:md|txt|pdf|docx|json|ya?ml)\b"
        r"|\b\d{4}-\d{2}-\d{2}[-_][\w\-]{4,}\b",
        re.IGNORECASE)

    def _is_stale_replacement_node(self, node, manifest_stale_ids: Optional[Set[str]] = None) -> bool:
        """Check candidate copies against the authoritative docstore and manifest."""
        metadata = getattr(node, "metadata", {}) or {}
        if metadata.get("_rag_replacement_stale"):
            return True
        node_id = getattr(node, "node_id", None)
        if not node_id:
            return False
        if manifest_stale_ids is not None and node_id in manifest_stale_ids:
            return True
        if manifest_stale_ids is None:
            for entry in getattr(self, "indexed_files", {}).values():
                if node_id in entry.get("stale_nodes", []):
                    return True
        indices = getattr(self, "indices", {}) or {}
        if not indices:
            # No store is loaded to be authoritative over this candidate.
            return False
        # BM25/vector retrieval may hold a detached pre-marker copy. Re-read
        # the stored node by ID. In this app's SimpleVectorStore all live nodes
        # also exist in the docstore; a vector-only ID is an orphan from a
        # partial insert/delete and must never reach a prompt.
        found_in_docstore = False
        for index in indices.values():
            try:
                docstore = index.storage_context.docstore
                # Read once: it can be deleted between being asked about and being read.
                current = docstore.get_node(node_id, raise_error=False)
                if current is None:
                    continue
                if (getattr(current, "metadata", {}) or {}).get("_rag_replacement_stale"):
                    return True
                found_in_docstore = True
            except Exception as _lost:
                # Fail closed if the candidate's authoritative store cannot be read.
                swallowed(_lost)
                return True
        return not found_in_docstore

    def _title_match(self, query_words: set, fname_stops: set,
                     strict_identity: bool = False,
                     allowed_user_ids: Optional[Set[str]] = None):
        """(path, overlap) of the best permitted indexed filename/title match.

        Identity-scoped callers must not select another user's log path before
        the whole-document resolver gets a chance to enforce its own checks.
        """
        best_path, best_score, best_overlap = None, 0.0, set()
        for mpath in list(self.indexed_files):   # concurrent-mutation safe copy
            if (_REFLECTIONS in mpath
                    or not self._summary_path_allowed(mpath, strict_identity, allowed_user_ids)):
                continue
            words = _name_words(os.path.splitext(os.path.basename(mpath))[0]) - fname_stops
            if not words:
                continue
            overlap = query_words & words
            score = len(overlap) / len(words)
            if len(overlap) >= 2 and any(len(w) >= 6 for w in overlap) and score >= 0.3 and score > best_score:
                best_path, best_score, best_overlap = mpath, score, overlap
        return best_path, best_overlap

    @classmethod
    def _is_document_request(cls, query_lower: str) -> bool:
        return bool(cls._DOC_CUE.search(query_lower))

    @staticmethod
    def _own_words(query: str) -> str:
        """What the user typed, lowercased: no reply context, fetched page or URL.

        Whether a turn asks for a stored document is a question about the
        user's words. Asked of the whole enriched turn, a pasted link whose
        page said "document" and "memory systems" was routed as a request to
        summarise the HyMem paper, and its sixteen chunks became the context
        for a reply about something else.
        """
        from utils.core.sanitizer import user_authored_text
        own = user_authored_text(query or "")
        return re.sub(r"\S+://\S+", " ", own).lower()

    def _route_retrieval_strategy(self, category: str, query_lower: str, intent: Optional[Intent],
                                  own_lower: Optional[str] = None) -> Dict[str, Any]:
        """Determine the retrieval strategy and flags based on intent and category."""
        strategy = intent.suggested_strategy if intent else None
        
        is_kaia_query = (category == "identity")
        is_social_identity = (category == "social_identity")
        is_dream_query = (category == "dream")
        is_entity_query = (category == "entity")
        is_news_query = (category == "news")
        is_casual = (category == "casual" or category == "greeting"
                     or (len(query_lower.split()) <= 4 and not self._is_short_question(query_lower)))

        # Detect explicit document/file review or summarization requests
        is_doc_query = False
        is_code_or_log = (
            "```" in query_lower or
            "traceback" in query_lower or
            "calling ollama" in query_lower or
            "action:" in query_lower or
            "error:" in query_lower or
            "log_info" in query_lower
        )
        own = query_lower if own_lower is None else own_lower
        if not is_code_or_log and self._is_document_request(own):
            for pat in self._FILENAME_REF_PATTERNS:
                if pat.search(own):
                    is_doc_query = True
                    break

        if is_doc_query and (strategy in [None, "EXPLORATORY_DIALOGUE", "PRECISE_RECALL", "CREATIVE_ASSOCIATION"] or any(w in own for w in ["summarize", "summary", "overview", "breakdown", "what is in", "what does", "about", "read", "check"])):
            strategy = "SUMMARIZATION"

        if strategy == "PRECISE_RECALL":
            # About her only when she is the subject. Nearly every message
            # opens by addressing her, so "kaia" at the start says nothing, and
            # "who"/"what" as substrings matched "whole" and "whatever": "kaia,
            # tell me about Neuromancer" was routed as a question about Kaia,
            # which damps book prose.
            subject = re.sub(r"^\W*kaia\b\W*", "", own)
            if re.search(r"\b(you|your|yours|yourself|kaia)\b", subject):
                is_kaia_query = True
            else:
                is_entity_query = True
        elif strategy == "RELATIONAL_MIRROR":
            is_social_identity = True
        elif strategy == "DREAM_RECALL" or (strategy == "ASSOCIATIVE_WANDERING" and "dream" in query_lower):
            is_dream_query = True
        elif strategy == "SYNTHESIS_SCAN":
            is_news_query = True
        elif strategy in ["SOCIAL_GREETING", "COMMAND_EXECUTION"]:
            is_casual = True

        return {
            "strategy": strategy,
            "is_kaia_query": is_kaia_query,
            "is_social_identity": is_social_identity,
            "is_dream_query": is_dream_query,
            "is_entity_query": is_entity_query,
            "is_news_query": is_news_query,
            "is_casual": is_casual,
            "is_followup_query": (not intent and len(query_lower.split()) <= 6 and not is_kaia_query and not is_social_identity and not is_dream_query)
        }

    @staticmethod
    def _summary_path_allowed(path: str, strict_identity: bool = False,
                              allowed_user_ids: Optional[Set[str]] = None) -> bool:
        """Apply normal user-log identity scope to whole-document shortcuts.

        The normal scorer filters user_logs using the owner directory's ID.
        These shortcuts return before scoring, so they must enforce the same
        rule themselves. Non-log knowledge documents remain available.
        """
        normalized = os.path.realpath((path or "").replace("\\", "/")).replace("\\", "/")
        marker = "/user_logs/"
        normalized = "/" + normalized.lstrip("/")
        if marker not in normalized:
            return True
        # Four people have an `interactions_20261226.md`, and everybody a profile: asked
        # for as documents, whose came back was up to the order of the manifest.
        if not strict_identity:
            return False
        remainder = normalized.split(marker, 1)[1]
        owner_folder = remainder.split("/", 1)[0]
        if not owner_folder:
            return False
        allowed = {str(uid) for uid in (allowed_user_ids or ()) if uid is not None}
        return log_owner(owner_folder)[0] in allowed

    def _get_summarization_nodes(
        self, query_lower: str, target_path: Optional[str] = None,
        strict_identity: bool = False, allowed_user_ids: Optional[Set[str]] = None,
        asked: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Identify a target file for summarization and retrieve its content.

        Identity-scoped turns may only summarize the requester's or a named
        person's user-log files, matching the normal retrieval scorer.
        """
        # Stopword set and query token set are needed on BOTH branches below: the fast
        # path skips filename matching entirely but still feeds query_words into the
        # relevance scoring for middle-chunk selection further down. Bind them up front
        # so query_words can never be referenced before assignment.
        stopwords = {
            "the", "a", "an", "of", "and", "or", "to", "in", "is", "for", "with",
            "on", "at", "by", "from", "you", "have", "kaia", "about", "what", "how"
        }
        query_words = {
            re.sub(r"'s$", "", t)
            for t in (set(re.findall(r'\w+', query_lower)) - stopwords)
            if not t.isdigit()
        }

        # Fast path if explicit target_path was already resolved by caller
        if target_path and target_path in self.indexed_files:
            if not self._summary_path_allowed(target_path, strict_identity, allowed_user_ids):
                log_warning(f"[summarize] refusing identity-scoped access to another user's log: {diagnostic_detail(target_path)}")
                return []
            target_file_path = target_path
            best_match_score = 100.0
            if asked:
                # The document is settled; what is being asked of it chooses its chunks.
                # Its own title's words are in every one of them.
                title = set(re.findall(r"\w+", query_lower))
                query_words = {t for t in re.findall(r"\w+", asked) if len(t) > 2} - stopwords - title
        else:
            # Guard: if the query is very long, it's conversational text, not a file reference.
            if len(query_lower.split()) > 35:
                log_debug("_get_summarization_nodes: query too long for file reference — skipping")
                return []

            target_file_path = None
            best_match_score = 0
            fits_several = False
            
            # Strip all reference phrasing and bot name so only filename/title tokens remain
            query_cleaned = query_lower
            for _strip in [
                "summarize", "summary of", "check the file called", "check the file named",
                "check the file", "kaia check", "look at the file", "read the file",
                "the file called", "the file named", "called", "named", "file", "doc",
                "document", "article", "whitepaper", "paper", "tell me about", "what is in",
                "what does", "say", "explain", "review", "can you", "please", "give me a",
                "overview of", "breakdown of"
            ]:
                query_cleaned = re.sub(rf"\b{re.escape(_strip)}\b", " ", query_cleaned)
            query_cleaned = re.sub(r'\bkaia\b', ' ', query_cleaned, flags=re.IGNORECASE)
            query_cleaned = re.sub(r'\s+', ' ', query_cleaned).strip()
            query_cleaned = re.sub(r"'s\b", "", query_cleaned)
            
            # Refine the pre-bound token set using the phrase-stripped query, which is a
            # better signal for filename matching than the raw query.
            raw_query_tokens = set(re.findall(r'\w+', query_cleaned)) - stopwords
            query_words = {re.sub(r"'s$", "", t) for t in raw_query_tokens if not t.isdigit()}
            naming_words = _name_words(query_cleaned)

            def _tokens_match(qt, ft):
                # The same word with another ending ("model", "models"). "d", all that is
                # left of "You'd", began every "did" and "discussion", and "over" "Overtime".
                return qt == ft or (min(len(qt), len(ft)) >= 4 and abs(len(qt) - len(ft)) <= 3
                                    and (ft.startswith(qt) or qt.startswith(ft)))

            # Snapshot: background indexing mutates this dict concurrently, which
            # raised "dictionary changed size during iteration" and aborted the
            # whole retrieval (kaiacord.log, 00:34:54).
            for path, meta in sorted(self.indexed_files.items()):
                if not self._summary_path_allowed(path, strict_identity, allowed_user_ids):
                    continue
                fname = os.path.basename(path).lower()
                fname_no_ext = os.path.splitext(fname)[0]
                clean_slug = re.sub(r'^\d{4}[-_]\d{2}[-_]\d{2}[-_]', '', fname_no_ext)
                doc_title = (meta.get("title", "") if isinstance(meta, dict) else "").lower()

                if _REFLECTIONS in path and fname not in query_cleaned:
                    continue

                score = 0.0
                # 1. Hierarchical exact and substring matches (highest priority)
                if query_cleaned:
                    if fname == query_cleaned or fname_no_ext == query_cleaned:
                        score = 100.0 + len(fname_no_ext)
                    elif fname in query_cleaned or fname_no_ext in query_cleaned:
                        score = 80.0 + len(fname_no_ext)
                    elif clean_slug and clean_slug == query_cleaned:
                        score = 60.0 + len(clean_slug)
                    elif clean_slug and clean_slug in query_cleaned:
                        score = 40.0 + len(clean_slug)
                    elif doc_title:
                        if doc_title == query_cleaned:
                            score = 50.0 + len(doc_title)
                        elif len(doc_title) >= 4 and re.search(rf'\b{re.escape(doc_title)}\b', query_cleaned):
                            score = 20.0 + len(doc_title)
                
                # 2. Token overlap matching (fallback if no direct filename or title match)
                if score < 20.0:
                    fname_words = _name_words(clean_slug)
                    # Counted in words of the name: five typed words that all resemble
                    # one word of it are still one word of it.
                    common = {ft for ft in fname_words
                              if any(_tokens_match(qt, ft) for qt in naming_words)}
                    if common:
                        fname_coverage = len(common) / len(fname_words)
                        long_common = any(len(t) >= 8 for t in common)
                        if (len(common) >= 2 and fname_coverage > 0.4) or \
                                (long_common and fname_coverage > 0.5):
                            score = fname_coverage + (0.3 if long_common else 0)

                if score > best_match_score:
                    best_match_score = score
                    target_file_path = path
                    fits_several = False
                elif score and score == best_match_score and score < 20.0:
                    fits_several = True

            # "The daily news brief" fits every brief in the archive and names none.
            if fits_several:
                target_file_path, best_match_score = None, 0

            # A file named outright that the index has not reached yet — dropped
            # in minutes ago — is read from disk. Without this the overlap
            # fallback picked whichever indexed file shared two words with it,
            # and she summarised the wrong document under the right name.
            if best_match_score < 20.0:
                on_disk = self._named_file_on_disk(
                    query_lower, query_cleaned,
                    strict_identity=strict_identity,
                    allowed_user_ids=allowed_user_ids,
                )
                if on_disk:
                    log_action(f"Summarization target identified (not indexed yet, read from disk): {diagnostic_detail(on_disk)}")
                    return self._disk_document_nodes(on_disk, query_words)
                named = _NAMED_FILE.search(query_cleaned) or _NAMED_FILE.search(query_lower)
                if named:
                    if target_file_path:
                        log_info(f"[summarize] the file named is not in the knowledge base; "
                                 f"not substituting {os.path.basename(target_file_path)}")
                    return [_missing_document_node(_LEADING_ASK.sub("", named.group(0)).strip(" -:'\""))]

        if not target_file_path:
            return []

        log_action(f"Summarization target identified: {diagnostic_detail(target_file_path)}")
        from utils.core.rag_utils import get_node_text, get_node_metadata
        
        # Fast direct lookup via indexed_files manifest
        target_meta = self.indexed_files.get(target_file_path, {})
        target_itype = target_meta.get("itype") if isinstance(target_meta, dict) else None
        node_ids = target_meta.get("nodes", []) if isinstance(target_meta, dict) else []
        
        file_nodes = []
        if target_itype and target_itype in self.indices and node_ids:
            docstore = self.indices[target_itype].storage_context.docstore
            for nid in node_ids:
                try:
                    node = docstore.get_document(nid)
                    if node:
                        if (getattr(node, "metadata", {}) or {}).get("_rag_replacement_stale"):
                            continue
                        # The manifest is a cache, not an authority for node
                        # ownership. A stale/corrupt nodes list must not make an
                        # allowed filename return content stored for another file.
                        node_path = (getattr(node, "metadata", {}) or {}).get("file_path", "")
                        if not node_path:
                            continue
                        if os.path.realpath(node_path) != os.path.realpath(target_file_path):
                            continue
                        if not self._summary_path_allowed(
                            node_path, strict_identity, allowed_user_ids
                        ):
                            continue
                        file_nodes.append(node)
                except Exception as _lost:
                    swallowed(_lost)

        # Fallback: scan indices if direct lookup produced no nodes
        if not file_nodes:
            for itype, index in self.indices.items():
                all_docs = list(index.storage_context.docstore.docs.values())
                matching = [
                    n for n in all_docs
                    if not (getattr(n, "metadata", {}) or {}).get("_rag_replacement_stale")
                    and (
                        n.metadata.get('file_path') == target_file_path
                        or os.path.abspath(n.metadata.get('file_path', '')) == os.path.abspath(target_file_path)
                    )
                ]
                if matching:
                    file_nodes = matching
                    break

        if not file_nodes:
            return []

        file_nodes.sort(key=lambda x: x.metadata.get('chunk_index', 0))
        chunks = []
        for node in file_nodes:
            meta = get_node_metadata(node)
            meta["retrieval_method"] = "summarization"
            chunks.append((get_node_text(node), meta))
        return _whole_document(chunks, query_words, target_file_path)

    def _named_file_on_disk(
        self, query_lower: str, query_cleaned: str,
        strict_identity: bool = False, allowed_user_ids: Optional[Set[str]] = None,
    ) -> Optional[str]:
        """Find a named on-disk document, respecting identity scope for user logs."""
        from utils.core.kaia_rag_indexer import RAGIndexerMixin
        root = getattr(self, "knowledge_base_dir", None) or "knowledge_base"
        best, best_len = None, 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames
                           if not RAGIndexerMixin._is_excluded_dir(os.path.join(dirpath, d))
                           and d != "user_logs"]
            for f in filenames:
                stem = os.path.splitext(f)[0].lower()
                if len(stem) < 8 or not f.lower().endswith((".md", ".txt")):
                    continue
                named = f.lower() in query_lower or (
                    _REFLECTIONS not in f"{dirpath}/" and (stem in query_lower or stem in query_cleaned))
                if named and len(stem) > best_len:
                    full = os.path.abspath(os.path.join(dirpath, f))
                    if (not RAGIndexerMixin._is_excluded_path(full)
                            and inside_folder(full, root)
                            and self._summary_path_allowed(
                                full, strict_identity, allowed_user_ids
                            )):
                        best, best_len = full, len(stem)
        return best

    def _disk_document_nodes(self, path: str, query_words) -> List[Dict[str, Any]]:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read(_DISK_READ_CHARS)
                if fh.read(1):
                    log_warning(f"[RAG] only the first {_DISK_READ_CHARS:,} characters of "
                                f"{diagnostic_detail(os.path.basename(path))} were read")
        except OSError:
            return []
        title = os.path.splitext(os.path.basename(path))[0]
        chunks, cur = [], ""
        for para in re.split(r"\n\s*\n", text):
            if cur and len(cur) + len(para) > _DISK_CHUNK_CHARS:
                chunks.append(cur)
                cur = ""
            if len(para) > _DISK_CHUNK_CHARS:               # one unbroken run (a transcript with no blank lines)
                whole = (len(para) - 1) // _DISK_CHUNK_CHARS * _DISK_CHUNK_CHARS
                chunks.extend(para[at:at + _DISK_CHUNK_CHARS] for at in range(0, whole, _DISK_CHUNK_CHARS))
                para = para[whole:]
            cur = f"{cur}\n\n{para}" if cur else para
        if cur.strip():
            chunks.append(cur)
        meta = {"file_path": path, "title": title, "source_type": "knowledge",
                "retrieval_method": "summarization"}
        return _whole_document([(c, dict(meta, chunk_index=i)) for i, c in enumerate(chunks)],
                               query_words, path)

    def _target_indices(self, routing: Dict[str, Any], base_top_k: int) -> Tuple[List[str], int]:
        """Determine which indices to search and the target retrieval count."""
        strategy = routing["strategy"]
        is_kaia_query = routing["is_kaia_query"]
        is_social_identity = routing["is_social_identity"]
        is_dream_query = routing["is_dream_query"]
        is_entity_query = routing["is_entity_query"]
        is_casual = routing["is_casual"]
        
        target_itypes = ['knowledge', 'logs'] # Default
        retrieve_count = base_top_k

        if is_kaia_query or strategy == "PRECISE_RECALL" or is_entity_query:
            target_itypes = ['knowledge', 'logs', 'user_profiles']
        elif strategy == "DIAGNOSTIC_DEEP_DIVE":
            # Any message naming an error or a crash is a diagnostic, and most
            # are someone's own problem: what answers them lives in the
            # knowledge index.
            target_itypes = ['knowledge', 'logs']
            retrieve_count = 15
        elif strategy == "DREAM_RECALL" or is_dream_query:
            target_itypes = ['dreams']
            retrieve_count = 10
        elif strategy == "CREATIVE_ASSOCIATION":
            target_itypes = ['knowledge']
        elif strategy == "SOCIAL_GREETING" or is_casual:
            target_itypes = ['user_profiles', 'logs']
            retrieve_count = 10
        elif strategy == "RELATIONAL_MIRROR" or is_social_identity:
            target_itypes = ['user_profiles', 'logs']

        if is_casual and strategy != "SOCIAL_GREETING":
            retrieve_count = max(5, int(base_top_k * 0.6))

        return target_itypes, retrieve_count

    async def bm25_for(self, itype: str) -> Optional[SimpleBM25Retriever]:
        """The keyword index over one index's current nodes, built on first use.

        Built in memory after each index change: 0.6 s for ~5,800 knowledge
        nodes, off the loop. There is no disk cache: a rebuild costs about what
        loading one would. Searches that need the same index at once share one
        build: a second one waiting for the lock the first held gave up on it
        and searched without keywords."""
        def snapshot():
            # Deserializing docstore.docs is itself expensive. Take the snapshot
            # and reserve the cache entry under the writer lock, off the loop.
            lock = getattr(self, "_data_lock", None)
            if lock is not None and not lock.acquire(timeout=RAGQueryMixin.STALE_SNAPSHOT_LOCK_S):
                return None  # a long write is underway, use the vector index
            try:
                cached = self.bm25_cache.get(itype)
                index = self.indices.get(itype)
                if cached is not None or index is None:
                    return cached
                nodes = [
                    node for node in index.storage_context.docstore.docs.values()
                    if not (getattr(node, "metadata", {}) or {}).get("_rag_replacement_stale")
                ]
                if nodes:
                    return self.bm25_cache.setdefault(itype, SimpleBM25Retriever(nodes))
                return None
            finally:
                if lock is not None:
                    lock.release()

        async def taken():
            under_way = self.__dict__.setdefault("_bm25_under_way", {})
            task = under_way.get(itype)
            if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
                task = under_way[itype] = asyncio.create_task(asyncio.to_thread(snapshot))
            return await asyncio.shield(task)

        for _ in range(2):
            retriever = self.bm25_cache.get(itype)
            if retriever is None or getattr(retriever, "bm25", None) is None:
                with no_collection():
                    retriever = retriever or await taken()
                    if retriever is None:
                        return None
                    await retriever.initialize_async()
            # A concurrent replacement pops this entry. Never put the old
            # snapshot back after the build. Retry once against the new data.
            if self.bm25_cache.get(itype) is retriever:
                return retriever
        return None

    async def pre_warm(self):
        """Build every index's BM25 now rather than on its first query (--eager-rag-warm)."""
        for itype in list(self.indices):
            await self.bm25_for(itype)
        log_success("BM25 built for every index.")

    def _embed_once(self):
        """`await bundle(text)`: the text with its embedding, for every index one
        search reads. Ollama embeds one text at a time, so each index asking for
        the same one made the reply wait for it again: a second on a long page."""
        from llama_index.core.schema import QueryBundle
        under_way: dict = {}

        async def embed(text: str):
            try:
                return await self.embed_model.aget_query_embedding(text)
            except Exception as exc:
                # Every index shares this failure too. Keep keyword search available
                # without logging the query or retrying it separately per index.
                log_warning(f"Query embedding unavailable ({type(exc).__name__}), using keyword search")
                return None

        async def bundle(text: str):
            if text not in under_way:
                under_way[text] = asyncio.create_task(embed(text))
            vector = await under_way[text]
            return QueryBundle(text, embedding=vector) if vector is not None else None
        return bundle

    #: How long a reply waits for the index to be free before a repair is put off.
    REPAIR_LOCK_S = 2.0

    def _drop_stale_node(self, itype: str, node_id: str) -> bool:
        """Take one orphaned node out of an index, in a worker thread. False when the
        index is being written and does not come free in time."""
        if not self._data_lock.acquire(timeout=self.REPAIR_LOCK_S):
            return False
        try:
            with self._get_persistence_transaction_lock():
                self._delete_nodes(itype, [node_id])
                # The index changed; BM25 rebuilds on next use.
                self.bm25_cache.pop(itype, None)
                self.persist_needed = True
        finally:
            self._data_lock.release()
        return True

    async def _execute_hybrid_retrieval(self, itype: str, query: str, retrieve_count: int, _retry_count: int = 0,
                                        bundle=None):
        """Perform hybrid (Vector + BM25) retrieval for a specific index type.
        `bundle` is the search's `_embed_once`; without it the index embeds the query."""
        async def embedded():
            return await bundle(query) if bundle else query

        try:
            bm25_retriever = await self.bm25_for(itype)
            if bm25_retriever:
                from utils.infrastructure.system.yaml_config import config
                hybrid = HybridRetriever(self.indices[itype], bm25_retriever, multiplier=config.rag_base_score_multiplier)
                return await hybrid.retrieve(query, top_k=retrieve_count, embedded=embedded())
            else:
                retriever = self.indices[itype].as_retriever(similarity_top_k=retrieve_count)
                request = await embedded()
                if request is None:
                    return []
                vector_results = await retriever.aretrieve(request)
                return [
                    NodeWithScore(
                        node=copy_node_with_retrieval_method(res.node, "vector"),
                        score=res.score,
                    ) if hasattr(res, "node") else res
                    for res in vector_results
                ]
        except Exception as e:
            err_msg = str(e)
            if ("not found in fetched nodes" in err_msg or "not found in index" in err_msg) and _retry_count < 50:
                import re
                match = re.search(r"Node ID ([a-zA-Z0-9\-]+) not found", err_msg)
                if match:
                    stale_node_id = match.group(1)
                    log_warning(f"Detected stale Node ID {stale_node_id} in {itype} index. Repairing automatically...")
                    try:
                        if not await asyncio.to_thread(self._drop_stale_node, itype, stale_node_id):
                            # The index is being written: this reply is answered by
                            # keyword, and the node goes the next time it is met.
                            log_info(f"Repair of {itype} left for later: the index is being saved.")
                            words = await self.bm25_for(itype)
                            hits = await asyncio.to_thread(words.retrieve, query, top_k=retrieve_count) if words else []
                            return [NodeWithScore(node=copy_node_with_retrieval_method(node, "bm25"), score=score)
                                    for node, score in hits]

                        log_success(f"Repaired {itype} index by removing stale Node {stale_node_id} in-memory. Retrying retrieval...")
                        
                        # Persist off the query path — once. A retrieval can repair
                        # up to 50 stale nodes, and one full persist per repair put
                        # several threads writing the same index files at once.
                        # persist_needed is set above, so a repair made while a
                        # persist is already running is written by the next one.
                        if not getattr(self, "_repair_persist_running", False):
                            self._repair_persist_running = True
                            persist_started = False

                            async def _persist_once():
                                nonlocal persist_started
                                persist_started = True
                                try:
                                    from utils.core.rag_executor import run_in_default_executor_and_drain
                                    await run_in_default_executor_and_drain(self.persist, force=True)
                                finally:
                                    self._repair_persist_running = False

                            repair_task = asyncio.create_task(_persist_once())
                            # register() may cancel immediately once shutdown
                            # begins. If the coroutine never starts, its finally
                            # cannot clear the single-flight flag.
                            repair_task.add_done_callback(
                                lambda _task: setattr(self, "_repair_persist_running", False)
                                if not persist_started else None
                            )
                            from utils.infrastructure.monitoring.async_task_registry import task_registry
                            task_registry.register(f"rag_repair_persist_{itype}", repair_task)
                        
                        return await self._execute_hybrid_retrieval(itype, query, retrieve_count, _retry_count + 1, bundle)
                    except Exception as repair_err:
                        log_error(f"Failed to repair {itype} index: {type(repair_err).__name__}: {diagnostic_detail(repair_err)}")
            
            log_error(f"Retrieval failed for {itype}: {type(e).__name__}: {diagnostic_detail(e)}")
            return []

    async def _person_candidates(self, itype: str, query: str, ids: Set[str], count: int = OWN_LOG_POOL,
                                 bundle=None) -> list:
        """One person's chunks for the question, best first, by meaning and by its words.
        The ordinary pool is the best of everyone's, and one person's rarely reach it."""
        from llama_index.core.vector_stores.types import FilterOperator, MetadataFilter, MetadataFilters
        own = MetadataFilters(filters=[MetadataFilter(key="user_id", value=sorted(ids), operator=FilterOperator.IN)])
        by_words = await self.bm25_for(itype)
        request = await bundle(query) if bundle else query
        near = [] if request is None else await self.indices[itype].as_retriever(
            similarity_top_k=count, filters=own).aretrieve(request)
        asked = self._without_names(query, self._own_names(ids))
        # "who is starkind" leaves "who is": a keyword search for that finds "who".
        if not set(re.findall(r"\w+", asked.lower())) - _ASKING:
            asked = ""
        worded = await asyncio.to_thread(by_words.retrieve, asked, count, ids) if by_words and asked else []
        close = {r.node.node_id: r.score or 0.0 for r in near}
        nodes = {r.node.node_id: (r.node, "vector") for r in near}
        nodes.update({n.node_id: (n, "hybrid" if n.node_id in close else "bm25") for n, _ in worded})
        rank: Dict[str, float] = {}
        for order in ([r.node.node_id for r in near], [n.node_id for n, _ in worded]):
            for place, nid in enumerate(order):
                rank[nid] = rank.get(nid, 0.0) + 1 / (OWN_RANK_K + place)
        least = min(close.values(), default=0.5)
        return [NodeWithScore(node=copy_node_with_retrieval_method(*nodes[nid]), score=close.get(nid, least))
                for nid in sorted(rank, key=lambda n: -rank[n])[:count]]

    def _told(self, words: Optional[SimpleBM25Retriever], asked: str, ids: Set[str], found: list,
              themselves: bool, manifest_stale_ids: Optional[Set[str]] = None) -> Optional[Dict[str, Any]]:
        """Whose life `asked` is about ("" for the asker's own) and what they have said
        nearest it, out of the passages found in their history. None when it is after no
        particular fact. `words` is the logs' keyword index: how rare each word is."""
        from utils.core import told_note
        from utils.core.rag_utils import get_node_metadata, get_node_text, is_profile_node
        # Each note attributes all of its lines to one speaker. For a comparison
        # leave the individually labelled passages in context instead.
        if len(ids) != 1:
            return None
        names = "" if themselves else self._names_now.get(next(iter(ids)))
        if not themselves and not names:
            return None
        asked = self._without_names(asked, self._own_names(ids) | {"kaia"})
        if words is None or not words.bm25 or not words.bm25.idf or not told_note.subject(asked, words._tokenize):
            return None
        idf, rarest = words.bm25.idf, max(words.bm25.idf.values())
        # The note searches beyond the top four passages. Apply the same live
        # node and ownership checks here as in the ranked context.
        passages = []
        for hit in found:
            meta = get_node_metadata(hit)
            if str(meta.get("user_id")) not in ids or is_profile_node(meta):
                continue
            if meta.get("file_path") and not self._summary_path_allowed(meta["file_path"], True, ids):
                continue
            if not self._is_stale_replacement_node(getattr(hit, "node", hit), manifest_stale_ids):
                passages.append(get_node_text(hit))
        return {"about": names, "lines": told_note.pick(
            passages, asked, words._tokenize, lambda w: max(idf.get(w, rarest), 0.0))}

    async def _refresh_known_user_folders(self) -> None:
        """Refresh the log-owner directory cache used by identity-scoped retrieval."""
        if time.time() - self._last_user_scan <= self._user_scan_interval:
            return

        def _scan():
            path = os.path.join(self.knowledge_base_dir, "user_logs")
            folders = [d.name for d in os.scandir(path)
                       if d.is_dir() and "_" in d.name] if os.path.exists(path) else []
            return folders, names_people_go_by(path, folders), current_names(path, folders)

        self._known_user_folders, self._known_user_names, self._names_now = await asyncio.to_thread(_scan)
        self._known_users_cache = [
            log_owner(f)[1].replace("_", " ") for f in self._known_user_folders
        ]
        self._last_user_scan = time.time()

    def _resolve_identity_mappings(self, user_id: Any) -> Set[str]:
        """The ids a user's records are filed under: their own, and the server account
        an account elsewhere is known to be."""
        return {str(user_id), LINKED_ACCOUNTS.get(str(user_id), str(user_id))} if user_id else set()

    def _named_user_ids(self, own_lower: str) -> Set[str]:
        """Every id of each person the user's words name, from the log folders."""
        ids: Set[str] = set()
        for folder in getattr(self, "_known_user_folders", ()) or ():
            name, _, uid = folder.rpartition("_")
            name = name.replace("_", " ").lower()
            if len(name) < 3 or not uid.isdigit() or name.startswith("kaia"):
                continue
            said = next((n for n in {name} | set(getattr(self, "_known_user_names", {}).get(folder, ()))
                         if re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", own_lower)), None)
            if said:
                ids |= self._resolve_identity_mappings(uid)
        return ids

    def _named_now(self, text: str, meta: Dict[str, Any]) -> tuple:
        """(text, metadata) of a passage from someone's log under the name they go by
        now, in its heading and on the lines signed with their folder's. A folder keeps
        the name someone first had, and one person under two names reads as two people.
        Only what she is shown: the log keeps what was written."""
        uid = str((meta or {}).get("user_id") or "")
        now = getattr(self, "_names_now", {}).get(uid)
        was = str((meta or {}).get("user_name") or "")
        if not now or not was or was == now:
            return text, meta
        signed = "|".join(re.escape(n) for n in {was, was.replace("_", " ")})
        return (re.sub(rf"(?m)^(\[\d{{4}}-\d\d-\d\d [\d:]{{8}}\] )(?:{signed})(?=:)", lambda m: m.group(1) + now, text),
                {**meta, "user_name": now})

    def _own_names(self, ids: Set[str]) -> Set[str]:
        """The names the people with these ids go by."""
        return {n for folder, names in getattr(self, "_known_user_names", {}).items()
                if folder.rpartition("_")[2] in ids for n in names}

    @staticmethod
    def _without_names(query: str, names: Set[str]) -> str:
        """`query` without any of `names` as a whole word; "" when nothing but them was said."""
        for name in sorted(names, key=len, reverse=True):
            if len(name) >= 3:
                query = re.sub(rf"(?i)(?<![\w-])@?{re.escape(name)}(?:['\u2019]s)?(?![\w-])", " ", query)
        return query if re.search(r"\w{2}", query) else ""

    #: How long a reply waits for the manifest lock before copying without it.
    #: A refresh holds that lock while it embeds a whole file (minutes for a
    #: book) and a forced persist while it writes every index.
    STALE_SNAPSHOT_LOCK_S = 0.25

    def _snapshot_manifest_stale_node_ids(self) -> Set[str]:
        """Copy stale-node IDs, under the indexer's manifest lock when it is free."""
        def collect(indexed_files):
            return {
                node_id
                for entry in list(indexed_files.values())
                for node_id in list(entry.get("stale_nodes", []))
            }

        lock = getattr(self, "_data_lock", None)
        if lock is None:
            return collect(getattr(self, "indexed_files", {}))
        if lock.acquire(timeout=self.STALE_SNAPSHOT_LOCK_S):
            try:
                # Index initialization can replace the whole manifest object;
                # resolve it and copy nested stale-node lists before releasing it.
                return collect(getattr(self, "indexed_files", {}))
            finally:
                lock.release()
        # A writer has it. Copy without it rather than hold the reply: scoring
        # also refuses a node whose docstore copy is marked stale, so a copy
        # that misses an entry the writer is adding now loses nothing.
        for _ in range(5):
            try:
                return collect(getattr(self, "indexed_files", {}))
            except RuntimeError:          # resized while it was copied
                continue
        return set()

    def _score_and_filter_nodes(self, all_node_results: List[Any], query_lower: str, 
                               relevant_ids: Set[str], routing: Dict[str, Any], 
                               top_k: int, include_news: bool, strict_identity: bool,
                               manifest_stale_ids: Optional[Set[str]] = None) -> RetrievalResults:
        """Rank, boost, and filter retrieved nodes based on context and strategy."""
        from utils.core.rag_utils import get_node_text, get_node_metadata, is_news_node, is_profile_node

        # Whose logs and profiles belong on this turn: the asker's, and anyone
        # the question names. "who is starkind" is identity-scoped, and scoped
        # to the asker alone it could not reach a word Starkind had said.
        people = set(relevant_ids) | set(routing.get("named_ids") or ())

        scored_nodes = []
        seen_content_hashes: set = set()  # deduplicate cross-index duplicate chunks
        query_words = set(re.findall(r'\w+', query_lower))
        own_names = {w for name in routing.get("own_names") or () for w in re.findall(r"\w+", name)}
        strategy = routing["strategy"]
        is_casual = routing["is_casual"]

        # The live query path supplies a snapshot copied under _data_lock in
        # a worker thread. Keep the fallback for direct test/tool callers.
        if manifest_stale_ids is None:
            manifest_stale_ids = self._snapshot_manifest_stale_node_ids()

        # Pre-compute current time for recency decay calculations
        _now_ts = time.time()
        _half_lives = recency_half_lives(config)

        def _recency_decay(file_path: str, source_type: str, metadata: dict = None) -> float:
            """Returns a 0.2–1.0 multiplier. Recent = 1.0. Old = 0.2 floor.
            
            Half-life per source type (RECENCY_HALF_LIFE_DAYS).
            Only applied to user_logs, news, and dreams — knowledge docs and persona are timeless.
            """
            if source_type not in ('user_logs', 'news', 'dream', 'kaia_reflection'):
                return 1.0  # Timeless content: no decay
            try:
                ts = 0
                # Check metadata timestamp first (accurate after indexer fix)
                if metadata:
                    ts_val = metadata.get('timestamp', 0)
                    if isinstance(ts_val, (int, float)) and ts_val > 0:
                        ts = float(ts_val)
                    elif isinstance(ts_val, str):
                        # Bare `except` here also caught KeyboardInterrupt and
                        # SystemExit, in a loop that runs over every node of every
                        # retrieval — so a Ctrl-C landing inside it was silently
                        # discarded and the shutdown ignored.
                        try: ts = datetime.fromisoformat(ts_val).timestamp()
                        except (ValueError, TypeError): pass
                # Fall back to filesystem mtime
                if not ts and file_path and os.path.exists(file_path):
                    ts = os.path.getmtime(file_path)
                if ts:
                    age_days = (_now_ts - ts) / 86400.0
                    half_life = _half_lives.get(source_type, _half_lives['user_logs'])
                    decay = math.exp(-age_days * math.log(2) / half_life)
                    return max(0.2, decay)
            except Exception as _lost:
                swallowed(_lost)
            return 1.0


        # Compute pool-size ratio ONCE before the per-node loop (O(1) not O(N))
        _pool_deflation_factor = 1.0
        if 'logs' in self.indices and 'knowledge' in self.indices:
            # nodes_dict, not docstore.docs: the latter deserialises every
            # node to count them, ~160 ms on every retrieval.
            _logs_size = len(self.indices['logs'].index_struct.nodes_dict)
            _knowledge_size = len(self.indices['knowledge'].index_struct.nodes_dict)
            if _logs_size > 0 and _knowledge_size > 0:
                _ratio = _logs_size / max(_knowledge_size, 1)
                if _ratio < 0.3:  # Logs pool is less than 30% the size of knowledge
                    _pool_deflation_factor = 0.7 + 0.3 * _ratio / 0.3

        for node_result in all_node_results:
            node = node_result.node if hasattr(node_result, 'node') else node_result
            base_score = node_result.score if hasattr(node_result, 'score') else 0.5
            
            metadata = get_node_metadata(node)
            if self._is_stale_replacement_node(node, manifest_stale_ids):
                continue

            content = get_node_text(node)
            if not content: continue

            # The same text once, whichever search or index found it. The whole of it:
            # two entries of one form open alike.
            content_hash = hash(content)
            if content_hash in seen_content_hashes:
                continue

            retrieval_method = metadata.get('_retrieval_method', 'unknown')
            
            source_type = metadata.get('source_type', 'general')
            file_path = metadata.get('file_path', '')
            node_user_id = str(metadata.get('user_id', ''))
            if is_profile_node(metadata):
                source_type = 'user_profile'
            if source_type in ('user_logs', 'user_profile'):
                content, metadata = self._named_now(content, metadata)

            # FILTERS
            if not include_news and is_news_node(metadata): continue
            # A profile is about one person: the asker or someone they named.
            if source_type == 'user_profile' and node_user_id not in people: continue

            if source_type == 'user_logs' and file_path and (strict_identity or routing.get("own_life")):
                try:
                    # Robust path-based isolation for user_logs
                    path_normalized = file_path.replace('\\', '/')
                    if '/user_logs/' in path_normalized:
                        user_dir = path_normalized.split('/user_logs/')[1].split('/')[0]
                        # The folder's id exactly: "197" is inside other ids.
                        if log_owner(user_dir)[0] not in people:
                            log_debug(f"RAG isolation: skipping foreign user logs path (Identity-Scoped): {diagnostic_detail(file_path)}")
                            continue
                except Exception as e:
                    log_debug(f"RAG isolation: path parse failed for node: {diagnostic_detail(file_path)} — {diagnostic_detail(e)}")

            # Path-based relevance boosting
            basename_lower = os.path.basename(file_path).lower()
            filename_words = set(re.findall(r'\w+', basename_lower))
            word_overlap = {w for w in (query_words & filename_words) - _FILENAME_NOISE - own_names
                            if len(w) > 1 and not w.isdigit()}
            path_boost = 0  # Safe default — overridden below when overlap qualifies
            if len(word_overlap) >= 1:
                path_boost = 0.6 if len(word_overlap) >= 2 else (0.3 if len(word_overlap) == 1 and source_type == 'general_knowledge' else 0)

            # Fix 1: Differentiate "user-scoped" vs "topic-scoped" log retrieval
            if source_type == 'user_logs' and node_user_id:
                # For identity/personal queries: strict — only current user's logs
                if strict_identity or routing.get("is_social_identity") or routing.get("own_life"):
                    if node_user_id not in people: continue
                # For general/casual queries: allow all users' logs (boosted below)
            seen_content_hashes.add(content_hash)      # only now: one left out must not hide its twin

            # Soft dampening for general knowledge on casual queries (allows highly relevant knowledge to surface instead of blanket suppression)
            casual_knowledge_factor = 1.0
            if is_casual and source_type == 'general_knowledge' and not routing.get('is_entity_query'):
                casual_knowledge_factor = 0.75

            # Fix 3: rely solely on yaml_config for type_boosts — no inline fallback with stale keys
            boost_key = 'knowledge' if source_type == 'general_knowledge' else source_type
            type_boost = config.rag_type_boosts.get(boost_key, 0.0)

            final_score = (base_score + path_boost + type_boost) * casual_knowledge_factor

            # Soft dampening of literary prose on non-synthesis queries, to stop
            # novel prose bleeding into unrelated conversation. Damped, not
            # erased.
            #
            # `path_boost` exempts it: that flag means the query's own words are
            # in the filename, and a query naming a work is the most relevant that
            # work will ever be. Without the exemption, asking for a book ranks
            # everyone who mentioned it above the book itself.
            if (source_type == 'general_knowledge' and not path_boost
                    and not routing.get('is_entity_query') and not routing.get('is_news_query')):
                fname_lower = os.path.basename(file_path).lower()
                LITERARY_MARKERS = ('neuromancer', 'gibson', 'dickens', 'novel', 'fiction')
                if any(m in fname_lower for m in LITERARY_MARKERS):
                    final_score *= 0.75  # Soft dampening — allows literature to surface when relevant

            # Apply recency decay (only affects user_logs, news, dreams) —
            # except to news when the question names its own period ("in
            # June"): decaying by age then buries exactly what was asked for.
            if not (source_type == 'news' and routing.get('names_period')):
                final_score *= _recency_decay(file_path, source_type, metadata)

            # On a news turn the news answers it. A chat log that shares the
            # topic ranked above the digests, and a remark of Ekco's about
            # finding exploits in a game with AI came back as a Hacker News story.
            # Asked about the conversation itself, logs keep their weight.
            if (routing.get('is_news_query') and source_type == 'user_logs'
                    and not _CONVERSATION_CUE.search(query_lower)):
                final_score *= NEWS_TURN_LOG_WEIGHT

            # Balanced same-user boost for logs (0.15 instead of 0.30 to avoid drowning out curated documentation)
            if source_type == 'user_logs':
                if node_user_id in people:
                    final_score += 0.15  # Moderate boost for the asker's or the named person's logs
                else:
                    final_score += 0.05  # Weaker boost for other users' logs

            # Fix 2: user_logs recency is already handled by _recency_decay above
            if source_type == 'user_logs':
                
                # Echo-Dampening: Prevent conversation logs from outranking the original source files
                # by detecting when a log chunk is merely repeating the query's own terms back.
                # tokenize content properly (word-boundary split) instead of substring search
                # to avoid false matches like "an" matching inside "aquarium" or "plan".
                query_words_significant = [w for w in query_lower.split() 
                                           if w not in SimpleBM25Retriever.CONVERSATIONAL_STOPWORDS]
                if len(query_words_significant) > 0:
                    content_tokens = set(re.sub(r"[^\w\s]", " ", content.lower()).split())
                    words_found = sum(1 for w in query_words_significant if w in content_tokens)
                    echo_ratio = words_found / len(query_words_significant)
                    if echo_ratio > 0.7:  # Log is mostly just repeating the query back verbatim
                        final_score *= 0.6  # 40% dampening


            # AUDIT FLAG PENALTY: reduce score for nodes flagged with Data Rot constructs
            audit_flags = metadata.get('audit_flags', [])
            if audit_flags:
                flag_penalty = getattr(config, 'rag_audit_flag_penalty', 0.15)
                # Cap at 3 flags worth of penalty to avoid complete suppression
                total_penalty = min(len(audit_flags) * flag_penalty, flag_penalty * 3)
                final_score -= total_penalty

            if strategy == "PRECISE_RECALL":
                if source_type == 'user_profile': final_score += 0.15
                if source_type in DREAM_TYPES: final_score -= 0.1
            elif strategy == "DIAGNOSTIC_DEEP_DIVE" and source_type == 'user_logs':
                final_score += 0.4 if any(w in content.lower() for w in ['error', 'exception', 'traceback', 'fail']) else 0.1
            elif strategy == "DREAM_RECALL":
                final_score += 0.5 if source_type in DREAM_TYPES else -0.1
            elif strategy == "RELATIONAL_MIRROR":
                if source_type == 'user_profile': final_score += 0.4
                elif source_type == 'user_logs' and node_user_id in relevant_ids: final_score += 0.25

            # Apply Pool Normalization using ratio pre-computed before the loop.
            if source_type == 'user_logs':
                final_score *= _pool_deflation_factor

            # THRESHOLDING
            # Priority 3: Per-strategy threshold differentiation
            if strategy == "DREAM_RECALL":
                min_threshold = 0.40
            elif strategy == "PRECISE_RECALL":
                min_threshold = config.rag_threshold_knowledge - 0.10  # Accept more candidates for specific requests
            elif strategy == "SOCIAL_GREETING":
                min_threshold = config.rag_threshold_knowledge + 0.10  # Be very strict
            else:
                min_threshold = config.rag_threshold_knowledge + (config.rag_threshold_casual_penalty if is_casual else 0)
            
            # What answers a question about the asker, or about someone they name, is in
            # that person's own lines, however old or thin the match; OWN_LINES_KEPT of
            # them, in the order `_person_candidates` found them, ahead of the rest. By
            # score the newest came first, and a fact someone told her once is old.
            own_line = source_type == 'user_logs' and (
                (routing.get("own_life") and node_user_id in relevant_ids)
                or (routing.get("about_person") and node_user_id in (routing.get("named_ids") or ())))
            if final_score < min_threshold and not own_line: continue

            # LABELING
            label = f"Knowledge [{os.path.basename(file_path)}]"
            if source_type == "persona": label = "Kaia Persona Fragment"
            elif source_type == "user_profile": label = f"Profile: {metadata.get('user_name', 'Unknown')}"
            elif source_type == "user_logs": label = f"Log: {metadata.get('user_name', 'Unknown')}"
            elif source_type == "snapshot": label = f"Snapshot [{os.path.basename(file_path)}]"
            
            # Store retrieval method in metadata to make it accessible to !explain
            metadata["retrieval_method"] = retrieval_method
            
            scored_nodes.append({"content": content, "metadata": metadata, "label": label,
                                 "score": final_score, "own_line": own_line, "named": len(word_overlap) >= 2 or bool(word_overlap & (metadata.get("_rare") or frozenset())),
                                 "node_id": getattr(node, 'node_id', None) or getattr(node, 'id_', None)})

        scored_nodes.sort(key=lambda x: x["score"], reverse=True)
        if routing.get("own_life") or routing.get("about_person"):
            found_at = routing.get("own_rank") or {}
            own_lines = sorted((n for n in scored_nodes if n["own_line"]),
                               key=lambda n: found_at.get(n["node_id"], len(found_at)))
            scored_nodes = (own_lines[:OWN_LINES_KEPT]
                            + [n for n in scored_nodes if not n["own_line"]])
        for n in scored_nodes:
            n.pop("own_line", None)

        # Compute aggregate confidence for this result set
        top_results = without_padding(scored_nodes[:top_k], query_lower, strategy)
        for n in top_results:
            n.pop("named", None)
            n["metadata"].pop("_on_topic", None)
            n["metadata"].pop("_rare", None)
        if top_results:
            avg_score = sum(n["score"] for n in top_results) / len(top_results)
            # Normalize: scores typically 0.3–2.0 after boosting; practical ceiling 1.5
            retrieval_confidence = min(1.0, max(0.0, avg_score / 1.5))
        else:
            retrieval_confidence = 0.0

        # Keep the compatibility "last" metrics for diagnostics, but the
        # authoritative values travel with this request's list. retrieve() is
        # intentionally concurrent, so another request may replace the
        # instance attributes before MessageProcessor consumes this result.
        self._last_retrieval_confidence = retrieval_confidence
        self._last_retrieval_node_count = len(top_results)

        return RetrievalResults(
            top_results,
            confidence=retrieval_confidence,
            node_count=len(top_results),
        )

    @thread_safe_rag_operation
    def _latest_news_candidates(self, pool, query_lower: str = "", n_files: int = LATEST_NEWS_FILES):
        """The newest briefs' chunks on the question's topic, at the pool's median score.

        Similarity cannot see "latest": in a year of coverage the best match
        for a topic is whichever month covered it most, and this week's brief
        never reached the pool. Offering the newest few at a middling score
        lets recency and relevance decide, rather than forcing them in. A chunk
        must name one of the question's topic words; a question with none
        ("any news today?") takes them all, at the pool's best score: it asks
        only what is new, and at the median a transcript that matched its
        wording (timeless, so never aged) outranked the day's brief every time.
        """
        topic = [w for w in re.findall(r"[a-z][a-z0-9'-]{2,}", query_lower)
                 if w not in _NEWS_FILLER]
        topic_re = re.compile(r"\b(?:" + "|".join(map(re.escape, topic)) + r")\b", re.I) if topic else None
        from llama_index.core.schema import NodeWithScore
        index = self.indices.get('knowledge')
        if index is None:
            return []
        dated = []
        for path, entry in self.indexed_files.items():
            if '/news/' in path.replace('\\', '/') and entry.get('nodes'):
                ts = self._dated_filename_ts(path)
                if ts:
                    dated.append((ts, path))
        dated.sort(reverse=True)

        scores = sorted(float(getattr(n, 'score', 0) or 0) for n in pool)
        base = (scores[-1] if topic_re is None else scores[len(scores) // 2]) if scores else 0.5
        held = {getattr(getattr(n, 'node', n), 'node_id', None) for n in pool}
        out = []
        for _, path in dated[:n_files]:
            for node_id in self.indexed_files[path]['nodes']:
                if node_id in held:
                    continue
                node = index.docstore.get_node(node_id, raise_error=False)
                if (
                    node is not None
                    and not (getattr(node, "metadata", {}) or {}).get("_rag_replacement_stale")
                    and (topic_re is None or topic_re.search(node.text or ""))
                ):
                    scoped = copy_node_with_retrieval_method(node, "recent")
                    out.append(NodeWithScore(node=scoped, score=base))
        return out

    @staticmethod
    def _is_short_question(query_lower: str) -> bool:
        """A short turn that asks about something, rather than small talk.

        Four words or fewer used to mean casual, and casual searches only
        profiles and logs — so "who wrote Neuromancer?" never reached the book
        it names. A question with a topic word (five letters or more, not
        chatter) is searched like any other.
        """
        query_lower = re.sub(r"\S+://\S+", " ", query_lower)
        asks = "?" in query_lower or bool(_QUESTION_OPENER.match(query_lower))
        return asks and any(len(w) >= 5 and w not in _CHATTER
                            for w in re.findall(r"[a-z]+", query_lower))

    async def get_context_for_hallucination_check(self, query: str) -> str:
        """Fetch raw RAG nodes related to a query for factual verification."""
        # We bypass the complex routing and just grab raw knowledge
        return await self.retrieve(query, top_k=5, strict_identity=False, include_news=False, category="knowledge")

    @thread_safe_rag_operation
    async def retrieve(self, query: str, user_id: Any = None, user_name: str = None, top_k: int = 5, 
                strict_identity: bool = False, include_news: bool = False,
                category: str = "general", intent: Optional[Intent] = None,
                document: str = "") -> List[Dict[str, Any]]:
        """`document`: the path of the one this turn is known to be about
        (utils/core/meant_document.py); it is read whole and nothing is searched for."""
        if not self.indices or not query or not query.strip(): return RetrievalResults()

        # Reset per-call retrieval metrics
        self._last_retrieval_confidence = 0.0
        self._last_retrieval_node_count = 0
        self._last_retrieval_time = time.time()
            
        try:
            query_lower = query.lower()
            own_lower = self._own_words(query)
            routing = self._route_retrieval_strategy(category, query_lower, intent, own_lower)
            # These whole-document routes return before normal scoring. Resolve
            # the same requester + named-person IDs first, so they cannot skip
            # the identity filter used by _score_and_filter_nodes().
            allowed_summary_ids: Set[str] = set()
            if strict_identity:
                await self._refresh_known_user_folders()
                allowed_summary_ids = self._resolve_identity_mappings(user_id)
                allowed_summary_ids |= self._named_user_ids(own_lower)
            if include_news:
                # A news turn is not small talk, however short: "any news
                # today?" routed as casual searched profiles and logs only.
                routing["is_news_query"] = True
                routing["is_casual"] = False
                routing["names_period"] = bool(_NAMED_PERIOD.search(query_lower))

            if document or routing["strategy"] == "SUMMARIZATION":
                # In a thread: it walks the library and can read a whole book.
                named = {"target_path": document, "asked": " ".join(_name_words(own_lower))} if document else {}
                results = await asyncio.to_thread(
                    self._get_summarization_nodes,
                    os.path.splitext(os.path.basename(document))[0].lower() if document else own_lower,
                    strict_identity=strict_identity, allowed_user_ids=allowed_summary_ids, **named)
                if results:
                    results = _document_results(results)
                    self._last_retrieval_results = results
                    self._last_retrieval_confidence = results.retrieval_confidence
                    self._last_retrieval_node_count = results.retrieval_node_count
                    _trace_whole_document(query, results, self._get_channel_key())
                    return results
            
            # Manifest title fast path: match query words against indexed
            # filenames directly. It bypasses scoring, so it is deliberately hard
            # to enter — skipped for casual, social, greeting, dream and recap
            # queries, and requiring a distinctive word (>= 6 chars) in the
            # overlap plus 30% filename coverage. The stopword lists keep common
            # words ("what", "why", "work", "does") from matching titles.
            _skip_fast_path = (
                routing.get("is_casual") or
                routing.get("is_social_identity") or
                routing.get("strategy") in (
                    "SOCIAL_GREETING", "RELATIONAL_MIRROR",
                    "DREAM_RECALL", "RECAP_QUERY",
                ) or
                "```" in query_lower or
                "traceback" in query_lower or
                "error:" in query_lower or
                "calling ollama" in query_lower or
                "action:" in query_lower or
                "log_info" in query_lower
            )
            # A request for a document is a short sentence. A long message —
            # a pasted post, an agent board thread, a quip seeded with one of
            # her reflections — shares two title words with some file by
            # chance, and the whole file then became the context for a reply
            # about something else.
            _skip_fast_path = (_skip_fast_path or not self._is_document_request(own_lower)
                               or len(own_lower.split()) > self.FAST_PATH_MAX_WORDS)
            _query_words = _name_words(own_lower)
            if len(_query_words) >= 2 and not _skip_fast_path:
                _best_path, _best_overlap = self._title_match(
                    _query_words, _FNAME_STOPS,
                    strict_identity=strict_identity,
                    allowed_user_ids=allowed_summary_ids,
                )
                if _best_path:
                    log_info(f"[manifest fast path] matched '{diagnostic_detail(_best_path)}' with words {diagnostic_detail(_best_overlap)}")
                    log_debug(f"Manifest title fast path: '{diagnostic_detail(_best_path)}'")
                    _fname_results = await asyncio.to_thread(
                        self._get_summarization_nodes,
                        os.path.splitext(os.path.basename(_best_path))[0].lower(),
                        target_path=_best_path,
                        strict_identity=strict_identity,
                        allowed_user_ids=allowed_summary_ids,
                        asked=own_lower,
                    )
                    if _fname_results:
                        _fname_results = _document_results(_fname_results)
                        self._last_retrieval_results = _fname_results
                        self._last_retrieval_confidence = _fname_results.retrieval_confidence
                        self._last_retrieval_node_count = _fname_results.retrieval_node_count
                        log_success(f"Manifest title fast path resolved {len(_fname_results)} nodes")
                        _trace_whole_document(query, _fname_results, self._get_channel_key())
                        return _fname_results

            # Filename-reference fast path — runs regardless of routing strategy, but skipped on raw logs/code.
            # Catches: "check the file called X", "the file named X", "look at X.md",
            # "kaia check X", explicit filename pastes with dashes/underscores.
            if not _skip_fast_path:
                for _pat in self._FILENAME_REF_PATTERNS:
                    _match = _pat.search(own_lower)
                    if _match:
                        _hint = _match.group(1).strip()
                        if len(_hint) >= 6:  # Ignore short accidental matches
                            log_debug(f"Filename-reference fast path triggered: '{diagnostic_detail(_hint)}'")
                            _fname_results = await asyncio.to_thread(
                                self._get_summarization_nodes,
                                _hint, strict_identity=strict_identity,
                                allowed_user_ids=allowed_summary_ids,
                            )
                            if _fname_results:
                                _fname_results = _document_results(_fname_results)
                                self._last_retrieval_results = _fname_results
                                self._last_retrieval_confidence = _fname_results.retrieval_confidence
                                self._last_retrieval_node_count = _fname_results.retrieval_node_count
                                log_success(f"Filename fast path resolved {len(_fname_results)} nodes for '{diagnostic_detail(_hint)}'")
                                _trace_whole_document(query, _fname_results, self._get_channel_key())
                                return _fname_results
                        break
            
            # Update user cache
            await self._refresh_known_user_folders()

            enriched_query = query
            detected_user = next((u for u in self._known_users_cache if u.lower() in query_lower), None)
            if detected_user: enriched_query += f" user:{detected_user} {detected_user}"
            if user_name and (routing["is_casual"] or routing["is_social_identity"]):
                enriched_query += f" user:{user_name} {user_name}"

            # Map identities
            relevant_ids = self._resolve_identity_mappings(user_id)
            routing["named_ids"] = self._named_user_ids(own_lower)
            routing["own_life"] = bool(user_id) and asks_about_self(own_lower)
            others = routing["named_ids"] - relevant_ids
            routing["about_person"] = (bool(others) and not routing["own_life"]
                                       and len(own_lower.split()) <= OWN_LIFE_MAX_WORDS
                                       and bool(_QUESTION.search(own_lower)))
            # Someone speaking of themselves by name is not asking about the files that
            # hold it: the same three came back on most of one person's turns.
            routing["own_names"] = self._own_names(relevant_ids) | ({user_name.lower()} if user_name else set())
            topic_query = enriched_query
            if not (routing["is_social_identity"] or routing["own_life"]):
                topic_query = self._without_names(query, routing["own_names"]) or enriched_query

            # Retrieval
            target_itypes, retrieve_count = self._target_indices(routing, top_k)
            if include_news and 'knowledge' not in target_itypes:
                target_itypes = target_itypes + ['knowledge']
            # A news turn wants the *latest* briefs, but candidates are chosen
            # by similarity alone and recency only re-ranks what came back. A
            # pool of eight held June's briefs and none from this week.
            counts = {itype: (max(retrieve_count, NEWS_CANDIDATE_POOL)
                              if include_news and itype == 'knowledge' else retrieve_count)
                      for itype in target_itypes}
            bundle = self._embed_once()
            tasks = [self._execute_hybrid_retrieval(itype, topic_query if itype == 'knowledge' else enriched_query,
                                                    counts[itype], bundle=bundle)
                     for itype in target_itypes if itype in self.indices]
            own_from = len(tasks)
            if routing["own_life"] and 'logs' in self.indices:
                tasks.append(self._person_candidates('logs', query, relevant_ids, bundle=bundle))
            if routing["about_person"]:
                tasks += [self._person_candidates(itype, query, others, bundle=bundle)
                          for itype in ('logs', 'user_profiles') if itype in self.indices]
            all_results_raw = await asyncio.gather(*tasks, return_exceptions=True)
            all_node_results = []
            own_found: list = []
            for i, sublist in enumerate(all_results_raw):
                if isinstance(sublist, BaseException):
                    log_warning(f"Retrieval task {i} failed: {type(sublist).__name__}: {diagnostic_detail(sublist)}")
                    continue
                all_node_results.extend(sublist)
                if i >= own_from:
                    own_found.extend(sublist)
                    routing.setdefault("own_rank", {}).update({n.node.node_id: at for at, n in enumerate(sublist)})
            if include_news and _asks_for_newest(query_lower):
                all_node_results.extend(await asyncio.to_thread(self._latest_news_candidates, list(all_node_results), query_lower))
            # Cache raw results BEFORE filtering for !explain
            self._last_raw_results = all_node_results
            
            # Copy the mutable manifest under its writer lock without blocking
            # the event loop. Scoring then uses this detached set and never holds
            # _data_lock while inspecting candidates or docstores.
            manifest_stale_ids = await asyncio.to_thread(
                self._snapshot_manifest_stale_node_ids
            )
            # Scoring & Filtering
            results = self._score_and_filter_nodes(
                all_node_results, query_lower, relevant_ids, routing, top_k,
                include_news, strict_identity, manifest_stale_ids=manifest_stale_ids,
            )
            if routing["own_life"] or routing["about_person"]:
                try:
                    results.told = await asyncio.to_thread(
                        self._told, await self.bm25_for("logs"), own_lower,
                        relevant_ids if routing["own_life"] else others, own_found, routing["own_life"], manifest_stale_ids)
                except Exception as exc:
                    log_warning(f"Personal recall note unavailable ({type(exc).__name__}), keeping ranked passages")
            if results: log_success(f"RAG retrieved {len(results)} nodes")

            # Cache results for !flag and !explain commands
            self._last_retrieval_results = results

            # And append to the trace `!explain N` reads. The cache above holds
            # one retrieval per channel, so without this the turn someone wants
            # to investigate is overwritten by the next thing anyone says.
            try:
                from utils.infrastructure.monitoring.retrieval_trace import record
                record(query, results.retrieval_confidence, results,
                       channel=self._get_channel_key())
            except Exception as _lost:
                swallowed(_lost)

            return results

            
        except Exception as e:
            log_error(f"Error during retrieval: {type(e).__name__}: {diagnostic_detail(e)}")
            log_debug(diagnostic_detail(traceback.format_exc()))
            return RetrievalResults()

    @staticmethod
    def _node_timestamp(node) -> float:
        """When a log chunk's conversation happened, as best the metadata says.

        The chunk's own `timestamp` (its first turn) first, then the date in the
        filename, and only then when the file was last written. A file's
        modification time says when it was last touched: a monthly archive the
        weekly rollup just rewrote would otherwise count every chunk in it as
        happening today.
        """
        meta = getattr(node, "metadata", None) or {}
        ts_val = meta.get("timestamp")
        if isinstance(ts_val, (int, float)) and ts_val > 0:
            return float(ts_val)
        if isinstance(ts_val, str) and ts_val:
            try:
                if "_" in ts_val and len(ts_val) == 15:
                    return datetime.strptime(ts_val, "%Y%m%d_%H%M%S").timestamp()
                return datetime.fromisoformat(ts_val).timestamp()
            except (ValueError, TypeError):
                pass

        base = os.path.basename(meta.get("file_path", "") or "")
        m = re.search(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)", base)
        if m:
            try:
                # The end of that day, not its midnight.
                return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                23, 59, 59).timestamp()
            except ValueError:
                pass
        # A monthly rollup (`interactions_202608_archive.md`): the end of that month.
        m = re.search(r"(?<!\d)(20\d{2})(\d{2})(?!\d)", base)
        if m and 1 <= int(m.group(2)) <= 12:
            year, month = int(m.group(1)), int(m.group(2))
            nxt = datetime(year + (month == 12), month % 12 + 1, 1)
            return nxt.timestamp() - 1

        for field in ("last_modified_at", "mtime"):
            val = meta.get(field)
            if isinstance(val, (int, float)) and val > 0:
                return float(val)
        path = meta.get("file_path", "")
        if path and os.path.exists(path):
            return os.path.getmtime(path)
        return 0.0

    def _recent_log_nodes(self, hours: int) -> list:
        """Live chunks in the requested window, newest first even for equal keyword scores."""
        cutoff = time.time() - hours * 3600
        stale = self._snapshot_manifest_stale_node_ids()
        docs = self.indices["logs"].storage_context.docstore.docs
        recent = []
        for node in list(docs.values()):
            if node.node_id in stale or (node.metadata or {}).get("_rag_replacement_stale"):
                continue
            stamp = self._node_timestamp(node)
            if stamp > cutoff:
                recent.append((stamp, node))
        recent.sort(key=lambda pair: pair[0], reverse=True)
        return [node for _, node in recent]

    def get_recent_highlights(self, hours: int = 24, limit: int = 5) -> List[str]:
        """
        Scan logs for interesting or unique recent events.
        
        Returns a list of text snippets from recent high-priority or unique logs.
        """
        if not self.indices or 'logs' not in self.indices:
            return []
            
        from utils.core.rag_utils import get_node_text
        try:
            recent_nodes = self._recent_log_nodes(hours)
            if not recent_nodes:
                return []
                
            # Score nodes by "interest" (heuristic)
            scored_highlights = []
            for node in recent_nodes:
                content = get_node_text(node).strip()
                if len(content) < 10: continue
                
                # Base score + jitter for variety
                score = 1.0 + (random.random() * 0.5)
                
                # Boost if contains "kaia" or bot interaction
                if "kaia" in content.lower():
                    score += 0.5
                
                # Boost if error-like (dry observation fodder)
                if any(word in content.lower() for word in ["failed", "error", "timeout", "re-warming", "nuke"]):
                    score += 1.2
                    
                # Small boost for memories
                if node.metadata.get('source') == 'memory':
                    score += 0.8
                
                # Specific keyword boosts for variety
                if any(word in content.lower() for word in ["ekco", "coffee", "stale"]):
                    score -= 0.3 # Penalize the "overused" topics slightly to favor others
                    
                scored_highlights.append((score, content))
            
            # Sort by score and take top N
            scored_highlights.sort(key=lambda x: x[0], reverse=True)
            results = [text for score, text in scored_highlights[:limit]]
            
            # Shuffle final results slightly so they aren't always in the same order
            random.shuffle(results)
            return results
            
        except Exception as e:
            log_error(f"Failed to get highlights: {type(e).__name__}: {diagnostic_detail(e)}")
            return []

    def search_recent_events(self, query: str, since: float, until: float, limit: int = 5,
                             uid: Optional[str] = None) -> List[Dict[str, Any]]:
        """What was said from `since` until `until`, as it was said, for a request to be
        caught up (utils/core/recap.py). `uid` keeps it to one person's own talk with her."""
        from utils.core import recap
        self._last_retrieval_confidence = 0.5 # Neutral sample for observational queries.
        self._last_retrieval_node_count = 0
        try:
            found = []
            for folder in recap.whose(Path(self.knowledge_base_dir, "user_logs"), query, uid):
                owner, name = log_owner(folder.name)
                for ended, text, log in recap.passages(folder, since, until):
                    meta = {"file_path": str(log), "user_id": owner, "user_name": name.replace("_", " ")}
                    found.append((ended, *self._named_now(text, meta)))
            found.sort(key=lambda f: f[0], reverse=True)

            # What is asked about, if anything, searched for by word; otherwise, or
            # when nobody said the word, the window itself.
            topic = [re.compile(rf"(?<!\w){re.escape(w)}") for w in recap.topic(query)]
            scored = [(sum(1 for word in topic if word.search(text.lower())), ended, text, meta)
                      for ended, text, meta in found]
            hits = sorted((f for f in scored if f[0]), key=lambda f: f[0], reverse=True)[:limit]
            most = hits[0][0] if hits else 1
            shown = hits or _across(scored, limit)
            rows = [{
                "content": text,
                "metadata": {"source_type": "user_logs", "file_path": meta["file_path"], "user_name": meta["user_name"],
                             "user_id": meta["user_id"], "retrieval_method": "search" if hits else "fallback"},
                "label": f"Recent Log: {meta['user_name']} ({os.path.basename(meta['file_path'])})",
                "score": round(0.3 + 0.5 * matches / most, 3) if hits else 0.3,
            } for matches, _ended, text, meta in shown]
            count, confidence = (sum(1 for f in scored if f[0]), 0.5) if hits else (len(found), 0.3 if found else 0.5)
            results = RetrievalResults(rows, confidence=confidence, node_count=count)
            self._last_retrieval_results = results
            self._last_retrieval_confidence, self._last_retrieval_node_count = confidence, count
            return results
        except Exception as e:
            log_error(f"Failed to search recent events: {type(e).__name__}: {diagnostic_detail(e)}")
            failed = RetrievalResults([], confidence=0.5, node_count=0)
            failed.failed = True
            return failed
