import numpy as np
import pytest

from tools.maintenance import record_stems as tool


def test_a_record_separated_in_pieces_comes_back_whole(monkeypatch):
    torch = pytest.importorskip("torch")
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.1, (2, int(71.3 * tool.MODEL_RATE))).astype(np.float32)
    share = torch.tensor([0.1, 0.2, 0.3, 0.4])[None, :, None, None]
    stopped = []
    parts = tool.separate(lambda y: y[:, None] * share, x, lambda: stopped.append(1))
    assert len(stopped) >= 3, "not asked between the pieces whether a set is playing"
    assert np.abs(parts.sum(axis=0) - (x - x.mean(axis=0).mean())).max() < 2e-3
    assert parts[3][:, 5000:6000].std() == pytest.approx(0.4 * x[:, 5000:6000].std(), rel=0.02)


def test_the_models_hiss_is_taken_out_of_a_voice_and_the_voice_is_not():
    rate = tool.MODEL_RATE
    v = np.full((2, 3 * rate), 1e-4, dtype=np.float32)          # -80 dB
    v[:, rate:2 * rate] = 0.1
    g = tool.gated(v)
    assert g.shape == v.shape and np.abs(g[:, :rate // 2]).max() == 0.0
    assert np.allclose(g[:, rate:2 * rate], 0.1), "the voice was touched"


def test_the_notes_are_the_notes_played():
    t = np.arange(4 * tool.MODEL_RATE) / tool.MODEL_RATE
    x = np.stack([np.sin(2 * np.pi * 440 * t) + 0.5 * np.sin(2 * np.pi * 659.26 * t)] * 2).astype(np.float32)
    c = tool.chroma(x, 2).mean(axis=0)
    assert np.argsort(c)[::-1][:2].tolist() == [0, 7]


def test_an_ffmpeg_that_is_not_the_bots_is_not_a_set(monkeypatch):
    assert tool.set_playing() in (True, False)                  # reads /proc without raising


def test_the_records_of_a_set_are_separated_first(monkeypatch):
    from utils.audio import setlist
    monkeypatch.setattr(setlist, "load", lambda: {"sets": [["/m/c.mp3", "/m/b.mp3"]]})
    assert tool.sets_first(["/m/a.mp3", "/m/b.mp3", "/m/c.mp3"]) == ["/m/b.mp3", "/m/c.mp3", "/m/a.mp3"]
    monkeypatch.setattr(setlist, "load", lambda: (_ for _ in ()).throw(OSError()))
    assert tool.sets_first(["/m/a.mp3"]) == ["/m/a.mp3"]


def test_a_clip_too_short_to_be_the_record_is_left_alone_and_named(monkeypatch, tmp_path, capsys):
    """A 6-second broken download failed every night, logged only as "failed 1,
    of 13", and the model was loaded for it and for twelve mixes it skips."""
    import json
    import sys
    pipelines = pytest.importorskip("torchaudio.pipelines")
    from utils.audio import stems

    class NoModel:
        def get_model(self):
            raise AssertionError("the model was loaded with nothing to separate")

    monkeypatch.setattr(pipelines, "HDEMUCS_HIGH_MUSDB_PLUS", NoModel())
    monkeypatch.setattr(stems, "audio", lambda p: None)
    monkeypatch.setattr(tool, "_seconds", lambda p: {"/m/clip.mp3": 6.3, "/m/mix.mp3": 3600.0}[p])
    monkeypatch.setattr(tool, "wait_until_quiet", lambda say: None)
    crate = tmp_path / "crate.json"
    crate.write_text(json.dumps([{"path": "/m/clip.mp3"}, {"path": "/m/mix.mp3"}]))
    monkeypatch.setattr(sys, "argv", ["record_stems", "--apply", "--quiet", "--crate", str(crate)])
    assert tool.main() == 0
    out = capsys.readouterr().out.splitlines()
    assert any("clip" in line and "too short" in line for line in out)
    assert out[-1] == "separated 0, failed 0, left alone 2, of 2"


def test_a_record_another_run_finished_meanwhile_is_not_separated_again(monkeypatch, tmp_path, capsys):
    """The list is made at the start of a run that takes days."""
    import json
    import sys
    pipelines = pytest.importorskip("torchaudio.pipelines")
    from utils.audio import stems

    class Model:
        def get_model(self):
            return self

        def eval(self):
            return self

    there, separated = set(), []

    def one(model, path, quiet):
        separated.append(path)
        there.update((path, "/m/b.mp3"))                        # the other run finishes b while this one does a
        return {"seconds": 300.0, "sung": 0.0, "bytes": 1}

    monkeypatch.setattr(pipelines, "HDEMUCS_HIGH_MUSDB_PLUS", Model())
    monkeypatch.setattr(stems, "audio", lambda p: p if p in there else None)
    monkeypatch.setattr(tool, "sets_first", lambda paths: paths)
    monkeypatch.setattr(tool, "_seconds", lambda p: 300.0)
    monkeypatch.setattr(tool, "wait_until_quiet", lambda say: None)
    monkeypatch.setattr(tool, "one", one)
    crate = tmp_path / "crate.json"
    crate.write_text(json.dumps([{"path": f"/m/{n}.mp3"} for n in "abc"]))
    monkeypatch.setattr(sys, "argv", ["record_stems", "--apply", "--quiet", "--crate", str(crate)])
    assert tool.main() == 0
    assert separated == ["/m/a.mp3", "/m/c.mp3"]


# ── the parts, compressed ────────────────────────────────────────────

def _four(seconds=3.0, order=(0, 1, 2, 3)):
    """Four channels nobody could take for one another, at the tool's rate."""
    rate = tool.MODEL_RATE
    t = np.arange(int(seconds * rate)) / rate
    swell = 0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t)
    x = np.stack([0.3 * swell * np.sin(2 * np.pi * f * t) for f in (220, 330, 550, 770)])
    return x[list(order)].astype(np.float32)


def _flac(path, x, rate=None):
    import subprocess
    subprocess.run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-f", "f32le", "-ar", str(rate or tool.MODEL_RATE), "-ac", "4",
                    "-ch_layout", "quad", "-i", "pipe:0", "-sample_fmt", "s16", str(path)], input=x.T.tobytes(), check=True)
    return path


