#!/usr/bin/env python3
"""Try install-linux.py for real, in a temporary folder: move over from the old layout, start through
~/multicam/run, update, go back. The Release workflow runs it on Linux (Intel and ARM). It installs real packages.

    python scripts/test-linux-install.py

On Windows, which has no wheels in the list and no plain links, it uses pip's own choice of packages and folder
junctions instead, to try the rest.
"""

import hashlib
import importlib.util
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

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_linux", ROOT / "install-linux.py")
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)
WINDOWS = os.name == "nt"
SH = shutil.which("sh") or "sh"

if WINDOWS:
    def _point(link, target):
        if os.path.lexists(link):
            os.rmdir(link)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, stdout=subprocess.DEVNULL)

    def _make_venv(folder):
        subprocess.run([sys.executable, "-m", "venv", str(folder / "venv")], check=True)
        subprocess.run([str(folder / "venv" / inst.BIN / "python"), "-m", "pip", "install", "-q", "aiohttp", "Pillow"], check=True)

    inst.point, inst.make_venv = _point, _make_venv
    inst.RUN = inst.RUN.replace("venv/bin/python", "venv/Scripts/python.exe")


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail, flush=True)
    if not ok:
        sys.exit(1)


def refused(what, *args):
    try:
        what(*args)
    except inst.InstallError as exc:
        return str(exc)
    return ""


def make_zip(folder, version):
    """This checkout as a release zip with another version number."""
    path = folder / f"multicam-viewer-v{version}.zip"
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, check=True, capture_output=True,
                           text=True).stdout.splitlines()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            if n.startswith(("docs/screenshots/", "tests/")) or not (ROOT / n).is_file():
                continue
            data = (ROOT / n).read_bytes()
            if n == "multicam/__init__.py":
                data = re.sub(rb'__version__ = "[^"]+"', f'__version__ = "{version}"'.encode(), data)
            z.writestr(f"{inst.ZIP_ROOT}/{n}", data)
    path.with_name(path.name + ".sha256").write_text(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
    return path


class Running:
    """The app, started the way the service does."""

    def __init__(self, command, home):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "MULTICAM_INSTANCE": f"t{self.port}"}
        env.pop("MULTICAM_ROOT", None)
        self.p = subprocess.Popen([*command, "--demo", "1", "--host", "127.0.0.1", "--port", str(self.port)], env=env,
                                  cwd=home, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=3) as r:
            return r.read()

    def versions(self):
        for _ in range(150):
            try:
                return json.loads(self.get("/api/version"))
            except OSError:
                time.sleep(0.2)
        return {}

    def stop(self):
        if WINDOWS:   # sh there starts Python as another process
            subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"], capture_output=True)
        self.p.terminate()
        self.p.wait(15)


