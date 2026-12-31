"""Blends planned ahead of time: judged, stored, and replayed as planned."""
from types import SimpleNamespace

import numpy as np
import pytest

from utils.audio import mixcheck, set_script
from utils.audio.library import Record


def _stored(**over):
    e = {"method": set_script.METHOD, "mix_beats": 64, "kind": "blend", "start": 180.0, "drop": 181.0,
         "length": 30.0, "beat": 0.46875, "ratio": 1.02, "offset": 14.0, "done": 211.0, "where": "outro",
         "check": "locked: 15/16 bars agree", "beats": 64, "back": 0, "cue": None,
         "sig_from": "sig:a", "sig_to": "sig:b"}
    e.update(over)
    return e


def _deck(ratio=1.0, at=60.0, end=240.0, pitch=1.0, path="/m/a.mp3"):
    return SimpleNamespace(ratio=ratio, pitch_rate=pitch, end=end, at=lambda: at,
                           record=SimpleNamespace(path=path))


def _nxt(path="/m/b.mp3", source="set"):
    return SimpleNamespace(record=SimpleNamespace(path=path), source=source)


def test_a_stored_blend_is_replayed_scaled_to_the_tempo_on_air():
    """Kept at the outgoing's own tempo; a record still stretched when it is
    mixed out has every time scaled, and the incoming's stretch with them."""
    plan = set_script.plan_for(_stored(), _deck(ratio=0.96), _nxt())
    assert plan.kind == "blend" and plan.mode == "end"
    assert plan.start == pytest.approx(180.0 / 0.96)
    assert plan.drop == pytest.approx(181.0 / 0.96)
    assert plan.length == pytest.approx(30.0 / 0.96) and plan.beat == pytest.approx(0.46875 / 0.96)
    assert plan.ratio == pytest.approx(1.02 * 0.96)
    assert plan.offset == pytest.approx(14.0)            # the incoming's own seconds: not scaled
    assert plan.where == "outro" and "planned ahead" in plan.check


def test_a_stored_blend_is_not_replayed_once_its_moment_is_too_close_or_the_pitch_is_moved():
    assert set_script.plan_for(_stored(), _deck(at=178.5), _nxt()) is None
    assert set_script.plan_for(_stored(), _deck(pitch=1.02), _nxt()) is None
    assert set_script.plan_for(_stored(kind="none"), _deck(), _nxt()) is None
    assert set_script.plan_for(_stored(method=set_script.METHOD - 1), _deck(), _nxt()) is None
    assert set_script.plan_for(_stored(), _deck(end=200.0), _nxt()) is None   # it would run past the record


def test_a_stored_blend_is_used_only_on_the_files_and_blend_length_it_was_planned_on():
    scripts = {"pairs": {"/m/a.mp3": {"/m/b.mp3": {"64": _stored()}}}}
    graph = {"records": {"/m/a.mp3": {"sig": "sig:a"}, "/m/b.mp3": {"sig": "sig:b"}}}
    assert set_script.lookup(scripts, graph, _deck(), _nxt(), 64) is not None
    assert set_script.lookup(scripts, graph, _deck(), _nxt(), 32) is None            # not planned at this length
    changed = {"records": {"/m/a.mp3": {"sig": "sig:a"}, "/m/b.mp3": {"sig": "sig:new"}}}
    assert set_script.lookup(scripts, changed, _deck(), _nxt(), 64) is None          # the file changed
    assert set_script.lookup(scripts, graph, _deck(), _nxt(source="hand"), 64) is None
    assert set_script.lookup(scripts, graph, _deck(), _nxt("/m/c.mp3"), 64) is None  # another record
    # Asked for: from its start or a phrase in, never cued a minute into the song.
    assert set_script.lookup(scripts, graph, _deck(), _nxt(source="request"), 64) is not None
    scripts["pairs"]["/m/a.mp3"]["/m/b.mp3"]["64"]["cue"] = 32
    assert set_script.lookup(scripts, graph, _deck(), _nxt(source="request"), 64) is None


def _side(music_end=240.0, lead=0.5):
    return SimpleNamespace(music_end=music_end, lead=lead,
                           rec=SimpleNamespace(path="/m/x.mp3", name="x", key="8A"))


def _plan(drop, length=30.0, offset=10.0):
    beat = 0.46875
    return SimpleNamespace(kind="blend", drop=drop, start=drop - 1.0, length=length, beat=beat, offset=offset,
                           ratio=1.0, playback_rate=1.0, done=drop + length / 2 + min(length / 2, max(32 * beat, length / 4)))


