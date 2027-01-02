from pathlib import Path
from typing import List, Dict, Any, Optional
import json
import time
import os
import re
import random
import uuid
import asyncio
from datetime import datetime, timedelta
try:
    import docx2txt
except ImportError:
    docx2txt = None

from utils.infrastructure.logging.kaia_logger import log_info, log_error, log_warning, log_success, log_action, log_debug
from utils.infrastructure.logging.swallowed import swallowed
from utils.core.atomic_write import append_lock, write_atomic
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
from utils.infrastructure.gpu.gpu_manager import voice_sampling
from utils.infrastructure.gpu.model_client import ModelClient
from utils.core import chat_turns, self_model
from utils.core.written_style import (sanitize_repetitive_starts as _sanitize_repetitive_starts,
                                      sanitize_style_artifacts as _sanitize_style_artifacts,
                                      whole_sentences as _whole_sentences)



#: How far back the identity journal's record of her own days reaches.
IDENTITY_RECORD_HOURS = 48
#: Lines of each kind, and in all, the journal is shown. A busy night holds a
#: dozen sets and as many dreams; a cut on the newest alone dropped whole kinds.
IDENTITY_RECORD_PER_KIND = 3
IDENTITY_RECORD_LINES = 10


#: A text file up to this size is read whole, and how much of one a dream is given.
WHOLE_FILE_BYTES = 10000
EXCERPT_CHARS = 4000
#: How much of a reflection is read for what it leaves behind: all of one, as a rule, and
#: whole sentences. Cut inside a word, the stub was copied out and kept as a memory.
EXTRACT_CHARS = 5000


def any_stretch(text: str, chars: int = EXCERPT_CHARS) -> str:
    """A stretch of a short file from anywhere in it, starting on a line, without its
    frontmatter: read from the top every time, the second half of a day's talk or of a
    news brief is never dreamed on."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.DOTALL).strip()
    if len(text) <= chars:
        return text
    starts = [0]
    for m in re.finditer(r"\n+", text):
        starts.append(m.end())
        if m.end() >= len(text) - chars:        # from here the end is in reach
            break
    return text[random.choice(starts):][:chars]


def fair_shares(texts: list[str], total: int) -> list[str]:
    """The latest lines of each text within an equal share of `total` characters,
    in the order given; room a short one leaves goes to the longer ones."""
    left, kept = total, dict(enumerate(texts))
    by_length = sorted(kept, key=lambda i: len(texts[i]))
    for n, i in enumerate(by_length):
        share = max(1, left // (len(by_length) - n))
        if len(texts[i]) > share:
            tail = texts[i][-share:]
            kept[i] = tail.split("\n", 1)[1] if "\n" in tail else tail
        left -= len(kept[i])
    return [kept[i] for i in range(len(texts))]


def identity_record_block(now: float | None = None) -> str:
    """What she did in the last two days, from her record (`kaia_day`), for the
    identity journal's prompt. Nothing recorded says so: the journal must not
    fill the gap with an invented evening. Every kind she did is shown; a
    repeated line, or an older place in the same book, is not a second thing."""
    shown: list = []
    more = 0
    try:
        from utils.core import kaia_day
        seen: set = set()
        per_kind: dict[str, list[str]] = {}
        for e in kaia_day.recent(IDENTITY_RECORD_HOURS, now):          # newest first
            if e.kind in kaia_day.ABOUT_OTHERS:
                continue
            book = (e.detail or {}).get("book") if e.kind == "book" else None
            same = ("book", book) if book else (e.kind, e.line)
            if same in seen:
                continue
            seen.add(same)
            per_kind.setdefault(e.kind, []).append(e.line)
        # One of each kind first, so no kind is cut for another's volume.
        for depth in range(IDENTITY_RECORD_PER_KIND):
            for lines in per_kind.values():
                if depth < len(lines) and len(shown) < IDENTITY_RECORD_LINES:
                    shown.append(lines[depth])
        more = sum(len(kind_lines) for kind_lines in per_kind.values()) - len(shown)
    except Exception as _lost:
        swallowed(_lost)
    if not shown:
        return "WHAT YOU DID IN THE LAST TWO DAYS: nothing is recorded.\n\n"
    if more:
        return ("WHAT YOU DID IN THE LAST TWO DAYS (the main things, and "
                f"{more} more of the same kinds; nothing of any other kind happened):\n"
                + "\n".join(f"- {line}" for line in shown) + "\n\n")
    return ("WHAT YOU DID IN THE LAST TWO DAYS (all of it; nothing else happened):\n"
            + "\n".join(f"- {line}" for line in shown) + "\n\n")

#: Drafts of a journal entry before one that opens "it's funny how…" is kept: every
#: reply reads the journal, so a way in she falls back on is one she learns.
JOURNAL_DRAFTS = 3


class DreamEngine:
    # Growth log path — append-only JSONL ledger for tracking character evolution
    # Optional path override for focused tests; otherwise resolved dynamically.
    GROWTH_LOG_PATH = None
    # Rotation bounds for the growth log. The size gate keeps the common
    # append path to a single stat() call; the entry cap matches the
    # milestone rotation in message_processor so both agree on the tail.
    GROWTH_LOG_MAX_BYTES = 600_000
    GROWTH_LOG_MAX_ENTRIES = 2000

    def __init__(self, config_instance, rag_instance=None):
        self.config = config_instance
        self.rag = rag_instance
        # Use config for paths, fall back to defaults
        self.kb_dir = Path(config_instance.knowledge_base_dir)
        self.dreams_kb_dir = self.kb_dir / 'kaia_dreams'
        
        self.chat_model = config_instance.chat_model
        self.ollama_client = getattr(config_instance, 'ollama_client', ModelClient(timeout=getattr(config_instance, "llm_request_seconds", 300.0)))
        
        # Ensure directories exist
        self.dreams_kb_dir.mkdir(parents=True, exist_ok=True)
        
        # Performance/History state
        self.history_file = Path(config_instance.persist_dir) / 'dream_history.json'
        self._history = self._load_history()
        self._history_lock = asyncio.Lock()

        # Continuity file: private rolling summary of Kaia's inner state.
        # Never indexed in RAG. Read by dream prompts, updated after each cycle.
        self.continuity_file = Path(config_instance.persist_dir) / 'kaia_continuity.md'

    def _log_growth_event(self, event: dict):
        """Append a timestamped event to the growth log (append-only JSONL).
        
        Events record belief changes, identity shifts, and relationship milestones
        as a permanent ledger of character evolution over time.
        """
        try:
            from utils.core.growth_log import append_growth_event

            append_growth_event(
                event,
                self._growth_log_path(),
                max_bytes=self.GROWTH_LOG_MAX_BYTES,
                max_entries=self.GROWTH_LOG_MAX_ENTRIES,
            )
        except Exception as e:
            swallowed(e)

    def _growth_log_path(self) -> Path:
        """Resolve the production or pytest growth log, unless a test overrides it."""
        if self.GROWTH_LOG_PATH is not None:
            return Path(self.GROWTH_LOG_PATH)
        return Path(telemetry_path("memory/growth_log.jsonl"))

    async def _log_growth_event_async(self, event: dict):
        """Append a growth event without blocking the event loop."""
        await asyncio.to_thread(self._log_growth_event, event)

    async def _compute_emotional_salience(self, file_path: Path) -> float:
        """Compute the emotional salience of a file to weight dream triage.
        
        Analyzes file text asynchronously to identify emotional keywords,
        milestones, length, and frequency of emotional deviations.
        """
        try:
            if not file_path.exists():
                return 0.0
            
            # Non-user logs start with a base general salience
            if "user_logs" not in str(file_path):
                return 0.5
                
            content = await asyncio.to_thread(file_path.read_text, 'utf-8', 'ignore')
            
            # Core scoring variables
            score = 1.0
            
            # 1. Message size salience (log size)
            score += min(2.0, len(content) / 10000.0)
            
            # 2. Key emotional and relational indicator terms
            indicators = {
                "relationship": 0.6,
                "milestone": 0.8,
                "angry": 0.6,
                "sad": 0.6,
                "happy": 0.4,
                "hurt": 0.5,
                "promise": 0.7,
                "agree": 0.4,
                "disagree": 0.5,
                "sorry": 0.6,
                "forgive": 0.8,
                "meaningful": 0.6,
                "understand": 0.4,
                "feel": 0.3,
                "trust": 0.7,
                "betray": 0.9,
                "level up": 0.5,
                "boss": 0.5,
                "slain": 0.4,
                "quest completed": 0.6
            }
            
            # Whole words: as substrings "sad" counted every "said" and
            # "agree" every "disagree", which lifted nearly every log.
            content_lower = content.lower()
            for word, weight in indicators.items():
                count = len(re.findall(rf"\b{re.escape(word)}\b", content_lower))
                if count > 0:
                    score += weight * min(3, count)  # cap repeat count impact
                    
            return score
        except Exception as _lost:
            swallowed(_lost)
            return 1.0


    async def generate_dream_reflection(self, file_path: str, snippet: str, persona_content: str,
                                         source_type: str = 'document',
                                         consolidation_phase: str = 'rem') -> Optional[str]:
        """Generate an in-depth, multi-paragraph persona-based reflection"""
        
        current_date = datetime.now().strftime('%B %Y')

        # Not shown her last reflections: the next dream took their mood and their
        # turns of phrase, and a night read as one complaint told ten times. So no
        # question below may ask for a person or a memory: asked for one she is not
        # given, she makes one up, and it is kept as hers.

        # Tiered instructions based on source type
        if source_type == 'conversation':
            tiered_instructions = """
