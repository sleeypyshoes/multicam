import json

from multicam.manager import CameraManager
from multicam.server import make_app


async def test_api_flow(aiohttp_client, tmp_path):
    cfg = tmp_path / "config.json"
    mgr = CameraManager(cfg)
    mgr.load()
    client = await aiohttp_client(make_app(mgr))
    page = await (await client.get("/")).text()
    for name in ("style.css", "picture.js", "app.js", "pad.js"):
        assert f"/static/{name}?v=" in page
        assert (await client.get(f"/static/{name}")).status == 200
    r = await client.post("/api/cameras", json={"driver": "simulated", "name": "Wide",
                                                "options": {"width": 320, "height": 180}})
    cam_id = (await r.json())["camera"]["id"]
    assert cfg.exists() and "Wide" in cfg.read_text()

    import asyncio
    for _ in range(100):
        if mgr.get(cam_id).state.connected and mgr.get(cam_id).frames.latest:
            break
        await asyncio.sleep(0.05)

    r = await client.post(f"/api/cameras/{cam_id}/setting", json={"key": "iso", "value": "400"})
    assert (await r.json())["camera"]["state"]["settings"]["iso"] == "400"
    r = await client.post(f"/api/cameras/{cam_id}/setting", json={"key": "iso", "value": "7"})
    assert r.status == 400

    r = await client.post("/api/record_all", json={"on": True})
    assert (await r.json())["ok"]
    assert mgr.get(cam_id).state.recording

    r = await client.get(f"/snapshot/{cam_id}.jpg")
    assert r.status == 200 and (await r.read())[:2] == b"\xff\xd8"
    assert r.headers["X-Frame-Live"] == "1" and 0 <= int(r.headers["X-Frame-Age-Ms"]) <= 2500
    assert r.headers["Access-Control-Expose-Headers"] == "X-Frame-Age-Ms, X-Frame-Live"

    async with client.ws_connect("/ws") as ws:
        msg = await ws.receive_json()
        assert msg["type"] == "snapshot" and msg["cameras"][0]["name"] == "Wide"

    for i in range(3):
        r = await client.post("/api/cameras", json={"driver": "simulated", "name": f"C{i}"})
        assert r.status == 200
    r = await client.delete(f"/api/cameras/{cam_id}")
    assert r.status == 200
    assert len(mgr.cameras) == 3


async def test_as_many_cameras_as_wanted(aiohttp_client, tmp_path):
    """No fixed number: twelve are added, all are live and record together, and all are there after a restart."""
    import asyncio
    cfg = tmp_path / "config.json"
    mgr = CameraManager(cfg)
    mgr.load()
    client = await aiohttp_client(make_app(mgr))
    for i in range(12):
        r = await client.post("/api/cameras", json={"driver": "simulated", "name": f"C{i}", "options": {"width": 160, "height": 90, "fps": 5}})
        assert r.status == 200
    for _ in range(200):
        if all(c.state.connected and c.frames.latest for c in mgr.cameras):
            break
        await asyncio.sleep(0.05)
    assert all(c.state.battery > 0 for c in mgr.cameras)
    assert (await (await client.post("/api/record_all", json={"on": True})).json())["ok"]
    assert sum(c.state.recording for c in mgr.cameras) == 12

    again = CameraManager(cfg)
    again.load()
    assert [c.name for c in again.cameras] == [f"C{i}" for i in range(12)]


async def test_cameras_that_hold_a_thread_leave_room_for_the_rest(aiohttp_client):
    """A connected DJI camera keeps a thread busy. Forty of them don't stop everything else that needs one."""
    import asyncio
    import threading
    client = await aiohttp_client(make_app(CameraManager(None)))
    done = threading.Event()
    held = [asyncio.ensure_future(asyncio.to_thread(done.wait, 20)) for _ in range(40)]
    try:
        assert (await client.get("/")).status == 200
        assert await asyncio.wait_for(asyncio.to_thread(lambda: "there"), 5) == "there"
    finally:
        done.set()
        await asyncio.gather(*held)


