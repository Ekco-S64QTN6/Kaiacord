"""Asked the same small thing again, she isn't shown her last answer to copy."""
import inspect

import pytest

from utils.core import asked_before as a

NOW = 1_797_600_000.0
HOUR = 3600


def _pair(asked, said, ago, who="EkcoTheWizard", **marks):
    return [{"role": "user", "content": f"{who}: {asked}", "timestamp": NOW - ago, **marks},
            {"role": "assistant", "content": said, "timestamp": NOW - ago + 5, **marks}]


def test_an_old_answer_is_left_out_and_the_rest_stays():
    """The same praise got the same line three times."""
    history = (_pair("nice mix kaia", "thanks. a needed distraction.", 48 * HOUR)
               + _pair("how much longer till you finish that one kaia", "it's a long book.", 47 * HOUR))
    shown = a.without_old_answers(history, "decent Djing kaia", NOW)
    assert [m["content"] for m in shown] == ["EkcoTheWizard: how much longer till you finish that one kaia",
                                             "it's a long book."]
    assert len(history) == 4                                    # the memory itself is untouched


def test_a_check_in_is_shown_only_the_conversation_they_are_in():
    """Beside "time to move boxes for 10 hours", hours old, "status kaia" got "i
    moved a few boxes earlier"; beside "you got company kaia", "who's here?"."""
    old = _pair("you got company kaia", "who?", 23 * HOUR) + [
        {"role": "user", "content": "Ekco: time to move boxes for 10 hours", "timestamp": NOW - 7 * HOUR}]
    assert a.without_old_answers(old, "status kaia", NOW) == []
    current = _pair("the storm took the fence", "is everyone alright?", HOUR)
    assert a.without_old_answers(old + current, "how are you kaia", NOW) == current
    assert a.without_old_answers(old, "nice mix kaia", NOW) == old          # any other message keeps them


def test_the_conversation_they_are_in_is_kept():
    history = _pair("status kaia", "fine, just up.", 5 * 60)
    assert a.without_old_answers(history, "status kaia", NOW) == history


def test_a_message_that_says_something_keeps_everything():
    history = _pair("status kaia", "fine.", 48 * HOUR)
    words = "status kaia, and also tell me whether the mixer change i made last night sounded any better"
    assert a.without_old_answers(history, words, NOW) == history
    assert a.without_old_answers(history, "", NOW) == history


def test_a_question_nobody_answered_takes_nothing_else_with_it():
    history = [{"role": "user", "content": "Ekco: status kaia", "timestamp": NOW - 9 * HOUR},
               {"role": "user", "content": "Starkind: the storm took the fence", "timestamp": NOW - 8 * HOUR},
               {"role": "assistant", "content": "is everyone alright?", "timestamp": NOW - 8 * HOUR}]
    assert a.without_old_answers(history, "status kaia kaia?", NOW - 8 * HOUR - 1800) == history


@pytest.mark.parametrize("one,other,same", [
    ("status kaia", "how are you kaia", True), ("nice mix kaia", "decent Djing kaia", True),
    ("is pixel ok", "is pixel ok?", True), ("hey kaia", "hey kaia", False),
    ("what book is that", "is the server down", False), ("nice mix kaia", "nice drawing kaia", False),
])
def test_what_counts_as_the_same_small_thing(one, other, same):
    assert a.same_ask(one, other) is same


def test_the_prompt_uses_it_for_messages_from_outside_discord_too():
    """Those carry no Discord time: `message_instant` is None for them, and a
    call on it would have thrown the filter away where it is needed most."""
    from utils.core.message_processor import MessageProcessor
    source = inspect.getsource(MessageProcessor)
    assert "without_old_answers(" in source and "message_instant(ctx.message).timestamp()" not in \
        source.split("without_old_answers(")[1][:200]
