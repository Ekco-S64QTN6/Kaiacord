"""Asked whether she read "that podcast transcript", she opens the one that is meant."""
import asyncio
import os
import types

import pytest

import utils.core.kaia_rag_query as rq
from utils.core import meant_document as md

NOW = 1_800_000_000.0
DAY = 86400.0
KB = "/kb/transcripts/"
LOCKS = KB + "Transcript - Lockpicking_101 with Ada Pell and Hugo Brand.md"
TIDES = KB + "Transcript - Why the Tides Are Late.md"
OLD = KB + "Transcript - Lighthouse Keepers of the North.md"
PAPER = "/kb/documents/Research - Moss on Roof Tiles.md"
GIVEN = {LOCKS: NOW - 0.3 * DAY, TIDES: NOW - 0.2 * DAY, OLD: NOW - 90 * DAY, PAPER: NOW - 0.1 * DAY}
ASKED = "Did you have a chance to read that podcast transcript yet by chance kaia"


@pytest.mark.parametrize("typed, folder", [
    (ASKED, "transcripts"),
    ("downloaded the transcript for you to check out if you wish", "transcripts"),
    ("kaia, thoughts on her? you have the transcript from a video about her in your data banks now", "transcripts"),
    ("have you read that article i gave you", "documents"),
    # Somebody else's, a remark, one linked in the message, a pasted page.
    ("i think the transcript was a system error, i was trouble shooting it", ""),
    ("someone is vandalizing the lighthouse article on wiki", ""),
    ("did you read this article https://a.example/x", ""),
    ("did you sleep well", ""),
    ("did you read that transcript " + "and then " * 40, ""),
])
def test_only_a_document_she_was_given_is_looked_for(typed, folder):
    assert md.kind_asked_for(typed) == folder


def test_what_the_room_spoke_of_comes_before_the_newest():
    said = ["Robin: listened to a talk on lockpicking with ada pell", "it starts slow"]
    assert md.find(ASKED, said, GIVEN, NOW).path == LOCKS


def test_its_own_words_name_one_of_any_age():
    asked = "did you read that transcript about the lighthouse keepers"
    assert md.find(asked, ["the tides are late today"], GIVEN, NOW).path == OLD


EPISODES = {f"{KB}Transcript - Harbour Radio Episode {n}.md": NOW - age * DAY for n, age in ((12, 60), (13, 50))}


@pytest.mark.parametrize("typed", [
    "did you read the lighthouse podcast?", "have you read that transcript about lighthouses in the north",
    "did you listen to that long lighthouse keepers episode yet", "you have the transcript on the keepers now, thoughts?"])
def test_one_word_that_names_an_old_one_is_enough(typed):
    # The tides came in this morning; the room even talks of them.
    assert md.find(typed, ["why the tides are late, what a title"], {**GIVEN, **EPISODES}, NOW).path == OLD


def test_one_that_names_none_she_has_is_not_the_newest():
    meant = md.find("did you read the gardening podcast?", ["the tides are late, why"], GIVEN, NOW)
    assert not meant.path and not meant.among and md.note(meant) == ""


def test_two_of_one_name_are_told_apart_by_number_or_she_asks():
    given = {**GIVEN, **EPISODES}
    assert set(md.find("did you read the harbour radio podcast", [], given, NOW).among) == set(EPISODES)
    assert "Episode 13" in md.find("did you read that podcast about harbour radio 13", [], given, NOW).path


@pytest.mark.parametrize("typed", [
    "did you read that long podcast transcript yet", "have you finished the latest transcript",
    "you have the transcript from a video about her in your data banks now", "did you read the transcript i gave you yesterday"])
def test_a_word_said_of_any_document_names_none(typed):
    assert md.find(typed, [], {TIDES: NOW - DAY, OLD: NOW - 90 * DAY}, NOW).path == TIDES


def test_two_given_together_are_both_named_and_neither_is_opened():
    meant = md.find(ASKED, ["the power dips are gone"], GIVEN, NOW)
    assert not meant.path and set(meant.among) == {LOCKS, TIDES}
    note = md.note(meant)
    assert "Why the Tides Are Late" in note and "Lockpicking_101" in note and "you have read it" not in note


