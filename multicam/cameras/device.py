"""The camera of the phone or tablet Multicam runs on.

Only an app may use it there, so the app that Multicam came in (GORILLAGEAR Studio) opens it, and answers as a relay box does,
on the address in GORILLAGEAR_OWN_CAMERA. Turned on, this driver connects, and that is what opens the camera. Turned off, nothing
is connected and the camera is let go: see docs/own-camera.md.

A phone has more than one camera. Which side and which lens is kept with the camera here, so it opens as it was left.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from .base import CameraError
from .relay import RelayCamera

log = logging.getLogger(__name__)
CHOICES = ("lens", "lens_zoom")         # which side, then which lens of that side


def address() -> str:
    """Where this device's own camera answers, or "" where it has none that Multicam can use."""
    return os.environ.get("GORILLAGEAR_OWN_CAMERA", "").strip()


def device() -> str:
    return os.environ.get("GORILLAGEAR_DEVICE", "").strip() or "device"


def lenses() -> dict[str, list[str]]:
    """The cameras there are, as the app says: {"Back": ["0.5×", "1×"], "Front": []}. A side with one lens has nothing to list."""
    try:
        said = json.loads(os.environ.get("GORILLAGEAR_OWN_LENSES", "") or "{}")
        return {str(side): [str(lens) for lens in some] for side, some in said.items()}
    except (ValueError, TypeError, AttributeError):
        return {}


def fields() -> list[dict[str, Any]]:
    """What the "Add camera" screen asks about it."""
    there = lenses()
    return [{"key": "lens", "label": "Which camera", "type": "lens", "lenses": there}] if there else []


class DeviceCamera(RelayCamera):
    driver = "device"
    driver_label = "This device's own camera"
    _in_use: DeviceCamera | None = None         # the app opens one at a time

    def __init__(self, cam_id: str, name: str, options: dict[str, Any] | None = None) -> None:
        super().__init__(cam_id, name, options)
        self.no_answer = f"The camera of this {device()} doesn't answer. Close Studio and open it again"
        self._choosing: asyncio.Task[None] | None = None

    def _opening(self) -> str:
        return "Opening the camera"

    def _waiting(self, why: str) -> str:
        return why[:1].upper() + why[1:]

    async def _meet(self) -> None:
        """It needs no key to be sent updates: it is part of the app."""

    async def _run(self) -> None:
        self.options["host"] = address()        # the app's to say, each time it starts
        if not self.options["host"]:
            raise CameraError("Multicam isn't running on a phone or tablet whose camera it can use")
        other = DeviceCamera._in_use
        if other not in (None, self):
            raise CameraError(f"This {device()} can use one of its cameras at a time. Turn off {other.name}, or flip it there")
        DeviceCamera._in_use = self
        try:
            await super()._run()
        finally:
            if self._choosing:
                self._choosing.cancel()
                self._choosing = None
            DeviceCamera._in_use = None

    # ----- which side, and which lens

    def _choice(self, key: str) -> dict[str, Any] | None:
        return next((e for e in self.state.extra if e.get("key") == key), None)

    def _mirror(self, cam: dict[str, Any]) -> None:
        super()._mirror(cam)
        if self.state.connected and self._choosing is None:
            self._choosing = asyncio.ensure_future(self._open_as_left())

    async def _open_as_left(self) -> None:
        for key in CHOICES:
            want, now = self.options.get(key), self._choice(key)
            if not want or not now or now["value"] == want or want not in now["options"] or now.get("readonly"):
                continue
            try:
                await super().set_setting(key, want)
            except CameraError as e:
                log.warning("couldn't open the camera with %s: %s", want, e)

    async def set_setting(self, key: str, value: str) -> str | None:
        note = await super().set_setting(key, value)
        if key in CHOICES:
            for each in CHOICES:            # a flip changes the lenses too
                now = self._choice(each)
                if now:
                    self.options[each] = now["value"]
                else:
                    self.options.pop(each, None)
            if self.on_options_changed:
                self.on_options_changed()
        return note
