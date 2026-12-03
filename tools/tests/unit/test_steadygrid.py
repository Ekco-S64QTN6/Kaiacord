"""The fixed beat grid of a record (`steadygrid`), on records built to a known one."""
import numpy as np
import pytest

from utils.audio import beatgrid as G
from utils.audio import mixcheck as M
from utils.audio import steadygrid as S

BPM = 124.37
BEAT = 60 / BPM


def record(beat=BEAT, first=0.31, bars=96, phrase=8, bass_off=False, hats_on=False, sections=True, wander=0.0, seed=0):
    """Envelopes (kick, boom, attack) of a house record: kick on the beat, clap on
    2 and 4, hat off the beat, parts coming and going every `phrase` bars."""
    rate, n = M.ENV_RATE, int((bars * 4 * beat + 1) * M.ENV_RATE)
    t = np.arange(n) / rate
    rng = np.random.default_rng(seed)
    kick, boom = np.zeros(n), np.zeros(n)
    bands = np.zeros((3, n))

    def put(env, at, level, width=0.008):
        i = int((at - 5 * width) * rate)
        j = int((at + 5 * width) * rate)
        if i >= 0 and j < n:
            env[i:j] += level * np.exp(-((t[i:j] - at) / width) ** 2)

    for k in range(bars * 4):
        at = first + k * beat + wander * np.sin(2 * np.pi * k / 300)
        section = (k // (4 * phrase)) if sections else 0
        drums = not sections or section % 4 != 3
        if drums:
            put(kick, at, 1.0)
            put(boom, at + 0.05, 1.0, 0.04)
            for b, level in zip(bands, (1.0, 0.6, 0.5)):
                put(b, at, level)
        if k % 2 == 1 and section % 2 == 1:
            put(bands[1], at, 0.7)
            put(bands[2], at, 1.0)
        if section >= 1 or not sections:
            put(bands[2], at + (0 if hats_on else beat / 2), 1.2)
        if bass_off and section >= 1:
            put(boom, at + beat / 2 + 0.06, 1.4, 0.06)
            put(kick, at + beat / 2, 1.0)
            put(bands[0], at + beat / 2, 0.5)
    noise = lambda x: x + 0.01 * rng.random(x.shape)
    return noise(kick), noise(boom), noise(bands)


def read(env, beat0=60 / 124.0, ticks=None):
    return S.read(*env, M.ENV_RATE, beat0, ticks)


def test_the_tempo_is_read_to_a_thousandth_and_the_beat_to_a_few_ms():
    s = read(record())
    assert 60 / s.beat == pytest.approx(BPM, abs=0.005)
    assert (s.first - 0.31 + BEAT / 2) % BEAT - BEAT / 2 == pytest.approx(0, abs=0.006)


@pytest.mark.parametrize("kw", [{}, {"bass_off": True}, {"sections": False}])
def test_the_kick_is_found_whatever_is_between_the_beats(kw):
    on_the_beat = 0.31 + np.arange(380) * BEAT         # settles what the sound does not (a bass as loud as the kick)
    s = read(record(**kw), ticks=on_the_beat)
    assert (s.first - 0.31 + BEAT / 2) % BEAT - BEAT / 2 == pytest.approx(0, abs=0.008)


def test_a_tracker_on_the_hats_is_overruled_by_the_kick():
    s = read(record(), ticks=0.31 + BEAT / 2 + np.arange(380) * BEAT)
    assert (s.first - 0.31 + BEAT / 2) % BEAT - BEAT / 2 == pytest.approx(0, abs=0.008)


def test_the_bar_is_the_one_the_record_changes_on():
    """Its first beat is not always bar one: a pickup puts it a beat or two
    early, and every phrase is then counted from the wrong beat."""
    s = read(record())
    one = round((0.31 - s.first) / s.beat)
    assert s.bar == one % 4 and s.phrase is not None and (s.phrase - one) % 32 == 0


def test_a_record_that_never_changes_claims_no_bar():
    s = read(record(sections=False))
    assert s is not None and s.bar is None and s.phrase is None


def test_a_tempo_that_wanders_is_left_to_the_tracker():
    assert read(record(wander=0.12)) is None


def test_the_grid_of_a_record_counts_beats_bars_and_phrases_on_it(monkeypatch):
    kick, boom, attack = record()
    envs = {"kick": kick, "boom": boom, "attack": attack}
    monkeypatch.setattr(M, "envelope", lambda path, band="kick": envs[band])
    monkeypatch.setattr(G, "_audio_identity", lambda path, refresh=False: "id")
    # A tracker half a beat out, losing beats in a breakdown.
    ticks = np.delete(0.31 + BEAT / 2 + np.arange(380) * BEAT, [100, 101, 102, 200])
    monkeypatch.setattr(G, "ticks_for", lambda path, bpm=None, near=None: ticks)
    S._constant.cache_clear()
    g = G._snap(G.Grid(124.0, 0.31 - BEAT, 6.0, bar_known=True), "/m/a.mp3", target_bpm=124.0)
    assert 60 / g.bpm == pytest.approx(BEAT, abs=1e-5)
    assert g.downbeat == pytest.approx(0.31, abs=0.008) and g.bar_known and g.bar0 == 0
    assert g.tick_bar(60.0, every=8) == pytest.approx(0.31 + 32 * BEAT * np.ceil((60.0 - 0.31) / (32 * BEAT)), abs=0.01)
    later = G._snap(G.Grid(124.0, 100.0, 6.0, bar_known=False), "/m/a.mp3", anchor=g, target_bpm=124.0)
    assert (later.downbeat - g.downbeat) / (4 * BEAT) == pytest.approx(later.bar0, abs=0.01)
    assert later.bar_tick == g.bar_tick and later.bar_known


def test_missed_and_added_ticks_do_not_move_the_tempo_or_the_count():
    """A line through the ticks by number: 0.3% out with ten beats missing."""
    ticks = np.arange(400) * 0.5
    rough = np.sort(np.concatenate([np.delete(ticks, np.r_[150:160, 300]), [40.25, 90.2]]))
    assert G.tick_lattice(rough, 0.49) == pytest.approx(0.5, abs=1e-4)
    even = G.even_ticks(rough, 0.5)
    assert len(even) == 400 and np.allclose(even[::4], ticks[::4], atol=0.01)
    assert G.tick_lattice(np.sort(np.random.default_rng(0).uniform(0, 100, 200)), 0.5) is None


def test_the_lattice_of_the_same_ticks_is_worked_out_once():
    """Every place a blend is tried asks it of both records: over an hour-long
    one, uncached, a single pair took a hundred seconds on the plan thread."""
    from utils.audio import beatgrid as G
    G._tick_lattice.cache_clear()
    grid = G.Grid(120.0, 0.0, 6.0, bar_known=True, ticks=np.arange(0, 120, 0.5))
    assert [grid.local_beat(30.0, 64) for _ in range(20)] == [pytest.approx(0.5, abs=1e-4)] * 20
    assert G._tick_lattice.cache_info().misses == 1
