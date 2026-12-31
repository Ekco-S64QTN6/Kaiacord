"""
Command Registry
================

Single source of truth for Kaia's ``!`` commands: one table describing every
command, its aliases, its handler and the arguments that handler wants. The
dispatcher and ``!help`` both read from it, so a command cannot be added to
one and forgotten in the other.

Matching is on the whole first word. The previous implementation was a chain
of ``content.startswith("!news")`` tests, which routed ``!newsletter`` to the
news handler, ``!artist`` to the art renderer and ``!helper`` to help.
"""

from utils.commands.art_handler import handle_art_command
from utils.commands.audit_handler import handle_flag_command, handle_audit_command
from utils.commands.download_handler import handle_download_command
from utils.commands.dream_handler import handle_dreams_command
from utils.commands.enrich_handler import handle_enrich_command
from utils.commands.explain_handler import handle_explain_command
from utils.commands.help_handler import handle_help_command
from utils.commands.youtube_handler import handle_youtube_command
from utils.commands.look_handler import handle_look_command
from utils.commands.memory_handler import handle_memory_cmd
from utils.commands.music_handler import handle_music_command
from utils.commands.news_handler import handle_news_command
from utils.commands.scanner_handler import handle_scanner_command
from utils.commands.boards_handler import handle_boards_command
from utils.commands.radio_handler import (handle_beacons_command, handle_overnight_command, handle_buzzer_command, handle_numbers_command, handle_radio_command,
                                          handle_skyking_command, handle_tacamo_command)
from utils.commands.nightshift import handle_nightshift_command
from utils.commands.sky_handler import (handle_earth_command, handle_iss_command, handle_launch_command,
                                        handle_nasa_command, handle_quake_command, handle_rocks_command,
                                        handle_sky_command, handle_spaceweather_command)
from utils.commands.reindex_handler import handle_reindex_command
from utils.commands.rpg_handler import handle_rpg_command
from utils.commands.scores_handler import handle_scores_command
from utils.commands.selfmodel_handler import handle_selfmodel_command
from utils.commands.snapshot_handler import handle_snapshot_command
from utils.commands.stance_handler import handle_stance_command
from utils.commands.social_handler import handle_quip_command
from utils.commands.sysmon_handler import handle_sysmon_command
from utils.commands.embed_style import notice
from utils.infrastructure.logging.kaia_logger import log_debug, log_error


# Which extra arguments a handler takes beyond (ctx, msg). Handlers were
# written with three different signatures; naming them here keeps the
# dispatcher from having to know which is which.
RESPONDER = "send_kaia_response"
PERSONA = "load_persona_async"


class Command:
    """One command: how it is invoked, what runs it, and how it is documented.

    ``group`` and ``usage`` exist so ``!help`` renders from this table rather
    than from a hand-maintained copy that drifts out of sync.
    """

    __slots__ = ("name", "aliases", "handler", "extra", "group", "usage", "summary", "owner_only")

    def __init__(self, name, handler, group, summary, usage=None, aliases=(),
                 extra=None, owner_only=False):
        self.name = name
        self.aliases = tuple(aliases)
        self.handler = handler
        self.extra = extra
        self.group = group
        self.usage = usage or f"!{name}"
        self.summary = summary
        self.owner_only = owner_only

    @property
    def invocations(self):
        return (self.name,) + self.aliases


# !help's sections, in button order. Owner-only commands are listed in the
# Admin section whatever their group, so every other page is the same for
# everyone and holds only what the reader can run.
GROUP_KAIA = "🧠  Kaia"
GROUP_MUSIC = "🎵  Music & art"
GROUP_NIGHT = "🌙  Radio & sky"
GROUP_NEWS = "📰  News & social"
GROUP_KNOWLEDGE = "📚  Knowledge"
GROUP_RPG = "⚔️  Aethelgard"

GROUP_ORDER = (GROUP_KAIA, GROUP_MUSIC, GROUP_NIGHT, GROUP_NEWS, GROUP_KNOWLEDGE, GROUP_RPG)


