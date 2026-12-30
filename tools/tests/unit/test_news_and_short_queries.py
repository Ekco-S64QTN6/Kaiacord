"""Retrieval routing for news turns and short questions."""
import threading
import time
from datetime import datetime

import pytest
from llama_index.core import Settings, VectorStoreIndex
from llama_index.core.embeddings import MockEmbedding
from llama_index.core.schema import NodeWithScore, TextNode

from utils.core.kaia_rag_query import (
    RAGQueryMixin, _FRESH_NEWS, _NAMED_PERIOD, _asks_for_newest)
from utils.core.kaia_rag_indexer import RAGIndexerMixin


@pytest.mark.parametrize("q,question", [
    ("who wrote neuromancer?", True),
    ("tell me about neuromancer", True),
    ("what is a pogonip", True),
    ("how are you?", False),
    ("anyone?", False),
    ("hehe", False),
    ("australians are crazy", False),
    ("https://youtube.com/shorts/abc?is=xyz", False),
])
def test_a_short_question_is_not_small_talk(q, question):
    assert RAGQueryMixin._is_short_question(q) is question


def test_freshness_and_named_periods_are_told_apart():
    assert _FRESH_NEWS.search("what's the latest news on iran")
    assert not _FRESH_NEWS.search("what happened with iran in june? any news")
    assert _NAMED_PERIOD.search("what happened with iran in june")
    assert _NAMED_PERIOD.search("news from last month")
    assert not _NAMED_PERIOD.search("what's the latest news on iran")


@pytest.mark.parametrize("q, newest", [
    ("thoughts on the news kaia", True), ("seen the news?", True), ("what do you make of the headlines", True),
    ("any big news?", True), ("anything new on iran", True),
    ("what do you make of the news in march", False), ("the news from last month", False),
    ("good news, the cable works", False), ("fake news lol", False),
])
def test_thoughts_on_the_news_asks_for_the_newest(q, newest):
    """It says neither "latest" nor "today", found no brief at all, and she made the headlines up."""
    assert _asks_for_newest(q) is newest


class _Rag(RAGQueryMixin, RAGIndexerMixin):
    def __init__(self):
        self.indices = {"knowledge": VectorStoreIndex([])}
        self.indexed_files = {}
        self._data_lock = threading.RLock()


def test_the_newest_briefs_on_the_topic_join_a_news_pool(monkeypatch):
    monkeypatch.setattr(Settings, "_embed_model", MockEmbedding(embed_dim=8))
    rag = _Rag()

    def brief(day, text):
        path = f"/kb/news/daily/news_brief_202609{day:02d}.md"
        node = TextNode(text=text, metadata={"file_path": path})
        rag.indices["knowledge"].insert_nodes([node])
        rag.indexed_files[path] = {"nodes": [node.node_id]}
        return node.node_id

    old = brief(1, "Iran talks stall.")
    brief(20, "Crop yields fall.")           # newest, but off topic
    new = brief(21, "Iran and the Gulf states meet.")
    pool = [NodeWithScore(node=rag.indices["knowledge"].docstore.get_node(old), score=1.2)]

    added = rag._latest_news_candidates(pool, "what's the latest news on iran")
    assert [n.node.node_id for n in added] == [new]
    assert added[0].score == 1.2

    general = rag._latest_news_candidates(pool, "any news today?")
    assert len(general) == 2  # no topic: every newest brief not already held
    # With no topic the question is only "what is new": the newest lead the pool.
    pool.append(NodeWithScore(node=TextNode(text="a podcast transcript"), score=0.7))
    pool.append(NodeWithScore(node=TextNode(text="another one"), score=0.6))
    assert {n.score for n in rag._latest_news_candidates(pool, "any news today?")} == {1.2}
    assert {n.score for n in rag._latest_news_candidates(pool, "what's the latest news on iran")} == {0.7}
    # "interesting" is not a topic: it kept only chunks with the word in them, so
    # asked on 28 Nov she was offered none of the week's briefs.
    assert len(rag._latest_news_candidates(pool, "anything interesting in the news today?")) == 2
    assert len(rag._latest_news_candidates(pool, "any big news out there lately?")) == 2
    assert len(rag._latest_news_candidates(pool, "kaia, thoughts on the news? have you read it")) == 2


