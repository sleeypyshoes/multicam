"""Plays an animation (animate.py) on the lights, and takes it off again.

A strip on a WLED controller gets a colour for each LED, a few times a second. Any other light gets one colour and brightness at a time, as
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

PICTURES = 8                # a second, for a strip
MESSAGES = 24               # a second, for one controller
HOME_EVERY, HOME_ALL = 1.0, 0.25        # seconds between two settings of a lamp in Home Assistant, and between two of any of them
OTHER_EVERY = 0.4           # ... of any other light
SETTLES = 3.0               # seconds after the start in which a lamp may still say it is off
TRY_AGAIN = 10.0            # seconds until a light that didn't answer gets another go


class Show:
    def __init__(self, lights: "Lights") -> None:
        self._l = lights
        self.now: dict[str, Any] | None = None      # the animation, with the lights that are in it by name
        self.began = 0.0
        self._task: asyncio.Task | None = None
        self._busy: dict[str, asyncio.Task] = {}
        self._last: dict[str, tuple[Any, float]] = {}      # light id -> (what it was told, when the next may go)

    def has(self, light_id: str) -> bool:
        return self.now is not None and light_id in self.now["lights"]

    @property
    def settling(self) -> bool:
        return time.monotonic() - self.began < SETTLES

    def start(self, animation: dict[str, Any]) -> None:
        self.now = copy.deepcopy(animation)
        self.began = time.monotonic()
        self._last.clear()
        self.go_on()

    def go_on(self) -> None:
        if self.now and (self._task is None or self._task.done()):
            self._task = asyncio.get_running_loop().create_task(self._play(), name="lights-animation")

    def halt(self) -> list[str]:
        """No more pictures. The lights that were in it."""
        was, self.now = self.now, None
        task, self._task = self._task, None
        for t in (task, *self._busy.values()):
            if t:
                t.cancel()
        self._busy.clear()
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
        while self.now:
            began = time.monotonic()
            pause = 1 / PICTURES
            try:
                lights = [x for x in self._l.lights if x["id"] in self.now["lights"] and x["state"]["on"] and x["kind"] != "switch"]
                strips = {x["id"]: self._l.strip(x) for x in lights}
                key = [(x["id"], x["state"]["mode"], x["state"]["hue"], x["state"]["saturation"], x["state"]["kelvin"], x.get("place"),
                        strips[x["id"]] and strips[x["id"]].leds(x["strip"]["seg"])) for x in lights]
                if key != known:
                    known, picture = key, self._picture(lights) if lights else None
                if picture:
                    t = began - self.began
                    messages: dict[Any, int] = {}
                    lamps = sum(1 for x in lights if not strips[x["id"]] and self._l.at_home(x))
                    for light in lights:
                        strip = strips[light["id"]]
                        if strip:
                            messages[strip] = messages.get(strip, 0) + 1 + strip.leds(light["strip"]["seg"]) // wled.LEDS_IN_ONE
                            await self._paint(light, strip, picture.show(light["id"], t))
                        else:
                            self._tell(light, picture, t, max(HOME_EVERY, lamps * HOME_ALL) if self._l.at_home(light) else OTHER_EVERY)
                    pause = max(pause, *(n / MESSAGES for n in messages.values())) if messages else pause
            except wled.StripError as exc:      # its connection is just gone, which says so by itself
                log.info("an animation: %s", exc)
            except Exception:  # noqa: BLE001 - one bad picture mustn't end it
                log.exception("an animation")
                pause = 2.0
            await asyncio.sleep(max(0.02, pause - (time.monotonic() - began)))

    async def _paint(self, light: dict[str, Any], strip: Any, colours: list[animate.RGB]) -> None:
        if strip.busy:
            return
        new = ["%02x%02x%02x" % tuple(round(c * 255) for c in rgb) for rgb in colours]
        old, _ = self._last.get(light["id"], (None, 0))
        if new != old:
            self._last[light["id"]] = (new, 0)
            await strip.paint(light["strip"]["seg"], new)

    def _tell(self, light: dict[str, Any], picture: Picture, t: float, every: float) -> None:
        light_id, now = light["id"], time.monotonic()
        busy = self._busy.get(light_id)
        old, when = self._last.get(light_id, (None, 0.0))
        if now < when or (busy and not busy.done()):
            return
        # It gets there when the next one comes, so it is told where the others will be by then
        r, g, b = picture.show(light_id, t + every)[0]
        strength = max(r, g, b)
        state = {**light["state"], "on": True, "brightness": max(1, round(light["state"]["brightness"] * strength))}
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


__all__ = ["AnimationError", "Show"]
