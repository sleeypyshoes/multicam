#!/usr/bin/env python3
"""Install the built Setup exe into a temporary folder and check the result (the release workflow
runs this after build-windows.py, so a broken installer is never published).

    python scripts/test-installer.py dist/MulticamViewer-Setup-X.exe [an older Setup exe]

1. a fresh install has the app's own files (multicam/web and the rest) and passes its self-test
2. installing again while that copy is running (as an update from inside the app does) ends the
   running copy and still leaves a complete app: v0.9.8's update deleted the old files, then found
   the exe in use and stopped, so the app couldn't start any more
3. the uninstaller runs

With an older Setup, step 1 is done again first: that version, then the new one over it while it runs. None of the
old version's libraries may stay behind.

Uses a temporary install folder and home folder, so it doesn't touch an installed Multicam.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

APP_EXE = "Multicam Viewer.exe"
NEEDED = [
    APP_EXE,
    "_internal/multicam/web/index.html",
    "_internal/multicam/web/app.js",
    "_internal/multicam/web/style.css",
    "_internal/multicam/web/pad.js",
    "_internal/multicam/web/icon-192.png",
    "_internal/multicam/vendor/camlink/LICENSE",
    "_internal/LICENSE",
    "_internal/THIRD-PARTY-NOTICES.txt",
]
GPL = ("x264", "x265")


def fail(msg: str) -> None:
    sys.exit(f"INSTALLER TEST FAILED: {msg}")


def run_setup(setup: Path, app: Path, log: Path, env: dict) -> None:
    rc = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/NORESTART",
                         "/NOLAUNCH=1", f"/DIR={app}", f"/LOG={log}"], env=env, timeout=600).returncode
    if rc != 0:
        print(log.read_text(encoding="utf-8", errors="replace") if log.is_file() else "(no log)")
        fail(f"Setup exited with {rc}")


def check_app(app: Path, env: dict, tmp: Path) -> None:
    missing = [n for n in NEEDED if not (app / n).is_file()]
    if missing:
        fail(f"missing from the install: {missing}")
    if (app / "_internal.old").exists():
        fail("the previous version's files were left behind (_internal.old)")
    left = [p.name for p in app.rglob("*") if p.is_file() and any(g in p.name.lower() for g in GPL)]
    if left:
        fail(f"GPL libraries in the install: {left}")
    out = tmp / "selftest.json"
    out.unlink(missing_ok=True)
    rc = subprocess.run([str(app / APP_EXE), "--selftest", str(out)], env=env, timeout=120).returncode
    result = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {"ok": False}
    if rc != 0 or not result.get("ok"):
        print(json.dumps(result, indent=2))
        fail("the installed app failed its self-test")


def start_app(app: Path, env: dict, port: int) -> subprocess.Popen:
    proc = subprocess.Popen([str(app / APP_EXE), "--no-window", "--demo", "1", "--port", str(port)], env=env)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read()
            return proc
        except Exception:
            if proc.poll() is not None:
                fail(f"the installed app quit at start ({proc.returncode})")
            time.sleep(1)
    proc.kill()
    fail("the installed app never answered")


def quiet_time(app: Path, env: dict, port: int, home: Path) -> None:
    """Open the app with its window, and say how long it left anyone who asked without an answer. Loading .NET with the
    server already listening made that 4 to 6 seconds. Only said, not failed on: these machines are uneven."""
    proc = subprocess.Popen([str(app / APP_EXE), "--window", "--demo", "1", "--port", str(port)], env=env)
    began, first, last, longest = time.monotonic(), None, 0.0, 0.0
    while time.monotonic() - (first or began) < (20 if first else 60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=30).read()
            now = time.monotonic()
            if first:
                longest = max(longest, now - last)
            first, last = first or now, now
        except Exception:
            if proc.poll() is not None:
                fail(f"the app quit as its window opened ({proc.returncode})")
        time.sleep(0.05)
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    proc.wait(timeout=30)
    if not first:
        fail("the app with its window never answered")
    log = home / ".multicam" / "multicam.log"
    own = log.is_file() and "full screen follows the page" in log.read_text(encoding="utf-8", errors="replace")
    print(f"first answer after {first - began:.1f} s, longest wait after that {longest:.1f} s, "
          f"{'its own window' if own else 'NOT its own window'}")
    time.sleep(3)     # the window's helpers let go of their files


def setup_over(setup: Path, app: Path, log: Path, env: dict, port: int) -> None:
    """Start the installed app, then run Setup over it, as an update from inside the app does."""
    proc = start_app(app, env, port)
    run_setup(setup, app, log, env)
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        fail("Setup finished but the old app was still running")


def main() -> None:
    setup = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="mcv-install-", ignore_cleanup_errors=True) as t:
        tmp = Path(t)
        app = tmp / "app"
        home = tmp / "home"
        home.mkdir()
        env = {**os.environ, "USERPROFILE": str(home), "MULTICAM_INSTANCE": "-installtest"}

        if len(sys.argv) > 2:
            print("== an older version, and the new one over it")
            older = tmp / "older"
            run_setup(Path(sys.argv[2]).resolve(), older, tmp / "older1.log", env)
            setup_over(setup, older, tmp / "older2.log", env, 18766)
            check_app(older, env, tmp)
            subprocess.run([str(older / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], env=env, timeout=300)
            time.sleep(5)

        print("== fresh install")
        run_setup(setup, app, tmp / "setup1.log", env)
        check_app(app, env, tmp)

        print("== open with its window")
        quiet_time(app, env, 18767, home)

        print("== install again over the running app")
        setup_over(setup, app, tmp / "setup2.log", env, 18765)
        check_app(app, env, tmp)

        print("== uninstall")
        subprocess.run([str(app / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                       env=env, timeout=300)
        for _ in range(30):   # the uninstaller hands over to a copy of itself and returns at once
            if not (app / APP_EXE).exists():
                break
            time.sleep(1)
        else:
            fail("the uninstaller left the app behind")
    print("installer test passed")


if __name__ == "__main__":
    main()
