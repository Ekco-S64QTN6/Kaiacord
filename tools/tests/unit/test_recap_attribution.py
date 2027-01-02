"""Who said what in a recap.

The operator ran the verbose status recap and it credited a link to the wrong
person: Starkind posted a fractal URL and wrote "forwarding the url to @Ekco he
likes fractals", and the recap reported that Ekco had shared it.

Nothing was hallucinated. The chunk reached the prompt with no speaker on it, so
the only name in the text won.
"""
import pytest

from utils.core.context_optimizer import ContextOptimizer
from utils.core.rag_utils import speaker_from_log_path


STARKIND_LOG = ("knowledge_base/user_logs/Starkind_519557167779676160/"
                "interactions_20260912.md")


# ── The speaker is the directory, never the filename ──────────────────

@pytest.mark.parametrize("path,expected", [
    (STARKIND_LOG, "Starkind"),
    ("knowledge_base/user_logs/Tenno_Henka_919782120308752425/interactions_202608_archive.md",
     "Tenno Henka"),
    ("./knowledge_base/user_logs/Ekco_177011971818782721/user_profile.md", "Ekco"),
    ("knowledge_base/books/dune.md", ""),
    ("", ""),
])
def test_the_owning_folder_identifies_the_speaker(path, expected):
    """Every user's daily file is named `interactions_<date>.md`, so a basename
    is not an identity — the recap labelled its nodes with one and they arrived
    indistinguishable."""
    assert speaker_from_log_path(path) == expected


def test_a_recap_node_without_user_name_is_still_attributed():
    """`search_recent_events` rebuilt its result metadata from scratch with only
    source_type/file_path/retrieval_method, dropping the `user_name` the indexer
    had set — and `user_name` is the field this label is built from."""
    node = {
        "content": ("[2026-09-12 18:23:52] Starkind: here's the url\n"
                    "forwarding the url to @Ekco he likes fractals"),
        "metadata": {"source_type": "user_logs", "file_path": STARKIND_LOG,
                     "retrieval_method": "fallback"},
    }
    out = ContextOptimizer().optimize_context(
        "general", "persona", [node], [], "RECAP_QUERY", "what happened today")
    line = next((l for l in out["rag"].split("\n") if "CONVERSATION HISTORY" in l), "")
    assert "STARKIND" in line, f"speaker missing from attribution: {line!r}"
    assert "EKCO" not in line, "attributed to the person merely mentioned in the text"


NOW = 1_800_000_000.0


def _logs(root, folder, said):
    """`said` is (seconds before NOW, speaker, words); one file a day, as the bot keeps them."""
    from datetime import datetime
    home = root / "user_logs" / folder
    home.mkdir(parents=True, exist_ok=True)
    for age, who, words in said:
        at = datetime.fromtimestamp(NOW - age)
        with open(home / f"interactions_{at:%Y%m%d}.md", "a", encoding="utf-8") as f:
            f.write(f"[{at:%Y-%m-%d %H:%M:%S}] {who}: {words}\n\n")


def _recap_rag(root):
    from utils.core.kaia_rag_query import RAGQueryMixin
    rag = RAGQueryMixin()
    rag.knowledge_base_dir = str(root)
    return rag


@pytest.mark.parametrize("query,method", [("router", "search"), ("something unrelated", "fallback")])
def test_the_recap_path_carries_the_speaker_forward(tmp_path, query, method):
    """Both routes must attribute the newest matching entry to its author."""
    _logs(tmp_path, "Starkind_42", [(9000, "Starkind", "router update from older mentioning Ekco"),
                                    (100, "Starkind", "router update from newest mentioning Ekco")])
    [entry] = _recap_rag(tmp_path).search_recent_events(query, NOW - 10000, NOW, limit=1)
    assert entry["metadata"]["retrieval_method"] == method
    assert entry["metadata"]["user_name"] == "Starkind" and "Starkind" in entry["label"]
    assert "newest" in entry["content"]


# ── What a recap is of ────────────────────────────────────────────────

