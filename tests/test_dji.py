"""The DJI Osmo driver against stand-ins for the camera's Bluetooth and Wi-Fi sides.

A real H.264 stream is encoded here and fed through the real decoder, so the picture path
(video in, JPEG out) is the one a camera uses. The camera's own messages are built to the
layouts camlink parses.
"""
import asyncio
import threading
import time
from fractions import Fraction

import pytest

av = pytest.importorskip("av")
pytest.importorskip("bleak")

from multicam.cameras import dji_osmo  # noqa: E402
from multicam.cameras.dji_osmo import DjiOsmoCamera  # noqa: E402
from multicam.vendor.camlink import camera as osmo  # noqa: E402
from multicam.vendor.camlink.duml import Message  # noqa: E402


def h264_frames(n=40, size=(320, 180)):
    enc = av.CodecContext.create("libx264", "w")
    enc.width, enc.height = size
    enc.pix_fmt = "yuv420p"
    enc.time_base = Fraction(1, 30)
    enc.options = {"tune": "zerolatency", "preset": "ultrafast", "x264-params": "keyint=10:repeat-headers=1"}
    out = []
    for i in range(n):
        frame = av.VideoFrame(size[0], size[1], "yuv420p")
        for plane, value in zip(frame.planes, (40 + i * 4, 128, 128)):
            plane.update(bytes([value % 256]) * plane.buffer_size)
        frame.pts = i
        out += [bytes(p) for p in enc.encode(frame)]
    return out


class FakeLink:
    instances = []

    def __init__(self):
        self.disconnected = asyncio.Event()
        self.on_stage = None
        self.address, self.name, self.ssid, self.password = "AA:BB:CC:DD:EE:FF", "OsmoNano-1234", "OsmoNano-1234", "pw"
        self.advert = {"model_id": 0x19, "model": "Osmo Nano"}
        self.joined, self.own_wifi, self.closed = [], 0, 0
        FakeLink.instances.append(self)

    async def connect(self, address, approve_timeout=90):
        self.on_stage("approve")
        await asyncio.sleep(0.05)

    async def join_network(self, ssid, password, progress=None):
        self.joined.append((ssid, password))
        return True

    async def use_own_wifi(self):
        self.own_wifi += 1
        return True

    async def close(self):
        self.closed += 1


