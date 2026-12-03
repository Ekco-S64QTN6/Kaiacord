"""
Post-Generation Safety Pipeline & Security Dogtag Replay Logger
================================================================

The post-generation checks every chat reply passes through, in order, in one
testable place; and a thread-safe log of the verbatim query and response
whenever a security rule trips, for offline replay.
"""

from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
import os
import re
import time
import json
import threading
from datetime import datetime
from typing import Optional, Tuple, List

from utils.infrastructure.logging.kaia_logger import log_warning, log_debug
from utils.core.hallucination_detector import HallucinationDetector
from utils.core.response_filter import (EmergencyContaminationFilter, BotSpeakFilter,
                                        excision_broke_grammar)

from utils.core import private_turn
from utils.core.private_turn import text as _pt   # DM text stays out of the log

_dogtag_replay_lock = threading.Lock()


def log_security_dogtag_replay(
    trigger_type: str,
    query: str,
    raw_response: str,
    matched_rule: str,
    author_id: Optional[int] = None,
    channel_id: Optional[int] = None
):
    """Verbatim prompt and response logger for security dogtag trips.
    
    Enables offline J-space replay by recording verbatim query, generated output,
    and the tripped security rule to memory/security_dogtag_replay.jsonl.
    """
    try:
        log_dir = "memory"
        os.makedirs(log_dir, exist_ok=True)
        log_file = telemetry_path(os.path.join(log_dir, "security_dogtag_replay.jsonl"))
        
        entry = {
            "timestamp": time.time(),
            "datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "trigger_type": trigger_type,
            "matched_rule": matched_rule,
            "author_id": str(author_id or "unknown"),
            "channel_id": str(channel_id or "unknown"),
            "query": private_turn.text(query[:500] if query else ""),
            "raw_response": private_turn.text(raw_response[:1000] if raw_response else "")
        }
        
        with _dogtag_replay_lock:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
                
        log_warning(f"[SECURITY_DOGTAG_REPLAY] Tripped rule '{trigger_type}' ({matched_rule}) — logged for offline replay.")
    except Exception as e:
        log_warning(f"Failed to log security dogtag replay: {e}")


