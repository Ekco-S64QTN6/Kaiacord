"""What she writes to herself is read back into prompts, so cleaning it must not
break it: an ellipsis or a dash is a pause inside a sentence."""
import pytest

from utils.core import self_model
from utils.core.written_style import sanitize_repetitive_starts, sanitize_style_artifacts


@pytest.mark.parametrize("raw, expected", [
    ("he seems interested in what i'm doing, which is… odd, these days.",
     "he seems interested in what i'm doing, which is odd, these days."),
    ("starkind is... starkind. a constant presence.", "starkind is starkind. a constant presence."),
    ("what frustrates me is the sense of… disconnect.", "what frustrates me is the sense of disconnect."),
    ("It all feels… accelerated somehow.", "It all feels accelerated somehow."),
    ("a constant—and necessary — check", "a constant, and necessary, check"),
    ("the *shape* of it, **not** the size", "the shape of it, **not** the size"),
    ("version 3.5 of kaia.py, in the .env file", "version 3.5 of kaia.py, in the .env file"),
    ("", ""),
])
def test_a_pause_is_not_a_full_stop(raw, expected):
    assert sanitize_style_artifacts(raw) == expected


def test_paragraphs_survive():
    assert sanitize_style_artifacts("one line.\n\n\n\nanother  line.  \nthird.") == "one line.\n\nanother line.\nthird."


def test_repeated_openings_are_thinned_without_doubling_the_stops():
    text = "it's quiet tonight. it's raining again. it's late, too.\n\nit's fine. nothing else."
    out = sanitize_repetitive_starts(text)
    assert out == "it's quiet tonight. it's raining again. it's late, too.\n\nit's fine. nothing else."
    text = "i keep reading. i keep looking at it. i keep asking.\n\ni keep the lights off. nothing else."
    out = sanitize_repetitive_starts(text)
    assert out == "i keep reading. looking at it. asking.\n\nthe lights off. nothing else."
    assert ".." not in out
    plain = "one thing. two things. three more. four."
    assert sanitize_repetitive_starts(plain) == plain


def test_a_dream_file_gives_her_reflection_not_what_she_read():
    raw = ("---\nsummary: yaml\n---\n\n# Dream Reflection: x\n\n## Original Fragment\n> someone else's text\n\n"
           "## Kaia's Reflection\nthe part that's hers.\n")
    assert self_model.reflection_of(raw) == "the part that's hers."


def test_the_self_model_prompt_and_draft(tmp_path):
    dreams = tmp_path / "other"
    dreams.mkdir()
    (dreams / "dream_1.md").write_text("---\na: b\n---\n## Original Fragment\n> theirs\n\n## Kaia's Reflection\nmine.\n")
    found = self_model.gather_dreams(tmp_path)
    assert "mine." in found and "theirs" not in found and "a: b" not in found
    prompt = self_model.build_prompt("PERSONA", "", found, "the effort feels… disproportionate")
    assert prompt.startswith("PERSONA") and "[no recent logs found]" in prompt
    assert "the effort feels disproportionate" in prompt
    assert self_model.clean("it all feels… malleable.\n\nstill, 3.5 hours.") == "it all feels malleable. still, 3.5 hours."


@pytest.mark.parametrize("text,cut", [
    ("maybe it's just a reminder that connection co", True),
    ("a low-level hum of awareness that t", True),
    ("we stayed up", False), ("it runs on my pc", False), ("that was nice of ed.", False), ("so i let it be", False)])
def test_a_word_cut_short_is_a_sentence_broken_off(text, cut):
    from utils.core.written_style import breaks_off
    assert breaks_off(text) is cut


def test_her_page_about_herself_ends_on_a_whole_sentence_and_guesses_nobody(monkeypatch):
    from utils.core import pronouns
    monkeypatch.setattr(pronouns, "known", lambda: {"tenno henka": "he/him"})
    monkeypatch.setattr(pronouns, "people_here", lambda: ["Tenno Henka", "Starkind"])
    assert self_model.clean("i listen when tenno sings; she means it. starkind paints, and he shows me. lately i") == \
        "i listen when tenno sings; he means it. starkind paints, and they show me."
    assert self_model.clean("no end to this one") == "no end to this one"
