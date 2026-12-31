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


HERE = ["Ekco", "Starkind", "Tenno Henka"]


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(pronouns, "known", lambda: {"tenno henka": "he/him"})


def test_somebody_listed_by_a_whole_name_is_known_by_the_first(listed):
    assert pronouns.of("Tenno") == pronouns.of("tenno henka") == "he/him"
    assert pronouns.of("Ten") is None


@pytest.mark.parametrize("said,right", [
    ("tenno sang all of it, didn't she? her voice held.", "tenno sang all of it, didn't he? his voice held."),
    ("tenno sent it to her brother.", "tenno sent it to her brother."),                    # hers may be somebody else's
    ("tenno said he was tired, and she laughed.", "tenno said he was tired, and she laughed."),   # two people
    ("tenno and starkind were on, and she left early.", "tenno and starkind were on, and she left early."),
    ("the queen was late. she always is.", "the queen was late. she always is."),
    ("starkind says he's fine.", "starkind says they're fine."),
])
def test_a_reply_about_one_member_uses_what_they_go_by(listed, said, right):
    assert pronouns.correct(said, HERE, "Ekco", "what happened last night?") == right


def test_the_question_can_be_what_names_them(listed):
    assert pronouns.correct("she's asleep, i think.", HERE, "Ekco", "where's tenno?") == "he's asleep, i think."
    assert pronouns.correct("she's asleep, i think.", HERE, "Ekco", "where's tenno's cat?") == "she's asleep, i think."
    assert pronouns.correct("he's asleep, i think.", HERE, "Ekco", "where's starkind? is he up?") == "he's asleep, i think."


def test_what_stands_before_the_name_is_about_somebody_else(listed):
    said = "molly kept her blades. tenno liked her best line."
    assert pronouns.correct(said, HERE, "Ekco", "").startswith("molly kept her blades.")


def test_a_page_about_several_people_gives_each_their_own(listed):
    page = "tenno sings, and she means it. she never boasts. starkind paints; he sends the photos late."
    assert pronouns.settle_prose(page, HERE) == \
        "tenno sings, and he means it. he never boasts. starkind paints; they send the photos late."


def test_the_people_here_are_not_the_ones_from_a_feed(monkeypatch):
    from utils.infrastructure.system import bot_state as bs
    monkeypatch.setattr(bs.bot_state, "relationships", {
        "1": {"display_name": "Ekco"}, "social_x": {"display_name": "Stranger"}, "2": {}})
    assert pronouns.people_here() == ["Ekco"]
