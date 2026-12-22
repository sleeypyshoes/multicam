"""GET /api/version, and the installer for Linux where it can be tried without installing (install-linux.py;
scripts/test-linux-install.py tries the rest)."""

import importlib.util
import json
import re
import tomllib
import zipfile
from pathlib import Path

import pytest

from multicam import API_VERSION, __version__, versions
from multicam.manager import CameraManager
from multicam.server import make_app

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_linux", ROOT / "install-linux.py")
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)


@pytest.fixture
def helper(tmp_path, monkeypatch):
    monkeypatch.delenv("MULTICAM_ROOT", raising=False)
    exe = tmp_path / "multicam-crsdk-bridge"
    exe.write_text("x")
    monkeypatch.setattr(versions, "find_bridge", lambda: str(exe))
    return tmp_path / versions.HELPER_INFO


async def test_version_tells_only_versions(aiohttp_client, helper):
    client = await aiohttp_client(make_app(CameraManager(None)))
    got = await (await client.get("/api/version")).json()
    assert got["version"] == got["installed"] == __version__ and got["api"] == API_VERSION
    assert set(got) == {"version", "installed", "api", "helper"}
    assert set(got["helper"]) == {"present", "sdk", "built_from", "built_at", "rebuild_needed"}   # no folders


def test_installed_is_what_the_next_start_runs(tmp_path, monkeypatch):
    (tmp_path / "current").mkdir()
    (tmp_path / "current" / "release.json").write_text('{"version": "9.9.9"}')
    monkeypatch.setenv("MULTICAM_ROOT", str(tmp_path))
    assert versions.installed() == "9.9.9"


def test_helper_rebuild(helper, tmp_path, monkeypatch):
    assert versions.helper()["rebuild_needed"] is None   # built before there was a helper-info.json
    source = tmp_path / "source.cpp"
    source.write_bytes(b"one\r\ntwo\r\n")
    monkeypatch.setattr(versions, "HELPER_SOURCE", source)
    unix = tmp_path / "unix.cpp"
    unix.write_bytes(b"one\ntwo\n")
    helper.write_text(json.dumps({"sdk": "2.02.00", "source_sha256": versions.source_hash(unix)}))
    assert versions.helper()["rebuild_needed"] is False
    source.write_bytes(b"three")
    assert versions.helper()["rebuild_needed"] is True
    monkeypatch.setattr(versions, "find_bridge", lambda: None)
    assert versions.helper() == {"present": False, "sdk": None, "built_from": None, "built_at": None, "rebuild_needed": None}


def test_the_lock_has_every_package_with_its_hashes():
    lock = (ROOT / "requirements-pi.lock").read_text(encoding="utf-8")
    entries = [e for e in lock.replace("\\\n", " ").splitlines() if e and not e.startswith("#")]
    assert all(re.match(r'[a-z-]+==[\d.]+( ; python_version (<|>=) "3.12")? .*--hash=sha256:[0-9a-f]{64}', e) for e in entries)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    needed = project["dependencies"] + project["optional-dependencies"]["dji"]
    assert {re.match(r"[\w-]+", n)[0].lower() for n in needed} <= {e.split("==")[0] for e in entries}


def release(path, version="9.9.9", **more):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("multicam-viewer/multicam/__init__.py", f'__version__ = "{version}"')
        for name, data in more.items():
            z.writestr(name, data)
    return path


@pytest.mark.parametrize("name", ["multicam-viewer/../../evil", "/evil", "other/evil", "multicam-viewer/C:/evil"])
def test_unsafe_paths_are_refused(tmp_path, name):
    with pytest.raises(inst.InstallError, match="unsafe"):
        inst.unpack(release(tmp_path / "r.zip", **{name: "x"}), tmp_path / "app")
    assert not (tmp_path / "app").exists()


def test_links_are_refused(tmp_path):
    link = zipfile.ZipInfo("multicam-viewer/link")
    link.external_attr = 0o120777 << 16
    with zipfile.ZipFile(release(tmp_path / "r.zip"), "a") as z:
        z.writestr(link, "/etc")
    with pytest.raises(inst.InstallError, match="unsafe"):
        inst.unpack(tmp_path / "r.zip", tmp_path / "app")


@pytest.mark.parametrize("version", ["../evil", "1.0/..", "", "one"])
def test_a_version_that_cant_be_a_folder_is_refused(tmp_path, version):
    with pytest.raises(inst.InstallError):
        inst.zip_version(release(tmp_path / "r.zip", version))


def test_no_checksum_no_install(tmp_path):
    z = release(tmp_path / "r.zip")
    with pytest.raises(inst.InstallError, match="can't be checked"):
        inst.check_download(z, None)
    assert inst.check_download(z, inst.sha256(z).upper()) == inst.sha256(z)


def test_old_versions_go_but_not_the_adopted_or_the_unused(tmp_path, monkeypatch):
    home = inst.Home(tmp_path)
    for i, v in enumerate(["1.0", "2.0", "3.0", "4.0", "5.0"]):
        (home.releases / v).mkdir(parents=True)
        (home.releases / v / inst.MARK).write_text(json.dumps(
            {"version": v, "installed_at": f"2026-01-0{i + 1}", **({"adopted": "/old"} if v == "1.0" else {})}))
    monkeypatch.setattr(home, "active", lambda: "4.0")
    monkeypatch.setattr(home, "previous", lambda: "3.0")
    inst.prune(home)
    assert home.versions() == ["1.0", "3.0", "4.0", "5.0"]