@pytest.mark.parametrize("asked, topic", [
    ("can i get a recap of the past 72 hours", []),
    ("Can I get a recap of the previous 24 hours kaia", []),
    ("Kaia, verbose status update and 24 hour recap", []),
    ("can you give me a recap of the past week of #general chatter kaia", []),
    ("what happened today?", []),
    ("recap what we said about radio this week", ["radio"]),
    ("what did starkind say yesterday", ["starkind"]),
])
def test_the_words_of_asking_for_a_recap_are_not_its_topic(asked, topic):
    from utils.core import recap
    assert recap.topic(asked) == topic


def test_a_recap_of_everything_is_the_window_not_the_lines_holding_get_and_past(tmp_path):
    """Of eight conversations in a day, the recap was handed the one with "get"
    and "hours" in it, and she reported a quiet day."""
    texts = [f"conversation number {i} about something" for i in range(12)] + ["get past the hours, it was late"]
    _logs(tmp_path, "Starkind_42", [(60 + 6000 * (len(texts) - 1 - i), "Starkind", t) for i, t in enumerate(texts)])
    asked = "can i get a recap of the past 24 hours"
    got = [r["content"] for r in _recap_rag(tmp_path).search_recent_events(asked, NOW - 86400, NOW, limit=10)]
    assert len(got) == 10 == len(set(got))
    assert texts[-1] in got[0] and texts[0] in got[-1], "newest first, and as far back as was asked"
    assert len(_recap_rag(tmp_path).search_recent_events(asked, NOW - 20000, NOW, limit=10)) == 4


def test_a_recap_about_something_finds_it_as_a_word(tmp_path):
    _logs(tmp_path, "Starkind_42", [(15000, "Starkind", "a new radio arrived"), (9000, "Starkind", "the restart went fine"),
                                    (100, "Starkind", "some art was posted")])
    [hit] = _recap_rag(tmp_path).search_recent_events("recap what was said about art today", NOW - 86400, NOW, limit=10)
    assert "art was posted" in hit["content"] and hit["metadata"]["retrieval_method"] == "search"


def test_a_recap_holds_what_was_said_in_the_window_and_nothing_else(tmp_path):
    """An index chunk carries the time of its first turn, so an evening's lines filed under
    the afternoon they began in were left out of "the last five hours"; and a file's
    generated summary was quoted as something said."""
    _logs(tmp_path, "Starkind_42", [(7 * 3600, "Starkind", "said in the afternoon"), (4 * 3600, "Starkind", "said in the evening"),
                                    (4 * 3600 - 5, "Kaia", "answered in the evening"), (-60, "Starkind", "said after it was asked")])
    for log in (tmp_path / "user_logs" / "Starkind_42").glob("*.md"):
        log.write_text("---\nsummary: they discussed quantum plumbing\n---\n" + log.read_text())
    [entry] = _recap_rag(tmp_path).search_recent_events("recap the last 5 hours", NOW - 5 * 3600, NOW, limit=10)
    assert "said in the evening" in entry["content"] and "Kaia: answered in the evening" in entry["content"]
    assert not any(w in entry["content"] for w in ("afternoon", "after it was asked", "plumbing"))
    nothing = _recap_rag(tmp_path).search_recent_events("recap the last hour", NOW - 3600, NOW - 30, limit=10)
    assert list(nothing) == [] and nothing.failed is False


def test_a_recap_reads_the_room_it_was_asked_in(tmp_path):
    """Strangers on Twitch are not the server's day, and a viewer is not told the server's."""
    _logs(tmp_path, "Starkind_42", [(900, "Starkind", "said on the server")])
    _logs(tmp_path, "social_twitch_passerby", [(800, "passerby", "said on the stream")])
    _logs(tmp_path, "social_twitch_someone", [(700, "someone", "somebody else on the stream")])

    def said(query, uid=None):
        return "\n".join(r["content"] for r in _recap_rag(tmp_path).search_recent_events(query, NOW - 3600, NOW, 10, uid))
    assert "on the server" in said("what did i miss") and "stream" not in said("what did i miss")
    assert "on the stream" in said("recap the twitch chat") and "server" not in said("recap the twitch chat")
    viewer = said("what did i miss", uid="social_twitch_passerby")
    assert "said on the stream" in viewer and "server" not in viewer and "somebody else" not in viewer