class FakeSession:
    """Stands in for camlink's Datalink: plays video and answers commands like an Osmo Nano."""
    frames_h264 = None
    sent = []
    exposure = {"mode": 0x01, "iso": 0, "shutter": 0x8032, "wb": (0, 56)}
    silent = False
    wb_auto_needs_zero = False
    wb_stuck = ev_stuck = False
    iso_table = None          # an Action 5 Pro lists its ISOs only in manual: b"" in auto
    format = {"mode": 1, "res": 0x10, "fps": 2, "colour": 0, 8: 1, 9: 1, 0x46: 2}

    def __init__(self, port, host, on_video, on_message, liveview, topics):
        self.host, self.on_video, self.on_message, self.liveview = host, on_video, on_message, liveview
        self.ready, self.stopped = threading.Event(), threading.Event()
        self.last_video, self.frames, self.damaged = 0.0, None, False

    def push(self, cmd_set, cmd_id, payload, flags=0x00):
        self.on_message(Message(1, 2, 0, flags, cmd_set, cmd_id, payload))

    def topic(self, name, table, capability=True):
        data = b"\x01" + len(table).to_bytes(2, "little") + table if capability else table
        self.push(0x00, 0x99, bytes(11) + len(name).to_bytes(2, "little") + name.encode() + bytes(6)
                  + len(data).to_bytes(2, "little") + data)

    def tables(self):
        """What an Osmo Nano publishes about its current mode."""
        slow = self.format["mode"] == 0x00
        formats = [(0x10, 7), (0x0A, 8)] if slow else [(0x10, 2), (0x10, 6), (0x67, 2), (0x67, 5), (0x0A, 2)]
        self.topic("camcap_base", bytes((5, 1, 0, 0x0A, 2, 0x28)))
        self.topic("camcap_video_format", bytes((len(formats),)) + b"".join(bytes((r, f, 0)) for r, f in formats))
        self.topic("camcap_fov", bytes((3, 2, 1, 5)))
        self.topic("camcap_eis", bytes((0,)) if slow else bytes((2, 0, 1)))
        self.topic("camcap_color_mode", bytes((3, 0, 0x3F, 0x3D)))
        if self.iso_table is not None:
            self.topic("camcap_iso", bytes((0, len(self.iso_table))) + self.iso_table)
        self.exposure_topic()
        self.topic("cam_image_effect", bytes((0, 0, self.format["colour"])), capability=False)

    def exposure_topic(self):
        """What the camera says of its exposure: compensation at [6], in thirds of a stop from 0x10."""
        data = bytearray(24)
        data[6] = data[15] = 0x10
        data[6] = self.exposure.get("ev", 0x10)
        self.topic("cam_expo_param", bytes(data), capability=False)

    def status(self, recording=False, mode=None):
        mode = self.format["mode"] if mode is None else mode
        p = bytearray(58)
        p[0] = 0x80 if recording else 0
        p[57] = mode
        self.push(0x02, 0x80, bytes(p))

    def send(self, cmd_set, cmd_id, payload=b""):
        e, f = self.exposure, self.format
        FakeSession.sent.append((cmd_id, payload))
        reply = b"\x00"
        if cmd_id == 0x1F:
            reply = bytes((0, e["mode"]))
        elif cmd_id == 0x2B:
            reply = bytes((0, e["iso"] if e["mode"] == 4 else 0))
        elif cmd_id == 0x29:
            reply = b"\xe3" if e["mode"] != 4 else bytes((0, 1)) + (e["shutter"] & 0xFFFF).to_bytes(2, "little") + bytes(3)
        elif cmd_id == 0x2D:
            reply = bytes((0, e["wb"][0], e["wb"][1], 0, 0))
        elif cmd_id == 0x1E:
            e["mode"] = payload[0]
        elif cmd_id == 0x2A:
            reply = b"\xe3" if e["mode"] != 4 else b"\x00"
            if e["mode"] == 4:
                e["iso"] = payload[0]
        elif cmd_id == 0x2E:
            reply = b"\xe3" if e["mode"] == 4 else b"\x00"
            if e["mode"] != 4 and not FakeSession.ev_stuck:
                e["ev"] = payload[0]
                threading.Timer(0.05, self.exposure_topic).start()
        elif cmd_id == 0x28:
            e["shutter"] = int.from_bytes(payload[1:3], "little")
        elif cmd_id == 0x2C:
            # like a camera that keeps its colour temperature mode unless Auto comes with no old value
            if not (FakeSession.wb_auto_needs_zero and payload[0] == 0 and payload[1]) and not FakeSession.wb_stuck:
                e["wb"] = (payload[0], payload[1])
        elif cmd_id == 0x19:
            reply = bytes((0, f["res"], f["fps"], 0, 0, 0))
        elif cmd_id == 0x18:
            if payload[0] in (0x67, 0x5F, 0x0C) and f[0x46] != 1:
                reply = b"\xe3"                       # 4:3 needs the aspect set first
            else:
                f["res"], f["fps"] = payload[0], payload[1]
        elif cmd_id == 0x8E and payload[:2] == b"\x00\x01":
            reply = b"\x00\x00\x01" + payload[2:4] + bytes((1, f[payload[2]]))
        elif cmd_id == 0x8E:
            f[payload[2]] = payload[5]
        elif cmd_id == 0xE1:
            f["mode"] = payload[0]
            f["res"], f["fps"] = (0x10, 7) if payload[0] == 0 else (0x10, 2)
            threading.Timer(0.05, self.tables).start()
        elif cmd_id == 0x42:
            f["colour"] = payload[0]
        elif cmd_id == 0x02:
            self.recording = payload == b"\x01"
        threading.Timer(0.01, self.push, (cmd_set, cmd_id, reply, 0x80)).start()

    def run(self):
        self.ready.set()
        self.tables()
        self.recording = False
        battery = bytearray(21)
        battery[20] = 64
        i, due = 0, time.monotonic()
        while not self.stopped.is_set():
            if not FakeSession.silent:
                self.last_video = time.monotonic()
                self.on_video(self.frames_h264[i % len(self.frames_h264)], 0.0)
                i += 1
            self.status(self.recording)
            self.push(0x0D, 0x02, bytes(battery))
            due = max(due + 1 / 30, time.monotonic() - 0.2)       # 30 a second by the clock: a busy computer oversleeps, and catches up
            time.sleep(max(0.0, due - time.monotonic()))

    def stop(self):
        self.stopped.set()

    def request_keyframe(self):
        pass

    def summary(self):
        return "fake"


