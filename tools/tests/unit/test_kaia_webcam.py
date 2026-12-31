"""The webcam: one frame, shown to her inline; a server channel gets her words, not the photo.

`!look` (owner only) and a glance of her own share one path; the glance must
cost nothing when there is nothing to see and never reach a public feed.
"""
import asyncio
import io
import os
import sys
import time
import types

import discord
import pytest
from PIL import Image

from tools.tests.her_model import her_model
from utils.core import kaia_webcam as cam


def _jpeg(shade=128, size=(320, 180), box=None):
    im = Image.new("RGB", size, (shade, shade, shade))
    if box:
        im.paste((255, 255, 255), box)
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def settings(monkeypatch):
    values = dict(cam.DEFAULTS, enabled=True)
    monkeypatch.setattr(cam, "setting", lambda key: values[key])
    cam._glance.update(next=0.0, thumb=b"", said=[])
    yield values
    cam._glance.update(next=0.0, thumb=b"", said=[])


# ── capture ─────────────────────────────────────────────────────────────────

def test_the_capture_skips_the_dark_first_frames():
    cmd = cam.capture_command("/dev/video0", 1280, 720, 30)
    assert cmd[cmd.index("-input_format") + 1] == "mjpeg"
    assert cmd[cmd.index("-video_size") + 1] == "1280x720"
    assert cmd[cmd.index("-vf") + 1] == "select=gte(n\\,30)"
    assert cmd[-1] == "pipe:1" and "-frames:v" in cmd
    assert "-input_format" not in cam.capture_command("/dev/video0", 640, 480, 0, input_format="")


def _py(code):
    return [sys.executable, "-c", code]


def test_a_frame_comes_back_as_jpeg_bytes():
    out = cam.run_capture(_py("import sys; sys.stdout.buffer.write(b'\\xff\\xd8frame')"), timeout=10)
    assert out == b"\xff\xd8frame"


@pytest.mark.parametrize("code, why", [
    ("import sys; sys.stderr.write('/dev/video0: Device or resource busy\\n'); sys.exit(1)", "busy"),
    ("import sys; sys.stdout.buffer.write(b'not a picture')", "not a JPEG"),
    ("pass", "exited 0"),
])
def test_a_failed_capture_says_why(code, why):
    with pytest.raises(cam.CameraError, match=why):
        cam.run_capture(_py(code), timeout=10)


def test_a_missing_ffmpeg_is_a_camera_error():
    with pytest.raises(cam.CameraError, match="not installed"):
        cam.run_capture(["/nonexistent/ffmpeg-for-test"], timeout=5)