@pytest.mark.parametrize("q,strategy", [
    ("Kaia, tell me about recent hacker news", "SYNTHESIS_SCAN"),
    ("Kaia, tell me about recent Iran war news", "SYNTHESIS_SCAN"),
    ("any news today?", "SYNTHESIS_SCAN"),
    ("tell me about neuromancer", "PRECISE_RECALL"),
    ("who is starkind", "PRECISE_RECALL"),
    ("thats good news", None),
])
def test_a_news_request_is_not_routed_as_a_question_about_kaia(q, strategy):
    from utils.core.intent_classifier import IntentParser
    intent = IntentParser().fast_parse(q)
    assert (intent.suggested_strategy if intent else None) == strategy


def test_chat_logs_keep_their_weight_when_the_conversation_is_the_question():
    from utils.core.kaia_rag_query import _CONVERSATION_CUE
    assert _CONVERSATION_CUE.search("what did we say about the iran news")
    assert not _CONVERSATION_CUE.search("tell me about recent hacker news")


import pytest


@pytest.mark.parametrize("text, about_her", [
    ("kaia tell me about neuromancer", False),
    ("kaia, who is ekco", False),
    ("tell me about the whole raid", False),
    ("kaia who are you", True),
    ("kaia what is your favourite book", True),
    ("tell me about yourself", True),
])
def test_precise_recall_is_about_her_only_when_she_is_the_subject(text, about_her):
    """Addressing her by name is not asking about her."""
    from types import SimpleNamespace
    from utils.core.kaia_rag import KaiaRAG
    rag = KaiaRAG.__new__(KaiaRAG)
    r = rag._route_retrieval_strategy("general", text, SimpleNamespace(suggested_strategy="PRECISE_RECALL"), text)
    assert r["is_kaia_query"] is about_her
    assert r["is_entity_query"] is (not about_her)


@pytest.mark.parametrize("text", [
    "how do I fix error 1017 on the server",
    "my eqgame keeps crashing at zoning",
])
def test_a_diagnostic_searches_the_guides_as_well_as_the_logs(text):
    """An error question is answered from the knowledge index as well; searching
    chat logs alone never reached the guides there."""
    from utils.core.intent_classifier import IntentParser
    from utils.core.kaia_rag import KaiaRAG
    intent = IntentParser().fast_parse(text)
    assert intent.suggested_strategy == "DIAGNOSTIC_DEEP_DIVE"
    rag = KaiaRAG.__new__(KaiaRAG)
    routing = rag._route_retrieval_strategy("tech", text.lower(), intent, text.lower())
    targets, _ = rag._target_indices(routing, 5)
    assert "knowledge" in targets and "logs" in targets


# ── Whose profile and logs, and what counts as news ───────────────────

_ROUTING = {"strategy": "PRECISE_RECALL", "is_casual": False, "is_dream_query": False,
            "is_social_identity": False, "is_entity_query": True, "is_news_query": False}


def _node(path, text, **meta):
    from llama_index.core.schema import NodeWithScore, TextNode
    return NodeWithScore(node=TextNode(text=text, metadata={"file_path": path, **meta}), score=1.0)


def _at(node, score):
    node.score = score
    return node


def _scored(nodes, routing, relevant_ids, **kw):
    rag = RAGQueryMixin()
    rag.indices = {}
    out = rag._score_and_filter_nodes(nodes, "who is starkind", relevant_ids, routing, 20,
                                      kw.get("include_news", False), kw.get("strict", True))
    return {r["metadata"]["file_path"]: r["label"] for r in out}


