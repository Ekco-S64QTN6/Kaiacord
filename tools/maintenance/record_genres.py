#!/usr/bin/env python3
"""Give the record library's unclassed records their genre.

The catalog's analysis files "Electronic" (or YouTube's "Music") for a record
whose genre it could not find, so Modest Mouse and a techno record look like
the same kind of music to the set builder. For those records only, this works
out a genre from the title ("DnB remix"), then from what MusicBrainz says of the
artist and Deezer of the song, and writes it to the catalog and to the file's own tag (which the
analysis keeps on its next run). An artist missing from the catalog is read from
YouTube's "Provided to YouTube by …" description, which names it. A record
nothing is known of is left as it is, and listed.

    venv/bin/python3 tools/maintenance/record_genres.py            # what it would change
    venv/bin/python3 tools/maintenance/record_genres.py --apply    # change it (the old catalog is kept beside it)
    venv/bin/python3 tools/maintenance/record_genres.py --set "Roddy Hart=Indie Rock" --apply    # by hand

Then rebuild the sets: tools/maintenance/records_graph.py --sets-only --apply
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.audio.genre_lookup import Genres, Songs, norm, settle as settled  # noqa: E402
from utils.core.atomic_write import write_atomic  # noqa: E402

#: Genres that only say nobody knew.
UNCLASSED = frozenset({"", "electronic", "music", "unknown", "other", "entertainment", "people & blogs"})
#: A genre named in the title or the file's name. Order matters.
TITLE_GENRES = (
    (r"dnb|drum\s*(?:and|&|n|'n)\s*bass|jungle|breakcore", "Drum & Bass"),
    (r"phonk", "Phonk"), (r"dubstep", "Dubstep"),
    (r"nu[- ]?disco|disco dom|italo disco|disco", "Disco"),
    (r"deep house", "Deep House"), (r"progressive house", "Progressive House"), (r"tech house", "Tech House"),
    (r"house", "House"), (r"dark techno|minimal techno|techno", "Techno"), (r"trance", "Trance"),
    (r"synthwave|retrowave|dreamwave|outrun", "Synthwave"), (r"chillstep|downtempo|lo-?fi", "Downtempo"),
    (r"breakbeat", "Breakbeat"),
)
#: Where a title names its own genre: in brackets, or beside a word for a version.
#: "House of Cards" and "Full House" are names.
_VERSION = re.compile(r"[\(\[]([^\)\]]*)[\)\]]|((?:[\w&'-]+\s+){1,3})(?:re)?mix\b", re.I)
#: Reads the artist and description YouTube wrote into each file, and writes tags,
#: under the interpreter that has mutagen (the bot's venv does not).
_READ = """
import json, sys
from mutagen.id3 import ID3
out = {}
for p in json.load(sys.stdin):
    try:
        t = ID3(p)
        d = [str(f) for f in t.getall("TXXX") if f.desc in ("description", "synopsis")]
        out[p] = d[0] if d else ""
    except Exception:
        out[p] = ""
json.dump(out, sys.stdout)
"""
_WRITE = """
import json, sys
from mutagen.id3 import ID3, TCON, TPE1
bad = 0
for row in json.load(sys.stdin):
    try:
        t = ID3(row["path"])
        t["TCON"] = TCON(encoding=3, text=row["genre"])
        if row.get("artist"):
            t["TPE1"] = TPE1(encoding=3, text=row["artist"])
        t.save(row["path"], v2_version=3)
    except Exception as e:
        bad += 1
        print(f"not tagged: {row['path']}: {e}", file=sys.stderr)
