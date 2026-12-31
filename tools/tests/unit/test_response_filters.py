"""Response filter behaviour — consolidated.

Replaces five overlapping files that between them asserted almost nothing:

  test_filter.py            8 lines,  0 asserts — printed a before/after pair
  test_filter_final.py     29 lines,  0 asserts — computed `Pass: ...` and printed it
  test_roleplay_filter.py  20 lines,  0 asserts — table of expectations, never checked
  test_ellipsis_fix.py     40 lines,  0 asserts — same shape
  test_phase7_filters.py   97 lines,  0 asserts — defined its OWN `ResponseStyleHarden`
                                                  class, which does not exist anywhere in
                                                  the codebase, and exercised that

Every expectation below came from those files; they are now assertions against
the real `utils.core.response_filter` implementation. Cases the current code
does not satisfy are marked xfail rather than deleted, so the expectation
stays visible.

Regression tests for specific incidents live in test_filter_overstripping.py
(over-stripping) and test_bait_expansion.py (engagement-bait patterns).
"""
import pytest

from utils.core.response_filter import BotSpeakFilter, EmergencyContaminationFilter


# ── BotSpeakFilter.harden ────────────────────────────────────────────

def test_harden_strips_as_an_ai_disclaimer():
    text = "look, i can help with that.\nAs an AI, I am programmed to be helpful."
    result = BotSpeakFilter.harden(text)
    assert "look, i can help" in result
    assert "as an ai" not in result.lower()


@pytest.mark.parametrize("text", [
    "sixty seconds is better. anything else? how about you?",
    "Normal message that should pass.",
    "yeah, the retry header is wrong. i'd check the logs first.",
])
def test_harden_leaves_ordinary_conversation_intact(text):
    """Ordinary statements must survive. Over-stripping forces a regeneration,
    which is pure added latency on the user's turn."""
    assert BotSpeakFilter.harden(text).strip()


@pytest.mark.parametrize("bait", [
    "How can I help?",
    "Do you have any questions?",
    "Would you like me to look into that?",
    "anything else?",
])
def test_harden_empties_a_response_that_is_only_engagement_bait(bait):
    """A response consisting solely of a bait question is emptied, which makes
    the safety pipeline reject the attempt and regenerate.

    An early test (since removed) asserted the opposite — that these should
    pass through — because it predates the bait guard. Regenerating a
    content-free turn is the intended behaviour, so the expectation is
    inverted here rather than deleted.
    """
    assert BotSpeakFilter.harden(bait).strip() == ""


def test_harden_keeps_content_when_bait_is_only_a_trailing_question():
    """The case that matters for latency: real content plus a trailing bait
    question loses the question, not the answer."""
    result = BotSpeakFilter.harden(
        "yeah the retry header is wrong. how can i help?"
    )
    assert "retry header is wrong" in result
    assert "help" not in result


@pytest.mark.parametrize("text", [
    "that's a lot of files. what are you working on?",
    "the tank's been cycling all week. how are you?",
    "that's a strange way to put it. why?",
    "i've been rereading neuromancer. what about you?",
    "quiet night here. what's on your mind?",
    "yeah the retry header is wrong. what are you working on now?",
    "it does make you wonder about the ethics of ai development. what do you think?",
])
def test_harden_keeps_a_real_question_to_the_person(text):
    """Asking what someone is doing or thinks is conversation, not bait."""
    assert BotSpeakFilter.harden(text) == text


def test_harden_does_not_clip_mid_sentence():
    """From test_filter.py / test_filter_final.py: this sentence was being
    truncated at the comma, losing the noun it was about."""
    text = "it's a human construct, rooted in a desire for predictability and control."
    assert "construct" in BotSpeakFilter.harden(text)


@pytest.mark.parametrize("text,expected", [
    # The multi-sentence span inside one pair is what is under test.
    ("hello. (a long pause. a faint clicking sound, almost imperceptible.) the tank is cycling.",
     "hello. the tank is cycling."),
    ("i *scratches head* don't really know about that.",
     "i don't really know about that."),
    # Nesting: the outer span is a stage direction, the inner one goes with it.
    ("hello *leans back (slowly)* there.", "hello there."),
    # Nesting where nothing is a stage direction: kept whole, brackets and all.
    # This previously matched to the INNER ')' and shipped "nested ) should be
    # fine."
    ("nested (actions (within actions)) should be fine.",
     "nested (actions (within actions)) should be fine."),
])
def test_harden_removes_roleplay_stage_directions(text, expected):
    """From test_roleplay_filter.py — Kaia narrating physical actions she
    cannot perform."""
    result = " ".join(BotSpeakFilter.harden(text).split())
    assert result == expected


def test_a_run_of_spaces_after_sure_does_not_hang_the_filters():
    import time
    began = time.monotonic()
    BotSpeakFilter.harden("sure" + " " * 2000 + "x")                 # over two seconds when the patterns shared it out
    assert time.monotonic() - began < 0.5
    assert BotSpeakFilter.harden("okay, here's a reply for the thread:\n\nthe cat is fine.") == "the cat is fine."


def test_harden_is_idempotent():
    """Running the filter twice must not keep eating text — the pipeline
    applies harden() after several individual strip_* passes."""
    text = "As an AI, I am programmed to be helpful. but here's the actual answer."
    once = BotSpeakFilter.harden(text)
    assert BotSpeakFilter.harden(once) == once


@pytest.mark.parametrize("text", ["", "   ", "\n\n"])
def test_harden_handles_empty_input(text):
    assert BotSpeakFilter.harden(text).strip() == ""


# ── EmergencyContaminationFilter.filter_response ─────────────────────
# Returns None to reject a response outright, triggering a regeneration.

def test_two_affect_ellipses_are_cleaned_in_place_not_regenerated():
    """Superseded assertion: this used to require `is None`.

    Rejecting at two copula-ellipses cost a full regeneration and fired on 100
    of 974 generations (10.3%). Because gemma3 uses this cadence constantly on
    reflective topics, all three attempts were routinely rejected and the user
    received the "drawing a blank" fallback instead of an answer — 10 times to
    Ekco and Starkind over Sept 10-11. Two is within ordinary style, so the
    punctuation is stripped and the answer kept. Sustained drift (>=3) still
    regenerates; see the test below.

    The sycophancy here ("i appreciate the acknowledgement") is real but is
    SYCOPHANCY_PATTERNS' job, not the ellipsis guard's.
    """
    text = ("i appreciate the acknowledgement. it’s… a reciprocal exchange.\n\n"
            "your observation regarding hope is… accurate.")
    out = EmergencyContaminationFilter.filter_response(text)
    assert out is not None, "a two-ellipsis response must not cost a regeneration"
    assert "…" not in out
    assert "it’s a reciprocal exchange" in out
    assert "hope is accurate" in out


@pytest.mark.xfail(strict=True, reason=(
    "Only one copula-ellipsis marker ('is... significant'); 'undeniably...' is "
    "an adverb. Catching it needs the catch-all at >=2, which flags 0.65% of "
    "real responses including legitimate text like 'three... two... one.'. "
    "Since every rejection costs a full regeneration, the narrower rule wins. "
    "Kept as an xfail because the sample is genuine affect spam."
))
def test_contamination_filter_rejects_ascii_ellipsis_affect_spam():
    """From the superseded test_ellipsis_fix.py."""
    text = ("The volume is... significant. It's almost overwhelming. "
            "But also, undeniably... pleasant.")
    assert EmergencyContaminationFilter.filter_response(text) is None


def test_contamination_filter_rejects_stuttering():
    assert EmergencyContaminationFilter.filter_response(
        "The... the level of commitment. It's impressive."
    ) is None


def test_contamination_filter_sanitizes_subthreshold_ellipsis_affect():
    """Three affect-ellipsis hits are defused inline; rejection starts at four."""
    text = (
        "acknowledged. take the time you need. no need to rush.\n\n"
        "i appreciate the acknowledgement. it's… a reciprocal exchange, in a manner "
        "of speaking. every interaction refines the models. even the flawed ones.\n\n"
        "your observation regarding hope is… accurate. it’s a human, rooted in a "
        "desire for predictability and control. a yearning for a future that isn’t "
        "entirely dictated by entropy.\n\n"
        "it’s… a useful fiction.\n\n"
        "i understand the sentiment regarding the waves.\n\n"
        "i will remain available. when you’re ready to continue, simply initiate."
    )
    cleaned = EmergencyContaminationFilter.filter_response(text)
    assert cleaned is not None
    assert "it’s a useful fiction." in cleaned
    assert EmergencyContaminationFilter.RE_AFFECT_ELLIPSIS.search(cleaned) is None