@pytest.fixture
def fake_camera(monkeypatch):
    lib = dji_osmo.load_library()
    FakeLink.instances.clear()
    FakeSession.sent = []
    FakeSession.silent = False
    FakeSession.exposure = {"mode": 0x01, "iso": 0, "shutter": 0x8032, "wb": (0, 56)}
    FakeSession.format = {"mode": 1, "res": 0x10, "fps": 2, "colour": 0, 8: 1, 9: 1, 0x46: 2}
    FakeSession.frames_h264 = FakeSession.frames_h264 or h264_frames()
    found = {"calls": 0}

    def find_camera(identity, hint, port, skip, keep_going):
        found["calls"] += 1
        return "192.168.1.77" if FakeLink.instances[-1].joined else None

    moved = []
    monkeypatch.setattr(lib.ble, "BleLink", FakeLink)
    monkeypatch.setattr(lib.datalink, "Datalink", FakeSession)
    monkeypatch.setattr(lib.datalink, "poke", lambda host: None)
    monkeypatch.setattr(lib.lan, "find_camera", find_camera)
    monkeypatch.setattr(lib.wifi, "on_camera_network", lambda ssid: False)
    monkeypatch.setattr(lib.wifi, "current_network", lambda: "Home")
    monkeypatch.setattr(lib.wifi, "join", lambda ssid, password, timeout: moved.append(ssid))
    monkeypatch.setattr(lib.wifi, "restore", lambda profile: moved.append(f"back to {profile}"))
    monkeypatch.setattr(dji_osmo.asyncio, "sleep", _fast_sleep(asyncio.sleep))
    # the software path, also when the tests run on a Pi 4 that has the hardware one
    monkeypatch.setattr(dji_osmo.hwdecode, "hardware_encoder", lambda: None)
    return SimpleNamespace(moved=moved, found=found)


from types import SimpleNamespace  # noqa: E402


def _fast_sleep(real):
    async def sleep(seconds):
        await real(min(seconds, 0.2))
    return sleep


async def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.05)


async def test_nano_on_shared_wifi(fake_camera):
    cam = DjiOsmoCamera("d1", "Nano", {"network": "Home", "password": "secret"})
    notes = []
    cam.add_listener(lambda c: notes.append(c.state.note))
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 3 and cam.state.settings.get("iso"))
        assert cam.frames.latest[:2] == b"\xff\xd8" and (cam.state.width, cam.state.height) == (320, 180)
        assert "Approve the connection on the camera's screen" in notes
        link = FakeLink.instances[0]
        assert link.joined == [("Home", "secret")] and cam.options["host"] == "192.168.1.77"
        assert cam.options["address"] == "AA:BB:CC:DD:EE:FF" and cam.state.model == "Osmo Nano"
        assert "password" not in cam.to_dict()["options"]
        assert cam.state.battery == 64 and fake_camera.moved == []
        # starts in auto exposure
        exposure = {k: cam.state.settings[k] for k in ("iso", "shutter", "white_balance")}
        assert exposure == {"iso": "AUTO", "shutter": "AUTO", "white_balance": "Auto"}
        assert "aperture" not in cam.state.options and "1/50" in cam.state.options["shutter"]
        # picking an ISO switches the camera to manual first
        await cam.set_setting("iso", "800")
        assert (0x1E, bytes((4, 0))) in FakeSession.sent and (0x2A, bytes((6,))) in FakeSession.sent
        assert cam.state.settings["iso"] == "800" and cam.state.settings["shutter"] == "1/50"
        await cam.set_setting("shutter", "1/100")
        assert cam.state.settings["shutter"] == "1/100"
        await cam.set_setting("white_balance", "5600K")
        assert cam.state.settings["white_balance"] == "5600K"
        with pytest.raises(dji_osmo.CameraError):
            await cam.set_setting("aperture", "F2.8")
        await cam.set_setting("iso", "AUTO")
        assert cam.state.settings["iso"] == "AUTO" and cam.state.settings["shutter"] == "AUTO"
        await cam.set_recording(True)
        assert (0x02, b"\x01") in FakeSession.sent
        await wait_for(lambda: cam.state.recording)
        await cam.set_recording(False)
        await wait_for(lambda: not cam.state.recording)
    finally:
        await cam.stop()
    assert link.own_wifi == 1 and link.closed == 1   # camera handed back to its own Wi-Fi


