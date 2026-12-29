"""Studio lights: what a page may ask, looks, and the real radio messages against a made-up light (fake_lights.py)."""
import asyncio
import json
import os

import pytest

from multicam import lights as L
from multicam.lights import START, LightError, Lights, LookThere
from multicam.manager import CameraManager
from multicam.server import make_app
from multicam.vendor.meshlight import lq_protocol as lq
from multicam.vendor.meshlight import mesh_client
from multicam.vendor.meshlight.ble import LampAdvertisement
from multicam.vendor.sidus import protocol as sidus

from fake_lights import FakeBle, FakeLamp
from test_freestyle import next_of, until


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, seconds in (("GAP", 0.01), ("SETTLED", 0.01), ("AFTER_ON", 0.01), ("ASKING", 0.1)):
        monkeypatch.setattr(L, name, seconds)
    wait = mesh_client.MeshClient.__init__

    def init(self, **kw):
        wait(self, **{**kw, "configure_settle_s": 0, "configure_retry_delay_s": 0})
    monkeypatch.setattr(mesh_client.MeshClient, "__init__", init)


def real(tmp_path, *lamps):
    """Lights that go through the whole Bluetooth Mesh protocol to made-up lamps."""
    box = {}
    ble = FakeBle(list(lamps), lambda: box["lights"].driver().keys)
    box["lights"] = Lights(tmp_path, lambda msg: None, ble)
    return box["lights"]


async def idle(lights):
    await until(lambda: all(t.done() for t in lights._work.values()), "the lights")


async def two(tmp_path):
    a, b = FakeLamp(), FakeLamp()
    lights = real(tmp_path, a, b)
    found = await lights.find()
    assert [f["free"] for f in found] == [True, True]
    key = {f["key"]: f for f in found}
    c = await lights.add(key[a.address]["key"], "Key", "colour")
    w = await lights.add(key[b.address]["key"], "Back", "white")
    await idle(lights)
    return lights, a, b, c["id"], w["id"]


async def test_two_real_lights_over_one_connection(tmp_path):
    lights, a, b, colour, white = await two(tmp_path)
    assert [f for f in a.received_lq if f != lq.encode_version_read()][:2] == [lq.encode_lum_on(), lq.encode_cct(5600, 50)]
    a.received_lq.clear(), b.received_lq.clear()
    lights.set(colour, {"mode": "colour", "hue": 210, "saturation": 80, "brightness": 30})
    lights.set(white, {"kelvin": 3200, "brightness": 12})
    await idle(lights)
    assert a.received_lq[0] == lq.encode_hsi(210, 80, 30)
    assert b.received_lq[0] == lq.encode_cct(3200, 12)
    lights.set(white, {"on": False})
    await idle(lights)
    assert b.received_lq[-1] == lq.encode_lum_off()
    lights.set(white, {"on": True})
    await idle(lights)
    assert b.received_lq[-3:-1] == [lq.encode_lum_on(), lq.encode_cct(3200, 12)]
    assert {x["status"] for x in lights.to_dict()["lights"]} == {"ok"}
    await lights.close()


async def test_a_moving_slider_sends_few_messages_and_ends_right(tmp_path):
    lights, a, _, colour, _ = await two(tmp_path)
    a.received_lq.clear()
    for value in range(100):
        lights.set(colour, {"brightness": value})
        if value % 10 == 0:
            await asyncio.sleep(0)
    await idle(lights)
    frames = [f for f in a.received_lq if f[0] == lq.OP_CCT]
    assert frames[-1] == lq.encode_cct(5600, 99) and len(frames) < 20
    await lights.close()


async def test_kept_after_a_restart_and_the_light_still_listens(tmp_path):
    lights, a, b, colour, _ = await two(tmp_path)
    await lights.save_look("Interview", "Bike review")
    await lights.close()
    if os.name != "nt":
        assert (tmp_path / "lights-mesh.json").stat().st_mode & 0o077 == 0
    again = real(tmp_path, a, b)
    assert [x["name"] for x in again.lights] == ["Key", "Back"] and again.looks[0]["project"] == "Bike review"
    assert again.to_dict()["lights"][0]["status"] == ""
    before = a.seq
    a.received_lq.clear()
    again.set(colour, {"brightness": 77})
    await idle(again)
    assert lq.encode_cct(5600, 77) in a.received_lq and a.seq > before
    await again.close()


