#!/usr/bin/env python3
"""Stand-in for bridge/multicam-crsdk-bridge that needs no Sony SDK.

Speaks the same stdin/stdout protocol with made-up A7 IV values, so the
SDK driver and UI can be tested end to end. Use it with:
    MULTICAM_CRSDK_BRIDGE=tools/fake_crsdk_bridge.py python -m multicam
"""
import io
import json
import os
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
# The A7 IV's focus settings, as the real helper reports them (numbers are Sony's)
AREAS = [1, 2, 3, 4, 5, 6, 7]
OTHER = {
    "kelvin": ([2500, 9900, 100], True), "exposure_comp": (list(range(-3000, 3001, 300)), False),
    "focus_mode": ([1, 2, 3, 4, 6], False), "focus_area": (AREAS + [a + 0x10 for a in AREAS], False),
    "subject_recognition": ([1, 2], False), "recognition_target": ([1, 3, 4], False), "eye_select": ([1, 2, 3], False),
    "movie_format": ([5, 2, 3, 8, 9], False), "picture_profile": (list(range(12)), False),
    "pp_gamma": ([1, 2, 3, 0x101, 0x302, 0x303, 0x403], False), "pp_colour_mode": ([1, 2, 3, 6, 8, 9, 12, 10], False),
    "gamma_assist": ([1, 2], False), "pp_black_level": ([-15, 15, 1], True), "pp_saturation": ([-32, 32, 1], True),
    "pp_knee_mode": ([1, 2], False), "pp_knee_point": ([7500, 10500, 250], True), "pp_detail_level": ([-7, 7, 1], True),
    "look_contrast": ([-9, 9, 1], True), "wb_shift_ab": ([164, 220, 2], True), "audio_recording": ([1, 0], False),
    "touch_operation": ([1, 2], False), "touch_function": ([1, 3, 4], False),
}
props = {"movie_format": 9, "picture_profile": 0, "pp_gamma": 1, "pp_colour_mode": 1, "pp_black_level": 0, "pp_saturation": -4, "pp_knee_mode": 1,
         "pp_knee_point": 9000, "pp_detail_level": -7, "gamma_assist": 1, "look_contrast": -5, "wb_shift_ab": 192, "audio_recording": 1,
         "kelvin": 5600, "exposure_comp": 0, "focus_mode": 3, "focus_area": 1, "subject_recognition": 2,
         "recognition_target": 1, "eye_select": 1, "touch_operation": 2, "touch_function": 4, "s1": 1,
         "follow_focus": 23000, "focus_position": 23000,
         "af_position": (320 << 16) | 240, "iso": 800, "shutter": (1 << 16) | 50, "aperture": 400, "white_balance": 0, "battery": 76, "recording": 0}
# What is in each picture profile (gamma, colour mode), and with FAKE_OLD_HELPER a helper from before those had names
IN_PROFILE = {n: [1, 1] for n in range(12)}
IN_PROFILE.update({7: [0x302, 12], 8: [0x303, 8], 9: [0x303, 9], 10: [0x403, 10], 11: [3, 3]})
OLD = bool(os.environ.get("FAKE_OLD_HELPER"))
touched = {"at": None}
lens = {"model": "FE 24-50mm F2.8 G", "scale": [[0, 19], [30000, 100], [65535, 0xFFFFFFFF]]}
locked = set()     # settings the camera won't let anyone change: {"cmd": "lock", "prop": ...}
stuck = set()      # settings the camera takes but ignores: {"cmd": "stick", "prop": ...}
lv = {"on": False, "fps": 25}


def send(kind, payload: bytes):
    with out_lock:
        sys.stdout.buffer.write(kind.encode() + struct.pack(">I", len(payload)) + payload)
        sys.stdout.buffer.flush()


def send_json(obj):
    send("J", json.dumps(obj).encode())


