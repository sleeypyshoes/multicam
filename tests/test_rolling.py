"""Cameras that drop out while recording, or stop by themselves: cameras/rolling.py, docs/suite.md."""
import asyncio
import json
import time

import pytest

from multicam import manager as manager_module
from multicam.cameras import gphoto2_usb, rolling
from multicam.cameras.base import CameraState
from multicam.cameras.gphoto2_usb import GPhoto2Camera
from multicam.cameras.relay import RelayCamera
from multicam.cameras.rolling import HOLD, Rolling, limit_of
from multicam.manager import CameraManager
from test_relay import PRESSES, WIDGETS, FakeWidget, _serve, install_fake_gphoto2, wait_for


@pytest.fixture
def cam():
    now = {"t": 1000.0}
    r = Rolling(CameraState(), clock=lambda: now["t"])
    r.now, r.s = now, r.state
    r.said(False)
    return r


def pass_time(r, seconds, step=2.0):
    """What everyone is told meanwhile."""
    told = []
    for _ in range(round(seconds / step)):
        r.now["t"] += step
        told += r.check()[1]
    return told


def start(r):
    r.asked(True)
    r.told(True)


# ----- out of touch ---------------------------------------------------------------------
def test_a_camera_that_drops_out_counts_for_ten_minutes_and_stays_unsure(cam):
    start(cam)
    cam.lost()
    assert cam.s.recording and cam.s.recording_unsure == "lost"
    assert pass_time(cam, HOLD - 10) == ["lost"] and cam.s.recording
    pass_time(cam, 20)
    assert not cam.s.recording and cam.s.recording_unsure == "lost"
    assert pass_time(cam, 86400, 60) == [] and cam.s.recording_unsure == "lost"
    cam.settled()
    assert cam.s.recording_unsure is None


def test_a_short_dropout_is_not_told(cam):
    start(cam)
    since = cam.s.recording_since
    cam.lost()
    assert pass_time(cam, 6) == []
    assert cam.said(True) and cam.s.recording_unsure is None and cam.s.recording_since == since
    assert pass_time(cam, 60) == []
    cam.lost()
    assert pass_time(cam, 20) == ["lost"]       # and the next one is


@pytest.mark.parametrize("after", [30, HOLD + 60])
def test_back_and_still_recording_or_not(cam, after):
    start(cam)
    cam.lost()
    pass_time(cam, after)
    cam.said(True)
    assert cam.s.recording and not cam.s.recording_unsure
    cam.lost()
    pass_time(cam, after)
    cam.said(False)
    assert not cam.s.recording and not cam.s.recording_unsure
    assert pass_time(cam, 10) == ["stopped_away"]


# ----- stopping by itself -------------------------------------------------------------------
def test_a_stop_nobody_asked_for_is_told_once(cam):
    start(cam)
    pass_time(cam, 60)
    cam.said(False)
    assert pass_time(cam, 60) == ["stopped"]


def test_a_stop_that_was_asked_for_is_not(cam):
    start(cam)
    pass_time(cam, 60)
    cam.asked(False)
    cam.said(False)
    cam.told(False)
    assert pass_time(cam, 60) == []
    start(cam)              # started again at once: the stop asked for earlier explains nothing now
    pass_time(cam, 10)
    cam.said(False)
    assert pass_time(cam, 20) == ["stopped"]


def test_a_passing_answer_after_a_start_raises_no_alarm(cam):
    start(cam)
    cam.said(False)
    cam.said(True)
    assert pass_time(cam, 60) == [] and cam.s.recording
    start(cam)
    cam.told(False)
    start(cam)
    cam.said(False)         # but a camera that didn't go on is
    assert pass_time(cam, 60) == ["stopped"]


# ----- the time limit --------------------------------------------------------------------------
def test_which_cameras_have_a_limit():
    assert limit_of("ILCE-7M3") == limit_of("A7 III") == 1740
    assert not any(map(limit_of, (None, "ILCE-7M4", "A7 IV", "Simulated", "Osmo Nano")))


def test_a_camera_that_cannot_say_is_unsure_past_its_limit(cam):
    cam.s.model, cam.known = "ILCE-7M3", False
    start(cam)
    assert pass_time(cam, 1740) == ["soon"] and cam.s.recording and not cam.s.recording_unsure
    assert pass_time(cam, 40) == ["limit"] and cam.s.recording and cam.s.recording_unsure == "limit"
    assert pass_time(cam, HOLD) == [] and not cam.s.recording and cam.s.recording_unsure == "limit"
    start(cam)
    assert cam.s.recording and not cam.s.recording_unsure


def test_a_camera_that_says_so_is_believed(cam):
    cam.s.model = "ILCE-7M3"
    start(cam)
    assert pass_time(cam, 1800) == ["soon"] and cam.s.recording and not cam.s.recording_unsure
    cam.said(False)
    assert pass_time(cam, 10) == ["stopped"]


