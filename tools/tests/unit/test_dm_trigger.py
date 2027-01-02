import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..'))

import pytest
import discord
from unittest.mock import MagicMock, patch, AsyncMock
from utils.core.message_processor import MessageProcessor

@pytest.fixture
def mock_processor():
    ctx_mock = MagicMock()
    bot_mock = MagicMock()
    bot_user = MagicMock()
    bot_user.id = 999999
    bot_user.display_name = "Kaia"
    bot_user.name = "Kaia"
    bot_mock.user = bot_user
    ctx_mock.bot = bot_mock
    
    config_mock = MagicMock()
    config_mock.ignored_users = []
    config_mock.blacklisted_channels = []
    config_mock.whitelisted_channels = []
    config_mock.url_fetch_timeout = 5
    config_mock.get.return_value = "aethelgard"
    ctx_mock.config = config_mock
    
    bot_state_mock = MagicMock()
    bot_state_mock.boot_complete = True
    bot_state_mock.channel_memory = {}
    ctx_mock.bot_state = bot_state_mock
    
    processor = MessageProcessor(
        ctx=ctx_mock,
        context_optimizer=MagicMock(),
        news_enhancer=MagicMock(),
        rag_enhancer=MagicMock()
    )
    processor.bot = bot_mock
    processor.rate_limiter = MagicMock()
    processor.rate_limiter.is_allowed.return_value = True
    processor.shutdown_manager = MagicMock()
    processor.shutdown_manager.shutting_down = False
    processor.bot_state = bot_state_mock
    processor.context_enricher = MagicMock()
    processor.context_enricher.enrich_content = AsyncMock(side_effect=lambda msg: msg.content)
    processor.stats_tracker = MagicMock()
    processor._run_intelligence_pipeline = AsyncMock()
    return processor

@pytest.mark.asyncio
async def test_dm_triggers_without_kaia_mention(mock_processor):
    """Verify that in DMs (guild is None / DMChannel), any message triggers the bot."""
    dm_channel = MagicMock(spec=discord.DMChannel)
    dm_channel.id = 123456
    dm_channel.type = discord.ChannelType.private

    user = MagicMock(spec=discord.User)
    user.id = 111111
    user.name = "Alice"
    user.display_name = "Alice"
    user.bot = False

    msg = MagicMock(spec=discord.Message)
    msg.platform = "discord"
    msg.author = user
    msg.guild = None
    msg.channel = dm_channel
    msg.mentions = []
    msg.role_mentions = []
    msg.content = "Can you help me write a python script?"

    await mock_processor.process(msg)

    # Pipeline should have been called
    assert mock_processor._run_intelligence_pipeline.called
    called_ctx = mock_processor._run_intelligence_pipeline.call_args[0][0]
    assert called_ctx.is_dm is True
    assert called_ctx.is_mention is True
    assert called_ctx.sanitized_content == "Can you help me write a python script?"
    mock_processor.bot_state.update_interaction.assert_not_called()
    mock_processor.bot_state.reset_quips.assert_not_called()

@pytest.mark.asyncio
async def test_guild_message_without_kaia_is_ignored(mock_processor):
    """Verify that in a guild channel, a message without Kaia or a mention is ignored."""
    guild = MagicMock(spec=discord.Guild)
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 654321
    channel.name = "general-discussion"
    channel.parent = None

    user = MagicMock(spec=discord.Member)
    user.id = 222222
    user.name = "Bob"
    user.display_name = "Bob"
    user.bot = False

    msg = MagicMock(spec=discord.Message)
    msg.platform = "discord"
    msg.author = user
    msg.guild = guild
    msg.channel = channel
    msg.mentions = []
    msg.role_mentions = []
    msg.content = "Does anyone know what time it is?"

    await mock_processor.process(msg)

    # Intelligence pipeline should NOT be called
    assert not mock_processor._run_intelligence_pipeline.called

