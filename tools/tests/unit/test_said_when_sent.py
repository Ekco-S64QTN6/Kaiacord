"""She said it when it arrived: in order, in the words that got there, and not before."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from utils.core import unprompted
from utils.core.message_context import MessageContext
from utils.core.message_processor import MessageProcessor
from utils.infrastructure.system import messaging


class Channel:
    def __init__(self, takes=99):
        self.id, self.takes, self.got = 7, takes, []

    async def send(self, content=None, **kwargs):
        if len(self.got) >= self.takes:
            raise RuntimeError("the connection went")
        self.got.append(content)


def test_a_reply_that_broke_off_stops_there(monkeypatch):
    async def at_once(_):
        return None
    monkeypatch.setattr(messaging.asyncio, "sleep", at_once)
    text = "\n".join(f"line {n} " + "word " * 60 for n in range(20))
    channel, arrived = Channel(takes=2), []
    assert asyncio.run(messaging.send_kaia_response(channel, text, delivered=arrived)) is True
    assert arrived == channel.got and len(arrived) == 2 and len("".join(arrived)) < len(text)


def _processor(monkeypatch, recorded):
    p = MessageProcessor.__new__(MessageProcessor)

    async def fine(ctx, text):
        return []

    async def background(ctx):
        recorded.append(ctx.response_text)
    p._run_consistency_watchdog, p._background_logging_and_memory, p.bot = fine, background, None
    return p


@pytest.mark.parametrize("taken", [True, False])
def test_a_reply_elsewhere_is_recorded_once_the_platform_takes_it(monkeypatch, taken):
    recorded = []
    room = messaging.MockChannel(id=1)
    msg = messaging.MockMessage("hi kaia", messaging.MockUser("social_twitch_cara", "cara", "cara"), room,
                                platform="twitch", awaits_delivery=True)
    ctx = MessageContext(message=msg, sanitized_content="hi kaia", is_social=True)
    ctx.response_text = "hello, it is late here and the radio is on."

    async def run():
        await _processor(monkeypatch, recorded)._post_process_and_log(ctx)
        await asyncio.sleep(0)
        assert recorded == [], "drafted is not said"
        draft = messaging.Drafted.of(room.sent_messages[0], msg)
        if taken:
            messaging.was_sent(draft.reworded("hello, it is late here."))
        await asyncio.sleep(0)
    asyncio.run(run())
    assert recorded == (["hello, it is late here."] if taken else [])


def test_a_slow_summary_does_not_hold_up_the_next_exchange():
    """The model call that condenses old turns takes seconds. The exchange it ran for
    was written down after it, behind one that came later."""
    log, memory = [], []
    p = MessageProcessor.__new__(MessageProcessor)
    p._bg_semaphore = asyncio.Semaphore(10)
    p.config = SimpleNamespace(max_memory_messages=70)
    p.bot_state = SimpleNamespace(channel_memory_snapshot=lambda c: list(memory), relationships={},
                                  append_channel_turns=lambda c, turns, maxlen=None: memory.extend(turns))

    async def write(uid, name, said, reply, at=None):
        log.append((said, at))
    p.rag = SimpleNamespace(log_user_interaction_async=write)

    class Stop(BaseException):
        pass

    async def learn(*a):
        return None
    p.personalization_engine = SimpleNamespace(learn_from_interaction=learn)
    order = []

    async def summarize(channel_id, mark):
        order.append(len(log))
        raise Stop
    p._summarize_history = summarize
    msg = SimpleNamespace(platform="discord", attachments=[], stickers=[], channel=SimpleNamespace(id=7), content="where is it?",
                          author=SimpleNamespace(id=1, display_name="Cara", name="Cara"))
    ctx = MessageContext(message=msg, sanitized_content="where is it?", is_social=False)
    ctx.response_text, ctx.start_time, ctx.sent_at = "on the shelf.", 1000.0, 1012.0

    async def run():
        with pytest.raises(Stop):
            await p._background_logging_and_memory(ctx)
    asyncio.run(run())
    assert order == [1] and log == [("where is it?", 1012.0)]
    assert [(t["role"], t["timestamp"]) for t in memory] == [("user", 1000.0), ("assistant", 1012.0)]


def test_a_post_that_waits_is_kept_when_it_is_sent(monkeypatch):
    monkeypatch.setattr(unprompted, "_queue", [])
    monkeypatch.setattr(unprompted, "_start_drainer", lambda: None)
    monkeypatch.setattr(unprompted, "_delivery_lock", asyncio.Lock())
    monkeypatch.setattr(unprompted, "gate", lambda *a, **k: (False, "less than 5 min between any two posts"))
    kept = []
    ctx = SimpleNamespace(bot_state=SimpleNamespace(append_channel_turns=lambda *a, **k: True))

    async def say(manual):
        return await unprompted.speak(ctx, Channel(), "letter", "a letter", manual=manual, cross_post=False,
                                      on_sent=lambda: kept.append(time.time()))
    spoken = asyncio.run(say(False))
    assert spoken.queued and kept == [] and unprompted.waiting("letter") and not unprompted.waiting("quip")
    monkeypatch.setattr(unprompted, "_delivery_lock", asyncio.Lock())
    assert asyncio.run(say(True)).posted and len(kept) == 1


def test_a_short_last_part_that_was_lost_is_not_remembered_as_said(monkeypatch):
    """Twenty characters missing passed as nothing missing, and the last line can be the whole point."""
    recorded, given = [], []
    msg = SimpleNamespace(platform="discord", attachments=[], stickers=[], channel=Channel(), content="is it safe?",
                          author=SimpleNamespace(id=1, display_name="Cara", name="Cara"), id=5, no_persist=True)
    for arrived, told in ((["the bridge is open."], "the bridge is open."),
                          (["the bridge is open.", "do not cross."], "the bridge is open.\ndo not cross.")):
        p = _processor(monkeypatch, recorded)

        async def send(channel, text, delivered=None):
            delivered.extend(arrived)
            return True
        p._send_response = send
        p.news_enhancer = SimpleNamespace(track_mentioned_news=lambda *a: given.append(a))
        ctx = MessageContext(message=msg, sanitized_content="is it safe?", is_social=False)
        ctx.response_text, ctx.news_given = "the bridge is open.\ndo not cross.", ["a story"]
        asyncio.run(p._post_process_and_log(ctx))
        assert ctx.response_text == told
