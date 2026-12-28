"""The Pi 4 hardware picture path (hwdecode): when it is chosen, the JPEG stream parser, and falling
back to software. GStreamer is stood in for by a fake process, so these run anywhere."""
import io
import queue
import random
import threading
import time

import pytest

from multicam.cameras import hwdecode
from multicam.cameras.hwdecode import HardwareDecoder, JpegSplitter, find_encoder, pipeline_command

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

SPS = b"\x00\x00\x00\x01\x67\x64\x00\x1f\xac\xd9\x40\x50\x05\xbb"
SPS_1080 = b"\x00\x00\x00\x01\x67\x64\x00\x28\xac\xd9\x40\x78\x02\x27"
KEY = SPS + b"\x00\x00\x00\x01\x68\xeb\xe3\xcb\x22\xc0" + b"\x00\x00\x00\x01\x65\x88\x84" + bytes(200)
DELTA = b"\x00\x00\x00\x01\x41\x9a\x02" + bytes(50)
HEVC_KEY = b"\x00\x00\x00\x01\x40\x01\x0c\x01" + b"\x00\x00\x00\x01\x42\x01\x01" + b"\x00\x00\x00\x01\x26\x01" + bytes(80)


def jpeg(size=(64, 48), colour=(200, 30, 30), **save):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "JPEG", **save)
    return out.getvalue()


# ----- path selection ---------------------------------------------------------------------------
def selection(platform="linux", devices=hwdecode.DEVICES, tools=("gst-launch-1.0", "gst-inspect-1.0"),
              elements=hwdecode.ELEMENTS + hwdecode.ENCODERS):
    return find_encoder(platform, exists=lambda d: d in devices, which=lambda t: t if t in tools else None,
                        element=lambda e: e in elements)


def test_hardware_is_used_when_everything_is_there():
    assert selection() == ("v4l2video31jpegenc", "")
    # only the generic JPEG encoder: still hardware (it just ignores the quality)
    assert selection(elements=hwdecode.ELEMENTS + ("v4l2jpegenc",)) == ("v4l2jpegenc", "")


@pytest.mark.parametrize("missing", hwdecode.DEVICES)
def test_one_missing_device_means_software(missing):
    encoder, why = selection(devices=[d for d in hwdecode.DEVICES if d != missing])
    assert encoder is None and missing in why


def test_software_elsewhere():
    assert selection(platform="win32")[0] is None
    assert selection(platform="darwin")[0] is None
    assert selection(tools=())[0] is None                                   # no GStreamer
    assert selection(tools=("gst-launch-1.0",))[0] is None
    encoder, why = selection(elements=("h264parse", "v4l2convert", "v4l2video31jpegenc"))
    assert encoder is None and "v4l2h264dec" in why
    assert selection(elements=hwdecode.ELEMENTS)[0] is None                 # no JPEG encoder


def test_pipeline_command():
    cmd = pipeline_command(640, 360, 85)
    text = " ".join(cmd)
    assert cmd[:2] == ["gst-launch-1.0", "-q"] and "fdsrc fd=0 ! h264parse ! v4l2h264dec" in text
    assert "video/x-raw,width=640,height=360" in cmd and "extra-controls=c,compression_quality=85" in cmd
    assert cmd[-3:] == ["fdsink", "fd=1", "sync=false"]
    assert not any("compression_quality" in c for c in pipeline_command(640, 360, 85, "v4l2jpegenc"))
    assert hwdecode.output_size(1280, 720, False) == (1280, 720)
    assert hwdecode.output_size(1280, 720, True) == (640, 360)
    assert hwdecode.output_size(1366, 770, True) == (682, 384)


def test_sps_is_found_in_a_keyframe_only():
    assert hwdecode.sps_of(KEY) == SPS[4:]
    assert hwdecode.sps_of(DELTA) is None


# ----- the JPEG stream ----------------------------------------------------------------------------
def test_jpegs_are_cut_from_any_chunking():
    pictures = [jpeg(colour=(i * 40, 90, 200 - i * 30), quality=50 + i * 10) for i in range(5)]
    # a stray end marker inside a header segment must not end the picture early
    pictures.append(jpeg(comment=b"looks like an end: \xff\xd9 but isn't"))
    stream = b"Setting pipeline to PLAYING\n" + b"".join(pictures)
    for chunk in (1, 7, 4096, len(stream)):
        splitter, out = JpegSplitter(), []
        for i in range(0, len(stream), chunk):
            out += splitter.feed(stream[i:i + chunk])
        assert out == pictures
    rng = random.Random(4)
    splitter, out, i = JpegSplitter(), [], 0
    while i < len(stream):
        step = rng.randint(1, 3000)
        out += splitter.feed(stream[i:i + step])
        i += step
    assert out == pictures
    for p in out:
        Image.open(io.BytesIO(p)).load()


def test_a_broken_picture_is_skipped():
    good = jpeg()
    splitter = JpegSplitter()
    assert splitter.feed(b"\xff\xd8\x12\x34" + good) == [good]
    assert splitter.feed(b"junk" * 10) == [] and splitter.feed(good) == [good]


