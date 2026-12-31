#!/usr/bin/env python3
"""Rebuild each fine-tune target's prompt as her pipeline serves it.

An adapter learns what to say after the prompt it is trained under. The dataset
pairs each reply with a one-paragraph system prompt; she is served under her
whole prompt (the persona, retrieval, the notes beside the message, channel
history), 6,000 to 15,000 tokens. This rebuilds that prompt for every reply in
`finetune/dataset/{train,eval}.jsonl`, through the replay tool's sandbox and the
real `MessageProcessor` up to the model call, and writes one row per reply to
`serving_{train,eval}.jsonl`: the messages the pipeline sends, then her reply as
the dataset has it. `03b_train_serving.py` trains on those.

    venv/bin/python3 finetune/01h_serving_prompts.py              # a sample, nothing written
    venv/bin/python3 finetune/01h_serving_prompts.py --apply      # every reply (resumable)

Where a reply's prompt comes from (`sources`, written by `01_convert_logs.py`):

* **A logged reply** answered a line in a person's log: that line, the fourteen
  turns before it as channel history, at the time it was said, as
  `replay_turns.py` replays a turn. Retrieval leaves out logs from that day on.
* **A written conversation or an identity answer** has no log: it is put to her
  by one of the people she talks with most, at a time she really was talking
  (both stable per conversation), its earlier turns as history.

Either way she is as the turn found her (`replay_turns.as_of`): the journal and
the mood of that day, or none where none is on record.

A reply whose own opening words are already in its prompt is dropped (counted
as `reply_in_prompt`), so a later document quoting it cannot teach her to copy.
A train row that shares a whole reply with an eval row, either one's answer inside
the other's prompt, is dropped as well (`train_shares_an_eval_answer`): the eval
split stays as it is, and scores only what the run has never seen.
A train reply past `ASIDE_REPLY_WORDS` under the passing-remark note is dropped
too (`train_ignores_aside_note`), so the note is never seen ignored; the eval
split keeps them, so eval loss compares across rebuilds.
Like the replay tool this never runs in the checkout: the code and the state it
reads are copied into the sandbox, and only `finetune/dataset/` is written.
Retrieval embeds on the CPU through the Ollama daemon; run it when nobody is
talking to her, as the replay tool asks.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import datetime
import hashlib
import json
import os
import re
import statistics
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

DATASET = HERE / "dataset"
SPLITS = ("train", "eval")
#: People a written conversation is put to her by: the most frequent askers in
#: the dataset, so the prompt carries a real relationship and profile.
HOSTS = 5


def _replay():
    import importlib.util
    path = ROOT / "tools" / "maintenance" / "replay_turns.py"
    spec = importlib.util.spec_from_file_location("ft_replay_turns", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["ft_replay_turns"] = module
    spec.loader.exec_module(module)
    return module


def key(source: dict | None, target: str, split: str, user: str, earlier: list) -> str:
    """A reply's identity across rebuilds: where it came from, what it says and what it answers.
    Any of them edited, its prompt is built again."""
    return hashlib.sha256(json.dumps([source, target, split, user, earlier], sort_keys=True).encode()).hexdigest()[:16]


def _of_conversation(choices: list, source: dict, what: str):
    """One of `choices` for a whole written conversation: the same for each of its turns."""
    written = [what, {k: v for k, v in source.items() if k != "turn"}]
    return choices[zlib.crc32(json.dumps(written, sort_keys=True).encode()) % len(choices)]


def host_for(host_list: list, source: dict) -> tuple[str, str]:
    """Who puts a written conversation to her."""
    return _of_conversation(host_list, source, "host")


def start_of(source: dict, starts: list) -> datetime.datetime:
    """When a written conversation begins: the moment it was written for, or one of `starts`."""
    if source.get("at"):
        return datetime.datetime.fromisoformat(source["at"])
    return _of_conversation(starts, source, "time")


def moments(readings: list, journal: str) -> list[datetime.datetime]:
    """When she really was talking, on days her journal covers: a written conversation starts at one
    of these, so its clock, mood and journal are ones she had, and differ from the next one's."""
    from_day = min(re.findall(r"\*\*(\d{4}-\d\d-\d\d)", journal), default="")
    # The first of each hour: a busy evening is one evening, not fifteen.
    hours = {}
    for t in (datetime.datetime.fromtimestamp(int(r["ts"])) for r in readings):
        hours.setdefault(f"{t:%Y-%m-%d %H}", t)
    return [t for hour, t in hours.items() if hour[:10] > from_day] or list(hours.values())


