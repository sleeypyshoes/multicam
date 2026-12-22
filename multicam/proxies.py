"""A small copy of every camera's live picture for each take, so the prompter can show a camera
while a take is reviewed (docs/prompter.md, "A camera's picture during a take").

The JPEGs are the live view pictures the app already has, written as they are: nothing is decoded or
encoded again. Still, on a Pi 4 that is also the prompter it was too much, so it is off until switched on
(Tools, or Live > Switch log). Pictures already phone-sized (the Light
preview) are kept at up to 15 a second, larger ones at up to 10.

``take-pictures/<take id>/<camera id>.mjpg`` is the JPEGs one after another, and ``.idx`` beside it a
20-byte entry each: time in ms since 1970, offset, length. The pictures are always written first, so
an index never points at something missing, whatever moment the power goes.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import re
import shutil
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cameras.preview import LIGHT_MAX_WIDTH, jpeg_size

if TYPE_CHECKING:
    from .manager import CameraManager

log = logging.getLogger(__name__)

# Off unless asked for: writing them (and reading them back while reviewing) slowed the PiPrompter's Pi 4 down
DEFAULTS = {"on": False, "keep_days": 7, "min_free_gb": 3}   # keep_days 0: until the space is needed
SAFE_ID = re.compile(r"[\w-]+")
TAKE_ID = re.compile(r"\d{8}-\d{6}(-\d+)?")
ENTRY = struct.Struct("<QQI")
SMALL_FPS, LARGE_FPS = 15, 10
FLUSH_SECONDS = 1.0
TIDY_SECONDS, TIDY_IDLE_SECONDS = 30, 3600


@lru_cache(maxsize=8)
def _entries(path: str, size: int) -> tuple[list[int], bytes]:
    """The times in an index, and the index itself (``size``: so a longer one is read again)."""
    raw = Path(path).read_bytes()[:size - size % ENTRY.size]
    return [e[0] for e in ENTRY.iter_unpack(raw)], raw


class TakePictures:
    def __init__(self, manager: "CameraManager", folder: Path):
        self.manager = manager
        self.folder = folder
        self.current: str | None = None      # the take being saved
        self.full = False                    # too little disk space left to save any
        self._tasks: list[asyncio.Task] = []
        self._tidier: asyncio.Task | None = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="take-pictures")

    # ----- settings ------------------------------------------------------------------
    @property
    def settings(self) -> dict[str, Any]:
        saved = self.manager.config.get("take_pictures")
        return {**DEFAULTS, **(saved if isinstance(saved, dict) else {})}

    def change(self, data: dict[str, Any]) -> None:
        """Raises ValueError for a value that makes no sense."""
        new = self.settings
        if "on" in data:
            new["on"] = bool(data["on"])
        for key, most in (("keep_days", 365), ("min_free_gb", 1000)):
            if key in data:
                value = float(data[key])
                if not 0 <= value <= most:
                    raise ValueError(f"{key} must be 0 to {most}")
                new[key] = int(value) if value == int(value) else value
        self.manager.config["take_pictures"] = new
        self.manager.save()

    # ----- saving --------------------------------------------------------------------
    def launch(self) -> None:
        """With the app: old ones are cleared away then, and every hour (oftener during a take)."""
        if self._tidier is None or self._tidier.done():
            self._tidier = asyncio.create_task(self._tidy_loop(), name="take-pictures-tidy")

    def start(self, take_id: str) -> None:
        self.finish()
        if not self.settings["on"]:
            return
        self.current = take_id
        self._tasks = [asyncio.create_task(self._save(cam, take_id), name=f"take-pictures-{cam.id}")
                       for cam in self.manager.cameras if cam.enabled and SAFE_ID.fullmatch(cam.id)]

    def finish(self) -> None:
        for t in self._tasks:
            t.cancel()      # each writes what it still holds
        self._tasks = []
        self.current = None

    async def close(self) -> None:
        tasks = self._tasks
        self.finish()
        if self._tidier is not None:
            self._tidier.cancel()
            self._tidier = None
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.to_thread(self._pool.shutdown, True)

    async def _save(self, cam, take_id: str) -> None:
        base = self.folder / take_id / cam.id
        held: list[tuple[int, bytes]] = []
        loop = asyncio.get_running_loop()
        seq, due, flushed = cam.frames.seq, 0.0, time.monotonic()
        try:
            while True:
                new, frame = await cam.frames.wait_next(seq, timeout=2)
                now = time.monotonic()
                if new != seq and frame is not None and now >= due - 0.004 and not self.full:
                    size = jpeg_size(frame)
                    fps = SMALL_FPS if size and size[0] <= LIGHT_MAX_WIDTH else LARGE_FPS
                    due = max(due + 1 / fps, now)
                    held.append((round(time.time() * 1000), frame))
                seq = new
                if held and now - flushed >= FLUSH_SECONDS:
                    flushed, out, held = now, held, []
                    await loop.run_in_executor(self._pool, self._write, base, out)
        except OSError as exc:
            held = []
            log.warning("pictures of %s for take %s stopped: %s", cam.id, take_id, exc)
        finally:
            if held:
                self._pool.submit(self._write_last, base, held)

    def _write(self, base: Path, frames: list[tuple[int, bytes]]) -> None:
        base.parent.mkdir(parents=True, exist_ok=True)
        entries = []
        with open(f"{base}.mjpg", "ab") as f:
            at = f.tell()
            for ts, jpeg in frames:
                entries.append(ENTRY.pack(ts, at, len(jpeg)))
                at += len(jpeg)
            f.write(b"".join(jpeg for _, jpeg in frames))
        with open(f"{base}.idx", "ab") as f:
            f.write(b"".join(entries))

    def _write_last(self, base: Path, frames: list[tuple[int, bytes]]) -> None:
        try:
            self._write(base, frames)
        except OSError as exc:
            log.warning("last pictures of %s not saved: %s", base.name, exc)

    # ----- clearing away ---------------------------------------------------------------
    async def _tidy_loop(self) -> None:
        last = None
        while True:
            now = time.monotonic()
            if last is None or self.current or now - last >= TIDY_IDLE_SECONDS:
                last = now
                try:
                    await asyncio.to_thread(self.tidy)
                except Exception:  # noqa: BLE001
                    log.exception("couldn't clear old take pictures")
            await asyncio.sleep(TIDY_SECONDS)

    def _folders(self) -> list[Path]:
        """The takes with pictures, oldest first. Nothing else in the folder is ever touched."""
        if not self.folder.is_dir():
            return []
        return sorted(p for p in self.folder.iterdir() if p.is_dir() and TAKE_ID.fullmatch(p.name))

    def _free(self) -> int:
        place = self.folder
        while not place.exists() and place != place.parent:
            place = place.parent
        return shutil.disk_usage(place).free

    def tidy(self) -> None:
        """Delete pictures past their days, then the oldest while the disk is short of space. If that
        isn't enough no more are saved, so the pictures never fill the disk. (Blocking.)"""
        s = self.settings
        old = [p for p in self._folders() if p.name != self.current]
        if s["keep_days"]:
            limit = time.time() - s["keep_days"] * 86400
            for p in list(old):
                if max((f.stat().st_mtime for f in p.iterdir()), default=p.stat().st_mtime) < limit:
                    self._delete(p, "kept long enough")
                    old.remove(p)
        need = s["min_free_gb"] * 1e9
        while old and self._free() < need:
            self._delete(old.pop(0), "the disk is nearly full")
        full = self._free() < need
        if full != self.full:
            log.warning("take pictures %s", "paused: the disk is nearly full" if full else "on again")
        self.full = full

    @staticmethod
    def _delete(p: Path, why: str) -> None:
        log.info("deleting the pictures of take %s: %s", p.name, why)
        shutil.rmtree(p, ignore_errors=True)

    # ----- reading (all blocking) --------------------------------------------------------
    def _base(self, take_id: str, cam_id: str) -> Path | None:
        if not (TAKE_ID.fullmatch(take_id) and SAFE_ID.fullmatch(cam_id)):
            return None
        base = self.folder / take_id / cam_id
        return base if Path(f"{base}.idx").is_file() else None

    def _index(self, base: Path) -> tuple[list[int], bytes]:
        idx = Path(f"{base}.idx")
        return _entries(str(idx), idx.stat().st_size)

    def cameras(self, take: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for cam in take.get("cameras", []):
            base = self._base(take["id"], cam["id"])
            times = self._index(base)[0] if base else []
            if times:
                out.append({"id": cam["id"], "name": cam["name"], "first_ts": times[0], "last_ts": times[-1],
                            "frames": len(times), "bytes": Path(f"{base}.mjpg").stat().st_size})
        return out

    def times(self, take_id: str, cam_id: str) -> list[int] | None:
        base = self._base(take_id, cam_id)
        return self._index(base)[0] if base else None

    def frame(self, take_id: str, cam_id: str, ts: int | None = None, n: int | None = None
              ) -> tuple[int, int, bytes] | None:
        """(number, time, JPEG) of picture ``n``, or of the one on screen at ``ts``."""
        base = self._base(take_id, cam_id)
        times, raw = self._index(base) if base else ([], b"")
        if n is None:
            n = max(0, bisect.bisect_right(times, ts or 0) - 1)
        if not 0 <= n < len(times):
            return None
        at, offset, length = ENTRY.unpack_from(raw, n * ENTRY.size)
        with open(f"{base}.mjpg", "rb") as f:
            f.seek(offset)
            return n, at, f.read(length)

    def used(self) -> int:
        return sum(f.stat().st_size for p in self._folders() for f in p.iterdir())
