"""The controller's focus point (web/focuspoint.js): where the cross is, for the camera and on the screen. Needs node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).parents[1] / "multicam" / "web"
SOURCE = (WEB / "focuspoint.js").read_text(encoding="utf-8")
FULL = {"left": 0, "top": 0, "right": 1600, "bottom": 900, "width": 1600, "height": 900}

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def js(expression):
    turned = "\n".join(re.findall(r"^const to(?:Screen|Camera) = .*$", (WEB / "picture.js").read_text(encoding="utf-8"), re.M))
    sums = SOURCE[SOURCE.index("function aimRange"):SOURCE.index("// ---------------------------------------------------------------- the camera")]
    code = f"const AIM_DEAD = {re.search(r'AIM_DEAD = ([0-9.]+)', SOURCE)[1]};\n{turned}\n{sums}\nconsole.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True, timeout=30).stdout)


@needs_node
@pytest.mark.parametrize("rot, right, down", [
    (0, (.6, .5), (.5, .6)), (90, (.5, .4), (.6, .5)), (180, (.4, .5), (.5, .4)), (270, (.5, .6), (.4, .5))])
def test_right_and_down_are_the_viewers(rot, right, down):
    """A picture turned clockwise: moving right on the screen is moving up in the camera's own frame, and so on."""
    whole = '{"u0": 0, "u1": 1, "v0": 0, "v1": 1}'
    assert js(f"aimMove({rot}, .5, .5, .1, 0, {whole})") == pytest.approx(right)
    assert js(f"aimMove({rot}, .5, .5, 0, .1, {whole})") == pytest.approx(down)


@needs_node
@pytest.mark.parametrize("rot, corner", [(0, (0, 0)), (90, (0, 1)), (180, (1, 1)), (270, (1, 0))])
def test_it_stops_at_the_edges_whichever_way_the_picture_is_turned(rot, corner):
    assert js(f'aimMove({rot}, .5, .5, -9, -9, {{"u0": 0, "u1": 1, "v0": 0, "v1": 1}})') == pytest.approx(corner)


@needs_node
def test_only_what_can_be_seen_of_the_picture():
    box = json.dumps(FULL)
    assert js(f"aimRange({box}, {box})") == {"u0": 0, "u1": 1, "v0": 0, "v1": 1}
    twice = json.dumps({"left": -800, "top": -450, "right": 2400, "bottom": 1350, "width": 3200, "height": 1800})
    assert js(f"aimRange({twice}, {box})") == {"u0": .25, "u1": .75, "v0": .25, "v1": .75}
    beside = json.dumps({"left": 500, "top": 0, "right": 1100, "bottom": 900, "width": 600, "height": 900})   # black beside it
    assert js(f"aimRange({beside}, {box})") == {"u0": 0, "u1": 1, "v0": 0, "v1": 1}


@needs_node
def test_the_dead_zone_and_what_is_left_of_the_stick():
    assert js("[aimStickOf(.1, .1), aimStickOf(1, 0), aimStickOf(0, -1), aimStickOf(.9, .9)]")[:3] == [[0, 0], [1, 0], [0, -1]]
    x, y = js("aimStickOf(.16, 0)")
    assert 0 < x < .02 and y == 0


def test_only_the_page_around_it_can_lend_or_take_back_the_stick():
    assert 'fromParent(e, "multicam-host") && typeof e.data.padStick === "boolean"' in SOURCE
    assert 'fromParent(e, "multicam-pad-capture") && e.data.on === false' in SOURCE
