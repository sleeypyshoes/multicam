"""Cameras turned off (kept, but nothing looks for them) and cameras on hold (nobody can change them)."""
import asyncio
import json

import pytest

from multicam.cameras import DRIVERS, Camera, CameraError
from multicam.cameras import base
from multicam.manager import CameraManager
from multicam.server import make_app

from test_freestyle import next_of, started, until


class Unreachable(Camera):
    """A camera that is never there: counts the tries."""
    driver = "unreachable"

    def __init__(self, *a):
        super().__init__(*a)
        self.tries = 0

    async def _run(self):
        self.tries += 1
        raise CameraError("not found")


@pytest.fixture
def quick_retries(monkeypatch):
    monkeypatch.setattr(base, "FIRST_RETRY", 0.01)
    monkeypatch.setattr(base, "MAX_RETRY", 0.02)
    monkeypatch.setitem(DRIVERS, "unreachable", Unreachable)


def with_camera(tmp_path, **entry):
    mgr = CameraManager(tmp_path / "config.json")
    mgr.config["cameras"] = [{"id": "x", "name": "Nano", "driver": "unreachable", "options": {"a": "1"}, **entry}]
    mgr.load()
    return mgr


async def test_off_stops_every_try_and_keeps_the_setup(quick_retries, tmp_path):
    mgr = with_camera(tmp_path)
    cam = mgr.cameras[0]
    mgr.start()
    await until(lambda: cam.tries >= 2, "tries")
    await mgr.set_enabled("x", False)
    tries = cam.tries
    await asyncio.sleep(0.2)
    assert cam.tries == tries and cam._task is None and cam.state.error is None
    saved = json.loads((tmp_path / "config.json").read_text())["cameras"][0]
    assert saved["enabled"] is False and saved["options"] == {"a": "1"} and saved["name"] == "Nano"

    # Still off after an edit, and nothing else starts it
    await mgr.update("x", "Nano 2", {"a": "2"})
    cam.start()
    await asyncio.sleep(0.1)
    assert cam.tries == tries

    await mgr.set_enabled("x", True)
    await until(lambda: cam.tries > tries, "tries again")
    await mgr.stop()


async def test_off_is_remembered_after_a_restart(quick_retries, tmp_path):
    mgr = with_camera(tmp_path, enabled=False, held=True)
    mgr.start()
    await asyncio.sleep(0.1)
    cam = mgr.cameras[0]
    assert cam.tries == 0 and cam.held and cam.to_dict()["enabled"] is False
    await mgr.stop()


async def test_off_and_on_in_quick_succession_ends_as_asked(quick_retries, tmp_path):
    mgr = with_camera(tmp_path)
    mgr.start()
    cam = mgr.cameras[0]
    await asyncio.gather(*(mgr.set_enabled("x", on) for on in (False, True, False)))
    assert not cam.enabled and cam._task is None
    await asyncio.gather(*(mgr.set_enabled("x", on) for on in (True, False, True)))
    assert cam.enabled and not cam._task.done()
    await mgr.stop()


async def test_a_driver_that_misses_the_first_stop_is_stopped_all_the_same(monkeypatch):
    monkeypatch.setattr(base, "STOP_AGAIN", 0.05)

    class Deaf(Camera):
        async def _run(self):
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                pass
            await asyncio.sleep(60)

    cam = Deaf("d", "Deaf")
    cam.start()
    await asyncio.sleep(0.02)
    await asyncio.wait_for(cam.stop(), 2)
    assert cam._task is None


async def test_off_cameras_are_left_out(aiohttp_client):
    mgr = await started(3)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    await client.post("/api/switcher", json={"on": True})
    async with client.ws_connect("/ws") as ws:
        await next_of(ws, "snapshot")
        # The live camera turned off: a cut to the first one left, said like any other
        r = await client.post("/api/cameras/s0/enabled", json={"on": False})
        assert r.status == 200 and (await r.json())["camera"]["enabled"] is False
        cut = await next_of(ws, "switch")
        assert (cut["camera_id"], cut["source"]) == ("s1", "camera_off")
        snap = await next_of(ws, "snapshot")
        assert [c["enabled"] for c in snap["cameras"]] == [False, True, True]
    assert (await client.post("/api/switch", json={"camera_id": "s0"})).status == 400
    for want in ("s2", "s1"):
        await client.post("/api/switch", json={"step": 1})
        assert mgr.switcher.live().id == want

    r = await client.post("/api/cameras/s1/copy_settings", json={"to": ["s0"], "keys": ["iso"]})
    assert (await r.json())["results"]["s0"][0]["reason"] == "the camera is turned off"
    r = await client.post("/api/record_all", json={"on": True})
    assert set((await r.json())["errors"]) == {"s1", "s2"}
    assert [c["id"] for c in mgr.takes.current["cameras"]] == ["s1", "s2"]
    await client.post("/api/record_all", json={"on": False})
    for c in ("s1", "s2"):
        await client.post(f"/api/cameras/{c}/enabled", json={"on": False})
    assert mgr.switcher.to_dict()["on"] is False and mgr.switcher.live() is None
    assert (await client.post("/api/cameras/s0/enabled", json={})).status == 400


