"""Her record crate: the local music library, and what plays next.

The catalog is `dj_catalog.json`, written by the library analysis outside this
repo (Essentia BPM and key, the key as a Camelot code, a normalised genre). It
is read, never written, and nothing here analyses audio.

Choosing the next record is plain Python, the way a DJ chooses one:
harmonically close (the same Camelot code, one step round the wheel, or the
relative major/minor), near in tempo (within a few percent, counting a half-
or double-time match), the same kind of music where possible, and not
something she played in the last while.
"""
from __future__ import annotations

import functools
import json
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from utils.infrastructure.logging.kaia_logger import log_warning

#: How far apart two tempos may be and still be beatmatched by stretching.
BPM_TOLERANCE = 0.06
#: Records played this recently are not picked again.
RECENT = 40


@dataclass(frozen=True)
class Record:
    path: str
    artist: str
    title: str
    bpm: Optional[float]
    key: Optional[str]          # Camelot, e.g. "8A"
    genre: str

    @property
    def name(self) -> str:
        return f"{self.artist} — {self.title}" if self.artist else self.title


def _camelot(key) -> Optional[tuple[int, str]]:
    m = re.fullmatch(r"\s*(1[0-2]|[1-9])\s*([ABab])\s*", str(key or ""))
    return (int(m.group(1)), m.group(2).upper()) if m else None


def load(path: str | os.PathLike) -> list[Record]:
    """The records in a catalog whose files still exist. Bad entries are skipped."""
    p = Path(os.path.expanduser(str(path)))
    if not str(path) or not p.is_file():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out, bad = [], 0
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("filepath"), str) or not row["filepath"]:
            bad += 1
            continue
        if not os.path.isfile(row["filepath"]):
            continue
        try:
            bpm = float(row["bpm"]) if row.get("bpm") else None
        except (TypeError, ValueError):
            bpm = None
        artist = str(row.get("artist") or "").strip()
        out.append(Record(path=row["filepath"], artist="" if artist.lower() == "unknown" else artist,
                          title=str(row.get("title") or Path(row["filepath"]).stem).strip(),
                          bpm=bpm if bpm and 40 <= bpm <= 220 else None,
                          key=row.get("key") if _camelot(row.get("key")) else None,
                          genre=str(row.get("genre") or "").strip()))
    if bad and _bad_rows.get(str(p)) != bad:
        _bad_rows[str(p)] = bad                  # said once, not at every set
        log_warning(f"[records] {bad} entries in {p.name} name no file and are left out")
    return out


_bad_rows: dict[str, int] = {}


_AUDIO = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aac"}


def uncatalogued(catalog: str | os.PathLike) -> list[str]:
    """The songs in the catalog's folder, and the folders in it, that the
    catalog does not hold: added since the library was last analysed, so no set
    and no search finds them. Finished mixes are not songs."""
    p = Path(os.path.expanduser(str(catalog)))
    if not str(catalog) or not p.is_file():
        return []
    try:
        held = {row.get("filepath") for row in json.loads(p.read_text(encoding="utf-8")) if isinstance(row, dict)}
    except (OSError, ValueError, TypeError):
        return []
    held |= {mix.path for mix in finished_mixes()}
    out = []
    for folder, below, names in os.walk(p.parent):
        below[:] = [d for d in below if not d.startswith(".")]
        for name in names:
            path = os.path.join(folder, name)
            if (os.path.splitext(name)[1].lower() in _AUDIO and not name.startswith(".") and path not in held
                    and not os.path.islink(path)):
                out.append(path)
    return sorted(out, key=lambda f: os.path.basename(f).lower())


def finished_mixes() -> list[Record]:
    """Finished mixes, each one file played whole (`music.records_mixes`), in
    the owner's order. They are numbered ahead of her sets wherever sets are
    numbered, so a file that is missing keeps its place: a number never comes
    to mean another set."""
    try:
        from utils.infrastructure.system.yaml_config import config
        listed = config.get("music.records_mixes", []) or []
    except ImportError:
        return []
    except Exception as e:                # settings that don't load: no mixes, and her own sets still list
        from utils.infrastructure.logging.kaia_logger import log_warning
        log_warning(f"[records] finished mixes not read from the settings: {str(e).splitlines()[0]}")
        return []
    paths = [os.path.expanduser(str(p)) for p in ([listed] if isinstance(listed, str) else listed) if p]
    return [Record(path=p, artist="", title=Path(p).stem, bpm=None, key=None, genre="Continuous mix") for p in paths]