async def test_nano_recording_settings(fake_camera):
    cam = DjiOsmoCamera("d4", "Nano", {})
    cam.start()
    s = cam.state
    try:
        await wait_for(lambda: s.connected and s.settings.get("colour"))
        assert {k: s.settings[k] for k in dji_osmo.FORMAT_KEYS} == {
            "mode": "Video", "resolution": "4K 16:9", "frame_rate": "25 fps", "field_of_view": "Wide",
            "stabilisation": "RockSteady", "colour": "Normal"}
        assert s.options["frame_rate"] == ["25 fps", "60 fps"]
        assert s.options["field_of_view"] == ["Standard", "Wide", "Natural Wide"]
        await cam.set_setting("frame_rate", "60 fps")
        assert s.settings["frame_rate"] == "60 fps"
        # 4K 4:3 can't do 60: the aspect is set first, and the closest frame rate is used
        await cam.set_setting("resolution", "4K 4:3")
        assert s.settings["resolution"] == "4K 4:3" and s.settings["frame_rate"] == "50 fps"
        await cam.set_setting("resolution", "4K 16:9")
        assert FakeSession.format[0x46] == 2
        await cam.set_setting("field_of_view", "Standard")
        await cam.set_setting("stabilisation", "Off")
        await cam.set_setting("colour", "D-Log M")
        assert (s.settings["field_of_view"], s.settings["stabilisation"], s.settings["colour"]) == ("Standard", "Off", "D-Log M")
        with pytest.raises(dji_osmo.CameraError):
            await cam.set_setting("resolution", "8K")
        # slow-mo has its own formats, and no stabilisation to choose
        await cam.set_setting("mode", "Slow-mo")
        assert s.settings["mode"] == "Slow-mo" and s.settings["frame_rate"] == "120 fps"
        assert s.options["resolution"] == ["4K 16:9", "1080p 16:9"] and "stabilisation" not in s.settings
        await cam.set_setting("resolution", "1080p 16:9")
        assert (0x18, bytes((0x0A, 8, 0, 0, 8))) in FakeSession.sent
        await cam.set_recording(True)
        with pytest.raises(dji_osmo.CameraError, match="Stop recording"):
            await cam.set_setting("mode", "Video")
        assert s.connected
    finally:
        await cam.stop()


def test_nano_is_told_the_app_is_there(monkeypatch):
    """Without this the camera counts down its idle timer and powers off."""
    from multicam.vendor.camlink import datalink
    monkeypatch.setattr(datalink, "PRESENCE_INTERVAL", 0.01)
    link = datalink.Datalink(liveview="nano")
    sent = []
    monkeypatch.setattr(link, "_handshake", lambda: None)
    monkeypatch.setattr(link, "_start_live_view", lambda: None)
    monkeypatch.setattr(link, "_ack_loop", lambda: None)
    monkeypatch.setattr(link, "_receive", lambda: time.sleep(0.2))
    monkeypatch.setattr(link, "send", lambda *a: sent.append(a[:2]))
    link.run()
    assert sent.count((0x00, 0x88)) >= 3


async def test_nano_on_its_own_wifi_and_stalled_picture(fake_camera):
    cam = DjiOsmoCamera("d2", "Nano", {})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 3)
        assert fake_camera.moved == ["OsmoNano-1234"] and FakeLink.instances[0].joined == []
        # the video stops: the picture is kept, the camera shows as reconnecting, then it comes back
        FakeSession.silent = True
        await wait_for(lambda: not cam.state.connected, 15)
        assert cam.to_dict()["state"]["has_frame"]
        FakeSession.silent = False
        await wait_for(lambda: cam.state.connected, 15)
        assert len(FakeLink.instances) == 1   # same Bluetooth link, no new pairing
    finally:
        await cam.stop()
    assert fake_camera.moved == ["OsmoNano-1234", "back to Home"] and FakeLink.instances[0].own_wifi == 0


