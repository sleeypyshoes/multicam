"""Scenes: lights, sliders and gimbals and the live camera in one press, in an order that keeps the change out of the video (scenes.py)."""

import asyncio
import json

import pytest
from test_kit import studio, until  # noqa: F401 - studio is a fixture
from test_moves import rig  # noqa: F401 - a fixture too

from multicam import gone as gone_module
from multicam import suite
from multicam.kit import LiveThere
from multicam.lights import START, LightError, part_way
from multicam.manager import CameraManager
from multicam.scenes import SceneThere, Scenes
from multicam.server import make_app

ALL = {"lights": True, "kit": True, "live": True, "seconds": 0}
JPEG = b"\xff\xd8\xff\xe0 a picture"


@pytest.fixture
async def room(rig, monkeypatch):  # noqa: F811
    """The rig of the moves: a slider with camera One on it, one with camera Two, and Three on a tripod. And a light."""
    monkeypatch.setattr("multicam.scenes.SETTLE", 0.05)
    rig.scenes, rig.lights = rig.manager.scenes, rig.manager.lights
    rig.lights.lights.append({"id": "key", "address": "x", "name": "Key", "kind": "colour", "state": dict(START)})
    monkeypatch.setattr(rig.lights, "driver", lambda: Lamp)
    rig.one, rig.slider = await rig.add("Slider one")
    rig.two, rig.other = await rig.add("Slider two")
    await rig.kit.change(rig.one, camera=rig.cams[0])
    await rig.kit.change(rig.two, camera=rig.cams[1])
    rig.switcher.configure(on=True)
    rig.moves.set_live("ask")

    async def place(one, two, live, **light):
        """As a person sets it up by hand."""
        for d, device, to in ((rig.one, rig.slider, one), (rig.two, rig.other, two)):
            rig.moves.answer(rig.switcher.live().id, None)
            await rig.moves.go(d, {"slide": to})
            await until(lambda: round(device.worker.at["slide"], 2) == to)      # noqa: B023  as near as a scene writes it down
        rig.switcher.cut(rig.cams[live])
        if light:
            rig.lights.set("key", light)
        rig.log.clear()

    async def there():
        await until(lambda: not rig.scenes.going, 6)
    rig.place, rig.there, rig.log = place, there, []
    real, send = rig.switcher.cut, rig.moves._send
    rig.switcher.cut = lambda *a, **k: (rig.log.append(f"live {rig.cams.index(a[0]) + 1}" if a else "cancel"), real(*a, **k))[1]

    async def sent(to, *a, **k):
        rig.log.append("+".join("one" if d == rig.one else "two" for d in to))
        await send(to, *a, **k)
    rig.moves._send = sent
    rig.live = lambda: rig.cams.index(rig.switcher.live().id) + 1
    yield rig


class Lamp:
    @staticmethod
    async def send(address, state, switch_on):
        pass

    @staticmethod
    async def read(address):
        return {}

    @staticmethod
    async def close():
        pass


async def two_scenes(room):
    """Desk: One is live, at 10. Machine: Two is live, at 60, and One waits at 50."""
    await room.place(10, 20, 0, brightness=80, kelvin=5600)
    desk = await room.scenes.keep({"name": "At the desk", **ALL})
    await room.place(50, 60, 1, brightness=20, kelvin=3200)
    machine = await room.scenes.keep({"name": "Product close-up", "project": "Bike review", **ALL})
    return desk, machine


async def test_the_live_camera_moves_last(room):
    desk, machine = await two_scenes(room)
    await room.scenes.go(desk["id"])
    assert room.scenes.to_dict()["going"] == {"id": desk["id"], "phase": "first"} and room.live() == 2
    await until(lambda: room.live() == 1)
    assert abs(room.slider.worker.at["slide"] - 10) < 2, "live once it is there"
    assert room.other.worker.at["slide"] == 60, "the one that was live hasn't moved yet"
    await room.there()
    assert room.log == ["one", "live 1", "two"] and abs(room.other.worker.at["slide"] - 20) < 2
    assert room.lights.get("key")["state"]["brightness"] == 80 and room.scenes.now == desk["id"] and not room.scenes.notes
    # Going to where everything is moves nothing
    room.log.clear()
    await room.scenes.go(desk["id"])
    await room.there()
    assert room.log == []


