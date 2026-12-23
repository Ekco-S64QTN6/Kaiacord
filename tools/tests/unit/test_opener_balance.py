"""Her own musings share one limit among her openers; what she has to say about
somebody does not wait for it."""
from unittest.mock import patch

from utils.core import kaia_proactive as kp


def _picks(history, sources, times=60):
    engine = kp.ProactiveEngine.__new__(kp.ProactiveEngine)
    rows = [{"source": s} for s in history]
    offered = [(s, 10, s, "", None) for s in sources]
    with patch.object(kp.ProactiveEngine, "_load_diversity_log", lambda self: rows):
        return {engine._select_diverse_source(offered)[0] for _ in range(times)}


#: Three kinds of musing in the last ten, each well under its own limit.
MUSED = ["knowledge", "personal_memory", "belief_musing", "conversation_followup", "dream_echo", "anchor_callback"]


def test_after_three_musings_she_turns_to_people():
    picked = _picks(MUSED, ["own_experience", "mood_reflection", "personal_memory", "conversation_followup"])
    assert picked == {"personal_memory", "conversation_followup"}


def test_with_nothing_about_anybody_she_still_muses():
    assert _picks(MUSED, ["own_experience", "mood_reflection"]) == {"own_experience", "mood_reflection"}


def test_under_the_limit_her_musings_are_picked_too():
    assert "own_experience" in _picks(MUSED[:4], ["own_experience", "personal_memory"])


def test_every_musing_is_a_source_she_has():
    assert kp.OWN_SOURCES < set(kp.SOURCE_WEIGHTS)
