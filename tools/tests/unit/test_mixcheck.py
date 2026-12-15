"""The ear: whether a blend's beats lock, measured on the records themselves.

Click tracks with known offsets — the judge must report the offset to the
millisecond, correct it, and refuse a pair whose beats share no pulse.
"""
import numpy as np
import pytest

from utils.audio import mixcheck as M
from utils.audio.beatgrid import RATE


def clicks(bpm, secs, offset=0.0, pattern=(1, 1, 1, 1), jitter=0.0, seed=0):
    """A kick-like thump on the beats `pattern` marks."""
    rng = np.random.default_rng(seed)
    x = np.zeros(int(secs * RATE), np.float32)
    n = np.arange(int(0.08 * RATE))
    burst = np.sin(2 * np.pi * 60 * n / RATE) * np.exp(-n / (0.02 * RATE))
    beat, t, i = 60 / bpm, offset, 0
    while t < secs - 0.1:
        if pattern[i % len(pattern)]:
            s = int((t + rng.uniform(-jitter, jitter)) * RATE)
            x[s:s + len(burst)] += burst
        t += beat
        i += 1
    return M.kick_envelope(x)


BPM, BEAT = 128, 60 / 128
OUT = None


def setup_module():
    global OUT
    OUT = clicks(BPM, 120)


@pytest.mark.parametrize("off_ms", [0, 8, -30, 54, 100])
def test_the_offset_is_measured_to_the_millisecond(off_ms):
    inc = clicks(BPM, 120, offset=0.5)
    start = 16 * BEAT + off_ms / 1000 - 0.5
    v = M.judge(M.bar_lags(OUT, 1.0, inc, 1.0, start, 0.0, 16 * BEAT, 32 * BEAT, BEAT))
    assert v.median_ms == pytest.approx(off_ms, abs=1.0)
    assert v.locked == (abs(off_ms) <= M.LOCK_S * 1000)
    if not v.locked:
        assert v.correction_ms == pytest.approx(off_ms, abs=1.0)


def test_a_stretched_record_is_measured_in_played_time():
    from utils.audio import library
    inc = clicks(132, 120, offset=0.3)
    r = library.tempo_ratio(BPM, 132)
    v = M.judge(M.bar_lags(OUT, 1.0, inc, r, 16 * BEAT - 0.3 / r, 0.0, 16 * BEAT, 32 * BEAT, BEAT))
    assert v.locked and abs(v.median_ms) < 1.5


def test_beats_that_share_no_pulse_are_not_a_blend():
    """Two grooves whose hits scatter against each other: no lag agreed, no
    correction offered — the transition must be a switch."""
    inc = clicks(BPM, 120, offset=0.5, pattern=(1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 1), jitter=0.09, seed=3)
    v = M.judge(M.bar_lags(OUT, 1.0, inc, 1.0, 16 * BEAT - 0.5, 0.0, 16 * BEAT, 32 * BEAT, BEAT))
    assert not v.locked and v.correction_ms is None


def test_a_drifting_pair_is_not_locked():
    inc = clicks(128.6, 120, offset=0.5)
    v = M.judge(M.bar_lags(OUT, 1.0, inc, 1.0, 16 * BEAT - 0.5, 0.0, 16 * BEAT, 64 * BEAT, BEAT))
    assert not v.locked


def test_an_off_beat_hit_is_never_chosen():
    """The search reaches a quarter beat: something on the off-beat (a rolling
    bassline) cannot become the alignment."""
    inc = clicks(BPM, 120, offset=0.5)
    start = 16 * BEAT + BEAT / 2 - 0.5                 # every hit exactly on the off-beat
    v = M.judge(M.bar_lags(OUT, 1.0, inc, 1.0, start, 0.0, 16 * BEAT, 32 * BEAT, BEAT))
    assert not v.locked and (v.correction_ms is None or abs(v.correction_ms) <= BEAT / 4 * 1000 + 1)


