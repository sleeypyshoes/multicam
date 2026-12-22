"""Touch to focus and the focus settings: A7 IV (fake SDK helper), A7 III (fake libgphoto2), relay and demo."""
import asyncio
from pathlib import Path

import pytest

from multicam.cameras import sony_settings as ss
from multicam.cameras.base import KELVIN_KEY, CameraError, parse_point
from multicam.cameras.gphoto2_usb import GPhoto2Camera, spot_point, spot_value
from multicam.cameras.relay import RelayCamera
from multicam.cameras.simulated import SimulatedCamera
from multicam.cameras.sony_crsdk import SonyCrSdkCamera
from multicam.manager import CameraManager

from test_relay import LOCKED, PRESSES, WIDGETS, FakeWidget, _serve, install_fake_gphoto2, wait_for

BRIDGE = str(Path(__file__).resolve().parents[1] / "tools" / "fake_crsdk_bridge.py")


# ---------------------------------------------------------------- tables
def test_points():
    assert parse_point("0.25,0.5") == (0.25, 0.5)
    for bad in ("", "1", "a,b", "1.2,0.5", "-0.1,0.5", "nan,0.5"):
        with pytest.raises(CameraError):
            parse_point(bad)


def test_tracking_areas_pair_up():
    assert ss.FOCUS_AREAS[0x11] == "Tracking: Wide" and ss.FOCUS_AREAS[0x15] == "Tracking: Spot M"
    assert ss.AREA_OF[0x11] == 1 and ss.TRACKING_OF[0x19] == 0x23
    assert len(set(ss.FOCUS_AREAS)) == len(set(ss.FOCUS_AREAS.values())) == 26


def test_setting_texts_are_distinct():
    for s in ss.SETTINGS:
        if isinstance(s.labels, dict):
            assert len(set(s.labels.values())) == len(s.labels), s.key
    assert ss.ev_text(-1700) == "-1.7" and ss.ev_text(0) == "0" and ss.ev_text(300) == "+0.3"
    assert ss.BY_KEY["focus_mode"].text(99) == "0x63"      # one we don't know still shows


def test_choices_write_out_a_range():
    assert ss.choices({"value": 3, "values": [1, 7, 1], "range": True}) == [1, 2, 3, 4, 5, 6, 7]
    assert ss.choices({"value": 3, "values": [0, 65535, 1], "range": True}) == []


def test_touch_reasons():
    def why(**p):
        return ss.touch_state({k: v if isinstance(v, dict) else {"value": v} for k, v in p.items()})
    assert "manual focus" in why(focus_mode=1, remote_touch_enabled=0)["reason"]
    assert "Touch operation is off" in why(focus_mode=3, remote_touch_enabled=0, touch_operation=1)["reason"]
    assert "half-press" in why(focus_mode=3, remote_touch_enabled=0, s1=2)["reason"]
    assert why(focus_mode=3, remote_touch_enabled=1, touch_function=4)["how"] == "tracking"
    assert why(focus_mode=3, remote_touch_enabled=1, touch_function=3)["how"] == "touch"
    spot = why(focus_mode=3, remote_touch_enabled=0, focus_area=5, af_position={"value": 0, "writable": True})
    assert spot["available"] and spot["how"] == "spot"


def test_a7iii_spot_stays_inside_the_picture():
    assert spot_value("Flexible Spot: M", 0.5, 0.5) == (320 << 16) | 180
    assert spot_value("Flexible Spot: M", 0, 1) == (80 << 16) | 330
    assert spot_value("Flexible Spot: S", 1, 0) == (575 << 16) | 20
    assert spot_point((320 << 16) | 180) == [0.5, 0.5] and spot_point("?") is None


# ---------------------------------------------------------------- A7 IV
@pytest.fixture
async def a7iv():
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": BRIDGE, "ip": "10.0.0.5"})
    cam.start()
    await wait_for(lambda: cam.state.connected and cam.state.touch and cam.state.focus_boxes)
    yield cam
    await cam.stop()


def extra(cam, key):
    return cam.state.get_extra(key)


