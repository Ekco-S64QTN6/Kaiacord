"""Dated copies: whole, read back, shared where nothing changed, thinned by age,
and never made on a disk that isn't there."""
import errno
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timedelta

import pytest

from utils.core import dated_copies as dc

pytestmark = pytest.mark.skipif(not shutil.which("rsync"), reason="rsync isn't installed")
DAY = 86400


def at(day, hour=7):
    return datetime(2026, 12, day, hour).timestamp()


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "bot"
    for name, text in {
        "memory/bot_state.json": "{}", "memory/beliefs.json": "[1]", "memory/anchors.json": "[]",
        "memory/desires.test.json": "x", "memory/a.lock": "", "memory/dm_logs/1.md": "private",
        "memory/records/graph.json": "{}", "memory/records/transitions.jsonl": "{}", "memory/records/stems/a.flac": "big", "memory/rag_storage/dream_history.json": "{}",
        "memory/rag_storage/logs/index.bin": "big", "knowledge_base/kaia_persona.md": "she", "memory/state/x.json": "{}",
        "knowledge_base/user_logs/Ekco_1/2026-12.md": "hello " * 200, "finetune/dataset/crafted.jsonl": "{}",
        "finetune/output/kaia_lora_serving_r10/adapter_model.safetensors": "weights",
        "finetune/output/kaia_lora_serving_r10/kaia.gguf": "big", "finetune/output/kaia_merged/model.bin": "big",
        "docs/reports/history.md": "then", "config/kaia.yaml": "a: 1", ".env": "TOKEN=1",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    db = sqlite3.connect(root / "memory" / "ledger.sqlite3")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE heard (what TEXT)")
    db.execute("INSERT INTO heard VALUES ('the buzzer')")
    db.commit()                                              # still open, as the bot has it
    (tmp_path / "disk").mkdir()
    yield root, tmp_path / "disk"
    db.close()


def test_a_copy_holds_what_cannot_be_rebuilt_and_nothing_else(home):
    root, disk = home
    said, look = dc.run(str(disk), root=root, now=at(1))
    got = disk / "2026-12-01"
    held = {str(p.relative_to(got)) for p in got.rglob("*") if p.is_file()}
    assert held == {
        "memory/bot_state.json", "memory/beliefs.json", "memory/anchors.json", "memory/dm_logs/1.md", "memory/state/x.json",
        "memory/records/graph.json", "memory/records/transitions.jsonl", "memory/rag_storage/dream_history.json", "memory/ledger.sqlite3",
        "knowledge_base/kaia_persona.md", "knowledge_base/user_logs/Ekco_1/2026-12.md", "finetune/dataset/crafted.jsonl",
        "finetune/output/kaia_lora_serving_r10/adapter_model.safetensors", "docs/reports/history.md", "config/kaia.yaml"}
    assert sqlite3.connect(got / "memory/ledger.sqlite3").execute("SELECT what FROM heard").fetchall() == [("the buzzer",)]
    assert "15 files" in said and look == [] and got.stat().st_mode & 0o077 == 0


def test_an_older_version_stays_beside_the_new_one(home):
    root, disk = home
    dc.run(str(disk), root=root, now=at(1))
    (root / "memory/beliefs.json").write_text("[2, 2]")
    dc.run(str(disk), root=root, now=at(2))
    first, second = disk / "2026-12-01", disk / "2026-12-02"
    assert (first / "memory/beliefs.json").read_text() == "[1]" and (second / "memory/beliefs.json").read_text() == "[2, 2]"
    same = "knowledge_base/kaia_persona.md"
    assert os.path.samefile(first / same, second / same)                       # stored once


def test_a_disk_that_is_not_there_is_refused_and_no_folder_made(home, tmp_path):
    root, _ = home
    with pytest.raises(dc.NotCopied, match="isn't there"):
        dc.run(str(tmp_path / "unplugged" / "copies"), root=root)
    assert not (tmp_path / "unplugged").exists()
    with pytest.raises(dc.NotCopied):
        dc.run("", root=root)


def test_a_disk_that_mounts_on_use_and_is_unplugged_is_a_disk_that_is_not_there(home, monkeypatch):
    """Asking an automount for a folder on a missing drive raises; it doesn't answer False."""
    root, disk = home
    real = dc.Path.is_dir
    monkeypatch.setattr(dc.Path, "is_dir", lambda self, **k: (_ for _ in ()).throw(OSError(errno.ENODEV, "No such device"))
                        if self == disk else real(self, **k))
    with pytest.raises(dc.NotCopied, match="isn't there"):
        dc.run(str(disk), root=root, now=at(1))


def test_a_disk_that_fills_up_or_goes_read_only_is_no_copy_and_not_a_crash(home, monkeypatch):
    root, disk = home
    dc.run(str(disk), root=root, now=at(1))

    def full(self, *a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(dc.Path, "mkdir", full)
    with pytest.raises(dc.NotCopied, match="No space left"):
        dc.run(str(disk), root=root, now=at(2))
    assert dc.copies(disk) == ["2026-12-01"]


def test_a_copy_that_would_miss_her_persona_gets_no_date(home):
    root, disk = home
    (root / "knowledge_base/kaia_persona.md").unlink()
    with pytest.raises(dc.NotCopied, match="kaia_persona"):
        dc.run(str(disk), root=root, now=at(1))
    assert dc.copies(disk) == []


def test_a_file_that_reads_back_wrong_gets_no_date(home, monkeypatch):
    root, disk = home
    dc.run(str(disk), root=root, now=at(1))
    real = dc._rsync

    def spoil(src, into, before):
        real(src, into, before)
        path = into / "memory/beliefs.json"
        when = path.stat()
        path.unlink()
        path.write_text("[9]")
        os.utime(path, ns=(when.st_atime_ns, when.st_mtime_ns))
    monkeypatch.setattr(dc, "_rsync", spoil)
    with pytest.raises(dc.NotCopied, match="beliefs.json"):
        dc.run(str(disk), root=root, now=at(2))
    assert dc.copies(disk) == ["2026-12-01"]
    monkeypatch.undo()
    dc.run(str(disk), root=root, now=at(2))                                     # and the leftovers don't stop the next
    assert dc.copies(disk) == ["2026-12-01", "2026-12-02"] and not (disk / ".partial").exists()


def test_a_folder_that_lost_a_lot_is_said(home):
    root, disk = home
    dc.run(str(disk), root=root, now=at(1))
    (root / "knowledge_base/user_logs/Ekco_1/2026-12.md").write_text("hello")
    [line] = dc.run(str(disk), root=root, now=at(2))[1]
    assert "user_logs" in line and "2026-12-01" in line


def test_copies_something_else_deleted_are_said(home):
    root, disk = home
    for day in (1, 2):
        dc.keep_stamp(True, dc.run(str(disk), root=root, now=at(day))[0], str(disk), root=root, now=at(day))
    shutil.rmtree(disk / "2026-12-01")
    look = dc.run(str(disk), root=root, now=at(3))[1]
    assert any("gone" in line for line in look)


def test_the_same_day_twice_is_one_copy_and_the_newer(home):
    root, disk = home
    dc.run(str(disk), root=root, now=at(1))
    (root / "memory/beliefs.json").write_text("[3, 3]")
    dc.run(str(disk), root=root, now=at(1, 9))
    assert dc.copies(disk) == ["2026-12-01"] and (disk / "2026-12-01/memory/beliefs.json").read_text() == "[3, 3]"


def test_a_replacement_that_fails_leaves_the_copy_it_was_to_replace(home, monkeypatch):
    """The good copy was set aside, the new one failed to take its name, and the
    next run cleared both away."""
    root, disk = home
    dc.run(str(disk), root=root, now=at(1))
    rename = dc.Path.rename

    def full(self, target):
        if self.name == ".partial":
            raise OSError(errno.ENOSPC, "No space left on device")
        return rename(self, target)
    monkeypatch.setattr(dc.Path, "rename", full)
    with pytest.raises(dc.NotCopied):
        dc.run(str(disk), root=root, now=at(1, 9))
    assert dc.copies(disk) == ["2026-12-01"]
    monkeypatch.undo()

    (disk / "2026-12-01").rename(disk / ".replaced.2026-12-01")      # the power went at that moment
    dc.run(str(disk), root=root, now=at(2))
    assert dc.copies(disk) == ["2026-12-01", "2026-12-02"]
    assert not list(disk.glob(".replaced*"))


def test_what_is_not_a_copy_is_never_dropped(home):
    root, disk = home
    (disk / "photos").mkdir()
    (disk / "2026-11-01 kept by hand").mkdir()
    for day in range(1, 5):
        dc.run(str(disk), daily=2, weekly=0, monthly=0, root=root, now=at(day))
    assert dc.copies(disk) == ["2026-12-03", "2026-12-04"]
    assert (disk / "photos").is_dir() and (disk / "2026-11-01 kept by hand").is_dir()


def test_a_year_thins_out_to_days_weeks_and_months():
    names: list = []
    start = datetime(2026, 1, 1)
    for n in range(365):
        names.append((start + timedelta(days=n)).date().isoformat())
        names = [x for x in names if x not in dc.to_drop(names, 7, 4, 6)]
    assert names[-7:] == [f"2026-12-{d}" for d in range(25, 32)]
    assert [n[:7] for n in names if n < "2026-12-01"] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    assert len(names) <= 17


def test_once_a_day_whether_or_not_it_worked(home):
    root, disk = home
    assert not dc.due(6, now=at(1, 5), root=root) and dc.due(6, now=at(1, 6), root=root)
    dc.keep_stamp(False, "no disk", str(disk), root=root, now=at(1, 6))
    assert not dc.due(6, now=at(1, 7), root=root) and dc.due(6, now=at(2, 6), root=root)
    assert json.loads((root / dc.STAMP).read_text())["ok"] is False


def test_a_mirror_that_leaves_the_folder_out_does_not_delete_it(home):
    """The rule the owner's full backup needs: an excluded folder survives --delete."""
    root, disk = home
    (disk / "kaia-copies" / "2026-12-01").mkdir(parents=True)
    mirror = ["rsync", "-a", "--delete-after", f"{root}/", f"{disk}/"]
    subprocess.run([*mirror[:3], "--exclude=/kaia-copies", *mirror[3:]], check=True)
    assert (disk / "kaia-copies" / "2026-12-01").is_dir()
    subprocess.run(mirror, check=True)
    assert not (disk / "kaia-copies").exists()


@pytest.mark.parametrize("flush", [1, 2])
def test_a_copy_the_disk_did_not_take_replaces_nothing(home, monkeypatch, flush):
    """`sync` could fail and the copy was still given its date and the older ones thinned out."""
    root, disk = home
    for day in (1, 2):
        dc.run(str(disk), root=root, now=at(day))
    before = {d: sorted(str(p.relative_to(disk / d)) for p in (disk / d).rglob("*")) for d in dc.copies(disk)}
    real, calls = subprocess.run, []

    def run(cmd, *a, **k):
        if cmd[0] == "sync":
            calls.append(cmd)
            if len(calls) == flush:
                if k.get("check"):
                    raise subprocess.CalledProcessError(1, cmd)
                return subprocess.CompletedProcess(cmd, 1)
        return real(cmd, *a, **k)
    monkeypatch.setattr(dc.subprocess, "run", run)
    (root / "memory/beliefs.json").write_text("[1, 2]")
    with pytest.raises(dc.NotCopied, match="CalledProcessError"):
        dc.run(str(disk), daily=1, weekly=0, monthly=0, root=root, now=at(3))
    for day, files in before.items():
        assert sorted(str(p.relative_to(disk / day)) for p in (disk / day).rglob("*")) == files
    if flush == 1:
        assert "2026-12-03" not in dc.copies(disk)
