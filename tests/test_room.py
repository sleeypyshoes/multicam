"""The room: where the lights, cameras and people are."""
import json

import pytest

from multicam.lights import LightError
from multicam.manager import CameraManager
from multicam.server import make_app

from test_freestyle import next_of


async def a_room(client, *names):
    """With these pretend lights: their ids."""
    found = [f for f in (await (await client.post("/api/lights/find")).json())["found"] if f["free"]]
    return [(await (await client.post("/api/lights", json={"key": f["key"], "name": n, "kind": "colour"})).json())["id"] for f, n in zip(found, names)]


def thing(mgr, which):
    return next(t for t in mgr.room.to_dict()["things"] if which in (t["id"], t["name"]))


@pytest.fixture
async def there(aiohttp_client):
    mgr = CameraManager(None)
    client = await aiohttp_client(make_app(mgr))

    async def send(body, status=200):
        r = await client.post("/api/room", json=body)
        said = await r.json()
        assert r.status == status, said
        return said
    return mgr, client, send, (await a_room(client, "Key"))[0]


async def test_begins_with_a_presenter_and_says_what_is_not_placed(there):
    mgr, client, send, key = there
    room = await (await client.get("/api/room")).json()
    assert [r["name"] for r in room["rooms"]] == ["My room"] and room["now"] == room["rooms"][0]["id"]
    assert [(t["name"], t["kind"], t["placed"]) for t in room["things"]] == [("Key", "light", False), ("Presenter", "person", False)]
    assert "Not placed" in thing(mgr, key)["says"] and "room" not in mgr.config


async def test_placed_pointed_and_put_back(there):
    mgr, client, send, key = there
    await send({"room": {"name": "Studio", "w": 5, "d": 4, "h": 2.5}, "things": {"me": {"x": 2.5, "y": 1.5}, key: {"x": 1, "y": 3.2, "z": 2, "spread": 40}}})
    await send({"things": {key: {"point_at": "me"}}})
    at = thing(mgr, key)
    assert at["placed"] and 40 < at["yaw"] < 45 and -16 < at["tilt"] < -11
    assert at["says"] == "Lights the presenter from the front, on their right. Some of it falls on the back wall"
    await send({"things": {key: {"yaw": 270}}})
    assert thing(mgr, key)["says"].startswith("Misses the presenter. It stays off")
    assert (await client.post("/api/room/back")).status == 200 and thing(mgr, key)["yaw"] == at["yaw"]
    for _ in range(2):
        await client.post("/api/room/back")
    assert (await client.post("/api/room/back")).status == 400 and "room" not in mgr.config


@pytest.mark.parametrize("body", [{}, {"nope": 1}, {"things": []}, {"things": {"none": {"x": 1}}}, {"things": {"me": {"x": 9}}}, {"things": {"me": {"x": True}}}, {"things": {"me": {"what": 1}}},
                                  {"room": {"w": 0.2}}, {"now": "none"}, {"remove": "lights"}, {"remove": "room"}, {"add": {"door": "x"}}, {"add": {"person": ""}}, {"order": ["none"]},
                                  {"things": {"me": {"worn": "me"}}}, {"things": {"me": {"point_at": "me"}}}])
async def test_a_wrong_part_changes_nothing(there, body):
    mgr, client, send, key = there
    before = mgr.room.to_dict()
    assert "error" in await send({**body, **({"things": {key: {"x": 1}, **body["things"]}} if isinstance(body.get("things"), dict) else {})}, 400)
    assert mgr.room.to_dict() == before


async def test_a_worn_camera_goes_where_they_go(there):
    mgr, client, send, key = there
    nano = (await send({"add": {"camera": "Osmo Nano"}}))["made"][0]
    await send({"things": {nano: {"worn": "me"}}})
    await send({"things": {"me": {"x": 1, "y": 2, "yaw": 90}}})
    at = thing(mgr, nano)
    assert (at["x"], at["y"], at["yaw"], at["worn"]) == (1, 2, 90, "me") and "Worn by Presenter" in at["says"]
    await send({"remove": "me"})
    assert "worn" not in thing(mgr, nano) and [t["kind"] for t in mgr.room.to_dict()["things"]] == ["light", "camera"]