def test_helper(user, app):
    """scripts/build-helper.sh with a stand-in for Sony's SDK and for the compiler."""
    sdk, bridge = user / "sdk", user / ".multicam" / "bridge"
    (sdk / "external" / "crsdk").mkdir(parents=True)
    (sdk / "external" / "crsdk" / "libCr_Core.so").write_text("x")
    cxx = user / "cxx"
    cxx.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\ncp /usr/bin/true "$2"\n', newline="\n")
    cxx.chmod(0o755)
    env = {**os.environ, "HOME": user.as_posix(), "CXX": cxx.as_posix()}
    out = subprocess.run([SH, (app / "scripts" / "build-helper.sh").as_posix(), sdk.as_posix(), "2.02.00"], env=env,
                         capture_output=True, text=True)
    check("the helper builds", out.returncode == 0, out.stdout + out.stderr)
    info = json.loads((bridge / "helper-info.json").read_text())
    check("and says what from", (info["sdk"], info["built_from"]) == ("2.02.00", "90.2.0"), info)
    check("the helper before it is kept", len(list(bridge.parent.glob("bridge-before-*"))) == 1)
    # -P, as in ~/multicam/run: the installed copy, not the source folder this may be started in
    code = "import json; from multicam import versions; print(json.dumps({**versions.helper(), 'from': str(versions.PACKAGE)}))"

    def helper():
        return json.loads(subprocess.run([str(app.parent / "venv" / inst.BIN / "python"), "-P", "-c", code], capture_output=True,
                                         text=True, check=True, env={**os.environ, "HOME": str(user), "USERPROFILE": str(user)}).stdout)
    got = helper()
    check("asking the installed copy", Path(got["from"]) == (app / "multicam").resolve(), got["from"])
    if not WINDOWS:   # looks for an .exe there
        check("multicam sees it's up to date", got["present"] and got["rebuild_needed"] is False, got)
        with open(app / "bridge" / "crsdk_bridge.cpp", "a") as f:
            f.write("// changed")
        check("and when it no longer is", helper()["rebuild_needed"] is True)


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp).resolve()
        zips, user = tmp / "zips", tmp / "user"
        zips.mkdir()
        (user / ".config").mkdir(parents=True)
        bridge = user / ".multicam" / "bridge"
        bridge.mkdir(parents=True)
        (bridge / "multicam-crsdk-bridge").write_text("Sony's, not ours")
        config = user / ".config" / "config.json"
        config.write_text('{"cameras": [{"password": "secret"}]}')
        a, b, c = (make_zip(zips, v) for v in ("90.1.0", "90.2.0", "90.3.0"))
        home = inst.Home(user / "multicam")

        # the old layout: one venv with multicam installed in it by pip
        old_venv = user / "multicam-venv"
        with zipfile.ZipFile(make_zip(zips, "90.0.0")) as z:
            z.extractall(tmp / "old")
        subprocess.run([sys.executable, "-m", "venv", str(old_venv)], check=True)
        old_python = old_venv / inst.BIN / "python"
        subprocess.run([str(old_python), "-m", "pip", "install", "-q", str(tmp / "old" / inst.ZIP_ROOT)], check=True)
        unit = tmp / "multicam.service"
        unit_text = (f"[Service]\nUser=me\nExecStart={old_python.as_posix()} -m multicam --config /x/config.json --host 0.0.0.0 "
                     "--port 8080\nNice=10\nRestart=on-failure\n")
        unit.write_text(unit_text)
        before = {p: p.stat().st_mtime_ns for p in old_venv.rglob("*") if p.is_file() and "__pycache__" not in p.parts}

        running = Running([str(old_python), "-m", "multicam"], user)
        try:
            check("the old layout runs", running.versions().get("version") == "90.0.0", running.versions())
            inst.migrate(home, a, None, old_venv, unit, config)
            check("moving over leaves the old version running", running.versions()["version"] == "90.0.0")
        finally:
            running.stop()
        check("and its service file as it was", unit.read_text() == unit_text)
        after = {p: p.stat().st_mtime_ns for p in old_venv.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
        check("and its folder as it was", before == after)
        new_unit = (home.root / "multicam.service").read_text()
        check("the new service file differs only in what it starts",
              new_unit == unit_text.replace(f"{old_python.as_posix()} -m multicam", (home.root / "run").as_posix()), new_unit)
        check("both versions are there", home.versions() and set(home.versions()) == {"90.0.0", "90.1.0"}, home.versions())
        copy = home.root / "config-before-90.1.0.json"
        check("the settings are copied", copy.read_text() == config.read_text())
        if not WINDOWS:
            check("and only this user can read the copy", copy.stat().st_mode & 0o777 == 0o600)

        run = [SH, (home.root / "run").as_posix()]
        running = Running(run, user)
        try:
            v = running.versions()
            check("the new layout runs the new version", (v.get("version"), v.get("installed")) == ("90.1.0", "90.1.0"), v)
            css = running.get("/static/style.css")
            inst.install(home, b)
            check("installing doesn't switch", home.active() == "90.1.0" and running.versions()["installed"] == "90.1.0")
            inst.use(home, "90.2.0", config)
            v = running.versions()
            check("after a switch the old one still runs, and says so", (v["version"], v["installed"]) == ("90.1.0", "90.2.0"), v)
            (home.releases / "90.2.0" / "app" / "multicam" / "web" / "style.css").write_text("/* the new one's */")
            check("and still serves its own files", running.get("/static/style.css") == css)
        finally:
            running.stop()
        running = Running(run, user)
        try:
            check("the next start runs the new one", running.versions().get("version") == "90.2.0", running.versions())
        finally:
            running.stop()

        cli = lambda *args: inst.main(["--root", str(home.root), "--config", str(config), *args])   # noqa: E731
        check("use can be repeated", cli("use", "90.2.0") == 0 and (home.active(), home.previous()) == ("90.2.0", "90.1.0"))
        check("so can install", cli("install", str(b)) == 0 and home.active() == "90.2.0")
        check("rollback goes back", cli("rollback") == 0 and home.active() == "90.1.0")
        check("and stays there when repeated", cli("rollback") == 0 and home.active() == "90.1.0", home.active())
        check("use after it goes forward again", cli("use", "90.2.0") == 0 and home.previous() == "90.1.0")
        cli("rollback")
        running = Running(run, user)
        try:
            check("going back works", running.versions().get("version") == "90.1.0", running.versions())
        finally:
            running.stop()
        inst.use(home, "90.0.0", config)
        running = Running(run, user)
        try:
            check("so does going back to the old venv", running.versions().get("version") == "90.0.0", running.versions())
        finally:
            running.stop()

        inst.use(home, "90.2.0", config)
        broken = zips / "broken.zip"
        with zipfile.ZipFile(c) as z, zipfile.ZipFile(broken, "w") as out:
            for i in z.infolist():
                out.writestr(i, b"raise SystemExit('broken')" if i.filename.endswith("multicam/server.py") else z.read(i))
        check("exit code 3: doesn't start", cli("install", str(broken), "--sha256", inst.sha256(broken)) == 3)
        why = refused(inst.install, home, broken, inst.sha256(broken))
        check("a version that doesn't start isn't kept", "doesn't start" in why and not (home.releases / "90.3.0").exists(), why)
        check("nor does it change what runs", home.active() == "90.2.0")
        c.write_bytes(c.read_bytes() + b"x")
        check("a damaged download is refused", "checksum" in refused(inst.install, home, c))
        check("exit code 2: a damaged download", cli("install", str(c)) == 2)
        check("exit code 2: not a zip", cli("install", str(config), "--sha256", inst.sha256(config)) == 2)
        check("exit code 5: a version that isn't there", cli("use", "1.2.3") == 5)
        check("none of these switched anything", (home.active(), home.previous()) == ("90.2.0", "90.0.0"), (home.active(), home.previous()))
        with zipfile.ZipFile(b) as z:   # the copy in the zip, on its own, as an updater runs it
            alone = tmp / "alone.py"
            alone.write_bytes(z.read(f"{inst.ZIP_ROOT}/install-linux.py"))
        code = lambda *args: subprocess.run([sys.executable, str(alone), *args], capture_output=True, text=True)   # noqa: E731
        out = code("--root", str(home.root), "list")
        check("the zip's own copy works by itself", out.returncode == 0 and "90.2.0 (current)" in out.stdout, out.stdout + out.stderr)
        check("exit code 1: a wrong command", code("nonsense").returncode == 1 and code("use").returncode == 1)
        check("exit code 4: nothing to go back to", code("--root", str(tmp / "empty"), "rollback").returncode == 4)
        check("the Sony helper wasn't touched", [p.name for p in bridge.iterdir()] == ["multicam-crsdk-bridge"])
        test_helper(user, home.releases / "90.2.0" / "app")
    print("all passed")


if __name__ == "__main__":
    main()
