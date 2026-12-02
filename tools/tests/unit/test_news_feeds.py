"""The daily brief written from feeds: what is kept, what is named, what `!news` reads back."""
from datetime import datetime, timedelta, timezone

import pytest

from utils.news import brief, feeds

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def _rss(*items):
    rows = "".join(
        f"<item><title>{t}</title><description>{d}</description>"
        f"<pubDate>{at.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>" for t, d, at in items)
    return f"<rss><channel><title>Feed</title>{rows}</channel></rss>".encode()


def test_a_story_is_the_publishers_headline_and_whole_opening_sentences():
    data = _rss(("Senate passes the bill", "&lt;p&gt;It passed 60 to 40. The U.S. House votes next. " + "And then " * 60 +
                 "&lt;/p&gt;", NOW))
    [item] = feeds.parse(data, "US_POLITICS", "NPR")
    assert item.summary == "It passed 60 to 40. The U.S. House votes next."
    assert feeds.bullet(item) == ("- Senate passes the bill. It passed 60 to 40. The U.S. House votes next. - *NPR*")


def test_a_summary_cut_short_by_its_publisher_is_left_out():
    [item] = feeds.parse(_rss(("A thing happened", "The company said it would…", NOW)), "GENERAL_NEWS", "NPR")
    assert item.summary == ""


def test_an_atom_entry_is_read():
    data = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title type="html">Chips ship</title>'
            b'<published>2026-12-02T09:00:00-05:00</published><summary>They did.</summary></entry></feed>')
    [item] = feeds.parse(data, "TECHNOLOGY_AND_INFRASTRUCTURE", "The Verge")
    assert (item.title, item.summary) == ("Chips ship", "They did.")
    assert item.published == datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("title", [
    "In a Holidaze review – Netflix romcom is a surprise winner", "Politics live: PM faces questions",
    "Cricut’s Joy 2 is $60 off", "The best Black Friday deals", "Photos: a deluge of rain", "Morning news podcast"])
def test_what_is_not_a_report_is_left_out(title):
    assert feeds.parse(_rss((title, "x.", NOW)), "GENERAL_NEWS", "NPR") == []


@pytest.mark.parametrize("title", [
    "Supreme Court to review gun law", "Ford recalls SUVs after review", "Trump calls Schumer, hinting at possible deals",
    "New malware silently livestreams victims' screens"])
def test_ordinary_headlines_are_kept(title):
    assert len(feeds.parse(_rss((title, "x.", NOW)), "GENERAL_NEWS", "NPR")) == 1


def _item(section, source, title, rank=0, hours=1.0):
    return feeds.Item(section, source, title, "", NOW - timedelta(hours=hours), rank)


def test_a_story_several_publishers_carry_leads_and_appears_once():
    quake = "Strong earthquake strikes northern Chile"
    items = [_item("GENERAL_NEWS", "BBC News", "A minister resigns over expenses", 0),
             _item("GENERAL_NEWS", "BBC News", quake, 1),
             _item("GLOBAL_GEOPOLITICS", "Al Jazeera", "Chile hit by strong earthquake off northern coast", 0)]
    got = feeds.choose(items, NOW)
    assert [i.title for i in got["GENERAL_NEWS"]][0] == quake
    assert got["GLOBAL_GEOPOLITICS"] == []


def test_old_stories_and_a_section_filled_by_one_publisher_are_held_back():
    items = [_item("BUSINESS_AND_ECONOMY", "BBC News", f"Company {n} reports", n) for n in "ABCDEFGH"
             for n in [ord(n)]]
    items.append(_item("BUSINESS_AND_ECONOMY", "BBC News", "Yesterday but one", 99, hours=40))
    got = feeds.choose(items, NOW)["BUSINESS_AND_ECONOMY"]
    assert len(got) == feeds.PER_SOURCE and all("Yesterday" not in i.title for i in got)


def test_a_feed_that_fails_is_named_and_the_rest_are_read():
    def fetcher(url):
        if "bad" in url:
            raise TimeoutError("timed out")
        return _rss(("A thing happened", "It did.", NOW))
    items, unread = feeds.gather(fetcher, [("GENERAL_NEWS", "NPR", "http://ok"), ("US_POLITICS", "BBC News", "http://bad")])
    assert [i.title for i in items] == ["A thing happened"]
    assert unread == ["BBC News (US_POLITICS): TimeoutError: timed out"]


def test_a_feed_that_declares_entities_is_refused():
    with pytest.raises(ValueError):
        feeds.parse(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', "GENERAL_NEWS", "NPR")


def test_news_reads_the_brief_back():
    items = [_item("GENERAL_NEWS", "NPR", "First thing happened"), _item("SECURITY_INCIDENTS", "The Record", "A breach")]
    text = feeds.write_brief(feeds.choose(items, NOW), "2026-12-02")
    got = brief.parse(text)
    assert got.summary == "First thing happened. A breach."
    assert got.sections == {"GENERAL_NEWS": ["First thing happened. - *NPR*"],
                            "SECURITY_INCIDENTS": ["A breach. - *The Record*"]}
    assert [s.section for s in brief.headlines(got)] == ["GENERAL_NEWS", "SECURITY_INCIDENTS"]
