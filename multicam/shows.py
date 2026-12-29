"""Plays an animation (animate.py) on the lights, and takes it off again.

A strip on a WLED controller gets a colour for each LED, as many times a second as it keeps up with. It shows each at once and never fades between
two, so with few of them a slow glow is seen to move in steps. Any other light gets one colour and brightness at a time, as
often as it can take: a Zigbee lamp about once a second, gliding in between. A plug can't take part.
"""

from __future__ import annotations

import asyncio
import colorsys
import copy
import logging
import time
from typing import TYPE_CHECKING, Any

from . import animate, wled
from .animate import AnimationError, Picture

if TYPE_CHECKING:
    from .lights import Lights

log = logging.getLogger(__name__)

PICTURES = 30               # a second at most, for a strip
FLASH, FLASH_ENDS = 0.12, 0.7           # seconds a flash is at its brightest, and then goes down
FLASH_AGAIN = 1.0           # seconds until the next: quicker than three a second can harm people
HOME_EVERY, HOME_ALL = 1.0, 0.25        # seconds between two settings of a lamp in Home Assistant, and between two of any of them
OTHER_EVERY = 0.4           # ... of any other light
SETTLES = 3.0               # seconds after the start in which a lamp may still say it is off
TRY_AGAIN = 10.0            # seconds until a light that didn't answer gets another go


