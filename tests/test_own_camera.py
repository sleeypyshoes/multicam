"""The camera of the phone or tablet Multicam runs on: in the list by itself, off until it is turned on."""
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from multicam.cameras import CameraError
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


@pytest.fixture
async def lenses(tmp_path, on_an_ipad, monkeypatch):
    """The made-up iPad: a front camera, and a back one with three lenses."""
    import fake_phone
    monkeypatch.setenv("GORILLAGEAR_OWN_LENSES", json.dumps(fake_phone.LENSES))
    app, runner = await fake_phone.app(on_an_ipad)
    manager = begun(tmp_path)
    yield app.get("own"), manager
    for cam in manager.cameras:
        await cam.stop()
    await runner.cleanup()


def now(cam):
    return {e["key"]: e["value"] for e in cam.state.extra if e["key"].startswith("lens")}


async def test_adding_it_asks_which_camera(tmp_path, lenses):
    """Every camera the device has, and no other."""
    _own, manager = lenses
    async with TestClient(TestServer(make_app(manager))) as page:
        offered = {d["id"]: d["fields"] for d in (await (await page.get("/api/drivers")).json())["drivers"]}
    [which] = [f for f in offered["device"] if f.get("type") == "lens"]
    assert which["lenses"] == {"Front": [], "Back": ["0.5×", "1×", "3×"]}


@pytest.mark.parametrize("said", ["", "{", "[]", "null", '{"Back": 1}'])
async def test_an_app_that_says_nothing_of_its_cameras(tmp_path, on_an_ipad, monkeypatch, said):
    """An older app: it can be added as before."""
    monkeypatch.setenv("GORILLAGEAR_OWN_LENSES", said)
    async with TestClient(TestServer(make_app(begun(tmp_path)))) as page:
        assert (await page.get("/api/drivers")).status == 200


async def test_it_opens_as_it_was_added_and_as_it_was_left(tmp_path, lenses):
    own, manager = lenses
    manager.cameras[0].options.update(lens="Back", lens_zoom="3×")
    cam = manager.cameras[0]
    await manager.set_enabled(cam.id, True)
    await wait_for(lambda: now(cam) == {"lens": "Back", "lens_zoom": "3×"})
    await cam.set_setting("lens_zoom", "0.5×")
    assert (own.side, own.zoom) == ("Back", "0.5×")
    saved = json.loads((tmp_path / "config.json").read_text())["cameras"][0]["options"]
    assert (saved["lens"], saved["lens_zoom"]) == ("Back", "0.5×")
    await cam.set_setting("lens", "Front")
    saved = json.loads((tmp_path / "config.json").read_text())["cameras"][0]["options"]
    assert saved["lens"] == "Front" and "lens_zoom" not in saved


async def test_while_recording_the_lens_changes_and_the_side_does_not(lenses):
    own, manager = lenses
    cam = manager.cameras[0]
    await manager.set_enabled(cam.id, True)
    await wait_for(lambda: cam.state.connected and now(cam))
    await cam.set_setting("lens", "Back")
    await manager.record_all(True)
    await wait_for(lambda: own.state.recording)
    with pytest.raises(CameraError, match="Stop recording first"):
        await cam.set_setting("lens", "Front")
    await cam.set_setting("lens_zoom", "3×")
    assert (own.side, own.zoom) == ("Back", "3×") and own.state.recording
    await manager.record_all(False)


async def test_two_of_its_cameras_at_once_is_said_plainly(lenses):
    """The second waits, says what to do, and opens once the first is off."""
    _own, manager = lenses
    first = manager.cameras[0]
    await manager.set_enabled(first.id, True)
    await wait_for(lambda: first.state.connected)
    second = await manager.add({"name": "Back of it", "driver": "device", "options": {"lens": "Back"}})
    await wait_for(lambda: second.state.error)
    assert second.state.error == "This iPad can use one of its cameras at a time. Turn off This iPad, or flip it there"
    await manager.set_enabled(first.id, False)
    await wait_for(lambda: second.state.connected and now(second).get("lens") == "Back", 15)