async def test_copy_settings(aiohttp_client):
    import asyncio
    mgr = CameraManager(None)
    mgr.config["cameras"] = [{"id": f"s{i}", "name": f"C{i}", "driver": "simulated",
                              "options": {"width": 320, "height": 180, "index": 0}} for i in range(3)]
    mgr.load()
    client = await aiohttp_client(make_app(mgr))
    for _ in range(100):
        if all(c.state.connected for c in mgr.cameras):
            break
        await asyncio.sleep(0.05)
    a, b, c = mgr.cameras
    a.state.settings.update(iso="400", shutter="1/100", aperture="F2.8", white_balance="Custom 1")
    b.state.options["aperture"] = ["F2.5", "F8.0"]
    b.state.options["shutter"] = ["1/1000"]
    c.state.options["iso"] = []
    r = await client.post("/api/cameras/s0/copy_settings", json={"to": ["s1", "s2"]})
    res = (await r.json())["results"]
    assert [x["status"] for x in res["s1"]] == ["copied", "skipped", "closest", "skipped"]
    assert b.state.settings["iso"] == "400" and b.state.settings["aperture"] == "F2.5"
    assert b.state.settings["shutter"] == "1/50"  # too far away, so left alone
    assert [x["status"] for x in res["s2"]] == ["skipped", "copied", "copied", "skipped"]
    r = await client.post("/api/cameras/s0/copy_settings", json={"to": ["s0"]})
    assert r.status == 400


async def test_luts(aiohttp_client, tmp_path):
    client = await aiohttp_client(make_app(CameraManager(tmp_path / "config.json")))
    cube = "LUT_3D_SIZE 2\n" + "0 0 0\n" * 8
    assert (await client.put("/api/luts/My look", data=cube)).status == 200
    assert (await (await client.get("/api/luts")).json())["luts"] == ["My look"]
    assert await (await client.get("/api/luts/My look")).text() == cube
    assert (await client.put("/api/luts/bad", data="hello")).status == 400
    assert (await client.put("/api/luts/..%2F..%2Fevil", data=cube)).status in (400, 404)
    assert [p.name for p in tmp_path.rglob("*.cube")] == ["My look.cube"]
    assert (await client.delete("/api/luts/My look")).status == 200
    assert (await (await client.get("/api/luts")).json())["luts"] == []


async def test_desktop_ping_and_show(aiohttp_client, tmp_path):
    """A second start of the desktop app finds this one (ping) and brings its window up."""
    from multicam import API_VERSION, __version__

    mgr = CameraManager(tmp_path / "config.json")
    mgr.load()
    app = make_app(mgr)
    client = await aiohttp_client(app)
    r = await client.get("/api/ping")
    assert (await r.json())["app"] == "multicam-viewer" and (await r.json())["version"] == __version__
    assert (await r.json())["api"] == API_VERSION
    r = await client.post("/api/window/show")
    assert (await r.json()) == {"shown": False}          # no window (yet, or any more)
    shown = []

    async def show():
        shown.append(1)
        return True
    app["desktop"]["show"] = show
    r = await client.post("/api/window/show")
    assert (await r.json()) == {"shown": True} and shown


async def test_snapshot_says_how_old_it_is(aiohttp_client, tmp_path):
    """The prompter's Cameras page shows a still per camera: it has to know a frozen one from a live one."""
    mgr = CameraManager(tmp_path / "config.json")
    mgr.load()
    client = await aiohttp_client(make_app(mgr))
    r = await client.post("/api/cameras", json={"driver": "simulated", "name": "Wide", "enabled": False})
    cam = mgr.get((await r.json())["camera"]["id"])
    await cam.stop()
    cam.frames.clear()
    url = f"/snapshot/{cam.id}.jpg"
    assert (await client.get(url)).status == 404 and cam.frames.age() is None

    async def look():
        r = await client.get(url)
        return r.headers["X-Frame-Live"], int(r.headers["X-Frame-Age-Ms"])

    await cam.frames.put(b"\xff\xd8 picture")
    cam.state.connected = True
    live, age = await look()
    assert live == "1" and age < 1000
    cam.frames._recent[-1] -= 10          # connected, but nothing new for 10 s
    live, age = await look()
    assert live == "0" and 10_000 <= age < 12_000
    await cam.frames.put(b"\xff\xd8 picture")
    cam.state.connected = False           # just dropped off: the last picture is new, and still not live
    live, age = await look()
    assert live == "0" and age < 1000


