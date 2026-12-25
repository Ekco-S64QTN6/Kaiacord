"""What she is handed when somebody pastes a link to a post or a video."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils.core import context_enricher as ce
from utils.core import link_readers as lr
from utils.core.context_enricher import ContextEnricher

POST = "2135990555888775344"

FX = {"code": 200, "tweet": {
    "text": "the actual plot twist is way wilder\n\n- it wasn't a misconfiguration",
    "author": {"name": "bebu", "screen_name": "bebuu_ai"}, "created_timestamp": 1798095600,
    "media": {"photos": [{"url": "https://pbs.twimg.com/a.jpg", "altText": "a wedding\nby a lake"}, {"url": "b"}]},
    "quote": {"text": "read the report", "author": {"name": "OpenAI", "screen_name": "OpenAI"},
              "created_timestamp": 1798009200}}}


@pytest.mark.parametrize("url, post", [
    (f"https://x.com/bebuu_ai/status/{POST}", POST),
    (f"https://www.twitter.com/bebuu_ai/status/{POST}?s=20", POST),
    (f"https://fixupx.com/bebuu_ai/status/{POST}/photo/1", POST),
    (f"https://vxtwitter.com/i/web/status/{POST}", POST),
    ("https://x.com/bebuu_ai", ""),
    (f"https://example.com/bebuu_ai/status/{POST}", ""),
    (f"https://notx.com/a/status/{POST}", ""),
    ("https://[bad", ""),
])
def test_an_x_link_names_its_post(url, post):
    assert lr.x_post_id(url) == post


@pytest.mark.parametrize("url, video", [
    ("https://www.youtube.com/watch?v=lThUWB81i4g&t=3s", "lThUWB81i4g"),
    ("https://youtu.be/Rb8lXFffyl0?is=mqqc", "Rb8lXFffyl0"),
    ("https://m.youtube.com/shorts/Rb8lXFffyl0", "Rb8lXFffyl0"),
    ("https://www.youtube.com/@somebody", ""),
    ("https://www.youtube.com/watch?v=short", ""),
])
def test_a_youtube_link_names_its_video(url, video):
    assert lr.youtube_id(url) == video


def test_a_post_is_read_with_what_it_quotes_and_what_it_carries():
    out = lr.sources(f"https://x.com/a/status/{POST}")[0].read(FX)
    assert "A post on X by bebu (@bebuu_ai), " in out and "2026:" in out
    assert "it wasn't a misconfiguration" in out
    assert "It quotes a post by OpenAI (@OpenAI)" in out and "read the report" in out
    assert "not seen here: 2 pictures." in out and "a wedding by a lake" in out


def test_a_post_with_nothing_in_it_was_not_read():
    first, second = lr.sources(f"https://x.com/a/status/{POST}")
    assert first.read({"code": 404, "message": "NOT_FOUND", "tweet": None}) == ""
    assert second.read({"html": ""}) == ""


def test_xs_own_embed_is_the_second_place_to_ask():
    embed = {"author_name": "bebu", "author_url": "https://x.com/bebuu_ai",
             "html": '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">It wasn&#39;t random<br><br>an employee… '
                     '<a href="https://t.co/x">pic.twitter.com/x</a></p>&mdash; bebu</blockquote>'}
    out = lr.sources(f"https://x.com/a/status/{POST}")[1].read(embed)
    assert out.startswith("A post on X by bebu (@bebuu_ai):\nIt wasn't random\n\nan employee…")
    assert "<" not in out


def test_a_bluesky_post_is_read_with_what_it_answers():
    source, = lr.sources("https://bsky.app/profile/kaiakuroshi.bsky.social/post/3l6oveex3ii2l")
    assert "at%3A%2F%2Fkaiakuroshi.bsky.social%2Fapp.bsky.feed.post%2F3l6oveex3ii2l" in source.url
    out = source.read({"thread": {
        "post": {"author": {"displayName": "Kaia", "handle": "kaiakuroshi.bsky.social"},
                 "record": {"text": "quiet night.", "createdAt": "2026-12-24T03:00:00Z"}},
        "parent": {"post": {"author": {"handle": "danogram.bsky.social"},
                            "record": {"text": "how is it going"}}}}})
    assert "A post on Bluesky by Kaia (@kaiakuroshi.bsky.social), 24 December 2026:\nquiet night." in out
    assert "It answers a post by @danogram.bsky.social:\nhow is it going" in out


YOUTUBE = ("<html><head><title>Death of Goose - YouTube</title>"
           '<meta property="og:title" content="Death of Goose"></head><body><footer>Terms</footer>'
           "<div>About</div><div>Press</div><div>Copyright</div><div>Contact us</div><div>How YouTube works</div>"
           '<script>var r={"videoDetails":{"lengthSeconds":"321","shortDescription":"from \\"Top Gun\\"\\nthe scene"},'
           '"ownerChannelName":"Astrotema","publishDate":"2019-07-28T03:35:51-07:00"}</script></body></html>')


def test_a_video_is_its_title_channel_and_description_not_the_footer():
    out = lr.page_text("https://www.youtube.com/watch?v=lThUWB81i4g", YOUTUBE)
    assert out.splitlines()[0] == "A YouTube video: Death of Goose"
    assert "Channel: Astrotema. Length: 5:21. Posted 28 July 2019." in out
    assert 'from "Top Gun"\nthe scene' in out
    assert "Copyright" not in out
    assert "not known here" in out              # she has not watched it


@pytest.mark.parametrize("name", ["X", "Reddit", "Instagram", "@bsky.app on Bluesky"])
def test_a_page_that_is_only_its_sites_name_was_not_read(name):
    assert lr.page_text("https://x.com/a", f"<html><head><title>{name}</title></head><body></body></html>") == ""


def test_an_empty_page_is_read_from_what_its_head_says_of_it():
    page = ('<html><head><title>Instagram</title><meta property="og:title" content="Ann on Instagram">'
            '<meta property="og:description" content="twelve people came to the lake and it rained all day">'
            "</head><body></body></html>")
    assert lr.page_text("https://instagram.com/p/x", page) == \
        "Ann on Instagram\ntwelve people came to the lake and it rained all day"


def test_a_line_ends_only_where_the_page_ends_one():
    page = ('<body><p>Sapp (born <a href="#">September 22</a>, 1973)<sup>[<a>2</a>]</sup> is an\n   American <b>fighter</b>.</p>'
            "<table><tr><th>Height</th><td>6<span> ft</span> 5 in</td></tr></table><p>one<br>two</p>"
            "<pre>a = 1\nb = 2</pre></body>")
    assert lr.page_text("https://example.org/x", page).splitlines() == [
        "Sapp (born September 22, 1973)[2] is an American fighter.", "Height 6 ft 5 in", "one", "two", "a = 1", "b = 2"]


def test_the_main_part_of_a_page_is_the_page_and_keeps_its_headline():
    story = "the org had run out of people to sue. " * 20
    page = (f"<head><meta property='og:title' content='A Headline'></head><body><div>Subscribe now</div>"
            f"<main><p>{story}</p></main></body>")
    out = lr.page_text("https://example.org/x", page)
    assert out.startswith("A Headline\nthe org had run out") and "Subscribe" not in out


def test_a_page_whose_main_part_is_a_stub_is_read_whole():
    page = f"<body><main><p>Loading</p></main><div>{'words that matter ' * 20}</div></body>"
    assert "words that matter" in lr.page_text("https://example.org/x", page)


def _scrape(url, answers):
    """`_scrape_single_url(url)` with each reader's answer given by its host."""
    enricher = ContextEnricher(MagicMock())
    asked = []

    async def _read(source):
        asked.append(source.url)
        return next((text for host, text in answers.items() if host in source.url), "")
    enricher._read_source = _read
    with patch.object(ce, "is_safe_url", return_value=True), \
            patch.object(ce.aiohttp, "ClientSession", side_effect=OSError("the page itself was asked for")):
        return asyncio.run(enricher._scrape_single_url(url)), asked


