#!/usr/bin/env python3
"""
P99 "What Are You Listening To?" Thread Scraper
================================================
Reads the Project 1999 forum thread from where the last run stopped, extracts YouTube
links, resolves song metadata via yt-dlp and MusicBrainz, and adds what is new to a Google
Sheet. The sheet is the record: with no checkpoints, a run starts from its last page, and
an upload adds to its rows and never drops one.

Usage:
    # Full pipeline (resumable — picks up where it left off)
    venv/bin/python3 tools/social/scrape_music_thread.py

    # Run specific stages
    venv/bin/python3 tools/social/scrape_music_thread.py --stage scrape      # Stage 1: Scrape forum pages
    venv/bin/python3 tools/social/scrape_music_thread.py --stage resolve      # Stage 2: Resolve YouTube titles
    venv/bin/python3 tools/social/scrape_music_thread.py --stage enrich       # Stage 3: MusicBrainz enrichment
    venv/bin/python3 tools/social/scrape_music_thread.py --stage genres       # The sheet's artists with no genre (slow the first time)
    venv/bin/python3 tools/social/scrape_music_thread.py --stage upload       # Stage 4: Upload to Google Sheets

    # Options
    venv/bin/python3 tools/social/scrape_music_thread.py --max-pages 10       # Limit scraping to first N pages
    venv/bin/python3 tools/social/scrape_music_thread.py --reset               # Wipe checkpoints; start from the sheet
    venv/bin/python3 tools/social/scrape_music_thread.py --pages-dir ~/pages   # Pages saved from a browser (773.html …)
"""

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests
from bs4 import BeautifulSoup
import ollama

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.infrastructure.gpu.gpu_manager import chat_options  # noqa: E402

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
THREAD_URL = "https://www.project1999.com/forums/showthread.php"
THREAD_ID = 17745
SCRAPE_DELAY = 1.0        # seconds between page fetches (be polite)
YTDLP_DELAY = 0.5         # seconds between yt-dlp calls
MB_DELAY = 1.1             # MusicBrainz rate limit: 1 req/sec
GOOGLE_SHEET_ID = "1SWRL2qzXImQuV8VYzR-JJCbaJie3Lb5cpNujmRHkIXE"

WORK_DIR = Path("tools/.music_scrape_data")
CHECKPOINT_SCRAPE = WORK_DIR / "checkpoint_scrape.json"
CHECKPOINT_URLS = WORK_DIR / "youtube_urls.json"
CHECKPOINT_RESOLVED = WORK_DIR / "resolved_metadata.json"
CHECKPOINT_ENRICHED = WORK_DIR / "enriched_metadata.json"
CHECKPOINT_TEXT_EXTRACTED = WORK_DIR / "text_extracted.json"
CHECKPOINT_WAYBACK_TRIED = WORK_DIR / "wayback_tried.json"
OUTPUT_CSV = WORK_DIR / "p99_music_thread.csv"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

# YouTube URL patterns
YT_PATTERNS = [
    re.compile(r'https?://(?:www\.)?youtube\.com/watch\?[^\s"<>\'\]]+', re.IGNORECASE),
    re.compile(r'https?://(?:m\.)?youtube\.com/watch\?[^\s"<>\'\]]+', re.IGNORECASE),
    re.compile(r'https?://youtu\.be/([^\s"<>\'\]?#&]+)', re.IGNORECASE),
    re.compile(r'https?://(?:www\.)?youtube\.com/embed/([^\s"<>\'\]?#&]+)', re.IGNORECASE),
    re.compile(r'https?://(?:www\.)?youtube\.com/v/([^\s"<>\'\]?#&]+)', re.IGNORECASE),
]


def ensure_work_dir():
    WORK_DIR.mkdir(parents=True, exist_ok=True)


def load_json(path: Path, default=None):
    if path.exists():
        with open(path, 'r') as f:
            return json.load(f)
    return default if default is not None else {}


def save_json(path: Path, data):
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def normalize_youtube_url(url: str) -> str | None:
    """Extract the canonical video ID from any YouTube URL variant."""
    url = url.strip().rstrip('.,;)')
    # Remove HTML entities
    url = url.replace('&amp;', '&')

    # youtu.be/ID
    m = re.match(r'https?://youtu\.be/([a-zA-Z0-9_-]{11})', url)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"

    # /embed/ID or /v/ID
    m = re.match(r'https?://(?:www\.)?youtube\.com/(?:embed|v)/([a-zA-Z0-9_-]{11})', url)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"

    # Standard watch?v=ID
    parsed = urlparse(url)
    if 'youtube.com' in parsed.netloc:
        qs = parse_qs(parsed.query)
        v = qs.get('v', [None])[0]
        if v and len(v) == 11:
            return f"https://www.youtube.com/watch?v={v}"

    return None


