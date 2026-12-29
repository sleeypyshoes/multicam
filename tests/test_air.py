"""Blinds, fans and air conditioning from Home Assistant: only what was picked, never by itself during a recording."""
import asyncio
import json

import pytest

from multicam import air, homeassistant
from multicam.lights import LightError, Lights
from multicam.manager import CameraManager
from multicam.server import make_app
from tests.fake_home import KEY, FakeHome


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(homeassistant, "AGAIN", (0.05, 0.1))
    monkeypatch.setattr(air, "STARTS", 0.5)
    monkeypatch.setattr(air, "LOOK_AGAIN", 0.05)


@pytest.fixture
async def house(aiohttp_server):
    home = FakeHome()
    server = await aiohttp_server(home.app())
    home.url = f"http://127.0.0.1:{server.port}"
    return home


async def until(true, what="it"):
    for _ in range(100):
        if true():
            return
        await asyncio.sleep(0.03)
    raise AssertionError(f"waited for {what}")


async def linked(house, folder, *entities):
    lights = Lights(folder, lambda msg: None)
    await lights.link_home(house.url, KEY)
    ids = [(await lights.add_home(e))["id"] for e in entities]
    await until(lambda: lights.home.ready and all(x["state"] for x in lights.to_dict()["air"]), "Home Assistant")
    return lights, *ids


def seen(lights, which):
    return next(x for x in lights.to_dict()["air"] if x["id"] == which)


async def test_what_is_offered(house, tmp_path):
    """No garage door or gate, no heating and no lock. A cover that doesn't say what it is, is offered as one to ask about."""
    lights, _ = await linked(house, tmp_path, "cover.window")
    found = {f["entity"]: f for f in await lights.find_home()}
    assert {e: f["kind"] for e, f in found.items() if f["air"]} == {"cover.window": "blind", "cover.curtain": "blind", "cover.who_knows": "blind", "fan.studio": "fan", "climate.studio": "air"}
    assert [e for e, f in found.items() if f["unsure"]] == ["cover.who_knows"]
    assert found["cover.window"]["added"] and not found["cover.curtain"]["added"]
    for never in ("cover.garage", "cover.side", "climate.heating", "lock.front_door"):
        assert never not in found
        with pytest.raises(LightError):
            await lights.add_home(never)
    assert house.asked_for[-1] == {"cover.window"} and house.calls == []
    with pytest.raises(homeassistant.HomeError):
        await lights.home.call("cover.garage", "cover", "open_cover", {})
    await lights.close()


async def test_a_blind_that_home_assistant_does_not_describe(house, tmp_path):
    """Many blinds have no device_class. One is added once the person has said it is a blind, and then works like any other."""
    lights, _ = await linked(house, tmp_path, "cover.window")
    with pytest.raises(LightError, match="doesn't say what that is"):
        await lights.add_home("cover.who_knows")
    with pytest.raises(LightError, match="doesn't say what that is"):
        await lights.add_home("cover.who_knows", sure="yes")      # only a real yes
    assert "cover.who_knows" not in lights.air.entities() and house.calls == []
    blind = (await lights.add_home("cover.who_knows", sure=True))["id"]
    assert next(f for f in await lights.find_home() if f["entity"] == "cover.who_knows")["added"]
    await until(lambda: seen(lights, blind)["state"] is not None, "its state")
    lights.air.set(blind, {"open": 100})
    await until(lambda: house.calls and house.calls[-1] == ("open_cover", "cover.who_knows", {}))
    with pytest.raises(LightError):      # saying sure never lets a garage door or a gate in
        await lights.add_home("cover.garage", sure=True)
    with pytest.raises(LightError):
        await lights.add_home("cover.side", sure=True)
    await lights.close()


