"""Background work waits while Kaia is playing in voice.

A records set ran into the dream cycle on 5 Oct: the dream's indexing and
persists held the GIL and the voice thread came back 60–170 ms late fifteen
times in five minutes. Dreams, curation, the evening reflection and the RAG
sweep now wait for the music to stop.
"""
import asyncio
import types

import pytest

from utils.audio import voice_busy


@pytest.fixture
def records_playing(monkeypatch):
    from utils.audio import records
    s = types.SimpleNamespace(_closing=False, channel_name="General")
    monkeypatch.setitem(records._sessions, 99, s)
    return s


def test_nothing_playing_is_quiet():
    assert voice_busy.playing() == ""


def test_a_records_set_is_playing(records_playing):
    assert voice_busy.playing() == "records in General"
    records_playing._closing = True
    assert voice_busy.playing() == ""


def test_the_wait_returns_when_the_music_stops(records_playing):
    async def run():
        async def stop_soon():
            await asyncio.sleep(0.05)
            records_playing._closing = True
        asyncio.get_running_loop().create_task(stop_soon())
        return await voice_busy.wait_until_quiet("Dream cycle", max_wait_s=5, poll_s=0.02)
    assert asyncio.run(run()) is True


def test_the_wait_gives_up_after_its_cap(records_playing):
    assert asyncio.run(voice_busy.wait_until_quiet("Dream cycle", max_wait_s=0.06, poll_s=0.02)) is False


def test_the_rag_sweep_waits_and_keeps_its_trigger(records_playing, monkeypatch, tmp_path):
    from utils.core import rag_utils
    from utils.infrastructure.system import maintenance_tasks as mt
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")
    monkeypatch.setattr(rag_utils, "reindex_trigger_path", lambda: trigger)
    called = []
    rag = types.SimpleNamespace(_initialized=True, refresh_knowledge_base=lambda: called.append(1) or True,
                                persist_needed=False)
    monkeypatch.setattr(mt, "ctx", types.SimpleNamespace(rag=rag))
    asyncio.run(mt.rag_maintenance_task.coro())
    assert trigger.exists() and not called


def test_an_hourly_sweep_due_during_a_set_runs_after_it(monkeypatch, tmp_path):
    """The hour's count was cleared when the sweep fell due, before the music was
    looked at: a set playing at that tick cost the hour's sweep."""
    from utils.core import rag_utils
    from utils.infrastructure.system import maintenance_tasks as mt
    playing, swept = ["records"], []
    monkeypatch.setattr(rag_utils, "reindex_trigger_path", lambda: tmp_path / ".trigger_reindex")
    monkeypatch.setattr(voice_busy, "playing", lambda: playing[0])
    monkeypatch.setattr(mt, "_rag_tick_count", 11)
    monkeypatch.setattr(mt, "_sweep_owed", False, raising=False)
    monkeypatch.setattr(mt, "ctx", types.SimpleNamespace(rag=types.SimpleNamespace(
        _initialized=True, refresh_knowledge_base=lambda: swept.append(1) or True, persist_needed=False)))
    asyncio.run(mt.rag_maintenance_task.coro())
    assert not swept
    playing[0] = ""
    asyncio.run(mt.rag_maintenance_task.coro())
    assert swept == [1], "the first tick after the music"
    asyncio.run(mt.rag_maintenance_task.coro())
    assert swept == [1], "and once"


def test_every_deferring_task_asks_first():
    import inspect
    from utils.core import background_tasks as bt
    src = inspect.getsource(bt)
    for what in ("Dream cycle", "Dream curation", "Evening reflection", "Metadata enrichment", "Corpus audit"):
        assert f'wait_until_quiet("{what}"' in src


def test_the_nightly_sweep_pauses_for_records_but_not_a_tuned_channel(records_playing, monkeypatch):
    from utils.radio import scanner
    stopped = []
    monkeypatch.setattr(scanner, "_running", True)
    monkeypatch.setattr(scanner, "_pinned", None)
    monkeypatch.setattr(scanner, "_paused_for", "")
    monkeypatch.setattr(scanner, "_stop_all", lambda: stopped.append(1))
    for f in ("tuned", "asked", "due_net"):
        monkeypatch.setattr(scanner, f, lambda *a: None)
    monkeypatch.setattr(scanner, "listening_along", lambda: False)
    assert scanner.tick() is False and stopped and scanner._paused_for == "records in General"
    stopped.clear()
    monkeypatch.setattr(scanner, "tuned", lambda *a: {"freq_hz": 146520000})
    scanner.tick()
    assert not stopped                                     # a channel tuned on purpose keeps playing


