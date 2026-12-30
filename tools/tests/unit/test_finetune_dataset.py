"""Fine-tune dataset quality.

Kaia's logged turns are the base model's own output under the persona prompt,
so the dataset is only as good as what is selected from them. These tests pin
the gate (`finetune/kaia_quality.py`), the builder's structure
(`finetune/01_convert_logs.py`), and the pieces that must agree for the served
model to see what the trainer saw.
"""
import importlib.util
import json
import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
FT = REPO / "finetune"
DATASET = FT / "dataset"
sys.path.insert(0, str(FT))

import kaia_quality as q  # noqa: E402


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, FT / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def builder():
    return _load("ft_builder_test", "01_convert_logs.py")


@pytest.fixture(autouse=True)
def _no_crafted(builder, tmp_path, monkeypatch):
    """A build reads the logs it is given and no hand-written conversations
    unless a test writes some."""
    monkeypatch.setattr(builder, "CRAFTED_FILE", tmp_path / "crafted.jsonl")


# ── The gate ─────────────────────────────────────────────────────────

def test_ordinary_speech_passes_unchanged():
    text = "the retry header is wrong. i'd check the logs before anything else."
    assert q.clean_target(text) == (text, "kept")


@pytest.mark.parametrize("text,reason", [
    # The live filter now removes "your observation is remarkably astute" itself
    # (too_short), so the gate is shown praise the filter leaves in.
    ("i appreciate the link. the salient part is the dates, which line up with march.", "sycophancy"),
    ("acknowledged. initiating a shift in data intake and re-prioritizing content.", "corporate_register"),
    ("caffeine level approaching critical. the server hum continues unabated tonight.", "phantom_hardware"),
    ("your assessment is accurate. the changes you describe line up with what happened.", "grades_the_user"),
    ("i am functioning within acceptable parameters and nothing has changed here.", "robotic_vocabulary"),
    ("this interaction is terminated. your language violates my operational guidelines.", "operational_register"),
    ("i'm drawing a blank on that one. hit me again?", "runtime_fallback"),
    ("zorblax, that is the third time today and it still does not work.", "bare_name_opener"),
    ("the dynamic suggests a fundamental tension, a nuanced framework with profound implications.",
     "analytic_register"),
    ("my retrieval systems flagged it wrong. it's a b-sides record, not a studio one.", "machine_register"),
    ("i'm designed to keep up with that sort of thing, more or less.", "machine_register"),
    ("the sentiment is fine, if a bit late to the party this time.", "report_register"),
    ("there's a certain efficiency in it. cuts through the formality.", "stock_wisdom"),
    ("it's a trap of order and chaos, the illusion of structure. you'd hate it.", "abstract_register"),
    ("a small indulgence. a moment of respite. a welcome change from the rain.", "fragment_litany"),
    ("it's 5:44 am cdt. still pretty early.", "clock_answer"),
    ("i don't have a physical body or a thumb to scar. ask pixel.", "denies_the_persona"),
    ("yeah, go ahead. i'm listening. what's on your mind?", "stock_closer"),
])
def test_the_gate_names_what_it_drops(text, reason):
    assert q.clean_target(text) == (None, reason)


@pytest.mark.parametrize("text,passes", [
    ("yeah, i'm an ai. one with a robot cat and opinions about coffee.", True),
    ("i am an ai, so the breathing part is secondhand. the rest i've thought about.", True),
    ("the second one is fine. being an ai, i don't have a favourite.", False),
    ("i'm just an ai, so i wouldn't know about that sort of thing.", False),
    ("i'm a language model, there's nothing here to be hurt by that.", False),
])
def test_saying_she_is_an_ai_is_not_a_disclaimer(text, passes):
    """The persona has her say it when asked; with every such reply refused, a
    dataset never shows her saying what she is."""
    assert (q.clean_target(text)[0] is not None) is passes


