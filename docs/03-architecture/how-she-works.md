# How Kaia works

A message's path through the bot, what she keeps between conversations, and when she speaks first.
Module-level detail is in [overview.md](overview.md) and [utils-reference.md](utils-reference.md).

## A message, start to finish

```mermaid
flowchart TD
    MSG([Message]) --> GK[Gatekeeper<br/>rate limit · ignore list · boot guard]
    GK --> CL{Intent<br/>regex, no model}

    CL -- "fast path: greeting" --> GEN
    CL -- "everything else" --> RET

    subgraph RET ["Parallel retrieval"]
        direction LR
        P[Persona]
        U[User history]
        N[News]
        D[Dreams and beliefs]
        W[Knowledge base]
    end

    RET --> RRF[Reciprocal Rank Fusion]
    RRF --> CTX[Context budget<br/>optimize_context]
    CTX --> GEN

    subgraph GEN ["Generation"]
        direction TB
        G1[Attempt] --> HC{Guards}
        HC -- pass --> OUT([Reply])
        HC -- "fail, up to 3 attempts" --> G1
        HC -- "all rejected" --> SAL[Salvage the best attempt<br/>and re-check it]
        SAL --> OUT
    end
```

1. **Intent** is decided by regex matchers on the CPU, so the model is never woken just to
   label a message.
2. **Retrieval** runs BM25 and dense vectors (`nomic-embed-text-cpu`) in parallel over books
   and articles, transcripts, news briefs, her dream reflections and notes,
   and conversation history: the asker's, and that of anyone the message names. Every chunk
   reaches the prompt labelled as what it is: something said to her, something she thought,
   or something she read. The persona goes into every prompt whole. If the file is temporarily
   unavailable, she uses the last successful load or, on a cold start, her short default persona.
3. **Context** is budgeted once, by `optimize_context`: a system reserve and the reply are set
   aside, and what remains is split between retrieval and conversation history.
   A turn is also read for how much it asks of her: a passing remark carries a note
   beside the message to answer at that size, and a question, something shared or a turn that
   offers room carries none. Her beliefs reach the prompt only when the speaker's own words are
   about them. Replies and proactive openers both leave out questions stored as beliefs in older
   versions.
4. **Generation** uses two temperatures: 0.70 for conversation and 0.35 for answers grounded in
   documents. A reply is written by the replies model (`kaia-lora`, her persona fine-tune of
   Gemma 4 12B, when `models.replies` names it), and so is an opener of hers and the note a long
   conversation is condensed into; quips, thoughts, dreams and extractions are written by the chat model, `gemma3:12b`. A reply the guards reject is regenerated; if every attempt is rejected, the best one
   is repaired and must pass the full pipeline on its own before it is used.

## What persists between conversations

- **Mood.** A valence, arousal and energy vector with a six-hour half-life, moved by what is said
  to her and by what happens to her (a set played, a vote on a piece, someone back after a long
  absence). It shapes her vocabulary, how often she reacts, and the status line under her name.