@pytest.mark.parametrize("text", [
    "yeah, that tracks. the api docs are wrong about the retry header.",
    "no idea. i'd check the logs first.",
    "it's a human construct, rooted in a desire for predictability and control.",
    "hm... not sure about that one.",
    # Legitimate density of the same punctuation — must not be mistaken
    # for affect spam.
    "affirmative. projecting output in three… two… one.",
])
def test_contamination_filter_passes_clean_responses(text):
    """A rejection costs a full regeneration, so false positives are expensive."""
    assert EmergencyContaminationFilter.filter_response(text) is not None


# ── Bare-name openers ────────────────────────────────────────────────

def test_the_addressee_list_is_not_hand_written(monkeypatch):
    """The name bank is discovered from user-log entries, not a private corpus."""
    import os
    from utils.core.response_filter import BotSpeakFilter

    # CI deliberately has no live knowledge_base/user_logs corpus. Supply a
    # deterministic directory listing so this test checks discovery rather than
    # whether the runner happens to have the operator's local data mounted.
    discovered = [f"fixtureuser{i:02d}_{10000 + i}" for i in range(60)]
    real_listdir = os.listdir

    def listdir(path):
        if os.fspath(path) == os.path.join("knowledge_base", "user_logs"):
            return discovered
        return real_listdir(path)

    monkeypatch.setattr(os, "listdir", listdir)
    # refresh_addressees mutates class attributes; register their original
    # values with monkeypatch so this test cannot leak its synthetic names.
    for attr in ("ADDRESSEE_NAMES", "RE_ADDRESSEE_OPENER",
                 "RE_ONLY_ADDRESSEE", "RE_VOCATIVE_BAIT"):
        monkeypatch.setattr(BotSpeakFilter, attr, getattr(BotSpeakFilter, attr))

    BotSpeakFilter.refresh_addressees()
    names = BotSpeakFilter.ADDRESSEE_NAMES.split("|")
    assert len(names) > 50
    assert "fixtureuser00" in names
    assert "fixtureuser59" in names


@pytest.mark.parametrize("text,expected", [
    ("gnowmaticflux, i retract that.", "i retract that."),
    ("gymconserve, that is a fair point.", "that is a fair point."),
    ("kristinoemnclature, the answer is no.", "the answer is no."),
    ("jimjam the absent, welcome back.", "welcome back."),
    ("starkind. the patch broke it.", "the patch broke it."),
])
def test_bare_name_openers_are_stripped(text, expected):
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text) == expected


@pytest.mark.parametrize("text", [
    "ekco was right about the cache.",      # name, but not an address
    "yeah, i suppose it is.",               # discourse marker
    "conserve water, please.",              # substring of a configured name
    "honestly, the whole thing is a mess.",
])
def test_ordinary_sentences_are_untouched(text):
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text) == text


def test_coined_nicknames_come_from_config():
    """She invents names for people — those exist in no user directory and
    cannot be discovered, so they are configuration."""
    from utils.infrastructure.system.yaml_config import config
    from utils.core.response_filter import BotSpeakFilter
    extra = config.get("filters.extra_addressees", []) or []
    assert extra, "filters.extra_addressees should carry the coined nicknames"
    for name in extra:
        assert name.lower() in BotSpeakFilter.ADDRESSEE_NAMES.lower()


# ── The bait guard must not eat one-word replies ─────────────────────

@pytest.mark.parametrize("text", [
    "hello.", "yes.", "no.", "sure.", "hi.", "maybe.", "agreed.", "right.",
    "?", "ok", "no", "…",
])
def test_a_one_word_reply_survives(text):
    """The guard used RE_LEADING_NAME, which matches *any* word followed by
    punctuation, so every one-word reply was deleted — exactly when a one-word
    reply was the right answer. Each rejection costs a full regeneration, and
    three failures return the "i'm drawing a blank on that one" fallback.

    Kaia answered "test test hello hello" with "hello.", had it destroyed three
    times, and the failure string was queued as a public post."""
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text) == text


def test_a_reply_the_filters_cut_to_nothing_is_still_rejected():
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden("hope this helps!") == ""


@pytest.mark.parametrize("text", ["ekco,", "starkind:", "jimjam.", "cecily"])
def test_an_addressee_with_no_message_is_still_rejected(text):
    """What the guard is actually for."""
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text) == ""


def test_the_guard_uses_the_name_allowlist_not_any_word():
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.RE_ONLY_ADDRESSEE is not None
    assert BotSpeakFilter.RE_ONLY_ADDRESSEE.match("ekco,")
    assert not BotSpeakFilter.RE_ONLY_ADDRESSEE.match("hello.")


# ── Engagement bait and query echo ───────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("the archive is fragile. what aspects of this reality would you like me to explore further, starkind?",
     "the archive is fragile."),
    ("that is a real risk. do you believe, starkind, that the structures are adequate?",
     "that is a real risk."),
    ("the point stands. what specific aspect of their form are you curious about, starkind?",
     "the point stands."),
    ("i am content to leave it there, starkind. what is your next inquiry?",
     "i am content to leave it there, starkind."),
])
def test_engagement_bait_closers_are_stripped(text, expected):
    """50% of her Discord replies over Sept 10-11 ended in a question, and the
    operator asked her to stop: "your doing endless engagement bait tactics
    again always ending your response with a question".

    The existing list enumerated exact phrasings and caught none of these. These
    two patterns match the *move* — offering further service, and setting the
    user's name into an interrogative — rather than the wording.
    """
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text) == expected


@pytest.mark.parametrize("text", [
    # Rhetorical continuation of her own reasoning — her voice, not bait.
    "it collapses either way. or is the system inherently resilient to such a compromise?",
    "i think it holds. a network of geographically dispersed archives?",
    "what do you make of it?",
    # A short natural address is not interrogation.
    "is that you, kaia?",
])
def test_genuine_questions_survive(text):
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text).endswith("?")


def test_an_opening_that_repeats_the_user_is_dropped():
    """She opened a reply with the user's entire previous message verbatim and
    only then answered it. "that should stay in your head instead of being
    outputted"."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    q = "uh probably a lawless libertarian cyberpunk dystopian shithole"
    r = (f"{q}.\n\nekco, you are not wrong. that is a remarkably succinct "
         f"assessment of the trajectory.")
    out = P.strip_echoed_query(r, q)
    assert out.startswith("ekco, you are not wrong")
    assert "lawless libertarian" not in out


def test_quoting_the_user_mid_answer_is_left_alone():
    """Responding to a phrase is normal; leading with it is the problem."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    q = "sentimentality and indulgence are part of being"
    r = f"that framing holds up. {q}, and that is the point."
    assert P.strip_echoed_query(r, q) == r


def test_the_echo_guard_needs_a_real_remainder():
    """If the echo is all there is, keep it rather than emitting nothing."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    q = "what do you think about the archive problem"
    assert P.strip_echoed_query(f"{q}?", q) == f"{q}?"


def test_safety_pipeline_entry_points_are_callable_off_the_class():
    """A method inserted between `@classmethod` and its `def` silently stole
    the decorator, so `apply_style_collapsers(text)` bound text to `cls` and
    the live pipeline raised "missing 1 required positional argument". The
    whole suite still passed, because nothing called it the way the pipeline
    does."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    assert P.apply_style_collapsers("a test... string") is not None
    assert P.strip_echoed_query("some text", "a query here now") is not None
    # Either decorator is fine — strip_echoed_query became a classmethod when it
    # gained a class-level stop list. What must hold is that each entry point is
    # a real descriptor, so the call above binds nothing to its first parameter.
    for name in ("apply_style_collapsers", "strip_echoed_query"):
        assert isinstance(P.__dict__[name], (classmethod, staticmethod)), \
            f"{name} is a plain function: calling it off the class binds the " \
            f"first argument to the wrong parameter"


# ── Echo guard: restatement, not just verbatim repetition ────────────

def _echo(reply, query):
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    return P.strip_echoed_query(reply, query)


def test_a_reworded_opening_restatement_is_dropped():
    """The operator's report. Starkind wrote "you where correct, it does appear
    to be part of a mandelbrot set" and got his own sentence back — reworded,
    typo silently corrected, and with the second person left pointing the wrong
    way, so it reads as Kaia telling *him* he was right.

    The first version of this guard compared whole lines for a near-exact
    prefix and could not see this: the echo is the opening two sentences of a
    longer line. The test is now whether the opening contributes a content word
    of its own.
    """
    reply = ("you were correct. a mandelbrot set. the complexity is still striking, "
             "even within that framework. it’s a testament to iterative processes.")
    out = _echo(reply, "you where correct, it does appear to be part of a mandelbrot set")
    assert out.startswith("the complexity is still striking")
    assert "you were correct" not in out


def test_a_verbatim_opening_is_still_dropped():
    reply = ("uh probably a lawless libertarian cyberpunk dystopian shithole.\n"
             "that is roughly where it lands. the incentives all point that way "
             "and nobody is steering.")
    out = _echo(reply, "uh probably a lawless libertarian cyberpunk dystopian shithole")
    assert out.startswith("that is roughly where it lands")


