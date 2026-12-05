"""The fine-tune toolchain is pinned, checked before a run and recorded after it."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ft_{name}", ROOT / "finetune" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_package_the_pipeline_imports_is_pinned_exactly():
    hw = _load("02_check_hardware")
    pins = hw.pinned_versions()
    for name in ("unsloth", "unsloth_zoo", "torch", "transformers", "trl", "peft",
                 "datasets", "accelerate", "bitsandbytes"):
        assert pins.get(name), f"{name} is not pinned in finetune/requirements.txt"
    assert "git+" not in (ROOT / "finetune" / "requirements.txt").read_text()


def test_a_toolchain_that_differs_from_the_pins_is_reported():
    hw = _load("02_check_hardware")
    pins = {"trl": "0.24.0", "peft": "0.18.1", "torch": "2.10.0"}
    have = {"trl": "0.25.0", "peft": "0.18.1"}
    assert hw.version_mismatches(pins, have.get) == [
        "trl 0.25.0 (pinned 0.24.0)", "torch not installed (pinned 2.10.0)"]


def test_the_runtime_requirements_do_not_carry_the_gpu_toolchain():
    runtime = (ROOT / "requirements.txt").read_text().lower()
    for name in ("unsloth", "bitsandbytes", "trl==", "peft=="):
        assert name not in runtime


def test_the_served_model_keeps_the_vision_projector():
    """A merge without it makes a text-only model that answers pictures blind."""
    export = (ROOT / "finetune" / "04_merge_export.py").read_text(encoding="utf-8")
    modelfile = (ROOT / "finetune" / "Modelfile").read_text(encoding="utf-8")
    assert '"--mmproj"' in export
    froms = [line.split()[1] for line in modelfile.splitlines() if line.startswith("FROM ")]
    assert froms == ["./output/kaia_merged/kaia_merged.Q4_K_M.gguf", "./output/kaia_merged/mmproj.gguf"]
    assert all(name.rsplit("/", 1)[1] in export for name in froms)


def test_the_lora_keeps_the_budget_of_the_model_it_was_trained_from():
    from utils.core.context_optimizer import ratio_model

    assert ratio_model("kaia-lora") == "gemma3:12b"
    assert ratio_model("kaia-lora:latest") == "gemma3:12b"
    assert ratio_model("kaia-lora:v2") == "gemma3:12b"
    assert ratio_model("gemma3:12b") == "gemma3:12b"
    assert ratio_model("llama3.2") == "llama3.2"


def test_the_served_model_samples_as_stock_does():
    text = (ROOT / "finetune" / "Modelfile").read_text()
    params = {}
    for line in text.splitlines():
        if line.startswith("PARAMETER "):
            _, key, value = line.split(None, 2)
            params.setdefault(key, value)
    assert "num_predict" not in params
    assert "repeat_penalty" not in params
    assert params["top_k"] == "64" and params["top_p"] == "0.95" and params["temperature"] == "1"
