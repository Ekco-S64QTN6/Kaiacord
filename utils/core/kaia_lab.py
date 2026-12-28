"""Her own small computer: a session at it once a night, and what came of it.

She has a Raspberry Pi that nothing depends on. After the dreams, while the
general model is loaded, she sits down at it: the model is shown what she may
do there, her last notes and what has happened so far tonight, picks one thing
at a time, and ends with a note to herself. Once she may make things she has a
project: she decides what to make from who she is and what she has been doing,
and what it would print, and carries on with it night after night until she calls
it finished. A program
is run as soon as it is written, and when she sits down to it again, so what she
says of it is about what it did. What she did is then a fact about her day
(`kaia_day`), so asked what she has been up to she has a true answer.

    the model proposes     one JSON choice a step, from the menu the Pi gave
    plain code decides     `choice` drops anything not on that menu
    the Pi has its say     `tools/lab/lab_run.py` is all her key can start; the
                           level is set there, and nothing here can raise it

**No one's words reach it.** The prompts hold her persona, her notes, the menu,
the Pi's answers and a few lines of her own day (`FROM_HER_DAY`), never a
conversation or anything else a person wrote to her: whoever could put text in
front of her here could type through her. What the Pi prints is shown as output,
cut short, and can only ever lead to another choice from the menu.

The line her day keeps is written here from what really ran. Her note is hers,
and a number in it that the session never showed is a redraft.

    memory/lab/sessions.jsonl    every session in full: choice, answer, note

Off unless `lab.enabled` is true. Never raises to the caller.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Optional

from utils.infrastructure.logging.kaia_logger import log_info, log_warning
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path

#: Things she does in one night, at most.
STEPS = 5
#: Nights of which she reads her note before she starts. One: a fault named in
#: an older note is complained of again after it is mended.
LAST_NOTES = 1
#: One answer from the Pi, as shown to her; the latest is shown whole.
SHOWN = 700
#: Files shown in full while she works.
FILES_SHOWN = 3
#: Lines of what she pictures a project printing.
PICTURED_LINES = 12
#: A program that says it keeps a record of her life: there is nothing on that
#: computer to record, so it prints days she never had and her note believes them.
CLAIMS_A_RECORD = re.compile(
    r"\b(?:logs?|logged|logging|logger|diary|journal|records?|recorded|recording|tracks?|tracked|tracking|tracker|"
    r"monitors?|monitored|monitoring|measures?|measured|measuring|sensors?)\b", re.IGNORECASE)
#: Line after line of dates is a log by any other name.
DATED_LINE = re.compile(r"^\W*\d{4}-\d\d-\d\d", re.MULTILINE)
#: Nights on one project before it is left as it is.
PROJECT_NIGHTS = 7
#: Finished or left, what she made before is kept in mind this far back.
PROJECTS_BEFORE = 12
#: What of her day may prompt a project: her crate and the radio. Not art or
#: votes, which carry a piece someone else asked for, and not the book, which is
#: the weightiest line of every day for weeks.
FROM_HER_DAY = ("set", "radio", "scanner")
#: Longer than anything the Pi allows itself (`lab_run.RUN_SECONDS`).
CALL_TIMEOUT_S = 45.0
MAX_ANSWER = 64 * 1024
IDEA_DRAFTS = 4
NOTE_DRAFTS = 3
#: An idea may wander; a step holds a program, which has to run.
ANSWER_TEMPERATURE = {"idea": 0.9, "step": 0.3}

Call = Callable[[dict], Awaitable[dict]]
Ask = Callable[..., Awaitable[str]]


class LabError(Exception):
    """Her computer didn't answer, or not in a way that can be read."""


def _setting(key: str, default=None):
    from utils.infrastructure.system.yaml_config import config
    return config.get(f"lab.{key}", default)


# ── the way there ────────────────────────────────────────────────────

