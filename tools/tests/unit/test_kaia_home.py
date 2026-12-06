"""Her home kept straight: the standing facts, beside a message that mentions them."""
import os

import pytest

from utils.core import kaia_home
from utils.core.kaia_rag_indexer import RAGIndexerMixin

SHEET = """# Kaia's home

Intro text with no section is ignored. words: tank

## the tank
words: tank, fish tank, aquarium, which fish
unless: think tank, gas tank
- a 20-gallon planted tank, fine sand on the bottom.
- no fish yet.

## Pixel
words: pixel
unless: pixel art
- Pixel is a robotic cat.

## nothing to say
words: shelf

## no words
- a fact nobody can bring up.
"""


@pytest.fixture
def secs():
    return kaia_home.parse(SHEET)


def test_a_section_needs_words_and_facts(secs):
    assert [(s.name, s.facts) for s in secs] == [
        ("the tank", ("a 20-gallon planted tank, fine sand on the bottom.", "no fish yet.")),
        ("Pixel", ("Pixel is a robotic cat.",)),
    ]


@pytest.mark.parametrize("words, names", [
    ("How's pixel and the fish tank", ["the tank", "Pixel"]),       # the sheet's order, not the message's
    ("Kaia, did pixel's battery die?", ["Pixel"]),                  # a possessive is still him
    ("have you decided which   fish yet", ["the tank"]),            # spacing inside a phrase
    ("PIXEL!", ["Pixel"]),
    ("nice pixel art", []),
    ("look at all those pixels", []),
    ("got a think tank job lol", []),
    ("tanks for the help", []),
    ("my gas tank is empty but how's the aquarium", ["the tank"]),  # an unless masks only its own words
    ("", []),
    (None, []),
])
def test_only_what_the_message_mentions(secs, words, names):
    assert [s.name for s in kaia_home.mentioned(words, secs)] == names


def test_the_note_carries_only_the_sections_mentioned(secs):
    note = kaia_home.home_note("how's pixel", secs)
    assert note.startswith(kaia_home.FRAME) and note.endswith("]")
    assert "Pixel: Pixel is a robotic cat." in note and "tank" not in note
    assert kaia_home.home_note("what are you reading", secs) == ""


def test_the_sheet_is_reread_when_it_changes(tmp_path):
    path = tmp_path / "home.md"
    path.write_text("## Pixel\nwords: pixel\n- one.\n", encoding="utf-8")
    assert kaia_home.sections(path)[0].facts == ("one.",)
    path.write_text("## Pixel\nwords: pixel\n- one.\n- two.\n", encoding="utf-8")
    os.utime(path, ns=(1, 2_000_000_000))
    assert kaia_home.sections(path)[0].facts == ("one.", "two.")
    path.unlink()
    assert kaia_home.sections(path) == []


def test_the_real_sheet_keeps_the_settled_facts():
    secs = kaia_home.sections()
    note = kaia_home.home_note("how's pixel and the fish tank, and the neon sign outside", secs)
    assert {"the tank", "Pixel", "the neon sign"} <= {s.name for s in kaia_home.mentioned(
        "how's pixel and the fish tank, and the neon sign outside", secs)}
    assert "no fish have ever been in it" in note and "sand" in note and "robotic cat" in note
    assert [s.name for s in secs][-1] == "the bar"          # the last section is kept too
    assert "—" not in note                                  # notes are not undashed


def test_it_reaches_the_turn_notes_and_never_the_index():
    from utils.core import grounding_notes
    notes = grounding_notes.notes_for("is your tank sand or gravel?", has_picture=False,
                                      tried_pictures=True, given="")
    assert kaia_home.FRAME in notes
    assert RAGIndexerMixin._is_excluded_path(str(kaia_home.HOME))
    assert not RAGIndexerMixin._is_excluded_path(str(kaia_home.HOME.parent / "documents" / "kaia_home.md"))