class Show:
    def __init__(self, lights: "Lights") -> None:
        self._l = lights
        self.now: dict[str, Any] | None = None      # the animation, with the lights that are in it by name
        self.began = 0.0
        self._which = 0         # goes up with each start(), so that _play sees a change of the one that is on
        self._task: asyncio.Task | None = None
        self._busy: dict[str, asyncio.Task] = {}
        self._last: dict[str, tuple[Any, float]] = {}      # light id -> (what it was told, when the next may go)
        self._shown: list[float] = []               # when the strips got their last pictures
        self._over: Picture | None = None           # the animation as it is now, for a flash to come out of

    def has(self, light_id: str) -> bool:
        return self.now is not None and light_id in self.now["lights"]

    @property
    def settling(self) -> bool:
        return time.monotonic() - self.began < SETTLES

    def start(self, animation: dict[str, Any]) -> None:
        self.now = copy.deepcopy(animation)
        self._which += 1
        self.began = time.monotonic()
        self._last.clear()
        self.go_on()

    def go_on(self) -> None:
        if self.now and (self._task is None or self._task.done()):
            self._task = asyncio.get_running_loop().create_task(self._play(), name="lights-animation")

    def told_again(self, light_id: str) -> None:
        """It was set to something else meanwhile."""
        self._last.pop(light_id, None)

    @property
    def rate(self) -> float:
        """Pictures a second that the strips really got, over the last few seconds."""
        since = [t for t in self._shown if time.monotonic() - t < 3]
        return round((len(since) - 1) / (since[-1] - since[0]), 1) if len(since) > 2 and self.now else 0.0

    def colours(self, light: dict[str, Any]) -> list[animate.RGB] | None:
        """What each LED of it shows in the animation now."""
        return self._over.show(light["id"], time.monotonic() - self.began) if self.has(light["id"]) and self._over and light["id"] in self._over.lights else None

    def halt(self) -> list[str]:
        """No more pictures. The lights that were in it."""
        was, self.now = self.now, None
        task, self._task = self._task, None
        for t in (task, *self._busy.values()):
            if t:
                t.cancel()
        self._busy.clear()
        self._shown.clear()
        self._over = None
        return was["lights"] if was else []

    def leave(self, light_id: str) -> None:
        if self.now and light_id in self.now["lights"]:
            self.now["lights"].remove(light_id)
            task = self._busy.pop(light_id, None)
            if task:
                task.cancel()
            if not self.now["lights"]:
                self.halt()

    def _picture(self, lights: list[dict[str, Any]]) -> Picture:
        assert self.now
        places = self._l.places()
        on = {}
        for light in lights:
            strip = self._l.strip(light)
            place, count = places[light["id"]], strip.leds(light["strip"]["seg"]) if strip else 1
            on[light["id"]] = (animate.spots(place, count), tuple(c / 255 for c in wled.rgb_of(light["state"])))
        return Picture(self.now, on)

    async def _play(self) -> None:
        known: Any = None
        picture: Picture | None = None
        due = time.monotonic()
        while self.now:
            began = time.monotonic()
            due = max(due + 1 / PICTURES, began)      # one that took long isn't made up for by the next ones coming quicker
            pause = 0.0
            try:
                lights = [x for x in self._l.lights if x["id"] in self.now["lights"] and x["state"]["on"] and x["kind"] != "switch"]
                strips = {x["id"]: self._l.strip(x) for x in lights}
                key = [(x["id"], x["state"]["mode"], x["state"]["hue"], x["state"]["saturation"], x["state"]["kelvin"], x.get("place"),
                        strips[x["id"]] and strips[x["id"]].leds(x["strip"]["seg"])) for x in lights]
                if [self._which, *key] != known:
                    known, picture = [self._which, *key], self._picture(lights) if lights else None
                    self._over = picture
                if picture:
                    t = began - self.began
                    rows: dict[Any, dict[int, list[str]]] = {}
                    lamps = sum(1 for x in lights if not strips[x["id"]] and self._l.at_home(x))
                    for light in lights:
                        strip = strips[light["id"]]
                        if light["id"] in self._l.flashing:
                            continue
                        if strip:
                            rows.setdefault(strip, {})[light["strip"]["seg"]] = hexes(picture.show(light["id"], t))
                        else:
                            self._tell(light, picture, t, max(HOME_EVERY, lamps * HOME_ALL) if self._l.at_home(light) else OTHER_EVERY)
                    self._paint(rows)
            except Exception:  # noqa: BLE001 - one bad picture mustn't end it
                log.exception("an animation")
                pause = 2.0
            await asyncio.sleep(max(0.005, due - time.monotonic(), pause))

    def _paint(self, rows: dict[Any, dict[int, list[str]]]) -> None:
        """Each controller at its own speed: one that is still busy with the last picture goes without this one."""
        for strip, row in rows.items():
            busy = self._busy.get(strip.mac)
            if not busy or busy.done():
                self._busy[strip.mac] = asyncio.get_running_loop().create_task(self._put(strip, row), name=f"paint-{strip.mac}")

    async def _put(self, strip: Any, row: dict[int, list[str]]) -> None:
        try:
            if await strip.paint(row):
                self._shown = [*self._shown[-99:], time.monotonic()]
        except wled.StripError as exc:      # its connection is just gone, which says so by itself
            log.info("an animation: %s", exc)

    def _tell(self, light: dict[str, Any], picture: Picture, t: float, every: float) -> None:
        light_id, now = light["id"], time.monotonic()
        busy = self._busy.get(light_id)
        old, when = self._last.get(light_id, (None, 0.0))
        if now < when or (busy and not busy.done()):
            return
        # It gets there when the next one comes, so it is told where the others will be by then
        r, g, b = picture.show(light_id, t + every)[0]
        strength = max(r, g, b)
        state = {**{k: v for k, v in light["state"].items() if k != "effect"}, "on": True, "brightness": max(1, round(light["state"]["brightness"] * strength))}
        if light["kind"] == "colour" and (picture.colours or light["state"]["mode"] == "colour") and strength > 0:
            hue, saturation, _ = colorsys.rgb_to_hsv(r, g, b)
            state |= {"mode": "colour", "hue": round(hue * 360) % 360, "saturation": round(saturation * 100)}
        told = [state[k] for k in ("mode", "brightness", "hue", "saturation", "kelvin")]
        self._last[light_id] = (told, now + every)
        if told != old:
            self._busy[light_id] = asyncio.get_running_loop().create_task(self._send(light, state, every, old is None), name=f"animate-{light_id}")

    async def _send(self, light: dict[str, Any], state: dict[str, Any], every: float, first: bool) -> None:
        from .lights import LightError

        try:
            await self._l.send_now(light, state, first, every)
        except LightError as exc:
            self._last[light["id"]] = (None, time.monotonic() + TRY_AGAIN)
            self._l.lost(light, str(exc))


def hexes(colours: list[animate.RGB]) -> list[str]:
    """Rounded a little differently from one LED to the next, so that a slow change in dim light doesn't step on all of them at once."""
    return ["%02x%02x%02x" % tuple(min(255, max(0, int(c * 255 + ROUND[i % 4]))) for c in rgb) for i, rgb in enumerate(colours)]


ROUND = (0.5, 0.25, 0.75, 0.4)


__all__ = ["AnimationError", "Show"]
