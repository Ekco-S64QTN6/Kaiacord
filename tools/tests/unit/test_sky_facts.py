"""Asked "space weather?", she described a G3 storm while NOAA said Kp 4.
A turn that names a sky topic now carries the feeds' real numbers."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from utils.core import sky_facts


@pytest.mark.parametrize("words,expected", [
    ("Kaia space weather and what's on the alien radio?", ["space_weather"]),
    ("can I see the aurora tonight", ["space_weather"]),
    ("how many people are in space right now", ["iss"]),
    ("any launches this week", ["launches"]),
    ("was there an earthquake", ["quakes"]),
    ("what do you think of rhubarb by aphex twin", []),
    ("the kpi dashboard is broken", []),
])
def test_topics_come_from_the_speakers_words(words, expected):
    assert sky_facts.topics(words) == expected


def test_the_note_carries_the_real_reading():
    data = {"kp": 4.0, "flare": {"max_class": "B7.9", "max_time": "2026-09-25T11:26:00Z"},
            "xray": "B4.0", "solar_flux": "112", "sunspots": "125"}
    with patch("utils.sky.feeds.space_weather", AsyncMock(return_value=data)), \
         patch("utils.radio.fetch.read_cache", return_value={"data": data, "fetched_at": 0}):
        note = asyncio.run(sky_facts.note_for("space weather?"))
    assert "Kp 4.0" in note and "B7.9" in note and "do not add storms" in note


def test_no_feed_no_note():
    with patch("utils.sky.feeds.space_weather", AsyncMock(side_effect=RuntimeError)), \
         patch("utils.radio.fetch.read_cache", return_value={}):
        assert asyncio.run(sky_facts.note_for("space weather?")) == ""
    assert asyncio.run(sky_facts.note_for("hello there")) == ""


def test_an_old_reading_is_not_the_current_one():
    """The feed refused a copy past six hours, and the note then read the same file and called it live."""
    import time
    data = {"kp": 7.0, "flare": {}, "bands": {}}
    for age, told in ((3600, True), (7 * 3600, False), (None, False)):
        cache = {"data": data, **({"fetched_at": time.time() - age} if age else {})}
        with patch("utils.sky.feeds.space_weather", AsyncMock(side_effect=RuntimeError)), \
             patch("utils.radio.fetch.read_cache", return_value=cache):
            assert ("Kp 7.0" in asyncio.run(sky_facts.note_for("space weather?"))) is told, age


def test_everyday_words_are_not_sky_topics():
    """Real lines: the Matrix's Neo and launching an app are not the sky."""
    from utils.core.sky_facts import topics
    assert topics("the conversation between Neo and Ramachandra") == []
    assert topics("have people launch an app that listens in to them all day") == []
    assert topics("any NEOs passing close this week?") == ["asteroids"]


def test_a_failed_refresh_serves_the_last_copy_and_waits(monkeypatch):
    """Launch Library answered 429; retrying on every request kept it there."""
    import asyncio
    import time
    import pytest
    from utils.radio.fetch import FeedError
    from utils.sky import feeds
    store = {"x": {"data": ["old"], "fetched_at": time.time() - 99999}}
    monkeypatch.setattr(feeds, "read_cache", lambda n: dict(store.get(n, {})))
    monkeypatch.setattr(feeds, "write_cache", lambda n, d: store.__setitem__(n, {**d, "fetched_at": time.time()}))
    monkeypatch.setattr(feeds, "_failed_at", {})
    calls = []

    async def failing():
        calls.append(1)
        raise FeedError("HTTP 429")
    assert asyncio.run(feeds._cached("x", 60, failing))["data"] == ["old"]
    assert asyncio.run(feeds._cached("x", 60, failing))["data"] == ["old"]
    assert calls == [1]                                   # not asked again inside the wait
    for _ in range(2):                                    # too old to be "now": no answer, asked again or not
        with pytest.raises(FeedError):
            asyncio.run(feeds._cached("x", 60, failing, serve_until_s=3600))
    assert calls == [1]
    store.clear()
    feeds._failed_at.clear()
    with pytest.raises(FeedError):                        # nothing to fall back on: say so
        asyncio.run(feeds._cached("x", 60, failing))
