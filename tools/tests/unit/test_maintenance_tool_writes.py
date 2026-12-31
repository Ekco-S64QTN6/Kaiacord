"""Maintenance tools write safely: append lock, atomic documents, repeatable rollups, no refusal replacing a profile."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def test_append_lock_is_the_one_appends_use(tmp_path):
    from utils.core import atomic_write
    log = tmp_path / "interactions.md"
    atomic_write.append_atomic(log, "one\n")
    with atomic_write.append_lock(log):
        assert (tmp_path / ".interactions.md.append.lock").exists()
        assert log.read_text() == "one\n"


def test_a_day_already_in_the_archive_is_not_merged_twice(tmp_path):
    from tools.maintenance.rollup_user_logs import build_archive
    day = tmp_path / "interactions_20260101.md"
    day.write_text("---\ntitle: x\n---\n\n[2026-01-01 10:00:00] A: hello\n", encoding="utf-8")
    first, _ = build_archive("A_1", "202601", [day])
    second, turns = build_archive("A_1", "202601", [day], existing=first)
    assert second.count("hello") == 1 and turns == 1


def test_a_refusal_does_not_replace_a_profile():
    from tools.maintenance.generate_user_profiles import unusable_profile
    assert unusable_profile("I'm sorry, I can't help with that.")
    good = "\n".join(f"## Section {i}\n" + "they talk about boats and ale. " * 8 for i in range(5))
    assert unusable_profile(good) == ""


def test_the_kb_audit_check_ignores_the_metadata_backlog(monkeypatch):
    from collections import Counter
    from tools.maintenance import audit_knowledge_base as akb
    monkeypatch.setattr(akb, "audit", lambda: ({"_backfill_pending": ["x.md"]}, Counter(news=1)))
    monkeypatch.setattr(akb, "KB", Path(__file__).parent)           # exists
    monkeypatch.setattr("sys.argv", ["audit_knowledge_base.py", "--check"])
    assert akb.main() == 0
    monkeypatch.setattr(akb, "audit", lambda: ({"empty_file": ["y.md"]}, Counter(news=1)))
    assert akb.main() == 1


def test_a_consolidated_document_is_written_whole_and_leaves_no_temporary(tmp_path, monkeypatch):
    import yaml
    from tools.maintenance import consolidate_dreams as cd
    monkeypatch.setattr(cd, "OUT", tmp_path / "consolidated")
    path = cd.write_document("books/Dune", "Dune", [("2026-01-01", Path("a.md"), "r")], "word " * 60)
    head = path.read_text(encoding="utf-8").split("---", 2)[1]
    assert yaml.safe_load(head)["consolidated_from"] == 1
    assert [p.name for p in path.parent.iterdir()] == ["Dune.md"]



def test_a_rewrite_never_replaces_a_turn_logged_meanwhile(tmp_path):
    from utils.core import atomic_write
    log = tmp_path / "interactions.md"
    log.write_text("one\n")
    assert atomic_write.rewrite_if_unchanged(log, "one\n", "ONE\n") is True
    assert log.read_text() == "ONE\n"
    atomic_write.append_atomic(log, "two\n")
    assert atomic_write.rewrite_if_unchanged(log, "ONE\n", "stale\n") is False
    assert log.read_text() == "ONE\ntwo\n"


def test_every_tool_that_rewrites_logs_checks_they_have_not_moved():
    for name in ("enrich_metadata", "compact_user_logs", "enrich_kb_metadata", "repair_frontmatter"):
        src = (ROOT / "tools" / "maintenance" / f"{name}.py").read_text()
        assert "rewrite_if_unchanged(" in src and "write_atomic(" not in src, name


def test_pruning_relationship_events_is_refused_while_the_bot_runs(monkeypatch, capsys, tmp_path):
    from tools.maintenance import prune_relationship_events as p
    stored = tmp_path / "1.json"
    stored.write_text('[{"event_type": "friction", "summary": "lovely weather"}]')
    monkeypatch.setattr(p, "RELATIONSHIPS_DIR", tmp_path)
    monkeypatch.setattr(p, "bot_running", lambda: True)
    monkeypatch.setattr("sys.argv", ["prune", "--apply"])
    assert p.main() == 1 and "Stop it first" in capsys.readouterr().err
    assert "lovely weather" in stored.read_text()


def test_the_enrich_tool_refuses_to_run_under_a_test(tmp_path):
    """A child started by a test inherits PYTEST_CURRENT_TEST and must not reach the model or corpus."""
    import os
    import subprocess
    import sys
    corpus = tmp_path / "knowledge_base"
    (corpus / "documents").mkdir(parents=True)
    doc = corpus / "documents" / "Topic - A Page.md"
    doc.write_text("# A page\n\n" + "words " * 400, encoding="utf-8")
    env = dict(os.environ, PYTEST_CURRENT_TEST="x", KAIACORD_LOG_FILE=str(tmp_path / "x.log"))
    run = subprocess.run([sys.executable, str(ROOT / "tools" / "maintenance" / "enrich_metadata.py"),
                          "--apply", "--dir", str(corpus)], capture_output=True, text=True, env=env, timeout=60)
    assert run.returncode == 2 and "refused" in run.stdout
    assert doc.read_text(encoding="utf-8").startswith("# A page")


def test_a_profile_is_written_from_many_days_of_somebody(tmp_path, monkeypatch):
    """It was written from the first 8,000 characters of their newest log: one day of
    somebody who talks a lot, and the start of it."""
    import asyncio
    import sys
    from types import SimpleNamespace
    from tools.maintenance import generate_user_profiles as g
    from utils.infrastructure.gpu import gpu_manager
    folder = tmp_path / "Starkind_5"
    folder.mkdir()

    def day(date, lines):
        return "".join(f"[{date} 10:{n:02d}:00] Starkind: {date} line {n}, {'and so on ' * 30}\n"
                       f"[{date} 10:{n:02d}:30] Kaia: noted.\nand noted again.\n" for n in range(lines))

    (folder / "interactions_202611_archive.md").write_text(
        "# November\n\n" + "".join(day(f"2026-11-{d:02d}", 2) for d in range(1, 31)), encoding="utf-8")
    (folder / "interactions_20261201.md").write_text(day("2026-12-01", 1), encoding="utf-8")
    (folder / "interactions_20261202.md").write_text(day("2026-12-02", 58), encoding="utf-8")
    asked = []

    class Client:
        async def chat(self, **kw):
            asked.append(kw["messages"][0]["content"])
            return {"message": {"content": "## A\n## B\n## C\n" + "they like an old rig. " * 20}}

    async def guard(model_name, coro, **_):
        return await coro()

    monkeypatch.setattr("utils.infrastructure.gpu.model_client.ModelClient", Client)
    monkeypatch.setattr(gpu_manager.gpu_memory_manager, "run_with_gpu_guard", guard)
    assert asyncio.run(g.generate_profile(folder))
    logs = asked[0].split("LOGS:\n", 1)[1].split("\n\nWrite it under", 1)[0]
    days = [f"2026-11-{d:02d}" for d in range(21, 31)] + ["2026-12-01", "2026-12-02"]
    found = [logs.find(f"[{d} ") for d in days]
    assert -1 not in found and found == sorted(found), "the latest twelve days, in order"
    assert "[2026-11-20 " not in logs
    assert "2026-12-02 line 57," in logs, "the end of the longest day, not the start of it"
    assert "and noted again." in logs and len(logs) <= g.PROFILE_CHARS + 100
    quiet = tmp_path / "Lune_7"
    quiet.mkdir()
    (quiet / "interactions_202611_archive.md").write_text(
        "".join(day(f"2026-11-{d:02d}", 1) for d in range(1, 31)), encoding="utf-8")
    assert len(g.latest_days(quiet)) == 30, "twelve short days say little: more of them are read"
    empty = tmp_path / "Nobody_6"
    empty.mkdir()
    assert asyncio.run(g.generate_profile(empty)) is False
