"""LED strips on a WLED controller (kno.wled.ge), spoken to directly over its own WebSocket.

A controller drives one long row of LEDs, cut into segments. Each segment is a light here (lights.py). Beside on, brightness and colour, it
has an effect with a speed, an intensity, a palette and two more colours, and every LED of it can be given a colour of its own (animate.py).

A strip that a person added from Home Assistant is reached this way too: Home Assistant says where its controller is, and passes on less
than the controller can do. Only the segments that were added are ever changed.
"""

from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import re
import time
from typing import Any, Callable

import aiohttp
from yarl import URL

from .homeassistant import HomeError, HomeOnly, at_home, white_as_colour

log = logging.getLogger(__name__)

CONNECT, ANSWER = 6.0, 3.0      # seconds
AGAIN = (2.0, 30.0)             # ... until the next try, the first time and at most
GLIDE = 2                       # tenths of a second it takes over a change
MOST_BYTES = 1400               # in one message: it reads no more than one network packet (1428)
LEDS_IN_ONE = 140               # LEDs with a colour of their own that fit in that
IN_FLIGHT = 2                   # messages of a picture that it hasn't answered yet, before the next one waits for it
PATIENCE = 0.12                 # seconds that wait lasts. It says nothing for up to a second after a setting changed
MOST_WAITING = 10               # messages without any answer, before pictures are left out: later they would all come at once
SILENT = 1.0                    # ... but one in this many seconds, to see whether it is back
WHOLE = 2.0                     # seconds until every LED is told again, and not only those that changed
NEAR = {"hue": 3, "saturation": 3}

AWAY = "The LED controller doesn't answer. Is it on, and on the same network as this computer?"
NOT_ONE = "That isn't a WLED controller. Check the address"
NOT_HOME = "That isn't on your home network. Use the controller's address at home, such as 192.168.1.60"

EFFECT: dict[str, Any] = {
    "name": "Solid", "speed": 50, "intensity": 50, "palette": "Default", "colours": ["#000000", "#000000"], "reverse": False, "mirror": False,
    "freeze": False, "grouping": 1, "spacing": 0, "c1": 50, "c2": 50, "c3": 50, "o1": False, "o2": False, "o3": False, "sound": False}
PERCENT = {"speed": ("sx", 255), "intensity": ("ix", 255), "c1": ("c1", 255), "c2": ("c2", 255), "c3": ("c3", 31)}
SWITCHES = {"reverse": "rev", "mirror": "mi", "freeze": "frz", "o1": "o1", "o2": "o2", "o3": "o3"}
COUNTS = {"grouping": ("grp", 1, 100), "spacing": ("spc", 0, 100)}
SOUND = "AudioReactive"         # what the part of WLED that listens is called


class StripError(Exception):
    pass


