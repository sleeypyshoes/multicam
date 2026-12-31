"""Owns the cameras (any number: the computer and the Wi-Fi set the limit), the config file, and change notifications."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from . import __version__
from .borrowed_clips import BorrowedClips
from .carry import Carry
from .cameras import DRIVER_FIELDS, DRIVERS, Camera, CameraError, device
from .cameras import preview as pv
from .cameras.borrowed import BorrowedCamera
from .guides import saved as saved_guides
from .kit import Kit, KitError
from .kit.camera import KEPT as KIT_KEPT, PREFIX as KIT, KitCamera
from .lending import Lending
from .lights import Lights
from .room import Room
from .scenes import FRESH, Scenes
from .switcher import Switcher
from .proxies import TakePictures
from .takes import TakeLog, now_iso, stamp, summary

log = logging.getLogger(__name__)

TICK_SECONDS = 20   # how often time-based readouts (battery time left) are checked for a change
ROLL_SECONDS = 2    # ... and whether a camera's recording has become unsure, or it stopped by itself (cameras/rolling.py)
BACK_SETTLE = 6.0   # seconds a camera that is back gets to say whether it records, before it is told to stop
LATE_STOP = "late_stop"
KEPT = 86400.0      # seconds; an older note of what was recording says nothing any more

# What everyone is told about a camera's recording: kind -> (level, words)
ALERTS = {
    "stopped": ("error", "{name} has stopped recording. Nobody stopped it here"),
    "stopped_away": ("error", "{name} is back, and it isn't recording any more"),
    "lost": ("warning", "{name} dropped out while recording. It may still be recording"),
    "soon": ("warning", "{name} stops by itself in about 2 minutes, at its 29-minute limit"),
    "limit": ("warning", "{name} has reached its 29-minute limit and may have stopped. Check the camera"),
    "stop_due": ("warning", "{name} is out of reach, so it may go on recording. It will be told to stop if it is back within 30 minutes"),
    "late_stop": ("ok", "{name} is back, and has been told to stop"),
    "late_stop_failed": ("error", "{name} is back, but it didn't stop. Stop it on the camera"),
}
AWAY = "Not connected, so it may go on recording. It will be told to stop if it is back within 30 minutes"
NOT_THERE = "Not connected, so it is not recording"

ROTATIONS = (0, 90, 180, 270)

# Options that name a file or a program on this machine. They come from config.json or from the program itself
# (a relay box's own settings file), never from a request: what a page sends for them is left out.
HERE_ONLY = ("bridge", "settings_file", KIT_KEPT)


def asked_options(options: Any) -> dict[str, Any]:
    """A camera's options as a page or another device sent them: a dict, without the ones only this machine sets."""
    if not isinstance(options, dict):
        return {}
    return {k: v for k, v in options.items() if k not in HERE_ONLY}
DEFAULT_CONFIG: dict[str, Any] = {
    "layout": "auto",  # auto | 1 | 2 | 4
    "preview_quality": "",   # the last preset chosen for every camera at once ("" = never)
    "lan_access": False,     # phones and tablets on the Wi-Fi, with a PIN (see lan.py)
    "update_repo": "sleeypyshoes/multicam",   # GitHub "owner/name" the app updates from ("" = off)
    "hold_rec": False,       # a camera on hold can't be started or stopped with its own REC button either
    "switcher": {"on": False, "camera_id": "", "countdown": False, "auto": False},   # live switching (switcher.py)
    "cameras": [],
}