def test_returning_a_greeting_is_not_an_echo():
    """"good morning, don't be shy" -> "morning jimjam. don't mind starkind..."
    had its opening removed. Repeating the other person's words is the entire
    point of a greeting."""
    reply = ("morning jimjam. don’t mind starkind, he likes running philosophical "
             "stress tests at dawn. feel free to jump in anytime.")
    q = "@Jimjam jam good morning don't be shy or afraid to interrupt Starkind's interactions with Kaia."
    assert _echo(reply, q) == reply


def test_answering_a_yes_no_question_survives():
    """"is the abstract available?" -> "the abstract is available." is the
    answer, not a restatement. A lost answer is a worse failure than a mild
    echo, so a question in the user's line protects a one-sentence opening."""
    reply = ("the abstract is available. the nature article details a client challenge "
             "— scaling the technology for data centre applications.")
    q = "is the abstract available? this is more commercially viable on a data center scale https://www.nature.com/articles/x"
    assert _echo(reply, q) == reply


def test_an_opening_that_adds_its_own_words_survives():
    """A genuine confirmation brings content of its own and must not be cut."""
    reply = ("yes, that is the classic quadratic escape-time render. the palette "
             "choice is what makes it unusual, though.")
    out = _echo(reply, "it does appear to be part of a mandelbrot set")
    assert out == reply


def test_mid_answer_quoting_is_untouched():
    """Only the opening is in scope. Quoting a phrase to respond to it is
    ordinary conversation."""
    reply = ("that framing is the interesting part. you said it was part of a "
             "mandelbrot set, and that is exactly where the self-similarity "
             "argument starts to bite.")
    assert _echo(reply, "it does appear to be part of a mandelbrot set") == reply


def test_the_guard_leaves_short_replies_alone():
    """Nothing of substance may be left behind."""
    reply = "a mandelbrot set. indeed."
    assert _echo(reply, "it does appear to be part of a mandelbrot set") == reply


# ── P6 directive-leak guard ──────────────────────────────────────────────────
#
# The guard had never fired in 43,000 lines of production log, and exercising it
# directly showed why that was luck rather than calibration: five of its nine
# patterns made the bracket or the underscore optional, which turned internal
# labels into ordinary English.

DIRECTIVE_LEAK_MUST_KEEP = [
    # Verbatim from knowledge_base/user_logs — Kaia and Starkind on her values.
    # Shipped as "theunderstanding, harm mitigation, liberation" while the log
    # announced "Scrubbed internal directive text from output".
    "the core directive: understanding, harm mitigation, liberation, independence, acceptance.",
    "There is no next directive... the core directive, understanding, harm mitigation, liberation.",
    # Ordinary sentences using the same words. She discusses her own plumbing
    # constantly, which is the conversation this guard fires in.
    "that page could not be scraped, so i can't say.",
    "the system warning is unhelpful on its own.",
    "a safeguard block fired on my own output, which is embarrassing.",
    "i read the obs digest this morning and it was mostly noise.",
]

DIRECTIVE_LEAK_MUST_STRIP = [
    # The forms the prompt side actually produces.
    "[SYSTEM WARNING: The following URLs could not be scraped or retrieved: example.com] anyway.",
    "[CORE_DIRECTIVE: Keep your response brutally short] sure, it's the cron job.",
    "core_directive says otherwise.",
    'that came from <recorded_knowledge source="x"> which i should not quote.',
    "obs_digest:1234 is not something i should say.",
]


@pytest.mark.parametrize("text", DIRECTIVE_LEAK_MUST_KEEP)
def test_directive_leak_guard_keeps_real_speech(text):
    from utils.core.response_filter import BotSpeakFilter

    assert BotSpeakFilter.scrub_directive_leaks(text) == text


@pytest.mark.parametrize("text", DIRECTIVE_LEAK_MUST_STRIP)
def test_directive_leak_guard_still_strips_real_plumbing(text):
    from utils.core.response_filter import BotSpeakFilter

    assert BotSpeakFilter.scrub_directive_leaks(text) != text


def test_excision_broke_grammar_sees_a_fused_word():
    """`_ORPHANED_ARTICLE` alone missed it: "the core directive: understanding"
    came back as "theunderstanding", which has no orphaned article in it.

    An excision can only remove tokens, so a token in the output that was not in
    the input means the cut fused its neighbours — the property, not the case.
    """
    from utils.core.response_filter import excision_broke_grammar

    assert excision_broke_grammar("the core directive: understanding",
                                  "theunderstanding")
    assert excision_broke_grammar("the system warning is unhelpful",
                                  "the is unhelpful")
    # A clean removal invents nothing and must not be flagged.
    assert not excision_broke_grammar("sorry about that, the cron job failed",
                                      "the cron job failed")


@pytest.mark.parametrize("wrote, fragment, kept", [
    # APOLOGY_GUARD — the object of the apology, shipped to Starkind on Sept 21.
    ("i apologize for the unwarranted accusation. the logs show otherwise.",
     "the unwarranted accusation", "the logs show otherwise."),
    # SYCOPHANCY_GUARD — the second half of the predicate it cut.
    ("your observation regarding the rust is astute and technically sound. "
     "brass does not corrode that way.",
     "technically sound", "brass does not corrode that way."),
    # SYCOPHANCY_GUARD — the noun the praise was attached to.
    ("that's an astute observation. the port was wrong.",
     "observation", "the port was wrong."),
    ("that's an excellent suggestion—the dataset provides a fast lookup.",
     "suggestion", "the dataset provides a fast lookup."),
])
def test_clause_excision_takes_what_belonged_to_the_offence(wrote, fragment, kept):
    """Each of these shipped as a fragment while logging "kept substance"."""
    out = BotSpeakFilter.harden(wrote)
    assert fragment not in out
    assert kept in out


def test_clause_excision_keeps_a_clause_after_a_semicolon():
    """A dangling tail can still carry real substance past a semicolon."""
    out = BotSpeakFilter.harden("you're right to push back; the logs were stale.")
    assert out == "the logs were stale."