DREAM TYPE: RELATIONAL REFLECTION
This is a conversation you had. Reflect on it as lived experience, not as data.
- What was it for them: a laugh, an answer, some company? A joke is a joke.
- How did it sit with you afterward? What in it did you like, or not?
- Has your sense of this person shifted?
- Speak in the first person. These are your actual thoughts about someone you know.
"""
        elif source_type == 'news':
            tiered_instructions = """
DREAM TYPE: SITUATIONAL COMMENTARY
This happened in the world. React to it honestly.
- What do you actually think about this? Not what you should think. What you do think.
- Which one thing in it stays with you, and why that one?
- Be specific. Vague observations are useless.
"""
        elif source_type == 'reading':
            tiered_instructions = """
DREAM TYPE: READING
This is tonight's passage of the book you are reading, in order, a little each night.
- What happens in it, and how does it sit with you?
- Does it change how you see what came before?
- You are partway through the book, not reviewing it.
"""
        elif source_type == 'curiosity':
            tiered_instructions = """
DREAM TYPE: LOOKING IT UP
You went looking into something you have wondered about on several days, and this is what you found.
- Does it answer what you were wondering, only part of it, or not at all? Say which.
- What do you think about it now?
"""
        elif source_type == 'own_days':
            tiered_instructions = """
DREAM TYPE: SOMETHING YOU DID
These are things you really did these last days, from your own record.
- Pick one or two. What did you like about it, and what would you do another way next time?
- Say what you think of it.
"""
        elif source_type == 'prior_dream':
            tiered_instructions = """
DREAM TYPE: META-REFLECTION
You dreamed this before. Return to it.
- Has your view changed since then?
- What did you miss the first time?
- What holds up, and what now seems wrong?
"""
        else:  # document, book, etc.
            tiered_instructions = """
DREAM TYPE: INTELLECTUAL REFLECTION
This is a page out of something you have read.
- What does this make you think about? Not the text itself — what it unlocks.
- What in it do you agree with, and what not?
- Be analytical, but grounded.
"""

        # Add NREM/REM specific consolidation instructions
        if source_type in ('reading', 'curiosity', 'own_days'):
            pass
        elif consolidation_phase == 'nrem':
            tiered_instructions += """
TONIGHT, STAY WITH WHAT HAPPENED:
- Say what it was about before what you think of it, and get the facts right.
- Does it change your mind about anything? If it doesn't, don't say that it does.
"""
        else:
            tiered_instructions += """
TONIGHT, LET IT WANDER:
- What does it remind you of in the rest of what is above? Follow that, in plain words.
"""

        # Emotional arc context for dream reflections
        mood_context = ""
        try:
            from utils.core.kaia_mood import emotional_arc
            mood_summary = emotional_arc.get_summary_for_dream()
            if mood_summary:
                mood_context = f"\n{mood_summary}\n"
        except Exception as _lost:
            swallowed(_lost)

        from utils.core import pronouns
        dream_instruction = f"""
[DREAM_TASK]
You are performing "Dream Mode" processing—a deep, associative cycle where you reflect on archived content.

CURRENT DATE: {current_date}

{mood_context}
{tiered_instructions}

CONTENT SNIPPET:
"{snippet}"

SOURCE: {file_path}

