#!/usr/bin/env python3
"""Stand-in for bridge/multicam-crsdk-bridge that needs no Sony SDK.

Speaks the same stdin/stdout protocol with made-up A7 IV values, so the
SDK driver and UI can be tested end to end. Use it with:
    MULTICAM_CRSDK_BRIDGE=tools/fake_crsdk_bridge.py python -m multicam
"""
import io
import json
import struct
import sys
import threading
import time

from PIL import Image, ImageDraw

ISO = [0xFFFFFF, 100, 200, 400, 800, 1600, 3200, 6400]
SHUTTER = [(1 << 16) | d for d in (25, 50, 60, 100, 125, 250, 500)]
FNUM = [180, 280, 400, 560, 800, 1100]
WB = [0x0000, 0x0011, 0x0012, 0x0013, 0x0014, 0x0100]

out_lock = threading.Lock()
props = {"iso": 800, "shutter": (1 << 16) | 50, "aperture": 400, "white_balance": 0, "battery": 76, "recording": 0}
lv = {"on": False, "fps": 25}


def send(kind, payload: bytes):
    with out_lock:
        sys.stdout.buffer.write(kind.encode() + struct.pack(">I", len(payload)) + payload)
        sys.stdout.buffer.flush()


def send_json(obj):
    send("J", json.dumps(obj).encode())


def send_props():
    send_json({"event": "props", "props": {
        "iso": {"value": props["iso"], "values": ISO},
        "shutter": {"value": props["shutter"], "values": SHUTTER},
        "aperture": {"value": props["aperture"], "values": FNUM},
        "white_balance": {"value": props["white_balance"], "values": WB},
        "battery": {"value": props["battery"]},
        "recording": {"value": props["recording"]},
    }})


def liveview():
    n = 0
    while True:
        if lv["on"]:
            img = Image.new("RGB", (1024, 576), (40, 40, 60))
            d = ImageDraw.Draw(img)
            x = (n * 8) % 1024
            d.rectangle((x, 250, x + 80, 330), fill=(240, 200, 40))
            d.text((20, 20), f"FAKE A7 IV  frame {n}", fill=(255, 255, 255))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=60)
            send("F", buf.getvalue())
            n += 1
        time.sleep(1 / max(1, lv["fps"]))


def main():
    threading.Thread(target=liveview, daemon=True).start()
    for line in sys.stdin:
        if not line.strip():
            continue
        c = json.loads(line)
        req, cmd = c.get("req"), c.get("cmd")
        if cmd == "connect":
            time.sleep(0.2)
            send_json({"event": "info", "model": "ILCE-7M4 (fake)", "fingerprint": ""})
            send_json({"req": req, "ok": True})
            send_props()
        elif cmd == "liveview":
            lv["on"], lv["fps"] = bool(c.get("on")), int(c.get("fps", 25))
            send_json({"req": req, "ok": True})
        elif cmd == "set":
            props[c["prop"]] = int(c["value"])
            send_json({"req": req, "ok": True})
            send_props()
        elif cmd == "record":
            props["recording"] = 1 if c.get("on") else 0
            send_json({"req": req, "ok": True})
            send_props()
        elif cmd == "quit":
            break
        else:
            send_json({"req": req, "ok": False, "error": f"Unknown command {cmd}"})


if __name__ == "__main__":
    main()
