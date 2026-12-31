"""
Voice-channel session driving the Strudel engine through a performance.

One session per guild. The session owns the engine, the capture, the voice
connection and the arrangement clock, and a background task advances the
performance so parts come and go over minutes instead of one pattern looping.
"""

from __future__ import annotations

import asyncio
import copy
import math
import time

import discord

from utils.audio import dj
from utils.audio.tracks import TrackPerformance
from utils.audio.strudel_engine import StrudelEngine, monitor_to_speakers
from utils.audio.strudel_patterns import GENRES
from utils.audio.strudel_source import StrudelAudioSource
from utils.infrastructure.logging.kaia_logger import (log_action, log_debug,
                                                      log_error, log_info,
                                                      log_warning)
from utils.infrastructure.system.gc_quiet import settle

_sessions: dict[int, "MusicSession"] = {}
WATCHDOG_PERIOD_S = 2.0
#: While the next pass waits for its bar, how often the clock is read again.
PASS_STEP_S = 0.5


def _cfg(key: str, default):
    try:
        from utils.infrastructure.system.yaml_config import config
        return config.get(f"music.{key}", default)
    except Exception:
        return default

async def _await_worker_completion(task: asyncio.Task):
    """Drain a worker task even when the calling coroutine is cancelled."""
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                return task.result()


async def _teardown_step(fn, label: str) -> bool:
    """Run one blocking teardown call to its end; True if this task was
    cancelled while it ran (the caller re-raises after the remaining steps)."""
    worker = asyncio.ensure_future(asyncio.to_thread(fn))
    cancelled = False
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    try:
        worker.result()
    except Exception as exc:
        log_debug(f"[music] {label}: {exc}")
    return cancelled


async def _acquire_monitor_lease() -> bool:
    """Acquire the speaker loopback without leaking it on startup cancellation.

    Cancelling asyncio.to_thread() does not stop its underlying thread. Keep
    the worker shielded, and if the caller is cancelled, wait for its result
    and release any lease it acquired before propagating cancellation.
    """
    worker = asyncio.create_task(asyncio.to_thread(monitor_to_speakers, True))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        try:
            acquired = await _await_worker_completion(worker)
            if acquired:
                release = asyncio.create_task(asyncio.to_thread(monitor_to_speakers, False))
                await _await_worker_completion(release)
        except Exception as exc:
            log_warning(f"[music] speaker monitor cleanup after startup cancellation failed: {exc}")
        raise


