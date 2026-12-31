"""Local web server: serves the touchscreen UI, live view streams and a small JSON API.

The touchscreen UI is a web page shown full screen by Chromium in kiosk mode
on the Pi. Because it's a normal web page talking to a normal API, adding
phone/browser viewers later is mostly a matter of listening on the network
and adding access control (see docs/architecture.md).
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import os
import re
import signal
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from html import escape as html_escape
from pathlib import Path

import aiohttp
from aiohttp import WSMsgType, web
from yarl import URL

from . import API_VERSION, __version__, boxkey, guides, practice, selfupdate, suite, viewlut
from .cameras.base import CameraHeld
from .carry import CarryError
from .cameras import DRIVER_FIELDS, DRIVERS, SETTING_LABELS, CameraError, borrowed, device, webcam
from .cameras.dji_osmo import discover as dji_discover
from .cameras.preview import LightFeed
from .lan import LOCAL_NAMES, give, on_this_computer, own_host
from .qr import qr_svg
from .cameras.sony_remote_api import discover as sony_discover
from .wifi_list import networks as wifi_networks
from .colour import describe as describe_colour
from .copy_settings import COPY_KEYS, copy_settings
from .grants import KEY_HEADER
from .kit import KitError, LiveThere
from .kit.camera import PREFIX as KIT
from .lending import NotAllowed, asker
from .lights import LightError, LookThere
from .manager import ROTATIONS, CameraManager
from .scenes import SceneThere
from .takes import NEWER, is_newer, to_csv

log = logging.getLogger(__name__)
FROZEN_AFTER = 2.5   # seconds without a new picture before it counts as frozen, as on the screens (markFrozen in app.js)

WEB_DIR = Path(__file__).parent / "web"


def own_release_zip() -> bytes:
    """This app's own version as a release zip, for updating a relay box. The installed Windows app
    has no .py files to pack, so its build carries the release zip (packaging/multicam.spec)."""
    if getattr(sys, "frozen", False):
        return (Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "release" / "multicam-viewer.zip").read_bytes()
    return selfupdate.build_zip(Path(__file__).resolve().parent.parent)
BOUNDARY = "multicamframe"
THREADS = 256
MAX_UPLOAD = 24 * 1024 * 1024  # a 65-point .cube LUT is about 8 MB
LUT_NAME = re.compile(r"[\w][\w .()+-]{0,80}")


# Options every camera has, shown at the end of its form.
COMMON_FIELDS = [
    {"key": "record_offset_ms", "label": "Record start offset in ms (optional: more if this camera starts late)",
     "placeholder": "0"},
]


LICENCES_PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<title>Licences - Multicam</title><style>body { font: 16px/1.5 system-ui, sans-serif; max-width: 52em; margin: 2em auto; padding: 0 20px }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px }</style>
<body><p><a href="/">Back to Multicam</a></p><h1>Licences</h1>
<p>Multicam's own code is under the MIT License. It is made with the work of others, under their own licences.</p>
PARTS<p><a href="/">Back to Multicam</a></p></body></html>"""


def json_error(msg: str | Exception, status: int = 400) -> web.Response:
    if isinstance(msg, CameraHeld):
        return web.json_response({"ok": False, "error": str(msg), "held": True}, status=423)   # Locked
    msg = str(msg)
    return web.json_response({"ok": False, "error": msg}, status=status)


