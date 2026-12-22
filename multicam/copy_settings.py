"""Copy camera settings from one camera to another, as closely as each one allows.

Cameras offer different choices, so an exact copy isn't always possible. ISO,
shutter and aperture fall back to the closest choice within a third of a stop.
White balance is matched by meaning (Auto = AWB = Automatic, Tungsten =
Incandescent, ...) and colour temperatures by number: typed straight into a
camera that takes any value (its "kelvin" setting), else the nearest listed
one. Anything with no sensible match is skipped and reported, never silently
approximated.
"""

from __future__ import annotations

import math
import re
from typing import Any

from .cameras import Camera, CameraError
from .cameras.base import KELVIN_KEY, snap_kelvin

COPY_KEYS = ("iso", "shutter", "aperture", "white_balance")
MAX_STOPS = 0.34
MAX_KELVIN_GAP = 500   # furthest a listed colour temperature may be from the one copied
# These white balances are set up separately on each camera, so copying the name would mislead.
WB_NOT_COPIED = re.compile(r"custom|preset|memory|^0x|^\?", re.I)
# Names cameras use for the same white balance, by meaning.
WB_ALIASES = {
    "auto": ("auto", "awb", "automatic", "autowb", "autowhitebalance"),
    "daylight": ("daylight", "sunny", "sun", "fine", "fineweather"),
    "shade": ("shade", "shadow", "shady"),
    "cloudy": ("cloudy", "cloud", "overcast"),
    "tungsten": ("tungsten", "incandescent", "incandescentlight"),
    "flash": ("flash",),
    "underwater": ("underwater", "underwaterauto"),
    "kelvin": ("kelvin", "colortemperature", "colourtemperature", "choosecolortemperature", "colortemp", "k"),
}
WB_CANON = {alias: name for name, aliases in WB_ALIASES.items() for alias in aliases}
KELVIN_TEXT = re.compile(r"^\s*(\d{4,5}(?:\.\d+)?)\s*k?\s*$", re.I)


def stops(key: str, label: str) -> float | None:
    """A setting's position on a scale of stops, or None if it isn't a plain number."""
    try:
        if key == "iso":
            return math.log2(float(label))
        if key == "aperture":
            return 2 * math.log2(float(label.lstrip("Ff")))
        if key == "shutter":
            num, _, den = label.rstrip('"').partition("/")
            return math.log2(float(num) / float(den or 1))
    except (ValueError, ZeroDivisionError):
        pass
    return None


def best_match(key: str, value: str, options: list[str]) -> str | None:
    if value in options:
        return value
    want = stops(key, value)
    if want is None:
        return None
    near = [(abs(s - want), o) for o in options if (s := stops(key, o)) is not None]
    distance, option = min(near, default=(math.inf, ""))
    return option if distance <= MAX_STOPS else None


# ----- white balance ---------------------------------------------------------------
def parse_kelvin(label: str | None) -> int | None:
    """4500 from "4500K", "4500 K" or "4500"; None for anything that isn't a colour temperature."""
    m = KELVIN_TEXT.match(str(label or ""))
    if not m:
        return None
    k = float(m.group(1))
    return int(round(k)) if 1500 <= k <= 20000 else None


def wb_meaning(label: str) -> str:
    """"auto" for Auto/AWB/Automatic, and so on; otherwise the label lower-cased without punctuation."""
    plain = re.sub(r"[^a-z0-9]", "", label.lower())
    return WB_CANON.get(plain, plain)


def source_white_balance(camera: Camera) -> str | None:
    """The white balance to copy. A camera in its Kelvin mode gives its colour temperature instead."""
    value = camera.state.settings.get("white_balance")
    if value and wb_meaning(value) == "kelvin":
        e = camera.state.get_extra(KELVIN_KEY)
        k = parse_kelvin(str(e.get("value"))) if e else None
        return f"{k}K" if k else value
    return value


async def copy_white_balance(source_value: str, target: Camera) -> dict[str, Any]:
    """Set the target's white balance to match. Returns status ("copied"/"closest"/"skipped") and details."""
    options = target.state.options.get("white_balance") or []
    current = target.state.settings.get("white_balance")

    async def choose(option: str, status: str, note: str | None = None) -> dict[str, Any]:
        if current != option:
            await target.set_setting("white_balance", option)
        return {"status": status, "value": option, **({"note": note} if note else {})}

    if source_value in options:
        return await choose(source_value, "copied")
    meaning = wb_meaning(source_value)
    if meaning != "kelvin":
        same = next((o for o in options if wb_meaning(o) == meaning), None)
        if same:
            return await choose(same, "copied")
    kelvin = parse_kelvin(source_value)
    if kelvin is None:
        return {"status": "skipped", "reason": f"{source_value} isn't available"}

    # 1. a camera that takes any colour temperature (switching to its Kelvin mode if it has one)
    if (rng := target.kelvin_range()) is not None:
        lo, hi, step = rng
        used = snap_kelvin(kelvin, lo, hi, step)
        await target.set_setting(KELVIN_KEY, str(used))
        if used == kelvin:
            return {"status": "copied", "value": f"{used}K", "note": f"set to {used}K"}
        why = "lowest" if kelvin < lo else "highest" if kelvin > hi else "nearest"
        return {"status": "closest", "value": f"{used}K", "note": f"{why} {used}K"}
    # 2. a camera that lists colour temperatures
    listed = [(abs(k - kelvin), o) for o in options if (k := parse_kelvin(o)) is not None]
    if listed:
        gap, option = min(listed)
        if gap <= MAX_KELVIN_GAP:
            if gap == 0:
                return await choose(option, "copied")
            return await choose(option, "closest", f"nearest {option}")
        return {"status": "skipped", "reason": f"{source_value} is too far from anything this camera offers"}
    return {"status": "skipped", "reason": f"{source_value} isn't available (this camera has no colour temperature setting)"}


async def copy_settings(source: Camera, target: Camera, keys: list[str]) -> list[dict[str, Any]]:
    """Returns one result per setting: status is "copied", "closest" or "skipped"."""
    results = []
    for key in keys:
        value = source_white_balance(source) if key == "white_balance" else source.state.settings.get(key)

        def result(status: str, **extra: Any) -> None:
            results.append({"key": key, "status": status, "wanted": value, **extra})

        if target.held:
            result("skipped", reason="the camera is on hold")
            continue
        if not target.state.connected:
            result("skipped", reason="camera is offline" if target.enabled else "the camera is turned off")
            continue
        if not value or value in ("?", "--"):
            result("skipped", reason=f"{source.name} isn't reporting it")
            continue
        if key == "white_balance" and WB_NOT_COPIED.search(value):
            result("skipped", reason=f"{value} is set up separately on each camera")
            continue
        options = target.state.options.get(key) or []
        if not options and not (key == "white_balance" and target.kelvin_range()):
            result("skipped", reason="the camera won't let the app change it right now")
            continue
        try:
            if key == "white_balance":
                out = await copy_white_balance(value, target)
                status = out.pop("status")
                result(status, **out)
                continue
            match = best_match(key, value, options)
            if match is None:
                result("skipped", reason=f"{value} isn't available")
                continue
            if target.state.settings.get(key) != match:
                await target.set_setting(key, match)
        except CameraError as exc:
            result("skipped", reason=str(exc))
        except Exception as exc:  # noqa: BLE001 - one lost camera mustn't stop the others
            result("skipped", reason=f"the camera didn't respond ({exc.__class__.__name__})")
        else:
            result("copied" if match == value else "closest", value=match)
    return results
