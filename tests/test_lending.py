"""A camera of one machine in the Cameras of another: lending.py, cameras/borrowed.py and borrowed_clips.py, with two Multicams."""
import asyncio
import json
import os
import time

import aiohttp
import pytest
from aiohttp import web

from fake_studio import FakeStudio
from multicam import borrowed_clips, lending, suite
from multicam.cameras.base import CameraError
from multicam.carry import on_own_cable
from multicam.manager import CameraManager
from multicam.server import make_app


async def until(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.03)


async def serve(manager):
    runner = web.AppRunner(make_app(manager), shutdown_timeout=0.2)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


@pytest.fixture
async def two(tmp_path, monkeypatch):
    """The desktop, which borrows, and the iPad, whose camera A films into a folder there."""
    shared, films = tmp_path / "shared", tmp_path / "films"
    films.mkdir()
    monkeypatch.setenv("GORILLAGEAR_STUDIO_DIR", str(shared))
    monkeypatch.setenv("MULTICAM_WEBCAM_CLIPS", str(tmp_path / "here"))
    monkeypatch.setattr(lending, "SETTLED", 0.0)
    monkeypatch.setattr(borrowed_clips, "LATE", 1.0)
    for name in ("pad", "desk"):
        (tmp_path / name).mkdir()
    pad, desk = CameraManager(tmp_path / "pad/config.json"), CameraManager(tmp_path / "desk/config.json")
    a = pad._create({"id": "a", "name": "Front", "driver": "simulated", "options": {"address": "secret-address"}})
    b = pad._create({"id": "b", "name": "A7 IV", "driver": "simulated", "enabled": False})
    monkeypatch.setattr(lending, "films_of", lambda cam: films if cam is a else None)
    pad.start()
    desk.start()
    runners = [await serve(pad), await serve(desk)]
    studio = FakeStudio(shared)
    await studio.start()
    studio.to["iPad"] = runners[0][1]

    class Two:
        pass
    t = Two()
    t.pad, t.desk, t.a, t.b, t.films, t.here, t.shared, t.studio, t.tmp = pad, desk, a, b, films, tmp_path / "here", shared, studio, tmp_path
    t.url = f"http://127.0.0.1:{runners[1][1]}"
    t.pad_url = f"http://127.0.0.1:{runners[0][1]}"
    yield t
    await desk.stop()
    await pad.stop()
    studio.close()
    for runner, _ in runners:
        await runner.cleanup()


def borrow(camera="a", name="iPad front"):
    return {"driver": "borrowed", "name": name, "options": {"machine": "iPad", "machine_name": "iPad", "camera": camera}}


async def allowed(t, camera="a"):
    cam = await t.desk.add(borrow(camera))
    await until(lambda: t.pad.lending.asks)
    t.pad.lending.answer("signed-desktop", True)
    await until(lambda: cam.state.connected and cam.frames.latest)
    return cam


async def test_nothing_is_seen_before_somebody_allows_it(two):
    """The question is on the device that has the camera, once. Until then there is no picture."""
    cam = await two.desk.add(borrow())
    await until(lambda: cam.state.note == "Press Allow on the iPad")
    assert two.pad.lending.to_dict()["asks"] == [{"id": "signed-desktop", "name": "Desktop"}]
    assert not cam.state.connected and cam.frames.latest is None and not two.pad.lending.to_dict()["using"]
    async with aiohttp.ClientSession() as s:
        for path in ("cam/a/api/state", "cam/a/ws", "cam/a/stream/a", "cam/a/clips"):
            async with s.get(f"{two.pad_url}/lend/{path}", headers={"X-Studio-Who": "signed-desktop"}) as r:
                assert r.status == 403, path
    two.pad.lending.answer("signed-desktop", True)
    await until(lambda: cam.state.connected and cam.frames.latest)
    using = two.pad.lending.to_dict()["using"]
    assert [(u["name"], u["camera"], u["recording"]) for u in using] == [("Desktop", "a", False)]
    # the next camera doesn't ask again
    other = await two.desk.add(borrow("b", "iPad A7"))
    await until(lambda: other.state.connected)
    assert not two.pad.lending.asks