def test_who_is_x_reaches_the_named_persons_profile_and_logs():
    """Identity-scoped to the asker alone, "who is starkind" reached nothing
    Starkind had said. Profiles indexed before they were typed carry
    source_type user_logs, so they are recognised by filename."""
    star = "/kb/user_logs/Starkind_2/"
    nodes = [
        _node(star + "user_profile.md", "Starkind profile", source_type="user_logs", user_id="2"),
        _node(star + "interactions_20260920.md", "Starkind: nala again", source_type="user_logs", user_id="2"),
        _node("/kb/user_logs/Bones_197/user_profile.md", "a stranger", source_type="user_profile", user_id="197"),
        _node("/kb/user_logs/Other_3/interactions_20260920.md", "someone else", source_type="user_logs", user_id="3"),
    ]
    got = _scored(nodes, dict(_ROUTING, named_ids={"2"}), {"1"})
    assert got[star + "user_profile.md"].startswith("Profile")
    assert star + "interactions_20260920.md" in got
    assert "/kb/user_logs/Bones_197/user_profile.md" not in got
    assert "/kb/user_logs/Other_3/interactions_20260920.md" not in got


def test_a_short_id_does_not_admit_a_folder_that_contains_it():
    nodes = [_node("/kb/user_logs/Ekco_177011971818782721/interactions_20260920.md", "x",
                   source_type="user_logs")]
    assert not _scored(nodes, dict(_ROUTING, named_ids=set()), {"197"})


def test_only_the_news_folder_is_news():
    """A dream about a brief is named after it, and a document may have news
    in its title; neither is dropped from a turn that is not about news."""
    nodes = [
        _node("/kb/kaia_dreams/other/dream_20260928_033930_news_brief_20260924.md", "a dream", source_type="news"),
        _node("/kb/documents/research - news analysis and extraction plan.md", "a plan", source_type="general_knowledge"),
        _node("/kb/news/daily/news_brief_20260924.md", "a brief", source_type="news"),
    ]
    routing = dict(_ROUTING, strategy=None, is_entity_query=False, named_ids=set())
    got = _scored(nodes, routing, set(), strict=False)
    assert set(got) == {nodes[0].node.metadata["file_path"], nodes[1].node.metadata["file_path"]}


@pytest.mark.parametrize("itype, path, expected", [
    ("user_profiles", "/kb/user_logs/Starkind_2/user_profile.md", "user_profile"),
    ("logs", "/kb/user_logs/Starkind_2/interactions_20260920.md", "user_logs"),
    ("dreams", "/kb/kaia_dreams/other/dream_20260928_news_brief_20260924.md", "dream"),
    ("knowledge", "/kb/news/daily/news_brief_20260924.md", "news"),
])
def test_the_indexer_types_profiles_and_dreams_by_what_they_are(itype, path, expected):
    from llama_index.core import Document
    doc = Document(text="text")
    RAGIndexerMixin._apply_priority_metadata(None, doc, itype, path)
    assert doc.metadata["source_type"] == expected


def test_a_question_names_people_by_their_log_folder():
    rag = RAGQueryMixin()
    rag._known_user_folders = ["Starkind_2", "BiG SiP_221666", "Tenno_Henka_9",
                               "Kaia-Autonomous_channel_5", "Bones_197"]
    rag._resolve_identity_mappings = lambda uid: {uid}
    assert rag._named_user_ids("who is starkind's cat") == {"2"}
    assert rag._named_user_ids("ask big sip and tenno henka") == {"221666", "9"}
    assert rag._named_user_ids("starkindness") == set()
    assert rag._named_user_ids("kaia-autonomous channel") == set()


def _people(tmp_path):
    from utils.core.kaia_rag_query import names_people_go_by
    logs = {"GnowmaticFlux_7": ("GuardNGnowm", 4), "Tenno_Henka_9": ("Tenno Henka", 5),
            "Robin_Hood_3": ("Robin Hood", 3), "Robin_Banks_4": ("Robin Banks", 3)}
    for folder, (speaker, count) in logs.items():
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "interactions_20261201.md").write_text(
            "".join(f"[2026-12-01 10:0{i}:00] {speaker}: hello\n[2026-12-01 10:0{i}:05] Kaia: hi\n" for i in range(count))
            + "[2026-12-01 11:00:00] Passing Name: once\n", encoding="utf-8")
    return names_people_go_by(str(tmp_path), list(logs))


