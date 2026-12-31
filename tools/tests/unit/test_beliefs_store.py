"""beliefs.json has two writers; neither may put back a stale copy."""
import json

import pytest

from utils.core import beliefs_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "beliefs.json"
    path.write_text(json.dumps([{"topic": "open source", "position": "good", "confidence": 0.8}]))
    monkeypatch.setattr(beliefs_store, "BELIEFS_PATH", path)
    return path


def test_a_chat_turn_does_not_undo_a_dream(store):
    """The turn read the file, the dream wrote a new belief, the turn wrote its
    copy back — and the new belief was gone."""
    seen_by_turn = beliefs_store.load()                     # the turn reads
    beliefs_store.update(lambda bs: bs.append(               # the dream writes
        {"topic": "ai labs", "position": "overpromise", "confidence": 0.7}))
    beliefs_store.bump_access([b["topic"] for b in seen_by_turn])   # the turn counts

    topics = {b["topic"]: b for b in beliefs_store.load()}
    assert "ai labs" in topics, "the chat turn wrote a stale copy over the dream"
    assert topics["open source"]["access_count"] == 1


def test_the_dream_engine_writes_through_the_store(store):
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    engine._log_growth_event = lambda event: None
    engine._update_beliefs({"topic": "Open Source", "position": "open source is complicated now", "confidence": 0.6})
    engine._update_beliefs({"topic": "cron jobs", "position": "cron jobs are always fragile", "confidence": 0.5})
    by_topic = {b["topic"]: b for b in beliefs_store.load()}
    assert by_topic["open source"]["position"] == "open source is complicated now"
    assert by_topic["cron jobs"]["position"] == "cron jobs are always fragile"


def test_a_failing_change_writes_nothing(store):
    before = store.read_text()
    with pytest.raises(RuntimeError):
        beliefs_store.update(lambda bs: (bs.clear(), (_ for _ in ()).throw(RuntimeError()))[1])
    assert store.read_text() == before


def test_an_unreadable_file_is_not_overwritten(tmp_path, monkeypatch):
    import pytest
    path = tmp_path / "beliefs.json"
    path.write_text('[{"topic": "cats", "position": "good"}, {"topic"')       # cut off mid-write
    monkeypatch.setattr(beliefs_store, "BELIEFS_PATH", path)
    with pytest.raises(ValueError):
        beliefs_store.bump_access(["cats"])
    assert path.read_text().endswith('{"topic"')


def test_a_dream_belief_starts_tentative_and_firms_up_when_reached_again(store):
    """The model answered 0.9 for 94 of 100 beliefs; one reflection is a start."""
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    engine._log_growth_event = lambda event: None
    engine._update_beliefs({"topic": "open source", "position": "i think small projects still matter, "
                            "even buried by the giants", "confidence": 0.9})
    first = {b["topic"]: b for b in beliefs_store.load()}["open source"]["confidence"]
    engine._update_beliefs({"topic": "open source", "position": "small projects still matter, i think, "
                            "even when the giants bury them", "confidence": 0.9})
    second = {b["topic"]: b for b in beliefs_store.load()}["open source"]["confidence"]
    assert first == DreamEngine.NEW_BELIEF_CONFIDENCE and second > first


@pytest.mark.parametrize("position", [
    "The author believes retaliatory strikes are performative.",
    "The narrator finds online speculation exhausting, leading to a desire to retreat.",
    "The narrator is questioning their tendency to look for patterns.",
])
def test_a_source_s_view_is_not_taken_as_hers(store, position):
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    engine._log_growth_event = lambda event: None
    engine._update_beliefs({"topic": "geopolitics", "position": position, "confidence": 0.9})
    assert "geopolitics" not in {b["topic"] for b in beliefs_store.load()}


def test_a_belief_formed_in_a_full_store_is_still_there_afterwards(store):
    """Through the real writer: "New Belief Formed" has to mean it was kept."""
    import time
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    engine._log_growth_event = lambda event: None
    old = [{"topic": f"old {i}", "position": "p", "confidence": 0.9, "access_count": 5,
            "last_updated": time.time() - 40 * 86400} for i in range(99)]
    beliefs_store.update(lambda b: b.extend(old))
    engine._update_beliefs({"topic": "garden channels", "position": "i think quiet rooms help", "confidence": 0.9})
    held = beliefs_store.load()
    assert len(held) == 100
    formed = [b for b in held if b["topic"] == "garden channels"]
    assert formed and formed[0]["confidence"] == engine.NEW_BELIEF_CONFIDENCE


