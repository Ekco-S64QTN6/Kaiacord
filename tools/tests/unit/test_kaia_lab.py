"""Her own small computer: what her key can start there, and the night's session at it."""
import asyncio
import importlib.util
import json
import subprocess
import time
import types
from pathlib import Path

import pytest

from utils.core import kaia_day, kaia_lab

ROOT = Path(__file__).resolve().parents[3]


def _pi_program():
    spec = importlib.util.spec_from_file_location("lab_run", ROOT / "tools" / "lab" / "lab_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lab_run = _pi_program()


def _pi(home, level):
    """Her computer as `call` sees it: the Pi's own program, without the network."""
    async def call(request):
        return lab_run.answer(json.dumps(request), home, level)
    return call


PROJECT = {"title": "The Night Desk", "what": "it prints one line from somebody awake at four.",
           "prints": "04:10\nthe kettle again."}


def _model(*answers, note="i wrote a small thing tonight and it ran.", project=PROJECT):
    """A model that names `project`, picks `answers` in turn, then stops; what it
    was shown is kept, each kind of question by itself."""
    left = list(answers)

    async def ask(prompt, kind="step"):
        if kind == "note":
            ask.notes.append(prompt)
            return note if isinstance(note, str) else note.pop(0)
        if kind == "idea":
            ask.projects.append(prompt)
            return json.dumps({"ideas": [project]})
        ask.shown.append(prompt)
        return json.dumps(left.pop(0) if left else {"do": "stop"})
    ask.shown, ask.notes, ask.projects = [], [], []
    return ask


def _ask_pi(request, home, level=1):
    return lab_run.answer(json.dumps(request), home, level)


# ── the Pi's side ────────────────────────────────────────────────────

def test_looking_is_all_level_0_offers(tmp_path):
    offered = {m["do"] for m in _ask_pi({"do": "menu"}, tmp_path, 0)["menu"]}
    assert {"temperature", "folder", "uptime"} <= offered
    assert {m["do"] for m in _ask_pi({"do": "menu"}, tmp_path, 1)["menu"]} == {"temperature", "folder", "read", "write", "run"}
    assert not offered & {"write", "read", "run"}
    refused = _ask_pi({"do": "write", "name": "a.txt", "text": "x"}, tmp_path, 0)
    assert refused["ok"] is False and not list(tmp_path.iterdir())


@pytest.mark.parametrize("content, level", [(None, 0), ("1\n", 1), ("lots", 0), ("-3", 0)])
def test_a_level_that_cannot_be_read_is_the_lowest(tmp_path, content, level):
    f = tmp_path / "level"
    if content is not None:
        f.write_text(content)
    assert lab_run.level_of(f) == level


def test_a_program_she_writes_runs_and_says_what_it_printed(tmp_path):
    assert _ask_pi({"do": "write", "name": "six.py", "text": "print(6 * 7)"}, tmp_path)["ok"]
    assert _ask_pi({"do": "run", "name": "six.py"}, tmp_path) == {"ok": True, "out": "42"}
    assert _ask_pi({"do": "folder"}, tmp_path)["out"].startswith("six.py")
    broken = _ask_pi({"do": "write", "name": "six.py", "text": "print(6 *"}, tmp_path) and \
        _ask_pi({"do": "run", "name": "six.py"}, tmp_path)
    assert broken["ok"] is False and "SyntaxError" in broken["out"] and "error" in broken["why"]


@pytest.mark.parametrize("name", ["../a.txt", "/etc/passwd", ".ssh", ".profile", "a/b.txt", "-c.py", "a.sh", "a.py\n", "", None, 3])
def test_a_file_is_one_of_hers_by_name(tmp_path, name):
    for do in ("read", "write", "run"):
        assert _ask_pi({"do": do, "name": name, "text": "x"}, tmp_path)["ok"] is False
    assert not list(tmp_path.iterdir())


def test_a_link_out_of_her_folder_is_not_followed(tmp_path):
    outside, home = tmp_path / "outside.txt", tmp_path / "home"
    outside.write_text("not hers")
    home.mkdir()
    (home / "a.txt").symlink_to(outside)
    assert "not hers" not in json.dumps(_ask_pi({"do": "read", "name": "a.txt"}, home))
    assert _ask_pi({"do": "write", "name": "a.txt", "text": "x"}, home)["ok"] is False
    assert outside.read_text() == "not hers"


def test_a_program_that_never_ends_is_stopped_with_what_it_started(tmp_path):
    (tmp_path / "forever.py").write_text(
        "import subprocess, time\np = subprocess.Popen(['sleep', '300'])\nprint(p.pid, flush=True)\ntime.sleep(300)\n")
    given = lab_run.child(["/usr/bin/python3", "forever.py"], tmp_path, seconds=2)
    assert given["ok"] is False and "still running" in given["why"]
    left = Path(f"/proc/{int(given['out'])}/cmdline")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:                          # killed, and then gone
        try:
            if not left.read_bytes():
                break
        except (FileNotFoundError, ProcessLookupError):
            break
        time.sleep(0.02)
    else:
        pytest.fail("what the program started is still running")


def test_endless_output_is_cut_and_its_end_is_kept(tmp_path):
    (tmp_path / "loud.py").write_text("for i in range(200000): print('line', i)\nraise ValueError('the last word')\n")
    given = _ask_pi({"do": "run", "name": "loud.py"}, tmp_path)
    assert len(given["out"]) < lab_run.MAX_OUTPUT + 100
    assert given["out"].startswith("line 0") and given["out"].endswith("ValueError: the last word")


@pytest.mark.parametrize("raw", ["", "{", "[]", "3", '{"do": ["run"]}', '{"do": "run; rm -rf /"}'])
def test_a_request_it_cannot_read_is_an_answer_not_a_crash(tmp_path, raw):
    assert lab_run.answer(raw, tmp_path, 1)["ok"] is False


@pytest.mark.parametrize("args, why", [
    ([], "usage"), (["ssh-rsa AAAA x"], "ed25519"), (['ssh-ed25519 AAAA x",command="sh'], "ed25519"),
    (["ssh-ed25519 AAAA\nssh-ed25519 BBBB"], "ed25519"), (["ssh-ed25519 AAAA kaia-lab", "2"], "level"),
])
def test_setting_up_takes_one_key_and_a_level_that_exists(args, why):
    done = subprocess.run(["bash", str(ROOT / "tools" / "lab" / "setup_node.sh"), *args], capture_output=True, text=True, timeout=20)
    assert done.returncode != 0 and why in done.stderr and not done.stdout


# ── one choice ───────────────────────────────────────────────────────

MENU = [{"do": "time", "about": "", "needs": []}, {"do": "write", "about": "", "needs": ["name", "text"]}]


@pytest.mark.parametrize("raw, request_", [
    ('{"do": "time", "why": "x", "name": "extra"}', {"do": "time"}),
    ('{"do": "STOP"}', {"do": "stop"}), ('{"do": "finish", "name": "a.py"}', {"do": "finish"}),
    ('{"do": "write", "name": " a.txt ", "text": " x\\n"}', {"do": "write", "name": "a.txt", "text": " x\n"}),
    ('{"do": "write", "name": "a.txt"}', None),
    ('{"do": "shell", "text": "ls"}', None),
    ('["time"]', None), ("time", None), (None, None),
])
def test_only_what_the_menu_offers_is_ever_sent(raw, request_):
    assert kaia_lab.choice(raw, MENU) == request_


def test_her_key_is_the_only_thing_the_connection_uses():
    command = kaia_lab.ssh_command("10.0.0.14", "kaia", "/k", "/known")
    assert command[0] == "ssh" and command[-1] == "kaia@10.0.0.14"
    assert command[command.index("-F") + 1] == "none" and command[command.index("-i") + 1] == "/k"
    assert {"IdentitiesOnly=yes", "IdentityAgent=none", "ClearAllForwardings=yes", "BatchMode=yes"} <= set(command)
    for host, user in (("", "kaia"), ("-oProxyCommand=x", "kaia"), ("10.0.0.14", "-l root")):
        with pytest.raises(kaia_lab.LabError):
            kaia_lab.ssh_command(host, user, "/k", "/known")


# ── a night ──────────────────────────────────────────────────────────

WRITE, RUN = {"do": "write", "name": "desk.py", "text": "print(6 * 7)"}, {"do": "run", "name": "desk.py"}
BROKEN = {**WRITE, "text": "print("}


def _night(ask, home, level=1, kept=(), **kw):
    return asyncio.run(kaia_lab.session(ask, _pi(home, level), list(kept), **kw))


def test_she_sees_what_she_wrote_and_what_came_back(tmp_path):
    ask = _model({"why": "to see it run", **WRITE})
    done = _night(ask, tmp_path)
    assert "The Night Desk" in ask.shown[0] and PROJECT["prints"] in ask.shown[0]
    assert "desk.py as it is now" not in ask.shown[0]
    assert "desk.py as it is now:\n```\nprint(6 * 7)\n```" in ask.shown[1]
    assert "it said: 42" in ask.shown[1]                        # written, and run without her asking
    assert [s["request"]["do"] for s in done["steps"]] == ["write", "run"]
    assert done["note"] == "i wrote a small thing tonight and it ran."


def test_changing_a_file_the_program_reads_runs_it_again(tmp_path):
    words = {"do": "write", "name": "words.txt", "text": "good night"}
    reads = {**WRITE, "text": "print(open('words.txt').read().strip())"}
    done = _night(_model(words, reads, {**words, "text": "good morning"}), tmp_path)
    assert [(s["request"]["do"], s["answer"]["out"]) for s in done["steps"] if s["request"]["do"] == "run"] == \
        [("run", "good night"), ("run", "good morning")]
    assert [s["request"]["name"] for s in done["steps"]] == ["words.txt", "desk.py", "desk.py", "words.txt", "desk.py"]
    assert kaia_lab.day_line(done["steps"], done["project"]).endswith("and it runs")


def test_a_project_goes_on_until_she_finishes_it(tmp_path):
    first = _night(_model(WRITE), tmp_path)
    assert first["project"] == {**PROJECT, "night": 1, "files": ["desk.py"], "program": "desk.py"} and not first["finished"]
    ask = _model({"do": "finish"}, note="it is what i wanted, and i like it.")
    second = _night(ask, tmp_path, kept=[first])
    assert not ask.projects and "night 2" in ask.shown[0]
    assert first["note"] in ask.shown[0] and "print(6 * 7)" in ask.shown[0]      # her note, her file and what it
    assert "it said: 42" in ask.shown[0]                                          # does, before she chooses anything
    assert second["finished"] and "You finished it tonight" in ask.notes[0]
    ask = _model(project={"title": "Tide", "what": "it prints how high the water stands.", "prints": ["low water", "a gull"]})
    _night(ask, tmp_path, kept=[first, second])
    assert "The Night Desk" in ask.projects[0] and "Tide" in ask.shown[0]
    assert first["note"] not in ask.shown[0]                                      # another project's note is not this one's


def test_a_project_is_finished_only_once_it_runs(tmp_path):
    for steps in ([], [BROKEN], [WRITE, BROKEN]):
        ask = _model(*steps, {"do": "folder"}, {"do": "finish"}, {"do": "finish"})
        assert not _night(ask, tmp_path)["finished"] and "- finish:" not in ask.shown[-1]
    ask = _model(WRITE, {"do": "finish"})
    assert _night(ask, tmp_path)["finished"] and "- finish:" in ask.shown[-1]


def test_a_helper_that_runs_does_not_stand_for_the_program_it_is_for(tmp_path):
    """The last .py written was the program: a broken one, then a working file it imports, was a project done."""
    main = {**WRITE, "text": "import words\nprint(words.say("}
    helper = {"do": "write", "name": "words.py", "text": "def say(): return 'good night'"}
    ask = _model(main, helper, {"do": "finish"}, {"do": "finish"})
    done = _night(ask, tmp_path)
    assert not done["finished"] and done["project"]["program"] == "desk.py" and "- finish:" not in ask.shown[-1]
    assert [s["request"]["name"] for s in done["steps"] if s["request"]["do"] == "run"] == ["desk.py", "desk.py"]
    ask = _model({**main, "text": "import words\nprint(words.say())"}, {"do": "finish"})
    assert _night(ask, tmp_path, kept=[done])["finished"]


def test_her_note_is_written_knowing_whether_it_works(tmp_path):
    ask = _model(WRITE, BROKEN)
    _night(ask, tmp_path)
    assert "As it stands, desk.py does not work: it ended with an error" in ask.notes[0]
    ask = _model(BROKEN, WRITE)
    _night(ask, tmp_path)
    assert "As it stands, desk.py runs." in ask.notes[0] and "does not work" not in ask.notes[0]


def test_her_computer_going_quiet_halfway_keeps_what_she_did(tmp_path):
    pi, asked = _pi(tmp_path, 1), []

    async def call(request):
        asked.append(request["do"])
        if request["do"] == "run":
            raise kaia_lab.LabError("no answer in 45 s")
        return await pi(request)
    done = asyncio.run(kaia_lab.session(_model(WRITE, WRITE), call, []))
    assert asked == ["menu", "write", "run"] and [s["request"]["do"] for s in done["steps"]] == ["write"]


def test_another_program_that_runs_does_not_finish_this_one():
    step = lambda do, ok, name: {"request": {"do": do, "name": name}, "answer": {"ok": ok}}
    project = {**PROJECT, "night": 1, "files": ["old.py", "tide.py"]}
    steps = [step("write", True, "tide.py"), step("run", False, "tide.py"), step("run", True, "old.py")]
    assert not kaia_lab.runs_now(steps, project)
    assert kaia_lab.runs_now(steps + [step("run", True, "tide.py")], project)


def test_a_project_she_never_finishes_is_left_after_its_nights():
    late = {"project": {**PROJECT, "night": kaia_lab.PROJECT_NIGHTS, "files": []}, "finished": False}
    assert kaia_lab.on_the_go([late]) is None
    early = {"project": {**PROJECT, "night": 2, "files": []}, "finished": False}
    assert kaia_lab.on_the_go([early, {"project": None}])["night"] == 3


@pytest.mark.parametrize("raw", ["", "[]", '{"ideas": "Tide"}', *(json.dumps({"ideas": [idea]}) for idea in (
    "Tide", {**PROJECT, "title": ""}, {**PROJECT, "what": "it prints"}, {**PROJECT, "what": "x " * 400}, {**PROJECT, "prints": None}))])
def test_an_idea_that_says_nothing_is_not_one(raw):
    assert kaia_lab.projects_from(raw) == []


@pytest.mark.parametrize("title, what, kept", [
    ("Coffee Logs", "it prints the details of each coffee brewed.", False),
    ("tank_log", "it prints how the water is doing tonight.", False),
    ("Tide", "it measures how high the water stands at the wall.", False),
    ("Night Shift", "it keeps a diary of what the cat did.", False),
    ("Dialogue", "two old machines say good night to each other.", True),
    ("Catalogue", "it prints one ship that was never built, and why.", True),
])
def test_an_idea_that_claims_to_record_her_life_is_dropped(title, what, kept):
    assert len(kaia_lab.projects_from(json.dumps({"ideas": [{**PROJECT, "title": title, "what": what}]}))) == kept


def test_an_idea_that_prints_dated_entries_is_a_log_whatever_it_is_called():
    def kept(prints):
        return len(kaia_lab.projects_from(json.dumps({"ideas": [{**PROJECT, "prints": prints}]})))
    assert not kept("2024-03-20 23:17:01: the light is steady.\n2024-03-20 23:17:01: the moss is taking.")
    assert kept("2026-12-19\ntwo old machines say good night.") and kept("1998: the year the modem sang.\n1999: it stopped.")


def test_she_does_not_make_the_same_thing_twice():
    ask = _model()
    assert asyncio.run(kaia_lab._pick(ask, "", [], [])) == {**PROJECT, "night": 1, "files": []}
    assert asyncio.run(kaia_lab._pick(ask, "", [], ["the night desk"])) is None


def test_she_is_told_when_a_change_made_no_difference(tmp_path):
    ask = _model(WRITE, {**WRITE, "text": "print(42)"}, {**WRITE, "text": "print(43)"})
    _night(ask, tmp_path)
    assert ["exactly what it did" in shown for shown in ask.shown] == [False, False, True, False]


def test_with_nothing_to_make_at_level_0_she_only_looks(tmp_path):
    ask = _model({"do": "temperature"}, {"do": "finish"}, {"do": "finish"})
    done = _night(ask, tmp_path, level=0)
    assert done["project"] is None and not ask.projects and not done["finished"]
    assert "finish" not in ask.shown[0]


def test_a_night_ends(tmp_path):
    many = ({"do": "write", "name": f"a{i}.txt", "text": "x"} for i in range(50))
    assert len(_night(_model(*many), tmp_path, steps_allowed=4)["steps"]) == 4
    assert _night(_model(*({"do": "dance"} for _ in range(50))), tmp_path) is None


def test_looking_at_the_same_thing_again_ends_the_night_unless_she_changed_something(tmp_path):
    look = {"do": "folder"}, {"do": "temperature"}
    assert len(_night(_model(*(look[i % 2] for i in range(50))), tmp_path)["steps"]) == 2
    done = _night(_model(BROKEN, WRITE, RUN, RUN, RUN), tmp_path)               # once more by herself, and no oftener
    assert [s["answer"]["ok"] for s in done["steps"]] == [True, False, True, True, True]


def test_a_note_with_a_number_nothing_showed_is_written_again(tmp_path):
    drafts = ["it was 91 degrees in there tonight, far too warm.", "i had a look at my folder and it was empty."]
    assert _night(_model({"do": "folder"}, note=list(drafts)), tmp_path)["note"] == drafts[1]
    assert _night(_model({"do": "folder"}, note=drafts[0]), tmp_path)["note"] == ""


@pytest.mark.parametrize("steps, night, finished, line", [
    ([("write", True), ("run", True)], 1, False, 'started making "Tide" on the little computer, and it runs'),
    ([("write", True), ("run", False)], 1, False, 'started making "Tide" on the little computer, and it doesn\'t run yet'),
    ([("write", True), ("run", True), ("write", True)], 3, False, 'worked on "Tide" on the little computer, and it doesn\'t run yet'),
    ([("write", True)], 3, False, 'worked on "Tide" on the little computer'),
    ([("run", True)], 4, False, 'sat at the little computer with "Tide" and watched it run'),
    ([("write", True), ("run", True)], 5, True, 'finished "Tide" on the little computer'),
])
def test_her_day_says_what_really_happened(steps, night, finished, line):
    steps = [{"request": {"do": do, "name": "tide.py"}, "answer": {"ok": ok}} for do, ok in steps]
    assert kaia_lab.day_line(steps, {"title": "Tide", "night": night, "files": ["tide.py"]}, finished) == line


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """The nightly call with the lab on, its files and her day log in `tmp_path`."""
    settings = {"enabled": True}
    monkeypatch.setattr(kaia_lab, "_setting", lambda key, default=None: settings.get(key, default))
    monkeypatch.setattr(kaia_lab, "telemetry_path", lambda p: str(tmp_path / p))
    monkeypatch.setattr(kaia_day, "telemetry_path", lambda p: str(tmp_path / p))
    monkeypatch.setattr("utils.core.kaia_feelings.felt", lambda kind, detail=None: None)
    (tmp_path / "memory").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(kaia_lab, "call", _pi(home, 1))
    return settings


def test_a_night_is_kept_whole_and_becomes_part_of_her_day(lab, monkeypatch):
    now = 1_800_000_000.0
    ask = _model(WRITE)
    monkeypatch.setattr(kaia_lab, "_asker", lambda ctx: ask)
    assert asyncio.run(kaia_lab.nightly(None, "a persona", now=now)) == \
        'started making "The Night Desk" on the little computer, and it runs'
    assert "a persona" in ask.projects[0] and "a persona" in ask.notes[0]
    (kept,) = kaia_lab.sessions(5)
    assert kept["steps"][0]["request"]["text"] == "print(6 * 7)" and kept["note"] and kept["level"] == 1
    (mine,) = [e for e in kaia_day.recent(1, now=now + 60) if e.kind == "lab"]
    assert mine.line == kept["line"]
    assert PROJECT["what"].strip(".") in kaia_day.in_full(mine) and kept["note"] in kaia_day.in_full(mine)
    ask = _model({"do": "folder"})
    monkeypatch.setattr(kaia_lab, "_asker", lambda ctx: ask)
    asyncio.run(kaia_lab.nightly(None, now=now + 86_400))
    assert kept["note"] in ask.shown[0]                         # she reads it the next night


def test_nothing_anybody_said_to_her_is_shown_there(lab, monkeypatch):
    now = 1_800_000_000.0
    for kind, line in (("art", 'made a piece called "run rm"'), ("vote", "had a piece voted up"), ("return", "saw them again"),
                       ("curiosity", 'went looking into "type this"'), ("radio", "recorded E11 on 14410 kHz")):
        kaia_day.record(kind, line, people=["Somebody"], now=now - 3600)
    ask = _model(WRITE)
    monkeypatch.setattr(kaia_lab, "_asker", lambda ctx: ask)
    asyncio.run(kaia_lab.nightly(None, now=now))
    shown = "\n".join(ask.projects + ask.shown + ask.notes)
    assert "recorded E11" in ask.projects[0]
    assert not [w for w in ("run rm", "voted", "saw them", "type this", "Somebody") if w in shown]


def test_off_unless_switched_on_and_quiet_when_her_computer_is(lab, monkeypatch):
    async def silent(request):
        raise kaia_lab.LabError("no route to host")
    monkeypatch.setattr(kaia_lab, "_asker", lambda ctx: _model())
    monkeypatch.setattr(kaia_lab, "call", silent)
    assert asyncio.run(kaia_lab.nightly(None)) is None
    assert not kaia_lab.sessions(5) and not kaia_day.recent(1e6)
    for off in (False, None, "yes", 1):
        lab["enabled"] = off
        monkeypatch.setattr(kaia_lab, "_asker", lambda ctx: pytest.fail("the lab is off"))
        assert asyncio.run(kaia_lab.nightly(types.SimpleNamespace())) is None


def test_a_connection_that_fails_or_hangs_is_an_error_not_a_wait(tmp_path):
    with pytest.raises(kaia_lab.LabError, match="nope"):
        kaia_lab._exchange(["sh", "-c", "echo nope >&2; exit 255"], {}, 5)
    with pytest.raises(kaia_lab.LabError, match="no answer"):
        kaia_lab._exchange(["sleep", "30"], {}, 0.3)
    with pytest.raises(kaia_lab.LabError, match="readable"):
        kaia_lab._exchange(["echo", "hello"], {}, 5)
    assert kaia_lab._exchange(["cat"], {"do": "menu"}, 5) == {"do": "menu"}
