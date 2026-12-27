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


async def test_the_main_camera_longest_and_no_strict_turns(studio):
    studio.on()
    studio.run(1200)
    names = [c[1] for c in studio.cuts]
    assert len(names) > 60 and all(c[2] == "auto" for c in studio.cuts)
    others = [n for n in names if n != "Main"]
    assert 0.3 < others.count("Close") / len(others) < 0.7
    assert any(a == b for a, b in zip(others, others[1:], strict=False)), "drawn, not in turns"
    main, other = studio.lengths("Main"), studio.lengths("Close") + studio.lengths("Side")
    assert min(main + other) >= autolive.PACES["normal"][2] - 0.01 and sum(main) / len(main) > sum(other) / len(other)
    assert len({round(x) for x in main}) > 4, "not all as long"


def share(studio, name, seconds):
    return sum(studio.lengths(name)) / seconds


async def test_how_often_each_is_used(studio):
    _main, close, side = studio.m.cameras
    studio.on(auto_often={close.id: "often", side.id: "rarely"})
    studio.run(3000)
    assert share(studio, "Close", 3000) > 4 * share(studio, "Side", 3000) > 0
    studio.cuts.clear()
    studio.s.configure(auto_often={close.id: "never"})
    studio.run(3000)
    assert "Close" not in [c[1] for c in studio.cuts]
    assert 0 < share(studio, "Side", 3000) < 0.2 and max(studio.lengths("Main")) > 40, "now and then only: the main camera stays"
    studio.cuts.clear()
    studio.s.configure(auto_often={side.id: "never"})
    studio.run(300)
    assert [c[1] for c in studio.cuts] in ([], ["Main"]), "nothing else to use"


async def test_swing(studio):
    """At 0 it is a machine; the more swing, the more shots vary and the looser the order."""
    def spread(lengths):
        mean = sum(lengths) / len(lengths)
        return (sum((x - mean) ** 2 for x in lengths) / len(lengths)) ** 0.5 / mean
    studio.on(auto_swing=0)
    studio.run(600)
    names = [c[1] for c in studio.cuts]
    assert set(names[1::2]) == {"Main"} and all(a != b for a, b in zip(names[0::2], names[2::2], strict=False)), "strict turns"
    assert spread(studio.lengths("Main")) < 0.02
    got = []
    for swing in (30, 100):
        studio.cuts.clear()
        studio.s.configure(auto_swing=swing)
        studio.run(3000)
        got.append(spread(studio.lengths("Main")))
        names = [c[1] for c in studio.cuts]
        assert not any(names[i:i + 4] == names[i + 4:i + 8] for i in range(len(names) - 8)), "no pattern twice running"
    assert 0.1 < got[0] < got[1]


async def test_not_every_sentence_and_close_to_its_end(studio):
    def talk(t):            # sentences of 5 seconds and a second of silence
        return t % 6 < 5
    late = {}
    for swing in (0, 100):
        studio.cuts.clear()
        studio.on(auto_swing=swing)
        began = studio.t - 1000
        studio.run(1500, talk)
        after = [(t - 5) % 6 for t, *_ in studio.cuts]
        late[swing] = max(after)
        assert min(after) >= autolive.SHORT_PAUSE - 0.1 and len(studio.cuts) < 1500 / 6 * 0.7, began
    assert late[0] <= autolive.PAUSE + 0.25 < late[100] <= autolive.PAUSE + autolive.LINGER + 0.35


async def test_a_camera_never_used_is_better_than_none(studio):
    main, close, side = studio.m.cameras
    studio.on(auto_often={close.id: "never", side.id: "never"})
    main.state.connected = False
    studio.run(3)
    assert studio.cuts and studio.cuts[0][1] == "Close"


async def test_another_main_camera_and_pace(studio):
    main, _close, side = studio.m.cameras
    studio.on(auto_main=side.id, auto_pace="quick")
    studio.run(1200)
    quick = len(studio.cuts)
    assert share(studio, "Side", 1200) > 0.45
    studio.cuts.clear()
    studio.s.configure(auto_pace="calm")
    studio.run(1200)
    assert len(studio.cuts) < 0.6 * quick
    side.enabled = False
    assert studio.auto.main() is main, "turned off: the first one again"


