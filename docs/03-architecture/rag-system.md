# Retrieval

Retrieval is Kaia's long-term memory: it lets her recall past conversations, read the documents
in her library and her own notes and reflections, and know whom she is talking to. It decides what
she can know on any turn.

## Architecture

```mermaid
flowchart TD
    MP[MessageProcessor] --> RF[kaia_rag.py Facade]
    RF --> Q[kaia_rag_query.py\nRouting, hybrid retrieval, scoring]
    RF --> I[kaia_rag_indexer.py\nBackground ingestion]
    RF --> P[kaia_rag_persistence.py\nAtomic persist]

    Q --> BM25[(BM25\nin memory, per index)]
    Q --> VEC[(Vector index\nllama_index)]

    I --> DOCS[knowledge_base/]
    Q --> CO[context_optimizer.py\nlabels and budget]
```

### 1. Ingestion (`kaia_rag_indexer.py`)
- **In the background**: a refresh runs off the event loop, two files at a time, and persists
  every changed index at the end.
- **Reading**: Markdown and text are read directly. DOCX is extracted with
  `docx2txt.process()`. PDFs go through `utils.core.pdf_worker.extract_pdf_file()`, an isolated
  parser worker with bounded input, page, text and process resources; the untrusted PDF object
  graph is never parsed inside the bot process.
- **Parser failures**: if the PDF worker is unavailable, hits a resource limit, or returns no
  extractable text, that file is skipped for the current sweep and its last-good indexed nodes are
  left in place for a later retry. Other parsing exceptions can enter `_handle_corrupt_file`,
  which attempts a Markdown sidecar conversion; for DOCX this uses `docx2txt`, and a successful
  sidecar is indexed on the next sweep. A worker skip is not described as an automatic conversion.
- **Chunking** (`_get_node_parser_for_doc`): documents in 1,024-token chunks with 200 of overlap,
  news briefs split at their `##` headings, conversation logs six turns at a time with one turn
  of overlap. A message too long for one chunk is cut between words, and every part of it opens
  with whose it is and when. A later piece of a passage a dream was about is headed as something she
  read, never as her own thought. Smaller book chunks measured no better on known answers
  (`tools/maintenance/compare_book_chunking.py`).
- **Logs are indexed by their tail**: only what was appended since the last pass, tracked as a byte
  offset with a hash of the indexed prefix; a log rewritten in place is re-indexed whole.
- **File replacement is staged.** Parse and insert the new nodes before retiring last-good nodes.
  A partial old-node delete keeps the replacement, marks the remaining old IDs as stale in both
  the manifest and persisted node metadata, and retries them on a later sweep. A partial insert
  that cannot be rolled back is likewise marked stale and forces a full source rebuild. The
  metadata marker survives a crash between the index snapshot and manifest commit.
- **Stale nodes are never retrieval candidates.** The scorer, whole-document fallback, recent
  highlights and recent-event scan all filter the marker; the internal marker is excluded from
  prompt and embedding metadata. Ingestion-history writes are ancillary and cannot turn a
  committed index update into a reported indexing failure.