_VERSION = re.compile(r"\s+[-–—]\s+.*\b(?:remix|mix|edit|version|rework|remaster(?:ed)?|restor(?:ation|ed)|vip|dub|bootleg"
                      r"|flip|cover|live|acoustic|demo|mono|stereo|4k|hd|hq|(?:official|music|lyric) (?:video|audio))\b.*$")
_ARTIST_FILLER = {"feat", "ft", "vs", "and", "the", "with", "official", "music", "x", "various", "artist", "artists",
                  "unknown"}


def audio_signature(path: str, *, refresh: bool = False) -> Optional[str]:
    """The versioned complete audio-payload identity used by record caches.

    ID3v2/ID3v1 tags are excluded so an MP3 metadata-only retag does not force
    analysis again. The complete payload is streamed through BLAKE2; inode and
    ctime changes invalidate the stat cache immediately, with periodic full
    revalidation for unusual filesystems. Call only off the audio callback.
    """
    from utils.audio.audio_identity import audio_signature as identify
    return identify(path, refresh=refresh)


@functools.lru_cache(maxsize=4096)
def title_key(rec: Record) -> str:
    """The song a record is, by title: without its version in brackets (a
    remix, an extended mix, a remastered video), a "- … remix" tail or a
    featured artist."""
    t = rec.title.lower()
    t = re.sub(r"\s*[\(\[\{].*?[\)\]\}]", "", t)
    t = _VERSION.sub("", t)
    t = re.sub(r"\b(?:feat|ft)\.?\s.*$", "", t)
    return re.sub(r"[^\w]+", " ", t).strip()


@functools.lru_cache(maxsize=4096)
def _artist_words(rec: Record) -> frozenset:
    return frozenset(w for w in re.findall(r"\w+", rec.artist.lower()) if len(w) > 2 and w not in _ARTIST_FILLER)


def shares_artist(a: Record, b: Record) -> bool:
    """Whether two credits share a named artist (placeholders do not count)."""
    wa, wb = _artist_words(a), _artist_words(b)
    return bool(wa and wb and wa & wb)


def same_song(a: Record, b: Record) -> bool:
    """Two files of one song — a copy, a remaster, another mix of it: the same
    title once its version is stripped, by an artist they share (or one of them
    has none on file). Same title by two artists ("Bad Blood") is two songs."""
    if a.path == b.path:
        return True
    ka, kb = title_key(a), title_key(b)
    if not ka or ka != kb:
        return False
    wa, wb = _artist_words(a), _artist_words(b)
    return not wa or not wb or bool(wa & wb)


