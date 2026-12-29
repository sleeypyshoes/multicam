"""Home Assistant's lights among the studio lights, with a made-up Home Assistant (fake_home.py)."""
import asyncio
import json
import os

import pytest
from aiohttp import web

from multicam import homeassistant as H
from multicam import lights as L
from multicam.homeassistant import HomeError, at_home, can, changed, clean_url, white_as_colour
from multicam.lights import LightError, Lights
from multicam.manager import CameraManager
from multicam.server import make_app

from fake_home import KEY, FakeHome
from test_freestyle import until


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, seconds in (("GAP", 0.01), ("SETTLED", 0.01)):
        monkeypatch.setattr(L, name, seconds)
    monkeypatch.setattr(H, "STEP", 0.02)
    monkeypatch.setattr(H, "AGAIN", (0.05, 0.1))


@pytest.fixture
async def house(aiohttp_server):
    fake = FakeHome()
    fake.server = await aiohttp_server(fake.app())
    fake.url = f"http://127.0.0.1:{fake.server.port}"
    return fake


async def linked(house, tmp_path, *entities):
    lights = Lights(tmp_path, lambda msg: None)
    await lights.link_home(house.url, KEY)
    ids = [(await lights.add_home(e))["id"] for e in entities]
    if entities:
        await until(lambda: lights.home.ready, "the connection")
    return lights, *ids


async def idle(lights):
    await until(lambda: all(t.done() for t in lights._work.values()), "the lights")


async def test_only_what_was_picked_is_listened_to_or_switched(house, tmp_path):
    lights, desk, plug = await linked(house, tmp_path, "light.desk", "switch.softbox")
    lights.set_all(True)
    await idle(lights)
    assert {c[1] for c in house.calls} == {"light.desk", "switch.softbox"}
    assert all(names and names <= {"light.desk", "switch.softbox"} for names in house.asked_for)
    for entity in ("light.hall", "lock.front_door", "switch.drive"):
        with pytest.raises(HomeError):
            await lights.home.send(entity, dict(L.START))
    with pytest.raises(LightError):
        await lights.add_home("lock.front_door")
    before = len(house.calls)
    await lights.remove(plug)
    assert house.asked_for[-1] == {"light.desk"}
    with pytest.raises(HomeError):
        await lights.home.send("switch.softbox", dict(L.START))
    # With nothing picked it isn't connected at all: naming nothing would mean everything
    await lights.remove(desk)
    await until(lambda: not house.told, "the end of the connection")
    assert len(house.calls) == before
    await lights.close()


async def test_adding_one_changes_nothing_in_the_house(house, tmp_path):
    lights, strip = await linked(house, tmp_path, "light.strip")
    await until(lambda: lights.get(strip)["state"]["on"], "how it is set")
    assert lights.get(strip)["state"] == {**L.START, "mode": "colour", "brightness": 10, "hue": 12, "saturation": 100}
    assert house.calls == [] and lights.get(strip)["kind"] == "colour"
    await lights.close()


async def test_the_list_to_pick_from(house, tmp_path):
    lights, _ = await linked(house, tmp_path, "light.hall")
    found = await lights.find_home()
    assert [(f["name"], f["area"], f["kind"], f["plug"], f["away"], f["added"]) for f in found] == [
        ("Hall", "Hallway", "dim", False, False, True), ("LED strip", "Studio", "colour", False, False, False),
        ("Desk lamp", "", "colour", False, False, False), ("Old lamp", "", "dim", False, True, False),
        ("Air conditioning", "", "air", False, False, False), ("Curtain", "", "blind", False, False, False), ("Something that opens", "", "blind", False, False, False), ("Studio fan", "", "fan", False, False, False),
        ("Window blind", "", "blind", False, False, False),
        ("Backup drive", "", "switch", True, False, False), ("Softbox plug", "", "switch", True, False, False)]
    assert [f["name"] for f in found if f["unsure"]] == ["Something that opens"]      # a cover that doesn't say what it is: asked about
    with pytest.raises(LightError, match="already"):
        await lights.add_home("light.hall")
    await lights.close()


