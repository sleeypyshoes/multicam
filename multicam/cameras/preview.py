"""Live view size and frame rate ("Preview quality"), for every camera type.

A Pi Zero 2 W's Wi-Fi struggles with the A7 III's full live view (about
14 Mbit/s), so a relay box can send a lighter picture. On the PC the same
presets make the app's own work lighter, and where the camera can send less
(a smaller live view, fewer frames) the driver asks it to. This only changes
the preview, never what the camera records.

Each driver says what a lighter preview really saves on its camera
(``Camera.preview_saves``), shown under the setting.

Cost on a Pi Zero 2 W (A7 III frame, 1024 x 576), measured for v0.7.2:
  decode at full size ~23 ms, at half size ~10 ms (libjpeg scales while it
  decodes, see ``Image.draft``), encode at full size ~20 ms, at half ~6 ms.
  Any other size needs a resize, which costs ~45 ms, so only full and half
  size are offered.

A relay box saves the choice in its own settings file. On the PC it is
saved with the camera in config.json.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .base import extra_setting

if TYPE_CHECKING:
    from .base import Camera

log = logging.getLogger(__name__)

GROUP = "Preview"
QUALITY_KEY = "preview_quality"
SIZE_KEY = "preview_size"
FPS_KEY = "preview_fps"
JPEG_KEY = "preview_jpeg"
STATS_KEY = "preview_stats"
SAVES_KEY = "preview_saves"
KEYS = (QUALITY_KEY, SIZE_KEY, FPS_KEY, JPEG_KEY)

SIZES = ("Full size", "Half size")
FPS_CHOICES = ("Camera max", "20", "15", "10", "5")
JPEG = {"Camera's own": None, "High": 85, "Medium": 70, "Low": 55}
HALF_SIZE_DEFAULT_Q = 85    # "Camera's own" can't be kept when the picture is made smaller

# Preset -> (size, frame rate, JPEG quality)
PRESETS = {
    "Full": ("Full size", "Camera max", "Camera's own"),
    "Balanced": ("Full size", "20", "Medium"),
    "Light": ("Half size", "15", "High"),
    "Minimal": ("Half size", "10", "Medium"),
}
DEFAULT_PRESET = "Balanced"
CUSTOM = "Custom"


def default_settings_file() -> Path:
    return Path.home() / ".config" / "multicam-relay" / "settings.json"


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a JPEG's frame header, without decoding it."""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + length
    return None


