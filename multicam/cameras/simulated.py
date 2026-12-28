"""A fake camera that renders a moving test scene.

Lets you develop and demo the app with no camera attached. Changing ISO,
shutter, aperture or white balance visibly changes the picture, and the
record button behaves like a real camera (timer + REC badge).
"""

from __future__ import annotations

import asyncio
import io
import math
import time

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from .base import (FOCUS_POINT, FOCUS_RESET, KELVIN_KEY, Camera, CameraError, extra_setting, kelvin_note,
                   parse_point, snap_kelvin)
from .runtime import storage_info

SIM_CARD_GB = 64
SIM_CARD_FREE_GB = (48, 21, 6, 1.5)   # by camera index: 64 min, 28 min, 8 min (amber), 2 min (red)
SIM_BITRATE = 100                     # Mbit/s

ISO_VALUES = ["AUTO", "100", "200", "400", "800", "1600", "3200", "6400", "12800"]
SHUTTER_VALUES = ["1/25", "1/30", "1/50", "1/60", "1/100", "1/125", "1/250", "1/500", "1/1000"]
APERTURE_VALUES = ["F1.8", "F2.8", "F4.0", "F5.6", "F8.0", "F11", "F16"]
WB_VALUES = ["Auto", "Daylight", "Shade", "Cloudy", "Tungsten", "Fluorescent", "Kelvin"]
# Like the A7 III over USB: exposure compensation, focus mode and a one-shot autofocus as extra settings.
EV_VALUES = ["-3.0", "-2.0", "-1.7", "-1.3", "-1.0", "-0.7", "-0.3", "0", "+0.3", "+0.7", "+1.0", "+1.3", "+1.7",
             "+2.0", "+3.0"]
FOCUS_MODES = ["Manual", "Automatic", "AF-C", "DMF"]
FOCUS_AREAS = ["Wide", "Zone", "Centre Fix", "Spot M", "Tracking: Wide", "Tracking: Spot M"]
# Camera 1 (and 5, 9...) has picture profiles like the A7 IV, and looks it when they are in log
PROFILES = {"Off": (None, None), "PP1": ("Movie", "Movie"), "PP8": ("S-Log3", "S-Gamut3.Cine"),
            "PP11": ("S-Cinetone", "S-Cinetone")}
KELVIN_RANGE = (2500, 9900, 100)

PALETTES = [
    ((22, 60, 110), (240, 150, 60)),
    ((30, 90, 60), (230, 220, 90)),
    ((90, 30, 80), (90, 200, 230)),
    ((70, 60, 40), (240, 90, 90)),
]

WB_TINT = {
    "Auto": (1.0, 1.0, 1.0),
    "Daylight": (1.0, 1.0, 1.0),
    "Shade": (1.12, 1.0, 0.85),
    "Cloudy": (1.07, 1.0, 0.92),
    "Tungsten": (0.78, 0.92, 1.25),
    "Fluorescent": (0.92, 1.05, 1.08),
}


def _kelvin_tint(k: float) -> tuple[float, float, float]:
    """Warmer below 5500K, bluer above (the picture is corrected the other way, as a camera does)."""
    d = (k - 5500) / 4000
    return (1.0 + 0.25 * d, 1.0, 1.0 - 0.25 * d)


def _slog3(v: int) -> int:
    """A Rec.709 value (0..255) as S-Log3 holds it."""
    x = v / 255
    lin = x / 4.5 if x < 0.081 else ((x + 0.099) / 1.099) ** (1 / 0.45)
    y = 420 + math.log10((lin + 0.01) / 0.19) * 261.5 if lin >= 0.01125 else lin * 6773.79 + 95
    return round(y / 1023 * 255)


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _exposure_gain(iso: str, shutter: str, aperture: str) -> float:
    """Rough relative brightness, 1.0 = ISO 800, 1/50, F4."""
    iso_v = 800.0 if iso == "AUTO" else float(iso)
    den = float(shutter.split("/")[1])
    f = float(aperture[1:])
    gain = (iso_v / 800.0) * (50.0 / den) * (4.0 / f) ** 2
    if iso == "AUTO":
        gain = max(0.6, min(gain, 1.4))
    return max(0.08, min(gain, 4.0))


# From far to near, as the A7 IV gives them, with a very large distance for infinity
SIM_LENS = [[0, 655.35], [5500, 10.0], [13500, 3.0], [26500, 1.0], [39500, 0.5], [52500, 0.3], [65535, 0.19]]


