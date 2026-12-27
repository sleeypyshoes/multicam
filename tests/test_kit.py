"""Kit that plug-ins control. A stand-in for Studio's closed-off runner (fake_runner.py) runs plug-ins written in Python here;
with GORILLAGEAR_STUDIO_BIN set to a built Studio, the last test runs its real one with a real plug-in."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from aiohttp import web

from multicam import suite
from multicam.kit import Kit, KitError, link, plugins
from multicam.kit.worker import Worker
from multicam.manager import CameraManager
from multicam.server import make_app

FAKE = [sys.executable, str(Path(__file__).with_name("fake_runner.py"))]
JPEG = b"\xff\xd8" + b"picture" * 50 + b"\xff\xd9"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """Studio's shared folder. studio.add(id, device, connect, code) puts a plug-in there, switched on and agreed to."""
    monkeypatch.setenv("GORILLAGEAR_STUDIO_DIR", str(tmp_path / "studio"))
    monkeypatch.setenv("GORILLAGEAR_KIT_RUNNER", json.dumps(FAKE))
    monkeypatch.setattr("multicam.kit.devices.LOOK", 0.1)
    monkeypatch.setattr("multicam.kit.devices.FIRST", 0.05)

    class Studio:
        folder = tmp_path / "studio"
        agreed: dict = {}
        on: dict = {}

        def add(self, name, device, connect, code, agree=None, **kit):
            data = {"suite": 1, "id": name, "name": name.split(".")[1].title(), "kind": "plugin", "type": "kit", "version": "1.0.0", "for": ["multicam"],
                    "kit": {"device": device, "connect": connect, **kit}}
            at = self.folder / "plugins" / name
            at.mkdir(parents=True, exist_ok=True)
            (at / "suite-app.json").write_text(json.dumps(data))
            (at / "kit.js").write_text(code)
            self.agreed[name] = agree or plugins.parse(data, at).uses()
            self.switch(name, True)

        def switch(self, name, on):
            self.on[name] = on
            (self.folder / "switches.json").write_text(json.dumps({"version": 1, "plugins": self.on, "allowed": self.agreed}))
    s = Studio()
    s.agreed, s.on = {}, {}
    return s


async def until(what, seconds=5.0):
    end = asyncio.get_running_loop().time() + seconds
    while not what():
        assert asyncio.get_running_loop().time() < end, "it never came"
        await asyncio.sleep(0.02)


async def serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


SLIDER = """
async def connect():
    say("can", can=["set", "stop"])
    say("controls", controls=[dict(key="position", type="range", label="Position", min=0, max=100, value=5, main=True),
        dict(key="left", type="hold", label="Left"), dict(key="home", type="button", label="Home"), dict(key="now", type="text", label="Now")])
async def on_set(m):
    say("values", values={m["key"]: m["value"], "now": "%s=%s" % (m["key"], m["value"])})
async def on_stop(m):
    say("note", text="stopped")
"""


# ----- what a person agreed to -------------------------------------------------------------
@pytest.mark.parametrize("kit, uses", [      # the same table as in Studio's internal/plugins/kit_test.go
    ({"device": "slider", "connect": {"how": "none"}}, "kit.slider"),
    ({"device": "camera", "connect": {"how": "http", "ports": [8080, 80, 80]}}, "kit.camera reach.http:80,8080"),
    ({"device": "other", "connect": {"how": "http", "https": True, "ports": [443]}}, "kit.other reach.https:443"),
    ({"device": "slider", "connect": {"how": "bluetooth", "names": ["Shark", "Nano II"], "services": ["ffe0", "180f"]}},
     "kit.slider reach.bluetooth:Nano II,Shark|180f,ffe0"),
])
def test_same_words_as_studio(kit, uses):
    data = {"suite": 1, "id": "a.b", "name": "B", "type": "kit", "for": ["multicam"], "kit": kit}
    assert " ".join(plugins.parse(data, Path("a.b")).uses()) == uses


def test_only_what_was_agreed_to_is_on(studio):
    studio.add("mine.one", "slider", {"how": "tcp", "ports": [80]}, "")
    studio.add("mine.more", "slider", {"how": "tcp", "ports": [80, 22]}, "", agree=["kit.slider", "reach.tcp:80"])
    studio.add("mine.off", "slider", {"how": "none"}, "")
    studio.switch("mine.off", False)
    assert list(plugins.switched_on()) == ["mine.one"]
    at = studio.folder / "plugins/mine.one/suite-app.json"
    good = json.loads(at.read_text())
    for change in ({"device": "drone"}, {"connect": {"how": "tcp"}}, {"connect": {"how": "bluetooth"}}, {"connect": {"how": "tcp", "ports": [0]}}):
        at.write_text(json.dumps({**good, "kit": {**good["kit"], **change}}))
        assert plugins.switched_on() == {}, change


