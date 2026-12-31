"""Episodes: what happened with whom, kept only when the day's messages show it."""
import asyncio
import json
import types
from datetime import datetime
from pathlib import Path

import pytest

from utils.core import kaia_episodes as ep
from utils.core import memory_anchors as ma


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


NOW = at("2026-12-06 03:30")

STARKIND_DAY = """---
summary: x
---

[2026-12-05 20:01:00] Starkind: kaia look, nala fell asleep on the router again
[2026-12-05 20:01:05] Kaia: she's picked the warmest spot in the flat.
[2026-12-05 20:03:10] Starkind: the router is at 61 degrees, she loves it
[2026-12-05 20:03:15] Kaia: 61 is a good heater for a cat.
[2026-12-05 20:05:00] Starkind: can you play something calm later
[2026-12-05 20:05:04] Kaia: i'll put a quiet set on tonight.
"""


@pytest.fixture
def logs(tmp_path, monkeypatch):
    root = tmp_path / "user_logs"
    (root / "Starkind_519557167779676160").mkdir(parents=True)
    (root / "Starkind_519557167779676160" / "interactions_20261205.md").write_text(STARKIND_DAY)
    (root / "Jimjam_103939159357399040").mkdir()
    (root / "Jimjam_103939159357399040" / "interactions_20261205.md").write_text(
        "[2026-12-05 21:00:00] Jimjam: hi\n[2026-12-05 21:00:02] Kaia: hey.\n")
    (root / "Kaia-Autonomous_channel_1462239450691145924").mkdir()
    (root / "social_bluesky_someone.bsky.social").mkdir()
    (root / "Lune_795189031674970132").mkdir()
    (root / "Lune_795189031674970132" / "interactions_20261201.md").write_text(STARKIND_DAY.replace("Starkind", "Lune"))
    monkeypatch.setattr(ep, "LOGS", root)
    monkeypatch.setattr(ma, "ANCHORS_PATH", str(tmp_path / "anchors.json"))
    return root


def test_only_people_she_really_talked_with_today(logs):
    people = ep.people_today(NOW)
    assert [(uid, name) for uid, name, _ in people] == [("519557167779676160", "Starkind")]
    turns = people[0][2]
    assert turns[0][1:] == ("Starkind", "kaia look, nala fell asleep on the router again") and len(turns) == 6


GOOD = {"theme": "nala router", "text": "starkind showed me nala asleep on the router, at 61 degrees.",
        "quote": "nala fell asleep on the router again"}


def _turns(logs):
    return ep.day_turns(logs / "Starkind_519557167779676160", NOW)


def test_an_episode_the_messages_show_is_kept(logs):
    kept = ep.check(GOOD, _turns(logs), {"starkind", "jimjam", "lune"})
    assert {k: v for k, v in kept.items() if k not in ("at", "who")} == GOOD
    assert (kept["who"], kept["at"]) == ("Starkind", at("2026-12-05 20:01"))


ASTRONOMY = [(1.0, "Ada", "What are you reading?"), (2.0, "Kaia", "Try this book about astronomy.")]


@pytest.mark.parametrize("text, quote, who", [
    ("Ada asked for book recommendations.", "Try this book about astronomy.", None),    # her line, not Ada's
    ("Ada asked for book recommendations.", "What are you reading?", None),            # nor what Ada asked for
    ("Ada asked me what I was reading.", "What are you reading?", "Ada"),
    ("I told Ada to try a book about astronomy.", "What are you reading?", None),
    ("I told Ada to try a book about astronomy.", "Try this book about astronomy.", "Kaia"),
])
def test_who_did_it_is_who_said_the_line(text, quote, who):
    kept = ep.check({"theme": "books", "text": text, "quote": quote, "names": ["Ada"]}, ASTRONOMY, set())
    assert (kept and kept["who"]) == who


