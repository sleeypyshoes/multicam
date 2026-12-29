"""Speed, held buttons, keyframes and moves with several devices, and the live picture that leaves a camera before it turns round (kit/moves.py)."""

import asyncio
import io
import time

import pytest
from PIL import Image
from test_kit import studio, until  # noqa: F401 - studio is a fixture

from multicam.cameras.base import FrameBuffer
from multicam.kit import KitError
from multicam.kit.moves import eased, read_move
from multicam.manager import CameraManager

MOVER = """
import time
at, going = {"slide": 0.0, "pan": 0.0}, []
FASTEST = 100
def now():
    if going:
        began, seconds, frm, to = going
        part = min(1, (time.monotonic() - began) / seconds)
        at.update({k: frm[k] + (to[k] - frm[k]) * part for k in to})
async def tell():
    while True:
        now()
        say("at", at=at)
        await asyncio.sleep(0.02)
async def connect():
    say("can", can=["move", "stop"])
    say("axes", axes=[dict(key=k, label=k, min=0, max=100, unit="%", fastest=FASTEST) for k in at])
    say("at", at=at)
    globals()["telling"] = asyncio.create_task(tell())
async def on_move(m):
    now()
    going[:] = [time.monotonic(), m["seconds"], dict(at), m["to"]]
    say("note", text="move %s %.1f" % (sorted(m["to"].items()), m["seconds"]))
async def on_stop(m):
    now()
    going.clear()
    say("note", text="stopped")
"""


@pytest.fixture
async def rig(studio, tmp_path, monkeypatch):  # noqa: F811
    """Two sliders and three cameras, the first of them on the first slider."""
    monkeypatch.setattr("multicam.kit.moves.SETTLE", 0.05)
    monkeypatch.setattr("multicam.kit.moves.LEAD", 0.2)
    monkeypatch.setattr("multicam.kit.moves.LATE", 0.5)
    monkeypatch.setattr("multicam.kit.moves.HELD", 0.9)
    studio.add("mine.rail", "slider", {"how": "none"}, MOVER)

    class Rig:
        async def add(self, name):
            d = await self.kit.add("mine.rail", name, {})
            await until(lambda: d.ready and d.worker.at)
            await self.kit.change(d.entry["id"], speed=100)
            return d.entry["id"], d
    r = Rig()
    r.manager = CameraManager(tmp_path / "config.json")
    r.kit, r.moves, r.switcher = r.manager.kit, r.manager.kit.moves, r.manager.switcher
    r.kit.start()
    for name in ("One", "Two", "Three"):
        cam = await r.manager.add({"driver": "simulated", "name": name})
        cam.state.connected = True
    r.cams = [c.id for c in r.manager.cameras]
    r.moves.set_live("move")
    yield r
    await r.manager.stop()


async def test_speed_and_where(rig):
    one, d = await rig.add("One")
    await rig.kit.change(one, speed=50)
    await rig.moves.go(one, {"slide": 250})
    assert d.worker.note == "move [('slide', 100.0)] 2.5", "kept in its range, at half the speed, with half a second for a soft start and stop"
    await rig.kit.halt(one)
    await asyncio.sleep(0.2)
    here = d.worker.at["slide"]
    await asyncio.sleep(0.1)
    assert d.worker.at["slide"] == here < 50
    for bad in ({}, {"up": 3}, None, {"slide": "far"}):
        with pytest.raises(KitError):
            await rig.moves.go(one, bad)
    with pytest.raises(KitError):
        await rig.kit.change(one, speed="fast")
    assert rig.kit.to_dict()["devices"][0]["speed"] == 50


async def test_a_held_button_lets_go_by_itself(rig):
    one, d = await rig.add("One")
    await rig.kit.change(one, speed=30)
    await rig.moves.jog(one, "slide", 1, True)
    await asyncio.sleep(0.5)
    await rig.moves.jog(one, "slide", 1, True)
    await asyncio.sleep(0.5)
    assert d.worker.note.startswith("move"), "said again in time"
    await until(lambda: d.worker.note == "stopped", 3)
    assert 20 < d.worker.at["slide"] < 99
    await rig.moves.jog(one, "slide", -1, True)
    await rig.moves.jog(one, "slide", -1, False)
    assert d.worker.note == "stopped"
    with pytest.raises(KitError):
        await rig.moves.jog(one, "slide", 5, True)


async def test_a_joystick(rig, monkeypatch):
    monkeypatch.setattr("multicam.kit.moves.STICK", 0.4)
    one, d = await rig.add("One")
    await rig.kit.change(one, speed=40)
    began = time.monotonic()
    while time.monotonic() - began < 0.8:
        await rig.moves.drive(one, {"slide": 1, "pan": 0.5})
        await asyncio.sleep(0.1)
    await rig.moves.drive(one, {"slide": 0, "pan": 0})
    assert d.worker.note == "stopped"
    await asyncio.sleep(0.1)
    slide, pan = d.worker.at["slide"], d.worker.at["pan"]
    assert 20 < slide < 45 and 0.4 < pan / slide < 0.6, "both at once, each as fast as it is pushed"
    # A screen that goes away: it stops by itself
    await rig.moves.drive(one, {"slide": -1})
    await until(lambda: d.worker.note == "stopped", 2)
    await asyncio.sleep(0.1)
    assert 0 < d.worker.at["slide"] < slide
    for bad in (None, {}, {"up": 1}, {"slide": "far"}):
        with pytest.raises(KitError):
            await rig.moves.drive(one, bad)


