"""Command line entry point.

    python -m multicam                       # use ./config.json (created if missing)
    python -m multicam --demo 4              # four simulated cameras, nothing saved
    python -m multicam --window              # desktop app: own window, closing it quits
    python -m multicam pin [--reset]         # the PIN for phones, without a screen (see lan.py)
    python -m multicam --fullscreen          # the same, starting full screen (F11 and Esc leave it)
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
from .signin import SignIns
from . import suite
from .suite import this_copy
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


def show_running_app(default_port: int, timeout: float = 30.0, fullscreen: bool | None = None) -> bool:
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
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/window/show", method="POST",
                                         data=b"{}" if fullscreen is None else json.dumps({"fullscreen": fullscreen}).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                if json.loads(r.read() or b"{}").get("shown"):
                    return True
        except Exception:   # still starting, or an older version without this
            pass
        time.sleep(0.5)
    return True   # it's there but not answering: don't start a second copy beside it


def show_running_elsewhere(port: int, fullscreen: bool | None) -> bool:
    """Not on Windows, there is no mutex: ask the port. True if Multicam is open there and its window is up: its own, or a
    new one where it runs as a service and has none."""
    import json
    import urllib.request

    def ask(path: str, data: dict | None = None) -> dict:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if data is None else json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
            return json.loads(r.read())
    try:
        if ask("/api/ping").get("app") != "multicam-viewer":
            return False
        if ask("/api/window/show", {} if fullscreen is None else {"fullscreen": fullscreen}).get("shown"):
            return True
    except (OSError, ValueError, AttributeError):
        return False
    from .window import show_service
    return show_service(f"http://127.0.0.1:{port}/", bool(fullscreen))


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

    def pictures():     # the cameras' two kinds of video, decoded as the app does it, colour and all
        from base64 import b64decode
        import av
        from .testclips import CLIPS
        from .vendor.camlink.video import VideoDecoder
        seen = {}
        for kind, units in CLIPS.items():
            codec = VideoDecoder._codec(kind)
            frames = [f for u in units for f in codec.decode(av.Packet(b64decode(u)))]
            image = frames[-1].to_image(width=96, height=54)
            seen[kind] = (len(frames), image.size, image.getpixel((48, 27)))
            r, g, b = seen[kind][2]
            if len(frames) != len(units) or not (r > g + 60 and g > b + 40):
                raise ValueError(f"{kind}: {seen[kind]}")
        return {**seen, "ffmpeg": av._core.library_meta["libavcodec"]["license"]}
    check("pictures", pictures)

    def webcams():      # can they be read here, and is a film whole that is made of pictures like theirs
        import tempfile
        import time
        import av
        from .cameras import webcam
        if sys.platform in webcam.SYSTEMS and not webcam.system():
            raise ValueError("the video library can't read webcams")
        there = [[d.name for d in some] for some in webcam.devices()] if webcam.system() else []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "film.mov"
            film = webcam.Film(path, webcam.Mode(1280, 720, 30.0), True, 0.0, lambda _error: None)
            for n in range(30):
                frame = av.VideoFrame(1280, 720, "yuvj422p")
                for plane, value in zip(frame.planes, (180, 90, 170)):
                    plane.update(bytes([value]) * plane.buffer_size)
                film.picture(frame, n / 30)
                sound = av.AudioFrame(format="s16", layout="mono", samples=1470)
                sound.planes[0].update(b"\x00\x10" * (sound.planes[0].buffer_size // 2))
                sound.sample_rate = 44100
                film.hear(sound, n / 30)
                time.sleep(0.02)
            film.stop(1.0)
            if not film.finished(60) or film.error:
                raise ValueError(film.error or "the film was never finished")
            with av.open(str(path)) as made:
                frames = list(made.decode(video=0))
                kind, color = made.streams.video[0].codec_context.name, frames[-1].to_image().getpixel((640, 360))
            with av.open(str(path)) as made:
                heard = sum(f.samples for f in made.decode(audio=0))
        if len(frames) != 30 or heard != 48000 or any(abs(a - b) > 8 for a, b in zip(color, (239, 163, 113))):
            raise ValueError(f"{len(frames)} pictures, {heard} samples, {color}")
        return {"there": there, "film": kind, "encoder": webcam.encoder(1280, 720, webcam.exact_rate(30.0))[0]}
    check("webcams", webcams)
    check("bleak", lambda: __import__("bleak").__name__)

    def bleak_backend():
        if sys.platform == "win32":
            import bleak.backends.winrt.scanner  # noqa: F401
            import bleak.backends.winrt.client  # noqa: F401
        elif sys.platform == "darwin":
            import bleak.backends.corebluetooth.client  # noqa: F401
            import bleak.backends.corebluetooth.scanner  # noqa: F401
        from bleak import BleakScanner
        return BleakScanner.__name__
    check("bleak backend", bleak_backend)

    def lights():      # its keys are made with a compiled part, which a build can leave out
        from .vendor.meshlight import crypto, mesh_client  # noqa: F401
        return crypto.s1(b"test").hex()[:8]
    check("lights", lights)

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


def pin_command(argv: list[str]) -> int:
    """``python -m multicam pin [--reset]``: show or change the PIN phones sign in with, on a computer
    without a screen (over SSH). Asks the running app, which knows best; else reads its config file."""
    import json
    import urllib.error
    import urllib.request

    ap = argparse.ArgumentParser(prog="multicam pin", description="Show the PIN for phones and tablets")
    ap.add_argument("--reset", action="store_true", help="make a new one; phones already signed in need it")
    ap.add_argument("--on", action="store_true", help="turn phone access on first, if it is off")
    need = ap.add_mutually_exclusive_group()
    need.add_argument("--not-needed", dest="needed", action="store_const", const=False,
                      help="anyone on the same network gets in without a PIN, to the suite's other apps here too")
    need.add_argument("--needed", action="store_const", const=True, help="a device needs the PIN again")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--config", type=Path, help="config file, for when the app isn't running")
    args = ap.parse_args(argv)
    change = {**({"new_pin": True} if args.reset else {}), **({"enabled": True} if args.on else {}),
              **({"needed": args.needed} if args.needed is not None else {})}
    places = [args.config] if args.config else [Path.home() / ".config/multicam/config.json", HOME / "config.json"]
    headers = {"Content-Type": "application/json"}
    for path in places:        # needed when trust_localhost is off (lan.py)
        try:
            headers["X-Multicam-Host-Key"] = path.with_name("host.key").read_text(encoding="ascii").strip()
            break
        except (OSError, ValueError):
            continue
    ask = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy
    req = urllib.request.Request(f"http://127.0.0.1:{args.port}/api/lan", method="POST" if change else "GET",
                                 data=json.dumps(change).encode() if change else None,
                                 headers=headers)
    try:
        with ask.open(req, timeout=8) as r:
            lan = json.loads(r.read())
        if not lan.get("enabled"):
            print("Phones and tablets are turned off, so there is no PIN to use. Add --on to turn them on.")
            return 1
        print(f"PIN: {lan['pin']}" + ("  (new: phones already signed in need it)" if args.reset else ""))
        if lan.get("needed") is False:
            print("It isn't needed now: anyone on the same network gets in. Add --needed to change that.")
        for url in lan.get("urls") or []:
            print(f"Open: {url}")
        return 0
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            print("Multicam wants its host key (trust_localhost is off): run this as its user, with the right --config.")
            return 1
        print(f"Something else, or an older version, answers on port {args.port} ({exc.code}).")
        return 1
    except (OSError, ValueError, KeyError):
        pass
    if change:
        print("Multicam isn't running, so nothing was changed. Start it, then try again.")
        return 1
    for path in places:
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        pin = SignIns(suite.shared_folder()).pin() or config.get("lan_pin")
        if config.get("lan_access") and pin:
            print(f"PIN: {pin}  (multicam isn't running)")
            return 0
    print("Multicam isn't running, and no PIN was found in " + " or ".join(map(str, places)))
    return 1


def sign_in_folder(args) -> Path | None:
    """Where the PIN and the devices are: shared with the suite, but not by a demo or a second copy beside the real one."""
    if args.demo:
        return None
    own = os.environ.get("MULTICAM_INSTANCE") and not os.environ.get("GORILLAGEAR_STUDIO_DIR")
    return args.config.resolve().parent if own else suite.shared_folder()


def main() -> None:
    if sys.argv[1:2] == ["pin"]:
        sys.exit(pin_command(sys.argv[2:]))
    ap = argparse.ArgumentParser(prog="multicam", description="Multicam live viewer")
    ap.add_argument("--config", type=Path, default=HOME / "config.json" if FROZEN else Path("config.json"),
                    help="config file (JSON)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on (127.0.0.1 = only this device's screen)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--demo", type=int, metavar="N", default=0,
                    help="start with N simulated cameras and don't save changes")
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--window", action="store_true",
                     help="open the viewer in its own window, not full screen; closing the window quits the app")
    how.add_argument("--fullscreen", action="store_true", help="open that window full screen")
    ap.add_argument("--uninstalled", action="store_true", help=argparse.SUPPRESS)   # the uninstaller asks
    ap.add_argument("--no-window", action="store_true", help="the installed app: serve without opening a window")
    ap.add_argument("--selftest", type=Path, metavar="FILE", help=argparse.SUPPRESS)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest(args.selftest))
    if args.uninstalled:
        here = this_copy()
        if here:
            here.uninstalled()
        return
    if FROZEN and sys.platform == "win32" and not (WEB_DIR / "index.html").is_file():
        repair_install()
        return
    fullscreen = True if args.fullscreen else False if args.window else None   # None: not said
    if args.fullscreen or (FROZEN and not args.no_window):
        args.window = True
    if args.window:
        # Opened again while it's running (or still starting): bring that window up instead
        while not hold_mutex():
            if show_running_app(args.port, fullscreen=fullscreen):
                return
        if sys.platform != "win32" and not args.demo and show_running_elsewhere(args.port, fullscreen):
            return

    # Started without a console (pythonw on Windows): log to a file next to the config.
    log_file = None
    if sys.stderr is None or (FROZEN and sys.platform == "darwin"):      # a Mac app's goes nowhere, but is there
        args.config.parent.mkdir(parents=True, exist_ok=True)
        log_file = args.config.with_name("multicam.log")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        filename=log_file, filemode="w" if log_file else "a", encoding="utf-8" if log_file else None,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.demo:
        manager = CameraManager(None)
        manager.config["cameras"] = [
            {"id": f"sim{i}", "name": f"Camera {i + 1}", "driver": "simulated", "options": {"index": i}}
            for i in range(args.demo)
        ]
        manager.load()
    else:
        SignIns(sign_in_folder(args)).begin(Path.home(), args.config)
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
                    listening_everywhere=args.host in ("0.0.0.0", "::", ""),
                    key_path=None if args.demo else args.config.parent / "host.key", signins=SignIns(sign_in_folder(args)))
    app = make_app(manager, lan=lan)
    app["start_fullscreen"] = args.fullscreen
    app["presence"] = None if args.demo else this_copy()
    print(f"Multicam viewer running at http://{args.host}:{args.port}/")
    if args.window:
        run_in_window(app, args.host, args.port)
        return
    run_server(app, args.host, args.port)


if __name__ == "__main__":
    main()
