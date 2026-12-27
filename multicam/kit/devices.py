"""The devices that plug-ins control, apart from cameras: sliders and anything else on the Kit sheet, and lights, which show among the
other lights (lights.py). Kept in kit.json beside the config.
"""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import link, moves, plugins
from .plugins import NOT_ON, KitError, Plugin
from .worker import Worker, words

log = logging.getLogger(__name__)

MOST = 12
LOOK = 3.0             # seconds between two looks at which plug-ins are on
AFTER = 2.0                        # seconds that something may still go on after a move
FIRST, LONGEST = 1.0, 15.0         # seconds before a device that is away is tried again
OFTEN = 0.1            # seconds between two messages to the screens
SECRET = "(kept)"      # shown for a password that is there


def name_of(value: Any) -> str:
    out = words(value, 41)
    if not 1 <= len(out) <= 40:
        raise KitError("The name needs 1 to 40 letters")
    return out


def filled_in(plugin: Plugin, given: Any, before: dict[str, Any] | None = None) -> dict[str, str]:
    """What a person filled in, only what this plug-in asks for. A password left empty stays as it was."""
    given, before = given if isinstance(given, dict) else {}, before or {}
    out = {}
    for f in plugin.all_fields():
        value = given.get(f["key"], before.get(f["key"], ""))
        if f["secret"] and not value:
            value = before.get(f["key"], "")
        if not isinstance(value, str) or len(value) > 500:
            raise KitError(f"{f['label']} needs up to 500 letters")
        out[f["key"]] = value if f["secret"] else value.strip()
    if plugin.how != "none" and not out["address"]:
        raise KitError("Find the device first" if plugin.how == "bluetooth" else "Type in its address first")
    return out


class Device:
    """One that is kept, and tried again for as long as it is away."""

    def __init__(self, kit: "Kit", entry: dict[str, Any]) -> None:
        self.kit, self.entry = kit, entry
        self.worker: Worker | None = None
        self.problem = ""
        self.trying = False
        self.order = 0                       # goes up with each thing it is told to do: an older one that still waits is dropped
        self.moves_until = 0.0               # by when it stands still again, as far as it was told
        self.heading: dict[str, int] = {}    # which way each axis last went
        self._task: asyncio.Task | None = None

    @property
    def speed(self) -> float:
        """% of the fastest it can go."""
        return self.entry.get("speed") or moves.SPEED

    @property
    def camera(self) -> str:
        """The camera that is on it."""
        return self.entry.get("camera") or ""

    @property
    def ready(self) -> bool:
        return bool(self.worker and self.worker.ready)

    def start(self) -> None:
        if not self.kit.elsewhere and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._go_on(), name=f"kit-{self.entry['id']}")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.worker = None

    async def _go_on(self) -> None:
        wait = FIRST
        while True:
            began = time.monotonic()
            self.trying = True
            self.kit.changed(self)
            try:
                self.worker = self.kit.worker(self.entry["plugin"], self.entry["options"], self.entry.get("kept"), lambda: self._changed(), self._keep)
                await self.worker.run()
            except KitError as exc:
                self.problem = str(exc)
            except Exception:  # noqa: BLE001 - one device must not take the others with it
                log.exception("kit %s", self.entry["plugin"])
                self.problem = "Something went wrong with it"
            finally:
                self.trying = False
            log.info("kit %s (%s): %s", self.entry["name"], self.entry["plugin"], self.problem)
            self.kit.changed(self)
            wait = FIRST if time.monotonic() - began > 30 else min(wait * 2, LONGEST)
            await asyncio.sleep(wait)

    def _changed(self) -> None:
        if self.ready:
            self.problem = ""
        self.kit.changed(self)

    def _keep(self, value: Any) -> None:
        self.entry["kept"] = value
        self.kit.save_soon()

    async def do(self, what: str, **more: Any) -> None:
        if not self.worker or not self.ready:
            raise KitError(self.problem or "Not connected yet")
        if what == "move":
            self.moves_until = max(self.moves_until, time.monotonic() + more["seconds"] + AFTER)
        await self.worker.do(what, **more)
        if what == "stop":
            self.moves_until = time.monotonic() + AFTER

    def shown(self) -> dict[str, Any]:
        w, plugin = self.worker, self.kit.on.get(self.entry["plugin"])
        secrets = plugin.secrets() if plugin else set(self.entry["options"]) - {"address"}
        return {"id": self.entry["id"], "name": self.entry["name"], "plugin": self.entry["plugin"], "device": self.entry["device"],
                "status": "ready" if self.ready else "off" if not plugin else "starting" if self.trying else "away",
                "problem": "" if self.ready else self.problem, "note": w.note if w else "", "off": w.off if w and self.ready else "", "battery": w.battery if w else None,
                "can": w.can if w else [], "controls": w.controls if w else [], "values": w.values if w else {},
                "beside": self.entry.get("beside") is True, "axes": w.axes if w else [],
                "at": {k: round(v, 1) for k, v in w.at.items()} if w else {}, "speed": self.speed, "camera": self.camera,
                "spots": [s is not None for s in self.entry.get("spots") or [None] * moves.SPOTS],
                "options": {k: v for k, v in self.entry["options"].items() if k not in secrets}}


