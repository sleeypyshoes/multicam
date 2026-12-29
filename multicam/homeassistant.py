"""Lights, plugs, blinds, fans and air conditioning that a person's own Home Assistant controls, beside the studio lights (lights.py).

Its access key opens the whole house, and Home Assistant can't limit a key to some lights. So that is done here: only what
a person picked is ever listened to or switched. The key stays in home-assistant.json beside the config: no page, log or other
computer gets it, and it is only sent to an address on the person's own network.

One WebSocket (developers.home-assistant.io/docs/api/websocket) brings each change as it happens and takes the commands.
"""

from __future__ import annotations

import asyncio
import colorsys
import ipaddress
import json
import logging
import math
import re
import socket
from pathlib import Path
from typing import Any, Callable

import aiohttp
from aiohttp.abc import AbstractResolver
from yarl import URL

from .kit.link import OWN_NETWORK

log = logging.getLogger(__name__)

FILE = "home-assistant.json"
PORT = 8123                     # Home Assistant's own
CONNECT, ANSWER = 8.0, 10.0     # seconds. A bulb far away in a Zigbee network can take a few to obey
AGAIN = (2.0, 30.0)             # ... until the next try, the first time and at most
STEP = 0.5                      # ... between two settings of one light, which it glides over: a Zigbee network can't take more
BIGGEST = 64 << 20              # bytes in one message: a full house, when picking
TRANSITION = 32                 # in supported_features of a light
BLINDS = {"blind", "curtain", "shade", "shutter"}      # device_class of a cover
NOT_A_BLIND = re.compile(r"garage|gate|door", re.I)      # in the name of a cover that doesn't say what it is
A_BLIND = re.compile(r"blind|curtain|shade|shutter|drape", re.I)
COLOURS = {"hs", "xy", "rgb", "rgbw", "rgbww"}
KELVIN = (2700, 6500)           # for a light that mixes its white from colours, which Home Assistant does for us
CLOSE = {"brightness": 2, "hue": 6, "saturation": 6}      # what a lamp rounds: this near is what it was asked

AWAY = "Home Assistant doesn't answer. Is it on, and on the same network as this computer?"
NO_KEY = "Home Assistant doesn't accept the access key. Make a new one there, and connect it again"
NOT_LINKED = "Home Assistant isn't connected on this computer. Connect it under Set up"
NOT_HOME = "That isn't on your home network. Use the address you open Home Assistant with at home, such as 192.168.1.50"
GONE = "Home Assistant doesn't have this any more. If it was renamed there, remove it here and add it again"
UNPLUGGED = "Home Assistant can't reach it. Is it switched on at the wall?"


class HomeError(Exception):
    pass


class KeyRefused(HomeError):
    pass


def at_home(address: str) -> bool:
    """Whether an IP address is on the person's own network, or this computer."""
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or any(ip in net for net in OWN_NETWORK if net.version == ip.version)


class HomeOnly(AbstractResolver):
    """Looks names up, and only gives what is at home."""

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_UNSPEC) -> list[dict[str, Any]]:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM, family=socket.AF_UNSPEC)
        near = sorted((f for f in found if at_home(f[4][0])), key=lambda f: f[0] != socket.AF_INET)
        if not near:
            raise HomeError(NOT_HOME)
        return [{"hostname": host, "host": f[4][0], "port": port, "family": f[0], "proto": f[2], "flags": socket.AI_NUMERICHOST} for f in near]

    async def close(self) -> None:
        pass


def clean_url(given: Any) -> str:
    """What a person typed or copied from their browser, as http://host:port."""
    said = given.strip() if isinstance(given, str) else ""
    if not said or len(said) > 300 or re.search(r"\s", said):
        raise HomeError("Type in the address of Home Assistant, such as http://homeassistant.local:8123")
    try:
        url = URL(said if "://" in said else f"http://{said}")
        if url.scheme not in ("http", "https") or not url.host or url.user or url.password:
            raise ValueError
        port = url.explicit_port or (443 if url.scheme == "https" else PORT)
        return str(URL.build(scheme=url.scheme, host=url.host, port=port))
    except ValueError as exc:
        raise HomeError("That isn't an address. It looks like http://homeassistant.local:8123") from exc