async def test_says_what_is_missing(monkeypatch):
    def missing():
        raise dji_osmo.CameraError(dji_osmo.MISSING_PARTS)
    monkeypatch.setattr(dji_osmo, "load_library", missing)
    cam = DjiOsmoCamera("d3", "Nano", {})
    cam.start()
    try:
        await wait_for(lambda: cam.state.error)
        assert "bleak and av" in cam.state.error
    finally:
        await cam.stop()


async def test_white_balance_any_kelvin_and_auto(fake_camera, monkeypatch):
    monkeypatch.setattr(dji_osmo, "WB_CONFIRM", 0.3)
    monkeypatch.setattr(FakeSession, "exposure", {"mode": 0x01, "iso": 0, "shutter": 0x8032, "wb": (0, 56)})
    cam = DjiOsmoCamera("d1", "Nano", {"network": "Home", "password": "secret"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.settings.get("white_balance"))
        kelvin = cam.state.get_extra("kelvin")
        assert kelvin["type"] == "range" and (kelvin["min"], kelvin["max"], kelvin["step"]) == (2000, 10000, 100)
        assert cam.kelvin_range() == (2000.0, 10000.0, 100.0)
        # any value in 100 K steps, not just the quick picks in the list
        assert await cam.set_setting("kelvin", "4500") is None
        assert cam.state.settings["white_balance"] == "4500K" and "4500K" in cam.state.options["white_balance"]
        assert cam.state.get_extra("kelvin")["value"] == "4500"
        assert await cam.set_setting("white_balance", "4500K") is None
        # a value the camera can't take exactly is snapped, and the app says so
        assert await cam.set_setting("kelvin", "4550") == "Nearest supported: 4600K"
        assert cam.state.settings["white_balance"] == "4600K"
        assert await cam.set_setting("kelvin", "12000") == "Nearest supported: 10000K"
        # Auto works even on a camera that ignores Auto while an old colour temperature is sent with it
        monkeypatch.setattr(FakeSession, "wb_auto_needs_zero", True)
        await cam.set_setting("white_balance", "Auto")
        assert cam.state.settings["white_balance"] == "Auto"
        assert cam.state.get_extra("kelvin")["value"] is None
        # and a camera that won't change says so instead of failing silently
        await cam.set_setting("kelvin", "5000")
        monkeypatch.setattr(FakeSession, "wb_stuck", True)
        with pytest.raises(dji_osmo.CameraError, match="stayed on 5000K"):
            await cam.set_setting("white_balance", "Auto")
        assert cam.state.settings["white_balance"] == "5000K"
    finally:
        await cam.stop()


def test_camera_reports_its_kelvin_range():
    from multicam.vendor.camlink import camera as osmo
    table = bytes((20, 0, 100, 0))
    assert osmo.parse_capability("camcap_wb", b"\x01" + len(table).to_bytes(2, "little") + table) == (2000, 10000)


def picture_row(cam):
    return next((e["value"] for e in cam.state.extra if e["key"] == dji_osmo.PICTURE_KEY), None)


async def test_software_path_is_shown(fake_camera):
    cam = DjiOsmoCamera("d5", "Nano", {})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 3)
        assert picture_row(cam) == "Software" and cam.frames.latest[:2] == b"\xff\xd8"
    finally:
        await cam.stop()