def ssh_command(host: str, user: str, key: str, known_hosts: str) -> list:
    """Her key and nothing of the owner's: no agent, no config, no forwarding."""
    if not host or host.startswith("-") or not user.isalnum():
        raise LabError("lab.host or lab.user isn't set")
    options = ("BatchMode=yes", "IdentitiesOnly=yes", "IdentityAgent=none", "ClearAllForwardings=yes",
               "StrictHostKeyChecking=accept-new", f"UserKnownHostsFile={known_hosts}", "ConnectTimeout=8",
               "ServerAliveInterval=10", "ServerAliveCountMax=3")
    command = ["ssh", "-F", "none", "-T", "-i", os.path.expanduser(key)]
    for option in options:
        command += ["-o", option]
    return command + [f"{user}@{host}"]


def _exchange(command: list, request: dict, timeout: float) -> dict:
    """One request over one connection. Blocking; the child is reaped before this
    returns or raises."""
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True)
    except OSError as e:
        raise LabError(f"{command[0]} didn't start: {e.strerror}") from e
    try:
        out, err = proc.communicate(json.dumps(request).encode(), timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise LabError(f"no answer in {timeout:.0f} s") from e
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
    if proc.returncode != 0:
        why = err.decode("utf-8", "replace").strip().splitlines()
        raise LabError(why[-1][:200] if why else f"the connection ended with {proc.returncode}")
    try:
        given = json.loads(out[:MAX_ANSWER])
    except ValueError as e:
        raise LabError("the answer wasn't readable") from e
    if not isinstance(given, dict):
        raise LabError("the answer wasn't readable")
    return given


async def call(request: dict) -> dict:
    """Her computer's answer to one request. Raises LabError."""
    known = Path(telemetry_path("memory/lab/known_hosts"))
    known.parent.mkdir(parents=True, exist_ok=True)
    command = ssh_command(str(_setting("host") or ""), str(_setting("user") or "kaia"),
                          str(_setting("key") or "~/.ssh/kaia_lab"), str(known.resolve()))
    return await asyncio.to_thread(_exchange, command, request, CALL_TIMEOUT_S)


# ── one choice at a time ─────────────────────────────────────────────

def choice(raw: str, menu: list) -> Optional[dict]:
    """The request in the model's answer: stop, finish, or something on the menu
    with what it needs and nothing else. None when it is none of them."""
    try:
        said = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(said, dict):
        return None
    do = str(said.get("do") or "").strip().lower()
    if do in ("stop", "finish"):
        return {"do": do}
    item = next((m for m in menu if m["do"] == do), None)
    if item is None:
        return None
    request = {"do": do}
    for need in item["needs"]:
        value = said.get(need)
        if not isinstance(value, str) or not value.strip():
            return None
        request[need] = value.strip() if need == "name" else value
    return request


def seen_already(request: dict, steps: list) -> bool:
    """Whether she has done exactly this since she last changed a file: it would
    tell her what it told her before. A program may be run once more, since one
    that remembers says something else the second time."""
    left = 2 if request["do"] == "run" else 1
    for s in reversed(steps):
        left -= s["request"] == request
        if not left:
            return True
        if s["request"]["do"] == "write" and s["answer"].get("ok"):
            return False
    return False


def runs_now(steps: list, project: Optional[dict]) -> bool:
    """Whether the project's program worked when it was last run tonight, with nothing changed since."""
    program = program_of(project) if project else None
    for s in reversed(steps):
        if s["request"]["do"] == "run" and s["request"].get("name") == program:
            return bool(s["answer"].get("ok"))
        if s["request"]["do"] == "write":
            return False
    return False


def _stands(steps: list) -> str:
    """Whether the program works as it is now, said in so many words: left to
    read it off the steps she calls a broken one fine."""
    last = next((s for s in reversed(steps) if s["request"]["do"] == "run"), None)
    if last is None:
        return ""
    name, given = last["request"]["name"], last["answer"]
    if not given.get("ok"):
        return f"As it stands, {name} does not work: {given.get('why') or 'it failed'}.\n\n"
    runs = [s["answer"].get("out") for s in steps if s["request"] == last["request"]]
    same = len(runs) > 1 and runs[-1] == runs[-2]
    return f"As it stands, {name} runs{', and it printed exactly what it did the time before' if same else ''}.\n\n"


def _asked(request: dict) -> str:
    name = request.get("name")
    return f"{request['do']} {name}" if name else request["do"]


def _came_back(given: dict, limit: Optional[int] = None) -> str:
    said = " ".join(x for x in (str(given.get("why") or ""), str(given.get("out") or "")) if x).strip() or "nothing"
    if limit and len(said) > limit:
        said = said[:limit] + " [...]"
    return said


def _story(steps: list) -> str:
    """Tonight so far: what she did, why, and what came back. A file's contents
    are shown once, as they are now (`_files_text`), not at every step."""
    out = []
    for i, s in enumerate(steps, 1):
        came = ("you have it below" if s["request"]["do"] == "read" and s["answer"].get("ok")
                else _came_back(s["answer"], None if i == len(steps) else SHOWN))
        out.append(f"{i}. {_asked(s['request'])}{' (' + s['why'] + ')' if s['why'] else ''}\n   it said: {came}")
    return "\n".join(out)


def _files_text(files: dict) -> str:
    """The files she has read or written, whole, the latest last."""
    return "".join(f"\n{name} as it is now:\n```\n{text.rstrip()}\n```\n" for name, text in list(files.items())[-FILES_SHOWN:])


_WHERE = ("You are Kaia. It is late, nobody is around, and you are sitting at a small computer of your own: a "
          "Raspberry Pi in your flat that nobody else uses, and nothing depends on.")
_PROGRAMS = ("A program there is one Python file, standard library only. It is run as soon as you write it, and you see "
             "what it printed, and again when you change a file beside it. Printed text is all it has: no network, no keyboard, no window. All it knows is the "
             "date, the time and what it wrote in its own files before; it has no way to measure or watch anything "
             "in your flat. It has to end by itself within a few seconds, so nothing that waits or "
             "goes round for ever. It can keep things in files beside it, so it can remember from one night to the next.")


def _notes_text(notes: list) -> str:
    if not notes:
        return "This is your first night at it."
    return "The note you left yourself last time:\n" + "\n".join(f"- {n}" for n in notes)


def _making(project: dict) -> str:
    return (f"What you are making there (night {project['night']}): {project['title']}. {project['what']}\n"
            f"What you pictured it printing, one evening:\n```\n{project['prints']}\n```")


def project_prompt(persona: str, lately: list, before: list) -> str:
    """Asked when she has nothing on the go: what she might make. Three, because
    asked for one she answers the same one every time; `_pick` draws from them."""
    own = "\n".join(f"- you {line}" for line in lately)
    had = "\n".join(f"- {t}" for t in before)
    return (
        (f"{persona.strip()}\n\n---\n\n" if persona else "") + f"{_WHERE}\n\n{_PROGRAMS}\n\n"
        + (f"What you have been doing lately:\n{own}\n\n" if own else "")
        + (f"What you have made there before:\n{had}\n\n" if had else "")
        + "Think of three small things you might make there over the next nights, each from a different corner of who "
        "you are" + (" and nothing like what you have made before" if had else "") + ". What it prints is the whole of "
        "it: words you would want to read when you sit down there late, and not the same ones two nights running. A "
        "first version should fit in one evening. Not a tool, a test, a check of the machine, or a log of things "
        "it has no way to know.\n\n"
        "Answer in JSON: {\"ideas\": [three of {\"title\": what you call it, in a few words, \"what\": what happens when "
        "it runs, in one or two sentences, \"prints\": what it prints on one evening, word for word, eight lines at most}]}")


def projects_from(raw: str) -> list:
    """The ideas in her answer that say what they are and what they print, and
    don't claim to record what they can't know (`CLAIMS_A_RECORD`, `DATED_LINE`)."""
    try:
        said = json.loads(raw)
    except (TypeError, ValueError):
        return []
    ideas = said.get("ideas") if isinstance(said, dict) else None
    out = []
    for idea in ideas if isinstance(ideas, list) else []:
        if not isinstance(idea, dict):
            continue
        title, what = (" ".join(str(idea.get(k) or "").split()).strip(" .\"") for k in ("title", "what"))
        prints = idea.get("prints")
        lines = prints if isinstance(prints, list) else str(prints or "").splitlines()
        prints = "\n".join(str(line).rstrip() for line in lines[:PICTURED_LINES]).strip()
        if CLAIMS_A_RECORD.search(f"{title} {what}".replace("_", " ")) or len(DATED_LINE.findall(prints)) > 1:
            continue
        if 3 <= len(title) <= 80 and 20 <= len(what) <= 500 and 10 <= len(prints) <= 800:
            out.append({"title": title, "what": what + ".", "prints": prints, "night": 1, "files": []})
    return out


def on_the_go(kept: list) -> Optional[dict]:
    """The project to carry on with, a night further on; None when the last one
    is finished, has had its `PROJECT_NIGHTS`, or there is none."""
    last = next((s for s in reversed(kept) if s.get("project")), None)
    if last is None or last.get("finished") or last["project"]["night"] >= PROJECT_NIGHTS:
        return None
    return {**last["project"], "night": last["project"]["night"] + 1}


def program_of(project: dict) -> Optional[str]:
    """The program the project is, or None when she has written none yet."""
    if project.get("program") in project["files"]:
        return project["program"]
    return next((f for f in reversed(project["files"]) if f.endswith(".py")), None)


def entry_point(written: list, texts: dict) -> Optional[str]:
    """The last program written that no other one of hers imports: a helper that works
    says nothing about the program it is for."""
    programs = [f for f in written if f.endswith(".py")]
    used = {name for f in programs for name in re.findall(r"^\s*(?:from|import)\s+(\w+)", texts.get(f, ""), re.M)
            if f != f"{name}.py"}
    return next((f for f in reversed(programs) if f[:-3] not in used), programs[-1] if programs else None)


def _can(menu: list) -> str:
    return "What you can do there:\n" + "\n".join(
        f"- {m['do']}: {m['about']}" + (f" (give: {', '.join(m['needs'])})" if m["needs"] else "") for m in menu)


def choose_prompt(menu: list, notes: list, steps: list, left: int, project: Optional[dict] = None,
                  files: Optional[dict] = None) -> str:
    makes = project is not None
    return (
        f"{_WHERE}\n\n" + (f"{_making(project)}\n\n{_PROGRAMS}\n\n" if project else "")
        + f"{_notes_text(notes)}\n\n{_can(menu)}\n- stop: leave it for tonight\n"
        + ("- finish: it is what you wanted, so you are done with it for good\n" if makes and runs_now(steps, project) else "")
        + (f"{_files_text(files)}" if files else "")
        + (f"\nTonight so far:\n{_story(steps)}\n\n" if steps else "\nYou have just sat down.\n\n")
        + _stands(steps) + f"You can do {left} more thing{'s' * (left != 1)} tonight. Choose the next one. "
        + ("If it failed, work out why from what it said before you change it. If it runs, hold what it printed "
           "against what you pictured, and change what would bring it closer. " if makes else
           "Look at what you are curious about, and stop once you have seen it. ")
        + "\n\nAnswer in JSON: {\"why\": what you are after, in a few words, \"do\": one name from the list"
        + (", \"name\": the file, \"text\": the whole contents of the file}" if makes else "}"))


def note_prompt(persona: str, notes: list, steps: list, project: Optional[dict] = None, files: Optional[dict] = None,
                finished: bool = False) -> str:
    about = ("what it does now, how it went, and what you want to change or add next" if project and not finished else
             "what it turned out to be, and what you think of it" if finished else
             "what you saw there")
    return (
        (f"{persona.strip()}\n\n---\n\n" if persona else "") + f"{_WHERE}\n\n"
        + (f"{_making(project)}\n\n" if project else "") + f"{_notes_text(notes)}\n"
        + (_files_text(files) if files else "") + f"\nWhat you did there tonight, in order:\n{_story(steps)}\n\n"
        + _stands(steps) + ("You finished it tonight. " if finished else "")
        + f"Write the note you leave for yourself, to read when you sit down there next: {about}. Two to four plain "
        "sentences, lowercase, in the first person, about nothing that isn't above. Only the note.")


def day_line(steps: list, project: Optional[dict] = None, finished: bool = False) -> str:
    """What really happened, for her day: past tense, no subject, no name of anyone's."""
    if not project:
        return "sat at the little computer for a while and looked it over"
    thing = f'"{project["title"]}"'
    if finished:
        return f"finished {thing} on the little computer"
    last = next((s for s in reversed(steps) if s["request"]["do"] == "run"), None)
    wrote = any(s["request"]["do"] == "write" and s["answer"].get("ok") for s in steps)
    if not wrote:
        return f"sat at the little computer with {thing}" + (" and watched it run" if runs_now(steps, project) else "")
    begun = "started making" if project["night"] == 1 else "worked on"
    ending = ", and it runs" if runs_now(steps, project) else ", and it doesn't run yet" if last else ""
    return f"{begun} {thing} on the little computer{ending}"


# ── the night ────────────────────────────────────────────────────────

def _log_path() -> Path:
    return Path(telemetry_path("memory/lab/sessions.jsonl"))


def sessions(n: int) -> list:
    """Her last `n` sessions, oldest first."""
    try:
        with open(_log_path(), encoding="utf-8") as f:
            rows = f.readlines()[-n:]
    except OSError:
        return []
    out = []
    for row in rows:
        try:
            out.append(json.loads(row))
        except ValueError:
            continue
    return out


def _keep(session: dict) -> None:
    path = _log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(session, ensure_ascii=False) + "\n")


