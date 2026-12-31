import json
import re
import asyncio
import aiohttp
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from utils.infrastructure.logging.kaia_logger import log_action, log_error, log_warning, log_debug
from utils.core.sanitizer import is_safe_url, public_only_connector, redact_url
from utils.core.atomic_write import write_atomic
from utils.core.html_document import clean_markdown, title_from_url
from utils.commands.embed_style import COLOR_INFO, add_field, box, clean, notice

# Max download size: 10MB
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024

# Supported content types
SUPPORTED_TYPES = {
    'text/html': 'html',
    'application/xhtml+xml': 'html',
    'application/pdf': 'pdf',
    'text/plain': 'text',
    'text/markdown': 'text',
    'text/csv': 'text',
}

#: Fetches in flight. A download is up to 10 MiB fetched and converted, open to
#: everyone, so one person runs one at a time and the bot a few.
MAX_CONCURRENT_DOWNLOADS = 2
#: Words a page needs to be worth staging; the same floor process_ingress files at.
MIN_WORDS = 50
_downloading: set = set()

#: Documents each person has added today (by Discord id). A filed document is
#: indexed and served to everyone as reference text, so what one person can add
#: in a day is limited (`download.max_per_user_per_day`; the owner is exempt).
#: Kept in memory: a restart gives everyone a fresh day, which is acceptable.
_added_today: dict = {}
_added_day: str = ""


def _daily_limit_reached(msg, who: str) -> bool:
    global _added_day
    from utils.infrastructure.system.yaml_config import config
    cap = int(config.get("download.max_per_user_per_day", 5) or 0)
    if cap <= 0:
        return False
    author = msg.author
    if config.is_owner(getattr(author, "name", ""), getattr(author, "display_name", None), who):
        return False
    today = datetime.now().strftime("%Y-%m-%d")
    if _added_day != today:
        _added_day = today
        _added_today.clear()
    return _added_today.get(who, 0) >= cap


def _note_added(who: str) -> None:
    _added_today[who] = _added_today.get(who, 0) + 1

# Blog domain patterns
BLOG_DOMAINS = ['medium.com', 'substack.com', 'dev.to', 'hashnode.dev', 'wordpress.com', 'blogger.com', 'ghost.io']

# News domain patterns
NEWS_DOMAINS = ['reuters.com', 'apnews.com', 'bbc.com', 'cnn.com', 'arstechnica.com', 
                'theverge.com', 'wired.com', 'techcrunch.com', 'hackernews', 'bleepingcomputer.com']


async def handle_download_command(ctx, msg, send_kaia_response):
    """Handle the !download <url> command — stage a document for the knowledge base.

    Open to everyone. Downloads land in `knowledge_base/_ingress/`, which is
    excluded from RAG indexing, so nothing a user submits is retrievable until
    `tools/maintenance/process_ingress.py` has normalised it, given it
    frontmatter and provenance, and filed it. The command files it straight
    away (`utils/core/ingress.py`); the hourly pass retries anything that failed.

    This replaces an owner-only gate: restricting the command stopped the
    corpus poisoning but also stopped users contributing anything, which was
    the point of the command. Staging addresses the same risk without the
    lockout, and no longer hands a caller the reindex that `!reindex` gates.
    """
    parts = msg.content.strip().split(None, 1)
    
    if len(parts) < 2 or not parts[1].strip():
        await msg.channel.send(embed=notice("usage: `!download <url>`\nsupported: HTML pages, PDFs, plain text files"))
        return

    url = parts[1].strip()
    
    # Strip Discord's angle-bracket URL wrapping
    if url.startswith('<') and url.endswith('>'):
        url = url[1:-1]
    
    # Validate URL & SSRF Check
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            await msg.channel.send(embed=notice("invalid url. needs to be http:// or https://", error=True))
            return
        if not parsed.netloc:
            await msg.channel.send(embed=notice("that doesn't look like a valid url.", error=True))
            return
        if not await asyncio.to_thread(is_safe_url, url):     # getaddrinfo blocks
            await msg.channel.send(embed=notice("access denied: internal/private IP targets are restricted.", error=True))
            return
    except Exception:
        await msg.channel.send(embed=notice("couldn't parse that url.", error=True))
        return

    # A video page is a player and a title: staged, it was 20 words that
    # filing then refused. Its transcript is what !youtube fetches.
    try:
        from tools.maintenance.youtube_to_kb_md import extract_video_id
        extract_video_id(url)
        await msg.channel.send(embed=notice("that's a youtube video. `!youtube <url>` fetches its transcript."))
        return
    except Exception:
        pass

    who = str(msg.author.id)
    if _daily_limit_reached(msg, who):
        await msg.channel.send(embed=notice("that's your limit of documents for today. try again tomorrow.", error=True))
        return
    if who in _downloading:
        await msg.channel.send(embed=notice("one download at a time. the last one is still coming in."))
        return
    if len(_downloading) >= MAX_CONCURRENT_DOWNLOADS:
        await msg.channel.send(embed=notice("already fetching a couple of documents. try again in a minute."))
        return
    _downloading.add(who)
    from utils.core import ingress, private_turn
    try:
        # Show typing while downloading
        async with msg.channel.typing():
            try:
                result = await _download_and_convert(url, *ingress.submitter(msg))
            except DownloadError as e:
                await msg.channel.send(embed=notice(f"download failed: {e}", error=True))
                return
            except Exception as e:
                log_error(f"Download command error: {e}")
                await msg.channel.send(embed=notice("something went wrong during the download. check the url and try again.", error=True))
                return
    finally:
        _downloading.discard(who)

    _note_added(who)
    # Staged outside the indexed tree, then filed straight away; filing
    # requests the reindex. The footer says where it went.
    embed = box(f"📥  {clean(result.get('title') or result['filename'], 200)}",
                ingress.SHARED_NOTE if private_turn.active() else "staged for the knowledge base.", COLOR_INFO,
                footer="cleaning it up and filing it…")
    add_field(embed, "Words", f"~{result['word_count']:,}", inline=True)
    add_field(embed, "Type", str(result['content_type']), inline=True)
    add_field(embed, "Destination", f"`{result['folder']}/`", inline=True)
    reply = await msg.channel.send(embed=embed)
    ingress.start_filing(Path(result['filepath']), reply)
    log_action(f"Staged {redact_url(url)} -> {result['filepath']} ({result['word_count']} words) "
               f"by {ingress.submitter(msg)[0]}")


