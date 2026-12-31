"""
Kaia Music Command Handler
Handles !music — joins a voice channel and performs generative music.

    !music on [--genre]     join the caller's voice channel and start
    !music off              stop and leave
    !music status           what is playing, and where in the arrangement
    !music genres           list them
    !music <genre>          switch without leaving
    !music records [query]  a set from the local record library, mixed record
                            to record (starting from the query, if given)
    !music records sets     the finished mixes, then her saved sets, numbered
    !music records <n>      play number n (the rotation stays where it is)
    !music skip             the next record, now
    !music booth            the DJ booth window: both decks and the mixer, live

The sound engine is Strudel (https://codeberg.org/uzu/strudel, AGPL-3.0),
driven in a local browser and captured off a PipeWire null sink. It is CPU and
GPU-light for this process — the synthesis happens in the browser — and shares
nothing with the inference path, so the chat model keeps its VRAM.
"""

from __future__ import annotations

import asyncio
import re
import time
import traceback
from pathlib import Path

import discord

from utils.audio import dj
from utils.audio.strudel_patterns import (DEFAULT_GENRE, GENRES, describe,
                                          genre_names)
from utils.audio.strudel_session import (active_sessions, get_session,
                                         start_session)
from utils.commands.embed_style import add_field, box, clean, notice
from utils.infrastructure.logging.kaia_logger import (log_action, log_error,
                                                      log_warning)
from utils.infrastructure.logging.swallowed import swallowed
from utils.infrastructure.system.yaml_config import config

COLOR_MUSIC = 0x5B4B8A
_last_start: dict[int, float] = {}
#: Guilds whose set is being brought up. A start takes longer than _COOLDOWN_S
#: (Chromium, the warm-up, the prime), so the cooldown alone let a second
#: `!music on` begin a second startup that stopped the first.
_starting: set[int] = set()
#: Guilds where a start waits for a load, and whether it was called off meanwhile.
_waiting: dict[int, bool] = {}
_COOLDOWN_S = 20

_ON = {"on", "start", "play", "join"}
_OFF = {"off", "stop", "leave", "quit"}
_INFO = {"status", "info", "now", "genres", "list", "help"}
_RECORDS = {"records", "vinyl", "crate", "library"}
_SKIP = {"skip", "next"}
_BOOTH = {"booth", "decks", "dashboard"}


def _parse(parts: list[str]) -> tuple[str, str | None, str]:
    """(verb, genre, request). Anything that is not a verb or a genre is a request."""
    verb, genre, rest = "", None, []
    for raw in parts[1:]:
        tok = raw.lstrip("-").lower()
        if tok in GENRES:
            genre = tok
        elif tok in _ON or tok in _OFF or tok in _INFO:
            verb = verb or tok
        else:
            rest.append(raw)
    request = " ".join(rest)
    if not verb:
        verb = "on" if genre else ("request" if request else "status")
    return verb, genre, request


#: How long a set waits for whatever is loading before it starts regardless.
_LOADING_WAIT_S = 120.0
_LOADING_POLL_S = 1.5
#: Her memory not loaded counts as loading this long after the process started:
#: commands are answered some seconds before the load begins. Past it, it failed.
_BOOT_S = 120.0
_PROCESS_STARTED = time.monotonic()


def loading_now(ctx) -> dict:
    """What a set would be played into: `voice_busy.loading`, or the start that
    has not got as far as loading anything yet."""
    from utils.audio import voice_busy
    now = voice_busy.loading()
    if now or time.monotonic() - _PROCESS_STARTED > _BOOT_S:
        return now
    if getattr(getattr(ctx, "rag", None), "_initialized", True) is False:
        return {"label": "starting up", "done": 0, "total": 0}
    return {}


def loading_bar(now: dict) -> str:
    """What is loading and how far it is, as a line."""
    total, done = now.get("total", 0), now.get("done", 0)
    if not total:
        return f"{now['label']} …"
    cells = 12
    full = min(cells, int(cells * done / total))
    return f"{now['label']} {'▰' * full}{'▱' * (cells - full)} {done}/{total}"


