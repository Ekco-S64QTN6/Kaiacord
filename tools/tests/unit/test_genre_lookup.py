"""What kind of music an artist or a song is, from MusicBrainz and Deezer."""
import pytest

from utils.audio import genre_lookup


@pytest.mark.parametrize("tags, genre", [
    ([(11, "indie rock"), (6, "alternative rock"), (2, "american")], "Indie Rock"),
    ([(17, "trip hop"), (8, "electronic"), (7, "downtempo")], "Trip-Hop"),
    ([(9, "electronic"), (4, "trance"), (1, "british")], "Trance"),
    ([(30, "rock"), (2, "new wave")], "Rock"),
    ([(5, "seen live"), (1, "favourites")], ""),
    ([(3, "melodic death metal")], "Metal"),
    ([(2, "east coast hip hop")], "Hip-Hop"),
    ([(0, "house")], ""),
])
def test_an_artists_genre_is_its_most_voted_specific_tag(tags, genre):
    assert genre_lookup.best(tags) == genre


class _Response:
    def __init__(self, artists, status=200):
        self.status_code, self._artists = status, artists

    def raise_for_status(self):
        pass

    def json(self):
        return {"artists": self._artists}


class _Session:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def get(self, *a, **kw):
        self.asked += 1
        return self.answers.pop(0)


def test_an_artist_is_asked_about_once_and_a_busy_server_is_asked_again(tmp_path):
    session = _Session(_Response([], 503), _Response([{"name": "Modest Mouse", "tags": [{"count": 11, "name": "indie rock"}]}]))
    g = genre_lookup.Genres(tmp_path / "g.json", session, sleep=lambda s: None)
    assert g.genre("Modest Mouse") == "Indie Rock" and g.genre("modest mouse") == "Indie Rock"
    assert session.asked == 2
    g.save()
    assert genre_lookup.Genres(tmp_path / "g.json", _Session()).genre("Modest Mouse") == "Indie Rock"


class _Deezer:
    """Answers search then album, as Deezer does."""
    headers: dict = {}

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def get(self, url, **kw):
        self.asked += 1
        data = self.answers.pop(0)

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return data
        return R()


def test_a_songs_genre_and_rank_are_its_own_artists(tmp_path):
    api = _Deezer({"data": [{"rank": 9, "artist": {"name": "Dashboard Confessional"}, "album": {"id": 1}},
                            {"rank": 464389, "artist": {"name": "Modest Mouse"}, "album": {"id": 2}}]},
                  {"genres": {"data": [{"name": "Alternative"}]}})
    songs = genre_lookup.Songs(tmp_path / "s.json", api, sleep=lambda s: None)
    assert songs.genre("Modest Mouse", "Dashboard (Official Music Video)") == "Alternative Rock"
    assert songs.rank("Modest Mouse", "Dashboard") == 464389 and api.asked == 2


def test_a_song_deezer_does_not_have_is_not_asked_for_again(tmp_path):
    api = _Deezer({"data": []})
    songs = genre_lookup.Songs(tmp_path / "s.json", api, sleep=lambda s: None)
    assert songs.genre("Nobody", "Nothing") == "" and songs.genre("Nobody", "Nothing") == "" and api.asked == 1


@pytest.mark.parametrize("artist, song, genre", [
    ("Drum & Bass", "Electronic", "Drum & Bass"),       # the closer word
    ("Indie Rock", "Alternative Rock", "Indie Rock"),
    ("IDM", "Alternative Rock", "IDM"),                 # Deezer's "Alternative" holds anything
    ("", "Hip-Hop", "Hip-Hop"), ("Trance", "", "Trance"), ("", "", ""),
])
def test_the_artists_genre_is_the_closer_word(artist, song, genre):
    assert genre_lookup.settle(artist, song) == genre


def test_two_runs_keep_each_others_answers(tmp_path):
    one, two = genre_lookup.Genres(tmp_path / "g.json"), genre_lookup.Genres(tmp_path / "g.json")
    one.known["pixies"] = two.known["muse"] = {"tags": [], "named": 1}
    one.save()
    two.save()
    assert set(genre_lookup.Genres(tmp_path / "g.json").known) == {"pixies", "muse"}


def test_the_files_have_their_usual_place():
    assert genre_lookup.Genres().path.name.startswith("artist_genres")
    assert genre_lookup.Songs().path.name.startswith("song_genres")


def test_a_shared_name_is_not_taken_for_whoever_is_tagged(tmp_path):
    two = [{"name": "Atlantis", "tags": [{"count": 2, "name": "krautrock"}]}, {"name": "Atlantis", "tags": []}]
    g = genre_lookup.Genres(tmp_path / "g.json", _Session(_Response(two)), sleep=lambda s: None)
    assert g.genre("Atlantis", sure=True) == "" and g.genre("Atlantis") == "Progressive Rock"