def test_a_day_ends_at_now_and_a_message_is_read_whole(logs):
    folder = logs / "Starkind_519557167779676160"
    (folder / "interactions_20261206.md").write_text(
        "[2026-12-06 02:00:00] Starkind: about the cabin.\n\nthe roof is done, by the way.\n"
        "[2026-12-06 02:00:00] Kaia: good.\n\n[2026-12-06 14:00:00] Starkind: tomorrow's news\n", encoding="utf-8")
    said = [t for _, _, t in ep.day_turns(folder, NOW)]
    assert "about the cabin. the roof is done, by the way." in said and "tomorrow's news" not in said


@pytest.mark.parametrize("change", [
    {"quote": "nala knocked the router off the shelf"},               # a line nobody wrote
    {"quote": "nala"},                                                 # too short to show anything
    {"text": "starkind showed me nala asleep on the router, at 75 degrees."},   # a number not said
    {"text": "starkind and lune showed me nala asleep on the router."},         # someone not there
    {"text": "starkind said \"nala is a menace\" about the router."},           # a quote not said
    {"text": "starkind's need for the cat on the router is a coping mechanism."},   # a diagnosis
    {"theme": ""},
    {"text": "Starkind said Donald Trump showed me nala asleep on the router."},   # a name nobody wrote
    {"names": ["Donald Trump"]},                                                  # listed, not in the messages
])
def test_an_episode_with_anything_the_messages_dont_show_is_dropped(logs, change):
    assert ep.check(dict(GOOD, **change), _turns(logs), {"starkind", "jimjam", "lune"}) is None


class _Ollama:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    async def chat(self, **kwargs):
        self.prompts.append(kwargs["messages"][0]["content"])
        assert kwargs["keep_alive"] == -1 and kwargs["format"] == "json"
        return {"message": {"content": json.dumps(self.reply)}}


def test_the_night_keeps_true_episodes_as_anchors_for_that_person(logs, monkeypatch):
    monkeypatch.setattr(ep, "_known_names", lambda: {"starkind", "jimjam", "lune"})
    bad = dict(GOOD, theme="router fire", quote="the router caught fire")
    ollama = _Ollama({"episodes": [GOOD, bad]})
    ctx = types.SimpleNamespace(config=types.SimpleNamespace(chat_model="test-model"), ollama_client=ollama)

    assert asyncio.run(ep.nightly(ctx, now=NOW)) == 1
    assert len(ollama.prompts) == 1 and "Starkind: can you play something calm later" in ollama.prompts[0]
    [anchor] = json.loads(open(ma.ANCHORS_PATH).read())
    assert anchor["kind"] == "episode" and anchor["user_id"] == "519557167779676160"
    assert anchor["user_name"] == "Starkind" and anchor["theme"] == "nala router"
    assert anchor["happened_at"] == at("2026-12-05 20:01")

    found = ma.find_matching_anchors("is nala still sleeping on the router?", user_id="519557167779676160")
    assert found and found[0]["kind"] == "episode"
    assert ma.find_matching_anchors("is nala still sleeping on the router?", user_id="1") == []


def test_an_episode_is_recalled_as_what_happened(monkeypatch):
    monkeypatch.setattr(ma.time, "time", lambda: NOW + 7 * 3600)
    line = ma.format_anchor_injection({"kind": "episode", "theme": "nala router", "user_name": "Starkind",
                                        "anchor_text": GOOD["text"], "happened_at": at("2026-12-05 20:01"),
                                        "created_at": NOW, "weight": 0.8})
    assert line.startswith('[something that happened yesterday evening: "starkind showed me nala')
    assert 'degrees". if it connects' in line


def test_a_model_failure_skips_the_person_and_keeps_nothing(logs, monkeypatch):
    class _Broken:
        async def chat(self, **kwargs):
            return {"message": {"content": "not json"}}
    ctx = types.SimpleNamespace(config=types.SimpleNamespace(chat_model="test-model"), ollama_client=_Broken())
    assert asyncio.run(ep.nightly(ctx, now=NOW)) == 0