async def test_removing_frees_the_light(tmp_path):
    lights, a, b, colour, white = await two(tmp_path)
    await lights.save_look("Both")
    await lights.remove(colour)
    assert a.reset_count == 1 and not a.provisioned
    assert [x["id"] for x in lights.lights] == [white] and list(lights.looks[0]["lights"]) == [white]
    a.away = b.away = True
    await lights.driver().close()
    lights.driver().client._last_good_proxy_candidate = None
    with pytest.raises(LightError, match="Not reached"):
        await lights.remove(white)
    assert lights.lights
    await lights.remove(white, force=True)
    assert not lights.lights and not lights.looks
    await lights.close()


async def test_a_light_that_is_away_or_silent_is_said_so(tmp_path):
    lights, a, b, colour, white = await two(tmp_path)
    b.silent = True
    real_read = lights.driver().client.read_status
    lights.driver().client.read_status = lambda address, **kw: real_read(address, **{**kw, "timeout_s": 0.05})
    lights.set(white, {"brightness": 5})
    await idle(lights)
    said = {x["id"]: (x["status"], x["problem"]) for x in lights.to_dict()["lights"]}
    assert said[white] == ("unsure", L.NO_ANSWER) and said[colour][0] == "ok"
    a.away = b.away = True
    await lights.driver().close()
    lights.set(colour, {"brightness": 6})
    await idle(lights)
    assert lights.to_dict()["lights"][0]["problem"] == L.NOT_REACHED
    a.away = False
    lights.set(colour, {"brightness": 7})
    await idle(lights)
    assert lights.to_dict()["lights"][0]["status"] == "ok" and a.received_lq[-2] == lq.encode_cct(5600, 7)
    await lights.close()


async def test_a_light_that_could_not_be_set_up_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh_client, "CONFIG_RESPONSE_TIMEOUT_S", 0.05)
    lamp = FakeLamp(fail_composition=True)
    lights = real(tmp_path, lamp)
    with pytest.raises(LightError, match="SmallGoGo"):
        await lights.add((await lights.find())[0]["key"], "Key", "white")
    assert not lights.lights and not lights.driver().keys["nodes"] and not lights.doing
    await lights.close()


async def test_every_screen_hears_how_far_along_looking_and_adding_are(tmp_path):
    """What it is doing, for which light, which step of how many, and about how long that step takes."""
    said = []
    box = {}
    ble = FakeBle([FakeLamp()], lambda: box["lights"].driver().keys)
    lights = box["lights"] = Lights(tmp_path, lambda msg: said.append(msg["progress"]), ble)
    assert lights.to_dict()["progress"] is None
    key = (await lights.find())[0]["key"]
    looking = [p for p in said if p]
    assert looking and all(p == {"what": "finding", "name": "", "step": 1, "of": 1, "words": "Looking for lights nearby", "lasts": 6} for p in looking)
    assert said[-1] is None      # ... and that it is over
    del said[:]
    await lights.add(key, "Key", "white")
    steps = []
    for p in said:
        if p and (not steps or steps[-1]["step"] != p["step"]):
            steps.append(p)
    assert [(p["what"], p["name"], p["step"], p["of"]) for p in steps] == [("adding", "Key", 1, 3), ("adding", "Key", 2, 3), ("adding", "Key", 3, 3)]
    assert steps[0]["words"] == "Connecting to the light and joining it" and steps[0]["lasts"] == 40
    assert steps[1]["words"] == "Asking the light what it can do" and steps[2]["words"] == "Saving it and switching it on"
    assert said[-1] is None and lights.progress is None and not lights.doing
    await lights.close()


async def test_adding_that_fails_ends_what_the_screens_show(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh_client, "CONFIG_RESPONSE_TIMEOUT_S", 0.05)
    lights = real(tmp_path, FakeLamp(fail_composition=True))
    with pytest.raises(LightError, match="Bring it close"):
        await lights.add((await lights.find())[0]["key"], "Key", "white")
    assert lights.progress is None and lights.to_dict()["progress"] is None
    await lights.close()


async def test_a_look_for_batteries_has_no_steps(tmp_path):
    """Only looking for lights and adding one say how far along they are: the page has its own words for the rest."""
    lights = real(tmp_path)
    lights._begin("batteries")
    assert lights.doing == "batteries" and lights.progress is None
    lights._end()
    await lights.close()


