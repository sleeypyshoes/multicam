"""USB camera driver using libgphoto2 (via the ``gphoto2`` Python package).

Built for the A7 III relay box: a Pi Zero plugged into the camera's USB port
runs this driver, and the monitor connects to the Pi Zero over Wi-Fi (see
``relay.py`` and docs/relay-box.md). It works for any camera libgphoto2 can
remote-control over USB, so it also covers other Sony bodies and many Canon
and Nikon cameras.

Camera setup (A7 III): Menu > Setup > USB Connection > PC Remote, and
Menu > Setup > USB Power Supply > Off (so the camera doesn't drain the Pi's battery).

libgphoto2 is not thread safe, so every call goes through one worker thread.
"""

from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .base import (FOCUS_POINT, FOCUS_RESET, KELVIN_KEY, SETTING_LABELS, Camera, CameraError, extra_setting,
                   kelvin_note, parse_point, snap_kelvin)
from .preview import jpeg_size
from .runtime import bitrate_from_text, same_storage, storage_info

log = logging.getLogger(__name__)

# Our setting name -> libgphoto2 config names to try, in order.
CONFIG_NAMES = {
    "iso": ("iso", "isospeed"),
    "shutter": ("shutterspeed", "shutterspeed2"),
    "aperture": ("f-number", "aperture"),
    "white_balance": ("whitebalance",),
}
BATTERY_NAMES = ("batterylevel",)
MOVIE_NAMES = ("movie", "movierecord")
# Movie recording setting, for the bitrate the card time is worked out at (not offered by the A7 III)
MOVIE_FORMAT_NAMES = ("moviequality", "movieformat", "videoformat", "recordingformat", "moviesetting")
SHOTS_NAMES = ("availableshots",)
# Sony's "Movie Recording State": 0 no, 1 recording, 2 recording failed (libgphoto2's ptp.h names it). "movie" always reads 2.
RECORDING_STATE = "d21d"
STATE_LAG = 8.0      # seconds the camera may take to report a start or a stop
# Sony properties libgphoto2 has no name for. Logged when they change, to learn what they hold.
SONY_PROBE = ("d22e", "d22f", "d230", "d232", "d21d")
# Touch to focus on the A7 III: where its Flexible Spot is, as x << 16 | y on a 640 x 360 grid. The camera
# only uses it in the Flexible Spot focus areas, and keeps the whole spot inside the picture.
SPOT_POSITION = "d232"
SPOT_GRID = (640, 360)
SPOT_LIMITS = {   # focus area -> (x from, x to, y from, y to), measured on the camera
    "Flexible Spot: S": (65, 575, 20, 340), "Expand Flexible Spot": (65, 575, 20, 340),
    "Flexible Spot: M": (80, 560, 30, 330), "Flexible Spot: L": (95, 545, 40, 320),
}
SPOT_FOR_TOUCH = "Flexible Spot: M"
STORAGE_REFRESH = 30.0  # seconds between reads of the card's free space
# libgphoto2 CameraStorageInformation.fields bits
SI_MAXCAPACITY, SI_FREESPACEKBYTES, SI_FREESPACEIMAGES = 1 << 6, 1 << 7, 1 << 8
SI_ST_REMOVABLE_RAM = 4
CONFIG_REFRESH = 5.0  # seconds between re-reading settings changed on the camera body
READBACK_WAIT = 4.0   # seconds to wait for the camera to report a changed value (the A7 III takes ~2 s for white balance)

# Why a camera may refuse to change a main setting.
REFUSAL_HINTS = {
    "aperture": "Check the lens aperture ring is on A, and that the lens is electronic (not manual or adapted).",
    "shutter": "It may be set by the mode dial (use M or S).",
    "iso": "It may be locked by the mode dial or another setting.",
    "white_balance": "It may be locked by another setting.",
}

# Sony values that libgphoto2 only knows as numbers.
SONY_DRO = {"1": "Off", "31": "DRO Auto", "17": "DRO Lv1", "18": "DRO Lv2", "19": "DRO Lv3",
            "20": "DRO Lv4", "21": "DRO Lv5", "32": "Auto HDR", "33": "HDR 1.0EV", "34": "HDR 2.0EV",
            "35": "HDR 3.0EV", "36": "HDR 4.0EV", "37": "HDR 5.0EV", "38": "HDR 6.0EV"}