def test_she_is_told_when_it_was_given_and_that_she_has_read_it():
    note = md.note(md.find(ASKED, [], {TIDES: NOW - DAY}, NOW))
    assert "the transcript they mean is \"Why the Tides Are Late\"" in note
    assert "given to you yesterday" in note and "you have read it" in note
    # A file's name alone: which one is known, when it came is not.
    note = md.note(md.Meant(PAPER))
    assert "the document they mean is \"Moss on Roof Tiles\"" in note and "given to you" not in note


def test_the_newest_alone_is_the_one_and_an_old_one_is_not():
    assert md.find(ASKED, [], {TIDES: NOW - DAY, OLD: NOW - 90 * DAY, PAPER: NOW}, NOW).path == TIDES
    assert md.find(ASKED, [], {OLD: NOW - 90 * DAY}, NOW) == md.Meant()
    assert md.note(md.Meant()) == ""


def _node(path, method="summarization", kind="knowledge"):
    return {"content": "x", "metadata": {"file_path": path, "retrieval_method": method, "source_type": kind}}


def test_she_is_told_she_has_it_only_when_its_text_came():
    meant = md.Meant(TIDES)
    assert md.in_hand(meant, ASKED, [_node(TIDES)]) == meant
    assert md.in_hand(meant, ASKED, [_node(LOCKS), _node(TIDES, "hybrid")]) == md.Meant()
    assert md.in_hand(None, ASKED, [_node(TIDES)]) == md.Meant()


@pytest.mark.parametrize("typed, told", [
    ("Transcript - Why the Tides Are Late.md", True),
    ("Kaia, thoughts on Transcript - Why the Tides Are Late.md?", True),
    ("summarize Transcript - Why the Tides Are Late.md", False),
    ("the tides are late", False)])
def test_a_files_name_alone_means_that_file(typed, told):
    assert (md.in_hand(None, typed, [_node(TIDES)]).path == TIDES) is told
    assert md.in_hand(None, typed, [_node("tides.md", kind="missing_document")]) == md.Meant()


def test_the_document_is_read_whole_and_nothing_is_searched_for(tmp_path, monkeypatch):
    path = str(tmp_path / "Transcript - Why the Tides Are Late.md")
    q = rq.RAGQueryMixin.__new__(rq.RAGQueryMixin)
    q.indices, q.indexed_files, q.knowledge_base_dir = {"knowledge": object()}, {path: {}}, str(tmp_path)
    q._get_channel_key = lambda: None
    asked = {}

    def nodes(words, target_path=None, **k):
        asked.update(k, target=target_path)
        return [_node(target_path)]
    monkeypatch.setattr(q, "_get_summarization_nodes", nodes)
    got = asyncio.run(q.retrieve(ASKED.lower(), user_id=7, document=path))
    assert [n["metadata"]["file_path"] for n in got] == [path] and asked["target"] == path
    assert got.retrieval_confidence == 1.0


def test_a_turn_looks_the_document_up_and_asks_retrieval_for_it():
    from utils.core.message_context import MessageContext
    from utils.core.message_processor import MessageProcessor
    import time
    got = {}
    given = {TIDES: {"mtime": time.time() - 600}, OLD: {"mtime": time.time() - 90 * DAY}, "stale": None}

    class Rag:
        indexed_files = given

        async def retrieve(self, query, *a, **k):
            got.update(k)
            return []

    async def traits(user_id):
        return {}
    who = types.SimpleNamespace(display_name="Robin", name="Robin", id=7, bot=False)

    def ask(typed):
        msg = types.SimpleNamespace(author=who, content=typed, attachments=[], embeds=[], stickers=[], reference=None,
                                    channel=types.SimpleNamespace(id=1, name="den"), guild=None, platform="discord")
        ctx = MessageContext(message=msg, sanitized_content=typed, is_social=False, is_mention=True, is_dm=False, start_time=0.0)
        ctx.category, ctx.intent = "GENERAL", None
        p = MessageProcessor.__new__(MessageProcessor)
        from utils.infrastructure.system.yaml_config import config
        p.config, p.rag, p.bot = config, Rag(), None
        p.bot_state = types.SimpleNamespace(channel_memory={}, channel_memory_snapshot=lambda cid: [], relationships={})
        p.personalization_engine = types.SimpleNamespace(get_user_traits=traits)

        async def go():
            tasks, *_ = await p._setup_retrieval_tasks(ctx)
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        asyncio.run(go())
        return got["document"]
    assert ask(ASKED) == TIDES
    assert ask("the tides are late today") == ""
    assert os.path.basename(TIDES)[:10] == "Transcript"
