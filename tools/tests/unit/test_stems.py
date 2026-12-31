import io
import json
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from utils.audio import library, records as R, stems

BEAT = 0.5


def _map(seconds=200.0, sung=(), chroma=0, rhythm=-12.0):
    n, c = int(seconds * stems.RATE), np.full((int(seconds * stems.CHROMA_RATE), 12), 0.02, dtype=np.float32)
    for k, w in ((chroma, 1.0), (chroma + 7, 0.8), (chroma + 4, 0.6)):
        c[:, k % 12] = w
    voice = np.full(n, -80.0, dtype=np.float32)
    for a, b in sung:
        voice[int(a * stems.RATE):int(b * stems.RATE)] = -16.0
    return stems.Map(np.full(n, -10.0, dtype=np.float32), voice, np.full(n, -16.0, dtype=np.float32),
                     np.full(n, rhythm, dtype=np.float32), c)


def _plan(drop=100.0, beats=64, ratio=1.0, offset=0.0):
    """Swap at drop + 16 s; the incoming's own second 0 is at `drop`."""
    return R.Plan("blend", drop, drop, beats * BEAT, BEAT, ratio, None, offset)


def _up(v, side, times):
    return np.array([getattr(v, side)(float(t)) for t in times])


# ── where a record sings ─────────────────────────────────────────────

def test_a_breath_does_not_end_a_line_and_a_bleed_is_not_one():
    n = 20 * stems.RATE
    mix, voice = np.full(n, -10.0), np.full(n, -70.0)
    voice[2 * stems.RATE:4 * stems.RATE] = -15.0
    voice[int(4.2 * stems.RATE):6 * stems.RATE] = -15.0        # 0.2 s of breath
    voice[9 * stems.RATE:11 * stems.RATE] = -26.0              # 16 dB under: bleed
    voice[13 * stems.RATE:13 * stems.RATE + 2] = -12.0         # a click
    assert stems.find_lines(mix, voice) == [(2.0, 6.0)]


def test_a_quiet_passage_is_not_a_voice_because_everything_is_quiet():
    assert stems.find_lines(np.full(200, -50.0), np.full(200, -52.0)) == []


# ── who sings when ───────────────────────────────────────────────────

def test_two_voices_are_never_up_together():
    plan = _plan()
    v = stems.arrange(plan, 1.0, _map(sung=[(90, 140)]), _map(sung=[(0, 60)]))
    times = np.arange(plan.drop, plan.done, 0.05)
    both = (_up(v, "outgoing", times)[:, 0] > 0) & (_up(v, "incoming", times)[:, 0] > 0)
    assert not both.any()
    assert _up(v, "outgoing", times)[0, 0] == 1.0 and _up(v, "incoming", times)[-1, 0] == 1.0


def test_the_old_voice_finishes_the_line_it_is_singing_at_the_swap():
    plan = _plan()                                              # swap at 116
    v = stems.arrange(plan, 1.0, _map(sung=[(112, 118.5), (120, 125)]), _map())
    assert v.out_off == pytest.approx(118.5, abs=0.1)
    # …and one that began just before it never starts.
    v = stems.arrange(plan, 1.0, _map(sung=[(115.5, 125)]), _map())
    assert v.out_off == pytest.approx(115.5, abs=0.1)


def test_a_line_with_no_end_in_reach_is_cut_on_the_bar():
    v = stems.arrange(_plan(), 1.0, _map(sung=[(90, 160)]), _map())
    assert v.out_off == 116.0 and "cut on the bar" in v.note


def test_the_new_voice_comes_in_on_a_line_of_its_own():
    # Own second 16 is the swap: it is in the middle of a line there.
    v = stems.arrange(_plan(), 1.0, _map(), _map(sung=[(14, 18), (19, 24)]))
    assert v.in_on == pytest.approx(119.0, abs=0.1)
    # It waits for the old one to be gone, too.
    v = stems.arrange(_plan(), 1.0, _map(sung=[(110, 119.5)]), _map(sung=[(17, 18), (21, 25)]))
    assert v.in_on >= v.out_off


def test_the_new_voice_is_never_sung_over_the_old_record():
    """Before the swap the old record has the drums and the bass and the new
    one's own music is down, so its singer would be alone over somebody else's
    record: not with nobody singing there, nor with notes that agree."""
    sung = [(8, 11)]
    for old in (_map(chroma=2), _map(chroma=3), _map(sung=[(105, 112)], chroma=2)):
        v = stems.arrange(_plan(), 1.0, old, _map(sung=sung, chroma=2))
        assert v.in_on >= 116.0