def is_ours(entity: Any) -> bool:
    return isinstance(entity, str) and re.fullmatch(r"(light|switch|cover|fan|climate)\.[a-z0-9_]{1,250}", entity) is not None


def unsure(entity: str, attributes: dict[str, Any]) -> bool:
    """A cover that doesn't say what it is: many blinds are set up with no device_class. It is offered, and added only once a person
    has said that it is a blind (Lights.add_home). One whose name says garage, gate or door isn't offered, unless it says blind too."""
    if entity.split(".")[0] != "cover" or attributes.get("device_class"):
        return False
    said = f"{entity.split('.', 1)[1]} {attributes.get('friendly_name') or ''}"
    return bool(A_BLIND.search(said)) or not NOT_A_BLIND.search(said)


def air_kind(entity: str, attributes: dict[str, Any]) -> str:
    """blind, fan or air (conditioning), or "" for what is never offered: a garage door, a gate or a door is a cover too. A cover that
    doesn't say what it is counts as a blind here, and `unsure` says so. Neither is heating: a room gets too warm, or a house too
    cold, by a look."""
    domain = entity.split(".")[0]
    if domain == "cover":
        return "blind" if attributes.get("device_class") in BLINDS or unsure(entity, attributes) else ""
    if domain == "climate":
        return "air" if {"cool", "fan_only"} & set(attributes.get("hvac_modes") or []) else ""
    return "fan" if domain == "fan" else ""


def can(entity: str, attributes: dict[str, Any]) -> tuple[str, list[int]]:
    """What a light can do: its kind (colour, white, dim, switch) and the range of its white."""
    modes = set(attributes.get("supported_color_modes") or [])
    kelvin = list(KELVIN)
    if "color_temp" in modes:
        said = [attributes.get(f"{end}_color_temp_kelvin") for end in ("min", "max")]
        if all(isinstance(k, (int, float)) and 1000 <= k <= 20000 for k in said) and said[0] < said[1]:
            kelvin = [round(k) for k in said]
    if entity.startswith("switch.") or not modes - {"onoff", "unknown"}:
        return "switch", kelvin
    return "colour" if modes & COLOURS else "white" if "color_temp" in modes else "dim", kelvin


def white_as_colour(kelvin: float) -> tuple[float, float]:
    """The hue and saturation that Home Assistant mixes a white from (Tanner Helland's fit, as in its util/color.py)."""
    t = kelvin / 100
    red = 255 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    green = 99.4708025861 * math.log(t) - 161.1195681661 if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    blue = 255 if t >= 66 else 0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    hue, saturation, _ = colorsys.rgb_to_hsv(*(min(255.0, max(0.0, c)) / 255 for c in (red, green, blue)))
    return hue * 360, saturation * 100


def _near(key: str, a: float, b: float) -> bool:
    if key == "kelvin":
        return abs(a - b) <= max(a, b) * 0.03
    apart = abs(a - b)
    return (min(apart, 360 - apart) if key == "hue" else apart) <= CLOSE[key]


