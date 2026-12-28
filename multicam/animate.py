"""Animations that several lights share, by where each stands in the room. This is only the sum: what every light shows at a moment.
lights.py plays them.

A strip has as many places as it has LEDs, a lamp has one. A motion gives each place a strength (0 to 1) and a colour. So a glow can pass
from one strip to the next, and a lamp without effects of its own flickers along with the strip above it.

``frames`` is for one that a person, or their AI, made up: a colour for every light, or for points along a strip, at moments in time.
"""

from __future__ import annotations

import math
import re
from typing import Any

MOTIONS = ("flicker", "glow", "wave", "swap", "seesaw", "breathe", "frames")
DIRECTIONS = ("across", "down", "out")
SHORTEST, LONGEST = 1.0, 600.0      # seconds once round. Nothing here flashes
QUICKEST = 0.3                      # seconds between two frames
MOST_FRAMES, MOST_POINTS, MOST_COLOURS = 120, 300, 8
START: dict[str, Any] = {"name": "", "motion": "glow", "seconds": 12.0, "depth": 60, "width": 30, "colours": [], "direction": "across", "back": True, "both": False,
                         "lights": [], "frames": []}

RGB = tuple[float, float, float]
Spot = tuple[float, float]


class AnimationError(Exception):
    pass


def _colour(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise AnimationError("A colour looks like #ff8800")
    return value.lower()


def _number(value: Any, what: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise AnimationError(f"{what} must be from {low:g} to {high:g}")
    return value


def checked(data: Any, now: dict[str, Any] | None = None) -> dict[str, Any]:
    """An animation, in range. ``now``: the one that ``data`` changes."""
    if not isinstance(data, dict) or set(data) - set(START):
        raise AnimationError(f"An animation has any of {', '.join(START)}")
    out = {**START, **(now or {}), **data}
    if not isinstance(out["name"], str) or len(out["name"]) > 40:
        raise AnimationError("The name can be up to 40 letters")
    out["name"] = " ".join(out["name"].split())
    if out["motion"] not in MOTIONS:
        raise AnimationError(f"The motion is one of {', '.join(MOTIONS)}")
    if out["direction"] not in DIRECTIONS:
        raise AnimationError(f"The direction is one of {', '.join(DIRECTIONS)}")
    out["seconds"] = float(_number(out["seconds"], "seconds", SHORTEST, LONGEST))
    out["depth"], out["width"] = round(_number(out["depth"], "depth", 1, 100)), round(_number(out["width"], "width", 5, 100))
    for key in ("back", "both"):
        if not isinstance(out[key], bool):
            raise AnimationError(f"{key} is true or false")
    if not isinstance(out["colours"], list) or len(out["colours"]) > MOST_COLOURS:
        raise AnimationError(f"Up to {MOST_COLOURS} colours")
    out["colours"] = [_colour(c) for c in out["colours"]]
    if not isinstance(out["lights"], list) or not all(isinstance(x, str) and len(x) <= 40 for x in out["lights"]) or len(out["lights"]) > 100:
        raise AnimationError("lights are the ids of the lights that take part")
    out["lights"] = list(dict.fromkeys(out["lights"]))
    out["frames"] = _frames(out["frames"]) if out["motion"] == "frames" else []
    return out


def _frames(given: Any) -> list[dict[str, Any]]:
    if not isinstance(given, list) or not 2 <= len(given) <= MOST_FRAMES:
        raise AnimationError(f"frames needs 2 to {MOST_FRAMES} of them")
    out = []
    for f in given:
        if not isinstance(f, dict) or set(f) - {"seconds", "lights"} or not isinstance(f.get("lights"), dict) or not f["lights"]:
            raise AnimationError('A frame is {"seconds": until the next one, "lights": {a light\'s id, or "*" for the rest: [its colours]}}')
        lights = {}
        for light, colours in f["lights"].items():
            if not isinstance(colours, list) or not 1 <= len(colours) <= MOST_POINTS:
                raise AnimationError(f"A light has 1 to {MOST_POINTS} colours in a frame, spread evenly along a strip")
            lights[str(light)[:40]] = [_colour(c) for c in colours]
        out.append({"seconds": float(_number(f.get("seconds", 2), "seconds of a frame", QUICKEST, LONGEST)), "lights": lights})
    return out


def rgb(colour: str) -> RGB:
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))      # type: ignore[return-value]


