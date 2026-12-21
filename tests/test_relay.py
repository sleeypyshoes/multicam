"""Relay box tests: USB (gphoto2) driver with a fake libgphoto2, and the
monitor-side relay driver talking to a real relay server."""
import asyncio
import copy
import io
import sys
import time
import types

import pytest

from aiohttp import web
from PIL import Image

from multicam.cameras import gphoto2_usb
from multicam.cameras.base import CameraError
from multicam.cameras.gphoto2_usb import GPhoto2Camera, format_value, jpeg_size, parse_battery, usable_choices
from multicam.cameras.simulated import SimulatedCamera
from multicam.manager import record_delays
from multicam.cameras.relay import MjpegParser, RelayCamera, relay_base_url
from multicam.manager import CameraManager
from multicam.server import make_app


async def wait_for(cond, timeout=8.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.05)


# ---------------------------------------------------------------- fake libgphoto2
def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (200, 50, 50)).save(buf, "JPEG")
    return buf.getvalue()


class FakeWidget:
    def __init__(self, value, choices=(), range_=None):
        self.value, self.choices, self.range = value, list(choices), range_

    def get_value(self): return self.value
    def set_value(self, v): self.value = v
    def count_choices(self): return len(self.choices)
    def get_choice(self, i): return self.choices[i]

    def get_range(self):
        if self.range is None:
            raise FakeGPhoto2Error("not a range")
        return self.range


class FakeGPhoto2Error(Exception):
    pass


WIDGETS = {}
LOCKED = set()     # settings the fake camera ignores, like a lens that won't change aperture
PRESSES = []       # (name, value) of every config write
LAG = {"seconds": 0.0}   # how long the fake camera takes to report a change, like the A7 III (~2 s)
PENDING = {}       # name -> (widget, when it shows)
A7III_WB = ["Automatic", "Daylight", "Shade", "Cloudy", "Tungsten", "Fluorescent: Warm White",
            "Fluorescent: Cold White", "Fluorescent: Day White", "Fluorescent: Daylight", "Underwater: Auto",
            "Choose Color Temperature", "Preset 1", "Preset 2", "Preset 3"]


class FakeConfig:
    """A copy of the camera's settings, like libgphoto2's config tree."""

    def __init__(self):
        now = time.monotonic()
        for name, (w, when) in list(PENDING.items()):
            if now >= when:
                WIDGETS[name] = w
                del PENDING[name]
        self.widgets = copy.deepcopy(WIDGETS)

    def get_child_by_name(self, name):
        if name not in self.widgets:
            raise FakeGPhoto2Error(name)
        return self.widgets[name]


class FakeFile:
    def get_data_and_size(self): return _jpeg()


class FakeCamera:
    def init(self): pass
    def exit(self): pass
    def get_summary(self): return "Manufacturer: Sony Corporation\nModel: ILCE-7M3\n"
    def get_config(self): return FakeConfig()
    def capture_preview(self): return FakeFile()
    def set_single_config(self, name, w):
        PRESSES.append((name, w.value))
        if name in LOCKED:
            return
        if LAG["seconds"]:
            PENDING[name] = (w, time.monotonic() + LAG["seconds"])
        else:
            WIDGETS[name] = w


def install_fake_gphoto2(monkeypatch):
    WIDGETS.clear()
    LOCKED.clear()
    PRESSES.clear()
    PENDING.clear()
    LAG["seconds"] = 0.0
    WIDGETS.update({
        "iso": FakeWidget("800", ["Auto ISO", "100", "800", "1600", "Auto ISO", "800 Multi Frame Noise Reduction"]),
        "shutterspeed": FakeWidget("1/50", ["30", "1/25", "1/50", "1/100", "Bulb"]),
        "f-number": FakeWidget("f/4", ["f/2.8", "f/4", "f/11"]),
        "whitebalance": FakeWidget("Automatic", A7III_WB),
        "batterylevel": FakeWidget("75%"),
        "movie": FakeWidget(0),
        # extra settings
        "exposurecompensation": FakeWidget("0", ["-1", "0", "1", "Unknown value 8001"]),
        "focusmode": FakeWidget("AF-C", ["Manual", "AF-C", "Unknown value 8009"]),
        "colortemperature": FakeWidget(5000.0, range_=(2500.0, 9900.0, 100.0)),
        "sensorcrop": FakeWidget("Off", ["On", "Off"]),
        "d201": FakeWidget("31", ["1", "31", "17"]),
        "autofocus": FakeWidget(2),
        "manualfocus": FakeWidget(0.0, range_=(-7.0, 7.0, 1.0)),
    })
    mod = types.SimpleNamespace(Camera=FakeCamera, GPhoto2Error=FakeGPhoto2Error)
    monkeypatch.setitem(sys.modules, "gphoto2", mod)


