"""One set-up on more than one computer: the cameras, lights, kit and scenes that were set up on one are carried to another.

One computer uses them at a time, because most cameras, lights and gimbals only listen to one. GORILLAGEAR Studio, which links the
computers, says which in cameras-used.json in the shared folder, and brings the set-up over (docs/carry.md). While another one uses
them, this one keeps its list and lets go of everything on it, except cameras that only it can reach: on its own USB cable, or built in.

What is brought over has the passwords of cameras and the keys of the lights in it, so it is only ever given to this computer itself.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from . import suite
from .homeassistant import HomeError
from .kit import KitError
from .kit.camera import PREFIX
from .lights import HOME, KIT, MOST_LIGHTS, STRIP

if TYPE_CHECKING:
    from .cameras import Camera
    from .manager import CameraManager

log = logging.getLogger(__name__)

VERSION = 1
STATE = "cameras-used.json"
LOOK = 2.0                      # seconds between two looks at that file
OWN_CABLE = ("gphoto2_usb", "device", "webcam", "borrowed")
STAYS = ("bridge", "settings_file", "preview")      # options that are about this computer: its files, and how much picture it can take
SAME_FOR_ALL = ("hold_rec", "layout", "switcher", "room")   # of config.json
MAC = re.compile(r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}")
APPLE = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")      # what a Mac, iPhone or iPad calls a Bluetooth device, each its own way
FILE = re.compile(r"(scenes|moves)/[\w.-]{1,210}\.jpg|luts/[\w .()+-]{1,60}\.cube")
MOST_FILE = 17_000_000          # it is sent as text, which is a third longer: see MAX_UPLOAD in server.py

Things = dict[str, dict[str, Any]]


class CarryError(Exception):
    pass


def on_own_cable(driver: str, options: dict[str, Any]) -> bool:
    """A camera that only the computer it is plugged into can use."""
    return driver in OWN_CABLE or (driver == "sony_crsdk" and bool(options.get("usb")))


def heard_here(address: str) -> bool:
    """Whether a Bluetooth address means anything on this computer. Anything else (a network address) does everywhere."""
    apple = sys.platform in ("darwin", "ios")
    return not (MAC if apple else APPLE).fullmatch(address)


def same_thing(kind: str, e: dict[str, Any]) -> tuple | None:
    """What tells that two computers were each told about the same camera or device. None: nothing does."""
    options = e.get("options") or {}
    keys = {"sony_crsdk": ("mac",) if options.get("mac") else ("ip",), "sony_remote_api": ("endpoint",), "relay": ("host", "port", "camera_id")}.get(kind, ("address",))
    said = tuple(str(options.get(k) or "").strip().lower() for k in keys)
    return (kind, *said) if said[0] else None


def joined(mine: Things, theirs: Things, agreed: set[str], kind: str, mine_first: bool) -> Things:
    """Both lists as one. Where both have something, the first says how it is. What only the other has stays too, unless both had it
    before: then it was removed since."""
    first, second = (mine, theirs) if mine_first else (theirs, mine)
    return {**first, **{k: v for k, v in second.items() if k not in first and f"{kind}/{k}" not in agreed}}


def by_id(entries: Iterable[dict[str, Any]]) -> Things:
    return {str(e["id"]): e for e in entries}


def renamed(data: Any, names: dict[str, str]) -> Any:
    """``data`` with these ids changed, wherever they are."""
    if isinstance(data, dict):
        return {names.get(k, k): renamed(v, names) for k, v in data.items()}
    if isinstance(data, list):
        return [renamed(v, names) for v in data]
    return names.get(data, data) if isinstance(data, str) else data


def join_keys(mine: dict[str, Any], theirs: dict[str, Any], wanted: set[str], mine_first: bool) -> tuple[dict[str, Any], set[str]]:
    """The keys of the lights as this computer is to have them, and the lights that it then can't reach.

    A light forgets nothing about who spoke to it: from each address it only takes messages with a higher number than the last. So every
    computer has an address and a count of its own in the same network of lights, and two of them can't be mixed up."""
    from .vendor.meshlight import store

    if not theirs.get("netKey") or not theirs["nodes"]:
        return mine, wanted & {n["uuid"] for n in theirs["nodes"]}
    if mine.get("netKey") != theirs["netKey"]:
        if mine["nodes"]:
            return mine, wanted & {n["uuid"] for n in theirs["nodes"]}
        taken = {*theirs["machines"], *(n["unicastAddress"] for n in theirs["nodes"])}
        out = {**store.create_empty_mesh_state(), "netKey": theirs["netKey"], "appKey": theirs["appKey"],
               "provisionerAddress": next(a for a in iter(lambda: 0x7000 + int.from_bytes(os.urandom(2), "big") % 0x0F00, None) if a not in taken)}
    else:
        out = dict(mine)
    lists = (mine["nodes"], theirs["nodes"]) if mine_first else (theirs["nodes"], mine["nodes"])
    nodes: list[dict[str, Any]] = []
    lost: set[str] = set()
    for n in (*lists[0], *lists[1]):
        if n["uuid"] not in wanted or any(n["uuid"] == x["uuid"] for x in nodes):
            continue
        span = range(n["unicastAddress"], n["unicastAddress"] + n["elementCount"])
        # Each computer added a light without knowing of the other's, and gave it the same address
        if any(set(span) & set(range(x["unicastAddress"], x["unicastAddress"] + x["elementCount"])) for x in nodes):
            lost.add(n["uuid"])
        else:
            nodes.append(n)
    out.update(nodes=nodes, ivIndex=max(out["ivIndex"], theirs["ivIndex"]), pendingProvisioning=None, pendingNodeReset=None,
               nextUnicastAddress=max(out["nextUnicastAddress"], theirs["nextUnicastAddress"]),
               machines=sorted({*mine.get("machines", []), *theirs["machines"], out["provisionerAddress"]}))
    return store.parse_mesh_state(json.dumps(out)), lost


