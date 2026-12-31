"""Curiosity she follows up: what she keeps wondering about, looked up in her library."""
import asyncio
import time
import types
from datetime import datetime

import pytest
from llama_index.core.schema import TextNode

from utils.core import kaia_curiosity, kaia_day, open_threads
from utils.core.kaia_rag_retriever import SimpleBM25Retriever

KB = "/srv/kaia/knowledge_base/"
QUESTION = "what were the early days of web hosting really like?"
THREAD = {"kind": "wondering", "text": QUESTION, "words": open_threads._content(QUESTION), "days": 3}
HOSTING = "documents/History - Early Web Hosting.md"


def _node(rel, text, times=12):
    return TextNode(text=" ".join([text] * times), metadata={"file_path": KB + rel})


def _library(*extra):
    nodes = [
        _node(HOSTING, "in the early days of web hosting a site lived on one rented server, shared with "
                       "hundreds of others, and hosting meant a box in someone's closet."),
        _node("user_logs/Ekco_1/interactions_20261201.md",
              "the early days of web hosting were wild, web hosting early days hosting hosting"),
        _node("kaia_dreams/other/dream_20261201_x.md", "i dreamed about the early days of web hosting"),
        _node("documents/Cooking - Bread.md", "flour water salt and yeast make a loaf of bread"),
        _node("books/Book - Dune by Frank Herbert.md", "the spice must flow across the desert of arrakis"),
        _node("news/daily/news_brief_20261201.md", "markets fell in asia while the dow closed higher"),
        _node("documents/Radio - Number Stations.md", "number stations read groups of digits on shortwave"),
        _node("documents/Art - Electric Sheep.md", "fractal flames evolve by votes from the flock"),
    ]
    # A library's worth of other subjects, so a topic word is as rare as it is in hers.
    shelf = [_node(f"documents/Misc - Subject {i}.md", f"subject{i} notes on matter{i} and detail{i}", 4)
             for i in range(40)]
    return list(extra) + nodes + shelf


class Rag:
    def __init__(self, nodes):
        self.bm25 = SimpleBM25Retriever(nodes)

    async def bm25_for(self, itype):
        assert itype == "knowledge"
        return self.bm25


@pytest.fixture
def wondering(monkeypatch):
    current = [[THREAD]]
    monkeypatch.setattr(open_threads, "threads", lambda now=None: list(current[0]))
    return current


def test_her_top_question_is_looked_up_in_her_library_not_in_anyones_words(wondering):
    path, passage, thread, title = asyncio.run(kaia_curiosity.tonight(Rag(_library()), {}))
    assert str(path) == KB + HOSTING and thread is THREAD and title == "Early Web Hosting"
    assert passage.startswith(f'(You have wondered about this on 3 different days: "{QUESTION}". '
                              "Tonight you went looking, and this is what you found, in Early Web Hosting.)")
    assert "rented server" in passage and len(passage) < kaia_curiosity.PASSAGE_CHARS + 300


def test_nothing_on_it_in_her_library_means_she_does_not_look_it_up(wondering):
    wondering[0] = [dict(THREAD, text="why do cats knead blankets before they sleep?",
                         words=open_threads._content("why do cats knead blankets before they sleep?"))]
    assert asyncio.run(kaia_curiosity.tonight(Rag(_library()), {})) is None


def test_a_document_she_dreamed_on_lately_is_not_looking_it_up(wondering):
    history = {"knowledge_base/" + HOSTING: datetime.now().isoformat()}
    assert asyncio.run(kaia_curiosity.tonight(Rag(_library()), history)) is None
    old = {"knowledge_base/" + HOSTING: datetime.fromtimestamp(time.time() - 30 * 86400).isoformat()}
    assert asyncio.run(kaia_curiosity.tonight(Rag(_library()), old)) is not None


def test_an_argument_someone_is_having_with_her_is_not_followed(wondering):
    wondering[0] = [dict(THREAD, kind="argument")]
    assert asyncio.run(kaia_curiosity.tonight(Rag(_library()), {})) is None


