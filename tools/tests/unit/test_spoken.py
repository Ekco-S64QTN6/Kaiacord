"""What somebody said, as against what they pasted."""
import pytest

from utils.core.spoken import spoken


@pytest.mark.parametrize("said,words", [
    ("i finally got the shelf up,\nand it is level", "i finally got the shelf up, and it is level"),
    ("this one https://example.com/a?b=1 made me laugh for ten minutes", "this one made me laugh for ten minutes"),
    ("> somebody else's line\nyeah that is me every morning", "yeah that is me every morning"),
    ("ran it again\n```\nTraceback: boom\n```\nand it still falls over", "ran it again and it still falls over"),
])
def test_their_words_without_what_came_along(said, words):
    assert spoken(said) == words


@pytest.mark.parametrize("pasted", [
    "word " * 91,
    "run 1: 412 ms, run 2: 398 ms, run 3: 405 ms, mean 405 ms over 3 runs",
    "https://example.com/only-a-link",
    "```\nonly code\n```",
    "",
])
def test_a_paste_is_nothing_they_said(pasted):
    assert spoken(pasted) == ""
