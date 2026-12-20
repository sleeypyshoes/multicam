"""Self-update: version numbers, release zips, the folder swap, a fake GitHub, relay box updates (v0.8)."""
import asyncio
import hashlib
import io
import json
import socket
import zipfile
from pathlib import Path

import pytest
from aiohttp import web

from multicam import __version__, selfupdate, updater
from multicam.cameras.relay import RelayCamera
from multicam.manager import CameraManager
from multicam.server import make_app, on_local_network

from test_relay import _serve, install_fake_gphoto2


def release_zip(version="9.9.9", extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("multicam-viewer/multicam/__init__.py", f'__version__ = "{version}"\n')
        z.writestr("multicam-viewer/multicam/app.py", "print('new')\n")
        z.writestr("multicam-viewer/start-windows.bat", "@echo new\r\n")
        z.writestr("multicam-viewer/README.md", "new readme")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def fake_install(root: Path, version="0.8.0") -> Path:
    app = root / "multicam-viewer"
    (app / "multicam").mkdir(parents=True)
    (app / "multicam" / "__init__.py").write_text(f'__version__ = "{version}"\n')
    (app / "multicam" / "old_only.py").write_text("old")
    (app / "start-windows.bat").write_text("@echo old\r\n")
    (app / "README.md").write_text("old readme")
    (app / ".venv").mkdir()
    (app / ".venv" / "keep").write_text("venv")
    (app / "my notes.txt").write_text("the user's")
    return app


# ----- versions ---------------------------------------------------------------------
def test_versions():
    assert selfupdate.parse_version("v0.8.1") == (0, 8, 1, 1)
    assert selfupdate.parse_version("0.8") == (0, 8, 0, 1)
    assert selfupdate.is_newer("v0.8.0", "0.7.2")
    assert selfupdate.is_newer("0.10.0", "0.9.9")          # not compared as text
    assert not selfupdate.is_newer("0.8.0", "0.8.0")
    assert not selfupdate.is_newer("0.7.9", "0.8.0")
    assert not selfupdate.is_newer("0.8.0-beta", "0.8.0")
    assert selfupdate.is_newer("0.8.0", "0.8.0-beta")
    assert not selfupdate.is_newer("latest", "0.8.0")


# ----- zips ---------------------------------------------------------------------------
def test_zip_checks(tmp_path):
    data = release_zip("1.2.3")
    assert selfupdate.zip_version(data) == "1.2.3"
    out = selfupdate.safe_extract(data, tmp_path / "x")
    assert (out / "multicam" / "app.py").read_text() == "print('new')\n"
    with pytest.raises(selfupdate.UpdateError, match="unsafe"):
        selfupdate.safe_extract(release_zip(extra={"multicam-viewer/../evil.txt": "x"}), tmp_path / "y")
    with pytest.raises(selfupdate.UpdateError, match="outside"):
        selfupdate.safe_extract(release_zip(extra={"other/file.txt": "x"}), tmp_path / "z")
    with pytest.raises(selfupdate.UpdateError, match="not a zip"):
        selfupdate.zip_version(b"<html>rate limited</html>")
    with pytest.raises(selfupdate.UpdateError, match="isn't a Multicam release"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("something/else.txt", "x")
        selfupdate.zip_version(buf.getvalue())


def test_build_zip_from_an_installed_copy(tmp_path):
    app = fake_install(tmp_path)
    (app / "multicam" / "__pycache__").mkdir()
    (app / "multicam" / "__pycache__" / "x.pyc").write_bytes(b"x")
    data = selfupdate.build_zip(app)
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "multicam-viewer/multicam/__init__.py" in names
    assert not any(".venv" in n or "__pycache__" in n for n in names)
    assert selfupdate.zip_version(data) == "0.8.0"


# ----- the swap -------------------------------------------------------------------------
def test_swap_and_roll_back(tmp_path):
    app = fake_install(tmp_path)
    new = selfupdate.safe_extract(release_zip("0.9.0"), tmp_path / "staged")
    backup = tmp_path / "backup"
    names = selfupdate.swap_in(app, new, backup)
    assert names == ["README.md", "multicam", "start-windows.bat"]
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.9.0"\n'
    assert not (app / "multicam" / "old_only.py").exists()           # the whole package is replaced
    assert (app / ".venv" / "keep").exists() and (app / "my notes.txt").exists()   # left alone
    assert (backup / "multicam" / "old_only.py").exists()
    selfupdate.roll_back(app, backup)
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.8.0"\n'
    assert (app / "multicam" / "old_only.py").exists() and (app / "README.md").read_text() == "old readme"
    assert (app / ".venv" / "keep").exists()


def test_swap_failing_half_way_is_undone(tmp_path, monkeypatch):
    app = fake_install(tmp_path)
    new = selfupdate.safe_extract(release_zip("0.9.0"), tmp_path / "staged")
    real, calls = selfupdate._move, []

    def flaky(src, dst, tries=20):
        calls.append(src)
        if len(calls) == 4:   # README swapped, multicam moved to backup, then the new one fails
            raise PermissionError("in use")
        real(src, dst, tries=1)

    monkeypatch.setattr(selfupdate, "_move", flaky)
    with pytest.raises(PermissionError):
        selfupdate.swap_in(app, new, tmp_path / "backup")
    monkeypatch.setattr(selfupdate, "_move", real)
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.8.0"\n'
    assert (app / "README.md").read_text() == "old readme"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stage(tmp_path, app, version="0.9.0", port=None):
    upd = tmp_path / "home" / "update"
    staged = selfupdate.safe_extract(release_zip(version), upd / "staged")
    pending = upd / "pending.json"
    pending.write_text(json.dumps({"version": version, "from": "0.8.0", "staged": str(staged),
                                   "app_dir": str(app), "port": port or free_port()}))
    return pending


def test_apply_pending_starts_the_new_version(tmp_path, monkeypatch):
    app = fake_install(tmp_path)
    pending = stage(tmp_path, app)
    started = []
    monkeypatch.setattr(selfupdate, "_running_version", lambda port: "0.9.0" if started else None)
    out = selfupdate.apply_pending(pending, start=started.append, say=lambda m: None)
    assert out["ok"] and started == [app] and not pending.exists()
    assert (app / "multicam" / "__init__.py").read_text().count("0.9.0")
    assert json.loads((pending.parent / "last.json").read_text())["ok"]
    assert (pending.parent / "backup" / "version.txt").read_text() == "0.8.0"


def test_apply_pending_rolls_back_if_the_new_version_never_answers(tmp_path, monkeypatch):
    app = fake_install(tmp_path)
    pending = stage(tmp_path, app)
    started = []
    monkeypatch.setattr(selfupdate, "_running_version", lambda port: None)
    out = selfupdate.apply_pending(pending, wait_start=1, start=started.append, say=lambda m: None)
    assert not out["ok"] and out["rolled_back"] and started == [app, app]   # new, then the old again
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.8.0"\n'
    last = json.loads((pending.parent / "last.json").read_text())
    assert "was put back" in last["error"]


def test_apply_pending_never_swaps_under_a_running_app(tmp_path):
    app = fake_install(tmp_path)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        pending = stage(tmp_path, app, port=busy.getsockname()[1])
        out = selfupdate.apply_pending(pending, wait_quit=0.5, start=lambda a: None, say=lambda m: None)
    assert not out["ok"] and pending.exists()       # kept for the next start
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.8.0"\n'


# ----- a fake GitHub ----------------------------------------------------------------------
async def fake_github(port, zip_bytes, tag="v9.9.9", sha=None, size=None):
    async def latest(request):
        base = f"http://127.0.0.1:{port}"
        assets = [{"name": "multicam-viewer-v9.9.9.zip", "size": size or len(zip_bytes),
                   "browser_download_url": f"{base}/dl/multicam-viewer-v9.9.9.zip"},
                  {"name": "multicam-viewer-v9.9.9.zip.sha256", "size": 90,
                   "browser_download_url": f"{base}/dl/multicam-viewer-v9.9.9.zip.sha256"}]
        assert request.headers["User-Agent"]
        return web.json_response({"tag_name": tag, "html_url": f"{base}/release", "assets": assets})

    async def dl(request):
        if request.match_info["name"].endswith(".sha256"):
            digest = sha or hashlib.sha256(zip_bytes).hexdigest()
            return web.Response(text=f"{digest}  multicam-viewer-v9.9.9.zip\n")
        return web.Response(body=zip_bytes)

    app = web.Application()
    app.router.add_get("/repos/me/multicam/releases/latest", latest)
    app.router.add_get("/dl/{name}", dl)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


def make_updater(tmp_path, port, monkeypatch, current="0.8.0"):
    app = fake_install(tmp_path / "install", current)
    monkeypatch.setattr(updater.sys, "platform", "win32")
    events = []
    up = updater.Updater({"update_repo": "me/multicam"}, tmp_path / "home", port=8080, app_dir=app,
                         api=f"http://127.0.0.1:{port}", current=current, emit=events.append)
    return up, app, events


async def test_check_and_download_from_a_fake_github(tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"))
    up, app, events = make_updater(tmp_path, unused_tcp_port, monkeypatch)
    try:
        st = await up.check()
        assert st["available"] and st["latest"] == "9.9.9" and st["can_apply"]
        assert events[-1]["type"] == "update"
        st = await up.download()
        assert st["status"] == "ready", st["error"]
        pending = json.loads((tmp_path / "home" / "update" / "pending.json").read_text())
        assert pending["version"] == "9.9.9" and pending["app_dir"] == str(app) and pending["from"] == "0.8.0"
        assert Path(pending["staged"], "multicam", "app.py").is_file()
        assert (tmp_path / "home" / "update" / "apply_update.py").read_text() == \
            Path(selfupdate.__file__).read_text()
        assert (app / "multicam" / "old_only.py").exists()   # nothing in the app folder changed yet
        # The next check knows the update is already waiting
        assert (await up.check())["status"] == "ready"
    finally:
        await runner.cleanup()


async def test_download_refused_on_a_bad_checksum_or_size(tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), sha="0" * 64)
    up, app, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch)
    try:
        await up.check()
        st = await up.download()
        assert st["status"] == "error" and "checksum" in st["error"]
        assert not (tmp_path / "home" / "update" / "pending.json").exists()
    finally:
        await runner.cleanup()
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), size=999999)
    try:
        await up.check()
        st = await up.download()
        assert st["status"] == "error" and "incomplete" in st["error"]
    finally:
        await runner.cleanup()


