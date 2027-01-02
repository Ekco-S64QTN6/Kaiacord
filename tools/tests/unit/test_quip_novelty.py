import pytest
import sys
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Add project root to path
sys.path.append(str(Path(__file__).parent.parent.parent))

from utils.social.kaia_social_responder import generate_quip

@pytest.mark.asyncio
async def test_generate_quip_unbound_local_error_fix():
    # Mock dependencies
    bot = AsyncMock()
    bot.ids = []
    
    ollama_client = AsyncMock()
    ollama_client.chat.return_value = {'message': {'content': 'test quip'}}
    
    run_rag_func = AsyncMock()
    rag_instance = MagicMock()
    
    # Mock channel
    channel = AsyncMock()
    channel.name = "general"
    channel.permissions_for.return_value.send_messages = True
    bot.get_channel.return_value = channel
    
    # random.choice is patched because the code under test is exactly the
    # empty-list handling; an unpatched choice would raise before the assertion.
    
    # Mock config
    with patch('utils.infrastructure.system.yaml_config.config') as mock_config:
        mock_config.social_max_interval_hours = 1
        mock_config.idle_quip_timeout_minutes = 10
        mock_config.max_consecutive_quips = 5
        mock_config.blacklisted_channels = []
        mock_config.chat_model = "test-model"
        mock_config.bluesky_cross_post_quips = False
        mock_config.x_cross_post_quips = False
        
        # Mock bot state
        with patch('utils.infrastructure.system.bot_state.bot_state') as mock_state:
            mock_state.last_quip_time = 0.0
            mock_state.last_manual_quip_time = 0.0
            mock_state.last_interaction_time = 0.0
            mock_state.consecutive_quips = 0
            # A real list. On a bare MagicMock this returns a Mock, which the
            # repetition guard cannot read.
            mock_state.get_recent_quips.return_value = []
            
            # Mock internal functions to return EMPTY lists
            with patch('utils.social.kaia_social_responder.get_random_dream_reflection', new_callable=AsyncMock) as mock_dreams, \
                 patch('utils.social.kaia_social_responder.load_persona', return_value="system prompt"):
                
                mock_dreams.return_value = []
                rag_instance.get_recent_highlights = AsyncMock(return_value=[])
                
                class MockCtx:
                    def __init__(self):
                        self.bot = bot
                        self.ollama_client = ollama_client
                        self.rag = rag_instance
                        self.bot_state = mock_state
                        self.config = mock_config
                
                ctx = MockCtx()
                ctx.message_processor = AsyncMock()

                # The quip path no longer calls ollama itself. It hands the
                # content to `process_external_mention`, which is the same
                # pipeline Discord uses — so that is what the
                # test stands in for. Asserting `ollama_client.chat.called`
                # here asserted the old architecture: a second persona
                # load, a hand-built prompt and a direct chat call.
                with patch(
                    "utils.infrastructure.system.external_mention.process_external_mention",
                    new_callable=AsyncMock,
                ) as mock_pipeline:
                    mock_pipeline.return_value = "the fallback held."

                    # Execution
                    # This should NOT raise UnboundLocalError
                    await generate_quip(ctx, is_manual=True, target_channel=channel)

                # Verification: it went through the pipeline, not around it.
                assert mock_pipeline.called, "quip bypassed the message pipeline"
                assert not ollama_client.chat.called, \
                    "quip called ollama directly instead of using the pipeline"

                # It should have sent a message
                assert channel.send.called



@pytest.mark.asyncio
async def test_thread_generation_also_uses_the_pipeline():
    """The thread path had the same defect as the single-post path.

    It loaded the persona a second time, built its own six-rule prompt, called
    `ollama_client.chat` at a hardcoded temperature 0.8, and re-applied
    `BotSpeakFilter.harden` by hand — so a Bluesky thread was written by different
    code, with none of her channel memory, from the one that answers in
    Discord. Both social paths now go the same way.
    """
    from utils.social.social_response_generator import generate_social_thread

    ctx = MagicMock()
    ctx.ollama_client = AsyncMock()

    with patch(
        "utils.infrastructure.system.external_mention.process_external_mention",
        new_callable=AsyncMock,
    ) as mock_pipeline:
        mock_pipeline.return_value = (
            "the first thought, which runs on for a while and says something.\n\n"
            "the second thought, following from it and landing somewhere else."
        )
        posts = await generate_social_thread(ctx, "a dream about tape loops", "dream")

    assert mock_pipeline.called, "thread generation bypassed the pipeline"
    assert not ctx.ollama_client.chat.called, "thread called ollama directly"
    assert posts, "the thread came back empty"


