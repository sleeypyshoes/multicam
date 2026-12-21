"""Lost and out-of-order video packets of the DJI live view (camlink/damage.py): what is shown."""
import random
import threading
import time

import pytest
from PIL import ImageChops, ImageStat

av = pytest.importorskip("av")

from multicam.cameras.dji_osmo import Losses  # noqa: E402
from multicam.vendor.camlink import datalink  # noqa: E402
from multicam.vendor.camlink.damage import HEAL, HOLD_MAX, Damage, Reorder  # noqa: E402
from multicam.vendor.camlink.video import VideoDecoder  # noqa: E402
from multicam.vendor.camlink.watchdog import KEYFRAME_COOLDOWN, FeedWatchdog  # noqa: E402


# ----- the rules -----------------------------------------------------------------------------------
def test_held_until_a_keyframe():
    d = Damage()
    assert d.show(1.0) and not d.damaged
    d.lost(2.0)
    assert not d.show(2.1) and d.damaged
    assert d.show(2.5, keyframe=True) and not d.damaged and d.show(2.6)


def test_a_bad_link_is_shown_rather_than_frozen():
    d = Damage()
    for i in range(40):                      # a loss every 0.1 s: the first one counts, not the last
        d.lost(i / 10)
        assert d.show(i / 10) == (i / 10 >= HOLD_MAX)
    assert d.damaged                         # still, so a keyframe is still wanted


def test_a_gradually_refreshed_picture_heals():
    d = Damage(heals=True)
    d.lost(0.0)
    d.lost(0.2)
    assert not d.show(HEAL)
    assert d.show(0.2 + HEAL) and not d.damaged


def test_the_page_never_calls_a_held_picture_frozen():
    assert HOLD_MAX < 2.5                    # markFrozen() in app.js


# ----- order ---------------------------------------------------------------------------------------
def sent(n, start=0xFFC0):
    return [((start + i * 8) & 0xFFFF, i) for i in range(n)]


def run(packets, step=0.0001):
    r, out, now = Reorder(), [], 0.0
    for seq, i in packets:
        now += step
        out += r.add(seq, i, now)
    return r, out + r.due(now + 1)


def test_packets_in_order_never_wait():
    r = Reorder()
    assert [r.add(seq, i, 0.0) for seq, i in sent(50)] == [[i] for i in range(50)]      # over the 16-bit wrap


def test_swapped_and_doubled_packets_are_put_right():
    p = sent(20)
    p[5], p[6] = p[6], p[5]
    p.insert(12, p[10])
    r, out = run(p)
    assert out == list(range(20)) and r.saved == 1 and r.late == 1


def test_shuffled_within_a_few_packets():
    rnd = random.Random(1)
    p = sorted(sent(200), key=lambda x: x[1] + rnd.random() * 4)
    first = p.index(sent(1)[0])
    p.insert(0, p.pop(first))                # the first one sets where the numbering starts
    assert run(p)[1] == list(range(200))


def test_a_lost_packet_costs_only_a_moment():
    r = Reorder()
    p = sent(4)
    assert r.add(*p[0], 0.0) == [0]
    assert r.add(*p[2], 0.001) == [] and r.due(0.005) == []
    assert r.due(0.001 + Reorder.WAIT) == [2]
    assert r.add(*p[1], 0.02) == []          # too late now
    assert r.add(*p[3], 0.021) == [3]


def test_a_new_numbering_is_followed():
    r = Reorder()
    r.add(0, "a", 0.0)
    assert r.add(0x6000, "b", 0.1) == ["b"] and r.add(0x6008, "c", 0.1) == ["c"]


