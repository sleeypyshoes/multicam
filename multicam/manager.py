"""Owns the cameras (up to MAX_CAMERAS), the config file, and change notifications."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from . import __version__
from .cameras import DRIVERS, Camera, CameraError
from .cameras import preview as pv
from .guides import saved as saved_guides
from .switcher import Switcher
from .proxies import TakePictures
from .takes import TakeLog, now_iso, stamp, summary

log = logging.getLogger(__name__)

MAX_CAMERAS = 4
TICK_SECONDS = 20   # how often time-based readouts (battery time left) are checked for a change

ROTATIONS = (0, 90, 180, 270)
DEFAULT_CONFIG: dict[str, Any] = {
    "layout": "auto",  # auto | 1 | 2 | 4
    "preview_quality": "",   # the last preset chosen for every camera at once ("" = never)
    "lan_access": False,     # phones and tablets on the Wi-Fi, with a PIN (see lan.py)
    "update_repo": "sleeypyshoes/multicam",   # GitHub "owner/name" the app updates from ("" = off)
    "hold_rec": False,       # a camera on hold can't be started or stopped with its own REC button either
    "switcher": {"on": False, "camera_id": "", "countdown": False},   # live switching (switcher.py)
    "cameras": [],
}


class CameraManager:
    def __init__(self, config_path: Path | None):
        self.config_path = config_path
        self.config: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
        self.cameras: list[Camera] = []
        self.updater = None   # multicam.updater.Updater on the desktop app, if updates are on
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._ticker: asyncio.Task | None = None
        self._shown_battery: dict[str, Any] = {}
        # .cube files live next to the config. A demo saves nothing permanently.
        self.lut_dir = (config_path.parent / "luts" if config_path
                        else Path(tempfile.gettempdir()) / "multicam-demo-luts")
        # The marks (and live switches) of each recording, for the edit
        self.takes = TakeLog(config_path.parent / "takes" if config_path
                             else Path(tempfile.gettempdir()) / "multicam-demo-takes")
        self.pictures = TakePictures(self, self.takes.folder.parent / (
            "take-pictures" if config_path else "multicam-demo-take-pictures"))
        self._rolling = False   # any camera recording
        self._commands: list[tuple[bool, str]] = []   # record commands being carried out: (start?, source)
        self.switcher = Switcher(self)

    # ----- config ---------------------------------------------------------
    def load(self) -> None:
        if self.config_path and self.config_path.exists():
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            self.config.update(data)
        for entry in self.config.get("cameras", [])[:MAX_CAMERAS]:
            self._create(entry)

    def save(self) -> None:
        if not self.config_path:
            return
        self.config["cameras"] = [
            {"id": c.id, "name": c.name, "driver": c.driver, "enabled": c.enabled, "held": c.held,
             "rotation": c.rotation, "guides": c.guides, "options": c.options} for c in self.cameras
        ]
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.config, indent=2), encoding="utf-8")
        tmp.replace(self.config_path)

    def _create(self, entry: dict[str, Any]) -> Camera:
        driver = entry.get("driver", "simulated")
        cls = DRIVERS.get(driver)
        if not cls:
            raise CameraError(f"Unknown camera type {driver}")
        cam = cls(entry.get("id") or uuid.uuid4().hex[:8], entry.get("name") or "Camera",
                  dict(entry.get("options") or {}))
        cam.enabled = entry.get("enabled") is not False
        cam.held = entry.get("held") is True
        cam.rotation = entry.get("rotation") if entry.get("rotation") in ROTATIONS else 0
        cam.guides = saved_guides(entry.get("guides"))
        cam.add_listener(self._on_camera_change)
        cam.on_options_changed = self.save
        cam.on_boxes = self._on_boxes
        # A camera with no preview quality of its own starts with the one chosen for every camera
        everyone = self.config.get("preview_quality")
        if cam.preview is not None and not cam.preview.saved and everyone in pv.PRESETS:
            cam.preview.size, cam.preview.fps_choice, cam.preview.jpeg = pv.PRESETS[everyone]
            cam.refresh_preview_extra(notify=False)
        self.cameras.append(cam)
        return cam

    def _on_boxes(self, cam: Camera) -> None:
        self._emit({"type": "focus_boxes", "camera_id": cam.id, "boxes": cam.state.focus_boxes})

    # ----- lifecycle --------------------------------------------------------
    def start(self) -> None:
        for c in self.cameras:
            c.start()
        self.pictures.launch()
        if self._ticker is None or self._ticker.done():
            self._ticker = asyncio.create_task(self._tick(), name="camera-ticker")

    async def _tick(self) -> None:
        """The battery estimate changes with time alone, so send it again when what it shows has moved."""
        while True:
            await asyncio.sleep(TICK_SECONDS)
            for cam in list(self.cameras):
                try:
                    shown = cam.battery_time()
                except Exception:  # noqa: BLE001
                    continue
                if shown != self._shown_battery.get(cam.id):
                    self._shown_battery[cam.id] = shown
                    self._on_camera_change(cam)

    async def stop(self) -> None:
        if self._ticker is not None:
            self._ticker.cancel()
            self._ticker = None
        await self.pictures.close()
        await asyncio.gather(*(c.stop() for c in self.cameras), return_exceptions=True)

    # ----- camera list editing ----------------------------------------------
    def get(self, cam_id: str) -> Camera:
        for c in self.cameras:
            if c.id == cam_id:
                return c
        raise KeyError(cam_id)

    async def add(self, entry: dict[str, Any]) -> Camera:
        if len(self.cameras) >= MAX_CAMERAS:
            raise CameraError(f"Up to {MAX_CAMERAS} cameras are supported")
        entry = dict(entry)
        entry.pop("id", None)
        if entry.get("driver") == "simulated":
            entry.setdefault("options", {})["index"] = len(self.cameras)
        cam = self._create(entry)
        cam.start()
        self.save()
        self._broadcast_list()
        return cam

    async def remove(self, cam_id: str) -> None:
        cam = self.get(cam_id)
        cam.check_hold()
        cam.enabled = False   # so nothing starts it again meanwhile
        await cam.stop()
        if cam in self.cameras:
            self.cameras.remove(cam)
        self.save()
        self._broadcast_list()
        self.switcher.camera_removed()

    async def update(self, cam_id: str, name: str | None = None, options: dict | None = None) -> Camera:
        cam = self.get(cam_id)
        if options is not None:
            cam.check_hold()   # it reconnects
        if name:
            cam.name = name
        if options is not None:
            # keep a saved password if the UI sent a blank one
            if not options.get("password") and cam.options.get("password"):
                options["password"] = cam.options["password"]
            cam.options.update(options)
            async with cam.restarting:
                await cam.stop()
                cam.frames.clear()  # it may be a different camera now
                cam.start()
        self.save()
        self._broadcast_list()
        return cam

    async def set_enabled(self, cam_id: str, on: bool) -> Camera:
        """Turn a camera on or off. Off, it stays in the list and the config, but nothing looks for it or
        connects to it (no Bluetooth, Wi-Fi or USB), and it is left out of Record all and live switching."""
        cam = self.get(cam_id)
        if on == cam.enabled:
            return cam
        if not on:
            cam.check_hold()
        was_live = self.switcher.live() is cam
        cam.enabled = on
        self.save()
        log.info("camera %s turned %s", cam.id, "on" if on else "off")
        if not on:
            self.switcher.camera_off(cam, was_live)
        self._broadcast_list()   # shown at once: letting go of a camera can take a few seconds
        async with cam.restarting:
            if cam.enabled:   # as it is wanted by now
                cam.start()
            else:
                await cam.stop()
                cam.frames.clear()
                cam.state.error = cam.state.note = None
        self._broadcast_list()
        return cam

    def set_held(self, on: bool, cam_id: str | None = None) -> None:
        """Hold (lock) or release a camera, or every one: while held, nobody can change its settings."""
        cams = [self.get(cam_id)] if cam_id else self.cameras
        changed = [c for c in cams if c.held != on]
        for cam in changed:
            cam.held = on
        if changed:
            log.info("%s: %s", "on hold" if on else "released", ", ".join(c.id for c in changed))
            self.save()
        for cam in changed:
            cam.notify()

    def set_rotation(self, rotation: int, cam_id: str | None = None) -> None:
        """Turn a camera's picture (or every camera's) on every screen. Nothing is sent to the camera, so it works
        on hold and during a take."""
        changed = [c for c in ([self.get(cam_id)] if cam_id else self.cameras) if c.rotation != rotation]
        for cam in changed:
            cam.rotation = rotation
        if changed:
            self.save()
        for cam in changed:
            cam.notify()

    def set_guides(self, guides: dict[str, Any], cam_id: str | None = None) -> None:
        """The lines every screen draws over a camera's preview, or over every camera's. Never sent to the camera."""
        changed = [c for c in ([self.get(cam_id)] if cam_id else self.cameras) if c.guides != guides]
        for cam in changed:
            cam.guides = copy.deepcopy(guides)
        if changed:
            self.save()
        for cam in changed:
            cam.notify()

    def set_hold_rec(self, on: bool) -> None:
        self.config["hold_rec"] = on
        self.save()
        self._broadcast_list()

    async def move(self, cam_id: str, index: int) -> None:
        cam = self.get(cam_id)
        self.cameras.remove(cam)
        self.cameras.insert(max(0, min(index, len(self.cameras))), cam)
        self.save()
        self._broadcast_list()

    def set_layout(self, layout: str) -> None:
        if layout not in ("auto", "1", "2", "4"):
            raise CameraError("Layout must be auto, 1, 2 or 4")
        self.config["layout"] = layout
        self.save()
        self._broadcast_list()

    # ----- bulk actions ------------------------------------------------------
    async def set_preview_all(self, preset: str) -> dict[str, str | None]:
        """One preview quality for every camera. Relay boxes are sent it; the rest change here.

        Returns an error (or None) per camera that has the setting.
        """
        if preset not in pv.PRESETS:
            raise CameraError(f"{preset} isn't a preview quality")
        self.config["preview_quality"] = preset
        self.save()

        async def one(cam: Camera) -> str | None:
            if not cam.enabled:
                return "Turned off, so it wasn't changed"
            if cam.preview is None and cam.state.get_extra(pv.QUALITY_KEY) is None:
                return "Not connected, so it couldn't be changed" if not cam.state.connected else \
                    "This camera has no preview quality setting"
            await cam.change_setting(pv.QUALITY_KEY, preset)
            return None

        results = await asyncio.gather(*(one(c) for c in self.cameras), return_exceptions=True)
        self._broadcast_list()
        out = {c.id: (str(r) if isinstance(r, Exception) else r) for c, r in zip(self.cameras, results)}
        log.info("preview quality %s for every camera: %s", preset,
                 ", ".join(f"{k} {v or 'ok'}" for k, v in out.items()))
        return out

    async def record_all(self, recording: bool, source: str = "all") -> dict[str, str | None]:
        """Start/stop recording on every connected camera at (nearly) the same time.

        Cameras take different times to react, so the slowest is sent the command
        first and the faster ones are held back by the difference (see
        ``record_delays``). When every camera has answered, a ``recording`` event
        goes to every listener (see ``recording_event``). ``source`` is who asked,
        for that event and the take's log.
        """
        cams = [c for c in self.cameras if c.enabled and c.state.connected]
        delays = record_delays(cams, recording)
        if any(delays):
            log.info("record %s: holding back %s", "start" if recording else "stop",
                     ", ".join(f"{c.id} {d * 1000:.0f} ms" for c, d in zip(cams, delays)))
        asked = time.time()
        confirmed: dict[str, float] = {}

        async def one(cam: Camera, delay: float) -> None:
            if delay > 0:
                await asyncio.sleep(delay)
            await cam.record(recording)
            confirmed[cam.id] = time.time()

        with self._command(recording, source):
            results = await asyncio.gather(*(one(c, d) for c, d in zip(cams, delays)), return_exceptions=True)
        errors = {c.id: (str(r) if isinstance(r, Exception) else None) for c, r in zip(cams, results)}
        self._emit(self.recording_event(recording, asked, cams, confirmed, errors, source))
        return errors

    async def record_one(self, cam: Camera, recording: bool) -> None:
        """One camera's REC button: as ``Camera.record``, then the same ``recording`` event."""
        if self.config.get("hold_rec"):
            cam.check_hold()
        asked = time.time()
        try:
            with self._command(recording, "camera"):
                await cam.record(recording)
        except Exception as exc:
            self._emit(self.recording_event(recording, asked, [cam], {}, {cam.id: str(exc)}, "camera"))
            raise
        self._emit(self.recording_event(recording, asked, [cam], {cam.id: time.time()}, {cam.id: None}, "camera"))

    @contextmanager
    def _command(self, recording: bool, source: str) -> Iterator[None]:
        """While the cameras carry out a record command: a take that starts or ends now is ``source``'s."""
        command = (recording, source)
        self._commands.append(command)
        try:
            yield
        finally:
            self._commands.remove(command)

    def recording_event(self, recording: bool, asked: float, cams: list[Camera], confirmed: dict[str, float],
                        errors: dict[str, str | None], source: str) -> dict[str, Any]:
        """``{type: "recording", state: "started" | "stopped", at, source, cameras: [...]}``, sent once the
        cameras have answered. ``at`` is when the command was given; each camera's ``confirmed_at`` is when
        it said it had started (or stopped), or null with ``ok: false`` and an ``error``."""
        out = []
        for c in cams:
            entry: dict[str, Any] = {"id": c.id, "name": c.name, "ok": not errors.get(c.id),
                                     "confirmed_at": now_iso(confirmed[c.id]) if c.id in confirmed else None}
            if errors.get(c.id):
                entry["error"] = errors[c.id]
            out.append(entry)
        return {"type": "recording", "state": "started" if recording else "stopped", "source": source,
                "at": now_iso(asked), "ts": round(asked * 1000), "cameras": out}

    # ----- notifications ------------------------------------------------------
    def add_listener(self, fn: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(fn)

    def remove_listener(self, fn: Callable[[dict[str, Any]], None]) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "version": __version__,
            "layout": self.config.get("layout", "auto"),
            "preview_quality": self.config.get("preview_quality", ""),
            "preview_presets": list(pv.PRESETS),
            "update": self.updater.state() if self.updater else None,
            "max_cameras": MAX_CAMERAS,
            "hold_rec": bool(self.config.get("hold_rec")),
            "take": summary(self.takes.current, recording=True) if self.takes.current else None,
            "switcher": self.switcher.to_dict(),
            "cameras": [c.to_dict() for c in self.cameras],
        }

    def emit(self, msg: dict[str, Any]) -> None:
        self._emit(msg)

    def _emit(self, msg: dict[str, Any]) -> None:
        for fn in list(self._listeners):
            try:
                fn(msg)
            except Exception:  # noqa: BLE001
                log.exception("listener failed")

    def _on_camera_change(self, cam: Camera) -> None:
        self._emit({"type": "camera", "camera": cam.to_dict()})
        self._check_take()

    # ----- takes and marks ----------------------------------------------------------
    def _check_take(self) -> None:
        """A take starts when the first camera starts recording and ends when the last one stops."""
        rolling = any(c.state.recording for c in self.cameras)
        if rolling == self._rolling:
            return
        self._rolling = rolling
        # None: multicam wasn't asked (done on the camera itself, or the last camera dropped off)
        source = next((who for on, who in reversed(self._commands) if on == rolling), None)
        if rolling:
            take = self.takes.start([{"id": c.id, "name": c.name} for c in self.cameras if c.enabled], source=source)
            self.switcher.take_started()
            self.pictures.start(take["id"])
            log.info("take %s started", take["id"])
        else:
            self.pictures.finish()
            take = self.takes.stop(source=source)
            log.info("take %s ended", take and take["id"])
        self._emit({"type": "take", "take": summary(take, recording=rolling) if take else None})

    def mark(self, source: str = "page", framed: bool = False) -> dict[str, Any]:
        """"That went wrong": ``{type: "freestyle_mark", at, ts, take_id, source, framed}`` to every listener.
        ``framed``: pressed in multicam's page inside the PiPrompter, which was also told by postMessage."""
        take = self.takes.current
        entry = {**stamp(), "source": source, "framed": framed}
        self.takes.add("mark", entry)
        msg = {"type": "freestyle_mark", **entry, "take_id": take["id"] if take else None}
        log.info("mark from %s%s", source, " (in the prompter)" if framed else "")
        self._emit(msg)
        return msg

    def _broadcast_list(self) -> None:
        self._emit(self.snapshot())


MAX_RECORD_DELAY = 3.0  # seconds; never hold a camera back longer than this


def record_delays(cams: list[Camera], recording: bool) -> list[float]:
    """How long to hold back each camera's record command so they all react together.

    A camera's reaction time is its measured acknowledgement time plus any
    offset set by hand. Measurements are only used once every camera has one;
    until then only the hand-set offsets count.
    """
    measured = [c.record_latency(recording) for c in cams]
    use_measured = all(m is not None for m in measured)
    reaction = [(m if use_measured else 0.0) + c.record_offset() for c, m in zip(cams, measured)]
    if not reaction:
        return []
    slowest = max(reaction)
    return [min(MAX_RECORD_DELAY, max(0.0, slowest - r)) for r in reaction]
