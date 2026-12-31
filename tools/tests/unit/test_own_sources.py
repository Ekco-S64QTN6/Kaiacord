"""What the whole-tree tests read: our own files, all of them, and nobody else's."""
import subprocess
from pathlib import Path

import pytest

from tools.tests.own_sources import python_files

ROOT = Path(__file__).resolve().parents[3]


def test_other_programs_are_not_walked_into(tmp_path):
    for name in ("mine.py", "sub/also_mine.py", "venv/lib/a.py", "venv-gemma4/lib/b.py", "llama.cpp/c.py",
                 "llama.cpp-gemma4/tools/d.py", "base-models/e.py", "notes.txt"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("")
    assert [str(p.relative_to(tmp_path)) for p in python_files(tmp_path)] == ["mine.py", "sub/also_mine.py"]


def test_no_tracked_file_is_left_out():
    listed = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True)
    if listed.returncode:
        pytest.skip("not a git checkout")
    tops = ("utils", "tools", "finetune", "scripts")
    tracked = {f for f in listed.stdout.split() if f.split("/")[0] in tops and (ROOT / f).exists()}
    assert tracked <= {str(p.relative_to(ROOT)) for top in tops for p in python_files(ROOT / top)}
