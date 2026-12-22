"""Which version runs, which one the next start would run, and how old the Sony helper is (GET /api/version)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import API_VERSION, __version__
from .cameras.sony_crsdk import find_bridge
from .selfupdate import VERSION_RE

PACKAGE = Path(__file__).resolve().parent
HELPER_SOURCE = PACKAGE.parent / "bridge" / "crsdk_bridge.cpp"   # there in a release or a git checkout, not after pip install
HELPER_INFO = "helper-info.json"                                 # beside the helper, written by scripts/build-helper.sh


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed() -> str | None:
    """The version on disk: another one than the running one after an update, until the restart."""
    if root := os.environ.get("MULTICAM_ROOT"):   # started by ~/multicam/run (scripts/install-linux.py)
        return _read_json(Path(root) / "current" / "release.json").get("version")
    try:
        m = VERSION_RE.search((PACKAGE / "__init__.py").read_text(encoding="utf-8"))
    except OSError:
        return None
    return m[1] if m else None


def source_hash(path: Path) -> str | None:
    """The helper source's sha256, the same whichever line endings the copy has."""
    try:
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return None


def helper() -> dict:
    """``rebuild_needed`` is None when it can't be told: a helper built before helper-info.json existed."""
    path = find_bridge()
    info = _read_json(Path(path).with_name(HELPER_INFO)) if path else {}
    built, now = info.get("source_sha256"), source_hash(HELPER_SOURCE)
    return {"present": bool(path), "sdk": info.get("sdk"), "built_from": info.get("built_from"),
            "built_at": info.get("built_at"), "rebuild_needed": built != now if built and now else None}


def report() -> dict:
    return {"version": __version__, "installed": installed(), "api": API_VERSION, "helper": helper()}
