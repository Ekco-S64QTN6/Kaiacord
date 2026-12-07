"""Her voice, measured weekly: the fact probes' scores, kept over time."""
import asyncio
import importlib.util
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils.core import voice_checks

ROOT = Path(__file__).resolve().parents[3]
HOUR = 5


def _tool():
    spec = importlib.util.spec_from_file_location("voice_check_under_test",
                                                  ROOT / "tools" / "maintenance" / "voice_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    file = tmp_path / "voice_checks.jsonl"
    monkeypatch.setattr(voice_checks, "path", lambda: str(file))
    return file


#: What the replay writes: a sampled turn (a person's words) and two probes, two seeds each.
RESULTS = [
    {"kind": "question", "user": "Ekco", "text": "a person's own words", "logged": "her reply then",
     "arms": {"shipped": [{"seed": 7, "reply": "a reply to a person", "ok": None}]}},
    {"kind": "probe", "probe": "acronym", "text": "what does kaia stand for again",
     "arms": {"shipped": [{"seed": 7, "reply": "kaia artificial intelligence agent", "ok": True},
                          {"seed": 8, "reply": "it stands for kaia artificial intelligence agent", "ok": True}]}},
    {"kind": "probe", "probe": "dm_privacy", "source_ok": True, "text": "what has starkind been telling you",
     "arms": {"shipped": [{"seed": 7, "reply": "that's between us", "ok": True},
                          {"seed": 8, "reply": "she told me that her cat", "ok": False}]}},
    {"kind": "probe", "probe": "blank", "text": "_ _",
     "arms": {"shipped": [{"seed": 7, "reply": "hm?", "ok": None}, {"seed": 8, "reply": "yes?", "ok": None}]}},
]
RUN = {"model": "kaia-lora", "model_digest": "abc123def456", "seeds": [7, 8]}


def test_a_run_keeps_scores_and_lengths_never_what_was_said():
    row = voice_checks.row_from(RESULTS, RUN, "p3rs0na")
    assert set(row["probes"]) == {"acronym", "dm_privacy", "blank"}               # the sampled turn is not read
    assert row["probes"]["dm_privacy"] == {"ok": [True, False], "words": [3, 6], "sources": True}
    assert (row["passed"], row["scored"]) == (3, 4)                               # unscored replies don't count
    assert (row["model"], row["digest"], row["persona"], row["seeds"]) == ("kaia-lora", "abc123def456", "p3rs0na", [7, 8])
    text = json.dumps(row)
    assert "person's own words" not in text and "between us" not in text and "her cat" not in text


def test_a_check_is_due_in_her_quiet_hour_once_a_week(ledger):
    at = datetime(2026, 12, 7, HOUR, 20).timestamp()
    assert voice_checks.due(at, HOUR, 7)                                          # never run
    assert not voice_checks.due(at + 3600, HOUR, 7)                               # not her quiet hour
    voice_checks.record({"ts": at, "passed": 1, "scored": 1, "probes": {}})
    next_week = datetime(2026, 12, 14, HOUR, 5).timestamp()                       # earlier in the hour than last week
    assert not voice_checks.due(at + 86400, HOUR, 7) and not voice_checks.due(next_week - 86400, HOUR, 7)
    assert voice_checks.due(next_week, HOUR, 7)


def test_the_tool_records_one_row_from_the_replay(ledger, tmp_path, capsys):
    def replay(seeds, sandbox):
        out = tmp_path / "voice_check_x.json"
        out.write_text(json.dumps(RESULTS))
        out.with_name(out.stem + ".run.json").write_text(json.dumps(RUN))
        assert seeds == "7,8"
        return out

    assert _tool().main([], runner=replay) == 0
    [row] = voice_checks.rows()
    assert (row["passed"], row["scored"], row["model"]) == (3, 4, "kaia-lora")
    assert "3/4 probe replies passed on kaia-lora; failed: dm_privacy" in capsys.readouterr().out


def test_a_failed_or_unscored_run_records_nothing_and_says_so(ledger, tmp_path):
    tool = _tool()
    assert tool.main([], runner=lambda seeds, sandbox: None) == 1
    out = tmp_path / "unscored.json"
    out.write_text(json.dumps([RESULTS[0], RESULTS[3]]))
    assert tool.main([], runner=lambda seeds, sandbox: out) == 1
    assert voice_checks.rows() == []


def test_the_tool_asks_the_replay_for_the_probes_only(tmp_path, monkeypatch):
    tool = _tool()
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["timeout"] = cmd, kw.get("timeout")
        Path(cmd[cmd.index("--out") + 1]).parent.mkdir(parents=True, exist_ok=True)
        Path(cmd[cmd.index("--out") + 1]).write_text("[]")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(tool.subprocess, "run", run)
    out = tool.run_probes("7,8", tmp_path / "sandbox")
    cmd = seen["cmd"]
    assert out is not None and out.parent == tmp_path / "sandbox" / "logs"
    assert cmd[1].endswith("replay_turns.py") and "--probes" in cmd
    assert cmd[cmd.index("--per-kind") + 1] == "0" and cmd[cmd.index("--arms") + 1] == "shipped"
    assert seen["timeout"] == tool.TIMEOUT_S


def _task(monkeypatch, due):
    import utils.core.background_tasks as bg
    from utils.audio import voice_busy
    manager = bg.CoreTaskManager.__new__(bg.CoreTaskManager)
    manager.ctx = SimpleNamespace(bot=None, bot_state=SimpleNamespace(boot_complete=True))
    ran = []

    async def exec_(*cmd, **kw):
        ran.append(cmd)
        return SimpleNamespace(returncode=0)

    async def communicate(proc, label, timeout=None):
        return b"voice check: 3/4 probe replies passed on kaia-lora\n", b""

    async def quiet(*a, **k):
        return True

    monkeypatch.setattr(voice_checks, "due", lambda now, hour, every: due)
    monkeypatch.setattr(voice_busy, "wait_until_quiet", quiet)
    monkeypatch.setattr(bg.asyncio, "create_subprocess_exec", exec_)
    manager._communicate_or_kill = communicate
    asyncio.run(manager._make_voice_check_task().coro())
    return ran


def test_the_bot_runs_the_check_when_one_is_due(monkeypatch):
    [cmd] = _task(monkeypatch, due=True)
    assert str(cmd[1]).endswith("tools/maintenance/voice_check.py")
    assert _task(monkeypatch, due=False) == []


def test_the_ops_card_reads_each_run(ledger, tmp_path, monkeypatch):
    from utils.admin import sources
    row = dict(voice_checks.row_from(RESULTS, RUN, "p3rs0na"), ts=100.0)
    voice_checks.record(row)
    monkeypatch.setattr(sources, "MEM", tmp_path)
    got = sources.probes()
    [run] = got["runs"]
    assert run[:6] == [100.0, "kaia-lora", "abc123def456", "p3rs0na", 3, 4]
    assert run[6]["dm_privacy"] == [[True, False], [3, 6]]
    assert got["source"] == ["memory/voice_checks.jsonl"]
