"""Preview quality on every camera type, and one switch for all of them (v0.8)."""
import asyncio
import json
from pathlib import Path

import pytest
from aiohttp import web

from multicam.cameras import preview as pv
from multicam.cameras.dji_osmo import DjiOsmoCamera
from multicam.cameras.preview import jpeg_size
from multicam.cameras.relay import RelayCamera
from multicam.cameras.simulated import SimulatedCamera
from multicam.cameras.sony_crsdk import SonyCrSdkCamera
from multicam.cameras.sony_remote_api import SonyRemoteApiCamera
from multicam.manager import CameraManager
from multicam.server import make_app
from tools import fake_sony_remote_api
from tools.fake_sony_remote_api import make_app as fake_a7iii

from test_dji import fake_camera  # noqa: F401 - fixture
from test_relay import _serve, install_fake_gphoto2

ROOT = Path(__file__).resolve().parents[1]


async def wait_for(cond, timeout=10.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.03)


async def next_frames(cam, n=3):
    seq = cam.frames.seq
    await wait_for(lambda: cam.frames.seq > seq + n)
    return cam.frames.latest


def test_frame_rate_limit_keeps_the_chosen_rate():
    cam = SimulatedCamera("s", "S", {})
    cam.preview.set(pv.QUALITY_KEY, "Balanced")   # 20 fps
    shaper = pv.FrameShaper(cam, throttle=True)
    t, taken = 100.0, 0
    for i in range(300):                           # 10 s of a 30 fps camera, a little jittery
        if shaper.due(t + (0.002 if i % 2 else -0.002)):
            taken += 1
        t += 1 / 30
    assert 195 <= taken <= 205
    cam.preview.set(pv.QUALITY_KEY, "Full")
    assert all(shaper.due(t + i / 30) for i in range(30))


async def test_simulated_preview_is_saved_with_the_camera():
    saves = []
    cam = SimulatedCamera("sim0", "Test", {"width": 320, "height": 180})
    cam.on_options_changed = lambda: saves.append(dict(cam.options["preview"]))
    assert cam.preview.preset == "Full"                 # a PC camera starts as it always was
    assert cam.state.get_extra(pv.SAVES_KEY)["value"].startswith("Test pattern")
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert jpeg_size(cam.frames.latest) == (320, 180)
        await cam.change_setting(pv.QUALITY_KEY, "Light")
        assert jpeg_size(await next_frames(cam)) == (160, 90)
        assert saves[-1] == {"preset": "Light", "size": "Half size", "fps": "15", "jpeg": "High"}
        quality = next(e for e in cam.to_dict()["state"]["extra"] if e["key"] == pv.QUALITY_KEY)
        assert quality["value"] == "Light"
    finally:
        await cam.stop()
    again = SimulatedCamera("sim0", "Test", {"preview": saves[-1]})
    assert again.preview.preset == "Light"


