"""Dated copies of what can't be rebuilt, on another disk.

Her memory, everybody's logs, the training data and the adapters are in no
repository, on purpose. A full mirror of the machine holds them one version at a
time, so a bad change nobody notices replaces the good one at the next run. This
keeps a copy per day beside each other, thinned out as they age:

    <backup.dir>/2026-12-23/memory/…        as it was that day, plain files
    <backup.dir>/2026-12-22/…               unchanged files are one file on disk
                                            under both dates (rsync --link-dest)

`backup.dir` has to exist: a disk that isn't there is a refusal, never a new
folder on the disk being copied. A mirror that deletes what the source doesn't
have must leave the folder out; copies that vanish between two runs are reported.

Left out: what is rebuilt from the rest (the index, the record analysis, merged
models), test files and locks. `.env` too: keys are issued again, not restored. A
copy does hold private messages and her account sessions, so the folder is
opened by its owner only.

A day's copy gets its name once every new file in it has been read back and
matches. Run by `tools/maintenance/dated_copies.py`; the bot starts that once a day.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

ROOT = Path(__file__).resolve().parents[2]
STAMP = "memory/state/dated_copies.json"
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
ASIDE = ".replaced."                              # today's earlier copy, while a newer one takes its place

#: What is copied, from the project folder. A glob may match nothing.
WANTED = ("memory", "knowledge_base", "finetune/dataset", "finetune/output/kaia_lora*", "docs/reports", "config/kaia.yaml")
#: rsync's rules, first match wins.
RULES = (
    "- *.test", "- *.test.*", "- *.lock", "- __pycache__/", "- *.sqlite3", "- *.sqlite3-wal", "- *.sqlite3-shm",
    "- *.gguf", "- checkpoint-*/", "- /memory/radio/work/",
    "+ /memory/records/", "+ /memory/records/*.json", "+ /memory/records/*.jsonl", "- /memory/records/*",
    "+ /memory/rag_storage/", "+ /memory/rag_storage/*.json", "+ /memory/rag_storage/*.md", "- /memory/rag_storage/*",
)
#: A copy without one of these is not a copy of her.
MUST_HOLD = ("memory/bot_state.json", "memory/beliefs.json", "memory/anchors.json", "knowledge_base/kaia_persona.md",
             "knowledge_base/user_logs")
#: Folders that only grow. One that lost more than `SHRUNK` since the last copy is said out loud.
GROWS = ("memory/relationships", "memory/ttrpg", "knowledge_base/user_logs", "knowledge_base/kaia_dreams",
         "knowledge_base/kaia_notes", "finetune/dataset")
SHRUNK = 0.2


class NotCopied(Exception):
    """Why there is no copy today."""


# ── when ─────────────────────────────────────────────────────────────

def stamp(root: Path = ROOT) -> dict:
    """The last run: {"day", "ok", "said", "copies"}. {} before the first."""
    try:
        given = json.loads((root / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return given if isinstance(given, dict) else {}


def due(hour: int, now: Optional[float] = None, root: Path = ROOT) -> bool:
    """Whether today's run is still to come: once a day from `hour`, whether or not
    it worked, read from the local stamp so asking doesn't wake the other disk."""
    at = datetime.fromtimestamp(time.time() if now is None else now)
    return at.hour >= hour and stamp(root).get("day") != at.date().isoformat()


def to_drop(names: Iterable[str], daily: int, weekly: int, monthly: int) -> list:
    """The dated copies that have aged out: kept are the newest `daily`, the newest of
    each of the last `weekly` weeks and of each of the last `monthly` months."""
    days = sorted((n for n in names if DAY.fullmatch(n)), reverse=True)
    keep = set(days[:max(1, daily)])
    for count, key in ((weekly, lambda n: date.fromisoformat(n).isocalendar()[:2]), (monthly, lambda n: n[:7])):
        newest: dict = {}
        for n in days:
            newest.setdefault(key(n), n)
        keep.update(list(newest.values())[:max(0, count)])
    return [n for n in days if n not in keep]


# ── the copy ─────────────────────────────────────────────────────────

def copies(where: Path) -> list:
    """The dated copies there, oldest first."""
    return sorted(p.name for p in where.iterdir() if p.is_dir() and not p.is_symlink() and DAY.fullmatch(p.name))


def _rsync(root: Path, into: Path, before: Optional[Path]) -> None:
    sources = sorted(str(p.relative_to(root)) for w in WANTED for p in root.glob(w))
    command = ["rsync", "-a", "--relative", *(f"--filter={r}" for r in RULES)]
    if before:
        command.append(f"--link-dest={before.resolve()}")
    done = subprocess.run([*command, *sources, f"{into.resolve()}/"], cwd=root, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=3 * 3600, check=False)
    if done.returncode not in (0, 24):            # 24: a file went away while it ran, normal beside a live bot
        said = done.stderr.strip().splitlines()
        raise NotCopied(f"rsync ended with {done.returncode}: {said[0][:200] if said else 'no reason given'}")


