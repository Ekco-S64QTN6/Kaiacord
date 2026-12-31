"""Her day: what she really did, recorded where it happens and read back."""
import json
import time
from datetime import datetime

import pytest

from utils.core import kaia_day

PLANS = kaia_day.plans


@pytest.fixture
def day(tmp_path, monkeypatch):
    log = tmp_path / "growth_log.jsonl"
    monkeypatch.setattr(kaia_day, "_path", lambda: str(log))
    kaia_day._cache.clear()
    import utils.core.kaia_feelings as feelings
    monkeypatch.setattr(feelings, "felt", lambda kind, detail: None)
    monkeypatch.setattr(kaia_day, "plans", lambda now=None, book=True: [])     # see `schedule`
    return log


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


def test_an_experience_reads_back_as_recorded(day):
    now = at("2026-12-06 10:00")
    kaia_day.record("radio", "recorded E11 on 14410 kHz.", people=(), now=now - 3600)
    got = kaia_day.recent(24, now)
    assert [(e.kind, e.line) for e in got] == [("radio", "recorded E11 on 14410 kHz")]
    row = json.loads(day.read_text())
    assert row["type"] == "experience" and row["summary"] == "i recorded E11 on 14410 kHz."


def test_unknown_kinds_and_empty_lines_are_not_recorded(day):
    kaia_day.record("telepathy", "read a mind")
    kaia_day.record("set", "   ")
    assert not day.exists() or day.read_text() == ""


def test_a_write_that_fails_does_not_raise(tmp_path, monkeypatch):
    monkeypatch.setattr(kaia_day, "_path", lambda: str(tmp_path / "missing" / "\0bad"))
    kaia_day.record("radio", "recorded E11")          # no exception


def test_sets_and_pieces_come_from_creation_events_without_names(day):
    now = at("2026-12-06 10:00")
    rows = [
        {"type": "creation", "kind": "music", "title": "a records set", "ts": now - 600,
         "summary": "[i played records in General for 10 minutes; Ekco listened.]",
         "detail": {"kind": "records", "minutes": 9.6, "records": ["French 79 — Hometown", "Air — La Femme"],
                    "listeners": ["Ekco"]}},
        {"type": "creation", "kind": "art", "title": "echo", "summary": "[i made a piece called \"echo\".]",
         "ts": now - 1200},
        {"type": "belief_formed", "topic": "x", "position": "y", "ts": now - 60},
    ]
    day.write_text("".join(json.dumps(r) + "\n" for r in rows))
    got = kaia_day.recent(24, now)
    assert [(e.kind, e.line) for e in got] == [
        ("set", "played 2 records for 10 minutes, starting with Hometown by French 79"),
        ("art", 'made a picture called "echo"'),
    ]
    assert got[0].people == ("Ekco",) and "Ekco" not in got[0].line


def test_highlights_take_one_of_each_kind_weightiest_first(day):
    now = at("2026-12-06 10:00")
    for kind, line, ago in (("dream", "dreamed on Dune", 1), ("dream", "dreamed on Snow Crash", 2),
                            ("radio", "recorded E11", 5), ("vote", "had a piece voted up", 3)):
        kaia_day.record(kind, line, now=now - ago * 3600)
    got = kaia_day.highlights(24, 3, now)
    assert [e.kind for e in got] == ["radio", "vote", "dream"]
    assert got[2].line == "dreamed on Dune"


@pytest.mark.parametrize("then, now, said", [
    ("2026-12-06 09:30", "2026-12-06 10:00", "just now"),
    ("2026-12-06 08:50", "2026-12-06 10:00", "an hour ago"),
    ("2026-12-06 07:00", "2026-12-06 15:00", "this morning"),
    ("2026-12-06 02:00", "2026-12-06 10:00", "last night"),
    ("2026-12-05 23:00", "2026-12-06 10:00", "last night"),
    ("2026-12-05 23:00", "2026-12-06 02:30", "earlier tonight"),
    ("2026-12-05 02:00", "2026-12-06 10:00", "the night before last"),
    ("2026-12-05 03:30", "2026-12-06 02:40", "last night"),              # tonight has not ended yet
    ("2026-12-04 22:00", "2026-12-06 02:40", "last night"),
    ("2026-12-04 22:00", "2026-12-06 10:00", "the night before last"),
    ("2026-12-06 21:10", "2026-12-06 23:30", "this evening"),
    ("2026-12-05 14:00", "2026-12-06 10:00", "yesterday afternoon"),
    ("2026-12-02 14:00", "2026-12-06 10:00", "4 days ago"),
])
def test_when_says_it_the_way_a_person_would(then, now, said):
    assert kaia_day.when(at(then), at(now)) == said