async def test_pi_hardware_path(fake_camera, monkeypatch):
    """On a Pi 4 the JPEGs come from the GStreamer pipeline (a fake here), at the preview's size."""
    from test_hwdecode import FakeProc

    procs = []

    def spawn(command):
        procs.append(FakeProc(command))
        return procs[-1]

    monkeypatch.setattr(dji_osmo.hwdecode, "hardware_encoder", lambda: "v4l2video31jpegenc")
    monkeypatch.setattr(dji_osmo.hwdecode, "spawn_pipeline", spawn)
    cam = DjiOsmoCamera("d6", "Nano", {})
    await cam.set_preview("preview_quality", "Light")
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 3)
        assert picture_row(cam) == "Pi hardware"
        assert "video/x-raw,width=160,height=90" in procs[0].command
        assert "extra-controls=c,compression_quality=85" in procs[0].command
        assert (cam.state.width, cam.state.height) == (320, 180)      # the camera's own size
        assert cam.preview.frame_size == (160, 90)
        seq, fed, start = cam.frames.seq, len(procs[0].got), time.monotonic()
        await wait_for(lambda: time.monotonic() - start > 1.5)   # (asyncio.sleep is shortened here)
        span = time.monotonic() - start
        rate_in, rate_out = (len(procs[0].got) - fed) / span, (cam.frames.seq - seq) / span
        # Capped at Light's 15. No lower limit here: a busy computer gets the pretend camera's pictures
        # in bunches, and the cap rightly lets one of each bunch through (its rate: the next test).
        assert rate_in > 20 and 0 < rate_out <= 16
        await cam.set_preview("preview_quality", "Balanced")
        await wait_for(lambda: len(procs) == 2)
        assert "video/x-raw,width=320,height=180" in procs[1].command
        assert "extra-controls=c,compression_quality=70" in procs[1].command
    finally:
        await cam.stop()


async def test_the_preview_quality_caps_the_frame_rate():
    """By a made-up clock, 30 pictures a second in: Light shows 15 of them, Camera max every one."""
    cam = DjiOsmoCamera("d8", "Nano", {})

    def shown(start):
        count = 0
        for i in range(60):
            now = start + i / 30
            if cam._paced(now):
                cam._last_jpeg = now
                count += 1
        return count / 2

    await cam.set_preview("preview_quality", "Light")
    assert 14 <= shown(1000.0) <= 16
    await cam.set_preview("preview_fps", "Camera max")
    assert shown(2000.0) == 30


async def test_a_failed_pairing_is_not_reused(fake_camera, monkeypatch):
    """The camera answers "pair again in a moment": that half-made link (connected, but with no Wi-Fi
    identity) is dropped and the next try pairs again, rather than looking for a camera called None."""
    lib = dji_osmo.load_library()

    class PairLater(FakeLink):
        fails = 1

        def __init__(self):
            super().__init__()
            self.ssid = self.password = None

        async def connect(self, address, approve_timeout=90):
            self.on_stage("connecting")
            if PairLater.fails:
                PairLater.fails -= 1
                raise RuntimeError("The camera asked to pair again in a moment")
            self.ssid, self.password = "OsmoNano-1234", "pw"

    def find_camera(identity, hint, port, skip, keep_going):
        return "192.168.1.77" if identity == "OsmoNano-1234" else None

    monkeypatch.setattr(lib.ble, "BleLink", PairLater)
    monkeypatch.setattr(lib.lan, "find_camera", find_camera)
    cam = DjiOsmoCamera("d7", "Nano", {"network": "Home", "password": "secret"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 3, 15)
        first, second = FakeLink.instances
        assert first.closed == 1 and second.ssid == "OsmoNano-1234" and second.joined == []
    finally:
        await cam.stop()


async def test_turned_off_there_is_no_bluetooth_at_all(fake_camera, monkeypatch):
    """Off while it is searching, and off while it is connected: no scan or link is made after either."""
    from multicam.manager import CameraManager

    mgr = CameraManager(None)
    mgr.config["cameras"] = [{"id": "n", "name": "Nano", "driver": "dji_osmo", "options": {"network": "Home", "password": "x"}}]
    mgr.load()
    cam = mgr.cameras[0]
    searching = asyncio.Event()

    async def search(self, address, approve_timeout=90):
        searching.set()
        await asyncio.Event().wait()      # as when the camera isn't there

    with monkeypatch.context() as m:
        m.setattr(FakeLink, "connect", search)
        cam.start()
        await asyncio.wait_for(searching.wait(), 5)
        links = len(FakeLink.instances)
        await asyncio.wait_for(mgr.set_enabled("n", False), 5)
        assert FakeLink.instances[-1].closed and cam._link is None
        await asyncio.sleep(0.5)
        assert len(FakeLink.instances) == links

    await mgr.set_enabled("n", True)
    await wait_for(lambda: cam.state.connected)
    links = len(FakeLink.instances)
    await asyncio.wait_for(mgr.set_enabled("n", False), 5)
    assert FakeLink.instances[-1].closed and FakeLink.instances[-1].own_wifi == 1
    await asyncio.sleep(0.5)
    assert len(FakeLink.instances) == links and cam._session is None and not cam.state.connected


async def test_iso_can_be_chosen_from_auto(fake_camera, monkeypatch):
    """An Action 5 Pro lists no ISO while its exposure is automatic. The list is still there to choose from."""
    monkeypatch.setattr(FakeSession, "iso_table", b"")
    cam = DjiOsmoCamera("d8", "Action", {})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.settings.get("iso") and "camcap_iso" in cam._caps)
        await wait_for(lambda: cam.state.settings.get("mode"))
        await asyncio.to_thread(cam._read_settings)
        assert cam._caps["camcap_iso"] == [] and cam.state.settings["iso"] == "AUTO"
        assert cam.state.options["iso"][:4] == ["AUTO", "100", "200", "400"]
        await cam.set_setting("iso", "800")
        assert cam.state.settings["iso"] == "800"
    finally:
        await cam.stop()