async def test_only_the_persons_own_network(monkeypatch):
    for bad in ("8.8.8.8", "127.0.0.1", "0.0.0.0", "::1", "224.0.0.1", "1.1.1.1:80", "http://192.168.1.4", "", "::ffff:127.0.0.1"):
        with pytest.raises(KitError):
            await link.find_address(bad)
    assert await link.find_address("10.255.3.77") == "10.255.3.77"
    monkeypatch.setattr(link, "own_addresses", lambda: ["10.255.3.77"])
    with pytest.raises(KitError, match="this computer"):
        await link.find_address("10.255.3.77")


# ----- a slider ------------------------------------------------------------------------------
async def test_a_slider(studio, tmp_path, monkeypatch):
    monkeypatch.setattr("multicam.kit.worker.HELD", 0.3)
    studio.add("mine.rail", "slider", {"how": "none"}, SLIDER)
    said = []
    kit = Kit(tmp_path, said.append)
    kit.start()
    d = await kit.add("mine.rail", " My  rail ", {})
    await until(lambda: d.ready)
    shown = kit.to_dict()["devices"][0]
    assert (shown["name"], shown["status"], shown["values"]["position"], shown["beside"]) == ("My rail", "ready", 5, True)
    await kit.set(d.entry["id"], "position", 250)
    assert d.worker.values["position"] == 100, "kept in its range"
    for key, value in (("position", "far"), ("nothing", 1), ("now", "x"), ("left", 3)):
        with pytest.raises(KitError):
            await kit.set(d.entry["id"], key, value)
    # Held, and the screen that held it is gone
    await kit.set(d.entry["id"], "left", True)
    await asyncio.sleep(0.2)
    await kit.set(d.entry["id"], "left", True)
    await asyncio.sleep(0.2)
    assert d.worker.values["left"] is True
    await until(lambda: d.worker.values["left"] is False, 1)
    await kit.halt()
    assert d.worker.note == "stopped"
    await until(lambda: said and said[-1]["devices"][0]["note"] == "stopped")
    await kit.close()
    again = Kit(tmp_path, said.append)
    assert [x.entry["name"] for x in again.devices] == ["My rail"]


async def test_switched_off_and_changed(studio, tmp_path):
    studio.add("mine.rail", "slider", {"how": "none"}, SLIDER)
    busy = []
    kit = Kit(tmp_path, lambda _m: None, busy=lambda: bool(busy))
    kit.start()
    d = await kit.add("mine.rail", "Rail", {})
    await until(lambda: d.ready)
    busy.append(1)
    studio.switch("mine.rail", False)
    await asyncio.sleep(0.4)
    assert d.ready, "left alone while something records"
    busy.clear()
    await until(lambda: not d.ready)
    await until(lambda: d.problem == plugins.NOT_ON)
    assert d.shown()["status"] == "off"
    studio.add("mine.rail", "slider", {"how": "none"}, SLIDER.replace("value=5", "value=9"))
    await until(lambda: d.ready and d.worker.values["position"] == 9)
    await kit.close()


async def test_one_that_goes_wrong(studio, tmp_path, monkeypatch):
    monkeypatch.setattr("multicam.kit.worker.READY", 1.0)
    monkeypatch.setattr("multicam.kit.worker.DONE", 0.3)
    code = {"fails": 'async def connect():\n    say("failed", error="no luck")', "dies": "async def connect():\n    os._exit(1)",
            "hangs": "async def connect():\n    await asyncio.sleep(60)", "asks": 'async def connect():\n    say("log", text=(await ask("http", method="GET", path="/"))["error"])\n    say("failed", error="done")',
            "rubbish": 'async def connect():\n    out("not json"); out("[]"); say("controls", controls=[{"key": "../x"}]); say("nonsense"); say("values", values={"a": {}}); say("battery", percent="x")'}
    for name, c in code.items():
        studio.add(f"mine.{name}", "other", {"how": "none"}, c)
    on = plugins.switched_on()

    async def why(name):
        w = Worker(on[f"mine.{name}"], {}, None, plugins.runner(), lambda: None, lambda _v: None)
        task = asyncio.create_task(w.run())
        done, _ = await asyncio.wait({task}, timeout=3)
        if not done:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return w
        return str(task.exception())
    assert await why("fails") == "no luck"
    assert "stopped working" in await why("dies")
    assert "ready" in await why("hangs")
    assert await why("asks") == "done"
    w = await why("rubbish")
    assert isinstance(w, Worker) and w.controls == [] and w.values == {} and w.battery is None


