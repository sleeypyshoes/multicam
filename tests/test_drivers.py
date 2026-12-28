"""End-to-end driver tests against fake cameras (no hardware needed)."""
import asyncio
import sys
from pathlib import Path

import pytest
from aiohttp import web

from multicam.cameras import sony_crsdk, sony_remote_api
from multicam.cameras.base import CameraError
from multicam.cameras.simulated import SimulatedCamera
from multicam.cameras.sony_crsdk import SonyCrSdkCamera
from multicam.cameras.sony_remote_api import SonyRemoteApiCamera
from tools import fake_sony_remote_api
from tools.fake_sony_remote_api import make_app as fake_a7iii

ROOT = Path(__file__).resolve().parents[1]


async def wait_for(cond, timeout=8.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.05)


async def test_simulated_camera():
    cam = SimulatedCamera("sim0", "Test", {"width": 320, "height": 180})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.latest)
        assert cam.frames.latest[:2] == b"\xff\xd8"
        await cam.set_setting("iso", "1600")
        assert cam.state.settings["iso"] == "1600"
        await cam.set_recording(True)
        assert cam.state.recording
    finally:
        await cam.stop()


async def test_simulated_camera_quick_controls():
    """The extra settings the tile strip uses: EV, focus mode, one-shot AF and a typed Kelvin."""
    cam = SimulatedCamera("sim0", "Test", {"width": 320, "height": 180})
    extra = lambda key: cam.state.get_extra(key)
    assert extra("exposure_comp")["value"] == "0" and "+1.0" in extra("exposure_comp")["options"]
    assert extra("focus_mode")["options"][0] == "Manual"
    assert extra("autofocus")["type"] == "button"
    await cam.set_setting("exposure_comp", "+1.0")
    assert extra("exposure_comp")["value"] == "+1.0"
    await cam.set_setting("focus_mode", "Manual")
    with pytest.raises(CameraError, match="manual focus"):
        await cam.set_setting("autofocus", "Focus now")
    await cam.set_setting("focus_mode", "AF-C")
    await cam.set_setting("autofocus", "Focus now")
    assert await cam.set_setting("kelvin", "4550") == "Nearest supported: 4600K"
    assert cam.state.settings["white_balance"] == "Kelvin" and extra("kelvin")["value"] == "4600"
    await cam.set_setting("white_balance", "Auto")
    assert extra("kelvin")["value"] is None   # not in use
    with pytest.raises(CameraError):
        await cam.set_setting("exposure_comp", "+9")
    # the preview settings are still there beside them
    assert extra("preview_quality") is not None


