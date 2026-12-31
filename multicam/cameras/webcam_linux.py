"""The webcams of a Raspberry Pi or another Linux computer, for cameras/webcam.py: which there are, and what each can do.

Only cameras on USB. A Pi has a dozen video devices of its own (its decoder, its camera socket) that aren't webcams.
Asked of the system itself: FFmpeg lists sizes there, but not how many pictures a second each has.
"""

from __future__ import annotations

import logging
import os
import re
import struct
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

ALSA = Path("/usr/share/alsa/alsa.conf")
CAPTURE = 1
CAN_CAPTURE = 0x00000001
# What the camera calls its pictures, and FFmpeg does. The first is the least work here, where a camera has several that are as fast
FORMATS = {b"NV12": "nv12", b"YUYV": "yuyv422", b"MJPG": "mjpeg", b"JPEG": "mjpeg"}
QUERYCAP, ENUM_FMT, FRAMESIZES, FRAMEINTERVALS = (d << 30 | size << 16 | ord("V") << 8 | n for d, n, size in ((2, 0, 104), (3, 2, 64), (3, 74, 44), (3, 75, 52)))


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _usb(node: Path) -> Path | None:
    """The thing in the USB socket that a video or sound device is a part of."""
    try:
        at = (node / "device").resolve()
    except OSError:
        return None
    return next((p for p in (at, *at.parents) if (p / "idVendor").exists()), None)


def _known(usb: Path) -> str:
    return f"{_text(usb / 'idVendor')}:{_text(usb / 'idProduct')}@{usb.name}"


def _number(node: Path) -> int:
    return int(re.sub(r"\D", "", node.name) or 0)


def cameras(sys: Path = Path("/sys/class/video4linux")) -> list[tuple[str, str, str]]:
    """(id, name, what FFmpeg opens) of each. A webcam has more than one video device, and the first is its picture."""
    out = []
    for node in sorted(sys.glob("video*"), key=_number):
        usb = _usb(node)
        if usb is None or _text(node / "index") not in ("", "0"):
            continue
        out.append((_known(usb), _text(usb / "product") or _text(node / "name") or "USB camera", f"/dev/{node.name}"))
    return out


def microphones(sys: Path = Path("/sys/class/sound")) -> list[tuple[str, str, str]]:
    """The same of every sound card that can be recorded from. One of a webcam has the webcam's name."""
    if ALSA.exists():
        os.environ.setdefault("ALSA_CONFIG_PATH", str(ALSA))      # PyAV's own sound library looks for it where it was built
    out = []
    for card in sorted((c for c in sys.glob("card*") if c.name[4:].isdigit()), key=_number):
        ident = _text(card / "id")
        if not ident or not any(sys.glob(f"pcmC{_number(card)}D*c")):
            continue
        usb = _usb(card)
        out.append((_known(usb) if usb else ident, usb and _text(usb / "product") or ident, f"plughw:CARD={ident}"))
    return out


def modes(path: str, ask: Callable[[int, int, bytearray], object] | None = None) -> dict[tuple[int, int, float], str]:
    """{(width, height, pictures a second): FFmpeg's name for the pixels}. Empty for one that can't be asked."""
    if ask is None:
        import fcntl
        ask = lambda f, what, into: fcntl.ioctl(f, what, into, True)    # noqa: E731
    try:
        f = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except OSError as exc:
        log.info("%s can't be asked what it does: %s", path, exc)
        return {}
    try:
        return _modes(lambda what, into: ask(f, what, into))
    finally:
        os.close(f)


def _each(ask: Callable[[int, bytearray], object], what: int, size: int, *head: int, most: int = 200):
    """Whatever the camera lists, one after another until it says that there are no more."""
    for n in range(most):
        into = bytearray(size)
        struct.pack_into(f"={1 + len(head)}I", into, 0, n, *head)
        try:
            ask(what, into)
        except OSError:
            return
        yield into


def _modes(ask: Callable[[int, bytearray], object]) -> dict[tuple[int, int, float], str]:
    can = bytearray(104)
    try:
        ask(QUERYCAP, can)
    except OSError:
        return {}
    whole, this = struct.unpack_from("=II", can, 84)
    if not (this or whole) & CAN_CAPTURE:
        return {}
    out: dict[tuple[int, int, float], str] = {}
    best = list(dict.fromkeys(FORMATS.values()))
    for fmt in _each(ask, ENUM_FMT, 64, CAPTURE):
        four = bytes(fmt[44:48])
        if four not in FORMATS:
            continue
        pixels, = struct.unpack_from("=I", fmt, 44)
        for size in _each(ask, FRAMESIZES, 44, pixels):
            kind, *n = struct.unpack_from("=7I", size, 8)
            width, height = (n[0], n[1]) if kind == 1 else (n[1], n[4])     # one that takes any size: its largest
            for rate in _each(ask, FRAMEINTERVALS, 52, pixels, width, height):
                kind, top, bottom = struct.unpack_from("=3I", rate, 16)      # the first of a range is the shortest, so the fastest
                if top and bottom:
                    key = (width, height, round(bottom / top, 2))
                    if key not in out or best.index(FORMATS[four]) < best.index(out[key]):
                        out[key] = FORMATS[four]
                if kind != 1:
                    break
    return out
