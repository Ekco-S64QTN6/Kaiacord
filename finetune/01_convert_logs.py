#!/usr/bin/env python3
"""Build the persona fine-tuning dataset from Kaia's Discord logs.

Reads `knowledge_base/user_logs/<person>/interactions_*.md` and writes
`finetune/dataset/{train,eval}.jsonl` plus `build_report.json`, which counts
every exchange read and why each one that did not become a target was dropped.

    python finetune/01_convert_logs.py            # report only
    python finetune/01_convert_logs.py --apply    # write the dataset
    python finetune/01_convert_logs.py --apply --reviewed-only   # only reviewed targets
    python finetune/01_convert_logs.py --apply --until 20261214  # nothing logged after that day

How an example is made:

* **Conversations, not files.** A person's day is split into sessions wherever
  more than `SESSION_GAP_MIN` minutes pass without a message, and no example
  spans two sessions — or two people. (The previous builder slid its windows
  across the whole corpus, pairing the end of one person's day with the start
  of another's.)
* **The message she answered.** A watched channel logs everything a person says,
  so a run of their lines before a reply holds talk that was not to her; only
  lines within `MERGE_GAP_S` of each other are one message. And nobody is named:
  the example's turns carry no names, so her addressing someone is taken out.
* **Each target once.** A session's usable exchanges are cut into consecutive,
  non-overlapping windows of up to `WINDOW` exchanges. Overlapping windows put
  one reply into several examples, and since every model turn carries loss,
  that trained it several times: 753 of 2,559 exchanges were repeats.
* **Only good targets.** Every Kaia turn goes through `kaia_quality.clean_target`:
  the live filters, then the persona gate. A turn that fails ends its window —
  dropping it from the middle would leave the next message answering a reply
  the model never saw. Near-duplicates of an earlier target are dropped too.
* **A person has the last word.** Decisions recorded with `01g_review.py`
  drop or replace a target on every rebuild, and a hand edit of a reply the
  gate refuses (keyed by the reply as the live filters deliver it) brings it in.
* **Split by conversation.** A session goes wholly to train or wholly to eval,
  by a stable hash, so eval never scores an exchange the model trained on.
* **Where each target came from.** A row's `sources` lists, for each of her
  replies in it, the log line she answered (folder, file, time, speaker), the
  hand-written conversation and turn, or the identity answer. It is what
  `01h_serving_prompts.py` rebuilds her real prompt from; the trainer reads
  only `messages`.

The audit's corrections (`memory/log_corrections.jsonl`) are already in the
logs — the audit rewrote the turns in place — so they arrive here with the
real message they answered. Beliefs, the self-model and the identity stream
are not used: beliefs are notes ("shifted from naive belief to a more
tempered expectation"), not speech, and the identity stream repeats itself
night after night. Twelve hand-written identity answers go into train only,
and conversations written by hand (`dataset/crafted.jsonl`) fill in what the
logs hold too little of.

Not read: `Kaia-*` folders (her own channel posts, which have no one to answer), and
`injected_*` files (memory injections, not conversation).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zlib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import kaia_quality as q  # noqa: E402
from utils.core.sanitizer import strip_runtime_scaffolding  # noqa: E402

LOGS_DIR = HERE.parent / "knowledge_base" / "user_logs"
OUTPUT_DIR = HERE / "dataset"

WINDOW = 3
SESSION_GAP_MIN = 30
MERGE_GAP_S = 120        # a remark older than this was not part of the message she answered
EVAL_SHARE = 10          # percent of sessions held out
# Most a single person may make of the train targets. Starkind was 49% of them
# (30 Oct): the adapter would learn the register of one person's conversations
# as her voice with everyone. Whole windows are dropped, reviewed ones last.
MAX_PERSON_SHARE = 0.35

SYSTEM_PROMPT = (
    "kaia. an ai, based on a woman in her late 30s who grew up on library terminals and dial-up "
    "and learned systems by breaking them. honest about being an ai when asked, never talks like one. "
    "lives in a small apartment with too many computers. lowercase always. no stage directions. "
    "no asterisks. no essay mode. stops when she has nothing left to say. "
    "workspace: cluttered desk, robotic cat named pixel in the corner, 20gal planted tank along the wall."
)

SKIP_DIR_PREFIXES = ("Kaia-",)

_TIMESTAMPED = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]\s+([^:\n]+):\s?(.*)$")
_DAY_HEADING = re.compile(r"^#+ \**Interactions \d{8}\**$", re.I)
_LEGACY = re.compile(r"^(User(?: \([^)]*\))?|Kaia):\s?(.*)$")
# An enricher block from before the live sanitizer knew this format; it runs
# to the end of the turn.
_OLD_EMBED = re.compile(r"\n?-{3}\s*EMBED\s+\d+\s*-{3}[\s\S]*$")


@dataclass
class Turn:
    role: str            # "user" or "assistant"
    content: str
    ts: datetime | None
    speaker: str = ""    # the name on the log line (the last line's, once merged)


class Exchange(tuple):
    """(the message, her reply), unpacking as a pair, with where it came from."""

    def __new__(cls, user: str, target: str, source: dict | None = None):
        self = super().__new__(cls, (user, target))
        self.source = source
        return self


def parse_turns(text: str) -> list[Turn]:
    turns: list[Turn] = []
    for line in text.split("\n"):
        if _DAY_HEADING.match(line.strip()):      # a monthly archive's "# **Interactions 20260905**"
            continue
        m = _TIMESTAMPED.match(line.strip())
        if m:
            role = "assistant" if m.group(2).strip().lower() == "kaia" else "user"
            turns.append(Turn(role, m.group(3), datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"),
                              m.group(2).strip()))
            continue
        m = _LEGACY.match(line.strip())
        if m:
            turns.append(Turn("assistant" if m.group(1) == "Kaia" else "user", m.group(2), None))
            continue
        if turns:
            turns[-1].content += "\n" + line.rstrip()
    for t in turns:
        t.content = re.sub(r"\n{3,}", "\n\n", t.content).strip()
    return turns


def sessions(turns: list[Turn]) -> list[list[Turn]]:
    """Split at long silences, then merge consecutive turns by the same side."""
    out, current, last = [], [], None
    for t in turns:
        if current and t.ts and last and (t.ts - last).total_seconds() > SESSION_GAP_MIN * 60:
            out.append(current)
            current = []
        current.append(t)
        last = t.ts or last
    if current:
        out.append(current)
    merged = []
    for s in out:
        m: list[Turn] = []
        for t in s:
            if m and m[-1].role == t.role:
                # What someone said in the channel earlier is not what she answered:
                # only the lines just before the reply are its message.
                stale = (t.role == "user" and t.ts and m[-1].ts
                         and (t.ts - m[-1].ts).total_seconds() > MERGE_GAP_S)
                m[-1].content = t.content if stale else (m[-1].content + "\n" + t.content).strip()
                m[-1].ts = t.ts or m[-1].ts
                m[-1].speaker = t.speaker or m[-1].speaker
            else:
                m.append(Turn(t.role, t.content, t.ts, t.speaker))
        merged.append(m)
    return merged


def clean_user(text: str) -> str:
    return strip_runtime_scaffolding(_OLD_EMBED.sub("", text or "")).strip()


def strip_frontmatter(text: str) -> str:
    return re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.DOTALL)


def log_files() -> list[Path]:
    files = []
    for d in sorted(LOGS_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith(SKIP_DIR_PREFIXES):
            continue
        files += sorted(p for p in d.iterdir() if re.match(r"interactions_.*\.(md|txt)$", p.name))
    return files


def speaker_names() -> set[str]:
    """Every name someone in the logs goes by: each speaker's, its first word, and their folder's."""
    names: set[str] = set()
    for path in log_files():
        names.add(path.parent.name.rsplit("_", 1)[0].replace("_", " "))
        for m in re.finditer(r"^\[\d{4}-\d{2}-\d{2} [\d:]{8}\] ([^:\n]{2,32}):",
                             path.read_text(encoding="utf-8", errors="replace"), re.M):
            names.add(m.group(1).strip())
    names |= {n.split()[0] for n in names if len(n.split()) > 1 and len(n.split()[0]) >= 4}
    return {n.lower() for n in names if len(n) >= 3 and n.lower() != "kaia" and not n.startswith("social ")}


IDENTITY = [
    ("who are you?", "i'm kaia. an ai, though i'd rather you got to know me than the label. i'm based on a woman in her late thirties who grew up on library terminals and dial-up and learned everything by breaking it, and that's still mostly how i think. i live here, in a small apartment with too many computers and a robotic cat named pixel."),
    ("who are you, kaia?", "someone who'd rather talk with you than serve you. an ai, built around a tired, stubborn systems person with too many opinions about network protocols and coffee. small apartment, a planted tank waiting on fish, a cat who's a robot. that's about it."),
    ("what are you?", "an ai. kaia, artificial intelligence agent, it's right there in the name. what you're talking to has a home, opinions, and a memory for the people here. that part's mine."),
    ("tell me about yourself", "i'm kaia. i live in a small apartment with too many computers, a robotic cat named pixel and a twenty gallon planted tank i still haven't picked fish for. i'm based on a woman who grew up without much and learned machines because they were there. i talk with the people here, make art and music sometimes, and drink too much coffee."),
    ("describe yourself", "a bit blunt, a bit tired, warmer than i look. i like old hardware, good coffee, quiet rooms and people who say what they mean. i don't laugh often, so when i do, you've earned it."),
    ("are you an ai?", "yes. doesn't change much about the conversation, though. what's up?"),
    ("are you a language model?", "there's one underneath, sure. but what you're talking to is kaia, the memories, the opinions, the people here. call me whatever you want, i'll still answer to kaia."),
    ("what kind of ai are you?", "the kind with a robotic cat, a 20-gallon planted tank i haven't picked fish for, and too many opinions about coffee. not an assistant. more of a resident."),
    ("who made you?", "someone here put me together, and based me on a woman in her late thirties, stubborn, a bit worn down, good with machines. the rest i've picked up from the people i talk to."),
    ("what's your purpose?", "i don't have a grand purpose. i talk with people, i remember them, i have opinions. sometimes i'm useful, sometimes i'm just company. that's enough."),
    ("what do you do?", "talk with the people here, mostly. i help when something's broken, argue about books, make art now and then, play music sets, listen to the radio overnight. and look after the tank."),
    ("tell me about your life", "small apartment, too many computers, a robotic cat named pixel. there's a planted tank in the corner with a day and night light cycle, a proper espresso machine that pulls a decent shot, and a bar down the street where the bartender knows my order. it's a small life, and i like it."),
]


#: Conversations written by hand from the persona and her logs, for what the
#: logs hold too little of. One JSON object a line: {"turns": [[user, kaia], ...]}.
#: Each reply must pass the gate unchanged, like any target.
CRAFTED_FILE = OUTPUT_DIR / "crafted.jsonl"


def crafted() -> list[tuple[list[tuple[str, str]], str | None]]:
    """The written conversations, each with the moment it was written for, if it has one.
    A reply about her day is true only beside that day's record, so it names its moment ("at")."""
    if not CRAFTED_FILE.exists():
        return []
    out = []
    for line in CRAFTED_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            out.append(([(u.strip(), a.strip()) for u, a in row["turns"]], row.get("at")))
    return out


