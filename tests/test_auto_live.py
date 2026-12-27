"""Auto, for live switching: Multicam chooses the live camera by itself (autolive.py)."""

import random

import pytest
from aiohttp.test_utils import TestClient, TestServer

from multicam import autolive
from multicam.manager import CameraManager
from multicam.server import make_app


class Studio:
    """Three cameras and a clock that only goes on when it is told to."""

    def __init__(self, manager):
        self.m, self.s, self.auto, self.t = manager, manager.switcher, manager.switcher.auto, 1000.0
        self.auto._now = lambda: self.t
        self.auto.rand = random.Random(3)
        self.auto.turning_within = None
        self.cuts = []
        real = self.s._do_cut
        self.s._do_cut = lambda cam, countdown, source: (self.cuts.append((round(self.t - 1000, 1), cam.name, source)), real(cam, countdown, source))[1]

    def on(self, **k):
        """Live switching and Auto on. The steps are made by the test, not by the clock on the wall."""
        self.s.configure(on=True, auto=True, **k)
        self.auto.stop()

    def run(self, seconds, talk=None):
        """talk(t): whether somebody is speaking, told as the prompter does: on every change, and now and then."""
        for _ in range(round(seconds * 10)):
            self.t += 0.1
            if talk:
                self.auto.heard(talk(self.t - 1000))
            self.auto.step()

    def lengths(self, name):
        return [b[0] - a[0] for a, b in zip(self.cuts, self.cuts[1:], strict=False) if a[1] == name]


@pytest.fixture
async def studio(tmp_path):
    manager = CameraManager(tmp_path / "config.json")
    for name in ("Main", "Close", "Side"):
        cam = await manager.add({"driver": "simulated", "name": name})
        cam.state.connected = True
    yield Studio(manager)
    await manager.stop()


async def test_the_main_camera_longest_and_the_others_in_turn(studio):
    studio.on()
    studio.run(600)
    names = [c[1] for c in studio.cuts]
    assert len(names) > 40 and all(c[2] == "auto" for c in studio.cuts)
    assert all(n == "Main" for n in names[1::2]), "every other shot goes back to the main camera"
    assert names[0::2] == [("Close", "Side")[i % 2] for i in range(len(names[0::2]))], "the others take turns"
    main, other = studio.lengths("Main"), studio.lengths("Close") + studio.lengths("Side")
    assert min(main + other) >= autolive.SHORTEST and sum(main) / len(main) > sum(other) / len(other)
    assert len({round(x) for x in main}) > 4, "not all as long"


async def test_cuts_wait_for_a_pause(studio):
    studio.on()

    def talk(t):            # sentences of 6 seconds and a second of silence
        return t % 7 < 6
    studio.run(300, talk)
    assert len(studio.cuts) > 15 and all(not talk(t - 0.05) for t, *_ in studio.cuts)
    # somebody who never stops for breath: it doesn't wait for ever
    before = len(studio.cuts)
    studio.run(200, lambda t: True)
    assert len(studio.cuts) > before


async def test_nobody_listens_any_more(studio):
    studio.on()
    studio.auto.heard(True)
    studio.auto._want = 5
    studio.run(9)
    assert not studio.cuts, "somebody is speaking"
    studio.run(3)
    assert len(studio.cuts) == 1, "what was heard is too long ago"


async def test_quiet_for_says_when_it_began(studio):
    studio.auto.heard(False, quiet_for=2)
    assert studio.auto._pause() == pytest.approx(2)
    studio.t += 1
    studio.auto.heard(False)
    assert studio.auto._pause() == pytest.approx(3), "said again: it goes on"
    studio.auto.heard(True)
    assert studio.auto._pause() == 0


