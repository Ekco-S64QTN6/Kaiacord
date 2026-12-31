# Tests

The layout, conventions and fixtures of the suite. How to run it and what CI selects are in
[Testing](../../docs/04-development/testing.md).

```
tools/tests/
├── unit/              # Component tests, mostly isolated; some carry slow/ollama markers
├── integration/       # More than one subsystem together, and anything that needs a live service
├── browser/           # The DJ booth and KAIA//RX pages driven in Chromium with Playwright
├── fixtures/          # Recorded data a test reads (not tests): the stance harness's real replies
├── live_write_guard.py # Audit hook: fails the run on any write under memory/, knowledge_base/ or logs/ outside a .test path
└── conftest.py        # Repo root on sys.path, the guard, and the autouse fixtures below
```

Configuration lives in `pytest.ini` at the repo root: `testpaths`, marker
declarations, `--strict-markers`, and the asyncio loop scope.

Everything under `tools/tests` named `test_*.py` is collected. What keeps a test
that needs Ollama, a GPU, or public internet out of an ordinary run is its markers:
anything that reaches the daemon must carry `ollama`, GPU-dependent work carries `gpu`,
slow sweeps carry `slow`, and public-internet access carries `network`. Without those
markers, a suite run can reach a live service or load a model and evict the one she answers with.

The directory doesn't decide it: an unmarked test in `unit/` that embeds through the bot's
Ollama runs on every "no external services" run. `journalctl -u ollama` during a suite run is
the check: it should show no `/api/embed` or `/api/chat` at all.

## Running

```bash
venv/bin/python3 -m pytest                                          # everything (loads gemma3:12b)
venv/bin/python3 -m pytest -m "not ollama and not gpu and not slow and not network" # no external services
venv/bin/python3 -m pytest tools/tests/unit -q -m "not ollama and not gpu and not slow and not network" # isolated unit tests
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent
```

A directory path alone does not deselect marked tests. When running a subset such as
`tools/tests/unit/`, apply the same marker filter unless you deliberately want to run
slow/model/GPU/network checks. Markers classify tests; they do not skip them automatically.

## Markers

| Marker | Meaning |
|:--|:--|
| `slow` | Takes more than a couple of seconds |
| `gpu` | Needs a GPU and a loaded model |
| `ollama` | Needs a running Ollama daemon |
| `network` | Reaches the public internet |
| `integration` | Exercises more than one subsystem |
| `swallows` | A feature failing quietly is what the test is about (see below) |

`--strict-markers` is on: an undeclared marker is an error, not a silent
no-op. Add new ones to `pytest.ini`.

## Suite hygiene

`unit/test_suite_hygiene.py` enforces properties of the suite itself. A test file
that asserts nothing passes by not raising, and a test of a private copy of the
implementation tests nothing that ships. The checks:

- **Every collected file asserts something.** A smoke test whose only job is
  "this runs against a real service without raising" goes in
  `ASSERTLESS_ALLOWLIST` with a one-line reason; the list is a backlog to
  shrink, not a permanent exemption.
- **No hardcoded home directories,** so the suite runs on any machine.
  `/home/user/...` inside synthetic fixture data is fine: it is a path shape,
  never opened.
- **No module-level execution.** pytest imports every file during collection,
  so an `asyncio.run(main())` at import runs on every suite run (one unloaded the
  production model). Guard scripts with `if __name__ == "__main__":`.
- **No writes into `memory/`.** Use `tmp_path` or `monkeypatch`. The hygiene
  test sees only what it scans; `live_write_guard.py` sees every write.

## Notable suites

| File | Covers |
|:--|:--|
| `test_suite_hygiene.py` | Invariants of the suite itself (see above) |
| `test_command_registry.py` | `!` command routing, `!help` rendering, admin gating |
| `test_fractal_flame.py` | `!art` tone mapping, quality gate, accumulator |
| `test_desire_engine.py` | Needs vector driving proactive initiation |
| `test_reactions_and_logging.py` | Emoji selection and log payload compaction |
| `test_memory_layer_regressions.py` | Observation digest, belief and relationship eviction |
| `test_response_filters.py` | Post-generation filter behaviour |
| `test_filter_overstripping.py` | Over-stripping incidents |
| `test_rpg_hardening.py` | Record ids, purchase limits, character names, the caravan's stock |
| `test_untrusted_outside_text.py` | Text from users, feeds, scraped pages and models cannot break what it is put into |
| `test_dm_privacy_and_identity.py` | A private turn stays out of the diagnostic logs; no role or `@everyone` pings |
| `test_maintenance_tool_writes.py` | Tools that rewrite corpus files: append lock, atomic documents, repeatable rollups |
| `test_source_guards.py` | Guards checkable only by reading the code (text pins; the file says which fix each protects) |
| `test_every_command_answers.py` | Every `!` command and alias through the real dispatcher, as a member and as the owner |
| `test_chat_model_calls.py` | Every model call sends the shared runner options and `keep_alive=-1` |
| `test_docs_current.py` | The docs against the code: every command documented, links and anchors resolve, nothing links into `docs/reports/` |
| `test_swallowed.py` | A failure a feature swallowed is said once, counted, and fails the test it happened in |
| `test_config_options.py` | Every option in the defaults is read, and every option read is in the defaults |
| `test_daily_clock.py` | The daily jobs keep their hour through a clock change, and talk from just before midnight is still in the digest |
| `test_finetune_serving.py` | The serving fine-tune: the chat template it renders, the reply loss equal to the whole sequence's, the prompt read once and its cache freed with its loss |

## CI coverage

CI runs the tests selected for the changed paths and gates on coverage of the added `utils/`
lines; [Testing](../../docs/04-development/testing.md#continuous-integration) has the details.

## Writing a test

Assert on behaviour, against the real implementation:

```python
from utils.infrastructure.system.rate_limiter import RateLimiter

def test_blocks_past_the_limit():
    rl = RateLimiter(requests_per_minute=3)
    for _ in range(3):
        rl.is_allowed(1)
    assert rl.is_allowed(1) is False
```

Anything touching the filesystem takes `tmp_path`. Anything needing a service
carries the matching marker. If an expectation is right but the code does not
meet it yet, use `pytest.mark.xfail(strict=True, reason=...)`: that keeps the
expectation visible and fails loudly if the behaviour is ever fixed, which
deleting the test would not.

## Fixtures

`conftest.py` installs `live_write_guard`, which fails the run and names the test for any write under
`memory/`, `knowledge_base/` or `logs/` outside a `.test` path, and these autouse fixtures:

- `_no_live_teardown` replaces the GPU manager's `unload_all_models`, `force_clear_gpu` and
  `kill_orphaned_runners` with recorders; a test that calls one fails, so no test can unload the
  live model.
- `_her_day_per_test` gives each test an empty day of her own (`kaia_day`) and no weather, meteor
  showers or recorded stations, so a note never depends on which tests ran before it.
- `_nothing_wrong_was_swallowed` fails a test in which a feature's own mistake (`NameError`,
  `AttributeError`, `TypeError`, `ImportError`) was swallowed or only logged, unless it is marked
  `swallows`.
- `_no_replies_swap_back` clears `prompt_prefix`'s client, so no test's model call queues the
  replies model to load back.

Otherwise use pytest's own `tmp_path` and `monkeypatch`, and put a shared fixture in `conftest.py`
when a second test needs it.
