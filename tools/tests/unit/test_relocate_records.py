"""Records found again by their sound after their files were moved, with
everything that was measured of them."""
import json
import os
from pathlib import Path

import numpy as np
import pytest

from tools.maintenance import record_stems
from tools.maintenance import relocate_records as M
from utils.audio import beatgrid, mixcheck, set_script, setlist, songmap, stems
from utils.audio.audio_identity import audio_signature

TICKS = [round(0.5 * i, 4) for i in range(40)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A library of three records in one folder, all measured."""
    memory = tmp_path / "memory"
    monkeypatch.setattr(beatgrid, "TICKS_DIR", memory / "ticks")
    monkeypatch.setattr(songmap, "MAP_DIR", memory / "maps")
    monkeypatch.setattr(stems, "STEM_DIR", memory / "stems")
    for name, folder in (("ENV_DIR", "env2"), ("HITS_DIR", "env_hits"), ("ATTACK_DIR", "env_attack"), ("BOOM_DIR", "env_boom")):
        monkeypatch.setattr(mixcheck, name, memory / folder)
    monkeypatch.setattr(setlist, "graph_path", lambda: memory / "graph.json")
    monkeypatch.setattr(setlist, "_lock_path", lambda: memory / "graph.lock")
    monkeypatch.setattr(set_script, "script_path", lambda: memory / "set_scripts.json")
    monkeypatch.setattr(record_stems, "set_playing", lambda: False)
    library = tmp_path / "Music"
    (library / "all").mkdir(parents=True)
    paths = {}
    for i, name in enumerate(("one", "two", "three")):
        f = library / "all" / f"{name}.mp3"
        f.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x05tags." + bytes([i + 1]) * 300_000)
        paths[name] = str(f)
        _measure(str(f), 120 + i)
    one, two, three = paths.values()
    rows = [{"filename": f"{n}.mp3", "filepath": p, "bpm": 120 + i, "genre": "House"} for i, (n, p) in enumerate(paths.items())]
    (library / "dj_catalog.json").write_text(json.dumps(rows))
    setlist.save({**setlist.load(), "records": {p: {"sig": audio_signature(p), "seconds": 300.0} for p in paths.values()},
                  "edges": {one: {two: {"beats": 64}}}, "checked": {one: [three, two]}, "sets": [[one, two, three]],
                  "set_plans": [{"set_index": 0, "transitions": [{"from": one, "to": two}]}]})
    set_script.save({**set_script.load(), "pairs": {one: {two: {"64": {"kind": "blend"}}}}})
    return library, paths, memory


def _caches(path):
    return [beatgrid._ticks_path(path), songmap._cache_path(path)] + [
        mixcheck._cache_path(path, b) for b in ("kick", "hits", "attack", "boom")]


def _measure(path, bpm):
    ticks, *arrays = _caches(path)
    ticks.parent.mkdir(parents=True, exist_ok=True)
    ticks.write_text(json.dumps({"bpm": bpm, "audio_signature": audio_signature(path), "target_bpm": float(bpm),
                                 "ticks": TICKS, "alternate_ticks": None}))
    for f in arrays:
        f.parent.mkdir(parents=True, exist_ok=True)
        np.savez(f, env=np.zeros(4), signature=np.asarray(audio_signature(path)))


def _run(library, *args):
    return M.main(["--catalog", str(library / "dj_catalog.json"), *args])


def _tidy(library, paths):
    """One is moved, two is moved and renamed, three is deleted."""
    new = {"one": library / "House" / "one.mp3", "two": library / "Trance" / "Deep" / "Second.mp3"}
    for name, dest in new.items():
        dest.parent.mkdir(parents=True)
        os.rename(paths[name], dest)
    os.remove(paths["three"])
    return {k: str(v) for k, v in new.items()}


def test_a_dry_run_says_so_and_touches_nothing(world, capsys):
    library, paths, memory = world
    _tidy(library, paths)
    held = lambda: {f: f.read_bytes() for f in memory.rglob("*") if f.is_file() and f.name != "graph.lock"}
    before = held()
    assert _run(library) == 0
    assert "would carry 2 moved records" in capsys.readouterr().out
    assert held() == before


def test_everything_measured_follows_the_files_to_where_they_are(world, capsys):
    library, paths, memory = world
    new = _tidy(library, paths)
    one, two, gone = new["one"], new["two"], paths["three"]
    assert _run(library, "--apply") == 0
    g = setlist.load()
    assert set(g["records"]) == {one, two, gone}
    assert g["edges"] == {one: {two: {"beats": 64}}} and g["checked"] == {one: sorted([gone, two])}
    assert g["sets"] == [[one, two, gone]] and g["set_plans"][0]["transitions"] == [{"from": one, "to": two}]
    assert set_script.load()["pairs"] == {one: {two: {"64": {"kind": "blend"}}}}
    rows = json.loads((library / "dj_catalog.json").read_text())
    assert [(r["filename"], r["filepath"]) for r in rows] == [("one.mp3", one), ("Second.mp3", two), ("three.mp3", gone)]
    assert beatgrid.ticks_available(one, 120) and beatgrid.ticks_available(two, 121)
    for new_path, old in ((one, paths["one"]), (two, paths["two"])):
        assert all(f.is_file() for f in _caches(new_path)) and not any(f.exists() for f in _caches(old))
    assert all(f.is_file() for f in _caches(gone))                      # nothing of a deleted record is thrown away
    capsys.readouterr()
    assert _run(library, "--apply") == 0                                 # and again: nothing left to do
    assert "carried 0 moved records, and measurements: none" in capsys.readouterr().out


def test_a_copy_of_a_record_is_not_the_record_moved(world):
    library, paths, _ = world
    copy = library / "all" / "one again.mp3"
    copy.write_bytes(Path(paths["one"]).read_bytes())
    assert M.moves([{"filepath": paths["one"]}], {paths["one"]: audio_signature(paths["one"])}, M.scan(library)) == {}
    assert _run(library, "--apply") == 0
    assert all(f.is_file() for f in _caches(paths["one"]))


@pytest.mark.parametrize("suffix", [".opus", ".flac"])
def test_measurements_made_elsewhere_are_brought_in_and_ours_stay(world, tmp_path, suffix):
    library, paths, memory = world
    other = tmp_path / "other"
    one = paths["one"]
    for f in _caches(one):
        digits = len(f.name.split(".")[0])
        there = other / f.parent.name.removesuffix(".test")
        there.mkdir(parents=True, exist_ok=True)
        os.rename(f, there / ("0" * digits + f.name[digits:]))
    identity = audio_signature(one).split(":")[1]
    (other / "stems").mkdir()
    (other / "stems" / f"{identity}{suffix}").write_bytes(b"voice")
    np.savez(other / "stems" / f"{identity}.npz", version=np.asarray(stems.VERSION))
    ours = _caches(paths["two"])[0].read_bytes()
    assert _run(library, "--from", str(other), "--apply") == 0
    assert all(f.is_file() for f in _caches(one)) and beatgrid.ticks_available(one, 120)
    assert stems._held(audio_signature(one)) and (other / "stems" / f"{identity}{suffix}").is_file()
    assert stems._files(audio_signature(one))[0].suffix == suffix
    assert _caches(paths["two"])[0].read_bytes() == ours


def test_ticks_counted_at_another_tempo_are_not_brought_in(world, tmp_path):
    """Ticks are read against the catalog's tempo: at another one they are refused."""
    library, paths, _ = world
    here, bpms = M.scan(library), {paths["one"]: 90}
    ticks = beatgrid._ticks_path(paths["one"])
    other = tmp_path / "other" / "ticks"
    other.mkdir(parents=True)
    os.rename(ticks, other / ("0" * 16 + ".json"))
    M.carry_caches(here, [other.parent], bpms, True)
    assert not ticks.exists()


def test_it_waits_for_a_build_and_for_a_set(world, monkeypatch, capsys):
    library, paths, _ = world
    _tidy(library, paths)
    held = setlist._take_lock()
    assert _run(library, "--apply") == 2
    held.close()
    monkeypatch.setattr(record_stems, "set_playing", lambda: True)
    assert _run(library, "--apply") == 2
    assert capsys.readouterr().err.count("REFUSED") == 2
    assert set(setlist.load()["records"]) == set(paths.values())


def test_a_library_that_is_not_there_is_not_an_empty_one(tmp_path, world):
    library, _, _ = world
    assert M.main(["--catalog", str(tmp_path / "nowhere.json")]) == 2
    assert _run(library, "--library", str(tmp_path / "empty")) == 2
    assert _run(library, "--from", str(tmp_path / "no such folder")) == 2


def test_two_records_of_one_name_are_not_told_apart_by_it(world):
    """Both went to the one file left of that name: one record's beats, cues and blends were
    written onto another's."""
    library, paths, _ = world
    a, b = str(library / "A" / "intro.mp3"), str(library / "B" / "intro.mp3")
    left = library / "New" / "intro.mp3"
    left.parent.mkdir()
    left.write_bytes(b"another master of one of them")
    rows = [{"filepath": a}, {"filepath": b}]
    assert M.moves(rows, {}, M.scan(library)) == {}
    assert M.moves(rows[:1], {}, M.scan(library)) == {a: str(left)}, "alone, the name is enough"


def test_a_file_found_by_its_audio_is_not_given_away_by_its_name(world):
    library, paths, _ = world
    new = library / "House" / "one.mp3"
    new.parent.mkdir()
    known = {paths["one"]: audio_signature(paths["one"])}
    os.rename(paths["one"], new)
    other = str(library / "Elsewhere" / "one.mp3")               # gone too, and never measured
    out = M.moves([{"filepath": other}, {"filepath": paths["one"]}], known, M.scan(library))
    assert out == {paths["one"]: str(new)}
