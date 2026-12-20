"""Preview quality on a relay box (v0.7.2) and the app/box version shown on screen."""
import io
import json

import pytest
from PIL import Image

from multicam import __version__
from multicam.cameras import preview as pv
from multicam.cameras.gphoto2_usb import GPhoto2Camera, jpeg_size
from multicam.cameras.relay import RelayCamera
from multicam.manager import CameraManager

from test_relay import WIDGETS, _serve, install_fake_gphoto2, wait_for


def big_jpeg(w=1024, h=576, q=95):
    im = Image.radial_gradient("L").resize((w, h)).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q)
    return buf.getvalue()


def test_shrink_half_size_and_quality():
    src = big_jpeg()
    assert pv.shrink(src, False, None) is src          # Full: passed through untouched
    half = pv.shrink(src, True, 70)
    assert jpeg_size(half) == (512, 288)
    lower = pv.shrink(src, False, 55)
    assert jpeg_size(lower) == (1024, 576) and len(lower) < len(src)


def test_presets_and_custom(tmp_path):
    f = tmp_path / "relay" / "settings.json"
    q = pv.PreviewQuality(f)
    assert q.preset == pv.DEFAULT_PRESET == "Balanced"
    assert q.fps_limit(30) == 20 and not q.half and q.quality == 70 and q.reencodes
    q.set(pv.QUALITY_KEY, "Full")
    assert q.fps_limit(30) == 30 and not q.reencodes
    q.set(pv.QUALITY_KEY, "Light")
    assert q.half and q.fps_limit(30) == 15 and q.quality == 85
    q.set(pv.FPS_KEY, "5")
    assert q.preset == pv.CUSTOM
    quality = next(e for e in q.extra() if e["key"] == pv.QUALITY_KEY)
    assert quality["value"] == "Custom" and quality["options"][-1] == "Custom" and quality["group"] == "Preview"
    with pytest.raises(ValueError):
        q.set(pv.QUALITY_KEY, "Ultra")
    # Saved on the box, and read back after a restart
    saved = json.loads(f.read_text())["preview"]
    assert saved == {"preset": "Custom", "size": "Half size", "fps": "5", "jpeg": "High"}
    again = pv.PreviewQuality(f)
    assert (again.size, again.fps_choice, again.jpeg) == ("Half size", "5", "High")


def test_bad_settings_file_falls_back(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{not json")
    assert pv.PreviewQuality(f).preset == "Balanced"
    f.write_text(json.dumps({"preview": {"size": "Huge", "fps": "20", "jpeg": "Low"}, "other": 1}))
    q = pv.PreviewQuality(f)
    assert (q.size, q.fps_choice, q.jpeg) == ("Full size", "20", "Low")
    q.set(pv.QUALITY_KEY, "Minimal")
    assert json.loads(f.read_text())["other"] == 1   # other settings in the file are kept


def test_rate_and_stats():
    q = pv.PreviewQuality(None)
    assert q.stats_text() == "—"
    t = [100.0]
    pv.time.monotonic, real = (lambda: t[0]), pv.time.monotonic
    try:
        for _ in range(11):
            q.sent(b"x" * 12500, (512, 288))
            t[0] += 0.1
    finally:
        pv.time.monotonic = real
    mbit, fps = q.rate()
    assert fps == pytest.approx(10) and mbit == pytest.approx(1.0)
    assert q.stats_text() == "1.0 Mbit/s · 10 fps · 512×288"


async def test_gphoto2_sends_smaller_frames(monkeypatch, tmp_path):
    install_fake_gphoto2(monkeypatch)
    src = big_jpeg()
    monkeypatch.setattr("test_relay.FakeFile.get_data_and_size", lambda self: src)
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 30, "settings_file": str(tmp_path / "s.json")})
    assert cam.state.get_extra(pv.QUALITY_KEY)["value"] == "Balanced"   # shown before the camera is found
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert jpeg_size(cam.frames.latest) == (1024, 576) and len(cam.frames.latest) < len(src)
        await cam.set_setting(pv.QUALITY_KEY, "Light")
        seq = cam.frames.seq
        await wait_for(lambda: cam.frames.seq > seq + 2 and jpeg_size(cam.frames.latest) == (512, 288))
        assert cam.state.get_extra(pv.SIZE_KEY)["value"] == "Half size"
        await cam.set_setting(pv.QUALITY_KEY, "Full")
        seq = cam.frames.seq
        await wait_for(lambda: cam.frames.seq > seq + 2 and cam.frames.latest == src)
        # Camera settings still work alongside, and the preview entries survive a settings refresh
        await cam.set_setting("aperture", "F2.8")
        assert WIDGETS["f-number"].value == "f/2.8"
        cam._apply(await cam._call(cam._read_config))
        assert cam.state.get_extra(pv.QUALITY_KEY)["value"] == "Full"
    finally:
        await cam.stop()
    assert json.loads((tmp_path / "s.json").read_text())["preview"]["preset"] == "Full"


async def test_relay_forwards_preview_quality_and_reports_version(monkeypatch, unused_tcp_port, tmp_path):
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb",
                              "options": {"fps": 20, "settings_file": str(tmp_path / "s.json")}}]
    box.load()
    assert box.snapshot()["version"] == __version__
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.get_extra(pv.QUALITY_KEY) is not None)
        assert cam.state.box_version == __version__
        assert cam.to_dict()["state"]["box_version"] == __version__
        await cam.set_setting(pv.QUALITY_KEY, "Minimal")
        assert cam.state.get_extra(pv.QUALITY_KEY)["value"] == "Minimal"
        assert box.get("usb").preview.preset == "Minimal"
        await cam.set_setting(pv.FPS_KEY, "5")
        assert cam.state.get_extra(pv.QUALITY_KEY)["value"] == "Custom"
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_old_box_without_version(unused_tcp_port):
    """A box from before v0.7.2 doesn't report its version: the monitor says so."""
    from aiohttp import web

    async def state(_r):
        return web.json_response({"type": "snapshot", "cameras": [
            {"id": "usb", "name": "A7 III", "state": {"connected": False, "note": "no camera"}}]})

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        async for _ in sock:
            pass
        return sock

    app = web.Application()
    app.add_routes([web.get("/api/state", state), web.get("/ws", ws)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.box_version == "")
    finally:
        await cam.stop()
        await runner.cleanup()