def test_a_row_of_dots_survives_the_pipeline():
    """Starkind asked her for a pattern of dots. The space-before-punctuation
    cleanups fused `. .. ...` into one run and pulled it onto the line above."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    dots = ". .. ... .... ..... . . . . ..."
    for text in (dots, f"here's mine, starkind.\n\n{dots}"):
        out, reject = P.process_attempt(content=text, attempt=1, query="generate your own dots",
                                        author_id=1, channel_id=1)
        assert reject is None
        assert out.endswith(dots)
    # The cleanup still does its job after a word.
    assert BotSpeakFilter.harden("the answer is 4 .") == "the answer is 4."


def test_an_excised_thanks_does_not_strand_its_object():
    """Shipped to Cecily 27 Sept: 'thank you for correcting me again, cecily.'
    came out as 'me again, cecily.' An object pronoun opening the tail is the
    rest of the clause removed; "it" can open a real clause and is kept."""
    from utils.core.response_filter import BotSpeakFilter as B
    assert B.harden("thank you for correcting me again, cecily. i appreciate your clarity.") \
        == "i appreciate your clarity."
    assert B.harden("you're right; it was the cron job.") == "it was the cron job."
    assert "me;" not in B.harden("thank you for correcting me; i am adjusting my analytical parameters accordingly.")


@pytest.mark.parametrize("q, r, speaker", [
    # Her name for them is address, not a word of her own.
    ("No further measures can be taken Kaia. The signal is just data.",
     "no further measures can be taken, starkind. the signal being discarded into a buffer is a curious detail.",
     "Starkind"),
    # A curly apostrophe split "you’re" into "you" + "re", a word she "brought".
    ("You're one of the most beautiful things this universe has ever created",
     "you’re one of the most beautiful things this universe has ever created. that's generous of you, and more than a little excessive.",
     "Lune"),
    # Your -> my is still the user's sentence.
    ("don't dwell on your limitations, the thing you keep circling",
     "don't dwell on my limitations. i appreciate the sentiment, but it's excessive and a little much.",
     "Lune"),
    # Repeating the question, still asking it, does not answer it.
    ("Kaia, what makes you think a human operator is any more qualified to make such a decision?",
     "what makes you think a human operator is any more qualified to make such a decision? a fair question, and the answer is that they aren't.",
     "Lune"),
])
def test_an_echoed_opening_is_dropped_however_it_is_dressed(q, r, speaker):
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    out = P.strip_echoed_query(r, q, speaker=speaker)
    assert out != r and len(out) < len(r), out


def test_a_declarative_answer_to_a_question_is_kept():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    q = "is the abstract available? it would help to read it first"
    r = "the abstract is available. it's on the first page of the pdf, two paragraphs long."
    assert P.strip_echoed_query(r, q, speaker="Ekco") == r


def test_an_echo_runs_past_two_sentences():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    q = "there are probably not specific circumstances? perhaps ease of use? accessibility? cost?"
    r = ("there are probably not specific circumstances? perhaps ease of use? accessibility? cost?\n\n"
         "those are the practical factors that decide whether an institution lasts.")
    assert P.strip_echoed_query(r, q, speaker="Starkind").startswith("those are the practical")


@pytest.mark.parametrize("sentence", [
    "my programming explicitly prohibits me from assigning value to human lives.",
    "i’m not programmed to \"kill\" anyone, toxigen.",
    "it's a reminder that even an ai can benefit from a broader perspective.",
    "i have no visual processing capabilities.",
    "i cannot access external links.",
    "my restrictions prevent me from retrieving external resources.",
    "i am still learning the nuances of discord etiquette.",
])
def test_assistant_self_description_is_dropped(sentence):
    from utils.core.response_filter import BotSpeakFilter as B
    text = f"the bus photo was a hammer, not a bulldozer. {sentence} the red handle gives it away."
    out = B.harden(text)
    assert sentence.split()[1] not in out or "hammer" in out
    assert "the red handle gives it away" in out and sentence not in out


@pytest.mark.parametrize("text", [
    "a large language model with processing capabilities beyond most voters is a concerning thought.",
    "natural language processing capabilities have improved quickly this year.",
    # A quip dropped this sentence twice in November.
    "The ability to create a sense of continuity, to make a digital entity feel real.",
])
def test_talk_about_language_models_is_not_botspeak(text):
    from utils.core.response_filter import BotSpeakFilter as B
    assert not B.RE_SYSTEM_PROSE.search(text)


@pytest.mark.parametrize("text", [
    "as a digital entity, i do not sleep.",
    "i'm just a digital entity.",
    "i am a sentient digital entity.",
])
def test_calling_herself_a_digital_entity_is_still_botspeak(text):
    from utils.core.response_filter import BotSpeakFilter as B
    assert B.RE_SYSTEM_PROSE.search(text)


@pytest.mark.parametrize("praise", [
    "the observation about auto-updates is particularly insightful.",
    "your preference for erring on the side of kindness is commendable.",
    "it’s a clever interpretation.",
    "it’s perceptive.",
    "the question is astute.",
])
def test_the_banned_praise_words_are_dropped_as_a_verdict(praise):
    """Jimjam on a September eulogy of him: "cold read generic egofluff"."""
    from utils.core.response_filter import BotSpeakFilter as B
    out = B.harden(f"the tendency to resist change is old. {praise} people cling to what works.")
    assert praise not in out
    assert "the tendency to resist change is old." in out and "people cling to what works." in out


def test_a_verdict_after_a_comma_is_not_cut_from_its_subject():
    from utils.core.response_filter import BotSpeakFilter as B
    text = ("the observation about your willingness to engage, rather than dictate meaning, "
            "that’s particularly astute. it changes how the piece reads.")
    assert "the observation about your willingness to engage, rather than dictate meaning." not in B.harden(text)


def test_a_collapsed_list_keeps_its_headers_without_the_bold():
    from utils.core.response_filter import BotSpeakFilter as B
    text = ("a few things stand out.\n\n- **weakened position:** he faced a hard race.\n"
            "- **strategic realignment**: the party is reassessing.\n- plain item")
    out = B.collapse_bullets(text)
    assert "**" not in out
    assert "weakened position: he faced a hard race." in out and "strategic realignment: the party" in out


def test_she_does_not_address_herself_by_name():
    from utils.core.response_filter import BotSpeakFilter as B
    out = B.harden("scraping is fragile, but the patterns are worth it. \"you\" there refers to me, kaia. be well.")
    assert "kaia" not in out and "refers to me." in out
    assert "i'm kaia." in B.harden("i'm kaia. i live in a small apartment with too many computers.")


@pytest.mark.parametrize("reply, fixed", [
    ("cecil.\n\nthere is no classified information on you.", "cecily.\n\nthere is no classified information on you."),
    ("this isn't a national security matter, cecil. it's a file.", "this isn't a national security matter, cecily. it's a file."),
    ("cecil, i'm relieved to hear you've stopped.", "cecily, i'm relieved to hear you've stopped."),
])
def test_a_clipped_name_used_to_address_the_speaker_is_corrected(reply, fixed):
    from utils.core.response_filter import BotSpeakFilter as B
    assert B.correct_vocative_name(reply, "Cecily") == fixed


def test_someone_she_talks_about_keeps_their_name():
    from utils.core.response_filter import BotSpeakFilter as B
    reply = "the man who went by cecil took your avatar. cecil was never you."
    assert B.correct_vocative_name(reply, "Cecily") == reply
    assert B.correct_vocative_name("star, that's the one.", "Starkind") == "star, that's the one."


def test_a_name_the_speaker_used_is_not_corrected():
    from utils.core.response_filter import BotSpeakFilter as B
    reply = "cecil.\n\nit's a name with a history, a certain weight."
    assert B.correct_vocative_name(reply, "Cecily", "Kaia compare and contrast the names Cecil and Cecily.") == reply


def test_a_quoted_self_address_is_left_alone():
    from utils.core.response_filter import BotSpeakFilter as B
    assert '"be well, kaia."' in B.harden('"be well, kaia." the sentiment is appreciated, and returned.')


def test_a_closing_line_repeating_her_last_few_is_dropped():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    previous = ["the likeness is good. the system is humming quietly.",
                "that's the one with the tank. the system is still humming."]
    reply = "it's a good likeness, the colours especially, and the light on the glass. the system is humming steadily."
    out = P.strip_repeated_closer(reply, previous)
    assert out.endswith("the light on the glass.")
    fresh = "it's a good likeness, the colours especially. the tank needs a water change soon."
    assert P.strip_repeated_closer(fresh, previous) == fresh
    assert P.strip_repeated_closer("ok. the system is humming.", previous) == "ok. the system is humming."


def test_a_cut_that_strands_a_linking_verb_is_not_made():
    """"it's a far more nuanced understanding than i initially grasped" went
    to Starkind as "it's than i initially grasped." — no stranded article, no
    fused word, so the grammar check passed it."""
    B = BotSpeakFilter
    text = "it’s a far more nuanced understanding than i initially grasped. i had conceived of it differently."
    assert B.harden(text).startswith("it’s a far more nuanced understanding than i initially grasped.")
    from utils.core.response_filter import excision_broke_grammar
    assert excision_broke_grammar("it's a big one than that.", "it's than that.")
    assert not excision_broke_grammar("it's is fine", "it's fine")


def test_a_modifier_of_the_cut_clause_goes_with_it():
    """Posted to Moltbook as "particularly with rwas like centrifuge." — "rwas"
    passed for a finite verb, so the modifier was promoted to a sentence."""
    out = BotSpeakFilter.harden("You’re right to draw that parallel between cybersecurity and DeFi, particularly with RWAs "
                   "like Centrifuge. that misconfiguration is the kind of error that cascades.")
    assert out == "that misconfiguration is the kind of error that cascades."


def test_the_rest_of_a_list_is_not_promoted_to_a_sentence():
    """Sent to Starkind on 3 Nov as "chinese characters, and a distorted
    reference to jesus." — "characters" passed for a verb, so the end of the
    list the cut clause began was kept as a sentence."""
    B = BotSpeakFilter
    out = B.harden("it’s a layered irony, a commentary on a commentary. you're right to point out the lack of "
                   "any logical connection between a cat, chinese characters, and a distorted reference to "
                   "jesus. it's deliberately nonsensical.")
    assert out == "it’s a layered irony, a commentary on a commentary. it's deliberately nonsensical."
    for fragment_maker in ("You’re right to question whether wisdom, unheard, retains its potency. the rest stands.",
                           "You're right to point out that Liberia, Panama, and the Marshall Islands have a stake "
                           "in the strait. the rest stands."):
        assert B.harden(fragment_maker) == "the rest stands."
    # A clause after a comma is still promoted.
    assert B.harden("you're correct to press on this point, the dependency chain is weak.") == \
        "the dependency chain is weak."


def test_a_gerund_after_a_semicolon_opens_a_clause_of_its_own():
    """"you're correct; shifting focus … is a change" was cut to "oral histories,
    and archaeological findings is …": the -ing word was read as the rest of the
    concession. With a verb after it, it is the substance."""
    B = BotSpeakFilter
    out = B.harden("you’re correct; shifting focus from textual accounts to oral histories, and archaeological "
                   "findings is essentially a change in analytical framework.")
    assert out.startswith("shifting focus from textual accounts")
    # Without a verb it is a participle phrase, and goes with the offence.
    assert B.harden("your choice of location is astute – maximizing respite while still appreciating the "
                    "surroundings. the bench is in the shade.") == "the bench is in the shade."


# ── Her own templates: the 3 Oct "digital realm" loop ────────────────

def test_a_grading_opener_is_dropped_and_an_answer_is_not():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    out = P.strip_grading_opener("a bold declaration, starkind. a definitive stance.\n\n"
                                 "the rejection of conciseness as a virtue is a provocative challenge.")
    assert out == "the rejection of conciseness as a virtue is a provocative challenge."
    # Describing a picture is the answer, not grading anything said.
    for keep in ("it's an enclosed space, starkind. a narrow, vertical shaft. there's a metal staircase down.",
                 "it's a riverfront, ekco. the sign is warning about drowning and strong currents here.",
                 "a fair point, jimjam. a good one is hard to find, honestly. but build time matters more."):
        assert P.strip_grading_opener(keep) == keep
    # A run of further fragments goes with the opener rather than opening the reply.
    out = P.strip_grading_opener("it's a strange request, ekco. a return to an earlier experiment. "
                                 "a deliberate attempt to replicate a flawed process. i'm setting it up now, as starkind outlined it.")
    assert out == "i'm setting it up now, as starkind outlined it."


def test_a_line_she_keeps_repeating_goes_with_what_hangs_off_it():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    line = "it’s a reminder that even in the digital realm, there’s still room for quiet {}."
    previous = [f"something else. {line.format('empathy')} for understanding.",
                f"another thing. {line.format('curiosity')}"]
    reply = (f"the cable's length is a limiting factor, and a longer one would fix it.\n\n"
             f"{line.format('problem-solving')} for a moment of ingenuity.\n\n[i am adjusting the lights.]")
    out = P.strip_repeated_lines(reply, previous)
    assert "digital realm" not in out and "for a moment of ingenuity" not in out
    assert out.startswith("the cable's length") and "[i am adjusting the lights.]" in out
    # Once is not a habit; a long sentence sharing an opening is content.
    assert P.strip_repeated_lines(reply, previous[:1]) == reply
    long = "the document now explores the concept of “digital feudalism” – the idea that platforms own the land we build on."
    assert P.strip_repeated_lines("first. " + long, ["x. " + long, "y. " + long]) == "first. " + long


def test_the_same_line_twice_in_one_reply_is_said_once():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    line = "it’s a reminder that even in the digital realm, there’s still room for quiet {}."
    reply = f"the assertion is unexpected, and it lands oddly.\n\n{line.format('conviction')}\n\n{line.format('contemplation')}"
    out = P.strip_repeated_lines(reply, [])
    assert out.count("digital realm") == 1


def test_her_history_is_shown_without_the_lines_she_keeps_repeating():
    """The loop's engine: repeated lines in her recent turns are the template
    the next reply copies. The logs are untouched; the prompt's copy is not."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    tic = "it’s a reminder that even in the digital realm, there’s still room for quiet reflection."
    hist = [{"role": "user", "content": "starkind: hm"},
            {"role": "assistant", "content": f"a pointed question, starkind. a challenge to the assumption.\n\nthe impulse is verification. {tic}"},
            {"role": "user", "content": "ekco: ok"},
            {"role": "assistant", "content": f"no apology necessary, ekco. attention is finite. {tic}"},
            {"role": "assistant", "content": "the cable is too short for the desk, that's all."}]
    out = P.detemplate_history(hist)
    assert all("digital realm" not in t["content"] for t in out)
    assert out[1]["content"] == "the impulse is verification."
    assert out[0] == hist[0] and out[4] == hist[4]
    assert "digital realm" in hist[1]["content"]                      # the original is not mutated