async def test_without_studio(studio, tmp_path, monkeypatch):
    monkeypatch.delenv("GORILLAGEAR_KIT_RUNNER")
    studio.add("mine.rail", "slider", {"how": "none"}, SLIDER)
    with pytest.raises(KitError, match="Studio"):
        plugins.runner()
    apps = suite.shared_folder() / "apps"
    apps.mkdir()
    (apps / "hub.json").write_text(json.dumps({"kit_runner": FAKE}))
    assert plugins.runner() == FAKE


# ----- the ways to a device ------------------------------------------------------------------
async def test_http_reaches_one_device_only(studio, tmp_path):
    seen = []

    async def answer(r):
        seen.append((r.method, r.path_qs, r.headers.get("X-A"), r.host, await r.text()))
        if r.path == "/away":
            raise web.HTTPFound("http://example.com/")
        return web.json_response({"name": "Rail"})
    app = web.Application()
    app.router.add_route("*", "/{p:.*}", answer)
    server, port = await serve(app)
    studio.add("mine.web", "other", {"how": "http", "ports": [port]}, """
async def connect():
    a = await ask("http", method="POST", path="/x?a=%20b", body=b64(b"hi"), headers={"X-A": "1", "Host": "evil", "X-B": "a\\nb"})
    b = await ask("http", method="GET", path="/away")
    c = [(await ask("http", **{"method": "GET", "path": "/", **bad})).get("error", "") for bad in
         (dict(port=1), dict(path="//evil.com/"), dict(path="http://evil.com"), dict(path="/a b"), dict(method="TRACE"), dict(path=None))]
    d = await ask("send", body="")
    say("values", values=dict(a=a["status"], b=b["status"], c=sum(bool(e) for e in c), d=d["error"][:40]))
""")
    kit = Kit(tmp_path, lambda _m: None, here_too=True)
    kit.start()
    with pytest.raises(KitError, match="address"):
        await kit.add("mine.web", "Web", {})
    d = await kit.add("mine.web", "Web", {"address": "127.0.0.1", "more": "x"})
    await until(lambda: d.ready)
    assert d.entry["options"] == {"address": "127.0.0.1"}
    v = d.worker.values
    assert (v["a"], v["b"], v["c"]) == (200, 302, 5), "// stays a path on the same device"
    assert v["d"].startswith("This plug-in reaches")
    assert seen[0] == ("POST", "/x?a=%20b", "1", f"127.0.0.1:{port}", "hi")
    assert all(host == f"127.0.0.1:{port}" for _m, _p, _a, host, _b in seen)
    await kit.close()
    await server.cleanup()


async def test_tcp_and_udp(studio, tmp_path):
    async def talk(reader, writer):
        writer.write(b"hello")
        while data := await reader.read(100):
            if data == b"bye":
                break
            writer.write(data.upper())
        writer.close()
    server = await asyncio.start_server(talk, "127.0.0.1", 0)

    class Echo(asyncio.DatagramProtocol):
        def connection_made(self, t):
            self.t = t

        def datagram_received(self, data, addr):
            self.t.sendto(data.upper(), addr)
    t, _ = await asyncio.get_running_loop().create_datagram_endpoint(Echo, local_addr=("127.0.0.1", 0))
    code = """
got = b""
def data(char, b):
    global got
    got += b
    say("values", values={"got": got.decode()})
async def connect():
    say("can", can=["set"])
    say("controls", controls=[dict(key="go", type="choice", label="Go", options=["bye"])])
    await ask("send", body=b64(b"abc"))
async def on_set(m):
    await ask("send", body=b64(m["value"].encode()))
"""
    studio.add("mine.tcp", "other", {"how": "tcp", "ports": [server.sockets[0].getsockname()[1]]}, code)
    studio.add("mine.udp", "other", {"how": "udp", "ports": [t.get_extra_info("sockname")[1]]}, code)
    kit = Kit(tmp_path, lambda _m: None, here_too=True)
    kit.start()
    tcp, udp = [await kit.add(p, p, {"address": "127.0.0.1"}) for p in ("mine.tcp", "mine.udp")]
    await until(lambda: tcp.ready and udp.ready and tcp.worker.values.get("got") == "helloABC" and udp.worker.values.get("got") == "ABC")
    first = tcp.worker
    try:      # the device closes at once: whether that or the plug-in's answer comes first is up to the computer
        await kit.set(tcp.entry["id"], "go", "bye")
    except KitError as exc:
        assert "closed" in str(exc)
    await until(lambda: tcp.ready and tcp.worker is not first)      # closed by the device, and tried again
    await kit.close()
    server.close()
    t.close()


