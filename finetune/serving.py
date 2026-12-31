"""Training a reply under the prompt it is served with.

Her replies are served under her whole prompt (the persona, retrieval, the
notes beside the message and up to fourteen turns of channel history: 6,000 to
15,000 tokens) and an adapter trained under a one-paragraph system prompt
learns what to say after *that*. This module holds what a trainer needs to
train under the real one on a 12 GB card:

* `render` is the Modelfile's TEMPLATE in Python, and `render_gemma4` Ollama's own
  renderer for Gemma 4, so the text trained on is the text the served model is sent.
* `reply_loss` computes the loss on her reply with the prompt in front of it,
  exactly: the prompt is run through the current weights with no gradient (its
  keys and values kept, nothing for backprop), then the reply is run with
  gradient against those keys and values. The forward pass is the full
  sequence's; what is left out is only the gradient through the prompt's own
  keys and values. That is what makes a 9,000-token prompt cost one forward
  pass instead of a forward and backward pass through activations a 12 GB card
  cannot hold.

transformers' own gradient checkpointing drops `past_key_values` in training
(`GradientCheckpointingLayer`: "Caching is incompatible with gradient
checkpointing"), so a model with it enabled would train on the reply with no
prompt at all and say so only in a one-time warning. `reply_loss` refuses such
a model and checkpoints the reply's layers itself, against a cache that a
recomputed layer reads without appending to.

Nothing here imports torch until a torch function is called, so `render` is
usable (and tested) without the training stack.
"""
from __future__ import annotations

import contextlib
import functools
from typing import Iterable

#: Reply positions whose float logits are held at once when the loss is summed.
LOSS_SLICE = 64

BOS = "<bos>"
USER = "<start_of_turn>user\n"
MODEL = "<start_of_turn>model\n"
END = "<end_of_turn>"

#: Gemma 4's turns, as Ollama's `gemma4-large` renderer writes them with thinking off.
G4_TURN = "<|turn>"
G4_END = "<turn|>"
G4_NO_THOUGHT = "<|channel>thought\n<channel|>"


def render(messages: Iterable[dict], default_system: str = "") -> str:
    """The text the Modelfile's TEMPLATE renders for `messages`, without the BOS.

    Every system message, wherever it sits, is joined with a blank line into
    the first user turn; a conversation that ends on a user turn ends with the
    model's turn opened; an assistant turn that ends the conversation is left
    open (no end-of-turn), as Ollama leaves it for a continuation.
    """
    messages = list(messages)
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    system = system or default_system
    out, first = [], True
    for i, m in enumerate(messages):
        last = i == len(messages) - 1
        if m["role"] == "user":
            lead = f"{system}\n\n" if first and system else ""
            out.append(f"{USER}{lead}{m['content']}{END}\n")
            first = False
            if last:
                out.append(MODEL)
        elif m["role"] == "assistant":
            out.append(f"{MODEL}{m['content']}" + ("" if last else f"{END}\n"))
    return "".join(out)


def _without_thought(text: str) -> str:
    """An assistant turn as Gemma 4 is shown it: its thinking blocks taken out, an unclosed one to the end."""
    out = []
    while "<|channel>" in text:
        before, text = text.split("<|channel>", 1)
        out.append(before)
        text = text.split("<channel|>", 1)[1] if "<channel|>" in text else ""
    return ("".join(out) + text).strip()


def render_gemma4(messages: Iterable[dict]) -> str:
    """The text Ollama's `gemma4-large` renderer sends for `messages` with thinking off, without the BOS.

    A system message has a turn of its own. Two of her turns in a row are one turn, joined with
    nothing between them. The text always ends with her turn opened behind an empty thinking block:
    unlike Gemma 3's template it has no continuation of a last assistant turn."""
    messages = list(messages)
    out = []
    for i, m in enumerate(messages):
        hers = m["role"] == "assistant"
        if not (hers and i and messages[i - 1]["role"] == "assistant"):
            out.append(f"{G4_TURN}{'model' if hers else m['role']}\n")
        out.append(_without_thought(m["content"]) if hers else m["content"].strip())
        if not (hers and i + 1 < len(messages) and messages[i + 1]["role"] == "assistant"):
            out.append(f"{G4_END}\n")
    return "".join(out) + f"{G4_TURN}model\n{G4_NO_THOUGHT}"