def test_a_blend_near_the_end_beats_a_slightly_tighter_one_a_verse_early():
    """The live search took the first place that locked; judged, a blend that
    leaves the outgoing a minute early has to be far better to win."""
    a, b = _side(), _side()
    late = _plan(drop=200.0)
    early = _plan(drop=140.0)
    v_late = mixcheck.Verdict(True, 16, 16, agree=12, kick_bars=16)
    v_early = mixcheck.Verdict(True, 16, 16, agree=16, kick_bars=16)
    how = {"beats": 64, "back": 0, "cue": None, "where": ""}
    p_late, _ = set_script.judge(late, v_late, how, a, b, 64)
    p_early, notes = set_script.judge(early, v_early, dict(how, back=2), a, b, 64)
    assert p_late > p_early
    assert any("left unheard" in n for n in notes)


def _bass_side(bass_in, downbeat=1.0, beat=0.5):
    side = _side()
    side.bass_in = bass_in
    side.grid = SimpleNamespace(bar_known=True, downbeat=downbeat, beat=beat)
    return side


def _cued(bars_in, downbeat=1.0, beat=0.5):
    """A plan whose incoming is at its bar `bars_in` on the drop."""
    plan = _plan(drop=200.0)
    plan.offset = downbeat + 4 * beat * bars_in - (plan.drop - plan.start)
    return plan


@pytest.mark.parametrize("bass_in, bars_in, worth, said", [
    (12, 4, set_script.BASS_ON_SWAP, "drops on the swap"),
    (12, 8, set_script.BASS_MISSED, "under the kill"),
    (8, 0, set_script.BASS_ON_SWAP, "drops on the swap"),
    (16, 0, set_script.BASS_MISSED, "kick alone"),
    (4, 0, 0.0, ""),                       # before the swap bar: no cue could put it there
    (8, 16, 0.0, ""),                      # cued past it: its bassline plays from the start
    (None, 0, 0.0, ""),
])
def test_where_the_incomings_bassline_drops_against_the_swap(bass_in, bars_in, worth, said):
    """Shooting Stars cued 8 bars in dropped its bassline 4 bars into the ride,
    under the kill: the swap then faded in a bassline already playing."""
    got, note = set_script.bass_landing(_cued(bars_in), _bass_side(bass_in), 64)
    assert got == worth and said in note


def test_a_place_that_drops_the_bassline_on_the_swap_beats_a_tighter_one_that_wastes_it():
    a, b = _side(), _bass_side(12)
    how = {"beats": 64, "back": 0, "cue": None, "where": ""}
    on_swap, _ = set_script.judge(_cued(4), mixcheck.Verdict(True, 16, 16, agree=12, kick_bars=16), how, a, b, 64)
    wasted, notes = set_script.judge(_cued(8), mixcheck.Verdict(True, 16, 16, agree=15, kick_bars=16),
                                     dict(how, cue=8), a, b, 64)
    assert on_swap > wasted and "its bassline drops under the kill" in notes


def test_judging_reads_whose_voice_is_cut(monkeypatch):
    from utils.audio import stems
    a, b = _side(), _side()
    plan, v = _plan(drop=200.0), mixcheck.Verdict(True, 16, 16, agree=14, kick_bars=16)
    how = {"beats": 64, "back": 0, "cue": None, "where": ""}
    clean, _ = set_script.judge(plan, v, how, a, b, 64)
    monkeypatch.setattr(stems, "arrange", lambda *a, **k: stems.Voices(1.0, 2.0, note="old voice cut on the bar"))
    cut, notes = set_script.judge(plan, v, how, a, b, 64, out_map=object(), in_map=object())
    assert cut < clean and "old voice cut on the bar" in notes


def test_what_is_heard_costs_only_past_what_anyone_would_notice():
    assert set_script.heard_penalty(None) == (0.0, [])
    assert set_script.heard_penalty({"dip": 2.0, "bulge": 1.0, "low_bulge": 2.0})[0] == 0.0
    points, notes = set_script.heard_penalty({"dip": 6.0, "bulge": 1.0, "low_bulge": 6.0})
    assert points < -1.5 and any("dips" in n for n in notes) and any("low end" in n for n in notes)
    assert set_script.heard_penalty({"dip": 0.0, "bulge": 0.0, "low_bulge": 0.0, "fall": 5.0}) == (0.0, [])
    points, notes = set_script.heard_penalty({"dip": 0.0, "bulge": 0.0, "low_bulge": 0.0, "fall": 24.0})
    assert points <= -3.0 and notes == ["falls 24.0 dB after"]


def _blend_render(before_db, during_db, after_db, rate=8000, beat=0.5):
    """A rendered blend, mono from the outgoing's second 0: the outgoing alone
    for 8 bars, 8 bars of blend, then the incoming alone for 8 bars."""
    bar = 4 * beat
    tone = lambda db, n: (10 ** (db / 20) * np.sqrt(2) * np.sin(2 * np.pi * 440 * np.arange(n) / rate)).astype(np.float32)
    n = int(8 * bar * rate)
    x = np.concatenate([tone(before_db, n), tone(during_db, n), tone(after_db, n)])
    stored = {"beat": beat, "start": 8 * bar, "drop": 8 * bar, "done": 16 * bar}
    return x, stored, rate


