"""Studio lights: on and off, brightness, white and colour, and looks (how every light was set) to bring back.

SmallRig lights that work with the SmallGoGo app are Bluetooth Mesh lights. A light belongs to one network at a time, so it must be
removed from SmallGoGo before it can be added here; removing it here frees it again. One Bluetooth connection reaches all of them.
The protocol is in vendor/meshlight, and is not SmallRig's own documentation: see docs/lights.md for what was tried on which light.

Files beside the config: lights.json (names, how they are set, looks), removed.json (gone.py) and lights-mesh.json (the keys of our light network: without it
every light has to be reset). Pretend lights, in a demo, need no Bluetooth.

Lights that a person's Home Assistant controls can be among them (homeassistant.py), and so can those of plug-ins (kit/).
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

from . import homeassistant
from .batteries import Batteries
from .gone import CHANGED, DELETED, LOOK, Gone, free_name
from .homeassistant import Home, HomeError
from .kit import Kit, KitError

log = logging.getLogger(__name__)

MOST_LIGHTS, MOST_LOOKS = 24, 100
ONLY_SCENES = {"places", "live", "seconds", "plays", "pictures", "room", "saved"}      # what a scene has and a look doesn't (scenes.py)
KELVIN = {"colour": (2700, 10000), "white": (2700, 6500)}      # RC 100C and RC 100B, from SmallRig's pages
KINDS = (*KELVIN, "dim", "switch")      # those from Home Assistant can also be a lamp that only dims, or one that is only on or off
RANGES = {"brightness": (0, 100), "hue": (0, 360), "saturation": (0, 100)}
START = {"on": True, "mode": "white", "brightness": 50, "kelvin": 5600, "hue": 0, "saturation": 100}
GAP = 0.08             # seconds between two commands to one light while a slider moves
SETTLED = 0.5          # ... without a change before the light is asked how it is set
AFTER_ON = 0.6         # an RC 120B leaves out a command that comes right after "on"
TRUST = 30.0           # seconds our idea of whether a light is on holds: someone may have pressed its button

ASKING = 2.0           # seconds a light gets to answer

NEEDS = "Lights need two extra parts (bleak and cryptography). For a copy run with Python: pip install bleak cryptography"
NO_BLUETOOTH = "Bluetooth isn't answering. Check that this computer has Bluetooth and that it is turned on"
NOT_REACHED = "Not reached. Is it plugged in, close by, and is SmallGoGo closed on your phone?"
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
            "lights": {str(k): checked({}, v, "colour") for k, v in e["lights"].items()}}


def known_kind(kind: Any) -> str:
    if not isinstance(kind, str) or kind not in KELVIN:
        raise LightError("Choose what the light can do: white, or white and colour")
    return kind


def checked(state: dict[str, Any], change: Any, kind: str, kelvin: list[int] | None = None) -> dict[str, Any]:
    """``state`` with ``change`` in it, in range for this kind of light. ``kelvin``: its own range, from a plug-in."""
    if not isinstance(change, dict) or not change or set(change) - set(START):
        raise LightError(f"Send any of {', '.join(START)}")
    out = {**START, **state, **change}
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


class Pretend:
    """Lights that aren't there."""

    def __init__(self) -> None:
        self.around = {"pretend-colour": "Pretend colour light", "pretend-white": "Pretend white light"}
        self.lights: dict[str, dict[str, Any]] = {}
        self.away: set[str] = set()

    async def find(self) -> list[dict[str, Any]]:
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
    """SmallRig's Bluetooth lights. ``ble``: the module that has the radio (the tests bring their own)."""

    def __init__(self, keys_file: Path, ble: Any = None) -> None:
        try:
            from .vendor.meshlight import state_file, store
            from .vendor.meshlight.mesh_client import MeshClient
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
        write = state_file.make_state_writer(keys_file)

        async def save(keys: dict[str, Any]) -> None:
            await write(store.serialize_mesh_state(keys))

        # No deadline of its own: Lights sends only the newest setting, so nothing old waits in a queue here
        self.client = MeshClient(
            get_state=lambda: self.keys, persist_state=save, command_deadline_s=0,
            scan_for_lamp_advertisements=ble.scan_for_lamp_advertisements, open_provisioning_connection=ble.open_provisioning_connection,
            open_proxy_connection=ble.open_proxy_connection, wait_for_proxy_advertisement=ble.wait_for_proxy_advertisement)

    def _known(self, address: str) -> bool:
        return any(n["uuid"] == address for n in self.client.list_nodes())

    async def find(self) -> list[dict[str, Any]]:
        """Only listens: nothing is sent to a light, so SmallGoGo keeps the ones it has."""
        try:
            found = await self.client.discover()
        except Exception as exc:
            log.warning("looking for lights: %s", exc)
            raise LightError(NO_BLUETOOTH) from exc
        return [{"key": f["ble_device_id"], "name": f["name"] or "Light", "signal": f["rssi"], "free": f["kind"] == "unprovisioned"}
                for f in sorted(found, key=lambda f: -(f["rssi"] or -999)) if not f.get("ours")]

    async def join(self, key: str, name: str) -> str:
        before = {n["uuid"] for n in self.client.list_nodes()}
        why = None
        try:
            done = await self.client.provision(ble_device_id=key, name=name)
            if done["configured"]:
                return done["uuid"]
        except Exception as exc:
            log.warning("adding a light: %s", exc)
            why = exc
        # Half way: the light may have our keys already. Finish it if it answers, or leave nothing of it here
        for node in [n for n in self.client.list_nodes() if n["uuid"] not in before]:
            try:
                await self.client.configure_node(next(n for n in self.keys["nodes"] if n["uuid"] == node["uuid"]))
                return node["uuid"]
            except Exception as exc:
                log.warning("finishing a light: %s", exc)
                await self.client.forget(node["uuid"], force_local=True)
        raise LightError("Couldn't add the light. Bring it close, remove it from SmallGoGo and close that app, "
                         "reset the light's Bluetooth, then look again") from why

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

    async def read(self, address: str) -> dict[str, Any] | None:
        """How the light says it is set, or None if it doesn't say. LightError: no Bluetooth connection to any of our lights."""
        try:
            await self.client.connect()
        except Exception as exc:
            log.warning("light %s: %s", address, exc)
            raise LightError(NOT_REACHED) from exc
        try:
            said = await self.client.read_status(address, timeout_s=ASKING, close_on_timeout=False)
        except Exception as exc:
            log.info("light %s doesn't say how it is set: %s", address, exc)
            return None
        if said["type"] == "hsi":
            return {"mode": "colour", "hue": said["hue"], "saturation": said["sat"], "brightness": said["intensity"]}
        if said["type"] == "cct":
            return {"mode": "white", "kelvin": said["kelvin"], "brightness": said["intensity"]}
        return {}      # an effect, or set in a way we don't know: it answered

    async def kind(self, address: str) -> str | None:
        """What it can do, by the model it says it is ("2:100B_M01_L01"); None if it doesn't say."""
        try:
            model = (await self.client.read_version(address, timeout_s=ASKING, close_on_timeout=False))["type"]
        except Exception as exc:
            log.info("light %s doesn't say what it is: %s", address, exc)
            return None
        log.info("light %s says it is %s", address, model)
        found = re.match(r"(?:\d+:)?\d+([BC])(?:_|$)", model)
        return {"B": "white", "C": "colour"}[found[1]] if found else None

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


