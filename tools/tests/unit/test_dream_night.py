"""What the scheduler makes of a night: something dreamed, nothing to dream on, or a failure."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from utils.core import background_tasks as bt


@pytest.mark.parametrize("hour, made, credited, day_done", [
    (3, 4, 1, True),            # dreams came of it
    (3, None, 0, True),         # nothing to dream on: an uneventful night, and over
    (3, 0, 0, False),           # something to dream on and no dream: tried again in an hour
    (4, 0, 0, True),            # the last hour of the window: the night goes on without
])
def test_a_night_is_credited_and_closed_by_what_came_of_it(monkeypatch, hour, made, credited, day_done):
    """A night whose every dream failed was a night of creation, finished, and announced as waking."""
    from utils.audio import voice_busy
    from utils.core import (conversation_beliefs, kaia_desires, kaia_episodes, kaia_lab, rag_executor,
                            relationship_impressions, self_claims)
    from utils.social import kaia_social_responder

    async def nothing(*a, **k):
        return True
    for module, name in ((voice_busy, "wait_until_quiet"), (relationship_impressions, "refresh_all"),
                         (conversation_beliefs, "nightly_review"), (self_claims, "nightly"), (kaia_episodes, "nightly"),
                         (kaia_lab, "nightly"), (rag_executor, "run_rag"), (kaia_social_responder, "load_persona_async")):
        monkeypatch.setattr(module, name, nothing)
    credit = []
    monkeypatch.setattr(kaia_desires.desire_engine, "observe_creation", lambda: credit.append(1))

    class At(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, hour, 10)
    monkeypatch.setattr(bt, "datetime", At)

    async def dream(persona):
        return made
    said = []

    async def update():
        return None
    presence = SimpleNamespace(set_override=lambda text, duration_seconds: said.append(text), update_presence=update,
                               clear_override=lambda: None, _override_text="")
    settings = {"dream_mode.schedule_start_hour": 3, "dream_mode.schedule_end_hour": 5}
    state = SimpleNamespace(is_generating_image=False, is_generating=False, last_dream_date="2026-12-26", save=lambda: None)
    manager = bt.CoreTaskManager.__new__(bt.CoreTaskManager)
    manager.ctx = SimpleNamespace(bot_state=state, config=settings, presence_manager=presence, bot=None,
                                  dream_engine=SimpleNamespace(nightly_dream_processing=dream, _log_growth_event=None),
                                  rag=SimpleNamespace(_indexing_in_progress=False, refresh_knowledge_base=None))
    asyncio.run(manager._make_dream_engine_task().coro())
    assert len(credit) == credited
    assert (state.last_dream_date == "2026-12-27") is day_done
    assert any("woke" in t for t in said) is bool(made)
