"""The desktop window keeps the app alive while a browser holds its profile."""

import asyncio
import os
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

    monkeypatch.setattr(window, "find_browser", lambda: "browser")
    monkeypatch.setattr(window, "profile_in_use", in_use)
    monkeypatch.setattr(window, "close_window", fake_close)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    app = web.Application()
    asyncio.run(asyncio.wait_for(window._serve(app, "127.0.0.1", 0), 10))
    assert held["n"] == 0          # it polled until the profile was free
    assert closed
