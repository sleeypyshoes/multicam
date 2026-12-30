"""Multicam as an app of the GORILLAGEAR Studio suite: docs/suite.md."""
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from aiohttp import web

from multicam import API_VERSION, __version__, suite, takes, window
from multicam.lan import LanAccess
from multicam.manager import CameraManager
from multicam.server import make_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("GORILLAGEAR_STUDIO_DIR", str(tmp_path / "studio"))
    return tmp_path / "studio"


def app_for(tmp_path, **config):
    manager = CameraManager(tmp_path / "config.json")
    manager.load()
    manager.config.update(config)
    return manager, LanAccess(manager.config, manager.save)


# ----- the manifest ------------------------------------------------------------------
def test_the_manifest_is_the_same_in_the_repo_and_the_app():
    top = json.loads((ROOT / "suite-app.json").read_text(encoding="utf-8"))
    assert top == json.loads(suite.MANIFEST.read_text(encoding="utf-8"))
    assert top["id"] == "multicam" and top["kind"] == "app" and top["api"] == API_VERSION and top["updates"] == "self"
    assert "suite-app.json" in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "suite-app.json" in (ROOT / "packaging/multicam.spec").read_text(encoding="utf-8")


def test_updates_come_from_the_piprompter_only_on_a_pi_that_has_it(folder, monkeypatch):
    (folder / "apps").mkdir(parents=True)
    monkeypatch.setattr(suite, "machine", lambda: "pi")
    assert suite.manifest()["updates"] == "self"
    (folder / "apps" / "piprompter.json").write_text("{}")
    assert suite.manifest()["updates"] == "piprompter"
    monkeypatch.setattr(suite, "machine", lambda: "windows")
    assert suite.manifest()["updates"] == "self"


def test_shared_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("GORILLAGEAR_STUDIO_DIR")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(suite.Path, "home", lambda: tmp_path)
    for system, there in (("win32", "GorillaGear/Studio"), ("darwin", "Library/Application Support/GorillaGear/Studio"),
                          ("linux", ".local/share/gorillagear/studio")):
        monkeypatch.setattr(suite.sys, "platform", system)
        assert suite.shared_folder() == tmp_path / there


