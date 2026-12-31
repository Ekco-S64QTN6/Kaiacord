# The intelligence layer

Everything between receiving a message and sending a reply: intent matching, context budgeting,
enrichment, generation and the guards on the way out.

> There is no classification model. Intent is matched by regex only. Do not add a model pass
> without also consuming its result.

## Architecture

```mermaid
flowchart TD
    MP[MessageProcessor] --> IF[kaia_intelligence.py facade]
    IF --> IC[intent_classifier.py]
    IF --> CO[context_optimizer.py]
    IF --> CE[context_enricher.py]

    CE --> URL[URL fetching]
    CE --> AT[Attachments]

    IC --> RX[Regex matchers, CPU, no model]
```

### 1. Intent matching (`intent_classifier.py`)

`IntentParser.fast_parse` labels the message with regex before any retrieval or inference:
greeting, command, recap, diagnostic, dream recall. It returns an `Intent`
(`context_optimizer.Intent`), or None, which steers the retrieval strategy and the prompt.

"A summary", "an update" or "what's happening" is a recap only when it is about the chat
(`recap.about_the_chat`): "a summary of report.pdf" asks for the document, and "an update on linux"
for neither. How a recap is read is in [Retrieval](rag-system.md).

There is no second pass and no auxiliary model. A high-confidence
`SOCIAL_GREETING` or `COMMAND_EXECUTION` takes the **Adaptive Skip** path in
`MessageProcessor.process`, which bypasses RAG entirely; everything else goes
through the full pipeline.

**The skip declines when the message is a reply carrying a quoted post.** `fast_parse` sees
only the text after `[USER_MESSAGE]`, so a reply that is just "Kaia" would look like a greeting.
A one-word body on a reply points at the quote, and the quote is what the turn is about, so both
gates (`_perform_classification`'s early return and `_retrieve_and_generate`'s bypass) check
`ctx.parent_context` and send it through retrieval.

**A check-in is answered from her own state.** "How are you" or "status kaia" and nothing more
(`kaia_day.is_check_in`) takes the full prompt, with her mood, the hour and her day, but searches
nothing: a search finds the last check-in, and her answer to it comes back word for word. For the
same reason she is shown only the conversation they are in (`asked_before`), and not her journal. One that asks anything
else as well is searched for the rest of it.

