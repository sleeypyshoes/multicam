"""Run the viewer as a desktop app: the local server plus a browser window.

Uses Edge, Chrome or Chromium in "app" mode, which has no tabs or address bar.
The window gets its own browser profile, so the app lives exactly as long as a
browser holds that profile open, and closing the window shuts everything down.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from aiohttp import web

log = logging.getLogger(__name__)

PROFILE_DIR = Path.home() / ".multicam" / "window"


def find_browser() -> str | None:
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(base)
        if not root:
            continue
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            if (Path(root) / rel).exists():
                return str(Path(root) / rel)
    for name in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge"):
        if found := shutil.which(name):
            return found
    return None


async def _serve(app: web.Application, host: str, port: int, window: bool = True) -> None:
    # don't wait long for open live view streams when quitting
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    try:
        try:
            await web.TCPSite(runner, host, port).start()
        except OSError:
            if not window:
                raise
            log.warning("port %s is busy, using a free one", port)
            await web.TCPSite(runner, host, 0).start()
        port = runner.addresses[0][1]
        lan = app.get("lan")
        if lan:   # phones and tablets on the Wi-Fi, if turned on (see lan.py)
            lan.runner, lan.port = runner, port
            await lan.apply()
        if not window:
            await (app.get("quit") or asyncio.Event()).wait()
            return
        url = f"http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}/"
        browser = find_browser()
        if not browser:
            webbrowser.open(url)
            print(f"Viewer running at {url} - press Ctrl+C to quit")
            await (app.get("quit") or asyncio.Event()).wait()
            return
        proc = await asyncio.create_subprocess_exec(
            browser, f"--app={url}", f"--user-data-dir={PROFILE_DIR}", "--no-first-run",
            "--no-default-browser-check", "--disable-background-mode", "--window-size=1280,800",
        )
        # The app can ask to quit too (e.g. to restart into an update): then close the window
        quit_event: asyncio.Event = app.get("quit") or asyncio.Event()
        closed = asyncio.ensure_future(proc.wait())
        asked = asyncio.ensure_future(quit_event.wait())
        await asyncio.wait({closed, asked}, return_when=asyncio.FIRST_COMPLETED)
        if not asked.done():
            # The process we started can exit while the window lives on in another one,
            # e.g. when an earlier window still holds the profile, or the browser restarts
            # itself after an unclean exit. Keep serving until the profile is let go.
            while profile_in_use() and not quit_event.is_set():
                await asyncio.wait({asked}, timeout=1)
        asked.cancel()
        await close_window(proc)
    finally:
        await runner.cleanup()


def profile_in_use(profile: Path | None = None) -> bool:
    """True while a browser has the window's profile open (it holds a lock on it)."""
    profile = profile or PROFILE_DIR
    if sys.platform == "win32":
        try:
            with open(profile / "lockfile", "a"):
                return False
        except PermissionError:
            return True
        except OSError:
            return False
    # elsewhere it's a link named "host-pid", which a crashed browser leaves behind
    try:
        pid = int(os.readlink(profile / "SingletonLock").rsplit("-", 1)[1])
        os.kill(pid, 0)
        return True
    except (OSError, ValueError, IndexError):
        return False


def _profile_browser_pids(profile: Path) -> list[int]:
    """Main browser processes using our profile (Windows), found by their command line."""
    script = (
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and "
        "$_.CommandLine.Contains($env:MC_PROFILE) -and -not $_.CommandLine.Contains('--type=') } "
        "| ForEach-Object { $_.ProcessId }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "MC_PROFILE": f"--user-data-dir={profile}"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.split() if x.isdigit()]


def _ask_to_close(pid: int, force: bool = False) -> None:
    """Close a browser's windows the way the close button does, so its profile is left tidy."""
    args = ["taskkill", "/PID", str(pid)] + (["/T", "/F"] if force else [])
    subprocess.run(args, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


async def _wait_free(seconds: float, profile: Path) -> bool:
    for _ in range(int(seconds * 4)):
        if not profile_in_use(profile):
            return True
        await asyncio.sleep(0.25)
    return not profile_in_use(profile)


async def close_window(proc, profile: Path | None = None) -> None:
    """Close the window we opened, gently first. A browser killed outright can refuse
    to start cleanly with the same profile next time (it did after updates)."""
    profile = profile or PROFILE_DIR
    if proc.returncode is None:
        if sys.platform == "win32":
            await asyncio.to_thread(_ask_to_close, proc.pid)
        else:
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 8)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
    if sys.platform != "win32" or not profile_in_use(profile):
        return
    # the window lives in another browser process (see _serve): close that one too
    pids = await asyncio.to_thread(_profile_browser_pids, profile)
    for pid in pids:
        await asyncio.to_thread(_ask_to_close, pid)
    if not await _wait_free(8, profile):
        for pid in pids:
            await asyncio.to_thread(_ask_to_close, pid, True)


def run_in_window(app: web.Application, host: str, port: int) -> None:
    try:
        asyncio.run(_serve(app, host, port))
    except KeyboardInterrupt:
        pass


def run_server(app: web.Application, host: str, port: int) -> None:
    """Serve without a window (e.g. the Pi touchscreen, whose kiosk browser opens the page)."""
    try:
        asyncio.run(_serve(app, host, port, window=False))
    except KeyboardInterrupt:
        pass
