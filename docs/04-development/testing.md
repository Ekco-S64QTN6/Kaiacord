# Testing Guide for Kaia

Kaia's test suite uses `pytest` and handles asynchronous code via `pytest-asyncio`.

## Running the Test Suite

The test suite is broken into isolated component-level unit tests and integration tests.

Run tests using the project virtual environment:

### The Quick Commands

1. **Unit Tests** (mostly isolated component tests; filter marked slow and service-dependent tests):
```bash
venv/bin/python3 -m pytest tools/tests/unit/ -v -m "not ollama and not gpu and not slow and not network"
```

A directory path alone does not deselect marked tests. Keep the marker filter on subset runs
unless you deliberately intend to execute the slow, Ollama, GPU or network-dependent tests.

2. **Integration Tests** (sanity checks and end-to-end flows):
```bash
venv/bin/python3 -m pytest tools/tests/integration/ -v
```

3. **Running a Specific Test**:
```bash
venv/bin/python3 -m pytest tools/tests/unit/test_timezone_helper.py -v        # one file
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent   # one test
```

4. **Skipping External Services** (the invocation to use by default):
```bash
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"
# Test counts change as coverage grows; use the result from your own run.
```
The default command excludes tests marked `ollama`, `gpu`, `slow` and `network`. Do not rely on
fixed totals: use `--collect-only` or the result from the current run. A bare `pytest -q` can load
`gemma3:12b` and evict the production model from VRAM. Any test that reaches the Ollama daemon,
even only to embed, must be marked `ollama`.

Markers are declared in `pytest.ini` under `--strict-markers`, so a typo'd marker is an error
rather than a silently ignored one: `slow`, `gpu`, `ollama`, `network`, `integration`.

---

## Test Infrastructure

### `pytest.ini`
The root directory contains a `pytest.ini` file that sets `testpaths`, declares the markers,
enables `--strict-markers`, and pins the asyncio loop scope.

> [!IMPORTANT]
> `asyncio_mode = strict`, **not** `auto`. An `async def test_...` without an explicit
> `@pytest.mark.asyncio` is never awaited — pytest warns and the test does not run, so it
> "passes" without asserting anything. Always decorate async tests:
>
> ```python
> @pytest.mark.asyncio
> async def test_my_feature():
>     ...
> ```

### Directory Structure

```text
tools/tests/
├── unit/                 # Isolated component logic (No network, mocked Ollama/Discord)
│   ├── test_response_filters.py     # Post-generation guards
│   ├── test_chat_model_calls.py     # Every model call keeps the runner loaded
│   ├── test_monitoring_health.py    # Dashboard numbers, loop watchdog, GPU queue
│   ├── test_radio.py, test_sky.py   # Night-shift feeds and local sky computation
│   ├── ttrpg/                       # Aethelgard: combat, economy, every subcommand
│   └── ...
└── integration/          # Integration checks & end-to-end flows
    ├── test_rag_boot.py        # RAG boot and index hydration
    └── ...
```

---

## Writing New Tests

When contributing to Kaia, follow these guidelines for new tests:

1. **Respect the Architecture**: Imports must source from the correct domains (`utils.core`, `utils.infrastructure`, `utils.social`, `utils.news`). Do not import from the old flat `utils/` structure.
2. **Mocking External Services**: Use `unittest.mock` (`patch`, `MagicMock`, `AsyncMock`) to isolate tests from Discord, X, Bluesky, and Ollama. Tests should not require a running Ollama model to pass.
3. **Async Support**: Mark async tests with `@pytest.mark.asyncio`. The loop scope is pinned in
   `pytest.ini`; the mode is `strict`, so an undecorated `async def` test silently does not run.

### Example

```python
import pytest
from unittest.mock import AsyncMock, patch

from utils.infrastructure.system.yaml_config import config

@pytest.mark.asyncio
async def test_my_new_feature():
    # Setup: the shared config, as the bot sees it
    
    # Execution
    result = await do_something_async(config)
    
    # Validation
    assert result is True
```

---

### Rules the suite has learned

- **A fix's test fails on the old code.** Before trusting a new test, run it against the code without
  the fix: a test that passes both ways guards nothing. Do it in a scratch clone, not with `git stash`
  where a bot is running: it imports modules from its checkout as it needs them, and old code put there
  for a minute is old code it may keep until the next restart.
- **A test that reads the clock pins it.** Two unprompted-gate tests recorded at `time.time()` and
  checked 70 minutes later, so after about 22:50 they crossed midnight and failed. Anchor to a
  fixed time of day or pass `now` in.
- **A test does not stub what it guards.** A lock test that replaced the handler with a stub could
  never see a deadlock inside the real handler. Run the real path, with a timeout if a hang is the
  risk.
