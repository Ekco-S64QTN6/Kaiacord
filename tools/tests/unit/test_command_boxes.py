"""!explain and !news answer in the embed box, and no quoted text can break it."""
import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

from utils.commands.embed_style import clean, describe_source
from utils.news import brief as briefs

BRIEF = """---
title: Global News Brief - 2026-09-23
summary: A summary.
---
# NEWS_BRIEF: 2026-09-23

## EXECUTIVE_SUMMARY
The General Assembly opened with Iran on the agenda.

## GLOBAL_GEOPOLITICS
- Trump threatened Iran from the General Assembly podium in Manhattan.
- Rubio said a meeting with Pezeshkian remained possible.
- QUOTE: "We will act." - Somebody
## SECURITY_INCIDENTS
No verified developments today.
## SCIENCE_AND_HEALTH
- The AMOC has weakened for two decades.
"""


def test_clean_removes_what_broke_explain():
    text = ('how does rag feel ```ansi\n\x1b[1;37m#1\x1b[0m [1;33m2.0[0m ``` '
            '--- summary: "" keywords: [] --- # Interactions [2026-09-15 00:22:17] Ekco: hi')
    out = clean(text, 300)
    assert "```" not in out and "\x1b" not in out and "[1;" not in out
    assert "summary:" not in out and "Ekco: hi" in out


def test_sources_have_names_people_can_read():
    assert describe_source("user_logs/Tenno_Henka_919782120308752425/interactions_202608_archive.md") \
        == "💬 Tenno Henka · chat · Aug 2026"
    assert describe_source("user_logs/Ekco_177011971818782721/user_profile.md") == "👤 Ekco · profile"
    assert describe_source("news/daily/news_brief_20260923.md") == "📰 News brief · Sep 23"
    assert describe_source("books/Book - Neuromancer by William Gibson.md") == "📖 Neuromancer by William Gibson"


def test_brief_parses_into_numbered_stories():
    b = briefs.parse(BRIEF, datetime(2026, 9, 23))
    assert b.summary.startswith("The General Assembly")
    assert "SECURITY_INCIDENTS" not in b.sections          # "no verified developments"
    assert b.quotes["GLOBAL_GEOPOLITICS"].startswith('"We will act."')
    stories = briefs.headlines(b)
    assert [s.number for s in stories] == [1, 2, 3]
    assert stories[2].section == "SCIENCE_AND_HEALTH"


def test_related_needs_a_shared_name_that_is_not_everywhere():
    b = briefs.parse(BRIEF, datetime(2026, 9, 23))
    earlier = briefs.parse("## GLOBAL_GEOPOLITICS\n- Manhattan traffic slowed as the General Assembly began.\n"
                           "- Pezeshkian arrives for the General Assembly next week.\n"
                           "- Crop yields fell in the Midwest.\n", datetime(2026, 9, 21))
    story = briefs.headlines(b)[0]
    _, before = briefs.related(story, b, [earlier])
    texts = [t for _, t in before]
    assert any("Manhattan" in t for t in texts)
    assert not any("Crop" in t for t in texts)


def _msg(content):
    msg = MagicMock()
    msg.content = content
    msg.author.name = "Ekco"
    msg.channel.id = 7
    msg.channel.send = AsyncMock()
    return msg


def test_explain_n_sends_an_embed_even_for_a_fenced_query():
    from utils.commands.explain_handler import handle_explain_command
    from utils.infrastructure.monitoring import retrieval_trace
    retrieval_trace.clear()
    retrieval_trace.record("look ```ansi\n\x1b[1;37mx\x1b[0m``` here", 0.8, [
        {"score": 2.0, "content": "---\nsummary: x\n---\n[2026-09-15 00:22:17] Ekco: hello there",
         "metadata": {"file_path": "/k/knowledge_base/user_logs/Ekco_1/interactions_20260915.md",
                      "source_type": "user_logs", "retrieval_method": "hybrid"}}], channel=7)
    msg = _msg("!explain")
    asyncio.run(handle_explain_command(MagicMock(), msg, AsyncMock()))
    embed = msg.channel.send.call_args.kwargs["embed"]
    assert "```" not in embed.description and "\x1b" not in embed.description
    assert "**1.** 💬 Ekco · chat · Sep 15" in embed.description
    # !explain 1 opens that source and shows the passage she was given.
    msg = _msg("!explain 1")
    asyncio.run(handle_explain_command(MagicMock(), msg, AsyncMock()))
    detail = msg.channel.send.call_args.kwargs["embed"]
    assert detail.title.startswith("📚  Source 1") and "hello there" in detail.description
    retrieval_trace.clear()


