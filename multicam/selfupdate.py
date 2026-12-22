"""Updating the app in place: release zips, version numbers and the folder swap.

Standard library only, and no imports from the rest of the app: on Windows a
copy of this file runs on its own (``python -I apply_update.py apply ...``)
from %USERPROFILE%\\.multicam\\update while the app folder is swapped, and on a
relay box it must still work if the new version is broken.

How a Windows update goes (see also multicam/updater.py):
  1. The running app downloads the release zip, checks its size and sha256,
     unpacks it to ~/.multicam/update/staged and writes pending.json. Nothing
     in the app folder changes yet.
  2. "Restart to update" (or the next start) runs start-windows.bat, which
     sees pending.json and hands over to this file before Python starts the app.
  3. This waits until the old app has quit, moves each top-level item the new
     release has out of the app folder into ~/.multicam/update/backup and the
     new one in, then starts the new version and waits for it to answer with
     its version number. If it doesn't within a couple of minutes, the backup
     is put back and the old version started again.

The zip layout (scripts/make-release.py): everything under one folder,
``multicam-viewer/``, with ``multicam-viewer/multicam/__init__.py`` holding
``__version__``.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

RELEASE_ROOT = "multicam-viewer"
VERSION_FILE = f"{RELEASE_ROOT}/multicam/__init__.py"
VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')
SWAP_RECORD = "swap.json"
# Never packed into a zip made from an installed copy, never swapped
SKIP_NAMES = {".git", ".venv", "venv", "dist", "build", "__pycache__", ".pytest_cache", ".idea", ".vscode"}
# What a release has at its top level. Anything else beside the app isn't its own, so it's never packed
RELEASE_NAMES = {"multicam", "bridge", "docs", "packaging", "scripts", "README.md", "LICENSE", "pyproject.toml", "requirements-pi.lock", "install-linux.py",
                 "config.example.json", "start-windows.bat", ".github", ".gitattributes", ".gitignore"}
MAX_ZIP = 64 * 1024 * 1024


class UpdateError(Exception):
    """Something the user should be told about an update."""


# ----- versions -------------------------------------------------------------------
def parse_version(text: str) -> tuple:
    """"v0.8.1" -> (0, 8, 1, 1). A suffix such as "-beta" sorts before the plain version."""
    text = str(text or "").strip().lstrip("vV")
    m = re.match(r"(\d+(?:\.\d+)*)(.*)$", text)
    if not m:
        return ()
    nums = [int(x) for x in m[1].split(".")]
    while len(nums) < 3:
        nums.append(0)
    return (*nums, 0 if m[2].strip() else 1)


def is_newer(candidate: str, current: str) -> bool:
    c, now = parse_version(candidate), parse_version(current)
    return bool(c) and (not now or c > now)


# ----- zips -----------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def zip_version(source) -> str:
    """The app version inside a release zip (a path, bytes or a file object)."""
    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    try:
        with zipfile.ZipFile(source) as z:
            try:
                text = z.read(VERSION_FILE).decode("utf-8", "replace")
            except KeyError:
                raise UpdateError(f"That zip isn't a Multicam release (no {VERSION_FILE})") from None
    except zipfile.BadZipFile as exc:
        raise UpdateError("The download is damaged (not a zip file)") from exc
    m = VERSION_RE.search(text)
    if not m:
        raise UpdateError("The release has no version number")
    return m[1]


def safe_extract(source, dest: Path) -> Path:
    """Unpack a release zip into ``dest`` and return ``dest/multicam-viewer``. Refuses odd paths."""
    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(source) as z:
        total = 0
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/") or ":" in name:
                raise UpdateError(f"The release contains an unsafe path: {name}")
            if not (name == RELEASE_ROOT + "/" or name.startswith(RELEASE_ROOT + "/")):
                raise UpdateError(f"The release has a file outside {RELEASE_ROOT}/: {name}")
            total += info.file_size
            if total > 4 * MAX_ZIP:
                raise UpdateError("The release is far bigger than expected")
            target = (dest / name).resolve()
            if root not in target.parents and target != root:
                raise UpdateError(f"The release contains an unsafe path: {name}")
        z.extractall(dest)
    out = dest / RELEASE_ROOT
    if not (out / "multicam" / "__init__.py").is_file():
        raise UpdateError("The release is incomplete")
    return out


def build_zip(app_dir: Path) -> bytes:
    """A release zip made from an installed copy of the app (what a monitor sends a relay box).

    Installed with pip (as on the Pi), the app sits among every other package in site-packages: then only
    the package itself goes in, which is all a box runs. The rest of the box's copy stays as it is.
    """
    app_dir = Path(app_dir)
    wanted = RELEASE_NAMES if (app_dir / "pyproject.toml").is_file() else {"multicam"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(app_dir.rglob("*")):
            rel = path.relative_to(app_dir)
            if rel.parts[0] not in wanted or any(p in SKIP_NAMES or p.endswith(".egg-info") for p in rel.parts):
                continue
            if path.is_file() and path.suffix not in (".pyc", ".pyo"):
                z.write(path, f"{RELEASE_ROOT}/{rel.as_posix()}")
    return buf.getvalue()


# ----- the swap --------------------------------------------------------------------
def _move(src: Path, dst: Path, tries: int = 20) -> None:
    """Move, retrying for a while: on Windows a virus scanner or OneDrive may hold a file briefly."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.5)
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.5)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink()


