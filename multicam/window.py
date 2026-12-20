"""Run the viewer as a desktop app: the local server plus a browser window.

Uses Edge, Chrome or Chromium in "app" mode, which has no tabs or address bar.
The window gets its own browser profile, so its process lives exactly as long
as the window does, and closing it shuts everything down cleanly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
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
        asked.cancel()
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(closed, 5)
            except asyncio.TimeoutError:
                proc.kill()
    finally:
        await runner.cleanup()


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
