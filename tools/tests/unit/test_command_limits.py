"""Per-person limits on commands that fetch or file things."""
import pytest


def test_download_limit_counts_per_person_and_spares_the_owner(monkeypatch):
    import types
    from utils.commands import download_handler as dh
    from utils.infrastructure.system.yaml_config import config
    dh._added_today.clear()
    dh._added_day = ""
    monkeypatch.setattr(config, "get", lambda k, d=None: 2 if k == "download.max_per_user_per_day" else d)
    owner_ids = {"900"}
    monkeypatch.setattr(config, "is_owner", lambda n, dn, uid: uid in owner_ids)
    person = types.SimpleNamespace(author=types.SimpleNamespace(name="p", display_name="P", id=1))
    boss = types.SimpleNamespace(author=types.SimpleNamespace(name="o", display_name="O", id=900))
    assert dh._daily_limit_reached(person, "1") is False
    dh._note_added("1"); dh._note_added("1")
    assert dh._daily_limit_reached(person, "1") is True
    assert dh._daily_limit_reached(types.SimpleNamespace(author=types.SimpleNamespace(name="q", display_name="Q", id=2)), "2") is False
    for _ in range(5):
        dh._note_added("900")
    assert dh._daily_limit_reached(boss, "900") is False
    dh._added_today.clear()


def test_a_bad_config_reload_leaves_the_running_config_alone(monkeypatch):
    from utils.infrastructure.system import yaml_config
    cfg = yaml_config.YAMLConfig.__new__(yaml_config.YAMLConfig)
    cfg._data = {"keep": "me"}
    monkeypatch.setattr(yaml_config, "load_hierarchical_config", lambda: {"broken": True})
    monkeypatch.setattr(yaml_config, "validate_config", lambda d: (False, ["nope"]))
    with pytest.raises(ValueError):
        cfg.reload()
    assert cfg._data == {"keep": "me"}


def test_a_learned_preference_never_adds_a_length_instruction():
    from utils.core.context_optimizer import PersonalizationEngine
    out = PersonalizationEngine().adapt_prompt("base", {"conciseness": 1.0, "technicality": 0.9})
    assert "short" not in out.lower() and "brevity" not in out.lower()
    assert "Technical depth" in out