async def test_a_joystick_on_the_live_camera(rig):
    one, d = await rig.add("One")
    await rig.moves.go(one, {"slide": 50})
    await until(lambda: d.worker.at["slide"] == 50)
    await rig.kit.change(one, camera=rig.cams[0], speed=5)
    rig.switcher.configure(on=True)
    rig.switcher.cut(rig.cams[0])
    await rig.moves.drive(one, {"slide": 0.2})
    assert rig.switcher.live().id == rig.cams[0], "the way it went before"
    await rig.moves.drive(one, {"slide": -0.2})      # hardly moves, and still sets off
    assert rig.switcher.live().id != rig.cams[0], "another camera is live before it sets off"


async def test_places_to_come_back_to(rig, tmp_path):
    one, d = await rig.add("One")
    with pytest.raises(KitError, match="Nothing is kept"):
        await rig.moves.spot(one, 0, False)
    await rig.moves.go(one, {"slide": 20, "pan": 10})
    await until(lambda: d.worker.at == {"slide": 20, "pan": 10})
    await rig.moves.spot(one, 1, True)
    await rig.moves.go(one, {"slide": 0})
    await until(lambda: d.worker.at["slide"] == 0)
    await rig.moves.spot(one, 1, False)
    await until(lambda: d.worker.at["slide"] == 20)
    assert rig.kit.to_dict()["devices"][0]["spots"] == [False, True, False, False]
    from multicam.kit import Kit
    assert Kit(tmp_path, lambda _m: None).devices[0].entry["spots"][1] == {"slide": 20, "pan": 10}
    for bad in (4, -1, True, "1", None):
        with pytest.raises(KitError):
            await rig.moves.spot(one, bad, True)


async def two_frames(rig, devices, a, b, **last):
    m = await rig.moves.add("Slide", [d for d, _ in devices])
    for to in (a, b):
        for d, _ in devices:
            await rig.moves.go(d, to)
        await until(lambda: all(abs(x.worker.at["slide"] - to["slide"]) < 1e-6 for _, x in devices))
        await rig.moves.frame(m["id"], None, {})
    if last:
        await rig.moves.frame(m["id"], 1, last)
    return m


async def test_two_sliders_arrive_together(rig, tmp_path):
    one, two = await rig.add("One"), await rig.add("Two")
    await rig.kit.change(two[0], speed=50)
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 40}, seconds=0.6)
    await rig.moves.change(m["id"], {"ease": 0})
    assert [f["ease"] for f in m["frames"]] == [0, 0]
    began = time.monotonic()
    await rig.moves.play(m["id"])
    assert rig.kit.to_dict()["moves"][0]["playing"] == 0
    with pytest.raises(KitError, match="Stop the move first"):
        await rig.moves.frame(m["id"], None, {})
    await until(lambda: m["id"] not in rig.moves.playing)
    assert 1.3 < time.monotonic() - began < 4, "0.8 s to the start at the slower one's speed, then 0.6 s"
    assert one[1].worker.note == two[1].worker.note == "move [('pan', 0.0), ('slide', 40.0)] 0.6"
    # Never faster than the slowest can go
    await rig.moves.frame(m["id"], 1, {"seconds": 0.2})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    await until(lambda: one[1].worker.note.endswith("0.4"))
    # Another move can't take the same slider, and a person who takes one over stops them both
    other = await rig.moves.add("Other", [two[0]])
    other["frames"] = [{"at": {two[0]: {"slide": v}}, "seconds": 1.0, "hold": 0.0, "ease": 0.0} for v in (0, 9)]
    with pytest.raises(KitError, match="Two is in Slide"):
        await rig.moves.play(other["id"])
    await rig.moves.go(two[0], {"slide": 5})
    assert one[1].worker.note == "stopped" and two[1].worker.note.startswith("move") and not rig.moves.playing
    # Kept, and one that is removed leaves its moves
    from multicam.kit import Kit
    again = Kit(tmp_path, lambda _m: None)
    assert [x["name"] for x in again.moves.moves] == ["Slide", "Other"] and again.moves.moves[0] == m
    await rig.kit.remove(two[0])
    assert [x["name"] for x in rig.moves.moves] == ["Slide"] and list(m["frames"][0]["at"]) == [one[0]]


async def test_a_computer_that_stood_still_listens_before_it_calls_one_late(rig):
    one, d = await rig.add("One")
    to = {one: {"slide": 40.0}}
    await rig.moves._send(to, 0.3)
    arriving = asyncio.create_task(rig.moves._arrive(to, 0.3, 0, None))
    await asyncio.sleep(0.05)
    assert not arriving.done()
    time.sleep(1.3)      # this computer stands still past the time it had (0.3 s, and LATE): it is there, and that hasn't been heard yet
    await arriving
    assert abs(d.worker.at["slide"] - 40) < 2
    # One that really isn't there in time is still called late
    await rig.moves._send({one: {"slide": 90.0}}, 3)
    began = time.monotonic()
    with pytest.raises(KitError, match="in time"):
        await rig.moves._arrive({one: {"slide": 90.0}}, 0.1, 0, None)
    assert time.monotonic() - began < 2
    await rig.moves.stop([one])