@pytest.mark.parametrize("words", [
    "how are you", "kaia how are you doing today?", "what have you been up to", "what did you do last night",
    "how was your day", "hey, what are you up to?", "wyd", "how's your weekend going",
    "status kaia", "Status kaia", "kaia status", "status?", "Kaia, status",
])
def test_a_status_question_gets_her_real_day(day, words):
    now = at("2026-12-06 10:00")
    kaia_day.record("radio", "recorded E11 on 14410 kHz", now=now - 7 * 3600)
    note = kaia_day.status_note(words, now)
    assert note.startswith("[they want to hear how you are") and "you recorded E11 on 14410 kHz" in note


def test_asked_in_passing_only_her_day_is_given(day):
    """The rest of the message sets its own size."""
    now = at("2026-12-06 10:00")
    kaia_day.record("radio", "recorded E11", now=now - 7 * 3600)
    note = kaia_day.status_note("how are you? my server caught fire last night and i need ideas", now)
    assert note.startswith("[your day, from your own record: ") and "you recorded E11" in note


@pytest.mark.parametrize("words", ["how are you supposed to fix this", "how are you going to do that",
                                   "what is up with the server", "tell me about neuromancer", "i'm doing well",
                                   "status of the build kaia", "what's the server status"])
def test_other_messages_get_no_note(day, words):
    now = at("2026-12-06 10:00")
    kaia_day.record("radio", "recorded E11", now=now - 3600)
    assert kaia_day.status_note(words, now) == ""


def test_with_nothing_done_no_day_is_claimed(day, monkeypatch):
    import utils.core.kaia_reading as reading
    monkeypatch.setattr(reading, "progress_line", lambda: "")
    now = at("2026-12-06 10:00")
    assert kaia_day.status_note("how are you", now) == "[they want to hear how you are: a line or two.]"
    assert kaia_day.status_note("how are you? the server caught fire", now) == ""


def test_her_own_days_are_told_to_her_as_hers(day):
    now = at("2026-12-06 10:00")
    kaia_day.record("dream", "dreamed on my own days", now=now - 6 * 3600)
    assert "you dreamed on your own days" in kaia_day.status_note("how are you", now)


def test_the_status_note_leaves_out_who_came_back(day):
    now = at("2026-12-06 10:00")
    kaia_day.record("return", "saw someone come back after 9 days away", people=("Starkind",), now=now - 600)
    kaia_day.record("art", 'made a piece called "echo"', now=now - 900)
    note = kaia_day.status_note("how are you", now)
    assert "came back" not in note and "Starkind" not in note and "echo" in note


@pytest.mark.parametrize("path, title, people", [
    ("books/Book - Snow Crash by Neal Stephenson.md", "Snow Crash by Neal Stephenson", ()),
    ("user_logs/Starkind_519557167779676160/interactions_202611_archive.md", "old conversations", ("Starkind",)),
    ("news/archive/news_brief_20261027.md", "the news from 27 October", ()),
    ("transcripts/Transcript - Linux Update October 2026.md", "Linux Update October 2026", ()),
    ("/srv/kaia/knowledge_base/user_logs/Ekco_177011971818782721/interactions_202610_archive.md",
     "old conversations", ("Ekco",)),
    ("interactions_20261202.md", "old conversations", ()),
    ("news/tech/tech_digest_20260927.md", "the tech digest from 27 September", ()),
    ("philosophy/Philosophy - Shinto Cyberpunk and Techno Animism.md", "Shinto Cyberpunk and Techno Animism", ()),
    ("kaia_dreams/dream_20261206_033651_interactions_202610_archive.md", "one of your old dreams", ()),
])
def test_a_dream_names_its_source_plainly(path, title, people):
    assert kaia_day.source_title(path) == (title, people)


def test_a_kept_recording_is_part_of_her_day_once(day, tmp_path, monkeypatch):
    from utils.radio import log as radio_log
    monkeypatch.setattr(radio_log, "log_path", lambda: tmp_path / "log.json")
    monkeypatch.setattr(radio_log, "prune_clips", lambda: None)
    entry = {"id": "x1", "kind": "numbers", "station": "E11", "khz": 14410.0,
             "receiver_location": "Heppen, Limburg, Belgium"}
    radio_log.add(entry)
    radio_log.add(dict(entry, posted=True))          # the same recording, written again
    lines = [json.loads(r) for r in day.read_text().splitlines()]
    assert [r["line"] for r in lines] == ["recorded E11 on 14410 kHz, through a receiver in Heppen, Limburg, Belgium"]