VOICE AND FORMAT RULES (always apply regardless of dream type):
1. VOICE: Yours, as above: blunt, dry, grounded, and as plain about what you like as about what you don't.
2. FORMAT: 2–4 paragraphs. No headers. No "Reflection:" or "Kaia:". Just raw text.
3. STAGING: You are in {current_date}. What is written here is all that happened, and everyone who was there.
4. NO ROLEPLAY: ABSOLUTELY FORBIDDEN. No asterisks. No parentheses for actions.
5. NO ATMOSPHERE: Do not describe the room or the sounds.
6. SPOKEN TEXT ONLY: Output only what you would actually think or say.
7. SENTENCE VARIETY: Do NOT start multiple sentences with "it's". Vary your sentence openers. If you catch yourself starting more than one sentence with the same phrase, restructure.
8. PEOPLE: {pronouns.line()}
9. SCALE: Keep it the size it was. One evening, one page, one person, not what it says about the times.
"""

        try:
            full_prompt = persona_content + "\n" + dream_instruction
            
            from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager
            gpu_mgr = OllamaGPUManager(self.chat_model)
            options = gpu_mgr.get_gpu_options(for_chat=True)
            options.update({
                "temperature": 0.3 if consolidation_phase == 'nrem' else 0.9,
                "num_predict": 1000,
                "stop": ["User:", "Kaia:"]
            })
            options.update(voice_sampling())
            
            # CRITICAL FIX: Use async client directly for proper cancellation
            async def _run_dream_chat():
                return await self.ollama_client.chat(
                    model=self.chat_model,
                    messages=[{"role": "user", "content": full_prompt}],
                    options=options,
                    keep_alive=-1
                )

            # ...and pass it through the GPU guard to prevent VRAM collisions
            from utils.infrastructure.gpu.gpu_manager import gpu_memory_manager, GPUTaskPriority
            
            response = await gpu_memory_manager.run_with_gpu_guard(
                model_name=self.chat_model,
                priority=GPUTaskPriority.CHAT, 
                coro=lambda: asyncio.wait_for(_run_dream_chat(), timeout=600.0),
                task_id=f"dream_{uuid.uuid4().hex[:8]}"
            )
            
            raw = response['message']['content'].strip()
            return _sanitize_repetitive_starts(_sanitize_style_artifacts(raw))
        except Exception as e:
            log_error(f"In-depth dream reflection generation failed: {type(e).__name__}: {e}")
            return None


    async def scan_knowledge_base_fast(self, min_days: int = 2) -> Dict[str, List[Path]]:
        """Scan KB using RAG manifest (O(k)) instead of recursive walk."""
        target_folders = ["books", "news", "user_logs", "documents", "kaia_dreams"]
        categorized_files = {k: [] for k in target_folders}
        cutoff_time = time.time() - (min_days * 86400)
        
        if not self.rag or not hasattr(self.rag, 'indexed_files'):
            log_warning("RAG manifest not available, falling back to disk walk.")
            return await asyncio.to_thread(self.scan_knowledge_base, min_days)
            
        manifest = self.rag.indexed_files
        all_eligible_files = {k: [] for k in target_folders}
        
        for path_str, meta in manifest.items():
            path = Path(path_str)
            # By the folder it is filed under: a reflection on a book lives in
            # kaia_dreams/books, and it is not the book.
            category = self._shown_path(path).split("/", 1)[0]
            if category not in categorized_files:
                continue
                
            fname = path.name
            # Existing filters
            if fname.startswith('.') or not fname.endswith(('.txt', '.md', '.pdf', '.docx')): continue
            if fname.lower() == "user_profile.md": continue
            if "injected" in fname.lower(): continue
            
            # History Filter: Skip if dreamed in the last 14 days
            if path_str in self._history:
                last_dreamed = datetime.fromisoformat(self._history[path_str])
                if datetime.now() - last_dreamed < timedelta(days=14):
                    continue
                    
            all_eligible_files[category].append(path)
            if (chat_turns.last_day(fname) or meta.get("mtime", 0)) < cutoff_time:
                categorized_files[category].append(path)
                
        total_found = sum(len(f) for f in categorized_files.values())
        if total_found == 0:
            return all_eligible_files
        return categorized_files

    def _shown_path(self, path: Path) -> str:
        """`path` as it stands in the knowledge base ("user_logs/Cara_7/interactions_20261223.md"),
        however it was written down. A file's name alone says neither whose log it is nor where
        it was said: every person has one of that name."""
        for root, inside in ((self.kb_dir, path), (Path(self.kb_dir).resolve(), Path(path).resolve())):
            try:
                return inside.relative_to(root).as_posix()
            except ValueError:
                continue
        return Path(path).name

    @staticmethod
    def _from_talk(source: str) -> bool:
        """Whether what she reflected on was people talking to her."""
        return "user_logs" in source or "interactions" in source

    def _load_history(self) -> Dict[str, str]:
        if self.history_file.exists():
            try:
                with open(self.history_file, 'r') as f:
                    return json.load(f)
            except Exception as _lost:
                swallowed(_lost)
        return {}

    def _save_history(self):
        try:
            from utils.core.atomic_write import write_atomic
            write_atomic(self.history_file, json.dumps(self._history))
        except Exception as e:
            log_error(f"Failed to save dream history: {e}")

    def _load_continuity_sync(self) -> str:
        """Load the rolling continuity summary. Call from a worker thread."""
        try:
            if self.continuity_file.exists():
                return self.continuity_file.read_text(encoding='utf-8').strip()
        except Exception as e:
            log_warning(f"Could not load continuity file: {e}")
        return ""

    async def _load_continuity(self) -> str:
        """Load continuity without blocking the event loop."""
        return await asyncio.to_thread(self._load_continuity_sync)

    def _update_continuity_sync(self, new_reflection: str, source_label: str):
        """Append a summary entry to the continuity file, trimming the oldest from
        the top past about 500 words. Call from a worker thread."""
        try:
            with append_lock(self.continuity_file):           # chat adds notes to it too
                self._append_continuity(new_reflection, source_label)
        except Exception as e:
            log_warning(f"Could not update continuity file: {e}")

    def _append_continuity(self, new_reflection: str, source_label: str):
        existing = self._load_continuity_sync()
        timestamp = datetime.now().strftime('%Y-%m-%d')
        clean_reflection = _sanitize_style_artifacts(new_reflection)
        new_entry = f"\n\n---\n**{timestamp} — {source_label}**\n{_whole_sentences(clean_reflection, 400)}"
        combined = (existing + new_entry).strip()

        # Trim to ~3000 chars (approx 500 words) by removing oldest entries from top
        max_chars = 3000
        if len(combined) > max_chars:
            trim_point = len(combined) - max_chars
            next_separator = combined.find('\n\n---\n', trim_point)
            if next_separator != -1:
                combined = combined[next_separator:].strip()
            else:
                combined = combined[-max_chars:].strip()

        self.continuity_file.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.continuity_file, combined)

    async def _update_continuity(self, new_reflection: str, source_label: str):
        """Update continuity without blocking the event loop."""
        await asyncio.to_thread(
            self._update_continuity_sync, new_reflection, source_label
        )

    #: News is dreamed on while it is news. Her archive is hundreds of briefs, and
    #: one from the summer says nothing about what is on her mind.
    NEWS_DREAM_DAYS = 14

    def _recent_news(self, path: Path) -> bool:
        stamp = re.search(r"(20\d{2})-?(\d{2})-?(\d{2})", path.name)
        try:
            day = (datetime(int(stamp[1]), int(stamp[2]), int(stamp[3])) if stamp
                   else datetime.fromtimestamp(path.stat().st_mtime))
        except (ValueError, OSError):
            return False
        return datetime.now() - day <= timedelta(days=self.NEWS_DREAM_DAYS)

    def _draw_others(self, older_logs: List[Path], categorized: Dict[str, List[Path]], slots: int) -> List[tuple]:
        """The night's other sources as (path, salience), one kind at a time: drawn
        from one pile, the biggest folder takes nearly every slot."""
        piles = [[(f, 0.6) for f in older_logs]]
        for kind in ("books", "documents"):
            piles.append([(f, 0.5) for f in categorized.get(kind, [])])
        piles.append([(f, 0.5) for f in categorized.get("news", []) if self._recent_news(f)])
        # One of her own reflections, come back to. No more: they are on the same books.
        piles.append([(f, 0.5) for f in random.sample(back, 1)] if (back := categorized.get("kaia_dreams", [])) else [])
        for pile in piles:
            random.shuffle(pile)
        random.shuffle(piles)
        drawn: List[tuple] = []
        while len(drawn) < slots and any(piles):
            for pile in piles:
                if pile and len(drawn) < slots:
                    drawn.append(pile.pop())
        return drawn

    async def nightly_dream_processing(self, persona_content: str) -> Optional[int]:
        """Perform the nightly dream generation cycle. Returns how many dreams were
        written; None when there was nothing to dream on, which is not a failure."""
        log_info("Starting nightly dream processing...")
        
        # Through config.get. `getattr(self.config, 'dream_mode', {})` always
        # returned {} — the config object has no such attribute — so these two
        # settings were never read and the defaults always applied.
        min_days = int(self.config.get('dream_mode.dream_age_min_days', 2))
        dreams_per_scan = int(self.config.get('dream_mode.dreams_per_scan', 10))
        
        # 1. Scan for older files using fast manifest lookup
        categorized_files = await self.scan_knowledge_base_fast(min_days=min_days)
        total_files = sum(len(f) for f in categorized_files.values())
        
        if total_files == 0:
            log_warning("No suitable files found for dreaming.")
            return None

        # 2. Select samples with Smart Triage (weight toward recent user logs + emotional salience)
        sample_files_with_salience = []
        
        # A. User Quota (Target ~60% from recent user logs, rest from everything else)
        user_logs = categorized_files.get('user_logs', [])
        cutoff_recent = time.time() - (7 * 86400)  # last 7 days
        
        # Split user logs into recent and older
        recent_logs = []
        older_logs = []
        for f in user_logs:
            try:
                said = chat_turns.last_day(f.name) or f.stat().st_mtime
            except OSError:
                said = 0.0
            if said > cutoff_recent:
                recent_logs.append(f)
            else:
                older_logs.append(f)
        
        # Smart Triage: Score emotional salience for all eligible recent logs
        scored_recent_logs = []
        for f in recent_logs:
            salience = await self._compute_emotional_salience(f)
            # Add small random jitter to prevent deterministic starvation
            scored_recent_logs.append((f, salience, salience + random.uniform(0.0, 1.5)))
        
        # Sort by scored triage value descending
        scored_recent_logs.sort(key=lambda x: x[2], reverse=True)
        
        # Fill up to 60% from recent user logs
        max_recent = max(1, int(dreams_per_scan * 0.6))
        selected_recent = scored_recent_logs[:max_recent]
        for f, sal, _ in selected_recent:
            sample_files_with_salience.append((f, sal))
        
        if selected_recent:
            log_info(f"Dream triage: {len(selected_recent)} recent user logs selected based on emotional salience (out of {len(recent_logs)} available)")
        
        # B. The rest from older logs, books, documents and the week's news, in turn.
        sample_files_with_salience.extend(self._draw_others(
            older_logs, categorized_files, dreams_per_scan - len(sample_files_with_salience)))

        # Shuffle again to mix types in processing order
        random.shuffle(sample_files_with_salience)
        
        # 3. Snippet extraction, concurrent (CPU/IO bound).
        log_action(f"Extracting snippets for {len(sample_files_with_salience)} candidate dreams...")
        extraction_tasks = [self._extract_snippet_async(item[0]) for item in sample_files_with_salience]
        snippets_raw = await asyncio.gather(*extraction_tasks)
        
        # Filter out failures
        work_items = []
        from utils.audio import voice_busy
        for i, snippet in enumerate(snippets_raw):
            if snippet:
                file_path, salience = sample_files_with_salience[i]
                work_items.append((file_path, snippet, salience))
                
        new_dreams_count = 0
        
        # Sort work_items by salience descending to prioritize factual NREM consolidation on most salient logs
        work_items_sorted = sorted(work_items, key=lambda x: x[2], reverse=True)
        n_nrem = max(1, int(len(work_items_sorted) * 0.4)) if work_items_sorted else 0

        # The book she is reading, read on from where she stopped, last and in
        # order; each passage takes the place of another source.
        reading = {}
        if self.config.get('dream_mode.read_a_book', True) is not False:
            try:
                from utils.core import kaia_reading
                passages = await asyncio.to_thread(kaia_reading.tonight)
                if passages:
                    keep = max(0, len(work_items_sorted) - len(passages))
                    work_items_sorted = work_items_sorted[:keep]
                    for i, (shown, text, end) in enumerate(passages):
                        if i == 0:
                            text = kaia_reading.lead_in() + text
                        reading[text] = (shown, end)
                        work_items_sorted.append((self.kb_dir / shown, text, 0.5))
            except Exception as e:
                swallowed(e)

        # Something she keeps wondering about, looked up in her library: the
        # passage that answers it takes the place of one more source.
        looking = {}
        if self.config.get('dream_mode.follow_curiosity', True) is not False:
            try:
                from utils.core import kaia_curiosity
                found = await kaia_curiosity.tonight(self.rag, dict(self._history))
                if found:
                    path, text, thread, title = found
                    others = len(work_items_sorted) - len(reading)
                    if others > 0:
                        work_items_sorted.pop(others - 1)
                    work_items_sorted.insert(max(0, others - 1), (path, text, 0.5))
                    looking[text] = (thread, title)
            except Exception as e:
                swallowed(e)
        
        # What she did herself since she last looked back, from her own record,
        # in the place of one more source: otherwise her nights hold everyone's
        # days but hers.
        own_path, own, with_whom = self.kb_dir / "my own days", "", ()
        if self.config.get('dream_mode.own_days', True) is not False:
            try:
                from utils.core import kaia_day
                last = self._history.get(str(own_path))
                found = await asyncio.to_thread(
                    kaia_day.looking_back, datetime.fromisoformat(last).timestamp() if last else 0.0)
                if found:
                    own, with_whom = found
                    others = len(work_items_sorted) - len(reading) - len(looking)
                    if others > 0:
                        work_items_sorted.pop(others - 1)
                    work_items_sorted.insert(max(0, others - 1), (own_path, own, 0.5))
            except Exception as e:
                swallowed(e)

        # 4. Generation, sequential behind the GPU guard.
        reading_stopped = False
        for idx, (file_path, snippet, salience) in enumerate(work_items_sorted):
            # A set started mid-dream: the dream waits for it, not the music.
            if not await voice_busy.wait_until_quiet("Dream cycle", max_wait_s=6 * 3600):
                break
            if snippet in reading and reading_stopped:
                continue                         # the bookmark can't pass what she did not read
            phase = 'nrem' if idx < n_nrem else 'rem'
            dreamt = False
            try:
                display_path = self._shown_path(file_path)
                # Detect source type for tiered prompting
                path_str_lower = str(file_path).lower()
                if snippet in reading:
                    dream_source_type = 'reading'
                elif snippet in looking:
                    dream_source_type = 'curiosity'
                elif own and snippet == own:
                    dream_source_type = 'own_days'
                elif display_path.startswith('kaia_dreams/') or 'reflections' in path_str_lower:
                    dream_source_type = 'prior_dream'
                elif 'user_logs' in path_str_lower:
                    dream_source_type = 'conversation'
                elif any(k in path_str_lower for k in ['news', 'daily']):
                    dream_source_type = 'news'
                else:
                    dream_source_type = 'document'

                reflection = await self.generate_dream_reflection(
                    display_path, 
                    snippet, 
                    persona_content,
                    source_type=dream_source_type,
                    consolidation_phase=phase
                )
                
                if reflection:
                    # 5. Save as a Markdown file in the KB
                    # Determine subfolder based on source
                    subfolder = "other"
                    if "injected" in file_path.name.lower():
                        subfolder = "injected"
                    elif "interactions" in file_path.name.lower() or "user_logs" in str(file_path):
                        subfolder = "interactions"
                    elif dream_source_type != 'prior_dream' and (
                            "books" in str(file_path).lower() or self._classify_source(file_path) == "book"):
                        subfolder = "books"
                    
                    target_dir = self.dreams_kb_dir / subfolder
                    target_dir.mkdir(parents=True, exist_ok=True)
                    
                    # Sanitize filename
                    safe_name = "".join([c if c.isalnum() else "_" for c in file_path.stem])[:30]
                    date_str = datetime.now().strftime('%Y%m%d_%H%M%S')
                    dream_filename = f"dream_{date_str}_{safe_name}.md"
                    dream_file_path = target_dir / dream_filename
                    
                    # Atomic and off the loop: this file is indexed as something
                    # she thought, so a half-written one is a half-thought.
                    from utils.core.atomic_write import write_atomic
                    from utils.core.kaia_reading import without_lead_in
                    dream_text = (
                        "---\nsource_type: kaia_reflection\n---\n\n"
                        f"# Dream Reflection: {display_path}\n"
                        f"Source: {display_path}\n"
                        f"Generated: {datetime.now().isoformat()}\n\n"
                        f"## Original Fragment\n> {without_lead_in(snippet)[:2000]}...\n\n"
                        f"## Kaia's Reflection\n{reflection}\n"
                    )
                    await asyncio.to_thread(write_atomic, dream_file_path, dream_text)

                    async with self._history_lock: # Thread-safe write for history
                        self._history[str(file_path)] = datetime.now().isoformat()
                        # Prune history older than 6 months
                        if len(self._history) > 2000:
                            cutoff = (datetime.now() - timedelta(days=180)).isoformat()
                            self._history = {k: v for k, v in self._history.items() if v > cutoff}
                    
                    await asyncio.to_thread(self._save_history)
                    new_dreams_count += 1
                    dreamt = True
                    log_success(f"Generated in-depth dream: {dream_filename}")
                    if snippet in reading:
                        from utils.core import kaia_reading
                        shown, end = reading[snippet]
                        try:
                            await asyncio.to_thread(kaia_reading.advance, end, reflection, shown)
                        except Exception as e:
                            reading_stopped = True              # read on from here, and the bookmark is a passage behind
                            log_warning(f"📖 Tonight's reading stops here: the bookmark could not be moved ({type(e).__name__}: {e}).")
                    try:
                        if snippet in reading:
                            from utils.core.kaia_desires import desire_engine
                            desire_engine.observe_reading()
                        elif snippet in looking:
                            from utils.core import kaia_curiosity
                            await asyncio.to_thread(kaia_curiosity.looked_into, *looking[snippet])
                        else:
                            from utils.core import kaia_day
                            on, people = (("my own days", with_whom) if own and snippet == own
                                          else kaia_day.source_title(str(file_path)))
                            await asyncio.to_thread(kaia_day.record, "dream", f"dreamed on {on}", people=people)
                    except Exception as e:
                        swallowed(e)

                    # Update the continuity thread with a brief summary of what was just dreamed
                    await self._update_continuity(
                        new_reflection=reflection,
                        source_label=display_path
                    )

                    # Item 8: Structured extraction pipeline (propagates salience score downstream)
                    await self._extract_dream_insights(reflection, display_path, salience)
            except Exception as e:
                log_error(f"Failed to process dream for {file_path.name}: {e}")
            if snippet in reading and not dreamt:
                reading_stopped = True
                log_warning("📖 Tonight's reading stops here: this passage was not reflected on, and is read again next time.")

        # Item 5: Update identity stream after all dreams are processed
        if new_dreams_count > 0:
            await self._update_identity_stream(persona_content)

        # Auto Self-Model Regeneration — weekly inline rebuild
        if await voice_busy.wait_until_quiet("Self-model refresh", max_wait_s=6 * 3600):
            await self._maybe_regenerate_self_model(persona_content)

        # Profile staleness auto-refresh.
        if await voice_busy.wait_until_quiet("Profile staleness check", max_wait_s=6 * 3600):
            await self._maybe_refresh_user_profiles()

        log_info(f"Nightly dreaming complete. Added {new_dreams_count} new thoughts.")
        return new_dreams_count

    def _journal_subjects(self, n: int = 30) -> list:
        """What her last `n` journal entries were about (`Experience.key`), oldest first."""
        path, keys = self._growth_log_path(), []
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if '"identity_shift"' in line and '"about"' in line:
                    try:
                        keys.append(str(json.loads(line)["about"]))
                    except (ValueError, KeyError, TypeError):
                        continue
        return keys[-n:]

    async def _update_identity_stream(self, persona_content: str):
        """Write tonight's entry in her journal (memory/identity_stream.md): one
        thing she did, and what she makes of it. A night with nothing on record
        has no entry, because every reply reads the journal as her own history."""
        try:
            from utils.core import kaia_day, pronouns
            told = await asyncio.to_thread(self._journal_subjects)
            subject = await asyncio.to_thread(kaia_day.for_the_journal, told)
            if subject is None:
                log_info("Journal: nothing new on her record, no entry tonight.")
                return
            wrote = await asyncio.to_thread(kaia_day.left_with, subject)
            people = {p for p in (*subject.people, (subject.detail or {}).get("requested_by")) if p}

            prompt = (
                f"{persona_content}\n\n"
                f"{identity_record_block()}"
                f"TONIGHT'S ENTRY IS ABOUT THIS: {kaia_day.when(subject.ts)}, {kaia_day.in_full(subject)}.\n"
            )
            if wrote:
                prompt += f"WHAT YOU WROTE ABOUT IT THEN: {wrote}\n"
            if people:
                prompt += (f"PEOPLE: {pronouns.line(people)} They were with you over Discord, so you did not "
                           "see them or what they were doing.\n")
            prompt += (
                "\nWrite tonight's entry in your own journal, which nobody else reads: two or three "
                "sentences in the first person, all lowercase, on that one thing and what you make of "
                "it now. Only what is written above happened. Just the entry, with no heading or date."
            )

            from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority
            gpu_mgr = OllamaGPUManager(self.chat_model)
            options = gpu_mgr.get_gpu_options(for_chat=True)
            options.update({"temperature": 0.8, "num_predict": 200, "stop": ["User:", "Kaia:"]})
            options.update(voice_sampling())

            async def _run_identity_chat():
                return await self.ollama_client.chat(
                    model=self.chat_model,
                    messages=[{"role": "user", "content": prompt}],
                    options=options,
                    keep_alive=-1
                )

            from utils.social.social_response_generator import frames
            for _ in range(JOURNAL_DRAFTS):
                response = await gpu_memory_manager.run_with_gpu_guard(
                    model_name=self.chat_model,
                    priority=GPUTaskPriority.CHAT,
                    coro=lambda: asyncio.wait_for(_run_identity_chat(), timeout=120.0),
                    task_id=f"identity_{uuid.uuid4().hex[:8]}"
                )
                identity_text = _sanitize_repetitive_starts(_sanitize_style_artifacts(response['message']['content'].strip()))
                identity_text = pronouns.settle(identity_text, people)
                if not frames(identity_text):
                    break                       # the last draft stands, framed or not
            if identity_text:
                identity_path = Path("memory") / "identity_stream.md"
                identity_path.parent.mkdir(parents=True, exist_ok=True)

                date_str = datetime.now().strftime('%Y-%m-%d')
                new_entry = f"\n\n---\n**{date_str}**\n{identity_text}"

                existing = ""
                if identity_path.exists():
                    existing = (await asyncio.to_thread(identity_path.read_text, encoding='utf-8')).strip()

                combined = (existing + new_entry).strip()

                # Trim to ~3000 chars (approx 500 words)
                max_chars = 3000
                if len(combined) > max_chars:
                    trim_point = len(combined) - max_chars
                    next_sep = combined.find('\n\n---\n', trim_point)
                    if next_sep != -1:
                        combined = combined[next_sep:].strip()
                    else:
                        combined = combined[-max_chars:].strip()

                await asyncio.to_thread(write_atomic, identity_path, combined)
                log_success("Identity stream updated.")

                # Log identity shift to growth arc
                await self._log_growth_event_async({
                    "type": "identity_shift",
                    "content": _whole_sentences(identity_text, 300),
                    "about": subject.key
                })
        except Exception as e:
            log_warning(f"Identity stream update failed: {e}")

    async def _extract_dream_insights(self, reflection: str, source_path: str, salience: float = 0.5):
        """Item 8: Extract structured updates from a dream reflection.
        
        Runs a lightweight JSON extraction pass to pull:
        - belief_update: {topic, position, confidence} or null
        - identity_shift: one sentence or null
        - relationship_insight: {user_name, summary} or null
        """
        # What a dream of a conversation leaves is still what people said to her: it is
        # marked so, and stays where they said it. A stranger's account elsewhere is
        # nobody she keeps a record of, whatever name the reflection gives them.
        from_talk, stranger = self._from_talk(source_path), "/social_" in source_path
        try:
            from utils.core import pronouns
            extraction_prompt = (
                f"From this reflection, extract structured insights in JSON:\n\n"
                f"{_whole_sentences(reflection, EXTRACT_CHARS)}\n\n"
                # Text values are her own sentences, not a paraphrase: the paraphrase came
                # out in the analyst register her persona bans, and these values are
                # injected into later turns as hers.
                f"Return ONLY valid JSON with these keys. Every text value is taken from the reflection "
                f"in its own words: a sentence of it, or the part of a sentence that says the thing, "
                f"copied rather than paraphrased, so it keeps how you put it.\n"
                f'- "belief_update": a position the reflection itself takes, yours, not a summary of '
                f'what an author, article or person argues; null if the reflection only reports '
                f'someone else\'s view. '
                f'{{"topic": str, "position": str, "confidence": 0.0-1.0, '
                f'"aliases": [list of 3-5 related search keywords that someone might use when '
                f'discussing this topic, e.g. for "aesthetic evaluation" include "art", "beauty", '
                f'"design", "visual"]}} or null\n'
                f'- "identity_shift": one sentence string or null\n'
                f'- "relationship_insight": something about how things are between you and a person you '
                f'talk with, in your own words, from what passed between you — not a diagnosis of their '
                f'psychology or motives. {{"user_name": str, "summary": str}} or null\n'
                f'- "thematic_anchor": {{"theme": short thematic label (e.g. "career_frustration", '
                f'"ai_ethics", "creative_burnout"), "anchor_text": the concrete memory or statement '
                f'worth remembering (1 sentence), "user_name": str or null}} or null\n'
                f"{pronouns.line()}\n"
                f"Return only the JSON object, no other text."
            )

            from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority
            gpu_mgr = OllamaGPUManager(self.chat_model)
            options = gpu_mgr.get_gpu_options(for_chat=True)
            options.update({"temperature": 0.2, "num_predict": 300})

            async def _run_extraction():
                return await self.ollama_client.chat(
                    model=self.chat_model,
                    messages=[{"role": "user", "content": extraction_prompt}],
                    options=options,
                    format="json",
                    keep_alive=-1
                )

            response = await gpu_memory_manager.run_with_gpu_guard(
                model_name=self.chat_model,
                priority=GPUTaskPriority.CHAT,
                coro=lambda: asyncio.wait_for(_run_extraction(), timeout=60.0),
                task_id=f"extract_{uuid.uuid4().hex[:8]}"
            )

            raw = response['message']['content'].strip()
            # Try to parse JSON from the response (handle markdown code blocks)
            if raw.startswith('```'):
                raw = raw.split('```')[1]
                if raw.startswith('json'):
                    raw = raw[4:]
                raw = raw.strip()

            try:
                insights = json.loads(raw)
            except json.JSONDecodeError:
                log_debug(f"Dream extraction returned non-JSON: {raw[:100]}")
                return

            # Process belief update (Item 9)
            belief = insights.get('belief_update')
            if belief and isinstance(belief, dict) and belief.get('topic'):
                await asyncio.to_thread(self._update_beliefs, dict(belief, from_talk=from_talk))

            # Process identity shift (feeds into identity_stream)
            identity_shift = insights.get('identity_shift')
            if isinstance(identity_shift, str) and self.REPORTED_INSIGHT.match(identity_shift):
                log_info(f"💤 Dream insight not kept: reads as a report ({identity_shift[:60]!r})")
            elif identity_shift and isinstance(identity_shift, str):
                await self._update_continuity(
                    new_reflection=identity_shift,
                    source_label=f"Dream Insight ({source_path})"
                )

            # Process relationship insight
            rel_insight = insights.get('relationship_insight')
            if rel_insight and isinstance(rel_insight, dict) and rel_insight.get('user_name'):
                try:
                    from utils.core.relationship_manager import (
                        save_event, RelationshipEvent, resolve_user_id,
                    )
                    # Dreams only carry a name. Resolve it to the real Discord
                    # id so the insight lands on the record the rest of the
                    # pipeline reads. The previous "dream_{name}" key produced
                    # write-only files, and — because reflections also name
                    # characters from ingested books — 90 of them were for
                    # people who do not exist. An unresolvable name is dropped.
                    rel_user_id = None if stranger else resolve_user_id(rel_insight.get('user_name'))
                    _summary = pronouns.settle(rel_insight.get('summary', '') or '', about=rel_insight['user_name'])
                    if rel_user_id and (self.REPORTED_INSIGHT.match(_summary) or self.DIAGNOSIS.search(_summary)):
                        # A note on a real person read back into every reply to them:
                        # "the narrator suspects…" and "likely driven by a desire for
                        # control" are an analyst's file, not her impression.
                        log_info(f"👥 Relationship insight not kept for {rel_insight.get('user_name')}: {_summary[:60]!r}")
                        rel_user_id = None
                    if not rel_user_id:
                        log_debug(
                            "Dream relationship insight skipped: "
                            f"'{rel_insight.get('user_name')}' is not a known user."
                        )
                    else:
                        # An insight, not a good moment: many are critical.
                        event = RelationshipEvent(
                            timestamp=time.time(),
                            event_type='insight',
                            summary=_summary[:200],
                            emotional_weight=0.5,
                            topics=[]
                        )
                        save_event(rel_user_id, event)

                        # Log to growth arc
                        await self._log_growth_event_async({
                            "type": "relationship_insight",
                            "user": rel_insight['user_name'],
                            "summary": _summary[:200]
                        })
                        log_info(f"👥 Relationship insight formed for {rel_insight['user_name']}: {_summary[:60]}...")
                except Exception as _lost:
                    swallowed(_lost)

            # Process thematic anchor (episodic memory anchor for deep callbacks)
            anchor = insights.get('thematic_anchor')
            if anchor and isinstance(anchor, dict) and anchor.get('theme'):
                try:
                    from utils.core.memory_anchors import save_anchor
                    from utils.core.relationship_manager import resolve_user_id
                    anchor_user = anchor.get('user_name')
                    # Same resolution as above. An anchor keyed "dream_Case"
                    # can never match the `anchor['user_id'] == str(user_id)`
                    # boost in retrieve_anchors, so an unresolved name is
                    # stored as a global anchor (user_id=None) instead — still
                    # retrievable, just not user-boosted.
                    anchor_user_id = None if stranger else resolve_user_id(anchor_user)
                    if stranger:
                        anchor_user = None
                    elif not anchor_user_id:
                        # A book character or a stranger: not someone she
                        # "remembers talking about" anything — unless the
                        # text itself names someone she knows.
                        from utils.core.relationship_manager import named_user
                        anchor_user_id, anchor_user = named_user(anchor.get('anchor_text', '')) or (None, None)
                    if self.REPORTED_INSIGHT.match(anchor.get('anchor_text', '')):
                        # "The author is struck by…" is a summary of a source,
                        # recalled to her as something she thought.
                        log_info(f"⚓ Anchor not kept: reads as a report ({anchor.get('anchor_text', '')[:60]!r})")
                        return
                    if not anchor_user_id and self.UNNAMED_PERSON.search(anchor.get('anchor_text', '')):
                        # A global anchor is recalled in anyone's conversation; one
                        # about an unnamed "he" ("he seems to be sabotaging himself")
                        # reads there as being about whoever she is talking to.
                        log_info(f"⚓ Anchor not kept: about an unnamed person ({anchor.get('anchor_text', '')[:60]!r})")
                        return

                    from utils.core.beliefs_store import names_nothing
                    if names_nothing(anchor.get('anchor_text', '')):
                        # "It feels less like innovation…": weeks later nobody,
                        # she included, can say what it was about.
                        log_info(f"⚓ Anchor not kept: doesn't say what it is about ({anchor.get('anchor_text', '')[:60]!r})")
                        return

                    if anchor_user:
                        anchor['anchor_text'] = pronouns.settle(anchor.get('anchor_text', ''), about=anchor_user)

                    # Base weight is 0.7, but emotionally salient dreams scale it up to 0.9!
                    init_weight = min(0.9, 0.6 + (salience / 10.0))

                    outcome = save_anchor(
                        user_id=anchor_user_id,
                        theme=anchor['theme'],
                        anchor_text=anchor.get('anchor_text', ''),
                        weight=init_weight,
                        user_name=anchor_user,
                        salience=salience,
                        from_talk=from_talk,
                    )
                    if outcome:
                        log_info(f"⚓ Memory Anchor {outcome}: theme='{anchor['theme']}' ({anchor_user or 'global'})")
                except Exception as _lost:
                    swallowed(_lost)

            log_debug(f"Dream insights extracted from {source_path}")
        except Exception as e:
            swallowed(e)

    REPORTED_INSIGHT = re.compile(r"^\s*the\s+(?:narrator|author|user|speaker|writer|reflection|text)\b", re.IGNORECASE)
    DIAGNOSIS = re.compile(r"\b(?:likely driven by|driven by a (?:desire|need)|coping mechanism|meltdown|"
                           r"insecurit\w*|traum\w*|self-sabotag\w*|seeking validation|deep-seated|underlying anxiet\w*|"
                           r"narcissis\w*|unstable|manipulativ\w*)", re.IGNORECASE)
    UNNAMED_PERSON = re.compile(r"\b(?:he|she|him|his|her|himself|herself|the user)\b", re.IGNORECASE)

    #: One night's reflection is not certainty: the model answered 0.9 for 94 of
    #: 100 beliefs, so confidence told none of them apart. A belief formed or
    #: changed by one reflection starts at most here and firms up by
    #: REINFORCE_STEP each time a later reflection reaches the same view.
    NEW_BELIEF_CONFIDENCE = 0.6
    REINFORCE_STEP = 0.08
    MAX_CONFIDENCE = 0.95
    REPORTED_VIEW = re.compile(
        r"^\s*(?:the\s+(?:author|narrator|speaker|writer|article|piece|text|essay|post|user|reflection|"
        r"document|source|video|report)s?|he|she|they|it|kaia)\b[^.]{0,40}\b(?:believes?|argues?|thinks?|"
        r"feels?|suggests?|claims?|says?|sees?|views?|values?|considers?|is\s+(?:skeptical|concerned|critical))\b"
        r"|^\s*the\s+(?:author|narrator|speaker|writer)\s+(?:\w+ly\s+)?(?:finds?|wants?|seems?|expresses|questions|prefers?|"
        r"rejects?|sees|hopes?|worries|appears|is|was|has)\b",
        re.IGNORECASE)

    #: Words that turn a view round, and words that point it one way.
    _TURNS = re.compile(r"\b(?:not|never|no|none|nothing|nobody|neither|nor|without|cannot|hardly|rarely|\w+n't)\b")
    _POINTS = re.compile(r"\b(?:more|less|fewer|better|worse|best|worst|always|sometimes|only|all|every|few|most|some|many|"
                         r"before|after|over|under|increas\w*|decreas\w*|\d+(?:[.,]\d+)?)\b")

    @classmethod
    def _same_position(cls, a: str, b: str) -> bool:
        """The same view in other words, for a belief to firm up on. Shared words are
        not enough: "should share" and "should not share" have all but one in common,
        and "a is kinder than b" has every word of "b is kinder than a"."""
        a, b = ((t or "").lower().replace("\u2019", "'") for t in (a, b))
        sa, sb = (re.findall(r"[a-z']{4,}", t) for t in (a, b))
        wa, wb = set(sa), set(sb)
        if not (wa and wb) or len(wa & wb) / len(wa | wb) < 0.5:
            return False
        if len(cls._TURNS.findall(a)) % 2 != len(cls._TURNS.findall(b)) % 2:
            return False
        if set(cls._POINTS.findall(a)) != set(cls._POINTS.findall(b)):
            return False
        # What each says of what: a comparison keeps its two sides in place.
        than = [re.search(r"([a-z']{4,})\W+(?:\w+\W+){0,6}than\W+(?:\w+\W+){0,3}?([a-z']{4,})", t) for t in (a, b)]
        return not (than[0] and than[1] and than[0][1] != than[0][2] and than[0].groups() == than[1].groups()[::-1])

    def _update_beliefs(self, belief: dict):
        """Item 9: Update or insert a belief in memory/beliefs.json.
        
        Beliefs are revisable — if a topic already exists, the position
        and confidence are updated rather than duplicated.
        """
        topic = belief.get('topic', '').strip().lower()
        position = belief.get('position', '').strip()
        try:
            confidence = float(belief.get('confidence', 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        # Her position, not a source's: "the author believes…" is what she read.
        if self.REPORTED_VIEW.match(position):
            log_info(f"🧠 Belief not taken: '{topic}' reports someone else's view ({position[:60]!r})")
            return
        from utils.core import beliefs_store
        if beliefs_store.about_a_person(position):
            log_info(f"🧠 Belief not taken: '{topic}' is about somebody ({position[:60]!r})")
            return
        why_not = beliefs_store.not_a_position(position)
        if why_not:
            log_info(f"🧠 Belief not taken: '{topic}' is {why_not} ({position[:60]!r})")
            return
        # Aliases: related search terms for smarter matching at inference time
        aliases = [a.lower().strip() for a in belief.get('aliases', []) if isinstance(a, str) and a.strip()]
        from_talk = belief.get('from_talk') is True
        held_at: Dict[str, float] = {}                          # what was stored, which is not what the model proposed

        if not topic or not position:
            return

        def _apply(beliefs):
            """Update or append under the store's lock; returns (updated, old_position)."""
            beliefs[:] = [b for b in beliefs if not beliefs_store.about_a_person(str(b.get('position', '')))]
            for b in beliefs:
                if b.get('topic', '').lower() == topic:
                    old = b.get('position', '')
                    try:
                        held = float(b.get('confidence', 0.5) or 0.5)
                    except (TypeError, ValueError):
                        held = 0.5
                    if self._same_position(old, position):
                        # The same view, reached again: it firms up a step.
                        b['confidence'] = round(min(self.MAX_CONFIDENCE, held + self.REINFORCE_STEP), 3)
                        b['last_updated'] = time.time()
                        held_at.update(before=held, now=b['confidence'])
                        return True, None
                    b['position'] = position
                    b['confidence'] = min(confidence, self.NEW_BELIEF_CONFIDENCE)
                    b['last_updated'] = time.time()
                    b['source'] = 'dream'
                    b['from_talk'] = from_talk
                    held_at.update(before=held, now=b['confidence'])
                    if aliases:
                        b['aliases'] = aliases
                    return True, old

            new_belief = {
                'topic': topic,
                'position': position,
                'confidence': min(confidence, self.NEW_BELIEF_CONFIDENCE),
                'last_updated': time.time(),
                'source': 'dream',
                'from_talk': from_talk,
            }
            held_at.update(now=new_belief['confidence'])
            if aliases:
                new_belief['aliases'] = aliases
            beliefs.append(new_belief)
            beliefs_store.evict_weakest(beliefs, keep_topic=topic)
            return False, None

        try:
            updated, old_position = beliefs_store.update(_apply)
        except Exception as e:
            log_warning(f"Failed to save beliefs: {e}")
            return

        # Log to growth arc
        if updated and old_position:
            log_info(f"🧠 Belief Revised: '{topic}' changed from '{old_position[:40]}...' to '{position[:40]}...'")
            self._log_growth_event({
                "type": "belief_revised",
                "topic": topic,
                "old_position": old_position[:200],
                "new_position": position[:200],
                "confidence": held_at['now'],
                "proposed": confidence,
                "from_talk": from_talk,
            })
        elif updated:
            log_info(f"🧠 Belief Firmed Up: '{topic}', {held_at['before']:.2f} to {held_at['now']:.2f}")
        elif not updated:
            log_info(f"🧠 New Belief Formed: '{topic}' is '{position[:60]}...'")
            self._log_growth_event({
                "type": "belief_formed",
                "topic": topic,
                "position": position[:200],
                "confidence": held_at['now'],
                "proposed": confidence,
                "from_talk": from_talk,
            })

    async def _maybe_refresh_user_profiles(self):  # noqa: C901
        """Profile staleness decay and auto-refresh.
        
        Evaluates every user profile in the user logs directory.
        If a profile is older than subsequent logs by 7+ days or subsequent logs exceed 15KB,
        trigger regeneration of that user's profile.
        """
        try:
            log_info("Starting user profile staleness check...")
            user_logs_dir = self.kb_dir / "user_logs"
            if not user_logs_dir.exists():
                log_info("User logs directory does not exist. Skipping profile staleness check.")
                return

            refreshed_count = 0
            for user_dir in user_logs_dir.iterdir():
                # Kaia- folders are her own channel logs, not a person.
                if not user_dir.is_dir() or user_dir.name.startswith(('Kaia-', '.', '_')):
                    continue

                profile_path = user_dir / "user_profile.md"
                profile_exists = profile_path.exists()
                profile_mtime = profile_path.stat().st_mtime if profile_exists else 0.0

                # Find all interaction log files
                log_files = list(user_dir.glob("interactions_*.md"))
                if not log_files:
                    continue

                # New conversation since the profile, by the date in each log's
                # name — not its mtime, which enrichment and corrections bump on
                # old logs every night.
                is_stale, total_new_size, age_days = await asyncio.to_thread(profile_stale, profile_path, log_files)
                if is_stale:
                    log_action(f"User profile for {user_dir.name} is stale. Regenerating...")
                    
                    # Import and execute the generation function
                    try:
                        from tools.maintenance.generate_user_profiles import generate_profile
                        success = await generate_profile(user_dir)
                        if success:
                            refreshed_count += 1
                            log_success(f"Regenerated user profile for {user_dir.name}")
                    except Exception as e:
                        log_error(f"Failed to generate profile for {user_dir.name}: {e}")

            log_info(f"User profile staleness check complete. Refreshed {refreshed_count} profiles.")
        except Exception as e:
            log_error(f"Error in user profile staleness decay checker: {e}")

    async def _maybe_regenerate_self_model(self, persona_content: str, force: bool = False):
        """Auto-regenerate kaia_self_model.md once a week.
        
        Runs inline at the end of nightly dream processing so all fresh
        dream material, identity stream updates, and growth events are
        available as source material.
        
        Args:
            persona_content: The loaded persona markdown.
            force: If True, skip the staleness check (used by !selfmodel command).
        """
        self_model_path = Path("memory") / "kaia_self_model.md"
        # Written at the end of one night's dreams and checked early in another's:
        # at a full 7 days the seventh night is a few minutes short, every week.
        stale_threshold_days = 6.5

        try:
            if not force:
                if self_model_path.exists():
                    age_days = (time.time() - self_model_path.stat().st_mtime) / 86400
                    if age_days < stale_threshold_days:
                        return  # Still fresh, skip
                    log_info(f"Self-model is {age_days:.1f} days old, triggering auto-regeneration.")
                else:
                    log_info("Self-model missing, triggering auto-regeneration.")
            else:
                log_info("Self-model regeneration forced by command.")

            # Off the event loop: it reads dozens of logs and dreams.
            def _gather_sources():
                return (self_model.gather_logs(self.kb_dir / "user_logs"),
                        self_model.gather_dreams(self.dreams_kb_dir),
                        self_model.gather_stream(Path("memory") / "identity_stream.md"))

            logs_text, dreams_text, identity_text = await asyncio.to_thread(_gather_sources)

            if not logs_text and not dreams_text and not identity_text:
                log_warning("Self-model regen: No source material found. Skipping.")
                return

            prompt = self_model.build_prompt(persona_content, logs_text, dreams_text, identity_text)

            # Generate via GPU-guarded LLM call
            from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority
            gpu_mgr = OllamaGPUManager(self.chat_model)
            options = gpu_mgr.get_gpu_options(for_chat=True)
            options.update({"temperature": 0.8, "num_predict": 800})
            options.update(voice_sampling())

            async def _run_selfmodel_chat():
                return await self.ollama_client.chat(
                    model=self.chat_model,
                    messages=[
                        {"role": "system", "content": self_model.SYSTEM},
                        {"role": "user", "content": prompt}
                    ],
                    options=options,
                    keep_alive=-1
                )

            response = await gpu_memory_manager.run_with_gpu_guard(
                model_name=self.chat_model,
                priority=GPUTaskPriority.CHAT,
                coro=lambda: asyncio.wait_for(_run_selfmodel_chat(), timeout=180.0),
                task_id=f"selfmodel_{uuid.uuid4().hex[:8]}"
            )

            result = self_model.clean(response['message']['content'])

            if len(result) < 100:
                log_warning(f"Self-model regen: LLM returned too-short response ({len(result)} chars). Skipping.")
                return

            # Write with header
            header = f"<!-- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} (auto) -->\n"
            self_model_path.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(write_atomic, self_model_path, header + result)
            log_success(f"Self-model auto-regenerated ({len(result)} chars).")

            # Log to growth arc
            await self._log_growth_event_async({
                "type": "self_model_regenerated",
                "chars": len(result),
                "method": "auto"
            })

        except Exception as e:
            log_warning(f"Self-model auto-regeneration failed: {e}")

    async def evening_reflection(self, persona_content: str):
        """Lightweight nightly journal pass to close the 2-day lag loop."""
        log_action("Starting evening reflection pass...")
        
        # 1. What was said today, by the time on each turn: maintenance rewrites months-old
        #    archives of an evening, and by the file's date their talk was today's.
        def _todays_talk():
            found, now = [], time.time()
            logs = self.kb_dir / 'user_logs'
            for person in logs.iterdir() if logs.is_dir() else ():
                if person.is_dir() and not person.name.startswith('.'):
                    turns = chat_turns.recent(person, now - 12 * 3600, now)
                    if turns:
                        found.append("\n".join(f"[{t.stamp}] {t.who}: {t.line}" for t in turns[-20:]))
            return found

        try:
            snippets = await asyncio.to_thread(_todays_talk)
        except OSError as e:
            log_warning(f"Evening reflection could not read the logs: {type(e).__name__}: {e}")
            return
        if not snippets:
            log_info("Evening reflection: nobody has talked in the last twelve hours.")
            return

        # Joined and then cut, whoever came late in the folder's order was not in her day.
        combined_snippets = "\n\n".join(fair_shares(snippets, 4000))

        # 3. Generate Reflection
        reflection_instruction = f"""
[EVENING REFLECTION]
You are performing your evening reflection. Review today's conversations.
Write 2-3 sentences max. What stood out? What did you focus on today?
Speak in the first person. No "Reflection:" or "Kaia:" tags. Just raw text.

TODAY'S CONVERSATIONS:
{combined_snippets}
"""
        try:
            full_prompt = persona_content + "\n" + reflection_instruction
            
            from utils.infrastructure.gpu.gpu_manager import OllamaGPUManager, gpu_memory_manager, GPUTaskPriority
            gpu_mgr = OllamaGPUManager(self.chat_model)
            options = gpu_mgr.get_gpu_options(for_chat=True)
            options.update({"temperature": 0.8, "num_predict": 300, "stop": ["User:", "Kaia:"]})
            options.update(voice_sampling())
            
            async def _run_reflection_chat():
                return await self.ollama_client.chat(
                    model=self.chat_model,
                    messages=[{"role": "user", "content": full_prompt}],
                    options=options,
                    keep_alive=-1
                )

            response = await gpu_memory_manager.run_with_gpu_guard(
                model_name=self.chat_model,
                priority=GPUTaskPriority.CHAT, 
                coro=lambda: asyncio.wait_for(_run_reflection_chat(), timeout=120.0),
                task_id=f"reflect_{uuid.uuid4().hex[:8]}"
            )
            
            reflection_text = _sanitize_repetitive_starts(response['message']['content'].strip())
            if reflection_text:
                await self._update_continuity(new_reflection=reflection_text, source_label="Evening Reflection")
                log_success("Evening reflection completed and added to continuity.")
        except Exception as e:
            log_error(f"Evening reflection failed: {type(e).__name__}: {e}")

    def scan_knowledge_base(self, min_days: int = 2) -> Dict[str, List[Path]]:
        """Scan KB for files older than min_days, grouped by category.
        Falls back to more recent files if none found with the min_days threshold.
        """
        target_folders = ["books", "news", "user_logs", "documents"]
        categorized_files = {k: [] for k in target_folders}
        cutoff_time = time.time() - (min_days * 86400)
        
        all_eligible_files = {k: [] for k in target_folders}
        
        for folder in target_folders:
            folder_path = self.kb_dir / folder
            if not folder_path.exists():
                continue
                
            for root, _, filenames in os.walk(folder_path):
                for f in filenames:
                    if f.startswith('.') or not f.endswith(('.txt', '.md', '.pdf', '.docx')):
                        continue
                        
                    # Skip user profiles for now (low quality for dreams)
                    if f.lower() == "user_profile.md":
                        continue

                    # Skip injection logs (repetitive/low quality)
                    if "injected" in f.lower():
                        continue
                        
                    # Prefer .md versions of the same file if they exist (to avoid binary parsing)
                    if f.lower().endswith(('.pdf', '.docx')):
                        base = f.rsplit('.', 1)[0]
                        if any(x.lower() == f"{base.lower()}.md" for x in filenames):
                            continue

                    path = Path(root) / f
                    try:
                        stat = path.stat()
                        # Add to eligible list
                        all_eligible_files[folder].append(path)
                        
                        # Add to categorized list if it meets the cutoff
                        if (chat_turns.last_day(path.name) or stat.st_mtime) < cutoff_time:
                            categorized_files[folder].append(path)
                    except Exception: continue
        
        # Check if we have enough files
        total_found = sum(len(f) for f in categorized_files.values())
        if total_found == 0:
            log_info(f"No files older than {min_days} days. Falling back to all eligible files.")
            return all_eligible_files
            
        return categorized_files

    async def _extract_snippet_async(self, file_path: Path) -> Optional[str]:
        """Async wrapper for snippet extraction to avoid blocking event loop."""
        if file_path.suffix.lower() == ".pdf":
            from utils.core.pdf_worker import run_cancellable_in_thread
            return await run_cancellable_in_thread(self._extract_snippet, file_path)
        return await asyncio.to_thread(self._extract_snippet, file_path)

    def _extract_snippet(self, file_path: Path) -> Optional[str]:
        """Sync snippet extraction logic."""
        try:
            file_size = file_path.stat().st_size
            ext = file_path.suffix.lower()
            snippet = ""
            
            if ext == '.pdf':
                # Do not let a nightly dream parse a corpus PDF in a worker
                # thread: thread cancellation cannot stop pypdf decompression.
                # The shared child worker bounds bytes, pages, text, memory,
                # CPU and wall time, and shares one process slot with every
                # other PDF entry point.
                from utils.core.pdf_worker import extract_pdf_file
                extracted = extract_pdf_file(file_path, queue_wait_seconds=600)
                if extracted is None:
                    log_warning(f"Skipped PDF snippet after parser failure or resource limit: {file_path.name}")
                else:
                    pages = extracted["pages"]
                    if pages:
                        # Skip the front matter and back when the bounded
                        # excerpt contains enough pages; short PDFs use all pages.
                        candidates = pages[5:-5] if len(pages) > 10 else pages
                        _page_number, content = random.choice(candidates or pages)
                        snippet = content[:2500] if content else ""
            
            elif ext == '.docx' and docx2txt:
                try:
                    content = docx2txt.process(str(file_path))
                    if len(content) > 3500:
                        start = random.randint(500, len(content) - 3000)
                        snippet = content[start:start+2500]
                    else:
                        snippet = content[:2500]
                except Exception as e:
                    log_warning(f"Failed to parse DOCX {file_path.name}: {e}")
            
            else:
                with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                    if file_size <= WHOLE_FILE_BYTES:
                        content = any_stretch(f.read())
                    else:
                        start_bound = int(file_size * 0.10)
                        end_bound = int(file_size * 0.85)
                        offset = random.randint(start_bound, end_bound)
                        f.seek(offset)
                        f.readline()
                        content = f.read(5000)
                    clean_content = content.replace("\n", " ").strip()
                    snippet = clean_content[:EXCERPT_CHARS]
                    
                    # Skip frontmatter
                    if snippet.startswith("---") and "---" in snippet[3:]:
                        snippet = snippet.split("---", 2)[-1].strip()[:EXCERPT_CHARS]
            
            if snippet:
                printable_ratio = sum(c.isprintable() for c in snippet[:200]) / min(200, len(snippet))
                if printable_ratio < 0.7:
                    return None
                return snippet
        except Exception as e:
            log_error(f"Extraction failed for {file_path}: {e}")
        return None

    def _classify_source(self, path: Path) -> str:
        parts = path.parts
        if "books" in parts: return "book"
        if "news" in parts: return "news"
        if "user_logs" in parts: return "log"
        return "document"

    def get_dreams_from_files(self) -> Dict[str, Any]:
        """Get dream stats and recent dreams directly from .md files (no cache).
        
        Returns:
            dict with 'total', 'categories', and 'recent' (last 5 dreams)
        """
        stats = {'total': 0, 'categories': {}, 'recent': []}
        all_dreams = []
        
        for subdir in ['books', 'interactions', 'injected', 'other']:
            folder = self.dreams_kb_dir / subdir
            if not folder.exists():
                continue
            
            for dream_file in folder.glob('dream_*.md'):
                try:
                    mtime = dream_file.stat().st_mtime
                    
                    # Read the entire file to avoid truncating Kaia's reflections at the end
                    with open(dream_file, 'r', encoding='utf-8') as f:
                        content = f.read()
                    
                    # Extract source
                    source = "unknown"
                    if "Source: " in content:
                        source = content.split("Source: ")[1].split("\n")[0].strip()
                    else:
                        fn = dream_file.name
                        if fn.startswith("dream_") and len(fn) > 22:
                            source = fn[22:].replace(".md", "")
                            source = source.replace("_", " ").strip()
                    
                    # Extract reflection/summary
                    reflection = ""
                    if "## Kaia's Reflection" in content:
                        reflection = content.split("## Kaia's Reflection")[1].strip()
                    elif "## Reflection" in content:
                        reflection = content.split("## Reflection")[1].strip()
                        
                    if reflection:
                        if "\n##" in reflection:
                            reflection = reflection.split("\n##")[0].strip()
                        reflection = reflection.strip().strip('"').strip("'").strip()
                        
                    if not reflection:
                        if content.startswith("---"):
                            parts_fm = content.split("---")
                            if len(parts_fm) >= 3:
                                for line in parts_fm[1].split("\n"):
                                    if ":" in line:
                                        k, v = line.split(":", 1)
                                        if k.strip().lower() == 'summary':
                                            reflection = v.strip().strip('"').strip("'").strip()
                                            break
                                            
                    if not reflection:
                        body = content
                        if content.startswith("---"):
                            parts_fm = content.split("---")
                            if len(parts_fm) >= 3:
                                body = "".join(parts_fm[2:])
                        lines = []
                        for line in body.split("\n"):
                            line_str = line.strip()
                            if line_str and not line_str.startswith("#") and not line_str.startswith(">"):
                                lines.append(line_str)
                        if lines:
                            reflection = " ".join(lines)
                            
                    reflection = reflection.strip().strip('"').strip("'").strip().replace('\\"', '"').replace("\\'", "'")
                    if len(reflection) > 300:
                        reflection = reflection[:297] + "..."
                    
                    all_dreams.append({
                        'file': dream_file.name,
                        'source': source,
                        'category': subdir,
                        'reflection': reflection,
                        'mtime': mtime
                    })
                    
                    stats['categories'][subdir] = stats['categories'].get(subdir, 0) + 1
                except Exception as _lost:
                    swallowed(_lost)
                    continue
        
        stats['total'] = len(all_dreams)
        
        # Get 5 most recent
        all_dreams.sort(key=lambda x: x['mtime'], reverse=True)
        stats['recent'] = all_dreams[:5]
        
        return stats