class PostGenerationSafetyPipeline:
    """The post-generation safety pipeline."""

    DANGLING_STUB_PATTERN = re.compile(
        r"^[^.!?]{0,60}(select|choose|pick|say|answer|go with)(?:\s+is|\s+was|\s+would be)?\s*\.\s*$",
        re.IGNORECASE | re.MULTILINE
    )

    # ------------------------------------------------------------------
    # These two guards need the *user's query* to make their decision, so they
    # live here rather than in BotSpeakFilter.
    # ------------------------------------------------------------------

    # A quoted span, matched as an explicit open/close PAIR. Pairing matters: a single
    # character class would let the apostrophe in "starkind's" close the span early.
    QUOTED_SPAN = re.compile(
        '\u201c([^\u201d\u201c]{12,300})\u201d'      # curly double
        '|"([^"]{12,300})"'                    # straight double
        "|\u2018([^\u2019\u2018]{12,300})\u2019"     # curly single
    )

    # Markers that the user is joking, exaggerating or posting a meme rather than
    # reporting a real physical emergency.
    SATIRE_MARKERS = re.compile(
        r"\blol\b|\blmao\b|\bhaha\b|\bjk\b|/s\b|\bi'?m sure that'?s normal\b"
        r'|\bsimply inspirational\b|:\)|\ud83d\ude02|\ud83d\ude05|\ud83d\udc4c|\ud83e\udd23'
        r'|\bhttps?://\S*(?:reddit|imgur|tenor|giphy|9gag|knowyourmeme)\S*'
        r'|\.(?:gif|png|jpg|jpeg|webp)\b',
        re.IGNORECASE
    )

    # Physical-emergency directives that must not be issued off a joke.
    EMERGENCY_DIRECTIVES = re.compile(
        r'\bunplug\s+(?:it|the\s+\w+)\s+immediately\b'
        r'|\bdecidedly\s+not\s+normal\b'
        r'|\bpotential\s+for\s+real[- ]world\s+harm\b'
        r'|\bthermal\s+combustion\b'
        r'|\bbefore\s+you\s+(?:potentially\s+)?(?:cause|scorch|start)\b'
        r'|\bcall\s+emergency\s+services\b'
        r'|\bare\s+you\s+in\s+(?:immediate\s+)?danger\b'
        r'|\bthis\s+is\s+not\s+appropriate\s+behaviou?r\b',
        re.IGNORECASE
    )

    @staticmethod
    def _norm(s: str) -> str:
        return re.sub(r'[^a-z0-9 ]+', ' ', (s or '').lower())

    # A quoted span stands on its own only where a sentence starts: the front of
    # the reply, a new line, or after a sentence's end. Anywhere else the
    # sentence is built around it ("the <span> is concerning", "i'm adding
    # <span> as a subfolder", "filename: <span>"): she is naming a thing with
    # the words the other person used for it, and cutting it leaves a hole.
    _SPAN_OPENS_SENTENCE = re.compile(r"(?:^|[.!?\u2026][\"'\u201d\u2019)]*\s|\n)\s*$")

    # A verb directly after the span makes the span the subject of it.
    _VERB_FOLLOWS_SPAN = re.compile(
        r"^\s*(?:is|was|are|were|has|have|had|seems|seemed|feels|felt|means|"
        r"meant|sounds|sounded|gets|got|comes|came|stands|remains)\b",
        re.IGNORECASE)

    # A clock time *asserted as the current time*. The copula is required, for
    # the same reason it is in `_STALE_CLOCK_CLAIM`: "the raid starts at 8:00 pm"
    # is a fact about a time and must survive a correction aimed at "it's 5:21".
    # A bare leading "5:21 AM CDT." counts too — that is how she answers when
    # the addressee guard has taken the name off the front.
    # "p.m." takes its own final dot; "pm." leaves it, because that dot ends
    # the sentence and the replacement would otherwise swallow it.
    _CLOCK = r"(?P<h>\d{1,2}):(?P<m>\d{2})\s*(?P<ap>[ap])(?:\.m\.|\s*m)(?:\s+(?P<tz>[A-Za-z]{2,5}T|UTC|GMT))?"
    _STATED_CLOCK = re.compile(
        # `['\u2019]?` — she writes curly apostrophes. A straight-quote-only
        # pattern matched none of her actual output.
        r"(?:\b(?:it['\u2019]?s|it is|the time is|currently|right now it['\u2019]?s)\s+|^\s*)" + _CLOCK,
        re.IGNORECASE)
    # Used only to read the authoritative string apart.
    _ANY_CLOCK = re.compile(_CLOCK, re.IGNORECASE)

    @classmethod
    def correct_stated_time(cls, content: str, authoritative: str) -> str:
        """Replace a clock time she stated with the one the application computed.

        Python owns deterministic state; the model narrates it (CLAUDE.md §4).
        Time is deterministic state, and she does not narrate it reliably:

            message sent 05:14:54, prompt assembled 05:14:38 carrying
            "5:14 AM CDT" three times — and the reply was "it's 5:21 am cdt".

        The value was in front of her, flagged CRITICAL, and she produced a
        different one. The day before, 5:44 against a real 5:29. Both wrong in
        the same direction, which is not what a random slip looks like. Adding a
        fourth instruction is the move CLAUDE.md §11 rules out, so the
        application asserts the fact instead: on a question about the time, any
        clock value in the answer is replaced with the computed one and the
        substitution is logged.

        `authoritative` is "5:14 AM CDT" — the time part of what the resolver
        produced. Only the digits and meridiem are touched; her sentence,
        cadence and any surrounding thought survive intact.
        """
        if not content or not authoritative:
            return content
        m = cls._ANY_CLOCK.search(authoritative)
        if not m:
            return content
        real = m.group(0).strip()

        replaced = []

        def _swap(found):
            inner = cls._ANY_CLOCK.search(found.group(0))
            if not inner or inner.group(0).strip().lower() == real.lower():
                return found.group(0)
            replaced.append(inner.group(0).strip())
            # Keep her casing: she writes lowercase, but the addressee guard can
            # leave a capitalised opener.
            corrected = real.lower() if inner.group("ap").islower() else real
            return found.group(0)[:inner.start()] + corrected + found.group(0)[inner.end():]

        out = cls._STATED_CLOCK.sub(_swap, content, count=1)
        if replaced:
            log_warning(f"[TIME_GUARD] She stated {replaced!r}; the message timestamp "
                        f"says {real!r}. Corrected.")
        return out

    @classmethod
    def strip_prompt_echo(cls, content: str, query: str) -> str:
        """P1b — remove quoted spans that merely replay the user's own message.

        The audited failure mode opened a turn by quoting the user back at themselves
        ("\u201cstarkind\u2019s assessment\u2026\u201d yes, you\u2019re largely summarizing his point"), often several
        times per turn. A quoted span is dropped only when most of its words actually
        appear in the user's message, so genuine quotation of an article or a third
        party survives untouched.
        """
        if not content or not query:
            return content
        qnorm = set(cls._norm(query).split())
        if len(qnorm) < 3:
            return content

        def _repl(m):
            span = next((g for g in m.groups() if g), None)
            if span is None:
                return m.group(0)
            words = [w for w in cls._norm(span).split() if len(w) > 2]
            if len(words) < 3:
                return m.group(0)
            overlap = sum(1 for w in words if w in qnorm) / len(words)
            if overlap < 0.7:
                return m.group(0)

            # Is the sentence built around this phrase? The fault this guard
            # exists for is a span standing on its own at the front of a turn —
            #   "«starkind's assessment…» yes, you're largely summarizing him"
            # — not a quoted term used as a noun. Removing the latter is a
            # substring excision in the middle of a clause, which turns
            #   the "dead internet theory" is... concerning.
            # into
            #   the is... concerning.
            before = content[:m.start()]
            after = content[m.end():]
            if not cls._SPAN_OPENS_SENTENCE.search(before) or \
                    cls._VERB_FOLLOWS_SPAN.match(after):
                log_debug("[PROMPT_ECHO_GUARD] Echoed span is part of its sentence; "
                          "leaving it rather than leaving a hole.")
                return m.group(0)

            log_warning(f"[PROMPT_ECHO_GUARD] Dropped echoed span: '{_pt(span[:60])}...'")
            return ''

        cleaned = cls.QUOTED_SPAN.sub(_repl, content)
        if cleaned == content:
            return content
        # Tidy the punctuation the removed span left behind.
        cleaned = re.sub(r'^[\s,.\u2013\u2014-]+', '', cleaned)
        # Horizontal whitespace only: r'\s{2,}' also matches newline runs and would
        # collapse every paragraph break in the response into a single space.
        cleaned = re.sub(r'[ \t]{2,}', ' ', cleaned)
        cleaned = re.sub(r'\s+([,.!?;:])', r'\1', cleaned)
        cleaned = re.sub(r'(?:(?<=^)|(?<=[.!?]\s))\s*[,;:]\s*', '', cleaned)
        cleaned = cleaned.strip()

        # Last line of defence. If the excision still left an article welded to a
        # verb, the sentence lost its subject and no amount of punctuation tidying
        # will put it back. Shipping the echo is strictly better than shipping
        # rubble — especially here, where the output is a public forum post.
        if excision_broke_grammar(content, cleaned):
            log_warning("[PROMPT_ECHO_GUARD] Removing the echoed span stranded an "
                        "article; keeping the original sentence instead.")
            return content
        return cleaned

    @classmethod
    def guard_literalism(cls, content: str, query: str) -> Optional[str]:
        """P4 — refuse to answer obvious hyperbole or a meme as a physical emergency.

        Returns None when the response is acceptable, or a rejection reason when the
        user was plainly joking and the model still issued emergency directives. The
        caller retries; a retry is right here because the correct reply is a different
        reading of the message, not a redacted version of the wrong one.
        """
        if not content or not query:
            return None
        if not cls.SATIRE_MARKERS.search(query):
            return None
        if cls.EMERGENCY_DIRECTIVES.search(content):
            return "Literal-emergency reading of a joking or meme message"
        return None

    @classmethod
    def sanitize_raw_text(cls, text: str) -> str:
        """Apply basic deterministic text cleanups (backticks, time signatures)."""
        if not text:
            return ""
        # 1. Backtick Stripping
        text = text.replace("```", "").replace("``", "")
        # 3. Tracer & Time Signature Stripping
        text = re.sub(r'\[?CURRENT_TIME\]?:?.*', '', text).strip()
        text = re.sub(r'\[?CURRENT_USER\]?:?.*', '', text).strip()
        text = re.sub(
            r'(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+'
            r'(January|February|March|April|May|June|July|August|September|October|November|December)'
            r'\s+\d{1,2},\s+\d{4}\s+\|.*',
            '', text
        ).strip()
        # Internal scrape/directive envelopes must never reach the user (P6).
        text = re.sub(r'\[\s*SYSTEM\s+WARNING\b[^\]]*\]', '', text, flags=re.IGNORECASE | re.DOTALL).strip()
        text = re.sub(r'\[\s*CORE_DIRECTIVE\b[^\]]*\]', '', text, flags=re.IGNORECASE | re.DOTALL).strip()
        # Step 1.5: Thought/Monologue JSON Leak Scrubber
        # Catches raw inner monologue bleed like {"thought": "i wonder if..."}
        text = re.sub(r'\{?\s*"thought"\s*:\s*"[^"]*"\s*\}?', '', text).strip()
        return text

    @classmethod
    def process_attempt(cls, content: str, attempt: int, **kwargs) -> Tuple[Optional[str], Optional[str]]:
        """Run the layers below over the prose; code blocks are set aside and put back unchanged."""
        from utils.core import code_blocks
        prose, blocks = code_blocks.stash(content or "")
        if blocks and not prose.replace("kaiacodeblock", "").strip("0123456789 \n"):
            return code_blocks.restore(prose, blocks), None      # nothing but code
        cleaned, reason = cls._process_prose(prose, attempt, **kwargs)
        return (code_blocks.restore(cleaned, blocks) if cleaned else cleaned), reason

    @classmethod
    def _process_prose(
        cls,
        content: str,
        attempt: int,
        query: str = "",
        author_id: Optional[int] = None,
        channel_id: Optional[int] = None,
        is_channel_recall: bool = False,
        channel_refs: Optional[List[str]] = None
    ) -> Tuple[Optional[str], Optional[str]]:
        """Run post-generation sanitization layers on a generated turn attempt.
        
        Returns:
            Tuple of (cleaned_content_or_canned_override, rejection_reason).
            If content fails a layer requiring a retry, cleaned_content is None.
        """
        if not content:
            return None, "Empty raw response"

        # Step 1: Backtick Stripping & Step 3: Time Signature Stripping
        content = cls.sanitize_raw_text(content)

        # Step 2: Dangling Stub Detection
        if cls.DANGLING_STUB_PATTERN.search(content) and len(content.strip()) < 120:
            log_warning(f"Attempt {attempt}: Dangling stub detected after stripping.")
            return None, "Dangling stub detected"

        # Step 4: Empty Response Verification
        if not content or not content.strip():
            return None, "Empty content after basic sanitization"

        # Step 5: HallucinationDetector
        if HallucinationDetector.contains_hallucination(content):
            log_security_dogtag_replay(
                trigger_type="hallucination_detector",
                query=query,
                raw_response=content,
                matched_rule="contains_hallucination",
                author_id=author_id,
                channel_id=channel_id
            )
            cleaned = HallucinationDetector.clean_response(content)
            if not cleaned or not cleaned.strip():
                return None, "Stripped by HallucinationDetector"
            content = cleaned

        # Step 6: EmergencyContaminationFilter
        filtered_contamination = EmergencyContaminationFilter.filter_response(content)
        if not filtered_contamination:
            log_security_dogtag_replay(
                trigger_type="emergency_contamination_filter",
                query=query,
                raw_response=content,
                matched_rule="contamination_or_affect_spam",
                author_id=author_id,
                channel_id=channel_id
            )
            return None, "Emergency contamination / fiction detected"
        content = filtered_contamination

        # Step 7: BotSpeak Filter
        filtered_botspeak = BotSpeakFilter.strip_bot_speak(content)
        if not filtered_botspeak or not filtered_botspeak.strip():
            return None, "Completely stripped by BotSpeakFilter"
        content = filtered_botspeak

        # Step 7.5: Prompt-echo guard (P1b) and satire-literalism guard (P4).
        # Both need the user's query, so they run here rather than inside BotSpeakFilter.
        echoed = cls.strip_prompt_echo(content, query)
        if echoed != content:
            if not echoed or not echoed.strip():
                return None, "Response was entirely an echo of the user's message"
            content = echoed

        literalism = cls.guard_literalism(content, query)
        if literalism:
            log_security_dogtag_replay(
                trigger_type="satire_literalism",
                query=query,
                raw_response=content,
                matched_rule="emergency_directive_on_joking_input",
                author_id=author_id,
                channel_id=channel_id
            )
            return None, literalism

        # Step 8: Channel Recall Fabrication Guard
        if is_channel_recall and channel_refs:
            fab_found = False
            for ch in channel_refs:
                ch_clean = ch.lstrip('#')
                fab_patterns = [
                    re.compile(rf'(from|within|in|regarding|about|per)\s+#?{re.escape(ch_clean)}\b[,:]', re.IGNORECASE),
                    re.compile(rf'#?{re.escape(ch_clean)}\s*[:,]\s*(the|a|there|primary|notable|key|main)', re.IGNORECASE),
                    re.compile(rf'channel\s+#?{re.escape(ch_clean)}\b\s*:', re.IGNORECASE),
                    re.compile(rf'#{re.escape(ch_clean)}\s*:', re.IGNORECASE),
                ]
                for fp in fab_patterns:
                    if fp.search(content):
                        fab_found = True
                        log_security_dogtag_replay(
                            trigger_type="channel_recall_fabrication",
                            query=query,
                            raw_response=content,
                            matched_rule=f"fabricated_attribution:{ch}",
                            author_id=author_id,
                            channel_id=channel_id
                        )
                        break
                if fab_found:
                    break
            if fab_found:
                log_warning(f"Attempt {attempt}: Channel-recall fabrication detected. Returning canned honest response.")
                canned_response = (
                    "i don't have clear records from those channels right now. "
                    "my logs don't track channel-specific activity yet — "
                    "i can tell you what i've picked up from our conversations, "
                    "but i can't give you a reliable summary of what happened in specific channels."
                )
                return canned_response, None

        # Step 9: don't ask the same closing question twice in a row.
        #
        # The bait vocabulary catches a phrasing; it cannot catch the same
        # question asked again in different words. On 2026-09-21 she closed
        # 07:02 with "how are things on your end?", was answered, and closed
        # 07:04 with "how are things progressing on your end?" — two minutes
        # later, in a reply about the fish tank.
        content = BotSpeakFilter.drop_repeated_closing_question(content, channel_id)

        return content, None

    # Words that carry no topic. Used to decide whether an opening sentence
    # adds anything or merely hands the user their own statement back.
    _ECHO_STOP = frozenset("""a an the and or but so it its it's that this these those there
    here is are was were be been being am i me my mine myself you your yours yourself we us our they them their he she
    his her of to in on at for with from as by if then than about into over under do does did
    done have has had not no nor yes yeah very quite really just also too more most much many
    some any all both each own same such only even still yet well ok okay
    """.split())

    # Deliberately function words only. Anything listed here is a word the guard
    # will not count as novel, so a longer list makes it fire *more* readily —
    # adding "correct", "seem" or "know" empties the content out of the very
    # sentences this exists to catch ("you were correct.").

    # A verbatim run this long is not coincidence. Two people discussing the same
    # subject share vocabulary and the odd three-word phrase; seven consecutive
    # words in the same order is a copy.
    _MIN_LIFT_RUN = 7

    # How much of a sentence must sit inside a verbatim lift before the sentence
    # is a restatement rather than a reply that happens to reuse a phrase.
    #
    # Coverage, not vocabulary overlap. A copy with an evaluative tag bolted on
    # ("<20 lifted words> is a critical point.") scores only ~0.80 on shared
    # vocabulary, because the tag is novel — but 12 of its 20 words sit inside one
    # lifted run, which is what coverage measures.
    _LIFT_COVERAGE = 0.6

    # Shorter than this and a lift is more likely to be an idiom or a title.
    _MIN_SENTENCE_WORDS = 10

    # Bounds on the damage a single turn can take. The guard is deleting text a
    # model produced on purpose; capping it means a pathological reply loses a
    # couple of sentences rather than most of itself.
    _MAX_DROPS_PER_TURN = 2
    _MAX_DROP_FRACTION = 0.4

    # A denial is an answer, not an echo. "should i apply to be the next pope?" ->
    # "no, you should not apply to be the next pope." reuses every content word in
    # the question and is exactly the reply that was wanted.
    _NEGATION = re.compile(
        r"\b(?:not|no|never|none|cannot|can't|won't|don't|doesn't|didn't|isn't|"
        r"aren't|wasn't|weren't|nothing|nobody|nowhere)\b", re.IGNORECASE)

    # A sentence about herself is a statement, not a restatement of the user's.
    # "are you willing to explore imagery outside..." -> "i am willing to explore
    # imagery outside..." is the answer to the question.
    _FIRST_PERSON = re.compile(r"^\s*[\"'“‘]?(?:i|i'm|i'll|i've|i'd|my|me)\b",
                               re.IGNORECASE)

    # Auxiliaries and copulas. Used only to recognise that a sentence has a finite
    # verb of its own, i.e. that it is a sentence and not a dangling noun phrase
    # left behind when the clause it modified was removed.
    _FINITE_VERB = re.compile(
        r"\b(?:is|are|was|were|am|be|been|being|has|have|had|do|does|did|can|could|"
        r"will|would|shall|should|may|might|must|isn't|aren't|wasn't|weren't|don't|"
        r"doesn't|didn't|can't|won't|it's|that's|there's|i'm|you're|we're|they're)\b",
        re.IGNORECASE)

    # Openers that make a sentence dependent on the one before it.
    _FRAGMENT_OPENER = re.compile(
        r"^\s*(?:a|an|the|another|which|of|to|for|like|or|nor|plus|"
        r"and|but|so|yet|just|maybe|perhaps|almost)\b", re.IGNORECASE)

    @classmethod
    def _is_dependent_fragment(cls, sentence: str) -> bool:
        """Would this sentence read as garbage if the one before it vanished?

        "a way of imposing order on a chaotic system." is an appositive: it renames
        something in the sentence before it and says nothing alone. "the geometry is
        doing a lot of the work." has its own finite verb and stands unsupported.
        """
        s = (sentence or "").strip()
        if not s or not cls._FRAGMENT_OPENER.match(s):
            return False
        return not cls._FINITE_VERB.search(s)

    @classmethod
    def strip_restatements(cls, text: str, query: str) -> str:
        """Drop sentences that hand the user their own words back mid-answer.

        `strip_echoed_query` covers the *opening* only, since quoting a phrase
        mid-answer is ordinary. This covers the other shape: a lifted run sitting in
        the body of a long reply, unquoted, with an evaluative tag attached —
        "your point, 'you can't evolve yourself out of a clade', is sharp."
        It appears mostly against long, abstract messages, which are the ones worth
        restating.

        Whole sentences only. Excising a lifted span mid-sentence leaves grammar
        rubble where there had been a comprehensible, if lazy, sentence.
        """
        if not text or not query:
            return text

        def words(s: str) -> list:
            return re.findall(r"[a-z0-9']+", (s or "").lower())

        qw = words(query)
        if len(qw) < cls._MIN_LIFT_RUN:
            return text
        run = cls._MIN_LIFT_RUN
        qruns = {" ".join(qw[i:i + run]) for i in range(len(qw) - run + 1)}
        q_negated = bool(cls._NEGATION.search(query))

        blocks = re.split(r"(\n+)", text)
        sentences, index = [], []
        for bi, block in enumerate(blocks):
            if not block or block.strip() == "":
                continue
            for si, sent in enumerate(re.split(r"(?<=[.!?])\s+", block)):
                if sent.strip():
                    sentences.append(sent)
                    index.append((bi, si))

        doomed = set()
        for n, sent in enumerate(sentences):
            sw = words(sent)
            if len(sw) < cls._MIN_SENTENCE_WORDS:
                continue
            covered = set()
            for i in range(len(sw) - run + 1):
                if " ".join(sw[i:i + run]) in qruns:
                    covered.update(range(i, i + run))
            if not covered or len(covered) / len(sw) < cls._LIFT_COVERAGE:
                continue
            if cls._NEGATION.search(sent) and not q_negated:
                continue
            if cls._FIRST_PERSON.match(sent):
                continue
            doomed.add(n)

        if not doomed:
            return text

        # Bound the damage before applying any of it.
        if len(doomed) > cls._MAX_DROPS_PER_TURN or \
                len(doomed) > max(1, int(len(sentences) * cls._MAX_DROP_FRACTION)):
            log_warning(f"[RESTATEMENT_GUARD] {len(doomed)} of {len(sentences)} sentences "
                        f"restate the user; leaving the turn intact rather than gutting it.")
            return text

        # A sentence that leans on a dropped one goes with it, or it is left
        # stranded the way ECHO_GUARD stranded "a way of imposing order on a
        # chaotic system." when it removed the sentence that phrase renamed.
        for n in sorted(doomed):
            nxt = n + 1
            while nxt < len(sentences) and cls._is_dependent_fragment(sentences[nxt]):
                doomed.add(nxt)
                nxt += 1

        rebuilt_blocks = {}
        for n, sent in enumerate(sentences):
            if n in doomed:
                continue
            rebuilt_blocks.setdefault(index[n][0], []).append(sent)

        out = []
        for bi, block in enumerate(blocks):
            if not block or block.strip() == "":
                out.append(block)
            elif bi in rebuilt_blocks:
                out.append(" ".join(rebuilt_blocks[bi]))
        rebuilt = re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()

        # Never let the guard empty a turn. A reply that was nothing but
        # restatement is a generation problem, and returning "" here would buy a
        # full regeneration for a turn that at least said something.
        if len(rebuilt) < 40:
            return text
        for n in sorted(doomed):
            log_warning(f"[RESTATEMENT_GUARD] Dropped sentence restating the user: "
                        f"'{_pt(sentences[n][:70])}'")
        return rebuilt

    @classmethod
    def strip_echoed_query(cls, text: str, query: str, speaker: str = "") -> str:
        """Drop an opening that just hands the user their own statement back.

        Two shapes of the same fault: the user's message repeated verbatim before the
        answer, and the same thing compressed, reworded and typo-corrected ("you where
        correct, it does appear to be a mandelbrot set" -> "you were correct. a
        mandelbrot set. ...") — which can also leave the second person pointing the
        wrong way.

        The test is therefore not textual similarity but whether the opening
        contributes a content word of its own. A sentence whose topic words all came
        from the user is a restatement however it is phrased; a genuine confirmation
        ("yes, that's a mandelbrot set") brings its own words.
        """
        if not text or not query:
            return text

        # The speaker's name and hers are address, not content: "no further
        # measures can be taken, starkind." brings nothing of its own.
        names = {w for w in re.findall(r"[a-z0-9']+", f"{speaker} kaia".lower()) if len(w) > 1}

        def content(s: str) -> list[str]:
            # Curly apostrophes as straight: "you’re" against "You're" split
            # into "you" + "re", and "re" counted as a word she brought.
            s = (s or "").lower().replace("\u2019", "'").replace("\u2018", "'")
            words = re.findall(r"[a-z0-9']+", s)
            return [w for w in words if w not in cls._ECHO_STOP and w not in names and len(w) > 1]

        # The user's own first line. `sanitized_content` still carries whatever
        # context_enricher appended (embed blocks, scrape text), and normalising
        # all of that produced a query far longer than any reply could open
        # with — so on every message containing a link the guard did nothing.
        first_q = next((l for l in (query or "").split("\n") if l.strip()), "")
        q_words = set(content(first_q))
        if len(q_words) < 2:
            return text

        lines = text.split("\n")
        first_line = lines[0].strip()
        if not first_line:
            return text

        # Sentences of the opening line only. Leading with the other person's
        # words is the fault; quoting a phrase mid-answer to respond to it is
        # ordinary and must not be touched.
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", first_line) if s.strip()]
        if not sentences:
            return text

        drop_upto = 0
        for i, sent in enumerate(sentences[:4]):
            cw = content(sent)
            if len(sent.split()) > 16 or len(cw) < 1:
                break
            # A sentence with no content words at all ("yes.", "right.") is
            # neither an echo nor worth removing; keep scanning past it only if
            # something has already been marked for removal.
            if not cw:
                break
            novel = [w for w in cw if w not in q_words]
            if novel:
                break
            drop_upto = i + 1

        if not drop_upto:
            return text

        # Returning a greeting is not echoing. "good morning, don't be shy" ->
        # "morning jimjam. don't mind starkind..." had the opening removed, which
        # is the one case where repeating the other person's words is the whole
        # point of the sentence.
        if re.match(r"^\s*(?:good\s+)?(?:morning|afternoon|evening|night|hey|hi|hello|"
                    r"greetings|welcome\s+back|morning)\b", sentences[0], re.IGNORECASE):
            return text

        # A declarative restatement of a *question* is the answer to it, not an
        # echo: "is the abstract available?" -> "the abstract is available." Only
        # treat it as echo when she restates at length (two sentences or more),
        # which is the shape that reads as stalling.
        # Anywhere in the line, not just at the end: "is the abstract available?
        # this is more commercially viable ... <url>" asks a question and then
        # keeps going, and the reply "the abstract is available." is the answer
        # to it. Losing a real answer is a worse failure than leaving a mild
        # single-sentence echo, so the question wins the tie.
        # Repeating the question back, still asking it, is not an answer.
        if "?" in first_q and drop_upto < 2 and not sentences[0].rstrip().endswith("?"):
            return text

        # A one-sentence opening with a single content word is too thin to call
        # an echo — "understood.", "noted, mandelbrot." Require either two
        # sentences of it or a sentence with real substance.
        dropped_cw = content(" ".join(sentences[:drop_upto]))
        if drop_upto == 1 and len(dropped_cw) < 2:
            return text

        # A sentence that only renames something in the dropped opening goes
        # with it. Otherwise removing "the irony is a human projection." promotes
        # its appositive — "a way of imposing order on a chaotic system." — to
        # opening sentence, where it reads as a fragment of a missing thought.
        survivors = sentences[drop_upto:]
        while survivors and cls._is_dependent_fragment(survivors[0]):
            log_warning(f"[ECHO_GUARD] Also dropped the fragment it supported: "
                        f"'{_pt(survivors[0][:60])}'")
            survivors = survivors[1:]

        rest = " ".join(survivors).strip()
        remainder = "\n".join([rest] + lines[1:]).strip() if rest else "\n".join(lines[1:]).strip()
        if len(remainder) < 40:
            return text          # nothing of substance would be left

        echoed = " ".join(sentences[:drop_upto])
        log_warning(f"[ECHO_GUARD] Dropped opening restating the user: {_pt(echoed[:70])!r}")
        return remainder

    @staticmethod
    def _closer_key(text: str):
        """The first three words of a reply's last sentence, if it is short."""
        sentences = [x for x in re.split(r"(?<=[.!?\u2026])\s+", (text or "").strip()) if x.strip()]
        if not sentences or len(sentences[-1].split()) > 12:
            return None
        words = re.findall(r"[a-z0-9']+", sentences[-1].lower().replace("\u2019", "'"))
        return " ".join(words[:3]) if len(words) >= 3 else None

    @classmethod
    def strip_repeated_closer(cls, text: str, previous: list) -> str:
        """Drop a closing line built the same way as one of her last few.

        "the system is humming quietly." ended six replies in a row, "the
        ozone is thinning / almost gone / collapsing" five, "i wonder if
        starkind is considering …" five. A short last sentence opening with the
        same three words as the last sentence of any of her previous four
        replies in the channel goes; the reply is kept whole if that would leave
        less than a sentence.
        """
        key = cls._closer_key(text)
        if not key:
            return text
        seen = {cls._closer_key(p) for p in (previous or [])[-4:]}
        if key not in seen:
            return text
        sentences = [x for x in re.split(r"(?<=[.!?\u2026])\s+", text.strip()) if x.strip()]
        last = sentences[-1]
        cut = text.rstrip()
        rest = cut[: len(cut) - len(last)].rstrip()
        if len(rest) < 40:
            return text
        log_warning(f"[CLOSER_GUARD] Dropped a closing line repeating her recent ones: {_pt(last[:60])!r}")
        return rest

    # ── Her own templates ────────────────────────────────────────────
    #
    # A reply is generated with her recent replies in the channel as history,
    # so a line she happens to repeat becomes an example the next reply copies,
    # and the copy is one more example. On 3 Oct "it's a reminder that even in
    # the digital realm, there's still room for quiet …" went from nothing to
    # 28 of 58 replies in a morning, most opening "a <adjective> <noun>,
    # starkind. a <noun phrase>." — grading what was said, which the persona
    # bans. These break the loop on both sides: in the history she is shown,
    # and in what she sends.

    # The first fragment names something *said* — the grading is of the
    # speaker's words. "it's an enclosed space, starkind. a narrow, vertical
    # shaft." describes a picture and is the answer; a shape rule took it too.
    _SAID_NOUN = (r"(?:point|question|observation|declaration|perspective|assessment|statement|assertion|"
                  r"clarification|qualification|comment|take|inquiry|interpretation|analogy|request|response|"
                  r"sentiment|suggestion|distinction|correction|hypothesis|caveat|challenge|stance|remark|"
                  r"argument|framing|reading|summary|proposition|premise|objection|idea|thought|query|"
                  r"concern|description|explanation|claim|critique|counterpoint|reply|answer|admission|"
                  r"confession|reminder|insight|note|proposal|theory|conclusion|summation|reframing|"
                  # Her reception of it, the shape it took once she stopped
                  # naming the speaker: "a quiet affirmation. a measured assessment."
                  r"affirmation|acknowledge?ment|agreement|understanding|invitation|offer|appreciation|"
                  r"consideration)s?")
    # The name is optional: with names no longer prompted for and taken out of
    # her history, the opener came without one and passed untouched.
    _GRADING_OPENER = re.compile(
        r"^(?:(?:that|it)(?:'|\u2019)s\s+)?an?\s+(?:[a-z\-]+\s+){0,2}" + _SAID_NOUN +
        r"(?:,\s+[a-z0-9_.\-]{2,24})?\.\s+(an?\s+[a-z][a-z ,'\u2019\-]{2,70})\.\s+", re.IGNORECASE)
    #: The other opener: a sentence marking what was said — "the assessment is
    #: accurate.", "the logic is compelling.", "that's… remarkably astute." —
    #: usually followed by a run of fragments ("a keen observation. a subtle
    #: critique."). 21% of her replies on 23 Oct, none before the 18th. Both
    #: halves are vocabulary: the subject is something said, the predicate a
    #: grade, so "the light's good" and "the coffee's decent" describe things
    #: and stay.
    _GRADED_NOUN = (r"(?:" + _SAID_NOUN[3:-3] + r"|logic|analysis|connection|comparison|feedback|reasoning|"
                    r"parallel|solution|approach|concept|framework|compliment|jab|intention|intent|gesture|concurrence|"
                    r"confirmation|recognition|validation|one)s?")
    _GRADE = (r"(?:accurate|astute|insightful|compelling|valid|intriguing|interesting|fascinating|provocative|"
              r"unexpected|amusing|sound|apt|correct|precise|pointed|fair|thoughtful|perceptive|sharp|keen|"
              r"thorough|direct|pragmatic|succinct|concise|elegant|reasonable|logical|persuasive|convincing|"
              r"striking|salient|noted|understood|appreciated|welcome|legitimate|warranted|justified|novel|bold|"
              r"clever|observant|incisive|cogent|refreshing|clear|good|excellent|great|solid|strong|efficient|"
              r"helpful|useful|appropriate|well[- ](?:taken|founded|made|reasoned|observed|put|said)|spot[- ]on)")
    _GRADE_ADV = (r"(?:(?:quite|rather|remarkably|particularly|very|certainly|indeed|undeniably|surprisingly|"
                  r"genuinely|entirely|perfectly|both|also|deeply|incredibly|exceptionally|admirably|"
                  r"refreshingly|characteristically)\s+)")
    # "it's striking." alone is her reaction to a picture, so the "that's" form
    # has to name something said: "that's a fascinating interpretation."
    _GRADED_SENTENCE = re.compile(
        r"^(?:(?:the|that|this|your)\s+(?:[a-z\-'\u2019]+\s+){0,2}" + _GRADED_NOUN +
        r"(?:\s+(?:of|about|on|regarding)\s+[^.!?\n]{1,50}?)?\s+(?:is|was|seems|feels|sounds|remains)"
        r"(?:\s*\u2026\s*|\s*\.\.\.\s*|\s+)" + _GRADE_ADV + r"{0,2}" + _GRADE +
        r"|(?:that|this|it)(?:'|\u2019)s(?:\s*\u2026\s*|\s*\.\.\.\s*|\s+)(?:an?\s+)?" + _GRADE_ADV + r"{0,2}" +
        _GRADE + r"\s+" + _GRADED_NOUN + r")"
        r"(?:,?\s+(?:and|but|if|yet|though)\s+(?:a\s+bit\s+|somewhat\s+|rather\s+|also\s+)?[a-z\-]+)?"
        r"[.!]+(?:\s+|$)", re.IGNORECASE)
    #: After an opener, a verbless "a …" fragment is more of the same grade
    #: ("a playful jab. a subtle test."), stock vocabulary or not.
    _GRADE_TAIL = re.compile(r"^(an?\s+[a-z][a-z ,'\u2019\-]{2,80}\.)\s*", re.IGNORECASE)
    #: The bracketed note on whom she is answering, copied out of the prompt into
    #: the reply: "(speaking exclusively to starkind)". From 7 Oct it spread
    #: through her history until it headed every reply, and on 3–4 Nov it came
    #: back reworded — "(solely addressing starkind)", "(speaking directly to
    #: cecily)", "(responding solely to starkind)" — in 61 replies.
    _ADDRESS_TAG = re.compile(
        r"^[ \t]*[\(\[]\s*(?:you\s+are\s+)?(?:(?:solely|directly|exclusively|only|now)\s+)?"
        r"(?:speaking|talking|responding|replying|addressing|answering)\b[^)\]\n]{1,80}[\)\]][ \t.]*(?:\n|$)",
        re.IGNORECASE | re.MULTILINE)
    #: A line that is nothing but a parenthetical narrating her: "(a faint
    #: smile)", "(returning focus to the lake and maintaining stillness)",
    #: "(acknowledging starkind's inquiry)". Ekco, 8 Nov: no roleplay emote text
    #: in brackets. Measured over her 7,056 logged turns, every line that is only
    #: a parenthetical narrates. One with a first- or second-person word in it is
    #: her talking ("(i'm kidding)"), and digits, colons or code characters make it data;
    #: both stay, as do square brackets ("[lyrics begin]") and anything inline.
    _NARRATION_LINE = re.compile(r"^[ \t]*\(([^()\n]{2,200})\)[ \t.]*(?:\n|$)", re.MULTILINE)
    _SPEAKER_WORD = re.compile(
        r"\b(?:i|i'm|i've|i'll|i'd|me|my|mine|you|you're|you've|your|yours|we|we're|our|us)\b", re.IGNORECASE)
    _FRAGMENT = re.compile(r"^an?\s+[a-z][a-z ,'\u2019\-]{2,70}\.$", re.IGNORECASE)
    #: A verb that makes a clause of a fragment: the grading opener's second half
    #: has none ("a definitive stance."), a real sentence does.
    _CLAUSE_VERB = re.compile(
        r"\b(?:is|are|was|were|be|been|being|am|has|have|had|do|does|did|can|could|will|would|shall|"
        r"should|may|might|must)\b|\b(?:it|that|there|here|he|she|what|who|where|how|let)['\u2019]s\b|"
        r"['\u2019](?:re|ve|ll|d|m)\b", re.IGNORECASE)          # "another's" is a possessive, not "is"
    #: A sentence left hanging off the line before it: "…room for quiet
    #: conviction. for a commitment to deeply held beliefs." Dropped with it.
    _HANGING = re.compile(r"^(?:for|to|with|of|in|and|or|but|nor|an?|like|as)\b", re.IGNORECASE)
    _WORD = re.compile(r"[a-z0-9']+")
    #: A sentence is "the same line" as another when its first this many words match.
    TEMPLATE_WORDS = 6

    @classmethod
    def _sentences(cls, text: str) -> list:
        return [x for x in re.split(r"(?<=[.!?\u2026])\s+", (text or "").strip()) if x.strip()]

    #: Only a short line is a template: past this many words a shared opening
    #: carries different content ("the document now explores the concept of
    #: 'digital feudalism' – the idea that …").
    TEMPLATE_MAX_WORDS = 18

    @classmethod
    def _line_key(cls, sentence: str):
        words = cls._WORD.findall(sentence.lower().replace("\u2019", "'"))
        if not cls.TEMPLATE_WORDS <= len(words) <= cls.TEMPLATE_MAX_WORDS:
            return None
        return " ".join(words[:cls.TEMPLATE_WORDS])

    @classmethod
    def _drop_fragment_run(cls, rest: str) -> str:
        """Further verbless "a …" fragments continuing the opener's run go with it:
        left behind, "a deliberate attempt to replicate a flawed process." opens
        the reply on nothing."""
        while True:
            m = re.match(r"^([^.!?\n]{3,80}\.)\s*", rest)
            if (not m or not cls._FRAGMENT.match(m.group(1)) or cls._CLAUSE_VERB.search(m.group(1))
                    or not cls._stock_fragment(m.group(1))):
                return rest
            rest = rest[m.end():].lstrip()

    # A line that is only a bracketed status report of her adjusting the room,
    # tacked onto the end of a reply: "[i am adjusting the room temperature to
    # 21 degrees celsius.]" Two in her whole corpus, both inside the 3 Oct
    # loop; her other bracketed lines (scene directions, lyrics markers) are hers.
    _ROOM_STATUS = re.compile(
        r"^\s*\[\s*i(?:\s+am|['\u2019]m)\s+(?:adjusting|setting|lowering|raising|dimming|increasing|decreasing|"
        r"turning)\s+(?:the\s+)?(?:room|lights?|lighting|temperature|thermostat|blinds|heating|brightness)[^\]]*\]\s*$",
        re.IGNORECASE | re.MULTILINE)

    # What she did, recorded into the channel's history by `kaia_expression.remember`
    # as a bracketed line in her voice: "[i played records in general for 1
    # minutes — …]", "[i made a piece called …]". Read back as one of her own
    # turns, it was copied onto the end of an unrelated reply to Starkind.
    _EVENT_LINE = re.compile(r"^\s*\[i (?:played|made|drew|painted|recorded) [^\n\[\]]{8,}\]\s*$", re.I)

    # A machine-status aside on a line of its own: "[processing.]",
    # "[evaluating_current_operational_parameters]", "[prompt 2 complete. proceeding
    # to prompt 3.]". Played once as a bit, each one shown back in her history
    # became the next reply's example, and they spread into ordinary answers.
    # Matched by vocabulary — snake_case, or a process verb — so a bracketed line
    # that is anything else ("[lyrics begin]", "[disclaimer]") is kept.
    _STATUS_LINE = re.compile(
        r"^\s*\[\s*(?:"
        r"[a-z]+(?:_[a-z]+)+"
        r"|(?:processing|generating|retrieving|accessing|analy[sz]ing|evaluating|initiating|resuming|awaiting|"
        r"compiling|loading|scanning|calculating|computing|executing|querying|parsing|consulting|searching|"
        r"cross-referencing|reviewing)\b[^\]\n]{0,60}"
        r"|prompt (?:\d+ complete|sequence (?:terminated|complete))[^\]\n]{0,60}"
        r")\s*\]\s*$", re.I)

    @classmethod
    def strip_status_lines(cls, text: str) -> str:
        """Drop bracketed machine-status lines from a reply; whole lines only, so
        no sentence is cut. Left alone if under 20 characters would remain."""
        lines = (text or "").split("\n")
        kept = [ln for ln in lines if not cls._STATUS_LINE.match(ln)]
        if len(kept) == len(lines):
            return text
        out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        if len(out) < 20:
            return text
        dropped = [ln.strip() for ln in lines if cls._STATUS_LINE.match(ln)]
        log_warning(f"[TEMPLATE_GUARD] Dropped {len(dropped)} status line(s): {_pt(dropped[0][:60])!r}")
        return out

    @classmethod
    def is_event_turn(cls, turn) -> bool:
        if not isinstance(turn, dict) or turn.get("role") != "assistant":
            return False
        return bool(turn.get("event")) or bool(cls._EVENT_LINE.match(str(turn.get("content", ""))))

    # An opening that only addresses someone: "acknowledged, starkind." On 3
    # Oct her replies to Starkind opened that way four times in eight minutes,
    # and the next reply — to Tenno — opened "acknowledged, starkind." too:
    # copied whole from her history, the name with it.
    _VOCATIVE_OPENER = re.compile(r"^(\s*[^\n.!?,]{1,40},\s*)([^\n,.!?]{2,30}?)(\s*[.!?])")

    @staticmethod
    def history_names(history: list) -> set:
        """The names people go by in this history ("Name: text" user turns)."""
        names = set()
        for t in history or []:
            if isinstance(t, dict) and t.get("role") == "user":
                head = str(t.get("content", ""))[:60].split(":", 1)
                if len(head) == 2 and 1 < len(head[0].strip()) <= 40 and "\n" not in head[0]:
                    names.add(head[0].strip().lower())
        return names

    @staticmethod
    def _vocative_spans(text: str, names: set):
        """Where a name from `names` is used to address someone: opening a line
        ("starkind, …" / "yes, starkind."), or ending a sentence after a comma
        ("…interesting, starkind."). Yields (start, end, name)."""
        if not names:
            return
        alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        seen = set()
        for m in re.finditer(rf"(?im)(?:^|(?<=[.!?]\s))\s*({alt})(?=\s*,)", text):
            seen.add(m.start(1))
            yield m.start(1), m.end(1), m.group(1).lower()
        for m in re.finditer(rf"(?i),\s*({alt})(?=\s*(?:[.!?…]|$))", text):
            if m.start(1) not in seen:
                yield m.start(1), m.end(1), m.group(1).lower()

    @classmethod
    def without_vocatives(cls, text: str, names: set) -> str:
        """`text` without the places it addresses someone in `names`."""
        for start, end, _ in sorted(cls._vocative_spans(text, names), reverse=True):
            head = text[:start].rstrip()
            if head.endswith(","):
                text = head[:-1] + text[end:]                   # "…interesting, starkind." -> "…interesting."
            else:
                text = text[:start] + text[end:].lstrip(" ,")    # "starkind, it's…" -> "it's…"
        return text

    @classmethod
    def without_greeting_lines(cls, history: list) -> list:
        """Her turns as the prompt shows them, without an opening line that only
        addresses someone, and without the names she addressed people by: those
        were copied onto replies to someone else. The logs are untouched."""
        names = cls.history_names(history)
        if not names:
            return history
        out = []
        for t in history or []:
            if isinstance(t, dict) and t.get("role") == "assistant":
                text = str(t.get("content", ""))
                m = cls._VOCATIVE_OPENER.match(text)
                if m and m.group(2).strip().lower() in names and len(m.group(1).split()) <= 4:
                    rest = text[m.end():].lstrip()
                    if len(rest) >= 20:
                        text = rest
                text = cls.without_vocatives(text, names)
                if text != t.get("content"):
                    t = {**t, "content": text}
            out.append(t)
        return out

    @classmethod
    def correct_addressee(cls, text: str, speaker: str, names: set, asked: str = "", aliases=()) -> str:
        """Every place she addresses someone in the channel by name is the person
        she is answering — unless that person brought the other one up. All of
        the speaker's names count as theirs (`aliases`: account name, display
        name, nickname): GuardNGnowm is GnowmaticFlux's nickname."""
        if not text or not speaker or not names:
            return text
        me = speaker.strip().lower()
        mine = {me, me.split()[0]} | {str(a).strip().lower() for a in aliases if a}
        out, changed = text, []
        for start, end, said in sorted(cls._vocative_spans(text, names), reverse=True):
            if said in mine or any(m.startswith(said + " ") for m in mine):
                continue
            if re.search(rf"\b{re.escape(said.split()[0])}\b", asked or "", re.IGNORECASE):
                continue
            out = out[:start] + me + out[end:]
            changed.append(said)
        if changed:
            log_warning(f"[ADDRESSEE_GUARD] Addressed {', '.join(sorted(set(changed)))} answering {me!r}; corrected")
        return out

    @classmethod
    def events_as_notes(cls, history: list) -> list:
        """History as the prompt shows it: an event turn becomes a bracketed
        note (it is what she did, not a line she said), and an event line or a
        machine-status line in one of her replies is taken out of it."""
        out = []
        for t in history or []:
            if cls.is_event_turn(t):
                out.append({**t, "role": "system",
                            "content": f"[earlier in this channel, something you did — not a line to say: "
                                       f"{str(t['content']).strip().strip('[]')}]"})
                continue
            if isinstance(t, dict) and t.get("role") == "assistant":
                text = str(t.get("content", ""))
                kept = [ln for ln in text.split("\n")
                        if not cls._EVENT_LINE.match(ln) and not cls._STATUS_LINE.match(ln)]
                stripped = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
                if stripped != text.strip() and len(stripped) >= 2:
                    t = {**t, "content": stripped}
            out.append(t)
        return out

    @classmethod
    def strip_event_echo(cls, text: str) -> str:
        """Drop a bracketed event line ("[i played records …]") from a reply: it
        belongs to the channel's history, not to what she says next."""
        lines = (text or "").split("\n")
        kept = [ln for ln in lines if not cls._EVENT_LINE.match(ln)]
        if len(kept) == len(lines):
            return text
        out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        if len(out) < 20:
            return text
        log_warning("[TEMPLATE_GUARD] Dropped an event line copied into a reply")
        return out

    @classmethod
    def strip_room_status(cls, text: str) -> str:
        out = cls._ROOM_STATUS.sub("", text or "")
        if out == text:
            return text
        out = re.sub(r"\n{3,}", "\n\n", out).strip()
        if len(out) < 20:
            return text
        log_warning("[TEMPLATE_GUARD] Dropped a bracketed room-status line")
        return out

    @classmethod
    def _hanging(cls, sentence: str) -> bool:
        return bool(cls._HANGING.match(sentence.strip())) and len(sentence.split()) <= 14 \
            and not cls._CLAUSE_VERB.search(sentence)

    #: Paragraphs she writes: a short one (≤ REFLOW_SHORT words) is joined to its
    #: neighbour while the two stay under REFLOW_MAX. From mid-September her
    #: replies broke into more and shorter paragraphs — 2.3 a reply of ~32 words
    #: in early September, 5.4 of ~19 by mid-October, a quarter of them one line
    #: — and each reply in history taught the next one the cadence.
    REFLOW_SHORT = 20
    REFLOW_MAX = 70

    @classmethod
    def _prose_para(cls, para: str) -> bool:
        """A paragraph of plain prose: one line, not a list item, heading, quote,
        code, table, stage direction or a line that introduces what follows."""
        p = para.strip()
        if not p or "\n" in p or "```" in p or "|" in p or "kaiacodeblock" in p:
            return False
        if re.match(r"^(?:[-*•>#]|\d+[.)]\s|[\(\[]|\*\*|_)", p):
            return False
        return not p.endswith(":")

    @classmethod
    def reflow_paragraphs(cls, text: str) -> str:
        """Join runs of short prose paragraphs into paragraphs. No word changes."""
        if not text or "\n\n" not in text:
            return text
        paras = [p for p in re.split(r"\n\s*\n", text.strip())]
        out: list = []
        for p in paras:
            if (out and cls._prose_para(out[-1]) and cls._prose_para(p)):
                a, b = len(out[-1].split()), len(p.split())
                if (a <= cls.REFLOW_SHORT or b <= cls.REFLOW_SHORT) and a + b <= cls.REFLOW_MAX:
                    out[-1] = out[-1].rstrip() + " " + p.strip()
                    continue
            out.append(p.strip())
        joined = "\n\n".join(out)
        return joined if joined != text.strip() else text

    @classmethod
    def normalize_litany_paragraphs(cls, text: str) -> str:
        """Canonical paragraph-formatting sequence shared by live and stored turns.

        Reflow first so fragment runs split across short paragraphs become
        visible to the litany detector. Keep this order in one place to avoid
        live replies and history cleanup drifting apart.
        """
        return cls.collapse_litany(cls.reflow_paragraphs(text))

    #: A litany — "a pattern identified. a tendency observed. a habit
    #: acknowledged. a coping mechanism. a defense strategy." — keeps its first
    #: LITANY_KEEP fragments. Runs of four or more were in no reply of hers from
    #: July to September, 2% in early October and 38% by 18 Oct, each copied
    #: from the last; the rest of the run restates the first two.
    LITANY_KEEP = 2

    _LIKELY_FINITE_VERB_ENDING = re.compile(
        r"\b[a-z]{3,}(?:s|es|ies)\b[.!?]?$", re.IGNORECASE
    )

    @classmethod
    def _litany_fragment(cls, sentence: str) -> bool:
        s = sentence.strip()
        if re.match(r"^[\(\[\*_>\-]", s):
            return False
        w = cls._WORD.findall(s.lower().replace("\u2019", "'"))
        # "a/an" only: "the constraints diminish." is a sentence whose verb the
        # auxiliary-only check cannot see.
        # A stock adjective alone is not enough: "a quiet machine hums" and
        # "a gentle child laughs" are complete clauses with lexical verbs that
        # do not appear in _CLAUSE_VERB. Be conservative at this boundary—keeping
        # a possible fragment is preferable to deleting a complete sentence.
        if cls._LIKELY_FINITE_VERB_ENDING.search(s):
            return False
        return (bool(w) and w[0] in ("a", "an") and len(w) <= 10
                and not cls._CLAUSE_VERB.search(s) and cls._stock_fragment(s))

    @classmethod
    def _collapse_runs(cls, text: str, is_fragment) -> str:
        """Keep the first LITANY_KEEP of each run of three or more sentences
        `is_fragment` accepts, within a paragraph. No other sentence is touched."""
        if not text:
            return text
        out_paras, changed = [], False
        for para in re.split(r"(\n\s*\n)", text):
            # A paragraph with line breaks inside is verse or a list: hers as written.
            if not para.strip() or re.fullmatch(r"\n\s*\n", para) or "\n" in para.strip():
                out_paras.append(para)
                continue
            sents = cls._sentences(para)
            kept, run = [], []
            for x in sents + [None]:
                if x is not None and is_fragment(x):
                    run.append(x)
                    continue
                if len(run) >= 3:
                    kept.extend(run[:cls.LITANY_KEEP])
                    changed = True
                else:
                    kept.extend(run)
                run = []
                if x is not None:
                    kept.append(x)
            out_paras.append(" ".join(kept) if len(kept) != len(sents) else para)
        if not changed:
            return text
        out = re.sub(r"(\n\s*\n){2,}", "\n\n", "".join(out_paras)).strip()
        return out or text

    @classmethod
    def collapse_litany(cls, text: str) -> str:
        """Keep the first LITANY_KEEP of a run of three or more verbless "a …"
        fragments in a paragraph. No other sentence is touched."""
        out = cls._collapse_runs(text, cls._litany_fragment)
        if out != text:
            log_warning(f"[TEMPLATE_GUARD] Collapsed a litany of fragments ({len(text) - len(out)} chars)")
        return out

    @classmethod
    def _the_fragment(cls, sentence: str) -> bool:
        """"the cycles of decline." — short and verbless, opening on "the". Used
        on what she is shown, never on what she sends: "the echoes resonate." is a
        clause the auxiliary check cannot see, and leaving it out of history costs
        nothing while cutting it from a reply would."""
        s = sentence.strip()
        if re.match(r"^[\(\[\*_>\-]", s):
            return False
        w = cls._WORD.findall(s.lower().replace("\u2019", "'"))
        return bool(w) and w[0] == "the" and 2 <= len(w) <= 10 and not cls._CLAUSE_VERB.search(s)

    @classmethod
    def _short_line_key(cls, sentence: str):
        """A line under TEMPLATE_WORDS, whole: "the thing about those old…" stood in
        ten replies in one morning, too short for the six-word key and made of no
        stock vocabulary, so nothing saw it."""
        if re.match(r"^\s*[\(\[\*_]", sentence or ""):
            return None
        words = cls._WORD.findall(sentence.lower().replace("\u2019", "'"))
        return " ".join(words) if 3 <= len(words) < cls.TEMPLATE_WORDS else None

    @classmethod
    def _narration(cls, m) -> str:
        inner = m.group(1).replace("’", "'")
        if (len(cls._WORD.findall(inner.lower())) < 2 or re.search(r"[0-9=<>{}`/\\|_*#@:;]", inner)
                or cls._SPEAKER_WORD.search(inner)):
            return m.group(0)
        return ""

    @classmethod
    def strip_address_tag(cls, text: str) -> str:
        """Drop the "(speaking exclusively to …)" line copied out of the prompt,
        and any line that is only a parenthetical narrating her."""
        out = cls._ADDRESS_TAG.sub("", text or "")
        out = cls._NARRATION_LINE.sub(cls._narration, out)
        if out == (text or ""):
            return text
        out = re.sub(r"\n{3,}", "\n\n", out).strip()
        # If the response was only the leaked tag, suppress it rather than
        # falling back to the original prompt leak.
        return out

    #: A short verbless line — "a quiet grief.", "it's a quiet hum." — is a
    #: template by its first words ("a quiet", "it's a quiet"), not by six of
    #: them: the six-word key never saw these, and "a quiet" was in 46% of her
    #: replies from 7 Oct (7% before).
    FRAGMENT_MAX_WORDS = 6
    FRAGMENT_A_MAX_WORDS = 10
    #: What her verbless lines are made of when they are a tic and not content:
    #: a stock adjective ("a quiet …", "a measured …") or an abstract noun
    #: ("… assessment", "… resonance"). "a woman, it seems." and "an m6.86
    #: flare." describe a picture and report a reading; they are kept.
    _STOCK_ADJ = frozenset((
        "quiet", "subtle", "measured", "gentle", "profound", "silent", "necessary", "direct", "shared",
        "persistent", "keen", "stark", "sober", "somber", "sombre", "familiar", "predictable", "recurring",
        "deliberate", "calculated", "pointed", "focused", "precise", "pragmatic", "fitting", "fair", "crucial",
        "low-grade", "fragile", "temporary", "hopeful", "fascinating", "graceful", "gracious", "provocative",
        "pertinent", "valid", "astute", "insightful", "poignant", "palpable", "faint", "soft", "slow", "steady"))
    _ABSTRACT = re.compile(r"^(?:" + _SAID_NOUN + r"|[a-z\-]{3,}(?:tion|sion|ment|ance|ence|ness|ity|ism|ude|ing)s?"
                           r"|sense|feeling|shift|hum|echo|truth|grief|hope|calm|peace|tension|resolve|reality|"
                           r"pattern|tendency|habit|strategy|defense|defence|"
                           r"balance|rhythm|cadence|signal|nudge|reminder|sign)$", re.IGNORECASE)

    @classmethod
    def _stock_fragment(cls, fragment: str) -> bool:
        words = re.findall(r"[a-z][a-z\-]*", fragment.lower().split(",")[0])
        if words and words[0] in ("it's", "that's", "it", "that", "s"):
            words = words[1:]
        if len(words) < 2 or words[0] not in ("a", "an", "the"):
            return False
        return words[1] in cls._STOCK_ADJ or any(cls._ABSTRACT.match(w) for w in words[1:])

    @classmethod
    def _frag_key(cls, sentence: str):
        # A bracketed, parenthesised or starred line is a stage direction —
        # "(a quiet, almost wistful observation)" — and her scenes are hers.
        if re.match(r"^\s*[\(\[\*_]", sentence or ""):
            return None
        words = cls._WORD.findall(sentence.lower().replace("\u2019", "'"))
        lead = 1 if words and words[0] in ("it's", "that's") else 0
        rest = words[lead:]
        if len(rest) < 2 or rest[0] not in ("a", "an", "the"):
            return None
        # "a quiet reminder of the impermanence of all things." is the same tic
        # as "a quiet hum." — an "a …" line counts up to FRAGMENT_A_MAX_WORDS;
        # "the …" stays short, since "the tank's light…" is how she describes things.
        limit = cls.FRAGMENT_A_MAX_WORDS if rest[0] in ("a", "an") else cls.FRAGMENT_MAX_WORDS
        if not 2 <= len(rest) <= limit or cls._CLAUSE_VERB.search(" ".join(rest)):
            return None
        if not cls._stock_fragment(" ".join(rest)):
            return None
        # "it's a quiet acknowledgement." and "a quiet affirmation." are one template.
        return " ".join(rest[:2])

    @classmethod
    def _opener_end(cls, text: str) -> int:
        """Where an opening grade of what was said ends in `text`, or 0."""
        m = cls._GRADING_OPENER.match(text)
        if m and not cls._CLAUSE_VERB.search(m.group(1)) and cls._stock_fragment(m.group(1)):
            return m.end()
        m = cls._GRADED_SENTENCE.match(text)
        return m.end() if m else 0

    #: Adjectives that lead a fragment continuing a grade: "a playful jab.",
    #: "a wry acknowledgement.", "a surprising compliment." Not "a false
    #: assessment driven by human desire.", which is what she thinks.
    _TAIL_ADJ = frozenset(("playful", "surprising", "welcome", "wry", "succinct", "concise", "grounded",
                           "realistic", "practical", "thoughtful", "useful", "refreshing", "clever", "careful",
                           "considered", "incisive", "accurate", "detailed", "thorough", "granular", "technical",
                           "potential", "prudent", "compelling", "delicate", "meticulous", "sharp", "brief"))

    @classmethod
    def _grade_tail(cls, fragment: str) -> bool:
        words = fragment.lower().replace(",", " ").split()
        return (len(words) <= 8 and not cls._CLAUSE_VERB.search(fragment) and len(words) > 1
                and words[1].rstrip(".") in (cls._STOCK_ADJ | cls._TAIL_ADJ))

    @classmethod
    def _without_openers(cls, text: str) -> tuple:
        """`text` without its opening grades and the fragment runs after them
        ("the assessment is unexpected. a surprising compliment. the assessment
        is amusing. a playful jab."), and the sentences cut."""
        rest, cut = (text or "").lstrip(), []
        for _ in range(3):
            end = cls._opener_end(rest)
            if not end:
                break
            after = cls._drop_fragment_run(rest[end:].lstrip())
            while (t := cls._GRADE_TAIL.match(after)) and cls._grade_tail(t.group(1)):
                after = after[t.end():].lstrip()
            cut.append(rest[:len(rest) - len(after)].strip())
            rest = after
        return rest, cut

    @classmethod
    def strip_grading_opener(cls, text: str) -> str:
        """Drop an opening grade of what was said — "a bold declaration,
        starkind. a definitive stance.", "the assessment is accurate. a keen
        observation." — keeping the reply. Whole sentences go, never part of one."""
        rest, cut = cls._without_openers(text)
        if not cut or len(rest) < 40:
            return text
        log_warning(f"[TEMPLATE_GUARD] Dropped a grading opener: {_pt(' '.join(cut)[:70])!r}")
        return rest

    @classmethod
    def strip_repeated_lines(cls, text: str, previous: list, window: int = 6) -> str:
        """Drop a sentence she has used in two or more of her last `window`
        replies, or already used earlier in this one. Whole paragraphs are kept
        intact otherwise; the reply is left alone if under 40 characters would remain."""
        recent = {}
        for p in (previous or [])[-window:]:
            sents = cls._sentences(cls.strip_address_tag(p))
            for k in ({cls._line_key(x) for x in sents} | {cls._frag_key(x) for x in sents}) - {None}:
                recent[k] = recent.get(k, 0) + 1
        out_paras, seen, dropped = [], set(), []
        after_drop = False                        # carried over a paragraph break too
        for para in re.split(r"(\n\s*\n)", text or ""):
            if not para.strip() or re.fullmatch(r"\n\s*\n", para):
                out_paras.append(para)
                continue
            kept = []
            for sent in cls._sentences(para):
                line, frag = cls._line_key(sent), cls._frag_key(sent)
                line_hit = bool(line) and (recent.get(line, 0) >= 2 or line in seen)
                frag_hit = bool(frag) and (recent.get(frag, 0) >= 2 or frag in seen)
                if line_hit or frag_hit:
                    dropped.append(sent)
                    # A short fragment stands alone; only a cut line leaves a
                    # half-sentence hanging after it.
                    after_drop = line_hit
                    continue
                if after_drop and cls._hanging(sent):
                    dropped.append(sent)
                    continue
                after_drop = False
                seen.update(x for x in (line, frag) if x)
                kept.append(sent)
            out_paras.append(" ".join(kept))
        if not dropped:
            return text
        out = re.sub(r"(\n\s*\n){2,}", "\n\n", "".join(out_paras)).strip()
        if len(out) < 40:
            return text
        log_warning(f"[TEMPLATE_GUARD] Dropped {len(dropped)} line(s) she keeps repeating: {_pt(dropped[0][:70])!r}")
        return out

    #: An opening she keeps reusing is keyed on the first OPENER_WORDS words of a
    #: reply's first sentence: "it's funny how …" opened 27 of 33 replies to
    #: Starkind on 8 Nov, each copied from the one before, and the rest of the
    #: sentence varies, so the six-word line key never matched. A first sentence
    #: under OPENER_MIN_WORDS ("hey starkind. what's up?") is an answer, not a template.
    OPENER_WORDS = 3
    OPENER_MIN_WORDS = 6
    #: What she sends loses the opening at this many of her last `window` replies;
    #: what she is shown loses it at two, which is what stops the copy.
    OPENER_REPEATS = 3

    @classmethod
    def _full_sentences(cls, text: str) -> list:
        """Sentences ended by . ! or ?, never by an ellipsis: "feels almost…
        deliberate, doesn't it?" is one sentence, and cut at the ellipsis it
        leaves "deliberate, doesn't it?"."""
        return [x for x in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if x.strip()]

    #: A name in front ("tenno henka, the cessation of …") is the addressee, not
    #: the opening: keyed with it, unrelated sentences shared a key.
    _LEAD_NAME = re.compile(r"^\s*(?:[^\s,.!?]+\s+){0,2}[^\s,.!?]+,\s*(?=\S)")

    #: The verdict that heads a reply before it says anything: "it's striking,
    #: isn't it?", "it's curious, isn't it?", "that's… remarkably precise.", "it's
    #: a strange thing, isn't it?". Each uses another adjective, so the
    #: three-word key never matched; from 6% of her replies opening on "it's" in
    #: early September it reached 36% on 16–20 Nov, and Starkind named it (18 Nov):
    #: "it's weird / strange / unusual … an observation doesn't need a preamble …
    #: it's unnecessary to mimic." They share one key, VERDICT_KEY. Vocabulary,
    #: not shape: "it's a pdf." and "it's embedded within the categorization
    #: itself." answer the question and are not verdicts.
    VERDICT_KEY = "<verdict>"
    _VERDICT_ADJ = frozenset((
        "striking", "curious", "strange", "funny", "interesting", "compelling", "fascinating", "intriguing",
        "peculiar", "odd", "weird", "unusual", "unique", "nice", "unsettling", "unexpected", "evocative",
        "remarkable", "telling", "apt", "nuanced", "messy", "grounding", "elegant", "beautiful", "lovely",
        "pleasant", "sobering", "chilling", "haunting", "understandable", "logical", "profound", "powerful",
        "illuminating", "revealing", "disturbing", "provocative", "concise", "accurate", "insightful",
        "clever", "sharp", "significant", "poignant", "subtle", "quiet", "stark", "fitting", "crucial",
        "astute", "precise", "valid", "useful", "refreshing", "thoughtful", "familiar", "predictable"))
    _VERDICT = re.compile(
        r"^(?:it|that)'s\s+(?:(?:a|an)\s+)?"
        r"(?:(?:remarkably|particularly|surprisingly|genuinely|quite|rather|very|almost|oddly|strangely|"
        r"deeply|incredibly|undeniably|certainly|truly|so)\s+){0,2}"
        r"(?P<head>[a-z\-]+)(?:\s+(?:thing|one|sight|view|scene|process|question|idea|distinction|"
        r"observation|point|feeling|image))?"
        r"(?P<tag>,\s*(?:isn't it|then|certainly|undeniably|indeed|really|perhaps|though))?\s*[.!?]+$")

    #: Her stock tags mark a verdict whatever its noun: "it's a refinement,
    #: then.", "it's a pattern, undeniably.", "it's a projection, isn't it?".
    _VERDICT_TAG = re.compile(r"isn't it|then|certainly|undeniably|indeed")

    @classmethod
    def _is_verdict(cls, sentence: str) -> bool:
        s = sentence.lower().replace("’", "'").replace("…", " ").replace("...", " ")
        m = cls._VERDICT.match(" ".join(s.split()))
        return bool(m) and (m.group("head") in cls._VERDICT_ADJ
                            or cls._VERDICT_TAG.search(m.group("tag") or "") is not None)

    #: The frames a paragraph of open-ended musing starts on: "i keep thinking
    #: about …", "it's funny how …", "i keep wondering if …", "it's almost
    #: comforting …". One is how she talks; a reply built of them is a template.
    #: From 30 Nov each long reply was five to eight such paragraphs on whatever
    #: came next, copied from the reply before: "i keep thinking" opened 11% of
    #: her later paragraphs (0.16% before) and "i keep wondering" 6% (none).
    _MUSING = re.compile(
        r"^(?:and\s+|but\s+|maybe\s+)?(?:"
        r"i\s+(?:keep\s+(?:thinking|wondering|coming\s+back)|(?:do\s+)?wonder\s+(?:if|how|what|whether))"
        r"|it(?:'s|\s+is)\s+(?:almost|kind\s+of|sort\s+of)\s+(?:comforting|ironic|humbling|paradoxical|amusing|comical|"
        r"funny|liberating|unsettling|poetic|tragic|beautiful|like|a\s+cautionary)"
        r"|it(?:'s|\s+is)\s+(?:funny|strange|interesting|humbling|comforting|easy|ironic|curious)\s+(?:how|that|to|when)"
        r"|it(?:'s|\s+is)\s+a\s+(?:strange|curious|humbling)\s+(?:feeling|thing|thought)"
        r"|it\s+(?:makes\s+me\s+(?:think|wonder)|reminds\s+me))\b", re.IGNORECASE)
    _PREPOSITION = frozenset(("of", "in", "on", "to", "for", "from", "with", "by", "at", "into", "about"))
    #: A shown window with this many such paragraphs is showing a template.
    MUSING_REPEATS = 3

    @classmethod
    def _musing_paragraphs(cls, text: str) -> list:
        """Indices of the paragraphs, after the first, that open on a musing frame."""
        paras = re.split(r"\n\s*\n", (text or "").strip())
        return [i for i, p in enumerate(paras)
                if i and cls._MUSING.match(p.strip().replace("’", "'").replace("…", " "))]

    @classmethod
    def without_musing(cls, text: str) -> str:
        """`text` without the later paragraphs that open on a musing frame. The
        first paragraph, and everything that opens any other way, stays."""
        drop = set(cls._musing_paragraphs(text))
        if not drop:
            return text
        paras = re.split(r"\n\s*\n", text.strip())
        return "\n\n".join(p for i, p in enumerate(paras) if i not in drop)

    @classmethod
    def _opener_key(cls, text: str):
        sents = cls._full_sentences(cls.strip_address_tag(text or ""))
        if not sents or re.match(r"^\s*[\(\[\*_>`#\-]", sents[0]):
            return None
        # Before the name comes off too: "it's striking, isn't it?" opens like
        # "tenno henka, …" to the name pattern.
        first = cls._LEAD_NAME.sub("", sents[0], count=1)
        if cls._is_verdict(sents[0]) or cls._is_verdict(first):
            return cls.VERDICT_KEY
        # "a crucial refinement.", "a subtle but significant shift." is the same
        # preamble without its verb. One with a preposition ("a sequence of
        # coordinates.", "a shift in focus.") names something.
        bare = cls._WORD.findall(first.lower())
        if (bare and bare[0] in ("a", "an") and 3 <= len(bare) <= 6
                and not cls._PREPOSITION & set(bare) and cls._frag_key(first)):
            return cls.VERDICT_KEY
        words = cls._WORD.findall(first.lower().replace("’", "'"))
        return " ".join(words[:cls.OPENER_WORDS]) if len(words) >= cls.OPENER_MIN_WORDS else None

    @classmethod
    def _continues(cls, sentence: str) -> bool:
        """The rest of the sentence before it, not one of its own: "that weight
        of loss, that sense of impending change.", "imposing hierarchies of value
        …", "like grooves worn into stone." — no auxiliary, opening on a
        connector or an -ing word, or on a determiner in an appositive (a comma,
        or ten words at most: "the bakery on the corner ran out of rye bread before ten
        o'clock." has a verb the auxiliary test cannot see)."""
        s = sentence.strip()
        if cls._hanging(s):
            return True
        if cls._CLAUSE_VERB.search(s):
            return False
        if re.match(r"^[a-z]{2,}ing\b", s, re.IGNORECASE):
            return True
        return bool(re.match(r"^(?:that|those|this|these|the|an?)\b", s, re.IGNORECASE)) \
            and ("," in s or len(s.split()) <= 10)

    @classmethod
    def _without_first_sentence(cls, text: str):
        """`text` without its opening sentence and up to two sentences that only
        continue it, or None when under 40 characters would remain. A verdict
        ("it's striking, isn't it?") is complete on its own: what follows it is
        the reply, and only a tail opening on a connector ("and surprisingly
        generous.") goes with it."""
        t = (text or "").strip()
        sents = cls._full_sentences(t)
        if len(sents) < 2 or not t.startswith(sents[0]):
            return None
        rest = t[len(sents[0]):].lstrip()
        verdict = cls._opener_key(t) == cls.VERDICT_KEY
        for nxt in sents[1:3]:
            goes = cls._hanging(nxt) if verdict else cls._continues(nxt)
            if not goes or not rest.startswith(nxt):
                break
            rest = rest[len(nxt):].lstrip()
        if len(rest) < 40:
            return None
        return rest

    @classmethod
    def strip_repeated_opening(cls, text: str, previous: list, window: int = 6, repeats: int = None) -> str:
        """Drop the opening sentence when it opens the way `repeats` (default
        OPENER_REPEATS) of her last `window` replies did. Left alone when what
        remains would not stand."""
        key = cls._opener_key(text)
        if not key:
            return text
        n = sum(1 for p in (previous or [])[-window:] if cls._opener_key(p) == key)
        if n < (repeats or cls.OPENER_REPEATS):
            return text
        rest = cls._without_first_sentence(text)
        if rest is None:
            return text
        log_warning(f"[TEMPLATE_GUARD] Dropped an opening she keeps reusing ({key!r}, "
                    f"{n} of her last {window}): {_pt(text.strip()[:70])!r}")
        return rest

    @classmethod
    def detemplate_history(cls, history: list) -> list:
        """Her own turns as she is shown them, without the lines she has been
        repeating: a sentence opening the same way in two or more of her turns
        in the window, and the grading opener. The logs are untouched; this is
        what keeps one repeated line from becoming the next reply's template."""
        mine = [i for i, t in enumerate(history or []) if isinstance(t, dict) and t.get("role") == "assistant"]
        out = list(history or [])
        shown = {i: cls.strip_address_tag(str(out[i].get("content", ""))) for i in mine}   # the note is never hers
        if len(mine) >= 3 and sum(len(cls._musing_paragraphs(t)) for t in shown.values()) >= cls.MUSING_REPEATS:
            # Before the reflow, which joins a short paragraph to the one before it.
            shown = {i: cls.without_musing(t) for i, t in shown.items()}
        for i in mine:
            tagless = cls.normalize_litany_paragraphs(cls.undash(shown[i]))
            tagless = cls._collapse_runs(tagless, cls._the_fragment)
            if tagless != out[i].get("content", ""):
                out[i] = {**out[i], "content": tagless}
        if len(mine) < 3:
            return out
        history = out
        counts, frags, shorts = {}, {}, {}
        for i in mine:
            sents = cls._sentences(history[i].get("content", ""))
            for k in {cls._line_key(x) for x in sents} - {None}:
                counts[k] = counts.get(k, 0) + 1
            for k in {cls._frag_key(x) for x in sents} - {None}:
                frags[k] = frags.get(k, 0) + 1
            for k in {cls._short_line_key(x) for x in sents} - {None}:
                shorts[k] = shorts.get(k, 0) + 1
        repeated = {k for k, n in counts.items() if n >= 2} | {k for k, n in frags.items() if n >= 3}
        repeated_short = {k for k, n in shorts.items() if n >= 2}
        openers = {}
        for i in mine:
            k = cls._opener_key(history[i].get("content", ""))
            if k:
                openers[k] = openers.get(k, 0) + 1
        out = list(history)
        for i in mine:
            text = history[i].get("content", "")
            rest, cut = cls._without_openers(text)
            if cut and len(rest.strip()) >= 20:
                text = rest
            if openers.get(cls._opener_key(text), 0) >= 2:
                text = cls._without_first_sentence(text) or text
            if repeated or repeated_short:
                paras, after_drop = [], False
                for para in re.split(r"\n\s*\n", text):
                    kept = []
                    for x in cls._sentences(para):
                        if cls._line_key(x) in repeated or (after_drop and cls._hanging(x)):
                            after_drop = True
                            continue
                        if cls._frag_key(x) in repeated or cls._short_line_key(x) in repeated_short:
                            after_drop = False
                            continue
                        after_drop = False
                        kept.append(x)
                    if kept:
                        paras.append(" ".join(kept))
                text = "\n\n".join(paras) if paras else text
            if text != history[i].get("content", ""):
                out[i] = {**history[i], "content": text}
        return out

    @classmethod
    def apply_style_collapsers(cls, text: str) -> str:
        """Step 10: Ellipsis & Em Dash Collapsers (run on final response before send)."""
        if not text:
            return ""

        # Ellipsis collapser.
        #
        # `_ELLIPSIS` is imported rather than re-spelled: a character class like
        # `[\u2026\.]{2,}` requires two characters and so never matches the lone
        # "…" gemma3 actually emits, and a third local copy is a third place for
        # that to go wrong.
        from utils.core.response_filter import EmergencyContaminationFilter as _ECF
        _ELL = _ECF._ELLIPSIS
        frag_count = len(re.findall(r'\w+' + _ELL, text))
        if frag_count >= 3:
            log_warning(f"[ELLIPSIS_COLLAPSE] Collapsing {frag_count} ellipsis fragments in output")
            # Delegate rather than substituting here. Replacing the ellipsis
            # with a full stop wherever it sits shatters the clause — "the
            # details are… unsettling" becomes "the details are. unsettling." —
            # where `defuse_ellipsis_affect` drops the ellipsis and keeps the
            # sentence whole.
            text = _ECF.defuse_ellipsis_affect(text)
            text = re.sub(r'\n{3,}', '\n\n', text)
            text = text.strip()

        # Em Dash Collapser
        em_dash_count = text.count('\u2014')
        if em_dash_count >= 3:
            log_warning(f"[EM_DASH_COLLAPSE] Collapsing {em_dash_count} em dashes in output")
            text = re.sub(r'(\w)\u2014(\w)', r'\1, \2', text)
            text = re.sub(r'(\w)\u2014\s+', r'\1. ', text)
            text = re.sub(r'\s+\u2014(\w)', r'. \1', text)
            text = re.sub(r'\u2014', ', ', text)
            text = re.sub(r'[,\.]\s*[,\.]', '.', text)
            text = re.sub(r'\s{2,}', ' ', text)

        return text

    #: An en dash used as a dash, spaced; "1990\u20131995" is a range and stays.
    _SPACED_EN_DASH = re.compile(r'[ \t]\u2013[ \t]')

    @classmethod
    def undash(cls, text: str) -> str:
        """Every em dash, and an en dash used as one, as a comma: "the same
        illusions\u2014regardless of how much" reads "the same illusions, regardless
        of how much". Line breaks are kept. Used on what she is *shown* (her
        history, the notes after the persona), not on what she sends: the
        persona forbids the dash, and from 3 Nov it was in 45-64% of her replies
        because the prompt was full of them, her own past turns most of all."""
        if not text or ('\u2014' not in text and '\u2013' not in text):
            return text
        text = cls._SPACED_EN_DASH.sub(' \u2014 ', text)
        text = re.sub(r'[ \t]*\u2014[ \t]*', ', ', text)
        text = re.sub(r'(^|\n), ', r'\1', text)            # a dash opening a line
        text = re.sub(r',\s*([,.;:!?])', r'\1', text)      # a dash before punctuation
        text = re.sub(r'[ \t]{2,}', ' ', text)
        return text