async def test_hold_is_enforced_by_the_server_and_seen_by_everyone(aiohttp_client, tmp_path):
    mgr = await started(2, tmp_path)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    cam = mgr.cameras[0]
    before = dict(cam.state.settings)
    async with client.ws_connect("/ws") as one, client.ws_connect("/ws") as two:
        for ws in (one, two):
            await next_of(ws, "snapshot")
        assert (await client.post("/api/cameras/s0/hold", json={"on": True})).status == 200
        for ws in (one, two):
            while not (await next_of(ws, "camera"))["camera"]["held"]:
                pass
    assert json.loads((tmp_path / "config.json").read_text())["cameras"][0]["held"] is True

    for key, value in (("iso", "400"), ("focus_point", "0.5,0.5"), ("focus_reset", "1"), ("autofocus", "Focus now"),
                       ("focus_nudge", "Near"), ("picture_profile", "PP8"), ("preview_quality", "Light")):
        r = await client.post("/api/cameras/s0/setting", json={"key": key, "value": value})
        data = await r.json()
        assert r.status == 423 and data["held"] and "Camera is on hold" in data["error"], key
    for r in (await client.post("/api/cameras/s0/enabled", json={"on": False}),
              await client.patch("/api/cameras/s0", json={"options": {"index": 1}}),
              await client.delete("/api/cameras/s0")):
        assert r.status == 423
    r = await client.post("/api/cameras/s1/copy_settings", json={"to": ["s0"]})
    assert {x["reason"] for x in (await r.json())["results"]["s0"]} == {"the camera is on hold"}
    r = await client.post("/api/preview_quality", json={"preset": "Light"})
    assert list((await r.json())["errors"]) == ["s0"]
    assert cam.state.settings == before and cam.enabled
    # The other camera isn't held
    assert (await client.post("/api/cameras/s1/setting", json={"key": "iso", "value": "400"})).status == 200

    assert (await client.post("/api/cameras/s0/hold", json={"on": False})).status == 200
    assert (await client.post("/api/cameras/s0/setting", json={"key": "iso", "value": "400"})).status == 200


async def test_recording_on_hold(aiohttp_client):
    mgr = await started(2)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    r = await client.post("/api/hold", json={"on": True})
    assert (await r.json())["held"] == ["s0", "s1"]
    for on in (True, False):   # its own REC button works, unless that is locked too
        assert (await client.post("/api/cameras/s0/record", json={"on": on})).status == 200
    assert (await (await client.post("/api/hold", json={"rec": True})).json())["rec"] is True
    assert mgr.snapshot()["hold_rec"] is True
    assert (await client.post("/api/cameras/s0/record", json={"on": True})).status == 423
    for on in (True, False):   # Record all always includes them
        r = await client.post("/api/record_all", json={"on": on})
        assert (await r.json()) == {"ok": True, "errors": {"s0": None, "s1": None}}
    r = await client.post("/api/hold", json={"on": False})
    assert (await r.json())["held"] == []
    assert (await client.post("/api/hold", json={"on": "yes"})).status == 400


async def test_record_all_names_a_camera_that_is_not_there(quick_retries, aiohttp_client, tmp_path):
    """A camera that is switched on but away can't be started: the answer and the event say so, by name."""
    mgr = CameraManager(tmp_path / "config.json")
    mgr.config["cameras"] = [{"id": "s", "name": "Wide", "driver": "simulated", "options": {"width": 320, "height": 180}},
                             {"id": "x", "name": "Nano", "driver": "unreachable"},
                             {"id": "o", "name": "Spare", "driver": "unreachable", "enabled": False}]
    mgr.load()
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: mgr.get("s").state.connected, "the camera that is there")
    async with client.ws_connect("/ws") as ws:
        r = await client.post("/api/record_all", json={"on": True})
        said = await r.json()
        assert said["ok"] is False and said["errors"] == {"s": None, "x": "Not connected, so it is not recording"}
        event = await next_of(ws, "recording")
        assert {c["id"]: c["ok"] for c in event["cameras"]} == {"s": True, "x": False}
        assert mgr.get("s").state.recording
        # A stop has nothing to say about a camera that was never recording
        r = await client.post("/api/record_all", json={"on": False})
        assert (await r.json()) == {"ok": True, "errors": {"s": None}}
    await mgr.stop()
