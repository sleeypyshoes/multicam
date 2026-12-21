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


async def test_who_asked_comes_back_in_the_recording_event_and_the_take(aiohttp_client, tmp_path):
    mgr = await started(tmp_path=tmp_path)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    async with client.ws_connect("/ws") as ws:
        await next_of(ws, "snapshot")
        # Started by the prompter, stopped on multicam's page
        await client.post("/api/record_all", json={"on": True, "source": "piprompter"})
        take = (await next_of(ws, "take"))["take"]
        assert take["started"]["source"] == "piprompter" and take["ended"] is None
        assert (await next_of(ws, "recording"))["source"] == "piprompter"
        await client.post("/api/record_all", json={"on": False})
        assert (await next_of(ws, "take"))["take"]["ended"]["source"] == "all"
        assert (await next_of(ws, "recording"))["source"] == "all"

        rows = (await (await client.get(f"/api/takes/{take['id']}.csv")).text()).splitlines()
        assert rows[1].startswith("start,") and ",piprompter," in rows[1]
        assert rows[-1].startswith("end,") and ",all," in rows[-1]
        saved = await (await client.get(f"/api/takes/{take['id']}.json")).json()
        assert (saved["started"]["source"], saved["ended"]["source"]) == ("piprompter", "all")

        # One camera's own button in multicam, then the button on the camera body: nobody asked multicam
        await client.post("/api/cameras/s0/record", json={"on": True})
        assert (await next_of(ws, "take"))["take"]["started"]["source"] == "camera"
        await mgr.cameras[0].set_recording(False)
        assert (await next_of(ws, "take"))["take"]["ended"]["source"] is None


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


async def test_live_switching_cuts_logs_and_tells_every_viewer(aiohttp_client, tmp_path):
    mgr = await started(3, tmp_path)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    r = await client.post("/api/switch", json={"camera_id": "s1"})
    assert r.status == 400 and "off" in (await r.json())["error"]

    async with client.ws_connect("/ws") as phone, client.ws_connect("/ws") as prompter:
        snap = await next_of(phone, "snapshot")
        assert snap["switcher"]["on"] is False and snap["switcher"]["camera_id"] == "s0"
        await next_of(prompter, "snapshot")
        await client.post("/api/switcher", json={"on": True})
        assert (await next_of(phone, "switcher"))["switcher"]["on"] is True

        await client.post("/api/record_all", json={"on": True})
        take = (await next_of(prompter, "take"))["take"]
        r = await (await client.post("/api/switch", json={"camera_id": "s2"})).json()
        assert r["result"] == "cut" and r["switcher"]["camera_id"] == "s2"
        ev = await next_of(prompter, "switch")
        assert (ev["camera_id"], ev["camera_name"], ev["take_id"], ev["countdown"]) == ("s2", "Cam C", take["id"], False)
        assert (await next_of(phone, "switcher"))["switcher"]["camera_id"] == "s2"   # phones follow

        r = await (await client.post("/api/switch", json={"step": 1, "source": "pad"})).json()
        assert r["switcher"]["camera_name"] == "Cam A"   # past the last camera comes round to the first
        assert (await (await client.post("/api/switch", json={"camera_id": "s0"})).json())["result"] == "already"
        r = await client.post("/api/switch", json={"camera_id": "gone"})
        assert r.status == 400
        await client.post("/api/record_all", json={"on": False})

    saved = mgr.takes.load(take["id"])
    switches = [(e["camera_id"], e["source"]) for e in saved["events"] if e["kind"] == "switch"]
    assert switches == [("s0", "start"), ("s2", "page"), ("s0", "pad")]
    csv_rows = (await (await client.get(f"/api/takes/{take['id']}.csv")).text()).splitlines()
    assert sum(r.startswith("switch,") for r in csv_rows) == 3 and ",Cam C," in csv_rows[3]
    assert '"camera_id": "s0"' in (tmp_path / "config.json").read_text()   # the live camera is kept