def test_no_new_shortwave_listen_starts_during_records(records_playing, monkeypatch):
    from utils.radio import watch, priyom
    asked = []
    monkeypatch.setattr(priyom, "upcoming", lambda *a, **k: asked.append(1) or [])
    monkeypatch.setattr(watch, "due_jobs", lambda *a, **k: [])
    asyncio.run(watch.tick())                              # returns before reading the schedule
    assert not asked
    records_playing._closing = True                        # and reads it once the set is over
    asyncio.run(watch.tick())
    assert asked


def test_a_profile_is_rewritten_when_it_is_old_and_there_is_enough_new_talk(tmp_path):
    """Measured by the date in each log's name, not mtimes (enrichment bumps
    those every night); 7 days and 15 KB, or 3 days and 100 KB."""
    import os, time
    from utils.core.kaia_dream import profile_stale
    d = tmp_path / "Ekco_1"
    d.mkdir()
    prof = d / "user_profile.md"
    prof.write_text("profile")
    day = lambda n: time.strftime("%Y%m%d", time.localtime(time.time() - n * 86400))
    def log(n, kb):
        f = d / f"interactions_{day(n)}.md"
        f.write_text("x" * kb * 1024)
        return f
    def age(days):
        t = time.time() - days * 86400
        os.utime(prof, (t, t))
    old = log(30, 200)                      # before the profile: never "new", however recently touched
    os.utime(old, None)
    logs = [old, log(1, 20)]
    age(2)
    assert profile_stale(prof, logs)[0] is False           # 20 KB new but only 2 days old
    age(8)
    assert profile_stale(prof, logs)[0] is True            # a week old with 20 KB of new talk
    logs = [old, log(0, 120)]
    age(4)
    assert profile_stale(prof, logs)[0] is True            # a busy few days
    age(1)
    assert profile_stale(prof, logs)[0] is False


def test_what_was_said_before_the_month_was_put_away_counts_for_a_profile(tmp_path):
    """The days between a profile and the end of its month were in no daily file any
    more, so they were never counted, and somebody who says little was never renewed."""
    import os
    from datetime import datetime, timedelta
    from utils.core.kaia_dream import profile_stale
    folder = tmp_path / "Lune_1"
    folder.mkdir()
    profile = folder / "user_profile.md"
    profile.write_text("profile")
    made = datetime.now() - timedelta(days=40)
    os.utime(profile, (made.timestamp(),) * 2)

    def archive(month, *said):
        path = folder / f"interactions_{month:%Y%m}_archive.md"
        path.write_text("# put away\n\n" + "".join(f"[{day:%Y-%m-%d} 10:00:00] Lune: {'x' * size}\n" for day, size in said),
                        encoding="utf-8")
        return path

    before = archive(made - timedelta(days=62), (made - timedelta(days=62), 50_000))
    month = archive(made, (made - timedelta(days=1), 9_000), (made, 1_000), (made, 1_500))
    stale, new, _ = profile_stale(profile, [before, month])
    assert 2_500 <= new < 2_700, "from the day it was made, and nothing earlier"
    assert stale, "forty days old, and they have talked since"
    assert profile_stale(profile, [before])[:2] == (False, 0), "nothing new: kept however old it is"
    os.utime(profile, ((datetime.now() - timedelta(days=12)).timestamp(),) * 2)
    few = folder / f"interactions_{datetime.now():%Y%m%d}.md"
    few.write_text("x" * 3_000)
    assert profile_stale(profile, [few])[0] is False, "twelve days old with a little new talk"


def test_the_profile_writer_does_not_shadow_its_own_import():
    """A second `from … import write_atomic` inside one branch made the name
    local to the whole function; every ordinary profile write raised from
    27 Sept and the error only reached stdout."""
    import ast, inspect
    from tools.maintenance import generate_user_profiles as g
    tree = ast.parse(inspect.getsource(g.generate_profile))
    local = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and any(a.name == "write_atomic" for a in n.names)]
    assert not local


