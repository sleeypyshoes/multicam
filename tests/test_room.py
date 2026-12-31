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


async def test_going_to_an_area_takes_the_lights_with_it(there):
    """The lights that light it come on, the ones that were only for the last place go off, and the presenter is there on the map."""
    mgr, client, send, key = there
    side = (await a_room(client, "Side"))[0]
    desk, table = [(await send({"add": {"area": {"name": n, "x": x, "y": 1, "w": 1, "d": 1}}}))["made"][0] for n, x in (("Desk", 0.2), ("Table", 3))]
    await send({"things": {key: {"x": 0.7, "y": 3.3, "z": 1.8, "yaw": 0, "tilt": -10, "spread": 30}, side: {"x": 3.5, "y": 3.3, "z": 1.8, "yaw": 0, "tilt": -10, "spread": 30}}})
    room = mgr.room.to_dict()
    assert [(a["name"], a["lights"], a["cameras"]) for a in room["areas"]] == [("Desk", [key], []), ("Table", [side], [])] and room["at"] == ""
    on = lambda: {x["id"] for x in mgr.lights.lights if x["state"]["on"]}
    await client.post("/api/lights/all", json={"on": False})

    async def go(area):
        r = await client.post(f"/api/room/areas/{area}/go")
        return r.status, await r.json()
    status, said = await go(desk)
    assert status == 200 and said["on"] == ["Key"] and said["notes"] == ["No camera on the map sees it"] and on() == {key}
    assert mgr.room.to_dict()["at"] == desk and (thing(mgr, "me")["x"], thing(mgr, "me")["y"]) == (0.7, 1.5)
    _, said = await go(table)
    assert (said["on"], said["off"]) == (["Side"], ["Key"]) and on() == {side} and mgr.room.to_dict()["at"] == table
    _, said = await go(table)
    assert (said["on"], said["off"]) == ([], []) and on() == {side}
    await client.post("/api/lights/back")
    assert on() == {key}
    assert (await go("none"))[0] == 400


async def test_an_area_with_a_look_of_its_own(there):
    mgr, client, send, key = there
    await client.post(f"/api/lights/{key}/state", json={"on": True, "brightness": 35})
    look = (await (await client.post("/api/looks", json={"name": "Dim"})).json())["id"]
    await client.post(f"/api/lights/{key}/state", json={"brightness": 90})
    bench = (await send({"add": {"area": "Bench"}}))["made"][0]
    await send({"area": {"id": bench, "look": look}})
    said = await (await client.post(f"/api/room/areas/{bench}/go")).json()
    assert said["look"] == "Dim" and mgr.lights.lights[0]["state"]["brightness"] == 35
    await send({"room": {"w": 1, "d": 1}})
    a = mgr.room.to_dict()["areas"][0]
    assert a["x"] + a["w"] <= 1 and a["y"] + a["d"] <= 1
    for wrong in ({"id": bench, "look": "none"}, {"id": "none"}, {"id": bench, "w": 0}, {"id": bench, "what": 1}, "x"):
        await send({"area": wrong}, 400)
    await send({"remove": bench})
    assert mgr.room.to_dict()["areas"] == []


async def test_the_live_camera_goes_there_too(there):
    from types import SimpleNamespace
    mgr, client, send, key = there
    cams = [SimpleNamespace(id=i, name=n, enabled=True, state=SimpleNamespace(connected=ok)) for i, n, ok in (("c1", "Wide", True), ("c2", "Table cam", False), ("c3", "Table cam 2", True))]
    cut = []
    real = mgr.cameras, mgr.switcher
    mgr.cameras = cams
    mgr.switcher = SimpleNamespace(on=True, pending=None, live=lambda: cams[0], cut=lambda camera_id, source: cut.append((camera_id, source)))
    mgr.save = lambda: None
    table = (await send({"add": {"area": {"name": "Table", "x": 3, "y": 1, "w": 1, "d": 1}}}))["made"][0]
    await send({"things": {"c1": {"x": 0.5, "y": 3.3, "yaw": 0, "spread": 30}, "c2": {"x": 3.5, "y": 3.3, "yaw": 0}, "c3": {"x": 3.6, "y": 3.3, "yaw": 0}}})
    said = await mgr.room.go(table)
    assert cut == [("c3", "area")] and said["live"] == "Table cam 2"      # not the one that isn't answering
    mgr.switcher.on = False
    assert (await mgr.room.go(table))["live"] == "" and len(cut) == 1
    mgr.cameras, mgr.switcher = real


