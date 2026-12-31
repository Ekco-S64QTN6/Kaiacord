"""
RAG Retrieval Components
=========================

Contains:
- CircuitOpenError: Exception for circuit breaker state
- sanitize_log_content: Strip system tags from text before logging
- SimpleBM25Retriever: BM25 retriever with async initialization
- HybridRetriever: Vector + BM25 retriever with RRF scoring
- thread_safe_rag_operation: Decorator for thread-safe RAG operations
"""

import os
import re
import math
import asyncio
import heapq
import threading
from array import array
from collections import Counter
from functools import wraps
from typing import List

import numpy as np
from rank_bm25 import BM25Okapi
from llama_index.core.schema import NodeWithScore

from utils.infrastructure.logging.kaia_logger import (
    log_info, log_warning, log_debug
)
from utils.infrastructure.logging.swallowed import swallowed


class CircuitOpenError(Exception):
    """Raised when the circuit breaker is open"""
    pass


def sanitize_log_content(text: str, users_words: bool = False) -> str:
    """Strip internal system tags and dev metadata from text before logging.
    
    Prevents RAG pollution from internal tags like [AUTO_QUIP], [REMEMBER_COMMAND],
    dev metadata like [RAG Component]/[MODIFY], and hallucinated placeholders.
    """
    if not text:
        return text
    
    clean = text
    
    # Replace internal action tags with human-readable descriptions
    clean = clean.replace('[AUTO_QUIP]', '(autonomous broadcast)')
    clean = clean.replace('[AUTO_THREAD_PART]', '(thread continuation)')
    
    # Strip [REMEMBER_COMMAND]: prefix but keep the actual content
    clean = re.sub(r'\[REMEMBER_COMMAND\]:\s*', '', clean)
    
    # Strip dev metadata tokens
    clean = re.sub(r'\[(?:RAG Component|MODIFY|NEW|DELETE|INSERT)\]', '', clean)
    
    # Pipeline markers ([USER_MESSAGE], [LINKED_WEB_CONTENT]) always contain an
    # underscore.
    clean = re.sub(r'\[\s*[A-Z][A-Z_]*_[A-Z_]*\s*\]', '', clean)
    # Her hallucinated placeholders ([IMAGE], [LINK]) — in her replies only. A
    # person who typed "[EDIT]" or "[WHISKEY]" keeps their words: user turns
    # are never rewritten.
    if not users_words:
        clean = re.sub(r'\[\s*[A-Z]{4,}\s*\]', '', clean)
    
    # Strip <think>...</think> reasoning blocks (defensive strip — no-op for current models)
    clean = re.sub(r'<think>.{0,5000}?</think>', '', clean, flags=re.DOTALL)
    clean = re.sub(r'</?think>', '', clean)  # Strip orphaned tags that weren't in complete pairs
    
    # Redact URL credentials even when a caller writes directly to RAG logs
    # without first passing through MessageProcessor.persisted_turn().
    from utils.core.sanitizer import redact_urls_in_text
    clean = redact_urls_in_text(clean)

    # Clean up resulting double spaces
    clean = re.sub(r'  +', ' ', clean)

    return clean.strip()