class Carry:
    def __init__(self, manager: "CameraManager", folder: Path) -> None:
        self.m, self.folder = manager, folder
        self.elsewhere = ""             # the name of the computer that uses the cameras and lights now, or "": this one
        self._file = None if os.environ.get("MULTICAM_INSTANCE") and not os.environ.get("GORILLAGEAR_STUDIO_DIR") else suite.shared_folder() / STATE
        self._given: tuple[str, set[str]] = ("", set())      # what was last given to another computer, and what it was called
        self._changing = asyncio.Lock()
        self._watch: asyncio.Task | None = None

    # ----- who uses them ------------------------------------------------------------
    def _said(self) -> tuple[str, str]:
        """Who uses them ("": this computer), and which set-up Studio says has arrived on the other."""
        said = suite._read(self._file) if self._file else {}
        return (str(said.get("name") or "")[:80] or "Another computer") if said.get("here") is False else "", str(said.get("given") or "")

    def begin(self) -> None:
        """Before anything is started."""
        self._mark(self._said()[0])
        self._watch = asyncio.create_task(self._look(), name="cameras-used")

    async def close(self) -> None:
        if self._watch:
            self._watch.cancel()
            await asyncio.gather(self._watch, return_exceptions=True)

    async def _look(self) -> None:
        while True:
            await asyncio.sleep(LOOK)
            try:
                await self.settle()
            except Exception:  # noqa: BLE001
                log.exception("who uses the cameras")

    async def settle(self) -> bool:
        """Lets go, or takes up again, as the file says. Never in the middle of a recording. Whether it is as the file says."""
        async with self._changing:
            name, given = await asyncio.to_thread(self._said)
            if given and given == self._given[0]:       # only once it got there: what didn't is not taken for removed later
                self._agree(self._given[1])
                self._given = ("", set())
            if name == self.elsewhere:
                return True
            if self.m.busy():
                return False
            if name and self.elsewhere:
                self.elsewhere = name
            elif name:
                await self._let_go()
                self._mark(name)
                log.info("%s uses the cameras and lights now", name)
            else:
                self._mark("")
                self._take_up()
                log.info("the cameras and lights are used here again")
            self.m._broadcast_list()
            return True

    def moving(self, cam: "Camera") -> bool:
        return not on_own_cable(cam.driver, cam.options)

    def _mark(self, name: str) -> None:
        self.elsewhere = name
        self.m.kit.elsewhere = bool(name)
        for cam in self.m.cameras:
            cam.elsewhere = bool(name) and self.moving(cam)

    async def _let_go(self) -> None:
        m = self.m
        try:
            await m.scenes.stop()
        except KitError as exc:
            log.warning("stopping what moves, to let go of it: %s", exc)
        await m.lights.let_go()
        await asyncio.gather(*(d.stop() for d in m.kit.devices))
        for cam in [c for c in m.cameras if self.moving(c)]:
            async with cam.restarting:
                await cam.stop()
                cam.frames.clear()
                cam.state.error = cam.state.note = None

    def _take_up(self) -> None:
        if self.m.lights.home:
            self.m.lights.home.watch()
        self.m.lights.watch()
        for d in self.m.kit.devices:
            d.start()
        for cam in self.m.cameras:
            cam.start()

    async def here(self, force: bool = False) -> dict[str, Any]:
        """"Use them here", pressed in Multicam. Studio does it, as it knows the other computer. Without Studio, only this one is told."""
        said = await suite.use_here(force)
        if said is None:
            if not self._file:
                raise CarryError("This copy of Multicam doesn't share its cameras")
            if not force:
                return {"ok": True, "ask": "Studio isn't open here, so the other computer can't be told. If it still uses them, close Multicam there first."}

            def claim() -> None:
                with suite.locked(self._file):
                    old = suite._read(self._file)
                    turn = old.get("turn")
                    suite._write(self._file, {**old, "version": VERSION, "turn": (turn if isinstance(turn, int) else 0) + 1, "here": True, "late": True, "asks": False})
            try:
                await asyncio.to_thread(claim)
            except OSError as exc:
                raise CarryError("That couldn't be saved on this computer. Is its disk full?") from exc
            said = {"ok": True}
        await self.settle()
        return said

    # ----- the set-up ---------------------------------------------------------------
    def _agree(self, things: set[str]) -> None:
        self.m.config["carried"] = sorted(things)
        self.m.save()

    def _keys(self) -> dict[str, Any]:
        from .vendor.meshlight import state_file, store

        file = self.folder / "lights-mesh.json"
        try:
            return store.parse_mesh_state(state_file.load_persisted_state(file))
        except (RuntimeError, ValueError) as exc:
            log.error("%s can't be used: %s", file, exc)
            raise CarryError("The keys of the lights can't be read on this computer, so nothing was carried over") from exc

    def _own(self) -> dict[str, Any]:
        m = self.m
        return copy.deepcopy({
            "cameras": [m.entry_of(c) for c in m.cameras if self.moving(c)], "config": {k: m.config[k] for k in SAME_FOR_ALL if k in m.config},
            "lights": m.lights.lights, "looks": m.lights.looks, "animations": m.lights.animations, "air": m.lights.air.all, "batteries": m.lights.batteries.all,
            "devices": [d.entry for d in m.kit.devices], "moves": m.kit.moves.moves, "live": m.kit.moves.live, "scenes": m.scenes.scenes})

    async def give(self) -> dict[str, Any]:
        """Everything another computer needs."""
        if self.m.busy():
            raise CarryError("A camera is recording there. Stop it first")
        if self.m.lights.doing == "adding":
            raise CarryError("A light is being added there. Wait a moment, then try again")
        own, keys = self._own(), await asyncio.to_thread(self._keys)
        for e in own["cameras"]:
            for key in STAYS:
                e["options"].pop(key, None)
        self._given = (os.urandom(8).hex(), self._names(own))
        machines = sorted({*keys.get("machines", []), keys["provisionerAddress"]})
        keep = ("netKey", "appKey", "ivIndex", "nextUnicastAddress", "nodes")
        return {"version": VERSION, "given": self._given[0], **own, "keys": {**{k: keys[k] for k in keep}, "machines": machines}}

    @staticmethod
    def _names(own: dict[str, Any]) -> set[str]:
        return {f"{kind}/{e['id']}" for kind in ("cameras", "lights", "looks", "animations", "air", "batteries", "devices", "moves", "scenes") for e in own[kind]}

    async def take(self, theirs: dict[str, Any], mine_first: bool = False) -> dict[str, Any]:
        """Puts another computer's set-up with this one's. ``mine_first``: this one went on by itself meanwhile, so it knows best.
        {notes}: what a person still has to do."""
        if not isinstance(theirs, dict) or theirs.get("version") != VERSION:
            raise CarryError("The other computer's Multicam is a different version. Update both")
        async with self._changing:
            if self.m.busy():
                raise CarryError("A camera is recording here. Stop it first")
            if self.m.lights.doing:
                raise CarryError("Lights are being looked for here. Wait a moment, then try again")
            try:
                files, cameras, config, notes, names = await asyncio.to_thread(self._joined, theirs, mine_first)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                log.warning("another computer's set-up can't be read: %r", exc)
                raise CarryError("The other computer's set-up can't be read. Update Multicam on both") from exc
            was = self.elsewhere
            try:
                await self._let_go()
                await asyncio.to_thread(self._write, files, names)
                await self._put(cameras, config)
            except OSError as exc:
                log.error("carrying a set-up over: %s", exc)
                raise CarryError("The set-up couldn't be saved on this computer. Is its disk full?") from exc
            finally:
                self._mark(was)
                if not was:
                    self._take_up()
                self.m._broadcast_list()
            self._agree(self._names(self._own()))
        return {"ok": True, "notes": notes, "cameras": len(cameras), "lights": len(self.m.lights.lights)}

    def _joined(self, theirs: dict[str, Any], mine_first: bool) -> tuple[dict[str, Any], list, dict, list[str], dict[str, str]]:
        for kind in ("animations", "air"):      # an older Multicam has none
            theirs.setdefault(kind, [])
        m, mine, agreed, notes = self.m, self._own(), set(self.m.config.get("carried") or []), []
        # The same camera, set up on both: from now on it has one id
        names: dict[str, str] = {}
        for kind, what in (("cameras", "driver"), ("devices", "plugin")):
            here = {same: e["id"] for e in mine[kind] if (same := same_thing(e[what], e))}
            ids = {e["id"] for e in mine[kind]}
            for e in theirs[kind]:
                old = here.get(same_thing(e[what], e))
                if old and e["id"] not in ids:
                    names[old] = str(e["id"])
        mine = renamed(mine, {**names, **{KIT + a: KIT + b for a, b in names.items()}})
        for kind, what in (("lights", "address"), ("batteries", "address"), ("air", "entity")):
            here, ids = {e[what]: e["id"] for e in mine[kind]}, {e["id"] for e in mine[kind]}
            twice = {here[e[what]]: str(e["id"]) for e in theirs[kind] if e[what] in here and e["id"] not in ids}
            mine = renamed(mine, twice)

        both = {kind: joined(by_id(mine[kind]), by_id(theirs[kind]), agreed, kind, mine_first)
                for kind in ("cameras", "lights", "looks", "animations", "air", "batteries", "devices", "moves", "scenes")}

        # What is only true on one computer
        for kind in ("cameras", "devices"):
            own = by_id(mine[kind])
            for e in both[kind].values():
                here = own.get(str(e["id"]), {}).get("options", {})
                options = e["options"]
                if kind == "cameras":
                    for key in STAYS:
                        options.pop(key, None)
                        if key in here:
                            options[key] = here[key]
                if not heard_here(str(options.get("address") or "")):
                    options["address"] = here.get("address") or ""
                    if not options["address"]:
                        notes.append(f"Find {e['name']} once on this computer: a Mac, iPhone or iPad knows Bluetooth devices by another address")
        near = {k: b for k, b in both["batteries"].items() if heard_here(b["address"])}
        if len(near) < len(both["batteries"]):
            notes.append("Add the batteries once on this computer, under Lights: a Mac knows them by another address")

        def reached(light: dict[str, Any]) -> bool:
            return not light["address"].startswith((KIT, HOME, STRIP))
        keys, lost = join_keys(self._keys(), theirs["keys"], {x["address"] for x in both["lights"].values() if reached(x)}, mine_first)
        if lost:
            gone = [k for k, x in both["lights"].items() if x["address"] in lost]
            for k in gone:
                notes.append(f"{both['lights'].pop(k)['name']} didn't come along, because this computer has lights of its own. "
                             "Remove those here first, or reset that light and add it again")

        if len(both["lights"]) > MOST_LIGHTS:
            extra = [e["name"] for k, e in both["lights"].items() if k in by_id(mine["lights"]) and k not in by_id(theirs["lights"])]
            raise CarryError(f"There is room for {MOST_LIGHTS} lights, and together there are more. Remove one here first: {', '.join(extra) or 'any of them'}")

        nothing = not any(theirs[k] for k in ("cameras", "lights", "devices"))      # not set up yet, so its settings are nobody's choice
        config = mine["config"] if mine_first or nothing else {k: v for k, v in theirs["config"].items() if k in SAME_FOR_ALL}
        on = m.kit.on
        for p in sorted({e["plugin"] for e in both["devices"].values()} | {e["driver"].removeprefix(PREFIX) for e in both["cameras"].values() if e["driver"].startswith(PREFIX)}):
            if p not in on:
                called = next(e["name"] for e in (*both["devices"].values(), *both["cameras"].values()) if p in (e.get("plugin"), str(e.get("driver")).removeprefix(PREFIX)))
                notes.append(f"{called} needs its plug-in switched on here: Settings, Plug-ins")
        if (both["air"] or any(x["address"].startswith(HOME) for x in both["lights"].values())) and m.lights.home and not m.lights.home.link:
            notes.append("Connect Home Assistant once on this computer, under Lights. Its access key never leaves the computer it was typed in on")
        live = mine["live"] if mine_first or nothing else theirs["live"]
        files = {"lights-mesh.json": keys, "lights.json": {"lights": list(both["lights"].values()), "looks": list(both["looks"].values()),
                                                                     "animations": list(both["animations"].values()), "air": list(both["air"].values())},
                 "batteries.json": list(near.values()), "kit.json": {"devices": list(both["devices"].values()), "moves": list(both["moves"].values()), "live": live},
                 "scenes.json": {"scenes": list(both["scenes"].values()), "order": m.scenes.order}}
        return files, list(both["cameras"].values()), config, notes, names

    def _write(self, files: dict[str, Any], names: dict[str, str]) -> None:
        """What was there is kept in before-carry, until the next time."""
        from .vendor.meshlight.state_file import atomic_write

        kept = self.folder / "before-carry"
        kept.mkdir(exist_ok=True)
        try:
            os.chmod(kept, 0o700)
        except OSError:
            pass
        for name in (self.m.config_path.name, *files):
            (kept / name).unlink(missing_ok=True)
            if (self.folder / name).is_file():
                shutil.copy2(self.folder / name, kept / name)
        if not files["lights-mesh.json"].get("netKey"):
            files = {k: v for k, v in files.items() if k != "lights-mesh.json"}      # no lights on either
        for name, data in files.items():
            atomic_write(self.folder / name, json.dumps(data, indent=2))
        for old, new in names.items():      # the pictures of scenes are named after the cameras too
            for path in (self.folder / "scenes").glob(f"*-{old}.jpg"):
                path.replace(path.with_name(path.name.removesuffix(f"{old}.jpg") + f"{new}.jpg"))

    async def _put(self, cameras: list[dict[str, Any]], config: dict[str, Any]) -> None:
        """Reads the files again, and makes the cameras anew."""
        m = self.m
        m.lights.read_again()
        m.kit.read_again()
        m.scenes.read_again()
        m.lights.batteries.watch()
        own = [c for c in m.cameras if not self.moving(c)]
        m.cameras[:] = []
        for e in cameras:
            try:
                m._create(e)
            except Exception as exc:  # noqa: BLE001 - one this version can't make must not keep the others away
                log.error("left out a camera that can't be set up (%s)", exc)
                m._unmade = [*(x for x in m._unmade if x.get("id") != e.get("id")), e]
        m.cameras += own
        for key, value in config.items():
            if key == "switcher" and isinstance(value, dict):
                m.config["switcher"].clear()           # the switcher holds on to this one
                m.config["switcher"].update(value)
            else:
                m.config[key] = value
        m.save()

    # ----- Copy my setup ---------------------------------------------------------------
    # Studio copies a whole set-up to another computer, after a yes on the one it comes from, and can put it back as it was.
    FILES = ("lights-mesh.json", "lights.json", "batteries.json", "kit.json", "scenes.json")

    async def remember(self) -> None:
        """Keeps this set-up in before-copy, for put_back. The one before-carry holds is replaced each time the cameras change hands."""
        def keep() -> None:
            kept = self.folder / "before-copy"
            shutil.rmtree(kept, ignore_errors=True)
            kept.mkdir(mode=0o700)
            for name in self.FILES:
                if (self.folder / name).is_file():
                    shutil.copy2(self.folder / name, kept / name)
            own = {"cameras": self._own()["cameras"], "config": {k: self.m.config[k] for k in SAME_FOR_ALL if k in self.m.config},
                   "carried": self.m.config.get("carried") or []}
            atomic_write(kept / "cameras.json", json.dumps(own))      # last: without it, there is nothing to put back

        from .vendor.meshlight.state_file import atomic_write

        async with self._changing:
            try:
                await asyncio.to_thread(keep)
            except OSError as exc:
                raise CarryError("There is no room to keep this computer's own set-up, so nothing was changed") from exc

    async def put_back(self) -> None:
        """This computer's set-up as it was when it was remembered."""
        kept = self.folder / "before-copy"
        async with self._changing:
            if self.m.busy():
                raise CarryError("A camera is recording here. Stop it first")
            if self.m.lights.doing:
                raise CarryError("Lights are being looked for here. Wait a moment, then try again")
            try:
                own = json.loads(await asyncio.to_thread((kept / "cameras.json").read_text, encoding="utf-8"))
                cameras, config, carried = list(own["cameras"]), dict(own["config"]), list(own["carried"])
                keys = await asyncio.to_thread(self._kept_keys, kept / "lights-mesh.json")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise CarryError("There is no set-up kept to put back") from exc
            was = self.elsewhere
            try:
                await self._let_go()
                await asyncio.to_thread(self._restore, kept, keys)
                await self._put(cameras, config)
            except OSError as exc:
                raise CarryError("The set-up couldn't be saved on this computer. Is its disk full?") from exc
            finally:
                self._mark(was)
                if not was:
                    self._take_up()
                self.m._broadcast_list()
            self._agree(set(carried))
            await asyncio.to_thread(shutil.rmtree, kept, True)

    def _kept_keys(self, file: Path) -> dict[str, Any] | None:
        """The lights' keys as they were, but never with a lower count: a light no longer listens to one it has heard before."""
        if not file.is_file():
            return None
        old, now = json.loads(file.read_text(encoding="utf-8")), self._keys()
        if (old.get("netKey"), old.get("provisionerAddress")) == (now.get("netKey"), now.get("provisionerAddress")):
            old["seq"] = old["seqAllocatedUpTo"] = max(old.get("seq", 0), old.get("seqAllocatedUpTo", 0), now["seq"], now["seqAllocatedUpTo"])
        return old

    def _restore(self, kept: Path, keys: dict[str, Any] | None) -> None:
        from .vendor.meshlight.state_file import atomic_write

        for name in self.FILES:
            if name == "lights-mesh.json" and keys is not None:
                atomic_write(self.folder / name, json.dumps(keys, indent=2))
            elif (kept / name).is_file():
                atomic_write(self.folder / name, (kept / name).read_text(encoding="utf-8"))
            else:
                (self.folder / name).unlink(missing_ok=True)

    def accounts(self) -> dict[str, Any]:
        """The one account Multicam has, with its key."""
        home = self.m.lights.home
        return {"home": dict(home.link) if home and home.link else None}

    async def take_accounts(self, said: dict[str, Any]) -> None:
        """{home: {url, token}} or {home: None}, which deletes the key here and leaves the lights in the list."""
        home = self.m.lights.home
        if "home" not in said or not home:
            return
        try:
            if said["home"] is None:
                await home.forget()
            else:
                await home.keep(said["home"].get("url"), said["home"].get("token"))
        except HomeError as exc:
            raise CarryError(str(exc)) from exc
        except AttributeError as exc:
            raise CarryError("That account can't be read") from exc
        if not self.elsewhere:
            home.watch()
        self.m.lights.changed()

    # ----- pictures and LUTs ----------------------------------------------------------
    def files(self) -> dict[str, str]:
        """Each picture and LUT that belongs to the set-up, and what tells whether it is the same one."""
        scenes = {f"scenes/{s['id']}-{p}.jpg" for s in self.m.scenes.scenes for p in (*s["pictures"], *(["room"] if s["room"] else []))}
        moves = {f"moves/{f['pic']}.jpg" for x in self.m.kit.moves.moves for f in x["frames"] if f.get("pic")}
        luts = {f"luts/{p.name}" for p in (self.folder / "luts").glob("*.cube")}
        out = {}
        for name in sorted(scenes | moves | luts):
            try:
                if FILE.fullmatch(name) and (self.folder / name).stat().st_size <= MOST_FILE:
                    out[name] = hashlib.sha256((self.folder / name).read_bytes()).hexdigest()
            except OSError:
                pass
        return out

    def file(self, name: str) -> Path:
        if not FILE.fullmatch(name):
            raise CarryError("There is no such file")
        return self.folder / name

    def keep_file(self, name: str, data: bytes) -> None:
        path = self.file(name)
        if name.endswith(".jpg") and not data.startswith(b"\xff\xd8\xff"):
            raise CarryError("That isn't a picture")
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(f"{path.name}.{time.monotonic_ns()}.part")
        try:
            part.write_bytes(data)
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