async def test_no_update_offered_for_the_same_or_older_version(tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("0.8.0"), tag="v0.8.0")
    up, _, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch)
    try:
        assert not (await up.check())["available"]
        with pytest.raises(selfupdate.UpdateError):
            await up.download()
    finally:
        await runner.cleanup()


async def test_a_git_checkout_never_updates_itself(tmp_path, monkeypatch):
    up, app, _ = make_updater(tmp_path, 9, monkeypatch)
    assert up.can_apply
    (app / ".git").mkdir()
    assert not up.can_apply


def test_pick_assets():
    rel = updater.pick_assets({"tag_name": "v1.0.0", "html_url": "u", "assets": [
        {"name": "notes.txt"}, {"name": "multicam-viewer-v1.0.0.zip", "size": 5, "browser_download_url": "z"},
        {"name": "multicam-viewer-v1.0.0.zip.sha256", "browser_download_url": "s"}]})
    assert rel == {"version": "1.0.0", "url": "u", "zip": "z", "size": 5, "sha256_url": "s"}
    with pytest.raises(selfupdate.UpdateError):
        updater.pick_assets({"tag_name": "nightly", "assets": []})


async def test_update_api(aiohttp_client, tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"))
    manager = CameraManager(tmp_path / "home" / "config.json")
    manager.load()
    up, app, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch)
    manager.updater = up
    up.emit = manager.emit
    client = await aiohttp_client(make_app(manager))
    try:
        assert manager.snapshot()["update"]["repo"] == "me/multicam"
        r = await client.post("/api/update/check")
        assert (await r.json())["update"]["available"]
        r = await client.post("/api/update/download")
        assert (await r.json())["update"]["status"] == "ready"
    finally:
        await runner.cleanup()