sys.exit(1 if bad else 0)
"""


def unclassed(genre: str) -> bool:
    return (genre or "").strip().lower() in UNCLASSED


def named_by_youtube(description: str) -> str:
    """The artist in a "Provided to YouTube by …" description: "Song · Artist · …"."""
    m = re.search(r"^Provided to YouTube by [^\n]*\n\s*\n([^\n]+)", description or "")
    parts = [p.strip() for p in m.group(1).split("·")] if m else []
    return parts[1] if len(parts) > 1 else ""


def title_genre(row: dict) -> str:
    named = " | ".join(x or y for x, y in _VERSION.findall(f"{row.get('title', '')} | {row.get('filename', '')}"))
    return next((g for p, g in TITLE_GENRES if re.search(rf"\b(?:{p})\b", named, re.I)), "")


def settle(row: dict, description: str, genre_for) -> tuple[str, str]:
    """(genre, artist) for an unclassed row; "" where nothing says."""
    artist = (row.get("artist") or "").strip()
    found = ""
    if artist.lower() in ("", "unknown", "unknown artist"):
        artist = found = named_by_youtube(description)
    if not artist:
        head = re.split(r"\s+[-–—]\s+", row.get("title") or row.get("filename") or "", maxsplit=1)
        artist = head[0].strip() if len(head) == 2 else ""
    genre = title_genre(row) or (genre_for(artist, row.get("title") or "") if artist else "")
    return ("" if unclassed(genre) else genre), found


def python_with_mutagen() -> str:
    return shutil.which("python3", path="/usr/bin") or sys.executable


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--catalog", type=Path, help="dj_catalog.json (default: music.library_catalog)")
    ap.add_argument("--set", action="append", default=[], metavar="WORDS=GENRE",
                    help="file this genre for every record whose artist and title hold these words, classed or not")
    ap.add_argument("--no-lookup", action="store_true", help="use only what is already known about artists")
    ap.add_argument("--apply", action="store_true", help="write the catalog and the files' tags")
    args = ap.parse_args()
    path = args.catalog
    if path is None:
        from utils.infrastructure.system.yaml_config import config
        path = Path(str(config.get("music.library_catalog", "")))
    path = path.expanduser()
    rows = json.loads(path.read_text(encoding="utf-8"))

    by_hand = {}
    for rule in args.set:
        words, _, genre = rule.partition("=")
        wanted = re.findall(r"\w+", words.lower())
        if not wanted or not genre.strip():
            ap.error(f"--set wants WORDS=GENRE, not {rule!r}")
        for r in rows:
            text = f"{r.get('artist', '')} {r.get('title', '')} {r.get('filename', '')}".lower()
            if all(w in text for w in wanted):
                by_hand[r["filepath"]] = genre.strip()

    todo = [r for r in rows if unclassed(r.get("genre")) or r["filepath"] in by_hand]
    read = subprocess.run([python_with_mutagen(), "-c", _READ], input=json.dumps([r["filepath"] for r in todo]),
                          capture_output=True, text=True, check=False)
    descriptions = json.loads(read.stdout) if read.returncode == 0 and read.stdout else {}

    genres, songs = Genres(), Songs()

    def genre_for(artist: str, title: str) -> str:
        ask = not args.no_lookup
        try:
            # "Artist - Title" left whole in the title column
            title = re.sub(rf"^{re.escape(artist)}\s*[-–—]\s*", "", title, flags=re.I)
            return settled(genres.genre(artist, ask=ask, sure=True), songs.genre(artist, title, ask=ask))
        except Exception as e:
            print(f"  {artist}: {type(e).__name__}: {e}", file=sys.stderr)
            return ""

    changed, unknown = [], []
    for r in todo:
        genre, artist = settle(r, descriptions.get(r["filepath"], ""), genre_for)
        genre = by_hand.get(r["filepath"], genre)
        if genre and genre != r.get("genre") or artist:
            changed.append((r, genre or r.get("genre") or "", artist))
        if not genre:
            unknown.append(r)
    if not args.no_lookup:
        genres.save()
        songs.save()

    for r, genre, artist in sorted(changed, key=lambda c: (c[1], norm(c[0].get("artist", "")))):
        who = artist or r.get("artist") or ""
        print(f"  {genre:24} {who + ' - ' if who else ''}{r.get('title') or r['filename']}")
    print(f"\n{len(changed)} of {len(todo)} unclassed records given a genre or an artist; {len(unknown)} nothing is known of:")
    for r in unknown:
        print(f"  ? {r['filename']}")
    if not args.apply or not changed:
        return 0

    keep = path.with_name(f"{path.stem}.before_genres_{time.strftime('%Y%m%d_%H%M%S')}.json")
    shutil.copy2(path, keep)
    for r, genre, artist in changed:
        r["genre"] = genre
        if artist:
            r["artist"] = artist
    write_atomic(path, json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    done = subprocess.run([python_with_mutagen(), "-c", _WRITE], text=True, check=False,
                          input=json.dumps([{"path": r["filepath"], "genre": g, "artist": a} for r, g, a in changed]))
    print(f"\nwritten to {path} (the old one is {keep.name})" + ("" if done.returncode == 0 else "; some files were not tagged"))
    print(Counter(r["genre"] for r in rows).most_common(12))
    return done.returncode


if __name__ == "__main__":
    raise SystemExit(main())
