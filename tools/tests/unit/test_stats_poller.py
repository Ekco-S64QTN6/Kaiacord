"""The dashboard names the model that is on the card, whichever of hers it is."""
import io
import json
import types

import pytest

from utils.infrastructure.monitoring import stats_poller as sp


@pytest.mark.parametrize("on_card, active", [
    ("kaia-lora:latest", "kaia-lora"),
    ("gemma3:12b", "gemma3:12b"),
])
def test_the_model_that_writes_her_replies_is_a_model_of_hers(monkeypatch, on_card, active):
    """Only the chat model was looked for, so with her replies model on the card
    the panel read "gemma3 (off)" and "Active (VRAM high)"."""
    import urllib.request
    from utils.infrastructure.system import yaml_config
    monkeypatch.setattr(yaml_config, "config", types.SimpleNamespace(
        chat_model="gemma3:12b", replies_model="kaia-lora", embedding_model="nomic-embed-text-cpu"))
    loaded = {"models": [{"name": on_card, "size": 8 * 1024**3, "size_vram": 8 * 1024**3}]}
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: io.BytesIO(json.dumps(loaded).encode()))
    poller = sp.RealTimeStatsPoller()
    assert poller.stats["active_model"] == active
    assert poller.stats["ollama_models"] == [f"{on_card.split(':')[0]} 8.0G (VRAM)"]