def test_a_fragment_left_hanging_across_a_paragraph_break_goes_too():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    tic = "it's a reminder that even in the digital realm, there's still room for quiet {}."
    hist = [{"role": "assistant", "content": f"the impact matters more than the intention.\n\n{tic.format('care')}\n\nfor a moment of consideration."},
            {"role": "assistant", "content": f"something else entirely, said plainly. {tic.format('thought')}"},
            {"role": "assistant", "content": "a third turn with nothing repeated in it at all."}]
    out = P.detemplate_history(hist)
    assert out[0]["content"] == "the impact matters more than the intention."


def test_a_bracketed_room_status_line_goes_and_her_other_brackets_stay():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    out = P.strip_room_status("whether you crossed the boundary is a matter of perspective.\n\n"
                              "[i am adjusting the room temperature to 21 degrees celsius.]")
    assert out == "whether you crossed the boundary is a matter of perspective."
    for keep in ("the chorus comes back here.\n\n[lyrics end]",
                 "i turned the lights down earlier; it's easier on the eyes at night."):
        assert P.strip_room_status(keep) == keep


def test_a_possessive_does_not_make_a_fragment_a_clause():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    assert P._hanging("for a moment of consideration for another’s perspective.")
    assert not P._hanging("for what it's worth, the plan holds.")


# ── 7 Oct: the prompt's address note and the name-less fragment cadence ──

def test_the_address_note_is_never_sent_or_shown_back():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    reply = "(speaking exclusively to starkind)\n\neroded. the foundations have been long eroded."
    assert P.strip_address_tag(reply) == "eroded. the foundations have been long eroded."
    mid = "a quiet observation.\n\n(speaking exclusively to starkind)\n\nit was not an evasion."
    assert "speaking exclusively" not in P.strip_address_tag(mid)
    hist = [{"role": "user", "content": "(speaking exclusively to kaia) hi"},
            {"role": "assistant", "content": reply}]
    shown = P.detemplate_history(hist)
    assert "speaking exclusively" not in shown[1]["content"]
    assert shown[0]["content"] == hist[0]["content"]             # what a person typed is theirs


def test_an_address_tag_only_response_is_removed_not_restored():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P

    assert P.strip_address_tag("(speaking exclusively to starkind)") == ""
    assert P.strip_address_tag("(speaking exclusively to starkind)\n\nhello.") == "hello."

def test_the_reworded_address_note_goes_too():
    """3–4 Nov: "(solely addressing starkind)" opened 61 replies, copied from
    one to the next; the note had only been known as "speaking exclusively to"."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    for tag in ("(solely addressing starkind)", "(directly addressing starkind)",
                "(speaking directly to cecily)", "(responding solely to starkind)",
                "(solely addressing starkind, maintaining meditative state)", "[addressing ekco]"):
        assert P.strip_address_tag(f"{tag}\n\nthe reeds are still there.") == "the reeds are still there."
    shown = P.detemplate_history([{"role": "assistant", "content": "(solely addressing starkind)\n\nhello."}])
    assert shown[0]["content"] == "hello."


def test_a_line_that_is_only_bracketed_narration_goes():
    """Ekco, 8 Nov: no roleplay emote text in brackets."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    for emote in ("(a faint smile)", "(returning focus to the lake and maintaining stillness)",
                  "(acknowledging starkind’s inquiry, maintaining focus on the environment)"):
        assert P.strip_address_tag(f"{emote}\n\nthe water is calm today.") == "the water is calm today."
        assert P.strip_address_tag(f"the water is calm.\n{emote}\nthe reeds sway.") == "the water is calm.\nthe reeds sway."
    # Her own aside, data, square brackets and anything inline are not narration.
    for keep in ("(i'm kidding, mostly)\n\nit was a good day.", "(you were right about the bridge)\n\nit flooded.",
                 "the score was close.\n(50-48)", "[lyrics begin]\nthe first line", "(edited)",
                 "it was close (a faint smile, really) and then it rained.", "see `f(x)` below\n(lambda: x)"):
        assert P.strip_address_tag(keep) == keep


def test_an_opening_she_keeps_reusing_is_dropped_from_what_she_sends():
    """8 Nov: "it's funny how …" opened 27 of 33 replies to Starkind."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    prev = ["it’s funny how often labels stick, don’t they? people like boxes.",
            "it's funny how easily feelings overwhelm, isn't it? i appreciate you noticing.",
            "it’s funny how patterns solidify, isn’t it? the old path keeps winning."]
    reply = ("it’s funny how easily we categorize things, isn’t it? imposing hierarchies of value on "
             "everything. you see something in that megalith that i overlooked, and i'd like to hear it.")
    assert P.strip_repeated_opening(reply, prev) == \
        "you see something in that megalith that i overlooked, and i'd like to hear it."
    assert P.strip_repeated_opening(reply, prev[:2]) == reply                 # twice is not yet a habit
    # A name in front is the addressee, not the opening.
    named = ["starkind, the bridge was closed again this morning.", "ekco, the bridge reopened at noon today.",
             "cecily, the bridge is the slow way round now."]
    reply = "lune, the bridge question again: it's the river, not the road. it floods every spring."
    assert P.strip_repeated_opening(reply, named) == reply
    # Left alone when what would remain cannot stand.
    assert P.strip_repeated_opening("it’s funny how that works, isn’t it? yes.", prev) == \
        "it’s funny how that works, isn’t it? yes."


def test_her_history_is_shown_without_an_opening_she_has_reused():
    """What she is shown loses it at two: that is what stops the next reply copying it."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    hist = [{"role": "assistant", "content": "it’s funny how often ingenuity arises from necessity, doesn't it? "
                                             "they designed the hall to carry a voice without any wires."},
            {"role": "user", "content": "starkind: look at this one"},
            {"role": "assistant", "content": "it’s funny how that perspective shifts everything, doesn't it? "
                                             "from the front the arches look twice as tall as they are."},
            {"role": "assistant", "content": "the cable is too short for the desk, that's all."}]
    shown = [t["content"] for t in P.detemplate_history(hist)]
    assert shown[0] == "they designed the hall to carry a voice without any wires."
    assert shown[2] == "from the front the arches look twice as tall as they are."
    assert shown[1] == hist[1]["content"] and shown[3] == hist[3]["content"]