def extract_video_id(url: str) -> str | None:
    """Get just the video ID from a normalized URL."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    v = qs.get('v', [None])[0]
    return v


FIELDS = ["Count", "Artist", "Song", "Album", "Year", "Genre", "Posted By", "Thread Pages", "YouTube URLs"]


class ThreadClosed(Exception):
    """The forum asked for a browser check instead of answering."""


def sheet_rows() -> list[dict]:
    """What the Google Sheet holds now: the record of every earlier run. Through the
    service account, else as the CSV anyone with the link can read."""
    sa_path = service_account_file()
    if sa_path:
        import gspread
        rows = gspread.service_account(filename=str(sa_path)).open_by_key(GOOGLE_SHEET_ID).sheet1.get_all_values()
        return [dict(zip(rows[0], r)) for r in rows[1:]] if rows else []
    r = requests.get(f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/export",
                     params={"format": "csv"}, timeout=60)
    r.raise_for_status()
    if "text/csv" not in r.headers.get("content-type", ""):
        raise RuntimeError("the sheet could not be read: no service account file, and it is not shared by link")
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8"))))


def split_cell(cell) -> list[str]:
    return [x.strip() for x in str(cell or "").split(",") if x.strip()]


def start_checkpoint() -> dict:
    """Where the last run left off: the checkpoint file, or, when it is gone, the
    sheet (every URL in it is known, and its last page is where to start)."""
    saved = load_json(CHECKPOINT_SCRAPE, None)
    if saved:
        return saved
    rows = sheet_rows()
    pages = [int(p) for r in rows for p in split_cell(r.get("Thread Pages")) if p.isdigit()]
    # The last page filed was not full yet: read it again.
    last = max(pages, default=1) - 1
    print(f"↻ No checkpoint; taking the sheet's {len(rows)} rows as done, up to page {last + 1}")
    return {"last_page": last, "urls": {}, "known": sorted({u for r in rows for u in split_cell(r.get("YouTube URLs"))})}


def page_text(session, page: int, pages_dir: Path | None = None) -> str | None:
    """One page of the thread: from `pages_dir` (a page saved from a browser as
    <number>.html) or the forum. None for a page not saved."""
    if pages_dir:
        saved = pages_dir / f"{page}.html"
        return saved.read_text(encoding="utf-8", errors="replace") if saved.is_file() else None
    resp = session.get(THREAD_URL, params={"t": THREAD_ID, "page": page}, timeout=15)
    if resp.status_code == 403 and resp.headers.get("cf-mitigated") == "challenge":
        raise ThreadClosed(
            "the forum answers scripts with a browser check (Cloudflare). Open the pages in a browser, save each as "
            "<page number>.html in one folder, and run again with --pages-dir <folder>")
    resp.raise_for_status()
    return resp.text


def last_page_of(html: str) -> int:
    """The thread's page count, from its own "Page 3 of 790"."""
    m = re.search(r"Page\s+\d+\s+of\s+(\d+)", html)
    return int(m.group(1)) if m else 0


