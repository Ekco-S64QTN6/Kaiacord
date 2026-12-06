# Contributing to Kaiacord

Thanks for your interest in contributing. This guide covers the PR workflow. The runtime
constraints, architecture rules, and subsystem invariants live in
[`CLAUDE.md`](CLAUDE.md) — that is the canonical developer directive, and this file does not
repeat it.

## Before You Start

1. **Read [`CLAUDE.md`](CLAUDE.md).** Especially §2 (running and validating), §3 (registry
   integrity), and §12 (files with live data).
2. **Read the relevant design doc** before modifying any system:
   - Combat/classes/equipment → `docs/ttrpg/aethelgard_system.md`
   - Lore, NPCs, world → `docs/ttrpg/aethelgard_lore_bible.md`
   - Balance targets → `docs/ttrpg/aethelgard_system.md` (Balance targets)
3. **Check open issues** — if someone's already working on it, coordinate.

## Setup

Python 3.12+, a virtualenv with `requirements.txt` installed, and — for anything that actually
generates text — a running Ollama. You do **not** need a Discord token to validate most changes.

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt -c requirements.lock
```

Use `venv/bin/python3`, not the system interpreter. `CLAUDE.md` §2 explains what goes wrong
otherwise, and why the failure surfaces hours later somewhere unrelated.

## Validating

```bash
# The default invocation — excludes Ollama, GPU, slow and network tests
venv/bin/python3 -m pytest -q -m "not ollama and not gpu and not slow and not network"
# Test counts change as coverage grows; use the result from your own run.

# One file, or one test
venv/bin/python3 -m pytest tools/tests/unit/test_combat_concurrency.py -q
venv/bin/python3 -m pytest tools/tests/unit/test_response_filters.py::test_harden_is_idempotent

# Import and exercise the code you changed — this is the strongest check
venv/bin/python3 -c "from utils.ttrpg.combat_engine import *; print('ok')"
```

CI lints for outright errors and holds changed files to their existing type-check state
([Quality gate](docs/04-development/quality-gate.md)); there is no formatter and no style gate, so
a green suite plus an exercised code path is the bar. A bug fix comes with a test that fails without the fix — run it against
a clone without the fix to be sure. New tests go in `tools/tests/unit/`; see `tools/tests/README.md` for the markers and the
suite-hygiene rules (every collected file must assert, no hardcoded home directories, no
module-level execution, no writes into `memory/`).

**Don't run `python Kaiacord.py`** to test a change. That starts a live Discord client against a
real token. Import the module and call the function instead.

If you modified a data registry, run the five integrity checks in `CLAUDE.md` §3 and verify
referential integrity:

```bash
timeout 10 venv/bin/python3 -c "
exec(open('utils/ttrpg/monster_registry.py').read())
rows = [r for t in ENCOUNTER_TABLES.values() for r in (sum(t.values(), []) if isinstance(t, dict) else t)]
missing = [k for k, w in rows if k not in MONSTERS]
print('BROKEN REFS:', missing) if missing else print('OK')
"
```

## How to Contribute

### 1. Fork & Branch

```bash
git checkout -b your-branch-name
```

Branch naming: `fix/description`, `feat/description`, or `balance/description`.

### 2. Make Your Changes

- **One logical change per PR.** Don't mix a bug fix with a balance pass.
- Follow the architecture rules in `CLAUDE.md` §4 — deterministic state stays in Python, atomic
  writes (`utils/core/atomic_write.write_atomic`), `secrets` for security-relevant randomness,
  blocking work off the event loop.

### 3. Commit

```
[area] Brief description

# Examples:
[ttrpg] Add owlbear stat block
[combat] Cap pet DEF bonus in soft-cap calculation
[music] Re-jitter trance arrangement timings
[docs] Update balance review with T5 audit
```

Areas: `ttrpg`, `combat`, `fishing`, `housing`, `alchemy`, `core`, `docs`, `config`, `kaia`,
`art`, `music`, `infra`, `social`

### 4. Open a PR

- Describe **what** you changed and **why**.
- If it's a balance change, include the before/after numbers.
- If it's a bug fix, describe how to reproduce the bug.

## What We're Looking For

Open work, with a decision on each, is in [`docs/ROADMAP.md`](docs/ROADMAP.md). Good first contributions:

### 🟢 Easy Picks
- Add alchemy recipes (the discovery tables support more than exist)
- Add monster stat blocks for gaps in tier coverage
- Fix data consistency issues in registries
- Improve item descriptions and flavor text

### 🟡 Medium
- Expand seasonal monster pools
- More Spine of the World floor variety (rare spawns per zone; see the roadmap)

### 🔴 Hard (Coordinate First)
- Combat engine balance changes (defense soft-cap, lifesteal caps)
- The command handlers (`utils/ttrpg/rpg_*_handler.py` and their compatibility adapters; high blast radius)
- New game systems (require design doc approval first)

## Files with live data

`.env`, `memory/`, `Kaiacord.py`, `knowledge_base/kaia_persona.md`, `config/` and
`knowledge_base/user_logs/` hold secrets, live state, the owner's settings or real messages.
`CLAUDE.md` §12 says how to change each one safely.

## Code Review

All PRs are reviewed by a human before merge. Common rejection reasons:

1. **Broke referential integrity** — added an item to a loot table but not the registry
2. **Wrong indentation** — `droppable_only` at 4-space instead of 8-space indent
   (`CLAUDE.md` §3)
3. **Balance violation** — item stats exceed the tier budget table
4. **Scope creep** — PR does three unrelated things
5. **No validation** — didn't run the suite

## Questions?

Open an issue with the `question` label.

## Security Issues

Do not open an issue or a PR for a vulnerability. Report it privately as described in
[SECURITY.md](SECURITY.md).

## Licensing

Kaiacord is released under the [MIT License](LICENSE). By submitting a pull request you agree
that your contribution is licensed under the same terms.
