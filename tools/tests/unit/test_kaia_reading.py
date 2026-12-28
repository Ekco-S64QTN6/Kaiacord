"""The book she is reading, and how what happens to her moves her mood."""
import asyncio
import json
import types
from pathlib import Path

import pytest

from utils.core import kaia_day, kaia_feelings, kaia_reading


def _book(d: Path, name: str, paragraphs: int, words: int = 100) -> Path:
    p = d / f"Book - {name}.md"
    paras = [" ".join(f"w{i}x{j}" for j in range(words)) for i in range(paragraphs)]
    p.write_text("---\ntitle: x\n---\n\n" + "\n\n".join(paras) + "\n", encoding="utf-8")
    return p


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    books = tmp_path / "books"
    books.mkdir()
    monkeypatch.setattr(kaia_reading, "BOOKS", books)
    monkeypatch.setattr(kaia_reading, "_state_path", lambda: str(tmp_path / "reading.json"))
    recorded = []
    monkeypatch.setattr(kaia_day, "record", lambda kind, line, **kw: recorded.append((kind, line)))
    return books, recorded, tmp_path / "reading.json"


def test_only_books_with_an_author_are_read(shelf):
    books, _, _ = shelf
    _book(books, "Snow Crash by Neal Stephenson", 3)
    _book(books, "Aethelgard Lore Bible", 3)
    assert [p.stem for p in kaia_reading.library()] == ["Book - Snow Crash by Neal Stephenson"]


def test_a_passage_is_whole_paragraphs_of_at_least_the_words_asked():
    text = "\n\n".join(" ".join(["w"] * 100) for _ in range(10))
    chunk, end = kaia_reading.passage(text, 0, words=250)
    assert len(chunk.split()) == 300 and text[:end].strip() == chunk
    rest, end2 = kaia_reading.passage(text, end, words=250)
    assert len(rest.split()) == 300 and end2 > end


def test_a_paragraph_as_long_as_a_book_is_read_a_sitting_at_a_time():
    """One paragraph of a real book ran to 38,894 words, more than the model can be sent."""
    sentence = "The human body is a machine which winds its own springs. "
    for text in ("A preface.\n\n" + sentence * 4000, "word " * 40000, "One line.\n\n" + sentence * 1000 + "\n\nThe end."):
        offset, read = 0, []
        while True:
            chunk, end = kaia_reading.passage(text, offset)
            if not chunk:
                break
            assert end > offset and len(chunk.split()) <= kaia_reading.MOST_WORDS
            read.append(chunk)
            offset = end
        assert " ".join(" ".join(read).split()) == " ".join(text.split())       # all of it, once
        if "machine" in text:
            assert len(read) > 1 and all(c.endswith((".", "end.")) for c in read)


def test_what_she_thought_last_night_is_not_kept_as_the_books_words():
    assert kaia_reading.without_lead_in("(Where you left off last night: dull (so far).)\n\nThe book.") == "The book."
    assert kaia_reading.without_lead_in("(An aside.) The book.") == "(An aside.) The book."


def test_the_last_passage_is_the_rest_and_then_nothing():
    text = "one two three\n\nfour five"
    chunk, end = kaia_reading.passage(text, 0, words=100)
    assert chunk == text and end == len(text)
    assert kaia_reading.passage(text, end, words=100) == ("", end)


def test_tonight_reads_on_in_order_and_moves_only_when_read(shelf):
    books, recorded, state = shelf
    _book(books, "Neuromancer by William Gibson", 30)
    first = kaia_reading.tonight(n=2)
    assert len(first) == 2 and first[0][0] == "books/Book - Neuromancer by William Gibson.md"
    assert first[1][2] > first[0][2]
    assert kaia_reading.tonight(n=2) == first              # not read yet: the same passages
    kaia_reading.advance(first[0][2], "case jacks in.")
    again = kaia_reading.tonight(n=1)
    assert again[0][1] == first[1][1]                       # picks up where she stopped
    assert recorded[-1][0] == "book" and recorded[-1][1].startswith("read on in Neuromancer by William Gibson")
    assert kaia_reading.lead_in() == "(Where you left off last night: case jacks in.)\n\n"
    assert "partway through Neuromancer by William Gibson" in kaia_reading.progress_line()


def test_a_bookmark_is_not_moved_in_another_book(shelf):
    books, recorded, state = shelf
    _book(books, "Neuromancer by William Gibson", 30)
    (shown, _, end), = kaia_reading.tonight(n=1)
    before = state.read_text()
    with pytest.raises(ValueError):
        kaia_reading.advance(end, "case jacks in.", "books/Book - Dune by Frank Herbert.md")
    assert state.read_text() == before
    kaia_reading.advance(end, "case jacks in.", shown)
    assert json.loads(state.read_text())["offset"] == end