def replies(dataset: Path):
    """(split, source, the message she answered, her reply, earlier turns of the example) per reply."""
    for split in SPLITS:
        path = dataset / f"{split}.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            sources = row.get("sources")
            msgs = [m for m in row["messages"] if m["role"] != "system"]
            pairs = [(msgs[i]["content"], msgs[i + 1]["content"]) for i in range(0, len(msgs) - 1, 2)]
            if sources is None or len(sources) != len(pairs):
                raise SystemExit(f"{path} has no sources for its replies: rebuild it with 01_convert_logs.py --apply")
            for i, ((user, target), source) in enumerate(zip(pairs, sources)):
                yield split, source, user, target, pairs[:i]


def hosts(dataset: Path) -> list[tuple[str, str]]:
    """(log folder, display name) of the people with the most logged replies in train."""
    counts = collections.Counter()
    names = {}
    for split, source, *_ in replies(dataset):
        if split == "train" and source and "folder" in source and not source["folder"].startswith("social_"):
            counts[source["folder"]] += 1
            names[source["folder"]] = source.get("user") or source["folder"].rsplit("_", 1)[0]
    return [(folder, names[folder]) for folder, _ in counts.most_common(HOSTS)]


def logged_row(rt, logs: Path, source: dict, user: str = "") -> dict | None:
    """The replay row for the log line a reply answered, or None if the line is gone.
    Of two lines logged in one second it is the one that says `user`, the message as the
    dataset has it; when that does not tell them apart, neither is taken for the other."""
    folder = logs / source["folder"]
    candidates = [folder / source["file"]] + sorted(p for p in folder.glob("interactions_*.md")
                                                    if p.name != source["file"])
    date, time = source["at"].split(" ")
    for path in candidates:
        if not path.exists():
            continue
        turns = rt.parse_log(path)
        at = [i for i, t in enumerate(turns[:-1])
              if (t[0], t[1]) == (date, time) and t[2].lower() != "kaia" and turns[i + 1][2].lower() == "kaia"]
        if len(at) > 1:
            said = _flat(user)
            at = [i for i in at if said and (_flat(turns[i][3]) in said or said in _flat(turns[i][3]))]
            if len(at) != 1:
                return None
        if at:
            t = turns[at[0]]
            return dict(folder=source["folder"], date=date, time=time, user=t[2], text=t[3].strip(),
                        prior=turns[max(0, at[0] - rt.HISTORY_TURNS):at[0]])
    return None


def written_row(rt, host: tuple[str, str], user: str, earlier: list, start: datetime.datetime) -> dict:
    """A written conversation's turn put to her by `host`, its earlier turns as history a minute apart
    from `start` on."""
    folder, name = host
    prior = []
    when = start + datetime.timedelta(minutes=2 * len(earlier))
    for j, (said, answered) in enumerate(earlier):
        for k, (who, text) in enumerate(((name, said), ("Kaia", answered))):
            t = start + datetime.timedelta(minutes=2 * j + k)
            prior.append([f"{t:%Y-%m-%d}", f"{t:%H:%M:%S}", who, text])
    return dict(folder=folder, date=f"{when:%Y-%m-%d}", time=f"{when:%H:%M:%S}", user=name, text=user, prior=prior)


#: A reply shorter than this is said more than once by itself ("morning. sleep well?").
SHARED_REPLY_CHARS = 40
#: A reply edited for training is still the one in a log: it is there when this share of its
#: runs of six words is. Copies measured 0.75 and up, unrelated talk of one subject 0.4 and less.
RUN_WORDS, RUN_SHARE = 6, 0.5


def _flat(text) -> str:
    return " ".join(str(text or "").lower().split())


def _runs(text) -> set[tuple]:
    words = re.findall(r"[\w']+", str(text or "").lower().replace("’", "'"))
    return {tuple(words[i:i + RUN_WORDS]) for i in range(len(words) - RUN_WORDS + 1)}