class DownloadError(Exception):
    """Custom error for download failures with user-friendly messages."""
    pass


def _require_text(markdown_body: str) -> None:
    """Refuse a page with less text than filing accepts (process_ingress: 50
    words after cleaning). Fifty characters let a 20-word page through, to be
    staged, announced and then refused, with a footer promising a retry that
    could never succeed."""
    if not markdown_body or len(markdown_body.split()) < MIN_WORDS:
        raise DownloadError("couldn't extract meaningful text from that URL "
                            f"(under {MIN_WORDS} words: a login wall, a script-only page, or a media player).")


async def _download_and_convert(url: str, username: str, user_id: str) -> dict:
    """Download URL content, convert to markdown, save to knowledge_base."""
    
    timeout = aiohttp.ClientTimeout(total=30)
    headers = {
        'User-Agent': 'Mozilla/5.0 (compatible; KaiaBot/1.0; +knowledge-base-ingestion)'
    }
    
    async with aiohttp.ClientSession(timeout=timeout, headers=headers,
                                     connector=public_only_connector()) as session:
        # Prevent SSRF redirect bypass (🔴-2)
        max_redirects = 5
        current_url = url
        response = None
        for redirect_count in range(max_redirects + 1):
            resp = await session.get(current_url, allow_redirects=False)
            if resp.status in (301, 302, 303, 307, 308):
                redirect_target = resp.headers.get('Location')
                if not redirect_target:
                    response = resp
                    break
                from urllib.parse import urljoin
                redirect_target = urljoin(current_url, redirect_target)
                if not await asyncio.to_thread(is_safe_url, redirect_target):
                    resp.close()
                    raise DownloadError("ssrf block: redirecting to unsafe address")
                current_url = redirect_target
                resp.close()
                if redirect_count == max_redirects:
                    raise DownloadError("too many redirects")
                continue
            else:
                response = resp
                break
        
        async with response:
            if response.status != 200:
                raise DownloadError(f"server returned {response.status}")
            
            content_type = response.content_type or ''
            content_length = response.content_length
            
            # Check size before downloading
            if content_length and content_length > MAX_DOWNLOAD_BYTES:
                raise DownloadError(f"file too large ({content_length // 1024 // 1024}MB). max is 10MB.")
            
            # Determine type from content-type header
            file_type = None
            for mime, ftype in SUPPORTED_TYPES.items():
                if mime in content_type:
                    file_type = ftype
                    break
            
            # Fall back to URL extension
            if not file_type:
                ext = Path(urlparse(url).path).suffix.lower()
                ext_map = {'.pdf': 'pdf', '.txt': 'text', '.md': 'text', '.csv': 'text', 
                           '.html': 'html', '.htm': 'html', '.log': 'text'}
                file_type = ext_map.get(ext)
            
            if not file_type:
                raise DownloadError(f"unsupported content type: {content_type}. try HTML, PDF, or plain text.")
            
            # Download content with size guard
            raw_data = bytearray()
            async for chunk in response.content.iter_chunked(8192):
                raw_data.extend(chunk)
                if len(raw_data) > MAX_DOWNLOAD_BYTES:
                    raise DownloadError("file too large (exceeded 10MB during download).")
            
            raw_bytes = bytes(raw_data)


    # Convert based on type
    meta_info = {}
    from utils.core.pdf_worker import run_cancellable_in_thread
    if file_type == 'html':
        title, markdown_body, meta_info = await run_cancellable_in_thread(_convert_html, raw_bytes, url)
    elif file_type == 'pdf':
        title, markdown_body, meta_info = await run_cancellable_in_thread(_convert_pdf, raw_bytes, url)
    elif file_type == 'text':
        title, markdown_body, meta_info = await asyncio.to_thread(_convert_text, raw_bytes, url)
    else:
        raise DownloadError(f"unhandled type: {file_type}")
    
    _require_text(markdown_body)

    markdown_body = await asyncio.to_thread(clean_markdown, markdown_body)

    now = datetime.now()
    keywords = meta_info.get('keywords', [])
    if isinstance(keywords, str):
        keywords = [k.strip() for k in keywords.split(',') if k.strip()]

    doc_type = "Article"
    if file_type == "pdf":
        doc_type = "Whitepaper" if any(w in (title or "").lower() for w in ["whitepaper", "report", "study"]) else "Document"

    # Ensure title heading exists at top of body for strong RAG chunk weighting
    if title and not markdown_body.strip().startswith('#'):
        markdown_body = f"# {title}\n\n{markdown_body}"

    # The folder the document is *destined* for; process_ingress.py validates
    # it against an allow-list before acting on it.
    folder = _classify_folder(url, title, file_type, len(markdown_body.split()))
    filename = _make_filename(title, now)

    # Stage in _ingress rather than writing into the corpus. That directory is
    # skipped by the RAG indexer, so the document is inert until processed.
    ingress_dir = Path("./knowledge_base/_ingress")
    ingress_dir.mkdir(parents=True, exist_ok=True)
    filepath = ingress_dir / filename

    # Sidecar carries everything the processor needs plus provenance, so the
    # finished document can say who submitted it and from where. The page's
    # own author, description and keywords go with it: process_ingress builds
    # the frontmatter, and falls back on these when the model gives nothing.
    # It is written before the document so the hourly processor can never pick
    # up a document whose sidecar has not landed yet.
    sidecar = {
        'title': title,
        'source_url': redact_url(url),      # kept and retrievable: no credentials
        'submitted_by': username,
        'submitted_by_id': user_id,
        'submitted_at': now.isoformat(),
        'folder': folder,
        'content_type': file_type,
        'document_type': doc_type,
    }
    if meta_info.get('author'):
        sidecar['author'] = meta_info['author']
    if meta_info.get('summary'):
        sidecar['page_summary'] = meta_info['summary']
    if keywords:
        sidecar['keywords'] = keywords[:10]
    await asyncio.to_thread(write_atomic, filepath.with_suffix('.meta.json'), json.dumps(sidecar, indent=2))
    await asyncio.to_thread(write_atomic, filepath, markdown_body)      # up to 10 MiB and an fsync: off the loop

    word_count = len(markdown_body.split())

    return {
        'filename': filename,
        'folder': folder,
        'filepath': str(filepath),
        'word_count': word_count,
        'content_type': file_type,
        'title': title,
        'staged': True,
    }