async def wait_for_loading(ctx, msg) -> bool:
    """Nothing is played into a load (`voice_busy.loading`): the first minute
    after a start, or a big read of new documents, takes the interpreter from
    the mixer for hundreds of milliseconds at a time. Says what it is waiting
    for and how far it has got. One start waits at a time in a guild; False when
    this one is not to go on: another waits already, or `!music off` came."""
    now = loading_now(ctx)
    if not now:
        return True
    guild_id = msg.guild.id
    if guild_id in _waiting:
        await msg.channel.send(embed=notice("i'm already waiting to start — give me a moment."))
        return False
    _waiting[guild_id] = False
    try:
        return await _until_loaded(ctx, msg, now)
    finally:
        _waiting.pop(guild_id, None)


async def _until_loaded(ctx, msg, now: dict) -> bool:
    box_text = lambda s: notice(f"⏳ {s}\ni'll start the music when that's done.")
    sent = await msg.channel.send(embed=box_text(loading_bar(now)))
    deadline = time.monotonic() + _LOADING_WAIT_S
    shown, quiet, said = loading_bar(now), 0, "still loading. starting anyway, so it may stutter at first."
    while time.monotonic() < deadline:
        await asyncio.sleep(_LOADING_POLL_S)
        if _waiting.get(msg.guild.id):
            said = "okay, not starting."
            break
        now = loading_now(ctx)
        if not now:
            quiet += 1
            if quiet >= 2:                          # one load follows another at a start
                said = "loaded — bringing the music up."
                break
            continue
        quiet = 0
        line = loading_bar(now)
        if line != shown:
            shown = line
            try:
                await sent.edit(embed=box_text(line))
            except Exception:                       # the message was deleted, or Discord was slow
                pass
    try:
        await sent.edit(embed=notice(said))
    except Exception:
        pass
    return not _waiting.get(msg.guild.id)


async def _voice_channel(msg):
    """The voice channel whoever asked is in, if she can speak there; None, having said why, if not."""
    voice_state = getattr(msg.author, "voice", None)
    channel = getattr(voice_state, "channel", None)
    if not channel:
        await msg.channel.send(embed=notice("join a voice channel first."))
        return None
    perms = channel.permissions_for(msg.guild.me)
    if not (perms.connect and perms.speak):
        await msg.channel.send(embed=notice(f"i can't speak in {channel.name}.", error=True))
        return None
    return channel


