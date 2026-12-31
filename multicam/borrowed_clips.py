"""What cameras of other devices filmed for this machine comes over by itself, once a recording has ended.

Each camera has a folder here, as a webcam does, and the PiPrompter files what is in it with its recordings the same way
(webcam.tell_the_suite). A clip has its last seconds' time by this machine's clock, is compared with the original before it counts, and the
original stays where it was filmed. Nothing is copied while a camera records: the Wi-Fi is needed for the pictures then. What isn't here yet
is remembered, so that it comes the next time both are there. See docs/lending.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import aiohttp

from . import suite
from .cameras.base import CameraError
from .cameras.borrowed import ask, way
from .cameras.webcam import UNFINISHED, _free, folder, safe_name, tell_the_suite

if TYPE_CHECKING:
    from .cameras import Camera
    from .manager import CameraManager

log = logging.getLogger(__name__)

KEPT = "borrowed-clips.json"            # beside config.json
SHOWN = "clips-coming.json"             # in the suite's folder: what is on its way, for the PiPrompter's list
LATE = 25.0                             # seconds after a recording in which its film may still turn up
AGAIN = (3.0, 6.0, 15.0, 30.0)          # ... between two tries at a machine that doesn't answer
BLOCK = 1 << 18
ROOM = 1e9                              # bytes that stay free on the disk


class Waits(Exception):
    """A camera records now, so the rest comes later."""


def films_folder(name: str) -> Path:
    own = os.environ.get("GORILLAGEAR_OWN_CLIPS", "").strip()      # a phone's app has only its own folders
    return (Path(own).parent / "From other devices" if own else folder()) / safe_name(name)


class BorrowedClips:
    def __init__(self, manager: "CameraManager", beside: Path | None) -> None:
        self.m = manager
        self.file = beside / KEPT if beside else None
        self.cameras: dict[str, dict[str, Any]] = self._read()
        self.rows: list[dict[str, Any]] = []
        self.until: dict[str, float] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._shown = 0.0
        self._last: Any = None

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            said = json.loads(self.file.read_text(encoding="utf-8"))["cameras"] if self.file else {}
            return {str(k): {**v, "got": list(v.get("got") or [])} for k, v in said.items() if isinstance(v, dict) and v.get("machine") and v.get("camera")}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _save(self) -> None:
        if not self.file:
            return
        try:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps({"cameras": self.cameras}, indent=1), encoding="utf-8")
            tmp.replace(self.file)
        except OSError as exc:
            log.warning("couldn't note which clips have come: %s", exc)

    # ----- what the cameras say
    def knows(self, cam: "Camera", ident: str, films: bool) -> None:
        """A camera of another device is connected. ``films``: the device keeps what it films, so it can come from there."""
        if not films:
            return
        was = self.cameras.get(cam.id, {})
        self.cameras[cam.id] = {**was, "machine": cam.options["machine"], "machine_name": cam.options.get("machine_name") or "", "camera": ident,
                                "name": cam.name, "got": was.get("got", []), "due": was.get("due", False)}
        self._save()
        self.look(cam.id, late=2)

    def look(self, cam_id: str, late: float = LATE) -> None:
        about = self.cameras.get(cam_id)
        if about is None:
            return
        self.until[cam_id] = max(self.until.get(cam_id, 0), time.monotonic() + late)
        if not about["due"]:
            about["due"] = True
            self._save()
        self._wake.set()

    @property
    def busy(self) -> bool:
        return any(r["state"] == "coming" for r in self.rows)

    # ----- bringing them here
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._work(), name="borrowed-clips")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self.rows = []
        self._show(True)

    async def _work(self) -> None:
        misses = 0
        while True:
            due = [c for c, about in self.cameras.items() if about["due"]]
            if not due:
                self._wake.clear()
                await self._wake.wait()
                continue
            missed = False
            for cam_id in due:
                try:
                    await self.bring(cam_id)
                except Waits:
                    pass
                except (CameraError, OSError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    log.info("clips of %s: %s", self.cameras[cam_id]["name"], exc)
                    missed = True
                    for r in self.rows:
                        if r["camera_id"] == cam_id:
                            r.update(state="away", speed=None, why=str(exc) if isinstance(exc, CameraError) else "It will try again")
                self._show(True)
            misses = misses + 1 if missed else 0
            await asyncio.sleep(AGAIN[min(misses, len(AGAIN)) - 1] if missed else 1.5)

    async def bring(self, cam_id: str) -> None:
        """Every clip of one camera that isn't here yet."""
        if self.m.busy():
            raise Waits
        about = self.cameras[cam_id]
        root, headers = await way(about["machine"], about["machine_name"])
        root = f"{root}/cam/{quote(about['camera'], safe='')}"
        async with aiohttp.ClientSession(headers=headers) as session:
            before = time.time()
            status, said, _ = await ask(session, "GET", f"{root}/clips", about["machine_name"])
            if status != 200 or not isinstance(said.get("clips"), list):
                raise CameraError(said.get("error") or "Its clips couldn't be listed")
            ahead = float(said["now"]) / 1000 - (before + time.time()) / 2       # of its clock
            new = [c for c in said["clips"] if self._mark(c) not in about["got"]]
            self.rows = [r for r in self.rows if r["camera_id"] != cam_id] + [
                {"camera_id": cam_id, "camera": about["name"], "machine": about["machine_name"], "name": c["name"], "size": c["size"],
                 "got": self._part(about, c).stat().st_size if self._part(about, c).exists() else 0, "speed": None, "state": "waiting", "mark": self._mark(c)} for c in new]
            self._show(True)
            for c in new:
                await self._fetch(session, root, about, c, ahead)
                about["got"] = [*about["got"], self._mark(c)][-2000:]
                self.rows = [r for r in self.rows if (r["camera_id"], r["mark"]) != (cam_id, self._mark(c))]
                self._save()
                self._show(True)
        if time.monotonic() > self.until.get(cam_id, 0):
            about["due"] = False
            self._save()

    @staticmethod
    def _mark(c: dict[str, Any]) -> str:
        return f"{c['name']}|{c['size']}|{c['written']}"

    @staticmethod
    def _part(about: dict[str, Any], c: dict[str, Any]) -> Path:
        return films_folder(about["name"]) / (safe_name(str(c["name"])) + UNFINISHED)

    async def _fetch(self, session: aiohttp.ClientSession, root: str, about: dict[str, Any], c: dict[str, Any], ahead: float) -> None:
        part = self._part(about, c)
        row = next(r for r in self.rows if r["mark"] == self._mark(c))
        row["state"] = "coming"
        part.parent.mkdir(parents=True, exist_ok=True)
        have = part.stat().st_size if part.exists() else 0
        if have > c["size"]:
            part.unlink()
            have = 0
        if (await asyncio.to_thread(_free, part.parent))[0] < c["size"] - have + ROOM:
            raise CameraError("This machine's disk is too full for it")
        if have < c["size"]:
            await self._rest(session, f"{root}/clip/{quote(c['name'], safe='')}", part, have, row)
        if part.stat().st_size != c["size"]:
            raise CameraError("It didn't come whole")
        row.update(speed=None)
        _status, said, _ = await self._meanwhile(ask(session, "GET", f"{root}/sum/{quote(c['name'], safe='')}", about["machine_name"], wait=600))
        if said.get("sha256") != await self._meanwhile(asyncio.to_thread(self._sum, part)):
            part.unlink()
            raise CameraError("It didn't arrive as it was filmed, so it is fetched again")
        written = c["written"] / 1000 - ahead
        os.utime(part, (written, written))
        whole = self._free_name(part.with_name(part.name.removesuffix(UNFINISHED)))
        await asyncio.to_thread(tell_the_suite, next(k for k, v in self.cameras.items() if v is about), about["name"], part.parent)
        part.rename(whole)
        log.info("%s came from %s", whole.name, about["machine_name"])

    async def _meanwhile(self, what: Any) -> Any:
        """Something long: the note is kept new, as an old one says that nothing is being brought."""
        doing = asyncio.ensure_future(what)
        try:
            while not (await asyncio.wait({doing}, timeout=20))[0]:
                self._show(True)
            return doing.result()
        finally:
            doing.cancel()

    async def _rest(self, session: aiohttp.ClientSession, url: str, part: Path, have: int, row: dict[str, Any]) -> None:
        since, first = time.monotonic(), have
        async with session.get(url, headers={"Range": f"bytes={have}-"} if have else {}, timeout=aiohttp.ClientTimeout(total=None, sock_connect=8, sock_read=20)) as r:
            if r.status not in (200, 206):
                raise CameraError("It couldn't be fetched")
            if r.status == 200 and have:
                have = first = 0
            with open(part, "ab" if have else "wb") as f:
                async for block in r.content.iter_chunked(BLOCK):
                    if self.m.busy():
                        row.update(state="waiting", speed=None)
                        raise Waits
                    await asyncio.to_thread(f.write, block)
                    have += len(block)
                    spent = time.monotonic() - since
                    row.update(got=have, speed=round((have - first) / spent) if spent > 1 else None)
                    self._show()

    @staticmethod
    def _sum(path: Path) -> str:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()

    @staticmethod
    def _free_name(path: Path) -> Path:
        n, out = 1, path
        while out.exists():
            n += 1
            out = path.with_name(f"{path.stem} ({n}){path.suffix}")
        return out

    # ----- for the screens
    def _show(self, now: bool = False) -> None:
        """Notes what is on its way, for the list of clips coming in. At most once a second."""
        if not now and time.monotonic() - self._shown < 1:
            return
        self._shown = time.monotonic()
        clips = [{k: r.get(k) for k in ("camera", "machine", "name", "size", "got", "speed", "state", "why")} for r in self.rows]
        if not clips and not self._last:
            return
        self._last = clips
        path = suite.shared_folder() / SHOWN
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"at": round(time.time()), "clips": clips}), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            log.debug("couldn't note the clips on their way: %s", exc)