def on_local_network(remote: str | None) -> bool:
    """True for this device and private (home/office) network addresses, never the internet."""
    try:
        ip = ipaddress.ip_address((remote or "").split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local


def frame_gap(fps: str | None) -> float:
    """Seconds between pictures for a viewer that wants at most ``fps`` a second; 0.0 for all of them."""
    try:
        value = float(fps or 0)
    except ValueError:
        return 0.0
    return 1.0 / min(value, 1000.0) if value >= 0.1 else 0.0


def from_another_website(request: web.Request) -> bool:
    """Sent by a page that isn't ours. Browsers name the page's address in Origin; programs send none.
    Another port of the same computer is ours: the PiPrompter's page."""
    origin = request.headers.get("Origin")
    if origin is None:
        return False
    try:
        theirs = URL(origin).host
        # a proxy in front may say which address was asked for; a page can't set that header itself
        ours = {URL(f"http://{name}").host for name in (request.host, request.headers.get("X-Forwarded-Host")) if name}
    except ValueError:
        return True
    return not theirs or not (theirs in ours or (theirs in LOCAL_NAMES and ours & LOCAL_NAMES))


CARRIED = re.compile(r"/api/(lights|air|looks|animations|removed|batteries|kit|moves|scenes|room)(/|$)|/api/cameras$")


@web.middleware
async def used_elsewhere(request: web.Request, handler):
    """While another computer uses the cameras and lights, nothing of them is changed here: it would be lost, or both would tell a
    light or a gimbal what to do."""
    m = request.app["manager"]
    if m.carry and m.carry.elsewhere and request.method not in ("GET", "HEAD", "OPTIONS") and request.path != "/api/scenes/order":
        parts = request.path.split("/")
        theirs = parts[1:3] == ["api", "cameras"] and len(parts) > 3 and any(c.id == parts[3] and c.elsewhere for c in m.cameras)
        if theirs or CARRIED.match(request.path):
            return web.json_response({"ok": False, "elsewhere": True, "error": f"{m.carry.elsewhere} uses the cameras and lights now. "
                                      "Press Use them here first"}, status=409)
    return await handler(request)


@web.middleware
async def own_pages_only(request: web.Request, handler):
    """A website open in a browser here must not start a recording, or watch: refuse a name that isn't this
    computer's, and commands and sockets from another website's page."""
    if not own_host(request.headers.get("Host"), request.app["manager"].config.get("allowed_hosts")):
        log.warning("refused %s %s for the name %s", request.method, request.path, request.host[:100])
        return json_error("Multicam doesn't know this name for its computer. Use the computer's IP address, or add the name to "
                          "allowed_hosts in Multicam's config.json", 421)
    changes = request.method not in ("GET", "HEAD", "OPTIONS")
    if (changes or request.headers.get("Upgrade", "").lower() == "websocket") and from_another_website(request):
        log.warning("refused %s %s from the page %s", request.method, request.path, request.headers["Origin"][:100])
        return json_error("Refused: sent by another website", 403)
    return await handler(request)


def make_app(manager: CameraManager, box: dict | None = None, lan=None, practises: bool = False) -> web.Application:
    """``practises``: this is the practice inside another app (see practice.py), which has checked who is asking.
    ``box``: set on a relay box ({"app_dir": ...}), which may then be updated by a monitor.
    ``lan``: a multicam.lan.LanAccess (phones on the Wi-Fi, with a PIN) on the monitor app."""
    app = web.Application(client_max_size=MAX_UPLOAD, middlewares=[
        practice.practice_only] if practises else [own_pages_only, *([lan.middleware()] if lan else []), used_elsewhere])
    app["manager"] = manager
    if box is not None:
        manager.no_kit()
    app["lan"] = lan
    app["lan_watch"] = []
    light_feeds: dict[str, LightFeed] = {}
    app["desktop"] = {}             # the desktop window's hooks (see window.py)
    app["quit"] = asyncio.Event()   # set to close the desktop window and quit (see window.py)
    routes = web.RouteTableDef()
    monitors = None                 # on a relay box: the monitors it takes new software from (see boxkey.py)
    if box:
        beside = box.get("state_file")
        monitors = boxkey.Monitors(box.get("monitors_file") or (Path(beside).with_name("monitors.json") if beside else None),
                                   box.get("on_for") or boxkey.switched_on_for)

    def cam_or_404(request: web.Request):
        try:
            return manager.get(request.match_info["cam_id"])
        except KeyError:
            raise web.HTTPNotFound(text="No such camera")

    # ----- UI ----------------------------------------------------------------
    @routes.get("/")
    async def index(_request):
        # Tag each file with its date, so an updated app never runs with old cached files.
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        html = re.sub(r"/static/([\w.-]+)",
                      lambda m: f"{m[0]}?v={int((WEB_DIR / m[1]).stat().st_mtime)}", html)
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    @routes.get("/licences")
    async def licences(_request):
        """Whose software this is made with. The Windows app has one file with everything it contains; elsewhere
        pip installed the packages, each with its own licence, and only these are in our own files."""
        root = WEB_DIR.parents[1]
        found = [("Everything in this app", root / "THIRD-PARTY-NOTICES.txt")]
        if not found[0][1].is_file():
            camlink = WEB_DIR.parent / "vendor" / "camlink"
            found = [("Multicam", root / "LICENSE"), ("camlink (Osmo Client)", camlink / "LICENSE"), ("camlink: notices", camlink / "NOTICE.md"),
                     ("meshlight (Klixa)", camlink.with_name("meshlight") / "LICENSE"), ("meshlight: notices", camlink.with_name("meshlight") / "NOTICE.md"),
                     ("Aputure light messages", camlink.with_name("sidus") / "LICENSE"), ("Aputure light messages: notices", camlink.with_name("sidus") / "NOTICE.md"),
                     ("Inter font", WEB_DIR / "gg-LICENSE-Inter.txt"), ("Jost font", WEB_DIR / "gg-LICENSE-Jost.txt")]
        parts = [f"<h2>{name}</h2><pre>{html_escape(p.read_text(encoding='utf-8'))}</pre>" for name, p in found if p.is_file()]
        return web.Response(text=LICENCES_PAGE.replace("PARTS", "".join(parts)), content_type="text/html")

    # ----- live view -----------------------------------------------------------
    def frame_source(cam, request: web.Request):
        """The camera's pictures, or for ``?q=light`` (phones) a lighter copy made once for all of them.
        Returns (FrameBuffer, feed to release when done or None)."""
        if request.query.get("q") != "light":
            return cam.frames, None
        feed = light_feeds.get(cam.id)
        if feed is None or feed.cam is not cam:
            feed = light_feeds[cam.id] = LightFeed(cam)
        feed.acquire()
        return feed.frames, feed

    @routes.get("/frames/{cam_id}")
    async def frames_ws(request: web.Request):
        """Live view over a WebSocket, used by the viewer page: one binary message per new picture,
        a 4-byte big-endian sequence number then the JPEG. Each send waits for the last to go out and
        then takes the newest picture, so a slow viewer gets fewer pictures, never a growing backlog.
        ``?fps=10`` sends at most that many a second, and the page can change it at any time with the text
        message ``fps=10`` (``fps=0``: all of them).

        The page used to read /stream (multipart MJPEG) with fetch(). Safari on iPhone and iPad splits
        multipart/x-mixed-replace responses itself, so the page never saw the part headers it needs and
        every tile stayed black. A WebSocket reaches the page as is in every browser."""
        cam = cam_or_404(request)
        # Browsers offer to have messages compressed. JPEGs don't get smaller, and trying took about 30
        # times the processor time of sending them (2.5 ms against 0.08 ms for an 81 KB picture on a PC).
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024, compress=False)
        await ws.prepare(request)
        source, feed = frame_source(cam, request)

        gap = frame_gap(request.query.get("fps"))

        async def drain_incoming():
            nonlocal gap
            async for msg in ws:   # ends when the page leaves
                if msg.type == WSMsgType.TEXT and msg.data.startswith("fps="):
                    gap = frame_gap(msg.data[4:])

        reader = asyncio.create_task(drain_incoming())
        seq, due = -1, 0.0
        try:
            while not ws.closed and not reader.done():
                new_seq, frame = await source.wait_next(seq, timeout=2)
                if new_seq == seq:
                    continue   # no new picture in 2 s
                seq = new_seq   # (always: before the first picture this would otherwise spin)
                now = time.monotonic()
                if frame is None or now < due - 0.004:
                    continue
                due = max(due + gap, now) if gap else 0.0
                await ws.send_bytes((seq & 0xFFFFFFFF).to_bytes(4, "big") + frame)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            reader.cancel()
            if feed:
                feed.release()
        return ws

    @routes.get("/stream/{cam_id}")
    async def stream(request: web.Request):
        """MJPEG stream (multipart/x-mixed-replace): works in a plain <img> tag, and relay boxes are read
        with it (cameras/relay.py). ``?fps=10``: at most that many pictures a second."""
        cam = cam_or_404(request)
        resp = web.StreamResponse(headers={
            "Content-Type": f"multipart/x-mixed-replace; boundary={BOUNDARY}",
            "Cache-Control": "no-cache, no-store",
            "Pragma": "no-cache",
        })
        await resp.prepare(request)
        seq = -1
        source, feed = frame_source(cam, request)
        gap, due = frame_gap(request.query.get("fps")), 0.0
        try:
            while True:
                # With no new picture the last one is sent again (same X-Seq), so the
                # viewer can tell "frozen" from "live".
                seq, frame = await source.wait_next(seq, timeout=5)
                now = time.monotonic()
                if frame is None or now < due - 0.004:
                    continue
                due = max(due + gap, now) if gap else 0.0
                await resp.write(
                    f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n"
                    f"X-Seq: {seq}\r\n\r\n".encode()
                    + frame + b"\r\n"
                )
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            if feed:
                feed.release()
        return resp

    @routes.get("/snapshot/{cam_id}.jpg")
    async def snapshot(request: web.Request):
        cam = cam_or_404(request)
        frame = cam.frames.latest
        if frame is None:
            raise web.HTTPNotFound(text="No frame yet")
        age = cam.frames.age() or 0.0
        live = cam.state.connected and age <= FROZEN_AFTER
        lut = (describe_colour(cam.state) or {}).get("lut") if request.query.get("view") == "1" else None
        if lut:       # ?view=1: a log picture made to look normal, to judge it by. state.colour.lut says which LUT
            frame = await asyncio.to_thread(viewlut.apply, frame, lut)
        return web.Response(body=frame, content_type="image/jpeg", headers={
            "Cache-Control": "no-cache", "X-Frame-Age-Ms": str(round(age * 1000)), "X-Frame-Live": "1" if live else "0",
            "Access-Control-Expose-Headers": "X-Frame-Age-Ms, X-Frame-Live"})

    # ----- the desktop app ------------------------------------------------------
    @routes.get("/api/ping")
    async def ping(request):
        """Lets the window, a second start of the app and the suite's other apps know this server is up and
        ours. Answered without the PIN (but not while phone access is off), then without the process id."""
        inside = {"pid": os.getpid()} if lan is None or lan.allowed(request) else {}
        return web.json_response({"app": "multicam-viewer", "version": __version__, "api": API_VERSION, **inside,
                                  "grants": bool(lan and lan.grants.key), **suite.ping_fields(manager.busy(), manager.unsure())},
                                 headers={"Cache-Control": "no-store"})

    @routes.get("/api/suite")
    async def suite_manifest(_request):
        return web.json_response(await asyncio.to_thread(suite.manifest))

    @routes.post("/api/window/show")
    async def window_show(request: web.Request):
        """A second start of the app on this PC: bring this one's window up instead."""
        if not on_this_computer(request):
            raise web.HTTPForbidden(text="Only from this computer")
        desktop, data = request.app.get("desktop", {}), await body(request)
        show, full = desktop.get("show"), desktop.get("fullscreen")
        want = data.get("fullscreen") if isinstance(data, dict) and isinstance(data.get("fullscreen"), bool) else None
        if desktop.get("reopen"):        # a browser's window, not the app's own
            return web.json_response({"shown": await desktop["reopen"](want)})
        shown = bool(show and await show())
        if shown and full and want is not None:
            await full(want)
        return web.json_response({"shown": shown})

    @routes.get("/api/window/fullscreen")
    @routes.post("/api/window/fullscreen")
    async def window_fullscreen(request: web.Request):
        """The app's own window: is it full screen, or {on: bool} to change it."""
        if not (lan.is_host(request) if lan else on_this_computer(request)):
            raise web.HTTPForbidden(text="Only from this computer")
        full = request.app.get("desktop", {}).get("fullscreen")
        if not full:
            return web.json_response({"ok": True, "window": False, "on": False})
        data = await body(request) if request.method == "POST" else {}
        on = data.get("on") if isinstance(data, dict) and isinstance(data.get("on"), bool) else None
        return web.json_response({"ok": True, "window": True, "on": await full(on)})

    # ----- state ---------------------------------------------------------------
    @routes.get("/api/state")
    async def state(_request):
        return web.json_response(manager.snapshot())

    @routes.get("/api/drivers")
    async def drivers(_request):
        return web.json_response({
            "drivers": [{"id": k, "label": v.driver_label, "fields": (device.fields() if k == "device" else DRIVER_FIELDS.get(k, [])) + COMMON_FIELDS}
                        for k, v in DRIVERS.items() if k != "borrowed" and (k != "device" or device.address()) and (k != "webcam" or webcam.system())] + [
                {"id": KIT + p.id, "label": p.name, "fields": p.all_fields() + COMMON_FIELDS, "find": p.how == "bluetooth",
                 "hint": f"{p.what}. From a plug-in".lstrip(". ")}
                for p in (manager.kit.on.values() if manager.kit else []) if p.device == "camera"],
            "settings": SETTING_LABELS,
        })

    def from_page(text: str) -> None:
        """What a viewer may send on /ws: {type: "freestyle_mark", framed?}."""
        try:
            data = json.loads(text)
        except ValueError:
            return
        if isinstance(data, dict) and data.get("type") == "freestyle_mark":
            manager.mark(str(data.get("source") or "page")[:20], bool(data.get("framed")))

    @routes.get("/ws")
    async def ws_handler(request: web.Request):
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)

        def listener(msg):
            try:
                queue.put_nowait(msg)
            except asyncio.QueueFull:
                pass

        manager.add_listener(listener)
        desktop = request.app.get("desktop", {})
        own = 1 if on_this_computer(request) else 0
        desktop["pages"] = desktop.get("pages", 0) + own      # window.py: whether the window is there still, on a Mac
        page = 1 if "Origin" in request.headers else 0      # a browser's, not the PiPrompter's own line
        desktop["viewers"] = desktop.get("viewers", 0) + page
        await ws.send_json(manager.snapshot())

        async def pump():
            while True:
                msg = await queue.get()
                await ws.send_json(msg)

        pump_task = asyncio.create_task(pump())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.ERROR:
                    break
                if msg.type == WSMsgType.TEXT:
                    from_page(msg.data)
        finally:
            pump_task.cancel()
            manager.remove_listener(listener)
            desktop["pages"] -= own
            desktop["viewers"] -= page
        return ws

    # ----- control --------------------------------------------------------------
    async def body(request: web.Request) -> dict:
        try:
            return await request.json()
        except json.JSONDecodeError:
            return {}

    @routes.post("/api/cameras/{cam_id}/setting")
    async def set_setting(request: web.Request):
        cam = cam_or_404(request)
        data = await body(request)
        try:
            note = await cam.change_setting(str(data["key"]), str(data["value"]))
        except (CameraError, KeyError) as exc:
            return json_error(exc)
        reply = {"ok": True, "camera": cam.to_dict()}
        if isinstance(note, str) and note:
            reply["note"] = note   # e.g. "Nearest supported: 4500K"
        return web.json_response(reply)

    @routes.post("/api/cameras/{cam_id}/record")
    async def record(request: web.Request):
        cam = cam_or_404(request)
        data = await body(request)
        try:
            await manager.record_one(cam, bool(data.get("on", not (cam.state.recording or cam.state.recording_unsure))))
        except CameraError as exc:
            return json_error(exc)
        return web.json_response({"ok": True, "camera": cam.to_dict()})

    @routes.post("/api/cameras/{cam_id}/stopped")
    async def stopped(request: web.Request):
        """A person says that a camera nobody can be sure of (``recording_unsure``) has stopped."""
        cam = cam_or_404(request)
        try:
            await manager.settle(cam)
        except CameraError as exc:
            return json_error(exc)
        return web.json_response({"ok": True, "camera": cam.to_dict()})

    @routes.post("/api/cameras/{cam_id}/enabled")
    async def enable(request: web.Request):
        """{on}: false turns the camera off (kept, but nothing looks for it or connects to it)."""
        cam = cam_or_404(request)
        data = await body(request)
        if not isinstance(data.get("on"), bool):
            return json_error("Send on: true or false")
        try:
            await manager.set_enabled(cam.id, data["on"])
            if manager.lending:
                manager.lending.by_hand(cam.id)
        except CameraError as exc:
            return json_error(exc)
        return web.json_response({"ok": True, "camera": cam.to_dict()})

    @routes.post("/api/cameras/{cam_id}/hold")
    async def hold(request: web.Request):
        """{on}: true puts the camera on hold, so nobody can change its settings until it is released."""
        cam = cam_or_404(request)
        data = await body(request)
        if not isinstance(data.get("on"), bool):
            return json_error("Send on: true or false")
        manager.set_held(data["on"], cam.id)
        return web.json_response({"ok": True, "camera": cam.to_dict()})

    async def rotate(request: web.Request, cam_id: str | None):
        rotation = (await body(request)).get("rotation")
        if type(rotation) is not int or rotation not in ROTATIONS:   # not True, 90.0 or "90"
            return json_error("Send rotation: 0, 90, 180 or 270")
        manager.set_rotation(rotation, cam_id)
        return web.json_response({"ok": True, "rotation": {c.id: c.rotation for c in manager.cameras}})

    @routes.post("/api/cameras/{cam_id}/rotation")
    async def rotate_one(request: web.Request):
        """{rotation}: how far every screen turns this camera's picture, clockwise. The camera isn't touched."""
        return await rotate(request, cam_or_404(request).id)

    @routes.post("/api/rotation")
    async def rotate_all(request: web.Request):
        """The same for every camera."""
        return await rotate(request, None)

    async def save_guides(request: web.Request, cam_id: str | None):
        try:
            chosen = guides.checked((await body(request)).get("guides"))
        except ValueError as exc:
            return json_error(str(exc))
        manager.set_guides(chosen, cam_id)
        return web.json_response({"ok": True, "guides": chosen})

    @routes.post("/api/cameras/{cam_id}/guides")
    async def guides_one(request: web.Request):
        """{guides}: the lines every screen draws over this camera's preview. The camera isn't touched."""
        return await save_guides(request, cam_or_404(request).id)

    @routes.post("/api/guides")
    async def guides_all(request: web.Request):
        """The same guides for every camera."""
        return await save_guides(request, None)

    @routes.post("/api/hold")
    async def hold_all(request: web.Request):
        """{on?, rec?}: hold or release every camera; ``rec``: whether hold locks a camera's own REC button too."""
        data = await body(request)
        if not data or not all(isinstance(data.get(k, False), bool) for k in ("on", "rec")):
            return json_error("Send on or rec: true or false")
        if "rec" in data:
            manager.set_hold_rec(data["rec"])
        if "on" in data:
            manager.set_held(data["on"])
        return web.json_response({"ok": True, "held": [c.id for c in manager.cameras if c.held],
                                  "rec": bool(manager.config.get("hold_rec"))})

    @routes.post("/api/cameras/{cam_id}/copy_settings")
    async def copy_to(request: web.Request):
        source = cam_or_404(request)
        data = await body(request)
        keys = [k for k in COPY_KEYS if k in data.get("keys", COPY_KEYS)]
        wanted = data.get("to") or []
        targets = [c for c in manager.cameras if c.id in wanted and c is not source]
        if not targets or not keys:
            return json_error("Pick at least one camera and one setting")
        if not source.state.connected:
            return json_error(f"{source.name} is offline, so its settings may be out of date")
        results = await asyncio.gather(*(copy_settings(source, t, keys) for t in targets))
        return web.json_response({"ok": True, "results": {t.id: r for t, r in zip(targets, results)}})

    # ----- marks and takes --------------------------------------------------------------
    @routes.post("/api/mark")
    async def mark(request: web.Request):
        """"That went wrong", from a page or the prompter: logged in the take and sent on /ws."""
        data = await body(request)
        msg = manager.mark(str(data.get("source") or "api")[:20], bool(data.get("framed")))
        return web.json_response({"ok": True, "mark": msg})

    # ----- the live switcher ----------------------------------------------------------------
    @routes.get("/api/switcher")
    async def switcher_state(_request):
        return web.json_response({"ok": True, "switcher": manager.switcher.to_dict()})

    @routes.post("/api/switcher")
    async def switcher_change(request: web.Request):
        """{on?, auto?, auto_main?, auto_often?, auto_pace?, auto_swing?, countdown?, countdown_seconds?}: live switching on or off,
        choosing cameras by itself on or off and how, the countdown on or off, and its length in seconds."""
        data = await body(request)
        try:
            s = manager.switcher.configure(
                on=None if "on" not in data else bool(data["on"]),
                auto=None if "auto" not in data else bool(data["auto"]),
                auto_main=data.get("auto_main"), auto_often=data.get("auto_often"), auto_pace=data.get("auto_pace"),
                auto_swing=data.get("auto_swing"),
                countdown=None if "countdown" not in data else bool(data["countdown"]),
                countdown_seconds=None if data.get("countdown_seconds") is None else float(data["countdown_seconds"]))
        except (TypeError, ValueError) as exc:
            return json_error(str(exc) if "countdown" in str(exc) or "auto_" in str(exc) else "countdown_seconds must be a number")
        return web.json_response({"ok": True, "switcher": s})

    @routes.post("/api/speech")
    async def speech(request: web.Request):
        """{speaking: bool, quiet_for?: seconds, camera?, wide?: cameras' ids}: whether somebody speaks, from the prompter, so that Auto cuts
        between sentences; and with a microphone for each person, whose camera that is, so that it follows them."""
        data = await body(request)
        quiet = data.get("quiet_for") or 0
        if not isinstance(data.get("speaking"), bool) or isinstance(quiet, bool) or not isinstance(quiet, (int, float)) or not 0 <= quiet <= 3600:
            return json_error("speaking must be true or false, and quiet_for a number of seconds")
        cameras = [data.get(k) or None for k in ("camera", "wide")]
        if any(c is not None and not isinstance(c, str) for c in cameras):
            return json_error("camera and wide are cameras' ids")
        manager.switcher.auto.heard(data["speaking"], float(quiet), *cameras)
        return web.json_response({"ok": True, "auto": manager.switcher.auto.on})

    @routes.post("/api/script_camera")
    async def script_camera(request: web.Request):
        """{camera_id} or {auto: true}: the reader got to a camera mark in the prompter's script. Only counts while Auto chooses."""
        data = await body(request)
        if not data.get("camera_id") and data.get("auto") is not True:
            return json_error("camera_id, or auto: true")
        try:
            result = manager.switcher.script(str(data["camera_id"]) if data.get("camera_id") else None)
        except CameraError as exc:
            return json_error(str(exc))
        return web.json_response({"ok": True, "result": result})

    @routes.post("/api/switch")
    async def switch(request: web.Request):
        """{camera_id} or {step: 1 | -1}, and optionally {countdown: bool} for this one cut."""
        data = await body(request)
        try:
            result = manager.switcher.cut(
                camera_id=str(data["camera_id"]) if data.get("camera_id") else None,
                step=int(data.get("step") or 0),
                countdown=None if data.get("countdown") is None else bool(data["countdown"]),
                source=str(data.get("source") or "page")[:20])
        except (CameraError, ValueError) as exc:
            return json_error(str(exc))
        return web.json_response({"ok": True, "result": result, "switcher": manager.switcher.to_dict()})

    @routes.get("/api/takes")
    async def takes(_request):
        return web.json_response({"ok": True, "takes": manager.takes.list()})

    @routes.get(r"/api/takes/{take_id:[\w-]+}.{fmt:json|csv}")
    async def take_file(request: web.Request):
        take_id, fmt = request.match_info["take_id"], request.match_info["fmt"]
        take = manager.takes.load(take_id)
        if not take:
            raise web.HTTPNotFound(text="No such take")
        if is_newer(take):
            return json_error(NEWER, 409)
        name = f"multicam-take-{take_id}.{fmt}"
        headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-cache"}
        if fmt == "csv":
            return web.Response(text=to_csv(take), content_type="text/csv", charset="utf-8", headers=headers)
        return web.json_response(take, headers=headers)

    # ----- a camera's picture during a take (proxies.py) -----------------------------------
    def take_or_404(request: web.Request) -> dict:
        take = manager.takes.load(request.match_info["take_id"])
        if not take:
            raise web.HTTPNotFound(text="No such take")
        if is_newer(take):
            raise web.HTTPConflict(text=NEWER)
        return take

    @routes.get(r"/api/takes/{take_id:[\w-]+}/cameras")
    async def take_cameras(request: web.Request):
        take = take_or_404(request)
        cams = await asyncio.to_thread(manager.pictures.cameras, take)
        return web.json_response({"ok": True, "take_id": take["id"], "started": take["started"], "ended": take["ended"],
                                  "recording": manager.pictures.current == take["id"], "cameras": cams})

    @routes.get(r"/api/takes/{take_id:[\w-]+}/cameras/{cam_id:[\w-]+}/proxy")
    async def take_proxy(request: web.Request):
        take_id, cam_id = request.match_info["take_id"], request.match_info["cam_id"]
        times = await asyncio.to_thread(manager.pictures.times, take_id, cam_id)
        if not times:
            raise web.HTTPNotFound(text="No pictures of this camera for this take")
        return web.json_response({"ok": True, "take_id": take_id, "camera_id": cam_id, "times": times},
                                 headers={"Cache-Control": "no-cache"})

    @routes.get(r"/api/takes/{take_id:[\w-]+}/cameras/{cam_id:[\w-]+}/proxy/frame")
    async def take_frame(request: web.Request):
        """``?ts=`` (ms since 1970): the picture on screen at that time, or ``?n=``: picture number n."""
        try:
            want = {k: int(float(request.query[k])) for k in ("ts", "n") if k in request.query}
        except (ValueError, OverflowError):
            raise web.HTTPBadRequest(text="ts and n are numbers")
        if len(want) != 1:
            raise web.HTTPBadRequest(text="Send ts or n")
        found = await asyncio.to_thread(manager.pictures.frame, request.match_info["take_id"],
                                        request.match_info["cam_id"], **want)
        if not found:
            raise web.HTTPNotFound(text="No such picture")
        n, ts, jpeg = found
        return web.Response(body=jpeg, content_type="image/jpeg", headers={
            "X-Frame-N": str(n), "X-Frame-Ts": str(ts),
            "Cache-Control": "private, max-age=3600" if "n" in want else "no-cache"})

    async def pictures_state() -> dict:
        return {"ok": True, **manager.pictures.settings, "paused": manager.pictures.full,
                "used_bytes": await asyncio.to_thread(manager.pictures.used)}

    @routes.get("/api/take_pictures")
    async def get_take_pictures(_request):
        return web.json_response(await pictures_state())

    @routes.post("/api/take_pictures")
    async def set_take_pictures(request: web.Request):
        """{on?, keep_days? (0: until the space is needed), min_free_gb?}; for the next take."""
        try:
            manager.pictures.change(await body(request))
        except (TypeError, ValueError) as exc:
            return json_error(str(exc))
        return web.json_response(await pictures_state())

    # ----- LUTs ------------------------------------------------------------------
    def lut_path(name: str) -> Path:
        if not LUT_NAME.fullmatch(name):
            raise web.HTTPBadRequest(text="Bad LUT name")
        return manager.lut_dir / f"{name}.cube"

    @routes.get("/api/luts")
    async def luts(_request):
        names = sorted((p.stem for p in manager.lut_dir.glob("*.cube")), key=str.lower)
        return web.json_response({"luts": [n for n in names if LUT_NAME.fullmatch(n) and n not in viewlut.BUILT_IN],
                                  "built_in": list(viewlut.BUILT_IN)})

    @routes.get("/api/luts/{name}")
    async def get_lut(request: web.Request):
        if request.match_info["name"] in viewlut.BUILT_IN:
            return web.Response(text=await asyncio.to_thread(viewlut.cube, request.match_info["name"]))
        path = lut_path(request.match_info["name"])
        if not path.is_file():
            raise web.HTTPNotFound(text="No such LUT")
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    @routes.put("/api/luts/{name}")
    async def put_lut(request: web.Request):
        path = lut_path(request.match_info["name"])
        if path.stem in viewlut.BUILT_IN:
            return json_error("That name belongs to one that comes with the app")
        data = await request.read()
        if b"LUT_3D_SIZE" not in data[:65536]:
            return json_error("That isn't a 3D .cube LUT")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return web.json_response({"ok": True, "name": path.stem})

    @routes.delete("/api/luts/{name}")
    async def delete_lut(request: web.Request):
        lut_path(request.match_info["name"]).unlink(missing_ok=True)
        return web.json_response({"ok": True})

    @routes.post("/api/record_all")
    async def record_all(request: web.Request):
        """{on?, source?}: ``source`` says who asked, and comes back in the ``recording`` event and the take."""
        data = await body(request)
        on = data.get("on")
        if on is None:
            on = not any(c.state.recording and c.state.connected for c in manager.cameras)
        errors = await manager.record_all(bool(on), str(data.get("source") or "all")[:20])
        return web.json_response({"ok": not any(errors.values()), "errors": errors})

    @routes.post("/api/preview_quality")
    async def preview_quality(request: web.Request):
        """The same preview quality for every camera."""
        data = await body(request)
        try:
            errors = await manager.set_preview_all(str(data.get("preset", "")))
        except CameraError as exc:
            return json_error(str(exc))
        return web.json_response({"ok": True, "errors": {k: v for k, v in errors.items() if v}})

    # ----- phones and tablets on the Wi-Fi --------------------------------------------------
    def may_see_pin(request: web.Request) -> bool:
        """The PIN is for this computer's own screen and for devices that signed in with it. True for the first."""
        if not lan:
            raise web.HTTPNotFound(text="Phone access isn't available here")
        here = lan.is_host(request)
        if not here and not lan.signed_in(request):
            raise web.HTTPForbidden(text="Only on the computer itself, or on a device that was let in")
        device = None if here else lan.device(request)
        if device and device["via"] == "internet":
            raise web.HTTPForbidden(text="Not from the internet")
        return here

    def sign_in(request: web.Request, resp: web.Response) -> web.Response:
        try:
            give(resp, lan.let_in(request.headers.get("User-Agent", "")))
        except OSError as exc:
            log.warning("phones: %s couldn't be put on the list: %s", request.remote, exc)
            return json_error("The PIN is right, but the list of devices can't be used. Set a new PIN on the computer itself", 503)
        return resp

    async def lan_answer(here: bool) -> web.Response:
        firewall = await asyncio.to_thread(lan.firewall_status) if lan.enabled and here else None
        found = await suite.studio() if lan.enabled else {}
        # Where Studio is open to other devices too, a phone starts there and opens Multicam from it
        doors = [f"http://{URL(u).host}:{found['port']}/" for u in lan.urls()] if found.get("open") else []
        return web.json_response({"ok": True, **lan.state(), "studio_urls": doors, "own_screen": here, "firewall": firewall},
                                 headers={"Cache-Control": "no-store"})

    @routes.get("/login")
    async def login_page(_request):
        return web.FileResponse(WEB_DIR / "login.html", headers={"Cache-Control": "no-cache"})

    @routes.post("/api/login")
    async def login(request: web.Request):
        if not lan:
            raise web.HTTPNotFound()
        data = await body(request)
        was_locked = lan.locked_for()
        why = lan.try_pin(request.remote or "?", str(data.get("pin", "")))
        if lan.locked_for() and not was_locked:
            manager.emit({"type": "pin_locked", "seconds": lan.locked_for()})    # said on every screen that is in
        if why:
            log.info("phones: wrong PIN from %s", request.remote)
            return json_error(why, 403)
        log.info("phones: %s signed in", request.remote)
        resp = web.json_response({"ok": True})
        # Asked by a program here (an older PiPrompter, for a device it lets in itself): there is no device to remember
        return resp if on_this_computer(request) else sign_in(request, resp)

    @routes.get("/api/studio")
    @routes.post("/api/studio")
    async def studio_home(request: web.Request):
        """The Home button. GET: {port} of the Studio this device can go back to, 0 if there is none. POST: go there. On the
        computer itself Studio brings its own window forward (``shown``); anywhere else the page goes to its address."""
        here = on_this_computer(request)
        found = await suite.studio(show=here and request.method == "POST")
        port = found.get("port", 0) if here or found.get("open") else 0
        return web.json_response({"port": port, "shown": found.get("shown") is True}, headers={"Cache-Control": "no-store"})

    @routes.get("/api/quit")
    @routes.post("/api/quit")
    async def quit_for_studio(request: web.Request):
        """For Studio on this same computer, before an update or when its window is closed. GET: {busy}, what is under way.
        POST: close, but never while a camera records or may be, nor, asked gently, while a page of it is open on any device
        (Studio's window was closed: a phone may still be looking). A web page can't ask: its browser says where it is from."""
        if not on_this_computer(request) or "Origin" in request.headers:
            return json_error("Only Studio on this computer can do that", 403)
        busy = "recording" if manager.busy() or manager.unsure() else ""
        if request.method == "POST":
            if not busy and (request.app.get("desktop", {}).get("viewers") or (manager.lending and manager.lending.using)
                             or (manager.clips and manager.clips.busy)) and (await body(request)).get("gently"):
                busy = "in use"
            if busy:
                return web.json_response({"error": "Multicam is busy", "busy": busy}, status=409)
            asyncio.get_running_loop().call_later(0.3, request.app["quit"].set)
        return web.json_response({"busy": busy}, headers={"Cache-Control": "no-store"})

    @routes.get("/api/ask")
    async def ask_instead(_request):
        """Where a device can ask to come in instead of typing the PIN: the PiPrompter here, if it is running and says it can."""
        url = await suite.asks_at()
        return web.json_response(url, headers={"Cache-Control": "no-store"})

    @routes.post("/api/auth/grant")
    async def auth_grant(request: web.Request):
        """For the PiPrompter on this same computer only: a code that signs one device in (grants.py)."""
        if not lan or lan.grants.key is None:
            raise web.HTTPNotFound()
        if not on_this_computer(request):
            log.warning("phones: a grant was asked for from %s, not from this computer", request.remote)
            return json_error("Only from this computer", 403)
        status, answer = lan.grants.ask(request.headers.get(KEY_HEADER, ""), await body(request))
        if status == 200 and not lan.enabled and (await body(request)).get("via") != "kiosk":
            status, answer = 409, {"error": "Phone access is turned off in multicam"}
        return web.json_response({"ok": False, **answer}, status=status, headers={"Cache-Control": "no-store"})

    @routes.post("/api/auth/exchange")
    async def auth_exchange(request: web.Request):
        if not lan:
            raise web.HTTPNotFound()
        data = await body(request)
        cookie, why = lan.swap(request.remote or "?", str(data.get("code") or "") if isinstance(data, dict) else "",
                              on_this_computer(request))
        if not cookie:
            return json_error(why, 403)
        resp = web.json_response({"ok": True}, headers={"Cache-Control": "no-store"})
        lan.give_code_cookie(resp, cookie)
        return resp

    @routes.delete("/api/lan/devices/{device_id}")
    async def lan_remove(request: web.Request):
        here = may_see_pin(request)
        try:
            if not lan.remove_device(request.match_info["device_id"]):
                return json_error("That device isn't in the list any more", 404)
        except OSError as exc:
            return json_error(f"It couldn't be removed: {exc}", 503)
        return await lan_answer(here)

    @routes.get("/api/lan")
    async def lan_state(request: web.Request):
        return await lan_answer(may_see_pin(request))

    @routes.post("/api/lan")
    async def lan_change(request: web.Request):
        here = may_see_pin(request)
        data = await body(request)
        if "needed" in data:
            if not isinstance(data["needed"], bool):
                return json_error("needed is true or false")
            try:
                lan.need_pin(data["needed"])
            except OSError as exc:
                return json_error(f"That couldn't be saved: {exc}", 503)
            log.info("phones: the PIN was turned %s from %s", "on" if data["needed"] else "off", "this computer" if here else request.remote)
        if "enabled" in data and not here:
            return json_error("Turn this on or off on the computer itself: a phone would shut itself out", 403)
        device = None if here else lan.device(request)
        keep = device["id"] if device else ""      # the one that changes it stays signed in
        try:
            if "pin" in data:
                why = lan.set_pin(data["pin"], data.get("again", ""), keep)
                if why:
                    return json_error(why)
            elif data.get("new_pin"):
                lan.new_pin(keep)
        except OSError as exc:
            return json_error(f"The PIN couldn't be changed: {exc}", 503)
        if "pin" in data or data.get("new_pin"):
            log.info("phones: the PIN was changed from %s", "this computer" if here else request.remote)
        if "enabled" in data:
            await lan.set_enabled(bool(data["enabled"]))
        resp = await lan_answer(here)
        return resp if here or device or not lan.enabled else sign_in(request, resp)    # it had an older version's cookie

    @routes.get("/api/lan/qr.svg")
    async def lan_qr(request: web.Request):
        may_see_pin(request)
        url = request.query.get("url", "")
        if not re.fullmatch(r"http://[\w.:\[\]-]+/?", url):
            raise web.HTTPBadRequest(text="Bad address")
        return web.Response(text=qr_svg(url), content_type="image/svg+xml")

    @routes.get("/manifest.webmanifest")
    async def manifest(_request):
        return web.json_response({
            "name": "Multicam viewer", "short_name": "Multicam", "start_url": "/", "scope": "/",
            "display": "standalone", "orientation": "any", "background_color": "#0C0B14",
            "theme_color": "#0C0B14",
            "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png",
                       "purpose": "any maskable"}],
        }, content_type="application/manifest+json")

    # ----- updates --------------------------------------------------------------------
    def updater():
        if not manager.updater:
            raise web.HTTPNotFound(text="Updates aren't available here")
        return manager.updater

    @routes.get("/api/update")
    async def update_state(_request):
        return web.json_response({"ok": True, "update": updater().state()})

    @routes.post("/api/update/check")
    async def update_check(_request):
        try:
            return web.json_response({"ok": True, "update": await updater().check()})
        except selfupdate.UpdateError as exc:
            return json_error(str(exc))

    @routes.post("/api/update/download")
    async def update_download(_request):
        try:
            state = await updater().download()
        except selfupdate.UpdateError as exc:
            return json_error(str(exc))
        if state["status"] != "ready":
            return json_error(state.get("error") or "The update couldn't be downloaded")
        return web.json_response({"ok": True, "update": state})

    @routes.post("/api/update/restart")
    async def update_restart(request: web.Request):
        try:
            updater().restart()
        except (selfupdate.UpdateError, OSError) as exc:
            return json_error(str(exc))
        asyncio.get_running_loop().call_later(0.5, request.app["quit"].set)
        return web.json_response({"ok": True})

    @routes.post("/api/cameras/{cam_id}/update_box")
    async def update_box(request: web.Request):
        """Send this app's own version to the relay box behind this camera."""
        cam = cam_or_404(request)
        if not hasattr(cam, "update_box"):
            return json_error("Only a relay box can be updated from here")
        try:
            data = await asyncio.to_thread(own_release_zip)
            version = await cam.update_box(data, __version__)
        except (CameraError, selfupdate.UpdateError) as exc:
            return json_error(str(exc))
        return web.json_response({"ok": True, "version": version})

    @routes.post("/api/box/meet")
    async def box_meet(request: web.Request):
        """Relay box only: a monitor says who it is, so that this box takes new software from it later."""
        if not box:
            raise web.HTTPNotFound(text="Not a relay box")
        if not on_local_network(request.remote):
            return json_error("Only from the local network", 403)
        if not monitors.meet(request.headers.get(boxkey.KEY_HEADER, "")):
            return json_error(boxkey.TOO_LATE, 403)
        return web.json_response({"ok": True})

    @routes.post("/api/box/update")
    async def box_update(request: web.Request):
        """Relay box only: install a release zip sent by a monitor on the same network, then restart."""
        if not box:
            raise web.HTTPNotFound(text="Not a relay box")
        if not on_local_network(request.remote):
            return json_error("Updates are only accepted from the local network", 403)
        sha256 = request.headers.get("X-Sha256", "")
        if not monitors.takes(sha256, request.headers.get(boxkey.SIGNATURE_HEADER, "")):
            log.warning("refused an update from %s: not a monitor this box knows", request.remote)
            return json_error(boxkey.NOT_KNOWN, 403)
        data = await request.read()
        try:
            version = await asyncio.to_thread(
                selfupdate.install_box_update, data, sha256,
                Path(box["app_dir"]), __version__, box.get("work_dir"), box.get("state_file"))
        except selfupdate.UpdateError as exc:
            return json_error(str(exc))
        except OSError as exc:
            log.exception("box update failed")
            return json_error(f"Couldn't install the update: {exc}")
        log.info("box updated from v%s to v%s by %s; restarting", __version__, version, request.remote)
        restart = box.get("restart") or (lambda: os.kill(os.getpid(), signal.SIGTERM))
        asyncio.get_running_loop().call_later(1.0, restart)
        return web.json_response({"ok": True, "version": version, "from": __version__})

    # ----- studio lights --------------------------------------------------------
    lights = manager.lights

    def light_errors(handler):
        async def answered(request: web.Request) -> web.Response:
            try:
                return web.json_response({"ok": True, **(await handler(request) or {})})
            except (LookThere, SceneThere) as exc:
                return web.json_response({"ok": False, "error": str(exc), "exists": True}, status=409)
            except LiveThere as exc:      # the page asks the person, says so with /api/kit/live, and tries again
                return web.json_response({"ok": False, "error": str(exc), "live": {"id": exc.camera.id, "name": exc.camera.name},
                                          "cameras": [{"id": c.id, "name": c.name} for c in exc.cameras]}, status=409)
            except (LightError, KitError) as exc:
                return json_error(exc)
        return answered

    async def fields(request: web.Request) -> dict:
        data = await body(request)
        if not isinstance(data, dict):
            raise LightError("Send a JSON object")
        return data

    if box is None and not practises:      # a relay box has no lights of its own, and nobody practises on real ones
        @routes.get("/api/lights")
        async def lights_state(_request):
            return web.json_response(lights.to_dict())

        @routes.post("/api/lights/find")
        @light_errors
        async def lights_find(_request):
            """Listens for lights nearby: {found: [{key, name, signal, free}]}. free: false belongs to another app. joined: true, adding it
            stopped part way and the same call finishes it."""
            return {"found": await lights.find()}

        @routes.post("/api/lights/check")
        @light_errors
        async def lights_check(_request):
            await lights.check()

        @routes.post("/api/lights")
        @light_errors
        async def lights_add(request: web.Request):
            """{key, name, kind: "white" or "colour"}: takes the light into our network. Up to a minute."""
            data = await fields(request)
            return {"id": (await lights.add(data.get("key"), data.get("name"), data.get("kind")))["id"]}

        @routes.get("/api/lights/home")
        @light_errors
        async def home_find(_request):
            """What Home Assistant has: {found: [{entity, name, area, kind, plug, away, added}]}."""
            return {"found": await lights.find_home()}

        @routes.post("/api/lights/home")
        @light_errors
        async def home_link(request: web.Request):
            """{url, token}: tried first, then kept on this computer. No answer ever has the token in it."""
            data = await fields(request)
            await lights.link_home(data.get("url"), data.get("token"))

        @routes.delete("/api/lights/home")
        @light_errors
        async def home_unlink(_request):
            await lights.unlink_home()

        @routes.post("/api/lights/home/add")
        @light_errors
        async def home_add(request: web.Request):
            """{entity, sure}: one of those found. It is then a light like the others. sure: the person said that one Home Assistant
            doesn't describe is a blind."""
            data = await fields(request)
            return {"id": (await lights.add_home(data.get("entity"), data.get("sure") is True))["id"]}

        @routes.post("/api/lights/all")
        @light_errors
        async def lights_all(request: web.Request):
            """{on}, or {only: [ids]}: these on and the others off"""
            data = await fields(request)
            if "only" in data:
                return lights.set_only(data["only"])
            if not isinstance(data.get("on"), bool):
                raise LightError("on is true or false")
            lights.set_all(data["on"])

        @routes.post("/api/lights/{light_id}/state")
        @light_errors
        async def lights_set(request: web.Request):
            """Any of {on, mode, brightness, kelvin, hue, saturation, effect: {name, speed, ...}}. Answers at once; {type: "lights"} on /ws says how it went."""
            lights.set(request.match_info["light_id"], await fields(request))

        @routes.post("/api/lights/{light_id}/blink")
        @light_errors
        async def lights_blink(request: web.Request):
            """On for a moment, or off if it is on, and back: to see which one it is. Not while a camera records."""
            if manager.busy() or manager.unsure():
                raise LightError("Not while a camera is recording")
            lights.blink(request.match_info["light_id"])

        @routes.get("/api/lights/{light_id}/effects")
        @light_errors
        async def lights_effects(request: web.Request):
            """What a strip can do: {effects, palettes, listens}."""
            return lights.effects(request.match_info["light_id"])

        @routes.post("/api/lights/{light_id}/strip")
        @light_errors
        async def lights_cut(request: web.Request):
            """{first, last}: the LEDs of the whole row that are this strip, counted from 1."""
            data = await fields(request)
            await lights.cut_strip(request.match_info["light_id"], data.get("first"), data.get("last"))

        @routes.post("/api/lights/strips")
        @light_errors
        async def strips_look(request: web.Request):
            """{url} of a WLED controller: {url, mac, name, strips: [{seg, name, leds, added}]}."""
            return await lights.look_for_strips((await fields(request)).get("url"))

        @routes.post("/api/lights/strips/add")
        @light_errors
        async def strips_add(request: web.Request):
            """{url, seg}"""
            data = await fields(request)
            return {"id": (await lights.add_strip(data.get("url"), data.get("seg")))["id"]}

        @routes.post("/api/lights/animate")
        @light_errors
        async def lights_animate(request: web.Request):
            """An animation (animate.py) for the lights in it, or for those that are on. change: true changes the one that is on."""
            return {"animation": lights.animate(await fields(request))}

        @routes.post("/api/lights/still")
        @light_errors
        async def lights_still(_request):
            """Ends the animation. Every light is how it is set."""
            lights.still()

        @routes.post("/api/lights/back")
        @light_errors
        async def lights_back(_request):
            """As the lights were before the last change."""
            await lights.put_back()

        @routes.post("/api/lights/cue")
        @light_errors
        async def lights_cue(request: web.Request):
            """{look: its name, or a colour or an animation, seconds?, before?, read?} or {flash: true}: what a mark in a script asks for.

            ``read``: a name for the read it belongs to, so that /api/lights/cue/end can put the lights back as they were before its first mark."""
            lights.cue(await fields(request))

        @routes.post("/api/lights/cue/end")
        @light_errors
        async def lights_cue_end(request: web.Request):
            """{read}: that read is over. The lights go back to how they were before its first mark. {back: whether anything changed}"""
            return {"back": await lights.end_read((await fields(request)).get("read"))}

        @routes.post("/api/lights/cue/check")
        @light_errors
        async def lights_cue_check(request: web.Request):
            """{names: what marks say}: which of them can't be done, and what there is to offer."""
            return lights.check_cues((await fields(request)).get("names", []))

        @routes.put("/api/lights/places")
        @light_errors
        async def lights_places(request: web.Request):
            """{id: [x, y]}, or for a strip [x, y, x, y] from its first LED to its last. From 0 to 1, seen from the front."""
            given = await fields(request)
            await lights.put_places(given)
            await manager.room.from_places(list(given))

        @routes.post("/api/air/{air_id}/state")
        @light_errors
        async def air_state(request: web.Request):
            """A blind: {open: 0 to 100} or {stop: true}. A fan: {on, speed}. Air conditioning: {on, mode, temp}. {type: "lights"} on /ws says how it went."""
            lights.air.set(request.match_info["air_id"], await fields(request))

        @routes.patch("/api/air/{air_id}")
        @light_errors
        async def air_rename(request: web.Request):
            await lights.air.rename(request.match_info["air_id"], (await fields(request)).get("name"))

        @routes.delete("/api/air/{air_id}")
        @light_errors
        async def air_remove(request: web.Request):
            """It stays in Home Assistant, and as it is."""
            await lights.air.remove(request.match_info["air_id"])

        # The room (room.py): where the lights, cameras and people are, in metres
        @routes.get("/api/room")
        async def room_state(_request):
            return web.json_response(manager.room.to_dict())

        @routes.post("/api/room")
        @light_errors
        async def room_change(request: web.Request):
            """{things?, room?, now?, add?, remove?, group?, order?}: docs/lights.md. It says where things are; nothing real moves or is switched."""
            return await manager.room.change(await fields(request))

        @routes.post("/api/room/{room}/photos")
        @light_errors
        async def room_photo_add(request: web.Request):
            """A JPEG: a photo of that room. {photo: its id}"""
            return {"photo": await manager.room.add_photo(request.match_info["room"], await request.read())}

        @routes.get("/api/room/photos/{photo}.jpg")
        async def room_photo(request: web.Request):
            path = manager.room.photo(request.match_info["photo"])
            if path is None:
                raise web.HTTPNotFound(text="No photo")
            return web.FileResponse(path, headers={"Cache-Control": "private, no-store"})

        @routes.delete("/api/room/photos/{photo}")
        @light_errors
        async def room_photo_remove(request: web.Request):
            """For good."""
            await manager.room.remove_photo(request.match_info["photo"])

        @routes.post("/api/room/areas/{area}/go")
        @light_errors
        async def room_go(request: web.Request):
            """The presenter, the lights and the live camera go there. {name, look, scene, on, off, live, notes}. 409 with live: ask, as for a scene."""
            return await manager.room.go(request.match_info["area"])

        @routes.post("/api/room/back")
        @light_errors
        async def room_back(_request):
            """As the room was before the last change."""
            await manager.room.put_back()

        @routes.post("/api/animations")
        @light_errors
        async def animations_save(request: web.Request):
            """{name, animation?, replace?}: the one that is on, or the one that is sent. 409 with exists: true if there is one of that name."""
            data = await fields(request)
            return {"id": (await lights.save_animation(data.get("name"), data.get("animation"), data.get("replace") is True))["id"]}

        @routes.post("/api/animations/{animation_id}/use")
        @light_errors
        async def animations_use(request: web.Request):
            lights.use_animation(request.match_info["animation_id"])

        @routes.delete("/api/animations/{animation_id}")
        @light_errors
        async def animations_remove(request: web.Request):
            await lights.remove_animation(request.match_info["animation_id"])

        @routes.patch("/api/lights/{light_id}")
        @light_errors
        async def lights_rename(request: web.Request):
            """{name, kind?}"""
            data = await fields(request)
            await lights.rename(request.match_info["light_id"], data.get("name"), data.get("kind"))

        @routes.delete("/api/lights/{light_id}")
        @light_errors
        async def lights_remove(request: web.Request):
            """Frees the light for another app. ?force=1: forget it here even if it can't be reached."""
            await lights.remove(request.match_info["light_id"], request.query.get("force") == "1")

        @routes.post("/api/batteries/find")
        @light_errors
        async def batteries_find(_request):
            """The SmallRig batteries nearby, to pick from: {found: [{key, model, percent or null, id: "" or which of ours it is}]}. Adds none."""
            return {"found": await lights.find_batteries()}

        @routes.post("/api/batteries")
        @light_errors
        async def batteries_add(request: web.Request):
            """{key, name, powers: the id of a light, a camera or a plug-in's device, "pi", or "" for a spare}"""
            data = await fields(request)
            return {"id": (await lights.add_battery(data.get("key"), data.get("name"), data.get("powers", "")))["id"]}

        @routes.get("/api/sound")
        async def sound(_request):
            """{sound: {now, peak, clipping, open, missing, state}}: how loud the prompter's microphone here is. Null if there is none, and in a demo."""
            return web.json_response({"sound": await suite.sound() if manager.config_path else None}, headers={"Cache-Control": "no-store"})

        @routes.get("/api/sound/listen")
        async def sound_listen(request: web.Request):
            """That microphone, live, for this page's headphones: bare 16-bit mono sound, its rate in X-Rate. 404 if there is none, and in a demo."""
            resp = None
            async with aclosing(suite.listen()) as sounds:
                if manager.config_path:
                    async for rate, piece in sounds:
                        try:
                            if resp is None:
                                resp = web.StreamResponse(headers={"Content-Type": "application/octet-stream", "Cache-Control": "no-store", "X-Rate": rate})
                                await resp.prepare(request)
                            await resp.write(piece)
                        except ConnectionError:         # the page has gone
                            break
            return resp or json_error("No microphone to listen to", 404)

        @routes.get("/api/batteries/pi")
        async def batteries_pi(_request):
            """{battery: {percent, plugged, low, minutes_left}}: the one built into this Pi. Null if there is none, and in a demo."""
            return web.json_response({"battery": await suite.pi_battery() if manager.config_path else None})

        @routes.post("/api/batteries/check")
        @light_errors
        async def batteries_check(_request):
            await lights.batteries.check()

        @routes.patch("/api/batteries/{battery_id}")
        @light_errors
        async def batteries_change(request: web.Request):
            """{name?, powers?}. A battery that was on the same thing is a spare from then on."""
            await lights.change_battery(request.match_info["battery_id"], await fields(request))

        @routes.delete("/api/batteries/{battery_id}")
        @light_errors
        async def batteries_remove(request: web.Request):
            await lights.remove_battery(request.match_info["battery_id"])

        @routes.post("/api/batteries/{battery_id}/restore")
        @light_errors
        async def batteries_restore(request: web.Request):
            """Undoes the removal: {name}"""
            return {"name": (await lights.put_back_battery(request.match_info["battery_id"]))["name"]}

        @routes.post("/api/looks")
        @light_errors
        async def looks_save(request: web.Request):
            """{name, project?, replace?, air?: the ids of the blinds, fans and air conditioners in it}: how every light is set now. 409 with exists: true if there is one of that name. With lights: {id: {on, mode, brightness, ...}} it is those set so, and nothing in the room changes. {scene, name?}: the lights of a scene."""
            data = await fields(request)
            if data.get("scene") and manager.scenes:
                return {"id": (await lights.look_from(manager.scenes.get(data["scene"]), data.get("name")))["id"]}
            return {"id": (await lights.save_look(data.get("name"), data.get("project"), data.get("replace") is True, air=data.get("air"), lights=data.get("lights")))["id"]}

        @routes.post("/api/looks/{look_id}/use")
        @light_errors
        async def looks_use(request: web.Request):
            data = await request.json() if request.can_read_body else {}
            data = data if isinstance(data, dict) else {}
            return {"notes": lights.use_look(request.match_info["look_id"], data.get("seconds") or 0, data.get("only", False))}

        @routes.post("/api/looks/{look_id}/copy")
        @light_errors
        async def looks_copy(request: web.Request):
            """{project?}: another of it. {id, name}"""
            data = await request.json() if request.can_read_body else {}
            made = await lights.copy_look(request.match_info["look_id"], data.get("project") if isinstance(data, dict) else None)
            return {"id": made["id"], "name": made["name"]}

        @routes.patch("/api/looks/{look_id}")
        @light_errors
        async def looks_change(request: web.Request):
            """{name?, project?}, or {again: true}: it is how the lights are now. That answers with undo, for /api/removed."""
            data = await fields(request)
            if data.get("again") is True:
                return {"undo": await lights.look_again(request.match_info["look_id"])}
            await lights.change_look(request.match_info["look_id"], data)

        @routes.delete("/api/looks/{look_id}")
        @light_errors
        async def looks_remove(request: web.Request):
            """{undo}: for /api/removed. With ?archive=1 it goes in the Archive, not the recycle bin."""
            undo = await lights.remove_look(request.match_info["look_id"])
            if request.query.get("archive") == "1":
                await lights.gone.archive(undo)
            return {"undo": undo}

        # What was deleted, or saved over (gone.py)
        @routes.get("/api/removed")
        async def removed_list(_request):
            """{removed: [{id, kind: "look" or "scene", at, thing: the id it had, name, project, state: "deleted" or "archived"}]}, the last one first."""
            return web.json_response({"removed": lights.gone.shown()})

        def whose(gone_id: str) -> str:
            kind = lights.gone.get(gone_id)["kind"]
            if kind == "scene" and not manager.scenes:
                raise LightError("There are no scenes here")
            return kind

        @routes.post("/api/removed/{gone_id}/restore")
        @light_errors
        async def removed_restore(request: web.Request):
            """It is there again, or as it was before it was saved over: {kind, id, name}."""
            gone_id = request.match_info["gone_id"]
            kind = whose(gone_id)
            thing = await (manager.scenes.restore(gone_id) if kind == "scene" else lights.restore_look(gone_id))
            return {"kind": kind, "id": thing["id"], "name": thing["name"]}

        @routes.post("/api/removed/{gone_id}/state")
        @light_errors
        async def removed_state(request: web.Request):
            """{state: "archived" or "deleted"}: from the recycle bin to the Archive, or the other way."""
            state = (await fields(request)).get("state")
            if state not in ("archived", "deleted"):
                raise LightError("That wasn't understood")
            await lights.gone.archive(request.match_info["gone_id"], state == "archived")

        @routes.delete("/api/removed/{gone_id}")
        @light_errors
        async def removed_forget(request: web.Request):
            """For good."""
            gone_id = request.match_info["gone_id"]
            await (manager.scenes if whose(gone_id) == "scene" else lights.gone).forget(gone_id)

    # ----- kit that plug-ins control (kit/) -----------------------------------------
    kit = manager.kit
    if kit:
        @routes.get("/api/kit")
        async def kit_state(_request):
            return web.json_response(kit.to_dict())

        @routes.post("/api/kit/find")
        @light_errors
        async def kit_find(request: web.Request):
            """{plugin}: the Bluetooth devices nearby that this plug-in may have: {found: [{address, name, signal}]}."""
            return {"found": await kit.find((await fields(request)).get("plugin"))}

        @routes.patch("/api/kit")
        @light_errors
        async def kit_settings(request: web.Request):
            """{live: "ask" | "cut" | "never" | "move"}: what happens when a person moves a camera that is live."""
            await kit.when_live((await fields(request)).get("live"))

        @routes.post("/api/kit/live")
        @light_errors
        async def kit_live(request: web.Request):
            """{camera, to}: the answer to a 409 that has ``live``. to: the camera that goes live instead, or null to move this one live."""
            data = await fields(request)
            kit.moves.answer(data.get("camera"), data.get("to"))

        @routes.post("/api/kit/stop")
        @light_errors
        async def kit_stop_all(_request):
            """Stops everything that moves."""
            await kit.halt()

        @routes.post("/api/kit")
        @light_errors
        async def kit_add(request: web.Request):
            """{plugin, name, options: {address, ...}}. A plug-in for a light adds it to the lights."""
            data = await fields(request)
            what = kit.plugin(data.get("plugin")), data.get("name"), data.get("options")
            if what[0].device == "light":
                return {"id": (await lights.add_kit(what[0].id, *what[1:]))["id"]}
            return {"id": (await kit.add(what[0].id, *what[1:])).entry["id"]}

        @routes.post("/api/kit/{device_id}/set")
        @light_errors
        async def kit_set(request: web.Request):
            """{key, value}: one of its controls. Answers once the plug-in has done it. One that is held needs saying again twice a second."""
            data = await fields(request)
            await kit.set(request.match_info["device_id"], data.get("key"), data.get("value"))

        @routes.post("/api/kit/{device_id}/stop")
        @light_errors
        async def kit_stop(request: web.Request):
            await kit.halt(request.match_info["device_id"])

        @routes.post("/api/kit/{device_id}/go")
        @light_errors
        async def kit_go(request: web.Request):
            """{to: {axis: where}}: there, at the speed that is set."""
            await kit.moves.go(request.match_info["device_id"], (await fields(request)).get("to"))

        @routes.post("/api/kit/{device_id}/jog")
        @light_errors
        async def kit_jog(request: web.Request):
            """{axis, way: -1 | 1, on}: while a button is held. True needs saying again twice a second."""
            data = await fields(request)
            await kit.moves.jog(request.match_info["device_id"], data.get("axis"), data.get("way"), data.get("on"))

        @routes.post("/api/kit/{device_id}/drive")
        @light_errors
        async def kit_drive(request: web.Request):
            """{ways: {axis: -1 to 1}}: a joystick. Needs saying again several times a second, and all 0 when it is let go of."""
            await kit.moves.drive(request.match_info["device_id"], (await fields(request)).get("ways"))

        @routes.post("/api/kit/{device_id}/spot")
        @light_errors
        async def kit_spot(request: web.Request):
            """{spot: 0 to 3, keep?: true}: goes to that place, or keeps where it is now there."""
            data = await fields(request)
            await kit.moves.spot(request.match_info["device_id"], data.get("spot"), data.get("keep"))

        # Moves made of keyframes, for any of them together (kit/moves.py)
        @routes.post("/api/moves")
        @light_errors
        async def move_add(request: web.Request):
            """{name, devices: [id]}"""
            data = await fields(request)
            return {"id": (await kit.moves.add(data.get("name"), data.get("devices")))["id"]}

        @routes.patch("/api/moves/{move_id}")
        @light_errors
        async def move_change(request: web.Request):
            """{name?, back?: true, runs?: 1 to 99 or 0 until it is stopped, pace?: %, seconds?: [one for each keyframe]}"""
            await kit.moves.change(request.match_info["move_id"], await fields(request))

        @routes.delete("/api/moves/{move_id}")
        @light_errors
        async def move_remove(request: web.Request):
            await kit.moves.remove(request.match_info["move_id"])

        @routes.post("/api/moves/{move_id}/play")
        @light_errors
        async def move_play(request: web.Request):
            await kit.moves.play(request.match_info["move_id"])

        @routes.post("/api/moves/{move_id}/stop")
        @light_errors
        async def move_stop(request: web.Request):
            await kit.moves.end(request.match_info["move_id"])

        @routes.post("/api/moves/{move_id}/go")
        @light_errors
        async def move_go(request: web.Request):
            """{frame: 0}: to that keyframe, at the speeds that are set."""
            await kit.moves.go_to(request.match_info["move_id"], (await fields(request)).get("frame"))

        @routes.post("/api/moves/{move_id}/frame")
        @light_errors
        async def move_frame(request: web.Request):
            """{time?}: a new keyframe where everything is now, at the end or so many seconds from the start. {frame, here?, seconds?, hold?, remove?}: changes one."""
            data = await fields(request)
            await kit.moves.frame(request.match_info["move_id"], data.get("frame"), data)

        @routes.get("/api/moves/{move_id}/pictures/{pic}.jpg")
        async def move_picture(request: web.Request):
            """What the camera saw at that position, small. It never changes: another one gets another id."""
            try:
                path = kit.moves.picture(request.match_info["move_id"], request.match_info["pic"])
            except KitError:
                path = None
            if path is None or not path.is_file():
                raise web.HTTPNotFound(text="No picture")
            return web.FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

        @routes.patch("/api/kit/{device_id}")
        @light_errors
        async def kit_change(request: web.Request):
            """{name?, options?, beside?, camera?, speed?}. beside: whether its main controls show under the cameras. camera: the one on it."""
            data = await fields(request)
            await kit.change(request.match_info["device_id"], data.get("name"), data.get("options"), data.get("beside"),
                             data.get("camera"), data.get("speed"))

        @routes.delete("/api/kit/{device_id}")
        @light_errors
        async def kit_remove(request: web.Request):
            if kit.get(request.match_info["device_id"]).entry["device"] == "light":
                raise KitError("Remove a light under Lights")
            await kit.remove(request.match_info["device_id"])

    # ----- scenes (scenes.py) -----------------------------------------------------
    scenes = manager.scenes
    if scenes:
        @routes.get("/api/scenes")
        async def scenes_state(_request):
            return web.json_response(scenes.to_dict())

        @routes.post("/api/scenes")
        @light_errors
        async def scene_keep(request: web.Request):
            """{name, project?, lights, kit, live, seconds?, id?, replace?}: how everything is now. id: over that scene. {id, undo: for /api/removed, or ""}"""
            kept = await scenes.keep(await fields(request))
            return {"id": kept["id"], "undo": scenes.undo}

        @routes.post("/api/scenes/stop")
        @light_errors
        async def scene_stop(_request):
            await scenes.stop()

        @routes.put("/api/scenes/order")
        @light_errors
        async def scene_order(request: web.Request):
            """From Studio: {project, name, parts: [{id, name, scene, scene_name}], part}, or {} for none."""
            await scenes.set_order(await fields(request))

        @routes.post("/api/scenes/part")
        @light_errors
        async def scene_part(request: web.Request):
            """{part, tell?}: this part is filmed now, so to its scene. tell false: Studio asks, and knows. {told: whether Studio heard,
            asks: the camera that is live and has to move, so nothing did}"""
            data = await fields(request)
            return await scenes.part(data.get("part"), data.get("tell") is not False)

        @routes.post("/api/scenes/{scene_id}/go")
        @light_errors
        async def scene_go(request: web.Request):
            """Sets off. {type: "scenes"} on /ws says how it goes. 409 with live: ask, answer with /api/kit/live, and try again."""
            await scenes.go(request.match_info["scene_id"])

        @routes.post("/api/scenes/{scene_id}/line_up")
        @light_errors
        async def scene_line_up(request: web.Request):
            """{device, others?}: where it is now is right. others: shift it by as much in the other scenes. {changed: how many scenes}"""
            data = await fields(request)
            return {"changed": await scenes.line_up(request.match_info["scene_id"], data.get("device"), data.get("others"))}

        @routes.post("/api/scenes/{scene_id}/room")
        @light_errors
        async def scene_room(request: web.Request):
            """A JPEG: a photo of the room."""
            await scenes.photo(request.match_info["scene_id"], await request.read())

        @routes.get("/api/scenes/{scene_id}/pictures/{what}.jpg")
        async def scene_picture(request: web.Request):
            """What a camera saw when it was saved, or "room"."""
            try:
                path = scenes.picture(request.match_info["scene_id"], request.match_info["what"])
            except LightError:
                path = None
            if path is None or not path.is_file():
                raise web.HTTPNotFound(text="No picture")
            return web.FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

        @routes.patch("/api/scenes/{scene_id}")
        @light_errors
        async def scene_change(request: web.Request):
            """{name?, project?, seconds?}"""
            await scenes.change(request.match_info["scene_id"], await fields(request))

        @routes.delete("/api/scenes/{scene_id}")
        @light_errors
        async def scene_remove(request: web.Request):
            """{undo}: for /api/removed. With ?archive=1 it goes in the Archive, not the recycle bin."""
            undo = await scenes.remove(request.match_info["scene_id"])
            if request.query.get("archive") == "1":
                await lights.gone.archive(undo)
            return {"undo": undo}

    @routes.post("/api/layout")
    async def layout(request: web.Request):
        data = await body(request)
        try:
            manager.set_layout(str(data.get("layout", "auto")))
        except CameraError as exc:
            return json_error(str(exc))
        return web.json_response({"ok": True})

    # ----- camera list ------------------------------------------------------------
    @routes.post("/api/cameras")
    async def add_camera(request: web.Request):
        data = await body(request)
        try:
            cam = await manager.add(data)
        except CameraError as exc:
            return json_error(str(exc))
        return web.json_response({"ok": True, "camera": cam.to_dict()})

    @routes.patch("/api/cameras/{cam_id}")
    async def update_camera(request: web.Request):
        cam = cam_or_404(request)
        data = await body(request)
        try:
            if "index" in data:
                await manager.move(cam.id, int(data["index"]))
            await manager.update(cam.id, data.get("name"), data.get("options"))
        except CameraError as exc:
            return json_error(exc)
        return web.json_response({"ok": True, "camera": cam.to_dict()})

    @routes.delete("/api/cameras/{cam_id}")
    async def delete_camera(request: web.Request):
        cam = cam_or_404(request)
        try:
            await manager.remove(cam.id)
        except CameraError as exc:
            return json_error(exc)
        return web.json_response({"ok": True})

    @routes.get("/api/discover")
    async def discover(request: web.Request):
        try:
            driver = request.query.get("driver", "")
            if driver.startswith(KIT) and manager.kit:
                found = await manager.kit.find(driver.removeprefix(KIT))
            elif driver == "dji_osmo":
                found = await dji_discover()
            elif driver == "webcam":
                found = await asyncio.to_thread(webcam.find)
            else:
                found = await sony_discover(timeout=3)
        except (CameraError, KitError) as exc:
            return json_error(str(exc))
        except Exception as exc:  # noqa: BLE001 - Bluetooth off, no adapter...
            return json_error(f"Search failed: {exc}")
        return web.json_response({"ok": True, "found": found})

    @routes.get("/api/wifi")
    async def wifi(request):
        look = request.query.get("look") == "1"
        if look and any(c.state.recording or c.state.recording_unsure for c in manager.cameras):
            return json_error("The cameras are recording. Look for networks when they have stopped", status=409)
        return web.json_response({"ok": True, **await asyncio.to_thread(wifi_networks, look), "remembered": list(manager.known_wifi())})      # names, never passwords

    # ----- cameras of other devices, and the ones here on other devices (lending.py) -----
    if manager.lending and not practises:
        lending = manager.lending

        @routes.get("/api/borrow")
        async def borrow_from(_request):
            """The machines whose cameras may be used here, as Studio on this one knows them: {name, machines: [{id, name, kind, form}]}."""
            try:
                async with aiohttp.ClientSession(headers={"X-Studio-Borrow": "1"}) as session:
                    root, _ = await borrowed.way("", "")
                    status, said, _headers = await borrowed.ask(session, "GET", root.removesuffix("/"), "this machine", wait=8)
            except CameraError as exc:
                return web.json_response({"ok": True, "machines": [], "why": str(exc)})
            return web.json_response({"ok": status == 200, **said})

        @routes.get("/api/borrow/{machine}")
        async def borrow_which(request: web.Request):
            """The cameras of one of them: {cameras: [{id, name, what, note, free, films, added}], power}. ``?name=`` what it is called."""
            machine, name = request.match_info["machine"], request.query.get("name", "")
            try:
                root, headers = await borrowed.way(machine, name)
                async with aiohttp.ClientSession(headers=headers) as session:
                    status, said, heads = await borrowed.ask(session, "GET", f"{root}/cameras", name)
            except CameraError as exc:
                return json_error(exc)
            if status != 200:
                return json_error(said.get("error") or f"{name} didn't say which cameras it has")
            mine = {c.options.get("camera"): c.name for c in manager.cameras if c.driver == "borrowed" and c.options.get("machine_name") == name}
            power = heads.get("X-Studio-Power", "")
            return web.json_response({"ok": True, "power": int(power) if power.isdigit() else None,
                                      "cameras": [{**c, "added": mine.get(c.get("id"), "")} for c in said.get("cameras") or []]})

        @routes.get("/api/lending")
        async def lending_now(_request):
            return web.json_response({"ok": True, "now": round(time.time() * 1000), **lending.to_dict()}, headers={"Cache-Control": "no-store"})

        @routes.post("/api/lending")
        async def lending_answer(request: web.Request):
            """{do: allow | decline | forget, id}: a machine that asks to use the cameras here, or one that may already."""
            data = await body(request)
            do, who = data.get("do"), str(data.get("id") or "")
            try:
                if do in ("allow", "decline"):
                    lending.answer(who, do == "allow")
                elif do == "forget":
                    lending.forget(who)
                else:
                    return json_error("Send do: allow, decline or forget")
            except CameraError as exc:
                return json_error(exc)
            return web.json_response({"ok": True, **lending.to_dict()})

        def lent(handler):
            """What another machine asks. It comes from Studio on this computer, which knows who that is."""
            async def answered(request: web.Request):
                who, name = asker(request.headers)
                if not on_this_computer(request) or not who:
                    raise web.HTTPForbidden(text="Only through Studio")
                try:
                    return await handler(request, who, name)
                except NotAllowed as exc:
                    return web.json_response({"ok": False, "state": exc.state, "error": str(exc)}, status=403)
                except CameraError as exc:
                    return json_error(exc)
            return answered

        @routes.get("/lend/cameras")
        @lent
        async def lend_cameras(_request, who: str, _name: str):
            return web.json_response({"ok": True, "state": lending.state_of(who), "cameras": await lending.cameras(who)})

        @routes.post("/lend/take")
        @lent
        async def lend_take(request: web.Request, who: str, name: str):
            """{camera, ask?, first?}: have it ready. 403 with a ``state`` until somebody here pressed Allow."""
            data = await body(request)
            lending.heard(who, name, data.get("ask") is True)
            return web.json_response({"ok": True, **await lending.take(who, str(data.get("camera") or ""), data.get("first") is True)})

        @routes.get("/lend/cam/{cam_id}/api/state")
        @lent
        async def lend_state(request: web.Request, who: str, _name: str):
            cam = lending.lent(who, request.match_info["cam_id"])
            return web.json_response({"type": "snapshot", "version": __version__, "cameras": [lent_camera(cam)]})

        def lent_camera(cam) -> dict:
            """Without what it was set up with here: addresses, and the network it joins."""
            return {k: v for k, v in cam.to_dict().items() if k in ("id", "name", "driver_label", "state")}

        @routes.get("/lend/cam/{cam_id}/ws")
        @lent
        async def lend_ws(request: web.Request, who: str, _name: str):
            """What this camera says, and nothing else that goes on here. While it is open, the camera counts as used."""
            cam = lending.lent(who, request.match_info["cam_id"])
            ws = web.WebSocketResponse(heartbeat=10)
            await ws.prepare(request)
            queue: asyncio.Queue = asyncio.Queue(maxsize=200)

            def listener(msg):
                if msg.get("type") == "camera" and msg["camera"]["id"] == cam.id:
                    msg = {"type": "camera", "camera": lent_camera(cam)}
                elif msg.get("type") != "focus_boxes" or msg.get("camera_id") != cam.id:
                    return
                try:
                    queue.put_nowait(msg)
                except asyncio.QueueFull:
                    pass

            async def pump():
                while True:
                    await ws.send_json(await queue.get())

            manager.add_listener(listener)
            line = request.transport
            lending.begin(who, cam.id, line)
            pump_task = asyncio.create_task(pump())
            try:
                await ws.send_json({"type": "snapshot", "version": __version__, "cameras": [lent_camera(cam)]})
                async for msg in ws:
                    if msg.type == WSMsgType.ERROR:
                        break
            finally:
                pump_task.cancel()
                manager.remove_listener(listener)
                lending.end(who, cam.id, line)
            return ws

        @routes.get("/lend/cam/{cam_id}/stream/{same}")
        @lent
        async def lend_stream(request: web.Request, who: str, _name: str):
            lending.lent(who, request.match_info["cam_id"])
            line = request.transport
            lending.lines.setdefault(who, set()).add(line)
            try:
                return await stream(request)
            finally:
                lending.lines[who].discard(line)

        @routes.post("/lend/cam/{cam_id}/api/cameras/{same}/{what}")
        @lent
        async def lend_command(request: web.Request, who: str, _name: str):
            cam, data, what = lending.lent(who, request.match_info["cam_id"]), await body(request), request.match_info["what"]
            note = None
            if what == "record" and isinstance(data.get("on"), bool):
                await manager.record_lent(cam, data["on"])
            elif what == "setting" and "key" in data and "value" in data:
                note = await cam.change_setting(str(data["key"]), str(data["value"]))
            elif what == "stopped":
                await manager.settle(cam)
            else:
                return json_error("That wasn't a command")
            return web.json_response({"ok": True, "camera": lent_camera(cam), **({"note": note} if isinstance(note, str) and note else {})})

        @routes.get("/lend/cam/{cam_id}/clips")
        @lent
        async def lend_clips(request: web.Request, who: str, _name: str):
            """What it filmed while it was lent: {now, clips: [{name, size, written}]}, times in ms by the clock here."""
            found = await asyncio.to_thread(lending.clips, who, request.match_info["cam_id"])
            infos = [(p.name, p.stat()) for p in found]
            return web.json_response({"ok": True, "now": round(time.time() * 1000),
                                      "clips": [{"name": n, "size": s.st_size, "written": round(s.st_mtime * 1000)} for n, s in infos]})

        @routes.get("/lend/cam/{cam_id}/clip/{name}")
        @lent
        async def lend_clip(request: web.Request, who: str, _name: str):
            return web.FileResponse(await asyncio.to_thread(lending.clip, who, request.match_info["cam_id"], request.match_info["name"]))

        @routes.get("/lend/cam/{cam_id}/sum/{name}")
        @lent
        async def lend_sum(request: web.Request, who: str, _name: str):
            path = await asyncio.to_thread(lending.clip, who, request.match_info["cam_id"], request.match_info["name"])
            return web.json_response({"ok": True, "sha256": await asyncio.to_thread(lending.sum_of, path)})

    # ----- show me how (practice.py) -----------------------------------------------
    @routes.get("/api/show_me")
    async def show_me(_request):
        return web.json_response({"offer": not practises and practice.offer(
            manager.config, len(manager.cameras), manager.config_path is not None and box is None)})

    # ----- one set-up on more than one computer (carry.py) ----------------------------
    if manager.carry:
        carry = manager.carry

        def studio_only(request: web.Request) -> None:
            """The passwords of cameras and the keys of the lights are in it."""
            if not on_this_computer(request):
                raise web.HTTPForbidden(text="Only from this computer")

        def carried(handler):
            async def answered(request: web.Request):
                try:
                    return await handler(request)
                except CarryError as exc:
                    return json_error(exc, 409)
            return answered

        @routes.post("/api/setup/here")
        @carried
        async def setup_here(request: web.Request):
            data = await body(request)
            return web.json_response(await carry.here(isinstance(data, dict) and data.get("force") is True))

        @routes.post("/api/setup/settle")
        @carried
        async def setup_settle(request: web.Request):
            """Studio changed who uses them. {settled: false}: something records, so it is done after that."""
            studio_only(request)
            return web.json_response({"settled": await carry.settle(), "busy": bool(manager.busy())})

        @routes.post("/api/setup/give")
        @carried
        async def setup_give(request: web.Request):
            studio_only(request)
            return web.json_response(await carry.give(), headers={"Cache-Control": "no-store"})

        @routes.post("/api/setup/take")
        @carried
        async def setup_take(request: web.Request):
            studio_only(request)
            data = await body(request)
            return web.json_response(await carry.take(data.get("setup"), data.get("mine_first") is True))

        @routes.post("/api/setup/remember")
        @carried
        async def setup_remember(request: web.Request):
            studio_only(request)
            await carry.remember()
            return web.json_response({"ok": True})

        @routes.post("/api/setup/back")
        @carried
        async def setup_back(request: web.Request):
            studio_only(request)
            await carry.put_back()
            return web.json_response({"ok": True})

        @routes.post("/api/setup/accounts/give")
        @carried
        async def setup_accounts(request: web.Request):
            """With keys, for Studio on this computer, after a person said yes there."""
            studio_only(request)
            return web.json_response(carry.accounts(), headers={"Cache-Control": "no-store"})

        @routes.post("/api/setup/accounts/take")
        @carried
        async def setup_accounts_take(request: web.Request):
            studio_only(request)
            data = await body(request)
            await carry.take_accounts(data if isinstance(data, dict) else {})
            return web.json_response({"ok": True})

        @routes.get("/api/setup/files")
        async def setup_files(request: web.Request):
            studio_only(request)
            return web.json_response({"files": await asyncio.to_thread(carry.files)})

        @routes.get("/api/setup/file")
        @carried
        async def setup_file(request: web.Request):
            studio_only(request)
            path = carry.file(request.query.get("name", ""))
            if not path.is_file():
                raise web.HTTPNotFound(text="That one is gone")
            return web.Response(body=await asyncio.to_thread(path.read_bytes), content_type="application/octet-stream")

        @routes.post("/api/setup/file")
        @carried
        async def setup_keep_file(request: web.Request):
            studio_only(request)
            data = await body(request)
            try:
                await asyncio.to_thread(carry.keep_file, str(data.get("name")), base64.b64decode(str(data.get("data")), validate=True))
            except ValueError as exc:
                raise CarryError("That file can't be read") from exc
            return web.json_response({"ok": True})

    @routes.post("/api/show_me")
    async def show_me_seen(_request):
        manager.config["show_me_seen"] = True
        manager.save()
        return web.json_response({"ok": True})

    if practises:
        app.add_routes(practice.routes(manager))
    elif box is None:
        @routes.get(practice.PREFIX)
        async def practice_page(request: web.Request):
            raise web.HTTPFound(str(URL(practice.PREFIX + "/").with_query(request.query)))

    app.add_routes(routes)
    app.router.add_static("/static/", WEB_DIR, show_index=False)

    async def on_startup(_app):
        # Each connected DJI camera holds a thread for as long as it is there, and the usual number (8 on a Pi) is soon taken.
        # They are only started when needed
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="multicam"))
        manager.start()
        lights.batteries.watch()
        if lights.home and not (manager.carry and manager.carry.elsewhere):
            lights.home.watch()
        if not (manager.carry and manager.carry.elsewhere):
            lights.watch()
        if manager.updater:
            manager.updater.start()
        if lan:
            app["lan_watch"].append(asyncio.create_task(lan.watch()))

    async def on_cleanup(_app):
        for task in app["lan_watch"]:
            task.cancel()
        if manager.updater:
            await manager.updater.stop()
        await manager.stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    if not practises and box is None:
        room = make_app(practice.PracticeManager(), practises=True)
        room["filming"] = lambda: "recording" in manager.busy()
        app.add_subapp(practice.PREFIX, room)
    return app