async def test_what_is_sent_for_each_kind(house, tmp_path):
    lights, desk, strip, hall, plug = await linked(house, tmp_path, "light.desk", "light.strip", "light.hall", "switch.softbox")
    lights.set(desk, {"on": True, "mode": "white", "kelvin": 5600, "brightness": 40})
    lights.set(strip, {"on": True, "mode": "white", "kelvin": 3200, "brightness": 100})
    lights.set(hall, {"on": True, "brightness": 1})
    lights.set(plug, {"on": True})
    await idle(lights)
    sent = {entity: (service, data) for service, entity, data in house.calls}
    assert sent == {"light.desk": ("turn_on", {"brightness": 102, "color_temp_kelvin": 5600, "transition": H.STEP}),
                    "light.strip": ("turn_on", {"brightness": 255, "color_temp_kelvin": 3200, "transition": H.STEP}),
                    "light.hall": ("turn_on", {"brightness": 3}), "switch.softbox": ("turn_on", {})}
    await asyncio.sleep(0.1)
    # What the lamps round doesn't move the sliders, and a white that a strip mixes from colours is still white here
    assert lights.get(desk)["state"]["kelvin"] == 5600
    assert (lights.get(strip)["state"]["mode"], lights.get(strip)["state"]["kelvin"]) == ("white", 3200)
    lights.set(desk, {"mode": "colour", "hue": 210, "saturation": 80})
    lights.set(plug, {"on": True})      # is on already
    house.calls.clear()
    await idle(lights)
    assert house.calls == [("turn_on", "light.desk", {"brightness": 102, "hs_color": [210, 80], "transition": H.STEP})]
    assert (lights.get(desk)["state"]["hue"], lights.get(desk)["state"]["saturation"]) == (210, 80)
    # Down to nothing is off there, and stays "on at 0" here, so that it comes up again
    lights.set(hall, {"brightness": 0})
    await idle(lights)
    assert house.states["light.hall"][0] == "off" and lights.get(hall)["state"]["on"] is True
    lights.set(hall, {"brightness": 30})
    await idle(lights)
    assert house.states["light.hall"][:1] == ["on"]
    await lights.close()


async def test_changes_made_in_the_house_show(house, tmp_path):
    lights, desk = await linked(house, tmp_path, "light.desk")
    await house.now("light.desk", "on", {"brightness": 128, "color_mode": "color_temp", "color_temp_kelvin": 2700})
    await until(lambda: lights.get(desk)["state"] == {**L.START, "kelvin": 2700}, "the change")
    await house.now("light.desk", "unavailable", {})
    await until(lambda: lights.to_dict()["lights"][0]["status"] == "away", "that it is away")
    assert "wall" in lights.to_dict()["lights"][0]["problem"]
    await house.now("light.desk", "off", {})
    await until(lambda: lights.to_dict()["lights"][0]["status"] == "ok" and not lights.get(desk)["state"]["on"], "that it is back")
    assert house.calls == []
    # Changed there while a command from here is on its way: what holds in the end is what the house says
    house.slow = 0.1
    lights.set(desk, {"on": True, "brightness": 70})
    await asyncio.sleep(0.05)
    house.slow = 0
    await until(lambda: house.calls, "the command")
    await house.now("light.desk", "off", {})
    await idle(lights)
    await until(lambda: not lights.get(desk)["state"]["on"], "the news from the house")
    await asyncio.sleep(0.2)
    assert lights.get(desk)["state"]["on"] is False      # and nothing that was on its way turns it back
    await lights.close()


async def test_a_look_and_a_fade(house, tmp_path):
    lights, desk, plug = await linked(house, tmp_path, "light.desk", "switch.softbox")
    lights.set(desk, {"on": True, "brightness": 80, "kelvin": 5000})
    lights.set(plug, {"on": True})
    await idle(lights)
    look = await lights.save_look("Interview")
    lights.set_all(False)
    await idle(lights)
    lights.use_look(look["id"])
    await idle(lights)
    assert house.states["light.desk"][1]["brightness"] == 204 and house.states["switch.softbox"][0] == "on"
    house.calls.clear()
    await lights.fade({desk: {**L.START, "on": False}, plug: {**L.START, "on": False}}, 0.3)
    await idle(lights)
    steps = [c for c in house.calls if c[1] == "light.desk"]
    assert 4 <= len(steps) <= 17 and steps[-1][0] == "turn_off"      # one each STEP at most, not one each step of the fade
    assert [c[0] for c in house.calls if c[1] == "switch.softbox"] == ["turn_off"]      # a plug doesn't fade
    await lights.close()


