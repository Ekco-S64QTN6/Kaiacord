#!/usr/bin/env python3
"""Carry what was measured of the records over to where their files are now.

The catalog, the pair graph, the sets, their planned blends and four kinds of
cache all know a record by its path. Move or rename the files and it all reads
as an empty library, though not a note of the music changed. Every measurement
also holds the identity of the audio it was made from
(`utils/audio/audio_identity.py`), so this finds each file again by its sound:

  dj_catalog.json    a row whose file is gone gets the file with its audio,
                     else the only file of its name; a row with neither stays
  graph.json         records, pairs, sets and set plans
  set_scripts.json   the blends planned ahead
  ticks/, env*/, maps/   renamed

    venv/bin/python3 tools/maintenance/relocate_records.py               # what would move
    venv/bin/python3 tools/maintenance/relocate_records.py --apply
    venv/bin/python3 tools/maintenance/relocate_records.py --from DIR --apply

`--from` also brings in what another `memory/records/` holds of these files
(measured by another checkout or a copy), the separated voices included; what is
already here stays. The library is the folder the catalog is in, with everything
under it (`--library` names another).

Refuses while a graph build holds `graph.lock` or a set is playing. Running it
again changes nothing. Music files are only read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

AUDIO = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aac"}


def digest(path: str, length: int) -> str:
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:length]


def scan(library: Path) -> dict:
    """{path: identity} of every audio file under `library`; hidden folders and
    links are passed over."""
    from utils.audio.audio_identity import audio_signature
    paths = []
    for folder, below, names in os.walk(library):
        below[:] = [d for d in below if not d.startswith(".")]
        paths += [os.path.join(folder, n) for n in names
                  if os.path.splitext(n)[1].lower() in AUDIO and not os.path.islink(os.path.join(folder, n))]
    with ThreadPoolExecutor(4) as pool:
        return {p: s for p, s in zip(paths, pool.map(audio_signature, paths)) if s}


def moves(rows: list, known: dict, here: dict) -> dict:
    """{old path: new path} for each record of the catalog or the graph whose
    file is gone. `known`: old path → identity; `here`: `scan`."""
    by_audio, by_name = defaultdict(list), defaultdict(list)
    for p, s in here.items():
        by_audio[s].append(p)
        by_name[os.path.basename(p)].append(p)
    old = [p for p in dict.fromkeys([r.get("filepath") for r in rows] + list(known)) if p and not os.path.isfile(p)]
    kept = {r.get("filepath") for r in rows} | set(known)
    # A name says which record a file was only while one record of that name is gone.
    lost = Counter(os.path.basename(p) for p in old if not known.get(p))
    out: dict = {}
    for p in sorted(old, key=lambda p: not known.get(p)):          # what is known by its audio first
        name = os.path.basename(p)
        found = by_audio.get(known.get(p) or "", [])
        # Two files of one audio: the one of its name, and never one already spoken for.
        found = sorted((f for f in found if f not in kept and f not in out.values()),
                       key=lambda f: (os.path.basename(f) != name, f))
        if not found and not known.get(p) and lost[name] == 1 and len(by_name.get(name, [])) == 1:
            found = [f for f in by_name[name] if f not in kept and f not in out.values()]
        if found:
            out[p] = found[0]
    return out


def rekey_graph(g: dict, moved: dict) -> None:
    at = lambda p: moved.get(p, p)
    g["records"] = {at(p): e for p, e in g.get("records", {}).items()}
    g["edges"] = {at(a): {at(b): e for b, e in nb.items()} for a, nb in g.get("edges", {}).items()}
    g["checked"] = {at(a): sorted(at(b) for b in done) for a, done in g.get("checked", {}).items()}
    g["sets"] = [[at(p) for p in st] for st in g.get("sets", [])]
    for plan in g.get("set_plans", []):
        for step in plan.get("transitions", []):
            step["from"], step["to"] = at(step["from"]), at(step["to"])


def rekey_scripts(s: dict, moved: dict) -> None:
    at = lambda p: moved.get(p, p)
    s["pairs"] = {at(a): {at(b): e for b, e in nb.items()} for a, nb in s.get("pairs", {}).items()}


def _identity_of(cache: Path) -> Optional[str]:
    """The audio a cache file was made from, as it says itself."""
    import numpy as np
    try:
        if cache.suffix == ".json":
            return json.loads(cache.read_text(encoding="utf-8")).get("audio_signature")
        with np.load(cache) as z:
            return str(z["signature"].item())
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def folders() -> dict:
    """{folder of `memory/records`: (where it is, length of the name, its ending)}."""
    from utils.audio import beatgrid, mixcheck, songmap
    out = {"ticks": (Path(beatgrid.TICKS_DIR), 16, ".json"),
           Path(songmap.MAP_DIR).name: (Path(songmap.MAP_DIR), 20, f".v{songmap.VERSION}.npz")}
    for band in ("kick", "hits", "attack", "boom"):
        p = mixcheck._cache_path("", band)
        out[{"kick": mixcheck.ENV_DIR, "hits": mixcheck.HITS_DIR, "attack": mixcheck.ATTACK_DIR,
             "boom": mixcheck.BOOM_DIR}[band].name] = (p.parent, 20, p.name[20:])
    return out


def _place(src: Path, dest: Path) -> None:
    """`src` under a second name: a link where the disk allows one, whole or not
    at all where it has to be copied."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except FileExistsError:
        return
    except OSError:
        tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)


