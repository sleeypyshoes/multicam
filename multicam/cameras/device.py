"""The camera of the phone or tablet Multicam runs on.

Only an app may use it there, so the app that Multicam came in (GORILLAGEAR Studio) opens it, and answers as a relay box does,
on the address in GORILLAGEAR_OWN_CAMERA. Turned on, this driver connects, and that is what opens the camera. Turned off, nothing
is connected and the camera is let go: see docs/own-camera.md.
"""

from __future__ import annotations

import os
from typing import Any

from .base import CameraError
from .relay import RelayCamera


def address() -> str:
    """Where this device's own camera answers, or "" where it has none that Multicam can use."""
    return os.environ.get("GORILLAGEAR_OWN_CAMERA", "").strip()


def device() -> str:
    return os.environ.get("GORILLAGEAR_DEVICE", "").strip() or "device"


class DeviceCamera(RelayCamera):
    driver = "device"
    driver_label = "This device's own camera"

    def __init__(self, cam_id: str, name: str, options: dict[str, Any] | None = None) -> None:
        super().__init__(cam_id, name, options)
        self.no_answer = f"The camera of this {device()} doesn't answer. Close Studio and open it again"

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
        await super()._run()