async def test_sony_wifi_asks_the_camera_for_the_smaller_live_view(unused_tcp_port):
    fake_sony_remote_api.LIVEVIEW_STARTS.clear()
    runner = web.AppRunner(fake_a7iii())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    cam = SonyRemoteApiCamera("a7iii", "A7 III", {"endpoint": f"http://127.0.0.1:{unused_tcp_port}/sony"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert jpeg_size(cam.frames.latest) == (1024, 680)
        assert "smaller live view" in cam.state.get_extra(pv.SAVES_KEY)["value"]
        await cam.change_setting(pv.QUALITY_KEY, "Light")
        await wait_for(lambda: fake_sony_remote_api.LIVEVIEW_STARTS[-1:] == ["M"])
        # The camera sends M (640 x 424); the app doesn't halve it again
        await wait_for(lambda: jpeg_size(cam.frames.latest) == (640, 424))
        assert cam.state.connected and cam.state.error is None
        await cam.change_setting(pv.QUALITY_KEY, "Balanced")   # full size again, 20 fps cap here
        await wait_for(lambda: jpeg_size(cam.frames.latest) == (1024, 680))
        assert fake_sony_remote_api.LIVEVIEW_STARTS == ["L", "M", "L"]
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_sony_wifi_camera_with_one_size(unused_tcp_port, monkeypatch):
    apis = [a for a in fake_sony_remote_api.APIS if "LiveviewSize" not in a and a != "startLiveviewWithSize"]
    monkeypatch.setattr(fake_sony_remote_api, "APIS", apis)
    runner = web.AppRunner(fake_a7iii())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    cam = SonyRemoteApiCamera("a7iii", "A7 III", {"endpoint": f"http://127.0.0.1:{unused_tcp_port}/sony"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert "Wi-Fi data stays the same" in cam.state.get_extra(pv.SAVES_KEY)["value"]
        await cam.change_setting(pv.QUALITY_KEY, "Minimal")
        await wait_for(lambda: jpeg_size(cam.frames.latest) == (512, 340))   # halved here instead
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_crsdk_bridge_is_asked_for_fewer_frames():
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": str(ROOT / "tools" / "fake_crsdk_bridge.py"),
                                            "ip": "10.0.0.5"})
    sent = []
    real = cam._send

    async def spy(msg, *a, **kw):
        sent.append(msg)
        return await real(msg, *a, **kw)

    cam._send = spy
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert [m["fps"] for m in sent if m["cmd"] == "liveview"] == [30]
        await cam.change_setting(pv.QUALITY_KEY, "Minimal")
        assert [m["fps"] for m in sent if m["cmd"] == "liveview"] == [30, 10]
        assert jpeg_size(await next_frames(cam)) == (512, 288)
        await asyncio.sleep(1.5)
        assert cam.frames.fps() < 13
    finally:
        await cam.stop()


async def test_dji_preview_is_made_smaller_on_the_pc(fake_camera):  # noqa: F811
    cam = DjiOsmoCamera("d1", "Nano", {"network": "Home", "password": "secret"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 3)
        assert jpeg_size(cam.frames.latest) == (320, 180)
        assert "DJI has no lighter live view" in cam.state.get_extra(pv.SAVES_KEY)["value"]
        await cam.change_setting(pv.QUALITY_KEY, "Light")
        assert jpeg_size(await next_frames(cam)) == (160, 90)
        assert (cam.state.width, cam.state.height) == (320, 180)   # the camera's own size is still shown
    finally:
        await cam.stop()


async def test_one_switch_for_every_camera(tmp_path, monkeypatch, unused_tcp_port):
    # A relay box with a USB camera...
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb",
                              "options": {"fps": 20, "settings_file": str(tmp_path / "box.json")}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    # ...and a monitor with it plus two cameras of its own
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"cameras": [
        {"id": "a", "name": "Sim A", "driver": "simulated", "options": {"width": 320, "height": 180}},
        {"id": "r", "name": "Relay", "driver": "relay", "options": {"host": f"127.0.0.1:{unused_tcp_port}"}},
        {"id": "b", "name": "Sim B", "driver": "simulated", "options": {"width": 320, "height": 180}}]}))
    manager = CameraManager(cfg)
    manager.load()
    manager.start()
    try:
        await wait_for(lambda: all(c.state.connected for c in manager.cameras)
                       and manager.get("r").state.get_extra(pv.QUALITY_KEY))
        errors = await manager.set_preview_all("Minimal")
        assert errors == {"a": None, "r": None, "b": None}
        assert box.get("usb").preview.preset == "Minimal"                 # sent to the box
        assert manager.get("r").state.get_extra(pv.QUALITY_KEY)["value"] == "Minimal"
        assert all(manager.get(i).preview.preset == "Minimal" for i in "ab")
        saved = json.loads(cfg.read_text())
        assert saved["preview_quality"] == "Minimal"
        assert saved["cameras"][0]["options"]["preview"]["preset"] == "Minimal"
        # One camera can still differ
        await manager.get("b").change_setting(pv.QUALITY_KEY, "Full")
        assert json.loads(cfg.read_text())["cameras"][2]["options"]["preview"]["preset"] == "Full"
        # A camera added later starts with the choice for every camera
        new = await manager.add({"name": "Sim C", "driver": "simulated", "options": {}})
        assert new.preview.preset == "Minimal"
        with pytest.raises(Exception):
            await manager.set_preview_all("Ultra")
        assert manager.snapshot()["preview_quality"] == "Minimal"
        assert manager.snapshot()["preview_presets"] == list(pv.PRESETS)
    finally:
        await manager.stop()
        await runner.cleanup()
    # After a restart each camera keeps its own
    again = CameraManager(cfg)
    again.load()
    assert [c.preview.preset if c.preview else None for c in again.cameras] == ["Minimal", None, "Full", "Minimal"]


async def test_preview_quality_api(aiohttp_client, tmp_path):
    manager = CameraManager(tmp_path / "config.json")
    manager.config["cameras"] = [{"id": "s1", "name": "One", "driver": "simulated", "options": {}},
                                 {"id": "r1", "name": "Box", "driver": "relay", "options": {"host": "127.0.0.1:9"}}]
    manager.load()
    client = await aiohttp_client(make_app(manager))
    r = await client.post("/api/preview_quality", json={"preset": "Light"})
    data = await r.json()
    assert data["ok"] and set(data["errors"]) == {"r1"}       # the unreachable box is reported
    assert manager.get("s1").preview.preset == "Light"
    r = await client.post("/api/preview_quality", json={"preset": "Nope"})
    assert (await r.json())["ok"] is False
    # The per-camera setting goes through the same path
    r = await client.post("/api/cameras/s1/setting", json={"key": pv.QUALITY_KEY, "value": "Full"})
    assert (await r.json())["ok"] and manager.get("s1").preview.preset == "Full"
