"""Camera driver interface.

Every camera brand/protocol is a driver that subclasses :class:`Camera`.
The rest of the app (server, UI) only ever talks to this interface, so adding
a new brand means adding one file in this package and registering it in
``cameras/__init__.py``.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from ..colour import describe as describe_colour
from .rolling import Rolling, limit_of
from .runtime import BatteryEstimator

log = logging.getLogger(__name__)

FIRST_RETRY = 0.2  # seconds before reconnecting after a working link drops
MAX_RETRY = 4.0    # longest wait between tries while a camera can't be reached
STOP_AGAIN = 8.0   # seconds a driver has to tidy up before it is told to stop again

# Groups that extra, camera-specific settings are shown under (as tabs).
EXTRA_GROUPS = ("Exposure", "Focus", "Image", "Movie", "Still", "Preview", "Other")
EXTRA_TYPES = ("choice", "toggle", "range", "button", "text")


def extra_setting(key: str, label: str, group: str = "Other", type: str = "choice", value: Any = None,
                  options: list[str] | None = None, min: float | None = None, max: float | None = None,
                  step: float | None = None, readonly: bool = False, hint: str | None = None, **more: Any) -> dict[str, Any]:
    """One extra setting, as drivers put it in ``CameraState.extra``.

    type: "choice" (pick from options), "toggle" (two options, e.g. Off/On),
    "range" (a number from min to max), "button" (an action; options, if any,
    are one button each) or "text" (read only information). ``more``: anything else the page
    knows for that setting, such as ``scale`` for the focus wheel ([[position, metres or None for far away], ...]).
    """
    assert type in EXTRA_TYPES, type
    return {"key": key, "label": label, "group": group if group in EXTRA_GROUPS else "Other",
            "type": type, "value": value, "options": list(options or []), "min": min, "max": max,
            "step": step, "readonly": readonly, "hint": hint, **more}


# The extra setting cameras use for a colour temperature typed in, in kelvin.
KELVIN_KEY = "kelvin"

# Tapping the picture: set to "x,y" (0..1 from the top left) to focus there, and FOCUS_RESET to undo that.
# They go the same way as any setting, so a relay box passes them on. See ``CameraState.touch``.
FOCUS_POINT, FOCUS_RESET = "focus_point", "focus_reset"


def parse_point(value: str) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in str(value).split(","))
    except ValueError:
        raise CameraError(f"{value} isn't a point on the picture") from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise CameraError(f"{value} is outside the picture")
    return x, y


def snap_kelvin(value: float, lo: float, hi: float, step: float | None) -> int:
    """A typed colour temperature, kept within the camera's range and on its finest step."""
    k = max(lo, min(hi, float(value)))
    if step and step > 0:
        k = lo + math.floor((k - lo) / step + 0.5) * step   # halves go up: 4550 -> 4600
        k = max(lo, min(hi, k))
    return int(round(k))


def kelvin_note(asked: float, used: int) -> str | None:
    """What to tell the user when the camera couldn't take the exact value typed."""
    return None if abs(float(asked) - used) < 0.5 else f"Nearest supported: {used}K"


# Settings every driver should try to expose. Drivers may add more.
SETTING_KEYS = ("iso", "shutter", "aperture", "white_balance")

SETTING_LABELS = {
    "iso": "ISO",
    "shutter": "Shutter",
    "aperture": "Aperture",
    "white_balance": "White balance",
    # what is being recorded; only some cameras offer these
    "mode": "Mode",
    "resolution": "Resolution",
    "frame_rate": "Frame rate",
    "field_of_view": "Field of view",
    "stabilisation": "Stabilisation",
    "colour": "Colour",
}


