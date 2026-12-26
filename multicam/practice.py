"""Show me how: the same pages with four pretend cameras, at /practice/, to learn on.

A second CameraManager with no config file runs beside the real one, and only while somebody is in there. It knows
nothing of the real cameras, and only what is listed in ALLOWED gets through to it: no adding cameras, no searching the
network, no PIN, no updates. The steps themselves are in web/show-me.js.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from aiohttp import web
from yarl import URL

from .manager import CameraManager

log = logging.getLogger(__name__)

PREFIX = "/practice"
CLOSE_AFTER = 20.0     # seconds after the last page has gone (a reload, or lost Wi-Fi, comes back sooner)
AWAY = 9.0             # seconds the camera that drops out stays away
DARK, LOST = "practice2", "practice3"      # the camera that is too dark, and the one that drops out
DARK_ISO = "100"
NAMES = ("Wide", "Presenter", "Guest", "Close-up")
ALLOWED = [(methods, re.compile(path)) for methods, path in (
    ("GET", r"/|/ws|/(frames|stream|snapshot)/.+|/api/(state|drivers|switcher|takes(/.+)?|take_pictures|luts(/.+)?|show_me)"),
    ("POST", r"/api/cameras/[\w-]+/(setting|record|stopped|enabled|hold|rotation|guides|copy_settings)"),
    ("POST", r"/api/(record_all|rotation|guides|hold|mark|switcher|switch|preview_quality|layout|practice/(lose|again))"),
)]


def allowed(method: str, path: str) -> bool:
    """``path``: without the /practice in front."""
    return any(method in (methods, "HEAD") and pattern.fullmatch(path) for methods, pattern in ALLOWED)


class PracticeManager(CameraManager):
    """Four pretend cameras, there only while a page is."""

    has_kit = False

    def __init__(self) -> None:
        self.running = False
        self._folder: Path | None = None
        self._pages = 0
        self._closing: asyncio.Task | None = None
        self._changing = asyncio.Lock()
        super().__init__(None)

    def start(self) -> None:
        """Not with the app: with the first page (``page_opened``)."""

    async def stop(self) -> None:
        if self._closing:
            self._closing.cancel()
        await self._close()

    async def page_opened(self) -> None:
        self._pages += 1
        if self._closing:
            self._closing.cancel()
            self._closing = None
        async with self._changing:
            if not self.running:
                await self._open()

    def page_closed(self) -> None:
        self._pages -= 1
        if not self._pages:
            self._closing = asyncio.create_task(self._close_later(), name="practice-close")

    async def page_loads(self) -> None:
        """Somebody comes in just after the last one left: as new. (While another page is open they share it.)"""
        if self.running and not self._pages:
            await self.again()

    async def _close_later(self) -> None:
        await asyncio.sleep(CLOSE_AFTER)
        self._closing = None      # from here on it is finished, not cancelled half way
        async with self._changing:
            if not self._pages:
                await self._close()

    async def _open(self) -> None:
        self._folder = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="multicam-practice-"))
        pages = self._pages
        super().__init__(None)      # as new, whatever the last person did
        self._pages = pages
        self.lut_dir, self.takes.folder = self._folder / "luts", self._folder / "takes"
        self.pictures.folder = self._folder / "take-pictures"
        self.config["cameras"] = [
            {"id": f"practice{i + 1}", "name": name, "driver": "simulated",
             "options": {"index": i, "width": 640, "height": 360, "fps": 10, "model": "Pretend camera", "card_free_gb": 48}}
            for i, name in enumerate(NAMES)]
        self.load()
        self.get(DARK).state.settings["iso"] = DARK_ISO
        super().start()
        self.running = True
        log.info("practice opened")

    async def _close(self) -> None:
        if not self.running:
            return
        self.running = False
        await super().stop()
        if self._folder:
            await asyncio.to_thread(shutil.rmtree, self._folder, True)
        log.info("practice closed")

    async def again(self) -> None:
        """Back to how it was at the start, for the pages that are open."""
        await self.record_all(False, "practice")
        for cam in self.cameras:
            cam.held = False
            if not cam.enabled:
                cam.enabled = True
                cam.start()
        dark = self.get(DARK)
        if dark.state.connected:
            await dark.set_setting("iso", DARK_ISO)
        self.config["layout"] = "auto"
        self.emit(self.snapshot())

    def lose(self) -> None:
        """One camera drops out, and comes back by itself."""
        self.get(LOST).away_until = time.monotonic() + AWAY


@web.middleware
async def practice_only(request: web.Request, handler):
    path = request.path.removeprefix(PREFIX)
    if not allowed(request.method, path):
        return web.json_response({"ok": False, "error": "Not in the practice. Leave it first"}, status=403)
    if path == "/" and request.app["filming"]():      # nobody practises Stop all while the real cameras record
        raise web.HTTPFound(str(URL("/").with_query(request.query)))
    manager: PracticeManager = request.app["manager"]
    if path == "/":
        await manager.page_loads()
    if path != "/ws":
        return await handler(request)
    await manager.page_opened()
    try:
        return await handler(request)
    finally:
        manager.page_closed()


def routes(manager: PracticeManager) -> list[web.RouteDef]:
    async def lose(_request: web.Request) -> web.Response:
        manager.lose()
        return web.json_response({"ok": True})

    async def again(_request: web.Request) -> web.Response:
        await manager.again()
        return web.json_response({"ok": True})

    return [web.post("/api/practice/lose", lose), web.post("/api/practice/again", again)]


def offer(config: dict[str, Any], cameras: int, saves: bool) -> bool:
    """Whether the page offers it by itself: nothing set up yet, and nobody has answered the offer."""
    return saves and not cameras and not config.get("show_me_seen")