# ----- ping ----------------------------------------------------------------------------
async def test_ping_and_manifest(aiohttp_client, tmp_path, monkeypatch):
    manager, lan = app_for(tmp_path, lan_access=True, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    before = round(time.time() * 1000)
    ping = await (await client.get("/api/ping")).json()
    assert list(ping)[:4] == ["app", "version", "api", "pid"]           # what the PiPrompter has always read
    assert ping["app"] == "multicam-viewer" and ping["version"] == __version__ and ping["api"] == API_VERSION
    assert (ping["id"], ping["kind"], ping["suite"]) == ("multicam", "app", 1) and before <= ping["ts"] <= before + 60000
    assert ping["machine"] in ("windows", "mac", "pi", "linux")
    full = await (await client.get("/api/suite")).json()
    assert full["provides"] == {"record.all": 1, "switch.live": 1, "take.log": 1, "view.frame": 1}
    # another device, without the PIN: the same but for the process id, and nothing else is told
    for h in ({"X-Forwarded-For": "192.0.2.1"},):
        there = await client.get("/api/ping", headers=h)
        told = await there.json()
        assert there.status == 200 and set(ping) - set(told) == {"pid"}
        assert (await client.get("/api/suite", headers=h)).status == 401
        assert (await client.post("/api/login", json={"pin": "1357"}, headers=h)).status == 200
        assert "pid" in await (await client.get("/api/ping", headers=h)).json()
        client.session.cookie_jar.clear()
        manager.config["lan_access"] = False              # not open to the network: nothing at all
        assert (await client.get("/api/ping", headers=h)).status == 403


async def test_ping_says_when_a_camera_records(aiohttp_client, tmp_path):
    from multicam.cameras import CameraError
    manager, lan = app_for(tmp_path, lan_access=True, lan_pin="1357", cameras=[])
    cams = [manager._create({"id": f"s{n}", "name": f"Sim {n}", "driver": "simulated"}) for n in (0, 1)]
    client = await aiohttp_client(make_app(manager, lan=lan))
    another = {"X-Forwarded-For": "192.0.2.1"}

    async def busy(**headers):
        return (await (await client.get("/api/ping", headers=headers)).json())["busy"]
    for _ in range(100):
        if all(c.state.connected for c in cams):
            break
        await asyncio.sleep(0.05)
    assert await busy() == [] == await busy(**another)
    # from the moment it is asked for, while the camera still has to start
    let_go, really = asyncio.Event(), cams[0].set_recording

    async def slow(on):
        await let_go.wait()
        await really(on)
    cams[0].set_recording = slow
    start = asyncio.create_task(client.post("/api/cameras/s0/record", json={"on": True}))
    while not manager._commands:
        await asyncio.sleep(0.01)
    assert not cams[0].state.recording and await busy() == ["recording"]
    let_go.set()
    assert (await start).status == 200 and await busy() == ["recording"] == await busy(**another)
    # until the last one has stopped, also one started on the camera itself
    cams[1].rolling.said(True)
    await client.post("/api/cameras/s0/record", json={"on": False})
    assert await busy() == ["recording"]
    # a lost connection doesn't stop the camera; turning it off here ends the wait
    cams[1].state.connected = False
    cams[1].rolling.lost()
    ping = await (await client.get("/api/ping", headers=another)).json()
    assert ping["busy"] == ["recording"] == ping["unsure"]
    await client.post("/api/cameras/s1/enabled", json={"on": False})
    ping = await (await client.get("/api/ping")).json()
    assert ping["busy"] == [] and ping["unsure"] == ["recording"]       # nothing waits, and nobody is told that it stopped
    assert (await client.post("/api/cameras/s1/stopped")).status == 200
    assert (await (await client.get("/api/ping")).json())["unsure"] == []

    # a camera that wouldn't start holds nothing up
    async def refuses(on):
        raise CameraError("no card")
    cams[0].set_recording = refuses
    await client.post("/api/cameras/s0/record", json={"on": True})
    assert await busy() == []


# ----- the two files -------------------------------------------------------------------
def test_installed_and_running_files(folder):
    here = suite.Presence(["C:/Multicam é/Multicam Viewer.exe"])
    here.running(8080)
    entry = json.loads((folder / "apps/multicam.json").read_text(encoding="utf-8"))
    assert entry["launch"] == here.launch and entry["version"] == __version__ and entry["id"] == "multicam"
    assert json.loads((folder / "running/multicam.json").read_text()) == {"port": 8080, "pid": os.getpid()}
    (folder / "apps/multicam.json").write_text(json.dumps({**entry, "installed_at": "2026-01-01T00:00:00+00:00"}))
    here.running(8081)          # started again: still installed then
    assert json.loads((folder / "apps/multicam.json").read_text())["installed_at"].startswith("2026-01-01")
    here.closed()
    assert not (folder / "running/multicam.json").exists() and (folder / "apps/multicam.json").exists()
    # another copy's files are left alone
    (folder / "running/multicam.json").write_text('{"port": 1, "pid": 1}')
    here.closed()
    suite.Presence(["elsewhere.exe"]).uninstalled()
    suite.Presence(None).uninstalled()
    assert (folder / "running/multicam.json").exists() and (folder / "apps/multicam.json").exists()
    here.uninstalled()
    assert not (folder / "apps/multicam.json").exists()
    assert not list(folder.rglob("*.tmp"))


def test_a_copy_run_from_source_is_not_installed(folder, monkeypatch):
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    suite.this_copy().running(8080)
    assert not (folder / "apps").exists() and (folder / "running/multicam.json").exists()
    monkeypatch.setattr(suite.sys, "platform", "linux")
    monkeypatch.setenv("INVOCATION_ID", "x")
    assert suite.this_copy().launch == []
    monkeypatch.setattr(suite.sys, "frozen", True, raising=False)
    assert suite.this_copy().launch == [sys.executable]
    monkeypatch.setenv("MULTICAM_INSTANCE", "2")
    monkeypatch.delenv("GORILLAGEAR_STUDIO_DIR")
    assert suite.this_copy() is None


def test_a_folder_that_cannot_be_written_stops_nothing(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("GORILLAGEAR_STUDIO_DIR", str(tmp_path / "file"))
    here = suite.Presence(["x"])
    here.running(8080)
    here.closed()


async def test_a_real_start_and_stop(folder, tmp_path, unused_tcp_port):
    from aiohttp import ClientConnectionError, ClientSession
    start = [sys.executable, "-m", "multicam", "--config", str(tmp_path / "config.json"), "--port", str(unused_tcp_port)]
    file = folder / "running/multicam.json"
    for more in ([], ["--demo", "1"]):
        proc = subprocess.Popen(start + more, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            async with ClientSession() as http:
                for _ in range(300):            # a busy shared machine can take most of a minute to start Python
                    try:
                        await http.get(f"http://127.0.0.1:{unused_tcp_port}/api/ping")
                        break
                    except ClientConnectionError:
                        await asyncio.sleep(0.2)
                else:
                    raise AssertionError(f"the app never answered (it ended with {proc.poll()})")
            # The app answers a moment before it has written its note (window.start_site), so give the note that moment
            for _ in range(50):
                if more or file.exists():
                    break
                await asyncio.sleep(0.1)
            if more:
                await asyncio.sleep(0.5)
                assert not file.exists(), "a demo isn't the app"
            else:
                assert json.loads(file.read_text())["port"] == unused_tcp_port
        finally:
            proc.terminate()
            code = proc.wait(15)
        if sys.platform != "win32":
            assert not file.exists() and code == -signal.SIGTERM
        file.unlink(missing_ok=True)


async def test_the_window_code_writes_and_removes_it(folder, tmp_path, monkeypatch):
    from aiohttp import web
    monkeypatch.setattr(window, "HOME", tmp_path)
    monkeypatch.setattr(window, "RUNNING_FILE", tmp_path / "running.json")
    seen = {}

    async def shown(app, url):
        seen.update(json.loads((folder / "running/multicam.json").read_text()), url=url)
    monkeypatch.setattr(window, "browser_window", shown)
    monkeypatch.setattr(window, "wait_until_serving", lambda *a: asyncio.sleep(0, True))
    app = web.Application()
    app["desktop"], app["presence"] = {}, suite.Presence(["x"])
    await window._serve(app, "127.0.0.1", 0)
    assert seen["pid"] == os.getpid() and str(seen["port"]) in seen["url"]
    assert not (folder / "running/multicam.json").exists() and (folder / "apps/multicam.json").exists()


# ----- commands from another website ------------------------------------------------------
async def test_other_websites_cannot_command_multicam(aiohttp_client, tmp_path, monkeypatch):
    monkeypatch.setattr("multicam.lan.socket.gethostname", lambda: "autocue")
    manager, lan = app_for(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    port = client.port
    ws = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}

    async def tries(origin, host=None):
        h = {**({"Origin": origin} if origin is not None else {}), **({"Host": host} if host else {})}
        out = []
        for path in ("/api/switcher", "/api/lan", "/api/record_all"):
            r = await client.post(path, data=b'{"on": false}', headers={**h, "Content-Type": "text/plain"})
            out.append(r.status)
        r = await client.get("/ws", headers={**h, **ws})
        out.append(r.status)
        r.close()
        return out
    for bad in ("https://evil.example", "null", "", "http://127.0.0.1.evil.example", "http://192.168.1.50:8080"):
        assert set(await tries(bad)) == {403}, bad
    for ours in (None, f"http://127.0.0.1:{port}", "http://127.0.0.1:8000", "http://localhost:8000"):
        assert 403 not in await tries(ours), ours
    # the PiPrompter's page at the Pi's own name, on its other port
    manager.config["lan_access"] = True          # by that name it is a device like any other: it gets as far as the PIN
    assert set(await tries("http://autocue.local:8000", "autocue.local:8080")) == {401}
    assert set(await tries("http://localhost:8000", "autocue.local:8080")) == {403}
    # reading a page is as before: a browser keeps the answer from the other website itself
    assert (await client.get("/api/ping", headers={"Origin": "https://evil.example"})).status == 200


# ----- take files -----------------------------------------------------------------------
async def test_take_files_say_what_they_are(aiohttp_client, tmp_path):
    manager, lan = app_for(tmp_path)
    log = manager.takes
    take = log.start([{"id": "s1", "name": "Sim"}], ts=1700000000)
    log.add("switch", {**takes.stamp(1700000001), "camera_id": "s1"})
    log.stop(1700000002)
    file = log.folder / f"{take['id']}.json"
    saved = json.loads(file.read_text())
    assert list(saved)[:2] == ["format", "version"] and (saved["format"], saved["version"]) == ("take", 1)
    assert saved["events"][0]["kind"] == "switch" and {"at", "ts"} <= set(saved["events"][0])
    # from before: no format, and read as ever
    old = {k: v for k, v in saved.items() if k not in ("format", "version")} | {"id": "20200101-000000"}
    (log.folder / "20200101-000000.json").write_text(json.dumps(old))
    newer = log.folder / "20190101-000000.json"
    newer.write_text('{"format": "take", "version": 2, "id": "20190101-000000", "all": "different"}')
    text = newer.read_text()
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/takes/20200101-000000.json")).status == 200
    listed = {t["id"]: t for t in (await (await client.get("/api/takes")).json())["takes"]}
    assert listed["20200101-000000"]["switches"] == 1 and listed["20190101-000000"]["error"] == takes.NEWER
    for path in (".json", ".csv", "/cameras"):
        r = await client.get(f"/api/takes/20190101-000000{path}")
        assert r.status == 409 and takes.NEWER in await r.text()
    # tidying up removes the oldest of ours, and never one it can't read
    log.keep = 1
    log._prune()
    assert not (log.folder / "20200101-000000.json").exists() and newer.read_text() == text


def test_cut_log_is_the_word():
    for name in ("index.html", "app.js"):
        assert "switch log" not in (ROOT / "multicam/web" / name).read_text(encoding="utf-8").lower()


# ----- how it starts ------------------------------------------------------------------------
@pytest.mark.parametrize("args, full, mode", [(["--window"], False, False), (["--fullscreen"], True, True), ([], None, None)])
def test_start_options(tmp_path, monkeypatch, args, full, mode):
    from multicam import __main__ as m
    seen = {}
    monkeypatch.setattr(sys, "argv", ["multicam", "--demo", "1", *args])
    held = iter([False, True])            # another copy runs at first, and has quit by the second try
    monkeypatch.setattr(m, "hold_mutex", lambda: next(held))
    monkeypatch.setattr(m, "show_running_app", lambda port, fullscreen=None: seen.__setitem__("mode", fullscreen))
    monkeypatch.setattr(m, "run_in_window", lambda app, *a: seen.__setitem__("full", app["start_fullscreen"]))
    monkeypatch.setattr(m, "run_server", lambda app, *a: seen.__setitem__("served", True))
    m.main()
    assert seen.get("full") is full and seen.get("mode") is mode and bool(seen.get("served")) == (not args)


async def test_a_second_start_can_ask_for_full_screen(aiohttp_client, tmp_path):
    manager, lan = app_for(tmp_path)
    app = make_app(manager, lan=lan)
    client = await aiohttp_client(app)
    assert await (await client.get("/api/window/fullscreen")).json() == {"ok": True, "window": False, "on": False}
    now = {"on": False}

    async def show():
        return True

    async def fullscreen(on):
        now["on"] = now["on"] if on is None else on
        return now["on"]
    app["desktop"].update(show=show, fullscreen=fullscreen)
    await client.post("/api/window/show", data=b"")                       # an older second start
    assert now["on"] is False
    for on in (True, False):
        assert (await (await client.post("/api/window/show", json={"fullscreen": on})).json())["shown"] and now["on"] is on
    assert (await (await client.post("/api/window/fullscreen", json={"on": True})).json())["on"] is True
    assert (await (await client.get("/api/window/fullscreen")).json()) == {"ok": True, "window": True, "on": True}
    manager.config.update(lan_access=True, lan_pin="1357")
    h = {"X-Forwarded-For": "192.0.2.1"}
    await client.post("/api/login", json={"pin": "1357"}, headers=h)
    assert (await client.post("/api/window/fullscreen", json={"on": False}, headers=h)).status == 403 and now["on"]


@pytest.mark.skipif(sys.platform == "win32", reason="the Pi's script")
@pytest.mark.parametrize("args, kiosk", [([], True), (["--fullscreen"], False), (["--window"], False)])
def test_the_pis_kiosk_script(tmp_path, args, kiosk):
    for name, text in (("chromium", 'echo "$@"'), ("curl", "exit 0"), ("unclutter", "exit 0")):
        (tmp_path / name).write_text(f"#!/bin/sh\n{text}\n")
        (tmp_path / name).chmod(0o755)
    out = subprocess.run(["bash", str(ROOT / "scripts/kiosk.sh"), *args], capture_output=True, text=True,
                         env={"PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str(tmp_path)}).stdout
    assert ("--kiosk" in out) is kiosk and "--app=http://127.0.0.1:8080/" in out and ("--user-data-dir" in out) is not kiosk
    assert ("/?kiosk" in out) is kiosk and ("--start-fullscreen" in out) is (args == ["--fullscreen"])


# ----- names that aren't ours, and guessing the PIN ---------------------------------------------
async def test_a_website_that_points_its_name_here_is_refused(aiohttp_client, tmp_path, monkeypatch):
    from multicam import lan as lan_module
    monkeypatch.setattr(lan_module.socket, "gethostname", lambda: "AutoCue")
    manager, lan = app_for(tmp_path, lan_access=True, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    # its page and its commands: same host name in Origin and Host, from 127.0.0.1
    for name in ("evil.example", "evil.example:8080", "autocue.evil.example", "localhost.evil.example", "a b", "127.0.0.1.nip.io"):
        for ask in (client.get("/api/state", headers={"Host": name}), client.get("/", headers={"Host": name}),
                    client.get("/api/ping", headers={"Host": name}),
                    client.post("/api/record_all", json={"on": True}, headers={"Host": name, "Origin": f"http://{name}",
                                                                              "X-Forwarded-Host": name})):
            assert (await ask).status in (400, 421), name
    assert not any(c.state.recording for c in manager.cameras)
    # the computer itself, by the names only it has
    for name in ("127.0.0.1:8080", "localhost:8080", "[::1]:8080", "LOCALHOST"):
        assert (await client.get("/api/state", headers={"Host": name})).status == 200, name
    # its names on the network: answered, but like any other device
    for name in ("autocue", "autocue.local:8080", "AUTOCUE.lan", "192.168.1.77:8080", "[fd00::5]:8080"):
        assert (await client.get("/api/ping", headers={"Host": name})).status == 200, name
        assert (await client.get("/api/state", headers={"Host": name})).status == 401, name
    manager.config["allowed_hosts"] = ["My-Pi.tail1.ts.net"]
    assert (await client.get("/api/ping", headers={"Host": "my-pi.tail1.ts.net"})).status == 200
    assert (await client.get("/api/state", headers={"Host": "my-pi.tail1.ts.net"})).status == 401


async def test_guessing_the_pin_from_many_addresses(tmp_path, monkeypatch, aiohttp_client):
    from multicam import lan as lan_module
    now = {"t": 1000.0}
    monkeypatch.setattr(lan_module.time, "monotonic", lambda: now["t"])
    manager, lan = app_for(tmp_path, lan_access=True, lan_pin="1357")
    for n in range(19):
        assert lan.try_pin(f"10.0.0.{n}", "0000") == "That PIN isn't right"
    assert lan.try_pin("10.0.1.1", "1357") is None, "19 wrong ones lock nobody out"
    assert lan.locked_for() == 0
    lan.try_pin("10.0.0.99", "0000")
    assert lan.locked_for() == 600 and lan.state()["locked"] == 600
    assert "10 min" in lan.try_pin("10.0.2.2", "1357"), "not even the right one"
    now["t"] += 599
    assert lan.try_pin("10.0.2.2", "1357")
    now["t"] += 2
    assert lan.try_pin("10.0.2.2", "1357") is None
    # slowly: not more than 20 in any 10 minutes
    for n in range(40):
        now["t"] += 40
        assert lan.try_pin(f"10.0.3.{n}", "0000") == "That PIN isn't right"
    # a new PIN ends the wait
    for n in range(20):
        lan.try_pin(f"10.0.4.{n}", "0000")
    assert lan.locked_for()
    lan.set_pin("246810", "246810")
    assert not lan.locked_for() and lan.try_pin("10.0.4.1", "246810") is None


async def test_the_lock_is_said_and_signed_in_devices_carry_on(tmp_path, aiohttp_client):
    manager, lan = app_for(tmp_path, lan_access=True, lan_pin="1357")
    client = await aiohttp_client(make_app(manager, lan=lan))
    said = []
    manager.add_listener(said.append)
    phone = {"X-Forwarded-For": "192.0.2.1"}
    assert (await client.post("/api/login", json={"pin": "1357"}, headers=phone)).status == 200
    for n in range(19):
        lan.try_pin(f"10.0.0.{n}", "0000")
    assert (await client.post("/api/login", json={"pin": "0"}, headers=phone)).status == 403
    assert (await client.post("/api/login", json={"pin": "1357"}, headers=phone)).status == 403
    assert [m["type"] for m in said].count("pin_locked") == 1
    assert (await client.get("/api/state", headers=phone)).status == 200
    assert (await client.get("/api/state")).status == 200


# ----- the shared files' lock: the other app is a program of its own, written from the contract and not from suite.py -----
OTHER_APP = """
import os, sys, time
f = open(sys.argv[1], "a+b")
if os.name == "nt":
    import msvcrt
    f.seek(0)
    take = lambda: msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    take = lambda: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
try:
    take()
except OSError:
    print("busy", flush=True)
    sys.exit()
print("got it", flush=True)
sys.stdin.readline()
"""


def other_app(lock: Path) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", OTHER_APP, str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


@pytest.mark.parametrize("change", ["installed", "running", "closed", "uninstalled"])
def test_every_change_waits_for_the_other_app(folder, change):
    import threading

    here = suite.Presence(["x"])
    if change in ("closed", "uninstalled"):
        here.running(8080)
    file = here.running_file if change in ("running", "closed") else here.installed_file
    file.parent.mkdir(parents=True, exist_ok=True)
    before = file.read_bytes() if file.exists() else None
    other = other_app(file.with_name(file.name + ".lock"))
    assert other.stdout.readline().strip() == "got it"
    work = threading.Thread(target=getattr(here, change), args=(8080,) if change == "running" else ())
    work.start()
    time.sleep(0.5)
    assert work.is_alive() and (file.read_bytes() if file.exists() else None) == before, "it waits, and changes nothing"
    other.communicate("done\n", timeout=10)
    work.join(5)
    assert not work.is_alive() and file.exists() == (change in ("installed", "running"))


def test_the_other_app_waits_for_multicam(folder):
    file = folder / "apps" / "multicam.json"
    with suite.locked(file):
        assert other_app(file.with_name("multicam.json.lock")).communicate(timeout=10)[0].strip() == "busy"
        with pytest.raises(TimeoutError):
            with suite.locked(file, wait=0.1):
                pass
    assert other_app(file.with_name("multicam.json.lock")).communicate("\n", timeout=10)[0].strip() == "got it"


def test_a_lock_that_is_never_released_doesnt_stop_multicam(folder, monkeypatch, caplog):
    monkeypatch.setattr(suite, "LOCK_WAIT", 0.2)
    here = suite.Presence(["x"])
    here.installed_file.parent.mkdir(parents=True)
    other = other_app(here.installed_file.with_name("multicam.json.lock"))
    assert other.stdout.readline().strip() == "got it"
    here.running(8080)
    assert not here.installed_file.exists() and here.running_file.exists() and "locked" in caplog.text
    other.kill()                         # a lock ends with its program
    other.communicate(timeout=10)
    here.installed()
    assert here.installed_file.exists()


# ----- Studio as the front door --------------------------------------------------------
@pytest.mark.parametrize("open_to_all", [True, False])
async def test_the_way_back_to_studio(tmp_path, folder, aiohttp_client, open_to_all):
    """While Studio runs here its address is the one phones are given, and a press on Home brings its window forward."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    shown = []

    async def ping(_request):
        return web.json_response({"id": "hub", "open": open_to_all})

    async def show(_request):
        shown.append(1)
        return web.json_response({})
    hub = web.Application()
    hub.router.add_get("/api/ping", ping)
    hub.router.add_post("/api/window/show", show)
    manager, lan = app_for(tmp_path, lan_access=True)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert await (await client.get("/api/studio")).json() == {"port": 0, "shown": False}
    async with TestServer(hub, host="127.0.0.1") as running:
        (folder / "running").mkdir(parents=True, exist_ok=True)
        (folder / "running/hub.json").write_text(json.dumps({"port": running.port, "pid": 1}), encoding="utf-8")
        assert await (await client.get("/api/studio")).json() == {"port": running.port, "shown": False} and not shown
        assert (await (await client.post("/api/studio", json={})).json())["shown"] is True and shown
        doors = (await (await client.get("/api/lan")).json())["studio_urls"]
        assert all(u.endswith(f":{running.port}/") for u in doors) and len(doors) == (len(lan.urls()) if open_to_all else 0)
    assert await (await client.get("/api/studio")).json() == {"port": 0, "shown": False}      # closed since


# ----- a section of Studio's own page ------------------------------------------------
async def test_it_closes_for_studio_but_never_while_recording(tmp_path, aiohttp_client, monkeypatch):
    manager, lan = app_for(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    recording = ["recording"]
    monkeypatch.setattr(manager, "busy", lambda: recording)
    assert await (await client.get("/api/quit")).json() == {"busy": "recording"}
    assert (await client.post("/api/quit", json={})).status == 409
    recording.clear()
    assert (await client.post("/api/quit", json={}, headers={"Origin": "http://evil.example"})).status == 403
    async with client.ws_connect("/ws", headers={"Origin": str(client.make_url("/")).rstrip("/")}) as page:      # a phone looks on
        await page.receive_json()
        assert (await (await client.post("/api/quit", json={"gently": True})).json())["busy"] == "in use"
    assert not client.app["quit"].is_set()
    assert (await client.post("/api/quit", json={})).status == 200
    await asyncio.wait_for(client.app["quit"].wait(), 3)


def test_studio_may_show_it_in_its_page():
    assert suite.manifest()["window"]["none"] is True
    page = (ROOT / "multicam/web/index.html").read_text(encoding="utf-8")
    assert page.index("/static/in-studio.js") < min(page.index(f"/static/{n}.js") for n in ("practice", "app", "pad"))


def test_studio_updates_a_copy_that_came_with_it(folder):
    (folder / "apps").mkdir(parents=True)
    (folder / "apps" / "hub.json").write_text('{"holds": ["piprompter"]}')
    assert not suite.held_by_studio()
    (folder / "apps" / "hub.json").write_text('{"holds": ["piprompter", "multicam"]}')
    assert suite.held_by_studio() and suite.manifest()["updates"] == "hub"


# ----- how loud the prompter's microphone is, for the cameras' page ----------------------------------
@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(suite, "_sound", {"at": 0.0, "said": None, "asking": None})
    monkeypatch.setattr(suite, "SOUND_KEPT", -1.0)


def a_prompter(folder, port):
    (folder / "running").mkdir(parents=True, exist_ok=True)
    (folder / "running" / "piprompter.json").write_text(json.dumps({"port": port}))


async def test_the_sound_is_the_prompters_own_meter(folder, quiet, tmp_path, aiohttp_client, aiohttp_server):
    """Several pages asking at once are one question, and no more of the answer is passed on than the meter needs."""
    asked = []

    async def level(_request):
        asked.append(1)
        await asyncio.sleep(0.05)
        return web.json_response({"now": -21.5, "peak": -12, "clipping": False, "open": True, "missing": False, "state": "Working", "path": "/home/me"})
    app = web.Application()
    app.router.add_get("/level", level)
    a_prompter(folder, (await aiohttp_server(app)).port)
    manager, lan = app_for(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    said = await (await client.get("/api/sound")).json()
    assert said == {"sound": {"now": -21.5, "peak": -12, "clipping": False, "open": True, "missing": False, "state": "Working"}}
    asked.clear()
    three = await asyncio.gather(suite.sound(), suite.sound(), suite.sound())
    assert len(asked) == 1 and three[0] == three[1] == three[2] and three[0]["now"] == -21.5


@pytest.mark.parametrize("answer", [{"now": "loud", "peak": -3}, [], "no"])
async def test_no_sound_without_a_prompter_that_says(folder, quiet, aiohttp_server, answer):
    assert await suite.sound() is None                       # none was ever here
    a_prompter(folder, 1)
    assert await suite.sound() is None                       # it has gone
    app = web.Application()
    app.router.add_get("/level", lambda _r: web.json_response(answer))
    a_prompter(folder, (await aiohttp_server(app)).port)
    assert await suite.sound() is None                       # something else is there


async def test_the_microphone_is_passed_on_as_it_comes(folder, quiet, tmp_path, aiohttp_client, aiohttp_server):
    """For the page's headphones: the prompter's own sound, each piece at once, and the prompter's end is let go when the page has gone."""
    more, gone = asyncio.Event(), asyncio.Event()

    async def listen(request):
        resp = web.StreamResponse(headers={"X-Rate": "16000"})
        await resp.prepare(request)
        await resp.write(b"ab")
        await more.wait()
        try:
            while True:
                await resp.write(b"cd")
                await asyncio.sleep(0.02)
        except (ConnectionError, asyncio.CancelledError):
            gone.set()
        return resp
    manager, lan = app_for(tmp_path)
    client = await aiohttp_client(make_app(manager, lan=lan))
    assert (await client.get("/api/sound/listen")).status == 404             # no prompter here
    app = web.Application()
    app.router.add_get("/listen.pcm", listen)
    a_prompter(folder, (await aiohttp_server(app)).port)
    r = await client.get("/api/sound/listen")
    assert r.status == 200 and r.headers["X-Rate"] == "16000"
    assert await asyncio.wait_for(r.content.readany(), 3) == b"ab"
    more.set()
    assert (await asyncio.wait_for(r.content.readany(), 3)).startswith(b"cd")
    r.close()
    await asyncio.wait_for(gone.wait(), 5)


async def test_a_demo_asks_no_microphone(folder, quiet, aiohttp_client, monkeypatch):
    async def never():
        raise AssertionError("a demo opened the microphone")
    monkeypatch.setattr(suite, "sound", never)

    async def never_live():
        raise AssertionError("a demo listened")
        yield
    monkeypatch.setattr(suite, "listen", never_live)
    client = await aiohttp_client(make_app(CameraManager(None)))
    assert await (await client.get("/api/sound")).json() == {"sound": None}
    assert (await client.get("/api/sound/listen")).status == 404