def _convert_html(raw_bytes: bytes, url: str) -> tuple:
    """Convert HTML to markdown in a child process. Returns (title, markdown_body, meta)."""
    from utils.core import html_worker
    read = html_worker.document(raw_bytes, url)
    if read is None:
        raise DownloadError("that page is too large or too tangled to read")
    return read


#: Public downloads allow a larger document budget than inline chat links, but
#: they share the same single parser process slot as every other PDF entry point.
PDF_CHILD_MEMORY_BYTES = 768 * 1024 * 1024
PDF_CHILD_CPU_SECONDS = 45
PDF_CHILD_TIMEOUT_SECONDS = 60
PDF_MAX_PAGES = 1500
PDF_MAX_TEXT_CHARS = 4_000_000


def _read_pdf_in_child(raw_bytes: bytes) -> dict:
    """Read a downloaded PDF through the shared, resource-limited child."""
    from utils.core.pdf_worker import extract_pdf_bytes

    result = extract_pdf_bytes(
        raw_bytes,
        max_input_bytes=MAX_DOWNLOAD_BYTES,
        max_pages=PDF_MAX_PAGES,
        max_text_chars=PDF_MAX_TEXT_CHARS,
        memory_bytes=PDF_CHILD_MEMORY_BYTES,
        cpu_seconds=PDF_CHILD_CPU_SECONDS,
        timeout_seconds=PDF_CHILD_TIMEOUT_SECONDS,
    )
    if result is None:
        if len(raw_bytes) > MAX_DOWNLOAD_BYTES:
            raise DownloadError("that pdf is too large to read")
        raise DownloadError("couldn't read that pdf (encrypted, damaged, too large or resource-limited)")
    return result