async def test_a7iv_tap_tracks_and_lets_go(a7iv):
    assert a7iv.state.touch["available"] and a7iv.state.touch["how"] == "tracking"
    assert a7iv.state.touch["reset"] is None
    await a7iv.set_setting("focus_point", "0.25,0.75")
    await wait_for(lambda: a7iv.state.touch["reset"] and a7iv.state.focus_boxes[0]["kind"] == "tracking")
    assert a7iv.state.touch["point"] == [0.25, 0.75] and a7iv.state.touch["reset"] == "Cancel touch focus"
    box = a7iv.state.focus_boxes[0]
    assert box["state"] == "focused" and box["x"] == pytest.approx(0.2) and box["y"] == pytest.approx(0.7)
    await a7iv.set_setting("focus_reset", "1")
    await wait_for(lambda: a7iv.state.touch["reset"] is None)
    assert a7iv.state.touch["point"] is None


async def test_a7iv_focus_settings(a7iv):
    assert extra(a7iv, "focus_mode")["value"] == "AF-C" and extra(a7iv, "focus_area")["value"] == "Wide"
    await a7iv.set_setting("tracking", "On")
    assert extra(a7iv, "focus_area")["value"] == "Tracking: Wide" and extra(a7iv, "tracking")["value"] == "On"
    await a7iv.set_setting("focus_area", "Spot S")
    assert extra(a7iv, "tracking")["value"] == "Off"
    await a7iv.set_setting("recognition_target", "Animal")
    await a7iv.set_setting("subject_recognition", "Off")
    assert extra(a7iv, "recognition_target")["value"] == "Animal"
    assert extra(a7iv, "subject_recognition")["value"] == "Off"
    await a7iv.set_setting("af_hold", "On")
    await wait_for(lambda: extra(a7iv, "af_hold")["value"] == "On")
    await a7iv.set_setting("af_hold", "Off")
    assert extra(a7iv, "af_transition_speed") is None      # not reported by the camera, so not shown


async def test_a7iv_manual_focus_locks_autofocus_things(a7iv):
    assert extra(a7iv, "focus_nudge")["readonly"]
    await a7iv.set_setting("focus_mode", "MF")
    assert not a7iv.state.touch["available"] and "manual focus" in a7iv.state.touch["reason"]
    for key in ("focus_area", "autofocus", "tracking"):
        assert extra(a7iv, key)["readonly"] and extra(a7iv, key)["hint"], key
    assert not extra(a7iv, "focus_nudge")["readonly"]
    await a7iv.set_setting("focus_nudge", "Near 3")
    with pytest.raises(CameraError, match="manual focus"):
        await a7iv.set_setting("focus_point", "0.5,0.5")
    with pytest.raises(CameraError, match="manual focus"):
        await a7iv.set_setting("focus_area", "Wide")


async def test_a7iv_focus_wheel(a7iv):
    """Moving the wheel goes to manual focus first, and uses the position made for filming."""
    await wait_for(lambda: a7iv.state.lens)
    w = extra(a7iv, "focus_position")
    assert a7iv.state.lens == "FE 24-50mm F2.8 G" and not w["readonly"] and "switches to manual" in w["hint"]
    assert w["scale"] == [[0, 0.19], [30000, 1.0], [65535, None]] and (w["min"], w["max"]) == (0, 65535)
    await a7iv.set_setting("focus_position", "40000")
    await wait_for(lambda: extra(a7iv, "focus_position")["value"] == "40000")
    assert extra(a7iv, "focus_mode")["value"] == "MF"
    assert a7iv._props["follow_focus"]["value"] == 40000 and a7iv._props["focus_position"]["value"] == 23000
    await a7iv.set_setting("focus_position", "99999")
    await wait_for(lambda: extra(a7iv, "focus_position")["value"] == "65535")
    with pytest.raises(CameraError, match="isn't a focus position"):
        await a7iv.set_setting("focus_position", "far")


async def test_a7iv_focus_wheel_with_an_older_helper_or_lens(a7iv):
    """Without the filming position the other one is used, in percent: its numbers aren't the lens table's."""
    a7iv._props = {k: v for k, v in a7iv._props.items() if not k.startswith("follow_focus")}
    a7iv._refresh_extra()
    w = extra(a7iv, "focus_position")
    assert not w["readonly"] and w["scale"] == [] and a7iv._wheel_prop() == "focus_position"


