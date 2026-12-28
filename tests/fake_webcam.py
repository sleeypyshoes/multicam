"""Webcams and a microphone that aren't there, for tests/test_webcam.py and tests/e2e_webcam.py. Every whole second of the
computer's clock (time.monotonic) the picture flashes white and the sound beeps, so a film shows whether they lie right.

    python tests/fake_webcam.py 8095       Multicam with them, on that port
"""
from __future__ import annotations

import sys
import time
from fractions import Fraction
from pathlib import Path

import av

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from multicam.cameras import webcam
from multicam.cameras.webcam import RATE, Device, Mode

CAMERAS = [Device("usb-1", "Integrated Camera", "1"), Device("usb-2", "HD Pro Webcam C920", "2")]
MICS = [Device("mic-1", "Microphone Array (Realtek)", "1"), Device("mic-2", "Microphone (HD Pro Webcam C920)", "2")]
MODES = [Mode(1280, 720, 30.0), Mode(640, 360, 30.0), Mode(640, 360, 15.0)]


class Packet:
    size = 1

    def __init__(self, frame):
        self.frame = frame

    def decode(self):
        return [self.frame]


class Source:
    """What av.open gives, as far as Multicam uses it."""
    unplugged = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True


class Picture(Source):
    late, uneven = 0.0, False       # how long a picture takes to arrive, and whether some take longer or never come

    def __init__(self, mode):
        self.mode = mode or MODES[0]
        self.closed = False
        flat = {}
        for value in (40, 235):
            f = av.VideoFrame(self.mode.width, self.mode.height, "yuvj422p")
            for n, plane in enumerate(f.planes):
                plane.update(bytes([value if n == 0 else 128]) * plane.buffer_size)
            flat[value] = f
        self.flat = flat

    def demux(self):
        began, n = time.monotonic(), 0
        while not type(self).unplugged:
            n += 1
            taken = began + n / self.mode.fps
            wait = taken + self.late + (0.05 if self.uneven and n % 7 == 0 else 0) - time.monotonic()
            time.sleep(max(0, wait))
            if self.uneven and n % 11 == 0 and taken % 1 >= 1 / self.mode.fps:       # never the one a flash begins with: the
                continue                                                             # film could only show that flash late
            source = self.flat[235 if taken % 1 < 0.1 else 40]
            f = av.VideoFrame(source.width, source.height, "yuvj422p")
            for to, plane in zip(f.planes, source.planes):
                to.update(plane)
            f.pts, f.time_base = round((taken - began + 1000) * 1e6), Fraction(1, 1_000_000)       # a device's times begin anywhere
            yield Packet(f)


class Sound(Source):
    def demux(self):
        began, n, step = time.monotonic(), 0, RATE // 100
        while not type(self).unplugged:
            start = began + n * step / RATE
            time.sleep(max(0, start + step / RATE - time.monotonic()))
            loud = start % 1 < 0.1
            f = av.AudioFrame(format="s16", layout="mono", samples=step)
            wave = b"".join((12000 if i // 24 % 2 else -12000).to_bytes(2, "little", signed=True) for i in range(step)) if loud else bytes(2 * step)
            f.planes[0].update(wave + bytes(f.planes[0].buffer_size - len(wave)))
            f.sample_rate, f.pts, f.time_base = RATE, 5000 + n * step, Fraction(1, RATE)
            n += 1
            yield Packet(f)


def put_in(put=setattr) -> None:
    """``put``: setattr, or pytest's monkeypatch.setattr."""
    put(webcam, "system", lambda: "dshow")
    put(webcam, "devices", lambda: (list(CAMERAS), list(MICS)))
    put(webcam, "modes", lambda _camera: list(MODES))
    put(webcam, "open_picture", lambda _device, mode: Picture(mode))
    put(webcam, "open_sound", lambda _device: Sound())


if __name__ == "__main__":
    import os
    import tempfile

    from aiohttp import web

    from multicam.manager import CameraManager
    from multicam.server import make_app

    home = Path(tempfile.mkdtemp(prefix="webcam-"))
    os.environ["GORILLAGEAR_STUDIO_DIR"], os.environ["MULTICAM_WEBCAM_CLIPS"] = str(home / "studio"), str(home / "Videos" / "Multicam")
    put_in()
    manager = CameraManager(home / "config.json")
    manager.load()
    web.run_app(make_app(manager), host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8095)
