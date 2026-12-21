"""Relay box entry point: serve ONE USB camera to monitors on the network.

Run this on a Pi Zero plugged into the camera (see docs/relay-box.md):

    python -m multicam.relay                      # USB camera via gphoto2
    python -m multicam.relay --simulate           # test pattern, no camera needed
    python -m multicam.relay --name "A7 III" --port 8080

Then on the monitor: Cameras > Add > "Relay box", host = this box's name or IP
(e.g. camrelay1.local). You can also open http://<box>:8080/ in any browser to
check the camera without the monitor.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import socket
from pathlib import Path

from aiohttp import web

from . import __version__, selfupdate

APP_DIR = Path(__file__).resolve().parent.parent
TRIAL_OK_AFTER = 30   # seconds a new version must run before it's kept
POWER_EVERY = 5.0     # seconds between reads of the box's own power


async def watch_power(manager, power) -> None:
    """Put the box's own power on its camera, for the monitor and this box's page (see boxpower.py)."""
    while True:
        try:
            info = await asyncio.to_thread(power.read)
        except Exception:  # noqa: BLE001 - power readings are a nice-to-have
            logging.getLogger(__name__).exception("box power read failed")
            info = None
        for cam in manager.cameras:
            if cam.state.box_power != info:
                cam.state.box_power = info
                cam.notify()
        await asyncio.sleep(POWER_EVERY)


def main() -> None:
    # First, before anything that a broken update could break: after an update that keeps failing,
    # go back to the previous version (see selfupdate.box_trial_start).
    state_file = selfupdate.box_state_file()
    selfupdate.box_trial_start(state_file, APP_DIR)

    from .cameras.preview import default_settings_file
    from .manager import CameraManager
    from .server import make_app

    ap = argparse.ArgumentParser(prog="multicam.relay", description="Multicam relay box")
    ap.add_argument("--name", default=None, help="camera name (default: this box's hostname)")
    ap.add_argument("--host", default="0.0.0.0", help="address to listen on (0.0.0.0 = whole network)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--fps", type=float, default=30, help="live view frame-rate limit")
    ap.add_argument("--simulate", action="store_true", help="use a test pattern instead of a USB camera")
    ap.add_argument("--settings", default=None,
                    help="where this box keeps its settings (default ~/.config/multicam-relay/settings.json)")
    ap.add_argument("--ups-mah", type=float, default=None,
                    help="capacity of the box's battery in mAh, for its time left (default 1000, Waveshare UPS HAT (C))")
    ap.add_argument("--ups-shunt", type=float, default=None,
                    help="the INA219 power monitor's shunt resistor in ohms (default 0.1; UPS HAT (A)/(B): 0.01)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    name = args.name or socket.gethostname()
    manager = CameraManager(None)  # nothing to save: the box always serves its one camera
    settings = args.settings or str(default_settings_file())
    if args.simulate:
        cam = {"id": "usb", "name": name, "driver": "simulated",
               "options": {"index": 1, "width": 640, "height": 424, "fps": min(args.fps, 15),
                           "settings_file": settings}}
    else:
        cam = {"id": "usb", "name": name, "driver": "gphoto2_usb", "options": {"fps": args.fps, "settings_file": settings}}
    manager.config["cameras"] = [cam]
    manager.load()

    app = make_app(manager, box={"app_dir": str(APP_DIR), "state_file": state_file})

    from .boxpower import DEFAULT_CAPACITY_MAH, DEFAULT_SHUNT_OHMS, BoxPower

    power = BoxPower(capacity_mah=args.ups_mah or DEFAULT_CAPACITY_MAH, shunt_ohms=args.ups_shunt or DEFAULT_SHUNT_OHMS)

    async def keep_after_a_while(_app):
        async def later():
            await asyncio.sleep(TRIAL_OK_AFTER)
            selfupdate.box_trial_ok(state_file)
        _app["trial"] = asyncio.create_task(later())
        _app["power"] = asyncio.create_task(watch_power(manager, power))

    app.on_startup.append(keep_after_a_while)
    print(f"Relay box '{name}' (v{__version__}) serving on http://{args.host}:{args.port}/")
    web.run_app(app, host=args.host, port=args.port, print=None, shutdown_timeout=1)


if __name__ == "__main__":
    main()