def focus_props():
    mf = props["focus_mode"] == 1
    out = {k: {"value": props[k], "values": values, "range": is_range,
               "writable": not (mf and k in ("focus_area", "subject_recognition", "recognition_target", "eye_select"))}
           for k, (values, is_range) in OTHER.items()}
    for k in [k for k in OTHER if k.startswith("pp_")]:
        out[k]["writable"] = props["picture_profile"] != 0
        if OLD or props["picture_profile"] == 0:
            del out[k]
        elif k == "pp_knee_point":
            out[k]["writable"] = props["pp_knee_mode"] == 2
    out["overheating"] = {"value": 0, "writable": False, "values": [0, 2, 1], "range": True}
    out["movie_setting"] = {"value": 0x39, "writable": False, "values": []}
    out["s1"] = {"value": props["s1"], "writable": True, "values": [1, 2]}
    out["af_position"] = {"value": props["af_position"], "writable": not mf, "values": []}
    out["near_far"] = {"value": 1 if mf else 0, "writable": mf, "values": []}
    for k in ("follow_focus", "focus_position"):
        out[k] = {"value": props[k], "values": [0, 65535, 1], "range": True, "writable": mf}
        out[k + "_now"] = {"value": props[k], "values": [0, 65535, 1], "range": True, "writable": False}
    for k in locked:
        if k in out:
            out[k]["writable"] = False
    can_touch = not mf and props["touch_operation"] == 2 and props["touch_function"] != 1
    out["remote_touch_enabled"] = {"value": int(can_touch), "writable": False}
    out["cancel_touch_enabled"] = {"value": int(touched["at"] is not None), "writable": False}
    return out


def send_boxes():
    mf = props["focus_mode"] == 1
    x, y = touched["at"] or (0.5, 0.5)
    send_json({"event": "boxes", "boxes": [] if mf else [
        {"kind": "tracking" if touched["at"] else "focus", "state": 2, "x": x - 0.05, "y": y - 0.05, "w": 0.1, "h": 0.1}]})


def send_props():
    send_json({"event": "props", "props": {
        **focus_props(),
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
            if c.get("ip") == "10.0.0.9":      # a camera that another machine is connected to
                send_json({"req": req, "ok": False, "error": "Connect failed (0x8202): check the camera's IP address, "
                           "that PC Remote is on, and the login details."})
                continue
            send_json({"event": "info", "model": "ILCE-7M4 (fake)", "fingerprint": ""})
            send_json({"req": req, "ok": True})
            send_props()
            send_json({"event": "lens", **lens})
            send_boxes()
        elif cmd == "liveview":
            lv["on"], lv["fps"] = bool(c.get("on")), int(c.get("fps", 25))
            send_json({"req": req, "ok": True})
        elif cmd == "set":
            if c["prop"] not in stuck:
                props[c["prop"]] = int(c["value"])
                inside = IN_PROFILE[props["picture_profile"]]
                if c["prop"] in ("pp_gamma", "pp_colour_mode"):
                    inside[c["prop"] == "pp_colour_mode"] = int(c["value"])
                props["pp_gamma"], props["pp_colour_mode"] = inside
            send_json({"req": req, "ok": True})
            send_props()
            send_boxes()
        elif cmd == "dump":
            send_json({"req": req, "ok": True, "all": {
                "428": {"value": props["pp_gamma"], "writable": True, "values": []},
                "436": {"value": props["pp_colour_mode"], "writable": True, "values": []},
                "427": {"value": props["pp_black_level"], "writable": True, "values": []},
                "437": {"value": props["pp_saturation"], "writable": True, "values": []},
                "785": {"value": 0, "writable": False, "values": []}}})
        elif cmd == "lock":
            locked.add(c["prop"])
            send_json({"req": req, "ok": True})
            send_props()
        elif cmd == "stick":
            stuck.add(c["prop"])
            send_json({"req": req, "ok": True})
        elif cmd == "touch":
            touched["at"] = (c["x"], c["y"])
            send_json({"req": req, "ok": True})
            send_props()
            send_boxes()
        elif cmd == "press":
            if c["button"] == "s1":
                props["s1"] = 2 if c["on"] else 1
            elif c["button"] == "cancel_touch" and c["on"]:
                touched["at"] = None
            send_json({"req": req, "ok": True})
            send_props()
            send_boxes()
        elif cmd == "record":
            if "recording" not in stuck:
                props["recording"] = 1 if c.get("on") else 0
            send_json({"req": req, "ok": True})
            send_props()
        elif cmd == "quit":
            break
        else:
            send_json({"req": req, "ok": False, "error": f"Unknown command {cmd}"})


if __name__ == "__main__":
    main()
