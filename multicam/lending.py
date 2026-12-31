"""This computer's cameras in the Cameras of another machine with Studio on it, and what is asked before that happens.

The other machine's Multicam (cameras/borrowed.py) speaks to this one as it would to a relay box, but through the two Studios, which know
each other: here it all arrives under /lend/, from Studio on this computer, which says who is asking. Nobody gets a picture or moves
anything before somebody here pressed Allow, once for each machine. While a camera is used from there, every screen here says so.
See docs/lending.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from .cameras import device, webcam
from .cameras.base import CameraError

if TYPE_CHECKING:
    from .cameras import Camera
    from .manager import CameraManager

log = logging.getLogger(__name__)

WHO, NAME = "X-Studio-Who", "X-Studio-Name"     # which machine asks, and what it is called: said by Studio here
KEPT = "lent-clips.json"        # when each camera was recording while it was lent, beside config.json
FILMS = (".mov", ".mp4", ".m4v", ".mkv")
STILL_ASKS = 12.0               # seconds a question stays after the machine that asked was last heard
NOT_AGAIN = 60.0                # ... and after a No, before the next one is shown
LET_GO = 20.0                   # ... and after nobody uses it, before a camera that was turned on for that is turned off
LOOK = 2.0
WRITTEN = 90.0                  # ... after a recording's end in which its film may still be written
SETTLED = 1.5                   # ... that a film has to lie still to count as finished
KEEP = 60 * 86400.0
OWN = "own"                     # the id of a phone's own camera while it isn't in the list
WEBCAM = "webcam:"
SAFE_NAME = re.compile(r"[^/\\\x00-\x1f]{1,200}")


class NotAllowed(CameraError):
    """``state``: "asking", "no", or "" for never asked."""

    def __init__(self, state: str) -> None:
        super().__init__({"asking": "Nobody has pressed Allow yet", "no": "Somebody pressed Not now"}.get(state, "This machine hasn't been allowed to use the cameras here"))
        self.state = state


def films_of(cam: "Camera") -> Path | None:
    """The folder a camera's films are written to on this computer, or None for one that keeps them on its own card."""
    if cam.driver == "webcam":
        return cam.films()      # type: ignore[attr-defined]
    if cam.driver == "device" and (own := os.environ.get("GORILLAGEAR_OWN_CLIPS", "").strip()):
        return Path(own)
    return None


def finished(folder: Path, began: float, ended: float) -> list[Path]:
    """The films that were written while a recording was going on, or as it ended."""
    out = []
    try:
        for path in folder.rglob("*"):
            if path.suffix.lower() in FILMS and path.is_file() and not path.name.startswith(".") and "unfinished" not in (p.name.lower() for p in path.parents):
                at = path.stat().st_mtime
                if began <= at <= ended + WRITTEN and time.time() - at > SETTLED:
                    out.append(path)
    except OSError:
        pass
    return sorted(out, key=lambda p: p.stat().st_mtime)


