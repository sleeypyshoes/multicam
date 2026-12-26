"""The desktop window keeps the app alive while a browser holds its profile."""

import asyncio
import os
import socket
import sys

import pytest

from multicam import window


@pytest.mark.skipif(sys.platform != "win32", reason="Windows lock file")
def test_profile_lock_windows(tmp_path):
    assert not window.profile_in_use(tmp_path)          # no lock file yet
    import msvcrt  # noqa: F401  (Windows only)
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    # open it the way Chromium does: no sharing
    h = k32.CreateFileW(str(tmp_path / "lockfile"), 0x40000000, 0, None, 2, 0x80, None)
    try:
        assert window.profile_in_use(tmp_path)
    finally:
        k32.CloseHandle(h)
    assert not window.profile_in_use(tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="symlink lock")
def test_profile_lock_elsewhere(tmp_path):
    assert not window.profile_in_use(tmp_path)
    os.symlink(f"host-{os.getpid()}", tmp_path / "SingletonLock")
    assert window.profile_in_use(tmp_path)
    (tmp_path / "SingletonLock").unlink()
    os.symlink("host-999999999", tmp_path / "SingletonLock")   # left by a crash
    assert not window.profile_in_use(tmp_path)


def test_serve_waits_for_profile(monkeypatch, tmp_path):
    """The started browser exits at once, but another one still shows the window."""
    from aiohttp import web

    held = {"n": 3}

    def in_use(profile=None):
        held["n"] -= 1
        return held["n"] > 0

    class Proc:
        returncode = 0
        pid = 1
        async def wait(self):
            return 0

    async def fake_exec(*a, **k):
        return Proc()

    closed = []

    async def fake_close(proc, profile=None):
        closed.append(proc)

    async def serving(*a, **k):
        return True

    monkeypatch.setattr(window, "find_browser", lambda: "browser")
    monkeypatch.setattr(window, "wait_until_serving", serving)
    monkeypatch.setattr(window, "profile_in_use", in_use)
    monkeypatch.setattr(window, "close_window", fake_close)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    app = web.Application()
    asyncio.run(asyncio.wait_for(window._serve(app, "127.0.0.1", 0), 10))
    assert held["n"] == 0          # it polled until the profile was free
    assert closed


def test_serve_survives_browser_handover(monkeypatch):
    """The browser we start hands the window to a new process (it restarts itself after an
    update or an unclean exit). For a moment nothing holds the profile: that must not count
    as the window being closed, or the server stops and the window shows "can't reach"."""
    from aiohttp import web

    t0 = {"t": None}

    def in_use(profile=None):
        # free for the first 1.5 s (the hand-over), then held until 2.5 s
        dt = asyncio.get_event_loop().time() - t0["t"]
        return 1.5 <= dt < 2.5

    class Proc:
        returncode = 0
        pid = 1
        async def wait(self):
            return 0

    async def fake_exec(*a, **k):
        return Proc()

    async def fake_close(proc, profile=None):
        pass

    async def serving(*a, **k):
        return True

    monkeypatch.setattr(window, "find_browser", lambda: "browser")
    monkeypatch.setattr(window, "wait_until_serving", serving)
    monkeypatch.setattr(window, "profile_in_use", in_use)
    monkeypatch.setattr(window, "close_window", fake_close)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    async def run():
        t0["t"] = asyncio.get_event_loop().time()
        await window._serve(web.Application(), "127.0.0.1", 0)
        return asyncio.get_event_loop().time() - t0["t"]

    took = asyncio.run(asyncio.wait_for(run(), 10))
    assert took >= 2.5      # it kept serving through the hand-over and while the window lived


def test_window_opens_only_once_serving():
    """The window is pointed at the viewer only after GET /api/ping answers."""
    from aiohttp import web

    async def run():
        app = web.Application()
        app.router.add_get("/api/ping", lambda r: web.json_response({"app": "multicam-viewer"}))
        runner, port = await window.start_site(app, "127.0.0.1", 0)
        try:
            assert await window.wait_until_serving("127.0.0.1", port, timeout=5)
        finally:
            await runner.cleanup()
        # nothing listening there now: gives up after the timeout instead of hanging
        assert not await window.wait_until_serving("127.0.0.1", port, timeout=0.6)

    asyncio.run(run())