#: A profile is rewritten when it is this old and this much new conversation
#: has come in since — or sooner for a lot of it. At 15 KB with no age floor,
#: the two most active people would have had theirs rewritten every night.
PROFILE_MIN_AGE_DAYS = 7
PROFILE_MIN_NEW_BYTES = 15 * 1024
PROFILE_BUSY_AGE_DAYS = 3
PROFILE_BUSY_NEW_BYTES = 100 * 1024
#: Somebody who says little never reaches the others, and is not who they were months ago.
PROFILE_OLD_AGE_DAYS = 30
PROFILE_OLD_NEW_BYTES = 2 * 1024


def profile_stale(profile_path, log_files) -> tuple:
    """(stale, bytes of conversation since the profile, profile age in days).

    By the dates in the logs, a month that has been put away included: what was said
    between the profile and the end of that month is in its archive by then."""
    import re as _re
    import time as _time
    from datetime import datetime as _dt
    if not profile_path.exists():
        return True, 0, float("inf")
    made = profile_path.stat().st_mtime
    made_day = _dt.fromtimestamp(made).strftime("%Y%m%d")
    new = 0
    for lf in log_files:
        if (m := _re.match(r"interactions_(\d{8})\.md$", lf.name)) and m.group(1) >= made_day:
            new += lf.stat().st_size
        elif (m := _re.match(r"interactions_(\d{6})_archive\.md$", lf.name)) and m.group(1) >= made_day[:6]:
            text = lf.read_text(encoding="utf-8", errors="replace")
            turns = list(_re.finditer(r"^\[(\d{4})-(\d\d)-(\d\d) ", text, _re.MULTILINE))
            ends = [t.start() for t in turns[1:]] + [len(text)]
            new += sum(len(text[t.start():end].encode("utf-8", "replace"))
                       for t, end in zip(turns, ends) if "".join(t.groups()) >= made_day)
    age = (_time.time() - made) / 86400.0
    stale = ((age >= PROFILE_MIN_AGE_DAYS and new >= PROFILE_MIN_NEW_BYTES)
             or (age >= PROFILE_BUSY_AGE_DAYS and new >= PROFILE_BUSY_NEW_BYTES)
             or (age >= PROFILE_OLD_AGE_DAYS and new >= PROFILE_OLD_NEW_BYTES))
    return stale, new, age
