#!/usr/bin/env python3
"""One long, fine loop of a sheep, drawn by the Pis alone while everybody does something else.

    venv/bin/python3 tools/farm/long_loop.py kaia.2

The desktop only hands out the frames and puts the film together at the end. Stop it
whenever you like: started again, it goes on where it was. The film lands in ~/Videos/Kaia Videos.
"""
import argparse
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path.home()
ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("KAIACORD_LOG_FILE", str(HOME / ".cache" / "long-loop.log"))
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
from utils.core import kaia_farm as farm, kaia_flock as flock, kaia_sheep as ks  # noqa: E402

A_FRAME_S = 640             # the board itself gives up at 600
TRIES = 45                  # in a row, a minute apart, before a board is left out: time to move a cable


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sheep")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--frames", type=int, default=360)
    ap.add_argument("--quality", type=float, default=300)
    a = ap.parse_args()
    found = [p for p in (flock.FLOCK / f"{a.sheep}.flam3", ks.FLOCK_DIR / f"{a.sheep}.flam3") if p.exists()]
    if not found:
        print(f"no sheep called {a.sheep}")
        return 1
    work = HOME / ".cache" / "long-loop" / f"{a.sheep}-{a.width}-{a.frames}-{a.quality:g}"
    work.mkdir(parents=True, exist_ok=True)
    sequence = work / "sequence.flam3"
    if not sequence.exists():
        one = work / "one.flam3"
        one.write_text(ks.resize(found[0].read_text(), a.width, quality=a.quality, supersample=2, temporal_samples=1))
        made = ks._run("flam3-genome", {"sequence": one, "nframes": a.frames, "loops": 1}, timeout=300).stdout
        sequence.with_suffix(".new").write_text(re.sub(r'temporal_samples="[\d.]+"', 'temporal_samples="1"', made))
        sequence.with_suffix(".new").replace(sequence)
    flames = re.findall(r"<flame\b.*?</flame>", sequence.read_text(), re.S)
    left = [n for n in range(a.frames) if not (work / f"f{n:05d}.png").exists()]
    lock, began, drawn = threading.Lock(), time.monotonic(), {}
    print(f"{a.sheep}: {len(left)} of {a.frames} frames to draw on {len(farm.hosts())} boards", flush=True)

    def draw(host: str) -> None:
        node, wrong = farm.Node(host), 0
        while wrong < TRIES:
            with lock:
                if not left:
                    return
                n = left.pop(0)
            try:
                png = node.frame(flames, n, A_FRAME_S)
            except Exception as e:                      # its frame goes back on the pile
                wrong += 1
                with lock:
                    left.insert(0, n)
                print(f"{time.strftime('%H:%M')} {host}: {e}", flush=True)
                time.sleep(60)
                continue
            wrong = 0
            part = work / f"f{n:05d}.part"
            part.write_bytes(png)
            part.replace(work / f"f{n:05d}.png")
            with lock:
                drawn[host] = drawn.get(host, 0) + 1
                done = sum(drawn.values())
                if done % 10 == 0:
                    each = (time.monotonic() - began) / done
                    print(f"{time.strftime('%H:%M')} {done} drawn, {each:.0f} s each, about {each * len(left) / 3600:.1f} h to go", flush=True)
        print(f"{host}: left out after {TRIES} failures in a row", flush=True)

    boards = [threading.Thread(target=draw, args=(h,), name=h) for h in farm.hosts()]
    for b in boards:
        b.start()
    for b in boards:
        b.join()
    missing = [n for n in range(a.frames) if not (work / f"f{n:05d}.png").exists()]
    if missing:
        print(f"{len(missing)} frames are missing; start it again to go on")
        return 1
    film = HOME / "Videos" / "Kaia Videos" / f"Kaia's sheep {a.sheep} (drawn by the Pis).mp4"
    film.parent.mkdir(parents=True, exist_ok=True)
    made = subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "24", "-i", str(work / "f%05d.png"), "-c:v", "libx264",
                           "-preset", "slow", "-pix_fmt", "yuv420p", "-crf", "16", "-movflags", "+faststart", str(film)], check=False)
    if made.returncode or not film.exists():
        print("the film could not be put together; the frames are still in", work)
        return 1
    print(f"done in {(time.monotonic() - began) / 3600:.1f} h: {film}; drawn by {drawn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