def test_verify_moves_a_blend_by_the_measured_amount(monkeypatch):
    from types import SimpleNamespace
    from utils.audio import library, setlist
    inc = clicks(BPM, 120, offset=0.5)
    monkeypatch.setattr(library, "audio_signature", lambda path, **_kwargs: path)
    def fake_envelope(path, band="kick"):
        env = OUT if path == "out" else inc
        M._MEM[(path, band)] = (path, env)
        return env
    monkeypatch.setattr(M, "envelope", fake_envelope)
    M._MEM.clear()
    M._levels.clear()
    plan = SimpleNamespace(ratio=1.0, start=16 * BEAT + 0.054 - 0.5, offset=0.0, drop=16 * BEAT,
                           length=32 * BEAT, beat=BEAT)
    v, shift = setlist.verify("out", 1.0, "in", plan)
    assert v.locked and shift == pytest.approx(-0.054, abs=0.002)


def _plan(off_s):
    from types import SimpleNamespace
    return SimpleNamespace(ratio=1.0, start=16 * BEAT + off_s - 0.5, offset=0.0, drop=16 * BEAT,
                           length=32 * BEAT, beat=BEAT)


def test_a_far_move_every_bar_agrees_on_is_still_made(monkeypatch):
    from utils.audio import library, setlist
    inc = clicks(BPM, 120, offset=0.5)
    monkeypatch.setattr(library, "audio_signature", lambda path, **_kwargs: path)
    def fake_envelope(path, band="kick"):
        env = OUT if path == "out" else inc
        M._MEM[(path, band)] = (path, env)
        return env
    monkeypatch.setattr(M, "envelope", fake_envelope)
    M._MEM.clear()
    M._levels.clear()
    off = 0.2 * BEAT                                   # past FAR_MOVE, inside the edge
    assert M.FAR_MOVE <= 0.2 < M.EDGE * M.REACH
    v, shift = setlist.verify("out", 1.0, "in", _plan(off))
    assert v.locked and shift == pytest.approx(-off, abs=0.002)
    assert v.kick_bars == v.kick_agree == 8


def test_a_lag_at_the_edge_of_the_search_moves_nothing(monkeypatch):
    """The search reaches a quarter beat; a lag found there may be the near
    side of a larger one, so the blend is refused where it stands."""
    from utils.audio import library, setlist
    inc = clicks(BPM, 120, offset=0.5)
    monkeypatch.setattr(library, "audio_signature", lambda path, **_kwargs: path)
    def fake_envelope(path, band="kick"):
        env = OUT if path == "out" else inc
        M._MEM[(path, band)] = (path, env)
        return env
    monkeypatch.setattr(M, "envelope", fake_envelope)
    M._MEM.clear()
    M._levels.clear()
    v, shift = setlist.verify("out", 1.0, "in", _plan(0.24 * BEAT))
    assert not v.locked and shift == 0.0 and "edge" in v.why


@pytest.mark.parametrize("ms, bars, agree, moves", [
    (-100, 16, 11, False),        # far, on eleven bars of sixteen
    (-100, 16, 13, True),         # far, on most of them
    (-122, 16, 16, False),        # at the edge of the search, whatever agrees
    (100, 1, 1, False),           # far, on the one bar both kick in
    (100, 3, 3, False),           # far, every shared kick agrees but there are three
    (40, 1, 1, True),             # near: the tracker's own error, corrected as before
    (40, 16, 10, True),
])
def test_how_far_a_blend_may_be_moved_depends_on_the_bars_behind_it(ms, bars, agree, moves):
    v = M.Verdict(False, 16, bars, correction_ms=ms, kick_bars=bars, kick_agree=agree)
    assert (M.move_refused(v, 0.5) == "") == moves


def test_a_verdict_counts_the_bars_both_records_kick_in():
    inc = clicks(BPM, 120, offset=0.5)
    lags = M.bar_lags(OUT, 1.0, inc, 1.0, 16 * BEAT + 0.054 - 0.5, 0.0, 16 * BEAT, 32 * BEAT, BEAT)
    both = [True, True, False, True, True, True, True, False]
    v = M.judge(lags, both)
    assert (v.kick_bars, v.kick_agree) == (6, 6) and (v.bars, v.agree) == (8, 6)   # silence agrees with nothing


def test_five_bars_that_all_agree_lock():
    inc = clicks(BPM, 120, offset=0.5)
    lags = M.bar_lags(OUT, 1.0, inc, 1.0, 16 * BEAT - 0.5, 0.0, 16 * BEAT, 32 * BEAT, BEAT)
    v = M.judge(lags, [True, True, False, True, True, True, False, False])
    assert v.locked and (v.kick_bars, v.kick_agree) == (5, 5)