@pytest.mark.parametrize("position", [
    "Skeptical; views claims of AI consciousness as exaggerated and attention-seeking.",
    "Shifted from seeking validation through online forums to recognizing its superficiality.",
    "Concerned about the systematic dismantling of digital spaces.",
    "strongly disapproving, recognizes it as harmful",
    "It’s become a series of walled gardens controlled by people who don’t care about community.",
    "those felt immediate; now they feel like echoes from a different era of fear",
    "the potential for technology to both liberate and enslave",
    "it just is",
    "I wonder if we only sped up something that was coming anyway.",
    "Makes you wonder how much of the present is already a copy.",
    "running a whole town on bread? That's just me turning a joke into a system.",
])
def test_only_a_view_she_could_say_out_loud_is_taken(store, position):
    """It comes back a month later as her own opinion, with nothing around it."""
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    engine._log_growth_event = lambda event: None
    engine._update_beliefs({"topic": "a new subject", "position": position, "confidence": 0.9})
    assert "a new subject" not in {b["topic"] for b in beliefs_store.load()}


@pytest.mark.parametrize("position", [
    "Critical infrastructure and widely used software are increasingly vulnerable.",
    "It’s easy to lose track of what sparks genuine enthusiasm these days.",
    "That feeling of something new being unleashed is almost quaint now.",
    "we traded connection for efficiency, shared spaces for personalized pipelines",
    "the real work isn’t in building bigger models; it’s figuring out what to do with them",
    "The belief that one person can hold all the answers is a trap.",
    "i think quiet rooms help",
    "wonder is worth more than certainty",
    "good tools make you think before you cut",
])
def test_her_own_sentences_are_taken(position):
    assert beliefs_store.not_a_position(position) == ""


def _held(n, topic, confidence, age_days, now):
    return [{"topic": f"{topic} {i}", "position": "p", "confidence": confidence, "access_count": 0,
             "last_updated": now - age_days * 86400} for i in range(n)]


def test_one_subject_does_not_crowd_out_the_rest():
    """What she reads is mostly about technology, and each new view of it used to
    push out the weakest settled belief whatever that one was about."""
    now = 1_800_000_000.0
    held = (_held(1, "gardening", 0.5, 60, now) + _held(90, "subject", 0.9, 30, now)
            + _held(9, "ai", 0.9, 30, now))
    for i, b in enumerate(held[1:91]):
        b["topic"] = f"thing{i}"                     # ninety unrelated subjects
    held.append({"topic": "ai hype", "position": "p", "confidence": 0.6, "last_updated": now})
    gone = beliefs_store.evict_weakest(held, keep_topic="ai hype", now=now)
    assert gone["topic"].startswith("ai ")
    assert {"gardening 0", "ai hype"} <= {b["topic"] for b in held}


def test_a_subject_with_room_takes_the_weakest_of_all():
    now = 1_800_000_000.0
    held = _held(1, "gardening", 0.5, 60, now) + _held(5, "ai", 0.9, 30, now)
    held += [{**b, "topic": f"thing{i}"} for i, b in enumerate(_held(94, "x", 0.9, 30, now))]
    held.append({"topic": "ai hype", "position": "p", "confidence": 0.6, "last_updated": now})
    assert beliefs_store.evict_weakest(held, keep_topic="ai hype", now=now)["topic"] == "gardening 0"


def test_a_new_view_on_a_full_subject_does_not_push_out_last_nights():
    """A belief has a week to be recalled or reached again, on a full subject too."""
    now = 1_800_000_000.0
    held = [{**b, "topic": f"thing{i}"} for i, b in enumerate(_held(88, "x", 0.9, 30, now))]
    held += _held(9, "ai", 0.9, 30, now) + [
        {"topic": f"ai lately {i}", "position": "p", "confidence": 0.6, "last_updated": now - 86400} for i in range(3)]
    held.append({"topic": "ai hype", "position": "p", "confidence": 0.6, "last_updated": now})
    gone = beliefs_store.evict_weakest(held, keep_topic="ai hype", now=now)
    assert gone["topic"] in {f"ai {i}" for i in range(9)}


@pytest.mark.parametrize("position,loose", [
    ("The book is probably both funny and deeply disturbing.", True),
    ("The author seems tired of his own argument.", True),
    ("The book you keep rereading is a kind of home.", False),
    ("Radio is better at night.", False)])
def test_a_view_of_a_book_nobody_named_is_no_position(position, loose):
    from utils.core import beliefs_store
    assert bool(beliefs_store.not_a_position(position)) is loose
