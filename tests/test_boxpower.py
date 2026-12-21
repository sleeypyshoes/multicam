"""Relay box power: throttling flags, INA219 readings (with a fake I2C bus), and the low-power warning."""
import subprocess
import types

import pytest

from multicam import boxpower
from multicam.boxpower import (INA219, BoxPower, cells_for, liion_percent, parse_throttled, read_throttled)


# ---------------------------------------------------------------- vcgencmd get_throttled
def test_parse_throttled_flags():
    f = parse_throttled("throttled=0x50005\n")
    assert f["raw"] == "0x50005"
    assert f["under_voltage_now"] and f["throttled_now"] and not f["freq_capped_now"]
    assert f["under_voltage_since_boot"] and f["throttled_since_boot"] and not f["temp_limit_since_boot"]
    ok = parse_throttled("throttled=0x0")
    assert not any(v for k, v in ok.items() if k != "raw")
    past = parse_throttled("throttled=0x10000")
    assert past["under_voltage_since_boot"] and not past["under_voltage_now"]
    assert parse_throttled("50005")["under_voltage_now"]      # sysfs form: hex, no 0x
    assert parse_throttled("") is None and parse_throttled(None) is None


def test_read_throttled_runs_vcgencmd(monkeypatch):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="throttled=0x1\n")

    assert read_throttled(run)["under_voltage_now"]
    assert calls == [["vcgencmd", "get_throttled"]]

    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(boxpower, "SYSFS_THROTTLED", "/nonexistent/get_throttled")
    assert read_throttled(missing) is None      # a PC: no vcgencmd, no sysfs file


# ---------------------------------------------------------------- INA219
class FakeBus:
    """An I2C bus with INA219s at some addresses. Registers hold big-endian values, read as SMBus words."""

    def __init__(self, devices):
        self.devices = devices   # addr -> {reg: value}

    def read_word_data(self, addr, reg):
        if addr not in self.devices:
            raise OSError(121, "Remote I/O error")
        v = self.devices[addr][reg] & 0xFFFF
        return ((v & 0xFF) << 8) | (v >> 8)   # what SMBus returns for a big-endian register


def ina_regs(volts, current_ma, shunt_ohms=0.1):
    shunt = int(round(current_ma * shunt_ohms / 0.01))      # 10 uV per bit
    return {0x00: 0x399F, 0x01: shunt & 0xFFFF, 0x02: int(round(volts / 0.004)) << 3 | 0b10}


def test_ina219_maths():
    bus = FakeBus({0x43: ina_regs(3.92, -420)})
    dev = INA219(bus, 0x43)
    assert dev.bus_volts() == pytest.approx(3.92, abs=0.004)
    assert dev.current_ma() == pytest.approx(-420, abs=0.2)
    dev2 = INA219(FakeBus({0x42: ina_regs(7.6, 1500, 0.01)}), 0x42, shunt_ohms=0.01)
    assert dev2.current_ma() == pytest.approx(1500, abs=1)


def test_ina219_found_at_first_answering_address():
    bus = FakeBus({0x43: ina_regs(4.0, -300)})
    dev = INA219.find(bus)
    assert dev is not None and dev.addr == 0x43
    assert INA219.find(FakeBus({})) is None
    assert INA219.find(FakeBus({0x40: {0: 0, 1: 0, 2: 0}})) is None   # something else: 0 V isn't a battery


def test_liion_curve():
    assert liion_percent(4.2) == 100 and liion_percent(3.0) == 0 and liion_percent(2.5) == 0
    assert liion_percent(3.75) == 48
    assert 70 <= liion_percent(3.88) <= 74
    assert liion_percent(7.5, cells=2) == liion_percent(3.75)
    assert cells_for(4.1) == 1 and cells_for(7.9) == 2 and cells_for(11.8) == 3