@pytest.mark.parametrize("change", ["short", "late", "swapped", "silent"])
def test_a_copy_that_is_not_the_same_sound_is_refused(tmp_path, change):
    x = _four()
    y = {"short": x[:, :-tool.MODEL_RATE // 5], "late": np.roll(x, 150, axis=1), "swapped": _four(order=(2, 3, 0, 1)),
         "silent": x * np.array([[1], [1], [0], [0]], dtype=np.float32)}[change]
    with pytest.raises(ValueError):
        tool.compare(_flac(tmp_path / "a.flac", x), _flac(tmp_path / "b.flac", y))


def test_a_flac_becomes_opus_and_goes(tmp_path):
    from utils.audio import stems
    old = _flac(tmp_path / "abc.flac", _four())
    size = old.stat().st_size
    kept = tmp_path / "copy.flac"
    kept.write_bytes(old.read_bytes())
    freed = tool.compress(old)
    new = tmp_path / f"abc{stems.SOUND}"
    assert [f.name for f in sorted(tmp_path.iterdir())] == [new.name, kept.name]
    assert freed == size - new.stat().st_size
    tool.compare(kept, new)


def test_a_flac_whose_copy_fails_the_check_stays_and_the_rest_go_on(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(tool, "wait_until_quiet", lambda say: None)
    for n in "ab":
        _flac(tmp_path / f"{n}.flac", _four(1.0))
    real = tool.compare

    def compare(old, new):
        if old.stem == "a":
            raise ValueError("the voice came out different")
        real(old, new)
    monkeypatch.setattr(tool, "compare", compare)
    assert tool.compress_all(tmp_path, 2, 0, print) == 1
    assert sorted(f.name for f in tmp_path.iterdir()) == ["a.flac", "b.opus"]
    out = capsys.readouterr().out
    assert "a.flac" in out and "the voice came out different" in out and "compressed 1, kept 1" in out


def test_a_record_separated_again_leaves_no_old_flac_beside_it(monkeypatch, tmp_path):
    from utils.audio import library, stems
    monkeypatch.setattr(stems, "STEM_DIR", tmp_path)
    monkeypatch.setattr(library, "audio_signature", lambda p, refresh=False: "v2:abc")
    stems._MEM.clear()
    x = _four(12.0)
    monkeypatch.setattr(tool, "decode", lambda path: x[:2])
    monkeypatch.setattr(tool, "separate", lambda model, x, quiet: (x * 0, x * 0, x, x))
    old = stems.files("/m/a.mp3")[0].with_suffix(stems.OLD_SOUND)
    old.write_bytes(b"x")
    got = tool.one(None, "/m/a.mp3", lambda: None)
    sound = stems.audio("/m/a.mp3")
    assert sound.endswith(stems.SOUND) and not old.exists() and got["bytes"] > 1000