async def test_a_light_that_joined_but_stopped_answering_can_be_finished(tmp_path, monkeypatch):
    """Suhail's second MT Pro, 29 December 2026: it had our keys, and wasn't in the list nor to be found."""
    monkeypatch.setattr(mesh_client, "CONFIG_RESPONSE_TIMEOUT_S", 0.05)
    one, lamp = FakeLamp(), FakeLamp(MT_PRO, fail_composition=True)
    lights = real(tmp_path, one, lamp)
    await lights.add(one.address, "Key", "white")

    async def lost(node):
        raise RuntimeError("no answer")
    monkeypatch.setattr(lights.driver().client, "_send_node_reset", lost)
    with pytest.raises(LightError, match="joined but stopped answering"):
        await lights.add(lamp.address, "Tube", "colour")
    assert lamp.provisioned and len(lights.lights) == 1
    lamp.fail_composition, lamp.sidus = False, bytes([0x26, 0])
    one.away = True      # the only one near is the one to finish
    half = [f for f in await lights.find() if f.get("joined")]
    assert [(f["name"], f["free"]) for f in half] == [("Aputure MT Pro", True)]
    await lights.add(half[0]["key"], "Tube", "colour")
    assert [x["name"] for x in lights.lights] == ["Key", "Tube"] and lights.lights[1]["address"] == lamp.device_uuid.hex()
    assert not lights.driver().keys["pendingNodeReset"] and not [f for f in await lights.find() if f.get("joined")]
    await lights.close()


async def test_a_light_that_joined_but_was_not_saved_can_be_finished(tmp_path, monkeypatch):
    """Broken off between joining and the list, such as by closing Multicam."""
    lamp = FakeLamp()
    lights = real(tmp_path, lamp)

    async def closed(address):
        raise RuntimeError("closed")
    with monkeypatch.context() as m:
        m.setattr(lights.driver(), "kind", closed)
        with pytest.raises(RuntimeError):
            await lights.add(lamp.address, "Key", "white")
    assert not lights.lights
    found = await lights.find()
    assert [f.get("joined") for f in found] == [True]
    await lights.add(found[0]["key"], "Key", "white")
    assert len(lights.lights) == 1
    await lights.close()


async def test_a_light_that_was_reset_is_found_again_and_keeps_its_place(tmp_path):
    lights, a, _, colour, _ = await two(tmp_path)
    a.provisioned = False
    found = await lights.find()
    assert [(f["key"], f["free"], f.get("joined")) for f in found] == [(a.address, True, None)]
    assert (await lights.add(a.address, "Key", "colour"))["id"] == colour and a.provisioned
    assert len(lights.lights) == 2 and len(lights.driver().keys["nodes"]) == 2
    await lights.close()


async def test_a_light_of_another_app_is_left_alone(tmp_path):
    lamp = FakeLamp()
    lights = real(tmp_path, lamp)
    lamp.provisioned = True
    lamp.advertisement = lambda network_id=None: LampAdvertisement(
        lamp.address, "provisioned", lamp, network_id=b"theirs!!", rssi=-60, name="RC 100B")
    assert await lights.find() == [{"key": lamp.address, "name": "RC 100B", "signal": -60, "free": False}]
    with pytest.raises(LightError):
        await lights.add(lamp.address, "Key", "white")
    assert not lamp.received_lq and not lights.lights
    await lights.close()


async def test_knobs_used_on_the_light_show_here(tmp_path):
    lights, a, _, colour, _ = await two(tmp_path)
    a.status_frame = lq.encode_control_frame(4, [0x0B, 0xB8, 18, 50])
    await lights.check()
    state = lights.get(colour)["state"]
    assert (state["mode"], state["kelvin"], state["brightness"]) == ("white", 3000, 18)
    # Off, and its knob turned down to nothing, as a real RC 100B said: "on" from the page must still give light
    lights.set(colour, {"on": False})
    await idle(lights)
    a.status_frame = lq.encode_control_frame(4, [0x11, 0xF8, 0, 50])
    await lights.check()
    assert (lights.get(colour)["state"]["kelvin"], lights.get(colour)["state"]["brightness"]) == (4600, 18)
    await lights.close()


def test_the_longer_answer_of_an_rc_120b():
    """Reported from a real light by the Lumen project: 3000 K at 18%."""
    said = lq.decode_status(bytes.fromhex("433a3404a10bb8120030"))
    assert (said["type"], said["kelvin"], said["intensity"]) == ("cct", 3000, 18)
    with pytest.raises(ValueError):
        lq.decode_status(bytes.fromhex("433a3404a20bb8120030"))


