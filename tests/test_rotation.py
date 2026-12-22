"""Turned pictures: kept, the same for every viewer, and never sent to the camera."""
import json

import pytest

from multicam.manager import CameraManager
from multicam.server import make_app

from test_freestyle import next_of, started, until


async def test_rotation_reaches_every_viewer_and_is_kept(aiohttp_client, tmp_path):
    mgr = await started(2, tmp_path)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    before = [dict(c.state.settings) for c in mgr.cameras]
    mgr.set_held(True)   # viewing only, so hold doesn't stop it
    async with client.ws_connect("/ws") as one, client.ws_connect("/ws") as two:
        for ws in (one, two):
            assert [c["rotation"] for c in (await next_of(ws, "snapshot"))["cameras"]] == [0, 0]
        r = await client.post("/api/cameras/s1/rotation", json={"rotation": 270})
        assert (await r.json()) == {"ok": True, "rotation": {"s0": 0, "s1": 270}}
        for ws in (one, two):
            while (msg := await next_of(ws, "camera"))["camera"]["id"] != "s1" or not msg["camera"]["rotation"]:
                pass
            assert msg["camera"]["rotation"] == 270
    assert (await (await client.post("/api/rotation", json={"rotation": 90})).json())["rotation"] == {"s0": 90, "s1": 90}
    assert [dict(c.state.settings) for c in mgr.cameras] == before

    path = next(tmp_path.rglob("config.json"))
    again = CameraManager(path)
    again.load()
    assert [c.rotation for c in again.cameras] == [90, 90]


@pytest.mark.parametrize("bad", [45, 360, -90, "90", True, None, 90.0])
async def test_other_angles_are_refused(aiohttp_client, bad):
    mgr = await started(1)
    client = await aiohttp_client(make_app(mgr))
    for url in ("/api/cameras/s0/rotation", "/api/rotation"):
        assert (await client.post(url, json={"rotation": bad})).status == 400
    assert mgr.cameras[0].rotation == 0


def test_a_damaged_angle_in_the_settings_file_is_left_upright(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"cameras": [{"id": "a", "driver": "simulated", "rotation": 33},
                                            {"id": "b", "driver": "simulated", "rotation": [90]}, {"id": "c", "driver": "simulated"}]}))
    mgr = CameraManager(path)
    mgr.load()
    assert [c.rotation for c in mgr.cameras] == [0, 0, 0]