def test_a_capture_that_hangs_is_ended_with_everything_it_started(tmp_path):
    """The child gets its own session, so its own children go with it."""
    pidfile = tmp_path / "grandchild.pid"
    code = ("import subprocess, sys, time; "
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            f"open({str(pidfile)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    started = time.monotonic()
    with pytest.raises(cam.CameraError, match="no picture"):
        cam.run_capture(_py(code), timeout=1.5)
    assert time.monotonic() - started < 15
    grandchild = int(pidfile.read_text())
    for _ in range(50):
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the capture's own child outlived it")


def test_no_camera_is_said_before_anything_runs(monkeypatch, settings):
    monkeypatch.setattr(cam, "find_device", lambda configured: "")
    with pytest.raises(cam.CameraError, match="no camera"):
        asyncio.run(cam.capture())


# ── whether there is anything to see ────────────────────────────────────────

def test_a_dark_room_measures_dark_and_a_lit_one_does_not():
    assert cam.measure(_jpeg(5))[0] < cam.DEFAULTS["min_brightness"] < cam.measure(_jpeg(120))[0]


def test_a_still_room_has_not_changed_and_someone_walking_in_has():
    _, still = cam.measure(_jpeg(120))
    _, again = cam.measure(_jpeg(120))
    _, entered = cam.measure(_jpeg(120, box=(100, 40, 200, 180)))
    assert cam.difference(still, again) < cam.DEFAULTS["min_change"]
    assert cam.difference(still, entered) > cam.DEFAULTS["min_change"]
    assert cam.difference(b"", still) == 255.0           # nothing to compare with: it has changed


# ── what she is told ────────────────────────────────────────────────────────

def test_the_note_says_where_the_picture_came_from(settings):
    settings["place"] = "the den"
    note = cam.note()
    assert "webcam in the den" in note and "do not name anyone" in note and "not Pixel" in note


class _Stop(BaseException):
    pass


def test_a_camera_frame_reaches_the_model_on_the_message_with_its_note():
    """The frame is shown to her inline, as an attached picture is: nothing fetched."""
    from utils.core.message_processor import MessageProcessor
    p = MessageProcessor.__new__(MessageProcessor)
    p.ollama_client, p.config = her_model()
    p.bot_state = types.SimpleNamespace(channel_memory={}, replies_being_written=0)
    p.context_optimizer = types.SimpleNamespace(optimize_context=lambda **k: {})
    p._construct_messages = lambda ctx, opt: [{"role": "system", "content": "persona"},
                                              {"role": "user", "content": "Ekco: what's here?"}]
    seen = {}

    async def call(ctx, messages):
        seen["messages"] = messages
        raise _Stop

    p._call_ollama_with_retries = call

    async def no_fetch(*a, **k):
        raise AssertionError("a camera frame is never fetched")
    p._fetch_image_as_base64 = no_fetch
    msg = types.SimpleNamespace(attachments=[], embeds=[], reference=None, content="what's here?",
                                channel=types.SimpleNamespace(), platform="look",
                                camera_frames=[_jpeg(120, size=(1280, 720))])
    ctx = types.SimpleNamespace(message=msg, own_words="what's here?", channel_id=1, category="GENERAL",
                                system_prompt="", context_nodes=[], raw_nodes=[], intent=None,
                                sanitized_content="what's here?", author_id=1, author_name="Ekco",
                                replies_to_her=False, pointed_at=None, parent_context=None)
    with pytest.raises(_Stop):
        asyncio.run(p._generate_response_stage(ctx))
    user = seen["messages"][-1]
    assert len(user["images"]) == 1
    shown = Image.open(io.BytesIO(__import__("base64").b64decode(user["images"][0])))
    assert shown.size == (1195, 672)
    assert "[CAMERA:" in user["content"]
    assert "[CAMERA:" not in seen["messages"][0]["content"]


def test_the_frame_rides_on_the_message_the_pipeline_is_given():
    from utils.infrastructure.system.external_mention import process_external_mention
    got = {}

    class _Processor:
        async def process(self, msg):
            got["msg"] = msg
            await msg.channel.send("a chair and a door.")
    ctx = types.SimpleNamespace(message_processor=_Processor())
    text = asyncio.run(process_external_mention(ctx, "what's here?", "Ekco", 7, "look",
                                                no_persist=True, camera_frames=[b"\xff\xd8x"]))
    assert text == "a chair and a door."
    assert got["msg"].camera_frames == [b"\xff\xd8x"] and got["msg"].no_persist


def test_a_glance_is_her_own_post_and_a_look_answers_someone():
    from utils.core.message_processor import UNADDRESSED_PLATFORMS
    assert cam.GLANCE_PLATFORM in UNADDRESSED_PLATFORMS and "look" not in UNADDRESSED_PLATFORMS


# ── the glance ──────────────────────────────────────────────────────────────

class _Ctx:
    def __init__(self):
        self.bot_state = types.SimpleNamespace(boot_complete=True, is_generating=False)


@pytest.fixture
def glance(monkeypatch, settings):
    """A glance that is due, with the camera, the model and speak() recorded."""
    calls, queued = {"capture": 0, "look": [], "speak": []}, []
    frame = {"jpeg": _jpeg(120)}

    async def capture():
        calls["capture"] += 1
        return frame["jpeg"]

    drafts = []

    async def look(ctx, jpeg, content, **kw):
        calls["look"].append((content, kw))
        return drafts.pop(0) if drafts else "the chair's still by the door."

    from utils.core import unprompted
    from utils.audio import voice_busy

    async def speak(ctx, channel, source, text, **kw):
        calls["speak"].append((source, text, kw))
        if queued:
            return unprompted.Spoken(False, reason="queued, place 1", queued=True)
        kw["on_sent"]()
        return unprompted.Spoken(True, label="")

    monkeypatch.setattr(cam, "capture", capture)
    monkeypatch.setattr(cam, "look", look)
    monkeypatch.setattr(cam, "_channel", lambda ctx: types.SimpleNamespace(id=5))
    monkeypatch.setattr(cam, "remember_look", lambda: None)
    monkeypatch.setattr(unprompted, "speak", speak)
    monkeypatch.setattr(unprompted, "gate", lambda state, source, **kw: (True, ""))
    monkeypatch.setattr(voice_busy, "playing", lambda: "")
    cam._glance["next"] = 1.0
    return types.SimpleNamespace(calls=calls, queued=queued, frame=frame, unprompted=unprompted, drafts=drafts,
                                 voice_busy=voice_busy, monkeypatch=monkeypatch)


def test_a_glance_is_her_words_alone_and_never_to_a_public_feed(glance):
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == "the chair's still by the door."
    (content, kw), = glance.calls["look"]
    assert kw["platform"] == cam.GLANCE_PLATFORM and kw["author_id"] == 0
    assert "Nobody in the channel sees the picture" in content
    (source, text, skw), = glance.calls["speak"]
    assert source == "glance" and skw["cross_post"] is False
    assert skw["image"] is None and not skw["embed"].image.url
    assert cam._glance["next"] > 100.0                    # the next one is scheduled


def test_a_glance_posts_the_photo_only_with_photo_in_channels_on(glance, settings):
    settings["photo_in_channels"] = True
    asyncio.run(cam.glance_tick(_Ctx(), now=100.0))
    (content, _), = glance.calls["look"]
    assert "goes up under your post" in content
    (_, _, skw), = glance.calls["speak"]
    assert skw["image"] == (cam.PHOTO_NAME, glance.frame["jpeg"])
    assert skw["embed"].image.url == f"attachment://{cam.PHOTO_NAME}"


def test_a_dark_room_costs_no_model_call(glance):
    glance.frame["jpeg"] = _jpeg(4)
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == ""
    assert glance.calls["capture"] == 1 and glance.calls["look"] == []


def test_a_room_that_has_not_changed_costs_no_model_call(glance):
    asyncio.run(cam.glance_tick(_Ctx(), now=100.0))
    cam._glance["next"] = 1.0
    assert asyncio.run(cam.glance_tick(_Ctx(), now=200.0)) == ""
    assert len(glance.calls["look"]) == 1
    glance.frame["jpeg"] = _jpeg(120, box=(100, 40, 200, 180))
    cam._glance["next"] = 1.0
    assert asyncio.run(cam.glance_tick(_Ctx(), now=300.0))
    assert len(glance.calls["look"]) == 2


def test_a_glance_still_waiting_was_not_said(glance):
    glance.queued.append(True)
    text = asyncio.run(cam.glance_tick(_Ctx(), now=100.0))
    assert text and cam._glance["said"] == []
    glance.calls["speak"][0][2]["on_sent"]()                    # and is, once it is in the channel
    assert cam._glance["said"] == [text]


def test_a_glance_that_opens_like_the_last_ones_is_drafted_again(glance):
    cam._glance["said"] = ["the light's off in the closet.", "the light's on again."]
    glance.drafts.extend(["the light's low now.", "someone left the door open."])
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == "someone left the door open."
    assert len(glance.calls["look"]) == 2
    assert cam._glance["said"][-1] == "someone left the door open."


def test_a_closed_gate_takes_no_picture(glance):
    glance.monkeypatch.setattr(glance.unprompted, "gate", lambda s, src, **kw: (False, "daily limit 8/8"))
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == ""
    assert glance.calls["capture"] == 0


def test_no_glance_under_the_music(glance):
    glance.monkeypatch.setattr(glance.voice_busy, "playing", lambda: "records in General")
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == ""
    assert glance.calls["capture"] == 0


def test_the_first_tick_only_schedules_and_a_switched_off_camera_does_nothing(glance, settings):
    cam._glance["next"] = 0.0
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == ""
    assert glance.calls["capture"] == 0 and cam._glance["next"] > 100.0
    settings["enabled"] = False
    cam._glance["next"] = 1.0
    assert asyncio.run(cam.glance_tick(_Ctx(), now=100.0)) == ""
    assert glance.calls["capture"] == 0


def test_speak_sends_the_photo_with_its_box(monkeypatch):
    from utils.core import unprompted as up

    class Cfg:
        max_memory_messages = 10

        def get(self, key, default=None):
            return {"unprompted.max_per_day": 0, "unprompted.min_interval_minutes": 0}.get(key, default)
    monkeypatch.setattr(up, "_config", lambda: Cfg())
    sent = []

    class _Channel:
        id = 42

        async def send(self, content=None, embed=None, file=None):
            sent.append((embed, file))
    state = types.SimpleNamespace(unprompted_date="", unprompted_count=0, unprompted_sources={},
                                  unprompted_last_sent=0.0, save=lambda: None,
                                  append_channel_turns=lambda *a, **k: True)
    box = object()
    result = asyncio.run(up.speak(types.SimpleNamespace(bot_state=state), _Channel(), "glance",
                                  "a chair.", embed=box, image=("look.jpg", b"\xff\xd8x"), cross_post=False))
    assert result.posted
    (embed, file), = sent
    assert embed is box and file.filename == "look.jpg" and file.fp.read() == b"\xff\xd8x"


# ── !look ───────────────────────────────────────────────────────────────────

class _LookChannel:
    id = 77

    def __init__(self):
        self.sent = []

    async def send(self, content=None, embed=None, file=None):
        self.sent.append((embed, file))

    def typing(self):
        class _T:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False
        return _T()


class _LookDM(discord.DMChannel):
    """A DM, told apart the way the photo rule tells one apart."""

    def __init__(self):
        self.id = 78
        self.sent = []

    send = _LookChannel.send
    typing = _LookChannel.typing


def _look_ctx(owner=True):
    turns = []
    cfg = types.SimpleNamespace(is_owner=lambda *a: owner, max_memory_messages=10)
    state = types.SimpleNamespace(append_channel_turns=lambda cid, t, maxlen=None: turns.extend(t) or True)
    return types.SimpleNamespace(config=cfg, bot_state=state), turns


def _look_msg(content="!look", channel=None):
    author = types.SimpleNamespace(name="ekco", display_name="Ekco", id=1)
    return types.SimpleNamespace(content=content, author=author, channel=channel or _LookChannel())


def test_look_is_refused_to_anyone_but_the_owner_before_the_camera_opens(monkeypatch, settings):
    from utils.commands.look_handler import handle_look_command

    async def capture():
        raise AssertionError("the camera opened for a member")
    monkeypatch.setattr(cam, "capture", capture)
    ctx, _ = _look_ctx(owner=False)
    msg = _look_msg()
    asyncio.run(handle_look_command(ctx, msg))
    (embed, file), = msg.channel.sent
    assert "restricted" in embed.description and file is None


def test_a_camera_that_fails_says_so_to_whoever_asked(monkeypatch, settings):
    from utils.commands.look_handler import handle_look_command

    async def capture():
        raise cam.CameraError("no camera is plugged in")
    monkeypatch.setattr(cam, "capture", capture)
    ctx, _ = _look_ctx()
    msg = _look_msg()
    asyncio.run(handle_look_command(ctx, msg))
    (embed, _), = msg.channel.sent
    assert "no camera is plugged in" in embed.description


def test_look_answers_in_words_in_a_server_channel_and_remembers_it(monkeypatch, settings):
    from utils.commands import look_handler
    frame = _jpeg(120)
    asked = {}

    async def capture():
        return frame

    async def look(ctx, jpeg, content, **kw):
        asked.update(content=content, jpeg=jpeg, **kw)
        return "a chair, a door and a closet full of shirts."
    recorded = []
    monkeypatch.setattr(cam, "capture", capture)
    monkeypatch.setattr(cam, "look", look)
    monkeypatch.setattr(cam, "remember_look", lambda: recorded.append(True))
    ctx, turns = _look_ctx()
    msg = _look_msg("!look is the closet open?")
    asyncio.run(look_handler.handle_look_command(ctx, msg))
    assert asked["content"] == "is the closet open?" and asked["platform"] == "look"
    assert asked["author_id"] == 1 and asked["jpeg"] is frame
    (embed, file), = msg.channel.sent
    assert "closet full of shirts" in embed.description
    assert file is None and not embed.image.url          # she saw it; the channel doesn't
    assert [t["role"] for t in turns] == ["user", "assistant"]
    assert turns[0]["content"] == "Ekco: !look is the closet open?" and recorded == [True]


def test_look_alone_asks_what_is_going_on(monkeypatch, settings):
    from utils.commands import look_handler
    asked = {}

    async def capture():
        return _jpeg(120)

    async def look(ctx, jpeg, content, **kw):
        asked["content"] = content
        return "quiet."
    monkeypatch.setattr(cam, "capture", capture)
    monkeypatch.setattr(cam, "look", look)
    monkeypatch.setattr(cam, "remember_look", lambda: None)
    ctx, _ = _look_ctx()
    asyncio.run(look_handler.handle_look_command(ctx, _look_msg("!look")))
    assert asked["content"] == look_handler.PLAIN_LOOK


@pytest.mark.parametrize("where, on, shown", [("server", False, False), ("server", True, True),
                                              ("dm", False, True)])
def test_the_look_photo_goes_out_only_in_a_dm_or_with_photo_in_channels_on(monkeypatch, settings,
                                                                            where, on, shown):
    from utils.commands import look_handler

    async def capture():
        return _jpeg(120)

    async def look(ctx, jpeg, content, **kw):
        return "quiet."
    monkeypatch.setattr(cam, "capture", capture)
    monkeypatch.setattr(cam, "look", look)
    monkeypatch.setattr(cam, "remember_look", lambda: None)
    settings["photo_in_channels"] = on
    msg = _look_msg(channel=_LookDM() if where == "dm" else _LookChannel())
    asyncio.run(look_handler.handle_look_command(_look_ctx()[0], msg))
    (embed, file), = msg.channel.sent
    assert (file is not None) is shown and bool(embed.image.url) is shown
    if shown:
        assert file.filename == cam.PHOTO_NAME and embed.image.url == f"attachment://{cam.PHOTO_NAME}"


def test_the_photo_is_off_in_server_channels_by_default():
    assert cam.DEFAULTS["photo_in_channels"] is False


# ── A turn with a picture is about the picture ──────────────────────────────

def _turn(words, frames=(), attachments=()):
    from utils.core.message_context import MessageContext
    from utils.infrastructure.system.messaging import MockChannel, MockMessage, MockUser
    msg = MockMessage(words, MockUser(1, "ekco", "Ekco"), MockChannel(2), platform="look",
                      attachments=list(attachments), camera_frames=list(frames))
    return MessageContext(message=msg, sanitized_content=words)


def _classify(ctx):
    from utils.core.intent_classifier import IntentParser
    from utils.core.message_processor import MessageProcessor
    proc = object.__new__(MessageProcessor)
    proc.intent_parser = IntentParser()
    asyncio.run(proc._perform_classification(ctx))
    return ctx.fast_intent_strategy


@pytest.mark.parametrize("words", [
    "what's going on in the room right now?",           # !look with no words
    cam._glance_content(False),                         # the glance
    "what's happening in here?",
])
def test_a_camera_frame_is_not_a_recap_of_the_chat(words, settings):
    """These words ask for a recap of the chat when there is no picture; with
    one, the recap's recall rules (cite only retrieved chat) would forbid her
    to describe the frame, and she answered with the last day's talk."""
    from utils.core.message_processor import _asks_what_was_seen
    assert _classify(_turn(words)) == "RECAP_QUERY"
    framed = _turn(words, frames=[_jpeg()])
    assert framed.shows_picture
    assert _classify(framed) is None
    assert not _asks_what_was_seen(framed)


def test_an_attached_picture_is_not_a_recap_either():
    from types import SimpleNamespace
    from utils.core.message_processor import _asks_what_was_seen
    pic = SimpleNamespace(filename="IMG_2201.jpg", url="https://cdn.example/IMG_2201.jpg")
    ctx = _turn("what's going on in this pic?", attachments=[pic])
    assert ctx.shows_picture and _classify(ctx) is None and not _asks_what_was_seen(ctx)
    text = SimpleNamespace(filename="notes.txt", url="https://cdn.example/notes.txt")
    assert not _turn("what's been happening in general?", attachments=[text]).shows_picture