def test_which_covers_are_asked_about():
    """No device_class: asked about, unless the name says garage, gate or door and not blind."""
    asked = lambda entity, **a: homeassistant.unsure(entity, a)
    assert asked("cover.blinds", friendly_name="Blinds") and asked("cover.bedroom", friendly_name="Bedroom")
    assert asked("cover.patio_door_blind", friendly_name="Patio door blind") and asked("cover.x", friendly_name="Gate curtain")
    for name in ("Garage", "Side gate", "Front Door", "GARAGE DOOR"):
        assert not asked("cover.x", friendly_name=name) and homeassistant.air_kind("cover.x", {"friendly_name": name}) == ""
    assert not asked("cover.garage_1", friendly_name="Left")
    assert not asked("cover.window", friendly_name="Window", device_class="blind") and not asked("cover.g", friendly_name="G", device_class="garage")
    assert not asked("light.blinds", friendly_name="Blinds") and not asked("fan.studio")
    assert homeassistant.air_kind("cover.blinds", {"friendly_name": "Blinds"}) == "blind"
    assert homeassistant.air_kind("cover.g", {"device_class": "garage", "friendly_name": "Blind"}) == ""


async def test_a_blind(house, tmp_path):
    lights, blind, curtain = await linked(house, tmp_path, "cover.window", "cover.curtain")
    assert seen(lights, blind)["state"] == {"open": 100} and seen(lights, blind)["can"] == {"position": True, "stop": True}
    for given in (70, 40):      # a slider: only the last of them is sent
        lights.air.set(blind, {"open": given})
    assert seen(lights, blind)["to"] == {"open": 40}
    await until(lambda: seen(lights, blind)["state"] == {"open": 40} and not seen(lights, blind)["to"])
    assert house.calls == [("set_cover_position", "cover.window", {"position": 40})]
    lights.air.set(blind, {"stop": True})
    await until(lambda: house.calls[-1][0] == "stop_cover")
    with pytest.raises(LightError, match="0 or 100"):
        lights.air.set(curtain, {"open": 50})
    lights.air.set(curtain, {"open": 0})
    await until(lambda: seen(lights, curtain)["state"] == {"open": 0})
    assert house.calls[-1] == ("close_cover", "cover.curtain", {})
    with pytest.raises(LightError):
        lights.air.set(curtain, {"stop": True})
    for wrong in ({}, {"open": 101}, {"open": True}, {"on": True}, None):
        with pytest.raises(LightError):
            lights.air.set(blind, wrong)
    await lights.close()


async def test_a_blind_that_does_not_move_says_so(house, tmp_path):
    lights, blind = await linked(house, tmp_path, "cover.window")
    house.stuck.add("cover.window")
    lights.air.set(blind, {"open": 0})
    await until(lambda: seen(lights, blind)["problem"], "the problem")
    assert "didn't move" in seen(lights, blind)["problem"] and seen(lights, blind)["state"] == {"open": 100}
    house.stuck.clear()
    lights.air.set(blind, {"open": 0})
    await until(lambda: seen(lights, blind)["state"] == {"open": 0} and not seen(lights, blind)["to"])
    assert not seen(lights, blind)["problem"]
    await lights.close()


async def test_a_fan_and_air_conditioning(house, tmp_path):
    lights, fan, cool = await linked(house, tmp_path, "fan.studio", "climate.studio")
    lights.air.set(fan, {"on": True, "speed": 66})
    await until(lambda: seen(lights, fan)["state"] == {"on": True, "speed": 66})
    lights.air.set(fan, {"speed": 100})
    await until(lambda: seen(lights, fan)["state"] == {"on": True, "speed": 100})
    lights.air.set(fan, {"on": False})
    await until(lambda: seen(lights, fan)["state"] == {"on": False})
    assert [c[0] for c in house.calls] == ["turn_on", "set_percentage", "turn_off"]
    assert seen(lights, cool)["can"] == {"modes": ["cool", "fan_only"], "temp": [16, 30, 0.5]} and seen(lights, cool)["warm"] == 24.5
    lights.air.set(cool, {"on": True, "temp": 19.5})
    await until(lambda: seen(lights, cool)["state"] == {"on": True, "mode": "cool", "temp": 19.5})
    lights.air.set(cool, {"mode": "fan_only"})
    await until(lambda: seen(lights, cool)["state"]["mode"] == "fan_only")
    lights.air.set(cool, {"on": False})
    await until(lambda: seen(lights, cool)["state"]["on"] is False)
    for wrong in ({"temp": 45}, {"mode": "heat"}, {"mode": 3}):
        with pytest.raises(LightError):
            lights.air.set(cool, wrong)
    await lights.close()


