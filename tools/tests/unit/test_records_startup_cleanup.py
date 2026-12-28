"""Records startup must release resources if Discord refuses playback."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from utils.audio import records as R
from utils.audio import setlist, strudel_session
from utils.radio import live


def test_failed_voice_play_cleans_pcm_mixer_deck_and_connection(monkeypatch):
    guild_id = 987654321
    guild = SimpleNamespace(id=guild_id, voice_client=None)
    channel = MagicMock()
    channel.guild = guild
    channel.name = "Test room"

    vc = MagicMock()
    vc.guild = guild
    vc.channel = channel
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    vc.play.side_effect = RuntimeError("voice player failed to start")
    vc.disconnect = AsyncMock()
    channel.connect = AsyncMock(return_value=vc)

    record = R.library.Record(
        path="/music/fake-startup.mp3", artist="Test", title="Startup",
        bpm=120, key="8A", genre="House",
    )

    class FakeDeck:
        def __init__(self, *args, **kwargs):
            self.record = record
            self.grid = None
            self.closed = 0

        def close(self):
            self.closed += 1

    class FakeMixer:
        def __init__(self, deck, *args, **kwargs):
            self.current = deck
            self.cleaned = 0

        def cleanup(self):
            self.cleaned += 1
            self.current.close()

    class FakePCM:
        def __init__(self, renderer, **kwargs):
            self.renderer = renderer
            self.buffer_frames = 15
            self.cleaned = 0

        def wait_ready(self, *_args):
            return True

        def cleanup(self):
            self.cleaned += 1

    deck_holder = {}
    mixer_holder = {}
    pcm_holder = {}

    def make_deck(*args, **kwargs):
        deck = FakeDeck(*args, **kwargs)
        deck_holder["value"] = deck
        return deck

    def make_mixer(*args, **kwargs):
        mixer = FakeMixer(*args, **kwargs)
        mixer_holder["value"] = mixer
        return mixer

    def make_pcm(*args, **kwargs):
        pcm = FakePCM(*args, **kwargs)
        pcm_holder["value"] = pcm
        return pcm

    monkeypatch.setattr(R, "probe_seconds", lambda _path: 60.0)
    monkeypatch.setattr(R, "gain_db", lambda _path: 0.0)
    monkeypatch.setattr(R, "Deck", make_deck)
    monkeypatch.setattr(R, "CrossfadeSource", make_mixer)
    monkeypatch.setattr(R, "BufferedRecordsSource", make_pcm)
    monkeypatch.setattr(R, "settle", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(R.discord.opus, "is_loaded", lambda: True)
    monkeypatch.setattr(strudel_session, "get_session", lambda _guild_id: None)
    monkeypatch.setattr(live, "free_voice", AsyncMock())
    monkeypatch.setattr(setlist, "load", lambda: {"version": setlist.VERSION})
    monkeypatch.setattr(setlist, "needs_build", lambda *_args: False)

    from utils.audio import beatgrid
    monkeypatch.setattr(beatgrid, "ensure_ticks", lambda *_args: None)
    monkeypatch.setattr(beatgrid, "grid_for", lambda *_args: None)

    import utils.infrastructure.system.yaml_config as yaml_config
    monkeypatch.setattr(yaml_config, "config", SimpleNamespace(get=lambda _key, default=None: default))

    R._sessions.pop(guild_id, None)
    try:
        with pytest.raises(RuntimeError, match="voice player failed to start"):
            asyncio.run(R.start_records(channel, [record], record, requested_by="tester"))

        assert pcm_holder["value"].cleaned == 1
        assert mixer_holder["value"].cleaned == 1
        assert deck_holder["value"].closed == 1
        vc.disconnect.assert_awaited_once_with(force=True)
        assert guild_id not in R._sessions
    finally:
        R._sessions.pop(guild_id, None)


def test_a_second_start_while_one_is_starting_is_refused(monkeypatch):
    """Two overlapping starts share one voice client; the one that failed
    would tear it down under the one that played."""
    gate = asyncio.Event()

    async def slow_start(*args, **kwargs):
        await gate.wait()
        return "session"

    monkeypatch.setattr(R, "_start_records", slow_start)
    channel = SimpleNamespace(guild=SimpleNamespace(id=55))

    async def run():
        first = asyncio.create_task(R.start_records(channel, [], None, requested_by="a"))
        await asyncio.sleep(0)
        with pytest.raises(R.AlreadyStarting):
            await R.start_records(channel, [], None, requested_by="b")
        gate.set()
        assert await first == "session"
        assert 55 not in R._starting               # released for the next start

    asyncio.run(run())


def _with_mixes(monkeypatch, *paths):
    """The owner's `music.records_mixes`, as the command and the booth read it."""
    from utils.infrastructure.system.yaml_config import config
    real = config.get
    monkeypatch.setattr(config, "get", lambda key, default=None: (
        [str(p) for p in paths] if key == "music.records_mixes" else real(key, default)))


