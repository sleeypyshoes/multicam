"""Blinds, fans and air conditioning, through a person's own Home Assistant (homeassistant.py), beside the lights.

Only one that a person added is ever used. How each is now is what Home Assistant says, so nothing about that is kept here. A look or a scene
can have some of them, each only if the person ticked it. They make noise and change the light, so nothing here moves by itself while a camera
records, and a cue in a script never moves any. A blind that a part's look moved goes back to how it was when filming is over.

Garage doors, gates and doors are blinds to Home Assistant too ("covers"). Those are never offered (homeassistant.air_kind). A cover
that doesn't say what it is, is offered, and added once the person has said it is a blind (homeassistant.unsure).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import TYPE_CHECKING, Any

from .homeassistant import HomeError

if TYPE_CHECKING:
    from .lights import Lights

log = logging.getLogger(__name__)

MOST = 20
KINDS = ("blind", "fan", "air")
NEAR = 3               # of 100: a blind this near is where it was asked to be
STARTS = 12.0          # seconds before a blind that was asked to move must have begun
ARRIVES = 180.0        # ... and be there: some take minutes
LOOK_AGAIN = 1.0       # ... between two looks at whether a camera still records
MODES = {"cool": "Cooling", "heat": "Heating", "heat_cool": "Heating or cooling", "auto": "Automatic", "dry": "Drying", "fan_only": "Fan only"}
POSITION, OPEN_CLOSE, STOP = 4, 3, 8                       # in supported_features of a cover
SPEED = 1                                                  # ... of a fan
TEMPERATURE, TURN_ON = 1, 256                              # ... of a climate


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def can(kind: str, a: dict[str, Any]) -> dict[str, Any]:
    """What one can do: {position, stop} of a blind, {speed: percent of a step, or 0} of a fan, {modes, temp: [least, most, step] or None}."""
    features = int(a.get("supported_features") or 0)
    if kind == "blind":
        return {"position": bool(features & POSITION), "stop": bool(features & STOP)}
    if kind == "fan":
        step = a.get("percentage_step")
        return {"speed": (round(float(step), 2) if _number(step) and 0 < step <= 100 else 1.0) if features & SPEED else 0}
    ends = [a.get("min_temp"), a.get("max_temp")]
    step = a.get("target_temp_step")
    return {"modes": [m for m in a.get("hvac_modes") or [] if m in MODES],
            "temp": [*ends, step if _number(step) and step > 0 else 1] if features & TEMPERATURE and all(map(_number, ends)) and ends[0] < ends[1] else None}


def state_of(kind: str, said: dict[str, Any]) -> dict[str, Any]:
    s, a = said["s"], said["a"]
    if kind == "blind":
        at = a.get("current_position")
        return {"open": round(at) if _number(at) else 0 if s in ("closed", "closing") else 100}
    if kind == "fan":
        speed = a.get("percentage")
        return {"on": s == "on", **({"speed": round(speed)} if s == "on" and _number(speed) and speed else {})}
    return {"on": s in MODES, **({"mode": s} if s in MODES else {}), **({"temp": a["temperature"]} if _number(a.get("temperature")) else {})}


def checked(kind: str, given: Any, able: dict[str, Any] | None = None) -> dict[str, Any]:
    """A change as it can be sent. ``able``: what this one can do; without, as when a file is read, only the kind is known."""
    from .lights import LightError

    fields = {"blind": {"open"}, "fan": {"on", "speed"}, "air": {"on", "mode", "temp"}}[kind]
    if not isinstance(given, dict) or not given or set(given) - fields:
        raise LightError(f"This can have {', '.join(sorted(fields))}")
    if "on" in given and not isinstance(given["on"], bool):
        raise LightError("on is true or false")
    out = dict(given)
    for key, low in (("open", 0), ("speed", 1)):
        if key in out:
            if not _number(out[key]) or not low <= out[key] <= 100:
                raise LightError(f"{key} is a number from {low} to 100")
            out[key] = round(out[key])
    if "mode" in out and (not isinstance(out["mode"], str) or out["mode"] not in MODES or able and out["mode"] not in able["modes"]):
        raise LightError(f"mode is one of {', '.join(able['modes'] if able else MODES)}")
    if "temp" in out:
        low, high = (able["temp"] or [0, 0])[:2] if able else (-50, 150)
        if able and not able["temp"]:
            raise LightError("Its temperature can't be set")
        if not _number(out["temp"]) or not low <= out["temp"] <= high:
            raise LightError(f"temp is a number from {low:g} to {high:g}")
    if able and kind == "blind" and not able["position"] and out["open"] not in (0, 100):
        raise LightError("This blind only opens and closes, so open is 0 or 100")
    if able and "speed" in out and not able["speed"]:
        raise LightError("The speed of this fan can't be set")
    return out


def read_states(given: Any) -> dict[str, dict[str, Any]]:
    """Those of a look or a scene, from a file: {id: {kind, ...state}}. One that can't be read is left out."""
    from .lights import LightError

    out = {}
    for one, e in (given.items() if isinstance(given, dict) else ()):
        try:
            out[str(one)] = {"kind": e["kind"], **checked(e["kind"], {k: v for k, v in e.items() if k != "kind"})}
        except (LightError, KeyError, TypeError, AttributeError) as exc:
            log.error("left out of a look what can't be read (%r): %r", exc, e)
    return out