def _databases(root: Path, into: Path) -> int:
    """A live SQLite file is copied by SQLite, whole at one moment, not byte by byte."""
    found = [p for p in (root / "memory").rglob("*.sqlite3") if ".test." not in p.name]
    for db in found:
        target = into / db.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        live, copy = sqlite3.connect(f"file:{db}?mode=ro", uri=True), sqlite3.connect(target)
        try:
            live.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise NotCopied(f"the copy of {db.name} is damaged")
        except sqlite3.Error as e:
            raise NotCopied(f"{db.name} couldn't be copied: {e}") from e
        finally:
            live.close()
            copy.close()
    return len(found)


def _sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _read_back(root: Path, into: Path) -> tuple[int, int, int]:
    """Every file written this time against its original, unless that has moved on
    since. Returns (files in the copy, bytes in it, bytes new this time)."""
    files = size = new = 0
    for path in into.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        at = path.stat()
        files, size = files + 1, size + at.st_size
        if at.st_nlink > 1:                       # shared with the copy before, and read back then
            continue
        new += at.st_size
        source = root / path.relative_to(into)
        try:
            now = source.stat()
            same = (now.st_size, now.st_mtime_ns) != (at.st_size, at.st_mtime_ns) or _sha(source) == _sha(path)
        except FileNotFoundError:
            same = True
        if not same:
            raise NotCopied(f"{path.relative_to(into)} doesn't read back as it was written")
    missing = [m for m in MUST_HOLD if not (into / m).exists()]
    if missing:
        raise NotCopied(f"it would hold no {missing[0]}")
    return files, size, new


def _bytes(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _shrunk(into: Path, before: Path) -> list:
    out = []
    for name in GROWS:
        was, now = _bytes(before / name), _bytes(into / name)
        if was and now < was * (1 - SHRUNK):
            out.append(f"{name} is {1 - now / was:.0%} smaller than in the copy of {before.name}; look before that one ages out")
    return out


def _size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def there(where: str) -> Optional[Path]:
    """The folder, or None when it isn't to be had. A disk that mounts itself on
    use raises when it is unplugged, where a plain missing folder is just absent."""
    try:
        folder = Path(os.path.expanduser(where)) if where else None
        return folder if folder and folder.is_dir() else None
    except OSError:
        return None


def run(where: str, daily: int = 7, weekly: int = 4, monthly: int = 6, root: Path = ROOT,
        now: Optional[float] = None) -> tuple[str, list]:
    """Today's copy: what was done in one line, and what the owner should look at.
    Raises NotCopied; the copies already there are untouched then."""
    folder = there(where)
    if folder is None:
        raise NotCopied(f"{where or 'backup.dir'} isn't there: is the disk in, and was the folder made?")
    try:
        return _copy(folder, (daily, weekly, monthly), root, now)
    except (OSError, subprocess.SubprocessError) as e:
        raise NotCopied(f"{type(e).__name__}: {e}") from e


def _flush(path: Path) -> None:
    """Have the disk `path` is on write out all it holds. Raises when it could not."""
    subprocess.run(["sync", "-f", str(path)], check=True, capture_output=True, timeout=900)


def _copy(folder: Path, keep: tuple, root: Path, now: Optional[float]) -> tuple[str, list]:
    today = datetime.fromtimestamp(time.time() if now is None else now).date().isoformat()
    # One set aside for its replacement, and never replaced: it is that day's copy still.
    for aside in folder.glob(f"{ASIDE}*"):
        day = folder / aside.name.removeprefix(ASIDE)
        if day.exists():
            shutil.rmtree(aside)
        else:
            aside.rename(day)
    had = copies(folder)
    look: list = []
    if gone := sorted(set(stamp(root).get("copies") or []) - set(had)):
        look.append(f"{len(gone)} older copies are gone from {folder} ({gone[0]}…): does the full backup leave that folder out?")
    before = folder / had[-1] if had else None
    partial, replaced = folder / ".partial", folder / f"{ASIDE}{today}"
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(mode=0o700)                     # one that failed stays until the next run, to be looked at
    _rsync(root, partial, before)
    _databases(root, partial)
    files, size, new = _read_back(root, partial)
    if before:
        look += _shrunk(partial, before)
    _flush(partial)                               # on the disk, not in memory, before anything older goes
    target = folder / today
    if target.exists():                           # made again by hand today
        target.rename(replaced)
    try:
        partial.rename(target)
    except OSError:
        if replaced.exists():
            replaced.rename(target)
        raise
    _flush(folder)                                # and the name it now has
    if replaced.exists():
        shutil.rmtree(replaced)
    for name in to_drop(copies(folder), *keep):
        shutil.rmtree(folder / name)
    kept = copies(folder)
    return (f"{files:,} files copied to {target} and read back: {_size(new)} new of {_size(size)}, "
            f"{len(kept)} dated {'copy' if len(kept) == 1 else 'copies'} kept"), look


def keep_stamp(ok: bool, said: str, where: str, root: Path = ROOT, now: Optional[float] = None) -> None:
    from utils.core.atomic_write import write_atomic
    folder = Path(os.path.expanduser(where)) if where else None
    there = copies(folder) if ok and folder else stamp(root).get("copies") or []
    day = datetime.fromtimestamp(time.time() if now is None else now).date().isoformat()
    write_atomic(root / STAMP, json.dumps({"day": day, "ok": ok, "said": said, "copies": there}, indent=1))