@pytest.fixture
def nothing_loading():
    voice_busy._loading.clear()
    yield
    voice_busy._loading.clear()


def test_what_is_loading_is_known_until_it_is_done(nothing_loading, monkeypatch):
    assert voice_busy.loading() == {}
    voice_busy.loading_step("indices", "loading her memory", 2, 5)
    voice_busy.loading_step("refresh", "reading")
    assert voice_busy.loading() == {"label": "loading her memory", "done": 2, "total": 5}
    voice_busy.loading_done("indices")
    assert voice_busy.loading()["label"] == "reading"
    later = voice_busy.time.monotonic() + voice_busy.LOADING_STALE_S + 1
    monkeypatch.setattr(voice_busy.time, "monotonic", lambda: later)
    assert voice_busy.loading() == {}                       # a loader that died holds nothing back for good


def test_the_index_load_and_the_refresh_say_they_are_running(nothing_loading):
    from utils.core import kaia_rag_indexer as ki
    seen = []

    @ki._says_when_loaded("indices")
    def load(fail):
        ki._say_loading("indices", "loading her memory", 1, 5)
        seen.append(voice_busy.loading())
        if fail:
            raise ValueError("corrupt")

    load(False)
    assert seen == [{"label": "loading her memory", "done": 1, "total": 5}] and voice_busy.loading() == {}
    with pytest.raises(ValueError):
        load(True)
    assert voice_busy.loading() == {}
    src = open(ki.__file__).read()
    assert '@_says_when_loaded("indices")\n    def _initialize_indices' in src
    refresh = src[src.index("async def refresh_knowledge_base"):]
    assert refresh.index('_say_loading("refresh"') < refresh.index("finally:\n            _loading_over(\"refresh\")")


def _message():
    from unittest.mock import AsyncMock
    sent = types.SimpleNamespace(edit=AsyncMock())
    return types.SimpleNamespace(channel=types.SimpleNamespace(send=AsyncMock(return_value=sent)),
                                 guild=types.SimpleNamespace(id=5, me=None)), sent


def test_the_music_waits_for_a_load_and_says_how_far_it_is(nothing_loading, monkeypatch):
    from utils.commands import music_handler as mh
    monkeypatch.setattr(mh, "_LOADING_POLL_S", 0.01)
    monkeypatch.setattr(mh, "_BOOT_S", 0.0)
    msg, sent = _message()
    voice_busy.loading_step("indices", "loading her memory", 0, 5)

    async def run():
        waiting = asyncio.create_task(mh.wait_for_loading(None, msg))
        await asyncio.sleep(0.05)
        voice_busy.loading_step("indices", "loading her memory", 3, 5)
        await asyncio.sleep(0.05)
        assert not waiting.done()
        voice_busy.loading_done("indices")
        await asyncio.wait_for(waiting, 2)

    asyncio.run(run())
    shown = [c.kwargs["embed"].description for c in msg.channel.send.await_args_list + sent.edit.await_args_list]
    assert "0/5" in shown[0] and any("3/5" in s for s in shown) and "loaded" in shown[-1]


def test_the_music_waits_for_a_start_that_has_not_begun_to_load(nothing_loading, monkeypatch):
    """She answers commands some seconds before her memory starts loading."""
    from utils.commands import music_handler as mh
    ctx = types.SimpleNamespace(rag=types.SimpleNamespace(_initialized=False))
    monkeypatch.setattr(mh, "_PROCESS_STARTED", mh.time.monotonic())
    assert mh.loading_now(ctx)["label"] == "starting up"
    ctx.rag._initialized = True
    assert mh.loading_now(ctx) == {}
    ctx.rag._initialized = False                             # a load that failed never becomes true
    monkeypatch.setattr(mh, "_PROCESS_STARTED", mh.time.monotonic() - mh._BOOT_S - 1)
    assert mh.loading_now(ctx) == {}