def test_the_scanner_night_comes_from_its_own_ledger(monkeypatch):
    import types
    rows = [{"freq_hz": 146_860_000, "kind": "voice", "ts": 100.0},
            {"freq_hz": 146_860_000, "kind": "data", "ts": 200.0},
            {"freq_hz": 460_575_000, "kind": "voice", "ts": 300.0}]
    monkeypatch.setattr(kaia_day, "_scanner_ledger", lambda: types.SimpleNamespace(catches_since=lambda ts: rows))
    e = kaia_day._scanner_night(400.0, 12)
    assert e.kind == "scanner" and e.ts == 300.0
    assert e.line == "heard the scanner catch 3 transmissions, 2 of them voice, busiest on 146.8600 MHz"


# ── her thoughts about her own day ───────────────────────────────────

def test_a_quiet_room_lets_her_think_about_her_own_day_once(day, tmp_path, monkeypatch):
    import asyncio
    from utils.core.kaia_monologue import InnerMonologue

    class _Ollama:
        def __init__(self):
            self.prompts = []

        async def chat(self, **kwargs):
            self.prompts.append(kwargs["messages"][0]["content"])
            return {"message": {"content": "that numbers station sat with me longer than i expected."}}

    monkeypatch.setattr(InnerMonologue, "LOG_PATH", tmp_path / "monologue.jsonl")
    now = __import__("time").time()
    kaia_day.record("radio", "recorded E11 on 14410 kHz", now=now - 3600)
    m = InnerMonologue()
    ollama = _Ollama()

    def think():
        m._last_generated = 0
        return asyncio.run(m.generate_thought(channel_memory={}, bot_state=object(),
                                              ollama_client=ollama, chat_model="test-model"))

    assert think() == "that numbers station sat with me longer than i expected."
    assert "an hour ago, you recorded E11 on 14410 kHz." in ollama.prompts[0]
    row = json.loads((tmp_path / "monologue.jsonl").read_text())
    assert row["source"] == "own_life" and row["about"].startswith("radio:")
    assert think() is None and len(ollama.prompts) == 1      # already thought about, nothing new


def test_the_status_note_goes_beside_the_message(day):
    from utils.core import grounding_notes as g
    now = at("2026-12-06 10:00")
    kaia_day.record("art", 'made a piece called "echo"', now=now - 600)
    notes = g.notes_for("hey kaia, how are you?", has_picture=False, tried_pictures=True, given="", now=now)
    assert 'just now, you made a piece called "echo"' in notes
    assert "echo" not in g.notes_for("draw me something", has_picture=False, tried_pictures=True,
                                     given="", now=now)


# ── speaking first about her own day ─────────────────────────────────

def test_she_brings_up_something_she_did_once(day, tmp_path, monkeypatch):
    import time as _time
    import utils.core.kaia_proactive as proactive
    from utils.core.kaia_proactive import ProactiveEngine
    log = tmp_path / "proactive_topics.json"
    monkeypatch.setattr(proactive, "DIVERSITY_LOG_PATH", str(log))
    engine = ProactiveEngine.__new__(ProactiveEngine)
    now = _time.time()
    kaia_day.record("art", 'made a piece called "echo"', now=now - 600)

    context, source, cid = engine._get_own_experience()
    assert source == "own_experience" and context == 'just now, you made a piece called "echo".'
    log.write_text(json.dumps({"history": [{"timestamp": now, "source": source, "content_id": cid}]}))
    assert engine._get_own_experience() is None                # said once; nothing new to say


def test_nothing_done_means_nothing_to_bring_up(day, tmp_path, monkeypatch):
    import utils.core.kaia_proactive as proactive
    monkeypatch.setattr(proactive, "DIVERSITY_LOG_PATH", str(tmp_path / "p.json"))
    engine = proactive.ProactiveEngine.__new__(proactive.ProactiveEngine)
    kaia_day.record("return", "saw someone come back after 9 days away", people=("Lune",))
    assert engine._get_own_experience() is None


def test_one_record_is_named_and_no_dash_reaches_her(day):
    now = at("2026-12-06 10:00")
    day.write_text(json.dumps({"type": "creation", "kind": "music", "ts": now - 600,
                               "detail": {"minutes": 2.2, "records": ["Dirty Vegas — Days Go By"]}}) + "\n")
    [e] = kaia_day.recent(24, now)
    assert e.line == "played Days Go By by Dirty Vegas for 2 minutes" and "—" not in e.line