KIT = "kit:"
HOME = "ha:"
CONNECTS = 10.0      # seconds that a setting waits for a plug-in's light that is still connecting
FADE = 0.1             # seconds between two steps of a fade


def part_way(a: dict[str, Any], b: dict[str, Any], x: float) -> dict[str, Any]:
    """How a light is set at ``x`` (0 to 1) of a fade from ``a`` to ``b``. White and colour meet where the colour has no strength."""
    if x >= 1:
        return dict(b)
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
        self.home = Home(folder, lambda: {x["address"].removeprefix(HOME) for x in self.lights if x["address"].startswith(HOME)}, self._home_says) if folder else None
        self._home_lights = HomeLights(self.home, self) if self.home else None
        self.looks: list[dict[str, Any]] = []
        self.gone = Gone(folder)        # the looks and scenes that were deleted or saved over
        self.doing = ""          # "finding" or "adding", for every screen
        self._emit, self._ble = emit, ble
        self._driver: Pretend | MeshLights | None = None
        self._work: dict[str, asyncio.Task] = {}
        self._want: set[str] = set()
        self._by_hand: dict[str, int] = {}      # light id -> how often anybody set it, so a fade leaves alone what a person took over
        self._sent: dict[str, tuple[bool, float]] = {}      # light id -> (on?, when) of the last command that went out
        self._said: dict[str, tuple[str, str]] = {}         # light id -> (how it is: "" ok away unsure, in words)
        self._saving = asyncio.Lock()
        self._later: asyncio.TimerHandle | None = None
        self.batteries = Batteries(folder, self.changed, radio)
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
                self.lights.append({"id": str(entry["id"]), "address": str(entry["address"]), "name": text(entry["name"], "A name"), "kind": kind,
                                    "state": checked({}, entry["state"], kind, entry.get("kelvin")), **({"kelvin": entry["kelvin"]} if entry.get("kelvin") else {})})
            except (LightError, KeyError, TypeError) as exc:
                log.error("left out a light that can't be read (%r): %r", exc, entry)
        for entry in data.get("looks") or []:
            try:
                self.looks.append(read_look(entry))
            except (LightError, KeyError, TypeError, AttributeError) as exc:
                log.error("left out a look that can't be read (%r): %r", exc, entry)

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
            data = json.dumps({"lights": self.lights, "looks": self.looks}, indent=2)
            try:
                await asyncio.to_thread(atomic_write, self.file, data)
            except OSError as exc:
                log.error("couldn't save the lights: %s", exc)
                raise LightError("Couldn't save the lights on this computer. Is its disk full?") from exc

    async def let_go(self) -> None:
        """Another computer may use the lights from here on (carry.py). They stay as they are."""
        for light_id in self._by_hand:
            self._by_hand[light_id] += 1      # a fade that goes on leaves them alone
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
        self.lights, self.looks = [], []
        self._load()
        self.batteries.read_again()

    # ----- what screens see -----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        out = []
        for light in self.lights:
            how, words = self._said.get(light["id"], ("", ""))
            low, high = light.get("kelvin") or KELVIN.get(light["kind"], KELVIN["white"])
            out.append({**{k: light[k] for k in ("id", "name", "kind", "state")}, "status": how, "problem": words, "kelvin_range": [low, high],
                        "kit": self._kit_part(light), "home": light["address"].startswith(HOME)})
        return {"lights": out, "looks": self.looks, "batteries": self.batteries.to_list(), "doing": self.doing,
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
        if light["address"].startswith(HOME):
            if not self._home_lights:
                raise LightError("Home Assistant isn't used here")
            return self._home_lights
        if not light["address"].startswith(KIT):
            return self.driver()
        if not self._kit_lights:
            raise LightError("Plug-ins don't work here")
        return self._kit_lights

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
            if said and light["id"] not in self._want and (light["id"] not in self._work or self._work[light["id"]].done()):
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
        entity = light["address"].removeprefix(HOME)
        why = self.home.why_not(entity)
        self._said[light["id"]] = ("away", why) if why else ("ok", "")
        if why:
            return
        said = self.home.states[entity]
        kind, kelvin = homeassistant.can(entity, said["a"])
        try:
            if (kind, kelvin) != (light["kind"], light.get("kelvin")):      # a light may only tell what it can do once it is reached
                light["state"] = checked(light["state"], {"on": light["state"]["on"]}, kind, kelvin)
                light.update(kind=kind, kelvin=kelvin)
            change = homeassistant.changed(said, light["state"])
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
        try:
            await home.forget()
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        self.changed()

    async def find_home(self) -> list[dict[str, Any]]:
        """[{entity, name, area, kind, plug, away, added}]"""
        try:
            found = await self._home().find()
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        here = {x["address"] for x in self.lights}
        return [{**{k: v for k, v in f.items() if k != "kelvin"}, "added": HOME + f["entity"] in here} for f in found]

    async def add_home(self, entity: Any) -> dict[str, Any]:
        """One that a person picked, under the name it has there. Nothing about how it is set changes."""
        home = self._home()
        try:
            found = next((f for f in await home.find() if f["entity"] == entity), None)
        except HomeError as exc:
            raise LightError(str(exc)) from exc
        if not found:
            raise LightError("Home Assistant doesn't have that any more. Look again")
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

    def _begin(self, what: str) -> None:
        if self.doing:
            raise LightError("Already looking for lights. Wait a moment")
        self.doing = what
        self.changed()

    def _end(self) -> None:
        self.doing = ""
        self.changed()

    async def find(self) -> list[dict[str, Any]]:
        driver = self.driver()
        self._begin("finding")
        try:
            return await driver.find()
        finally:
            self._end()

    async def add(self, key: Any, name: Any, kind: Any) -> dict[str, Any]:
        name = text(name, "The name")
        known_kind(kind)
        if len(self.lights) >= MOST_LIGHTS:
            raise LightError(f"Up to {MOST_LIGHTS} lights")
        driver = self.driver()
        self._begin("adding")
        try:
            address = await driver.join(str(key), name)
            kind = await driver.kind(address) or kind
            # One that was reset and is added again takes its old place, so the looks still know it
            light = next((x for x in self.lights if x["address"] == address), None)
            if light:
                light.update(name=name, kind=kind, state=checked(light["state"], {"on": True}, kind))
            else:
                light = {"id": uuid.uuid4().hex[:8], "address": address, "name": name, "kind": kind, "state": dict(START)}
                self.lights.append(light)
            self._sent.pop(light["id"], None)
            await self.save()
            self.set(light["id"], {"on": True})
            return light
        finally:
            self._end()

    async def rename(self, light_id: str, name: Any, kind: Any = None) -> None:
        """``kind`` too, for one that was added as the wrong kind."""
        light, name = self.get(light_id), text(name, "The name")
        if kind is not None:
            if not light["address"].startswith((KIT, HOME)):      # a plug-in and Home Assistant say themselves what their light can do
                light["state"] = checked(light["state"], {"on": light["state"]["on"]}, known_kind(kind))
                light["kind"] = kind
        light["name"] = name
        await self.save()
        self.changed()

    async def remove(self, light_id: str, force: bool = False) -> None:
        """Frees the light, so that SmallGoGo can have it. ``force``: only here, for a light that is lost or was reset."""
        light = self.get(light_id)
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
        self._said.pop(light_id, None)
        self._sent.pop(light_id, None)
        self._by_hand.pop(light_id, None)
        await self.save()
        if self.home and light["address"].startswith(HOME):
            await self.home.picks_changed()
        self.changed()

    def set(self, light_id: str, change: Any) -> None:
        """Takes effect at once here; the light follows. While a slider moves only the newest setting is sent."""
        self._put(self.get(light_id), change)
        self._by_hand[light_id] = self._by_hand.get(light_id, 0) + 1
        self.changed()

    def _put(self, light: dict[str, Any], change: Any) -> None:
        light_id = light["id"]
        light["state"] = checked(light["state"], change, light["kind"], light.get("kelvin"))
        self._want.add(light_id)
        if light_id not in self._work or self._work[light_id].done():
            self._work[light_id] = asyncio.get_running_loop().create_task(self._follow(light), name=f"light-{light_id}")

    async def fade(self, to: dict[str, dict[str, Any]], seconds: float) -> None:
        """All of these to how they should be, together. Cancelled, they stay as they are. One that a person changes meanwhile is theirs,
        and one that isn't here any more is left out."""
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
        for light in self.lights:
            self.set(light["id"], {"on": on})

    def _say(self, light: dict[str, Any], how: str, words: str = "") -> None:
        if self._said.get(light["id"]) != (how, words):
            self._said[light["id"]] = (how, words)
            self.changed()

    async def _follow(self, light: dict[str, Any]) -> None:
        light_id = light["id"]
        gap = homeassistant.STEP if light["address"].startswith(HOME) else GAP
        while light_id in self._want:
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
                continue
            await asyncio.sleep(max(0.0, SETTLED - gap))
            if light_id in self._want or light_id not in self._sent:
                continue
            if state["on"]:      # one that is off may well not answer
                try:
                    said = await self._of(light).read(light["address"])
                    self._say(light, *(("unsure", NO_ANSWER) if said is None else ("ok",)))
                except LightError as exc:
                    self._say(light, "away", str(exc))
        if self.home and light["address"].startswith(HOME) and light_id in self._sent:
            self._as_home_says(light)      # what was changed there meanwhile
            self.changed()
        try:
            await self.save()
        except LightError:
            pass       # already in the log; the light itself is as asked

    async def check(self) -> None:
        """Ask every light how it is set: someone may have used its knobs, or it is unplugged."""
        for light in list(self.lights):
            if light["id"] in self._work and not self._work[light["id"]].done():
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
    async def find_batteries(self) -> int:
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

    async def rename_battery(self, battery_id: str, name: Any) -> None:
        self._battery(battery_id)["name"] = text(name, "The name")
        await self.batteries.save()

    async def remove_battery(self, battery_id: str) -> None:
        self._battery(battery_id)
        await self.batteries.remove(battery_id)

    # ----- looks ----------------------------------------------------------------
    def look(self, look_id: str) -> dict[str, Any]:
        for look in self.looks:
            if look["id"] == look_id:
                return look
        raise LightError("That look isn't here any more")

    async def save_look(self, name: Any, project: Any = "", replace: bool = False, over: dict[str, Any] | None = None) -> dict[str, Any]:
        """``over``: the look it takes the place of."""
        name, project = text(name, "The name"), text(project or "", "The project", empty=True)
        if not self.lights:
            raise LightError("Add a light first")
        now = {light["id"]: dict(light["state"]) for light in self.lights}
        same = over or next((x for x in self.looks if (x["name"].casefold(), x["project"].casefold()) == (name.casefold(), project.casefold())), None)
        if same and not replace:
            raise LookThere(f"There is a look called {same['name']} already")
        if same:
            await self.gone.keep(LOOK, CHANGED, same)
            same["lights"] = now
        elif len(self.looks) >= MOST_LOOKS:
            raise LightError(f"Up to {MOST_LOOKS} looks")
        else:
            same = {"id": uuid.uuid4().hex[:8], "name": name, "project": project, "lights": now}
            self.looks.append(same)
        await self.save()
        self.changed()
        return same

    def use_look(self, look_id: str) -> None:
        """Lights added since the look was saved stay as they are."""
        for light_id, state in self.look(look_id)["lights"].items():
            if any(x["id"] == light_id for x in self.lights):
                self.set(light_id, state)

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
        """The lights stay as they are."""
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