def _tangent(before: float, after: float, h0: float, h1: float) -> float:
    """How fast a value changes at a frame, from how fast it does on either side: never past the frames' own values, and 0 where it turns round."""
    if before * after <= 0:
        return 0.0
    w0, w1 = 2 * h1 + h0, h1 + 2 * h0
    return (w0 + w1) / (w0 / before + w1 / after)


def mix(a: RGB, b: RGB, x: float) -> RGB:
    return tuple(p + (q - p) * x for p, q in zip(a, b))      # type: ignore[return-value]


def spots(place: list[float], count: int) -> list[Spot]:
    """Where each LED is, of a light at [x, y], or a strip from [x, y, to x, to y]."""
    if len(place) == 2 or count == 1:
        x, y = (place[0], place[1]) if len(place) == 2 else ((place[0] + place[2]) / 2, (place[1] + place[3]) / 2)
        return [(x, y)] * count
    (x, y, u, v), last = place, count - 1
    return [(x + (u - x) * i / last, y + (v - y) * i / last) for i in range(count)]


def in_a_row(lights: list[tuple[str, bool]]) -> dict[str, list[float]]:
    """Places for lights that nobody placed yet: side by side, a strip three times as wide as a lamp. [(id, is it a strip)]"""
    wide = sum(3 if strip else 1 for _, strip in lights) or 1
    out, x = {}, 0.0
    for light, strip in lights:
        w = (3 if strip else 1) / wide
        out[light] = [round(v, 3) for v in ((x + w * 0.05, 0.5, x + w * 0.95, 0.5) if strip else (x + w / 2, 0.5))]
        x += w
    return out


def _smooth(x: float) -> float:
    return x * x * (3 - 2 * x)


def _noise(x: float, seed: int = 0) -> float:
    """0 to 1, and never jumps."""
    def at(n: int) -> float:
        n = (n * 374761393 + seed * 668265263) & 0xFFFFFFFF
        n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
        return ((n ^ (n >> 16)) & 0xFFFF) / 0xFFFF
    whole = math.floor(x)
    return at(whole) + (at(whole + 1) - at(whole)) * _smooth(x - whole)


def _around(colours: list[RGB], x: float) -> RGB:
    """At ``x`` (once round is 1) of colours that run into each other."""
    at = (x % 1) * len(colours)
    n = int(at) % len(colours)
    return mix(colours[n], colours[(n + 1) % len(colours)], _smooth(at - int(at)))