# ── Date provenance ───────────────────────────────────────────────────

@pytest.fixture
def in_year(monkeypatch):
    import datetime as real

    def pin(year):
        class Clock(real.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(year, 11, 5, 12, tzinfo=tz)
        monkeypatch.setattr(real, "datetime", Clock)
    return pin

@pytest.mark.parametrize("path,expected", [
    # The bug: an unanchored search over the whole path matched inside the
    # 19-digit Discord id (5195-57-16), raised ValueError on month 57, and
    # returned "" — so no user-log chunk ever carried a date.
    (STARKIND_LOG, "Sep 12"),
    ("knowledge_base/user_logs/Tenno_Henka_919782120308752425/interactions_202608_archive.md",
     "Aug 2026"),
    ("knowledge_base/user_logs/Ekco_177011971818782721/user_profile.md", ""),
    ("knowledge_base/books/dune.md", ""),
])
def test_the_date_comes_from_the_filename_not_the_discord_id(path, expected, in_year):
    in_year(2026)
    assert ContextOptimizer._extract_date_from_path(path) == expected


def test_a_day_of_another_year_says_which(in_year):
    in_year(2027)
    assert ContextOptimizer._extract_date_from_path(STARKIND_LOG) == "Sep 12 2026"


def test_a_long_digit_run_alone_yields_no_date():
    """Any 19-digit id contains plausible-looking dates; none of them are dates."""
    assert ContextOptimizer._extract_date_from_path(
        "knowledge_base/user_logs/Someone_519557167779676160/notes.md") == ""


def test_both_speaker_and_date_reach_the_prompt():
    node = {
        "content": "[2026-09-12 18:23:52] Starkind: something happened",
        "metadata": {"source_type": "user_logs", "file_path": STARKIND_LOG},
    }
    out = ContextOptimizer().optimize_context(
        "general", "persona", [node], [], "RECAP_QUERY", "what happened")
    line = next(l for l in out["rag"].split("\n") if "CONVERSATION HISTORY" in l)
    assert "STARKIND" in line and "Sep 12" in line, line


# ── The literary damper must not suppress a book you asked for ────────

def test_naming_a_work_exempts_it_from_the_literary_damper():
    """Asking "neuromancer" returned the profiles of people who had mentioned
    the book, above the book itself.

    General-knowledge files whose name matches a literary marker take a 0.75x
    multiplier, so novel prose does not bleed into unrelated conversation. But
    the marker list contains 'neuromancer', so the book was penalised for
    containing the exact word the user had just typed, while user_logs and
    user_profile nodes took their own +0.15/+0.20 boosts and overtook it.

    `path_boost` is set when the query's words appear in the filename, which is
    the precise signal that the user named this document. It now exempts.
    """
    from pathlib import Path
    src = Path("utils/core/kaia_rag_query.py").read_text(encoding="utf-8")

    start = src.index("LITERARY_MARKERS")
    guard = src[src.rindex("if (", 0, start):start]
    assert "not path_boost" in guard, (
        "the damper must not apply when the query named the file")
    assert "general_knowledge" in guard


def test_a_single_word_filename_match_still_boosts_a_book():
    """The exemption is only meaningful if a one-word title match registers —
    books are general_knowledge, which is the branch that allows it."""
    from pathlib import Path
    src = Path("utils/core/kaia_rag_query.py").read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if "path_boost = 0.6" in l)
    assert "general_knowledge" in line and "0.3" in line


def test_an_older_year_is_named_and_the_current_one_is_not():
    """"Sep 12" is unambiguous while the corpus spans one year, and it will stop
    being so in January without anything failing loudly. The year is carried
    only when it is not the current one, so the common case stays terse."""
    from datetime import datetime

    this_year = datetime.now().year
    cur = f"knowledge_base/user_logs/Someone_519557167779676160/interactions_{this_year}0912.md"
    old = f"knowledge_base/user_logs/Someone_519557167779676160/interactions_{this_year - 1}0912.md"

    assert ContextOptimizer._extract_date_from_path(cur) == "Sep 12"
    assert ContextOptimizer._extract_date_from_path(old) == f"Sep 12 {this_year - 1}"

    cur_arch = f"knowledge_base/user_logs/Someone_519557167779676160/interactions_{this_year}08_archive.md"
    old_arch = f"knowledge_base/user_logs/Someone_519557167779676160/interactions_{this_year - 1}08_archive.md"
    assert ContextOptimizer._extract_date_from_path(cur_arch) == f"Aug {this_year}"
    assert ContextOptimizer._extract_date_from_path(old_arch) == f"Aug {this_year - 1}"