async def handle_music_command(ctx, msg, send_kaia_response):
    if not config.get("music.enabled", True):
        await msg.channel.send(embed=notice("the music engine is switched off."))
        return
    if msg.guild is None:
        await msg.channel.send(embed=notice("only in a server voice channel."))
        return

    parts = msg.content.strip().split()
    if len(parts) > 1 and parts[1].lower() in _RECORDS:
        return await _records(ctx, msg, " ".join(parts[2:]))
    from utils.audio.records import get_records
    crate_session = get_records(msg.guild.id)
    if len(parts) > 1 and parts[1].lower() in _BOOTH:                 # with or without a set running
        from utils.audio import dj_dashboard
        await asyncio.to_thread(dj_dashboard.open_window)
        return await msg.channel.send(embed=notice(
            f"the booth is open on my screen — {dj_dashboard.url() or 'the server would not start'}"))
    if crate_session and len(parts) > 1 and parts[1].lower() in _SKIP:
        if getattr(crate_session, "premixed", False):
            return await msg.channel.send(embed=notice("this is one continuous mix. `!music off` stops it."))
        crate_session.skip()
        return await msg.channel.send(embed=notice("bringing the next one in."))

    verb, genre, request = _parse(parts)
    # Records is the active mode when present. Do not resolve or mutate the
    # separate Strudel session for a records-mode listener request.
    session = None if crate_session else get_session(msg.guild.id)
    if crate_session and verb in _OFF:
        await msg.channel.send(embed=notice("fading out."))
        return await crate_session.stop()
    if crate_session and verb in {"status", "info", "now"}:
        return await msg.channel.send(embed=_records_status(crate_session))

    if verb in {"genres", "list"}:
        embed = box("🎧  What I can play",
                    "\n".join(f"`{g}` — {GENRES[g]['blurb']}" for g in genre_names()),
                    COLOR_MUSIC, footer="!music on to let me pick · !music on --house to choose")
        await msg.channel.send(embed=embed)
        return

    if verb == "help":
        embed = box("🎧  Music", "\n".join((
            "`!music on` — i pick something for the mood we're in",
            "`!music on --<genre>` · `!music <genre>` — play or switch genre",
            "`!music off` · `!music status` · `!music genres`",
            "`!music records [artist or title]` — records from the library, mixed · "
            "`!music records sets` — my mixes and sets, numbered · `!music records <n>` — play one · `!music skip` · "
            "`!music booth` — the DJ booth window",
            "",
            "**records direction:** more/less bass · darker/brighter · build/drop · calmer/harder",
            "**records limits:** a request steers her next pick, not the record already queued; vocals and drums can't be asked for",
            "**Strudel requests:** " + " · ".join(f"`{r}`" for r in dj.REQUESTS),
        )), COLOR_MUSIC)
        await msg.channel.send(embed=embed)
        return

    if verb == "request":
        if crate_session:
            if getattr(crate_session, "premixed", False):
                return await msg.channel.send(embed=notice("this mix is prerecorded. `!music records` starts a live set."))
            result = await crate_session.request(request, getattr(msg.author, "display_name", ""))
            await msg.channel.send(embed=notice(
                f"🎧 {result.reply}" if result.understood else result.reply,
                error=not result.understood,
            ))
            return
        if not session:
            await msg.channel.send(embed=notice(
                "i'm not playing anything — `!music on` first.", error=True))
            return
        result = await session.request(request, getattr(msg.author, "display_name", ""))
        if not result.understood:
            await msg.channel.send(embed=notice(
                "not sure what you want there. try " + ", ".join(f"`{r}`" for r in dj.REQUESTS) + "."))
            return
        await msg.channel.send(embed=notice(f"🎧 {result.reply}"))
        return

    if verb in {"status", "info", "now"}:
        if not session:
            await msg.channel.send(embed=notice("nothing playing. `!music on` and i'll pick something."))
            return
        s = session.stats()
        bpm = dj.bpm_of(session.perf.cpm)
        e = box("🎧  kaia radio", f"*{clean(s['section'], 200)}*", COLOR_MUSIC,
                footer=f"up {s['uptime_min']} min · pass {s['passes'] + 1} · "
                       f"{s['underruns']} underruns · !music help for requests")
        add_field(e, "Genre", f"{s['genre']} · {bpm:g} bpm" if bpm else s["genre"], inline=True)
        add_field(e, "Channel", s["channel"], inline=True)
        add_field(e, "Listeners", str(s["listeners"]), inline=True)
        add_field(e, "Playing", " + ".join(s["lanes"]) or "—", inline=False)
        await msg.channel.send(embed=e)
        return

    if verb in _OFF:
        if not session and msg.guild.id in _waiting:
            _waiting[msg.guild.id] = True
            await msg.channel.send(embed=notice("okay, i won't start."))
            return
        if not session:
            await msg.channel.send(embed=notice("i'm not playing anything."))
            return
        await msg.channel.send(embed=notice("winding it down."))
        await session.stop()
        return

    # ── on / switch ──────────────────────────────────────────────────
    if session and genre and genre != session.genre:
        switched = await session.set_genre(genre)
        await msg.channel.send(embed=notice(
            f"shifting to *{genre}*." if switched else "someone's editing the set. i'll leave it with them."))
        return
    if session:
        await msg.channel.send(embed=notice(
            f"already playing *{session.genre}* in {session.channel_name}."))
        return

    channel = await _voice_channel(msg)
    if channel is None:
        return

    now = time.time()
    if msg.guild.id in _starting:
        await msg.channel.send(embed=notice("i'm still setting up. one moment."))
        return
    if now - _last_start.get(msg.guild.id, 0.0) < _COOLDOWN_S:
        await msg.channel.send(embed=notice("give me a moment."))
        return
    limit = int(config.get("music.max_concurrent_sessions", 1))
    if len(active_sessions()) >= limit:
        await msg.channel.send(embed=notice("i'm already playing elsewhere."))
        return

    _last_start[msg.guild.id] = now
    _starting.add(msg.guild.id)
    try:
        go = await wait_for_loading(ctx, msg)
    finally:
        _starting.discard(msg.guild.id)
    # Whoever asked may have left or moved while it waited.
    channel = await _voice_channel(msg) if go else None
    if channel is None:
        return
    why = ""
    if not genre:
        # Her pick: mood and the hour. The configured default is only the
        # fallback if that fails.
        try:
            from datetime import datetime
            from utils.core.kaia_art_intent import mood
            genre, why = dj.pick_genre(mood(), datetime.now().hour, GENRES)
        except Exception as _lost:
            swallowed(_lost)
            genre = config.get("music.default_genre", DEFAULT_GENRE)
    if genre not in GENRES:
        genre = DEFAULT_GENRE

    _starting.add(msg.guild.id)
    try:
        async with msg.channel.typing():
            await start_session(channel, genre=genre,
                                requested_by=msg.author.display_name,
                                text_channel=msg.channel)
    except RuntimeError as exc:
        log_error(f"[music] engine unavailable: {exc}")
        await msg.channel.send(embed=notice(
            "the music engine won't start — assets or audio sink are missing. "
            "`tools/maintenance/fetch_music_assets.py` sets them up.", error=True))
        return
    except (discord.ClientException, asyncio.TimeoutError) as exc:
        log_warning(f"[music] join failed: {_why(exc)}")
        await msg.channel.send(embed=notice("i couldn't get into that channel.", error=True))
        return
    except Exception as exc:
        log_error(f"[music] start failed: {_why(exc)}\n{traceback.format_exc()}")
        await msg.channel.send(embed=notice("something went wrong starting the sound.", error=True))
        return
    finally:
        _starting.discard(msg.guild.id)

    lead = f"{why}, so *{genre}*." if why else f"*{genre}*."
    embed = box(f"🎧  In {channel.name}", f"{lead}\n{describe(genre)} — it builds and changes as it goes.",
                COLOR_MUSIC, footer="!music darker · faster · drop · more bass … — !music help")
    await msg.channel.send(embed=embed)
    log_action(f"[music] {msg.author.display_name} started a set; kaia picked {genre}"
               + (f" ({why})" if why else ""))