async def test_a_request_cannot_set_what_only_this_machine_sets(aiohttp_client, tmp_path):
    """The options that name a file or a program here come from config.json or the program, never from a page."""
    there = tmp_path / "elsewhere.json"
    mgr = CameraManager(tmp_path / "config.json")
    mgr.config["cameras"] = [{"id": "box", "name": "Box", "driver": "simulated",
                              "options": {"settings_file": str(tmp_path / "own.json")}}]
    mgr.load()
    client = await aiohttp_client(make_app(mgr))

    r = await client.post("/api/cameras", json={"driver": "simulated", "name": "New", "options": {
        "width": 320, "settings_file": str(there), "bridge": str(there)}})
    new = mgr.get((await r.json())["camera"]["id"])
    assert new.options["width"] == 320 and "settings_file" not in new.options and "bridge" not in new.options

    r = await client.patch(f"/api/cameras/{new.id}", json={"options": {"fps": 10, "settings_file": str(there),
                                                                       "bridge": str(there)}})
    assert r.status == 200 and new.options["fps"] == 10
    assert "settings_file" not in new.options and "bridge" not in new.options

    # What this machine set itself is kept through an edit from a page, and can't be changed by one
    r = await client.patch("/api/cameras/box", json={"options": {"fps": 10, "settings_file": str(there)}})
    assert r.status == 200 and mgr.get("box").options["settings_file"] == str(tmp_path / "own.json")
    r = await client.post("/api/cameras", json={"driver": "simulated", "name": "Odd", "options": "none"})
    assert r.status == 200 and "settings_file" not in mgr.get((await r.json())["camera"]["id"]).options
    await mgr.stop()
    assert not there.exists()


def test_damaged_settings_do_not_stop_the_start(tmp_path):
    """A config.json cut short is put aside and the app starts without it, rather than not at all."""
    cfg = tmp_path / "config.json"
    cfg.write_text('{"layout": "2", "cameras": [{"id": "a", "na', encoding="utf-8")
    mgr = CameraManager(cfg)
    mgr.load()
    assert mgr.cameras == [] and mgr.config["layout"] == "auto"
    kept = list(tmp_path.glob("config.damaged-*.json"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8").startswith('{"layout": "2"')
    assert mgr.config_damaged == str(kept[0]) and not cfg.exists()
    mgr.save()                                   # and the next save is a whole file again
    assert json.loads(cfg.read_text(encoding="utf-8"))["cameras"] == []

    cfg.write_text("[1, 2]", encoding="utf-8")   # readable, but not settings
    other = CameraManager(cfg)
    other.load()
    assert other.cameras == [] and other.config_damaged


def test_a_camera_that_cannot_be_set_up_is_left_out_and_kept(tmp_path):
    """One entry of a kind this version doesn't know (or a damaged one) leaves the others working, and stays in the file."""
    cfg = tmp_path / "config.json"
    odd = {"id": "n", "name": "Newer", "driver": "from_a_newer_version", "options": {"a": 1}}
    cfg.write_text(json.dumps({"cameras": [odd, "not a camera", {"id": "s", "name": "Wide", "driver": "simulated"}]}),
                   encoding="utf-8")
    mgr = CameraManager(cfg)
    mgr.load()
    assert [c.id for c in mgr.cameras] == ["s"] and not mgr.config_damaged
    mgr.save()
    saved = json.loads(cfg.read_text(encoding="utf-8"))["cameras"]
    assert saved[0]["id"] == "s" and odd in saved and "not a camera" in saved
