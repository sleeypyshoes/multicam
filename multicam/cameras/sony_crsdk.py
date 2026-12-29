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

from . import sony_settings as ss
from .base import (FOCUS_POINT, FOCUS_RESET, KELVIN_KEY, SETTING_LABELS, Camera, CameraError, extra_setting,
                   kelvin_note, parse_point, snap_kelvin)
from .runtime import same_storage, storage_info

log = logging.getLogger(__name__)

# CrError_Connect_ConnectIP: the network connection was refused, before any login. Seen on a real A7 IV
# that another machine (the Pi) was already connected to. Worded here, not only in the helper, because
# the helper is built separately and an update of the app doesn't replace it.
NO_NETWORK_CONNECTION = "(0x8202)"
IN_USE_OR_AWAY = ("The camera didn't accept the connection (0x8202). It may already be connected to another device, "
                  "such as your Pi or another computer: turn it off in Multicam there, then try again. If not, "
                  "check that PC Remote is on and that the camera's IP address hasn't changed.")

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
    0x0020: "Fluorescent",
    0x0021: "Fluor. warm",
    0x0022: "Fluor. cool",
    0x0023: "Fluor. day white",
    0x0024: "Fluor. daylight",
    0x0030: "Flash",
    0x0100: "Kelvin",
    0x0101: "Custom 1",
    0x0102: "Custom 2",
    0x0103: "Custom 3",
    0x0104: "Custom",
}