async def test_the_take_says_how_it_chose(studio):
    main, close, side = studio.m.cameras
    takes = studio.m.takes
    takes.start([])
    studio.s.take_started()
    assert not [e for e in takes.current["events"] if e["kind"] == "auto"], "nobody uses it"
    studio.on(auto_often={close.id: "rarely"})
    studio.s.configure(countdown=False)
    noted = [e for e in takes.current["events"] if e["kind"] == "auto"]
    assert len(noted) == 1 and noted[0]["main"] == main.id and noted[0]["pace"] == "normal" and noted[0]["on"] is True
    assert noted[0]["often"] == {close.id: "rarely", side.id: "sometimes"}
    takes.start([])
    studio.s.take_started()
    assert [e["kind"] for e in takes.current["events"]] == ["switch", "auto"]


async def test_cuts_wait_for_a_pause(studio):
    studio.on(auto_swing=0)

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
    assert len(studio.cuts) > 1 and studio.cuts[1][2] == "auto", "and then Auto goes on"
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
    assert studio.s.pending["source"] == "auto"
    theirs = side if studio.s.pending["camera_id"] == close.id else close
    assert studio.s.cut(theirs.id, countdown=False) == "cut" and studio.s.live() is theirs, "not the one Auto was going to"
    studio.s.cut(main.id, countdown=False)
    studio.auto._want = 3
    studio.run(4)
    assert studio.s.pending
    assert studio.s.cut(step=1) == "cancelled" and studio.s.live() is main
    studio.run(autolive.HELD - 0.2)
    assert not studio.s.pending, "cancelled: what is live stays a while"


async def test_a_mark_in_the_script(studio):
    main, close, side = studio.m.cameras
    assert studio.s.script(close.id) == "off", "Auto isn't on"
    studio.on(countdown=True, countdown_seconds=5)
    studio.run(1)
    assert studio.s.script(close.id) == "cut" and studio.s.live() is close and not studio.s.pending, "at once, with no countdown"
    assert studio.cuts[-1][2] == "script"
    studio.s.configure(countdown=False)
    studio.run(40)
    assert studio.cuts[1][2] == "auto" and studio.cuts[1][0] - studio.cuts[0][0] < 25, "then Auto goes on"
    # Auto was counting down to it, or to another
    studio.s.configure(countdown=True)
    for want in (main, close, side):
        studio.auto._want = 0
        studio.run(1)
        pending = studio.s.pending["camera_id"]
        assert studio.s.script(pending) in ("cut", "already") and studio.s.live().id == pending and not studio.s.pending
    # a person's cut stays
    studio.s.configure(countdown=False)
    studio.s.cut(side.id)
    if studio.s.live() is not side:
        studio.s.cut(side.id)
    assert studio.s.script(main.id) == "held" and studio.s.script(None) == "held" and studio.s.live() is side
    studio.run(autolive.HELD + 0.2)
    assert studio.s.script(main.id) in ("cut", "already")
    # one that isn't recording, or has gone
    main.state.recording = side.state.recording = True
    assert studio.s.script(close.id) == "not_now" and studio.s.live() is main
    main.state.recording = side.state.recording = False
    assert studio.s.script(None) == "auto"
    n = len(studio.cuts)
    studio.run(0.3)
    assert len(studio.cuts) >= n and studio.auto._want >= 0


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
    assert [c[1] for c in studio.cuts] in ([], ["Main"]) and set(asked) == {autolive.PACES["normal"][2]}
    studio.s.configure(countdown=True, countdown_seconds=4)
    assert studio.auto._choices() == [main] and asked[-1] == 4 + autolive.PACES["normal"][2], "nor by the time the countdown is over"


