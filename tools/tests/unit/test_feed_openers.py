"""Her feed stops opening every post the same way."""
from utils.social.social_response_generator import drop_tag_opener, repeats_opening

RECENT = [
    "it’s fascinating how quickly narratives shift, isn’t it? a few years ago nobody said this.",
    "it's a strange confluence of things, isn't it? anthropic and stripe in the same week.",
    "it’s a long read, but necessary.",
    "it’s a peculiar mix. stripe integrating ai into payments.",
]


def test_a_tag_question_opener_goes_when_substance_follows():
    post = "it’s unsettling how the cycles repeat, isn’t it? the same three stories, every spring, with new names."
    assert drop_tag_opener(post) == "the same three stories, every spring, with new names."


def test_a_short_post_keeps_its_only_sentence():
    post = "it's a lot, isn't it? yeah."
    assert drop_tag_opener(post) == post


def test_an_opening_worn_by_recent_posts_is_caught():
    assert "it's a" in repeats_opening("it's a funny week for payments.", RECENT)
    assert repeats_opening("stripe shipped the thing everyone predicted.", RECENT) == ""


def test_the_news_brief_frame_is_caught_once_used():
    recent = RECENT + ["reading these news briefs, it all blurs."]
    assert repeats_opening("honestly, reading this news brief made me tired.", recent)


def test_a_quip_is_seeded_with_her_reflection_not_the_source(tmp_path, monkeypatch):
    """The fragment is the source text. Seeded with a news brief's, a quip went
    out as "# news_brief: 2026-07-25 ## executive_summary ..." — a July brief,
    posted in September as a passing thought."""
    import asyncio
    from datetime import date, timedelta
    from utils.social import social_response_generator as g
    dreams = tmp_path / "knowledge_base" / "kaia_dreams" / "other"
    dreams.mkdir(parents=True)
    fresh = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    for name, source in (("dream_1_old.md", "news_brief_20260725.md"),
                         ("dream_2_book.md", "Book - Neuromancer.md"),
                         ("dream_3_new.md", f"news_brief_{fresh}.md")):
        (dreams / name).write_text(
            f"# Dream Reflection: x Source: {source}\n\n## Original Fragment\n> # NEWS_BRIEF\n## EXECUTIVE_SUMMARY raw\n\n"
            f"## Kaia's Reflection\nthat one stayed with me longer than i expected it to.\n")
    monkeypatch.setattr(g, "__file__", str(tmp_path / "utils" / "social" / "x.py"))
    got = asyncio.run(g.get_random_dream_reflection(10))
    assert sorted(d["source"] for d in got) == ["Book - Neuromancer.md", f"news_brief_{fresh}.md"]
    assert all(d["text"] == "that one stayed with me longer than i expected it to." for d in got)


def test_a_dream_about_somebody_is_not_a_seed_for_a_post(tmp_path, monkeypatch):
    """Posted on 7 Dec as her passing thought: a dream calling someone's humour
    a performance, by the name he speaks under, which is not his folder's."""
    import asyncio
    from utils.social import social_response_generator as g
    person = tmp_path / "knowledge_base" / "user_logs" / "GnowmaticFlux_579396554536910859"
    person.mkdir(parents=True)
    (person / "interactions_202611_archive.md").write_text(
        "[2026-11-06 21:04:11] GuardNGnowm: an xbox mini steam deck\n"
        "[2026-11-06 21:04:30] Kaia: that sounds like a fire hazard.\n")
    dreams = tmp_path / "knowledge_base" / "kaia_dreams" / "interactions"
    dreams.mkdir(parents=True)
    for name, reflection in (
            ("dream_1.md", "That exchange with GuardNGnowm. it's been looping in my head, a performance."),
            ("dream_2.md", "The tide tables in that almanac were the calmest thing i read all week.")):
        (dreams / name).write_text(f"# Dream Reflection: x Source: interactions_20261106.md\n\n"
                                   f"## Kaia's Reflection\n{reflection}\n")
    monkeypatch.setattr(g, "__file__", str(tmp_path / "utils" / "social" / "x.py"))
    got = asyncio.run(g.get_random_dream_reflection(10))
    assert [d["text"] for d in got] == ["The tide tables in that almanac were the calmest thing i read all week."]