def hex_colour(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise StripError("A colour looks like #ff8800")
    return value.lower()


def checked_effect(now: dict[str, Any] | None, change: Any) -> dict[str, Any]:
    """``now`` with ``change`` in it. StripError for what can't be."""
    if not isinstance(change, dict) or not change or set(change) - set(EFFECT):
        raise StripError(f"An effect has any of {', '.join(EFFECT)}")
    out = {**EFFECT, **(now or {}), **change}
    for key in ("name", "palette"):
        if not isinstance(out[key], str) or not 0 < len(out[key]) <= 60:
            raise StripError(f"The effect's {key} needs to be one from the list")
    for key in PERCENT:
        if isinstance(out[key], bool) or not isinstance(out[key], (int, float)) or not 0 <= out[key] <= 100:
            raise StripError(f"{key} must be from 0 to 100")
        out[key] = round(out[key])
    for key, (_, low, high) in COUNTS.items():
        if isinstance(out[key], bool) or not isinstance(out[key], int) or not low <= out[key] <= high:
            raise StripError(f"{key} must be from {low} to {high}")
    for key in (*SWITCHES, "sound"):
        if not isinstance(out[key], bool):
            raise StripError(f"{key} is true or false")
    colours = out["colours"]
    if not isinstance(colours, list) or not 1 <= len(colours) <= 2:
        raise StripError("colours are the second and the third colour")
    old = (now or EFFECT)["colours"]
    out["colours"] = [hex_colour(c) for c in colours] + old[len(colours):]
    return out


def read_effects(names: list[str], about: list[str], matrix: bool = False) -> list[dict[str, Any]]:
    """The effects, from /json/effects and /json/fxdata. What each can do is in the words after its name: sliders;colours;palette;flags;
    first settings (kno.wled.ge/interfaces/json-api). Those for a panel are left out on a strip."""
    out = []
    sliders = ("speed", "intensity", "c1", "c2", "c3", "o1", "o2", "o3")
    usual = {"speed": "Speed", "intensity": "Intensity"}
    for number, name in enumerate(names):
        if name in ("RSVD", "-", ""):
            continue
        said = about[number] if number < len(about) else ""
        parts = said.split(";") + [""] * 5
        flags = parts[3] or "1"
        if not matrix and "2" in flags and not set("01") & set(flags):
            continue
        if said:
            labels = {key: usual.get(key, key) if label.strip() == "!" else label.strip() for key, label in zip(sliders, parts[0].split(",")) if label.strip()}
            colours = [c.strip() for c in parts[1].split(",")] if parts[1] else []
            palette = bool(parts[2])
        else:
            labels, colours, palette = ({}, ["!"], True) if name == "Solid" else (dict(usual), ["!", "!", "!"], True)
        first = {}
        for pair in parts[4].split(","):
            key, _, value = pair.partition("=")
            if value.isdigit():
                first[key] = int(value)
        usual_colours = ("Colour", "Background", "Third colour")
        out.append({"id": number, "name": name, "labels": labels, "palette": palette, "sound": bool(set("vf") & set(flags)), "first": first,
                    "colours": [usual_colours[i] if c == "!" else c for i, c in enumerate(colours[:3])]})
    return out


def first_settings(effect: dict[str, Any]) -> dict[str, Any]:
    """How WLED sets an effect that is chosen anew."""
    first = effect["first"]
    out: dict[str, Any] = {key: round(first.get(raw, most / 2) * 100 / most) for key, (raw, most) in PERCENT.items()}
    return {**out, **{o: bool(first.get(o)) for o in ("o1", "o2", "o3")}, "palette": first.get("pal", 0)}


def rgb_of(state: dict[str, Any]) -> tuple[int, int, int]:
    hue, saturation = (state["hue"], state["saturation"]) if state["mode"] == "colour" else white_as_colour(state["kelvin"])
    r, g, b = colorsys.hsv_to_rgb((hue % 360) / 360, saturation / 100, 1)
    return round(r * 255), round(g * 255), round(b * 255)


def _hs(rgb: Any) -> tuple[float, float]:
    hue, saturation, _ = colorsys.rgb_to_hsv(*(c / 255 for c in rgb[:3]))
    return hue * 360, saturation * 100


def _same_colour(a: Any, b: Any) -> bool:
    """Whatever how light or dark: that is the brightness here."""
    (h1, s1), (h2, s2) = _hs(a), _hs(b)
    apart = abs(h1 - h2)
    return abs(s1 - s2) <= NEAR["saturation"] and (min(apart, 360 - apart) <= NEAR["hue"] or max(s1, s2) <= NEAR["saturation"])


class Controller:
    """One WLED controller. ``heard``: called when it said how it is, or was lost."""

    def __init__(self, url: str, mac: str, heard: Callable[["Controller"], None]) -> None:
        self.url, self.mac, self._heard = url, mac, heard
        self.ready, self.problem = False, ""
        self.info: dict[str, Any] = {}
        self.state: dict[str, Any] = {}
        self.effects: list[dict[str, Any]] = []
        self.palettes: list[str] = []
        self._names: list[str] = []
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._task: asyncio.Task | None = None
        self._said = asyncio.Event()
        self._last: dict[str, Any] | None = None      # the newest setting that went out
        self._waiting = 0
        self._answered = asyncio.Event()
        self._sent_at = self._set_at = 0.0
        self._shown: dict[int, tuple[list[str], float]] = {}      # segment -> (the colours its LEDs were last told, when all of them were)

    # ----- the connection -----------------------------------------------------------
    def watch(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"wled-{self.mac}")

    async def close(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.ready = False

    async def _run(self) -> None:
        wait = AGAIN[0]
        while True:
            try:
                async with session() as http:
                    await self._learn(http)
                    async with asyncio.timeout(CONNECT):
                        self._ws = await http.ws_connect(URL(self.url) / "ws", heartbeat=20, max_msg_size=1 << 20)
                    peer = self._ws.get_extra_info("peername")
                    if not peer or not at_home(peer[0]):
                        raise StripError(NOT_HOME)
                    self._waiting = 0
                    self._shown.clear()
                    async for message in self._ws:
                        if message.type is not aiohttp.WSMsgType.TEXT:
                            break
                        if self._take(json.loads(message.data)):
                            wait = AGAIN[0]
                    self.problem = AWAY
            except StripError as exc:
                self.problem = str(exc)
            except (aiohttp.ClientError, OSError, ValueError, TypeError, KeyError, AttributeError, asyncio.TimeoutError, HomeError) as exc:
                log.info("the LED controller at %s: %r", self.url, exc)
                self.problem = AWAY
            finally:
                self._ws, self.ready = None, False
            self._heard(self)
            await asyncio.sleep(wait)
            wait = min(wait * 2, AGAIN[1])

    async def _learn(self, http: aiohttp.ClientSession) -> None:
        """What it is and can do."""
        info = await get(http, self.url, "info")
        if str(info.get("mac", "")).lower() != self.mac:
            raise StripError("Another controller answers at that address. Remove this strip and add it again")
        names, about, self.palettes = [await get(http, self.url, what) for what in ("effects", "fxdata", "palettes")]
        self.info, self._names, self.effects = info, names, read_effects(names, about, bool((info.get("leds") or {}).get("matrix")))

    def _take(self, said: dict[str, Any]) -> bool:
        self._waiting = 0 if "state" in said else max(0, min(self._waiting, IN_FLIGHT) - 1)
        self._answered.set()
        if said.get("error"):
            self._shown.clear()      # a picture may have been left out
        if said.get("error") == 3 and self._last and time.monotonic() - self._set_at < 1:      # busy just then, so it left that message out
            message, self._last = self._last, None
            asyncio.get_running_loop().call_later(0.15, lambda: asyncio.ensure_future(self._again(message)))
            return False
        if "state" not in said:
            return False
        self.state = said["state"]
        for seg in self.state.get("seg") or []:
            if not seg.get("frz"):
                self._shown.pop(seg.get("id"), None)      # it shows its own effect: the next picture starts from nothing
        self.info = {**self.info, **(said.get("info") or {})}
        self.ready, self.problem = True, ""
        self._said.set()
        self._heard(self)
        return True

    async def _again(self, message: dict[str, Any]) -> None:
        try:
            await self._send(message)
        except StripError:
            pass

    async def _send(self, message: dict[str, Any]) -> None:
        data = json.dumps(message, separators=(",", ":"))
        if len(data) > MOST_BYTES:
            raise StripError("That is too much for the LED controller at once")
        if not self._ws or self._ws.closed:
            raise StripError(self.problem or AWAY)
        try:
            await asyncio.wait_for(self._ws.send_str(data), ANSWER)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
            raise StripError(AWAY) from exc
        self._waiting += 1
        self._sent_at = time.monotonic()

    async def ask(self) -> None:
        """How it is now."""
        self._said.clear()
        await self._send({"v": True})
        try:
            await asyncio.wait_for(self._said.wait(), ANSWER)
        except asyncio.TimeoutError as exc:
            raise StripError(AWAY) from exc

    # ----- one strip ----------------------------------------------------------------
    def segment(self, number: int) -> dict[str, Any]:
        for seg in self.state.get("seg") or []:
            if seg.get("id") == number:
                return seg
        raise StripError("The LED controller doesn't have this strip any more. If it was set up anew, remove it here and add it again")

    def effect(self, name: str) -> dict[str, Any]:
        for effect in self.effects:
            if effect["name"].casefold() == name.strip().casefold():
                return effect
        raise StripError(f"This strip has no effect called {name[:40]}")

    def palette(self, name: str) -> int:
        for number, there in enumerate(self.palettes):
            if there.casefold().lstrip("* ") == name.strip().casefold().lstrip("* "):
                return number
        raise StripError(f"This strip has no palette called {name[:40]}")

    def known(self, change: dict[str, Any], now: dict[str, Any] | None) -> dict[str, Any]:
        """A change with the names as they are here. An effect chosen anew starts with its own settings, where none are given."""
        out = dict(change)
        if isinstance(change.get("palette"), str):
            out["palette"] = self.palettes[self.palette(change["palette"])]
        if isinstance(change.get("name"), str):
            effect = self.effect(change["name"])
            out["name"] = effect["name"]
            if not now or now["name"] != effect["name"]:
                first = first_settings(effect)
                first["palette"] = self.palettes[first["palette"]] if first["palette"] < len(self.palettes) else "Default"
                out = {**first, **out}
        return out

    def says(self, number: int, state: dict[str, Any]) -> dict[str, Any]:
        """What is different in how the strip is, from ``state``."""
        seg = self.segment(number)
        if not self.state.get("on") or not seg.get("on"):
            out: dict[str, Any] = {} if not state["on"] or not state["brightness"] else {"on": False}
        else:
            out = {} if state["on"] else {"on": True}
            bright = max(1, round(seg["bri"] / 2.55))
            if bright != state["brightness"]:
                out["brightness"] = bright
        colour = seg["col"][0]
        if any(colour[:3]) and not _same_colour(colour, rgb_of(state)):
            hue, saturation = _hs(colour)
            out.update(mode="colour", hue=round(hue), saturation=round(saturation))
        effect = self._effect(seg, state.get("effect"))
        if effect != state.get("effect"):
            out["effect"] = effect
        return out

    def _effect(self, seg: dict[str, Any], now: dict[str, Any] | None) -> dict[str, Any]:
        number, palette = seg.get("fx", 0), seg.get("pal", 0)
        out: dict[str, Any] = {"name": self._names[number] if number < len(self._names) else (now or EFFECT)["name"],
                               "palette": self.palettes[palette] if palette < len(self.palettes) else "Default",
                               "colours": ["#%02x%02x%02x" % tuple(c[:3]) for c in seg["col"][1:3]],
                               "sound": bool((self.state.get(SOUND) or {}).get("on"))}
        out |= {key: round(seg.get(raw, most / 2) * 100 / most) for key, (raw, most) in PERCENT.items()}
        out |= {key: bool(seg.get(raw)) for key, raw in SWITCHES.items()}
        out |= {key: min(high, max(low, int(seg.get(raw, low)))) for key, (raw, low, high) in COUNTS.items()}
        return {**EFFECT, **out}

    async def set(self, number: int, state: dict[str, Any], animated: bool = False) -> None:
        """Only what is different goes out. ``animated``: its LEDs get their colours one by one now, so only on and brightness."""
        seg, on = self.segment(number), state["on"] and state["brightness"] > 0
        whole: dict[str, Any] = {}
        want: dict[str, Any] = {}
        others = []
        if not on:
            if self.state.get("on") and seg["on"]:
                want["on"] = False
        else:
            if not self.state.get("on"):      # it was off as a whole: the other strips on it stay off
                whole["on"] = True
                others = [{"id": s["id"], "on": False} for s in self.state["seg"] if s["id"] != number and s.get("on")]
                want["on"] = True
            elif not seg["on"]:
                want["on"] = True
            if max(1, round(seg["bri"] / 2.55)) != state["brightness"]:
                want["bri"] = max(1, round(state["brightness"] * 2.55))
        effect = state.get("effect")
        if on and not animated:
            colours = [list(c) for c in seg["col"]]
            rgb = rgb_of(state)
            if not _same_colour(colours[0], rgb) or not any(colours[0][:3]):
                want["col"] = [[*rgb, 0][:len(colours[0])]]
            if effect:
                now = self._effect(seg, effect)
                if effect["name"] != now["name"]:
                    want["fx"] = self.effect(effect["name"])["id"]
                if effect["palette"] != now["palette"]:
                    want["pal"] = self.palette(effect["palette"])
                if effect["colours"] != now["colours"]:
                    want["col"] = want.get("col", colours[:1]) + [[*bytes.fromhex(c[1:]), 0][:len(colours[0])] for c in effect["colours"]]
                want |= {raw: round(effect[key] * most / 100) for key, (raw, most) in PERCENT.items() if effect[key] != now[key]}
                want |= {raw: effect[key] for key, raw in SWITCHES.items() if effect[key] != now[key]}
                want |= {raw: effect[key] for key, (raw, *_) in COUNTS.items() if effect[key] != now[key]}
                if effect["sound"] != now["sound"] and SOUND in self.state:
                    whole[SOUND] = {"enabled": effect["sound"]}
            elif seg.get("frz"):
                want["frz"] = False
        if not want and not whole:
            return
        message = {**whole, "tt": GLIDE, "seg": [{"id": number, **want}, *others]}
        self._last, self._set_at = message, time.monotonic()
        await self._send(message)
        # As it is now, until it says so itself
        seg.update({k: v for k, v in want.items() if k != "col"})
        if "col" in want:
            seg["col"] = want["col"] + seg["col"][len(want["col"]):]
        if whole.get("on"):
            self.state["on"] = True
            for s in others:
                self.segment(s["id"])["on"] = False
        if SOUND in whole:
            self.state[SOUND] = {"on": whole[SOUND]["enabled"]}

    async def release(self, number: int, freeze: bool) -> None:
        """Its own effect goes on, after its LEDs had colours of their own."""
        self.segment(number)["frz"] = freeze
        self._last, self._set_at = {"seg": [{"id": number, "frz": freeze}]}, time.monotonic()
        self._shown.pop(number, None)
        await self._send(self._last)

    def leds(self, number: int) -> int:
        seg = self.segment(number)
        return max(1, seg["stop"] - seg["start"])

    @property
    def taken_over(self) -> bool:
        """Another program on the network sends it live colours, which it shows in place of everything else."""
        return self.info.get("live") is True and not self.state.get("lor")

    async def _room(self) -> bool:
        """Waits until it has answered most of what it was sent, so that it never gets more than it can keep up with. False: leave this one out."""
        until = time.monotonic() + PATIENCE
        while self._waiting >= IN_FLIGHT and time.monotonic() < until:
            self._answered.clear()
            try:
                await asyncio.wait_for(self._answered.wait(), max(0.001, until - time.monotonic()))
            except asyncio.TimeoutError:
                break
        return self._waiting < MOST_WAITING or time.monotonic() - self._sent_at > SILENT

    async def paint(self, picture: dict[int, list[str]], bright: dict[int, int] | None = None, now: bool = False) -> bool:
        """A colour (rrggbb) for each LED of each of these strips, in as few messages as they fit in. ``bright``: their brightness (0 to 255) too.
        ``now``: without waiting for answers. False if it can't keep up, so that this picture was left out."""
        try:
            return await self._paint(picture, bright, now)
        except BaseException:      # stopped half way: nobody knows what it shows
            self._shown.clear()
            raise

    async def _paint(self, picture: dict[int, list[str]], bright: dict[int, int] | None, at_once: bool) -> bool:
        now = time.monotonic()
        parts: list[dict[str, Any]] = []
        for number, colours in picture.items():
            was, whole = self._shown.get(number, ([], 0.0))
            fresh = len(was) != len(colours) or now - whole > WHOLE
            rows = in_rows(colours, None if fresh else was)
            for i, row in enumerate(rows or ([[0, colours[0]]] if bright and number in bright else [])):
                parts.append({"id": number, **({"bri": bright[number]} if bright and number in bright and not i else {}), "i": row})
            self._shown[number] = (colours, now if fresh else whole)
        message: list[dict[str, Any]] = []
        length = 0
        for part in [*parts, None]:
            size = len(json.dumps(part, separators=(",", ":"))) + 1 if part else MOST_BYTES
            if message and length + size > MOST_BYTES - 40:
                if not at_once and not await self._room():
                    self._shown.clear()
                    return False
                await self._send({"udpn": {"nn": True}, "seg": message})
                message, length = [], 0
            if part:
                message.append(part)
                length += size
        return True

    async def calm(self, bright: dict[int, int], freeze: dict[int, bool]) -> None:
        """After a flash: the brightness these strips had, and their own effect for those in ``freeze``."""
        for number in freeze:
            self._shown.pop(number, None)
        seg = [{"id": n, "bri": b, **({"frz": freeze[n]} if n in freeze else {})} for n, b in bright.items()]
        self._last, self._set_at = {"tt": 0, "seg": seg}, time.monotonic()
        await self._send(self._last)

    async def cut(self, number: int, first: int, last: int) -> None:
        """Where the strip begins and ends in the whole row, both counted from 1."""
        seg, count = self.segment(number), (self.info.get("leds") or {}).get("count", 0)
        if not all(isinstance(n, int) and not isinstance(n, bool) for n in (first, last)) or not 1 <= first <= last <= count:
            raise StripError(f"The strip can be from LED 1 to LED {count}")
        await self._send({"seg": [{"id": number, "start": first - 1, "stop": last, **({"n": seg["n"]} if seg.get("n") else {})}]})
        for _ in range(5):
            await self.ask()
            now = self.segment(number)
            if (now["start"], now["stop"]) == (first - 1, last):
                return          # else it was still on its way from before the change
        raise StripError("The LED controller didn't take that. Look at the strip, and try again")


def in_rows(colours: list[str], was: list[str] | None) -> list[list[Any]]:
    """What to tell a strip, each row short enough for one message: where to begin, then a colour for each LED, or from, to and one colour
    for several that are the same. ``was``: only those that are different from it."""
    rows: list[list[Any]] = []
    row: list[Any] = []
    length = at = 0      # of the row in letters, and where it has got to
    i = 0
    while i < len(colours):
        if was is not None and was[i] == colours[i]:
            i += 1
            continue
        end = i + 1
        while end < len(colours) and colours[end] == colours[i]:
            end += 1
        new: list[Any] = [i, end, colours[i]] if end - i > 2 else [*([] if row and at == i else [i]), *[colours[i]] * (end - i)]
        size = sum(len(str(x)) + (1 if isinstance(x, int) else 3) for x in new)
        if row and length + size > LEDS_IN_ONE * 9:
            rows.append(row)
            row, length = [], 0
            if not isinstance(new[0], int):
                new.insert(0, i)
        row += new
        length += size
        i = at = end
    return [*rows, row] if row else rows


def session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), connector=aiohttp.TCPConnector(resolver=HomeOnly(), use_dns_cache=False))