async def test_a_live_camera_that_drops_out(studio):
    main, close, side = studio.m.cameras
    studio.on(countdown=True, countdown_seconds=5)
    studio.run(1)
    main.state.connected = False
    studio.run(0.8)
    assert not studio.cuts, "it may be back at once"
    studio.run(1)
    assert studio.cuts and studio.cuts[0][1] != "Main", "with no countdown"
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
        ids = [c.id for c in studio.m.cameras]
        assert await post("/api/script_camera", {"camera_id": ids[1]}) == (200, {"ok": True, "result": "cut"})
        assert await post("/api/script_camera", {"auto": True}) == (200, {"ok": True, "result": "auto"})
        assert [(await post("/api/script_camera", bad))[0] for bad in ({}, {"auto": 1}, {"camera_id": "x"})] == [400] * 3
        got = (await post("/api/switcher", {"auto_main": ids[1], "auto_often": {ids[2]: "often"}, "auto_pace": "calm", "auto_swing": 80}))[1]["switcher"]["auto_rules"]
        assert got == {"main": ids[1], "pace": "calm", "swing": 80, "often": {ids[0]: "sometimes", ids[2]: "often"}}
        for bad in ({"auto_swing": 101}, {"auto_swing": True}, {"auto_swing": "much"}, {"auto_main": "x"}, {"auto_main": [1]}, {"auto_pace": "slow"}, {"auto_pace": []}, {"auto_often": {ids[0]: "daily"}},
                    {"auto_often": {"x": "often"}}, {"auto_often": "often"}, {"auto_often": {ids[0]: ["often"]}, "auto_pace": "quick"}):
            status, said = await post("/api/switcher", bad)
            assert status == 400 and "auto_" in said["error"], bad
        for bad in ({}, {"speaking": "no"}, {"speaking": False, "quiet_for": -1}, {"speaking": False, "quiet_for": "long"}, {"speaking": True, "quiet_for": True}):
            assert (await post("/api/speech", bad))[0] == 400
    again = CameraManager(tmp_path / "config.json")
    again.load()
    assert again.switcher.to_dict()["auto"] is True and again.switcher.to_dict()["auto_rules"] == got


# ----- a microphone for each person: it follows whoever is talking -----

def listen(studio, seconds, camera, speaking=True, wide="Main"):
    """As the prompter tells it: whose camera to be on, ten times a second here."""
    ids = {c.name: c.id for c in studio.m.cameras}
    for _ in range(round(seconds * 10)):
        studio.t += 0.1
        studio.auto.heard(speaking, 0.0, ids[camera], ids.get(wide))
        studio.auto.step()


def names(studio):
    return [c[1] for c in studio.cuts]


async def test_follows_whoever_is_talking(studio):
    studio.on()
    for who in ("Close", "Side", "Close"):
        listen(studio, 8, who)
        assert studio.s.live().name == who
    assert names(studio) == ["Close", "Side", "Close"], "and no cuts of its own between them"


async def test_quick_answers_make_no_flicker(studio):
    studio.on()
    listen(studio, 8, "Close")
    for _ in range(10):
        listen(studio, 0.5, "Side")
        listen(studio, 0.5, "Close")
    assert min(b[0] - a[0] for a, b in zip(studio.cuts, studio.cuts[1:], strict=False)) >= autolive.SOONEST


async def test_the_wide_camera_now_and_then_in_a_long_answer(studio):
    studio.on()
    listen(studio, 300, "Close")
    assert set(names(studio)) == {"Close", "Main"} and 3 <= names(studio).count("Main") <= 20
    assert max(studio.lengths("Main")) < autolive.ASIDE + 0.3 and min(studio.lengths("Close")) >= 14.9
    studio.cuts.clear()
    listen(studio, 300, "Close", wide="")
    assert names(studio) == [], "with none it stays"


async def test_a_persons_cut_stays_while_others_talk(studio):
    studio.on()
    listen(studio, 8, "Close")
    studio.s.cut(studio.m.cameras[0].id)
    listen(studio, autolive.HELD - 1, "Side")
    assert studio.s.live().name == "Main"
    listen(studio, 2, "Side")
    assert studio.s.live().name == "Side"


async def test_goes_its_own_way_when_it_cannot_follow(studio):
    """That camera has dropped out, or nobody listens any more."""
    studio.on()
    listen(studio, 8, "Close")
    studio.m.cameras[1].state.connected = False
    listen(studio, 30, "Close")
    assert "Close" not in names(studio)[1:] and len(names(studio)) > 1
    studio.m.cameras[1].state.connected = True
    listen(studio, 8, "Close")
    studio.cuts.clear()
    studio.run(120)
    assert len(names(studio)) > 4


async def test_the_prompter_says_whose_camera(tmp_path):
    manager = CameraManager(tmp_path / "config.json")
    async with TestClient(TestServer(make_app(manager))) as client:
        assert (await client.post("/api/speech", json={"speaking": True, "camera": "a1", "wide": "b2"})).status == 200
        assert (manager.switcher.auto._talks, manager.switcher.auto._wide) == ("a1", "b2")
        assert (await client.post("/api/speech", json={"speaking": True, "camera": 5})).status == 400
        await client.post("/api/speech", json={"speaking": True})
        assert manager.switcher.auto._talks is None, "one microphone again"