@dataclass
class CameraState:
    connected: bool = False
    connecting: bool = False
    error: str | None = None
    note: str | None = None  # what the driver is doing while it connects, for the screen
    model: str | None = None
    lens: str | None = None     # which lens is on, if the camera says
    recording: bool = False
    # Why ``recording`` can't be relied on: "lost" or "limit" (rolling.py). None when it is certain
    recording_unsure: str | None = None
    recording_since: float | None = None     # when it started (time.monotonic), None if nobody saw it start
    battery: int | None = None  # percent, None if unknown
    # Minutes of battery left as the camera itself reports them (most don't: see Camera.battery_time)
    battery_minutes: int | None = None
    # True while the camera says it is charging or on external power, None if it doesn't say
    charging: bool | None = None
    # The memory card: see runtime.storage_info. None if the camera doesn't say.
    storage: dict[str, Any] | None = None
    # The relay box's own power (relay boxes only): see boxpower.BoxPower.read
    box_power: dict[str, Any] | None = None
    # Current value of each setting, as a display string, e.g. {"iso": "800"}
    settings: dict[str, str] = field(default_factory=dict)
    # Allowed values for each setting, e.g. {"iso": ["AUTO", "100", ...]}
    options: dict[str, list[str]] = field(default_factory=dict)
    # Frames per second actually being received from the camera
    fps: float = 0.0
    width: int | None = None
    height: int | None = None
    # True once a picture has arrived, so the UI can keep showing the last one
    has_frame: bool = False
    # Camera-specific settings beyond the main ones, see ``extra_setting``
    extra: list[dict[str, Any]] = field(default_factory=list)
    # Touch to focus: {"available", "reason" (why not), "how", "point" ([x, y] or None), "reset" (the undo
    # button's label, or None if there is nothing to undo)}. None if the camera has no such thing.
    touch: dict[str, Any] | None = None
    # The frames the camera draws: [{"kind": focus|face|tracking, "state", "x", "y", "w", "h"}], all 0..1
    focus_boxes: list[dict[str, Any]] = field(default_factory=list)
    # How long the last record commands took to be acknowledged, in ms
    record_latency_ms: int | None = None
    # App version of the relay box this camera is reached through (relay driver only)
    box_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "connecting": self.connecting,
            "error": self.error,
            "note": self.note,
            "model": self.model,
            "lens": self.lens,
            "recording": self.recording,
            "recording_unsure": self.recording_unsure,
            # Seconds it has recorded, as this is sent, and the seconds after which it stops by itself (the A7 III)
            "recording_for": None if self.recording_since is None else round(time.monotonic() - self.recording_since, 1),
            "recording_limit": limit_of(self.model),
            "battery": self.battery,
            "battery_minutes": self.battery_minutes,
            "charging": self.charging,
            "storage": dict(self.storage) if self.storage else None,
            "box_power": self.box_power,
            "settings": dict(self.settings),
            "options": {k: list(v) for k, v in self.options.items()},
            "fps": round(self.fps, 1),
            "width": self.width,
            "height": self.height,
            "has_frame": self.has_frame,
            "extra": [dict(e) for e in self.extra],
            "touch": dict(self.touch) if self.touch else None,
            "focus_boxes": list(self.focus_boxes),
            "record_latency_ms": self.record_latency_ms,
            "box_version": self.box_version,
        }

    def get_extra(self, key: str) -> dict[str, Any] | None:
        return next((e for e in self.extra if e["key"] == key), None)


