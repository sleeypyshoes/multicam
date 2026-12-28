#!/usr/bin/env python3
"""Plays a moving picture into OBS's virtual camera for two minutes, so that a machine with no webcam has one to try.

    pip install pyvirtualcam        (only for this: nothing of it goes in the app)
    python scripts/feed-webcam.py
"""

import time

import numpy as np
import pyvirtualcam

with pyvirtualcam.Camera(width=1280, height=720, fps=30) as cam:
    print("feeding", cam.device, cam.native_fmt, flush=True)
    picture = np.zeros((720, 1280, 3), np.uint8)
    end = time.monotonic() + 120
    n = 0
    while time.monotonic() < end:
        picture[:] = (40, 60, 160)
        picture[:, (n * 8) % 1200:(n * 8) % 1200 + 80] = 255
        cam.send(picture)
        cam.sleep_until_next_frame()
        n += 1
