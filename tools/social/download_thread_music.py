#!/usr/bin/env python3
"""Fill the thin genres of the record library from the Project 1999 music thread.

Reads the thread's track list (the CSV `scrape_music_thread.py` writes, or the
Google Sheet it keeps when the sheet is shared by link), works out each song's
genre (MusicBrainz on the artist, Deezer on the song), counts what the library already holds in each group, and
downloads songs for the groups that are short with yt-dlp, the way
~/download_music.sh does: same folder, same archive file, same MP3 settings.

    venv/bin/python3 tools/social/download_thread_music.py                 # what it would fetch
    venv/bin/python3 tools/social/download_thread_music.py --apply         # fetch it
    venv/bin/python3 tools/social/download_thread_music.py --apply --group "Hip-Hop" --limit 10

Then put the new files in the catalog and the sets:

    ~/.venvs/user-site/bin/python ~/enhance_metadata.py --new-only
    venv/bin/python3 tools/maintenance/record_genres.py --apply
    .venv/essentia/bin/python tools/maintenance/beat_ticks.py --catalog ~/Music/music/dj_catalog.json
    venv/bin/python3 tools/maintenance/records_graph.py --apply
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.audio import library  # noqa: E402
from utils.audio.genre_lookup import Genres, Songs, lead_artist, norm, settle  # noqa: E402

DEST = Path("~/Music/music").expanduser()
ARCHIVE = "downloaded.txt"
THREAD_CSV = Path("tools/.music_scrape_data/p99_music_thread.csv")

#: Group: (how many the library should hold, the genres that count towards it).
GROUPS = {
    "Rock & Alternative": (45, {"Alternative Rock", "Indie Rock", "Rock", "Classic Rock", "Grunge", "Shoegaze / Dream Pop",
                                "Post-Rock", "Progressive Rock", "Industrial Rock"}),
    "Metal & Punk": (20, {"Metal", "Progressive Metal", "Punk Rock", "Post-Hardcore / Emo"}),
    "New Wave & Synthpop": (35, {"New Wave", "Post-Punk", "Synthpop", "Synthpop / New Wave", "Synthpop / Darkwave",
                                 "Post-Punk / New Wave", "Synthpop / Electro"}),
    "Synthwave & Darkwave": (25, {"Synthwave", "Darkwave", "Industrial / Darkwave", "Darkwave / EBM", "Synthwave / Electropop"}),
    "Hip-Hop": (35, {"Hip-Hop", "Electro Hip-Hop"}),
    "Funk, Soul & Reggae": (25, {"Funk", "Soul / R&B", "Jazz", "Reggae"}),
    "House & Disco": (45, {"House", "Deep House", "Progressive House", "Tech House", "French House", "Electro House", "Nu-Disco",
                           "Disco", "Melodic House", "Nu-Disco / House", "Electro House / French Touch",
                           "Deep House / Electronic", "House / Electropop"}),
    "Techno & Electro": (25, {"Techno", "EBM / Industrial", "IDM", "Hardstyle", "Ambient Techno"}),
    "Trance": (30, {"Trance", "Psytrance", "Progressive House / Trance"}),
    "Drum & Bass": (30, {"Drum & Bass", "Jungle", "Liquid DnB", "Drum & Bass / Jungle", "Drum & Bass / Trip-Hop",
                         "Soundtrack / Drum & Bass"}),
    "Breaks & Big Beat": (25, {"Breakbeat", "Big Beat", "Big Beat / Electronic", "Electronic / Breaks"}),
    "Dubstep": (15, {"Dubstep", "Electronic / Dubstep"}),
    "Downtempo & Trip-Hop": (30, {"Trip-Hop", "Downtempo", "Downtempo / Electronic", "Chillout / Ambient", "Ambient"}),
    "Pop": (25, {"Pop"}),
}
PER_ARTIST = 2
#: A song, not an album, a set, a concert, a joke or somebody's phone.
_NOT_A_SONG = re.compile(
    r"\b(?:full (?:album|ep|set|concert)|albums?|discography|compilation|playlist|mixtape|megamix|minimix|essential mix|dj set"
    r"|live|unplugged|concert|tour|session|kexp|tiny desk|cover(?:ed)?|karaoke|parody|reaction|tutorial|lesson|drum ?cam|playthrough"
    r"|8-?bit|nightcore|slowed|sped up|reverb|bass boosted|loop|hours?|minutes?|extended loop|medley|trailer|teaser|episode"
    r"|christmas|xmas|santa|interview|documentary|podcast|soundtrack|ost|score|theme|intro|outro|skit|acoustic|piano|orchestra|choir|remake|demo"
    r"|commercial|gameplay|anime|amv|fan ?made|meme|behind the scenes|snippet|preview|performs?|rehearsal|street|busking)\b", re.I)
_VIDEO = re.compile(r"watch\?v=([A-Za-z0-9_-]{11})")


@dataclass(frozen=True)
class Track:
    video: str
    artist: str
    song: str
    genre: str
    posters: tuple
    count: int


def rows_from_csv(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def sheet_csv() -> str:
    """The thread's sheet as CSV (it is shared by link)."""
    import requests
    GOOGLE_SHEET_ID = "1SWRL2qzXImQuV8VYzR-JJCbaJie3Lb5cpNujmRHkIXE"          # scrape_music_thread.py's
    r = requests.get(f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/export", params={"format": "csv"}, timeout=60)
    r.raise_for_status()
    if "text/csv" not in r.headers.get("content-type", ""):
        raise SystemExit("the sheet is not shared by link; run the scraper's upload stage or pass --csv")
    r.encoding = "utf-8"
    return r.text


def group_of(genre: str) -> str | None:
    return next((g for g, (_, genres) in GROUPS.items() if genre in genres), None)


def tracks(rows: list[dict], genre_for) -> list[Track]:
    """The songs in the thread with a video and a genre a group wants."""
    out, seen = [], set()
    for row in rows:
        m = _VIDEO.search(row.get("YouTube URLs") or "")
        artist, song = (row.get("Artist") or "").strip(), (row.get("Song") or "").strip()
        if not m or not artist or not song or _NOT_A_SONG.search(f"{artist} {song}") or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        genre = genre_for(artist, song)
        if group_of(genre):
            out.append(Track(m.group(1), artist, song, genre,
                             tuple(p.strip() for p in (row.get("Posted By") or "").split(",") if p.strip()),
                             int(row.get("Count") or 1)))
    return out


def held(crate: list) -> Counter:
    return Counter(g for g in (group_of(r.genre) for r in crate) if g)


def rec_taken(rec, taken: list[Track]) -> bool:
    return any(library.same_song(rec, library.Record("", t.artist, t.song, None, None, t.genre)) for t in taken)


def choose(found: list[Track], crate: list, archived: set, known, own: str = "", only: str | None = None,
           limit: int | None = None) -> dict:
    """{group: tracks to fetch}: for each group, as many as it is short of, the
    songs people posted most and play most (`known(track)`, 0-1) first, at most
    PER_ARTIST of one artist."""
    have = held(crate)
    posts = Counter(norm(lead_artist(t.artist)) for t in found)
    out: dict = {}

    def rank(t: Track):
        mine = 2.5 if own and own in t.posters else 0.0
        return -(mine + t.count + 0.8 * math.log1p(posts[norm(lead_artist(t.artist))]) + 3.0 * known(t))

    by_group = defaultdict(list)
    for t in found:
        by_group[group_of(t.genre)].append(t)
    for group, (want, _) in GROUPS.items():
        if only and group != only:
            continue
        short = max(0, want - have[group])
        if limit is not None:
            short = min(short, limit) if not only else limit
        artists: Counter = Counter(norm(lead_artist(r.artist)) for r in crate)
        taken: list[Track] = []
        for t in sorted(by_group[group], key=lambda t: (rank(t), t.video)):
            if len(taken) >= short:
                break
            who = norm(lead_artist(t.artist))
            rec = library.Record(f"yt:{t.video}", t.artist, t.song, None, None, t.genre)
            if t.video in archived or artists[who] >= PER_ARTIST or \
                    any(library.same_song(rec, r) for r in crate) or rec_taken(rec, taken):
                continue
            artists[who] += 1
            taken.append(t)
        out[group] = taken
    return out


def archived_ids(dest: Path) -> set:
    try:
        return {ln.split()[-1] for ln in (dest / ARCHIVE).read_text(encoding="utf-8").splitlines() if ln.strip()}
    except OSError:
        return set()


def command(dest: Path, batch: Path, report: Path) -> list[str]:
    """~/download_music.sh's yt-dlp call, over a list of videos rather than a playlist, and with
    yt-dlp's own choice of client: `player_client=android,web` is offered only the 360p video's
    96 kbps sound (2 Dec 2026), where the default gets the 130-160 kbps Opus."""
    return ["yt-dlp", "--batch-file", str(batch), "--download-archive", str(dest / ARCHIVE),
            "-o", str(dest / "%(title)s.%(ext)s"), "-x", "--audio-format", "mp3", "--audio-quality", "0",
            "--convert-thumbnails", "jpg", "--embed-thumbnail", "--embed-metadata",
            "--postprocessor-args", "EmbedThumbnail+ffmpeg:-disposition:v attached_pic",
            "--match-filter", "duration >= 100 & duration <= 600 & !is_live",
            "--sleep-interval", "2", "--max-sleep-interval", "6",
            "--print-to-file", "after_move:%(id)s\t%(filepath)s", str(report),
            "--no-simulate", "--ignore-errors", "--no-overwrites", "--no-playlist", "--no-warnings", "--progress", "--newline"]


#: Writes the artist, title and genre the thread gave onto a file. Run by the
#: system interpreter, which has mutagen; the bot's venv does not.
_TAG = """
import json, sys
from mutagen.id3 import ID3, ID3NoHeaderError, TCON, TIT2, TPE1
for row in json.load(sys.stdin):
    try:
        try: tags = ID3(row["path"])
        except ID3NoHeaderError: tags = ID3()
        tags["TPE1"] = TPE1(encoding=3, text=row["artist"])
        tags["TIT2"] = TIT2(encoding=3, text=row["song"])
        tags["TCON"] = TCON(encoding=3, text=row["genre"])
        tags.save(row["path"], v2_version=3)
    except Exception as e:
        print(f"not tagged: {row['path']}: {e}", file=sys.stderr)
"""


def tag(rows: list[dict]) -> None:
    python = shutil.which("python3", path="/usr/bin") or sys.executable
    subprocess.run([python, "-c", _TAG], input=json.dumps(rows), text=True, check=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, help="the thread's track list (default: the scraper's CSV, else the Google Sheet)")
    ap.add_argument("--dest", type=Path, default=DEST)
    ap.add_argument("--group", choices=sorted(GROUPS))
    ap.add_argument("--limit", type=int, help="at most this many a group")
    ap.add_argument("--own", default=os.environ.get("P99_FORUM_NAME", ""), help="a poster whose picks come first")
    ap.add_argument("--no-lookup", action="store_true", help="use only the genres already on file")
    ap.add_argument("--apply", action="store_true", help="download")
    args = ap.parse_args()

    source = args.csv or (THREAD_CSV if THREAD_CSV.is_file() else None)
    rows = rows_from_csv(source.read_text(encoding="utf-8") if source else sheet_csv())
    genres, songs = Genres(), Songs()
    ask = not args.no_lookup

    def genre_for(artist: str, song: str) -> str:
        """MusicBrainz's word on the artist is used where the scraper's `genres` stage has asked; it is slow."""
        try:
            return settle(genres.genre(artist, ask=False, sure=True), songs.genre(artist, song, ask=ask))
        except Exception as e:
            print(f"  {artist} - {song}: {type(e).__name__}: {e}", file=sys.stderr)
            return ""

    crate = library.load(args.dest / "dj_catalog.json")
    found = tracks(rows, genre_for)
    if ask:
        songs.save()
    known = lambda t: min(1.0, songs.rank(t.artist, t.song) / 900_000)
    picks = choose(found, crate, archived_ids(args.dest), known, own=args.own, only=args.group, limit=args.limit)
    have = held(crate)
    for group, chosen in picks.items():
        print(f"\n{group}: {have[group]} held, {GROUPS[group][0]} wanted, {len(chosen)} to fetch")
        for t in chosen:
            print(f"  {t.artist} - {t.song}  [{t.genre}]  {t.video}")
    todo = [t for chosen in picks.values() for t in chosen]
    print(f"\n{len(todo)} songs")
    if not args.apply or not todo:
        return 0

    by_id = {t.video: t for t in todo}
    images = lambda: {p for ext in ("jpg", "png", "webp") for p in args.dest.glob(f"*.{ext}")}
    already = images()
    with tempfile.TemporaryDirectory() as tmp:
        batch, report = Path(tmp) / "urls.txt", Path(tmp) / "done.tsv"
        batch.write_text("".join(f"https://www.youtube.com/watch?v={v}\n" for v in by_id), encoding="utf-8")
        subprocess.run(command(args.dest, batch, report), check=False)
        done = [ln.split("\t", 1) for ln in report.read_text(encoding="utf-8").splitlines()] if report.exists() else []
    tag([{"path": path, "artist": by_id[v].artist, "song": by_id[v].song, "genre": by_id[v].genre}
         for v, path in done if v in by_id])
    for image in images() - already:            # covers yt-dlp could not embed
        image.unlink()
    print(f"\n{len(done)} of {len(todo)} downloaded into {args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
