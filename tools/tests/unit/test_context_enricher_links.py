"""A pasted link is resolved only as far as the person who pasted it could read."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils.core import context_enricher as ce
from utils.core.context_enricher import ContextEnricher

GUILD = 1013809281251938364


def _setup(can_read: bool, channel_guild: int = GUILD):
    guild = MagicMock()
    guild.id = channel_guild
    member = object()
    guild.get_member = MagicMock(return_value=member)
    channel = MagicMock()
    channel.name = "kaia-opolis"
    channel.guild = guild
    channel.permissions_for = MagicMock(
        return_value=SimpleNamespace(view_channel=can_read, read_message_history=can_read))
    linked = MagicMock()
    linked.author.display_name = "Kaia"
    linked.content = "a draft waiting for moderation"
    channel.fetch_message = AsyncMock(return_value=linked)
    bot = MagicMock()
    bot.get_channel = MagicMock(return_value=channel)
    msg = MagicMock()
    msg.content = f"look https://discord.com/channels/{GUILD}/1462239450691145924/1552540842374332448"
    msg.author = SimpleNamespace(id=42)
    return ContextEnricher(bot), msg, channel


def test_a_link_the_requester_can_read_is_resolved():
    enricher, msg, _ = _setup(can_read=True)
    out = asyncio.run(enricher.resolve_message_links(msg))
    assert "a draft waiting for moderation" in out


def test_a_link_into_a_channel_the_requester_cannot_see_is_not():
    """Kaia reads with her own access; a private channel must not leak through her."""
    enricher, msg, channel = _setup(can_read=False)
    assert asyncio.run(enricher.resolve_message_links(msg)) == ""
    channel.fetch_message.assert_not_called()


def test_a_link_cannot_name_one_channel_and_fetch_a_message_from_another():
    """The permission is asked of the channel in the link, so a message looked up
    earlier is only given for the channel it was posted in."""
    enricher, msg, channel = _setup(can_read=True)
    channel.id, elsewhere = 1462239450691145924, MagicMock()
    elsewhere.content, elsewhere.channel.id = "from the moderators' room", 99
    elsewhere.author.display_name = "Mod"
    channel.fetch_message = AsyncMock(side_effect=RuntimeError("no such message here"))

    async def ask():
        enricher._cache_store(enricher._message_cache, 1552540842374332448, elsewhere,
                              asyncio.get_running_loop().time())
        return await enricher.resolve_message_links(msg)
    assert asyncio.run(ask()) == ""
    elsewhere.channel.id = channel.id                                  # the honest link still finds it
    assert "moderators" in asyncio.run(ask())


def _private_thread(invited: bool, manage_threads: bool = False, parent_cached: bool = True):
    """The parent channel is readable by the requester; the thread is invitation-only."""
    import discord
    enricher, msg, _ = _setup(can_read=True)
    thread = MagicMock(spec=discord.Thread)
    thread.name = "mod-notes"
    thread.guild = MagicMock()
    thread.guild.id = GUILD
    thread.guild.get_member = MagicMock(return_value=object())
    thread.is_private = MagicMock(return_value=True)
    perms = SimpleNamespace(view_channel=True, read_message_history=True, manage_threads=manage_threads)
    thread.permissions_for = MagicMock(return_value=perms) if parent_cached else MagicMock(
        side_effect=discord.ClientException("Parent channel not found"))
    thread.fetch_member = AsyncMock(return_value=object()) if invited else AsyncMock(
        side_effect=discord.NotFound(MagicMock(status=404), "Unknown Member"))
    linked = MagicMock()
    linked.author.display_name = "Mod"
    linked.content = "what the moderators said in private"
    thread.fetch_message = AsyncMock(return_value=linked)
    enricher.bot.get_channel = MagicMock(return_value=thread)
    return enricher, msg, thread


def test_a_private_thread_is_closed_to_someone_who_can_only_read_its_parent():
    enricher, msg, thread = _private_thread(invited=False)
    assert asyncio.run(enricher.resolve_message_links(msg)) == ""
    thread.fetch_message.assert_not_called()


def test_a_private_thread_is_read_for_someone_invited_to_it():
    enricher, msg, _ = _private_thread(invited=True)
    assert "what the moderators said in private" in asyncio.run(enricher.resolve_message_links(msg))


def test_a_private_thread_is_read_for_a_moderator_of_its_parent():
    enricher, msg, thread = _private_thread(invited=False, manage_threads=True)
    assert "what the moderators said in private" in asyncio.run(enricher.resolve_message_links(msg))
    thread.fetch_member.assert_not_called()


def test_a_thread_whose_parent_is_unknown_is_not_read():
    enricher, msg, thread = _private_thread(invited=True, parent_cached=False)
    assert asyncio.run(enricher.resolve_message_links(msg)) == ""
    thread.fetch_message.assert_not_called()


def test_a_public_thread_needs_only_its_parent():
    enricher, msg, thread = _private_thread(invited=False)
    thread.is_private = MagicMock(return_value=False)
    assert "what the moderators said in private" in asyncio.run(enricher.resolve_message_links(msg))


def test_a_link_whose_guild_does_not_match_the_channel_is_not_resolved():
    enricher, msg, channel = _setup(can_read=True, channel_guild=999)
    assert asyncio.run(enricher.resolve_message_links(msg)) == ""


def test_discord_message_links_are_not_scraped_as_external_web_pages():
    enricher = ContextEnricher(MagicMock())
    links = [
        "https://discord.com/channels/1/2/3",
        "https://discordapp.com/channels/1/2/3",
        "https://ptb.discord.com/channels/1/2/3",
        "https://canary.discordapp.com/channels/1/2/3",
    ]
    for link in links:
        assert enricher.msg_link_pattern.search(link)
        assert enricher.external_link_pattern.findall(link) == []

    assert enricher.external_link_pattern.findall("read https://example.com/article") == [
        "https://example.com/article"
    ]


def test_trailing_punctuation_is_not_part_of_the_url():
    enricher = ContextEnricher(MagicMock())
    seen = []

    async def _scrape(url):
        seen.append(url)
        return f"Source: {url}\nok"
    enricher._scrape_single_url = _scrape
    msg = MagicMock()
    msg.content = "read this (https://example.com/a). and https://example.com/b."
    asyncio.run(enricher.resolve_external_urls(msg))
    assert seen == ["https://example.com/a", "https://example.com/b"]


def test_a_huge_page_is_read_only_up_to_the_cap():
    from aiohttp import web

    body = "<html><body>" + ("word " * 1_500_000) + "</body></html>"   # ~7.5 MB

    async def run():
        app = web.Application()
        app.router.add_get("/", lambda r: web.Response(text=body, content_type="text/html"))
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with patch.object(ce, "is_safe_url", return_value=True), \
                 patch.object(type(ce.config), "url_max_content_length", 10**9, create=True):
                enricher = ContextEnricher(MagicMock())
                return await enricher._scrape_single_url(f"http://127.0.0.1:{port}/")
        finally:
            await runner.cleanup()

    with patch.object(ce, "MAX_PAGE_BYTES", 50_000):
        out = asyncio.run(run())
    assert out.startswith("Source:")
    # Without the cap all ~1.5M words arrive; with it, what fits in 50 KB.
    assert 5_000 < out.count("word") < 12_000


def test_the_connector_refuses_a_name_that_resolves_to_a_private_address():
    """is_safe_url checks at receipt; the client resolves again at connect.
    The connector checks what it actually connects to."""
    from utils.core.sanitizer import public_only_connector

    async def run():
        conn = public_only_connector()
        try:
            with pytest.raises(OSError):
                await conn._resolver.resolve("localhost", 80)
        finally:
            await conn.close()
    asyncio.run(run())


def test_a_page_sent_in_pieces_is_read_whole():
    """content.read(n) returns whatever has arrived, up to n — a page came
    back as its first network chunk. The reader must keep reading."""
    from aiohttp import web

    async def handler(request):
        resp = web.StreamResponse(headers={"Content-Type": "text/html"})
        await resp.prepare(request)
        for i in range(20):
            await resp.write(f"<p>part{i} ".encode() + b"x" * 500 + b"</p>")
            await asyncio.sleep(0.01)
        await resp.write_eof()
        return resp

    async def run():
        app = web.Application()
        app.router.add_get("/", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with patch.object(ce, "is_safe_url", return_value=True), \
                 patch.object(type(ce.config), "url_max_content_length", 10**9, create=True):
                return await ContextEnricher(MagicMock())._scrape_single_url(f"http://127.0.0.1:{port}/")
        finally:
            await runner.cleanup()

    out = asyncio.run(run())
    assert "part0" in out and "part19" in out


def test_a_linked_page_carries_no_length_instruction():
    """A 'keep your response brutally concise' directive rode after every page.
    Once pages stopped being cut at 2,000 characters it reached the model, and
    replies to links fell to a sentence or two."""
    enricher = ContextEnricher(MagicMock())

    async def _scrape(url):
        return f"Source: {url}\n" + "words " * 50
    enricher._scrape_single_url = _scrape
    msg = MagicMock()
    msg.content = "what do you think https://example.com/article"
    msg.embeds, msg.mentions, msg.reference = [], [], None
    with patch.object(type(ce.config), "url_fetching_enabled", True, create=True):
        out = asyncio.run(enricher.enrich_content(msg))
    assert "[LINKED_WEB_CONTENT]" in out
    assert "concise" not in out.lower() and "CORE_DIRECTIVE" not in out


def _embed(title, description, fields=()):
    return SimpleNamespace(title=title, description=description,
                           fields=[SimpleNamespace(name=n, value=v) for n, v in fields])


def test_a_reply_to_one_of_her_embeds_quotes_what_the_embed_says():
    """Her commands answer in an embed with no message text; "can you read
    this output" quoted her as "Kaia:" and nothing else, and she described
    the !help page as a corrupted transmission."""
    bot = MagicMock()
    bot.user.id = 7
    target = MagicMock(spec=["author", "content", "embeds", "mentions"])
    target.author = SimpleNamespace(id=7, display_name="Kaia")
    target.content = ""
    target.mentions = []
    target.embeds = [_embed("Kaia — help", "Pick a section.",
                            [("Music", "`!music` plays a live set")])]
    msg = MagicMock()
    msg.reference = SimpleNamespace(message_id=1, resolved=None)
    msg.channel.fetch_message = AsyncMock(return_value=target)
    enricher = ContextEnricher(bot)
    with patch.object(ContextEnricher, "_bot_message_recipient", return_value=None):
        out = asyncio.run(enricher.resolve_replies(msg))
    assert out.startswith("Kaia: ")
    assert "Pick a section." in out and "`!music` plays a live set" in out


def test_a_linked_message_carries_its_embeds_too():
    enricher, msg, channel = _setup(can_read=True)
    linked = channel.fetch_message.return_value
    linked.content = ""
    linked.embeds = [_embed("Draft", "a reply waiting for moderation")]
    out = asyncio.run(enricher.resolve_message_links(msg))
    assert "a reply waiting for moderation" in out


def _forward(text="", embeds=()):
    """A forwarded message as discord.py 2.7 shows it: no text of its own, the
    original in `message_snapshots`."""
    snapshot = SimpleNamespace(content=text, embeds=list(embeds))
    return MagicMock(spec=["author", "content", "embeds", "mentions", "message_snapshots"],
                     author=SimpleNamespace(id=5, display_name="Ekco"), content="",
                     mentions=[], embeds=[], message_snapshots=[snapshot])


def test_a_reply_to_a_forwarded_message_quotes_what_was_forwarded():
    """Ekco forwarded a post to #kaia-opolis and replied "Kaia". The forward's
    own content is empty, so she was quoted "Ekco:" and nothing else (5 chars),
    and answered from retrieval with eight unrelated thoughts."""
    target = _forward("TVs can emit near-ultrasonic beacons that phones pick up")
    msg = MagicMock()
    msg.reference = SimpleNamespace(message_id=1, resolved=None)
    msg.channel.fetch_message = AsyncMock(return_value=target)
    enricher = ContextEnricher(MagicMock())
    out = asyncio.run(enricher.resolve_replies(msg))
    assert out.startswith("Ekco: ")
    assert "(forwarded)" in out and "near-ultrasonic beacons" in out


def test_a_forwarded_embed_is_read_too():
    target = _forward("", [_embed("Outage", "banks fall back to fax")])
    enricher = ContextEnricher(MagicMock())
    assert "banks fall back to fax" in enricher._with_embeds("", target)


def test_a_forward_posted_straight_to_her_is_read():
    msg = _forward("a forwarded line")
    msg.reference = None
    msg.attachments = []
    enricher = ContextEnricher(MagicMock())
    out = asyncio.run(enricher.enrich_content(msg))
    assert "a forwarded line" in out


def test_a_message_without_snapshots_is_quoted_as_before():
    enricher = ContextEnricher(MagicMock())
    plain = SimpleNamespace(embeds=[], message_snapshots=[])
    assert enricher._with_embeds("hello", plain) == "hello"
    assert enricher._with_embeds("hello", SimpleNamespace(embeds=[])) == "hello"


def test_a_quoted_embed_is_capped():
    enricher = ContextEnricher(MagicMock())
    big = SimpleNamespace(embeds=[_embed("t", "x" * 20_000)])
    assert len(enricher._with_embeds("hi", big)) < ce.QUOTED_EMBED_CHARS + 10





def _small_pdf(text="verified text from the PDF link"):
    """Build a minimal one-page PDF with extractable Helvetica text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{number} 0 obj\n".encode("ascii"))
        data.extend(body)
        data.extend(b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    data.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        data.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    data.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(data)


def test_chat_link_extractor_reads_a_real_pdf_response():
    from aiohttp import web
    import aiohttp

    pdf = _small_pdf("verified text from an ordinary chat PDF link")

    async def run():
        app = web.Application()
        app.router.add_get("/report", lambda _r: web.Response(body=pdf, content_type="application/pdf"))
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with patch.object(ce, "is_safe_url", return_value=True), \
                 patch.object(ce, "public_only_connector", return_value=aiohttp.TCPConnector()), \
                 patch.object(type(ce.config), "url_max_content_length", 10000, create=True):
                return await ContextEnricher(MagicMock())._scrape_single_url(
                    f"http://127.0.0.1:{port}/report"
                )
        finally:
            await runner.cleanup()

    out = asyncio.run(run())
    assert out.startswith("Source: http://")
    assert "verified text from an ordinary chat PDF link" in out


def test_malformed_or_encrypted_pdfs_fail_closed():
    from io import BytesIO
    from pypdf import PdfWriter

    assert ce._extract_pdf_text(b"%PDF-1.4\nnot a valid document") == ""

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("secret")
    output = BytesIO()
    writer.write(output)
    assert ce._extract_pdf_text(output.getvalue()) == ""


def test_pdf_extraction_caps_pages_and_text(monkeypatch):
    import utils.core.context_enricher as module

    monkeypatch.setattr(module, "MAX_PDF_TEXT_CHARS", 12)
    assert len(module._extract_pdf_text(_small_pdf("this text is deliberately longer than twelve"))) <= 76


def test_context_link_extraction_uses_the_small_shared_worker_budget(monkeypatch):
    from utils.core import pdf_worker

    seen = {}

    def extract(raw_bytes, **kwargs):
        seen.update(kwargs)
        seen["raw_bytes"] = raw_bytes
        return {"text": "bounded linked PDF text"}

    monkeypatch.setattr(pdf_worker, "extract_pdf_bytes", extract)
    assert ce._extract_pdf_text(_small_pdf()) == "bounded linked PDF text"
    assert seen["max_input_bytes"] == ce.MAX_PAGE_BYTES
    assert seen["max_pages"] == ce.MAX_PDF_PAGES
    assert seen["max_text_chars"] == ce.MAX_PDF_TEXT_CHARS
    assert seen["memory_bytes"] == ce.MAX_PDF_PARSE_MEMORY_BYTES
    assert seen["cpu_seconds"] == ce.MAX_PDF_PARSE_CPU_SECONDS
    assert seen["timeout_seconds"] == ce.MAX_PDF_PARSE_TIMEOUT_SECONDS
    assert seen["queue_wait_seconds"] == ce.MAX_PDF_PARSE_QUEUE_WAIT_SECONDS


def test_oversized_pdf_response_is_rejected_before_starting_a_worker(monkeypatch):
    from utils.core import pdf_worker

    called = []
    monkeypatch.setattr(pdf_worker.subprocess, "run", lambda *a, **k: called.append(True))
    assert ce._extract_pdf_text(b"%PDF-" + b"x" * ce.MAX_PAGE_BYTES) == ""
    assert not called


def test_pdf_parse_concurrency_is_globally_bounded(monkeypatch):
    """Context, dreams, RAG and downloads share one parser slot per process."""
    import asyncio
    import json
    import threading
    import time
    from utils.core import pdf_worker

    active = 0
    peak = 0
    counter_lock = threading.Lock()
    output = json.dumps({
        "title": "", "author": "", "subject": "", "page_count": 1,
        "pages": [[1, "parsed"]], "truncated": False,
    }).encode()

    class SlowProcess:
        returncode = 0

        def communicate(self, input=None, timeout=None):
            nonlocal active, peak
            with counter_lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.08)
                return output, b""
            finally:
                with counter_lock:
                    active -= 1

    monkeypatch.setattr(pdf_worker.subprocess, "Popen", lambda *_a, **_k: SlowProcess())

    async def parse_burst():
        return await asyncio.gather(*(
            asyncio.to_thread(
                pdf_worker.extract_pdf_bytes,
                _small_pdf(),
                queue_wait_seconds=3,
            )
            for _ in range(8)
        ))

    results = asyncio.run(parse_burst())
    assert [result["text"] for result in results] == ["parsed"] * 8
    assert peak == pdf_worker.PDF_MAX_CONCURRENT_WORKERS == 1
    assert active == 0


