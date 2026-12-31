"""Memory anchors: matching, the injected line, and concurrent writers."""
import json
import threading
import time

import pytest

import utils.core.memory_anchors as ma


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "anchors.json"
    monkeypatch.setattr(ma, "ANCHORS_PATH", str(path))
    return path


def test_punctuation_does_not_hide_a_match(store):
    ma.save_anchor(None, "loneliness_and_validation",
                   "craving validation, and the loneliness of being unseen.", weight=0.9)
    hits = ma.find_matching_anchors("is validation just a cure for loneliness?")
    assert [a["theme"] for a in hits] == ["loneliness_and_validation"]


def test_an_anchor_tied_to_someone_else_is_not_recalled(store):
    """Recalled in someone else's conversation, a person's anchor is gossip."""
    ma.save_anchor("519557167779676160", "loneliness_and_validation",
                   "craving validation, and the loneliness of being unseen.", weight=0.9, user_name="Starkind")
    words = "is validation just a cure for loneliness?"
    assert ma.find_matching_anchors(words, user_id="177011971818782721") == []
    assert [a["theme"] for a in ma.find_matching_anchors(words, user_id="519557167779676160")] == \
        ["loneliness_and_validation"]


def test_one_shared_word_is_not_a_match(store):
    ma.save_anchor(None, "intellectual humility", "I don't know everything.", weight=0.9)
    assert ma.find_matching_anchors("Tattoos don't get u into heaven?") == []


def test_filler_words_that_miss_the_theme_are_not_a_match(store):
    ma.save_anchor(None, "responsibility & burden",
                   "being a little real about duty", weight=0.9)
    assert ma.find_matching_anchors("it's a little bit like being in a dream") == []


def test_an_anchor_with_no_person_does_not_name_none(store):
    line = ma.format_anchor_injection({"theme": "privacy_erosion",
                                       "anchor_text": "devices as data collection",
                                       "user_name": None})
    assert "None" not in line
    assert "privacy erosion" in line


def test_dream_salience_is_clamped(store):
    ma.save_anchor(None, "nostalgia", "old servers humming", salience=16.8)
    [saved] = json.loads(store.read_text())
    assert saved["salience"] == 1.0