def _records_command_fixture(monkeypatch, start_records, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.audio import library, setlist
    from utils.commands import music_handler as handler

    crate = [
        R.library.Record("/music/one.mp3", "Artist", "One", 124, "8A", "House"),
        R.library.Record("/music/two.mp3", "Artist", "Two", 124, "8A", "House"),
        R.library.Record("/music/three.mp3", "Artist", "Three", 124, "8A", "House"),
        R.library.Record("/music/four.mp3", "Artist", "Four", 124, "8A", "House"),
    ]
    graph = {"sets": [[r.path for r in crate]]}
    chosen = graph["sets"][0]
    calls = []

    monkeypatch.setattr(handler, "config", SimpleNamespace(get=lambda _k, default=None: default))
    monkeypatch.setattr(library, "load", lambda _path: crate)
    monkeypatch.setattr(setlist, "load", lambda: graph)
    monkeypatch.setattr(setlist, "_rotation_path", lambda: tmp_path / "set_rotation.json")
    monkeypatch.setattr(setlist, "peek_next_set", lambda _g, _crate: chosen)
    monkeypatch.setattr(setlist, "advance_rotation", lambda _g, _crate: calls.append("advance") or True)

    _with_mixes(monkeypatch)                    # not the owner's own list

    async def start(*_args, **kwargs):
        calls.append("start")
        return await start_records(kwargs)

    monkeypatch.setattr(R, "start_records", start)

    class Typing:
        async def __aenter__(self):
            return None
        async def __aexit__(self, *_args):
            return False

    channel = SimpleNamespace(
        guild=SimpleNamespace(me=object()),
        name="test voice",
        permissions_for=lambda _me: SimpleNamespace(connect=True, speak=True),
    )
    msg = SimpleNamespace(
        author=SimpleNamespace(
            voice=SimpleNamespace(channel=channel),
            display_name="tester",
        ),
        guild=channel.guild,
        channel=SimpleNamespace(typing=lambda: Typing(), send=AsyncMock()),
    )
    return handler, msg, calls, chosen


def test_failed_records_voice_start_does_not_consume_the_set_rotation(monkeypatch, tmp_path):
    from utils.commands import music_handler

    async def fail(_kwargs):
        raise RuntimeError("voice player failed")

    handler, msg, calls, chosen = _records_command_fixture(monkeypatch, fail, tmp_path)
    asyncio.run(handler._records(None, msg, ""))

    assert calls == ["start"]
    assert msg.channel.send.await_count == 1


def test_successful_records_start_commits_rotation_after_session_start(monkeypatch, tmp_path):
    async def succeed(_kwargs):
        return object()

    handler, msg, calls, chosen = _records_command_fixture(monkeypatch, succeed, tmp_path)
    asyncio.run(handler._records(None, msg, ""))

    assert calls == ["start", "advance"]
    msg.channel.send.assert_awaited_once()



def test_two_guilds_reserve_different_global_set_slots(monkeypatch, tmp_path):
    """The rotation lock covers peek, voice startup and commit, not only the file write."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.audio import library, setlist
    from utils.commands import music_handler as handler

    crate = [
        R.library.Record(f"/music/{i}.mp3", "Artist", f"Track {i}", 124, "8A", "House")
        for i in range(8)
    ]
    graph = {"sets": [
        [r.path for r in crate[:4]],
        [r.path for r in crate[4:]],
    ]}
    rotation = {"next": 0}
    starts = []
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_waiting = asyncio.Event()
    lock_path_calls = 0

    monkeypatch.setattr(handler, "config", SimpleNamespace(get=lambda _key, default=None: default))
    monkeypatch.setattr(library, "load", lambda _path: crate)
    monkeypatch.setattr(setlist, "load", lambda: graph)

    def rotation_path():
        nonlocal lock_path_calls
        lock_path_calls += 1
        if lock_path_calls == 2:
            second_waiting.set()
        return tmp_path / "set_rotation.json"

    monkeypatch.setattr(setlist, "_rotation_path", rotation_path)

    def peek(_graph, _crate):
        return graph["sets"][rotation["next"]]

    def advance(_graph, _crate):
        rotation["next"] = (rotation["next"] + 1) % len(graph["sets"])
        return True

    monkeypatch.setattr(setlist, "peek_next_set", peek)
    monkeypatch.setattr(setlist, "advance_rotation", advance)

    async def start(_channel, _crate, first, **kwargs):
        chosen = list(kwargs["set_list"])
        starts.append(chosen)
        if len(starts) == 1:
            first_started.set()
            await release_first.wait()
        return object()

    monkeypatch.setattr(R, "start_records", start)

    class Typing:
        async def __aenter__(self):
            return None
        async def __aexit__(self, *_args):
            return False

    def message(guild_id):
        channel = SimpleNamespace(
            guild=SimpleNamespace(id=guild_id, me=object()),
            name=f"voice {guild_id}",
            permissions_for=lambda _me: SimpleNamespace(connect=True, speak=True),
        )
        return SimpleNamespace(
            author=SimpleNamespace(
                voice=SimpleNamespace(channel=channel),
                display_name=f"tester {guild_id}",
            ),
            guild=channel.guild,
            channel=SimpleNamespace(typing=lambda: Typing(), send=AsyncMock()),
        )

    async def run():
        first = asyncio.create_task(handler._records(None, message(101), ""))
        await first_started.wait()
        second = asyncio.create_task(handler._records(None, message(202), ""))
        # Confirm the second command reached the lock boundary, then prove it
        # cannot enter the selection/start phase before the first commit.
        await second_waiting.wait()
        await asyncio.sleep(0.05)
        assert starts == [graph["sets"][0]]
        release_first.set()
        await asyncio.gather(first, second)

    asyncio.run(run())

    assert starts == graph["sets"]
    assert rotation["next"] == 0



def test_cancelled_voice_command_drains_rotation_commit_before_unlocking(monkeypatch, tmp_path):
    """Once playback starts, cancellation must not expose the old rotation slot."""
    import asyncio
    import threading
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.audio import library, setlist
    from utils.commands import music_handler as handler

    crate = [
        R.library.Record(f"/music/{i}.mp3", "Artist", f"Track {i}", 124, "8A", "House")
        for i in range(8)
    ]
    graph = {"sets": [
        [r.path for r in crate[:4]],
        [r.path for r in crate[4:]],
    ]}
    rotation = {"next": 0}
    starts = []
    commit_entered = threading.Event()
    commit_release = threading.Event()

    monkeypatch.setattr(handler, "config", SimpleNamespace(get=lambda _key, default=None: default))
    monkeypatch.setattr(library, "load", lambda _path: crate)
    monkeypatch.setattr(setlist, "load", lambda: graph)
    monkeypatch.setattr(setlist, "_rotation_path", lambda: tmp_path / "set_rotation.json")
    monkeypatch.setattr(setlist, "peek_next_set", lambda _g, _crate: graph["sets"][rotation["next"]])

    def advance(_graph, _crate):
        commit_entered.set()
        if not commit_release.wait(3):
            raise TimeoutError("test did not release the rotation commit")
        rotation["next"] = (rotation["next"] + 1) % len(graph["sets"])
        return True

    monkeypatch.setattr(setlist, "advance_rotation", advance)

    async def start(_channel, _crate, _first, **kwargs):
        starts.append(list(kwargs["set_list"]))
        return object()

    monkeypatch.setattr(R, "start_records", start)

    class Typing:
        async def __aenter__(self):
            return None
        async def __aexit__(self, *_args):
            return False

    def message(guild_id):
        channel = SimpleNamespace(
            guild=SimpleNamespace(id=guild_id, me=object()),
            name=f"voice {guild_id}",
            permissions_for=lambda _me: SimpleNamespace(connect=True, speak=True),
        )
        return SimpleNamespace(
            author=SimpleNamespace(voice=SimpleNamespace(channel=channel),
                                   display_name=f"tester {guild_id}"),
            guild=channel.guild,
            channel=SimpleNamespace(typing=lambda: Typing(), send=AsyncMock()),
        )

    async def run():
        first = asyncio.create_task(handler._records(None, message(101), ""))
        assert await asyncio.to_thread(commit_entered.wait, 2.0)

        # The records session is live and its rotation commit is in a worker.
        first.cancel()
        second = asyncio.create_task(handler._records(None, message(202), ""))
        await asyncio.sleep(0.05)
        assert starts == [graph["sets"][0]]

        commit_release.set()
        result = await asyncio.gather(first, second, return_exceptions=True)
        assert isinstance(result[0], asyncio.CancelledError)
        assert result[1] is None

    try:
        asyncio.run(run())
    finally:
        commit_release.set()

    assert starts == graph["sets"]
    assert rotation["next"] == 0


def test_a_saved_set_can_be_picked_by_number_and_the_rotation_stays(monkeypatch, tmp_path):
    """`!music records 2` plays the second saved set; the next plain
    `!music records` still plays the one the rotation was on."""
    from utils.audio import setlist
    started = []

    async def succeed(kwargs):
        started.append(kwargs.get("set_list"))
        return object()

    handler, msg, calls, chosen = _records_command_fixture(monkeypatch, succeed, tmp_path)
    second = list(reversed(chosen))
    monkeypatch.setattr(setlist, "load", lambda: {"sets": [chosen, second]})
    asyncio.run(handler._records(None, msg, "2"))
    assert calls == ["start"] and started == [second]
    assert "set 2" in msg.channel.send.await_args.kwargs["embed"].description

    asyncio.run(handler._records(None, msg, "9"))
    assert calls == ["start"]
    assert "goes up to 2" in msg.channel.send.await_args.kwargs["embed"].description


def test_the_saved_sets_are_listed_by_number(monkeypatch, tmp_path):
    from utils.audio import setlist

    async def succeed(_kwargs):
        return object()

    handler, msg, calls, chosen = _records_command_fixture(monkeypatch, succeed, tmp_path)
    monkeypatch.setattr(setlist, "load", lambda: {"sets": [chosen, list(reversed(chosen))]})
    asyncio.run(handler._records(None, msg, "sets"))
    assert calls == []
    text = msg.channel.send.await_args.kwargs["embed"].description
    assert "**1.**" in text and "**2.**" in text and "← next" in text


def test_a_finished_mix_is_number_one_and_plays_whole_without_the_crate(monkeypatch, tmp_path):
    started = []

    async def succeed(kwargs):
        started.append((kwargs["premixed"], kwargs["set_list"]))
        return object()

    handler, msg, calls, _ = _records_command_fixture(monkeypatch, succeed, tmp_path)
    mix = tmp_path / "Kaia Voices (Ghost in the Shell Mix).mp3"
    mix.touch()
    _with_mixes(monkeypatch, mix)
    monkeypatch.setattr(R.library, "load", lambda _: pytest.fail("should not use the crate"))
    asyncio.run(handler._records(None, msg, "1"))
    assert calls == ["start"] and started == [(True, None)]         # and the rotation stays
    assert "Kaia Voices (Ghost in the Shell Mix)" in msg.channel.send.await_args.kwargs["embed"].description


def test_her_sets_are_numbered_after_the_finished_mixes(monkeypatch, tmp_path):
    """The number in the list, the number the command takes and the number in
    the booth are one number."""
    from utils.audio import dj_dashboard, setlist
    started = []

    async def succeed(kwargs):
        started.append(kwargs["set_list"])
        return object()

    handler, msg, calls, chosen = _records_command_fixture(monkeypatch, succeed, tmp_path)
    second = list(reversed(chosen))
    monkeypatch.setattr(setlist, "load", lambda: {"sets": [chosen, second]})
    mix = tmp_path / "An Hour.mp3"
    mix.touch()
    _with_mixes(monkeypatch, mix)
    monkeypatch.setattr(R, "probe_seconds", lambda _path: 3600.0)

    asyncio.run(handler._records(None, msg, "sets"))
    lines = msg.channel.send.await_args.kwargs["embed"].description.splitlines()
    assert lines[0] == "**1.** An Hour · one continuous mix · ~60 min"
    assert lines[1].startswith("**2.**") and lines[1].endswith("← next") and lines[3].startswith("**3.**")

    asyncio.run(handler._records(None, msg, "2"))
    asyncio.run(handler._records(None, msg, "3"))
    assert started == [chosen, second]
    asyncio.run(handler._records(None, msg, "4"))
    assert calls == ["start", "start"]
    assert "goes up to 3" in msg.channel.send.await_args.kwargs["embed"].description

    crate = R.library.load("")
    booth = SimpleNamespace(crate=crate, graph={"sets": [chosen, second]}, played=[], now=None, set_list=None)
    assert [(x["i"], x["n"]) for x in dj_dashboard.sets(booth)["sets"]] == [(0, 2), (1, 3)]


def test_the_shows_of_a_series_are_one_line(monkeypatch, tmp_path):
    async def succeed(_kwargs):
        return object()

    handler, msg, _calls, _ = _records_command_fixture(monkeypatch, succeed, tmp_path)
    shows = [tmp_path / f"Kaia After Hours {n} - Show {n}.mp3" for n in range(1, 67)]
    for path in shows[:1] + shows[2:]:
        path.touch()
    last = tmp_path / "Kaia Voices (Ghost in the Shell Mix).mp3"
    last.touch()
    _with_mixes(monkeypatch, *shows, last)
    monkeypatch.setattr(R, "probe_seconds", lambda path: 3600.0 if path == str(last) else pytest.fail("66 files to open"))
    asyncio.run(handler._records(None, msg, "list"))
    lines = msg.channel.send.await_args.kwargs["embed"].description.splitlines()
    assert lines[0] == ("**1–66.** Kaia After Hours · 66 shows · `!music records 1` through `66` plays one"
                        " · file missing: 2")
    assert lines[1].startswith("**67.** Kaia Voices") and lines[2].startswith("**68.**")


def test_a_missing_mix_keeps_its_number_and_says_so(monkeypatch, tmp_path):
    async def succeed(_kwargs):
        return object()

    handler, msg, calls, _ = _records_command_fixture(monkeypatch, succeed, tmp_path)
    _with_mixes(monkeypatch, tmp_path / "Gone.mp3")
    asyncio.run(handler._records(None, msg, "1"))
    assert calls == []
    assert "isn't there" in msg.channel.send.await_args.kwargs["embed"].description
    asyncio.run(handler._records(None, msg, "sets"))
    lines = msg.channel.send.await_args.kwargs["embed"].description.splitlines()
    assert "missing" in lines[0] and lines[1].startswith("**2.**")


def test_settings_that_do_not_load_leave_her_sets_listed(monkeypatch):
    """Where the settings can't be read there are no finished mixes, and the list and the booth still work."""
    from utils.audio import library
    from utils.infrastructure.system.yaml_config import config

    def refuse(key, default=None):
        raise ValueError("Configuration validation failed:\n  - no token")

    monkeypatch.setattr(config, "get", refuse)
    assert library.finished_mixes() == []


def test_a_mix_answers_to_its_name_where_no_record_does(monkeypatch, tmp_path):
    started = []

    async def succeed(kwargs):
        started.append(kwargs["premixed"])
        return object()

    handler, msg, calls, _ = _records_command_fixture(monkeypatch, succeed, tmp_path)
    mix = tmp_path / "One Hour.mp3"
    mix.touch()
    _with_mixes(monkeypatch, mix)
    asyncio.run(handler._records(None, msg, "hour"))
    asyncio.run(handler._records(None, msg, "one"))                 # a record in the crate is called "One"
    assert started == [True, False]


def test_premix_never_launches_graph_or_profile_workers(monkeypatch):
    from utils.audio import set_script
    monkeypatch.setattr(setlist, "load", lambda: pytest.fail("should not read the graph"))
    monkeypatch.setattr(set_script, "load", lambda: pytest.fail("should not read blend plans"))
    rec = R.library.Record("/test/show.flac", "Kaia", "Show", None, None, "Mix")
    session = R.RecordsSession(MagicMock(), [rec], "tester", premixed=True)
    session._changed(rec)
    assert session._skill_profile_queue.empty()
    assert not session.graph and not session.scripts


def test_a_long_list_of_sets_is_sent_whole_in_as_many_messages_as_it_takes(monkeypatch, tmp_path):
    """Past 4,096 characters Discord takes no more of an embed: the last sets
    were cut from the list without a word."""
    async def succeed(_kwargs):
        return object()

    handler, msg, _calls, _chosen = _records_command_fixture(monkeypatch, succeed, tmp_path)
    from utils.audio import dj_dashboard
    monkeypatch.setattr(dj_dashboard, "new_songs", lambda: ["Fresh One", "Fresh Two"])
    _with_mixes(monkeypatch, *(tmp_path / f"A mix with quite a long name to it, number {i} of them.mp3" for i in range(1, 91)))
    asyncio.run(handler._records(None, msg, "sets"))
    sent = [c.kwargs["embed"] for c in msg.channel.send.await_args_list]
    assert len(sent) > 1 and all(len(e.description) <= 4096 for e in sent)
    lines = "\n".join(e.description for e in sent).splitlines()
    assert [n for n in range(1, 91) if not any(line.startswith(f"**{n}.** A mix with") for line in lines)] == []
    assert [bool(e.footer.text) for e in sent] == [False] * (len(sent) - 1) + [True]
    assert sent[0].title.endswith(f"(1/{len(sent)})")
    assert "2 songs in the music folder are not in the crate yet: Fresh One, Fresh Two" in sent[-1].description
