"""A relay box's own power: is its supply holding up, and how long will its battery last?

Two sources, both optional:

* ``vcgencmd get_throttled`` (any Raspberry Pi): the firmware's under-voltage and throttling flags. A battery
  HAT without a fuel gauge (such as Waveshare's Li-ion Battery HAT) gives no other sign of a flat battery,
  so under-voltage is the warning.
* An INA219 power monitor on I2C bus 1 at 0x40-0x45 (Waveshare UPS HAT (C) answers at 0x43): battery
  voltage and current, so a percentage, a time left and whether it is charging.

Everything here degrades quietly: on a PC, or a Pi with neither, :meth:`BoxPower.read` returns None.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from typing import Any, Callable

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ throttling flags
THROTTLE_BITS = {
    0: "under_voltage_now", 1: "freq_capped_now", 2: "throttled_now", 3: "temp_limit_now",
    16: "under_voltage_since_boot", 17: "freq_capped_since_boot", 18: "throttled_since_boot",
    19: "temp_limit_since_boot",
}
SYSFS_THROTTLED = "/sys/devices/platform/soc/soc:firmware/get_throttled"
LOW_HOLD = 60.0   # seconds "Low power" stays up after the last under-voltage seen


def parse_throttled(text: str | None) -> dict[str, Any] | None:
    """``throttled=0x50005`` (vcgencmd) or ``50005`` (sysfs, hex) -> the flags by name, and the raw value."""
    if not text:
        return None
    m = re.search(r"0x([0-9a-fA-F]+)", text) or re.search(r"\b([0-9a-fA-F]+)\b", text.strip())
    if not m:
        return None
    value = int(m.group(1), 16)
    flags: dict[str, Any] = {name: bool(value >> bit & 1) for bit, name in THROTTLE_BITS.items()}
    flags["raw"] = f"0x{value:x}"
    return flags


def read_throttled(run: Callable[..., Any] = subprocess.run) -> dict[str, Any] | None:
    try:
        out = run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3)
        if getattr(out, "returncode", 1) == 0:
            parsed = parse_throttled(out.stdout)
            if parsed is not None:
                return parsed
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with open(SYSFS_THROTTLED, encoding="ascii") as f:
            return parse_throttled(f.read())
    except OSError:
        return None


# ------------------------------------------------------------------ INA219
INA219_ADDRESSES = range(0x40, 0x46)
REG_CONFIG, REG_SHUNT, REG_BUS = 0x00, 0x01, 0x02
DEFAULT_SHUNT_OHMS = 0.1      # Waveshare UPS HAT (C); the (A) and (B) use 0.01
DEFAULT_CAPACITY_MAH = 1000   # Waveshare UPS HAT (C): one 1000 mAh cell
CHARGING_MA = 20              # more than this flowing into the battery = charging

# Resting voltage of one Li-ion / Li-po cell against charge left, roughly.
LIION_CURVE = [(3.00, 0), (3.30, 5), (3.50, 10), (3.60, 18), (3.70, 35), (3.75, 48), (3.80, 58),
               (3.85, 66), (3.90, 74), (4.00, 85), (4.10, 94), (4.20, 100)]


def liion_percent(volts: float, cells: int = 1) -> int:
    """Charge left of a Li-ion pack from its voltage (``cells`` in series), by LIION_CURVE."""
    v = volts / max(1, cells)
    if v <= LIION_CURVE[0][0]:
        return 0
    for (v0, p0), (v1, p1) in zip(LIION_CURVE, LIION_CURVE[1:]):
        if v <= v1:
            return int(round(p0 + (p1 - p0) * (v - v0) / (v1 - v0)))
    return 100


def cells_for(volts: float) -> int:
    """1S packs read up to 4.2 V, 2S up to 8.4 V (UPS HAT (A)/(B)), 3S up to 12.6 V."""
    return 1 if volts < 5.0 else 2 if volts < 9.0 else 3


def _swap16(word: int) -> int:
    """SMBus reads words little-endian; the INA219 sends big-endian."""
    return ((word & 0xFF) << 8) | (word >> 8)


class RawI2C:
    """Just enough of smbus2.SMBus (read_word_data) over /dev/i2c-N, for boxes without smbus2."""

    I2C_SLAVE = 0x0703

    def __init__(self, bus: int = 1):
        self.fd = os.open(f"/dev/i2c-{bus}", os.O_RDWR)

    def read_word_data(self, addr: int, reg: int) -> int:
        import fcntl

        fcntl.ioctl(self.fd, self.I2C_SLAVE, addr)
        os.write(self.fd, bytes([reg]))
        data = os.read(self.fd, 2)
        if len(data) != 2:
            raise OSError("short read")
        return data[0] | data[1] << 8      # little-endian, like SMBus

    def close(self) -> None:
        os.close(self.fd)


def open_bus(bus: int = 1):
    """smbus2 if it's installed, else the built-in reader. None if there's no I2C bus."""
    try:
        from smbus2 import SMBus  # type: ignore

        return SMBus(bus)
    except ImportError:
        pass
    except OSError:
        return None
    try:
        return RawI2C(bus)
    except OSError:
        return None


class INA219:
    """Reads an INA219 without changing its setup: the bus and shunt voltage registers need no calibration."""

    def __init__(self, bus, addr: int, shunt_ohms: float = DEFAULT_SHUNT_OHMS):
        self.bus, self.addr, self.shunt_ohms = bus, addr, shunt_ohms

    def _reg(self, reg: int) -> int:
        return _swap16(self.bus.read_word_data(self.addr, reg))

    def bus_volts(self) -> float:
        return (self._reg(REG_BUS) >> 3) * 0.004

    def current_ma(self) -> float:
        """Signed: positive into the battery (charging), negative out of it."""
        raw = self._reg(REG_SHUNT)
        if raw & 0x8000:
            raw -= 0x10000
        shunt_mv = raw * 0.01
        return shunt_mv / self.shunt_ohms

    @classmethod
    def find(cls, bus, shunt_ohms: float = DEFAULT_SHUNT_OHMS) -> "INA219 | None":
        """The first INA219-like device answering at 0x40-0x45 with a believable battery voltage."""
        for addr in INA219_ADDRESSES:
            try:
                dev = cls(bus, addr, shunt_ohms)
                dev._reg(REG_CONFIG)
                volts = dev.bus_volts()
            except OSError:
                continue
            if 2.5 <= volts <= 13.0:
                return dev
        return None


class BoxPower:
    """What a relay box knows about its own power. :meth:`read` blocks briefly: run it in a thread."""

    RESCAN = 300.0   # seconds between looks for a power monitor when none was found

    def __init__(self, capacity_mah: float = DEFAULT_CAPACITY_MAH, shunt_ohms: float = DEFAULT_SHUNT_OHMS,
                 bus_factory: Callable[[], Any] | None = open_bus,
                 throttled: Callable[[], dict[str, Any] | None] = read_throttled,
                 clock: Callable[[], float] = time.monotonic):
        self.capacity_mah, self.shunt_ohms = capacity_mah, shunt_ohms
        self._bus_factory, self._throttled, self._clock = bus_factory, throttled, clock
        self._bus = None
        self._ina: INA219 | None = None
        self._last_scan: float | None = None
        self._last_low: float | None = None
        self._uv_since_boot_seen: bool | None = None
        self._current_avg: float | None = None

    def _find_monitor(self, now: float) -> None:
        if self._ina is not None or self._bus_factory is None:
            return
        if self._last_scan is not None and now - self._last_scan < self.RESCAN:
            return
        self._last_scan = now
        try:
            self._bus = self._bus or self._bus_factory()
            if self._bus is not None:
                self._ina = INA219.find(self._bus, self.shunt_ohms)
        except Exception as exc:  # noqa: BLE001 - a missing or odd I2C bus mustn't stop the box
            log.info("box power: no I2C power monitor (%s)", exc)
            self._ina = None
        if self._ina is not None:
            log.info("box power: INA219 power monitor at 0x%02x", self._ina.addr)

    def read_ups(self) -> dict[str, Any] | None:
        if self._ina is None:
            return None
        try:
            volts = self._ina.bus_volts()
            current = self._ina.current_ma()
        except OSError as exc:
            log.info("box power: power monitor stopped answering (%s)", exc)
            self._ina = None
            self._last_scan = None
            return None
        # Smooth the current: it jumps with the Pi's load, and the time left shouldn't.
        self._current_avg = current if self._current_avg is None else self._current_avg * 0.8 + current * 0.2
        avg = self._current_avg
        cells = cells_for(volts)
        percent = liion_percent(volts, cells)
        charging = avg > CHARGING_MA
        minutes = None
        if avg < -CHARGING_MA:
            minutes = int(self.capacity_mah * percent / 100 / -avg * 60)
        return {"volts": round(volts, 2), "current_ma": int(round(avg)), "percent": percent,
                "charging": charging, "minutes": minutes, "address": f"0x{self._ina.addr:02x}"}

    def read(self) -> dict[str, Any] | None:
        now = self._clock()
        self._find_monitor(now)
        th = self._throttled() if self._throttled else None
        ups = self.read_ups()
        if th is None and ups is None:
            return None
        if th is not None:
            uv_boot = th["under_voltage_since_boot"]
            # The "now" bit only shows while the dip lasts, so a new "since boot" flag counts too.
            if th["under_voltage_now"] or (uv_boot and self._uv_since_boot_seen is False):
                self._last_low = now
            self._uv_since_boot_seen = uv_boot
        messages = []
        low_supply = self._last_low is not None and now - self._last_low < LOW_HOLD
        if low_supply:
            messages.append("Supply voltage too low")
        low_battery = ups is not None and not ups["charging"] and ups["percent"] <= 10
        if low_battery:
            messages.append(f"Box battery {ups['percent']}%")
        return {
            "low": low_supply or low_battery,
            "message": " · ".join(messages) or None,
            "throttled": th,
            "ups": ups,
        }
