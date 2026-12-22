#!/usr/bin/env python3
"""Build a release zip and its .sha256, in the layout the self-updater expects.

    python scripts/make-release.py                 # dist/multicam-viewer-v0.8.0.zip (+ .sha256)
    python scripts/make-release.py --out "D:/Releases"

The zip is ``git archive`` of the committed tree (HEAD) under one folder,
``multicam-viewer/``, so nothing that isn't in git (config, logs, the Sony SDK,
a built Sony helper) can end up in it. It is checked before it's written:
the version inside must match multicam/__init__.py and pyproject.toml, and no
Sony SDK file may be in it. Upload both files to a GitHub release tagged
``v<version>``; the app finds them by name (see multicam/updater.py).
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from multicam import selfupdate  # noqa: E402

# Anything from Sony's Camera Remote SDK (its licence doesn't allow redistributing it)
FORBIDDEN = re.compile(r"(crsdk[^/]*\.(dll|so|dylib|lib|a|zip)$|/sony-sdk/|cameraremotesdk|"
                       r"\.(dll|so|dylib|exe|lib|pdb)$|/bridge/(sdk|build|external)/)", re.I)


def version() -> str:
    text = (ROOT / "multicam" / "__init__.py").read_text(encoding="utf-8")
    v = selfupdate.VERSION_RE.search(text)[1]
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pv = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)[1]
    if pv != v:
        sys.exit(f"Version mismatch: multicam/__init__.py says {v}, pyproject.toml says {pv}")
    return v


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "dist", help="folder for the zip and .sha256")
    ap.add_argument("--ref", default="HEAD", help="git commit or tag to package")
    args = ap.parse_args()

    v = version()
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    if dirty and args.ref == "HEAD":
        print("Warning: uncommitted changes are NOT in the zip (it is built from the last commit):\n" + dirty)
    args.out.mkdir(parents=True, exist_ok=True)
    name = f"{selfupdate.RELEASE_ROOT}-v{v}.zip"
    zip_path = args.out / name
    subprocess.run(["git", "archive", "--format=zip", f"--prefix={selfupdate.RELEASE_ROOT}/",
                    "-o", str(zip_path), args.ref], cwd=ROOT, check=True)

    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
    bad = [n for n in names if FORBIDDEN.search("/" + n)]
    outside = [n for n in names if not n.startswith(selfupdate.RELEASE_ROOT + "/")]
    inside = selfupdate.zip_version(zip_path)
    missing = [n for n in ("install-linux.py", "requirements-pi.lock") if f"{selfupdate.RELEASE_ROOT}/{n}" not in names]
    if bad or outside or inside != v or missing:
        zip_path.unlink()
        sys.exit(f"Release refused. Sony/binary files: {bad}; outside the folder: {outside}; missing: {missing}; "
                 f"version inside {inside} (want {v})")

    print(f"{zip_path}  ({zip_path.stat().st_size:,} bytes, {len(names)} entries)")
    installer = args.out / "install-linux.py"   # beside the zip too, for installing by hand
    with zipfile.ZipFile(zip_path) as z:
        installer.write_bytes(z.read(f"{selfupdate.RELEASE_ROOT}/install-linux.py"))
    for path in (zip_path, installer):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8", newline="\n")
        print(f"{path}.sha256  {digest}")


if __name__ == "__main__":
    main()
