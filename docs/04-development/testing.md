# Testing

Kaia's suite runs on `pytest`, with `pytest-asyncio` for asynchronous code. Run it from the project
virtual environment.

## Running the suite

The default run excludes everything that needs a service: the Ollama daemon, the GPU, the network,
or minutes of time.

```bash
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"
```

The configuration refuses to load without a Discord token, which most tests reach. A checkout with no
`.env` (CI, a fresh clone) needs any value there: `export DISCORD_TOKEN=dummy`. No test connects with it.

Use it before every push wider than one module. A bare `pytest -q` can load `gemma3:12b` and evict
the model she answers with from VRAM. Take the pass count from your own run; totals change as coverage
grows, and what matters is that nothing failed.

| Run | Command |
|:--|:--|
| Unit tests | `venv/bin/python3 -m pytest tools/tests/unit/ -q -m "not ollama and not gpu and not slow and not network"` |
| Integration tests | `venv/bin/python3 -m pytest tools/tests/integration/ -q` |
| One file | `venv/bin/python3 -m pytest tools/tests/unit/test_timezone_helper.py -q` |
| One test | `venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent` |

A directory path alone does not deselect marked tests. Keep the marker filter on a subset run unless
you mean to run the slow, Ollama, GPU or network tests.

### Markers

Markers are declared in `pytest.ini` under `--strict-markers`, so a misspelt marker is an error,
not a silently ignored one.

| Marker | Meaning |
|:--|:--|
| `slow` | Takes more than a couple of seconds |
| `gpu` | Needs a GPU and a loaded model |
| `ollama` | Reaches the Ollama daemon, even only to embed |
| `network` | Reaches the public internet |
| `integration` | Exercises more than one subsystem together |
| `swallows` | A feature failing quietly is what the test is about (see below) |

## Infrastructure

`pytest.ini` sets `testpaths`, declares the markers, enables `--strict-markers` and pins the
asyncio loop scope.

> [!IMPORTANT]
> `asyncio_mode = strict`, **not** `auto`. An `async def test_...` without
> `@pytest.mark.asyncio` is never awaited: pytest warns, the test does not run, and it "passes"
> without asserting anything. Always decorate async tests.

```text
tools/tests/
├── unit/                 Isolated component logic: no network, Ollama and Discord mocked
│   ├── test_response_filters.py     Post-generation guards
│   ├── test_chat_model_calls.py     Every model call keeps the runner loaded
│   ├── test_every_command_answers.py  Every command, as a member and as the owner
│   ├── test_monitoring_health.py    Dashboard numbers, loop watchdog, GPU queue
│   ├── test_radio.py, test_sky.py   Night-shift feeds and the local sky
│   ├── ttrpg/                       Aethelgard: combat, economy, every subcommand
│   └── ...
├── integration/          More than one subsystem together (RAG boot, embedding device)
├── browser/              The DJ booth and KAIA//RX pages driven in Chromium with Playwright
├── conftest.py           Shared fixtures, telemetry redirection, the live-write guard
└── live_write_guard.py   Fails any test that writes into live state
```

`tools/tests/README.md` describes the fixtures and conventions in more detail.

## Writing tests

1. **Import the real module** from its package (`utils.core`, `utils.infrastructure`,
   `utils.ttrpg`, …), never a private copy of the code under test.
2. **Mock external services** with `unittest.mock` (`patch`, `MagicMock`, `AsyncMock`): Discord, X,
   Bluesky, Twitch and Ollama. A test must not need a running model to pass.
3. **Decorate async tests** with `@pytest.mark.asyncio`.

```python
import pytest

from utils.core.response_filter import BotSpeakFilter


def test_harden_is_stable():
    once = BotSpeakFilter.harden("The rain stopped.")
    assert BotSpeakFilter.harden(once) == once


@pytest.mark.asyncio
async def test_an_async_path():
    result = await some_async_function()
    assert result is True
```

### Rules the suite has learned

- **A fix's test fails on the old code.** Before trusting a new test, run it against the code
  without the fix: a test that passes both ways guards nothing. Do it in a scratch copy
  (`git archive HEAD | tar -x -C <scratch>`), not with `git stash` while the bot is running: it
  imports modules from its checkout as it needs them, and old code put there for a minute is old
  code it may keep until the next restart.
- **A test that reads the clock pins it.** A test that records `time.time()` and checks an hour
  later fails when the run crosses midnight. Anchor to a fixed time of day or pass `now` in.
- **A test does not stub what it guards.** A lock test that replaces the handler with a stub can
  never see a deadlock inside the real handler. Run the real path, with a timeout if a hang is the
  risk.
