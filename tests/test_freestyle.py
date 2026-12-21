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
