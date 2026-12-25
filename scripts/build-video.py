#!/usr/bin/env python3
"""Build the Windows app's video library: FFmpeg with only its H.264 and H.265 decoders, under the LGPL,
and PyAV on top of it. PyAV's ready-made wheel brings x264 and x265, which are under the GPL.

    python scripts/build-video.py

The release workflow runs this on a GitHub Windows runner. It needs Visual Studio's C++ tools and MSYS2 in
C:/msys64 with make, nasm, diffutils and gnupg. It leaves in dist/:
    video/av-*.whl                 PyAV with the FFmpeg DLLs in it (scripts/build-windows.py bundles it)
    multicam-ffmpeg-source.zip     FFmpeg's source as it came, its signature, PyAV's source and this script
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = Path("C:/mcvideo")                    # short, and without spaces: FFmpeg's build needs that
MSYS = Path(os.environ.get("MSYS2_ROOT", "C:/msys64"))
FFMPEG = "9.0.3"
FFMPEG_URL = f"https://ffmpeg.org/releases/ffmpeg-{FFMPEG}.tar.xz"
FFMPEG_SHA256 = "ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da"
FFMPEG_KEY_URL = "https://ffmpeg.org/ffmpeg-devel.asc"
FFMPEG_KEY = "FCF986EA15E6E293A5644F10B4322F04D67658D8"      # FFmpeg's release signing key
PYAV = "19.1.0"
PYAV_SHA256 = "ad3b5d28670c1fe1ea8d4754f723ed9a05748fc882ff1af41455c9c76e6262b8"
CONFIGURE = """--toolchain=msvc --arch=x86_64 --target-os=win64 --enable-shared --disable-static
 --disable-programs --disable-doc --disable-debug --disable-autodetect --disable-network --disable-everything
 --enable-decoder=h264,hevc --enable-parser=h264,hevc""".replace("\n", "")


def fetch(url: str, dest: Path, sha256: str | None = None) -> Path:
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        sys.exit(f"{url} isn't the file this script was written for")
    dest.write_bytes(data)
    return dest


def msvc_env() -> dict[str, str]:
    """The environment of Visual Studio's own command window."""
    where = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    vs = subprocess.run([str(where), "-latest", "-products", "*", "-property", "installationPath"],
                        capture_output=True, text=True, check=True).stdout.strip()
    out = subprocess.run(f'"{vs}\\VC\\Auxiliary\\Build\\vcvars64.bat" >nul && set', shell=True,
                         capture_output=True, text=True, check=True).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line and not line.startswith("="))


def bash(script: str, env: dict[str, str]) -> None:
    # -l with "inherit" puts MSYS2's tools first and keeps Visual Studio's on the PATH. MSYS2 has a "link" of its
    # own, so cl's folder goes back in front
    text = 'set -euo pipefail; export PATH="$(dirname "$(command -v cl)"):$PATH"\n' + script
    subprocess.run([str(MSYS / "usr/bin/bash.exe"), "-lc", text], check=True,
                   env={**env, "MSYS2_PATH_TYPE": "inherit", "MSYSTEM": "MSYS", "CHERE_INVOKING": "1"}, cwd=WORK)


def main() -> None:
    if sys.platform != "win32":
        sys.exit("Build this on Windows")
    if WORK.exists():
        sys.exit(f"{WORK} exists already: move it away first")
    WORK.mkdir()
    dist = ROOT / "dist"
    wheels = dist / "video"
    shutil.rmtree(wheels, ignore_errors=True)
    wheels.mkdir(parents=True)
    env = msvc_env()

    print("== sources", flush=True)
    tar = fetch(FFMPEG_URL, WORK / f"ffmpeg-{FFMPEG}.tar.xz", FFMPEG_SHA256)
    asc = fetch(FFMPEG_URL + ".asc", WORK / f"{tar.name}.asc")
    fetch(FFMPEG_KEY_URL, WORK / "key.asc")
    bash(f"""mkdir gpg; chmod 700 gpg || true      # GitHub's machine refuses it: gpg only warns
             gpg --homedir gpg --batch -q --import key.asc
             gpg --homedir gpg --batch --status-fd 1 --verify {asc.name} {tar.name} | grep -E '^\\[GNUPG:\\] VALIDSIG .*{FFMPEG_KEY}'
             tar xf {tar.name}""", env)
    subprocess.run([sys.executable, "-m", "pip", "download", f"av=={PYAV}", "--no-binary", "av", "--no-deps",
                    "-d", str(WORK)], check=True)
    sdist = WORK / f"av-{PYAV}.tar.gz"
    if hashlib.sha256(sdist.read_bytes()).hexdigest() != PYAV_SHA256:
        sys.exit(f"{sdist.name} isn't the file this script was written for")

    print("== FFmpeg", flush=True)
    bash(f"""cd ffmpeg-{FFMPEG}
             ./configure --prefix=C:/mcvideo/ffmpeg {CONFIGURE} || {{ tail -40 ffbuild/config.log; exit 1; }}
             make -j{os.cpu_count() or 2}
             make install""", env)
    ff = WORK / "ffmpeg"

    print("== PyAV", flush=True)
    # FFmpeg's build puts the import libraries (.lib) beside the DLLs
    build_env = {**env, "INCLUDE": f"{ff / 'include'};{env['INCLUDE']}", "LIB": f"{ff / 'bin'};{ff / 'lib'};{env['LIB']}",
                 "DISTUTILS_USE_SDK": "1", "MSSdk": "1"}
    subprocess.run([sys.executable, "-m", "pip", "wheel", str(sdist), "--no-deps", "-w", str(WORK / "raw")],
                   check=True, env=build_env)
    raw = next((WORK / "raw").glob("av-*.whl"))
    subprocess.run([sys.executable, "-m", "delvewheel", "repair", "--add-path", str(ff / "bin"),
                    "-w", str(wheels), str(raw)], check=True)

    with zipfile.ZipFile(dist / "multicam-ffmpeg-source.zip", "w", zipfile.ZIP_STORED) as z:
        for f in (tar, asc, sdist, Path(__file__)):
            z.write(f, f"multicam-ffmpeg-source/{f.name}")
    print("built", *(p.name for p in wheels.iterdir()))


if __name__ == "__main__":
    main()
