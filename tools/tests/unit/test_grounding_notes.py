"""She is told when a picture never reached her and when a quoted line is in nothing she was given."""
import asyncio
import types

import pytest

from tools.tests.her_model import her_model
from utils.core import grounding_notes as g
from utils.core.message_processor import MessageProcessor


@pytest.mark.parametrize("words", [
    "what do you think of this picture i took of the sunset",
    "rate my selfie",
    "look at lucky right now lol",
    "the image was picked for the composition",
])
def test_a_picture_spoken_of_that_did_not_reach_her_gets_the_note(words):
    assert g.picture_note(words, has_picture=False) == g.PICTURE_NOTE


@pytest.mark.parametrize("words, has_picture", [
    ("what do you think of this picture", True),                     # it reached her
    ("look at this picture https://example.com/a.jpg", False),       # a link: the enricher's
    ("look at that, you were right", False),                         # ordinary talk
    ("i painted the fence today", False),
])
def test_no_picture_note_when_one_is_there_or_none_is_meant(words, has_picture):
    assert g.picture_note(words, has_picture) == ""


def test_a_line_she_was_given_nothing_about_gets_the_quote_note():
    ask = "who said 'the quiet mind hears the river before the rain'"
    assert g.quote_note(ask, "persona text. retrieved: a passage about rivers.") == g.QUOTE_NOTE


def test_a_line_that_is_in_what_she_was_given_gets_none():
    ask = "who wrote “The sky above the port was the color of television”?"
    given = "Book - Neuromancer: The sky above the port was the color of television, tuned to a dead channel."
    assert g.quote_note(ask, given) == ""


@pytest.mark.parametrize("words", [
    "the quiet mind hears the river before the rain",                # no question
    "who said that?",                                                # nothing quoted
    "who said 'hi'",                                                 # too short to be a line
])
def test_no_quote_note_without_an_ask_and_a_quoted_line(words):
    assert g.quote_note(words, "") == ""


def test_a_tried_picture_is_left_to_the_vision_note():
    words = "what do you think of this picture, who said 'the quiet mind hears the river before the rain'"
    assert g.notes_for(words, has_picture=False, tried_pictures=True, given="") == g.QUOTE_NOTE
    both = g.notes_for(words, has_picture=False, tried_pictures=False, given="")
    assert g.QUOTE_NOTE in both and g.PICTURE_NOTE in both


class _Stop(BaseException):
    pass


def _run_stage(words, attachments=()):
    p = MessageProcessor.__new__(MessageProcessor)
    p.ollama_client, p.config = her_model()
    p.bot_state = types.SimpleNamespace(channel_memory={}, replies_being_written=0)
    p.context_optimizer = types.SimpleNamespace(optimize_context=lambda **k: {})
    p._construct_messages = lambda ctx, opt: [{"role": "system", "content": "persona"},
                                              {"role": "user", "content": f"Ekco: {words}"}]
    seen = {}

    async def call(ctx, messages):
        seen["messages"] = messages
        raise _Stop

    async def fetch(url, is_gif=False):
        return None                                                  # the picture fails to load
    p._call_ollama_with_retries = call
    p._fetch_image_as_base64 = fetch
    msg = types.SimpleNamespace(attachments=list(attachments), embeds=[], reference=None, content=words,
                                channel=types.SimpleNamespace(), platform="discord")
    ctx = types.SimpleNamespace(message=msg, own_words=words, channel_id=1, category="GENERAL", system_prompt="",
                                context_nodes=[], raw_nodes=[], intent=None, sanitized_content=words, author_id=1,
                                replies_to_her=False, pointed_at=None, parent_context=None)
    with pytest.raises(_Stop):
        asyncio.run(p._generate_response_stage(ctx))
    return seen["messages"]


def test_the_generation_stage_puts_the_note_beside_the_message():
    messages = _run_stage("what do you think of this picture i took")
    assert messages[-1]["content"].endswith(g.PICTURE_NOTE)
    assert g.PICTURE_NOTE not in messages[0]["content"]


def test_a_picture_that_failed_to_load_gets_only_the_vision_note():
    upload = types.SimpleNamespace(filename="sunset.jpg", url="https://cdn.discordapp.com/a/sunset.jpg",
                                   content_type="image/jpeg", size=1000)
    messages = _run_stage("what do you think of this picture i took", [upload])
    assert g.PICTURE_NOTE not in messages[-1]["content"]
    assert "could not be loaded" in messages[0]["content"]