def test_the_answers_of_a_real_rc_100b_and_100c():
    """Read from Bluetooth, 25 December 2026. The 100B's has no green-magenta value."""
    for answer, kelvin, brightness in (("433a3403f410cc2834", 4300, 40), ("433a3403c810cc1434", 4300, 20), ("433a3404fe10cc280a30", 4300, 40)):
        said = lq.decode_status(bytes.fromhex(answer))
        assert (said["type"], said["kelvin"], said["intensity"]) == ("cct", kelvin, brightness)
    assert lq.decode_version(b"2:100B_M01_L01_V01_00_03\0") == {"type": "100B_M01_L01", "firmware_version": "01_00_03"}
    assert lq.decode_version(b"2:100C_M01_L01_V01_00_000") == {"type": "100C_M01_L01", "firmware_version": "01_00_000"}


def test_the_messages_of_a_real_aputure_mt_pro():
    """Read from Bluetooth, 29 December 2026: what it answered before anything was set, after blue at 40% and after 5600 K at 40%."""
    assert sidus.hsi(240, 100, 40) == bytes.fromhex("261c0000000000191e6481") and sidus.cct(5600, 40) == bytes.fromhex("264a00000000400123" "6482")
    assert sidus.power(True) == bytes.fromhex("268d000000000000" "00018c") and sidus.power(False) == bytes.fromhex("268c00000000000000008c")
    blue, white = sidus.read(bytes.fromhex("269d0100000000191e6401")), sidus.read(bytes.fromhex("26cb010000004001236402"))
    assert blue == {"on": True, "type": "hsi", "hue": 240, "sat": 100, "intensity": 40}
    assert white == {"on": True, "type": "cct", "kelvin": 5600, "intensity": 40}
    assert sidus.read(bytes.fromhex("269d010000004081d60302"))["type"] == "cct"
    assert sidus.read(bytes.fromhex("269e0100000000191e6401")) is None and sidus.read(bytes.fromhex("31240e")) is None and sidus.read(sidus.ask()) is None
    for kelvin in (2000, 5600, 10000):
        assert sidus.read(sidus.cct(kelvin, 73))["kelvin"] == kelvin


async def test_an_aputure_light_beside_a_smallrig_one(tmp_path):
    mt, rc = FakeLamp(), FakeLamp()
    mt.sidus = bytes.fromhex("269d010000004081d60302")
    lights = real(tmp_path, mt, rc)
    light = await lights.add(mt.address, "MT Pro", "colour")
    other = await lights.add(rc.address, "Key", "colour")
    await idle(lights)
    assert light["kelvin"] == [2000, 10000] and "kelvin" not in other
    mt.told.clear(), rc.received_lq.clear()
    lights.set(light["id"], {"mode": "colour", "hue": 240, "saturation": 100, "brightness": 40})
    lights.set(other["id"], {"brightness": 12})
    await idle(lights)
    assert sidus.hsi(240, 100, 40) in mt.told and rc.received_lq[0] == lq.encode_cct(5600, 12)
    lights.set(light["id"], {"mode": "white", "kelvin": 2000})
    await idle(lights)
    assert sidus.cct(2000, 40) in mt.told
    lights.set(light["id"], {"on": False})
    await idle(lights)
    assert mt.told[-1] == sidus.power(False)
    lights.set(light["id"], {"on": True})
    await idle(lights)
    assert mt.told[-3:] == [sidus.power(True), sidus.cct(2000, 40), sidus.ask()]
    assert {x["status"] for x in lights.to_dict()["lights"]} == {"ok"}
    # Its own knob, and a restart: it is still known as an Aputure one
    mt.sidus = bytes.fromhex("269d0100000000191e6401")
    await lights.close()
    again = real(tmp_path, mt, rc)
    await again.check()
    state = again.get(light["id"])["state"]
    assert (state["mode"], state["hue"], state["brightness"]) == ("colour", 240, 40) and again.get(light["id"])["kelvin"] == [2000, 10000]
    await again.rename(light["id"], "Tube", "white")
    assert "kelvin" not in again.get(light["id"])
    await again.remove(light["id"])
    assert mt.reset_count == 1 and not mt.provisioned and rc.provisioned
    await again.close()


