"""A made-up iPad with its own cameras: the Studio app's side of docs/own-camera.md, played by a test picture.

    python tests/fake_phone.py 8094        Multicam as on that iPad, on this port, with the camera turned on
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from aiohttp import web  # noqa: E402

from multicam.cameras import DRIVERS, CameraError  # noqa: E402
from multicam.cameras.base import extra_setting  # noqa: E402
from multicam.cameras.simulated import SimulatedCamera  # noqa: E402
from multicam.manager import CameraManager  # noqa: E402
from multicam.server import make_app  # noqa: E402

LENSES = {"Front": [], "Back": ["0.5×", "1×", "3×"]}


class PhoneCamera(SimulatedCamera):
    """Opens at the front. The back has three lenses, which can be changed while it records; the side can't."""
    driver = "fake_phone"
    side, zoom = "Front", "1×"

    def notify(self) -> None:
        busy = self.state.recording
        self.state.extra = [extra_setting("lens", "Camera", "Image", value=self.side, options=list(LENSES), readonly=busy,
                                          hint="Stop recording to change camera" if busy else None)]
        if LENSES[self.side]:
            self.state.extra.append(extra_setting("lens_zoom", "Lens", "Image", value=self.zoom, options=LENSES[self.side]))
        super().notify()

    async def set_setting(self, key: str, value: str) -> str | None:
        if key == "lens":
            if self.state.recording:
                raise CameraError("Stop recording first")
            self.side, self.zoom = value, "1×"
        elif key == "lens_zoom":
            if value not in LENSES[self.side]:
                raise CameraError("This side has no such lens")
            self.zoom = value
        else:
            return await super().set_setting(key, value)
        self.notify()


DRIVERS[PhoneCamera.driver] = PhoneCamera


async def app(port: int) -> tuple[CameraManager, web.AppRunner]:
    manager = CameraManager(None)
    manager.config["cameras"] = [{"id": "own", "name": "iPad", "driver": "fake_phone", "options": {"width": 720, "height": 1280}}]
    manager.load()
    runner = web.AppRunner(make_app(manager))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return manager, runner


async def main(port: int) -> None:
    os.environ.update(GORILLAGEAR_OWN_CAMERA=f"127.0.0.1:{port + 1}", GORILLAGEAR_DEVICE="iPad", GORILLAGEAR_OWN_LENSES=json.dumps(LENSES))
    _own, _runner = await app(port + 1)
    manager = CameraManager(Path(tempfile.mkdtemp()) / "config.json")
    manager.load()
    await manager.set_enabled(manager.cameras[0].id, True)
    runner = web.AppRunner(make_app(manager))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"http://127.0.0.1:{port}", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8094))