def test_default_update_repo():
    assert CameraManager(None).config["update_repo"] == "sleeypyshoes/multicam"


# ----- relay boxes -----------------------------------------------------------------------
def test_local_network_only():
    for ok in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.3.4", "::1", "fe80::1", "::ffff:192.168.1.9"):
        assert on_local_network(ok), ok
    for bad in ("8.8.8.8", "81.2.69.160", "2a00:1450::1", "", None, "nonsense"):
        assert not on_local_network(bad), bad


def test_box_install_and_trial(tmp_path):
    app = fake_install(tmp_path)
    data = release_zip("0.9.0")
    state = tmp_path / "update.json"
    with pytest.raises(selfupdate.UpdateError, match="checksum"):
        selfupdate.install_box_update(data, "0" * 64, app, "0.8.0", tmp_path / "work", state)
    assert (app / "multicam" / "old_only.py").exists()
    v = selfupdate.install_box_update(data, hashlib.sha256(data).hexdigest(), app, "0.8.0", tmp_path / "work", state)
    assert v == "0.9.0" and (app / ".venv" / "keep").exists()
    assert json.loads(state.read_text())["status"] == "trial"
    # It keeps failing to come up: after three tries the old version is put back
    for _ in range(selfupdate.TRIAL_TRIES):
        selfupdate.box_trial_start(state, app)
    with pytest.raises(SystemExit):
        selfupdate.box_trial_start(state, app)
    assert json.loads(state.read_text())["status"] == "rolled_back"
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.8.0"\n'