def test_the_times_follow_both_records_stretch():
    plan = _plan(ratio=1.05, offset=20.0)
    own = 20.0 + 17.0 * 1.05                                    # own second of a line one second after the swap
    v = stems.arrange(plan, 0.98, _map(sung=[(112 * 0.98, 118 * 0.98)]), _map(sung=[(own, own + 3)]))
    assert v.out_off == pytest.approx(118.0, abs=0.1)
    assert v.in_on == pytest.approx(118.0, abs=0.1) or v.in_on >= v.out_off - 0.06


# ── melodies ─────────────────────────────────────────────────────────

def test_melodies_that_agree_hand_over_and_those_that_clash_are_never_up_together():
    plan, times = _plan(), np.arange(100, 132, 0.02)
    agree = stems.arrange(plan, 1.0, _map(chroma=5), _map(chroma=5))
    clash = stems.arrange(plan, 1.0, _map(chroma=5), _map(chroma=6))
    assert agree.agree > 0.9 and clash.agree < stems.AGREE
    for v, overlap in ((agree, True), (clash, False)):
        o, i = _up(v, "outgoing", times)[:, 1], _up(v, "incoming", times)[:, 1]
        assert bool(((o > 0.3) & (i > 0.3)).any()) is overlap
        assert (o[0], i[0]) == (1.0, 0.0) and o[-1] == pytest.approx(0, abs=1e-6) and i[-1] == 1.0
    moved = stems.arrange(plan, 1.0, _map(chroma=5), _map(chroma=4), semitones=1)
    assert moved.agree == pytest.approx(agree.agree, abs=0.01), "the key sync is not counted"


def test_intervals_a_dj_would_mix_score_above_those_that_clash():
    x = _map(chroma=0).chroma[:60]
    score = {k: stems.agreement(x, x, k) for k in range(12)}
    assert min(score[k] for k in (0, 5, 7)) > max(score[k] for k in (1, 6, 11))
    assert stems.agreement(x, np.zeros((10, 12)), 0) is None


def test_thin_drums_ride_in_with_their_melody_only_where_it_agrees():
    thin = _map(chroma=3, rhythm=-40.0)
    assert stems.arrange(_plan(), 1.0, _map(chroma=3), thin).hold == stems.MELODY_HOLD
    assert stems.arrange(_plan(), 1.0, _map(chroma=4), thin).hold == 0.0


def test_a_record_not_separated_is_left_to_the_bands():
    assert stems.arrange(_plan(), 1.0, None, None) is None
    v = stems.arrange(_plan(), 1.0, None, _map(sung=[(0, 40)]))
    assert v.outgoing(130.0) == (1.0, 1.0) and v.incoming(101.0)[0] == 0.0
    cut = R.Plan("cut", 100.0, 100.0, 0.5, BEAT, 1.0, None, 0.0)
    assert stems.arrange(cut, 1.0, _map(), _map()) is None


def test_a_held_back_voice_lets_the_drums_mids_in():
    t = np.array([112.0])
    plain, split = _plan(), _plan()
    split.voices = stems.arrange(split, 1.0, _map(), _map())
    assert R.gains(plain, t)[4][0] == pytest.approx(R.MID_HOLD)
    assert R.gains(split, t)[4][0] == pytest.approx(R.RHYTHM_HOLD)
    assert R.presence(split, t, R.gains(split, t))[1][0] > R.presence(plain, t, R.gains(plain, t))[1][0]


def test_the_old_mids_hold_until_its_line_has_ended():
    plan = _plan()
    plan.voices = stems.arrange(plan, 1.0, _map(sung=[(110, 119)]), _map())
    t = np.array([118.9])
    assert R.gains(plan, t)[1][0] == 1.0 and R.gains(_plan(), t)[1][0] < 0.2


# ── a deck in parts ──────────────────────────────────────────────────

REC = library.Record("/m/a.mp3", "a", "t", 120.0, "8A", "House")


def _eight(frames=60, whole=8000, rhythm=1000, melody=3000, voice=4000):
    x = np.zeros((frames * R.FRAME_SAMPLES, 8), dtype=np.int16)
    x[:, 0:2], x[:, 2:4], x[:, 4:6], x[:, 6:8] = whole, rhythm, melody, voice
    return x.tobytes()


