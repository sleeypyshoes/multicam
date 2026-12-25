"""The PiPrompter signs a device in for the person (multicam/grants.py), and everything that must be refused."""
import asyncio
import json
import logging
import os
import re

import pytest

from multicam import grants as g, lan as lanmod
from multicam.grants import KEY_HEADER
from multicam.lan import COOKIE, LanAccess
from multicam.manager import CameraManager
from multicam.server import make_app

ASK = {"device_id": "phone-1", "device_name": "Pixel", "via": "wifi"}


class Setup:
    def __init__(self, tmp_path, enabled=True):
        self.path = tmp_path / "config.json"
        self.manager = CameraManager(self.path)
        self.manager.config["cameras"] = [{"id": "s1", "name": "Sim", "driver": "simulated", "options": {}}]
        self.manager.load()
        self.manager.config["lan_access"] = enabled
        self.lan = LanAccess(self.manager.config, self.manager.save, key_path=tmp_path / "host.key")
        self.key = (tmp_path / "host.key").read_text().strip()


@pytest.fixture
def elsewhere(monkeypatch):
    """Which requests come from another device: those with an X-Test-Phone header."""
    import multicam.server as srv
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)      # the gate: nobody is let in for free
    monkeypatch.setattr(srv, "on_this_computer", lambda r: "X-Test-Phone" not in r.headers
                        and not any(h in r.headers for h in lanmod.FORWARDED))


PHONE = {"X-Test-Phone": "1"}


async def ask(client, key, headers=None, **changes):
    r = await client.post("/api/auth/grant", json={**ASK, **changes}, headers={KEY_HEADER: key, **(headers or {})})
    return r.status, await r.json()


async def test_a_code_signs_a_device_in_once(aiohttp_client, tmp_path, elsewhere, caplog):
    caplog.set_level(logging.DEBUG)
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    assert (await client.get("/api/state", headers=PHONE)).status == 401
    status, a = await ask(client, s.key)
    assert status == 200 and a["ok"] and a["expires_in"] == 60
    # in the address: swapped at once, gone from it, view kept, nothing else followed
    r = await client.get(f"/?grant={a['code']}&view=remote", headers=PHONE, allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/?view=remote" and "no-store" in r.headers["Cache-Control"]
    c = r.cookies[COOKIE]
    assert c["httponly"] and c["samesite"] == "Lax"
    assert (await client.get("/api/state", headers=PHONE)).status == 200
    data = await (await client.get("/api/lan", headers=PHONE)).json()
    assert [(d["id"], d["name"], d["via"]) for d in data["devices"]] == [("phone-1", "Pixel", "wifi")]
    assert "cookie" not in data["devices"][0]
    # nothing secret in the log or the config file
    saved = s.path.read_text()
    for secret in (s.key, a["code"], c.value):
        assert secret not in caplog.text and secret not in saved
    # used: by address and by message
    client.session.cookie_jar.clear()
    r = await client.get(f"/?grant={a['code']}", headers=PHONE, allow_redirects=False)
    assert r.headers["Location"] == "/login" and COOKIE not in r.cookies
    assert (await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)).status == 403
    # by message, which the sign-in page passes on
    _, a = await ask(client, s.key)
    assert (await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)).status == 200
    assert (await client.get("/api/state", headers=PHONE)).status == 200
    assert len(s.lan.signins.rows()) == 1      # the same device again, not a second one


async def test_refusals(aiohttp_client, tmp_path, elsewhere):
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    for key in ("", "0" * 64, s.key[:-1], s.key + "0", s.lan.pin):
        assert (await ask(client, key))[0] == 403, "a wrong key"
    assert (await ask(client, s.key, PHONE))[0] == 403, "the right key, from another device"
    for h in lanmod.FORWARDED:
        assert (await ask(client, s.key, {h: "203.0.113.9"}))[0] == 403, "passed on for someone elsewhere"
        assert (await ask(client, s.key, {h: "127.0.0.1"}))[0] == 403
    for auth in ({}, {"internet_auth": False}, {"internet_auth": "true"}, {"internet_auth": 1}):
        assert (await ask(client, s.key, via="internet", **auth))[0] == 403, auth
    for bad in ({"via": "lan"}, {"via": None}, {"device_id": ""}, {"device_id": "../x"}, {"device_id": 5},
                {"device_id": "a" * 65}, {"device_name": " \n "}):
        assert (await ask(client, s.key, **bad))[0] == 400, bad
    r = await client.post("/api/auth/grant", data="[1]", headers={KEY_HEADER: s.key, "Content-Type": "application/json"})
    assert r.status == 400
    r = await client.post("/api/auth/exchange", data="[1]", headers={"Content-Type": "application/json"})
    assert r.status == 403
    assert s.lan.grants._codes == {} and s.lan.signins.rows() == []