COMMANDS = (
    # ── Kaia ─────────────────────────────────────────────────────────
    Command("help", handle_help_command, GROUP_KAIA, extra=RESPONDER,
            usage="!help [section | command]",
            summary="This directory; `!help music` explains one command"),
    # Open to everyone: read-only provenance for the previous answer, no
    # privileged state and no mutation.
    Command("explain", handle_explain_command, GROUP_KAIA, extra=RESPONDER,
            usage="!explain [n | back [n]]",
            summary="Which sources informed a reply (`!explain 2` opens source 2, "
                    "`!explain back` the retrieval before)"),
    Command("flag", handle_flag_command, GROUP_KAIA, extra=RESPONDER,
            owner_only=True, usage="!flag <construct>",
            summary="Flag retrieval nodes with a Data Rot label"),
    Command("audit", handle_audit_command, GROUP_KAIA, extra=RESPONDER,
            owner_only=True,
            summary="Show audit flag statistics"),

    Command("scores", handle_scores_command, GROUP_KAIA,
            aliases=("score", "leaderboard", "halloffame", "stats"),
            usage="!scores",
            summary="Leaderboards and memory analytics "
                    "(`!leaderboard`, `!stats`, `!halloffame`)"),
    Command("dream", handle_dreams_command, GROUP_KAIA, extra=PERSONA,
            aliases=("dreams",), owner_only=True, usage="!dream [list|generate|stats]",
            summary="Manage dream reflections"),
    Command("memory", handle_memory_cmd, GROUP_KAIA, extra=RESPONDER,
            owner_only=True, usage="!memory [beliefs | anchors | self]",
            summary="Inspect belief and anchor stores"),
    Command("selfmodel", handle_selfmodel_command, GROUP_KAIA, extra=RESPONDER,
            owner_only=True,
            summary="Rebuild the 30-day self-model from recent interactions"),
    Command("snapshot", handle_snapshot_command, GROUP_KAIA, extra=RESPONDER,
            owner_only=True,
            summary="Save a snapshot of the current conversation"),
    Command("stance", handle_stance_command, GROUP_KAIA, extra=RESPONDER,
            owner_only=True, usage="!stance [scenario | baseline | rescore]",
            summary="Pressure-test whether she holds a correct position"),

    # ── Knowledge & Ingestion ────────────────────────────────────────
    Command("enrich", handle_enrich_command, GROUP_KNOWLEDGE, extra=RESPONDER,
            owner_only=True, usage="!enrich [--category all|knowledge|logs] [--limit N] [--dry-run]",
            summary="Auto-enrich knowledge-base metadata via LLM"),
    Command("reindex", handle_reindex_command, GROUP_KNOWLEDGE, extra=RESPONDER,
            owner_only=True, usage="!reindex [--full]",
            summary="Rebuild hybrid BM25/vector RAG indices"),
    # Open to everyone: downloads are staged in knowledge_base/_ingress/, which
    # the RAG indexer skips, so nothing is retrievable until process_ingress.py
    # has cleaned and filed it.
    Command("download", handle_download_command, GROUP_KNOWLEDGE, extra=RESPONDER,
            usage="!download <url>",
            summary="Submit a URL to the knowledge base"),
    # Open, and staged like !download: the transcript lands in _ingress, which
    # the RAG indexer skips, so it is inert until it has been cleaned and filed.
    Command("youtube", handle_youtube_command, GROUP_KNOWLEDGE, extra=RESPONDER,
            aliases=("yt",), usage="!youtube <url>",
            summary="Pull a video's transcript into the knowledge base"),

    # ── Aethelgard TTRPG & Fishing ───────────────────────────────────
    Command("rpg", handle_rpg_command, GROUP_RPG, extra=RESPONDER,
            usage="!rpg [subcommand]",
            summary="Turn-based RPG status board & command menu "
                    "(`!rpg help` lists every subcommand: travel, combat, quests, the bank, fishing, housing, farming)"),

    # ── News, radio & sky, music & art ─────────────────────────────
    Command("news", handle_news_command, GROUP_NEWS, extra=RESPONDER,
            usage="!news [n | category]",
            summary="Today's headlines; `!news 3` opens story 3 with its background"),
    Command("skyking", handle_skyking_command, GROUP_NIGHT, extra=RESPONDER, aliases=("eam",),
            usage="!skyking [n | classic]",
            summary="The latest military Emergency Action Messages off the HFGCS net; "
                    "`!skyking classic` for an old Skyking broadcast"),
    Command("numbers", handle_numbers_command, GROUP_NIGHT, extra=RESPONDER,
            usage="!numbers [station] [hours]",
            summary="Number stations on the air soon, with links to listen live"),
    Command("radio", handle_radio_command, GROUP_NIGHT, extra=RESPONDER,
            usage="!radio [hfgcs | <kHz> | <station> | log [n] | listen | off]",
            summary="What Kaia has heard on shortwave; `!radio hfgcs` plays the HFGCS net live in your voice channel"),
    Command("tacamo", handle_tacamo_command, GROUP_NIGHT, extra=RESPONDER,
            summary="Are the EAM relay planes (E-6B TACAMO, E-4B) broadcasting on ADS-B?"),
    Command("scanner", handle_scanner_command, GROUP_NIGHT, extra=RESPONDER, aliases=("localradio",),
            usage="!scanner [history | dash | scan | off]",
            summary="The local RTL-SDR scanner: what it has caught overnight; `dash` opens KAIA//RX, "
                    "`scan` listens along in your voice channel"),
    Command("boards", handle_boards_command, GROUP_NEWS, extra=RESPONDER, aliases=("moltbook", "agentboards"),
            usage="!boards [now]",
            summary="Kaia on the AI agent boards (Moltbook, Agent Room, field notes): what she read and said"),
    Command("buzzer", handle_buzzer_command, GROUP_NIGHT, extra=RESPONDER, aliases=("uvb76",),
            usage="!buzzer [off]",
            summary="UVB-76, The Buzzer, live in your voice channel"),
    Command("iss", handle_iss_command, GROUP_NIGHT, extra=RESPONDER,
            summary="Where the space station is, who's in orbit, and when it next passes over you"),
    Command("nasa", handle_nasa_command, GROUP_NIGHT, extra=RESPONDER, aliases=("apod", "dsn"),
            summary="NASA's picture of the day, and which spacecraft the Deep Space Network is talking to now"),
    Command("earth", handle_earth_command, GROUP_NIGHT, extra=RESPONDER,
            summary="The latest picture of the whole sunlit Earth, from DSCOVR a million miles out"),
    Command("spaceweather", handle_spaceweather_command, GROUP_NIGHT, extra=RESPONDER, aliases=("sun",),
            summary="Geomagnetic activity, flares, and how HF radio is holding up"),
    Command("rocks", handle_rocks_command, GROUP_NIGHT, extra=RESPONDER, aliases=("asteroids",),
            summary="Asteroids passing close in the next month"),
    Command("launch", handle_launch_command, GROUP_NIGHT, extra=RESPONDER, aliases=("launches",),
            summary="The next rocket launches, anywhere"),
    Command("quake", handle_quake_command, GROUP_NIGHT, extra=RESPONDER, aliases=("quakes",),
            summary="Magnitude 4.5+ earthquakes in the last day"),
    Command("sky", handle_sky_command, GROUP_NIGHT, extra=RESPONDER,
            summary="Tonight overhead: the moon, planets, meteor showers, the next ISS pass"),
    Command("beacons", handle_beacons_command, GROUP_NIGHT, extra=RESPONDER,
            usage="!beacons [20 | 17 | 15 | 12 | 10]",
            summary="Kaia listens to the worldwide HF beacon chain and says which continents she can hear"),
    Command("overnight", handle_overnight_command, GROUP_NIGHT, extra=RESPONDER,
            summary="Kaia writes up what her night shift saw — recordings, EAMs, the sky — from real data"),
    Command("nightshift", handle_nightshift_command, GROUP_NIGHT, extra=RESPONDER,
            summary="Every radio and sky feature as buttons"),
    Command("quip", handle_quip_command, GROUP_NEWS,
            summary="Draft a social post (10-minute cooldown; owners exempt)"),
    Command("art", handle_art_command, GROUP_MUSIC, extra=RESPONDER,
            usage="!art [loop] [what to make] [--seed N] [--palette NAME] · !art breed|mutate|morph|sheep [sheep…] "
                  "· !art flock · !art help · !art mandelbrot [weirdly.net link]",
            summary="Kaia makes an Electric Sheep — from your words, her mood, or an attached image's colours; "
                    "`loop` posts it moving; she breeds and mutates her own flock, and 👍 / 👎 votes steer it"),
    Command("music", handle_music_command, GROUP_MUSIC, extra=RESPONDER,
            usage="!music on [--genre] | off | status | <request> | records [query | sets | <n>] | skip",
            summary="Kaia DJs a live-coded set in your voice channel; "
                    "take requests with `!music darker`, `!music drop` … (`!music help`)"),
    # Owner only: the camera looks into somebody's home.
    Command("look", handle_look_command, GROUP_KAIA, aliases=("webcam", "cam"),
            owner_only=True, usage="!look [question]",
            summary="Kaia takes a picture with the webcam and says what's going on in the room"),
    Command("sysmon", handle_sysmon_command, GROUP_KAIA, extra=RESPONDER,
            owner_only=True,
            summary="Live system/hardware monitoring dashboard"),
)


