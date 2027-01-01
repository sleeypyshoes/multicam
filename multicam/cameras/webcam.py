"""A webcam of the computer Multicam runs on: the one built into a laptop, one on USB, or an HDMI capture stick.

Such a camera has no card and records nothing itself, so Multicam does: a film with its sound, in a folder per camera (``folder()``).
It is read through FFmpeg (PyAV), by DirectShow on Windows, AVFoundation on a Mac and Video4Linux on a Pi (webcam_linux.py). See docs/webcam.md.

Threads: ``Session`` reads and unpacks the pictures, ``_Pictures`` makes the live view of the newest, and a ``Film`` writes what is
recorded, with ``_Microphone`` reading the sound. A slow one never holds up another.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Iterator

from .. import suite
from . import device, webcam_linux
from .base import Camera, CameraError, extra_setting
from .preview import JPEG
from .runtime import storage_info

log = logging.getLogger(__name__)

SYSTEMS = {"win32": "dshow", "darwin": "avfoundation", "linux": "v4l2"}
NOTE = "webcams.json"            # in the suite's shared folder: where the films are, for the PiPrompter
LIKED = (1920, 1080)             # the largest picture a camera starts with
MOST_FPS = 60.0
FIRST_PICTURE = 12.0             # seconds a camera has to give its first picture
SILENT = 6.0                     # ... and to give another, before it counts as gone
LET_GO = 6.0                     # ... and the system to let go of it
JPEG_QUALITY = 80
WIDEST_VIEW = 1920
MIN_FREE = 2e9                   # bytes of disk below which nothing is started
STOP_FREE = 5e8                  # ... and below which a film is ended, whole
RATE = 48000
SLIP = 0.06                      # seconds the sound may be off before it is put right
SETTLE = 0.4                     # seconds of sound heard before its first moment is trusted
NO_SOUND = "No sound"
OWN_MIC = "Automatic"
UNFINISHED = ".part"

_logs = threading.Lock()         # FFmpeg says what a camera can do in its log, which is one for the whole program


# ----- what there is -----------------------------------------------------------------------------
def system() -> str:
    """FFmpeg's name for this computer's cameras, or "" where Multicam can't use them."""
    name = SYSTEMS.get(sys.platform, "")
    if not name or device.address():        # a phone has its own camera another way
        return ""
    try:
        import av
        return name if any(name in f.split(",") for f in av.formats_available) else ""
    except ImportError:
        return ""


@dataclass(frozen=True)
class Device:
    id: str         # what it is known by here, also after a restart
    name: str
    url: str        # what FFmpeg opens


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    fps: float

    @property
    def size(self) -> str:
        return f"{self.width} × {self.height}"


def _numbered(found: list[tuple[str, str, str]]) -> list[Device]:
    """(id, name, url) as devices. Two of the same name get a number, so that people can tell them apart."""
    seen: dict[str, int] = {}
    out = []
    for ident, name, url in found:
        seen[name] = n = seen.get(name, 0) + 1
        shown = name if n == 1 else f"{name} ({n})"
        out.append(Device(ident or shown, shown, url))
    return out


def devices() -> tuple[list[Device], list[Device]]:
    """The cameras and the microphones there are. Raises CameraError where the system won't say."""
    import av

    where = system()
    if not where:
        raise CameraError("Multicam can't use webcams on this device")
    if where == "v4l2":
        return _numbered(webcam_linux.cameras()), _numbered(webcam_linux.microphones())
    try:
        with _logs:
            found = [(d.name, d.description, d.media_types) for d in av.enumerate_input_devices(where)]
    except (av.FFmpegError, OSError) as exc:
        if where != "dshow":
            raise CameraError(f"The cameras couldn't be listed: {exc}") from exc
        # Windows with no microphone, or with nothing at all: FFmpeg then lists nothing, but still says in its log what there is
        found = parse_devices(_said("dummy", where, {"list_devices": "true"}))
    video, audio = [], []
    for name, description, kinds in found:
        if description.startswith("Capture screen"):      # a Mac's own screens
            continue
        if where == "dshow":
            # Some, such as OBS's own, don't say what they are. They are cameras unless they are among the sound devices
            if "video" in kinds or not {"audio", "video"} & {*kinds} and WINDOWS_SOUND not in name.upper():
                video.append((name, description, f"video={name}"))
            if "audio" in kinds:
                audio.append((name, description, f"audio={name}"))
        elif "video" in kinds:      # a Mac numbers them, anew each time: the name is what stays
            video.append(("", description, name))
        elif "audio" in kinds:
            audio.append(("", description, f":{name}"))
    return _numbered(video), _numbered(audio)


def _said(url: str, where: str, options: dict[str, str]) -> str:
    """What FFmpeg says in its log when asked to open something."""
    import av

    with _logs:
        before = av.logging.get_level()
        av.logging.set_level(av.logging.INFO)
        try:
            with av.logging.Capture() as said:
                try:
                    av.open(url, format=where, options=options).close()
                except (av.FFmpegError, OSError):
                    pass
        finally:
            av.logging.set_level(before)
    return "".join(message for _level, _name, message in said)


WINDOWS_SOUND = "{33D9A762-90C8-11D0-BD43-00A0C911CE86}"         # in the name of every device Windows lists for sound
WINDOWS_DEVICE = re.compile(r'"([^\n]*?)"\s*\(([a-z, ]+)\)\s*Alternative name "([^"\n]+)"')


