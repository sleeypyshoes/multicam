#!/usr/bin/env python3
"""Every webcam of this computer, shown and recorded for a few seconds each, as Multicam does it. The films go when it is done.

    python scripts/try-webcam.py [folder to keep the films in]
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import av

from multicam.cameras import webcam
from multicam.manager import CameraManager


async def main() -> int:
    logging.basicConfig(level=logging.INFO)
    home = Path(tempfile.mkdtemp(prefix="try-webcam-"))
    os.environ["GORILLAGEAR_STUDIO_DIR"] = str(home / "studio")
    os.environ["MULTICAM_WEBCAM_CLIPS"] = sys.argv[1] if len(sys.argv) > 1 else str(home / "films")
    cameras, microphones = webcam.devices()
    print("cameras:", cameras, "\nmicrophones:", microphones, flush=True)
    if not cameras:
        print("There is no camera here")
        return 1
    bad = 0
    for camera in cameras:
        print(f"== {camera.name}", *webcam.modes(camera), sep="\n   ", flush=True)
        manager = CameraManager(home / "config.json")
        cam = await manager.add({"name": camera.name, "driver": "webcam", "options": {"device": camera.id}})
        end = time.monotonic() + 20
        while not (cam.state.connected and cam.frames.seq > 5) and time.monotonic() < end:
            await asyncio.sleep(0.1)
        print("connected:", cam.state.connected, cam.state.error, cam.state.settings, "live", round(cam.frames.fps(), 1), "fps", flush=True)
        if cam.state.connected:
            print("start:", await manager.record_all(True))
            await asyncio.sleep(4)
            print("stop:", await manager.record_all(False))
        await manager.remove(cam.id)
        films = sorted(cam.films().glob("*")) if cam.films().is_dir() else []
        for film in films:
            with av.open(str(film)) as f:
                pictures = sum(1 for _ in f.decode(video=0))
                print(film.name, film.stat().st_size, "bytes", pictures, "pictures", *f.streams, flush=True)
            bad += pictures < 100
        bad += not films
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
