"""The sheep farm: every frame is drawn once and in its place, whatever a node
does, and a frame a node draws is the one this machine draws."""
import base64
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from utils.core import kaia_farm as farm

ROOT = Path(__file__).resolve().parents[3]
NODE = ROOT / "tools" / "farm" / "farm_run.py"


def _node_program():
    spec = importlib.util.spec_from_file_location("farm_run", NODE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


farm_run = _node_program()


def _png(shade, size=(64, 48)):
    out = io.BytesIO()
    Image.new("RGB", size, (shade, 0, 0)).save(out, "PNG")
    return out.getvalue()


def _sequence(count):
    return "<seq>" + "".join(f'<flame time="{n}" size="64 48"><xform/></flame>' for n in range(count + 1)) + "</seq>"


def _run(tmp_path, monkeypatch, answers, count=20, slow_here=0.0):
    """Draw with fake nodes; `answers[name](number)` gives a node's reply. Frames drawn
    here are grey 1, a node's are its number + 100. Returns (who drew how many, shades)."""
    def ask(self, request, timeout):
        assert f'time="{request["time"]}"' in request["flames"]
        return answers[self.host](request["time"])
    monkeypatch.setattr(farm.Node, "ask", ask)

    def here(first, last):
        time.sleep(slow_here)
        for n in range(first, last + 1):
            Path(f"{tmp_path}/f{n:05d}.png").write_bytes(_png(1))
    by = farm.draw(_sequence(count), count, f"{tmp_path}/f", here, list(answers), 20)
    files = sorted(tmp_path.glob("f*"))
    assert [f.name for f in files] == [f"f{n:05d}.png" for n in range(count)]
    return by, [Image.open(f).getpixel((0, 0))[0] for f in files]


def _good(number):
    return {"ok": True, "png": base64.b64encode(_png(number + 100)).decode()}


def test_nodes_and_this_machine_share_the_frames(tmp_path, monkeypatch):
    by, shades = _run(tmp_path, monkeypatch, {"n1": _good, "n2": _good}, slow_here=0.05)
    assert sum(by.values()) == 20 and by["here"] and by["n1"] + by["n2"]
    assert all(shade in (1, n + 100) for n, shade in enumerate(shades))         # each in its own place


def _refuses(number):
    raise farm.FarmError("no route to host")


@pytest.mark.parametrize("bad", [
    _refuses,
    lambda n: {"ok": True, "png": "not a picture"},
    lambda n: {"ok": True, "png": base64.b64encode(_png(9, (32, 32))).decode()},
    lambda n: {"ok": True},
])
def test_what_a_failing_node_owed_is_drawn_here(tmp_path, monkeypatch, bad):
    by, shades = _run(tmp_path, monkeypatch, {"n1": bad}, slow_here=0.02)
    assert by == {"here": 20, "n1": 0} and set(shades) == {1}


def test_a_node_that_hangs_holds_nothing_up(tmp_path, monkeypatch):
    held = threading.Event()

    def hang(number):
        held.wait(10)
        raise farm.FarmError("stopped")
    monkeypatch.setattr(farm.Node, "stop", lambda self: held.set())
    started = time.monotonic()
    by, _ = _run(tmp_path, monkeypatch, {"n1": hang})
    assert by == {"here": 20, "n1": 0} and time.monotonic() - started < 5


def test_a_frame_being_drawn_here_is_not_written_by_the_node_as_well(tmp_path, monkeypatch):
    """The last frame out was taken back and drawn here while the node finished it: two writers, one file."""
    import threading
    here_now, late = threading.Event(), threading.Event()
    path = Path(f"{tmp_path}/f00001.png")

    def ask(self, request, timeout):
        assert here_now.wait(5)
        return _good(1)
    monkeypatch.setattr(farm.Node, "ask", ask)

    def here(first, last):
        if first == 0:                                  # the node has the other one, and is slow with it
            path.with_name("f00000.png").write_bytes(_png(1))
            return
        here_now.set()
        late.wait(0.5)                                  # its answer comes while this one is being drawn
        assert not path.exists()
        path.write_bytes(_png(1))
    real = farm.threading.Thread.start

    def start(self):
        real(self)
        time.sleep(0.1)                                 # it takes the last frame before this machine looks
    monkeypatch.setattr(farm.threading.Thread, "start", start)
    by = farm.draw(_sequence(2), 2, f"{tmp_path}/f", here, ["pi"], 20)
    assert by == {farm.HERE: 2, "pi": 0} and Image.open(path).getpixel((0, 0))[0] == 1


def test_a_frame_given_back_does_not_stretch_the_next_piece(tmp_path, monkeypatch):
    """Frames handed to this machine are a run: one given back late, from the far
    end, is drawn by itself and not with everything between."""
    stretches = []

    def ask(self, request, timeout):
        raise farm.FarmError("gone")
    monkeypatch.setattr(farm.Node, "ask", ask)

    def here(first, last):
        stretches.append((first, last))
        time.sleep(0.02)
        for n in range(first, last + 1):
            Path(f"{tmp_path}/f{n:05d}.png").write_bytes(_png(1))
    farm.draw(_sequence(10), 10, f"{tmp_path}/f", here, ["n1"], 20)
    assert all(last - first < farm.CHUNK for first, last in stretches)


def test_a_failure_here_stops_the_nodes_and_is_passed_on(tmp_path, monkeypatch):
    stopped = []
    monkeypatch.setattr(farm.Node, "ask", lambda self, request, timeout: _good(request["time"]))
    monkeypatch.setattr(farm.Node, "stop", lambda self: stopped.append(self.host))

    def here(first, last):
        raise RuntimeError("flam3 is gone")
    with pytest.raises(RuntimeError, match="flam3 is gone"):
        farm.draw(_sequence(200), 200, f"{tmp_path}/f", here, ["n1"], 20)
    assert stopped == ["n1"]


def test_no_hosts_is_no_farm(monkeypatch):
    for given, want in (([], []), (None, []), ("10.0.0.11", ["10.0.0.11"]), (["a", ""], ["a"])):
        monkeypatch.setattr(farm, "_setting", lambda key, default=None, _g=given: _g)
        assert farm.hosts() == want


def test_an_address_that_is_an_option_is_refused(monkeypatch):
    monkeypatch.setattr(farm, "_setting", lambda key, default=None: default)
    with pytest.raises(farm.FarmError):
        farm._command("-oProxyCommand=touch /tmp/x")


@pytest.mark.parametrize("request_, why", [
    ("not json", "readable"), (json.dumps([1]), "readable"), (json.dumps({"do": "shell"}), "isn't something"),
    (json.dumps({"do": "frame", "time": "../1", "flames": ""}), "no such frame"),
    (json.dumps({"do": "frame", "time": 1, "flames": '<!DOCTYPE x><flame time="1"/><flame />'}), "piece of a sequence"),
    (json.dumps({"do": "frame", "time": 7, "flames": '<flame time="1"/><flame time="2"/>'}), "doesn't hold"),
    (json.dumps({"do": "frame", "time": 1, "flames": '<flame time="1" size="9000 9000"/><flame time="2"/>'}), "pixels"),
    ("x" * (farm_run.MAX_REQUEST + 1), "readable"),
])
def test_a_node_does_nothing_else(request_, why):
    given = farm_run.answer(request_)
    assert given["ok"] is False and why in given["why"]


def _genome():
    return ('<flame name="t" time="0" size="160 120" center="0 0" scale="40" quality="5" supersample="1" '
            'temporal_samples="1" background="0 0 0"><xform weight="1" color="0" linear="1" coefs="0.5 0 0 0.5 0 0.5"/>'
            '<xform weight="1" color="0.5" spherical="1" coefs="0.5 0.2 -0.2 0.5 0.5 0"/>'
            '<xform weight="1" color="1" swirl="1" coefs="0.5 0 0 0.5 -0.5 0"/>'
            + "".join(f'<color index="{i}" rgb="{i} {255 - i} 128"/>' for i in range(256)) + "</flame>")


@pytest.mark.skipif(not (shutil.which("flam3-animate", path=farm_run.WHERE)), reason="flam3 isn't installed")
def test_a_loop_drawn_with_real_nodes_is_whole(tmp_path, monkeypatch):
    """The node's own program, as sshd would start it, beside this machine."""
    from utils.core import kaia_sheep as ks
    monkeypatch.setattr(farm, "_command", lambda host: [sys.executable, str(NODE)])
    monkeypatch.setattr(farm, "hosts", lambda: ["n1", "n2"])
    info = ks.render_loop(_genome(), tmp_path / "loop.mp4", width=160, frames=24, quality=5)
    assert info["bytes"] > 1000 and sum(info["drawn_by"].values()) == 24
    assert farm.Node("n1").ask({"do": "hello"}, 20)["version"].startswith("3.")


@pytest.mark.skipif(not (shutil.which("flam3-animate", path=farm_run.WHERE)), reason="flam3 isn't installed")
@pytest.mark.parametrize("spoilt", [False, True])
def test_the_check_tells_a_good_node_from_one_that_draws_something_else(monkeypatch, capsys, tmp_path, spoilt):
    from utils.core import kaia_sheep as ks
    spec = importlib.util.spec_from_file_location("farm_check", ROOT / "tools" / "farm" / "check.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    (tmp_path / "one.flam3").write_text(_genome())
    monkeypatch.setattr(ks, "FLOCK_DIR", tmp_path)
    monkeypatch.setattr(ks, "flock", lambda: {"one": {}})
    monkeypatch.setattr(ks, "_cfg", lambda key, default: {"loop_width": 160, "loop_quality": 20, "loop_frames": 24}.get(key, default))
    monkeypatch.setattr(farm, "_command", lambda host: [sys.executable, str(NODE)])
    if spoilt:
        real = farm.Node.frame
        monkeypatch.setattr(farm.Node, "frame", lambda self, flames, number, timeout: real(
            self, [f.replace('rgb="', 'rgb="25') for f in flames], number, timeout))
    monkeypatch.setattr(sys, "argv", ["check.py", "n1"])
    assert check.main() == (1 if spoilt else 0)
    assert ("NOT the same picture" in capsys.readouterr().out) is spoilt


@pytest.mark.parametrize("args, why", [([], "usage"), (["ssh-rsa AAAA x"], "ed25519"), (['ssh-ed25519 AAAA x" command="sh'], "ed25519"),
                                       (["ssh-ed25519 AAAA kaia-farm"], "desktop, not a Pi")])
def test_the_set_up_script_stops_before_it_changes_anything(tmp_path, args, why):
    """`uname` says this is the desktop, whatever machine the test runs on."""
    named = tmp_path / "uname"
    named.write_text("#!/bin/sh\necho kaia\n")
    named.chmod(0o755)
    done = subprocess.run(["bash", str(ROOT / "tools" / "farm" / "setup_node.sh"), *args], capture_output=True, text=True,
                          timeout=20, env={"PATH": f"{tmp_path}:/usr/bin:/bin"})
    assert done.returncode != 0 and why in done.stderr and not done.stdout
