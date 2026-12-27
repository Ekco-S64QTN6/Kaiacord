"""Whose log a folder is (rag_utils.log_owner), the same for every reader of it."""
import pytest

from utils.core import kaia_day
from utils.core.kaia_rag_query import RAGQueryMixin
from utils.core.message_processor import without_peoples_words
from utils.core.rag_utils import LINKED_ACCOUNTS, log_owner, owner_of_path


@pytest.mark.parametrize("folder, owner", [
    ("Tenno_Henka_177011971818782721", ("177011971818782721", "Tenno_Henka")),
    ("social_twitch_some_login__", ("social_twitch_some_login__", "some_login__")),
    ("social_twitch_cara", ("social_twitch_cara", "cara")),
    ("social_bluesky_cara", ("social_bluesky_cara", "cara")),
    ("social_bluesky_cara.example.social", ("social_bluesky_cara.example.social", "cara.example.social")),
    ("README", ("", "README")),
])
def test_an_owner_is_the_whole_account(folder, owner):
    assert log_owner(folder) == owner
    assert owner_of_path(f"/kb/user_logs/{folder}/interactions_20261201.md") == owner[0]


def test_each_account_reads_its_own_log_and_nobody_elses():
    may = lambda folder, uid: RAGQueryMixin._summary_path_allowed(
        f"knowledge_base/user_logs/{folder}/interactions_20261201.md", True, RAGQueryMixin._resolve_identity_mappings(None, uid))
    folders = ["social_twitch_cara", "social_bluesky_cara", "social_twitch_cara__", "Cara_177011971818782721"]
    for folder in folders:
        assert [may(other, log_owner(folder)[0]) for other in folders] == [other == folder for other in folders]


def test_a_linked_account_reads_where_it_is_written():
    account, uid = next(iter(LINKED_ACCOUNTS.items()))
    assert RAGQueryMixin._resolve_identity_mappings(None, account) == {account, uid}


def test_a_dream_of_a_stranger_names_the_place_and_nobody():
    assert kaia_day.source_title("user_logs/social_twitch_some_login/interactions_20261223.md") == ("a conversation on Twitch", ())


@pytest.mark.parametrize("path, text, kept", [
    ("kaia_dreams/interactions/dream_1.md", "a clean reflection, its header in another chunk", False),
    ("kaia_dreams/consolidated/people/Cara.md", "a clean reflection", False),
    ("kaia_dreams/other/dream_1.md", "> [2026-12-01 10:00:00] Cara: hi", False),
    ("kaia_dreams/other/dream_1.md", "Source: user_logs/Cara_1/interactions_20261201.md", False),
    ("kaia_notes/a_note.md", "### What was shared", False),
    ("kaia_dreams/books/dream_1.md", "the prologue kept returning to the harbour", True),
    ("books/Book - X by Y.md", "[1999] a year in brackets", True),
])
def test_a_post_of_her_own_reads_nothing_made_from_talk(path, text, kept):
    node = {"content": text, "metadata": {"file_path": f"knowledge_base/{path}", "source_type": "dream"}}
    assert bool(list(without_peoples_words([node]))) is kept