@pytest.mark.asyncio
async def test_guild_message_with_kaia_triggers(mock_processor):
    """Verify that in a guild channel, a message mentioning Kaia triggers the bot."""
    guild = MagicMock(spec=discord.Guild)
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 654321
    channel.name = "general-discussion"
    channel.parent = None

    user = MagicMock(spec=discord.Member)
    user.id = 222222
    user.name = "Bob"
    user.display_name = "Bob"
    user.bot = False

    msg = MagicMock(spec=discord.Message)
    msg.platform = "discord"
    msg.author = user
    msg.guild = guild
    msg.channel = channel
    msg.mentions = []
    msg.role_mentions = []
    msg.content = "hey kaia, what time is it?"

    await mock_processor.process(msg)

    # Intelligence pipeline should be called
    assert mock_processor._run_intelligence_pipeline.called
    called_ctx = mock_processor._run_intelligence_pipeline.call_args[0][0]
    assert called_ctx.is_dm is False
    assert called_ctx.is_mention is True


def _thread_message(private: bool, parent_name: str = "kaia-opolis", content: str = "hey kaia, between us"):
    parent = MagicMock(spec=discord.TextChannel)
    parent.name = parent_name
    thread = MagicMock(spec=discord.Thread)
    thread.id = 777777
    thread.name = "side-room"
    thread.parent = parent
    thread.is_private = MagicMock(return_value=private)
    user = MagicMock(spec=discord.Member)
    user.id = 333333
    user.name = user.display_name = "Cara"
    user.bot = False
    msg = MagicMock(spec=discord.Message)
    msg.platform = "discord"
    msg.author = user
    msg.guild = MagicMock(spec=discord.Guild)
    msg.channel = thread
    msg.mentions = []
    msg.role_mentions = []
    msg.attachments = []
    msg.stickers = []
    msg.content = content
    return msg


@pytest.mark.asyncio
async def test_a_private_thread_is_kept_as_a_dm_is(mock_processor):
    """Invitation-only: its turns must not reach the logs retrieval serves to everyone."""
    await mock_processor.process(_thread_message(private=True))
    ctx = mock_processor._run_intelligence_pipeline.call_args[0][0]
    assert ctx.is_dm is True
    mock_processor.bot_state.update_interaction.assert_not_called()
    mock_processor.bot_state.reset_quips.assert_not_called()


@pytest.mark.asyncio
async def test_a_private_thread_still_needs_her_name(mock_processor):
    await mock_processor.process(_thread_message(private=True, content="lunch at noon?"))
    assert not mock_processor._run_intelligence_pipeline.called


@pytest.mark.asyncio
async def test_a_public_thread_is_an_ordinary_channel(mock_processor):
    msg = _thread_message(private=False)
    await mock_processor.process(msg)
    ctx = mock_processor._run_intelligence_pipeline.call_args[0][0]
    assert ctx.is_dm is False
    mock_processor.bot_state.update_interaction.assert_called_once_with(msg.channel.id)
    mock_processor.bot_state.reset_quips.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("private, logged", [(True, False), (False, True)])
async def test_a_watched_channel_logs_its_public_threads_only(mock_processor, private, logged):
    mock_processor.config.blacklisted_channels = ["general"]
    mock_processor.rag = MagicMock()
    mock_processor.rag.log_user_interaction_async = AsyncMock()
    mock_processor._reactions = MagicMock()
    mock_processor._reactions.maybe_react = AsyncMock()
    await mock_processor.process(_thread_message(private=private, parent_name="general"))
    import asyncio
    await asyncio.sleep(0)
    assert mock_processor.rag.log_user_interaction_async.called is logged
    assert not mock_processor._run_intelligence_pipeline.called


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["dm", "private_thread"])
async def test_private_command_dispatch_runs_under_private_context_and_resets_afterwards(
    mock_processor, monkeypatch, kind
):
    """Commands run before response generation, so privacy must be set before dispatch."""
    import asyncio
    from utils.core import message_processor, private_turn

    seen_private_states = []

    async def dispatch(*_args):
        seen_private_states.append(private_turn.active())

        async def background_child():
            return private_turn.active()

        child = asyncio.create_task(background_child())
        seen_private_states.append(await child)
        return True

    monkeypatch.setattr(message_processor, "resolve_command", lambda _content: object())
    monkeypatch.setattr(message_processor, "dispatch_command", dispatch)

    if kind == "private_thread":
        msg = _thread_message(private=True, content="!private-command")
    else:
        dm_channel = MagicMock(spec=discord.DMChannel)
        dm_channel.id = 7654321
        user = MagicMock(spec=discord.User)
        user.id = 444444
        user.name = user.display_name = "Dana"
        user.bot = False
        msg = MagicMock(spec=discord.Message)
        msg.platform = "discord"
        msg.author = user
        msg.guild = None
        msg.channel = dm_channel
        msg.mentions = []
        msg.role_mentions = []
        msg.content = "!private-command"

    assert private_turn.active() is False
    await mock_processor.process(msg)

    assert seen_private_states == [True, True]
    assert private_turn.active() is False, "private command context leaked beyond process()"