#: Kinds of music, by the words of a genre. A record is every kind its genre
#: names ("Drum & Bass / Trip-Hop" is two); one with no genre is none of them.
_KINDS = {
    "newwave": re.compile(r"new wave|post-?punk|synth-?pop|synthpunk|new romantic|electropop|electroclash"),
    "rock": re.compile(r"\b(?:rock|metal|\w+metal|metalcore|grunge|emo|screamo|shoegaze|alternative|indie|hardcore"
                       r"|folk|country|bluegrass|americana|blues|singer-songwriter)\b|(?<!post-)(?<!post )\bpunk\b"),
    "rap": re.compile(r"hip[- ]?hop|\brap\b|\btrap\b|grime|crunk|screwed"),
    "phonk": re.compile(r"phonk"),
    "dance": re.compile(r"drum (?:&|and|n) bass|\bdnb\b|jungle|break|techno|trance|house|disco|garage|industrial"
                        r"|\bebm\b|hardstyle|\bacid\b(?! jazz)|dubstep|electro|\bdance\b|\bedm\b|big beat|synthwave"
                        r"|retrowave|vaporwave|outrun|darkwave|\bidm\b|rave|french touch"),
    "mellow": re.compile(r"downtempo|chill|ambient|trip[- ]hop|lo-?fi|classical|soundtrack|new age"),
    "groove": re.compile(r"\bfunk\b|soul|r&b|jazz|reggae|\bdub\b|\bska\b|latin|afrobeat"),
    "pop": re.compile(r"\bpop\b|dance-pop"),
}
#: Kinds one can be mixed into the other, each way. A band and a club record are
#: not on the list: a drummer, verses and a chorus against a programmed four to
#: the floor is a record stopping and another one starting, whatever locks.
_GOES_WITH = {
    "rock": {"rock", "newwave", "pop", "groove"},
    "newwave": {"newwave", "rock", "pop", "dance", "mellow", "groove"},
    "pop": {"pop", "rock", "newwave", "dance", "rap", "mellow", "groove"},
    "rap": {"rap", "phonk", "pop", "mellow", "groove"},
    "phonk": {"phonk", "rap", "dance", "mellow"},
    "dance": {"dance", "newwave", "pop", "mellow", "groove", "phonk"},
    "mellow": {"mellow", "dance", "newwave", "pop", "rap", "phonk", "groove"},
    "groove": {"groove", "rock", "newwave", "pop", "dance", "rap", "mellow"},
}
#: A title that says somebody made the song over for the floor. "Radio edit",
#: "extended mix" and "Taylor's version" are the song itself.
_REMADE = re.compile(r"\b(?:remix|rmx|rework|refunk|remode|bootleg|mash-?up|vip|re-?edit)\b|\bvs\b"
                     r"|[\(\[][^\)\]]*\b(?:flip|dnb|drum|house|techno|trance|phonk|synthwave|dubstep|disco|club|dub)\b"
                     r"[^\)\]]*[\)\]]")
#: Two artists' records mixed into one, credited "A vs B".
_VERSUS = re.compile(r"\bvs\.?(?:\s|$)")
_MIXED_BY = re.compile(r"[\(\[]([^\)\]]*?)\s+(?:mix|edit)\b[^\)\]]*[\)\]]")
_OWN_MIX = re.compile(r"\b(?:radio|single|album|original|extended|full|long|short|video|clean|explicit|stereo|mono|demo"
                      r"|rough|main|lp|12\"|7\")\b")


@functools.lru_cache(maxsize=4096)
def remade(rec: Record) -> bool:
    """Whether a record is somebody's remix of a song, by its title, or a
    mashup by its artist ("A vs B"). Only the title is read for the words of a
    remix, as an artist's own name is not one; "flip" is one only in brackets,
    where a producer's version is named."""
    t = rec.title.lower()
    if _REMADE.search(t) or _VERSUS.search(rec.artist.lower()):
        return True
    m = _MIXED_BY.search(t)
    return bool(m and m.group(1) and not _OWN_MIX.search(m.group(1)))


@functools.lru_cache(maxsize=4096)
def kinds(rec: Record) -> frozenset:
    """The kinds of music a record is; empty when its genre does not say. A remix
    of a band's song is dance music as well, so it bridges the two."""
    found = set()
    for part in re.split(r"[/,;]", rec.genre.lower()):
        if re.search(r"(?:indie|alternative)[- ]dance|dance-punk|indietronica", part):
            found |= {"rock", "dance"}
        elif _KINDS["newwave"].search(part):
            found.add("newwave")
        elif _KINDS["rock"].search(part):
            found.add("rock")           # industrial rock, folk metal, rap rock: a band
        else:
            found |= {k for k, p in _KINDS.items() if p.search(part)}
    if found and remade(rec):
        found.add("dance")
    return frozenset(found)


def clash(a: Record, b: Record) -> bool:
    """Whether two records are kinds of music that are not mixed into each other."""
    ka, kb = kinds(a), kinds(b)
    return bool(ka and kb) and not any(y in _GOES_WITH[x] for x in ka for y in kb)


def key_step(a: Optional[str], b: Optional[str]) -> Optional[int]:
    """Moves round the Camelot wheel from a to b: 0 same, 1 a neighbour or the
    relative key, 2 two steps; None if unknown or further."""
    ca, cb = _camelot(a), _camelot(b)
    if not ca or not cb:
        return None
    around = min((ca[0] - cb[0]) % 12, (cb[0] - ca[0]) % 12)
    if ca[1] == cb[1]:
        return around if around <= 2 else None
    return 1 if around == 0 else None