async def test_the_connection_comes_back(house, tmp_path):
    lights, desk = await linked(house, tmp_path, "light.desk")
    await house.drop()
    await until(lambda: not lights.home.ready, "the loss")
    await until(lambda: lights.home.ready and lights.to_dict()["lights"][0]["status"] == "ok", "the connection")
    lights.set(desk, {"on": True})
    await idle(lights)
    assert house.states["light.desk"][0] == "on"
    await lights.close()
    # And it is there again the next time Multicam starts
    again = Lights(tmp_path, lambda msg: None)
    again.home.watch()
    await until(lambda: again.to_dict()["lights"][0]["status"] == "ok", "the light")
    await again.close()


async def test_a_refused_key_is_not_tried_again(house, tmp_path):
    lights, _ = await linked(house, tmp_path, "light.desk")
    house.key, tries = "another", house.tries
    await house.drop()
    await until(lambda: "access key" in lights.home.problem, "the refusal")
    await asyncio.sleep(0.4)
    assert house.tries == tries + 1
    assert "access key" in lights.to_dict()["lights"][0]["problem"]
    await lights.close()


async def test_the_key_is_kept_and_never_shown(house, tmp_path, aiohttp_client, caplog):
    caplog.set_level("DEBUG")
    mgr = CameraManager(tmp_path / "config.json")
    client = await aiohttp_client(make_app(mgr))
    assert (await client.get("/api/lights/home")).status == 400
    for bad in ({}, {"url": house.url}, {"url": house.url, "token": "short"}, {"url": house.url, "token": "x" * 40}, {"url": "", "token": KEY}):
        r = await client.post("/api/lights/home", json=bad)
        assert r.status == 400 and KEY not in await r.text()
    assert not (tmp_path / H.FILE).exists()
    assert (await client.post("/api/lights/home", json={"url": house.url + "/lovelace/0", "token": f" {KEY}\n"})).status == 200
    assert json.loads((tmp_path / H.FILE).read_text()) == {"url": house.url, "token": KEY}
    if os.name != "nt":
        assert (tmp_path / H.FILE).stat().st_mode & 0o077 == 0
    light = (await (await client.post("/api/lights/home/add", json={"entity": "light.desk"})).json())["id"]
    assert (await client.post(f"/api/lights/{light}/state", json={"on": True})).status == 200
    await until(lambda: house.calls, "the light")
    said = [await (await client.get(p)).text() for p in ("/api/lights", "/api/lights/home", "/api/state")]
    given = await mgr.carry.give()
    assert not any(KEY in s for s in (*said, json.dumps(given), caplog.text))
    assert json.loads(said[0])["home"] == {"linked": True, "url": house.url, "problem": ""}
    assert (await client.delete("/api/lights/home")).status == 200
    assert not (tmp_path / H.FILE).exists() and mgr.lights.lights == []


async def test_carried_to_another_computer_without_the_key(house, tmp_path):
    for x in "ab":
        (tmp_path / x).mkdir()
    a, b = (CameraManager(tmp_path / x / "config.json") for x in "ab")
    await a.lights.link_home(house.url, KEY)
    await a.lights.add_home("light.desk")
    took = await b.carry.take(await a.carry.give())
    assert took["lights"] == 1 and any("Home Assistant" in n for n in took["notes"])
    assert not (tmp_path / "b" / H.FILE).exists()
    assert "isn't connected on this computer" in b.lights.home.why_not("light.desk")
    await b.lights.link_home(house.url, KEY)
    await until(lambda: b.lights.home.ready, "the connection")
    # Letting go of the lights ends the connection
    await b.lights.let_go()
    assert not b.lights.home.ready
    for m in (a, b):
        await m.stop()