class Lending:
    def __init__(self, manager: "CameraManager", folder: Path | None) -> None:
        self.m = manager
        self.file = folder / KEPT if folder else None
        self.asks: dict[str, dict[str, Any]] = {}           # who -> {name, at, heard}
        self.no: dict[str, float] = {}
        self.using: dict[tuple[str, str], int] = {}         # (who, camera) -> how many lines it has open
        self.names: dict[str, str] = {}
        self.sides: dict[str, tuple[str, str]] = {}         # a phone's camera -> (who, the side they borrowed)
        self.idle: dict[str, float] = {}
        self.began: dict[str, float] = {}                   # camera -> when the recording that goes on now began
        self.lines: dict[str, set[Any]] = {}                # who -> what is open, to end it when they may no longer
        self.sums: dict[tuple[str, int, float], str] = {}
        self._task: asyncio.Task[None] | None = None
        self._told: Any = None
        self.films: dict[str, list[dict[str, Any]]] = self._read()

    # ----- who may
    @property
    def kept(self) -> dict[str, Any]:
        said = self.m.config.setdefault("lending", {})
        said.setdefault("allowed", {})
        said.setdefault("on_for", [])
        return said

    def may(self, who: str) -> bool:
        return who in self.kept["allowed"]

    def state_of(self, who: str) -> str:
        return "yes" if self.may(who) else "asking" if who in self.asks else "no" if who in self.no else ""

    def check(self, who: str) -> None:
        if not self.may(who):
            raise NotAllowed(self.state_of(who))

    def heard(self, who: str, name: str, ask: bool) -> None:
        """A machine is there. ``ask``: it would like to be allowed, and nobody has answered yet."""
        now = time.monotonic()
        self.names[who] = name
        if self.may(who):
            if self.kept["allowed"][who].get("name") != name:
                self.kept["allowed"][who]["name"] = name
                self.m.save()
            return
        self.no = {w: at for w, at in self.no.items() if now - at < NOT_AGAIN}
        if who in self.asks:
            self.asks[who].update(name=name, heard=now)
        elif ask and who not in self.no and len(self.asks) < 4:
            self.asks[who] = {"name": name, "heard": now}
            log.info("%s asks to use the cameras here", name)
        self.tell()

    def answer(self, who: str, yes: bool) -> None:
        asked = self.asks.pop(who, None)
        if asked is None:
            raise CameraError("It isn't asking any more")
        if yes:
            self.kept["allowed"][who] = {"name": asked["name"], "at": round(time.time())}
            self.m.save()
        else:
            self.no[who] = time.monotonic()
        self.tell()

    def forget(self, who: str) -> None:
        """It has to ask again, and what it has open ends now."""
        if self.kept["allowed"].pop(who, None) is None:
            raise CameraError("It isn't on the list any more")
        self.m.save()
        for transport in list(self.lines.get(who, ())):
            transport.close()
        self.tell()

    # ----- what there is
    def _own(self) -> "Camera | None":
        return next((c for c in self.m.cameras if c.driver == "device"), None)

    async def cameras(self, who: str) -> list[dict[str, Any]]:
        """What another machine can choose from: {id, name, note, films, free}. Borrowed ones aren't lent on."""
        out: list[dict[str, Any]] = []
        for cam in self.m.cameras:
            if cam.driver in ("borrowed", "device"):
                continue
            films = films_of(cam) is not None
            out.append({"id": cam.id, "name": cam.name, "what": cam.driver_label, "films": films, "free": not cam.elsewhere,
                        "note": f"Used by {self.m.carry.elsewhere} now" if cam.elsewhere and self.m.carry else ""})
        if device.address():
            own, sides = self._own(), list(device.lenses())
            taken = self.sides.get(own.id) if own and any(c == own.id for _w, c in self.using) else None
            for side in sides or [""]:
                busy = taken is not None and taken[1] != side
                out.append({"id": f"{own.id if own else OWN}@{side}", "name": f"{side} camera" if side else "Its own camera", "what": "", "films": True,
                            "free": not busy, "note": "One of its cameras at a time, for now" if busy else ""})
        if webcam.system():
            listed = {str(c.options.get("device") or "") for c in self.m.cameras if c.driver == "webcam"}
            try:
                found = await asyncio.wait_for(asyncio.to_thread(webcam.find), 15)
            except (CameraError, asyncio.TimeoutError) as exc:
                log.info("webcams to lend: %s", exc)
                found = []
            out += [{"id": WEBCAM + c["device"], "name": c["name"], "what": "Webcam or USB camera", "films": True, "free": True, "note": ""}
                    for c in found if c["device"] not in listed]
        return out

    async def take(self, who: str, wanted: str, first: bool) -> dict[str, Any]:
        """Has the camera ready for a machine that may use it, and says how to reach it: {id, films}. ``first``: somebody has just added
        it there or turned it on, so a phone's camera opens on the side they chose."""
        self.check(who)
        ident, _, side = wanted.partition("@") if "@" in wanted else (wanted, "", "")
        cam = next((c for c in self.m.cameras if c.id == ident), None)
        if cam is None and wanted.startswith(WEBCAM):
            cam = next((c for c in self.m.cameras if c.driver == "webcam" and c.options.get("device") == wanted.removeprefix(WEBCAM)), None) or \
                await self._add({"driver": "webcam", "name": await self._webcam_name(wanted.removeprefix(WEBCAM)), "options": {"device": wanted.removeprefix(WEBCAM)}})
        if "@" in wanted and (cam is None or cam.driver != "device"):
            cam = self._own() or (await self._add({"driver": "device", "name": f"This {device.device()}", "options": {"lens": side} if side else {}})
                                  if device.address() else None)
        if cam is None or cam.driver == "borrowed":
            raise CameraError("That camera isn't there any more. Take it off your list and add it again")
        if cam.elsewhere:
            raise CameraError(f"{self.m.carry.elsewhere if self.m.carry else 'Another machine'} uses that camera now")
        if cam.driver == "device" and side:
            await self._turn(cam, who, side, first)
        if not cam.enabled:
            await self.m.set_enabled(cam.id, True)
            self._turned_on(cam)
        self.idle[cam.id] = time.monotonic()
        return {"id": cam.id, "films": films_of(cam) is not None, "name": cam.name}

    async def _webcam_name(self, ident: str) -> str:
        found = await asyncio.to_thread(webcam.find)
        name = next((c["name"] for c in found if c["device"] == ident), None)
        if name is None:
            raise CameraError("That camera isn't plugged in")
        return name

    async def _add(self, entry: dict[str, Any]) -> "Camera":
        cam = await self.m.add(entry)
        self._turned_on(cam)
        return cam

    def _turned_on(self, cam: "Camera") -> None:
        if cam.id not in self.kept["on_for"]:
            self.kept["on_for"].append(cam.id)
            self.m.save()

    async def _turn(self, cam: "Camera", who: str, side: str, first: bool) -> None:
        taken = self.sides.get(cam.id)
        if taken and taken[1] != side and any(c == cam.id for _w, c in self.using):
            raise CameraError(f"This {device.device()} can use one of its cameras at a time, and its {taken[1].lower()} camera is in use")
        if first or not cam.enabled or taken is None:
            now = next((e["value"] for e in cam.state.extra if e.get("key") == "lens"), cam.options.get("lens"))
            if now != side and side in device.lenses():
                if cam.state.recording:
                    raise CameraError("It is recording with its other camera")
                if cam.enabled and cam.state.connected:
                    await cam.change_setting("lens", side)
                else:
                    cam.options["lens"] = side
                    cam.options.pop("lens_zoom", None)
                    self.m.save()
        self.sides[cam.id] = (who, side)

    # ----- while it is used
    def lent(self, who: str, cam_id: str) -> "Camera":
        self.check(who)
        cam = next((c for c in self.m.cameras if c.id == cam_id and c.driver != "borrowed"), None)
        if cam is None:
            raise CameraError("That camera isn't there any more")
        return cam

    def begin(self, who: str, cam_id: str, transport: Any) -> None:
        self.using[who, cam_id] = self.using.get((who, cam_id), 0) + 1
        self.lines.setdefault(who, set()).add(transport)
        self.idle.pop(cam_id, None)
        cam = self.lent(who, cam_id)
        if cam.state.recording and cam_id not in self.began:         # it was going on before
            self.began[cam_id] = time.time() - (time.monotonic() - cam.state.recording_since if cam.state.recording_since else 0)
            self._note(cam_id, self.began[cam_id], None)
        self.tell()

    def end(self, who: str, cam_id: str, transport: Any) -> None:
        left = self.using.get((who, cam_id), 1) - 1
        self.lines.get(who, set()).discard(transport)
        if left > 0:
            self.using[who, cam_id] = left
        else:
            self.using.pop((who, cam_id), None)
            if not any(c == cam_id for _w, c in self.using):
                self.idle[cam_id] = time.monotonic()
        self.tell()

    def users(self, cam_id: str) -> list[str]:
        return [w for w, c in self.using if c == cam_id]

    def changed(self, cam: "Camera") -> None:
        """A camera said something new: is it recording for somebody else?"""
        began = self.began.get(cam.id)
        if cam.state.recording and began is None and (self.users(cam.id) or cam.id in self.idle):
            self.began[cam.id] = time.time()
            self._note(cam.id, self.began[cam.id], None)
        elif not cam.state.recording and began is not None:
            del self.began[cam.id]
            self._note(cam.id, began, time.time())
        self.tell()

    def to_dict(self) -> dict[str, Any]:
        """For the pages: who asks, who uses what, and who may."""
        using = []
        for (who, cam_id) in self.using:
            cam = next((c for c in self.m.cameras if c.id == cam_id), None)
            if cam:
                using.append({"id": who, "name": self.names.get(who, "Another machine"), "camera": cam.id, "camera_name": self._called(cam),
                              "recording": cam.state.recording, "since": round(self.began[cam.id] * 1000) if cam.id in self.began else None})
        return {"asks": [{"id": w, "name": a["name"]} for w, a in self.asks.items()], "using": using,
                "device": device.device() if device.address() else "computer",
                "allowed": [{"id": w, "name": a.get("name") or "Another machine"} for w, a in self.kept["allowed"].items()]}

    @staticmethod
    def _called(cam: "Camera") -> str:
        """In "is recording with": this iPad's front camera, or the camera's own name."""
        if cam.driver != "device":
            return cam.name
        side = next((e["value"] for e in cam.state.extra if e.get("key") == "lens"), cam.options.get("lens")) or ""
        return f"this {device.device()}’s {side.lower()} camera".replace("  ", " ")

    def tell(self) -> None:
        now = self.to_dict()
        if now != self._told:
            self._told = now
            self.m.emit({"type": "lending", "lending": now})

    def start(self) -> None:
        for cam_id in self.kept["on_for"]:
            self.idle[cam_id] = time.monotonic() + 40       # the other machine takes a moment to come back
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._watch(), name="lending")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(LOOK)
            try:
                await self.look()
            except Exception:  # noqa: BLE001
                log.exception("lending")

    async def look(self) -> None:
        now = time.monotonic()
        for who in [w for w, a in self.asks.items() if now - a["heard"] > STILL_ASKS]:
            del self.asks[who]
        for cam_id, since in list(self.idle.items()):
            cam = next((c for c in self.m.cameras if c.id == cam_id), None)
            if cam is not None and (cam.state.recording or cam.state.recording_unsure):
                continue
            if cam is None or now - since > LET_GO:
                del self.idle[cam_id]
                self.sides.pop(cam_id, None)
                if cam_id in self.kept["on_for"]:
                    self.kept["on_for"].remove(cam_id)
                    self.m.save()
                    if cam is not None and cam.enabled and not cam.held:
                        await self.m.set_enabled(cam_id, False)
        self.tell()

    def by_hand(self, cam_id: str) -> None:
        """Somebody here turned it on or off: then it stays as they left it."""
        if cam_id in self.kept["on_for"]:
            self.kept["on_for"].remove(cam_id)

    # ----- the films
    def _read(self) -> dict[str, list[dict[str, Any]]]:
        try:
            said = json.loads(self.file.read_text(encoding="utf-8"))["cameras"] if self.file else {}
            out = {str(c): [{"began": float(r["began"]), "ended": float(r["ended"] or r["began"] + 6 * 3600)} for r in rows if float(r["began"]) > time.time() - KEEP]
                   for c, rows in said.items()}
            return {c: rows for c, rows in out.items() if rows}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _note(self, cam_id: str, began: float, ended: float | None) -> None:
        rows = [r for r in self.films.get(cam_id, []) if r["began"] != began]
        self.films[cam_id] = [*rows, {"began": began, "ended": ended}]
        if not self.file:
            return
        try:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps({"cameras": self.films}), encoding="utf-8")
            tmp.replace(self.file)
        except OSError as exc:
            log.warning("couldn't note what was filmed for another machine: %s", exc)

    def clips(self, who: str, cam_id: str) -> list[Path]:
        """What this camera filmed while it was lent. Nothing else in its folder is anyone's business."""
        folder, out = films_of(self.lent(who, cam_id)), []
        for r in self.films.get(cam_id, []) if folder else []:
            if r["ended"] is not None:
                out += [p for p in finished(folder, r["began"], r["ended"]) if p not in out]
        return out

    def clip(self, who: str, cam_id: str, name: str) -> Path:
        found = next((p for p in self.clips(who, cam_id) if p.name == name), None) if SAFE_NAME.fullmatch(name) else None
        if found is None:
            raise CameraError("That clip isn't there any more")
        return found

    def sum_of(self, path: Path) -> str:
        info = path.stat()
        key = (str(path), info.st_size, info.st_mtime)
        if key not in self.sums:
            with open(path, "rb") as f:
                self.sums[key] = hashlib.file_digest(f, "sha256").hexdigest()
        return self.sums[key]


def asker(headers: Any) -> tuple[str, str]:
    return str(headers.get(WHO, ""))[:80], unquote(str(headers.get(NAME, "")))[:60] or "Another machine"