async def test_the_countdown_cuts_later_and_asking_again_cancels_it(aiohttp_client):
    mgr = await started(2)
    mgr.switcher.countdown_seconds = 0.3
    client = await aiohttp_client(make_app(mgr))
    await client.post("/api/switcher", json={"on": True, "countdown": True})
    events = []
    mgr.add_listener(events.append)

    r = await (await client.post("/api/switch", json={"camera_id": "s1"})).json()
    assert r["result"] == "counting" and r["switcher"]["camera_id"] == "s0"
    assert r["switcher"]["pending"]["camera_name"] == "Cam B" and 0 < r["switcher"]["pending"]["remaining_ms"] <= 300
    r = await (await client.post("/api/switch", json={"step": 1})).json()
    assert r["result"] == "cancelled" and r["switcher"]["pending"] is None
    await asyncio.sleep(0.45)
    assert mgr.switcher.live().id == "s0" and not any(e["type"] == "switch" for e in events)

    await client.post("/api/switch", json={"camera_id": "s1"})
    await until(lambda: any(e["type"] == "switch" for e in events), "the cut")
    ev = next(e for e in events if e["type"] == "switch")
    assert ev["camera_id"] == "s1" and ev["countdown"] is True and ev["take_id"] is None
    assert mgr.switcher.to_dict()["pending"] is None

    # One cut can skip the countdown; turning switching off drops a countdown in progress
    r = await (await client.post("/api/switch", json={"camera_id": "s0", "countdown": False})).json()
    assert r["result"] == "cut"
    await client.post("/api/switch", json={"camera_id": "s1"})
    await client.post("/api/switcher", json={"on": False})
    assert mgr.switcher.pending is None


def test_captions_only_from_the_page_holding_multicam_in_its_frame():
    from pathlib import Path
    app = (Path(__file__).parents[1] / "multicam" / "web" / "app.js").read_text(encoding="utf-8")
    assert 'if (!fromParent(e, "multicam-captions")) return false;' in app
    assert "if (!IN_FRAME || e.source !== window.parent || e.data?.type !== type) return false;" in app
    assert "return !origin || e.origin === origin;" in app
    assert "location.ancestorOrigins[0]" in app
    assert 'window.addEventListener("message", captionMessage);' in app


async def test_the_countdown_length_is_set_kept_and_checked(aiohttp_client, tmp_path):
    mgr = await started(2, tmp_path)
    client = await aiohttp_client(make_app(mgr))
    assert mgr.switcher.to_dict()["countdown_seconds"] == 5.0
    r = await (await client.post("/api/switcher", json={"on": True, "countdown": True, "countdown_seconds": 3})).json()
    assert r["switcher"]["countdown"] is True and r["switcher"]["countdown_seconds"] == 3.0
    assert '"countdown_seconds": 3.0' in (tmp_path / "config.json").read_text()
    for bad in (0, 0.2, 61, "soon"):
        r = await client.post("/api/switcher", json={"countdown_seconds": bad})
        assert r.status == 400, bad
    assert mgr.switcher.countdown_seconds == 3.0
    r = await (await client.post("/api/switcher", json={"countdown": False})).json()
    assert r["switcher"]["countdown"] is False and r["switcher"]["countdown_seconds"] == 3.0   # remembered for next time


async def test_the_last_few_cuts_are_listed_newest_first(aiohttp_client):
    mgr = await started(3)
    client = await aiohttp_client(make_app(mgr))
    await client.post("/api/switcher", json={"on": True})
    for cam in ("s1", "s2", "s0"):
        await client.post("/api/switch", json={"camera_id": cam})
    recent = (await (await client.get("/api/switcher")).json())["switcher"]["recent"]
    assert [c["camera_id"] for c in recent] == ["s0", "s2", "s1"]
    assert {"at", "ts", "camera_name", "countdown"} <= set(recent[0])
    for _ in range(12):
        await client.post("/api/switch", json={"step": 1})
    assert len(mgr.switcher.to_dict()["recent"]) == 8