async def test_the_same_camera_stays_live(room):
    desk, _ = await two_scenes(room)
    await room.place(50, 20, 0)
    with pytest.raises(LiveThere) as asked:
        await room.scenes.go(desk["id"])
    assert asked.value.camera.id == room.cams[0] and not room.scenes.going and not room.log, "asks before anything happens"
    assert [c.name for c in asked.value.cameras] == ["Two", "Three"]
    # Another one meanwhile, and back to it once it is still
    room.moves.answer(room.cams[0], room.cams[2])
    await room.scenes.go(desk["id"])
    await room.there()
    assert room.log == ["live 3", "one", "live 1"] and room.live() == 1
    # Moved on camera
    await room.place(50, 20, 0)
    room.moves.answer(room.cams[0], None)
    await room.scenes.go(desk["id"])
    await room.there()
    assert room.log == ["one"] and abs(room.slider.worker.at["slide"] - 10) < 2
    # What was chosen under Kit goes for scenes too
    for how, log, at in (("never", [], 50), ("cut", ["live 3", "one", "live 1"], 10), ("move", ["one"], 10)):
        await room.place(50, 20, 2)
        await room.place(50, 20, 0)
        room.moves.set_live(how)
        await room.scenes.go(desk["id"])
        await room.there()
        assert room.log == log and abs(room.slider.worker.at["slide"] - at) < 2, how
        assert room.scenes.notes == (["One is live, so it stayed where it was"] if how == "never" else [])
        room.moves.set_live("ask")


async def test_stop_leaves_everything_where_it_is(room):
    desk, _ = await two_scenes(room)
    for d in (room.one, room.two):
        await room.kit.change(d, speed=20)
    for stop in (room.scenes.stop, room.kit.halt):
        await room.place(50, 60, 1)
        await room.scenes.go(desk["id"])
        await asyncio.sleep(0.3)
        await stop()
        assert room.scenes.stopped and not room.scenes.going and not room.scenes.now
        await asyncio.sleep(0.2)
        here = room.slider.worker.at["slide"]
        assert 10 < here < 50
        await asyncio.sleep(0.4)
        assert room.slider.worker.at["slide"] == here and room.live() == 2 and room.log == ["one"], "nothing goes on after it"


async def test_one_that_does_not_answer(room):
    desk, _ = await two_scenes(room)
    await room.other.stop()
    await room.scenes.go(desk["id"])
    await room.there()
    assert room.live() == 1 and room.scenes.notes == ["Slider two isn’t answering, so it stayed where it was"], "the rest still goes"
    # Lost on the way: its camera doesn't go live from the wrong place
    room.other.start()
    await until(lambda: room.other.ready and room.other.worker.at)
    await room.place(50, 60, 1)
    await room.kit.change(room.one, speed=20)
    await room.scenes.go(desk["id"])
    await asyncio.sleep(0.2)
    await room.slider.stop()
    await room.there()
    assert room.live() == 2 and "One isn’t in its place, so it didn’t go live" in room.scenes.notes
    # The camera itself
    room.slider.start()
    await until(lambda: room.slider.ready and room.slider.worker.at)
    room.manager.get(room.cams[0]).state.connected = False
    await room.scenes.go(desk["id"])
    await room.there()
    assert room.live() == 2 and room.scenes.notes == ["One isn’t answering, so it didn’t go live", "Two is live, so it stayed where it was"]