def test_names_in_the_messages_are_kept_whatever_their_case(logs):
    ep_ = dict(GOOD, text="Starkind showed me Nala asleep on the router.", names=["Starkind", "Nala"])
    assert ep.check(ep_, _turns(logs), {"starkind"})["text"] == "Starkind showed me Nala asleep on the router."


def test_a_name_in_full_capitals_is_put_as_the_messages_put_it(logs):
    turns = [*_turns(logs), (0.0, "Starkind", "NASA has a McMurdo cam, nala would love it")]
    shouted = dict(GOOD, text="STARKIND showed me NALA, and the NASA camera at MCMURDO.")
    assert ep.check(shouted, turns, {"starkind"})["text"] == (
        "Starkind showed me Nala, and the NASA camera at McMurdo.")
    assert ep.as_written("I told STARKIND's cat about XYZ.", turns) == "I told Starkind's cat about XYZ."


def test_curly_quotes_and_a_possessive_do_not_make_it_untrue(logs):
    turns = _turns(logs)
    got = ep.check({"theme": "nala", "text": "I told them she’s picked Starkind’s warmest spot.",
                    "quote": "she’s picked the warmest spot in the flat.", "names": ["Starkind"]}, turns, {"starkind"})
    assert got and got["text"].startswith("I told them")
    assert ep.check({"theme": "nala", "text": "I told them she’s picked Lune’s warmest spot.",
                     "quote": "she’s picked the warmest spot in the flat."}, turns, set()) is None


@pytest.mark.parametrize("text, kept", [
    ("Starkind shared an image with me.", False), ("Starkind asked me for my thoughts on something.", False),
    ("Starkind asked me for my status.", False), ("Starkind shared a link from X with me.", False),
    ("Starkind shared an image of Nala with me.", True), ("Starkind asked me to play something calm.", True)])
def test_that_something_was_shared_is_no_memory_by_itself(logs, text, kept):
    got = ep.check({"theme": "a thing", "text": text, "quote": "can you play something calm later"}, _turns(logs), set())
    assert bool(got) is kept


@pytest.mark.parametrize("folder, name", [("Tenno_Henka", "Tenno Henka"), ("GnowmaticFlux", "GuardNGnowm")])
def test_someone_is_called_what_their_messages_call_them(tmp_path, monkeypatch, folder, name):
    """A folder's name is not what anybody said, so an episode using it was always dropped."""
    import time
    from datetime import datetime
    now = time.time()
    day = tmp_path / f"{folder}_123456789012345678"
    day.mkdir()
    for n, (who, text) in enumerate([(name, "i finally finished the cabin roof today"), ("Kaia", "how does it look?"),
                                     (name, "crooked, but dry"), (name, "photos tomorrow")]):
        at = datetime.fromtimestamp(now - 600 + n)
        with open(day / f"interactions_{at:%Y%m%d}.md", "a", encoding="utf-8") as f:
            f.write(f"[{at:%Y-%m-%d %H:%M:%S}] {who}: {text}\n")
    monkeypatch.setattr(ep, "LOGS", tmp_path)
    [(_uid, called, turns)] = ep.people_today(now + 1)
    assert called == name and f"you (Kaia) and {name}," in ep.prompt_for(called, turns)
    told = {"theme": "the cabin roof", "text": f"{called} told me they finished the cabin roof.",
            "quote": "i finally finished the cabin roof today", "names": [called]}
    assert ep.check(told, turns, set())


