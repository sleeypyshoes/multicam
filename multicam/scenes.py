"""Scenes: the lights, where sliders and gimbals are, and the live camera, saved under one name and brought back with one press.

The order of a change is what keeps it out of the video. The lights fade while every camera that isn't live moves. The scene's camera
goes live once it is still. The one that was live moves last. Only when the same camera is live before and after, and has to move, is
there something to choose: that is the setting for moving a camera that is live (kit/moves.py).

Beside the config: scenes.json, and a folder with a picture from each camera (to line things up on the day) and one of the room.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import suite
from .gone import CHANGED, DELETED, SCENE, free_name
from .kit import Kit, KitError, LiveThere
from .kit.moves import HAND, LATE, SETTLE, STEP, eased
from .air import read_states
from .kit.worker import number
from .lights import LightError, Lights, checked, read_animation, text

if TYPE_CHECKING:
    from .manager import CameraManager

log = logging.getLogger(__name__)

MOST, MOST_PARTS = 200, 200
FADES = (0.0, 30.0)         # seconds the lights may take
CLOSE = 0.004               # in its place, of the whole way it can go: finer than for a move, as the picture is compared with the saved one
STILL = 0.4                 # seconds without moving before its camera goes live
FRESH = 2.5                 # seconds since a camera's last picture, for it to be kept with a scene
MOST_PHOTO = 6_000_000      # bytes
ROOM = "room"
ID = re.compile(r"[\w.-]{1,100}")
JPEG = b"\xff\xd8\xff"

Places = dict[str, dict[str, float]]


class SceneThere(LightError):
    """Saving would replace a scene."""


class _Taken(Exception):
    """Somebody stopped it or moved it by hand."""


def read_scene(e: dict[str, Any]) -> dict[str, Any]:
    """A scene from the file. KeyError, TypeError, AttributeError or LightError for one that isn't right."""
    lights, places = e["lights"], e["places"]
    return {"id": str(e["id"]), "name": text(e["name"], "A name"), "project": text(e["project"], "A project", empty=True, most=80),
            "lights": None if lights is None else {str(k): checked({}, v, "colour") for k, v in lights.items()},
            "animation": read_animation(e.get("animation")) if lights else None,
            "places": None if places is None else {str(d): {str(k): float(v) for k, v in at.items() if number(v)} for d, at in places.items()},
            "live": str(e["live"] or ""), "seconds": fade(e["seconds"]), "plays": str(e.get("plays") or ""),
            "pictures": [str(c) for c in e.get("pictures") or [] if ID.fullmatch(str(c))], "room": e.get("room") is True, "saved": int(e["saved"]),
            **({"air": air} if (air := read_states(e.get("air"))) else {})}


def fade(value: Any) -> float:
    if not number(value):
        raise LightError("How long it takes needs a number of seconds")
    return float(min(FADES[1], max(FADES[0], value)))


def read_order(data: Any) -> dict[str, Any] | None:
    """A project's running order, as Studio sends it. None: there is none."""
    if not data:
        return None
    try:
        parts = [{"id": text(p["id"], "A part", most=40), "name": text(p["name"], "A part", most=80), "scene": str(p.get("scene") or ""),
                  "scene_name": text(p.get("scene_name") or "", "A name", empty=True), "look": str(p.get("look") or ""),
                  "look_name": text(p.get("look_name") or "", "A name", empty=True)} for p in data["parts"][:MOST_PARTS]]
        out = {"project": text(data["project"], "A project", most=40), "name": text(data["name"], "A project", most=80), "parts": parts,
               "part": str(data.get("part") or "")}
    except (KeyError, TypeError, AttributeError) as exc:
        raise LightError("That running order can't be read") from exc
    if out["part"] not in {p["id"] for p in parts}:
        out["part"] = ""
    return out


