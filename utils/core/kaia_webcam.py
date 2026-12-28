"""Kaia's webcam: a picture of the room, looked at through her own pipeline.

Two ways in, one path:

* ``!look [question]`` (owner only): she takes a picture, looks at it and
  answers whoever asked.
* a glance of her own, now and then (``glance_tick``): an unprompted post,
  source ``glance``, held by ``unprompted.gate`` like every other.

Either way one frame comes off the camera through ffmpeg (``capture``) and
goes to the model inline on the message, the way an attached picture does
(``MockMessage.camera_frames`` → the vision step in ``message_processor``),
with a note beside it saying where the picture came from (``note``).

A glance costs no model call when there is nothing to see: a frame too dark
to make anything out, or one that has barely changed since she last looked,
is dropped in Python (``measure``, ``difference``).

She sees the picture; a server channel gets only her words, unless
``webcam.photo_in_channels`` is on (``shows_photo``). A ``!look`` in a DM comes
with the photo, since only the person asking sees it there. A frame is never
written to disk, and a glance is never cross-posted: a picture of somebody's
home is not for a public feed.
"""
from __future__ import annotations

import asyncio
import glob
import io
import os
import random
import signal
import subprocess
import time
from typing import Any, Optional

from utils.infrastructure.logging.kaia_logger import log_debug, log_info, log_success, log_warning
from utils.infrastructure.logging.swallowed import swallowed

#: The longest a capture may take before its ffmpeg is ended.
CAPTURE_TIMEOUT_S = 15.0
#: More than any real frame; a runaway pipe is cut off here.
MAX_FRAME_BYTES = 10 * 1024 * 1024
#: The thumbnail a glance is compared on. Small enough that sensor noise
#: averages out (a still room measures under 1 grey level between frames).
THUMB = (32, 18)
#: The post's photo, as Discord names it.
PHOTO_NAME = "look.jpg"
#: Embed colour for her photos.
COLOR_CAMERA = 0x4A90A4

DEFAULTS = {
    "enabled": False,
    "device": "",
    "input_format": "mjpeg",
    "width": 1280,
    "height": 720,
    "warmup_frames": 30,
    "place": "the room",
    "channel": "kaia-opolis",
    "glance_every_minutes": 180,
    "photo_in_channels": False,
    "min_brightness": 25,
    "min_change": 3.0,
}


class CameraError(RuntimeError):
    """The camera could not give a picture; the message says why."""


def setting(key: str):
    try:
        from utils.infrastructure.system.yaml_config import config
        value = config.get(f"webcam.{key}", DEFAULTS[key])
    except Exception:
        value = DEFAULTS[key]
    return DEFAULTS[key] if value is None else value


def enabled() -> bool:
    return setting("enabled") is True


def find_device(configured: str = "") -> str:
    """The camera to open: the configured one, else the first camera by id
    (stable across replugs), else /dev/video0. '' when there is none."""
    if configured:
        return configured if os.path.exists(configured) else ""
    for path in sorted(glob.glob("/dev/v4l/by-id/*-video-index0")):
        return path
    return "/dev/video0" if os.path.exists("/dev/video0") else ""