@pytest.fixture
def parts(monkeypatch):
    opened = []

    def fake(path, ratio=1.0, gain=0.0, offset=0.0, semitones=0, stems=None):
        opened.append(stems)
        return io.BytesIO(_eight() if stems else np.full((30 * R.FRAME_SAMPLES, 2), 7000, dtype=np.int16).tobytes())

    monkeypatch.setattr(R, "open_pcm", fake)
    monkeypatch.setattr(R, "_stem_file", lambda path: "/m/a.flac")
    return fake, opened


def _deck(fake):
    d = R.Deck(REC, 1.0, 1.2, fake)
    assert R._wait_deck(d, 20, 2.0)
    return d


def _frame(d):
    return np.frombuffer(d.frame(), dtype=np.int16).reshape(-1, 2)


def test_a_deck_with_everything_up_is_the_record_itself(parts):
    d = _deck(parts[0])
    assert d.streams == R.STEM_STREAMS and (_frame(d) == 8000).all() and d.stem_levels == (1.0, 1.0)
    d.close()


def test_a_voice_goes_in_sixty_milliseconds_without_a_jump_and_comes_back(parts):
    d = _deck(parts[0])
    _frame(d)
    d.stem_target = (0.0, 1.0)
    heard = np.concatenate([_frame(d)[:, 0] for _ in range(5)]).astype(int)
    assert heard[-1] == 1000 + 3000 and d.stem_levels[0] == 0.0
    assert np.abs(np.diff(heard)).max() < 40
    d.stem_target = (1.0, 1.0)
    back = np.concatenate([_frame(d)[:, 0] for _ in range(5)]).astype(int)
    assert back[-1] == 8000 and np.abs(np.diff(back)).max() < 40
    d.close()


def test_a_deck_opened_with_a_voice_off_never_lets_it_out(parts):
    d = _deck(parts[0])
    d.stem_target = (0.0, 0.0)
    assert (_frame(d) == 1000).all()
    d.close()


def test_stems_that_will_not_decode_play_the_record_whole(monkeypatch):
    opened = []

    def fake(path, ratio=1.0, gain=0.0, offset=0.0, semitones=0, stems=None):
        opened.append(stems)
        return io.BytesIO(b"" if stems else np.full((30 * R.FRAME_SAMPLES, 2), 7000, dtype=np.int16).tobytes())

    monkeypatch.setattr(R, "open_pcm", fake)
    monkeypatch.setattr(R, "_stem_file", lambda path: "/m/broken.flac")
    d = _deck(fake)
    assert opened == ["/m/broken.flac", None] and d.streams == 1 and (_frame(d) == 7000).all()
    assert d.stem_levels is None
    d.close()


def test_only_the_real_decoder_is_asked_for_parts(parts, monkeypatch):
    d = R.Deck(REC, 1.0, 1.0, lambda p, r, **kw: io.BytesIO(b"\0" * R.FRAME_BYTES * 30))
    assert d.streams == 1
    d.close()


def test_the_decoder_takes_the_record_apart_before_it_is_stretched(monkeypatch):
    seen = {}
    monkeypatch.setattr(R, "subprocess", SimpleNamespace(
        Popen=lambda args, **kw: seen.setdefault("args", args), PIPE=-1, DEVNULL=-3))
    from utils.audio import beatgrid
    beatgrid.stretch_filter(1.02, 1)                # asks ffmpeg what it has, once, outside the fake
    R.open_pcm("/m/a.mp3", 1.02, -2.0, 31.5, 1, "/m/a.flac")
    a = seen["args"]
    assert [a[i + 1] for i, x in enumerate(a) if x == "-ss"] == ["31.5000", "31.5000"], "both from the same place"
    graph = a[a.index("-filter_complex") + 1]
    assert graph.index("amerge") < graph.index("pan=7.1|c0=c0|c1=c1|c2=0.5*c0") < graph.index("c2=c2+c3")
    assert "-ac" not in a and a[-1] == "pipe:1"
    seen.clear()
    R.open_pcm("/m/a.mp3", 1.0)
    assert "-filter_complex" not in seen["args"] and seen["args"][seen["args"].index("-ac") + 1] == "2"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("ratio, kind", [(1.0, ".opus"), (1.03, ".opus"), (1.03, ".flac")])