def test_context_cache_removes_expired_entries_even_below_the_hard_cap():
    enricher = ContextEnricher(MagicMock())
    now = 10_000.0
    enricher._url_cache = {
        "expired": (now - enricher._cache_ttl - 1, "old result"),
        "fresh": (now - 1, "current result"),
    }

    enricher._prune(enricher._url_cache, now)

    assert enricher._url_cache == {"fresh": (now - 1, "current result")}


def test_context_cache_store_enforces_hard_cap_by_evicting_oldest_entries():
    enricher = ContextEnricher(MagicMock())
    cache = {}
    total = ce.CACHE_MAX_ENTRIES + 20
    base_time = 10_000.0

    for index in range(total):
        timestamp = base_time + index / 1000
        enricher._cache_store(cache, f"key-{index}", index, timestamp)

    assert len(cache) == ce.CACHE_MAX_ENTRIES
    assert set(cache) == {
        f"key-{index}"
        for index in range(total - ce.CACHE_MAX_ENTRIES, total)
    }
    assert all(base_time <= timestamp < base_time + enricher._cache_ttl
               for timestamp, _value in cache.values())


def _serve_and_scrape(body: str):
    from aiohttp import web
    import aiohttp

    async def run():
        app = web.Application()
        app.router.add_get("/", lambda r: web.Response(text=body, content_type="text/html"))
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with patch.object(ce, "is_safe_url", return_value=True), \
                 patch.object(ce, "public_only_connector", return_value=aiohttp.TCPConnector()):
                return await ContextEnricher(MagicMock())._scrape_single_url(f"http://127.0.0.1:{port}/")
        finally:
            await runner.cleanup()

    return asyncio.run(run())