# ===========================================================================
# Stage 1: Scrape Forum Pages
# ===========================================================================
def stage_scrape(max_pages: int | None = None, pages_dir: Path | None = None):
    """Scrape the forum thread and extract all YouTube URLs."""
    ensure_work_dir()

    # Load checkpoint
    checkpoint = start_checkpoint()
    known = set(checkpoint.get("known", []))           # filed by a run whose checkpoint is gone
    start_page = checkpoint["last_page"] + 1
    all_urls = checkpoint["urls"]  # {normalized_url: {video_id, first_seen_page, poster}}
    failed = list(checkpoint.get("failed", []))        # pages an earlier run could not fetch

    session = requests.Session()
    session.headers.update(HEADERS)

    if pages_dir:
        available = sorted(int(p.stem) for p in pages_dir.glob("*.html") if p.stem.isdigit())
        end_page = max(available, default=0)
        pages = [p for p in available if p >= start_page or p in failed]
    else:
        if max_pages and start_page > max_pages:
            end_page = max_pages
        else:
            end_page = last_page_of(page_text(session, start_page)) or start_page
        pages = failed + list(range(start_page, end_page + 1))
    if max_pages:
        end_page = min(end_page, max_pages)
        pages = [p for p in pages if p <= max_pages]
    if not pages:
        print(f"✓ Nothing new to read ({len(all_urls)} new URLs so far, up to page {checkpoint['last_page']})")
        return all_urls
    print(f"📄 Scraping {len(pages)} pages up to {end_page} (found {len(all_urls)} new URLs so far)...")
    failed = []

    for page in pages:
        try:
            soup = BeautifulSoup(page_text(session, page, pages_dir) or "", 'html.parser')

            # Find all post content divs
            posts = soup.find_all('div', id=re.compile(r'^post_message_\d+'))

            page_count = 0
            for post in posts:
                post_text = str(post)
                # Also get poster name from the parent structure
                poster = "Unknown"
                post_id_match = re.search(r'post_message_(\d+)', post.get('id', ''))
                if post_id_match:
                    post_root = post.find_parent('div', id=re.compile(r'^edit\d+'))
                    if post_root:
                        ulink = post_root.find('a', class_='bigusername')
                        if ulink:
                            poster = ulink.get_text(strip=True)

                # Extract YouTube links
                for pattern in YT_PATTERNS:
                    for match in pattern.finditer(post_text):
                        raw_url = match.group(0)
                        normalized = normalize_youtube_url(raw_url)
                        if normalized and normalized not in all_urls and normalized not in known:
                            vid = extract_video_id(normalized)
                            all_urls[normalized] = {
                                "video_id": vid,
                                "first_seen_page": page,
                                "poster": poster,
                                "raw_url": raw_url,
                            }
                            page_count += 1

            # Progress
            if page % 10 == 0 or page == end_page:
                print(f"  Page {page}/{end_page} — {len(all_urls)} unique URLs (+{page_count} this page)")

            # Checkpoint every 25 pages
            if page % 25 == 0 and page >= start_page:
                checkpoint.update(last_page=page, urls=all_urls, failed=failed)
                save_json(CHECKPOINT_SCRAPE, checkpoint)

            if not pages_dir:
                time.sleep(SCRAPE_DELAY)

        except requests.RequestException as e:
            print(f"  ⚠ Page {page} failed: {e}. Kept for the next run.")
            failed.append(page)
            time.sleep(3)  # Back off on errors
            continue

    # Final checkpoint
    checkpoint.update(last_page=max(checkpoint["last_page"], end_page), urls=all_urls, failed=failed)
    save_json(CHECKPOINT_SCRAPE, checkpoint)
    save_json(CHECKPOINT_URLS, all_urls)

    print(f"✓ Scraped to page {end_page}: {len(all_urls)} unique YouTube URLs"
          + (f"; {len(failed)} page(s) failed, run again to retry" if failed else ""))
    return all_urls


# ===========================================================================
# Feature 1: LLM Text Extraction
# ===========================================================================
def stage_extract_text(max_pages: int | None = None, pages_dir: Path | None = None):
    """Scrape posts without YouTube links and extract Artist - Song using Ollama."""
    ensure_work_dir()
    
    checkpoint = load_json(CHECKPOINT_TEXT_EXTRACTED, None)
    if not checkpoint:
        checkpoint = {"last_page": start_checkpoint()["last_page"], "entries": {}}
    start_page = checkpoint["last_page"] + 1
    entries = checkpoint["entries"]
    end_page = load_json(CHECKPOINT_SCRAPE, {}).get("last_page", 0)     # as far as the scrape stage read
    if max_pages:
        end_page = min(end_page, max_pages)

    if start_page > end_page:
        print(f"✓ Text extraction already complete ({len(entries)} songs found)")
        return entries
        
    session = requests.Session()
    session.headers.update(HEADERS)
    
    try:
        client = ollama.Client(host='http://localhost:11434')
    except Exception as e:
        print(f"✗ Could not connect to Ollama: {e}")
        return entries

    print(f"🤖 Extracting text-only songs via Ollama pages {start_page}–{end_page}...")
    
    prompt_template = """
    You are a helpful assistant parsing a music forum thread. 
    A user posted this message. Extract the Artist and Song Name.
    If it is just normal conversation or banter, return exactly "null".
    If it is a song, return ONLY the output in this exact format: Artist - Song Name
    
    Message: {text}
    """

    for page in range(start_page, end_page + 1):
        try:
            soup = BeautifulSoup(page_text(session, page, pages_dir) or "", 'html.parser')
            posts = soup.find_all('div', id=re.compile(r'^post_message_\d+'))
            
            page_count = 0
            for post in posts:
                post_text_html = str(post)
                # Skip if it has a youtube link (handled by main scraper)
                has_yt = any(p.search(post_text_html) for p in YT_PATTERNS)
                if has_yt:
                    continue
                    
                post_text = post.get_text(separator=' ', strip=True)
                if not post_text or len(post_text) < 5 or len(post_text) > 300:
                    continue # Skip empty or extremely long rants
                    
                poster = "Unknown"
                post_root = post.find_parent('div', id=re.compile(r'^edit\d+'))
                if post_root:
                    ulink = post_root.find('a', class_='bigusername')
                    if ulink:
                        poster = ulink.get_text(strip=True)
                        
                # Ask Ollama
                prompt = prompt_template.replace('{text}', post_text)
                try:
                    response = client.chat(model='gemma3:12b', messages=[{'role': 'user', 'content': prompt}],
                                           options=chat_options(), keep_alive=-1)
                    result = response['message']['content'].strip()
                    if result.lower() != 'null' and ' - ' in result:
                        artist, song = result.split(' - ', 1)
                        # Use a fake URL as a unique key
                        fake_url = f"text://page{page}_{poster}_{len(entries)}"
                        entries[fake_url] = {
                            "video_id": "",
                            "raw_title": result,
                            "artist": artist.strip(),
                            "song": song.strip(),
                            "album": "",
                            "year": "",
                            "genre": "",
                            "channel": "",
                            "poster": poster,
                            "page": page,
                            "status": "resolved"
                        }
                        page_count += 1
                except Exception:
                    continue

            if page % 10 == 0 or page == end_page:
                print(f"  Page {page}/{end_page} — {len(entries)} text songs extracted (+{page_count})")

            checkpoint["last_page"] = page
            checkpoint["entries"] = entries
            save_json(CHECKPOINT_TEXT_EXTRACTED, checkpoint)
            time.sleep(SCRAPE_DELAY)
            
        except requests.RequestException as e:
            print(f"  ⚠ Page {page} failed: {e}. Saving checkpoint...")
            break

    print(f"✓ Text extraction complete: {len(entries)} songs found.")
    return entries