def test_finishing_a_book_records_it_and_starts_another(shelf):
    books, recorded, state = shelf
    _book(books, "Neuromancer by William Gibson", 2)
    _book(books, "Dune by Frank Herbert", 2)
    p = kaia_reading.tonight(n=1)
    first = json.loads(state.read_text())["book"]
    kaia_reading.advance(len(kaia_reading.body(first)), "the end.")
    assert recorded[-1] == ("book", f"finished reading {kaia_reading.title_of(first)}")
    assert json.loads(state.read_text())["finished"] == [first] and p
    nxt = kaia_reading.tonight(n=1)
    assert nxt and Path(json.loads(state.read_text())["book"]).name != Path(first).name


# ── her mood ─────────────────────────────────────────────────────────

class _Config:
    def __init__(self, events):
        self.events = events

    def get(self, key, default=None):
        return self.events if key == "mood.events" else default


def test_each_experience_has_an_appraisal_and_votes_go_both_ways():
    cfg = _Config({})
    assert kaia_feelings.appraise("set", config=cfg)[0] > 0
    assert kaia_feelings.appraise("vote", {"up": True}, config=cfg)[0] > 0
    assert kaia_feelings.appraise("vote", {"up": False}, config=cfg)[0] < 0
    assert kaia_feelings.appraise("correction", config=cfg)[0] < 0
    assert kaia_feelings.appraise("dream", config=cfg) == (0.0, 0.0)


def test_the_owner_sets_the_amounts_and_no_step_is_huge():
    cfg = _Config({"set": {"valence": 0.2, "arousal": 0.0}, "art": [5, -5]})
    assert kaia_feelings.appraise("set", config=cfg) == (0.2, 0.0)
    assert kaia_feelings.appraise("art", config=cfg) == (kaia_feelings.MAX_STEP, -kaia_feelings.MAX_STEP)


def test_feeling_moves_the_mood_and_is_kept(tmp_path, monkeypatch):
    import utils.core.kaia_mood as kaia_mood
    monkeypatch.setattr(kaia_mood, "STATE_PATH", str(tmp_path / "mood_state.json"))
    monkeypatch.setattr(kaia_mood, "HISTORY_PATH", str(tmp_path / "mood_history.jsonl"))
    clock = [1_000_000.0]
    monkeypatch.setattr(kaia_mood.time, "time", lambda: clock[0])
    arc = kaia_mood.EmotionalArc()
    arc._mood.valence, arc._mood.arousal, arc._mood.last_updated = 0.1, 0.4, clock[0]
    arc.feel(0.1, 0.1, reason="set")
    assert abs(arc._mood.valence - 0.2) < 1e-9 and abs(arc._mood.arousal - 0.46) < 1e-9
    assert json.loads((tmp_path / "mood_state.json").read_text())["valence"] == pytest.approx(0.2)
    assert (tmp_path / "mood_history.jsonl").read_text().count("\n") == 1


def test_recording_an_experience_is_felt(tmp_path, monkeypatch):
    monkeypatch.setattr(kaia_day, "_path", lambda: str(tmp_path / "growth.jsonl"))
    felt = []
    monkeypatch.setattr(kaia_feelings, "felt", lambda kind, detail: felt.append((kind, detail)))
    kaia_day.record("vote", "had a piece voted up", detail={"up": True})
    assert felt == [("vote", {"up": True})]


# ── the dream cycle reads it ─────────────────────────────────────────