SONY_PICTURE_EFFECT = {
    "32768": "Off", "32769": "Toy camera", "32770": "Toy camera (cool)", "32771": "Toy camera (warm)",
    "32772": "Toy camera (green)", "32773": "Toy camera (magenta)", "32784": "Pop colour",
    "32800": "Posterisation B/W", "32801": "Posterisation colour", "32816": "Retro photo",
    "32832": "Soft high-key", "32848": "Partial colour (red)", "32849": "Partial colour (green)",
    "32850": "Partial colour (blue)", "32851": "Partial colour (yellow)", "32864": "High contrast mono",
}

# Extra settings: (our key, libgphoto2 names to try, label, group, type, extra)
#   type "choice" / "toggle" / "range": a camera setting, read back after changing it
#   type "button": an action; extra["buttons"] maps each button to (config name, value)
# extra may hold "labels" (raw value -> label), "hint", "readonly".
EXTRA_CONFIG = [
    ("exposure_mode", ("expprogram",), "Exposure mode", "Exposure", "choice",
     {"hint": "Usually follows the camera's mode dial"}),
    ("exposure_comp", ("exposurecompensation",), "Exposure comp.", "Exposure", "choice", {}),
    ("metering", ("exposuremetermode",), "Metering", "Exposure", "choice", {}),
    (KELVIN_KEY, ("colortemperature",), "Kelvin", "Exposure", "range",
     {"hint": "Setting this switches white balance to Kelvin"}),
    ("focus_mode", ("focusmode",), "Focus mode", "Focus", "choice", {}),
    ("focus_area", ("focusarea",), "Focus area", "Focus", "choice", {}),
    ("autofocus", ("autofocus",), "Autofocus", "Focus", "button", {"buttons": {"Focus now": ("autofocus", 1)}}),
    ("focus_nudge", ("manualfocus",), "Move focus", "Focus", "button",
     {"hint": "Nudges the focus in steps (manual focus)",
      "buttons": {"Near 7": ("manualfocus", -7), "Near 3": ("manualfocus", -3), "Near 1": ("manualfocus", -1),
                  "Far 1": ("manualfocus", 1), "Far 3": ("manualfocus", 3), "Far 7": ("manualfocus", 7)}}),
    ("magnifier", ("focusmagnify",), "Focus magnifier", "Focus", "button",
     {"buttons": {"Magnify": ("focusmagnify", 1), "Up": ("focusmagnifyup", 1), "Down": ("focusmagnifydown", 1),
                  "Left": ("focusmagnifyleft", 1), "Right": ("focusmagnifyright", 1),
                  "Exit": ("focusmagnifyexit", 1)}}),
    ("sensor_crop", ("sensorcrop",), "Sensor crop (Super 35)", "Image", "toggle", {}),
    ("liveview_effect", ("liveviewsettingeffect",), "Live view shows exposure", "Image", "toggle", {}),
    ("dro", ("d201",), "DRO / HDR", "Image", "choice", {"labels": SONY_DRO}),
    ("picture_effect", ("d21b",), "Picture effect", "Image", "choice", {"labels": SONY_PICTURE_EFFECT}),
    ("image_size", ("imagesize",), "Photo size", "Still", "choice", {}),
    ("image_quality", ("imagequality",), "Photo quality", "Still", "choice", {}),
    ("aspect_ratio", ("aspectratio",), "Photo aspect ratio", "Still", "choice", {}),
    ("drive_mode", ("capturemode",), "Drive mode", "Still", "choice", {}),
    ("flash", ("flashmode",), "Flash", "Still", "choice", {}),
]

WB_LABELS = {
    "Automatic": "Auto", "Auto": "Auto", "AWB": "Auto",
    "Daylight": "Daylight", "Shade": "Shade", "Cloudy": "Cloudy",
    "Tungsten": "Tungsten", "Incandescent": "Tungsten",
    "Flash": "Flash", "Choose Color Temperature": "Kelvin", "Color Temperature": "Kelvin",
}