def carry_caches(here: dict, sources: list, bpms: dict, apply: bool) -> Counter:
    """Give each file under the library the caches made from its audio: this
    checkout's own (renamed: the old name goes) and, after them, those of
    `sources`. Ticks are carried only at the tempo the catalog has, as they are
    read against it."""
    by_audio = defaultdict(list)
    for p, s in here.items():
        by_audio[s].append(p)
    counts: Counter = Counter()
    for name, (folder, length, ending) in folders().items():
        ours = {digest(p, length) + ending for p in here}
        placed = set()                      # so that a dry run counts a place once
        for source in [folder] + [Path(s) / name for s in sources]:
            if not source.is_dir() or (source != folder and source.resolve() == folder.resolve()):
                continue
            for cache in sorted(source.glob("*" + ending)):
                if cache.name.startswith(".") or (source == folder and cache.name in ours):
                    continue
                identity = _identity_of(cache)
                wanted = by_audio.get(identity or "", [])
                if ending == ".json" and wanted:
                    target = json.loads(cache.read_text(encoding="utf-8")).get("target_bpm")
                    wanted = [p for p in wanted if bpms.get(p) is None or target == round(float(bpms[p]), 3)]
                carried = False
                for p in wanted:
                    dest = folder / (digest(p, length) + ending)
                    if dest in placed or (dest.exists() and _identity_of(dest) == identity):
                        carried = True
                        continue
                    if apply:
                        dest.unlink(missing_ok=True)
                        _place(cache, dest)
                    placed.add(dest)
                    counts[name] += 1
                    carried = True
                if carried and source == folder and apply:
                    cache.unlink()
    from utils.audio import stems
    for source in sources:
        for npz in sorted((Path(source) / Path(stems.STEM_DIR).name).glob("*.npz")):
            identity = "v2:" + npz.stem
            sound = next((f for f in (npz.with_suffix(stems.SOUND), npz.with_suffix(stems.OLD_SOUND)) if f.is_file()), None)
            if identity not in by_audio or sound is None or stems._held(identity):
                continue
            to_sound, to_npz = stems._files(identity)
            if apply:
                to_sound.unlink(missing_ok=True)
                to_npz.unlink(missing_ok=True)
                _place(sound, to_sound.with_suffix(sound.suffix))
                _place(npz, to_npz)             # last: it says the audio is there
            counts["stems"] += 1
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the changes (default: report only)")
    ap.add_argument("--catalog", help="dj_catalog.json (default: music.library_catalog)")
    ap.add_argument("--library", type=Path, help="the folder the music is in (default: the catalog's)")
    ap.add_argument("--from", dest="sources", action="append", default=[], metavar="DIR",
                    help="another memory/records to bring measurements in from")
    args = ap.parse_args(argv)
    for source in args.sources:
        if not Path(source).expanduser().is_dir():
            print(f"no such folder: {source}", file=sys.stderr)
            return 2
    sources = [Path(s).expanduser() for s in args.sources]

    from utils.audio import set_script, setlist
    from utils.core.atomic_write import write_atomic
    catalog = args.catalog
    if not catalog:
        from utils.infrastructure.system.yaml_config import config
        catalog = config.get("music.library_catalog", "") or ""
    catalog_path = Path(catalog).expanduser()
    try:
        rows = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"the catalog could not be read: {e}", file=sys.stderr)
        return 2
    library = (args.library or catalog_path.parent).expanduser()

    from tools.maintenance.record_stems import set_playing
    if args.apply and set_playing():
        print("REFUSED: a set is playing; try again when it ends.", file=sys.stderr)
        return 2
    lock = setlist._take_lock()
    if lock is None:
        print("REFUSED: a records graph build is running (graph.lock); try again when it ends.", file=sys.stderr)
        return 2
    try:
        here = scan(library)
        if not here:
            print(f"no music under {library}", file=sys.stderr)
            return 2
        g, scripts = setlist.load(), set_script.load()
        known = {p: e.get("sig") for p, e in g.get("records", {}).items()}
        moved = moves(rows, known, here)
        gone = [r["filepath"] for r in rows if r.get("filepath") and not os.path.isfile(r["filepath"])
                and r["filepath"] not in moved]
        for r in rows:
            if r.get("filepath") in moved:
                r["filepath"] = moved[r["filepath"]]
                r["filename"] = os.path.basename(r["filepath"])
        bpms = {r["filepath"]: r.get("bpm") for r in rows if r.get("filepath")}
        verb = "carried" if args.apply else "would carry"
        if args.apply and moved:
            rekey_graph(g, moved)
            rekey_scripts(scripts, moved)
            with setlist._lock:
                setlist.save(g)
            set_script.save(scripts)
            write_atomic(catalog_path, json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
        counts = carry_caches(here, sources, bpms, args.apply)
    finally:
        lock.close()
    print(f"{len(here)} files under {library}; {len(rows)} in the catalog, {len(gone)} of them with no file")
    print(f"{verb} {len(moved)} moved records, and measurements: "
          + (", ".join(f"{k} {n}" for k, n in sorted(counts.items())) or "none"))
    if not args.apply and (moved or counts):
        print("(nothing written: --apply)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