# ----- the A7 III over USB ------------------------------------------------------------------------
@pytest.fixture
def a7iii(monkeypatch):
    install_fake_gphoto2(monkeypatch)
    monkeypatch.setattr(gphoto2_usb, "CONFIG_REFRESH", 0.05)
    monkeypatch.setattr(gphoto2_usb, "STATE_LAG", 0.3)
    return GPhoto2Camera("usb", "A7 III", {"fps": 30})


async def test_the_a7iii_says_it_has_stopped(a7iii):
    WIDGETS["d21d"] = FakeWidget("0", "012")
    a7iii.start()
    try:
        await wait_for(lambda: a7iii.state.connected)
        await a7iii.record(True)
        await asyncio.sleep(0.6)
        assert a7iii.state.recording and not a7iii.rolling.known      # it hasn't shown that it can say yet
        WIDGETS["d21d"] = FakeWidget("1", "012")
        await wait_for(lambda: a7iii.rolling.known)
        WIDGETS["d21d"] = FakeWidget("0", "012")                      # 29 minutes later
        await wait_for(lambda: not a7iii.state.recording)
        PRESSES.clear()
        await a7iii.record(True)                                      # the button is let go first, or it wouldn't be a new press
        assert [v for n, v in PRESSES if n == "movie"] == [0, 1] and a7iii.state.recording
        WIDGETS["d21d"] = FakeWidget("1", "012")
        await asyncio.sleep(0.5)
        PRESSES.clear()
        await a7iii.record(False)
        assert [v for n, v in PRESSES if n == "movie"] == [0]
        WIDGETS["d21d"] = FakeWidget("0", "012")
        WIDGETS["d21d"] = FakeWidget("1", "012")                      # started on the camera itself
        await wait_for(lambda: a7iii.state.recording)
    finally:
        await a7iii.stop()


async def test_a_camera_that_always_says_no_is_not_believed(a7iii):
    WIDGETS["d21d"] = FakeWidget("0", "012")
    a7iii.start()
    try:
        await wait_for(lambda: a7iii.state.connected)
        await a7iii.record(True)
        await asyncio.sleep(1)
        assert a7iii.state.recording and not a7iii.to_dict()["state"]["recording_known"]
        PRESSES.clear()
        await a7iii.record(True)
        assert [v for n, v in PRESSES if n == "movie"] == [1]          # never let go of: that could stop it
    finally:
        await a7iii.stop()


# ----- through a relay box ----------------------------------------------------------------------------
def box_says(**state):
    return {"id": "usb", "state": {"connected": True, "model": "ILCE-7M3", "recording": False, **state}}


NEW = {"recording_unsure": None, "recording_known": True, "recording_for": None}


def test_an_old_box_only_says_what_it_was_told():
    cam = RelayCamera("r", "A7 III", {})
    cam._mirror(box_says(recording=False))
    cam._mirror(box_says(recording=True))
    assert cam.state.recording and not cam.rolling.known and cam.state.recording_since is not None
    cam.state.recording_since -= 1800
    cam.rolling.check()
    assert cam.state.recording_unsure == "limit"
    cam._mirror(box_says(recording=True))            # it says so for ever
    assert cam.state.recording_unsure == "limit"
    cam.rolling.unsure_at -= HOLD
    cam.rolling.check()
    cam._mirror(box_says(recording=True))
    assert not cam.state.recording and cam.state.recording_unsure == "limit"
    cam._mirror(box_says(recording=False))           # stopped from here
    assert not cam.state.recording_unsure


def test_a_box_started_again_does_not_prove_a_stop():
    for box, sure in ((dict(), False), ({**NEW, "recording_known": False}, False), (NEW, True)):
        cam = RelayCamera("r", "A7 III", {})
        cam._mirror(box_says(recording=True, **(NEW if box else {})))
        cam.rolling.lost()
        cam._mirror(box_says(recording=False, **box))
        assert (cam.state.recording_unsure is None) is sure and cam.state.recording is not sure


async def test_through_a_new_box(unused_tcp_port):
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "A7 III", "driver": "simulated", "options": {"model": "ILCE-7M3", "stop_after": 1.5}}]
    box.load()
    port = unused_tcp_port
    runner = await _serve(box, port)
    cam = RelayCamera("r", "A7 III", {"host": "127.0.0.1", "port": port})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected)
        await cam.record(True)
        assert cam.state.recording and cam.rolling.known and cam.to_dict()["state"]["recording_limit"] == 1740
        await wait_for(lambda: not cam.state.recording)
        assert cam.rolling._stopped_at and cam.state.recording_unsure is None
        # the camera drops out behind the box, and a person says it has stopped
        usb = box.get("usb")
        usb.rolling.said(True)
        usb.state.connected = False
        usb.rolling.lost()
        usb.notify()
        await wait_for(lambda: cam.state.recording_unsure == "lost" and not cam.state.connected)
        await cam.settle()
        assert usb.state.recording_unsure is None
        await asyncio.sleep(0.2)
        assert cam.state.recording_unsure is None
    finally:
        await cam.stop()
        await runner.cleanup()