# ----- the decoder, with a fake GStreamer ---------------------------------------------------------
class FakeOut:
    def __init__(self):
        self.q = queue.Queue()

    def read1(self, n):
        return self.q.get()


class FakeIn:
    def __init__(self, proc):
        self.proc = proc

    def write(self, data):
        p = self.proc
        if p.code is not None:
            raise BrokenPipeError
        p.got.append(data)
        if p.mode == "exit":
            p.die(1)
            raise BrokenPipeError
        if p.mode == "ok" or (p.mode == "dies" and len(p.got) <= p.after):
            p.stdout.q.put(jpeg(p.size))
        elif p.mode == "dies":
            p.die(1)

    def flush(self):
        pass

    def close(self):
        self.proc.die(0)


class FakeProc:
    def __init__(self, command, mode="ok", after=3):
        self.command, self.mode, self.after = command, mode, after
        caps = next(c for c in command if c.startswith("video/x-raw"))
        self.size = tuple(int(part.split("=")[1]) for part in caps.split(",")[1:3])
        self.got, self.code = [], None
        self.stdout, self.stdin, self.stderr = FakeOut(), FakeIn(self), None

    def die(self, code):
        if self.code is None:
            self.code = code
            self.stdout.q.put(b"")

    def poll(self):
        return self.code

    def kill(self):
        self.die(-9)

    def wait(self, timeout=None):
        return self.code


class FakeSoftware:
    def __init__(self):
        self.fed, self.started, self.resets = [], False, 0

    def start(self):
        self.started = True

    def feed(self, data, first_packet=0.0, show=True):
        self.fed.append(data)

    def reset(self):
        self.resets += 1


class Rig:
    def __init__(self, modes=("ok",), spawn_error=None, half=False, quality=70):
        self.jpegs, self.paths, self.procs, self.keyframes = [], [], [], 0
        self.software = FakeSoftware()
        self.modes = list(modes)
        self.spawn_error = spawn_error
        self.want = (half, quality)
        self.stop = threading.Event()
        self.dec = HardwareDecoder(self.jpegs.append, lambda: self.software, self.stop, lambda: self.want,
                                   request_keyframe=self._key, on_path=self.paths.append, spawn=self._spawn,
                                   probe=lambda unit: (1920, 1080) if SPS_1080 in unit else (1280, 720))
        self.dec.start()

    def _key(self):
        self.keyframes += 1

    def _spawn(self, command):
        if self.spawn_error:
            raise self.spawn_error
        mode = self.modes.pop(0) if len(self.modes) > 1 else self.modes[0]
        proc = FakeProc(command, *mode) if isinstance(mode, tuple) else FakeProc(command, mode)
        self.procs.append(proc)
        return proc

    def play(self, units, gap=0.005):
        for unit in units:
            self.dec.feed(unit)
            time.sleep(gap)

    def close(self):
        self.stop.set()
        self.dec.join(2)


def wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def test_h264_goes_through_the_pipeline():
    rig = Rig(half=True, quality=85)
    try:
        rig.play([DELTA, DELTA])                      # before any keyframe: nothing to start on
        assert rig.procs == []
        rig.play([KEY] + [DELTA] * 5)
        wait(lambda: len(rig.jpegs) == 6)
        proc = rig.procs[0]
        assert proc.got[0] == KEY and "video/x-raw,width=640,height=360" in proc.command
        assert "extra-controls=c,compression_quality=85" in proc.command
        assert rig.dec.path == hwdecode.PATH_HARDWARE and rig.software.fed == [] and rig.dec.failed is None
        assert rig.dec.source_size == (1280, 720)
    finally:
        rig.close()
    assert rig.procs[0].code is not None             # the child is ended with the camera


def test_new_preview_settings_restart_the_pipeline_at_a_keyframe():
    rig = Rig()
    try:
        rig.play([KEY, DELTA])
        wait(lambda: len(rig.jpegs) == 2)
        rig.want = (True, 55)
        rig.play([DELTA])
        wait(lambda: rig.keyframes == 1)              # a keyframe is asked for
        assert len(rig.procs) == 1
        rig.play([KEY, DELTA])
        wait(lambda: len(rig.procs) == 2 and len(rig.jpegs) == 5)
        assert "video/x-raw,width=640,height=360" in rig.procs[1].command
        assert rig.procs[0].code is not None and rig.dec.failed is None
        # the camera's stream changes size: started again at the new size
        rig.play([SPS_1080 + KEY[len(SPS):], DELTA])
        wait(lambda: len(rig.procs) == 3)
        assert "video/x-raw,width=960,height=540" in rig.procs[2].command
    finally:
        rig.close()


