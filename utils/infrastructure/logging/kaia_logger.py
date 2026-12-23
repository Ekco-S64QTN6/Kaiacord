"""
Kaia's logging functions.

Thin, named wrappers over the unified logger (unified_logging.logger), which
owns the file, the level filtering, compaction and the dashboard feed. Every
module logs through these rather than holding the logger itself.
"""

import sys

from utils.infrastructure.logging.unified_logging import logger as global_logger


def _with_cause(message):
    """`message`, or the name of the exception being handled where it ends on nothing.

    A timeout and a cancelled read have no text of their own, so "failed: {e}"
    is written as "failed: " and says no more than that something did."""
    text = str(message)
    if text.rstrip().endswith(":"):
        exc = sys.exc_info()[1]
        if exc is not None and not str(exc).strip() and type(exc).__name__ not in text:
            return f"{text.rstrip()} {type(exc).__name__}"
    return message


def log_success(message):
    global_logger.log(message, "SUCCESS")


def log_ready(message):
    global_logger.log(message, "READY")


def log_action(message):
    global_logger.log(message, "ACTION")


def log_critical(message):
    global_logger.log(_with_cause(message), "CRITICAL")


def log_warning(message):
    global_logger.log(_with_cause(message), "WARNING")


def log_error(message):
    global_logger.log(_with_cause(message), "ERROR")


def log_info(message):
    global_logger.log(message, "INFO")


def log_debug(message):
    global_logger.log(_with_cause(message), "DEBUG")


def log_separator():
    """Separators are clutter in the dashboard; kept as a no-op for callers."""