def test_sets_follow_only_measured_locks():
    from utils.audio import library, setlist
    recs = {f"/m/{c}.mp3": library.Record(path=f"/m/{c}.mp3", artist="", title=c, bpm=125, key="8A", genre="House")
            for c in "abcdefg"}
    edge = {"ms": 0.0, "agree": 14, "bars": 16, "ratio": 1.0}
    chain = list(recs)
    g = {"edges": {a: {b: edge} for a, b in zip(chain, chain[1:])}}
    g["edges"][chain[2]][chain[5]] = edge
    sets = setlist.make_sets(g, recs)
    assert sets
    for s in sets:
        assert len(s) == len(set(s))
        for a, b in zip(s, s[1:]):
            assert b in g["edges"][a]


def _kicks_then_pads(secs_kick, secs_total):
    """Kicks for `secs_kick`, then a soft swell with no kick to the end."""
    env = clicks(BPM, secs_total)
    cut = int(secs_kick * M.ENV_RATE)
    rng = np.random.default_rng(7)
    env[cut:] = np.abs(rng.normal(0, env[:cut].mean() * 0.05, len(env) - cut))
    return env


def _faked(monkeypatch, envs):
    from utils.audio import library
    monkeypatch.setattr(library, "audio_signature", lambda path, **_kwargs: path)

    def fake_envelope(path, band="kick"):
        env = envs[(path, band)]
        M._MEM[(path, band)] = (path, env)
        return env

    monkeypatch.setattr(M, "envelope", fake_envelope)
    M._MEM.clear()
    M._levels.clear()


def test_a_beat_in_one_record_only_is_not_a_lock(monkeypatch):
    """A beatless tail under a groove has nothing to flam with, and was called
    locked for it: the search then looked for records' tails and breakdowns, and
    mixed there at the last moment. A lock is two beats heard together."""
    out = _kicks_then_pads(60, 120)
    inc = clicks(BPM, 120, offset=0.5)
    _faked(monkeypatch, {(p, b): e for p, e in (("out", out), ("in", inc)) for b in ("kick", "hits", "attack")})
    in_pads = M.check("out", 1.0, "in", 1.0, 64.0 - 0.5, 0.0, 64.0, 32 * BEAT, BEAT)
    on_kicks = M.check("out", 1.0, "in", 1.0, 16 * BEAT - 0.5, 0.0, 16 * BEAT, 32 * BEAT, BEAT)
    assert not in_pads.locked and "in only 0 of 8 bars" in in_pads.why
    assert on_kicks.locked and on_kicks.kick_bars == 8


def test_half_the_overlap_must_have_both_beats_in_it():
    inc = clicks(BPM, 120, offset=0.5)
    lags = M.bar_lags(OUT, 1.0, inc, 1.0, 16 * BEAT - 0.5, 0.0, 16 * BEAT, 64 * BEAT, BEAT)
    assert M.judge(lags, [k < 8 for k in range(16)]).locked
    assert not M.judge(lags, [k < 7 for k in range(16)]).locked
    short = M.bar_lags(OUT, 1.0, inc, 1.0, 16 * BEAT - 0.5, 0.0, 16 * BEAT, 16 * BEAT, BEAT)
    assert M.judge(short, [True] * 4).locked and not M.judge(short, [True, True, True, False]).locked


def test_claps_with_no_kick_under_them_are_lined_up_too(monkeypatch):
    out = _kicks_then_pads(60, 120)
    claps_out, claps_in = clicks(BPM, 120, offset=0.0), clicks(BPM, 120, offset=0.56)
    inc = clicks(BPM, 120, offset=0.5)
    _faked(monkeypatch, {("out", "kick"): out, ("out", "hits"): claps_out, ("out", "attack"): claps_out,
                         ("in", "kick"): inc, ("in", "hits"): claps_in, ("in", "attack"): claps_in})
    v = M.check("out", 1.0, "in", 1.0, 64.0 - 0.5, 0.0, 64.0, 32 * BEAT, BEAT)
    assert not v.locked and abs(v.correction_ms) > 30 and v.agree == 8