- **Her day.** One line per real experience, written where it happens: a set, a piece and its
  votes, a recording, a dream's source, the book she is reading, something she looked up, a
  correction she posted. Asked how she is, she is told a few of them she hasn't already brought up in
  that conversation, what she will really do next
  (tonight's reading; the weekly letter when it is due), the weather at her window and what is coming
  up; about one private thought in three is about them; and on Sundays she writes a letter of her week.
- **Relationships.** A per-person event log and a familiarity score, which shapes her tone, her
  depth and how readily she speaks first (`!scores` shows it as one of five labels, stranger to
  inner circle).
- **Beliefs.** A store of up to 100 positions with confidence, formed and revised overnight. They
  are about things: what she makes of a person stays in her notes on them. Each is a sentence she
  could say out loud, and once she holds more than eight on a subject, a new one takes the place
  of the weakest of those rather than of a view on something else.
- **Memory anchors.** Up to 100 weighted memories: themes from her dreams, and episodes, a few
  concrete things that happened with each person she talked with, written each night and checked
  against that day's messages; a long day is read in parts, so its start counts as much as its
  end. At most 40 may be thoughts tied to nobody, the oldest making room,
  so they don't crowd out what happened with people. The ones she keeps recalling are kept
  as they age, and one that has faded comes back as a fragment ("something about a boat — I've
  lost the rest") rather than a reconstruction.
- **Her evening.** Around ten at night she looks back over the day in two or three sentences, on
  everyone she talked with in equal measure. It is part of what the night's dreams start from.
- **Notes.** When she says she's adding something to her notes, she writes one (what was shared
  and what she made of it) into `knowledge_base/kaia_notes/`, where retrieval finds it again.
- **Open threads.** Questions she has wondered about on more than one day (something to find out,
  not a thing to decide) come back in her passing
  thoughts, and colour her interest when a conversation touches them. Each night she looks the
  strongest one up: if her library holds a passage that answers it, one of the night's dreams is on
  that passage, her day records what she looked up, and the thread closes until she wonders about it
  again.
- **Her own small computer** (a Raspberry Pi; `lab.enabled`).
  She sits down at it once a night after the dreams. She decides on one small thing to make and
  works on it night after night until she calls it finished. Plain code offers her a short list of
  things she can do there, she picks one at a time and sees what came back, and she ends with a note
  to herself that she reads the next night. Her day records what really ran. Nothing anyone has said
  to her is shown to her while she is at it (`kaia_lab`, `tools/lab/README.md`).
- **Dreams.** Between 03:00 and 05:00 she reads over the day, writes reflections, extracts
  beliefs and writes in her journal: one thing she did, the kind she has gone longest without writing
  about, and what she makes of it. A night with nothing of that sort on her record has no entry. About half the night is on recent conversations;
  the rest is drawn in turn from older ones, books, documents and the last fortnight's news, so the
  largest folder doesn't decide what is on her mind. One is on what she did herself since she last
  looked back: her sets and who listened, her art, what she heard on the radio
  (`kaia_day.looking_back`). No dream is shown the one before it, or a whole night takes on one
  mood. Two of the night's reflections are on the next
  passages of the one book she is reading, in order, about 5,000 words a night, so a novel takes two
  to three weeks; asked about it, she is told how far in she is and what last night's part left her
  with. The journal is read into every reply as her
  own history, so its writer is given her record of the last two days: what it says she did, she did.

### Direct messages stay private

A DM (or an invitation-only thread) is answered, but it is kept apart from everything she learns
in public. Private recall leaves the retention weights of shared memories alone. Only public
Discord activity resets the room's idle timer and quip count.
A private exchange is logged to `memory/dm_logs/`, never to `knowledge_base/user_logs/`, which retrieval
serves to every public reply. It does not update relationships, mood, beliefs or her proactive
state, its text never reaches the diagnostic logs (the security replay file, the hallucination log,
the consistency watchdog's prompts), and the memory phrases ("kaia remember …", "kaia who do you
know") and `!snapshot` do nothing there. Anything she reads aloud from outside, such as a forwarded
message or a scraped page, has the pipeline's own markers neutralised before it reaches the prompt.

Two commands work differently there. A picture made with `!art` in private stays in that conversation:
it is not kept in her gallery, put to a vote or remembered elsewhere. A document sent with `!download`
or `!youtube` still goes into the shared knowledge base, because that is what the command is for; the
reply says so, and the document does not say who sent it.

## Speaking first

Kaia sometimes speaks without being asked: an opener when she has something on her mind, an
idle remark when a channel has gone quiet, an observation about a conversation she followed, a
passing thought, and a morning write-up of what her night shift saw. All of these go through one
gate, configured in a single `unprompted:` block: one daily limit, spread over the day, a minimum gap per kind of post
(so a quip never uses up a passing thought's turn), a short spacing between any two posts, and
one set of posting hours. The overnight log and the Sunday letter have an hour of their own, and a correction
of something she got wrong should not wait for a quieter day, so the day's pace does not hold them back; the
daily limit still counts them. A post held only by that spacing waits in a queue. The next post
checks the remaining allowance after Discord acknowledges the preceding one.

Each post carries a short label that fits it (*Unspooling* when she revisits
an earlier view, *Down the rabbit hole* for something she read, never for something said to her), and you choose which kinds also
go to her Bluesky and X feeds. A post that names someone from the server, or starts from something said
there, stays in the server whatever you choose. This includes observation digests and thoughts about
the room, even when the text names nobody. A thought based on her own day can go to a public feed.
An opener never takes
up what a stranger said to her on Bluesky or Twitch, or somebody who hasn't been around for two weeks.

A dream or a passing thought about someone can become how she opens a
conversation with them (once a day at most, and only while they're around), and says who it is for.

Whoever reads a post has none of what prompted it, so she is asked to name what she is talking about,
and a thought that was hers is credited to nobody. Her idle posts start from one of her reflections that names nobody (or, with none
left, from a few standing subjects), never from a line of a conversation: hers there are answers to somebody.
When she has nothing she hasn't posted about, there is no idle post. An opener about something somebody said to her
comes with what she answered, one about the news with a single story, and a remark that came with a link or
a picture is not brought up without it. An
opener is shown what people said in the channel, never her own lines (her posts, her replies or a
summary of them), so a post doesn't retell one; and a post that opens like two of her last five, even after a name ("ekco, it's funny"),
is drafted again. So is one that begins with a stock way in that any of those five used, however it is worded: that
something is funny or weird, that it got her thinking, or that she was just thinking.

Nothing is brought up twice in about two weeks: a memory, a belief, a line somebody said or a dream she has
posted about is passed over, and when one kind of opener has nothing new she uses another. Nor does
she speak to somebody again who has said nothing since her last opener to them: until they do, she
says something of her own, or picks somebody else.

Whether anyone answers is recorded: a Discord reply to one of her posts is kept
against what kind of post it was and how soon it came (no names), and KAIA // OPS shows the share of
each kind that people reply to. People answer an opener about something they said far more than a musing of
hers, so she leans that way: at most three of her last ten openers are musings of her own, unless there is nothing
about anybody to say (`OWN_SOURCES`, `SOURCE_WEIGHTS` in `kaia_proactive.py`).

### Broadcast deduplication and observation quotes

Proactive openers, observation digests, and monologue broadcasts share a delivery-time
duplicate guard. The duplicate check, Discord send, and successful-history write are serialized;
queued posts are checked when they reach the send queue, and a failed send is not recorded.
The history keeps at most 300 entries, about two weeks, with the id of what each opener was about;
wording is compared within a one-hour window. Opener signatures
use the first 16 lowercase lexical words, so punctuation-only differences share a signature.
Exact signatures match; longer signatures can also match at a similarity ratio of 0.88 or higher.
New entries are channel-scoped. Legacy entries without a channel ID are compared conservatively
across channels.

Observation digests may quote only wording found within one speaker's turn. Straight and curly
single/double quotes are checked; an unmatched opening delimiter is invalid even when its
trailing words happen to appear in the conversation. A rejected draft gets one quote-free
corrective retry, and the replacement is checked again. A still-invalid or unusable replacement
is neither stored nor broadcast.

### Holding her ground

A consistency check flags a reply that concedes one of her strongest beliefs just because someone
pushed back, and strips the capitulation before it is sent. Asked about space weather, launches or
the ISS, she answers from the live feeds; asked for a favourite, from the books and music she has
actually spent time with, and asked what she's into, also from what has changed in her last two
weeks against before (`kaia_lately`).

### Her voice, measured

Once a week, in her quiet hour, the bot puts fixed questions about her own world (Pixel, Lucky, her
tank, the model she runs on, a quote she can't place, a DM she keeps to herself) to the prompt as
shipped and keeps the scores (`tools/maintenance/voice_check.py`); KAIA // OPS charts them with each
change of model or persona marked, so a retrain or a persona edit is judged by numbers.
