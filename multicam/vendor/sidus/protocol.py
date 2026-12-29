"""Aputure and amaran ("Sidus") light commands: 10 bytes, of which the first is a checksum and the last the kind. Brightness is 0 to 1000."""

from __future__ import annotations

import re
from typing import Any

OPCODE = 0x26
COMPANY = 0x0211      # Telink, whose Bluetooth chip many of these lights have
EFFECTS = (0x07, 0x21, 0x22)      # one of its own is on: older ones, along the light (effects.py) and of the whole light
ASK, POWER, HSI, CCT = 0x0E, 0x8C, 0x81, 0x82


def _within(value: float, low: int, high: int) -> int:
    return max(low, min(high, round(value)))


def _message(kind: int, fields: int = 0) -> bytes:
    """``fields``: bits 0 to 71, the lowest byte of which the checksum takes."""
    rest = fields.to_bytes(9, "little")[1:] + bytes([kind])
    return bytes([OPCODE, sum(rest) & 0xFF]) + rest


def ask() -> bytes:
    return _message(ASK)


def power(on: bool) -> bytes:
    return _message(POWER, int(on) << 64)


def cct(kelvin: float, percent: float) -> bytes:
    tens = _within(int(kelvin + 5) // 10, 80, 2000)
    fields = _within(percent * 10, 0, 1000) << 62 | 10 << 45      # 10: neither green nor magenta
    fields |= tens << 52 if tens < 1001 else ((tens - 1000) & 0x3FF) << 52 | 1 << 42
    return _message(CCT, fields)


def hsi(hue: float, saturation: float, percent: float) -> bytes:
    return _message(HSI, _within(percent * 10, 0, 1000) << 62 | _within(hue, 0, 360) << 53 | _within(saturation, 0, 100) << 46)


def read(access: bytes) -> dict[str, Any] | None:
    """What a light says about itself, in the words of meshlight's decode_status, and whether it is on. None: not such an answer."""
    if len(access) == 13 and access[:3] == bytes([0xC0 | OPCODE]) + COMPANY.to_bytes(2, "little"):
        said = access[3:]
    elif len(access) == 11 and access[0] == OPCODE:
        said = access[1:]
    else:
        return None
    if said[0] != sum(said[1:]) & 0xFF:
        return None
    fields, kind = int.from_bytes(said[:9], "little"), said[9] & 0x7F
    out = {"on": bool(fields >> 8 & 1), "intensity": min(100, round((fields >> 62 & 0x3FF) / 10))}
    if kind == CCT & 0x7F:
        return {**out, "type": "cct", "kelvin": ((fields >> 52 & 0x3FF) + 1000 * (fields >> 42 & 1)) * 10}
    if kind in EFFECTS:
        return {"type": "effect"}      # a real MT Pro repeats one of the messages it was told: its bits aren't as below, and don't say "on"
    if kind == HSI & 0x7F:
        return {**out, "type": "hsi", "hue": min(360, fields >> 53 & 0x1FF), "sat": min(100, fields >> 46 & 0x7F)}
    return None


def uid(device_uuid: bytes) -> str | None:
    """The BT UID that a free light shows in its own menu, from what it advertises, or None if it isn't one of these.
    Seen on two MT Pros: the 16 bytes are the text 000F5-F5E8E5 and four times 0x0F."""
    device_uuid = bytes(device_uuid)
    found = re.fullmatch(rb"[0-9A-F]{5}-([0-9A-F]{6})\x0f{4}", device_uuid)
    return found[1].decode() if found else None