def _kick_track(seconds, boom_after):
    """A kick a beat: the same knock on the beat, its low end swelling `boom_after`
    seconds later, as kicks do by very different amounts."""
    from utils.audio.beatgrid import RATE
    n = int(seconds * RATE)
    x = np.zeros(n + RATE, dtype=np.float32)
    rng = np.random.default_rng(1)
    knock_t = np.arange(int(0.03 * RATE)) / RATE
    knock = (np.sin(2 * np.pi * 900 * knock_t) + np.diff(rng.normal(0, 1, len(knock_t) + 1))) * np.exp(-knock_t / 0.008)
    boom_t = np.arange(int(0.25 * RATE)) / RATE
    boom = 1.5 * np.sin(2 * np.pi * 55 * boom_t) * (boom_t / max(boom_after, 1e-3)).clip(0, 1) * np.exp(-np.maximum(0, boom_t - boom_after) / 0.06)
    for k in range(int(seconds / BEAT)):
        i = int(k * BEAT * RATE)
        x[i:i + len(knock)] += knock
        x[i:i + len(boom)] += boom
    return x[:n]


def test_two_kicks_are_lined_up_by_their_attack_not_their_low_end(monkeypatch):
    """The low end of one kick swells later than another's, and the bass under
    each differs: lined up by it, the knocks were heard twice, and the blend was
    called locked at 0 ms."""
    quick, slow = _kick_track(40, 0.004), _kick_track(40, 0.06)
    low = M.judge(M.bar_lags(M.kick_envelope(quick), 1.0, M.kick_envelope(slow), 1.0, 8 * BEAT, 0.0, 8 * BEAT, 32 * BEAT, BEAT))
    attack = M.judge(M.bar_lags(M.attack_envelope(quick), 1.0, M.attack_envelope(slow), 1.0, 8 * BEAT, 0.0, 8 * BEAT, 32 * BEAT, BEAT))
    assert abs(low.median_ms) > 8                       # what the low end says of two kicks exactly together
    assert attack.locked and abs(attack.median_ms) < 2 and attack.kick_agree == 8


def test_an_incoming_half_a_beat_out_is_put_on_the_beat(monkeypatch):
    """Hats on kicks lock as tightly as kicks on kicks, band by band they do not fit."""
    t = np.arange(int(120 * M.ENV_RATE)) / M.ENV_RATE
    band = lambda at: sum(np.exp(-((t - b) / 0.006) ** 2) for b in at)
    kicks, hats = band(np.arange(0, 120, BEAT)), band(np.arange(BEAT / 2, 120, BEAT))
    claps = band(np.arange(BEAT, 120, 2 * BEAT))
    rec = np.stack([kicks, claps, hats + 0.3 * kicks]).astype(np.float32)
    _faked(monkeypatch, {(p, b): rec if b == "attack" else rec[0] for p in ("out", "in") for b in ("kick", "hits", "attack")})
    at = lambda off: M.belongs("out", 1.0, "in", 1.0, 16 * BEAT + off * BEAT, 0.0, 16 * BEAT, 32 * BEAT, BEAT)
    assert at(0.0) == 0.0
    assert at(0.5) == 0.5 and at(-0.5) == -0.5                # started this much late: start it that much earlier
    assert abs(at(1.0)) == 1.0                                # claps on the wrong beats
    from utils.audio import setlist
    from types import SimpleNamespace
    plan = SimpleNamespace(ratio=1.0, start=16.5 * BEAT, offset=0.0, drop=16 * BEAT, length=32 * BEAT, beat=BEAT)
    v, shift = setlist.verify("out", 1.0, "in", plan)
    assert v.locked and plan.start + shift == pytest.approx(16 * BEAT, abs=0.003)


def test_a_wrong_tempo_is_read_off_the_slide_and_put_right(monkeypatch):
    """Planned 0.3% fast, the beats are half a beat apart by the end of a minute:
    the bars' slide says by how much, whichever bars it wraps in."""
    inc = clicks(BPM * 1.003, 200, offset=0.5)                    # really a little faster than its catalog tempo
    out = clicks(BPM, 200)
    _faked(monkeypatch, {(p, b): e for p, e in (("out", out), ("in", inc)) for b in ("kick", "hits", "attack")})
    from types import SimpleNamespace
    from utils.audio import setlist
    plan = SimpleNamespace(ratio=1.0, start=16 * BEAT - 0.5, offset=0.0, drop=16 * BEAT, length=128 * BEAT, beat=BEAT)
    assert not M.check("out", 1.0, "in", 1.0, plan.start, 0.0, plan.drop, 128 * BEAT, BEAT).locked
    v, shift = setlist.verify("out", 1.0, "in", plan)
    assert v.locked and v.kick_agree == v.bars == 32
    assert plan.ratio == pytest.approx(1 / 1.003, abs=1e-4)


