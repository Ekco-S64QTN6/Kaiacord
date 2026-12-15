"""Blends planned ahead of time: judged, stored, and replayed as planned."""
from types import SimpleNamespace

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
    s = set_script.build(g, [["a", "b"]], live, 32, render=False)
    assert planned == [] and "b" not in s["pairs"]                    # a pair no set holds is dropped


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
