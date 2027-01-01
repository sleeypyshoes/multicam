"""Webcams and USB cameras (cameras/webcam.py): what Windows and a Mac say of them, the live picture, and the films Multicam makes."""
import asyncio
import json
import os
import struct
import sys
import threading
import time

import pytest

av = pytest.importorskip("av")

from aiohttp.test_utils import TestClient, TestServer

import fake_webcam
from multicam import carry, suite
from multicam.cameras import CameraError, webcam, webcam_linux
from multicam.cameras.webcam import Clock, Device, Mode, best, microphone_for, parse_modes
from multicam.manager import CameraManager
from multicam.server import make_app

from test_relay import wait_for

WINDOWS = """  pixel_format=yuyv422  min s=640x480 fps=5 max s=640x480 fps=30
  pixel_format=yuyv422  min s=1920x1080 fps=5 max s=1920x1080 fps=5
  vcodec=mjpeg  min s=1920x1080 fps=5 max s=1920x1080 fps=30 (pc, bt470bg/bt709/unknown)
  vcodec=mjpeg  min s=1280x720 fps=5 max s=1280x720 fps=60.0002
  vcodec=mjpeg  min s=3840x2160 fps=5 max s=3840x2160 fps=30
"""
MAC = """Selected video size (2x2) is not supported by the device.
Supported modes:
  1280x720@[15.000000 30.000030]fps
  640x480@[15.000000 30.000030]fps
"""


# ----- what there is

def usb(root, port, vendor, product, name):
    """A thing in a USB socket, as Linux's /sys has it. Gives the part that a video or sound device belongs to."""
    at = root / "devices" / port
    part = at / f"{port}{'-' if sys.platform == 'win32' else ':'}1.0"      # Windows has no colon in a folder's name
    part.mkdir(parents=True, exist_ok=True)
    for file, text in (("idVendor", vendor), ("idProduct", product), ("product", name)):
        (at / file).write_text(text + "\n")
    return part


def node(folder, called, part, **files):
    (folder / called).mkdir(parents=True)
    if part:
        (folder / called / "device").symlink_to(part)
    for file, text in files.items():
        (folder / called / file).write_text(text + "\n")


def test_a_pi_lists_only_the_cameras_on_usb(tmp_path):
    video = tmp_path / "video4linux"
    own = tmp_path / "devices" / "codec"
    own.mkdir(parents=True)
    webcam_part, stick = usb(tmp_path, "1-1.2", "046d", "082d", "HD Pro Webcam C920"), usb(tmp_path, "1-1.4", "534d", "2109", "USB Video")
    node(video, "video10", own, name="bcm2835-codec-decode", index="0")
    node(video, "video2", stick, name="USB Video: USB Video", index="0")
    node(video, "video0", webcam_part, name="HD Pro Webcam C920", index="0")
    node(video, "video1", webcam_part, name="HD Pro Webcam C920", index="1")        # its second device has no picture
    assert webcam_linux.cameras(video) == [("046d:082d@1-1.2", "HD Pro Webcam C920", "/dev/video0"), ("534d:2109@1-1.4", "USB Video", "/dev/video2")]
    assert webcam_linux.cameras(tmp_path / "none") == []


def test_a_pi_lists_what_can_be_recorded_from(tmp_path):
    sound = tmp_path / "sound"
    node(sound, "card0", None, id="Headphones")
    node(sound, "pcmC0D0p", None)
    node(sound, "card1", usb(tmp_path, "1-1.2", "046d", "082d", "HD Pro Webcam C920"), id="C920")
    node(sound, "pcmC1D0c", None)
    node(sound, "card2", None, id="sndrpihifiberry")
    node(sound, "pcmC2D0c", None)
    assert webcam_linux.microphones(sound) == [("046d:082d@1-1.2", "HD Pro Webcam C920", "plughw:CARD=C920"),
                                               ("sndrpihifiberry", "sndrpihifiberry", "plughw:CARD=sndrpihifiberry")]


def camera_says(can, formats):
    """Answers as a V4L2 camera does: ``formats`` = {b"MJPG": {(width, height): [(1, 30), ...]}}."""
    def ask(what, into):
        n, = struct.unpack_from("=I", into)
        if what == webcam_linux.QUERYCAP:
            struct.pack_into("=II", into, 84, 0x80000000 | can, can)
        elif what == webcam_linux.ENUM_FMT:
            if n >= len(formats):
                raise OSError(22, "no more")
            into[44:48] = list(formats)[n]
        elif what == webcam_linux.FRAMESIZES:
            sizes = list(formats[bytes(into[4:8])])
            if n >= len(sizes):
                raise OSError(22, "no more")
            struct.pack_into("=3I", into, 8, 1, *sizes[n])
        else:
            rates = formats[bytes(into[4:8])][struct.unpack_from("=II", into, 8)]
            if n >= len(rates):
                raise OSError(22, "no more")
            struct.pack_into("=3I", into, 16, 1, *rates[n])
    return ask


