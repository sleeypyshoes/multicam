"""One sign-in for the suite's apps on a computer (multicam/signin.py): what they share, and what must stay shut."""
import asyncio
import hashlib
import hmac
import json
import os
import threading
import time

import pytest
from aiohttp import web

from multicam import lan as lanmod, signin, suite
from multicam.lan import LanAccess
from multicam.manager import CameraManager
from multicam.server import make_app
from multicam.signin import DEVICES, PIN, NotReady, SignIns, hash_of, new_token


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "studio"


@pytest.fixture
def as_phone(monkeypatch):
    monkeypatch.setattr(lanmod, "is_loopback", lambda remote: False)


def multicam(tmp_path, folder, **config):
    """A multicam with this config file, as it starts."""
    path = tmp_path / "config.json"
    if config:
        path.write_text(json.dumps({"cameras": [], "lan_access": True, **config}))
    manager = CameraManager(path)
    manager.load()
    return manager, LanAccess(manager.config, manager.save, signins=SignIns(folder))


def with_cookie(token, name=signin.COOKIE):
    return {"Cookie": f"{name}={token}"}


def old_shared(pin, secret):
    """The cookie every phone that typed the PIN had up to 0.17."""
    return hmac.new(bytes.fromhex(secret), pin.encode(), hashlib.sha256).hexdigest()


# ----- the files ------------------------------------------------------------------------------
def test_what_is_written(folder):
    s, token = SignIns(folder), new_token()
    s.set_pin("0427")
    s.add(hash_of(token), "Phone", "pin")
    data = json.loads((folder / DEVICES).read_text())
    assert data["version"] == 1 and data["removed"] == []
    assert {k: type(v) for k, v in data["devices"][0].items()} == {"id": str, "name": str, "token_sha256": str, "via": str, "added": int, "seen": int}
    assert json.loads((folder / PIN).read_text())["pin"] == "0427"
    assert token not in (folder / DEVICES).read_text()
    if os.name == "posix":
        assert {(folder / n).stat().st_mode & 0o777 for n in (PIN, DEVICES)} == {0o600}


def test_another_app_sees_it_at_once_and_keeps_what_it_does_not_know(folder):
    a, b, token = SignIns(folder), SignIns(folder), new_token()
    a.set_pin("0427")
    assert b.find(token) is None
    row = a.add(hash_of(token), "Phone", "pin", colour="blue")
    assert b.find(token)["colour"] == "blue"
    data = json.loads((folder / DEVICES).read_text())
    (folder / DEVICES).write_text(json.dumps({**data, "later": 1}))
    b.add(hash_of("x"), "Other", "allowed")
    assert json.loads((folder / DEVICES).read_text())["later"] == 1 and a.find(token)["colour"] == "blue"
    assert b.remove(row["id"]) and not b.remove(row["id"])
    assert a.find(token) is None and a.removed() == [row["id"]]


def test_two_apps_at_once_lose_nothing(folder):
    SignIns(folder).set_pin("0427")

    def many(who):
        mine = SignIns(folder)
        for n in range(15):
            mine.add(hash_of(f"{who}{n}"), who, "pin")
    both = [threading.Thread(target=many, args=(w,)) for w in "ab"]
    [t.start() for t in both], [t.join() for t in both]
    assert len(SignIns(folder).rows()) == 30


def test_an_app_that_saves_again_and_again_lets_the_others_have_a_turn(folder):
    """On a slow disk, one that took the lock straight back kept the other out until it gave up, and a let-in device was lost
    (Windows, 27 Dec 2026)."""
    folder.mkdir(parents=True, exist_ok=True)
    path, done, started = folder / DEVICES, threading.Event(), threading.Event()

    def busy():
        while not done.is_set():
            with suite.locked(path):
                started.set()
                time.sleep(0.1)
    other = threading.Thread(target=busy)
    other.start()
    try:
        assert started.wait(5)
        for _ in range(3):
            with suite.locked(path, wait=1.5):
                pass
    finally:
        done.set()
        other.join()