def test_a_blend_that_leaves_the_room_on_a_quiet_intro_is_heard_to_fall():
    """Into a record whose first minute is 23 dB under its body, the blend held
    level against the quieter record and no dip was heard; once the outgoing
    left, the room was near silent."""
    x, stored, rate = _blend_render(-12.0, -14.0, -35.0)
    heard = set_script.measure(x, 0.0, stored, rate)
    assert heard["fall"] == pytest.approx(23.0, abs=0.5) and heard["dip"] == 0.0
    assert set_script.heard_penalty(heard)[0] < -2.0
    x, stored, rate = _blend_render(-12.0, -12.0, -13.0)
    heard = set_script.measure(x, 0.0, stored, rate)
    assert heard["fall"] == pytest.approx(1.0, abs=0.5) and set_script.heard_penalty(heard) == (0.0, [])


def test_key_sync_is_followed_along_a_set():
    live = {p: Record(p, "A", p, 124.0, key, "House") for p, key in (("a", "8A"), ("b", "3A"), ("c", "10A"))}
    shifts = set_script.semitone_chain(["a", "b", "c"], live)
    assert shifts[0] == 0
    from utils.audio import library
    assert shifts[1] == library.key_sync("8A", "3A")
    assert shifts[2] == library.key_sync(library.shift_key("3A", shifts[1]), "10A")
    assert set_script.semitone_chain(["a", "b", "c"], live, key_sync=False) == [0, 0, 0]


