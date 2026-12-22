"""The pictures a second shown for a camera (base.FrameBuffer.fps)."""
import multicam.cameras.base as base


async def fed(monkeypatch, times, now):
    clock = [0.0]
    monkeypatch.setattr(base.time, "monotonic", lambda: clock[0])
    frames = base.FrameBuffer()
    for t in times:
        clock[0] = t
        await frames.put(b"jpeg")
    clock[0] = now
    return frames


async def test_a_steady_camera(monkeypatch):
    frames = await fed(monkeypatch, [100 + i / 15 for i in range(150)], 110)
    assert 14.5 < frames.fps() < 15.5


async def test_right_after_it_starts(monkeypatch):
    frames = await fed(monkeypatch, [100 + i / 15 for i in range(15)], 101)
    assert 14.5 < frames.fps() < 15.5


async def test_pictures_that_waited_are_not_a_faster_camera(monkeypatch):
    # 15 a second, 1.4 s without any, then the 21 that waited within 0.1 s (this showed as 47 and more)
    before = [100 + i / 15 for i in range(75)]
    burst = [106.4 + i * 0.005 for i in range(21)]
    frames = await fed(monkeypatch, before + burst, 106.5)
    assert frames.fps() < 16


async def test_a_camera_that_stopped_sending_goes_to_nothing(monkeypatch):
    frames = await fed(monkeypatch, [100 + i / 15 for i in range(150)], 120)
    assert frames.fps() == 0
