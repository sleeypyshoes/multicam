#!/usr/bin/env python3
"""What the Windows and Mac apps contain that isn't ours, and under which licences.

build-windows.py and build-mac.py call this on the folder PyInstaller made. It refuses a build with GPL code in it (the
app is MIT, and its video library must be an LGPL build), and writes THIRD-PARTY-NOTICES.txt into the app
with every bundled part's licence text. A part without a licence text stops the build too.

    python scripts/third_party.py "dist/Multicam Viewer"     # check a built app, write nothing
"""

from __future__ import annotations

import ast
import importlib.metadata as metadata
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ROOT / "packaging" / "licences"
NOTICES = "THIRD-PARTY-NOTICES.txt"
# Libraries under the GPL, or that FFmpeg can't be passed on with, by file name
GPL = re.compile(r"(x26[45]|xvid|postproc|vidstab|rubberband|frei0r|libcdio|davs2|xavs|fdk.?aac|libsmbclient|pyvirtualcam|libreadline)", re.I)
FFMPEG_DLL = re.compile(r"(lib)?(avcodec|avdevice|avfilter|avformat|avutil|swresample|swscale)[-.\w]*\.(dll|dylib)", re.I)
NOT_FREE = re.compile(r"--enable-(gpl|nonfree|libx26[45]|libxvid|libfdk[-_]aac|libvidstab|librubberband|frei0r)\S*")

# Bundled, but not Python packages: (name, licence, file with the text)
PARTS = [
    ("OpenSSL", "Apache License 2.0", "openssl.txt"),
    ("Expat", "MIT", "expat.txt"),
    ("libffi", "MIT", "libffi.txt"),
    ("zlib", "zlib", "zlib.txt"),
    ("libmpdec", "BSD 2-Clause", "libmpdec.txt"),
    ("Microsoft Edge WebView2 SDK", "BSD 3-Clause (Microsoft)", "webview2.txt"),
]
ONLY_WINDOWS = {"Microsoft Edge WebView2 SDK"}
NO_TEXT = {"pyobjc-core": "pyobjc.txt", "pyobjc-framework-libdispatch": "pyobjc.txt", "proxy_tools": "proxy_tools.txt"}      # packages that forgot theirs


class Refused(Exception):
    pass


def gpl_parts(app: Path) -> list[str]:
    return sorted(str(p.relative_to(app)) for p in app.rglob("*") if p.is_file() and GPL.search(p.name))


def check_ffmpeg(app: Path, licence: str, configuration: str) -> None:
    """The FFmpeg inside PyAV must be an LGPL build, with nothing beside it that needs another notice."""
    if not licence.startswith("LGPL") or (bad := NOT_FREE.findall(configuration)):
        raise Refused(f"FFmpeg isn't an LGPL build: {licence}; {configuration}")
    beside = sorted(p.name for d in (*app.rglob("av.libs"), *app.rglob("av/.dylibs"), *app.rglob("av/__dot__dylibs")) for p in d.glob("*.d*l*") if not FFMPEG_DLL.fullmatch(p.name))
    if beside:
        raise Refused(f"libraries beside FFmpeg that have no notice: {', '.join(beside)}")


def check(app: Path, toc: Path | None = None) -> None:
    """``toc``: PyInstaller's list of the Python modules inside the exe."""
    found = gpl_parts(app)
    if toc and "PyInstaller" in modules(app, toc):
        found.append("PyInstaller's own modules")
    if found:
        raise Refused(f"GPL code in the app: {', '.join(found)}")
    import av

    meta = av._core.library_meta["libavcodec"]
    check_ffmpeg(app, meta["license"], meta["configuration"])


def modules(app: Path, toc: Path) -> set[str]:
    """The top-level names of every Python module in the app: in the exe (PyInstaller's list) and beside it."""
    names = {entry[0].split(".")[0] for entry in ast.literal_eval(toc.read_text(encoding="utf-8"))[1]}
    return names | {p.name.split(".")[0] for p in (app / "_internal").iterdir()}


def bundled(names: set[str]) -> list[metadata.Distribution]:
    found = {}
    for module, dists in metadata.packages_distributions().items():
        if module in names:
            for d in dists:
                found[d.lower()] = metadata.distribution(d)
    return [found[k] for k in sorted(found)]


