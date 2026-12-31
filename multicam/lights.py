"""Studio lights: on and off, brightness, white and colour, and looks (how every light was set) to bring back.

SmallRig lights that work with the SmallGoGo app, and Aputure ones that work with Sidus Link, are Bluetooth Mesh lights. A light belongs to
one network at a time, so it must leave its app before it can be added here; removing it here frees it again. One Bluetooth connection reaches
all of them, of either make. The network is in vendor/meshlight, with SmallRig's commands, and Aputure's commands are in vendor/sidus. Neither is
the maker's own documentation: see docs/lights.md for what was tried on which light.

Files beside the config: lights.json (names, how they are set, looks), removed.json (gone.py) and lights-mesh.json (the keys of our light network: without it
every light has to be reset). Pretend lights, in a demo, need no Bluetooth.

Lights that a person's Home Assistant controls can be among them (homeassistant.py), and so can those of plug-ins (kit/), and LED strips
with effects (wled.py). Any of them can share an animation (animate.py, shows.py).
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import animate, cues, homeassistant, wled
from .air import Air, read_states
from .batteries import PI, Batteries
from .gone import CHANGED, DELETED, LOOK, Gone, free_name
from .homeassistant import Home, HomeError
from .kit import Kit, KitError
from . import shows, tubes
from .shows import SETTLES, AnimationError, Show
from .wled import Controller, StripError

log = logging.getLogger(__name__)

MOST_LIGHTS, MOST_LOOKS, MOST_ANIMATIONS, MOST_BACK = 24, 100, 100, 20
ONLY_SCENES = {"places", "live", "seconds", "plays", "pictures", "room", "saved"}      # what a scene has and a look doesn't (scenes.py)
KELVIN = {"colour": (2700, 10000), "white": (2700, 6500)}      # RC 100C and RC 100B, from SmallRig's pages
APUTURE = [2000, 10000]      # the MT Pro's, from its manual. A light with less stops at its own end
KINDS = (*KELVIN, "dim", "switch")      # those from Home Assistant can also be a lamp that only dims, or one that is only on or off
RANGES = {"brightness": (0, 100), "hue": (0, 360), "saturation": (0, 100)}
START = {"on": True, "mode": "white", "brightness": 50, "kelvin": 5600, "hue": 0, "saturation": 100}
GAP = 0.08             # seconds between two commands to one light while a slider moves
SETTLED = 0.5          # ... without a change before the light is asked how it is set
AFTER_ON = 0.6         # an RC 120B leaves out a command that comes right after "on"
TRUST = 30.0           # seconds our idea of whether a light is on holds: someone may have pressed its button

LATE = 1.0             # seconds in which a message to a lamp can still arrive
TOGETHER = 3.0         # seconds in which changes to the same light are one, for putting it back
ASKING = 2.0           # seconds a light gets to answer

NEEDS = "Lights need two extra parts (bleak and cryptography). For a copy run with Python: pip install bleak cryptography"
NO_BLUETOOTH = "Bluetooth isn't answering. Check that this computer has Bluetooth and that it is turned on"
NOT_REACHED = "Not reached. Is it plugged in, close by, and is its own app (SmallGoGo or Sidus Link) closed on your phone?"
NO_ANSWER = "Sent, but the light didn't answer"


class LightError(Exception):
    pass


def text(value: Any, what: str, most: int = 40, empty: bool = False) -> str:
    out = " ".join(value.split()) if isinstance(value, str) else ""
    if len(out) > most or (not out and not empty):
        raise LightError(f"{what} needs 1 to {most} letters" if not empty else f"{what} can be up to {most} letters")
    return out


def read_look(e: dict[str, Any]) -> dict[str, Any]:
    """A look from a file. KeyError, TypeError, AttributeError or LightError for one that isn't right."""
    return {"id": str(e["id"]), "name": text(e["name"], "A name"), "project": text(e["project"], "A project", empty=True),
            "lights": {str(k): checked({}, v, "colour") for k, v in e["lights"].items()}, "animation": read_animation(e.get("animation")),
            **({"air": air} if (air := read_states(e.get("air"))) else {})}


def known_kind(kind: Any) -> str:
    if not isinstance(kind, str) or kind not in KELVIN:
        raise LightError("Choose what the light can do: white, or white and colour")
    return kind


def checked(state: dict[str, Any], change: Any, kind: str, kelvin: list[int] | None = None) -> dict[str, Any]:
    """``state`` with ``change`` in it, in range for this kind of light. ``kelvin``: its own range, from a plug-in."""
    if not isinstance(change, dict) or not change or set(change) - set(START) - {"effect"}:
        raise LightError(f"Send any of {', '.join(START)}, effect")
    out = {**START, **state, **change}
    if "effect" in change:      # only a strip has one (wled.py), and a tube (tubes.py)
        try:
            out["effect"] = wled.checked_effect(state.get("effect"), change["effect"])
        except StripError as exc:
            raise LightError(str(exc)) from exc
    if not isinstance(out["on"], bool):
        raise LightError("on is true or false")
    if out["mode"] not in ("white", "colour"):
        raise LightError("mode is white or colour")
    if kind != "colour":
        out["mode"] = "white"
    for key, (low, high) in RANGES.items():
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise LightError(f"{key} must be from {low} to {high}")
        out[key] = round(value)
    value, (low, high) = out["kelvin"], kelvin or KELVIN.get(kind, KELVIN["white"])
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise LightError("kelvin must be a number")
    out["kelvin"] = round(min(high, max(low, value)))      # a look made on a wider light still works
    return out


def strip_part(given: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"url": wled.clean_url(given["url"]), "mac": str(given["mac"]), "seg": int(given["seg"])}
    except (StripError, ValueError) as exc:
        raise LightError(str(exc)) from exc


def place(given: Any) -> list[float]:
    if not isinstance(given, list) or len(given) not in (2, 4) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in given):
        raise LightError("Where a light is needs 2 numbers from 0 to 1, or 4 for a strip: from its first LED to its last")
    return [round(v, 3) for v in given]


def read_animation(given: Any) -> dict[str, Any] | None:
    """One from a file, or None if there is none or it can't be read."""
    if not given:
        return None
    try:
        return animate.checked(given)
    except AnimationError as exc:
        log.error("left out an animation that can't be read: %s", exc)
        return None


class Pretend:
    """Lights that aren't there."""

    def __init__(self) -> None:
        self.around = {"pretend-colour": "Pretend colour light", "pretend-white": "Pretend white light"}
        self.lights: dict[str, dict[str, Any]] = {}
        self.away: set[str] = set()

    async def find(self, listed: set[str]) -> list[dict[str, Any]]:
        await asyncio.sleep(0.3)
        return [{"key": k, "name": n, "signal": -50, "free": True} for k, n in self.around.items() if k not in self.lights]

    async def join(self, key: str, name: str) -> str:
        if key not in self.around or key in self.lights:
            raise LightError("That light isn't there any more. Look again")
        self.lights[key] = dict(START)
        return key

    async def leave(self, address: str, force: bool) -> None:
        if address in self.away and not force:
            raise LightError(NOT_REACHED)
        self.lights.pop(address, None)

    async def send(self, address: str, state: dict[str, Any], switch_on: bool) -> None:
        if address in self.away:
            raise LightError(NOT_REACHED)
        self.lights[address] = dict(state)

    async def read(self, address: str) -> dict[str, Any] | None:
        if address in self.away:
            raise LightError(NOT_REACHED)
        state = self.lights.get(address)
        return {k: state[k] for k in ("mode", "brightness", "kelvin", "hue", "saturation")} if state else None

    async def kind(self, address: str) -> str | None:
        return None

    async def close(self) -> None:
        pass


