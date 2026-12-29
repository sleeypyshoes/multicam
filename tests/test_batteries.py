"""SmallRig's Bluetooth batteries, with a made-up radio. The bytes are from two real SmallRig-X99, 25 December 2026."""
import json

import pytest

from multicam import batteries as B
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


def levels(lights):
    return {b["name"]: (b["percent"], b["low"], b["missed"]) for b in lights.to_dict()["batteries"]}


async def test_found_named_read_and_kept(tmp_path):
    radio = FakeRadio(a=92, b=3)
    lights = Lights(tmp_path, lambda msg: None, None, radio)
    assert await lights.find_batteries() == 2
    assert levels(lights) == {"Battery 1": (92, False, False), "Battery 2": (3, True, False)}
    await lights.rename_battery(lights.batteries.all[1]["id"], " Spare  X99 ")
    assert await lights.find_batteries() == 0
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
    await lights.find_batteries()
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
    await lights.find_batteries()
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
    await lights.find_batteries()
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


async def test_the_pages_api(aiohttp_client):
    mgr = CameraManager(None)
    client = await aiohttp_client(make_app(mgr))
    assert (await (await client.post("/api/batteries/find")).json())["new"] == 2
    first = (await (await client.get("/api/lights")).json())["batteries"][0]
    assert first["percent"] == 92 and "address" not in first
    assert (await client.patch(f"/api/batteries/{first['id']}", json={"name": "Shelf"})).status == 200
    assert (await client.patch(f"/api/batteries/{first['id']}", json={"name": ""})).status == 400
    assert (await client.post("/api/batteries/check")).status == 200
    assert (await client.delete(f"/api/batteries/{first['id']}")).status == 200
    assert (await client.delete(f"/api/batteries/{first['id']}")).status == 400
    assert (await client.post("/practice/api/batteries/find")).status == 403