def test_missing_or_damaged_lets_nobody_in_until_a_person_here_puts_it_right(folder):
    s, token = SignIns(folder), new_token()
    s.set_pin("0427")
    s.add(hash_of(token), "Phone", "pin")
    for break_it in (lambda: (folder / DEVICES).unlink(), lambda: (folder / DEVICES).write_text('{"version": 1'),
                     lambda: (folder / DEVICES).write_text('{"version": 1}'), lambda: (folder / DEVICES).write_text("[]")):
        break_it()
        assert s.find(token) is None and not s.ready()
        with pytest.raises(NotReady):
            s.add(hash_of("y"), "Other", "pin")
        s.set_pin("0428")
        assert s.ready() and s.rows() == []
        s.add(hash_of(token), "Phone", "pin")
    (folder / PIN).write_text("{}")
    assert s.pin() is None and not s.pin_fits("") and not s.pin_fits("None") and s.find(token)


def test_a_newer_apps_file_is_left_alone(folder):
    s = SignIns(folder)
    folder.mkdir()
    (folder / DEVICES).write_text('{"version": 2, "devices": []}')
    with pytest.raises(NotReady):
        s.set_pin("0427")
    assert "2" in (folder / DEVICES).read_text() and not s.ready()


def test_a_full_list_drops_the_one_not_seen_for_longest(folder, monkeypatch):
    s, clock = SignIns(folder), [1000]
    s.set_pin("0427")
    monkeypatch.setattr(signin, "now_ms", lambda: clock[0])
    for n in range(signin.MOST):
        clock[0] += 1
        s.add(hash_of(str(n)), str(n), "pin")
    clock[0] += signin.SEEN_EVERY * 2
    s.here(s.find("0"))
    s.add(hash_of("new"), "new", "pin")
    assert len(s.rows()) == signin.MOST and s.find("0") and s.find("new") and not s.find("1")


# ----- moving in ------------------------------------------------------------------------------
def test_moving_in(folder):
    def row(id_, token, added=5000, **more):
        return {"id": id_, "name": id_, "token_sha256": hash_of(token), "via": "allowed", "added": added, "seen": added, **more}
    prompter, cams = SignIns(folder), SignIns(folder)
    prompter.move_in([row("pp-1", "a"), row("pp-2", "b"), row("pp-3", "c", again=True)])
    assert prompter.pin() is None
    cams.move_in([row("pp-1", "a2"), row("pp-2", "b2")], ["pp-2", "pp-3"], "1357")
    assert cams.pin() == "1357" and cams.removed() == ["pp-2"]
    assert {t for t in ("a", "b", "c", "a2", "b2") if cams.find(t)} == {"a", "a2", "c"}      # c: a person said yes after that
    assert [d["id"] for d in cams.shown()] == ["pp-1", "pp-3"]                               # one device, two sign-ins: once
    SignIns(folder).move_in([], [], "9999")
    assert cams.pin() == "1357", "only one PIN, and the first stands"
    cams.set_pin("2468")
    prompter.move_in([row("pp-9", "z")])
    assert not cams.find("z"), "let in before the PIN was changed"


async def test_an_older_multicams_phones_stay_in(aiohttp_client, tmp_path, folder, as_phone):
    old = old_shared("1357", "ab" * 16)
    manager, lan = multicam(tmp_path, folder, lan_pin="1357", lan_secret="ab" * 16, lan_removed=["gone"], lan_devices=[
        {"id": "pp-1", "name": "Pixel", "via": "wifi", "added": 1700000000, "cookie": hash_of("g.one")},
        {"id": "screen", "name": "Screen", "via": "kiosk", "added": 1700000000, "cookie": hash_of("g.screen")}])
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert lan.signins.pin() == "1357" and lan.signins.removed() == ["gone"]
    assert [d["id"] for d in lan.signins.rows()] == ["pp-1"], "the computer's own screen isn't another device"
    get = lambda path, **kw: client.get(path, **kw)  # noqa: E731
    # one the prompter let in: the same token, under the suite's name
    r = await get("/", headers=with_cookie("g.one", "multicam_pin"))
    assert r.status == 200 and r.cookies[signin.COOKIE].value == "g.one" and r.cookies[signin.COOKIE]["httponly"]
    # one with the cookie that phones shared: gets one of its own, so it can be removed alone
    client.session.cookie_jar.clear()
    assert (await get("/api/state", headers=with_cookie(old, "multicam_pin"))).status == 200
    r = await get("/", headers={**with_cookie(old, "multicam_pin"), "User-Agent": "iPhone"})
    own = r.cookies[signin.COOKIE].value
    assert own != old and lan.signins.find(own)["name"] == "iPhone"
    # the first removal ends the shared one, and nobody else's
    client.session.cookie_jar.clear()
    assert lan.remove_device("pp-1")
    assert (await get("/api/state", headers=with_cookie(old, "multicam_pin"))).status == 401
    assert (await get("/api/state", headers=with_cookie("g.one", "multicam_pin"))).status == 401
    assert (await get("/api/state", headers=with_cookie(own))).status == 200
    # going back to an older version doesn't bring the removed one back
    saved = json.loads((tmp_path / "config.json").read_text())
    assert [d["id"] for d in saved["lan_devices"]] == ["screen"] and not saved["lan_secret"] and saved["lan_pin"] == "1357"