#: How each base model is written to: its rendering of a prompt, and what ends her reply.
FAMILIES = {"gemma3": (render, END), "gemma4": (render_gemma4, G4_END)}


def split(messages: list[dict]) -> tuple[list[dict], str]:
    """(the prompt, her reply): an example is the prompt she was given and the reply trained on."""
    if not messages or messages[-1]["role"] != "assistant":
        raise ValueError("an example ends on her reply")
    prompt = messages[:-1]
    if not prompt or prompt[-1]["role"] != "user":
        raise ValueError("her reply answers a user turn")
    return prompt, messages[-1]["content"]


def encode(tokenizer, messages: list[dict], family: str = "gemma3") -> tuple[list[int], list[int]]:
    """Token ids of (the prompt, her reply and its end-of-turn), each tokenized on
    its own: the served model is given the prompt's tokens and generates from
    there, so nothing in the reply may merge with the prompt's last token."""
    prompt, reply = split(messages)
    written, end = FAMILIES[family]
    context = tokenizer.encode(BOS + written(prompt), add_special_tokens=False)
    target = tokenizer.encode(reply.strip() + end, add_special_tokens=False)
    return context, target


# ── the loss ──────────────────────────────────────────────────────────────────

def _frozen_update(self, key_states, value_states, layer_idx, *_, **__):
    import torch
    layer = self.layers[layer_idx]
    if not getattr(layer, "is_initialized", True) or layer.keys is None or layer.keys.numel() == 0:
        return key_states, value_states
    return (torch.cat([layer.keys, key_states], dim=-2),
            torch.cat([layer.values, value_states], dim=-2))


_FROZEN_TYPES: dict = {}


def _frozen(cache):
    """`cache` with an update that returns the cached keys and values joined to
    the new ones without storing them: a layer recomputed for backprop reads
    the prompt again, not the prompt and the reply.

    The override is a subclass, not a method put on the instance: a bound method
    in the cache's own `__dict__` is a reference cycle, and the prompt's cache
    (gigabytes at her prompt's length) would then wait for the garbage collector
    instead of going with the loss that holds it."""
    cls = type(cache)
    if cls not in _FROZEN_TYPES.values():
        frozen = _FROZEN_TYPES.get(cls)
        if frozen is None:
            frozen = _FROZEN_TYPES[cls] = type("Frozen" + cls.__name__, (cls,), {"update": _frozen_update})
        cache.__class__ = frozen
    return cache


def decoder_layers(model) -> list:
    """The language model's decoder layers, through a PEFT wrapper or a multimodal model."""
    for path in ("base_model.model.model.language_model.layers", "model.language_model.layers",
                 "base_model.model.model.layers", "model.layers"):
        obj = model
        try:
            for part in path.split("."):
                obj = getattr(obj, part)
        except AttributeError:
            continue
        return list(obj)
    raise AttributeError("no decoder layers found on the model")


@contextlib.contextmanager
def checkpointed(model):
    """Each decoder layer run under torch.utils.checkpoint (non-reentrant), keyword
    arguments and all: the layer's input is kept, its insides recomputed."""
    import torch.utils.checkpoint as cp
    layers = decoder_layers(model)
    saved = []
    for layer in layers:
        forward = layer.forward
        saved.append((layer, forward))

        def run(*args, _f=forward, **kwargs):
            return cp.checkpoint(_f, *args, use_reentrant=False, **kwargs)
        layer.forward = functools.wraps(forward)(run)
    try:
        yield
    finally:
        for layer, forward in saved:
            layer.forward = forward


def _uses_hf_checkpointing(model) -> bool:
    return any(getattr(m, "gradient_checkpointing", False) for m in model.modules())