async def test_not_now_stays_no(two):
    """After Not now it isn't asked again by itself, and the one who wanted it is told how to ask."""
    cam = await two.desk.add(borrow())
    await until(lambda: two.pad.lending.asks)
    two.pad.lending.answer("signed-desktop", False)
    await until(lambda: cam.state.error)
    assert cam.state.error == "Somebody pressed Not now on the iPad. Turn this camera off and on to ask again"
    await asyncio.sleep(0.8)
    assert not two.pad.lending.asks and not two.pad.lending.may("signed-desktop")


async def test_settings_and_rec_go_there(two):
    """A setting and REC are the camera's own, and a refusal comes back in its words."""
    cam = await allowed(two)
    key, options = next((k, v) for k, v in cam.state.options.items() if k == "iso")
    want = next(o for o in options if o != cam.state.settings[key])
    await cam.change_setting(key, want)
    assert two.a.state.settings[key] == want
    events = []
    two.pad.add_listener(events.append)
    await two.desk.record_one(cam, True)
    await until(lambda: two.a.state.recording and cam.state.recording and two.pad.lending.to_dict()["using"][0]["recording"])
    assert two.pad.lending.to_dict()["using"][0]["since"]
    await two.desk.record_one(cam, False)
    await until(lambda: not two.a.state.recording and not cam.state.recording)
    assert not [e for e in events if e["type"] == "recording"], "the prompter there would stop what it is doing"
    two.a.held = True
    with pytest.raises(CameraError, match="on hold"):
        await cam.change_setting(key, options[0])


async def test_only_that_camera_and_nothing_of_how_it_is_set_up(two):
    """The other machine gets the camera's state, never its address or what else goes on there."""
    cam = await allowed(two)
    async with aiohttp.ClientSession(headers={"X-Studio-Who": "signed-desktop"}) as s:
        async with s.get(f"{two.pad_url}/lend/cam/a/api/state") as r:
            text = await r.text()
        assert "secret-address" not in text and "A7 IV" not in text
        async with s.get(f"{two.pad_url}/lend/cam/nothing/api/state") as r:
            assert r.status == 400
        async with s.get(f"{two.pad_url}/lend/cam/a/api/state", headers={"X-Forwarded-For": "192.168.1.9"}) as r:
            assert r.status == 403
    assert "host" not in cam.to_dict()["options"]


async def test_turned_on_for_it_and_off_again(two, monkeypatch):
    """A camera that was off is turned on for the other machine, and off once it is done. One that a person turned on stays."""
    monkeypatch.setattr(lending, "LET_GO", 0.2)
    monkeypatch.setattr(lending, "LOOK", 0.05)
    await allowed(two)
    cam = await two.desk.add(borrow("b", "iPad A7"))
    await until(lambda: cam.state.connected and two.b.enabled)
    await two.desk.remove(cam.id)
    await asyncio.sleep(2.5)
    assert not two.b.enabled and two.a.enabled


async def test_taken_off_the_list_it_ends_at_once(two):
    """Settings on the device that lends: what was allowed can be taken back, and the picture stops."""
    cam = await allowed(two)
    async with aiohttp.ClientSession() as s:
        async with s.post(f"{two.pad_url}/api/lending", json={"do": "forget", "id": "signed-desktop"}) as r:
            assert (await r.json())["allowed"] == []
    await until(lambda: "hasn't allowed this" in (cam.state.error or ""))
    assert not cam.state.connected and not two.pad.lending.using


async def test_what_can_be_added(two):
    """The list for Add a camera: what is there, what is in the list already, and not a camera that is itself borrowed."""
    await allowed(two)
    two.pad._create({"id": "z", "name": "Of a third", "driver": "borrowed", "enabled": False})
    async with aiohttp.ClientSession() as s:
        async with s.get(f"{two.url}/api/borrow") as r:
            assert (await r.json())["machines"] == [{"id": "iPad", "name": "iPad", "kind": "iphone"}]
        async with s.get(f"{two.url}/api/borrow/iPad?name=iPad") as r:
            cameras = (await r.json())["cameras"]
        assert [(c["id"], c["films"], c["added"]) for c in cameras] == [("a", True, "iPad front"), ("b", False, "")]
        async with s.get(f"{two.url}/api/borrow/Laptop?name=Laptop") as r:
            assert "isn't answering. Open Studio on it" in (await r.json())["error"]
        async with s.post(f"{two.url}/api/cameras", json=borrow()) as r:
            assert (await r.json())["error"] == "It is in your list already, as iPad front"
        async with s.get(f"{two.url}/api/drivers") as r:
            assert "borrowed" not in [d["id"] for d in (await r.json())["drivers"]]