class SimulatedCamera(Camera):
    driver = "simulated"
    driver_label = "Simulated camera"

    def __init__(self, cam_id, name, options=None):
        super().__init__(cam_id, name, options)
        self._films, self._films_since = False, 0.0   # what the pretend camera does, also while it is out of touch
        self.away_until = 0.0
        self.width = int(self.options.get("width", 960))
        self.height = int(self.options.get("height", 540))
        self.fps_target = float(self.options.get("fps", 15))
        self.index = int(self.options.get("index", int(cam_id[-1]) if cam_id[-1:].isdigit() else 0))
        self.state.settings = {
            "iso": "800",
            "shutter": "1/50",
            "aperture": "F4.0",
            "white_balance": "Auto",
            "mode": "Video",
            "resolution": "4K 16:9",
            "frame_rate": "25 fps",
            "field_of_view": "Wide",
            "stabilisation": "RockSteady",
            "colour": "Normal",
        }
        self.state.options = {
            "mode": ["Video", "Slow-mo", "Timelapse"],
            "resolution": ["4K 16:9", "2.7K 16:9", "1080p 16:9"],
            "frame_rate": ["24 fps", "25 fps", "30 fps", "50 fps", "60 fps"],
            "field_of_view": ["Standard", "Wide", "Ultra Wide"],
            "stabilisation": ["Off", "RockSteady"],
            "colour": ["Normal", "D-Log M"],
            "iso": ISO_VALUES,
            "shutter": SHUTTER_VALUES,
            "aperture": APERTURE_VALUES,
            "white_balance": WB_VALUES,
        }
        self._kelvin = 5600
        self._ev = "0"
        self._profile = str(self.options.get("picture_profile") or "Off")
        self._focus = "AF-C"
        self._area = "Wide"
        self._distance = 30000      # the focus wheel, 0..65535
        self._point: list[float] | None = None
        self._refresh_extra()
        self._rec_started: float | None = None
        self._bg: Image.Image | None = None
        self._font_big = _font(self.height // 9)
        self._font_small = _font(self.height // 22)
        # Drawn at the preview's frame rate; a smaller size or JPEG quality is made by re-encoding.
        box = self.options.get("settings_file")   # a relay box run with --simulate keeps its own file
        self.enable_preview("Test pattern: a lower frame rate draws fewer pictures; "
                            "size and JPEG quality are re-encoded on this computer.", throttle=False,
                            default="Balanced" if box else "Full", settings_file=box)

    # A background is rendered once per settings change, then reused per frame.
    def _render_background(self) -> Image.Image:
        w, h = self.width, self.height
        top, bottom = PALETTES[self.index % len(PALETTES)]
        grad = Image.linear_gradient("L").resize((w, h))
        bg = Image.composite(Image.new("RGB", (w, h), bottom), Image.new("RGB", (w, h), top), grad)
        d = ImageDraw.Draw(bg)
        # some "scenery": hills and a sun
        d.ellipse((w * 0.68, h * 0.12, w * 0.84, h * 0.40), fill=(255, 235, 180))
        d.polygon([(0, h), (0, h * 0.72), (w * 0.3, h * 0.55), (w * 0.6, h * 0.78), (w, h * 0.6), (w, h)],
                  fill=(25, 35, 30))
        # colour bars strip (useful to see WB changes)
        bars = [(192, 192, 192), (192, 192, 0), (0, 192, 192), (0, 192, 0), (192, 0, 192), (192, 0, 0), (0, 0, 192)]
        bw = w // 2 // len(bars)
        for i, c in enumerate(bars):
            d.rectangle((w // 4 + i * bw, h * 0.86, w // 4 + (i + 1) * bw, h * 0.94), fill=c)
        s = self.state.settings
        gain = _exposure_gain(s["iso"], s["shutter"], s["aperture"]) * 2 ** float(self._ev)
        bg = ImageEnhance.Brightness(bg).enhance(gain)
        r, g, b = bg.split()
        tr, tg, tb = (_kelvin_tint(self._kelvin) if s["white_balance"] == "Kelvin"
                      else WB_TINT.get(s["white_balance"], (1, 1, 1)))
        r = r.point(lambda v: min(255, int(v * tr)))
        g = g.point(lambda v: min(255, int(v * tg)))
        b = b.point(lambda v: min(255, int(v * tb)))
        bg = Image.merge("RGB", (r, g, b))
        # ISO noise is suggested by a fixed grain layer at high ISO
        if s["iso"] not in ("AUTO",) and int(s["iso"]) >= 3200:
            noise = Image.effect_noise((w, h), 40 if int(s["iso"]) < 12800 else 80).convert("RGB")
            bg = Image.blend(bg, noise, 0.12)
        if PROFILES.get(self._profile, (None,))[0] == "S-Log3":
            bg = bg.point([_slog3(v) for v in range(256)] * 3)
        return bg

    def _render_frame(self, t: float) -> bytes:
        if self._bg is None:
            self._bg = self._render_background()
        img = self._bg.copy()
        d = ImageDraw.Draw(img)
        w, h = self.width, self.height
        # a moving subject so you can judge latency / smoothness
        x = w * 0.5 + math.sin(t * 0.9 + self.index) * w * 0.32
        y = h * 0.55 + math.cos(t * 1.7 + self.index) * h * 0.12
        r = h * 0.07
        d.ellipse((x - r, y - r, x + r, y + r), fill=(250, 250, 250), outline=(0, 0, 0), width=3)
        d.text((w * 0.04, h * 0.14), f"CAM {self.index + 1}", font=self._font_big, fill=(255, 255, 255),
               stroke_width=3, stroke_fill=(0, 0, 0))
        clock = time.strftime("%H:%M:%S") + f".{int((t % 1) * 100):02d}"
        d.text((w * 0.04, h * 0.14 + self.height // 8), f"SIMULATED  {clock}", font=self._font_small,
               fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        return buf.getvalue()

    async def _run(self) -> None:
        await asyncio.sleep(0.3 + 0.2 * (self.index % 4))  # pretend to connect
        if self.options.get("fail"):
            raise CameraError("Simulated connection failure")
        if time.monotonic() < self.away_until:
            raise CameraError("Simulated camera out of reach")
        self.state.connected = True
        self.state.connecting = False
        self.state.model = self.options.get("model") or "Simulated"
        self.rolling.known = not self.options.get("blind")
        if self.rolling.known:
            self.rolling.said(self._films)
        self.state.width, self.state.height = self.width, self.height
        self.state.battery = 100 - self.index % 5 * 17
        # A card per camera that shows each warning level: plenty, plenty, low (amber), nearly full (red)
        self._card_free = float(self.options.get("card_free_gb", SIM_CARD_FREE_GB[self.index % 4])) * 1e9
        self._card_seen = time.monotonic()
        self._update_card()
        self._refresh_extra()
        self.notify()
        start = time.monotonic()
        last_notify = 0.0
        drop_after = float(self.options.get("drop_after", 0))  # pretend to lose the link (for testing)
        stop_after = float(self.options.get("stop_after", 0))  # pretend to stop recording by itself
        loop = asyncio.get_running_loop()
        while True:
            t = time.monotonic() - start
            if drop_after and t > drop_after:
                await asyncio.sleep(float(self.options.get("drop_for", 0)))
                self.away_until = time.monotonic() + float(self.options.get("away_for", 0))
                raise CameraError("Simulated dropout")
            if time.monotonic() < self.away_until:      # the practice makes it drop out (practice.py)
                raise CameraError("Simulated dropout")
            interval = 1.0 / max(1.0, self.preview.fps_limit(self.fps_target))
            if self._films and stop_after and time.monotonic() - self._films_since > stop_after:   # as at a time limit
                self._films = False
                if self.rolling.known and self.rolling.said(False):
                    self.notify()
            jpeg = await loop.run_in_executor(None, self._render_frame, t)
            await self.push_frame(jpeg)
            if t - last_notify > 10:  # slow battery drain + fps refresh
                last_notify = t
                self.state.battery = max(5, (self.state.battery or 100) - 1)
                self._update_card()
                self.notify()
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - start - t)))

    def _refresh_extra(self) -> None:
        kelvin_on = self.state.settings.get("white_balance") == "Kelvin"
        lo, hi, step = KELVIN_RANGE
        mine = [
            extra_setting("exposure_comp", "Exposure comp.", "Exposure", "choice", value=self._ev, options=EV_VALUES),
            extra_setting(KELVIN_KEY, "Kelvin", "Exposure", "range", value=str(self._kelvin) if kelvin_on else None,
                          min=lo, max=hi, step=step, hint="Setting this switches white balance to Kelvin"),
            extra_setting("focus_mode", "Focus mode", "Focus", "choice", value=self._focus, options=FOCUS_MODES),
            extra_setting("focus_area", "Focus area", "Focus", "choice", value=self._area, options=FOCUS_AREAS,
                          readonly=self._focus == "Manual",
                          hint="Needs an autofocus mode" if self._focus == "Manual" else None),
            extra_setting("autofocus", "Autofocus", "Focus", "button", options=["Focus now"]),
            # Every other camera focuses in steps like the A7 III, the rest by position like the A7 IV
            extra_setting("focus_nudge", "Move focus", "Focus", "button", hint="Nudges the focus in steps (manual focus)",
                          options=["Near 7", "Near 3", "Near 1", "Far 1", "Far 3", "Far 7"]) if self.index % 2 else
            extra_setting("focus_position", "Focus position", "Focus", "range", value=str(self._distance), min=0, max=65535,
                          step=1, hint="Drag to focus by hand", scale=SIM_LENS if self.index % 4 == 0 else []),
        ]
        if self.index % 4 == 0:
            gamma, mode = PROFILES.get(self._profile, (None, None))
            mine.append(extra_setting("picture_profile", "Picture profile", "Image", "choice", value=self._profile,
                                      options=list(PROFILES)))
            mine += [extra_setting(k, label, "Image", "text", value=v, readonly=True)
                     for k, label, v in (("pp_gamma", "Gamma", gamma), ("pp_colour_mode", "Colour mode", mode)) if v]
        manual = self._focus == "Manual"
        self.state.touch = {
            "available": not manual, "how": "touch", "point": self._point,
            "reason": "The camera is on manual focus. Switch to AF-C or AF-S first" if manual else None,
            "reset": "Cancel touch focus" if self._point else None}
        x, y = self._point or (0.5, 0.5)
        self.set_focus_boxes([] if manual or not self.state.connected else
                             [{"kind": "tracking" if self._area.startswith("Tracking") else "focus", "state": "focused",
                               "x": round(x - 0.05, 4), "y": round(y - 0.08, 4), "w": 0.1, "h": 0.16}])
        self.state.extra = mine + [e for e in self.state.extra if e.get("group") == "Preview"]

    async def set_setting(self, key: str, value: str) -> str | None:
        if self.handles_preview(key):
            return await self.set_preview(key, value)
        if key == "exposure_comp":
            if value not in EV_VALUES:
                raise CameraError(f"{value} is not a valid exposure compensation")
            self._ev = value
        elif key == "picture_profile" and self.index % 4 == 0:
            if value not in PROFILES:
                raise CameraError(f"{value} is not a picture profile")
            self._profile = value
        elif key == "focus_mode":
            if value not in FOCUS_MODES:
                raise CameraError(f"{value} is not a valid focus mode")
            self._focus = value
            if value == "Manual":
                self._point = None
        elif key == "focus_area":
            if value not in FOCUS_AREAS:
                raise CameraError(f"{value} is not a focus area")
            self._area = value
        elif key == FOCUS_POINT:
            if self._focus == "Manual":
                raise CameraError("The camera is on manual focus. Switch to AF-C or AF-S first")
            self._point = list(parse_point(value))
        elif key == FOCUS_RESET:
            self._point = None
        elif key == "focus_position" and not self.index % 2:
            self._focus, self._point = "Manual", None
            self._distance = int(min(65535, max(0, float(value))))
        elif key == "focus_nudge" and self.index % 2:
            way, _, steps = value.partition(" ")
            if self._focus != "Manual":
                raise CameraError("Move focus needs manual focus")
            self._distance += (-1 if way == "Near" else 1) * int(steps) * 200
        elif key == "autofocus":
            if self._focus == "Manual":
                raise CameraError("Autofocus needs an AF focus mode (the camera is on manual focus)")
            await asyncio.sleep(0.3)
            return None
        elif key == KELVIN_KEY:
            try:
                asked = float(value)
            except ValueError:
                raise CameraError(f"{value} is not a colour temperature") from None
            self._kelvin = snap_kelvin(asked, *KELVIN_RANGE)
            self.state.settings["white_balance"] = "Kelvin"
            self._bg = None
            self._refresh_extra()
            self.notify()
            return kelvin_note(asked, self._kelvin)
        else:
            return await self._set_main(key, value)
        await asyncio.sleep(0.05)
        self._bg = None
        self._refresh_extra()
        self.notify()
        return None

    async def _set_main(self, key: str, value: str) -> None:
        if key not in self.state.options:
            raise CameraError(f"Unknown setting {key}")
        if value not in self.state.options[key]:
            raise CameraError(f"{value} is not a valid {key}")
        await asyncio.sleep(0.05)
        self.state.settings[key] = value
        self._bg = None
        self._refresh_extra()
        self.notify()

    def _update_card(self) -> None:
        """The pretend card fills at SIM_BITRATE while recording."""
        now = time.monotonic()
        if self.state.recording:
            self._card_free = max(0.0, self._card_free - (now - self._card_seen) * SIM_BITRATE * 1e6 / 8)
        self._card_seen = now
        self.state.storage = storage_info(free_bytes=self._card_free, total_bytes=SIM_CARD_GB * 1e9,
                                          bitrate_mbps=SIM_BITRATE)

    async def set_recording(self, recording: bool) -> None:
        if not self.state.connected:
            raise CameraError("Camera not connected")
        await asyncio.sleep(0.1)
        self._update_card()
        if recording and not self._films:
            self._films_since = time.monotonic()
        self._films = recording
        self.rolling.told(recording)
        self.notify()
