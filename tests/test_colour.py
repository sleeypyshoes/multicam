"""How a camera records colour: picture profile, gamma and colour mode, whether it is in log, and the viewing LUT."""
import asyncio
import io
import os
from pathlib import Path

import pytest
from PIL import Image, ImageStat

from multicam import viewlut
from multicam.cameras import sony_crsdk, sony_settings
from multicam.cameras.base import CameraError, CameraState, extra_setting
from multicam.cameras.sony_crsdk import SonyCrSdkCamera
from multicam.colour import describe
from multicam.manager import CameraManager
from multicam.server import make_app

BRIDGE = str(Path(__file__).resolve().parents[1] / "tools" / "fake_crsdk_bridge.py")


async def wait_for(what, timeout=8.0):
    end = asyncio.get_running_loop().time() + timeout
    while not what():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.02)


def state(settings=None, **extra):
    return CameraState(settings=settings or {}, extra=[extra_setting(k, k, "Image", value=v) for k, v in extra.items()])


@pytest.mark.parametrize("extra, log, sure, lut", [
    (dict(picture_profile="Off", creative_look="ST"), False, True, None),
    (dict(picture_profile="PP8", pp_gamma="S-Log3", pp_colour_mode="S-Gamut3.Cine"), True, True, viewlut.SLOG3),
    (dict(picture_profile="PP9", pp_gamma="S-Log3", pp_colour_mode="S-Gamut3"), True, True, viewlut.SLOG3_WIDE),
    (dict(picture_profile="PP7", pp_gamma="S-Log2", pp_colour_mode="S-Gamut"), True, True, viewlut.SLOG2),
    (dict(picture_profile="PP8", pp_gamma="S-Cinetone", pp_colour_mode="S-Cinetone"), False, True, None),   # changed on the camera
    (dict(picture_profile="PP2", pp_gamma="S-Log3", pp_colour_mode="S-Gamut3.Cine"), True, True, viewlut.SLOG3),
    (dict(picture_profile="PP10", pp_gamma="HLG2", pp_colour_mode="BT.2020"), False, True, None),
    (dict(picture_profile="PP8"), True, False, viewlut.SLOG3),      # the camera doesn't give the gamma: as it is when new
    (dict(picture_profile="PP11"), False, False, None),
    (dict(picture_profile="PPLUT1", pp_gamma="S-Log3"), False, True, None),
    (dict(picture_profile="Off", log_shooting="Flexible ISO", log_gamut="S-Gamut3"), True, True, viewlut.SLOG3_WIDE),
    # The camera may already make its picture look normal: no second LUT on top
    (dict(picture_profile="PP8", pp_gamma="S-Log3", gamma_assist="On"), True, True, None),
])
def test_in_log_or_not(extra, log, sure, lut):
    got = describe(state(**extra))
    assert (got["log"], got["sure"], got["lut"]) == (log, sure, lut), got["text"]


def test_other_cameras():
    assert describe(state()) is None
    assert describe(state({"colour": "D-Log M"}))["log"] is True
    assert describe(state({"colour": "Normal"}))["log"] is False


def test_the_luts_hold_to_sonys_figures():
    # 18% grey and 90% white, from Sony's technical summaries of the curves
    assert viewlut.slog3(420 / 1023) == pytest.approx(0.18, abs=0.001)
    assert viewlut.slog3(598 / 1023) == pytest.approx(0.90, abs=0.005)
    assert viewlut.slog2(347 / 1023) == pytest.approx(0.18, abs=0.001)
    assert viewlut.slog2(582 / 1023) == pytest.approx(0.90, abs=0.005)
    for name, (_curve, matrix) in viewlut.BUILT_IN.items():
        assert all(sum(row) == pytest.approx(1, abs=0.0001) for row in matrix), name    # white stays white
        assert len(viewlut.table(name)) == viewlut.SIZE ** 3
    grey = Image.new("RGB", (32, 32), (105, 105, 105))      # 18% grey in S-Log3
    out = io.BytesIO()
    grey.save(out, "JPEG", quality=95)
    r, g, b = Image.open(io.BytesIO(viewlut.apply(out.getvalue(), viewlut.SLOG3))).getpixel((16, 16))
    assert abs(r - g) <= 2 and abs(g - b) <= 2 and 98 <= g <= 112     # Rec.709's 18% grey is 104


