"""Training her reply under the prompt it is served with.

`finetune/serving.py` renders what Ollama renders and computes the loss of a
reply with her whole prompt in front of it on a 12 GB card; `01_convert_logs.py`
records where each reply came from and `01h_serving_prompts.py` rebuilds its
prompt from that. These pin the pieces a GPU run cannot check for itself: that
the text trained on is the text served, and that the two-pass loss is the full
sequence's loss.
"""
import datetime
import hashlib
import importlib.util
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
FT = REPO / "finetune"
sys.path.insert(0, str(FT))

import serving  # noqa: E402


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, FT / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ── the text ──────────────────────────────────────────────────────────

def test_every_system_message_goes_into_the_first_user_turn():
    text = serving.render([
        {"role": "system", "content": "persona"},
        {"role": "assistant", "content": "earlier line"},
        {"role": "user", "content": "Ekco: hi"},
        {"role": "system", "content": "a note"},
        {"role": "assistant", "content": "hey."},
        {"role": "user", "content": "Ekco: and?"},
    ])
    assert text == ("<start_of_turn>model\nearlier line<end_of_turn>\n"
                    "<start_of_turn>user\npersona\n\na note\n\nEkco: hi<end_of_turn>\n"
                    "<start_of_turn>model\nhey.<end_of_turn>\n"
                    "<start_of_turn>user\nEkco: and?<end_of_turn>\n<start_of_turn>model\n")