@pytest.mark.parametrize("how", ["pin", "time", "another app"])
async def test_what_else_ends_the_shared_cookie(tmp_path, folder, monkeypatch, how):
    old = old_shared("1357", "ab" * 16)
    _, lan = multicam(tmp_path, folder, lan_pin="1357", lan_secret="ab" * 16)
    assert lan.knows((old,))
    if how == "pin":
        lan.set_pin("2468", "2468")
    elif how == "time":
        now = lanmod.now_ms()
        monkeypatch.setattr(lanmod, "now_ms", lambda: now + lanmod.OLD_LASTS + 1)
    else:
        SignIns(folder).set_pin("2468")
    assert not lan.knows((old,)) and not lan.knows(("",)) and not lan.knows(())


async def test_moved_once(tmp_path, folder):
    """A list that goes missing later isn't filled again from an old one, and the PIN isn't made up again."""
    _, lan = multicam(tmp_path, folder, lan_pin="1357", lan_devices=[
        {"id": "pp-1", "name": "Pixel", "via": "wifi", "added": 1700000000, "cookie": hash_of("g.one")}])
    assert lan.knows(("g.one",))
    for name in (PIN, DEVICES):
        (folder / name).unlink()
    manager, lan = multicam(tmp_path, folder)
    assert manager.config["lan_moved"] and lan.pin is None and not lan.knows(("g.one",))
    assert "again" in lan.try_pin("1.2.3.4", "1357") and lan.state()["broken"]
    assert lan.set_pin("2468", "2468") is None and lan.pin == "2468" and not lan.state()["broken"]


