"""The weather at her window and what she has to look forward to: true, from feeds."""
import asyncio
import time
import types
from datetime import datetime, timezone

import pytest

from utils.core import kaia_day
from utils.core import kaia_surroundings as ks
from utils.radio.fetch import FeedError


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


NOW = at("2026-12-06 15:00")


class _Feeds:
    """read_cache / write_cache / is_stale / get_json over a dict, on a pinned clock."""
    FeedError = FeedError

    def __init__(self, answer=None):
        self.store, self.answer, self.asked = {}, answer, []

    def read_cache(self, name):
        return dict(self.store.get(name, {}))

    def write_cache(self, name, data):
        self.store[name] = {**data, "fetched_at": NOW}

    def is_stale(self, cache, age):
        return NOW - float(cache.get("fetched_at", 0)) > age

    async def get_json(self, url, params=None):
        self.asked.append((url, params))
        return self.answer


@pytest.fixture
def feeds(monkeypatch):
    f = _Feeds()
    monkeypatch.setattr(ks, "_cache", lambda: f)
    return f


OPEN_METEO = {"current": {"time": "2026-12-06T15:00", "temperature_2m": 8.4, "weather_code": 61,
                          "wind_speed_10m": 14.0, "is_day": 1}}


def test_the_weather_is_fetched_once_an_hour_and_read_from_the_cache(feeds, monkeypatch):
    feeds.answer = OPEN_METEO
    monkeypatch.setattr(ks.time, "time", lambda: NOW)
    here = types.SimpleNamespace(lat=32.7767, lon=-96.797)
    asyncio.run(ks._refresh_weather(here))
    asyncio.run(ks._refresh_weather(here))
    assert len(feeds.asked) == 1 and feeds.asked[0][1]["latitude"] == "32.78"
    assert ks.weather_line(NOW + 600) == "outside your window it's raining lightly, 8°C (47°F), with a light breeze, and it's daylight"
    assert ks.weather_line(NOW + 4 * 3600) == ""                 # too old to say


def test_a_reply_in_another_shape_is_an_error_not_weather(feeds):
    feeds.answer = {"hourly": {}}
    with pytest.raises(FeedError):
        asyncio.run(ks._refresh_weather(types.SimpleNamespace(lat=1.0, lon=2.0)))
    assert ks.WEATHER_CACHE not in feeds.store


def test_no_place_set_means_nothing_is_fetched(feeds, monkeypatch):
    monkeypatch.setattr(ks, "_here", lambda: None)
    asyncio.run(ks.refresh())
    assert feeds.asked == []


@pytest.mark.parametrize("code, dark, said", [
    (0, True, "outside your window it's clear, 8°C (47°F), with a light breeze, and it's dark out"),
    (95, False, "outside your window there's a thunderstorm, 8°C (47°F), with a light breeze, and it's daylight"),
])
def test_the_weather_reads_as_a_sentence(feeds, code, dark, said):
    feeds.write_cache(ks.WEATHER_CACHE, {"data": dict(OPEN_METEO["current"], weather_code=code,
                                                      is_day=0 if dark else 1)})
    assert ks.weather_line(NOW) == said


def test_what_is_coming_up_soonest_first(feeds, monkeypatch):
    from utils.radio import priyom
    feeds.write_cache(ks.AHEAD_CACHE, {"iss": {"rise": at("2026-12-06 18:42"), "max_alt": 54, "minutes": 6}})
    feeds.write_cache(priyom.CACHE, {"items": [
        {"summary": "E11 14410kHz USB", "start": {"dateTime": datetime.fromtimestamp(
            at("2026-12-06 17:00"), timezone.utc).isoformat()}},
        {"summary": "S06 5320kHz USB", "start": {"dateTime": datetime.fromtimestamp(
            at("2026-12-06 16:00"), timezone.utc).isoformat()}},
    ]})
    monkeypatch.setattr(ks, "_stations_she_has_recorded", lambda: {"E11"})
    monkeypatch.setattr(ks, "_showers", lambda: [("Geminids", (12, 8), 4, 150)])
    assert ks.ahead(NOW) == [
        ("station:E11:" + str(int(at("2026-12-06 17:00"))), "E11 is due on the air on 14410 kHz at 17:00"),
        ("iss:" + str(round(at("2026-12-06 18:42") / 3600)),
         "the ISS passes over at 18:42, halfway up the sky at its highest (54°), for about 6 minutes"),
        ("shower:Geminids:2026", "the Geminids peak in 2 nights, up to about 150 meteors an hour under a dark sky"),
    ]


def test_a_pass_already_gone_is_not_ahead(feeds):
    feeds.write_cache(ks.AHEAD_CACHE, {"iss": {"rise": NOW - 60, "max_alt": 54, "minutes": 6}})
    assert ks.ahead(NOW) == []


def test_how_are_you_hears_the_weather_and_what_is_ahead(feeds):
    feeds.write_cache(ks.WEATHER_CACHE, {"data": OPEN_METEO["current"]})
    feeds.write_cache(ks.AHEAD_CACHE, {"iss": {"rise": at("2026-12-06 18:42"), "max_alt": 54, "minutes": 6}})
    note = kaia_day.status_note("how are you?", NOW)
    assert note == ("[they want to hear how you are: a line or two. right now outside your window it's raining lightly, 8°C (47°F), with a light breeze, and it's daylight. "
                    "coming up: the ISS passes over at 18:42, halfway up the sky at its highest (54°), for about 6 minutes.]")


def test_with_nothing_done_she_thinks_about_what_is_coming(feeds, tmp_path, monkeypatch):
    from utils.core.kaia_monologue import InnerMonologue
    monkeypatch.setattr(InnerMonologue, "LOG_PATH", tmp_path / "monologue.jsonl")
    now = time.time()
    feeds.write_cache(ks.AHEAD_CACHE, {"iss": {"rise": now + 3 * 3600, "max_alt": 54, "minutes": 6}})
    key, fact = InnerMonologue()._own_life_pick(now)
    assert key.startswith("iss:") and fact.startswith("Something coming up: the ISS passes over at ")


@pytest.mark.parametrize("degrees, said", [(21, "low in the sky"), (45, "halfway up the sky"), (81, "nearly overhead")])
def test_a_pass_says_how_high_it_goes_in_words(feeds, degrees, said):
    """"the height of 21° seems quite high.", she thought of a pass just over the roofs."""
    feeds.write_cache(ks.AHEAD_CACHE, {"iss": {"rise": NOW + 3600, "max_alt": degrees, "minutes": 5}})
    assert f"{said} at its highest ({degrees}°)" in ks.ahead(NOW)[0][1]


def test_a_new_fix_of_the_orbit_is_not_a_new_pass(feeds):
    rise = 1798893577                                      # she thought about this pass twice, a second apart
    keys = set()
    for moved in (0, 1):
        feeds.write_cache(ks.AHEAD_CACHE, {"iss": {"rise": rise + moved, "max_alt": 21, "minutes": 5}})
        keys.add(ks.ahead(rise - 7200)[0][0])
    assert len(keys) == 1
