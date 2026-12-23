# knowledge_base

Everything Kaia can retrieve, plus the staging areas she cannot. Read this before adding a
folder; [Retrieval](../docs/03-architecture/rag-system.md) explains how it is indexed.

## Indexed

| Folder | What it is | Naming |
|:--|:--|:--|
| `books/` | Full texts, ingested from EPUB/PDF | `Book - <Title> by <Author>.md` |
| `documents/` | Essays, blog posts, reports, specs: prose from the web | `<Topic> - <Title>.md` |
| `news/` | Daily briefs (`news/daily/`) and tech updates (`news/tech_updates/`) | dated |
| `transcripts/` | Podcast and talk transcripts | `<Topic> - <Title>.md` |
| `kaia_dreams/` | Her own reflections. `consolidated/` holds one document per subject | see below |
| `kaia_notes/` | Notes she keeps when she says she is keeping one (`utils/core/kaia_notes.py`): what was shared and what she made of it. Retrieved labelled as her own note. Deliberately **not** in `process_ingress.ALLOWED_FOLDERS`: nothing a user downloads may be filed as her note | `<name>.md`, dated sections |
| `user_logs/` | Per-user interaction history, and each person's `user_profile.md` (its own index). A turn sees the logs and profile of the asker and of anyone it names | `interactions_<date>.md` |
| `runtime/` | What the running bot wrote: `snapshots/`, conversations saved by `!snapshot`, retrieved labelled as a conversation snapshot (`!sysmon` writes `memory/sysmon/`, which is not indexed) | timestamped |

`kaia_persona.md` sits at the root and is special: the persona goes into every prompt whole, is
never truncated, and is never indexed as a document. `kaia_home.md` beside it holds her
apartment's standing facts (the tank, Pixel, the sign, the coffee); a message
that mentions one gets that section beside it (`utils/core/kaia_home.py`), and
it is never indexed either.

## Not indexed

| Folder | Why |
|:--|:--|
| `_ingress/` | Staging. `!download` and `!youtube` write here; `process_ingress.py` files each document into an allow-listed folder. The exclusion is what makes those commands safe to leave open to everyone. |
| `_quarantine/` | Files pulled out of the corpus for a person to look at: unparseable (`corrupt_files/`), dream files that are not reflections (`dreams/`, by `triage_dreams.py`), thin pages (`thin_pages/`, by the corpus audit). No tool deletes from it. |
| `.compacted_backup/`, `.dream_archive/`, `.test/` | Working data. **Any dot-directory is skipped**: these hold the originals that compaction and consolidation superseded, and indexing them would hand her the summary *and* everything it summarised. |

## The folding tools

`kaia_dreams/` accumulates one small file per night, which is right for writing
and wrong for retrieving. These tools fold it, each a dry run by default and
reachable from `kaia-tools.sh` → Dreams & Curation:

- `triage_dreams.py` sorts `kaia_dreams/` and quarantines what is not a reflection.
- `consolidate_dreams.py` writes one document per book, person and topic, and **extends** an
  existing document rather than replacing it. A draft that reads as an essay, a review or a comment
  on the task is rejected (`reads_as_essay`).

They run weekly from `_make_dream_curation_task` (`dream_mode.auto_curate`).

## Adding a folder

A new top-level folder has to be added in three places or it will half-work:

1. `process_ingress.ALLOWED_FOLDERS`, or a sidecar naming it files the document into `documents/`
   instead.
2. `enrich_metadata.knowledge_dirs`, or its frontmatter is never backfilled.
3. `kaia_rag_indexer`, only if it needs a `source_type` of its own.

`tools/tests/unit/test_kb_structure.py` checks 1 against what is on disk.