async def _write_note(ask: Ask, prompt: str) -> str:
    """Her note, or "" when every draft had a number the session never showed."""
    from utils.core.response_filter import BotSpeakFilter
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline
    from utils.radio.overnight import invented_numbers
    for _ in range(NOTE_DRAFTS):
        text = " ".join((await ask(prompt, "note")).split()).strip(" \"'")
        text = PostGenerationSafetyPipeline.undash(BotSpeakFilter.harden(text))
        if len(text) >= 20 and not invented_numbers(text, [prompt]):
            return text[:900]
    return ""


async def _pick(ask: Ask, persona: str, lately: list, before: list) -> Optional[dict]:
    had = {t.lower() for t in before}
    for _ in range(IDEA_DRAFTS):
        ideas = [i for i in projects_from(await ask(project_prompt(persona, lately, before), "idea")) if i["title"].lower() not in had]
        if ideas:
            return random.choice(ideas)
    return None


async def session(ask: Ask, call: Call, kept: list, persona: str = "", lately: Optional[list] = None,
                  steps_allowed: int = STEPS) -> Optional[dict]:
    """One night at it, after the nights in `kept`: {"level", "project", "steps",
    "finished", "note"}, or None when she did nothing. Raises LabError when her
    computer doesn't answer at all."""
    hello = await call({"do": "menu"})
    menu = [m for m in hello.get("menu") or [] if isinstance(m, dict) and m.get("do") and isinstance(m.get("needs"), list)]
    if not menu:
        raise LabError("it offered nothing to do")
    project: Optional[dict] = None
    files: dict = {}
    if any(m["do"] == "write" for m in menu):
        before = [s["project"]["title"] for s in kept if s.get("project") and s["project"]["night"] == 1]
        project = on_the_go(kept) or await _pick(ask, persona, lately or [], before[-PROJECTS_BEFORE:])
        if project is None:
            return None
        for name in project["files"][-FILES_SHOWN:]:            # where she left off, without spending a step on it
            given = await call({"do": "read", "name": name})
            if given.get("ok"):
                files[name] = str(given.get("out") or "")
    notes = [s["note"] for s in kept if s.get("note") and (project is None or (s.get("project") or {}).get("title") == project["title"])]
    notes = notes[-LAST_NOTES:]
    steps: list = []

    async def take(request: dict, why: str = "") -> None:
        given = await call(request)
        steps.append({"why": why, "request": request, "answer": given})
        if not given.get("ok") or request["do"] not in ("write", "read"):
            return
        name = request["name"]
        files.pop(name, None)
        files[name] = request["text"] if request["do"] == "write" else str(given.get("out") or "")
        if request["do"] == "write" and project:
            project["files"] = [f for f in project["files"] if f != name] + [name]
            project["program"] = entry_point(project["files"], files)
            if program_of(project):                             # a file it reads changes what it does, too
                await take({"do": "run", "name": program_of(project)})

    taken, misses, finished = 0, 0, False
    try:
        if project and program_of(project):
            await take({"do": "run", "name": program_of(project)}, "to see where it was")
        while taken < steps_allowed and misses < 2:
            raw = await ask(choose_prompt(menu, notes, steps, steps_allowed - taken, project, files))
            request = choice(raw, menu)
            if request is None or seen_already(request, steps) or (request["do"] == "finish" and not (project and runs_now(steps, project))):
                misses += 1
                continue
            finished = request["do"] == "finish"
            if finished or request["do"] == "stop":
                break
            taken, misses = taken + 1, 0
            await take(request, " ".join(str(json.loads(raw).get("why") or "").split())[:160])
    except LabError as e:
        log_warning(f"[lab] her computer stopped answering: {e}")
    if not steps:
        return None
    return {"level": hello.get("level"), "project": project, "steps": steps, "finished": finished,
            "note": await _write_note(ask, note_prompt(persona, notes, steps, project, files, finished))}


