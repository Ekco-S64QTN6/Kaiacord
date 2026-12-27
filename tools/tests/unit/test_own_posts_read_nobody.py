"""Her own posts are hers: nobody's words in front of her, and not her last posts either."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from utils.core.kaia_rag_query import RetrievalResults

LOG = {"content": "Starkind: it sparked a chuckle. it was a linking of symbolic association.",
       "metadata": {"source_type": "user_logs",
                    "file_path": "/kb/user_logs/Starkind_5/interactions_20261202.md"}}
PROFILE = {"content": "likes minimalism", "metadata": {"file_path": "/kb/user_logs/Starkind_5/user_profile.md"}}
BOOK = {"content": "the matrix has its roots in primitive arcades",
        "metadata": {"source_type": "general_knowledge", "file_path": "/kb/books/Book - Neuromancer.md"}}
DREAM = {"content": "a reflection of hers", "metadata": {"source_type": "kaia_reflection",
                                                         "file_path": "/kb/kaia_dreams/books/dream_1.md"}}


def _retrieved(platform, *, news=False):
    """What the retrieval stage hands on for a turn on `platform`."""
    from utils.core.message_processor import MessageProcessor

    class Handed(Exception):
        pass

    mp = MessageProcessor.__new__(MessageProcessor)
    mp.config = SimpleNamespace(rag_retrieval_timeout=5)

    async def setup(ctx):
        async def rag(nodes):
            result = RetrievalResults(nodes, confidence=0.77)
            result.told = {"about": "Cara", "lines": [("personal fact", "october")]}
            return result
        if news:
            snapshot = {"content": "channel excerpt", "metadata": {"source_type": "snapshot"}}
            return {k: asyncio.create_task(rag(nodes)) for k, nodes in (
                ("rag", [BOOK]), ("rag_news", [LOG, DREAM]), ("news_extra_0", [snapshot, PROFILE])
            )}, True, True, "news"
        return {"rag": asyncio.create_task(rag([LOG, BOOK, PROFILE, DREAM]))}, False, False, "q"

    async def handed(ctx, results, *a):
        raise Handed(results if news else results["rag"])

    mp._setup_retrieval_tasks = setup
    mp._process_retrieval_results = handed
    ctx = SimpleNamespace(intent=None, message=SimpleNamespace(platform=platform))
    try:
        asyncio.run(mp._retrieve_and_generate(ctx))
    except Handed as h:
        return h.args[0]
    raise AssertionError("retrieval was not handed on")


@pytest.mark.parametrize("platform", ["broadcast", "overnight", "letter"])
def test_a_post_of_her_own_retrieves_nobodys_words(platform):
    got = _retrieved(platform)
    assert got == [BOOK, DREAM]
    assert got.retrieval_confidence == 0.77


def test_a_conversation_still_reads_what_people_said():
    assert _retrieved("discord") == [LOG, BOOK, PROFILE, DREAM]


def test_her_own_news_posts_exclude_all_conversation_sources_and_recall_notes():
    results = _retrieved("broadcast", news=True)
    assert results == {"rag": [BOOK], "rag_news": [DREAM], "news_extra_0": []}
    assert all(nodes.told is None for nodes in results.values())
    assert _retrieved("discord", news=True)["rag"].told["about"] == "Cara"


def test_nothing_left_means_no_confidence():
    from utils.core.message_processor import without_peoples_words
    got = without_peoples_words(RetrievalResults([LOG, PROFILE], confidence=0.9))
    assert got == [] and got.retrieval_confidence == 0.0
    assert without_peoples_words([]) == []


def test_an_opener_to_someone_is_shown_what_people_said_not_her_own_lines(tmp_path, monkeypatch):
    now = time.time()
    from utils.core.kaia_proactive import ProactiveEngine, ProactiveTrigger
    monkeypatch.chdir(tmp_path)                       # no beliefs file here
    # Her journal is told as a subject of its own, not laid beside every other one.
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "identity_stream.md").write_text(
        "**2026-12-25**\nthe cuttlefish were a bit much, though.\n", encoding="utf-8")
    memory = [
        {"role": "system", "content": "[summary of earlier conversation: kaia found comfort in old notes on pgbackrest]"},
        {"role": "user", "content": "Ekco: last week's news", "timestamp": now - 7 * 86400},
        {"role": "user", "content": "Ekco: the factory just makes furries now, deal with it old man", "timestamp": now},
        {"role": "assistant", "content": "i was just reading through some old notes on pgbackrest, actually."},
        {"role": "assistant", "content": "it's funny, the more you try to control a star system...",
         "unprompted": True},
        {"role": "user", "content": "Starkind: that's the older one", "timestamp": now, "answers": "the cabin line"},
    ]
    state = SimpleNamespace(channel_memory={7: memory}, relationships={})
    gather = ProactiveEngine()._gather_cognitive_injections
    got = gather(ProactiveTrigger(trigger_type="conversation_followup", channel_id=7, context="remote work",
                                  target_user="Ekco"), state)
    assert "Ekco: the factory just makes furries now, deal with it old man" in got
    assert "pgbackrest" not in got and "star system" not in got and "Kaia:" not in got
    assert "cuttlefish" not in got and "last week" not in got
    assert 'Starkind: [answering your earlier line "the cabin line"] that\'s the older one' in got
    # A book, a dream or a view of hers starts from itself, and can go to her public feeds.
    for source in ("belief_musing", "own_experience", "anchor_callback", "dream_echo"):
        own = gather(ProactiveTrigger(trigger_type=source, channel_id=7, context="remote work"), state)
        assert "furries" not in own and "Starkind" not in own


@pytest.mark.parametrize("post, recent, worn", [
    # A name set off by a comma hid the opening: the third "it's funny" went out.
    ("it's funny, hearing about those ai chips.",
     ["ekco, it's funny, thinking about it now.", "it's odd how things come back.",
      "ekco, it's funny, i was just reading."], True),
    ("ekco, it's funny how that went.", ["it's funny, one.", "it's funny, two."], True),
    ("ekco, the chips went to china.", ["ekco, it's funny, one.", "ekco, it's funny, two."], False),
    ("yeah.", ["yeah.", "yeah."], True),                       # nothing after the comma to read past
])
def test_the_opening_is_read_past_a_name(post, recent, worn):
    from utils.social.social_response_generator import repeats_opening
    assert bool(repeats_opening(post, recent)) is worn
