"""Battery time left and card space: the shared estimator and conversions, and what each driver reports."""
import asyncio

import pytest

from multicam.cameras.base import Camera
from multicam.cameras.runtime import (BatteryEstimator, bitrate_from_text, level_for, minutes_from_bytes,
                                      same_storage, storage_info)


# ---------------------------------------------------------------- battery estimator
def feed(est, start_pct, pct_per_min, minutes, every=10, t0=0.0):
    """Readings every ``every`` seconds of a battery falling steadily, whole percent like a camera."""
    t = t0
    while t <= t0 + minutes * 60:
        est.add(t, int(start_pct - pct_per_min * (t - t0) / 60))
        t += every
    return t - every


def test_estimating_until_enough_history():
    est = BatteryEstimator()
    now = feed(est, 80, 0.5, 3)               # 3 minutes, 1.5 % gone
    assert est.estimate(now) == {"minutes": None, "state": "estimating"}


def test_linear_drain_gives_time_left():
    est = BatteryEstimator()
    now = feed(est, 80, 0.5, 12)              # 0.5 % a minute: 80 % -> 74 % in 12 min
    e = est.estimate(now)
    assert e["state"] == "estimate"
    # 74 % left at 0.5 %/min = about 148 min (whole-percent readings make it a little rough)
    assert 135 <= e["minutes"] <= 160


def test_window_forgets_old_rate():
    est = BatteryEstimator()
    t = feed(est, 90, 0.2, 20)                # slow drain (idle)...
    now = feed(est, est.samples[-1][1], 2.0, 15, t0=t + 10)   # ... then fast (recording)
    e = est.estimate(now)
    left = est.samples[-1][1]
    assert e["state"] == "estimate"
    assert abs(e["minutes"] - left / 2.0) < left / 2.0 * 0.25   # follows the recent 2 %/min


def test_steady_when_not_draining():
    est = BatteryEstimator()
    for t in range(0, 16 * 60, 30):
        est.add(t, 100)
    assert est.estimate(16 * 60)["state"] == "steady"


def test_rise_resets_charge_or_swap():
    est = BatteryEstimator()
    now = feed(est, 40, 1.0, 10)
    assert est.estimate(now)["state"] == "estimate"
    est.add(now + 10, 95)                     # fresh battery
    assert len(est.samples) == 1
    assert est.estimate(now + 20)["state"] == "estimating"


def test_charging_state():
    est = BatteryEstimator()
    feed(est, 60, 1.0, 10)
    est.add(700, 51, charging=True)
    assert est.estimate(700) == {"minutes": None, "state": "charging"}
    assert not est.samples


def test_repeated_values_are_thinned():
    est = BatteryEstimator()
    for t in range(0, 60):
        est.add(t, 50)
    assert len(est.samples) == 2              # one at 0 s, the next 30 s later


def test_camera_battery_time_native_and_estimate():
    cam = Camera("c", "Cam")
    assert cam.battery_time() is None
    cam.state.connected = True
    cam.state.battery = 70
    for i in range(0, 13):
        cam.state.battery = 70 - i
        cam.sample_battery(now=i * 60.0)
    bt = cam.battery_time(now=12 * 60.0)
    assert bt["state"] == "estimate" and 50 <= bt["minutes"] <= 64   # 58 % at 1 %/min
    cam.state.battery_minutes = 95            # the camera's own figure wins
    assert cam.battery_time() == {"minutes": 95, "state": "native"}
    d = cam.to_dict()["state"]
    assert d["battery_time"] == {"minutes": 95, "state": "native"}
    assert "storage" in d and "box_power" in d and "charging" in d


# ---------------------------------------------------------------- card space
@pytest.mark.parametrize("text, mbps", [
    ("XAVC S 4K 100M 4:2:0 8bit", 100), ("60M", 60), ("50 Mbps", 50), ("XAVC S HD 50p 50M", 50),
    ("16M", 16), ("XAVC HS 4K 200M 4:2:2 10bit", 200), ("140 Mbit/s", 140), (100, 100),
    ("4K 25p", None), ("L 24MP", None), ("", None), (None, None),
])
def test_bitrate_from_text(text, mbps):
    assert bitrate_from_text(text) == mbps


def test_minutes_from_bytes():
    # 100 Mbit/s = 12.5 MB/s = 750 MB a minute
    assert minutes_from_bytes(750_000_000, 100) == pytest.approx(1.0)
    assert minutes_from_bytes(64e9, 100) == pytest.approx(85.33, abs=0.01)
    assert minutes_from_bytes(64e9, 50) == pytest.approx(170.67, abs=0.01)
    assert minutes_from_bytes(0, 100) == 0