def test_the_slide_of_a_steady_pair_is_nothing_and_of_noise_is_unknown():
    assert M.tempo_error([(k, 0.02) for k in range(16)], 4 * BEAT, BEAT) == pytest.approx(0, abs=2e-4)
    rng = np.random.default_rng(2)
    assert M.tempo_error([(k, rng.uniform(-BEAT / 4, BEAT / 4)) for k in range(24)], 4 * BEAT, BEAT) is None
    assert M.tempo_error([(k, 0.001 * k) for k in range(4)], 4 * BEAT, BEAT) is None      # too few to say


def test_a_short_overlap_must_agree_in_more_of_its_bars(monkeypatch):
    """Searched in many places, a short overlap agrees by chance: four bars
    must all agree, eight need six."""
    monkeypatch.setattr(M, "_agree_share", M.AGREE)       # the default share, whatever the owner's config says
    assert M.needed(4) == 4 and M.needed(8) == 6 and M.needed(16) == 10
    assert all(M.needed(n) <= n for n in range(1, 65))        # five bars that can clash can lock
    assert [M.needed(n) for n in (5, 6, 7)] == [5, 6, 6]
    three_of_four = [(0, 0.0), (1, 0.001), (2, -0.001), (3, 0.08)]
    assert not M.judge(three_of_four).locked
    assert M.judge([(k, 0.001 * (k % 2)) for k in range(4)]).locked


def test_find_blend_tries_other_places_before_giving_up():
    """The first place does not lock; the search moves the incoming's cue and
    the outgoing's mix-out until one does, and says where."""
    from utils.audio import library, records as R, setlist
    from utils.audio.beatgrid import Grid
    g = Grid(124.0, 0.0, 6.0, bar_known=True)
    nxt = R.Next(library.Record("/m/in.mp3", "", "in", 124.0, "8A", "House"), 300.0, 0.0, g, 0.0, None)
    tried = []

    def verify(out_path, out_ratio, in_path, plan):
        tried.append((round(plan.drop, 1), round(plan.offset, 1)))
        ok = plan.offset > 30.0                  # only a cue 16+ bars in locks
        return M.Verdict(ok, 16, 16, agree=16 if ok else 2), 0.0
    found = setlist.find_blend(100.0, "/m/out.mp3", 1.0, g, 300.0, nxt, "end", 64, verify_fn=verify)
    assert found is not None
    plan, v, shift, how = found
    assert plan.kind == "blend" and plan.offset > 30.0 and how["cue"] in (16, 32) and len(tried) > 1
    nothing = setlist.find_blend(100.0, "/m/out.mp3", 1.0, g, 300.0, nxt, "end", 64,
                                 verify_fn=lambda *a: (M.Verdict(False, 16, 2), 0.0))
    assert nothing is None


def _search(verify, source="", beats=64):
    from utils.audio import library, records as R, setlist
    from utils.audio.beatgrid import Grid
    g = Grid(124.0, 0.0, 6.0, bar_known=True)
    nxt = R.Next(library.Record("/m/in.mp3", "", "in", 124.0, "8A", "House"), 300.0, 0.0, g, 0.0, None)
    if source:
        nxt.source = source
    return setlist.find_blend(100.0, "/m/out.mp3", 1.0, g, 300.0, nxt, "end", beats, verify_fn=verify)


def _verdict(ok, bars, heard):
    return M.Verdict(ok, bars, bars, agree=heard, kick_bars=heard, kick_agree=heard)


