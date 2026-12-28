"""The sheep farm: frames of a loop drawn by several machines at once.

Electric Sheep was many computers each drawing a few frames of a shared dream.
A loop or a morph is a sequence of independent frames, so it splits the same way:

    this machine    hands out one frame at a time and draws too, from the other end
    a node          `tools/farm/farm_run.py` is all the farm's key can start: the
                    piece of the sequence around a frame goes in, a PNG comes back

A frame drawn from its own piece is the frame the whole sequence gives, to the
pixel but for flam3's random grain. The nodes are far slower than this machine,
so nothing waits for them: when no frame is left to hand out, the ones still out
are drawn here as well, and whichever arrives first is used. A node that fails
is left out for the rest of that piece, and its frame is drawn here.

Off while `art.farm.hosts` is empty. Setting a node up, and checking that it
draws what this machine draws: tools/farm/README.md.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional

from utils.infrastructure.logging.kaia_logger import log_info, log_warning
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

HERE = "here"
#: Frames this machine draws in one go; each go reads the whole sequence again.
CHUNK = 4
HELLO_S = 20.0
#: For the nodes' connections to end once every frame is in.
CLOSE_S = 5.0


class FarmError(Exception):
    """A node gave no frame, or not one that can be used."""


def _setting(key: str, default=None):
    from utils.infrastructure.system.yaml_config import config
    return config.get(f"art.farm.{key}", default)


def hosts() -> list:
    """The nodes' addresses; none while the farm is off."""
    given = _setting("hosts", []) or []
    return [str(h) for h in (given if isinstance(given, list) else [given]) if h]


def _command(host: str) -> list:
    from utils.core.kaia_lab import LabError, ssh_command
    known = Path(telemetry_path("memory/art/farm_known_hosts"))
    known.parent.mkdir(parents=True, exist_ok=True)
    try:
        return ssh_command(host, str(_setting("user") or "farm"), str(_setting("key") or "~/.ssh/kaia_farm"),
                           str(known.resolve()))
    except LabError as e:
        raise FarmError(f"{host!r} isn't an address, or art.farm.user isn't a name") from e


class Node:
    """One machine of the farm: a connection for each request, which `stop` ends."""

    def __init__(self, host: str):
        self.host = host
        self._proc: Optional[subprocess.Popen] = None
        self._stopped = False
        self._lock = threading.Lock()

    def ask(self, request: dict, timeout: float) -> dict:
        """Its answer. Raises FarmError. Blocking; the child is reaped before this ends."""
        with self._lock:
            if self._stopped:
                raise FarmError("stopped")
            try:
                proc = self._proc = subprocess.Popen(_command(self.host), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                     stderr=subprocess.PIPE, start_new_session=True)
            except OSError as e:
                raise FarmError(f"ssh didn't start: {e.strerror}") from e
        try:
            out, err = proc.communicate(json.dumps(request).encode(), timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise FarmError(f"no answer in {timeout:.0f} s") from e
        finally:
            if proc.poll() is None:
                self._kill(proc)
                proc.communicate()
        if proc.returncode:
            said = err.decode("utf-8", "replace").strip().splitlines()
            raise FarmError(said[-1][:200] if said else f"the connection ended with {proc.returncode}")
        try:
            given = json.loads(out)
        except ValueError as e:
            raise FarmError("the answer wasn't readable") from e
        if not isinstance(given, dict) or not given.get("ok"):
            raise FarmError(str(given.get("why") if isinstance(given, dict) else "")[:200] or "it refused")
        return given

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def frame(self, flames: list, number: int, timeout: float) -> bytes:
        """Frame `number` as a PNG of the right size. Raises FarmError."""
        from PIL import Image
        piece = flames[max(0, number - 1):number + 3]
        given = self.ask({"do": "frame", "time": number, "flames": "\n".join(piece)}, timeout)
        size = re.search(r'\bsize="(\d+) (\d+)"', piece[0])
        try:
            png = base64.b64decode(given.get("png") or "", validate=True)
            with Image.open(io.BytesIO(png)) as image:
                image.load()
                if size is None or image.size != (int(size.group(1)), int(size.group(2))):
                    raise FarmError(f"it drew {image.size[0]}x{image.size[1]}")
        except (ValueError, OSError) as e:
            raise FarmError("what it sent isn't a picture") from e
        return png

    def stop(self) -> None:
        with self._lock:
            self._stopped, proc = True, self._proc
        if proc is not None and proc.poll() is None:
            self._kill(proc)


def draw(sequence: str, count: int, prefix: str, here: Callable[[int, int], None], names: list,
         timeout: float) -> dict:
    """Frames 0 to `count` - 1 of `sequence` as <prefix>00000.png and on, drawn by the
    nodes `names` and by `here(first, last)`, which draws a stretch on this machine.
    Returns how many each drew. What `here` raises is passed on, the nodes stopped."""
    flames = re.findall(r"<flame\b.*?</flame>", sequence, re.S)
    if len(flames) < count:
        raise ValueError(f"{count} frames asked of a sequence of {len(flames)}")
    until = time.monotonic() + timeout
    lock = threading.Lock()
    left, out, drawn = deque(range(count)), {}, {}
    nodes = [Node(name) for name in names]

    def work(node: Node) -> None:
        while True:
            with lock:
                if not left:
                    return
                number = left.pop()
                out[number] = node.host
            try:
                png = node.frame(flames, number, max(1.0, until - time.monotonic()))
            except Exception as e:                         # whatever went wrong there, its frame is drawn here
                with lock:
                    if out.pop(number, None):              # else it is being drawn here already
                        left.append(number)
                if not node._stopped:
                    log_warning(f"[farm] {node.host} left out of this piece: {e}")
                return
            with lock:
                if out.get(number) != node.host:           # it is being drawn here now: one writer for a frame
                    continue
                out.pop(number)
                path = Path(f"{prefix}{number:05d}.png")
                part = path.with_suffix(".part")
                part.write_bytes(png)
                part.replace(path)
                drawn[number] = node.host

    threads = [threading.Thread(target=work, args=(n,), daemon=True, name=f"farm-{n.host}") for n in nodes]
    for t in threads:
        t.start()
    try:
        while True:
            with lock:
                stretch: list = []
                while left and len(stretch) < CHUNK and (not stretch or left[0] == stretch[-1] + 1):
                    stretch.append(left.popleft())
                if not stretch and out:
                    stretch = [min(out)]                   # nothing left to hand out: draw what is still out, too
                    out.pop(stretch[0])
                if not stretch:
                    break
            here(stretch[0], stretch[-1])
            with lock:
                for number in stretch:
                    drawn.setdefault(number, HERE)
    finally:
        for n in nodes:
            n.stop()
        closed = time.monotonic() + CLOSE_S
        for t in threads:
            t.join(max(0.0, closed - time.monotonic()))
    missing = [n for n in range(count) if not Path(f"{prefix}{n:05d}.png").exists()]
    if missing:
        raise RuntimeError(f"{len(missing)} of {count} frames weren't drawn")
    by: dict = {HERE: 0, **{name: 0 for name in names}}
    for who in drawn.values():
        by[who] += 1
    log_info("[farm] " + ", ".join(f"{who} drew {n}" for who, n in by.items()) + f" of {count} frames")
    return by
