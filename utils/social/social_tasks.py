import time
from discord.ext import tasks
from utils.infrastructure.logging.kaia_logger import log_error, log_action
from utils.infrastructure.system.bot_state import bot_state
from utils.infrastructure.system.yaml_config import config

# Dependencies managed via AppContext
ctx = None
_on_message = None

@tasks.loop(minutes=5)
async def idle_quip_task():
    """Generate a random quip if idle for too long"""
    if not ctx or not _on_message:
        return

    # unprompted.sources.quip is the switch, beside the other three sources.
    # A manual !quip works either way.
    from utils.core import unprompted
    if not unprompted.source_enabled("quip"):
        return
        
    try:
        from utils.social.kaia_social_responder import generate_quip
        await generate_quip(ctx, on_message_func=_on_message)
    except Exception as e:
        log_error(f"Idle quip task failed: {e}")

@tasks.loop(minutes=3)  # Default; overridden at runtime below
async def social_mention_task():
    """Check and reply to social media mentions on Bluesky and X."""
    if not bot_state.boot_complete:
        return
        
    # User Request: Reduce grace period to allow faster catch-up
    grace_period = 60 # 1 minute (was 3 minutes)
    time_since_boot = time.time() - getattr(bot_state, 'boot_complete_time', 0)
    if time_since_boot < grace_period:
        remaining = int(grace_period - time_since_boot)
        log_action(f"Social tasks: In startup grace period. {remaining}s remaining.")
        return
    
    if not _on_message:
        return

    # Defensive: the task is not started when both platforms are off, but a runtime
    # config reload could flip the flags without restarting the loop.
    if not (config.bluesky_enabled or config.x_enabled):
        return

    try:
        from utils.social.kaia_social_responder import check_and_reply_mentions
        await check_and_reply_mentions(_on_message)
    except Exception as e:
        log_error(f"Social mention task failed: {e}")

def start_social_tasks(app_ctx, on_message):
    global ctx, _on_message
    ctx = app_ctx
    _on_message = on_message
    
    # Prevent bootup "catch-up" spam by resetting the timer to now.
    bot_state.last_quip_time = time.time()
    bot_state.save()
    
    from utils.infrastructure.monitoring.async_task_registry import task_registry
    
    quip_task = idle_quip_task.start()
    task_registry.register("idle_quip_task", quip_task)
    
    # Start the mention poller only when a platform both is enabled and replies
    # to mentions. Posting alone (bluesky.enabled with reply_to_mentions off)
    # needs no poller; checking inside the loop kept one ticking to do nothing.
    if (config.bluesky_enabled and config.bluesky_reply_to_mentions) or \
            (config.x_enabled and config.x_reply_to_mentions):
        mention_task = social_mention_task.start()
        social_mention_task.change_interval(minutes=config.get('social.poll_interval_minutes', 3))
        task_registry.register("social_mention_task", mention_task)
    else:
        log_action("Social mention polling disabled — no platform replies to mentions.")
    
    # Twitch chat is its own connection, not a poll: twitch.enabled starts it.
    global _twitch_task
    try:
        from utils.social import kaia_twitch
        _twitch_task = kaia_twitch.start(app_ctx)
    except Exception as e:
        log_error(f"Twitch chat not started: {e}")

    log_action("Social background tasks started.")

_twitch_task = None

def stop_social_tasks():
    idle_quip_task.stop()
    if social_mention_task.is_running():
        social_mention_task.stop()
    if _twitch_task is not None and not _twitch_task.done():
        _twitch_task.cancel()