class FrameBuffer:
    """Holds the most recent JPEG frame and wakes up anyone waiting for a new one.

    Live view is "latest frame wins": slow consumers skip frames instead of
    building up latency.
    """

    FPS_WINDOW = 3.0

    def __init__(self) -> None:
        self._frame: bytes | None = None
        self._seq = 0
        self._waiting: set[asyncio.Future] = set()
        self._times: list[float] = []
        self._recent: deque[float] = deque(maxlen=400)   # when pictures came, for fps()
        self._first = 0.0

    @property
    def latest(self) -> bytes | None:
        return self._frame

    @property
    def seq(self) -> int:
        return self._seq

    def age(self) -> float | None:
        """Seconds since the latest picture came in, or None without one."""
        return max(0.0, time.monotonic() - self._recent[-1]) if self._frame is not None and self._recent else None

    def fps(self) -> float:
        """Pictures a second. After a pause (a busy computer, a Wi-Fi hiccup) the ones that waited arrive all at
        once: that isn't a faster camera, so never more than came in the last FPS_WINDOW seconds."""
        if len(self._times) < 2:
            return 0.0
        now, span = time.monotonic(), self._times[-1] - self._times[0]
        rate = (len(self._times) - 1) / span if span > 0 else float("inf")
        if now - self._first < self.FPS_WINDOW:      # just started: the window isn't full yet
            return rate if span > 0 else 0.0
        return min(rate, sum(t > now - self.FPS_WINDOW for t in self._recent) / self.FPS_WINDOW)

    def clear(self) -> None:
        self._frame = None
        self._times.clear()
        self._recent.clear()

    async def put(self, jpeg: bytes) -> None:
        now = asyncio.get_running_loop().time()
        if not self._recent:
            self._first = now
        self._recent.append(now)
        self._times.append(now)
        if len(self._times) > 30:
            self._times.pop(0)
        self._frame = jpeg
        self._seq += 1
        waiting, self._waiting = self._waiting, set()
        for fut in waiting:
            if not fut.done():
                fut.set_result(None)

    async def wait_next(self, last_seq: int, timeout: float = 5.0) -> tuple[int, bytes | None]:
        """Wait for a frame newer than ``last_seq``. Returns (seq, jpeg)."""
        if self._seq == last_seq:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            timer = loop.call_later(timeout, lambda: fut.done() or fut.set_result(None))
            self._waiting.add(fut)
            try:
                await fut
            finally:
                timer.cancel()
                self._waiting.discard(fut)
        return self._seq, self._frame


