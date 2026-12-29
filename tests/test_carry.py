"""One set-up on two computers (carry.py): what comes along, who uses it, and the lights' keys, against made-up lamps (fake_lights.py)."""

import asyncio
import json

import pytest
from fake_lights import FakeBle, FakeLamp
from test_kit import studio, until  # noqa: F401 - studio is a fixture
from test_lights import idle, quick  # noqa: F401 - makes the lights quick
from test_moves import MOVER

from multicam import carry as C
from multicam.carry import CarryError, join_keys
from multicam.lights import LightError
from multicam.manager import CameraManager
from multicam.server import make_app
from multicam.vendor.meshlight import lq_protocol as lq
from multicam.vendor.meshlight import store

JPEG = b"\xff\xd8\xff\xe0 a picture"
LAMP = "AA:BB:CC:DD:EE:01"


class Machine:
    """A computer with a Multicam and a shared folder of its own, near these lamps."""

    def __init__(self, folder, monkeypatch, lamps=()):
        self.folder, self.shared, self.lamps = folder / "own", folder / "shared", list(lamps)
        self.folder.mkdir(parents=True)
        self.shared.mkdir()
        self.monkeypatch = monkeypatch
        self.open()

    def open(self):
        self.m = CameraManager(self.folder / "config.json")
        self.m.load()
        self.m.carry._file = self.shared / C.STATE
        self.m.lights._ble = FakeBle(self.lamps, lambda: self.m.lights.driver().keys)
        self.carry, self.lights, self.kit, self.scenes = self.m.carry, self.m.lights, self.m.kit, self.m.scenes

    async def used(self, by="", given=""):
        self.shared.joinpath(C.STATE).write_text(json.dumps({"version": 1, "turn": 1, "here": not by, "name": by, "given": given}))
        return await self.carry.settle()

    def cams(self):
        return {c.name: c for c in self.m.cameras}


