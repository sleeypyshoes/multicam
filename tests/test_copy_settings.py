"""White balance copying: by meaning, by colour temperature, and what each camera can take."""
import pytest

from multicam.cameras.base import Camera, CameraError, extra_setting
from multicam.copy_settings import copy_settings, parse_kelvin, source_white_balance, wb_meaning


class FakeCam(Camera):
    driver = "fake"

    def __init__(self, name, wb, options, kelvin=None, refuse=False):
        super().__init__(name, name, {})
        self.state.connected = True
        self.state.settings["white_balance"] = wb
        self.state.options["white_balance"] = list(options)
        self.sets = []
        self.refuse = refuse
        if kelvin:
            lo, hi, step, value = kelvin
            self.state.extra.append(extra_setting("kelvin", "Kelvin", "Exposure", "range", value=value,
                                                  min=lo, max=hi, step=step))

    async def set_setting(self, key, value):
        if self.refuse:
            raise CameraError("White balance: not available right now")
        self.sets.append((key, value))
        if key == "kelvin":
            self.state.get_extra("kelvin")["value"] = value
            self.state.settings["white_balance"] = "Kelvin" if "Kelvin" in self.state.options["white_balance"] \
                else f"{value}K"
        else:
            self.state.settings[key] = value


def action(wb="4500K"):     # Osmo Action 5 Pro: Auto + quick picks, any value in 100 K steps
    return FakeCam("Action", wb, ["Auto", "4400K", "4800K", "5600K"], kelvin=(2000, 10000, 100, "4500"))


def a7iii(wb="Auto", kelvin_value=None):   # A7 III: named modes plus Kelvin mode and its number
    return FakeCam("A7", wb, ["Auto", "Daylight", "Shade", "Cloudy", "Tungsten", "Underwater: Auto", "Kelvin",
                              "Preset 1"], kelvin=(2500, 9900, 100, kelvin_value))


async def wb(source, target):
    [r] = await copy_settings(source, target, ["white_balance"])
    return r


def test_parsing():
    assert parse_kelvin("4500K") == 4500 and parse_kelvin("4500 k") == 4500 and parse_kelvin("5600") == 5600
    assert parse_kelvin("Auto") is None and parse_kelvin("Preset 1") is None and parse_kelvin("2") is None
    assert wb_meaning("AWB") == wb_meaning("Automatic") == wb_meaning("auto") == "auto"
    assert wb_meaning("Incandescent") == wb_meaning("Tungsten")
    assert wb_meaning("Shadow") == wb_meaning("Shade")
    assert wb_meaning("Choose Color Temperature") == wb_meaning("Kelvin") == "kelvin"


async def test_kelvin_to_a_camera_that_takes_any_value():
    nano = FakeCam("Nano", "4400K", ["Auto", "4400K", "4800K"], kelvin=(2000, 10000, 100, "4400"))
    r = await wb(action("4500K"), nano)            # the screenshot's case: 4500K isn't a quick pick
    assert r["status"] == "copied" and r["value"] == "4500K" and r["note"] == "set to 4500K"
    assert nano.sets == [("kelvin", "4500")]


async def test_kelvin_to_a7iii_switches_its_kelvin_mode():
    a7 = a7iii()
    r = await wb(action("4500K"), a7)
    assert r["status"] == "copied" and a7.sets == [("kelvin", "4500")]
    assert a7.state.settings["white_balance"] == "Kelvin"
    r = await wb(action("4550K"), a7iii())         # not on the camera's 100 K step
    assert r["status"] == "closest" and r["note"] == "nearest 4600K"
    r = await wb(action("2000K"), a7iii())         # below the A7 III's range
    assert r["status"] == "closest" and r["note"] == "lowest 2500K"


async def test_kelvin_to_a_camera_with_only_a_list():
    listed = FakeCam("Listed", "Auto", ["Auto", "4400K", "4800K"])
    r = await wb(action("4500K"), listed)
    assert r["status"] == "closest" and r["value"] == "4400K" and r["note"] == "nearest 4400K"
    r = await wb(action("9000K"), FakeCam("Listed", "Auto", ["Auto", "4400K"]))
    assert r["status"] == "skipped" and "too far" in r["reason"]
    r = await wb(action("4500K"), FakeCam("Named", "Auto", ["Auto", "Daylight"]))
    assert r["status"] == "skipped" and "no colour temperature" in r["reason"]


async def test_named_white_balance_by_meaning():
    r = await wb(a7iii("Auto"), action("4500K"))
    assert r["status"] == "copied" and r["value"] == "Auto"
    target = FakeCam("Other", "Daylight", ["AWB", "Incandescent", "Shadow"])
    assert (await wb(a7iii("Tungsten"), target))["value"] == "Incandescent"
    assert (await wb(a7iii("Shade"), target))["value"] == "Shadow"
    assert (await wb(a7iii("Auto"), target))["value"] == "AWB"
    r = await wb(a7iii("Preset 1"), action())
    assert r["status"] == "skipped" and "separately" in r["reason"]
    r = await wb(a7iii("Underwater: Auto"), action())
    assert r["status"] == "skipped"


async def test_a7iii_in_kelvin_mode_copies_its_number():
    source = a7iii("Kelvin", kelvin_value="5200")
    assert source_white_balance(source) == "5200K"
    nano = FakeCam("Nano", "Auto", ["Auto", "4400K"], kelvin=(2000, 10000, 100, None))
    r = await wb(source, nano)
    assert r["status"] == "copied" and r["wanted"] == "5200K" and nano.sets == [("kelvin", "5200")]


async def test_a_refusal_is_reported():
    busy = FakeCam("Busy", "Auto", ["Auto", "4400K"], kelvin=(2000, 10000, 100, None), refuse=True)
    r = await wb(action("4500K"), busy)
    assert r["status"] == "skipped" and "not available right now" in r["reason"]


@pytest.mark.parametrize("already", [True, False])
async def test_nothing_sent_when_already_set(already):
    target = FakeCam("T", "Auto" if already else "Daylight", ["Auto", "Daylight"])
    await wb(a7iii("Auto"), target)
    assert target.sets == ([] if already else [("white_balance", "Auto")])
