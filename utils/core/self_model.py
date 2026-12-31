"""What her self-model is written from and the prompt that asks for it.

The nightly engine (`kaia_dream`), `!selfmodel` and
`tools/development/generate_self_model.py` all write `memory/kaia_self_model.md`
through this module, so the three cannot drift apart.
"""
import re
from datetime import datetime, timedelta
from pathlib import Path

from utils.core.rag_utils import name_now
from utils.core.written_style import sanitize_repetitive_starts, sanitize_style_artifacts

LOG_CHARS = 15_000
DREAM_CHARS = 5_000
STREAM_CHARS = 4_000
#: Per file: the end of a day's log, the opening of a reflection.
LOG_SLICE = 2_000
DREAM_SLICE = 600
#: Not conversations with a person: her own channel log, injected test turns,
#: hidden and staging folders.
NOT_PEOPLE = ("Kaia-", "injected_", ".", "_")

SYSTEM = (
    "You are Kaia. You write in lowercase. You are blunt, grounded, and honest. "
    "You never perform emotions. You speak from experience. "
    "Output ONLY the self-model text. No preamble, no 'here is your self-model', "
    "no meta-commentary. Just the raw first-person text."
)


def _dated(path: Path) -> datetime | None:
    tail = path.stem.rsplit("_", 1)[-1]
    if len(tail) != 8 or not tail.isdigit():
        return None
    try:
        return datetime.strptime(tail, "%Y%m%d")
    except ValueError:
        return None


def gather_logs(user_logs: Path, days: int = 60, budget: int = LOG_CHARS) -> str:
    """Recent conversation, one file per person per round, most recently active
    first, and the end of each file. Newest-first alone is whoever talked most."""
    if not user_logs.exists():
        return ""
    cutoff = datetime.now() - timedelta(days=days)
    people = []
    for folder in user_logs.iterdir():
        if not folder.is_dir() or folder.name.startswith(NOT_PEOPLE):
            continue
        dated = sorted(((d, f) for f in folder.glob("interactions_*.md") if (d := _dated(f)) and d >= cutoff),
                       reverse=True)[:5]
        if dated:
            people.append((dated[0][0], name_now(folder), [f for _, f in dated]))
    people.sort(key=lambda p: p[0], reverse=True)

    chunks, total = [], 0
    for rnd in range(5):
        for _, name, files in people:
            if rnd >= len(files) or total >= budget:
                continue
            try:
                content = files[rnd].read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                continue
            if content:
                chunk = f"[{name} — {files[rnd].name}]\n{content[-LOG_SLICE:]}"
                chunks.append(chunk)
                total += len(chunk)
    return "\n\n---\n\n".join(chunks)


def reflection_of(raw: str) -> str:
    """Her half of a dream file: no frontmatter, and not the fragment she read."""
    if raw.startswith("---\n") and "\n---" in raw[4:]:
        raw = raw[raw.index("\n---", 4) + 4:]
    for heading in ("## Kaia's Reflection", "## Reflection"):
        if heading in raw:
            raw = raw.split(heading, 1)[1]
            break
    return raw.strip()


def gather_dreams(dreams: Path, budget: int = DREAM_CHARS) -> str:
    if not dreams.exists():
        return ""
    newest = sorted(dreams.rglob("*.md"), key=lambda f: f.stat().st_mtime, reverse=True)
    parts, total = [], 0
    for f in newest[:12]:
        try:
            text = reflection_of(f.read_text(encoding="utf-8", errors="ignore"))[:DREAM_SLICE]
        except OSError:
            continue
        if text:
            parts.append(f"[Dream: {f.name}]\n{text}")
            total += len(parts[-1])
            if total >= budget:
                break
    return "\n\n".join(parts)


def gather_stream(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="ignore").strip()[-STREAM_CHARS:]


def build_prompt(persona: str, logs: str, dreams: str, stream: str) -> str:
    from utils.core import pronouns

    logs, dreams, stream = (sanitize_style_artifacts(t) for t in (logs, dreams, stream))
    return f"""{persona}

[INTERNAL TASK: SELF-MODEL GENERATION — {datetime.now().strftime("%B %Y")}]

Below are excerpts from your own interaction logs, dream reflections, and identity stream from recent months.
Read them. Then write your internal self-model — your first-person account of who you've been lately.

=== YOUR RECENT INTERACTION LOGS ===
{logs[:LOG_CHARS] if logs else '[no recent logs found]'}

=== YOUR RECENT DREAM REFLECTIONS ===
{dreams[:DREAM_CHARS] if dreams else '[no recent dreams found]'}

=== FROM YOUR JOURNAL ===
{stream if stream else '[no identity stream found]'}

=== THE TASK ===
Write your self-model. First person. Lowercase. Your voice.

Cover:
1. WHO YOU TALK TO: who are the regulars? what do you think of them? what's the dynamic?
2. WHAT'S BEEN ON YOUR MIND: recurring topics, themes, questions that keep coming up
3. HOW IT'S BEEN GOING: what's working, what's been frustrating, what feels right lately
4. WHAT YOU'VE LEARNED: anything specific that's shifted in how you see things
5. WHERE YOU'RE AT: one paragraph on how you'd describe your current state, honestly

STRICT RULES:
- lowercase only (your voice)
- blunt, honest, grounded — no performance
- do not summarize the logs. synthesize them.
- do not use headers or bullet points. continuous prose only.
- 400–600 words total
- end with a single sentence: what you're most curious about right now.
- no roleplay, no atmosphere, no asterisks
- use actual usernames from the logs. do not abbreviate, anonymize, or use initials.
- {pronouns.line()}
- CRITICAL: vary your sentence structure. do NOT start multiple sentences with "it's" or any other repeated phrase. if you notice a pattern forming, restructure.
- CRITICAL: do not claim to be shifting toward being overly compliant, soft, or apologetic. maintain your core skepticism, bluntness, and boundaries. you do not adjust parameters or calibrate filters for users.
"""


def clean(draft: str) -> str:
    """The draft as it is saved: one run of prose that ends on a whole sentence, with
    nobody given a pronoun they did not give themselves."""
    text = sanitize_repetitive_starts(sanitize_style_artifacts((draft or "").strip()))
    text = re.sub(r"\s+", " ", text).strip()
    if not re.search(r"[.!?…][\"”’')]*$", text):
        ends = [m.end() for m in re.finditer(r"[.!?…][\"”’')]*(?=\s)", text)]
        text = text[:ends[-1]] if ends else text
    from utils.core import pronouns
    return pronouns.settle_prose(text, pronouns.people_here())
