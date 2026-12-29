"""SmallRig's Bluetooth batteries, with a made-up radio. The bytes are from two real SmallRig-X99, 25 December 2026."""
import json

import pytest
from aiohttp import web

from multicam import batteries as B
from multicam import suite
from multicam.lights import LightError, Lights
from multicam.manager import CameraManager
from multicam.server import make_app

from test_freestyle import until


class FakeRadio:
    def __init__(self, **near):
        self.near, self.fails, self.scans = near, set(), 0

    async def scan(self):
        self.scans += 1
        return {address: (address, "SmallRig-X99") for address in self.near}

    async def read(self, device):
        if device in self.fails:
            raise OSError("dropped")
        return self.near[device], 25.9


async def add_all(lights, powers=""):
    """As a person who adds each one that is found: how many were new."""
    new = [f for f in await lights.find_batteries() if not f["id"]]
    for f in new:
        await lights.add_battery(f["key"], f"Battery {len(lights.batteries.all) + 1}", powers)
    return len(new)


def levels(lights):
    return {b["name"]: (b["percent"], b["low"], b["missed"]) for b in lights.to_dict()["batteries"]}


async def test_found_named_read_and_kept(tmp_path):
    radio = FakeRadio(a=92, b=3)
    lights = Lights(tmp_path, lambda msg: None, None, radio)
    assert await add_all(lights) == 2
    assert levels(lights) == {"Battery 1": (92, False, False), "Battery 2": (3, True, False)}
    await lights.change_battery(lights.batteries.all[1]["id"], {"name": " Spare  X99 "})
    assert await add_all(lights) == 0
    await lights.close()
    again = Lights(tmp_path, lambda msg: None, None, radio)
    assert levels(again) == {"Battery 1": (None, False, False), "Spare X99": (None, False, False)}
    await again.batteries.check()
    assert levels(again)["Spare X99"] == (3, True, False)
    await again.remove_battery(again.batteries.all[0]["id"])
    assert [b["name"] for b in json.loads((tmp_path / "batteries.json").read_text())] == ["Spare X99"]
    with pytest.raises(LightError):
        await again.remove_battery("gone")


async def test_one_that_is_off_or_drops_keeps_its_last_level(tmp_path):
    radio = FakeRadio(a=92, b=40)
    lights = Lights(tmp_path, lambda msg: None, None, radio)
    await add_all(lights)
    del radio.near["a"]
    radio.fails.add("b")
    await lights.batteries.check()
    assert levels(lights) == {"Battery 1": (92, False, True), "Battery 2": (40, False, True)}
    radio.fails.clear()
    radio.near["b"] = 38
    await lights.batteries.check()
    assert levels(lights)["Battery 2"] == (38, False, False)
    await lights.close()


async def test_a_low_level_from_before_is_no_warning(tmp_path):
    """A battery that isn't heard keeps its last level, and isn't called low by it."""
    radio = FakeRadio(a=1)
    lights = Lights(tmp_path, lambda msg: None, None, radio)
    await add_all(lights)
    assert levels(lights) == {"Battery 1": (1, True, False)}
    radio.fails.add("a")
    await lights.batteries.check()
    assert levels(lights) == {"Battery 1": (1, False, True)}
    radio.fails.clear()
    await lights.batteries.check()
    assert levels(lights) == {"Battery 1": (1, True, False)}
    await lights.close()


async def test_a_low_one_is_noticed_with_the_page_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "EVERY", 0.01)
    radio, told = FakeRadio(a=20), []
    lights = Lights(tmp_path, told.append, None, radio)
    lights.batteries.watch()
    assert lights.batteries._watch is None and radio.scans == 0      # none kept: Bluetooth is left alone
    await add_all(lights)
    radio.near["a"] = 14
    await until(lambda: told[-1]["batteries"][0]["low"], "the low battery")
    await lights.close()
    assert lights.batteries._watch is None