class SparseBM25(BM25Okapi):
    """`BM25Okapi`, scored from the documents that hold each word.

    The library looks every word of the query up in every document, repeats
    included: a linked page took seconds. The scores are the same to the last
    bit: a document without the word only ever had 0 added. `doc_freqs` stays
    empty; the lists below hold the same counts."""

    def _initialize(self, corpus):
        held: dict = {}                     # word -> (documents holding it, how often each does)
        for n, document in enumerate(corpus):
            self.doc_len.append(len(document))
            for word, count in Counter(document).items():
                if word not in held:
                    held[word] = (array("i"), array("i"))
                held[word][0].append(n)
                held[word][1].append(count)
        self.corpus_size = len(self.doc_len)
        # Documents of nothing but stopwords hold no words: there is nothing to
        # find in them, and nothing to divide by.
        self.avgdl = (sum(self.doc_len) / self.corpus_size if self.corpus_size else 0) or 1.0
        self._slot = {word: n for n, word in enumerate(held)}
        self._starts = np.cumsum([0] + [len(docs) for docs, _ in held.values()])
        docs_of, counts_of = array("i"), array("i")
        for docs, counts in held.values():
            docs_of.extend(docs)
            counts_of.extend(counts)
        self._docs, self._counts = np.array(docs_of, dtype=np.int32), np.array(counts_of, dtype=np.int32)
        found = {word: len(docs) for word, (docs, _) in held.items()}
        while held:                         # word by word: dropped whole, it holds every other thread up
            held.popitem()
        return found

    def _calc_idf(self, found):
        """As the library, but in an index of two or three documents a word can be in
        half of them or more, and its weight comes to nothing or less: the very
        document that holds it was then no match. There the weight is the smoothed one,
        which is never below nought."""
        if not found:
            return
        super()._calc_idf(found)
        if self.average_idf <= 0:
            self.idf = {word: math.log(1 + (self.corpus_size - n + 0.5) / (n + 0.5)) for word, n in found.items()}

    def get_scores(self, query):
        score = np.zeros(self.corpus_size)
        length = self.k1 * (1 - self.b + self.b * np.array(self.doc_len) / self.avgdl)
        gains: dict = {}
        for word in query:                  # in order and with repeats, as the library adds them
            if word not in gains:
                slot = self._slot.get(word)
                if slot is None:
                    gains[word] = None
                else:
                    span = slice(self._starts[slot], self._starts[slot + 1])
                    docs, count = self._docs[span], self._counts[span].astype(np.int64)
                    gains[word] = docs, self.idf[word] * (count * (self.k1 + 1) / (count + length[docs]))
            if gains[word] is not None:
                docs, gain = gains[word]
                score[docs] += gain
        return score


