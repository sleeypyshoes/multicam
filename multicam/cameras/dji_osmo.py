"""DJI Osmo driver (Osmo Nano, Osmo Action series). Experimental and unofficial.

DJI publishes no way to get a live picture from these cameras, so this uses
the connection worked out by the Osmo Client project (MIT), whose library is
bundled in ``multicam/vendor/camlink``. A DJI firmware update could break it.

How it connects:
  * Bluetooth finds and pairs with the camera. The first time, the camera
    shows a prompt that must be approved on its screen.
  * The picture and the controls then go over Wi-Fi, in one of two ways:
      - shared network (``network`` + ``password`` options): the camera is
        asked to join the same Wi-Fi network as this computer. Several
        cameras can be used at once and the computer keeps its internet.
        The network must allow WPA2 (the Nano refuses WPA3-only networks).
      - the camera's own Wi-Fi (no ``network`` option): this computer's
        Wi-Fi moves to the camera's hotspot, so one camera per adapter, and
        the Wi-Fi goes back to its usual network when the camera is removed
        or the app closes.
  * The live view arrives as H.264/H.265 video and is turned into JPEG
    frames here, like every other driver's.

Needs two extra Python packages: ``bleak`` (Bluetooth) and ``av`` (video).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import threading
import time
from types import SimpleNamespace
from typing import Any

from .base import KELVIN_KEY, Camera, CameraError, extra_setting, kelvin_note, snap_kelvin
from . import hwdecode
from .preview import GROUP as PREVIEW_GROUP
from .preview import JPEG, jpeg_size
from .runtime import same_storage, storage_info

log = logging.getLogger(__name__)

STALL = 3.0            # seconds without video before the session is restarted
JOINED_SEARCH = 90.0   # after joining a network the camera can take a while to show up on it
# Quick picks in the white balance list. The camera itself takes any value in its range in 100 K steps
# (02/2C carries kelvin / 100), which the Kelvin setting offers.
WB_KELVIN = [2500, 2800, 3200, 3600, 4000, 4400, 4800, 5200, 5600, 6000, 6500, 7000, 7500, 8000, 9000, 10000]
WB_RANGE = (2000, 10000)   # until the camera publishes its own (camcap_wb)
WB_STEP = 100
WB_CONFIRM = 2.0           # seconds to wait for the camera to report a white balance change
NANO = 0x0019
# What the camera tells us about itself: the values in use, and what the current mode offers
TOPICS = ("cam_expo_param", "cam_image_effect", "camcap_base", "camcap_video_format", "camcap_iso",
          "camcap_shutter", "camcap_color_mode", "camcap_fov", "camcap_eis", "camcap_wb")
NANO_TABLES = {"camcap_fov": [2, 1, 5], "camcap_eis": [0, 1]}   # until the camera sends its own
PICTURE_KEY = "picture_path"   # the extra info row saying which path makes the pictures
LOSSES_KEY = "picture_losses"
DJI_JPEG_QUALITY = 80   # the JPEG quality of the "Camera's own" choice: what this app always used

EV_KEY = "exposure_comp"
EV_CONFIRM = 3.0         # seconds the camera gets to report a new exposure compensation
FORMAT_KEYS = ("mode", "resolution", "frame_rate", "field_of_view", "stabilisation", "colour")
MISSING_PARTS = ("DJI cameras need two extra parts (bleak and av), which the Windows installer "
                 "includes. Reinstall the app, or for a copy run with Python: pip install bleak av")


def load_library() -> SimpleNamespace:
    """The bundled camlink modules. Imported on first use, so the rest of the app runs without them."""
    try:
        from ..vendor.camlink import ble, camera, datalink, lan, models, wifi
        from ..vendor.camlink.protocol import CAMERA_HOST
        from ..vendor.camlink.util import fine_timer
        from ..vendor.camlink.video import VideoDecoder
        from ..vendor.camlink.watchdog import FeedWatchdog, start_wait
    except ImportError as exc:
        raise CameraError(MISSING_PARTS) from exc
    return SimpleNamespace(ble=ble, camera=camera, datalink=datalink, lan=lan, models=models, wifi=wifi,
                           CAMERA_HOST=CAMERA_HOST, fine_timer=fine_timer, VideoDecoder=VideoDecoder,
                           FeedWatchdog=FeedWatchdog, start_wait=start_wait)


async def discover(seconds: float = 6.0) -> list[dict[str, Any]]:
    """DJI Osmo cameras heard over Bluetooth: [{"name", "address", "model", "note"}]."""
    lib = load_library()
    found = await lib.ble.scan(seconds)
    return [{"name": c["name"] or c["model"], "address": c["address"], "model": c["model"],
             "note": c["unsupported"] or ("asleep" if c["power"] == "asleep" else "")}
            for c in sorted(found.values(), key=lambda c: -c["rssi"])]


def card_from_status(status: dict[str, Any]) -> dict[str, Any]:
    """The microSD card from the 02/80 status push: the camera's own seconds of video left, and free MB.

    In photo mode the seconds can read 0 with space free; then the minutes are worked out from the space.
    """
    total, free, secs = status.get("total_mb") or 0, status.get("free_mb") or 0, status.get("time_left") or 0
    if total <= 0:
        return storage_info(status="No card")
    return storage_info(seconds=secs if secs > 0 or free < 50 else None, free_bytes=free * 1_000_000,
                        total_bytes=total * 1_000_000, shots=status.get("shots_left"))


def battery_charging(battery: dict[str, Any]) -> bool | None:
    """0D/02 battery push: the current is negative on battery, positive while charging."""
    current = battery.get("current")
    if current is None:
        return None
    return current > 50


class Losses:
    """Pictures of the live view that lost packets over the last minute, and where: thrown away on this
    computer (too busy to read or decode them) or, the rest, lost over the Wi-Fi."""

    WINDOW, EVERY = 60.0, 5.0       # seconds counted, and between counts (and changes on the screen)

    def __init__(self) -> None:
        self._counts: list[tuple[float, int, int, int]] = []     # time, pictures, packets, decoder
        self._totals: tuple[int, int, int] | None = None
        self._logged = 0.0

    def new_session(self) -> None:
        self._totals = None         # its counters start from 0 (the decoder's don't)

    def add(self, now: float, pictures: int, socket_drops, decoder: int) -> None:
        if self._counts and now - self._counts[-1][0] < self.EVERY:
            return
        totals = pictures, socket_drops() or 0, decoder
        before = self._totals or (0, 0, decoder)
        self._totals = totals
        self._counts = [c for c in self._counts if now - c[0] < self.WINDOW]
        self._counts.append((now, *(max(0, a - b) for a, b in zip(totals, before))))

    def text(self, now: float) -> str | None:
        """None until there has been one, so the row only shows on cameras it is about."""
        pictures, packets, decoder = (sum(c[i] for c in self._counts) for i in (1, 2, 3))
        if not pictures and not decoder:
            return "None in the last minute" if self._logged else None
        busy = f", {packets} packets while this computer was busy" if packets else ""
        late = f", {decoder} not decoded in time" if decoder else ""
        return f"{pictures} picture{'' if pictures == 1 else 's'} in the last minute{busy}{late}"

    def to_log(self, now: float) -> bool:
        """Once a minute at most, while there are any."""
        if now - self._logged < self.WINDOW or not any(c[1] or c[3] for c in self._counts):
            return False
        self._logged = now
        return True


def ev_text(thirds: int) -> str:
    """Thirds of a stop as the page has them for every camera: -4 -> "-1.3", 3 -> "+1.0", 0 -> "0"."""
    return f"{('+' if thirds > 0 else '-')}{abs(thirds) // 3}.{(0, 3, 7)[abs(thirds) % 3]}" if thirds else "0"


class DjiOsmoCamera(Camera):
    driver = "dji_osmo"
    driver_label = "DJI Osmo (Nano, Action) - experimental"

    # host addresses of the cameras being streamed from, so a search never disturbs another camera
    _hosts: dict[str, str] = {}

    def __init__(self, cam_id, name, options=None):
        super().__init__(cam_id, name, options)
        self._lib: SimpleNamespace | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._link = None                 # Bluetooth link, kept between reconnects
        self._session = None              # current Wi-Fi session
        self._decoder = None
        self._decoder_stop = threading.Event()
        self._closing = False
        self._in_station = False          # we asked the camera to join a shared network
        self._home: str | None = None     # Wi-Fi network to go back to (own-Wi-Fi mode)
        self._moved_wifi = False
        self._model_id: int | None = self.options.get("model_id")
        self._status: dict | None = None
        self._caps: dict[str, Any] = {}   # what the current mode offers, as the camera publishes it
        self._image: dict = {}            # colour profile in use
        self._format: tuple[int, int] | None = None   # (resolution code, frame rate code)
        self._iso_codes: dict = {}        # the ISO list each mode last gave, for when it gives none (auto exposure)
        self._exposure: dict = {}         # exposure mode, ISO, shutter and white balance as last read
        self._last_frame = 0.0
        self._last_jpeg = 0.0
        self._put_pending = False
        self._video_grace = 0.0
        self._waiting: dict[tuple[int, int], list] = {}
        self._lock = threading.Lock()
        self._command = threading.Lock()
        self._losses = Losses()
        self._losses_text: str | None = None
        self._picture_path: str | None = None   # hwdecode.PATH_HARDWARE or PATH_SOFTWARE, once known
        # This app decodes the camera's H.264 live view and makes the JPEGs itself, so the preview
        # quality sets that picture's size, frame rate and JPEG quality. The DJI protocol has no
        # request for a lighter live view: the camera's Wi-Fi stream follows its recording format.
        self.enable_preview("Work on this computer and data to viewers only: the camera always sends its "
                            "full live view over Wi-Fi (DJI has no lighter live view to ask for).",
                            throttle=False)

    # ----- small helpers ----------------------------------------------------
    def _note(self, text: str | None) -> None:
        """Progress shown on the tile while connecting. Safe from any thread."""
        def apply() -> None:
            if self.state.note != text:
                self.state.note = text
                self.notify()
        if self._loop:
            self._loop.call_soon_threadsafe(apply)

    STAGES = {"searching": "Looking for the camera over Bluetooth…", "connecting": "Connecting over Bluetooth…",
              "approve": "Approve the connection on the camera's screen", "credentials": "Waking the camera…"}

    def _stage(self, name: str) -> None:
        self._note(self.STAGES.get(name, name))

    # ----- connect ----------------------------------------------------------
    async def _run(self) -> None:
        lib = self._lib = self._lib or load_library()
        self._loop = asyncio.get_running_loop()
        self._closing = False
        try:
            with lib.fine_timer():
                await self._run_inner(lib)
        finally:
            self._hosts.pop(self.id, None)
            self._note(None)

    async def _bluetooth(self, lib) -> Any:
        # Reuse the link only if it finished pairing: one whose connect failed (the camera answered
        # "pair again in a moment", say) is still connected but has no Wi-Fi identity, and with it the
        # camera was taken for "another camera" on the shared network, for ever.
        if self._link is not None and not self._link.disconnected.is_set() and self._link.ssid:
            return self._link
        if self._link is not None:
            with contextlib.suppress(Exception):
                await self._link.close()
            self._link = None
        link = lib.ble.BleLink()
        link.on_stage = self._stage
        self._link = link
        try:
            await link.connect((self.options.get("address") or "").strip().upper() or None, 60)
        except BaseException:
            self._link = None
            with contextlib.suppress(Exception):
                await link.close()
            raise
        info = link.advert or {}
        self._model_id = info.get("model_id", self._model_id)
        self.state.model = info.get("model") or self.state.model or "DJI Osmo"
        # remember which camera this is, so the next start goes straight to it
        self.options["address"] = link.address
        if self._model_id is not None:
            self.options["model_id"] = self._model_id
        self._in_station = False
        return link

    async def _run_inner(self, lib) -> None:
        link = await self._bluetooth(lib)
        port = int(self.options.get("port") or lib.datalink.DATALINK_PORT)
        network = (self.options.get("network") or "").strip()
        if network:
            host = await self._reach_on_network(lib, link, network, port)
        else:
            host = await self._join_camera_wifi(lib, link)
        self._hosts[self.id] = host
        self._note("Starting the live view…")
        await asyncio.to_thread(lib.datalink.poke, host)

        quiet = 0   # sessions in a row without any video
        while True:
            got_video = await self._one_session(lib, host, port, quiet)
            if self._closing:   # told to stop while the session was ending, which hides it
                raise asyncio.CancelledError
            self.state.connected = False
            self.state.connecting = True
            self.notify()
            if link.disconnected.is_set():
                raise CameraError("The camera's Bluetooth link dropped (is it still on and nearby?)")
            quiet = 0 if got_video else quiet + 1
            if quiet >= 2:
                raise CameraError("No picture from the camera")
            await asyncio.sleep(0.5)

    async def _reach_on_network(self, lib, link, network: str, port: int) -> str:
        """The camera's address on the shared network, asking it to join if it isn't there yet."""
        password = self.options.get("password") or ""
        keep_going = lambda: not self._closing  # noqa: E731
        skip = lambda: {h for cam_id, h in self._hosts.items() if cam_id != self.id}  # noqa: E731
        self._note(f"Looking for the camera on “{network}”…")
        host = await asyncio.to_thread(lib.lan.find_camera, link.ssid, self.options.get("host"), port,
                                       skip(), keep_going)
        if host is None:
            self._note(f"Asking the camera to join “{network}”…")
            self._in_station = True
            joined = await link.join_network(network, password, progress=self._note)
            started = time.monotonic()
            while host is None and time.monotonic() - started < JOINED_SEARCH:
                self._note(("The camera joined" if joined else "The camera may have joined")
                           + f" “{network}”. Looking for it there (this can take a minute)…")
                await asyncio.sleep(4)
                if link.disconnected.is_set():
                    raise CameraError("The camera dropped its Bluetooth link while joining the network")
                host = await asyncio.to_thread(lib.lan.find_camera, link.ssid, None, port, skip(), keep_going)
        if host is None:
            raise CameraError(f"Can't see the camera on “{network}”. This computer must be on the same network, "
                              "guest networks don't work, and a VPN can hide it")
        self._in_station = True
        self.options["host"] = host
        return host

    async def _join_camera_wifi(self, lib, link) -> str:
        """Move this computer's Wi-Fi to the camera's own hotspot."""
        if not lib.wifi.on_camera_network(link.ssid):
            if self._home is None:
                self._home = await asyncio.to_thread(lib.wifi.current_network)
            self._note(f"Moving this computer's Wi-Fi to the camera ({link.ssid})…")
            self._moved_wifi = True
            await asyncio.to_thread(lib.wifi.join, link.ssid, link.password, 45)
        return lib.CAMERA_HOST

    # ----- one live view session ---------------------------------------------
    async def _one_session(self, lib, host: str, port: int, quiet: int) -> bool:
        """Runs until the session ends. True if any video arrived."""
        if self._decoder is None:
            self._decoder_stop = threading.Event()
            self._decoder = self._make_decoder(lib)
            self._decoder.start()
        self._decoder.reset()
        session = lib.datalink.Datalink(port=port, host=host, on_video=self._on_video,
                                        on_message=self._on_message,
                                        liveview=lib.models.liveview_mode(self._model_id),
                                        topics=TOPICS)
        self._session = session
        self._losses.new_session()
        task = asyncio.ensure_future(asyncio.to_thread(session.run))
        settings = asyncio.ensure_future(self._settings_loop(session))
        watchdog = None
        try:
            while not task.done():
                await asyncio.sleep(0.3)
                now = time.monotonic()
                live = self._last_frame > now - 1
                if live and not self.state.connected:
                    self.state.connected, self.state.connecting, self.state.error = True, False, None
                    self.state.note = None
                    self.notify()
                if not session.ready.is_set() or session.stopped.is_set():
                    continue
                if watchdog is None:
                    watchdog = lib.FeedWatchdog(STALL, now, lib.start_wait(quiet))
                step = watchdog.check(now, session.last_video, self._last_frame, self._video_grace,
                                      session.frames.truncated if session.frames else 0,
                                      session.damaged)
                self._count_losses(session, now)
                if step == "keyframe":
                    with contextlib.suppress(OSError):
                        session.request_keyframe()
                elif step == "restart":
                    log.info("camera %s: no video, restarting the session (%s)", self.id, session.summary())
                    session.stop()
        finally:
            self._session = None
            session.stop()
            settings.cancel()
            with contextlib.suppress(BaseException):
                await asyncio.shield(task)
        return bool(session.last_video)

    def _on_video(self, data: bytes, first_packet: float = 0.0, show: bool = True) -> None:
        """One picture's video from the session's thread, on to the decoder."""
        decoder, session = self._decoder, self._session
        if decoder is not None and decoder.feed(data, first_packet, show) is False and session is not None:
            session.picture_dropped()

    def _count_losses(self, session, now: float) -> None:
        """Pictures that lost packets, for the Picture losses row and (every LOSS_LOG s with any) the log."""
        frames, seen = session.frames, self._losses
        if frames is None:
            return
        seen.add(now, frames.truncated, session.socket_drops, getattr(self._decoder, "dropped", 0))
        text = seen.text(now)
        if text != self._losses_text:
            self._losses_text = text
            self.refresh_preview_extra()
        if seen.to_log(now):
            log.info("camera %s: %s; %d packets put back in order, receive buffer %d KB", self.id, text,
                     session.reorder.saved, session.receive_buffer // 1024)

    # ----- the picture path -----------------------------------------------------
    def _make_decoder(self, lib):
        """The Pi 4's hardware where it is there (see hwdecode), else PyAV in software."""
        def software():
            decoder = lib.VideoDecoder(self._on_frame, self._decoder_stop)
            decoder.on_held = self._on_held
            return decoder

        encoder = hwdecode.hardware_encoder()
        if not encoder:
            self._set_picture_path(hwdecode.PATH_SOFTWARE)
            return software()
        self._set_picture_path(hwdecode.PATH_HARDWARE)
        decoder = hwdecode.HardwareDecoder(self._on_jpeg, software, self._decoder_stop, self._jpeg_settings,
                                           encoder, request_keyframe=self._want_keyframe,
                                           on_path=self._set_picture_path)
        decoder.on_held = self._on_held
        return decoder

    def _on_held(self) -> None:
        """A picture smeared by a lost packet was left out: the last good one stays on screen. The camera
        is still sending, so this counts as a picture for the watchdog."""
        self._last_frame = time.monotonic()

    def _jpeg_settings(self) -> tuple[bool, int]:
        """(half size, JPEG quality) the preview quality asks for, as the software path makes them."""
        p = self.preview
        return p.half, JPEG.get(p.jpeg) or DJI_JPEG_QUALITY

    def _want_keyframe(self) -> None:
        def ask() -> None:
            if self._session is not None:
                with contextlib.suppress(OSError):
                    self._session.request_keyframe()
        if self._loop:
            self._loop.call_soon_threadsafe(ask)

    def _set_picture_path(self, path: str) -> None:
        """Which path makes the pictures, shown with the preview settings. Safe from any thread."""
        def apply() -> None:
            if self._picture_path != path:
                self._picture_path = path
                self.refresh_preview_extra()
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if self._loop is not None and running is not self._loop:
            self._loop.call_soon_threadsafe(apply)
        else:
            apply()

    def refresh_preview_extra(self, notify: bool = True) -> None:
        super().refresh_preview_extra(notify=False)
        if self._picture_path:
            self.state.extra.append(extra_setting(PICTURE_KEY, "Picture", PREVIEW_GROUP, "text",
                                                  value=self._picture_path, readonly=True))
        if self._losses_text:
            self.state.extra.append(extra_setting(LOSSES_KEY, "Picture losses", PREVIEW_GROUP, "text",
                                                  value=self._losses_text, readonly=True))
        if notify:
            self.notify()

    # ----- incoming (camera threads) -------------------------------------------
    def _paced(self, now: float) -> bool:
        """True if this picture is to be shown; False when the screen is still busy with the last one,
        or the frame rate is capped."""
        self._last_frame = now
        gap = 1.0 / self.preview.fps_limit(float(self.options.get("fps") or 30))
        return not (self._put_pending or now - self._last_jpeg < gap * 0.8)

    def _deliver(self, jpeg: bytes, size: tuple[int, int] | None, source: tuple[int, int] | None,
                 now: float) -> None:
        self._last_jpeg = now
        self._put_pending = True
        if source:
            self.state.width, self.state.height = source
        self.preview.sent(jpeg, size)
        asyncio.run_coroutine_threadsafe(self._put(jpeg), self._loop)

    def _on_jpeg(self, jpeg: bytes) -> None:
        """A picture from the Pi's hardware pipeline, already a JPEG at the preview's size."""
        now = time.monotonic()
        if self._paced(now):
            decoder = self._decoder
            self._deliver(jpeg, jpeg_size(jpeg), getattr(decoder, "source_size", None), now)

    def _on_frame(self, frame, _first_packet: float = 0.0) -> None:
        now = time.monotonic()
        if not self._paced(now):
            return   # the screen is still busy with the last picture, or the frame rate is capped: skip it
        p = self.preview
        if p.half:   # scaled while converting to RGB, so it costs less than the full picture
            image = frame.to_image(width=max(2, frame.width // 2 // 2 * 2), height=max(2, frame.height // 2 // 2 * 2))
        else:
            image = frame.to_image()
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=JPEG.get(p.jpeg) or DJI_JPEG_QUALITY)
        self._deliver(buf.getvalue(), image.size, (frame.width, frame.height), now)

    async def _put(self, jpeg: bytes) -> None:
        try:
            await self.frames.put(jpeg)
        finally:
            self._put_pending = False

    def _on_message(self, m) -> None:
        osmo = self._lib.camera
        if m.is_reply:
            with self._lock:
                waiter = self._waiting.get(m.command)
            if waiter is not None:
                waiter[1] = bytes(m.payload)
                waiter[0].set()
        elif m.command == (0x02, 0x80):
            status = osmo.parse_status(m.payload)
            if status:
                self._status = status
                recording = status["record_state"] in (1, 2)   # starting or recording
                if recording != self.state.recording or self.state.recording_unsure:
                    self._loop.call_soon_threadsafe(self._said_recording, recording)
                card = card_from_status(status)
                if not same_storage(card, self.state.storage):
                    self._loop.call_soon_threadsafe(self._set, "storage", card)
        elif m.command == (0x0D, 0x02):
            battery = osmo.parse_battery(m.payload)
            if battery and battery["percent"] != self.state.battery and 0 <= battery["percent"] <= 100:
                self._loop.call_soon_threadsafe(self._set, "battery", battery["percent"])
            if battery:
                charging = battery_charging(battery)
                if charging != self.state.charging:
                    self._loop.call_soon_threadsafe(self._set, "charging", charging)
        elif m.command == (0x00, 0x99):
            topic = osmo.parse_topic(m.payload)
            if topic and topic[0] == "cam_expo_param":
                self._exposure["live"] = osmo.exposure_from_topic(topic[1]) or {}
            elif topic and topic[0] == "cam_image_effect":
                self._image = osmo.image_from_topic(topic[1]) or {}
            elif topic and topic[0].startswith("camcap_"):
                table = osmo.parse_capability(*topic)
                if table is not None:
                    self._caps[topic[0]] = table

    def _said_recording(self, recording: bool) -> None:
        if self.rolling.said(recording):
            self.notify()

    def _set(self, field: str, value: Any) -> None:
        setattr(self.state, field, value)
        self.notify()

    # ----- commands -----------------------------------------------------------
    def _request(self, cmd_id: int, payload: bytes = b"", timeout: float = 2.5) -> bytes:
        """Send a camera command (set 0x02) and wait for its reply. Runs in a worker thread."""
        session = self._session
        if session is None or not session.ready.is_set():
            raise CameraError("Camera not connected")
        key = (0x02, cmd_id)
        waiter = [threading.Event(), b""]
        with self._command:
            with self._lock:
                self._waiting[key] = waiter
            try:
                session.send(0x02, cmd_id, payload)
                if not waiter[0].wait(timeout):
                    raise CameraError("The camera did not reply")
            except OSError:
                raise CameraError("Camera not connected")
            finally:
                with self._lock:
                    self._waiting.pop(key, None)
        return waiter[1]

    def _command_ok(self, cmd_id: int, payload: bytes, what: str) -> None:
        reply = self._request(cmd_id, payload)
        code = reply[0] if reply else 0
        if code:
            reason = self._lib.camera.RESULT_TEXT.get(code, f"refused (0x{code:02x})")
            raise CameraError(f"{what}: {reason}")

    def _read_settings(self) -> bool:
        """Read exposure and white balance back from the camera. True if anything changed."""
        osmo = self._lib.camera
        replies = []
        for cmd_id in (0x1F, 0x2B, 0x29, 0x2D):
            try:
                replies.append(self._request(cmd_id, timeout=1.5))
            except CameraError:
                replies.append(b"")
        mode, iso, shutter, wb = replies
        parsed = osmo.parse_settings(mode, iso, shutter, b"", b"", wb)
        if parsed is None:
            return False
        self._exposure.update(parsed)
        auto = parsed["mode"] != "manual"
        new = {
            "iso": "AUTO" if auto or not parsed["iso"] else str(parsed["iso"]),
            "shutter": "AUTO" if auto or not parsed["shutter"] else parsed["shutter"],
        }
        if parsed["wb"]:
            new["white_balance"] = self._wb_label(parsed)
            raw_wb = (parsed["wb"], parsed["wb_kelvin"])
            if raw_wb != getattr(self, "_last_wb", None):
                self._last_wb = raw_wb
                log.info("camera %s: white balance reads mode %s, %s K", self.id, *raw_wb)
        capture = (self._status or {}).get("capture_mode")
        iso_codes = self._caps.get("camcap_iso")
        if iso_codes:
            self._iso_codes[capture] = iso_codes
        elif iso_codes is None or auto:
            # in auto exposure an Action 5 Pro lists no ISO at all, though choosing one works (it goes to manual)
            iso_codes = self._iso_codes.get(capture) or osmo.MODE_ISO.get(capture, osmo.DEFAULT_ISO)
        speeds = self._caps.get("camcap_shutter") or osmo.SHUTTER_SPEEDS
        options = {
            "iso": ["AUTO"] + [str(osmo.ISO_VALUES[c]) for c in iso_codes if c in osmo.ISO_VALUES],
            "shutter": ["AUTO"] + [t for raw in speeds if (t := osmo.shutter_text(raw))],
            "white_balance": self._wb_options(new.get("white_balance")),
        }
        extra_before = self.state.extra
        self._update_kelvin_extra(parsed)
        self._update_exposure_extra(auto)
        new_format, format_options = self._read_format(capture)
        new.update(new_format)
        options.update(format_options)
        for key in FORMAT_KEYS:             # a mode without a setting must not keep the last mode's
            if key not in new and (key in self.state.settings or key in self.state.options):
                self.state.settings.pop(key, None)
                self.state.options.pop(key, None)
        changed = any(self.state.settings.get(k) != v for k, v in new.items()) \
            or any(self.state.options.get(k) != v for k, v in options.items()) or self.state.extra != extra_before
        self.state.settings.update(new)
        self.state.options.update(options)
        return changed

    # ----- what is being recorded ------------------------------------------------
    def _formats(self, capture: int | None) -> list[tuple[int, int]]:
        """(resolution code, frame rate code) pairs the mode accepts."""
        osmo = self._lib.camera
        pairs = self._caps.get("camcap_video_format")
        if not pairs:
            tables = osmo.builtin_tables(self._model_id)
            if capture == osmo.MODE_SLOWMO:
                pairs = [(res, fps) for res, fps, _ in tables["slowmo"]]
            else:
                table = tables["formats"].get(capture) or {"res": [], "fps": []}
                pairs = [(r, f) for r in table["res"]
                         for f in table.get("fps_by_res", {}).get(r) or osmo.LIMITED_FPS.get(r) or table["fps"]]
                pairs = [(r, f) for r, f in pairs if f in table["fps"] or r in table.get("fps_by_res", {})]
        return [(r, f) for r, f in pairs if r in osmo.RESOLUTIONS and f in osmo.FRAME_RATES]

    def _parameter(self, kind: int) -> int | None:
        """One 02/8E camera parameter (field of view, stabilisation)."""
        osmo = self._lib.camera
        try:
            return osmo.parameter_value(self._request(0x8E, osmo.parameter_tlv_get(kind), timeout=1.5), kind)
        except CameraError:
            return None

    def _table(self, name: str) -> list[int]:
        table = self._caps.get(name)
        return table if table is not None else NANO_TABLES.get(name, []) if self._model_id == NANO else []

    def _read_format(self, capture: int | None) -> tuple[dict[str, str], dict[str, list[str]]]:
        """Mode, resolution, frame rate, field of view, stabilisation and colour: (values, choices)."""
        osmo = self._lib.camera
        values: dict[str, str] = {}
        choices: dict[str, list[str]] = {}
        if capture is None:
            return values, choices
        values["mode"] = osmo.mode_name(capture, self._model_id)
        choices["mode"] = [osmo.mode_name(code, self._model_id) for code in self._modes()]
        if capture in osmo.PHOTO_MODES:
            return values, choices
        try:
            reply = self._request(0x19, timeout=1.5)
        except CameraError:
            reply = b""
        if len(reply) >= 3 and not reply[0]:
            res, fps = self._format = (reply[1], reply[2])
            pairs = self._formats(capture)
            values["resolution"] = osmo.RESOLUTIONS.get(res, f"0x{res:02x}")
            choices["resolution"] = list(dict.fromkeys(osmo.RESOLUTIONS[r] for r, _ in pairs))
            values["frame_rate"] = f"{osmo.FRAME_RATES[fps]} fps" if fps in osmo.FRAME_RATES else f"0x{fps:02x}"
            rates = sorted({osmo.FRAME_RATES[f] for r, f in pairs if r == res})
            choices["frame_rate"] = [f"{rate} fps" for rate in rates]
        for key, kind, table, label in (
                ("field_of_view", osmo.PARAM_FOV, "camcap_fov", osmo.fov_label),
                ("stabilisation", osmo.PARAM_EIS, "camcap_eis", osmo.eis_label)):
            codes = self._table(table)
            value = self._parameter(kind) if codes else None
            if value is not None:
                values[key], choices[key] = label(value), [label(c) for c in codes]
        if "color" in self._image and self._caps.get("camcap_color_mode"):
            values["colour"] = osmo.color_label(self._image["color"])
            choices["colour"] = [osmo.color_label(c) for c in self._caps["camcap_color_mode"]]
        return values, choices

    def _modes(self) -> list[int]:
        """The filming modes offered. Photo is left out: this app records video."""
        osmo = self._lib.camera
        known = [osmo.MODE_VIDEO, osmo.MODE_SLOWMO, osmo.MODE_SUPER_NIGHT, osmo.MODE_TIMELAPSE, osmo.MODE_HYPERLAPSE]
        listed = self._caps.get("camcap_base")
        return [m for m in known if not listed or m in listed]

    def _apply_format(self, key: str, value: str) -> None:
        osmo = self._lib.camera
        if self.state.recording:
            raise CameraError("Stop recording first")
        status = self._status or {}
        capture = status.get("capture_mode")
        what = {"mode": "Mode", "field_of_view": "Field of view", "stabilisation": "Stabilisation",
                "colour": "Colour"}.get(key, "Video format")

        def code_for(codes, label) -> int:
            code = next((c for c in codes if label(c) == value), None)
            if code is None:
                raise CameraError(f"{value} isn't available in this mode")
            return code

        if key == "mode":
            code = code_for(self._modes(), lambda c: osmo.mode_name(c, self._model_id))
            if code == capture:
                return
            self._video_grace = time.monotonic() + 12
            self._command_ok(0xE1, bytes((code,)), what)
            # each mode has its own choices: wait for the switch and drop the old mode's
            end = time.monotonic() + 4
            while time.monotonic() < end and (self._status or {}).get("capture_mode") != code:
                time.sleep(0.05)
            time.sleep(0.5)          # the new tables follow the switch
        elif key in ("resolution", "frame_rate"):
            if self._format is None:
                raise CameraError("The camera hasn't said what format it's in yet")
            res, fps = self._format
            pairs = self._formats(capture)
            if key == "resolution":
                res = code_for([r for r, _ in pairs], lambda c: osmo.RESOLUTIONS.get(c))
                rates = [f for r, f in pairs if r == res]
                if fps not in rates:  # keep the frame rate if it can, else the closest one
                    now = osmo.FRAME_RATES.get(fps, 25)
                    fps = min(rates, key=lambda f: abs(osmo.FRAME_RATES[f] - now))
            else:
                fps = code_for([f for r, f in pairs if r == res], lambda c: f"{osmo.FRAME_RATES.get(c)} fps")
            self._video_grace = time.monotonic() + 12   # the camera restarts its encoder
            if self._model_id == NANO and capture != osmo.MODE_SLOWMO \
                    and (res in osmo.RES_4_3 or capture == osmo.MODE_VIDEO):
                self._command_ok(0x8E, osmo.parameter_tlv_set(osmo.ASPECT_TLV, 1 if res in osmo.RES_4_3 else 2), what)
            self._command_ok(0x18, osmo.video_format_payload(self._model_id, capture, res, fps), what)
        elif key == "colour":
            code = code_for(self._caps.get("camcap_color_mode") or [], osmo.color_label)
            self._video_grace = time.monotonic() + 8
            self._command_ok(0x42, bytes((code,)), what)
            self._image["color"] = code
        else:
            kind, table, label = ((osmo.PARAM_FOV, "camcap_fov", osmo.fov_label) if key == "field_of_view"
                                  else (osmo.PARAM_EIS, "camcap_eis", osmo.eis_label))
            code = code_for(self._table(table), label)
            self._video_grace = time.monotonic() + 12
            self._command_ok(0x8E, osmo.parameter_tlv_set(kind, code), what)

    # ----- white balance ----------------------------------------------------------
    @staticmethod
    def _wb_label(parsed: dict[str, Any]) -> str:
        if parsed["wb"] == "manual" and parsed["wb_kelvin"]:
            return f"{parsed['wb_kelvin']}K"
        return "Auto"   # mode 0, and any other mode code a model may use for automatic

    def _wb_range(self) -> tuple[int, int]:
        lo, hi = self._caps.get("camcap_wb") or WB_RANGE
        return int(lo), int(hi)

    def _wb_options(self, current: str | None) -> list[str]:
        lo, hi = self._wb_range()
        kelvins = {k for k in WB_KELVIN if lo <= k <= hi}
        if current and current.endswith("K") and current[:-1].isdigit():
            kelvins.add(int(current[:-1]))   # so a value typed in shows as chosen
        return ["Auto"] + [f"{k}K" for k in sorted(kelvins)]

    def _update_kelvin_extra(self, parsed: dict[str, Any]) -> None:
        lo, hi = self._wb_range()
        value = str(parsed["wb_kelvin"]) if parsed["wb"] == "manual" and parsed["wb_kelvin"] else None
        entry = extra_setting(KELVIN_KEY, "Kelvin", "Exposure", "range", value=value, min=lo, max=hi,
                              step=WB_STEP, hint="Setting this switches white balance from Auto")
        self.state.extra = [e for e in self.state.extra if e["key"] != KELVIN_KEY] + [entry]

    # ----- exposure compensation ---------------------------------------------------
    def _live_ev(self) -> int | None:
        """The exposure compensation the camera says it has, in thirds of a stop. None: it hasn't said."""
        return (self._exposure.get("live") or {}).get("ev")

    def _update_exposure_extra(self, auto: bool) -> None:
        ev = self._live_ev()
        entries = [
            extra_setting(EV_KEY, "Exposure comp.", "Exposure", value=None if ev is None else ev_text(ev),
                          options=[ev_text(t) for t in self._lib.camera.EV_THIRDS], readonly=not auto,
                          hint=None if auto else "Only in auto exposure: set ISO or shutter to AUTO first"),
            extra_setting("metering", "Metering", "Exposure", "text", value="Set by the camera",
                          hint="DJI's connection has no metering choice, so it can't be changed from here"),
        ]
        keys = {e["key"] for e in entries}
        self.state.extra = [e for e in self.state.extra if e["key"] not in keys] + entries

    def _set_ev(self, value: str) -> None:
        """Brighter or darker than auto exposure would have it, checked against what the camera reports."""
        osmo = self._lib.camera
        thirds = next((t for t in osmo.EV_THIRDS if ev_text(t) == value), None)
        if thirds is None:
            raise CameraError(f"Exposure compensation {value} isn't available on this camera")
        if self._exposure.get("mode") == "manual":
            raise CameraError("Exposure compensation only works in auto exposure: set ISO or shutter to AUTO first")
        self._command_ok(0x2E, bytes((osmo.EV_ZERO + thirds,)), "Exposure compensation")
        end = time.monotonic() + EV_CONFIRM
        while self._live_ev() != thirds:
            if time.monotonic() > end:
                now = self._live_ev()
                raise CameraError("The camera didn't say whether it changed exposure compensation" if now is None else
                                  f"The camera didn't change exposure compensation (still {ev_text(now)})")
            time.sleep(0.1)

    def _read_wb(self) -> tuple[str | None, int | None]:
        try:
            reply = self._request(0x2D, timeout=1.5)
        except CameraError:
            return None, None
        if len(reply) < 3 or reply[0]:
            return None, None
        mode = "auto" if reply[1] == self._lib.camera.WB_AUTO else \
            "manual" if reply[1] == self._lib.camera.WB_MANUAL else f"0x{reply[1]:02x}"
        return mode, reply[2] * 100

    def _wait_wb(self, auto: bool, kelvin: int | None) -> tuple[str | None, int | None]:
        """Read white balance back until it shows the change (or time runs out)."""
        end = time.monotonic() + WB_CONFIRM
        while True:
            mode, k = self._read_wb()
            done = (mode not in (None, "manual")) if auto else (mode == "manual" and k == kelvin)
            if done or time.monotonic() > end:
                return mode, k
            time.sleep(0.25)

    def _set_wb(self, kelvin: int | None) -> None:
        """Auto white balance (kelvin None) or a colour temperature, checked against what the camera reports."""
        osmo = self._lib.camera
        if kelvin is None:
            keep = self._exposure.get("wb_kelvin") or 5600
            self._command_ok(0x2C, bytes((osmo.WB_AUTO, keep // 100, 0, 0, 0)), "White balance")
            mode, k = self._wait_wb(True, None)
            if mode == "manual":
                # Some cameras keep the colour temperature mode unless the old value is cleared as well.
                log.info("camera %s: still manual white balance (%s K) after Auto; trying again", self.id, k)
                self._command_ok(0x2C, bytes((osmo.WB_AUTO, 0, 0, 0, 0)), "White balance")
                mode, k = self._wait_wb(True, None)
            if mode == "manual":
                raise CameraError(f"The camera stayed on {k}K instead of Auto white balance")
            return
        self._command_ok(0x2C, bytes((osmo.WB_MANUAL, kelvin // 100, 0, 0, 0)), "White balance")
        mode, k = self._wait_wb(False, kelvin)
        if mode is not None and (mode != "manual" or k != kelvin):
            shown = "Auto" if mode != "manual" else f"{k}K"
            raise CameraError(f"The camera didn't change white balance to {kelvin}K (still {shown})")

    async def _settings_loop(self, session) -> None:
        """Keeps the readouts current, including changes made on the camera itself."""
        while True:
            await asyncio.sleep(2.0 if self.state.settings else 0.5)
            if not session.ready.is_set() or session.stopped.is_set():
                continue
            try:
                if await asyncio.to_thread(self._read_settings):
                    self.notify()
            except Exception as exc:  # noqa: BLE001 - never let the readouts stop the picture
                log.info("camera %s: reading settings failed: %r", self.id, exc)

    def _apply_setting(self, key: str, value: str) -> None:
        osmo = self._lib.camera
        if key in FORMAT_KEYS:
            return self._apply_format(key, value)
        self._video_grace = time.monotonic() + 4   # a change can pause the camera's video for a moment
        if key == EV_KEY:
            return self._set_ev(value)
        if key in ("white_balance", KELVIN_KEY):
            if key == "white_balance" and value.strip().lower() == "auto":
                self._set_wb(None)
                return None
            try:
                asked = float(value.strip().rstrip("Kk"))
            except ValueError:
                raise CameraError(f"{value} isn't a white balance this camera has")
            lo, hi = self._wb_range()
            kelvin = snap_kelvin(asked, lo, hi, WB_STEP)
            self._set_wb(kelvin)
            return kelvin_note(asked, kelvin)
        if key not in ("iso", "shutter"):
            raise CameraError("This camera has a fixed aperture" if key == "aperture" else f"Unknown setting {key}")
        if value == "AUTO":
            # ISO and shutter go automatic together on these cameras
            self._command_ok(0x1E, bytes((osmo.EXPOSURE_MODES["auto"], 0)), "Auto exposure")
            return
        if key == "iso":
            code = next((c for c, v in osmo.ISO_VALUES.items() if str(v) == value), None)
            if code is None:
                raise CameraError(f"ISO {value} isn't available on this camera")
            payload, cmd_id = bytes((code,)), 0x2A
        else:
            raw = next((r for r in osmo.SHUTTER_SPEEDS if osmo.shutter_text(r) == value), None)
            if raw is None:
                raise CameraError(f"Shutter {value} isn't available on this camera")
            payload, cmd_id = osmo.shutter_payload(raw), 0x28
        if self._exposure.get("mode") != "manual":
            self._command_ok(0x1E, bytes((osmo.EXPOSURE_MODES["manual"], 0)), "Manual exposure")
        self._command_ok(cmd_id, payload, "ISO" if key == "iso" else "Shutter")

    async def set_setting(self, key: str, value: str) -> str | None:
        if self.handles_preview(key):
            return await self.set_preview(key, value)
        if not self._lib:
            raise CameraError("Camera not connected")
        try:
            note = await asyncio.to_thread(self._apply_setting, key, value)
        finally:
            await asyncio.to_thread(self._read_settings)
            self.notify()
        return note

    def _record(self, recording: bool) -> None:
        osmo = self._lib.camera
        mode = (self._status or {}).get("capture_mode")
        if recording and mode in osmo.PHOTO_MODES:
            self._video_grace = time.monotonic() + 4
            self._command_ok(0xE1, bytes((osmo.MODE_VIDEO,)), "Switching to video mode")
            end = time.monotonic() + 3
            while time.monotonic() < end and (self._status or {}).get("capture_mode") in osmo.PHOTO_MODES:
                time.sleep(0.1)
            mode = osmo.MODE_VIDEO
        self._command_ok(osmo.record_command(self._model_id, mode), b"\x01" if recording else b"\x00",
                         "Record" if recording else "Stop")

    async def set_recording(self, recording: bool) -> None:
        if not self._lib:
            raise CameraError("Camera not connected")
        await asyncio.to_thread(self._record, recording)
        self.rolling.told(recording)
        self.notify()

    # ----- shutdown -------------------------------------------------------------
    async def stop(self) -> None:
        self._closing = True
        if self._session is not None:
            self._session.stop()
        await super().stop()
        link, self._link = self._link, None
        if link is not None:
            if self._in_station and not link.disconnected.is_set():
                # put the camera back on its own Wi-Fi, where the phone app expects it
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(link.use_own_wifi(), 6)
            self._in_station = False
            with contextlib.suppress(Exception):
                await asyncio.wait_for(link.close(), 5)
        self._decoder_stop.set()
        self._decoder = None
        if self._moved_wifi and self._lib:
            self._moved_wifi = False
            await asyncio.to_thread(self._lib.wifi.restore, self._home or "")
            self._home = None