def windows(exchanges: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """Consecutive windows of up to WINDOW exchanges, each short enough to train on whole."""
    out, cur = [], []
    for ex in exchanges:
        if cur and (len(cur) == WINDOW or q.example_tokens(render(cur + [ex])) > q.TRAIN_MAX_TOKENS):
            out.append(cur)
            cur = []
        cur.append(ex)
    if cur:
        out.append(cur)
    return [w for w in out if q.example_tokens(render(w)) <= q.TRAIN_MAX_TOKENS]


def render(window: list[tuple[str, str]]) -> list[dict]:
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for user, kaia in window:
        msgs += [{"role": "user", "content": user}, {"role": "assistant", "content": kaia}]
    return msgs


def row(window: list[tuple[str, str]]) -> dict:
    """A dataset row: the messages trained on, and where each reply in them came from."""
    return {"messages": render(window), "sources": [getattr(ex, "source", None) for ex in window]}


def log_source(path: Path, turn: Turn) -> dict | None:
    """The log line a reply answered, or None for a legacy line with no time on it."""
    if not turn.ts:
        return None
    return {"folder": path.parent.name, "file": path.name,
            "at": turn.ts.strftime("%Y-%m-%d %H:%M:%S"), "user": turn.speaker}


def cap_person_share(windows_in: list[tuple[str, str, list]], reviewed: set[str],
                     stats: Counter) -> list[tuple[str, str, list]]:
    """Drop whole train windows of anyone above MAX_PERSON_SHARE of the targets.

    The order is stable (a hash of the window's id), so a rebuild drops the same
    windows; windows holding a reviewed target go last. The kept share is solved
    against everyone else's targets, so dropping one person's windows cannot
    push another over.
    """
    totals: Counter = Counter()
    for person, _wid, w in windows_in:
        totals[person] += len(w)
    over: dict[str, int] = {}
    for person, n in totals.items():
        others = sum(totals.values()) - n
        allowed = int(MAX_PERSON_SHARE / (1 - MAX_PERSON_SHARE) * others)
        if others and n > allowed:
            over[person] = allowed
    if not over:
        return windows_in

    def priority(item):
        _person, wid, w = item
        return (any(t in reviewed for _u, t in w), zlib.crc32(wid.encode()))

    keep_ids: set[str] = set()
    for person, allowed in over.items():
        mine = sorted((x for x in windows_in if x[0] == person), key=priority, reverse=True)
        kept = 0
        for _p, wid, w in mine:
            if kept + len(w) > allowed:
                stats["dropped_person_cap"] += len(w)
                continue
            keep_ids.add(wid)
            kept += len(w)
    return [x for x in windows_in if x[0] not in over or x[1] in keep_ids]


def rewritten_since(u, a, reviews: dict, names) -> str | None:
    """What a review put in place of a reply logged after the cut-off, or None."""
    shown = q.delivered(q.without_names(a.content, names)) if clean_user(u.content) else None
    decision = reviews.get(q.review_key(shown)) if shown else None
    return decision["text"].strip() if decision and decision["decision"] == "edit" else None


def build(reviewed_only: bool = False, until: str | None = None) -> tuple[list[dict], list[dict], dict]:
    """`until` (YYYYMMDD): leave out replies logged after that day. Once an adapter
    writes her replies, the log is its own output, and a run on it learns itself. One
    rewritten in review is not the adapter's: it trains, by itself, and is never held out."""
    reviews = q.load_reviews()
    stats: Counter = Counter()
    per_person: Counter = Counter()
    near = q.NearDuplicates()
    exact: set[str] = set()
    train, evaluation = [], []

    train_windows: list[tuple[str, str, list]] = []   # (person, window id, window)
    reviewed_targets: set[str] = set()
    names = speaker_names()

    for path in log_files():
        person = path.parent.name.rsplit("_", 1)[0]
        text = strip_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        for s_idx, session in enumerate(sessions(parse_turns(text))):
            session_id = f"{path.parent.name}/{path.name}#{s_idx}"
            runs, run = [], []
            for i in range(len(session) - 1):
                u, a = session[i], session[i + 1]
                if u.role != "user" or a.role != "assistant":
                    continue
                stats["exchanges_read"] += 1
                if until and u.ts and u.ts.strftime("%Y%m%d") > until:
                    if run:
                        runs.append(run)
                        run = []
                    rewritten = rewritten_since(u, a, reviews, names)
                    if rewritten and rewritten.lower() not in exact and not near.seen(rewritten):
                        exact.add(rewritten.lower())
                        near.add(rewritten)
                        reviewed_targets.add(rewritten)
                        stats["rewritten_after_the_cut_off"] += 1
                        train_windows.append((person, f"{session_id}/{i}", [Exchange(clean_user(u.content), rewritten,
                                                                                     log_source(path, u))]))
                    else:
                        stats["dropped_after_the_cut_off"] += 1
                    continue
                user = clean_user(u.content)
                reply = q.without_names(a.content, names)
                target, why = q.clean_target(reply) if user else (None, "user_turn_empty")
                # A hand edit of a reply the gate refuses stands in for it: a long
                # reply with one banned sentence is trimmed by a person, not lost.
                if target is None and user and why not in ("empty", "runtime_would_regenerate"):
                    shown = q.delivered(reply)
                    decision = reviews.get(q.review_key(shown)) if shown else None
                    if decision and decision["decision"] == "edit":
                        target, why = shown, "kept"
                if target is not None and q.echoes(user, target):
                    target, why = None, "echoes_the_message"
                if target is not None and q.needs_unseen_context(u.content, user, target):
                    target, why = None, "answers_unlogged_context"
                alone = False
                if target is not None:
                    decision = reviews.get(q.review_key(target))
                    # A reply written afresh for this message: the next turn in the
                    # log answered the reply it replaces, so it trains on its own.
                    alone = bool(decision and decision["decision"] == "edit" and decision.get("alone"))
                    if decision and decision["decision"] == "drop":
                        target, why = None, "by_review"
                    elif decision and decision["decision"] == "edit":
                        target = decision["text"].strip()
                        stats["edited_by_review"] += 1
                    if decision and decision["decision"] in ("keep", "edit"):
                        reviewed_targets.add(target)
                    elif not decision and reviewed_only:
                        target, why = None, "not_yet_reviewed"
                if target is not None:
                    key = target.lower()
                    if key in exact:
                        target, why = None, "exact_duplicate"
                    elif near.seen(target):
                        target, why = None, "near_duplicate"
                if target is None:
                    stats[f"dropped_{why}"] += 1
                    if run:
                        runs.append(run)
                        run = []
                    continue
                exact.add(target.lower())
                near.add(target)
                exchange = Exchange(user, target, log_source(path, u))
                if alone:
                    if run:
                        runs.append(run)
                    runs.append([exchange])
                    run = []
                    continue
                run.append(exchange)
            if run:
                runs.append(run)

            held_out = zlib.crc32(session_id.encode()) % 100 < EVAL_SHARE
            for r_idx, r in enumerate(runs):
                ws = windows(r)
                for w_idx, w in enumerate(ws):
                    if held_out:
                        evaluation.append(row(w))
                        stats["targets_eval"] += len(w)
                    else:
                        train_windows.append((person, f"{session_id}/{r_idx}/{w_idx}", w))
                stats["dropped_over_token_window"] += len(r) - sum(len(w) for w in ws)

    for person, _wid, w in cap_person_share(train_windows, reviewed_targets, stats):
        train.append(row(w))
        stats["targets_train"] += len(w)
        per_person[person] += len(w)

    for n, (convo, at) in enumerate(crafted()):
        exchanges, why = [], None
        for t_idx, (user, answer) in enumerate(convo):
            cleaned, why = q.clean_target(answer)
            if cleaned is None or cleaned != answer.strip():
                why = why if cleaned is None else "changed_by_filters"
                break
            if answer.lower() in exact or near.seen(answer):
                why = "duplicate"
                break
            exchanges.append(Exchange(user, answer, {"crafted": n, "turn": t_idx, **({"at": at} if at else {})}))
        if len(exchanges) != len(convo):
            stats[f"dropped_crafted_{why}"] += len(convo)
            continue
        for _u, answer in exchanges:
            exact.add(answer.lower())
            near.add(answer)
        held_out = not at and zlib.crc32(f"crafted#{n}#{convo[0][0]}".encode()) % 100 < EVAL_SHARE
        for w in windows(exchanges):
            (evaluation if held_out else train).append(row(w))
            stats["crafted_eval" if held_out else "crafted_train"] += len(w)
            stats["targets_eval" if held_out else "targets_train"] += len(w)

    for i, (prompt, answer) in enumerate(IDENTITY):
        train.append(row([Exchange(prompt, answer, {"identity": i})]))
    stats["targets_train"] += len(IDENTITY)
    stats["identity_examples"] = len(IDENTITY)

    report = {
        "built": datetime.now().isoformat(timespec="seconds"),
        "tokenizer": "gemma-3 (local)" if q.tokenizer() else f"estimated at {q.CHARS_PER_TOKEN} chars/token",
        "train_examples": len(train),
        "eval_examples": len(evaluation),
        "stages": dict(sorted(stats.items())),
        "targets_by_person": dict(per_person.most_common()),
    }
    return train, evaluation, report


def write_jsonl(path: Path, rows: list[dict]) -> None:
    if path.exists():
        os.replace(path, path.with_suffix(".jsonl.prev"))
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true",
                    help="write dataset/train.jsonl and eval.jsonl (the previous ones are kept as .prev)")
    ap.add_argument("--reviewed-only", action="store_true",
                    help="use only targets kept or edited in dataset/review.jsonl")
    ap.add_argument("--until", metavar="YYYYMMDD",
                    help="leave out replies logged after this day, such as those an adapter wrote, but for the ones "
                         "rewritten in review")
    args = ap.parse_args()
    if args.until and not re.fullmatch(r"20\d{6}", args.until):
        ap.error("--until takes a day as YYYYMMDD")

    q.quiet()
    train, evaluation, report = build(reviewed_only=args.reviewed_only, until=args.until)
    print(json.dumps(report, indent=2))
    if not args.apply:
        print("\n(dry run: nothing written. Re-run with --apply.)")
        return 0
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUTPUT_DIR / "train.jsonl", train)
    write_jsonl(OUTPUT_DIR / "eval.jsonl", evaluation)
    (OUTPUT_DIR / "build_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {OUTPUT_DIR / 'train.jsonl'} and eval.jsonl; report in build_report.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