def test_ups_percent_time_left_and_charging():
    regs = ina_regs(3.75, -500)
    bus = FakeBus({0x43: regs})
    p = BoxPower(capacity_mah=1000, bus_factory=lambda: bus, throttled=lambda: parse_throttled("throttled=0x0"))
    r = p.read()
    assert r["ups"]["percent"] == 48 and r["ups"]["address"] == "0x43"
    assert r["ups"]["charging"] is False
    assert r["ups"]["minutes"] == 57          # 480 mAh left at 500 mA
    assert r["low"] is False
    bus.devices[0x43] = ina_regs(3.9, 800)    # plugged in
    for _ in range(10):                       # the current is smoothed
        r = p.read()
    assert r["ups"]["charging"] is True and r["ups"]["minutes"] is None


def test_low_battery_warning():
    bus = FakeBus({0x43: ina_regs(3.45, -600)})
    p = BoxPower(bus_factory=lambda: bus, throttled=lambda: None)
    r = p.read()
    assert r["low"] and r["ups"]["percent"] <= 10 and "Box battery" in r["message"]


def test_under_voltage_warning_holds_then_clears():
    clock = [0.0]
    flags = ["throttled=0x0"]
    p = BoxPower(bus_factory=None, throttled=lambda: parse_throttled(flags[0]), clock=lambda: clock[0])
    assert p.read()["low"] is False
    flags[0] = "throttled=0x50005"            # dipping now
    assert p.read()["low"] is True
    clock[0] = 10
    flags[0] = "throttled=0x50000"            # recovered, but it happened
    r = p.read()
    assert r["low"] is True and r["message"] == "Supply voltage too low"
    clock[0] = 100                            # a while later
    r = p.read()
    assert r["low"] is False and r["throttled"]["under_voltage_since_boot"]


def test_since_boot_flag_already_set_at_start_is_not_a_warning():
    p = BoxPower(bus_factory=None, throttled=lambda: parse_throttled("throttled=0x50000"))
    assert p.read()["low"] is False


def test_brief_dip_between_reads_is_caught():
    clock = [0.0]
    flags = ["throttled=0x0"]
    p = BoxPower(bus_factory=None, throttled=lambda: parse_throttled(flags[0]), clock=lambda: clock[0])
    p.read()
    clock[0] = 5
    flags[0] = "throttled=0x50000"            # the "now" bit came and went between two reads
    assert p.read()["low"] is True


def test_nothing_to_report_on_a_pc():
    p = BoxPower(bus_factory=lambda: None, throttled=lambda: None)
    assert p.read() is None


def test_monitor_that_stops_answering():
    bus = FakeBus({0x43: ina_regs(4.0, -300)})
    p = BoxPower(bus_factory=lambda: bus, throttled=lambda: None)
    assert p.read()["ups"] is not None
    bus.devices.clear()
    assert p.read() is None


async def test_relay_shows_box_power(monkeypatch, unused_tcp_port):
    """The box puts its power on its camera, and the monitor's relay driver mirrors it."""
    import asyncio

    from aiohttp import web

    from multicam.cameras.relay import RelayCamera
    from multicam.manager import CameraManager
    from multicam.relay import watch_power
    from multicam.server import make_app

    box = CameraManager(None)
    box.config["cameras"] = [{"id": "usb", "name": "Box", "driver": "simulated", "options": {"fps": 5}}]
    box.load()
    runner = web.AppRunner(make_app(box))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    power = BoxPower(bus_factory=lambda: FakeBus({0x43: ina_regs(3.75, -500)}),
                     throttled=lambda: parse_throttled("throttled=0x50005"))
    watcher = asyncio.create_task(watch_power(box, power))
    cam = RelayCamera("r", "Box", {"host": f"127.0.0.1:{unused_tcp_port}"})
    cam.start()
    try:
        for _ in range(200):
            if cam.state.connected and cam.state.box_power and cam.state.storage:
                break
            await asyncio.sleep(0.05)
        assert cam.state.box_power["low"] is True
        assert cam.state.box_power["ups"]["percent"] == 48
        assert cam.state.storage["minutes"] == 64.0     # the simulated camera's card, via the box
        assert cam.to_dict()["state"]["battery_time"]["state"] == "estimating"
    finally:
        watcher.cancel()
        await cam.stop()
        await runner.cleanup()