def texts(dist: metadata.Distribution) -> list[str]:
    name = dist.metadata["Name"]
    if name in NO_TEXT:
        return [(TEXTS / NO_TEXT[name]).read_text(encoding="utf-8")]
    out = []
    for f in dist.files or []:
        if re.match(r"(licen[cs]e|copying|notice|authors)", f.name, re.I) and f.suffix not in (".py", ".pyc") and f.locate().is_file():
            text = f.locate().read_text(encoding="utf-8", errors="replace").strip()
            if text not in out:
                out.append(text)
    if not out:
        raise Refused(f"no licence text for {name}: add one to packaging/licences and to NO_TEXT")
    return out


def licence_name(dist: metadata.Distribution) -> str:
    m = dist.metadata
    kinds = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    return m.get("License-Expression") or ", ".join(kinds) or (m.get("License") or "see the text").split("\n")[0]


def python_licence() -> Path:
    """On Windows beside Python itself, elsewhere among its own files."""
    beside = Path(sys.base_prefix) / "LICENSE.txt"
    return beside if beside.is_file() or sys.platform == "win32" else Path(os.__file__).with_name("LICENSE.txt")


def notices(dists: list[metadata.Distribution], ffmpeg: str) -> str:
    """``ffmpeg``: its version and how it was built."""
    rule = "=" * 78
    parts: list[tuple[str, str, list[str]]] = [
        ("FFmpeg", "LGPL 2.1 or later",
         [(TEXTS / "ffmpeg-source.txt").read_text(encoding="utf-8").strip().replace("{BUILD}", ffmpeg),
          (TEXTS / "LGPL-2.1.txt").read_text(encoding="utf-8").strip()]),
        (f"Python {sys.version.split()[0]}", "PSF License 2.0",
         [python_licence().read_text(encoding="utf-8").strip()]),
        *((name, kind, [(TEXTS / file).read_text(encoding="utf-8").strip()]) for name, kind, file in PARTS
          if sys.platform != "darwin" or name not in ONLY_WINDOWS),
        *((f"{d.metadata['Name']} {d.version}", licence_name(d), texts(d)) for d in dists),
        ("PyInstaller's starter program", "GPL 2.0 or later, with an exception that allows it in any app",
         ["The program file begins with the starter program of PyInstaller (https://pyinstaller.org). Its authors allow that to be passed on\n"
          "in any app, under any licence."]),
        ("Inter", "SIL Open Font License 1.1", [(ROOT / "multicam/web/gg-LICENSE-Inter.txt").read_text(encoding="utf-8").strip()]),
        ("Jost", "SIL Open Font License 1.1", [(ROOT / "multicam/web/gg-LICENSE-Jost.txt").read_text(encoding="utf-8").strip()]),
        ("camlink (Osmo Client)", "MIT", [(ROOT / "multicam/vendor/camlink" / f).read_text(encoding="utf-8").strip()
                                          for f in ("LICENSE", "NOTICE.md")]),
        ("meshlight (Klixa)", "Apache License 2.0", [(ROOT / "multicam/vendor/meshlight" / f).read_text(encoding="utf-8").strip()
                                                     for f in ("LICENSE", "NOTICE.md")]),
        ("Aputure light messages (Nick Johnson, Wes Bos, Chris Williams)", "MIT",
         [(ROOT / "multicam/vendor/sidus" / f).read_text(encoding="utf-8").strip() for f in ("LICENSE", "NOTICE.md")]),
    ]
    head = ["Multicam contains the software and fonts below. They belong to their authors and come under their own",
            "licences, which follow. Multicam's own code is under the MIT License (see LICENSE).", ""]
    head += [f"  {name}: {kind}" for name, kind, _ in parts]
    for name, kind, body in parts:
        head += ["", rule, f"{name}: {kind}", rule, "", "\n\n".join(body)]
    return "\n".join(head) + "\n"


def write(app: Path, toc: Path) -> Path:
    import av

    meta = av._core.library_meta["libavcodec"]
    build = f"libavcodec {'.'.join(map(str, av.library_versions['libavcodec']))}, {meta['license']}\n{meta['configuration']}"
    out = app / "_internal" / NOTICES
    out.write_text(notices(bundled(modules(app, toc)), build), encoding="utf-8")
    return out


if __name__ == "__main__":
    try:
        check(Path(sys.argv[1]))
    except Refused as exc:
        sys.exit(f"Refused: {exc}")
    print("No GPL code found")
