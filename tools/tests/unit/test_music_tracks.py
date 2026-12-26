"""The arranged-track music engine: form, arrangement, passes, clock."""
import random

import pytest

from utils.audio.strudel_patterns import DANCE, GENRES, TRACKS
from utils.audio.tracks import (Part, Track, TrackPerformance, _mask_bars, _per_bar,
                                arrangement, check, sequence)

DANCE_TRACKS = [t for t in TRACKS if t.form == DANCE]


def _toy():
    return Track(name="toy", bpm=120, blurb="", keys=("a", "c"),
                 form=[("intro", 2), ("drop", 4), ("break", 2)],
                 parts=[Part("kick", 's("bd*4")', play="intro drop"),
                        Part("lead", ['n("0 3").scale("@KEY@4:minor")', 'n("0 7").scale("@KEY@4:minor")'],
                             play={"drop": "10"}, auto={"lpf": {"drop": (400, 1000), "default": 800}})])


def test_a_sequence_is_run_length_encoded_and_rotated_to_the_anchor():
    assert sequence([1, 1, 0, 0, 0, 1], 0) == "<1!2 0!3 1>"
    # Anchored at 2: Strudel's cycle 2 must play bar 0 of the form.
    rotated = sequence([1, 1, 0, 0, 0, 1], 2)
    items = []
    for tok in rotated.strip("<>").split():
        v, _, n = tok.partition("!")
        items += [v] * int(n or 1)
    assert items[2] == "1" and items[4] == "0" and items[1] == "1"


def test_ramps_step_once_per_bar_and_masks_pad_with_their_last_value():
    t = _toy()
    assert _per_bar(t, {"drop": (400, 1000), "default": 800}, 800) == [800, 800, 400, 600, 800, 1000, 800, 800]
    assert _mask_bars(t, {"drop": "10"}) == [0, 0, 1, 0, 0, 0, 0, 0]
    assert _mask_bars(t, "intro drop") == [1, 1, 1, 1, 1, 1, 0, 0]


def test_the_arrangement_is_appended_as_per_bar_sequences():
    t = _toy()
    chain, plays = arrangement(t, t.parts[1], 0)
    assert plays
    assert '.lpf("<800!2 400 600 800 1000 800!2>")' in chain
    assert '.mask("<0!2 1 0!5>")' in chain


def test_a_part_that_never_plays_is_left_out():
    t = _toy()
    t.parts.append(Part("ghost", 's("hh")', play="nowhere"))
    assert "ghost" not in TrackPerformance(t, random.Random(1)).lanes


def test_a_new_pass_moves_key_and_can_change_figures():
    p = TrackPerformance(_toy(), random.Random(3))
    first = p.key
    p.next_pass()
    assert p.key != first
    assert f'scale("{p.key}4:minor")' in p.code()


def test_the_clock_places_bars_and_sections():
    p = TrackPerformance(_toy(), random.Random(1), anchor=10)
    info = p.update(10.0 + 3.5)             # bar 3 of the form, inside the drop
    assert (info["bar"], info["section"], info["new_pass"]) == (3, "drop", False)
    info = p.update(10.0 + 8.2)             # past the end: pass two begins
    assert info["new_pass"] and info["pass"] == 1
    assert p.cycles_to_next_pass(10.0 + 7.5) == pytest.approx(0.5)


def test_status_lists_only_what_is_sounding_in_this_section():
    p = TrackPerformance(_toy(), random.Random(1))
    p.update(0.5)                            # intro: kick only
    assert p.describe()["lanes"] == ["kick"]


def test_a_dj_edit_keeps_the_arrangement():
    """Kaia's requests re-render the program; the form must not restart."""
    from utils.audio import dj
    p = TrackPerformance(GENRES["techno"]["track"], random.Random(1), anchor=37)
    before = p.code()
    dj.apply_request("darker", p, GENRES["techno"]["cpm"])
    after = p.code()
    import re
    masks = lambda code: re.findall(r'\.mask\("([^"]*)"\)', code)
    assert masks(before) == masks(after)


@pytest.mark.parametrize("track", TRACKS, ids=lambda t: t.name)
def test_every_track_is_well_formed(track):
    assert check(track) == []
    p = TrackPerformance(track, random.Random(0))
    code = p.code()
    assert code.count("(") == code.count(")")
    assert code.count("setcpm(") == 1
    assert "@KEY@" not in code
    assert 1.5 * 60 <= track.seconds() <= 6 * 60


@pytest.mark.parametrize("track", DANCE_TRACKS, ids=lambda t: t.name)
def test_a_dance_track_has_a_groove_on_bar_one(track):
    """The old model opened on a bare kick for twenty seconds."""
    sounding = [p.name for p in track.parts if _mask_bars(track, p.play)[0]]
    assert len(sounding) >= 3, sounding
    assert any(n in sounding for n in ("kick", "kit", "break"))
    assert any(n in sounding for n in ("bass", "sub", "reese", "acid"))