def test_formatting():
    assert format_value("iso", "Auto ISO") == "AUTO"
    assert format_value("aperture", "f/4") == "F4.0"
    assert format_value("aperture", "11") == "F11"
    assert format_value("shutter", "30") == '30"'
    assert format_value("shutter", "1/50") == "1/50"
    assert format_value("white_balance", "Automatic") == "Auto"
    assert parse_battery("75%") == 75 and parse_battery("n/a") is None


def test_relay_url():
    assert relay_base_url("camrelay1.local") == "http://camrelay1.local:8080"
    assert relay_base_url("10.0.0.9:9000") == "http://10.0.0.9:9000"
    assert relay_base_url("http://box:81/") == "http://box:81"


def test_mjpeg_parser_chunks():
    j = b"\xff\xd8abc\xff\xd9"
    part = b"--b\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(j) + j + b"\r\n"
    p = MjpegParser()
    frames = []
    data = part * 3
    for i in range(0, len(data), 5):
        frames += p.feed(data[i:i + 5])
    assert frames == [j, j, j]


async def test_gphoto2_driver(monkeypatch):
    install_fake_gphoto2(monkeypatch)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert cam.state.model == "ILCE-7M3"
        assert cam.state.settings == {"iso": "800", "shutter": "1/50", "aperture": "F4.0", "white_balance": "Auto"}
        assert cam.state.options["iso"][0] == "AUTO"
        assert cam.state.battery == 75
        await cam.set_setting("aperture", "F2.8")
        assert WIDGETS["f-number"].value == "f/2.8"
        await cam.set_setting("iso", "AUTO")
        assert WIDGETS["iso"].value == "Auto ISO"
        await cam.set_recording(True)
        assert WIDGETS["movie"].value == 1 and cam.state.recording
    finally:
        await cam.stop()


async def _serve(manager, port):
    runner = web.AppRunner(make_app(manager))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


async def test_relay_end_to_end(monkeypatch, unused_tcp_port):
    """Monitor RelayCamera -> relay server -> gphoto2 driver -> fake A7 III."""
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert cam.frames.latest[:2] == b"\xff\xd8"
        assert cam.state.model == "ILCE-7M3"
        assert cam.state.battery == 75
        assert "F11" in cam.state.options["aperture"]
        await cam.set_setting("shutter", "1/100")
        assert WIDGETS["shutterspeed"].value == "1/100"
        await cam.set_recording(True)
        await wait_for(lambda: box.get("usb").state.recording)
        # changes made on the box side show up on the monitor
        WIDGETS["iso"].value = "1600"
        await box.get("usb").set_setting("iso", "1600")
        await wait_for(lambda: cam.state.settings.get("iso") == "1600")
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_relay_box_unreachable(unused_tcp_port):
    cam = RelayCamera("r1", "Box", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.error is not None)
        assert "Can't reach the relay box" in cam.state.error
    finally:
        await cam.stop()


async def test_relay_box_without_camera(unused_tcp_port):
    """Box is up but the camera isn't plugged in: monitor says so instead of a generic error."""
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "simulated",
                              "options": {"fail": True}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "Box", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: (cam.state.note or "").startswith("Relay box online"))
        assert not cam.state.connected
    finally:
        await cam.stop()
        await runner.cleanup()


def test_choice_cleanup():
    labels, raws = usable_choices("iso", ["Auto ISO", "100", "Auto ISO", "100 Multi Frame Noise Reduction",
                                          "100 Multi Frame Noise Reduction+", "Unknown value 1"])
    assert labels == ["AUTO", "100", "100 NR", "100 NR+"]
    assert raws == ["Auto ISO", "100", "100 Multi Frame Noise Reduction", "100 Multi Frame Noise Reduction+"]
    assert format_value("exposure_comp", "1.3") == "+1.3" and format_value("exposure_comp", "0") == "0"
    assert jpeg_size(_jpeg()) == (64, 36)