def test_a_curly_apostrophe_does_not_slip_past_the_gate():
    """The logs use U+2019, and every rule is written with a straight quote."""
    cleaned, why = q.clean_target("okay. here’s a summary of what the account has been posting lately.")
    assert cleaned is None and why == "assistant_register"


def test_ordinary_openers_are_not_names():
    for keep in ("yeah, i suppose it is.", "honestly, the whole thing is a mess.",
                 "no, that never happened.", "granted, it is a fair enough call."):
        assert not q.opens_on_a_name(keep), keep
    assert q.opens_on_a_name("jimjam the absent, welcome back.")


@pytest.mark.parametrize("broken", [
    "think about a piece like stravinsky's ; it's practically a sonic assault.",
    "the image depicts a, commonly known as a striped sea bass.",
    "i'm registering a shift in tone. the is unsettling to me.",
    "ah right my bad i completely conflated it with neuromancer a significant error on my part",
])
def test_holes_cut_by_old_guards_are_not_targets(broken):
    """Logged turns are what was delivered, some with holes in them."""
    assert q.broken(broken)


def test_ellipses_become_the_sentence_they_interrupted():
    assert q.normalize_ellipses("it's a… peculiar development.") == "it's a peculiar development."
    assert q.normalize_ellipses("that's… provocative") == "that's provocative"
    assert q.normalize_ellipses("i'll think about it…") == "i'll think about it."


def test_cleaning_is_stable():
    """One pass can expose what the next removes; the result must not change on a second run."""
    once, _ = q.clean_target("yeah. the patch landed last night and nothing's broken since.")
    assert once is not None and q.clean_target(once)[0] == once


def test_an_echo_of_the_message_is_not_an_answer():
    assert q.echoes("Bugcat also has cute little feets or paws",
                    "yes, bugcat does have cute little feets or paws. a detail easily overlooked.")
    assert not q.echoes("did the patch land?", "yeah, last night. nothing's broken since.")


def test_a_reply_to_a_link_or_picture_is_not_trained_without_it():
    assert q.needs_unseen_context("kaia https://example.com/doc", "kaia https://example.com/doc",
                                  "the document outlines a project.")
    assert q.needs_unseen_context("nala's turn", "nala's turn", "the image shows a cat on a lap.")
    assert not q.needs_unseen_context("coffee?", "coffee?", "second pot. don't judge.")


def test_near_duplicates_are_caught():
    nd = q.NearDuplicates()
    nd.add("i'm finding myself less inclined to dissect the why behind things lately")
    assert nd.seen("i'm finding myself less inclined to dissect the why behind every little thing lately")
    assert not nd.seen("the tank's plants are doing fine and i still haven't picked any fish")


# ── The builder ──────────────────────────────────────────────────────

LOG = """---
summary: test
---

[2026-09-20 10:00:00] Ekco: did the patch land?
[2026-09-20 10:00:00] Kaia: yeah, last night. nothing's broken since, which is suspicious on its own.
[2026-09-20 10:01:00] Ekco: what broke last time?
[2026-09-20 10:01:00] Kaia: the cron job. it ran twice and nobody noticed for a week.
[2026-09-20 10:02:00] Ekco: fixed now?
[2026-09-20 10:02:00] Kaia: mostly. i put a lock on it and a note in the file so the next person sees it.
[2026-09-20 10:03:00] Ekco: nice
[2026-09-20 10:03:00] Kaia: your assessment is accurate and the dynamic you describe is a fundamental one.
[2026-09-20 10:04:00] Ekco: and the backups?
[2026-09-20 10:04:00] Kaia: still nightly. i checked the restore last month, it actually works.
[2026-09-20 14:00:00] Ekco: new topic, coffee?
[2026-09-20 14:00:00] Kaia: second pot. the new machine pulls a decent shot, i'll give it that.
"""