def test_a_build_plans_only_what_changed_and_keeps_pairs_nothing_locks(monkeypatch, tmp_path):
    from utils.audio import setlist
    monkeypatch.setattr(set_script, "script_path", lambda: tmp_path / "set_scripts.json")
    monkeypatch.setattr(set_script, "_separated", lambda a, b: [False, False])
    live = {p: Record(p, "A", p, 124.0, "8A", "House") for p in ("a", "b", "c")}
    g = {"records": {p: {"sig": f"sig:{p}"} for p in live}}
    planned = []

    class Side:
        def __init__(self, rec):
            self.rec, self.ok = rec, True
    monkeypatch.setattr(setlist, "_Side", Side)

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        planned.append((a.rec.path, b.rec.path))
        return None if b.rec.path == "c" else dict(_stored(mix_beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    s = set_script.build(g, [["a", "b", "c"]], live, 64, render=False)
    assert planned == [("a", "b"), ("b", "c")]
    assert s["pairs"]["a"]["b"]["64"]["kind"] == "blend" and s["pairs"]["b"]["c"]["64"]["kind"] == "none"
    assert set_script.summary(s, [["a", "b", "c"]]) == {"pairs": 2, "stored": 1, "points": 3.0}
    planned.clear()
    set_script.build(g, [["a", "b", "c"]], live, 64, render=False)
    assert planned == []                                              # nothing changed: nothing planned
    assert not set_script.needs_build(set_script.load(), g, [["a", "b", "c"]], live, 64)
    g["records"]["b"]["sig"] = "sig:b2"
    assert set_script.needs_build(set_script.load(), g, [["a", "b", "c"]], live, 64)
    set_script.build(g, [["a", "b", "c"]], live, 64, render=False)
    assert sorted(planned) == [("a", "b"), ("b", "c")]                # both pairs with the changed file
    planned.clear()
    set_script.build(g, [["a", "b", "c"]], live, 32, render=False)
    assert len(planned) == 2                                          # another blend length
    assert set(set_script.load()["pairs"]["a"]["b"]) == {"32", "64"}  # kept beside the first
    planned.clear()
    s = set_script.build(g, [["b", "c"]], live, 32, render=False)
    assert planned == [] and "a" not in s["pairs"]                    # a good pair no set holds is dropped…
    s = set_script.build(g, [["a", "b"]], live, 32, render=False)
    assert s["pairs"]["b"]["c"]["64"]["kind"] == "none"               # …one heard to be no good is kept, so no set takes it again


def test_a_step_two_sets_share_is_planned_once(monkeypatch, tmp_path):
    from utils.audio import setlist
    monkeypatch.setattr(set_script, "script_path", lambda: tmp_path / "set_scripts.json")
    monkeypatch.setattr(set_script, "_separated", lambda a, b: [False, False])
    live = {p: Record(p, "A", p, 124.0, "8A", "House") for p in ("a", "b", "c", "d")}
    g = {"records": {p: {"sig": f"sig:{p}"} for p in live}}
    planned = []

    class Side:
        def __init__(self, rec):
            self.rec, self.ok = rec, True
    monkeypatch.setattr(setlist, "_Side", Side)

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        planned.append((a.rec.path, b.rec.path))
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    set_script.build(g, [["a", "b", "c"], ["a", "b", "d"]], live, 64, render=False)
    assert sorted(planned) == [("a", "b"), ("b", "c"), ("b", "d")]


def test_a_place_the_rehearsal_could_not_replay_does_not_win_and_is_not_good(monkeypatch):
    """Eight stored plans in the sets had never been heard: their rehearsal
    did not replay them, so nothing was taken off, and one hid a 9 dB dip."""
    from utils.audio import stems
    found = [("best judged", None, {}), ("second", None, {})]
    monkeypatch.setattr(set_script, "candidates", lambda *a, **k: list(found))
    monkeypatch.setattr(stems, "load", lambda path: None)
    monkeypatch.setattr(set_script, "judge", lambda plan, *a: (4.0 if plan == "best judged" else 3.0, []))
    monkeypatch.setattr(set_script, "_stored", lambda plan, v, how, a, b, n: {"kind": "blend", "plan": plan})
    heard = {"best judged": None, "second": {"dip": 0.0, "bulge": 0.0, "low_bulge": 0.0, "fall": 0.0}}
    monkeypatch.setattr(set_script, "audition", lambda stored, *a, **k: heard[stored["plan"]])
    side = SimpleNamespace(rec=SimpleNamespace(path="/m/a.mp3", name="a"))
    best = set_script.plan_pair(side, side, 64)
    assert best["plan"] == "second" and set_script.good(best)
    heard["second"] = None
    best = set_script.plan_pair(side, side, 64)
    assert best["plan"] == "best judged" and best["notes"] == [set_script.NOT_HEARD]
    assert not set_script.good(best)
    judged_only = set_script.plan_pair(side, side, 64, render=False)
    assert judged_only["notes"] == [] and set_script.good(judged_only)


def test_a_set_holds_only_good_blends():
    assert set_script.good(dict(_stored(), points=3.0, notes=["melodies agree"]))
    assert not set_script.good(dict(_stored(), points=set_script.MIN_POINTS - 0.1, notes=[]))
    assert not set_script.good(dict(_stored(), points=4.0, notes=["melodies clash"]))
    assert not set_script.good({"method": set_script.METHOD, "mix_beats": 64, "kind": "none"})
    assert not set_script.good(None)


def _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c")):
    from utils.audio import setlist
    monkeypatch.setattr(set_script, "script_path", lambda: tmp_path / "set_scripts.json")
    monkeypatch.setattr(set_script, "_separated", lambda a, b: [False, False])
    live = {p: Record(p, "A", p, 124.0, "8A", "House") for p in live_paths}
    g = {"records": {p: {"sig": f"sig:{p}"} for p in live}}

    class Side:
        def __init__(self, rec):
            self.rec, self.ok = rec, True
    monkeypatch.setattr(setlist, "_Side", Side)
    return g, live


def test_the_step_judge_takes_a_heard_plan_over_judging_one(monkeypatch, tmp_path):
    """Asked about a step, the walk's judge answers from the plan stored and
    heard for it where there is one, else plans it without rendering; once."""
    g, live = _judged_world(monkeypatch, tmp_path)
    scripts = {"version": set_script.VERSION, "pairs": {"a": {"b": {"64": dict(
        _stored(sig_from="sig:a", sig_to="sig:b"), points=1.0, notes=[], semitones=[0, 0], stems=[False, False])}}}}
    asked = []

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        asked.append((a.rec.path, b.rec.path, out_semis, in_semis, render))
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    judge = set_script.step_judge(g, live, scripts=scripts)
    assert not judge("a", "b", 0, 0)                     # heard: 1.0 points
    assert judge("b", "c", 0, 1) and judge("b", "c", 0, 1)
    assert asked == [("b", "c", 0, 1, False)]            # judged once, not rendered, at the chain's key shifts


def test_a_step_heard_no_good_is_refused_at_any_key_shift(monkeypatch, tmp_path):
    """Refused at the key shifts it was heard at, a pair came back into the sets
    a round later at a semitone more, judged good without rendering, and was no
    good again (a 23 dB fall after the blend, twice). A semitone does not lift a
    fall; a pair heard good at other shifts is still judged again at these."""
    g, live = _judged_world(monkeypatch, tmp_path)
    heard = lambda points: dict(_stored(sig_from="sig:a", sig_to="sig:b"), points=points, notes=[],
                                semitones=[0, 0], stems=[False, False])
    asked = []

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        asked.append((a.rec.path, b.rec.path, out_semis, in_semis))
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    scripts = {"version": set_script.VERSION, "pairs": {"a": {"b": {"64": heard(1.0)}}}}
    judge = set_script.step_judge(g, live, scripts=scripts)
    assert not judge("a", "b", 0, 1) and asked == []
    scripts = {"version": set_script.VERSION, "pairs": {"a": {"b": {"64": heard(3.0)}}}}
    judge = set_script.step_judge(g, live, scripts=scripts)
    assert judge("a", "b", 0, 1) and asked == [("a", "b", 0, 1)]


def test_a_walk_that_hears_its_steps_stores_them_for_the_build(monkeypatch, tmp_path):
    """Judged without rendering, about one step in six a walk took was not good
    once heard. Hearing, the judge renders a step before the walk takes it, and
    keeps the plan, so the build does not plan it again."""
    g, live = _judged_world(monkeypatch, tmp_path)
    planned = []

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        planned.append((a.rec.path, b.rec.path, render))
        bad = render and (a.rec.path, b.rec.path) == ("a", "b")
        return dict(_stored(mix_beats=mix_beats), points=1.0 if bad else 3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    judge = set_script.step_judge(g, live, scripts=set_script.load(), hear=True)
    assert not judge("a", "b", 0, 0) and judge("a", "c", 0, 0)
    assert planned == [("a", "b", True), ("a", "c", True)] and judge.heard == 2
    set_script.save(judge.scripts)
    planned.clear()
    s = set_script.build(g, [["a", "c"]], live, 64, render=True)
    assert planned == []                                              # heard in the walk: not planned again
    assert set_script.good(set_script.entry(s, "a", "c"))
    assert not set_script.good(set_script.entry(s, "a", "b"))         # the refusal is kept


def test_the_sets_are_walked_again_around_a_step_heard_to_be_no_good(monkeypatch, tmp_path):
    """Judged without rendering a → b looks good; rendered, it is not. The next
    round's walk is refused it and goes another way, and the refusal is kept."""
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path)
    monkeypatch.setattr(setlist, "save", lambda graph: None)

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        bad = render and (a.rec.path, b.rec.path) == ("a", "b")
        return dict(_stored(mix_beats=mix_beats), points=1.0 if bad else 3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    walks = []

    def make_sets(graph, recs, *, profiles=None, key_sync=True, step_ok=None, keep=None):
        walks.append(step_ok("a", "b", 0, 0))
        return [["a", "b", "c"]] if walks[-1] else [["a", "c"]]
    monkeypatch.setattr(setlist, "make_sets", make_sets)
    sets, scripts = set_script.walk_sets(g, live, lengths=(64,), mix_beats=64)
    assert walks == [True, False]
    assert sets == [["a", "c"]] and g["sets"] == [["a", "c"]]
    assert set_script.good(set_script.entry(scripts, "a", "c"))
    assert not set_script.good(set_script.entry(scripts, "a", "b"))   # kept as heard


def test_only_a_set_holding_a_weak_step_is_walked_again(monkeypatch, tmp_path):
    """Walking every set again moved the steps of sets already heard good, and
    a moved step could hear worse than it judged: the good sets are kept."""
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c", "d", "e"))
    monkeypatch.setattr(setlist, "save", lambda graph: None)

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        bad = render and (a.rec.path, b.rec.path) == ("a", "b")
        return dict(_stored(mix_beats=mix_beats), points=1.0 if bad else 3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    kept = []

    def make_sets(graph, recs, *, profiles=None, key_sync=True, step_ok=None, keep=None):
        kept.append([list(p) for p in keep or []])
        return list(keep or []) + ([["a", "b"]] if step_ok("a", "b", 0, 0) else [["a", "c"]]) \
            + ([] if keep else [["d", "e"]])
    monkeypatch.setattr(setlist, "make_sets", make_sets)
    sets, scripts = set_script.walk_sets(g, live, lengths=(64,), mix_beats=64)
    assert kept == [[], [["d", "e"]]]                   # the good set is handed back, not walked again
    assert sets == [["d", "e"], ["a", "c"]]


def test_the_deck_plays_the_old_sets_until_the_new_ones_are_heard(monkeypatch, tmp_path):
    """The new sets were written before their blends were planned: a walk that
    was stopped left them selectable, and the old ones' plans were gone."""
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c", "d", "e"))
    monkeypatch.setattr(set_script, "plan_pair", lambda a, b, mix_beats, *k, render=True: dict(
        _stored(mix_beats=mix_beats), points=3.0, notes=[]))
    set_script.build(g, [["a", "b"]], live, 64)
    g["sets"] = [["a", "b"]]
    saved = []
    monkeypatch.setattr(setlist, "save", lambda graph: saved.append([list(p) for p in graph["sets"]]))
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [["c", "d", "e"]])

    def stopped(row):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(set_script, "_plan_row", stopped)
        with pytest.raises(KeyboardInterrupt):
            set_script.walk_sets(g, live, lengths=(64,), mix_beats=64, fresh=True)
    assert saved == [] and g["sets"] == [["a", "b"]]
    assert set_script.good(set_script.entry(set_script.load(), "a", "b"))
    set_script.walk_sets(g, live, lengths=(64,), mix_beats=64, fresh=True)
    assert saved == [[["c", "d", "e"]]]
    assert set_script.good(set_script.entry(set_script.load(), "c", "d"))


def test_a_walk_that_was_stopped_is_owed_until_it_is_done(monkeypatch, tmp_path):
    """The next start saw records and pairs all measured, and only filled in plans for the sets it had."""
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c"))
    monkeypatch.setattr(set_script, "plan_pair", lambda a, b, mix_beats, *k, render=True: dict(
        _stored(mix_beats=mix_beats), points=3.0, notes=[]))
    monkeypatch.setattr(setlist, "save", lambda graph: None)
    monkeypatch.setattr(setlist, "_changed", lambda *a: False)
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [["a", "b", "c"]])
    g.update(method=setlist.METHOD, sets_method=setlist.SET_METHOD, walking=True, sets=[])
    assert setlist.needs_build(g, list(live.values()))
    set_script.walk_sets(g, live, lengths=(64,), mix_beats=64)
    assert "walking" not in g and not setlist.needs_build(g, list(live.values()))


def test_a_plan_made_on_another_file_does_not_pass_a_walk(monkeypatch, tmp_path):
    """A replaced record whose new plan failed kept its old one, which the walk took and the deck then refused."""
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c"))
    broken = []

    def plan(a, b, mix_beats, *k, render=True):
        if broken:
            raise OSError("cannot allocate memory")
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan)
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: [["a", "b"]])
    monkeypatch.setattr(setlist, "save", lambda graph: None)
    g.update(sets=[["a", "b"]], sets_method=setlist.SET_METHOD)
    scripts = set_script.build(g, g["sets"], live, 64)
    assert set_script.standing(g, scripts, live, True, 64) == [["a", "b"]]
    g["records"]["b"]["sig"] = "v2:another"
    broken.append(True)
    said = []
    set_script.walk_sets(g, live, lengths=(64,), mix_beats=64, progress=said.append)
    assert set_script.standing(g, set_script.load(), live, True, 64) == [] and any("still not good" in x for x in said)


