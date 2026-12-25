#!/usr/bin/env python3
"""Build the Windows app and its installer (what the GitHub release workflow runs).

    python scripts/build-windows.py              # everything below
    python scripts/build-windows.py --no-setup   # skip Inno Setup (no installer)

1. dist/multicam-viewer-vX.zip (+ .sha256): the source release, via make-release.py
2. build/multicam.ico from multicam/web/icon-512.png
3. dist/Multicam Viewer/Multicam Viewer.exe: PyInstaller (packaging/multicam.spec)
   Refused if it holds anything of Sony's or any GPL code; the licences of everything else go in
   THIRD-PARTY-NOTICES.txt (scripts/third_party.py)
4. a self-test of that exe (it has no console, so it writes its result to a file)
5. dist/MulticamViewer-portable-X.zip (+ .sha256): that folder zipped
6. dist/MulticamViewer-Setup-X.exe (+ .sha256): Inno Setup (packaging/multicam.iss)

Needs PyInstaller (pip install pyinstaller) and, for step 6, Inno Setup 6 (ISCC.exe on PATH
or in Program Files). Builds from the working tree, but the source zip is the last commit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import third_party

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_NAME = "Multicam Viewer"
# Sony's SDK isn't ours to hand out: refuse a build that somehow picked any of it up
SONY = re.compile(r"(crsdk|cameraremotesdk|cr_core|monitor_protocol|multicam-crsdk-bridge)", re.I)


def version() -> str:
    text = (ROOT / "multicam" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text)[1]


def write_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    digest = h.hexdigest()
    Path(str(path) + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8", newline="\n")
    return digest


def make_icon() -> Path:
    from PIL import Image

    BUILD.mkdir(exist_ok=True)
    ico = BUILD / "multicam.ico"
    img = Image.open(ROOT / "multicam" / "web" / "icon-512.png").convert("RGBA")
    img.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico


def find_iscc() -> str | None:
    if found := shutil.which("iscc"):
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            for rel in ("Inno Setup 6/ISCC.exe", "Programs/Inno Setup 6/ISCC.exe"):
                if (Path(base) / rel).is_file():
                    return str(Path(base) / rel)
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-setup", action="store_true", help="don't build the installer")
    ap.add_argument("--source-zip-made", action="store_true",
                    help="scripts/make-release.py has been run already (where there is no git beside this Python)")
    ap.add_argument("--under-wine", action="store_true",
                    help="there is no .NET here, so the app's own window can't be tested: test it on real Windows")
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("Build the Windows app on Windows")
    v = version()
    DIST.mkdir(exist_ok=True)

    print("== source release zip")
    release_zip = DIST / f"multicam-viewer-v{v}.zip"
    if not args.source_zip_made:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "make-release.py")], cwd=ROOT, check=True)
    elif not release_zip.is_file():
        sys.exit(f"Not there: {release_zip}")

    print("== icon")
    make_icon()

    print("== PyInstaller")
    shutil.rmtree(DIST / APP_NAME, ignore_errors=True)
    with tempfile.TemporaryDirectory() as tmp:
        # bundled as release/multicam-viewer.zip (see multicam/server.py own_release_zip)
        bundled = Path(tmp) / "multicam-viewer.zip"
        shutil.copyfile(release_zip, bundled)
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                        "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"),
                        str(ROOT / "packaging" / "multicam.spec")],
                       cwd=ROOT, check=True, env={**os.environ, "MULTICAM_RELEASE_ZIP": str(bundled)})
    app_dir = DIST / APP_NAME
    exe = app_dir / f"{APP_NAME}.exe"
    sony = [str(p.relative_to(app_dir)) for p in app_dir.rglob("*") if SONY.search(p.name)]
    if sony:
        sys.exit(f"Refusing: Sony SDK files in the build: {sony}")
    try:
        toc = BUILD / "pyinstaller" / "multicam" / "PYZ-00.toc"
        third_party.check(app_dir, toc)
        print("== licences:", third_party.write(app_dir, toc))
    except third_party.Refused as exc:
        sys.exit(f"Refusing: {exc}")

    print("== self-test")
    out = BUILD / "selftest.json"
    out.unlink(missing_ok=True)
    rc = subprocess.run([str(exe), "--selftest", str(out)], timeout=120).returncode
    result = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {"ok": False, "checks": "no output"}
    print(json.dumps(result, indent=2))
    failed = [n for n, said in result["checks"].items() if str(said).startswith("FAILED")] if out.is_file() else ["all"]
    if args.under_wine and failed == ["window"]:
        print("NOT TESTED: the app's own window, which needs real Windows")
        rc, result["ok"] = 0, True
    if rc != 0 or not result.get("ok") or result.get("version") != v:
        sys.exit("The packaged app failed its self-test")

    print("== portable zip")
    portable = DIST / f"MulticamViewer-portable-{v}.zip"
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(app_dir.rglob("*")):
            if p.is_file():
                z.write(p, f"{APP_NAME}/{p.relative_to(app_dir).as_posix()}")
    write_sha(portable)
    print(portable, f"{portable.stat().st_size:,} bytes")

    if args.no_setup:
        return
    print("== Inno Setup")
    iscc = find_iscc()
    if not iscc:
        sys.exit("Inno Setup 6 (ISCC.exe) not found; install it or use --no-setup")
    subprocess.run([iscc, "/Q", f"/DAppVersion={v}", str(ROOT / "packaging" / "multicam.iss")], cwd=ROOT, check=True)
    setup = DIST / f"MulticamViewer-Setup-{v}.exe"
    write_sha(setup)
    print(setup, f"{setup.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
