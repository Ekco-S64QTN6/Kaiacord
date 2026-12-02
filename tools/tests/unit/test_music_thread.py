"""The Project 1999 music thread: what the sheet keeps, what a run reads, what is downloaded."""
import importlib.util
from pathlib import Path

import pytest

from utils.audio.library import Record

ROOT = Path(__file__).resolve().parents[3]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def thread(tmp_path, monkeypatch):
    m = _load("_music_thread", "tools/social/scrape_music_thread.py")
    for name in ("CHECKPOINT_SCRAPE", "CHECKPOINT_URLS", "CHECKPOINT_RESOLVED", "CHECKPOINT_ENRICHED",
                 "CHECKPOINT_TEXT_EXTRACTED", "CHECKPOINT_WAYBACK_TRIED", "OUTPUT_CSV"):
        monkeypatch.setattr(m, name, tmp_path / getattr(m, name).name)
    monkeypatch.setattr(m, "WORK_DIR", tmp_path)
    return m


URL = "https://www.youtube.com/watch?v="
SHEET = [
    {"Count": "2", "Artist": "Muse", "Song": "Knights Of Cydonia", "Album": "HAARP", "Year": "2008", "Genre": "Alternative Rock",
     "Posted By": "baub, eddrick", "Thread Pages": "137, 563", "YouTube URLs": f"{URL}aaaaaaaaaaa, {URL}bbbbbbbbbbb"},
    {"Count": "1", "Artist": "Slayer", "Song": "Raining Blood", "Album": "", "Year": "", "Genre": "",
     "Posted By": "Baler", "Thread Pages": "772", "YouTube URLs": f"{URL}ccccccccccc"},
]


def _entry(artist, song, url, poster="Ekco", page=780, **kw):
    return {url: {"status": "resolved", "artist": artist, "song": song, "poster": poster, "page": page, **kw}}


def test_a_new_post_is_added_to_the_song_it_is_and_no_row_is_lost(thread):
    new = {**_entry("muse", "knights of cydonia", URL + "ddddddddddd"),
           **_entry("Modest Mouse", "Float On", URL + "eeeeeeeeeee", genre="Indie Rock"),
           **_entry("Slayer", "Raining Blood", URL + "ccccccccccc")}          # already filed
    rows = thread.merge_rows(SHEET, new)
    assert len(rows) == 3
    muse = rows[0]
    assert (muse["Artist"], muse["Count"], muse["Album"]) == ("Muse", 3, "HAARP")
    assert muse["Posted By"] == "baub, eddrick, Ekco" and muse["Thread Pages"] == "137, 563, 780"
    assert next(r for r in rows if r["Artist"] == "Slayer")["Count"] == 1
    assert next(r for r in rows if r["Artist"] == "Modest Mouse")["Genre"] == "Indie Rock"


def test_the_sheet_comes_back_as_it_was_when_nothing_is_new(thread):
    rows = thread.merge_rows(SHEET, {})
    assert [{k: str(v) for k, v in r.items()} for r in rows] == SHEET


def test_a_run_with_no_checkpoint_starts_where_the_sheet_ends(thread, monkeypatch):
    monkeypatch.setattr(thread, "sheet_rows", lambda: SHEET)
    cp = thread.start_checkpoint()
    assert cp["last_page"] == 771 and URL + "ccccccccccc" in cp["known"]


def test_pages_saved_from_a_browser_are_read_and_known_songs_are_not_new(thread, monkeypatch, tmp_path):
    monkeypatch.setattr(thread, "sheet_rows", lambda: SHEET)
    monkeypatch.setattr(thread, "page_text", thread.page_text)
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "772.html").write_text(f'<div id="post_message_1">{URL}ccccccccccc</div>')
    (pages / "773.html").write_text(f'<div id="post_message_2"><iframe src="https://www.youtube.com/embed/fffffffffff"></div>')
    (pages / "12.html").write_text(f'<div id="post_message_3">{URL}ggggggggggg</div>')
    assert list(thread.stage_scrape(pages_dir=pages)) == [URL + "fffffffffff"]
    assert thread.load_json(thread.CHECKPOINT_SCRAPE)["last_page"] == 773


def test_a_browser_check_is_named_and_nothing_is_marked_read(thread, monkeypatch):
    class Challenge:
        status_code, headers = 403, {"cf-mitigated": "challenge"}

    class Session:
        headers = {}

        def get(self, *a, **kw):
            return Challenge()

    monkeypatch.setattr(thread, "sheet_rows", lambda: SHEET)
    monkeypatch.setattr(thread.requests, "Session", Session)
    with pytest.raises(thread.ThreadClosed, match="--pages-dir"):
        thread.stage_scrape()
    assert not thread.CHECKPOINT_SCRAPE.exists()