# ── what she will do next ────────────────────────────────────────────

@pytest.fixture
def schedule(day, monkeypatch):
    """Her book, the settings and her letter's record, pinned."""
    import utils.radio.fetch as fetch
    from utils.core import kaia_letter, kaia_reading, unprompted
    from utils.infrastructure.system.yaml_config import config
    monkeypatch.setattr(kaia_day, "plans", PLANS)
    values = {"features.dream_mode_enabled": True, "dream_mode.read_a_book": True,
              "dream_mode.schedule_start_hour": 3, "unprompted.letter_time": "11:00",
              "unprompted.letter_weekday": 6}
    monkeypatch.setattr(config, "get", lambda key, default=None: values.get(key, default))
    monkeypatch.setattr(kaia_reading, "reading_now", lambda: "Neuromancer by William Gibson")
    monkeypatch.setattr(kaia_reading, "progress_line", lambda: (
        "you're partway through Neuromancer by William Gibson (about 40%), reading a little each night"))
    letter = {"on": True, "last": 0.0}
    monkeypatch.setattr(unprompted, "source_enabled", lambda source: letter["on"] if source == "letter" else True)
    monkeypatch.setattr(fetch, "read_cache", lambda name: {"last_posted": letter["last"]} if name == kaia_letter.STATE else {})
    return values, letter


def _read_last_night(now):
    kaia_day.record("book", "read on in Neuromancer by William Gibson, about 40% through",
                    detail={"book": "Neuromancer by William Gibson"}, now=now - 17 * 3600)


def test_how_are_you_says_what_she_will_really_do_next(schedule):
    now = at("2026-12-12 20:00")                                  # a Saturday evening
    _read_last_night(now)
    note = kaia_day.status_note("how are you", now)
    assert ("next, from your own schedule: tonight you'll read on in Neuromancer by William Gibson; "
            "tomorrow at 11:00 am you're due to write your weekly letter.") in note


def test_before_the_dream_it_is_later_tonight_and_the_letter_is_today(schedule):
    now = at("2026-12-13 01:00")
    assert PLANS(now) == ["later tonight you'll read on in Neuromancer by William Gibson",
                          "today at 11:00 am you're due to write your weekly letter"]


def test_a_letter_already_written_or_days_away_is_not_said(schedule):
    _, letter = schedule
    letter["last"] = at("2026-12-13 11:05")
    assert PLANS(at("2026-12-13 12:00")) == ["tonight you'll read on in Neuromancer by William Gibson"]
    letter["last"] = 0.0
    assert PLANS(at("2026-12-14 20:00")) == ["tonight you'll read on in Neuromancer by William Gibson"]
    assert PLANS(at("2026-12-13 14:30")) == ["tonight you'll read on in Neuromancer by William Gibson"]


def test_the_book_is_not_said_twice(schedule):
    note = kaia_day.status_note("how are you", at("2026-12-12 20:00"))       # nothing read in the last day
    assert "reading a little each night" in note and "you'll read on" not in note
    assert "tomorrow at 11:00 am you're due to write your weekly letter" in note


def test_nothing_that_will_not_run_is_promised(schedule):
    values, letter = schedule
    values["dream_mode.read_a_book"] = False
    letter["on"] = False
    assert PLANS(at("2026-12-12 20:00")) == []
    values["dream_mode.read_a_book"] = True
    values["features.dream_mode_enabled"] = False
    assert PLANS(at("2026-12-12 20:00")) == []


def test_what_she_has_already_told_is_not_told_again(day, monkeypatch):
    """Every check-in for two weeks was "reading rucker again"."""
    import utils.core.kaia_reading as reading
    from utils.core import grounding_notes as g
    monkeypatch.setattr(reading, "progress_line", lambda: "you're partway through Postsingular by Rudy Rucker (about 13%)")
    now = at("2026-12-06 10:00")
    kaia_day.record("book", "read on in Postsingular by Rudy Rucker, about 13% through", now=now - 7 * 3600)
    kaia_day.record("radio", "recorded E11 on 14410 kHz", now=now - 8 * 3600)
    fresh = kaia_day.status_note("status kaia", now)
    assert "Rucker" in fresh and "E11" in fresh
    again = kaia_day.status_note("status kaia", now, told="reading rucker again, the usual distraction.")
    assert "Rucker" not in again and "Postsingular" not in again and "E11" in again
    # the answer left out of the shown history still counts as told
    kept = [{"role": "user", "content": "Ekco: status kaia"}, {"role": "assistant", "content": "reading rucker again."}]
    note = g.notes_for("status kaia", has_picture=False, tried_pictures=True, given="", now=now,
                       history=[], said_lately=kept)
    assert "E11" in note and "Rucker" not in note