async def test_the_key_goes_nowhere_but_home(house, tmp_path, aiohttp_server, monkeypatch):
    assert all(at_home(a) for a in ("127.0.0.1", "192.168.1.5", "10.0.0.2", "::1", "fd00::1", "fe80::1%eth0", "::ffff:192.168.1.5"))
    assert not any(at_home(a) for a in ("8.8.8.8", "2a00:1450::1", "100.64.0.1", "::ffff:8.8.8.8", "0.0.0.0"))
    lights = Lights(tmp_path, lambda msg: None)
    for url in ("http://8.8.8.8:8123", "http://[2a00:1450::1]:8123"):
        with pytest.raises(LightError, match="home network"):
            await lights.link_home(url, KEY)
    # A name that leads out of the house
    loop = asyncio.get_running_loop()

    async def out(*_a, **_k):
        return [(2, 1, 6, "", ("8.8.8.8", 8123))]
    with monkeypatch.context() as m:
        m.setattr(loop, "getaddrinfo", out)
        with pytest.raises(LightError, match="home network"):
            await lights.link_home("http://home.example.com:8123", KEY)
    # One at home that sends on to somewhere else: the connection that was made in the end is what counts
    async def on(_request):
        raise web.HTTPFound(house.url + "/api/websocket")
    app = web.Application()
    app.router.add_get("/api/websocket", on)
    sender = await aiohttp_server(app)
    real, tries = at_home, house.tries
    seen = []

    def only_first(address):
        seen.append(address)
        return real(address) and len(seen) < 2
    with monkeypatch.context() as m:
        m.setattr(H, "at_home", only_first)
        with pytest.raises(LightError, match="home network"):
            await lights.link_home(f"http://127.0.0.1:{sender.port}", KEY)
    assert house.tries == tries
    # Something else that answers there
    with pytest.raises(LightError, match="isn't Home Assistant"):
        await lights.link_home(str(sender.make_url("/")).replace(str(sender.port), str((await aiohttp_server(web.Application())).port)), KEY)
    assert not (tmp_path / H.FILE).exists()


def test_addresses():
    assert clean_url(" homeassistant.local ") == "http://homeassistant.local:8123"
    assert clean_url("http://192.168.1.5:8123/lovelace/0?x=1") == "http://192.168.1.5:8123"
    assert clean_url("https://ha.example.com") == "https://ha.example.com:443" or clean_url("https://ha.example.com") == "https://ha.example.com"
    for bad in ("", None, 5, "ftp://x", "http://me:secret@home:8123", "http://", "a b", "http://x:99999"):
        with pytest.raises(HomeError):
            clean_url(bad)


def test_what_a_light_can_do():
    assert can("switch.x", {}) == ("switch", [2700, 6500])
    assert can("light.x", {"supported_color_modes": ["onoff"]})[0] == "switch"
    assert can("light.x", {"supported_color_modes": ["brightness"]})[0] == "dim"
    assert can("light.x", {"supported_color_modes": ["color_temp"], "min_color_temp_kelvin": 2202, "max_color_temp_kelvin": 6535}) == ("white", [2202, 6535])
    assert can("light.x", {"supported_color_modes": ["rgbw"]}) == ("colour", [2700, 6500])
    assert can("light.x", {}) == ("switch", [2700, 6500])      # not reached yet: put right once it is


def test_near_enough_is_the_same():
    state = {**L.START, "mode": "colour", "hue": 358, "saturation": 50}
    a = {"color_mode": "xy", "brightness": 128, "hs_color": [1.5, 47]}
    assert changed({"s": "on", "a": a}, state) == {}
    assert changed({"s": "on", "a": {**a, "hs_color": [30, 47]}}, state) == {"hue": 30}
    assert changed({"s": "off", "a": {}}, state) == {"on": False}
    assert changed({"s": "unknown", "a": {}}, {**state, "on": False}) == {}
    # As Home Assistant's own util/color.py: 2700 K and 6500 K
    assert [round(x) for x in white_as_colour(2700)] == [28, 66] or [round(x) for x in white_as_colour(2700)] == [28, 65]
    assert white_as_colour(6500)[1] < 3


async def test_a_demo_leaves_the_house_alone(aiohttp_client):
    client = await aiohttp_client(make_app(CameraManager(None)))
    assert (await (await client.get("/api/lights")).json())["home"] is None
    assert (await client.post("/api/lights/home", json={"url": "http://127.0.0.1:1", "token": KEY})).status == 400


async def test_nothing_is_lost_while_it_saves(house, tmp_path, monkeypatch):
    """A slow disk: what is changed during the save, here or in the house, still counts."""
    lights, desk = await linked(house, tmp_path, "light.desk")
    save, saving = lights.save, []

    async def slowly():
        saving.append(True)
        await asyncio.sleep(0.15)
        await save()

    monkeypatch.setattr(lights, "save", slowly)
    lights.set(desk, {"on": True, "brightness": 70})
    await until(lambda: saving, "the save")
    lights.set(desk, {"brightness": 20})
    await idle(lights)
    assert house.states["light.desk"][1]["brightness"] == 51
    saving.clear()
    lights.set(desk, {"brightness": 30})
    await until(lambda: saving, "the save")
    await house.now("light.desk", "off", {})
    await idle(lights)
    assert lights.get(desk)["state"]["on"] is False
    await lights.close()