def shrink(jpeg: bytes, half: bool, quality: int | None) -> bytes:
    """Re-encode one live view frame: at half size and/or a lower JPEG quality."""
    if not half and quality is None:
        return jpeg
    from PIL import Image  # Pillow is already needed for the app's other pictures

    im = Image.open(io.BytesIO(jpeg))
    if half:
        w, h = im.size
        im.draft("RGB", (max(1, w // 2), max(1, h // 2)))   # libjpeg decodes straight to half size
    if im.mode != "RGB":
        im = im.convert("RGB")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality or HALF_SIZE_DEFAULT_Q)
    return out.getvalue()


class PreviewQuality:
    """What a relay box sends: the settings, their extra-setting entries, and the frame shaping."""

    def __init__(self, settings_file: str | Path | None = None, store: dict | None = None,
                 default: str = DEFAULT_PRESET, on_save: Callable[[], None] | None = None):
        """Saved in ``settings_file`` (a relay box), or else in ``store["preview"]`` (a camera's options
        on the PC, written to config.json by ``on_save``)."""
        self.file = Path(settings_file) if settings_file else None
        self.store = store
        self.on_save = on_save
        self.size, self.fps_choice, self.jpeg = PRESETS[default]
        self._load()
        # What was actually sent recently: (time, bytes) per frame
        self._sent: list[tuple[float, int]] = []
        self.frame_size: tuple[int, int] | None = None

    # ----- settings -----------------------------------------------------------------
    @property
    def preset(self) -> str:
        now = (self.size, self.fps_choice, self.jpeg)
        return next((name for name, p in PRESETS.items() if p == now), CUSTOM)

    @property
    def half(self) -> bool:
        return self.size == "Half size"

    @property
    def quality(self) -> int | None:
        q = JPEG.get(self.jpeg)
        return q if q is not None or not self.half else HALF_SIZE_DEFAULT_Q

    def fps_limit(self, camera_max: float) -> float:
        return camera_max if self.fps_choice == "Camera max" else min(camera_max, float(self.fps_choice))

    @property
    def reencodes(self) -> bool:
        return self.half or self.quality is not None

    @property
    def saved(self) -> bool:
        """True if a choice was saved before (rather than starting from the default)."""
        if self.store is not None and not self.file:
            return isinstance(self.store.get("preview"), dict)
        return bool(self.file and self.file.is_file())

    def _load(self) -> None:
        if self.store is not None and not self.file:
            data = self.store.get("preview")
            if not isinstance(data, dict):
                return
        else:
            if not self.file or not self.file.is_file():
                return
            try:
                data = json.loads(self.file.read_text(encoding="utf-8")).get("preview", {})
            except (OSError, ValueError, AttributeError) as exc:
                log.warning("couldn't read %s: %s", self.file, exc)
                return
            if not isinstance(data, dict):
                return
        if data.get("size") in SIZES:
            self.size = data["size"]
        if data.get("fps") in FPS_CHOICES:
            self.fps_choice = data["fps"]
        if data.get("jpeg") in JPEG:
            self.jpeg = data["jpeg"]

    def _save(self) -> None:
        if not self.file:
            if self.store is not None:
                self.store["preview"] = {"preset": self.preset, "size": self.size, "fps": self.fps_choice,
                                         "jpeg": self.jpeg}
                if self.on_save:
                    try:
                        self.on_save()
                    except Exception:  # noqa: BLE001 - a failed save mustn't break the camera
                        log.exception("couldn't save the preview quality")
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8")) if self.file.is_file() else {}
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        data["preview"] = {"preset": self.preset, "size": self.size, "fps": self.fps_choice, "jpeg": self.jpeg}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.file)
        except OSError as exc:
            log.warning("couldn't save %s: %s", self.file, exc)

    def handles(self, key: str) -> bool:
        return key in KEYS

    def set(self, key: str, value: str) -> None:
        """Change one preview setting. Raises ValueError for a value it doesn't know."""
        if key == QUALITY_KEY:
            if value not in PRESETS:
                raise ValueError(f"{value} isn't a preview quality")
            self.size, self.fps_choice, self.jpeg = PRESETS[value]
        elif key == SIZE_KEY and value in SIZES:
            self.size = value
        elif key == FPS_KEY and value in FPS_CHOICES:
            self.fps_choice = value
        elif key == JPEG_KEY and value in JPEG:
            self.jpeg = value
        else:
            raise ValueError(f"{value} isn't available")
        self._sent.clear()
        self.frame_size = None
        self._save()
        log.info("preview quality now %s (%s, %s fps, JPEG %s)", self.preset, self.size, self.fps_choice, self.jpeg)

    # ----- frames -----------------------------------------------------------------
    def shape(self, jpeg: bytes) -> bytes:
        """The frame to send (blocking: run it off the event loop)."""
        return shrink(jpeg, self.half, self.quality) if self.reencodes else jpeg

    def sent(self, jpeg: bytes, size: tuple[int, int] | None = None) -> None:
        now = time.monotonic()
        self._sent.append((now, len(jpeg)))
        while self._sent and now - self._sent[0][0] > 3.0:
            self._sent.pop(0)
        if size:
            self.frame_size = size

    def rate(self) -> tuple[float, float] | None:
        """(Mbit/s, frames per second) sent over the last few seconds."""
        if len(self._sent) < 2:
            return None
        span = self._sent[-1][0] - self._sent[0][0]
        if span <= 0:
            return None
        total = sum(b for _, b in self._sent[1:])
        return total * 8 / span / 1e6, (len(self._sent) - 1) / span

    def stats_text(self) -> str:
        r = self.rate()
        if not r:
            return "—"
        parts = [f"{r[0]:.1f} Mbit/s", f"{r[1]:.0f} fps"]
        if self.frame_size:
            parts.append(f"{self.frame_size[0]}×{self.frame_size[1]}")
        return " · ".join(parts)

    def extra(self, connected: bool = True, saves: str = "") -> list[dict[str, Any]]:
        preset = self.preset
        presets = list(PRESETS) + ([CUSTOM] if preset == CUSTOM else [])
        rows = [
            extra_setting(QUALITY_KEY, "Preview quality", GROUP, "choice", value=preset, options=presets,
                          hint="Lighter = smoother over Wi-Fi. Recording isn't affected."),
            extra_setting(SIZE_KEY, "Preview size", GROUP, "choice", value=self.size, options=list(SIZES)),
            extra_setting(FPS_KEY, "Preview frame rate", GROUP, "choice", value=self.fps_choice,
                          options=list(FPS_CHOICES)),
            extra_setting(JPEG_KEY, "Preview JPEG quality", GROUP, "choice", value=self.jpeg, options=list(JPEG)),
            extra_setting(STATS_KEY, "Sending now", GROUP, "text",
                          value=self.stats_text() if connected else "—", readonly=True),
        ]
        if saves:
            rows.append(extra_setting(SAVES_KEY, "What it saves", GROUP, "text", value=saves, readonly=True))
        return rows


class FrameShaper:
    """Passes a camera's live view frames on, shaped by its preview quality.

    * frame rate: frames that come faster than the chosen rate are dropped (``throttle``; off for
      drivers that already fetch fewer frames from the camera);
    * size and JPEG quality: re-encoded with ``shrink`` in a thread of its own. While it is busy
      with one frame the next is skipped (latest frame wins), so a slow PC never builds up delay.

    ``source_half`` means the camera already sends the smaller picture, so it isn't halved again.
    """

    def __init__(self, cam: "Camera", throttle: bool = True):
        self.cam = cam
        self.throttle = throttle
        self.source_half = False
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"preview-{cam.id}")
        self._busy: asyncio.Future | None = None
        self._next = 0.0

    def plan(self) -> tuple[bool, int | None]:
        """(halve it here, JPEG quality to re-encode at or None)."""
        p = self.cam.preview
        half = p.half and not self.source_half
        q = JPEG.get(p.jpeg)
        if half and q is None:
            q = HALF_SIZE_DEFAULT_Q
        return half, q

    def due(self, now: float) -> bool:
        """Frame-rate limit: is a frame arriving now wanted?"""
        if not self.throttle or self.cam.preview.fps_choice == "Camera max":
            return True
        interval = 1.0 / float(self.cam.preview.fps_choice)
        if now < self._next - 0.004:
            return False
        self._next = max(self._next + interval, now)
        return True

    async def deliver(self, jpeg: bytes) -> None:
        p = self.cam.preview
        if not self.due(time.monotonic()):
            return
        half, q = self.plan()
        if not half and q is None:
            p.sent(jpeg, jpeg_size(jpeg) if p.frame_size is None else None)
            await self.cam.frames.put(jpeg)
            return
        if self._busy is not None and not self._busy.done():
            return
        loop = asyncio.get_running_loop()
        self._busy = loop.run_in_executor(self._pool, shrink, jpeg, half, q)

        def done(fut: asyncio.Future) -> None:
            if fut.cancelled():
                return
            if fut.exception() is not None:
                log.warning("preview re-encode failed: %s", fut.exception())
                return
            out = fut.result()
            p.sent(out, jpeg_size(out))
            asyncio.ensure_future(self.cam.frames.put(out))

        self._busy.add_done_callback(done)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