def test_a_pasted_x_link_reaches_her_as_the_post():
    out, asked = _scrape(f"https://x.com/a/status/{POST}", {"fxtwitter": "A post on X by bebu:\nhello"})
    assert out == f"Source: https://x.com/a/status/{POST}\nA post on X by bebu:\nhello"
    assert len(asked) == 1


def test_the_second_source_is_asked_when_the_first_has_nothing():
    out, asked = _scrape(f"https://fixupx.com/a/status/{POST}", {"publish.twitter": "A post on X by bebu:\nhello"})
    assert out.endswith("hello") and len(asked) == 2


def test_a_post_no_source_can_read_is_not_read():
    assert _scrape(f"https://x.com/a/status/{POST}", {})[0] == ""


def test_a_gif_discord_already_shows_is_not_also_reported_as_unreadable():
    """She was given the picture and told in the same breath that it would not load."""
    enricher = ContextEnricher(MagicMock())
    enricher._scrape_single_url = AsyncMock(return_value="")
    gif = "https://klipy.com/gifs/bob-sapp-2"
    msg = SimpleNamespace(content=f"kaia {gif}", embeds=[
        SimpleNamespace(type="gifv", url=gif, image=None, thumbnail=SimpleNamespace(url="https://static.klipy.com/a.png"))])
    assert asyncio.run(enricher.resolve_external_urls(msg)) == ""
    enricher._scrape_single_url.assert_not_called()
