"""The older half of a channel's talk is condensed with everybody still in it."""
from utils.core import history_summary as hs

TURNS = [
    {"role": "system", "content": "[summary of earlier conversation: ekco asked about a bridge, and you said it was finished.]"},
    {"role": "user", "content": "Starkind: did you ever read that book?"},
    {"role": "assistant", "content": "twice. the second half is better."},
    {"role": "assistant", "content": "[i played records for an hour]", "event": True},
    {"role": "user", "content": "   "},
]


def test_every_line_says_who_and_hers_are_you():
    lines = hs.transcript(TURNS).splitlines()
    assert lines == ["(before that: ekco asked about a bridge, and you said it was finished.)",
                     "Starkind: did you ever read that book?",
                     "you: twice. the second half is better.",
                     "(you did: i played records for an hour)"]
    asked = hs.prompt(TURNS)
    assert "assistant" not in asked and "user:" not in asked and asked.endswith(lines[-1])


def test_a_long_turn_ends_at_a_whole_word():
    [line] = hs.transcript([{"role": "user", "content": "Ekco: " + "lighthouse " * 90}]).splitlines()
    assert line.endswith("lighthouse …") and len(line) <= hs.TURN_CHARS + 2


def test_the_note_is_prose_and_never_half_a_sentence():
    assert hs.clean("Here's the note:\n\n- **Ekco** asked about [the bridge].\n- You said it holds. And then the") == \
        "ekco asked about (the bridge). you said it holds."
    assert hs.clean("  ") == ""


def test_a_sentence_about_her_is_kept():
    """Her output guard drops a sentence with "kaia" for its subject; a note is full of them."""
    assert hs.clean("Kaia is putting on a quiet set tonight.") == "kaia is putting on a quiet set tonight."


def test_nobody_in_the_note_gets_a_guessed_pronoun(monkeypatch):
    from utils.core import pronouns
    monkeypatch.setattr(pronouns, "known", lambda: {})
    assert hs.speakers(TURNS) == ["Starkind"]
    assert hs.clean("Starkind asked about the book. He liked it.", hs.speakers(TURNS)) == \
        "starkind asked about the book. they liked it."