async def test_exposure_compensation(fake_camera, monkeypatch):
    """Brighter or darker in auto exposure, read back from the camera; locked, with the reason, in manual."""
    monkeypatch.setattr(dji_osmo, "EV_CONFIRM", 0.4)
    cam = DjiOsmoCamera("d9", "Action", {})
    cam.start()
    ev = lambda: cam.state.get_extra("exposure_comp")  # noqa: E731
    try:
        await wait_for(lambda: cam.state.connected and ev() and ev()["value"] == "0")
        assert ev()["options"][0] == "-3.0" and ev()["options"][-1] == "+3.0" and "-0.7" in ev()["options"]
        assert not ev()["readonly"]
        await cam.set_setting("exposure_comp", "+1.3")
        assert (0x2E, bytes((0x14,))) in FakeSession.sent and ev()["value"] == "+1.3"
        await cam.set_setting("exposure_comp", "-0.7")
        assert ev()["value"] == "-0.7"
        with pytest.raises(dji_osmo.CameraError, match="isn't available"):
            await cam.set_setting("exposure_comp", "+9")
        monkeypatch.setattr(FakeSession, "ev_stuck", True)
        with pytest.raises(dji_osmo.CameraError, match="still -0.7"):
            await cam.set_setting("exposure_comp", "0")
        await cam.set_setting("iso", "800")
        assert ev()["readonly"] and "auto exposure" in ev()["hint"]
        with pytest.raises(dji_osmo.CameraError, match="only works in auto"):
            await cam.set_setting("exposure_comp", "0")
    finally:
        await cam.stop()


async def test_says_that_metering_is_not_offered(fake_camera):
    """No metering command is known for these cameras, so the page says so."""
    cam = DjiOsmoCamera("d10", "Action", {})
    cam.start()
    try:
        await wait_for(lambda: cam.state.get_extra("metering"))
        assert cam.state.get_extra("metering")["type"] == "text" and "no metering choice" in cam.state.get_extra("metering")["hint"]
    finally:
        await cam.stop()


async def test_wifi_password_is_remembered_for_the_next_camera(tmp_path, monkeypatch):
    """The next camera on a network joins with the password given for the last one. Pages only get the network's name."""
    from multicam.manager import CameraManager
    monkeypatch.setattr(DjiOsmoCamera, "start", lambda self: None)
    m = CameraManager(tmp_path / "config.json")
    first = await m.add({"driver": "dji_osmo", "name": "One", "options": {"network": "Home", "password": " se cret "}})
    second = await m.add({"driver": "dji_osmo", "name": "Two", "options": {"network": "Home"}})
    other = await m.add({"driver": "dji_osmo", "name": "Three", "options": {"network": "Away"}})
    typed = await m.add({"driver": "dji_osmo", "name": "Four", "options": {"network": "Home", "password": "new"}})
    fake = await m.add({"driver": "simulated", "name": "Fake", "options": {"network": "Home"}})
    assert first.options["password"] == second.options["password"] == " se cret "
    assert "password" not in other.options and typed.options["password"] == "new" and "password" not in fake.options
    assert list(m.known_wifi()) == ["Home"]
    assert all("password" not in c.to_dict()["options"] for c in m.cameras)
    # moved to a network that is known: that one's password, not the old network's
    other.options["password"] = "away"
    await m.update(second.id, options={"network": "Away", "password": ""})
    assert second.options["password"] == "away"