async def test_an_aputure_light_is_found_by_the_number_on_its_screen(tmp_path):
    """It only calls itself Mesh Device, so the list gives the BT UID, which tells two of them apart."""
    one, two_, rc = FakeLamp(b"000F5-F5E8E5" + b"\x0f" * 4), FakeLamp(b"000D5-F5F3AE" + b"\x0f" * 4), FakeLamp()
    two_.address = "AA:BB:CC:00:00:02"
    lights = real(tmp_path, one, two_, rc)
    found = {f["key"]: f for f in await lights.find()}
    assert [(found[x.address]["name"], found[x.address]["uid"], found[x.address]["kind"]) for x in (one, two_)] == [
        ("Aputure MT Pro", "F5E8E5", "colour"), ("Aputure light", "F5F3AE", "colour")]
    assert found[rc.address]["name"] == "LAMP" and "uid" not in found[rc.address]
    await lights.close()


async def test_a_light_says_itself_what_it_can_do(tmp_path):
    """Added as the wrong kind, each is put right by its own model name; one that doesn't say keeps what was chosen."""
    b, c, quiet = FakeLamp(), FakeLamp(), FakeLamp()
    b.version, c.version = b"2:100B_M01_L01_V01_00_03\0", b"2:100C_M01_L01_V01_00_000"
    b.status_frame = bytes.fromhex("433a3403f410cc2834")
    lights = real(tmp_path, b, c, quiet)
    key = {f["key"]: f["key"] for f in await lights.find()}
    assert (await lights.add(key[b.address], "Key", "colour"))["kind"] == "white"
    assert (await lights.add(key[c.address], "Back", "white"))["kind"] == "colour"
    assert (await lights.add(key[quiet.address], "Side", "colour"))["kind"] == "colour"
    await idle(lights)
    await lights.check()
    assert lights.lights[0]["state"]["brightness"] == 40 and lights._said[lights.lights[0]["id"]][0] == "ok"
    await lights.close()


@pytest.mark.parametrize("bad", [None, [], {}, {"on": 1}, {"brightness": 101}, {"brightness": True}, {"brightness": "5"}, {"hue": -1},
                                 {"kelvin": float("nan")}, {"kelvin": None}, {"mode": "disco"}, {"address": "x"}])
def test_other_settings_are_refused(bad):
    with pytest.raises(LightError):
        L.checked({}, bad, "colour")


def test_a_white_light_stays_white_and_in_its_range():
    state = L.checked({}, {"mode": "colour", "kelvin": 10000}, "white")
    assert state["mode"] == "white" and state["kelvin"] == 6500
    assert L.checked({}, {"kelvin": 10000}, "colour")["kelvin"] == 10000


async def test_the_pages_api(aiohttp_client):
    mgr = CameraManager(None)
    client = await aiohttp_client(make_app(mgr))
    async with client.ws_connect("/ws") as ws:
        assert (await next_of(ws, "snapshot"))["lights"]["lights"] == []
        found = (await (await client.post("/api/lights/find")).json())["found"]
        r = await client.post("/api/lights", json={"key": found[0]["key"], "name": "  Key  light ", "kind": "colour"})
        light = (await r.json())["id"]
        while not (msg := await next_of(ws, "lights"))["lights"]:
            pass
        assert msg["lights"][0]["name"] == "Key light" and "address" not in msg["lights"][0]
    assert (await client.post(f"/api/lights/{light}/state", json={"brightness": 20})).status == 200
    for path, body in ((f"/api/lights/{light}/state", {"brightness": 200}), ("/api/lights/none/state", {"on": True}), ("/api/lights/all", {}),
                       (f"/api/lights/{light}/state", [1]), ("/api/looks/none/use", {}), ("/api/looks", {"name": ""}),
                       ("/api/lights", {"key": "nope", "name": "x", "kind": "white"}), ("/api/lights", {"key": "nope", "name": "x", "kind": []})):
        assert (await client.post(path, json=body)).status == 400, (path, body)
    look = (await (await client.post("/api/looks", json={"name": "Night", "project": "Ride"})).json())["id"]
    r = await client.post("/api/looks", json={"name": "night", "project": "ride"})
    assert r.status == 409 and (await r.json())["exists"] is True
    await client.post("/api/lights/all", json={"on": False})
    assert mgr.lights.lights[0]["state"]["on"] is False
    assert (await client.post(f"/api/looks/{look}/use")).status == 200
    assert mgr.lights.lights[0]["state"] == {**L.START, "brightness": 20}
    assert (await client.patch(f"/api/lights/{light}", json={"name": "Back"})).status == 200
    # Added as the wrong kind: put right, and its settings with it
    await client.post(f"/api/lights/{light}/state", json={"mode": "colour", "kelvin": 9000})
    assert (await client.patch(f"/api/lights/{light}", json={"name": "Back", "kind": "red"})).status == 400
    assert (await client.patch(f"/api/lights/{light}", json={"name": "Back", "kind": "white"})).status == 200
    assert (mgr.lights.lights[0]["kind"], mgr.lights.lights[0]["state"]["mode"], mgr.lights.lights[0]["state"]["kelvin"]) == ("white", "white", 6500)
    assert (await client.delete(f"/api/looks/{look}")).status == 200
    assert (await client.delete(f"/api/lights/{light}")).status == 200
    state = await (await client.get("/api/lights")).json()
    assert state["lights"] == state["looks"] == [] and state["pretend"] is True
    assert (await client.post("/practice/api/lights/find")).status == 403