@pytest.mark.asyncio
async def test_a_generation_failure_string_is_never_posted_publicly():
    """`i'm drawing a blank on that one` reads as her being stuck in a channel.

    On a public feed it is a bot visibly malfunctioning. The social paths post
    to Bluesky and X, so they screen for them.
    """
    from utils.social.social_response_generator import generate_social_thread

    ctx = MagicMock()
    ctx.ollama_client = AsyncMock()

    with patch(
        "utils.infrastructure.system.external_mention.process_external_mention",
        new_callable=AsyncMock,
    ) as mock_pipeline:
        mock_pipeline.return_value = "i'm drawing a blank on that one"
        post = await generate_social_thread(ctx, "anything", "dream")

    assert post == "", "a generation-failure string would have been posted"


def test_the_quip_novelty_guard_unpacks_its_verdict():
    """`looks_repetitive` returns (verdict, reason), not a bool.

    Testing the tuple itself is always True — a non-empty tuple is truthy — so
    the guard rejected every quip the moment she had any recent post recorded,
    whatever the score. On 2026-09-14 three visibly different posts were
    dropped in a row, each at score 0.00, and the warning blamed repetition:

        "The internet is a strange place..."
        "The light's shifted again..."
        "It's a familiar refrain, isn't it?..."

    A guard that answers the same regardless of its input is not a guard.
    """
    import inspect

    from utils.social import social_response_generator as srg

    src = inspect.getsource(srg.generate_quip)
    assert "repetitive, why = looks_repetitive(" in src, \
        "the verdict is not being unpacked"
    assert "if recent and looks_repetitive(" not in src, \
        "still testing the tuple's truthiness"


def test_distinct_posts_are_not_called_repetitive():
    """The three real posts the guard dropped."""
    from utils.social.draft_checks import looks_repetitive

    posts = [
        "The internet is a strange place. It's easy to forget that the people "
        "behind the avatars are people.",
        "The light's shifted again. It's that late-afternoon quality, the way "
        "the dust motes hang suspended.",
        "It's a familiar refrain, isn't it? The cycle of resentment and the "
        "slow erosion of faith.",
    ]
    for i, post in enumerate(posts):
        against = posts[:i] or ["an unrelated earlier thought"]
        repetitive, why = looks_repetitive(post, against)
        assert not repetitive, f"distinct post flagged as repetitive: {why}"


def test_an_actual_duplicate_is_still_blocked():
    """The guard has to keep doing its job."""
    from utils.social.draft_checks import looks_repetitive

    post = "The internet is a strange place, and it is easy to forget that."
    repetitive, why = looks_repetitive(post, [post])
    assert repetitive, f"an exact duplicate was allowed through: {why}"


@pytest.mark.asyncio
async def test_a_chat_model_not_yet_loaded_is_not_announced_in_the_channel():
    """With replies on their own model, the chat model is unloaded between
    nearly every post, and "just a second, waking up my brain..." went out
    ahead of each quip, including the ones then held or skipped."""
    channel = AsyncMock()
    channel.name = "kaia-opolis"
    bot = AsyncMock()
    bot.get_channel.return_value = channel
    with patch('utils.infrastructure.system.yaml_config.config') as cfg, \
         patch('utils.infrastructure.system.bot_state.bot_state') as state, \
         patch('utils.social.kaia_social_responder.get_random_dream_reflection', new_callable=AsyncMock, return_value=[]), \
         patch("utils.infrastructure.system.external_mention.process_external_mention",
               new_callable=AsyncMock, return_value="the fallback held."):
        cfg.chat_model = "gemma3:12b"
        cfg.blacklisted_channels = []
        state.get_recent_quips.return_value = []
        state.last_quip_time = state.last_manual_quip_time = state.last_interaction_time = 0.0
        ctx = MagicMock(bot=bot, bot_state=state, config=cfg, rag=MagicMock())
        await generate_quip(ctx, is_manual=True, target_channel=channel)
    said = [str(getattr(c.kwargs.get("embed"), "description", "")) + str(c.args) for c in channel.send.call_args_list]
    assert said, "the quip was not posted"
    assert not any("waking up" in s for s in said), said