class MeshLights:
    """SmallRig's and Aputure's Bluetooth lights. ``ble``: the module that has the radio (the tests bring their own)."""

    LOOKS_FOR = 6        # seconds: how long the mesh client listens when it looks (discover)
    JOINS_FOR = 40       # ... and about how long a light takes to join. It can be a minute

    def __init__(self, keys_file: Path, ble: Any = None) -> None:
        try:
            from .vendor.meshlight import state_file, store
            from .vendor.meshlight.mesh_client import MeshClient
            from .vendor.sidus import protocol as sidus
            if ble is None:
                import bleak  # noqa: F401
                from .vendor.meshlight import ble
        except ImportError as exc:
            raise LightError(NEEDS) from exc
        try:
            self.keys = store.parse_mesh_state(state_file.load_persisted_state(keys_file))
        except (RuntimeError, ValueError) as exc:      # never replaced by new keys: that would lose every light
            log.error("%s can't be used: %s", keys_file, exc)
            raise LightError(f"The lights' keys can't be read ({keys_file}). Put back a copy of it, or remove it and reset each light") from exc
        self.sidus = sidus
        write = state_file.make_state_writer(keys_file)

        async def save(keys: dict[str, Any]) -> None:
            await write(store.serialize_mesh_state(keys))

        self._save = save
        # No deadline of its own: Lights sends only the newest setting, so nothing old waits in a queue here
        self.client = MeshClient(
            get_state=lambda: self.keys, persist_state=save, command_deadline_s=0,
            scan_for_lamp_advertisements=ble.scan_for_lamp_advertisements, open_provisioning_connection=ble.open_provisioning_connection,
            open_proxy_connection=ble.open_proxy_connection, wait_for_proxy_advertisement=ble.wait_for_proxy_advertisement)

    def _node(self, address: str) -> dict[str, Any]:
        return next((n for n in self.keys["nodes"] if n["uuid"] == address), {})

    def is_sidus(self, address: str) -> bool:
        """Whether it takes Aputure's commands. Both makes can have the same Bluetooth part, so it is by what it answered (kind())."""
        return self._node(address).get("commands") == "sidus"

    async def _ask_sidus(self, address: str) -> dict[str, Any]:
        return await self.client.read_payload(address, self.sidus.ask(), self.sidus.read, timeout_s=ASKING, close_on_timeout=False)

    def _known(self, address: str) -> bool:
        return any(n["uuid"] == address for n in self.client.list_nodes())

    async def find(self, listed: set[str]) -> list[dict[str, Any]]:
        """Only listens: nothing is sent to a light, so another app keeps the ones it has. ``listed``: the addresses Lights has. One that
        took our keys but never got that far (adding it broke off) is offered to be finished, by its address, while any of ours is heard."""
        try:
            found = await self.client.discover()
        except Exception as exc:
            log.warning("looking for lights: %s", exc)
            raise LightError(NO_BLUETOOTH) from exc
        free = {str(f.get("device_uuid") or "").lower() for f in found}
        half = [n for n in self.client.list_nodes() if n["uuid"] not in listed | free] if any(f.get("ours") for f in found) else []
        return [{"key": n["uuid"], "name": n["name"] or "Light", "signal": None, "free": True, "joined": True, **self._says(n["uuid"])} for n in half] + [
                {"key": f["ble_device_id"], "name": f["name"] or "Light", "signal": f["rssi"], "free": f["kind"] == "unprovisioned",
                 **self._says(f.get("device_uuid"))}
                for f in sorted(found, key=lambda f: -(f["rssi"] or -999)) if not f.get("ours")]

    def _says(self, device: str | None) -> dict[str, str]:
        """An Aputure light only calls itself "Mesh Device", but tells the number on its own screen while it is free."""
        uid = self.sidus.uid(bytes.fromhex(device)) if device else None
        return {"name": f"Aputure {tubes.model(device) or 'light'}", "uid": uid, "kind": "colour"} if uid else {}

    async def join(self, key: str, name: str) -> str:
        if self._known(key):      # offered by find() as half way
            return await self._finish(key)
        before = {n["uuid"]: n["unicast_address"] for n in self.client.list_nodes()}
        try:
            done = await self.client.provision(ble_device_id=key, name=name)
            if done["configured"]:
                return done["uuid"]
        except Exception as exc:
            log.warning("adding a light: %s", exc)
            why = exc
        else:
            why = None
        for node in self.client.list_nodes():
            if before.get(node["uuid"]) != node["unicast_address"]:      # half way: the light may have our keys already
                return await self._finish(node["uuid"])
        raise LightError("Couldn't add the light. Bring it close, remove it from its own app (SmallGoGo or Sidus Link) and close that app, "
                         "reset the light's Bluetooth, then look again") from why

    async def _finish(self, address: str) -> str:
        """Sets up a light that has our keys. If it doesn't answer its keys are kept: without them only a reset would free it."""
        node = self._node(address)
        if node.get("configurationStatus") == "configured":
            return address
        waiting = self.keys.get("pendingNodeReset")
        if waiting and waiting["uuid"] == address:      # freeing it was tried and failed, and would stand in the way
            self.keys["pendingNodeReset"] = None
        try:
            await self.client.configure_node(node)
        except Exception as exc:
            log.warning("finishing a light: %s", exc)
            raise LightError("The light joined but stopped answering. Keep it on and close, then look again and add it once more. "
                             "If that doesn't work, reset its Bluetooth first") from exc
        return address

    async def leave(self, address: str, force: bool) -> None:
        if not self._known(address):
            return
        try:
            await self.client.forget(address, force_local=force)
        except Exception as exc:
            log.warning("removing light %s: %s", address, exc)
            raise LightError(NOT_REACHED) from exc

    @staticmethod
    def _sent(results: list[dict[str, Any]]) -> None:
        for r in results:
            if not r["ok"]:
                raise LightError(r["error"])

    async def send(self, address: str, state: dict[str, Any], switch_on: bool) -> None:
        try:
            if self.is_sidus(address):
                await self._send_sidus(address, state, switch_on)
                return
            if not state["on"]:
                self._sent(await self.client.set_power([address], on=False))
                return
            if switch_on:
                self._sent(await self.client.set_power([address], on=True))
                await asyncio.sleep(AFTER_ON)
            if state["mode"] == "colour":
                self._sent(await self.client.set_hsi([address], state["hue"], state["saturation"], state["brightness"]))
            else:
                self._sent(await self.client.set_cct([address], state["kelvin"], state["brightness"]))
        except Exception as exc:
            log.warning("light %s: %s", address, exc)
            raise LightError(NOT_REACHED) from exc

    async def _send_sidus(self, address: str, state: dict[str, Any], switch_on: bool) -> None:
        async def say(message: bytes) -> None:
            self._sent(await self.client.send_payload([address], message))
        if not state["on"]:
            await say(self.sidus.power(False))
            return
        if switch_on:
            await say(self.sidus.power(True))
            await asyncio.sleep(AFTER_ON)
        effect = tubes.messages(state)
        if effect:
            for message in effect:
                await say(message)
        elif state["mode"] == "colour":
            await say(self.sidus.hsi(state["hue"], state["saturation"], state["brightness"]))
        else:
            await say(self.sidus.cct(state["kelvin"], state["brightness"]))

    async def read(self, address: str) -> dict[str, Any] | None:
        """How the light says it is set, or None if it doesn't say. LightError: no Bluetooth connection to any of our lights."""
        try:
            await self.client.connect()
        except Exception as exc:
            log.warning("light %s: %s", address, exc)
            raise LightError(NOT_REACHED) from exc
        try:
            said = await (self._ask_sidus(address) if self.is_sidus(address)
                          else self.client.read_status(address, timeout_s=ASKING, close_on_timeout=False))
        except Exception as exc:
            log.info("light %s doesn't say how it is set: %s", address, exc)
            return None
        if said["type"] == "hsi":
            return {"mode": "colour", "hue": said["hue"], "saturation": said["sat"], "brightness": said["intensity"]}
        if said["type"] == "cct":
            return {"mode": "white", "kelvin": said["kelvin"], "brightness": said["intensity"]}
        return {}      # an effect, or set in a way we don't know: it answered

    async def kind(self, address: str) -> str | None:
        """What it can do, by the model it says it is ("2:100B_M01_L01"); None if it doesn't say. Aputure's don't, but answer their own
        question, by which they are known from then on."""
        if tubes.model(address):
            await self._try_sidus(address)
            return "colour"
        try:
            model = (await self.client.read_version(address, timeout_s=ASKING, close_on_timeout=False))["type"]
        except Exception as exc:
            log.info("light %s doesn't say what it is: %s", address, exc)
            await self._try_sidus(address)
            return None
        log.info("light %s says it is %s", address, model)
        found = re.match(r"(?:\d+:)?\d+([BC])(?:_|$)", model)
        return {"B": "white", "C": "colour"}[found[1]] if found else None

    async def _try_sidus(self, address: str) -> None:
        try:
            await self._ask_sidus(address)
        except Exception as exc:
            log.info("light %s doesn't answer Aputure's question either: %s", address, exc)
            return
        self._node(address)["commands"] = "sidus"
        await self._save(self.keys)
        log.info("light %s is an Aputure one", address)

    async def close(self) -> None:
        await self.client.stop()


class KitLights:
    """The lights that plug-ins control (kit/). Their address here is "kit:" and the device's id."""

    def __init__(self, kit: Kit) -> None:
        self.kit = kit

    def device(self, address: str) -> Any:
        try:
            return self.kit.get(address.removeprefix(KIT))
        except KitError as exc:
            raise LightError(str(exc)) from exc

    async def leave(self, address: str, force: bool) -> None:
        try:
            await self.kit.remove(address.removeprefix(KIT))
        except KitError as exc:
            log.info("removing a light: %s", exc)

    async def send(self, address: str, state: dict[str, Any], switch_on: bool) -> None:
        device, until = self.device(address), time.monotonic() + CONNECTS
        while not device.ready and not device.problem and time.monotonic() < until:      # just added, or Multicam just started
            await asyncio.sleep(0.1)
        try:
            await device.do("light", state=state)
        except KitError as exc:
            raise LightError(str(exc)) from exc
        device.worker.values.update(state)

    async def read(self, address: str) -> dict[str, Any] | None:
        device = self.device(address)
        if not device.ready:
            raise LightError(device.problem or "Not connected yet")
        return {k: v for k, v in device.worker.values.items() if k in START}


class HomeLights:
    """The lights that Home Assistant controls. Their address here is "ha:" and what they are called there."""

    def __init__(self, home: Home, lights: "Lights") -> None:
        self.home, self._lights = home, lights

    async def leave(self, address: str, force: bool) -> None:
        pass      # Home Assistant keeps it

    async def send(self, address: str, state: dict[str, Any], switch_on: bool) -> None:
        try:
            await self.home.send(address.removeprefix(HOME), state)
        except HomeError as exc:
            raise LightError(str(exc)) from exc

    async def read(self, address: str) -> dict[str, Any] | None:
        """Only what is different from how the light is set here."""
        entity = address.removeprefix(HOME)
        why = self.home.why_not(entity)
        if why:
            raise LightError(why)
        state = next((x["state"] for x in self._lights.lights if x["address"] == address), dict(START))
        return homeassistant.changed(self.home.states[entity], state)


class StripLights:
    """The LED strips on WLED controllers. Which one is in the light's own entry, as those of Home Assistant can be strips too."""

    def __init__(self, lights: "Lights") -> None:
        self._lights = lights

    def _at(self, address: str) -> tuple[dict[str, Any], Controller]:
        light = next((x for x in self._lights.lights if x["address"] == address), None)
        strip = self._lights.strip(light) if light else None
        if not light or not strip:
            on = self._lights.controllers.get(light["strip"]["mac"]) if light else None
            raise LightError(on.problem if on and on.problem else "Connecting to the LED controller…")
        return light, strip

    async def leave(self, address: str, force: bool) -> None:
        pass      # it goes on as it is

    async def send(self, address: str, state: dict[str, Any], switch_on: bool) -> None:
        until = time.monotonic() + CONNECTS
        while time.monotonic() < until:      # Multicam may just have started
            light = next((x for x in self._lights.lights if x["address"] == address), None)
            on = self._lights.controllers.get(light["strip"]["mac"]) if light else None
            if not on or on.ready or on.problem:
                break
            await asyncio.sleep(0.05)
        light, strip = self._at(address)
        try:
            await strip.set(light["strip"]["seg"], state, self._lights.show.has(light["id"]))
        except StripError as exc:
            raise LightError(str(exc)) from exc

    async def read(self, address: str) -> dict[str, Any] | None:
        light, strip = self._at(address)
        try:
            await strip.ask()
            return strip.says(light["strip"]["seg"], light["state"])
        except StripError as exc:
            raise LightError(str(exc)) from exc


KIT = "kit:"
HOME = "ha:"
STRIP = "wled:"
CONNECTS = 10.0      # seconds that a setting waits for a plug-in's light that is still connecting
FADE = 0.1             # seconds between two steps of a fade
FLASHES = shows.FLASH_AGAIN
BLINK = 1.2       # seconds a light is on, or off, to show which one it is
MOST_BEFORE, MOST_CHECKED = 100, 300      # marks of a script
MOST_READ = 64         # letters in the name of a read
SLOWEST = 60           # seconds a look can take to come