def _build_lookup():
    """Map every invocation to its command, rejecting duplicates at import."""
    table = {}
    for cmd in COMMANDS:
        for word in cmd.invocations:
            key = f"!{word}"
            if key in table:
                raise ValueError(
                    f"Duplicate command invocation {key!r}: "
                    f"{table[key].name} and {cmd.name}"
                )
            table[key] = cmd
    return table


LOOKUP = _build_lookup()


def resolve(content: str):
    """Return the Command for a message, or None.

    Only the first whitespace-delimited word is considered, so ``!news`` and
    ``!news tech`` both resolve while ``!newsletter`` does not.
    """
    if not content:
        return None
    stripped = content.strip()
    if not stripped.startswith("!"):
        return None
    return LOOKUP.get(stripped.split(maxsplit=1)[0].lower())


#: Commands whose handler answers `help` itself. Every other command is shown
#: its card for `!<command> help`, never run with "help" as its argument:
#: `!enrich help` started a write run and `!quip help` posted.
ANSWERS_HELP = frozenset({"help", "art", "music", "rpg", "nightshift"})


def _asks_for_help(content: str) -> bool:
    parts = (content or "").strip().split()
    return len(parts) == 2 and parts[1].lower() in ("help", "-h", "--help", "?")


async def dispatch_command(ctx, msg, load_persona_async, send_kaia_response):
    """Route a message to its command handler.

    Returns True if the message was a command (whether or not the handler
    succeeded), so the caller knows not to treat it as conversation.
    """
    cmd = resolve(msg.content)
    if cmd is None:
        return False

    from utils.infrastructure.system.yaml_config import config
    author = msg.author
    is_owner = bool(config.is_owner(getattr(author, "name", ""), getattr(author, "display_name", None),
                                    str(getattr(author, "id", ""))))

    # The gate lives here as well as in each handler: a new owner-only command
    # that forgets its own check is still closed.
    if cmd.owner_only and not is_owner:
        try:
            await msg.channel.send(embed=notice("you aren't my architect. restricted.", error=True))
        except Exception:
            pass
        return True

    if cmd.name not in ANSWERS_HELP and _asks_for_help(msg.content):
        from utils.commands.help_handler import command_embed
        try:
            await msg.channel.send(embed=command_embed(cmd, is_owner))
        except Exception as e:
            log_error(f"Help card for !{cmd.name} failed: {e}")
        return True

    extras = {RESPONDER: send_kaia_response, PERSONA: load_persona_async}
    args = (ctx, msg) if cmd.extra is None else (ctx, msg, extras[cmd.extra])

    try:
        await cmd.handler(*args)
    except Exception as e:
        # A failing command must not fall through to the chat pipeline, which
        # would answer "!reindex --full" as if it were conversation.
        import traceback
        from utils.core.private_turn import diagnostic_detail
        log_error(f"Command !{cmd.name} raised: {type(e).__name__}: {diagnostic_detail(e)}\n"
                  f"{diagnostic_detail(traceback.format_exc())}")
        try:
            await msg.channel.send(embed=notice(f"`!{cmd.name}` failed. check the logs.", error=True))
        except Exception:
            pass
    else:
        log_debug(f"Dispatched !{cmd.name} for {msg.author.name}")
    return True