class Air:
    """Bluetooth with three devices near."""

    def __init__(self):
        self.near = {"AA": ("AA", "Shark Nano", [], -50), "BB": ("BB", "My headphones", [], -40), "CC": ("CC", "", [link.full("ffe0")], -60)}
        self.written, self.clients = [], []

    async def scan(self, seconds, until=""):
        return self.near

    def client(self, device, gone):
        air = self

        class Client:
            async def connect(self):
                air.clients.append(self)

            async def disconnect(self):
                air.clients.remove(self)

            async def read_gatt_char(self, char):
                return bytearray([80])

            async def write_gatt_char(self, char, data, response):
                air.written.append((char, bytes(data), response))
                self.tell(None, bytearray(data[::-1]))

            async def start_notify(self, char, tell):
                self.tell = tell
            lose = staticmethod(lambda: gone(None))
        return Client()


async def test_bluetooth(studio, tmp_path):
    studio.add("mine.ble", "slider", {"how": "bluetooth", "names": ["Shark"], "services": ["ffe0"]}, """
def data(char, b):
    say("values", values={"got": char + b.hex()})
async def connect():
    await ask("subscribe", char="ffe1")
    level = unb64((await ask("read", char="2a19"))["body"])[0]
    say("battery", percent=level)
    await ask("write", char="ffe6", body=b64(b"\\x01\\x02"), answer=False)
    say("values", values={"bad": (await ask("read", char="x"))["error"]})
""")
    air = Air()
    kit = Kit(tmp_path, lambda _m: None, radio=air)
    kit.start()
    assert [f["address"] for f in await kit.find("mine.ble")] == ["AA", "CC"], "never one it wasn't agreed to have"
    d = await kit.add("mine.ble", "Shark", {"address": "AA"})
    await until(lambda: d.ready and d.worker.values.get("got") == "ffe10201")
    assert d.worker.battery == 80 and air.written == [(link.full("ffe6"), b"\x01\x02", False)]
    other = await kit.add("mine.ble", "Ears", {"address": "BB"})
    await until(lambda: "may have" in other.problem)
    first = d.worker
    air.clients[0].lose()
    await until(lambda: d.ready and d.worker is not first)
    faint = await kit.add("mine.ble", "Faint", {"address": "DD"})      # heard, but not yet who it is
    air.near["DD"] = ("DD", "", [], -80)
    await until(lambda: "Not reached" in faint.problem)
    air.near["DD"] = ("DD", "Shark Mini", [], -80)
    await until(lambda: faint.ready)
    await kit.close()
    assert not air.clients


async def test_never_looks_for_one_while_another_moves(studio, tmp_path):
    studio.add("mine.ble", "slider", {"how": "bluetooth", "names": ["Shark"], "services": []}, "async def connect():\n    pass\n")

    class Slow(Air):
        looking = looked = 0

        async def scan(self, seconds, until=""):
            self.looking += 1
            self.looked += 1
            try:
                await asyncio.sleep(0.4)
            finally:
                self.looking -= 1
            return {}
    air = Slow()
    kit = Kit(tmp_path, lambda _m: None, radio=air)
    kit.start()
    d = await kit.add("mine.ble", "Shark", {"address": "AA"})
    await until(lambda: air.looking)
    moving = True
    kit.moving = d.worker.link.moving = lambda: moving
    await until(lambda: not air.looking)
    looked = air.looked
    with pytest.raises(KitError, match="moving"):
        await kit.find("mine.ble")
    await asyncio.sleep(0.5)
    assert air.looked == looked, "it waits"
    moving = False
    await until(lambda: "Not reached" in d.problem)
    assert air.looked > looked
    await kit.close()


