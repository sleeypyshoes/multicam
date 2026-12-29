"""Monitor-side driver for a relay box.

A relay box is a small computer (e.g. a Pi Zero) plugged into a camera by USB
and joined to the same Wi-Fi network as the monitor. It runs
``python -m multicam.relay``, which is this same app serving one camera.
This driver connects to it over the network and mirrors that camera:

  * live view:   GET  http://<box>:8080/stream/<id>   (MJPEG, passed through as is)
  * state:       WebSocket /ws                         (settings, battery, REC, ...)
  * control:     POST /api/cameras/<id>/setting, /record

So an A7 III on a relay box behaves just like an A7 IV on the network, and
any number of them can share one Wi-Fi network.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import Any

import aiohttp

from .. import boxkey
from .base import FOCUS_POINT, FOCUS_RESET, Camera, CameraError

log = logging.getLogger(__name__)

DEFAULT_PORT = 8080


class MjpegParser:
    """Incremental parser for multipart/x-mixed-replace JPEG streams."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        frames = []
        while True:
            head_end = self._buf.find(b"\r\n\r\n")
            if head_end < 0:
                break
            headers = bytes(self._buf[:head_end]).decode("latin-1", "replace").lower()
            length = None
            for line in headers.split("\r\n"):
                if line.startswith("content-length:"):
                    try:
                        length = int(line.split(":", 1)[1])
                    except ValueError:
                        pass
            start = head_end + 4
            if length is None:
                # No length: find the JPEG end marker instead.
                end = self._buf.find(b"\xff\xd9", start)
                if end < 0:
                    break
                length = end + 2 - start
            if len(self._buf) < start + length:
                break
            frames.append(bytes(self._buf[start:start + length]))
            del self._buf[:start + length]
        if len(self._buf) > 8_000_000:  # garbage protection
            self._buf.clear()
        return frames


def relay_base_url(host: str, port: Any = None) -> str:
    host = host.strip().rstrip("/")
    if host.startswith("http://") or host.startswith("https://"):
        return host
    if ":" in host:
        return f"http://{host}"
    return f"http://{host}:{int(port or DEFAULT_PORT)}"