async def test_a_person_takes_over(room):
    desk, machine = await two_scenes(room)
    await room.kit.change(room.one, speed=20)
    await room.scenes.go(desk["id"])
    await asyncio.sleep(0.2)
    await room.moves.go(room.one, {"slide": 45})
    await room.there()
    assert room.live() == 2 and room.scenes.notes[0] == "Slider one was stopped or moved by hand"
    # Another camera made live by hand stays live
    await room.place(50, 60, 1)
    await room.scenes.go(desk["id"])
    room.switcher.cut(room.cams[2])
    await room.there()
    assert room.live() == 3 and room.scenes.notes == ["Three was made live by hand, so it stayed live"]
    # Another scene pressed on the way there
    await room.place(50, 60, 1)
    await room.scenes.go(desk["id"])
    await asyncio.sleep(0.2)
    await room.scenes.go(machine["id"])
    await room.there()
    assert room.live() == 2 and abs(room.slider.worker.at["slide"] - 50) < 2 and room.scenes.now == machine["id"] and not room.scenes.notes


async def test_what_is_part_of_it(room, tmp_path):
    await room.place(10, 20, 0, brightness=80)
    scenes = room.scenes
    lights = await scenes.keep({"name": "Only lights", "lights": True, "seconds": 5})
    assert lights["places"] is None and lights["live"] == "" and lights["seconds"] == 5
    with pytest.raises(LightError, match="nothing in it"):
        await scenes.keep({"name": "Empty"})
    with pytest.raises(LightError):
        await scenes.keep({"name": " ", **ALL})
    with pytest.raises(SceneThere):
        await scenes.keep({"name": "only LIGHTS", **ALL})
    again = await scenes.keep({"name": "Only lights", "replace": True, **ALL})
    assert again["id"] == lights["id"] and len(scenes.scenes) == 1 and again["places"][room.one]["slide"] == 10
    other = await scenes.keep({"name": "Only lights", "project": "Bike review", **ALL})
    with pytest.raises(SceneThere):
        await scenes.change(other["id"], {"project": ""})
    await scenes.change(other["id"], {"name": "Workshop", "seconds": 99})
    assert (other["name"], other["seconds"]) == ("Workshop", 30)
    # One that isn't answering while a scene is saved again keeps its place
    await room.other.stop()
    await scenes.keep({"id": other["id"], "name": "Workshop", **ALL})
    assert scenes.get(other["id"])["places"][room.two]["slide"] == 20
    # Kept in a file, and one that is damaged is put aside
    file = tmp_path / "scenes.json"
    assert Scenes(tmp_path, lambda _m: None, room.manager, room.lights, room.kit).scenes == scenes.scenes
    data = json.loads(file.read_text())
    data["scenes"].append({"id": "x"})
    file.write_text(json.dumps(data))
    assert len(Scenes(tmp_path, lambda _m: None, room.manager, room.lights, room.kit).scenes) == 2
    file.write_text("{")
    assert not Scenes(tmp_path, lambda _m: None, room.manager, room.lights, room.kit).scenes
    assert not file.exists() and list(tmp_path.glob("scenes.damaged-*"))
    await scenes.remove(other["id"])
    with pytest.raises(LightError):
        await scenes.go(other["id"])


async def test_a_scene_starts_a_move(room):
    desk, machine = await two_scenes(room)
    m = await room.moves.add("Slow slide", [room.one])
    for at in (10, 30):
        m["frames"].append({"at": {room.one: {"slide": float(at)}}, "seconds": 4.0, "hold": 0.0, "ease": 0.0, "name": "AB"[len(m["frames"])]})
    await room.moves.change(m["id"], {"runs": 0})
    with pytest.raises(LightError):
        await room.scenes.change(desk["id"], {"plays": "nothing"})
    await room.scenes.change(desk["id"], {"plays": m["id"]})
    room.moves.set_live("ask")
    await room.scenes.go(desk["id"])
    await room.there()
    assert not room.scenes.notes and m["id"] in room.moves.playing, "nobody is asked again, though its camera is live"      # the notes first: they say why
    await until(lambda: room.moves.next[m["id"]] == 1)
    assert room.live() == 1, "setting off is no turn: it is seen"
    await room.scenes.go(machine["id"])       # the next scene ends it
    assert not room.moves.playing
    await room.there()
    assert abs(room.slider.worker.at["slide"] - 50) < 1
    await room.moves.remove(m["id"])
    await room.scenes.go(desk["id"])
    await room.there()
    assert room.scenes.notes == ["Its move isn’t here any more"]