def parse_devices(text: str) -> list[tuple[str, str, list[str]]]:
    """(name, what people call it, kinds) of each device in what FFmpeg lists on Windows."""
    return [(m[3], m[1], m[2].split(", ")) for m in WINDOWS_DEVICE.finditer(text)]


WINDOWS_MODE = re.compile(r"min s=(\d+)x(\d+) fps=([\d.]+) max s=(\d+)x(\d+) fps=([\d.]+)")
MAC_MODE = re.compile(r"(\d+)x(\d+)@\[([\d.]+) ([\d.]+)\]fps")


def parse_modes(text: str) -> list[Mode]:
    """The picture sizes and frame rates in what FFmpeg says of a camera, the largest first."""
    found = [(int(m[4]), int(m[5]), float(m[6])) for m in WINDOWS_MODE.finditer(text)]
    found += [(int(m[1]), int(m[2]), float(m[4])) for m in MAC_MODE.finditer(text)]
    out = {Mode(w, h, round(min(fps, MOST_FPS), 2)) for w, h, fps in found if w >= 320 and h >= 180 and fps >= 1}
    return sorted(out, key=lambda m: (-m.width * m.height, -m.fps))


_pixels: dict[tuple[str, Mode], str] = {}       # on Linux: how a camera sends its picture in each mode


def modes(camera: Device) -> list[Mode]:
    """What a camera can do. Empty if it doesn't say: it is then opened as it is."""
    where = system()
    if where == "v4l2":
        there = {Mode(w, h, round(fps, 2)): pixels for (w, h, fps), pixels in webcam_linux.modes(camera.url).items()
                 if w >= 320 and h >= 180 and 1 <= fps <= MOST_FPS + 0.01}
        _pixels.update({(camera.url, m): pixels for m, pixels in there.items()})
        return sorted(there, key=lambda m: (-m.width * m.height, -m.fps))
    ask = {"list_options": "true"} if where == "dshow" else {"video_size": "2x2", "framerate": "30"}     # a Mac lists them when asked for one it hasn't
    return parse_modes(_said(camera.url, where, ask))


def best(there: list[Mode], size: str = "", fps: str = "") -> Mode | None:
    """The mode to use: what was chosen, or else the largest up to LIKED that moves smoothly."""
    if not there:
        return None
    chosen = [m for m in there if m.size == size]
    if not chosen:
        smooth = [m for m in there if m.fps >= 24] or there
        first = next((m for m in smooth if m.width <= LIKED[0] and m.height <= LIKED[1]), smooth[-1])
        chosen = [m for m in there if m.size == first.size]
    asked = next((m for m in chosen if rate_words(m.fps) == fps), None)
    # 60 is only used when asked for: it is twice the work, and a webcam gets darker with it
    return asked or max(chosen, key=lambda m: (m.fps <= 30.5, m.fps))


def rate_words(fps: float) -> str:
    return f"{fps:.4g} fps"


def exact_rate(fps: float) -> Fraction:
    """A camera's 29.97 is really 30000/1001: written so, an editor takes the film as it is."""
    for whole in (24, 30, 60):
        if abs(fps - whole * 1000 / 1001) < 0.012:
            return Fraction(whole * 1000, 1001)
    return Fraction(max(1, round(fps)))


def microphone_for(camera: str, there: list[Device], any_other: bool = True) -> Device | None:
    """The microphone that belongs to a camera, by its name ("Microphone (HD Pro Webcam C920)"), or else the first one.
    Not ``any_other`` on a Pi: only one program can have a microphone there, and the first is the PiPrompter's."""
    plain = re.sub(r"[^a-z0-9]+", " ", re.sub(r" \(\d+\)$", "", camera).lower()).strip()
    named = [m for m in there if plain and plain in re.sub(r"[^a-z0-9]+", " ", m.name.lower())]
    return next(iter(named or (there if any_other else [])), None)


# ----- where the films go ---------------------------------------------------------------------------
def folder() -> Path:
    """The folder of every webcam's films."""
    if chosen := os.environ.get("MULTICAM_WEBCAM_CLIPS"):       # tests, and a second copy beside the real one
        return Path(chosen)
    return _videos() / "Multicam"


def _videos() -> Path:
    """The person's own folder for videos. OneDrive, or the person, may have moved Windows' one."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                return Path(os.path.expandvars(winreg.QueryValueEx(key, "My Video")[0]))
        except OSError:
            pass
    return Path.home() / ("Movies" if sys.platform == "darwin" else "Videos")


def safe_name(name: str) -> str:
    """A camera's name as a folder can have it, on every system."""
    out = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", name)
    out = re.sub(r"\s+", " ", out).strip(" .")[:60].strip(" .")
    return f"{out} camera".strip() if not out or re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", out) else out


def tell_the_suite(cam_id: str, name: str, where: Path) -> None:
    """Notes which folder is which camera's, so that the PiPrompter can put its films with their recordings."""
    path = suite.shared_folder() / NOTE
    try:
        said = json.loads(path.read_text(encoding="utf-8"))
        cameras = said["cameras"] if isinstance(said["cameras"], dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        cameras = {}
    entry = {"id": cam_id, "name": name, "folder": str(where)}
    if cameras.get(str(where)) == entry:
        return
    cameras[str(where)] = entry
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"cameras": cameras}, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        log.warning("couldn't note where the webcam films are: %s", exc)


def _free(where: Path) -> tuple[float, float]:
    """(free, whole) bytes of the disk a folder is, or will be, on."""
    while not where.exists() and where != where.parent:
        where = where.parent
    use = shutil.disk_usage(where)
    return use.free, use.total


