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


def test_build_zip_from_a_pip_install_takes_only_the_app(tmp_path):
    """On the Pi the app is in site-packages: all of it went to the box once, 41 MB where 24 are allowed."""
    site = tmp_path / "site-packages"
    for name in ("multicam/__init__.py", "multicam/web/app.js", "av.libs/libx265.so", "aiohttp/web.py", "docs/other.md",
                 "multicam_viewer-0.8.0.dist-info/METADATA"):
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text('__version__ = "0.8.0"\n')
    data = selfupdate.build_zip(site)
    assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == [
        "multicam-viewer/multicam/__init__.py", "multicam-viewer/multicam/web/app.js"]
    # A box takes it, and keeps what isn't in it
    app = fake_install(tmp_path)
    selfupdate.swap_in(app, selfupdate.safe_extract(data, tmp_path / "staged"), tmp_path / "backup")
    assert (app / "multicam" / "web" / "app.js").exists() and (app / ".venv" / "keep").exists()
    assert (app / "README.md").read_text() == "old readme"


def test_what_a_box_is_sent_fits_and_has_no_strays():
    from multicam.server import MAX_UPLOAD, own_release_zip
    data = own_release_zip()
    tops = {n.split("/")[1] for n in zipfile.ZipFile(io.BytesIO(data)).namelist()}
    assert len(data) < MAX_UPLOAD / 4 and tops <= selfupdate.RELEASE_NAMES


async def test_update_box_says_why_when_it_is_too_big(unused_tcp_port, monkeypatch):
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    monkeypatch.setattr("multicam.server.MAX_UPLOAD", 1000)
    runner = web.AppRunner(make_app(box, box={"app_dir": "."}))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await asyncio.wait_for(_until(lambda: cam.state.connected), 8)
        with pytest.raises(Exception, match="too big for the box"):
            await cam.update_box(b"x" * 5000, __version__, wait=1)
    finally:
        await cam.stop()
        await runner.cleanup()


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
SETUP = b"MZ" + b"fake installer " * 100
SETUP_NAME = "MulticamViewer-Setup-9.9.9.exe"


async def fake_github(port, zip_bytes, tag="v9.9.9", sha=None, size=None, installer=None, installer_sha=None,
                      installer_sha_file=True):
    async def latest(request):
        base = f"http://127.0.0.1:{port}"
        assets = [{"name": "multicam-viewer-v9.9.9.zip", "size": size or len(zip_bytes),
                   "browser_download_url": f"{base}/dl/multicam-viewer-v9.9.9.zip"},
                  {"name": "multicam-viewer-v9.9.9.zip.sha256", "size": 90,
                   "browser_download_url": f"{base}/dl/multicam-viewer-v9.9.9.zip.sha256"},
                  {"name": "MulticamViewer-portable-9.9.9.zip", "size": 5,
                   "browser_download_url": f"{base}/dl/portable.zip"}]
        if installer is not None:
            assets.append({"name": SETUP_NAME, "size": len(installer), "browser_download_url": f"{base}/dl/setup.exe"})
            if installer_sha_file:
                assets.append({"name": SETUP_NAME + ".sha256", "size": 90,
                               "browser_download_url": f"{base}/dl/setup.exe.sha256"})
        assert request.headers["User-Agent"]
        return web.json_response({"tag_name": tag, "html_url": f"{base}/release", "assets": assets})

    async def dl(request):
        if request.match_info["name"] == "setup.exe":
            return web.Response(body=installer)
        if request.match_info["name"] == "setup.exe.sha256":
            return web.Response(text=f"{installer_sha or hashlib.sha256(installer).hexdigest()}  {SETUP_NAME}\n")
        if request.match_info["name"] == "portable.zip":
            raise AssertionError("the portable zip is never the update")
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


def make_updater(tmp_path, port, monkeypatch, current="0.8.0", frozen=False):
    app = fake_install(tmp_path / "install", current)
    if frozen:   # the installed exe: just a program folder
        app = tmp_path / "Programs" / "Multicam Viewer"
        app.mkdir(parents=True)
        (app / "Multicam Viewer.exe").write_bytes(b"MZ")
    monkeypatch.setattr(updater.sys, "platform", "win32")
    events = []
    up = updater.Updater({"update_repo": "me/multicam"}, tmp_path / "home", port=8080, app_dir=app,
                         api=f"http://127.0.0.1:{port}", current=current, emit=events.append, frozen=frozen)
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


