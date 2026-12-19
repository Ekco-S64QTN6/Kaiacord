#!/usr/bin/env python3
"""The one program Kaia's key can start on her own small computer.

Runs on the Pi, installed as /usr/local/bin/lab-run by `setup_node.sh`, with
the standard library only. sshd starts it whatever the other side asked for
(ForceCommand). It reads one JSON request from stdin, does one thing, prints
one JSON answer and exits:

    {"do": "menu"}                                what she may do at this level
    {"do": "temperature"}                         looking: LOOK and the level 0 of DO
    {"do": "write", "name": "a.txt", "text": …}   level 1: a file of her own
    {"do": "read" | "run", "name": "a.py"}        level 1

The level is a number in /etc/kaia-lab/level, which her account can't write:
the desktop only ever learns it from here. No request reaches a shell. A
program she wrote runs as her account, with a time limit and caps on memory,
output and files; the account itself has no network (`setup_node.sh`).

Every request goes to the system journal (`journalctl -t kaia-lab`).
"""
import json
import os
import re
import resource
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

LEVEL_FILE = Path("/etc/kaia-lab/level")
MAX_REQUEST = 64 * 1024
MAX_TEXT = 8000          # characters in one file of hers
MAX_FILES = 200
MAX_OUTPUT = 3000        # characters of output she gets back
RUN_SECONDS = 20
MEMORY = 384 * 1024 * 1024
WRITTEN = 8 * 1024 * 1024      # the largest file a program may write, its output included

#: Looking: the name she picks -> (what it is, the command).
LOOK = {
    "time": ("the date and the time", ["date", "+%A %d %B %Y, %H:%M"]),
    "uptime": ("how long it has been on, and how busy it is", ["uptime", "-p"]),
    "memory": ("how much memory is free", ["free", "-h"]),
    "disk": ("how full its card is", ["df", "-h", "/"]),
}
SENSOR = Path("/sys/class/thermal/thermal_zone0/temp")       # thousandths of a degree
#: Doing: name -> (what it is, the level it needs, what else the request holds).
DO = {
    "temperature": ("how warm its processor is", 0, []),
    "folder": ("the files in your folder", 0, []),
    "read": ("read one of your files", 1, ["name"]),
    "write": ("write a file in your folder, or write over one", 1, ["name", "text"]),
    "run": ("run one of your Python programs (a .py file) and see what it prints", 1, ["name"]),
}
#: One flat folder: no path, no dot file, no option.
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}\.(?:py|txt|md|csv|json)")


class Refused(Exception):
    """Something she can't do, said in words she can read."""


def level_of(path: Path = LEVEL_FILE) -> int:
    """The level, 0 when the file is missing or isn't a number."""
    try:
        return max(0, int(path.read_text(encoding="ascii").strip()))
    except (OSError, ValueError):
        return 0


def menu(level: int) -> list:
    """What to offer. Once she can make things the machine's own readings are left
    out: offered both, she checked the memory every night and made nothing."""
    looks = [{"do": name, "about": about, "needs": []} for name, (about, _) in LOOK.items()] if level == 0 else []
    return looks + [{"do": name, "about": about, "needs": needs}
                    for name, (about, least, needs) in DO.items() if level >= least]