@pytest.mark.parametrize("line,told,known", [
    ("played 7 records for 20 minutes, starting with The Hand That Feeds by Nine Inch Nails", "played some Nine Inch Nails", True),
    ("recorded E11 on 14410 kHz", "i read a little and played records", False),
    ("read on in Postsingular by Rudy Rucker", "rucker's good company", True),
    ("read on in Postsingular by Rudy Rucker", "", False),
])
def test_a_thing_is_told_when_its_name_was_said(line, told, known):
    assert kaia_day.already_told(line, told) is known


@pytest.mark.parametrize("words,only", [
    ("status kaia", True), ("status kaia, how are you", True), ("Speaking of checking in, how are you kaia", True),
    ("hey kaia, what have you been up to lately?", True), ("what did you do last night", True),
    ("how are you, did the storm take the fence out", False), ("how are you kaia? what was that book about ships", False),
    ("nice mix kaia", False), ("status of the build kaia", False),
])
def test_a_check_in_asks_nothing_else(words, only):
    """One that does still searches her memory for the rest of it."""
    assert kaia_day.is_check_in(words) is only


def test_a_check_in_looks_nothing_up_and_keeps_her_state():
    """"status kaia" got the bare persona, without her mood or the hour; "status
    kaia, how are you" got the log of the last one, and repeated it."""
    import asyncio
    import types
    from unittest.mock import AsyncMock, patch
    from utils.core import message_processor as mp
    looked = []

    class Processor(mp.MessageProcessor):
        def __init__(self):
            self.personalization_engine = types.SimpleNamespace(get_user_traits=AsyncMock(return_value={}))
            self.config = types.SimpleNamespace(rag_top_k=5, news_auto_trigger=False)
            self.rag = types.SimpleNamespace(retrieve=None)
            self.bot_state, self.bot = None, None

        async def run_rag(self, *a, **k):
            looked.append(a)
            return []

    def turn(words):
        return types.SimpleNamespace(
            message=types.SimpleNamespace(author=types.SimpleNamespace(display_name="Ekco"), channel=None), author_id=1,
            author_name="Ekco", own_words=words, sanitized_content=words, pointed_at=None, replies_to_her=False,
            parent_context=None, shows_picture=False, fast_intent_strategy=None, intent=None, category="general",
            channel_id=1)

    async def keys(words):
        with patch.object(mp, "load_persona_async", AsyncMock(return_value="p")):
            tasks, *_ = await Processor()._setup_retrieval_tasks(turn(words))
            await asyncio.gather(*tasks.values())
        return set(tasks)
    assert asyncio.run(keys("status kaia")) == {"persona", "traits"} and not looked
    assert "rag" in asyncio.run(keys("how are you, did the storm take the fence out")) and looked


def test_a_dream_on_old_conversations_names_the_person_not_the_folder():
    from utils.core import kaia_day
    logs = "knowledge_base/user_logs/"
    assert kaia_day.source_title(logs + "Tenno_Henka_123456789012345678/interactions_20261212.md")[1] == ("Tenno Henka",)
    assert kaia_day.source_title(logs + "Ekco_123456789012345678/interactions_20261212.md")[1] == ("Ekco",)


def _creation(made, ts, **detail):
    title = detail.pop("title", "a records set")
    return json.dumps({"type": "creation", "kind": made, "title": title, "ts": ts,
                       "summary": detail.pop("summary", ""), "detail": detail}) + "\n"


def test_she_looks_back_on_what_she_played_and_made(day):
    now = at("2026-12-18 03:30")
    day.write_text(
        _creation("music", now - 7200, kind="records", minutes=19.5, listeners=["Ekco"],
                  records=["Air — La Femme", "French 79 — Hometown"])
        + _creation("art", now - 3600, title="cipher", requested_by="Ekco",
                    summary='[i made a piece called "cipher". rings pulling inwards.]'))
    text, people = kaia_day.looking_back(0.0, now)
    assert people == ("Ekco",)
    assert "you played a set: La Femme by Air, Hometown by French 79. Ekco listened." in text
    assert 'you made a picture called "cipher" for Ekco. what you said of it: rings pulling inwards.' in text
    assert text.index("La Femme") < text.index("cipher")                    # in the order it happened