class Picture:
    """An animation with the lights it is on. ``lights``: {id: (where each LED is, its own colour)}, in any order."""

    def __init__(self, animation: dict[str, Any], lights: dict[str, tuple[list[Spot], RGB]]) -> None:
        self.a, self.lights = animation, lights
        self.colours = [rgb(c) for c in animation["colours"]]
        self._curves: dict[str, tuple[int, list[Any]]] = {}      # light -> (the frame it is at, how each LED goes on from there)
        self.at = self._along()
        middle = {i: sum(at) / len(at) for i, at in self.at.items()}
        order = sorted(middle, key=lambda i: middle[i])
        self.turn = {i: n / len(order) for n, i in enumerate(order)}
        if animation["motion"] == "swap" and not self.colours:      # they pass on the colours they have
            self.colours = [lights[i][1] for i in order]
        if animation["motion"] == "wave" and len(self.colours) < 2:
            self.colours = self.colours + [lights[i][1] for i in order]

    def _along(self) -> dict[str, list[float]]:
        """How far each LED is along the way things move, from 0 to 1."""
        way = self.a["direction"]
        every = [s for at, _ in self.lights.values() for s in at]
        cx = (min(x for x, _ in every) + max(x for x, _ in every)) / 2
        cy = (min(y for _, y in every) + max(y for _, y in every)) / 2
        far = {i: [math.hypot(x - cx, y - cy) if way == "out" else y if way == "down" else x for x, y in at] for i, (at, _) in self.lights.items()}
        low, high = min(min(v) for v in far.values()), max(max(v) for v in far.values())
        return {i: [(v - low) / (high - low) if high - low > 1e-6 else 0.5 for v in at] for i, at in far.items()}

    def show(self, light: str, t: float) -> list[RGB]:
        """The colour of each LED ``t`` seconds in. Full strength is the brightness that the light is set to."""
        a, at, own = self.a, self.at[light], self.lights[light][1]
        seconds, low = a["seconds"], 1 - a["depth"] / 100
        colour = self.colours[0] if self.colours else own
        motion = a["motion"]
        if motion == "frames":
            return self._frame(light, t, len(at), own)
        if motion == "swap":
            now = _around(self.colours, self.turn[light] + t / seconds)
            return [now] * len(at)
        if motion == "wave":
            return [_around(self.colours, p * 0.999 - t / seconds) for p in at]
        if motion in ("seesaw", "breathe"):
            phase = t / seconds + (self.turn[light] if motion == "seesaw" else 0)
            colour = _around(self.colours, self.turn[light]) if len(self.colours) > 1 else colour
            return [self._dim(colour, low + (1 - low) * (0.5 + 0.5 * math.cos(2 * math.pi * phase)))] * len(at)
        if motion == "flicker":
            x = t / seconds
            same = 0.65 * _noise(x * 2, 1) + 0.35 * _noise(x * 5.3, 2)      # every light at once ...
            out = []
            for p in at:
                strength = min(1.0, 0.75 * same + 0.45 * _noise(p * 6 + x * 1.3, 3))      # ... and a little of its own along a strip
                base = mix(self.colours[1], colour, strength) if len(self.colours) > 1 else colour
                out.append(self._dim(base, low + (1 - low) * strength))
            return out
        # glow: from before the first light until past the last, so that it comes and goes
        width = a["width"] / 100
        way = 1 + 2 * width
        x = (t / seconds) % 1
        head = way * (0.5 - 0.5 * math.cos(2 * math.pi * x) if a["back"] else x) - width
        two = a["both"]      # the second glow goes the other way, in the second colour. The one after that is between them
        rest = self.colours[1 + two] if len(self.colours) > 1 + two else None
        other = self.colours[1] if two and len(self.colours) > 1 else colour
        out = []
        for p in at:
            strength = math.exp(-((p - head) / (width / 1.7)) ** 2)
            if two:
                second = math.exp(-((p - (1 - head)) / (width / 1.7)) ** 2)
                here = mix(colour, other, second / (strength + second)) if strength + second > 1e-9 else colour
                strength = 1 - (1 - strength) * (1 - second)
                out.append(self._dim(mix(rest, here, strength) if rest else here, low + (1 - low) * strength))
                continue
            out.append(self._dim(mix(rest, colour, strength) if rest else colour, low + (1 - low) * strength))
        return out

    @staticmethod
    def _dim(colour: RGB, strength: float) -> RGB:
        return tuple(c * strength for c in colour)      # type: ignore[return-value]

    def _frame(self, light: str, t: float, count: int, own: RGB) -> list[RGB]:
        frames = self.a["frames"]
        t %= sum(f["seconds"] for f in frames)
        n = 0
        while t >= frames[n]["seconds"] and n < len(frames) - 1:
            t -= frames[n]["seconds"]
            n += 1
        if self._curves.get(light, (-1, []))[0] != n:
            self._curves[light] = (n, self._curve(n, light, count, own))
        x = min(1.0, t / frames[n]["seconds"])
        # What moves goes on through a frame at the speed it has, where fading into each by itself would stop and start it every time
        go, there, end = x * (1 - x) ** 2, x * x * (3 - 2 * x), x * x * (x - 1)
        return [tuple(min(1.0, max(0.0, p + (q - p) * there + u * go + v * end)) for p, q, u, v in led)      # type: ignore[misc]
                for led in self._curves[light][1]]

    def _curve(self, n: int, light: str, count: int, own: RGB) -> list[Any]:
        """From frame ``n`` to the next, for each LED and each of its three colours: (from, to, its speed at the start, its speed at the end)."""
        frames, many = self.a["frames"], len(self.a["frames"])
        at = [self._points(frames[(n + i) % many], light, count, own) for i in (-1, 0, 1, 2)]
        h = [frames[(n + i) % many]["seconds"] for i in (-1, 0, 1)]
        out = []
        for four in zip(*at):
            led = []
            for w, p, q, z in zip(*four):
                before, now, after = (p - w) / h[0], (q - p) / h[1], (z - q) / h[2]
                led.append((p, q, _tangent(before, now, h[0], h[1]) * h[1], _tangent(now, after, h[1], h[2]) * h[1]))
            out.append(led)
        return out

    @staticmethod
    def _points(frame: dict[str, Any], light: str, count: int, own: RGB) -> list[RGB]:
        given = frame["lights"].get(light) or frame["lights"].get("*")
        points = [rgb(c) for c in given] if given else [own]
        if len(points) == 1 or count == 1:
            return [tuple(sum(p[i] for p in points) / len(points) for i in range(3))] * count      # type: ignore[list-item]
        out = []
        for i in range(count):
            at = i * (len(points) - 1) / (count - 1)
            n = min(int(at), len(points) - 2)
            out.append(mix(points[n], points[n + 1], at - n))
        return out