async def test_lining_up(room):
    desk, machine = await two_scenes(room)
    await room.place(13, 20, 2)
    assert await room.scenes.line_up(desk["id"], room.one, False) == 1
    assert desk["places"][room.one]["slide"] == 13 and machine["places"][room.one]["slide"] == 50
    await room.place(15, 20, 2)
    assert await room.scenes.line_up(desk["id"], room.one, True) == 2, "the tripod was moved: it is out by as much everywhere"
    assert desk["places"][room.one]["slide"] == 15 and machine["places"][room.one]["slide"] == 52
    for bad in ("nothing", None):
        with pytest.raises(LightError):
            await room.scenes.line_up(desk["id"], bad, False)


async def test_a_fade(room):
    lights = room.lights
    lights.set("key", {"brightness": 0})
    fade = asyncio.create_task(lights.fade({"key": {**START, "brightness": 100}, "gone": dict(START)}, 0.4))
    await asyncio.sleep(0.2)
    assert 20 < lights.get("key")["state"]["brightness"] < 80
    lights.set("key", {"brightness": 7})
    await fade
    assert lights.get("key")["state"]["brightness"] == 7, "a person took it over"
    a, b = {**START, "brightness": 80}, {**START, "brightness": 20, "hue": 350}
    assert part_way(a, {**a, "on": False}, 0.5) == {**a, "brightness": 40}, "off is down to nothing first"
    assert part_way(a, {**a, "on": False}, 1) == {**a, "on": False}
    assert part_way({**a, "on": False}, b, 0.5) == {**b, "brightness": 10}
    assert part_way({**a, "hue": 20}, b, 0.5)["hue"] == 5, "the short way round"
    red = {**START, "mode": "colour", "brightness": 80, "hue": 0}
    assert [(s["mode"], s["saturation"]) for s in (part_way(a, red, x) for x in (0.25, 0.5, 0.75, 1))] == [
        ("white", 100), ("colour", 0), ("colour", 50), ("colour", 100)]
    assert [(s["mode"], s["saturation"]) for s in (part_way(red, a, x) for x in (0.25, 0.5))] == [("colour", 50), ("white", 100)]


async def test_the_running_order(room, monkeypatch):
    desk, machine = await two_scenes(room)
    told = []

    async def film(project, part):
        told.append((project, part))
        return True
    monkeypatch.setattr(suite, "film", film)
    order = {"project": "p1", "name": "Bike review", "part": "a", "parts": [
        {"id": "a", "name": "Intro", "scene": desk["id"], "scene_name": "At the desk"}, {"id": "b", "name": "Freestyle"},
        {"id": "c", "name": "Verdict", "scene": "elsewhere", "scene_name": "Garage"}]}
    await room.scenes.set_order(order)
    assert await room.scenes.part("a") == {"told": True} and told == [("p1", "a")] and room.scenes.going
    await room.there()
    room.log.clear()
    assert await room.scenes.part("b", tell=False) == {} and len(told) == 1 and not room.log, "no scene: nothing changes"
    assert room.scenes.order["part"] == "b"
    await room.place(50, 20, 2)
    await room.place(50, 20, 0)
    assert await room.scenes.part("a", tell=False) == {"asks": "One"} and room.scenes.order["part"] == "a" and not room.scenes.going
    with pytest.raises(LiveThere):
        await room.scenes.part("a")
    with pytest.raises(LightError, match="Garage isn't on this computer"):
        await room.scenes.part("c")
    with pytest.raises(LightError):
        await room.scenes.part("d")
    # Or only the lights, from a look
    look = await room.lights.save_look("Evening")
    used = []
    monkeypatch.setattr(room.lights, "use_look", lambda look, **_: used.append(look))
    room.log.clear()
    await room.scenes.set_order({**order, "parts": [{"id": "a", "name": "Intro", "look": look["id"], "look_name": "Evening"}, {"id": "b", "name": "Ride", "look": "x", "look_name": "Dawn"}]})
    assert await room.scenes.part("a", tell=False) == {} and used == [look["id"]] and not room.scenes.going
    with pytest.raises(LightError, match="Dawn isn't on this computer"):
        await room.scenes.part("b")
    for bad in ({"project": "p"}, {"project": "p", "name": "x", "parts": [{}]}, {"project": "p", "name": "x", "parts": 3}):
        with pytest.raises(LightError):
            await room.scenes.set_order(bad)
    await room.scenes.set_order({})
    assert room.scenes.order is None


