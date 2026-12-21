"""Sony Camera Remote SDK driver (newer cameras, e.g. A7 IV, A7S III, FX3, A1).

Sony's Camera Remote SDK ("CrSDK") is a C++ library. Its licence does not
allow us to ship it, so it lives outside this repo: you download it from Sony
and build the small helper program in ``bridge/`` against it (see
``docs/sony-sdk.md``).

This driver starts one helper process per camera and talks to it over
stdin/stdout:

  Python -> bridge : one JSON object per line, e.g.
                     {"cmd": "connect", "ip": "192.168.1.51", "user": "...", ...}
                     {"cmd": "set", "prop": "iso", "value": 800}
                     {"cmd": "record", "on": true}
  bridge -> Python : framed binary messages:
                     1 byte type ('J' = JSON event, 'F' = JPEG frame),
                     4 byte big-endian length, payload.

How the A7 IV connects over Wi-Fi: unlike the A7 III, it joins *your* Wi-Fi
network (Menu > Network > Wi-Fi > Access Point Settings, then "Remote Shoot
Function > PC Remote > Wi-Fi Direct off / Access Point" connection). So any
number of A7 IVs can share one Wi-Fi network with the Pi. Newer firmware asks
for SSH authentication: set the camera's user name and password in the
camera's options (``user``, ``password``), and accept its fingerprint once.

The raw values the SDK uses are converted to display strings in this file
(see the ``format_*`` functions), which keeps the C++ helper simple.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Camera, CameraError
from .runtime import same_storage, storage_info

log = logging.getLogger(__name__)

DEFAULT_BRIDGE_NAMES = ("multicam-crsdk-bridge",)

# --------------------------------------------------------------------------
# Value formatting (SDK raw value <-> UI label)
# --------------------------------------------------------------------------
ISO_AUTO = 0xFFFFFF

WB_NAMES = {
    0x0000: "Auto",
    0x0001: "Underwater",
    0x0011: "Daylight",
    0x0012: "Shade",
    0x0013: "Cloudy",
    0x0014: "Tungsten",
    0x0020: "Fluor. warm",
    0x0021: "Fluor. cool",
    0x0022: "Fluor. day white",
    0x0023: "Fluor. daylight",
    0x0030: "Flash",
    0x0100: "Kelvin",
    0x0101: "Custom 1",
    0x0102: "Custom 2",
    0x0103: "Custom 3",
    0x0104: "Custom",
}


def format_iso(raw: int) -> str:
    v = raw & 0xFFFFFF
    return "AUTO" if v == ISO_AUTO else str(v)


def format_shutter(raw: int) -> str:
    if raw == 0:
        return "BULB"
    num, den = raw >> 16, raw & 0xFFFF
    if den == 0:
        return "?"
    if num == 1 and den > 1:
        return f"1/{den}"
    secs = num / den
    return f'{secs:g}"'


def format_aperture(raw: int) -> str:
    if raw in (0, 0xFFFF, 0xFFFE, 0xFFFD):
        return "--"
    f = raw / 100
    return f"F{f:.1f}" if f < 10 else f"F{f:.0f}"


def format_wb(raw: int) -> str:
    return WB_NAMES.get(raw, f"0x{raw:04X}")


FORMATTERS = {
    "iso": format_iso,
    "shutter": format_shutter,
    "aperture": format_aperture,
    "white_balance": format_wb,
}

UNTAKEN32 = 0xFFFFFFFF          # the SDK's "no value" for 32-bit readings
UNTAKEN16 = 0xFFFF
SLOT_PROBLEMS = {1: "No card", 2: "Card error", 3: "Card locked", 4: "Card needs repair", 5: "Reading card…",
                 6: "Card locked", 7: "Card needs formatting", 8: "Card is read-only"}
BATTERY_UNIT_MINUTES = 1        # CrBatteryRemainDisplayUnit_minute: BatteryRemain is in minutes
USB_POWER = 0x00010000          # CrBatteryLevel_*_PowerSupply: running on USB power
POWER_SOURCE_BATTERY = 2        # CrPowerSource_Battery (1 = DC, 3 = PoE)


def _val(props: dict[str, Any], key: str) -> int | None:
    p = props.get(key)
    if not p or p.get("value") is None:
        return None
    try:
        return int(p["value"])
    except (TypeError, ValueError):
        return None


def card_from_props(props: dict[str, Any]) -> dict[str, Any] | None:
    """Slot 1 (else slot 2) from MediaSLOTn_Status / _RemainingTime (seconds) / _RemainingNumber."""
    for slot in ("slot1", "slot2"):
        status = _val(props, f"{slot}_status")
        secs = _val(props, f"{slot}_time")
        shots = _val(props, f"{slot}_shots")
        if status is None and secs is None:
            continue
        if status not in (None, 0, UNTAKEN16):
            if slot == "slot1" and _val(props, "slot2_status") == 0:
                continue                       # slot 1 empty, slot 2 has a card
            return storage_info(status=SLOT_PROBLEMS.get(status, "Card problem"), slot=f"Slot {slot[-1]}")
        return storage_info(seconds=secs if secs is not None and secs != UNTAKEN32 else None,
                            shots=shots if shots is not None and shots != UNTAKEN32 else None,
                            slot=f"Slot {slot[-1]}")
    return None


def read_messages(buf: bytearray) -> list[tuple[str, bytes]]:
    """Pop complete framed messages off ``buf``."""
    out = []
    while len(buf) >= 5:
        kind = chr(buf[0])
        (length,) = struct.unpack(">I", buf[1:5])
        if len(buf) < 5 + length:
            break
        out.append((kind, bytes(buf[5 : 5 + length])))
        del buf[: 5 + length]
    return out


def find_bridge(explicit: str | None = None) -> str | None:
    if explicit and Path(explicit).exists():
        return explicit
    env = os.environ.get("MULTICAM_CRSDK_BRIDGE")
    if env and Path(env).exists():
        return env
    exe = "multicam-crsdk-bridge" + (".exe" if sys.platform == "win32" else "")
    build = Path(__file__).resolve().parents[2] / "bridge" / "build"
    # scripts/build-bridge-windows.ps1 builds into the user's home folder, so
    # Sony's files never end up inside the source tree.
    for folder in (Path.home() / ".multicam" / "bridge", build, build / "Release"):
        if (folder / exe).exists():
            return str(folder / exe)
    for name in DEFAULT_BRIDGE_NAMES:
        p = shutil.which(name)
        if p:
            return p
    return None


def bridge_command(bridge: str) -> list[str]:
    """Windows can't run a .py file directly, so start the fake bridge with Python."""
    return [sys.executable, bridge] if bridge.lower().endswith(".py") else [bridge]


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------
class SonyCrSdkCamera(Camera):
    driver = "sony_crsdk"
    driver_label = "Sony (Camera Remote SDK, e.g. A7 IV)"

    def __init__(self, cam_id, name, options=None):
        super().__init__(cam_id, name, options)
        self._proc: asyncio.subprocess.Process | None = None
        # raw value lists per setting so we can map labels back to raw values
        self._raw_options: dict[str, list[int]] = {}
        self._pending: dict[int, asyncio.Future] = {}
        self._req = 0
        self._lost: asyncio.Future | None = None  # set when the SDK says the camera has gone
        # The helper fetches live view frames at the rate it is given, so a lower frame rate means
        # less data from the camera. Size and JPEG quality are re-encoded here.
        self.enable_preview("A lower frame rate fetches fewer pictures from the camera (less data on "
                            "the network or USB). Size and JPEG quality only save work on this computer "
                            "and data to viewers.", throttle=False)
        self._live = False

    def _lv_fps(self) -> int:
        return max(1, int(self.preview.fps_limit(float(self.options.get("fps", 30)))))

    async def preview_changed(self) -> None:
        if self._live and self._proc:
            try:
                await self._send({"cmd": "liveview", "on": True, "fps": self._lv_fps()})
            except (CameraError, asyncio.TimeoutError, OSError) as exc:
                log.info("camera %s: couldn't change the live view rate: %s", self.id, exc)

    async def _send(self, msg: dict[str, Any], wait: bool = True, timeout: float = 10) -> dict:
        if not self._proc or not self._proc.stdin:
            raise CameraError("Camera bridge not running")
        self._req += 1
        msg = {**msg, "req": self._req}
        fut = asyncio.get_running_loop().create_future()
        if wait:
            self._pending[self._req] = fut
        self._proc.stdin.write((json.dumps(msg) + "\n").encode())
        await self._proc.stdin.drain()
        if not wait:
            return {}
        try:
            reply = await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(msg["req"], None)
        if not reply.get("ok", False):
            raise CameraError(reply.get("error", "Camera refused the command"))
        return reply

    async def _run(self) -> None:
        bridge = find_bridge(self.options.get("bridge"))
        if not bridge:
            raise CameraError(
                "Sony SDK helper not built yet. See docs/sony-sdk.md to build bridge/ "
                "with Sony's Camera Remote SDK."
            )
        self._proc = await asyncio.create_subprocess_exec(
            *bridge_command(bridge),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # no black console window per camera on Windows (0 elsewhere)
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._lost = asyncio.get_running_loop().create_future()
        reader = asyncio.create_task(self._read_loop())
        stderr = asyncio.create_task(self._stderr_loop())
        try:
            connect = {
                "cmd": "connect",
                "ip": self.options.get("ip", ""),
                "mac": self.options.get("mac", ""),
                "usb": bool(self.options.get("usb", False)),
                "user": self.options.get("user", ""),
                "password": self.options.get("password", ""),
                "fingerprint": self.options.get("fingerprint", ""),
            }
            reply = await self._send(connect, timeout=30)
            self.state.model = reply.get("model") or self.state.model
            if reply.get("fingerprint") and not self.options.get("fingerprint"):
                # Remember it so we don't need to accept it again.
                self.options["fingerprint"] = reply["fingerprint"]
            self.state.connected = True
            self.state.connecting = False
            self.notify()
            await self._send({"cmd": "liveview", "on": True, "fps": self._lv_fps()})
            self._live = True
            # runs until the helper exits or the camera goes; then we start afresh
            await asyncio.wait({reader, self._lost}, return_when=asyncio.FIRST_COMPLETED)
            raise CameraError(self._lost.result() if self._lost.done() else "Camera bridge stopped")
        finally:
            self._live = False
            reader.cancel()
            stderr.cancel()
            if self._proc.returncode is None:
                # Closing stdin asks the helper to disconnect properly, so the
                # camera doesn't think it's still in use. Force it if it hangs.
                try:
                    self._proc.stdin.close()
                    await asyncio.wait_for(self._proc.communicate(), 3)
                except (asyncio.TimeoutError, OSError, ValueError, RuntimeError):
                    self._proc.kill()
                    await self._proc.wait()
            self._proc = None

    async def _read_loop(self) -> None:
        assert self._proc and self._proc.stdout
        buf = bytearray()
        while True:
            chunk = await self._proc.stdout.read(262144)
            if not chunk:
                return
            buf += chunk
            for kind, payload in read_messages(buf):
                if kind == "F":
                    await self.push_frame(payload)
                elif kind == "J":
                    try:
                        self._handle_event(json.loads(payload))
                    except Exception:  # noqa: BLE001
                        log.exception("bad message from bridge")

    async def _stderr_loop(self) -> None:
        assert self._proc and self._proc.stderr
        async for line in self._proc.stderr:
            log.info("[bridge %s] %s", self.id, line.decode(errors="replace").rstrip())

    def _handle_event(self, ev: dict[str, Any]) -> None:
        if "req" in ev and ev["req"] in self._pending:
            fut = self._pending[ev["req"]]
            if not fut.done():
                fut.set_result(ev)
            return
        kind = ev.get("event")
        if kind == "props":
            self.apply_props(ev.get("props", {}))
            self.notify()
        elif kind == "info":
            if ev.get("model"):
                self.state.model = ev["model"]
            if ev.get("fingerprint") and not self.options.get("fingerprint"):
                self.options["fingerprint"] = ev["fingerprint"]
            self.notify()
        elif kind == "disconnected":
            if self._lost and not self._lost.done():
                self._lost.set_result(ev.get("reason", "Camera disconnected"))
        elif kind == "error":
            self.state.error = ev.get("message")
            self.notify()

    def apply_props(self, props: dict[str, Any]) -> None:
        """Apply a props event: {"iso": {"value": raw, "values": [raw...]}, ...}."""
        for key, fmt in FORMATTERS.items():
            p = props.get(key)
            if not p:
                continue
            if "value" in p:
                self.state.settings[key] = fmt(int(p["value"]))
            if p.get("values"):
                raw = [int(v) for v in p["values"]]
                self._raw_options[key] = raw
                self.state.options[key] = [fmt(v) for v in raw]
        minutes_unit = _val(props, "battery_unit") == BATTERY_UNIT_MINUTES
        if "battery" in props and props["battery"].get("value") is not None:
            b = int(props["battery"]["value"])
            if minutes_unit:     # some bodies are set to show minutes instead of percent
                self.state.battery_minutes = b if b != UNTAKEN16 else None
            else:
                self.state.battery = b if 0 <= b <= 100 else None
        mins = _val(props, "battery_minutes")
        if mins is not None and not minutes_unit:
            self.state.battery_minutes = mins if mins != UNTAKEN32 else None
        level, source = _val(props, "battery_level"), _val(props, "power_source")
        if level is not None and level < 0xFFFFFFF0:
            self.state.charging = bool(level & USB_POWER)
        elif source is not None:
            self.state.charging = source != POWER_SOURCE_BATTERY
        if any(k.startswith("slot") for k in props):
            card = card_from_props(props)
            if not same_storage(card, self.state.storage):
                self.state.storage = card
        if "recording" in props:
            self.state.recording = int(props["recording"].get("value", 0)) == 1
        if "width" in props:
            self.state.width = props["width"].get("value")
            self.state.height = props.get("height", {}).get("value")

    async def set_setting(self, key: str, value: str) -> None:
        if self.handles_preview(key):
            return await self.set_preview(key, value)
        if key not in FORMATTERS:
            raise CameraError(f"Unknown setting {key}")
        labels = self.state.options.get(key, [])
        raws = self._raw_options.get(key, [])
        if value not in labels or len(labels) != len(raws):
            raise CameraError(f"{value} is not available on this camera right now")
        raw = raws[labels.index(value)]
        await self._send({"cmd": "set", "prop": key, "value": raw})
        self.state.settings[key] = value
        self.notify()

    async def set_recording(self, recording: bool) -> None:
        await self._send({"cmd": "record", "on": recording})
        self.state.recording = recording
        self.notify()
