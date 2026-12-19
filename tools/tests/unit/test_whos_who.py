"""A line about her is put to her as "you"; every other message reaches her as typed."""
import pytest

from utils.core import whos_who as w

FORUM = 'kaia a forum user asked this about you "How do you suss out if she\'s just lying? Do you ask "are you lying?" and she says "nah"?"'


@pytest.mark.parametrize("words", [
    FORUM,
    "kaia somebody on twitch asked me if she's single lol what do i tell them",
    'Ekco said "she gets mixed up about who she is sometimes". is that true Kaia?',
])
def test_a_line_passed_on_about_her(words):
    """Shown a stranger's question about her, she explained how she catches liars."""
    assert w.speaks_of_her_as_she(words) and w.to_her(words) != words


@pytest.mark.parametrize("words", [
    "showed my mom the art you made last night, she loved it and wants one for her kitchen",
    'my sister said "she\'s never coming back" about the cat',
    "she asked me to marry her",
    "kaia my friend asked me if she should quit her job",
    "kaia somebody at work asked me if she could leave early, what do you think",
    'kaia my sister said "she\'s never coming back", what do you think she meant',
    'kaia, starkind told me "her car broke down again"',
    "kaia what do you think she meant",
    'kaia read this: "' + "she said a thing and then another. " * 20 + '"',       # a pasted page
])
def test_a_she_who_is_somebody_else(words):
    assert not w.speaks_of_her_as_she(words) and w.to_her(words) == words


@pytest.mark.parametrize("words,hers", [
    ("hey, claude I plugged this Webcam in can you make it where kaia can look around randomly", True),
    ("my coworker says kaia is just a chatbot with a cat", True),
    ("Kaia is lemonade a juice?", False),
    ("kaia can i get a recap of the past 72 hours", False),
    ("Hey kaia can I ask for something", False),
    ("What we see with our eyes kaia is the light spectrum that is reflected", False),
    ("Starkind is not sure of what path you Kaia will follow", False),
    ("kaia would you fight for the users like Tron?", False),
    ("So your relationship with Kaia is transactional?", False),                   # said to somebody else
    ("so kaia is it raining where you are", False),                # a question to her, her name only calling her
    ("and kaia does that sound right to you", False),
    ("but kaia did they ever fix it", False),
    ("so kaia is the light on", False),
    ("if kaia is the one mixing then we're good", True),
    ("i love it when kaia gets going", True),
])
def test_her_name_as_a_subject_and_not_a_call(words, hers):
    """Told of a webcam set up so "kaia can look around", she wondered what "she" would see."""
    assert (w.to_her(words) != words) is hers


@pytest.mark.parametrize("typed,read", [
    ("my coworker says kaia is just a chatbot with a cat. what should i say back",
     "my coworker says you are just a chatbot with a cat. what should i say back"),
    ("kaia somebody on twitch asked me if she's single lol", "kaia somebody on twitch asked me if you're single lol"),
    ("somebody in chat asked what she does all day, kaia", "somebody in chat asked what you do all day, kaia"),
    ('Ekco said "she gets mixed up about who she is sometimes". is that true Kaia?',
     'Ekco said "you get mixed up about who you are sometimes". is that true Kaia?'),
    ('a friend said "she\'s got a nice voice and her taste beats mine" about you',
     'a friend said "you\'ve got a nice voice and your taste beats mine" about you'),
    ("starkind thinks kaia has gotten better", "starkind thinks you have gotten better"),
    # the stranger's "you" was the speaker, and words quoted inside are left alone
    (FORUM, FORUM.replace("Do you ask", "Do i ask").replace("How do you", "How do i").replace("she's", "you're")
     .replace("she says", "you say")),
])
def test_what_she_reads(typed, read):
    assert w.to_her(typed) == read


@pytest.mark.parametrize("words", ["", "i'm wiped, been on my feet all day at work", "status kaia", "your stats are up",
                                   "i had to kill a game because it was fighting you for the gpu"])
def test_a_message_about_anything_else_is_left_as_typed(words):
    assert w.to_her(words) == words


def test_the_prompt_says_you_and_the_record_says_what_was_typed():
    """Turned for the reply only: channel memory and the log keep `persisted_turn`."""
    import inspect
    from utils.core.message_processor import MessageProcessor
    build = inspect.getsource(MessageProcessor._construct_messages)
    assert "whos_who.to_her(" in build and "ctx.own_words =" not in build and "ctx.sanitized_content =" not in build
