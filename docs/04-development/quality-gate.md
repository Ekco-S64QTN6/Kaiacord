# Quality gate

What CI checks besides the tests, what each check blocks, and the baseline it started from
(measured 12 November 2026 on `main`). Each gate blocks only what was already clean when it was
turned on, so the rollout is gradual on purpose.

| Check | Workflow | Tool (pinned) | Scope | Fails the run |
|:--|:--|:--|:--|:--|
| Lint | `quality.yml` | ruff 0.17.4 | whole repository, error rules only | yes |
| Type ratchet | `quality.yml` | mypy 2.4.1 | changed `utils/*.py` files, against their base | yes |
| Style count | `quality.yml` | ruff 0.17.4 | `utils`, `tools`, `.github` | no, run summary only |
| Dependency audit | `dependency-audit.yml` | pip-audit 2.10.1 | `requirements.lock` | yes for requirements-changing PRs, and weekly on an advisory that has a fix; report-only on push and manual runs |
| Changed-line coverage | `unit-tests.yml` | pytest-cov | added statements in changed `utils/*.py` | yes, 20% floor |

There is no formatter, and no check rewrites a file.

The 20% changed-line coverage floor applies only to added statements in changed `utils/*.py`
files ([Testing](testing.md#coverage-of-changed-lines)). It does **not** measure HTML, CSS or
JavaScript under `assets/`; those pages are covered by the browser tests in `tools/tests/browser/`.

## Running the checks locally

Neither tool is in `requirements.txt`; the bot does not need them.

```bash
venv/bin/python3 -m pip install ruff==0.17.4 mypy==2.4.1 pip-audit==2.10.1
venv/bin/ruff check .                                  # the lint gate; reads ruff.toml
venv/bin/python3 tools/maintenance/type_ratchet.py       # the type ratchet, against origin/main
venv/bin/pip-audit -r requirements.lock --no-deps --desc off   # the dependency audit
```

To move a pinned tool version, change it in the workflow and in this file in one commit, and
re-measure the baseline below first: a newer release can add findings to rules already selected.

## Lint

`ruff.toml` selects `E9`, `F63`, `F7` and `F82`: syntax errors, comparisons that are always wrong,
statements that cannot run where they are, and undefined names. These are faults, not style, so
the gate runs over the whole tree and not only the files a change touches.

Baseline: two findings, both `F821`. `utils/admin/logscan.py` read a local that was only bound
later in the same loop (now pre-initialised). `utils/audio/records.py` names `beatgrid.Grid` in a
quoted dataclass annotation that is never evaluated: it imports the name under `TYPE_CHECKING`. No
file is excused from a rule: an excuse for one name let every undefined name in that file through.

The classic style set (`E4,E7,E9,F`) stood at 1,298 findings and is reported, not gated:

| Rule | Count | | Rule | Count |
|:--|--:|:--|:--|--:|
| `F401` unused import | 376 | | `E741` ambiguous name | 62 |
| `E701` statement after a colon | 367 | | `F811` redefined while unused | 60 |
| `E402` import not at top | 100 | | `F841` unused variable | 45 |
| `F541` f-string without placeholders | 97 | | `E731` lambda assignment | 41 |
| `F405` name from a star import | 76 | | others | 74 |

A rule moves into `ruff.toml` when its count is zero, in a commit that only fixes that rule.
Many `E402` and `F401` hits are deliberate (imports inside a `try`, re-exports), so those two
need per-file decisions, not `--fix`.

## Type ratchet

`tools/maintenance/type_ratchet.py` runs mypy on each changed `utils/*.py` file twice, at the merge
base and at the head, and fails when a file's error count rose. The base commit is the baseline,
so nothing is stored and nothing needs regenerating. A new file starts from zero.

Flags: `--ignore-missing-imports --follow-imports=skip`. A file is judged on its own text, so an
error elsewhere cannot fail an unrelated change, and the job needs no project dependencies. The
cost is that cross-module type errors are not seen. Counts are compared per file, so a change that
fixes one error and adds another in the same file passes.

Baseline with those flags: 607 errors in 100 of 268 files under `utils/` (`core` 196, `ttrpg` 130,
`audio` 108, `commands` 43, `radio` 42, `social` 32, `infrastructure` 28, `news` 15, `admin` 12,
`sky` 1). The largest classes are `attr-defined` 163, `var-annotated` 80, `assignment` 77,
`arg-type` 77 and `union-attr` 67.

## Dependency audit

`pip-audit -r requirements.lock --no-deps` runs weekly, on demand, and on pushes and pull requests
that change `requirements.txt`, `requirements.lock` or the audit itself. The resolved requirements
graph is a **blocking gate on pull requests**: a known advisory, a failed audit command, a missing
JSON result, or an invalid or incomplete report fails the check. The workflow runs pip-audit once,
preserves its JSON output, and builds the Markdown summary and artifact from that same result.

The **weekly run fails when there is something to do**: an advisory a newer version fixes, or a scan
that could not be verified. An advisory without a fix is shown and does not fail it (pip-audit reports
no severity to go by). Pushes and manually dispatched runs are explicitly **report-only**: they publish
findings and scan errors to the summary and artifact, but do not fail the workflow.
A nonzero scanner exit or invalid report is never described as a clean scan in either mode.

### Pins that answer advisories

Packages that handle untrusted input are pinned at or above their last fixed release:
`pypdf==7.2.0`, `Pillow>=13.0.0`, `aiohttp==3.14.4`, `nltk==3.10.4`, `markdownify==0.14.1`,
`python-dotenv==1.2.2`. A pin is not the whole mitigation for `pypdf`: every path that parses a
PDF (linked context, public download, retrieval ingestion and recovery, dream snippets) goes
through `utils/core/pdf_worker.py`, one process-wide parser at a time, with bounded input, page and
text sizes and per-child address-space, CPU and wall-clock limits. The download path has a larger
allowance but shares the same single worker. The chat path waits one second for it; indexing waits
up to the worker queue budget; nightly dream extraction drains its bounded batch one file at a
time. `llama-index-readers-file` is not installed, because it caps pypdf below 7: text, Markdown
and DOCX are read directly.

`discord.py==2.7.1` is installed without its `[voice]` extra, which requires `PyNaCl<1.6`
(CVE-2025-69277). `PyNaCl>=1.6.2` and `davey>=0.1.6,<0.2` are listed separately, and the voice
client checks for them at runtime. Discord refuses voice without DAVE encryption (close code 4017),
which `davey` provides. It stays below 0.2 until discord.py drives that version's transition API: with
2.7.1, 0.2 encrypts every frame under a key no listener holds, so a set plays to nobody and nothing is
logged. A regenerated lock can move such a pin, so read every line of its diff. No FastAPI or Uvicorn application exists (the dashboards use
standard-library HTTP servers), so that stack is not installed.

The audit covers the declared requirements graph only: not every package in the deployed
environment, and not the fine-tuning stack (`torch`, `transformers`, `datasets`, `accelerate`,
`peft`), which has its own `finetune/requirements.txt`.

### Policy

- Every requirements-changing PR must produce a valid, non-empty JSON dependency report and a
  successful pip-audit command with zero known advisories. Vulnerabilities and scanner/resolver
  failures both fail the PR check.
- The weekly run fails on an advisory with a fixed version and on a failed or invalid scan.
- Pushes and manually dispatched runs remain report-only, but must distinguish a clean result,
  known advisories, and a failed/invalid scan in their summary and artifact.
- An advisory against a package that handles untrusted input (`pypdf`, `Pillow`, `aiohttp`,
  `beautifulsoup4`, `markdownify`) is fixed by raising the pin, with the suite run and the path
  exercised before it reaches the deployment.
- An advisory that does not apply is recorded as `--ignore-vuln <ID>` in the workflow, with a
  comment saying why and the date. No blanket ignores.

## Reproducible installs

`requirements.txt` is the hand-edited list of direct dependencies, several with lower bounds only.
`requirements.lock` is everything pip resolves it to, transitive packages included, for the
deployment's interpreter (CPython 3.12, linux x86_64), with a hash of the `requirements.txt` it
came from. CI and the deployment install `pip install -r requirements.txt -c requirements.lock`;
the dependency audit reads the lock (`pip-audit -r requirements.lock --no-deps`), so it audits the
graph that is installed. After editing `requirements.txt`, run
`venv/bin/python3 tools/maintenance/lock_requirements.py --write` and commit both: CI runs the
same tool's check first and fails on a stale lock, and `test_requirements_lock.py` checks every
direct requirement is pinned within its range.