# ----- in Multicam ------------------------------------------------------------------------------
CAMERA = """
rec = False
async def connect():
    say("can", can=["set", "record"])
    say("controls", controls=[dict(key="iso", type="choice", label="ISO", options=["100", "200"], value="100"),
        dict(key="grid", type="switch", label="Grid", value=False), dict(key="zoom", type="range", label="Zoom", min=1, max=4, value=1),
        dict(key="format", type="button", label="Do it")])
    say("picture", picture=dict(kind=KIND, path="/pic", port=0, headers={}, fps=20))
    say("recording", on=False)
    say("keep", value={"token": "t"})
async def on_set(m):
    say("values", values={m["key"]: m["value"]})
async def on_record(m):
    say("recording", on=m["on"])
"""


@pytest.mark.parametrize("kind", ["mjpeg", "jpeg", "mjpeg-no-length"])
async def test_a_camera(studio, tmp_path, aiohttp_client, kind):
    async def pic(r):
        if kind == "jpeg":
            return web.Response(body=JPEG, content_type="image/jpeg")
        out = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=--foo"})
        await out.prepare(r)
        while True:
            length = b"" if "no" in kind else b"Content-Length: %d\r\n" % len(JPEG)
            await out.write(b"--foo\r\nContent-Type: image/jpeg\r\n" + length + b"\r\n" + JPEG + b"\r\n")
            await asyncio.sleep(0.05)
    app = web.Application()
    app.router.add_get("/pic", pic)
    server, port = await serve(app)
    studio.add("mine.cam", "camera", {"how": "http", "ports": [port], "fields": [{"key": "code", "label": "Code", "secret": True}]},
               CAMERA.replace("KIND", repr(kind.split("-")[0])))
    m = CameraManager(tmp_path / "config.json")
    m.kit.here_too = True
    client = await aiohttp_client(make_app(m))
    driver = next(d for d in (await (await client.get("/api/drivers")).json())["drivers"] if d["id"] == "kit:mine.cam")
    assert [f["key"] for f in driver["fields"]][:2] == ["address", "code"]
    r = await (await client.post("/api/cameras", json={"driver": "kit:mine.cam", "name": "Own", "options": {"address": "127.0.0.1", "code": "s3", "kit_kept": "x"}})).json()
    assert r["ok"], r
    cam = m.cameras[0]
    await until(lambda: cam.state.connected and cam.frames.latest == JPEG)
    seen = cam.to_dict()
    assert seen["options"] == {"address": "127.0.0.1"} and seen["driver_label"] == "Cam"
    assert seen["state"]["settings"] == {"iso": "100"} and [e["type"] for e in seen["state"]["extra"]] == ["toggle", "range", "button"]
    for key, value in (("iso", "200"), ("kit_grid", "On"), ("kit_zoom", "9"), ("kit_format", "Do it")):
        assert (await client.post(f"/api/cameras/{cam.id}/setting", json={"key": key, "value": value})).status == 200, key
    assert cam.state.settings["iso"] == "200" and cam.state.get_extra("kit_zoom")["value"] == 4 and cam.state.get_extra("kit_grid")["value"] == "On"
    await client.post("/api/record_all", json={"recording": True})
    await until(lambda: cam.state.recording)
    assert m.busy() == ["recording"]
    await client.post("/api/record_all", json={"recording": False})
    await until(lambda: not cam.state.recording)
    await until(lambda: cam.options.get("kit_kept") == {"token": "t"})
    assert (await client.patch(f"/api/cameras/{cam.id}", json={"options": {"address": "127.0.0.1", "code": ""}})).status == 200
    assert cam.options["code"] == "s3"
    studio.switch("mine.cam", False)
    await until(lambda: "switched on" in (cam.state.error or ""))
    assert (await client.post("/api/cameras", json={"driver": "kit:mine.cam", "name": "Two"})).status == 400
    await server.cleanup()


