"""Query-specific retrieval labels must never mutate shared docstore nodes."""

import asyncio
from types import SimpleNamespace

from llama_index.core.schema import NodeWithScore, TextNode

from utils.core.kaia_rag_query import RAGQueryMixin, without_padding
from utils.core.kaia_rag_retriever import HybridRetriever


class _FakeVectorRetriever:
    def __init__(self, results):
        self.results = results

    async def aretrieve(self, _query):
        return list(self.results)


class _FakeVectorIndex:
    def __init__(self, results):
        self.results = results
        self.storage_context = SimpleNamespace(
            docstore=SimpleNamespace(docs={}),
        )

    def as_retriever(self, similarity_top_k):
        assert similarity_top_k > 0
        return _FakeVectorRetriever(self.results)


class _QueryBM25:
    def __init__(self, general, keyword):
        self.general = general
        self.keyword = keyword

    def retrieve(self, query, top_k=10):
        assert top_k > 0
        if query == "vector-only":
            return [(self.keyword, 1.0)]
        return [(self.keyword, 1.0), (self.general, 0.9)]

    def rare_words(self, query):
        return frozenset()

    def on_topic(self, query, node):
        return True


def _scored(results):
    """Mirror the metadata hand-off performed by _score_and_filter_nodes()."""
    scored = []
    for result in results:
        metadata = dict(result.node.metadata)
        metadata["retrieval_method"] = metadata["_retrieval_method"]
        scored.append({
            "content": result.node.get_content(),
            "score": float(result.score or 0.0),
            "metadata": metadata,
        })
    return scored


def test_overlapping_queries_keep_their_own_hybrid_classification():
    async def scenario():
        general = TextNode(
            text="general knowledge candidate",
            metadata={"source_type": "general_knowledge", "quality_score": 0.5},
        )
        keyword = TextNode(
            text="keyword matched candidate",
            metadata={"source_type": "knowledge", "quality_score": 0.5},
        )
        vector_index = _FakeVectorIndex([
            NodeWithScore(node=general, score=0.9),
            NodeWithScore(node=keyword, score=0.8),
        ])
        hybrid = HybridRetriever(vector_index, _QueryBM25(general, keyword), multiplier=1.0)

        allow_first_score = asyncio.Event()
        first_retrieval_done = asyncio.Event()

        async def first_query():
            results = await hybrid.retrieve("vector-only", top_k=2)
            first_retrieval_done.set()
            # Model the caller's later await (fresh-news candidates) before
            # _score_and_filter_nodes consumes this request's node metadata.
            await allow_first_score.wait()
            return results

        first_task = asyncio.create_task(first_query())
        await first_retrieval_done.wait()
        second_results = await hybrid.retrieve("hybrid", top_k=2)
        allow_first_score.set()
        first_results = await first_task

        assert general.metadata == {
            "source_type": "general_knowledge", "quality_score": 0.5,
        }
        first_general = next(n for n in first_results if n.node.node_id == general.node_id)
        second_general = next(n for n in second_results if n.node.node_id == general.node_id)
        assert first_general.node is not general
        assert second_general.node is not general
        assert first_general.node.metadata["_retrieval_method"] == "vector"
        assert second_general.node.metadata["_retrieval_method"] == "hybrid"

        # The common keyword node activates without_padding. A's vector-only
        # general-knowledge candidate must be discarded; B's hybrid candidate stays.
        first_kept = without_padding(_scored(first_results), "ordinary statement")
        second_kept = without_padding(_scored(second_results), "ordinary statement")
        assert all(n["metadata"]["source_type"] != "general_knowledge" for n in first_kept)
        assert any(n["metadata"]["source_type"] == "general_knowledge" for n in second_kept)

    asyncio.run(scenario())


def test_vector_only_fallback_uses_a_request_local_node_copy():
    shared = TextNode(
        text="vector fallback candidate",
        metadata={"source_type": "general_knowledge"},
    )

    class QueryHarness(RAGQueryMixin):
        def __init__(self):
            self.indices = {"knowledge": _FakeVectorIndex([
                NodeWithScore(node=shared, score=0.9),
            ])}
            self.bm25_cache = {}

    results = asyncio.run(
        QueryHarness()._execute_hybrid_retrieval("knowledge", "question", 3)
    )

    assert len(results) == 1
    assert results[0].node is not shared
    assert results[0].node.metadata["_retrieval_method"] == "vector"
    assert shared.metadata == {"source_type": "general_knowledge"}


def test_latest_news_candidates_labels_a_copy_not_the_docstore_node():
    from threading import Lock
    from types import SimpleNamespace

    shared = TextNode(
        text="latest space weather brief",
        metadata={"source_type": "news", "file_path": "/tmp/knowledge_base/news/2026-11-27-brief.md"},
    )

    class QueryHarness(RAGQueryMixin):
        def __init__(self):
            self.indices = {
                "knowledge": SimpleNamespace(
                    docstore=SimpleNamespace(
                        get_node=lambda node_id, raise_error=False: shared if node_id == shared.node_id else None,
                    )
                )
            }
            self.indexed_files = {
                "/tmp/knowledge_base/news/2026-11-27-brief.md": {"nodes": [shared.node_id]},
            }
            self._data_lock = Lock()

        @staticmethod
        def _dated_filename_ts(_path):
            return 1_795_737_600.0

    results = QueryHarness()._latest_news_candidates([], "")

    assert len(results) == 1
    assert results[0].node is not shared
    assert results[0].node.metadata["_retrieval_method"] == "recent"
    assert shared.metadata == {
        "source_type": "news",
        "file_path": "/tmp/knowledge_base/news/2026-11-27-brief.md",
    }


def test_a_search_that_timed_out_is_logged_by_name(monkeypatch):
    """A TimeoutError has no text of its own: the line ended at the colon."""
    import asyncio

    from utils.core import kaia_rag_query
    from utils.core.kaia_rag import KaiaRAG

    async def slow(itype):
        raise asyncio.TimeoutError

    rag, said = KaiaRAG.__new__(KaiaRAG), []
    monkeypatch.setattr(rag, "bm25_for", slow, raising=False)
    monkeypatch.setattr(kaia_rag_query, "log_error", said.append)
    assert asyncio.run(rag._execute_hybrid_retrieval("logs", "the roof", 5)) == []
    assert said == ["Retrieval failed for logs: TimeoutError: "]


def test_a_private_search_failure_reports_its_type_without_the_query(monkeypatch):
    import asyncio
    from utils.core import kaia_rag_query, private_turn

    query = "private words echoed by the backend"
    rag = kaia_rag_query.RAGQueryMixin()
    rag.indices = {"logs": object()}
    diagnostics = []
    for logger in ("log_error", "log_debug", "log_warning"):
        monkeypatch.setattr(kaia_rag_query, logger, diagnostics.append)

    async def failed_index(itype):
        raise ValueError(query)

    def failed_router(*args):
        raise RuntimeError(query)

    monkeypatch.setattr(rag, "bm25_for", failed_index)
    monkeypatch.setattr(rag, "_route_retrieval_strategy", failed_router)
    token = private_turn.enter(True)
    try:
        assert asyncio.run(rag._execute_hybrid_retrieval("logs", query, 5)) == []
        assert asyncio.run(rag.retrieve(query)) == []
    finally:
        private_turn.leave(token)
    messages = "\n".join(diagnostics)
    assert "ValueError" in messages and "RuntimeError" in messages
    assert query not in messages and private_turn.WITHHELD in messages