async def test_0_10_0_is_offered_over_0_9_9(tmp_path, unused_tcp_port, monkeypatch):
    # Two-digit minor version: compared as numbers, not text ("0.10.0" < "0.9.9" as text)
    runner = await fake_github(unused_tcp_port, release_zip("0.10.0"), tag="v0.10.0")
    up, _, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch, current="0.9.9")
    try:
        st = await up.check()
        assert st["available"] and st["latest"] == "0.10.0"
    finally:
        await runner.cleanup()
    runner = await fake_github(unused_tcp_port, release_zip("0.9.9"), tag="v0.9.9")
    up, _, _ = make_updater(tmp_path / "b", unused_tcp_port, monkeypatch, current="0.10.0")
    try:
        assert not (await up.check())["available"]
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
    assert rel == {"version": "1.0.0", "url": "u", "zip": "z", "size": 5, "sha256_url": "s",
                   "installer": None, "installer_size": None, "installer_sha256_url": None}
    rel = updater.pick_assets({"tag_name": "v1.0.0", "assets": [
        {"name": "MulticamViewer-portable-1.0.0.zip", "browser_download_url": "p"},
        {"name": "multicam-viewer-v1.0.0.zip", "size": 5, "browser_download_url": "z"},
        {"name": "MulticamViewer-Setup-1.0.0.exe", "size": 7, "browser_download_url": "i"},
        {"name": "MulticamViewer-Setup-1.0.0.exe.sha256", "browser_download_url": "is"}]})
    assert (rel["zip"], rel["installer"], rel["installer_size"], rel["installer_sha256_url"]) == ("z", "i", 7, "is")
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


# ----- the installed Windows app (v0.9): updates come as the Setup exe ----------------------
class FakePopen:
    calls: list = []

    def __init__(self, args, **kw):
        FakePopen.calls.append((args, kw))


async def test_installed_app_downloads_and_runs_the_installer(tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), installer=SETUP)
    up, app, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch, frozen=True)
    FakePopen.calls = []
    monkeypatch.setattr(updater.subprocess, "Popen", FakePopen)
    try:
        st = await up.check()
        assert st["mode"] == "installed" and st["can_apply"] and st["installer"] and st["available"]
        assert not st["install_app"]
        st = await up.download()
        assert st["status"] == "ready", st["error"]
        upd = tmp_path / "home" / "update"
        info = json.loads((upd / "installer.json").read_text())
        assert info["version"] == "9.9.9" and info["old_folder"] is None
        assert Path(info["path"]).read_bytes() == SETUP
        assert not (upd / "pending.json").exists() and not (upd / "staged").exists()
        assert (await up.check())["status"] == "ready"
        up.restart()
        args, kw = FakePopen.calls[-1]
        assert args[0] == info["path"] and "/VERYSILENT" in args and "/SUPPRESSMSGBOXES" in args
        assert "/CLOSEAPPLICATIONS" in args and not any(a.startswith("/MERGETASKS") for a in args)
        assert json.loads((upd / "installer.json").read_text())["started"]
    finally:
        await runner.cleanup()


async def test_installer_refused_without_a_matching_checksum(tmp_path, unused_tcp_port, monkeypatch):
    for i, kw in enumerate(({"installer_sha": "0" * 64}, {"installer_sha_file": False})):
        words = "checksum"
        runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), installer=SETUP, **kw)
        up, _, _ = make_updater(tmp_path / str(i), unused_tcp_port, monkeypatch, frozen=True)
        try:
            await up.check()
            st = await up.download()
            assert st["status"] == "error" and words in st["error"]
            upd = up.upd_dir
            assert not (upd / "installer.json").exists() and not list(upd.glob("*.exe*"))
        finally:
            await runner.cleanup()
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), installer=b"not a program")
    up, _, _ = make_updater(tmp_path / "x", unused_tcp_port, monkeypatch, frozen=True)
    try:
        await up.check()
        st = await up.download()
        assert st["status"] == "error" and "Windows program" in st["error"]
    finally:
        await runner.cleanup()


