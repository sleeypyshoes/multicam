"""The DJI live view made into JPEGs by a Raspberry Pi 4's own video hardware, through GStreamer.

On a Pi 4 the software path (PyAV decodes the H.264, converts it to RGB, Pillow makes a JPEG) costs
about one core for an Osmo Nano. The Pi 4 has a hardware H.264 decoder (``/dev/video10``), a scaler
(``/dev/video12``) and a JPEG encoder (``/dev/video31``). One GStreamer child process per camera
chains the three, passing the pictures between them as DMA buffers so the processor never copies
them::

    H.264 access units -> stdin -> h264parse -> v4l2h264dec -> v4l2convert (size) -> JPEG encoder
                                                                       -> stdout -> JPEGs

Measured on the PiPrompter's Pi 4 (21 December 2026), a 1280 x 720 stream at 30 fps:
about 7% of one core, against about 97% for the software path.

Two details found while measuring:
- GStreamer's ``v4l2jpegenc`` on a Pi is the *video* encoder at ``/dev/video11`` in MJPEG mode,
  which ignores the JPEG quality. The image encoder at ``/dev/video31`` is ``v4l2video31jpegenc``
  and takes ``compression_quality``. That one is used when it is there.
- The output size must always be given, even at full size: a 1080p stream decodes into a 1088 line
  buffer, which the JPEG encoder refuses unless the scaler crops it.

Sizes: on a picture from an Osmo Nano the encoder's JPEGs are within about 5% of Pillow's at the same
quality number (1280 x 720 at 70: 67.7 KB against 67.0 KB; half size at 85: 34.6 KB against 32.7 KB),
so the preview presets' qualities are used as they are.

A stream whose SPS describes its colours (for example one made from a JPEG, BT.601 matrix) is refused
by v4l2h264dec ("not-negotiated"); the Nano's isn't. Such a camera falls back to software (below).

Used only where everything is there (Linux, the three devices, ``gst-launch-1.0`` and the elements).
Anything else (a PC, a Mac, another Pi, an H.265 camera) keeps the software path, and so does a
camera whose pipeline fails to give pictures: see ``HardwareDecoder``.
"""

from __future__ import annotations

import collections
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from ..vendor.camlink.nal import H264, nal_starts

log = logging.getLogger(__name__)

DEVICES = ("/dev/video10", "/dev/video12", "/dev/video31")
ELEMENTS = ("h264parse", "v4l2h264dec", "v4l2convert")
ENCODERS = ("v4l2video31jpegenc", "v4l2jpegenc")    # the image encoder first: see above
NICE = 10
FIRST_PICTURE = 3.0      # seconds a new pipeline has to give its first picture, once it has a keyframe
HELD_LAG = 0.35          # after damaged video, seconds to wait at most for the good keyframe's own picture
STALL = 3.0              # seconds without a picture while video goes in: the pipeline has hung
GAP = 1.0                # a pause this long in the video (Wi-Fi trouble) starts the count again
DEATHS = 3               # pipelines lost within DEATH_WINDOW before the camera keeps to software
DEATH_WINDOW = 60.0

PATH_HARDWARE = "Pi hardware"
PATH_SOFTWARE = "Software"