def part_way(a: dict[str, Any], b: dict[str, Any], x: float) -> dict[str, Any]:
    """How a light is set at ``x`` (0 to 1) of a fade from ``a`` to ``b``. White and colour meet where the colour has no strength."""
    if x >= 1:
        return dict(b)
    if "effect" in b:      # that changes at once
        a = {**a, "effect": b["effect"]}
    if not b["on"]:
        return {**a, "brightness": round(a["brightness"] * (1 - x))} if a["on"] else dict(b)
    if not a["on"]:
        a = {**b, "brightness": 0}

    def at(frm: float, to: float, y: float = x) -> int:
        return round(frm + (to - frm) * y)
    out = {**b, "brightness": at(a["brightness"], b["brightness"])}
    if a["mode"] == b["mode"]:
        turn = (b["hue"] - a["hue"] + 180) % 360 - 180      # the short way round
        out.update(kelvin=at(a["kelvin"], b["kelvin"]), saturation=at(a["saturation"], b["saturation"]),
                   hue=round(a["hue"] + turn * x) % 360)
    elif a["mode"] == "colour":
        out = {**a, "brightness": out["brightness"], "saturation": at(a["saturation"], 0, x * 2)} if x < 0.5 else out
    else:
        out = ({**out, "saturation": at(0, b["saturation"], x * 2 - 1)} if x >= 0.5 else
               {**a, "brightness": out["brightness"]})
    return out


