"""What kind of music an artist or a song is, from public catalogues, no key.

`Genres` asks MusicBrainz for an artist's tags (one request a second at most,
which is what it asks for); `Songs` asks Deezer for a song's album genre and how
much it is played. MusicBrainz says more (drum & bass, trance), Deezer knows
which artist of a name made the song. Every answer, a miss too, is kept under
`memory/records/`, so nothing is asked twice. Used by the tools that fill genres
in; nothing in the bot's runtime calls the network from here.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

URL = "https://musicbrainz.org/ws/2/artist"
USER_AGENT = "music-genre-lookup/1.0"
GAP_S = 1.2
#: Votes that make one of several artists of a name the one meant.
WELL_KNOWN = 6
#: A name on file that is nobody's: never asked about.
PLACEHOLDERS = frozenset({"", "unknown", "unknown artist", "various", "various artists", "na"})

#: (what a tag says, the genre filed for it). The specific come before the
#: general, and within one tag the first match wins.
_GENRES: Tuple[Tuple[str, str], ...] = tuple((rf"\b(?:{p})\b", g) for p, g in (
    (r"drum (?:and|&|n) bass|drum'n'bass|dnb|liquid funk|neurofunk|jungle", "Drum & Bass"),
    (r"dubstep|brostep", "Dubstep"),
    (r"psy-?trance|goa trance|psychedelic trance", "Psytrance"),
    (r"(?:progressive|uplifting|vocal|hard|tech)? ?trance", "Trance"),
    (r"big beat", "Big Beat"),
    (r"breakbeat|breakcore|nu skool breaks|breaks", "Breakbeat"),
    (r"deep house", "Deep House"), (r"progressive house", "Progressive House"), (r"tech house", "Tech House"),
    (r"french house|french touch", "French House"), (r"electro house|big room(?: house)?|future house", "Electro House"),
    (r"nu-? ?disco", "Nu-Disco"), (r"(?:[a-z]+ )?house", "House"),
    (r"minimal techno|dub techno|(?:[a-z]+ )?techno", "Techno"),
    (r"hardstyle|gabber|happy hardcore", "Hardstyle"), (r"ebm|aggrotech|electro-industrial", "EBM / Industrial"),
    (r"industrial (?:rock|metal)", "Industrial Rock"),
    (r"synthwave|retrowave|outrun|dreamwave|vaporwave|chillwave", "Synthwave"),
    (r"dark ?wave|coldwave|minimal wave|witch house", "Darkwave"),
    (r"phonk|drift phonk", "Phonk"),
    (r"trip[- ]hop", "Trip-Hop"), (r"downtempo|chillout|chill-out|lo-?fi(?: hip hop)?", "Downtempo"),
    (r"idm|glitch|braindance", "IDM"), (r"(?:dark )?ambient|drone|new age", "Ambient"),
    (r"(?:[a-z]+[- ])*hip[- ]?hop|rap|gangsta|crunk|trap|grime|(?:[a-z]+ )rap", "Hip-Hop"),
    (r"post-?punk", "Post-Punk"), (r"new wave|new romantic", "New Wave"),
    (r"synth-?pop|electropop|electro-?pop|indietronica|electroclash|synthpunk", "Synthpop"),
    (r"(?:black|death|doom|thrash|power|progressive|heavy|speed|folk|gothic|symphonic|nu|groove|sludge|stoner"
     r"|alternative|melodic death|technical death)[- ]?metal|metalcore|deathcore|grindcore|djent|metal", "Metal"),
    (r"(?:post-)?hardcore(?: punk)?|screamo|emo", "Post-Hardcore / Emo"),
    (r"pop punk|punk(?: rock)?|skate punk|ska punk", "Punk Rock"), (r"grunge", "Grunge"),
    (r"alternative(?: rock)?|alt-?rock|slacker rock", "Alternative Rock"),
    (r"indie(?: rock| folk)?|lo-fi indie", "Indie Rock"),
    (r"shoegaze|dream pop", "Shoegaze / Dream Pop"), (r"post-rock|math rock|space rock", "Post-Rock"),
    (r"progressive rock|prog(?: rock)?|art rock|krautrock", "Progressive Rock"),
    (r"classic rock|hard rock|glam rock|southern rock|arena rock|aor|blues rock", "Classic Rock"),
    (r"(?:[a-z]+ )?rock(?: and roll| & roll)?", "Rock"),
    (r"indie pop|dance-pop|art pop|pop rock|teen pop|k-pop|j-pop|(?:[a-z]+ )?pop", "Pop"),
    (r"disco|italo[- ]disco|boogie", "Disco"), (r"funk|p-funk", "Funk"), (r"soul|r&b|rnb|rhythm and blues|motown", "Soul / R&B"),
    (r"reggae|dub|dancehall|ska", "Reggae"), (r"jazz|(?:acid|smooth) jazz|bebop|swing", "Jazz"),
    (r"blues", "Blues"), (r"bluegrass|country|americana", "Country"), (r"folk|singer-songwriter", "Folk"),
    (r"classical|baroque|orchestral", "Classical"), (r"soundtrack|film score|video game music|chiptune", "Soundtrack"),
    (r"comedy|novelty", "Comedy"),
    (r"edm|electronica?|dance|electro|club", "Electronic"),
))
#: True of too many artists to say much when they are tagged something else too.
_GENERAL = frozenset({"Electronic", "Rock", "Pop", "Alternative Rock", "Indie Rock", "Ambient"})


def genre_of_tag(tag: str) -> Optional[str]:
    """The genre a tag is, if it is nothing but one ("seen live" is not)."""
    t = re.sub(r"\s+", " ", (tag or "").strip().lower())
    for pattern, genre in _GENRES:
        if re.fullmatch(pattern, t):
            return genre
    return None


def best(tags: Iterable[Tuple[int, str]]) -> str:
    """The one genre an artist's tags say, or "": the most voted, a specific one
    over a general one that has no more than three times its votes."""
    votes: dict = {}
    for count, tag in tags:
        g = genre_of_tag(tag)
        if g and count > 0:
            votes[g] = votes.get(g, 0) + count
    if not votes:
        return ""
    top = max(votes, key=lambda g: votes[g])
    if top in _GENERAL:
        specific = [g for g in votes if g not in _GENERAL and votes[g] * 3 >= votes[top]]
        if specific:
            return max(specific, key=lambda g: votes[g])
    return top


def norm(artist: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[‐-―]", "-", (artist or "").lower().replace("’", "'"))).strip()


def lead_artist(artist: str) -> str:
    """The first name of a joint credit."""
    a = re.split(r"\s+(?:feat\.?|ft\.?|featuring|vs\.?|x|×|with|presents|pres\.?)\s+|\s*[,;|/｜⧸]\s*|\s+&\s+(?=\w+ )",
                 artist or "", maxsplit=1, flags=re.I)[0]
    return a.strip(" -–—\"'“”")


def _read(path: Path) -> Dict[str, dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _keep(path: Path, known: dict) -> dict:
    """Write what is known over what another run has filed since, losing neither."""
    from utils.core.atomic_write import append_lock, write_atomic
    path.parent.mkdir(parents=True, exist_ok=True)
    with append_lock(path):
        known = {**_read(path), **known}
        write_atomic(path, json.dumps(known, ensure_ascii=False, indent=0, sort_keys=True))
    return known


class Genres:
    """Artist genres, asked for once each and kept."""

    def __init__(self, path=None, session=None, sleep=time.sleep):
        if path is None:
            from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
            path = Path(telemetry_path("memory/records/artist_genres.json"))
        self.path = path
        self._session = session
        self._sleep = sleep
        self._last = 0.0
        self._lock = threading.Lock()
        self._dirty = 0
        self.known = _read(path)

    def save(self) -> None:
        self.known = _keep(self.path, self.known)
        self._dirty = 0

    def _ask(self, artist: str) -> dict:
        if self._session is None:
            import requests
            self._session = requests.Session()
            self._session.headers["User-Agent"] = USER_AGENT
        quoted = re.sub(r'(["\\])', r"\\\1", artist)
        for _ in range(12):
            wait = GAP_S - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
            r = self._session.get(URL, params={"query": f'artist:"{quoted}"', "fmt": "json", "limit": 8}, timeout=20)
            if r.status_code in (429, 503):             # it sheds load; "retry-after: 1"
                self._sleep(GAP_S)
                continue
            r.raise_for_status()
            same = [a for a in r.json().get("artists", [])
                    if norm(a.get("name", "")) == norm(artist) or
                    any(norm(x.get("name", "")) == norm(artist) for x in a.get("aliases", []))]
            # Several artists of one name: the one people have tagged most.
            same.sort(key=lambda a: -sum(max(0, int(t.get("count") or 0)) for t in a.get("tags", [])))
            tags = same[0].get("tags", []) if same else []
            return {"tags": sorted(([int(t.get("count") or 0), t.get("name", "")] for t in tags), reverse=True)[:12],
                    "named": len(same)}
        raise RuntimeError("MusicBrainz is busy")

    def entry(self, artist: str, ask: bool = True) -> dict:
        """{"tags": [[votes, tag], …], "named": how many artists have the name}."""
        key = norm(artist)
        if key in PLACEHOLDERS:
            return {"tags": [], "named": 0}
        with self._lock:
            if key not in self.known:
                if not ask:
                    return {"tags": [], "named": 0}
                self.known[key] = self._ask(artist)
                self._dirty += 1
                if self._dirty >= 25:
                    self.save()
            return self.known[key]

    def votes(self, artist: str) -> int:
        """How much has been said about an artist: how well known they are, about."""
        return max(sum(max(0, c) for c, _ in self.entry(a, ask=False)["tags"]) for a in (artist, lead_artist(artist)))

    def genre(self, artist: str, ask: bool = True, sure: bool = False) -> str:
        """One genre for an artist, or "". A joint credit is its first name's. `sure`
        refuses a name several artists share unless one of them is the well-known one."""
        for name in dict.fromkeys((artist, lead_artist(artist))):
            e = self.entry(name, ask=ask)
            g = best(e["tags"])
            if g and not (sure and e["named"] > 1 and sum(max(0, c) for c, _ in e["tags"]) < WELL_KNOWN):
                return g
        return ""


#: Deezer's album genres, as the genres filed here. The rest of its list says
#: nothing a set needs ("Kids", "Latin Music").
_DEEZER = {"Pop": "Pop", "Rap/Hip Hop": "Hip-Hop", "Rock": "Rock", "Dance": "Electronic", "R&B": "Soul / R&B",
           "Alternative": "Alternative Rock", "Electro": "Electronic", "Folk": "Folk", "Reggae": "Reggae", "Jazz": "Jazz",
           "Country": "Country", "Classical": "Classical", "Films/Games": "Soundtrack", "Metal": "Metal",
           "Soul & Funk": "Funk", "Blues": "Blues"}
DEEZER = "https://api.deezer.com"
DEEZER_GAP_S = 0.25         # it allows fifty requests in five seconds
_BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


class Songs:
    """A song's genre and play rank from Deezer, asked for once each and kept."""

    def __init__(self, path=None, session=None, sleep=time.sleep):
        if path is None:
            from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
            path = Path(telemetry_path("memory/records/song_genres.json"))
        self.path, self._session, self._sleep, self._last, self._dirty = path, session, sleep, 0.0, 0
        self.known = _read(path)

    def save(self) -> None:
        self.known = _keep(self.path, self.known)
        self._dirty = 0

    def _get(self, where: str, **params) -> dict:
        if self._session is None:
            import requests
            self._session = requests.Session()
            self._session.headers["User-Agent"] = USER_AGENT
        for _ in range(4):
            wait = DEEZER_GAP_S - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
            r = self._session.get(f"{DEEZER}/{where}", params=params, timeout=20)
            r.raise_for_status()
            data = r.json()
            if (data.get("error") or {}).get("code") == 4:          # its own rate limit
                self._sleep(5.0)
                continue
            return data
        raise RuntimeError("Deezer is busy")

    def _ask(self, artist: str, title: str) -> dict:
        lead, bare = lead_artist(artist), _BRACKETS.sub("", title).strip() or title
        hits = self._get("search", q=f'artist:"{lead}" track:"{bare}"', limit=5).get("data") or []
        hits = [h for h in hits if norm(h["artist"]["name"]) == norm(lead)]
        if not hits:
            return {}
        top = max(hits, key=lambda h: h.get("rank") or 0)
        names = [g["name"] for g in (self._get(f"album/{top['album']['id']}").get("genres") or {}).get("data", [])]
        return {"rank": top.get("rank") or 0, "genres": names}

    def entry(self, artist: str, title: str, ask: bool = True) -> dict:
        key = f"{norm(lead_artist(artist))} - {norm(_BRACKETS.sub('', title))}"
        if norm(artist) in PLACEHOLDERS or not title:
            return {}
        if key not in self.known:
            if not ask:
                return {}
            self.known[key] = self._ask(artist, title)
            self._dirty += 1
            if self._dirty >= 50:
                self.save()
        return self.known[key]

    def genre(self, artist: str, title: str, ask: bool = True) -> str:
        names = self.entry(artist, title, ask=ask).get("genres") or []
        return next((_DEEZER[n] for n in names if n in _DEEZER), "")

    def rank(self, artist: str, title: str) -> int:
        """How much it is played: 0 unknown, up to about a million."""
        return int(self.entry(artist, title, ask=False).get("rank") or 0)


def settle(artist_genre: str, song_genre: str) -> str:
    """One genre from an artist's (MusicBrainz) and a song's (Deezer): the
    artist's, asked for with `sure`, is the closer word. Deezer files a whole
    album under one of two dozen names, Boards of Canada's under "Alternative"."""
    return artist_genre or song_genre