def test_looking_it_up_closes_the_thread_until_she_wonders_again(tmp_path, monkeypatch):
    day = 86400
    t0 = time.time() - 5 * day
    said = [(t0, "i wonder what the early days of web hosting were really like"),
            (t0 + day, "the early days of web hosting, i keep wondering about them")]
    monkeypatch.setattr(open_threads, "_wonderings", lambda now, people: list(said))
    monkeypatch.setattr(open_threads, "_people", set)
    monkeypatch.setattr(open_threads, "_argued", lambda now: [])
    monkeypatch.setattr(open_threads, "telemetry_path", lambda p: str(tmp_path / "closed_threads.json"))
    open_threads._cache = (0.0, None)
    recorded = []
    monkeypatch.setattr(kaia_day, "record", lambda kind, line, **kw: recorded.append((kind, line)))

    [thread] = open_threads.threads()
    kaia_curiosity.looked_into(thread, "Early Web Hosting")
    assert recorded == [("curiosity", f'went looking into "{thread["text"]}" and read Early Web Hosting')]
    assert open_threads.threads() == []

    later = time.time()
    said += [(later + day, "web hosting in the early days still bothers me"),
             (later + 2 * day, "the early days of web hosting again")]
    open_threads._cache = (0.0, None)
    assert len(open_threads.threads(later + 3 * day)) == 1       # wondered again on two new days


def test_a_dream_is_dated_by_its_name_not_by_when_it_was_last_rewritten(tmp_path, monkeypatch):
    """A September dream's rhetorical question was looked into as something she had
    wondered this fortnight: a repair had rewritten the file, moving its mtime."""
    import os
    now = time.mktime(time.strptime("20261207_032000", "%Y%m%d_%H%M%S"))
    other = tmp_path / "kaia_dreams" / "other"
    other.mkdir(parents=True)
    body = "## Kaia's Reflection\nWho profits when the market climbs while tech giants tank in Asia? Noise.\n"
    old = other / "dream_20260910_032019_news_brief_20260806.md"
    old.write_text(body)
    os.utime(old, (now - 4 * 86400, now - 4 * 86400))          # rewritten on 3 Dec
    new = other / "dream_20261205_031500_news_brief_20261204.md"
    new.write_text(body)
    monkeypatch.setattr(open_threads, "KB", tmp_path)
    monkeypatch.setattr(open_threads, "telemetry_path", lambda p: str(tmp_path / "none.jsonl"))

    found = open_threads._wonderings(now, set())
    assert [time.strftime("%Y%m%d", time.localtime(w)) for w, _ in found] == ["20261205"]


def _night(tmp_path, monkeypatch, settings=None):
    """One night's dreams over three documents; returns (sources dreamed, engine)."""
    from utils.audio import voice_busy
    from utils.core import kaia_dream, kaia_reading
    seen = []
    monkeypatch.setattr(kaia_reading, "tonight", lambda *a, **k: [])
    other = tmp_path / "kb" / "documents" / "AI - Something Else.md"
    other.parent.mkdir(parents=True)
    other.write_text("a document", encoding="utf-8")
    values = {"dream_mode.dreams_per_scan": 3, **(settings or {})}

    engine = object.__new__(kaia_dream.DreamEngine)
    engine.kb_dir = tmp_path / "kb"
    engine.dreams_kb_dir = tmp_path / "kb" / "kaia_dreams"
    engine.config = types.SimpleNamespace(get=lambda k, d=None: values.get(k, d))
    engine.rag = Rag(_library())
    engine._history, engine._history_lock = {}, asyncio.Lock()
    engine._save_history = lambda: None

    async def scan(min_days):
        return {"documents": [other] * 3}

    async def snippet(path):
        return "a document snippet"

    async def reflect(display, snip, persona, source_type="document", consolidation_phase="rem"):
        seen.append((display, source_type, snip))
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
    asyncio.run(engine.nightly_dream_processing("persona"))
    return seen, engine


@pytest.fixture
def her_day(monkeypatch):
    recorded, closed = [], []
    monkeypatch.setattr(kaia_day, "record", lambda kind, line, **kw: recorded.append((kind, line)))
    monkeypatch.setattr(open_threads, "close", lambda thread, now=None: closed.append(thread))
    return recorded, closed


def test_the_nights_dreams_give_one_place_to_what_she_wonders_about(wondering, her_day, tmp_path, monkeypatch):
    recorded, closed = her_day
    seen, engine = _night(tmp_path, monkeypatch)
    assert len(seen) == 3                                       # it took one of the three places
    [looked] = [s for s in seen if s[1] == "curiosity"]
    assert looked[0].endswith("History - Early Web Hosting.md") and looked[2].startswith("(You have wondered")
    assert closed == [THREAD]
    assert ("curiosity", f'went looking into "{QUESTION}" and read Early Web Hosting') in recorded
    assert [k for k, _ in recorded].count("dream") == 2
    assert KB + HOSTING in engine._history                       # not looked up again next week