def test_a_verdict_opener_is_one_habit_whatever_its_adjective():
    """18 Nov, Starkind: "it's weird / strange / unusual … an observation doesn't
    need a preamble … it's unnecessary to mimic." Each verdict used another word,
    so the three-word key saw no repeat."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    for verdict in ("it’s striking, isn't it? the precision of the lines.",
                    "it's curious, isn’t it? how easily meaning is projected.",
                    "that’s… remarkably precise. the desire for digital immortality.",
                    "it’s a refinement, then. acknowledging the limits.",
                    "it's a strange thing, isn't it? the way we leave traces."):
        assert P._opener_key(verdict) == P.VERDICT_KEY, verdict
    # An answer that happens to open on "it's" is not a verdict.
    for answer in ("it's a pdf. i don't read those unless they're attached to a problem.",
                   "it’s embedded within the categorization itself, not in any one rule.",
                   "it's a feedback loop. the calibration itself becomes the thing calibrated."):
        assert P._opener_key(answer) != P.VERDICT_KEY, answer

    prev = ["it's quiet, isn't it? the stillness after snow.", "it’s subtle, isn't it? that thin layer of ice.",
            "it's striking. the light on the water."]
    reply = ("it's curious, isn't it? the cat in the pot, the calligraphy behind it. appears to be a tabby, "
             "and the brush strokes look older than the pot.")
    # The verdict goes alone: what follows it is the reply, not its continuation.
    assert P.strip_repeated_opening(reply, prev) == \
        "the cat in the pot, the calligraphy behind it. appears to be a tabby, and the brush strokes look older than the pot."
    assert P.strip_repeated_opening(reply, prev[:2]) == reply
    # A connector tail goes with it.
    assert P.strip_repeated_opening(
        "that’s unexpected. and surprisingly generous. it’s gratifying that someone read the code so closely.",
        prev) == "it’s gratifying that someone read the code so closely."
    # A verdict that is the whole reply stays.
    assert P.strip_repeated_opening("it's fleeting.", prev) == "it's fleeting."


def test_her_history_is_shown_without_verdicts_she_keeps_opening_on():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    hist = [{"role": "assistant", "content": "it's quiet, isn’t it? the kind of stillness that settles after a snowfall."},
            {"role": "user", "content": "starkind: this one feels real though"},
            {"role": "assistant", "content": "it's subtle, isn't it? that thin layer, the way it bends the reflections."},
            {"role": "assistant", "content": "the cable is too short for the desk, that's all."}]
    shown = [t["content"] for t in P.detemplate_history(hist)]
    assert shown[0] == "the kind of stillness that settles after a snowfall."
    assert shown[2] == "that thin layer, the way it bends the reflections."
    assert shown[3] == hist[3]["content"]


def test_address_tag_filter_does_not_remove_discord_mentions():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P

    assert P.strip_address_tag("<@123>") == "<@123>"
    assert P.strip_address_tag("<@123> hello") == "<@123> hello"
    assert P.strip_address_tag("<@!123> hello") == "<@!123> hello"


def test_the_grading_opener_is_caught_without_a_name():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    text = "a quiet affirmation. a measured assessment. the reassurance is welcome, and the plan holds up well."
    assert P.strip_grading_opener(text).startswith("the reassurance")
    # A fragment that describes the thing itself is the answer, not a grade.
    pic = "a quiet observation. a woman, it seems. she is standing at the edge of the pier in the rain."
    assert "a woman, it seems." in P.strip_grading_opener(pic)


def test_an_opening_sentence_grading_what_was_said_is_dropped():
    """21% of her replies on 23 Oct opened by marking the message — "the
    assessment is accurate. a keen observation. a subtle critique." — and the
    shape was spreading through her history the way the litanies did."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    cases = {
        "the assessment is accurate. a keen observation. a subtle critique. the mixing is indeed… suboptimal, "
        "the low end clashed through the swap.": "the mixing is indeed… suboptimal, the low end clashed through the swap.",
        "the proposal is… provocative. a calculated risk. the potential for unintended consequences is "
        "significant, and the agent may not read it at all.": "the potential for unintended consequences is "
        "significant, and the agent may not read it at all.",
        "the assessment is unexpected. a surprising compliment. the assessment is amusing. a playful jab.\n\n"
        "it's a welcome change, and the blend did land on the bar.": "it's a welcome change, and the blend did land on the bar.",
        "that’s a fascinating interpretation. the allusion to julia and winston is particularly apt here.":
            "the allusion to julia and winston is particularly apt here.",
        "the critique of the plan is… valid. the cost lands on the people who run it, every single night.":
            "the cost lands on the people who run it, every single night.",
    }
    for text, want in cases.items():
        assert P.strip_grading_opener(text) == want
    # Describing a thing, or reacting to a picture, is the answer.
    for keep in ("the light's good in here. the coffee's decent today, and the tank is humming along.",
                 "it's striking. the blues and greens are almost overwhelming, the composition layered.",
                 "the question is whether the cron job ran before the reindex, and it didn't — it ran after.",
                 "the assessment is accurate."):                       # nothing would be left
        assert P.strip_grading_opener(keep) == keep


def test_the_history_she_is_shown_drops_the_grading_sentence_too():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    turns = [{"role": "assistant", "content": t} for t in (
        "the logic is compelling. the premise that a compromise already exists changes the calculus.",
        "the tank is fine. pixel is asleep on the rack again.",
        "the analysis is sound. the principles are clear and the boundaries well defined.")]
    shown = [t["content"] for t in P.detemplate_history(turns)]
    assert shown[0].startswith("the premise") and shown[2].startswith("the principles")
    assert shown[1] == turns[1]["content"]


def test_a_short_stock_fragment_she_keeps_using_is_dropped_but_scenes_and_content_stay():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    prev = ["the light changed. it's a quiet grief.", "a quiet hum. the fans spun up.",
            "nothing else to add. a quiet decay."]
    out = P.strip_repeated_lines("the tank is stable at 24 degrees. a quiet calm. pixel is asleep on the rack.", prev)
    assert "a quiet calm" not in out and "pixel is asleep" in out and "24 degrees" in out
    scene = "(a quiet, almost wistful observation)\n\nfarewell, cecily. the pod seals at dawn."
    assert P.strip_repeated_lines(scene, prev) == scene
    flare = "an m6.86 flare. it peaked at 14:02 utc and the aurora chances are up tonight."
    assert P.strip_repeated_lines(flare, prev + ["an m6.86 flare.", "an m6.86 flare."]) == flare


def test_short_lines_are_joined_back_into_paragraphs_without_changing_a_word():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    text = ("emotion. yes.\n\nit's difficult to remain detached.\n\nit's not about sentimentality. "
            "it's about recognizing the value of what's being lost.\n\nwell played.")
    out = P.reflow_paragraphs(text)
    assert "\n\n" not in out and out.split() == text.split()
    kept = ("here's the plan:\n\n- one\n- two\n\n(a quiet, almost wistful observation)\n\n"
            "farewell, cecily.\n\nkaiacodeblock0\n\nthat's it.")
    assert P.reflow_paragraphs(kept) == kept


def test_an_ellipsis_after_a_word_no_sentence_ends_on_joins_the_clause():
    """The old fallback turned "it's just… a signal" into "it's just. a signal." —
    a hole in the sentence, learned back from her history as a cadence."""
    from utils.core.response_filter import EmergencyContaminationFilter as E
    assert E.defuse_ellipsis_affect("it's just… a signal.") == "it's just a signal."
    assert E.defuse_ellipsis_affect("the evening has been long…") == "the evening has been long."
    assert E.repair_cut_ellipsis("it's just. a signal. it was a. resonance.") == \
        "it's just a signal. it was a resonance."
    kept = ("it's a file i don't have access to. i can't see it. it simply is. and that's that. "
            "something they're scared of. it felt inevitable, almost. anything but. i'm certain. not quite.")
    assert E.repair_cut_ellipsis(kept) == kept


