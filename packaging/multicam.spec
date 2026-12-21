# PyInstaller recipe for the Windows app. Built by scripts/build-windows.py, which first makes
# build/multicam.ico and the release zip this bundles (for updating relay boxes from the app).
# onedir + windowed: dist/Multicam Viewer/Multicam Viewer.exe with its files in _internal/.
# Nothing from Sony's SDK goes in: the app finds the Sony helper in %USERPROFILE%\.multicam\bridge.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
RELEASE_ZIP = os.environ["MULTICAM_RELEASE_ZIP"]
ICON = str(ROOT / "build" / "multicam.ico")

datas = [
    (str(ROOT / "multicam" / "web"), "multicam/web"),
    (str(ROOT / "multicam" / "vendor" / "camlink" / "LICENSE"), "multicam/vendor/camlink"),
    (str(ROOT / "multicam" / "vendor" / "camlink" / "NOTICE.md"), "multicam/vendor/camlink"),
    (str(ROOT / "LICENSE"), "."),
    (RELEASE_ZIP, "release"),
]
binaries = []
hiddenimports = collect_submodules("multicam")
for pkg in ("bleak", "av", "winrt", "webview", "clr_loader", "pythonnet"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "gphoto2", "PyQt5", "PyQt6", "PySide2", "PySide6", "gi", "cefpython3"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Multicam Viewer",
    console=False,
    icon=ICON,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Multicam Viewer", upx=False)