async def test_not_from_a_real_other_address(aiohttp_client, tmp_path, monkeypatch):
    """The same with the real check: only the address the connection comes from counts."""
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    assert (await ask(client, s.key))[0] == 200
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)
    assert (await ask(client, s.key))[0] == 403
    monkeypatch.undo()
    for address, ok in (("127.0.0.1", True), ("::1", True), ("::ffff:127.0.0.1", True), ("192.168.1.77", False),
                        ("::ffff:192.168.1.77", False), (None, False), ("", False)):
        assert lanmod.is_loopback(address) is ok


async def test_a_code_gets_too_old(aiohttp_client, tmp_path, elsewhere, monkeypatch):
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    _, a = await ask(client, s.key)
    real = g.time.monotonic
    monkeypatch.setattr(g.time, "monotonic", lambda: real() + 61)
    assert (await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)).status == 403


async def test_guessing_and_flooding_are_slowed(aiohttp_client, tmp_path, elsewhere):
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    got = [(await ask(client, "wrong"))[0] for _ in range(g.PER_MINUTE + 1)]
    assert got[-1] == 429 and set(got[:-1]) == {403}
    assert (await ask(client, s.key))[0] == 200, "wrong keys don't lock the prompter out"
    got = [(await ask(client, s.key))[0] for _ in range(g.PER_MINUTE)]
    assert got[-1] == 429
    for _ in range(lanmod.MAX_TRIES):
        assert (await client.post("/api/auth/exchange", json={"code": "x"}, headers=PHONE)).status == 403
    r = await client.post("/api/auth/exchange", json={"code": "x"}, headers=PHONE)
    assert "Too many" in (await r.json())["error"]
    assert (await client.post("/api/login", json={"pin": s.lan.pin}, headers=PHONE)).status == 200, "the PIN still works"


async def test_removed_is_out_at_once(aiohttp_client, tmp_path, elsewhere, monkeypatch):
    monkeypatch.setattr(lanmod, "CUT_AFTER", 0.05)
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    _, a = await ask(client, s.key)
    await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)
    _, spare = await ask(client, s.key)            # one more code, not used yet
    ws = await client.ws_connect("/ws", headers=PHONE)
    await asyncio.wait_for(ws.receive(), 5)
    assert (await client.delete("/api/lan/devices/nobody")).status == 404
    assert (await client.delete("/api/lan/devices/phone-1")).status == 200

    async def closed():
        while not ws.closed:
            await ws.receive()
    await asyncio.wait_for(closed(), 5)
    assert (await client.get("/api/state", headers=PHONE)).status == 401
    assert (await client.post("/api/auth/exchange", json={"code": spare["code"]}, headers=PHONE)).status == 403
    # The prompter can't quietly let it in again: a person has to
    status, a = await ask(client, s.key)
    assert status == 403 and a["removed"] is True
    assert (await ask(client, s.key, approved_again=True))[0] == 200


async def test_a_new_pin_signs_them_out_too(aiohttp_client, tmp_path, elsewhere):
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    _, a = await ask(client, s.key)
    await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)
    old = s.lan.let_in("another phone")
    assert (await client.get("/api/state", headers=PHONE)).status == 200
    r = await client.post("/api/lan", json={"pin": "8642", "again": "8642"}, headers=PHONE)
    assert r.status == 200 and [d["id"] for d in (await r.json())["devices"]] == ["phone-1"]
    assert (await client.get("/api/state", headers=PHONE)).status == 200      # the one that changed it
    client.session.cookie_jar.clear()
    assert (await client.get("/api/state", headers={**PHONE, "Cookie": f"{COOKIE}={old}"})).status == 401
    assert (await ask(client, s.key))[0] == 200      # not "removed": the prompter may bring it back