async def test_over_http(room, aiohttp_client):
    cam = room.manager.get(room.cams[2])
    await cam.frames.put(JPEG)
    client = await aiohttp_client(make_app(room.manager))
    for c in room.manager.cameras:
        c.state.connected = True
    await room.place(10, 20, 0)
    r = await (await client.post("/api/scenes", json={"name": "Desk", **ALL})).json()
    assert r["ok"], r
    at = f"/api/scenes/{r['id']}"
    assert (await client.post("/api/scenes", json={"name": "Desk", **ALL})).status == 409
    saved = (await (await client.get("/api/scenes")).json())["scenes"][0]
    assert room.cams[2] in saved["pictures"]
    assert (await client.get(f"{at}/pictures/{room.cams[2]}.jpg")).status == 200
    assert (await client.get(f"{at}/pictures/room.jpg")).status == 404
    assert (await client.post(f"{at}/room", data=b"GIF89a")).status == 400
    assert (await client.post(f"{at}/room", data=JPEG)).status == 200
    assert await (await client.get(f"{at}/pictures/room.jpg")).read() == JPEG
    assert (await client.get(f"{at}/pictures/..%2Fconfig.jpg")).status == 404
    await room.place(50, 20, 2)
    await room.place(50, 20, 0)
    r = await client.post(f"{at}/go")
    said = await r.json()
    assert r.status == 409 and said["live"]["name"] == "One" and [c["name"] for c in said["cameras"]] == ["Two", "Three"]
    assert (await client.patch(at, json={"name": "At the desk"})).status == 200
    assert (await client.put("/api/scenes/order", json={"project": "p", "name": "Bike", "parts": []})).status == 200
    assert (await client.post("/api/scenes/stop")).status == 200
    assert (await client.delete(at)).status == 200 and (await client.post(f"{at}/go")).status == 400
    assert not list(room.scenes.pictures.glob("*.jpg"))


async def test_a_demo_leaves_nothing(tmp_path):
    m = CameraManager(None)
    folder = m.scenes.pictures
    assert folder.is_dir() and m.snapshot()["scenes"]["scenes"] == []
    await m.stop()
    assert not folder.exists()
    m = CameraManager(None)
    m.no_kit()
    assert m.snapshot()["scenes"] is None
    await m.stop()


async def test_deleted_and_put_back(room, tmp_path):
    desk, machine = await two_scenes(room)
    scenes, gone = room.scenes, room.lights.gone
    pictures = {what: scenes.picture(desk["id"], what).read_bytes() for what in desk["pictures"]}
    await scenes.photo(desk["id"], JPEG)
    was = json.loads(json.dumps(desk))
    undo = await scenes.remove(desk["id"])
    assert [s["id"] for s in scenes.scenes] == [machine["id"]] and not list((tmp_path / "scenes").glob(f"{desk['id']}-*"))
    assert [(e["kind"], e["name"], e["thing"]) for e in gone.shown()] == [("scene", "At the desk", desk["id"])]
    # Another one has its name by now, and Multicam was closed in between
    await scenes.keep({"name": "At the desk", **ALL})
    again = Scenes(tmp_path, lambda _m: None, room.manager, room.lights, room.kit)
    back = await again.restore(undo)
    assert back["id"] == was["id"] and back["name"] == "At the desk (2)" and back["lights"] == was["lights"] and back["places"] == was["places"]
    assert back["room"] is True and {what: again.picture(back["id"], what).read_bytes() for what in back["pictures"]} == pictures
    assert not gone.shown() and not list((tmp_path / "scenes").glob("removed-*"))
    with pytest.raises(LightError):
        await again.restore(undo)
    # For good
    undo = await again.remove(back["id"])
    await again.forget(undo)
    assert not gone.kept and not list((tmp_path / "scenes").glob("removed-*")) and not list((tmp_path / "scenes").glob(f"{back['id']}-*"))


