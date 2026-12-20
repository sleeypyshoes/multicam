"""Command line entry point.

    python -m multicam                       # use ./config.json (created if missing)
    python -m multicam --demo 4              # four simulated cameras, nothing saved
    python -m multicam --window              # desktop app: own window, closing it quits
    python -m multicam --config /etc/multicam/config.json --host 127.0.0.1 --port 8080
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .manager import CameraManager
from .server import make_app
from .lan import LanAccess
from .window import run_in_window, run_server


def main() -> None:
    ap = argparse.ArgumentParser(prog="multicam", description="Multicam live viewer")
    ap.add_argument("--config", type=Path, default=Path("config.json"), help="config file (JSON)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on (127.0.0.1 = only this device's screen)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--demo", type=int, metavar="N", default=0,
                    help="start with N simulated cameras and don't save changes")
    ap.add_argument("--window", action="store_true",
                    help="open the viewer in its own window; closing the window quits the app")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    # Started without a console (pythonw on Windows): log to a file next to the config.
    log_file = None
    if sys.stderr is None:
        args.config.parent.mkdir(parents=True, exist_ok=True)
        log_file = args.config.with_name("multicam.log")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        filename=log_file, filemode="w" if log_file else "a", encoding="utf-8" if log_file else None,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.demo:
        manager = CameraManager(None)
        manager.config["cameras"] = [
            {"id": f"sim{i}", "name": f"Camera {i + 1}", "driver": "simulated", "options": {"index": i}}
            for i in range(min(args.demo, 4))
        ]
        manager.load()
    else:
        args.config.parent.mkdir(parents=True, exist_ok=True)
        manager = CameraManager(args.config)
        manager.load()
        if not args.config.exists():
            manager.save()

    if not args.demo:
        from .updater import Updater

        manager.updater = Updater(manager.config, args.config.parent, port=args.port, emit=manager.emit)
    # Phones and tablets on the Wi-Fi (off by default, PIN protected): see lan.py
    lan = LanAccess(manager.config, manager.save, port=args.port,
                    listening_everywhere=args.host in ("0.0.0.0", "::", ""))
    app = make_app(manager, lan=lan)
    print(f"Multicam viewer running at http://{args.host}:{args.port}/")
    if args.window:
        run_in_window(app, args.host, args.port)
        return
    run_server(app, args.host, args.port)


if __name__ == "__main__":
    main()