def test_box_trial_ok_keeps_it(tmp_path):
    app = fake_install(tmp_path)
    data = release_zip("0.9.0")
    state = tmp_path / "update.json"
    selfupdate.install_box_update(data, hashlib.sha256(data).hexdigest(), app, "0.8.0", tmp_path / "work", state)
    selfupdate.box_trial_start(state, app)
    selfupdate.box_trial_ok(state)
    for _ in range(5):
        selfupdate.box_trial_start(state, app)       # later restarts are normal ones
    assert json.loads(state.read_text())["status"] == "ok"
    assert (app / "multicam" / "__init__.py").read_text() == '__version__ = "0.9.0"\n'


async def test_monitor_updates_a_relay_box(tmp_path, monkeypatch, unused_tcp_port):
    install_fake_gphoto2(monkeypatch)
    box_app = fake_install(tmp_path, "0.7.2")
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    restarted = []
    app = make_app(box, box={"app_dir": str(box_app), "work_dir": tmp_path / "work",
                             "state_file": tmp_path / "update.json", "restart": lambda: restarted.append(1)})
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await asyncio.wait_for(_until(lambda: cam.state.connected), 8)
        data = selfupdate.build_zip(Path(selfupdate.__file__).resolve().parent.parent)
        assert await cam.update_box(data, __version__, wait=5) == __version__
        assert f'"{__version__}"' in (box_app / "multicam" / "__init__.py").read_text()
        assert (box_app / ".venv" / "keep").exists()
        await asyncio.sleep(1.2)
        assert restarted == [1]
        # A damaged upload is refused and changes nothing
        with pytest.raises(Exception, match="intact"):
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(f"http://127.0.0.1:{unused_tcp_port}/api/box/update", data=b"junk",
                                  headers={"X-Sha256": "0" * 64}) as r:
                    raise Exception((await r.json())["error"])
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_update_box_against_an_old_box(unused_tcp_port, monkeypatch):
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)     # no box= : behaves like a box from before v0.8
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await asyncio.wait_for(_until(lambda: cam.state.connected), 8)
        with pytest.raises(Exception, match="older than v0.8"):
            await cam.update_box(b"zip", __version__, wait=1)
    finally:
        await cam.stop()
        await runner.cleanup()


async def _until(cond):
    while not cond():
        await asyncio.sleep(0.05)