def test_each_part_is_in_its_own_stream_and_in_no_other(tmp_path, ratio, kind):
    """A real decode of a real separation: the voice turned off is gone."""
    rate, n = 44100, 6 * 44100
    t = np.arange(n) / rate
    tone = {k: 0.2 * np.sin(2 * np.pi * f * t) for k, f in
            (("rhythm", 210), ("mel_l", 530), ("mel_r", 730), ("voice_l", 1130), ("voice_r", 1530))}
    whole = np.stack([tone["rhythm"] + tone["mel_l"] + tone["voice_l"], tone["rhythm"] + tone["mel_r"] + tone["voice_r"]])
    record, parts = tmp_path / "r.wav", tmp_path / "r.opus"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "2", "-i", "pipe:0", str(record)],
                   input=whole.T.astype(np.float32).tobytes(), check=True)
    from tools.maintenance import record_stems as tool
    tool.write(parts, np.stack([tone["mel_l"], tone["mel_r"]]), np.stack([tone["voice_l"], tone["voice_r"]]))
    if kind != parts.suffix:                                 # as they were written before
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(parts), str(parts.with_suffix(kind))], check=True)
        parts = parts.with_suffix(kind)

    proc = R.open_pcm(str(record), ratio, 0.0, 1.0, 0, str(parts))
    raw = proc.stdout.read()
    proc.wait(timeout=20)
    x = np.frombuffer(raw[:len(raw) // 16 * 16], dtype=np.int16).reshape(-1, 8)[48000:48000 * 4].astype(float) / 32768
    assert len(x) == 48000 * 3
    power = np.abs(np.fft.rfft(x * np.hanning(len(x))[:, None], axis=0))

    def heard(channel, f):
        k = int(round(f * 3))
        return power[k - 60:k + 61, channel].max()

    where = {"mel_l": 4, "mel_r": 5, "voice_l": 6, "voice_r": 7}
    for name, home in where.items():
        f = {"mel_l": 530, "mel_r": 730, "voice_l": 1130, "voice_r": 1530}[name]
        own = heard(home, f)
        for c in range(2, 8):
            if c != home:
                assert heard(c, f) < own * 0.02, f"{name} is in stream channel {c}"
    assert heard(2, 210) > 20 * heard(4, 210) and heard(2, 210) > 20 * heard(6, 210)
    assert heard(0, 530) > 0.5 * heard(4, 530) and heard(1, 1530) > 0.5 * heard(7, 1530)     # the record, whole


# ── a hand on it ─────────────────────────────────────────────────────

def test_a_hand_on_vocal_is_over_kaias_and_goes_back_with_the_record():
    c = R.Controls()
    assert c.stem_levels(1, (0.0, 0.4)) == (0.0, 0.4)
    assert c.set(1, "vocal", 1) and c.stem_levels(1, (0.0, 0.4)) == (1.0, 0.4)
    assert c.set(1, "melody", 0) and c.stem_levels(1, (0.0, 0.4)) == (1.0, 0.0)
    assert c.state()["stems"]["1"] == {"vocal": 1.0, "melody": 0.0}
    for bad in (True, 2, -1, "on", 0.5):
        assert not c.set(1, "vocal", bad)
    assert not c.set(3, "vocal", 1) and not c.set(None, "vocal", 1)
    c.release_stems(1)
    assert c.stem_levels(1, (0.0, 0.4)) == (0.0, 0.4)
    c.set(2, "vocal", 0)
    c.reset()
    assert c.stem_levels(2, (1.0, 1.0)) == (1.0, 1.0)


def test_the_mixer_aims_both_decks_by_the_plan_and_the_hand():
    class D:
        def __init__(self, slot, path="/m/a.mp3"):
            self.slot, self.stem_target, self.record = slot, None, SimpleNamespace(path=path)
    # A half-constructed Discord AudioSource tries to close decks it never opened.
    class Mixer:
        _aim_stems = R.CrossfadeSource._aim_stems

    src = Mixer()
    src.controls, src._splice = R.Controls(), None
    plan, cur, inc = _plan(), D(1), D(2)
    plan.voices = stems.arrange(plan, 1.0, _map(sung=[(90, 160)]), _map(sung=[(0, 60)]))
    src._aim_stems(cur, inc, plan, 104.0)
    assert cur.stem_target[0] == 1.0 and inc.stem_target == (0.0, 0.0)
    src._aim_stems(cur, inc, plan, 131.0)
    assert cur.stem_target == (0.0, pytest.approx(0, abs=1e-6)) and inc.stem_target[0] == 1.0
    src.controls.set(2, "vocal", 0)
    src._aim_stems(cur, inc, plan, 131.0)
    assert inc.stem_target[0] == 0.0
    src.controls.stem_owner[2] = "/m/a.mp3"
    src._aim_stems(cur, D(2, "/m/b.mp3"), plan, 131.0)          # another record in that channel: not its setting
    assert src.controls.stems[2]["vocal"] is None
    src._aim_stems(cur, None, None, 0.0)                        # called off: the old record is whole again
    assert cur.stem_target == (1.0, 1.0)


# ── what is kept ─────────────────────────────────────────────────────

def test_a_map_is_kept_by_the_audio_and_the_stems_count_only_once_it_is_there(monkeypatch, tmp_path):
    monkeypatch.setattr(stems, "STEM_DIR", tmp_path)
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: "v1:abc")
    stems._MEM.clear()
    flac, npz = stems.files("/m/a.mp3")
    flac.write_bytes(b"x")
    assert stems.audio("/m/a.mp3") is None
    stems.save_map(npz, _map(20.0, sung=[(2, 5)]))
    assert stems.load("/m/a.mp3").lines() == [(2.0, 5.0)] and stems.audio("/m/a.mp3") == str(flac)
    monkeypatch.setattr(stems, "VERSION", stems.VERSION + 1)
    stems._MEM.clear()
    assert stems.audio("/m/a.mp3") is None, "separated for an older version"


def test_parts_written_as_flac_are_read_until_there_is_an_opus(monkeypatch, tmp_path):
    monkeypatch.setattr(stems, "STEM_DIR", tmp_path)
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: "v2:abc")
    stems._MEM.clear()
    new, npz = stems.files("/m/a.mp3")
    assert new.suffix == ".opus", "what is written now"
    stems.save_map(npz, _map(20.0, sung=[(2, 5)]))
    old = new.with_suffix(".flac")
    old.write_bytes(b"x")
    assert stems.audio("/m/a.mp3") == str(old) and stems._held("v2:abc")
    new.write_bytes(b"x")
    assert stems.audio("/m/a.mp3") == str(new)
    old.unlink()
    assert stems.audio("/m/a.mp3") == str(new) and stems._held("v2:abc")