class SimpleBM25Retriever:
    """BM25 retriever with async initialization and lazy tokenization."""
    
    CONVERSATIONAL_STOPWORDS = {
        "hey", "kaia", "have", "you", "had", "chance", "take", "look",
        "at", "the", "a", "an", "to", "of", "for", "and", "is", "it",
        "can", "could", "would", "just", "going", "think", "know",
        "yeah", "ok", "okay", "sure", "actually", "really", "kind",
        "file", "doc", "document"
    }

    def __init__(self, nodes: List[NodeWithScore]):
        self.nodes = nodes
        self.bm25 = None
        self._lock = threading.Lock()
        self._of: dict = {}          # person's id -> the positions of their nodes

    def _ensure_built(self):
        """Concurrent personal and general searches share one build."""
        with self._lock:
            if self.bm25 is None:
                # One document at a time, and gone once it is counted: two million words
                # let go of at once stop the interpreter, and music playing with it.
                self.bm25 = SparseBM25(self._tokenize_node(node) for node in self.nodes) if self.nodes else None
                log_debug(f"BM25 initialized with {len(self.nodes)} nodes.")

    async def initialize_async(self):
        if self.bm25 is None:
            await asyncio.to_thread(self._ensure_built)

    def _tokenize(self, text: str) -> List[str]:
        tokens = re.sub(r"[^\w\s]", " ", text.lower()).split()
        return [t for t in tokens if t not in self.CONVERSATIONAL_STOPWORDS and len(t) >= 2]

    def _tokenize_node(self, node) -> List[str]:
        from utils.core.rag_utils import get_node_text, get_node_metadata
        text = get_node_text(node)
        meta = get_node_metadata(node)
        fp = meta.get('file_path', '') if isinstance(meta, dict) else ''
        fn = os.path.splitext(os.path.basename(fp))[0].replace('-', ' ').replace('_', ' ') if fp else ''
        title = meta.get('title', '') if isinstance(meta, dict) else ''
        combined = f"{fn} {title} {text}" if (fn or title) else text
        return self._tokenize(combined)

    def _positions_of(self, ids) -> List[int]:
        """Where the nodes of the people with these ids are."""
        if not self._of:
            of: dict = {}
            for n, node in enumerate(self.nodes):
                of.setdefault(str((getattr(node, "metadata", None) or {}).get("user_id") or ""), []).append(n)
            self._of = of
        return [n for uid in ids for n in self._of.get(str(uid), ())]

    def retrieve(self, query: str, top_k: int = 10, ids=None):
        """Retrieve top_k nodes using BM25, building synchronously if not yet initialized.
        With `ids`, only from the nodes of the people who have them."""
        if self.bm25 is None:
            self._ensure_built()

        if not self.bm25 or self.nodes is None:
            return []

        tokenized_query = self._tokenize(query)
        scores = self.bm25.get_scores(tokenized_query)
        
        # Use nlargest for better efficiency than sorting the whole array O(N log k)
        among = range(len(scores)) if ids is None else self._positions_of(ids)
        top_indices = heapq.nlargest(top_k, among, key=lambda i: scores[i])

        results = []
        for idx in top_indices:
            if scores[idx] > 0:
                results.append((self.nodes[idx], float(scores[idx])))
        return results

    #: A query word is a topic word when it is this much of the rarest word's weight:
    #: in about one document in sixty, for an index of ten thousand.
    TOPIC_WORD = 0.56
    TOPIC_COVERAGE = 0.4

    def rare_words(self, query: str, share: float = TOPIC_WORD) -> frozenset:
        """The words of `query` that few documents hold: the ones that can name something.
        `share` is how rare, against the rarest word there is."""
        if not self.bm25 or not self.bm25.idf:
            return frozenset()
        idf, rarest = self.bm25.idf, max(self.bm25.idf.values())
        return frozenset(t for t in set(self._tokenize(query)) if idf.get(t, 0.0) >= share * rarest)

    def on_topic(self, query: str, node) -> bool:
        """Whether `node` holds a topic word of the query and a fair share of what it says.
        Fusion ranks rather than scores, so the best keyword hit for "do you know what a
        hiplet is" looked like one that answers it; a word no document has counts as unmatched."""
        if not self.bm25 or not self.bm25.idf:
            return True
        idf, rarest = self.bm25.idf, max(self.bm25.idf.values())
        asked = set(self._tokenize(query))
        here = asked & set(self._tokenize_node(node))
        total = sum(max(idf.get(t, rarest), 0.0) for t in asked)
        if not total or not here:
            return False
        matched = [max(idf.get(t, 0.0), 0.0) for t in here]
        return max(matched) >= self.TOPIC_WORD * rarest and sum(matched) / total >= self.TOPIC_COVERAGE

def copy_node_with_retrieval_method(node, method: str):
    """Return a shallow request-local node copy carrying its retrieval label.

    Vector indexes and the BM25 cache can return the same docstore Node to
    overlapping queries. A query-specific method label must never be written
    onto that shared object.
    """
    from copy import copy

    scoped = copy(node)
    metadata = getattr(node, "metadata", None)
    scoped.metadata = dict(metadata) if isinstance(metadata, dict) else {}
    scoped.metadata["_retrieval_method"] = method
    return scoped


