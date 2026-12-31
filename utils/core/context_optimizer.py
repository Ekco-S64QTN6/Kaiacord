"""
Context Optimization & Personalization
=======================================

Contains:
- Intent, ContextCtx dataclasses (shared types)
- ContextOptimizer: Model-aware token allocation and context trimming
- ContextWeaver: Constructs ContextCtx from raw bot state
- PersonalizationEngine: User preference tracking
- PersistentStateManager: State serialization/deserialization
"""

import os
import asyncio
import re
import json
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import List, Dict

from utils.infrastructure.logging.log_sanitize import summarize_payload
from utils.infrastructure.logging.kaia_logger import (
    log_info, log_success, log_error, log_debug, log_warning
)

# Pre-compiled hot-path regex patterns
RE_OPTIMIZED_LOG = re.compile(r'\[optimized: saved (\d+) tokens\]')
RE_CLEAN_MD = re.compile(r'```[\s\S]*?```|`[^`]*`|[*_~]')

RE_ORIGINAL_FRAG_HEADER = re.compile(r"## Original Fragment\s*", flags=re.IGNORECASE)
RE_SOURCE_HEADER_MATCH = re.compile(r"Source:\s*(.+)", flags=re.IGNORECASE)
RE_SOURCE_HEADER_STRIP = re.compile(r"Source:\s*.+", flags=re.IGNORECASE)
RE_KAIA_REFLECTION_HEADER = re.compile(r"## Kaia's Reflection\s*", flags=re.IGNORECASE)
RE_LEADING_FRONTMATTER = re.compile(r"\A\s*---\n.*?\n---\s*\n", flags=re.DOTALL)
# Anchored against a digit run and matched on the basename only. An unanchored
# `(\d{4})(\d{2})(\d{2})` over the whole path matches inside a 19-digit Discord
# id and raises on the impossible month, so no user-log chunk carries a date —
# which is exactly the provenance a recap needs.
RE_DATE_FROM_PATH = re.compile(r'(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)')
# Monthly rollup archives (`interactions_202608_archive.md`) carry no day.
RE_MONTH_FROM_PATH = re.compile(r'(?<!\d)(20\d{2})(\d{2})(?!\d)')

#: A closing tag inside a passage would end the record it is quoted in.
RE_RECORD_TAG = re.compile(r"<(/?)\s*recorded_knowledge", re.IGNORECASE)


def ratio_model(name):
    """The model a budget is kept for. The persona LoRA (`finetune/`, served as
    `kaia-lora`) takes gemma3:12b's split whichever model it was made from: that is
    the split its training prompts were built with, and under its own name it fell to
    the default and gave retrieval the share history should have."""
    name = (name or "").removesuffix(":latest")
    return "gemma3:12b" if name.split(":")[0] == "kaia-lora" else name

#: Text with few spaces (a link, a table, code) still costs about a token in this many letters.
DENSE_CHARS_PER_TOKEN = 5


@dataclass
class Intent:
    explicit_intent: str
    implied_needs: List[str]
    emotional_context: str
    temporal_focus: str
    relational_context: str
    suggested_strategy: str
    confidence: float

@dataclass
class ContextCtx:
    last_turns: List[str] = field(default_factory=list)
    active_entities: List[str] = field(default_factory=list)
    user_role: str = "user"
    system_state: str = "active"

# NOTE: config is imported lazily in ContextOptimizer.__init__ to avoid circular import