def holding(answers: dict[str, str], messages: list[dict]) -> set[str]:
    """Keys of the `answers` that stand in one of `messages`, word for word or lightly edited."""
    answers = {k: a for k, a in answers.items() if len(_flat(a)) >= SHARED_REPLY_CHARS}
    runs = {k: _runs(a) for k, a in answers.items()}
    found: set[str] = set()
    for m in messages:
        said, here = _flat(m.get("content")), _runs(m.get("content"))
        found |= {k for k, a in answers.items() if k not in found
                  and (_flat(a) in said or (len(runs[k]) >= 3 and len(runs[k] & here) >= RUN_SHARE * len(runs[k])))}
    return found


def reply_in_prompt(messages: list[dict], target: str) -> bool:
    """Whether her reply, or its opening, is already somewhere in the prompt it is trained under."""
    head = _flat(target)[:80]
    if len(head) < SHARED_REPLY_CHARS:
        return False
    return any(head in _flat(m.get("content")) for m in messages) or bool(holding({"": target}, messages))


def shares_an_answer(train: list[dict], evaluation: list[dict]) -> set[str]:
    """Keys of the train rows whose prompt holds an eval row's reply, or whose reply is in
    an eval row's prompt."""
    def split(rows):
        return {r["key"]: r["messages"][-1]["content"] for r in rows}
    ours, held = split(train), split(evaluation)
    return ({r["key"] for r in train if holding(held, r["messages"][:-1])}
            | {k for r in evaluation for k in holding(ours, r["messages"][:-1])})