def changed(said: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """What is different in what Home Assistant says of a light, from how it is set here. What a lamp only rounded isn't."""
    if said["s"] != "on":
        # Down to nothing is off for Home Assistant. Here it stays on, so that the slider can come up again
        return {} if not state["on"] or not state["brightness"] else {"on": False}
    out: dict[str, Any] = {} if state["on"] else {"on": True}
    a = said["a"]
    now: dict[str, Any] = {}
    if isinstance(a.get("brightness"), (int, float)):
        now["brightness"] = min(100, max(1, round(a["brightness"] / 2.55)))
    if a.get("color_mode") == "color_temp" and isinstance(a.get("color_temp_kelvin"), (int, float)):
        now.update(mode="white", kelvin=round(a["color_temp_kelvin"]))
    elif a.get("color_mode") in COLOURS and isinstance(a.get("hs_color"), (list, tuple)) and len(a["hs_color"]) == 2:
        hue, saturation = a["hs_color"]
        mixed = white_as_colour(state["kelvin"])
        if not (state["mode"] == "white" and "color_temp" not in (a.get("supported_color_modes") or [])
                and _near("saturation", saturation, mixed[1]) and (saturation < 8 or _near("hue", hue, mixed[0]))):
            now.update(mode="colour", hue=round(hue), saturation=round(saturation))
            if now["saturation"] <= CLOSE["saturation"] and state["mode"] == "colour" and state["saturation"] <= CLOSE["saturation"]:
                now.pop("hue")      # white has no hue
    if now.get("mode", state["mode"]) != state["mode"]:
        return {**out, **now}
    now.pop("mode", None)
    return {**out, **{k: v for k, v in now.items() if not _near(k, v, state[k])}}


def command(entity: str, state: dict[str, Any], attributes: dict[str, Any], glide: float | None = None) -> tuple[str, dict[str, Any]]:
    """The service that sets a light like this, and its data."""
    kind, _ = can(entity, attributes)
    if not state["on"] or (kind != "switch" and not state["brightness"]):
        return "turn_off", {}
    if kind == "switch":
        return "turn_on", {}
    data: dict[str, Any] = {"brightness": max(1, round(state["brightness"] * 2.55))}
    if kind == "colour" and state["mode"] == "colour":
        data["hs_color"] = [state["hue"], state["saturation"]]
    elif kind in ("colour", "white"):
        data["color_temp_kelvin"] = state["kelvin"]
    if int(attributes.get("supported_features") or 0) & TRANSITION:
        data["transition"] = STEP if glide is None else glide
    return "turn_on", data


class Line:
    """One connection. ``async with`` it; HomeError if it can't be made."""

    def __init__(self, link: dict[str, str], heard: Callable[[int, dict[str, Any]], None] | None = None) -> None:
        self._link, self._heard = link, heard
        self._answers: dict[int, asyncio.Future] = {}
        self._last = 0
        self._http: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> "Line":
        url = URL(self._link["url"])
        try:
            if not at_home(url.host or ""):
                raise HomeError(NOT_HOME)
        except ValueError:
            pass       # a name: HomeOnly looks it up
        self._http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), connector=aiohttp.TCPConnector(resolver=HomeOnly(), use_dns_cache=False))
        try:
            async with asyncio.timeout(CONNECT):
                self._ws = await self._http.ws_connect(url / "api/websocket", heartbeat=20, max_msg_size=BIGGEST)
                # It may have sent us on to somewhere else. The key goes nowhere but home
                peer = self._ws.get_extra_info("peername")
                if not peer or not at_home(peer[0]):
                    raise HomeError(NOT_HOME)
                if (await self._ws.receive_json()).get("type") != "auth_required":
                    raise HomeError("That isn't Home Assistant")
                await self._ws.send_json({"type": "auth", "access_token": self._link["token"]})
                if (await self._ws.receive_json()).get("type") != "auth_ok":
                    raise KeyRefused(NO_KEY)
        except BaseException as exc:
            await self._http.close()
            cause: BaseException | None = exc
            while cause and not isinstance(cause, HomeError):      # HomeOnly's words, inside aiohttp's
                cause = cause.__cause__
            if cause:
                raise cause from None
            if isinstance(exc, aiohttp.ClientConnectorCertificateError):
                raise HomeError("Its certificate can't be checked. At home, use the address that starts with http://") from exc
            if isinstance(exc, aiohttp.WSServerHandshakeError):
                raise HomeError("Something answers there, but it isn't Home Assistant. Check the address") from exc
            if isinstance(exc, (aiohttp.ClientError, OSError, ValueError, TypeError, AttributeError, asyncio.TimeoutError)):
                raise HomeError(AWAY) from exc
            raise
        self._reader = asyncio.create_task(self._read(), name="home-assistant")
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self._reader.cancel()
        await asyncio.gather(self._reader, return_exceptions=True)
        assert self._http
        await self._http.close()

    async def _read(self) -> None:
        try:
            async for message in self._ws:
                if message.type is not aiohttp.WSMsgType.TEXT:
                    break
                said = json.loads(message.data)
                if said.get("type") == "result":
                    waits = self._answers.pop(said.get("id"), None)
                    if waits and not waits.done():
                        waits.set_result(said)
                elif said.get("type") == "event" and self._heard:
                    self._heard(said["id"], said["event"])
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("Home Assistant said something that can't be read: %r", exc)
        finally:
            answers, self._answers = self._answers, {}
            for waits in answers.values():
                if not waits.done():
                    waits.set_exception(HomeError(AWAY))

    async def over(self) -> None:
        """Until the connection is gone."""
        await asyncio.wait([self._reader])

    async def begin(self, what: str, **more: Any) -> tuple[int, asyncio.Future]:
        if self._reader.done():
            raise HomeError(AWAY)
        self._last += 1
        number, waits = self._last, asyncio.get_running_loop().create_future()
        self._answers[number] = waits
        try:
            await self._ws.send_json({"id": number, "type": what, **more})
        except (aiohttp.ClientError, OSError) as exc:
            self._answers.pop(number, None)
            raise HomeError(AWAY) from exc
        return number, waits

    async def ask(self, what: str, **more: Any) -> Any:
        number, waits = await self.begin(what, **more)
        try:
            said = await asyncio.wait_for(waits, ANSWER)
        except asyncio.TimeoutError as exc:
            raise HomeError("Sent, but Home Assistant didn't answer") from exc
        finally:
            self._answers.pop(number, None)
        if not said.get("success"):
            words = str((said.get("error") or {}).get("message") or "it can't be done")
            raise HomeError(f"Home Assistant says: {words[:160]}")
        return said.get("result")


