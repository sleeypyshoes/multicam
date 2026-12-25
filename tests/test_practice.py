"""Show me how: the practice on pretend cameras, and that nothing real is touched by it."""
import asyncio
import json

import pytest

from multicam import practice
from multicam.lan import LanAccess
from multicam.manager import CameraManager
from multicam.server import make_app
from multicam.signin import SignIns


async def until(true, seconds=5.0):
    for _ in range(int(seconds / 0.05)):
        if true():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("waited too long")


@pytest.fixture
async def both(aiohttp_client, tmp_path):
    """The app with one camera of its own: (client, the real manager, the practice's manager)."""
    real = CameraManager(tmp_path / "config.json")
    real.config["cameras"] = [{"id": "mine", "name": "Mine", "driver": "simulated", "options": {"width": 320, "height": 180}}]
    real.load()
    real.save()
    app = make_app(real)
    client = await aiohttp_client(app)
    room = next(r for r in app.router.resources() if hasattr(r, "_app"))._app["manager"]
    return client, real, room


async def test_cameras_are_there_only_while_a_page_is(both, monkeypatch):
    """Nothing runs until somebody comes in, and it ends, with its folder, soon after the last has left."""
    monkeypatch.setattr(practice, "CLOSE_AFTER", 0.1)
    client, _real, room = both
    assert (await client.get("/practice/")).status == 200
    assert not room.running and not room.cameras
    async with client.ws_connect("/practice/ws") as ws:
        first = await ws.receive_json()
        assert [c["name"] for c in first["cameras"]] == list(practice.NAMES)
        folder = room._folder
        assert room.running and folder.is_dir()
    await until(lambda: not room.running and not folder.exists())
    assert all(c._task is None for c in room.cameras)
    async with client.ws_connect("/practice/ws") as ws:      # and again
        await ws.receive_json()
        await until(lambda: all(c.state.connected for c in room.cameras))


async def test_the_real_cameras_know_nothing_of_it(both, tmp_path):
    """Recording, settings, layout and marks in the practice change no real camera, take, status or saved setting."""
    client, real, room = both
    await until(lambda: real.get("mine").state.connected)
    saved = (tmp_path / "config.json").read_text()
    heard = []
    real.add_listener(heard.append)
    async with client.ws_connect("/practice/ws"):
        await until(lambda: room.running and all(c.state.connected for c in room.cameras))
        for path, data in (("record_all", {"on": True}), ("layout", {"layout": "1"}), ("mark", {}), ("rotation", {"rotation": 90}),
                           ("cameras/practice1/setting", {"key": "iso", "value": "1600"}), ("hold", {"held": True})):
            r = await client.post(f"/practice/api/{path}", json=data)
            assert r.status == 200, (path, await r.text())
        assert room.busy() == ["recording"] and real.busy() == []
        assert (await (await client.get("/api/ping")).json())["busy"] == []
        assert room.takes.current and not real.takes.current
        assert (await client.post("/practice/api/cameras/mine/record", json={"on": True})).status == 404
    assert not [m for m in heard if m["type"] in ("take", "recording")]
    assert real.get("mine").state.settings["iso"] == "800" and not real.get("mine").state.recording
    assert (tmp_path / "config.json").read_text() == saved and not (tmp_path / "takes").exists()


@pytest.mark.parametrize("method, path", [
    ("POST", "cameras"), ("DELETE", "cameras/practice1"), ("PATCH", "cameras/practice1"), ("GET", "discover"), ("GET", "wifi"),
    ("GET", "lan"), ("POST", "lan"), ("POST", "login"), ("POST", "auth/grant"), ("GET", "update"), ("POST", "update/download"),
    ("POST", "update/restart"), ("POST", "cameras/practice1/update_box"), ("PUT", "luts/x"), ("DELETE", "luts/x"),
    ("POST", "take_pictures"), ("POST", "window/show"), ("POST", "window/fullscreen"), ("POST", "show_me")])