def test_a_snapshot_is_conversation_not_recorded_knowledge():
    """!snapshot saves a channel's conversation; wrapped as recorded knowledge,
    her own past lines came back as reference material."""
    node = {
        "content": "**[08:22] Starkind:** nala knocked the plant over again",
        "metadata": {"source_type": "snapshot",
                     "file_path": "/kb/runtime/snapshots/snapshot_20260920_052800.md"},
    }
    out = ContextOptimizer().optimize_context(
        "general", "persona", [node], [], "PRECISE_RECALL", "what did starkind say about nala")
    assert "recorded_knowledge" not in out["rag"]
    line = next(l for l in out["rag"].split("\n") if "CONVERSATION SNAPSHOT" in l)
    assert "Sep 20" in line, line


@pytest.mark.parametrize("content, reflection", [
    ("## Kaia's Reflection\nthe whisperwood lore. it's dense, isn't it?", True),
    ("---\ntitle: 2026-08\n---\nit feels like a slow sinking.", True),
    ("---\ntitle: x\n---\n## Original Fragment\nSource: lore_bible.md\nTrees have memories.", False),
])
def test_a_partial_dream_chunk_is_labelled_by_which_half_it_holds(content, reflection):
    """Chunking splits a dream file, so most chunks hold one half of it. What
    she thought is her reflection; only the fragment is what she read."""
    node = {"content": content,
            "metadata": {"source_type": "dream", "file_path": "/kb/kaia_dreams/books/dream_1.md"}}
    out = ContextOptimizer().optimize_context(
        "general", "persona", [node], [], "DREAM_RECALL", "what did you dream")["rag"]
    assert ("[INTERNAL REFLECTION (DREAM)]" in out) is reflection
    assert ("<recorded_knowledge" in out) is (not reflection)
    assert "title:" not in out and "## " not in out


def test_aethelgard_lore_is_labelled_as_the_servers_game():
    """An item from the game's loot tables was answered as a Ghost in the
    Shell prop: nothing in the label said the source was the server's RPG."""
    node = {"content": "| **Elara's Token** | A tier-4 accessory with value: 0 gil. |",
            "metadata": {"source_type": "general_knowledge",
                         "file_path": "/kb/books/Book - Aethelgard Lore Bible.md"}}
    out = ContextOptimizer().optimize_context(
        "general", "persona", [node], [], None, "that token motoko carries, what is it?")["rag"]
    assert "RPG game played on this Discord server" in out


@pytest.mark.parametrize("strategy, moved", [("DREAM_RECALL", 0.5), ("PRECISE_RECALL", -0.1)])
def test_the_documents_her_dreams_became_count_as_dreams(strategy, moved):
    """The consolidated reflections are typed `kaia_reflection`: asked what she
    dreamed, only the raw nightly files were lifted, and these were pushed down."""
    from llama_index.core.schema import NodeWithScore, TextNode
    from utils.core.kaia_rag_query import RAGQueryMixin

    def score(kind, strategy):
        rag = RAGQueryMixin()
        rag.indices, rag.indexed_files = {}, {}
        node = NodeWithScore(node=TextNode(text="a passage", metadata={
            "file_path": f"/kb/{kind}.md", "source_type": kind}), score=1.0)
        routing = {"strategy": strategy, "is_casual": False, "is_dream_query": False,
                   "is_social_identity": False, "is_entity_query": False, "is_news_query": False}
        [found] = rag._score_and_filter_nodes([node], "a question", set(), routing, 10, False, False)
        return found["score"]

    for kind in ("dream", "kaia_reflection"):
        assert score(kind, strategy) - score(kind, None) == pytest.approx(moved)