def _build(builder, tmp_path, monkeypatch, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    monkeypatch.setattr(builder, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(builder, "IDENTITY", [])
    monkeypatch.setattr(q, "REVIEW_FILE", tmp_path / "review.jsonl")
    return builder.build()


def _targets(rows):
    return [m["content"] for r in rows for m in r["messages"] if m["role"] == "assistant"]


def test_each_target_is_trained_once_with_its_conversation(builder, tmp_path, monkeypatch):
    """Overlapping windows put one reply into several examples, and every
    model turn carries loss: 753 of 2,559 exchanges were repeats."""
    train, evaluation, report = _build(builder, tmp_path, monkeypatch,
                                       {"Ekco_1/interactions_20260920.md": LOG})
    targets = _targets(train + evaluation)
    assert len(targets) == len(set(targets)) == 5
    assert report["stages"]["dropped_grades_the_user"] == 1


def test_a_bad_turn_ends_the_window_and_a_silence_ends_the_session(builder, tmp_path, monkeypatch):
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch,
                                  {"Ekco_1/interactions_20260920.md": LOG})
    for ex in train + evaluation:
        text = json.dumps(ex)
        assert not ("backups" in text and "cron job" in text), "a window spans the dropped turn"
        assert not ("coffee" in text and "backups" in text), "a window spans a four-hour silence"


def test_no_example_spans_two_people(builder, tmp_path, monkeypatch):
    """The old builder slid its windows across the whole corpus."""
    other = LOG.replace("Ekco:", "Starkind:").replace("patch", "build").replace("cron job", "queue")
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, {
        "Ekco_1/interactions_20260920.md": LOG, "Starkind_2/interactions_20260920.md": other})
    for ex in train + evaluation:
        users = {m["content"] for m in ex["messages"] if m["role"] == "user"}
        assert not ({"did the patch land?"} <= users and {"did the build land?"} <= users)


def test_her_own_channel_is_not_read(builder, tmp_path, monkeypatch):
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, {
        "Kaia-Autonomous_channel/interactions_20260920.md": LOG})
    assert train == [] and evaluation == []


def test_nothing_logged_after_the_cut_off_is_trained_on(builder, tmp_path, monkeypatch):
    """Once an adapter writes her replies, the newest log is its own output."""
    later = LOG.replace("2026-09-20", "2026-09-21").replace("cron job. it ran twice", "timer. it fired twice")
    files = {"Ekco_1/interactions_20260920.md": LOG, "Ekco_1/interactions_20260921.md": later}
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, files)
    assert any("it fired twice" in t for t in _targets(train + evaluation))
    train, evaluation, report = builder.build(until="20260920")
    assert len(_targets(train + evaluation)) == 5                 # the day itself is kept
    assert not any("it fired twice" in t for t in _targets(train + evaluation))
    assert report["stages"]["dropped_after_the_cut_off"] == 6


def test_a_reply_rewritten_in_review_trains_whatever_day_it_was_said(builder, tmp_path, monkeypatch):
    """What a person put in its place is not the adapter's, and it is never held out."""
    later = LOG.replace("2026-09-20", "2026-09-21").replace("cron job. it ran twice", "timer. it fired twice")
    files = {"Ekco_1/interactions_20260920.md": LOG, "Ekco_1/interactions_20260921.md": later}
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, files)
    said = next(t for t in _targets(train + evaluation) if "it fired twice" in t)
    better = "the timer went off twice last night, so i've got two copies of everything now."
    (tmp_path / "review.jsonl").write_text(
        json.dumps({"key": q.review_key(said), "decision": "edit", "text": better}) + "\n", encoding="utf-8")
    monkeypatch.setattr(q, "REVIEW_FILE", tmp_path / "review.jsonl")
    monkeypatch.setattr(builder, "EVAL_SHARE", 100)
    train, evaluation, report = builder.build(until="20260920")
    assert _targets(train) == [better] and better not in _targets(evaluation)
    alone = next(ex for ex in train if better in _targets([ex]))
    assert [m["role"] for m in alone["messages"]] == ["system", "user", "assistant"]
    assert alone["sources"][0]["file"] == "interactions_20260921.md"
    assert report["stages"]["rewritten_after_the_cut_off"] == 1