def test_a_long_day_is_read_in_parts_and_its_start_is_not_lost(tmp_path, monkeypatch):
    from datetime import datetime
    now = datetime(2026, 12, 3, 23, 0).timestamp()
    day = tmp_path / "Starkind_123456789012345678"
    day.mkdir()
    lines = [("Starkind" if n % 2 == 0 else "Kaia", f"line number {n} of the talk") for n in range(158)]
    lines[0] = ("Starkind", "i finally finished the cabin roof today")
    (day / "interactions_20261203.md").write_text("".join(
        f"[{datetime.fromtimestamp(now - 9000 + n * 50):%Y-%m-%d %H:%M:%S}] {who}: {text}\n"
        for n, (who, text) in enumerate(lines)), encoding="utf-8")
    monkeypatch.setattr(ep, "LOGS", tmp_path)
    asked, kept = [], []

    async def ask(_ctx, prompt):
        asked.append(prompt)
        if prompt == asked[min(1, len(asked) - 1)] and len(asked) > 1:
            raise ValueError("one part fails by itself, twice")
        return [{"theme": "the cabin roof", "text": "Starkind told me they finished the cabin roof.",
                 "quote": "i finally finished the cabin roof today", "names": ["Starkind"]}] if "cabin roof" in prompt else []
    monkeypatch.setattr(ep, "_ask", ask)
    monkeypatch.setattr(ep, "keep", lambda uid, name, episode: kept.append((name, episode["at"])) or "id")
    assert asyncio.run(ep.nightly(None, now=now)) == 1
    assert kept == [("Starkind", now - 9000)]
    assert len(asked) == 4 and len(set(asked)) == 3, "the part that failed is asked once more"
    assert all(sum(f"line number {n} of" in p for p in set(asked)) == 1 for n in range(1, 158))
    assert ep.parts([]) == [] and ep.parts(list(range(60))) == [list(range(60))]
    assert [len(p) for p in ep.parts(list(range(61)))] == [31, 30]
    assert ep.parts(list(range(500)))[0][0] == 260                  # the latest four runs


def test_a_draft_that_was_cut_off_is_asked_for_again(logs, monkeypatch):
    """"prediction aborted, token repeat limit reached": one unlucky draw, and that
    person's whole day was gone, because no later night looks at it."""
    asked = []

    async def ask(_ctx, prompt):
        asked.append(prompt)
        if len(asked) == 1:
            raise RuntimeError("prediction aborted, token repeat limit reached")
        return [GOOD]

    monkeypatch.setattr(ep, "_ask", ask)
    monkeypatch.setattr(ep, "_known_names", lambda: {"starkind"})
    assert asyncio.run(ep.nightly(None, now=NOW)) == 1 and len(asked) == 2


@pytest.mark.parametrize("claim", [
    "Starkind told me the router was at 6 degrees.",
    "Starkind told me the router was at 61.5 degrees.",
    "Starkind said Arki was asleep on the router.",
    "Starkind said the router was at 61 degrees in Rome.",
])
def test_an_episode_needs_the_whole_number_or_name(logs, claim):
    turns = _turns(logs) + [(NOW, "Starkind", "I picked up a thermometer and some chrome.")]
    assert ep.check(dict(GOOD, text=claim), turns, {"starkind"}) is None


def test_an_episode_cannot_borrow_evidence_from_a_different_part(logs, monkeypatch):
    monkeypatch.setattr(ep, "MAX_PROMPT_LINES", 3)
    monkeypatch.setattr(ep, "_known_names", lambda: {"starkind"})

    async def propose(_ctx, prompt):
        # Only the other half of the day has the quote.
        return [] if GOOD["quote"] in prompt else [GOOD]

    monkeypatch.setattr(ep, "_ask", propose)
    assert asyncio.run(ep.nightly(None, now=NOW)) == 0
    assert not Path(ma.ANCHORS_PATH).exists()


def test_nights_she_was_off_for_are_looked_back_to(logs):
    assert ep.hours_missed("2026-12-05", NOW) == ep.hours_missed("", NOW) == ep.hours_missed("nonsense", NOW) == 24.0
    assert ep.hours_missed("2026-12-04", NOW) == 48.0
    assert ep.hours_missed("2026-10-01", NOW) == 24.0 * ep.MAX_NIGHTS
    later = NOW + 86400                                              # the night after, when the 5th is a day too old
    assert ep.people_today(later) == [] and [n for _, n, _ in ep.people_today(later, 48.0)] == ["Starkind"]