def test_a_start_that_waits_can_be_called_off_and_waits_alone(nothing_loading, monkeypatch):
    """Off found nothing playing and the set came up anyway; two that waited started one after the other."""
    from utils.commands import music_handler as mh
    monkeypatch.setattr(mh, "_LOADING_POLL_S", 0.01)
    monkeypatch.setattr(mh, "_BOOT_S", 0.0)
    voice_busy.loading_step("indices", "loading her memory", 0, 5)
    (first, sent), (second, _), (off, _) = _message(), _message(), _message()
    off.content, off.author = "!music off", types.SimpleNamespace(display_name="Ada")
    monkeypatch.setattr("utils.audio.records.get_records", lambda guild: None)
    monkeypatch.setattr(mh, "get_session", lambda guild: None)

    async def run():
        waiting = asyncio.create_task(mh.wait_for_loading(None, first))
        await asyncio.sleep(0.03)
        assert await mh.wait_for_loading(None, second) is False
        await mh.handle_music_command(None, off, None)
        return await asyncio.wait_for(waiting, 2)
    assert asyncio.run(run()) is False and mh._waiting == {}
    assert "already waiting" in second.channel.send.await_args.kwargs["embed"].description
    assert "won't start" in off.channel.send.await_args.kwargs["embed"].description
    assert "not starting" in sent.edit.await_args.kwargs["embed"].description
    # A load that outlasts the wait is not called loaded.
    monkeypatch.setattr(mh, "_LOADING_WAIT_S", 0.03)
    assert asyncio.run(mh.wait_for_loading(None, first)) is True
    assert "still loading" in sent.edit.await_args.kwargs["embed"].description


@pytest.mark.parametrize("command", ["!music on", "!music records 3"])
def test_nothing_starts_for_someone_who_left_while_it_waited(nothing_loading, monkeypatch, command):
    from utils.audio import dj_dashboard, records
    from utils.commands import music_handler as mh
    started = []

    async def begin(*a, **k):
        started.append(a)
    for owner, name in ((records, "start_records"), (mh, "start_session")):
        monkeypatch.setattr(owner, name, begin)
    monkeypatch.setattr(dj_dashboard, "open_window", lambda: None)
    monkeypatch.setattr(records, "get_records", lambda guild: None)
    monkeypatch.setattr(mh, "get_session", lambda guild: None)
    monkeypatch.setattr(mh, "active_sessions", lambda: [])
    monkeypatch.setattr(mh, "_last_start", {})
    monkeypatch.setattr(mh, "loading_now", lambda ctx: {"label": "x", "done": 0, "total": 1})
    msg, _ = _message()
    room = types.SimpleNamespace(name="den", permissions_for=lambda me: types.SimpleNamespace(connect=True, speak=True))
    msg.content, msg.author = command, types.SimpleNamespace(display_name="Ada", voice=types.SimpleNamespace(channel=room))

    async def leaves(ctx, m):
        m.author.voice = None
        return True
    monkeypatch.setattr(mh, "wait_for_loading", leaves)
    asyncio.run(mh.handle_music_command(None, msg, None))
    assert started == [] and "join a voice channel" in msg.channel.send.await_args.kwargs["embed"].description


def test_nothing_loading_means_no_wait_and_no_message(nothing_loading, monkeypatch):
    from utils.commands import music_handler as mh
    monkeypatch.setattr(mh, "_BOOT_S", 0.0)
    msg, _ = _message()
    asyncio.run(asyncio.wait_for(mh.wait_for_loading(None, msg), 1))
    msg.channel.send.assert_not_awaited()


def test_both_ways_of_starting_music_wait_for_a_load():
    import inspect
    from utils.commands import music_handler as mh
    handler, records = inspect.getsource(mh.handle_music_command), inspect.getsource(mh._records_locked)
    assert handler.index("await wait_for_loading(") < handler.index("await start_session(")
    assert records.index("await wait_for_loading(") < records.index("start_records(")


def test_a_refresh_asked_for_during_records_waits_as_a_trigger(records_playing, monkeypatch):
    """The boot refresh and the news refresh ran into a set started 30 s after
    boot (24 Oct); with indices loaded, a refresh under the music is left for
    the maintenance sweep."""
    from utils.core import kaia_rag_indexer, rag_utils
    asked = []
    monkeypatch.setattr(rag_utils, "request_reindex", lambda: asked.append(1) or True)
    fake = types.SimpleNamespace(indices={"logs": object()}, _index_lock=None)
    asyncio.run(kaia_rag_indexer.RAGIndexerMixin.refresh_knowledge_base(fake))
    assert asked == [1]                        # deferred: never reached the lock