async def test_gphoto2_extra_settings(monkeypatch):
    install_fake_gphoto2(monkeypatch)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 1)
        assert cam.state.options["iso"] == ["AUTO", "100", "800", "1600", "800 NR"]
        assert (cam.state.width, cam.state.height) == (64, 36)
        extra = {e["key"]: e for e in cam.state.extra}
        assert extra["exposure_comp"]["options"] == ["-1.0", "0", "+1.0"]
        assert extra["exposure_comp"]["group"] == "Exposure"
        assert extra["focus_mode"]["options"] == ["Manual", "AF-C"] and extra["focus_mode"]["group"] == "Focus"
        assert extra["kelvin"]["type"] == "range" and extra["kelvin"]["min"] == 2500.0
        assert extra["sensor_crop"]["type"] == "toggle"
        assert extra["dro"]["value"] == "DRO Auto"
        assert extra["focus_nudge"]["type"] == "button" and "Far 3" in extra["focus_nudge"]["options"]
        assert "exposure_mode" not in extra  # this fake camera has no expprogram
        await cam.set_setting("exposure_comp", "+1.0")
        assert WIDGETS["exposurecompensation"].value == "1"
        assert cam.state.get_extra("exposure_comp")["value"] == "+1.0"
        await cam.set_setting("sensor_crop", "On")
        assert WIDGETS["sensorcrop"].value == "On"
        await cam.set_setting("kelvin", "5600")
        assert WIDGETS["colortemperature"].value == 5600.0
        await cam.set_setting("dro", "DRO Lv1")
        assert WIDGETS["d201"].value == "17"
        await cam.set_setting("focus_nudge", "Far 3")
        assert ("manualfocus", 3) in PRESSES
        await cam.set_setting("autofocus", "Focus now")
        assert ("autofocus", 1) in PRESSES and PRESSES[-1] == ("autofocus", 0)
        with pytest.raises(CameraError):
            await cam.set_setting("focus_mode", "DMF")
    finally:
        await cam.stop()


async def test_gphoto2_refused_change_is_reported(monkeypatch):
    """libgphoto2 can 'succeed' while the camera keeps the old value (A7 III aperture)."""
    install_fake_gphoto2(monkeypatch)
    monkeypatch.setattr(gphoto2_usb, "READBACK_WAIT", 0.2)
    LOCKED.update({"f-number", "focusmode"})
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected)
        with pytest.raises(CameraError, match="didn't change aperture.*aperture ring"):
            await cam.set_setting("aperture", "F2.8")
        assert cam.state.settings["aperture"] == "F4.0"
        with pytest.raises(CameraError, match="didn't change focus mode"):
            await cam.set_setting("focus_mode", "Manual")
        assert cam.state.get_extra("focus_mode")["value"] == "AF-C"
        await cam.set_setting("iso", "1600")  # other settings still work
        assert cam.state.settings["iso"] == "1600"
    finally:
        await cam.stop()


async def test_relay_extra_settings(monkeypatch, unused_tcp_port):
    install_fake_gphoto2(monkeypatch)
    monkeypatch.setattr(gphoto2_usb, "READBACK_WAIT", 0.2)
    LOCKED.add("f-number")
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.get_extra("focus_mode"))
        await cam.set_setting("focus_mode", "Manual")
        assert WIDGETS["focusmode"].value == "Manual"
        assert cam.state.get_extra("focus_mode")["value"] == "Manual"
        assert "focus_mode" not in cam.state.settings
        with pytest.raises(CameraError, match="aperture ring"):
            await cam.set_setting("aperture", "F11")
        await wait_for(lambda: cam.state.settings.get("aperture") == "F4.0")
    finally:
        await cam.stop()
        await runner.cleanup()


def test_record_delays():
    a, b, c = (SimulatedCamera(i, i, {}) for i in "abc")
    # no measurements yet: nobody is held back
    assert record_delays([a, b, c], True) == [0.0, 0.0, 0.0]
    a.record_times[True] = [0.10, 0.10]
    b.record_times[True] = [0.90]
    # one camera still unmeasured: still no delays
    assert record_delays([a, b, c], True) == [0.0, 0.0, 0.0]
    c.record_times[True] = [0.40]
    assert record_delays([a, b, c], True) == pytest.approx([0.8, 0.0, 0.5])
    # a hand-set offset counts on top (c starts 600 ms late, so it becomes the slowest)
    c.options["record_offset_ms"] = "600"
    assert record_delays([a, b, c], True) == pytest.approx([0.9, 0.1, 0.0])
    # stopping is timed separately
    assert record_delays([a, b, c], False) == pytest.approx([0.6, 0.6, 0.0])
    c.options["record_offset_ms"] = "nonsense"
    assert record_delays([a, b], True) == pytest.approx([0.8, 0.0])