def test_what_a_camera_on_a_pi_can_do():
    said = {b"MJPG": {(1920, 1080): [(1, 30), (333333, 10000000), (1, 5)], (640, 480): [(1, 30)]}, b"YUYV": {(1920, 1080): [(1, 5)], (640, 480): [(1, 30)]},
            b"H264": {(1920, 1080): [(1, 30)]}}
    assert webcam_linux._modes(camera_says(1, said)) == {(1920, 1080, 30.0): "mjpeg", (1920, 1080, 5.0): "yuyv422", (640, 480, 30.0): "yuyv422"}
    assert webcam_linux._modes(camera_says(2, said)) == {}            # not a camera
    assert (webcam_linux.QUERYCAP, webcam_linux.ENUM_FMT, webcam_linux.FRAMESIZES, webcam_linux.FRAMEINTERVALS) == \
        (0x80685600, 0xC0405602, 0xC02C564A, 0xC034564B)              # as in Linux's videodev2.h


def test_a_camera_on_a_pi_is_opened_as_it_sends_its_picture(monkeypatch):
    monkeypatch.setattr(webcam, "system", lambda: "v4l2")
    monkeypatch.setattr(webcam_linux, "modes", lambda _path: {(1920, 1080, 30.0): "mjpeg", (160, 120, 30.0): "yuyv422"})
    camera, asked = Device("046d:082d@1-1.2", "C920", "/dev/video0"), []
    there = webcam.modes(camera)
    assert there == [Mode(1920, 1080, 30.0)]

    def busy(url, format, options):
        asked.append((url, format, options))
        raise OSError(16, "busy")
    monkeypatch.setattr(av, "open", busy)
    with pytest.raises(CameraError, match="such as the PiPrompter"):
        webcam.open_picture(camera, there[0])
    assert asked[0] == ("/dev/video0", "v4l2", {"input_format": "mjpeg", "video_size": "1920x1080", "framerate": "30"})
    assert asked[-1][2] == {}


def test_a_pi_leaves_the_prompters_microphone_alone():
    assert microphone_for("USB Video", fake_webcam.MICS, any_other=False) is None
    assert microphone_for("HD Pro Webcam C920", fake_webcam.MICS, any_other=False).id == "mic-2"


def test_a_pis_chip_is_used_only_if_its_films_are_right(monkeypatch):
    rate = webcam.exact_rate(30.0)
    webcam._try_film("libx264", "yuv420p", 1280, 720, rate)
    monkeypatch.setattr(webcam, "PI_CHIP", "libx264")
    monkeypatch.setattr(webcam, "_working", {})
    real = av.VideoFrame.reformat
    assert webcam._works("libx264", {}, "yuv420p", 640, 360, rate)

    class Green:            # the lower half without its colour, as the chip makes it when it is given the wrong pixels
        def __init__(self, frame):
            self.planes = real(frame, format="yuv420p").planes[:1] * 3
    monkeypatch.setattr(webcam, "_working", {})
    monkeypatch.setattr(webcam, "_seen", lambda frame: Green(frame).planes)
    assert not webcam._works("libx264", {}, "yuv420p", 640, 360, rate)



def test_the_modes_windows_and_a_mac_list():
    assert parse_modes(WINDOWS) == [Mode(3840, 2160, 30.0), Mode(1920, 1080, 30.0), Mode(1920, 1080, 5.0), Mode(1280, 720, 60.0), Mode(640, 480, 30.0)]
    assert parse_modes(MAC) == [Mode(1280, 720, 30.0), Mode(640, 480, 30.0)]


def test_a_camera_starts_at_1080p_unless_told_otherwise():
    there = parse_modes(WINDOWS)
    assert best(there) == Mode(1920, 1080, 30.0)
    assert best(there, "3840 × 2160") == Mode(3840, 2160, 30.0)
    assert best(there, "1920 × 1080", "5 fps") == Mode(1920, 1080, 5.0)
    assert best(there, "800 × 600") == Mode(1920, 1080, 30.0)       # another camera's
    assert best([Mode(640, 480, 15.0)]) == Mode(640, 480, 15.0)
    assert best([]) is None