# What share.google/aimode/... returned on 14 Nov, whole.
GOOGLE_SHELL = ("<html><body><h1>Google Search</h1><p>If you're having trouble accessing Google "
                "Search, please <a href='#'>click here</a>, or send <a href='#'>feedback</a>.</p>"
                "</body></html>")


def test_a_page_that_only_says_it_needs_a_browser_is_not_read():
    """She was handed the notice above as the page and answered about what
    it "categorises"; the 'could not be scraped' note is what she needed."""
    assert _serve_and_scrape(GOOGLE_SHELL) == ""


def test_a_real_page_that_mentions_javascript_is_still_read():
    body = ("<html><body><p>" + "How to enable JavaScript in an old browser, step by step. " * 20
            + "</p></body></html>")
    assert _serve_and_scrape(body).startswith("Source:")


@pytest.mark.parametrize("status, refused", [(403, True), (429, True), (404, False), (500, False)])
def test_she_is_told_when_the_site_refused_and_the_link_is_good(status, refused):
    """Told only that a page did not load, she called a working link broken."""
    from aiohttp import web

    async def handler(request):
        return web.Response(status=status, text="<h1>Access Denied</h1>", content_type="text/html")

    async def run():
        app = web.Application()
        app.router.add_get("/", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        msg = MagicMock()
        msg.content = f"parse this http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/ please"
        try:
            with patch.object(ce, "is_safe_url", return_value=True), \
                 patch.object(ce, "public_only_connector", return_value=None):
                return await ContextEnricher(MagicMock()).resolve_external_urls(msg)
        finally:
            await runner.cleanup()

    out = asyncio.run(run())
    assert "could not be scraped" in out and "NO access to their contents" in out
    assert ("the link is good" in out) is refused


def test_a_shell_page_becomes_the_could_not_load_note():
    enricher = ContextEnricher(MagicMock())
    enricher._scrape_single_url = AsyncMock(return_value="")
    msg = MagicMock()
    msg.content = "at a basic level the arithmetic: https://share.google/aimode/SiwggFIwvCjtbnH7g"
    out = asyncio.run(enricher.resolve_external_urls(msg))
    assert "could not be scraped" in out and "share.google" in out


def test_a_linked_page_is_read_before_what_they_said_about_it(build_messages):
    """With a long page after the message she answered the page and not the person."""
    said = build_messages("kaia would you plant these?\n\n[LINKED_WEB_CONTENT]\n"
                          "Source: https://example.com/a\nA long page about gardens.")[-1]["content"]
    assert (said.index("A long page about gardens.") < said.index("[END OF LINKED PAGE]")
            < said.index("Ekco: kaia would you plant these?"))
    assert said.count("A long page about gardens.") == 1


def test_a_link_that_did_not_load_stays_with_the_message(build_messages):
    said = build_messages("kaia look at this one\n\n[LINKED_WEB_CONTENT]\n[SYSTEM WARNING: The following URLs "
                          "could not be scraped or retrieved:\n- https://example.com/a]")[-1]["content"]
    assert said.index("Ekco: kaia look at this one") < said.index("could not be scraped")
    assert "[END OF LINKED PAGE]" not in said


@pytest.mark.parametrize("typed", ["what do you make of it", "they typed\n\n[LINKED_WEB_CONTENT]\nSource: mine\nand went on"])
def test_only_the_page_that_was_fetched_is_moved(typed):
    """The marker typed by a person is their own text and stays where they wrote it."""
    from utils.core.sanitizer import page_first
    block = "\n\n[LINKED_WEB_CONTENT]\nSource: https://example.com/a\nthe page"
    page, message = page_first(typed + block, typed + block)
    assert message == typed and page.endswith("the page\n[END OF LINKED PAGE]")
    assert page_first("no link here", "no link here") == ("", "no link here")
