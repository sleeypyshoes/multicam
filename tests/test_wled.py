"""LED strips with effects, animations that lights share, and putting it back, with a made-up controller (fake_wled.py) and a made-up house."""
import asyncio

import pytest

from multicam import animate, cues, homeassistant as H, lights as L, shows, wled
from multicam.animate import AnimationError, Picture
from multicam.lights import LightError, Lights, LookThere
from multicam.manager import CameraManager
from multicam.server import make_app

from fake_home import KEY, FakeHome
from fake_wled import ABOUT, MAC, NAMES, FakeWled
from test_freestyle import until


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, seconds in (("GAP", 0.01), ("SETTLED", 0.02), ("TOGETHER", 0.0)):
        monkeypatch.setattr(L, name, seconds)
    monkeypatch.setattr(H, "STEP", 0.02)
    monkeypatch.setattr(wled, "AGAIN", (0.05, 0.1))
    for name, value in (("PICTURES", 50), ("HOME_EVERY", 0.05), ("HOME_ALL", 0.01), ("OTHER_EVERY", 0.02), ("SETTLES", 0.0)):
        monkeypatch.setattr(shows, name, value)


@pytest.fixture
async def row(aiohttp_server):
    fake = FakeWled()
    server = await aiohttp_server(fake.app())
    fake.url = f"http://127.0.0.1:{server.port}"
    return fake


async def strips(row, tmp_path, *segs):
    lights = Lights(tmp_path, lambda msg: None)
    ids = [(await lights.add_strip(row.url, seg))["id"] for seg in segs]
    await until(lambda: all(lights.strip(x) for x in lights.lights), "the controller")
    return lights, *ids


async def idle(lights):
    await until(lambda: all(t.done() for t in lights._work.values()), "the lights")


async def test_a_strip_is_shown_as_it_is_and_nothing_is_sent_to_find_out(row, tmp_path):
    row.state["seg"][1].update(fx=3, sx=96, ix=224, pal=4)
    lights, two = await strips(row, tmp_path, 1)
    state = lights.get(two)["state"]
    assert (state["on"], state["brightness"], state["hue"], state["saturation"]) == (True, 85, 198, 100)
    assert (state["effect"]["name"], state["effect"]["speed"], state["effect"]["intensity"], state["effect"]["palette"]) == ("Candle", 38, 88, "Lava")
    assert lights.to_dict()["lights"][0]["strip"] == {"first": 82, "last": 164, "leds": 364, "listens": True, "taken_over": False}
    assert not row.heard
    # Somebody changes it in WLED's own app
    row.state["seg"][1].update(fx=2)
    await row.changed()
    await until(lambda: lights.get(two)["state"]["effect"]["name"] == "Breathe", "the effect")
    await lights.close()