def test_people_are_known_by_the_name_they_go_by_now(tmp_path):
    names = _people(tmp_path)
    assert "guardngnowm" in names["GnowmaticFlux_7"] and "gnowmaticflux" in names["GnowmaticFlux_7"]
    assert "kaia" not in names["GnowmaticFlux_7"] and "passing name" not in names["GnowmaticFlux_7"]
    assert "tenno" in names["Tenno_Henka_9"], "nobody types the whole of it"
    assert "robin" not in names["Robin_Hood_3"] | names["Robin_Banks_4"], "two people's first word is nobody's"


def test_a_question_names_people_by_the_name_they_go_by_now(tmp_path):
    rag = RAGQueryMixin()
    rag._known_user_names = _people(tmp_path)
    rag._known_user_folders = list(rag._known_user_names)
    rag._resolve_identity_mappings = lambda uid: {uid}
    assert rag._named_user_ids("who is guardngnowm?") == {"7"}
    assert rag._named_user_ids("what did tenno say about the grid") == {"9"}
    assert rag._named_user_ids("robin hood or robin") == {"3"}
    assert rag._own_names({"9"}) == {"tenno henka", "tenno"}


def test_an_old_passage_is_shown_under_the_name_its_person_has_now(tmp_path):
    """Headed GnowmaticFlux over lines signed GuardNGnowm, one person read as two."""
    from utils.core.kaia_rag_query import current_names
    _people(tmp_path)
    rag = RAGQueryMixin()
    rag.indices = {}
    rag._names_now = current_names(str(tmp_path), ["GnowmaticFlux_7", "Tenno_Henka_9", "Kaia-Autonomous_channel_5"])
    assert rag._names_now == {"7": "GuardNGnowm", "9": "Tenno Henka"}
    old = ("[2026-05-01 10:00:00] GnowmaticFlux: GnowmaticFlux: that was my name\n"
           "[2026-05-01 10:00:05] Kaia: GnowmaticFlux, noted")
    nodes = [_node("/kb/user_logs/GnowmaticFlux_7/interactions_20260501.md", old,
                   source_type="user_logs", user_id="7", user_name="GnowmaticFlux"),
             _node("/kb/user_logs/Tenno_Henka_9/interactions_20261201.md", "[2026-12-01 10:00:00] Tenno Henka: hello",
                   source_type="user_logs", user_id="9", user_name="Tenno_Henka")]
    out = rag._score_and_filter_nodes(nodes, "who is starkind", {"7", "9"}, _ROUTING, 20, False, False)
    assert {r["metadata"]["user_name"] for r in out} == {"GuardNGnowm", "Tenno Henka"}
    [shown] = [r["content"] for r in out if r["metadata"]["user_id"] == "7"]
    # The signature, not what anybody wrote.
    assert shown == old.replace("] GnowmaticFlux: ", "] GuardNGnowm: ", 1)
    assert nodes[0].node.metadata["user_name"] == "GnowmaticFlux", "the index is not written to"


def test_a_name_is_taken_out_of_a_topic_search_whole():
    without = RAGQueryMixin._without_names
    assert without("Starkind would replace Starkind's word", {"starkind"}).split() == ["would", "replace", "word"]
    assert without("starkindness", {"starkind"}) == "starkindness"
    assert without("@starkind", {"starkind"}) == "", "nothing left to look up"


def test_someone_named_in_a_question_brings_their_own_lines():
    mine = [_node(f"/kb/user_logs/Asker_1/interactions_2026110{i}.md", f"mine, {i}",
                  source_type="user_logs", user_id="1") for i in range(1, 6)]
    theirs = _at(_node("/kb/user_logs/Tenno_Henka_9/interactions_202608_archive.md", "the grid again",
                       source_type="user_logs", user_id="9"), 0.05)
    routing = dict(_ROUTING, named_ids={"9"})
    path = theirs.node.metadata["file_path"]
    assert list(_scored(mine + [theirs], routing, {"1"}))[:1] != [path], "thin and old, it came last or not at all"
    theirs.score = 0.05
    assert list(_scored(mine + [theirs], dict(routing, about_person=True), {"1"}))[0] == path