**A line about her is put to her as "you".** Somebody telling her what others say ("a friend asked
if she's lying") writes "she" and means Kaia, and the model answers in the person a sentence is
written in: it talked about her as somebody else, and a note beside the message did not change
that. `whos_who.to_her` rewords the line in the prompt when it is clearly about her; what is kept
is what they typed.

### 2. Context budgeting (`context_optimizer.py`)

Allocates the context window (`performance.max_context_tokens`) between the persona, retrieved
context and history. Lower-ranked retrieval and older history are pruned first; the persona is
never truncated.

The `gemma3:12b` split is `persona 0.10 / rag 0.40 / history 0.45 / system 0.05`, which leaves
history enough room to recall the day before. `kaia-lora` takes the same split
(`ratio_model`): its training prompts were built with it.

No turn gets more than the model is served with (`max_context_tokens`), a summary included. When little is
left, retrieval and history share it and the log says so (`[TOKEN_BUDGET]`).

`optimize_context` is the only token budget in the path. A post-assembly clamp does not work: a
words-to-tokens ratio is per turn and depends on the content, so every version of one overshoots
and cuts history that fits. The real count is logged as `[TOKEN_DEBUG]`; if replies hit the
ceiling, the levers are `max_response_tokens` and the system prompt's size.

Before the budget, all but the last two of her own posts that nobody answered are left out of the
history (`answered_line.fewer_posts`): on a quiet day they are most of it. Lines are cut in place, so
what is left keeps its order. The result names the files whose passages fitted (`sources`): only
those count as behind the reply, for the temperature, the self-check and her need for a good
subject. "I can't find that file" has nothing behind it.

`KaiaRAG` keeps one retrieval per channel in `_last_retrieval_results`, overwritten by the next
message. `utils/infrastructure/monitoring/retrieval_trace.py` keeps a short ring buffer beside it:
`!explain back 3` reads the retrieval three before the latest, `!explain 3` opens the third source
of the latest, and bare `!explain` reads the live cache. It stays in memory on purpose: traces
quote corpus text and user messages, which on disk would be user content nobody prunes.

### 3. Content enrichment (`context_enricher.py`)

Appends reply context, embeds, attachments and scraped pages to the message.

Everything it adds is wrapped in a labelled block (`[LINKED_WEB_CONTENT]`,
`[ATTACHED_EMBED_CONTEXT]`, …). A check asking what the user actually said must read
`sanitizer.user_authored_text()`, not `sanitized_content`, or a one-word caption on a link looks
like a two-hundred-word message.

**A linked page goes ahead of the message in the prompt** (`sanitizer.page_first`). She answers
what she read last: with a long page after their words, she replied to the page and not to the
person, and spoke of herself as "she" when the page did.

**What a link says is read by `link_readers.py`.** X, Bluesky and YouTube answer an ordinary fetch with
an empty shell, so a post is asked for by its number instead: X from the public FxTwitter API and then
X's own oEmbed, Bluesky from its public API. A YouTube page gives its title, channel, length and
description, and says the video itself was not watched. Any other page gives its article. A page with
almost no text counts as not loaded, and she is told so. A link Discord already shows as a picture is
left to the picture. The log says how much was read (`[links] read …`). The page itself is read in a
disposable child process (`html_worker.py`): 10 seconds of processor time, 512 MiB, two at a time. A
page past those limits counts as unread, and the log says so. `!download` uses the same worker with a
larger allowance (45 seconds, 1 GiB).

**PDF links are parsed in a disposable child process.** The response is capped at 2 MB;
the worker enforces a 256 MiB address-space limit, a 3-second CPU limit, a 5-second wall
timeout, a 20-page limit, and a 16,000-character text budget. One PDF worker runs at a time per bot
process (`pdf_worker.PDF_MAX_CONCURRENT_WORKERS`), shared with `!download`, the indexer and the
dream; a chat link waits no more than one second for the slot, then extraction fails closed.
Parser errors, timeouts, unsupported resource-limit platforms, and saturated queues
return no PDF text; untrusted PDFs are never parsed in the bot process.

**A thread's first post** is given as `[THREAD_START]` beside the post being answered, when the two
differ (`message_processor.unwrap_thread`).

**Attached text** reaches the prompt as an `[ATTACHED_FILE_CONTEXT]` block. It is scaffolding, never
the user's words; nothing in the file can end or forge a block, and a file that could not be read
says `Contents unknown`.

**Pictures** go inline to the replies model on the user message, from the message's attachments and the
images it links (`image_links.vision_sources`), scaled off the event loop to about 896 × 896 pixels
whatever their shape (a small one is enlarged, up to four times: Gemma 4 sees it at the size it comes): at most four a turn,
10 MiB and 20 megapixels each, with redirects off and every hop checked again. With none of its own,
a message gets the picture in the message it replies to, or the speaker's last one: up to fifteen
minutes old for "look at this", a day for "that photo", never for "can you see why"
(`earlier_picture_reach`). The text beside them says which of these it was, and she is asked to name only what she can make out.

**What is kept is what the person typed** (`sanitizer.summarize_link_context`). In channel memory and
the logs, an added block becomes a fixed citation (`[shared link: <host>]`, `[shared image]`), never a
page title or a file name. `sanitize_prompt`'s 2,000-character cap applies to the typed text only.

#### Notes beside the message

Guidance about one turn is put beside the user message, where she reads it. In the system prompt it
is followed less, and it breaks the cached prefix. Each note has one owner, reads only the speaker's
own words, and is left out when it has nothing to report:

| Note | Module | When |
|:--|:--|:--|
| How long to be | `turn_shape.py` | A passing remark or a social check-in gets "a line or two"; a question, something shared or anything offering room gets no note. No other module gives length advice |
| How she is | `kaia_day.status_note` | "How are you", "status kaia" and nothing more: one note says it wants a line or two and gives her real day. With a second and third note beside it she passed her day over and made one up. In a longer message only the day is given |
| What she can't see or place | `grounding_notes.py` | No picture loaded, a quote she can't attribute, when someone was last seen, a link that gave no page, her name, her DMs, her having no body |
| What she has nothing on | `unknown_subject.py` | Nothing she was given mentions what she is asked about |
| Which line of hers they are answering | `answered_line.py` | A Discord reply to something she said. When it is an earlier line, her other posts nobody answered are left out of that turn's history, retrieval looks the line up too, and the turn is kept with the line it answered |
| The picture is the subject | `grounding_notes.shown_picture_note` | A picture sent with nothing but "thoughts?" or her name; only the last exchange is shown above it |
| What her post was about | `kaia_proactive.what_started` | An answer to one of her openers: the thing it started from, with who said it and when |
| A clipped follow-up | `followup_note.py` | "do me next", "huh?": tied to the line it replies to, or with no reply to the last one said |
| What they told her | `told_note.py` | Asked about somebody's life, the lines that person said nearest the question. Words they quoted keep their speaker |
| A document she was given | `meant_document.py` | "did you read that podcast transcript?": which one is meant comes from the message (one word of its title is enough: "the lighthouse podcast"), then from what the room spoke of, then from the newest; it is read whole and she is told she has it. When two fit, she is given both names to ask with. A name that fits none she has is never taken for the newest. A file's name typed alone counts too |
| A belief | `belief_recall.py` | Only when the message is about it; narrow on purpose |
| Her apartment | `kaia_home.py` | A message that mentions the tank, Pixel, the sign, the coffee |
| Her commands | `commands_note.py` | A turn that names one, from the command registry |

A reply to a line of hers (`ctx.replies_to_her`) is conversation, not a quote to place, and a reply to
one of her unprompted posts is addressed to her. The CORE RULES block stays in the system prompt as
well: without it she claims to be other model families.

### 4. Generation and salvage (`message_processor.py`)

`_generate_with_retries` runs up to `generation.max_retry_attempts` passes (3 by default). A
rejected attempt is not discarded: the text is kept, its ellipsis cadence defused with
`EmergencyContaminationFilter.defuse_ellipsis_affect`, and the **full pipeline is run again** on
the result. Salvaged text is used only if it passes on its own merits, so exhausting the retries
does not mean saying nothing. An ellipsis cadence too mild to reject
(`ELLIPSIS_REJECT_AFFECT`) is repaired in place without a retry.

`base_temperature` (0.70) is for conversation and `rag_temperature` (0.35) for reference material or
what someone told her: `is_grounded` keys on where the text came from, not on how it was found.
`generation.repeat_penalty` applies to what she writes (`gpu_manager.voice_sampling`), never to JSON
extraction or exact recall.

The persona is the start of every prompt and does not change between turns (`prompt_prefix.py`), so
Ollama reuses its cache; anything put ahead of it is read again on every reply. What follows it, and
her own lines in the history, are shown without em dashes (`undash`), which she otherwise copies.

### 5. Keeping the model loaded

Loads the model of her replies (`models.replies`, else `models.chat`) before the first message, and
reloads it if an external process evicts it. When the two are
different models, it is loaded back once other work (a quip, a thought, the dreams) has been
quiet for 30 s, so a reply does not wait for the swap
(`prompt_prefix.after_model_use`). All Ollama calls go through `gpu_memory_manager`
with a `GPUTaskPriority`, which is logged but does not reorder anything: the
semaphore is first come, first served, so a chat turn queued behind a dream waits
for it. See [`gpu-management.md`](gpu-management.md).

### 6. Output guards (`safety_pipeline.py`, `response_filter.py`)

Prompt echoes, roleplay artefacts, fabricated citations, sycophancy, bot-speak,
restatement of the user, and stale clock times are removed before delivery.

There are three excision shapes, and using the wrong one damages the reply:

| Mode | Offence | Action |
|:--|:--|:--|
| `clause` | a prefix on real content (`"you're right; <substance>"`) | excise the clause, keep the substance |
| `sentence` | the whole sentence is the artefact | drop it |
| substring | a span inside a clause | usually **wrong**: the span carries the grammar |

A guard that cuts inside a sentence must call `response_filter.excision_broke_grammar(before,
after)` and keep the original when it returns True; otherwise a cut leaves fragments such as
`the is… concerning.`

**No guard may empty a good response.** An empty return costs a full regeneration.

**Her recent replies are the next reply's template.** What she sees of her own history goes through
`detemplate_history`: repeated lines and openers, grading sentences, stock fragments, litanies,
musing paragraphs, greetings and address tags are left out. What she sends goes through the matching
filters, in one order (`normalize_litany_paragraphs`). `tools/maintenance/clean_kaia_turns.py` applies the same
filters to her turns in the logs, so retrieval does not bring back what the history leaves out. It
never touches a person's lines, and it refuses to run while the bot is up.

**A long conversation is condensed, not cut** (`history_summary.py`). When a channel's memory is nearly
full, its oldest turns become one note that keeps who said what: every line it is made from carries its
speaker, and hers are "you". The note never goes through the output guards, which are for what she says.

**A person goes by the pronouns they gave** (`people.pronouns`), and by "they" when they gave none
(`pronouns.correct`). It acts only on a reply about exactly one member of the server, with nobody else in
it the word could mean.

**Code is left alone from the draft to the message** (`code_blocks.py`). A fence that names a language
is code however little of it looks like it.

**A guard's log line is private in a private turn.** The text it cut is wrapped in
`private_turn.text(...)`, so a DM never reaches the log.

**Her roleplay is wanted.** Scenes, in-character crises, fictional telemetry and sci-fi framing
are on purpose, and no guard may police them. A guard is added or widened only on a real user's
report that the behaviour was wrong (`CLAUDE.md` §5).

### 7. What is kept, and when

**A thing is said when it is sent.** A reply in parts is recorded up to the part that failed. One for a
platform is a draft until the platform took it (`messaging.was_sent`), and a post that waits in the
queue changes nothing until it is out (`unprompted.speak(on_sent=…)`): a topic is not used up, and
nobody is on record as answered, by something nobody saw.

**What came of people talking stays where they talked.** An anchor, a belief, a growth event or an
opener that began in a conversation carries `from_talk` and is kept out of public feeds. One with no
mark is treated as if it had it.

### 8. Logging and monitoring

Every feature here is wrapped so that it can never break the reply. The handler calls
`swallowed(exc)` (`utils/infrastructure/logging/swallowed.py`), which writes the first failure of each
kind at each place as a `[left out]` warning and counts the rest. Without it, a note that raised on
every turn would look the same as one with nothing to say.

Cognitive actions (monologues, dream summaries, belief shifts, memory anchors, scraper runs,
proactive triggers, mood changes) are logged at `INFO` or `WARNING` so they reach the dashboard. Message and response-time
counters are written to `memory/stats.json`.

Test runs write to `logs/kaiacord.test.log`, and `memory/` telemetry is
suffixed `.test`, so fixtures are never mistaken for production incidents.

## Interaction flow

1. **Gatekeeper:** rate limit and safety check.
2. **Match:** an `Intent` by regex; high-confidence greetings skip retrieval, unless the message
   quotes a post; so does a check-in, which keeps the rest of the prompt.
3. **Enrich:** reply context, URLs, attachments.
4. **Retrieve:** `KaiaRAG`, hybrid BM25 + vector with RRF, scoped to the asker and anyone the
   message names; each chunk is labelled by what it is (her conversation, her dream, her note, a
   document); see [Retrieval](rag-system.md).
5. **Budget:** `optimize_context`.
6. **Generate:** up to 3 passes with salvage, on the replies model (`models.replies`; `models.pictures` when a picture came with the message; or the chat
   model when unset); a post of her own (`broadcast`, `overnight`, `letter`) on the chat model.
7. **Filter:** the guards above, then send.

## See also

- [Retrieval](rag-system.md): the indices and what is excluded from them
- [GPU and VRAM](gpu-management.md): the VRAM budget and task priorities
- `CLAUDE.md` §5–6: the cognitive pipeline's rules and the table of model call paths