- **Nothing a test writes lands in live state.** `utils/infrastructure/monitoring/telemetry_paths.py`
  redirects telemetry, corpus writes, the RAG store and the TTRPG world state under pytest; a new
  component that persists anything needs the same. `tools/tests/live_write_guard.py` is an audit
  hook over every run: a write, rename or remove under `memory/`, `knowledge_base/` or `logs/`
  without `.test` in its path fails the run and names the test.
- **A quiet failure is a failure.** Features are wrapped so that they cannot break a reply, which also
  hid them from their own tests: a fake without one attribute made the feature raise, the wrapper
  caught it, and the test passed on a feature that had done nothing. An autouse fixture now fails any
  test in which a `NameError`, `AttributeError`, `TypeError` or `ImportError` was swallowed or only
  logged, and names the place. Fix the code or complete the fake. `@pytest.mark.swallows` is for a
  test whose subject is the failure itself.
- **Every option is read, and every option read is documented.** `test_config_options.py` compares
  `config/default_config.yaml` with the code, both ways.
- **Every command answers.** `test_every_command_answers.py` types every `!` command and alias
  through the real registry, dispatcher and handlers, as an ordinary member and as the owner, with
  no argument, a wrong one, a path with a mass mention, and a full-length message; the copy under
  `ttrpg/` does the same for every `!rpg` subcommand, with and without a character. Each must
  reply, must not raise into the dispatcher's "failed. check the logs", must refuse a member what
  is owner-only, and must send nothing Discord would reject for length. There is no voice channel,
  network or model in it, so it is also the check of what each command says when those are
  missing. A new command is covered the day it is added to the registry. What it cannot show needs
  a live server: the voice gateway, a button pressed after its message has aged, and Discord's
  three-second acknowledgement.
- **A test that runs a tool is a tool run.** Import a script's module under any name but
  `__main__` (`importlib.util.spec_from_file_location`) rather than invoking it; several tools have
  no argument parsing and rewrite the corpus whatever they are passed.

## Pre-flight health check

Before pushing a change or starting the bot for the first time, run the health check. It confirms
it is running in the project venv with the required packages (including `davey`), the Discord
token, Ollama and the models, the GPU as `nvidia-smi` reports it, the knowledge base and the
directories it writes to.

```bash
venv/bin/python3 tools/maintenance/health_check.py
```

## Continuous integration

CI runs a selection of the suite, not all of it. The [quality gate](quality-gate.md) has its own
page; the records audio suites (`records-audio-tests.yml`) and the booth and KAIA//RX pages in
Chromium (`records-browser-tests.yml`) run when their files change. Two workflows run the unit
suites:

- **General unit tests** (`.github/workflows/unit-tests.yml`) run on every pull request and every
  push to `main`. The workflow compiles `utils/` and `tools/`, then runs the baseline
  hygiene, model-call and import checks plus the tests that `.github/scripts/run_ci_tests.py`
  selects from the changed paths. The selector excludes tests marked `ollama`, `gpu`, `slow` or
  `network`.
- **RPG unit tests** (`.github/workflows/ttrpg-tests.yml`) run on pull requests and pushes to
  `main` that change `utils/ttrpg/**`, `tools/tests/unit/ttrpg/**` or the workflow itself. It runs
  the whole `tools/tests/unit/ttrpg` directory and can be started by hand (`workflow_dispatch`).

### Coverage of changed lines

The general workflow collects coverage while running its selected tests, uploads `coverage.xml`
and `coverage.json` as the `offline-unit-coverage` artifact, and writes a summary into the run.
`tools/maintenance/changed_line_coverage.py` fails the run when fewer than **20% of the added
statements in changed `utils/*.py` files** are covered. Comments, docstrings and the inner lines
of a multi-line literal are not statements. A statement in a file the selected tests never
imported counts as uncovered; a change with no added production lines under `utils/` is
informational. It is a changed-line gate rather than a repository threshold, so old uncovered code
does not block a change all at once.

The report covers only the tests selected for the diff. It says nothing about the whole project,
hardware, live Ollama, the network or real Discord behaviour.

### What the selector picks

For a change under `utils/ttrpg/`, the general selector also adds the whole RPG test directory, so
an RPG change gets both workflows; other changes do not start the RPG workflow. Read the
`Focused test files:` list that `run_ci_tests.py` prints: a green run means something only when
its selection covers the behaviour that changed.

Import-derived discovery is capped at 40 test files (`MAX_IMPORTERS`), so a change to a widely
imported module does not become a near-full-suite run. The cap must never mean zero coverage:
`test_ci_test_selection.py` scans every tracked production module, finds those with more importers
than the cap, and requires both an explicit `RELATED_TESTS` mapping and an independent
`REQUIRED_RELATED_TESTS` entry. A test that reaches a module only indirectly needs a
`RELATED_TESTS` entry too.

### Branches

The default workflow is a direct push to `main`. When the owner asks for pull requests, check
every required workflow against the exact head SHA and merge only after they pass. A new commit is
a new head and needs fresh checks.
