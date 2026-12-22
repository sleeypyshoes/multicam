#!/usr/bin/env python3
"""Install a Multicam release on Linux (a Raspberry Pi) in a folder of its own, and switch between versions.

    python3 install-linux.py install multicam-viewer-v0.15.0.zip      # checks the .sha256 beside it
    python3 install-linux.py use 0.15.0                               # the version the next start runs
    python3 install-linux.py rollback                                 # back to the one before
    python3 install-linux.py list
    python3 install-linux.py migrate multicam-viewer-v0.15.0.zip      # once, from ~/multicam-venv

    ~/multicam/releases/<version>/app     the release zip, unpacked
    ~/multicam/releases/<version>/venv    its own Python packages (requirements-pi.lock)
    ~/multicam/current                    link to the version to run
    ~/multicam/run                        what the systemd service starts

Nothing here restarts anything, needs root or touches the Sony helper (~/.multicam/bridge) or the settings.
A running version isn't touched either: a switch takes effect at the next start of the service.
Standard library only, and no imports from the app: it runs from the zip's top folder or on its own.

Every command can be repeated: what is already so stays so, with exit code 0. Exit codes:
    0  done, or already so
    1  the command itself is wrong
    2  the zip is refused: its checksum is missing or wrong, or it isn't a proper release
    3  the new version doesn't start on this computer (it has been removed again)
    4  rollback: there is no version to go back to
    5  anything else: the packages can't be fetched, no space, `use` of a version that isn't installed
After 1 to 5, the version that runs from the next start is the same as before.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ZIP_ROOT = "multicam-viewer"
VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')
SAFE_VERSION = re.compile(r"\d+(\.\d+)*([-.+][0-9A-Za-z.-]+)?")   # it becomes a folder name
BIN = "Scripts" if os.name == "nt" else "bin"                      # Windows only for trying this script out
MAX_UNPACKED = 256 * 1024 * 1024
MARK = "release.json"      # written last: a release folder without it is half made
UNIT = Path("/etc/systemd/system/multicam.service")

RUN = """#!/bin/sh
# Starts the version that `current` points to. The link is followed here, once: switching it while the app
# runs must not give the running version files of the new one.
root=$(dirname "$(readlink -f "$0")")
app=$(readlink -f "$root/current")
[ -x "$app/venv/bin/python" ] || { echo "No Multicam version in $root/current" >&2; exit 1; }
export MULTICAM_ROOT="$root"
exec "$app/venv/bin/python" -P -m multicam "$@"
"""


class InstallError(Exception):
    """Something the user should be told."""

    code = 5


class Refused(InstallError):
    code = 2


class DoesNotStart(InstallError):
    code = 3


class NothingBefore(InstallError):
    code = 4


class Parser(argparse.ArgumentParser):
    def error(self, message):   # argparse's own code for this is 2
        self.print_usage(sys.stderr)
        self.exit(1, f"{message}\n")


# ----- checking the download ---------------------------------------------------------
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_download(zip_path: Path, expected: str | None) -> str:
    """The zip's sha256, if it is the expected one (given, or in <zip>.sha256)."""
    beside = zip_path.with_name(zip_path.name + ".sha256")
    if not zip_path.is_file():
        raise Refused(f"There is no {zip_path}")
    if not expected:
        if not beside.is_file():
            raise Refused(f"There is no {beside.name} beside the zip, so it can't be checked")
        expected = (beside.read_text(encoding="utf-8").split() or [""])[0]
    got = sha256(zip_path)
    if got != expected.strip().lower():
        raise Refused("The download is damaged or not the right file (its checksum doesn't match)")
    check_signature(zip_path)
    return got


def check_signature(_zip_path: Path) -> None:
    """A checksum from the same place as the zip only catches a broken download. The PiPrompter's updater does
    better: its signed pi-release.json names this zip's SHA-256, which it passes on with --sha256."""
    print("Checksum: right. Signature: none of multicam's own")


def unpack(zip_path: Path, dest: Path) -> None:
    """Unpack the release's one folder as ``dest``. Refuses paths that lead anywhere else."""
    with zipfile.ZipFile(zip_path) as z:
        total = 0
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            kind = (info.external_attr >> 16) & 0o170000
            if (not name.startswith(ZIP_ROOT + "/") or ".." in name.split("/") or ":" in name
                    or kind == 0o120000):   # a link could point anywhere
                raise Refused(f"The release has an unsafe path in it: {name}")
            total += info.file_size
        if total > MAX_UNPACKED:
            raise Refused("The release is far bigger than expected")
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            z.extractall(tmp)
            os.replace(Path(tmp) / ZIP_ROOT, dest)


def zip_version(zip_path: Path) -> str:
    try:
        with zipfile.ZipFile(zip_path) as z:
            m = VERSION_RE.search(z.read(f"{ZIP_ROOT}/multicam/__init__.py").decode("utf-8", "replace"))
    except (zipfile.BadZipFile, KeyError):
        raise Refused("That zip isn't a Multicam release") from None
    if not m or not SAFE_VERSION.fullmatch(m[1]):
        raise Refused("The release has no usable version number")
    return m[1]


