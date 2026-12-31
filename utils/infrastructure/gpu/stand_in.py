"""Who answers when a model isn't there.

Her replies come from a model built on this machine (`models.replies`). Ollama can lose
it, by a tag removed or renamed, and nobody can pull it back; every reply would then fail
while the chat model sits ready beside it.
"""
from __future__ import annotations

from utils.infrastructure.logging.kaia_logger import log_error


def is_missing(error: BaseException) -> bool:
    """Ollama has no model of that name. A model that is there and failed (no room on
    the card, a crash, a timeout) is something else: another one would fare no better."""
    return getattr(error, "status_code", None) == 404 and "not found" in str(error).lower()


def stand_in(model: str, error: BaseException) -> str:
    """The model to ask next after `error`: the chat model when `model` isn't in Ollama,
    otherwise `model` again."""
    from utils.infrastructure.system.yaml_config import config
    if model == config.chat_model or not is_missing(error):
        return model
    log_error(f"Ollama has no model called {model}: {config.chat_model} answers in its place. "
              "`ollama list` shows what is there; `ollama cp <a build> <the name>` brings it back.")
    return config.chat_model
