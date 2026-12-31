import os
import re


def get_node_text(node) -> str:
    """Extract text content from RAG node regardless of format (DRY helper)."""
    if not node: return ""
    
    # Handle NodeWithScore wrapper
    if hasattr(node, 'node'):
        node = node.node
        
    if hasattr(node, 'get_content'):
        return node.get_content()
    if hasattr(node, 'text'):
        return node.text
    if isinstance(node, dict):
        return node.get('text', node.get('content', ''))
    return str(node)

def get_node_metadata(node) -> dict:
    """Extract metadata from RAG node regardless of format."""
    if not node: return {}
    
    # Handle NodeWithScore wrapper
    if hasattr(node, 'node'):
        node = node.node
        
    if hasattr(node, 'metadata'):
        return node.metadata
    if isinstance(node, dict):
        return node.get('metadata', {})
    return {}


def is_news_node(metadata) -> bool:
    """A news brief or digest: something filed under knowledge_base/news/.

    Keyed on the folder. `"news" in path` also matched a dream about a brief
    (`kaia_dreams/…/dream_…_news_brief_….md`) and documents with "news" in
    their title, and dropped them from every turn that was not about news.
    """
    metadata = metadata or {}
    path = "/" + (metadata.get("file_path") or "").replace("\\", "/").lstrip("/")
    if "/kaia_dreams/" in path:
        return False
    return "/news/" in path or metadata.get("source_type") in ("news", "news_brief", "news_summary")


def is_profile_node(metadata) -> bool:
    """A user's profile document (`user_logs/<user>/user_profile.md`).

    It lives inside the user's log folder, so a node indexed before profiles
    were typed first carries `source_type: user_logs`.
    """
    metadata = metadata or {}
    path = (metadata.get("file_path") or "").replace("\\", "/")
    return metadata.get("source_type") == "user_profile" or path.rsplit("/", 1)[-1] == "user_profile.md"


def speaker_from_log_path(path: str) -> str:
    """The display name of whoever owns a user_logs path, or ''.

    `knowledge_base/user_logs/Starkind_519557167779676160/interactions_20260912.md`
    -> `Starkind`. The directory is the only thing that identifies whose log a
    chunk came from: every user's daily file is named `interactions_<date>.md`,
    so a basename is not an identity.

    Exists because `search_recent_events` rebuilt its result metadata from
    scratch with only source_type/file_path/retrieval_method, dropping the
    `user_name` the indexer had set — so every node a recap injected reached the
    prompt unattributed. Starkind posted a fractal URL and wrote "forwarding the
    url to @Ekco he likes fractals"; with no speaker on the node, the only name
    in the text won, and the recap credited the link to Ekco.
    """
    p = (path or "").replace("\\", "/")
    if "/user_logs/" not in p:
        return ""
    try:
        folder = p.split("/user_logs/")[1].split("/")[0]
    except Exception:
        return ""
    if not folder:
        return ""
    # Folders are `<DisplayName>_<discord id>`; the id is a long digit run.
    import re as _re
    name = _re.sub(r"_\d{5,}$", "", folder)
    return name.replace("_", " ").strip()


#: How many of a person's newest logs are read for the name they go by.
NAME_LOGS_READ = 3
_LOG_SPEAKER = re.compile(r"^\[\d{4}-\d{2}-\d{2} [\d:]{8}\] ([^:\n]{2,32}):", re.M)


def log_speakers(user_dir) -> dict:
    """{name: lines} heading the lines of a user_logs folder's newest logs; Kaia apart."""
    heads: dict = {}
    try:
        logs = sorted((e.path for e in os.scandir(user_dir) if e.name.startswith("interactions_")),
                      reverse=True)[:NAME_LOGS_READ]
        for log in logs:
            with open(log, encoding="utf-8", errors="replace") as f:
                for m in _LOG_SPEAKER.finditer(f.read()):
                    name = m.group(1).strip()
                    if name.lower() != "kaia":
                        heads[name] = heads.get(name, 0) + 1
    except OSError:
        pass
    return heads


#: Accounts elsewhere that are someone on the server: written to and read from one folder.
LINKED_ACCOUNTS = {"social_bluesky_michaelschellhorn.link": "177011971818782721"}


def log_owner(folder: str) -> tuple:
    """(id, name) of whose log a user_logs folder is. An account on another platform is
    its whole folder, `social_twitch_some_login`: a login can hold underscores and dots,
    and the part after the last one is nobody's id. ("", folder) for a folder with none."""
    folder = os.path.basename(str(folder).rstrip("/"))
    if folder.startswith("social_"):
        return folder, folder.split("_", 2)[-1] or folder
    name, _, uid = folder.rpartition("_")
    return (uid, name) if name else ("", folder)


def owner_of_path(path: str) -> str:
    """The id of whose log or profile `path` is, or "" when it is under no one's folder."""
    head, mark, rest = ("/" + str(path or "").replace("\\", "/").lstrip("/")).partition("/user_logs/")
    return log_owner(rest.split("/", 1)[0])[0] if mark and "/" in rest else ""


def name_now(user_dir) -> str:
    """The name the owner of a user_logs folder goes by now, as their newest logs write
    it. The folder keeps the name they first had: naming someone to her from it makes
    one person two. A folder that is not a person's, or holds no lines, gives its own."""
    folder = os.path.basename(str(user_dir).rstrip("/"))
    uid, stem = log_owner(folder)
    if uid.isdigit() and not folder.startswith(("Kaia-", "social_")):
        heads = log_speakers(user_dir)
        if heads:
            return max(heads, key=lambda n: heads[n])
    return (stem or folder).replace("_", " ")


# ── Asking the live bot to reindex ──────────────────────────────────────────
# The maintenance loop (maintenance_tasks.rag_maintenance_task) checks for this
# file every five minutes and sweeps when it finds one. Every writer goes
# through these two functions: four of them touched a file in the wrong place —
# the repo root, knowledge_base/news/ — which the loop never looks at, so their
# "reindex now" never happened and new content waited for the hourly sweep.
def reindex_trigger_path():
    """The trigger file the live bot watches, as an absolute path."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    try:
        from utils.infrastructure.system.yaml_config import config
        kb = Path(config.knowledge_base_dir)
    except Exception:
        kb = Path("knowledge_base")
    kb = kb if kb.is_absolute() else root / kb
    try:
        from utils.infrastructure.monitoring.telemetry_paths import corpus_dir
        kb = Path(corpus_dir(str(kb)))       # a test's request stays out of the live corpus
    except Exception:
        pass
    return kb / ".trigger_reindex"


def inside_folder(path: str, folder: str) -> bool:
    """Whether `path`, with every link followed, is in `folder`."""
    folder = os.path.realpath(folder)
    return os.path.commonpath([folder, os.path.realpath(path)]) == folder


def request_reindex() -> bool:
    """Ask the live bot to sweep the corpus on its next maintenance tick."""
    try:
        path = reindex_trigger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return True
    except OSError:
        return False