async def test_installed_app_without_an_installer_in_the_release(tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"))
    up, _, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch, frozen=True)
    try:
        await up.check()
        with pytest.raises(selfupdate.UpdateError, match="installer"):
            await up.download()
    finally:
        await runner.cleanup()


async def test_folder_copy_is_offered_the_installed_app(tmp_path, unused_tcp_port, monkeypatch):
    """The batch-file install (0.9 from a zip) moves onto the installed exe, for the same version too."""
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), installer=SETUP)
    up, app, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch, current="9.9.9")
    FakePopen.calls = []
    monkeypatch.setattr(updater.subprocess, "Popen", FakePopen)
    try:
        st = await up.check()
        assert st["mode"] == "folder" and not st["available"] and st["install_app"] and st["installer"]
        st = await up.download()
        assert st["status"] == "ready", st["error"]
        info = json.loads((tmp_path / "home" / "update" / "installer.json").read_text())
        assert info["old_folder"] == str(app)
        up.restart()
        args, _ = FakePopen.calls[-1]
        assert "/MERGETASKS=desktopicon" in args and "/VERYSILENT" in args
        assert (app / "multicam" / "old_only.py").exists()   # the folder itself is left for the user
    finally:
        await runner.cleanup()
    # a newer release with an installer: the folder copy uses the installer, not the zip
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), installer=SETUP)
    up, app, _ = make_updater(tmp_path / "b", unused_tcp_port, monkeypatch, current="0.9.0")
    try:
        st = await up.check()
        assert st["available"] and st["installer"]
        assert (await up.download())["status"] == "ready"
        assert (up.upd_dir / "installer.json").exists() and not (up.upd_dir / "pending.json").exists()
    finally:
        await runner.cleanup()


async def test_restart_refuses_a_changed_installer(tmp_path, unused_tcp_port, monkeypatch):
    runner = await fake_github(unused_tcp_port, release_zip("9.9.9"), installer=SETUP)
    up, _, _ = make_updater(tmp_path, unused_tcp_port, monkeypatch, frozen=True)
    FakePopen.calls = []
    monkeypatch.setattr(updater.subprocess, "Popen", FakePopen)
    try:
        await up.check()
        await up.download()
        info = json.loads((up.upd_dir / "installer.json").read_text())
        Path(info["path"]).write_bytes(b"MZ tampered")
        with pytest.raises(selfupdate.UpdateError):
            up.restart()
        assert not FakePopen.calls and not (up.upd_dir / "installer.json").exists()
    finally:
        await runner.cleanup()


def test_new_version_sees_the_installer_worked(tmp_path, monkeypatch):
    upd = tmp_path / "home" / "update"
    upd.mkdir(parents=True)
    exe = upd / SETUP_NAME
    exe.write_bytes(SETUP)
    (upd / "installer.json").write_text(json.dumps({"version": "9.9.9", "from": "0.9.0", "path": str(exe),
                                                    "old_folder": "C:/old/multicam-viewer", "started": 1}))
    monkeypatch.setattr(updater.sys, "platform", "win32")
    # the old folder copy starting again doesn't count as done...
    up = updater.Updater({}, tmp_path / "home", app_dir=tmp_path, current="9.9.9", frozen=False)
    assert up.last and not up.last["ok"]   # (started long ago: it's reported as failed instead)
    # ...the installed exe of that version does
    (upd / "installer.json").write_text(json.dumps({"version": "9.9.9", "from": "0.9.0", "path": str(exe),
                                                    "old_folder": "C:/old/multicam-viewer", "started": 1}))
    exe.write_bytes(SETUP)
    up = updater.Updater({}, tmp_path / "home", app_dir=tmp_path, current="9.9.9", frozen=True)
    assert up.last["ok"] and up.last["old_folder"] == "C:/old/multicam-viewer" and up.last["installer"]
    assert not exe.exists() and not (upd / "installer.json").exists()


def test_own_release_zip_from_source():
    from multicam.server import own_release_zip
    assert selfupdate.zip_version(own_release_zip()) == __version__


def test_selftest(tmp_path):
    from multicam.__main__ import selftest
    out = tmp_path / "selftest.json"
    rc = selftest(out)
    result = json.loads(out.read_text())
    assert rc == 0, result
    assert result["version"] == __version__ and "dji_osmo" in result["checks"]["drivers"]