@pytest.mark.parametrize("track", DANCE_TRACKS, ids=lambda t: t.name)
def test_a_dance_track_builds_and_drops(track):
    names = [p.name for p in track.parts]
    assert {"roll", "riser", "crash"} <= set(names)
    crash = next(p for p in track.parts if p.name == "crash")
    bars = _mask_bars(track, crash.play)
    starts = {s: sum(b for _, b in track.form[:i]) for i, (s, _) in enumerate(track.form)}
    assert bars[starts["drop"]] == 1 and bars[starts["drop2"]] == 1
    # The last bar before each drop is silent under the kick: that is what makes the drop land.
    kick = next(p for p in track.parts if p.name in ("kick", "kit"))
    kb = _mask_bars(track, kick.play)
    assert kb[starts["drop"] - 1] == 0 and kb[starts["drop2"] - 1] == 0
    assert kb[starts["drop"]] == 1


def test_reanchoring_moves_the_form_and_nothing_else():
    """Jumping to a section must not drop a solo or a DJ edit: the first
    calibration run measured the full mix for every "solo" because of it."""
    p = TrackPerformance(GENRES["techno"]["track"], random.Random(1))
    p.soloed = "hats"
    p.lanes["bass"].set_param("lpf", "300")
    key, sounds = p.key, {n: l.base for n, l in p.lanes.items()}
    p.reanchor(40)
    assert p.anchor == 40 and p.soloed == "hats" and p.key == key
    assert {n: l.base for n, l in p.lanes.items()} == sounds
    assert ".lpf(300)" in p.code()
    assert sum(1 for l in p.code().splitlines() if l.startswith("$:")) == 1


@pytest.mark.parametrize("track", DANCE_TRACKS, ids=lambda t: t.name)
def test_the_drop_is_the_loudest_part_of_a_dance_track(track):
    """The kick and bass carry every section's loudness, so the whole mix
    rides an energy curve: lower before the first drop, falling in the outro."""
    curve = _per_bar(track, {"default": 1, **track.energy}, 1)
    starts = {s: sum(b for _, b in track.form[:i]) for i, (s, _) in enumerate(track.form)}
    assert curve[starts["drop"]] == 1 and curve[starts["drop2"]] == 1
    assert curve[0] < curve[starts["groove"]] < 1
    p = TrackPerformance(track, random.Random(0))
    assert p.code().count('const dynamics = "<') == 1
    assert p.code().count(".velocity(dynamics)") == len(p.lanes)
    p.energy = False
    p.reanchor(0)
    assert ".velocity(" not in p.code()


def test_every_soundfont_names_its_variant():
    """A bare `gm_*` name plays variant 0 — scale() strips `n` — and variant 0 is
    JCLive, Aspirin or Chaos for every instrument the tracks use: the thinnest
    banks in the set. Name the GeneralUserGS or FluidR3 variant instead."""
    import re
    from utils.audio import strudel_patterns as sp
    bare = set()
    for t in sp.TRACKS:
        for part in t.parts:
            for src in ([part.sound] if isinstance(part.sound, str) else part.sound):
                bare |= {m for m in re.findall(r'\bs\("(gm_[a-z0-9_]+)"\)', src)
                         if m != "gm_tinkle_bell"}      # only JCLive/Aspirin exist
    assert not bare, f"soundfonts with no variant chosen: {sorted(bare)}"


@pytest.mark.parametrize("genre,request_text,muted", [
    ("drumnbass", "drop", {"kit", "break", "crash"}),
    ("techno", "no drums", {"kick", "perc", "crash"}),
    ("drumnbass", "no bass", {"sub", "reese"}),
    ("berlinschool", "no bass", {"pulse"}),
    ("house", "no choir", {"choir"}),
    ("berlinschool", "no seq2", {"seq2"}),
])
def test_requests_reach_the_parts_in_the_actual_tracks(genre, request_text, muted):
    from utils.audio import dj

    p = TrackPerformance(GENRES[genre]["track"])
    assert dj.apply_request(request_text, p, p.cpm).changed
    assert all(not p.lanes[name].live for name in muted)
    if "seq2" in muted:
        assert p.lanes["seq"].live


def test_opposite_instructions_do_not_mute_both_parts():
    from utils.audio import dj

    p = TrackPerformance(GENRES["techno"]["track"])
    dj.apply_request("no bass and more hats", p, p.cpm)
    assert not p.lanes["bass"].live and p.lanes["hats"].live


def test_level_requests_adjust_the_calibrated_mix_without_losing_the_form():
    import re
    from utils.audio import dj

    p = TrackPerformance(GENRES["techno"]["track"], random.Random(0), anchor=12)
    p._levels["bass"] = 0.5
    p.reanchor(12)
    before = p.code()
    assert dj.apply_request("more bass", p, p.cpm).changed
    line = next(line for line in p.code().splitlines() if line.startswith("$: " + p.lanes["bass"].base))
    assert line.count(".postgain(") == 1
    assert 0.5 < float(re.search(r"\.postgain\(([\d.]+)\)", line)[1]) < 1.0
    assert dj.apply_request("less bass", p, p.cpm).changed
    assert p.code() == before
    assert dj.apply_request("less drums", p, p.cpm).changed
    assert p.lanes["kick"].live and p.code() != before
    for _ in range(10):
        dj.apply_request("more bass", p, p.cpm)
    assert not dj.apply_request("more bass", p, p.cpm).changed