def test_the_rates_editors_know():
    assert [str(webcam.exact_rate(f)) for f in (30.0, 29.97, 25.0, 59.94, 23.976)] == ["30", "30000/1001", "25", "60000/1001", "24000/1001"]


def test_a_camera_gets_its_own_microphone():
    assert microphone_for("HD Pro Webcam C920", fake_webcam.MICS).id == "mic-2"
    assert microphone_for("HD Pro Webcam C920 (2)", fake_webcam.MICS).id == "mic-2"
    assert microphone_for("Integrated Camera", fake_webcam.MICS).id == "mic-1"
    assert microphone_for("Integrated Camera", []) is None


def test_two_of_a_kind_can_be_told_apart():
    assert [(d.id, d.name) for d in webcam._numbered([("a", "C920", "x"), ("b", "C920", "y")])] == [("a", "C920"), ("b", "C920 (2)")]
    assert [d.id for d in webcam._numbered([("", "FaceTime", "0"), ("", "FaceTime", "1")])] == ["FaceTime", "FaceTime (2)"]


def test_a_folder_any_system_can_have():
    assert [webcam.safe_name(n) for n in ("Desk cam", "A/B: wide?", "con", " .. ")] == ["Desk cam", "A B wide", "con camera", "camera"]


def test_a_clock_goes_by_what_was_least_held_up():
    clock = Clock()
    assert clock.at(100.0, 5.3) == pytest.approx(5.3)
    assert clock.at(101.0, 6.1) == pytest.approx(6.1)
    assert clock.at(102.0, 7.4) == pytest.approx(7.1)
    assert clock.at(0.5, 8.0) == pytest.approx(8.0)         # it began again
    assert clock.at(None, 9.0, 0.5) == pytest.approx(8.5)


def test_it_stays_with_the_computer_it_is_plugged_into():
    assert carry.on_own_cable("webcam", {})


# ----- in use

@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("MULTICAM_WEBCAM_CLIPS", str(tmp_path / "films"))
    monkeypatch.setenv("GORILLAGEAR_STUDIO_DIR", str(tmp_path / "studio"))
    fake_webcam.put_in(monkeypatch.setattr)
    monkeypatch.setattr(webcam.WebcamCamera, "_open", {})
    return CameraManager(tmp_path / "config.json")


async def added(manager, **options):
    cam = await manager.add({"name": "Desk", "driver": "webcam", "options": {"device": "usb-1", **options}})
    await wait_for(lambda: cam.state.connected and cam.frames.seq > 2, 10)
    return cam


def read(path):
    """(the seconds at which the picture turned white, those at which the sound began, pictures, rate, seconds of sound)."""
    whites, beeps, n, heard = [], [], 0, 0
    with av.open(str(path)) as film:
        video, audio = film.streams.video[0], film.streams.audio[0] if film.streams.audio else None
        dark = quiet = True
        for frame in film.decode(video):
            light = bytes(frame.planes[0])[frame.planes[0].line_size * 20 + 20] > 150
            if light and dark:
                whites.append(float(frame.pts * frame.time_base))
            dark, n = not light, n + 1
        rate, size = video.average_rate, (video.width, video.height)
    if audio:
        with av.open(str(path)) as film:
            last = -9.0
            for frame in film.decode(audio=0):
                data = bytes(frame.planes[0])[:frame.samples * 4]
                for i in range(0, frame.samples, 48):
                    at = (heard + i) / 48000
                    if any(data[i * 4:i * 4 + 192]):
                        if at - last > 0.3:
                            beeps.append(at)
                        last = at
                heard += frame.samples
    return whites, beeps, n, rate, heard / 48000, size


@pytest.mark.parametrize("uneven", [False, True])
async def test_it_shows_and_records_with_its_sound_in_step(desk, tmp_path, monkeypatch, uneven):
    monkeypatch.setattr(fake_webcam.Picture, "uneven", uneven)
    cam = await added(desk, size="640 × 360")
    try:
        assert cam.state.settings == {"resolution": "640 × 360", "frame_rate": "30 fps"}
        assert cam.frames.latest[:2] == b"\xff\xd8"
        began = time.time()
        assert await desk.record_all(True) == {cam.id: None}
        assert cam.state.recording and desk.busy() == ["recording"]
        await asyncio.sleep(3.3)
        assert [p.suffix for p in cam.films().iterdir()] == [".part"]         # nobody takes it for finished
        assert await desk.record_all(False) == {cam.id: None}
        ended = time.time()
    finally:
        await desk.remove(cam.id)
    [film] = (tmp_path / "films" / "Desk").iterdir()
    assert film.suffix == ".mov" and film.name.startswith("Desk 20")
    whites, beeps, pictures, rate, heard, size = read(film)
    assert size == (640, 360) and rate == 30
    assert pictures / 30 == pytest.approx(ended - began, abs=0.6) and heard == pytest.approx(pictures / 30, abs=0.05)
    assert abs(film.stat().st_mtime - ended) < 0.7                # when it ended, as a camera's card has it
    whole = [w for w in whites if 0.3 < w < pictures / 30 - 0.1]       # not one the film ends in: its beep comes a moment later
    assert len(whole) >= 2
    for w in whole:
        assert min(abs(w - b) for b in beeps) < 0.05, (whites, beeps)
    for a, b in zip(whole, whole[1:]):
        assert b - a == pytest.approx(1, abs=0.04)
    said = json.loads((tmp_path / "studio" / "webcams.json").read_text(encoding="utf-8"))
    assert said["cameras"][str(film.parent)] == {"id": cam.id, "name": "Desk", "folder": str(film.parent)}