def test_a_place_with_a_beat_in_both_throughout_is_preferred_to_the_last_one():
    """The end of a record is often its beatless tail, which locks on half its bars."""
    drops = []

    def verify(out_path, out_ratio, in_path, plan):
        drops.append(plan.drop)
        bars = int(round(plan.length / (4 * plan.beat)))
        return _verdict(True, bars, bars if plan.drop < 250.0 else bars // 2), 0.0

    plan, v, _, _ = _search(verify)
    assert 225.0 <= plan.drop < 250.0 and v.kick_bars == v.bars and max(drops) > 250.0
    # With nowhere better, the lesser one is still a blend.
    plan, v, _, _ = _search(lambda o, r, i, p: (_verdict(True, 16, 8), 0.0))
    assert v.kick_bars == 8


def test_a_pair_out_of_tempo_at_an_outro_is_refused_not_a_crash():
    from utils.audio import library, records as R, setlist
    from utils.audio.beatgrid import Grid
    nxt = R.Next(library.Record("/m/in.mp3", "", "in", 150.0, "8A", "House"), 300.0, 0.0,
                 Grid(150.0, 0.0, 6.0, bar_known=True), 0.0, None)
    out = Grid(124.0, 0.0, 6.0, bar_known=True)
    assert setlist.find_blend(100.0, "/m/out.mp3", 1.0, out, 300.0, nxt, "end", 64, swaps=[(250.0, "outro")],
                              verify_fn=lambda *a: (_verdict(True, 16, 16), 0.0)) is None


def test_her_own_pick_is_never_put_in_over_sixteen_beats():
    """Sixteen beats with the bass, mids and highs all changing is a switch. Her
    own pick that locks no longer is swapped for another; a record somebody
    asked for still comes in."""
    short_only = lambda o, r, i, p: (_verdict(p.length / p.beat < 20, 4, 4), 0.0)
    assert _search(short_only) is None
    asked = _search(short_only, source="request")
    assert asked is not None and asked[3]["beats"] == 16


def _mp3(path, tag: bytes, audio: bytes):
    size = len(tag)
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    path.write_bytes(b"ID3\x03\x00\x00" + syncsafe + tag + audio)


def test_a_retagged_record_is_not_measured_again(tmp_path):
    """The graph keeps a record's pairs when only its tags changed (the
    metadata script rewrites them across the library); new audio is new."""
    import os
    from utils.audio import library, setlist
    p = tmp_path / "a.mp3"
    _mp3(p, b"TIT2 old title", b"\xff\xfb" + bytes(range(256)) * 400)
    r = library.Record(str(p), "A", "a", 124.0, "8A", "House")
    g = {"method": setlist.METHOD, "sets_method": setlist.SET_METHOD,
         "records": {str(p): {"mtime": os.path.getmtime(p) - 100,
                              "sig": library.audio_signature(str(p))}}}
    _mp3(p, b"TIT2 a much longer new title, with cover art", b"\xff\xfb" + bytes(range(256)) * 400)
    assert not setlist.needs_build(g, [r])
    _mp3(p, b"TIT2 old title", b"\xff\xfb" + bytes(range(255, -1, -1)) * 400)
    assert setlist.needs_build(g, [r])


@pytest.mark.parametrize("a, b, same", [
    ("Remind Me - 4K Restoration", "Remind Me", True),
    ("Beneath The Mask (remastered video)", "Beneath the mask (ill skillz remix)", True),
    ("Insomnia - Live", "Insomnia", True),
    ("Insomnia – Official Video", "Insomnia", True),
    ("Insomnia - Part Two", "Insomnia", False),
])
def test_another_cut_of_a_song_is_the_same_song(a, b, same):
    from utils.audio import library
    rec = lambda title, path: library.Record(path, "Some Band", title, 124.0, "8A", "House")
    assert library.same_song(rec(a, "/m/a.mp3"), rec(b, "/m/b.mp3")) is same


def test_sets_hold_no_song_twice_and_run_about_an_hour():
    """A walk never takes another file or mix of a song already in the set,
    and keeps going until it has an hour of music."""
    from utils.audio import library, setlist
    names = ["One", "Two", "Two (Club Mix)", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
             "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen"]
    recs = {f"/m/{i}.mp3": library.Record(f"/m/{i}.mp3", "Same Artist" if n.startswith("Two") else f"Artist {n}",
                                          n, 124.0, "8A", "House")
            for i, n in enumerate(names)}
    paths = list(recs)
    edge = {"ms": 0.0, "agree": 14, "bars": 16, "ratio": 1.0, "beats": 64, "back": 0, "cue": None}
    g = {"records": {p: {"seconds": 300.0} for p in paths},
         "edges": {a: {b: edge for b in paths if b != a} for a in paths}}
    sets = setlist.make_sets(g, recs)
    assert sets
    for st in sets:
        assert not any(library.same_song(recs[a], recs[b]) for i, a in enumerate(st) for b in st[i + 1:])
        assert setlist.played_seconds(g, st, recs) >= setlist.SET_MIN_S