@pytest.mark.asyncio
async def test_private_command_context_is_restored_when_dispatch_raises(mock_processor, monkeypatch):
    from utils.core import message_processor, private_turn

    async def dispatch(*_args):
        assert private_turn.active() is True
        raise RuntimeError("synthetic dispatch failure")

    monkeypatch.setattr(message_processor, "resolve_command", lambda _content: object())
    monkeypatch.setattr(message_processor, "dispatch_command", dispatch)
    msg = _thread_message(private=True, content="!private-command")

    with pytest.raises(RuntimeError, match="synthetic dispatch failure"):
        await mock_processor.process(msg)

    assert private_turn.active() is False


@pytest.mark.asyncio
async def test_public_command_dispatch_does_not_inherit_private_context(mock_processor, monkeypatch):
    from utils.core import message_processor, private_turn

    seen_private_states = []

    async def dispatch(*_args):
        seen_private_states.append(private_turn.active())
        return True

    monkeypatch.setattr(message_processor, "resolve_command", lambda _content: object())
    monkeypatch.setattr(message_processor, "dispatch_command", dispatch)
    msg = _thread_message(private=False, content="!public-command")

    await mock_processor.process(msg)

    assert seen_private_states == [False]
    assert private_turn.active() is False


@pytest.mark.asyncio
@pytest.mark.parametrize("hers", [True, False])
async def test_a_reply_to_her_reaches_the_pipeline_marked_as_one(mock_processor, hers):
    channel = MagicMock(spec=discord.TextChannel)
    channel.id, channel.name = 5, "general"
    user = MagicMock(spec=discord.User)
    user.id, user.name, user.display_name, user.bot = 111111, "Ekco", "Ekco", False
    msg = MagicMock(spec=discord.Message)
    msg.platform, msg.author, msg.channel, msg.content = "discord", user, channel, "Hey"
    msg.guild, msg.mentions, msg.role_mentions = MagicMock(), [mock_processor.bot.user], []
    enricher = mock_processor.context_enricher
    enricher.enrich_content = AsyncMock(return_value="[REPLYING_TO]\nKaia: hey ekco.\n\n[USER_MESSAGE]\nHey")
    enricher.replies_to_her = MagicMock(return_value=hers)

    await mock_processor.process(msg)

    ctx = mock_processor._run_intelligence_pipeline.call_args[0][0]
    assert ctx.replies_to_her is hers
    assert (ctx.pointed_at is None) is hers


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["bluesky", "broadcast"])
async def test_only_a_message_on_discord_is_reacted_to(mock_processor, platform):
    """A post from elsewhere and a draft of her own have no message an emoji could go on."""
    from utils.infrastructure.system.messaging import MockChannel, MockMessage, MockUser
    mock_processor._reactions = MagicMock(maybe_react=AsyncMock())
    await mock_processor.process(MockMessage("thanks kaia", MockUser("1", "cara", "cara"), MockChannel(1), platform=platform))
    mock_processor._reactions.maybe_react.assert_not_awaited()