async def test_a_look_has_only_what_was_ticked(house, tmp_path):
    lights, _, blind, fan = await linked(house, tmp_path, "light.desk", "cover.window", "fan.studio")
    plain = await lights.save_look("Plain")
    assert "air" not in plain
    lights.air.set(blind, {"open": 0})
    await until(lambda: seen(lights, blind)["state"] == {"open": 0} and not seen(lights, blind)["to"])
    look = await lights.save_look("Dark", air=[blind])
    assert look["air"] == {blind: {"kind": "blind", "open": 0}}
    lights.air.set(blind, {"open": 80})
    await until(lambda: seen(lights, blind)["state"] == {"open": 80} and not seen(lights, blind)["to"])
    assert lights.use_look(plain["id"]) == []
    # Saved over without a word about it: it keeps what it had, as it is now
    assert (await lights.save_look("Dark", replace=True))["air"] == {blind: {"kind": "blind", "open": 80}}
    await lights.save_look("Dark", replace=True, air=[])
    assert "air" not in look
    look["air"] = {blind: {"kind": "blind", "open": 0}}
    await lights.save()
    again = Lights(tmp_path, lambda msg: None)
    assert again.looks[-1]["air"] == look["air"] and again.air.all == lights.air.all
    assert "Window blind is closing" in lights.use_look(look["id"])[0]
    await until(lambda: seen(lights, blind)["state"] == {"open": 0} and not seen(lights, blind)["to"])
    await lights.put_back()      # Undo brings the blind back too
    await until(lambda: seen(lights, blind)["state"] == {"open": 80} and not seen(lights, blind)["to"])
    lights.use_look(look["id"], 0.1)
    await until(lambda: seen(lights, blind)["state"] == {"open": 0} and not seen(lights, blind)["to"])
    assert not any(c[1] == "fan.studio" for c in house.calls)
    await lights.air.remove(blind)
    assert look["air"] == {} and "cover.window" not in lights.home._picked()
    with pytest.raises(LightError):
        await lights.save_look("Gone", air=[blind])
    await lights.unlink_home()
    assert lights.air.all == []
    await lights.close()


async def test_nothing_moves_by_itself_while_a_camera_records(house, tmp_path):
    lights, _, blind = await linked(house, tmp_path, "light.desk", "cover.window")
    look = await lights.save_look("Dark")
    look["air"] = {blind: {"kind": "blind", "open": 0}}
    lights.air.recording = lambda: True
    assert lights.use_look(look["id"]) == ["Window blind stays as it is while a camera records"]
    lights.air.recording = lambda: False
    lights.cue({"look": "Dark"})      # a script never moves it, also when nothing records
    await asyncio.sleep(0.3)
    assert not any(c[1] == "cover.window" for c in house.calls)
    lights.air.recording = lambda: True
    lights.air.set(blind, {"open": 50})      # a person who asks for the blind itself gets it
    await until(lambda: seen(lights, blind)["state"] == {"open": 50})
    await lights.close()


async def test_blinds_go_back_when_filming_is_over(house, tmp_path):
    lights, _, blind, fan = await linked(house, tmp_path, "light.desk", "cover.window", "fan.studio")
    dark, half = await lights.save_look("Dark"), await lights.save_look("Half")
    dark["air"], half["air"] = {blind: {"kind": "blind", "open": 0}, fan: {"kind": "fan", "on": True, "speed": 33}}, {blind: {"kind": "blind", "open": 50}}
    still = lambda at: until(lambda: seen(lights, blind)["state"] == {"open": at} and not seen(lights, blind)["to"], f"the blind at {at}")
    lights.use_look(dark["id"], filming=True)
    lights.air.filming(True)
    await still(0)
    lights.use_look(half["id"], filming=True)      # the next part
    await still(50)
    records = [True]
    lights.air.recording = lambda: records[0]
    lights.air.filming(False)
    await asyncio.sleep(0.2)
    assert seen(lights, blind)["state"] == {"open": 50}      # not while a camera still records
    records[0] = False
    await still(100)
    assert seen(lights, fan)["state"]["on"]      # only blinds go back
    lights.use_look(dark["id"], filming=True)
    await still(0)
    lights.air.set(blind, {"open": 20})      # by hand meanwhile: it is as they want it
    await still(20)
    lights.air.filming(False)
    await asyncio.sleep(0.2)
    assert seen(lights, blind)["state"] == {"open": 20}
    await lights.close()