class Lights:
    """``folder``: where the files are kept. None: a demo, with pretend lights and nothing saved."""

    def __init__(self, folder: Path | None, emit: Callable[[dict[str, Any]], None], ble: Any = None, radio: Any = None,
                 kit: Kit | None = None) -> None:
        self.kit = kit
        self._kit_lights = KitLights(kit) if kit else None
        if kit:
            kit.light_changed = self._kit_says
        self.file = folder / "lights.json" if folder else None
        self.lights: list[dict[str, Any]] = []
        # Not in a demo: that must never switch anything in a real house
        self.air = Air(self)        # blinds, fans and air conditioning
        self.home = Home(folder, lambda: {x["address"].removeprefix(HOME) for x in self.lights if x["address"].startswith(HOME)} | self.air.entities(), self._home_says) if folder else None
        self._home_lights = HomeLights(self.home, self) if self.home else None
        self.looks: list[dict[str, Any]] = []
        self.animations: list[dict[str, Any]] = []
        self.controllers: dict[str, Controller] = {}      # of LED strips, by what each calls itself
        self._strip_lights = StripLights(self)
        self.show = Show(self)
        self._goes_on: dict[str, Any] | None = None       # what was playing when Multicam was closed
        self._back: list[dict[str, Any]] = []             # how everything was before each of the last changes
        if self.home:
            self.home.strips_found = self._strips_found
        self.gone = Gone(folder)        # the looks and scenes that were deleted or saved over
        self.doing = ""          # "finding" or "adding", for every screen
        self.progress: dict[str, Any] | None = None      # ... and how far along that is: {what, name, step, of, words, lasts}
        self._emit, self._ble = emit, ble
        self._driver: Pretend | MeshLights | None = None
        self._work: dict[str, asyncio.Task] = {}
        self._want: set[str] = set()
        self._late: dict[str, float] = {}       # light id -> until when an "on" can still be the last word of the animation it left
        self._read: dict[str, Any] | None = None           # how everything was before the first mark of the read that is on
        self._by_hand: dict[str, int] = {}      # light id -> how often anybody set it, so a fade leaves alone what a person took over
        self._sent: dict[str, tuple[bool, float]] = {}      # light id -> (on?, when) of the last command that went out
        self._said: dict[str, tuple[str, str]] = {}         # light id -> (how it is: "" ok away unsure, in words)
        self._saving = asyncio.Lock()
        self._later: asyncio.TimerHandle | None = None
        self.flashing: set[str] = set()         # the lights that a flash has now
        self._flash: asyncio.Task | None = None
        self._flashed = -FLASHES
        self._coming: asyncio.Task | None = None      # a look that comes slowly
        self._part_coming: set[asyncio.Task] = set()  # what a cue for some of the lights brings slowly, meanwhile
        self.batteries = Batteries(folder, self.changed, radio)
        self.other_kit: Callable[[], set[str]] = set      # the ids of what else a battery can be on: cameras, and what plug-ins control
        self._load()

    # ----- the file -------------------------------------------------------------
    def _load(self) -> None:
        if not self.file:
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self._put_aside(exc)
            return
        data = data if isinstance(data, dict) else {}
        for entry in data.get("lights") or []:
            try:
                kind = entry["kind"] if entry["kind"] in KINDS else "white"
                if tubes.model(str(entry["address"])):      # could be added as white only until 0.50.0
                    entry = {**entry, "kelvin": APUTURE, "state": {"effect": {"name": "Solid"}, **entry["state"]}}
                    kind = "colour"
                self.lights.append({"id": str(entry["id"]), "address": str(entry["address"]), "name": text(entry["name"], "A name"), "kind": kind,
                                    "state": checked({}, entry["state"], kind, entry.get("kelvin")), **({"kelvin": entry["kelvin"]} if entry.get("kelvin") else {}),
                                    **({"strip": strip_part(entry["strip"])} if entry.get("strip") else {}), **({"place": place(entry["place"])} if entry.get("place") else {})})
            except (LightError, KeyError, TypeError) as exc:
                log.error("left out a light that can't be read (%r): %r", exc, entry)
        for entry in data.get("looks") or []:
            try:
                self.looks.append(read_look(entry))
            except (LightError, KeyError, TypeError, AttributeError) as exc:
                log.error("left out a look that can't be read (%r): %r", exc, entry)
        for entry in data.get("animations") or []:
            animation = read_animation({k: v for k, v in entry.items() if k != "id"}) if isinstance(entry, dict) and entry.get("id") else None
            if animation:
                self.animations.append({"id": str(entry["id"]), **animation})
        self.air.read(data.get("air"))
        self._goes_on = read_animation(data.get("playing"))

    def _put_aside(self, why: Exception) -> None:
        assert self.file
        kept = self.file.with_name(f"lights.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            self.file.replace(kept)
        except OSError:
            kept = self.file
        log.error("the lights in %s can't be read (%s): kept as %s", self.file, why, kept)

    async def save(self) -> None:
        if not self.file:
            return
        from .vendor.meshlight.state_file import atomic_write

        async with self._saving:
            data = json.dumps({"lights": self.lights, "looks": self.looks, "animations": self.animations, "air": self.air.all, "playing": self.show.now or self._goes_on}, indent=2)
            try:
                await asyncio.to_thread(atomic_write, self.file, data)
            except OSError as exc:
                log.error("couldn't save the lights: %s", exc)
                raise LightError("Couldn't save the lights on this computer. Is its disk full?") from exc

    async def let_go(self) -> None:
        """Another computer may use the lights from here on (carry.py). They stay as they are."""
        for light_id in self._by_hand:
            self._by_hand[light_id] += 1      # a fade that goes on leaves them alone
        await self._end_cues()
        self.show.halt()
        self._goes_on = None
        self._back.clear()
        self._read = None
        await self.air.close()
        await self._close_strips()
        if self.home:
            await self.home.close()
        work, self._work = list(self._work.values()), {}
        self._want.clear()
        for task in work:
            task.cancel()
        await asyncio.gather(*work, return_exceptions=True)
        driver, self._driver = self._driver, None      # made again when a light is used, with the keys as they are then
        if driver:
            try:
                await asyncio.wait_for(driver.close(), 5)
            except Exception as exc:  # noqa: BLE001
                log.info("letting go of the lights: %s", exc)
        self._sent.clear()
        self._said.clear()

    def read_again(self) -> None:
        """The files were changed (carry.py). Nothing is connected now."""
        self.lights, self.looks, self.animations, self.air.all = [], [], [], []
        self._load()
        self.batteries.read_again()

    # ----- what screens see -----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        out = []
        for light in self.lights:
            how, words = self._said.get(light["id"], ("", ""))
            low, high = light.get("kelvin") or KELVIN.get(light["kind"], KELVIN["white"])
            out.append({**{k: light[k] for k in ("id", "name", "kind", "state")}, "status": how, "problem": words, "kelvin_range": [low, high],
                        "kit": self._kit_part(light), "home": light["address"].startswith(HOME), "strip": self._strip_part(light),
                        "effects": bool(self._has_effects(light))})
        return {"lights": out, "looks": self.looks, "animations": self.animations, "animation": self.show.now, "pictures": self.show.rate, "places": self.places(), "back": len(self._back), "batteries": self.batteries.to_list(), "air": self.air.to_list(), "doing": self.doing, "progress": self.progress,
                "pretend": self.file is None, "home": self.home.shown() if self.home else None, "plugins": [p.shown() for p in self.kit.on.values() if p.device == "light"] if self.kit else []}

    def changed(self) -> None:
        self._emit({"type": "lights", **self.to_dict()})

    # ----- lights ---------------------------------------------------------------
    def driver(self) -> Pretend | MeshLights:
        if self._driver is None:
            self._driver = MeshLights(self.file.with_name("lights-mesh.json"), self._ble) if self.file else Pretend()
        return self._driver

    def _of(self, light: dict[str, Any]) -> Any:
        """What reaches this light."""
        if light["address"].startswith(STRIP) or self.strip(light):
            return self._strip_lights
        if light["address"].startswith(HOME):
            if not self._home_lights:
                raise LightError("Home Assistant isn't used here")
            return self._home_lights
        if not light["address"].startswith(KIT):
            return self.driver()
        if not self._kit_lights:
            raise LightError("Plug-ins don't work here")
        return self._kit_lights

    # ----- LED strips -----------------------------------------------------------
    def strip(self, light: dict[str, Any]) -> Controller | None:
        """The controller of this light, if it is a strip on one that answers."""
        on = self.controllers.get(light["strip"]["mac"]) if light.get("strip") else None
        return on if on and on.ready else None

    def _has_effects(self, light: dict[str, Any]) -> Controller | tubes.Tube | None:
        """What knows the effects of this light's own, if it has any."""
        return self.strip(light) or (tubes.TUBE if tubes.model(light["address"]) else None)

    def _strip_part(self, light: dict[str, Any]) -> dict[str, Any] | None:
        """For the pages: where it begins and ends in the whole row, counted from 1, and what the row's length is."""
        on = self.strip(light)
        if not on:
            return None
        try:
            seg = on.segment(light["strip"]["seg"])
        except StripError:
            return None
        return {"first": seg["start"] + 1, "last": seg["stop"], "leds": (on.info.get("leds") or {}).get("count", seg["stop"]), "listens": wled.SOUND in on.state,
                "taken_over": on.taken_over}

    def watch(self) -> None:
        """Connects to the controllers of the strips, and goes on with an animation that was playing. Not in a demo: that leaves a home alone."""
        if not self.file:
            return
        for light in self.lights:
            if light.get("strip"):
                self._controller(light["strip"])
        if self._goes_on:
            animation, self._goes_on = self._goes_on, None
            self.show.start(animation)
            self.show.began -= SETTLES      # a lamp that says it is off was switched off meanwhile, and stays so

    def _controller(self, strip: dict[str, Any]) -> Controller:
        on = self.controllers.get(strip["mac"])
        if on is None:
            on = self.controllers[strip["mac"]] = Controller(strip["url"], strip["mac"], self._strip_says)
            on.watch()
        return on

    async def _close_strips(self) -> None:
        there, self.controllers = self.controllers, {}
        for on in there.values():
            await on.close()

    async def _drop_strips(self) -> None:
        """The controllers that no light here is on any more."""
        used = {x["strip"]["mac"] for x in self.lights if x.get("strip")}
        for mac in set(self.controllers) - used:
            await self.controllers.pop(mac).close()

    def _strips_found(self, found: dict[str, dict[str, Any]]) -> None:
        """Home Assistant says that these are strips on a WLED controller, and where that is."""
        for light in self.lights:
            strip = found.get(light["address"].removeprefix(HOME)) if light["address"].startswith(HOME) else None
            if not strip:
                continue
            try:
                light["strip"] = {**strip, "url": wled.clean_url(strip["url"])}
            except StripError as exc:
                log.info("the LED controller of %s: %s", light["name"], exc)
                continue
            on = self.controllers.get(strip["mac"])
            if on and on.url != light["strip"]["url"]:      # it has another address now
                asyncio.get_running_loop().create_task(self.controllers.pop(strip["mac"]).close())
            self._controller(light["strip"])

    def _strip_says(self, on: Controller) -> None:
        for light in self.lights:
            if not light.get("strip") or light["strip"]["mac"] != on.mac:
                continue
            if on.ready:
                if light["id"] not in self._work or self._work[light["id"]].done():
                    self._as_strip_says(light, on)
            elif light["address"].startswith(STRIP):
                self._said[light["id"]] = ("away", on.problem)
        self._tell_soon()

    def _as_strip_says(self, light: dict[str, Any], on: Controller) -> None:
        try:
            said = on.says(light["strip"]["seg"], light["state"])
            if light["id"] in self.flashing:
                return
            if self.show.has(light["id"]):      # every LED of it has a colour of its own now, so what it says of those isn't how it is set
                if said.get("on") is False and not self.show.settling:
                    self.show.leave(light["id"])
                said = {k: v for k, v in said.items() if k in ("on", "brightness") and not (k == "on" and self.show.has(light["id"]))}
            if said:
                light["state"] = checked(light["state"], said, light["kind"], light.get("kelvin"))
            self._said[light["id"]] = ("ok", "")
        except (StripError, LightError) as exc:
            self._said[light["id"]] = ("away", str(exc))

    async def look_for_strips(self, url: Any) -> dict[str, Any]:
        """The strips on the WLED controller at this address."""
        if not self.file:
            raise LightError("This is a demo, so it leaves your lights alone")
        try:
            found = await wled.look(url)
        except StripError as exc:
            raise LightError(str(exc)) from exc
        here = {(x["strip"]["mac"], x["strip"]["seg"]) for x in self.lights if x.get("strip")}
        return {**found, "strips": [{**s, "added": (found["mac"], s["seg"]) in here} for s in found["strips"]]}

    async def add_strip(self, url: Any, seg: Any) -> dict[str, Any]:
        found = await self.look_for_strips(url)
        strip = next((s for s in found["strips"] if s["seg"] == seg and not isinstance(seg, bool)), None)
        if not strip:
            raise LightError("That strip isn't there any more. Look again")
        if strip["added"]:
            raise LightError("That is here already")
        if len(self.lights) >= MOST_LIGHTS:
            raise LightError(f"Up to {MOST_LIGHTS} lights")
        light = {"id": uuid.uuid4().hex[:8], "address": f"{STRIP}{found['mac']}:{seg}", "name": text(strip["name"], "The name"), "kind": "colour",
                 "state": checked({}, {"on": False}, "colour"), "strip": {"url": found["url"], "mac": found["mac"], "seg": seg}}
        self.lights.append(light)
        await self.save()
        self._controller(light["strip"])
        self.changed()
        return light

    def _on_strip(self, light_id: str) -> tuple[dict[str, Any], Controller]:
        light = self.get(light_id)
        on = self.strip(light)
        if not on:
            there = self.controllers.get(light["strip"]["mac"]) if light.get("strip") else None
            raise LightError((there.problem or "Connecting to the LED controller…") if there else f"{light['name']} has no effects of its own. It can take part in an animation")
        return light, on

    def effects(self, light_id: str) -> dict[str, Any]:
        """What a strip can do: {effects: [{name, labels, colours, palette, sound}], palettes, listens}. A tube's also has flashes, for each effect,
        and switches: which of turning round, mirroring and holding still there are."""
        light = self.get(light_id)
        if tubes.model(light["address"]):
            return {"effects": [{**{k: e[k] for k in ("name", "labels", "colours", "palette", "sound", "flashes")}, "switches": tubes.SWITCHES if e["way"] else []}
                                for e in tubes.EFFECTS], "palettes": [], "listens": False}
        _, on = self._on_strip(light_id)
        return {"effects": [{k: e[k] for k in ("name", "labels", "colours", "palette", "sound")} for e in on.effects], "palettes": on.palettes,
                "listens": wled.SOUND in on.state}

    async def cut_strip(self, light_id: str, first: Any, last: Any) -> None:
        light, on = self._on_strip(light_id)
        before = len(self._back)
        self._remember(f"cut {light_id}")
        try:
            await on.cut(light["strip"]["seg"], first, last)
        except StripError as exc:
            del self._back[before:]
            raise LightError(str(exc)) from exc
        self.changed()

    # ----- where they are ---------------------------------------------------------
    def places(self) -> dict[str, list[float]]:
        """Where each light is in the room, seen from the front: [x, y], or for a strip from its first LED to its last [x, y, x, y]. From 0 to 1."""
        out = animate.in_a_row([(x["id"], bool(x.get("strip"))) for x in self.lights])      # all of them, so placing one leaves the rest where they were
        for light in self.lights:
            if light.get("place"):
                x, y, *end = light["place"]
                out[light["id"]] = [x, y, *(end or [min(1.0, x + 0.2), y])] if light.get("strip") else [x, y]
        return out

    async def put_places(self, given: Any) -> None:
        if not isinstance(given, dict) or not given:
            raise LightError("Send where the lights are, by their ids")
        new = {self.get(i)["id"]: place(at) for i, at in given.items()}
        for light in self.lights:
            if light["id"] in new:
                light["place"] = new[light["id"]]
        await self.save()
        self.changed()

    # ----- animations ---------------------------------------------------------------
    def _halt(self) -> None:
        """Stops the animation. Each light goes back to how it is set."""
        self._no_more_coming()
        self._goes_on = None
        for light_id in self.show.halt():
            light = next((x for x in self.lights if x["id"] == light_id), None)
            if light:
                self._sent.pop(light_id, None)
                self._put(light, {"on": light["state"]["on"]})

    def animate(self, data: Any) -> dict[str, Any]:
        """Starts one, or changes the one that is on if {change: true}. With no lights named, those that are on take part."""
        data = dict(data) if isinstance(data, dict) else {}
        change = data.pop("change", False) is True and self.show.now is not None
        try:
            animation = animate.checked(data, self.show.now if change else None)
        except AnimationError as exc:
            raise LightError(str(exc)) from exc
        named = [self.get(i) for i in animation["lights"]]
        lights = [x for x in named or [x for x in self.lights if x["state"]["on"]] if x["kind"] != "switch"]
        if not lights:
            raise LightError("Turn on the lights that should take part first" if not named else "A plug can only be on or off, so it can't take part")
        self._remember("animation" if change else "")
        self._no_more_coming()
        self._play({**animation, "lights": [x["id"] for x in lights]})
        self.changed()
        return self.show.now or animation

    def _play(self, animation: dict[str, Any]) -> None:
        here = {x["id"]: x for x in self.lights}
        ids = [i for i in animation["lights"] if i in here and here[i]["kind"] != "switch"]
        for light_id in set(self.show.now["lights"] if self.show.now else []) - set(ids):
            self.show.leave(light_id)
            self._put(here[light_id], {"on": here[light_id]["state"]["on"]})
        if not ids:
            self._halt()
            return
        began, going = self.show.began, self.show.now is not None and self.show.now["motion"] == animation["motion"]
        for light_id in ids:
            self._by_hand[light_id] = self._by_hand.get(light_id, 0) + 1      # a fade leaves it alone
            if not here[light_id]["state"]["on"] or not here[light_id]["state"]["brightness"]:
                self._put(here[light_id], {"on": True, "brightness": here[light_id]["state"]["brightness"] or START["brightness"]})
        self.show.start({**animation, "lights": ids})
        if going:
            self.show.began = began      # changing it doesn't make it jump back to its beginning
        self._save_soon()

    def still(self) -> None:
        if self.show.now:
            self._remember("")
            self._halt()
            self._save_soon()
            self.changed()

    def _save_soon(self) -> None:
        async def save() -> None:
            try:
                await self.save()
            except LightError:
                pass       # already in the log
        self._saves = asyncio.get_running_loop().create_task(save())

    async def save_animation(self, name: Any, data: Any = None, replace: bool = False) -> dict[str, Any]:
        """The one that is on, or ``data``, by a name."""
        name = text(name, "The name")
        if data is None and not self.show.now:
            raise LightError("Start an animation first")
        try:
            animation = animate.checked({**(self.show.now if data is None else data), "name": name}) if data is None or isinstance(data, dict) else animate.checked(data)
        except AnimationError as exc:
            raise LightError(str(exc)) from exc
        same = next((x for x in self.animations if x["name"].casefold() == name.casefold()), None)
        if same and not replace:
            raise LookThere(f"There is an animation called {same['name']} already")
        if same:
            same.update(animation)
        elif len(self.animations) >= MOST_ANIMATIONS:
            raise LightError(f"Up to {MOST_ANIMATIONS} animations")
        else:
            same = {"id": uuid.uuid4().hex[:8], **animation}
            self.animations.append(same)
        if data is None and self.show.now:
            self.show.now["name"] = name
        await self.save()
        self.changed()
        return same

    def _animation(self, animation_id: str) -> dict[str, Any]:
        for animation in self.animations:
            if animation["id"] == animation_id:
                return animation
        raise LightError("That animation isn't here any more")

    def use_animation(self, animation_id: str) -> None:
        saved = {k: v for k, v in self._animation(animation_id).items() if k != "id"}
        here = {x["id"] for x in self.lights}
        self.animate({**saved, "lights": [i for i in saved["lights"] if i in here]})

    async def remove_animation(self, animation_id: str) -> None:
        self.animations.remove(self._animation(animation_id))
        await self.save()
        self.changed()

    # ----- put it back --------------------------------------------------------------
    def _remember(self, what: str) -> None:
        """How everything is, before a change. ``what``: changes of the same thing soon after each other are one, as a slider sends many."""
        now, last = time.monotonic(), self._back[-1] if self._back else None
        if last and what and last["what"] == what and now - last["at"] < TOGETHER:
            last["at"] = now
            return
        self._back.append({"what": what, "at": now, **self._as_it_is()})
        del self._back[:-MOST_BACK]

    def _as_it_is(self) -> dict[str, Any]:
        cuts = {x["id"]: (part["first"], part["last"]) for x in self.lights if (part := self._strip_part(x))}
        return {"states": {x["id"]: copy.deepcopy(x["state"]) for x in self.lights}, "cuts": cuts, "animation": copy.deepcopy(self.show.now)}

    async def put_back(self) -> None:
        """As it was before the last change. Again: before the one before that."""
        if not self._back:
            raise LightError("There is no earlier change to go back to")
        await self._as_it_was(self._back.pop())

    async def _as_it_was(self, was: dict[str, Any]) -> None:
        self._halt()
        for light in self.lights:
            if light["id"] in was["states"]:
                self._by_hand[light["id"]] = self._by_hand.get(light["id"], 0) + 1
                self._put(light, was["states"][light["id"]])
            part, cut = self._strip_part(light), was["cuts"].get(light["id"])
            on = self.strip(light)
            if on and part and cut and (part["first"], part["last"]) != cut:
                try:
                    await on.cut(light["strip"]["seg"], *cut)
                except StripError as exc:
                    log.info("putting a strip back: %s", exc)
        if was["animation"]:
            self._play(was["animation"])
        self.air.use(was.get("air"))
        self._save_soon()
        self.changed()

    # ----- what plays the animation asks (shows.py) -------------------------------------
    @staticmethod
    def at_home(light: dict[str, Any]) -> bool:
        return light["address"].startswith(HOME)

    async def send_now(self, light: dict[str, Any], state: dict[str, Any], switch_on: bool, glide: float) -> None:
        by = self._of(light)
        if by is self._home_lights and self.home:
            try:
                await self.home.send(light["address"].removeprefix(HOME), state, glide)
            except HomeError as exc:
                raise LightError(str(exc)) from exc
        else:
            await by.send(light["address"], state, switch_on)
        self._say(light, "ok")

    def lost(self, light: dict[str, Any], why: str) -> None:
        self._say(light, "away", why)

    def _kit_part(self, light: dict[str, Any]) -> dict[str, Any] | None:
        """What a plug-in's light has more than the others: its device, with the plug-in's own controls."""
        if not self.kit or not light["address"].startswith(KIT):
            return None
        try:
            return self.kit.get(light["address"].removeprefix(KIT)).shown()
        except KitError:
            return None

    def _kit_says(self, device: Any) -> None:
        """A plug-in's light is there, or gone, or was changed on the light itself."""
        light = next((x for x in self.lights if x["address"] == KIT + device.entry["id"]), None)
        if light is None:
            return
        if device.ready:
            said = {k: v for k, v in device.worker.values.items() if k in START}
            if said and light["id"] not in self.flashing and not self.show.has(light["id"]) and light["id"] not in self._want and (light["id"] not in self._work or self._work[light["id"]].done()):
                try:
                    light["state"] = checked(light["state"], said, light["kind"], light.get("kelvin"))
                except LightError as exc:
                    log.info("light %s says %r: %s", light["name"], said, exc)
            self._said[light["id"]] = ("ok", "")
        else:
            self._sent.pop(light["id"], None)
            self._said[light["id"]] = ("away", device.problem) if device.problem else ("", "")
        self._tell_soon()

    def _tell_soon(self) -> None:
        if self._later is None:
            self._later = asyncio.get_running_loop().call_later(GAP, self._tell)

    def _tell(self) -> None:
        self._later = None
        self.changed()

    async def add_kit(self, plugin_id: Any, name: Any, options: Any) -> dict[str, Any]:
        """A light that a plug-in controls."""
        name = text(name, "The name")
        if not self.kit:
            raise LightError("Plug-ins don't work here")
        if len(self.lights) >= MOST_LIGHTS:
            raise LightError(f"Up to {MOST_LIGHTS} lights")
        try:
            plugin = self.kit.plugin(plugin_id)
            if plugin.device != "light":
                raise LightError("That plug-in isn't for a light")
            device = await self.kit.add(plugin_id, name, options)
        except KitError as exc:
            raise LightError(str(exc)) from exc
        kind, kelvin = "colour" if plugin.colour else "white", list(plugin.kelvin)
        light = {"id": uuid.uuid4().hex[:8], "address": KIT + device.entry["id"], "name": name, "kind": kind, "kelvin": kelvin,
                 "state": checked({}, {"on": True}, kind, kelvin)}
        self.lights.append(light)
        await self.save()
        self.changed()
        return light

    # ----- Home Assistant -------------------------------------------------------
    def _home_says(self, entities: set[str]) -> None:
        """These were changed there, or can be reached again, or not any more."""
        for light in self.lights:
            if light["address"].startswith(HOME) and light["address"].removeprefix(HOME) in entities:
                if light["id"] not in self._work or self._work[light["id"]].done():      # else it is looked at when that is over
                    self._as_home_says(light)
        self._tell_soon()

    def _as_home_says(self, light: dict[str, Any]) -> None:
        assert self.home
        if self.strip(light):      # it says so itself, and more
            return
        entity = light["address"].removeprefix(HOME)
        why = self.home.why_not(entity)
        self._said[light["id"]] = ("away", why) if why else ("ok", "")
        if why or light["id"] in self.flashing:
            return
        said = self.home.states[entity]
        kind, kelvin = homeassistant.can(entity, said["a"])
        try:
            if (kind, kelvin) != (light["kind"], light.get("kelvin")):      # a light may only tell what it can do once it is reached
                light["state"] = checked(light["state"], {"on": light["state"]["on"]}, kind, kelvin)
                light.update(kind=kind, kelvin=kelvin)
            change = homeassistant.changed(said, light["state"])
            if self.show.has(light["id"]):      # an animation changes it all the time. Only somebody switching it off means something
                if change.get("on") is not False or self.show.settling:
                    return
                self.show.leave(light["id"])
                self._late[light["id"]] = time.monotonic() + LATE
                change = {"on": False}
            elif change.get("on") and time.monotonic() < self._late.pop(light["id"], 0.0):
                self._put(light, {"on": False})      # that was already on its way when somebody switched it off
                return
            if change:
                light["state"] = checked(light["state"], change, kind, kelvin)
        except LightError as exc:
            log.info("light %s says %r: %s", light["name"], said, exc)

    def _home(self) -> Home:
        if not self.home:
            raise LightError("This is a demo, so it leaves your Home Assistant alone")
        return self.home

    async def link_home(self, url: Any, token: Any) -> None:
        try:
            await self._home().connect(url, token)
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        self.changed()

    async def unlink_home(self) -> None:
        """Its key is deleted here, and its lights go from the list."""
        home = self._home()
        for light in [x for x in self.lights if x["address"].startswith(HOME)]:
            await self.remove(light["id"])
        for one in list(self.air.all):
            await self.air.remove(one["id"])
        try:
            await home.forget()
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        self.changed()

    async def find_home(self) -> list[dict[str, Any]]:
        """[{entity, name, area, kind, plug, air, away, unsure, added}]. unsure: Home Assistant doesn't say what it is, so ask before adding."""
        try:
            found = await self._home().find()
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        here = {x["address"] for x in self.lights} | {HOME + e for e in self.air.entities()}
        return [{**{k: v for k, v in f.items() if k != "kelvin"}, "added": HOME + f["entity"] in here} for f in found]

    async def add_home(self, entity: Any, sure: bool = False) -> dict[str, Any]:
        """One that a person picked, under the name it has there. Nothing about how it is set changes. `sure`: the person has said
        that a cover which doesn't say what it is, is a blind."""
        home = self._home()
        try:
            found = next((f for f in await home.find() if f["entity"] == entity), None)
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        if not found:
            raise LightError("Home Assistant doesn't have that any more. Look again")
        if found["unsure"] and sure is not True:
            raise LightError("Home Assistant doesn't say what that is. Add it only if it is a blind or a curtain")
        if found["air"]:
            return await self.air.add(found)
        if any(x["address"] == HOME + found["entity"] for x in self.lights):
            raise LightError("That is here already")
        if len(self.lights) >= MOST_LIGHTS:
            raise LightError(f"Up to {MOST_LIGHTS} lights")
        light = {"id": uuid.uuid4().hex[:8], "address": HOME + found["entity"], "name": text(found["name"][:40], "The name"), "kind": found["kind"],
                 "kelvin": found["kelvin"], "state": checked({}, {"on": False}, found["kind"], found["kelvin"])}
        self.lights.append(light)
        await self.save()
        await home.picks_changed()
        self.changed()
        return light

    def get(self, light_id: str) -> dict[str, Any]:
        for light in self.lights:
            if light["id"] == light_id:
                return light
        raise LightError("That light isn't here any more")

    def _begin(self, what: str, words: str = "", of: int = 1, lasts: float = 0, name: str = "") -> None:
        """``words`` say the first step, of ``of``; ``lasts`` is about how many seconds it takes, where that is known."""
        if self.doing:
            raise LightError("Already looking for lights. Wait a moment")
        self.doing = what
        self.progress = {"what": what, "name": name, "step": 1, "of": of, "words": words, "lasts": lasts} if words else None
        self.changed()

    def _step(self, step: int, words: str, lasts: float = 0) -> None:
        """The next step of what was begun, for every screen."""
        if self.progress:
            self.progress = {**self.progress, "step": step, "words": words, "lasts": lasts}
            self.changed()

    def _end(self) -> None:
        self.doing = ""
        self.progress = None
        self.changed()

    async def find(self) -> list[dict[str, Any]]:
        driver = self.driver()
        self._begin("finding", "Looking for lights nearby", lasts=getattr(driver, "LOOKS_FOR", 0))
        try:
            return await driver.find({x["address"] for x in self.lights})
        finally:
            self._end()

    async def add(self, key: Any, name: Any, kind: Any) -> dict[str, Any]:
        name = text(name, "The name")
        known_kind(kind)
        if len(self.lights) >= MOST_LIGHTS:
            raise LightError(f"Up to {MOST_LIGHTS} lights")
        driver = self.driver()
        self._begin("adding", "Connecting to the light and joining it", of=3, lasts=getattr(driver, "JOINS_FOR", 0), name=name)
        try:
            address = await driver.join(str(key), name)
            self._step(2, "Asking the light what it can do", 3)
            kind = await driver.kind(address) or kind
            self._step(3, "Saving it and switching it on", 1)
            kelvin = self._own_range(address, kind)
            # One that was reset and is added again takes its old place, so the looks still know it
            light = next((x for x in self.lights if x["address"] == address), None)
            if light:
                light.update(name=name, kind=kind, state=checked(light["state"], {"on": True}, kind, kelvin))
            else:
                light = {"id": uuid.uuid4().hex[:8], "address": address, "name": name, "kind": kind, "state": dict(START)}
                self.lights.append(light)
            self._put_range(light, kelvin)
            self._sent.pop(light["id"], None)
            await self.save()
            self.set(light["id"], {"on": True})
            return light
        finally:
            self._end()

    def _own_range(self, address: str, kind: str) -> list[int] | None:
        """From how warm to how cool, where that isn't as usual for its kind."""
        driver = self.driver()
        return list(APUTURE) if kind == "colour" and isinstance(driver, MeshLights) and driver.is_sidus(address) else None

    @staticmethod
    def _put_range(light: dict[str, Any], kelvin: list[int] | None) -> None:
        light.pop("kelvin", None)
        if kelvin:
            light["kelvin"] = kelvin

    async def rename(self, light_id: str, name: Any, kind: Any = None) -> None:
        """``kind`` too, for one that was added as the wrong kind."""
        light, name = self.get(light_id), text(name, "The name")
        if kind is not None:
            if not light["address"].startswith((KIT, HOME)):      # a plug-in and Home Assistant say themselves what their light can do
                kelvin = self._own_range(light["address"], known_kind(kind))
                light["state"] = checked(light["state"], {"on": light["state"]["on"]}, kind, kelvin)
                light["kind"] = kind
                self._put_range(light, kelvin)
        light["name"] = name
        await self.save()
        self.changed()

    async def remove(self, light_id: str, force: bool = False) -> None:
        """Frees the light, so that its own app can have it. ``force``: only here, for a light that is lost or was reset."""
        light = self.get(light_id)
        self.show.leave(light_id)
        task = self._work.pop(light_id, None)
        self._want.discard(light_id)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._of(light).leave(light["address"], force)
        self.lights = [x for x in self.lights if x["id"] != light_id]
        for look in self.looks:
            look["lights"].pop(light_id, None)
        self.looks = [x for x in self.looks if x["lights"]]
        for was in self._back:
            was["states"].pop(light_id, None)
        await self._drop_strips()
        self._said.pop(light_id, None)
        self._sent.pop(light_id, None)
        self._by_hand.pop(light_id, None)
        await self.save()
        if self.home and light["address"].startswith(HOME):
            await self.home.picks_changed()
        self.changed()

    def set(self, light_id: str, change: Any) -> None:
        """Takes effect at once here; the light follows. While a slider moves only the newest setting is sent."""
        light = self.get(light_id)
        if isinstance(change, dict) and "effect" in change:
            if not isinstance(change["effect"], dict):
                raise LightError("An effect has a name, a speed and more")
            on = self._has_effects(light) or self._on_strip(light_id)[1]
            try:
                change = {**change, "effect": on.known(change["effect"], light["state"].get("effect"))}
            except StripError as exc:
                raise LightError(str(exc)) from exc
        checked(light["state"], change, light["kind"], light.get("kelvin"))      # nothing is remembered for what can't be
        self._remember(light_id)
        self._set(light, change)
        self.changed()

    def _set(self, light: dict[str, Any], change: dict[str, Any]) -> None:
        light_id = light["id"]
        # In an animation its brightness is still a person's own, and its colour if the animation has none. With anything else it leaves
        stays = {"brightness"} | (set() if self.show.now and self.show.now["colours"] else {"mode", "kelvin", "hue", "saturation"})
        if self.show.has(light_id) and (set(change) - stays - {"on"} or change.get("on") is False):
            self.show.leave(light_id)
            self._sent.pop(light_id, None)
        self._put(light, change)
        self._by_hand[light_id] = self._by_hand.get(light_id, 0) + 1

    def _put(self, light: dict[str, Any], change: Any) -> None:
        light_id = light["id"]
        light["state"] = checked(light["state"], change, light["kind"], light.get("kelvin"))
        if not light.get("strip") and not tubes.model(light["address"]):      # from a look that was made with another light
            light["state"].pop("effect", None)
        elif not light.get("strip"):
            light["state"].setdefault("effect", dict(wled.EFFECT))      # so that a look with it plain ends one that runs
        if self.show.has(light_id) and not self.strip(light):      # the animation tells it
            return
        self._want.add(light_id)
        if light_id not in self._work or self._work[light_id].done():
            self._work[light_id] = asyncio.get_running_loop().create_task(self._follow(light), name=f"light-{light_id}")

    async def fade(self, to: dict[str, dict[str, Any]], seconds: float, animation: dict[str, Any] | None = None, air: dict[str, Any] | None = None) -> None:
        """All of these to how they should be, together, and then the animation. Cancelled, they stay as they are. One that a person changes
        meanwhile is theirs, and one that isn't here any more is left out."""
        if not to:
            return
        self._remember("")
        self._back[-1]["air"] = air or {}      # how the blinds and fans were that move with it
        self._halt()
        await self._fade(to, seconds)
        if animation:
            self._play(animation)
            self.changed()

    async def _fade(self, to: dict[str, dict[str, Any]], seconds: float) -> None:
        frm = {x["id"]: dict(x["state"]) for x in self.lights if x["id"] in to and x["state"] != checked(x["state"], to[x["id"]], x["kind"], x.get("kelvin"))}
        for light_id in frm:
            self._by_hand[light_id] = self._by_hand.get(light_id, 0) + 1      # another fade that has it lets go
        mine = {i: self._by_hand[i] for i in frm}
        began = time.monotonic()
        while frm:
            x = min(1.0, (time.monotonic() - began) / seconds) if seconds > 0 else 1.0
            here = {light["id"]: light for light in self.lights}
            frm = {i: s for i, s in frm.items() if i in here and self._by_hand.get(i) == mine[i]}
            for light_id, was in frm.items():
                light = here[light_id]
                self._put(light, part_way(was, checked(was, to[light_id], light["kind"], light.get("kelvin")), x))
            self.changed()
            if x >= 1:
                return
            await asyncio.sleep(min(FADE, max(0.01, seconds * (1 - x))))

    def set_all(self, on: bool) -> None:
        self._remember("")
        if not on:
            self._halt()
        for light in self.lights:
            if not self.show.has(light["id"]):
                self._set(light, {"on": on})
        self.changed()

    def switch(self, on: list[str], off: list[str]) -> None:
        """Some on, as they were last, and some off, as one change."""
        self._no_more_coming()
        self._remember("")
        for light in self.lights:
            if light["id"] in on or light["id"] in off:
                self._set(light, {"on": light["id"] in on})
        self.changed()

    def set_only(self, ids: Any) -> None:
        """These on, as they were last, and every other light off."""
        here = {x["id"] for x in self.lights}
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in here for i in ids):
            raise LightError("only is a list of the ids of lights")
        self._no_more_coming()
        self._remember("")
        for light in self.lights:
            if light["state"]["on"] != (light["id"] in ids):
                self._set(light, {"on": light["id"] in ids})
        self.changed()

    def _say(self, light: dict[str, Any], how: str, words: str = "") -> None:
        if self._said.get(light["id"]) != (how, words):
            self._said[light["id"]] = (how, words)
            self.changed()

    async def _follow(self, light: dict[str, Any]) -> None:
        light_id = light["id"]
        gap = homeassistant.STEP if light["address"].startswith(HOME) and not self.strip(light) else GAP
        while light_id in self._want:
            await self._send_newest(light, gap)
            if light_id not in self._want:
                try:
                    await self.save()      # a slow disk takes a while: what is asked for meanwhile is sent after it
                except LightError:
                    pass       # already in the log; the light itself is as asked
        # Nothing is waited for from here on, or what is heard meanwhile would be lost
        strip = self.strip(light)
        if strip and light_id in self._sent:
            self._as_strip_says(light, strip)
            self.changed()
        elif self.home and light["address"].startswith(HOME) and light_id in self._sent:
            self._as_home_says(light)      # what was changed there meanwhile
            self.changed()

    async def _send_newest(self, light: dict[str, Any], gap: float) -> None:
        light_id = light["id"]
        self._want.discard(light_id)
        state = dict(light["state"])
        was_on, when = self._sent.get(light_id, (False, -TRUST))
        try:
            await self._of(light).send(light["address"], state, not was_on or time.monotonic() - when > TRUST)
            self._sent[light_id] = (state["on"], time.monotonic())
            if self._said.get(light_id, ("",))[0] != "unsure":
                self._say(light, "ok")
        except LightError as exc:
            self._sent.pop(light_id, None)
            self._say(light, "away", str(exc))
        await asyncio.sleep(gap)
        if light_id in self._want:
            return
        await asyncio.sleep(max(0.0, SETTLED - gap))
        if light_id in self._want or light_id not in self._sent:
            return
        if state["on"]:      # one that is off may well not answer
            try:
                said = await self._of(light).read(light["address"])
                self._say(light, *(("unsure", NO_ANSWER) if said is None else ("ok",)))
            except LightError as exc:
                self._say(light, "away", str(exc))

    async def check(self) -> None:
        """Ask every light how it is set: someone may have used its knobs, or it is unplugged."""
        for light in list(self.lights):
            if self.show.has(light["id"]) or (light["id"] in self._work and not self._work[light["id"]].done()):
                continue
            before = dict(light["state"])
            try:
                said = await self._of(light).read(light["address"])
            except LightError as exc:
                self._say(light, "away", str(exc))
                continue
            if said and not before["on"] and not said.get("brightness"):
                said.pop("brightness", None)      # turned down to nothing and off: "on" must still give light
            if said and light["state"] == before:
                try:
                    light["state"] = checked(before, said, light["kind"], light.get("kelvin"))
                except LightError as exc:
                    log.warning("light %s says %r: %s", light["name"], said, exc)
            self._said[light["id"]] = ("unsure", "The light doesn't answer") if said is None and before["on"] else ("ok", "")
            self.changed()

    # ----- batteries --------------------------------------------------------------
    async def find_batteries(self) -> list[dict[str, Any]]:
        self._begin("batteries")
        try:
            return await self.batteries.find()
        except LightError:
            raise
        except ImportError as exc:
            raise LightError(NEEDS) from exc
        except Exception as exc:
            log.warning("looking for batteries: %s", exc)
            raise LightError(NO_BLUETOOTH) from exc
        finally:
            self._end()

    def _battery(self, battery_id: str) -> dict[str, str]:
        try:
            return self.batteries.get(battery_id)
        except KeyError as exc:
            raise LightError("That battery isn't here any more") from exc

    def _powers(self, value: Any) -> str:
        """What a battery is put on: anything that is here now, the Pi, or "" for a spare."""
        if value in ("", PI) or isinstance(value, str) and (any(x["id"] == value for x in self.lights) or value in self.other_kit()):
            return value
        raise LightError("What it powers isn't here any more. Choose again")

    async def add_battery(self, key: Any, name: Any, powers: Any) -> dict[str, str]:
        name, powers = text(name, "The name"), self._powers(powers)
        try:
            return await self.batteries.add(str(key), name, powers)
        except KeyError as exc:
            raise LightError("That battery isn't found any more. Look again") from exc
        except OverflowError as exc:
            raise LightError(f"There is room for {exc} batteries. Remove one first") from exc

    async def change_battery(self, battery_id: str, change: dict[str, Any]) -> None:
        """{name?, powers?}"""
        b = self._battery(battery_id)
        name = text(change["name"], "The name") if "name" in change else b["name"]
        powers = self._powers(change["powers"]) if "powers" in change else None
        b["name"] = name
        if powers is not None:
            self.batteries.match(b, powers)
        await self.batteries.save()

    async def remove_battery(self, battery_id: str) -> None:
        self._battery(battery_id)
        await self.batteries.remove(battery_id)

    async def put_back_battery(self, battery_id: str) -> dict[str, str]:
        try:
            return await self.batteries.put_back(battery_id)
        except KeyError as exc:
            raise LightError("That battery can't be put back. Add it again") from exc

    # ----- looks ----------------------------------------------------------------
    def look(self, look_id: str) -> dict[str, Any]:
        for look in self.looks:
            if look["id"] == look_id:
                return look
        raise LightError("That look isn't here any more")

    async def save_look(self, name: Any, project: Any = "", replace: bool = False, over: dict[str, Any] | None = None,
                        air: Any = None, lights: Any = None) -> dict[str, Any]:
        """``lights``: {id: how it is set}, for a look of only those, that they have never been in. None: how every light is now. ``over``: the look it takes the place of. ``air``: the ids of the blinds, fans and air conditioners it has too. None: those it had."""
        name, project = text(name, "The name"), text(project or "", "The project", empty=True)
        if not self.lights:
            raise LightError("Add a light first")
        if lights is None:
            now, animation = {light["id"]: copy.deepcopy(light["state"]) for light in self.lights}, copy.deepcopy(self.show.now)
        elif isinstance(lights, dict) and lights:
            now, animation = {x["id"]: checked({}, how, x["kind"], x.get("kelvin")) for x, how in ((self.get(str(i)), how) for i, how in lights.items())}, None
        else:
            raise LightError("lights is {a light's id: {on, brightness, ...}}")
        same = over or next((x for x in self.looks if (x["name"].casefold(), x["project"].casefold()) == (name.casefold(), project.casefold())), None)
        if same and not replace:
            raise LookThere(f"There is a look called {same['name']} already")
        here = {x["id"] for x in self.air.all}
        its = self.air.now([i for i in (same or {}).get("air", {}) if i in here] if air is None else air)
        if same:
            await self.gone.keep(LOOK, CHANGED, same)
            same.update(lights=now, animation=animation)
            same.pop("air", None)
        elif len(self.looks) >= MOST_LOOKS:
            raise LightError(f"Up to {MOST_LOOKS} looks")
        else:
            same = {"id": uuid.uuid4().hex[:8], "name": name, "project": project, "lights": now, "animation": animation}
            self.looks.append(same)
        if its:
            same["air"] = its
        await self.save()
        self.changed()
        return same

    def use_look(self, look_id: str, seconds: Any = 0, only: Any = False, air: bool = True, filming: bool = False) -> list[str]:
        """Lights that aren't in the look stay as they are, or with ``only`` go off. ``seconds``: how slowly it comes. ``air``: its blinds and
        fans too, which a script never moves. ``filming``: for a part. Returns what to say about those."""
        look, here = self.look(look_id), {x["id"]: x for x in self.lights}
        if not isinstance(only, bool):
            raise LightError("only is true or false")
        states = {**({i: {"on": False} for i in here} if only else {}), **look["lights"]}
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 <= seconds <= SLOWEST:
            raise LightError(f"A look can take from 0 to {SLOWEST} seconds")
        if seconds:
            self._no_more_coming()
            to = {i: copy.deepcopy(state) for i, state in states.items() if i in here}
            was, notes = self.air.use(look.get("air") if air else None, filming)
            self._coming = asyncio.get_running_loop().create_task(self.fade(to, seconds, copy.deepcopy(look.get("animation")), was), name="look")
            return notes
        self._remember("")
        self._halt()
        for light_id, state in states.items():
            if light_id in here:
                self._set(here[light_id], state)
        if look.get("animation"):
            self._play(look["animation"])
        was, notes = self.air.use(look.get("air") if air else None, filming)
        self._back[-1]["air"] = was
        self.changed()
        return notes

    def _no_more_coming(self) -> None:
        task, now = self._coming, asyncio.current_task()
        if task and task is not now:
            task.cancel()
            self._coming = None
        for part in self._part_coming - {now}:
            part.cancel()

    async def _end_cues(self) -> None:
        self._no_more_coming()
        if self._flash:
            self._flash.cancel()
            await asyncio.gather(self._flash, return_exceptions=True)

    def look_called(self, name: Any) -> dict[str, Any]:
        said = " ".join(name.split()).casefold() if isinstance(name, str) else ""
        found = [x for x in self.looks if x["name"].casefold() == said]
        if not found:
            raise LightError(f"There is no look called {str(name)[:40]}")
        return found[-1]

    def cue(self, data: Any) -> None:
        """What a mark in a script asks for: {look: a look's name or what cues.py can read, seconds, before} or {flash: true}.

        ``before``: the marks before this one, when the reader didn't come past them. A colour on one strip then stands on the look that it
        would have stood on."""
        if not isinstance(data, dict) or (data.get("flash") is True) == ("look" in data):
            raise LightError("A cue is a look by its name, a colour or an animation, or a flash")
        if data.get("flash") is True:
            self.flash()
            return
        seconds, before, read = data.get("seconds") or 0, data.get("before") or [], data.get("read")
        if read is not None and (not isinstance(read, str) or not 0 < len(read) <= MOST_READ):
            raise LightError(f"read is a name of up to {MOST_READ} letters")
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 <= seconds <= SLOWEST:
            raise LightError(f"The lights can take from 0 to {SLOWEST} seconds")
        if not isinstance(before, list) or len(before) > MOST_BEFORE:
            raise LightError(f"before is up to {MOST_BEFORE} marks")
        cue = self.read_cue(data["look"])
        if read and (self._read or {}).get("read") != read:
            self._read = {"read": read, **self._as_it_is()}      # before its first mark: what end_read() puts back
        known = [] if cue.look else [x for x in map(self._cue_or_none, before) if x]
        start = max((n for n, x in enumerate(known) if x.look), default=0)
        if not known:
            self._do_cue(cue, seconds)
            return
        self._remember("")
        back = list(self._back)
        for earlier in known[start:]:
            try:
                self._do_cue(earlier, 0)
            except LightError as exc:
                log.info("a cue before this one: %s", exc)
        try:
            self._do_cue(cue, seconds)
        finally:
            self._back[:] = back      # all of it is one change to put back

    async def end_read(self, read: Any) -> bool:
        """The read whose marks came with this name is over, or was stopped: the lights are as they were before its first mark. False: it changed nothing.

        Put it back, after that, brings back what the last mark set."""
        was = self._read
        if not was or was["read"] != read:
            return False
        self._read = None
        await self._end_cues()      # a flash that is still on would leave them as the last mark had them
        now = self._as_it_is()
        if (now["states"], now["animation"]) == (was["states"], was["animation"]):
            return False
        self._remember("")
        await self._as_it_was(was)
        return True

    def read_cue(self, said: Any) -> cues.Cue:
        effects = {e["name"]: None for x in self.lights if (on := self._has_effects(x)) for e in on.effects}
        try:
            return cues.read(said, self.looks, self.animations, self.lights, list(effects))
        except cues.CueError as exc:
            raise LightError(str(exc)) from exc

    def _cue_or_none(self, said: Any) -> cues.Cue | None:
        try:
            return self.read_cue(said)
        except LightError:
            return None

    def check_cues(self, names: Any) -> dict[str, Any]:
        """Which of these a mark can't say, and why, and what there is to offer for one."""
        if not isinstance(names, list) or len(names) > MOST_CHECKED:
            raise LightError(f"Send up to {MOST_CHECKED} names")
        unknown = {}
        for name in names:
            try:
                self.read_cue(name)
            except LightError as exc:
                unknown[str(name)[:200]] = str(exc)
        return {"unknown": unknown, "looks": [x["name"] for x in self.looks], "colours": [x.capitalize() for x in (*cues.COLOURS, *cues.WHITES)],
                "animations": [*(x["name"] for x in self.animations), *cues.OFFERED], "lights": [x["name"] for x in self.lights if x["kind"] != "switch"]}

    def _do_cue(self, cue: cues.Cue, seconds: float) -> None:
        if cue.look:
            self.use_look(cue.look["id"], seconds, air=False)
            return
        lights = [x for x in self.lights if x["id"] in cue.lights] if cue.lights else list(self.lights)
        if cue.animation or cue.motion:
            self._cue_animation(cue, lights, seconds)
            return
        if cue.effect:
            lights = [x for x in lights if (on := self._has_effects(x)) and any(cues.plain(e["name"]) == cues.plain(cue.effect) for e in on.effects)]
            if not lights:
                raise LightError(f"{cue.effect} is an effect of another light")
        elif cue.change.get("mode") == "colour":
            able = [x for x in lights if x["kind"] == "colour"]
            if not able:
                raise LightError(f"{lights[0]['name']} can't show colours" if cue.lights else "There is no light here that can show colours")
            lights = able
        if "brightness" in cue.change or "mode" in cue.change:      # a plug has neither
            lights = [x for x in lights if x["kind"] != "switch"] or lights
        if not cue.lights and (cue.effect or cue.change != {"on": True}):
            lights = [x for x in lights if x["state"]["on"]]
            if not lights and cue.change["on"]:
                raise LightError("Turn on the lights that should change first, or name them: blue on Desk lamp")
        to = {x["id"]: self._cue_state(x, cue) for x in lights}
        self._remember("")
        if not cue.lights:
            self._no_more_coming()
            if set(cue.change) - {"on", "brightness"} or cue.effect or not cue.change["on"]:
                self._halt()
        for light_id in to:
            if self.show.has(light_id) and set(to[light_id]) - {"on", "brightness"}:      # its own colour now, not the animation's
                self.show.leave(light_id)
                self._sent.pop(light_id, None)
        if seconds:
            task = asyncio.get_running_loop().create_task(self._fade(to, seconds), name="cue")
            self._part_coming.add(task)
            task.add_done_callback(self._part_coming.discard)
            return
        for light in lights:
            self._set(light, to[light["id"]])
        self.changed()

    def _cue_state(self, light: dict[str, Any], cue: cues.Cue) -> dict[str, Any]:
        """What changes about a light. A plain colour on a strip or a tube is one without an effect."""
        out, effect = dict(cue.change), cue.effect or ("Solid" if "mode" in cue.change else "")
        if out["on"] and not light["state"]["brightness"]:
            out.setdefault("brightness", START["brightness"])
        on = self._has_effects(light)
        if not effect or not on:
            return out
        now, change = light["state"].get("effect"), {"name": effect}
        if len(cue.colours) > 1:
            change["colours"] = cue.colours[1:]
        if cue.colours:
            out.update(cues.read(cue.colours[0], [], [], [], []).change)
        if effect != "Solid" or (now or {}).get("name") != effect:
            try:
                out["effect"] = on.known(change, now)
            except StripError as exc:
                raise LightError(str(exc)) from exc
        return out

    def _cue_animation(self, cue: cues.Cue, lights: list[dict[str, Any]], seconds: float) -> None:
        saved = {k: v for k, v in cue.animation.items() if k != "id"} if cue.animation else {
            "motion": cue.motion, "colours": cue.colours, **({"seconds": 3.0} if cue.motion == "flicker" else {})}
        if cue.animation and not cue.lights:
            theirs = [x for x in lights if x["id"] in saved["lights"]]
            lights = theirs or [x for x in lights if x["state"]["on"]]
        elif not cue.lights:
            lights = [x for x in lights if x["state"]["on"]]
        lights = [x for x in lights if x["kind"] != "switch"]
        if not lights:
            raise LightError("Turn on the lights that should take part first" if not cue.lights else "A plug can only be on or off, so it can't take part")
        animation = animate.checked({**saved, "lights": [x["id"] for x in lights]})
        to = {x["id"]: self._cue_state(x, cues.Cue(change={"on": True, **cue.change})) for x in lights}
        if seconds and animation["colours"]:      # it goes to the first colour, and moves from there
            first = cues.read(animation["colours"][0], [], [], [], []).change
            to = {i: {**change, **first} for i, change in to.items()}
        self._no_more_coming()
        if seconds:
            self._coming = asyncio.get_running_loop().create_task(self.fade(to, seconds, animation), name="cue")
            return
        self._remember("")
        for light in lights:
            self._put(light, to[light["id"]])
        self._play(animation)
        self.changed()

    def flash(self) -> None:
        """The lights that are on go to full white at once, and back to how they were. One more within a second does nothing."""
        lights = [x for x in self.lights if x["state"]["on"] and x["kind"] != "switch"]
        if not lights:
            raise LightError("Turn on the lights that should flash first")
        now = time.monotonic()
        if now - self._flashed < FLASHES or (self._flash and not self._flash.done()):
            return
        self._flashed = now
        self.flashing = {x["id"] for x in lights}
        self._flash = asyncio.get_running_loop().create_task(self._do_flash(lights), name="flash")

    def blink(self, light_id: str) -> None:
        """This one goes on for a moment, or off if it is on, and back: to see which one it is. Not something that Put it back undoes."""
        light = self.get(light_id)
        now = time.monotonic()
        if light["kind"] == "switch":
            raise LightError("That one only switches. Turn it on or off to see which it is")
        if now - self._flashed < FLASHES or (self._flash and not self._flash.done()):
            return
        self._flashed = now
        if self.show.has(light_id):      # an animation goes on through a flash, and would end if it was turned off
            self.flashing = {light_id}
            self._flash = asyncio.get_running_loop().create_task(self._do_flash([light]), name="flash")
        else:
            self._flash = asyncio.get_running_loop().create_task(self._do_blink(light), name="flash")

    async def _do_blink(self, light: dict[str, Any]) -> None:
        was = dict(light["state"])
        change = {"on": False} if was["on"] else {"on": True, "brightness": max(40, was["brightness"])}
        self._set(light, change)
        self.changed()
        mine = self._by_hand[light["id"]]
        try:
            await asyncio.sleep(BLINK)
        finally:
            if any(x is light for x in self.lights) and self._by_hand.get(light["id"]) == mine:      # else somebody has it by now
                self._set(light, {"on": was["on"], "brightness": was["brightness"]})
                self.changed()

    async def _do_flash(self, lights: list[dict[str, Any]]) -> None:
        strips: dict[Controller, list[dict[str, Any]]] = {}
        others = []
        for light in lights:
            on = self.strip(light)
            if on:
                strips.setdefault(on, []).append(light)
            else:
                others.append(light)
        try:
            done = await asyncio.gather(*(self._flash_strips(on, those) for on, those in strips.items()), *(self._flash_lamp(x) for x in others), return_exceptions=True)
            for why in done:
                if isinstance(why, Exception):
                    log.info("a flash: %s", why)
        finally:
            self.flashing = set()
            for light in others:
                self.show.told_again(light["id"])
        for on in strips:      # it may still say how bright the flash was
            try:
                await on.ask()
            except StripError as exc:
                log.info("after a flash: %s", exc)

    async def _flash_strips(self, on: Controller, lights: list[dict[str, Any]]) -> None:
        segs = {x["strip"]["seg"]: x for x in lights}
        try:
            await on.paint({n: ["ffffff"] * on.leds(n) for n in segs}, {n: 255 for n in segs}, now=True)
            began = time.monotonic()
            await asyncio.sleep(shows.FLASH)
            while (x := (time.monotonic() - began - shows.FLASH) / shows.FLASH_ENDS) < 1:
                left, picture = (1 - x) ** 2, {}
                for n, light in segs.items():
                    dim = light["state"]["brightness"] / 100
                    under = self.show.colours(light) or [tuple(c / 255 for c in wled.rgb_of(light["state"]))] * on.leds(n)
                    picture[n] = shows.hexes([tuple(c * dim + (1 - c * dim) * left for c in rgb) for rgb in under])
                await on.paint(picture)
                await asyncio.sleep(1 / shows.PICTURES)
        finally:
            bright = {n: max(1, round(x["state"]["brightness"] * 2.55)) for n, x in segs.items()}
            own = {n: (x["state"].get("effect") or wled.EFFECT)["freeze"] for n, x in segs.items() if not self.show.has(x["id"])}
            await on.calm(bright, own)

    async def _flash_lamp(self, light: dict[str, Any]) -> None:
        white = checked(light["state"], {"on": True, "mode": "white", "brightness": 100, "kelvin": 6500}, light["kind"], light.get("kelvin"))
        white.pop("effect", None)
        try:
            await self.send_now(light, white, False, 0.0)
            await asyncio.sleep(shows.FLASH * 2)
        finally:
            await self.send_now(light, dict(light["state"]), False, shows.FLASH_ENDS)

    def _free(self, name: str, project: str, mine: dict[str, Any] | None = None) -> None:
        for x in self.looks:
            if x is not mine and (x["name"].casefold(), x["project"].casefold()) == (name.casefold(), project.casefold()):
                raise LookThere(f"There is a look called {x['name']} already")

    async def change_look(self, look_id: str, data: dict[str, Any]) -> None:
        """{name?, project?}"""
        look = self.look(look_id)
        name = text(data["name"], "The name") if "name" in data else look["name"]
        project = text(data["project"] or "", "The project", empty=True) if "project" in data else look["project"]
        self._free(name, project, look)
        look.update(name=name, project=project)
        await self.save()
        self.changed()

    async def copy_look(self, look_id: str, project: Any = None) -> dict[str, Any]:
        """Another of it, in its own project unless one is given."""
        look = self.look(look_id)
        project = look["project"] if project is None else text(project, "The project", empty=True)
        if len(self.looks) >= MOST_LOOKS:
            raise LightError(f"Up to {MOST_LOOKS} looks")
        copied = {**copy.deepcopy(look), "id": uuid.uuid4().hex[:8], "name": free_name(look["name"], project, self.looks), "project": project}
        self.looks.append(copied)
        await self.save()
        self.changed()
        return copied

    async def look_again(self, look_id: str) -> str:
        """The look is how the lights are now, under the same id and name. Returns what restore() needs to undo it."""
        look = self.look(look_id)
        await self.save_look(look["name"], look["project"], replace=True, over=look)
        return self.gone.kept[-1]["id"]

    async def look_from(self, scene: dict[str, Any], name: Any = None) -> dict[str, Any]:
        """The lights of a scene as a look, with whatever else about them the scene keeps."""
        if not scene["lights"]:
            raise LightError("There are no lights in that scene")
        name = text(name or scene["name"], "The name")
        project = scene["project"][:40].rstrip()        # a look's is shorter
        self._free(name, project)
        if len(self.looks) >= MOST_LOOKS:
            raise LightError(f"Up to {MOST_LOOKS} looks")
        look = {**copy.deepcopy({k: v for k, v in scene.items() if k not in ONLY_SCENES}), "id": uuid.uuid4().hex[:8], "name": name, "project": project}
        self.looks.append(look)
        await self.save()
        self.changed()
        return look

    async def remove_look(self, look_id: str) -> str:
        """Returns what restore() needs to put it back."""
        look = self.look(look_id)
        gone, _ = await self.gone.keep(LOOK, DELETED, look)
        self.looks = [x for x in self.looks if x is not look]
        await self.save()
        self.changed()
        return gone

    async def restore_look(self, gone_id: str) -> dict[str, Any]:
        """A look that was deleted is back, with its id. One that was saved over is as it was before."""
        entry = self.gone.get(gone_id)
        try:
            look = read_look(entry["thing"])
        except (KeyError, TypeError, AttributeError) as exc:
            raise LightError("That look can't be read") from exc
        now = next((x for x in self.looks if x["id"] == look["id"]), None)
        if now:
            look.update(name=now["name"], project=now["project"])       # these weren't what was saved over
            self.looks[self.looks.index(now)] = look
        elif len(self.looks) >= MOST_LOOKS:
            raise LightError(f"Up to {MOST_LOOKS} looks")
        else:
            look["name"] = free_name(look["name"], look["project"], self.looks)
            self.looks.append(look)
        await self.save()
        await self.gone.forget(gone_id)
        self.changed()
        return look

    async def close(self) -> None:
        """The lights stay as they are. A strip goes on with its own effect, and an animation goes on when Multicam is back."""
        await self._end_cues()
        await self.air.close()
        playing = copy.deepcopy(self.show.now)
        for light_id in self.show.halt():
            light = next((x for x in self.lights if x["id"] == light_id), None)
            on = self.strip(light) if light else None
            if light and on:
                try:
                    await on.release(light["strip"]["seg"], (light["state"].get("effect") or wled.EFFECT)["freeze"])
                except StripError as exc:
                    log.info("letting go of a strip: %s", exc)
        if playing:
            self._goes_on = playing
            try:
                await self.save()
            except LightError:
                pass
        await self._close_strips()
        if self.home:
            await self.home.close()
        await self.batteries.close()
        if self._later:
            self._later.cancel()
        for task in self._work.values():
            task.cancel()
        await asyncio.gather(*self._work.values(), return_exceptions=True)
        if self._driver:
            try:
                await asyncio.wait_for(self._driver.close(), 5)
            except Exception as exc:  # noqa: BLE001
                log.info("closing the lights: %s", exc)


class LookThere(LightError):
    """Saving would replace a look."""