async def test_it_comes_back_by_itself(two):
    """The other device was away for a moment: no new question, and the picture is there again."""
    cam = await allowed(two)
    port, two.studio.to["iPad"] = two.studio.to["iPad"], 0
    for line in list(two.pad.lending.lines["signed-desktop"]):
        line.close()
    await until(lambda: cam.state.error == "iPad isn't answering. Open Studio on it to use its cameras")
    two.studio.to["iPad"] = port
    await until(lambda: cam.state.connected, 15)


async def test_the_machine_has_another_name_now(two):
    """Somebody renamed it on Studio's Home: the camera goes on, and says the new name."""
    cam = await allowed(two)
    two.studio.called["iPad"] = "Kitchen%20tablet"
    await two.desk.set_enabled(cam.id, False)
    await two.desk.set_enabled(cam.id, True)
    await until(lambda: cam.state.connected)
    assert cam.options["machine_name"] == "Kitchen tablet" and cam.lost == "Lost the connection to Kitchen tablet"


def test_it_stays_when_a_set_up_moves():
    """"Use them here" and Copy my setup leave a borrowed camera where it is: it is reached through this machine's own Studio."""
    assert on_own_cable("borrowed", {})


# ----- the clips

def film(two, name, data, ago=0.0):
    path = two.films / name
    path.write_bytes(data)
    at = time.time() - ago
    os.utime(path, (at, at))
    return path


async def test_a_clip_comes_over_by_itself(two):
    """Filmed there, here in the camera's folder with its own time, noted for the PiPrompter, and still there. Older films stay private."""
    film(two, "private.mov", b"mine", ago=600)
    cam = await allowed(two)
    await two.desk.record_one(cam, True)
    await until(lambda: cam.state.recording)
    await asyncio.sleep(0.1)
    data = os.urandom(700_000)
    made = film(two, "iPad-1.mov", data)
    await two.desk.record_one(cam, False)
    here = two.here / "iPad front" / "iPad-1.mov"
    await until(here.exists)
    assert here.read_bytes() == data and made.exists()
    assert abs(here.stat().st_mtime - made.stat().st_mtime) < 0.5
    assert json.loads((two.shared / "webcams.json").read_text())["cameras"][str(here.parent)] == {"id": cam.id, "name": "iPad front", "folder": str(here.parent)}
    assert sorted(p.name for p in here.parent.iterdir()) == ["iPad-1.mov"]
    # The PiPrompter takes it from the folder once it is filed. It doesn't come a second time
    here.unlink()
    two.desk.clips.look(cam.id)
    await asyncio.sleep(2.5)
    assert not here.exists()
    kept = json.loads((two.tmp / "desk/borrowed-clips.json").read_text())["cameras"][cam.id]
    assert len(kept["got"]) == 1


@pytest.mark.parametrize("answer_first", [True, False])
async def test_a_film_is_looked_for_whichever_says_first_that_it_ended(two, monkeypatch, answer_first):
    """The answer to Stop can come before the camera itself says that it has stopped, or after it (30 Dec 2026: then a clip stayed there)."""
    cam = await allowed(two)
    looked = []
    monkeypatch.setattr(two.desk.clips, "look", lambda cam_id, late=0: looked.append(cam_id))
    said = {"connected": True, "recording": True, "recording_unsure": None, "recording_known": True}
    cam._mirror({"id": "a", "state": said})
    cam.rolling.told(True)
    assert cam.state.recording and not looked

    async def answered(path, data):
        return {"ok": True}
    monkeypatch.setattr(cam, "_post", answered)
    stopped = {"id": "a", "state": {**said, "recording": False}}
    if not answer_first:
        cam._mirror(stopped)
    await cam.set_recording(False)
    cam._mirror(stopped)
    assert not cam.state.recording and looked == [cam.id]