@pytest.fixture
async def two(studio, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(C, "LOOK", 3600)
    studio.add("mine.rail", "slider", {"how": "none"}, MOVER)
    lamps = [FakeLamp(), FakeLamp()]
    pc, pi = (Machine(tmp_path / n, monkeypatch, lamps) for n in ("pc", "pi"))
    for x in (pc, pi):
        x.m.start()
    yield pc, pi, lamps
    for x in (pc, pi):
        await x.m.stop()


async def hand_over(frm, to, late=False):
    """As Studio does it: given, taken, then the one lets go and the other takes up."""
    setup = json.loads(json.dumps(await frm.carry.give()))
    said = await to.carry.take(setup, late)
    for name, _ in frm.carry.files().items():
        to.carry.keep_file(name, frm.carry.file(name).read_bytes())
    assert await frm.used("The other one", setup["given"])
    assert await to.used()
    return said


async def test_everything_comes_along_and_only_one_uses_it(two):
    pc, pi, lamps = two
    wide = await pc.m.add({"driver": "simulated", "name": "Wide", "options": {"password": "secret", "preview": {"size": "Half size"}}})
    usb = await pc.m.add({"driver": "gphoto2_usb", "name": "On the cable"})
    pc.m.set_rotation(90, wide.id)
    pc.m.switcher.configure(on=True)
    key = await pc.lights.add(lamps[0].address, "Key", "colour")
    await idle(pc.lights)
    await pc.lights.save_look("Warm")
    rail = (await pc.kit.add("mine.rail", "Rail", {})).entry["id"]
    await pc.kit.change(rail, camera=wide.id)
    await until(lambda: pc.kit.get(rail).ready and pc.kit.get(rail).worker.at)
    await pc.scenes.keep({"name": "Hello", "lights": True, "kit": True, "live": True, "seconds": 0})
    said = await hand_over(pc, pi)

    assert said["notes"] == [] and set(pi.cams()) == {"Wide"}, "one on a cable stays where it is plugged in"
    cam = pi.cams()["Wide"]
    assert (cam.id, cam.options["password"], cam.rotation) == (wide.id, "secret", 90) and cam.options.get("preview", {}).get("size") != "Half size"
    assert pi.m.switcher.on and pi.lights.looks == pc.lights.looks and pi.kit.get(rail).camera == wide.id
    assert [s["name"] for s in pi.scenes.scenes] == ["Hello"]
    assert not pc.cams()["Wide"].enabled and pc.cams()["Wide"].wanted and pc.cams()["On the cable"].enabled and usb.enabled
    assert pc.kit.get(rail).worker is None and pc.m.snapshot()["elsewhere"] == "The other one"
    await until(lambda: pi.kit.get(rail).ready and cam.state.connected)

    # The light obeys the Pi, though the Pi has counted no messages yet, and then the computer again
    for x, bright in ((pi, 61), (pc, 62), (pi, 63)):
        if x is not pi or bright == 63:
            await hand_over(pi if x is pc else pc, x)
        x.lights.set(key["id"], {"brightness": bright, "mode": "white", "kelvin": 5600})
        await idle(x.lights)
        assert [f for f in lamps[0].received_lq if f[0] == lq.OP_CCT][-1] == lq.encode_cct(5600, bright) and x.lights.to_dict()["lights"][0]["status"] == "ok"
    addresses = {json.loads((x.folder / "lights-mesh.json").read_text())["provisionerAddress"] for x in (pc, pi)}
    assert len(addresses) == 2, "each speaks to the lights from an address of its own"


async def test_what_changes_on_one_reaches_the_other(two):
    pc, pi, lamps = two
    a = await pc.m.add({"driver": "simulated", "name": "A"})
    b = await pi.m.add({"driver": "simulated", "name": "B"})
    await hand_over(pc, pi)
    assert set(pi.cams()) == {"A", "B"}
    await pi.m.update(a.id, name="A2")
    await pi.m.remove(b.id)
    light = await pi.lights.add(lamps[1].address, "Back", "white")
    await idle(pi.lights)
    await hand_over(pi, pc)
    assert set(pc.cams()) == {"A2"} and [x["name"] for x in pc.lights.lights] == ["Back"]
    # Removed on the computer: it doesn't come back from the Pi, nor stay there
    await pc.m.remove(a.id)
    await pc.lights.remove(light["id"])
    await hand_over(pc, pi)
    assert not pi.cams() and not pi.lights.lights


async def test_the_one_that_went_on_by_itself_knows_best(two):
    pc, pi, _ = two
    a = await pc.m.add({"driver": "simulated", "name": "A"})
    gone = await pc.m.add({"driver": "simulated", "name": "Gone"})
    await hand_over(pc, pi)
    await pi.m.add({"driver": "simulated", "name": "New on the Pi"})
    await pc.used()      # "use them here anyway", with the Pi off
    await pc.m.update(a.id, name="Mine")
    await pc.m.remove(gone.id)
    await hand_over(pi, pc, late=True)
    assert set(pc.cams()) == {"Mine", "New on the Pi"}


async def test_what_never_arrived_is_not_taken_for_removed(two):
    pc, pi, _ = two
    await pc.m.add({"driver": "simulated", "name": "A"})
    await pc.carry.give()           # the way there broke off
    await pc.used("The Pi")
    await hand_over(pi, pc)
    assert set(pc.cams()) == {"A"}


async def test_one_that_was_never_set_up_changes_no_settings(two):
    pc, pi, _ = two
    await pc.m.add({"driver": "simulated", "name": "A"})
    pc.m.switcher.configure(on=True)
    await hand_over(pi, pc)
    assert pc.m.switcher.on


async def test_the_same_camera_on_both_is_one(two):
    pc, pi, _ = two
    there = await pc.m.add({"driver": "dji_osmo", "name": "Osmo", "enabled": False, "options": {"address": LAMP}})
    here = await pi.m.add({"driver": "dji_osmo", "name": "Pocket", "enabled": False, "options": {"address": LAMP.lower()}})
    assert there.id != here.id
    pi.scenes.scenes.append({"id": "s1", "name": "S", "project": "", "lights": None, "places": None, "live": here.id, "seconds": 0.0, "plays": "",
                             "pictures": [here.id], "room": False, "saved": 1})
    pi.scenes.pictures.mkdir(exist_ok=True)
    (pi.scenes.pictures / f"s1-{here.id}.jpg").write_bytes(JPEG)
    await hand_over(pc, pi)
    assert [(c.id, c.name) for c in pi.m.cameras] == [(there.id, "Osmo")]
    assert pi.scenes.scenes[0]["live"] == there.id and f"scenes/s1-{there.id}.jpg" in pi.carry.files()


async def test_a_mac_finds_bluetooth_devices_itself(two, monkeypatch):
    pc, pi, _ = two
    cam = await pc.m.add({"driver": "dji_osmo", "name": "Osmo", "enabled": False, "options": {"address": LAMP}})
    pc.lights.batteries.all.append({"id": "b1", "address": LAMP, "name": "Battery 1"})
    monkeypatch.setattr(C.sys, "platform", "darwin")
    said = await hand_over(pc, pi)
    assert len(said["notes"]) == 2 and "Osmo" in said["notes"][0] and pi.m.cameras[0].options["address"] == "" and not pi.lights.batteries.all
    pi.m.cameras[0].options["address"] = own = "12345678-1234-1234-1234-123456789ABC"
    assert (await hand_over(pc, pi))["notes"] == [said["notes"][1]] and pi.m.get(cam.id).options["address"] == own
    monkeypatch.setattr(C.sys, "platform", "linux")
    await hand_over(pi, pc)
    assert pc.m.get(cam.id).options["address"] == LAMP


async def test_never_in_the_middle_of_a_recording(two):
    pc, pi, _ = two
    cam = await pc.m.add({"driver": "simulated", "name": "A"})
    await until(lambda: cam.state.connected)
    await pc.m.record_all(True)
    await until(lambda: pc.m.busy())
    with pytest.raises(CarryError, match="recording"):
        await pc.carry.give()
    with pytest.raises(CarryError, match="recording"):
        await pc.carry.take({"version": 1})
    assert not await pc.used("The Pi") and cam.enabled and not pc.carry.elsewhere
    await pc.m.record_all(False)
    await until(lambda: not pc.m.busy())
    assert await pc.carry.settle() and not cam.enabled


async def test_a_restart_remembers_and_nothing_connects(two):
    pc, pi, _ = two
    await pc.m.add({"driver": "simulated", "name": "A"})
    await hand_over(pc, pi)
    await pc.m.stop()
    pc.open()
    pc.m.start()
    await asyncio.sleep(0.2)
    assert pc.carry.elsewhere == "The other one" and pc.m.cameras[0]._task is None and pc.m.cameras[0].wanted


async def test_lights_of_two_networks_are_not_mixed_up(two):
    pc, pi, lamps = two
    await pc.lights.add(lamps[0].address, "Key", "colour")
    await pi.lights.add(lamps[1].address, "Back", "white")
    for x in (pc, pi):
        await idle(x.lights)
    before = (pi.folder / "lights-mesh.json").read_text()
    said = await hand_over(pc, pi)
    assert "Key didn't come along" in said["notes"][0] and [x["name"] for x in pi.lights.lights] == ["Back"]
    after = json.loads((pi.folder / "lights-mesh.json").read_text())
    assert after["netKey"] == json.loads(before)["netKey"] and [n["name"] for n in after["nodes"]] == ["Back"]


def test_two_lights_that_were_given_one_address():
    def keys(own, *nodes):
        return {**store.create_empty_mesh_state(), "netKey": "11" * 16, "appKey": "22" * 16, "provisionerAddress": own, "nextUnicastAddress": 9, "machines": [own], "seq": 500, "seqAllocatedUpTo": 600,
                "nodes": [store.add_node({"nodes": []}, uuid=u * 32, name=u, unicast_address=a, element_count=1, device_key="33" * 16) for u, a in nodes]}
    out, lost = join_keys(keys(1, ("a", 2), ("b", 3)), keys(0x7001, ("a", 2), ("c", 3)), {x * 32 for x in "abc"}, False)
    assert [n["name"] for n in out["nodes"]] == ["a", "c"] and lost == {"b" * 32}
    assert out["provisionerAddress"] == 1 and out["seq"] == 600 and out["machines"] == [1, 0x7001], "its own address and count stay"


async def test_what_a_page_may_ask(two, aiohttp_client):
    pc, pi, lamps = two
    cam = await pc.m.add({"driver": "simulated", "name": "A", "options": {"password": "secret"}})
    own = await pc.m.add({"driver": "gphoto2_usb", "name": "Cable"})
    client = await aiohttp_client(make_app(pc.m))
    given = await (await client.post("/api/setup/give")).json()
    assert given["cameras"][0]["options"]["password"] == "secret"
    for method, path in (("POST", "give"), ("POST", "take"), ("GET", "files"), ("GET", "file?name=scenes/a.jpg"), ("POST", "file"), ("POST", "settle"),
                         ("POST", "remember"), ("POST", "back"), ("POST", "accounts/give"), ("POST", "accounts/take")):
        passed_on = await client.request(method, f"/api/setup/{path}", headers={"X-Forwarded-For": "192.168.1.9"}, json={})
        assert passed_on.status == 403, path
    assert (await client.post("/api/setup/give", headers={"Origin": "http://evil.example"})).status == 403
    for name in ("../config.json", "scenes/../../config.json", "luts/a.txt", "scenes/a.jpg/..", "/etc/passwd"):
        assert (await client.get("/api/setup/file", params={"name": name})).status == 409, name
    assert (await client.post("/api/setup/file", json={"name": "scenes/a.jpg", "data": "bm90IGEgcGljdHVyZQ=="})).status == 409
    for bad in ({}, {"setup": None}, {"setup": {"version": 9}}, {"setup": {"version": 1, "cameras": 3}}):
        assert (await client.post("/api/setup/take", json=bad)).status == 409, bad
    assert set(pc.cams()) == {"A", "Cable"}

    pc.shared.joinpath(C.STATE).write_text(json.dumps({"here": False, "name": "The Pi"}))
    assert (await (await client.post("/api/setup/settle")).json())["settled"]
    for method, path in (("POST", "/api/lights/all"), ("POST", "/api/kit/stop"), ("POST", "/api/cameras"), ("DELETE", f"/api/cameras/{cam.id}"), ("POST", f"/api/cameras/{cam.id}/enabled")):
        answer = await client.request(method, path, json={"on": True})
        assert answer.status == 409 and "The Pi uses" in (await answer.json())["error"], path
    assert (await client.post(f"/api/cameras/{own.id}/enabled", json={"on": False})).status == 200
    # With no Studio to ask, a person has to say yes
    assert "Studio isn't open" in (await (await client.post("/api/setup/here", json={})).json())["ask"] and pc.carry.elsewhere
    assert (await (await client.post("/api/setup/here", json={"force": True})).json())["ok"] and not pc.carry.elsewhere
    assert json.loads(pc.shared.joinpath(C.STATE).read_text())["late"] is True


async def test_the_cameras_of_both_are_joined_however_many(two):
    pc, pi, _ = two
    for n in range(3):
        await pc.m.add({"driver": "simulated", "name": f"PC {n}"})
        await pi.m.add({"driver": "simulated", "name": f"Pi {n}"})
    await pi.carry.take(await pc.carry.give())
    assert set(pi.cams()) == {"Pi 0", "Pi 1", "Pi 2", "PC 0", "PC 1", "PC 2"}


async def test_unreadable_keys_are_left_alone(two):
    pc, pi, _ = two
    (pi.folder / "lights-mesh.json").write_text("{broken")
    with pytest.raises(CarryError, match="keys"):
        await pi.carry.take(await pc.carry.give())
    assert (pi.folder / "lights-mesh.json").read_text() == "{broken"
    with pytest.raises(LightError):
        pi.lights.driver()


async def test_a_copied_set_up_is_put_back_as_it_was(two):
    pc, pi, lamps = two
    await pc.m.add({"driver": "simulated", "name": "PC camera"})
    await pi.m.add({"driver": "simulated", "name": "Pi camera", "options": {"password": "own"}})
    await pc.lights.add(lamps[0].address, "Key", "colour")
    await idle(pc.lights)
    with pytest.raises(CarryError, match="no set-up kept"):
        await pi.carry.put_back()
    await pi.carry.remember()
    await pi.carry.take(json.loads(json.dumps(await pc.carry.give())))
    assert set(pi.cams()) == {"PC camera", "Pi camera"} and pi.lights.lights
    await pi.carry.take(json.loads(json.dumps(await pc.carry.give())))       # another time, as when the cameras change hands
    await pi.carry.put_back()
    assert set(pi.cams()) == {"Pi camera"} and pi.cams()["Pi camera"].options["password"] == "own" and pi.lights.lights == []
    with pytest.raises(CarryError):
        await pi.carry.put_back()


async def test_putting_back_never_lowers_the_lights_count(two):
    pc, _, lamps = two
    await pc.lights.add(lamps[0].address, "Key", "colour")
    await idle(pc.lights)
    await pc.carry.remember()
    file = pc.folder / "lights-mesh.json"
    later = {**json.loads(file.read_text()), "seq": 90000, "seqAllocatedUpTo": 90100}
    file.write_text(json.dumps(later))
    await pc.carry.put_back()
    now = json.loads(file.read_text())
    assert now["seq"] >= 90100 and now["netKey"] == later["netKey"]


async def test_the_account_goes_along_only_when_asked_for(two):
    pc, pi, _ = two
    link = {"url": "http://192.168.1.5:8123", "token": "k" * 40}
    assert pc.carry.accounts() == {"home": None}
    await pc.carry.take_accounts({"home": link})
    assert pc.carry.accounts() == {"home": link} and "k" * 40 not in json.dumps(await pc.carry.give())
    await pi.carry.take_accounts(pc.carry.accounts())
    assert pi.lights.home.link == link
    await pi.carry.take_accounts({"home": None})
    assert pi.lights.home.link is None and not pi.lights.home.file.exists()
    for bad in ({"home": 3}, {"home": {"url": "http://192.168.1.5:8123", "token": "short"}}, {"home": {"url": "ftp://x", "token": "k" * 40}}):
        with pytest.raises(CarryError):
            await pi.carry.take_accounts(bad)
    await pi.carry.take_accounts({})