async def test_photos_and_words_for_an_ai(there):
    """They are kept with their room, an undo of the map leaves them alone, and a removed one is gone for good."""
    mgr, client, send, key = there
    jpeg = b"\xff\xd8 a room"
    await send({"room": {"about": " The window is on the left. ", "w": 5}})
    first = (await (await client.post("/api/room/room/photos", data=jpeg)).json())["photo"]
    room = lambda: mgr.room.to_dict()["rooms"][0]
    assert room()["photos"] == [first] and room()["about"] == "The window is on the left."
    got = await client.get(f"/api/room/photos/{first}.jpg")
    assert got.status == 200 and await got.read() == jpeg
    await client.post("/api/room/back")
    assert room()["photos"] == [first] and room()["w"] == 4.2 and room()["about"] == ""
    for path, body in (("room", b"GIF89a"), ("none", jpeg)):
        assert (await client.post(f"/api/room/{path}/photos", data=body)).status == 400
    for _ in range(5):
        assert (await client.post("/api/room/room/photos", data=jpeg)).status == 200
    assert (await client.post("/api/room/room/photos", data=jpeg)).status == 400      # six at most
    kept = mgr.room.photo(first)
    assert (await client.delete(f"/api/room/photos/{first}")).status == 200 and not kept.exists() and len(room()["photos"]) == 5
    assert (await client.get(f"/api/room/photos/{first}.jpg")).status == 404 and (await client.delete(f"/api/room/photos/{first}")).status == 400
    await send({"room": {"about": "x" * 2001}}, 400)


async def test_a_room_can_be_a_3d_one_of_studios(there):
    """Which one is kept with the room and its size, can be put back, and is only ever an id."""
    mgr, client, send, key = there
    room = lambda: mgr.room.to_dict()["rooms"][0]
    assert room()["model"] == ""
    await send({"room": {"model": "sold1", "w": 6, "d": 4.675, "h": 3}})
    assert room()["model"] == "sold1" and (room()["w"], room()["d"]) == (6, 4.67)
    await send({"room": {"name": "Studio"}})
    assert room()["model"] == "sold1"
    for wrong in ("../x", "A", "x" * 41, 7, None):
        await send({"room": {"model": wrong}}, 400)
    mgr.config["room"]["rooms"][0]["model"] = "<b>"      # by hand, in config.json
    assert room()["model"] == ""
    await send({"room": {"model": ""}})
    await client.post("/api/room/back")
    await client.post("/api/room/back")
    assert room()["model"] == "sold1"


async def test_which_real_thing_is_which_in_a_plan(there):
    """Kept with the room, only for things that are there, one for one, and gone with another 3D room."""
    mgr, client, send, key = there
    match = lambda: mgr.room.to_dict()["rooms"][0]["match"]
    await send({"room": {"model": "one"}})
    await send({"room": {"match": {"light:Key": key, "camera:Wide": ""}}, "things": {key: {"x": 1, "y": 1}}})
    assert match() == {"light:Key": key, "camera:Wide": ""} and thing(mgr, key)["placed"]
    for wrong in ({"light:Key": "nobody"}, {"a": key, "b": key}, {"": key}, {"a": 1}, [], None):
        await send({"room": {"match": wrong}}, 400)
    await send({"room": {"model": "one"}})
    assert match()
    await send({"room": {"model": "two"}})
    assert match() == {}
    await client.post("/api/room/back")
    assert match()["light:Key"] == key
    mgr.config["room"]["rooms"][0]["match"] = ["by hand"]
    assert match() == {}


async def test_a_light_shows_which_it_is(there, monkeypatch):
    """It switches for a moment and goes back, unless somebody changed it meanwhile. Not while a camera records."""
    mgr, client, send, key = there
    monkeypatch.setattr("multicam.lights.BLINK", 0.05)
    monkeypatch.setattr("multicam.lights.FLASHES", 0)
    light = mgr.lights.get(key)
    blink = lambda: client.post(f"/api/lights/{key}/blink", json={})
    for on, low in ((True, 70), (False, 5)):
        mgr.lights.set(key, {"on": on, "brightness": low})
        was, back = dict(light["state"]), len(mgr.lights._back)
        assert (await blink()).status == 200
        assert light["state"]["on"] is not on
        await mgr.lights._flash
        assert light["state"] == was and len(mgr.lights._back) == back
    await blink()
    mgr.lights.set(key, {"on": True, "brightness": 33})
    await mgr.lights._flash
    assert light["state"]["on"] and light["state"]["brightness"] == 33
    mgr.busy = lambda: ["recording"]
    assert (await blink()).status == 400 and (await client.post("/api/lights/none/blink", json={})).status == 400


async def test_a_look_of_lights_as_they_have_never_been(aiohttp_client):
    """From a plan: only the lights it names, and nothing in the room changes."""
    mgr = CameraManager(None)
    client = await aiohttp_client(make_app(mgr))
    key, other = await a_room(client, "Key", "Other")
    before = [dict(x["state"]) for x in mgr.lights.lights]
    made = await client.post("/api/looks", json={"name": "Plan", "air": [], "lights": {key: {"on": True, "brightness": 70, "mode": "white", "kelvin": 4300}}})
    look = mgr.lights.look((await made.json())["id"])
    assert set(look["lights"]) == {key} and look["lights"][key]["brightness"] == 70 and look["animation"] is None
    assert [x["state"] for x in mgr.lights.lights] == before
    for wrong in ({}, [], {"none": {"on": True}}, {key: {"brightness": 900}}, {key: {}}):
        assert (await client.post("/api/looks", json={"name": "Wrong", "lights": wrong})).status == 400
    assert (await client.post("/api/looks", json={"name": "Plan", "lights": {other: {"on": False}}})).status == 409