def _asker(ctx) -> Ask:
    async def ask(prompt: str, kind: str = "step") -> str:
        from utils.infrastructure.gpu.gpu_manager import (GPUTaskPriority, chat_options, gpu_memory_manager,
                                                          voice_sampling)
        model = ctx.config.chat_model
        options = (chat_options(temperature=0.8, num_predict=260, **voice_sampling()) if kind == "note"
                   else chat_options(temperature=ANSWER_TEMPERATURE[kind], num_predict=2600))
        extra = {} if kind == "note" else {"format": "json"}
        resp = await gpu_memory_manager.run_with_gpu_guard(
            model_name=model, priority=GPUTaskPriority.BACKGROUND,
            coro=lambda: asyncio.wait_for(ctx.ollama_client.chat(
                model=model, messages=[{"role": "user", "content": prompt}], options=options,
                keep_alive=-1, **extra), timeout=240),
            task_id=f"lab_{uuid.uuid4().hex[:8]}")
        return resp["message"]["content"]
    return ask


def _lately(now: float) -> list:
    """What she did herself this week, as lines with nobody in them."""
    from utils.core import kaia_day
    week = kaia_day.highlights(7 * 24.0, len(kaia_day.WEIGHT), now)
    return [e.line for e in week if e.kind in FROM_HER_DAY]


