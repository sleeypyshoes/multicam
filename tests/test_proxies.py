"""The small copy of each camera's picture kept with a take (multicam/proxies.py)."""
import asyncio
import os
import time

import pytest

from multicam import proxies
from multicam.server import make_app
from test_freestyle import started, until


@pytest.fixture
async def app(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setattr(proxies, "FLUSH_SECONDS", 0.2)
    mgr = await started(2, tmp_path)
    assert not mgr.pictures.settings["on"]          # off until asked for
    mgr.pictures.change({"on": True})
    client = await aiohttp_client(make_app(mgr))
    await until(lambda: all(c.state.connected and c.frames.latest for c in mgr.cameras), "pictures")
    return mgr, client


async def record(mgr, client, seconds=1.2):
    await client.post("/api/record_all", json={"on": True})
    take = mgr.takes.current["id"]
    await asyncio.sleep(seconds)
    await client.post("/api/record_all", json={"on": False})
    await until(lambda: mgr.takes.current is None, "the take to end")
    await asyncio.to_thread(mgr.pictures._pool.submit(lambda: None).result)   # the last ones are written
    return take


async def test_a_take_keeps_each_cameras_pictures(app):
    mgr, client = app
    before = time.time() * 1000
    take = await record(mgr, client)
    r = await (await client.get(f"/api/takes/{take}/cameras")).json()
    assert r["ok"] and not r["recording"] and [c["id"] for c in r["cameras"]] == ["s0", "s1"]
    cam = r["cameras"][0]
    assert cam["name"] == "Cam A" and cam["frames"] >= 5 and cam["bytes"] > 1000
    assert before <= cam["first_ts"] < cam["last_ts"] <= time.time() * 1000

    url = f"/api/takes/{take}/cameras/s0/proxy"
    times = (await (await client.get(url)).json())["times"]
    assert len(times) == cam["frames"] and times == sorted(times)
    # the picture on screen at a time: the last one from before it; outside the take, the nearest end
    for ts, n in ((times[3], 3), (times[3] + 1, 3 if times[4] > times[3] + 1 else 4), (0, 0), (times[-1] + 9e6, len(times) - 1)):
        r = await client.get(url + f"/frame?ts={ts}")
        body = await r.read()
        assert r.status == 200 and r.headers["X-Frame-N"] == str(n) and r.headers["X-Frame-Ts"] == str(times[n])
        assert body[:2] == b"\xff\xd8" and body[-2:] == b"\xff\xd9"
    assert (await client.get(url + "/frame?n=2")).headers["X-Frame-Ts"] == str(times[2])


async def test_what_isnt_there_or_makes_no_sense(app):
    mgr, client = app
    take = await record(mgr, client, 0.5)
    for path, status in ((f"{take}/cameras/nope/proxy", 404), ("20200101-000000/cameras", 404),
                         (f"{take}/cameras/s0/proxy/frame", 400), (f"{take}/cameras/s0/proxy/frame?ts=x", 400),
                         (f"{take}/cameras/s0/proxy/frame?n=999999", 404), (f"{take}/cameras/s0/proxy/frame?n=-1", 404)):
        assert (await client.get(f"/api/takes/{path}")).status == status, path


async def test_pictures_can_be_read_while_recording(app):
    mgr, client = app
    await client.post("/api/record_all", json={"on": True})
    take = mgr.takes.current["id"]
    first = 0
    for _ in range(2):
        for _ in range(80):
            await asyncio.sleep(0.05)
            r = await (await client.get(f"/api/takes/{take}/cameras")).json()
            if len(r["cameras"]) == 2 and r["cameras"][0]["frames"] > first:
                break
        assert r["recording"] and r["cameras"][0]["frames"] > first
        first = r["cameras"][0]["frames"]
    await client.post("/api/record_all", json={"on": False})


async def test_off_by_default_and_remembered(tmp_path):
    from multicam.manager import CameraManager
    mgr = CameraManager(tmp_path / "config.json")
    mgr.pictures.start("20261221-100000")
    assert mgr.pictures.current is None and not mgr.pictures.folder.exists()
    mgr.pictures.change({"on": True})
    again = CameraManager(tmp_path / "config.json")
    again.load()
    assert again.pictures.settings["on"]


async def test_the_setting(app):
    mgr, client = app
    r = await (await client.get("/api/take_pictures")).json()
    assert r["on"] and r["keep_days"] == 7 and r["min_free_gb"] == 3
    assert (await client.post("/api/take_pictures", json={"keep_days": -1})).status == 400
    r = await (await client.post("/api/take_pictures", json={"on": False, "keep_days": 30})).json()
    assert not r["on"] and r["keep_days"] == 30
    assert mgr.config["take_pictures"]["keep_days"] == 30
    take = await record(mgr, client, 0.4)
    assert (await (await client.get(f"/api/takes/{take}/cameras")).json())["cameras"] == []


def folder(pics, name, days_old):
    p = pics.folder / name
    p.mkdir(parents=True)
    f = p / "s0.mjpg"
    f.write_bytes(b"x")
    os.utime(f, (time.time() - days_old * 86400,) * 2)
    return p


async def test_old_ones_go_and_the_disk_never_fills(tmp_path, monkeypatch):
    mgr = await started(1, tmp_path)
    pics = mgr.pictures
    old, a, b, now = (folder(pics, n, d) for n, d in (("20261201-100000", 9), ("20261218-100000", 3),
                                                       ("20261219-100000", 2), ("20261221-100000", 0)))
    mine = pics.folder / "my holiday"
    mine.mkdir()
    pics.current = now.name
    pics.tidy()
    assert not old.exists() and a.exists() and b.exists()
    # short of space: the oldest first, and only as many as it takes
    monkeypatch.setattr(pics, "_free", lambda: 5e9 if not a.exists() else 1e9)
    pics.tidy()
    assert not a.exists() and b.exists() and not pics.full
    # still short with every old one gone: the take going on is kept, but no more is saved
    monkeypatch.setattr(pics, "_free", lambda: 1e9)
    pics.tidy()
    assert not b.exists() and now.exists() and mine.exists() and pics.full
    # keep_days 0: age doesn't matter
    monkeypatch.setattr(pics, "_free", lambda: 9e9)
    ancient = folder(pics, "20250101-100000", 300)
    pics.change({"keep_days": 0})
    pics.tidy()
    assert ancient.exists() and not pics.full