async def test_stop_stops_all_of_a_move(rig):
    one, two = await rig.add("One"), await rig.add("Two")
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 50}, seconds=5)
    for stop in (lambda: rig.kit.halt(one[0]), rig.kit.halt, lambda: rig.moves.end(m["id"])):
        await rig.moves.play(m["id"])
        await asyncio.sleep(0.1)
        await stop()
        assert not rig.moves.playing and one[1].worker.note == two[1].worker.note == "stopped"
        await asyncio.sleep(0.2)       # it says where it is a little later
        here = one[1].worker.at["slide"]
        await asyncio.sleep(0.15)
        assert one[1].worker.at["slide"] == here, "and nothing starts again"


async def test_one_that_is_lost(rig):
    one, two = await rig.add("One"), await rig.add("Two")
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 30}, seconds=0.3)
    await two[1].stop()
    with pytest.raises(KitError):
        await rig.moves.play(m["id"])
    two[1].start()
    await until(lambda: two[1].ready and two[1].worker.at)
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    await two[1].stop()
    await until(lambda: not rig.moves.playing)
    assert rig.kit.to_dict()["moves"][0]["problem"].startswith("Two") and one[1].worker.note == "stopped"


async def test_a_move_is_played_as_often_as_a_person_says(rig):
    one, d = await rig.add("One")
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 10}, seconds=0.2)
    seen = []
    send = rig.moves._send

    async def noted(to, seconds, *a, **k):
        leg = rig.kit.to_dict()["moves"][0]["leg"]
        seen.append((leg["run"], leg["from"], to[one]["slide"]))
        await send(to, seconds, *a, **k)
    rig.moves._send = noted
    for change, expected in (({"runs": 1}, [(1, None, 0), (1, 0, 10)]),
                             ({"runs": 3}, [(1, None, 0), (1, 0, 10), (2, None, 0), (2, 0, 10), (3, None, 0), (3, 0, 10)]),
                             ({"runs": 2, "back": True}, [(1, None, 0), (1, 0, 10), (1, 1, 0), (2, 0, 10), (2, 1, 0)])):
        seen.clear()
        await rig.moves.change(m["id"], change)
        await rig.moves.play(m["id"])
        await until(lambda: not rig.moves.playing)
        assert seen == expected
    assert rig.kit.to_dict()["moves"][0]["leg"] is None
    seen.clear()
    await rig.moves.change(m["id"], {"runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: len(seen) > 4)
    await rig.moves.change(m["id"], {"runs": 1})       # enough: it ends after this run
    await until(lambda: not rig.moves.playing)
    assert read_move({**m, "repeat": "back", "back": None})["back"] is False
    old = {k: v for k, v in m.items() if k not in ("back", "runs")}
    assert [(x["back"], x["runs"]) for x in (read_move({**old, "repeat": r}) for r in ("once", "back"))] == [(False, 1), (True, 0)], "from an older file"


async def test_keyframes_are_put_where_they_belong_in_time(rig):
    one, d = await rig.add("One")
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 50}, seconds=4)
    await rig.moves.frame(m["id"], 0, {"hold": 1})

    def times():
        return [(f["at"][one]["slide"], f["seconds"]) for f in m["frames"][1:]]
    await rig.moves.go(one, {"slide": 20})
    await until(lambda: d.worker.at["slide"] == 20)
    await rig.moves.frame(m["id"], None, {"time": 3})
    assert times() == [(20, 2), (50, 2)], "the last one is still reached after 5 seconds"
    await rig.moves.frame(m["id"], None, {"time": 8})
    assert times() == [(20, 2), (50, 2), (20, 3)]
    await rig.moves.frame(m["id"], 1, {"remove": True})
    assert times() == [(50, 4), (20, 3)]
    await rig.moves.change(m["id"], {"seconds": [1, 2.5, 6]})
    assert times() == [(50, 2.5), (20, 6)]


async def test_a_take_says_when_a_camera_turned(rig):
    one, d = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[0])
    await rig.moves.go(one, {"slide": 30})
    await until(lambda: d.worker.at["slide"] == 30)
    await rig.moves.go(one, {"slide": 20})       # no take: nowhere to note it
    await until(lambda: d.worker.at["slide"] == 20)
    take = rig.manager.takes.start([])
    await rig.moves.go(one, {"slide": 10})       # the way it went before
    await until(lambda: d.worker.at["slide"] == 10)
    assert not [e for e in take["events"] if e["kind"] == "turn"]
    before = time.time() * 1000
    await rig.moves.go(one, {"slide": 40})
    turn, = [e for e in take["events"] if e["kind"] == "turn"]
    assert turn["camera_id"] == rig.cams[0] and turn["camera_name"] == "One" and before <= turn["ts"] + 1 and turn["at"]
    assert not rig.switcher.on, "live switching needn't be on"


