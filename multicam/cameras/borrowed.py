"""A camera of another device with Studio on it: an iPad's own, a laptop's webcam, or any camera in the Multicam there.

The other Multicam (lending.py) answers for it as a relay box does. What the two say goes through Studio on this computer and Studio on the
other device, which know each other and are signed in there, so no address and no sign-in is kept here: only which machine and which camera.
Somebody at the other device has to press Allow once. See docs/lending.md.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote

import aiohttp

from .. import suite
from .base import CameraError
from .relay import RelayCamera

if TYPE_CHECKING:
    from ..borrowed_clips import BorrowedClips

log = logging.getLogger(__name__)

ASK_EVERY = 2.0
NO_STUDIO = "Open Studio on this machine to use the cameras of your other devices"


def the(name: str) -> str:
    """How to speak of a machine: "the iPad", but "Desktop"."""
    return f"the {name}" if name in ("iPad", "iPhone", "Pi", "Android tablet", "Android phone") else name or "the other device"


async def way(machine: str, name: str) -> tuple[str, dict[str, str]]:
    """Where the cameras of a machine are asked for, and what to send along. Raises CameraError without Studio here."""
    port = (await suite.studio()).get("port")
    if not port:
        raise CameraError(NO_STUDIO)
    return f"http://127.0.0.1:{port}/api/borrow/{quote(machine, safe='')}", {"X-Studio-Borrow": "1", "X-Studio-Machine": quote(name)}


async def ask(session: aiohttp.ClientSession, method: str, url: str, name: str, body: Any = None, wait: float = 45) -> tuple[int, dict[str, Any], Any]:
    """(status, what it said, its headers). Raises CameraError, in words for a person, if there was no understandable answer."""
    try:
        async with session.request(method, url, json=body, timeout=aiohttp.ClientTimeout(total=wait), allow_redirects=False) as r:
            try:
                said = await r.json(content_type=None)
            except ValueError:
                said = None
            if not isinstance(said, dict):
                raise CameraError(f"Update Studio on {the(name)} to use its cameras" if r.status in (404, 405) else f"{the(name)[:1].upper() + the(name)[1:]} didn't answer")
            if said.get("needs_pin"):
                raise CameraError(f"{the(name)[:1].upper() + the(name)[1:]} has to let this machine in first. On Studio's Home, add it again")
            return r.status, said, r.headers
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise CameraError(f"{the(name)[:1].upper() + the(name)[1:]} isn't answering. Open Studio on it to use its cameras") from exc


class BorrowedCamera(RelayCamera):
    driver = "borrowed"
    driver_label = "On another device"

    def __init__(self, cam_id: str, name: str, options: dict[str, Any] | None = None) -> None:
        super().__init__(cam_id, name, options)
        self._filming = False
        self._call_it()
        self.first = False              # somebody has just added it or turned it on: the other device may ask its question
        self.clips: BorrowedClips | None = None

    def _call_it(self) -> None:
        self.box = the(self.machine)[:1].upper() + the(self.machine)[1:]
        self.no_answer = f"{self.box} isn't connected"
        self.lost = f"Lost the connection to {the(self.machine)}"

    @property
    def machine(self) -> str:
        return str(self.options.get("machine_name") or "")

    def _opening(self) -> str:
        return f"Connecting to {the(self.machine)}"

    def _waiting(self, why: str) -> str:
        return f"On {the(self.machine)}: {why}"

    async def _meet(self) -> None:
        """The two Studios know each other already."""

    async def _run(self) -> None:
        if not self.options.get("machine") or not self.options.get("camera"):
            raise CameraError("Take this camera off the list and add it again")
        self.state.note = self._opening()
        self.notify()
        root, self.headers = await way(self.options["machine"], self.machine)
        ident, films = await self._take(root)
        self.options["host"], self.options["camera_id"] = f"{root}/cam/{quote(ident, safe='')}", ident
        self.first = False
        if self.clips:
            self.clips.knows(self, ident, films)
        try:
            await super()._run()
        finally:
            if self.clips and films:
                self.clips.look(self.id)

    async def _take(self, root: str) -> tuple[str, bool]:
        """Asks for the camera until somebody there said yes or no."""
        async with aiohttp.ClientSession(headers=self.headers) as session:
            while True:
                status, said, heads = await ask(session, "POST", f"{root}/take", self.machine, {"camera": self.options["camera"], "ask": self.first, "first": self.first})
                if (called := unquote(heads.get("X-Studio-Called", ""))[:60]) and called != self.machine:
                    self.options["machine_name"] = called       # somebody gave it another name
                    self._call_it()
                    self._options_changed()
                if status == 200 and said.get("id"):
                    return str(said["id"]), bool(said.get("films"))
                if said.get("state") == "asking" or (said.get("state") == "" and self.first):
                    self.state.note = f"Press Allow on {the(self.machine)}"
                    self.notify()
                    await asyncio.sleep(ASK_EVERY)
                    continue
                was_first, self.first = self.first, False
                if "state" in said:
                    raise CameraError(f"Somebody pressed Not now on {the(self.machine)}. Turn this camera off and on to ask again" if said["state"] == "no"
                                      else f"{self.box} hasn't allowed this yet. Turn this camera off and on to ask")
                self.first = was_first
                raise CameraError(str(said.get("error") or "").rstrip(".") or f"{self.box} didn't say why it can't")

    def _mirror(self, cam: dict[str, Any]) -> None:
        # Where the films are there is of no use here, and neither is the version of a box
        state = {**cam.get("state", {})}
        state["extra"] = [e for e in state.get("extra") or [] if e.get("key") != "films"]
        super()._mirror({**cam, "state": state})
        self.state.box_version = None
        self._film_ended()

    async def set_recording(self, recording: bool) -> None:
        await super().set_recording(recording)
        self._film_ended()

    def _film_ended(self) -> None:
        """Looks for the film once a recording is over. The answer to Stop and what the camera says of itself come in either order."""
        was, self._filming = self._filming, bool(self.state.recording)
        if was and not self._filming and self.clips:
            self.clips.look(self.id)

    def secret_options(self) -> set[str]:
        return super().secret_options() | {"host"}
