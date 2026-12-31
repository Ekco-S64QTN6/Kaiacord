"""One way to write a file that something else might be reading.

Write to a same-directory temporary, fsync it, then `os.replace()` and fsync
the parent directory. The file sync persists the new contents; the directory
sync persists the rename itself across a host crash. Required for everything
under `knowledge_base/` and `memory/` (CLAUDE.md §4).

`os.replace` is atomic only within a filesystem, so the temporary is written
beside its destination rather than in `/tmp`.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import threading
from pathlib import Path
from typing import Optional, Union

PathLike = Union[str, "os.PathLike[str]"]


def fsync_directory(directory: PathLike) -> None:
    """Persist directory-entry changes such as file creation and replacement."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(os.fspath(directory), flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def mkdir_durable(directory: PathLike) -> None:
    """Create a directory tree and sync each parent that gains a new entry."""
    target = Path(directory)
    missing = []
    current = target
    while not current.exists():
        missing.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent

    for path in reversed(missing):
        try:
            path.mkdir()
        except FileExistsError:
            if not path.is_dir():
                raise
        else:
            fsync_directory(path.parent)


def write_atomic(path: PathLike, text: str, encoding: str = "utf-8",
                 mode: Optional[int] = None) -> Path:
    """Write `text` to `path` so a reader sees either the old file or the new one.

    Creates parent directories. Returns the path written. `mode` is for a secret
    (`write_secret`): the file has it from the moment it exists.
    """
    dest = Path(path)
    mkdir_durable(dest.parent)
    # A fixed `.tmp` suffix collides when two writers touch one file at once.
    # The pid separates processes and the thread id separates writer threads
    # inside one: with the pid alone, two threads shared a temporary, and the
    # loser's os.replace found it already moved.
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        if mode is None:
            handle = open(tmp, "w", encoding=encoding)
        else:
            tmp.unlink(missing_ok=True)
            handle = os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w", encoding=encoding)
        with handle as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
        fsync_directory(dest.parent)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dest


def write_secret(path: PathLike, text: str) -> Path:
    """`write_atomic` for a token, a cookie or a key: readable by its owner only,
    whatever the umask and whatever the file it replaces allowed."""
    return write_atomic(path, text, mode=0o600)


def set_aside(path: PathLike) -> Path | None:
    """Move a file that exists but cannot be read out of the way, so the save
    about to happen starts fresh without destroying it. A loader that answers
    [] for an unreadable file, followed by a save of that [] plus one item,
    replaced a whole store. Returns where the file went, or None."""
    path = Path(path)
    if not path.exists():
        return None
    import time
    kept = path.with_name(f"{path.name}.unreadable-{int(time.time())}")
    os.replace(path, kept)
    fsync_directory(path.parent)
    return kept


def read_json_store(path: PathLike, default, *, kind=None, label: str = ""):
    """The JSON store at `path`, or a copy of `default` when there is none.

    A file that exists but does not parse, or is not a `kind` (dict, list), is
    set aside first (`set_aside`) and logged: answering the default for it and
    letting the next save replace the file loses the whole store to one bad
    write. A file that exists
    but cannot be read at all is left where it is and the default answered.
    """
    import copy
    import json
    dest = Path(path)
    try:
        raw = dest.read_bytes()
    except FileNotFoundError:
        return copy.deepcopy(default)
    except OSError as e:
        _store_warning(f"{label or dest.name} could not be read ({e}); using the default")
        return copy.deepcopy(default)
    try:
        data = json.loads(raw.decode("utf-8"))
        ok = kind is None or isinstance(data, kind)
    except ValueError:                       # not JSON, or not even text
        ok = False
    if not ok:
        _store_warning(f"{label or dest.name} is not readable JSON; kept as {set_aside(dest)}")
        return copy.deepcopy(default)
    return data


def _store_warning(message: str) -> None:
    try:
        from utils.infrastructure.logging.kaia_logger import log_warning
        log_warning(message)
    except Exception:
        pass


@contextlib.contextmanager
def append_lock(path: PathLike):
    """Hold the sidecar lock that serialises appends to `path`.

    The live logger appends under this lock, so a tool that rewrites a log it
    read earlier takes it, re-reads, and writes only if nothing was appended in
    between; otherwise whatever arrived since is overwritten and lost."""
    dest = Path(path)
    lock_path = dest.with_name(f".{dest.name}.append.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield dest
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def rewrite_if_unchanged(path: PathLike, was: str, now: str, encoding: str = "utf-8") -> bool:
    """Replace `path` with `now` only if it still reads as `was`.

    For a tool that rewrites a file the bot may append to: the check and the
    write are under the append lock, so a turn logged since the tool read the
    file is never overwritten. False means it moved; leave it for the next pass."""
    dest = Path(path)
    with append_lock(dest):
        if dest.read_text(encoding=encoding, errors="replace") != was:
            return False
        write_atomic(dest, now, encoding=encoding)
    return True


def append_atomic(path: PathLike, text: str, encoding: str = "utf-8") -> Path:
    """Append to a small log without losing concurrent writers.

    The read-modify-write sequence is protected by a stable sidecar lock, so
    cooperating threads and processes cannot both read the same old contents
    and replace one another's append. The lock file is intentionally retained:
    unlinking it could let writers lock different inodes.
    This rewrites the file, so it is only for small logs in
    `knowledge_base/user_logs/`, not large files.
    """
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    lock_path = dest.with_name(f".{dest.name}.append.lock")
    with open(lock_path, "a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            try:
                existing = dest.read_text(encoding=encoding, errors="replace")
            except FileNotFoundError:
                existing = ""
            write_atomic(dest, existing + text, encoding=encoding)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    return dest


def fsync_tree(directory: PathLike) -> None:
    """Durably sync every regular file and directory entry in a completed tree.

    Directory snapshots are populated by storage backends that do not expose
    file descriptors to their caller. Before renaming such a snapshot into its
    live name, fsync its files and directories bottom-up, then fsync the
    destination's parent so the completed staging-directory entry is durable.
    """
    import stat

    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise NotADirectoryError(os.fspath(root))

    def raise_walk_error(error: OSError) -> None:
        raise error

    for current, _directories, filenames in os.walk(
        root, topdown=False, onerror=raise_walk_error
    ):
        current_path = Path(current)
        for filename in filenames:
            path = current_path / filename
            mode = path.lstat().st_mode
            # Symlink entries are persisted by the directory fsync below; do
            # not follow them and accidentally sync content outside the tree.
            if not stat.S_ISREG(mode):
                continue
            descriptor = os.open(
                os.fspath(path),
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
            )
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        fsync_directory(current_path)

    # Persist the staging directory's own entry in its parent as well.
    fsync_directory(root.parent)