def test_dotnet_loads_before_the_server_listens(monkeypatch, tmp_path):
    """Loading .NET holds up the whole program, so nobody may be waiting for an answer yet."""
    from aiohttp import web

    order = []

    class Hook:
        def __iadd__(self, _f):
            return self

    class FakeWindow:
        class events:
            loaded = closing = closed = shown = Hook()

        def destroy(self):
            pass

    class FakeWebview:
        def create_window(self, *_a, **_k):
            return FakeWindow()

        def start(self, *_a, **_k):
            order.append("window")

    async def start_site(*_a):
        order.append("server")
        raise OSError("far enough")
    monkeypatch.setattr(window, "WEBVIEW_DIR", tmp_path / "webview")
    monkeypatch.setattr(window, "PLACEMENT_FILE", tmp_path / "window.json")
    monkeypatch.setattr(window, "PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setattr(window, "load_dotnet", lambda: order.append(".NET"))
    monkeypatch.setattr(window, "start_site", start_site)
    window.run_webview(FakeWebview(), web.Application(), "127.0.0.1", 0)
    assert order[0] == ".NET" and sorted(order[1:]) == ["server", "window"]


def test_dotnet_that_does_not_load_early_is_no_disaster(monkeypatch):
    """The window tries again itself, and there is the browser window after that."""
    monkeypatch.setitem(sys.modules, "webview", None)
    window.load_dotnet()


def test_wait_until_serving_waits_for_late_server():
    """A slow cold start: the server comes up after the window asked."""
    from aiohttp import web

    async def run():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        async def late():
            await asyncio.sleep(1.0)
            app = web.Application()
            app.router.add_get("/api/ping", lambda r: web.json_response({"app": "multicam-viewer"}))
            return await window.start_site(app, "127.0.0.1", port, window=False)

        waiting = asyncio.ensure_future(window.wait_until_serving("127.0.0.1", port, timeout=10))
        runner, _ = await late()
        try:
            assert await waiting
        finally:
            await runner.cleanup()

    asyncio.run(run())


def test_placement_round_trip_and_fallbacks(monkeypatch):
    monkeypatch.setattr(window, "_on_screen", lambda *a: True)
    p = window.load_placement()
    assert (p["width"], p["height"], p["x"], p["maximized"]) == (1280, 800, None, False)
    window.save_placement({"x": 40, "y": 30, "width": 1000, "height": 700, "maximized": True})
    assert window.load_placement() == {"x": 40, "y": 30, "width": 1000, "height": 700, "maximized": True}
    # a monitor that's gone: same size, but placed by Windows
    monkeypatch.setattr(window, "_on_screen", lambda *a: False)
    assert window.load_placement()["x"] is None
    window.PLACEMENT_FILE.write_text("not json")
    assert window.load_placement()["width"] == 1280


def test_placement_taken_over_from_browser_window(monkeypatch):
    """First start of 0.9.4: use the size and place Edge remembered for the old window."""
    import json
    monkeypatch.setattr(window, "_on_screen", lambda *a: True)
    prefs = {"browser": {"app_window_placement": {"127": {"0": {"0": {"1_/": {
        "bottom": 810, "left": 10, "maximized": False, "right": 1290, "top": 10}}}}}}}
    (window.PROFILE_DIR / "Default").mkdir(parents=True)
    (window.PROFILE_DIR / "Default" / "Preferences").write_text(json.dumps(prefs))
    assert window.load_placement() == {"x": 10, "y": 10, "width": 1280, "height": 800, "maximized": False}


def test_running_file_is_ours_only():
    window.write_running(8123)
    assert window.read_running()["port"] == 8123
    window.RUNNING_FILE.write_text('{"port": 1, "pid": 1}')   # another copy's: left alone
    window.clear_running()
    assert window.read_running()["port"] == 1
    window.write_running(8123)
    window.clear_running()
    assert window.read_running() is None


@pytest.mark.skipif(sys.platform == "win32", reason="there the app has its own window")
def test_a_second_start_opens_the_browser_window_afresh(monkeypatch, tmp_path):
    """Tried with Chrome and Edge: asked for again, a browser adds a window, and --start-fullscreen isn't listened to."""
    from aiohttp import web

    program = tmp_path / "browser"
    program.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/log\nwhile :; do sleep 0.05; done\n')
    program.chmod(0o755)
    monkeypatch.setattr(window, "find_browser", lambda: str(program))
    monkeypatch.setattr(window, "profile_in_use", lambda *a: False)
    monkeypatch.setattr(window, "PROFILE_GRACE", 0)

    def opened():
        log = tmp_path / "log"
        return ["--start-fullscreen" in line for line in log.read_text().splitlines()] if log.exists() else []

    async def until(count):
        for _ in range(100):
            if len(opened()) == count:
                return
            await asyncio.sleep(0.05)

    async def run():
        app = web.Application()
        app["desktop"], app["quit"] = {}, asyncio.Event()
        task = asyncio.create_task(window.browser_window(app, "http://x/"))
        await until(1)
        for n, want in enumerate((True, None, False), start=2):     # None: not said, so as it was
            assert await app["desktop"]["reopen"](want)
            await until(n)
        assert not task.done()
        app["quit"].set()
        await asyncio.wait_for(task, 5)
        assert "reopen" not in app["desktop"]
    asyncio.run(run())
    assert opened() == [False, True, True, False]


def test_on_a_mac_the_page_says_when_it_is_closed():
    gone = window.PageGone()
    assert not gone(0, 0) and not gone(0, 100)      # it has not opened yet
    assert not gone(1, 101) and not gone(0, 102) and not gone(1, 112)       # a break
    assert not gone(0, 200) and gone(0, 200 + window.MAC_GONE)
