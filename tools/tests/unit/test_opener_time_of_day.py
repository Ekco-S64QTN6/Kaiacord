"""An opener sets a scene: the hour and the sky it is given must be the real ones."""
from datetime import datetime

from utils.core import kaia_surroundings
from utils.core.kaia_proactive import time_of_day


def test_two_in_the_morning_is_the_middle_of_the_night(monkeypatch):
    monkeypatch.setattr(kaia_surroundings, "weather_line", lambda now=None: "")
    # Told "it's morning" for every hour before noon, she posted "it's a quiet
    # morning" at 02:17 and 02:47.
    assert time_of_day(datetime(2026, 12, 6, 2, 17)) == "it's the middle of the night (2:17 am)"
    assert time_of_day(datetime(2026, 12, 6, 7, 5)).startswith("it's morning")
    assert time_of_day(datetime(2026, 12, 6, 23, 30)).startswith("it's late at night")


def test_the_sky_at_her_window_comes_with_the_hour(monkeypatch):
    monkeypatch.setattr(kaia_surroundings, "weather_line",
                        lambda now=None: "outside your window it's raining, 8°C (46°F), and it's dark out")
    assert time_of_day(datetime(2026, 12, 6, 19, 0)) == \
        "it's evening (7:00 pm); outside your window it's raining, 8°C (46°F), and it's dark out"
