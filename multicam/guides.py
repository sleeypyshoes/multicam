"""Guides: lines over a camera's preview (thirds, safe areas, frame lines, lines of your own). Every screen draws them;
the picture, the stream and the recording never change. Here only what is kept of them, and checked."""
from __future__ import annotations

import math
import re
from typing import Any

COLOURS = ("White", "Yellow", "Green", "Orange", "Accent")
WIDTHS = ("Thin", "Medium", "Thick")
SWITCHES = ("on", "thirds", "centre", "action", "title")
MOST = 12   # frames, or lines, of one camera
RATIO = re.compile(r"(\d{1,5}(?:\.\d{1,4})?):(\d{1,5}(?:\.\d{1,4})?)")


def _number(value: Any, lowest: float, highest: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lowest <= value <= highest:
        raise ValueError(f"{what} must be from {lowest:g} to {highest:g}")
    return value


def _ratios(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > MOST:
        raise ValueError(f"Send up to {MOST} frames")
    for name in value:
        match = RATIO.fullmatch(name) if isinstance(name, str) else None
        if not match or not float(match[2]) or not 0.2 <= float(match[1]) / float(match[2]) <= 5:
            raise ValueError("A frame is a width and height such as 16:9")
    return list(dict.fromkeys(value))


def checked(data: Any) -> dict[str, Any]:
    """The guides as sent by a screen, complete and in range. ValueError says what is wrong."""
    if not isinstance(data, dict):
        raise ValueError("Send guides")
    out: dict[str, Any] = {}
    for key in SWITCHES:
        if not isinstance(data.get(key, False), bool):
            raise ValueError(f"{key} is true or false")
        out[key] = data.get(key, False)
    out["frames"], out["own"] = _ratios(data.get("frames", [])), _ratios(data.get("own", []))
    out["shade"] = _number(data.get("shade", 50), 0, 100, "Shading")
    lines = data.get("lines", [])
    if not isinstance(lines, list) or len(lines) > MOST or not all(isinstance(x, dict) and x.get("dir") in ("h", "v") for x in lines):
        raise ValueError(f"Send up to {MOST} lines, each across (h) or down (v)")
    out["lines"] = [{"dir": x["dir"], "at": _number(x.get("at"), 0, 100, "A line's place")} for x in lines]
    for key, choices in (("colour", COLOURS), ("width", WIDTHS)):
        out[key] = data.get(key, choices[0])
        if out[key] not in choices:
            raise ValueError(f"{key} is one of {', '.join(choices)}")
    return out


def saved(data: Any) -> dict[str, Any] | None:
    """The guides from the settings file; None if there are none, or they're damaged."""
    try:
        return checked(data)
    except ValueError:
        return None