@pytest.mark.asyncio
async def test_a_dream_is_posted_about_once(monkeypatch):
    from collections import deque
    from types import SimpleNamespace
    from utils.core import unprompted
    from utils.infrastructure.system.bot_state import BotState
    from utils.social import social_response_generator as g

    class State(MagicMock):
        add_quip = BotState.add_quip
    state = State()
    state.quip_seeds, state.quip_history = deque(), deque()
    state.get_recent_quips.return_value = []
    state.last_quip_time = state.last_manual_quip_time = state.last_interaction_time = 0.0
    dreams = [{"text": f"the old radio in the attic still hums, take {n}.", "source": "x", "category": "other"}
              for n in ("one", "two")]
    channel = AsyncMock()
    channel.name = "kaia-opolis"
    drafted = AsyncMock(side_effect=["rust keeps its own calendar.", "static is a kind of weather.", "oven clocks lie."])
    monkeypatch.setattr(g, "get_random_dream_reflection", AsyncMock(return_value=dreams))
    monkeypatch.setattr(g.random, "random", lambda: 0.5)                    # a dream, and not a thread
    monkeypatch.setattr(g.random, "choice", lambda items: items[0])
    async def speak(*args, on_sent, **kwargs):
        await on_sent()
        return SimpleNamespace(posted=True, queued=False, bluesky=None, reason="")
    monkeypatch.setattr(unprompted, "speak", speak)
    monkeypatch.setattr("utils.infrastructure.system.external_mention.process_external_mention", drafted)
    ctx = MagicMock(bot_state=state, rag=MagicMock())
    for _ in range(3):
        await generate_quip(ctx, is_manual=True, target_channel=channel)
    about = [c.kwargs["content"] for c in drafted.call_args_list]
    assert "take one" in about[0] and "take two" in about[1]
    assert "attic" not in about[2]                                          # both used: something else


def test_what_quips_were_about_outlasts_a_restart(tmp_path):
    import json
    from utils.infrastructure.system.bot_state import BotState

    path = tmp_path / "bot_state.json"
    state = BotState(state_file=str(path))
    try:
        state.add_quip("rust keeps its own calendar.", "abc123")
        state.add_quip("a quip about nothing stored")
    finally:
        state.close()
    again = BotState(state_file=str(path))
    again.close()
    assert list(again.quip_seeds) == ["abc123"] and len(again.quip_history) == 2

    saved = json.loads(path.read_text(encoding="utf-8"))
    del saved["quip_seeds"]                                     # a state saved before there were any
    path.write_text(json.dumps(saved), encoding="utf-8")
    older = BotState(state_file=str(path))
    older.close()
    assert list(older.quip_seeds) == [] and len(older.quip_history) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("posted", [True, None])
async def test_a_quip_that_came_to_nothing_is_said_so(monkeypatch, posted):
    """`!quip` answered "okay, writing a post." and then nothing, and the ten
    minutes until the next one were spent."""
    from types import SimpleNamespace
    from utils.commands import social_handler
    from utils.social import kaia_social_responder

    async def quip(*a, **k):
        return posted

    said = []

    async def send(embed=None, **k):
        said.append(embed.description)

    monkeypatch.setattr(kaia_social_responder, "generate_quip", quip)
    state = SimpleNamespace(last_manual_quip_time=5.0, reset_quips=lambda: None)
    ctx = SimpleNamespace(bot_state=state, bot=SimpleNamespace(on_message=None),
                          config=SimpleNamespace(is_owner=lambda *a: False))
    msg = SimpleNamespace(channel=SimpleNamespace(send=send),
                          author=SimpleNamespace(name="p", display_name="P", id=1))
    await social_handler.handle_quip_command(ctx, msg)
    if posted:
        assert len(said) == 1 and state.last_manual_quip_time > 5.0
    else:
        assert len(said) == 2 and "try me again" in said[1] and state.last_manual_quip_time == 5.0


@pytest.mark.asyncio
@pytest.mark.parametrize("from_talk", [True, False])
async def test_a_dream_of_a_conversation_is_not_for_strangers(monkeypatch, from_talk):
    """Naming nobody, it passed the check for names and went to her public feed."""
    from collections import deque
    from types import SimpleNamespace
    from utils.core import unprompted
    from utils.social import social_response_generator as g
    dream = {"text": "somebody told me about a storm they drove through, and i keep hearing it.", "source": "x",
             "category": "y", "type": "dream_reflection", "from_talk": from_talk}
    monkeypatch.setattr(g, "get_random_dream_reflection", AsyncMock(return_value=[dream]))
    monkeypatch.setattr(g.random, "random", lambda: 0.5)
    sent = []

    async def speak(*args, **kwargs):
        sent.append(kwargs)
        return SimpleNamespace(posted=True, queued=False, bluesky=None, reason="")
    monkeypatch.setattr(unprompted, "speak", speak)
    monkeypatch.setattr("utils.infrastructure.system.external_mention.process_external_mention",
                        AsyncMock(return_value="rust keeps its own calendar."))
    state = MagicMock(quip_seeds=deque())
    state.get_recent_quips.return_value = []
    channel = AsyncMock()
    channel.name = "kaia-opolis"
    await generate_quip(MagicMock(bot_state=state, rag=MagicMock()), is_manual=True, target_channel=channel)
    assert sent and sent[0]["cross_post"] is not from_talk