def _why(exc: BaseException) -> str:
    """An exception for the log: a timeout's message is empty, so name it."""
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def _records_status(session) -> discord.Embed:
    st = session.stats()
    now = st["now"] or "—"
    meta = " · ".join(x for x in (f"{st['bpm']:g} bpm" if st["bpm"] else "", st["key"] or "", st["genre"] or "") if x)
    if getattr(session, "premixed", False):
        return box("🎧  records", f"**{clean(now, 200)}** · continuous mix", COLOR_MUSIC,
                   footer=f"up {st['uptime_min']} min · {st['listeners']} listening · !music off")
    e = box("🎧  records", f"**{clean(now, 200)}**" + (f"\n{meta}" if meta else ""), COLOR_MUSIC,
            footer=f"up {st['uptime_min']} min · {st['played']} played · !music skip · !music off")
    add_field(e, "Next", clean(st["next"], 200) if st["next"] else "choosing…", inline=False)
    add_field(e, "Channel", st["channel"], inline=True)
    add_field(e, "Listeners", str(st["listeners"]), inline=True)
    if st.get("listener_intent"):
        add_field(e, "Listener direction", st["listener_intent"], inline=False)
    return e


async def _list_sets(msg) -> None:
    """`!music records sets`: the finished mixes, then her saved sets, numbered as `!music records <n>` plays them."""
    from utils.audio import dj_dashboard, library, records, set_script, setlist
    mixes = library.finished_mixes()
    graph = await asyncio.to_thread(setlist.load)
    crate = await asyncio.to_thread(library.load, config.get("music.library_catalog", "") or "")
    live = {r.path: r for r in crate}
    sets = setlist.live_sets(graph, crate)
    if not sets and not mixes:
        return await msg.channel.send(embed=notice("no sets are built yet; `!music records` mixes as it goes."))
    scripts = await asyncio.to_thread(set_script.load)
    mix_beats = int(config.get("music.records_mix_beats", 64))
    key_sync = bool(config.get("music.records_key_sync", True))
    nxt = setlist.peek_rotation(len(sets)) or 0
    lines = []
    for series, run in _series(mixes):
        n = run[0][0]
        if len(run) > 1:
            gone = await asyncio.to_thread(lambda: [str(k) for k, m in run if not Path(m.path).is_file()])
            lines.append(f"**{n}–{run[-1][0]}.** {clean(series, 70)} · {len(run)} shows · `!music records {n}` through "
                         f"`{run[-1][0]}` plays one" + (f" · file missing: {', '.join(gone[:12])}" if gone else ""))
            continue
        mix = run[0][1]
        seconds = await asyncio.to_thread(records.probe_seconds, mix.path)
        lines.append(f"**{n}.** {clean(mix.name, 70)} · " + (
            f"one continuous mix · ~{round(seconds / 60)} min" if seconds else "its file is missing or unreadable"))
    for n, st in enumerate(sets, len(mixes) + 1):
        d = setlist.describe(graph, st, live, scripts=scripts, mix_beats=mix_beats, key_sync=key_sync)
        partial = " · partial" if st not in graph.get("sets", []) else ""
        bpm = f" · {d['bpm'][0]:g}–{d['bpm'][1]:g} bpm" if d.get("bpm") else ""
        opener = live[st[0]].name if st[0] in live else st[0]
        lines.append(f"**{n}.** {d['family']} · {len(st)} records · ~{d['minutes']} min{bpm}{partial}"
                     f"{'  ← next' if n - 1 - len(mixes) == nxt else ''}\n   starts with {clean(opener, 70)}")
    new = await asyncio.to_thread(dj_dashboard.new_songs)
    if new:
        lines.append(f"\n{len(new)} song{'s' if len(new) != 1 else ''} in the music folder {'are' if len(new) != 1 else 'is'} "
                     f"not in the crate yet: {clean(', '.join(new[:3]), 200)}{'…' if len(new) > 3 else ''}")
    pages = _pages(lines)
    for i, page in enumerate(pages, 1):
        await msg.channel.send(embed=box(
            "🎧  Her sets" + (f" ({i}/{len(pages)})" if len(pages) > 1 else ""), page, COLOR_MUSIC,
            footer="!music records <n> plays one · !music records plays the next" if i == len(pages) else ""))


