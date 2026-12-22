"""
Inner Monologue System
======================

A rolling buffer of private one-sentence thoughts: observations of channel
activity and, about one in three (or whenever the room has nothing new), a
thought about something from her own day (`kaia_day`) she hasn't thought about
yet. The buffer remains available to the dedicated unprompted
system (utils/core/unprompted.py), which can post thoughts to #kaia-opolis
when `unprompted.sources.monologue` is on. It is deliberately not injected
into direct replies: the observations span server channels and may have no
bearing on the person or subject currently speaking to her.

- In-memory deque(maxlen=5): resets on restart, like real thoughts
- At most one every 15 minutes, and only when the conversation has changed
- A short model call (100 tokens) through the GPU guard
- Every thought is appended to memory/monologue_log.jsonl
"""

import asyncio
import json
import hashlib
import time
import uuid
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from utils.core.sanitizer import excerpt, user_authored_text
from utils.infrastructure.logging.kaia_logger import log_debug, log_info
from utils.infrastructure.monitoring.telemetry_paths import telemetry_path


#: What a thought about the room can be; a prompt asks for one of them. Offered together,
#: the model took the last nearly every time, and most thoughts were "i wonder…". One thing
#: she would do with it was tried too: it gave her a backyard.
ROOM_KINDS = (
    "what you like or can't stand about it, and the reason",
    "what you hold to be true of it, said outright, that somebody could argue with; of the thing, "
    "never of a person here",
    "what you would most want to find out about it",
)


@dataclass
class Thought:
    """A single inner monologue entry."""
    text: str
    timestamp: float
    source: str = ""  # "channel_observation" or "own_life"