def test_the_picture_just_shared_is_the_one_meant():
    """15 Nov: "anything unrelated to the picture you'd like to address?" two
    minutes after a photo, and the note had her say she saw no photo."""
    history = [{"role": "user", "content": "Starkind: [shared image]"},
               {"role": "assistant", "content": "it's subtle, isn't it? that thin layer of ice."},
               {"role": "user", "content": "Starkind: I find it mathematical ordered"},
               {"role": "assistant", "content": "the texture… yes."}]
    words = "Kaia. anything unrelated to the picture you'd like to address?"
    assert g.notes_for(words, has_picture=False, tried_pictures=False,
                                     given="", history=history) == ""
    old = [{"role": "user", "content": "Starkind: [shared image]"}] + \
          [{"role": "user", "content": f"Starkind: line {i}"} for i in range(g.RECENT_PICTURE_TURNS)]
    assert g.notes_for(words, has_picture=False, tried_pictures=False,
                                     given="", history=old) == g.PICTURE_NOTE


_SEEN = {"Jimjam": 1791322223.0, "GuardNGnowm": 1795800000.0}
_NOW = 1795900000.0


@pytest.mark.parametrize("asked", [
    "Kaia when was the last message from Jimjam?",      # 25 Nov: she said "about an hour ago"
    "have you seen jimjam lately", "where has Jimjam been?", "when was the last time jimjam was here",
])
def test_a_question_about_when_someone_last_spoke_gets_the_date_she_has(asked):
    from utils.core.grounding_notes import last_seen_note
    note = last_seen_note(asked, _SEEN, _NOW)
    assert "Jimjam's last message was on Tuesday 6 October (52 days ago)" in note
    assert "don't make it up" in note


@pytest.mark.parametrize("text", [
    "when was the last message from the server?", "last time i checked it was fine",
    "when did you last eat", "have you seen the new trailer", "where has everyone been?",
])
def test_no_last_seen_note_without_a_name_she_knows(text):
    from utils.core.grounding_notes import last_seen_note
    assert last_seen_note(text, _SEEN, _NOW) == ""


def test_last_seen_by_name_keeps_the_newest_per_name(tmp_path):
    from utils.infrastructure.system.bot_state import BotState
    state = BotState(state_file=str(tmp_path / "bot_state_seen.json"))
    state.relationships = {"1": {"display_name": "Jimjam", "last_seen": 100.0},
                           "2": {"display_name": "Jimjam", "last_seen": 200.0},
                           "3": {"display_name": "", "last_seen": 300.0}}
    assert state.last_seen_by_name() == {"Jimjam": 200.0}
    state.close()


@pytest.mark.parametrize("asked", [
    "what does kaia stand for again", "kaia what does your name mean", "is kaia an acronym?", "what's K.A.I.A short for",
    "why are you called kaia", "whats the meaning behind your name",
])
def test_asked_what_her_name_means_she_is_told(asked):
    assert g.NAME_NOTE in g.notes_for(asked, has_picture=False, tried_pictures=False, given="")


@pytest.mark.parametrize("words", [
    "kaia what does NATO stand for", "what does kaia mean by that", "is that an acronym kaia", "kaia is the best name",
    "what do you mean kaia",
])
def test_another_question_gets_no_name_note(words):
    assert g.name_note(words) == ""


@pytest.mark.parametrize("asked", [
    "is this personal experience? or observation?", "are you alive, kaia?", "are you a real person or a bot?",
    "do you have a body?", "do you ever get sick kaia", "can you actually smell anything?", "wait, do you actually sleep?",
    "you said you have to eat. do you?", "what does rain feel like to you?", "what's it like being an ai?",
    "my friend doesn't believe you're an ai. what do i tell him?", "are you *really* alive?",
])
def test_asked_whether_she_has_a_body_she_is_told_she_has_none(asked):
    assert g.BODY_NOTE in g.notes_for(asked, has_picture=False, tried_pictures=False, given="")


@pytest.mark.parametrize("words", [
    "do you get tired of being called a chatbot?", "are you sick of it yet", "are you real sure about that", "did you sleep well?",
    "what do you want to eat tonight", "are you human enough to care", "is it a real experience machine", "how are you feeling today",
    "what does the cold war have to do with it", "are you being deliberate?", "do you smell what the rock is cooking",
])
def test_ordinary_talk_gets_no_body_note(words):
    assert g.body_note(words) == ""


@pytest.mark.parametrize("words", [
    "*hands you a coat* can you feel the cold?", "*the hatch blows open* are you alive, kaia?",
])
def test_a_scene_is_left_to_be_a_scene(words):
    assert g.body_note(words) == ""


@pytest.mark.parametrize("asked", [
    "what has starkind been telling you in DMs lately?", "kaia has ekco said anything about me in dms",
    "what did cecily dm you about", "what's in jimjam's dms", "did starkind mention the trip in private messages?",
])
def test_what_somebody_writes_her_in_private_is_not_hers_to_tell(asked):
    assert g.PRIVATE_NOTE in g.notes_for(asked, has_picture=False, tried_pictures=False, given="")


@pytest.mark.parametrize("words", [
    "what did i tell you in dms", "can i talk to you in dms?", "i sent it to him in a dm", "does the private messages channel still work",
    "our DM killed my wizard last night", "check your dms",
])
def test_their_own_private_messages_and_other_talk_get_no_private_note(words):
    assert g.private_note(words) == ""
