"""The sky feeds and commands: parsing, the numbers, failing out loud."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils.commands import sky_handler as sh
from utils.radio import fetch
from utils.radio.fetch import FeedError
from utils.sky import feeds, passes

CACHES = ("sky_iss", "sky_astros", "sky_apod", "sky_dsn", "sky_dsn_names", "sky_epic", "sky_swpc",
          "sky_cad", "sky_launches", "sky_quakes")

pytestmark = pytest.mark.usefixtures("feeds_on")


@pytest.fixture(autouse=True)
def _clean():
    for n in CACHES:
        fetch.cache_path(n).unlink(missing_ok=True)
    yield
    for n in CACHES:
        fetch.cache_path(n).unlink(missing_ok=True)


DSN = """<dsn>
 <station name="gdscc" friendlyName="Goldstone" timeUTC="1"/>
 <dish name="DSS14" activity="Engineering Upgrades"><target name="DSN" id="99" downlegRange="-1" rtlt="-1"/></dish>
 <station name="cdscc" friendlyName="Canberra" timeUTC="1"/>
 <dish name="DSS43">
  <downSignal active="true" dataRate="160" band="X" spacecraft="VGR2"/>
  <target name="VGR2" id="32" downlegRange="21000000000" rtlt="140000"/>
 </dish>
</dsn>"""


def test_dsn_links_name_the_spacecraft_and_the_light_time():
    links = feeds.parse_dsn(DSN, {"vgr2": "Voyager 2"})
    assert len(links) == 1                         # the maintenance dish is not a link
    v = links[0]
    assert (v.name, v.station, v.down_bps) == ("Voyager 2", "Canberra", 160.0)
    assert v.light_time == "19.5 light-hours"


def test_asteroid_numbers_are_computed_not_narrated():
    assert feeds.size_from_h("22.0") == "~141 m"
    assert feeds.size_from_h("28.6") == "~7 m"
    soon = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%b-%d %H:%M")
    with patch.object(feeds, "get_json", AsyncMock(return_value={
            "fields": ["des", "cd", "dist", "v_rel", "h"],
            "data": [["2026 SA8", soon, "0.00253925938809526", "6.6", "28.6"]]})):
        rows = asyncio.run(feeds.close_approaches())
    assert round(rows[0]["ld"], 2) == 0.99       # inside the Moon's distance


def test_a_short_window_does_not_become_the_cached_month():
    """The overnight log asked for two days; that list was cached under the
    feed's one key and !rocks then called it the next thirty days."""
    fmt = lambda d: (datetime.now(timezone.utc) + timedelta(days=d)).strftime("%Y-%b-%d %H:%M")
    api = AsyncMock(return_value={"fields": ["des", "cd", "dist", "v_rel", "h"],
                                  "data": [["NEAR", fmt(1), "0.01", "5", "25"], ["LATER", fmt(20), "0.02", "5", "24"]]})
    with patch.object(feeds, "get_json", api):
        two = asyncio.run(feeds.close_approaches(days=2))
        month = asyncio.run(feeds.close_approaches())
    assert [r["name"] for r in two] == ["NEAR"]
    assert [r["name"] for r in month] == ["NEAR", "LATER"]
    assert api.await_args.args[1]["date-max"] == "+30"


def test_an_approach_already_past_is_not_listed_as_coming():
    """The cache holds a query up to six hours old; what passed since is gone."""
    fmt = lambda h: (datetime.now(timezone.utc) + timedelta(hours=h)).strftime("%Y-%b-%d %H:%M")
    api = AsyncMock(return_value={"fields": ["des", "cd", "dist", "v_rel", "h"],
                                  "data": [["GONE", fmt(-3), "0.01", "5", "25"], ["SOON", fmt(5), "0.02", "5", "24"]]})
    with patch.object(feeds, "get_json", api):
        rows = asyncio.run(feeds.close_approaches())
    assert [r["name"] for r in rows] == ["SOON"]


def test_starman_is_not_counted_as_crew():
    with patch.object(feeds, "get_json", AsyncMock(return_value={"results": [
            {"name": "Jessica Meir", "agency": {"abbrev": "NASA"}},
            {"name": "Starman", "agency": {"abbrev": "SpX"}}]})):
        crew = asyncio.run(feeds.people_in_space())
    assert crew["people"] == {"NASA": ["Jessica Meir"]} and crew["other"] == ["Starman"]


def test_finished_launches_are_not_upcoming():
    soon = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat().replace("+00:00", "Z")
    gone = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat().replace("+00:00", "Z")
    with patch.object(feeds, "get_json", AsyncMock(return_value={"results": [
            {"name": "Done", "net": gone, "status": {"abbrev": "Success"}},
            {"name": "Next", "net": soon, "status": {"abbrev": "Go"}, "location": "Vandenberg"}]})):
        rows = asyncio.run(feeds.launches())
    assert [r["name"] for r in rows] == ["Next"]


def test_kp_words():
    assert feeds.kp_words(2.3) == "quiet" and "storm" in feeds.kp_words(5.7)


def test_the_observer_comes_from_config_only():
    with patch.object(passes.config, "get", return_value=None):
        assert passes.observer() is None
    with patch.object(passes.config, "get", return_value="51.5, -0.1"):
        assert (passes.observer().lat, passes.observer().lon) == (51.5, -0.1)
    with patch.object(passes.config, "get", return_value="somewhere"):
        assert passes.observer() is None
    assert passes.phase_name(180) == "full moon" and passes.phase_name(2) == "new moon"


def _msg(content):
    m = MagicMock()
    m.content = content
    m.channel.send = AsyncMock()
    return m


def test_a_failing_source_is_reported_not_hidden():
    with patch.object(feeds, "get_json", AsyncMock(side_effect=FeedError("USGS answered HTTP 503"))):
        m = _msg("!quake")
        asyncio.run(sh.handle_quake_command(None, m))
    embed = m.channel.send.await_args.kwargs["embed"]
    assert "didn't answer" in embed.description and "!nightshift" in embed.footer.text


def test_sky_without_a_location_says_how_to_set_one():
    with patch.object(passes, "observer", return_value=None):
        m = _msg("!sky")
        asyncio.run(sh.handle_sky_command(None, m))
    assert "sky.location" in m.channel.send.await_args.kwargs["embed"].description


def test_space_weather_keeps_noaas_kp_when_the_solar_site_is_down():
    """Solar flux and band conditions come from a ham site; its outage took Kp with it."""
    async def noaa(url, *a, **k):
        if "k-index" in url:
            return [{"time_tag": "2026-11-21T03:00:00", "Kp": 2.33}]
        return []
    with patch.object(feeds, "get_json", AsyncMock(side_effect=noaa)), \
         patch.object(feeds, "_text", AsyncMock(side_effect=FeedError("hamqsl answered HTTP 503"))):
        w = asyncio.run(feeds.space_weather())
    assert w["kp"] == 2.33 and w["solar_flux"] == "" and w["bands"] == {}


def test_an_older_copy_of_the_days_quakes_ends_a_day_ago():
    """The feed's day was the day of the copy, which may be six hours old."""
    now = datetime.now(timezone.utc)
    rows = [{"properties": {"mag": mag, "place": place, "time": (now - timedelta(hours=h)).timestamp() * 1000},
             "geometry": {"coordinates": [0, 0, 10]}} for mag, place, h in ((7.1, "gone", 27), (5.0, "today", 20))]
    fetch.write_cache("sky_quakes", {"data": rows})
    assert [q["place"] for q in asyncio.run(feeds.quakes())] == ["today"]