class CameraManager:
    has_kit = True      # whether plug-ins can control kit here

    def __init__(self, config_path: Path | None):
        self.config_path = config_path
        self.config: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
        self.cameras: list[Camera] = []
        self.updater = None   # multicam.updater.Updater on the desktop app, if updates are on
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._ticker: asyncio.Task | None = None
        self._roll_ticker: asyncio.Task | None = None
        # Which cameras may be recording, kept beside the config: a restart of multicam doesn't stop a camera
        self._rolling_file = config_path.with_name("recording.json") if config_path else None
        self._rolling_saved: list[str] = []
        self._late: dict[str, asyncio.Task] = {}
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
        self._unmade: list[Any] = []    # camera entries of config.json that couldn't be set up (see load)
        self.config_damaged = ""        # where a config.json that couldn't be read was put aside ("" = it was fine)
        self._commands: list[tuple[bool, str]] = []   # record commands being carried out: (start?, source)
        self.switcher = Switcher(self)
        # What plug-ins control (kit/): None on a relay box and in the practice, which have none
        self.kit: Kit | None = None
        if self.has_kit:
            self.kit = Kit(config_path.parent if config_path else None, self._emit, busy=lambda: bool(self.busy()))
            self.kit.watchers.append(self._kit_changed)
            self.kit.moves.switcher = self.switcher
            self.kit.moves.look = self._picture_now
            self.switcher.auto.turning_within = self.kit.moves.turning_within
        self.room: Room | None = None
        self.lights = Lights(config_path.parent if config_path else None, self._emit, kit=self.kit)
        if self.kit:
            self.lights.batteries.moving = self.kit.moving
        self.lights.other_kit = lambda: {c.id for c in self.cameras} | {d.id for d in (self.kit.devices if self.kit else [])}
        self.lights.air.recording = lambda: bool(self.busy() or self.unsure())
        self.room = Room(self)
        self.scenes = Scenes(config_path.parent if config_path else None, self._emit, self, self.lights, self.kit) if self.kit else None
        # Cameras of other devices here, and the ones here on other devices (lending.py)
        self.lending = Lending(self, config_path.parent if config_path else None) if self.has_kit else None
        self.clips = BorrowedClips(self, config_path.parent if config_path else None) if self.has_kit else None
        # The set-up on more than one computer (carry.py). A demo, the practice and a relay box have only their own
        self.carry = Carry(self, config_path.parent) if config_path and self.kit else None

    def no_kit(self) -> None:
        """A relay box: nothing that plug-ins control."""
        self.kit = self.lights.kit = self.scenes = self.carry = self.lending = self.clips = None

    # ----- config ---------------------------------------------------------
    def load(self) -> None:
        if self.config_path and self.config_path.exists():
            self.config.update(self._read_config())
        cameras = self.config.get("cameras")
        for entry in (cameras if isinstance(cameras, list) else []):
            try:
                self._create(entry)
            except Exception as exc:   # one camera this version can't make must not keep the others away
                log.error("left out a camera from %s that can't be set up (%s): %r", self.config_path, exc, entry)
                self._unmade.append(entry)
        self._own_camera()
        self._load_rolling()

    def _own_camera(self) -> None:
        """On a phone or tablet, its own camera is in the list from the first start: off, as it is a person's to turn on. One
        that was removed stays away, until it is added again by hand."""
        if not device.address() or self.config.get("own_camera_offered"):
            return
        self.config["own_camera_offered"] = True
        if not any(cam.driver == device.DeviceCamera.driver for cam in self.cameras):
            self._create({"name": f"This {device.device()}", "driver": device.DeviceCamera.driver, "enabled": False})
        self.save()

    def _read_config(self) -> dict[str, Any]:
        """What config.json holds. One that can't be read as settings (a power cut mid-write, a slip while editing it by
        hand) is kept beside it under another name and the app starts with none, rather than not starting at all."""
        assert self.config_path
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            return data
        except (ValueError, OSError) as exc:
            kept = self.config_path.with_name(f"{self.config_path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
            try:
                self.config_path.replace(kept)
            except OSError:
                kept = self.config_path
            log.error("the settings in %s can't be read (%s): starting without them, the file is kept as %s",
                      self.config_path, exc, kept)
            self.config_damaged = str(kept)
            return {}

    def _load_rolling(self) -> None:
        try:
            data = json.loads(self._rolling_file.read_text(encoding="utf-8")) if self._rolling_file else {}
            ids, at = list(data.get("cameras") or []), float(data.get("ts") or 0) / 1000
        except (OSError, ValueError, TypeError, AttributeError):
            return
        self._rolling_saved = ids
        if 0 <= time.time() - at < KEPT:
            for cam in self.cameras:
                if cam.id in ids:
                    cam.rolling.restore()
                    if not cam.enabled:
                        cam.rolling.let_go()

    def _save_rolling(self) -> None:
        ids = [c.id for c in self.cameras if c.state.recording or c.state.recording_unsure]
        if not self._rolling_file or ids == self._rolling_saved:
            return
        self._rolling_saved = ids
        try:
            if ids:
                tmp = self._rolling_file.with_suffix(".tmp")
                tmp.write_text(json.dumps({"cameras": ids, "ts": round(time.time() * 1000)}), encoding="utf-8")
                tmp.replace(self._rolling_file)
            else:
                self._rolling_file.unlink(missing_ok=True)
        except OSError:
            log.warning("couldn't save which cameras are recording")    # never worth disturbing a recording for

    @staticmethod
    def entry_of(c: Camera) -> dict[str, Any]:
        """A camera as config.json has it."""
        return {"id": c.id, "name": c.name, "driver": c.driver, "enabled": c.wanted, "held": c.held,
                "rotation": c.rotation, "guides": c.guides, "options": c.options}

    def save(self) -> None:
        if not self.config_path:
            return
        self.config["cameras"] = [self.entry_of(c) for c in self.cameras] + self._unmade      # kept as they were: a newer version may know what they are
        tmp = self.config_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.config, indent=2))
            f.flush()
            os.fsync(f.fileno())      # on the disk before it takes the old one's place: a power cut leaves one or the other
        tmp.replace(self.config_path)

    def _create(self, entry: dict[str, Any]) -> Camera:
        driver = entry.get("driver", "simulated")
        cls = KitCamera if str(driver).startswith(KIT) else DRIVERS.get(driver)
        if not cls:
            raise CameraError(f"Unknown camera type {driver}")
        cam = cls(entry.get("id") or uuid.uuid4().hex[:8], entry.get("name") or "Camera",
                  dict(entry.get("options") or {}))
        if isinstance(cam, KitCamera):
            cam.driver, cam.kit = str(driver), self.kit
        cam.enabled = entry.get("enabled") is not False
        cam.held = entry.get("held") is True
        cam.rotation = entry.get("rotation") if entry.get("rotation") in ROTATIONS else 0
        cam.guides = saved_guides(entry.get("guides"))
        cam.add_listener(self._on_camera_change)
        cam.on_options_changed = self.save
        cam.on_boxes = self._on_boxes
        cam.on_words = self._on_words
        if isinstance(cam, BorrowedCamera):
            cam.clips = self.clips
        if hasattr(cam, "key_file") and self.config_path:
            cam.key_file = self.config_path.with_name("box-key")       # this monitor's own, for its relay boxes
        # A camera with no preview quality of its own starts with the one chosen for every camera
        everyone = self.config.get("preview_quality")
        if cam.preview is not None and not cam.preview.saved and everyone in pv.PRESETS:
            cam.preview.size, cam.preview.fps_choice, cam.preview.jpeg = pv.PRESETS[everyone]
            cam.refresh_preview_extra(notify=False)
        self.cameras.append(cam)
        return cam

    def _kit_changed(self, plugins: set[str]) -> None:
        """Plug-ins were switched on or off, or changed: their cameras connect again, as they are now."""
        for cam in self.cameras:
            if isinstance(cam, KitCamera) and cam.plugin_id in plugins and cam.enabled:
                asyncio.get_running_loop().create_task(self._again(cam), name=f"again-{cam.id}")
        self._broadcast_list()

    async def _again(self, cam: Camera) -> None:
        async with cam.restarting:
            await cam.stop()
            cam.start()

    def _on_boxes(self, cam: Camera) -> None:
        self._emit({"type": "focus_boxes", "camera_id": cam.id, "boxes": cam.state.focus_boxes})

    # ----- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self.carry:
            self.carry.begin()
        if self.kit:
            self.kit.start()
        for c in self.cameras:
            c.start()
        if self.lending and self.clips:
            self.lending.start()
            self.clips.start()
        self.pictures.launch()
        if self._ticker is None or self._ticker.done():
            self._ticker = asyncio.create_task(self._tick(), name="camera-ticker")
        if self._roll_ticker is None or self._roll_ticker.done():
            self._roll_ticker = asyncio.create_task(self._watch_rolling(), name="recording-ticker")
        self.switcher.auto.check()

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

    async def _watch_rolling(self) -> None:
        while True:
            await asyncio.sleep(ROLL_SECONDS)
            self.check_rolling()

    def check_rolling(self) -> None:
        for cam in list(self.cameras):
            changed, tell = cam.rolling.check()
            if changed:
                cam.notify()
            for kind in tell:
                self.alert(cam, kind)

    def alert(self, cam: Camera, kind: str) -> None:
        """``{type: "camera_alert", camera_id, kind, level, text, at, ts}`` to every viewer."""
        level, words = ALERTS[kind]
        log.warning("camera %s: %s", cam.id, kind)
        self._emit({"type": "camera_alert", "camera_id": cam.id, "camera_name": cam.name, "kind": kind, "level": level,
                    "text": words.format(name=cam.name), **stamp()})

    def _on_words(self, cam: Camera, words: str) -> None:
        self._emit({"type": "camera_alert", "camera_id": cam.id, "camera_name": cam.name, "kind": "words", "level": "warning",
                    "text": f"{cam.name}: {words}", **stamp()})

    async def stop(self) -> None:
        for task in (self._ticker, self._roll_ticker, *self._late.values()):
            if task is not None:
                task.cancel()
        self._ticker = self._roll_ticker = None
        self.switcher.auto.stop()
        if self.carry:
            await self.carry.close()
        if self.lending and self.clips:
            await self.lending.close()
            await self.clips.close()
        await self.pictures.close()
        if self.scenes:
            await self.scenes.close()
        await self.lights.close()
        if self.kit:
            await self.kit.close()
        await asyncio.gather(*(c.stop() for c in self.cameras), return_exceptions=True)

    # ----- camera list editing ----------------------------------------------
    def get(self, cam_id: str) -> Camera:
        for c in self.cameras:
            if c.id == cam_id:
                return c
        raise KeyError(cam_id)

    def known_wifi(self, but: Camera | None = None) -> dict[str, str]:
        """{network: password} from the cameras set up here, the newest last. Never given to a page: it gets the names only."""
        joined = [c for c in self.cameras if c is not but and c.options.get("network") and c.options.get("password")]
        found: dict[str, str] = {}
        for c in sorted(joined, key=lambda c: c.state.connected):      # of two for one network, the one that is known to work
            found.pop(c.options["network"], None)
            found[c.options["network"]] = c.options["password"]
        return found

    def _fill_in_wifi(self, driver: str, options: dict[str, Any], but: Camera | None = None) -> None:
        """A network another camera has joined needs no password typed again."""
        if any(f.get("type") == "wifi" for f in DRIVER_FIELDS.get(driver, [])) and options.get("network") and not options.get("password"):
            if known := self.known_wifi(but).get(options["network"]):
                options["password"] = known

    async def add(self, entry: dict[str, Any]) -> Camera:
        entry = dict(entry)
        entry.pop("id", None)
        entry["options"] = asked_options(entry.get("options"))
        if str(entry.get("driver")).startswith(KIT):
            if not self.kit:
                raise CameraError("Plug-ins don't work here")
            try:
                plugin = self.kit.plugin(str(entry["driver"]).removeprefix(KIT))
            except KitError as exc:
                raise CameraError(str(exc)) from exc
            if plugin.device != "camera":
                raise CameraError("That plug-in isn't for a camera")
        if entry.get("driver") == "simulated":
            entry["options"]["index"] = len(self.cameras)
        self._fill_in_wifi(str(entry.get("driver")), entry["options"])
        if entry.get("driver") == BorrowedCamera.driver:
            same = [c for c in self.cameras if c.driver == BorrowedCamera.driver and all(c.options.get(k) == entry["options"].get(k) for k in ("machine", "camera"))]
            if same:
                raise CameraError(f"It is in your list already, as {same[0].name}")
        cam = self._create(entry)
        if isinstance(cam, BorrowedCamera):
            cam.first = True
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
        self._save_rolling()
        self._broadcast_list()
        self.switcher.camera_removed()

    async def update(self, cam_id: str, name: str | None = None, options: dict | None = None) -> Camera:
        cam = self.get(cam_id)
        if options is not None:
            options = asked_options(options)
            cam.check_hold()   # it reconnects
        if name:
            cam.name = name
        if options is not None:
            if options.get("network", "") != cam.options.get("network", ""):
                self._fill_in_wifi(cam.driver, options, but=cam)
            # keep a saved password if the UI sent a blank one
            for secret in cam.secret_options():
                if not options.get(secret) and cam.options.get(secret):
                    options[secret] = cam.options[secret]
            if isinstance(cam, KitCamera) and options.get("address", "") != cam.options.get("address", ""):
                cam.options.pop(KIT_KEPT, None)      # what its plug-in kept was about another camera
                options.pop(KIT_KEPT, None)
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
        if isinstance(cam, BorrowedCamera):
            cam.first = on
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

    def _picture_now(self, cam_id: str) -> tuple[bytes, int] | None:
        """The camera's picture and how far the screens turn it, if there is a fresh one: for a position in a move (kit/moves.py)."""
        cam = next((c for c in self.cameras if c.id == cam_id), None)
        age = cam.frames.age() if cam and cam.enabled and cam.state.connected else None
        return (bytes(cam.frames.latest), cam.rotation) if cam and age is not None and age <= FRESH and cam.frames.latest else None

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
        for that event and the take's log. A camera that is switched on but not
        connected is in the answer and in the event too, with what that means for it.
        """
        cams = [c for c in self.cameras if c.enabled and c.state.connected]
        absent = [c for c in self.cameras if c.enabled and not c.state.connected]
        # A start can't reach a camera that is away, and says so. A stop matters only to one that may be recording.
        away = absent if recording else [c for c in absent if c.state.recording or c.state.recording_unsure]
        for cam in self.cameras:
            if recording:
                cam.rolling.stop_due = False       # a new take: an old Stop all must not end it
            elif cam in away:
                cam.rolling.stop_when_back()
                cam.notify()
                self.alert(cam, "stop_due")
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
        errors.update({c.id: NOT_THERE if recording else AWAY for c in away})
        self._emit(self.recording_event(recording, asked, cams + away, confirmed, errors, source))
        return errors

    async def record_one(self, cam: Camera, recording: bool) -> None:
        """One camera's REC button: as ``Camera.record``, then the same ``recording`` event."""
        if self.config.get("hold_rec"):
            cam.check_hold()
        cam.rolling.stop_due = False
        asked = time.time()
        try:
            with self._command(recording, "camera"):
                await cam.record(recording)
        except Exception as exc:
            self._emit(self.recording_event(recording, asked, [cam], {}, {cam.id: str(exc)}, "camera"))
            raise
        self._emit(self.recording_event(recording, asked, [cam], {cam.id: time.time()}, {cam.id: None}, "camera"))

    async def record_lent(self, cam: Camera, recording: bool) -> None:
        """Another machine starts or stops a camera that it borrows. No ``recording`` event: the PiPrompter here would take a stop for
        the end of what it is doing itself."""
        if self.config.get("hold_rec"):
            cam.check_hold()
        cam.rolling.stop_due = False
        with self._command(recording, "lent"):
            await cam.record(recording)

    @contextmanager
    def _command(self, recording: bool, source: str) -> Iterator[None]:
        """While the cameras carry out a record command: a take that starts or ends now is ``source``'s."""
        command = (recording, source)
        self._commands.append(command)
        try:
            yield
        finally:
            self._commands.remove(command)

    def busy(self) -> list[str]:
        """What heavy work elsewhere on this computer must wait for (``busy`` in GET /api/ping): ``["recording"]`` from
        the moment a start is asked for until the last camera has stopped, else an empty list."""
        starting = any(on for on, _source in self._commands)
        return ["recording"] if starting or any(c.state.recording for c in self.cameras) else []

    def unsure(self) -> list[str]:
        """``["recording"]`` while a camera may be recording and nobody can tell (``unsure`` in GET /api/ping)."""
        return ["recording"] if any(c.state.recording_unsure for c in self.cameras) else []

    async def settle(self, cam: Camera) -> None:
        """A person says that an unsure camera has stopped. One that can be reached is told to stop, to be certain."""
        if not cam.state.recording_unsure:
            raise CameraError("There is nothing unsure about this camera")
        if self.config.get("hold_rec"):
            cam.check_hold()
        if cam.state.connected:
            with self._command(False, "camera"):
                await cam.record(False)
        else:
            await cam.settle()

    async def _late_stop(self, cam: Camera) -> None:
        """Stop all was pressed while this camera was away, and now it is back."""
        end = time.monotonic() + BACK_SETTLE
        while cam.state.connected and cam.state.recording_unsure and time.monotonic() < end:
            await asyncio.sleep(0.2)
        if not cam.state.connected or not cam.rolling.stop_due:
            return      # gone again: the next time, then
        if cam.state.recording or cam.state.recording_unsure:
            try:         # no ``recording`` event: the PiPrompter would take that for a stop of what it is doing now
                with self._command(False, LATE_STOP):
                    await cam.record(False)
            except Exception as exc:  # noqa: BLE001
                cam.rolling.stop_due = False
                log.warning("late stop of %s: %s", cam.id, exc)
                self.alert(cam, "late_stop_failed")
            else:
                self.alert(cam, "late_stop")
        cam.rolling.stop_due = False
        cam.notify()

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
            "hold_rec": bool(self.config.get("hold_rec")),
            "elsewhere": self.carry.elsewhere if self.carry else "",
            "take": summary(self.takes.current, recording=True) if self.takes.current else None,
            "switcher": self.switcher.to_dict(),
            "lights": self.lights.to_dict(),
            "room": self.room.to_dict(),
            "kit": self.kit.to_dict() if self.kit else {"plugins": [], "devices": [], "moves": [], "pretend": False},
            "scenes": self.scenes.to_dict() if self.scenes else None,
            "lending": self.lending.to_dict() if self.lending else None,
            "cameras": [c.to_dict() for c in self.cameras],
        }

    def emit(self, msg: dict[str, Any]) -> None:
        self._emit(msg)

    def _emit(self, msg: dict[str, Any]) -> None:
        self._tell(msg)
        if self.room:
            self.room.heard(msg)

    def _tell(self, msg: dict[str, Any]) -> None:
        for fn in list(self._listeners):
            try:
                fn(msg)
            except Exception:  # noqa: BLE001
                log.exception("listener failed")

    def _on_camera_change(self, cam: Camera) -> None:
        self._emit({"type": "camera", "camera": cam.to_dict()})
        if self.lending:
            self.lending.changed(cam)
        self._check_take()
        self._save_rolling()
        if cam.rolling.stop_due and cam.state.connected and (cam.id not in self._late or self._late[cam.id].done()):
            self._late[cam.id] = asyncio.get_running_loop().create_task(self._late_stop(cam), name=f"late-stop-{cam.id}")

    # ----- takes and marks ----------------------------------------------------------
    def _check_take(self) -> None:
        """A take starts when the first camera starts recording and ends when the last one stops. An unsure camera
        starts none, but keeps one going for as long as it counts, unless Stop all was pressed."""
        rolling = any(c.state.recording and not c.rolling.stop_due and (self._rolling or not c.state.recording_unsure)
                      for c in self.cameras)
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