async def test_another_of_a_look(aiohttp_client):
    """A copy has its own id, a name that is free where it goes, and doesn't change with the first."""
    mgr = CameraManager(None)
    client = await aiohttp_client(make_app(mgr))
    found = (await (await client.post("/api/lights/find")).json())["found"]
    await client.post("/api/lights", json={"key": found[0]["key"], "name": "Key", "kind": "colour"})
    look = (await (await client.post("/api/looks", json={"name": "Night", "project": "Ride"})).json())["id"]
    made = [await (await client.post(f"/api/looks/{look}/copy", json=body)).json() for body in ({}, {"project": "Walk"}, {"project": ""})]
    assert [m["name"] for m in made] == ["Night (2)", "Night", "Night"]
    assert [x["project"] for x in mgr.lights.looks] == ["Ride", "Ride", "Walk", ""] and len({x["id"] for x in mgr.lights.looks}) == 4
    mgr.lights.look(look)["lights"].clear()
    assert mgr.lights.look(made[0]["id"])["lights"]
    assert (await client.post(f"/api/looks/{look}/copy")).status == 200        # nothing sent at all
    assert (await client.post("/api/looks/none/copy", json={})).status == 400
    assert (await client.post(f"/api/looks/{look}/copy", json={"project": "x" * 41})).status == 400


async def test_a_look_or_some_lights_and_nothing_else(aiohttp_client):
    mgr = CameraManager(None)
    client = await aiohttp_client(make_app(mgr))
    post = lambda path, body: client.post(path, json=body)
    look = ""
    for name in ("Key", "Back"):
        free = [f for f in (await (await post("/api/lights/find", {})).json())["found"] if f["free"]]
        assert (await post("/api/lights", {"key": free[0]["key"], "name": name, "kind": "colour"})).status == 200
        if not look:
            await post(f"/api/lights/{mgr.lights.lights[0]['id']}/state", {"on": True, "brightness": 40})
            look = (await (await post("/api/looks", {"name": "Quiet"})).json())["id"]
    ids = [x["id"] for x in mgr.lights.lights]
    on = lambda: [x["id"] for x in mgr.lights.lights if x["state"]["on"]]
    await post("/api/lights/all", {"on": True})
    assert (await post(f"/api/looks/{look}/use", {})).status == 200 and on() == ids      # what isn't in it stays
    assert (await post(f"/api/looks/{look}/use", {"only": True})).status == 200 and on() == ids[:1]
    assert mgr.lights.lights[0]["state"]["brightness"] == 40
    await post("/api/lights/back", {})
    assert on() == ids
    assert (await post(f"/api/looks/{look}/use", {"only": True, "seconds": 0.1})).status == 200
    await asyncio.sleep(0.4)
    assert on() == ids[:1]
    assert (await post("/api/lights/all", {"only": ids[1:]})).status == 200 and on() == ids[1:]
    await post("/api/lights/back", {})
    assert on() == ids[:1]
    for wrong in ({"only": []}, {"only": ["nobody"]}, {"only": "x"}, {"only": [[1]]}, {}):
        assert (await post("/api/lights/all", wrong)).status == 400, wrong
    assert (await post(f"/api/looks/{look}/use", {"only": "yes"})).status == 400


async def test_not_on_a_relay_box(aiohttp_client, tmp_path):
    client = await aiohttp_client(make_app(CameraManager(tmp_path / "config.json"), box={"app_dir": tmp_path}))
    assert (await client.get("/api/lights")).status == 404