def _convert_pdf(raw_bytes: bytes, url: str) -> tuple:
    """Convert PDF to markdown. Returns (title, markdown_body, meta)."""
    data = _read_pdf_in_child(raw_bytes)
    meta = {}
    title = (data.get("title") or "").strip()
    if (data.get("author") or "").strip():
        meta['author'] = data["author"].strip()
    if (data.get("subject") or "").strip():
        meta['summary'] = data["subject"].strip()

    pages_text = [f"## Page {n}\n\n{text}" for n, text in data.get("pages", [])]
    if data.get("truncated"):
        pages_text.append("*[the rest of this pdf was left out: page or length limit]*")

    if not title and pages_text:
        # Search for first substantial heading line in first page
        first_page_lines = [line.strip() for line in pages_text[0].split('\n') if line.strip() and not line.startswith('## Page')]
        for candidate in first_page_lines:
            if len(candidate) > 4 and not candidate.isdigit():
                title = candidate[:120].strip()
                break

    if not title:
        title = title_from_url(url)

    markdown_body = '\n\n'.join(pages_text)

    return title, markdown_body, meta


def _convert_text(raw_bytes: bytes, url: str) -> tuple:
    """Convert plain text to markdown. Returns (title, markdown_body, meta)."""
    try:
        text = raw_bytes.decode('utf-8')
    except UnicodeDecodeError:
        text = raw_bytes.decode('latin-1')
    
    # Use first non-empty line as title
    lines = text.strip().split('\n')
    title = ''
    for line in lines:
        if line.strip():
            title = line.strip()[:100]
            break
    
    if not title:
        title = title_from_url(url)
    
    return title, text, {}


def _classify_folder(url: str, title: str, file_type: str, word_count: int) -> str:
    """Determine which knowledge_base subfolder to save to."""
    url_lower = url.lower()
    title_lower = title.lower()
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    
    # Blog domains file to `documents/`, which holds prose scraped from the web.
    # There is no separate `blogs/` folder.
    if any(bd in domain for bd in BLOG_DOMAINS):
        return "documents"
    if '/blog/' in url_lower or '/blogs/' in url_lower or '/posts/' in url_lower:
        return "documents"
    
    # News domains
    if any(nd in domain for nd in NEWS_DOMAINS):
        return "news/daily"
    if '/news/' in url_lower and not ('/blogs/' in url_lower or '/blog/' in url_lower):
        return "news/daily"
    
    # Books: PDFs that are long or have "book" in title
    if file_type == 'pdf':
        if word_count > 10000 or 'book' in title_lower or 'manual' in title_lower or 'guide' in title_lower:
            return "books"
    
    # Research/reports
    if any(kw in title_lower for kw in ['report', 'whitepaper', 'white paper', 'analysis', 'study']):
        return "documents"
    
    # Default
    return "documents"


def _make_filename(title: str, dt: datetime) -> str:
    """Create a filesystem-safe, per-submission filename from a title."""
    import uuid

    # Sanitize title
    safe = re.sub(r'[^\w\s-]', '', title.lower())
    safe = re.sub(r'[\s_]+', '-', safe).strip('-')
    # Eighty characters of Japanese are 240 bytes, and a file name holds 255 with
    # the date, the id, the sidecar's ending and the writer's own added.
    safe = safe[:80].encode('utf-8')[:120].decode('utf-8', errors='ignore').strip('-')

    if not safe:
        safe = 'untitled'
    
    date_prefix = dt.strftime('%Y-%m-%d')
    # The date/title alone is not an identity: two people can submit the same
    # article title on the same day while an earlier item is still being filed.
    # A UUID keeps both the Markdown path and its sidecar unique per submission.
    submission_id = uuid.uuid4().hex
    return f"{date_prefix}_{safe}_{submission_id}.md"


def _trigger_reindex():
    """Touch the .trigger_reindex file so the RAG picks up new content."""
    try:
        from utils.core.rag_utils import request_reindex
        if request_reindex():
            log_debug("Requested a RAG refresh via .trigger_reindex")
    except Exception as e:
        log_warning(f"Could not trigger reindex: {e}")