def test_concurrent_saves_keep_every_anchor(store):
    def save(i):
        ma.save_anchor(None, f"theme {i}", f"anchor text number {i}")

    threads = [threading.Thread(target=save, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(json.loads(store.read_text())) == 20


def test_the_cap_evicts_the_weakest_not_the_oldest(tmp_path, monkeypatch):
    import json, time
    monkeypatch.setattr(ma, "ANCHORS_PATH", str(tmp_path / "anchors.json"))
    monkeypatch.setattr(ma, "MAX_ANCHORS", 2)
    old = time.time() - 40 * 86400
    (tmp_path / "anchors.json").write_text(json.dumps([
        {"theme": "boats", "anchor_text": "an old boat she keeps coming back to", "weight": 0.9,
         "salience": 1.0, "created_at": old, "access_count": 6},
        {"theme": "toast", "anchor_text": "a passing remark about toast", "weight": 0.2,
         "salience": 0.1, "created_at": time.time() - 86400}]))
    ma.save_anchor(None, "rain", "rain on a tin roof at night", weight=0.7)
    assert sorted(a["theme"] for a in json.loads((tmp_path / "anchors.json").read_text())) == ["boats", "rain"]


def test_an_updated_anchor_is_dated_by_its_update():
    import time
    anchor = {"theme": "boats", "anchor_text": "x", "created_at": time.time() - 90 * 86400,
              "updated_at": time.time() - 3600}
    assert "earlier today" in ma.format_anchor_injection(anchor)


def test_eviction_spares_the_new_and_keeps_what_she_recalls():
    """Evicting the weakest turned the store over every two weeks, so nothing
    lived long enough to fade."""
    import time
    from utils.core import memory_anchors as ma
    now = time.time()
    old = now - 60 * 86400
    anchors = ([{"anchor_text": f"recalled {i}", "created_at": old, "access_count": 5, "effective_weight": 0.3}
                for i in range(40)]
               + [{"anchor_text": f"never {i}", "created_at": old, "access_count": 0, "effective_weight": 0.9}
                  for i in range(40)]
               + [{"anchor_text": f"new {i}", "created_at": now, "access_count": 0, "effective_weight": 0.2}
                  for i in range(30)])
    anchors = [dict(a, user_id="1") for a in anchors]
    kept = ma._evict(anchors, now)
    assert len(kept) == ma.MAX_ANCHORS
    texts = {a["anchor_text"] for a in kept}
    assert all(f"recalled {i}" in texts for i in range(40))
    assert all(f"new {i}" in texts for i in range(30))


def test_a_faded_anchor_is_offered_as_a_fragment():
    import time
    from utils.core.memory_anchors import format_anchor_injection
    faded = {"theme": "boats", "anchor_text": "we talked about the old wooden boat on the lake at dawn",
             "user_name": "Ekco", "created_at": time.time() - 200 * 86400, "effective_weight": 0.3}
    line = format_anchor_injection(faded)
    assert line.startswith("[faded memory:") and "don't fill in the rest" in line
    assert "at dawn" not in line
    fresh = dict(faded, effective_weight=0.8)
    assert format_anchor_injection(fresh).startswith("[memory anchor:")


@pytest.fixture
def people(monkeypatch):
    from utils.infrastructure.system.bot_state import bot_state
    monkeypatch.setattr(bot_state, "relationships",
                        {"11": {"display_name": "Tenno Henka"}, "22": {"display_name": "Starkind"}},
                        raising=False)


def test_an_anchor_naming_one_person_is_theirs(people):
    from utils.core.relationship_manager import named_user
    assert named_user("The sheer volume of Tenno Henka's assertions felt overwhelming.") == ("11", "Tenno Henka")
    assert named_user("Starkind and Tenno Henka argued.") is None        # two people: no one's
    assert named_user("a henka is a change") is None                     # not the whole name


def test_a_global_anchor_naming_someone_is_not_recalled_to_someone_else(store, people):
    """It was recalled in anyone's conversation: Tenno's assertions, to Starkind."""
    ma.save_anchor(None, "digital_exhaustion",
                   "Tenno Henka's assertions and links felt exhausting, a digital exhaustion.", weight=0.9)
    message = "digital exhaustion from all these links and assertions"
    assert ma.find_matching_anchors(message, user_id="22") == []
    assert [a["theme"] for a in ma.find_matching_anchors(message, user_id="11")] == ["digital_exhaustion"]


def _dream_anchor(monkeypatch, anchor):
    """Run the dream's real extraction step on a canned model answer and
    return what it saved as an anchor (or None)."""
    import asyncio
    from types import SimpleNamespace
    from utils.core import kaia_dream
    from utils.infrastructure.gpu import gpu_manager

    async def guard(model_name, coro, task_id=None, priority=None):
        return await (coro() if callable(coro) else coro)

    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    saved = []
    monkeypatch.setattr(ma, "save_anchor", lambda **kw: saved.append(kw))
    engine = kaia_dream.DreamEngine.__new__(kaia_dream.DreamEngine)
    engine.chat_model = "test-model"

    async def chat(**_):
        return {"message": {"content": json.dumps({"thematic_anchor": anchor})}}

    engine.ollama_client = SimpleNamespace(chat=chat)
    asyncio.run(engine._extract_dream_insights("a reflection", "x.md", salience=0.5))
    return saved[0] if saved else None


def test_a_dream_anchor_is_given_to_the_person_it_names(monkeypatch, people):
    got = _dream_anchor(monkeypatch, {"theme": "online_toxicity", "user_name": "Case",
                                      "anchor_text": "Tenno Henka's assertions felt different then."})
    assert (got["user_id"], got["user_name"]) == ("11", "Tenno Henka")


def test_a_dream_anchor_written_as_a_report_is_not_kept(monkeypatch, people):
    assert _dream_anchor(monkeypatch, {"theme": "fatigue", "user_name": None,
                                       "anchor_text": "The author is tired of social games."}) is None


def _full_store_of_recalled_anchors(ma, tmp_path, monkeypatch):
    import json
    import time
    path = tmp_path / "anchors.json"
    monkeypatch.setattr(ma, "ANCHORS_PATH", str(path))
    now = time.time()
    rows = ([{"theme": f"old {i}", "anchor_text": "kept coming up", "user_id": None, "weight": 0.9, "salience": 0.9,
              "created_at": now - 60 * 86400, "access_count": 5} for i in range(45)]
            + [{"theme": f"new {i}", "anchor_text": "said lately", "user_id": "1", "weight": 0.9, "salience": 0.9,
                "created_at": now - 86400, "access_count": 0} for i in range(55)])
    path.write_text(json.dumps(rows))
    return path


def test_a_new_anchor_survives_a_store_full_of_recalled_ones(tmp_path, monkeypatch):
    """With every old anchor recalled, the new tier evicted weakest first, and a new
    anchor about something she read was the weakest: gone as it was written, logged
    as formed."""
    import json
    from utils.core import memory_anchors as ma
    path = _full_store_of_recalled_anchors(ma, tmp_path, monkeypatch)
    assert ma.save_anchor(None, "systemic apathy", "the news wears a groove", weight=0.65, salience=0.5) == "formed"
    kept = json.loads(path.read_text())
    assert len(kept) == ma.MAX_ANCHORS
    assert any(a["theme"] == "systemic apathy" for a in kept)


def test_an_anchor_merged_into_its_theme_says_so(tmp_path, monkeypatch):
    from utils.core import memory_anchors as ma
    _full_store_of_recalled_anchors(ma, tmp_path, monkeypatch)
    assert ma.save_anchor(None, "old 3", "said differently now", weight=0.7) == "updated"
    assert ma.save_anchor(None, "", "nothing") is None


def test_an_unreadable_store_is_kept_aside_not_overwritten(store):
    """Saving on top of the [] an unreadable file loads as replaced every anchor."""
    store.write_text("[{\"theme\": \"half-written", encoding="utf-8")
    assert ma.save_anchor(None, "trust", "some trust is earned slowly.") == "formed"
    kept = list(store.parent.glob("anchors.json.unreadable-*"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "[{\"theme\": \"half-written"
    assert [a["theme"] for a in json.loads(store.read_text(encoding="utf-8"))] == ["trust"]


def _anchor(i, now, days, **more):
    return {"theme": f"t{i}", "anchor_text": f"text {i}", "user_id": None, "weight": 0.9, "effective_weight": 0.9,
            "access_count": 9, "created_at": now - days * 86400, **more}


def test_thoughts_do_not_crowd_out_what_happened_with_people():
    """A dream leaves several thoughts a night and an episode is rarer: seventy of
    her hundred memories had come to belong to nobody."""
    now = 1_800_000_000.0
    thoughts = [_anchor(i, now, days=90 - i) for i in range(70)]
    people = [_anchor(100 + i, now, days=20, user_id="1", weight=0.5, effective_weight=0.5, access_count=0)
              for i in range(30)]
    new = _anchor(999, now, days=0, user_id="1", weight=0.8, effective_weight=0.8, access_count=0)
    kept = ma._evict([*thoughts, *people, new], now, keep=new)
    assert len(kept) == ma.MAX_ANCHORS and new in kept
    assert all(p in kept for p in people) and thoughts[0] not in kept       # the oldest thought went


def test_a_new_thought_takes_the_place_of_the_oldest_one():
    now = 1_800_000_000.0
    thoughts = [_anchor(i, now, days=90 - i) for i in range(ma.THOUGHTS_MAX)]
    people = [_anchor(100 + i, now, days=20, user_id="1") for i in range(ma.MAX_ANCHORS - ma.THOUGHTS_MAX)]
    new = _anchor(999, now, days=0, access_count=0)
    kept = ma._evict([*thoughts, *people, new], now, keep=new)
    assert new in kept and thoughts[0] not in kept and all(p in kept for p in people)


def test_an_opener_recalls_what_happened_or_a_thought_not_a_dreams_view_of_someone(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from utils.core import kaia_proactive as kp
    monkeypatch.chdir(tmp_path)
    (tmp_path / "memory").mkdir()
    monkeypatch.setattr(kp, "is_around", lambda *a, **k: True)
    person = {"theme": "pressure", "user_id": "1", "user_name": "Jimjam"}
    impression = {**person, "anchor_text": "jimjam is always pushing, suggesting i'm not keeping up."}
    episode = {**person, "kind": "episode", "anchor_text": "Jimjam told me about a concert.",
               "happened_at": time.time() - 3 * 86400}
    nothing = {"theme": "dread", "anchor_text": "It's a constant low hum in the background."}
    thought = {"theme": "systems", "anchor_text": "there's a strange comfort in order coming out of chaos."}
    (tmp_path / "memory" / "anchors.json").write_text(json.dumps([impression, episode, nothing, thought]))
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    said = {engine._get_anchor_callback(SimpleNamespace())[0] for _ in range(60)}
    assert len(said) == 2
    assert any("a concert" in s and "3 days ago with Jimjam" in s for s in said)
    assert any("strange comfort" in s for s in said)


def test_a_memory_she_has_brought_up_is_not_brought_up_again(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from utils.core import kaia_proactive as kp
    monkeypatch.chdir(tmp_path)
    (tmp_path / "memory").mkdir()
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "memory" / "proactive_topics.json"))
    thoughts = [{"theme": f"t{i}", "anchor_text": f"there's a strange comfort in order number {i}."} for i in range(4)]
    (tmp_path / "memory" / "anchors.json").write_text(json.dumps(thoughts))
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    told = []
    for _ in thoughts:
        context, source, content_id, _who = engine._get_anchor_callback(SimpleNamespace())
        told.append(context)
        engine.record_broadcast_sent("said in other words", 1, source, content_id=content_id, proactive=True)
        for n in range(60):                             # three days of other openers
            engine.record_broadcast_sent(f"something else {n}", 1, "knowledge", proactive=True)
    assert len(set(told)) == 4
    assert engine._get_anchor_callback(SimpleNamespace()) is None       # nothing new to bring up


def test_a_belief_and_a_quoted_line_are_brought_up_once(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from utils.core import kaia_proactive as kp
    monkeypatch.chdir(tmp_path)
    (tmp_path / "memory").mkdir()
    logs = tmp_path / "knowledge_base" / "user_logs" / "Jimjam_1"
    logs.mkdir(parents=True)
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "memory" / "proactive_topics.json"))
    monkeypatch.setattr(kp, "is_around", lambda *a, **k: True)
    monkeypatch.setattr("utils.core.beliefs_store.BELIEFS_PATH", tmp_path / "memory" / "beliefs.json")
    (tmp_path / "memory" / "beliefs.json").write_text(json.dumps(
        [{"topic": f"t{i}", "position": f"old tools outlast new ones, case {i}."} for i in range(3)]))
    day = time.localtime(time.time() - 5 * 86400)                    # recent whenever this runs
    (logs / time.strftime("interactions_%Y%m%d.md", day)).write_text("\n".join(
        time.strftime(f"[%Y-%m-%d 10:0{i}:00] Jimjam: the concert on saturday was louder than number {i}", day)
        for i in range(3)))
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    for pick in (engine._get_belief_musing, lambda: engine._get_personal_memory(SimpleNamespace())):
        told = []
        for _ in range(3):
            context, source, content_id = pick()[:3]
            told.append(context)
            engine.record_broadcast_sent("said in other words", 1, source, content_id=content_id, proactive=True)
        assert len(set(told)) == 3 and pick() is None


def test_a_line_is_followed_up_once_and_not_quoted_back_later(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from utils.core import kaia_proactive as kp
    monkeypatch.chdir(tmp_path)
    logs = tmp_path / "knowledge_base" / "user_logs" / "Jimjam_1"
    logs.mkdir(parents=True)
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json"))
    monkeypatch.setattr(kp, "is_around", lambda *a, **k: True)
    line = "the concert on saturday was louder than anything i have been to in years"
    (logs / "interactions_20261201.md").write_text(f"[2026-12-01 10:00:00] Jimjam: {line}")
    memory = {1262583859278680000: [{"role": "user", "content": f"Jimjam: {line}", "timestamp": time.time() - 3600}]}
    state = SimpleNamespace(channel_memory=memory, all_channel_memory_snapshot=lambda: memory)
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    _context, source, content_id, who = engine._get_conversation_followup(state)
    assert who == "Jimjam"
    engine.record_broadcast_sent("louder how?", 1, source, content_id=content_id, proactive=True)
    assert engine._get_conversation_followup(state) is None
    assert engine._get_personal_memory(state) is None


def test_an_echo_is_of_her_own_mind_and_heard_once(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from utils.core import kaia_proactive as kp
    monkeypatch.chdir(tmp_path)
    (tmp_path / "memory").mkdir()
    log = tmp_path / "growth_log.jsonl"
    monkeypatch.setattr(kp, "telemetry_path", lambda _path: str(log))
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json"))
    monkeypatch.setattr(kp, "is_around", lambda *a, **k: True)
    view = "a tool worth keeping can be mended."
    events = [{"type": "relationship_insight", "user": "Jimjam", "summary": "jimjam is hiding something."},
              {"type": "belief_formed", "topic": "tools", "position": view},
              {"type": "belief_formed", "topic": "bread", "position": "a whole town run on bread? that's just me joking."},
              {"type": "identity_shift", "content": "i listen more than i used to."}]
    log.write_text("\n".join(json.dumps(dict(e, ts=time.time() - 60)) for e in events))
    monkeypatch.setattr("utils.core.beliefs_store.BELIEFS_PATH", tmp_path / "memory" / "beliefs.json")
    (tmp_path / "memory" / "beliefs.json").write_text(json.dumps([{"topic": "tools", "position": view}]))
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    heard = []
    for _ in range(2):
        context, source, content_id = engine._get_dream_echo(SimpleNamespace())
        heard.append(context)
        engine.record_broadcast_sent("said in other words", 1, source, content_id=content_id, proactive=True)
    assert len(set(heard)) == 2 and not any("jimjam" in h.lower() for h in heard)
    assert engine._get_dream_echo(SimpleNamespace()) is None
    assert engine._get_belief_musing() is None                      # the same view, already aired


def test_old_questions_are_never_presented_as_views(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from utils.core import belief_recall, beliefs_store, kaia_proactive as kp

    monkeypatch.chdir(tmp_path)
    path = tmp_path / "memory" / "beliefs.json"
    path.parent.mkdir()
    monkeypatch.setattr(beliefs_store, "BELIEFS_PATH", path)
    beliefs = [{"topic": "ocean tides", "position": "i wonder how ocean tides work."}]
    path.write_text(json.dumps(beliefs))
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    trigger = SimpleNamespace(context="thinking about ocean tides", target_user=None)
    assert engine._get_belief_musing() is None
    assert belief_recall.relevant(trigger.context, beliefs) == []
    assert "ocean tides" not in engine._gather_cognitive_injections(trigger, None)
    beliefs.append({"topic": "ocean tides", "position": "timing matters."})
    path.write_text(json.dumps(beliefs))
    notes = engine._gather_cognitive_injections(trigger, None)
    assert "timing matters" in notes and "i wonder how ocean tides work" not in notes


def test_an_echo_survives_a_tail_beginning_inside_a_unicode_character(tmp_path, monkeypatch):
    import time
    from utils.core import kaia_proactive as kp
    log = tmp_path / "growth_log.jsonl"
    monkeypatch.setattr(kp, "telemetry_path", lambda _path: str(log))
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json"))
    event = json.dumps({"type": "identity_shift", "content": "i listen more now.", "ts": time.time()})
    log.write_bytes('{"text":"é'.encode() + b'x' * (3999 - len(event) - 3) + b'"}\n' + event.encode())
    echo = kp.ProactiveEngine.__new__(kp.ProactiveEngine)._get_dream_echo()
    assert echo and "i listen more now" in echo[0]


def test_an_echo_quotes_her_in_whole_sentences(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from utils.core import kaia_proactive as kp
    log = tmp_path / "growth_log.jsonl"
    monkeypatch.setattr(kp, "telemetry_path", lambda _path: str(log))
    monkeypatch.setattr(kp, "DIVERSITY_LOG_PATH", str(tmp_path / "proactive_topics.json"))
    view = "a tool worth keeping can be mended. " * 4 + "the rest of it is only packaging, and i would rather not."
    log.write_text(json.dumps({"type": "belief_formed", "topic": "tools", "position": view, "ts": time.time() - 60}))
    context, *_ = kp.ProactiveEngine.__new__(kp.ProactiveEngine)._get_dream_echo(SimpleNamespace())
    quoted = context.split('"')[1]
    assert quoted.endswith(".") and view.startswith(quoted)


def test_a_private_recall_never_changes_which_memories_survive(store):
    from utils.core import private_turn
    ma.save_anchor("7", "loneliness_and_validation",
                   "craving validation, and the loneliness of being unseen.", weight=0.9)
    original = store.read_bytes()
    token = private_turn.enter(True)
    try:
        assert ma.find_matching_anchors("loneliness and validation", "7")
    finally:
        private_turn.leave(token)
    assert store.read_bytes() == original
    assert ma.find_matching_anchors("loneliness and validation", "7")
    assert json.loads(store.read_text())[0]["access_count"] == 1


def test_a_dream_cannot_overwrite_a_verified_episode_on_the_same_subject(store):
    ma.save_anchor("7", "train journey", "Cara told me about a train journey.", kind="episode", happened_at=123)
    ma.save_anchor("7", "train journey", "I wondered where the train journey led.")
    rows = json.loads(store.read_text())
    [episode] = [a for a in rows if a.get("kind") == "episode"]
    assert episode["happened_at"] == 123
    assert episode["anchor_text"] == "Cara told me about a train journey."
    assert any("wondered" in a["anchor_text"] and "happened_at" not in a for a in rows)