# ===========================================================================
# Stage 2: Resolve YouTube Metadata via yt-dlp
# ===========================================================================
def stage_resolve():
    """Resolve YouTube URLs to Artist - Song using yt-dlp."""
    ensure_work_dir()

    urls = load_json(CHECKPOINT_URLS)
    if not urls:
        # Fall back to scrape checkpoint
        scrape_data = load_json(CHECKPOINT_SCRAPE, {})
        urls = scrape_data.get("urls", {})

    if not urls:
        print("✗ No URLs found. Run --stage scrape first.")
        return {}

    resolved = load_json(CHECKPOINT_RESOLVED, {})
    remaining = [u for u in urls if u not in resolved]

    if not remaining:
        print(f"✓ All {len(resolved)} URLs already resolved")
        return resolved

    print(f"🎵 Resolving {len(remaining)} YouTube URLs ({len(resolved)} already done)...")

    for i, url in enumerate(remaining):
        vid_info = urls[url]
        video_id = vid_info.get("video_id", "")

        try:
            result = subprocess.run(
                [
                    "yt-dlp",
                    "--print", "%(title)s|||%(artist)s|||%(album)s|||%(release_year)s|||%(genre)s|||%(channel)s",
                    "--skip-download",
                    "--no-warnings",
                    "--socket-timeout", "10",
                    url,
                ],
                capture_output=True, text=True, timeout=20
            )

            if result.returncode == 0 and result.stdout.strip():
                parts = result.stdout.strip().split("|||")
                title = parts[0] if len(parts) > 0 else ""
                yt_artist = parts[1] if len(parts) > 1 and parts[1] != "NA" else ""
                yt_album = parts[2] if len(parts) > 2 and parts[2] != "NA" else ""
                yt_year = parts[3] if len(parts) > 3 and parts[3] != "NA" else ""
                yt_genre = parts[4] if len(parts) > 4 and parts[4] != "NA" else ""
                channel = parts[5] if len(parts) > 5 and parts[5] != "NA" else ""

                # Parse Artist - Song from title
                artist, song = parse_artist_song(title, yt_artist, channel)

                resolved[url] = {
                    "video_id": video_id,
                    "raw_title": title,
                    "artist": artist,
                    "song": song,
                    "album": yt_album,
                    "year": yt_year,
                    "genre": yt_genre,
                    "channel": channel,
                    "poster": vid_info.get("poster", "Unknown"),
                    "page": vid_info.get("first_seen_page", 0),
                    "status": "resolved",
                }
            else:
                # Video unavailable / deleted / private
                resolved[url] = {
                    "video_id": video_id,
                    "raw_title": "",
                    "artist": "",
                    "song": "",
                    "album": "",
                    "year": "",
                    "genre": "",
                    "channel": "",
                    "poster": vid_info.get("poster", "Unknown"),
                    "page": vid_info.get("first_seen_page", 0),
                    "status": "unavailable",
                    "error": result.stderr.strip()[:200] if result.stderr else "No output",
                }

        except (subprocess.TimeoutExpired, Exception) as e:
            resolved[url] = {
                "video_id": video_id,
                "raw_title": "",
                "artist": "",
                "song": "",
                "album": "",
                "year": "",
                "genre": "",
                "channel": "",
                "poster": vid_info.get("poster", "Unknown"),
                "page": vid_info.get("first_seen_page", 0),
                "status": "error",
                "error": str(e)[:200],
            }

        # Progress
        done = len(resolved)
        total = len(urls)
        if (i + 1) % 25 == 0 or (i + 1) == len(remaining):
            available = sum(1 for v in resolved.values() if v.get("status") == "resolved")
            print(f"  {done}/{total} resolved ({available} available, {done - available} unavailable/error)")

        # Checkpoint every 50
        if (i + 1) % 50 == 0:
            save_json(CHECKPOINT_RESOLVED, resolved)

        time.sleep(YTDLP_DELAY)

    save_json(CHECKPOINT_RESOLVED, resolved)
    available = sum(1 for v in resolved.values() if v.get("status") == "resolved")
    print(f"✓ Resolution complete: {available} available / {len(resolved) - available} unavailable")
    return resolved


