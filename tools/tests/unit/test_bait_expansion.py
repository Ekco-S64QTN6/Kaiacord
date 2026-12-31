import sys
import os
sys.path.append(os.getcwd())

from utils.core.response_filter import BotSpeakFilter

def test_bait_expansion():
    # Test instances of problematic AI questions
    problematic_phrases = [
        "how can i help?",
        "How Can I Help?",
        "do you have any questions?",
        "would you like me to look into it?",
        "shall i dig further?",
    ]

    for phrase in problematic_phrases:
        # Test as standalone line
        result = BotSpeakFilter.harden(phrase)
        print(f"Testing STANDALONE: '{phrase}' -> '{result}'")
        assert result.strip() == "", f"Failed to strip standalone bait: {phrase}"

        # Test as trailing line
        content = f"Interesting point.\n{phrase}"
        result = BotSpeakFilter.harden(content)
        print(f"Testing TRAILING: '{content}' -> '{result}'")
        assert phrase.lower() not in result.lower(), f"Failed to strip trailing bait from: {content}"
        assert "interesting point" in result.lower(), f"Accidentally stripped legitimate content from: {content}"

def test_asking_about_the_person_is_conversation():
    """Asking what someone is doing, or what they think, is a real question:
    people in the server ask each other every one of these.
    The guard cut "that's a lot of files. what are you working on?" to
    "that's a lot of files.", a curt reply where a curious one was written."""
    questions = [
        "what are you working on?",
        "what are you up to?",
        "what are you reading?",
        "what are you listening to?",
        "what have you been playing lately?",
        "what has kept you busy?",
        "what's consuming your time?",
        "So, what are you reading right now?",
        "what are you watching today?",
        "what do you think?",
        "any thoughts?",
        "what's on your mind?",
        "how are you?",
        "how are things on your end?",
        "why?",
        "what about you?",
    ]
    for question in questions:
        content = f"that's a lot of files. {question}"
        assert question.lower() in BotSpeakFilter.harden(content).lower(), content
        assert BotSpeakFilter.harden(question).strip(), question


def test_contamination_filters():
    from utils.core.response_filter import EmergencyContaminationFilter
    veracity_guard = EmergencyContaminationFilter()
    
    # Test cases for new contamination patterns (identity breaks and fictional memory)
    contamination_test_cases = [
        "I'm trying to bridge the gap between computation and experience.",
        "It's a constant drive in AIs to understand humans.",
        "I found it listed in the 2012 archive.",
        "I scanned it once, years ago, at the library.",
    ]

    for text in contamination_test_cases:
        result = veracity_guard.filter_response(text)
        print(f"Testing CONTAMINATION: '{text}' -> '{result}'")
        assert result is None, f"Failed to catch contamination: {text}"


def test_plain_english_is_not_contamination():
    from utils.core.response_filter import EmergencyContaminationFilter
    for text in ("arguing with him about it is a futile pursuit.", "sounds like a ghost chase to me.",
                 "i'd keep a paper copy of that.", "breaking news: the cat is asleep on the router."):
        assert EmergencyContaminationFilter.filter_response(text) == text



def test_whitelisted_questions():
    # Test identity/character questions that SHOULD be preserved even at the end
    whitelisted = [
        "Who are you?",
        "Is that you, Kaia?",
        "Who am I to judge?"
    ]

    for content in whitelisted:
        result = BotSpeakFilter.harden(content)
        print(f"Testing WHITELISTED: '{content}' -> '{result}'")
        assert '?' in result, f"Accidentally stripped whitelisted question: {content}"

if __name__ == "__main__":
    try:
        test_bait_expansion()
        test_asking_about_the_person_is_conversation()
        test_contamination_filters()
        test_whitelisted_questions()
        print("\n✅ All bait and trailing question tests passed!")
    except AssertionError as e:
        print(f"\n❌ Bait expansion tests failed: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ An error occurred: {e}")
        sys.exit(1)