def test_a_persons_own_lines_are_read_in_the_order_they_were_found():
    """By score the newest came first, and a fact someone told her once is old."""
    logs = [_node(f"/kb/user_logs/Asker_1/interactions_2026{m:02d}_archive.md", f"month {m}",
                  source_type="user_logs", user_id="1") for m in range(1, 8)]
    for n, hit in enumerate(logs):
        hit.node.metadata["timestamp"], hit.score = time.time() - 86400 * 40 * (7 - n), 0.9
    best = [logs[0], logs[2]]
    routing = dict(_ROUTING, own_life=True, own_rank={h.node.node_id: n for n, h in enumerate(best)})
    got = list(_scored(logs, routing, {"1"}, strict=False))
    assert got[:2] == [h.node.metadata["file_path"] for h in best] and len(got) == 4


def test_a_possessive_is_not_a_title_word():
    """"Kaia's" tokenises to "kaia" and "s"; the "s" matched every title with a
    possessive, so a reflection mentioning "internal" pulled in "Kaia's Internal
    Monologue and Data Manipulation" whole."""
    rag = RAGQueryMixin.__new__(RAGQueryMixin)
    rag.indexed_files = {"/kb/documents/Kaia - Kaia's Internal Monologue and Data Manipulation.md": {},
                         "/kb/documents/AI - Machine Consciousness Research Program Whitepaper.md": {}}
    path, _ = rag._title_match({"internal", "s", "thoughts"}, set())
    assert path is None
    path, overlap = rag._title_match({"machine", "consciousness", "whitepaper"}, set())
    assert path.endswith("Whitepaper.md") and "s" not in overlap


def test_only_a_short_message_can_name_a_document_by_title():
    """Of 43 production matches nearly all came from quips seeded with a long
    reflection and from agent-board posts, which share two title words with
    some file by chance; the whole file then became the reply's context."""
    import inspect
    src = inspect.getsource(RAGQueryMixin)
    assert "len(own_lower.split()) > self.FAST_PATH_MAX_WORDS" in src
    assert RAGQueryMixin.FAST_PATH_MAX_WORDS <= 40


def test_a_question_about_the_askers_own_life_reads_only_their_logs():
    """Asked "what's my dog called?", she answered from other people's logs with the name
    of somebody else's cat."""
    from utils.core.kaia_rag_query import asks_about_self
    for own in ("what's my dog called?", "what do i drive these days?", "do you remember my sister's name?",
                "kaia who am i to you?", "what did i say about tool yesterday?", "what does my sister do for work?",
                "what bike did my dad used to drive?", "where was the bar i used to work at?", "how old is my cat?"):
        assert asks_about_self(own), own
    for not_own in ("what should i put on my profile?", "how do i fix my dns", "when my dog died they asked me",
                    "what do you think of starkind?", "i don't remember where i saw it", "how many cores does the pi have?",
                    "i used to work there", "my sister does what she likes"):
        assert not asks_about_self(not_own), not_own
    nodes = [_node("/kb/user_logs/Cecily_1/interactions_20261021.md", "my greyhound is biscuit",
                   source_type="user_logs", user_id="1"),
             _node("/kb/user_logs/Ekco_2/interactions_20261021.md", "lucky is asleep",
                   source_type="user_logs", user_id="2")]
    routing = dict(_ROUTING, strategy="CONVERSATIONAL", is_entity_query=False)
    everyone = _scored(nodes, routing, {"1"}, strict=False)
    own = _scored(nodes, dict(routing, own_life=True), {"1"}, strict=False)
    assert len(everyone) == 2 and list(own) == ["/kb/user_logs/Cecily_1/interactions_20261021.md"]
    named = _scored(nodes, dict(routing, own_life=True, named_ids={"2"}), {"1"}, strict=False)
    assert len(named) == 2
    # An old, thin match is still the only place the answer is, and it is read first.
    thin = [_at(n, 0.2) for n in nodes[:1]] + [
        _node("/kb/documents/Lore - Haplo's Dog.md", "the dog", source_type="general_knowledge")]
    got = _scored(thin, dict(routing, own_life=True), {"1"}, strict=False)
    assert list(got) == ["/kb/user_logs/Cecily_1/interactions_20261021.md", "/kb/documents/Lore - Haplo's Dog.md"]
