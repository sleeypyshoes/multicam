"""Which monitors a relay box takes new software from (0.21.3): the ones it met in its first ten minutes switched on."""
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

from multicam import __version__, boxkey, selfupdate
from multicam.cameras.relay import RelayCamera
from multicam.manager import CameraManager
from multicam.server import make_app

from test_relay import _serve, install_fake_gphoto2
from test_update import _until, fake_install

LONG_ON = lambda: 5000.0          # switched on long ago  # noqa: E731
JUST_ON = lambda: 30.0            # noqa: E731


def known(path: Path, *keys: str) -> Path:
    path.write_text(json.dumps({"version": 1, "monitors": list(keys)}))
    return path


def test_a_box_meets_a_monitor_only_just_after_switching_on(tmp_path):
    """Happy path and the refusal: a new key is kept in the first ten minutes, and turned away after."""
    late = boxkey.Monitors(known(tmp_path / "late.json"), LONG_ON)
    assert not late.meeting() and not late.meet("a" * 64) and late.keys == []
    early = boxkey.Monitors(known(tmp_path / "early.json"), JUST_ON)
    assert early.meeting() and early.meet("a" * 64)
    again = boxkey.Monitors(tmp_path / "early.json", LONG_ON)
    assert again.keys == ["a" * 64] and again.meet("a" * 64) and not again.meet("b" * 64)


def test_a_box_with_no_list_yet_meets_its_monitor_once(tmp_path):
    """A box just updated from an older version has been on for hours: it still gets its ten minutes, once."""
    path = tmp_path / "monitors.json"
    first = boxkey.Monitors(path, LONG_ON)
    assert path.exists() and first.meeting() and first.meet("a" * 64)
    assert not boxkey.Monitors(path, LONG_ON).meeting()


def test_an_update_needs_a_signature_from_a_known_monitor(tmp_path):
    """The signature is for that one file, and only a known key makes it."""
    box = boxkey.Monitors(known(tmp_path / "m.json", "a" * 64), LONG_ON)
    sha = hashlib.sha256(b"the update").hexdigest()
    assert box.takes(sha, boxkey.sign("a" * 64, sha))
    assert box.takes(sha.upper(), boxkey.sign("a" * 64, sha).upper())
    assert not box.takes(sha, boxkey.sign("b" * 64, sha))
    assert not box.takes(hashlib.sha256(b"another file").hexdigest(), boxkey.sign("a" * 64, sha))
    assert not box.takes(sha, "") and not box.takes(sha, None)
    assert boxkey.Monitors(known(tmp_path / "open.json"), JUST_ON).takes(sha, "")      # an older monitor, just after switching on


def test_odd_keys_and_a_damaged_list_let_nobody_in(tmp_path):
    """Edge cases: an empty or silly key is no key, and a list that can't be read is an empty one, with no ten minutes."""
    box = boxkey.Monitors(known(tmp_path / "m.json"), JUST_ON)
    assert not box.meet("") and not box.meet("short") and not box.meet("x" * 500) and not box.meet(None)
    (tmp_path / "bad.json").write_text("{not json")
    bad = boxkey.Monitors(tmp_path / "bad.json", LONG_ON)
    assert bad.keys == [] and not bad.meeting()
    (tmp_path / "list.json").write_text("[1, 2]")
    assert boxkey.Monitors(tmp_path / "list.json", LONG_ON).keys == []


def test_a_box_remembers_only_so_many_monitors(tmp_path):
    """The one seen longest ago makes way, and one seen again moves to the front."""
    box = boxkey.Monitors(known(tmp_path / "m.json"), JUST_ON)
    keys = [f"{i:02d}" * 32 for i in range(boxkey.MOST + 2)]
    for key in keys:
        assert box.meet(key)
    assert len(box.keys) == boxkey.MOST and keys[0] not in box.keys and box.keys[0] == keys[-1]
    assert box.meet(keys[5]) and box.keys[0] == keys[5] and len(box.keys) == boxkey.MOST
    assert json.loads((tmp_path / "m.json").read_text())["monitors"] == box.keys