async def test_damaged_files_keep_nothing_from_starting(tmp_path):
    (tmp_path / "lights.json").write_text("{", encoding="utf-8")
    (tmp_path / "lights-mesh.json").write_text("{", encoding="utf-8")
    lights = Lights(tmp_path, lambda msg: None, FakeBle([], lambda: {}))
    assert lights.lights == [] and list(tmp_path.glob("lights.damaged-*.json"))
    with pytest.raises(LightError, match="can't be read"):      # and new keys never take the old ones' place
        await lights.find()
    assert (tmp_path / "lights-mesh.json").read_text() == "{"
    (tmp_path / "lights.json").write_text(json.dumps({"lights": [{"id": "a"}, {"id": "b", "address": "x", "name": "Key", "kind": "white", "state": {"on": False}}],
                                                      "looks": [{"id": "c", "name": "n", "project": "", "lights": {"b": {"brightness": 500}}}]}))
    lights = Lights(tmp_path, lambda msg: None)
    assert [x["id"] for x in lights.lights] == ["b"] and lights.looks == []
    with pytest.raises(LookThere):
        await lights.save_look("One")
        await lights.save_look("one")


async def test_without_the_extra_parts_it_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "bleak", None)
    with pytest.raises(LightError, match="pip install bleak cryptography"):
        await Lights(tmp_path, lambda msg: None).find()


async def test_changing_and_deleting_a_look(tmp_path):
    lights = Lights(tmp_path, lambda _m: None)
    lights.lights.append({"id": "key", "address": "x", "name": "Key", "kind": "colour", "state": {**START, "brightness": 10}})
    day, night = await lights.save_look("Day"), await lights.save_look("Night", "Ride")
    with pytest.raises(LookThere):
        await lights.change_look(night["id"], {"name": "day", "project": ""})
    await lights.change_look(night["id"], {"name": "Late"})
    assert (night["name"], night["project"]) == ("Late", "Ride")
    # Saved again as it is now, and that undone. Its new name isn't
    lights.lights[0]["state"]["brightness"] = 90
    undo = await lights.look_again(day["id"])
    assert lights.look(day["id"])["lights"]["key"]["brightness"] == 90 and len(lights.looks) == 2
    await lights.change_look(day["id"], {"name": "Noon"})
    back = await lights.restore_look(undo)
    assert (back["id"], back["name"], back["lights"]["key"]["brightness"]) == (day["id"], "Noon", 10) and lights.gone.kept == []
    # Deleted, and put back after a restart
    undo = await lights.remove_look(day["id"])
    again = Lights(tmp_path, lambda _m: None)
    assert [x["name"] for x in again.looks] == ["Late"] and [e["name"] for e in again.gone.shown()] == ["Noon"]
    assert (await again.restore_look(undo))["id"] == day["id"] and len(again.looks) == 2
    (tmp_path / "removed.json").write_text("{")
    assert Lights(tmp_path, lambda _m: None).gone.kept == [] and list(tmp_path.glob("removed.damaged-*"))


async def test_a_look_that_cannot_be_kept_is_not_deleted(tmp_path, monkeypatch):
    lights = Lights(tmp_path, lambda _m: None)
    lights.lights.append({"id": "key", "address": "x", "name": "Key", "kind": "colour", "state": dict(START)})
    look = await lights.save_look("Day")

    def full(*_a):
        raise OSError("full")
    monkeypatch.setattr("multicam.vendor.meshlight.state_file.atomic_write", full)
    with pytest.raises(LightError, match="nothing was changed"):
        await lights.remove_look(look["id"])
    assert lights.looks == [look] and lights.gone.kept == []


MT_PRO = b"000F5-F5E8E5" + b"\x0f" * 4


def bits(message: bytes, start: int, width: int) -> int:
    """What a field of a message holds. It also has to be whole: 10 bytes after the first, that add up."""
    assert len(message) == 11 and message[0] == 0x26 and message[1] == sum(message[2:]) & 0xFF
    return int.from_bytes(message[1:], "little") >> start & (1 << width) - 1


def told(name: str, **state) -> list[bytes]:
    effect = {**L.wled.EFFECT, **L.tubes.TUBE.known({"name": name, **state.pop("effect", {})}, None)}
    return L.tubes.messages({**L.START, "effect": effect, **state})