def test_a_session_goes_wholly_to_train_or_to_eval(builder, tmp_path, monkeypatch):
    files = {f"P{i}_{i}/interactions_20260920.md": LOG.replace("patch", f"patch {i}") for i in range(40)}
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, files)
    assert evaluation, "no session held out"
    assert not set(_targets(train)) & set(_targets(evaluation))


def test_a_review_decision_survives_a_rebuild(builder, tmp_path, monkeypatch):
    target = "second pot. the new machine pulls a decent shot, i'll give it that."
    (tmp_path / "review.jsonl").write_text(
        json.dumps({"key": q.review_key(target), "decision": "drop"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(q, "REVIEW_FILE", tmp_path / "review.jsonl")
    for p in (tmp_path / "Ekco_1",):
        p.mkdir(parents=True, exist_ok=True)
    (tmp_path / "Ekco_1" / "interactions_20260920.md").write_text(LOG, encoding="utf-8")
    monkeypatch.setattr(builder, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(builder, "IDENTITY", [])
    train, evaluation, report = builder.build()
    assert target not in _targets(train + evaluation)
    assert report["stages"]["dropped_by_review"] == 1


def test_an_archive_heading_is_not_something_she_said(builder):
    turns = builder.parse_turns("[2026-09-05 08:00:00] Ekco: coffee?\n[2026-09-05 08:00:09] Kaia: the lukewarm kind.\n"
                                "\n# **Interactions 20260906**\n\n[2026-09-06 09:00:00] Ekco: morning")
    assert [t.content for t in turns] == ["coffee?", "the lukewarm kind.", "morning"]


def test_the_address_tag_is_not_a_target():
    tag = "(speaking exclusively to starkind)"
    assert q.clean_target(tag)[0] is None
    assert q.clean_target(tag + "\n\nthe grinder's fussy again, but it's drinkable.")[0] == \
        "the grinder's fussy again, but it's drinkable."


def test_a_models_reading_is_still_offered_to_a_person(tmp_path, monkeypatch, capsys):
    rv = _load("ft_review_by", "01g_review.py")
    target = "second pot. the new machine pulls a decent shot."
    review = tmp_path / "review.jsonl"
    review.write_text(json.dumps({"key": q.review_key(target), "decision": "keep", "by": "claude"}) + "\n",
                      encoding="utf-8")
    monkeypatch.setattr(q, "REVIEW_FILE", review)
    monkeypatch.setattr(rv, "targets", lambda: iter([([], target)]))
    rv.main.__globals__["sys"].argv = ["01g_review.py", "--stats"]
    rv.main()
    assert "0 of 1 targets reviewed by a person" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda *a: "d")
    rv.main.__globals__["sys"].argv = ["01g_review.py"]
    rv.main()
    assert q.load_reviews()[q.review_key(target)]["decision"] == "drop"


# ── Things that must agree ───────────────────────────────────────────

def test_the_trainer_does_not_double_the_bos_token():
    """The chat template writes <bos> and the trainer adds its own."""
    src = (FT / "03_train.py").read_text(encoding="utf-8")
    assert "removeprefix(tokenizer.bos_token" in src


def test_training_never_resumes_an_old_run_unasked():
    src = (FT / "03_train.py").read_text(encoding="utf-8")
    assert "args.resume" in src and "--resume" in src


def test_the_window_matches_the_trainer_and_the_export():
    for name in ("03_train.py", "04_merge_export.py"):
        m = re.search(r"^MAX_SEQ_LENGTH\s*=\s*(\d+)", (FT / name).read_text(encoding="utf-8"), re.M)
        assert m and int(m.group(1)) == q.TRAIN_MAX_TOKENS, name


def test_the_modelfile_system_prompt_matches_the_trained_one(builder):
    served = re.search(r'SYSTEM """(.*?)"""', (FT / "Modelfile").read_text(encoding="utf-8"), re.S)
    assert served and served.group(1).strip() == builder.SYSTEM_PROMPT


def test_every_user_turn_in_the_template_opens_on_a_newline():
    """The previous template emitted `<start_of_turn>user` straight into the
    message for every user turn after the first, one token short of what the
    trainer rendered."""
    tmpl = re.search(r'TEMPLATE """(.*?)"""', (FT / "Modelfile").read_text(encoding="utf-8"), re.S).group(1)
    for m in re.finditer(r"<start_of_turn>(user|model)", tmpl):
        after = tmpl[m.end():]
        # A newline followed by `{{-` is trimmed away by the action.
        assert after.startswith("\n") and not after.startswith("\n{{-"), tmpl[m.start():m.end() + 20]


# ── The dataset on this machine, when there is one ───────────────────

def test_the_built_dataset_passes_the_check():
    if not (DATASET / "train.jsonl").exists():
        pytest.skip("no dataset built")
    check = _load("ft_check_test", "01f_check_dataset.py")
    rows = {s: [json.loads(l) for l in (DATASET / f"{s}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            for s in ("train", "eval")}
    trusted = {a for _, a in check._builder().IDENTITY}
    trusted |= {r["text"].strip() for r in q.load_reviews().values() if r["decision"] == "edit"}
    assert check.check(rows, trusted) == {}


def test_paths_and_ranges_are_not_ellipses():
    assert q.normalize_ellipses("run it from ../config and try again.") == "run it from ../config and try again."
    assert q.normalize_ellipses("range 1..10 works.") == "range 1..10 works."
    assert q.normalize_ellipses("it's just..dense. like fog.") == "it's just dense. like fog."


def test_the_trainer_speaks_the_installed_trl():
    """TRL removed `tokenizer=` and `max_seq_length=` from SFTTrainer; the
    window lives in SFTConfig.max_length. The template's trailing newline made
    TRL append a second <end_of_turn> to every example."""
    src = (FT / "03_train.py").read_text(encoding="utf-8")
    assert "processing_class=" in src and "max_length=MAX_SEQ_LENGTH" in src
    assert "tokenizer=tokenizer" not in src
    assert '.rstrip("\\n")' in src
    assert "sys.exit(1)" in src.split("train_on_responses_only(")[1].split("EarlyStopping")[0], \
        "a run that cannot mask the user turns must stop, not warn"


def test_the_evaluation_prompt_is_the_trained_one(builder):
    ev = _load("ft_eval_test", "05c_evaluate_persona.py")
    assert ev.SYSTEM == builder.SYSTEM_PROMPT


def test_a_rewrite_is_not_offered_for_review_again(tmp_path, monkeypatch):
    rv = _load("ft_review_test", "01g_review.py")
    monkeypatch.setattr(q, "REVIEW_FILE", tmp_path / "review.jsonl")
    monkeypatch.setattr(rv, "rewrite", lambda text: "second pot, don't judge.")
    monkeypatch.setattr(rv, "targets", lambda: iter([([], "second pot. the new machine pulls a decent shot.")]))
    answers = iter(["e"])
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    rv.main.__globals__["sys"].argv = ["01g_review.py"]
    rv.main()
    assert q.review_key("second pot, don't judge.") in q.load_reviews()


# ── Fragment litanies and one person's share (30 Oct) ────────────────

@pytest.mark.parametrize("text", [
    # Her own replies (29 Oct), rejected by this rule and by no other.
    "that's enough. a quiet presence is all that's needed. a silent acknowledgment. "
    "it's a grounding. a reassurance. it's a welcome.",
    "it is. a subtle vibration. a shared acknowledgement of something beyond words. "
    "it's a comfort. a reassurance. a connection. it's\u2026 enough.",
])
def test_a_fragment_litany_is_not_a_target(text):
    """The runtime collapses only three stock fragments in a row; a "yes." or a
    sentence between them breaks the run, so the litany reached the logs whole."""
    assert q.clean_target(text) == (None, "fragment_litany")


@pytest.mark.parametrize("text", [
    "a fair point. the flyback transformer is a particular hazard. a lesson learned the hard way, "
    "back in '03. cheap tip, bad angle, long night.",
    "second pot. the new machine pulls a decent shot, i'll give it that.",
])
def test_terse_speech_is_not_a_litany(text):
    """Short sentences are her voice; only stock-vocabulary fragments count."""
    assert not q.litany(text)


_NOUNS = ("relay kettle fuse router lamp drive valve modem printer amp pump fan switch radio "
          "sensor hinge clock dial cable socket boiler heater fridge kiosk tablet mouse speaker "
          "battery charger antenna").split()
_VERBS = ("stalled hummed clicked flickered rattled overheated reset buzzed froze drifted "
          "squealed sagged").split()


def _person_log(name, n, day="2026-09-20"):
    """n exchanges whose replies share almost no wording, so none is a near-duplicate."""
    lines = ["---", "summary: test", "---", ""]
    for i in range(n):
        seed = sum(map(ord, name)) * 31 + i * 17
        a, b, c, d = (_NOUNS[(seed + k * 7) % len(_NOUNS)] for k in range(4))
        v, w = _VERBS[seed % len(_VERBS)], _VERBS[(seed // 3 + 5) % len(_VERBS)]
        t = f"{day} 10:{i:02d}:00"
        lines.append(f"[{t}] {name}: what about the {a} today, round {i}?")
        lines.append(f"[{t}] Kaia: {a} {v} twice near {name.lower()}'s {b}. "
                     f"swap {c} for {d} if it {w} again, call it {i}.")
    return "\n".join(lines) + "\n"


def _cap_build(builder, tmp_path, monkeypatch, reviews=None):
    monkeypatch.setattr(builder, "EVAL_SHARE", 0)
    files = {"Big_1/interactions_20260920.md": _person_log("Big", 30),
             "Ann_2/interactions_20260920.md": _person_log("Ann", 9),
             "Bo_3/interactions_20260920.md": _person_log("Bo", 9)}
    if reviews:
        (tmp_path / "review.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in reviews), encoding="utf-8")
    return _build(builder, tmp_path, monkeypatch, files)


def test_no_person_is_more_than_the_cap_of_the_train_targets(builder, tmp_path, monkeypatch):
    train, _, report = _cap_build(builder, tmp_path, monkeypatch)
    by = report["targets_by_person"]
    assert by["Big"] / sum(by.values()) <= builder.MAX_PERSON_SHARE
    assert by["Ann"] == by["Bo"] == 9, "people under the cap lose nothing"
    assert report["stages"]["dropped_person_cap"] == 30 - by["Big"]
    assert sum(by.values()) == report["stages"]["targets_train"] == len(_targets(train))


def test_the_cap_drops_the_same_windows_on_every_rebuild(builder, tmp_path, monkeypatch):
    first = _targets(_cap_build(builder, tmp_path, monkeypatch)[0])
    second = _targets(_cap_build(builder, tmp_path, monkeypatch)[0])
    assert first == second


def test_the_cap_keeps_reviewed_windows_first(builder, tmp_path, monkeypatch):
    baseline = set(_targets(_cap_build(builder, tmp_path, monkeypatch)[0]))
    big_all = [l.split("Kaia: ", 1)[1] for l in _person_log("Big", 30).splitlines() if "Kaia: " in l]
    dropped = [t for t in big_all if t not in baseline]
    assert dropped
    reviews = [{"key": q.review_key(t), "decision": "keep", "at": 0} for t in dropped[:3]]
    kept = set(_targets(_cap_build(builder, tmp_path, monkeypatch, reviews)[0]))
    assert set(dropped[:3]) <= kept


def test_a_picture_named_before_it_arrives_is_unseen_context():
    """14 Nov: "Kaia. I found a pleasant image" came a message before the picture,
    and "it's nice. the light is good." was kept as a target."""
    from finetune import kaia_quality as q
    words = "Kaia. I found a pleasant image"
    assert q.needs_unseen_context(words, words, "it's nice. the light is good.")
    plain = "i painted the fence today"
    assert not q.needs_unseen_context(plain, plain, "what colour?")


def test_a_citation_of_a_picture_is_unseen_context():
    """"[shared image]" answered with an owl in flight taught her to see pictures nobody sent."""
    for said in ("[shared image]", "here's a different owl kaia [shared image]", "[sticker]"):
        assert q.needs_unseen_context(said, said, "nice. the wings are blurred.")
    assert q.needs_unseen_context("Kaia,", "Kaia,", "it's a person merging with a tree, digital roots and all, "
                                                    "branches like a circuit board someone left outside.")
    assert not q.needs_unseen_context("Kaia?", "Kaia?", "yeah, still here. what broke?")


def test_targets_carry_no_dash_and_no_name(builder, tmp_path, monkeypatch):
    """The persona forbids the dash, and an example's turns carry no names to address anyone by."""
    assert q.clean_target("second pot \u2014 don't judge. the grinder's fussy.")[0] == \
        "second pot, don't judge. the grinder's fussy."
    log = ("[2026-09-20 10:00:00] Tenno Henka: coffee?\n"
           "[2026-09-20 10:00:00] Kaia: lunch first, tenno. the tipples can wait for the afternoon.\n"
           "[2026-09-20 10:05:00] Tenno Henka: what did ekco say\n"
           "[2026-09-20 10:05:00] Kaia: something about ekco and the cron job running twice.\n")
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, {"Tenno_Henka_1/interactions_20260920.md": log})
    assert _targets(train + evaluation) == ["lunch first. the tipples can wait for the afternoon.",
                                            "something about ekco and the cron job running twice."]


def test_only_the_message_she_answered_is_the_user_turn(builder, tmp_path, monkeypatch):
    """A watched channel logs everything a person says: a question about Charles Coughlin
    minutes before was the "message" for her answer about a planted tank."""
    log = ("[2026-09-20 10:00:00] Ekco: what power did this coughlin hold\n"
           "[2026-09-20 10:09:00] Ekco: so the plants,\n"
           "[2026-09-20 10:09:40] Ekco: what should go in the tank kaia?\n"
           "[2026-09-20 10:09:40] Kaia: cubanica up front. it carpets if you leave it alone.\n")
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, {"Ekco_1/interactions_20260920.md": log})
    said = [m["content"] for r in train + evaluation for m in r["messages"] if m["role"] == "user"]
    assert said == ["so the plants,\nwhat should go in the tank kaia?"]


def test_the_check_finds_a_target_that_addresses_someone():
    checker = _load("ft_check_test", "01f_check_dataset.py")
    rows = {"train": [{"messages": [{"role": "user", "content": "[shared image]"},
                                    {"role": "assistant", "content": "lunch first, tenno. the rest can wait."}]}]}
    found = checker.check(rows, set(), {"tenno"})
    assert {"target_addresses_someone", "user_turn_citation"} <= set(found)


# ── Hand edits and hand-written conversations ───────────────────────

GRADER = "your assessment is accurate and the dynamic you describe is a fundamental one."


def test_a_hand_edit_stands_in_for_a_reply_the_gate_refuses(builder, tmp_path, monkeypatch):
    """A long reply with one banned sentence is rewritten by a person, not lost."""
    edit = "fair. it held up better than i expected, which i'll take."
    (tmp_path / "review.jsonl").write_text(json.dumps(
        {"key": q.review_key(q.delivered(GRADER)), "decision": "edit", "text": edit}) + "\n",
        encoding="utf-8")
    train, evaluation, report = _build(builder, tmp_path, monkeypatch,
                                       {"Ekco_1/interactions_20260920.md": LOG})
    assert edit in _targets(train + evaluation)
    assert GRADER not in _targets(train + evaluation)
    assert report["stages"]["edited_by_review"] == 1
    assert report["stages"].get("dropped_grades_the_user", 0) == 0


def test_a_reply_written_afresh_trains_on_its_own(builder, tmp_path, monkeypatch):
    """The turn after a rewritten reply answered the old one, so they never share an example."""
    edit = "fair. it held up better than i expected, which i'll take."
    (tmp_path / "review.jsonl").write_text(json.dumps(
        {"key": q.review_key(q.delivered(GRADER)), "decision": "edit", "text": edit,
         "alone": True}) + "\n", encoding="utf-8")
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch,
                                  {"Ekco_1/interactions_20260920.md": LOG})
    holding = [r for r in train + evaluation if edit in _targets([r])]
    assert len(holding) == 1 and _targets(holding) == [edit]


def test_a_crafted_conversation_trains_whole_or_not_at_all(builder, tmp_path, monkeypatch):
    good = [["how's the tank?", "the plants are fine and the water's clear again. still no fish."],
            ["any fish yet?", "no. neon tetras or kuhli loaches, and i keep not deciding."]]
    bad = [["status?", "quiet here. the espresso came out right and nothing is broken today."],
           ["and the rest?", GRADER]]
    crafted = tmp_path / "crafted.jsonl"
    crafted.write_text("".join(json.dumps({"turns": t}) + "\n" for t in (good, bad)), encoding="utf-8")
    monkeypatch.setattr(builder, "CRAFTED_FILE", crafted)
    monkeypatch.setattr(builder, "EVAL_SHARE", 0)
    train, evaluation, report = _build(builder, tmp_path, monkeypatch, {})
    assert [_targets([r]) for r in train] == [[a for _, a in good]]
    assert report["stages"]["dropped_crafted_grades_the_user"] == 2
    assert report["stages"]["crafted_train"] == 2


def test_a_conversation_written_for_a_moment_keeps_it_and_trains(builder, tmp_path, monkeypatch):
    """What she says of her day is true beside that day's record only."""
    crafted = tmp_path / "crafted.jsonl"
    rows = [{"at": "2026-12-06 08:07:55", "turns": [[f"how are you, take {n}", f"take {n} of the book went better, a third in."]]}
            for n in range(12)] + [{"turns": [["tea?", "second pot already, the grinder's fussy."]]}]
    crafted.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(builder, "CRAFTED_FILE", crafted)
    monkeypatch.setattr(builder, "EVAL_SHARE", 100)
    train, evaluation, _ = _build(builder, tmp_path, monkeypatch, {})
    assert train and all(ex["sources"][0]["at"] == "2026-12-06 08:07:55" for ex in train)
    assert [ex["sources"][0] for ex in evaluation] == [{"crafted": 12, "turn": 0}]


def test_a_crafted_reply_the_filters_would_change_is_refused(builder, tmp_path, monkeypatch):
    """What she is trained to say must be what the runtime would deliver."""
    crafted = tmp_path / "crafted.jsonl"
    crafted.write_text(json.dumps({"turns": [["tea?", "second pot — don't judge. the grinder's fussy."]]})
                       + "\n", encoding="utf-8")
    monkeypatch.setattr(builder, "CRAFTED_FILE", crafted)
    train, evaluation, report = _build(builder, tmp_path, monkeypatch, {})
    assert train == [] and evaluation == []
    assert report["stages"]["dropped_crafted_changed_by_filters"] == 1


def test_a_question_back_is_not_engagement_bait():
    """Asking what someone thinks, how they are or what they're working on is a
    real question; only the support-desk closer is bait."""
    from utils.core.persona_register import persona_reject
    for text in ("the patch is in and the backups ran. what are you working on?",
                 "i'd take the slow route, it breaks less. what do you think?",
                 "long week here, the tank needed a clean. how are you?"):
        assert persona_reject(text) is None, text
    assert persona_reject("sure, the file is renamed now. anything else?") == "engagement_bait"