async def test_from_the_internet_never_sees_the_pin(aiohttp_client, tmp_path, elsewhere):
    s = Setup(tmp_path)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    status, a = await ask(client, s.key, via="internet", internet_auth=True)
    assert status == 200
    await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)
    assert (await client.get("/api/state", headers=PHONE)).status == 200
    for r in (await client.get("/api/lan", headers=PHONE), await client.post("/api/lan", json={"new_pin": True}, headers=PHONE),
              await client.delete("/api/lan/devices/phone-1", headers=PHONE)):
        assert r.status == 403 and s.lan.pin not in await r.text()


async def test_phone_access_off(aiohttp_client, tmp_path):
    s = Setup(tmp_path, enabled=False)
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    assert (await ask(client, s.key))[0] == 409
    s.lan.config["lan_access"] = True
    _, a = await ask(client, s.key)
    s.lan.config["lan_access"] = False
    assert (await client.post("/api/auth/exchange", json={"code": a["code"]}, headers=PHONE)).status == 403


def test_the_key_file(tmp_path):
    path = tmp_path / "host.key"
    key = g.read_key(path)
    assert re.fullmatch(rb"[0-9a-f]{64}", key) and g.read_key(path) == key      # kept over a restart
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    path.write_text("")
    assert g.read_key(path) is None          # a broken one is never a match
    assert g.read_key(tmp_path / "no" / "host.key") is None
    lan = LanAccess({}, lambda: None, key_path=path)
    assert lan.grants.ask("", ASK)[0] == 404


def test_codes_stay_out_of_the_address_log(caplog):
    LanAccess({}, lambda: None)
    line = '1.2.3.4 "GET /?grant=SECRET&view=remote HTTP/1.1" 302 "http://pi:8000/?x=1&grant=SECRET"'
    with caplog.at_level(logging.INFO, "aiohttp.access"):
        logging.getLogger("aiohttp.access").info("%s", line, extra={"first_request_line": "GET /?grant=SECRET HTTP/1.1"})
    assert "SECRET" not in caplog.text and "view=remote" in caplog.text
    assert "SECRET" not in json.dumps(caplog.records[-1].__dict__, default=str)


# ----- trust_localhost: whether this computer itself gets in without a PIN -------------------------
ROUTES = [("GET", p) for p in ("/api/state", "/ws", "/stream/s1", "/frames/s1", "/snapshot/s1.jpg", "/api/lan")] + [
    ("POST", p) for p in ("/api/cameras/s1/enabled", "/api/record_all", "/api/window/show")]


async def reach(client, headers=None, routes=ROUTES):
    """{path: HTTP status} (a WebSocket path answers 400 to a plain request that got past the gate)."""
    out = {}
    for method, path in routes:
        r = await client.request(method, path, headers=headers, json={"on": True} if method == "POST" else None)
        out[path] = r.status
        r.close()
    return out


@pytest.mark.parametrize("setting", [None, True])
async def test_localhost_is_trusted_unless_told_otherwise(aiohttp_client, tmp_path, setting):
    s = Setup(tmp_path, enabled=False)
    if setting is not None:
        s.manager.config["trust_localhost"] = setting
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    await until_picture(s)
    assert not {401, 403} & set((await reach(client)).values())
    await (await client.ws_connect("/ws")).close()


async def until_picture(s):
    cam = s.manager.get("s1")
    while not cam.frames.latest:
        await asyncio.sleep(0.02)


