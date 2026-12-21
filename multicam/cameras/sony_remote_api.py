"""Sony Camera Remote API driver (the older Wi-Fi API).

Used by the A7 III and other pre-2020 Sony bodies with "Ctrl w/ Smartphone"
(Smart Remote Embedded). It is plain JSON-RPC over HTTP, so it needs no Sony
SDK and is implemented here in pure Python.

How it connects:
  * The camera creates its own Wi-Fi hotspot (Menu > Network > Ctrl w/ Smartphone).
    The Pi joins that hotspot. The camera is normally at 192.168.122.1.
  * Important limitation: one hotspot = one camera per Wi-Fi adapter. To use
    two A7 IIIs at once the Pi needs a second Wi-Fi adapter (a USB dongle),
    with each adapter joined to a different camera.
  * We find the API endpoint with SSDP discovery, or you can give it directly
    with the ``endpoint`` option (e.g. ``http://192.168.122.1:8080/sony``).

Live view is an HTTP stream of JPEG frames wrapped in Sony's packet format,
parsed by :class:`LiveviewParser`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import socket
import struct
from typing import Any

import aiohttp

from .base import Camera, CameraError
from .runtime import same_storage, storage_info

log = logging.getLogger(__name__)

SSDP_ADDR = ("239.255.255.250", 1900)
SSDP_ST = "urn:schemas-sony-com:service:ScalarWebAPI:1"

# Sony white-balance mode names <-> short labels shown in the UI
WB_LABELS = {
    "Auto WB": "Auto",
    "Daylight": "Daylight",
    "Shade": "Shade",
    "Cloudy": "Cloudy",
    "Incandescent": "Tungsten",
    "Fluorescent: Warm White (-1)": "Fluor. warm",
    "Fluorescent: Cool White (0)": "Fluor. cool",
    "Fluorescent: Day White (+1)": "Fluor. day white",
    "Fluorescent: Daylight (+2)": "Fluor. daylight",
    "Flash": "Flash",
    "Color Temperature": "Kelvin",
    "Custom 1": "Custom 1",
    "Custom 2": "Custom 2",
    "Custom 3": "Custom 3",
    "Underwater Auto": "Underwater",
}
WB_FROM_LABEL = {v: k for k, v in WB_LABELS.items()}


# Error codes from the camera
ERR_TIMEOUT = 2  # getEvent: nothing changed for a while. Not a fault.


class SonyApiError(CameraError):
    """The camera answered, but with an error."""

    def __init__(self, method: str, code: Any, msg: Any):
        super().__init__(f"{method} failed: {msg or 'no reason given'} ({code})")
        self.code = code


# --------------------------------------------------------------------------
# Live view stream parsing
# --------------------------------------------------------------------------
class LiveviewParser:
    """Incremental parser for the Camera Remote API live view stream.

    Each packet is:
      common header  (8 bytes):  0xFF, payload type, seq (u16), timestamp (u32)
      payload header (128 bytes): 0x24 0x35 0x68 0x79, data size (u24),
                                  padding size (u8), ...
      payload data   (data size bytes) + padding
    Payload type 0x01 is a JPEG frame; 0x02 is frame info (focus boxes), which
    we skip for now.
    """

    COMMON = 8
    PAYLOAD_HDR = 128
    START_CODE = b"\x24\x35\x68\x79"

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        """Feed raw stream bytes. Returns any complete JPEG frames."""
        self._buf += data
        frames: list[bytes] = []
        while True:
            if len(self._buf) < self.COMMON + self.PAYLOAD_HDR:
                break
            if self._buf[0] != 0xFF:
                # lost sync: skip to next possible start byte
                nxt = self._buf.find(b"\xff", 1)
                del self._buf[: nxt if nxt > 0 else len(self._buf)]
                continue
            ptype = self._buf[1]
            ph = self._buf[self.COMMON : self.COMMON + self.PAYLOAD_HDR]
            if bytes(ph[:4]) != self.START_CODE:
                del self._buf[:1]
                continue
            size = int.from_bytes(ph[4:7], "big")
            padding = ph[7]
            total = self.COMMON + self.PAYLOAD_HDR + size + padding
            if len(self._buf) < total:
                break
            start = self.COMMON + self.PAYLOAD_HDR
            if ptype == 0x01:
                frames.append(bytes(self._buf[start : start + size]))
            del self._buf[:total]
        return frames


def build_liveview_packet(jpeg: bytes, seq: int = 0, padding: int = 0) -> bytes:
    """Build one live view packet (used by tests and the fake camera server)."""
    common = struct.pack(">BBHI", 0xFF, 0x01, seq & 0xFFFF, 0)
    ph = LiveviewParser.START_CODE + len(jpeg).to_bytes(3, "big") + bytes([padding])
    ph += b"\x00" * (LiveviewParser.PAYLOAD_HDR - len(ph))
    return common + ph + jpeg + b"\x00" * padding


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------
def local_addresses() -> list[str]:
    """This computer's IPv4 addresses, or [""] (system default) if they can't be listed."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return [""]
    addrs = {i[4][0] for i in infos if not i[4][0].startswith("127.")}
    return [*sorted(addrs), ""]


