"""BotState.save() must snapshot on the caller's thread.

The state dict holds the live relationship, curiosity and afterthought
containers. When the writer thread serialised it, a mutation on the event loop
mid-dump raised "dictionary changed size during iteration" and the save was lost.
"""
import json
import threading

from utils.infrastructure.system.bot_state import BotState


def test_save_survives_concurrent_mutation(tmp_path, monkeypatch):
    import utils.infrastructure.system.bot_state as mod
    failures = []
    monkeypatch.setattr(mod, "log_warning", lambda msg, *a, **k: failures.append(msg))
    path = tmp_path / "bot_state.json"
    state = BotState(state_file=str(path))
    state.relationships = {str(i): {"n": i} for i in range(2000)}
    stop = threading.Event()

    def churn():
        i = 0
        while not stop.is_set():
            state.relationships[str(10000 + i % 500)] = {"n": i}
            state.relationships.pop(str(10000 + (i + 250) % 500), None)
            i += 1

    t = threading.Thread(target=churn)
    t.start()
    try:
        for _ in range(100):
            state.save()
    finally:
        stop.set()
        t.join()
    state.close()

    assert not failures, failures[0]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(saved["relationships"]) >= 2000


def test_save_retries_when_snapshot_comprehension_races(tmp_path, monkeypatch):
    """A RuntimeError while copying a live mapping must be inside the retry loop."""
    import utils.infrastructure.system.bot_state as mod

    warnings = []
    monkeypatch.setattr(mod, "log_warning", lambda msg, *a, **k: warnings.append(msg))

    class FlakyDict(dict):
        calls = 0

        def items(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("dictionary changed size during iteration")
            return super().items()

    path = tmp_path / "bot_state.json"
    state = BotState(state_file=str(path))
    state.channel_memory = FlakyDict()
    try:
        state.save()
    finally:
        state.close()

    assert state.channel_memory.calls >= 2
    assert path.exists()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["channel_memory"] == {}
    assert not warnings, warnings


def test_save_deep_copies_nested_state_and_retries_runtime_race(tmp_path, monkeypatch):
    import utils.infrastructure.system.bot_state as mod

    warnings = []
    monkeypatch.setattr(mod, "log_warning", lambda msg, *a, **k: warnings.append(msg))

    class FlakyDeepcopyDict(dict):
        calls = 0

        def __deepcopy__(self, memo):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("mapping mutated during nested snapshot")
            return {k: dict(v) if isinstance(v, dict) else v for k, v in self.items()}

    path = tmp_path / "bot_state_nested.json"
    state = BotState(state_file=str(path))
    # A person's record changing mid-copy: the top-level map is copied in one
    # step, so the race that is left is one level down.
    state.relationships = {"user-1": FlakyDeepcopyDict(
        {"topic_counts": {"radio": 3}, "interaction_count": 7})}
    try:
        state.save()
    finally:
        state.close()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["relationships"]["user-1"]["topic_counts"] == {"radio": 3}
    assert state.relationships["user-1"].calls >= 2
    assert not warnings, warnings



def test_save_serializes_the_detached_snapshot_on_the_writer_thread(tmp_path):
    """Only the live-state snapshot belongs on the caller/event-loop thread."""
    path = tmp_path / "bot_state_worker_serialization.json"
    state = BotState(state_file=str(path))
    state.relationships = {"user-1": {"interaction_count": 1}}

    caller_thread = threading.get_ident()
    started = threading.Event()
    release = threading.Event()
    serialization_threads = []
    original_serialize = state._serialize_snapshot

    def tracked_serialize(snapshot):
        serialization_threads.append(threading.get_ident())
        # This value must be detached before the worker begins serializing.
        assert snapshot["relationships"]["user-1"]["interaction_count"] == 1
        started.set()
        if not release.wait(timeout=5):
            raise TimeoutError("test did not release the writer")
        return original_serialize(snapshot)

    state._serialize_snapshot = tracked_serialize
    try:
        state.save()
        assert started.wait(timeout=5), "writer never started snapshot serialization"
        # Mutating the live object after save() returns must not alter its queued snapshot.
        state.relationships["user-1"]["interaction_count"] = 2
    finally:
        release.set()
        state.close()

    assert serialization_threads
    assert serialization_threads[0] != caller_thread
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["relationships"]["user-1"]["interaction_count"] == 1



def test_close_drains_queued_snapshots_and_is_idempotent(tmp_path):
    path = tmp_path / "bot_state_close.json"
    state = BotState(state_file=str(path))
    state.relationships = {"user-1": {"interaction_count": 1}}
    state.save()
    state.relationships["user-1"]["interaction_count"] = 2
    state.save()

    state.close()
    state.close()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["relationships"]["user-1"]["interaction_count"] == 2
    assert state._writer_closed is True


def test_save_after_close_does_not_overwrite_the_final_snapshot(tmp_path):
    path = tmp_path / "bot_state_closed.json"
    state = BotState(state_file=str(path))
    state.relationships = {"user-1": {"interaction_count": 3}}
    state.save()
    state.close()

    state.relationships["user-1"]["interaction_count"] = 99
    state.save()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["relationships"]["user-1"]["interaction_count"] == 3
    assert state._writer_closing is True
    assert state._writer_closed is True


def test_close_waits_for_a_snapshot_already_being_serialized(tmp_path):
    path = tmp_path / "bot_state_close_wait.json"
    state = BotState(state_file=str(path))
    state.relationships = {"user-1": {"interaction_count": 1}}
    started = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    original = state._serialize_snapshot

    def blocked_serialize(snapshot):
        started.set()
        if not release.wait(timeout=5.0):
            raise TimeoutError("test did not release the snapshot writer")
        return original(snapshot)

    state._serialize_snapshot = blocked_serialize
    closer = threading.Thread(target=lambda: (state.close(), closed.set()), daemon=True)
    try:
        state.save()
        assert started.wait(timeout=2.0), "writer did not begin serializing"
        closer.start()
        assert not closed.wait(timeout=0.1), "close returned before the queued write finished"
    finally:
        release.set()
        if closer.ident is not None:
            closer.join(timeout=3.0)
    assert closed.is_set(), "close did not finish after the writer was released"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["relationships"]["user-1"]["interaction_count"] == 1


def test_shutdown_drains_bot_state_after_task_cancellation():
    import inspect
    from utils.infrastructure.system.shutdown_fixed import CleanShutdown

    source = inspect.getsource(CleanShutdown.async_shutdown)
    task_cancel = source.index("task_registry.cancel_all")
    state_close = source.index('close = getattr(state, "close", None)')
    model_unload = source.index("OllamaGPUManager.unload_all_models")
    assert task_cancel < state_close < model_unload
    snapshot = source.index("                save()")
    writer_drain = source.index("asyncio.to_thread(close)")
    assert snapshot < writer_drain
    assert "timeout=5.0" in source
    assert 'getattr(app_ctx, "bot_state", None)' in source



def test_parallel_ingestion_history_updates_do_not_overwrite_each_other(tmp_path):
    """Force two workers to filter the same old list if the lock is absent."""
    path = tmp_path / "bot_state_ingestions.json"
    state = BotState(state_file=str(path))

    both_reading = threading.Barrier(2)
    first_finished = threading.Event()

    class CoordinatedList(list):
        def __iter__(self):
            # On the old implementation neither worker owns _lock here. Hold
            # both workers after they have captured this same list object.
            # The second worker resumes only after the first has replaced it.
            if not state._lock.locked():
                both_reading.wait(timeout=3)
                if threading.current_thread().name == "ingestion-second":
                    assert first_finished.wait(timeout=3)
            return super().__iter__()

    state.recent_ingestions = CoordinatedList()

    def add_first():
        state.add_ingestion("first.md")
        first_finished.set()

    def add_second():
        state.add_ingestion("second.md")

    first = threading.Thread(target=add_first, name="ingestion-first")
    second = threading.Thread(target=add_second, name="ingestion-second")
    try:
        first.start()
        second.start()
        first.join(timeout=5)
        second.join(timeout=5)

        assert not first.is_alive()
        assert not second.is_alive()
        with state._lock:
            filenames = {
                item["filename"] for item in state.recent_ingestions
            }
        assert filenames == {"first.md", "second.md"}
    finally:
        state.close()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert {
        item["filename"] for item in saved["recent_ingestions"]
    } == {"first.md", "second.md"}


def test_relationship_open_loop_and_afterthought_writes_hold_the_state_lock(tmp_path):
    """save() copies these from a worker thread under _lock; a write that did
    not take it could be copied half-applied (an interaction counted, its
    last_seen and familiarity not yet). Each write is checked mid-way."""
    import time
    state = BotState(state_file=str(tmp_path / "bot_state_lock.json"))
    seen = []

    class Watched(dict):
        def get(self, *a, **k):
            seen.append(state._lock.locked())
            return super().get(*a, **k)

    state.relationships = Watched()
    state.update_relationship("1", 0.7, "Ekco")
    assert state.set_open_loop("1", "try the new pedal")
    assert state.relationships["1"]["last_open_loop"] == "try the new pedal"
    assert not state.set_open_loop("2", "nobody")
    assert seen and all(seen)

    class WatchedList(list):
        def append(self, item):
            seen.append(state._lock.locked())
            super().append(item)

    state.pending_afterthoughts = WatchedList()
    state.queue_afterthought({"channel_id": 5, "timestamp": time.time() - 700})
    assert seen[-1] is True
    state.close()


def test_a_due_afterthought_is_taken_and_a_stale_one_dropped(tmp_path):
    state = BotState(state_file=str(tmp_path / "bot_state_afterthought.json"))
    now = 10_000.0
    state.channel_last_activity = {1: now - 900, 2: now - 60}
    state.pending_afterthoughts = [
        {"channel_id": 1, "timestamp": now - 5000},   # stale
        {"channel_id": 2, "timestamp": now - 700},    # due, but the channel is busy
        {"channel_id": 1, "timestamp": now - 700},    # due
        {"channel_id": 1, "timestamp": now - 100},    # too new
    ]
    due, changed = state.take_due_afterthought(now)
    assert changed and due == {"channel_id": 1, "timestamp": now - 700}
    assert state.pending_afterthoughts == [{"channel_id": 2, "timestamp": now - 700},
                                           {"channel_id": 1, "timestamp": now - 100}]
    assert state.take_due_afterthought(now) == (None, False)
    state.close()


def test_a_stalled_disk_holds_one_snapshot_and_writes_the_newest(tmp_path, monkeypatch):
    """Every save copied everything she remembers into a queue with no end to it."""
    state = BotState(state_file=str(tmp_path / "s.json"))
    writing, go_on, written = threading.Event(), threading.Event(), []

    def stalled(snapshot):
        writing.set()
        assert go_on.wait(5)
        written.append(snapshot["unprompted_count"])
    monkeypatch.setattr(state, "_persist_to_disk", stalled)
    state.unprompted_count = 1
    state.save()
    assert writing.wait(2)
    for n in range(2, 40):
        state.unprompted_count = n
        state.save()
    assert state._executor._work_queue.qsize() == 1
    go_on.set()
    state.close()
    assert written[0] == 1 and written[-1] == 39 and len(written) <= 3


def test_no_snapshot_is_taken_between_two_counters_that_belong_together(tmp_path):
    from utils.core import unprompted
    state = BotState(state_file=str(tmp_path / "s.json"))
    taken = threading.Event()
    with state.changing():
        state.unprompted_date = "2026-12-31"
        saver = threading.Thread(target=lambda: (state.save(), taken.set()))
        saver.start()
        assert not taken.wait(0.15), "a save went through half way"
        state.unprompted_count = 0
    saver.join()
    assert taken.is_set()
    workers = [threading.Thread(target=unprompted.record, args=(state,), kwargs={"now": 1_790_000_000.0, "source": "quip"})
               for _ in range(12)]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    state.close()
    saved = json.loads((tmp_path / "s.json").read_text())
    assert state.unprompted_count == saved["unprompted_count"] == 12 == state.unprompted_sources["quip"]["count"]


def test_clocks_of_people_and_places_nobody_reads_are_let_go(tmp_path):
    state = BotState(state_file=str(tmp_path / "s.json"))
    now = 1_790_000_000.0
    old = now - state.memory_channel_retention_s - 60
    state.curiosity_last_sent = {"gone": old, "here": now - 60}
    state.channel_last_activity = {1: old, 2: now - 60}
    state.user_states = {"gone": {"updated_at": now - 2 * 86400}, "here": {"updated_at": now - 60}}
    state.prune_channel_memory(now)
    state.close()
    assert set(state.curiosity_last_sent) == {"here"} == set(state.user_states)
    assert set(state.channel_last_activity) == {2}