async def test_the_picture_leaves_before_a_turn(rig):
    one, d = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[0])
    rig.switcher.configure(on=True)
    rig.switcher.cut(rig.cams[2])
    rig.switcher.cut(rig.cams[0])
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 50}, seconds=0.6)
    assert rig.switcher.live().id == rig.cams[0], "it has only gone one way"
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    turned = []
    real = rig.switcher.cut
    rig.switcher.cut = lambda *a, **k: (turned.append((d.worker.at["slide"], a[0] if a else None)), real(*a, **k))[1]
    await rig.moves.play(m["id"])       # back to the start is a turn too, with no telling in advance
    await until(lambda: rig.moves.next[m["id"]] == 1)
    assert len(turned) == 1 and turned[0][0] > 49 and turned[0][1] == rig.cams[2], "to the one that was live before"
    real(rig.cams[0])                    # a person goes back to it
    await until(lambda: len(turned) == 2)
    assert 20 < turned[1][0] < 50, "before the end, while it still goes the same way"
    assert rig.switcher.live().id == rig.cams[2]
    # Live switching off: nothing is touched
    rig.switcher.configure(on=False)
    await asyncio.sleep(1.5)
    assert len(turned) == 2
    await rig.moves.end(m["id"])


async def test_knows_ahead_which_cameras_turn(rig):
    one, d = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[0])
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 50}, seconds=1)
    assert rig.moves.turning_within(60) == set(), "nothing plays"
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    rig.moves.turned.clear()
    assert rig.moves.turning_within(0.3) == set() and rig.moves.turning_within(1.5) == {rig.cams[0]}
    await until(lambda: rig.moves.next[m["id"]] == 0)
    assert rig.moves.turning_within(0) == {rig.cams[0]}, "it has just turned"
    assert rig.moves.turning_within(0, after=0) == set()
    await rig.moves.change(m["id"], {"back": False})
    assert rig.moves.turning_within(5, after=0) == set(), "changed on the way: not known, and it doesn't search for ever"
    await rig.moves.end(m["id"])
    rig.moves.turned.clear()
    await rig.moves.change(m["id"], {"back": False, "runs": 1})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    rig.moves.turned.clear()
    assert rig.moves.turning_within(60) == set(), "it ends there"
    await rig.moves.end(m["id"])


async def test_auto_leaves_out_a_camera_that_turns_soon(rig):
    """Auto (autolive.py) asks the moves that play, not only a stand-in."""
    one, d = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[1])
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 50}, seconds=1)
    auto = rig.switcher.auto
    assert auto.turning_within(60) == set()
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    assert auto.turning_within(1.5) == {rig.cams[1]}
    await rig.moves.end(m["id"])


async def test_moving_a_camera_that_is_live(rig, tmp_path):
    from multicam.kit import Kit, LiveThere
    one, d = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[0])
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 50})
    s, live = rig.switcher, lambda: rig.switcher.live().id
    s.configure(on=True)
    by_hand = [lambda: rig.moves.go(one, {"slide": 20}), lambda: rig.moves.jog(one, "slide", -1, True), lambda: rig.moves.drive(one, {"slide": -1}),
               lambda: rig.moves.go_to(m["id"], 0), lambda: rig.moves.play(m["id"])]

    async def calm(camera=rig.cams[0]):
        await rig.kit.halt()
        s.cut(rig.cams[1], countdown=False)
        s.cut(camera, countdown=False)
        d.worker.note = ""
    # Asked first, and nothing moves until there is an answer. Stop needs none
    await rig.kit.when_live("ask")
    for do in by_hand:
        await calm()
        with pytest.raises(LiveThere) as asked:
            await do()
        assert asked.value.camera.id == rig.cams[0] and [c.id for c in asked.value.cameras] == rig.cams[1:]
        assert not d.worker.note and live() == rig.cams[0] and not rig.moves.playing
        await rig.kit.halt()
        assert d.worker.note == "stopped"
    # Another camera, or all the same: then it may turn round too, until the next cut
    rig.moves.answer(rig.cams[0], rig.cams[2])
    await rig.moves.go(one, {"slide": 20})
    assert live() == rig.cams[2] and d.worker.note.startswith("move")
    await calm()
    rig.moves.answer(rig.cams[0], None)
    for to in (90, 10, 60):
        await rig.moves.go(one, {"slide": to})
        await asyncio.sleep(0.05)
        assert live() == rig.cams[0]
    await calm()
    with pytest.raises(LiveThere):
        await rig.moves.go(one, {"slide": 20})
    # Not at all
    await rig.kit.when_live("never")
    for do in by_hand:
        with pytest.raises(KitError, match="is live"):
            await do()
    assert not d.worker.note
    # Another camera by itself, and then it moves
    await rig.kit.when_live("cut")
    for do in by_hand:
        await calm()
        await do()
        await until(lambda: d.worker.note.startswith("move"))
        assert live() == rig.cams[1]
    # Stopped while the picture changes: it doesn't set off after that
    await calm()
    going = asyncio.create_task(rig.moves.go(one, {"slide": 90}))
    await asyncio.sleep(0.01)
    await rig.kit.halt(one)
    await going
    assert d.worker.note == "stopped"
    # One that is about to be live counts too. And with no other camera it stays
    await calm(rig.cams[1])
    s.configure(countdown=True, countdown_seconds=30)
    s.cut(rig.cams[0])
    await rig.moves.go(one, {"slide": 20})
    assert not s.pending and live() == rig.cams[1]
    await calm()
    for c in rig.manager.cameras[1:]:
        c.state.connected = False
    with pytest.raises(KitError, match="no other camera"):
        await rig.moves.go(one, {"slide": 20})
    # Live switching off: nobody is asked
    s.configure(on=False)
    await rig.moves.go(one, {"slide": 20})
    with pytest.raises(KitError):
        await rig.kit.when_live("maybe")
    assert Kit(tmp_path, lambda _m: None).moves.live == "cut"