async def test_a7iv_gamma_and_colour_mode():
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": BRIDGE, "ip": "10.0.0.5"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.get_extra("picture_profile"))
        assert cam.to_dict()["state"]["colour"]["log"] is False
        await cam.set_setting("picture_profile", "PP8")
        colour = cam.to_dict()["state"]["colour"]
        assert colour["log"] and colour["text"] == "In log: S-Log3, S-Gamut3.Cine (PP8)" and colour["lut"] == viewlut.SLOG3
        await cam.set_setting("pp_gamma", "S-Cinetone")
        assert cam.state.get_extra("pp_gamma")["value"] == "S-Cinetone"
        assert cam.to_dict()["state"]["colour"]["log"] is False
        assert len(cam.state.get_extra("pp_saturation")["options"]) == 65
        await cam.set_setting("pp_black_level", "-3")
        assert cam.state.get_extra("pp_black_level")["value"] == "-3"
        assert cam.state.get_extra("pp_knee_point")["readonly"] and cam.state.get_extra("pp_knee_point")["value"] == "90%"
        await cam.set_setting("pp_knee_mode", "Manual")
        await cam.set_setting("pp_knee_point", "92.5%")
        assert cam.state.get_extra("pp_knee_point")["value"] == "92.5%"
        await cam.set_setting("kelvin", "4300")
        assert cam.state.settings["white_balance"] == "Kelvin" and cam.state.get_extra("kelvin")["value"] == "4300"
    finally:
        await cam.stop()


async def test_an_older_helper_still_tells_the_gamma(monkeypatch):
    monkeypatch.setitem(os.environ, "FAKE_OLD_HELPER", "1")
    monkeypatch.setattr(sony_crsdk, "OLD_HELPER_POLL", 0.1)
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {"bridge": BRIDGE, "ip": "10.0.0.5"})
    cam.start()
    try:
        await wait_for(lambda: cam.state.connected and cam.state.get_extra("picture_profile"))
        await asyncio.sleep(0.4)            # the profile is off: nothing to read yet, but it goes on looking
        await cam.set_setting("picture_profile", "PP8")
        assert cam.to_dict()["state"]["colour"]["sure"] is False     # only what a new camera has, until it has asked
        await wait_for(lambda: cam.state.get_extra("pp_gamma"))
        gamma = cam.state.get_extra("pp_gamma")
        inside = cam.state.get_extra("pp_saturation")
        assert inside["value"] == "-4" and inside["readonly"] and "build the Sony helper" in inside["hint"]
        assert gamma["value"] == "S-Log3" and gamma["readonly"] and "build the Sony helper" in gamma["hint"]
        assert cam.to_dict()["state"]["colour"]["sure"] is True
        with pytest.raises(CameraError, match="build the Sony helper"):
            await cam.set_setting("pp_gamma", "S-Cinetone")
        await cam.set_setting("picture_profile", "PP11")
        await wait_for(lambda: (cam.state.get_extra("pp_gamma") or {}).get("value") == "S-Cinetone")
    finally:
        await cam.stop()


def test_a_dump_with_strange_values_is_left_out():
    assert sony_settings.from_dump({"428": {"value": 77}, "436": {"value": 9}, "1": {"value": 1}}) == {
        "pp_colour_mode": {"value": 9, "writable": False, "values": [], "old_helper": True}}
    numbers = {"427": {"value": -3}, "428": {"value": 0x303}, "436": {"value": 8}}
    assert sony_settings.from_dump(numbers)["pp_black_level"]["value"] == -3
    assert "pp_black_level" not in sony_settings.from_dump({**numbers, "428": {"value": 77}})     # another SDK's numbers


def test_kelvin_is_shown_even_when_it_cant_be_set():
    cam = SonyCrSdkCamera("a7iv", "A7 IV", {})
    cam.apply_props({"white_balance": {"value": 0x100, "writable": True, "values": [0, 0x100]},
                     "kelvin": {"value": 5600, "writable": False, "values": []}})
    row = cam.state.get_extra("kelvin")
    assert row["type"] == "text" and row["value"] == "5600K" and row["readonly"]
    assert cam.kelvin_range() is None


async def test_stills_to_judge_by(aiohttp_client, tmp_path):
    mgr = CameraManager(tmp_path / "config.json")
    client = await aiohttp_client(make_app(mgr))
    got = await (await client.get("/api/luts")).json()
    assert got == {"luts": [], "built_in": list(viewlut.BUILT_IN)}
    text = await (await client.get(f"/api/luts/{viewlut.SLOG3}")).text()
    assert "LUT_3D_SIZE 33" in text and len(text.splitlines()) == 33 ** 3 + 2
    assert (await client.put(f"/api/luts/{viewlut.SLOG3}", data=text)).status == 400
    await mgr.add({"id": "s0", "name": "One", "driver": "simulated", "options": {"picture_profile": "PP8"}})
    cam = mgr.cameras[0]
    cid = cam.id
    await wait_for(lambda: cam.state.connected and cam.frames.latest)

    async def spread(query):
        data = await (await client.get(f"/snapshot/{cid}.jpg{query}")).read()
        return ImageStat.Stat(Image.open(io.BytesIO(data)).convert("L")).stddev[0]

    assert await spread("?view=1") > await spread("") * 1.3        # the log one is flat, the other isn't
    await client.post(f"/api/cameras/{cid}/setting", json={"key": "picture_profile", "value": "Off"})
    assert (await (await client.get("/api/state")).json())["cameras"][0]["state"]["colour"]["log"] is False