@pytest.mark.parametrize("trouble", ["exit", "spawn", "silent"])
def test_a_pipeline_that_never_gives_a_picture_falls_back_to_software(trouble, monkeypatch):
    monkeypatch.setattr(hwdecode, "FIRST_PICTURE", 0.3)
    rig = Rig(modes=(trouble,), spawn_error=FileNotFoundError("gst-launch-1.0") if trouble == "spawn" else None)
    try:
        rig.play([KEY] + [DELTA] * 3)
        if trouble == "silent":
            time.sleep(0.5)
            rig.play([DELTA] * 3)                     # the hung pipeline is ended as video goes on
        rig.play([KEY, DELTA])
        wait(lambda: rig.dec.failed is not None and KEY in rig.software.fed)
        assert rig.paths[-1] == hwdecode.PATH_SOFTWARE and rig.software.started
        assert rig.keyframes >= 1 and rig.jpegs == []
        assert len(rig.procs) <= 1                    # never tried again for this camera
        fed = len(rig.software.fed)
        rig.play([DELTA, DELTA])
        wait(lambda: len(rig.software.fed) == fed + 2)
    finally:
        rig.close()


def test_a_pause_in_the_video_is_not_a_hung_pipeline(monkeypatch):
    # Wi-Fi trouble: the camera's stream stops. The pipeline has nothing to answer, so it is kept
    # (it used to be ended, and after a few of those the camera was put on software for good).
    monkeypatch.setattr(hwdecode, "FIRST_PICTURE", 0.3)
    monkeypatch.setattr(hwdecode, "STALL", 0.3)
    monkeypatch.setattr(hwdecode, "GAP", 0.2, raising=False)
    rig = Rig()
    try:
        rig.play([KEY, DELTA])
        wait(lambda: len(rig.jpegs) == 2)
        time.sleep(0.8)                               # no video for longer than STALL
        rig.play([DELTA, DELTA])
        wait(lambda: len(rig.jpegs) == 4)
        assert len(rig.procs) == 1 and rig.procs[0].code is None and rig.dec.failed is None
    finally:
        rig.close()
    rig = Rig(modes=("silent",))                      # the stream stops right after a keyframe
    try:
        rig.play([KEY])
        time.sleep(0.8)
        assert len(rig.procs) == 1 and rig.procs[0].code is None and rig.dec.failed is None
        rig.play([DELTA])                             # after a pause the count starts again
        time.sleep(0.1)
        rig.play([DELTA])
        assert rig.procs[0].code is None and rig.dec.failed is None
    finally:
        rig.close()


def test_a_pipeline_that_dies_after_working_is_restarted_then_given_up():
    rig = Rig(modes=[("dies", 3)] * 4)
    try:
        for _ in range(2):
            rig.play([KEY] + [DELTA] * 4)
            rig.play([DELTA])
        wait(lambda: len(rig.procs) == 2)
        assert rig.dec.failed is None and rig.keyframes >= 1 and len(rig.jpegs) >= 6
        rig.play([KEY] + [DELTA] * 4)                 # the third loss within a minute: software
        wait(lambda: rig.dec.failed is not None)
        rig.play([KEY])
        wait(lambda: KEY in rig.software.fed)
        assert rig.dec.path == hwdecode.PATH_SOFTWARE
    finally:
        rig.close()


def test_h265_keeps_the_software_path():
    rig = Rig()
    try:
        rig.play([HEVC_KEY, DELTA, DELTA])
        wait(lambda: len(rig.software.fed) == 3)
        assert rig.procs == [] and rig.dec.path == hwdecode.PATH_SOFTWARE and rig.dec.failed is None
        rig.dec.reset()
        rig.play([KEY, DELTA])                        # an H.264 stream after it goes to the hardware again
        wait(lambda: len(rig.jpegs) == 2)
        assert rig.software.resets == 1 and rig.dec.path == hwdecode.PATH_HARDWARE
    finally:
        rig.close()


def test_damaged_video_is_decoded_but_not_shown():
    """A lost packet: the pipeline still gets the video, the pictures are held until a good keyframe's."""
    rig = Rig()
    held = []
    rig.dec.on_held = lambda: held.append(1)
    try:
        rig.play([KEY] + [DELTA] * 3)
        wait(lambda: len(rig.jpegs) == 4)
        for _ in range(5):
            rig.dec.feed(DELTA, 0.0, False)
        wait(lambda: len(held) == 5)
        assert len(rig.jpegs) == 4 and len(rig.procs[0].got) == 9
        rig.play([KEY, DELTA])
        wait(lambda: len(rig.jpegs) == 6)
        assert len(rig.procs) == 1                    # the same pipeline all along
    finally:
        rig.close()


def test_pictures_still_in_the_pipeline_are_not_taken_for_the_keyframes():
    """JPEGs come out later than their video goes in: the ones before the keyframe's are still damaged."""
    rig = Rig(modes=("late",))
    held = []
    rig.dec.on_held = lambda: held.append(1)
    try:
        rig.dec.feed(KEY)
        for _ in range(3):
            rig.dec.feed(DELTA, 0.0, False)
        rig.dec.feed(KEY)
        wait(lambda: rig.procs and len(rig.procs[0].got) == 5)
        out = rig.procs[0].stdout.q
        for _ in range(4):
            out.put(jpeg())
        wait(lambda: len(held) == 4)
        assert rig.jpegs == []
        out.put(jpeg())
        wait(lambda: len(rig.jpegs) == 1)
    finally:
        rig.close()