async def test_a7iv_focus_mode_locked_on_the_lens(a7iv):
    await a7iv._send({"cmd": "lock", "prop": "focus_mode"})
    await wait_for(lambda: extra(a7iv, "focus_mode")["readonly"])
    w = extra(a7iv, "focus_position")
    assert w["readonly"] and "AF/MF switch" in w["hint"]      # autofocus would pull the focus straight back
    with pytest.raises(CameraError, match="AF/MF switch"):
        await a7iv.set_setting("focus_position", "40000")


def test_touch_locked_says_to_look_at_the_lens():
    locked = {"focus_mode": {"value": 3, "values": [], "writable": False}, "remote_touch_enabled": {"value": 0}}
    assert "AF/MF switch" in ss.touch_state(locked)["reason"]


def test_lens_scale():
    assert ss.lens_scale([[65535, 0xFFFFFFFF], [0, 19]]) == [[0, 0.19], [65535, None]]
    assert ss.lens_scale([]) == [] and ss.lens_scale([[5, 100]]) == [] and ss.lens_scale([[0, 0], [9, 0]]) == []


async def test_a7iv_says_when_a_setting_did_not_take(a7iv, monkeypatch):
    monkeypatch.setattr("multicam.cameras.sony_crsdk.CONFIRM_WAIT", 0.3)
    await a7iv._send({"cmd": "stick", "prop": "focus_mode"})
    with pytest.raises(CameraError, match=r"didn't change.*still AF-C"):
        await a7iv.set_setting("focus_mode", "AF-S")


async def test_a7iv_spot_when_touch_is_off(a7iv):
    """Touch switched off in the camera: a tap moves the focus area instead, and can be put back."""
    await a7iv.set_setting("touch_operation", "Off")
    assert a7iv.state.touch["available"] and a7iv.state.touch["how"] == "spot"
    await a7iv.set_setting("focus_point", "0.5,0.25")
    assert extra(a7iv, "focus_area")["value"] == "Spot M" and a7iv.state.touch["reset"] == "Back to Wide"
    await wait_for(lambda: a7iv._props["af_position"]["value"] == (320 << 16) | 120)
    await a7iv.set_setting("focus_reset", "1")
    assert extra(a7iv, "focus_area")["value"] == "Wide" and a7iv.state.touch["reset"] is None


async def test_a7iv_recording_is_what_the_camera_says(a7iv, monkeypatch):
    await a7iv.set_recording(True)
    assert a7iv.state.recording
    await a7iv.set_recording(False)
    assert not a7iv.state.recording
    monkeypatch.setattr("multicam.cameras.sony_crsdk.CONFIRM_WAIT", 0.3)
    await a7iv._send({"cmd": "stick", "prop": "recording"})
    with pytest.raises(CameraError, match="didn't start"):
        await a7iv.set_recording(True)
    assert not a7iv.state.recording


async def test_a7iv_kelvin(a7iv):
    await a7iv.set_setting(KELVIN_KEY, "4320")
    assert a7iv.state.settings["white_balance"] == "Kelvin" and extra(a7iv, KELVIN_KEY)["value"] == "4300"


async def test_a7iv_other_settings(a7iv):
    assert extra(a7iv, "movie_format")["value"] == "XAVC S-I HD" and extra(a7iv, "movie_format")["group"] == "Movie"
    assert extra(a7iv, "movie_setting")["value"] == "93M 4:2:2 10-bit" and extra(a7iv, "movie_setting")["readonly"]
    assert extra(a7iv, "overheating")["type"] == "text" and extra(a7iv, "overheating")["value"] == "Normal"
    for key, value in (("movie_format", "XAVC S 4K"), ("picture_profile", "PP8"), ("look_contrast", "+4"),
                       ("wb_shift_ab", "A1.5"), ("audio_recording", "Off")):
        await a7iv.set_setting(key, value)
        assert extra(a7iv, key)["value"] == value
    assert a7iv._props["wb_shift_ab"]["value"] == 198 and a7iv._props["look_contrast"]["value"] == 4


# ---------------------------------------------------------------- A7 III
def a7iii_focus(monkeypatch, area="Wide", mode="AF-C"):
    install_fake_gphoto2(monkeypatch)
    WIDGETS["focusmode"] = FakeWidget(mode, ["Manual", "Automatic", "AF-C"])
    WIDGETS["focusarea"] = FakeWidget(area, ["Wide", "Zone", "Center", "Flexible Spot: S", "Flexible Spot: M",
                                             "Flexible Spot: L", "Expand Flexible Spot"])
    WIDGETS["d232"] = FakeWidget(str((320 << 16) | 180))