async def _ssdp_search(msg: bytes, local_ip: str, timeout: float) -> set[str]:
    """Send one SSDP search from ``local_ip`` and collect the device description URLs."""
    loop = asyncio.get_running_loop()
    locations: set[str] = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.setblocking(False)
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if local_ip:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
            sock.bind((local_ip, 0))
            sock.sendto(msg, SSDP_ADDR)
            end = loop.time() + timeout
            while (remaining := end - loop.time()) > 0:
                try:
                    data = await asyncio.wait_for(loop.sock_recv(sock, 4096), remaining)
                except asyncio.TimeoutError:
                    break
                m = re.search(rb"(?im)^location:\s*(\S+)", data)
                if m:
                    locations.add(m.group(1).decode())
        except OSError as exc:
            log.info("camera search on %s failed: %s", local_ip or "default network", exc)
    return locations


async def discover(timeout: float = 3.0) -> list[dict[str, str]]:
    """SSDP search for Sony cameras. Returns [{"location": url, "endpoint": url, "name": ..}]."""
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR[0]}:{SSDP_ADDR[1]}\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        f"ST: {SSDP_ST}\r\n\r\n"
    ).encode()
    # Ask on every network separately. Otherwise the search only goes out on the
    # default one, which may be a cable or a VPN instead of the camera's Wi-Fi.
    results = await asyncio.gather(*(_ssdp_search(msg, ip, timeout) for ip in local_addresses()))
    locations: set[str] = set().union(*results)

    found = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
        for loc in locations:
            try:
                async with session.get(loc) as r:
                    xml = await r.text()
                info = parse_device_description(xml)
                info["location"] = loc
                found.append(info)
            except Exception as exc:  # noqa: BLE001
                log.info("could not read %s: %s", loc, exc)
    return found