def test_explain_tells_what_was_found_from_what_she_was_given():
    from utils.commands.explain_handler import handle_explain_command
    from utils.infrastructure.monitoring import retrieval_trace
    retrieval_trace.clear()
    paths = [f"/k/knowledge_base/library/Book - {t} by A.md" for t in ("One", "Two")]
    retrieval_trace.record("q", 0.8, [{"content": "x", "metadata": {"file_path": p}} for p in paths], channel=7)
    retrieval_trace.fitted(7, [], since=retrieval_trace.recent(1)[0]["ts"] + 1)    # a later turn, which searched nothing
    assert "fitted" not in retrieval_trace.recent(1)[0]["nodes"][0]
    retrieval_trace.fitted(7, [(paths[0], "x")], since=0)
    msg = _msg("!explain")
    asyncio.run(handle_explain_command(MagicMock(), msg, AsyncMock()))
    one, two = msg.channel.send.call_args.kwargs["embed"].description.splitlines()[-2:]
    assert "no room" not in one and "found, no room to read it" in two
    retrieval_trace.clear()


def test_explain_shows_the_passage_that_went_in_and_as_much_of_it_as_did():
    """Two passages of one book were both called read when one had room, and a talk that was
    cut at its older end was shown by the lines that were cut."""
    from utils.core.context_optimizer import ContextOptimizer
    from utils.infrastructure.monitoring import retrieval_trace
    retrieval_trace.clear()
    talk = "\n".join(f"[2026-12-01 10:{i:02d}:00] Ekco: line number {i} of what was said" for i in range(60))
    book, log = "/k/knowledge_base/library/Book - One by A.md", "/k/knowledge_base/user_logs/Ekco_1/interactions_20261201.md"
    nodes = [{"content": "the first passage " * 40, "metadata": {"file_path": book, "source_type": "general_knowledge"}},
             {"content": talk, "metadata": {"file_path": log, "source_type": "user_logs"}},
             {"content": "another passage " * 900, "metadata": {"file_path": book, "source_type": "general_knowledge"}}]
    retrieval_trace.record("q", 0.8, nodes, channel=7)
    optimizer = ContextOptimizer()
    fitted = optimizer.optimize_context(category="chat", persona="p", rag_nodes=nodes[:2], history=[], user_msg_text="q")
    label, _, _ = fitted["passages"][1][1].partition("\n")
    assert [p for p, _ in fitted["passages"]] == [book, log] and label.startswith("[CONVERSATION HISTORY")
    cut = (log, f"{label}\n" + "\n".join(talk.splitlines()[40:]))
    retrieval_trace.fitted(7, [fitted["passages"][0], cut], since=0)
    first, said, second = retrieval_trace.recent(1)[0]["nodes"]
    assert (first["fitted"], said["fitted"], second["fitted"]) == (True, True, False)
    assert "line number 40" in said["head"] and "line number 0 " not in said["head"]
    assert not any("_text" in n for n in (first, said, second))
    retrieval_trace.clear()


def test_explain_shows_only_what_was_asked_in_its_own_channel():
    from utils.commands.explain_handler import handle_explain_command
    from utils.infrastructure.monitoring import retrieval_trace
    retrieval_trace.clear()
    retrieval_trace.record("asked here", 0.8, [], channel="7")
    retrieval_trace.record("asked in another channel", 0.8, [], channel="8")
    retrieval_trace.record("a background retrieval", 0.8, [], channel="global")
    for command in ("!explain", "!explain 0", "!explain back 0"):
        msg = _msg(command)
        asyncio.run(handle_explain_command(MagicMock(), msg, AsyncMock()))
        embed = msg.channel.send.call_args.kwargs["embed"]
        assert "asked here" in embed.description and "another" not in embed.description
    retrieval_trace.clear()


def test_flag_flags_the_sources_this_channel_was_shown():
    from utils.commands.audit_handler import handle_flag_command
    from utils.infrastructure.monitoring import retrieval_trace
    retrieval_trace.clear()
    retrieval_trace.record("q", 0.8, [{"node_id": "a", "metadata": {}},
                                      {"node_id": "b", "metadata": {}}], channel=7)
    retrieval_trace.record("elsewhere", 0.8, [{"node_id": "z", "metadata": {}}], channel=8)
    ctx = MagicMock()
    ctx.config.get = lambda key, default=None: default
    ctx.config.is_owner.return_value = True
    ctx.rag.flag_nodes.return_value = 2
    msg = _msg("!flag hedge density")
    asyncio.run(handle_flag_command(ctx, msg, AsyncMock()))
    ctx.rag.flag_nodes.assert_called_once_with(["a", "b"], "hedge_density")
    assert msg.channel.send.call_args.kwargs["embed"].title == "🏷️  Flagged"
    retrieval_trace.clear()


