"""The small readings that move her mood: the tone of a line, and the day's count."""
import time

import pytest

from utils.core import kaia_mood
from utils.core.relationship_manager import estimate_sentiment


@pytest.mark.parametrize("said, tone", [
    ("wrong", -1), ("wrong.", -1), ("that's not a good idea", -1), ("not bad", 1), ("Not bad at all!", 1),
    ("thanks!", 1), ("the kettle is on", 0),
])
def test_a_full_stop_or_a_not_does_not_change_what_is_read(said, tone):
    score = estimate_sentiment(said)
    assert (score > 0.5) - (score < 0.5) == tone


def test_midnight_in_a_busy_minute_is_still_a_new_day(monkeypatch):
    """The count was reset only after a pause of a minute, so a talk through midnight
    carried the old day's count into the new one."""
    arc = kaia_mood.emotional_arc.__class__.__new__(kaia_mood.emotional_arc.__class__)
    arc._mood = kaia_mood.emotional_arc._mood.__class__()
    arc._mood.interaction_count_today, arc._mood.last_reset_date = 40, "2026-01-01"
    arc._mood.last_updated = time.time() - 5
    arc._apply_decay()
    assert arc._mood.interaction_count_today == 0 and arc._mood.last_reset_date != "2026-01-01"
