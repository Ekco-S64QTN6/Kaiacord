"""One person, one directory.

A Discord directory is named `<display name>_<id>`, and display names change.
One person had three directories and a rename started a fresh history each time.
"""
import pathlib
from pathlib import Path

import pytest


# ── One person, one directory ────────────────────────────────────────

def test_a_rename_does_not_start_a_new_history(tmp_path):
    """`galadriel`, `Jimjam` and `Jimjam_the_applauded` were the same id."""
    from utils.core.kaia_rag_persistence import RAGPersistenceMixin as P
    from utils.infrastructure.monitoring.telemetry_paths import corpus_dir

    # corpus_dir redirects writes under pytest, so the fixture has to build the
    # tree where the code will actually look.
    base = pathlib.Path(corpus_dir(str(tmp_path))) / "user_logs"
    (base / "OldName_12345").mkdir(parents=True)
    (base / "OldName_12345" / "interactions_20260101.md").write_text("hi", encoding="utf-8")

    p = P.__new__(P)
    p.knowledge_base_dir = str(tmp_path)
    assert p._existing_dir_for_id("12345") == "OldName_12345"
    assert p._existing_dir_for_id("99999") is None


def test_the_fullest_directory_wins(tmp_path):
    from utils.core.kaia_rag_persistence import RAGPersistenceMixin as P
    from utils.infrastructure.monitoring.telemetry_paths import corpus_dir
    base = pathlib.Path(corpus_dir(str(tmp_path))) / "user_logs"
    for name, n in (("Thin_1", 1), ("Fat_1", 5)):
        (base / name).mkdir(parents=True)
        for i in range(n):
            (base / name / f"f{i}.md").write_text("x", encoding="utf-8")
    p = P.__new__(P)
    p.knowledge_base_dir = str(tmp_path)
    assert p._existing_dir_for_id("1") == "Fat_1"


def test_no_discord_id_has_two_directories():
    logs = Path("knowledge_base/user_logs")
    if not logs.exists():
        pytest.skip("no corpus")
    seen = {}
    for d in logs.iterdir():
        if not d.is_dir() or "_" not in d.name:
            continue
        uid = d.name.rsplit("_", 1)[-1]
        if not uid.isdigit():
            continue
        seen.setdefault(uid, []).append(d.name)
    split = {k: v for k, v in seen.items() if len(v) > 1}
    assert not split, f"one person across several directories: {split}"
