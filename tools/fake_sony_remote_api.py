#!/usr/bin/env python3
"""A fake A7 III speaking the Sony Camera Remote API (JSON-RPC + live view stream).

    python tools/fake_sony_remote_api.py --port 8081
Then add a camera of type "Sony (older Wi-Fi API)" with
endpoint http://127.0.0.1:8081/sony
"""
import argparse
import asyncio
import io
import sys
from pathlib import Path

from aiohttp import web
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from multicam.cameras.sony_remote_api import build_liveview_packet  # noqa: E402

STATE = {
    "iso": "800", "shutter": "1/50", "fnumber": "4.0", "wb": "Auto WB", "status": "IDLE", "battery": 3,
}
CANDIDATES = {
    "iso": ["AUTO", "100", "200", "400", "800", "1600", "3200", "6400"],
    "shutter": ["1/25", "1/50", "1/60", "1/100", "1/125", "1/250"],
    "fnumber": ["1.8", "2.8", "4.0", "5.6", "8.0"],
    "wb": ["Auto WB", "Daylight", "Shade", "Cloudy", "Incandescent"],
}
APIS = ["getAvailableApiList", "getApplicationInfo", "startRecMode", "startLiveview", "stopLiveview",
        "getEvent", "getAvailableIsoSpeedRate", "setIsoSpeedRate", "getAvailableShutterSpeed",
        "setShutterSpeed", "getAvailableFNumber", "setFNumber", "getAvailableWhiteBalance",
        "setWhiteBalance", "getIsoSpeedRate", "getShutterSpeed", "getFNumber", "setShootMode", "startMovieRec", "stopMovieRec",
        "getAvailableLiveviewSize", "startLiveviewWithSize"]
# Live view sizes: L (the default) and the smaller M, as on cameras that offer startLiveviewWithSize
LV_SIZES = {"L": (1024, 680), "M": (640, 424)}
LIVEVIEW_STARTS: list[str] = []   # sizes asked for, in order (for tests)
changed = asyncio.Event()
# The real A7 III answers a quiet getEvent with error 2 after about 15 s.
EVENT_TIMEOUT = 15.0
# Methods that answer with error 40404, as a real A7 III did for shutter and aperture.
REFUSED: set[str] = set()


def event_payload():
    ev = [None] * 60
    ev[0] = {"type": "availableApiList", "names": APIS}
    ev[1] = {"type": "cameraStatus", "cameraStatus": STATE["status"]}
    ev[2] = {"type": "batteryInfo", "batteryInfo": [{"levelNumer": STATE["battery"], "levelDenom": 4}]}
    ev[29] = {"type": "isoSpeedRate", "currentIsoSpeedRate": STATE["iso"], "isoSpeedRateCandidates": CANDIDATES["iso"]}
    ev[32] = {"type": "shutterSpeed", "currentShutterSpeed": STATE["shutter"], "shutterSpeedCandidates": CANDIDATES["shutter"]}
    ev[27] = {"type": "fNumber", "currentFNumber": STATE["fnumber"], "fNumberCandidates": CANDIDATES["fnumber"]}
    ev[33] = {"type": "whiteBalance", "currentWhiteBalanceMode": STATE["wb"], "currentColorTemperature": -1}
    return ev


async def rpc(request):
    body = await request.json()
    m, p, rid = body["method"], body.get("params", []), body.get("id", 1)

    def ok(result):
        return web.json_response({"result": result, "id": rid})

    if m in REFUSED:
        return web.json_response({"error": [40404, ""], "id": rid})
    if m == "getAvailableApiList":
        return ok([APIS])
    if m == "getApplicationInfo":
        return ok(["Smart Remote Control (fake ILCE-7M3)", "2.1.0"])
    if m in ("startRecMode", "setShootMode", "stopLiveview"):
        return ok([0])
    if m == "startLiveview":
        LIVEVIEW_STARTS.append("L")
        return ok([f"http://{request.host}/liveview?size=L"])
    if m == "getAvailableLiveviewSize":
        return ok(["L", list(LV_SIZES)])
    if m == "startLiveviewWithSize":
        if not p or p[0] not in LV_SIZES:
            return web.json_response({"error": [3, "Illegal Argument"], "id": rid})
        LIVEVIEW_STARTS.append(p[0])
        return ok([f"http://{request.host}/liveview?size={p[0]}"])
    if m == "getEvent":
        if p and p[0]:
            changed.clear()
            try:
                await asyncio.wait_for(changed.wait(), EVENT_TIMEOUT)
            except asyncio.TimeoutError:
                return web.json_response({"error": [2, ""], "id": rid})
        return ok(event_payload())
    keymap = {"IsoSpeedRate": "iso", "ShutterSpeed": "shutter", "FNumber": "fnumber", "WhiteBalance": "wb"}
    for suffix, key in keymap.items():
        if m == "getAvailable" + suffix:
            if key == "wb":
                return ok([{"whiteBalanceMode": STATE["wb"], "colorTemperature": -1},
                           [{"whiteBalanceMode": w, "colorTemperatureRange": []} for w in CANDIDATES["wb"]]])
            return ok([STATE[key], CANDIDATES[key]])
        if m == "get" + suffix and key != "wb":
            return ok([STATE[key]])
        if m == "set" + suffix:
            if p[0] not in CANDIDATES[key]:
                return web.json_response({"error": [3, "Illegal Argument"], "id": rid})
            STATE[key] = p[0]
            changed.set()
            return ok([0])
    if m == "startMovieRec":
        STATE["status"] = "MovieRecording"; changed.set(); return ok([0])
    if m == "stopMovieRec":
        STATE["status"] = "IDLE"; changed.set(); return ok([""])
    return web.json_response({"error": [12, "No Such Method"], "id": rid})


async def liveview(request):
    resp = web.StreamResponse(headers={"Content-Type": "image/jpeg"})
    await resp.prepare(request)
    n = 0
    w, h = LV_SIZES.get(request.query.get("size", "L"), LV_SIZES["L"])
    try:
        while True:
            img = Image.new("RGB", (w, h), (60, 30, 30))
            d = ImageDraw.Draw(img)
            x = (n * 6) % w
            d.ellipse((x, 180, x + 60, 240), fill=(90, 220, 240))
            d.text((10, 10), f"FAKE A7 III  ISO {STATE['iso']}  frame {n}", fill=(255, 255, 255))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=60)
            await resp.write(build_liveview_packet(buf.getvalue(), seq=n, padding=n % 3))
            n += 1
            await asyncio.sleep(1 / 20)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return resp


def make_app():
    app = web.Application()
    app.router.add_post("/sony/camera", rpc)
    app.router.add_get("/liveview", liveview)
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8081)
    web.run_app(make_app(), port=ap.parse_args().port)