class HybridRetriever:
    """Vector + BM25 retriever optimized for memory and async execution."""
    def __init__(self, vector_index, bm25_retriever: SimpleBM25Retriever, multiplier: float = 60.0):
        self.vector_index = vector_index
        self.bm25 = bm25_retriever
        self.multiplier = multiplier

    async def retrieve(self, query: str, top_k: int = 5, alpha: float = 0.5, embedded=None):
        """Hybrid retrieval using RRF and efficient top-k selection. `embedded`,
        awaited, gives the query with its embedding; without it the index makes one."""
        async def by_meaning():
            request = await embedded if embedded is not None else query
            if request is None:  # the shared embedding failed, BM25 can still answer
                return []
            nearest = self.vector_index.as_retriever(similarity_top_k=top_k*2)
            return await nearest.aretrieve(request)

        # 1 and 2. Vector and BM25 retrieval, the second in a thread while the
        # first waits for the query's embedding.
        found = await asyncio.gather(
            by_meaning(),
            asyncio.to_thread(self.bm25.retrieve, query, top_k=top_k*2),
            return_exceptions=True,
        )
        lost = [f for f in found if isinstance(f, BaseException)]
        for error in lost:
            # A node the vector index has and the store has not is mended by the
            # caller, who searches again.
            if not isinstance(error, Exception) or len(lost) == 2 or "not found in" in str(error):
                raise error
            log_warning(f"[RAG] one half of a search failed ({type(error).__name__}), answering from the other")
        vector_nodes, bm25_results = ([] if isinstance(f, BaseException) else f for f in found)

        # 3. Reciprocal Rank Fusion
        combined_scores = {}
        node_map = {}

        # Vector RRF
        for rank, node_with_score in enumerate(vector_nodes):
            node = node_with_score.node
            node_id = node.node_id
            node_map[node_id] = node
            q_score = node.metadata.get("quality_score", 0.5) if isinstance(node.metadata, dict) else 0.5
            boost = 1.0 + 0.15 * q_score
            combined_scores[node_id] = combined_scores.get(node_id, 0) + (alpha / (rank + 60)) * boost

        # BM25 RRF
        for rank, (node, _) in enumerate(bm25_results):
            node_id = node.node_id
            node_map[node_id] = node
            q_score = node.metadata.get("quality_score", 0.5) if isinstance(node.metadata, dict) else 0.5
            boost = 1.0 + 0.15 * q_score
            combined_scores[node_id] = combined_scores.get(node_id, 0) + ((1 - alpha) / (rank + 60)) * boost

        # 4. Efficient top_k selection via heapq
        top_items = heapq.nlargest(top_k, combined_scores.items(), key=lambda x: x[1])
        
        results = []
        rare = self.bm25.rare_words(query)
        for nid, score in top_items:
            # Determine if this was primarily a BM25 or Vector match based on presence
            in_bm25 = any(n.node_id == nid for n, _ in bm25_results)
            in_vector = any(n.node.node_id == nid for n in vector_nodes)
            method = "hybrid" if (in_bm25 and in_vector) else ("bm25" if in_bm25 else "vector")
            
            node = copy_node_with_retrieval_method(node_map[nid], method)
            if method != "vector":
                node.metadata["_on_topic"] = self.bm25.on_topic(query, node)
            node.metadata["_rare"] = rare
            node_with_score = NodeWithScore(node=node, score=float(score * self.multiplier))
            results.append(node_with_score)
            
        return results


def thread_safe_rag_operation(func):
    """Decorator to ensure thread safety for RAG operations without stalling the event loop."""
    import inspect
    is_async = inspect.iscoroutinefunction(func)

    @wraps(func)
    async def async_wrapper(self, *args, **kwargs):
        from utils.infrastructure.system.yaml_config import config
        lock_timeout = getattr(config, 'rag_lock_seconds', 10.0)
        
        # [CONCURRENCY OPTIMIZATION]: Retrieval is safe for parallel execution.
        if func.__name__ in ['retrieve', 'get_context_for_hallucination_check', 'detect_hallucination']:
            return await func(self, *args, **kwargs)
            
        acquired = False
        try:
            # Acquire in a worker thread to keep the event loop responsive. The
            # wait is shielded: a caller cancelled while the thread still waits
            # would otherwise never learn that it later won the lock, and nothing
            # would release it, which stalled every later RAG write.
            import functools
            waiting = asyncio.get_running_loop().run_in_executor(
                None, functools.partial(self._data_lock.acquire, timeout=lock_timeout))
            try:
                acquired = await asyncio.shield(waiting)
            except asyncio.CancelledError:
                def _release_if_won(done, lock=self._data_lock):
                    try:
                        if done.result():
                            lock.release()
                    except Exception:
                        pass
                waiting.add_done_callback(_release_if_won)
                raise
            if not acquired:
                log_warning(f"RAG operation {func.__name__} timed out waiting for data lock")
                return False if func.__name__ in ['add_memory', 'log_user_interaction'] else None
            
            return await func(self, *args, **kwargs)
        finally:
            if acquired:
                self._data_lock.release()

    @wraps(func)
    def sync_wrapper(self, *args, **kwargs):
        from utils.infrastructure.system.yaml_config import config
        lock_timeout = getattr(config, 'rag_lock_seconds', 10.0)
        
        if func.__name__ in ['retrieve', 'get_context_for_hallucination_check', 'detect_hallucination']:
            return func(self, *args, **kwargs)
            
        acquired = False
        try:
            acquired = self._data_lock.acquire(timeout=lock_timeout)
            if not acquired:
                log_warning(f"RAG sync operation {func.__name__} timed out waiting for data lock")
                return False if func.__name__ in ['add_memory', 'log_user_interaction'] else None
            return func(self, *args, **kwargs)
        finally:
            if acquired:
                self._data_lock.release()

    return async_wrapper if is_async else sync_wrapper