def test_a_pair_whose_worker_failed_is_not_one_that_does_not_lock(monkeypatch, tmp_path):
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c"))
    broken = [True]

    def plan(a, b, mix_beats, *k, render=True):
        if a.rec.path == "a" and broken:
            raise OSError("cannot allocate memory")
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan)
    scripts = set_script.build(g, [["a", "b", "c"]], live, 64)
    assert set_script.entry(scripts, "a", "b") is None and set_script.good(set_script.entry(scripts, "b", "c"))
    assert set_script.needs_build(scripts, g, [["a", "b", "c"]], live, 64)
    broken.clear()
    assert set_script.good(set_script.entry(set_script.build(g, [["a", "b", "c"]], live, 64), "a", "b"))


def test_the_track_listing_says_how_many_blends_are_weak(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path
    from utils.audio import library, setlist
    tool = Path(__file__).resolve().parents[2] / "maintenance" / "records_graph.py"
    spec = importlib.util.spec_from_file_location("records_graph_tool", tool)
    listing = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(listing)
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c"))
    monkeypatch.setattr(setlist, "live_sets", lambda *a: [["a", "b", "c"]])
    monkeypatch.setattr(library, "finished_mixes", lambda: [])
    worth = {"b": 3.0, "c": 3.0}
    monkeypatch.setattr(set_script, "plan_pair", lambda a, b, mix_beats, *k, render=True: dict(
        _stored(mix_beats=mix_beats), points=worth[b.rec.path], notes=[]))
    out = tmp_path / "sets.md"
    set_script.build(g, [["a", "b", "c"]], live, 64)
    listing.write_listing(g, list(live.values()), out, 64)
    assert "good once heard" not in out.read_text()
    worth["c"] = -5.0
    set_script.save({"version": set_script.VERSION, "pairs": {}, "built": 0})
    set_script.build(g, [["a", "b", "c"]], live, 64)
    listing.write_listing(g, list(live.values()), out, 64)
    assert "1 of 2 blends are not planned ahead or were not good once heard." in out.read_text()


def test_the_round_with_the_fewest_weak_blends_is_the_one_kept(monkeypatch, tmp_path):
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c", "d", "e"))
    monkeypatch.setattr(setlist, "save", lambda graph: None)
    monkeypatch.setattr(set_script, "ROUNDS", 3)
    monkeypatch.setattr(set_script, "plan_pair", lambda a, b, mix_beats, *k, render=True: dict(
        _stored(mix_beats=mix_beats), points=1.0 if b.rec.path in ("b", "e") else 3.0, notes=[]))
    walks = iter([[["a", "b", "e"]], [["a", "c", "b"]], [["a", "e", "b"]]])
    monkeypatch.setattr(setlist, "make_sets", lambda *a, **k: next(walks))
    said = []
    sets, scripts = set_script.walk_sets(g, live, lengths=(64,), mix_beats=64, progress=said.append)
    assert sets == g["sets"] == [["a", "c", "b"]]
    assert said[-1] == "still not good: A — c → A — b"
    assert set_script.good(set_script.entry(scripts, "a", "c"))


def test_a_pair_is_judged_again_once_its_records_are_separated(monkeypatch, tmp_path):
    from utils.audio import setlist
    monkeypatch.setattr(set_script, "script_path", lambda: tmp_path / "set_scripts.json")
    separated = [False, False]
    monkeypatch.setattr(set_script, "_separated", lambda a, b: list(separated))
    live = {p: Record(p, "A", p, 124.0, "8A", "House") for p in ("a", "b")}
    g = {"records": {p: {"sig": f"sig:{p}"} for p in live}}
    monkeypatch.setattr(setlist, "_Side", lambda rec: SimpleNamespace(rec=rec, ok=True))
    monkeypatch.setattr(set_script, "plan_pair", lambda *a, **k: dict(_stored(), points=3.0, notes=[]))
    s = set_script.build(g, [["a", "b"]], live, 64, render=False)
    assert not set_script.needs_build(s, g, [["a", "b"]], live, 64)
    separated[1] = True
    assert set_script.needs_build(s, g, [["a", "b"]], live, 64)


def test_every_pair_is_planned_at_each_of_the_booths_blend_lengths(monkeypatch, tmp_path):
    """A set played at the booth's 32 or 256 beats is a replay too: with one
    length planned, changing it at the booth sent every blend of the set live."""
    from utils.audio import records as R, setlist
    assert set_script.LENGTHS == R.CrossfadeSource.BLEND_CHOICES
    monkeypatch.setattr(set_script, "script_path", lambda: tmp_path / "set_scripts.json")
    monkeypatch.setattr(set_script, "_separated", lambda a, b: [False, False])
    live = {p: Record(p, "A", p, 124.0, "8A", "House") for p in ("a", "b")}
    g = {"records": {p: {"sig": f"sig:{p}"} for p in live}}
    monkeypatch.setattr(setlist, "_Side", lambda rec: SimpleNamespace(rec=rec, ok=True))
    planned = []

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        planned.append(mix_beats)
        return dict(_stored(mix_beats=mix_beats, beats=mix_beats), points=3.0, notes=[])
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    s = set_script.build(g, [["a", "b"]], live, render=False)
    assert sorted(planned) == [32, 64, 256]
    assert not set_script.needs_build(s, g, [["a", "b"]], live)
    graph = {"records": {"a": {"sig": "sig:a"}, "b": {"sig": "sig:b"}}}
    for length in set_script.LENGTHS:
        stored = set_script.stored_for(s, graph, "a", "b", length)
        assert stored is not None and stored["beats"] == length
    assert set_script.stored_for(s, graph, "a", "b", 128) is None


def test_a_version_1_file_keeps_its_plans_under_the_length_they_were_planned_at(monkeypatch, tmp_path):
    import json
    path = tmp_path / "set_scripts.json"
    monkeypatch.setattr(set_script, "script_path", lambda: path)
    path.write_text(json.dumps({"version": 1, "built": 5, "mix_beats": 64,
                                "pairs": {"a": {"b": _stored(sig_from="sig:a", sig_to="sig:b")}}}))
    s = set_script.load()
    assert s["version"] == set_script.VERSION and s["built"] == 5
    assert s["pairs"]["a"]["b"]["64"]["start"] == 180.0
    graph = {"records": {"a": {"sig": "sig:a"}, "b": {"sig": "sig:b"}}}
    assert set_script.stored_for(s, graph, "a", "b", 64) is not None
    assert set_script.stored_for(s, graph, "a", "b", 256) is None      # still to be planned


def test_shared_step_keeps_each_audition_in_its_own_key(monkeypatch, tmp_path):
    """Two walks enter b in different keys. Both b → c plans survive a reload."""
    g, live = _judged_world(monkeypatch, tmp_path)
    live["b"] = Record("b", "A", "b", 124, "3A", "House")
    sets = [["a", "b", "c"], ["b", "c"]]
    routes = [set_script.semitone_chain(path, live)[-2:] for path in sets]
    assert routes[0] != routes[1]

    def plan(a, b, length, out_semis, in_semis, render=True):
        return dict(_stored(mix_beats=length), points=3.5, notes=[], offset=10 + out_semis)
    monkeypatch.setattr(set_script, "plan_pair", plan)
    set_script.build(g, sets, live, (32, 64))
    scripts = set_script.load()
    assert not set_script.needs_build(scripts, g, sets, live, (32, 64))
    for shifts in routes:
        for length in (32, 64):
            saved = set_script.stored_for(scripts, g, "b", "c", length, shifts)
            assert saved["offset"] == 10 + shifts[0]
            plan = set_script.lookup(scripts, g, _deck(path="b"), _nxt(path="c"), length, shifts)
            assert plan.offset == saved["offset"]
    assert set_script.stored_for(scripts, g, "b", "c", 64, [-1, -1]) is None
    g["records"]["c"]["sig"] = "changed"
    assert all(set_script.stored_for(scripts, g, "b", "c", 64, s) is None for s in routes)


def test_set_minutes_follow_the_script_then_fall_back_if_a_file_changed(monkeypatch, tmp_path):
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path)
    for info in g["records"].values():
        info["seconds"] = 300
    pairs = {}
    set_script._keep(pairs, g["records"], "a", "b", 64, [0, 0], _stored(start=150, offset=90, ratio=1))
    scripts = {"pairs": pairs}
    assert setlist.describe(g, ["a", "b"], live, scripts=scripts)["minutes"] == 6
    g["records"]["b"]["sig"] = "changed"
    assert setlist.describe(g, ["a", "b"], live, scripts=scripts) == setlist.describe(g, ["a", "b"], live)


