#!/usr/bin/env python3
"""The one program the farm's key can start on a node: draws one frame of a loop.

Runs on a Raspberry Pi, installed as /usr/local/bin/farm-run by `setup_node.sh`,
with the standard library and Debian's flam3. sshd starts it whatever the other
side asked for (ForceCommand). One JSON request on stdin, one JSON answer:

    {"do": "hello"}                                  the renderer's version, the cores
    {"do": "frame", "time": 12, "flames": "<flame …"}   that frame, as a PNG in base64

`flames` is the piece of the sequence around that frame, two to four of its
steps. Nothing in a request becomes a path, an option or a command. It runs at
the lowest priority, so anything else the node does comes first.

Every request goes to the system journal (`journalctl -t kaia-farm`).
"""
import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAX_REQUEST = 1024 * 1024
MAX_SIDE = 1920
FRAME_SECONDS = 600
WHERE = f"/usr/bin:/usr/local/bin:{Path.home() / '.local' / 'bin'}"


class Refused(Exception):
    """Why there is no frame."""


def _program() -> str:
    found = shutil.which("flam3-animate", path=WHERE)
    if not found:
        raise Refused("flam3 isn't installed here")
    return found


def hello() -> dict:
    said = subprocess.run([_program(), "--version"], capture_output=True, text=True, timeout=20, check=False)
    version = re.search(r"\d+\.\d+(?:\.\d+)?", said.stdout + said.stderr)
    return {"ok": True, "version": version.group(0) if version else "?", "cores": os.cpu_count() or 1}


def frame(request: dict) -> dict:
    when, flames = request.get("time"), request.get("flames")
    if not isinstance(when, int) or isinstance(when, bool) or not 0 <= when < 100_000:
        raise Refused("no such frame")
    if not isinstance(flames, str) or "<!" in flames or not 2 <= flames.count("<flame ") <= 4:
        raise Refused("that isn't a piece of a sequence")
    if f'time="{when}"' not in flames:
        raise Refused("the piece doesn't hold that frame")
    sizes = re.findall(r'\bsize="(\d+) (\d+)"', flames)
    if not sizes or any(not 0 < int(side) <= MAX_SIDE for size in sizes for side in size):
        raise Refused(f"a frame is at most {MAX_SIDE} pixels a side")
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        piece = Path(tmp) / "piece.flam3"
        piece.write_text(f"<seq>\n{flames}\n</seq>\n", encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin", "in": str(piece), "prefix": f"{tmp}/f", "format": "png", "verbose": "0",
               "begin": str(when), "end": str(when), "nthreads": str(os.cpu_count() or 1)}
        proc = subprocess.Popen([_program()], env=env, cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True, start_new_session=True,
                                preexec_fn=lambda: os.nice(19))
        try:
            _, said = proc.communicate(timeout=FRAME_SECONDS)
        except subprocess.TimeoutExpired as e:
            raise Refused(f"the frame took longer than {FRAME_SECONDS} seconds") from e
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
        drawn = Path(tmp) / f"f{when:05d}.png"
        if proc.returncode or not drawn.is_file():
            raise Refused(f"flam3 drew nothing: {said.strip()[-200:]}")
        png = base64.b64encode(drawn.read_bytes()).decode("ascii")
    return {"ok": True, "png": png, "seconds": round(time.monotonic() - started, 2)}


def answer(raw: str) -> dict:
    """What a raw request gives; every refusal is an answer."""
    try:
        request = json.loads(raw) if len(raw) <= MAX_REQUEST else None
    except ValueError:
        request = None
    if not isinstance(request, dict):
        return {"ok": False, "why": "the request wasn't readable"}
    try:
        if request.get("do") == "hello":
            return hello()
        if request.get("do") == "frame":
            return frame(request)
        return {"ok": False, "why": "that isn't something a node does"}
    except Refused as e:
        return {"ok": False, "why": str(e)}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "why": f"it didn't work: {type(e).__name__}"}


def main() -> int:
    import syslog
    given = answer(sys.stdin.read(MAX_REQUEST + 1))
    syslog.openlog("kaia-farm")
    syslog.syslog(syslog.LOG_INFO, f"drew a frame in {given['seconds']} s" if "seconds" in given else json.dumps(given)[:300])
    print(json.dumps(given))
    return 0


if __name__ == "__main__":
    sys.exit(main())