async def test_the_picture_with_a_countdown_and_with_no_other_camera(rig):
    one, d = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[0])
    rig.switcher.configure(on=True, countdown=True, countdown_seconds=0.5)
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 50}, seconds=2)
    await rig.moves.frame(m["id"], 0, {"hold": 0.5})
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    rig.switcher.cut(rig.cams[0], countdown=False)
    await until(lambda: rig.switcher.pending)
    assert rig.switcher.live().id == rig.cams[0] and d.worker.at["slide"] > 15, "the presenter gets the countdown"
    await until(lambda: rig.switcher.live().id != rig.cams[0])
    assert rig.moves.next[m["id"]] == 1, "and it is over before the turn"
    await rig.moves.end(m["id"])
    # Every other camera is away: the slider goes on
    for c in rig.manager.cameras[1:]:
        c.state.connected = False
    rig.switcher.cut(rig.cams[0], countdown=False)
    await rig.moves.go(one, {"slide": 100})
    await rig.moves.go(one, {"slide": 0})
    assert rig.switcher.live().id == rig.cams[0] and d.heading["slide"] == -1


async def test_what_isnt_right_is_refused(rig):
    one, d = await rig.add("One")
    for name, devices in (("", [one]), ("A", []), ("A", ["nobody"]), ("A", None)):
        with pytest.raises(KitError):
            await rig.moves.add(name, devices)
    m = await rig.moves.add("A", [one, one])
    assert m["devices"] == [one]
    with pytest.raises(KitError):
        await rig.moves.play(m["id"])
    await rig.moves.frame(m["id"], None, {})
    for index, data in ((4, {"hold": 1}), (0, {"hold": "long"}), ("0", {"hold": 1})):
        with pytest.raises(KitError):
            await rig.moves.frame(m["id"], index, data)
    for wrong in ({"runs": "always"}, {"runs": 100}, {"runs": True}, {"back": 1}, {"seconds": [1, 2]}):
        with pytest.raises(KitError):
            await rig.moves.change(m["id"], {"name": "New", **wrong})
    assert m["name"] == "A"
    await rig.moves.frame(m["id"], None, {"at": {one: {"slide": 1000}, "nobody": {"slide": 1}}})
    assert m["frames"][1]["at"] == {one: {"slide": 100.0}}, "given as numbers, within what it can do"
    with pytest.raises(KitError):
        await rig.moves.frame(m["id"], None, {"at": {"nobody": {"slide": 1}}})
    await rig.moves.frame(m["id"], 1, {"remove": True})
    await rig.moves.frame(m["id"], 0, {"remove": True})
    assert m["frames"] == []


async def test_a_small_picture_of_each_position(rig):
    """What the camera on it saw, turned as on the screens. It goes when the position does."""
    one, _ = await rig.add("One")
    await rig.kit.change(one, camera=rig.cams[0])
    m, cam = await rig.moves.add("A", [one]), rig.manager.get(rig.cams[0])
    await cam.stop()        # it sends pictures of its own, sooner than this gets to its own on a slow computer
    cam.frames, cam.state.connected = FrameBuffer(), True
    big = io.BytesIO()
    Image.new("RGB", (1280, 720), "red").save(big, "JPEG")
    look, rig.moves.look = rig.moves.look, lambda _camera: None      # the pretend camera may have one already
    await rig.moves.frame(m["id"], None, {})
    assert "pic" not in m["frames"][0], "it works without a picture"
    rig.moves.look = look
    await cam.frames.put(big.getvalue())
    cam.rotation = 90
    await rig.moves.frame(m["id"], None, {})
    pic = m["frames"][1]["pic"]
    path = rig.moves.picture(m["id"], pic)
    assert Image.open(path).size == (101, 180) and rig.moves.picture(m["id"], "../kit") is None
    assert read_move(m)["frames"][1]["pic"] == pic and "pic" not in read_move({**m, "frames": [{**m["frames"][1], "pic": "../../x"}]})["frames"][0]
    await rig.moves.frame(m["id"], 1, {"hold": 1})
    assert m["frames"][1]["pic"] == pic and path.is_file()
    await rig.moves.frame(m["id"], 1, {"here": True})
    assert m["frames"][1]["pic"] != pic and not path.exists(), "another one from the new place"
    await rig.moves.remove(m["id"])
    assert not list(rig.kit.pictures.iterdir())