def swap_in(app_dir: Path, new_dir: Path, backup_dir: Path) -> list[str]:
    """Put each top-level item of ``new_dir`` into ``app_dir``; what it replaces goes to ``backup_dir``.

    Items the new release doesn't have (a .venv, files of the user's) are left alone. If a move
    fails half way, what was done is undone and the error raised. Returns the names swapped.
    """
    app_dir, new_dir, backup_dir = Path(app_dir), Path(new_dir), Path(backup_dir)
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    backup_dir.mkdir(parents=True)
    names = sorted(n for n in os.listdir(new_dir) if n not in SKIP_NAMES)
    record = {"names": [], "replaced": []}
    try:
        for name in names:
            old = app_dir / name
            if old.exists() or old.is_symlink():
                _move(old, backup_dir / name)
                record["replaced"].append(name)
            record["names"].append(name)
            _move(new_dir / name, old)
            (backup_dir / SWAP_RECORD).write_text(json.dumps(record), encoding="utf-8")
    except Exception:
        (backup_dir / SWAP_RECORD).write_text(json.dumps(record), encoding="utf-8")
        roll_back(app_dir, backup_dir)
        raise
    return names


def roll_back(app_dir: Path, backup_dir: Path) -> list[str]:
    """Undo ``swap_in``: take the new items out again and put the backed-up ones back."""
    app_dir, backup_dir = Path(app_dir), Path(backup_dir)
    rec_file = backup_dir / SWAP_RECORD
    if not rec_file.is_file():
        raise UpdateError(f"No backup to go back to in {backup_dir}")
    record = json.loads(rec_file.read_text(encoding="utf-8"))
    failed = backup_dir / "failed-new"
    failed.mkdir(exist_ok=True)
    for name in record.get("names", []):
        p = app_dir / name   # the new item, if its move got that far
        if p.exists() or p.is_symlink():
            _remove(failed / name)
            _move(p, failed / name)
    for name in record.get("replaced", []):
        if (backup_dir / name).exists() and not (app_dir / name).exists():
            _move(backup_dir / name, app_dir / name)
    shutil.rmtree(failed, ignore_errors=True)
    rec_file.unlink()
    return record.get("replaced", [])


# ----- applying a staged update on Windows (run from a copy of this file) ------------
def _port_open(port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _running_version(port: int) -> str | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as r:
            return str(json.load(r).get("version") or "")
    except Exception:  # noqa: BLE001 - not up (yet)
        return None


def _kill_port_owner(port: int) -> None:
    """Stop a Python left running on the port by a failed new version (Windows only)."""
    if os.name != "nt":
        return
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
            pid = parts[4]
            image = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                   capture_output=True, text=True).stdout.lower()
            if "python" in image:
                subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)


