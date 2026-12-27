#!/usr/bin/env python3
"""Build the Mac app and its disk image (what the GitHub release workflow runs, on an Apple and on an Intel Mac).

    python scripts/build-mac.py

Before it, scripts/build-video.py, and pip install dist/video/av-*.whl. It makes dist/Multicam-X-mac-apple.dmg or
Multicam-X-mac-intel.dmg (+ .sha256), after the app has passed its self-test and answered from inside that image. Like the
Windows app it is refused if it holds anything of Sony's or any GPL code. It isn't signed by Apple: the README says how to
open it the first time.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import third_party

ROOT = Path(__file__).resolve().parents[1]
DIST, BUILD = ROOT / "dist", ROOT / "build"
APP_NAME = "Multicam Viewer"
SONY = re.compile(r"(crsdk|cameraremotesdk|cr_core|monitor_protocol|multicam-crsdk-bridge)", re.I)


def run(*command, **more) -> None:
    subprocess.run([str(c) for c in command], check=True, **more)


def disk_image(*command: object, force: str = "") -> None:
    """hdiutil, asked again for a while: the Mac itself may be busy with the image ("Resource busy", "temporarily unavailable")."""
    for wait in (2, 5, 10, 20, 30):
        if not subprocess.run(["hdiutil", *map(str, command)], check=False).returncode:
            return
        time.sleep(wait)
    run("hdiutil", *command, *([force] if force else []))


def make_icon() -> None:
    """An .icns has the sizes below, each at twice its size too."""
    from PIL import Image

    BUILD.mkdir(exist_ok=True)
    picture = Image.open(ROOT / "multicam/web/icon-512.png").convert("RGBA")
    picture.save(BUILD / "multicam.icns")


def selftest(program: Path, version: str) -> None:
    out = BUILD / "selftest.json"
    out.unlink(missing_ok=True)
    code = subprocess.run([str(program), "--selftest", str(out)], timeout=180).returncode
    result = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {"ok": False, "checks": "no output"}
    print(json.dumps(result, indent=2))
    if code or not result["ok"] or result["version"] != version:
        sys.exit("The packaged app failed its self-test")


def answers(program: Path, version: str) -> None:
    """Started as a person's own, with a home folder of its own: it serves its page."""
    with tempfile.TemporaryDirectory() as home:
        running = subprocess.Popen([str(program), "--no-window", "--port", "8971"], env={**os.environ, "HOME": home})
        try:
            for _ in range(60):
                time.sleep(1)
                try:
                    with urllib.request.urlopen("http://127.0.0.1:8971/api/ping", timeout=3) as r:
                        said = json.loads(r.read())
                    break
                except OSError:
                    continue
            else:
                sys.exit("The app didn't answer")
            if said["app"] != "multicam-viewer" or said["version"] != version:
                sys.exit(f"The app answered {said}")
            with urllib.request.urlopen("http://127.0.0.1:8971/", timeout=5) as r:
                if b"Multicam" not in r.read():
                    sys.exit("The app didn't serve its page")
        finally:
            running.terminate()
            running.wait(20)


def main() -> None:
    if sys.platform != "darwin":
        sys.exit("Build the Mac app on a Mac")
    version = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "multicam/__init__.py").read_text(encoding="utf-8"))[1]
    DIST.mkdir(exist_ok=True)
    run(sys.executable, ROOT / "scripts/make-release.py", cwd=ROOT)
    make_icon()

    print("== PyInstaller", flush=True)
    folder, app = DIST / APP_NAME, DIST / f"{APP_NAME}.app"
    for old in (folder, app):
        shutil.rmtree(old, ignore_errors=True)
    with tempfile.TemporaryDirectory() as tmp:
        bundled = Path(tmp) / "multicam-viewer.zip"
        shutil.copyfile(DIST / f"multicam-viewer-v{version}.zip", bundled)
        run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", DIST, "--workpath", BUILD / "pyinstaller",
            ROOT / "packaging/multicam.spec", cwd=ROOT, env={**os.environ, "MULTICAM_RELEASE_ZIP": str(bundled), "MULTICAM_VERSION": version})
    if sony := [p.name for p in app.rglob("*") if SONY.search(p.name)]:
        sys.exit(f"Refusing: Sony SDK files in the build: {sony}")
    try:
        toc = BUILD / "pyinstaller/multicam/PYZ-00.toc"
        third_party.check(folder, toc)
        shutil.copyfile(third_party.write(folder, toc), app / "Contents/Resources" / third_party.NOTICES)
    except third_party.Refused as exc:
        sys.exit(f"Refusing: {exc}")
    # Signed again, as a file was added. "-" is no one's signature: an Apple chip won't run a program without one
    run("codesign", "--force", "--deep", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)

    print("== disk image", flush=True)
    image = DIST / f"Multicam-{version}-mac-{'apple' if platform.machine() == 'arm64' else 'intel'}.dmg"
    with tempfile.TemporaryDirectory() as tmp:
        run("ditto", app, Path(tmp) / app.name)
        os.symlink("/Applications", Path(tmp) / "Applications")
        disk_image("create", "-volname", "Multicam", "-srcfolder", tmp, "-format", "UDZO", "-ov", image)

    print("== the app, from the disk image", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        disk_image("attach", image, "-nobrowse", "-readonly", "-mountpoint", Path(tmp) / "image")
        try:
            run("ditto", Path(tmp) / "image" / app.name, Path(tmp) / app.name)
        finally:
            disk_image("detach", Path(tmp) / "image", force="-force")       # only read from: nothing can be lost
        program = Path(tmp) / app.name / "Contents/MacOS" / APP_NAME
        selftest(program, version)
        answers(program, version)
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    Path(f"{image}.sha256").write_text(f"{digest}  {image.name}\n", encoding="utf-8")
    print(image, f"{image.stat().st_size:,} bytes", digest)


if __name__ == "__main__":
    main()
