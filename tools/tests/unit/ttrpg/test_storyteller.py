"""The game's prose comes from the model already on the card, and a scene that can't be
written never takes the rest of the turn with it."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils.ttrpg import storyteller


class Missing(Exception):
    """What Ollama's client raises for a model it hasn't got."""
    status_code = 404

    def __str__(self):
        return "model 'kaia-lora' not found (status code: 404)"


def _ctx(answer):
    asked = []

    async def chat(**kwargs):
        asked.append(kwargs)
        got = answer(kwargs["model"])
        if isinstance(got, Exception):
            raise got
        return {"message": {"content": got}}

    return SimpleNamespace(ollama_client=SimpleNamespace(chat=chat)), asked


@pytest.fixture(autouse=True)
def _two_models(monkeypatch):
    from utils.infrastructure.system.yaml_config import config
    get = config.get_path
    named = {"models.chat": "gemma3:12b", "models.replies": "kaia-lora"}
    monkeypatch.setattr(config, "get_path", lambda key, default=None: named.get(key) or get(key, default))


def _tell(ctx, **kw):
    return asyncio.run(storyteller.tell(ctx, [{"role": "user", "content": "go"}], task="rpg_test", num_predict=50, **kw))


def test_a_scene_is_told_by_the_model_that_writes_her_replies():
    ctx, asked = _ctx(lambda model: "mira wipes the counter and nods at the empty stool by the hearth. the fire is lo")
    assert _tell(ctx) == "mira wipes the counter and nods at the empty stool by the hearth."
    assert asked[0]["model"] == "kaia-lora" and asked[0]["keep_alive"] == -1
    assert asked[0]["options"]["num_predict"] == 50 and "num_ctx" in asked[0]["options"]


def test_the_chat_model_stands_in_for_one_that_is_gone():
    ctx, asked = _ctx(lambda model: Missing() if model == "kaia-lora" else "the inn is quiet.")
    assert _tell(ctx) == "the inn is quiet."
    assert [a["model"] for a in asked] == ["kaia-lora", "gemma3:12b"]


@pytest.mark.parametrize("trouble", [asyncio.TimeoutError(), RuntimeError("llama-server startup failed"), ""])
def test_a_scene_that_cant_be_written_is_no_words_and_no_second_model(trouble):
    ctx, asked = _ctx(lambda model: trouble)
    assert _tell(ctx) == ""
    assert len(asked) == 1


def test_nothing_in_the_game_asks_the_chat_model():
    """One line naming it swaps the model under a player, and back under the next person."""
    game = Path(storyteller.__file__).parent
    assert not [p.name for p in game.glob("*.py") if "chat_model" in p.read_text(encoding="utf-8")]


def _channel(sent):
    class Typing:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

    async def send(content=None, *, embed=None, view=None):
        sent.append((embed, view))

    return SimpleNamespace(send=send, typing=Typing, id=1)


def test_a_quest_can_be_taken_when_the_model_is_down(monkeypatch):
    from utils.ttrpg import rpg_social_handler as social
    sheet = {"user_id": "42", "character_name": "Ash", "class": "ranger", "level": 15, "location": "oakhaven",
             "inventory": [], "active_quests": [], "completed_quests": [], "stats": {}, "xp": 0, "gil": 0,
             "hp": {"current": 10, "max": 10}}

    async def load(uid):
        return sheet

    async def save(saved):
        return None

    async def silent(*args, **kwargs):
        return ""

    monkeypatch.setattr(social, "load", load)
    monkeypatch.setattr(social, "save", save)
    monkeypatch.setattr(social, "tell", silent)
    sent = []
    asyncio.run(social._handle_talk(None, SimpleNamespace(channel=_channel(sent)), None, "elara", "42", "Ash", False))
    embed, view = sent[-1]
    assert "Elara" in embed.title and "no words" in embed.description
    assert any("Ask about" in (b.label or "") for b in view.children)


def test_a_place_nobody_could_tell_is_shown_as_written_down(monkeypatch):
    from utils.ttrpg import rpg_navigation_handler as nav
    from utils.ttrpg.world import LOCATION_DATA
    sheet = {"user_id": "42", "character_name": "Ash", "class": "ranger", "location": "oakhaven", "inventory": []}

    async def load(uid):
        return sheet

    async def silent(*args, **kwargs):
        return ""

    monkeypatch.setattr(nav, "tell", silent)
    monkeypatch.setattr(nav, "RPGFullLocationView", lambda *a, **k: None)
    sent = []
    asyncio.run(nav._handle_look(None, SimpleNamespace(channel=_channel(sent)), None, "", "42", "Ash", False,
                                 load_character=load, save_character=None))
    assert sent[-1][0].description == f"*{LOCATION_DATA['oakhaven']['short']}*"


def test_a_scene_is_told_a_players_pronouns():
    from utils.ttrpg.npc_registry import get_npc
    from utils.ttrpg.rpg_prompt_builder import build_look_prompt, build_npc_prompt
    sheet = {"character_name": "Zed", "class": "ranger", "level": 3}
    for npc in ("mira", "caelindra"):
        assert "Zed's pronouns" in build_npc_prompt(sheet, get_npc(npc), "hello", {})
    assert "they/them" in build_look_prompt(sheet, "Oakhaven", "a village", "quiet")