def test_an_alternate_key_rejection_survives_pruning(monkeypatch, tmp_path):
    g, live = _judged_world(monkeypatch, tmp_path)
    pairs = {}
    for semis, score in [(0, 4.0), (1, 0.4)]:
        set_script._keep(pairs, g["records"], "a", "b", 64, [0, semis], dict(_stored(), points=score))
    set_script.save({"version": set_script.VERSION, "pairs": pairs})
    scripts = set_script.build(g, [], live, 64)
    monkeypatch.setattr(set_script, "plan_pair", lambda *a, **k: pytest.fail("rejudged a rejected pair"))
    assert not set_script.step_judge(g, live, scripts=scripts)("a", "b", 0, -1)


def test_the_good_sets_already_there_are_kept_when_the_library_grows(monkeypatch, tmp_path):
    """A walk began from nothing: one new record and every set somebody had
    listened to was gone."""
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c", "d", "e"))
    monkeypatch.setattr(setlist, "save", lambda graph: None)
    monkeypatch.setattr(set_script, "plan_pair", lambda a, b, mix_beats, *k, render=True: dict(
        _stored(mix_beats=mix_beats), points=1.0 if b.rec.path == "b" else 3.0, notes=[]))
    scripts = set_script.build(g, [["a", "c"], ["a", "b"]], live, 64)
    g.update(sets=[["a", "c"], ["a", "b"], ["d", "gone"]], sets_method=setlist.SET_METHOD)
    assert set_script.standing(g, scripts, live, True, 64) == [["a", "c"]]      # one is weak, one lost a record
    kept = []

    def make_sets(graph, recs, *, profiles=None, key_sync=True, step_ok=None, keep=None):
        kept.append(list(keep or []))
        return list(keep or []) + [["d", "e"]]
    monkeypatch.setattr(setlist, "make_sets", make_sets)
    set_script.walk_sets(g, live, lengths=(64,), mix_beats=64)
    set_script.walk_sets(g, live, lengths=(64,), mix_beats=64, fresh=True)
    assert kept == [[["a", "c"]], []]
    g["sets_method"] = setlist.SET_METHOD - 1
    assert set_script.standing(g, scripts, live, True, 64) == []                # another taste made them