def test_every_effect_of_a_tube_makes_whole_messages():
    for effect in L.tubes.EFFECTS[1:]:
        for speed in (0, 50, 100):
            for look in ({"mode": "white", "kelvin": 2000}, {"mode": "white", "kelvin": 10000}, {"mode": "colour", "hue": 360}):
                messages = told(effect["name"], **look, brightness=100, effect={"speed": speed})
                assert messages and all(bits(m, 72, 8) in (0xA1, 0xA2) for m in messages)
                assert bits(messages[-1], 62, 2) in (1, 2)      # the last one starts it
    assert L.tubes.messages(dict(L.START)) is None and told("Solid") is None


def test_what_a_tube_is_told_for_an_effect():
    colour, control = told("Fire", mode="white", kelvin=3000, brightness=40)[::-1]
    assert (bits(control, 64, 8), bits(control, 62, 2), bits(control, 51, 10)) == (14, 3, 400)
    assert (bits(colour, 62, 2), bits(colour, 61, 1), bits(colour, 58, 3), bits(colour, 49, 9), bits(colour, 40, 9)) == (1, 1, 0, 60, 40)
    chase = told("Two pixel chase", mode="colour", hue=120, saturation=90, effect={"reverse": True})
    assert [bits(m, 60, 2) for m in chase] == [1, 1, 1, 0] and [bits(m, 56, 4) for m in chase[:3]] == [0, 1, 2]
    assert [bits(m, 44, 2) for m in chase[:3]] == [2, 1, 1] and [bits(m, 35, 9) for m in chase[1:3]] == [120, 240] and bits(chase[1], 28, 7) == 90
    assert bits(chase[3], 62, 2) == 2 and bits(chase[3], 56, 2) == 0
    fade = told("Colour fade", effect={"colours": ["#00ff00", "#ff0000"]})
    assert len(fade) == 4 and bits(fade[-1], 56, 4) == 3
    slow, fast = (bits(told("Rainbow", effect={"speed": s})[0], 39, 10) for s in (0, 100))
    assert (slow, fast) == (1, 640)


async def test_a_tube_plays_its_own_effects_and_looks_keep_them(tmp_path):
    mt = FakeLamp(MT_PRO)
    mt.sidus = bytes.fromhex("269d010000004081d60302")
    lights = real(tmp_path, mt)
    tube = await lights.add(mt.address, "Tube", "white")
    assert tube["kind"] == "colour" and tube["kelvin"] == [2000, 10000]      # chosen wrongly, but it is known
    await idle(lights)
    assert lights.to_dict()["lights"][0]["effects"] and "Rainbow" in [e["name"] for e in lights.effects(tube["id"])["effects"]]
    plain = await lights.save_look("Plain")
    lights.set(tube["id"], {"effect": {"name": "two pixel CHASE", "colours": ["#ff0000"]}})
    mt.told.clear()
    await idle(lights)
    assert tube["state"]["effect"]["name"] == "Two pixel chase" and tube["state"]["effect"]["colours"] == ["#ff0000", "#000000"]
    assert [m for m in mt.told if m != sidus.ask()] == L.tubes.messages(tube["state"])
    await lights.save_look("Chase")
    lights.set(tube["id"], {"effect": {"name": "Solid"}})
    mt.told.clear()
    await idle(lights)
    assert sidus.cct(5600, 50) in mt.told
    for bad in ({"name": "Fire Flicker"}, {"speed": 101}, "Rainbow"):
        with pytest.raises(LightError):
            lights.set(tube["id"], {"effect": bad})
    lights.cue({"look": "Rainbow, 30%"})
    assert (tube["state"]["effect"]["name"], tube["state"]["brightness"]) == ("Rainbow", 30)
    lights.cue({"look": "Plain"})
    assert tube["state"]["effect"]["name"] == "Solid" and plain
    lights.cue({"look": "Chase"})
    assert tube["state"]["effect"]["name"] == "Two pixel chase"
    await idle(lights)
    await lights.close()


async def test_a_tube_added_as_white_only_gets_its_colours(tmp_path):
    (tmp_path / "lights.json").write_text(json.dumps({"lights": [{"id": "a", "address": MT_PRO.hex(), "name": "TUBE1", "kind": "white",
                                                                  "state": {**L.START, "brightness": 91, "kelvin": 2700}}], "looks": []}), encoding="utf-8")
    tube = real(tmp_path).lights[0]
    assert (tube["kind"], tube["kelvin"], tube["state"]["brightness"], tube["state"]["effect"]["name"]) == ("colour", [2000, 10000], 91, "Solid")