def _series(mixes: list) -> list:
    """Finished mixes as listed: [(series, [(number, mix), …])], the numbered shows
    of one name that follow each other ("Kaia After Hours 3 - Skylines") together."""
    groups: list = []
    for n, mix in enumerate(mixes, 1):
        named = re.match(r"(.+?)\s+\d+\s+[-–—]\s+\S", mix.title)
        series = named[1] if named else ""
        if series and groups and groups[-1][0] == series:
            groups[-1][1].append((n, mix))
        else:
            groups.append((series, [(n, mix)]))
    return groups


def _pages(lines: list, limit: int = 3800) -> list:
    """The lines joined into as few texts as fit an embed, none cut in half."""
    pages: list = []
    for line in lines:
        if pages and len(pages[-1]) + len(line) + 1 <= limit:
            pages[-1] += "\n" + line
        else:
            pages.append(line)
    return pages


def _set_number(query: str) -> "int | None":
    q = query.strip().lstrip("#")
    return int(q) if q.isdigit() else None


async def _records(ctx, msg, query: str) -> None:
    """Start records; automatic global rotation is one cross-guild transaction."""
    if query.strip().lower() in ("sets", "list"):
        return await _list_sets(msg)
    if query:
        return await _records_locked(ctx, msg, query)
    from utils.audio import setlist
    async with setlist.rotation_transaction():
        return await _records_locked(ctx, msg, query)


async def _commit_records_rotation(setlist, graph, crate) -> bool:
    """Finish the durable rotation commit before a cancelled command releases its lock."""
    commit = asyncio.create_task(asyncio.to_thread(setlist.advance_rotation, graph, crate))
    try:
        return await asyncio.shield(commit)
    except asyncio.CancelledError:
        # Voice playback has already started. Do not let a second guild enter
        # the transaction and select the same slot while this disk commit is
        # still running in a worker thread.
        try:
            await asyncio.shield(commit)
        except Exception as exc:
            log_warning(f"[records] rotation commit failed during cancellation: {_why(exc)}")
        raise