@pytest.mark.parametrize("enabled", [True, False])
async def test_untrusted_localhost(aiohttp_client, tmp_path, enabled):
    s = Setup(tmp_path, enabled=enabled)
    s.manager.config["trust_localhost"] = False
    s.lan.listening_everywhere = True            # opens nothing either
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    await until_picture(s)
    assert set((await reach(client)).values()) == {401}
    r = await client.get("/", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/login"
    assert (await client.get("/api/ping")).status == 200          # an update looks whether it runs
    assert (await client.get("/api/ping", headers={"X-Forwarded-For": "1.2.3.4"})).status == (200 if enabled else 403)
    # The prompter's server, with the key
    key = {KEY_HEADER: s.key}
    assert not {401, 403} & set((await reach(client, key)).values())
    await (await client.ws_connect("/ws", headers=key)).close()
    assert set((await reach(client, {KEY_HEADER: "0" * 64})).values()) == {401}
    for h in lanmod.FORWARDED:                                      # never for someone elsewhere
        assert set((await reach(client, {**key, h: "1.2.3.4"})).values()) == {401 if enabled else 403}


async def test_the_key_is_for_this_computer_only(aiohttp_client, tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.manager.config["trust_localhost"] = False
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)
    assert set((await reach(client, {KEY_HEADER: s.key})).values()) == {401}


@pytest.mark.parametrize("enabled", [True, False])
async def test_the_kiosk(aiohttp_client, tmp_path, monkeypatch, enabled):
    s = Setup(tmp_path, enabled=enabled)
    s.manager.config["trust_localhost"] = False
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    await until_picture(s)
    kiosk = {"device_id": "screen", "device_name": "The Pi's screen", "via": "kiosk"}
    assert (await ask(client, "wrong", **kiosk))[0] == 403
    status, a = await ask(client, s.key, **kiosk)
    assert status == 200
    # its code is no use elsewhere, and is then used up
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)
    assert (await client.post("/api/auth/exchange", json={"code": a["code"]})).status == 403
    monkeypatch.undo()
    if enabled:
        assert (await client.post("/api/auth/exchange", json={"code": a["code"]})).status == 403
    _, a = await ask(client, s.key, **kiosk)
    r = await client.get(f"/?grant={a['code']}&view=glass", allow_redirects=False)
    assert r.headers["Location"] == "/?view=glass"
    assert not {401, 403} & set((await reach(client)).values())
    await (await client.ws_connect("/ws")).close()
    data = await (await client.get("/api/lan")).json()
    assert data["own_screen"] is True and data["devices"][0]["via"] == "kiosk"
    # nor is its cookie, or passed on
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)
    refused = {401 if enabled else 403}
    assert set((await reach(client)).values()) == refused
    monkeypatch.undo()
    assert set((await reach(client, {"X-Real-IP": "1.2.3.4"})).values()) == refused
    # it can't lock itself out
    assert (await client.delete("/api/lan/devices/screen")).status == 404
    r = await client.post("/api/lan", json={"enabled": True, "pin": "8642", "again": "8642"})
    assert r.status == 200 and (await client.get("/api/state")).status == 200


async def test_a_phone_code_needs_phone_access_even_here(aiohttp_client, tmp_path):
    s = Setup(tmp_path)
    s.manager.config["trust_localhost"] = False
    client = await aiohttp_client(make_app(s.manager, lan=s.lan))
    _, a = await ask(client, s.key)
    s.manager.config["lan_access"] = False
    assert (await client.post("/api/auth/exchange", json={"code": a["code"]})).status == 403


async def test_pin_command_with_the_key(tmp_path, unused_tcp_port, capsys):
    from aiohttp import web
    from multicam.__main__ import pin_command
    from multicam.selfupdate import _running_version
    from multicam import __version__
    s = Setup(tmp_path)
    s.manager.config["trust_localhost"] = False
    runner = web.AppRunner(make_app(s.manager, lan=s.lan))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    run = lambda config: asyncio.to_thread(pin_command, ["--port", str(unused_tcp_port), "--config", str(config)])  # noqa: E731
    try:
        assert await run(s.path) == 0 and f"PIN: {s.lan.pin}" in capsys.readouterr().out
        assert await run(tmp_path / "no" / "config.json") == 1 and "host key" in capsys.readouterr().out
        assert await asyncio.to_thread(_running_version, unused_tcp_port) == __version__
    finally:
        await runner.cleanup()