async def test_sony_remote_api_against_fake_a7iii(unused_tcp_port):
    runner = web.AppRunner(fake_a7iii())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", unused_tcp_port)
    await site.start()
    cam = SonyRemoteApiCamera("a7iii", "A7 III", {"endpoint": f"http://127.0.0.1:{unused_tcp_port}/sony"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert cam.frames.latest[:2] == b"\xff\xd8"
        assert cam.state.settings["iso"] == "800"
        assert "F2.8" in cam.state.options["aperture"]
        assert cam.state.settings["white_balance"] == "Auto"
        await cam.set_setting("iso", "1600")
        await cam.set_setting("white_balance", "Tungsten")
        await cam.set_setting("aperture", "F5.6")
        await cam.set_recording(True)
        await wait_for(lambda: cam.state.battery == 75)
        assert cam.state.recording
        assert cam.state.settings["iso"] == "1600"
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_a7iii_quiet_spells_do_not_drop_the_picture(unused_tcp_port, monkeypatch):
    """The real A7 III answers a quiet getEvent with error 2. That used to cut the live view."""
    monkeypatch.setattr(fake_sony_remote_api, "EVENT_TIMEOUT", 0.2)
    monkeypatch.setattr(fake_sony_remote_api, "REFUSED", {"getAvailableShutterSpeed"})
    monkeypatch.setattr(SonyRemoteApiCamera, "SETTINGS_RETRY", 0.3)
    runner = web.AppRunner(fake_a7iii())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    cam = SonyRemoteApiCamera("a7iii", "A7 III", {"endpoint": f"http://127.0.0.1:{unused_tcp_port}/sony"})
    links = []
    cam.add_listener(lambda c: links.append(c.state.connected))
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        links.clear()
        before = cam.frames.seq
        await asyncio.sleep(1.5)  # about seven timeouts
        assert all(links) and cam.state.connected and cam.state.error is None
        assert cam.frames.seq > before + 10
        # still hears about changes afterwards
        fake_sony_remote_api.STATE["iso"] = "3200"
        fake_sony_remote_api.changed.set()
        await wait_for(lambda: cam.state.settings["iso"] == "3200")
        # and picks up choices the camera refused at first
        cam.state.options.pop("shutter", None)
        fake_sony_remote_api.REFUSED.clear()
        await wait_for(lambda: cam.state.options.get("shutter"))
    finally:
        fake_sony_remote_api.STATE["iso"] = "800"
        await cam.stop()
        await runner.cleanup()


async def test_dropout_keeps_last_frame_and_reconnects_fast():
    cam = SimulatedCamera("sim0", "Test", {"width": 320, "height": 180, "drop_after": 0.6})
    cam.start()
    loop = asyncio.get_running_loop()
    try:
        for _ in range(3):  # the wait must not grow from one dropout to the next
            await wait_for(lambda: cam.state.connected)
            await cam.set_recording(True)
            await wait_for(lambda: not cam.state.connected)
            dropped = loop.time()
            assert cam.to_dict()["state"]["has_frame"] and cam.frames.latest
            assert cam.state.recording  # losing the link doesn't stop the camera
            await wait_for(lambda: cam.state.connected)
            assert loop.time() - dropped < 1.0
    finally:
        await cam.stop()


async def test_sony_crsdk_against_fake_bridge():
    bridge = str(ROOT / "tools" / "fake_crsdk_bridge.py")
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": bridge, "ip": "10.0.0.5"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2 and cam.state.options.get("iso"))
        assert cam.state.model == "ILCE-7M4 (fake)"
        assert cam.state.settings["shutter"] == "1/50"
        assert cam.state.settings["aperture"] == "F4.0"
        assert cam.state.battery == 76
        await cam.set_setting("iso", "AUTO")
        await cam.set_setting("white_balance", "Tungsten")
        await cam.set_recording(True)
        await wait_for(lambda: cam.state.recording and cam.state.settings["iso"] == "AUTO")
    finally:
        await cam.stop()


async def test_crsdk_reconnects_after_the_camera_goes():
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": str(ROOT / "tools" / "fake_crsdk_bridge.py"), "ip": "10.0.0.5"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        first = cam._proc
        cam._handle_event({"event": "disconnected", "reason": "Camera disconnected"})
        await wait_for(lambda: not cam.state.connected)
        assert cam.to_dict()["state"]["has_frame"]
        await wait_for(lambda: cam.state.connected and cam._proc is not first)
        seq = cam.frames.seq
        await wait_for(lambda: cam.frames.seq > seq + 2)
    finally:
        await cam.stop()


async def test_crsdk_says_another_device_may_have_the_camera():
    """An A7 IV that the Pi had answered the laptop with 0x8202, and the old helper blamed the login."""
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": str(ROOT / "tools" / "fake_crsdk_bridge.py"), "ip": "10.0.0.9"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.error is not None)
        assert "already be connected to another device" in cam.state.error and "0x8202" in cam.state.error
        assert "login" not in cam.state.error
        assert not cam.state.connected
    finally:
        await cam.stop()


async def test_crsdk_reports_missing_bridge(monkeypatch):
    # a real helper may be built on this computer, so pretend there isn't one
    monkeypatch.setattr(sony_crsdk, "find_bridge", lambda explicit=None: None)
    cam = SonyCrSdkCamera("x", "X", {"bridge": "/nonexistent"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.error is not None)
        assert "docs/sony-sdk.md" in cam.state.error
    finally:
        await cam.stop()


def test_finds_bridge_in_home_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("MULTICAM_CRSDK_BRIDGE", raising=False)
    monkeypatch.setattr(sony_crsdk.Path, "home", lambda: tmp_path)
    exe = tmp_path / ".multicam" / "bridge" / (
        "multicam-crsdk-bridge" + (".exe" if sys.platform == "win32" else ""))
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert sony_crsdk.find_bridge() == str(exe)


async def test_discovery_survives_one_bad_network(monkeypatch):
    """A fake camera answers on one network while another network is unusable."""
    import socket
    camera = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    camera.bind(("127.0.0.1", 0))
    camera.setblocking(False)
    monkeypatch.setattr(sony_remote_api, "SSDP_ADDR", camera.getsockname())
    loop = asyncio.get_running_loop()

    async def answer():
        _, addr = await loop.sock_recvfrom(camera, 4096)
        await loop.sock_sendto(camera, b"HTTP/1.1 200 OK\r\nLOCATION: http://cam/dd.xml\r\n\r\n", addr)

    task = asyncio.create_task(answer())
    try:
        good, bad = await asyncio.gather(
            sony_remote_api._ssdp_search(b"M-SEARCH", "127.0.0.1", 1),
            sony_remote_api._ssdp_search(b"M-SEARCH", "203.0.113.9", 1))
        assert good == {"http://cam/dd.xml"} and bad == set()
    finally:
        task.cancel()
        camera.close()