# ----- real video, cut into packets as the camera does ------------------------------------------------
def moving_video(n=60, size=(320, 192), key=(0,)):
    """H.264 with a bright block moving over a textured picture, keyframes only where `key` says."""
    enc = av.CodecContext.create("libx264", "w")
    enc.width, enc.height, enc.pix_fmt = *size, "yuv420p"
    from fractions import Fraction
    enc.time_base = Fraction(1, 30)
    enc.options = {"tune": "zerolatency", "preset": "ultrafast", "crf": "18",
                   "x264-params": "keyint=9999:scenecut=0:repeat-headers=1:sliced-threads=0:threads=1"}
    rnd, w, h = random.Random(3), *size
    back = bytearray(rnd.randrange(60, 120) for _ in range(w * h))
    units = []
    for i in range(n):
        y = bytearray(back)
        x = 4 + i * 4 % (w - 72)
        for row in range(40, 140):
            y[row * w + x:row * w + x + 64] = bytes([235]) * 64
        f = av.VideoFrame(w, h, "yuv420p")
        for p, (plane, data) in enumerate(zip(f.planes, (bytes(y), bytes([128]) * (w * h // 4), bytes([128]) * (w * h // 4)))):
            stride = plane.line_size
            wide = w if p == 0 else w // 2
            plane.update(b"".join(data[r * wide:(r + 1) * wide].ljust(stride, b"\0") for r in range(len(data) // wide)))
        f.pts = i
        f.pict_type = av.video.frame.PictureType.I if i in key else av.video.frame.PictureType.NONE
        units += [bytes(p) for p in enc.encode(f)]
    return units


def packets(units, mtu=400):
    """(sequence, group, data) as the Osmo Nano sends them, one list a picture."""
    out, seq = [], 0
    for n, unit in enumerate(units):
        data = datalink.PICTURE_MAGIC + len(unit).to_bytes(4, "little") + bytes((0x90,)) + bytes(7) + unit
        picture = []
        for at in range(0, len(data), mtu):
            picture.append((seq, n & 0xFF, data[at:at + mtu]))
            seq = (seq + 8) & 0xFFFF
        out.append(picture)
    return out


def test_a_smeared_picture_never_reaches_the_screen(monkeypatch):
    """The fault itself: a packet lost in the middle of a picture. Every picture shown must look like the
    one that was sent; the ones in between are held, and the keyframe the app asks for ends it."""
    units = moving_video(key=(0, 30))
    pics = packets(units)
    assert sum(len(p) > 1 for p in pics) > 40, "pictures must span packets for this to mean anything"

    clock = [0.0]
    monkeypatch.setattr(datalink.time, "monotonic", lambda: clock[0])
    handed = []
    frames = datalink._FrameAssembler(lambda data, first, show: handed.append((data, show)))
    losing = next(i for i in range(12, 29) if len(pics[i]) > 2)
    for n, picture in enumerate(pics):
        clock[0] = n / 30
        for k, packet in enumerate(picture):
            if n == losing and k == 1:
                continue
            frames.add(*packet, clock[0])
    monkeypatch.undo()
    assert frames.truncated == 1
    shows = [show for _, show in handed]
    assert shows == [True] * losing + [False] * (30 - losing) + [True] * 30

    # What each looks like, against the same video with nothing lost
    def pictures(feed):
        """Every decoded picture, by its place in `feed`."""
        codec, out = VideoDecoder._codec(), []
        for data, show in feed:
            out.append(([f.to_image().convert("L") for f in codec.decode(av.Packet(data))], show))
        return out

    good, got = pictures([(u, True) for u in units]), pictures(handed)
    off = [max((ImageStat.Stat(ImageChops.difference(a, b)).mean[0] for a, b in zip(g[0], w[0])), default=0.0) for g, w in zip(good, got)]
    assert max(o for o, (_, show) in zip(off, got) if show) < 0.5, "a damaged picture was shown"
    assert max(o for o, (_, show) in zip(off, got) if not show) > 2, "nothing was smeared: the test is too easy"


def test_the_software_decoder_decodes_held_pictures_without_showing_them():
    units = moving_video(20)
    shown, held, stop = [], [], threading.Event()
    dec = VideoDecoder(lambda frame, first: shown.append(frame), stop)
    dec.on_held = lambda: held.append(1)
    dec.start()
    try:
        for i, u in enumerate(units):
            assert dec.feed(u, 0.0, not 5 <= i < 10)
        end = time.monotonic() + 5
        while len(shown) + len(held) < 20 and time.monotonic() < end:
            time.sleep(0.01)
        assert (len(shown), len(held)) == (15, 5)
    finally:
        stop.set()


def test_a_dropped_picture_is_reported():
    dec = VideoDecoder(lambda *_: None, threading.Event())       # not started: nothing empties its queue
    assert all(dec.feed(b"x") for _ in range(90))
    assert dec.feed(b"x") is False and dec.dropped == 1


# ----- asking for a keyframe ----------------------------------------------------------------------------
def test_a_loss_soon_after_a_keyframe_request_is_not_forgotten():
    """It used to be: a second loss within the cooldown left the smear until yet another loss."""
    w = FeedWatchdog(3.0, 0.0)
    ask = lambda now, truncated, damaged: w.check(now, now, now, 0.0, truncated, damaged)  # noqa: E731
    assert ask(10.0, 1, True) == "keyframe"
    assert ask(10.5, 1, False) is None                       # it came
    assert ask(12.0, 2, True) is None                        # lost again, too soon to ask
    assert ask(12.3, 2, True) is None
    assert ask(10.1 + KEYFRAME_COOLDOWN, 2, True) == "keyframe"
    assert ask(17.0, 2, False) is None


def test_losses_say_where():
    seen = Losses()
    assert seen.text(0.0) is None
    seen.add(100.0, 0, lambda: 0, 0)
    assert seen.text(100.0) is None and not seen.to_log(100.0)
    seen.add(105.0, 3, lambda: 0, 0)
    assert seen.text(105.0) == "3 pictures in the last minute" and seen.to_log(105.0) and not seen.to_log(106.0)
    seen.add(110.0, 4, lambda: 12, 2)
    assert seen.text(110.0) == "4 pictures in the last minute, 12 packets while this computer was busy, 2 not decoded in time"
    seen.new_session()                                       # its counters start again
    seen.add(200.0, 0, lambda: 0, 2)
    assert seen.text(200.0) == "None in the last minute"