class Kit:
    """``folder``: where kit.json is. None: a demo, where a plug-in only pretends and nothing is kept.
    ``busy``: whether something records. A plug-in that is switched off or changed is then left as it is until that is over."""

    def __init__(self, folder: Path | None, emit: Callable[[dict[str, Any]], None], busy: Callable[[], bool] = lambda: False,
                 here_too: bool = False, radio: Any = None) -> None:
        self.file = folder / "kit.json" if folder else None
        self._demo = None if folder else tempfile.TemporaryDirectory(prefix="multicam-moves-", ignore_cleanup_errors=True)
        self.pictures = folder / "moves" if folder else Path(self._demo.name)      # type: ignore[union-attr]  # of the positions in moves
        self.on: dict[str, Plugin] = {}
        self.devices: list[Device] = []
        self.watchers: list[Callable[[set[str]], None]] = []       # told which plug-ins changed: the cameras
        self.light_changed: Callable[[Device], None] = lambda _device: None
        self.on_halt: Callable[[], None] = lambda: None      # "stop everything" is more than what moves right now (scenes.py)
        self.elsewhere = False       # another computer uses them now (carry.py)
        self.busy, self.here_too, self.radio = busy, here_too, radio
        self._emit = emit
        self._signature: tuple | None = None
        self._watch: asyncio.Task | None = None
        self._send: asyncio.TimerHandle | None = None
        self._save: asyncio.Task | None = None
        self._saving = asyncio.Lock()
        self._finding = False
        self._tasks: set[asyncio.Task] = set()
        self.moves = moves.Moves(self)
        self._load()

    # ----- the file -----------------------------------------------------------------
    def _load(self) -> None:
        if not self.file:
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            entries = data["devices"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            kept = self.file.with_name(f"kit.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
            try:
                self.file.replace(kept)
            except OSError:
                kept = self.file
            log.error("the kit in %s can't be read (%s): kept as %s", self.file, exc, kept)
            return
        for e in entries:
            try:
                entry = {"id": str(e["id"]), "plugin": str(e["plugin"]), "device": str(e["device"]), "name": name_of(e["name"]),
                         "options": {str(k): str(v) for k, v in e["options"].items()}, "kept": e.get("kept"), "beside": e.get("beside") is True,
                         "camera": str(e.get("camera") or ""), "speed": moves.between(e.get("speed") or moves.SPEED, moves.SPEEDS, "The speed"),
                         "spots": moves.read_spots(e.get("spots"))}
                self.devices.append(Device(self, entry))
            except (KeyError, TypeError, AttributeError, KitError) as exc:
                log.error("left out a device that can't be read (%r)", exc)
        if data.get("live") in moves.LIVE:
            self.moves.live = data["live"]
        for m in data.get("moves") or []:
            try:
                self.moves.moves.append(moves.read_move(m))
            except (KeyError, TypeError, AttributeError, KitError) as exc:
                log.error("left out a move that can't be read (%r)", exc)

    def read_again(self) -> None:
        """The file was changed (carry.py). Nothing is connected now."""
        self.devices, self.moves.moves, self.moves.live = [], [], moves.LIVE[0]
        self._load()

    async def save(self) -> None:
        if not self.file:
            return
        from ..vendor.meshlight.state_file import atomic_write

        async with self._saving:
            data = json.dumps({"devices": [d.entry for d in self.devices], "moves": self.moves.moves, "live": self.moves.live}, indent=2)
            try:
                await asyncio.to_thread(atomic_write, self.file, data)
            except OSError as exc:
                log.error("couldn't save the kit: %s", exc)
                raise KitError("Couldn't save this on the computer. Is its disk full?") from exc

    def keep_task(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def save_soon(self) -> None:
        """What plug-ins want kept, at most once a second."""
        async def later() -> None:
            await asyncio.sleep(1)
            self._save = None
            try:
                await self.save()
            except KitError:
                pass
        if self._save is None:
            self._save = asyncio.create_task(later())

    # ----- which plug-ins are on ----------------------------------------------------
    def start(self) -> None:
        if self._watch is None:
            self.look()
            for d in self.devices:
                d.start()
            self._watch = asyncio.create_task(self._look_again(), name="kit-plugins")

    async def _look_again(self) -> None:
        while True:
            await asyncio.sleep(LOOK)
            try:
                if not self.busy() and await asyncio.to_thread(plugins.signature) != self._signature:
                    await self.apply()
            except Exception:  # noqa: BLE001
                log.exception("looking at the plug-ins")

    def look(self) -> set[str]:
        """Reads which are on. The ids of those that aren't as they were."""
        before, was = self.on, self._signature or ()
        now = plugins.signature()
        self.on = plugins.switched_on()

        def files(of: tuple, plugin_id: str) -> list:
            return [f for f in of if Path(f[0]).parent.name == plugin_id]
        # Its code may be new though what it asks for isn't
        changed = {p for p in {*before, *self.on} if before.get(p) != self.on.get(p) or files(was, p) != files(now, p)}
        self._signature = now
        return changed

    async def apply(self) -> None:
        changed = self.look()
        for d in self.devices:
            if d.entry["plugin"] in changed:
                await d.stop()
                d.start()
        for tell in self.watchers:
            tell(changed)
        self.changed()

    def plugin(self, plugin_id: Any) -> Plugin:
        plugin = self.on.get(plugin_id) if isinstance(plugin_id, str) else None
        if plugin is None:
            raise KitError(NOT_ON)
        return plugin

    def worker(self, plugin_id: str, options: dict[str, Any], kept: Any, changed: Callable[[], None], keep: Callable[[Any], None]) -> Worker:
        w = Worker(self.plugin(plugin_id), options, kept, plugins.runner(), changed, keep, pretend=self.file is None, here_too=self.here_too)
        if isinstance(w.link, link.Bluetooth):
            w.link.moving = self.moving
            if self.radio:
                w.link.radio = self.radio
        return w

    def moving(self) -> bool:
        return bool(set(self.moves.playing) - self.moves.waiting) or any(d.ready and d.moves_until > time.monotonic() for d in self.devices)

    # ----- what screens see ---------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {"plugins": [p.shown() for p in self.on.values() if p.device != "camera"],
                "devices": [d.shown() for d in self.devices if d.entry["device"] != "light"],
                "moves": self.moves.to_list(), "live": self.moves.live, "pretend": self.file is None}

    def changed(self, device: Device | None = None) -> None:
        if device and device.entry["device"] == "light":
            self.light_changed(device)
        elif self._send is None:
            self._send = asyncio.get_running_loop().call_later(OFTEN, self._sent)

    def _sent(self) -> None:
        self._send = None
        self._emit({"type": "kit", **self.to_dict()})

    # ----- what people do -----------------------------------------------------------
    def get(self, device_id: str) -> Device:
        for d in self.devices:
            if d.entry["id"] == device_id:
                return d
        raise KitError("That isn't here any more")

    async def find(self, plugin_id: Any) -> list[dict[str, Any]]:
        plugin = self.plugin(plugin_id)
        if plugin.how != "bluetooth":
            raise KitError("Type in its address. Only Bluetooth devices can be found")
        if self.file is None:
            return [{"address": "pretend", "name": f"Pretend {plugin.names[0] if plugin.names else 'device'}", "signal": -50}]
        if self.moving():
            raise KitError("Something is moving. Look for it once that stands still")
        if self._finding:
            raise KitError("Already looking. Wait a moment")
        self._finding = True
        try:
            return await link.nearby(plugin, self.radio)
        finally:
            self._finding = False

    async def add(self, plugin_id: Any, name: Any, options: Any) -> Device:
        plugin, name = self.plugin(plugin_id), name_of(name)
        if plugin.device == "camera":
            raise KitError("Add a camera under Cameras")
        if len(self.devices) >= MOST:
            raise KitError(f"Up to {MOST} of these")
        entry = {"id": uuid.uuid4().hex[:8], "plugin": plugin.id, "device": plugin.device, "name": name, "options": filled_in(plugin, options),
                 "kept": None, "beside": plugin.device in ("slider", "gimbal"), "camera": "", "speed": moves.SPEED}
        device = Device(self, entry)
        self.devices.append(device)
        try:
            await self.save()
        except KitError:
            self.devices.remove(device)
            raise
        device.start()
        self.changed(device)
        return device

    async def change(self, device_id: str, name: Any = None, options: Any = None, beside: Any = None, camera: Any = None,
                     speed: Any = None) -> None:
        """camera: the id of the one that is on it, or "" for none. speed: % of the fastest it can go."""
        device = self.get(device_id)
        entry = device.entry
        new = name_of(name) if name is not None else entry["name"]
        filled = filled_in(self.plugin(entry["plugin"]), options, entry["options"]) if options is not None else entry["options"]
        again = filled != entry["options"]
        quick = moves.between(speed, moves.SPEEDS, "The speed") if speed is not None else entry.get("speed")
        if camera is not None and (not isinstance(camera, str) or len(camera) > 100):
            raise KitError("There is no such camera")
        if again and filled.get("address") != entry["options"].get("address"):
            entry["kept"] = None       # what it kept was about another device
            entry.pop("spots", None)
        entry.update(name=new, options=filled, beside=beside if isinstance(beside, bool) else entry["beside"], speed=quick,
                     camera=camera if camera is not None else entry.get("camera", ""))
        await self.save()
        if again:
            await device.stop()
            device.start()
        self.changed(device)

    async def when_live(self, how: Any) -> None:
        """What happens when a person moves a camera that is live: moves.LIVE."""
        self.moves.set_live(how)
        await self.save()
        self.changed()

    async def remove(self, device_id: str) -> None:
        device = self.get(device_id)
        await self.moves.forget(device_id)
        await device.stop()
        self.devices.remove(device)
        await self.save()
        self.changed(device)

    async def set(self, device_id: str, key: Any, value: Any) -> None:
        device = self.get(device_id)
        if not device.worker or not device.ready:
            raise KitError(device.problem or "Not connected yet")
        await device.worker.set(key, value)

    async def halt(self, device_id: str | None = None) -> None:
        """Stop: this one, or everything that can move, all at once."""
        waiting = [m for m in self.moves.moves if m["id"] in self.moves.playing and device_id in m["devices"]]      # one that was lost, in a move that would go on
        if device_id and not self.get(device_id).ready and not waiting:
            raise KitError(self.get(device_id).problem or "Not connected yet")
        if not device_id:
            self.on_halt()
        ids = {device_id} if device_id else {d.entry["id"] for d in self.devices if d.ready and d.worker and "stop" in d.worker.can}
        for m in self.moves.moves:      # and whatever moves together with it
            if m["id"] in self.moves.playing and (not device_id or ids & set(m["devices"])):
                self.moves.playing.pop(m["id"]).cancel()
                ids |= set(m["devices"])
        self.changed()
        await self.moves.stop(ids)

    async def close(self) -> None:
        await self.moves.close()
        watch, self._watch = self._watch, None
        if watch:
            watch.cancel()
        if self._send:
            self._send.cancel()
        await asyncio.gather(*(d.stop() for d in self.devices))
        if self._save:
            self._save.cancel()
            self._save = None
            try:
                await self.save()
            except KitError:
                pass