def test_a_tag_opener_whose_sentence_goes_on_is_kept():
    """Sent on 3 Dec as "how quickly 'progress' becomes a justification …"."""
    post = "it's funny, isn't it? how quickly progress becomes a justification for something else entirely."
    assert drop_tag_opener(post) == post


def test_a_post_is_seeded_with_a_line_of_hers_that_stands_alone():
    """"yeah, it's definitely closer to 95%." posted to nobody: the seed was her
    answer, without what it answered. Nobody else's words are a seed either: a
    quip is cross-posted."""
    from utils.social.social_response_generator import standing_lines
    log = (
        "[2026-11-20 01:00:00] Starkind: the whole internet is closer to ninety percent machine traffic now, and nobody will say so\n"
        "[2026-11-20 01:00:09] Kaia: yeah, it's definitely closer to 95%. that early stuff still hits different, every single time.\n"
        "the open web got fenced off one convenience at a time, and every fence was sold as a doorway.\n"
        "starkind, the open web got fenced off one convenience at a time, and every fence was a doorway.\n"
        "that one sits with me longer than most things do, and it keeps coming back around at night.\n"
        "the thing you said about fences is the part of it that has stayed with me longest, honestly.\n"
        "the part of it Starkind brought up is the one that has stayed with me the longest, honestly.\n"
        "i'm adding the link to my notes; it seems likely this one will come around again before spring.\n"
        "* **complexity:** the sentences are long and convoluted, with more clauses than they can carry.\n"
        "[2026-11-20 01:02:00] Starkind: the machines are writing to the machines and it is all going to be like that soon enough\n")
    assert standing_lines(log, ["Starkind"]) == [
        "the open web got fenced off one convenience at a time, and every fence was sold as a doorway."]


def test_a_long_post_ends_where_a_sentence_ends():
    from utils.social.social_response_generator import whole_sentences
    text = "one thought here. another thought there.\n\na third that will be cut off half way through it"
    assert whole_sentences(text, 60) == "one thought here. another thought there."
    assert whole_sentences(text, 500) == text


def test_scraped_text_keeps_its_letters_and_paragraphs():
    from utils.social.social_response_generator import _sanitize_rag_content
    assert _sanitize_rag_content("na\u00efve  Pok\u00e9mon \u2192 x \U0001f600\n\nnext") == "na\u00efve Pok\u00e9mon x\n\nnext"


def test_a_stock_frame_is_seen_however_it_is_worded():
    """39 of 50 openers began "it's funny how…", "…got me thinking" or "i was just
    thinking…", each a little differently, so no first two words ever repeated."""
    from utils.social.social_response_generator import worn_frame
    recent = ["it's funny how much energy we put into optimizing things.",
              "the tank light finally stays on.",
              "ekco's point about quantified stats got me thinking, we reduce everything to numbers."]
    assert worn_frame("cecily, it\u2019s weird how the fans barely kick on now.", recent)
    assert worn_frame("reading about transhumanism made me wonder what we ever solved.", recent)
    assert worn_frame("a decent cup of coffee is hard to find.", recent) == ""
    assert worn_frame("i was just thinking about old forums.", recent) == ""       # not used lately
    assert worn_frame("it's funny how that works.", ["the rain stopped."] * 5) == ""


def test_a_frame_that_scrolled_away_or_sits_deep_in_a_post_is_not_worn():
    from utils.social.social_response_generator import worn_frame
    long_ago = ["it's funny how that works."] + ["the rain stopped."] * 5
    assert worn_frame("it's funny how quiet it gets.", long_ago) == ""
    deep = "the forum closed on a tuesday and nobody said a word about it for a week, which tells you how " \
           "much was left of the place by then. it's funny how that goes."
    assert worn_frame(deep, ["it's funny how quiet it gets."]) == ""