class RelayCamera(Camera):
    driver = "relay"
    driver_label = "Relay box (e.g. A7 III on a Pi Zero)"

    def __init__(self, cam_id, name, options=None):
        super().__init__(cam_id, name, options)
        self._session: aiohttp.ClientSession | None = None
        self._remote_id: str | None = None
        self.base = ""
        self.no_answer = "Relay box not connected"       # what a command is told while there is no link
        self.box = "Relay box"              # what is at the other end, to begin a sentence with
        self.lost = "Lost connection to the relay box"
        self.headers: dict[str, str] = {}   # sent along with all that is asked there
        # The box's app version: "" for a box from before v0.7.2 (which doesn't say), None until reached
        self.box_version: str | None = None
        self._remote_battery_time: dict[str, Any] | None = None
        # Where this monitor keeps its key for relay boxes (the manager says; None: one for as long as it runs)
        self.key_file: Path | None = None
        # Whether the box knows this monitor, so takes new software from it: None for an older box, or not asked yet
        self.box_knows: bool | None = None

    async def _meet(self) -> None:
        """Tell the box who this monitor is. A box from before 0.21.3 has nothing to tell, and needs nothing."""
        if not self._session:
            return
        try:
            async with self._session.post(f"{self.base}/api/box/meet", headers={boxkey.KEY_HEADER: boxkey.monitor_key(self.key_file)},
                                          timeout=aiohttp.ClientTimeout(total=8)) as r:
                self.box_knows = None if r.status in (404, 405) else r.status == 200
        except (aiohttp.ClientError, asyncio.TimeoutError):
            self.box_knows = None

    def battery_time(self, now: float | None = None) -> dict[str, Any] | None:
        if self.state.connected and self._remote_battery_time is not None:
            return dict(self._remote_battery_time)
        return super().battery_time(now)

    async def _post(self, path: str, body: dict) -> dict:
        if not self._session or not self._remote_id:
            raise CameraError(self.no_answer)
        url = f"{self.base}/api/cameras/{self._remote_id}/{path}"
        try:
            async with self._session.post(url, json=body, timeout=aiohttp.ClientTimeout(total=25)) as r:
                data = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise CameraError(f"{self.box} didn't answer ({exc.__class__.__name__})") from exc
        if not data.get("ok", False):
            raise CameraError(data.get("error", f"{self.box} refused the command"))
        return data

    def _mirror(self, cam: dict[str, Any]) -> None:
        s = cam.get("state", {})
        remote_ok = bool(s.get("connected"))
        self.state.model = s.get("model") or self.state.model
        self.state.lens = s.get("lens")
        self.state.settings = dict(s.get("settings") or {})
        self.state.options = {k: list(v) for k, v in (s.get("options") or {}).items()}
        self.state.extra = [dict(e) for e in (s.get("extra") or [])]
        self.state.battery = s.get("battery")
        self.state.battery_minutes = s.get("battery_minutes")
        self.state.charging = s.get("charging")
        self.state.storage = s.get("storage")
        self.state.box_power = s.get("box_power")
        # The box has watched the battery longer than this monitor may have: use its estimate (v0.9.5+)
        self._remote_battery_time = s.get("battery_time") if "battery_time" in s else None
        self._mirror_recording(s, remote_ok)
        self.state.touch = s.get("touch")            # boxes from before touch to focus don't have it
        self.set_focus_boxes(list(s.get("focus_boxes") or []) if remote_ok else [])
        self.state.width, self.state.height = s.get("width"), s.get("height")
        self.state.box_version = self.box_version
        self.state.connected = remote_ok
        self.state.connecting = not remote_ok
        if remote_ok:
            self.state.note = None
            self.state.error = None
        else:
            why = s.get("error") or s.get("note") or "waiting for the camera"
            self.state.note = self._waiting(why)
        self.notify()

    def _opening(self) -> str:
        return f"Connecting to relay box at {self.base}…"

    def _waiting(self, why: str) -> str:
        return f"Relay box online. Camera: {why}"

    def _mirror_recording(self, s: dict[str, Any], there: bool) -> None:
        on, mine, was = bool(s.get("recording")), self.state, self.rolling.known
        if "recording_unsure" not in s:         # a box from before 0.17: it says what its camera was told, not what it does
            self.rolling.known = False
            if not there:
                self.rolling.lost()
            elif on and mine.recording_unsure != "limit":
                self.rolling.said(True)
            elif not on and mine.recording_unsure != "lost":     # perhaps the box was started again: that doesn't stop a camera
                self.rolling.said(False)
            return
        self.rolling.known = bool(s.get("recording_known"))
        why = s["recording_unsure"]
        if why:
            if mine.recording_unsure != why:
                self.rolling.unsure_at = self.rolling.clock()
            mine.recording, mine.recording_unsure = on, why
        elif on or self.rolling.known or mine.recording_unsure != "lost":
            self.rolling.said(on)
        if on and s.get("recording_for") is not None:
            since = self.rolling.clock() - s["recording_for"]
            if mine.recording_since is None or abs(mine.recording_since - since) > 2:
                mine.recording_since = since

    async def settle(self) -> None:
        if self._remote_id:
            with contextlib.suppress(CameraError):       # an old box, or one that is away: it is settled here all the same
                await self._post("stopped", {})
        await super().settle()

    async def _run(self) -> None:
        host = self.options.get("host", "").strip()
        if not host:
            raise CameraError("Enter the relay box's name or IP address, e.g. camrelay1.local")
        self.base = relay_base_url(host, self.options.get("port"))
        self.state.note = self._opening()
        self.notify()
        async with aiohttp.ClientSession(headers=self.headers) as session:
            self._session = session
            try:
                try:
                    async with session.get(f"{self.base}/api/state", timeout=aiohttp.ClientTimeout(total=8)) as r:
                        snap = await r.json(content_type=None)
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    raise CameraError(
                        f"Can't reach the relay box at {self.base}. Is it on and on the same Wi-Fi?" if self.driver == "relay" else self.no_answer
                    ) from exc
                self.box_version = str(snap.get("version") or "")
                cams = snap.get("cameras") or []
                wanted = self.options.get("camera_id")
                cam = next((c for c in cams if c["id"] == wanted), cams[0] if cams else None)
                if not cam:
                    raise CameraError(snap.get("error") or "The relay box has no camera set up")
                self._remote_id = cam["id"]
                self._mirror(cam)
                await self._meet()
                await asyncio.gather(self._watch_state(), self._watch_stream())
            finally:
                self._session = None
                self._remote_id = None

    async def _watch_state(self) -> None:
        assert self._session
        ws_url = self.base.replace("http", "ws", 1) + "/ws"
        async with self._session.ws_connect(ws_url, heartbeat=10) as ws:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                data = msg.json()
                if data.get("type") == "camera" and data["camera"]["id"] == self._remote_id:
                    self._mirror(data["camera"])
                elif data.get("type") == "focus_boxes" and data.get("camera_id") == self._remote_id:
                    self.set_focus_boxes(data.get("boxes") or [])
                elif data.get("type") == "snapshot":
                    self.box_version = str(data.get("version") or "")
                    for c in data.get("cameras", []):
                        if c["id"] == self._remote_id:
                            self._mirror(c)
        raise CameraError(self.lost)

    async def _watch_stream(self) -> None:
        """Keep the live view flowing; reopen it if the camera on the box reconnects."""
        assert self._session
        while True:
            if not self.state.connected:
                await asyncio.sleep(0.5)
                continue
            parser = MjpegParser()
            try:
                async with self._session.get(
                    f"{self.base}/stream/{self._remote_id}",
                    timeout=aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=8),
                ) as r:
                    async for chunk in r.content.iter_chunked(65536):
                        for jpeg in parser.feed(chunk):
                            await self.frames.put(jpeg)
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.info("relay %s stream dropped: %s", self.id, exc)
            await asyncio.sleep(0.3)

    async def set_setting(self, key: str, value: str) -> str | None:
        if key in (FOCUS_POINT, FOCUS_RESET) and self.state.touch is None:
            raise CameraError("This camera can't focus where you tap" if self.box_version is None else
                              "The relay box needs this version of Multicam for touch to focus, "
                              "and a camera that supports it")
        data = await self._post("setting", {"key": key, "value": value})
        if data.get("camera"):
            self._mirror(data["camera"])  # what the box's camera now reports
        elif key in self.state.settings:
            self.state.settings[key] = value
            self.notify()
        return data.get("note")

    async def update_box(self, zip_bytes: bytes, version: str, wait: float = 150) -> str:
        """Send the box a release zip (this app's own version); it installs it and restarts.

        Waits until the box is back and reports that version.
        """
        import hashlib

        if not self.base:
            raise CameraError("Relay box not reachable")
        url = f"{self.base}/api/box/update"
        sha256 = hashlib.sha256(zip_bytes).hexdigest()
        headers = {"Content-Type": "application/zip", "X-Sha256": sha256, "X-Version": version,
                   boxkey.SIGNATURE_HEADER: boxkey.sign(boxkey.monitor_key(self.key_file), sha256)}
        if not self.box_knows:
            await self._meet()        # a box just switched on may know this monitor now
        self.state.note = f"Sending v{version} to the relay box…"
        self.notify()
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(url, data=zip_bytes, headers=headers,
                                  timeout=aiohttp.ClientTimeout(total=180)) as r:
                    if r.status in (404, 405):
                        raise CameraError("This box is older than v0.8, so it can't be updated from here. "
                                          "Update it once by hand (docs/relay-box.md).")
                    try:
                        data = await r.json(content_type=None)
                    except ValueError:   # not the box's own answer: aiohttp's page for a refused request
                        raise CameraError("The update is too big for the box" if r.status == 413 else
                                          f"The box refused the update (error {r.status})") from None
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise CameraError(f"Couldn't send the update to the box ({exc.__class__.__name__})") from exc
        finally:
            self.state.note = None
        if not data.get("ok"):
            raise CameraError(data.get("error") or "The box refused the update")
        log.info("relay %s: box installing v%s, waiting for it to restart", self.id, version)
        end = asyncio.get_running_loop().time() + wait
        await asyncio.sleep(2)
        while asyncio.get_running_loop().time() < end:
            if self.box_version == version and self._remote_id:
                return version
            await asyncio.sleep(0.5)
        raise CameraError(f"The box took the update but hasn't come back as v{version} yet. "
                          "Give it a minute; if it doesn't, it goes back to the previous version by itself.")

    async def set_recording(self, recording: bool) -> None:
        await self._post("record", {"on": recording})
        self.rolling.told(recording)
        self.notify()