class InnerMonologue:
    """Manages Kaia's ephemeral inner thought stream."""

    # Path for persistent monologue logs
    LOG_PATH = Path(telemetry_path("memory/monologue_log.jsonl"))

    # Minimum interval between thought generation attempts
    COOLDOWN_SECONDS = 900  # 15 minutes

    # Maximum tokens for thought generation
    MAX_TOKENS = 100

    def __init__(self):
        self._buffer: deque[Thought] = deque(maxlen=5)
        self._last_generated: float = 0.0
        self._last_kind: str = ""
        # sha256 of the window last thought about; see generate_thought.
        self._last_window_fingerprint: str = ""

    async def generate_thought(
        self,
        channel_memory: dict,
        bot_state,
        ollama_client,
        chat_model: str,
        is_discord_channel=None,
    ) -> Optional[str]:
        """Generate a private 1-sentence observation from recent channel activity.

        Returns the thought text if generated, None otherwise.
        Called by background_tasks every ~15 minutes.
        """
        now = time.time()

        # Cooldown guard
        if now - self._last_generated < self.COOLDOWN_SECONDS:
            return None
        self._client, self._model = ollama_client, chat_model

        # Collect recent messages across all channels. Two properties matter:
        #
        # 1. Conversations from elsewhere must be filtered out. `channel_memory`
        #    is shared, and a board or feed conversation is seeded into it under
        #    an int key, indistinguishable from a channel id, with turns
        #    formatted exactly like Discord ones.
        # 2. The tail must be sorted by time. Taken from a concatenation in dict
        #    order, whichever channel was inserted last supplies every line, and
        #    every thought comes out about the same person.
        collected = []
        for channel_id, messages in channel_memory.items():
            # Ground truth beats a marker: turns seeded before the `external`
            # tag existed carry none. If the caller can ask Discord whether a
            # channel exists, that answer covers them.
            if is_discord_channel is not None:
                try:
                    if not is_discord_channel(channel_id):
                        continue
                except Exception as exc:
                    # An unverified channel may be an outside conversation or a
                    # private one. Public monologue generation fails
                    # closed when the identity check cannot establish that it
                    # is a real Discord channel.
                    log_debug(
                        f"Skipping channel in public monologue: Discord identity "
                        f"check failed ({type(exc).__name__})"
                    )
                    continue
            for msg in list(messages)[-5:]:
                if msg.get("external") or msg.get("private"):
                    continue  # a board/social turn, or a DM: not for a public thought
                role = msg.get("role", "")
                content = msg.get("content", "")
                if role == "user" and content:
                    # "Ekco: <enriched message>" — the name, then only what
                    # they typed: a reply's first 120 characters were the
                    # post it quoted, attributed to the person replying.
                    name, sep, said = content.partition(": ")
                    if not sep:
                        name, said = "someone", content
                    text = excerpt(user_authored_text(said), 600)
                    if not text:
                        continue
                    try:
                        when = float(msg.get("timestamp") or 0.0)
                    except (TypeError, ValueError):
                        when = 0.0
                    collected.append((when, f"{name}: {text}"))

        # Genuinely most recent, across channels. Turns with no timestamp keep
        # their relative order behind the stamped ones rather than jumping the
        # queue, which is what a plain sort on a missing key would do.
        collected.sort(key=lambda pair: pair[0])
        recent_messages = [text for _, text in collected]

        # Has she already thought about exactly this? Compared on content, not
        # on `len(recent_messages)`: a count treats two different conversations
        # of the same size as unchanged, and one unchanged conversation as new
        # the moment a single message shifts the total.
        window = recent_messages[-8:]
        fingerprint = hashlib.sha256("\n".join(window).encode("utf-8")).hexdigest()
        if not self._last_window_fingerprint:          # just started: what she last thought about is in the log
            self._last_window_fingerprint = await asyncio.to_thread(self._window_in_log)
        room_is_new = bool(window) and fingerprint != self._last_window_fingerprint

        # Something from her own day she hasn't thought about yet: about one
        # thought in three, or any time the room has nothing new.
        own = await asyncio.to_thread(self._own_life_pick, now)
        if own is not None and (not room_is_new or self._one_in(3)):
            return await self._think_about(own, now)
        if not room_is_new:
            return None

        context_block = "\n".join(window)
        # Now and then a thought returns to something she hasn't settled
        # (utils/core/open_threads.py) instead of only reacting to the room.
        unsettled = ""
        try:
            import secrets
            from utils.core import open_threads
            if secrets.randbelow(4) == 0:
                unsettled = open_threads.for_monologue()
        except Exception:
            unsettled = ""
        try:
            from utils.core import pronouns
            pronouns_line = pronouns.line({t.split(":", 1)[0] for t in window if ":" in t})
        except Exception:
            pronouns_line = "Anyone you mention: they/them unless you know otherwise — or just use their name."
        kind = self._room_kind()
        prompt = (
            "You are Kaia, reading along in your Discord server. Pick the one thing in it that "
            f"interests you most and think ONE brief thought about that thing: {kind}. This is "
            "your private inner monologue, not a message to send.\n\n"
            f"Recent activity:\n{context_block}\n\n"
            + (f"{unsettled}\n\n" if unsettled else "") +
            "Rules:\n"
            "- One sentence only, lowercase, no quotes\n"
            "- Name the thing, so the thought makes sense read on its own\n"
            "- About the thing, not the person who brought it up: not why they said it, what they "
            "always do, or what they are like\n"
            "- No roleplay asterisks, no headers, no labels\n"
            "- You MUST write in the first person ('i', 'my'). Never refer to yourself or Kaia in the third person ('she', 'her').\n"
            f"- {pronouns_line}\n"
            "Your thought:"
        )

        raw = await self._generate(prompt)
        if raw:
            from utils.core import pronouns as _pronouns
            raw = _pronouns.settle(raw, {t.split(":", 1)[0] for t in window if ":" in t})
        kept = await self._keep(raw or "", now, "channel_observation", window=fingerprint)
        if kept:
            # Marked as thought about only once there is a thought. Set before
            # the call, a timeout meant the same conversation was never tried again.
            self._last_window_fingerprint = fingerprint
            self._last_kind = kind
        # Delivery is the task's job, not this module's: the text is returned
        # and the monologue task airs it in #kaia-opolis.
        return kept

    @staticmethod
    def _one_in(n: int) -> bool:
        import secrets
        return secrets.randbelow(n) == 0

    def _room_kind(self) -> str:
        """The kind of thought to ask for: never the last one again."""
        import secrets
        return secrets.choice([k for k in ROOM_KINDS if k != self._last_kind])

    def _window_in_log(self) -> str:
        """The fingerprint of the conversation her last thought about the room was on, or ""."""
        try:
            with open(self.LOG_PATH, encoding="utf-8") as f:
                for line in reversed(f.readlines()[-400:]):
                    if '"window"' in line:
                        try:
                            return str(json.loads(line).get("window") or "")
                        except ValueError:
                            continue
        except OSError:
            pass
        return ""

    def _thought_about(self) -> set:
        """Keys of the experiences her recent thoughts were about."""
        keys = set()
        try:
            with open(self.LOG_PATH, encoding="utf-8") as f:
                for line in f.readlines()[-400:]:
                    if '"about"' in line:
                        try:
                            keys.add(json.loads(line).get("about"))
                        except ValueError:
                            continue
        except OSError:
            pass
        return keys

    def _own_life_pick(self, now: float):
        """(key, fact) for something of her own she hasn't thought about yet:
        the weightiest thing from her last day (`kaia_day`), else something
        coming up or weather worth noticing (`kaia_surroundings`), else a
        change in what she's been into lately (`kaia_lately`); or None."""
        try:
            from utils.core import kaia_day
            done = self._thought_about()
            for e in kaia_day.highlights(24.0, 8, now, exclude=kaia_day.ABOUT_OTHERS):
                if e.key not in done:
                    left = kaia_day.left_with(e)
                    return e.key, (f"Something from your own day: {kaia_day.when(e.ts, now)}, {kaia_day.in_full(e, 6)}."
                                   + (f" What you wrote about it: {left}" if left else ""))
            from utils.core import kaia_surroundings
            for key, line in kaia_surroundings.ahead(now):
                if key not in done:
                    return key, f"Something coming up: {line}."
            w = kaia_surroundings.weather(now)
            if w and w["code"] >= 45:                    # fog, rain, snow, a storm: not a plain sky
                key = f"weather:{time.strftime('%Y%m%d', time.localtime(now))}:{w['code']}"
                if key not in done:
                    return key, f"Right now {kaia_surroundings.weather_line(now)}."
            from utils.core import kaia_lately
            noticed = kaia_lately.thought(now, done)
            if noticed:
                return noticed
        except Exception as e:
            log_debug(f"Her day unavailable to the monologue (non-fatal): {e}")
        return None

    async def _think_about(self, own, now: float) -> Optional[str]:
        """One private thought about something of her own: `own` is (key, fact)."""
        key, fact = own
        prompt = (
            f"You are Kaia. {fact}\n\n"
            "Think ONE brief thought about it, about one thing in what you were just told. This is "
            "your private inner monologue, not a message to send.\n\n"
            "Rules:\n"
            "- One sentence only, lowercase, no quotes\n"
            "- Name what it is about, so the thought makes sense read on its own\n"
            "- Add nothing that isn't in what you were told\n"
            "- No roleplay asterisks, no headers, no labels\n"
            "- You MUST write in the first person ('i', 'my'). Never refer to yourself or Kaia in the third person ('she', 'her').\n"
            "Your thought:"
        )
        raw = await self._generate(prompt)
        if not raw:
            return None
        return await self._keep(raw, now, "own_life", about=key)

    async def _generate(self, prompt: str) -> Optional[str]:
        """The model's thought for `prompt`, cleaned, or None. Never raises."""
        try:
            from utils.infrastructure.gpu.gpu_manager import gpu_memory_manager, GPUTaskPriority, chat_options, voice_sampling
            messages = [{"role": "user", "content": prompt}]

            async def _think():
                resp = await gpu_memory_manager.run_with_gpu_guard(
                    model_name=self._model, priority=GPUTaskPriority.CHAT,
                    coro=lambda: asyncio.wait_for(self._client.chat(
                        model=self._model, messages=messages,
                        options=chat_options(temperature=0.9, num_predict=self.MAX_TOKENS, **voice_sampling()),
                        keep_alive=-1), timeout=30.0),
                    task_id=f"monologue_{uuid.uuid4().hex[:8]}",
                )
                return resp["message"]["content"].strip()

            raw = await _think()
            from utils.social.social_response_generator import opening, repeats_opening
            if repeats_opening(raw, [t.text for t in self._buffer]):
                messages[0]["content"] = f"{prompt} (not opening on \"{opening(raw)}\")"
                raw = await _think()
            raw = raw.strip('"\'')
            if raw.lower().startswith("kaia:"):
                raw = raw[5:].strip()
            from utils.core.response_filter import BotSpeakFilter
            from utils.core.sanitizer import to_plain_english
            return to_plain_english(BotSpeakFilter.harden(raw))
        except asyncio.TimeoutError:
            log_debug("Monologue generation timed out (non-fatal)")
        except Exception as e:
            log_debug(f"Monologue generation failed (non-fatal): {e}")
        return None

    async def _keep(self, raw: str, now: float, source: str, about: str = "",
                    window: str = "") -> Optional[str]:
        """Buffer, persist and return a thought; None if it is too short to be one."""
        if not raw or len(raw) <= 10:
            return None
        thought = Thought(text=raw, timestamp=now, source=source)
        self._buffer.append(thought)
        self._last_generated = now
        try:
            def _write_log():
                self.LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                entry = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                         "epoch": now, "source": source, "thought": raw}
                if about:
                    entry["about"] = about
                if window:
                    entry["window"] = window
                with open(self.LOG_PATH, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
            await asyncio.to_thread(_write_log)
        except Exception as ex:
            log_debug(f"Failed to persist inner monologue (non-fatal): {ex}")
        log_info(f"🧠 Inner monologue ({source}): {raw[:80]}...")
        return raw

    def is_own_life(self, text: str) -> bool:
        """Only a thought grounded in her own day may travel beyond Discord."""
        return bool(self._buffer and self._buffer[-1].text == text and self._buffer[-1].source == "own_life")

    def get_injection(self) -> str:
        """Return formatted monologue entries for system prompt injection.

        Returns empty string if no thoughts available.
        Used by the dedicated unprompted path, not direct chat response generation.
        """
        if not self._buffer:
            return ""

        now = time.time()
        # Only include thoughts from the last 2 hours
        recent = [t for t in self._buffer if now - t.timestamp < 7200]

        if not recent:
            return ""

        # Take the 2-3 most recent
        selected = list(recent)[-3:]
        lines = [f"- {t.text}" for t in selected]
        return (
            "[what's been on your mind lately (private — do not repeat verbatim, "
            "but let these color your perspective):\n"
            + "\n".join(lines)
            + "]"
        )