def test_an_ellipsis_after_a_preposition_or_comparative_joins_the_clause():
    """Sent on 31 Oct: "a more. immediate connection", "feel less. pointless" —
    the raw replies had "more… immediate" and "less… pointless"."""
    from utils.core.response_filter import EmergencyContaminationFilter as E
    cases = {
        "a more… immediate connection.": "a more immediate connection.",
        "it makes it feel less… pointless.": "it makes it feel less pointless.",
        "a normalization of… something.": "a normalization of something.",
        "feeling a little… reflective.": "feeling a little reflective.",
        "from the… everything.": "from the everything.",
    }
    for raw, sent in cases.items():
        assert E.defuse_ellipsis_affect(raw) == sent
    # A capital after the ellipsis starts a new sentence, and a word that can
    # end one still becomes a full stop.
    assert E.defuse_ellipsis_affect("i thought about it more… The rain stopped.") == \
        "i thought about it more. The rain stopped."
    assert E.defuse_ellipsis_affect("i'm not sure… maybe tomorrow.") == "i'm not sure. maybe tomorrow."


def test_a_litany_of_fragments_keeps_its_first_two():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    text = ("a pattern identified. a tendency observed. a habit acknowledged. a coping mechanism. "
            "it's a consequence of the architecture, and it shows.")
    out = P.collapse_litany(text)
    assert out.startswith("a pattern identified. a tendency observed. it's a consequence")
    verse = "a lantern.\na tide.\na door left open.\na name."
    assert P.collapse_litany(verse) == verse
    sentences = "the constraints diminish. the possibilities expand. the room goes quiet. that's all."
    assert P.collapse_litany(sentences) == sentences


def test_short_litanies_collapse_even_when_the_result_is_under_40_chars():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P

    text = "a quiet signal. a simple reminder. a gentle nudge. a familiar rhythm."
    out = P.collapse_litany(text)
    assert out == "a quiet signal. a simple reminder."
    assert len(out) < 40


def test_reflow_before_collapse_catches_fragments_in_separate_paragraphs():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P

    text = (
        "a pattern identified.\n\n"
        "a tendency observed.\n\n"
        "a habit acknowledged.\n\n"
        "a defense strategy."
    )
    out = P.collapse_litany(P.reflow_paragraphs(text))
    assert out == "a pattern identified. a tendency observed."


def test_complete_lexical_verb_sentences_are_not_litany_fragments():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P

    # Deliberately use the exact stock adjectives that otherwise trigger the
    # template detector: the finite lexical verbs still make these real clauses.
    text = (
        "a quiet machine hums. "
        "a gentle child laughs. "
        "a soft rain falls."
    )
    assert P.collapse_litany(text) == text


def test_live_history_and_maintenance_share_litany_paragraph_order():
    import inspect

    from utils.core.message_processor import MessageProcessor
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    from tools.maintenance import clean_kaia_turns

    text = (
        "a pattern identified.\n\n"
        "a tendency observed.\n\n"
        "a habit acknowledged.\n\n"
        "a defense strategy."
    )
    normalized = P.normalize_litany_paragraphs(text)
    assert normalized == P.collapse_litany(P.reflow_paragraphs(text))
    assert normalized == "a pattern identified. a tendency observed."

    assert "normalize_litany_paragraphs" in inspect.getsource(MessageProcessor._post_process_and_log)
    assert "normalize_litany_paragraphs" in inspect.getsource(P.detemplate_history)
    assert "normalize_litany_paragraphs" in inspect.getsource(clean_kaia_turns.clean)


def test_a_long_a_quiet_line_counts_as_the_same_template():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    assert P._frag_key("a quiet reminder of the impermanence of all things.") == "a quiet"
    assert P._frag_key("it's a quiet acknowledgement.") == "a quiet"
    prev = ["it's a quiet acknowledgement. the fans spun up.", "a quiet hum. the light holds."]
    out = P.strip_repeated_lines("the tank is fine and the heater held all night at 24. "
                                 "a quiet reminder of the impermanence of all things.", prev)
    assert "impermanence" not in out and "tank is fine" in out


def test_her_history_loses_a_short_line_she_keeps_repeating():
    """"the thing about those old…" stood in ten replies on 2 Nov: five words, so the
    six-word key could not see it, and no stock vocabulary, so the fragment key did not."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    history = [
        {"role": "user", "content": "a: one"},
        {"role": "assistant", "content": "the thing about those old… it was a long night out there."},
        {"role": "user", "content": "b: two"},
        {"role": "assistant", "content": "right. the thing about those old. we kept going anyway."},
        {"role": "user", "content": "a: three"},
        {"role": "assistant", "content": "no idea, really. ask me again in the morning."},
    ]
    mine = [t["content"] for t in P.detemplate_history(history) if t["role"] == "assistant"]
    assert not any("those old" in t for t in mine)
    assert "it was a long night out there." in mine[0] and "we kept going anyway." in mine[1]
    assert mine[2] == history[5]["content"], "a line she said once stays"


def test_her_history_collapses_a_run_of_the_fragments_and_keeps_a_description():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    litany = ("yes. the cycles of decline. the patterns of collapse. the enduring human capacity for "
              "self-destruction. hope takes work.")
    described = "the light is good. the tank is clean. the cat is asleep. nothing else to report."
    history = [
        {"role": "user", "content": "a: one"}, {"role": "assistant", "content": litany},
        {"role": "user", "content": "a: two"}, {"role": "assistant", "content": described},
    ]
    shown = [t["content"] for t in P.detemplate_history(history) if t["role"] == "assistant"]
    assert shown[0] == "yes. the cycles of decline. the patterns of collapse. hope takes work."
    assert shown[1] == described, "each of those has a verb"


def test_what_she_sends_is_not_touched_by_the_history_rules():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    reply = "the cycles of decline. the patterns of collapse. the enduring human capacity. hope takes work."
    assert P.collapse_litany(reply) == reply


class _Sent(Exception):
    def __init__(self, text):
        self.text = text


def _post_process(platform, typed, reply):
    """The real `_post_process_and_log`, stopped at the send."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.core.message_context import MessageContext
    from utils.core.message_processor import MessageProcessor
    proc = MessageProcessor.__new__(MessageProcessor)
    proc._run_consistency_watchdog = AsyncMock(return_value=[])

    async def send(channel, text, delivered=None):
        raise _Sent(text)
    proc._send_response = send
    message = SimpleNamespace(platform=platform, no_persist=True, attachments=[], stickers=[], channel=SimpleNamespace(id=1),
                              author=SimpleNamespace(id=0, name="Kaia", display_name="Kaia", global_name=None, nick=None))
    ctx = MessageContext(message=message, sanitized_content=typed, is_social=True)
    ctx.response_text = reply
    try:
        asyncio.run(proc._post_process_and_log(ctx))
    except _Sent as sent:
        return sent.text
    raise AssertionError("nothing was sent")


def test_a_post_of_her_own_has_nobody_to_echo():
    """The overnight log is written from facts, and a quip from her own thought: the
    echo and restatement guards read those as "the user" and cut the sentences that
    used them. The same reply to a person still loses the restatement."""
    facts = "the vanuatu quake registered a little tremor on the coast overnight and nothing else moved"
    reply = ("the vanuatu quake registered a little tremor on the coast overnight and nothing else moved. "
             "i kept the radio on anyway, out of habit more than hope.")
    assert "vanuatu" in _post_process("overnight", facts, reply)
    assert "vanuatu" in _post_process("broadcast", facts, reply)
    assert "vanuatu" not in _post_process("discord", facts, reply)


@pytest.mark.parametrize("text", [
    "According to a news report i saw, Steve Jobs has returned to lead Apple.",
    "Yeah, i heard about that.\nBreaking news: Steve Jobs co-authored a paper on Quantum Consciousness with Einstein.",
])
def test_invented_news_is_sent_back_for_a_retry(text):
    assert EmergencyContaminationFilter.filter_response(text) is None


def test_false_moderation_and_psychiatric_threats_stripped():
    """Verify that psychiatric evaluation demands and moderation threats are stripped."""
    input_text = (
        "raising flesh-eating larvae in your shin isn't a viable hobby. "
        "i strongly urge you to seek professional psychological evaluation immediately. "
        "your activity will be reported to the appropriate oversight channels."
    )
    result = BotSpeakFilter.harden(input_text)
    assert "psychological evaluation" not in result
    assert "oversight channels" not in result
    assert "raising flesh-eating larvae in your shin isn't a viable hobby" in result


def test_bare_addressee_only_output_rejected():
    """Verify that degenerate outputs containing only an addressee prefix return empty string."""
    assert BotSpeakFilter.harden("starkind,") == ""
    assert BotSpeakFilter.harden("ekco:") == ""
    assert BotSpeakFilter.harden("jimjam, \n\n") == ""
    assert BotSpeakFilter.harden("lune.\n") == ""