def parse_artist_song(title: str, yt_artist: str, channel: str) -> tuple[str, str]:
    """
    Parse 'Artist - Song' from a YouTube title.
    Handles common patterns:
      - Artist - Song Name
      - Artist - Song Name (Official Video)
      - Artist - Song Name [Official Music Video]
      - Artist "Song Name"
    """
    if not title:
        return ("", "")

    # Clean up common suffixes
    cleaned = title.strip()
    # Remove common video type markers
    cleaned = re.sub(r'\s*[\(\[]\s*(?:Official\s+)?(?:Music\s+)?(?:Video|Audio|Lyric(?:s)?|Visualizer|Live|HD|HQ|4K|Remaster(?:ed)?)\s*[\)\]]', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\s*[\(\[]\s*\d{4}\s*[\)\]]', '', cleaned)  # Remove (2019) etc
    cleaned = re.sub(r'\s*[\(\[]\s*(?:ft\.?|feat\.?|featuring)\s+[^\)\]]+[\)\]]', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\s*\|\s*.*$', '', cleaned)  # Remove "| Topic" suffixes
    cleaned = cleaned.strip()

    # Primary split: "Artist - Song"
    separators = [' - ', ' — ', ' – ', ' // ', ' ~ ']
    for sep in separators:
        if sep in cleaned:
            parts = cleaned.split(sep, 1)
            artist = parts[0].strip()
            song = parts[1].strip()
            if artist and song:
                return (artist, song)

    # Fallback: if yt-dlp found an artist, use title as song
    if yt_artist:
        return (yt_artist, cleaned)

    # Fallback: use channel as artist, title as song
    if channel and channel != "NA":
        return (channel, cleaned)

    # Last resort: title is all we have
    return ("", cleaned)


# ===========================================================================
# Feature 2: Wayback Machine Recovery
# ===========================================================================
def stage_recover_dead():
    """Attempt to recover dead YouTube links using the Wayback Machine CDX API."""
    ensure_work_dir()
    resolved = load_json(CHECKPOINT_RESOLVED, {})
    if not resolved:
        print("✗ No resolved data. Run --stage resolve first.")
        return {}
        
    dead_urls = [url for url, data in resolved.items() if data.get("status") in ("unavailable", "error")]
    if not dead_urls:
        print("✓ No dead links to recover!")
        return resolved

    # Load or initialize the wayback tried checkpoint
    wayback_tried = load_json(CHECKPOINT_WAYBACK_TRIED, [])
    if not wayback_tried:
        # If the file does not exist, we treat all currently resolved dead_urls as already tried
        # to avoid re-checking the existing 1000+ dead links.
        wayback_tried = dead_urls.copy()
        save_json(CHECKPOINT_WAYBACK_TRIED, wayback_tried)
        print(f"✓ Initialized {len(wayback_tried)} existing dead links as already tried by Wayback Machine.")
        return resolved

    # Filter out dead urls that have already been tried
    tried_set = set(wayback_tried)
    to_check = [url for url in dead_urls if url not in tried_set]
    
    if not to_check:
        print("✓ All dead links have already been tried for Wayback Machine recovery.")
        return resolved
        
    print(f"🕵️ Attempting Wayback Machine recovery on {len(to_check)} new dead links...")
    recovered_count = 0
    
    for i, url in enumerate(to_check):
        data = resolved[url]
        try:
            # Query CDX API
            cdx_url = f"http://web.archive.org/cdx/search/cdx?url={url}&output=json&limit=1"
            resp = requests.get(cdx_url, timeout=10)
            if resp.status_code == 200:
                try:
                    cdx_data = resp.json()
                    if len(cdx_data) > 1: # Row 0 is header, Row 1 is data
                        timestamp = cdx_data[1][1]
                        snapshot_url = f"http://web.archive.org/web/{timestamp}/{url}"
                        
                        # Fetch snapshot to grab title
                        snap_resp = requests.get(snapshot_url, timeout=15)
                        if snap_resp.status_code == 200:
                            soup = BeautifulSoup(snap_resp.text, 'html.parser')
                            title_tag = soup.find('title')
                            if title_tag:
                                title = title_tag.get_text(strip=True)
                                title = title.replace(" - YouTube", "").strip()
                                artist, song = parse_artist_song(title, "", "")
                                if artist or song:
                                    data["raw_title"] = title
                                    data["artist"] = artist
                                    data["song"] = song
                                    data["status"] = "resolved"
                                    resolved[url] = data
                                    recovered_count += 1
                                    print(f"    ✓ Recovered: {title}")
                except json.JSONDecodeError:
                    pass
        except Exception:
            pass # Wayback Machine is flaky, ignore errors
            
        wayback_tried.append(url)
        
        if (i + 1) % 50 == 0 or (i + 1) == len(to_check):
            print(f"  {i+1}/{len(to_check)} dead links checked ({recovered_count} recovered so far)")
            save_json(CHECKPOINT_RESOLVED, resolved)
            save_json(CHECKPOINT_WAYBACK_TRIED, wayback_tried)
            
        time.sleep(2) # Be very gentle with Wayback Machine API
        
    save_json(CHECKPOINT_RESOLVED, resolved)
    save_json(CHECKPOINT_WAYBACK_TRIED, wayback_tried)
    print(f"✓ Wayback Recovery complete! Resurrected {recovered_count} songs.")
    return resolved


# ===========================================================================
# Stage 3: Enrich with MusicBrainz
# ===========================================================================
def stage_enrich():
    """Enrich resolved tracks with album/year/genre from MusicBrainz."""
    ensure_work_dir()

    resolved = load_json(CHECKPOINT_RESOLVED, {})
    if not resolved:
        print("✗ No resolved data. Run --stage resolve first.")
        return {}

    enriched = load_json(CHECKPOINT_ENRICHED, {})

    # Only enrich tracks that have artist+song but are missing album/year/genre
    needs_enrichment = []
    for url, data in resolved.items():
        if data.get("status") != "resolved":
            continue
        if url in enriched:
            continue
        if data.get("artist") and data.get("song"):
            # Only if we're missing metadata
            if not data.get("album") or not data.get("year") or not data.get("genre"):
                needs_enrichment.append(url)
            else:
                enriched[url] = data  # Already complete
        else:
            enriched[url] = data  # Can't enrich without artist/song

    if not needs_enrichment:
        # Copy over any remaining resolved entries
        for url, data in resolved.items():
            if url not in enriched:
                enriched[url] = data
        save_json(CHECKPOINT_ENRICHED, enriched)
        print(f"✓ Enrichment complete ({len(enriched)} entries)")
        return enriched

    import musicbrainzngs
    musicbrainzngs.set_useragent("music-genre-lookup", "1.0")
    from utils.audio.genre_lookup import Genres
    genres = Genres()

    print(f"🔍 Enriching {len(needs_enrichment)} tracks via MusicBrainz ({len(enriched)} already done)...")

    for i, url in enumerate(needs_enrichment):
        data = resolved[url].copy()
        artist = data.get("artist", "")
        song = data.get("song", "")

        try:
            # Search for the recording
            result = musicbrainzngs.search_recordings(
                query=f'recording:"{song}" AND artist:"{artist}"',
                limit=1
            )

            recordings = result.get("recording-list", [])
            if recordings:
                rec = recordings[0]
                # Get release info
                releases = rec.get("release-list", [])
                if releases:
                    release = releases[0]
                    if not data.get("album"):
                        data["album"] = release.get("title", "")
                    if not data.get("year"):
                        date = release.get("date", "")
                        if date:
                            data["year"] = date[:4]

                # Get tags (genre approximation)
                tags = rec.get("tag-list", [])
                if tags and not data.get("genre"):
                    # Pick the highest-scored tag
                    tags.sort(key=lambda t: int(t.get("count", 0)), reverse=True)
                    data["genre"] = tags[0].get("name", "").title()

                # Update artist name to canonical form if available
                artist_credit = rec.get("artist-credit", [])
                if artist_credit:
                    canonical = artist_credit[0].get("artist", {}).get("name", "")
                    if canonical:
                        data["artist"] = canonical

        except Exception as e:
            pass  # MusicBrainz lookup is best-effort

        if not data.get("genre") and data.get("artist"):
            try:
                data["genre"] = genres.genre(data["artist"])
            except Exception as e:
                print(f"  ⚠ genre of {data['artist']}: {type(e).__name__}")

        enriched[url] = data

        if (i + 1) % 25 == 0 or (i + 1) == len(needs_enrichment):
            print(f"  {len(enriched)}/{len(resolved)} enriched")

        if (i + 1) % 100 == 0:
            save_json(CHECKPOINT_ENRICHED, enriched)

        time.sleep(MB_DELAY)

    # Copy any remaining non-enrichable entries
    for url, data in resolved.items():
        if url not in enriched:
            enriched[url] = data

    genres.save()
    save_json(CHECKPOINT_ENRICHED, enriched)
    print(f"✓ Enrichment complete: {len(enriched)} entries")
    return enriched


# ===========================================================================
# Stage 4: Export CSV + Upload to Google Sheets
# ===========================================================================
def merge_rows(base: list[dict], entries: dict) -> list[dict]:
    """The sheet's rows with this run's entries added: a song already there gains
    the poster, page and URL, and fills what it had blank. No row is dropped."""
    rows = {}
    for r in base:
        row = {f: str(r.get(f) or "").strip() for f in FIELDS}
        row["Count"] = int(row["Count"] or 1)
        for f in ("Posted By", "Thread Pages", "YouTube URLs"):
            row[f] = split_cell(row[f])
        key = (row["Artist"].lower(), row["Song"].lower())
        while key in rows:                              # two rows of one name stay two rows
            key += ("",)
        rows[key] = row
    known = {u for r in rows.values() for u in r["YouTube URLs"]}

    for url, data in entries.items():
        artist, song = (data.get("artist") or "").strip(), (data.get("song") or "").strip()
        if data.get("status") != "resolved" or not (artist or song) or url in known:
            continue
        key = (artist.lower(), song.lower())
        row = rows.get(key)
        if row is None:
            row = rows[key] = {"Count": 0, "Artist": artist, "Song": song, "Album": "", "Year": "", "Genre": "",
                               "Posted By": [], "Thread Pages": [], "YouTube URLs": []}
        row["Count"] += 1
        known.add(url)
        for field, value in (("Posted By", data.get("poster")), ("Thread Pages", str(data.get("page") or "")),
                             ("YouTube URLs", url)):
            if value and value not in row[field]:
                row[field].append(value)
        for field in ("Album", "Year", "Genre"):
            row[field] = row[field] or (data.get(field.lower()) or "")

    out = []
    for row in rows.values():
        out.append({**row, **{f: ", ".join(row[f]) for f in ("Posted By", "Thread Pages", "YouTube URLs")}})
    out.sort(key=lambda r: (-r["Count"], r["Artist"].lower(), r["Song"].lower()))
    return out


def stage_genres(limit: int | None = None):
    """Look up the sheet's rows that have no genre: the songs on Deezer (three a
    second), then the artists posted most on MusicBrainz (one a second)."""
    from collections import Counter
    from utils.audio.genre_lookup import Genres, Songs, norm
    genres, songs = Genres(), Songs()
    blank = [(r["Artist"].strip(), r["Song"].strip()) for r in sheet_rows()
             if r.get("Artist", "").strip() and r.get("Song", "").strip() and not r.get("Genre")]
    artists = [a for a, _ in Counter(a for a, _ in blank).most_common() if len(a) <= 60 and norm(a) not in genres.known]
    print(f"🔍 {len(blank[:limit])} songs, then {len(artists[:limit])} artists to look up")
    for ask, todo in ((songs.genre, blank[:limit]), (genres.genre, [(a,) for a in artists[:limit]])):
        for i, what in enumerate(todo, 1):
            try:
                ask(*what)
            except Exception as e:
                print(f"  ⚠ {' - '.join(what)}: {type(e).__name__}: {str(e)[:80]}")
            if i % 250 == 0:
                print(f"  {i}/{len(todo)}")
    songs.save()
    genres.save()


def stage_upload():
    """Add this run's songs to what the sheet holds, export the CSV, and upload."""
    ensure_work_dir()

    entries = dict(load_json(CHECKPOINT_ENRICHED, {}) or load_json(CHECKPOINT_RESOLVED, {}))
    entries.update(load_json(CHECKPOINT_TEXT_EXTRACTED, {}).get("entries", {}))
    base = sheet_rows()
    rows = merge_rows(base, entries)
    if len(rows) < len(base):
        raise RuntimeError(f"{len(rows)} rows would replace the sheet's {len(base)}; nothing was uploaded")

    # Blank genres, from what is already known about the artists (the genres stage asks).
    from utils.audio.genre_lookup import Genres, Songs, settle
    genres, songs, filled = Genres(), Songs(), 0
    for row in rows:
        if not row["Genre"] and row["Artist"]:
            row["Genre"] = settle(genres.genre(row["Artist"], ask=False, sure=True),
                                  songs.genre(row["Artist"], row["Song"], ask=False))
            filled += bool(row["Genre"])

    with open(OUTPUT_CSV, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    dead = sum(1 for d in entries.values() if d.get("status") != "resolved")
    print(f"📊 CSV exported: {OUTPUT_CSV} ({len(rows)} songs, {len(rows) - len(base)} new, {filled} genres filled in, "
          f"{dead} dead links skipped)")

    print(f"📤 Uploading {len(rows)} rows to Google Sheets...")
    try:
        upload_to_sheets(rows, FIELDS)
        print(f"✓ Google Sheets updated: https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}")
    except Exception as e:
        print(f"⚠ Google Sheets upload failed: {e}")
        print(f"  CSV is saved at {OUTPUT_CSV} — you can import manually.")
        raise


def service_account_file() -> Path | None:
    for p in (Path("config/secrets/.google_service_account.json"),
              Path(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") or "config/secrets/.google_service_account.json")):
        if p.exists():
            return p
    return None


def upload_to_sheets(rows: list[dict], fieldnames: list[str]):
    """Upload data to Google Sheets with a service account."""
    sa_path = service_account_file()
    if sa_path is None:
        # A Sheets write needs OAuth or a service account; an API key only reads.
        raise RuntimeError("no service account file in config/secrets. Create one, share the sheet with it, "
                           "or import the CSV into the sheet by hand.")
    _upload_via_service_account(rows, fieldnames, sa_path)


def _upload_via_service_account(rows, fieldnames, sa_path):
    """Upload using gspread with service account credentials."""
    import gspread
    gc = gspread.service_account(filename=str(sa_path))
    sheet = gc.open_by_key(GOOGLE_SHEET_ID)
    worksheet = sheet.sheet1

    # Written over what is there, never cleared first: a write that fails leaves the old sheet.
    all_data = [fieldnames] + [[row.get(f, "") for f in fieldnames] for row in rows]
    if worksheet.row_count < len(all_data):
        worksheet.resize(rows=len(all_data))
    worksheet.update(range_name='A1', values=all_data)

    # Format header row (bold)
    worksheet.format('A1:I1', {'textFormat': {'bold': True}})

    print(f"  ✓ Uploaded {len(rows)} rows via service account")


# ===========================================================================
# Main
# ===========================================================================
def main():
    parser = argparse.ArgumentParser(description="P99 Music Thread Scraper")
    parser.add_argument("--stage", choices=["scrape", "extract_text", "resolve", "recover_dead", "enrich", "genres", "upload", "all"], default="all",
                        help="Which stage to run (default: all)")
    parser.add_argument("--max-pages", type=int, default=None, help="Stop at this page (default: the thread's last)")
    parser.add_argument("--pages-dir", type=Path, help="Read pages saved from a browser as <page number>.html here, "
                                                       "instead of the forum")
    parser.add_argument("--genre-limit", type=int, default=None, help="genres stage: look up at most this many artists")
    parser.add_argument("--reset", action="store_true",
                        help="Wipe all checkpoints and start from the sheet")
    args = parser.parse_args()

    if args.reset:
        import shutil
        if WORK_DIR.exists():
            shutil.rmtree(WORK_DIR)
        print("🗑 Checkpoints cleared")

    ensure_work_dir()

    stages = {
        "scrape": lambda: stage_scrape(args.max_pages, args.pages_dir),
        "extract_text": lambda: stage_extract_text(args.max_pages, args.pages_dir),
        "resolve": stage_resolve,
        "recover_dead": stage_recover_dead,
        "enrich": stage_enrich,
        "genres": lambda: stage_genres(args.genre_limit),
        "upload": stage_upload,
    }

    start_time = time.time()

    if args.stage == "all":
        print("=" * 60)
        print("P99 Music Thread Scraper — Full Pipeline")
        print(f"Thread: https://project1999.com/forums/showthread.php?t={THREAD_ID}")
        print(f"Pages: up to {args.max_pages or 'the last'}")
        print(f"Output: {OUTPUT_CSV}")
        print(f"Google Sheet: https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}")
        print("=" * 60)

        for name, fn in stages.items():
            print(f"\n{'─' * 40}")
            print(f"Stage: {name.upper()}")
            print(f"{'─' * 40}")
            try:
                fn()
            except ThreadClosed as e:
                print(f"✗ {e}")          # what is already on file still goes through
    else:
        try:
            stages[args.stage]()
        except ThreadClosed as e:
            print(f"✗ {e}", file=sys.stderr)
            return 1

    elapsed = time.time() - start_time
    hours, remainder = divmod(int(elapsed), 3600)
    minutes, seconds = divmod(remainder, 60)
    print(f"\n⏱ Total time: {hours}h {minutes}m {seconds}s")


if __name__ == "__main__":
    sys.exit(main())
