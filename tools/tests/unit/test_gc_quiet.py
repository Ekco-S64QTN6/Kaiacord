"""The interpreter is kept from holding up a voice thread that needs a frame every 20 ms."""
import gc
import sys

import pytest

from utils.infrastructure.system import gc_quiet


@pytest.fixture(autouse=True)
def as_before():
    interval = sys.getswitchinterval()
    yield
    sys.setswitchinterval(interval)
    gc.enable()
    gc.unfreeze()


def test_music_shares_the_interpreter_in_short_turns():
    sys.setswitchinterval(0.005)
    gc_quiet.settle("a test")
    assert sys.getswitchinterval() <= 0.001


def test_no_collection_runs_while_an_index_is_made():
    with pytest.raises(ValueError), gc_quiet.no_collection():
        with gc_quiet.no_collection():              # two searches, two indexes
            assert not gc.isenabled()
        assert not gc.isenabled()                   # the other one is still being made
        kept = [[n] for n in range(1000)]
        raise ValueError
    assert gc.isenabled() and gc.get_freeze_count() >= len(kept)