def format_value(key: str, raw: str) -> str:
    """libgphoto2 choice text -> the short label shown on screen."""
    raw = str(raw).strip()
    if key == "iso":
        low = raw.lower()
        nr = " NR+" if low.endswith("noise reduction+") else " NR" if "noise reduction" in low else ""
        if "auto" in low:
            return "AUTO" + nr
        return raw.split()[0] + nr if nr else raw
    if key == "exposure_comp":
        try:
            f = float(raw)
        except ValueError:
            return raw
        return "0" if f == 0 else f"{f:+.1f}"
    if key == "aperture":
        v = raw.lower().removeprefix("f/").removeprefix("f")
        try:
            f = float(v)
            return f"F{f:.1f}" if f < 10 else f"F{f:.0f}"
        except ValueError:
            return raw
    if key == "shutter":
        if raw.lower() == "bulb":
            return "BULB"
        if "/" in raw:
            return raw
        try:
            return f'{float(raw.rstrip("s")):g}"'
        except ValueError:
            return raw
    if key == "white_balance":
        return WB_LABELS.get(raw, raw)
    return raw


def usable_choices(key: str, raw_choices: list[str], labels: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(labels, raw values) for a choice list: unknown values dropped, duplicate labels kept once."""
    out_labels: list[str] = []
    out_raw: list[str] = []
    for raw in raw_choices:
        if str(raw).startswith("Unknown value"):
            continue
        label = labels.get(str(raw), str(raw)) if labels else format_value(key, raw)
        if label in out_labels:
            continue
        out_labels.append(label)
        out_raw.append(raw)
    return out_labels, out_raw


def same_value(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return str(a).strip() == str(b).strip()


def spot_value(area: str, x: float, y: float) -> int:
    """The camera's number for a point on the picture (0..1), kept where that spot size can go."""
    x0, x1, y0, y1 = SPOT_LIMITS[area]
    px = min(x1, max(x0, round(x * SPOT_GRID[0])))
    py = min(y1, max(y0, round(y * SPOT_GRID[1])))
    return px << 16 | py


def spot_point(raw: Any) -> list[float] | None:
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return None
    return [round((v >> 16) / SPOT_GRID[0], 4), round((v & 0xFFFF) / SPOT_GRID[1], 4)]


def parse_battery(raw: Any) -> int | None:
    try:
        return max(0, min(100, int(float(str(raw).strip().rstrip("%")))))
    except ValueError:
        return None


class GPhoto2Camera(Camera):
    driver = "gphoto2_usb"
    driver_label = "USB camera (gphoto2, e.g. A7 III on a relay box)"

    def __init__(self, cam_id, name, options=None):
        super().__init__(cam_id, name, options)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"gphoto2-{cam_id}")
        self._gp = None
        self._cam = None
        self._names: dict[str, str] = {}       # our key -> gphoto2 config name found on this camera
        self._raw: dict[str, list[str]] = {}   # our key -> raw choices, same order as state.options
        self._movie_name: str | None = None
        self._bitrate: float | None = None   # Mbit/s of the movie setting, if the camera says
        self._shots: int | None = None
        # Its recording state is believed once it has said "recording", so a camera that always says 0 fools nobody
        self.rolling.known = False
        self._pressed = False                # the movie button was pressed and not let go since
        self._probe: dict[str, str] = {}
        self._extra: dict[str, dict[str, Any]] = {}  # our key -> {"name", "labels", "raw", "type"}
        self._area_before: str | None = None         # focus area before a tap switched it to a spot
        self.fps_limit = float(self.options.get("fps", 30))
        # What the box sends to monitors (size, frame rate, JPEG quality). Saved in settings_file if given.
        # The frame rate is kept by fetching fewer frames from the camera, so the shaper doesn't drop any.
        self.enable_preview("Wi-Fi data from this box to the monitors, and the box's work. "
                            "A lower frame rate also fetches fewer pictures over USB.",
                            default="Balanced", throttle=False,
                            settings_file=self.options.get("settings_file"))

    async def _call(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    # ----- blocking helpers (run in the worker thread) -------------------------
    def _open(self) -> str:
        try:
            import gphoto2 as gp  # imported here so the monitor doesn't need it
        except ImportError as exc:
            raise CameraError("The gphoto2 Python package isn't installed (pip install gphoto2)") from exc
        self._gp = gp
        cam = gp.Camera()
        try:
            cam.init()
        except gp.GPhoto2Error as exc:
            raise CameraError(
                "No camera found on USB. Check the cable, and set the camera's "
                "USB Connection to PC Remote."
            ) from exc
        self._cam = cam
        try:
            summary = str(cam.get_summary())
            for line in summary.splitlines():
                if line.lower().startswith("model:"):
                    return line.split(":", 1)[1].strip()
        except gp.GPhoto2Error:
            pass
        return "USB camera"

    def _close(self) -> None:
        if self._cam is not None:
            try:
                self._cam.exit()
            except Exception:  # noqa: BLE001
                pass
            self._cam = None

    def _find(self, config, names) -> tuple[str, Any] | tuple[None, None]:
        for n in names:
            try:
                return n, config.get_child_by_name(n)
            except self._gp.GPhoto2Error:
                continue
        return None, None

    def _read_config(self) -> dict[str, Any]:
        config = self._cam.get_config()
        out: dict[str, Any] = {"settings": {}, "options": {}, "raw": {}, "names": {}}
        for key, names in CONFIG_NAMES.items():
            name, w = self._find(config, names)
            if w is None:
                continue
            out["names"][key] = name
            labels, raws = usable_choices(key, self._choices(w))
            out["raw"][key] = raws
            out["options"][key] = labels
            out["settings"][key] = format_value(key, w.get_value())
        _, bw = self._find(config, BATTERY_NAMES)
        out["battery"] = parse_battery(bw.get_value()) if bw is not None else None
        out["movie"], _ = self._find(config, MOVIE_NAMES)
        _, fw = self._find(config, MOVIE_FORMAT_NAMES)
        out["bitrate"] = bitrate_from_text(fw.get_value()) if fw is not None else None
        _, sw = self._find(config, SHOTS_NAMES)
        out["shots"] = None
        if sw is not None:
            try:
                out["shots"] = int(float(sw.get_value()))
            except (TypeError, ValueError):
                pass
        out["probe"] = {}
        for n in SONY_PROBE:
            _, pw = self._find(config, (n,))
            if pw is not None:
                out["probe"][n] = str(pw.get_value())
        out["extra"], out["extra_map"] = self._read_extra(config)
        # The camera only accepts a colour temperature in its Kelvin white balance mode, so typing one
        # switches the mode first (see _set_extra) instead of leaving the setting locked.
        kelvin = next((e for e in out["extra"] if e["key"] == KELVIN_KEY), None)
        if kelvin is not None and "Kelvin" in out["options"].get("white_balance", []):
            kelvin["readonly"] = False
            out["extra_map"][KELVIN_KEY]["wb_mode"] = "Kelvin"
            if out["settings"].get("white_balance") != "Kelvin" or float(kelvin["value"] or 0) <= 0:
                kelvin["value"] = None   # not in use: the camera reports 0 or a stale number
        return out

    def _read_storage(self) -> dict[str, Any] | None:
        """Free space on the card from PTP GetStorageInfo, or None if the camera doesn't list its storage.

        In PC Remote mode the A7 III lists no storage at all, so this gives None there.
        """
        try:
            infos = self._cam.get_storageinfo()
        except (AttributeError, self._gp.GPhoto2Error) as exc:
            log.debug("storage info: %s", exc)
            return None
        free = total = shots = None
        for si in infos or []:
            fields = getattr(si, "fields", 0)
            stype = getattr(si, "type", None)
            if stype not in (None, 0, SI_ST_REMOVABLE_RAM):
                continue        # the camera's own memory, not a card
            if fields & SI_FREESPACEKBYTES:
                free = (free or 0) + si.freekbytes * 1024
            if fields & SI_MAXCAPACITY:
                total = (total or 0) + si.capacitykbytes * 1024
            if fields & SI_FREESPACEIMAGES:
                shots = (shots or 0) + si.freeimages
        if free is None:
            return None
        return {"free": free, "total": total, "shots": shots}

    def _choices(self, w) -> list[str]:
        try:
            return [w.get_choice(i) for i in range(w.count_choices())]
        except self._gp.GPhoto2Error:
            return []

    def _read_extra(self, config) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        extra, mapping = [], {}
        for key, names, label, group, kind, more in EXTRA_CONFIG:
            name, w = self._find(config, names)
            if w is None:
                continue
            readonly = bool(more.get("readonly"))
            try:
                readonly = readonly or bool(w.get_readonly())
            except (AttributeError, self._gp.GPhoto2Error):
                pass
            hint = more.get("hint")
            if kind == "button":
                buttons = {b: nv for b, nv in more["buttons"].items() if self._find(config, (nv[0],))[1] is not None}
                if not buttons:
                    continue
                mapping[key] = {"type": kind, "buttons": buttons}
                extra.append(extra_setting(key, label, group, "button", options=list(buttons),
                                           readonly=readonly, hint=hint))
            elif kind == "range":
                try:
                    lo, hi, step = w.get_range()
                except (AttributeError, ValueError, self._gp.GPhoto2Error):
                    continue
                value = w.get_value()
                mapping[key] = {"type": kind, "name": name, "min": lo, "max": hi, "step": step}
                extra.append(extra_setting(key, label, group, "range", value=f"{float(value):g}",
                                           min=lo, max=hi, step=step or 1, readonly=readonly, hint=hint))
            else:
                labels, raws = usable_choices(key, self._choices(w), more.get("labels"))
                if not labels:
                    continue
                raw_value = str(w.get_value())
                lookup = more.get("labels")
                value = lookup.get(raw_value, raw_value) if lookup else format_value(key, raw_value)
                if kind == "toggle" and sorted(labels) != ["Off", "On"]:
                    kind = "choice"
                mapping[key] = {"type": kind, "name": name, "labels": labels, "raw": raws}
                extra.append(extra_setting(key, label, group, kind, value=value, options=labels,
                                           readonly=readonly, hint=hint))
        return extra, mapping

    def _preview(self) -> bytes:
        f = self._cam.capture_preview()
        return bytes(memoryview(f.get_data_and_size()))

    def _widget(self, name: str):
        """(widget, whole config or None). Reads just this one setting when libgphoto2 can."""
        try:
            return self._cam.get_single_config(name), None
        except (AttributeError, self._gp.GPhoto2Error):
            config = self._cam.get_config()
            return config.get_child_by_name(name), config

    def _set(self, name: str, raw: Any, check: bool = False) -> Any:
        """Set one config value. With ``check``, returns the value the camera reports afterwards."""
        w, config = self._widget(name)
        w.set_value(raw)
        try:
            self._cam.set_single_config(name, w)
        except AttributeError:  # very old libgphoto2: write the whole config back
            self._cam.set_config(config if config is not None else w.get_root())
        if not check:
            return None
        end = time.monotonic() + READBACK_WAIT
        while True:
            now = self._widget(name)[0].get_value()
            if same_value(now, raw) or time.monotonic() > end:
                return now
            time.sleep(0.15)

    def _press(self, name: str, value: Any) -> None:
        self._set(name, value)
        if name == "autofocus":  # half-press: hold, then let go
            time.sleep(0.8)
            self._set(name, 0)

    # ----- driver --------------------------------------------------------------
    def _apply(self, cfg: dict[str, Any]) -> None:
        self._names = cfg["names"]
        self._raw = cfg["raw"]
        self._movie_name = cfg["movie"]
        self._extra = cfg["extra_map"]
        self.state.extra = cfg["extra"] + self.preview.extra(self.state.connected, self.preview_saves)
        self.state.settings.update(cfg["settings"])
        self.state.options.update(cfg["options"])
        if cfg["battery"] is not None:
            self.state.battery = cfg["battery"]
        self._bitrate = cfg.get("bitrate")
        if cfg.get("shots") is not None:
            self._shots = cfg["shots"]
        probe = cfg.get("probe") or {}
        self._refresh_touch(probe.get(SPOT_POSITION))
        self._refresh_recording(probe.get(RECORDING_STATE))
        if probe and probe != self._probe:
            log.info("camera %s unnamed Sony values: %s", self.id,
                     ", ".join(f"{k}={v}" for k, v in sorted(probe.items())))
            self._probe = probe

    def _refresh_recording(self, value: str | None) -> None:
        if value == "1":
            if not self.rolling.known:
                log.info("camera %s reports its recording state", self.id)
            self.rolling.known = True
            if self.rolling.since_asked(False) > STATE_LAG:
                self.rolling.said(True)
        elif value is not None and self.rolling.known and self.rolling.since_asked(True) > STATE_LAG:
            self.rolling.said(False)

    def _refresh_touch(self, spot: Any) -> None:
        """What a tap on the picture can do now. None on cameras without a spot this driver knows how to move."""
        area = self.state.get_extra("focus_area")
        if spot is None or area is None or SPOT_FOR_TOUCH not in area["options"]:
            self.state.touch = None
            return
        mode = (self.state.get_extra("focus_mode") or {}).get("value")
        on_spot = area["value"] in SPOT_LIMITS
        if not on_spot:
            self._area_before = None
        reason = None
        if mode in ("Manual", "MF"):
            reason = "The camera is on manual focus. Switch to AF-C or AF-S first"
        elif area["readonly"] and not on_spot:
            reason = "The camera won't change its focus area right now"
        self.state.touch = {
            "available": reason is None, "reason": reason, "how": "spot",
            "point": spot_point(spot) if on_spot else None,
            "reset": f"Back to {self._area_before or 'Wide'}" if on_spot and not area["readonly"] else None}

    async def _focus_at(self, x: float, y: float) -> None:
        touch = self.state.touch
        if touch is None:
            raise CameraError("This camera can't focus where you tap")
        if not touch["available"]:
            raise CameraError(touch["reason"])
        area = self.state.get_extra("focus_area")["value"]
        if area not in SPOT_LIMITS:
            before, area = area, SPOT_FOR_TOUCH
            await self._set_extra("focus_area", area)
            self._area_before = before
        raw = spot_value(area, x, y)
        try:
            now = await self._call(self._set, SPOT_POSITION, str(raw), True)
            if (self.state.get_extra("focus_mode") or {}).get("value") in ("Automatic", "AF-S"):
                await self._call(self._press, "autofocus", 1)   # AF-C moves by itself, AF-S has to be asked
        except Exception as exc:  # noqa: BLE001 - gphoto2 errors are worth showing
            raise CameraError(f"Camera refused the focus point: {exc}") from exc
        if not same_value(now, raw):
            raise CameraError("The camera didn't move its focus point. Try again, or check its focus area")
        self._refresh_touch(raw)
        self.notify()

    async def _focus_reset(self) -> None:
        if self.state.touch is None:
            raise CameraError("This camera can't focus where you tap")
        await self._set_extra("focus_area", self._area_before or "Wide")
        self._area_before = None
        self._refresh_touch(0)
        self.notify()

    def _apply_storage(self, card: dict[str, Any] | None) -> None:
        if card is None:
            new = storage_info(shots=self._shots) if self._shots is not None else \
                storage_info(note="This camera doesn't report its card over USB")
        else:
            new = storage_info(free_bytes=card["free"], total_bytes=card["total"], bitrate_mbps=self._bitrate,
                               shots=card["shots"] if card["shots"] is not None else self._shots)
        if not same_storage(new, self.state.storage):
            if new != self.state.storage:
                log.info("camera %s card: %s", self.id, new)
            self.state.storage = new
            self.notify()

    async def _run(self) -> None:
        self.state.note = "Looking for the camera on USB…"
        self.notify()
        try:
            self.state.model = await self._call(self._open)
            self._apply(await self._call(self._read_config))
            self.state.connected = True
            self.state.connecting = False
            self.state.note = None
            self.notify()
            self._apply_storage(await self._call(self._read_storage))
            last_cfg = last_storage = time.monotonic()
            failures = 0
            while True:
                t0 = time.monotonic()
                min_interval = 1.0 / max(1.0, self.preview.fps_limit(self.fps_limit))
                try:
                    jpeg = await self._call(self._preview)
                    failures = 0
                    if self.state.width is None and (size := jpeg_size(jpeg)):
                        self.state.width, self.state.height = size
                        self.notify()
                    await self._send(jpeg)
                except self._gp.GPhoto2Error as exc:
                    failures += 1
                    if failures >= 5:
                        raise CameraError(f"Lost the camera on USB ({exc})") from exc
                    await asyncio.sleep(0.2)
                if t0 - last_cfg > CONFIG_REFRESH:
                    last_cfg = t0
                    try:
                        self._apply(await self._call(self._read_config))
                        self.notify()
                    except self._gp.GPhoto2Error as exc:
                        log.info("config refresh failed: %s", exc)
                if t0 - last_storage > STORAGE_REFRESH:
                    last_storage = t0
                    self._apply_storage(await self._call(self._read_storage))
                await asyncio.sleep(max(0.0, min_interval - (time.monotonic() - t0)))
        finally:
            await self._call(self._close)

    async def _send(self, jpeg: bytes) -> None:
        """Pass the frame on, made lighter first if the preview quality asks for it (see FrameShaper)."""
        if self.preview.frame_size is None and self.state.width:
            self.preview.frame_size = (self.state.width, self.state.height)
        await self.push_frame(jpeg)

    async def set_setting(self, key: str, value: str) -> str | None:
        if self.handles_preview(key):
            await self.set_preview(key, value)
            return None
        if key == FOCUS_POINT:
            return await self._focus_at(*parse_point(value))
        if key == FOCUS_RESET:
            return await self._focus_reset()
        if key in self._extra:
            note = await self._set_extra(key, value)
            if key in ("focus_area", "focus_mode") and self.state.touch is not None:
                self._refresh_touch(self._probe.get(SPOT_POSITION, 0))
                self.notify()
            return note
        name = self._names.get(key)
        labels = self.state.options.get(key, [])
        raws = self._raw.get(key, [])
        if not name or value not in labels or len(labels) != len(raws):
            raise CameraError(f"{value} isn't available on this camera right now")
        raw = raws[labels.index(value)]
        try:
            now = await self._call(self._set, name, raw, True)
        except Exception as exc:  # noqa: BLE001 - gphoto2 errors are worth showing
            raise CameraError(f"Camera refused {key}: {exc}") from exc
        if not same_value(now, raw):
            shown = format_value(key, now)
            self.state.settings[key] = shown
            self.notify()
            what = SETTING_LABELS.get(key, key).lower()
            raise CameraError(f"The camera didn't change {what} (still {shown}). "
                              + REFUSAL_HINTS.get(key, "It may be locked by another setting."))
        self.state.settings[key] = value
        if key == "white_balance":   # the Kelvin setting depends on it, so read it again now
            try:
                self._apply(await self._call(self._read_config))
            except Exception as exc:  # noqa: BLE001 - the change itself worked
                log.info("re-reading settings after white balance failed: %s", exc)
        self.notify()
        return None

    async def _set_extra(self, key: str, value: str) -> str | None:
        m = self._extra[key]
        entry = self.state.get_extra(key) or {}
        label = entry.get("label", key)
        if entry.get("readonly"):
            raise CameraError(f"{label} can't be changed from here")
        if m["type"] == "button":
            if value not in m["buttons"]:
                value = next(iter(m["buttons"]))
            name, raw = m["buttons"][value]
            try:
                await self._call(self._press, name, raw)
            except Exception as exc:  # noqa: BLE001
                raise CameraError(f"Camera refused {label.lower()}: {exc}") from exc
            return
        if m["type"] == "range":
            try:
                raw = float(value)
            except ValueError as exc:
                raise CameraError(f"{value} isn't a number") from exc
            note = None
            if key == KELVIN_KEY:
                asked = raw
                raw = float(snap_kelvin(raw, m["min"], m["max"], m.get("step")))
                note = kelvin_note(asked, int(raw))
                if m.get("wb_mode") and self.state.settings.get("white_balance") != m["wb_mode"]:
                    await self.set_setting("white_balance", m["wb_mode"])
                    entry = self.state.get_extra(key) or entry
            else:
                raw = max(m["min"], min(m["max"], raw))
            shown = f"{raw:g}"
        else:
            if value not in m["labels"]:
                raise CameraError(f"{value} isn't available on this camera right now")
            raw = m["raw"][m["labels"].index(value)]
            shown = value
        try:
            now = await self._call(self._set, m["name"], raw, True)
        except Exception as exc:  # noqa: BLE001
            raise CameraError(f"Camera refused {label.lower()}: {exc}") from exc
        if not same_value(now, raw):
            if m["type"] == "range":
                entry["value"] = f"{float(now):g}"
            else:
                lookup = dict(zip(map(str, m["raw"]), m["labels"]))
                entry["value"] = lookup.get(str(now), str(now))
            self.notify()
            hint = entry.get("hint") or "It may be locked by the mode dial or another setting"
            raise CameraError(f"The camera didn't change {label.lower()} (still {entry['value']}). {hint}.")
        entry["value"] = shown
        self.notify()
        return note if m["type"] == "range" else None

    async def set_recording(self, recording: bool) -> None:
        if not self.state.connected:
            raise CameraError("Camera not connected")
        if not self._movie_name:
            raise CameraError("This camera can't start recording over USB")
        try:
            if recording and self._pressed and not self.state.recording and self.rolling.known:
                await self._call(self._set, self._movie_name, 0)      # it stopped by itself: let go of the button first
                await asyncio.sleep(0.3)
            await self._call(self._set, self._movie_name, 1 if recording else 0)
            self._pressed = recording
        except Exception as exc:  # noqa: BLE001
            raise CameraError(f"Record command failed: {exc}") from exc
        self.rolling.told(recording)
        self.notify()
