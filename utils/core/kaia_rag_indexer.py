"""
RAG Indexer Mixin — Document Ingestion & Processing
=====================================================

Contains all document-related operations for KaiaRAG:
- NLTK pre-loading
- Node parsing and chunking
- File scanning and change detection
- PDF/DOCX conversion
- Document indexing (regular + log tail)
- Corrupt file handling
- Index persistence after updates
- Knowledge base refresh orchestration
"""

import os
import re
import asyncio
import functools
import json
import traceback
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple, Set

import docx2txt
import yaml

from llama_index.core import (
    VectorStoreIndex, StorageContext, load_index_from_storage, Document,
)
from utils.core.frontmatter import parse_frontmatter
from utils.core.rag_utils import inside_folder, log_owner
from utils.infrastructure.logging.swallowed import swallowed
from llama_index.core.node_parser import SentenceSplitter

from utils.infrastructure.logging.kaia_logger import (
    log_success, log_info, log_warning, log_error, log_critical, log_action, log_debug
)
from utils.infrastructure.system.shutdown_fixed import shutdown_manager


def _read_non_pdf_document(file_path: str) -> str:
    """Read the remaining supported text/DOCX formats without the PDF reader plugin."""
    if file_path.lower().endswith(".docx"):
        return docx2txt.process(file_path) or ""
    with open(file_path, "r", encoding="utf-8", errors="replace") as source:
        return source.read()


async def _await_thread_and_drain(func, *args, **kwargs):
    """Run blocking work without allowing cancellation to orphan its worker thread.

    Cancelling the task awaiting asyncio.to_thread() does not stop the thread.
    Keep this coroutine alive until that thread has exited, then propagate the
    cancellation so the owning refresh retains its index lock and registry
    ownership for the complete lifetime of every mutating worker.
    """
    worker = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    cancelled = False
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled = True
            # A repeated cancellation must not release the owner while the
            # non-cancellable synchronous worker still has access to live state.
            continue
        except Exception:
            if not cancelled:
                raise
            break

    if cancelled:
        try:
            worker.result()
        except BaseException as exc:
            # Retrieve the result/exception so the worker task is not left with
            # an unobserved failure while cancellation remains the caller result.
            if not isinstance(exc, asyncio.CancelledError):
                log_warning(
                    f"RAG worker ended during cancellation drain: "
                    f"{type(exc).__name__}: {exc}"
                )
        raise asyncio.CancelledError

    return worker.result()


def _say_loading(key: str, label: str, done: int = 0, total: int = 0) -> None:
    """Tell the music what is running: a set is not started into it."""
    try:
        from utils.audio import voice_busy
        voice_busy.loading_step(key, label, done, total)
    except Exception:
        pass


def _loading_over(key: str) -> None:
    try:
        from utils.audio import voice_busy
        voice_busy.loading_done(key)
    except Exception:
        pass