async def test_a_person_wins(studio):
    main, _close, side = studio.m.cameras
    studio.on()
    studio.run(3)
    studio.s.cut(side.id)
    studio.run(autolive.HELD - 0.2)
    assert studio.cuts == [(3.0, "Side", "page")], "it stays"
    studio.run(60)
    assert studio.cuts[1][1:] == ("Main", "auto"), "and then Auto goes on"
    # tapping the live one keeps it
    studio.s.cut(studio.s.live().id)
    n = len(studio.cuts)
    studio.run(autolive.HELD - 0.2)
    assert len(studio.cuts) == n


async def test_a_person_while_auto_counts_down(studio):
    main, close, side = studio.m.cameras
    studio.on(countdown=True, countdown_seconds=5)
    studio.auto._want = 3
    studio.run(4)
    assert studio.s.pending["camera_id"] == close.id and studio.s.pending["source"] == "auto"
    assert studio.s.cut(side.id, countdown=False) == "cut" and studio.s.live() is side, "theirs, not the one Auto was going to"
    studio.s.cut(main.id, countdown=False)
    studio.auto._want = 3
    studio.run(4)
    assert studio.s.pending
    assert studio.s.cut(step=1) == "cancelled" and studio.s.live() is main
    studio.run(autolive.HELD - 0.2)
    assert not studio.s.pending, "cancelled: what is live stays a while"


async def test_only_cameras_that_record_and_do_not_turn(studio):
    main, close, side = studio.m.cameras
    main.state.recording = side.state.recording = True
    studio.on()
    studio.run(120)
    assert {c[1] for c in studio.cuts} == {"Main", "Side"}, "Close isn't recording"
    asked = []
    studio.auto.turning_within = lambda seconds: asked.append(seconds) or {side.id}
    studio.cuts.clear()
    studio.run(120)
    assert [c[1] for c in studio.cuts] in ([], ["Main"]) and set(asked) == {autolive.SHORTEST}
    studio.s.configure(countdown=True, countdown_seconds=4)
    assert studio.auto._choices() == [main] and asked[-1] == 4 + autolive.SHORTEST, "nor by the time the countdown is over"


async def test_a_live_camera_that_drops_out(studio):
    main, close, side = studio.m.cameras
    studio.on(countdown=True, countdown_seconds=5)
    studio.run(1)
    main.state.connected = False
    studio.run(0.8)
    assert not studio.cuts, "it may be back at once"
    studio.run(1)
    assert studio.cuts and studio.cuts[0][1] == "Close", "with no countdown"
    close.state.connected = side.state.connected = False
    studio.run(60)
    assert len(studio.cuts) == 1, "nowhere to go"


async def test_off_means_off(studio):
    studio.s.configure(on=True)
    studio.run(120)
    assert not studio.cuts and studio.s.to_dict()["auto"] is False
    studio.s.configure(auto=True)
    assert studio.auto._task and studio.s.to_dict()["auto"] is True
    studio.auto._want = 0
    studio.s.configure(countdown=True)
    studio.run(1)
    assert studio.s.pending
    studio.s.configure(auto=False)
    assert studio.auto._task is None and not studio.s.pending, "its countdown goes with it"
    studio.s.configure(auto=True)
    studio.s.configure(on=False)
    assert studio.auto._task is None


async def test_over_http_and_kept(studio, tmp_path):
    async with TestClient(TestServer(make_app(studio.m))) as web:
        async def post(path, data):
            r = await web.post(path, json=data)
            return r.status, await r.json()
        assert (await post("/api/switcher", {"on": True, "auto": True}))[1]["switcher"]["auto"] is True
        assert await post("/api/speech", {"speaking": False, "quiet_for": 0.8}) == (200, {"ok": True, "auto": True})
        for bad in ({}, {"speaking": "no"}, {"speaking": False, "quiet_for": -1}, {"speaking": False, "quiet_for": "long"}, {"speaking": True, "quiet_for": True}):
            assert (await post("/api/speech", bad))[0] == 400
    again = CameraManager(tmp_path / "config.json")
    again.load()
    assert again.switcher.to_dict()["auto"] is True