def test_she_looks_back_only_as_far_as_the_last_time(day):
    now = at("2026-12-18 03:30")
    day.write_text(_creation("music", now - 40 * 3600, records=["Air — La Femme", "French 79 — Hometown"]))
    assert kaia_day.looking_back(0.0, now)
    assert kaia_day.looking_back(now - 24 * 3600, now) is None
    assert kaia_day.looking_back(0.0, now + 60 * 3600) is None              # past the window


def test_dreams_books_and_a_look_around_are_nothing_to_look_back_on(day):
    now = at("2026-12-18 03:30")
    for kind, line in (("dream", "dreamed on old conversations"), ("book", "read on in Snow Crash"),
                       ("look", "looked around the room through the webcam")):
        kaia_day.record(kind, line, now=now - 600)
    assert kaia_day.looking_back(0.0, now) is None


def test_a_long_set_is_not_read_out_whole(day):
    now = at("2026-12-18 03:30")
    day.write_text(_creation("music", now - 600, records=[f"Artist {i} — Track {i}" for i in range(40)]))
    text, _ = kaia_day.looking_back(0.0, now)
    assert "Track 11 by Artist 11, and 28 more" in text and "Track 12" not in text


def test_what_she_wrote_about_a_reading_is_found_by_its_time(tmp_path):
    ts = time.mktime(time.strptime("20261219_034311", "%Y%m%d_%H%M%S"))
    folder = tmp_path / "kaia_dreams" / "books"
    folder.mkdir(parents=True)
    (folder / "dream_20261219_034310_Book.md").write_text(
        "---\ntitle: x\n---\n## Source Fragment\nthe text she read.\n\n## Kaia's Reflection\n"
        "The cuttlefish stayed with me. " + "He trades sculptures for orphids. " * 30, encoding="utf-8")
    book = kaia_day.Experience(ts, "book", "read on in Postsingular")
    left = kaia_day.left_with(book, kb=str(tmp_path))
    assert left.startswith("The cuttlefish stayed with me.") and left.endswith("orphids.") and len(left) <= 420
    # Consolidating files the night's reflections away; they were still hers.
    page = next((tmp_path / "kaia_dreams").glob("*/dream_*.md"))
    filed = tmp_path / ".dream_archive" / page.parent.name / page.name
    filed.parent.mkdir(parents=True)
    page.rename(filed)
    assert kaia_day.left_with(book, kb=str(tmp_path)) == left
    assert kaia_day.left_with(kaia_day.Experience(ts + 60, "book", "read on"), kb=str(tmp_path)) == ""
    assert kaia_day.left_with(kaia_day.Experience(ts, "set", "played records"), kb=str(tmp_path)) == ""


def test_a_passing_thought_is_given_what_was_in_the_set(tmp_path, monkeypatch):
    from utils.core.kaia_monologue import InnerMonologue
    monkeypatch.setattr(InnerMonologue, "LOG_PATH", tmp_path / "monologue.jsonl")
    played = kaia_day.Experience(1_800_000_000.0, "set", "played 2 records for 9 minutes", ("Ekco",),
                                 {"records": ["New Order \u2014 Blue Monday", "Republica \u2014 Ready to Go"]})
    monkeypatch.setattr(kaia_day, "highlights", lambda *a, **k: [played])
    _key, fact = InnerMonologue()._own_life_pick(played.ts + 60)
    assert "Blue Monday by New Order, Ready to Go by Republica. Ekco listened" in fact


def test_what_she_read_is_brought_up_with_what_she_wrote_about_it(day, tmp_path, monkeypatch):
    """From "you read lost signals" alone she made up what the thing was."""
    import utils.core.kaia_proactive as proactive
    monkeypatch.setattr(proactive, "DIVERSITY_LOG_PATH", str(tmp_path / "p.json"))
    engine = proactive.ProactiveEngine.__new__(proactive.ProactiveEngine)
    now = time.time()
    kaia_day.record("dream", "dreamed on Lost Signals", now=now - 600)
    monkeypatch.setattr(kaia_day, "left_with", lambda e, **kw: "")
    assert engine._get_own_experience() is None                # nothing came of it, so nothing to tell
    monkeypatch.setattr(kaia_day, "left_with", lambda e, **kw: "a station nobody answers is still a voice.")
    context, _, _ = engine._get_own_experience()
    assert "Lost Signals" in context and "a station nobody answers is still a voice." in context