class ContextOptimizer:
    """Model-aware token allocation and context trimming."""
    def __init__(self, model_name=None, max_tokens=None):
        # Lazy import to avoid circular import during module loading
        from utils.infrastructure.system.yaml_config import config
        
        # Use config as single source of truth if not explicitly provided
        self.model_name = model_name or config.chat_model
        self.max_tokens = max_tokens if max_tokens is not None else config.max_context_tokens
        # Token estimation multiplier (configurable for different languages/content types)
        self.token_multiplier = config.token_multiplier
        # Reserved tokens for system reinforcement rules
        self.system_reserve = config.system_reserve_tokens
        # Optimal ratios for different models
        self.ratios = {
            # History over retrieval. At 0.50/0.35 the remainder split 59/41 in
            # RAG's favour and history got 2,522 tokens — around 20 turns, which
            # is not enough to recall what was said yesterday.
            'gemma3:12b': {'persona': 0.10, 'rag': 0.40, 'history': 0.45, 'system': 0.05},
            'gemma4:12b': {'persona': 0.10, 'rag': 0.50, 'history': 0.35, 'system': 0.05},
            'llama3.2': {'persona': 0.15, 'rag': 0.45, 'history': 0.35, 'system': 0.05},
            'default': {'persona': 0.10, 'rag': 0.50, 'history': 0.30, 'system': 0.10}
        }
        self.min_rag_tokens = config.min_rag_tokens if hasattr(config, 'min_rag_tokens') else 1024
        self.min_history_tokens = 512
        self.summarization_tokens = config.summarization_context_tokens
        self.num_ctx = max(config.max_context_tokens, self.max_tokens)
        self._token_cache = OrderedDict() # LRU
        self._max_cache_size = 500
        # Precompiled prompt segments
        self._rag_header = (
            "\n[RELEVANT_KNOWLEDGE_ARCHIVE]\n"
            "Context from your memories, knowledge, and past interactions:\n"
        )
        self._history_header = "\n[CONVERSATION_HISTORY]\n"
        
    def optimize_context(self, category, persona, rag_nodes, history, strategy=None, user_msg_text=""):
        """
        Optimize context by treating the persona as a non-negotiable anchor.
        PERSONA IS NEVER TRUNCATED.
        """
        # 1. Determine Effective Token Limit (Dynamic scaling for Summarization)
        effective_max_tokens = self.max_tokens
        if strategy == "SUMMARIZATION":
            effective_max_tokens = self.summarization_tokens # Boost for full transcript processing (Safe for 12GB VRAM)
            log_info(f"Summarization strategy detected. Boosting context window to {effective_max_tokens} tokens.")
        # What the model is served with (`gpu_manager.gpu_options`) is the ceiling
        # whatever the turn: past it Ollama drops the oldest messages itself.
        effective_max_tokens = min(effective_max_tokens, self.num_ctx)

        # Size only. Interpolating a 150-char slice of the persona still spilled
        # the injected constitution across six log lines per message, because
        # the slice lands mid-document and carries its newlines.
        log_debug(summarize_payload("optimize_context persona", persona))

        # 2. Persona is non-negotiable - calculate its actual token cost
        current_tokens = self._estimate_tokens(persona)

        # 3. Reserve headroom for:
        #    a) Ollama generation response (max_response_tokens, default 2048)
        #    b) System overhead added in _construct_messages (safeguard_block + metadata_block + constraints)
        #       represented accurately by self.system_reserve
        #    c) Current user message tokens
        from utils.infrastructure.system.yaml_config import config as _cfg
        response_reserve = getattr(_cfg, 'max_response_tokens', 2048)
        user_msg_tokens = self._estimate_tokens(user_msg_text) if user_msg_text else 250
        fixed_overhead = self.system_reserve + response_reserve + user_msg_tokens

        # 4. Calculate available budget for RAG and History combined
        remaining_budget = max(effective_max_tokens - current_tokens - fixed_overhead, 0)
        if remaining_budget < self.min_history_tokens:
            log_warning(f"[TOKEN_BUDGET] {remaining_budget} tokens left for what she remembers and what was said: "
                        f"persona and notes {current_tokens}, this message {user_msg_tokens}, reserved "
                        f"{self.system_reserve + response_reserve}, of {effective_max_tokens}.")

        # 5. Allocate remainder based on model ratios
        model_ratios = self.ratios.get(ratio_model(self.model_name), self.ratios['default']).copy()
        if strategy == "SUMMARIZATION":
            rag_weight = 0.95
            hist_weight = 0.05
        else:
            rag_weight = model_ratios['rag']
            hist_weight = model_ratios['history']
            
        total_weight = rag_weight + hist_weight
        
        rag_budget = int((rag_weight / total_weight) * remaining_budget)

        # Each has its minimum while there is room for both, and half of what there
        # is when there is not. Neither is given room the window does not have.
        # What retrieval leaves unused goes to history, below.
        if remaining_budget >= (self.min_rag_tokens + self.min_history_tokens):
            rag_budget = min(max(rag_budget, self.min_rag_tokens), remaining_budget - self.min_history_tokens)
        else:
            rag_budget = remaining_budget // 2
        
        # Group and label RAG nodes by source type for structural attribution
        history_nodes = []
        reference_nodes = []
        news_nodes = []
        
        from utils.core.rag_utils import get_node_text, get_node_metadata, is_news_node
        for n in rag_nodes:
            content_raw = get_node_text(n)
            metadata = get_node_metadata(n)
            
            source_type = metadata.get('source_type', '')
            user_name = metadata.get('user_name', '').upper()
            if not user_name and 'user_logs' in (metadata.get('file_path') or '').lower():
                # Backstop for any retrieval path that rebuilds metadata and
                # loses user_name — the recap did exactly that. The owning
                # directory is the only speaker identity a log chunk carries,
                # since every user's daily file is named interactions_<date>.md.
                from utils.core.rag_utils import speaker_from_log_path
                user_name = speaker_from_log_path(metadata.get('file_path', '')).upper()
            path_raw = metadata.get('file_path', '')
            path = path_raw.lower()
            # Hers by where it is kept, never by how it reads: a book with a
            # dream's two headings in it is still a book.
            is_dream = "/kaia_dreams/" in "/" + path.replace("\\", "/") or source_type in ('dream', 'kaia_reflection')

            # COMPOSITE NODE SPLITTING (Specifically for Dream Interactions)
            if is_dream and "## original fragment" in content_raw.lower() and "## kaia's reflection" in content_raw.lower():
                # Split the composite node
                content_lower = content_raw.lower()
                orig_start = content_lower.find("## original fragment")
                refl_start = content_lower.find("## kaia's reflection")
                
                # Extract sections
                original_fragment = content_raw[orig_start:refl_start].strip()
                kaia_reflection = content_raw[refl_start:].strip()
                
                # Clean up "## Original Fragment" header for external record
                original_fragment = RE_ORIGINAL_FRAG_HEADER.sub("", original_fragment)
                
                # Try to extract the source from the header if possible
                file_origin = os.path.basename(path_raw or 'Dream Source')
                source_match = RE_SOURCE_HEADER_MATCH.search(original_fragment)
                if source_match:
                    file_origin = os.path.basename(source_match.group(1).strip())
                    original_fragment = RE_SOURCE_HEADER_STRIP.sub("", original_fragment).strip()
                
                # Add Original Fragment as RECORDED KNOWLEDGE
                reference_nodes.append((original_fragment, path_raw, file_origin))
                
                # Add Kaia's Reflection as LIVED EXPERIENCE
                kaia_reflection = RE_KAIA_REFLECTION_HEADER.sub("", kaia_reflection).strip()
                history_nodes.append((f"[INTERNAL REFLECTION (DREAM)]\n{kaia_reflection}", path_raw, None))
                continue

            # A dream chunk holding only part of the composite, or a
            # consolidated synthesis. The fragment half is what she read; the
            # rest is what she thought, and went in as recorded knowledge.
            if is_dream:
                if RE_ORIGINAL_FRAG_HEADER.search(content_raw):
                    fragment = RE_ORIGINAL_FRAG_HEADER.sub("", content_raw)
                    file_origin = os.path.basename(path_raw or 'Dream Source')
                    source_match = RE_SOURCE_HEADER_MATCH.search(fragment)
                    if source_match:
                        file_origin = os.path.basename(source_match.group(1).strip())
                        fragment = RE_SOURCE_HEADER_STRIP.sub("", fragment)
                    fragment = RE_LEADING_FRONTMATTER.sub("", fragment).strip()
                    reference_nodes.append((fragment, path_raw, file_origin))
                else:
                    reflection = RE_LEADING_FRONTMATTER.sub("", RE_KAIA_REFLECTION_HEADER.sub("", content_raw)).strip()
                    history_nodes.append((f"[INTERNAL REFLECTION (DREAM)]\n{reflection}", path_raw, None))
                continue

            if source_type == 'missing_document':
                reference_nodes.insert(0, (f"[DOCUMENT NOT FOUND: {path_raw}]\n{content_raw}", "", None))
                continue

            # Standard Logic for non-composite nodes
            is_log = source_type in ['logs', 'user_logs', 'user_profile'] or "user_logs" in path
            is_reflection = "interactions/" in path or "reflections/" in path
            is_persona = source_type == 'persona' or "kaia_persona" in path
            is_source_dream = "injected/" in path or "books/" in path
            
            # Decide if it's Lived Experience or Learned Knowledge
            if (is_log or is_persona or is_reflection) and not is_source_dream:
                type_label = "CONVERSATION HISTORY"
                if "kaia_dreams" in path: type_label = "INTERNAL REFLECTION (DREAM)"
                elif is_persona: type_label = "IDENTITY CORE"
                elif "user_profile" in path: type_label = "USER PROFILE SUMMARY"
                else:
                    # Add user name and date provenance
                    provenance = []
                    if user_name: provenance.append(user_name)
                    date_str = self._extract_date_from_path(path)
                    if date_str: provenance.append(date_str)
                    if provenance: type_label += f": {' | '.join(provenance)}"
                history_nodes.append((f"[{type_label}]\n{content_raw}", path_raw, None))
            elif source_type == 'snapshot' or "runtime/snapshots" in path:
                # A saved conversation (!snapshot): what was said, not something
                # she read.
                label = "CONVERSATION SNAPSHOT"
                date_str = self._extract_date_from_path(path)
                if date_str: label += f": {date_str}"
                history_nodes.append((f"[{label}]\n{content_raw}", path_raw, None))
            elif source_type == 'kaia_note' or "kaia_notes" in path:
                # Something she wrote down herself, not something she read.
                note = os.path.basename(path_raw or 'note')
                history_nodes.append((f"[YOUR OWN NOTE: {note}]\n{content_raw}", path_raw, None))
            elif is_news_node(metadata):
                news_nodes.append((f"{content_raw}", path_raw, None))
            else:
                # Learned Knowledge - Isolated Records (Books, Injected Dream Sources, etc)
                file_name = os.path.basename(path_raw or 'Library')
                source_label = file_name

                # Aethelgard is the game played on this server. Its lore and item
                # tables read like any other fiction, and an item from them
                # ("Elara's Token") was given to Motoko Kusanagi as hers.
                if "aethelgard" in path:
                    source_label += " (Aethelgard: the RPG game played on this Discord server, not a book or show)"

                if metadata.get("parts"):      # some of a long document: say which
                    source_label += f", part {metadata['part']} of {metadata['parts']}"
                reference_nodes.append((content_raw, path_raw, source_label))

        # Said, not silently left out: nothing below may claim a passage that is not here.
        sources, passages = set(), []

        # Construct final RAG text with structural grouping
        rag_str = ""
        rag_current = 0
        
        def _wrapped(text, source):
            """Tagged after it is cut to size: trimmed in its tags, a passage lost its
            opening one and with it the name of the file."""
            if source is None:
                return text
            source = source.replace('"', "'")
            text = RE_RECORD_TAG.sub(r"<\1 recorded_knowledge", text)
            return f"<recorded_knowledge source=\"{source}\">\n{text}\n</recorded_knowledge>"

        def _cut(text, room, talk):
            """Talk is cut at its older end; a document or a brief reads from its start.
            What says whose words these are ("[CONVERSATION HISTORY: ...]") stays."""
            label, _, rest = text.partition("\n") if talk and text.startswith("[") else ("", "", text)
            if not label.endswith("]"):
                return self.trim_to_tokens(text, room, from_start=not talk)
            return f"{label}\n{self.trim_to_tokens(rest, room - self._estimate_tokens(label))}"

        def _fit_nodes(nodes, budget_remaining, ending=False, talk=False):
            """Fit as many (text, path, source) as the token budget takes. `ending` keeps
            room for the last one: a document's conclusion was picked on purpose."""
            fitted, used = [], 0
            nodes = [n for n in nodes if n[0]]
            last = None
            if ending and len(nodes) > 1:
                cost = self._estimate_tokens(_wrapped(nodes[-1][0], nodes[-1][2]))
                if cost <= budget_remaining // 3:
                    last, nodes, budget_remaining = nodes[-1], nodes[:-1], budget_remaining - cost
            for text, path, source in nodes:
                wrapped = _wrapped(text, source)
                t_count = self._estimate_tokens(wrapped)
                if used + t_count > budget_remaining:
                    room = budget_remaining - used - (t_count - self._estimate_tokens(text))
                    if room <= 200:
                        break
                    text = _cut(text, room, talk)
                    wrapped = _wrapped(text, source)
                    used = budget_remaining
                else:
                    used += t_count
                fitted.append(wrapped)
                sources.add(path)
                passages.append((path, text))
                if used >= budget_remaining:
                    break
            if last is not None:
                fitted.append(_wrapped(last[0], last[2]))
                sources.add(last[1])
                passages.append((last[1], last[0]))
                used += cost
            return fitted, used
        
        sections = []
        
        if news_nodes:
            fitted, used = _fit_nodes(news_nodes, rag_budget - rag_current)
            if fitted:
                sections.append("[EXTERNAL NEWS]\n" + "\n---\n".join(fitted))
                rag_current += used
        
        if reference_nodes:
            fitted, used = _fit_nodes(reference_nodes, rag_budget - rag_current, ending=strategy == "SUMMARIZATION")
            if fitted:
                sections.append("[REFERENCE KNOWLEDGE]\n" + "\n---\n".join(fitted))
                rag_current += used
        
        if history_nodes:
            fitted, used = _fit_nodes(history_nodes, rag_budget - rag_current, talk=True)
            if fitted:
                sections.append("[OBSERVED INTERACTIONS]\n" + "\n---\n".join(fitted))
                rag_current += used
        
        if sections:
            rag_str = self._rag_header + "\n\n".join(sections)
            current_tokens += rag_current

        # 4. Append History (Pruned list to preserve role metadata)
        optimized_history = []
        if history:
            history_budget = max(effective_max_tokens - current_tokens - fixed_overhead, 0)
            hist_current = 0
            
            for turn in reversed(history):
                if not isinstance(turn, dict):
                    continue
                    
                t_count = self._estimate_tokens(turn.get('content', ''))
                if hist_current + t_count <= history_budget:
                    optimized_history.insert(0, turn.copy())
                    hist_current += t_count
                else:
                    break
            
            if optimized_history:
                log_debug(f"History optimized to {len(optimized_history)} turns within {history_budget} token budget.")
                
        return {
            'persona': persona,
            'rag': rag_str,
            'history': optimized_history,
            'sources': sources - {""},
            'passages': [(path, text) for path, text in passages if path],
        }
        
    def _estimate_tokens(self, text) -> int:
        """Estimate tokens with LRU caching.
        Handles both strings and legacy dict objects gracefully.
        """
        if isinstance(text, dict):
            text = text.get('content', '')
            
        text = str(text)
        if not text: return 0
        h = hash(text)
        if h in self._token_cache:
            # Move to end (LRU)
            self._token_cache.move_to_end(h)
            return self._token_cache[h]
            
        # By words; by length when there are few for it (a long link, a table, code).
        count = max(int(len(text.split()) * self.token_multiplier), len(text) // DENSE_CHARS_PER_TOKEN)
        
        self._token_cache[h] = count
        if len(self._token_cache) > self._max_cache_size:
            self._token_cache.popitem(last=False) # Evict oldest
        return count

    def _clip(self, line, tokens):
        """`line` cut to `tokens`, by words and by length."""
        if self._estimate_tokens(line) <= tokens:
            return line
        words = ' '.join(line.split()[:max(1, int(tokens / self.token_multiplier))])
        return words[:max(1, tokens * DENSE_CHARS_PER_TOKEN)]

    def trim_to_tokens(self, text, max_tokens, from_start=False):
        """`text` cut to `max_tokens`, its lines still in their order. Headings and rules
        are kept first, then lines from the end, or from the start of a document."""
        if not text: return ""
        if self._estimate_tokens(text) <= max_tokens: return text

        lines = text.split('\n')
        left, kept = max_tokens, {}

        def _take(order, budget):
            for i in order:
                cost = self._estimate_tokens(lines[i])
                if cost > budget:
                    if budget > 150 or not kept:
                        kept[i] = self._clip(lines[i], budget)
                        budget -= self._estimate_tokens(kept[i])
                    break
                kept[i] = lines[i]
                budget -= cost
            return budget

        marks = ('###', 'important:', 'core:', 'rule:')
        first = [i for i, l in enumerate(lines) if any(m in l.lower() for m in marks)]
        half = max_tokens // 2
        left -= half - _take(first, half)
        rest = [i for i in range(len(lines)) if i not in kept]
        _take(rest if from_start else reversed(rest), left)
        return '\n'.join(kept[i] for i in sorted(kept))

    @staticmethod
    def _extract_date_from_path(path: str) -> str:
        """A readable date from 'interactions_20260221.md' or its monthly archive.

        Matched on the basename: the parent directory is `<Name>_<discord id>`,
        and a 19-digit id contains any number of plausible-looking dates.
        """
        from datetime import datetime as _dt
        base = os.path.basename(path or "")

        match = RE_DATE_FROM_PATH.search(base)
        if match:
            try:
                d = _dt(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                # The year is carried only when it is not the current one. The
                # corpus is single-year today, so "Sep 12" is unambiguous and
                # stays terse — but the archive only grows, and come January a
                # log from this September would otherwise still read "Sep 12"
                # with nothing to separate it from the one a year later.
                if d.year == _dt.now().year:
                    return d.strftime("%b %d")
                return d.strftime("%b %d %Y")
            except ValueError:
                pass

        # A rolled-up month: name the month rather than nothing.
        match = RE_MONTH_FROM_PATH.search(base)
        if match:
            try:
                d = _dt(int(match.group(1)), int(match.group(2)), 1)
                return d.strftime("%b %Y")
            except ValueError:
                pass
        return ""

_TECH_WORDS = re.compile(
    r"\b(?:code|coding|implement\w*|architecture|errors?|bugs?|debug\w*|compil\w+|"
    r"terminal|logs?|script\w*|server\w*|kernel|config\w*|python|linux|gpu|vram)\b", re.IGNORECASE)


class PersonalizationEngine:
    """Learn user preferences and adapt responses."""
    _DEFAULT_TRAITS = {
        'technicality': 0.5,
    }

    def __init__(self, max_profiles=500):
        self.user_profiles = OrderedDict()  # LRU via move_to_end
        self.dirty_profiles = set() # user_id
        self.max_profiles = max_profiles
        self._profiles_lock = threading.Lock()
        # uid -> the profile on disk, or None. Set by PersistentStateManager: memory
        # holds the most recent people, the disk everybody.
        self.read_saved = None

    def _trim_locked(self):
        """Drop the least recently used beyond the limit; one not yet on disk is kept
        until it is, or what was learned of that person would be gone."""
        extra = len(self.user_profiles) - self.max_profiles
        if extra > 0:
            for uid in [u for u in self.user_profiles if u not in self.dirty_profiles][:extra]:
                del self.user_profiles[uid]

    async def get_user_traits(self, user_id):
        uid = str(user_id)
        with self._profiles_lock:
            if uid in self.user_profiles:
                self.user_profiles.move_to_end(uid)  # Touch for LRU
                return {**self._DEFAULT_TRAITS, **self.user_profiles[uid]}
        saved = await asyncio.to_thread(self.read_saved, uid) if self.read_saved else None
        if saved is None:
            return self._DEFAULT_TRAITS.copy()
        with self._profiles_lock:
            traits = self.user_profiles.setdefault(uid, saved)     # a turn may have put a newer one in
            self.user_profiles.move_to_end(uid)
            self._trim_locked()
            return {**self._DEFAULT_TRAITS, **traits}

    def adapt_prompt(self, system_prompt, traits):
        """Inject lightweight behavioral hints based on learned user traits."""
        hints = []
        if traits.get('technicality', 0.5) > 0.70:
            hints.append("Technical depth is welcome. Be precise.")
        # No length hint here: how long a reply should be is read from the turn in
        # one place (utils/core/turn_shape.py), and a second voice on it came back
        # as drift.
        if hints:
            system_prompt += "\n\n[USER PREFERENCE: " + " ".join(hints) + "]"
        return system_prompt

    async def learn_from_interaction(self, user_id, query, response):
        """Update user profile based on interaction characteristics."""
        canonical_id = str(user_id)
        traits = await self.get_user_traits(canonical_id)

        # Their own words only: a quoted post or a fetched page is not how
        # this person writes, and an article full of "system" and "code"
        # made small talk read as technical.
        from utils.core.sanitizer import user_authored_text
        query = user_authored_text(query)

        traits_changed = False

        # Technicality: technical words in the query. Whole words — as
        # substrings "how" hit "show" and "somehow", "logs" hit "blogs" and
        # "error" hit "terror", and the profile drifted technical on small talk.
        has_tech = bool(_TECH_WORDS.search(query))
        target_tech = 0.8 if has_tech else 0.4
        if abs(traits['technicality'] - target_tech) > 0.005:
            traits['technicality'] = 0.9 * traits['technicality'] + 0.1 * target_tech
            traits_changed = True
        
        if traits_changed:
            with self._profiles_lock:
                self.user_profiles[canonical_id] = traits
                self.user_profiles.move_to_end(canonical_id)  # LRU touch
                self.dirty_profiles.add(canonical_id)
                log_debug(f"Updated profile for {canonical_id}: T={traits['technicality']:.2f}")
                self._trim_locked()

class PersistentStateManager:
    """Save and load system state to survive restarts."""
    def __init__(self, state_dir="./memory/state"):
        self._writer_lock = threading.Lock()
        self.state_dir = state_dir
        self.profiles_dir = os.path.join(self.state_dir, "profiles")
        os.makedirs(self.profiles_dir, exist_ok=True)
        
    def _profile_path(self, user_id) -> str:
        safe_id = "".join(c for c in str(user_id) if c.isalnum() or c in ('-', '_'))
        return os.path.join(self.profiles_dir, f"{safe_id}.json")

    @staticmethod
    def _read_profile(path: str, defaults: dict):
        """A saved profile, or None for one that is missing or not a profile."""
        try:
            with open(path, 'r', encoding='utf-8') as f:
                profile = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(profile, dict):
            return None
        if any(type(profile.get(key, default)) not in (int, float)
               or not 0 <= profile.get(key, default) <= 1 for key, default in defaults.items()):
            return None
        return {**defaults, **profile}

    async def save_state_async(self, personalization):
        """Async wrapper for save_state."""
        await asyncio.to_thread(self.save_state, personalization)

    def save_state(self, personalization):
        """Write the user profiles that changed since the last save."""
        try:
            from utils.core.atomic_write import write_atomic

            # A chat can change the same profile or another while the disk is
            # busy. Acknowledge only the version actually written. Failed and
            # unattempted writes remain dirty for the next maintenance pass.
            saved_count = 0
            with self._writer_lock:
                with personalization._profiles_lock:
                    dirty = personalization.dirty_profiles
                    profiles = personalization.user_profiles
                    dirty.intersection_update(profiles)
                    pending = {uid: profiles[uid].copy() for uid in dirty}
                for user_id, profile in pending.items():
                    write_atomic(self._profile_path(user_id), json.dumps(profile))
                    with personalization._profiles_lock:
                        if profiles.get(user_id) == profile:
                            dirty.discard(user_id)
                        personalization._trim_locked()
                    saved_count += 1

            if saved_count:
                log_success(f"Cold state persisted. Saved {saved_count} profile(s).")
            else:
                log_debug("Cold state persisted. No profiles changed.")
        except Exception as e:
            log_error(f"Failed to save state: {e}")

    async def load_state_async(self, personalization):
        """Async wrapper for load_state."""
        return await asyncio.to_thread(self.load_state, personalization)

    def load_state(self, personalization):
        """Load the most recently saved profiles, as many as memory holds; the
        others are read when their person speaks. True if any were loaded."""
        try:
            defaults = personalization._DEFAULT_TRAITS
            personalization.read_saved = lambda uid: self._read_profile(self._profile_path(uid), defaults)
            with os.scandir(self.profiles_dir) as found:
                newest = sorted((e for e in found if e.name.endswith(".json")),
                                key=lambda e: e.stat().st_mtime, reverse=True)[:personalization.max_profiles]
            loaded_count = 0
            for entry in newest:
                user_id, profile = entry.name[:-5], self._read_profile(entry.path, defaults)
                if profile is None:
                    continue
                with personalization._profiles_lock:
                    # A turn can already have updated this user during startup.
                    if user_id not in personalization.user_profiles:
                        personalization.user_profiles[user_id] = profile
                        personalization.user_profiles.move_to_end(user_id, last=False)   # newest first: the oldest ends up in front
                        personalization._trim_locked()
                        loaded_count += 1
            
            if loaded_count > 0:
                log_success(f"Loaded {loaded_count} user profiles from persistent storage.")
                return True
        except Exception as e:
            log_error(f"Failed to load user profiles: {e}")
            
        return False


class ContextWeaver:
    """
    Constructs rich ContextCtx objects from raw bot state.
    Bridges the gap between raw message history and semantic context.
    """
    
    @staticmethod
    def weave(channel_memory: List[Dict[str, str]], active_entity_registry=None) -> ContextCtx:
        """
        Create a ContextCtx object from history.
        
        Args:
            channel_memory: List of dicts {'role': str, 'content': str}
            active_entity_registry: Optional reference to an entity tracking system
        """
        # Extract last turns (Limit to 5 for relevance)
        last_turns = []
        if channel_memory:
            # Get last 5 turns
            recent = list(channel_memory)[-5:]
            for msg in recent:
                if isinstance(msg, dict):
                    role = msg.get('role', 'unknown').capitalize()
                    content = msg.get('content', '')
                else:
                    role = 'System'
                    content = str(msg)
                    
                # Truncate for token efficiency in the Intent prompt
                snippet = (content[:150] + '...') if len(content) > 150 else content
                last_turns.append(f"{role}: {snippet}")
        
        # TODO: Implement active entity extraction from EntityRegistry when available
        active_entities = []

        return ContextCtx(
            last_turns=last_turns,
            active_entities=active_entities,
            user_role="user",
            system_state="active"
        )