# ----- a lighter copy of the live view for phones -------------------------------------------
LIGHT_FPS = 15
LIGHT_QUALITY = 70
LIGHT_MAX_WIDTH = 700   # wider frames are halved; smaller ones (already light) are only re-encoded
LIGHT_IDLE = 10.0       # seconds without a viewer before the copy stops


class LightFeed:
    """A lighter copy of one camera's live view (``/stream/<id>?q=light``), made once for every phone
    watching it: half size when the picture is large, JPEG quality 70, at most 15 fps. Costs work on
    this computer only while someone watches it.

    A picture already no wider than ``LIGHT_MAX_WIDTH`` (the Light and Minimal presets, most relay
    boxes) is passed on as it is: decoding and encoding it again only to lower its JPEG quality cost
    a Pi 4 more processor time than the few kilobytes it saved over Wi-Fi."""

    def __init__(self, cam: "Camera"):
        from .base import FrameBuffer

        self.cam = cam
        self.frames = FrameBuffer()
        self.viewers = 0
        self._task: asyncio.Task | None = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"light-{cam.id}")

    def acquire(self) -> None:
        self.viewers += 1
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"light-{self.cam.id}")

    def release(self) -> None:
        self.viewers = max(0, self.viewers - 1)

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        seq, next_due, idle_since = -1, 0.0, None
        while True:
            if self.viewers == 0:
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since > LIGHT_IDLE:
                    return
            else:
                idle_since = None
            seq, frame = await self.cam.frames.wait_next(seq, timeout=2)
            now = time.monotonic()
            if frame is None or now < next_due - 0.004:
                continue
            next_due = max(next_due + 1 / LIGHT_FPS, now)
            size = jpeg_size(frame)
            if size and size[0] <= LIGHT_MAX_WIDTH:
                await self.frames.put(frame)          # already light enough: passed on untouched
                continue
            half = bool(size)
            try:
                out = await loop.run_in_executor(self._pool, shrink, frame, half, LIGHT_QUALITY)
            except Exception as exc:  # noqa: BLE001 - a bad frame mustn't stop the copy
                log.info("light copy of %s: %s", self.cam.id, exc)
                continue
            await self.frames.put(out)