async def test_only_what_changed_is_sent_and_only_to_that_strip(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    lights.set(one, {"effect": {"name": "candle", "colours": ["#ff4400", "#0000ff"]}})
    await idle(lights)
    seg = row.state["seg"][0]
    assert (seg["fx"], seg["sx"], seg["ix"], seg["col"]) == (3, 97, 224, [[0, 255, 220], [255, 68, 0], [0, 0, 255]])      # its own first settings
    row.heard.clear()
    lights.set(one, {"effect": {"speed": 10}})
    await idle(lights)
    assert [m["seg"] for m in row.heard if "seg" in m] == [[{"id": 0, "sx": 26}]]
    lights.set(one, {"effect": {"reverse": True, "freeze": True, "palette": "party", "sound": True, "grouping": 3}})
    await idle(lights)
    assert (seg["rev"], seg["frz"], seg["pal"], seg["grp"], row.state["AudioReactive"]["on"]) == (True, True, 3, 3, True)
    assert seg["sx"] == 26 and row.state["seg"][1]["fx"] == 0
    for wrong in ({"name": "Nothing"}, {"palette": "Nothing"}, {"speed": 101}, {"colours": ["red"]}, {"more": 1}, "Candle"):
        with pytest.raises(LightError):
            lights.set(one, {"effect": wrong})
    await lights.close()


async def test_one_strip_on_leaves_the_others_off(row, tmp_path):
    row.state["on"] = False
    lights, one = await strips(row, tmp_path, 0)
    assert not lights.get(one)["state"]["on"]
    lights.set(one, {"on": True, "mode": "colour", "hue": 0, "saturation": 100, "brightness": 40})
    await idle(lights)
    assert row.state["on"] and [s["on"] for s in row.state["seg"]] == [True, False, False]
    assert row.state["seg"][0]["col"][0] == [255, 0, 0] and row.state["seg"][0]["bri"] == 102
    lights.set(one, {"on": False})
    await idle(lights)
    assert not row.state["seg"][0]["on"]
    await lights.close()


async def test_a_message_it_was_too_busy_for_goes_again(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    row.busy = 1
    lights.set(one, {"brightness": 20})
    await until(lambda: row.state["seg"][0]["bri"] == 51, "the brightness")
    await lights.close()


async def test_where_a_strip_begins_and_ends(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    await lights.cut_strip(one, 1, 60)
    assert (row.state["seg"][0]["start"], row.state["seg"][0]["stop"]) == (0, 60)
    for first, last in ((0, 5), (5, 4), (1, 365), (1.5, 9)):
        with pytest.raises(LightError):
            await lights.cut_strip(one, first, last)
    await lights.put_back()
    assert row.state["seg"][0]["stop"] == 81
    await lights.close()


async def test_a_strip_cut_while_the_controller_says_how_it_was(row, tmp_path):
    """What was on its way from before the change isn't taken for the answer to it."""
    lights, one = await strips(row, tmp_path, 0)
    row.late = True
    await lights.cut_strip(one, 1, 60)
    assert lights.to_dict()["lights"][0]["strip"]["last"] == 60
    await lights.put_back()
    assert row.state["seg"][0]["stop"] == 81
    await lights.close()


async def test_the_controller_goes_and_comes_back(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    await row.drop()
    await until(lambda: lights._said[one][0] == "away", "it to be gone")
    await until(lambda: lights._said[one][0] == "ok", "it to be back")
    lights.controllers[MAC].mac = "another"
    await row.drop()
    await until(lambda: "Another controller" in lights.controllers[MAC].problem, "the other one to be noticed")
    await lights.close()


async def test_a_strip_from_home_assistant_is_reached_directly(row, tmp_path, aiohttp_server):
    fake = FakeHome()
    fake.with_wled(row.url)
    house = await aiohttp_server(fake.app())
    lights = Lights(tmp_path, lambda msg: None)
    await lights.link_home(f"http://127.0.0.1:{house.port}", KEY)
    ids = [(await lights.add_home(e))["id"] for e in ("light.wled_1", "light.wled", "light.desk")]
    await until(lambda: lights.strip(lights.get(ids[0])), "the controller")
    assert [x["strip"] is not None for x in lights.to_dict()["lights"]] == [True, False, False]      # all strips together is still a lamp
    lights.set(ids[0], {"effect": {"name": "Candle"}, "brightness": 30})
    await idle(lights)
    assert row.state["seg"][1]["fx"] == 3 and row.state["seg"][1]["bri"] == 76 and not fake.calls
    with pytest.raises(LightError, match="no effects of its own"):
        lights.set(ids[2], {"effect": {"name": "Candle"}})
    await lights.close()
    # It still is after a start, also with Home Assistant away
    await house.close()
    again = Lights(tmp_path, lambda msg: None)
    again.watch()
    await until(lambda: again.strip(again.get(ids[0])), "the controller")
    await again.close()


async def test_a_lamp_switched_off_while_the_animation_speaks_to_it(row, tmp_path, aiohttp_server):
    """Its last message was on the way, and switches the lamp on again. It goes off, as the person wanted. After that, on is on."""
    fake = FakeHome()
    house = await aiohttp_server(fake.app())
    lights = Lights(tmp_path, lambda msg: None)
    await lights.link_home(f"http://127.0.0.1:{house.port}", KEY)
    desk = (await lights.add_home("light.desk"))["id"]
    await until(lambda: lights.home.ready, "the house")
    lights.animate({"motion": "flicker", "seconds": 1, "depth": 80, "lights": [desk]})
    await until(lambda: len(fake.calls) > 1, "the animation")
    lights.show.began -= 3
    fake.slow, busy = 0.4, lambda: desk in lights.show._busy and not lights.show._busy[desk].done()
    await until(lambda: not busy(), "a pause")
    await until(busy, "a message")
    await asyncio.sleep(0.1)
    heard = len(fake.calls)
    await fake.now("light.desk", "off", {})
    await until(lambda: not lights.show.has(desk), "the lamp to leave")
    await until(lambda: len(fake.calls) > heard, "the late message")
    fake.slow = 0
    await until(lambda: fake.states["light.desk"][0] == "off", "the lamp to go off again")
    await idle(lights)
    assert not lights.get(desk)["state"]["on"]
    await fake.now("light.desk", "on", {})
    await until(lambda: lights.get(desk)["state"]["on"], "somebody to switch it on")
    await lights.close()


async def test_a_strip_and_a_lamp_flicker_together(row, tmp_path, aiohttp_server):
    fake = FakeHome()
    house = await aiohttp_server(fake.app())
    lights, one = await strips(row, tmp_path, 0)
    await lights.link_home(f"http://127.0.0.1:{house.port}", KEY)
    desk, plug = [(await lights.add_home(e))["id"] for e in ("light.desk", "switch.softbox")]
    await until(lambda: lights.home.ready, "the house")
    lights.animate({"motion": "flicker", "seconds": 1, "depth": 80, "lights": [one, desk, plug]})
    assert lights.show.now["lights"] == [one, desk]      # a plug would only click
    await until(lambda: row.painted > 10 and len(fake.calls) > 5, "the animation")
    bright = {c[2].get("brightness") for c in fake.calls if c[1] == "light.desk"}
    assert len(bright) > 3 and min(bright) >= 1 and max(bright) <= 128      # the lamp is set to 50%
    assert lights.get(desk)["state"]["brightness"] == 50      # which is still how it is set
    assert row.leds[81:] == ["000000"] * 283 and len(set(row.leds[:81])) > 3
    # Its brightness is a person's own; its section on the controller follows
    lights.set(one, {"brightness": 10})
    await until(lambda: row.state["seg"][0]["bri"] == 26, "the brightness")
    assert lights.show.has(one) and row.state["seg"][0]["frz"]
    # Switched off at the wall, it stays off
    await fake.now("light.desk", "off", {})
    await until(lambda: not lights.show.has(desk), "the lamp to leave")
    assert not lights.get(desk)["state"]["on"]
    lights.still()
    await idle(lights)
    painted = row.painted
    await asyncio.sleep(0.1)
    assert row.painted == painted and not row.state["seg"][0]["frz"]
    assert not lights.get(one)["state"]["effect"]["freeze"]
    await lights.close()


async def test_choosing_an_effect_takes_a_strip_out(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    lights.animate({"motion": "glow", "lights": [one, two]})
    await until(lambda: row.painted > 4, "the animation")
    lights.set(two, {"effect": {"name": "Breathe"}})
    await idle(lights)
    assert lights.show.now["lights"] == [one]
    assert (row.state["seg"][0]["frz"], row.state["seg"][1]["frz"], row.state["seg"][1]["fx"]) == (True, False, 2)
    lights.set_all(False)
    await idle(lights)
    assert lights.show.now is None and not any(s["on"] for s in row.state["seg"][:2])
    await lights.close()


async def test_a_change_of_the_one_that_is_on_shows(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    lights.animate({"motion": "breathe", "seconds": 60, "colours": ["#ff0000"]})
    await until(lambda: row.leds[0].endswith("0000") and row.leds[0] != "000000", "red")
    lights.animate({"change": True, "colours": ["#0000ff"]})
    await until(lambda: row.leds[0].startswith("0000") and row.leds[0] != "000000", "blue")
    lights.animate({"motion": "frames", "frames": [{"seconds": 1, "lights": {"*": ["#00ff00"]}}] * 2})
    await until(lambda: set(row.leds[:81]) == {"00ff00"}, "green")
    await lights.close()


async def test_a_glow_moves_in_small_steps(row, tmp_path, monkeypatch):
    """Three strips on one controller that takes 15 ms over a message: many small steps, evenly spaced."""
    monkeypatch.setattr(shows, "PICTURES", 30)
    lights, *ids = await strips(row, tmp_path, 0, 1, 2)
    row.takes = 0.015
    lights.animate({"motion": "glow", "seconds": 8, "depth": 90, "width": 20, "lights": ids, "colours": ["#ffffff"]})
    await asyncio.sleep(0.5)
    row.shown.clear()
    await asyncio.sleep(2)
    assert len(row.shown) > 30 and lights.to_dict()["pictures"] > 15      # it was 8 a second, on a machine that has nothing else to do 30
    now = [0 if i >= 264 else int(c[:2], 16) for i, c in enumerate(row.leds)]
    assert max(now) - min(now[:264]) > 60
    await lights.close()


async def test_a_controller_that_is_slow_gets_fewer_pictures_and_no_queue(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    row.takes = 0.1
    lights.animate({"motion": "glow", "seconds": 2, "lights": [one], "colours": ["#ffffff"]})
    await asyncio.sleep(1.5)
    assert lights.controllers[MAC]._waiting <= wled.IN_FLIGHT
    lights.still()
    row.painted = 0
    await asyncio.sleep(0.5)
    assert row.painted <= 3      # nothing old comes after it
    row.takes = 0
    await lights.close()


async def test_a_flash(row, tmp_path, aiohttp_server):
    fake = FakeHome()
    house = await aiohttp_server(fake.app())
    lights, one, two = await strips(row, tmp_path, 0, 1)
    await lights.link_home(f"http://127.0.0.1:{house.port}", KEY)
    desk = (await lights.add_home("light.desk"))["id"]
    await until(lambda: lights.home.ready, "the house")
    lights.set(two, {"on": False})
    lights.set(desk, {"on": True, "brightness": 50})
    lights.set(one, {"mode": "colour", "hue": 240, "saturation": 100, "brightness": 20, "effect": {"name": "Candle"}})
    await idle(lights)
    before = {i: dict(lights.get(i)["state"]) for i in (one, two, desk)}
    row.shown.clear()
    fake.calls.clear()
    lights.cue({"flash": True})
    lights.cue({"flash": True})      # too soon: it does nothing
    await until(lambda: lights._flash.done(), "the flash")
    assert set(row.shown[0][1][:81]) == {"ffffff"} and row.shown[0][2] == [255, 217, 217]      # at once, and at full brightness
    assert sum(set(s[1][:81]) == {"ffffff"} for s in row.shown) == 1
    level = [int(s[1][0][:2], 16) for s in row.shown]
    assert level == sorted(level, reverse=True) and level[-1] < 40 and len(level) > 8
    seg = row.state["seg"]
    assert (seg[0]["bri"], seg[0]["frz"], seg[0]["fx"], seg[1]["on"]) == (51, False, 3, False)
    assert {i: lights.get(i)["state"] for i in before} == before
    desk_calls = [c[2] for c in fake.calls if c[1] == "light.desk"]
    assert [c["brightness"] for c in desk_calls] == [255, max(1, round(before[desk]["brightness"] * 2.55))]
    # In an animation, that goes on
    lights._flashed = 0
    lights.animate({"motion": "breathe", "seconds": 60, "lights": [one], "colours": ["#0000ff"]})
    await until(lambda: row.leds[0].startswith("0000"), "the animation")
    lights.flash()
    await until(lambda: lights._flash.done(), "the flash")
    await until(lambda: row.leds[0].startswith("0000"), "the animation again")
    assert lights.show.has(one) and seg[0]["frz"] and seg[0]["bri"] == 51
    lights.set_all(False)
    with pytest.raises(LightError):
        lights.flash()
    await lights.close()


async def test_a_look_that_comes_slowly_by_its_name(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    lights.set(one, {"brightness": 100})
    await lights.save_look("Bright")
    lights.set(one, {"brightness": 10})
    lights.animate({"motion": "breathe", "seconds": 50, "lights": [one]})
    storm = await lights.save_look("The Storm")
    lights.use_look(lights.look_called("bright")["id"])
    await idle(lights)
    lights.cue({"look": " the  storm ", "seconds": 0.5})
    await asyncio.sleep(0.25)
    assert 20 < lights.get(one)["state"]["brightness"] < 90 and not lights.show.now
    await until(lambda: lights.show.now, "the animation at its end")
    assert lights.get(one)["state"]["brightness"] == 10
    # Another one on the way takes over
    lights.cue({"look": "Bright", "seconds": 5})
    await asyncio.sleep(0.1)
    lights.cue({"look": "The Storm"})
    await asyncio.sleep(0.3)
    assert lights.get(one)["state"]["brightness"] == 10 and lights.show.now
    for wrong in ({}, {"look": "Nothing"}, {"look": "Bright", "flash": True}, {"look": "Bright", "seconds": 61}, {"look": "Bright", "seconds": "x"}, {"flash": 1}, "flash"):
        with pytest.raises(LightError):
            lights.cue(wrong)
    lights.use_look(storm["id"], 3)
    await lights.close()


def lamp(light_id, name, kind="colour"):
    return {"id": light_id, "name": name, "kind": kind}


LAMPS = [lamp("a", "Desk lamp"), lamp("b", "Shelf"), lamp("c", "Salt and pepper"), lamp("d", "Lamp on the left")]


@pytest.mark.parametrize("said, what", [
    ("Blue", {"on": True, "mode": "colour", "hue": 240, "saturation": 100}), ("  sky   blue, 40% ", {"on": True, "brightness": 40, "mode": "colour", "hue": 200, "saturation": 80}),
    ("#FF8800", {"on": True, "mode": "colour", "hue": 32, "saturation": 100}), ("3200K", {"on": True, "mode": "white", "kelvin": 3200}),
    ("warm white 10%", {"on": True, "brightness": 10, "mode": "white", "kelvin": 2700}), ("30%", {"on": True, "brightness": 30}), ("off", {"on": False})])
def test_a_cue_that_is_a_colour(said, what):
    cue = cues.read(said, [], [], LAMPS, [])
    assert cue.change == what and cue.lights is None and not (cue.look or cue.animation or cue.motion or cue.effect)


def test_what_a_cue_can_say():
    """Names first, then colours, then animations, and the lights it is for."""
    def read(said):
        return cues.read(said, [{"name": "Blue"}, {"name": "Blue on Shelf"}], [{"name": "My waves"}], LAMPS, ["Candle", "Candle Multi", "Breathe"])
    assert read("blue").look["name"] == "Blue" and read("blue on shelf").look and read("my waves, 50%").animation["name"] == "My waves"
    assert read("blue on desk lamp").change["hue"] == 240
    for said, ids in (("Desk lamp", ["a"]), ("shelf and desk lamp", ["b", "a"]), ("Shelf, Salt and pepper, and Desk Lamp", ["b", "c", "a"]), ("lamp on the left", ["d"])):
        assert read(f"red on {said}").lights == ids
    moving = read("Breathe, red and #0000FF, 20% on Shelf")
    assert (moving.motion, moving.colours, moving.change, moving.lights) == ("breathe", ["#ff0000", "#0000ff"], {"on": True, "brightness": 20}, ["b"])
    assert read("travelling glow").motion == "glow" and read("candle multi red").effect == "Candle Multi" and read("candle").colours == []
    for wrong, why in (("Bleu", "called Bleu"), ("red on Desk", "no light called Desk"), ("red on shelf and Nothing", "shelf and Nothing"), ("breathe, bleu", "called"), ("blue 140%", "called"), ("", "called"), (None, "called"), ({}, "called")):
        with pytest.raises(cues.CueError, match=why):
            read(wrong)


async def test_a_cue_sets_a_colour_or_an_animation(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    await lights.rename(one, "Shelf")
    await lights.rename(two, "Window")
    lights.set(one, {"on": True, "brightness": 60, "effect": {"name": "Candle"}})
    lights.set(two, {"on": False})
    lights.cue({"look": "red"})
    state = lights.get(one)["state"]
    assert (state["mode"], state["hue"], state["brightness"], state["effect"]["name"]) == ("colour", 0, 60, "Solid") and not lights.get(two)["state"]["on"]
    lights.cue({"look": "blue, 30% on Window"})
    assert lights.get(one)["state"]["hue"] == 0 and (lights.get(two)["state"]["on"], lights.get(two)["state"]["brightness"]) == (True, 30)
    await idle(lights)
    assert row.state["seg"][1]["col"][0] == [0, 0, 255] and row.state["seg"][1]["fx"] == 0
    # An animation on both, and one of them leaves it for a colour of its own
    lights.cue({"look": "breathe, green"})
    assert set(lights.show.now["lights"]) == {one, two} and lights.show.now["colours"] == ["#00ff00"]
    lights.cue({"look": "40%"})
    assert lights.show.now and lights.get(one)["state"]["brightness"] == 40
    lights.cue({"look": "purple on Shelf"})
    assert lights.show.now["lights"] == [two] and lights.get(one)["state"]["hue"] == 277
    lights.cue({"look": "amber"})
    assert lights.show.now is None
    lights.cue({"look": "Candle, red and blue on Window"})
    assert lights.get(two)["state"]["effect"]["name"] == "Candle" and lights.get(two)["state"]["effect"]["colours"][0] == "#0000ff" and lights.get(two)["state"]["hue"] == 0
    # Slowly, on one, while the other goes its own way
    lights.cue({"look": "red on Shelf"})
    lights.cue({"look": "green on Shelf", "seconds": 0.4})
    lights.cue({"look": "10% on Window", "seconds": 0.4})
    await asyncio.sleep(0.2)
    assert 0 < lights.get(one)["state"]["hue"] < 120
    await until(lambda: lights.get(one)["state"]["hue"] == 120 and lights.get(two)["state"]["brightness"] == 10, "both to have come")
    lights.cue({"look": "flicker, orange", "seconds": 0.2})
    assert not lights.show.now
    await until(lambda: lights.show.now, "the animation")
    lights.cue({"look": "off"})
    assert lights.show.now is None and not any(x["state"]["on"] for x in lights.lights)
    for wrong in ("blue", "breathe", "Candle"):
        with pytest.raises(LightError):
            lights.cue({"look": wrong})
    await lights.close()


async def test_a_colour_cue_that_was_jumped_to_stands_on_its_look(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    await lights.rename(two, "Window")
    for i in (one, two):
        lights.set(i, {"on": True, "mode": "colour", "hue": 100, "saturation": 100, "brightness": 50})
    await lights.save_look("Calm")
    lights.set(one, {"hue": 300})
    now, undo = lights.get(one)["state"]["hue"], len(lights._back)
    lights.cue({"look": "red on Window", "before": ["Nothing", "blue", "Calm", "20% on Window"]})
    assert lights.get(one)["state"]["hue"] == 100 and (lights.get(two)["state"]["hue"], lights.get(two)["state"]["brightness"]) == (0, 20)
    assert len(lights._back) == undo + 1
    await lights.put_back()
    assert lights.get(one)["state"]["hue"] == now
    with pytest.raises(LightError):
        lights.cue({"look": "red", "before": "Calm"})
    said = lights.check_cues(["calm", "Bleu", "red on Window", "Candle"])
    assert list(said["unknown"]) == ["Bleu"] and said["looks"] == ["Calm"] and "Warm white" in said["colours"] and "Breathe" in said["animations"] and "Window" in said["lights"]
    await lights.close()


async def test_the_lights_go_back_when_a_read_with_marks_is_over(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    await lights.rename(two, "Window")
    lights.set(one, {"on": True, "mode": "colour", "hue": 100, "saturation": 100, "brightness": 50})
    lights.set(two, {"on": False})
    await asyncio.sleep(0)
    before, undo = {i: dict(lights.get(i)["state"]) for i in (one, two)}, len(lights._back)
    # Nothing to put back for a read that never had a mark, nor for another read's name
    assert not await lights.end_read("first") and not await lights.end_read(None)
    lights.cue({"look": "red", "read": "first"})
    lights.cue({"look": "blue, 30% on Window", "read": "first"})
    lights.cue({"look": "breathe, green", "read": "first"})
    assert lights.show.now and lights.get(two)["state"]["on"]
    assert not await lights.end_read("another") and lights.show.now
    assert await lights.end_read("first")
    assert lights.show.now is None and {i: dict(lights.get(i)["state"]) for i in (one, two)} == before
    await idle(lights)
    assert row.state["seg"][0]["col"][0] != [255, 0, 0] and not row.state["seg"][1]["on"]
    assert not await lights.end_read("first")      # only once
    # Put it back brings back what the last mark set
    assert len(lights._back) > undo
    await lights.put_back()
    assert lights.show.now and lights.get(two)["state"]["on"]
    lights.still()
    # Stopped part way, in the middle of a slow change and of a flash: back to before the first mark all the same
    await lights.end_read("first")
    lights.set(one, {"hue": 200})
    lights.set(two, {"on": False})
    await idle(lights)      # the strip has it all, so from here only the marks change them
    was = {i: dict(lights.get(i)["state"]) for i in (one, two)}
    lights.cue({"flash": True, "read": "second"})
    assert lights._read is None      # a flash goes back by itself
    lights.cue({"look": "red", "seconds": 5, "read": "second"})
    await until(lambda: lights.get(one)["state"]["hue"] != 200, "the slow change to be on its way")      # however slow this computer is
    lights.cue({"flash": True})
    assert await lights.end_read("second")
    assert {i: dict(lights.get(i)["state"]) for i in (one, two)} == was
    await asyncio.sleep(0.3)
    assert lights.get(one)["state"]["hue"] == 200
    # A read that changed nothing leaves Put it back alone, and a mark that can't be done keeps nothing
    undo = len(lights._back)
    with pytest.raises(LightError):
        lights.cue({"look": "Bleu", "read": "third"})
    assert lights._read is None
    lights.cue({"look": "on", "read": "third"})
    lights.set(two, {"on": False})
    undo = len(lights._back)
    assert not await lights.end_read("third") and len(lights._back) == undo
    for wrong in (5, "", "x" * 65):
        with pytest.raises(LightError):
            lights.cue({"look": "red", "read": wrong})
    await lights.close()


async def test_another_program_that_colours_the_strips_is_named(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    assert not lights.to_dict()["lights"][0]["strip"]["taken_over"]
    row.live = True
    await row.changed()
    await until(lambda: lights.to_dict()["lights"][0]["strip"]["taken_over"], "it to say so")
    await lights.close()


async def test_put_it_back(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    with pytest.raises(LightError):
        await lights.put_back()
    lights.animate({"motion": "swap", "seconds": 20})
    lights.set(one, {"effect": {"name": "Candle"}})
    lights.set_all(False)
    await idle(lights)
    await lights.put_back()
    await idle(lights)
    assert lights.get(one)["state"]["effect"]["name"] == "Candle" and row.state["seg"][0]["on"] and lights.show.now["lights"] == [two]
    await lights.put_back()
    assert lights.show.now["lights"] == [one, two]
    await lights.put_back()
    await idle(lights)
    assert lights.show.now is None and [s["fx"] for s in row.state["seg"]] == [0, 0, 0] and not row.state["seg"][0]["frz"]
    await lights.close()


async def test_a_slider_is_one_step_back(row, tmp_path, monkeypatch):
    monkeypatch.setattr(L, "TOGETHER", 5.0)
    lights, one = await strips(row, tmp_path, 0)
    for n in range(80, 20, -5):
        lights.set(one, {"brightness": n})
    with pytest.raises(LightError):
        lights.set(one, {"brightness": 500})
    assert len(lights._back) == 1
    await lights.put_back()
    assert lights.get(one)["state"]["brightness"] == 85
    await lights.close()


async def test_looks_have_the_effect_and_the_animation(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    lights.set(one, {"effect": {"name": "Candle", "speed": 20}})
    plain = await lights.save_look("Candle")
    lights.animate({"motion": "glow", "lights": [two], "colours": ["#ff8800"]})
    moving = await lights.save_look("Moving")
    lights.set(one, {"effect": {"name": "Solid"}})
    lights.use_look(plain["id"])
    await idle(lights)
    assert (row.state["seg"][0]["fx"], row.state["seg"][0]["sx"], lights.show.now) == (3, 51, None)
    await lights.close()

    again = Lights(tmp_path, lambda msg: None)
    again.watch()
    again.use_look(moving["id"])
    assert again.show.now["colours"] == ["#ff8800"] and again.show.now["lights"] == [two]
    await until(lambda: again.strip(again.get(one)), "the controller")
    # Saved again and undone, deleted and put back, and made from a scene: the animation comes along each time
    again.show.halt()
    undo = await again.look_again(moving["id"])
    assert again.look(moving["id"])["animation"] is None
    await again.restore_look(undo)
    await again.restore_look(await again.remove_look(moving["id"]))
    assert again.look(moving["id"])["animation"]["motion"] == "glow"
    scene = {"id": "s", "name": "Set", "project": "", "lights": moving["lights"], "animation": moving["animation"], "places": None, "live": "", "saved": 1}
    assert (await again.look_from(scene))["animation"]["motion"] == "glow"
    again.use_look(moving["id"])
    # A scene: the animation starts once the lights are there, and changing over ends the one before
    await again.fade({one: {**again.get(one)["state"], "brightness": 5}}, 0.05, {**again.show.now, "motion": "breathe"})
    assert again.show.now["motion"] == "breathe" and again.get(one)["state"]["brightness"] == 5
    await again.fade({}, 0.05)
    assert again.show.now
    await again.close()


async def test_it_goes_on_after_a_restart(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    lights.animate({"motion": "breathe", "seconds": 5})
    await until(lambda: row.painted > 2, "the animation")
    await lights.close()
    assert not row.state["seg"][0]["frz"]      # not left standing on its last picture
    painted = row.painted
    again = Lights(tmp_path, lambda msg: None)
    again.watch()
    await until(lambda: row.painted > painted, "the animation")
    await again.close()
    # Not if it was switched off meanwhile
    row.state["on"] = False
    third = Lights(tmp_path, lambda msg: None)
    third.watch()
    await until(lambda: third.strip(third.get(one)), "the controller")
    await asyncio.sleep(0.05)
    assert third.show.now is None and not third.get(one)["state"]["on"] and not row.state["on"]
    await third.close()


async def test_animations_by_name(row, tmp_path):
    lights, one, two = await strips(row, tmp_path, 0, 1)
    with pytest.raises(LightError):
        await lights.save_animation("Nothing on")
    frames = [{"seconds": 1, "lights": {one: ["#ff0000", "#0000ff"], "*": ["#00ff00"]}}, {"seconds": 1, "lights": {"*": ["#000000"]}}]
    lights.animate({"motion": "frames", "frames": frames, "lights": [one, two]})
    await until(lambda: row.painted > 2, "the animation")
    kept = await lights.save_animation("Mine")
    with pytest.raises(LookThere):
        await lights.save_animation("mine", {"motion": "glow"})
    lights.animate({"change": True, "seconds": 30, "motion": "glow"})
    assert lights.show.now["seconds"] == 30 and lights.show.now["lights"] == [one, two]
    lights.use_animation(kept["id"])
    assert lights.show.now["frames"][0]["lights"][one] == ["#ff0000", "#0000ff"]
    await lights.remove_animation(kept["id"])
    assert not lights.animations
    await lights.close()


async def test_removing_a_strip_lets_go_of_its_controller(row, tmp_path):
    lights, one = await strips(row, tmp_path, 0)
    lights.animate({"motion": "glow"})
    await lights.remove(one)
    assert not lights.controllers and lights.show.now is None and not row.sockets
    await lights.close()


async def test_the_web_api(row, tmp_path, aiohttp_client):
    manager = CameraManager(tmp_path / "config.json")
    client = await aiohttp_client(make_app(manager))

    async def do(method, path, body=None, status=200):
        answer = await client.request(method, path, json=body)
        assert answer.status == status, await answer.text()
        return await answer.json()
    found = await do("POST", "/api/lights/strips", {"url": row.url})
    assert [(s["name"], s["leds"], s["added"]) for s in found["strips"]] == [("Shelf strips 1", 81, False), ("Shelf strips 2", 83, False), ("Shelf strips 3", 100, False)]
    await do("POST", "/api/lights/strips", {"url": "http://8.8.8.8"}, 400)
    one = (await do("POST", "/api/lights/strips/add", {"url": row.url, "seg": 0}))["id"]
    await until(lambda: manager.lights.strip(manager.lights.get(one)), "the controller")
    can = await do("GET", f"/api/lights/{one}/effects")
    assert "Matrix" not in [e["name"] for e in can["effects"]] and "Lava" in can["palettes"] and can["listens"]
    await do("POST", f"/api/lights/{one}/state", {"effect": {"name": "Candle"}})
    await do("PUT", "/api/lights/places", {one: [0.1, 0.2, 0.6, 0.2]})
    await do("PUT", "/api/lights/places", {one: [0.1, 0.2, 3, 0.2]}, 400)
    await do("POST", "/api/lights/animate", {"motion": "glow"})
    await do("POST", "/api/lights/animate", {"motion": "jump"}, 400)
    await do("POST", "/api/lights/animate", {"change": True, "both": True})
    await do("POST", "/api/looks", {"name": "Storm"})
    await do("POST", "/api/lights/cue", {"look": "storm", "seconds": 0.1})
    await do("POST", "/api/lights/cue", {"look": "nope"}, 400)
    assert list((await do("POST", "/api/lights/cue/check", {"names": ["storm", "nope"]}))["unknown"]) == ["nope"]
    await do("POST", "/api/lights/cue/check", {"names": "storm"}, 400)
    assert not (await do("POST", "/api/lights/cue/end", {"read": "a read"}))["back"]
    await do("POST", "/api/lights/cue", {"look": "off", "read": "a read"})
    assert (await do("POST", "/api/lights/cue/end", {"read": "a read"}))["back"]
    await do("POST", "/api/lights/cue", {"look": "off", "read": 7}, 400)
    await do("POST", "/api/lights/cue", {"flash": True})
    await until(lambda: manager.lights.show.now, "the look")
    kept = (await do("POST", "/api/animations", {"name": "Glow"}))["id"]
    await do("POST", "/api/animations", {"name": "Glow"}, 409)
    await do("POST", "/api/lights/still")
    await do("POST", f"/api/animations/{kept}/use")
    now = await do("GET", "/api/lights")
    assert now["animation"]["name"] == "Glow" and now["places"][one] == [0.1, 0.2, 0.6, 0.2] and now["back"] > 2 and now["lights"][0]["state"]["effect"]["name"] == "Candle"
    await do("POST", "/api/lights/back")
    await do("DELETE", f"/api/animations/{kept}")
    await do("POST", f"/api/lights/{one}/strip", {"first": 1, "last": 40})
    assert row.state["seg"][0]["stop"] == 40


def test_reading_the_list_of_effects():
    found = {e["name"]: e for e in wled.read_effects(NAMES, ABOUT)}
    assert set(found) == {"Solid", "Blink", "Breathe", "Candle", "Tri Wipe", "Gravimeter"}
    assert found["Blink"]["labels"] == {"speed": "Speed", "intensity": "Duty cycle"} and found["Tri Wipe"]["colours"] == ["1", "2", "3"]
    assert found["Gravimeter"]["sound"] and not found["Candle"]["sound"] and found["Candle"]["id"] == 3
    assert "Matrix" in {e["name"] for e in wled.read_effects(NAMES, ABOUT, matrix=True)}


def test_a_message_never_is_longer_than_it_reads():
    import json
    worst = json.dumps({"udpn": {"nn": True}, "seg": [{"id": 31, "i": [9999, *["ffffff"] * wled.LEDS_IN_ONE]}]}, separators=(",", ":"))
    assert len(worst) <= wled.MOST_BYTES


def picture(**animation):
    row = {"left": (animate.spots([0, 0, 0.4, 0], 40), (1.0, 0.0, 0.0)), "lamp": (animate.spots([0.5, 0], 1), (0.0, 1.0, 0.0)), "right": (animate.spots([0.6, 0, 1, 0], 40), (0.0, 0.0, 1.0))}
    return Picture(animate.checked(animation), row)


def strength(rgb):
    return max(rgb)


def test_a_glow_travels_from_one_to_the_next():
    p = picture(motion="glow", seconds=10, depth=100, width=20, back=False)
    peaks = [max(("left", "lamp", "right"), key=lambda i: max(map(strength, p.show(i, t)))) for t in (3, 5, 7)]
    assert peaks == ["left", "lamp", "right"]
    along = [strength(c) for c in p.show("left", 3)]
    assert max(along) > 0.9 and min(along) < 0.7


def test_two_glows_go_opposite_ways():
    p = picture(motion="glow", seconds=10, depth=100, width=15, back=False, both=True, colours=["#ff0000", "#0000ff"])
    early, late = (([c[0] for c in p.show("left", t)], [c[2] for c in p.show("right", t)]) for t in (2.5, 7.5))
    assert max(early[0]) > 0.9 and max(early[1]) > 0.9      # the first comes from the left as the second comes from the right
    assert max(c[2] for c in p.show("left", 7.5)) > 0.9 and max(c[0] for c in p.show("right", 7.5)) > 0.9 and max(late[0]) < 0.3
    assert min(p.show("lamp", 5)[0][0::2]) > 0.4      # and they meet in the middle
    assert picture(motion="glow", both=True).show("left", 1)      # each in the light's own colour


def test_what_moves_through_frames_goes_on_at_one_speed():
    ramp = [{"seconds": 1, "lights": {"*": [f"#{v:02x}0000"]}} for v in (0, 50, 100, 150, 200, 250)] + [{"seconds": 2, "lights": {"*": ["#fa0000"]}}, {"seconds": 5, "lights": {"*": ["#000000"]}}]
    p = picture(motion="frames", frames=ramp)
    red = [p.show("lamp", 1.5 + i / 10)[0][0] * 255 for i in range(20)]
    steps = [b - a for a, b in zip(red, red[1:])]
    assert max(steps) < 5.5 and min(steps) > 4.5      # fading into each by itself would stop at every frame
    assert all(p.show("lamp", 5 + i / 10)[0][0] * 255 <= 250.01 for i in range(20))


def test_a_picture_in_few_letters():
    assert wled.in_rows(["aaaaaa"] * 5, None) == [[0, 5, "aaaaaa"]]
    assert wled.in_rows(["aaaaaa", "bbbbbb", *["cccccc"] * 4, "dddddd"], None) == [[0, "aaaaaa", "bbbbbb", 2, 6, "cccccc", 6, "dddddd"]] or \
        wled.in_rows(["aaaaaa", "bbbbbb", *["cccccc"] * 4, "dddddd"], None) == [[0, "aaaaaa", "bbbbbb", 2, 6, "cccccc", "dddddd"]]
    assert wled.in_rows(["aaaaaa", "bbbbbb", "cccccc"], ["aaaaaa", "xxxxxx", "cccccc"]) == [[1, "bbbbbb"]] and wled.in_rows(["aaaaaa"], ["aaaaaa"]) == []
    long = [f"{i:06x}" for i in range(400)]
    assert len(wled.in_rows(long, None)) == 3 and all(len(str(r)) < 1500 and isinstance(r[0], int) for r in wled.in_rows(long, None))


def test_one_dims_as_another_brightens_and_colours_swap():
    p = picture(motion="seesaw", seconds=9, depth=100)
    assert strength(p.show("left", 0)[0]) == 1 and strength(p.show("lamp", 0)[0]) < 0.3
    assert strength(p.show("left", 3)[0]) < 0.3 and strength(p.show("right", 3)[0]) == pytest.approx(1)
    p = picture(motion="swap", seconds=9)
    assert p.show("left", 0)[0] == (1, 0, 0) and p.show("left", 3)[0] == pytest.approx((0, 1, 0)) and p.show("lamp", 3)[0] == pytest.approx((0, 0, 1))


@pytest.mark.parametrize("motion", [m for m in animate.MOTIONS if m != "frames"])
@pytest.mark.parametrize("direction", animate.DIRECTIONS)
def test_nothing_jumps_or_goes_out_of_range(motion, direction):
    p = picture(motion=motion, direction=direction, seconds=10, depth=100)
    for light in p.lights:
        was = p.show(light, 0)
        for step in range(1, 250):
            now = p.show(light, step / 8)
            assert all(-1e-9 <= c <= 1 + 1e-9 for rgb in now for c in rgb)
            assert max(abs(a - b) for x, y in zip(was, now) for a, b in zip(x, y)) < 0.3
            was = now


def test_frames_run_into_each_other():
    p = picture(motion="frames", frames=[{"seconds": 2, "lights": {"left": ["#ff0000", "#0000ff"]}}, {"seconds": 2, "lights": {"*": ["#000000"]}}])
    first = p.show("left", 0)
    assert first[0] == (1, 0, 0) and first[-1] == (0, 0, 1) and first[20][0] == pytest.approx(0.49, abs=0.02)
    assert p.show("lamp", 0)[0] == (0, 1, 0)      # not named: its own colour
    assert p.show("left", 1)[0] == (0.5, 0, 0) and p.show("left", 2)[0] == (0, 0, 0) and p.show("left", 4)[0] == (1, 0, 0)


@pytest.mark.parametrize("wrong", [{"motion": "strobe"}, {"seconds": 0.1}, {"depth": "x"}, {"colours": ["red"]}, {"motion": "frames"}, {"lights": "all"}, {"speed": 3},
                                   {"motion": "frames", "frames": [{"seconds": 0.05, "lights": {"*": ["#000000"]}}] * 2}])
def test_an_animation_that_cant_be(wrong):
    with pytest.raises(AnimationError):
        animate.checked(wrong)


def test_places_for_lights_that_nobody_placed():
    at = animate.in_a_row([("a", True), ("b", False)])
    assert at["a"][2] < at["b"][0] and len(at["b"]) == 2
