"""Shared test setup: the project root on sys.path.

Markers are declared in pytest.ini (under --strict-markers), not here. The
fixtures this file used to carry were used by no test, and several no longer
worked: a bot-state fixture called the `bot_state` instance as if it were the
class, a mock Ollama listed the removed gemma2:2b, and an `event_loop` override
is ignored by pytest-asyncio 1.x. Put a fixture here when a test needs it.
"""

import sys
from pathlib import Path

project_root = str(Path(__file__).parent.parent.parent.absolute())
if project_root not in sys.path:
    sys.path.insert(0, project_root)

sys.path.insert(0, str(Path(__file__).parent))
try:
    import live_write_guard  # Kaiacord only: the standalones share this file, not the guard
except ImportError:
    live_write_guard = None

if live_write_guard:
    live_write_guard.install()


import pytest


def pytest_sessionstart(session):
    """Start every run with empty test journals. `telemetry_path` sends a test's
    appends to `memory/<name>.test.jsonl`, and nothing cleared them: the records
    journal had reached 4,603 rows (2.1 MB) of earlier runs, which a test reading
    it back would see. Only the `.test.jsonl` redirect targets are touched."""
    memory = Path(project_root) / "memory"
    if memory.is_dir():
        for journal in memory.rglob("*.test.jsonl"):
            journal.unlink(missing_ok=True)


#: Shutdown steps that act on the live machine: the model in VRAM and this
#: host's Ollama runners. A test reaching one is recorded like a live write.
_LIVE_TEARDOWN = (
    ("utils.infrastructure.gpu.clear_gpu_memory", None, "kill_orphaned_runners"),
    ("utils.infrastructure.gpu.clear_gpu_memory", None, "force_clear_gpu"),
    ("utils.infrastructure.gpu.gpu_manager", "OllamaGPUManager", "unload_all_models"),
)


@pytest.fixture(autouse=True)
def _no_live_teardown(monkeypatch, request):
    """Replace live teardown with a recorder for every test."""
    if not live_write_guard:
        yield
        return
    import importlib
    for module_name, owner, attr in _LIVE_TEARDOWN:
        try:
            target = importlib.import_module(module_name)
        except Exception:
            continue
        if owner:
            target = getattr(target, owner, None)
            if target is None:
                continue

        def _refuse(*_a, _name=f"{module_name}.{owner + '.' if owner else ''}{attr}", **_k):
            live_write_guard.offences[f"<live teardown> {_name}"] = request.node.nodeid
            return None

        if attr == "unload_all_models":
            async def _refuse_async(*a, _r=_refuse, **k):
                return _r(*a, **k)
            monkeypatch.setattr(target, attr, staticmethod(_refuse_async), raising=False)
        else:
            monkeypatch.setattr(target, attr, _refuse, raising=False)
    yield


@pytest.fixture(scope="session")
def _her_day_file(tmp_path_factory):
    return tmp_path_factory.mktemp("her_day") / "growth_log.jsonl"


@pytest.fixture(autouse=True)
def _her_day_per_test(monkeypatch, _her_day_file):
    """Her day (`kaia_day`) is read from the growth log and the scanner's ledger,
    which other tests write to: each test starts with an empty day of its own,
    so a note or a thought never depends on which tests ran before it."""
    try:
        from utils.core import kaia_day   # Kaiacord only
    except ImportError:
        yield
        return
    _her_day_file.unlink(missing_ok=True)
    kaia_day._cache.clear()
    monkeypatch.setattr(kaia_day, "_path", lambda: str(_her_day_file))
    monkeypatch.setattr(kaia_day, "_scanner_ledger", lambda: None)
    # Nor on the weather, the date's meteor showers or the radio schedule.
    from types import SimpleNamespace
    from utils.core import kaia_surroundings
    monkeypatch.setattr(kaia_surroundings, "_cache", lambda: SimpleNamespace(
        read_cache=lambda name: {}, is_stale=lambda cache, age: True))
    monkeypatch.setattr(kaia_surroundings, "_showers", lambda: [])
    monkeypatch.setattr(kaia_surroundings, "_stations_she_has_recorded", lambda: set())
    yield


@pytest.fixture(autouse=True)
def _no_replies_swap_back(monkeypatch):
    """A test that starts the core tasks hands `prompt_prefix` a client to load
    the replies model back with; no other test's model call may then queue one."""
    try:
        from utils.core import prompt_prefix   # Kaiacord only
    except ImportError:
        yield
        return
    monkeypatch.setattr(prompt_prefix, "_client", None)
    monkeypatch.setattr(prompt_prefix, "_return_task", None)
    yield


def _note_logged_mistakes():
    """Add to `swallowed.mistakes` every mistake a handler only wrote to the log.
    None in the standalones, which have no such module."""
    if not (Path(project_root) / "utils" / "infrastructure" / "logging" / "swallowed.py").exists():
        return None
    from utils.infrastructure.logging import swallowed
    from utils.infrastructure.logging.unified_logging import logger
    write = logger.log

    def log(message, *args, **kwargs):
        exc = sys.exc_info()[1]
        if (isinstance(exc, swallowed.MISTAKES) and not isinstance(exc, ModuleNotFoundError)
                and not str(message).startswith("[left out]")):
            swallowed.mistakes.append((swallowed._place(exc)[0], f"{type(exc).__name__}: {str(exc)[:200]}"))
        return write(message, *args, **kwargs)

    logger.log = log
    return swallowed


_swallowed = _note_logged_mistakes()


@pytest.fixture(autouse=True)
def _nothing_wrong_was_swallowed(request):
    """A feature wrapped so that it cannot break a reply also cannot fail its
    test: the wrapper catches the mistake and the test sees a feature with
    nothing to say. Fail the test that swallowed or only logged a NameError,
    AttributeError, TypeError or ImportError (`swallowed.MISTAKES`). A test that
    breaks something on purpose is marked `swallows`."""
    swallowed = _swallowed
    if swallowed is None:
        yield
        return
    del swallowed.mistakes[:]
    yield
    if swallowed.mistakes and not request.node.get_closest_marker("swallows"):
        said = "\n".join(sorted({f"  {where}: {what}" for where, what in swallowed.mistakes}))
        del swallowed.mistakes[:]
        pytest.fail(f"code under test raised and was silently left out:\n{said}", pytrace=False)


def pytest_runtest_logstart(nodeid, location):
    if live_write_guard:
        live_write_guard.current_test = nodeid


def pytest_sessionfinish(session, exitstatus):
    if live_write_guard and live_write_guard.offences and exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    if live_write_guard and live_write_guard.offences:
        terminalreporter.section("writes to live data")
        for path, test in sorted(live_write_guard.offences.items()):
            terminalreporter.line(f"{path}  <-  {test}")


@pytest.fixture
def feeds_on():
    """The radio and sky features as they ship: on. A deployment that has switched
    them off in its config is not what these tests are about."""
    from utils.infrastructure.system.yaml_config import config
    radio, sky = config._data.setdefault("radio", {}), config._data.setdefault("sky", {})
    before = [(d, k, d.get(k, _UNSET)) for d, k in ((radio, "enabled"), (radio, "listen"), (radio, "uvb76_samples"),
                                                (sky, "enabled"))]
    for d, k, _ in before:
        d[k] = True
    yield
    for d, k, was in before:
        if was is _UNSET:
            d.pop(k, None)
        else:
            d[k] = was


_UNSET = object()