async def test_undoing_a_save_over(room):
    desk, _ = await two_scenes(room)
    lights, places = json.loads(json.dumps([desk["lights"], desk["places"]]))
    assert room.scenes.undo == ""
    await room.place(33, 44, 1, brightness=5)
    now = await room.scenes.keep({"id": desk["id"], "name": "Desk two", **ALL})
    assert now["lights"]["key"]["brightness"] == 5 and not room.lights.gone.shown(), "saved over isn't deleted"
    back = await room.scenes.restore(room.scenes.undo)
    assert [back["lights"], back["places"]] == [lights, places] and (back["id"], back["name"]) == (desk["id"], "Desk two")
    assert len(room.scenes.scenes) == 2 and room.scenes.get(desk["id"]) is back


async def test_a_scene_as_a_look(room, aiohttp_client):
    desk, _ = await two_scenes(room)
    desk["animation"] = {"any": "thing"}      # something about its lights that is newer than this
    client = await aiohttp_client(make_app(room.manager))
    look = (await (await client.post("/api/looks", json={"scene": desk["id"]})).json())["id"]
    made = room.lights.look(look)
    assert made == {"id": look, "name": "At the desk", "project": "", "lights": desk["lights"], "animation": {"any": "thing"}}
    made["lights"]["key"]["brightness"] = 1
    assert desk["lights"]["key"]["brightness"] == 80
    assert (await client.post("/api/looks", json={"scene": desk["id"]})).status == 409
    assert (await client.post("/api/looks", json={"scene": desk["id"], "name": "Desk light"})).status == 200
    kit = await room.scenes.keep({"name": "Kit", "kit": True})
    assert (await client.post("/api/looks", json={"scene": kit["id"]})).status == 400
    # Deleted, listed and back, for a page and for Studio
    undo = (await (await client.delete(f"/api/scenes/{desk['id']}")).json())["undo"]
    look_undo = (await (await client.delete(f"/api/looks/{look}")).json())["undo"]
    listed = (await (await client.get("/api/removed")).json())["removed"]
    assert [(e["id"], e["kind"]) for e in listed] == [(look_undo, "look"), (undo, "scene")]
    r = await (await client.post(f"/api/removed/{undo}/restore")).json()
    assert (r["kind"], r["id"], r["name"]) == ("scene", desk["id"], "At the desk")
    assert (await client.delete(f"/api/removed/{look_undo}")).status == 200
    assert (await client.post(f"/api/removed/{look_undo}/restore")).status == 400
    assert (await (await client.get("/api/removed")).json())["removed"] == []


async def test_archived_ones_stay_for_good(room, aiohttp_client, monkeypatch):
    desk, machine = await two_scenes(room)
    client = await aiohttp_client(make_app(room.manager))
    look = (await (await client.post("/api/looks", json={"scene": desk["id"]})).json())["id"]
    kept = (await (await client.delete(f"/api/scenes/{desk['id']}?archive=1")).json())["undo"]
    also = (await (await client.delete(f"/api/looks/{look}?archive=1")).json())["undo"]

    async def states():
        return {e["id"]: e["state"] for e in (await (await client.get("/api/removed")).json())["removed"]}
    assert await states() == {kept: "archived", also: "archived"}
    # From the Archive to the recycle bin
    assert (await client.post(f"/api/removed/{also}/state", json={"state": "deleted"})).status == 200
    assert (await client.post(f"/api/removed/{also}/state", json={"state": "x"})).status == 400
    # With no room for another, a deleted one goes, and never one that is archived
    monkeypatch.setitem(gone_module.MOST, gone_module.DELETED, 1)
    last = (await (await client.delete(f"/api/scenes/{machine['id']}")).json())["undo"]
    assert await states() == {last: "deleted", kept: "archived"}
    assert (await client.post(f"/api/removed/{kept}/restore")).status == 200
    assert room.scenes.get(desk["id"])["name"] == "At the desk"
