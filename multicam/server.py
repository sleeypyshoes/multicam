"""Local web server: serves the touchscreen UI, live view streams and a small JSON API.

The touchscreen UI is a web page shown full screen by Chromium in kiosk mode
on the Pi. Because it's a normal web page talking to a normal API, adding
phone/browser viewers later is mostly a matter of listening on the network
and adding access control (see docs/architecture.md).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import signal
import sys
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from . import API_VERSION, __version__, guides, selfupdate
from .cameras.base import CameraHeld
from .cameras import DRIVER_FIELDS, DRIVERS, SETTING_LABELS, CameraError
from .cameras.dji_osmo import discover as dji_discover
from .cameras.preview import LightFeed
from .lan import COOKIE, COOKIE_AGE, is_loopback
from .qr import qr_svg
from .cameras.sony_remote_api import discover as sony_discover
from .wifi_list import networks as wifi_networks
from .copy_settings import COPY_KEYS, copy_settings
from .manager import ROTATIONS, CameraManager
from .takes import to_csv

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"


def own_release_zip() -> bytes:
    """This app's own version as a release zip, for updating a relay box. The installed Windows app
    has no .py files to pack, so its build carries the release zip (packaging/multicam.spec)."""
    if getattr(sys, "frozen", False):
        return (Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "release" / "multicam-viewer.zip").read_bytes()
    return selfupdate.build_zip(Path(__file__).resolve().parent.parent)
BOUNDARY = "multicamframe"
MAX_UPLOAD = 24 * 1024 * 1024  # a 65-point .cube LUT is about 8 MB
LUT_NAME = re.compile(r"[\w][\w .()+-]{0,80}")


# Options every camera has, shown at the end of its form.
COMMON_FIELDS = [
    {"key": "record_offset_ms", "label": "Record start offset in ms (optional: more if this camera starts late)",
     "placeholder": "0"},
]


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


def make_app(manager: CameraManager, box: dict | None = None, lan=None) -> web.Application:
    """``box``: set on a relay box ({"app_dir": ...}), which may then be updated by a monitor.
    ``lan``: a multicam.lan.LanAccess (phones on the Wi-Fi, with a PIN) on the monitor app."""
    app = web.Application(client_max_size=MAX_UPLOAD, middlewares=[lan.middleware()] if lan else [])
    app["manager"] = manager
    app["lan"] = lan
    light_feeds: dict[str, LightFeed] = {}
    app["desktop"] = {}             # the desktop window's hooks (see window.py)
    app["quit"] = asyncio.Event()   # set to close the desktop window and quit (see window.py)
    routes = web.RouteTableDef()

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
        return web.Response(body=frame, content_type="image/jpeg", headers={"Cache-Control": "no-cache"})

    # ----- the desktop app ------------------------------------------------------
    @routes.get("/api/ping")
    async def ping(_request):
        """Lets the window (and a second start of the app) know this server is up and ours."""
        return web.json_response({"app": "multicam-viewer", "version": __version__, "api": API_VERSION,
                                  "pid": os.getpid()})

    @routes.post("/api/window/show")
    async def window_show(request: web.Request):
        """A second start of the app on this PC: bring this one's window up instead."""
        if not is_loopback(request.remote):
            raise web.HTTPForbidden(text="Only from this computer")
        show = request.app.get("desktop", {}).get("show")
        return web.json_response({"shown": bool(show and await show())})

    # ----- state ---------------------------------------------------------------
    @routes.get("/api/state")
    async def state(_request):
        return web.json_response(manager.snapshot())

    @routes.get("/api/drivers")
    async def drivers(_request):
        return web.json_response({
            "drivers": [{"id": k, "label": v.driver_label, "fields": DRIVER_FIELDS.get(k, []) + COMMON_FIELDS}
                        for k, v in DRIVERS.items()],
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
            await manager.record_one(cam, bool(data.get("on", not cam.state.recording)))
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
        """{on?, countdown?, countdown_seconds?}: live switching on or off, the countdown on or off,
        and its length in seconds."""
        data = await body(request)
        try:
            s = manager.switcher.configure(
                on=None if "on" not in data else bool(data["on"]),
                countdown=None if "countdown" not in data else bool(data["countdown"]),
                countdown_seconds=None if data.get("countdown_seconds") is None else float(data["countdown_seconds"]))
        except (TypeError, ValueError) as exc:
            return json_error(str(exc) if "countdown" in str(exc) else "countdown_seconds must be a number")
        return web.json_response({"ok": True, "switcher": s})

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
        return web.json_response({"luts": [n for n in names if LUT_NAME.fullmatch(n)]})

    @routes.get("/api/luts/{name}")
    async def get_lut(request: web.Request):
        path = lut_path(request.match_info["name"])
        if not path.is_file():
            raise web.HTTPNotFound(text="No such LUT")
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    @routes.put("/api/luts/{name}")
    async def put_lut(request: web.Request):
        path = lut_path(request.match_info["name"])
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
    def own_screen(request: web.Request):
        """Phone access settings (and the PIN) are only for this computer's own screen."""
        if not lan:
            raise web.HTTPNotFound(text="Phone access isn't available here")
        if not is_loopback(request.remote):
            raise web.HTTPForbidden(text="Change this on the computer itself")

    @routes.get("/login")
    async def login_page(_request):
        return web.FileResponse(WEB_DIR / "login.html", headers={"Cache-Control": "no-cache"})

    @routes.post("/api/login")
    async def login(request: web.Request):
        if not lan:
            raise web.HTTPNotFound()
        data = await body(request)
        why = lan.try_pin(request.remote or "?", str(data.get("pin", "")))
        if why:
            log.info("phones: wrong PIN from %s", request.remote)
            return json_error(why, 403)
        log.info("phones: %s signed in", request.remote)
        resp = web.json_response({"ok": True})
        resp.set_cookie(COOKIE, lan.token(), max_age=COOKIE_AGE, httponly=True, samesite="Lax")
        return resp

    @routes.get("/api/lan")
    async def lan_state(request: web.Request):
        own_screen(request)
        firewall = await asyncio.to_thread(lan.firewall_status) if lan.enabled else None
        return web.json_response({"ok": True, **lan.state(), "firewall": firewall})

    @routes.post("/api/lan")
    async def lan_change(request: web.Request):
        own_screen(request)
        data = await body(request)
        if data.get("new_pin"):
            lan.new_pin()
        if "enabled" in data:
            await lan.set_enabled(bool(data["enabled"]))
        firewall = await asyncio.to_thread(lan.firewall_status) if lan.enabled else None
        return web.json_response({"ok": True, **lan.state(), "firewall": firewall})

    @routes.get("/api/lan/qr.svg")
    async def lan_qr(request: web.Request):
        own_screen(request)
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

    @routes.post("/api/box/update")
    async def box_update(request: web.Request):
        """Relay box only: install a release zip sent by a monitor on the same network, then restart."""
        if not box:
            raise web.HTTPNotFound(text="Not a relay box")
        if not on_local_network(request.remote):
            return json_error("Updates are only accepted from the local network", 403)
        data = await request.read()
        try:
            version = await asyncio.to_thread(
                selfupdate.install_box_update, data, request.headers.get("X-Sha256", ""),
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
            if request.query.get("driver") == "dji_osmo":
                found = await dji_discover()
            else:
                found = await sony_discover(timeout=3)
        except CameraError as exc:
            return json_error(str(exc))
        except Exception as exc:  # noqa: BLE001 - Bluetooth off, no adapter...
            return json_error(f"Search failed: {exc}")
        return web.json_response({"ok": True, "found": found})

    @routes.get("/api/wifi")
    async def wifi(_request):
        return web.json_response({"ok": True, **await asyncio.to_thread(wifi_networks)})

    app.add_routes(routes)
    app.router.add_static("/static/", WEB_DIR, show_index=False)

    async def on_startup(_app):
        manager.start()
        if manager.updater:
            manager.updater.start()

    async def on_cleanup(_app):
        if manager.updater:
            await manager.updater.stop()
        await manager.stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app