- **Nothing a test writes lands in live state.** `utils/infrastructure/monitoring/telemetry_paths.py`
  redirects telemetry, corpus writes, the RAG store and the TTRPG world state under pytest; a new
  component that persists anything needs the same. To check the whole suite at once, run it under
  a `sys.addaudithook` that records writes, renames and removes under `memory/`, `knowledge_base/`
  and `logs/`, attributed per test — anything without `.test` in its path is a leak. That is how
  the live world state was found carrying a test's `atk_mod: -5`.
- **Every command answers.** `test_every_command_answers.py` types every `!` command and alias
  through the real registry, dispatcher and handlers, as an ordinary member and as the owner, with
  no argument, a wrong one, a path with a mass mention, and a full-length message; the copy under
  `ttrpg/` does the same for every `!rpg` subcommand, with and without a character. Each must reply,
  must not raise into the dispatcher's "failed. check the logs", must refuse a member what is
  owner-only, and must send nothing Discord would reject for length. There is no voice channel, no
  network and no model in it, so it is also the check of what each command says when those are
  missing. A new command is covered on the day it is added to the registry. What it cannot show
  needs a live server: the voice gateway, a button pressed after its message has aged, and Discord's
  three-second acknowledgement.
- **A test that runs a tool is a tool run.** Import a script's module under any name but
  `__main__` rather than invoking it; several tools have no argument parsing and rewrite the corpus
  whatever they are passed.

## Pre-Flight Health Check

Before pushing a change or starting the bot for the first time, run the health check. It
checks that it is running in the project venv with the required packages (including `davey`), the
Discord token, Ollama and the models, the GPU as `nvidia-smi` reports it, the knowledge base and
the directories it writes to.

```bash
venv/bin/python3 tools/maintenance/health_check.py
```


## GitHub Actions workflows

The quality gate has [its own page](quality-gate.md); the records audio suites
(`records-audio-tests.yml`) and the booth and KAIA//RX pages in Chromium
(`records-browser-tests.yml`) run when their files change. The two that run the unit suites:


- **General unit tests** (`.github/workflows/unit-tests.yml`) run on every pull request and
  every push to `main`. The workflow compiles `utils/` and `tools/`, then runs the baseline
  hygiene/model-call/import checks plus tests selected from changed paths by
  `.github/scripts/run_ci_tests.py`. The selector excludes tests marked `ollama`, `gpu`,
  `slow`, or `network`.
- **RPG unit tests** (`.github/workflows/ttrpg-tests.yml`) run on pull requests and pushes to
  `main` that change `utils/ttrpg/**`, `tools/tests/unit/ttrpg/**`, or the workflow itself.
  This workflow runs the full `tools/tests/unit/ttrpg` directory and also supports manual
  `workflow_dispatch`.

### Focused coverage and the incremental gate

The general unit workflow installs `pytest-cov` and collects coverage while running the same
changed-path-selected offline tests. Each run uploads a machine-readable `coverage.xml` and
`coverage.json` artifact named `offline-unit-coverage`, and publishes a Markdown summary in the
Actions run summary.

The initial ratchet is **20% of added, non-excluded statements in changed `utils/*.py` files**.
Comments, docstrings and the inner lines of a multi-line literal are not statements and are not
measured. A statement in a file the selected tests never imported counts as uncovered; a change with no added production lines under
`utils/` is informational. This is deliberately a changed-line gate rather than a blanket module
or repository threshold, so legacy uncovered code is not made blocking all at once.

The report covers only the focused offline tests selected for the diff. It is not whole-project
coverage and says nothing about hardware, live Ollama, network, or real Discord behavior. Those
acceptance boundaries remain separate. The first uploaded report is the CI baseline for this
focused signal; the threshold can be raised once the artifact history shows a stable trend.

For changes under `utils/ttrpg/`, the general selector also adds the full RPG test directory,
so RPG code changes should receive both workflows. Non-TTRPG changes do not automatically
trigger the RPG-specific workflow. Review the `Focused test files:` list printed by
`run_ci_tests.py`: a green workflow is meaningful only when its test selection covers the
changed behavior.

The selector caps import-derived discovery at 40 test files to avoid turning a change to a
ubiquitous module into a near-full-suite run. That cap must never silently mean zero coverage:
the independent `test_ci_test_selection.py` audit scans every tracked production Python module,
finds modules whose unit/integration importer count exceeds the cap, and requires both an explicit
`RELATED_TESTS` mapping and an independent `REQUIRED_RELATED_TESTS` entry. The existing mapping
tests then verify that the named files exist and are actually selected.

The default repository workflow is a direct push to `main`. When the owner explicitly requests
PRs, verify all required workflows against the exact PR head SHA and merge only after they pass.
A new commit creates a new head and therefore requires fresh checks; do not rely on results from an
older SHA.