async def test_rooms_groups_and_order(there):
    mgr, client, send, key = there
    hire = (await send({"add": {"room": {"name": "Hired space", "w": 8}}}))["made"][0]
    behind = (await send({"add": {"group": "Behind me"}}))["made"][0]
    await send({"things": {key: {"room": hire, "x": 7, "y": 1, "group": behind, "shown": False, "pic": "softbox"}}, "order": ["me", key]})
    room = mgr.room.to_dict()
    assert room["now"] == hire and [t["id"] for t in room["things"]] == ["me", key] and room["groups"][0]["name"] == "Behind me"
    assert (lambda t: (t["room"], t["group"], t["shown"], t["pic"]))(thing(mgr, key)) == (hire, behind, False, "softbox")
    await send({"room": {"id": hire, "w": 4}})
    assert thing(mgr, key)["x"] == 4      # never outside
    await send({"remove": behind})
    await send({"remove": hire})
    assert (lambda t: (t["placed"], t["group"]))(thing(mgr, key)) == (False, "lights") and len(mgr.room.to_dict()["rooms"]) == 1


async def test_animations_know_the_place_both_ways(there):
    mgr, client, send, key = there
    await send({"room": {"w": 4, "d": 4, "h": 2.5}, "things": {key: {"x": 1, "y": 0.5, "z": 2}}})
    assert mgr.lights.places()[key] == [0.25, 0.2]
    await client.put("/api/lights/places", json={key: [0.5, 0.6]})
    at = thing(mgr, key)
    assert (at["x"], at["y"], at["z"]) == (2, 0.5, 1)
    mgr.lights.lights[0]["strip"] = {"url": "http://192.168.1.9", "mac": "aa", "seg": 0}
    await send({"things": {key: {"x": 2, "len": 1}}})
    assert mgr.lights.places()[key] == [0.375, 0.6, 0.625, 0.6]
    await client.put("/api/lights/places", json={key: [0.8, 0.6, 0.4, 0.6]})      # it begins on the right
    await send({"things": {key: {"x": 2}}})
    assert mgr.lights.places()[key][0] > mgr.lights.places()[key][2]


async def test_every_screen_is_told(there):
    mgr, client, send, key = there
    async with client.ws_connect("/ws") as ws:
        assert (await next_of(ws, "snapshot"))["room"]["things"]
        await send({"things": {"me": {"x": 1}}})
        assert next(t for t in (await next_of(ws, "room"))["things"] if t["id"] == "me")["x"] == 1
        await client.patch(f"/api/lights/{key}", json={"name": "Back", "kind": "colour"})
        assert "Back" in [t["name"] for t in (await next_of(ws, "room"))["things"]]


async def test_kept_and_damage_starts_again(tmp_path):
    file = tmp_path / "config.json"
    mgr = CameraManager(file)
    mgr.load()
    await mgr.room.change({"things": {"me": {"x": 1.5, "y": 1}}})
    again = CameraManager(file)
    again.load()
    assert thing(again, "me")["x"] == 1.5
    for bad in ("x", [], {"rooms": 3, "things": [1], "own": [{}], "groups": "x", "order": 4, "now": []}, {"rooms": [{"id": "a", "name": "A", "w": "wide"}], "things": {"me": {"x": "far"}}}):
        file.write_text(json.dumps({"room": bad}))
        broken = CameraManager(file)
        broken.load()
        assert broken.room.to_dict()["rooms"][0]["name"] == "My room"
    with pytest.raises(LightError):
        await again.room.change({"room": {"id": "gone", "w": 3}})
