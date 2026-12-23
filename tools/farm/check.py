#!/usr/bin/env python3
"""Check the sheep farm's nodes from the desktop: do they answer, do they draw the
same picture, and how long does a frame take them?

    venv/bin/python3 tools/farm/check.py                       # the nodes in art.farm.hosts
    venv/bin/python3 tools/farm/check.py 10.0.0.11 10.0.0.12   # these, before they are in the config

One frame of a real sheep, at the size and quality of a loop, is drawn here twice
and once by each node. Two drawings of a frame always differ by some grain, so a
node passes when it is no further from ours than ours are from each other, with a
little to spare. Exits 1 when a node fails.
"""
import argparse
import io
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

#: How much further from our frame a node's may be than a second one of ours.
SPARE = 1.25
FRAME = 10
WAIT_S = 600


def apart(a, b) -> float:
    """The mean difference of two pictures, of 255."""
    from PIL import ImageChops, ImageStat
    return sum(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean) / 3


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("hosts", nargs="*", help="addresses (default: art.farm.hosts)")
    names = ap.parse_args().hosts
    from PIL import Image

    from utils.core import kaia_farm as farm, kaia_sheep as ks
    names = names or farm.hosts()
    if not names:
        print("no nodes: give an address, or set art.farm.hosts")
        return 1
    sheep = sorted(ks.flock())
    if not sheep:
        print("the flock is empty: run tools/maintenance/fetch_art_flock.py first")
        return 1
    frames = int(ks._cfg("loop_frames", 96))
    genome = ks.resize((ks.FLOCK_DIR / f"{sheep[0]}.flam3").read_text(), int(ks._cfg("loop_width", 640)),
                       quality=float(ks._cfg("loop_quality", 120)), supersample=2, temporal_samples=1)
    with tempfile.TemporaryDirectory() as tmp:
        one = Path(tmp) / "one.flam3"
        one.write_text(genome)
        made = ks._run("flam3-genome", {"sequence": one, "nframes": frames, "loops": 1}, timeout=60).stdout
        sequence = Path(tmp) / "seq.flam3"
        sequence.write_text(re.sub(r'temporal_samples="[\d.]+"', 'temporal_samples="1"', made))
        flames = re.findall(r"<flame\b.*?</flame>", sequence.read_text(), re.S)
        ours, began = [], time.monotonic()
        for seed in ("one", "two"):
            ks._run("flam3-animate", {"in": sequence, "prefix": f"{tmp}/{seed}", "format": "png", "verbose": 0,
                                      "nthreads": ks._threads(), "begin": FRAME, "end": FRAME, "isaac_seed": seed}, timeout=120)
            with Image.open(f"{tmp}/{seed}{FRAME:05d}.png") as image:
                ours.append(image.convert("RGB"))
        here = (time.monotonic() - began) / 2
    grain = apart(*ours)
    print(f"here: a frame in {here:.1f} s; two of ours differ by {grain:.2f} of 255")

    took, bad = {}, []

    def ask(name: str) -> None:
        node = farm.Node(name)
        try:
            hello = node.ask({"do": "hello"}, farm.HELLO_S)
            began = time.monotonic()
            png = node.frame(flames, FRAME, WAIT_S)
            seconds = time.monotonic() - began
            off = apart(ours[0], Image.open(io.BytesIO(png)))
        except farm.FarmError as e:
            bad.append(name)
            print(f"{name}: {e}")
            return
        same = off <= grain * SPARE
        print(f"{name}: flam3 {hello.get('version')}, {hello.get('cores')} cores, a frame in {seconds:.1f} s, "
              f"differs by {off:.2f}: {'the same picture' if same else 'NOT the same picture'}")
        if same:
            took[name] = seconds
        else:
            bad.append(name)

    threads = [threading.Thread(target=ask, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if took:
        nodes = sum(1 / s for s in took.values())
        print(f"a loop of {frames} frames: here alone about {frames * here:.0f} s, with the farm {frames / (nodes + 1 / here):.0f} s, "
              f"the farm alone {frames / nodes / 60:.1f} min")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