def shown(text: str, most: int = MAX_OUTPUT) -> str:
    """Output cut in the middle, so the end (where an error is) is kept."""
    text = "".join(c for c in text if c in "\n\t" or c.isprintable()).strip()
    if len(text) <= most:
        return text
    half = most // 2
    return f"{text[:half]}\n[... {len(text) - 2 * half} characters left out ...]\n{text[-half:]}"


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (RUN_SECONDS, RUN_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (WRITTEN, WRITTEN))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def child(argv: list, home: Path, seconds: float = RUN_SECONDS) -> dict:
    """One command to its end or its time limit, with everything it started."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUNBUFFERED": "1"}
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(argv, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=_limits)
        except OSError as e:
            raise Refused(f"{argv[0]} didn't start: {e.strerror}") from e
        late = False
        try:
            proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            late = True
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)      # and whatever it left behind
            except ProcessLookupError:
                pass
            proc.wait()
        size = out.seek(0, os.SEEK_END)
        out.seek(0)
        text = out.read(MAX_OUTPUT * 4)
        if size > MAX_OUTPUT * 8:
            out.seek(-MAX_OUTPUT * 4, os.SEEK_END)
            text += out.read()
        elif size > MAX_OUTPUT * 4:
            text += out.read()
    answer = {"ok": proc.returncode == 0 and not late, "out": shown(text.decode("utf-8", "replace"))}
    if late:
        answer["why"] = f"it never ended by itself: it was still running after {seconds:g} seconds and was stopped"
    elif proc.returncode:
        answer["why"] = f"it ended with an error (exit {proc.returncode})"
    return answer


def _file(home: Path, name) -> Path:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Refused("a file name is lowercase letters, digits, - and _, ending in .py, .txt, .md, .csv or .json")
    return home / name


def _files(home: Path) -> list:
    return sorted(f for f in home.iterdir() if f.is_file() and not f.is_symlink() and NAME.fullmatch(f.name))


def _open(path: Path, flags: int) -> int:
    try:
        return os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except FileNotFoundError as e:
        raise Refused(f"there is no {path.name} in your folder") from e
    except OSError as e:
        raise Refused(f"{path.name} can't be opened: {e.strerror}") from e


def serve(request: dict, home: Path, level: int) -> dict:
    """What `request` gives at `level`. Raises Refused."""
    do = request.get("do")
    if do == "menu":
        return {"ok": True, "level": level, "menu": menu(level)}
    if not isinstance(do, str):
        raise Refused("that isn't something you can do here")
    if do in LOOK:
        return child(LOOK[do][1], home, 10)
    if do not in DO or level < DO[do][1]:
        raise Refused("that isn't something you can do here")
    if do == "temperature":
        return {"ok": True, "out": f"{int(SENSOR.read_text()) / 1000:.1f} degrees Celsius"}
    if do == "folder":
        rows = [f"{f.name}  {f.stat().st_size} bytes" for f in _files(home)]
        return {"ok": True, "out": shown("\n".join(rows)) or "it is empty"}
    path = _file(home, request.get("name"))
    if do == "write":
        text = request.get("text")
        if not isinstance(text, str) or not text.strip():
            raise Refused("there was no text to write")
        if len(text) > MAX_TEXT:
            raise Refused(f"that is {len(text)} characters, and a file holds {MAX_TEXT}")
        if not path.exists() and len(_files(home)) >= MAX_FILES:
            raise Refused(f"your folder already holds {MAX_FILES} files")
        with os.fdopen(_open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") else text + "\n")
        return {"ok": True, "out": f"{path.name} written, {len(text.splitlines())} lines"}
    if do == "read":
        with os.fdopen(_open(path, os.O_RDONLY), encoding="utf-8", errors="replace") as f:
            return {"ok": True, "out": shown(f.read(MAX_TEXT * 4), MAX_TEXT + 1) or "it is empty"}
    if path.suffix != ".py":
        raise Refused(f"{path.name} isn't a program: only a .py file can be run")
    os.close(_open(path, os.O_RDONLY))
    return child(["/usr/bin/python3", path.name], home)


def answer(raw: str, home: Path, level: int) -> dict:
    """`serve` for a raw request; every refusal is an answer."""
    try:
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise ValueError("not an object")
    except ValueError:
        return {"ok": False, "why": "the request wasn't readable"}
    try:
        return serve(request, home, level)
    except Refused as e:
        return {"ok": False, "why": str(e)}
    except OSError as e:
        return {"ok": False, "why": f"it didn't work: {e.strerror}"}


def main() -> int:
    import syslog
    raw = sys.stdin.read(MAX_REQUEST + 1)
    level = level_of()
    given = answer(raw, Path.home(), level) if len(raw) <= MAX_REQUEST else {"ok": False, "why": "too long"}
    syslog.openlog("kaia-lab")
    syslog.syslog(syslog.LOG_INFO, f"level {level} asked {raw[:600]!r} got {json.dumps(given)[:600]}")
    print(json.dumps(given))
    return 0


if __name__ == "__main__":
    sys.exit(main())