def test_news_number_opens_the_story_the_list_numbered(tmp_path, monkeypatch):
    from utils.commands import news_handler
    daily = tmp_path / "daily"
    daily.mkdir()
    (daily / "news_brief_20260923.md").write_text(BRIEF, encoding="utf-8")
    monkeypatch.setattr(briefs, "NEWS_DIR", tmp_path)
    monkeypatch.setattr(briefs.brief_files, "__defaults__", (tmp_path,))

    msg = _msg("!news")
    asyncio.run(news_handler.handle_news_command(MagicMock(), msg, AsyncMock()))
    overview = msg.channel.send.call_args.kwargs["embed"]
    assert "**3.** The AMOC has weakened for two decades" in "\n".join(f.value for f in overview.fields)

    msg = _msg("!news 3")
    asyncio.run(news_handler.handle_news_command(MagicMock(), msg, AsyncMock()))
    story = msg.channel.send.call_args.kwargs["embed"]
    assert story.title == "📰  Story 3 · Science And Health"
    assert "AMOC" in story.description


def test_command_handlers_reply_in_the_box_not_raw_code_blocks():
    """A reply built as a code block around text is one fence away from breaking."""
    import re
    from pathlib import Path
    send = re.compile(r"""(?:send|send_message|edit(?:_message)?)\(\s*(?:content=)?f?["']```""")
    offenders = []
    for path in sorted(Path("utils/commands").glob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if send.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{path}:{n}")
    assert offenders == []


def test_explain_lists_each_source_once_by_name():
    from utils.commands.explain_handler import render_sources
    rows = [{"score": 1.0, "source": "documents/Architecture - HyMem Hybrid Memory Systems.md",
             "head": "HyMem page 1"}] * 8
    embed = render_sources("t", "q", 1.0, 16, rows, "f", when="6 min ago")
    lines = [l for l in embed.description.splitlines() if l.startswith("**")]
    assert lines == ["**1.** 📄 HyMem Hybrid Memory Systems · 8 passages"]
    assert "score" not in embed.description and "HyMem page 1" not in embed.description
    assert "6 min ago" in embed.description


def test_a_pasted_link_is_not_a_request_for_a_stored_document():
    from utils.core.kaia_rag_query import RAGQueryMixin
    turn = ("Kaia, https://pastebin.com/raw/abc\n\n[LINKED_WEB_CONTENT]\n"
            "This document summarizes your memory systems report.\n")
    own = RAGQueryMixin._own_words(turn)
    assert "document" not in own and "pastebin" not in own
    assert not RAGQueryMixin._is_document_request(own)
    assert RAGQueryMixin._is_document_request(
        RAGQueryMixin._own_words("kaia summarize the HyMem paper"))


def test_snapshot_writes_local_times_and_names_not_mention_ids(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from utils.commands import snapshot_handler
    from utils.core import rag_utils
    from utils.infrastructure.system.yaml_config import config
    monkeypatch.setattr(config, "is_owner", lambda *a, **k: True)
    real_get = config.get
    monkeypatch.setattr(config, "get", lambda key, default=None:
                        str(tmp_path) if key == "paths.knowledge_base" else real_get(key, default))
    monkeypatch.setattr(rag_utils, "request_reindex", lambda: None)

    when = datetime(2026, 9, 24, 18, 5, tzinfo=timezone.utc)
    history = []
    for i in range(3):
        m = MagicMock()
        m.content = "hey <@123> look at this long enough message"
        m.clean_content = "hey @Starkind look at this long enough message"
        m.created_at = when
        m.author.display_name, m.author.bot = "Ekco", False
        history.append(m)

    async def _history(limit):
        for m in history:
            yield m

    msg = _msg("!snapshot")
    msg.channel.history = _history
    msg.channel.name = "general"
    asyncio.run(snapshot_handler.handle_snapshot_command(MagicMock(), msg, AsyncMock()))

    [saved] = (tmp_path / "runtime" / "snapshots").glob("*.md")
    text = saved.read_text(encoding="utf-8")
    assert "<@123>" not in text and "@Starkind" in text
    assert f"[{when.astimezone().strftime('%H:%M')}] Ekco:" in text
    assert msg.channel.send.call_args.kwargs["embed"].title == "📸  Snapshot"


def test_a_full_reindex_removes_every_node_before_re_embedding():
    """Clearing only the manifest made every file look new, and new files are
    indexed without removing what they had: --full doubled the index."""
    import threading
    from types import SimpleNamespace
    from utils.commands.reindex_handler import _wipe
    deleted = {}
    index = lambda ids: SimpleNamespace(storage_context=SimpleNamespace(
        docstore=SimpleNamespace(docs={i: None for i in ids})))
    persistence_lock = threading.RLock()
    rag = SimpleNamespace(
        _index_lock=threading.RLock(), _data_lock=threading.RLock(),
        _get_persistence_transaction_lock=lambda: persistence_lock,
        indices={"knowledge": index(["a", "b"]), "logs": index(["c"])},
        bm25_cache={"knowledge": object()}, indexed_files={"/x.md": {}}, _file_to_nodes={"/x.md": ["a"]},
        persist_needed=False,
        _delete_nodes=lambda itype, ids: deleted.setdefault(itype, list(ids)) and len(ids))
    assert _wipe(rag) == 3
    assert deleted == {"knowledge": ["a", "b"], "logs": ["c"]}
    assert rag.indexed_files == {} and rag._file_to_nodes == {} and rag.bm25_cache == {}


def test_help_offers_only_constructs_flag_accepts():
    from utils.commands.audit_handler import VALID_CONSTRUCTS
    from utils.commands.help_handler import _reference_values
    constructs, palettes = _reference_values()
    assert set(constructs) == VALID_CONSTRUCTS and "void" in palettes


def test_explain_back_steps_to_an_earlier_retrieval():
    from utils.commands.explain_handler import handle_explain_command
    from utils.infrastructure.monitoring import retrieval_trace
    retrieval_trace.clear()
    retrieval_trace.record("older question", 0.8, [], channel=7)
    retrieval_trace.record("newer question", 0.8, [], channel=7)
    msg = _msg("!explain back")
    asyncio.run(handle_explain_command(MagicMock(), msg, AsyncMock()))
    assert "older question" in msg.channel.send.call_args.kwargs["embed"].description
    retrieval_trace.clear()



def test_news_overview_warns_when_only_an_older_global_brief_is_filed():
    """A failed generation must not make yesterday's brief look like today's."""
    from utils.commands import news_handler

    brief = briefs.parse(BRIEF, datetime(2026, 9, 23))
    embed, _ = news_handler.overview_embed(brief)

    status = next(field for field in embed.fields if field.name == "Brief status")
    assert "Sep 23" in status.value
    assert "news technology" in status.value


def test_news_no_global_brief_points_to_the_independent_technology_feed(monkeypatch):
    from utils.commands import news_handler

    monkeypatch.setattr(news_handler, "_load", lambda _with_background: (None, []))
    msg = _msg("!news")
    asyncio.run(news_handler.handle_news_command(MagicMock(), msg, AsyncMock()))
    embed = msg.channel.send.call_args.kwargs["embed"]
    assert "news technology" in embed.description



def test_category_news_requests_all_six_items_it_renders():
    from types import SimpleNamespace
    from utils.commands.news_handler import handle_news_command

    news = [
        {"text": f"Technology headline {n} with useful verified detail."}
        for n in range(1, 7)
    ]
    manager = SimpleNamespace(get_news_async=AsyncMock(return_value=news))
    ctx = SimpleNamespace(news_manager=manager)
    msg = _msg("!news technology")

    asyncio.run(handle_news_command(ctx, msg, AsyncMock()))

    manager.get_news_async.assert_awaited_once_with("technology", limit=6)
    embed = msg.channel.send.call_args.kwargs["embed"]
    assert "Technology headline 6" in embed.description


def test_two_turns_at_once_each_mark_their_own_searches():
    """The newest search in the channel was marked, whoever it was made for, and of one turn's
    searches only the last."""
    from utils.infrastructure.monitoring import retrieval_trace as rt
    rt.clear()
    node = lambda p: {"content": f"text of {p}", "metadata": {"file_path": p, "source_type": "general_knowledge"}}
    given = lambda *paths: [(p, f"text of {p}") for p in paths]

    async def turn(name, searched, asked):
        rt.begin_turn()
        for p in (f"/k/{name}1.md", f"/k/{name}2.md"):
            rt.record(name, 0.8, [node(p)], channel=7)
        searched.set()
        await asked.wait()
        await asyncio.to_thread(rt.fitted, 7, given(f"/k/{name}1.md", f"/k/{name}2.md"), 0)

    async def both():
        a, b = asyncio.Event(), asyncio.Event()
        await asyncio.gather(turn("ada", a, b), turn("bea", b, a))
    asyncio.run(both())
    assert [n["fitted"] for t in rt.recent(4) for n in t["nodes"]] == [True] * 4
    rt.clear()