def format_iso(raw: int) -> str:
    v = raw & 0xFFFFFF
    nr = {1: " NR", 2: " NR+"}.get((raw >> 24) & 0xF, "")   # multi frame noise reduction (photos)
    return ("AUTO" if v == ISO_AUTO else str(v)) + nr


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
CONFIRM_WAIT = 3.0              # seconds to wait for the camera to report a changed value
HALF_PRESS = 0.8                # seconds "Focus now" holds the shutter button half-way
OLD_HELPER_POLL = 5.0           # seconds between looks at what an old helper doesn't tell by itself
MAG_STEP = 40                   # how far one press moves the focus magnifier, on Sony's 640 x 480 grid
WB_KELVIN = 0x0100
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
        self._props: dict[str, Any] = {}      # the last properties from the helper, raw
        self._props_changed = asyncio.Event()
        self._dumped: dict[str, Any] = {}     # what only an old helper's dump has (sony_settings.BY_NUMBER)
        self._point: list[float] | None = None        # where the picture was last tapped
        self._lens: list[list[float | None]] = []     # the lens's distances: [[focus position, metres], ...]
        self._held = False                            # the camera is holding a tapped spot
        self._area_before: int | None = None          # focus area before a tap switched it to a spot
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
        self._dumped = {}
        old_helper = None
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
            try:
                reply = await self._send(connect, timeout=30)
            except CameraError as exc:
                if NO_NETWORK_CONNECTION in str(exc):
                    raise CameraError(IN_USE_OR_AWAY) from None
                raise
            self.state.model = reply.get("model") or self.state.model
            if reply.get("fingerprint") and not self.options.get("fingerprint"):
                # Remember it so we don't need to accept it again.
                self.options["fingerprint"] = reply["fingerprint"]
            self.state.connected = True
            self.state.connecting = False
            self.notify()
            await self._send({"cmd": "liveview", "on": True, "fps": self._lv_fps()})
            self._live = True
            old_helper = asyncio.create_task(self._ask_old_helper())
            # runs until the helper exits or the camera goes; then we start afresh
            await asyncio.wait({reader, self._lost}, return_when=asyncio.FIRST_COMPLETED)
            raise CameraError(self._lost.result() if self._lost.done() else "Camera bridge stopped")
        finally:
            self._live = False
            reader.cancel()
            stderr.cancel()
            if old_helper:
                old_helper.cancel()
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

    async def _ask_old_helper(self) -> None:
        """Reads what is in the picture profile through a helper that is older than those settings. Ends at once with a
        newer one, or a camera without them."""
        seen = False
        while True:
            await asyncio.sleep(OLD_HELPER_POLL if self._dumped else min(1.0, OLD_HELPER_POLL))
            if not self._props or _val(self._props, "picture_profile") == 0:      # off: there is no gamma to read
                continue
            told = {name for name in ss.BY_NUMBER.values() if name in self._props and name not in self._dumped}
            if ss.IN_PROFILE[0][0] in told:
                return
            try:
                found = ss.from_dump((await self._send({"cmd": "dump"})).get("all") or {})
                found = {k: v for k, v in found.items() if k not in told}
            except (CameraError, asyncio.TimeoutError, OSError) as exc:
                log.info("camera %s: the helper can't list every setting: %s", self.id, exc)
                return
            seen = seen or bool(found)
            if not seen:
                return
            if found != self._dumped:
                kept = {k: v for k, v in self._props.items() if k not in self._dumped}
                self._dumped = found
                self.apply_props(kept)
                self.notify()

    def _handle_event(self, ev: dict[str, Any]) -> None:
        if "req" in ev and ev["req"] in self._pending:
            fut = self._pending[ev["req"]]
            if not fut.done():
                fut.set_result(ev)
            return
        kind = ev.get("event")
        if kind == "props":
            self.apply_props(ev.get("props", {}))
            self._props_changed.set()
            self.notify()
        elif kind == "lens":
            self._lens = ss.lens_scale(ev.get("scale") or [])
            if ev.get("model") != self.state.lens:
                self.state.lens = ev.get("model") or None
                log.info("camera %s: lens %s, %d distances", self.id, self.state.lens or "unknown", len(self._lens))
            self._refresh_extra()
            self.notify()
        elif kind == "boxes":
            self.set_focus_boxes(ss.boxes_from_event(ev.get("boxes") or []))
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
        if _val(props, "picture_profile") != _val(self._props, "picture_profile"):
            self._dumped = {}       # they belonged to the other profile
        self._props = props = {**self._dumped, **props}
        for key, fmt in FORMATTERS.items():
            p = props.get(key)
            if not p:
                continue
            if "value" in p:
                self.state.settings[key] = fmt(int(p["value"]))
            # Nothing to pick from while the camera has it locked (its mode, or a dial or ring)
            by_label = {fmt(v): v for v in reversed(ss.choices(p))} if p.get("writable", True) else {}
            labels = [t for t in dict.fromkeys(fmt(v) for v in ss.choices(p)) if t in by_label]
            self._raw_options[key] = [by_label[t] for t in labels]
            self.state.options[key] = labels
        self._refresh_extra()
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
            self.rolling.said(int(props["recording"].get("value", 0)) == 1)
        if "width" in props:
            self.state.width = props["width"].get("value")
            self.state.height = props.get("height", {}).get("value")

    # ----- the camera's other settings (sony_settings.py) ------------------------------
    def _refresh_extra(self) -> None:
        props, kelvin = self._props, self._kelvin_extra()
        extra = [kelvin] if kelvin else []
        for d in ss.SETTINGS:
            raw, _, writable, _ = ss.parse(props.get(d.name))
            if raw is None:
                continue
            options = list(dict.fromkeys(d.text(v) for v in ss.choices(props[d.name])))
            value = d.text(raw)
            kind = d.type if d.type != "toggle" or sorted(options) == ["Off", "On"] else "choice"
            if kind == "text":
                extra.append(extra_setting(d.key, d.label, d.group, kind, value=value))
                continue
            locked = not writable or len(options) < 2
            why = ss.OLD_HELPER if props[d.name].get("old_helper") else d.locked
            extra.append(extra_setting(d.key, d.label, d.group, kind, value=value, options=options,
                                       readonly=locked, hint=why if locked else d.hint))
            if d.key == "focus_area":
                extra += self._focus_actions(raw, writable)
            if d.key == "magnifier" and not locked and raw >> 32:
                extra.append(extra_setting("magnifier_move", "Move the magnifier", "Focus", "button",
                                           options=["Up", "Down", "Left", "Right"]))
        self.state.extra = extra + [e for e in self.state.extra if e.get("group") == "Preview"]
        self._refresh_touch()

    def _kelvin_extra(self) -> dict[str, Any] | None:
        raw, values, writable, is_range = ss.parse(self._props.get(KELVIN_KEY))
        if raw is None:
            return None
        if len(values) < 2:        # it says what it is, but not what it could be: to be read only
            on = _val(self._props, "white_balance") == WB_KELVIN and raw > 0
            return extra_setting(KELVIN_KEY, "Kelvin", "Exposure", "text", value=f"{raw}K" if on else None, readonly=True,
                                 hint="The camera won't change the colour temperature from here right now")
        lo, hi = values[0], values[1] if is_range else values[-1]
        step = values[2] if is_range and len(values) > 2 else values[1] - values[0]
        on = _val(self._props, "white_balance") == WB_KELVIN
        # Typing a colour temperature switches the white balance to Kelvin first, so it's only locked with that
        can = writable or WB_KELVIN in self._raw_options.get("white_balance", [])
        return extra_setting(KELVIN_KEY, "Kelvin", "Exposure", "range", value=str(raw) if on else None, min=lo, max=hi,
                             step=step or 100, readonly=not can,
                             hint="Setting this switches white balance to Kelvin" if can
                             else "The camera won't change white balance right now")

    def _focus_actions(self, area: int, writable: bool) -> list[dict[str, Any]]:
        """Tracking on/off, focus now, hold, nudge and the focus slider: made from the properties, not one of them."""
        props, out = self._props, []
        mf = _val(props, "focus_mode") == ss.MF
        areas = ss.choices(props["focus_area"])
        if any(a in ss.AREA_OF for a in areas) or area in ss.AREA_OF:
            other = ss.AREA_OF.get(area) or ss.TRACKING_OF.get(area)
            can = writable and other in areas
            out.append(extra_setting("tracking", "Tracking", "Focus", "toggle", value="On" if area in ss.AREA_OF else "Off",
                                     options=["Off", "On"], readonly=not can,
                                     hint="Follows the subject from the focus area" if can
                                     else "The camera won't track with this focus mode or area"))
        if "s1" in props:
            why = "Needs an autofocus mode (the camera is on manual focus)" if mf else None
            out.append(extra_setting("autofocus", "Autofocus", "Focus", "button", options=["Focus now"],
                                     readonly=mf, hint=why))
            out.append(extra_setting("af_hold", "Hold half-press", "Focus", "toggle",
                                     value="On" if _val(props, "s1") == ss.S1_LOCKED else "Off", options=["Off", "On"],
                                     readonly=mf, hint=why or "Like keeping the shutter button half pressed"))
        if "tracking_af_on_enabled" in props:
            can = _val(props, "tracking_af_on_enabled") == 1
            out.append(extra_setting("tracking_af_on", "Track and focus", "Focus", "button", options=["Hold", "Let go"],
                                     readonly=not can, hint=None if can else "The camera won't do this in its current mode"))
        if "near_far" in props:
            can = _val(props, "near_far") == 1
            out.append(extra_setting("focus_nudge", "Move focus", "Focus", "button",
                                     options=["Near 7", "Near 3", "Near 1", "Far 1", "Far 3", "Far 7"], readonly=not can,
                                     hint="Nudges the focus in steps" if can
                                     else "Needs manual focus (MF), and a lens the camera can drive"))
        prop = self._wheel_prop()
        raw, values, can, _ = ss.parse(props.get(prop))
        if prop:
            now = _val(props, f"{prop}_now")
            if not mf:      # moving it switches to manual focus first: autofocus would only pull it back
                can = self._can_go_manual()
            hint = (("Drag to focus by hand" if mf else "Moving it switches to manual focus") if can else
                    "This lens can't be focused from here right now" if mf else ss.FOCUS_LOCKED)
            out.append(extra_setting("focus_position", "Focus position", "Focus", "range",
                                     value=str(raw if now is None else now), min=values[0], max=values[1],
                                     step=(values[2] if len(values) > 2 else 1) or 1, readonly=not can, hint=hint,
                                     scale=self._lens if prop == "follow_focus" else []))
        return out

    def _wheel_prop(self) -> str | None:
        """Which of the camera's two focus positions to use: the one for filming if it can be set, else the other."""
        ranges = []
        for name in ("follow_focus", "focus_position"):
            raw, values, can, is_range = ss.parse(self._props.get(name))
            if raw is not None and is_range and len(values) >= 2 and values[1] > values[0]:
                if can:
                    return name
                ranges.append(name)
        return ranges[0] if ranges else None

    def _can_go_manual(self) -> bool:
        prop = self._props.get("focus_mode")
        return bool(prop) and ss.parse(prop)[2] and ss.MF in ss.choices(prop)

    async def _set_focus_position(self, value: str) -> None:
        try:
            asked = float(value)
        except ValueError:
            raise CameraError(f"{value} isn't a focus position") from None
        if _val(self._props, "focus_mode") != ss.MF:
            await self._set_raw("focus_mode", ss.MF, "the focus mode", lambda v: ss.FOCUS_MODES.get(v, str(v)))
        end = asyncio.get_running_loop().time() + CONFIRM_WAIT
        while not (prop := self._wheel_prop()) or not ss.parse(self._props[prop])[2]:   # it unlocks a moment later
            self._props_changed.clear()
            try:
                await asyncio.wait_for(self._props_changed.wait(), max(0.0, end - asyncio.get_running_loop().time()))
            except asyncio.TimeoutError:
                raise CameraError("The camera is on manual focus now, but won't let the app move this lens") from None
        lo, hi = ss.parse(self._props[prop])[1][:2]
        await self._send({"cmd": "set", "prop": prop, "value": int(min(hi, max(lo, asked)))})

    def _refresh_touch(self) -> None:
        if not any(k in self._props for k in ("remote_touch_enabled", "af_position")):
            self.state.touch = None
            return
        t = ss.touch_state(self._props)
        if self._area_before is not None:
            if _val(self._props, "focus_area") in ss.SPOTS:
                t["reset"] = f"Back to {ss.FOCUS_AREAS.get(self._area_before, 'Wide')}"
            else:
                self._area_before = None     # changed on the camera, or from the settings
        # The camera let go of the tapped spot. (Right after a tap it hasn't said it has it yet: keep that one.)
        if self._held and not t["reset"]:
            self._point = None
        self._held = bool(t["reset"])
        t["point"] = self._point
        self.state.touch = t

    async def _set_raw(self, prop: str, raw: int, what: str, text) -> None:
        """Set one property and wait until the camera reports it: it may take a value and not use it."""
        await self._send({"cmd": "set", "prop": prop, "value": raw})
        end = asyncio.get_running_loop().time() + CONFIRM_WAIT
        while _val(self._props, prop) != raw:
            self._props_changed.clear()
            left = end - asyncio.get_running_loop().time()
            try:
                await asyncio.wait_for(self._props_changed.wait(), max(0.0, left))
            except asyncio.TimeoutError:
                now = _val(self._props, prop)
                raise CameraError(f"The camera didn't change {what} (still {text(now) if now is not None else 'unknown'}). "
                                  "It may be set by a dial, the lens or the camera's mode") from None

    async def set_setting(self, key: str, value: str) -> str | None:
        if self.handles_preview(key):
            await self.set_preview(key, value)
            return None
        if key in FORMATTERS:
            labels, raws = self.state.options.get(key, []), self._raw_options.get(key, [])
            if value not in labels or len(labels) != len(raws):
                raise CameraError(f"{value} is not available on this camera right now")
            await self._set_raw(key, raws[labels.index(value)], SETTING_LABELS[key].lower(), FORMATTERS[key])
            return None
        if key == FOCUS_POINT:
            return await self._focus_at(*parse_point(value))
        if key == FOCUS_RESET:
            return await self._focus_reset()
        entry = self.state.get_extra(key)
        if entry is None:
            raise CameraError(f"Unknown setting {key}")
        if entry["readonly"]:
            raise CameraError(f"{entry['label']}: {entry['hint'] or 'the camera has this locked right now'}")
        if key == KELVIN_KEY:
            return await self._set_kelvin(value, entry)
        if key in ss.BY_KEY:
            d = ss.BY_KEY[key]
            raw = next((v for v in ss.choices(self._props[d.name]) if d.text(v) == value), None)
            if raw is None:
                raise CameraError(f"{value} is not available on this camera right now")
            if key == "magnifier":
                await self._send({"cmd": "set", "prop": key, "value": raw})   # reads back with a position added
            else:
                await self._set_raw(d.name, raw, d.label, d.text)
        else:
            await self._focus_action(key, value)
        return None

    async def _set_kelvin(self, value: str, entry: dict[str, Any]) -> str | None:
        try:
            asked = float(value)
        except ValueError:
            raise CameraError(f"{value} is not a colour temperature") from None
        raw = snap_kelvin(asked, entry["min"], entry["max"], entry["step"])
        if _val(self._props, "white_balance") != WB_KELVIN:
            await self._set_raw("white_balance", WB_KELVIN, "white balance", format_wb)
        await self._set_raw(KELVIN_KEY, raw, "the colour temperature", lambda v: f"{v}K")
        return kelvin_note(asked, raw)

    async def _press(self, button: str, on: bool) -> None:
        await self._send({"cmd": "press", "button": button, "on": on})

    async def _half_press(self) -> None:
        await self._press("s1", True)
        try:
            await asyncio.sleep(HALF_PRESS)
        finally:
            await self._press("s1", False)

    async def _focus_action(self, key: str, value: str) -> None:
        if key == "autofocus":
            await self._half_press()
        elif key == "af_hold":
            await self._press("s1", value == "On")
        elif key == "tracking_af_on":
            await self._press("tracking_af_on", value != "Let go")
        elif key == "tracking":
            area = _val(self._props, "focus_area")
            on = area in ss.AREA_OF
            if on != (value == "On"):
                await self._set_raw("focus_area", (ss.AREA_OF if on else ss.TRACKING_OF)[area], "tracking",
                                    lambda v: ss.FOCUS_AREAS.get(v, str(v)))
        elif key == "focus_nudge":
            way, _, steps = value.partition(" ")
            if way not in ("Near", "Far") or not steps.isdigit() or not 1 <= int(steps) <= 7:
                raise CameraError(f"{value} isn't a focus step")
            await self._send({"cmd": "set", "prop": "near_far", "value": int(steps) * (-1 if way == "Near" else 1)})
        elif key == "focus_position":
            await self._set_focus_position(value)
        elif key == "magnifier_move":
            now = _val(self._props, "magnifier") or 0
            pos = now & 0xFFFFFFFF
            x, y = (320, 240) if pos == 0xFFFFFFFF else (pos >> 16, pos & 0xFFFF)
            dx, dy = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}.get(value, (0, 0))
            x, y = min(639, max(0, x + dx * MAG_STEP)), min(479, max(0, y + dy * MAG_STEP))
            await self._send({"cmd": "set", "prop": "magnifier", "value": (now >> 32 << 32) | (x << 16) | y})
        else:
            raise CameraError(f"Unknown setting {key}")

    # ----- touch to focus -------------------------------------------------------------
    async def _focus_at(self, x: float, y: float) -> str | None:
        t = ss.touch_state(self._props)
        if not t["available"]:
            raise CameraError(t["reason"] or "This camera can't focus where you tap")
        if t["how"] == "spot":     # no touch in this mode: move the focus area there instead
            area = _val(self._props, "focus_area")
            if area not in ss.SPOTS:
                await self._set_raw("focus_area", ss.SPOT_M, "the focus area", lambda v: ss.FOCUS_AREAS.get(v, str(v)))
                self._area_before = area
            pos = (min(639, int(x * 640)) << 16) | min(479, int(y * 480))
            await self._send({"cmd": "set", "prop": "af_position", "value": pos})
            if _val(self._props, "focus_mode") == 2:   # AF-S only focuses when asked; AF-C does it by itself
                await self._half_press()
        else:
            await self._send({"cmd": "touch", "x": round(x, 4), "y": round(y, 4)})
        self._point = [x, y]
        self._refresh_touch()
        self.notify()
        return None

    async def _focus_reset(self) -> None:
        if self._area_before is not None:
            await self._set_raw("focus_area", self._area_before, "the focus area",
                                lambda v: ss.FOCUS_AREAS.get(v, str(v)))
            self._area_before = None
        if _val(self._props, "cancel_touch_enabled") == 1:
            await self._press("cancel_touch", True)
            await self._press("cancel_touch", False)
        self._point = None
        self._refresh_touch()
        self.notify()

    async def set_recording(self, recording: bool) -> None:
        await self._send({"cmd": "record", "on": recording})
        # The camera only says it took the command: wait until it says it's recording (or has stopped)
        known = _val(self._props, "recording") is not None
        end = asyncio.get_running_loop().time() + CONFIRM_WAIT
        while known and (_val(self._props, "recording") == 1) != recording:
            self._props_changed.clear()
            try:
                await asyncio.wait_for(self._props_changed.wait(), max(0.0, end - asyncio.get_running_loop().time()))
            except asyncio.TimeoutError:
                raise CameraError("The camera didn't start recording. Check its card and its mode" if recording
                                  else "The camera didn't stop recording. Stop it on the camera") from None
        self.rolling.told(recording)
        self.notify()