def test_nothing_is_separated_by_a_test_run():
    assert stems.separate_in_background([REC]) is False


def test_a_mix_or_a_broken_file_is_not_queued_again_at_every_set(monkeypatch, tmp_path):
    from utils.audio import setlist
    monkeypatch.setattr(stems, "STEM_DIR", tmp_path)
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: f"v2:{p[3:]}")
    crate = [SimpleNamespace(path=f"/m/{n}") for n in ("done", "todo", "mix", "clip", "new")]
    graph = {"records": {"/m/mix": {"seconds": 3600.0}, "/m/clip": {"seconds": 6.0}, "/m/todo": {"seconds": 300.0}}}
    flac, npz = stems.files("/m/done")
    flac.write_bytes(b"x")
    stems.save_map(npz, _map(20.0, sung=[(2, 5)]))
    assert [r.path for r in stems.unseparated(crate, graph)] == ["/m/todo", "/m/new"]
    assert setlist.identity({}, "/m/done") == "v2:done"


@pytest.mark.parametrize("breaks", ["file", "rows", "thread"])
def test_a_separation_that_cannot_start_can_be_started_again(monkeypatch, tmp_path, breaks):
    """Any failure before the worker ran left the job marked as running until the bot was
    restarted, and its list of records on the disk."""
    import tempfile
    import threading
    from utils.infrastructure.monitoring import telemetry_paths
    monkeypatch.setattr(telemetry_paths, "is_test_run", lambda: False)
    monkeypatch.setattr(stems.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(stems, "unseparated", lambda crate, graph=None: list(crate))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    ran, done = [], threading.Event()

    def child(cmd, **k):
        ran.append(cmd)
        return SimpleNamespace(returncode=0, stdout="all done", stderr="")
    monkeypatch.setattr(subprocess, "run", child)
    broken = {"file": (tempfile, "mkstemp"), "rows": (json, "dump"), "thread": (threading.Thread, "start")}[breaks]
    with monkeypatch.context() as m:
        def fail(*a, **k):
            raise OSError("no room")
        m.setattr(*broken, fail)
        assert stems.separate_in_background([REC]) is False
    assert not stems._running.locked() and list(tmp_path.iterdir()) == [] and not ran
    real = stems.os.remove
    monkeypatch.setattr(stems.os, "remove", lambda p: (real(p), done.set()))
    assert stems.separate_in_background([REC]) is True
    assert done.wait(5) and len(ran) == 1 and list(tmp_path.iterdir()) == []
    assert stems._running.acquire(timeout=2)
    stems._running.release()
