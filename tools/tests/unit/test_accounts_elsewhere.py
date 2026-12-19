"""Someone she knows from the server is not a stranger under their login elsewhere."""
import pytest

from utils.infrastructure.system import yaml_config
from utils.infrastructure.system.bot_state import BotState


@pytest.fixture
def state(monkeypatch):
    real = yaml_config.config.get
    table = {"Social_Twitch_SomeLogin": "7", "social_twitch_gone": "99"}
    monkeypatch.setattr(yaml_config.config, "get",
                        lambda key, default=None: table if key == "people.accounts" else real(key, default))
    s = BotState.__new__(BotState)
    s.relationships = {
        "7": {"display_name": "Starkind", "interaction_count": 900},
        "social_twitch_somelogin": {"display_name": "SomeLogin", "interaction_count": 2},
        "social_twitch_passerby": {"display_name": "Passerby", "interaction_count": 2},
    }
    return s


def test_a_linked_account_is_the_person_she_knows(state):
    line = state.get_stage_injection("social_twitch_somelogin", "SomeLogin")
    assert "SomeLogin is Starkind" in line and "900 exchanges" in line
    assert "don't know" not in line


def test_it_does_not_invite_shared_history_into_a_public_chat(state):
    line = state.get_stage_injection("social_twitch_somelogin", "SomeLogin")
    assert "anyone can read this chat" in line and "shared history" not in line


def test_everyone_else_keeps_their_own_stage(state):
    assert "you don't know Passerby well" in state.get_stage_injection("social_twitch_passerby", "Passerby")
    assert "inner circle" in state.get_stage_injection("7", "Starkind")
    assert "you don't know Gone well" in state.get_stage_injection("social_twitch_gone", "Gone")  # nobody by that id


def test_the_link_writes_nothing(state):
    before = {k: dict(v) for k, v in state.relationships.items()}
    state.get_stage_injection("social_twitch_somelogin", "SomeLogin")
    assert state.relationships == before
