# Repository file-review ledger

This ledger is an **inventory and review tracker**, not a code-quality verdict.

## Scope

`repository-review-ledger.csv` has one row for every tracked file except itself (a file cannot
contain its own blob ID). Each row carries the file's Git blob ID and size, so a later change to the
file is detected rather than inheriting an obsolete "reviewed" mark. The ledger was first taken from
`main` at `b91c34f9807acb3c669b8a85c529dc680b1b63a1` (776 files) and is kept in step with every
commit since. Take the current counts from the CSV, not from this page.

The risk tier is a **triage heuristic based on path and file type**, not a security finding or an
assurance result.

## Review status

Every row starts as `not_reviewed`. The allowed states:

- `not_reviewed`: no complete file-level review has been recorded.
- `reviewed`: a reviewer completed the file review; set `reviewed_blob_sha` to the exact `blob_sha` and record concise supporting evidence.
- `not_applicable`: the file was examined and a code-quality review is not applicable; set `reviewed_blob_sha` to the exact `blob_sha` and explain why in `evidence`.

When a tracked file changes, update its `blob_sha` and reset its review status to `not_reviewed` unless the new blob has itself been reviewed. A review must not carry forward across a blob change.

## Validate the inventory

Run from the repository root:

```bash
venv/bin/python3 tools/maintenance/check_review_manifest.py
```

Run it after adding, removing or changing any tracked file. The checker compares the ledger with
`git ls-files` and rejects missing, new or deleted paths, duplicate rows, stale blob IDs, invalid
status values, and `reviewed` rows without a matching blob and evidence. It does not claim that a
row marked `reviewed` is correct; the reviewer supplies that evidence.

## Remaining audit work

The ledger records coverage, not quality. The file-by-file review, test review, security,
concurrency and persistence analysis, front-end and route audit, sibling-copy check and
environment-dependent acceptance stay outstanding until their rows carry review evidence;
[the roadmap](../ROADMAP.md) tracks the work. **Do not describe the repository as audited because this manifest exists or because its completeness check passes.**