async def test_over_the_web_and_on_the_map(house, tmp_path, aiohttp_client):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"cameras": []}), encoding="utf-8")
    manager = CameraManager(config)
    client = await aiohttp_client(make_app(manager))

    async def ask(method, path, body=None):
        r = await client.request(method, path, json=body)
        said = await r.json()
        assert r.status == 200, said
        return said
    await ask("POST", "/api/lights/home", {"url": house.url, "token": KEY})
    blind = (await ask("POST", "/api/lights/home/add", {"entity": "cover.window"}))["id"]
    fan = (await ask("POST", "/api/lights/home/add", {"entity": "fan.studio"}))["id"]
    await ask("POST", "/api/lights/home/add", {"entity": "light.desk"})
    await until(lambda: manager.lights.home.ready and seen(manager.lights, blind)["state"])
    things = {t["id"]: t for t in (await ask("GET", "/api/room"))["things"]}
    assert (things[blind]["group"], things[blind]["shown"], things[fan]["shown"]) == ("air", True, False)
    await ask("POST", "/api/room", {"things": {blind: {"x": 0.04, "y": 1.2, "len": 1.4}, fan: {"shown": True}}})
    things = {t["id"]: t for t in (await ask("GET", "/api/room"))["things"]}
    assert things[blind]["len"] == 1.4 and "Daylight" in things[blind]["says"] and things[fan]["shown"]
    await ask("PATCH", f"/api/air/{blind}", {"name": "Big blind"})
    await ask("POST", f"/api/air/{blind}/state", {"open": 0})
    await until(lambda: seen(manager.lights, blind)["state"] == {"open": 0} and not seen(manager.lights, blind)["to"])
    look = (await ask("POST", "/api/looks", {"name": "Dark", "air": [blind]}))["id"]
    await ask("POST", f"/api/air/{blind}/state", {"open": 100})
    await until(lambda: seen(manager.lights, blind)["state"] == {"open": 100} and not seen(manager.lights, blind)["to"])
    # A part of a running order with that look, and the end of filming
    order = {"project": "p", "name": "Bike", "parts": [{"id": "one", "name": "Intro", "look": look, "look_name": "Dark"}], "part": "one"}
    await ask("PUT", "/api/scenes/order", order)
    await ask("POST", "/api/scenes/part", {"part": "one", "tell": False})
    await until(lambda: seen(manager.lights, blind)["state"] == {"open": 0} and not seen(manager.lights, blind)["to"])
    await ask("PUT", "/api/scenes/order", {})
    await until(lambda: seen(manager.lights, blind)["state"] == {"open": 100}, "the blind to go back")
    # A scene can have it too
    scene = (await ask("POST", "/api/scenes", {"name": "Bright", "lights": True, "kit": False, "live": False, "seconds": 0, "air": [blind]}))["id"]
    assert manager.scenes.get(scene)["air"] == {blind: {"kind": "blind", "open": 100}}
    await until(lambda: not seen(manager.lights, blind)["to"])
    await ask("POST", f"/api/air/{blind}/state", {"open": 10})
    await until(lambda: seen(manager.lights, blind)["state"] == {"open": 10} and not seen(manager.lights, blind)["to"])
    await ask("POST", f"/api/scenes/{scene}/go", {})
    await until(lambda: seen(manager.lights, blind)["state"] == {"open": 100})
    await ask("DELETE", f"/api/air/{fan}")
    assert fan not in {t["id"] for t in (await ask("GET", "/api/room"))["things"]}
    assert KEY not in json.dumps(await ask("GET", "/api/lights"))