class Camera:
    """Base class for camera drivers.

    Subclasses implement ``_run`` (connect + keep live view flowing until
    cancelled), ``set_setting`` and ``set_recording``. They update
    ``self.state`` and call ``self.notify()`` when it changes, and push JPEG
    frames with ``await self.frames.put(jpeg)``.
    """

    driver = "base"
    driver_label = "Base"
    # Preview quality (cameras/preview.py): drivers that offer it call ``enable_preview`` in __init__.
    preview = None
    shaper = None
    preview_saves = ""   # what a lighter preview really saves on this camera, shown to the user

    def __init__(self, cam_id: str, name: str, options: dict[str, Any] | None = None):
        self.id = cam_id
        self.name = name
        self.options = options or {}
        self.state = CameraState()
        self.rolling = Rolling(self.state)     # whether it is recording: drivers tell it, rather than set state.recording
        self.frames = FrameBuffer()
        self._listeners: list[Callable[[Camera], None]] = []
        self._task: asyncio.Task | None = None
        # Recent record-command acknowledgement times in seconds, by direction (True = start)
        self.record_times: dict[bool, list[float]] = {True: [], False: []}
        # Called when the driver changes its own options (e.g. the preview quality), to save them
        self.on_options_changed: Callable[[], None] | None = None
        # Called with words that everyone should see now, such as that a film has no sound
        self.on_words: Callable[[Camera, str], None] | None = None
        self.battery_est = BatteryEstimator()
        # Called when only the focus frames moved (many times a second, so apart from ``notify``)
        self.on_boxes: Callable[[Camera], None] | None = None
        # Turned off by the user: kept in the list, but nothing looks for it or connects to it
        self.wanted = True
        # Another computer uses it now (carry.py): the same, until it is used here again
        self.elsewhere = False
        # On hold (locked) by the user: nobody can change its settings, on any screen
        self.held = False
        # How far every screen turns its picture, in degrees clockwise: 0, 90, 180 or 270. For viewing only: the
        # camera and its recordings never change.
        self.rotation = 0
        # Lines every screen draws over its preview (guides.py), None until somebody chose some
        self.guides: dict[str, Any] | None = None
        self.restarting = asyncio.Lock()   # held while it is stopped or started, so quick changes don't cross

    @property
    def enabled(self) -> bool:
        return self.wanted and not self.elsewhere

    @enabled.setter
    def enabled(self, on: bool) -> None:
        self.wanted = on

    def check_hold(self) -> None:
        if self.held:
            raise CameraHeld()

    def set_focus_boxes(self, boxes: list[dict[str, Any]]) -> None:
        if boxes != self.state.focus_boxes:
            self.state.focus_boxes = boxes
            if self.on_boxes:
                self.on_boxes(self)

    # ----- battery and card ---------------------------------------------------
    def sample_battery(self, now: float | None = None) -> None:
        """Feed the battery estimate. Called on every state change, so drivers needn't."""
        if self.state.connected and self.state.battery is not None:
            self.battery_est.add(time.monotonic() if now is None else now, self.state.battery,
                                 self.state.charging)

    def battery_time(self, now: float | None = None) -> dict[str, Any] | None:
        """{"minutes", "state"} for the screen: the camera's own minutes if it gives them, else the estimate.

        state: "native" (the camera's figure), "estimate", "estimating", "steady" (not falling) or "charging".
        """
        s = self.state
        if not s.connected or (s.battery is None and s.battery_minutes is None):
            return None
        if s.battery_minutes is not None and s.battery_minutes >= 0:
            return {"minutes": int(s.battery_minutes), "state": "native"}
        est = self.battery_est.estimate(time.monotonic() if now is None else now)
        if est["minutes"] is not None:
            est["minutes"] = int(round(est["minutes"]))
        return est

    # ----- preview quality ---------------------------------------------------
    def enable_preview(self, saves: str, default: str = "Full", throttle: bool = True,
                       settings_file: str | None = None) -> None:
        """Offer the Preview quality settings. Saved in ``settings_file`` if given, else in the options."""
        from .preview import FrameShaper, PreviewQuality

        self.preview = PreviewQuality(settings_file, store=None if settings_file else self.options,
                                      default=default, on_save=self._options_changed)
        self.shaper = FrameShaper(self, throttle)
        self.preview_saves = saves
        self.refresh_preview_extra(notify=False)

    def _options_changed(self) -> None:
        if self.on_options_changed:
            self.on_options_changed()

    def refresh_preview_extra(self, notify: bool = True) -> None:
        if self.preview is None:
            return
        keep = [e for e in self.state.extra if e.get("group") != "Preview"]
        self.state.extra = keep + self.preview.extra(self.state.connected, self.preview_saves)
        if notify:
            self.notify()

    async def push_frame(self, jpeg: bytes) -> None:
        """Hand a live view frame on, shaped by the preview quality if the driver offers it."""
        if self.shaper is not None:
            await self.shaper.deliver(jpeg)
        else:
            await self.frames.put(jpeg)

    def handles_preview(self, key: str) -> bool:
        return self.preview is not None and self.preview.handles(key)

    async def set_preview(self, key: str, value: str) -> None:
        try:
            self.preview.set(key, value)
        except ValueError as exc:
            raise CameraError(str(exc)) from exc
        await self.preview_changed()
        self.refresh_preview_extra()

    async def preview_changed(self) -> None:
        """Drivers that can make the camera itself send less (fewer frames, a smaller picture) do it here."""

    async def change_setting(self, key: str, value: str) -> str | None:
        """A setting from the screen: the preview quality is handled here, anything else by the driver."""
        self.check_hold()
        if self.handles_preview(key):
            await self.set_preview(key, value)
            return None
        return await self.set_setting(key, value)

    # ----- lifecycle -------------------------------------------------------
    def start(self) -> None:
        """Connect, and stay connected. Does nothing for a camera that is turned off."""
        if self.enabled and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._supervise(), name=f"camera-{self.id}")

    async def stop(self) -> None:
        task = self._task
        if task:
            task.cancel()
            # A driver tidying up a dropped session can miss being told once, and would go on reconnecting
            while not (await asyncio.wait({task}, timeout=STOP_AGAIN))[0]:
                task.cancel()
            self._task = None
        self.state.connected = False
        self.state.connecting = False
        self.rolling.let_go()
        self.state.focus_boxes = []
        self.notify()

    async def _supervise(self) -> None:
        """Run the driver, reconnecting if it drops.

        After losing a working connection we retry almost at once. The wait only
        grows while the camera can't be reached at all.
        """
        delay = FIRST_RETRY
        while True:
            self.state.connecting = True
            self.state.error = None
            self.notify()
            try:
                await self._run()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep the camera alive whatever happens
                log.warning("camera %s (%s) error: %s", self.id, self.driver, exc)
                self.state.error = str(exc) or exc.__class__.__name__
            if self.state.connected:
                delay = FIRST_RETRY
            # ``recording`` keeps its last known value for a while, marked unsure: losing the link doesn't
            # stop the camera recording. Drivers say how it is when they reconnect.
            self.rolling.lost()
            self.state.connected = False
            self.state.connecting = False
            self.state.focus_boxes = []
            self.notify()
            await asyncio.sleep(delay)
            delay = min(max(delay * 2, 1.0), MAX_RETRY)

    async def _run(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    # ----- control ---------------------------------------------------------
    async def set_setting(self, key: str, value: str) -> str | None:  # pragma: no cover - abstract
        """Change a setting. May return a short note for the user, e.g. "Nearest supported: 4500K"."""
        raise NotImplementedError

    def kelvin_range(self) -> tuple[float, float, float] | None:
        """(lowest, highest, step) if a colour temperature can be typed in (the "kelvin" extra setting)."""
        e = self.state.get_extra(KELVIN_KEY)
        if not e or e.get("type") != "range" or e.get("min") is None or e.get("max") is None:
            return None
        return float(e["min"]), float(e["max"]), float(e.get("step") or 1)

    async def set_recording(self, recording: bool) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    async def record(self, recording: bool) -> None:
        """``set_recording``, timing how long the camera takes to acknowledge it."""
        t0 = time.monotonic()
        self.rolling.asked(recording)
        await self.set_recording(recording)
        self.rolling.asked(recording)
        took = time.monotonic() - t0
        times = self.record_times[recording]
        times.append(took)
        del times[:-5]
        self.state.record_latency_ms = round(self.record_latency(recording) * 1000)
        log.info("camera %s %s recording acknowledged in %.0f ms (average %.0f ms)", self.id,
                 "started" if recording else "stopped", took * 1000, self.record_latency(recording) * 1000)

    async def settle(self) -> None:
        """A person says that this unsure camera has stopped."""
        self.rolling.settled()
        self.notify()

    def record_latency(self, recording: bool = True) -> float | None:
        """Average acknowledgement time of the last few record commands, in seconds."""
        times = self.record_times[recording]
        return sum(times) / len(times) if times else None

    def record_offset(self) -> float:
        """Extra start delay of this camera set by hand (option ``record_offset_ms``), in seconds."""
        try:
            return float(self.options.get("record_offset_ms") or 0) / 1000
        except (TypeError, ValueError):
            return 0.0

    # ----- events ----------------------------------------------------------
    def add_listener(self, fn: Callable[["Camera"], None]) -> None:
        self._listeners.append(fn)

    def notify(self) -> None:
        self.sample_battery()
        for fn in list(self._listeners):
            try:
                fn(self)
            except Exception:  # noqa: BLE001
                log.exception("listener failed")

    def secret_options(self) -> set[str]:
        """The options that no page is ever sent. One that a page leaves empty stays as it was."""
        return {"password"}

    def to_dict(self) -> dict[str, Any]:
        secret = self.secret_options()
        self.state.fps = self.frames.fps()
        self.state.has_frame = self.frames.latest is not None
        self.refresh_preview_extra(notify=False)   # keeps "Sending now" current, whatever the driver did
        return {
            "id": self.id,
            "name": self.name,
            "driver": self.driver,
            "driver_label": self.driver_label,
            "options": {k: v for k, v in self.options.items() if k not in secret},
            "enabled": self.enabled,
            "elsewhere": self.elsewhere,
            "held": self.held,
            "rotation": self.rotation,
            "guides": self.guides,
            "state": {**self.state.to_dict(), "recording_known": self.rolling.known, "stop_due": self.rolling.stop_due,
                      "battery_time": self.battery_time(),
                      "colour": describe_colour(self.state)},
        }


class CameraError(Exception):
    """Raised by drivers for errors worth showing to the user."""


class CameraHeld(CameraError):
    """The camera is on hold, so it can't be changed."""

    def __init__(self) -> None:
        super().__init__("Camera is on hold. Release it first (the padlock)")