def commands(kind: str, to: dict[str, Any], now: dict[str, Any], able: dict[str, Any], a: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """[(domain, service, data)] that make it so."""
    if kind == "blind":
        if able["position"]:
            return [("cover", "set_cover_position", {"position": to["open"]})]
        return [("cover", "open_cover" if to["open"] else "close_cover", {})]
    if to.get("on") is False:
        return [("fan", "turn_off", {})] if kind == "fan" else [("climate", "set_hvac_mode", {"hvac_mode": "off"})]
    if kind == "fan":
        if "speed" in to and able["speed"]:
            return [("fan", "set_percentage" if now["on"] else "turn_on", {"percentage": to["speed"]})]
        return [("fan", "turn_on", {})] if to.get("on") and not now["on"] else []
    out: list[tuple[str, str, dict[str, Any]]] = []
    if "mode" in to and to["mode"] != now.get("mode") and (now["on"] or to.get("on")):
        out.append(("climate", "set_hvac_mode", {"hvac_mode": to["mode"]}))
    elif to.get("on") and not now["on"]:
        if int(a.get("supported_features") or 0) & TURN_ON:
            out.append(("climate", "turn_on", {}))
        elif able["modes"]:
            out.append(("climate", "set_hvac_mode", {"hvac_mode": "cool" if "cool" in able["modes"] else able["modes"][0]}))
    if "temp" in to and able["temp"] and to["temp"] != now.get("temp"):
        out.append(("climate", "set_temperature", {"temperature": to["temp"]}))
    return out


class Air:
    """``self.all``: [{id, entity, name, kind}], kept in lights.json."""

    def __init__(self, lights: "Lights") -> None:
        self._lights = lights
        self.all: list[dict[str, str]] = []
        self.recording = lambda: False                     # whether a camera records, or may
        self._to: dict[str, dict[str, Any]] = {}           # where each is going
        self._problem: dict[str, str] = {}
        self._work: dict[str, asyncio.Task] = {}
        self._before: dict[str, dict[str, Any]] = {}       # how the blinds were before filming moved them
        self._returning: asyncio.Task | None = None

    def read(self, given: Any) -> None:
        self.all = []
        for e in given if isinstance(given, list) else []:
            try:
                if e["kind"] in KINDS:
                    self.all.append({k: str(e[k]) for k in ("id", "entity", "name", "kind")})
            except (KeyError, TypeError) as exc:
                log.error("left out a blind or a fan that can't be read (%r): %r", exc, e)

    def entities(self) -> set[str]:
        return {x["entity"] for x in self.all}

    def _said(self, one: dict[str, str]) -> dict[str, Any] | None:
        home = self._lights.home
        return home.states.get(one["entity"]) if home and not home.why_not(one["entity"]) else None

    def state(self, one: dict[str, str]) -> dict[str, Any] | None:
        """How it is now. None: nobody knows."""
        said = self._said(one)
        return state_of(one["kind"], said) if said else None

    def to_list(self) -> list[dict[str, Any]]:
        out = []
        for one in self.all:
            said, home = self._said(one), self._lights.home
            out.append({"id": one["id"], "name": one["name"], "kind": one["kind"], "state": self.state(one), "can": can(one["kind"], said["a"]) if said else None,
                        "to": self._to.get(one["id"]), "moving": said["s"] if said and said["s"] in ("opening", "closing") else "",
                        "problem": (home.why_not(one["entity"]) if home else "Home Assistant isn't used here") or self._problem.get(one["id"], ""),
                        "warm": said["a"].get("current_temperature") if said and one["kind"] == "air" else None})
        return out

    def get(self, which: str) -> dict[str, str]:
        from .lights import LightError

        one = next((x for x in self.all if x["id"] == which), None)
        if not one:
            raise LightError("That isn't here any more")
        return one

    # ----- adding and removing --------------------------------------------------------
    async def add(self, found: dict[str, Any]) -> dict[str, str]:
        from .lights import LightError, text

        if found["entity"] in self.entities():
            raise LightError("That is here already")
        if len(self.all) >= MOST:
            raise LightError(f"Up to {MOST} blinds, fans and air conditioners")
        one = {"id": uuid.uuid4().hex[:8], "entity": found["entity"], "name": text(found["name"][:40], "The name"), "kind": found["kind"]}
        self.all.append(one)
        await self._lights.save()
        await self._lights._home().picks_changed()
        self._lights.changed()
        return one

    async def rename(self, which: str, name: Any) -> None:
        from .lights import text

        self.get(which)["name"] = text(name, "The name")
        await self._lights.save()
        self._lights.changed()

    async def remove(self, which: str) -> None:
        """It stays as it is, and in Home Assistant."""
        one = self.get(which)
        self._end(which)
        self._before.pop(which, None)
        self.all.remove(one)
        for look in self._lights.looks:
            look.get("air", {}).pop(which, None)
        await self._lights.save()
        if self._lights.home:
            await self._lights.home.picks_changed()
        self._lights.changed()

    # ----- by hand --------------------------------------------------------------------
    def set(self, which: str, change: Any) -> None:
        """Somebody asked for this one, so also while a camera records. {stop: true} stops a blind where it is."""
        from .lights import LightError

        one, home = self.get(which), self._lights._home()
        why = home.why_not(one["entity"])
        if why:
            raise LightError(why)
        able = can(one["kind"], home.states[one["entity"]]["a"])
        if one["kind"] == "blind" and change == {"stop": True}:
            if not able["stop"]:
                raise LightError("This blind can't be stopped on its way")
            self._before.pop(which, None)
            self._start(one, None)
            return
        change = checked(one["kind"], change, able)
        self._before.pop(which, None)      # it is as a person wants it now
        self._start(one, change)

    # ----- looks, scenes and parts ------------------------------------------------------
    def now(self, ids: Any) -> dict[str, dict[str, Any]]:
        """How these are, for a look."""
        from .lights import LightError

        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise LightError("air is a list of ids")
        out = {}
        for which in ids:
            one = self.get(which)
            state = self.state(one)
            if state is None:
                raise LightError(f"{one['name']} isn't answering, so a look can't have it now. Leave it out, or try again")
            out[which] = {"kind": one["kind"], **state}
        return out

    def use(self, states: dict[str, dict[str, Any]] | None, filming: bool = False) -> tuple[dict[str, dict[str, Any]], list[str]]:
        """As a look has them. ``filming``: for a part, so the blinds go back afterwards. ({those that change: how they were}, what to say)"""
        from .lights import LightError

        was: dict[str, dict[str, Any]] = {}
        notes: list[str] = []
        for one in self.all:
            to = (states or {}).get(one["id"])
            if not to or to["kind"] != one["kind"]:
                continue
            to = {k: v for k, v in to.items() if k != "kind"}
            now, said = self.state(one), self._said(one)
            if now is None or said is None:
                notes.append(f"{one['name']} isn't answering")
                continue
            if self._there(one["kind"], to, now) and one["id"] not in self._to:
                continue
            if self.recording():
                notes.append(f"{one['name']} stays as it is while a camera records")
                continue
            try:
                to = checked(one["kind"], to, can(one["kind"], said["a"]))
            except LightError as exc:
                notes.append(f"{one['name']}: {exc}")
                continue
            was[one["id"]] = {"kind": one["kind"], **now}
            if filming and one["kind"] == "blind":
                self._stay()
                self._before.setdefault(one["id"], was[one["id"]])
            self._start(one, to)
            notes.append(f"{one['name']} is {'opening' if to['open'] > now['open'] else 'closing'}. Wait for it before you record" if one["kind"] == "blind" else f"{one['name']} is {'on' if to.get('on') else 'off'}")
        return was, notes

    @staticmethod
    def _there(kind: str, to: dict[str, Any], now: dict[str, Any]) -> bool:
        if kind == "blind":
            return abs(to["open"] - now["open"]) <= NEAR
        if to.get("on") is False:
            return not now["on"]
        return all(now.get(k) == v for k, v in to.items())

    def filming(self, on: bool) -> None:
        """A part is filmed, or not any more: then the blinds that it moved go back, once no camera records."""
        if on:
            self._stay()
        elif self._before and (self._returning is None or self._returning.done()):
            self._returning = asyncio.get_running_loop().create_task(self._go_back(), name="blinds-go-back")

    def _stay(self) -> None:
        if self._returning:
            self._returning.cancel()
            self._returning = None

    async def _go_back(self) -> None:
        while self.recording():
            await asyncio.sleep(LOOK_AGAIN)
        before, self._before = self._before, {}
        self.use(before)

    # ----- one at a time ----------------------------------------------------------------
    def _end(self, which: str) -> None:
        self._to.pop(which, None)
        self._problem.pop(which, None)
        task = self._work.pop(which, None)
        if task:
            task.cancel()

    def _start(self, one: dict[str, str], to: dict[str, Any] | None) -> None:
        """``to`` None: stop."""
        which, going = one["id"], self._to.get(one["id"])
        if to is not None and going and one["kind"] != "blind" and False not in (to.get("on"), going.get("on")):      # two sliders soon after each other
            to = {**going, **to}
        self._end(which)
        if to is not None:
            self._to[which] = to
        self._work[which] = asyncio.get_running_loop().create_task(self._do(one, to), name=f"air-{which}")
        self._lights.changed()

    async def _do(self, one: dict[str, str], to: dict[str, Any] | None) -> None:
        home, which, me = self._lights._home(), one["id"], asyncio.current_task()
        problem = ""
        try:
            if to is None:
                await home.call(one["entity"], "cover", "stop_cover", {})
                return
            await asyncio.sleep(0.1)      # a slider that still moves starts this anew
            said = self._said(one)
            if not said:
                raise HomeError(home.why_not(one["entity"]))
            now = state_of(one["kind"], said)
            for domain, service, data in commands(one["kind"], to, now, can(one["kind"], said["a"]), said["a"]):
                await home.call(one["entity"], domain, service, data)
            if one["kind"] == "blind" and not said["a"].get("assumed_state"):
                problem = await self._arrives(one, to, now)
        except HomeError as exc:
            problem = str(exc)
        finally:
            if self._work.get(which) is me:
                self._work.pop(which)
                self._to.pop(which, None)
                if problem:
                    self._problem[which] = problem
                    log.info("%s: %s", one["name"], problem)
                self._lights.changed()

    async def _arrives(self, one: dict[str, str], to: dict[str, Any], was: dict[str, Any]) -> str:
        """Waits for a blind. What is wrong if it doesn't get there, or ""."""
        began, moved = asyncio.get_running_loop().time(), False
        while (took := asyncio.get_running_loop().time() - began) < ARRIVES:
            said = self._said(one)
            if said:
                now, moving = state_of("blind", said), said["s"] in ("opening", "closing")
                moved = moved or moving or now != was
                if self._there("blind", to, now) and not moving:
                    return ""
                if not moved and took > STARTS:
                    return "It didn't move. Is it stuck, or is its battery empty?"
            await asyncio.sleep(0.25)
        return "It didn't get all the way there"

    async def close(self) -> None:
        self._stay()
        work, self._work = list(self._work.values()), {}
        self._to.clear()
        for task in work:
            task.cancel()
        await asyncio.gather(*work, return_exceptions=True)