# ----- everyone together ---------------------------------------------------------------------------------
async def together(tmp_path, monkeypatch, **options):
    monkeypatch.setattr(manager_module, "ROLL_SECONDS", 0.05)
    mgr = CameraManager(tmp_path / "config.json")
    for n in (0, 1):
        mgr._create({"id": f"s{n}", "name": f"Sim {n}", "driver": "simulated", "options": options if n else {}})
    seen = []
    mgr.add_listener(seen.append)
    mgr.alerts = lambda: [m["kind"] for m in seen if m["type"] == "camera_alert"]
    mgr.events = lambda: [m for m in seen if m["type"] == "recording"]
    mgr.start()
    await wait_for(lambda: all(c.state.connected for c in mgr.cameras))
    return mgr


async def test_stop_all_remembers_a_camera_that_is_away(tmp_path, monkeypatch):
    mgr = await together(tmp_path, monkeypatch)
    here, away = mgr.cameras
    try:
        await mgr.record_all(True)
        run, let_back = away._run, asyncio.Event()

        async def later():
            await let_back.wait()
            await run()
        away._run = later
        away.away_until = float("inf")      # it drops out now, however slow this machine is
        await wait_for(lambda: away.state.recording_unsure == "lost")
        assert away._films and mgr.takes.current
        errors = await mgr.record_all(False)
        assert errors == {"s0": None, "s1": manager_module.AWAY} and away.rolling.stop_due and "stop_due" in mgr.alerts()
        assert mgr.takes.current is None and mgr.busy() == ["recording"]          # the take is over; the camera may not be
        stops = len(mgr.events())
        away.away_until = 0
        let_back.set()
        await wait_for(lambda: not away._films)
        await wait_for(lambda: not away.rolling.stop_due and mgr.busy() == [] == mgr.unsure())
        assert mgr.alerts()[-1] == "late_stop" and mgr.takes.current is None and len(mgr.events()) == stops
        assert not here.state.recording
    finally:
        await mgr.stop()


async def test_a_new_take_calls_the_late_stop_off(tmp_path, monkeypatch):
    mgr = await together(tmp_path, monkeypatch)
    try:
        cam = mgr.cameras[1]
        await mgr.record_all(True)
        cam.state.connected = False
        cam.rolling.lost()
        await mgr.record_all(False)
        assert cam.rolling.stop_due
        await mgr.record_all(True)
        assert not cam.rolling.stop_due
        cam.state.connected = True
        cam.notify()
        await asyncio.sleep(0.3)
        assert cam._films and not mgr._late
    finally:
        await mgr.stop()


async def test_the_alarm_and_the_take_when_one_stops_by_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(rolling, "START_SETTLE", 0.0)
    monkeypatch.setattr(rolling, "SETTLE", 0.1)
    mgr = await together(tmp_path, monkeypatch, stop_after=0.5)
    try:
        await mgr.record_all(True)
        await wait_for(lambda: mgr.alerts() == ["stopped"])
        assert mgr.takes.current and mgr.busy() == ["recording"]      # the other one goes on
        await mgr.record_all(False)
        await asyncio.sleep(0.3)
        assert mgr.alerts() == ["stopped"] and mgr.takes.current is None
    finally:
        await mgr.stop()


async def test_nothing_waits_for_ever(tmp_path, monkeypatch):
    monkeypatch.setattr(rolling, "HOLD", 0.4)
    mgr = await together(tmp_path, monkeypatch)
    try:
        cam = mgr.cameras[1]
        await mgr.record_all(True)
        await mgr.record_one(mgr.cameras[0], False)
        cam.state.connected = False
        cam.rolling.lost()
        cam.notify()
        assert mgr.takes.current and mgr.busy() == ["recording"] == mgr.unsure()
        await wait_for(lambda: mgr.busy() == [])
        assert mgr.takes.current is None and mgr.unsure() == ["recording"]
    finally:
        await mgr.stop()


async def test_what_was_recording_is_remembered_over_a_restart(tmp_path, monkeypatch):
    note = tmp_path / "recording.json"
    mgr = await together(tmp_path, monkeypatch)
    await mgr.record_all(True)
    mgr.save()
    assert json.loads(note.read_text())["cameras"] == ["s0", "s1"]
    kept = note.read_text()
    await mgr.record_all(False)
    assert not note.exists()
    await mgr.stop()
    note.write_text(kept)           # as after a crash
    again = CameraManager(tmp_path / "config.json")
    again.load()
    assert again.busy() == ["recording"] == again.unsure()
    again.start()
    try:
        await wait_for(lambda: all(c.state.connected for c in again.cameras))
        assert again.busy() == [] == again.unsure() and not note.exists()
    finally:
        await again.stop()
    note.write_text(json.dumps({"cameras": ["s0"], "ts": (time.time() - 90000) * 1000}))
    old = CameraManager(tmp_path / "config.json")
    old.load()
    assert old.unsure() == []
    note.write_text("[]")
    CameraManager(tmp_path / "config.json").load()
