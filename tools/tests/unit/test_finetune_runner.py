"""scripts/run_finetune.sh, run in a scratch tree: a stand-in interpreter and
`ollama` record what they were asked, so nothing is trained, merged or created."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

RECORDER = """#!/bin/sh
echo "$0 $*" >> "{log}"
case "$*" in finetune/03b*) [ -n "$NO_ADAPTER" ] || {{ mkdir -p finetune/output/kaia_lora_serving
    touch -d "+1 minute" finetune/output/kaia_lora_serving/adapter_config.json; }} ;; esac
"""


def _tree(tmp_path: Path) -> tuple[Path, Path, dict]:
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "run_finetune.sh", tmp_path / "scripts" / "run_finetune.sh")
    calls = tmp_path / "calls.log"
    bins = tmp_path / "bin"
    for exe in (tmp_path / "venv" / "bin" / "python3", bins / "ollama"):
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text(RECORDER.format(log=calls))
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    dataset = tmp_path / "finetune" / "dataset"
    dataset.mkdir(parents=True)
    (dataset / "train.jsonl").write_text("")
    merged = tmp_path / "finetune" / "output" / "kaia_merged"
    merged.mkdir(parents=True)
    (merged / "kaia_merged.Q4_K_M.gguf").write_text("")
    env = dict(os.environ, PATH=f"{bins}{os.pathsep}{os.environ['PATH']}")
    return tmp_path / "scripts" / "run_finetune.sh", calls, env


def _run(script: Path, env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_options_after_the_separator_reach_the_trainer(tmp_path):
    script, calls, env = _tree(tmp_path)
    done = _run(script, env, "--serving", "--", "--lr", "1e-4")
    assert done.returncode == 0, done.stdout + done.stderr
    lines = calls.read_text().splitlines()
    trainer = [line for line in lines if "03b_train_serving.py" in line]
    assert trainer and trainer[0].endswith("finetune/03b_train_serving.py --lr 1e-4")
    # The candidate tag, never the served name.
    assert any(line.endswith("ollama create kaia-lora:candidate -f finetune/Modelfile") for line in lines)


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_without_options_the_trainer_gets_none(tmp_path):
    script, calls, env = _tree(tmp_path)
    done = _run(script, env, "--serving")
    assert done.returncode == 0, done.stdout + done.stderr
    trainer = [line for line in calls.read_text().splitlines() if "03b_train_serving.py" in line]
    assert trainer and trainer[0].endswith("finetune/03b_train_serving.py")


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("asked", [["--probe"], ["--stop-at", "50"], ["--stop-at=50"], ["--name", "suffix-1"], ["--help"]])
def test_a_probe_or_a_trial_is_never_merged(tmp_path, asked):
    """An adapter left from an earlier run stood there, and would have become the candidate."""
    script, calls, env = _tree(tmp_path)
    done = _run(script, env, "--serving", "--", *asked)
    assert done.returncode == 0 and "nothing is merged" in done.stdout
    assert "04_merge_export" not in calls.read_text() and "ollama" not in calls.read_text()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_a_trainer_that_wrote_no_adapter_stops_the_pipeline(tmp_path):
    script, calls, env = _tree(tmp_path)
    old = tmp_path / "finetune/output/kaia_lora_serving"
    old.mkdir(parents=True)
    (old / "adapter_config.json").write_text("{}")
    os.utime(old / "adapter_config.json", (1, 1))
    done = _run(script, dict(env, NO_ADAPTER="1"), "--serving")
    assert done.returncode == 1 and "wrote no adapter" in done.stderr
    assert "04_merge_export" not in calls.read_text()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_an_unknown_option_before_the_separator_is_refused(tmp_path):
    script, calls, env = _tree(tmp_path)
    done = _run(script, env, "--lr", "1e-4")
    assert done.returncode == 2
    assert "unknown argument: --lr" in done.stderr
    assert not calls.exists()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_prompts_that_are_not_one_finished_build_are_not_trained_on(tmp_path):
    script, calls, env = _tree(tmp_path)
    python = tmp_path / "venv" / "bin" / "python3"
    python.write_text(python.read_text() + 'case "$*" in *01h_serving_prompts.py*--check*) exit 1 ;; esac\n')
    done = _run(script, env, "--serving")
    assert done.returncode == 1 and "01h_serving_prompts.py --apply" in done.stderr
    assert "03b_train_serving" not in calls.read_text()