async def test_a_sliders_own_pan_head_stands_still_under_a_gimbal(rig, studio):  # noqa: F811
    """The gimbal on it does the panning, so a move leaves the slider's pan where it is, whatever an older Multicam kept."""
    one, d = await rig.add("One")
    studio.add("mine.gimbal", "gimbal", {"how": "none"}, MOVER)
    rig.kit.look()
    g = await rig.kit.add("mine.gimbal", "Gimbal", {})
    await until(lambda: g.ready and g.worker.at)
    gimbal = g.entry["id"]
    await rig.kit.change(gimbal, speed=100)
    for x in (one, gimbal):
        await rig.kit.change(x, camera=rig.cams[1])
    m = await rig.moves.add("A", [one, gimbal])
    await rig.moves.frame(m["id"], None, {})
    assert m["frames"][0]["at"] == {one: {"slide": 0.0}, gimbal: {"slide": 0.0, "pan": 0.0}}
    await rig.moves.frame(m["id"], None, {"at": {one: {"slide": 20, "pan": 70}, gimbal: {"pan": 20}}})
    await rig.moves.play(m["id"])
    await until(lambda: not rig.moves.playing, 6)
    # A move is over once everything is as good as there. The last of the way is said a moment later
    await until(lambda: round(d.worker.at["slide"]) == 20 and round(g.worker.at["pan"]) == 20, 2)
    assert d.worker.at["pan"] == 0
    await rig.kit.change(gimbal, camera=rig.cams[2])
    assert rig.moves.left_alone([one, gimbal])[one] == set(), "each has its own camera"


async def test_easing(rig):
    """Softly off and to a stop, on through a position where nothing turns, and never faster than it can."""
    assert (eased(4, 1, 1), eased(0.5, 1, 1), eased(3, 0, 0)) == (5, 1, 3), "a short way has less easing"
    one, d = await rig.add("One")
    m = await rig.moves.add("A", [one])
    for slide in (0, 20, 60, 10):
        await rig.moves.frame(m["id"], None, {"at": {one: {"slide": slide}}})
    assert [f["ease"] for f in m["frames"]] == [1.0] * 4
    assert [f["least"] for f in rig.moves.to_list()[0]["frames"]] == [0, 0.4, 0.8, 1.0], "at 100 a second"
    await rig.moves.change(m["id"], {"seconds": [1, 2, 2, 2]})
    assert rig.moves._passing(m, (1, 1, 0), (1, 2, 1)) == {one: {"slide": 10.0}}, "as fast as the slower of the two"
    assert rig.moves._passing(m, (1, 2, 1), (1, 3, 2)) == {} == rig.moves._passing(m, (1, 3, 2), None), "it turns, and it ends"
    await rig.moves.frame(m["id"], 1, {"hold": 1, "ease": 9})
    assert rig.moves._passing(m, (1, 1, 0), (1, 2, 1)) == {} and m["frames"][1]["ease"] == 5.0
    sent = []
    do = d.do

    async def listen(what, **more):
        sent.append(more)
        await do(what, **more)
    d.do = listen
    await rig.moves.change(m["id"], {"seconds": [1, .5, .5, .5]})
    await rig.moves.frame(m["id"], 1, {"hold": 0, "ease": 0})
    await rig.moves.play(m["id"])
    await until(lambda: not rig.moves.playing, 8)
    assert [s["ease"]["out"] for s in sent] == [1.0, 0.0, 1.0, 1.0]
    assert sent[1]["ease"]["to"] == sent[2]["ease"]["from"] != {} and sent[2]["ease"]["to"] == {}


async def test_another_order(rig):
    """A position keeps its letter, its wait and its easing. The times stay between the first and the second and so on."""
    one, _ = await rig.add("One")
    m = await rig.moves.add("A", [one])
    for slide in (0, 20, 60):
        await rig.moves.frame(m["id"], None, {"at": {one: {"slide": slide}}})
    await rig.moves.change(m["id"], {"seconds": [1, 2, 5]})
    await rig.moves.frame(m["id"], 2, {"hold": 3})

    def now():
        return [(f["name"], f["seconds"], f["hold"]) for f in m["frames"]]
    await rig.moves.change(m["id"], {"order": [1, 0, 2]})
    assert now() == [("B", 1, 0), ("A", 2, 0), ("C", 5, 3)]
    await rig.moves.change(m["id"], {"order": [2, 1, 0]})
    assert now() == [("C", 1, 3), ("A", 5, 0), ("B", 2, 0)], "the other way round, in the same times"
    for wrong in ([0, 1], [0, 0, 1], "abc", [0, 1, 3], [True, 0, 2]):
        with pytest.raises(KitError):
            await rig.moves.change(m["id"], {"order": wrong})
    await rig.moves.frame(m["id"], 1, {"remove": True})
    await rig.moves.frame(m["id"], None, {"at": {one: {"slide": 5}}})
    assert [f["name"] for f in m["frames"]] == ["C", "B", "A"], "the first free letter"
    old = read_move({"id": "1", "name": "Old", "devices": [one], "pace": 100, "frames": [{"at": {}, "seconds": 1, "hold": 0}, {"at": {}, "seconds": 1, "hold": 0, "name": "A"}]})
    assert [f["name"] for f in old["frames"]] == ["B", "A"] and old["frames"][0]["ease"] == 1.0