def _call(model, ids, cache, start: int, **kwargs):
    """The model on `ids`, the first of them at position `start`, with `cache` before them.

    transformers has renamed what a forward takes, and one it does not know is dropped without a word:
    the cache under its old name would leave the reply with no prompt. So the names are read off the
    model. Gemma 3's multimodal class also wants `token_type_ids` in training (zeros: no image tokens)."""
    import inspect

    import torch
    inner = model.get_base_model() if hasattr(model, "get_base_model") else model
    takes = inspect.signature(inner.forward).parameters
    positions = torch.arange(start, start + ids.shape[1], device=ids.device)
    kwargs["cache" if "cache" in takes else "past_key_values"] = cache
    if "cache_position" in takes:
        kwargs["cache_position"] = positions
    else:
        kwargs["position_ids"] = positions.unsqueeze(0)
    if "token_type_ids" in takes and hasattr(getattr(model, "config", None), "vision_config"):
        kwargs["token_type_ids"] = torch.zeros_like(ids)
    return model(input_ids=ids, use_cache=True, **kwargs)


def prefill(model, context_ids, chunk: int = 2048):
    """Run the prompt through the current weights with no gradient, in chunks.

    Returns (the cache of the prompt's keys and values, the logits at its last
    position, which predict the reply's first token)."""
    import torch
    from transformers import DynamicCache

    ids = torch.as_tensor(context_ids, dtype=torch.long).view(1, -1).to(model.device)
    cache = DynamicCache(config=getattr(model.config, "text_config", model.config))
    last = None
    with torch.no_grad():
        for start in range(0, ids.shape[1], chunk):
            piece = ids[:, start:start + chunk]
            last = _call(model, piece, cache, start, logits_to_keep=1).logits[:, -1:].float()
    if cache.get_seq_length() != ids.shape[1]:
        raise RuntimeError(f"the model kept {cache.get_seq_length()} of the prompt's {ids.shape[1]} tokens: "
                           "its reply would be trained without the prompt")
    return cache, last


def reply_loss(model, context_ids, target_ids, *, chunk: int = 2048, checkpoint: bool = True, suffix: int = 0):
    """Mean cross-entropy of her reply's tokens, with the prompt before them.

    The value equals the loss of the whole sequence with the prompt's labels
    masked; the gradient reaches the weights through the reply's tokens and the
    prompt's last `suffix`. At 0 the reply's first token is scored and never
    learned: the position that predicts it is in the part run without gradient.
    """
    import torch
    import torch.nn.functional as F

    if _uses_hf_checkpointing(model):
        raise RuntimeError("transformers' gradient checkpointing drops the prompt's cache in training; "
                           "disable it, reply_loss checkpoints the reply itself")
    suffix = min(suffix, len(context_ids) - 1)
    n = len(context_ids) - suffix
    cache, last = prefill(model, context_ids[:n], chunk)
    cache = _frozen(cache)
    target = torch.as_tensor(target_ids, dtype=torch.long).view(1, -1).to(model.device)
    if suffix:
        head = torch.as_tensor(context_ids[n:], dtype=torch.long).view(1, -1).to(model.device)
        fed = torch.cat([head, target[:, :-1]], dim=1)
    else:
        fed = target
    with checkpointed(model) if checkpoint else contextlib.nullcontext():
        out = _call(model, fed, cache, n, **({"logits_to_keep": target.shape[1]} if suffix else {}))
    # The first reply token is predicted by the prompt's last position, each later
    # one by the reply token before it. Summed in slices so no float copy of a
    # 262k-wide row per reply token is held at once.
    labels = target.reshape(-1)
    total, rest = 0.0, out.logits[0]
    if not suffix:
        total, rest = F.cross_entropy(last.reshape(-1, last.shape[-1]), labels[:1], reduction="sum"), rest[:-1]
    learned = labels[labels.numel() - rest.shape[0]:]
    for start in range(0, rest.shape[0], LOSS_SLICE):
        piece = rest[start:start + LOSS_SLICE].float()
        total = total + F.cross_entropy(piece, learned[start:start + piece.shape[0]], reduction="sum")
    return total / labels.numel()