class Home:
    """``picked``: the lights and plugs that a person chose, the only ones it is ever told about. ``heard``: called with the ones that
    changed. ``link``: where Home Assistant is, and its key."""

    def __init__(self, folder: Path, picked: Callable[[], set[str]], heard: Callable[[set[str]], None]) -> None:
        self.file = folder / FILE
        self._picked, self._heard = picked, heard
        self.link: dict[str, str] | None = None
        self.states: dict[str, dict[str, Any]] = {}
        self.problem = ""
        self.ready = False
        self._line: Line | None = None
        self._subscribed: tuple[int, set[str]] = (0, set())
        self._told = asyncio.Event()        # how they all are has come, after subscribing
        self._task: asyncio.Task | None = None
        self._asking = asyncio.Lock()
        # Called with {entity: {url, mac, seg}} for the picked ones that are strips on a WLED controller (wled.py)
        self.strips_found: Callable[[dict[str, dict[str, Any]]], None] | None = None
        self._looked: set[str] = set()      # those that it was looked up for
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            self.link = {"url": clean_url(data["url"]), "token": str(data["token"])}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, HomeError):
            log.error("%s can't be read: connect Home Assistant again", self.file)      # not why: that could quote the key

    def shown(self) -> dict[str, Any]:
        """For the pages: never the key."""
        return {"linked": self.link is not None, "url": self.link["url"] if self.link else "", "problem": self.problem}

    # ----- the connection -----------------------------------------------------------
    def watch(self) -> None:
        """Keeps connected from here on, as long as something is picked."""
        if self.link and self._picked() and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._run(), name="home-assistant-watch")

    async def close(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.ready, self.problem = False, ""
        self.states.clear()

    async def picks_changed(self) -> None:
        """Something was added or removed."""
        if not self._picked():
            await self.close()
        elif self.ready:
            try:
                await self._subscribe()
                await self._look_for_strips()
            except HomeError as exc:
                log.info("Home Assistant: %s", exc)      # the connection is gone, and is made again with the new ones
        else:
            self.watch()

    async def _run(self) -> None:
        wait = AGAIN[0]
        while self.link:
            try:
                async with Line(self.link, self._event) as self._line:
                    self._subscribed = (0, set())
                    await self._subscribe()
                    self.ready, self.problem, wait = True, "", AGAIN[0]
                    self._heard(self._picked())
                    self._looked.clear()
                    await self._look_for_strips()
                    await self._line.over()
                    self.problem = AWAY
            except HomeError as exc:
                self.problem = str(exc)
                if isinstance(exc, KeyRefused):      # not again and again: Home Assistant can shut out who keeps trying
                    self.link_refused()
                    return
            except Exception:  # noqa: BLE001
                log.exception("Home Assistant")
                self.problem = AWAY
            finally:
                self._line, self.ready = None, False
                self.states.clear()
            log.info("Home Assistant: %s", self.problem)
            self._heard(self._picked())
            await asyncio.sleep(wait)
            wait = min(wait * 2, AGAIN[1])

    def link_refused(self) -> None:
        self.problem = NO_KEY
        log.warning("Home Assistant: %s", NO_KEY)
        self._heard(self._picked())

    async def _subscribe(self) -> None:
        """Asks to be told about the picked ones, and no others."""
        async with self._asking:
            line, (old, had), now = self._line, self._subscribed, {e for e in self._picked() if is_ours(e)}
            if not line or not now or now == had:      # with none named, Home Assistant would tell about the whole house
                return
            number, waits = await line.begin("subscribe_entities", entity_ids=sorted(now))
            self._subscribed = (number, now)
            self._told.clear()
            for gone in set(self.states) - now:
                self.states.pop(gone)
            try:
                said = await asyncio.wait_for(waits, ANSWER)
                if not said.get("success"):
                    raise HomeError("Home Assistant is too old for this. Update it")
                await asyncio.wait_for(self._told.wait(), ANSWER)
            except asyncio.TimeoutError as exc:
                raise HomeError(AWAY) from exc
            if old:
                await line.ask("unsubscribe_events", subscription=old)

    async def _look_for_strips(self) -> None:
        line, new = self._line, {e for e in self._picked() if e.startswith("light.")} - self._looked
        if not line or not new or not self.strips_found:
            return
        self._looked |= new
        try:
            entities = {e["entity_id"]: e for e in await line.ask("config/entity_registry/list") if e["entity_id"] in new}
            devices = {d["id"]: d for d in await line.ask("config/device_registry/list")}
        except (HomeError, KeyError, TypeError) as exc:      # they work as lamps then
            log.info("where the LED strips are: %r", exc)
            return
        found = {}
        for entity, e in entities.items():
            device = devices.get(e.get("device_id")) or {}
            mac = next((i[1] for i in device.get("identifiers") or [] if len(i) == 2 and i[0] == "wled"), None)
            seg = re.fullmatch(rf"{re.escape(str(mac))}_(\d{{1,2}})", str(e.get("unique_id")))      # without a number: all of them together
            if mac and seg and str(device.get("configuration_url") or "").startswith("http://"):
                found[entity] = {"url": device["configuration_url"], "mac": str(mac).lower(), "seg": int(seg[1])}
        if found:
            self.strips_found(found)

    def _event(self, number: int, event: dict[str, Any]) -> None:
        if number != self._subscribed[0]:
            return
        mine = self._subscribed[1]
        told = set()
        for entity, new in (event.get("a") or {}).items():
            if entity in mine:
                self.states[entity] = {"s": new["s"], "a": dict(new.get("a") or {})}
                told.add(entity)
        for entity, diff in (event.get("c") or {}).items():
            if entity in self.states:
                old, plus = self.states[entity], diff.get("+") or {}
                attributes = {**old["a"], **(plus.get("a") or {})}
                for key in (diff.get("-") or {}).get("a") or []:
                    attributes.pop(key, None)
                self.states[entity] = {"s": plus.get("s", old["s"]), "a": attributes}
                told.add(entity)
        for entity in event.get("r") or []:
            if self.states.pop(entity, None):
                told.add(entity)
        self._told.set()
        if told and self.ready:
            self._heard(told)

    # ----- one light ----------------------------------------------------------------
    def why_not(self, entity: str) -> str:
        """Why this one can't be used now, or ""."""
        if not self.link:
            return NOT_LINKED
        if not self.ready:
            return self.problem or "Connecting to Home Assistant…"
        if entity not in self.states:
            return GONE
        return UNPLUGGED if self.states[entity]["s"] == "unavailable" else ""

    async def send(self, entity: str, state: dict[str, Any], glide: float | None = None) -> None:
        """``glide``: seconds it may take to get there."""
        if not is_ours(entity) or entity not in self._picked():
            raise HomeError("That wasn't picked, so it is left alone")
        until = asyncio.get_running_loop().time() + CONNECT      # Multicam, or the connection, may just have started
        while self.link and not self.ready and not self.problem and asyncio.get_running_loop().time() < until:
            await asyncio.sleep(0.05)
        why = self.why_not(entity)
        if why or not self._line:
            raise HomeError(why or AWAY)
        now = self.states[entity]
        service, data = command(entity, state, now["a"], glide)
        if not data and now["s"] == ("on" if service == "turn_on" else "off"):
            return      # a plug that is so already
        await self._line.ask("call_service", domain=entity.split(".")[0], service=service, service_data=data, target={"entity_id": entity})

    async def call(self, entity: str, domain: str, service: str, data: dict[str, Any]) -> None:
        """For what isn't a light (air.py)."""
        if not is_ours(entity) or entity not in self._picked() or entity.split(".")[0] != domain:
            raise HomeError("That wasn't picked, so it is left alone")
        why = self.why_not(entity)
        if why or not self._line:
            raise HomeError(why or AWAY)
        await self._line.ask("call_service", domain=domain, service=service, service_data=data, target={"entity_id": entity})

    # ----- connecting, and picking ----------------------------------------------------
    async def connect(self, url: Any, token: Any) -> None:
        """Both every time: whoever could change only the address could have the key sent to a place of their own."""
        link = self._link(url, token)
        async with Line(link):
            pass
        await asyncio.to_thread(self._keep, link)
        await self.close()
        self.link = link
        self.watch()

    async def keep(self, url: Any, token: Any) -> None:
        """One that works on the person's other computer (carry.py). Home Assistant may be off just now, so it isn't tried first."""
        link = self._link(url, token)
        await asyncio.to_thread(self._keep, link)
        await self.close()
        self.link = link

    @staticmethod
    def _link(url: Any, token: Any) -> dict[str, str]:
        token = token.strip() if isinstance(token, str) else ""
        if not re.fullmatch(r"[\x21-\x7e]{20,2000}", token):
            raise HomeError("Paste the whole access key. It is a long row of letters and numbers")
        return {"url": clean_url(url), "token": token}

    def _keep(self, link: dict[str, str]) -> None:
        from .vendor.meshlight.state_file import atomic_write      # only this person's account may read it

        try:
            atomic_write(self.file, json.dumps(link))
        except OSError as exc:
            raise HomeError("Couldn't save this on the computer. Is its disk full?") from exc

    async def forget(self) -> None:
        await self.close()
        try:
            await asyncio.to_thread(self.file.unlink, missing_ok=True)
        except OSError as exc:
            raise HomeError(f"{self.file} couldn't be deleted") from exc
        self.link = None

    async def find(self) -> list[dict[str, Any]]:
        """The lights, plugs, blinds, fans and air conditioners there are, for a person to pick from. Settings of a device, which are switches too, are left out."""
        if not self.link:
            raise HomeError(NOT_LINKED)
        async with Line(self.link) as line:
            states = await line.ask("get_states")
            lists = []
            for what in ("entity", "device", "area"):
                try:
                    lists.append(await line.ask(f"config/{what}_registry/list"))
                except HomeError as exc:      # only the rooms are missing then
                    log.info("no list of each %s: %s", what, exc)
                    lists.append([])
        entities = {e["entity_id"]: e for e in lists[0]}
        devices = {d["id"]: d for d in lists[1]}
        areas = {a["area_id"]: a["name"] for a in lists[2]}
        out = []
        for state in states:
            entity, known = state["entity_id"], entities.get(state["entity_id"], {})
            if not is_ours(entity) or known.get("entity_category") or known.get("hidden_by"):
                continue
            area = known.get("area_id") or devices.get(known.get("device_id"), {}).get("area_id")
            air = entity.split(".")[0] in ("cover", "fan", "climate")
            kind, kelvin = (air_kind(entity, state["attributes"]), []) if air else can(entity, state["attributes"])
            if not kind:
                continue
            out.append({"entity": entity, "name": str(state["attributes"].get("friendly_name") or entity.split(".")[1].replace("_", " "))[:80],
                        "area": areas.get(area, ""), "kind": kind, "kelvin": kelvin, "plug": entity.startswith("switch."), "air": air,
                        "away": state["state"] == "unavailable", "unsure": unsure(entity, state["attributes"])})
        return sorted(out, key=lambda x: (x["plug"], x["air"], not x["area"], x["area"].casefold(), x["name"].casefold()))