# ----- the folders -------------------------------------------------------------------
class Home:
    """~/multicam: the releases, the link to the current one and what was current before."""

    def __init__(self, root: Path):
        self.root = Path(root).expanduser().absolute()
        self.releases = self.root / "releases"
        self.current = self.root / "current"
        self.state_file = self.root / "state.json"

    def mark(self, version: str) -> dict | None:
        try:
            return json.loads((self.releases / version / MARK).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def versions(self) -> list[str]:
        """Complete releases, oldest install first."""
        found = [(m["installed_at"], p.name) for p in self.releases.glob("*") if (m := self.mark(p.name))]
        return [name for _, name in sorted(found)]

    def active(self) -> str | None:
        return Path(os.path.realpath(self.current)).name if os.path.lexists(self.current) else None

    def previous(self) -> str | None:
        try:
            v = json.loads(self.state_file.read_text(encoding="utf-8")).get("previous")
        except (OSError, ValueError):
            return None
        return v if v and self.mark(v) else None

    def write_mark(self, version: str, **more) -> None:
        text = json.dumps({"version": version, "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **more})
        write(self.releases / version / MARK, text)

    def write_run(self) -> None:
        write(self.root / "run", RUN, 0o755)


def write(path: Path, text: str, mode: int = 0o644) -> None:
    """Write a file whole or not at all."""
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def point(link: Path, target: Path) -> None:
    """Make ``link`` point to ``target`` in one step, so there is never a moment without it."""
    tmp = link.with_name(link.name + ".new")
    if os.path.lexists(tmp):
        tmp.unlink()
    os.symlink(os.path.relpath(target, link.parent), tmp, target_is_directory=True)
    os.replace(tmp, link)


# ----- installing --------------------------------------------------------------------
def make_venv(folder: Path) -> None:
    """The release's own Python packages: exactly the listed versions, each checked against its hash."""
    venv = folder / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    # no pip settings of this computer's: piwheels, which Raspberry Pi OS adds, builds packages with other hashes
    env = {**os.environ, "PIP_CONFIG_FILE": os.devnull, "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    subprocess.run([str(venv / BIN / "python"), "-m", "pip", "install", "--quiet", "--require-hashes",
                    "--only-binary=:all:", "--no-deps", "-r", str(folder / "app" / "requirements-pi.lock")], check=True, env=env)


def link_app(folder: Path) -> None:
    """Let the venv's Python find the unpacked app. Not with pip: building it would fetch setuptools, which
    isn't in the lock."""
    site = subprocess.run([str(folder / "venv" / BIN / "python"), "-c",
                           "import sysconfig; print(sysconfig.get_path('purelib'))"],
                          check=True, capture_output=True, text=True).stdout.strip()
    (Path(site) / "multicam-app.pth").write_text(str(folder / "app") + "\n", encoding="utf-8")


def try_out(folder: Path, version: str, wait: float = 45) -> None:
    """Start the new version with a made-up camera, away from the real settings and cameras, and ask who it is."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        env = {**os.environ, "HOME": home, "USERPROFILE": home, "MULTICAM_INSTANCE": "try-out"}
        with open(Path(home) / "log.txt", "w+", encoding="utf-8", errors="replace") as log:
            p = subprocess.Popen([str(folder / "venv" / BIN / "python"), "-P", "-m", "multicam", "--demo", "1",
                                  "--host", "127.0.0.1", "--port", str(port)], env=env, cwd=home, stdout=log, stderr=log)
            got, end = None, time.monotonic() + wait
            try:
                while got is None and p.poll() is None and time.monotonic() < end:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
                            got = json.load(r).get("version")
                    except (OSError, ValueError):
                        time.sleep(0.3)
            finally:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(10)
            if got != version:
                log.seek(0)
                raise DoesNotStart(f"Version {version} doesn't start on this computer:\n{log.read()[-1500:]}")


def install(home: Home, zip_path: Path, expected: str | None = None) -> str:
    """Put a release beside the ones there are. Doesn't switch to it."""
    if sys.version_info < (3, 11):
        raise InstallError("Multicam needs Python 3.11 or later")
    digest = check_download(zip_path, expected)
    version = zip_version(zip_path)
    there = home.mark(version)
    if there and (there.get("sha256") == digest or there.get("adopted")):
        print(f"{version} is already installed")
        return version
    if version in (home.active(), home.previous()):
        raise Refused(f"{version} is in use or kept to go back to, and this zip is a different {version}")
    folder = home.releases / version
    if folder.exists():   # half made, or another build of the same version
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    try:
        unpack(zip_path, folder / "app")
        print(f"Installing {version} and its packages…")
        make_venv(folder)
        link_app(folder)
        try_out(folder, version)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    home.write_run()
    home.write_mark(version, sha256=digest)
    print(f"{version} is installed in {folder}")
    return version


def use(home: Home, version: str, config: Path, going_back: bool = False) -> None:
    """Make ``version`` the one that runs from the next start."""
    if not home.mark(version):
        raise InstallError(f"{version} isn't installed. There is: {', '.join(home.versions()) or 'nothing'}")
    old = home.active()
    if old == version:
        print(f"{version} is already the current version")
        return
    if config.is_file():   # it can hold camera logins: only for this user
        write(home.root / f"config-before-{version}.json", config.read_text(encoding="utf-8"), 0o600)
    if old and home.mark(old) and not going_back:
        write(home.state_file, json.dumps({"previous": old}))
    point(home.current, home.releases / version)
    prune(home)
    print(f"{version} runs from the next start: sudo systemctl restart multicam")


def rollback(home: Home, config: Path) -> None:
    """Back to the version before the last ``use``. Again, it stays there: it doesn't swap the two."""
    old = home.previous()
    if not old:
        raise NothingBefore("There is no previous version to go back to")
    use(home, old, config, going_back=True)


def prune(home: Home) -> None:
    """Keep the current version, the one before and anything newer that hasn't been used yet."""
    versions = home.versions()
    keep = {home.active(), home.previous()}
    newest_kept = max((versions.index(v) for v in keep if v in versions), default=0)
    for v in versions[:newest_kept]:
        if v not in keep and not home.mark(v).get("adopted"):
            shutil.rmtree(home.releases / v)
            print(f"Removed {v}")


# ----- once: from the old ~/multicam-venv ---------------------------------------------
def migrate(home: Home, zip_path: Path, expected: str | None, venv: Path, unit: Path, config: Path) -> None:
    """Install a release the new way, keeping the old venv as the version to go back to.

    Changes nothing that runs: the service file has to be replaced with the commands this prints.
    """
    venv = venv.expanduser().absolute()
    python = venv / BIN / "python"
    text = unit.read_text(encoding="utf-8") if unit.is_file() else ""
    start = f"{python.as_posix()} -m multicam"
    if text.count(start) != 1:
        raise InstallError(f"{unit} doesn't start Multicam with {start}, so this can't move it over")
    out = subprocess.run([str(python), "-P", "-c", "import multicam; print(multicam.__version__)"],
                         capture_output=True, text=True)
    old = out.stdout.strip()
    if out.returncode or not SAFE_VERSION.fullmatch(old):
        raise InstallError(f"The old version in {venv} doesn't work: {out.stderr[-500:]}")
    if zip_version(zip_path) == old:
        raise InstallError(f"{old} is what runs now. Move over with a newer release, so there is one to go back to")
    version = install(home, zip_path, expected)
    if not home.mark(old):
        (home.releases / old).mkdir(parents=True, exist_ok=True)
        point(home.releases / old / "venv", venv)
        home.write_mark(old, adopted=str(venv))
    if home.active() is None:
        point(home.current, home.releases / old)
    use(home, version, config)
    new_unit = home.root / "multicam.service"
    write(new_unit, text.replace(start, (home.root / "run").as_posix()))
    print(f"""
Nothing that runs has changed yet. To move the service over, when nothing is recording:

sudo cp {unit.as_posix()} {unit.as_posix()}.before-releases
sudo install -m 644 {new_unit.as_posix()} {unit.as_posix()}
sudo systemctl daemon-reload
sudo systemctl restart multicam

To undo all of it:

sudo cp {unit.as_posix()}.before-releases {unit.as_posix()}
sudo systemctl daemon-reload
sudo systemctl restart multicam

{venv} is still used as version {old}: don't delete it.""")


def main(argv: list[str] | None = None) -> int:
    ap = Parser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path("~/multicam"))
    ap.add_argument("--config", type=Path, default=Path("~/.config/multicam/config.json"),
                    help="the settings, copied before a switch")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("install", "migrate"):
        p = sub.add_parser(name)
        p.add_argument("zip", type=Path)
        p.add_argument("--sha256", help="the checksum, instead of the .sha256 file beside the zip")
        if name == "migrate":
            p.add_argument("--venv", type=Path, default=Path("~/multicam-venv"))
            p.add_argument("--unit", type=Path, default=UNIT)
    sub.add_parser("use").add_argument("version")
    sub.add_parser("rollback")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    home, config = Home(a.root), a.config.expanduser()
    try:
        if a.cmd == "install":
            install(home, a.zip, a.sha256)
        elif a.cmd == "migrate":
            migrate(home, a.zip, a.sha256, a.venv, a.unit, config)
        elif a.cmd == "use":
            use(home, a.version, config)
        elif a.cmd == "rollback":
            rollback(home, config)
        else:
            for v in home.versions():
                print(v, *(["(current)"] if v == home.active() else ["(previous)"] if v == home.previous() else []))
    except InstallError as exc:
        print(exc, file=sys.stderr)
        return exc.code
    except (OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(exc, file=sys.stderr)
        return 2 if isinstance(exc, zipfile.BadZipFile) else InstallError.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