# ── Vector search without stalling the process ───────────────────────
#
# llama_index's SimpleVectorStore.query rebuilds a numpy array from every
# stored embedding (thousands of 768-float Python lists) on each query, in one
# C call that holds the GIL for 100–200 ms, then scores row by row in Python.
# Inside the bot that froze discord.py's voice thread, which must send a frame
# every 20 ms: `!music records` dropped out whenever a reply searched memory.
# The matrix is built once per store change, in small slices that let other
# threads in, and a query is one matrix product.

_VEC_CACHE: dict = {}
_VEC_VERSION: dict = {}
_VEC_SLICE = 256
_VEC_STORE_LOCKS: dict = {}
_VEC_STORE_LOCKS_GUARD = threading.Lock()


def _store_lock(store):
    """One re-entrant lock for a store's query snapshot and all mutations."""
    key = id(store)
    with _VEC_STORE_LOCKS_GUARD:
        lock = _VEC_STORE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _VEC_STORE_LOCKS[key] = lock
            try:
                import weakref
                weakref.finalize(store, _forget_store, key)
            except TypeError:
                pass
        return lock


def _store_matrix(store):
    import time as _time
    import numpy as np
    data = store.data.embedding_dict
    key = id(store)
    version = _VEC_VERSION.get(key, 0)
    cached = _VEC_CACHE.get(key)
    if cached and cached[0] == version and cached[1] == len(data):
        return cached[2], cached[3]
    ids = list(data.keys())
    rows = []
    for i in range(0, len(ids), _VEC_SLICE):
        rows.append(np.asarray([data[k] for k in ids[i:i + _VEC_SLICE]], dtype=np.float32))
        _time.sleep(0)                                   # let the voice thread run
    matrix = np.concatenate(rows) if rows else np.zeros((0, 0), dtype=np.float32)
    if len(matrix):
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        matrix = matrix / np.where(norms == 0, 1.0, norms)
    _VEC_CACHE[key] = (version, len(data), ids, matrix)
    return ids, matrix


def _forget_store(key: int) -> None:
    _VEC_CACHE.pop(key, None)
    _VEC_VERSION.pop(key, None)
    _VEC_STORE_LOCKS.pop(key, None)


def install_fast_vector_load() -> None:
    """Read a SimpleVectorStore file without llama_index's generic decoder.

    `SimpleVectorStoreData.from_dict` asks, in Python, what type each float of
    each embedding is: eight million of them, some 40 s at every boot with the
    interpreter held — and whatever played meanwhile broke up. The file is
    three plain dictionaries; anything else is left to llama_index."""
    try:
        import json
        import os
        from llama_index.core.vector_stores.simple import SimpleVectorStore, SimpleVectorStoreData
    except Exception as _lost:          # searches still answer, slowly, holding the interpreter
        swallowed(_lost)
        return
    if getattr(SimpleVectorStore, "_kaia_fast_load", False):
        return
    original = SimpleVectorStore.from_persist_path.__func__

    def from_persist_path(cls, persist_path, fs=None):
        if fs is None and os.path.isfile(persist_path):
            with open(persist_path, "rb") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict) and set(raw) == {"embedding_dict", "text_id_to_ref_doc_id", "metadata_dict"} \
                    and all(isinstance(v, dict) for v in raw.values()):
                return cls(SimpleVectorStoreData(**raw))
        return original(cls, persist_path, fs=fs)

    SimpleVectorStore.from_persist_path = classmethod(from_persist_path)
    SimpleVectorStore._kaia_fast_load = True