async def _records_locked(ctx, msg, query: str) -> None:
    """Start a set while the caller owns the global rotation transaction."""
    from utils.audio import library, records
    channel = await _voice_channel(msg)
    if channel is None:
        return

    if loading_now(ctx):
        # The booth up now, with its load bar, rather than with the first record.
        from utils.audio import dj_dashboard
        opening = asyncio.create_task(asyncio.to_thread(dj_dashboard.open_window))
        opening.add_done_callback(lambda t: t.cancelled() or t.exception())
        channel = await _voice_channel(msg) if await wait_for_loading(ctx, msg) else None
        if channel is None:
            return
    number = _set_number(query) if query else None
    mixes = library.finished_mixes() if query else []
    master = mixes[number - 1] if number is not None and 1 <= number <= len(mixes) else None
    chosen = None
    if not master:
        crate = await asyncio.to_thread(library.load, config.get("music.library_catalog", "") or "")
        if number is None and query and not library.find(crate, query):
            master = library.find(mixes, query)         # a mix by name, where no record answers to it
        if not crate and not master:
            return await msg.channel.send(embed=notice(
                "i don't have a record library — `music.library_catalog` in kaia.yaml points at it.", error=True))
    if master:
        first, crate = master, [master]
        why = "one continuous mix"
        if not await asyncio.to_thread(Path(master.path).is_file):
            log_warning(f"[records] finished mix not found: {master.path}")
            return await msg.channel.send(embed=notice(f"the file for *{clean(master.name, 200)}* isn't there.", error=True))
    elif number is not None:
        from utils.audio import setlist
        graph = await asyncio.to_thread(setlist.load)
        sets = setlist.live_sets(graph, crate)
        if not 1 <= number - len(mixes) <= len(sets):
            return await msg.channel.send(embed=notice(
                f"the list goes up to {len(mixes) + len(sets)}: `!music records sets` shows it." if sets or mixes
                else "no sets are built yet; `!music records` mixes as it goes."))
        chosen = sets[number - len(mixes) - 1]
        first = next((r for r in crate if r.path == chosen[0]), None)
        why = f"set {number}, {len(chosen)} records that all lock together"
    elif query:
        first = library.find(crate, query)
        if not first:
            return await msg.channel.send(embed=notice(f"nothing in the crate matches *{clean(query, 80)}*."))
        why = "you asked for it"
    else:
        from datetime import datetime
        try:
            from utils.core.kaia_art_intent import mood
            feeling = mood()
        except Exception as _lost:
            swallowed(_lost)
            feeling = {}
        # The next of the pre-measured sets, in rotation: every transition in it
        # was measured to lock. Her mood's opener where no set exists yet.
        from utils.audio import setlist
        graph = await asyncio.to_thread(setlist.load)
        # Selection is a read; rotation is committed only after voice playback
        # has successfully started below. A failed join must not consume a set.
        chosen = await asyncio.to_thread(setlist.peek_next_set, graph, crate)
        by_path = {r.path: r for r in crate}
        first = by_path.get(chosen[0]) if chosen else None
        why = f"the start of a set of {len(chosen)} that all lock together" if first else "for the mood i'm in"
        first = first or library.opener(crate, feeling, datetime.now().hour)
    try:
        async with msg.channel.typing():
            await records.start_records(
                channel, crate, first, requested_by=msg.author.display_name, text_channel=msg.channel,
                mix_beats=int(config.get("music.records_mix_beats", 64)),
                alone_grace_s=float(config.get("music.alone_grace_seconds", 120)),
                set_list=chosen if chosen and first.path == chosen[0] else None, premixed=master is not None)
    except records.AlreadyStarting:
        return await msg.channel.send(embed=notice("i'm already starting a set — give it a moment."))
    except (discord.ClientException, asyncio.TimeoutError) as exc:
        log_warning(f"[records] join failed: {_why(exc)}")
        return await msg.channel.send(embed=notice("i couldn't get into that channel.", error=True))
    except Exception as exc:
        log_error(f"[records] start failed: {_why(exc)}\n{traceback.format_exc()}")
        return await msg.channel.send(embed=notice("the records wouldn't start; the log has why.", error=True))
    if master:
        return await msg.channel.send(embed=box(
            f"🎧  Records in {channel.name}", f"**{clean(first.name, 200)}** · {why}",
            COLOR_MUSIC, footer="!music status · !music off"))
    if not query and chosen and first.path == chosen[0]:
        # A set picked by number leaves the rotation where it was.
        # Disk I/O belongs off the command's event loop. Advance only once
        # start_records has installed a playing session successfully.
        await _commit_records_rotation(setlist, graph, crate)
    meta = " · ".join(x for x in (f"{first.bpm:g} bpm" if first.bpm else "", first.key or "") if x)
    await msg.channel.send(embed=box(
        f"🎧  Records in {channel.name}",
        f"starting with **{clean(first.name, 200)}**{' (' + meta + ')' if meta else ''}, {why}. "
        f"{len(crate)} in the crate; each next one is a record measured to lock with the last, "
        f"tried at every phrase it could be mixed; anything that locks nowhere is echoed out on the bar, "
        f"never laid over.",
        COLOR_MUSIC, footer="!music skip · !music status · !music off"))
    log_action(f"[records] {msg.author.display_name} started records in {channel.name}: {first.name}")