def test_status_follows_actual_tempo_and_solo():
    p = TrackPerformance(_toy(), anchor=10)
    p.cpm = "90/4"
    p.update(12.25)
    p.soloed = "lead"
    assert p.describe()["remaining_s"] == 10.0
    assert p.describe()["lanes"] == ["lead"]


def test_every_dashboard_mask_tracks_the_same_bar_as_the_arrangement():
    from utils.audio import dj
    for track in TRACKS:
        perf = TrackPerformance(track, anchor=37)
        dj.apply_request("no drums", perf, perf.cpm)
        dashboard = perf.dashboard()
        assert dashboard["anchor"] == 37
        assert sum(b for _, b, _ in dashboard["form"]) == track.bars
        for bar in range(track.bars):
            perf.update(37.5 + bar)
            shown = [p["name"] for p in dashboard["parts"] if p["live"] and p["mask"][bar] == "1"]
            assert shown == perf.describe()["lanes"]


def test_a_break_drops_out_with_its_kit_and_a_dub_siren_only_hits_twice():
    for genre in ("breakbeat", "drumnbass"):
        track = GENRES[genre]["track"]
        masks = {part.name: _mask_bars(track, part.play) for part in track.parts}
        for bar in range(track.bars):
            if track.section_at(bar)[0].startswith("build") and not masks["kit"][bar]:
                assert not masks["break"][bar]
    dub = GENRES["dub"]["track"]
    assert sum(_mask_bars(dub, next(p for p in dub.parts if p.name == "siren").play)) == 2


def test_rejected_auditions_are_not_measurements_and_silence_preserves_levels(monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from tools.maintenance import audition_tracks as tool

    engine = SimpleNamespace(cycle=lambda: 0, play=lambda p: False, last_error=lambda: None)
    perf = TrackPerformance(GENRES["techno"]["track"])
    monkeypatch.setattr(tool, "time", SimpleNamespace(sleep=lambda _: None))
    with pytest.raises(RuntimeError, match="rejected"):
        tool.render_at(perf, 0, engine)
    monkeypatch.setattr(tool, "record", lambda *args: np.array([]))
    engine.play = lambda p: True
    levels = {"techno": {"kick": 0.58}}
    assert tool.audition(engine, "techno", True, True, None, levels)
    assert levels == {"techno": {"kick": 0.58}}


@pytest.mark.parametrize("track", TRACKS, ids=lambda t: t.name)
def test_filter_requests_are_reversible_without_erasing_sweeps(track):
    from utils.audio import dj
    perf = TrackPerformance(track, random.Random(1))
    original = perf.code()
    assert dj.apply_request("brighter", perf, perf.cpm).changed
    assert perf.code() != original
    if track.name == "triphop":
        assert ".lpf(7000)" in perf.code()
    assert dj.apply_request("darker", perf, perf.cpm).changed
    assert perf.code() == original
    assert dj.apply_request("darker", perf, perf.cpm).changed
    dark = perf.code()
    assert dark != original
    if track.name == "techno":
        assert ".lpf(115)" in dark
        assert '.lpf("<0.5' not in dark
        assert '200 240 280 320' in dark
    if track.name == "breakbeat":
        assert ".lpf(sine.range(100, 800).fast(2))" in dark
    assert dj.apply_request("brighter", perf, perf.cpm).changed
    assert perf.code() == original


def test_a_new_pass_changes_music_without_resetting_the_listeners_mix():
    from utils.audio import dj
    p = TrackPerformance(GENRES["techno"]["track"], random.Random(4))
    for words in ("more bass", "no drums", "darker"):
        assert dj.apply_request(words, p, p.cpm).changed
    key = p.key
    p.next_pass()
    assert p.key != key
    assert not p.lanes["kick"].live and p.lanes["bass"].trim_db == 3
    assert ".lpf(115)" in p.code()


@pytest.mark.parametrize("word", ["calmer", "harder"])
def test_energy_requests_do_not_claim_changes_past_the_tempo_limit(word):
    from utils.audio import dj

    p = TrackPerformance(GENRES["techno"]["track"])
    base = p.cpm
    for _ in range(15):
        before = p.code()
        result = dj.apply_request(word, p, base)
        assert result.changed == (before != p.code())
    assert not result.changed


def test_brightening_a_muted_break_does_not_consume_a_filter_step():
    from utils.audio import dj

    p = TrackPerformance(GENRES["triphop"]["track"])
    dj.apply_request("no drums", p, p.cpm)
    before = p.code()
    assert not dj.apply_request("brighter", p, p.cpm).changed
    assert p.code() == before
    assert all(lane.filter_octaves == 0 for lane in p.lanes.values())