def _run_reindex_sweep(monkeypatch, trigger, refresh, *, persist_needed=False, persist_async=None):
    from utils.audio import voice_busy
    from utils.core import rag_utils
    from utils.infrastructure.system import maintenance_tasks as mt

    monkeypatch.setattr(rag_utils, "reindex_trigger_path", lambda: trigger)
    monkeypatch.setattr(voice_busy, "playing", lambda: "")
    rag = types.SimpleNamespace(
        _initialized=True,
        refresh_knowledge_base=refresh,
        persist_needed=persist_needed,
        persist_async=persist_async,
    )
    monkeypatch.setattr(mt, "ctx", types.SimpleNamespace(rag=rag))
    asyncio.run(mt.rag_maintenance_task.coro())


def test_reindex_trigger_is_removed_only_after_a_successful_sweep(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")
    _run_reindex_sweep(monkeypatch, trigger, lambda: False)
    assert trigger.exists()
    assert not (tmp_path / ".trigger_reindex.processing").exists()


def test_successful_sweep_consumes_the_claimed_trigger(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")
    _run_reindex_sweep(monkeypatch, trigger, lambda: True)
    assert not trigger.exists()
    assert not (tmp_path / ".trigger_reindex.processing").exists()


def test_request_created_during_sweep_is_not_consumed(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")
    def refresh():
        # The original request is in .processing, so this creates a distinct
        # new request which must survive the successful current sweep.
        trigger.touch()
        return True
    _run_reindex_sweep(monkeypatch, trigger, refresh)
    assert trigger.exists()
    assert not (tmp_path / ".trigger_reindex.processing").exists()


def test_interrupted_processing_claim_is_recovered(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    claimed = tmp_path / ".trigger_reindex.processing"
    claimed.write_text("")
    called = []
    _run_reindex_sweep(monkeypatch, trigger, lambda: called.append(1) or True)
    assert called == [1]
    assert not trigger.exists()
    assert not claimed.exists()


def test_failed_sweep_restores_claim_when_no_new_request_arrived(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")
    def refresh():
        raise RuntimeError("simulated refresh failure")
    _run_reindex_sweep(monkeypatch, trigger, refresh)
    assert trigger.exists()
    assert not (tmp_path / ".trigger_reindex.processing").exists()



def test_failed_persistence_restores_the_reindex_request(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")

    async def persist_failure():
        return False

    _run_reindex_sweep(
        monkeypatch, trigger, lambda: True,
        persist_needed=True, persist_async=persist_failure,
    )

    assert trigger.exists()
    assert not (tmp_path / ".trigger_reindex.processing").exists()



def test_persist_exception_restores_the_reindex_request(monkeypatch, tmp_path):
    trigger = tmp_path / ".trigger_reindex"
    trigger.write_text("")

    async def persist_exception():
        raise OSError("simulated disk failure")

    _run_reindex_sweep(
        monkeypatch, trigger, lambda: True,
        persist_needed=True, persist_async=persist_exception,
    )

    assert trigger.exists()
    assert not (tmp_path / ".trigger_reindex.processing").exists()


def test_a_player_that_cannot_be_asked_counts_as_playing(monkeypatch):
    """Any error meant silence, and heavy work ran under the music."""
    from utils.audio import records
    from utils.infrastructure.logging import kaia_logger
    said = []
    monkeypatch.setattr(kaia_logger, "log_warning", lambda m, *a, **k: said.append(m))
    monkeypatch.setattr(voice_busy, "_said_unreadable", set())
    monkeypatch.setattr(records, "_sessions", {1: types.SimpleNamespace(_closing=False)})     # a session with no channel
    assert voice_busy.playing() == voice_busy.playing() == voice_busy.UNREADABLE
    assert len(said) == 1 and "not known" in said[0]


def test_a_player_this_project_does_not_have_is_not_playing(monkeypatch):
    def missing():
        raise ImportError("no radio here")
    monkeypatch.setattr(voice_busy, "_radio", missing)
    assert voice_busy.playing() == ""
