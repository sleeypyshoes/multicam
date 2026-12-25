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
    # A new PIN signs phones out
    lan.new_pin()
    assert (await client.get("/api/state")).status == 401


async def test_a_signed_in_phone_sees_and_changes_the_pin(aiohttp_client, tmp_path, as_phone):
    """A Pi without a screen: nobody has to look at the computer itself (asked for 23 Dec 2026)."""
    manager, lan = setup(tmp_path)
    app = make_app(manager, lan=lan)
    client = await aiohttp_client(app)
    for r in (await client.get("/api/lan"), await client.post("/api/lan", json={"pin": "1234", "again": "1234"}),
              await client.get("/api/lan/qr.svg?url=http://10.0.0.1:8080/")):
        assert r.status == 401 and lan.pin not in await r.text()
    before = lan.pin
    await client.post("/api/login", json={"pin": before})
    r = await client.get("/api/lan")
    data = await r.json()
    assert data["pin"] == before and data["own_screen"] is False and data["firewall"] is None
    assert r.headers["Cache-Control"] == "no-store"
    for bad in ({"pin": "123", "again": "123"}, {"pin": "123456789", "again": "123456789"}, {"pin": "12a4", "again": "12a4"},
                {"pin": "\u0661\u0662\u0663\u0664", "again": "\u0661\u0662\u0663\u0664"}, {"pin": "2468", "again": "2469"}, {"pin": "2468"}):
        r = await client.post("/api/lan", json=bad)
        assert r.status == 400 and lan.pin == before, bad
    old = lan.let_in("another phone")
    r = await client.post("/api/lan", json={"pin": "246810", "again": "246810"})
    assert (await r.json())["pin"] == "246810" and '"lan_pin": "246810"' in (tmp_path / "config.json").read_text()
    assert (await client.get("/api/state")).status == 200          # the one that changed it stays in
    client.session.cookie_jar.clear()
    assert (await client.get("/api/state", headers={"Cookie": f"{COOKIE}={old}"})).status == 401    # the others don't
    await client.post("/api/login", json={"pin": "246810"})
    assert (await client.post("/api/lan", json={"enabled": False})).status == 403 and lan.enabled