async def test_record_all_holds_back_faster_cameras():
    box = CameraManager(None)
    box.config["cameras"] = [
        {"id": "fast", "name": "Fast", "driver": "simulated", "options": {"width": 64, "height": 36}},
        {"id": "slow", "name": "Slow", "driver": "simulated", "options": {"width": 64, "height": 36}},
    ]
    box.load()
    box.start()
    try:
        await wait_for(lambda: all(c.state.connected for c in box.cameras))
        fast, slow = box.get("fast"), box.get("slow")
        fast.record_times[True] = [0.0]
        slow.record_times[True] = [0.3]
        sent = {}
        loop = asyncio.get_running_loop()
        for cam in (fast, slow):
            orig = cam.set_recording

            async def timed(on, cam=cam, orig=orig):
                sent[cam.id] = loop.time()
                await orig(on)
            cam.set_recording = timed
        errors = await box.record_all(True)
        assert errors == {"fast": None, "slow": None}
        assert sent["fast"] - sent["slow"] >= 0.25
        assert fast.state.recording and slow.state.recording
        assert fast.state.record_latency_ms is not None
    finally:
        await box.stop()



async def test_gphoto2_white_balance_slow_camera_and_every_option(monkeypatch):
    """The A7 III takes about 2 s to report a new white balance: that must not count as refused."""
    install_fake_gphoto2(monkeypatch)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected)
        wb = cam.state.options["white_balance"]
        assert wb[:5] == ["Auto", "Daylight", "Shade", "Cloudy", "Tungsten"] and "Kelvin" in wb
        assert len(wb) == len(set(wb)) == len(A7III_WB)      # no two choices share a label
        LAG["seconds"] = 1.8
        await cam.set_setting("white_balance", "Daylight")
        assert WIDGETS["whitebalance"].value == "Daylight" and cam.state.settings["white_balance"] == "Daylight"
        LAG["seconds"] = 0.0
        for label, raw in zip(wb, A7III_WB):                  # every listed choice round-trips
            await cam.set_setting("white_balance", label)
            assert WIDGETS["whitebalance"].value == raw and cam.state.settings["white_balance"] == label
        # a camera that really doesn't change still says so
        LOCKED.add("whitebalance")
        monkeypatch.setattr(gphoto2_usb, "READBACK_WAIT", 0.3)
        with pytest.raises(CameraError, match="didn't change white balance"):
            await cam.set_setting("white_balance", "Shade")
    finally:
        await cam.stop()


async def test_gphoto2_kelvin_switches_mode_and_snaps(monkeypatch):
    install_fake_gphoto2(monkeypatch)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected)
        k = cam.state.get_extra("kelvin")
        assert k["readonly"] is False and k["value"] is None   # usable, but not in use while on Auto
        assert cam.kelvin_range() == (2500.0, 9900.0, 100.0)
        assert await cam.set_setting("kelvin", "4500") is None
        assert WIDGETS["whitebalance"].value == "Choose Color Temperature"
        assert WIDGETS["colortemperature"].value == 4500.0
        assert cam.state.settings["white_balance"] == "Kelvin" and cam.state.get_extra("kelvin")["value"] == "4500"
        assert await cam.set_setting("kelvin", "4550") == "Nearest supported: 4600K"
        assert WIDGETS["colortemperature"].value == 4600.0
        assert await cam.set_setting("kelvin", "20000") == "Nearest supported: 9900K"
    finally:
        await cam.stop()


async def test_relay_kelvin_and_note(monkeypatch, unused_tcp_port):
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.get_extra("kelvin"))
        assert cam.kelvin_range() == (2500.0, 9900.0, 100.0)
        assert await cam.set_setting("kelvin", "5250") == "Nearest supported: 5300K"
        assert WIDGETS["colortemperature"].value == 5300.0 and cam.state.settings["white_balance"] == "Kelvin"
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_gphoto2_card_space(monkeypatch):
    """Free space from PTP storage info, turned into minutes at the default 100 Mbit/s (the A7 III
    doesn't say its bitrate). A camera that lists no storage (A7 III in PC Remote) shows nothing."""
    install_fake_gphoto2(monkeypatch)
    info = types.SimpleNamespace(fields=(1 << 6) | (1 << 7) | (1 << 8), type=4,
                                 freekbytes=int(45e9 / 1024), capacitykbytes=int(64e9 / 1024), freeimages=2100)
    monkeypatch.setattr(FakeCamera, "get_storageinfo", lambda self: [info], raising=False)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.storage)
        c = cam.state.storage
        assert c["approx"] and c["bitrate_mbps"] == 100 and c["free_gb"] == 45.0 and c["total_gb"] == 64.0
        assert c["minutes"] == 60.0 and c["shots"] == 2100
    finally:
        await cam.stop()

    install_fake_gphoto2(monkeypatch)
    monkeypatch.setattr(FakeCamera, "get_storageinfo", lambda self: [], raising=False)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.storage)
        assert cam.state.storage["minutes"] is None and cam.state.storage["level"] is None
        assert "USB" in cam.state.storage["note"]
    finally:
        await cam.stop()
