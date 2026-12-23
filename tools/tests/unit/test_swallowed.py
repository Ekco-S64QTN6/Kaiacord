"""A feature that is left out says so, once, and a mistake fails its test."""
import asyncio

import pytest

from utils.infrastructure.logging import kaia_logger, swallowed as sw


@pytest.fixture
def lines(monkeypatch):
    said = []
    monkeypatch.setattr(kaia_logger, "log_warning", lambda m: said.append(("WARNING", m)))
    monkeypatch.setattr(kaia_logger, "log_debug", lambda m: said.append(("DEBUG", m)))
    monkeypatch.setattr(sw, "_seen", sw.Counter())
    return said


def _leave_out(exc):
    try:
        raise exc
    except Exception as e:
        sw.swallowed(e)


def test_the_first_failure_is_a_warning_naming_the_place_and_the_error(lines):
    _leave_out(ValueError("no such reading"))
    [(level, line)] = lines
    assert level == "WARNING" and line.startswith("[left out] tools/tests/unit/test_swallowed.py:")
    assert "_leave_out: ValueError: no such reading" in line


def test_a_failure_on_every_turn_does_not_fill_the_log(lines):
    for _ in range(120):
        _leave_out(OSError("disk"))
    warned = [line for level, line in lines if level == "WARNING"]
    assert len(warned) == 3 and warned[1].endswith("(10 times)") and warned[2].endswith("(100 times)")
    _leave_out(KeyError("another kind"))
    assert lines[-1][0] == "WARNING", "a second kind at the same place is news"


@pytest.mark.swallows
def test_only_a_mistake_in_the_code_is_kept_for_the_suite(lines):
    del sw.mistakes[:]
    _leave_out(ValueError("bad data"))
    _leave_out(TimeoutError())
    assert not sw.mistakes
    _leave_out(AttributeError("'X' object has no attribute 'y'"))
    assert [what for _, what in sw.mistakes] == ["AttributeError: 'X' object has no attribute 'y'"]


def test_a_private_turn_does_not_reach_the_log_through_its_error(lines):
    from utils.core import private_turn
    token = private_turn.enter(True)
    try:
        _leave_out(ValueError("what they told her in private"))
    finally:
        private_turn.leave(token)
    assert "told her in private" not in lines[0][1]


def test_it_never_raises(monkeypatch):
    monkeypatch.setattr(sw, "_place", lambda e: 1 / 0)
    sw.swallowed(ValueError("x"))


@pytest.mark.parametrize("exc, line, written", [
    (TimeoutError(), "Retrieval failed for knowledge: ", "Retrieval failed for knowledge: TimeoutError"),
    (asyncio.TimeoutError(), "narration failed:", "narration failed: TimeoutError"),
    (ValueError("bad"), "Retrieval failed: bad", "Retrieval failed: bad"),
    (ValueError("bad"), "facts:", "facts:"),
])
def test_a_failure_with_no_text_of_its_own_is_named(exc, line, written):
    try:
        raise exc
    except Exception:
        assert kaia_logger._with_cause(line) == written


def test_a_heading_outside_an_error_is_left_alone():
    assert kaia_logger._with_cause("Loaded models:") == "Loaded models:"


# ── the suite's own check (tools/tests/conftest.py) ─────────────────────────

pytest_plugins = ("pytester",)

_INNER = '''
import pytest
from utils.infrastructure.logging.kaia_logger import log_debug
from utils.infrastructure.logging.swallowed import swallowed

def quiet(how):
    try:
        None.nothing
    except Exception as e:
        swallowed(e) if how == "swallowed" else log_debug(f"skipped: {e}")

def test_swallowed(): quiet("swallowed")
def test_logged(): quiet("logged")
@pytest.mark.swallows
def test_on_purpose(): quiet("logged")
def test_clean(): pass
'''


def test_a_test_that_swallowed_a_mistake_fails(pytester):
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    pytester.makepyfile(_INNER)
    ours = str(root / "tools/tests/conftest.py")
    pytester.makeconftest(f"import sys; sys.path[:0] = [{str(root)!r}, {str(root / 'tools/tests')!r}]\n"
                          f"_here, __file__ = __file__, {ours!r}\n"
                          "exec(compile(open(__file__).read(), __file__, 'exec'))\n"
                          "__file__ = _here\n")
    pytester.makeini("[pytest]\nmarkers =\n    swallows: x\n")
    result = pytester.runpytest_subprocess("-p", "no:cacheprovider")
    result.assert_outcomes(passed=4, errors=2)