async def test_a_program_here_asking_for_someone_elsewhere_is_not_this_computer(aiohttp_client, tmp_path):
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/lan")).status == 200
    assert (await client.get("/stream/s1")).status == 200
    assert (await client.post("/api/cameras/s1/enabled", json={"on": True})).status == 200
    await (await client.ws_connect("/ws")).close()
    ways = [("GET", p) for p in ("/ws", "/stream/s1", "/frames/s1", "/snapshot/s1.jpg", "/api/state", "/api/lan")] + [
        ("POST", p) for p in ("/api/cameras/s1/enabled", "/api/record_all", "/api/lan", "/api/window/show")]
    for h in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "X-Forwarded-Host", "x-forwarded-for"):
        for value in ("203.0.113.9", "127.0.0.1", ""):
            for method, path in ways:
                r = await client.request(method, path, headers={h: value}, json={"on": False} if method == "POST" else None)
                assert r.status == 401 and lan.pin not in await r.text(), (h, value, path)
            r = await client.get("/", headers={h: value}, allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/login"
    assert manager.get("s1").enabled
    # With the PIN it is let in, like any phone
    through = {"X-Forwarded-For": "203.0.113.9"}
    assert (await client.post("/api/login", json={"pin": lan.pin}, headers=through)).status == 200
    assert (await client.get("/api/state", headers=through)).status == 200
    assert (await client.get("/stream/s1", headers=through)).status == 200
    ws = await client.ws_connect("/ws", headers=through)
    await ws.close()
    assert (await client.post("/api/window/show", headers=through)).status == 403      # still not this computer


async def test_pin_command(tmp_path, monkeypatch, unused_tcp_port, capsys):
    from multicam.__main__ import pin_command
    manager, lan = setup(tmp_path)
    runner = web.AppRunner(make_app(manager, lan=lan))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    run = lambda *a: asyncio.to_thread(pin_command, ["--port", str(unused_tcp_port), *a])  # noqa: E731
    before = lan.pin
    try:
        assert await run() == 0 and f"PIN: {before}" in capsys.readouterr().out
        monkeypatch.setattr(lanmod, "new_pin", lambda: "0077")
        assert await run("--reset") == 0 and lan.pin == "0077" and "PIN: 0077" in capsys.readouterr().out
        await lan.set_enabled(False)
        assert await run() == 1 and "turned off" in capsys.readouterr().out
        assert await run("--on") == 0 and lan.enabled and "PIN: 0077" in capsys.readouterr().out
    finally:
        await runner.cleanup()
    manager.config["lan_access"] = True
    manager.save()
    assert await run("--config", str(tmp_path / "config.json")) == 0 and "isn't running" in capsys.readouterr().out
    assert await run("--reset") == 1 and lan.pin == "0077"


async def test_static_files_are_behind_the_pin_too(aiohttp_client, tmp_path, as_phone):
    manager, lan = setup(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    r = await client.get("/static/app.js", allow_redirects=False)
    assert r.status == 302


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
    await everything_refused(client, lan)


async def everything_refused(client, lan):
    """Phone access is off: another device gets nothing, whatever it sends."""
    for headers in ({}, {"Cookie": f"{COOKIE}={lan.let_in("")}"}):
        for method, path in [("GET", p) for p in ("/", "/login", "/static/app.js", "/?grant=x", "/api/state", "/api/ping", "/api/lan",
                                                  "/ws", "/stream/s1", "/frames/s1", "/snapshot/s1.jpg")] + [
                ("POST", p) for p in ("/api/record_all", "/api/cameras/s1/enabled", "/api/login", "/api/lan",
                                      "/api/auth/grant", "/api/auth/exchange", "/api/window/show")]:
            r = await client.request(method, path, headers=headers, allow_redirects=False,
                                     json={"pin": lan.pin, "enabled": True, "on": False} if method == "POST" else None)
            text = await r.text()
            assert r.status == 403 and "turned off" in text and (lan.signins.pin() or "none yet") not in text, (path, r.status)
    assert not lan.enabled


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1"])
async def test_off_is_off_on_a_real_network_address(tmp_path, host):
    """Really started with --host, really asked at this computer's network address (as another device would)."""
    import json as j
    import subprocess
    import sys
    from aiohttp import ClientConnectionError, ClientSession, ClientTimeout
    address = next(iter(lanmod.lan_addresses()), None)
    if not address:
        pytest.skip("not on a network")
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config = tmp_path / "config.json"
    config.write_text(j.dumps({"cameras": [], "lan_access": False}))
    proc = subprocess.Popen([sys.executable, "-m", "multicam", "--config", str(config), "--host", host, "--port", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        async with ClientSession(timeout=ClientTimeout(total=3)) as http:
            here = None
            for _ in range(300):                # a busy shared machine can take most of a minute to start Python
                try:
                    here = await http.get(f"http://127.0.0.1:{port}/api/state")
                    break
                except (ClientConnectionError, asyncio.TimeoutError):
                    await asyncio.sleep(0.2)
            assert here is not None, f"the app never answered on its own machine (it ended with {proc.poll()})"
            assert here.status == 200
            if host == "127.0.0.1":        # how the Windows app starts: not listening there at all
                with pytest.raises((ClientConnectionError, asyncio.TimeoutError)):
                    await http.get(f"http://{address}:{port}/api/state")
                return
            for path in ("/", "/api/state", "/stream/x", "/ws"):
                assert (await http.get(f"http://{address}:{port}{path}")).status == 403, path
            assert (await http.post(f"http://127.0.0.1:{port}/api/lan", json={"enabled": True})).status == 200
            for path, status in (("/api/state", 401), ("/ws", 401), ("/login", 200)):
                assert (await http.get(f"http://{address}:{port}{path}")).status == status, path
    finally:
        proc.terminate()
        proc.wait(10)


async def test_off_is_off_when_started_on_the_whole_network(aiohttp_client, tmp_path, as_phone):
    """--host 0.0.0.0, as on the Pi. Until v0.15.2 turning phone access off left it open to everyone, without a PIN."""
    manager, lan = setup(tmp_path, enabled=False, everywhere=True)
    client = await aiohttp_client(make_app(manager, lan=lan))
    await everything_refused(client, lan)
    await lan.set_enabled(True)
    assert (await client.get("/api/state")).status == 401
    await client.post("/api/login", json={"pin": lan.pin})
    assert (await client.get("/api/state")).status == 200


async def test_turning_it_off_ends_what_is_open(aiohttp_client, tmp_path, as_phone, monkeypatch):
    monkeypatch.setattr(lanmod, "CUT_AFTER", 0.05)
    manager, lan = setup(tmp_path, everywhere=True)
    client = await aiohttp_client(make_app(manager, lan=lan))
    await client.post("/api/login", json={"pin": lan.pin})
    ws = await client.ws_connect("/ws")
    await lan.set_enabled(False)

    async def closed():
        while not ws.closed:
            await ws.receive()
    await asyncio.wait_for(closed(), 5)


async def test_this_computer_needs_no_pin(aiohttp_client, tmp_path, monkeypatch):
    manager, lan = setup(tmp_path, enabled=False)
    monkeypatch.setattr(lanmod, "lan_addresses", lambda: ["10.9.8.7"])
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/state")).status == 200
    r = await client.post("/api/lan", json={"enabled": True})
    data = await r.json()
    assert data["enabled"] and re.fullmatch(r"\d{6}", data["pin"]) and data["urls"] == ["http://10.9.8.7:8080/"]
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
