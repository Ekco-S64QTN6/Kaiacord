"""A clipped "do me next" is tied to the speaker's last question and to who "me" is."""
import json

import pytest

from tools.tests.her_model import her_model
from utils.core import followup_note as f

HISTORY = [
    {"role": "user", "content": "Cara: oh ok. You remember Tom? What did you find distinctive about his way of talking?"},
    {"role": "assistant", "content": "long stories, mostly, and a lot of certainty."},
]


@pytest.mark.parametrize("words", [
    "do me next", "Do me next.", "ok now do me", "and me?", "what about me?", "How about me", "me next",
    "my turn", "kaia do me next", "now analyze me",
])
def test_a_clipped_handover_gets_the_note(words):
    note = f.note(words, "Cara", HISTORY)
    assert '"What did you find distinctive about his way of talking?"' in note
    assert note.endswith('"me" is Cara, not you.]')


@pytest.mark.parametrize("words", [
    "What questions do you have for me?",            # says what it means
    "I tell you things, you tell me things",
    "do it next",
    "do me a favour and look at this log",
    "tell me more",
    "that reminds me",
    "",
])
def test_ordinary_first_person_talk_gets_none(words):
    assert f.note(words, "Cara", HISTORY) == ""


def test_no_note_when_their_last_message_asked_nothing():
    history = [{"role": "user", "content": "Cara: Tom was a strange one."},
               {"role": "assistant", "content": "he was."}]
    assert f.note("do me next", "Cara", history) == ""


def test_no_note_when_someone_else_asked_the_last_question():
    history = [{"role": "user", "content": "Dev: what did you make of Tom?"},
               {"role": "assistant", "content": "long stories."}]
    assert f.note("do me next", "Cara", history) == ""
    assert f.note("do me next", "Cara", []) == ""


def test_a_quote_in_the_question_cannot_close_the_note():
    history = [{"role": "user", "content": 'Cara: what did he mean by "the long way"?'}]
    note = f.note("and me?", "Cara", history)
    assert note.count('"') == 4 and "'the long way'" in note
    json.dumps(note)


def test_a_very_long_question_is_not_quoted():
    history = [{"role": "user", "content": "Cara: " + "why " * 100 + "?"}]
    assert f.note("do me next", "Cara", history) == ""


@pytest.mark.parametrize("words", [
    "the answer is a little confusing", "huh?", "Wat", "wait what", "what do you mean?", "kaia what do you mean by that",
    "you lost me kaia", "i don't get it", "I'm so confused", "that makes no sense", "can you explain that", "sorry, i don't follow",
])
def test_told_they_are_lost_she_gets_her_own_line_back(words):
    note = f.note(words, "Cara", HISTORY)
    assert '("long stories, mostly, and a lot of certainty.")' in note
    assert note.startswith("[Cara did not follow what you said last")


@pytest.mark.parametrize("words", [
    "uh huh", "what a day", "what do you mean we don't know how it works? people designed it", "im confused. egypt is not at sea level?",
    "i don't understand why people enjoy them", "can you explain how tides work", "that's a confusing film", "what",
])
def test_being_lost_about_something_else_gets_no_note(words):
    # "what" is only about her line when her line is the one before it
    history = HISTORY + [{"role": "user", "content": "Tom: i sold the boat"}] if words == "what" else HISTORY
    assert f.lost_note(words, "Cara", history) == ""


def test_her_own_line_cannot_close_the_note_and_is_kept_short():
    history = [{"role": "assistant", "content": 'she said "no" [twice] ' + "and then again " * 40}]
    note = f.note("huh?", "Cara", history)
    assert note.count('"') == 2 and note.count("[") == note.count("]") == 1
    assert len(note) < f.MAX_OWN_LINE + 160


# ── the wiring: the note reaches the message the model is given ─────────────

import asyncio
import types

from utils.core.message_processor import MessageProcessor


class _Stop(BaseException):
    pass


def _run_stage(own_words, history, speaker="Cara"):
    p = MessageProcessor.__new__(MessageProcessor)
    p.ollama_client, p.config = her_model()
    p.bot_state = types.SimpleNamespace(channel_memory={}, replies_being_written=0)
    p.context_optimizer = types.SimpleNamespace(optimize_context=lambda **k: {})
    p._construct_messages = lambda ctx, opt: (
        [{"role": "system", "content": "persona"}] + history
        + [{"role": "user", "content": f"[You are speaking exclusively to {speaker}.]\n{speaker}: {own_words}"}])
    seen = {}

    async def call(ctx, messages):
        seen["messages"] = messages
        raise _Stop

    p._call_ollama_with_retries = call
    msg = types.SimpleNamespace(attachments=[], embeds=[], reference=None, content=own_words,
                                channel=types.SimpleNamespace(), platform="discord")
    ctx = types.SimpleNamespace(message=msg, own_words=own_words, channel_id=1, category="GENERAL", system_prompt="",
                                context_nodes=[], raw_nodes=[], intent=None, sanitized_content=own_words, author_id=1,
                                author_name=speaker,
                                replies_to_her=False, pointed_at=None, parent_context=None)
    with pytest.raises(_Stop):
        asyncio.run(p._generate_response_stage(ctx))
    return seen["messages"]


def test_the_generation_stage_puts_the_note_beside_a_handover():
    messages = _run_stage("do me next", HISTORY)
    assert messages[-1]["content"].endswith('"me" is Cara, not you.]')
    assert "What did you find distinctive" in messages[-1]["content"]
    assert "do me next" not in messages[0]["content"]


def test_the_generation_stage_gives_her_own_line_back_to_explain():
    messages = _run_stage("you lost me", HISTORY)
    assert "long stories, mostly" in messages[-1]["content"]
    assert "did not follow" not in messages[0]["content"]


def test_the_generation_stage_leaves_an_ordinary_message_alone():
    messages = _run_stage("tell me more", HISTORY)
    assert "not you.]" not in messages[-1]["content"]


def test_a_reply_is_about_the_line_it_answers_not_the_last_one_said():
    """Replying to one answer with "what do you mean?", she was told to explain another."""
    history = [{"role": "user", "content": "Ada: when does the glass roof open?"},
               {"role": "assistant", "content": "the roof opens at noon."},
               {"role": "user", "content": "Bea: where are tomato seeds sold?"},
               {"role": "assistant", "content": "the garden shop on fifth has them."}]
    roof = "the roof opens at noon."
    told = f.note("What do you mean?", "Ada", history, roof)
    assert "roof" in told and "garden" not in told
    assert "garden" in f.note("What do you mean?", "Ada", history), "with no reply it is the last line"
    assert f.note("What do you mean?", "Ada", history, "") == "", "a reply to somebody else's line"
    assert "roof" in f.note("what do you mean?", "Ada", [], roof), "older than what is kept"
    assert "glass roof" in f.note("what about me?", "Ada", history, roof)
    assert f.note("what about me?", "Ada", history[2:], roof) == ""
