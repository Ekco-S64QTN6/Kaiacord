"""A turn is read for how much it asks of her, from the speaker's own words."""
import pytest

from utils.core import turn_shape


@pytest.mark.parametrize("text", [
    "thanks", "lol", "status kaia", "it's a waiting room in a children's hospital",
    "I dare say they will perhaps find a bit here and a word there.",
])
def test_a_passing_remark_is_an_aside(text):
    assert turn_shape.kind_of(text) == "aside"
    assert "a line or two" in turn_shape.note_for(text)


@pytest.mark.parametrize("text", [
    "how are you kaia?", "Kaia, how's it going?", "hey what's up?", "you okay kaia?",
    "how have you been?", "how's your night?",
])
def test_a_check_in_is_a_passing_remark_even_as_a_question(text):
    """"how are you kaia?" drew 407 words as a question (25 Nov)."""
    assert turn_shape.kind_of(text) == "aside"
    assert "a line or two" in turn_shape.note_for(text)


@pytest.mark.parametrize("text", [
    "kaia what day is it", "is there anything to output?", "who wrote neuromancer?",
    "how are you feeling about the dream you had?", "what's up with the scanner?",
])
def test_a_short_question_is_recognised_and_left_alone(text):
    assert turn_shape.kind_of(text) == "question"
    assert turn_shape.note_for(text) == ""       # the note cost her voice on questions


@pytest.mark.parametrize("text", [
    "kaia whats \"low-end lighting\"", "Kaia why do cats like boxes so much",
    "whats your favorite human characteristic you possess", "kaia why so many nazi in washington state",
    "Kaia how many D's are in \"your mom\"", "kaia how much potable water does your model consume daily",
])
def test_a_question_typed_without_its_question_mark_is_still_a_question(text):
    """Each was typed to her, without a "?", and read as a passing remark."""
    assert turn_shape.kind_of(text) == "question"
    assert turn_shape.note_for(text) == ""


@pytest.mark.parametrize("text", [
    "How's Pixel and the fish tank", "how's it going today Kaia", "How's everything else",
    "how goes it kaia, long time no talk",
])
def test_a_check_in_that_opens_with_how_stays_a_passing_remark(text):
    assert turn_shape.kind_of(text) == "aside"
    assert "a line or two" in turn_shape.note_for(text)


@pytest.mark.parametrize("text", [
    "open direction", "kaia you may continue, stop, or we can choose something else",
    "Kaia. \"What is it like?\"", "what do you think of this?", "tell me about the boat",
    "lets discuss my motivation Kaia. I'm open to that.", "explain", "Please continue with the appraisals",
    "why do you keep the tank?",
])
def test_an_invitation_sets_no_limit(text):
    """A scene's "continue" and a request for her view offer room; nothing here shortens them."""
    assert turn_shape.kind_of(text) == "invitation"
    assert turn_shape.note_for(text) == ""


def test_someone_who_wrote_at_length_set_the_scale_themselves():
    text = " ".join(["word"] * 45)
    assert turn_shape.kind_of(text) == "long"
    assert turn_shape.note_for(text) == ""


def test_a_longer_statement_or_question_gets_no_note():
    statement = "i put psychology firmly in the soft sciences because it rests on subjective models, not measurement"
    assert turn_shape.kind_of(statement) == "statement"
    assert turn_shape.note_for(statement) == ""


def test_a_link_and_her_name_are_not_words_typed():
    assert turn_shape.typed_words("Kaia https://x.com/some/long/path <@123>") == []
    assert turn_shape.typed_words("here kaia") == ["here"]
    assert turn_shape.kind_of("kaia") == "empty"
    assert turn_shape.note_for("kaia") == ""             # a bare name has its own handling


def test_something_shared_gets_no_note():
    assert turn_shape.note_for("here's the main feed https://x.com/a", shared=True) == ""
    assert turn_shape.note_for("", shared=True) == ""


def test_the_notes_carry_no_example_reply_and_no_dash():
    """A prompt's example is the output, and the persona forbids the em dash."""
    for note in (turn_shape.note_for("thanks"),):
        assert "—" not in note and "'" not in note.replace("they're", "").replace("doesn't", "")
        assert "e.g." not in note and "like:" not in note


def test_the_note_sits_beside_the_message_not_in_the_system_prompt(build_messages):
    turn = build_messages
    messages = turn("thanks")
    assert "a line or two" in messages[-1]["content"]
    assert "a line or two" not in messages[0]["content"]
    assert "a line or two" not in turn("tell me about the boat")[-1]["content"]


@pytest.mark.parametrize("text, asks", [
    ("kaia name 3 tool songs", True),
    ("list documents in knowledge base blogs", True),
    ("rank all the users by how late they stay up", True),
    ("ok give me a good sandwich", True),
    ("rate limited again, great", False),
    ("list price on that thing is insane", False),
    ("name checks out", False),
    ("creating a mess in here", False),
])
def test_a_short_request_is_not_told_to_stop_after_a_line(text, asks):
    assert bool(turn_shape.note_for(text)) is not asks