async def test_a_long_move_waits_for_one_that_checks_where_it_is(rig, monkeypatch):
    """Only where it stands still anyway, and not for ever."""
    one, d = await rig.add("One")
    m = await two_frames(rig, [(one, d)], {"slide": 0}, {"slide": 10}, seconds=0.2)
    await rig.moves.change(m["id"], {"back": True, "runs": 0, "ease": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    wants = [True]
    monkeypatch.setattr(type(d.worker), "rest", property(lambda _: wants[0], lambda _, value: None), raising=False)
    was = d.order
    await asyncio.sleep(1)
    assert d.order == was and rig.moves.playing, "it stands at a turn"
    wants[0] = False
    await until(lambda: d.order > was + 2)
    await rig.kit.halt()
    assert not rig.moves.playing


async def test_a_long_move_goes_on_after_one_was_lost(rig, monkeypatch):
    one, two = await rig.add("One"), await rig.add("Two")
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 30}, seconds=0.3)
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    await two[1].stop()
    await until(lambda: one[1].worker.note == "stopped")
    assert rig.kit.to_dict()["moves"][0]["problem"].endswith("goes on when it’s back") and rig.moves.playing
    two[1].start()
    await until(lambda: two[1].ready and two[1].worker.note.startswith("move") and one[1].worker.note.startswith("move"))
    assert rig.kit.to_dict()["moves"][0]["problem"] == ""
    await two[1].stop()
    await until(lambda: one[1].worker.note == "stopped")
    await rig.kit.halt(two[0])
    await until(lambda: not rig.moves.playing and not rig.kit.to_dict()["moves"][0]["problem"])
    two[1].start()
    await until(lambda: two[1].ready)
    monkeypatch.setattr("multicam.kit.moves.BACK", 0.2)
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    await two[1].stop()
    await until(lambda: not rig.moves.playing)
    assert rig.kit.to_dict()["moves"][0]["problem"].startswith("Two"), "it stays away"


async def test_a_long_move_waits_for_one_that_takes_long_to_close(rig):
    """Its program has said goodbye but isn't gone yet, as on Windows: from then on it isn't there."""
    one, two = await rig.add("One"), await rig.add("Two")
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 30}, seconds=0.3)
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    link, close = two[1].worker.link, two[1].worker.link.close

    async def slowly():
        await asyncio.sleep(2)
        await close()
    link.close = slowly
    gone = asyncio.create_task(two[1].stop())
    await until(lambda: one[1].worker.note == "stopped")
    assert not gone.done() and rig.kit.to_dict()["moves"][0]["problem"].endswith("goes on when it’s back") and rig.moves.playing
    await gone
    two[1].start()
    await until(lambda: two[1].ready and two[1].worker.note.startswith("move"))
    await rig.kit.halt()


async def test_a_long_move_waits_for_one_lost_between_two_positions(rig, monkeypatch):
    """Just as the way to the next position is worked out, not while something moves."""
    one, two = await rig.add("One"), await rig.add("Two")
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 30}, seconds=0.3)
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    where, gone = rig.moves._places, []

    def lost(*args):
        if not gone:
            two[1].worker.ready = False
            gone.append(asyncio.create_task(two[1].stop()))
        return where(*args)
    monkeypatch.setattr(rig.moves, "_places", lost)
    await until(lambda: gone and one[1].worker.note == "stopped")
    assert rig.kit.to_dict()["moves"][0]["problem"].endswith("goes on when it’s back") and rig.moves.playing
    await gone[0]
    two[1].start()
    await until(lambda: two[1].ready and two[1].worker.note.startswith("move"))
    assert rig.kit.to_dict()["moves"][0]["problem"] == ""
    await rig.kit.halt()


async def test_nothing_sets_off_with_its_motors_off(rig, monkeypatch):
    """Both stand still and say why. Positions can still be added, once it has said where the hand left it."""
    monkeypatch.setattr("multicam.kit.moves.BY_HAND", 0.1)
    one, two = await rig.add("One"), await rig.add("Two")
    m = await two_frames(rig, [one, two], {"slide": 0}, {"slide": 100}, seconds=5)
    await rig.moves.change(m["id"], {"back": True, "runs": 0})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.next[m["id"]] == 1)
    say = one[1].worker._said
    monkeypatch.setattr(one[1].worker, "_said", lambda what, m: None if what == "note" else say(what, m))      # its own notes would end it
    say("note", {"text": "Its motors are off", "off": True})
    await until(lambda: not rig.moves.playing)
    assert rig.kit.to_dict()["moves"][0]["problem"] == "One: Its motors are off" and rig.kit.to_dict()["devices"][0]["off"] == "Its motors are off"
    await until(lambda: two[1].worker.note == "stopped")
    for wrong in (rig.moves.play(m["id"]), rig.moves.go(one[0], {"slide": 5}), rig.moves.drive(one[0], {"slide": 1}), rig.moves.go_to(m["id"], 0)):
        with pytest.raises(KitError, match="motors are off"):
            await wrong
    assert two[1].worker.note == "stopped", "the other one doesn't go alone"
    await rig.moves.frame(m["id"], None, {})
    assert len(m["frames"]) == 3
    say("note", {"text": ""})
    await rig.moves.go(one[0], {"slide": 5})