async def test_a_light_and_the_web_api(studio, tmp_path, aiohttp_client):
    studio.add("mine.lamp", "light", {"how": "none"}, """
async def connect():
    say("can", can=["light"])
    say("values", values={"brightness": 33, "on": False})
async def on_light(m):
    if m["state"]["brightness"] > 90: raise ValueError("too bright")
    say("note", text="%(on)s %(brightness)s %(kelvin)s" % m["state"])
""", light={"colour": False, "kelvin": [3000, 5000]})
    studio.add("mine.rail", "slider", {"how": "none", "fields": [{"key": "pin", "label": "PIN", "secret": True}]}, SLIDER)
    m = CameraManager(tmp_path / "config.json")
    client = await aiohttp_client(make_app(m))

    async def do(method, path, status=200, **data):
        r = await client.request(method, path, json=data)
        assert r.status == status, await r.text()
        return await r.json()
    await do("POST", "/api/kit", plugin="mine.lamp", name="Desk", options={})
    await until(lambda: m.lights.to_dict()["lights"][0]["status"] == "ok")
    light = m.lights.lights[0]
    assert light["state"]["brightness"] == 33 and light["state"]["on"] is False, "as the light says it is"
    assert m.lights.to_dict()["lights"][0]["kelvin_range"] == [3000, 5000]
    await do("POST", f"/api/lights/{light['id']}/state", on=True, brightness=60, kelvin=9000)
    device = m.kit.devices[0]
    await until(lambda: device.worker.note == "True 60 5000")
    look = await do("POST", "/api/looks", name="Warm")
    await do("POST", f"/api/lights/{light['id']}/state", brightness=95)
    await until(lambda: m.lights.to_dict()["lights"][0]["problem"] == "too bright")
    await do("POST", f"/api/looks/{look['id']}/use")
    await until(lambda: device.worker.note == "True 60 5000" and m.lights.to_dict()["lights"][0]["status"] == "ok")
    assert m.kit.to_dict()["devices"] == [], "a light shows among the lights"
    rail = (await do("POST", "/api/kit", plugin="mine.rail", name="Rail", options={"pin": "own-pin"}))["id"]
    await until(lambda: m.kit.get(rail).ready)
    await do("POST", f"/api/kit/{rail}/set", key="position", value=40)
    state = await (await client.get("/api/state")).json()
    assert state["kit"]["devices"][0]["values"]["position"] == 40 and state["kit"]["devices"][0]["options"] == {}
    assert "own-pin" not in json.dumps(state)
    await do("PATCH", f"/api/kit/{rail}", name="Long rail", beside=False, options={"pin": ""})
    assert m.kit.get(rail).entry["options"] == {"pin": "own-pin"}
    await do("POST", "/api/kit/stop")
    await do("DELETE", f"/api/kit/{device.entry['id']}", status=400)
    await do("DELETE", f"/api/kit/{rail}")
    await do("DELETE", f"/api/lights/{light['id']}")
    assert m.kit.devices == [] and json.loads((tmp_path / "kit.json").read_text()) == {"devices": [], "moves": [], "live": "ask"}
    assert (await client.get("/practice/api/kit")).status in (403, 404)


async def test_a_light_set_while_it_connects(studio, tmp_path):
    """What a person chose before the plug-in was ready reaches the light."""
    studio.add("mine.lamp", "light", {"how": "none"}, """
import asyncio
async def connect():
    say("can", can=["light"])
    await asyncio.sleep(0.6)
async def on_light(m): say("note", text="Now %s" % m["state"]["brightness"])
""", light={"colour": False, "kelvin": [3000, 5000]})
    m = CameraManager(tmp_path / "config.json")
    m.kit.start()
    light = await m.lights.add_kit("mine.lamp", "Desk", {})
    m.lights.set(light["id"], {"brightness": 40})
    await asyncio.sleep(0.1)
    m.lights.set(light["id"], {"brightness": 70})
    device = m.kit.devices[0]
    assert not device.ready
    await until(lambda: device.worker and device.worker.note == "Now 70")
    await m.kit.close()


async def test_a_relay_box_has_none(tmp_path):
    m = CameraManager(tmp_path / "config.json")
    make_app(m, box={"app_dir": tmp_path})
    assert m.kit is None and m.snapshot()["kit"]["devices"] == []


@pytest.mark.skipif("GORILLAGEAR_STUDIO_BIN" not in os.environ, reason="needs a built Studio")
async def test_studios_own_runner(studio, tmp_path, monkeypatch):
    monkeypatch.setenv("GORILLAGEAR_KIT_RUNNER", json.dumps([os.environ["GORILLAGEAR_STUDIO_BIN"], "--kit-run"]))
    studio.add("mine.rail", "slider", {"how": "none"}, """kit({ connect() { device.controls([{key: 'a', type: 'range', label: 'A', min: 0, max: 9}]); },
        set(k, v) { device.show({[k]: v}); device.keep({[k]: v}); }, stop() { device.note('stopped'); } });""")
    kit = Kit(tmp_path, lambda _m: None)
    kit.start()
    d = await kit.add("mine.rail", "Rail", {})
    await until(lambda: d.ready)
    await kit.set(d.entry["id"], "a", 7)
    await kit.halt()
    assert (d.worker.values["a"], d.worker.note, d.entry["kept"]) == (7, "stopped", {"a": 7})
    await kit.close()