def build_id(root: Path = Path("."), host_list: list = ()) -> str:
    """What a rebuilt prompt depends on besides its own row: the code, the copied state, and who
    the written conversations are put to (one person's rows can change who that is)."""
    h = hashlib.sha256(repr(list(host_list)).encode())
    for path in sorted([*(root / "utils").rglob("*.py"), root / "tools/maintenance/replay_turns.py",
                        root / "finetune" / Path(__file__).name, *(root / "config").glob("*.yaml"),
                        root / "knowledge_base/kaia_persona.md", root / ".replay_state"]):
        if path.is_file():
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def unfinished(dataset: Path) -> list[str]:
    """Why the rebuilt prompts in `dataset` are not one finished build of the replies there; empty when they are.
    The report is written last, with a digest of what went in and what came out."""
    try:
        report = json.loads((dataset / "serving_report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["serving_report.json is missing or cannot be read"]
    wrong = []
    for name in [f"{s}.jsonl" for s in SPLITS] + [f"serving_{s}.jsonl" for s in SPLITS]:
        path = dataset / name
        if not path.exists():
            wrong.append(f"{name} is missing")
        elif (report.get("files") or {}).get(name) != digest(path):
            wrong.append(f"{name} is not the one the build read" if not name.startswith("serving_")
                         else f"{name} is not the one the build wrote")
    return wrong


#: A reply to a passing remark longer than this ignores the note beside it ("a
#: line or two"). Trained under that note, it teaches her to ignore it.
ASIDE_REPLY_WORDS = 25


def ignores_aside_note(messages: list[dict], target: str) -> bool:
    """Whether the message she answers carries the passing-remark note and her reply runs past it."""
    from utils.core.turn_shape import ASIDE_NOTE
    last = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    return (last is not None and ASIDE_NOTE in str(last.get("content", ""))
            and len(target.split()) > ASIDE_REPLY_WORDS)


class PatientEmbeddings:
    """Her embedding model, asked again when it does not answer. Live, a search falls back to
    keywords and the reply is still written; a training prompt built that way would show her
    other passages than she would have been given, so the build stops instead."""

    TRIES, WAIT_S = 3, 20

    def __init__(self, model):
        self._model, self.failed = model, False

    def __getattr__(self, name):
        return getattr(self._model, name)

    async def aget_query_embedding(self, text: str):
        for left in reversed(range(self.TRIES)):
            try:
                return await self._model.aget_query_embedding(text)
            except Exception:
                if not left:
                    self.failed = True
                    raise
                await asyncio.sleep(self.WAIT_S)


def token_count(messages: list[dict]) -> int | None:
    import kaia_quality as q
    import serving
    tok = q.tokenizer()
    if tok is None:
        return None
    return len(tok.encode(serving.BOS + serving.render(messages), add_special_tokens=False))


async def build(args) -> int:
    rt = _replay()
    dataset = Path(args.dataset)
    logs = Path("knowledge_base/user_logs")
    partial = dataset / "serving_partial.jsonl"
    done = {}
    host_list = hosts(dataset)
    if not host_list:
        raise SystemExit("no logged replies in train to choose hosts from")
    made_by = build_id(host_list=host_list)
    read = {f"{split}.jsonl": digest(dataset / f"{split}.jsonl") for split in SPLITS}
    if args.apply and args.fresh:
        partial.unlink(missing_ok=True)
    if args.apply and partial.exists():
        for line in partial.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if row.get("build") == made_by:      # half of one build and half of another is neither
                    done[row["key"]] = row
    when = datetime.datetime.now().replace(microsecond=0)
    journal = Path("memory/identity_stream.md")
    starts = moments(rt.mood_readings(Path("memory/mood_history.jsonl")),
                     journal.read_text(encoding="utf-8") if journal.exists() else "") or [when]

    p = rt._processor()
    from utils.core.kaia_rag import KaiaRAG
    p.rag = KaiaRAG()
    await p.rag.initialize_async()
    p.rag.embed_model = searches = PatientEmbeddings(p.rag.embed_model)

    items = list(replies(dataset))
    if not args.apply:
        items = items[:: max(1, len(items) // args.sample)][: args.sample]
    stats = collections.Counter()
    out = {split: [] for split in SPLITS}
    lengths = {split: [] for split in SPLITS}
    with open(partial, "a", encoding="utf-8") if args.apply else open(os.devnull, "w") as log:
        for n, (split, source, user, target, earlier) in enumerate(items, 1):
            k = key(source, target, split, user, earlier)
            if k in done:
                row = done[k]
                stats["reused"] += 1
            else:
                if source and str(source.get("folder", "")).startswith("social_"):
                    # Bluesky and Twitch reach her through process_external_mention, a
                    # different prompt from the Discord one this rebuilds.
                    stats["dropped_social_platform"] += 1
                    continue
                if source and "folder" in source:
                    replay_row = logged_row(rt, logs, source, user)
                    kind = "logged"
                elif source and ("crafted" in source or "identity" in source):
                    replay_row = written_row(rt, host_for(host_list, source), user, earlier, start_of(source, starts))
                    kind = "written"
                else:
                    replay_row, kind = None, "unknown"
                if replay_row is None:
                    stats[f"dropped_{kind}_line_not_found"] += 1
                    continue
                served: list = []
                try:
                    messages = await rt.assemble(p, replay_row, replay_row["text"], served, elsewhere=False)
                except Exception as e:  # one turn the pipeline refuses is a count, not the end of the build
                    stats[f"dropped_assembly_{type(e).__name__}"] += 1
                    continue
                if searches.failed:
                    raise SystemExit("the embedding model does not answer, and a prompt built without it is not hers: "
                                     "run this again when Ollama is free (it carries on from here)")
                if reply_in_prompt(messages, target):
                    stats["dropped_reply_in_prompt"] += 1
                    continue
                row = {"key": k, "build": made_by, "split": split, "kind": kind, "source": source,
                       "messages": messages + [{"role": "assistant", "content": target}],
                       "served": served, "prompt_tokens": token_count(messages)}
                log.write(json.dumps(row, ensure_ascii=False) + "\n")
                log.flush()
            # Train only: the eval split stays as it was, so eval loss compares across runs.
            if row["split"] == "train" and ignores_aside_note(row["messages"][:-1], target):
                stats["dropped_train_ignores_aside_note"] += 1
                continue
            out[row["split"]].append(row)
            stats[f"kept_{row['kind']}"] += 1
            if row.get("prompt_tokens"):
                lengths[row["split"]].append(row["prompt_tokens"])
            if n % 25 == 0 or not args.apply:
                print(f"[{n}/{len(items)}] {row['kind']:7} prompt {row.get('prompt_tokens') or '?':>6} tokens", flush=True)

    shared = shares_an_answer(out["train"], out["eval"])
    if shared:
        stats["dropped_train_shares_an_eval_answer"] = len(shared)
        for row in out["train"]:
            if row["key"] in shared:
                stats[f"kept_{row['kind']}"] -= 1
        out["train"] = [r for r in out["train"] if r["key"] not in shared]
        lengths["train"] = [r["prompt_tokens"] for r in out["train"] if r.get("prompt_tokens")]

    def spread(xs):
        if not xs:
            return {}
        xs = sorted(xs)
        return {"n": len(xs), "median": int(statistics.median(xs)), "p90": xs[int(0.9 * (len(xs) - 1))],
                "max": xs[-1], "min": xs[0]}
    report = {"built": when.isoformat(), "stages": dict(sorted(stats.items())),
              "prompt_tokens": {split: spread(lengths[split]) for split in SPLITS},
              "hosts": [name for _f, name in host_list]}
    state = Path(".replay_state")
    if state.exists():
        report["state"] = state.read_text(encoding="utf-8").strip()
    print(json.dumps(report, indent=2))
    if not args.apply:
        # Real user messages: kept in the sandbox, never in the repository.
        sample = Path("logs") / "serving_sample.jsonl"
        with open(sample, "w", encoding="utf-8") as f:
            for split in SPLITS:
                for row in out[split]:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"\n(sample only: nothing written to the dataset; the rebuilt prompts are in {sample.resolve()}."
              " Re-run with --apply.)")
        return 0
    (dataset / "serving_report.json").unlink(missing_ok=True)      # until both halves are there, no build is
    for split in SPLITS:
        path = dataset / f"serving_{split}.jsonl"
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for row in out[split]:
                f.write(json.dumps({k: row[k] for k in ("key", "kind", "source", "messages", "prompt_tokens")},
                                   ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    report["files"] = {**read, **{f"serving_{split}.jsonl": digest(dataset / f"serving_{split}.jsonl") for split in SPLITS}}
    (dataset / "serving_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    partial.unlink(missing_ok=True)
    print(f"\nwrote {dataset / 'serving_train.jsonl'} and serving_eval.jsonl; report in serving_report.json")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="rebuild every reply's prompt and write serving_*.jsonl")
    ap.add_argument("--sample", type=int, default=8, help="replies a dry run rebuilds (default 8)")
    ap.add_argument("--check", action="store_true", help="only say whether serving_*.jsonl is one finished build of these replies")
    ap.add_argument("--fresh", action="store_true", help="ignore the partial output of an interrupted --apply")
    ap.add_argument("--fresh-state", action="store_true", help="recopy memory/ and knowledge_base/ into the sandbox")
    ap.add_argument("--dataset", default=str(DATASET), help=argparse.SUPPRESS)
    ap.add_argument("--sandbox", default=None, help="where the code and state copy goes (the replay tool's)")
    args = ap.parse_args(argv)
    if args.check:
        wrong = unfinished(Path(args.dataset))
        print("\n".join(wrong) or "serving_train.jsonl and serving_eval.jsonl are one finished build")
        return 1 if wrong else 0
    rt = _replay()
    if os.environ.get("KAIACORD_REPLAY_SANDBOX") and (Path.cwd() / rt.MARKER).exists():
        return asyncio.run(build(args))
    dest = Path(args.sandbox or rt.DEFAULT_SANDBOX).expanduser()
    print(f"copying code and state to {dest} …", flush=True)
    rt.build_sandbox(dest, args.fresh_state)
    print(f"state copied {rt.state_age_s(dest) / 3600:.1f} h ago", flush=True)
    env = rt.sandbox_env(dest, "serving_prompts.log")
    # The dataset is git-ignored, so the sandbox has no copy: it is read and written in place.
    passed = ["--sample", str(args.sample), "--sandbox", str(dest), "--dataset", str(Path(args.dataset).resolve())]
    passed += [flag for flag, on in (("--apply", args.apply), ("--fresh", args.fresh)) if on]
    script = dest / "finetune" / Path(__file__).name
    os.chdir(dest)
    os.execve(sys.executable, [sys.executable, str(script), *passed], env)
    return 0


if __name__ == "__main__":
    sys.exit(main())
