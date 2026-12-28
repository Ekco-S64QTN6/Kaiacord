#!/usr/bin/env python3
"""Which records lock with which, measured, and the hour-long sets walked through them.

The graph (`memory/records/graph.json`) is extended, never rebuilt: a record
new to the catalog, or whose file changed, costs its own pairs. Run by the bot
in a niced background process when a records set starts and the crate holds
records the graph has not measured; run it by hand after adding music:

    venv/bin/python3 tools/maintenance/records_graph.py                 # what would be measured
    venv/bin/python3 tools/maintenance/records_graph.py --apply         # measure, rebuild the sets
    venv/bin/python3 tools/maintenance/records_graph.py --sets-only --apply
    venv/bin/python3 tools/maintenance/records_graph.py --scripts-only --apply
    venv/bin/python3 tools/maintenance/records_graph.py --md ~/Downloads/kaia_dj_sets.md

Every --apply ends by planning each set's blends ahead of time
(`set_script`): every place each one could go, measured, judged and the best
few rendered through the mixer, the winner kept for the set to replay, at each
of the booth's blend lengths (32, 64, 256; `--mix-beats` plans one). Only pairs
not yet planned on the same files at that length cost anything. A set is walked
only through steps whose planned blend is a good one (`set_script.good`), and
walked again around any its rendering showed was not.

New records need their beats tracked first (`beat_ticks.py`, system Python);
the build tracks any it finds without them. Only one build runs at a time,
across processes; a second exits at once.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

# One thread a worker: the workers are the parallelism, and BLAS's own threads
# on top of them put a load of 50 on twelve cores.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _crate(args):
    from utils.audio import library
    if args.crate:
        rows = json.loads(Path(args.crate).read_text(encoding="utf-8"))
        return [library.Record(**r) for r in rows]
    catalog = args.catalog
    if not catalog:
        from utils.infrastructure.system.yaml_config import config
        catalog = config.get("music.library_catalog", "")
    return library.load(catalog)


def _mix_beats() -> int:
    """The blend length she plays at unless the booth changes it."""
    try:
        from utils.infrastructure.system.yaml_config import config
        return int(config.get("music.records_mix_beats", 64))
    except ImportError:
        return 64


def write_listing(g: dict, crate: list, path: Path, mix_beats: int = 64) -> int:
    """The sets as a Markdown track listing, with each blend as planned at
    `mix_beats`, numbered as `!music records <n>` plays them."""
    from utils.audio import library, set_script, setlist
    live = {r.path: r for r in crate}
    sets = setlist.live_sets(g, crate)
    scripts = set_script.load()
    key_sync = _key_sync()
    lines = ["# Kaia's DJ sets", "",
             f"{len(sets)} sets, every transition measured to lock. Written {time.strftime('%Y-%m-%d %H:%M')}.", ""]
    mixes = library.finished_mixes()
    for i, mix in enumerate(mixes, 1):
        lines += [f"## {i} · {mix.name} · one continuous mix", ""]
    steps = weak = 0
    for i, st in enumerate(sets, len(mixes) + 1):
        d = setlist.describe(g, st, live, scripts=scripts, mix_beats=mix_beats, key_sync=key_sync)
        shifts = set_script.semitone_chain(st, live, key_sync)
        bpm = f"{d['bpm'][0]:.0f}–{d['bpm'][1]:.0f} bpm" if d["bpm"] else ""
        lines += [f"## Set {i} · {d['family']} · {bpm} · about {d['minutes']} min", ""]
        for j, p in enumerate(st, 1):
            r = live[p]
            line = f"{j}. {r.name} — {r.bpm or '?':g} bpm, {r.key or '?'}" if r.bpm else f"{j}. {r.name}"
            e = (set_script.stored_for(scripts, g, st[j - 2], p, mix_beats, shifts[j - 2:j])
                 if j > 1 else None)
            if j > 1:
                steps += 1
                weak += not set_script.good(e)
            if e and e.get("kind") == "blend":
                how = f"{e['beats']}-beat blend" + (f" at its {e['where']}" if e.get("where") else "")
                notes = [n for n in e.get("notes") or () if not n.startswith("swap ")]
                line += f" ({how}{'; ' + '; '.join(notes) if notes else ''})"
            lines.append(line)
        lines.append("")
    if weak:
        lines[2] += f" {weak} of {steps} blends are not planned ahead or were not good once heard."
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(sets)


def _key_sync() -> bool:
    try:
        from utils.infrastructure.system.yaml_config import config
        return bool(config.get("music.records_key_sync", True))
    except ImportError:
        return True


def _walk(g: dict, crate: list, args) -> None:
    """Walk the sets through good blends only, plan and hear every one, and
    walk again around any heard to be no good (`set_script.walk_sets`). The good
    sets already there stay, unless --fresh."""
    from utils.audio import set_script, setlist
    live = {r.path: r for r in crate if r.bpm}
    lengths = (args.mix_beats,) if args.mix_beats else set_script.LENGTHS
    progress = None if args.quiet else (lambda line: print(line, flush=True))
    measured = setlist.ensure_drive(g, live)
    if measured:
        with setlist._lock:
            setlist.save(g)
    if measured and progress:
        progress(f"measured the drive of {measured} records")
    key_sync = _key_sync()
    sets, scripts = set_script.walk_sets(
        g, live, profiles=setlist.build_profiles(live, g), key_sync=key_sync, lengths=lengths,
        mix_beats=args.mix_beats or _mix_beats(), render=not args.no_render, jobs=args.jobs, progress=progress,
        fresh=args.fresh)
    for length in lengths:
        s = set_script.summary(scripts, sets, length, live=live, key_sync=key_sync)
        print(f"{length} beats: {s['stored']} of {s['pairs']} blends planned ahead (median {s['points']} points)")


def _script(g: dict, crate: list, args) -> None:
    """Plan every set's blends ahead of time (`set_script.build`)."""
    from utils.audio import set_script, setlist
    key_sync = _key_sync()
    lengths = (args.mix_beats,) if args.mix_beats else set_script.LENGTHS
    live = {r.path: r for r in crate}
    sets = setlist.live_sets(g, crate)
    progress = None if args.quiet else (lambda line: print(line, flush=True))
    scripts = set_script.build(g, sets, live, lengths, render=not args.no_render, jobs=args.jobs,
                               progress=progress, key_sync=key_sync)
    for length in lengths:
        s = set_script.summary(scripts, sets, length, live=live, key_sync=key_sync)
        print(f"{length} beats: {s['stored']} of {s['pairs']} blends planned ahead (median {s['points']} points)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--catalog", help="dj_catalog.json (default: music.library_catalog)")
    ap.add_argument("--crate", help=argparse.SUPPRESS)       # the bot's crate, as JSON rows
    ap.add_argument("--apply", action="store_true", help="measure and write the graph")
    ap.add_argument("--sets-only", action="store_true", help="rebuild the sets from the graph as it is")
    ap.add_argument("--scripts-only", action="store_true",
                    help="only plan the sets' blends ahead of time, from the graph and sets as they are")
    ap.add_argument("--fresh", action="store_true",
                    help="walk every set again (default: the sets whose blends were all heard to be good stay)")
    ap.add_argument("--no-render", action="store_true",
                    help="judge each blend's places without rendering the best through the mixer")
    ap.add_argument("--mix-beats", type=int, default=None,
                    help="plan the sets' blends at this one length (default: each of 32, 64 and 256)")
    ap.add_argument("--budget-min", type=float, default=None, help="stop measuring after this many minutes")
    ap.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2)),
                    help="processes measuring at once (default: half the cores, at most 6)")
    ap.add_argument("--md", type=Path, help="also write the sets as a Markdown listing here")
    ap.add_argument("--under-music", action="store_true", help="don't wait while a set is playing")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    try:
        os.nice(10)
        os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))      # only what nothing else wants; its decoders too
        if args.quiet:                      # started by the bot: a game or a stream may be running beside it
            mine = sorted(os.sched_getaffinity(0))
            os.sched_setaffinity(0, mine[-max(1, len(mine) // 4):])
    except (OSError, AttributeError):
        pass
    import signal
    # Stopped (by the bot, or by hand): unwind, so the workers are stopped and
    # what was measured is already saved.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    from utils.audio import library, setlist
    crate = _crate(args)
    if not crate:
        print("no records: the catalog is missing or empty", file=sys.stderr)
        return 2
    if args.apply and not setlist.hold_build():
        print("another build is running; nothing done", file=sys.stderr)
        return 3
    if not args.under_music:
        from utils.audio import voice_busy
        setlist.before_piece = voice_busy.hold_for_music
    g = setlist.load()
    walked = False
    if args.scripts_only:
        if not args.apply:
            print("planning the sets' blends needs --apply", file=sys.stderr)
            return 2
    elif args.sets_only:
        if args.apply:
            _walk(g, crate, args)
            walked = True
        else:
            live = {r.path: r for r in crate if r.bpm}
            g["sets"] = setlist.make_sets(g, live, profiles=setlist.build_profiles(live, g))
        print(f"{len(g['sets'])} sets" + ("" if args.apply else " (not written, and not judged: --apply)"))
    elif not args.apply:
        todo = setlist.pending(g, crate)
        print(f"{len(crate)} records; {todo['records']} new or changed, {todo['pairs']} pairs to measure "
              f"(--apply to measure them)")
    else:
        progress = None if args.quiet else (lambda line: print(line, flush=True))
        g = setlist.build(crate, budget_s=args.budget_min * 60 if args.budget_min else None, progress=progress, jobs=args.jobs)
        if g is None:
            print("another build is running; nothing done", file=sys.stderr)
            return 3
        _walk(g, crate, args)
        walked = True
        print(f"{sum(len(e) for e in g['edges'].values())} locking transitions, {len(g['sets'])} sets")
    if args.apply and not walked:
        _script(g, crate, args)
    if args.md:
        n = write_listing(g, crate, args.md.expanduser(), args.mix_beats or _mix_beats())
        print(f"wrote {n} sets to {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
