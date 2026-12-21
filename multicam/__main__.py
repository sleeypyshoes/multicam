"""Command line entry point.

    python -m multicam                       # use ./config.json (created if missing)
    python -m multicam --demo 4              # four simulated cameras, nothing saved
    python -m multicam --window              # desktop app: own window, closing it quits
    python -m multicam --config /etc/multicam/config.json --host 127.0.0.1 --port 8080

The installed Windows app ("Multicam Viewer.exe", see packaging/) runs this with
--window and %USERPROFILE%\\.multicam\\config.json unless told otherwise.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from .manager import CameraManager
from .server import WEB_DIR, make_app
from .lan import LanAccess
from .window import run_in_window, run_server

FROZEN = bool(getattr(sys, "frozen", False))
HOME = Path.home() / ".multicam"
# The installer waits while this exists (packaging/multicam.iss), so it never replaces a running app
# (MULTICAM_INSTANCE: a separate copy for testing beside the real one)
MUTEX_NAME = "MulticamViewerRunning" + os.environ.get("MULTICAM_INSTANCE", "")
_mutex = None


def hold_mutex() -> bool:
    """Hold the app's mutex. False if another copy of the app already holds it."""
    global _mutex
    if sys.platform != "win32" or _mutex is not None:
        return True
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183 and handle:   # ERROR_ALREADY_EXISTS
        k32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _mutex = handle
    return True


def _mutex_exists() -> bool:
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.restype = ctypes.c_void_p
    handle = k32.OpenMutexW(0x00100000, False, MUTEX_NAME)   # SYNCHRONIZE
    if not handle:
        return False
    k32.CloseHandle(ctypes.c_void_p(handle))
    return True


def show_running_app(default_port: int, timeout: float = 30.0) -> bool:
    """Another copy of the app holds the mutex: bring its window up. True if it did, False once
    that copy has quit (it may have been closing), so this one should start as usual."""
    import json
    import time
    import urllib.request

    from .window import read_running

    try:   # let the running app put its window in front of this one
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
    except (OSError, AttributeError):
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _mutex_exists():
            return False
        port = (read_running() or {}).get("port") or default_port
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/window/show", data=b"", method="POST")
            with urllib.request.urlopen(req, timeout=5) as r:
                if json.loads(r.read() or b"{}").get("shown"):
                    return True
        except Exception:   # still starting, or an older version without this
            pass
        time.sleep(0.5)
    return True   # it's there but not answering: don't start a second copy beside it


def repair_install() -> None:
    """The installed app's own files are incomplete (an update stopped halfway, as v0.9.8's could):
    say so and run the last downloaded installer again, or open the download page."""
    import ctypes
    import subprocess
    import webbrowser

    setups = sorted((HOME / "update").glob("MulticamViewer-Setup-*.exe"), key=lambda p: p.stat().st_mtime)
    if setups:
        msg = ("Some of Multicam Viewer's files are missing, most likely because an update didn't finish.\n\n"
               "Press OK to install it again. Your cameras and settings are kept.")
    else:
        msg = ("Some of Multicam Viewer's files are missing, most likely because an update didn't finish.\n\n"
               "Press OK to open the download page, then run the Setup file. Your cameras and settings are kept.")
    if ctypes.windll.user32.MessageBoxW(None, msg, "Multicam Viewer", 0x41) != 1:   # MB_OKCANCEL|ICONINFO
        return
    if setups:
        subprocess.Popen([str(setups[-1]), "/SILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/NORESTART"],
                         close_fds=True)
    else:
        webbrowser.open("https://github.com/sleeypyshoes/multicam/releases/latest")


def selftest(out: Path) -> int:
    """Check that everything the app needs loads (used on the packaged exe, which has no console)."""
    import json
    import traceback

    result: dict = {"ok": True, "frozen": FROZEN, "python": sys.version.split()[0], "checks": {}}

    def check(name, fn):
        try:
            result["checks"][name] = fn() or "ok"
        except Exception:  # noqa: BLE001
            result["ok"] = False
            result["checks"][name] = "FAILED: " + traceback.format_exc(limit=3)

    from . import __version__
    result["version"] = __version__
    check("aiohttp", lambda: __import__("aiohttp").__version__)
    check("pillow", lambda: __import__("PIL").__version__)
    check("av", lambda: (__import__("av").__version__, __import__("av").codec.Codec("h264", "r").name))
    check("bleak", lambda: __import__("bleak").__name__)

    def bleak_backend():
        if sys.platform == "win32":
            import bleak.backends.winrt.scanner  # noqa: F401
            import bleak.backends.winrt.client  # noqa: F401
        from bleak import BleakScanner
        return BleakScanner.__name__
    check("bleak backend", bleak_backend)

    def drivers():
        from .cameras import DRIVERS
        return sorted(DRIVERS)
    check("drivers", drivers)
    if sys.platform == "win32":   # the app's own window (multicam/window.py)
        def window_check():
            from .window import load_webview, webview2_installed
            import clr  # noqa: F401  (pythonnet, which pywebview's window needs)
            import webview.platforms.winforms  # noqa: F401
            return {"pywebview": __import__("webview").__name__, "webview2 runtime": webview2_installed(),
                    "used": load_webview() is not None}
        check("window", window_check)
    check("camlink", lambda: __import__("multicam.vendor.camlink", fromlist=["x"]).__name__)

    def web():
        from .server import WEB_DIR
        missing = [n for n in ("index.html", "app.js", "style.css", "icon-192.png") if not (WEB_DIR / n).is_file()]
        if missing:
            raise FileNotFoundError(f"{WEB_DIR}: {missing}")
        return str(WEB_DIR)
    check("web files", web)

    def release_zip():
        from .server import own_release_zip
        from . import selfupdate
        v = selfupdate.zip_version(own_release_zip())
        if v != __version__:
            raise ValueError(f"bundled release is v{v}")
        return v
    check("relay box update zip", release_zip)

    def server():
        from .manager import CameraManager
        from .server import make_app
        make_app(CameraManager(None))
        return "ok"
    check("server", server)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


def main() -> None:
    ap = argparse.ArgumentParser(prog="multicam", description="Multicam live viewer")
    ap.add_argument("--config", type=Path, default=HOME / "config.json" if FROZEN else Path("config.json"),
                    help="config file (JSON)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on (127.0.0.1 = only this device's screen)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--demo", type=int, metavar="N", default=0,
                    help="start with N simulated cameras and don't save changes")
    ap.add_argument("--window", action="store_true",
                    help="open the viewer in its own window; closing the window quits the app")
    ap.add_argument("--no-window", action="store_true", help="the installed app: serve without opening a window")
    ap.add_argument("--selftest", type=Path, metavar="FILE", help=argparse.SUPPRESS)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest(args.selftest))
    if FROZEN and sys.platform == "win32" and not (WEB_DIR / "index.html").is_file():
        repair_install()
        return
    if FROZEN and not args.no_window:
        args.window = True
    if args.window:
        # Opened again while it's running (or still starting): bring that window up instead
        while not hold_mutex():
            if show_running_app(args.port):
                return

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