def test_a_monitor_keeps_one_key_for_itself(tmp_path):
    """Made once, the same afterwards, and for its owner only."""
    path = tmp_path / "config" / "box-key"
    key = boxkey.monitor_key(path)
    assert len(key) == 64 and boxkey.monitor_key(path) == key
    if sys.platform != "win32":
        assert os.stat(path).st_mode & 0o077 == 0
    assert boxkey.monitor_key(None) == boxkey.monitor_key(None) != key


async def test_the_manager_says_where_a_relay_cameras_key_is(tmp_path):
    """Integration: a relay camera made from the saved cameras keeps its key beside them, and it can't be set from a request."""
    manager = CameraManager(tmp_path / "config.json")
    cam = await manager.add({"name": "A7", "driver": "relay", "enabled": False,
                             "options": {"host": "camrelay1.local", "key_file": "/tmp/other"}})
    try:
        assert cam.key_file == tmp_path / "box-key"
    finally:
        await manager.stop()


async def _box(tmp_path, port, on_for, restarted):
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    app = make_app(box, box={"app_dir": str(fake_install(tmp_path, "0.7.2")), "work_dir": tmp_path / "work",
                             "state_file": tmp_path / "update.json", "monitors_file": known(tmp_path / "monitors.json"),
                             "on_for": on_for, "restart": lambda: restarted.append(1)})
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


async def test_only_the_monitor_a_box_knows_can_update_it(tmp_path, monkeypatch, unused_tcp_port):
    """Integration, over the network: met just after switching on, then the only one whose update is taken."""
    install_fake_gphoto2(monkeypatch)
    on_for, restarted = [30.0], []
    runner = await _box(tmp_path, unused_tcp_port, lambda: on_for[0], restarted)
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.key_file = tmp_path / "box-key"
    cam.start()
    url = f"http://127.0.0.1:{unused_tcp_port}/api/box/"
    data = selfupdate.build_zip(Path(selfupdate.__file__).resolve().parent.parent)
    sha = hashlib.sha256(data).hexdigest()
    box_init = tmp_path / "multicam-viewer" / "multicam" / "__init__.py"
    try:
        await asyncio.wait_for(_until(lambda: cam.state.connected and cam.box_knows), 8)
        on_for[0] = 5000.0
        async with aiohttp.ClientSession() as s:
            async with s.post(url + "meet", headers={boxkey.KEY_HEADER: "f" * 64}) as r:
                assert r.status == 403 and "10 minutes" in (await r.json())["error"]
            for headers in ({"X-Sha256": sha}, {"X-Sha256": sha, boxkey.SIGNATURE_HEADER: boxkey.sign("f" * 64, sha)}):
                async with s.post(url + "update", data=data, headers=headers) as r:
                    assert r.status == 403 and "a monitor it knows" in (await r.json())["error"]
        assert '"0.7.2"' in box_init.read_text() and restarted == []
        assert await cam.update_box(data, __version__, wait=5) == __version__
        assert f'"{__version__}"' in box_init.read_text()
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_a_monitor_the_box_never_met_is_told_what_to_do(tmp_path, monkeypatch, unused_tcp_port):
    """Error path: the person reads why, and how to put it right."""
    install_fake_gphoto2(monkeypatch)
    runner = await _box(tmp_path, unused_tcp_port, LONG_ON, [])
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        # It asks the box just after connecting, so on a slow computer the answer comes a moment later
        await asyncio.wait_for(_until(lambda: cam.state.connected and cam.box_knows is not None), 8)
        assert cam.box_knows is False
        with pytest.raises(Exception, match="Switch the box off and on"):
            await cam.update_box(b"zip", __version__, wait=1)
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_an_older_box_is_left_as_it_was(monkeypatch, unused_tcp_port):
    """A box from before 0.21.3 has nothing to meet with: the monitor carries on, and can still update it."""
    install_fake_gphoto2(monkeypatch)
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "gphoto2_usb", "options": {"fps": 20}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "A7 III", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await asyncio.wait_for(_until(lambda: cam.state.connected), 8)
        assert cam.box_knows is None
    finally:
        await cam.stop()
        await runner.cleanup()