@pytest.mark.asyncio
async def test_a_dream_says_whether_it_came_of_talk(tmp_path, monkeypatch):
    from utils.social import social_response_generator as g
    body = "# d\nSource: {}\n## Kaia's Reflection\n" + "the rain on that road has a rhythm to it, and i keep it. " * 2
    root = tmp_path / "knowledge_base" / "kaia_dreams"
    for folder, source in (("books", "Neuromancer"), ("interactions", "a talk"), ("documents", "user_logs/x/y.md")):
        (root / folder).mkdir(parents=True)
        (root / folder / f"dream_{folder}.md").write_text(body.format(source), encoding="utf-8")
    monkeypatch.setattr(g, "__file__", str(tmp_path / "utils" / "social" / "g.py"))
    found = {d["category"]: d["from_talk"] for d in await g.get_random_dream_reflection(limit=5)}
    assert found == {"books": False, "interactions": True, "documents": True}


@pytest.mark.asyncio
async def test_with_nothing_new_of_her_own_there_is_no_quip(monkeypatch):
    """It fell back on old answers of hers, posted again to nobody."""
    from types import SimpleNamespace
    from utils.core import unprompted
    from utils.social import social_response_generator as g
    drafted = AsyncMock(return_value="x")
    monkeypatch.setattr("utils.infrastructure.system.external_mention.process_external_mention", drafted)
    looked = AsyncMock(return_value=[])
    monkeypatch.setattr(g, "get_random_dream_reflection", looked)
    monkeypatch.setattr(g, "_nothing_new_since", 0.0)
    monkeypatch.setattr(unprompted, "gate", lambda *a, **k: (True, ""))
    state = MagicMock(quip_seeds=[g._seed_id(text) for text, _ in g.STANDING_SUBJECTS], is_generating=False,
                      last_quip_time=1.0)
    channel = AsyncMock()
    channel.name = "kaia-opolis"
    ctx = MagicMock(bot_state=state, config=SimpleNamespace(social_max_interval_hours=2))
    assert await generate_quip(ctx, target_channel=channel) is False
    assert await generate_quip(ctx, target_channel=channel) is None          # nor looked for again at the next tick
    assert looked.await_count == 1 and not drafted.called


@pytest.mark.asyncio
async def test_a_reflection_filed_away_is_still_hers_to_post_about(tmp_path, monkeypatch):
    import time as _time
    from utils.social import social_response_generator as g
    body = "# d\nSource: Lore - Tides.md\n## Kaia's Reflection\nthe {} on that road has a rhythm to it, and i keep it."
    day = lambda n: _time.strftime("%Y%m%d", _time.localtime(_time.time() - n * 86400))
    for folder, name, what in (("kaia_dreams/other", "dream_1_a.md", "rain"),
                               (".dream_archive/other", f"dream_{day(3)}_0400_b.md", "wind"),
                               (".dream_archive/other", f"dream_{day(90)}_0400_c.md", "snow")):
        at = tmp_path / "knowledge_base" / folder
        at.mkdir(parents=True, exist_ok=True)
        (at / name).write_text(body.format(what), encoding="utf-8")
    monkeypatch.setattr(g, "__file__", str(tmp_path / "utils" / "social" / "g.py"))
    found = await g.get_random_dream_reflection()
    assert sorted(d["text"].split()[1] for d in found) == ["rain", "wind"]
    left = await g.get_random_dream_reflection(used={g._seed_id(d["text"]) for d in found if "rain" in d["text"]})
    assert [d["text"].split()[1] for d in left] == ["wind"]


@pytest.mark.parametrize("source, said", [
    ("books/Book - Postsingular by Rudy Rucker.md", "reading a book called Postsingular by Rudy Rucker"),
    ("Lore - The Patryns and the Labyrinth.md", "reading The Patryns and the Labyrinth"),
    ("interactions_20261225.md", "old conversations"),
    ("dream_20260923_033318_x.md", "recalling a weird fever dream"),
])
def test_a_post_is_told_what_the_reflection_was_about(source, said):
    from utils.social.kaia_social_responder import _get_context_type_for_dream
    assert _get_context_type_for_dream({"source": source, "category": "other"}) == said