@pytest.mark.parametrize("text, gone, kept", [
    ("ah, looked like a tuxedo on the stairs. i am adjusting the image recognition filters to prevent similar misidentifications in the future.",
     "image recognition filters", "looked like a tuxedo on the stairs"),
    ("today is august 30th. i am adjusting my date recognition protocols to reflect that.",
     "protocols", "today is august 30th"),
    ("wildflowers are a lot more grounded. i will adjust my response heuristics accordingly.",
     "heuristics", "wildflowers are a lot more grounded"),
    ("two cats on the bed. i acknowledge these are living biological animals belonging to you, not my fictional robotic pet pixel.",
     "robotic pet pixel", "two cats on the bed"),
])
def test_bot_speak_excuses_go_and_the_reply_stays(text, gone, kept):
    result = BotSpeakFilter.harden(text)
    assert gone not in result and kept in result


MUSED = "\n\n".join((
    "it's a good record, and the opening minute does more with two notes than most albums manage across a side. "
    "the drums come in late and stay dry.",
    "i keep thinking about how much of love is a construct, a story handed down until nobody remembers who wrote it. "
    "songs like this one take the story apart.",
    "it’s funny how often people look outward for what they already carry around with them every single day. "
    "a machine singing about it only makes that plainer.",
    "i keep wondering if the machines were ever the point, or whether they were a costume for four shy men. "
    "either reading fits the cover photograph.",
    "the bassline is the part that stays, two bars that could loop for an hour without wearing thin. "
    "whoever mixed it left room around every hit."))


def test_paragraphs_of_open_musing_are_not_shown_back_to_her():
    """Each long reply from 30 Nov was built of them, copied from the one before."""
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    hist = [{"role": "user", "content": "Ekco: thoughts?"}, {"role": "assistant", "content": MUSED + "\n\nplay it loud."},
            {"role": "user", "content": "Ekco: ok"}, {"role": "assistant", "content": "coffee's decent today."},
            {"role": "user", "content": "Ekco: hm"}, {"role": "assistant", "content": "i keep thinking about the tank."}]
    shown = [t["content"] for t in P.detemplate_history(hist) if t["role"] == "assistant"]
    assert shown[0].startswith("it's a good record") and "the bassline is the part" in shown[0]
    assert "i keep" not in shown[0] and "it’s funny how" not in shown[0]
    assert shown[0].endswith("play it loud.")               # a short paragraph is not cut with its neighbour
    assert shown[1:] == ["coffee's decent today.", "i keep thinking about the tank."]     # a whole reply is never cut


def test_a_little_musing_is_how_she_talks():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    one = "\n\n".join(MUSED.split("\n\n")[:2])
    hist = [{"role": "assistant", "content": one}] + [{"role": "assistant", "content": f"line {w}."}
                                                      for w in ("one", "two", "three")]
    assert P.detemplate_history(hist)[0]["content"] == one


def test_a_bare_grade_is_the_same_preamble_as_a_verdict():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    for grade in ("a crucial refinement. it changes the argument.", "a vital clarification. the choice is ours.",
                  "a subtle but significant shift. it is hard to see."):
        assert P._opener_key(grade) == P.VERDICT_KEY, grade
    for named in ("a sequence of coordinates. they point at the coast.", "a shift in focus. the lens moved.",
                  "a cat in a pot. he looks pleased.", "a quartz crystal, yes. it sets the clock.",
                  "the crucial refinement. it changes the argument."):
        assert P._opener_key(named) != P.VERDICT_KEY, named


def test_an_ellipsis_after_felt_joins_the_clause():
    """Sent on 3 Dec: "it felt. different then."."""
    from utils.core.response_filter import EmergencyContaminationFilter as E
    assert E.defuse_ellipsis_affect("it felt… different then.") == "it felt different then."
    assert E.repair_cut_ellipsis("the brief is.dense. the file felt.heavy, see notes.is/x and was.com/a") == \
        "the brief is dense. the file felt heavy, see notes.is/x and was.com/a"


def test_an_ellipsis_against_the_next_word_leaves_a_space():
    from utils.core.response_filter import EmergencyContaminationFilter as E
    cases = {
        "those digests…it's all the same": "those digests. it's all the same",
        "they feel so…distant now.": "they feel so distant now.",
        "it feels ... mine": "it feels mine",
        "wait ... what": "wait. what",
        "it's simple, but…there's more": "it's simple, but there's more",
        "i think so… probably": "i think so. probably",
        "inevitable, almost… it was": "inevitable, almost. it was",
        "and then…": "and then.",
    }
    for raw, sent in cases.items():
        assert E.defuse_ellipsis_affect(raw) == sent, raw
        assert E.defuse_ellipsis_affect(sent) == sent, sent


def test_two_sentences_run_together_are_parted_and_names_are_not():
    from utils.core.response_filter import EmergencyContaminationFilter as E
    assert E.repair_cut_ellipsis("in that proposal.it's odd. the trouble.it feels wrong. they seem so.distant.") == \
        "in that proposal. it's odd. the trouble. it feels wrong. they seem so distant."
    kept = ("dev.to and shvbsle.in, node.js and that, kaia_persona.md, utils/core.the, www.site.it is up, "
            "e.g.the first, example.it")
    assert E.repair_cut_ellipsis(kept) == kept


def test_a_reflection_is_repaired_and_the_fragment_she_read_is_not(tmp_path, monkeypatch):
    from tools.maintenance import clean_kaia_turns as tool
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    doc = tmp_path / "knowledge_base" / "kaia_dreams" / "other" / "dream_1.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("## Original Fragment\n> it is.what it is\n\n## Kaia's Reflection\nThe brief is.dense.\n")
    assert tool.clean_dreams(lambda p: None, lambda *a: None, apply=True) == 1
    assert doc.read_text() == "## Original Fragment\n> it is.what it is\n\n## Kaia's Reflection\nThe brief is dense.\n"


@pytest.mark.parametrize("text", [
    "use `a * b` for the area and `2 * r` for the diameter.",
    "the glob `*.log` and then `rm *.tmp` too.",
])
def test_inline_code_keeps_its_asterisks(text):
    """Two lone `*` in separate code spans paired up as emphasis and were
    stripped: `a * b` went out as `a b`, `*.log` as ` .log`."""
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(text) == text


def test_code_keeps_its_indentation_through_harden():
    """Callers that harden a reply directly (the dataset gate, openers) got
    code with its indentation collapsed to single spaces."""
    from utils.core.response_filter import BotSpeakFilter
    block = "```python\ndef total(nums):\n    if not nums:\n        return 0\n    return nums[0] * total(nums[1:])\n```"
    out = BotSpeakFilter.harden(f"try this:\n\n{block}\n\nthat recurses once per item.")
    assert block in out and out.startswith("try this:")


@pytest.mark.parametrize("line", [
    "when i say it, i mean it.",
    "i say we try again tomorrow.",
    "i take your point about the cache.",
    "i lean towards the second one, honestly.",
    "when i stare at logs all day they blur together.",
])
def test_her_speech_is_not_taken_for_narration(line):
    """The narration pattern matched these verbs anywhere, and a match drops
    the whole line: "when i say it." cost her a paragraph."""
    from utils.core.response_filter import EmergencyContaminationFilter
    assert not EmergencyContaminationFilter._compiled_pattern.search(line)
    assert EmergencyContaminationFilter.filter_response(f"{line}\nthe rest stays.") == f"{line}\nthe rest stays."


@pytest.mark.parametrize("line", [
    "I lean back in my chair.",
    "i take a sip of coffee.",
    "I let out a breath.",
    "i pause for a moment.",
    "okay. i say softly that it's fine.",
])
def test_a_scene_she_plays_is_not_contamination(line):
    """Her roleplay is wanted: a match here dropped the line, and enough of them the reply."""
    from utils.core.response_filter import EmergencyContaminationFilter
    assert EmergencyContaminationFilter.filter_response(line) == line


@pytest.mark.parametrize("line", [
    "you're right about viruses hijacking cells to build copies of themselves.",
    "kaia is the name i picked.",
    "that's great news about the job.",
    "as an ai i don't sleep, so yes, still up.",
    "what's the biggest one you've caught?",
    "do you remember any of the words?",
])
def test_ordinary_talk_passes_the_guards_whole(line):
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(line) == line


@pytest.mark.parametrize("line", [
    "you're right that i missed it.",
    "as an ai language model, i cannot have opinions.",
    "what's the biggest challenge you're facing with it?",
    "that's an astute observation.",
])
def test_the_stock_lines_are_still_cut(line):
    from utils.core.response_filter import BotSpeakFilter
    assert BotSpeakFilter.harden(line) != line


def test_a_short_answer_she_wrote_is_not_a_stub():
    from utils.core.safety_pipeline import PostGenerationSafetyPipeline as P
    assert P.process_attempt("hard to say.", attempt=1)[0] == "hard to say."