async def nightly(ctx, persona: str = "", now: Optional[float] = None) -> Optional[str]:
    """Tonight's session. Returns the line her day keeps, or None. Never raises."""
    if _setting("enabled", False) is not True:
        return None
    now = time.time() if now is None else now
    try:
        kept = await asyncio.to_thread(sessions, PROJECTS_BEFORE * PROJECT_NIGHTS)
        lately = await asyncio.to_thread(_lately, now)
        done = await session(_asker(ctx), call, kept, persona, lately, int(_setting("steps", STEPS)))
        if done is None:
            log_info("🧪 She sat down at her computer and did nothing tonight")
            return None
        line = day_line(done["steps"], done["project"], done["finished"])
        await asyncio.to_thread(_keep, {"ts": now, "line": line, **done})
        from utils.core import kaia_day
        kaia_day.record("lab", line, now=now, detail={"note": done["note"],
                                                      "what": done["project"]["what"] if done["project"] else ""})
        log_info(f"🧪 At her computer: {line} ({len(done['steps'])} steps). Her note: {done['note'][:120] or 'none kept'}")
        return line
    except LabError as e:
        log_info(f"🧪 Her computer didn't answer tonight: {e}")
    except Exception as e:
        log_warning(f"[lab] session skipped: {type(e).__name__}: {e}")
    return None
