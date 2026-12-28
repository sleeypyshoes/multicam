"""A made-up LED controller: the part of WLED 16's JSON API that Multicam uses, with what its source does (wled00/json.cpp, ws.cpp).
By itself, for a browser test: python tests/fake_wled.py [port]"""
import asyncio
import copy
import json
import sys

from aiohttp import web

MAC = "aabbccddeeff"
NAMES = ["Solid", "Blink", "Breathe", "Candle", "RSVD", "Tri Wipe", "Matrix", "GEQ", "Gravimeter"]
ABOUT = ["", "!,Duty cycle;!,!;!;01", "!;!,!;!;01", "!,!;!,!;!;01;sx=96,ix=224,pal=0", "", "!;1,2,3;!", "!,Spawning rate,Trail,,,Custom color;Spawn,Trail;;2",
         "Fade speed,Ripple decay,# of bands,,Bin,Color bars;!,,Peaks;!;2f;c1=255", "Rate of fall,Sensitivity;!,!;!;1v;ix=128,m12=2,si=0"]
PALETTES = ["Default", "* Random Cycle", "* Color 1", "Party", "Lava"]
KEYS = ("start", "stop", "on", "bri", "fx", "sx", "ix", "pal", "c1", "c2", "c3", "o1", "o2", "o3", "rev", "mi", "grp", "spc", "frz")


def segment(number, start, stop, colour):
    return {"id": number, "start": start, "stop": stop, "len": stop - start, "grp": 1, "spc": 0, "of": 0, "on": True, "frz": False, "bri": 217,
            "col": [colour, [0, 0, 0], [0, 0, 0]], "fx": 0, "sx": 30, "ix": 128, "pal": 0, "c1": 128, "c2": 128, "c3": 16, "sel": True, "rev": False, "mi": False,
            "o1": False, "o2": False, "o3": False}


class FakeWled:
    def __init__(self):
        self.state = {"on": True, "bri": 255, "AudioReactive": {"on": False},
                      "seg": [segment(0, 0, 81, [0, 255, 220]), segment(1, 81, 164, [0, 180, 255]), segment(2, 164, 264, [0, 120, 190])]}
        self.leds = ["000000"] * 364
        self.heard = []            # every message, as it came
        self.painted = 0
        self.busy = 0              # how many messages it is too busy for
        self.takes = 0.0           # seconds it takes over a message, as a real one does over Wi-Fi
        self.shown = []            # (when, all the LEDs) after each message that coloured some
        self.live = False          # another program sends it colours
        self.late = False          # says how it was, just as a change comes in
        self.sockets = set()

    def app(self):
        app = web.Application()
        for what, say in (("info", self.info), ("state", lambda: self.state), ("effects", lambda: NAMES), ("fxdata", lambda: ABOUT), ("palettes", lambda: PALETTES)):
            app.router.add_get(f"/json/{what}", lambda _request, say=say: web.json_response(say()))
        app.router.add_get("/ws", self.socket)
        app.router.add_get("/leds", lambda _request: web.json_response(self.leds))      # for the browser test only
        return app

    def info(self):
        return {"ver": "16.0.1", "mac": MAC, "name": "Shelf strips", "leds": {"count": 364, "matrix": None}, "ws": len(self.sockets), "live": self.live}

    async def socket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.add(ws)
        await self.tell(ws)
        try:
            async for message in ws:
                if len(message.data) > 1428:
                    await ws.send_json({"error": 9})
                    continue
                if self.takes:
                    await asyncio.sleep(self.takes)
                if self.busy:
                    self.busy -= 1
                    await ws.send_json({"error": 3})
                    continue
                m = json.loads(message.data)
                self.heard.append(m)
                if m == {"v": True}:
                    await self.tell(ws)
                    continue
                if self.late:
                    await self.tell(ws)
                    await asyncio.sleep(0.05)
                before = copy.deepcopy(self.state)
                self.obey(m)
                if before != self.state:
                    await self.changed()
                else:
                    await ws.send_json({"success": True})
        finally:
            self.sockets.discard(ws)
        return ws

    def obey(self, m):
        s = self.state
        if m.get("on") is True and not s["on"]:
            for seg in s["seg"]:
                seg["frz"] = False
        s["on"] = m.get("on", s["on"])
        if "AudioReactive" in m and isinstance(m["AudioReactive"].get("enabled"), bool):
            s["AudioReactive"]["on"] = m["AudioReactive"]["enabled"]
        for new in m.get("seg", []):
            seg = next(x for x in s["seg"] if x["id"] == new["id"])
            for key in KEYS:
                if key in new:
                    seg[key] = new[key]
            seg["len"] = seg["stop"] - seg["start"]
            for i, colour in enumerate(new.get("col", [])):
                seg["col"][i] = colour
            if "i" in new:
                self.painted += 1
                if not seg["frz"]:
                    seg["frz"] = True
                    self.leds[seg["start"]:seg["stop"]] = ["000000"] * seg["len"]
                at = until = given = 0
                for x in new["i"]:
                    if isinstance(x, int):
                        at, until = (x, until) if not given else (at, x)
                        given += 1
                    else:
                        if given < 2 or until <= at:
                            until = at + 1
                        assert len(x) == 6 and until <= seg["len"]
                        for n in range(at, until):
                            self.leds[seg["start"] + n] = x
                        at, given = until, 0
        if any("i" in new for new in m.get("seg", [])):
            self.shown.append((asyncio.get_running_loop().time(), list(self.leds), [s["bri"] for s in s["seg"]]))

    async def tell(self, ws):
        await ws.send_json({"state": self.state, "info": self.info()})

    async def changed(self):
        for ws in list(self.sockets):
            await self.tell(ws)

    async def drop(self):
        for ws in list(self.sockets):
            await ws.close()


if __name__ == "__main__":
    web.run_app(FakeWled().app(), host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8126)