def parse_device_description(xml: str) -> dict[str, str]:
    """Pull the friendly name and camera service URL out of the UPnP device description."""
    name = re.search(r"<friendlyName>(.*?)</friendlyName>", xml, re.S)
    endpoint = None
    for svc in re.finditer(r"<av:X_ScalarWebAPI_Service>(.*?)</av:X_ScalarWebAPI_Service>", xml, re.S):
        block = svc.group(1)
        stype = re.search(r"<av:X_ScalarWebAPI_ServiceType>(.*?)<", block)
        url = re.search(r"<av:X_ScalarWebAPI_ActionList_URL>(.*?)<", block)
        if stype and url and stype.group(1).strip() == "camera":
            endpoint = url.group(1).strip()
    return {"name": name.group(1).strip() if name else "Sony camera", "endpoint": endpoint or ""}


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------
class SonyRemoteApiCamera(Camera):
    driver = "sony_remote_api"
    driver_label = "Sony (older Wi-Fi API, e.g. A7 III)"

    # Remote API method names per setting: (getAvailable*, set*)
    SETTING_METHODS = {
        "iso": ("getAvailableIsoSpeedRate", "setIsoSpeedRate"),
        "shutter": ("getAvailableShutterSpeed", "setShutterSpeed"),
        "aperture": ("getAvailableFNumber", "setFNumber"),
        "white_balance": ("getAvailableWhiteBalance", "setWhiteBalance"),
    }
    # Reads just the current value, for when the camera won't list the choices
    CURRENT_METHODS = {"iso": "getIsoSpeedRate", "shutter": "getShutterSpeed", "aperture": "getFNumber"}
    LIVEVIEW_STALL = 4.0  # seconds without any picture data before we reconnect
    SETTINGS_RETRY = 5.0  # seconds between tries to get a missing list of choices

    def __init__(self, cam_id, name, options=None):
        super().__init__(cam_id, name, options)
        self.endpoint: str | None = self.options.get("endpoint") or None
        self._session: aiohttp.ClientSession | None = None
        self._rpc_id = 0
        self._api_list: set[str] = set()
        self._lv_sizes: list[str] = []          # live view sizes the camera offers, e.g. ["L", "M"]
        self._lv_size: str | None = None        # the size in use (None: the camera's default)
        self._lv_restart = asyncio.Event()
        self.enable_preview(self._saves_text(), throttle=True)

    # ----- preview quality --------------------------------------------------
    def _saves_text(self) -> str:
        if {"L", "M"} <= set(self._lv_sizes):
            return ("Light and Minimal ask the camera for its smaller live view, which is less Wi-Fi data. "
                    "Frame rate and JPEG quality only save work on this computer and data to viewers.")
        return ("Work on this computer and data to viewers only: "
                + ("this camera sends one live view size, so its Wi-Fi data stays the same."
                   if self._lv_sizes or self._api_list else "the camera's Wi-Fi data stays the same."))

    def _wanted_lv_size(self) -> str | None:
        if {"L", "M"} <= set(self._lv_sizes):
            return "M" if self.preview.half else "L"
        return None

    async def preview_changed(self) -> None:
        if self._wanted_lv_size() != self._lv_size and self.state.connected:
            self._lv_restart.set()

    async def _read_lv_sizes(self) -> None:
        self._lv_sizes = []
        if "getAvailableLiveviewSize" in self._api_list and "startLiveviewWithSize" in self._api_list:
            try:
                res = await self.call("getAvailableLiveviewSize")
                self._lv_sizes = [str(x) for x in (res[1] if len(res) > 1 else [])]
            except CameraError as exc:
                log.info("camera %s: no live view sizes (%s)", self.id, exc)
        log.info("camera %s live view sizes: %s", self.id, ", ".join(self._lv_sizes) or "only one")
        self.preview_saves = self._saves_text()
        self.refresh_preview_extra(notify=False)

    async def _start_liveview(self) -> str:
        want = self._wanted_lv_size()
        if want:
            lv = await self.call("startLiveviewWithSize", [want])
        else:
            lv = await self.call("startLiveview")
        self._lv_size = want
        self.shaper.source_half = want == "M"
        return lv[0]

    # ----- JSON-RPC -------------------------------------------------------
    async def call(self, method: str, params: list | None = None, version: str = "1.0",
                   timeout: float = 10) -> list[Any]:
        if not self._session or not self.endpoint:
            raise CameraError("Not connected")
        self._rpc_id += 1
        body = {"method": method, "params": params or [], "id": self._rpc_id, "version": version}
        url = self.endpoint.rstrip("/") + "/camera"
        async with self._session.post(url, json=body, timeout=aiohttp.ClientTimeout(total=timeout, sock_connect=4)) as r:
            data = await r.json(content_type=None)
        if "error" in data:
            code, msg = (data["error"] + [None, None])[:2]
            raise SonyApiError(method, code, msg)
        return data.get("result") or data.get("results") or []

    def _has(self, method: str) -> bool:
        return not self._api_list or method in self._api_list

    # ----- main loop ------------------------------------------------------
    async def _run(self) -> None:
        try:
            await self._run_inner()
        except aiohttp.ClientConnectorError:
            raise CameraError(f"Can't reach the camera at {self.endpoint}. Is this device on its Wi-Fi?")
        except asyncio.TimeoutError:
            raise CameraError("The camera stopped responding")
        except aiohttp.ClientError as exc:
            log.info("camera %s: %r", self.id, exc)
            raise CameraError("Lost the connection to the camera")

    async def _run_inner(self) -> None:
        async with aiohttp.ClientSession() as session:
            self._session = session
            try:
                if not self.endpoint:
                    cams = await discover()
                    if not cams or not cams[0]["endpoint"]:
                        raise CameraError("No Sony camera found. Is this device on the camera's Wi-Fi? If you use a VPN, turn it off.")
                    self.endpoint = cams[0]["endpoint"]
                    self.state.model = cams[0]["name"]

                apis = await self.call("getAvailableApiList")
                self._api_list = set(apis[0]) if apis else set()
                if "startRecMode" in self._api_list:
                    await self.call("startRecMode")
                    await asyncio.sleep(1.0)  # camera needs a moment to switch
                    apis = await self.call("getAvailableApiList")
                    self._api_list = set(apis[0]) if apis else self._api_list

                try:
                    info = await self.call("getApplicationInfo")
                    self.state.model = self.state.model or (info[0] if info else None)
                except CameraError:
                    pass

                log.info("camera %s offers: %s", self.id, ", ".join(sorted(self._api_list)))
                await self._refresh_settings()
                await self._read_storage()
                await self._read_lv_sizes()
                lv_url = await self._start_liveview()
                self.state.connected = True
                self.state.connecting = False
                self.notify()

                # Only losing the picture counts as losing the camera.
                helpers = [asyncio.create_task(self._events()),
                           asyncio.create_task(self._retry_missing_settings())]
                try:
                    while True:
                        await self._liveview(lv_url)   # returns when the preview needs another size
                        try:
                            await self.call("stopLiveview")
                        except CameraError as exc:
                            log.info("camera %s: stopLiveview: %s", self.id, exc)
                        lv_url = await self._start_liveview()
                finally:
                    for task in helpers:
                        task.cancel()
                    await asyncio.gather(*helpers, return_exceptions=True)
            finally:
                self._session = None

    async def _liveview(self, url: str) -> None:
        """Pass live view frames on until the stream ends (raises) or another size is wanted (returns)."""
        self._lv_restart.clear()
        stream = asyncio.ensure_future(self._read_liveview(url))
        restart = asyncio.ensure_future(self._lv_restart.wait())
        try:
            await asyncio.wait({stream, restart}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            restart.cancel()
            if not stream.done():
                stream.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stream
        if stream.done() and not stream.cancelled():
            stream.result()   # raises why it ended

    async def _read_liveview(self, url: str) -> None:
        assert self._session
        parser = LiveviewParser()
        async with self._session.get(url, timeout=aiohttp.ClientTimeout(
                total=None, sock_connect=4, sock_read=self.LIVEVIEW_STALL)) as r:
            async for chunk in r.content.iter_chunked(65536):
                for jpeg in parser.feed(chunk):
                    await self.push_frame(jpeg)
        raise CameraError("Live view stream ended")

    async def _events(self) -> None:
        """Long-poll getEvent so we hear about changes made on the camera body.

        Errors here never drop the live view. The A7 III answers with a timeout
        error about every 15 s when nothing has changed, which is normal.
        """
        first = True
        while True:
            try:
                ev = await self.call("getEvent", [not first], version="1.0", timeout=40)
                first = False
                if self._apply_event(ev):
                    self.notify()
            except SonyApiError as exc:
                if exc.code != ERR_TIMEOUT:
                    log.info("camera %s: %s", self.id, exc)
                    await asyncio.sleep(1)
                await asyncio.sleep(0.1)
            except asyncio.TimeoutError:
                pass
            except Exception as exc:  # noqa: BLE001 - the live view decides if the camera is gone
                log.info("camera %s: lost touch with camera events: %r", self.id, exc)
                first = True
                await asyncio.sleep(1)

    async def _retry_missing_settings(self) -> None:
        """Some choices aren't offered straight away or in every camera mode. Keep asking."""
        while True:
            await asyncio.sleep(self.SETTINGS_RETRY)
            missing = [k for k in self.SETTING_METHODS if not self.state.options.get(k)]
            if not missing:
                continue
            try:
                await self._refresh_settings(missing, quiet=True)
                self.notify()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass

    def _apply_event(self, ev: list[Any]) -> bool:
        changed = False
        for item in ev:
            items = item if isinstance(item, list) else [item]
            for d in items:
                if not isinstance(d, dict):
                    continue
                t = d.get("type")
                if t == "availableApiList":
                    self._api_list = set(d.get("names", []))
                elif t == "cameraStatus":
                    rec = d.get("cameraStatus") == "MovieRecording"
                    changed |= rec != self.state.recording
                    self.state.recording = rec
                elif t == "exposureMode":
                    log.info("camera %s exposure mode: %s", self.id, d.get("currentExposureMode"))
                elif t == "batteryInfo":
                    info = (d.get("batteryInfo") or [{}])[0]
                    num, den = info.get("levelNumer", -1), info.get("levelDenom", -1)
                    if num >= 0 and den > 0:
                        self.state.battery = round(100 * num / den)
                        changed = True
                    if "additionalStatus" in info:
                        self.state.charging = info.get("additionalStatus") == "charging"
                elif t == "storageInformation":
                    changed |= self._apply_storage(items)
                    break
                elif t == "isoSpeedRate":
                    changed |= self._set_current("iso", d.get("currentIsoSpeedRate"),
                                                 d.get("isoSpeedRateCandidates"))
                elif t == "shutterSpeed":
                    changed |= self._set_current("shutter", d.get("currentShutterSpeed"),
                                                 d.get("shutterSpeedCandidates"))
                elif t == "fNumber":
                    cands = d.get("fNumberCandidates")
                    changed |= self._set_current("aperture", _fmt_f(d.get("currentFNumber")),
                                                 [f for c in cands if (f := _fmt_f(c))] if cands else None)
                elif t == "whiteBalance":
                    changed |= self._set_current("white_balance",
                                                 WB_LABELS.get(d.get("currentWhiteBalanceMode"),
                                                               d.get("currentWhiteBalanceMode")), None)
        return changed

    def _apply_storage(self, entries: list[Any]) -> bool:
        """getEvent / getStorageInformation: recordableTime is minutes of movie left (-1 = unknown)."""
        infos = [e for e in entries if isinstance(e, dict)]
        if not infos:
            return False
        info = next((e for e in infos if e.get("recordTarget")), infos[0])
        sid = str(info.get("storageID") or "")
        shots = info.get("numberOfRecordableImages")
        mins = info.get("recordableTime")
        if sid == "No Media" or not sid:
            new = storage_info(status="No card")
        else:
            new = storage_info(seconds=mins * 60 if isinstance(mins, (int, float)) and mins >= 0 else None,
                               shots=shots if isinstance(shots, int) else None,
                               slot=info.get("storageDescription") or None)
            if new["minutes"] is None and new["shots"] is None:
                return False
        if same_storage(new, self.state.storage):
            return False
        self.state.storage = new
        return True

    async def _read_storage(self) -> None:
        if "getStorageInformation" not in self._api_list:
            return
        try:
            res = await self.call("getStorageInformation")
        except (CameraError, asyncio.TimeoutError) as exc:
            log.info("camera %s: getStorageInformation: %s", self.id, exc)
            return
        if res and isinstance(res[0], list):
            self._apply_storage(res[0])
            log.info("camera %s card: %s", self.id, self.state.storage)

    def _set_current(self, key: str, value: Any, candidates: list | None) -> bool:
        if value is None:
            return False
        self.state.settings[key] = str(value)
        if candidates:
            self.state.options[key] = [str(c) for c in candidates]
        return True

    async def _refresh_settings(self, keys: list[str] | None = None, quiet: bool = False) -> None:
        for key in keys or self.SETTING_METHODS:
            getter = self.SETTING_METHODS[key][0]
            try:
                if not self._has(getter):
                    raise CameraError(f"{getter} isn't offered right now")
                res = await self.call(getter)
            except CameraError as exc:
                if not quiet:
                    log.info("camera %s: %s", self.id, exc)
                await self._refresh_current(key)
                continue
            if key == "white_balance":
                cur = res[0].get("whiteBalanceMode") if res and isinstance(res[0], dict) else None
                modes = [m.get("whiteBalanceMode") for m in (res[1] if len(res) > 1 else [])]
                self.state.settings[key] = WB_LABELS.get(cur, cur or "?")
                self.state.options[key] = [WB_LABELS.get(m, m) for m in modes if m]
            elif key == "aperture":
                self.state.settings[key] = (_fmt_f(res[0]) if res else None) or "?"
                self.state.options[key] = [f for v in (res[1] if len(res) > 1 else []) if (f := _fmt_f(v))]
            else:
                self.state.settings[key] = str(res[0]) if res else "?"
                self.state.options[key] = [str(v) for v in (res[1] if len(res) > 1 else [])]

    async def _refresh_current(self, key: str) -> None:
        """Show the value even if the camera won't say which others can be picked."""
        getter = self.CURRENT_METHODS.get(key)
        if not getter or not self._has(getter):
            return
        try:
            res = await self.call(getter)
        except CameraError:
            return
        if res and res[0]:
            self.state.settings[key] = (_fmt_f(res[0]) if key == "aperture" else str(res[0])) or "?"

    # ----- control ----------------------------------------------------------
    async def set_setting(self, key: str, value: str) -> None:
        if self.handles_preview(key):
            return await self.set_preview(key, value)
        if key not in self.SETTING_METHODS:
            raise CameraError(f"Unknown setting {key}")
        setter = self.SETTING_METHODS[key][1]
        if key == "white_balance":
            params = [WB_FROM_LABEL.get(value, value), False, -1]
        elif key == "aperture":
            params = [value.lstrip("F")]
        else:
            params = [value]
        await self.call(setter, params)
        self.state.settings[key] = value
        self.notify()

    async def set_recording(self, recording: bool) -> None:
        if recording:
            # Movie recording needs the camera in movie shoot mode.
            if self._has("setShootMode"):
                try:
                    await self.call("setShootMode", ["movie"])
                except CameraError as exc:
                    log.info("setShootMode: %s", exc)
            await self.call("startMovieRec")
        else:
            await self.call("stopMovieRec")
        self.state.recording = recording
        self.notify()


def _fmt_f(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v)
    return s if s.startswith("F") else f"F{s}"
