"""Dream triage weighs what a log is about, not the letters in it."""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace


def test_salience_counts_whole_words(tmp_path):
    from utils.core.kaia_dream import DreamEngine
    engine = DreamEngine.__new__(DreamEngine)
    logs = tmp_path / "user_logs" / "Ekco_1"
    logs.mkdir(parents=True)
    said = logs / "a.md"
    said.write_text("he said that. she said this. i disagreed, they said." * 3)
    sad = logs / "b.md"
    sad.write_text("i am sad. i agree. " * 3)
    assert asyncio.run(engine._compute_emotional_salience(said)) < asyncio.run(
        engine._compute_emotional_salience(sad))


def _engine():
    from utils.core.kaia_dream import DreamEngine
    return DreamEngine.__new__(DreamEngine)


def test_the_biggest_folder_does_not_take_the_night():
    """Hundreds of briefs beside a few books and documents, drawn from one pile,
    left her dreaming about the news and little else."""
    today = datetime.now().strftime("%Y%m%d")
    logs = [Path(f"user_logs/Ekco_1/interactions_2026{i:04d}.md") for i in range(400)]
    kinds = {"news": [Path(f"news/daily/news_brief_{today}_{i}.md") for i in range(600)],
             "books": [Path("books/Book - A.md"), Path("books/Book - B.md")],
             "documents": [Path(f"documents/Lore - {i}.md") for i in range(5)]}
    for _ in range(20):
        drawn = [path.parts[0] for path, _salience in _engine()._draw_others(logs, kinds, 4)]
        assert sorted(drawn) == ["books", "documents", "news", "user_logs"]


def test_old_news_is_not_dreamed_on():
    now = datetime.now()
    recent = Path(f"news/daily/news_brief_{now - timedelta(days=5):%Y%m%d}.md")
    old = [Path(f"news/archive/news_brief_{now - timedelta(days=90 + i):%Y%m%d}.md") for i in range(50)]
    drawn = _engine()._draw_others([], {"news": [*old, recent, Path("news/undated.md")]}, 4)
    assert [path for path, _salience in drawn] == [recent]


def test_a_short_night_takes_what_there_is():
    assert _engine()._draw_others([], {}, 4) == []
    assert len(_engine()._draw_others([], {"books": [Path("books/a.md")] * 9}, 4)) == 4
    assert _engine()._draw_others([Path("a.md")], {}, 0) == []
