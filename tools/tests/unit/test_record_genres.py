"""Filing a genre for the records the catalog could only call "Electronic"."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def rg():
    spec = importlib.util.spec_from_file_location("_record_genres", ROOT / "tools/maintenance/record_genres.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(artist, title, genre="Electronic"):
    return {"filename": f"{title}.mp3", "filepath": f"/m/{title}.mp3", "artist": artist, "title": title, "genre": genre}


def test_the_artist_says_unless_the_title_does(rg):
    by = {"Modest Mouse": "Indie Rock", "Kate Bush": "Pop"}
    look = lambda a, t: by.get(a, "")
    assert rg.settle(_row("Modest Mouse", "Dashboard"), "", look) == ("Indie Rock", "")
    assert rg.settle(_row("Kate Bush", "Running Up That Hill (DnB Remix)"), "", look) == ("Drum & Bass", "")
    assert rg.settle(_row("Nobody", "Something"), "", look) == ("", "")


@pytest.mark.parametrize("title", ["Full House", "House of Cards", "Tranceport", "Discothèque", "Jungleland"])
def test_a_word_in_a_name_is_not_a_genre_for_every_title(rg, title):
    # Only a bracketed or trailing genre word, or one with a mix word beside it, is one.
    assert rg.title_genre(_row("X", title)) == ""


@pytest.mark.parametrize("title, genre", [
    ("Running Up That Hill (DnB Remix)", "Drum & Bass"), ("Back To Life [Deep House]", "Deep House"),
    ("Blue Monday - Techno Remix", "Techno"), ("Close To Me (Italo Disco Mix)", "Disco"),
    ("DRUM AND BASS MIX", "Drum & Bass"), ("Her Eyes (phonk)", "Phonk")])
def test_a_genre_a_title_names_as_its_version(rg, title, genre):
    assert rg.title_genre(_row("X", title)) == genre


def test_youtubes_description_names_an_unknown_artist(rg):
    text = "Provided to YouTube by Label Worx\n\nDrifting Away · Lange · Skye\n\nDrifting Away\n"
    assert rg.named_by_youtube(text) == "Lange"
    assert rg.settle(_row("Unknown", "Drifting Away"), text, lambda a, t: "Trance" if a == "Lange" else "") == ("Trance", "Lange")
    assert rg.named_by_youtube("Subscribe · like · share") == ""


def test_only_unclassed_records_are_changed_and_the_old_catalog_is_kept(rg, tmp_path, monkeypatch, capsys):
    catalog = tmp_path / "dj_catalog.json"
    rows = [_row("Modest Mouse", "Dashboard"), _row("BICEP", "Glue", "House"), _row("Nobody", "Something")]
    catalog.write_text(json.dumps(rows))
    tagged = []

    class Done:
        returncode, stdout = 0, "{}"

    def run(cmd, **kw):
        if cmd[2] == rg._WRITE:
            tagged.extend(json.loads(kw["input"]))
        return Done()

    class Known:
        def genre(self, artist, *a, **kw):
            return "Indie Rock" if artist == "Modest Mouse" else "Techno" if artist == "BICEP" else ""

        def save(self):
            pass

    monkeypatch.setattr(rg.subprocess, "run", run)
    monkeypatch.setattr(rg, "Genres", Known)
    monkeypatch.setattr(rg, "Songs", type("NoSongs", (), {"genre": lambda *a, **k: "", "save": lambda s: None}))
    monkeypatch.setattr(sys, "argv", ["record_genres", "--catalog", str(catalog)])
    assert rg.main() == 0 and json.loads(catalog.read_text()) == rows and not tagged
    monkeypatch.setattr(sys, "argv", ["record_genres", "--catalog", str(catalog), "--apply"])
    assert rg.main() == 0
    assert [r["genre"] for r in json.loads(catalog.read_text())] == ["Indie Rock", "House", "Electronic"]
    assert [t["path"] for t in tagged] == ["/m/Dashboard.mp3"]
    assert json.loads(next(tmp_path.glob("*before_genres*")).read_text()) == rows
    assert "? Something.mp3" in capsys.readouterr().out


def test_a_genre_filed_by_hand_changes_a_classed_record_too(rg, tmp_path, monkeypatch):
    catalog = tmp_path / "dj_catalog.json"
    catalog.write_text(json.dumps([_row("BICEP", "Glue", "House")]))
    monkeypatch.setattr(rg.subprocess, "run", lambda *a, **k: type("D", (), {"returncode": 0, "stdout": "{}"}))
    monkeypatch.setattr(sys, "argv", ["record_genres", "--catalog", str(catalog), "--no-lookup", "--set", "bicep glue=Breakbeat", "--apply"])
    assert rg.main() == 0
    assert json.loads(catalog.read_text())[0]["genre"] == "Breakbeat"