# ----- time -----------------------------------------------------------------------------------------
class Clock:
    """A device's own times on this computer's clock (time.monotonic). What arrives was made before it arrived, and is sometimes
    held up: the least held up of the last while says how the two clocks lie."""

    def __init__(self, keep: float = 20.0) -> None:
        self.keep = keep
        self._offsets: deque[tuple[float, float]] = deque()

    def at(self, stamp: float | None, arrived: float, length: float = 0.0) -> float:
        """When something with this stamp began. ``length``: how long it lasts, all of which was over when it arrived."""
        if stamp is None:
            return arrived - length
        offset = arrived - length - stamp
        if self._offsets and abs(offset - self._offsets[-1][1]) > 2.0:
            self._offsets.clear()                       # the device began its times again
        while self._offsets and self._offsets[0][0] < arrived - self.keep:
            self._offsets.popleft()
        while self._offsets and self._offsets[-1][1] >= offset:     # kept rising, so the first is always the least
            self._offsets.pop()
        self._offsets.append((arrived, offset))
        return stamp + self._offsets[0][1]


def _packets(container: Any, over: Callable[[], bool]) -> Iterator[Any]:
    """What a device sends, until it stops or ``over`` says so."""
    import av

    while not over():
        try:
            for packet in container.demux():
                if over():
                    return
                if packet.size:
                    yield packet
            return
        except (BlockingIOError, av.error.BlockingIOError):     # a Mac: nothing new just now
            time.sleep(0.004)


# ----- recording ------------------------------------------------------------------------------------
PI_CHIP = "h264_v4l2m2m"            # the encoder in a Pi 4's chip. A Pi 5 has none
FILM = {"movflags": "+hybrid_fragmented+frag_keyframe", "flush_packets": "1"}      # whole after every second while it is written, and an ordinary film once it is closed


def encoder(width: int, height: int, fps: Fraction) -> tuple[str, dict[str, str], str]:
    """(FFmpeg's encoder, its options, the pixels it wants): H.264 by the system's own, or else what every FFmpeg has."""
    import av

    for name, options, pixels in (("h264_videotoolbox", {"allow_sw": "1", "realtime": "1"}, "nv12"),
                                  ("h264_mf", {"rate_control": "u_vbr", "scenario": "camera_record"}, "nv12"),
                                  (PI_CHIP, {}, "yuv420p"),       # given nv12, it reads the colour from the wrong place
                                  ("libx264", {"preset": "ultrafast" if sys.platform == "linux" else "veryfast"}, "yuv420p")):     # a Pi has little to spare
        if name in av.codecs_available and _works(name, options, pixels, width, height, fps):
            return name, options, pixels
    return "mjpeg", {}, "yuvj422p"


_working: dict[tuple, bool] = {}


def _works(name: str, options: dict[str, str], pixels: str, width: int, height: int, fps: Fraction) -> bool:
    """Whether an encoder starts here: a Windows without the Media Feature Pack has none behind the name."""
    import av

    key = (name, width, height, fps)
    if key not in _working:
        try:
            codec = av.CodecContext.create(name, "w")
            codec.width, codec.height, codec.pix_fmt = width, height, pixels
            codec.framerate, codec.time_base, codec.bit_rate = fps, 1 / fps, bit_rate(width, height, fps)
            codec.options = dict(options)
            codec.open()
            if name == PI_CHIP:
                del codec                   # it can only do so much at once
                _try_film(name, pixels, width, height, fps)
            _working[key] = True
        except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, there is another
            log.info("%s can't be used here: %s", name, exc)
            _working[key] = False
    return _working[key]


def _seen(frame: Any) -> list[Any]:
    return list(frame.reformat(format="yuv420p").planes)