# ----- one sign-in ------------------------------------------------------------------------------
async def test_let_in_by_another_app(aiohttp_client, tmp_path, folder, as_phone, monkeypatch):
    monkeypatch.setattr(lanmod, "WATCH", 0.05)
    monkeypatch.setattr(lanmod, "CUT_AFTER", 0.01)
    manager, lan = multicam(tmp_path, folder, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    prompter, token = SignIns(folder), new_token()
    assert (await client.get("/api/state", headers=with_cookie(token))).status == 401
    row = prompter.add(hash_of(token), "iPad", "allowed")
    assert (await client.get("/api/state", headers=with_cookie(token))).status == 200
    assert (await client.get("/api/state", headers=with_cookie(token, "piprompter_device"))).status == 200
    ws = await client.ws_connect("/ws", headers=with_cookie(token))
    await asyncio.wait_for(ws.receive(), 5)
    prompter.remove(row["id"])

    async def closed():
        while not ws.closed:
            await ws.receive()
    await asyncio.wait_for(closed(), 5)
    assert (await client.get("/api/state", headers=with_cookie(token))).status == 401


async def test_the_pin_puts_a_device_on_the_shared_list(aiohttp_client, tmp_path, folder, as_phone):
    manager, lan = multicam(tmp_path, folder, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    r = await client.post("/api/login", json={"pin": "1357"}, headers={"User-Agent": "Mozilla (iPad)"})
    row = SignIns(folder).find(r.cookies[signin.COOKIE].value)
    assert row["name"] == "iPad" and row["via"] == "pin"
    # the one that changes the PIN stays, the others go
    other = lan.let_in("")
    r = await client.post("/api/lan", json={"pin": "2468", "again": "2468"})
    assert r.status == 200 and [d["id"] for d in SignIns(folder).rows()] == [row["id"]] and not lan.signins.find(other)
    assert (await client.get("/api/state")).status == 200
    # a PIN changed elsewhere counts here at once
    SignIns(folder).set_pin("97531")
    assert (await client.get("/api/state")).status == 401
    assert (await client.post("/api/login", json={"pin": "2468"})).status == 403
    assert (await client.post("/api/login", json={"pin": "97531"})).status == 200


async def test_a_program_here_that_tries_a_pin_is_no_device(aiohttp_client, tmp_path, folder):
    manager, lan = multicam(tmp_path, folder, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    r = await client.post("/api/login", json={"pin": "1357"})
    assert (await r.json())["ok"] and not r.cookies and lan.signins.rows() == []


async def test_phone_access_off_shuts_out_a_device_on_the_list_too(aiohttp_client, tmp_path, folder, as_phone):
    manager, lan = multicam(tmp_path, folder, lan_pin="1357", lan_access=False)
    token = lan.let_in("")
    client = await aiohttp_client(make_app(manager, lan=lan))
    for path in ("/", "/api/state", "/ws", "/api/ask"):
        assert (await client.get(path, headers=with_cookie(token))).status == 403


async def test_the_pin_page_offers_the_prompters_way_in(aiohttp_client, tmp_path, folder, as_phone, unused_tcp_port, monkeypatch):
    monkeypatch.setenv("GORILLAGEAR_STUDIO_DIR", str(folder))
    manager, lan = multicam(tmp_path, folder, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    said = {"app": "piprompter", "let_in": "/cams"}

    async def ask():
        r = await client.get("/api/ask")
        assert r.status == 200
        return await r.json()
    assert await ask() == {}
    (folder / "running").mkdir()
    (folder / "running" / "piprompter.json").write_text(json.dumps({"port": unused_tcp_port}))
    assert await ask() == {}, "a file left behind proves nothing"
    app = web.Application()

    async def ping(_request):
        return web.json_response(said)
    app.router.add_get("/api/ping", ping)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    try:
        assert await ask() == {"port": unused_tcp_port, "path": "/cams"}
        for other in ({"let_in": "//evil.test"}, {"let_in": None}, {"app": "else"}):
            said.update(app="piprompter", let_in="/cams")
            said.update(other)
            assert await ask() == {}
    finally:
        await runner.cleanup()


# ----- the switch: no PIN at all -----------------------------------------------------------------
def test_the_switch(folder):
    """Nobody has chosen, and a file that can't be read: a PIN is needed. What another app put in stays."""
    s = SignIns(folder)
    assert s.needed()
    s.need(False)
    path = folder / signin.SWITCH
    assert not s.needed() and json.loads(path.read_text()) == {"version": 1, "pin_required": False}
    for bad in ("{", '{"version": 1}', '{"version": 1, "pin_required": "no"}', '{"version": 1, "pin_required": 0}', '{"version": 2, "pin_required": false}'):
        path.write_text(bad)
        assert SignIns(folder).needed(), bad
    with pytest.raises(NotReady):
        s.need(False)                       # a newer app's file isn't this one's to change
    path.write_text('{"version": 1, "pin_required": true, "theirs": 5}')
    s.need(False)
    assert json.loads(path.read_text())["theirs"] == 5


def test_turned_on_there_is_a_pin_and_who_was_in_stays(folder):
    s, token = SignIns(folder), new_token()
    s.need(False)
    s.add(hash_of(token), "Phone", "allowed", start=True)
    s.need(True)
    assert s.needed() and signin.PIN_IS.fullmatch(s.pin()) and s.find(token) and s.ready()
    pin = s.pin()
    s.need(False)
    s.need(True)
    assert s.pin() == pin and s.find(token)


@pytest.mark.parametrize("sign", [None, "studio/pin.json", "studio/devices.json", "studio/apps/piprompter.json", "studio/apps/multicam.json",
                                  "home/.config/multicam/config.json", "home/.autocue-camera-devices.json", "own.json"])
def test_off_only_where_no_app_was_before(tmp_path, folder, sign):
    """An update never opens a computer that asked for a PIN."""
    if sign:
        (tmp_path / sign).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / sign).write_text("{}")
    s = SignIns(folder)
    assert s.begin(tmp_path / "home", tmp_path / "own.json") is (sign is None) and s.needed() is (sign is not None)
    if sign is None:
        s.need(True)
        assert not s.begin(tmp_path / "home") and s.needed()        # chosen: a later start changes nothing


@pytest.mark.parametrize("remote, headers, yes", [
    ("192.168.1.20", {}, True), ("10.0.0.2", {}, True), ("172.20.0.3", {}, True), ("::ffff:192.168.1.20", {}, True), ("fe80::1%eth0", {}, True),
    ("127.0.0.1", {}, True), ("192.168.1.20", {"X-Forwarded-For": "1.2.3.4"}, False), ("127.0.0.1", {"Forwarded": ""}, False),
    ("100.101.102.103", {}, False), ("172.32.0.1", {}, False), ("8.8.8.8", {}, False), ("2a00::1", {}, False), ("", {}, False), (None, {}, False)])
def test_who_is_near(remote, headers, yes):
    assert signin.near(remote, headers) is yes


async def test_without_a_pin(aiohttp_client, tmp_path, folder, as_phone, monkeypatch):
    """Anyone on the network is in, but the PIN, the list and the switch are for those let in. On again, only they stay."""
    monkeypatch.setattr(lanmod, "WATCH", 0.05)
    monkeypatch.setattr(lanmod, "CUT_AFTER", 0.01)
    manager, lan = multicam(tmp_path, folder, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    known = new_token()
    lan.signins.add(hash_of(known), "Known", "pin")
    assert (await client.get("/api/state")).status == 401
    SignIns(folder).need(False)             # another app of the suite
    assert (await client.get("/api/state")).status == 200
    page = await client.get("/", allow_redirects=False)
    assert page.status == 200 and page.headers["Content-Security-Policy"] == "frame-ancestors 'self' http://127.0.0.1:*"
    assert (await client.get("/login?view=remote", allow_redirects=False)).headers["Location"] == "/?view=remote"
    for change in ({"needed": True}, {"pin": "2468", "again": "2468"}, {"new_pin": True}):
        assert (await client.post("/api/lan", json=change)).status == 403
    assert (await client.get("/api/lan")).status == 403 and (await client.delete("/api/lan/devices/x")).status == 403
    assert (await client.get("/api/state", headers={"X-Forwarded-For": "1.2.3.4"})).status == 401
    assert (await client.get("/api/state", headers={"Host": "evil.example"})).status == 421
    stranger, friend = await client.ws_connect("/ws"), await client.ws_connect("/ws", headers=with_cookie(known))
    said = await client.post("/api/lan", json={"needed": True}, headers=with_cookie(known))
    assert (await said.json())["needed"] is True

    async def closed():
        while not stranger.closed:
            await stranger.receive()
    await asyncio.wait_for(closed(), 3)
    assert not friend.closed and (await client.get("/api/state")).status == 401
    assert (await client.get("/api/state", headers=with_cookie(known))).status == 200
    await friend.close()


async def test_the_internet_never_turns_it(aiohttp_client, tmp_path, folder, as_phone):
    manager, lan = multicam(tmp_path, folder, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    away = new_token()
    lan.signins.add(hash_of(away), "Away", "internet")
    assert (await client.post("/api/lan", json={"needed": False}, headers=with_cookie(away))).status == 403 and lan.signins.needed()


async def test_phones_off_is_off_without_a_pin_too(aiohttp_client, tmp_path, folder, as_phone):
    SignIns(folder).need(False)
    manager, lan = multicam(tmp_path, folder, lan_access=False)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/state")).status == 403


async def test_a_program_here_may_be_somebody_else(tmp_path, folder):
    """trust_localhost off: such a program passes requests on without saying so."""
    from types import SimpleNamespace
    SignIns(folder).need(False)
    for trusted in (True, False):
        _, lan = multicam(tmp_path, folder, trust_localhost=trusted)
        assert lan.open_to(SimpleNamespace(remote="127.0.0.1", headers={})) is trusted
        assert lan.open_to(SimpleNamespace(remote="192.168.1.9", headers={}))