def _start_app(app_dir: Path) -> None:
    env = dict(os.environ, MULTICAM_UPDATING="1")
    bat = app_dir / "start-windows.bat"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(app_dir), env=env, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def apply_pending(pending_file: Path, wait_quit: float = 60, wait_start: float = 150,
                  start=_start_app, say=print) -> dict:
    """Swap in a staged update, start it and roll back if it doesn't come up. Returns the outcome."""
    pending_file = Path(pending_file)
    info = json.loads(pending_file.read_text(encoding="utf-8"))
    upd = pending_file.parent
    app_dir, staged = Path(info["app_dir"]), Path(info["staged"])
    version, port = info["version"], int(info.get("port") or 8080)
    old_version = info.get("from", "")

    def finish(outcome: dict) -> dict:
        (upd / "last.json").write_text(json.dumps({**outcome, "time": time.time()}), encoding="utf-8")
        return outcome

    pending_file.unlink()   # whatever happens next, don't try again at every start
    if not (staged / "multicam" / "__init__.py").is_file():
        return finish({"ok": False, "version": version, "error": "The downloaded update has gone missing"})
    say(f"Updating Multicam from v{old_version} to v{version}…")
    end = time.monotonic() + wait_quit
    while _port_open(port):
        if time.monotonic() > end:
            say("The app is still running. Close it, then start it again to update.")
            pending_file.write_text(json.dumps(info), encoding="utf-8")   # try again next time
            return {"ok": False, "version": version, "error": "app still running"}
        time.sleep(0.5)
    backup = upd / "backup"
    try:
        swap_in(app_dir, staged, backup)
    except Exception as exc:  # noqa: BLE001
        say(f"Couldn't swap the files ({exc}). Starting the old version.")
        start(app_dir)
        return finish({"ok": False, "version": version, "error": f"Couldn't replace the files: {exc}"})
    (backup / "version.txt").write_text(old_version, encoding="utf-8")
    say("Files swapped. Starting the new version…")
    start(app_dir)
    end = time.monotonic() + wait_start
    while time.monotonic() < end:
        running = _running_version(port)
        if running == version:
            shutil.rmtree(staged.parent, ignore_errors=True)
            say(f"Multicam v{version} is running. The previous version is kept in {backup}.")
            return finish({"ok": True, "version": version, "from": old_version})
        time.sleep(1)
    say("The new version didn't start. Going back to the previous one…")
    _kill_port_owner(port)
    try:
        roll_back(app_dir, backup)
    except Exception as exc:  # noqa: BLE001
        say(f"Going back failed too: {exc}. The previous files are in {backup}.")
        return finish({"ok": False, "version": version, "error": f"rollback failed: {exc}"})
    start(app_dir)
    return finish({"ok": False, "version": version, "rolled_back": True,
                   "error": f"v{version} didn't start, so v{old_version} was put back"})


# ----- relay box: trial run after an update -----------------------------------------
TRIAL_TRIES = 3


def box_work_dir() -> Path:
    return Path.home() / ".cache" / "multicam-update"


def install_box_update(data: bytes, sha256: str, app_dir: Path, current: str,
                       work_dir: Path | None = None, state_file: Path | None = None) -> str:
    """A relay box installs a release zip a monitor sent it. Returns the new version.

    The files are swapped while the old version still runs (fine on Linux: running code is already
    in memory); the caller then quits and systemd starts the new version. Its first starts are a trial
    (see ``box_trial_start``) and the previous version stays in ``work_dir/backup``.
    """
    work_dir = Path(work_dir or box_work_dir())
    state_file = Path(state_file or box_state_file())
    if len(data) > MAX_ZIP:
        raise UpdateError("That update is far too big")
    if not sha256 or hashlib.sha256(data).hexdigest() != sha256.strip().lower():
        raise UpdateError("The update didn't arrive intact (checksum mismatch)")
    version = zip_version(data)
    staged = safe_extract(data, work_dir / "staged")
    swap_in(Path(app_dir), staged, work_dir / "backup")
    shutil.rmtree(work_dir / "staged", ignore_errors=True)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"status": "trial", "tries": 0, "version": version, "from": current,
                                      "backup": str(work_dir / "backup"), "time": time.time()}), encoding="utf-8")
    return version


def box_state_file() -> Path:
    return Path.home() / ".config" / "multicam-relay" / "update.json"


def box_trial_start(state_file: Path, app_dir: Path) -> None:
    """Called first thing when a relay box starts. After an update that keeps failing to come up,
    put the previous version back and quit (systemd starts the old one)."""
    try:
        state = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if state.get("status") != "trial":
        return
    state["tries"] = int(state.get("tries", 0)) + 1
    if state["tries"] > TRIAL_TRIES:
        try:
            roll_back(app_dir, Path(state["backup"]))
            state["status"] = "rolled_back"
        except Exception as exc:  # noqa: BLE001
            state["status"] = f"rollback failed: {exc}"
        Path(state_file).write_text(json.dumps(state), encoding="utf-8")
        print(f"Update to v{state.get('version')} kept failing: {state['status']}", file=sys.stderr)
        sys.exit(1)
    Path(state_file).write_text(json.dumps(state), encoding="utf-8")


def box_trial_ok(state_file: Path) -> None:
    """The new version has run for a while: it's a keeper."""
    try:
        state = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if state.get("status") == "trial":
        state["status"] = "ok"
        Path(state_file).write_text(json.dumps(state), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="apply_update", description="Apply a staged Multicam update")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="swap in the staged update, start it, roll back if it fails")
    a.add_argument("pending", type=Path)
    r = sub.add_parser("rollback", help="put the previous version back")
    r.add_argument("app_dir", type=Path)
    r.add_argument("backup", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "apply":
        outcome = apply_pending(args.pending)
        if not outcome.get("ok"):
            time.sleep(4)   # leave the message on screen for a moment
        return 0 if outcome.get("ok") else 1
    roll_back(args.app_dir, args.backup)
    print("Previous version restored.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