def test_the_owner_can_turn_it_off(wondering, her_day, tmp_path, monkeypatch):
    recorded, closed = her_day
    seen, _ = _night(tmp_path, monkeypatch, {"dream_mode.follow_curiosity": False})
    assert [s[1] for s in seen] == ["document"] * 3
    assert closed == [] and [k for k, _ in recorded] == ["dream"] * 3


def test_one_dream_a_night_is_on_what_she_did_herself(her_day, tmp_path, monkeypatch):
    recorded, _closed = her_day
    asked = []

    def looking_back(since, now=None):
        asked.append(since)
        return "last night, you played a set: Trust by Megadeth. Ekco listened.", ("Ekco",)

    monkeypatch.setattr(kaia_day, "looking_back", looking_back)
    seen, engine = _night(tmp_path, monkeypatch, {"dream_mode.follow_curiosity": False})
    assert len(seen) == 3 and [s[1] for s in seen].count("own_days") == 1             # one place of the three
    assert ("dream", "dreamed on my own days") in recorded and asked == [0.0]
    assert engine._history[str(engine.kb_dir / "my own days")]                        # where the next one starts


def test_her_own_days_can_be_turned_off_and_an_empty_record_takes_no_place(her_day, tmp_path, monkeypatch):
    monkeypatch.setattr(kaia_day, "looking_back", lambda since, now=None: ("you played a set.", ()))
    off = {"dream_mode.follow_curiosity": False, "dream_mode.own_days": False}
    assert [s[1] for s in _night(tmp_path, monkeypatch, off)[0]] == ["document"] * 3
    monkeypatch.setattr(kaia_day, "looking_back", lambda since, now=None: None)
    (tmp_path / "kb" / "documents" / "AI - Something Else.md").unlink()
    (tmp_path / "kb" / "documents").rmdir()
    assert [s[1] for s in _night(tmp_path, monkeypatch, {"dream_mode.follow_curiosity": False})[0]] == ["document"] * 3


def test_a_dream_is_not_shown_the_last_ones_mood(tmp_path, monkeypatch):
    """Each took the one before's turns of phrase, and a night read as one complaint."""
    from utils.core import kaia_dream
    from utils.infrastructure.gpu import gpu_manager
    sent = []

    class Client:
        async def chat(self, messages, **_kw):
            sent.append(messages[0]["content"])
            return {"message": {"content": "a good set. the megadeth one landed."}}

    async def straight(model_name, coro, **_kw):
        return await coro()

    engine = object.__new__(kaia_dream.DreamEngine)
    engine.chat_model, engine.ollama_client = "gemma3:12b", Client()
    engine.continuity_file = tmp_path / "continuity.md"
    engine.continuity_file.write_text("everything is eroding, as ever.", encoding="utf-8")
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", straight)
    out = asyncio.run(engine.generate_dream_reflection("my own days", "you played a set.", "PERSONA", "own_days"))
    assert out == "a good set. the megadeth one landed."
    assert "you played a set." in sent[0] and "really did" in sent[0]
    assert "eroding" not in sent[0]
    # Nor asked for what she is not shown: she made up a colleague to answer with.
    kinds = ("conversation", "news", "reading", "curiosity", "own_days", "prior_dream", "document")
    for kind in kinds:
        for phase in ("nrem", "rem"):
            asyncio.run(engine.generate_dream_reflection("a page", "a page.", "PERSONA", kind, phase))
    assert len(sent) == 1 + 2 * len(kinds)
    for wanted in ("other memories", "anyone you talk to", "been on your mind", "noticing lately", "the servers"):
        assert not [s for s in sent if wanted in s], wanted


@pytest.mark.parametrize("wondered,asked", [
    ("raspberry pi, i wonder what the strangest thing built with one is.",
     "raspberry pi, what the strangest thing built with one is."),
    ("i've been wondering whether protocols mattered more than brands.", "protocols mattered more than brands."),
    ("the webcam makes me wonder how many times i've looked around like that.", ""),
    ("i wonder if i should move the lamp.", ""),
    ("did they ever put up a tree?", "did they ever put up a tree?")])
def test_only_the_question_is_looked_up_and_none_about_herself(wondered, asked):
    assert kaia_curiosity.question_in(wondered) == asked


def test_one_rare_word_in_common_is_no_answer(wondering, monkeypatch):
    monkeypatch.setitem(THREAD, "text", "i wonder what hosting a dinner for forty strangers is like.")
    assert asyncio.run(kaia_curiosity.tonight(Rag(_library()), {})) is None
