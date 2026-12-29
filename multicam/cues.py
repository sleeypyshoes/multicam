"""What "[lights: ...]" in a script can say, beside the name of a saved look: a colour, a white, a brightness, off, or an animation, on all
the lights or on the ones it names. This only reads it. lights.py does it.

    blue        #ff8800, 40%        warm white        3200K        30%        off
    breathe     breathe, red and blue        Candle        a saved animation's name
    purple on Shelf strip and Desk lamp
"""

from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass, field
from typing import Any

COLOURS = {      # hue and saturation
    "red": (0, 100), "orange": (25, 100), "amber": (38, 100), "gold": (45, 90), "yellow": (55, 100), "lime": (85, 100), "green": (120, 100),
    "teal": (170, 100), "turquoise": (174, 80), "cyan": (185, 100), "sky blue": (200, 80), "blue": (240, 100), "indigo": (255, 100),
    "violet": (265, 100), "purple": (277, 100), "lavender": (265, 45), "magenta": (300, 100), "pink": (330, 65), "hot pink": (330, 100)}
WHITES = {"candlelight": 2000, "warm white": 2700, "tungsten": 3200, "neutral white": 4000, "white": 5600, "daylight": 5600, "cool white": 6500}
MOTIONS = {      # as the Lights page calls them, and as they are kept
    "flicker": "flicker", "travelling glow": "glow", "glow": "glow", "flowing colours": "wave", "wave": "wave", "swap colours": "swap", "swap": "swap",
    "take turns": "seesaw", "seesaw": "seesaw", "breathe": "breathe"}
OFFERED = ("Flicker", "Travelling glow", "Flowing colours", "Swap colours", "Take turns", "Breathe")
MOST_COLOURS = 8

_KELVIN = re.compile(r"(\d{4,5}) ?k")
_BRIGHT = re.compile(r"(?:^|[ ,]+)(\d{1,3}) ?%$")
_BETWEEN = re.compile(r" ?, ?and | ?, ?| and ")


class CueError(Exception):
    pass


@dataclass
class Cue:
    """One of ``look``, ``animation`` (a saved one), ``motion``, ``effect`` (a strip's own) or ``change`` (how the lights are set)."""
    look: dict[str, Any] | None = None
    animation: dict[str, Any] | None = None
    motion: str = ""
    effect: str = ""
    change: dict[str, Any] = field(default_factory=dict)      # with a motion or an effect: only how bright
    colours: list[str] = field(default_factory=list)          # of the motion or the effect
    lights: list[str] | None = None                           # their ids. None: it names none


def plain(said: Any) -> str:
    return " ".join(said.split()).casefold() if isinstance(said, str) else ""


def _called(name: str, among: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((x for x in reversed(among) if plain(x.get("name")) == name), None)


def _lights(said: str, lights: list[dict[str, Any]]) -> list[str] | None:
    """The ids of the lights in "Desk lamp, Shelf and Window". A name can have an "and" in it."""
    whole = [x["id"] for x in lights if plain(x["name"]) == said]
    if whole:
        return whole
    for m in _BETWEEN.finditer(said):
        first = [x["id"] for x in lights if plain(x["name"]) == said[:m.start()]]
        rest = _lights(said[m.end():], lights) if first else None
        if rest:
            return first + rest
    return None


def _colour(said: str) -> dict[str, Any] | None:
    if said in COLOURS:
        hue, saturation = COLOURS[said]
        return {"mode": "colour", "hue": hue, "saturation": saturation}
    if re.fullmatch(r"#[0-9a-f]{6}", said):
        hue, saturation, _ = colorsys.rgb_to_hsv(*(int(said[i:i + 2], 16) / 255 for i in (1, 3, 5)))
        return {"mode": "colour", "hue": round(hue * 360) % 360, "saturation": round(saturation * 100)}
    kelvin = WHITES.get(said) or ((m := _KELVIN.fullmatch(said)) and int(m[1]))
    return {"mode": "white", "kelvin": kelvin} if kelvin and 1000 <= kelvin <= 20000 else None


def _hex(said: str) -> str | None:
    """A colour in an animation. The whites there are mixed, so only plain white is one."""
    if said in COLOURS:
        hue, saturation = COLOURS[said]
        return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hsv_to_rgb(hue / 360, saturation / 100, 1))
    return "#ffffff" if said == "white" else "#ffb46b" if said == "warm white" else said if re.fullmatch(r"#[0-9a-f]{6}", said) else None


def _with_colours(said: str, names: list[str]) -> tuple[str, list[str]] | None:
    """"breathe, red and blue": which of the names it begins with, and the colours after it."""
    for name in sorted(names, key=len, reverse=True):
        if said == name:
            return name, []
        if name and said.startswith(name) and said[len(name)] in " ,":
            colours = [_hex(c) for c in _BETWEEN.split(said[len(name):].strip(" ,"))]
            if len(colours) <= MOST_COLOURS and all(colours):
                return name, colours      # type: ignore[return-value]
    return None


def _what(said: str, animations: list[dict[str, Any]], effects: list[str]) -> Cue | None:
    """Without the lights it is for."""
    saved = _called(said, animations)
    if saved:
        return Cue(animation=saved)
    if said in ("off", "on"):
        return Cue(change={"on": said == "on"})
    change: dict[str, Any] = {"on": True}
    bright = _BRIGHT.search(said)
    if bright and int(bright[1]) <= 100:
        change["brightness"], said = int(bright[1]), said[:bright.start()]
        if not said:
            return Cue(change=change)
        saved = _called(said, animations)
        if saved:
            return Cue(animation=saved, change=change)
    colour = _colour(said)
    if colour:
        return Cue(change={**change, **colour})
    motion = _with_colours(said, list(MOTIONS))
    if motion:
        return Cue(motion=MOTIONS[motion[0]], colours=motion[1], change=change)
    names = {plain(e): e for e in effects}
    effect = _with_colours(said, list(names))
    return Cue(effect=names[effect[0]], colours=effect[1][:3], change=change) if effect else None


def read(given: Any, looks: list[dict[str, Any]], animations: list[dict[str, Any]], lights: list[dict[str, Any]], effects: list[str]) -> Cue:
    """A look that is called just that always comes first, whatever its name says. CueError if it is nothing that can be done."""
    said = plain(given)
    look = _called(said, looks)
    if look:
        return Cue(look=look)
    cue = _what(said, animations, effects)
    if cue:
        return cue
    unknown = ""
    for m in reversed(list(re.finditer(r" on ", said))):
        cue = _what(said[:m.start()], animations, effects)
        if not cue:
            continue
        cue.lights = _lights(said[m.end():], lights)
        if cue.lights:
            return cue
        unknown = unknown or " ".join(given.split())[m.end():]
    if unknown:
        raise CueError(f"There is no light called {unknown[:40]}")
    raise CueError(f"There is no look, colour or animation called {' '.join(str(given).split())[:40]}")
