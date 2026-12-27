"""Looks and scenes that were deleted, or saved over, kept so that they can be put back.

removed.json beside the config holds each as it was. The pictures of a scene wait in a folder of their own under scenes/, named
after its entry here. One that is archived is the same but for its mark: it is never dropped to make room. The set-up that goes to another computer (carry.py) leaves these out: they can be put back where it was done.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

LOOK, SCENE = "look", "scene"
DELETED, CHANGED = "deleted", "changed"
MOST = {DELETED: 500, CHANGED: 100}         # they are small, so these are only there to stop a file that grows for ever
ID = re.compile(r"[0-9a-f]{8}")


class Gone:
    """``folder``: where the file is. None: a demo, with nothing saved."""

    def __init__(self, folder: Path | None) -> None:
        self.file = folder / "removed.json" if folder else None
        self.kept: list[dict[str, Any]] = []        # {id, kind, how, at, thing}, the oldest first
        self._saving = asyncio.Lock()
        self._load()

    def _load(self) -> None:
        if not self.file:
            return
        try:
            entries = json.loads(self.file.read_text(encoding="utf-8"))["removed"]
            self.kept = [e for e in entries if isinstance(e, dict) and ID.fullmatch(str(e.get("id"))) and e.get("kind") in (LOOK, SCENE)
                         and e.get("how") in MOST and isinstance(e.get("at"), int) and isinstance(e.get("thing"), dict)]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            kept = self.file.with_name(f"removed.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
            try:
                self.file.replace(kept)
            except OSError:
                kept = self.file
            log.error("the deleted looks and scenes in %s can't be read (%s): kept as %s", self.file, exc, kept)

    async def _save(self) -> None:
        if not self.file:
            return
        from .lights import LightError
        from .vendor.meshlight.state_file import atomic_write

        async with self._saving:
            data = json.dumps({"removed": self.kept}, indent=2)
            try:
                await asyncio.to_thread(atomic_write, self.file, data)
            except OSError as exc:
                log.error("couldn't save the deleted looks and scenes: %s", exc)
                raise LightError("Couldn't keep a copy on this computer, so nothing was changed. Is its disk full?") from exc

    async def keep(self, kind: str, how: str, thing: dict[str, Any]) -> tuple[str, list[str]]:
        """A copy of it as it is now. Its id here, and the ids of any that made room for it. LightError: it couldn't be kept."""
        entry = {"id": uuid.uuid4().hex[:8], "kind": kind, "how": how, "at": int(time.time() * 1000), "thing": copy.deepcopy(thing)}
        before = self.kept
        same = [e for e in before if e["how"] == how and not e.get("archived")]
        over = [e["id"] for e in same[:max(0, len(same) + 1 - MOST[how])]]
        self.kept = [*(e for e in before if e["id"] not in over), entry]
        try:
            await self._save()
        except Exception:
            self.kept = before
            raise
        return entry["id"], over

    def get(self, gone_id: Any) -> dict[str, Any]:
        for e in self.kept:
            if e["id"] == gone_id:
                return e
        from .lights import LightError
        raise LightError("That isn't here any more")

    async def archive(self, gone_id: Any, archived: bool = True) -> None:
        """Into the Archive, or into the recycle bin. LightError: it wasn't deleted, or it couldn't be saved."""
        entry = self.get(gone_id)
        if entry["how"] != DELETED:
            from .lights import LightError
            raise LightError("That was only saved over, not deleted")
        before = self.kept
        now = {**{k: v for k, v in entry.items() if k != "archived"}, "at": int(time.time() * 1000), **({"archived": True} if archived else {})}
        self.kept = [*(e for e in before if e is not entry), now]
        try:
            await self._save()
        except Exception:
            self.kept = before
            raise

    async def forget(self, gone_id: str) -> None:
        self.kept = [e for e in self.kept if e["id"] != gone_id]
        await self._save()

    def shown(self) -> list[dict[str, Any]]:
        """What was deleted or archived, the last one first. What was only saved over isn't listed: that is for undoing it straight after."""
        return [{"id": e["id"], "kind": e["kind"], "at": e["at"], "thing": e["thing"].get("id"), "name": e["thing"].get("name"),
                 "project": e["thing"].get("project"), "state": "archived" if e.get("archived") else "deleted"} for e in reversed(self.kept) if e["how"] == DELETED]


def free_name(name: str, project: str, there: list[dict[str, Any]], most: int = 40) -> str:
    """The name, or with a number after it when there is one of that name for the project."""
    taken, out, n = {x["name"].casefold() for x in there if x["project"].casefold() == project.casefold()}, name, 1
    while out.casefold() in taken:
        n += 1
        end = f" ({n})"
        out = name[:most - len(end)].rstrip() + end
    return out
