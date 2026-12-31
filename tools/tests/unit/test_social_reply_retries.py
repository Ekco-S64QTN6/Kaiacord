"""A reply that cannot be written or sent is tried a few times, and never posted twice."""
import asyncio
from types import SimpleNamespace

import pytest

from utils.social import kaia_social_responder as sr
from utils.social import social_bluesky_polling as bp

MENTION = {"id": "bsky:at://m/1", "uri": "at://m/1", "cid": "c", "author": "someone.bsky.social",
           "text": "hello kaia", "root_uri": None, "parent_uri": None}


class Tracker:
    def __init__(self): self.replied = []
    async def refresh_from_disk(self): pass
    def get_thread_count(self, *_a): return 0
    async def mark_replied(self, mention_id, *_a): self.replied.append(mention_id)
    def is_replied(self, mention_id): return mention_id in self.replied


@pytest.fixture
def poll(monkeypatch):
    """`poll(n)` polls Bluesky once a minute for n minutes; returns what was written and posted."""
    clock, tracker, seen = [1_000_000.0], Tracker(), SimpleNamespace(written=0, posted=[], says=None, sends="late")

    async def mentions(*_a):
        return [] if tracker.is_replied(MENTION["id"]) else [dict(MENTION)]

    async def write(*_a, **_k):
        seen.written += 1
        return seen.says if seen.says is not None else f"reply {seen.written}"

    async def client(**_k):
        async def send_post(text, reply_to=None):
            if seen.sends == "refused":
                raise RuntimeError("no such post")
            seen.posted.append(reply_to.parent.uri)
            if seen.sends == "late":
                raise TimeoutError

        async def feed(params=None):
            if seen.sends == "refused" or seen.posted:
                return SimpleNamespace(feed=[SimpleNamespace(post=SimpleNamespace(record=SimpleNamespace(
                    reply=SimpleNamespace(parent=SimpleNamespace(uri=u))))) for u in seen.posted])
            raise AssertionError("asked before anything was sent")
        return SimpleNamespace(send_post=send_post, me=SimpleNamespace(did="did:plc:kaia"), app=SimpleNamespace(
            bsky=SimpleNamespace(feed=SimpleNamespace(get_author_feed=feed))))

    from utils.social import kaia_bluesky
    kaia_bluesky._ensure_atproto()
    monkeypatch.setattr(kaia_bluesky, "get_bluesky_client", client)
    monkeypatch.setattr(sr, "social_tracker", tracker)
    monkeypatch.setattr(sr, "_first_poll_done", True)
    monkeypatch.setattr(sr, "_silenced_replied_ids", set())
    monkeypatch.setattr(sr, "_reply_tries", {}, raising=False)
    monkeypatch.setattr(sr, "_get_bluesky_mentions", mentions)
    monkeypatch.setattr(sr, "_generate_response", write)
    monkeypatch.setattr(sr.time, "time", lambda: clock[0])
    monkeypatch.setattr(sr, "config", SimpleNamespace(
        bluesky_enabled=True, bluesky_reply_to_mentions=True, x_enabled=False, x_reply_to_mentions=False,
        get=lambda _key, default=None: default))

    async def saved(): pass
    monkeypatch.setattr(sr, "_save_replied_ids_async", saved)

    def run(minutes):
        for _ in range(minutes):
            asyncio.run(sr.check_and_reply_mentions(None))
            clock[0] += 60
        return seen
    run.seen, run.tracker = seen, tracker
    return run


def test_a_reply_that_arrived_after_a_timeout_is_not_posted_again(poll):
    seen = poll(60)
    assert seen.posted == ["at://m/1"] and seen.written == 1
    assert poll.tracker.replied == [MENTION["id"]]


def test_a_reply_that_cannot_be_sent_is_tried_three_times(poll):
    poll.seen.sends = "refused"
    assert poll(120).written == 3


def test_a_reply_that_comes_out_empty_is_tried_three_times(poll):
    poll.seen.says, poll.seen.sends = "", "refused"
    assert poll(120).written == 3


def test_when_bluesky_cannot_say_nothing_is_posted(poll, monkeypatch):
    poll(1)

    async def unknown(_mention):
        return None
    monkeypatch.setattr(sr, "_already_answered", unknown)
    assert poll(60).written == 1


def test_an_x_reply_whose_answer_never_came_is_not_sent_again(monkeypatch):
    from utils.social import kaia_twitter, social_twitter_polling as xp

    async def client(force_new=False):
        async def create_tweet(*_a, **_k):
            raise TimeoutError
        return SimpleNamespace(create_tweet=create_tweet)
    monkeypatch.setattr(kaia_twitter, "get_x_client", client)
    assert asyncio.run(xp._reply_to_x({"tweet_id": "1"}, "hi")) is None
    monkeypatch.setattr(sr, "_reply_tries", {})
    assert sr._due("x:1")
    sr._give_up("x:1")
    assert not sr._due("x:1")