@pytest.mark.parametrize("kept", [True, False])
def test_the_nights_dreams_read_on_in_her_book(shelf, tmp_path, monkeypatch, kept):
    from utils.core import kaia_desires, kaia_dream
    from utils.audio import voice_busy
    books, recorded, state = shelf
    needs = kaia_desires.DesireEngine(path=str(tmp_path / "desires.json"))
    needs.state.intellectual = 1.0
    monkeypatch.setattr(kaia_desires, "desire_engine", needs)
    _book(books, "Neuromancer by William Gibson", 80)
    other = tmp_path / "kb" / "documents" / "AI - Something Else.md"
    other.parent.mkdir(parents=True)
    other.write_text("a document", encoding="utf-8")

    engine = object.__new__(kaia_dream.DreamEngine)
    engine.kb_dir = tmp_path / "kb"
    engine.dreams_kb_dir = tmp_path / "kb" / "kaia_dreams"
    engine.config = types.SimpleNamespace(get=lambda k, d=None: {"dream_mode.dreams_per_scan": 3, "dream_mode.follow_curiosity": False}.get(k, d))
    engine._history, engine._history_lock = {}, asyncio.Lock()
    engine._save_history = lambda: None
    seen = []

    async def scan(min_days):
        return {"documents": [other] * 3}

    async def snippet(path):
        return "a document snippet"

    async def reflect(display, snip, persona, source_type="document", consolidation_phase="rem"):
        seen.append((display, source_type))
        return f"a reflection on {display}"

    async def nothing(*a, **k):
        return None

    async def quiet(*a, **k):
        return True

    engine.scan_knowledge_base_fast = scan
    engine._extract_snippet_async = snippet
    engine.generate_dream_reflection = reflect
    engine._update_continuity = nothing
    engine._extract_dream_insights = nothing
    engine._update_identity_stream = nothing
    engine._maybe_regenerate_self_model = nothing
    engine._maybe_refresh_user_profiles = nothing
    monkeypatch.setattr(voice_busy, "wait_until_quiet", quiet)

    if not kept:                                            # the bookmark can't be written: no reading past it
        def full(*_a, **_k):
            raise OSError("no space left")
        monkeypatch.setattr(kaia_reading, "advance", full)
    asyncio.run(engine.nightly_dream_processing("persona"))

    reads = [d for d, kind in seen if kind == "reading"]
    if not kept:
        assert len(reads) == 1 and not json.loads(state.read_text())["offset"]
        return
    assert reads == ["books/Book - Neuromancer by William Gibson.md"] * 2
    assert len(seen) == 3                                   # the passages took two of the three places
    assert [k for k, _ in recorded].count("book") == 2 and [k for k, _ in recorded].count("dream") == 1
    assert json.loads(state.read_text())["offset"] > 0
    # Both passages fed her mind, and the document she only dreamed on did not.
    left = (1 - kaia_desires.SATISFACTION["intellectual"]) ** 2
    assert json.loads((tmp_path / "desires.json").read_text())["intellectual"] == pytest.approx(left, abs=0.01)


def test_the_same_thing_again_soon_moves_her_less(monkeypatch):
    moved = []
    import utils.core.kaia_mood as kaia_mood
    monkeypatch.setattr(kaia_mood.emotional_arc, "feel", lambda v, a, reason="": moved.append(v))
    monkeypatch.setattr(kaia_feelings, "_felt_at", {})
    clock = [1_000_000.0]
    monkeypatch.setattr("time.time", lambda: clock[0])
    for _ in range(12):                                   # a night of short sets at the mixer
        kaia_feelings.felt("set", {})
        clock[0] += 300
    kaia_feelings.felt("vote", {"up": True})              # another kind is felt in full
    assert moved[0] == pytest.approx(0.10) and moved[1] == pytest.approx(0.05)
    assert sum(moved[:12]) < 0.2 and moved[12] == pytest.approx(0.08)
    clock[0] += kaia_feelings.HABITUATION_S              # after a quiet half-life, in full again
    kaia_feelings.felt("set", {})
    assert moved[-1] == pytest.approx(0.10)


@pytest.mark.parametrize("words,hers", [
    ("how much longer till you finish that one kaia", True), ("what are you reading these days", True),
    ("how's the book", True), ("still on gibson?", True), ("did you finish your book", True),
    ("i'm reading a book about ships", False), ("what's the best book on linux", False),
    ("which book should i read next", False), ("are you reading my messages", False),
    ("you reading this kaia?", False), ("nice mix kaia", False),
])
def test_a_question_about_her_reading_gets_where_she_is_and_what_she_thought(shelf, words, hers):
    """Asked how long until she finished, she had a title and a percentage and
    made up "the first few chapters are good"."""
    books, _, state = shelf
    _book(books, "Neuromancer by William Gibson", 80)
    first = kaia_reading.tonight(n=1)
    kaia_reading.advance(first[0][2], "Case is a wreck. I like that nobody pretends otherwise. " + "and then " * 60)
    note = kaia_reading.note(words)
    assert bool(note) is hers
    if hers:
        assert "Neuromancer by William Gibson" in note and "first time through it" in note
        assert note.endswith("nobody pretends otherwise.]")          # whole sentences only


def test_no_book_means_no_note(shelf):
    assert kaia_reading.note("what are you reading") == ""


def test_a_novel_lasts_weeks_and_not_months():
    """A book of ninety thousand words, at her pace."""
    assert 14 <= 90_000 / (kaia_reading.PASSAGE_WORDS * kaia_reading.PASSAGES_PER_NIGHT) <= 24


def test_where_she_left_off_ends_on_a_sentence(monkeypatch):
    from utils.core import kaia_day, kaia_reading
    state = {"book": "Book - Neuromancer by William Gibson.md", "offset": 0}
    monkeypatch.setattr(kaia_reading, "_load", lambda: state)
    monkeypatch.setattr(kaia_reading, "_save", lambda new: state.update(new))
    monkeypatch.setattr(kaia_reading, "body", lambda book: "x" * 9000)
    monkeypatch.setattr(kaia_day, "record", lambda *a, **k: None)
    kaia_reading.advance(5000, "i read it twice before it made sense. " * 12)
    assert state["last"].endswith("made sense.") and len(state["last"]) > 200