async def test_a_picture_is_converted_by_one_at_a_time(tmp_path):
    """PyAV changes the picture it converts for that moment. With the film and the live view at the same one, PyAV 19.2 ends the program."""
    alone = threading.Lock()
    film = webcam.Film(tmp_path / "Desk 1.mov", Mode(64, 48, 30.0), False, time.monotonic(), lambda error: None, alone)
    with alone:         # the live view is converting
        film.picture(av.VideoFrame(64, 48, "yuvj422p"), film.began)
        await asyncio.sleep(0.5)
        assert film._late is None
    await wait_for(lambda: film._late is not None)
    film.stop(film.began + 0.1)
    assert await asyncio.to_thread(film.finished, 8)


async def test_turning_it_off_keeps_what_was_recorded(desk, tmp_path):
    cam = await added(desk, sound="No sound")
    await desk.record_all(True)
    await asyncio.sleep(1)
    await desk.set_enabled(cam.id, False)
    [film] = (tmp_path / "films" / "Desk").iterdir()
    assert film.suffix == ".mov" and read(film)[2] > 15 and read(film)[4] == 0
    assert not cam.state.recording and not webcam.WebcamCamera._open
    await desk.remove(cam.id)


async def test_unplugged_while_it_records(desk, tmp_path, monkeypatch):
    cam = await added(desk)
    try:
        await desk.record_all(True)
        await asyncio.sleep(1)
        monkeypatch.setattr(fake_webcam.Picture, "unplugged", True)
        monkeypatch.setattr(webcam, "devices", lambda: ([], list(fake_webcam.MICS)))
        await wait_for(lambda: cam.state.error and "plugged in" in cam.state.error, 10)
        assert cam.state.error == "Integrated Camera isn't plugged in" and not cam.state.recording
        [film] = (tmp_path / "films" / "Desk").iterdir()
        assert film.suffix == ".mov" and read(film)[2] > 15
        monkeypatch.setattr(fake_webcam.Picture, "unplugged", False)      # and back, in another socket
        monkeypatch.setattr(webcam, "devices", lambda: ([Device("usb-9", "Integrated Camera", "1")], []))
        await wait_for(lambda: cam.state.connected, 10)
        assert cam.options["device"] == "usb-9"
    finally:
        await desk.remove(cam.id)


async def test_other_sizes_rates_and_microphones(desk):
    cam = await added(desk)
    try:
        assert cam.state.get_extra("sound")["hint"] == "Now Microphone Array (Realtek)"
        await cam.change_setting("resolution", "640 × 360")
        await wait_for(lambda: cam.state.connected and cam.state.width == 640, 10)
        await cam.change_setting("frame_rate", "15 fps")
        await wait_for(lambda: cam.state.connected and cam.state.settings["frame_rate"] == "15 fps", 10)
        await cam.change_setting("sound", "Microphone (HD Pro Webcam C920)")
        assert cam.options["sound"] == "Microphone (HD Pro Webcam C920)"
        with pytest.raises(CameraError):
            await cam.change_setting("resolution", "1 × 1")
        await cam.record(True)
        with pytest.raises(CameraError, match="Stop recording first"):
            await cam.change_setting("sound", "No sound")
        await cam.record(False)
    finally:
        await desk.remove(cam.id)


