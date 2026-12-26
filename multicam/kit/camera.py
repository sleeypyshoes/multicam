"""A camera that a plug-in controls. Multicam fetches its picture itself, from where the plug-in says it is on the device."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import TYPE_CHECKING, Any

import aiohttp

from ..cameras.base import SETTING_KEYS, Camera, CameraError, extra_setting
from .link import Http
from .plugins import KitError
from .worker import Worker, as_text

if TYPE_CHECKING:
    from .devices import Kit

log = logging.getLogger(__name__)

PREFIX = "kit:"
MOST_PICTURE = 8 << 20
PICTURE_AGAIN = 2.0        # seconds before a picture that stopped is asked for again
SILENT = 10.0              # ... without one before it counts as stopped
KEPT = "kit_kept"          # the option that holds what the plug-in wants remembered: never from a page, never to one


async def parts(reader: aiohttp.StreamReader, boundary: bytes) -> Any:
    """The pictures of an MJPEG stream."""
    boundary = boundary.strip(b"-")

    def edge(line: bytes) -> bool:      # some write the dashes into the boundary's name too
        return line.startswith(b"--") and line.lstrip(b"-").startswith(boundary)
    line = await reader.readline()
    while line:
        if not edge(line):
            line = await reader.readline()
            continue
        length = 0
        while line := (await reader.readline()).strip():
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":")[1])
        if length > MOST_PICTURE:
            raise ValueError("a picture that is too large")
        if length > 0:
            yield await reader.readexactly(length)
            line = await reader.readline()
            continue
        picture = bytearray()           # it doesn't say how long it is: up to the next boundary
        while (line := await reader.readline()) and not edge(line):
            picture += line
            if len(picture) > MOST_PICTURE:
                raise ValueError("a picture that is too large")
        if line:
            yield bytes(picture).rstrip(b"\r\n")


async def whole(r: aiohttp.ClientResponse) -> bytes:
    out = bytearray()
    async for part in r.content.iter_chunked(65536):
        out += part
        if len(out) > MOST_PICTURE:
            raise ValueError("a picture that is too large")
    return bytes(out)


class KitCamera(Camera):
    driver_label = "Plug-in"
    kit: "Kit | None" = None

    def __init__(self, cam_id: str, name: str, options: dict[str, Any] | None = None) -> None:
        super().__init__(cam_id, name, options)
        self.worker: Worker | None = None
        self._soon: asyncio.TimerHandle | None = None
        self._picture: asyncio.Task | None = None
        self._picture_of: Any = None

    def secret_options(self) -> set[str]:
        plugin = self.kit.on.get(self.plugin_id) if self.kit else None
        return {KEPT, *(plugin.secrets() if plugin else set(self.options) - {"address"})}

    @property
    def plugin_id(self) -> str:
        return self.driver.removeprefix(PREFIX)

    async def _run(self) -> None:
        if self.kit is None:
            raise CameraError("Plug-ins don't work here")
        try:
            self.driver_label = self.kit.plugin(self.plugin_id).name
            self.worker = self.kit.worker(self.plugin_id, self.options, self.options.get(KEPT), self._changed, self._keep)
            self.rolling.known = False
            await self.worker.run()
        except KitError as exc:
            raise CameraError(str(exc)) from exc
        finally:
            self.worker = None
            if self._picture:
                self._picture.cancel()
                await asyncio.gather(self._picture, return_exceptions=True)
                self._picture = self._picture_of = None

    def _keep(self, value: Any) -> None:
        self.options[KEPT] = value
        self._options_changed()

    def _changed(self) -> None:
        """Something the plug-in says is new. At most 20 times a second, however much it says."""
        if self._soon is None:
            self._soon = asyncio.get_running_loop().call_later(0.05, self._show)

    def _show(self) -> None:
        if self._soon:
            self._soon.cancel()
            self._soon = None
        w, s = self.worker, self.state
        if w is None:
            return
        if w.ready and not s.connected:
            s.connected, s.connecting, s.error, s.model = True, False, None, self.driver_label
        s.note, s.battery = w.note or None, w.battery
        if w.recording is not None and w.ready:
            self.rolling.known = True
            self.rolling.said(w.recording)
        s.settings, s.options, extra = {}, {}, []
        for c in w.controls:
            key, value = c["key"], w.values.get(c["key"])
            if key in SETTING_KEYS and c["type"] == "choice":
                s.settings[key], s.options[key] = as_text(value) if value is not None else "", c["options"]
                continue
            kind = {"switch": "toggle", "hold": "toggle"}.get(c["type"], c["type"])
            options = {"toggle": ["Off", "On"], "choice": c.get("options"), "button": [c["label"]]}.get(kind)
            extra.append(extra_setting(f"kit_{key}", c["label"], type=kind, options=options, min=c.get("min"), max=c.get("max"), step=c.get("step"),
                                       value=value if kind == "range" else None if kind == "button" else as_text(value) if value is not None else "Off" if kind == "toggle" else None,
                                       readonly=kind == "text"))
        s.extra = extra
        if w.picture and w.picture is not self._picture_of and not w.pretend:
            self._picture_of = w.picture
            if self._picture:
                self._picture.cancel()
            self._picture = asyncio.create_task(self._watch(w, w.picture), name=f"picture-{self.id}")
        self.notify()

    async def set_setting(self, key: str, value: str) -> str | None:
        w = self.worker
        name = key.removeprefix("kit_")
        c = next((c for c in w.controls if c["key"] == name), None) if w else None
        if w is None or c is None:
            raise CameraError("Not connected" if w is None else "This camera has no such setting")
        given: Any = value
        if c["type"] in ("switch", "hold"):
            given = value == "On"
        elif c["type"] == "range":
            try:
                given = float(value)
            except (TypeError, ValueError):
                raise CameraError(f"{c['label']} needs a number") from None
        try:
            if c["type"] == "hold":       # a camera's settings have no button to hold: it stays as it is set
                await w.do("set", key=name, value=given)
            else:
                given = await w.set(name, given)
            if c["type"] != "button":
                w.values[name] = given
        except KitError as exc:
            raise CameraError(str(exc)) from exc
        self._show()
        return None

    async def set_recording(self, recording: bool) -> None:
        w = self.worker
        if w is None or not w.ready:
            raise CameraError("Not connected")
        if "record" not in w.can:
            raise CameraError("Its plug-in can't start or stop it. Use the button on the camera")
        try:
            await w.do("record", on=recording)
        except KitError as exc:
            raise CameraError(str(exc)) from exc
        if w.recording is None:
            self.rolling.told(recording)
            self.notify()

    # ----- the picture -----------------------------------------------------------------
    async def _watch(self, w: Worker, p: dict[str, Any]) -> None:
        link = w.link
        if not isinstance(link, Http):
            return
        while True:
            try:
                if p["kind"] == "mjpeg":
                    await self._stream(link, p)
                else:
                    await self._shots(link, p)
            except KitError as exc:
                log.info("camera %s: picture: %s", self.id, exc)
                w.note = str(exc)
                self._changed()
                return
            except (aiohttp.ClientError, asyncio.TimeoutError, asyncio.IncompleteReadError, OSError, ValueError) as exc:
                log.info("camera %s: picture: %r", self.id, exc)
            await asyncio.sleep(PICTURE_AGAIN)

    def _get(self, link: Http, p: dict[str, Any], total: float | None) -> Any:
        return link.http.get(link.url(p["path"], p["port"]), headers=link.headers(p["headers"]), allow_redirects=False,
                             timeout=aiohttp.ClientTimeout(total=total, sock_connect=6, sock_read=SILENT))

    async def _stream(self, link: Http, p: dict[str, Any]) -> None:
        async with self._get(link, p, None) as r:
            found = re.search(r'boundary="?([^";]+)', r.headers.get("Content-Type", ""))
            if r.status != 200 or not found:
                raise ValueError(f"no stream there ({r.status})")
            async for picture in parts(r.content, found[1].encode()):
                if picture.startswith(b"\xff\xd8"):
                    await self.push_frame(picture)

    async def _shots(self, link: Http, p: dict[str, Any]) -> None:
        while True:
            began = time.monotonic()
            async with self._get(link, p, SILENT) as r:
                picture = await whole(r)
                if r.status != 200 or not picture.startswith(b"\xff\xd8"):
                    raise ValueError(f"no picture there ({r.status})")
            await self.push_frame(picture)
            await asyncio.sleep(max(0.0, 1 / p["fps"] - (time.monotonic() - began)))
