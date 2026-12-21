"""Pictures over /frames: at most as many a second as the viewer asks for, and never compressed."""
import asyncio
import time

import pytest

from multicam.cameras.base import FrameBuffer
from multicam.server import frame_gap, make_app
from test_freestyle import started, until


async def count(ws, seconds):
    n, end = 0, time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        try:
            await ws.receive_bytes(timeout=left)
            n += 1
        except asyncio.TimeoutError:
            break
    return n


async def test_a_viewer_sets_its_own_rate(aiohttp_client, tmp_path):
    mgr = await started(1, tmp_path)
    client = await aiohttp_client(make_app(mgr))
    cam = mgr.cameras[0]
    await until(lambda: cam.state.connected and cam.frames.latest, "pictures")
    async with client.ws_connect(f"/frames/{cam.id}?fps=4", compress=15) as slow, \
            client.ws_connect(f"/frames/{cam.id}", compress=15) as full:
        assert not slow.compress and not full.compress       # though the viewer offered to
        a, b = await asyncio.gather(count(slow, 1.5), count(full, 1.5))
        assert 4 <= a <= 8 < b, (a, b)
        await slow.send_str("fps=0")
        await full.send_str("fps=4")
        await full.send_str("fps=rubbish and more")           # not understood: all of them
        await full.send_str("fps=4")
        await asyncio.sleep(0.2)
        await count(full, 0.1)
        a, b = await asyncio.gather(count(slow, 1.5), count(full, 1.5))
        assert 4 <= b <= 8 < a, (a, b)


@pytest.mark.parametrize("asked, gap", [(None, 0), ("", 0), ("0", 0), ("-5", 0), ("nan", 0), ("x", 0), ("10", 0.1), ("0.5", 2)])
def test_what_a_viewer_may_ask(asked, gap):
    assert frame_gap(asked) == gap


async def test_waiting_for_a_picture():
    f = FrameBuffer()
    t = time.monotonic()
    assert await f.wait_next(0, timeout=0.05) == (0, None) and time.monotonic() - t < 1
    waiting = [asyncio.create_task(f.wait_next(0)) for _ in range(3)]
    gone = asyncio.create_task(f.wait_next(0))
    await asyncio.sleep(0)
    gone.cancel()
    await asyncio.sleep(0)
    await f.put(b"a")
    assert await asyncio.gather(*waiting) == [(1, b"a")] * 3
    assert await f.wait_next(0) == (1, b"a") and not f._waiting
