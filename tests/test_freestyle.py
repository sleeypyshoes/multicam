"""Working with the PiPrompter: recording events, marks, the live switcher and its log (see
docs/prompter.md)."""
import asyncio

from multicam.manager import CameraManager
from multicam.server import make_app


async def started(n=2, tmp_path=None):
    mgr = CameraManager(tmp_path / "config.json" if tmp_path else None)
    mgr.config["cameras"] = [{"id": f"s{i}", "name": f"Cam {'ABCD'[i]}", "driver": "simulated",
                              "options": {"width": 160, "height": 90, "index": i}} for i in range(n)]
    mgr.load()
    return mgr


async def until(check, what="it"):
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.025)
    raise AssertionError(f"timed out waiting for {what}")


async def next_of(ws, kind):
    while True:
        msg = await asyncio.wait_for(ws.receive_json(), 5)
        if msg.get("type") == kind:
            return msg


async def test_record_all_sends_a_recording_event(aiohttp_client):
    mgr = await started()
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    async with client.ws_connect("/ws") as ws:
        await next_of(ws, "snapshot")
        await client.post("/api/record_all", json={"on": True})
        ev = await next_of(ws, "recording")
        assert ev["state"] == "started" and ev["source"] == "all"
        assert [c["id"] for c in ev["cameras"]] == ["s0", "s1"]
        assert all(c["ok"] and c["confirmed_at"] >= ev["at"] for c in ev["cameras"])
        assert "T" in ev["at"] and ev["at"][-6] in "+-" and isinstance(ev["ts"], int)

        await client.post("/api/record_all", json={"on": False})
        ev = await next_of(ws, "recording")
        assert ev["state"] == "stopped"


async def test_one_cameras_rec_button_sends_one_too(aiohttp_client):
    mgr = await started()
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    async with client.ws_connect("/ws") as ws:
        await next_of(ws, "snapshot")
        await client.post("/api/cameras/s1/record", json={"on": True})
        ev = await next_of(ws, "recording")
        assert ev["source"] == "camera" and ev["state"] == "started"
        assert [c["name"] for c in ev["cameras"]] == ["Cam B"]


async def test_a_camera_that_fails_is_in_the_event_with_its_error():
    mgr = await started(1)
    events = []
    mgr.add_listener(events.append)   # no start(): the camera never connects
    try:
        await mgr.record_one(mgr.cameras[0], True)
    except Exception:
        pass
    ev = [e for e in events if e["type"] == "recording"][-1]
    assert ev["cameras"][0]["ok"] is False and ev["cameras"][0]["confirmed_at"] is None
    assert "not connected" in ev["cameras"][0]["error"]


async def test_a_mark_sent_on_ws_comes_back_to_every_viewer_and_is_logged(aiohttp_client, tmp_path):
    mgr = await started(tmp_path=tmp_path)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    async with client.ws_connect("/ws") as phone, client.ws_connect("/ws") as prompter:
        await next_of(phone, "snapshot")
        await next_of(prompter, "snapshot")
        await client.post("/api/record_all", json={"on": True})
        take = (await next_of(prompter, "take"))["take"]
        assert take["recording"] and take["id"]

        await phone.send_json({"type": "freestyle_mark"})
        ev = await next_of(prompter, "freestyle_mark")
        assert ev["take_id"] == take["id"] and ev["framed"] is False and ev["source"] == "page"
        assert (await next_of(phone, "freestyle_mark"))["ts"] == ev["ts"]

        # Pressed in multicam's page inside the prompter: the prompter heard by postMessage already
        await phone.send_json({"type": "freestyle_mark", "framed": True})
        assert (await next_of(prompter, "freestyle_mark"))["framed"] is True
        r = await client.post("/api/mark", json={"source": "remote"})
        assert (await r.json())["mark"]["source"] == "remote"

        await phone.send_str("not json")        # ignored, the connection stays up
        await phone.send_json({"type": "something else"})
        await client.post("/api/record_all", json={"on": False})
        assert (await next_of(prompter, "take"))["take"]["recording"] is False

    takes = (await (await client.get("/api/takes")).json())["takes"]
    assert takes[0]["id"] == take["id"] and takes[0]["marks"] == 3 and takes[0]["ended"]
    saved = await (await client.get(f"/api/takes/{take['id']}.json")).json()
    assert [e["kind"] for e in saved["events"]] == ["mark"] * 3
    r = await client.get(f"/api/takes/{take['id']}.csv")
    assert "attachment" in r.headers["Content-Disposition"]
    rows = (await r.text()).splitlines()
    assert rows[0].startswith("kind,at,seconds_in") and rows[1].startswith("start,") and rows[-1].startswith("end,")
    assert (await client.get("/api/takes/nope.json")).status == 404
    assert (await client.get("/api/takes/..%2Fconfig.json")).status == 404


async def test_a_mark_with_nothing_recording_is_sent_but_not_logged():
    mgr = await started(1)
    events = []
    mgr.add_listener(events.append)
    msg = mgr.mark()
    assert msg["take_id"] is None and events[-1] is msg