def install_fast_vector_query() -> None:
    """Route SimpleVectorStore's top-k queries — filtered and node-restricted
    ones included — through the cached matrix. Non-default modes keep
    llama_index's path."""
    try:
        import numpy as np
        from llama_index.core.vector_stores.simple import SimpleVectorStore, build_metadata_filter_fn
        from llama_index.core.vector_stores.types import VectorStoreQueryMode, VectorStoreQueryResult
    except Exception as _lost:          # searches still answer, slowly, holding the interpreter
        swallowed(_lost)
        return
    if getattr(SimpleVectorStore, "_kaia_fast", False):
        return
    original_query = SimpleVectorStore.query
    original_add = SimpleVectorStore.add
    original_delete = SimpleVectorStore.delete
    original_delete_nodes = getattr(SimpleVectorStore, "delete_nodes", None)

    def bump(self):
        _VEC_VERSION[id(self)] = _VEC_VERSION.get(id(self), 0) + 1

    def query(self, query, **kwargs):
        with _store_lock(self):
            return _query_locked(self, query, **kwargs)

    def _query_locked(self, query, **kwargs):
        if query.mode != VectorStoreQueryMode.DEFAULT or query.query_embedding is None:
            return original_query(self, query, **kwargs)
        if query.filters is not None and self.data.embedding_dict and not self.data.metadata_dict:
            return original_query(self, query, **kwargs)     # raises, as llama_index does
        ids, matrix = _store_matrix(self)
        if not ids:
            return VectorStoreQueryResult(similarities=[], ids=[])
        # Filtered and node-restricted queries are most of them (identity
        # scoping, type filters), and llama_index answers those by building a
        # fresh array of every candidate embedding in one GIL-holding call. The
        # candidates are picked here in Python, which yields, and scored as rows
        # of the cached matrix.
        rows = None
        if query.filters is not None or query.node_ids is not None:
            keep_meta = build_metadata_filter_fn(lambda nid: self.data.metadata_dict[nid], query.filters)
            allowed = set(query.node_ids) if query.node_ids is not None else None
            rows = np.fromiter((i for i, nid in enumerate(ids)
                                if (allowed is None or nid in allowed) and keep_meta(nid)), dtype=np.intp)
            if not len(rows):
                return VectorStoreQueryResult(similarities=[], ids=[])
        q = np.asarray(query.query_embedding, dtype=np.float32)
        qn = np.linalg.norm(q)
        q = q / qn if qn else q
        sims = (matrix if rows is None else matrix[rows]) @ q
        k = min(int(query.similarity_top_k or len(sims)), len(sims))
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        pick = top if rows is None else rows[top]
        return VectorStoreQueryResult(similarities=[float(sims[i]) for i in top], ids=[ids[i] for i in pick])

    def add(self, *a, **kw):
        with _store_lock(self):
            out = original_add(self, *a, **kw)
            bump(self)
            return out

    def delete(self, *a, **kw):
        with _store_lock(self):
            out = original_delete(self, *a, **kw)
            bump(self)
            return out

    SimpleVectorStore.query = query
    SimpleVectorStore.add = add
    SimpleVectorStore.delete = delete
    if original_delete_nodes:
        def delete_nodes(self, *a, **kw):
            with _store_lock(self):
                out = original_delete_nodes(self, *a, **kw)
                bump(self)
                return out
        SimpleVectorStore.delete_nodes = delete_nodes
    SimpleVectorStore._kaia_fast = True