def test_a_full_list_of_sets_leaves_room_for_the_new_records(monkeypatch, tmp_path):
    from utils.audio import setlist
    g, live = _judged_world(monkeypatch, tmp_path, live_paths=("a", "b", "c", "d", "e"))
    points = {"b": 3.0, "c": 5.0, "d": 4.0, "e": 6.0}
    monkeypatch.setattr(set_script, "plan_pair", lambda a, b, mix_beats, *k, render=True: dict(
        _stored(mix_beats=mix_beats), points=points[b.rec.path], notes=[]))
    sets = [["a", b] for b in "bcde"]
    scripts = set_script.build(g, sets, live, 64)
    g.update(sets=sets, sets_method=setlist.SET_METHOD)
    monkeypatch.setattr(setlist, "max_sets", lambda live: 4)
    assert set_script.standing(g, scripts, live, True, 64) == [["a", "e"], ["a", "c"], ["a", "d"]]
    monkeypatch.setattr(setlist, "max_sets", lambda live: 5)
    assert set_script.standing(g, scripts, live, True, 64) == sets


def test_a_blend_only_judged_is_heard_when_a_build_can_hear(monkeypatch, tmp_path):
    """A preview without rendering left plans that no later build listened to: the sets held
    blends nobody had heard, and called them good."""
    g, live = _judged_world(monkeypatch, tmp_path)
    asked = []

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        asked.append(render)
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[], heard={"dip": 0.0} if render else None)
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    sets = [["a", "b"]]
    set_script.build(g, sets, live, 64, render=False)
    set_script.build(g, sets, live, 64, render=False)
    assert asked == [False], "a preview is kept as one"
    assert set_script.needs_build(set_script.load(), g, sets, live, 64)
    set_script.build(g, sets, live, 64)
    set_script.build(g, sets, live, 64)
    assert asked == [False, True]
    assert not set_script.needs_build(set_script.load(), g, sets, live, 64)


def test_a_blend_that_could_not_be_replayed_is_not_tried_at_every_build(monkeypatch, tmp_path):
    g, live = _judged_world(monkeypatch, tmp_path)
    asked = []

    def plan_pair(a, b, mix_beats, out_semis, in_semis, render=True):
        asked.append(render)
        return dict(_stored(mix_beats=mix_beats), points=3.0, notes=[set_script.NOT_HEARD], heard=None)
    monkeypatch.setattr(set_script, "plan_pair", plan_pair)
    for _ in range(2):
        set_script.build(g, [["a", "b"]], live, 64)
    assert asked == [True]