PLAYS = MOVER + """
places, playing = [], []
async def connect_too():
    say("can", can=["move", "stop", "put", "run"])
async def on_put(m):
    now()
    places[:] = m["places"]
    going[:] = [time.monotonic(), 0.1, dict(at), places[0]]
    say("note", text="put %d" % len(places))
    asyncio.get_running_loop().call_later(0.2, lambda: say("path", state="ready"))
async def on_run(m):
    now()
    going.clear()
    say("note", text="run %s %s" % (m["seconds"], m["back"]))
    playing[:] = [asyncio.create_task(run(m["seconds"], m["back"]))]
async def run(seconds, back):
    turned = False
    while True:
        for i in (range(len(seconds))[::-1] if turned else range(len(seconds))):
            began, a, b = time.monotonic(), places[i + turned], places[i + (not turned)]
            while (part := (time.monotonic() - began) / seconds[i]) < 1:
                at.update({k: a[k] + (b[k] - a[k]) * part for k in b})
                say("path", state="running", leg=i, part=part, back=turned)
                await asyncio.sleep(0.05)
            at.update(b)
        if not back:
            say("path", state="done")
            return
        turned = not turned
async def on_stop(m):
    now()
    going.clear()
    for t in playing: t.cancel()
    say("note", text="stopped")
""".replace("nothing", "")
PLAYS = PLAYS.replace('say("can", can=["move", "stop"])', 'say("can", can=["move", "stop", "put", "run"])').replace("async def connect_too():\n    say(\"can\", can=[\"move\", \"stop\", \"put\", \"run\"])\n", "")


async def test_one_that_plays_by_itself_leads_the_others(rig, studio, monkeypatch):  # noqa: F811
    """Its positions are put on it, it plays them, and the other one is where it should be all the way."""
    for name, value in {"OWN_BEAT": 1.0, "OWN_STARTS": 0.0, "OWN_SOFT": (0.0, 0.0), "OWN_TURN": 0.0, "OWN_AHEAD": 0.0}.items():
        monkeypatch.setattr(f"multicam.kit.moves.{name}", value)
    studio.add("mine.plays", "slider", {"how": "none"}, PLAYS)
    await rig.kit.apply()
    lead = await rig.kit.add("mine.plays", "Lead", {})
    await until(lambda: lead.ready and lead.worker.at)
    other, o = await rig.add("Other")
    one = lead.entry["id"]
    m = await rig.moves.add("Both", [one, other])
    for x, y in ((0, 100), (50, 50), (100, 80)):
        await rig.moves.frame(m["id"], None, {"at": {one: {"slide": x}, other: {"slide": y}}})
    await rig.moves.change(m["id"], {"seconds": [1, 1, 1.4], "back": True, "runs": 1, "ease": 0})
    notes, off = [], []
    await rig.moves.play(m["id"])

    async def watch():
        while rig.moves.playing:
            if lead.worker.note and lead.worker.note not in notes:
                notes.append(lead.worker.note)
            if lead.worker.path.get("state") == "running":
                x = lead.worker.at["slide"]
                off.append(abs((100 - x if x < 50 else 50 + (x - 50) * 0.6) - o.worker.at["slide"]))
            await asyncio.sleep(0.02)
    await asyncio.wait_for(watch(), 15)
    assert not rig.moves.problems and notes[:2] == ["put 3", "run [1, 2] True"], (rig.moves.problems, notes)
    assert len(off) > 80 and sorted(off)[len(off) * 9 // 10] < 15, off
    await until(lambda: lead.worker.note == "stopped")

    # Once, and back to the start for the second time
    await rig.moves.change(m["id"], {"back": False, "runs": 2, "seconds": [1, 1, 1]})
    await rig.moves.play(m["id"])
    await until(lambda: rig.moves.legs[m["id"]]["run"] == 2 and rig.moves.legs[m["id"]]["from"] == 0)
    await rig.moves.go(one, {"slide": 5})
    assert not rig.moves.playing, "a person takes over"

    # Out of reach on its way: nothing can stop it from here, so that is said
    monkeypatch.setattr("multicam.kit.moves.BACK", 0.2)
    await rig.moves.play(m["id"])
    await until(lambda: lead.worker.note.startswith("run") and rig.moves.legs[m["id"]]["from"] == 0 and rig.moves.next[m["id"]] == 1)
    await asyncio.sleep(0.5)
    await lead.stop()
    await until(lambda: not rig.moves.playing)
    assert "Lead may still be moving by itself" in rig.kit.to_dict()["moves"][0]["problem"]
    lead.start()
    await until(lambda: lead.ready and lead.worker.at)

    # A pause on the way isn't something that it can do
    await rig.moves.frame(m["id"], 1, {"hold": 0.1})
    await rig.moves.play(m["id"])
    await until(lambda: lead.worker.note.startswith("move") and rig.moves.legs[m["id"]]["from"] == 0)
    await rig.kit.halt()
