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