def _says_when_loaded(key: str):
    """The step `key` is over when the function returns, however it does."""
    def wrap(fn):
        @functools.wraps(fn)
        def call(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            finally:
                _loading_over(key)
        return call
    return wrap


def _restore_last_good_index(itype_dir: str, old_dir: str, itype: str):
    """Validate and promote the retained last-good snapshot without losing either copy.

    The caller holds the persistence transaction lock. Validate the backup before
    moving the live directory; if validation or promotion fails, keep the original
    live and backup paths intact. Every directory-entry transition is synced in
    the shared parent before recovery advances to the next state.
    """
    import shutil
    from utils.core.atomic_write import fsync_directory

    parent_dir = os.path.dirname(os.path.abspath(itype_dir))

    def sync_parent() -> None:
        fsync_directory(parent_dir)

    # Do not disturb the live path until the fallback has independently loaded.
    load_index_from_storage(StorageContext.from_defaults(persist_dir=old_dir))

    quarantine_dir = f"{itype_dir}_corrupt"
    suffix = 1
    while os.path.lexists(quarantine_dir):
        quarantine_dir = f"{itype_dir}_corrupt_{suffix}"
        suffix += 1

    live_moved = False
    backup_moved = False
    try:
        if os.path.lexists(itype_dir):
            os.rename(itype_dir, quarantine_dir)
            live_moved = True
            sync_parent()

        os.rename(old_dir, itype_dir)
        backup_moved = True
        sync_parent()
        restored = load_index_from_storage(
            StorageContext.from_defaults(persist_dir=itype_dir)
        )
    except Exception:
        rollback_errors = []
        if backup_moved and os.path.lexists(itype_dir) and not os.path.lexists(old_dir):
            try:
                os.rename(itype_dir, old_dir)
                sync_parent()
            except Exception as exc:
                rollback_errors.append(f"backup: {exc}")
        if live_moved and os.path.lexists(quarantine_dir) and not os.path.lexists(itype_dir):
            try:
                os.rename(quarantine_dir, itype_dir)
                sync_parent()
            except Exception as exc:
                rollback_errors.append(f"live: {exc}")
        if rollback_errors:
            raise RuntimeError(
                f"Could not roll back {itype} snapshot recovery; retained artifacts "
                f"are {itype_dir}, {old_dir}, {quarantine_dir}: "
                + "; ".join(rollback_errors)
            )
        raise

    if live_moved:
        try:
            if os.path.isdir(quarantine_dir) and not os.path.islink(quarantine_dir):
                shutil.rmtree(quarantine_dir)
            else:
                os.remove(quarantine_dir)
            # Promotion was already synced, so a cleanup-sync failure can only
            # leave the corrupt quarantine entry to reappear after a host crash.
            # The validated live snapshot remains the durable recovery point.
            sync_parent()
        except OSError as exc:
            log_warning(
                f"Could not durably remove quarantined corrupt {itype} snapshot "
                f"{quarantine_dir}: {exc}"
            )

    log_warning(f"Restored {itype} index from validated last-good snapshot {old_dir}.")
    return restored


class ConversationTurnSplitter:
    """
    Splits structured conversation logs by turn groups.
    Avoids NLTK entirely — uses regex on [TIMESTAMP] Speaker: markers.
    Each chunk is N complete turns, preserving timestamps for accurate recall.
    """
    _TURN_PATTERN = re.compile(
        # Any speaker name up to 40 characters: "Tenno Henka" and
        # "Kaia-Autonomous channel" are single speakers, and a one-word pattern
        # glued their turns onto whoever spoke before them.
        r'(\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] [^\]:\n]{1,40}: )',
        re.IGNORECASE
    )

    def __init__(self, turns_per_chunk: int = 6, overlap_turns: int = 1, max_chars: int = 4000):
        self.turns_per_chunk = turns_per_chunk
        self.overlap_turns = overlap_turns
        self.max_chars = max_chars

    def _pieces(self, turns: list) -> list:
        """The turns as texts of at most `max_chars`, cut between turns. One turn too
        long for a piece is cut between words, and every part of it opens with whose it
        is and when: a part without that is a quotation nobody said."""
        limit = max(500, self.max_chars)
        whole = []
        for turn in turns:
            head = self._TURN_PATTERN.match(turn)
            said_by = head.group(1) if head else ""
            while len(turn) > limit:
                cut = max(turn.rfind("\n", limit // 2, limit), turn.rfind(" ", limit // 2, limit))
                cut = cut if cut > 0 else limit
                whole.append(turn[:cut])
                turn = f"{said_by}… {turn[cut:].lstrip()}"
            whole.append(turn)
        pieces: list[str] = []
        for turn in whole:
            if pieces and len(pieces[-1]) + 1 + len(turn) <= limit:
                pieces[-1] += "\n" + turn
            else:
                pieces.append(turn)
        return [p for p in pieces if p.strip()]

    def get_nodes_from_documents(self, documents: list) -> list:
        from llama_index.core.schema import TextNode
        nodes = []
        for doc in documents:
            text = doc.text
            metadata = doc.metadata.copy()
            try:                    # the file's summary and keywords are nobody's words, and took a turn's place
                text = parse_frontmatter(text)[1]
            except yaml.YAMLError as _lost:
                swallowed(_lost)

            parts = self._TURN_PATTERN.split(text)
            turns = []

            if len(parts) == 1:
                # No turn markers found
                turns = [text]
            else:
                if len(parts[0].strip()) > 50:
                    turns.append(parts[0].strip())
                    
                i = 1
                while i < len(parts) - 1:
                    header = parts[i]
                    body = parts[i + 1] if i + 1 < len(parts) else ""
                    turns.append(header + body.rstrip())
                    i += 2

            if not turns:
                continue

            step = max(1, self.turns_per_chunk - self.overlap_turns)
            for chunk_idx, start in enumerate(range(0, len(turns), step)):
                chunk_turns = turns[start:start + self.turns_per_chunk]
                pieces = self._pieces(chunk_turns)
                for part, chunk_text in enumerate(pieces):
                    chunk_meta = metadata.copy()
                    chunk_meta['chunk_index'] = chunk_idx + part * 0.001
                    ts_match = re.search(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]', chunk_text)
                    if ts_match:
                        try:
                            chunk_meta['timestamp'] = datetime.strptime(
                                ts_match.group(1), "%Y-%m-%d %H:%M:%S"
                            ).timestamp()
                        except ValueError:
                            pass
                    nodes.append(TextNode(text=chunk_text, metadata=chunk_meta))

        return nodes


class RAGIndexerMixin:
    """Mixin class providing document ingestion and indexing methods for KaiaRAG."""

    knowledge_base_dir: str    # set by KaiaRAG, as the lock is
    _data_lock: Any

    def _get_persistence_transaction_lock(self):
        from utils.core.rag_persistence_lock import persistence_transaction_lock
        return persistence_transaction_lock(self)
    
    import re as _re
    _LOG_TS_PATTERN = _re.compile(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]')

    @staticmethod
    def _extract_log_conversation_ts(content: str, fallback: float) -> float:
        """Extract the first inline [YYYY-MM-DD HH:MM:SS] timestamp from log content.
        Falls back to file mtime if none found (non-timestamped legacy content)."""
        m = RAGIndexerMixin._LOG_TS_PATTERN.search(content)
        if m:
            try:
                from datetime import datetime
                ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
                log_debug(f"Extracted conversation ts: {m.group(1)} → {ts}")
                return ts
            except Exception as _lost:
                swallowed(_lost)
        return fallback

    def _preload_nltk(self):
        """Worker thread: Pre-load NLTK data without redundant network calls."""
        try:
            import nltk
            from nltk.corpus import stopwords, words as nltk_words
            # Only download if not already present — avoids network checks at startup
            for resource, path in [
                ('stopwords', 'corpora/stopwords'),
                ('punkt', 'tokenizers/punkt'),
                ('punkt_tab', 'tokenizers/punkt_tab'),
                ('words', 'corpora/words'),          # Prevents lazy-load thread bug in SentenceSplitter
            ]:
                try:
                    nltk.data.find(path)
                except LookupError:
                    nltk.download(resource, quiet=True)
            stopwords.ensure_loaded()
            nltk_words.ensure_loaded()               # Force eager load — NLTK lazy loader is not thread-safe
        except Exception as e:
            log_warning(f"NLTK pre-load failed: {type(e).__name__}: {e}")

    def get_stats(self) -> Dict[str, Any]:
        """Get RAG statistics for dashboard"""
        total_docs = 0
        for index in self.indices.values():
            total_docs += len(index.docstore.docs)
            
        # Calculate total size of persist_dir
        total_size = 0
        for dirpath, dirnames, filenames in os.walk(self.persist_dir):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                total_size += os.path.getsize(fp)
        
        size_str = f"{total_size / 1024 / 1024:.1f} MB"
        
        return {
            "total_documents": total_docs,
            "index_size": size_str,
            "last_refresh": datetime.now()
        }


    @_says_when_loaded("indices")
    def _initialize_indices(self):
        """Initialize hierarchical indices from storage or create new ones."""
        with self._data_lock:
            with self._get_persistence_transaction_lock():
                # initialize_async loads the manifest before calling this
                # method to keep Phase 0 cheap. Reload it here, inside the same
                # process-wide transaction as the index-directory reads, so a
                # writer in another process cannot advance snapshots+manifest
                # between our manifest read and index initialization.
                self._load_indexed_files()
                index_types = ['persona', 'user_profiles', 'knowledge', 'logs', 'dreams']
                for position, itype in enumerate(index_types):
                    _say_loading("indices", "loading her memory", position, len(index_types))
                    itype_dir = os.path.join(self.persist_dir, itype)
                    # An interrupted directory swap can leave the live path missing,
                    # empty, or corrupt while the last-good copy remains in _old.
                    # Validate that copy before promoting it or discarding either path.
                    old_dir = f"{itype_dir}_old"
                    recovery_attempted = False
                    try:
                        # Keep directory inspection inside the recovery handler too:
                        # an unreadable live directory can fail at listdir before
                        # StorageContext gets a chance to report the corrupt snapshot.
                        live_has_content = os.path.isdir(itype_dir) and bool(os.listdir(itype_dir))
                        if not live_has_content and os.path.isdir(old_dir):
                            recovery_attempted = True
                            self.indices[itype] = _restore_last_good_index(itype_dir, old_dir, itype)
                            continue
                        if live_has_content:
                            log_debug(f"Loading {itype} index...")
                            storage_context = StorageContext.from_defaults(persist_dir=itype_dir)
                            self.indices[itype] = load_index_from_storage(storage_context)
                        else:
                            log_debug(f"Initializing {itype} index...")
                            self.indices[itype] = VectorStoreIndex.from_documents([])
                            if not os.path.exists(itype_dir):
                                os.makedirs(itype_dir)
                            self.indices[itype].storage_context.persist(persist_dir=itype_dir)
                    except Exception as e:
                        log_error(f"Error initializing {itype} index (corruption suspected): {type(e).__name__}: {e}")
                        if recovery_attempted:
                            # A failed backup validation/promotion must not fall
                            # through to the empty-index rebuild path.
                            raise
                        if os.path.isdir(old_dir):
                            recovery_attempted = True
                            # A retained backup is stronger evidence than an empty
                            # replacement. If it cannot be validated, propagate the
                            # failure with both snapshots untouched for diagnosis.
                            self.indices[itype] = _restore_last_good_index(itype_dir, old_dir, itype)
                            continue
                        # No retained snapshot exists: use the established rebuild path.
                        # Auto-repair corrupted storage
                        try:
                            import shutil
                            if os.path.exists(itype_dir):
                                shutil.rmtree(itype_dir)
                            os.makedirs(itype_dir, exist_ok=True)
                        except Exception as rmtree_err:
                            log_error(f"Failed to clear corrupted directory {itype_dir}: {rmtree_err}")
                        
                        self.indices[itype] = VectorStoreIndex.from_documents([])
                        try:
                            self.indices[itype].storage_context.persist(persist_dir=itype_dir)
                        except Exception as persist_err:
                            log_error(f"Failed to persist fresh index for {itype}: {persist_err}")
                            
                        self.bm25_cache.pop(itype, None)
                        
                        # Remove files of this index type from manifest so they are re-scanned/re-indexed
                        if hasattr(self, 'indexed_files') and isinstance(self.indexed_files, dict):
                            paths_to_remove = []
                            for path, meta in self.indexed_files.items():
                                if meta.get("itype") == itype:
                                    paths_to_remove.append(path)
                                elif itype == 'dreams' and 'kaia_dreams' in path:
                                    paths_to_remove.append(path)
                                elif itype == 'logs' and 'user_logs' in path and 'user_profile.md' not in path:
                                    paths_to_remove.append(path)
                                elif itype == 'user_profiles' and 'user_profile.md' in path:
                                    paths_to_remove.append(path)
                                elif itype == 'persona' and 'kaia_persona.md' in path:
                                    paths_to_remove.append(path)
                            
                            if paths_to_remove:
                                log_info(f"Removing {len(paths_to_remove)} entries from manifest to trigger re-indexing of {itype}.")
                                for p in paths_to_remove:
                                    self.indexed_files.pop(p, None)
                                self._save_indexed_files()
                
                # Populate indexed files from all indices
                self._populate_indexed_files()
                log_debug("All hierarchical indices initialized.")

    def _get_node_parser_for_doc(self, itype: str, file_path: str):
        """Dynamic chunking based on content type and index target"""
        if itype == 'logs' or itype == 'conversations':
            # Use turn-based splitter for structured logs — avoids NLTK entirely
            # and preserves per-chunk timestamps for accurate time-window recall
            return ConversationTurnSplitter(turns_per_chunk=6, overlap_turns=1)
        elif "news_brief" in file_path or "news_summary" in file_path:
            # News briefs: smaller chunks, split by headings
            return SentenceSplitter(chunk_size=1000, chunk_overlap=200, paragraph_separator="\n## ")
        # Not SemanticSplitter: on a large document it takes 30 GB of RAM.
        return SentenceSplitter(chunk_size=1024, chunk_overlap=200)

    def _pre_chunk_document(self, doc: Document, chunk_size: int = 4000) -> List[Document]:
        """Break a large document into sections before node parsing.

        Cuts at a paragraph break (or failing that a sentence end) inside the
        last quarter of each window. A fixed character stride cut mid-word, so
        most chunks of a book began and ended on half a word.
        """
        text = doc.text
        if len(text) <= chunk_size:
            return [doc]

        chunks = []
        start = 0
        while start < len(text):
            end = min(len(text), start + chunk_size)
            if end < len(text):
                window = text[start + chunk_size * 3 // 4:end]
                for sep in ("\n\n", "\n", ". "):
                    cut = window.rfind(sep)
                    if cut != -1:
                        end = start + chunk_size * 3 // 4 + cut + len(sep)
                        break
            piece = Document(text=text[start:end], metadata=doc.metadata.copy())
            piece.metadata['chunk_index'] = len(chunks)
            chunks.append(piece)
            start = end
        return chunks

    @staticmethod
    def _mark_what_she_read(text: str, placed: list) -> None:
        """A dream file holds a passage she read and then what she thought of it. A
        later piece of the passage carries no heading, and was offered back to her as
        her own reflection: it gets the heading, and the source under it.
        `placed` is (node, where it starts in `text`)."""
        read, thought = text.find("## Original Fragment"), text.rfind("## Kaia's Reflection")
        if read < 0:
            return
        source = re.search(r"^Source:[^\n]*", text[:read], re.M)
        for node, start in placed:
            if read < start and (thought < 0 or start < thought):
                node.text = "\n".join(["## Original Fragment", *([source.group(0)] if source else []), node.text])

    # Metadata that describes what a chunk is about. Everything else on a node
    # (absolute path, byte offsets, epoch timestamps, priority, quality score)
    # was being embedded with it: fifteen lines of plumbing ahead of the text
    # in every vector, which pulls unrelated chunks toward each other.
    EMBED_METADATA_KEYS = frozenset({"title", "user_name"})

    @classmethod
    def _prepare_nodes(cls, nodes):
        for n in nodes:
            n.excluded_embed_metadata_keys = [k for k in n.metadata if k not in cls.EMBED_METADATA_KEYS]
            n.excluded_llm_metadata_keys = list(n.metadata)
        return nodes

    def _apply_priority_metadata(self, doc: Document, itype: str, file_path: str):
        """Apply neutral priority and source type metadata"""
        # Neutralize all priorities to let search relevance decide
        doc.metadata["priority"] = 0.5
        front, body = {}, getattr(doc, "text", "") or ""
        try:
            front, body = parse_frontmatter(body)
        except yaml.YAMLError as e:
            log_warning(f"Frontmatter doesn't parse, so no title is read from it: {file_path} ({type(e).__name__})")
        
        if itype == 'persona' or "kaia_persona" in file_path:
            doc.metadata["source_type"] = "persona"
            doc.metadata["user_id"] = "KAIA_SYSTEM"
        elif itype == 'user_profiles' or os.path.basename(file_path) == "user_profile.md":
            # Before the log test: a profile lives in its user's log folder.
            doc.metadata["source_type"] = "user_profile"
        elif itype == 'logs' or "user_logs" in file_path:
            doc.metadata["source_type"] = "user_logs"
        elif itype == 'dreams' or "kaia_dreams" in file_path:
            # Before the news test: a dream about a brief is named after it.
            if front.get("source_type") == "kaia_reflection" or front.get("document_type") in (
                    "kaia_reflection", "Consolidated Dream Reflection"):         # the older headers
                doc.metadata["source_type"] = "kaia_reflection"
            else:
                doc.metadata["source_type"] = "dream"
        elif ("news_brief" in file_path or "news_summary" in file_path
                or "/news/" in file_path.replace("\\", "/")):
            # Keyed on the directory as well as the filename. Filename alone
            # misses `tech_digest_*` under news/tech_updates/: prompt routing is
            # unaffected (`context_optimizer` falls back to `"news" in path`),
            # but the node's own metadata then disagrees with where it went, and
            # `!explain` reports it as general_knowledge.
            doc.metadata["source_type"] = "news"
        elif "kaia_notes" in file_path:
            doc.metadata["source_type"] = "kaia_note"
        elif "snapshots" in file_path:
            doc.metadata["source_type"] = "snapshot"
        else:
            doc.metadata["source_type"] = "general_knowledge"
            
        # Title and author from the frontmatter, or the title from the first heading.
        for key in ("title", "author"):
            value = front.get(key)
            if value not in (None, "", []):
                value = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                doc.metadata[key] = re.sub(r"\s+", " ", value).strip()
        if not doc.metadata.get("title"):
            h1_m = re.search(r'^#\s+(.+)$', body[:1500], re.MULTILINE)
            if h1_m:
                doc.metadata["title"] = h1_m.group(1).strip()

        # Extract user metadata from path or content
        if "user_logs" in file_path:
            parts = file_path.split(os.sep)
            try:
                ul_idx = parts.index("user_logs")
                user_folder = parts[ul_idx + 1]
                if "_" in user_folder:
                    u_id, u_name = log_owner(user_folder)
                    doc.metadata['user_id'] = u_id
                    doc.metadata['user_name'] = u_name
            except Exception as _lost:
                swallowed(_lost)
        elif doc.metadata.get("source_type") in ("dream", "kaia_reflection"):
        # Check if this dream is derived from user interaction logs
            if "interactions" in file_path or "interactions" in doc.text[:200]:
                # Extract from content header: Source: user_logs/Name_ID/interactions_YYYYMMDD.txt
                # Look for the last set of digits in the user_logs path fragment
                # Example: user_logs/Ekco_177011971818782721/interactions...
                account = re.search(r'user_logs/(social_[^/\s]+)/', doc.text[:500])
                if account:
                    doc.metadata['user_id'], doc.metadata['user_name'] = log_owner(account.group(1))
                match = None if account else re.search(r'user_logs/[^/]+?_(\d{15,20})', doc.text[:500])
                if match:
                    doc.metadata['user_id'] = match.group(1)
                    # Also try to get the name
                    name_match = re.search(r'user_logs/([^/]+?)_\d{15,20}', doc.text[:500])
                    if name_match:
                        doc.metadata['user_name'] = name_match.group(1).replace("_", " ")

        # Compute quality score.
        quality = 0.5  # default baseline
        try:
            score = 0.0
            # 1. Source density (up to 0.4 points)
            text_len = len(doc.text)
            score += min(0.4, (text_len / 1500.0) * 0.4)
            
            # Structure cues (up to 0.1 points)
            if any(marker in doc.text for marker in ["###", "\n- ", "\n* ", "\n> ", "```"]):
                score += 0.1
                
            # 2. Metadata completeness (up to 0.3 points)
            if doc.metadata.get("user_id") and doc.metadata.get("user_name"):
                score += 0.2
            if doc.metadata.get("keywords") or "summary:" in doc.text[:200].lower():
                score += 0.1
                
            # 3. Detailed Kaia response presence (up to 0.2 points)
            kaia_matches = re.findall(r'\]\s*Kaia:\s*(.+)', doc.text)
            if kaia_matches:
                # Check if at least one response is non-trivial (e.g. >15 chars)
                if any(len(m.strip()) > 15 for m in kaia_matches):
                    score += 0.2
            
            # Clamp quality between 0.1 and 1.0
            quality = round(max(0.1, min(1.0, score)), 2)
        except Exception as _lost:
            swallowed(_lost)
        doc.metadata["quality_score"] = quality



    def _populate_indexed_files(self):
        """Populate the set of indexed files from all hierarchical indices without overwriting loaded state."""
        # Caller (_initialize_indices) already holds self._lock
        # Rebuild _file_to_nodes mapping from indices
        new_file_to_nodes = {}
        new_stale_by_path = {}
        reindex_required_by_path = set()
        for itype, index in self.indices.items():
            for node_id, node in index.docstore.docs.items():
                metadata = node.metadata or {}
                file_path = metadata.get('file_path')
                if file_path:
                    abs_path = os.path.abspath(file_path)
                    new_file_to_nodes.setdefault(abs_path, []).append(node_id)
                    if metadata.get("_rag_replacement_stale"):
                        new_stale_by_path.setdefault(abs_path, set()).add(node_id)
                    if metadata.get("_rag_reindex_required"):
                        reindex_required_by_path.add(abs_path)

        self._file_to_nodes = new_file_to_nodes
        
        # Update manifest based on current disk + index state
        # Build a quick reverse-map: node_id -> itype, so we can inject itype into each entry.
        node_id_to_itype: dict = {}
        for itype, index in self.indices.items():
            for node_id in index.docstore.docs:
                node_id_to_itype[node_id] = itype

        count_added = 0
        for abs_path, node_ids in self._file_to_nodes.items():
            stale_from_nodes = new_stale_by_path.get(abs_path, set())
            # Resolve itype from any of this file's known node IDs
            resolved_itype = ""
            for nid in node_ids:
                resolved_itype = node_id_to_itype.get(nid, "")
                if resolved_itype:
                    break

            # Try to extract title from file content if markdown
            doc_title = ""
            if abs_path.endswith(('.md', '.txt')) and os.path.exists(abs_path):
                try:
                    with open(abs_path, 'r', encoding='utf-8', errors='ignore') as f_in:
                        head = f_in.read(1500)
                        if head.startswith('---'):
                            tm = re.search(r'^title:\s*["\']?(.*?)["\']?\s*$', head, re.MULTILINE)
                            if tm: doc_title = tm.group(1).strip()
                        if not doc_title:
                            hm = re.search(r'^#\s+(.+)$', head, re.MULTILINE)
                            if hm: doc_title = hm.group(1).strip()
                except Exception as _lost:
                    swallowed(_lost)

            if abs_path not in self.indexed_files:
                if os.path.exists(abs_path):
                    mtime = os.path.getmtime(abs_path)
                    size = os.path.getsize(abs_path)
                    active_nodes = [nid for nid in node_ids if nid not in stale_from_nodes]
                    entry = {
                        "mtime": mtime,
                        "size": size,
                        "nodes": active_nodes,
                        "itype": resolved_itype,  # inject itype so BM25 cache invalidation works on boot
                        "title": doc_title
                    }
                    if stale_from_nodes:
                        entry["stale_nodes"] = [nid for nid in node_ids if nid in stale_from_nodes]
                    if abs_path in reindex_required_by_path:
                        entry["reindex_required"] = True
                    self.indexed_files[abs_path] = entry
                    count_added += 1
            else:
                # Sync active nodes while retaining any surviving old-version
                # nodes as cleanup work. The marker must survive restart.
                entry = self.indexed_files[abs_path]
                stale = set(entry.get("stale_nodes", [])) | stale_from_nodes
                entry["nodes"] = [nid for nid in node_ids if nid not in stale]
                stale = [nid for nid in node_ids if nid in stale]
                if stale:
                    entry["stale_nodes"] = stale
                else:
                    entry.pop("stale_nodes", None)
                if abs_path in reindex_required_by_path:
                    entry["reindex_required"] = True
                if not entry.get("itype") and resolved_itype:
                    self.indexed_files[abs_path]["itype"] = resolved_itype
                if not self.indexed_files[abs_path].get("title") and doc_title:
                    self.indexed_files[abs_path]["title"] = doc_title

        log_success(f"RAG State: {len(self.indexed_files)} files in manifest ({count_added} newly discovered).")
        self._save_indexed_files()

    @staticmethod
    def _is_excluded_path(p: str) -> bool:
        """True if this path must not be in an index, whatever put it there.

        Scan-time exclusions only stop a file being *added*. Everything already
        indexed before a rule existed stays until something removes it, and the
        only removal condition here was "the file is gone from disk" — which
        these files are not. Adding the dot-directory rule to the scan left 475
        `.compacted_backup` entries sitting in the manifest: the raw histories
        that compaction had replaced, still retrievable, still beside what
        superseded them.

        So the same predicate governs both ends. A rule added here takes effect
        on the next sweep instead of only on files that have yet to appear.
        """
        n = p.replace('\\', '/')
        return (RAGIndexerMixin._is_excluded_dir(n)
                # The !news quick reference: a condensed copy of the same
                # day's brief, with no title or date of its own, so indexing it
                # retrieved each day's news twice and once undated. What she
                # thought about one is named after it, and is hers.
                or (os.path.basename(n).startswith("news_summary_") and "/kaia_dreams/" not in n)
                # Folder guides: the layout doc and the per-person indexes
                # build_user_folder_index writes (file tables, link lists) are
                # for someone browsing the tree, not for retrieval.
                or os.path.basename(n) == "README.md"
                # Her home's standing facts: offered beside a message that
                # mentions one (kaia_home), never retrieved as a document.
                or n.endswith("knowledge_base/kaia_home.md"))

    @staticmethod
    def _is_excluded_dir(p: str) -> bool:
        """True for a directory nothing under which is ever indexed.

        Separate from the file rule, which excludes some files in folders
        that are otherwise indexed. Asking the file rule about a folder
        (basename "") excluded all of it, so a profile in one was indexed once
        and never refreshed again.
        """
        n = p.replace('\\', '/').rstrip('/') + '/'
        if any(part.startswith(".") and part not in (".", "..")
               for part in n.split("/")):
            return True
        return "/_quarantine/" in n or "/_ingress/" in n

    _FILENAME_DATE = re.compile(r"(?:^|_)(20\d{2})(\d{2})(\d{2})(?=[_.])")

    @classmethod
    def _dated_filename_ts(cls, file_path: str) -> Optional[float]:
        """Noon on the date a news brief or dream names, or None.

        Recency scoring reads `timestamp`, which was the file's mtime — and
        enrichment rewrites old briefs, so a February brief scored as today's
        news. The first date in the name is the document's own: a dream about
        a dream names its own night first and its source second.
        """
        name = os.path.basename(file_path)
        if not (name.startswith(("news_", "tech_digest_", "dream_"))):
            return None
        m = cls._FILENAME_DATE.search(name)
        if not m:
            return None
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12).timestamp()
        except ValueError:
            return None

    @staticmethod
    def _vector_ids(index) -> Set[str]:
        """Ids that have an embedding in this index's vector store."""
        store = getattr(index, "vector_store", None)
        data = getattr(store, "data", None) or getattr(store, "_data", None)
        return set(getattr(data, "embedding_dict", {}) or {})

    def _delete_nodes(self, itype: str, node_ids) -> int:
        """Remove nodes from one index completely. Returns how many it held.

        `VectorStoreIndex.delete_nodes` defaults to `delete_from_docstore=False`:
        the embedding goes and the node stays, in the docstore that BM25 is
        built from and the manifest is rebuilt from at boot. Every deletion
        here had gone through that default, so every re-indexed file left its
        previous version searchable by keyword, most of the knowledge docstore
        in the end. Ids the index does not hold are skipped.
        """
        index = self.indices.get(itype)
        if index is None or not node_ids:
            return 0
        docstore = index.docstore
        vectors = self._vector_ids(index)
        held = [n for n in dict.fromkeys(node_ids)
                if n in vectors or docstore.document_exists(n)]
        if not held:
            return 0
        index.delete_nodes(held, delete_from_docstore=True)
        self.bm25_cache.pop(itype, None)
        return len(held)

    def _mark_nodes_stale(self, itype: str, node_ids, *, reindex_required: bool = False) -> None:
        """Persist recovery intent in the docstore and exclude it from model metadata.

        SimpleDocumentStore.docs returns a deserialized mapping snapshot. Mutating
        an object obtained from that property does not write it back to the KV
        store, so markers must be explicitly committed with add_documents().
        """
        index = self.indices.get(itype)
        if index is None:
            return
        docstore = index.docstore
        changed_nodes = []
        for node_id in dict.fromkeys(node_ids):
            node = docstore.get_node(node_id, raise_error=False)
            if node is None:
                continue
            marker_keys = ["_rag_replacement_stale"]
            node.metadata["_rag_replacement_stale"] = True
            if reindex_required:
                marker_keys.append("_rag_reindex_required")
                node.metadata["_rag_reindex_required"] = True
            for attr_name in ("excluded_llm_metadata_keys", "excluded_embed_metadata_keys"):
                excluded = list(getattr(node, attr_name, []) or [])
                for key in marker_keys:
                    if key not in excluded:
                        excluded.append(key)
                setattr(node, attr_name, excluded)
            changed_nodes.append(node)
        if changed_nodes:
            docstore.add_documents(changed_nodes, allow_update=True)
        # Cached BM25 retrievers hold deserialized node copies. Evict even when
        # no IDs were deleted, otherwise those copies can still return stale text.
        self.bm25_cache.pop(itype, None)

    def _mark_nodes_reindex_required(self, itype: str, node_ids) -> None:
        """Persist a full-reindex request on the last-good nodes for crash recovery."""
        index = self.indices.get(itype)
        if index is None:
            return
        docstore = index.docstore
        changed_nodes = []
        for node_id in dict.fromkeys(node_ids):
            node = docstore.get_node(node_id, raise_error=False)
            if node is None:
                continue
            node.metadata["_rag_reindex_required"] = True
            for attr_name in ("excluded_llm_metadata_keys", "excluded_embed_metadata_keys"):
                excluded = list(getattr(node, attr_name, []) or [])
                if "_rag_reindex_required" not in excluded:
                    excluded.append("_rag_reindex_required")
                setattr(node, attr_name, excluded)
            changed_nodes.append(node)
        if changed_nodes:
            docstore.add_documents(changed_nodes, allow_update=True)

    def _record_partial_insert_cleanup(self, abs_path: str, itype: str, node_ids) -> bool:
        """Retain and mark partial insertions when rollback itself cannot fully delete them."""
        remaining = self._nodes_still_held(itype, node_ids)
        if not remaining:
            return False
        self._mark_nodes_stale(itype, remaining, reindex_required=True)
        old_entry = dict(self.indexed_files.get(abs_path) or {})
        active = list(old_entry.get("nodes", []))
        # The last-good nodes keep the source path discoverable after a restart
        # even if every partial new vector is orphaned from the docstore.
        self._mark_nodes_reindex_required(itype, active)
        stale = list(dict.fromkeys(list(old_entry.get("stale_nodes", [])) + remaining))
        old_entry.setdefault("mtime", 0)
        old_entry.setdefault("size", -1)
        old_entry["itype"] = itype
        old_entry["nodes"] = active
        old_entry["stale_nodes"] = stale
        old_entry["reindex_required"] = True
        self.indexed_files[abs_path] = old_entry
        self._file_to_nodes[abs_path] = list(dict.fromkeys(active + stale))
        log_warning(f"Partial replacement insert for {abs_path} left {len(remaining)} node(s) queued for cleanup and reindex.")
        return True

    def _nodes_still_held(self, itype: str, node_ids) -> List[str]:
        """Return old node IDs still present in either the vector store or docstore."""
        index = self.indices.get(itype)
        if index is None:
            return list(dict.fromkeys(node_ids))
        vectors = self._vector_ids(index)
        docstore = index.docstore
        return [
            node_id for node_id in dict.fromkeys(node_ids)
            if node_id in vectors or docstore.document_exists(node_id)
        ]

    def _delete_replaced_nodes(self, itype: str, node_ids) -> List[str]:
        """Best-effort old-version cleanup without rolling back a good replacement.

        Vector/docstore deletion is not transactional. A backend can remove some
        IDs and then raise. Keep the new content, record surviving old IDs in the
        manifest, and retry those IDs on the next refresh instead of deleting the
        replacement and leaving the file with neither version.
        """
        unique = list(dict.fromkeys(node_ids))
        if not unique:
            return []
        try:
            self._delete_nodes(itype, unique)
        except Exception as exc:
            log_warning(f"Partial old-node cleanup for {itype}; preserving replacement and retrying leftovers: {exc}")
        remaining = self._nodes_still_held(itype, unique)
        if len(remaining) < len(unique):
            self.bm25_cache.pop(itype, None)
        if remaining:
            self._mark_nodes_stale(itype, remaining)
            log_warning(f"{len(remaining)} superseded {itype} node(s) remain queued for cleanup.")
        return remaining

    def _reconcile_indices(self) -> Set[str]:
        """Remove every node that should not be retrievable. Returns the itypes changed.

        Works from the indexes themselves, not the manifest, because the
        manifest is what lost track of them. A node goes if it has no
        embedding (a leftover of an earlier deletion), if it has no source
        file (synthetic feedback documents), if its file is gone, if
        its path is excluded, or if it is the persona, which is injected whole
        and never indexed. Manifest entries are brought into line; an existing
        file left with no live nodes is dropped from the manifest so the next
        scan indexes it again.
        """
        changed: Set[str] = set()
        report = []
        exists_cache: Dict[str, bool] = {}
        with self._data_lock:
            for itype, index in self.indices.items():
                vectors = self._vector_ids(index)
                doomed = []
                for node_id, node in index.docstore.docs.items():
                    path = (node.metadata or {}).get("file_path") or ""
                    ap = os.path.abspath(path) if path else ""
                    if ap and ap not in exists_cache:
                        exists_cache[ap] = os.path.exists(ap)
                    if (node_id not in vectors
                            or not ap
                            or not exists_cache[ap]
                            or (ap and self._is_excluded_path(ap))
                            or os.path.basename(ap) == "kaia_persona.md"):
                        doomed.append(node_id)
                # Embeddings whose node is already gone from the docstore.
                doomed.extend(v for v in vectors if not index.docstore.document_exists(v))
                if doomed:
                    removed = self._delete_nodes(itype, doomed)
                    if removed:
                        changed.add(itype)
                        report.append(f"{itype} {removed}")

            if changed:
                live = set()
                for index in self.indices.values():
                    live |= self._vector_ids(index)
                for path in list(self.indexed_files):
                    entry = self.indexed_files[path]
                    nodes = [n for n in entry.get("nodes", []) if n in live]
                    stale = [n for n in entry.get("stale_nodes", []) if n in live]
                    if nodes != entry.get("nodes", []) or stale != entry.get("stale_nodes", []):
                        if nodes or stale:
                            entry["nodes"] = nodes
                            if stale:
                                entry["stale_nodes"] = stale
                            else:
                                entry.pop("stale_nodes", None)
                            self._file_to_nodes[path] = nodes + stale
                        else:
                            self.indexed_files.pop(path, None)
                            self._file_to_nodes.pop(path, None)

        if changed:
            log_action(f"RAG reconcile removed stale nodes: {', '.join(report)}")
        return changed

    #: More than half of the library gone at once, and at least this many files, is a
    #: missing disk until somebody says otherwise (`reindex_rag.py --prune-missing`).
    MASS_PRUNE_FILES = 50
    allow_mass_prune = False
    _prune_refused = False

    def _prune_deleted_files(self) -> Set[str]:
        """Remove index entries for files that are gone, or must not be indexed."""
        updated_itypes = set()
        known = list(self.indexed_files.keys())
        gone = {p for p in known if not os.path.exists(p)}
        # A disk that is not mounted looks like a library somebody emptied. The
        # files come back; reading them all in again takes hours.
        self._prune_refused = len(gone) >= self.MASS_PRUNE_FILES and len(gone) * 2 > len(known) \
            and not self.allow_mass_prune
        if self._prune_refused:
            log_error(f"{len(gone)} of the {len(known)} documents in the index are not on disk. None of them was removed "
                      "from it: is the library's disk there? If they were taken out on purpose, stop the bot and run "
                      "tools/maintenance/reindex_rag.py --prune-missing")
            gone = set()
        deleted_files = [
            p for p in known
            if p in gone
            or os.path.basename(p) == "kaia_persona.md"
            or self._is_excluded_path(p)
        ]
        if not deleted_files:
            return updated_itypes
            
        log_action(f"Detected {len(deleted_files)} deleted files. Pruning index O(k)...")
        with self._data_lock:
            node_ids = []
            for file_path in deleted_files:
                entry = self.indexed_files[file_path]
                node_ids.extend(entry.get("nodes", []))
                node_ids.extend(entry.get("stale_nodes", []))
                self.indexed_files.pop(file_path, None)
                self._file_to_nodes.pop(file_path, None)

            # Every index is offered every id; _delete_nodes removes only the
            # ones it holds. The manifest's itype has been missing or wrong on
            # old entries, and a wrong guess left the nodes retrievable.
            for itype in self.indices:
                if self._delete_nodes(itype, node_ids):
                    updated_itypes.add(itype)

        # A changed index snapshot and the global manifest must move forward
        # together. The caller persists these types and saves the manifest only
        # after every snapshot succeeds. If no index needed changing, the prune
        # was manifest-only and can be saved here.
        if not updated_itypes:
            if not self._save_indexed_files():
                raise OSError("Could not persist the RAG manifest after pruning")
        return updated_itypes

    def _cleanup_stale_file_nodes(self) -> Tuple[Set[str], bool]:
        """Retry partial old-version deletes recorded by previous file replacements.

        Returns (index types changed, whether the manifest changed). The caller
        persists changed snapshots before advancing the global manifest.
        """
        changed: Set[str] = set()
        manifest_changed = False
        with self._data_lock:
            for path, entry in list(self.indexed_files.items()):
                stale = list(entry.get("stale_nodes", []))
                if not stale:
                    continue
                itype = entry.get("itype", "")
                if not itype:
                    continue
                remaining = self._delete_replaced_nodes(itype, stale)
                if remaining != stale:
                    manifest_changed = True
                    if remaining:
                        entry["stale_nodes"] = remaining
                    else:
                        entry.pop("stale_nodes", None)
                    if len(remaining) < len(stale):
                        changed.add(itype)
                    self._file_to_nodes[path] = (
                        list(entry.get("nodes", [])) + list(entry.get("stale_nodes", []))
                    )
        return changed, manifest_changed

    def _save_indexed_files(self):
        """Serialize manifest replacement with the RAG index snapshot batch."""
        with self._get_persistence_transaction_lock():
            return self._save_indexed_files_locked()

    def _save_indexed_files_locked(self):
        """Persist the mapping of indexed files to disk."""
        try:
            # The manifest lives under memory/rag_storage, so it uses the same
            # file + parent-directory fsync contract as every other durable
            # memory write. The transaction lock around this method serializes
            # the read/replace operation across RAG instances and processes.
            from utils.core.atomic_write import write_atomic
            write_atomic(self.state_file, json.dumps(self.indexed_files, indent=4))
            log_debug(f"Saved {len(self.indexed_files)} entries to {self.state_file}")
            return True
        except Exception as e:
            log_error(f"Failed to save indexed files state: {type(e).__name__}: {e}")
            return False

    def _load_indexed_files(self):
        """Load the mapping of indexed files from disk and fall back to legacy if needed."""
        try:
            legacy_file = os.path.join(self.persist_dir, "indexed_files.json")
            
            # 1. Try to load primary manifest
            manifest_data = {}
            if os.path.exists(self.state_file):
                with open(self.state_file, 'r', encoding='utf-8') as f:
                    manifest_data = json.load(f)
            
            # 2. If primary is empty/missing, try legacy
            if not manifest_data and os.path.exists(legacy_file):
                with open(legacy_file, 'r', encoding='utf-8') as f:
                    legacy_data = json.load(f)
                
                # Check if it's the NEW format (dict of dicts) or OLD format (dict of mtimes)
                first_val = next(iter(legacy_data.values())) if legacy_data else None
                if isinstance(first_val, dict):
                    manifest_data = legacy_data
                    log_info(f"Loaded {len(manifest_data)} entries from indexed_files.json")
                else:
                    for path, mtime in legacy_data.items():
                        manifest_data[path] = {"mtime": mtime, "size": 0, "nodes": []}
                    log_info(f"Migrated {len(manifest_data)} files from old legacy format.")
            
            self.indexed_files = manifest_data
            if self.indexed_files:
                log_success(f"Loaded {len(self.indexed_files)} manifest entries.")
            else:
                log_info("No existing RAG manifest found; will perform initial population.")
                
        except Exception as e:
            log_error(f"Failed to load indexed files state: {type(e).__name__}: {e}")
            self.indexed_files = {}

    def _find_changed_files(self) -> List[Tuple[str, bool, bool, str]]:
        """Scan directory to find new or modified files."""
        new_file_paths = []
        supported_exts = [".pdf", ".txt", ".md", ".docx"]
        
        for root, _, files in os.walk(self.knowledge_base_dir):
            norm_root = root.replace('\\', '/')
            # Two exclusion rules, both structural rather than by name.
            #
            # A leading underscore means staging or quarantine: `_ingress` holds
            # raw downloads that have not been normalised or given metadata, and
            # indexing them puts unvetted web content into retrieval where it is
            # presented as grounded fact. `process_ingress.py` moves them into
            # the corpus once cleaned.
            #
            # A leading dot means working data: test fixtures (`corpus_dir()`,
            # test_telemetry_isolation) and the backup directories written by
            # compaction and dream consolidation. Those hold content those tools
            # have deliberately superseded, so indexing them returns the summary
            # *and* everything it summarised.
            #
            # Both ends must use `_is_excluded_path`. A rule applied only to the
            # scan stops new files being added and never removes the ones indexed
            # before it existed — see `_prune_deleted_files`.
            if self._is_excluded_dir(norm_root):
                continue
            for file in files:
                # The file rule as well as the directory rule: without it a
                # file-level exclusion (the news quick reference) was indexed by
                # the scan and only removed by the next refresh's prune.
                if self._is_excluded_path(os.path.join(norm_root, file)):
                    continue
                ext = os.path.splitext(file)[1].lower()
                if ext in supported_exts:
                    full_path = os.path.join(root, file)
                    norm_path = os.path.abspath(full_path)
                    if os.path.islink(norm_path) and not inside_folder(norm_path, self.knowledge_base_dir):
                        continue              # a link out of the library is not in it
                    mtime = os.path.getmtime(norm_path)
                    
                    itype = 'knowledge'
                    if file == "kaia_persona.md":
                        # Injected into every prompt in full; a retrieved
                        # chunk of it only displaces real context.
                        continue
                    elif "user_logs" in full_path:
                        itype = 'user_profiles' if "user_profile.md" in file else 'logs'
                    elif "kaia_dreams" in full_path:
                        itype = 'dreams'
                    
                    entry = self.indexed_files.get(norm_path)
                    is_new = entry is None
                    is_modified = not is_new and (
                        entry.get("reindex_required", False)
                        or mtime > entry.get("mtime", 0)
                        or os.path.getsize(norm_path) != entry.get("size", 0)
                    )
                    
                    if (is_new or is_modified) and "user_memories.txt" not in file:
                        new_file_paths.append((full_path, is_modified, itype == 'logs', itype))

        # The persona file is deliberately not indexed: it is injected into every
        # prompt in full, so a retrieved chunk of it only displaces real context.
        
        return new_file_paths

    def _index_single_file(self, file_path: str, is_modified: bool, is_log: bool, itype: str, corrupt_dir: str) -> bool:
        """Process one source file without discarding the last-good indexed version."""
        abs_path = os.path.abspath(file_path)
        try:
            if is_log:
                return self._index_log_tail(file_path, abs_path, itype)
            return self._index_regular_file(file_path, abs_path, itype)
        except Exception as e:
            if 'WordListCorpusReader' in str(e) or 'LazyCorpusLoader' in str(e):
                log_warning(f"NLTK lazy-load error indexing {file_path} — skipping this cycle (not corrupt): {type(e).__name__}: {e}")
                return False
            if "status code: 400" in str(e) or "loading model" in str(e).lower():
                log_warning(f"Ollama server busy while indexing {file_path}. Skipping for this cycle: {type(e).__name__}: {e}")
                return False
            if 'skipping' in str(e).lower():
                return False
            log_error(f"Failed to load file {file_path}: {type(e).__name__}: {e}")
            return self._handle_corrupt_file(file_path, itype, corrupt_dir)

    def _index_log_tail(self, file_path: str, abs_path: str, itype: str) -> bool:
        """Index appended log bytes, replacing a rewritten log only after parsing succeeds."""
        import hashlib
        target_index = self.indices[itype]
        entry = self.indexed_files.get(abs_path) or {}
        prior_entry = dict(entry)

        with open(file_path, 'rb') as f:
            data = f.read()

        indexed = entry.get("indexed_bytes")
        if indexed is None and entry.get("nodes"):
            chars = 0
            for node_id in entry["nodes"]:
                node = target_index.docstore.get_node(node_id, raise_error=False)
                if node:
                    chars = max(chars, node.metadata.get('file_offset', 0) + node.metadata.get('content_length', 0))
            indexed = len(data.decode('utf-8', errors='replace')[:chars].encode('utf-8'))
            entry["indexed_prefix_sha1"] = hashlib.sha1(data[:indexed]).hexdigest()
        indexed = indexed or 0

        rewritten = bool(entry.get("reindex_required") or (indexed and (
            len(data) < indexed
            or entry.get("indexed_prefix_sha1") not in (None, hashlib.sha1(data[:indexed]).hexdigest())
        )))
        if rewritten:
            log_action(f"Log rewritten since it was indexed; re-indexing in full: {file_path}")
            old_nodes_to_delete = list(dict.fromkeys(
                list(entry.get("nodes", [])) + list(entry.get("stale_nodes", []))
            ))
            entry = {}
            indexed = 0
        else:
            old_nodes_to_delete = list(entry.get("stale_nodes", []))

        mtime = os.path.getmtime(file_path)
        new_bytes = data[indexed:]

        def _record(node_ids, stale_node_ids=()):
            updated = {
                "mtime": mtime,
                "size": len(data),
                "nodes": list(dict.fromkeys(node_ids)),
                "itype": itype,
                "indexed_bytes": len(data),
                "indexed_prefix_sha1": hashlib.sha1(data).hexdigest(),
            }
            if stale_node_ids:
                updated["stale_nodes"] = list(dict.fromkeys(stale_node_ids))
            title = (self.indexed_files.get(abs_path) or {}).get("title")
            if title:
                updated["title"] = title
            self.indexed_files[abs_path] = updated
            self._file_to_nodes[abs_path] = updated["nodes"] + updated.get("stale_nodes", [])

        existing_nodes = list(entry.get("nodes", []))
        new_content = new_bytes.decode('utf-8', errors='replace')
        if not new_content.strip():
            with self._data_lock:
                remaining_old = self._delete_replaced_nodes(itype, old_nodes_to_delete)
                _record(existing_nodes, remaining_old)
            return bool(rewritten or len(remaining_old) < len(old_nodes_to_delete))

        conversation_ts = self._extract_log_conversation_ts(new_content, mtime)
        from llama_index.core import Document as LlamaDocument
        doc = LlamaDocument(text=new_content, metadata={
            'file_path': abs_path,
            'file_offset': indexed,
            'content_length': len(new_bytes),
            'last_modified_at': mtime,
            'timestamp': conversation_ts,
            'itype': itype
        })
        self._apply_priority_metadata(doc, itype, file_path)
        parser = self._get_node_parser_for_doc(itype, file_path)
        nodes = parser.get_nodes_from_documents([doc])

        with self._data_lock:
            prepared = self._prepare_nodes(nodes)
            new_node_ids = [n.node_id for n in prepared]
            try:
                target_index.insert_nodes(prepared)
            except Exception:
                if new_node_ids:
                    try:
                        self._delete_nodes(itype, new_node_ids)
                    except Exception as cleanup_error:
                        log_warning(f"Could not fully roll back partial log insertion for {file_path}: {cleanup_error}")
                    base_nodes = list(prior_entry.get("nodes", []))
                    base_stale = list(prior_entry.get("stale_nodes", []))
                    if self._record_partial_insert_cleanup(abs_path, itype, new_node_ids):
                        # The file must be rebuilt from byte zero after the partial
                        # insert leftovers are removed; keep the last-good turns active.
                        current = self.indexed_files[abs_path]
                        current["nodes"] = base_nodes
                        current["stale_nodes"] = list(dict.fromkeys(base_stale + current["stale_nodes"]))
                        current["reindex_required"] = True
                        current["indexed_bytes"] = 0
                        current["indexed_prefix_sha1"] = ""
                        self._file_to_nodes[abs_path] = current["nodes"] + current["stale_nodes"]
                        return True
                raise
            remaining_old = self._delete_replaced_nodes(itype, old_nodes_to_delete)
            _record(existing_nodes + new_node_ids, remaining_old)
        return True

    def _index_regular_file(self, file_path: str, abs_path: str, itype: str) -> bool:
        """Parse and insert a full replacement before attempting old-node cleanup."""
        from llama_index.core import Document as LlamaDocument

        mtime = os.path.getmtime(file_path)
        size = os.path.getsize(file_path)
        docs = None
        pdf_file = file_path.lower().endswith(".pdf")
        if pdf_file:
            # SimpleDirectoryReader delegates PDF parsing to pypdf in this
            # process. Never give it an untrusted object graph: use the shared,
            # resource-limited child and leave the last-good index intact on
            # oversize, timeout, queue pressure or parser failure.
            from utils.core import pdf_worker
            extracted = pdf_worker.extract_pdf_file(file_path)
            if extracted is None:
                raise RuntimeError(
                    "PDF parser unavailable or resource limit reached; skipping this indexing cycle"
                )
            page_text = [
                f"## Page {number}\n\n{text}"
                for number, text in extracted["pages"]
            ]
            if not page_text:
                raise RuntimeError("PDF contained no extractable text; skipping this indexing cycle")
            if extracted.get("truncated"):
                page_text.append("[PDF text truncated by the configured page or character limit]")
            pdf_text = "\n\n".join(page_text).strip()
            metadata = {"file_name": os.path.basename(file_path)}
            for key in ("title", "author", "subject"):
                if extracted.get(key):
                    metadata[key] = extracted[key]
            docs = [LlamaDocument(text=pdf_text, metadata=metadata)]
        else:
            doc_text = _read_non_pdf_document(file_path)
            docs = [LlamaDocument(
                text=doc_text,
                metadata={"file_name": os.path.basename(file_path)},
            )]

        parser = self._get_node_parser_for_doc(itype, file_path)
        prepared_batches = []
        for doc in docs:
            if itype == 'logs':
                conversation_ts = self._extract_log_conversation_ts(doc.text, mtime)
            else:
                conversation_ts = self._dated_filename_ts(file_path) or mtime
            doc.metadata.update({
                'last_modified_at': mtime,
                'timestamp': conversation_ts,
                'file_path': abs_path,
                'itype': itype,
            })
            self._apply_priority_metadata(doc, itype, file_path)
            if itype == 'persona':
                doc.metadata['user_id'] = "KAIA_SYSTEM"
            offset, placed = 0, []
            for sub_doc in self._pre_chunk_document(doc):
                nodes = parser.get_nodes_from_documents([sub_doc])
                placed += [(n, offset + (getattr(n, "start_char_idx", None) or 0)) for n in nodes]
                offset += len(sub_doc.text)
                prepared_batches.append(self._prepare_nodes(nodes))
            if itype == 'dreams':
                self._mark_what_she_read(doc.text, placed)

        # Cancellation may arrive after the child has exited but before this
        # thread commits any replacement nodes. Do not start a cancelled PDF
        # indexing transaction; the caller drains this thread before returning.
        if pdf_file and pdf_worker.cancellation_requested():
            raise RuntimeError("PDF indexing cancelled; skipping this indexing cycle")

        new_node_ids = [node.node_id for batch in prepared_batches for node in batch]
        with self._data_lock:
            old_entry = self.indexed_files.get(abs_path) or {}
            old_node_ids = list(dict.fromkeys(
                list(old_entry.get("nodes", [])) + list(old_entry.get("stale_nodes", []))
            ))
            try:
                for prepared in prepared_batches:
                    self.indices[itype].insert_nodes(prepared)
            except Exception:
                if new_node_ids:
                    try:
                        self._delete_nodes(itype, new_node_ids)
                    except Exception as cleanup_error:
                        log_warning(f"Could not fully roll back partial replacement insert for {file_path}: {cleanup_error}")
                    if self._record_partial_insert_cleanup(abs_path, itype, new_node_ids):
                        # Keep the old version as active and make this path due again
                        # after its partial new nodes are removed.
                        return True
                raise

            stale_nodes = self._delete_replaced_nodes(itype, old_node_ids)
            entry = {
                "mtime": mtime,
                "size": size,
                "nodes": new_node_ids,
                "itype": itype,
            }
            # A document asked for by its title is found by this; added while
            # the bot runs, it was otherwise untitled until the next boot.
            title = next((d.metadata["title"] for d in docs if d.metadata.get("title")), "")
            if title:
                entry["title"] = title
            if stale_nodes:
                entry["stale_nodes"] = stale_nodes
            self.indexed_files[abs_path] = entry
            self._file_to_nodes[abs_path] = new_node_ids + stale_nodes

        # Ingestion history is ancillary telemetry, not part of the index commit.
        # What she has read: a night's dreams would push all of it out of the list.
        if itype == 'knowledge':
            snippet = docs[0].text[:300].replace("\n", " ") + "..." if docs else ""
            try:
                from utils.infrastructure.system.bot_state import bot_state
                bot_state.add_ingestion(os.path.basename(file_path), snippet=snippet)
            except Exception as exc:
                log_warning(f"Could not update ingestion history for {file_path}: {exc}")
        return True

    def _handle_corrupt_file(self, file_path: str, itype: str, corrupt_dir: str) -> bool:
        """Attempt recovery or move file to corrupt directory."""
        # CRITICAL SAFEGUARD: Never move the core persona file
        if "kaia_persona.md" in os.path.basename(file_path):
            log_critical(f"CRITICAL: kaia_persona.md failed to load but will NOT be moved to corrupt_files. Please check formatting manually.")
            return False

        if file_path.lower().endswith((".pdf", ".docx")):
            md_path = self._convert_pdf_to_md(file_path) if file_path.lower().endswith(".pdf") else self._convert_docx_to_md(file_path)
            if md_path:
                # The converted Markdown sits beside the original and is
                # indexed by the next scan like any other document, with its
                # own manifest entry — indexing it here as well put it in twice.
                # The original is recorded as seen so it is not retried: with
                # its real size, since the scan treats any size change as an edit.
                with self._data_lock:
                    self.indexed_files[os.path.abspath(file_path)] = {
                        "mtime": os.path.getmtime(file_path), "size": os.path.getsize(file_path),
                        "nodes": [], "itype": itype}
                return False
        
        # Logged, not moved. A file that fails to index stays where it is;
        # relocating it hides the fault and breaks anything referencing the path.
        log_critical(f"UNABLE TO INDEX CORRUPT FILE: {file_path}. Keeping in original location.")
        return False


    def _get_pending_index_persist_types(self) -> Set[str]:
        """Index types whose snapshots and matching global manifest are not yet durable.

        This is process-local retry state. Keep every affected type queued until
        all snapshots and the global manifest commit together; a successful
        snapshot write in an otherwise partial batch is not enough to clear it.
        """
        pending = getattr(self, "_pending_index_persist_types", None)
        if not isinstance(pending, set):
            pending = set()
            self._pending_index_persist_types = pending
        return pending

    def _persist_updated_indices(self, updated_itypes: Set[str]) -> Set[str]:
        """Persist pending index snapshots, then commit their shared manifest.

        A partial batch remains queued in memory. On the next refresh we retry
        every index type in that batch, even when the source-file mtimes now
        look current, and clear the queue only after all snapshots and the
        matching global manifest have reached disk.
        """
        pending = self._get_pending_index_persist_types()
        pending.update(updated_itypes)
        types_to_persist = set(pending)
        if not types_to_persist:
            return set()

        # Update the dirty flag under the same data lock used by force
        # persistence and live index metadata mutations.
        with self._data_lock:
            self.persist_needed = True
            for itype in types_to_persist:
                self.bm25_cache.pop(itype, None)

        # Lock order is always _data_lock -> persistence transaction. The data
        # lock above is released before waiting here; forced persistence follows
        # the same order. Hold the transaction through every snapshot and the
        # matching manifest commit so no forced save can interleave the batch.
        with self._get_persistence_transaction_lock():
            # Heavy Disk I/O. Persist all dirty types, not just the types that
            # happened to be discovered as changed in this pass.
            persisted: Set[str] = set()
            for itype in types_to_persist:
                try:
                    self._persist_index_atomic(itype)
                    log_success(f"Index '{itype}' persisted.")
                    persisted.add(itype)
                except Exception as e:
                    log_error(f"Failed to persist {itype}: {type(e).__name__}: {e}")

            # The manifest is global across index types. A partial snapshot batch
            # cannot advance it, and none of the pending types can be forgotten.
            if persisted == types_to_persist:
                if not self._save_indexed_files():
                    log_warning("RAG index snapshots persisted, but the file manifest did not; keeping persistence work queued.")
                    return set()
                pending.clear()
            else:
                failed = types_to_persist - persisted
                log_warning(
                    "Leaving the RAG file manifest unchanged and retaining pending "
                    f"index persistence for: {', '.join(sorted(failed))}"
                )
            return persisted

    async def refresh_knowledge_base(self, max_concurrent_files: int = 2) -> bool:
        """Refresh the knowledge base; True means the sweep and persistence completed.

        A false result means the caller must retain its reindex request (voice
        deferral, an overlapping refresh, a failed file, failed snapshot or
        manifest persistence, or an exception).
        """
        # Indexing and persisting hold the GIL long enough to make the voice
        # thread late, and the boot refresh and the news refresh ran straight
        # into a records set started 30 s after boot. While she is playing, the
        # refresh is left as a trigger for the maintenance sweep, which waits
        # for the music. Indices not yet loaded are not deferred.
        if self.indices:
            try:
                from utils.audio import voice_busy
                busy = voice_busy.playing()
            except Exception:
                busy = ""
            if busy:
                from utils.core.rag_utils import request_reindex
                request_reindex()
                log_info(f"RAG refresh deferred until the music stops: {busy} is playing")
                return False
        if not self._index_lock.acquire(blocking=False):
            log_info("RAG refresh already in progress, marking as pending.")
            self._refresh_pending = True
            return False

        refresh_ok = True
        try:
            _say_loading("refresh", "reading what is new in her library")
            self._indexing_in_progress = True
            self._refresh_pending = False
            
            if not os.path.exists(self.knowledge_base_dir):
                if self.indexed_files:
                    log_error(f"The knowledge folder {self.knowledge_base_dir} is not there; the index is left as it is.")
                    refresh_ok = False
                    return False
                os.makedirs(self.knowledge_base_dir)
                return True

            log_action(f"Refreshing knowledge base (Parallel, max={max_concurrent_files})...")
            
            # 0. Safety Guard: Ensure indices are initialized
            if not self.indices:
                log_info("Indices not initialized. Running initialization...")
                await _await_thread_and_drain(self._initialize_indices)
                
            corrupt_dir = os.path.join(self.knowledge_base_dir, "_quarantine", "corrupt_files")
            if not os.path.exists(corrupt_dir): os.makedirs(corrupt_dir)

            updated_itypes = await _await_thread_and_drain(self._prune_deleted_files)
            if self._prune_refused:
                refresh_ok = False
            updated_itypes |= await _await_thread_and_drain(self._reconcile_indices)
            stale_updated, stale_manifest_changed = await _await_thread_and_drain(self._cleanup_stale_file_nodes)
            updated_itypes |= stale_updated
            # A previous partial snapshot write may have advanced the in-memory
            # file manifest. Retry every dirty index type before a no-change
            # scan can be considered successful.
            updated_itypes |= set(self._get_pending_index_persist_types())
            if any(entry.get("stale_nodes") for entry in self.indexed_files.values()):
                refresh_ok = False
            new_file_paths = await _await_thread_and_drain(self._find_changed_files)

            if not new_file_paths:
                log_debug("No new documents to index.")
            else:
                log_action(f"Found {len(new_file_paths)} new/modified documents. Processing concurrently...")
                read = 0
                _say_loading("refresh", "reading what is new in her library", 0, len(new_file_paths))
                
                # Semaphore to avoid overloading CPU/GPU
                semaphore = asyncio.Semaphore(max_concurrent_files)
                result_itypes = set()

                async def process_file(file_info):
                    nonlocal read
                    # Abort if shutdown started mid-refresh
                    try:
                        if shutdown_manager.shutting_down:
                            return False
                    except Exception:
                        pass
                    file_path, is_modified, is_log, itype = file_info
                    async with semaphore:
                        try:
                            # PDF parsing has stronger cancellation control: it can
                            # stop queued/active child work. Ordinary file operations
                            # cannot be stopped, so their thread must be drained below.
                            if file_path.lower().endswith(".pdf"):
                                from utils.core.pdf_worker import run_cancellable_in_thread
                                indexed = await run_cancellable_in_thread(
                                    self._index_single_file, file_path, is_modified,
                                    is_log, itype, corrupt_dir,
                                )
                            else:
                                indexed = await _await_thread_and_drain(
                                    self._index_single_file, file_path, is_modified,
                                    is_log, itype, corrupt_dir,
                                )
                            if indexed:
                                return itype
                        except Exception as e:
                            log_error(f"Error indexing {file_path}: {type(e).__name__}: {e}")
                        finally:
                            read += 1
                            _say_loading("refresh", "reading what is new in her library", read, len(new_file_paths))
                        return False

                tasks = [process_file(finfo) for finfo in new_file_paths]
                results = await asyncio.gather(*tasks, return_exceptions=True)
                
                # Track updated types
                for i, itype in enumerate(results):
                    if isinstance(itype, Exception):
                        log_error(f"Parallel indexing task {i} failed: {itype}")
                        refresh_ok = False
                        continue
                    if itype is False or itype is None:
                        refresh_ok = False
                        continue
                    if itype:
                        result_itypes.add(itype)
                        updated_itypes.add(itype)

                if result_itypes:
                    log_success(f"Parallel indexing complete. Updated types: {', '.join(result_itypes)}")
                else:
                    log_info("All detected files were already up-to-date or failed.")

            if any(entry.get("stale_nodes") for entry in self.indexed_files.values()):
                # A partial replacement cleanup is durable now, but not complete;
                # maintenance must retain the request and retry the stale IDs.
                refresh_ok = False

            if updated_itypes:
                # Batch persist all updated indices at the end
                persisted = await _await_thread_and_drain(
                    self._persist_updated_indices, updated_itypes)
                failed = updated_itypes - (persisted or set())
                if failed:
                    refresh_ok = False
                    log_warning(
                        f"Batch persistence partial: {', '.join(sorted(persisted))} saved; "
                        f"FAILED {', '.join(sorted(failed))}."
                    )
                else:
                    log_success(f"Batch persistence complete for: {', '.join(sorted(persisted))}")
            elif new_file_paths or stale_manifest_changed:
                # Save manifest-only changes after the matching index state is
                # already present on disk (or when no index mutation was needed).
                if not await _await_thread_and_drain(self._save_indexed_files):
                    refresh_ok = False
                
        except Exception as e:
            refresh_ok = False
            log_error(f"Error in parallel RAG refresh: {type(e).__name__}: {e}")
            log_debug(traceback.format_exc())
        finally:
            _loading_over("refresh")
            self._indexing_in_progress = False
            self._index_lock.release()
            if self._refresh_pending:
                log_info("Triggering pending RAG refresh...")
                
                async def trigger_refresh():
                    await asyncio.sleep(2.0)
                    await self.refresh_knowledge_base(max_concurrent_files)
                    
                from utils.infrastructure.monitoring.async_task_registry import task_registry
                task_registry.register("rag_trigger_refresh", asyncio.create_task(trigger_refresh()))

        return refresh_ok

    def _convert_pdf_to_md(self, pdf_path: str) -> Optional[str]:
        """Convert a PDF file to a Markdown file by extracting text."""
        if not hasattr(self, '_pdf_breaker'):
            from utils.infrastructure.circuit_breaker import CircuitBreaker
            self._pdf_breaker = CircuitBreaker("pdf_conversion", failure_threshold=3, recovery_timeout=60)
        if not self._pdf_breaker.can_proceed():
            log_warning(f"Circuit breaker open for PDF conversion")
            return None
        
        try:
            # Strip .pdf extension before adding .md for cleaner filenames
            base_path = pdf_path[:-4] if pdf_path.lower().endswith('.pdf') else pdf_path
            md_path = base_path + ".md"
            log_action(f"Extracting text from PDF...")
            log_info(pdf_path)
            
            from utils.core.pdf_worker import extract_pdf_file
            extracted = extract_pdf_file(pdf_path)
            if extracted is None:
                raise RuntimeError("PDF parser unavailable or a resource limit was reached")
            basename = os.path.basename(pdf_path)
            title = (extracted.get("title") or "").strip()
            if not title:
                title = basename[:-4] if basename.lower().endswith('.pdf') else basename

            extracted_pages = [
                f"## Page {number}\n\n{page_text}"
                for number, page_text in extracted["pages"]
            ]
            if extracted_pages and extracted.get("truncated"):
                extracted_pages.append("[PDF text truncated by the configured page or character limit]")

            if extracted_pages:
                text = f"# {title}\n\n" + "\n\n".join(extracted_pages)
                from utils.core.atomic_write import write_atomic
                write_atomic(md_path, text)
                log_success(f"Successfully converted to Markdown")
                log_info(md_path)
                self._pdf_breaker.record_success()
                return md_path
            else:
                log_warning(f"No text extracted from PDF")
                self._pdf_breaker.record_success()
                return None
        except Exception as e:
            self._pdf_breaker.record_failure()
            log_error(f"Error converting PDF to MD: {type(e).__name__}: {e}")
            return None

    def _convert_docx_to_md(self, docx_path: str) -> Optional[str]:
        """Convert a DOCX file to a Markdown file by extracting text."""
        if not hasattr(self, '_docx_breaker'):
            from utils.infrastructure.circuit_breaker import CircuitBreaker
            self._docx_breaker = CircuitBreaker("docx_convert", failure_threshold=3, recovery_timeout=60)
        if not self._docx_breaker.can_proceed():
            log_warning(f"Circuit breaker open for DOCX conversion")
            return None
            
        try:
            # Strip .docx extension before adding .md
            base_path = docx_path[:-5] if docx_path.lower().endswith('.docx') else docx_path
            md_path = base_path + ".md"
            log_action(f"Extracting text from DOCX...")
            log_info(docx_path)
            
            text = docx2txt.process(docx_path)
            
            if text and text.strip():
                basename = os.path.basename(docx_path)
                title = basename[:-5] if basename.lower().endswith('.docx') else basename
                
                md_content = f"# {title}\n\n{text}"
                from utils.core.atomic_write import write_atomic
                write_atomic(md_path, md_content)
                log_success(f"Successfully converted to Markdown")
                log_info(md_path)
                self._docx_breaker.record_success()
                return md_path
            else:
                log_warning(f"No text extracted from DOCX")
                self._docx_breaker.record_success()
                return None
        except Exception as e:
            self._docx_breaker.record_failure()
            log_error(f"Error converting DOCX to MD: {type(e).__name__}: {e}")
            return None