def test_storage_info_levels_and_default_bitrate():
    s = storage_info(free_bytes=6e9)          # no bitrate known: 100 Mbit/s, marked approximate
    assert s["approx"] and s["bitrate_mbps"] == 100 and s["minutes"] == 8.0 and s["level"] == "low"
    s = storage_info(free_bytes=6e9, bitrate_mbps=50)
    assert not s["approx"] and s["minutes"] == 16.0 and s["level"] == "ok"
    assert storage_info(seconds=150)["level"] == "critical"
    assert storage_info(seconds=72 * 60)["minutes"] == 72.0
    assert storage_info(status="No card") ["level"] == "critical"
    assert level_for(None) is None and level_for(9.9) == "low" and level_for(2.9) == "critical"


def test_same_storage_ignores_seconds():
    a = storage_info(seconds=600)
    assert same_storage(a, storage_info(seconds=630))
    assert not same_storage(a, storage_info(seconds=540))
    assert same_storage(None, None) and not same_storage(a, None)


# ---------------------------------------------------------------- drivers
def test_sony_remote_api_storage_and_charging():
    from multicam.cameras.sony_remote_api import SonyRemoteApiCamera

    cam = SonyRemoteApiCamera("a7", "A7 III", {"endpoint": "http://x"})
    ev = [None] * 11
    ev[2] = {"type": "batteryInfo", "batteryInfo": [{"levelNumer": 3, "levelDenom": 4, "additionalStatus": "charging"}]}
    ev[10] = [{"type": "storageInformation", "storageID": "Memory Card 1", "recordTarget": True,
               "numberOfRecordableImages": 812, "recordableTime": 72, "storageDescription": ""}]
    assert cam._apply_event(ev)
    assert cam.state.battery == 75 and cam.state.charging is True
    assert cam.state.storage["minutes"] == 72 and cam.state.storage["shots"] == 812
    ev[10] = [{"type": "storageInformation", "storageID": "No Media", "recordTarget": True,
               "numberOfRecordableImages": -1, "recordableTime": -1}]
    cam._apply_event(ev)
    assert cam.state.storage["status"] == "No card" and cam.state.storage["level"] == "critical"


def test_dji_card_and_charging():
    from multicam.cameras.dji_osmo import battery_charging, card_from_status

    c = card_from_status({"total_mb": 61000, "free_mb": 30000, "time_left": 2520, "shots_left": 9000})
    assert c["minutes"] == 42 and c["free_gb"] == 30.0 and not c["approx"]
    c = card_from_status({"total_mb": 61000, "free_mb": 30000, "time_left": 0})   # photo mode
    assert c["approx"] and c["minutes"] == 40.0
    assert card_from_status({"total_mb": 0, "free_mb": 0, "time_left": 0})["status"] == "No card"
    assert battery_charging({"current": -900}) is False
    assert battery_charging({"current": 1200}) is True


def test_crsdk_card_and_battery_props():
    from multicam.cameras.sony_crsdk import SonyCrSdkCamera, card_from_props

    c = card_from_props({"slot1_status": {"value": 0}, "slot1_time": {"value": 4320}, "slot1_shots": {"value": 1500}})
    assert c["minutes"] == 72 and c["slot"] == "Slot 1"
    c = card_from_props({"slot1_status": {"value": 1}, "slot2_status": {"value": 0}, "slot2_time": {"value": 600}})
    assert c["minutes"] == 10 and c["slot"] == "Slot 2"
    assert card_from_props({"slot1_status": {"value": 1}})["status"] == "No card"
    assert card_from_props({"iso": {"value": 1}}) is None

    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"ip": "1.2.3.4"})
    cam.apply_props({"battery": {"value": 64}, "battery_minutes": {"value": 0xFFFFFFFF},
                     "battery_level": {"value": 0x00010003}, "slot1_status": {"value": 0},
                     "slot1_time": {"value": 120}})
    assert cam.state.battery == 64 and cam.state.battery_minutes is None
    assert cam.state.charging is True                 # on USB power
    assert cam.state.storage["level"] == "critical"   # 2 minutes
    cam.apply_props({"battery": {"value": 88}, "battery_unit": {"value": 1}})
    assert cam.state.battery_minutes == 88            # this body shows minutes


async def test_simulated_card_fills_while_recording():
    from multicam.cameras.simulated import SimulatedCamera

    cam = SimulatedCamera("s", "Sim", {"index": 2, "fps": 5})
    cam.start()
    try:
        for _ in range(100):
            if cam.state.connected:
                break
            await asyncio.sleep(0.05)
        assert cam.state.storage["level"] == "low" and cam.state.storage["minutes"] == 8.0
    finally:
        await cam.stop()