def test_the_thread_says_how_many_pages_it_has(thread):
    assert thread.last_page_of('<td class="vbmenu_control">Page 3 of 794</td>') == 794


def test_an_upload_fills_blank_genres_and_leaves_the_rest(thread, monkeypatch, tmp_path):
    from utils.audio import genre_lookup
    monkeypatch.setattr(thread, "sheet_rows", lambda: SHEET)
    monkeypatch.setattr(genre_lookup.Genres, "genre", lambda s, a, **k: {"Slayer": "Metal", "Muse": "Pop"}.get(a, ""))
    monkeypatch.setattr(genre_lookup.Songs, "genre", lambda s, *a, **k: "")
    sent = {}
    monkeypatch.setattr(thread, "upload_to_sheets", lambda rows, fields: sent.update(rows=rows, fields=fields))
    thread.stage_upload()
    assert {r["Artist"]: r["Genre"] for r in sent["rows"]} == {"Muse": "Alternative Rock", "Slayer": "Metal"}


def test_an_upload_that_would_shrink_the_sheet_is_refused(thread, monkeypatch):
    sent = []
    monkeypatch.setattr(thread, "sheet_rows", lambda: SHEET)
    monkeypatch.setattr(thread, "merge_rows", lambda base, entries: base[:1])
    monkeypatch.setattr(thread, "upload_to_sheets", lambda *a: sent.append(a))
    with pytest.raises(RuntimeError, match="nothing was uploaded"):
        thread.stage_upload()
    assert not sent


# ── what is downloaded ────────────────────────────────────────────────────

@pytest.fixture
def fetcher():
    return _load("_thread_download", "tools/social/download_thread_music.py")


def _row(artist, song, video, posted="Someone", count="1"):
    return {"Artist": artist, "Song": song, "YouTube URLs": URL + video, "Posted By": posted, "Count": count}


def test_only_songs_of_a_wanted_genre_are_candidates(fetcher):
    genre = {"Modest Mouse": "Indie Rock", "Bach": "Classical"}.get
    found = fetcher.tracks([_row("Modest Mouse", "Float On", "a" * 11), _row("Modest Mouse", "Float On (Live)", "b" * 11),
                            _row("Modest Mouse", "Good News Full Album", "c" * 11), _row("Bach", "Air", "d" * 11),
                            {"Artist": "X", "Song": "Y", "YouTube URLs": "text://page1"}], lambda a, s: genre(a) or "")
    assert [t.song for t in found] == ["Float On"]


def test_a_group_is_filled_to_what_it_lacks_without_repeats(fetcher, monkeypatch):
    monkeypatch.setattr(fetcher, "GROUPS", {"Rock & Alternative": (4, {"Indie Rock"}), "House & Disco": (1, {"House"})})
    crate = [Record("/m/1.mp3", "Modest Mouse", "Dashboard (Official Music Video)", 136, "9A", "Indie Rock"),
             Record("/m/2.mp3", "Stardust", "Music Sounds Better", 124, "9A", "House")]
    found = fetcher.tracks(
        [_row("Modest Mouse", "Dashboard", "a" * 11), _row("Modest Mouse", "Float On", "b" * 11),
         _row("Modest Mouse", "3rd Planet", "c" * 11), _row("Pixies", "Debaser", "d" * 11),
         _row("Beck", "E-Pro", "e" * 11, posted="Ekco"), _row("Cake", "Never There", "f" * 11)],
        lambda a, s: "Indie Rock")
    picks = fetcher.choose(found, crate, {"d" * 11}, lambda t: 0.5, own="Ekco")
    assert picks["House & Disco"] == []
    got = [t.song for t in picks["Rock & Alternative"]]
    assert got[0] == "E-Pro" and "Dashboard" not in got and "Debaser" not in got
    assert len(got) == 3 and sum(t.artist == "Modest Mouse" for t in picks["Rock & Alternative"]) == 1


def test_the_download_is_the_one_download_music_sh_makes(fetcher, tmp_path):
    cmd = fetcher.command(tmp_path, tmp_path / "urls", tmp_path / "done")
    joined = " ".join(cmd)
    for part in ("--audio-format mp3", "--audio-quality 0", "--embed-thumbnail", "--embed-metadata", "--ignore-errors",
                 "--no-overwrites", f"--download-archive {tmp_path}/downloaded.txt", f"-o {tmp_path}/%(title)s.%(ext)s"):
        assert part in joined