async def test_a7iii_tap_switches_to_a_spot_and_back(monkeypatch):
    a7iii_focus(monkeypatch, area="Zone")
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.touch)
        assert cam.state.touch["available"] and cam.state.touch["reset"] is None
        await cam.set_setting("focus_point", "0.25,0.5")
        assert WIDGETS["focusarea"].value == "Flexible Spot: M"
        assert WIDGETS["d232"].value == str((160 << 16) | 180)
        assert cam.state.touch["point"] == [0.25, 0.5] and cam.state.touch["reset"] == "Back to Zone"
        assert not any(name == "autofocus" for name, _ in PRESSES)     # AF-C refocuses by itself
        await cam.set_setting("focus_reset", "1")
        assert WIDGETS["focusarea"].value == "Zone" and cam.state.touch["reset"] is None
    finally:
        await cam.stop()


async def test_a7iii_single_af_is_pressed_and_manual_refused(monkeypatch):
    a7iii_focus(monkeypatch, area="Flexible Spot: S", mode="Automatic")
    cam = GPhoto2Camera("usb", "A7 III", {"fps": 20})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.touch)
        await cam.set_setting("focus_point", "0.5,0.5")
        assert WIDGETS["focusarea"].value == "Flexible Spot: S"        # already a spot: left as it is
        assert [v for n, v in PRESSES if n == "autofocus"] == [1, 0]
        LOCKED.add("d232")
        monkeypatch.setattr("multicam.cameras.gphoto2_usb.READBACK_WAIT", 0.2)
        with pytest.raises(CameraError, match="didn't move"):
            await cam.set_setting("focus_point", "0.7,0.7")
        await cam.set_setting("focus_mode", "Manual")
        assert not cam.state.touch["available"]
        with pytest.raises(CameraError, match="manual focus"):
            await cam.set_setting("focus_point", "0.5,0.5")
    finally:
        await cam.stop()


# ---------------------------------------------------------------- relay, demo and the page's events
async def test_tap_through_a_relay_box(unused_tcp_port):
    box = CameraManager(None)
    box.config["cameras"] = [{"id": "sim", "name": "Cam", "driver": "simulated", "options": {}}]
    box.load()
    runner = await _serve(box, unused_tcp_port)
    cam = RelayCamera("r1", "Cam", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.touch and cam.state.focus_boxes)
        await cam.set_setting("focus_point", "0.2,0.3")
        assert box.get("sim").state.touch["point"] == [0.2, 0.3] and cam.state.touch["point"] == [0.2, 0.3]
        await wait_for(lambda: cam.state.focus_boxes[0]["x"] == pytest.approx(0.15))
        cam.state.touch = None      # a box from before touch to focus
        with pytest.raises(CameraError, match="relay box|can't focus"):
            await cam.set_setting("focus_point", "0.2,0.3")
    finally:
        await cam.stop()
        await runner.cleanup()


async def test_moving_boxes_are_sent_on_their_own():
    m = CameraManager(None)
    m.config["cameras"] = [{"id": "sim", "name": "Cam", "driver": "simulated", "options": {}}]
    m.load()
    cam = m.get("sim")
    events = []
    m.add_listener(events.append)
    try:
        cam.set_focus_boxes([{"kind": "focus", "state": "focused", "x": .1, "y": .1, "w": .1, "h": .1}])
        mine = [e for e in events if e["type"] == "focus_boxes"]
        assert len(mine) == 1 and mine[0]["camera_id"] == "sim" and mine[0]["boxes"][0]["x"] == .1
        cam.set_focus_boxes(list(cam.state.focus_boxes))      # the same again: nothing to send
        assert len([e for e in events if e["type"] == "focus_boxes"]) == 1
    finally:
        await cam.stop()


async def test_demo_camera_touch():
    cam = SimulatedCamera("s", "Demo", {})
    await cam.set_setting("focus_point", "0.5,0.5")
    assert cam.state.touch["reset"]
    await cam.set_setting("focus_mode", "Manual")
    assert not cam.state.touch["available"] and extra(cam, "focus_area")["readonly"]
    with pytest.raises(CameraError):
        await cam.set_setting("focus_point", "0.5,0.5")