def capture_command(device: str, width: int, height: int, warmup: int,
                    input_format: str = "mjpeg") -> list:
    """ffmpeg taking one JPEG frame to stdout, after `warmup` frames so the
    camera's auto exposure has settled (the first frames come out dark)."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "v4l2"]
    if input_format:
        cmd += ["-input_format", input_format]
    cmd += ["-video_size", f"{int(width)}x{int(height)}", "-i", device,
            "-vf", f"select=gte(n\\,{max(0, int(warmup))})", "-frames:v", "1",
            "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "pipe:1"]
    return cmd


def _end_group(proc, grace: float = 2.0) -> None:
    """Terminate the child's process group, escalate to SIGKILL, reap it. Blocking."""
    try:
        if grace:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=grace)
                return
            except subprocess.TimeoutExpired:
                pass
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def run_capture(cmd: list, timeout: float = CAPTURE_TIMEOUT_S) -> bytes:
    """Run one capture child to completion. Blocking; bounded by `timeout`.

    The child has a session of its own, so a timeout ends it and anything it
    started, and it is reaped before this returns or raises."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    except FileNotFoundError as e:
        raise CameraError(f"{cmd[0]} is not installed") from e
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _end_group(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise CameraError(f"the camera gave no picture in {timeout:.0f} s")
    except BaseException:
        _end_group(proc, grace=0)
        raise
    if proc.returncode != 0 or not out:
        why = (err or b"").decode("utf-8", "replace").strip().splitlines()
        raise CameraError(why[-1][:200] if why else f"ffmpeg exited {proc.returncode}")
    if len(out) > MAX_FRAME_BYTES:
        raise CameraError(f"the frame was {len(out) // 1024} KB, over the limit")
    if not out.startswith(b"\xff\xd8"):
        raise CameraError("the camera's output was not a JPEG")
    return out


_lock = asyncio.Lock()


async def capture() -> bytes:
    """One JPEG frame from the webcam. Raises CameraError.

    One capture at a time (the device opens once). The capture runs in a
    worker thread; if this task is cancelled, the thread's child is still
    bounded by its timeout and is waited for before the cancellation goes on."""
    device = find_device(str(setting("device") or ""))
    if not device:
        raise CameraError("no camera is plugged in")
    cmd = capture_command(device, int(setting("width")), int(setting("height")),
                          int(setting("warmup_frames")), str(setting("input_format") or ""))
    async with _lock:
        started = time.perf_counter()
        job = asyncio.ensure_future(asyncio.to_thread(run_capture, cmd))
        try:
            frame = await asyncio.shield(job)
        except asyncio.CancelledError:
            try:
                await asyncio.wait_for(job, timeout=CAPTURE_TIMEOUT_S + 20)
            except BaseException:
                pass
            raise
    log_debug(f"[webcam] captured {len(frame) // 1024} KB from {device} "
              f"in {time.perf_counter() - started:.1f}s")
    return frame


# ── Whether there is anything to see ────────────────────────────────────────

def measure(jpeg: bytes) -> tuple:
    """(mean brightness 0–255, a small grey thumbnail). Blocking, a few ms."""
    from PIL import Image, ImageStat
    with Image.open(io.BytesIO(jpeg)) as im:
        im.draft("L", (THUMB[0] * 4, THUMB[1] * 4))
        grey = im.convert("L").resize(THUMB)
    return float(ImageStat.Stat(grey).mean[0]), grey.tobytes()


def difference(a: bytes, b: bytes) -> float:
    """Mean absolute difference of two thumbnails, in grey levels; 255 when
    there is nothing to compare with."""
    if not a or not b or len(a) != len(b):
        return 255.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


# ── What she is told ────────────────────────────────────────────────────────

def note() -> str:
    """The note beside the message that carries a camera frame."""
    place = str(setting("place") or DEFAULTS["place"]).strip()
    return (f"[CAMERA: the picture is one you just took through the webcam in {place}: "
            "a live view of a real room, as it is now. Say only what you can actually make out "
            "in it; where you are unsure what something is, say so in your own words, and never "
            "invent detail you cannot see. You cannot tell who a person in it is from a picture, "
            "so do not name anyone in it. An animal in it is a living animal, not Pixel.]")


async def look(ctx, frame: bytes, content: str, *, author_name: str, author_id,
               platform: str) -> str:
    """Her words about `frame`, through the whole pipeline; '' if none."""
    from utils.infrastructure.system.external_mention import process_external_mention
    from utils.social.draft_checks import is_generation_failure
    text = (await process_external_mention(
        ctx=ctx, content=content, author_name=author_name, author_id=author_id,
        platform=platform, no_persist=True, camera_frames=[frame]) or "").strip()
    if not text or is_generation_failure(text):
        if text:
            log_warning("[webcam] the reply was a generation failure; not posted")
        return ""
    return text


def shows_photo(channel) -> bool:
    """Whether the photo goes out with her words in `channel`: in a DM, where
    only the person she is talking to sees it; in a server channel only when
    webcam.photo_in_channels is on."""
    import discord
    return isinstance(channel, discord.DMChannel) or setting("photo_in_channels") is True


def embed_for(text: str, title: str, with_photo: bool):
    """Her words in the house box, the photo under them."""
    from utils.commands.embed_style import box, clean_block
    embed = box(title, clean_block(text), COLOR_CAMERA)
    if with_photo:
        embed.set_image(url=f"attachment://{PHOTO_NAME}")
    return embed


def remember_look() -> None:
    """Looking is something she did: it goes in her day."""
    try:
        from utils.core import kaia_day
        kaia_day.record("look", "looked around the room through the webcam")
    except Exception as e:
        swallowed(e)


# ── The glance ──────────────────────────────────────────────────────────────

GLANCE_PLATFORM = "glance"

#: When to try next, the last glance's thumbnail, and what the last few said.
_glance: dict[str, Any] = {"next": 0.0, "thumb": b"", "said": []}


def _schedule(now: float, first: bool = False) -> None:
    every = max(10.0, float(setting("glance_every_minutes") or 0)) * 60.0
    spread = random.uniform(0.25, 1.0) if first else random.uniform(0.5, 1.5)
    _glance["next"] = now + every * spread


def _glance_content(photo: bool) -> str:
    place = str(setting("place") or DEFAULTS["place"]).strip()
    seen = ("The picture goes up under your post." if photo else
            "Nobody in the channel sees the picture, only what you write.")
    return (f"[Nobody asked you anything. You just glanced through the webcam in {place}, and "
            "the picture is attached. Write a short post for the channel, in your own voice, "
            f"about what is going on in it. {seen}]")


def _channel(ctx):
    import discord
    bot = getattr(ctx, "bot", None)
    if bot is None:
        return None
    return discord.utils.get(bot.get_all_channels(), name=str(setting("channel") or "kaia-opolis"))


async def glance_tick(ctx, now: Optional[float] = None) -> str:
    """One chance to glance. Returns what was posted, or '' (and logs why not)."""
    now = time.time() if now is None else now
    if not enabled():
        return ""
    if not _glance["next"]:
        _schedule(now, first=True)
        return ""
    if now < _glance["next"]:
        return ""
    bot_state = getattr(ctx, "bot_state", None)
    if bot_state is None or not getattr(bot_state, "boot_complete", False):
        return ""
    if getattr(bot_state, "is_generating", False):
        return ""                                # try again next tick
    from utils.audio import voice_busy
    if voice_busy.playing():
        return ""                                # it can wait for the music
    from utils.core import unprompted
    ok, why = unprompted.gate(bot_state, "glance", waiting_ok=True)
    if not ok:
        log_debug(f"[webcam] glance held: {why}")
        _schedule(now)
        return ""
    channel = _channel(ctx)
    if channel is None:
        log_warning(f"[webcam] no channel named #{setting('channel')}; no glance")
        _schedule(now)
        return ""

    _schedule(now)
    try:
        frame = await capture()
    except CameraError as e:
        log_warning(f"[webcam] glance skipped: {e}")
        return ""
    brightness, thumb = await asyncio.to_thread(measure, frame)
    if brightness < float(setting("min_brightness")):
        log_info(f"[webcam] glance: too dark to see anything (brightness {brightness:.0f}); not posted")
        return ""
    change = difference(_glance["thumb"], thumb)
    if change < float(setting("min_change")):
        log_info(f"[webcam] glance: the room looks as it did last time (change {change:.1f}); not posted")
        return ""
    _glance["thumb"] = thumb

    # A post that opens like her recent ones is drafted again, once.
    from utils.social.social_response_generator import repeats_opening
    photo = shows_photo(channel)
    for attempt in (1, 2):
        text = await look(ctx, frame, _glance_content(photo), author_name="Kaia", author_id=0,
                          platform=GLANCE_PLATFORM)
        if not text:
            log_info("[webcam] glance: nothing came of it; not posted")
            return ""
        worn = repeats_opening(text, _glance["said"])
        if not worn:
            break
        if attempt == 2:
            log_info(f"[webcam] glance: the redraft still {worn}; not posted")
            return ""
        log_info(f"[webcam] glance {worn}; drafting it again")
    title = unprompted.label_text("glance") or "📷 Glance"
    spoken = await unprompted.speak(
        ctx, channel, "glance", text, embed=embed_for(text, title, photo),
        image=(PHOTO_NAME, frame) if photo else None,
        # Never to a public feed, whatever unprompted.bluesky says.
        cross_post=False, on_sent=lambda: _glance.update(said=(_glance["said"] + [text])[-5:]))
    if not (spoken.posted or spoken.queued):
        log_info(f"[webcam] glance not posted: {spoken.reason}")
        return ""
    remember_look()
    log_success(f"[webcam] glance {'posted' if spoken.posted else 'queued'} "
                f"(brightness {brightness:.0f}, change {change:.1f})")
    return text