def test_a_conversation_ending_on_her_turn_is_left_open_and_no_system_falls_back():
    text = serving.render([{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hey"}],
                          default_system="short")
    assert text == "<start_of_turn>user\nshort\n\nhi<end_of_turn>\n<start_of_turn>model\nhey"


def test_render_matches_the_tokenizers_template_where_both_apply():
    """One system message, first: the trainer's old rendering and the Modelfile agree (27 Sept)."""
    q = pytest.importorskip("kaia_quality")
    tok = q.tokenizer()
    if tok is None:
        pytest.skip("no local Gemma 3 tokenizer")
    msgs = [{"role": "system", "content": "persona"}, {"role": "user", "content": "one"},
            {"role": "assistant", "content": "two"}, {"role": "user", "content": "three"}]
    hf = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    assert hf == serving.BOS + serving.render(msgs)


def test_the_modelfile_template_is_the_one_render_mirrors():
    """`render` is the TEMPLATE in Python. Change the template and this fails:
    change `render` to match it (and its tests), then the pin."""
    tmpl = re.search(r'TEMPLATE """(.*?)"""', (FT / "Modelfile").read_text(encoding="utf-8"), re.S).group(1)
    assert hashlib.sha256(tmpl.encode()).hexdigest()[:16] == "a61ce9fb40b01739"


def test_an_example_ends_on_her_reply():
    with pytest.raises(ValueError):
        serving.split([{"role": "user", "content": "hi"}])
    with pytest.raises(ValueError):
        serving.split([{"role": "assistant", "content": "a"}, {"role": "assistant", "content": "b"}])
    prompt, reply = serving.split([{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hey"}])
    assert prompt == [{"role": "user", "content": "hi"}] and reply == "hey"


def test_the_prompt_and_the_reply_are_tokenized_apart():
    q = pytest.importorskip("kaia_quality")
    tok = q.tokenizer()
    if tok is None:
        pytest.skip("no local Gemma 3 tokenizer")
    context, target = serving.encode(tok, [{"role": "system", "content": "persona"},
                                           {"role": "user", "content": "hi"},
                                           {"role": "assistant", "content": " hey there \n"}])
    assert context[0] == tok.bos_token_id and context.count(tok.bos_token_id) == 1
    assert tok.decode(context).endswith("<start_of_turn>model\n")
    assert tok.decode(target) == "hey there<end_of_turn>"


def test_gemma_4_is_written_as_ollama_writes_it():
    """The `gemma4-large` renderer with thinking off: a system turn of its own, her neighbouring turns
    joined into one, thinking taken out, and her turn opened behind an empty thinking block."""
    text = serving.render_gemma4([
        {"role": "system", "content": " persona \n"},
        {"role": "assistant", "content": "earlier line"},
        {"role": "user", "content": "Ekco: hi "},
        {"role": "assistant", "content": "<|channel>thought\nhm<channel|>hey."},
        {"role": "assistant", "content": "still here."},
        {"role": "user", "content": "Ekco: and?"},
    ])
    assert text == ("<|turn>system\npersona<turn|>\n<|turn>model\nearlier line<turn|>\n"
                    "<|turn>user\nEkco: hi<turn|>\n<|turn>model\nhey.still here.<turn|>\n"
                    "<|turn>user\nEkco: and?<turn|>\n<|turn>model\n<|channel>thought\n<channel|>")


def test_each_base_model_ends_a_reply_its_own_way():
    class Plain:
        def encode(self, text, add_special_tokens=False):
            return [text]
    row = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": " hey \n"}]
    assert serving.encode(Plain(), row) == (["<bos><start_of_turn>user\nhi<end_of_turn>\n<start_of_turn>model\n"],
                                            ["hey<end_of_turn>"])
    context, target = serving.encode(Plain(), row, "gemma4")
    assert context[0].startswith("<bos><|turn>user\nhi<turn|>") and target == ["hey<turn|>"]


# ── the loss ──────────────────────────────────────────────────────────

def _tiny_gemma4(transformers):
    """Gemma 4's shape in small: windowed layers, and global ones with one wide key head that is its value too."""
    text = transformers.Gemma4UnifiedTextConfig(
        vocab_size=300, hidden_size=64, intermediate_size=128, num_hidden_layers=6, num_attention_heads=4,
        num_key_value_heads=2, head_dim=16, global_head_dim=32, num_global_key_value_heads=1, attention_k_eq_v=True,
        sliding_window=8, max_position_embeddings=512, final_logit_softcapping=30.0,
        layer_types=["sliding_attention", "sliding_attention", "full_attention"] * 2)
    config = transformers.Gemma4UnifiedConfig(text_config=text, attn_implementation="sdpa")
    return transformers.Gemma4UnifiedForConditionalGeneration(config)


def _tiny(kind):
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    peft = pytest.importorskip("peft")
    torch.manual_seed(0)
    text = dict(vocab_size=300, hidden_size=64, intermediate_size=128, num_hidden_layers=6,
                num_attention_heads=4, num_key_value_heads=2, head_dim=16, sliding_window=8,
                max_position_embeddings=512, query_pre_attn_scalar=16)
    if kind == "gemma4":
        if not hasattr(transformers, "Gemma4UnifiedForConditionalGeneration"):
            pytest.skip("these libraries do not know Gemma 4: run with finetune/venv-gemma4")
        model = _tiny_gemma4(transformers)
    elif kind == "causal":
        model = transformers.Gemma3ForCausalLM(transformers.Gemma3TextConfig(**text, attn_implementation="sdpa"))
    else:
        model = transformers.Gemma3ForConditionalGeneration(transformers.Gemma3Config(
            text_config=transformers.Gemma3TextConfig(**text),
            vision_config=transformers.SiglipVisionConfig(hidden_size=32, intermediate_size=64, num_hidden_layers=1,
                                                          num_attention_heads=2, image_size=28, patch_size=14),
            mm_tokens_per_image=4, image_token_index=299, boi_token_index=297, eoi_token_index=298,
            attn_implementation="sdpa"))
    model = peft.get_peft_model(model, peft.LoraConfig(
        r=4, lora_alpha=8, lora_dropout=0.0, init_lora_weights=False,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    model.train()
    context = torch.randint(5, 250, (41,)).tolist()   # longer than the sliding window, and not a chunk multiple
    target = torch.randint(5, 250, (13,)).tolist()
    return torch, model, context, target


def _whole_sequence_loss(torch, model, context, target):
    ids = torch.tensor([context + target])
    labels = ids.clone()
    labels[:, :len(context)] = -100
    multimodal = type(model.get_base_model()).__name__ == "Gemma3ForConditionalGeneration"
    extra = {"token_type_ids": torch.zeros_like(ids)} if multimodal else {}
    return model(input_ids=ids, labels=labels, **extra).loss


@pytest.mark.parametrize("kind", ["causal", "multimodal", "gemma4"])
@pytest.mark.parametrize("chunk", [7, 2048])
@pytest.mark.parametrize("checkpoint", [False, True])
@pytest.mark.parametrize("loss_slice", [5, 64])
def test_the_reply_loss_is_the_whole_sequences_loss(kind, chunk, checkpoint, loss_slice, monkeypatch):
    monkeypatch.setattr(serving, "LOSS_SLICE", loss_slice)
    torch, model, context, target = _tiny(kind)
    whole = _whole_sequence_loss(torch, model, context, target).item()
    two_pass = serving.reply_loss(model, context, target, chunk=chunk, checkpoint=checkpoint).item()
    assert two_pass == pytest.approx(whole, abs=1e-5)


@pytest.mark.parametrize("kind", ["causal", "multimodal", "gemma4"])
def test_a_recomputed_layer_reads_the_prompt_once(kind):
    """Checkpointing recomputes each layer for backprop; a cache that appended
    on every update would show the recomputed layer the reply twice."""
    torch, model, context, target = _tiny(kind)
    grads = {}
    for checkpoint in (False, True):
        model.zero_grad()
        serving.reply_loss(model, context, target, chunk=7, checkpoint=checkpoint).backward()
        grads[checkpoint] = {n: p.grad.clone() for n, p in model.named_parameters()
                             if p.requires_grad and p.grad is not None}
    assert grads[True] and grads[True].keys() == grads[False].keys()
    assert all(g.abs().sum() > 0 for g in grads[True].values())
    for name, g in grads[False].items():
        assert torch.equal(g, grads[True][name]), name


@pytest.mark.parametrize("kind", ["causal", "multimodal", "gemma4"])
@pytest.mark.parametrize("checkpoint", [False, True])
def test_the_prompts_cache_goes_with_its_loss(kind, checkpoint, monkeypatch):
    """At her prompt's length the cache is gigabytes: one that waits for the garbage
    collector is still held when the next reply's prompt is run, and that one runs out."""
    import gc
    import weakref
    torch, model, context, target = _tiny(kind)
    caches = []
    frozen = serving._frozen
    monkeypatch.setattr(serving, "_frozen", lambda cache: (caches.append(weakref.ref(cache)), frozen(cache))[1])
    gc.collect()
    gc.disable()
    try:
        loss = serving.reply_loss(model, context, target, chunk=7, checkpoint=checkpoint)
        loss.backward()
        del loss
        assert caches and caches[0]() is None, "the prompt's cache outlived its loss"
    finally:
        gc.enable()


def test_transformers_checkpointing_is_refused():
    """It drops past_key_values in training: the reply would be trained with no prompt."""
    torch, model, context, target = _tiny("causal")
    model.base_model.model.gradient_checkpointing_enable()
    with pytest.raises(RuntimeError, match="drops the prompt"):
        serving.reply_loss(model, context, target)


def test_a_model_that_drops_the_prompt_is_refused(monkeypatch):
    """transformers renamed the argument that carries the cache, and a name it does not know is
    dropped without a word: the reply would be trained with no prompt before it."""
    torch, model, context, target = _tiny("causal")
    whole = type(model.get_base_model()).forward

    def renamed(self, input_ids=None, cache_under_a_new_name=None, **kwargs):
        kwargs.pop("past_key_values", None)
        return whole(self, input_ids=input_ids, **kwargs)
    monkeypatch.setattr(type(model.get_base_model()), "forward", renamed)
    with pytest.raises(RuntimeError, match="without the prompt"):
        serving.reply_loss(model, context, target)


# ── where each reply came from ────────────────────────────────────────

LOG = """---
title: Interactions 2026-09-20
---

[2026-09-20 10:00:00] Ekco: morning. did the patch land?
[2026-09-20 10:00:30] Kaia: it did. the retry header is fixed and the queue drained overnight.
[2026-09-20 10:01:00] Ekco: nice, anything else broken?
[2026-09-20 10:01:20] Kaia: the backup job still runs at noon, which is when everyone's on. i'd move it.
"""


def test_every_reply_carries_the_line_it_answered(tmp_path, monkeypatch):
    builder = _load("ft_builder_serving_test", "01_convert_logs.py")
    import kaia_quality as q
    (tmp_path / "Ekco_1").mkdir()
    (tmp_path / "Ekco_1" / "interactions_20260920.md").write_text(LOG, encoding="utf-8")
    monkeypatch.setattr(builder, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(builder, "CRAFTED_FILE", tmp_path / "crafted.jsonl")
    monkeypatch.setattr(builder, "EVAL_SHARE", 0)
    monkeypatch.setattr(q, "REVIEW_FILE", tmp_path / "review.jsonl")
    train, _evaluation, _ = builder.build()
    logged = [r for r in train if r["sources"] and "folder" in (r["sources"][0] or {})]
    assert logged
    for r in train:
        assert len(r["sources"]) == sum(1 for m in r["messages"] if m["role"] == "assistant")
    assert logged[0]["sources"][0] == {"folder": "Ekco_1", "file": "interactions_20260920.md",
                                       "at": "2026-09-20 10:00:00", "user": "Ekco"}
    assert [s["identity"] for r in train for s in r["sources"] if "identity" in s] == list(range(len(builder.IDENTITY)))


def test_a_logged_reply_gets_its_line_and_the_turns_before_it(tmp_path):
    sp = _load("ft_serving_prompts_test", "01h_serving_prompts.py")
    rt = sp._replay()
    (tmp_path / "Ekco_1").mkdir()
    (tmp_path / "Ekco_1" / "interactions_202609_archive.md").write_text(LOG, encoding="utf-8")
    # The daily file was compacted into the month's archive after the build: the line is still found.
    row = sp.logged_row(rt, tmp_path, {"folder": "Ekco_1", "file": "interactions_20260920.md",
                                       "at": "2026-09-20 10:01:00", "user": "Ekco"})
    assert row["text"] == "nice, anything else broken?" and row["user"] == "Ekco"
    assert [t[2] for t in row["prior"]] == ["Ekco", "Kaia"]
    assert sp.logged_row(rt, tmp_path, {"folder": "Ekco_1", "file": "x.md", "at": "2026-09-20 11:00:00",
                                        "user": "Ekco"}) is None


def test_two_people_in_one_second_are_not_taken_for_each_other(tmp_path):
    """The first line of that second was taken, whoever had been answered: her reply to one
    person was taught as what she says to the other."""
    sp = _load("ft_serving_prompts_test_same", "01h_serving_prompts.py")
    rt = sp._replay()
    (tmp_path / "Ekco_1").mkdir()
    at = "2026-09-20 10:00:00"
    (tmp_path / "Ekco_1" / "interactions_20260920.md").write_text(
        f"[{at}] Ekco: did the patch land?\n[{at}] Kaia: it did.\n[{at}] Ada: is pixel asleep?\n[{at}] Kaia: she is.\n",
        encoding="utf-8")
    source = {"folder": "Ekco_1", "file": "interactions_20260920.md", "at": at}
    assert sp.logged_row(rt, tmp_path, source, "Ada: is pixel asleep?")["user"] == "Ada"
    assert sp.logged_row(rt, tmp_path, source, "Ekco: did the patch land?")["user"] == "Ekco"
    assert sp.logged_row(rt, tmp_path, source) is None and sp.logged_row(rt, tmp_path, source, "hello") is None


def test_a_written_conversation_is_put_to_her_by_a_host_in_order():
    sp = _load("ft_serving_prompts_test2", "01h_serving_prompts.py")
    when = datetime.datetime(2026, 12, 12, 15, 0, 0)
    row = sp.written_row(None, ("Ekco_1", "Ekco"), "and the tank?", [("how's pixel?", "asleep.")],
                         when - datetime.timedelta(minutes=2))
    assert row["text"] == "and the tank?" and row["folder"] == "Ekco_1"
    assert [(t[2], t[3]) for t in row["prior"]] == [("Ekco", "how's pixel?"), ("Kaia", "asleep.")]
    stamps = [f"{t[0]} {t[1]}" for t in row["prior"]] + [f"{row['date']} {row['time']}"]
    assert stamps == sorted(stamps) and stamps[-1] == "2026-12-12 15:00:00"


def test_a_reply_already_in_its_prompt_is_noticed():
    sp = _load("ft_serving_prompts_test3", "01h_serving_prompts.py")
    reply = "the backup job still runs at noon, which is when everyone's on. i'd move it to the night."
    assert sp.reply_in_prompt([{"role": "system", "content": "retrieved:\n" + reply.upper()}], reply)
    assert not sp.reply_in_prompt([{"role": "system", "content": "something else entirely"}], reply)
    assert not sp.reply_in_prompt([{"role": "system", "content": "ok."}], "ok.")


def test_a_long_reply_to_a_passing_remark_is_noticed():
    from utils.core.turn_shape import note_for
    sp = _load("ft_serving_prompts_test4", "01h_serving_prompts.py")
    said = "kaia how's the tank"
    marked = [{"role": "system", "content": "persona"}, {"role": "user", "content": f"Jimjam: {said}\n{note_for(said)}"}]
    plain = [{"role": "system", "content": "persona"}, {"role": "user", "content": "Jimjam: explain how a filter works"}]
    long, short = "word " * (sp.ASIDE_REPLY_WORDS + 1), "word " * sp.ASIDE_REPLY_WORDS
    assert sp.ignores_aside_note(marked, long)
    assert not sp.ignores_aside_note(marked, short)
    assert not sp.ignores_aside_note(plain, long)
    # Only the message she answers counts: an earlier turn's note is history.
    assert not sp.ignores_aside_note(marked + [{"role": "assistant", "content": "ok"}] + plain[1:], long)


# ── the trainer, end to end on a tiny model ───────────────────────────

class _CharTokenizer:
    """Enough of a tokenizer for the trainer: one id per character, under the tiny vocabulary."""
    bos_token_id = 1

    def encode(self, text, add_special_tokens=False):
        ids = [1] if text.startswith(serving.BOS) else []
        return ids + [5 + (ord(c) % 240) for c in text.removeprefix(serving.BOS)]

    def save_pretrained(self, path):
        (pathlib.Path(path) / "tokenizer.txt").write_text("char tokenizer", encoding="utf-8")


def _serving_rows(n, tag):
    import json
    return "".join(json.dumps({"key": f"{tag}{i}", "messages": [
        {"role": "system", "content": "persona " * 3},
        {"role": "user", "content": f"Ekco: message {i}"},
        {"role": "assistant", "content": f"reply number {i}, short."}]}) + "\n" for i in range(n))


def _tiny_trainer(tmp_path, monkeypatch):
    """The trainer on a tiny model in a scratch folder: torch, the model, the module and its command line."""
    torch, model, _c, _t = _tiny("multimodal")
    trainer = _load("ft_trainer_serving_test", "03b_train_serving.py")
    (tmp_path / "train.jsonl").write_text(_serving_rows(10, "t"), encoding="utf-8")
    (tmp_path / "eval.jsonl").write_text(_serving_rows(3, "e"), encoding="utf-8")
    monkeypatch.setattr(trainer, "TRAIN_FILE", tmp_path / "train.jsonl")
    monkeypatch.setattr(trainer, "EVAL_FILE", tmp_path / "eval.jsonl")
    monkeypatch.setattr(trainer, "CHECKPOINT_DIR", tmp_path / "ckpt")
    monkeypatch.setattr(trainer, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(trainer, "load_model", lambda alpha=32, base="gemma3": (model, _CharTokenizer()))
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda *_: (20 * 2**30, 24 * 2**30))
    monkeypatch.setattr(torch.cuda, "max_memory_allocated", lambda *_: 0)
    # Asked by torch's checkpointing once a card is said to be there.
    monkeypatch.setattr(torch.cuda, "is_current_stream_capturing", lambda: False, raising=False)
    bnb = pytest.importorskip("bitsandbytes")
    monkeypatch.setattr(bnb.optim, "AdamW8bit", torch.optim.AdamW)

    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["03b_train_serving.py", *argv])
        return trainer.main()

    return torch, model, trainer, run


def test_the_trainer_runs_saves_and_resumes_on_a_tiny_model(tmp_path, monkeypatch):
    torch, model, _trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    before = {n: p.detach().clone() for n, p in model.named_parameters() if p.requires_grad}
    assert run("--epochs", "1", "--save-every", "2", "--eval-limit", "2") == 0
    import json
    state = json.loads((tmp_path / "ckpt" / "state.json").read_text())
    assert state["step"] == 3 and [e[0] for e in state["eval"]] == [2, 3]
    assert (tmp_path / "ckpt" / "step-2" / "adapter_model.safetensors").exists()
    record = json.loads((tmp_path / "out" / "run.json").read_text())
    assert record["steps"] == 3 and record["dataset"]["train_replies"] == 10
    assert any(not torch.equal(before[n], p) for n, p in model.named_parameters() if p.requires_grad)
    # A second run refuses to start on the first one's checkpoints; --resume at the last step has nothing left.
    assert run("--epochs", "1") == 1
    assert run("--epochs", "1", "--save-every", "2", "--eval-limit", "2", "--resume") == 0
    # Set otherwise, it would take other replies next, or learn them at another rate.
    for other in (["--lr", "0.1"], ["--epochs", "2"], ["--max-context", "90"], ["--prompt-suffix", "4"]):
        assert run("--epochs", "1", "--save-every", "2", "--eval-limit", "2", "--resume", *other) == 1, other
    for name in ("SEED", "GRAD_ACCUM", "WARMUP_RATIO"):
        with monkeypatch.context() as m:
            m.setattr(_trainer, name, getattr(_trainer, name) + 1)
            assert run("--epochs", "1", "--save-every", "2", "--eval-limit", "2", "--resume") == 1, name


def test_a_trial_stops_early_and_can_be_finished_as_the_whole_run(tmp_path, monkeypatch):
    """Fifty steps by a shorter epoch would warm up and decay on another curve, and could not be carried on."""
    torch, model, trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    trained = [p for p in model.parameters() if p.requires_grad]
    start = [p.detach().clone() for p in trained]
    same = ("--epochs", "1", "--eval-limit", "2")

    def finished():
        out = [p.detach().clone() for p in trained]
        for p, first in zip(trained, start):
            p.data.copy_(first)
        return out
    assert run(*same) == 0
    whole = finished()
    assert run(*same, "--name", "a", "--stop-at", "2") == 0
    assert (tmp_path / "ckpt_a" / "step-2" / "adapter_model.safetensors").exists() and not (tmp_path / "out_a").exists()
    assert run(*same, "--name", "a", "--resume") == 0
    assert (tmp_path / "out_a" / "run.json").exists()
    assert all(torch.allclose(a, b, atol=1e-6) for a, b in zip(whole, finished()))


def test_nothing_to_train_on_is_an_error_and_not_an_endless_loop(tmp_path, monkeypatch):
    _torch, _model, _trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    assert run("--max-context", "5") == 1
    assert not (tmp_path / "ckpt").exists()


def test_a_probe_that_does_not_fit_fails(tmp_path, monkeypatch):
    torch, _model, trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    for name in ("synchronize", "reset_peak_memory_stats", "empty_cache"):
        monkeypatch.setattr(torch.cuda, name, lambda *_: None)
    monkeypatch.setattr(trainer, "accumulate", lambda model, group, suffix: (0.0, group[0]))
    assert run("--probe", "1") == 1


def test_an_eval_answer_is_nowhere_in_the_training_half():
    sp = _load("ft_serving_prompts_test11", "01h_serving_prompts.py")
    answer = "the filter on the balcony has been humming in b flat since tuesday."

    def row(key, prompt, reply):
        return {"key": key, "messages": [{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}]}
    train = [row("quotes", f"Kaia said: The filter on the balcony  has been humming in B flat since Tuesday. ok", "yes."),
             row("is quoted", "hm", "i keep a list of every sound this building makes at night."),
             row("clean", "hm", "asleep."), row("short", "morning. sleep well?", "sure.")]
    held = [row("e1", "what's that noise", answer),
            row("e2", "you: i keep a list of every sound this building makes at night.", "morning. sleep well?")]
    assert sp.shares_an_answer(train, held) == {"quotes", "is quoted"}


def test_an_edited_copy_of_a_held_out_reply_is_still_that_reply():
    sp = _load("ft_serving_prompts_test12", "01h_serving_prompts.py")
    logged = "i spent the evening re-reading the tide tables, and the harbour lights kept me company until the last boat came in."
    edited = "I spent the evening re-reading the tide tables — the harbour lights kept me company until the last boat came in."
    kin = "the harbour lights were on again tonight. i watched the last boat, and thought of the tide tables you sent me."
    prompt = [{"role": "system", "content": f"what was said\n{logged}\nand more"}]
    assert sp.holding({"copy": edited, "kin": kin, "short": "the last boat came in."}, prompt) == {"copy"}
    assert sp.reply_in_prompt(prompt, edited) and not sp.reply_in_prompt(prompt, kin)


def test_half_a_build_is_not_finished_by_another(tmp_path):
    sp = _load("ft_serving_prompts_test12", "01h_serving_prompts.py")
    (tmp_path / "utils").mkdir()
    code, state = tmp_path / "utils" / "a.py", tmp_path / ".replay_state"
    code.write_text("a = 1")
    state.write_text("copied then")
    first = sp.build_id(tmp_path)
    assert sp.build_id(tmp_path) == first
    state.write_text("copied now")
    second = sp.build_id(tmp_path)
    code.write_text("a = 2")
    assert len({first, second, sp.build_id(tmp_path)}) == 3
    # One person's rows can change who the written conversations are put to.
    assert sp.build_id(tmp_path, [("a_1", "a"), ("b_2", "b")]) != sp.build_id(tmp_path, [("b_2", "b"), ("a_1", "a")])


def test_two_halves_of_two_builds_are_not_a_dataset(tmp_path):
    """Only the train half's age was looked at: an edited eval half, or a build stopped between the two, passed."""
    import json
    sp = _load("ft_serving_prompts_test13", "01h_serving_prompts.py")
    names = ("train.jsonl", "eval.jsonl", "serving_train.jsonl", "serving_eval.jsonl")
    for name in names:
        (tmp_path / name).write_text(name)
    assert sp.unfinished(tmp_path)
    (tmp_path / "serving_report.json").write_text(json.dumps({"files": {n: sp.digest(tmp_path / n) for n in names}}))
    assert sp.unfinished(tmp_path) == [] and sp.main(["--check", "--dataset", str(tmp_path)]) == 0
    for name in names:
        (tmp_path / name).write_text("another")
        assert len(sp.unfinished(tmp_path)) == 1 and sp.main(["--check", "--dataset", str(tmp_path)]) == 1, name
        (tmp_path / name).write_text(name)


def test_a_reply_that_runs_out_of_memory_costs_itself_and_not_its_step(tmp_path, monkeypatch):
    import json
    torch, _model, _trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    too_big = [5 + (ord(c) % 240) for c in "reply number 4"]
    real, trained = serving.reply_loss, []

    def reply_loss(model, context, target, **kw):
        if kw.get("checkpoint", True):                       # a training pass, not an eval
            if list(target[:len(too_big)]) == too_big:
                raise torch.cuda.OutOfMemoryError("no room")
            trained.append(bytes(t - 5 for t in target[:14]).decode())
        return real(model, context, target, **kw)

    monkeypatch.setattr(serving, "reply_loss", reply_loss)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)
    assert run("--epochs", "1", "--save-every", "2", "--eval-limit", "2") == 0
    record = json.loads((tmp_path / "out" / "run.json").read_text())
    assert record["left_out_out_of_memory"] == ["t4"]
    assert [step for step, _loss in record["train_loss"]] == [1, 2, 3]          # no step was lost with it
    assert {f"reply number {i}" for i in range(10) if i != 4} == set(trained)


def test_an_adapter_can_be_merged_at_part_strength(tmp_path):
    """The merge scales by lora_alpha / r, so a weaker version is the same
    weights under a smaller alpha, and the trained adapter is not touched."""
    import importlib.util
    import json
    spec = importlib.util.spec_from_file_location("merge_export", pathlib.Path("finetune/04_merge_export.py"))
    merge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(merge)
    trained, out = tmp_path / "trained", tmp_path / "weaker"
    trained.mkdir()
    (trained / "adapter_config.json").write_text(json.dumps({"lora_alpha": 32, "r": 16}))
    (trained / "adapter_model.safetensors").write_bytes(b"weights")
    assert merge.at_strength(str(trained), 1.0, str(out)) == str(trained)
    half = pathlib.Path(merge.at_strength(str(trained), 0.5, str(out)))
    assert json.loads((half / "adapter_config.json").read_text())["lora_alpha"] == 16
    assert (half / "adapter_model.safetensors").read_bytes() == b"weights"
    assert json.loads((trained / "adapter_config.json").read_text())["lora_alpha"] == 32
    for wrong in (0, -1, 1.5):
        with pytest.raises(ValueError):
            merge.at_strength(str(trained), wrong, str(out))
    (trained / "adapter_config.json").write_text(json.dumps({"lora_alpha": 32, "r": 16, "use_rslora": True}))
    with pytest.raises(ValueError):
        merge.at_strength(str(trained), 0.5, str(out))


# ── what the opening word learns from ─────────────────────────────────

@pytest.mark.parametrize("kind", ["causal", "multimodal", "gemma4"])
@pytest.mark.parametrize("suffix", [1, 8, 32, 500])
@pytest.mark.parametrize("checkpoint", [False, True])
def test_a_prompts_end_that_learns_changes_no_loss(kind, suffix, checkpoint):
    torch, model, context, target = _tiny(kind)
    whole = _whole_sequence_loss(torch, model, context, target).item()
    loss = serving.reply_loss(model, context, target, chunk=7, checkpoint=checkpoint, suffix=suffix)
    assert loss.item() == pytest.approx(whole, abs=1e-5)


@pytest.mark.parametrize("kind", ["causal", "multimodal", "gemma4"])
def test_the_first_word_of_a_reply_can_be_learned(kind):
    """With no gradient at the prompt's end, a one-token reply taught nothing."""
    torch, model, context, target = _tiny(kind)

    def grads(loss):
        model.zero_grad()
        loss.backward()
        return torch.cat([p.grad.flatten() for p in model.parameters() if p.requires_grad and p.grad is not None])
    assert not serving.reply_loss(model, context, target[:1], chunk=7).requires_grad
    whole = grads(_whole_sequence_loss(torch, model, context, target[:1]))
    near = [torch.cosine_similarity(grads(serving.reply_loss(model, context, target[:1], chunk=7, suffix=k)), whole, dim=0).item()
            for k in (1, 40)]
    assert near[0] > 0 and near[1] > 0.99


def test_a_written_conversation_has_one_host_and_an_edit_builds_it_again():
    sp = _load("ft_serving_prompts_test9", "01h_serving_prompts.py")
    people = [(f"p{i}_{i}", f"p{i}") for i in range(5)]
    for n in range(20):
        assert len({sp.host_for(people, {"crafted": n, "turn": t}) for t in range(4)}) == 1
    assert len({sp.host_for(people, {"crafted": n, "turn": 0}) for n in range(40)}) == 5
    one = sp.key({"crafted": 1, "turn": 0}, "asleep.", "train", "how's pixel?", [])
    assert one != sp.key({"crafted": 1, "turn": 0}, "asleep.", "train", "where's pixel?", [])
    assert one != sp.key({"crafted": 1, "turn": 0}, "asleep.", "eval", "how's pixel?", [])


def test_written_conversations_happen_when_she_really_was_talking():
    """590 replies shared the minute of the build, and so one mood."""
    sp = _load("ft_serving_prompts_test10", "01h_serving_prompts.py")
    readings = [{"ts": datetime.datetime(2026, 12, d, 3 + d % 20, m).timestamp()} for d in range(1, 27) for m in range(d)]
    times = sp.moments(readings, "**2026-12-17**\nx\n\n---\n**2026-12-26**\ny")
    assert min(times).day == 18 and len(times) == 9
    assert len(sp.moments(readings, "")) == 26
    picked = {n: {sp._of_conversation(times, {"crafted": n, "turn": t}, "time") for t in range(3)} for n in range(60)}
    assert all(len(p) == 1 for p in picked.values()) and len(set().union(*picked.values())) == 9
    # One about her day is put to her on that day.
    written = {"crafted": 3, "turn": 0, "at": "2026-12-06 08:07:55"}
    assert sp.start_of(written, times) == datetime.datetime(2026, 12, 6, 8, 7, 55)
    assert sp.start_of({"crafted": 3, "turn": 0}, times) in times


def test_a_search_that_fails_is_tried_again_and_then_known():
    """Live, a reply does without its vector search; a training prompt built that way is not hers."""
    import asyncio
    sp = _load("ft_serving_prompts_test11", "01h_serving_prompts.py")

    class Slow:
        dim = 8

        def __init__(self, failures):
            self.failures = failures

        async def aget_query_embedding(self, text):
            self.failures -= 1
            if self.failures >= 0:
                raise TimeoutError
            return [0.0] * self.dim

    sp.PatientEmbeddings.WAIT_S = 0
    busy, gone = sp.PatientEmbeddings(Slow(2)), sp.PatientEmbeddings(Slow(9))
    assert asyncio.run(busy.aget_query_embedding("tides")) == [0.0] * 8 and not busy.failed and busy.dim == 8
    with pytest.raises(TimeoutError):
        asyncio.run(gone.aget_query_embedding("tides"))
    assert gone.failed


def test_the_probe_tries_the_longest_reply_and_a_real_step(tmp_path, monkeypatch):
    torch, model, trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    rows = [{"context": [0] * c, "target": [0] * t} for c, t in ((90, 5), (80, 6), (10, 40), (20, 7))]
    assert [(len(r["context"]), len(r["target"])) for r in trainer.probe_rows(rows, 2)] == [(90, 5), (80, 6), (10, 40)]
    monkeypatch.setattr(torch.cuda, "synchronize", lambda *_: None)
    monkeypatch.setattr(torch.cuda, "reset_peak_memory_stats", lambda *_: None)
    before = {n: p.detach().clone() for n, p in model.named_parameters() if p.requires_grad}
    assert run("--probe", "1") == 0
    assert any(not torch.equal(before[n], p) for n, p in model.named_parameters() if p.requires_grad)
    assert not (tmp_path / "ckpt").exists()


def test_each_epoch_teaches_every_reply_once(tmp_path, monkeypatch):
    """An epoch that did not divide evenly was filled up from the next one: some replies were
    taught twice before others came round again."""
    _torch, _model, trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    monkeypatch.setattr(trainer, "GRAD_ACCUM", 4)
    seen, real = [], trainer.accumulate

    def noted(model, group, *a):
        seen.append([r["key"] for r in group])
        return real(model, group, *a)
    monkeypatch.setattr(trainer, "accumulate", noted)
    assert run("--epochs", "2") == 0
    keys = [key for group in seen for key in group]
    assert sorted(keys[:10]) == sorted(set(keys[:10])) and sorted(keys[10:20]) == sorted(set(keys[10:20]))
    assert [len(g) for g in seen] == [4, 4, 2, 4, 4, 2]


def test_a_run_that_learned_nothing_publishes_nothing(tmp_path, monkeypatch, capsys):
    """Every step ran out of memory, and an adapter of random numbers was written as the result."""
    _torch, _model, trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    monkeypatch.setattr(trainer, "accumulate", lambda model, group, *a: (0.0, group[0]))       # no room for any
    assert run("--epochs", "1") == 1
    assert not (tmp_path / "out").exists() and "nothing was learned" in capsys.readouterr().out


# ── Gemma 4's adapter into its weights ────────────────────────────────

def test_a_gemma_4_adapter_is_added_to_its_own_layers_and_to_nothing_else(tmp_path):
    torch = pytest.importorskip("torch")
    st = pytest.importorskip("safetensors.torch")
    import json
    merger = _load("ft_merge_gemma4_test", "04b_merge_gemma4.py")
    base, adapter, out = tmp_path / "base", tmp_path / "adapter", tmp_path / "out"
    base.mkdir()
    adapter.mkdir()
    q, other = "model.language_model.layers.0.self_attn.q_proj.weight", "model.vision_embedder.patch_dense.weight"
    weights = {q: torch.randn(6, 4).to(torch.bfloat16), other: torch.randn(3, 4).to(torch.bfloat16)}
    st.save_file(weights, str(base / "model.safetensors"))
    (base / "config.json").write_text("{}")
    a, b = torch.randn(2, 4), torch.randn(6, 2)
    name = "base_model.model.model.language_model.layers.0.self_attn.q_proj.lora_"
    st.save_file({name + "A.weight": a, name + "B.weight": b}, str(adapter / "adapter_model.safetensors"))
    (adapter / "adapter_config.json").write_text(json.dumps({"r": 2, "lora_alpha": 4}))

    # Parts smaller than a tensor: each is written on its own and the index still names every one.
    assert merger.merge(base, adapter, out, strength=0.5, part_bytes=1) == 1
    index = json.loads((out / "model.safetensors.index.json").read_text())["weight_map"]
    merged = {k: st.load_file(str(out / f))[k] for k, f in index.items()}
    assert merged.keys() == weights.keys() and len(set(index.values())) == 2
    assert torch.equal(merged[q], (weights[q].float() + 0.5 * 2.0 * (b @ a)).to(torch.bfloat16))
    assert torch.equal(merged[other], weights[other])

    st.save_file({name.replace("layers.0", "layers.9") + "A.weight": a, name.replace("layers.0", "layers.9") + "B.weight": b},
                 str(adapter / "adapter_model.safetensors"))
    with pytest.raises(ValueError, match="no layer of the base"):
        merger.merge(base, adapter, out)


def test_the_picture_input_of_gemma_4_is_never_written_as_f16(tmp_path, monkeypatch):
    merger = _load("ft_merge_gemma4_export_test", "04b_merge_gemma4.py")
    asked = []

    def run(command, check):
        asked.append(command)
        pathlib.Path(command[command.index("--outfile") + 1] if "--outfile" in command else command[2]).write_bytes(b"x")

    monkeypatch.setattr(merger.subprocess, "run", run)
    monkeypatch.setattr(merger, "f16_tensors", lambda path, tools: [])
    merger.export(tmp_path / "merged", tmp_path / "out", tmp_path / "tools")
    pictures = next(c for c in asked if "--mmproj" in c)
    assert pictures[pictures.index("--outtype") + 1] == "bf16"

    # What was asked for is not what counts: the finished file is read.
    monkeypatch.setattr(merger, "f16_tensors", lambda path, tools: ["v.patch_embd.weight"])
    with pytest.raises(ValueError, match="noise"):
        merger.export(tmp_path / "merged", tmp_path / "out", tmp_path / "tools")


def test_an_export_that_fails_leaves_the_last_pair_whole(tmp_path, monkeypatch):
    """The old files were deleted first, and one new half beside one old half looked like a model."""
    merger = _load("ft_merge_gemma4_swap_test", "04b_merge_gemma4.py")
    out = tmp_path / "out"
    out.mkdir()
    for name in ("kaia_merged.Q4_K_M.gguf", "mmproj.gguf"):
        (out / name).write_bytes(b"the last good one")
    breaks = {"on": True}

    def run(command, check):
        if "--mmproj" in command and breaks["on"]:
            raise subprocess.CalledProcessError(1, command)
        pathlib.Path(command[command.index("--outfile") + 1] if "--outfile" in command else command[2]).write_bytes(b"new")
    monkeypatch.setattr(merger.subprocess, "run", run)
    monkeypatch.setattr(merger, "f16_tensors", lambda path, tools: [])
    with pytest.raises(subprocess.CalledProcessError):
        merger.export(tmp_path / "merged", out, tmp_path / "tools")
    assert {p.name: p.read_bytes() for p in out.iterdir()} == {
        "kaia_merged.Q4_K_M.gguf": b"the last good one", "mmproj.gguf": b"the last good one"}
    breaks["on"] = False
    made = merger.export(tmp_path / "merged", out, tmp_path / "tools")
    assert made == [out / "kaia_merged.Q4_K_M.gguf", out / "mmproj.gguf"]
    assert sorted(p.name for p in out.iterdir()) == ["kaia_merged.Q4_K_M.gguf", "mmproj.gguf"]
    assert all(p.read_bytes() == b"new" for p in made)


def test_gemma_4_trains_in_folders_of_its_own_at_its_own_rate(tmp_path, monkeypatch):
    import json
    _torch, _model, trainer, run = _tiny_trainer(tmp_path, monkeypatch)
    assert run("--base", "gemma4", "--save-every", "2") == 0
    record = json.loads((tmp_path / "out_gemma4" / "run.json").read_text())
    assert record["model"] == "unsloth/gemma-4-12b-it" and record["training"]["learning_rate"] == 1e-4
    assert (tmp_path / "ckpt_gemma4" / "state.json").exists() and not (tmp_path / "ckpt").exists()


def test_gemma_4_trains_its_language_layers_and_not_its_eyes():
    trainer = _load("ft_trainer_targets_test", "03b_train_serving.py")
    targets = trainer.BASES["gemma4"]["targets"]
    assert re.fullmatch(targets, "model.language_model.layers.47.self_attn.q_proj")
    assert re.fullmatch(targets, "model.language_model.layers.0.mlp.down_proj")
    assert not re.fullmatch(targets, "model.vision_embedder.layers.0.self_attn.q_proj")
    assert not re.fullmatch(targets, "model.embed_vision.embedding_projection")