class Scenes:
    """``folder``: where the files are kept. None: a demo, with nothing saved."""

    def __init__(self, folder: Path | None, emit: Callable[[dict[str, Any]], None], manager: "CameraManager", lights: Lights, kit: Kit) -> None:
        self.file = folder / "scenes.json" if folder else None
        self._demo = None if folder else tempfile.TemporaryDirectory(prefix="multicam-scenes-", ignore_cleanup_errors=True)
        self.pictures = folder / "scenes" if folder else Path(self._demo.name)      # type: ignore[union-attr]
        self.scenes: list[dict[str, Any]] = []
        self.order: dict[str, Any] | None = None
        self.now = ""                                   # the scene that was gone to last, until something is stopped
        self.going: dict[str, str] | None = None        # {id, phase: "first" | "last"}
        self.notes: list[str] = []                      # what didn't go as it should, for the last change
        self.stopped = False
        self.undo = ""                                  # what restore() needs to undo the last save, or "" when it was a new scene
        self._played = ""                               # the move that a scene started
        self._emit, self._m, self._lights, self._kit = emit, manager, lights, kit
        self._task: asyncio.Task | None = None
        self._under_way: set[str] = set()      # what a change is moving right now
        self._saving = asyncio.Lock()
        kit.on_halt = self._halted
        self._load()

    # ----- the file -------------------------------------------------------------
    def _load(self) -> None:
        if not self.file:
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            entries = data["scenes"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            kept = self.file.with_name(f"scenes.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
            try:
                self.file.replace(kept)
            except OSError:
                kept = self.file
            log.error("the scenes in %s can't be read (%s): kept as %s", self.file, exc, kept)
            return
        for e in entries:
            try:
                self.scenes.append(read_scene(e))
            except (LightError, KeyError, TypeError, ValueError, AttributeError) as exc:
                log.error("left out a scene that can't be read (%r)", exc)
        try:
            self.order = read_order(data.get("order"))
        except LightError as exc:
            log.error("left out the running order: %s", exc)

    def read_again(self) -> None:
        """The file was changed (carry.py)."""
        self.scenes, self.order, self.now, self.notes = [], None, "", []
        self._load()

    async def save(self) -> None:
        if not self.file:
            return
        from .vendor.meshlight.state_file import atomic_write

        async with self._saving:
            data = json.dumps({"scenes": self.scenes, "order": self.order}, indent=2)
            try:
                await asyncio.to_thread(atomic_write, self.file, data)
            except OSError as exc:
                log.error("couldn't save the scenes: %s", exc)
                raise LightError("Couldn't save the scenes on this computer. Is its disk full?") from exc

    # ----- what screens see -----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {"scenes": self.scenes, "order": self.order, "now": self.now, "going": self.going, "notes": self.notes, "stopped": self.stopped}

    def changed(self) -> None:
        self._emit({"type": "scenes", **self.to_dict()})

    def get(self, scene_id: Any) -> dict[str, Any]:
        for s in self.scenes:
            if s["id"] == scene_id:
                return s
        raise LightError("That scene isn't here any more")

    # ----- saving one -----------------------------------------------------------
    def _here(self) -> Places:
        """Where everything that moves is now."""
        leave = self._kit.moves.left_alone(d.entry["id"] for d in self._kit.devices)
        return {d.entry["id"]: {k: round(v, 2) for k, v in d.worker.at.items() if k not in leave[d.entry["id"]]} for d in self._kit.devices
                if d.ready and d.worker and "move" in d.worker.can and d.worker.at}

    async def keep(self, data: dict[str, Any]) -> dict[str, Any]:
        """How everything is now. {name, project?, lights, kit, live: whether each is part of it, seconds, id?: the scene it replaces, replace?,
        air?: the ids of the blinds, fans and air conditioners in it. Without: those it had}"""
        name, project = text(data.get("name"), "The name"), text(data.get("project") or "", "The project", empty=True, most=80)
        seconds = fade(data.get("seconds", 2))
        old = self.get(data["id"]) if data.get("id") else None
        same = next((s for s in self.scenes if s is not old and (s["name"].casefold(), s["project"].casefold()) == (name.casefold(), project.casefold())), None)
        if same and (old or data.get("replace") is not True):
            raise SceneThere(f"There is a scene called {same['name']} already")
        old = old or same
        switcher = self._m.switcher
        live = switcher.live()
        lights = {x["id"]: copy.deepcopy(x["state"]) for x in self._lights.lights} if data.get("lights") is True else None
        places = self._here() if data.get("kit") is True else None
        if places is not None and old and old["places"]:      # one that isn't answering now keeps the place it had
            places = {**{d: at for d, at in old["places"].items() if any(x.entry["id"] == d for x in self._kit.devices)}, **places}
        scene = {"id": old["id"] if old else uuid.uuid4().hex[:8], "name": name, "project": project, "lights": lights or None, "places": places or None,
                 "animation": copy.deepcopy(self._lights.show.now) if lights else None,
                 "live": live.id if data.get("live") is True and switcher.on and live else "", "seconds": seconds,
                 "plays": old["plays"] if old else "", "pictures": [], "room": old["room"] if old else False, "saved": int(time.time() * 1000)}
        here = {x["id"] for x in self._lights.air.all}
        air = self._lights.air.now(data["air"] if "air" in data else [i for i in (old or {}).get("air", {}) if i in here])
        if air:
            scene["air"] = air
        if not scene["lights"] and not scene["places"] and not scene["live"] and not air:
            raise LightError("There is nothing in it. Add a light, a slider or a gimbal, or turn on live switching")
        if not old and len(self.scenes) >= MOST:
            raise LightError(f"Up to {MOST} scenes")
        shots = {}
        for cam in self._m.cameras:
            age = cam.frames.age()
            if cam.enabled and cam.state.connected and cam.frames.latest and age is not None and age <= FRESH and ID.fullmatch(cam.id):
                shots[cam.id] = bytes(cam.frames.latest)

        undo = await self._keep(old, CHANGED) if old else ""

        def write() -> None:
            if old:
                self._set_apart(old, undo, old["pictures"])
            self.pictures.mkdir(parents=True, exist_ok=True)
            for cam_id, jpeg in shots.items():
                self._picture(scene["id"], cam_id).write_bytes(jpeg)
        try:
            await asyncio.to_thread(write)
            scene["pictures"] = list(shots)
        except OSError as exc:      # the scene works without them
            log.error("couldn't keep the pictures of a scene: %s", exc)
        if old in self.scenes:
            self.scenes[self.scenes.index(old)] = scene
        else:
            self.scenes.append(scene)
        if not self.going:
            self.now, self.notes, self.stopped = scene["id"], [], False
        await self.save()
        self.changed()
        self.undo = undo
        return scene

    async def change(self, scene_id: str, data: dict[str, Any]) -> None:
        """{name?, project?, seconds?, plays?: the move it starts once everything is in its place, or ""}"""
        s = self.get(scene_id)
        name = text(data["name"], "The name") if "name" in data else s["name"]
        project = text(data["project"] or "", "The project", empty=True, most=80) if "project" in data else s["project"]
        if any(x is not s and (x["name"].casefold(), x["project"].casefold()) == (name.casefold(), project.casefold()) for x in self.scenes):
            raise SceneThere(f"There is a scene called {name} already")
        plays = data.get("plays", s["plays"])
        if plays and not any(m["id"] == plays for m in self._kit.moves.moves):
            raise LightError("That move isn't here any more")
        s.update(name=name, project=project, seconds=fade(data["seconds"]) if "seconds" in data else s["seconds"], plays=plays or "")
        await self.save()
        self.changed()

    async def remove(self, scene_id: str) -> str:
        """Returns what restore() needs to put it back."""
        s = self.get(scene_id)
        if self.going and self.going["id"] == scene_id:
            raise LightError("It's still going there. Stop it first")
        undo = await self._keep(s, DELETED)
        self.scenes = [x for x in self.scenes if x is not s]
        self.now = "" if self.now == scene_id else self.now
        await self.save()
        self.changed()
        await asyncio.to_thread(self._set_apart, s, undo, [*s["pictures"], ROOM])
        return undo

    # ----- what was deleted, or saved over (gone.py) -----------------------------
    async def _keep(self, scene: dict[str, Any], how: str) -> str:
        undo, over = await self._lights.gone.keep(SCENE, how, scene)
        for old in over:
            await asyncio.to_thread(shutil.rmtree, self._apart(old), True)
        return undo

    def _apart(self, gone_id: str) -> Path:
        return self.pictures / f"removed-{gone_id}"

    def _set_apart(self, scene: dict[str, Any], gone_id: str, pictures: list[str]) -> None:
        """Its pictures wait with it. Without them it can be put back all the same."""
        for what in pictures:
            path = self._picture(scene["id"], what)
            try:
                if path.is_file():
                    self._apart(gone_id).mkdir(parents=True, exist_ok=True)
                    path.replace(self._apart(gone_id) / f"{what}.jpg")
            except OSError as exc:
                log.error("couldn't keep a picture of a scene: %s", exc)

    async def restore(self, gone_id: str) -> dict[str, Any]:
        """A scene that was deleted is back, with its id, so a running order that has it finds it. One that was saved over is as it was before."""
        entry = self._lights.gone.get(gone_id)
        try:
            scene = read_scene(entry["thing"])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise LightError("That scene can't be read") from exc
        now = next((x for x in self.scenes if x["id"] == scene["id"]), None)
        if self.going and self.going["id"] == scene["id"]:
            raise LightError("It's still going there. Stop it first")
        if now:
            scene.update(name=now["name"], project=now["project"], room=now["room"])       # these weren't what was saved over
        elif len(self.scenes) >= MOST:
            raise LightError(f"Up to {MOST} scenes")
        else:
            scene["name"] = free_name(scene["name"], scene["project"], self.scenes)

        def pictures() -> list[str]:
            for what in now["pictures"] if now else []:
                self._picture(scene["id"], what).unlink(missing_ok=True)
            back = []
            for path in self._apart(gone_id).glob("*.jpg"):
                path.replace(self._picture(scene["id"], path.stem))
                back.append(path.stem)
            shutil.rmtree(self._apart(gone_id), ignore_errors=True)
            return back
        try:
            back = await asyncio.to_thread(pictures)
        except OSError as exc:
            log.error("couldn't put back the pictures of a scene: %s", exc)
            back = []
        scene.update(pictures=[c for c in scene["pictures"] if c in back], room=now["room"] if now else ROOM in back, saved=int(time.time() * 1000))
        if now in self.scenes:
            self.scenes[self.scenes.index(now)] = scene
        else:
            self.scenes.append(scene)
        await self.save()
        await self._lights.gone.forget(gone_id)
        self.changed()
        return scene

    async def forget(self, gone_id: str) -> None:
        """For good."""
        await self._lights.gone.forget(gone_id)
        await asyncio.to_thread(shutil.rmtree, self._apart(gone_id), True)

    def _picture(self, scene_id: str, what: str) -> Path:
        return self.pictures / f"{scene_id}-{what}.jpg"

    def picture(self, scene_id: str, what: str) -> Path | None:
        """The file with a camera's picture, or with the one of the room."""
        s = self.get(scene_id)
        return self._picture(scene_id, what) if what in s["pictures"] or (what == ROOM and s["room"]) else None

    async def photo(self, scene_id: str, jpeg: bytes) -> None:
        """A photo of the room, taken with a phone."""
        s = self.get(scene_id)
        if not jpeg.startswith(JPEG) or len(jpeg) > MOST_PHOTO:
            raise LightError("That photo can't be used")

        def write() -> None:
            self.pictures.mkdir(parents=True, exist_ok=True)
            self._picture(scene_id, ROOM).write_bytes(jpeg)
        try:
            await asyncio.to_thread(write)
        except OSError as exc:
            raise LightError("Couldn't save the photo on this computer. Is its disk full?") from exc
        s.update(room=True, saved=int(time.time() * 1000))
        await self.save()
        self.changed()

    async def line_up(self, scene_id: str, device_id: Any, others: Any) -> int:
        """Where this one is now is right for the scene. ``others``: whatever it was out by, it is out by in the other scenes too (the tripod
        was moved, or a gimbal has a new middle). Says how many scenes changed."""
        s, here = self.get(scene_id), self._here().get(str(device_id))
        if not here or not s["places"] or device_id not in s["places"]:
            raise LightError("It isn't answering, or isn't in this scene")
        off = {k: here[k] - v for k, v in s["places"][device_id].items() if k in here}
        changed = 0
        for x in self.scenes if others is True else [s]:
            at = (x["places"] or {}).get(device_id)
            if at:
                at.update({k: round(at[k] + by, 2) for k, by in off.items() if k in at})
                changed += 1
        await self.save()
        self.changed()
        return changed

    # ----- going to one ---------------------------------------------------------
    def _way(self, scene: dict[str, Any], notes: list[str]) -> Places:
        """What has to move, and where to. One that doesn't answer stays, and is named in ``notes``."""
        out: Places = {}
        moves = self._kit.moves
        playing = {d for m in moves.moves if m["id"] in moves.playing for d in m["devices"]}
        leave = moves.left_alone(scene["places"] or {})
        for d, at in (scene["places"] or {}).items():
            at = {k: v for k, v in at.items() if k not in leave.get(d, ())}
            device = next((x for x in self._kit.devices if x.entry["id"] == d), None)
            if device is None:
                continue
            try:
                to = moves._within(moves._movers([d])[d], at)
            except KitError:
                notes.append(f"{device.entry['name']} isn’t answering, so it stayed where it was")
                continue
            assert device.worker
            if d in self._under_way or d in playing or any(abs(to[a["key"]] - device.worker.at[a["key"]]) > CLOSE * (a["max"] - a["min"])
                                                 for a in device.worker.axes if a["key"] in to):
                out[d] = to
        return out

    def _camera_on(self, device_id: str) -> str:
        return self._kit.get(device_id).camera

    async def go(self, scene_id: Any, filming: bool = False) -> None:
        """Sets off, and answers at once. ``filming``: for a part, so its blinds go back when filming is over. LiveThere: the live camera has to move and stay live, and the person is asked first."""
        scene, s, moves = self.get(scene_id), self._m.switcher, self._kit.moves
        notes: list[str] = []
        to = self._way(scene, notes)
        target = next((c for c in self._m.cameras if c.id == scene["live"]), None)
        was = s.live() if s.on else None
        if scene["live"] and (target is None or not target.enabled or not target.state.connected):
            notes.append(f"{target.name if target else 'Its live camera'} isn’t answering, so it didn’t go live")
            target = None
            if was:      # it stays live, and nobody chose that: it doesn't move
                staying = {d for d in to if self._camera_on(d) == was.id}
                if staying:
                    notes.append(f"{was.name} is live, so it stayed where it was")
                to = {d: at for d, at in to.items() if d not in staying}
        if was and (target is None or target is was) and any(self._camera_on(d) == was.id for d in to):
            try:
                if moves.live == "move":
                    moves.answer(was.id, None)
                if moves.live != "never" and not await moves._may(to):
                    return
            except LiveThere:
                raise
            except KitError:      # there is no other camera to show meanwhile
                pass
            now = s.live()
            if now is not was:      # another one is shown meanwhile
                was = now
            elif not moves._agreed_to({was.id}):
                notes.append(f"{was.name} is live, so it stayed where it was")
                to = {d: at for d, at in to.items() if self._camera_on(d) != was.id}
        self._end()
        if s.pending:
            s.cut(source="scene")      # asking again while it counts down stops it
        if self._played in moves.playing:      # the last scene's move ends with it
            await moves.end(self._played)
        self._played = ""
        for d in to:
            await moves._leave(d)
            moves._let_go(d)
        last = {d for d in to if was and target and target is not was and self._camera_on(d) == was.id}
        self.going, self.notes, self.stopped = {"id": scene["id"], "phase": "first"}, notes, False
        orders = {d: self._kit.get(d).order for d in to}
        self._task = asyncio.create_task(self._go(scene, to, last, was, target, orders, filming), name=f"scene-{scene['id']}")
        self.changed()

    async def _go(self, scene: dict[str, Any], to: Places, last: set[str], was: Any, target: Any, orders: dict[str, int], filming: bool) -> None:
        s = self._m.switcher
        was_air, said = self._lights.air.use(scene.get("air"), filming)
        self.notes += said
        try:
            async with asyncio.TaskGroup() as together:
                together.create_task(self._lights.fade(scene["lights"] or {}, scene["seconds"], scene.get("animation"), was_air))
                moved = together.create_task(self._move({d: at for d, at in to.items() if d not in last}, scene["seconds"], orders))
            astray = moved.result()
            if target:
                if not s.on:
                    s.configure(on=True)
                    was = s.live()
                live = s.live()
                if live is target:
                    pass
                elif live is not was:
                    self.notes.append(f"{live.name} was made live by hand, so it stayed live")
                elif any(self._camera_on(d) == target.id for d in astray):
                    self.notes.append(f"{target.name} isn’t in its place, so it didn’t go live")
                elif not target.enabled or not target.state.connected:
                    self.notes.append(f"{target.name} isn’t answering, so it didn’t go live")
                else:
                    if s.pending:
                        s.cut(source="scene")      # asking again while it counts down stops it
                    s.cut(target.id, countdown=False, source="scene")
            if last:
                live = s.live() if s.on else None
                stay = {d for d in last if live and self._camera_on(d) == live.id}
                if stay:
                    self.notes.append(f"{live.name} is live, so it stayed where it was")
                if last - stay:
                    self.going = {"id": scene["id"], "phase": "last"}
                    self.changed()
                    await asyncio.sleep(SETTLE)
                    astray |= await self._move({d: to[d] for d in last - stay}, 0, orders)
            if scene["plays"]:
                await self._play(scene["plays"], scene["places"] or {}, astray)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - whatever went wrong, screens don't say it is still going
            log.exception("going to the scene %s", scene["id"])
            self.notes.append("Something went wrong on the way there")
        self.now, self.going, self._task = scene["id"], None, None
        self.changed()

    async def _play(self, move_id: str, places: Places, astray: set[str]) -> None:
        """The move that belongs to it. Whoever chose the scene wants it seen, also while its camera is live."""
        moves, s = self._kit.moves, self._m.switcher
        move = next((m for m in moves.moves if m["id"] == move_id), None)
        if move is None:
            self.notes.append("Its move isn’t here any more")
            return
        if astray & set(move["devices"]):
            self.notes.append(f"{move['name']} didn’t start, as not everything is in its place")
            return
        live = s.live() if s.on else None
        if live and moves.live != "never":
            moves.answer(live.id, None)
        for d in set(move["devices"]) & set(places):      # it stands still, so setting off is no turn, whichever way it came
            self._kit.get(d).heading.clear()
        try:
            await moves.play(move_id)
            self._played = move_id
        except KitError as exc:
            self.notes.append(f"{move['name']}: {exc}")

    async def _move(self, to: Places, seconds: float, orders: dict[str, int]) -> set[str]:
        """All of these, each there at the same time. The ones that didn't get there, which are named in the notes too."""
        moves, astray = self._kit.moves, set()
        ready = {}
        for d, at in to.items():
            try:
                ready[d] = eased(moves._seconds(moves._movers([d])[d], at), HAND, HAND)
            except KitError as exc:
                astray.add(d)
                self.notes.append(str(exc))
        seconds = max([seconds, *ready.values()])

        async def one(d: str) -> None:
            device = self._kit.get(d)
            try:
                if device.order != orders[d]:
                    raise _Taken
                self._under_way.add(d)
                await moves._send({d: to[d]}, seconds, ease={"in": HAND, "out": HAND})
                mine = device.order
                there = asyncio.create_task(self._still(d, to[d], seconds))
                try:
                    while not there.done():
                        if device.order != mine:
                            raise _Taken
                        await asyncio.wait({there}, timeout=STEP)
                    await there
                finally:
                    there.cancel()
                self._under_way.discard(d)
            except _Taken:
                self._under_way.discard(d)
                astray.add(d)
                self.notes.append(f"{device.entry['name']} was stopped or moved by hand")
            except KitError as exc:
                self._under_way.discard(d)
                astray.add(d)
                said = str(exc)
                name = device.entry["name"]
                self.notes.append(said if said.startswith(name) else f"{name} didn’t get to its place")
        await asyncio.gather(*(one(d) for d in ready))
        return astray

    async def _still(self, device_id: str, to: dict[str, float], seconds: float) -> None:
        """Until it is there and has come to rest. A real one goes on a little after it is near."""
        await self._kit.moves._arrive({device_id: to}, seconds, 0, None)
        worker = self._kit.get(device_id).worker
        assert worker
        ways = {a["key"]: CLOSE * (a["max"] - a["min"]) for a in worker.axes if a["key"] in to}
        end, rest, was = time.monotonic() + LATE, time.monotonic(), dict(worker.at)
        while (now := time.monotonic()) < end:
            if any(abs(worker.at[k] - was[k]) > way / 4 for k, way in ways.items()):
                rest, was = now, dict(worker.at)
            if now - rest >= STILL and all(abs(worker.at[k] - to[k]) <= way for k, way in ways.items()):
                return
            await asyncio.sleep(STEP)

    def _end(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
        self.going = None

    def _halted(self) -> None:
        """Everything that moves is being stopped: nothing of a change goes on after it."""
        if self.going:
            self._end()
            self._under_way.clear()
            self.now, self.stopped = "", True
            self.changed()

    async def stop(self) -> None:
        """At once. The lights and everything that moved stay as they are now."""
        self._halted()
        await self._kit.halt()

    async def close(self) -> None:
        task = self._task
        self._end()
        if task:
            await asyncio.gather(task, return_exceptions=True)
        if self._demo:
            await asyncio.to_thread(shutil.rmtree, self.pictures, True)

    # ----- a running order, from Studio -------------------------------------------
    async def set_order(self, data: Any) -> None:
        self.order = read_order(data)
        if not self.order or not self.order["part"]:      # filming is over
            self._lights.air.filming(False)
        await self.save()
        self.changed()

    async def part(self, part_id: Any, tell: bool = True) -> dict[str, Any]:
        """The part that is filmed now: its scene or its look, if it has one. ``tell``: Studio too, so that recordings go into that part.
        Says whether Studio heard it. When it was Studio that asked, nobody is there to be asked about a live camera: ``asks`` names it."""
        part = next((p for p in self.order["parts"] if p["id"] == part_id), None) if self.order else None
        if not self.order or not part:
            raise LightError("That part isn't in the running order any more")
        out: dict[str, Any] = {}
        if part["scene"]:
            if not any(s["id"] == part["scene"] for s in self.scenes):
                raise LightError(f"The scene {part['scene_name'] or 'for this part'} isn't on this computer")
            try:
                await self.go(part["scene"], filming=True)
            except LiveThere as exc:
                if tell:
                    raise
                out["asks"] = exc.camera.name
        elif part["look"]:
            if not any(x["id"] == part["look"] for x in self._lights.looks):
                raise LightError(f"The look {part['look_name'] or 'for this part'} isn't on this computer")
            if notes := self._lights.use_look(part["look"], filming=True):
                out["notes"] = notes
        self.order["part"] = part["id"]
        self._lights.air.filming(True)
        self.changed()
        await self.save()
        return {**out, "told": await suite.film(self.order["project"], part["id"])} if tell else out