async def test_only_what_the_practice_needs_is_let_through(both, method, path):
    client, _real, _room = both
    r = await client.request(method, f"/practice/api/{path}", json={})
    assert r.status == 403 and not (await r.json())["ok"]


async def test_dark_camera_dropout_and_again(both, monkeypatch):
    """The camera to make brighter, the one that drops out while recording and comes back, and starting over."""
    monkeypatch.setattr(practice, "AWAY", 0.5)
    client, _real, room = both
    async with client.ws_connect("/practice/ws"):
        await until(lambda: room.running and all(c.state.connected for c in room.cameras))
        dark, lost = room.get(practice.DARK), room.get(practice.LOST)
        assert dark.state.settings["iso"] == practice.DARK_ISO
        await client.post(f"/practice/api/cameras/{dark.id}/setting", json={"key": "iso", "value": "800"})
        await client.post("/practice/api/record_all", json={"on": True})
        await client.post("/practice/api/practice/lose")
        await until(lambda: not lost.state.connected)
        assert lost.state.recording_unsure
        await until(lambda: lost.state.connected)
        assert lost.state.recording and not lost.state.recording_unsure
        assert (await client.post("/practice/api/practice/again")).status == 200
        assert dark.state.settings["iso"] == practice.DARK_ISO and not any(c.state.recording for c in room.cameras)


async def test_the_next_person_finds_it_as_new(both):
    """Coming in before it has closed: not as the last person left it. While somebody is in there it is shared."""
    client, _real, room = both
    async with client.ws_connect("/practice/ws"):
        await until(lambda: room.running and all(c.state.connected for c in room.cameras))
        await client.post(f"/practice/api/cameras/{practice.DARK}/setting", json={"key": "iso", "value": "800"})
        await client.get("/practice/")
        assert room.get(practice.DARK).state.settings["iso"] == "800"
    await until(lambda: not room._pages)
    await client.get("/practice/")
    assert room.get(practice.DARK).state.settings["iso"] == practice.DARK_ISO


async def test_not_while_the_real_cameras_record(both):
    client, real, _room = both
    await until(lambda: real.get("mine").state.connected)
    await client.post("/api/record_all", json={"on": True})
    r = await client.get("/practice/?view=glass", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/?view=glass"


async def test_offered_once_and_only_with_nothing_set_up(aiohttp_client, tmp_path):
    async def offered(client):
        return (await (await client.get("/api/show_me")).json())["offer"]

    new = await aiohttp_client(make_app(CameraManager(tmp_path / "config.json")))
    assert await offered(new)
    await new.post("/api/show_me")
    assert not await offered(new)
    assert json.loads((tmp_path / "config.json").read_text())["show_me_seen"] is True
    assert not await offered(await aiohttp_client(make_app(CameraManager(None))))      # a demo
    assert not practice.offer({}, 1, True)


async def test_a_device_that_is_not_let_in_gets_none_of_it(aiohttp_client, tmp_path, monkeypatch):
    """The practice has no door of its own: the PIN and the website check stand before it."""
    mgr = CameraManager(tmp_path / "config.json")
    mgr.config["lan_access"] = True
    lan = LanAccess(mgr.config, mgr.save, port=8080, listening_everywhere=True, signins=SignIns(tmp_path / "in"))
    client = await aiohttp_client(make_app(mgr, lan=lan))
    monkeypatch.setattr(lan, "allowed", lambda _request: False)
    for path in ("/practice/api/state", "/practice/ws", "/practice/frames/practice1"):
        assert (await client.get(path)).status == 401
    r = await client.get("/practice/", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"].startswith("/login")


async def test_other_websites_are_refused(both):
    client, _real, room = both
    r = await client.post("/practice/api/record_all", json={"on": True}, headers={"Origin": "http://elsewhere.example"})
    assert r.status == 403
    r = await client.get("/practice/", headers={"Host": "elsewhere.example"})
    assert r.status == 421 and not room.running


async def test_a_relay_box_has_none(aiohttp_client):
    client = await aiohttp_client(make_app(CameraManager(None), box={"app_dir": "."}))
    assert (await client.get("/practice/")).status == 404
