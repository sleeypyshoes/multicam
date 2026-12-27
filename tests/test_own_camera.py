"""The camera of the phone or tablet Multicam runs on: in the list by itself, off until it is turned on."""
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from multicam.manager import CameraManager
from multicam.server import make_app

from test_relay import _serve, wait_for


@pytest.fixture
def on_an_ipad(monkeypatch, unused_tcp_port):
    monkeypatch.setenv("GORILLAGEAR_OWN_CAMERA", f"127.0.0.1:{unused_tcp_port}")
    monkeypatch.setenv("GORILLAGEAR_DEVICE", "iPad")
    return unused_tcp_port


def begun(tmp_path):
    manager = CameraManager(tmp_path / "config.json")
    manager.load()
    return manager


def test_a_computer_has_none(tmp_path, monkeypatch):
    monkeypatch.delenv("GORILLAGEAR_OWN_CAMERA", raising=False)
    assert begun(tmp_path).cameras == []


async def test_it_is_there_off_and_once(tmp_path, on_an_ipad):
    [cam] = begun(tmp_path).cameras
    assert (cam.name, cam.driver, cam.enabled) == ("This iPad", "device", False)
    again = begun(tmp_path)
    assert [c.id for c in again.cameras] == [cam.id]
    await again.remove(cam.id)
    assert begun(tmp_path).cameras == []        # taken away by a person: it doesn't come back by itself


def test_the_cameras_there_already_stay(tmp_path, on_an_ipad):
    (tmp_path / "config.json").write_text(json.dumps({"cameras": [{"id": "a", "name": "A", "driver": "simulated", "options": {}}]}))
    assert [c.driver for c in begun(tmp_path).cameras] == ["simulated", "device"]


async def test_turned_on_it_shows_and_records(tmp_path, on_an_ipad):
    app = CameraManager(None)       # the Studio app's side, played by a test picture
    app.config["cameras"] = [{"id": "own", "name": "iPad", "driver": "simulated", "options": {}}]
    app.load()
    runner = await _serve(app, on_an_ipad)
    manager = begun(tmp_path)
    cam = manager.cameras[0]
    try:
        await manager.set_enabled(cam.id, True)
        await wait_for(lambda: cam.state.connected and cam.frames.seq > 2)
        assert await manager.record_all(True) == {cam.id: None}
        await wait_for(lambda: app.get("own").state.recording)
        await manager.record_all(False)
        await wait_for(lambda: not cam.state.recording)
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_it_never_speaks_of_a_relay_box(tmp_path, on_an_ipad):
    manager = begun(tmp_path)
    cam = manager.cameras[0]
    await manager.set_enabled(cam.id, True)
    try:
        await wait_for(lambda: cam.state.error is not None)
        assert cam.state.error == "The camera of this iPad doesn't answer. Close Studio and open it again"
    finally:
        await cam.stop()


async def test_it_can_be_added_only_where_there_is_one(tmp_path, on_an_ipad, monkeypatch):
    async def offered():
        async with TestClient(TestServer(make_app(begun(tmp_path)))) as page:
            return "device" in [d["id"] for d in (await (await page.get("/api/drivers")).json())["drivers"]]
    assert await offered()
    monkeypatch.delenv("GORILLAGEAR_OWN_CAMERA")
    assert not await offered()
