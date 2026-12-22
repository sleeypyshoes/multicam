"""Phones and tablets on the Wi-Fi: the PIN gate, the lighter picture, the QR code (v0.8)."""
import asyncio
import re

import pytest
from aiohttp import web

from multicam import lan as lanmod
from multicam.cameras.preview import jpeg_size
from multicam.lan import COOKIE, LanAccess
from multicam.manager import CameraManager
from multicam.qr import QrCode, qr_svg
from multicam.server import make_app


def setup(tmp_path, enabled=True, everywhere=False):
    manager = CameraManager(tmp_path / "config.json")
    manager.config["cameras"] = [{"id": "s1", "name": "Sim", "driver": "simulated",
                                  "options": {"width": 960, "height": 540}}]
    manager.load()
    manager.config["lan_access"] = enabled
    lan = LanAccess(manager.config, manager.save, listening_everywhere=everywhere)
    return manager, lan


@pytest.fixture
def as_phone(monkeypatch):
    """Requests in the test client come from 127.0.0.1: pretend they come from a phone instead."""
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)
    import multicam.server as srv
    monkeypatch.setattr(srv, "is_loopback", lambda remote: False)


async def test_phone_needs_the_pin(aiohttp_client, tmp_path, as_phone):
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    r = await client.get("/", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/login"
    # The prompter's frame says how big things are: kept past the PIN, and nothing else is
    for query, there in (("view=remote", "/login?view=remote"), ("view=//evil.test", "/login"), ("next=/x", "/login")):
        r = await client.get(f"/?{query}", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == there
    r = await client.get("/api/state")
    assert r.status == 401 and (await r.json())["pin"]
    assert (await client.get("/stream/s1")).status == 401
    assert (await client.get("/ws")).status == 401
    # What the PIN page and "Add to Home screen" need is open
    assert (await client.get("/login")).status == 200
    assert (await client.get("/manifest.webmanifest")).status == 200
    assert (await client.get("/static/icon-192.png")).status == 200
    # A wrong PIN, then the right one
    r = await client.post("/api/login", json={"pin": "nope"})
    assert r.status == 403
    r = await client.post("/api/login", json={"pin": lan.pin})
    assert r.status == 200 and COOKIE in r.cookies
    assert (await client.get("/api/state")).status == 200
    assert (await client.get("/")).status == 200
    # The PIN and the phone settings are for the computer's own screen only
    assert (await client.get("/api/lan")).status == 403
    assert (await client.post("/api/lan", json={"enabled": False})).status == 403
    # A new PIN signs phones out
    lan.new_pin()
    assert (await client.get("/api/state")).status == 401


async def test_static_files_are_behind_the_pin_too(aiohttp_client, tmp_path, as_phone):
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    r = await client.get("/static/app.js", allow_redirects=False)
    assert r.status == 302


async def test_versions_need_no_pin(aiohttp_client, tmp_path, as_phone):
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/version")).status == 200
    assert (await client.get("/api/state")).status == 401


async def test_too_many_wrong_pins(aiohttp_client, tmp_path, as_phone):
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    for _ in range(lanmod.MAX_TRIES):
        assert (await client.post("/api/login", json={"pin": "0000x"})).status == 403
    r = await client.post("/api/login", json={"pin": lan.pin})       # even the right one waits now
    assert r.status == 403 and "Too many" in (await r.json())["error"]


async def test_off_means_no_phones(aiohttp_client, tmp_path, as_phone):
    manager, lan = setup(tmp_path, enabled=False)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/state")).status == 401
    r = await client.post("/api/login", json={"pin": lan.pin})
    assert r.status == 403 and "turned off" in (await r.json())["error"]


async def test_started_on_the_whole_network_on_purpose(aiohttp_client, tmp_path, as_phone):
    """--host 0.0.0.0 (as before v0.8) still works without a PIN while phone access is off."""
    manager, lan = setup(tmp_path, enabled=False, everywhere=True)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/state")).status == 200


async def test_this_computer_needs_no_pin(aiohttp_client, tmp_path, monkeypatch):
    manager, lan = setup(tmp_path, enabled=False)
    monkeypatch.setattr(lanmod, "lan_addresses", lambda: ["10.9.8.7"])
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/state")).status == 200
    r = await client.post("/api/lan", json={"enabled": True})
    data = await r.json()
    assert data["enabled"] and re.fullmatch(r"\d{4}", data["pin"]) and data["urls"] == ["http://10.9.8.7:8080/"]
    assert '"lan_access": true' in (tmp_path / "config.json").read_text()
    r = await client.get("/api/lan/qr.svg", params={"url": "http://10.9.8.7:8080/"})
    assert r.status == 200 and (await r.text()).startswith("<svg")
    assert (await client.get("/api/lan/qr.svg", params={"url": "javascript:alert(1)"})).status == 400


async def test_listens_on_the_network_only_while_on(tmp_path, monkeypatch, unused_tcp_port):
    manager, lan = setup(tmp_path, enabled=False)
    monkeypatch.setattr(lanmod, "lan_addresses", lambda: ["127.0.0.2"])   # stands in for the Wi-Fi address
    app = make_app(manager, lan=lan)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    lan.runner, lan.port = runner, unused_tcp_port
    try:
        await lan.apply()
        assert lan.state()["listening"] == []
        await lan.set_enabled(True)
        assert lan.state()["listening"] == ["127.0.0.2"]
        reader, writer = await asyncio.open_connection("127.0.0.2", unused_tcp_port)
        writer.close()
        await lan.set_enabled(False)
        assert lan.state()["listening"] == []
        with pytest.raises(OSError):
            await asyncio.wait_for(asyncio.open_connection("127.0.0.2", unused_tcp_port), 2)
    finally:
        await runner.cleanup()


async def test_phones_get_a_lighter_picture(aiohttp_client, tmp_path):
    manager, lan = setup(tmp_path, enabled=False)
    client = await aiohttp_client(make_app(manager, lan=lan))
    cam = manager.get("s1")
    while not cam.frames.latest:
        await asyncio.sleep(0.05)

    async def first_frame(url):
        r = await client.get(url)
        buf = b""
        while True:
            buf += await r.content.readany()
            m = re.search(rb"Content-Length: (\d+)\r\n.*?\r\n\r\n", buf, re.S)
            if m and len(buf) >= m.end() + int(m[1]):
                r.close()
                return buf[m.end():m.end() + int(m[1])]

    full = await first_frame("/stream/s1")
    light = await first_frame("/stream/s1?q=light")
    assert jpeg_size(full) == (960, 540) and jpeg_size(light) == (480, 270)


async def test_a_picture_already_light_is_passed_to_phones_untouched(aiohttp_client, tmp_path):
    """No more than LIGHT_MAX_WIDTH wide (the Light preset, a relay box): no decode and re-encode."""
    manager = CameraManager(tmp_path / "config.json")
    manager.config["cameras"] = [{"id": "s1", "name": "Sim", "driver": "simulated",
                                  "options": {"width": 640, "height": 360}}]
    manager.load()
    manager.config["lan_access"] = False
    lan = LanAccess(manager.config, manager.save)
    client = await aiohttp_client(make_app(manager, lan=lan))
    cam = manager.get("s1")
    while not cam.frames.latest:
        await asyncio.sleep(0.05)
    calls = []
    import multicam.cameras.preview as preview
    real = preview.shrink
    preview.shrink = lambda *a: calls.append(a) or real(*a)
    try:
        r = await client.get("/stream/s1?q=light")
        buf = b""
        while True:
            buf += await r.content.readany()
            m = re.search(rb"Content-Length: (\d+)\r\n.*?\r\n\r\n", buf, re.S)
            if m and len(buf) >= m.end() + int(m[1]):
                r.close()
                break
    finally:
        preview.shrink = real
    assert jpeg_size(buf[m.end():m.end() + int(m[1])]) == (640, 360)
    assert calls == []


def test_qr_sizes():
    assert QrCode("http://192.168.1.20:8080/").version == 2
    assert QrCode("x" * 200).version == 10
    with pytest.raises(ValueError):
        QrCode("x" * 400)
    assert qr_svg("hi").count("<path") == 1


def test_qr_decodes():
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    for text in ("http://192.168.1.20:8080/", "http://10.0.0.123:8080/", "x" * 150):
        q = QrCode(text)
        img = np.full((q.size + 8, q.size + 8), 255, np.uint8)
        for y in range(q.size):
            for x in range(q.size):
                if q.modules[y][x]:
                    img[y + 4, x + 4] = 0
        img = cv2.resize(img, None, fx=10, fy=10, interpolation=cv2.INTER_NEAREST)
        assert cv2.QRCodeDetector().detectAndDecode(img)[0] == text


def test_firewall_reading(monkeypatch):
    out = {
        ("show", "currentprofile"): "Private Profile Settings: \n----\nState                 ON\n",
        ("firewall", "show", "rule", "name=all", "dir=in", "verbose"): (
            "Rule Name:   pythonw.exe\n----\nEnabled:  Yes\nProfiles:  Private\nProtocol:  TCP\n"
            "LocalPort:  Any\nProgram:  {exe}\nAction:  Block\n"),
    }
    exe = lanmod.sys.executable
    monkeypatch.setattr(lanmod, "_netsh", lambda *a: out[a].replace("{exe}", exe))
    assert lanmod._read_firewall(8080)["state"] == "blocked"
    out[("firewall", "show", "rule", "name=all", "dir=in", "verbose")] = out[
        ("firewall", "show", "rule", "name=all", "dir=in", "verbose")].replace("Block", "Allow")
    assert lanmod._read_firewall(8080)["state"] == "allowed"
    out[("firewall", "show", "rule", "name=all", "dir=in", "verbose")] = ""
    assert lanmod._read_firewall(8080)["state"] == "ask"
    out[("show", "currentprofile")] = "Public Profile Settings: \nState    ON\n"
    assert lanmod._read_firewall(8080)["state"] == "blocked"


async def test_frames_over_websocket(aiohttp_client, tmp_path, as_phone):
    """The viewer page gets its pictures over /frames/<id> (v0.9.2): Safari on iPad can't read the
    multipart /stream with fetch(). Same PIN gate, same full/light choice, newest picture only."""
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/frames/s1")).status == 401
    await client.post("/api/login", json={"pin": lan.pin})
    assert (await client.get("/frames/nope")).status == 404

    async def frames(path, n):
        out = []
        async with client.ws_connect(path) as ws:
            while len(out) < n:
                msg = await asyncio.wait_for(ws.receive(), 10)
                assert msg.type.name == "BINARY"
                out.append((int.from_bytes(msg.data[:4], "big"), msg.data[4:]))
        return out

    full = await frames("/frames/s1", 3)
    seqs = [s for s, _ in full]
    assert seqs == sorted(set(seqs)), "each picture once, in order"
    assert all(j[:2] == b"\xff\xd8" for _, j in full)
    assert jpeg_size(full[0][1]) == (960, 540)
    light = await frames("/frames/s1?q=light", 2)
    assert jpeg_size(light[0][1]) == (480, 270)
