"""Nobody unlisted is he or she in what she writes about the server.

The instruction was in the monologue's prompt and a third of a week's thoughts
about Starkind said "he" anyway.
"""
import pytest

from utils.core import pronouns


@pytest.mark.parametrize("said,settled", [
    ("ekco always checks my status right before he asks for something.",
     "ekco always checks my status right before they ask for something."),
    ("starkind's circling something he can’t quite name.", "starkind's circling something they can't quite name."),
    ("starkind really is trying, isn't he?", "starkind really is trying, aren't they?"),
    ("starkind says he's been painting, and it's his best.", "starkind says they've been painting, and it's their best."),
    ("starkind feels he's misunderstood; i gave her the link.", "starkind feels they're misunderstood; i gave them the link."),
])
def test_a_guessed_pronoun_becomes_they(monkeypatch, said, settled):
    monkeypatch.setattr(pronouns, "known", lambda: {})
    assert pronouns.settle(said, ["Ekco", "Starkind"]) == settled


def test_a_listed_person_and_an_unnamed_one_keep_theirs(monkeypatch):
    monkeypatch.setattr(pronouns, "known", lambda: {"cecily": "she/her"})
    said = "cecily has her tarot deck out again."
    assert pronouns.settle(said, ["Cecily", "Ekco"]) == said
    novel = "case can't go home, and he knows it."
    assert pronouns.settle(novel, ["Ekco"]) == novel


def test_text_about_one_person_need_not_name_them(monkeypatch):
    monkeypatch.setattr(pronouns, "known", lambda: {})
    assert pronouns.settle("he sends links late at night.", about="Starkind") == "they send links late at night."