async def test_the_clock_of_the_other_device_is_allowed_for(two, monkeypatch):
    """A clip gets its time by this machine's clock, by which its recordings are known."""
    cam = await allowed(two)
    about = {"machine": "iPad", "machine_name": "iPad", "camera": "a", "name": "iPad front", "got": [], "due": False}
    two.desk.clips.cameras[cam.id] = about
    data, ended = b"x" * 1000, time.time()
    made = film(two, "late.mov", data)
    two.pad.lending._note("a", ended - 5, ended)
    real = borrowed_clips.ask

    async def an_hour_ahead(session, method, url, name, body=None, wait=45):
        status, said, heads = await real(session, method, url, name, body, wait)
        if url.endswith("/clips"):
            said["now"] += 3600_000
            for c in said["clips"]:
                c["written"] += 3600_000
        return status, said, heads
    monkeypatch.setattr(borrowed_clips, "ask", an_hour_ahead)
    await two.desk.clips.bring(cam.id)
    here = two.here / "iPad front" / "late.mov"
    assert abs(here.stat().st_mtime - made.stat().st_mtime) < 1


async def test_half_a_clip_goes_on_and_a_wrong_one_is_fetched_again(two):
    """The Wi-Fi went: the rest comes later. What doesn't match the original never counts as here."""
    cam = await allowed(two)
    data = os.urandom(400_000)
    two.pad.lending._note("a", time.time() - 5, time.time())
    film(two, "long.mov", data)
    folder = two.here / "iPad front"
    folder.mkdir(parents=True, exist_ok=True)
    clips = two.desk.clips
    (folder / "long.mov.part").write_bytes(data[:150_000])
    await clips.bring(cam.id)
    assert (folder / "long.mov").read_bytes() == data
    film(two, "bad.mov", data[:90_000])
    (folder / "bad.mov.part").write_bytes(b"0" * 50_000)
    with pytest.raises(CameraError, match="didn't arrive as it was filmed"):
        await clips.bring(cam.id)
    assert not (folder / "bad.mov").exists() and not (folder / "bad.mov.part").exists()
    await clips.bring(cam.id)
    assert (folder / "bad.mov").read_bytes() == data[:90_000]


async def test_nothing_is_copied_while_a_camera_records(two):
    """The Wi-Fi is for the pictures then."""
    cam = await allowed(two)
    two.pad.lending._note("a", time.time() - 5, time.time())
    film(two, "later.mov", b"1" * 1000)
    await two.desk.record_one(cam, True)
    with pytest.raises(borrowed_clips.Waits):
        await two.desk.clips.bring(cam.id)
    await two.desk.record_one(cam, False)


async def test_the_list_of_clips_coming_in(two):
    """What is on its way is noted for the PiPrompter's list, and gone from it once it is here."""
    cam = await allowed(two)
    row = {"camera_id": cam.id, "camera": "iPad front", "machine": "iPad", "name": "a.mov", "size": 10, "got": 4, "speed": 2, "state": "coming", "mark": "m"}
    two.desk.clips.rows = [row]
    two.desk.clips._show(True)
    said = json.loads((suite.shared_folder() / "clips-coming.json").read_text())
    assert said["clips"] == [{"camera": "iPad front", "machine": "iPad", "name": "a.mov", "size": 10, "got": 4, "speed": 2, "state": "coming", "why": None}]
    two.desk.clips.rows = []
    two.desk.clips._show(True)
    assert json.loads((suite.shared_folder() / "clips-coming.json").read_text())["clips"] == []


async def test_a_clip_by_another_name_is_refused(two):
    """Only what was filmed while it was lent can be fetched."""
    film(two, "private.mov", b"mine", ago=600)
    (two.tmp / "outside.mov").write_bytes(b"no")
    await allowed(two)
    async with aiohttp.ClientSession(headers={"X-Studio-Who": "signed-desktop"}) as s:
        for name in ("private.mov", "..%2Foutside.mov", "%2Fetc%2Fpasswd"):
            async with s.get(f"{two.pad_url}/lend/cam/a/clip/{name}") as r:
                assert r.status in (400, 404), name