def shift_key(key: Optional[str], semitones: int) -> Optional[str]:
    """The Camelot code of `key` moved by `semitones` (seven steps round the
    wheel a semitone)."""
    c = _camelot(key)
    if not c or not semitones:
        return key
    return f"{(c[0] - 1 + 7 * semitones) % 12 + 1}{c[1]}"


def key_sync(playing: Optional[str], incoming: Optional[str]) -> int:
    """Semitones to shift `incoming` so it sits with `playing` — the same key,
    a neighbour or the relative key — when it does not already: +1 or -1, or
    0 if it already fits, a key is unknown, or one semitone would not do it."""
    if key_step(playing, incoming) in (0, 1) or not _camelot(playing) or not _camelot(incoming):
        return 0
    for s in (1, -1):
        if key_step(playing, shift_key(incoming, s)) in (0, 1):
            return s
    return 0


def tempo_ratio(from_bpm: Optional[float], to_bpm: Optional[float]) -> Optional[float]:
    """The stretch that makes `to` play at `from`'s tempo — counting half and
    double time — or None if no stretch within BPM_TOLERANCE does it."""
    if not from_bpm or not to_bpm:
        return None
    for target in (from_bpm, from_bpm * 2, from_bpm / 2):
        ratio = target / to_bpm
        if abs(ratio - 1.0) <= BPM_TOLERANCE:
            return ratio
    return None


def score(current: Record, candidate: Record) -> float:
    """How well `candidate` follows `current`. Higher is better; 0 is a clash."""
    s = 0.0
    step = key_step(current.key, candidate.key)
    s += {0: 3.0, 1: 2.5, 2: 1.0}.get(step, 0.0)
    ratio = tempo_ratio(current.bpm, candidate.bpm)
    if ratio is not None:
        s += 3.0 - 20.0 * abs(ratio - 1.0)
    if current.genre and candidate.genre and current.genre.casefold().strip() == candidate.genre.casefold().strip():
        s += 1.5
    # Last resort only: it plays when there is nothing else.
    if clash(current, candidate):
        s -= 20.0
    # Artist variety is a soft preference; it never removes a compatible record.
    if shares_artist(current, candidate):
        s -= 0.75
    return s


def next_record(current: Optional[Record], crate: list[Record], played: Iterable[str],
                rng: Optional[random.Random] = None) -> Optional[Record]:
    """The record to play after `current`: among the best few that fit, one at random."""
    rng = rng or random.Random()
    recent = set(list(played)[-RECENT:])
    # The same song in another file (a copy, a remaster, another mix of it)
    # is the same record (`same_song`).
    heard = [r for r in crate if r.path in recent] + ([current] if current is not None else [])
    pool = ([r for r in crate if r.path not in recent and not any(same_song(r, h) for h in heard)]
            or [r for r in crate if not current or not same_song(r, current)])
    if not pool:
        return None
    if current is None:
        return rng.choice(pool)
    ranked = sorted(pool, key=lambda r: score(current, r), reverse=True)
    best = score(current, ranked[0])
    shortlist = [r for r in ranked[:6] if score(current, r) >= best - 1.0]
    return rng.choice(shortlist)


def opener(crate: list[Record], mood: dict, hour: int, rng: Optional[random.Random] = None) -> Optional[Record]:
    """The first record, from her mood: restless picks faster records, low and
    late picks slower ones."""
    rng = rng or random.Random()
    if not crate:
        return None
    arousal = max(0.0, min(1.0, float((mood or {}).get("arousal", 0.5))))
    if hour < 6:
        arousal = min(arousal, 0.4)
    lo, hi = (0, 112) if arousal < 0.35 else (110, 128) if arousal < 0.65 else (124, 999)
    fits = [r for r in crate if r.bpm and lo <= r.bpm < hi]
    return rng.choice(fits or crate)


def find(crate: list[Record], query: str) -> Optional[Record]:
    """A record whose artist and title contain every word of the query."""
    words = re.findall(r"\w+", (query or "").lower())
    if not words:
        return None
    hits = [r for r in crate if all(w in f"{r.artist} {r.title}".lower() for w in words)]
    return hits[0] if hits else None