def _try_film(name: str, pixels: str, width: int, height: int, fps: Fraction, count: int = 12) -> None:
    """Makes a short film, light above dark, and looks at it. The Pi's encoder can start and still make films that nothing opens."""
    import av

    frame = av.VideoFrame(width, height, "yuv420p")
    for plane, (above, below) in zip(frame.planes, ((180, 60), (90, 170), (170, 90))):
        half = plane.height // 2 * plane.line_size
        plane.update(bytes([above]) * half + bytes([below]) * (plane.buffer_size - half))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "try.mov"
        with av.open(str(path), "w", format="mov", options=FILM) as out:
            video = out.add_stream(name, rate=fps)
            video.width, video.height, video.pix_fmt, video.bit_rate = width, height, pixels, bit_rate(width, height, fps)
            video.codec_context.time_base, video.codec_context.max_b_frames = 1 / fps, 0
            for n in range(count):
                frame.pts, frame.time_base = n, 1 / fps
                out.mux(video.encode(frame))
            out.mux(video.encode(None))
        with av.open(str(path)) as made:
            seen = list(made.decode(video=0))
        if len(seen) != count or (seen[-1].width, seen[-1].height) != (width, height):
            raise ValueError(f"{len(seen)} of {count} pictures came back")
        for plane, wanted in zip(_seen(seen[-1]), ((180, 60), (90, 170), (170, 90))):
            data = bytes(plane)
            got = [data[plane.height * part // 4 * plane.line_size + plane.width // 2] for part in (1, 3)]
            if any(abs(a - b) > 12 for a, b in zip(got, wanted)):
                raise ValueError(f"its colours are wrong: {got} for {wanted}")


def bit_rate(width: int, height: int, fps: Fraction) -> int:
    """12 Mbit/s for 1080p at 30, and the same care for other sizes."""
    return int(min(60e6, max(3e6, 12e6 * (width * height / (1920 * 1080)) * (float(fps) / 30) ** 0.7)))


class Film:
    """One recording, written on a thread of its own as the pictures and the sound come in.

    A webcam's pictures don't come evenly (it slows down in the dark), and an editor wants them to. So the film has a steady rate, and
    each picture is shown from when it was taken: one that is late leaves the one before it on, and one too many is left out.
    """

    def __init__(self, path: Path, mode: Mode, sound: bool, began: float, ended: Callable[[str], None], alone: Any = None) -> None:
        self.path, self.rate, self.sound = path, exact_rate(mode.fps), sound
        self.began = began                      # time.monotonic of its first moment
        self.stop_at: float | None = None
        self.error = ""
        self.bytes = 0
        self._ended = ended
        self._alone = alone or threading.Lock()  # held while a picture is converted (Session.alone)
        self._in: queue.Queue[tuple[str, Any, float]] = queue.Queue()
        self._waiting = 0                       # pictures in the queue: a computer that can't keep up mustn't fill its memory
        self._late: Any = None                  # the last picture, as the encoder takes it
        self._next = 0                          # the film's next picture
        self._heard = 0                         # samples written
        self.left_out = 0
        self._thread = threading.Thread(target=self._write, name="webcam-film", daemon=True)
        self._thread.start()

    # what the other threads call
    def picture(self, frame: Any, at: float) -> None:
        if self.stop_at is not None and at > self.stop_at:
            return
        if self._waiting >= 45:
            self.left_out += 1
            return
        self._waiting += 1
        self._in.put(("picture", frame, at))

    def hear(self, frame: Any, at: float) -> None:
        if self._in.qsize() < 2000:
            self._in.put(("sound", frame, at))

    def stop(self, at: float) -> None:
        self.stop_at = at
        self._in.put(("stop", None, at))

    def finished(self, wait: float) -> bool:
        self._thread.join(wait)
        return not self._thread.is_alive()

    # the film's own thread
    def _write(self) -> None:
        part = self.path.with_name(self.path.name + UNFINISHED)
        if sys.platform == "linux":         # the script on the same Pi goes first, and so do the encoder's own threads
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 5)
        try:
            self._film(part)
            if self._next:
                ended = time.time() - (time.monotonic() - self.began) + self._next / float(self.rate)
                self.bytes = part.stat().st_size
                os.utime(part, (ended, ended))          # as a camera's card has it: written when it ended
                part.replace(self.path)
            else:
                part.unlink(missing_ok=True)
                self.error = self.error or "No picture came from the camera, so nothing was recorded"
        except Exception as exc:  # noqa: BLE001 - said to the person, whatever it is
            log.exception("the film %s ended early", self.path.name)
            full = isinstance(exc, OSError) and exc.errno == 28
            self.error = "This computer's disk is full, so the recording ended" if full else f"The recording ended: {exc}"
        if self.left_out:
            log.warning("%s: this computer was too slow for %d pictures", self.path.name, self.left_out)
        self._ended(self.error)

    def _film(self, part: Path) -> None:
        import av
        from av.audio.resampler import AudioResampler

        video = audio = None
        resampler = AudioResampler(format="s16", layout="stereo", rate=RATE)
        early: list[tuple[Any, float]] = []         # sound from before the first picture is there
        with av.open(str(part), "w", format="mov", options=FILM) as out:
            while True:
                what, frame, at = self._in.get()
                if what == "stop":
                    break
                if what == "picture":
                    self._waiting -= 1
                    if video is None:
                        video, self._pixels = self._start_video(out, frame)
                        audio = out.add_stream("pcm_s16le", rate=RATE, layout="stereo") if self.sound else None
                    self._show(out, video, frame, at)
                    for kept, when in early if audio else ():
                        self._sound(out, audio, resampler, kept, when)
                    early.clear()
                    if audio:       # a microphone that has gone quiet mustn't leave the film waiting
                        self._quiet(out, audio, int((self._next / float(self.rate) - 2) * RATE))
                elif audio is not None:
                    self._sound(out, audio, resampler, frame, at)
                else:
                    early.append((frame, at))
            if video is None:
                return
            last = max(1, round((self.stop_at - self.began) * float(self.rate))) if self.stop_at else self._next
            self._fill(out, video, last)
            for packet in video.encode(None):
                out.mux(packet)
            if audio:
                self._quiet(out, audio, int(self._next / float(self.rate) * RATE))

    def _start_video(self, out: Any, frame: Any) -> tuple[Any, str]:
        width, height = frame.width // 2 * 2, frame.height // 2 * 2
        name, options, pixels = encoder(width, height, self.rate)
        log.info("recording %s: %d x %d at %s, %s", self.path.name, width, height, self.rate, name)
        video = out.add_stream(name, rate=self.rate, options=dict(options))
        video.width, video.height, video.pix_fmt = width, height, pixels
        video.bit_rate = bit_rate(width, height, self.rate)
        code = video.codec_context
        code.time_base = 1 / self.rate
        code.gop_size = max(1, round(self.rate))
        if name == "mjpeg":
            video.bit_rate = 5 * video.bit_rate
        else:
            code.max_b_frames = 0
            code.color_range, code.colorspace, code.color_primaries, code.color_trc = 1, 1, 1, 1     # BT.709, as every HD film
        return video, pixels

    def _show(self, out: Any, video: Any, frame: Any, at: float) -> None:
        n = round((at - self.began) * float(self.rate))
        if n < self._next and self._next:
            return                          # its place is taken: the camera sent one too many
        with self._alone:
            ready = self._as_wanted(frame, video)
        if self._late is None:
            self._late = ready              # the film begins with the first there is
        self._fill(out, video, n)
        self._late = ready
        self._fill(out, video, max(n, 0) + 1)

    def _as_wanted(self, frame: Any, video: Any) -> Any:
        from av.video.reformatter import ColorRange, Colorspace

        full = frame.format.name.startswith("yuvj") or frame.color_range == ColorRange.JPEG
        mjpeg = self._pixels.startswith("yuvj")
        return frame.reformat(video.width, video.height, self._pixels, src_colorspace=Colorspace.ITU709 if frame.colorspace == 1 else Colorspace.ITU601,
                              dst_colorspace=Colorspace.ITU601 if mjpeg else Colorspace.ITU709,
                              src_color_range=ColorRange.JPEG if full else ColorRange.MPEG,
                              dst_color_range=ColorRange.JPEG if mjpeg else ColorRange.MPEG)

    def _fill(self, out: Any, video: Any, to: int) -> None:
        """The film up to its picture number ``to``, with the one that was on."""
        while self._next < to:
            self._late.pts, self._late.time_base = self._next, 1 / self.rate
            self._late.pict_type = 0
            for packet in video.encode(self._late):
                out.mux(packet)
            self._next += 1

    def _sound(self, out: Any, audio: Any, resampler: Any, frame: Any, at: float) -> None:
        frame.pts = None
        place = round((at - self.began) * RATE)
        for ready in resampler.resample(frame):
            data = bytes(ready.planes[0])[:ready.samples * 4]
            off = place - self._heard
            if off > SLIP * RATE:
                self._quiet(out, audio, place if self.stop_at is None else min(place, round((self.stop_at - self.began) * RATE)))
            elif off < -SLIP * RATE:
                data = data[-off * 4:]
            if self.stop_at is not None:
                data = data[:max(0, round((self.stop_at - self.began) * RATE) - self._heard) * 4]
            if data:
                self._samples(out, audio, data)
            place = self._heard

    def _quiet(self, out: Any, audio: Any, to: int) -> None:
        while self._heard < to:
            self._samples(out, audio, bytes(4 * min(RATE // 10, to - self._heard)))

    def _samples(self, out: Any, audio: Any, data: bytes) -> None:
        import av

        frame = av.AudioFrame(format="s16", layout="stereo", samples=len(data) // 4)
        frame.planes[0].update(data + bytes(frame.planes[0].buffer_size - len(data)))
        frame.sample_rate, frame.pts, frame.time_base = RATE, self._heard, Fraction(1, RATE)
        for packet in audio.encode(frame):
            out.mux(packet)
        self._heard += len(data) // 4


def finish_what_was_cut_short(where: Path) -> None:
    """A film that a power cut ended is whole up to its last second, but not laid out as editors like it: it is written again."""
    import av

    for part in sorted(where.glob(f"*.mov{UNFINISHED}")) if where.is_dir() else ():
        made, again = part.with_name(part.name.removesuffix(UNFINISHED)), part.with_name(part.name + ".again")
        try:
            ended = part.stat().st_mtime
            with av.open(str(part)) as source, av.open(str(again), "w", format="mov") as out:
                streams = {s.index: out.add_stream_from_template(s) for s in source.streams}
                for packet in source.demux():
                    if packet.dts is not None:
                        packet.stream = streams[packet.stream.index]
                        out.mux(packet)
            os.utime(again, (ended, ended))
            again.replace(made)
            part.unlink()
            log.info("%s was cut short, and is finished now", made.name)
        except (av.FFmpegError, OSError, ValueError) as exc:
            log.warning("%s was cut short and can't be read: it is left as it is (%s)", part.name, exc)
            again.unlink(missing_ok=True)


class _Microphone:
    """The sound for a film. It is open only while something is recorded."""

    def __init__(self, device: Device, film: Film, trouble: Callable[[str], None]) -> None:
        self.device, self.film, self.trouble = device, film, trouble
        self.over = threading.Event()
        threading.Thread(target=self._listen, name="webcam-sound", daemon=True).start()

    def _listen(self) -> None:
        import av

        try:
            with open_sound(self.device) as source:
                clock, first, held = Clock(), None, []
                for packet in _packets(source, self.over.is_set):
                    arrived = time.monotonic()
                    for frame in packet.decode():
                        if not isinstance(frame, av.AudioFrame) or not frame.samples:
                            continue
                        stamp = None if frame.pts is None else float(frame.pts * frame.time_base)
                        length = frame.samples / frame.sample_rate
                        at = clock.at(stamp, arrived, length)
                        first = first or arrived
                        if held is not None:        # what came first may have been held up
                            held.append((frame, stamp, arrived, length))
                            if arrived - first < SETTLE:
                                continue
                            for f, s, a, n in held:
                                self.film.hear(f, clock.at(s, a, n))
                            held = None
                            continue
                        self.film.hear(frame, at)
                for f, s, a, n in held or ():
                    self.film.hear(f, clock.at(s, a, n))
            if not self.over.is_set():
                self.trouble("The microphone stopped, so the rest of this recording has no sound")
        except Exception as exc:  # noqa: BLE001 - a film without sound is better than none
            log.warning("no sound from %s: %s", self.device.name, exc)
            if not self.over.is_set():
                self.trouble(f"No sound came from {self.device.name}, so this recording has none. Is Multicam allowed to use the microphone?")


# ----- the camera, open -----------------------------------------------------------------------------
def open_picture(device: Device, mode: Mode | None) -> Any:
    """The camera, in the mode asked for or the nearest it will do."""
    import av

    common = {"rtbufsize": "250000000"} if system() == "dshow" else {"pixel_format": "nv12"} if system() == "avfoundation" else {}
    if mode and (pixels := _pixels.get((device.url, mode))):
        common["input_format"] = pixels
    tries = [{"video_size": f"{mode.width}x{mode.height}", "framerate": f"{mode.fps:g}"},
             {"video_size": f"{mode.width}x{mode.height}"}] if mode else []
    problem: Exception | None = None
    for options in (*({**common, **t} for t in tries), {} if system() == "v4l2" else common):
        try:
            return av.open(device.url, format=system(), options=options)
        except (av.FFmpegError, OSError) as exc:
            problem = exc
    if system() == "v4l2":
        raise CameraError(f"{device.name} couldn't be opened. Something else may be using it, such as the PiPrompter. Only one can at a time") from problem
    raise CameraError(f"{device.name} couldn't be opened. Another program may be using it, or this computer's privacy settings "
                      f"may not let Multicam use the camera") from problem


def open_sound(device: Device) -> Any:
    import av

    return av.open(device.url, format="alsa" if system() == "v4l2" else system(), options={"audio_buffer_size": "50"} if system() == "dshow" else {})


class Session:
    """The camera while it is open: from connecting until it is let go."""

    def __init__(self, cam: "WebcamCamera", device: Device, mode: Mode | None) -> None:
        self.cam, self.device, self.mode = cam, device, mode
        self.over = threading.Event()
        self.closed = threading.Event()
        self.error = ""
        self.last_picture: float | None = None
        self.film: Film | None = None
        self.size: tuple[int, int] | None = None
        self.latest: Any = None         # the last picture
        self._newest: Any = None        # the same, until it is shown
        self._there = threading.Event()
        self.alone = threading.Lock()   # held while a picture is converted: PyAV changes the picture it converts for that moment, and the film and the live view have the same one
        for run, name in ((self._read, "read"), (self._view, "view")):
            threading.Thread(target=run, name=f"webcam-{name}-{cam.id}", daemon=True).start()

    def _read(self) -> None:
        try:
            with open_picture(self.device, self.mode) as source:
                clock = Clock()
                for packet in _packets(source, self.over.is_set):
                    arrived = time.monotonic()
                    try:
                        frames = packet.decode()
                    except Exception as exc:  # noqa: BLE001 - one damaged picture: the next is another
                        log.debug("a picture of %s couldn't be read: %s", self.device.name, exc)
                        continue
                    for frame in frames:
                        if not hasattr(frame, "width"):
                            continue
                        if self.last_picture is None and system() == "v4l2" and self.mode:      # the Pi's chip is tried now, not as a recording starts
                            threading.Thread(target=encoder, args=(frame.width // 2 * 2, frame.height // 2 * 2, exact_rate(self.mode.fps)), daemon=True).start()
                        at = clock.at(None if frame.pts is None else float(frame.pts * frame.time_base), arrived)
                        self.last_picture, self.size = arrived, (frame.width, frame.height)
                        film = self.film
                        if film is not None:
                            film.picture(frame, at)
                        self.latest = self._newest = frame
                        self._there.set()
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
        finally:
            self.closed.set()
            self._there.set()

    def _view(self) -> None:
        """The live view: always of the newest picture, so it never falls behind."""
        shown = 0.0
        while not self.closed.is_set() and not self.over.is_set():
            self._there.wait(1)
            self._there.clear()
            frame, self._newest = self._newest, None
            if frame is None:
                continue
            p = self.cam.preview
            now = time.monotonic()
            if p.fps_choice != "Camera max" and now - shown < 0.8 / float(p.fps_choice):
                continue
            shown = now
            scale = min(1.0, WIDEST_VIEW / frame.width) * (0.5 if p.half else 1)
            try:
                with self.alone:
                    image = frame.to_image(width=max(2, int(frame.width * scale) // 2 * 2), height=max(2, int(frame.height * scale) // 2 * 2))
                buf = io.BytesIO()
                image.save(buf, "JPEG", quality=JPEG.get(p.jpeg) or JPEG_QUALITY)
            except Exception as exc:  # noqa: BLE001 - never worth losing the camera for
                log.debug("a picture couldn't be shown: %s", exc)
                continue
            if not self.over.is_set():
                self.cam.show(self, buf.getvalue(), image.size)


# ----- the driver -----------------------------------------------------------------------------------
class WebcamCamera(Camera):
    driver = "webcam"
    driver_label = "Webcam or USB camera"
    _open: dict[str, "WebcamCamera"] = {}       # device id -> who has it: a camera can be opened once

    def __init__(self, cam_id: str, name: str, options: dict[str, Any] | None = None) -> None:
        super().__init__(cam_id, name, options)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: Session | None = None
        self._device: Device | None = None
        self._microphones: list[Device] = []
        self._modes: list[Mode] = []
        self._mode: Mode | None = None
        self._again = asyncio.Event()
        self._film: Film | None = None
        self._mic: _Microphone | None = None
        self.enable_preview("Work on this computer, and data to phones and tablets. What is recorded stays as it is.", throttle=False)

    # ----- connecting
    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        while True:
            self._again.clear()
            await self._stay()          # returns only to open the camera again, with other settings

    def _find(self) -> Device:
        cameras, self._microphones = devices()
        want, name = str(self.options.get("device") or ""), str(self.options.get("device_name") or "")
        found = next((d for d in cameras if d.id == want), None)
        if found is None and name:      # in another USB socket Windows calls it something else
            same = [d for d in cameras if d.name == name]
            found = same[0] if len(same) == 1 else None
        if found is None and not want:
            found = next((d for d in cameras if d.id not in WebcamCamera._open), None)
        if found is None:
            raise CameraError(f"{name or 'The camera'} isn't plugged in" if want or cameras else "No webcam was found on this computer")
        return found

    async def _stay(self) -> None:
        self.state.note = "Opening the camera"
        self.notify()
        device = await asyncio.to_thread(self._find)
        other = WebcamCamera._open.get(device.id)
        if other not in (None, self):
            raise CameraError(f"{device.name} is in use already, as {other.name}")
        WebcamCamera._open[device.id] = self
        session = None
        try:
            if (self.options.get("device"), self.options.get("device_name")) != (device.id, device.name):
                self.options.update(device=device.id, device_name=device.name)
                self._options_changed()
            self._device = device
            self._modes = await asyncio.to_thread(modes, device)
            self._mode = best(self._modes, str(self.options.get("size") or ""), str(self.options.get("rate") or ""))
            await asyncio.to_thread(self._tidy)
            session = self._session = Session(self, device, self._mode)
            await self._watch(session)
        finally:
            await self._let_go(session)
            WebcamCamera._open.pop(device.id, None)

    def _tidy(self) -> None:
        where = self.films()
        tell_the_suite(self.id, self.name, where)
        finish_what_was_cut_short(where)

    async def _watch(self, session: Session) -> None:
        began, looked = time.monotonic(), 0.0
        while not session.closed.is_set():
            if self._again.is_set():
                return
            now, last = time.monotonic(), session.last_picture
            if last is None and now - began > FIRST_PICTURE:
                raise CameraError(f"No picture comes from {session.device.name}. Close other programs that use it, and check that this "
                                  f"computer's privacy settings let Multicam use the camera")
            if last is not None and now - last > SILENT:
                raise CameraError(f"{session.device.name} has stopped sending its picture")
            if last is not None and not self.state.connected:
                self._connected(session)
            if self.state.connected and now - looked > 10:
                looked = now
                await self._look_at_the_disk()
            await asyncio.sleep(0.1)
        raise CameraError(session.error or f"{session.device.name} was unplugged, or its picture stopped")

    def _connected(self, session: Session) -> None:
        self.state.connected, self.state.connecting, self.state.note = True, False, None
        self.state.model = session.device.name
        self.state.width, self.state.height = session.size or (None, None)
        self.rolling.known = True
        self.rolling.said(False)
        self._refresh()
        self.notify()

    async def _let_go(self, session: Session | None) -> None:
        """Ends a recording that is still going, and waits for the system to have the camera back: opened too soon, it refuses."""
        film, self._film = self._film, None
        if self._mic:
            self._mic.over.set()
            self._mic = None
        if session:
            session.over.set()
            session.film = None
        self._session = None
        waits = []
        if film:
            film.stop(time.monotonic())
            self.rolling.said(False)
            waits.append(asyncio.to_thread(film.finished, 20))
        if session:
            waits.append(asyncio.to_thread(session.closed.wait, LET_GO))
        if waits:
            await asyncio.shield(asyncio.gather(*waits))

    def show(self, session: Session, jpeg: bytes, size: tuple[int, int]) -> None:
        """A picture for the screens, from the session's thread."""
        def put() -> None:
            if session is self._session:
                self.preview.sent(jpeg, size)
                asyncio.ensure_future(self.frames.put(jpeg))
        try:
            self._loop.call_soon_threadsafe(put)
        except RuntimeError:
            pass        # Multicam is closing

    # ----- settings
    def _refresh(self) -> None:
        sizes = list(dict.fromkeys(m.size for m in self._modes))
        w, h = self.state.width, self.state.height
        now = f"{w} × {h}" if w else ""
        rate = self._mode.fps if self._mode else 30.0
        self.state.settings = {"resolution": now, "frame_rate": rate_words(rate)} if now else {}
        self.state.options = {"resolution": sizes, "frame_rate": list(dict.fromkeys(rate_words(m.fps) for m in self._modes if m.size == now))} if self._modes else {}
        mics = [OWN_MIC, *(m.name for m in self._microphones), NO_SOUND]
        chosen = str(self.options.get("sound") or OWN_MIC)
        rolling = self._film is not None
        mine = [extra_setting("sound", "Sound from", "Movie", "choice", value=chosen, options=mics if chosen in mics else [*mics, chosen],
                              readonly=rolling, hint="Stop recording to change it" if rolling else self._sound_hint(chosen)),
                extra_setting("films", "Saved in", "Movie", "text", value=str(self.films()), readonly=True)]
        self.state.extra = mine + [e for e in self.state.extra if e.get("group") == "Preview"]

    def _sound_hint(self, chosen: str) -> str:
        mic = self._microphone()
        if chosen == OWN_MIC:
            return f"Now {mic.name}" if mic else "This camera has no microphone of its own" if self._microphones else "No microphone was found"
        return "" if mic or chosen == NO_SOUND else "It isn't plugged in"

    def _microphone(self) -> Device | None:
        chosen = str(self.options.get("sound") or OWN_MIC)
        if chosen == OWN_MIC:
            return microphone_for(self._device.name if self._device else "", self._microphones, system() != "v4l2")
        return next((m for m in self._microphones if m.name == chosen), None)

    async def set_setting(self, key: str, value: str) -> str | None:
        if not self.state.connected:
            raise CameraError("Camera not connected")
        if self._film is not None:
            raise CameraError("Stop recording first")
        if key == "sound":
            entry = self.state.get_extra("sound")
            if value not in (entry or {}).get("options", ()):
                raise CameraError(f"{value} isn't a microphone here")
            self.options["sound"] = value
        elif key in ("resolution", "frame_rate"):
            if value not in self.state.options.get(key, ()):
                raise CameraError(f"{value} isn't something this camera can do")
            if self.state.settings.get(key) == value:
                return None
            self.options["size" if key == "resolution" else "rate"] = value
            if key == "resolution":
                self.options.pop("rate", None)
            self.state.connected, self.state.connecting = False, True       # the picture is away for a moment
            self._again.set()
        else:
            raise CameraError("A webcam can't change that here")
        self._options_changed()
        self._refresh()
        self.notify()
        return None

    # ----- recording
    def films(self) -> Path:
        return folder() / safe_name(self.name)

    def _new_film(self) -> Path:
        where = self.films()
        where.mkdir(parents=True, exist_ok=True)
        tell_the_suite(self.id, self.name, where)
        base = f"{where.name} {datetime.now():%Y-%m-%d %H-%M-%S}"
        for n in range(1, 1000):
            path = where / (f"{base}.mov" if n == 1 else f"{base} ({n}).mov")
            if not path.exists() and not path.with_name(path.name + UNFINISHED).exists():
                return path
        raise CameraError("There is no room for another film in its folder")

    async def set_recording(self, recording: bool) -> None:
        if recording:
            await self._start_film()
        else:
            await self._stop_film()

    async def _start_film(self) -> None:
        session = self._session
        if not self.state.connected or session is None:
            raise CameraError("Camera not connected")
        if self._film is not None:
            return
        try:
            if (await asyncio.to_thread(_free, self.films()))[0] < MIN_FREE:
                raise CameraError("This computer's disk is nearly full, so nothing was recorded")
            path = await asyncio.to_thread(self._new_film)
        except OSError as exc:
            raise CameraError(f"The recording can't be saved in {self.films()}: {exc.strerror or exc}") from exc
        if self._film is not None or session is not self._session:
            return
        mic, w, h = self._microphone(), *(session.size or (1920, 1080))
        mode = Mode(w, h, self._mode.fps if self._mode else 30.0)
        film = Film(path, mode, mic is not None, time.monotonic(), lambda error: self._from_thread(self._film_over, film, error), session.alone)
        if session.latest is not None:      # what is on the screen as it is pressed: the film begins there
            film.picture(session.latest, film.began)
        self._film = session.film = film
        self._mic = _Microphone(mic, film, lambda words: self._from_thread(self._say, words)) if mic else None
        self.rolling.told(True)
        self._refresh()
        self.notify()

    async def _stop_film(self) -> None:
        film, self._film = self._film, None
        if film is None:
            self.rolling.told(False)
            self.notify()
            return
        end = time.monotonic()
        film.stop_at = end
        await asyncio.sleep(0.25)       # what was seen and heard up to now is still on its way
        if self._session:
            self._session.film = None
        if self._mic:
            self._mic.over.set()
            self._mic = None
        film.stop(end)
        await asyncio.to_thread(film.finished, 30)
        self.rolling.told(False)
        self._refresh()
        self.notify()
        if film.error:
            raise CameraError(film.error)

    def _from_thread(self, do: Callable[..., None], *args: Any) -> None:
        try:
            self._loop.call_soon_threadsafe(do, *args)
        except RuntimeError:
            pass

    def _film_over(self, film: Film, error: str) -> None:
        """A film that ended by itself: the disk is full, or its encoder gave up."""
        if film is not self._film:
            return
        self._film = None
        if self._session:
            self._session.film = None
        if self._mic:
            self._mic.over.set()
            self._mic = None
        self.rolling.said(False)
        self._say(error)

    def _say(self, words: str) -> None:
        if self.on_words:
            self.on_words(self, words)
        log.warning("%s: %s", self.name, words)
        self._refresh()
        self.notify()

    async def _look_at_the_disk(self) -> None:
        try:
            free, whole = await asyncio.to_thread(_free, self.films())
        except OSError:
            return
        w, h = self.state.width or 1920, self.state.height or 1080
        rate = bit_rate(w, h, exact_rate(self._mode.fps if self._mode else 30)) / 1e6 + 1.6
        self.state.storage = storage_info(free_bytes=max(0.0, free - STOP_FREE), total_bytes=whole, bitrate_mbps=rate)
        self.notify()
        if self._film is not None and free < STOP_FREE:
            try:
                await self._stop_film()
            except CameraError:
                pass
            self._say("This computer's disk is full, so the recording ended")


def find() -> list[dict[str, Any]]:
    """The cameras to choose from, for the "Add camera" screen: {device, name, used (as which camera, if it is on)}."""
    cameras, _mics = devices()
    return [{"device": d.id, "name": d.name, "used": WebcamCamera._open[d.id].name if d.id in WebcamCamera._open else ""} for d in cameras]
