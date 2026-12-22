"""Guides: the same on every screen, kept, and never sent to the camera."""
import json

import pytest

from multicam import guides
from multicam.manager import CameraManager
from multicam.server import make_app

from test_freestyle import next_of, started, until

MINE = {"on": True, "thirds": True, "frames": ["9:16", "5:4"], "own": ["5:4"], "shade": 65,
        "lines": [{"dir": "h", "at": 22.5}, {"dir": "v", "at": 75}], "colour": "Yellow", "width": "Medium"}


async def test_guides_reach_every_viewer_and_are_kept(aiohttp_client, tmp_path):
    mgr = await started(2, tmp_path)
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected for c in mgr.cameras), "cameras")
    before = [dict(c.state.settings) for c in mgr.cameras]
    mgr.set_held(True)   # viewing only, so hold doesn't stop it
    full = guides.checked(MINE)
    async with client.ws_connect("/ws") as one, client.ws_connect("/ws") as two:
        for ws in (one, two):
            assert [c["guides"] for c in (await next_of(ws, "snapshot"))["cameras"]] == [None, None]
        r = await client.post("/api/cameras/s1/guides", json={"guides": MINE})
        assert (await r.json()) == {"ok": True, "guides": full}
        for ws in (one, two):
            while (msg := await next_of(ws, "camera"))["camera"]["id"] != "s1" or not msg["camera"]["guides"]:
                pass
            assert msg["camera"]["guides"] == full
    assert mgr.cameras[0].guides is None
    assert (await client.post("/api/guides", json={"guides": MINE})).status == 200
    assert [c.guides for c in mgr.cameras] == [full, full]
    assert mgr.cameras[0].guides is not mgr.cameras[1].guides
    assert [dict(c.state.settings) for c in mgr.cameras] == before

    path = next(tmp_path.rglob("config.json"))
    again = CameraManager(path)
    again.load()
    assert [c.guides for c in again.cameras] == [full, full]


@pytest.mark.parametrize("bad", [
    None, [], {"on": 1}, {"thirds": "yes"}, {"frames": "9:16"}, {"frames": ["9x16"]}, {"frames": ["0:1"]}, {"frames": ["1:0"]},
    {"frames": ["100:1"]}, {"frames": [5]}, {"own": ["<b>:1"]}, {"frames": ["1:1"] * 13}, {"shade": 101}, {"shade": True},
    {"shade": "50"}, {"lines": [{"dir": "x", "at": 5}]}, {"lines": [{"dir": "h"}]}, {"lines": [{"dir": "h", "at": -1}]},
    {"lines": [5]}, {"colour": "Pink"}, {"colour": ["White"]}, {"width": 3}])
async def test_anything_else_is_refused(aiohttp_client, bad):
    mgr = await started(1)
    client = await aiohttp_client(make_app(mgr))
    for url in ("/api/cameras/s0/guides", "/api/guides"):
        assert (await client.post(url, json={"guides": bad})).status == 400
    assert mgr.cameras[0].guides is None


def test_not_a_number_is_refused():
    with pytest.raises(ValueError):
        guides.checked({"shade": float("nan")})


def test_damaged_guides_in_the_settings_file_are_left_out(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"cameras": [{"id": "a", "driver": "simulated", "guides": {"shade": "dark"}},
                                            {"id": "b", "driver": "simulated", "guides": MINE}, {"id": "c", "driver": "simulated"}]}))
    mgr = CameraManager(path)
    mgr.load()
    assert [bool(c.guides) for c in mgr.cameras] == [False, True, False]