# ----- is it there? -------------------------------------------------------------------------------
def _element_exists(name: str) -> bool:
    try:
        return subprocess.run(["gst-inspect-1.0", "--exists", name], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_encoder(platform: str | None = None, exists: Callable[[str], bool] = os.path.exists,
                 which: Callable[[str], str | None] = shutil.which,
                 element: Callable[[str], bool] = _element_exists) -> tuple[str | None, str]:
    """(JPEG encoder element, "") when the hardware pipeline can run here, else (None, why not)."""
    if (platform or sys.platform) != "linux":
        return None, "not Linux"
    missing = [d for d in DEVICES if not exists(d)]
    if missing:
        return None, "no " + ", ".join(missing)
    if not which("gst-launch-1.0") or not which("gst-inspect-1.0"):
        return None, "GStreamer isn't installed"
    missing = [e for e in ELEMENTS if not element(e)]
    if missing:
        return None, "GStreamer has no " + ", ".join(missing)
    encoder = next((e for e in ENCODERS if element(e)), None)
    if encoder is None:
        return None, "GStreamer has no V4L2 JPEG encoder"
    return encoder, ""


_found: tuple[str | None, str] | None = None
_found_lock = threading.Lock()


def hardware_encoder() -> str | None:
    """The JPEG encoder element if this machine can make the pictures in hardware, checked once."""
    global _found
    with _found_lock:
        if _found is None:
            _found = find_encoder()
            if _found[0]:
                log.info("DJI live view: Pi hardware pipeline available (%s)", _found[0])
            else:
                log.info("DJI live view: software path (%s)", _found[1])
        return _found[0]


def pipeline_command(width: int, height: int, quality: int, encoder: str = ENCODERS[0]) -> list[str]:
    """gst-launch-1.0 arguments: Annex-B H.264 on stdin, JPEGs of width x height on stdout."""
    controls = [f"extra-controls=c,compression_quality={int(quality)}"] if encoder == "v4l2video31jpegenc" else []
    return ["gst-launch-1.0", "-q",
            "fdsrc", "fd=0", "!", "h264parse", "!",
            "v4l2h264dec", "capture-io-mode=dmabuf", "!",
            "v4l2convert", "output-io-mode=dmabuf-import", "capture-io-mode=dmabuf", "!",
            f"video/x-raw,width={int(width)},height={int(height)}", "!",
            encoder, "output-io-mode=dmabuf-import", *controls, "!",
            "fdsink", "fd=1", "sync=false"]


def output_size(width: int, height: int, half: bool) -> tuple[int, int]:
    """The picture's size: the camera's, or half of it, kept even (the encoder wants even sizes)."""
    if half:
        width, height = width // 2, height // 2
    return max(2, width // 2 * 2), max(2, height // 2 * 2)


# ----- the JPEGs coming out -----------------------------------------------------------------------
class JpegSplitter:
    """Cuts a byte stream of back-to-back JPEGs into whole pictures, by their markers: from SOI (FF D8)
    through the header segments (each with its length, so a stray FF D9 inside one can't end it) and
    the scan data (where FF is always followed by 00 or a restart marker) to EOI (FF D9). Anything
    before an SOI is skipped."""

    def __init__(self, limit: int = 16 << 20) -> None:
        self._buf = bytearray()
        self.limit = limit
        self.skipped = 0          # bytes thrown away to find the next picture

    def feed(self, chunk: bytes) -> list[bytes]:
        self._buf += chunk
        out: list[bytes] = []
        while True:
            start = self._buf.find(b"\xff\xd8")
            if start < 0:
                keep = 1 if self._buf[-1:] == b"\xff" else 0
                self.skipped += len(self._buf) - keep
                del self._buf[:len(self._buf) - keep]
                break
            if start:
                self.skipped += start
                del self._buf[:start]
            end = self._end(self._buf)
            if end is None:
                if len(self._buf) > self.limit:       # never ends: drop it rather than grow for ever
                    self.skipped += len(self._buf)
                    self._buf.clear()
                break
            if end < 0:                               # not a JPEG after all: look past this SOI
                self.skipped += 2
                del self._buf[:2]
                continue
            out.append(bytes(self._buf[:end]))
            del self._buf[:end]
        return out

    @staticmethod
    def _end(buf: bytearray) -> int | None:
        """Length of the JPEG at the start of buf, None if it isn't all there yet, -1 if it's broken."""
        n, i = len(buf), 2
        while True:
            if i + 2 > n:
                return None
            if buf[i] != 0xFF:
                return -1
            marker = buf[i + 1]
            if marker == 0xFF:                        # fill byte
                i += 1
                continue
            if marker == 0xD9:
                return i + 2
            if marker == 0x01 or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if marker == 0xD8:
                return -1
            if i + 4 > n:
                return None
            length = buf[i + 2] << 8 | buf[i + 3]
            if length < 2:
                return -1
            i += 2 + length
            if marker != 0xDA:
                continue
            while True:                               # scan data, up to the next marker
                j = buf.find(b"\xff", i)
                if j < 0 or j + 1 >= n:
                    return None
                after = buf[j + 1]
                if after == 0x00 or 0xD0 <= after <= 0xD7:
                    i = j + 2
                elif after == 0xFF:
                    i = j + 1
                else:
                    i = j
                    break


def sps_of(unit: bytes, limit: int = 2048) -> bytes | None:
    """The H.264 sequence parameter set at the start of a keyframe's access unit, or None."""
    for at in nal_starts(unit, limit):
        if at < len(unit) and unit[at] & 0x1F == 7:
            end = unit.find(b"\x00\x00\x01", at)
            return bytes(unit[at:end if end >= 0 else len(unit)]).rstrip(b"\x00")
    return None


def probe_size(unit: bytes) -> tuple[int, int] | None:
    """(width, height) of an H.264 keyframe, from one software decode (only when the stream changes)."""
    import av

    try:
        codec = av.CodecContext.create(H264, "r")
        frames = list(codec.decode(av.Packet(unit))) + list(codec.decode(None))
    except Exception:  # noqa: BLE001 - any failure just means "not known yet"
        return None
    return (frames[0].width, frames[0].height) if frames else None


# ----- the decoder ----------------------------------------------------------------------------------
class _Pipeline:
    """One running gst-launch process and the thread reading its pictures."""

    def __init__(self, proc: Any, size: tuple[int, int], out: tuple[int, int], settings: tuple,
                 on_jpeg: Callable[[bytes], None]) -> None:
        self.proc, self.size, self.out, self.settings = proc, size, out, settings
        self.started = time.monotonic()
        self.fed_keyframe: float | None = None
        self.last_jpeg: float | None = None
        self.last_fed: float | None = None
        self.waiting_since: float | None = None   # first write since the last picture, video unbroken
        self.writing_since: float | None = None   # a write that has not returned yet
        self.pictures = 0
        self.written = 0
        self.errors: collections.deque[str] = collections.deque(maxlen=6)
        self._on_jpeg = on_jpeg
        self.reader = threading.Thread(target=self._read, daemon=True, name="hw-jpeg-reader")
        self.reader.start()
        if getattr(proc, "stderr", None) is not None:
            threading.Thread(target=self._errors, daemon=True, name="hw-jpeg-stderr").start()

    def _read(self) -> None:
        splitter = JpegSplitter()
        out = self.proc.stdout
        read = out.read1 if hasattr(out, "read1") else out.read
        while True:
            try:
                chunk = read(65536)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            for jpeg in splitter.feed(chunk):
                self.last_jpeg = time.monotonic()
                self.pictures += 1
                try:
                    self._on_jpeg(jpeg)
                except Exception as error:  # noqa: BLE001 - a failing consumer must not stop the reader
                    log.warning("could not deliver a hardware picture: %r", error)

    def _errors(self) -> None:
        for line in iter(self.proc.stderr.readline, b""):
            text = line.decode("utf-8", "replace").strip()
            if text:
                self.errors.append(text)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def write(self, data: bytes) -> None:
        self.writing_since = time.monotonic()
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        finally:
            self.writing_since = None
        self.written += 1
        now = time.monotonic()
        last, since = self.last_jpeg, self.waiting_since
        answered = last is not None and since is not None and last >= since
        if self.waiting_since is None or answered or (self.last_fed is not None and now - self.last_fed > GAP):
            self.waiting_since = now
        self.last_fed = now

    def unanswered(self, now: float) -> float:
        """Seconds the pipeline has been fed video without giving a picture back.

        Only unbroken video counts: when the camera's stream stops (Wi-Fi trouble), the pipeline has
        nothing to answer, so waiting for it is not a hang. A write that blocks does count.
        """
        writing = self.writing_since
        blocked = now - writing if writing is not None else 0.0
        since, fed, last = self.waiting_since, self.last_fed, self.last_jpeg
        if since is None or fed is None or (last is not None and last >= since):
            return blocked
        return max(fed - since, blocked)

    def stop(self) -> None:
        for close in (lambda: self.proc.stdin.close(), self.proc.kill):
            try:
                close()
            except (OSError, ValueError):
                pass
        try:
            self.proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            pass

    def why(self) -> str:
        code = self.proc.poll()
        tail = "; ".join(list(self.errors)[-2:])
        return (f"exit code {code}" if code is not None else "stopped") + (f": {tail}" if tail else "")


def _lower_priority() -> None:
    try:
        if os.getpriority(os.PRIO_PROCESS, 0) < NICE:
            os.setpriority(os.PRIO_PROCESS, 0, NICE)
    except (OSError, AttributeError):
        pass


def spawn_pipeline(command: list[str]) -> Any:
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            bufsize=0, preexec_fn=_lower_priority if os.name == "posix" else None)


class HardwareDecoder(threading.Thread):
    """Drop-in for camlink's VideoDecoder (``feed``, ``reset``, ``start``) that makes the JPEGs with the
    Pi's hardware. H.264 goes to a GStreamer pipeline and each JPEG to ``on_jpeg(jpeg)``. Everything
    else goes to the software decoder ``software()`` makes, which calls its own ``on_frame``:
    H.265 (the Pi 4's H.265 decoder is another route), and every picture from the moment the hardware
    fails: a pipeline that won't start, exits or gives no picture within FIRST_PICTURE seconds of a
    keyframe, or dies DEATHS times in DEATH_WINDOW seconds. A pipeline that dies after working is
    started again at the next keyframe (one is asked for).

    ``settings()`` gives (half size, JPEG quality); when it changes, the pipeline is started again
    at the next keyframe with the new size and quality. The frame rate is capped by the consumer,
    which skips pictures (the hardware's cost per picture is small).

    Video fed with ``show=False`` (smeared by a lost packet, see camlink.damage) still goes through the
    pipeline, which needs it, but its JPEGs only call ``on_held()``. JPEGs come out a few pictures after
    their video goes in, so showing starts again with the JPEG of the first good keyframe."""

    def __init__(self, on_jpeg: Callable[[bytes], None], software: Callable[[], Any], stop: threading.Event,
                 settings: Callable[[], tuple[bool, int]], encoder: str = ENCODERS[0],
                 request_keyframe: Callable[[], None] | None = None,
                 on_path: Callable[[str], None] | None = None,
                 spawn: Callable[[list[str]], Any] | None = None,
                 probe: Callable[[bytes], tuple[int, int] | None] | None = None) -> None:
        super().__init__(daemon=True, name="video-hw-decoder")
        self.on_jpeg = on_jpeg
        self._make_software = software
        self.stop_event = stop
        self.settings = settings
        self.encoder = encoder
        self.request_keyframe = request_keyframe or (lambda: None)
        self.on_path = on_path or (lambda path: None)
        self.spawn = spawn or spawn_pipeline
        self.probe = probe or probe_size
        self.on_held: Callable[[], None] = lambda: None
        self._show = True
        self._show_from: tuple[int, float] | None = None   # (picture number, latest time) to show again from
        self._queue: queue.Queue[tuple[bytes, float, bool] | None] = queue.Queue(maxsize=90)
        self._pipe: _Pipeline | None = None
        self._software: Any = None
        self._codec: str | None = None
        self._sps: bytes | None = None
        self.source_size: tuple[int, int] | None = None
        self._deaths: list[float] = []
        self._restart = False         # settings changed: start again at the next keyframe
        self.failed: str | None = None   # why the hardware was given up, for good, for this camera
        self.path = PATH_HARDWARE
        self.dropped = 0
        self.frames = 0

    # ----- the camera's side (any thread) ---------------------------------------------------------
    def feed(self, data: bytes, first_packet: float = 0.0, show: bool = True) -> bool:
        """False if it was dropped (this computer is too busy)."""
        self.check()
        try:
            self._queue.put_nowait((data, first_packet, show))
        except queue.Full:
            self.dropped += 1
            return False
        return True

    def reset(self) -> None:
        """A new live view session: drop what is queued and wait for a keyframe."""
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
        self._queue.put(None)

    def check(self) -> None:
        """Ends a pipeline that has hung, so the thread feeding it gets free (and it is replaced)."""
        pipe = self._pipe
        if pipe is None or not pipe.alive():
            return
        limit = STALL if pipe.pictures else FIRST_PICTURE
        if pipe.unanswered(time.monotonic()) > limit:
            log.info("hardware pipeline gave no picture for %.0f s of video, ending it", limit)
            pipe.stop()

    # ----- the thread ---------------------------------------------------------------------------
    def run(self) -> None:
        try:
            while not self.stop_event.is_set():
                try:
                    item = self._queue.get(timeout=0.5)
                except queue.Empty:
                    self.check()
                    self._reap()
                    continue
                if item is None:
                    self._end_pipeline()
                    self._codec = None
                    if self._software is not None:
                        self._software.reset()
                    continue
                self._take(*item)
        finally:
            self._end_pipeline()

    def _take(self, data: bytes, first_packet: float, show: bool = True) -> None:
        from ..vendor.camlink.nal import codec_of

        kind = codec_of(data)
        if kind:
            self._codec = kind
        if self.failed or (self._codec and self._codec != H264):
            if self._codec and self._codec != H264:
                self._end_pipeline()
            self._soft(data, first_packet, show)
            return
        if self._codec is None:
            return                                    # no keyframe yet
        self._reap()
        pipe = self._pipe
        if pipe is not None and not kind and not self._restart and pipe.settings != tuple(self.settings()):
            self._restart = True                      # new size or quality: start again at a keyframe
            self.request_keyframe()
        if kind:
            self._keyframe(data)
            if self.failed:
                self._soft(data, first_packet, show)
                return
        pipe = self._pipe
        if pipe is None:
            return                                    # waiting for a keyframe to start on
        self._hold(pipe, show)
        try:
            pipe.write(data)
        except (OSError, ValueError):
            self._lost(pipe)
            return
        if kind and pipe.fed_keyframe is None:
            pipe.fed_keyframe = time.monotonic()
        self.frames += 1

    def _hold(self, pipe: _Pipeline, show: bool) -> None:
        if not show:
            self._show, self._show_from = False, None
        elif not self._show and self._show_from is None:
            # Pictures still in the pipeline are the damaged ones: at most a few, whatever the count says
            # (a decoder may have left damaged ones out)
            waiting = min(8, max(0, pipe.written - pipe.pictures))
            self._show_from = pipe.pictures + waiting, time.monotonic() + HELD_LAG

    def _keyframe(self, data: bytes) -> None:
        """At each keyframe: (re)start the pipeline if there is none, or the stream or settings changed."""
        sps = sps_of(data)
        if sps is not None and sps != self._sps:
            size = self.probe(data)
            if size is None:
                return
            self._sps, self.source_size = sps, size
            if self._pipe is not None:
                log.info("live view changed to %dx%d, restarting the hardware pipeline", *size)
                self._end_pipeline()
        if self.source_size is None:
            return
        want = tuple(self.settings())
        self._restart = False
        if self._pipe is not None and self._pipe.settings != want:
            self._end_pipeline()
        if self._pipe is None:
            self._launch(want)

    def _launch(self, want: tuple) -> None:
        half, quality = want
        out = output_size(*self.source_size, half)
        command = pipeline_command(*out, quality, self.encoder)
        try:
            proc = self.spawn(command)
        except Exception as error:  # noqa: BLE001
            self._give_up(f"could not start GStreamer: {error}")
            return
        self._show, self._show_from = True, None      # nothing older in it
        self._pipe = _Pipeline(proc, self.source_size, out, want, self._picture)
        log.info("hardware pipeline started: %dx%d -> %dx%d, JPEG quality %d", *self.source_size, *out, quality)

    def _reap(self) -> None:
        pipe = self._pipe
        if pipe is not None and not pipe.alive():
            self._lost(pipe)

    def _lost(self, pipe: _Pipeline) -> None:
        """The pipeline died (or was ended for hanging)."""
        self._pipe = None
        pipe.stop()
        why = pipe.why()
        if not pipe.pictures:
            self._give_up(f"the hardware pipeline gave no picture ({why})")
            return
        now = time.monotonic()
        self._deaths = [t for t in self._deaths if now - t < DEATH_WINDOW] + [now]
        if len(self._deaths) >= DEATHS:
            self._give_up(f"the hardware pipeline stopped {len(self._deaths)} times in a minute ({why})")
            return
        log.warning("hardware pipeline stopped (%s), starting it again at the next keyframe", why)
        self.request_keyframe()

    def _give_up(self, why: str) -> None:
        log.warning("DJI live view: %s; using the software path", why)
        self.failed = why
        self._end_pipeline()
        self._set_path(PATH_SOFTWARE)
        self.request_keyframe()

    def _end_pipeline(self) -> None:
        pipe, self._pipe = self._pipe, None
        if pipe is not None:
            pipe.stop()

    def _picture(self, jpeg: bytes) -> None:
        if self.path != PATH_HARDWARE:
            self._set_path(PATH_HARDWARE)
        if not self._show:
            pipe, again = self._pipe, self._show_from
            if pipe is None or again is None or (pipe.pictures <= again[0] and time.monotonic() < again[1]):
                self.on_held()
                return
            self._show, self._show_from = True, None
        self.on_jpeg(jpeg)

    def _soft(self, data: bytes, first_packet: float, show: bool = True) -> None:
        if self._software is None:
            self._software = self._make_software()
            self._software.on_held = self.on_held
            self._software.start()
        self._software.feed(data, first_packet, show)
        if self.path != PATH_SOFTWARE:
            self._set_path(PATH_SOFTWARE)

    def _set_path(self, path: str) -> None:
        self.path = path
        try:
            self.on_path(path)
        except Exception:  # noqa: BLE001
            pass