async def test_no_bluetooth_and_a_damaged_file(tmp_path):
    (tmp_path / "batteries.json").write_text("{broken")
    lights = Lights(tmp_path, lambda msg: None, None, FakeRadio())
    assert lights.to_dict()["batteries"] == []

    async def broken():
        raise OSError("no adapter")
    lights.batteries.radio.scan = broken
    with pytest.raises(LightError, match="Bluetooth"):
        await lights.find_batteries()
    assert lights.doing == ""


async def test_the_real_radio_reads_only(monkeypatch):
    values = {B.LEVEL: b"\x5c", B.TEMPERATURE: bytes.fromhex("d70a")}

    class Client:                      # it has no way to write, so an attempt would fail here
        def __init__(self, device, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def read_gatt_char(self, which):
            return values[which]
    monkeypatch.setattr("bleak.BleakClient", Client)
    assert await B.Radio().read(None) == (92, 27.8)
    values[B.LEVEL] = b"\xff"
    with pytest.raises(ValueError):
        await B.Radio().read(None)


async def test_only_what_is_picked_is_kept(tmp_path):
    """Looking adds nothing, so a neighbour's battery, or one that was removed, doesn't come back by itself."""
    radio = FakeRadio(a=92, b=40)
    lights = Lights(tmp_path, lambda msg: None, None, radio)
    radio.fails.add("b")
    found = await lights.find_batteries()
    assert [(f["model"], f["percent"], f["id"]) for f in found] == [("SmallRig-X99", 92, ""), ("SmallRig-X99", None, "")]
    assert lights.batteries.all == [] and not (tmp_path / "batteries.json").exists()
    one = await lights.add_battery(found[0]["key"], "Key", "")
    assert await lights.add_battery(found[0]["key"], "Again", "") is one and levels(lights) == {"Key": (92, False, False)}
    assert [f["id"] for f in await lights.find_batteries()] == [one["id"], ""]
    for key, name in ((found[1]["key"], "Old"), (None, "None")):
        with pytest.raises(LightError, match="Look again"):
            await lights.add_battery(key, name, "")
    await lights.remove_battery(one["id"])
    await lights.batteries.check()
    assert lights.batteries.all == []
    await lights.close()


async def test_there_is_room_for_so_many(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "MOST", 1)
    lights = Lights(tmp_path, lambda msg: None, None, FakeRadio(a=92, b=40))
    with pytest.raises(LightError, match="room for 1 "):
        await add_all(lights)
    await lights.close()


async def test_what_it_powers(tmp_path):
    """Kept in the file. One battery is on one thing: the one before it becomes a spare."""
    radio = FakeRadio(a=92, b=40)
    lights = Lights(tmp_path, lambda msg: None, None, radio)
    lights.other_kit = lambda: {"cam1"}
    await add_all(lights)
    a, b = lights.batteries.all
    await lights.change_battery(a["id"], {"powers": "cam1"})
    await lights.change_battery(b["id"], {"powers": "cam1", "name": "Camera"})
    assert (a["powers"], b["powers"], b["name"]) == ("", "cam1", "Camera")
    await lights.change_battery(a["id"], {"powers": B.PI})
    for wrong in ("gone", 3, None, ["cam1"]):
        with pytest.raises(LightError, match="Choose again"):
            await lights.change_battery(a["id"], {"powers": wrong, "name": "Not kept"})
    assert a["name"] == "Battery 1"
    await lights.close()
    again = Lights(tmp_path, lambda msg: None, None, radio)
    assert [(x["powers"], x["model"]) for x in again.to_dict()["batteries"]] == [("pi", "SmallRig-X99"), ("cam1", "SmallRig-X99")]


async def test_batteries_from_before_still_work(tmp_path):
    """The file of an older Multicam says nothing of what they power."""
    (tmp_path / "batteries.json").write_text(json.dumps([{"id": "x", "address": "a", "name": "Battery 1"}]))
    lights = Lights(tmp_path, lambda msg: None, None, FakeRadio(a=92))
    b = lights.to_dict()["batteries"][0]
    assert b["powers"] is None and b["model"] == ""
    await lights.batteries.check()
    assert lights.to_dict()["batteries"][0]["model"] == "SmallRig-X99"


async def test_a_removed_one_comes_back_with_undo(tmp_path):
    lights = Lights(tmp_path, lambda msg: None, None, FakeRadio(a=92, b=40))
    lights.other_kit = lambda: {"cam1"}
    await add_all(lights)
    a, b = lights.batteries.all
    await lights.change_battery(a["id"], {"powers": "cam1"})
    await lights.remove_battery(a["id"])
    await lights.put_back_battery(a["id"])
    assert lights.batteries.all == [a, b] and a["powers"] == "cam1" and levels(lights)["Battery 1"] == (92, False, False)
    await lights.remove_battery(a["id"])
    await lights.change_battery(b["id"], {"powers": "cam1"})      # on it meanwhile
    await lights.put_back_battery(a["id"])
    assert (a["powers"], b["powers"]) == ("", "cam1")
    await lights.remove_battery(a["id"])
    await add_all(lights)      # added again by hand: not there twice
    await lights.put_back_battery(a["id"])
    assert len(lights.batteries.all) == 2
    with pytest.raises(LightError, match="Add it again"):
        await lights.put_back_battery(a["id"])
    await lights.close()


async def test_the_pages_api(aiohttp_client):
    mgr = CameraManager(None)
    cam = await mgr.add({"driver": "dji_osmo", "options": {"address": "AA:BB:CC:DD:EE:FF"}, "name": "Sim", "enabled": False})
    client = await aiohttp_client(make_app(mgr))
    found = (await (await client.post("/api/batteries/find")).json())["found"]
    assert len(found) == 2 and not any("address" in f for f in found)
    for f in found:
        assert (await client.post("/api/batteries", json={"key": f["key"], "name": "Shelf"})).status == 200
    first = (await (await client.get("/api/lights")).json())["batteries"][0]
    assert first["percent"] == 92 and first["powers"] == "" and "address" not in first
    one = f"/api/batteries/{first['id']}"
    assert (await client.patch(one, json={"name": "Camera", "powers": cam.id})).status == 200
    assert (await client.patch(one, json={"name": ""})).status == 400
    assert (await client.patch(one, json={"powers": "gone"})).status == 400
    assert (await (await client.get("/api/lights")).json())["batteries"][0]["powers"] == cam.id
    assert (await client.post("/api/batteries/check")).status == 200
    assert (await client.delete(one)).status == 200
    assert (await client.delete(one)).status == 400
    assert (await (await client.post(f"{one}/restore")).json())["name"] == "Camera"
    assert (await client.post(f"{one}/restore")).status == 400
    for path in ("/find", "", f"/{first['id']}/restore"):
        assert (await client.post(f"/practice/api/batteries{path}")).status == 403


async def test_the_pis_own_battery(aiohttp_server, monkeypatch):
    """The PiPrompter on this Pi says it. Anything else than a good answer is no battery."""
    said = {"available": True, "battery": 87.6, "plugged": False, "low": True, "minutes_left": 40}

    async def ups(_request):
        return web.json_response(said)
    app = web.Application()
    app.router.add_get("/ups", ups)
    port = (await aiohttp_server(app)).port
    monkeypatch.setattr(suite, "_read", lambda path: {"port": port} if path.name == "piprompter.json" else {})
    assert await suite.pi_battery() == {"percent": 88, "plugged": False, "low": True, "minutes_left": 40}
    for wrong in ({"available": False}, {"battery": None}):
        said.update({"available": True, "battery": 50, **wrong})
        assert await suite.pi_battery() is None
    monkeypatch.setattr(suite, "_read", lambda path: {})
    assert await suite.pi_battery() is None


async def test_a_demo_has_no_pi_battery(aiohttp_client):
    client = await aiohttp_client(make_app(CameraManager(None)))
    assert await (await client.get("/api/batteries/pi")).json() == {"battery": None}
