"""Nothing under the GPL goes into the Windows app, and everything in it has its licence text."""
import importlib.metadata as metadata
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import third_party as tp  # noqa: E402

from multicam.manager import CameraManager  # noqa: E402
from multicam.server import make_app  # noqa: E402

LGPL = ("LGPL version 2.1 or later", "--enable-shared --disable-everything --enable-decoder=h264")


def fake_app(tmp_path, *files):
    for f in ("Multicam Viewer.exe", "_internal/av.libs/avcodec-63.dll", "_internal/av.libs/swscale-10-abc123.dll", *files):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_bytes(b"")
    return tmp_path


def test_gpl_code_is_refused(tmp_path):
    tp.check_ffmpeg(fake_app(tmp_path), *LGPL)
    assert tp.gpl_parts(tmp_path) == []
    for name in ("libx264-165-c7e2.dll", "libx265-b6.dll", "postproc-59.dll"):
        assert len(tp.gpl_parts(fake_app(tmp_path / name, f"_internal/av.libs/{name}"))) == 1
    with pytest.raises(tp.Refused, match="GPL"):
        tp.check(tmp_path / "libx264-165-c7e2.dll")


def test_pyinstallers_own_code_is_refused(tmp_path):
    toc = tmp_path / "PYZ-00.toc"
    toc.write_text(repr(("PYZ-00.pyz", [("PyInstaller.compat", "compat.py", "PYMODULE"), ("json", "json.py", "PYMODULE")])))
    with pytest.raises(tp.Refused, match="PyInstaller"):
        tp.check(fake_app(tmp_path / "app"), toc)
    assert "pyinstaller" in (tp.ROOT / "packaging/multicam.spec").read_text(encoding="utf-8")


@pytest.mark.parametrize("licence, config", [("GPL version 2 or later", LGPL[1]), (LGPL[0], "--enable-shared --enable-gpl"),
                                             (LGPL[0], "--enable-libx264"), (LGPL[0], "--enable-nonfree")])
def test_only_an_lgpl_ffmpeg(tmp_path, licence, config):
    with pytest.raises(tp.Refused):
        tp.check_ffmpeg(fake_app(tmp_path), licence, config)


def test_a_library_without_a_notice_is_refused(tmp_path):
    with pytest.raises(tp.Refused, match="libdav1d"):
        tp.check_ffmpeg(fake_app(tmp_path, "_internal/av.libs/libdav1d-24.dll"), *LGPL)


def test_a_macs_libraries_are_checked_too(tmp_path):
    ours = fake_app(tmp_path / "ours", "_internal/av/.dylibs/libavcodec.63.1.103.dylib", "_internal/av/__dot__dylibs/libswresample.7.1.103.dylib")
    tp.check_ffmpeg(ours, *LGPL)
    with pytest.raises(tp.Refused, match="libdav1d"):
        tp.check_ffmpeg(fake_app(tmp_path / "other", "_internal/av/.dylibs/libdav1d.7.dylib"), *LGPL)


def test_notices_have_every_part():
    dists = tp.bundled({"aiohttp", "PIL", "av", "bleak", "yarl", "multidict"})
    assert {"aiohttp", "pillow", "av", "bleak", "yarl", "multidict"} <= {d.metadata["Name"].lower() for d in dists}
    text = tp.notices(dists, "libavcodec 63")
    for part in ("GNU LESSER GENERAL PUBLIC LICENSE", "multicam-ffmpeg-source.zip", "libavcodec 63", "OpenSSL", "Stefan Krah", "SIL OPEN FONT LICENSE",
                 "Konrad Iturbe", "Nick Johnson", "PYTHON SOFTWARE FOUNDATION", *(["Microsoft Corporation"] if sys.platform != "darwin" else [])):
        assert part.lower() in text.lower(), part
    assert "{BUILD}" not in text and "pyvirtualcam" not in text.lower()


def test_a_package_without_a_licence_text_is_refused(monkeypatch):
    dist = metadata.distribution("aiohttp")
    monkeypatch.setattr(type(dist), "files", property(lambda self: []))
    with pytest.raises(tp.Refused, match="aiohttp"):
        tp.texts(dist)


async def test_the_licences_page(aiohttp_client, tmp_path):
    manager = CameraManager(tmp_path / "config.json")
    client = await aiohttp_client(make_app(manager))
    text = await (await client.get("/licences")).text()
    assert "MIT License" in text and "Konrad Iturbe" in text and "SIL" in text and "&lt;https://" in text
    assert 'href="/licences"' in await (await client.get("/")).text()