async def test_a_microphone_that_fails_leaves_the_picture(desk, tmp_path, monkeypatch):
    def refused(_device):
        raise OSError("no")
    monkeypatch.setattr(webcam, "open_sound", refused)
    said = []
    desk.add_listener(lambda m: said.append(m["text"]) if m["type"] == "camera_alert" else None)
    cam = await added(desk)
    try:
        await cam.record(True)
        await wait_for(lambda: said, 5)
        await asyncio.sleep(0.5)
        await cam.record(False)
    finally:
        await desk.remove(cam.id)
    assert said[0].startswith("Desk: No sound came from Microphone Array (Realtek)")
    [film] = (tmp_path / "films" / "Desk").iterdir()
    assert read(film)[2] > 5


async def test_a_full_disk_starts_nothing(desk, tmp_path, monkeypatch):
    cam = await added(desk)
    try:
        monkeypatch.setattr(webcam, "_free", lambda _where: (1e9, 1e12))
        assert "nearly full" in (await desk.record_all(True))[cam.id]
        assert not cam.state.recording and not (tmp_path / "films" / "Desk").exists()
    finally:
        await desk.remove(cam.id)


async def test_one_camera_is_opened_once(desk):
    cam = await added(desk)
    second = await desk.add({"name": "Again", "driver": "webcam", "options": {"device": "usb-1"}})
    try:
        await wait_for(lambda: second.state.error, 5)
        assert second.state.error == "Integrated Camera is in use already, as Desk" and cam.state.connected
        async with TestClient(TestServer(make_app(desk))) as page:
            found = (await (await page.get("/api/discover?driver=webcam")).json())["found"]
        assert found == [{"device": "usb-1", "name": "Integrated Camera", "used": "Desk"}, {"device": "usb-2", "name": "HD Pro Webcam C920", "used": ""}]
    finally:
        await desk.remove(second.id)
        await desk.remove(cam.id)


async def test_offered_only_where_it_works(tmp_path, monkeypatch):
    async def offered():
        async with TestClient(TestServer(make_app(CameraManager(tmp_path / "config.json")))) as page:
            return "webcam" in [d["id"] for d in (await (await page.get("/api/drivers")).json())["drivers"]]
    monkeypatch.setattr(webcam, "system", lambda: "")
    assert not await offered()
    monkeypatch.setattr(webcam, "system", lambda: "dshow")
    assert await offered()


async def test_a_film_cut_short_by_a_power_cut(desk, tmp_path):
    """Killed while it writes: what is there up to then is made into an ordinary film the next time."""
    import subprocess
    import sys

    code = f"""
import sys, time, os; sys.path[:0] = {sys.path[:3]!r} + [{os.path.dirname(__file__)!r}]
import fake_webcam; from multicam.cameras import webcam; from pathlib import Path
where = Path({str(tmp_path / "films" / "Desk")!r}); where.mkdir(parents=True)
film = webcam.Film(where / "Desk 1.mov", webcam.Mode(640, 360, 30.0), False, time.monotonic(), print)
end = time.monotonic() + 3.2
for p in fake_webcam.Picture(webcam.Mode(640, 360, 30.0)).demux():
    film.picture(p.frame, time.monotonic())
    if time.monotonic() > end: os._exit(9)
"""
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 9
    cam = await added(desk)
    try:
        [film] = (tmp_path / "films" / "Desk").iterdir()
        assert film.name == "Desk 1.mov" and read(film)[2] >= 30
    finally:
        await desk.remove(cam.id)


def test_a_windows_computer_with_a_camera_and_no_microphone(monkeypatch):
    """FFmpeg then fails to list anything, and says what there is in its log alone."""
    import av

    said = ('"OBS Virtual Camera" (none)\n  Alternative name "@device_sw_{860BB310}\\{A3FCE0F5}"\n'
            '"USB "HD" Webcam" (video, audio)\n  Alternative name "@device_pnp_\\\\?\\usb#vid_046d"\n'
            '"Line" (none)\n  Alternative name "@device_cm_{33D9A762-90C8-11D0-BD43-00A0C911CE86}\\wave"\n'
            "Could not enumerate audio only devices (or none found).\n")

    def none(where):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(webcam, "system", lambda: "dshow")
    monkeypatch.setattr(av, "enumerate_input_devices", none)
    monkeypatch.setattr(webcam, "_said", lambda url, where, options: said if options == {"list_devices": "true"} else "")
    cameras, microphones = webcam.devices()
    assert [(c.name, c.url) for c in cameras] == [("OBS Virtual Camera", "video=@device_sw_{860BB310}\\{A3FCE0F5}"), ('USB "HD" Webcam', "video=@device_pnp_\\\\?\\usb#vid_046d")]
    assert [m.name for m in microphones] == ['USB "HD" Webcam']
    monkeypatch.setattr(webcam, "_said", lambda *_: "")
    assert webcam.devices() == ([], [])