- **Typing**: every node gets a `source_type` from its path, most specific first — persona, user
  profile (a profile lives inside its user's log folder), user log, dream, news, her own note,
  snapshot, otherwise general knowledge.
- **Her own notes**: `knowledge_base/kaia_notes/` reaches the prompt labelled `YOUR OWN NOTE`, so
  she treats it as something she wrote, not something she read.
- **Embedding**: `nomic-embed-text` on the **CPU** (`num_gpu: 0`); zero GPU impact.

### 2. Retrieval (`kaia_rag_query.py`)
- **Routing**: the turn's intent picks the indices. A question about a person, a book or a fact
  searches knowledge, logs and profiles; an error or crash question searches knowledge (where the
  guides are) and logs; a dream question only her dreams; small talk
  only profiles and logs. A short request naming a document (30 words or fewer) returns that
  document instead, its opening, its end and the chunks nearest what was asked of it; a long message
  sharing two words with a title is not a request for it.
- **Hybrid search** (`HybridRetriever`): vector similarity and BM25 per index, merged by
  Reciprocal Rank Fusion (k = 60).
- **A text is embedded once per search** (`_embed_once`) and shared by every index the search reads.
  When embedding fails, BM25 can still find both ordinary passages and the asker's own words.
  Addressing her as “Kaia” leaves the subject of “Who is Kaia?”, filenames and quoted messages intact.
- **The keyword half looks only at documents that hold the word** (`SparseBM25`), with the same
  scores as `rank_bm25`: a linked page is a query of thousands of words.
- **Scoring**: per-type boosts, recency decay (a half-life per type: chat logs 90 days, news 30,
  dreams 180; knowledge does not age; `performance.rag_recency_half_life_days` and
  `rag_recency_half_life_by_type` override them), and penalties for audit-flagged nodes.
- **No padding** (`without_padding`): cosine alone scores every chunk 0.8 or better, and the best
  keyword hit ranks first however little it matched, so the top-k is not topped up with whatever
  is nearest. On an ordinary turn a document passage is kept only if it is about the message
  (`SimpleBM25Retriever.on_topic`: it holds a rare word of it, and a fair share of what it says),
  even when both searches found it. A question also keeps the nearest two by meaning. A document
  the turn names is kept either way: two words of its title, or one that few documents hold.
- **A filename match is on the words that name something**: the question's and the title's common
  words (`_FILENAME_NOISE`), bare numbers and the speaker's own names do not count.
- **Whose a folder is** comes from `rag_utils.log_owner` alone: `<name>_<id>` for a server account, the
  whole name for an account elsewhere (`social_twitch_<login>`), and `LINKED_ACCOUNTS` for the two
  that are one person.
- **Whose logs**: a question about "me" or about her is scoped to the asker. A question naming
  someone ("who is starkind") also reaches that person's logs and profile, found by any name they go
  by: their `user_logs/` folder's, the display names heading their newest logs, and the first word
  of a longer name when it is nobody else's (`names_people_go_by`). Their own lines are read first
  (`about_person`), as the asker's are on a question about their own life (`own_life`). That person's
  history is searched by meaning and by keyword and the two ranks are combined
  (`_person_candidates`); the best four passages are read in that order, however old. The lines
  nearest the question are also put beside it (`told_note`), and the reply is written at
  `rag_temperature` without the repeat penalty, which falls on the words quoted to her. A profile
  only ever reaches a turn about the asker or about someone the turn names. A recall note draws on
  one identified speaker and excludes replaced entries. If the note fails, the ranked passages remain.
  A post of her own (her feed, the overnight log, the Sunday letter) has no asker. Its primary and
  news searches leave out personal recall notes, logs, profiles and conversation snapshots
  (`message_processor.without_peoples_words`).
- **A document is picked whole only when its own words name it.** What kind of file it is
  ("transcript", "report"), single letters and small words name nothing, a name that fits several files
  names none, and her reflections on a person or a book need their file name. Otherwise the ordinary
  search answers. "The transcript about it", in reply to a line of hers, is looked up with that line.
- **"Did you read that transcript?" names none, and means one.** A document spoken of as hers to have read
  is found by the room's talk or by its date (`meant_document`), and read whole (`retrieve(document=…)`).
- **Someone speaking of themselves by name** ("starkind thinks…") is not asking about the documents
  that hold it: the speaker's names are left out of the search of the knowledge index.
- **News** is left out unless the turn is about news; a turn asking for what is current is also
  offered the newest briefs on its topic. "Thoughts on the news" asks for them too, unless it names a period.
- **A recap** ("what did i miss", "recap yesterday") does not use the index. It reads the logs
  themselves through `chat_turns`, for exactly the time asked about (`recap.window`), in passages with
  a new one after an hour's pause. An index chunk has one time for six turns, so it cannot say what
  was said since five. On the server it reads the server's logs, a platform's when the question names
  it; asked from a platform, only the asker's own. When nothing was said, that is the answer.
- **"Summarise <file>"** reads that whole file, not a search over it. People's logs and profiles are
  not documents and never match. Of a file longer than 16 passages it takes the opening, the middle
  most like the request and the end, each labelled with which part it is: the name is matched against
  the manifest, a file named outright that the index has not reached yet is read from disk, and a
  named file that does not exist reaches her as `DOCUMENT NOT FOUND`, never the nearest title by
  word overlap.

### 3. Into the prompt (`context_optimizer.py`)
Each retrieved chunk is labelled by what it is, because the label is how she knows whether she
said it, thought it or read it: `CONVERSATION HISTORY` (with speaker and date; the speaker under
the name they go by now, in the heading and on the lines, whatever their log folder is called),
`USER PROFILE SUMMARY`, `CONVERSATION SNAPSHOT`, `INTERNAL REFLECTION (DREAM)` for her
reflections, `YOUR OWN NOTE`, and `<recorded_knowledge>` for documents and the source fragment a
dream was about. Whatever does not fit the retrieval budget is dropped here; there is no second
budget downstream.

### 4. Persistence (`kaia_rag_persistence.py`)
- **JSON manifest** (`file_manifest.json`): each file's mtime, size, node ids and index. A file is
  re-indexed when its mtime or size changes.
- **A missing disk is not a clean-out**: when 50 files or more, and over half of them, are gone at once,
  nothing is removed until `reindex_rag.py --prune-missing` says it was meant.
- **Reconcile**: every refresh removes nodes with no embedding, no source file, a deleted or
  excluded file, or persona text (`CLAUDE.md` §10, *The index*).
- **Storage**: all indices live in `memory/rag_storage/`, one directory per index, written
  atomically.
- **BM25** lives in memory only (no pickle): it is built from the docstore on first use, in a worker
  thread, and dropped from `bm25_cache` whenever its index changes. Concurrent searches share the
  build. If the index changes during that build, the search retries once with fresh data.
  `--eager-rag-warm` builds them
  all at boot.

### 5. Checking it
`tools/diagnostics/ask_index.py "<question>"` runs the same retrieval a chat turn does against a
copy of the live index and prints what comes back. Ask it the way a user would: routing and
scoping depend on the wording.

## The indices

| Index | Source | Holds |
|:--|:--|:--|
| `user_profiles` | `knowledge_base/user_logs/*/user_profile.md` | Summarised facts about specific users |
| `logs` | `knowledge_base/user_logs/` | Raw conversation history |
| `dreams` | `knowledge_base/kaia_dreams/` | Nightly reflections, plus `consolidated/` — one document per book, person and topic |
| `knowledge` | everything else indexed: `books/`, `documents/`, `news/`, `transcripts/`, `kaia_notes/`, `runtime/` | Books and documents, news, transcripts, her notes, and `!snapshot` conversations |

There are four populated indices, not one per folder. `index_types` in `kaia_rag_indexer` also
creates a fifth, `persona`, which stays empty because the persona is put into every prompt whole
rather than retrieved. The folder layout is in
`knowledge_base/README.md`.

Deliberately **not** indexed: `_ingress/` (staging), `_quarantine/` (pulled out of the corpus),
any dot-directory (where compaction and consolidation keep the originals they superseded), and
`news_summary_*`, the `!news` quick reference that condenses the same day's brief (what she thought of
one, under `kaia_dreams/`, is hers and is indexed).

Only `title` and `user_name` are embedded with a chunk's text; the rest of a
node's metadata (path, offsets, timestamps, scores) is excluded from the vector.

## Specifications

- **Embeddings**: `nomic-embed-text`, on the CPU while the bot runs and on the GPU for an
  offline `reindex_rag.py` rebuild
- **Top K**: `performance.rag_top_k`, default 12; a diagnostic turn takes 15
- **RRF**: k = 60
- **Locking**: one refresh at a time; a refresh requested during one runs straight after it.
- **Vector search** scores every top-k query — filtered ones included — from a cached, normalised
  matrix of the store's embeddings, rebuilt when the store changes, so no query holds the GIL long
  enough to stutter music playing in voice.

## PDFs

Every PDF goes through one isolated parser (`utils/core/pdf_worker.py`), one child at a time per bot
process. Each caller sets its own limits: a chat link is small and waits one second for the slot, the
indexer gets more memory and time, and a file it could not parse keeps its last-good nodes until a
later sweep. Nothing falls back to parsing a PDF in the bot process.