class MusicSession:
    def __init__(self, vc: discord.VoiceClient, engine: StrudelEngine,
                 source: StrudelAudioSource, perf: TrackPerformance,
                 genre: str, requested_by: str, text_channel=None,
                 monitor_on_speakers: bool = False):
        self.vc = vc
        self.engine = engine
        self.source = source
        self.perf = perf
        self.genre = genre
        self.requested_by = requested_by
        self.text_channel = text_channel
        self.started_at = time.time()
        self._closing = False
        self._stopped = asyncio.Event()
        self._edit_lock = asyncio.Lock()
        self.failure: str | None = None
        self._monitor_on_speakers = bool(monitor_on_speakers)
        self._alone_since: float | None = None
        self._restore: tuple[float, list[str]] | None = None
        self.listeners_seen: set[str] = set()
        self.requests = 0
        self._task = asyncio.create_task(self._run())

    @property
    def guild_id(self) -> int:
        return self.vc.guild.id

    @property
    def channel_name(self) -> str:
        return getattr(self.vc.channel, "name", "unknown")

    def _humans(self) -> int:
        humans = [m for m in (getattr(self.vc.channel, "members", []) or []) if not m.bot]
        self.listeners_seen.update(getattr(m, "display_name", str(m)) for m in humans)
        return len(humans)

    async def _push(self, candidate: TrackPerformance) -> bool:
        """Publish only a program Strudel actually accepted."""
        if self._closing or not await asyncio.to_thread(self.engine.play, candidate):
            return False
        self.perf = candidate
        return True

    async def _label(self, text: str) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.engine.set_label, self.genre, text)

    async def request(self, text: str, who: str = "") -> "dj.RequestResult":
        """A listener's request, applied to the running set."""
        async with self._edit_lock:
            if self._closing:
                return dj.RequestResult(True, "the set has ended.")
            if await self._held_for_human():
                return dj.RequestResult(True, "someone's editing the set. i'll leave it with them.")
            candidate = copy.deepcopy(self.perf)
            result = dj.apply_request(text, candidate, GENRES[self.genre]["cpm"])
            if result.changed:
                if not await self._push(candidate):
                    log_warning("[music] Strudel rejected a listener's request.")
                    return dj.RequestResult(True, "that didn't take — the engine refused it.")
                self.requests += 1
                await self._label(result.reply)
                log_action(f"[music] request from {who or 'someone'} → {result.reply}")
            # Even "no drums" while a drop is in progress is a permanent
            # mute. Never let that drop's timer undo the newer instruction.
            if self._restore and result.override_lanes:
                deadline, lanes = self._restore
                remaining = [n for n in lanes if n not in result.override_lanes]
                self._restore = (deadline, remaining) if remaining else None
            if result.restore_after_s:
                # "drop → add kick → drop" restarts the break. The other
                # drums from the first break still need to come back too.
                waiting = self._restore[1] if self._restore else []
                lanes = list(dict.fromkeys(waiting + result.restore_lanes))
                self._restore = (time.monotonic() + result.restore_after_s, lanes)
            return result

    async def _restore_drop(self) -> None:
        async with self._edit_lock:
            if not self._restore or time.monotonic() < self._restore[0] or await self._held_for_human():
                return
            candidate = copy.deepcopy(self.perf)
            for name in self._restore[1]:
                if name in candidate.lanes:
                    candidate.lanes[name].live = True
            if await self._push(candidate):
                self._restore = None
                await self._label("and the beat's back")
                log_info("[music] drop over; drums back in.")

    async def _run(self) -> None:
        """Advance the arrangement and keep the connection healthy."""
        try:
            while not self._closing:
                await asyncio.sleep(WATCHDOG_PERIOD_S)
                if self._closing:
                    return

                if not self.vc.is_connected():
                    log_warning(f"[music] voice dropped in {self.channel_name}.")
                    await self.stop()
                    return

                # The operator can close the player window at any time, and with
                # show_window on that is a normal thing to do. Treat it as "end
                # the set", not as a pattern failure — otherwise the session
                # stays up streaming silence and logs an error every tick.
                if not await asyncio.to_thread(self.engine.alive):
                    if self.text_channel:
                        try:
                            await self.text_channel.send(
                                "the player window was closed, so i stopped the set.")
                        except Exception:
                            pass
                    await self.stop()
                    return

                # Move the performance on. Strudel hot-swaps at the next cycle
                # boundary, measured gapless: a continuous pad across two live
                # re-evaluations never fell below 0.20 peak.
                # Hold off while somebody is typing in the editor. Applying
                # over a half-finished human edit is worse than being a beat
                # late with the next move.
                if self._restore:
                    await self._restore_drop()

                if self.source.failure:
                    raise RuntimeError(self.source.failure)
                await self._follow_the_form()

                if not self.vc.is_playing() and not self.vc.is_paused():
                    log_warning("[music] playback stopped; restarting source.")
                    try:
                        self.vc.play(self.source, signal_type="music")
                    except Exception as exc:
                        log_error(f"[music] restart failed: {exc}")
                        await self.stop()
                        return

                grace = float(_cfg("alone_grace_seconds", 120))
                if self._humans() == 0:
                    if self._alone_since is None:
                        self._alone_since = time.time()
                        log_info(f"[music] alone in {self.channel_name}; leaving in "
                                 f"{grace:.0f}s.")
                    elif time.time() - self._alone_since > grace:
                        log_action(f"[music] left {self.channel_name} — nobody listening.")
                        await self.stop()
                        return
                elif self._alone_since is not None:
                    self._alone_since = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.failure = str(exc)
            log_error(f"[music] session loop failed: {exc}")
            # A watchdog failure must not leave the guild registered as active
            # while its source streams silence (or keeps playing stale audio).
            # stop() knows not to cancel this same task while cleanup is running.
            try:
                await self.stop()
            except Exception as cleanup_exc:
                log_error(f"[music] cleanup after watchdog failure failed: {cleanup_exc}")

    async def _cycle(self) -> float | None:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.engine.cycle)

    async def _follow_the_form(self) -> None:
        """Track the bar Strudel is on; label sections; line up the next pass.

        Strudel plays the arrangement itself, so nothing here moves the music
        on — it reads where the music is. The one push it makes is the next
        pass, sent during the last half-bar so it takes effect on the downbeat.
        """
        cycle = await self._cycle()
        if cycle is None:
            return
        info = self.perf.update(cycle)
        if info["section"] != getattr(self, "_section", None):
            self._section = info["section"]
            d = self.perf.describe()
            log_info(f"[music] {self.genre}: {d['section']}  [{'+'.join(d['lanes']) or 'silent'}]")
            await self._label(d["section"])

        cps = (dj.bpm_of(self.perf.cpm) or 120) / 4 / 60
        until = self.perf.cycles_to_next_pass(cycle) / cps
        if (until < WATCHDOG_PERIOD_S + 2 and not getattr(self, "_pass_task", None)
                and getattr(self, "_scheduled_pass", None) != info["pass"]):
            self._scheduled_pass = info["pass"]
            self._pass_task = asyncio.create_task(self._next_pass_at(until - 0.5 / cps, info["pass"]))

    async def _left_of(self, playing: int) -> float | None:
        """Cycles until pass `playing` ends; None when it is over, or the clock can't be read."""
        cycle = await self._cycle()
        if cycle is None or self._closing:
            return None
        if self.perf.position(cycle)[0] != playing:
            log_info(f"[music] {self.genre}: the pass ended before the next one was sent; it plays once more")
            return None
        return self.perf.cycles_to_next_pass(cycle)

    async def _next_pass_at(self, delay: float, playing: int | None = None) -> None:
        """Send the pass after `playing` in the last half-bar before it is due.
        A listener's request can change the tempo while this waits, so it waits
        in short steps and reads where the music is after each: a boundary
        already crossed is left for the next one."""
        try:
            while True:
                await asyncio.sleep(max(0.0, delay if playing is None else min(delay, PASS_STEP_S)))
                if self._closing:
                    return
                if playing is not None:
                    left = await self._left_of(playing)
                    if left is None:
                        return
                    if left > 0.75:
                        delay = (left - 0.5) * 240 / (dj.bpm_of(self.perf.cpm) or 120)
                        continue
                if await self._held_for_human():
                    return
                # The editor query is off-thread and can outlive stop(). Recheck
                # lifecycle ownership before mutating the performance or browser.
                if self._closing:
                    return
                async with self._edit_lock:
                    if self._closing:
                        return
                    if playing is not None and await self._left_of(playing) is None:
                        return
                    candidate = copy.deepcopy(self.perf)
                    candidate.next_pass()
                    accepted = await self._push(candidate)
                    break
            if accepted:
                log_info(f"[music] {self.genre}: pass {self.perf.passes + 2}, now in {self.perf.key}")
            else:
                log_warning("[music] the next pass was rejected; holding the current one.")
        except Exception as exc:
            log_warning(f"[music] could not apply the next pass: {exc}")
        finally:
            if getattr(self, "_pass_task", None) is asyncio.current_task():
                self._pass_task = None

    async def _held_for_human(self) -> bool:
        """Pause while the editor has unapplied changes without blocking the loop."""
        try:
            edited = await asyncio.to_thread(self.engine.human_edited)
        except Exception:
            return False
        if not edited:
            self._held_since = None
            return False
        now = time.monotonic()
        if getattr(self, "_held_since", None) is None:
            self._held_since = now
        if now - self._held_since >= float(_cfg("human_edit_grace_seconds", 180)):
            log_info("[music] resuming the script; the editor has been left dirty.")
            self._held_since = None
            return False
        return True

    async def set_genre(self, genre: str) -> bool:
        """Switch the set to `genre`. False while someone is editing it: a switch
        would put its own program over what they have not applied yet."""
        async with self._edit_lock:
            cycle = await self._cycle()
            if cycle is None:
                raise RuntimeError("could not read the Strudel clock")
            if await self._held_for_human():           # asked last, so nothing is typed in between
                return False
            candidate = build_for_mood(genre, anchor=math.ceil(cycle))
            if not await self._push(candidate):
                raise RuntimeError(f"Strudel rejected the switch to {genre}")
            if getattr(self, "_pass_task", None):
                self._pass_task.cancel()
            self._scheduled_pass = None
            self.genre = genre
            self._restore = None
            self._section = None
            log_action(f"[music] switched to {genre}.")
            return True

    async def wait_closed(self) -> None:
        await self._stopped.wait()

    async def stop(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            await self._shutdown()
        finally:
            if hasattr(self, "_stopped"):
                self._stopped.set()

    async def _shutdown(self) -> None:
        if _sessions.get(self.guild_id) is self:
            _sessions.pop(self.guild_id)

        # Stop session-owned coroutines before retiring the engine they use.
        # A scheduled pass can be waiting on an off-thread editor query.
        current = asyncio.current_task()
        for attr in ("_pass_task", "_task"):
            task = getattr(self, attr, None)
            if isinstance(task, asyncio.Task) and task is not current and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        # Playwright, FFmpeg and capture-thread teardown can wait; never run it
        # synchronously on Discord's event loop. Each step is run to its end
        # even when shutdown cancels this: a cancelled to_thread() leaves its
        # worker running, and returning then skipped the capture child's reap
        # and the browser's close. The cancellation is passed on afterwards.
        cancelled = await _teardown_step(self.engine.stop, "stop pattern")
        try:
            if self.vc.is_playing():
                self.vc.stop()
        except Exception as exc:
            log_debug(f"[music] stop playback: {exc}")
        cancelled |= await _teardown_step(self.source.cleanup, "cleanup source")
        cancelled |= await _teardown_step(self.engine.close, "close engine")
        if cancelled:
            if self._monitor_on_speakers:
                self._monitor_on_speakers = False
                await _teardown_step(lambda: monitor_to_speakers(False), "speaker monitor release")
            raise asyncio.CancelledError

        if self._monitor_on_speakers:
            self._monitor_on_speakers = False
            try:
                await asyncio.shield(asyncio.to_thread(monitor_to_speakers, False))
            except Exception as exc:
                log_debug(f"[music] speaker monitor release: {exc}")
        try:
            await self.vc.disconnect(force=True)
        except Exception as exc:
            log_debug(f"[music] disconnect: {exc}")
        minutes = (time.time() - self.started_at) / 60
        log_action(f"[music] session ended after {minutes:.1f} min.")
        await self._remember(minutes)

    async def _remember(self, minutes: float) -> None:
        """So she knows she played, for whom, and for how long."""
        if minutes < 1:
            return
        try:
            from utils.core.kaia_expression import remember_async
            who = sorted(self.listeners_seen - {self.requested_by})
            crowd = ", ".join([self.requested_by] + who[:5]) if self.requested_by else ", ".join(who[:6])
            took = f" and took {self.requests} request{'s' if self.requests != 1 else ''}" if self.requests else ""
            await remember_async(
                "music",
                f"[i played a {self.genre} set in {self.channel_name} for {minutes:.0f} minutes"
                f"{' — ' + crowd + ' listened' if crowd else ''}{took}.]",
                channel_id=getattr(self.text_channel, "id", None),
                title=f"a {self.genre} set",
                detail={"genre": self.genre, "minutes": round(minutes, 1),
                        "listeners": sorted(self.listeners_seen), "requests": self.requests},
            )
        except Exception as exc:
            log_debug(f"[music] set not remembered: {exc}")

    def stats(self) -> dict:
        return {
            "channel": self.channel_name, "genre": self.genre,
            "requested_by": self.requested_by,
            "uptime_min": round((time.time() - self.started_at) / 60.0, 1),
            "listeners": self._humans(),
            **self.perf.describe(), **self.source.stats(),
        }


def build_for_mood(genre: str, anchor: int = 0) -> TrackPerformance:
    """The genre's track, played at the tempo her mood sets."""
    from utils.core.kaia_art_intent import mood
    perf = TrackPerformance(GENRES[genre]["track"], anchor=anchor)
    perf.cpm = dj.tempo_for_mood(perf.cpm, mood())
    return perf


def get_session(guild_id: int) -> MusicSession | None:
    return _sessions.get(guild_id)


def active_sessions() -> list[MusicSession]:
    return list(_sessions.values())


async def start_session(channel, *, genre: str, requested_by: str,
                        text_channel=None) -> MusicSession:
    guild_id = channel.guild.id
    if (existing := _sessions.get(guild_id)):
        await existing.stop()
    try:
        from utils.audio.records import get_records
        if (crate := get_records(guild_id)):
            await crate.stop(disconnect=False)
    except Exception as e:
        log_debug(f"[music] records not stopped: {e}")

    if not discord.opus.is_loaded():
        try:
            discord.opus._load_default()
        except Exception as exc:
            raise RuntimeError("libopus is not loaded") from exc

    loop = asyncio.get_running_loop()
    engine = StrudelEngine(show_window=bool(_cfg("show_window", False)))
    source = None
    vc = None
    connected_here = False
    played_here = False
    monitor_acquired = False
    session = None
    try:
        # Startup owns all resources from this point until the session is
        # published. If any intermediate step fails, release only what was
        # acquired here; a previously shared voice connection stays connected.
        await loop.run_in_executor(None, engine.start)
        from utils.audio.strudel_patterns import warmup_program
        await loop.run_in_executor(None, engine.warm_up, warmup_program())
        if _cfg("monitor_on_speakers", False):
            monitor_acquired = await _acquire_monitor_lease()
            if not monitor_acquired:
                log_warning("[music] local speaker monitor could not be enabled")

        perf = build_for_mood(genre)
        if not await asyncio.to_thread(engine.play, perf):
            raise RuntimeError(f"Strudel rejected the opening {genre} program")
        # Let the first section come up before Discord starts pulling frames.
        await asyncio.sleep(float(_cfg("prime_seconds", 6.0)))

        # Radio (a live receiver, the scanner's listen-along, a clip) gives way
        # to music: one voice connection per guild, and a second play() raises.
        try:
            from utils.radio import live
        except ImportError:
            live = None                   # no radio in this install (KaiaStrudel): nothing to stop
        try:
            if live is not None:
                await live.free_voice(channel.guild)
        except Exception as e:
            log_error(f"[music] could not stop the radio: {e}")

        vc = channel.guild.voice_client
        if vc and vc.is_connected():
            await vc.move_to(channel)
        else:
            vc = await channel.connect(timeout=30.0, reconnect=True)
            connected_here = True

        worker = asyncio.create_task(asyncio.to_thread(StrudelAudioSource, engine))
        try:
            source = await asyncio.shield(worker)
        except asyncio.CancelledError:
            source = await _await_worker_completion(worker)
            raise
        if getattr(source, "failure", None):
            raise RuntimeError(source.failure)
        settle("a live set")
        vc.play(source, after=lambda e: log_error(f"[music] playback error: {e}") if e else None,
                signal_type="music")          # see records.OPUS_SIGNAL
        played_here = True

        session = MusicSession(vc, engine, source, perf, genre, requested_by, text_channel,
                                monitor_on_speakers=monitor_acquired)
        monitor_acquired = False      # the session now owns this lease
        _sessions[guild_id] = session
        log_action(f"[music] '{genre}' started in {channel.name} for {requested_by}.")
        return session
    except BaseException:
        # A constructor or network operation can fail after Chromium, the local
        # HTTP server, FFmpeg capture, or Discord voice has already been started.
        # Tear these down before propagating the original startup exception.
        if session is not None:
            _sessions.pop(guild_id, None)
            try:
                await session.stop()
            except BaseException as cleanup_exc:
                log_warning(f"[music] startup cleanup of session failed: {cleanup_exc}")
        else:
            # Only playback this call started: if free_voice() failed, a
            # reused connection may still be playing the radio.
            if played_here and vc is not None:
                try:
                    if vc.is_playing():
                        vc.stop()
                except BaseException as cleanup_exc:
                    log_debug(f"[music] startup playback cleanup failed: {cleanup_exc}")
            if source is not None:
                try:
                    await asyncio.to_thread(source.cleanup)
                except BaseException as cleanup_exc:
                    log_warning(f"[music] startup source cleanup failed: {cleanup_exc}")
            try:
                await loop.run_in_executor(None, engine.close)
            except BaseException as cleanup_exc:
                log_warning(f"[music] startup engine cleanup failed: {cleanup_exc}")
            if connected_here and vc is not None:
                try:
                    if vc.is_connected():
                        await vc.disconnect(force=True)
                except BaseException as cleanup_exc:
                    log_warning(f"[music] startup voice disconnect failed: {cleanup_exc}")
            if monitor_acquired:
                try:
                    await asyncio.to_thread(monitor_to_speakers, False)
                except BaseException as cleanup_exc:
                    log_warning(f"[music] startup speaker monitor release failed: {cleanup_exc}")
        raise


async def stop_all() -> None:
    for s in list(_sessions.values()):
        try:
            await s.stop()
        except Exception as exc:
            log_debug(f"[music] stop_all: {exc}")