async def get(http: aiohttp.ClientSession, url: str, what: str) -> Any:
    try:
        if not at_home(URL(url).host or ""):
            raise StripError(NOT_HOME)
    except ValueError:
        pass      # a name: HomeOnly looks it up
    async with asyncio.timeout(CONNECT), http.get(URL(url) / "json" / what, allow_redirects=False) as answer:
        if answer.status != 200:
            raise StripError(NOT_ONE)
        return json.loads(await answer.text())


def clean_url(given: Any) -> str:
    said = given.strip() if isinstance(given, str) else ""
    try:
        url = URL(said if "://" in said else f"http://{said}")
        if not said or len(said) > 200 or re.search(r"\s", said) or url.scheme != "http" or not url.host or url.user or url.password:
            raise ValueError
        return str(URL.build(scheme="http", host=url.host, port=url.port))
    except ValueError as exc:
        raise StripError("Type in the controller's address, such as 192.168.1.60 or wled.local") from exc


async def look(given: Any) -> dict[str, Any]:
    """{url, mac, name, strips: [{seg, name, leds}]} of the controller there. Nothing is changed."""
    url = clean_url(given)
    try:
        async with session() as http:
            info, state = await get(http, url, "info"), await get(http, url, "state")
        if not isinstance(info, dict) or not info.get("mac") or not isinstance(state.get("seg"), list):
            raise StripError(NOT_ONE)
        name = str(info.get("name") or "LED strip")[:30]
        strips = [{"seg": s["id"], "name": str(s.get("n") or (name if len(state["seg"]) == 1 else f"{name} {i + 1}"))[:40], "leds": s["stop"] - s["start"]}
                  for i, s in enumerate(state["seg"])]
        return {"url": url, "mac": str(info["mac"]).lower(), "name": name, "strips": strips}
    except StripError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StripError(NOT_ONE) from exc
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError, HomeError) as exc:
        cause: BaseException | None = exc
        while cause and not isinstance(cause, HomeError):
            cause = cause.__cause__
        raise StripError(NOT_HOME if cause else AWAY) from exc
