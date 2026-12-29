"""Everything that moves: going somewhere at a speed, buttons that are held, and moves made of keyframes that take several sliders and
gimbals along together. A plug-in only knows how to go to a place in so many seconds, to stop, and where it is.

A camera can be on a slider or a gimbal. While it is live, nothing under it changes direction: another camera is made live first.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import re
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator

from .plugins import KEY, KitError
from .worker import HELD, number, words

if TYPE_CHECKING:
    from ..switcher import Switcher
    from .devices import Device, Kit

log = logging.getLogger(__name__)

SPEED = 30                  # % of the fastest it can go, until a person sets another
SPEEDS, PACES = (2, 100), (25, 400)
SECONDS, HOLD = (0.2, 600.0), (0.0, 600.0)
MOST_MOVES, MOST_FRAMES = 30, 30
EASE, EASED = (0.0, 5.0), 1.0      # seconds it takes to pick up speed or slow down at a position, and until a person says otherwise
HAND = 0.5                  # ... when a person sends it somewhere
LETTERS = re.compile(r"[A-Z]{1,2}")
MOST_RUNS = 99              # times a move is played. 0: again and again, until it is stopped
LEAD = 1.0                  # seconds before a turn that another camera is made live
SETTLE = 0.3                # ... when there was no telling in advance: the picture first, then the turn
NEAR = 0.015                # how close is there, of the whole way it can go
LATE = 3.0                  # seconds it may take longer than it should
STEP = 0.05
REST = 4.0                  # seconds that a move waits at most where it stands still, for one that wants to see where it really is
BY_HAND = 1.5               # seconds that one that is moved by hand, with its motors off, has to begin to look where it is
# One that plays the positions by itself (put and run in its plug-in), which the others then follow
OWN_MOST = 7                # positions
OWN_SECONDS = (1, 59)       # whole seconds from one to the next
# Measured on a Shark Slider Nano II, and put right on the way from what it says
OWN_BEAT = 0.9013           # how long one of its seconds is
OWN_STARTS = 0.45           # seconds from the order to play until it moves
OWN_SOFT = (1.4, 1.6)       # seconds it takes to pick up speed, and to slow down
OWN_AHEAD = 0.2             # seconds that the others are told ahead of it, as they take a moment to follow (not measured on real ones)
OWN_TURN = 1.04             # seconds it stands still at a turn
OWN_QUIET = 4.0             # seconds without a word from it until it counts as lost
OWN_WAIT = 90.0             # seconds to put the positions on it, at most, as it drives to each that isn't on it yet
OFF_BEAT = 0.08             # seconds that the others may be out of step with it before they are told again
FOUND = 8.0                 # ... and to find out
BACK = 60.0                 # seconds that a move waits for one that was lost, if it is one that plays more than once
STICK, AHEAD = 0.6, 1.5     # seconds a joystick counts as held after a screen last said so, and that each move from it goes on for
PICTURE = (320, 180)        # a position's small picture fits in this
PICTURE_ID = re.compile(r"[0-9a-f]{8}")
SPOTS = 4                   # places kept for each device, to come back to

# What happens when a person moves a camera that is live. In all of them another camera goes live before a move with keyframes turns it round
LIVE = ("ask", "cut", "never", "move")

Places = dict[str, dict[str, float]]       # {device id: {axis: where}}


class LiveThere(KitError):
    """The camera on it is live, and the person is asked first. ``cameras``: the others that can be live."""

    def __init__(self, camera: Any, cameras: list[Any]) -> None:
        super().__init__(f"{camera.name} is live")
        self.camera, self.cameras = camera, cameras


def between(value: Any, limits: tuple[float, float], what: str) -> float:
    if not number(value):
        raise KitError(f"{what} needs a number")
    return min(limits[1], max(limits[0], value))


def places(value: Any, devices: list[str]) -> Places:
    return {d: {k: float(v) for k, v in value[d].items() if KEY.fullmatch(k) and number(v)} for d in devices if isinstance(value.get(d), dict)}


def read_spots(value: Any) -> list[dict[str, float] | None]:
    """The places kept for a device, from the file. One that isn't right is empty."""
    given = (value if isinstance(value, list) else [])[:SPOTS]
    out = [places({"": s}, [""]).get("") or None for s in given]
    return out + [None] * (SPOTS - len(out))


def read_move(m: dict[str, Any]) -> dict[str, Any]:
    """A move from the file. KeyError, TypeError, AttributeError or KitError for one that isn't right."""
    devices = [str(d) for d in m["devices"]]
    back = m["back"] is True if "back" in m else m.get("repeat") == "back"      # until 0.28.0: "once", or "back" until it is stopped
    names: list[str] = []
    for f in m["frames"][:MOST_FRAMES]:
        own = f.get("name")
        names.append(own if isinstance(own, str) and LETTERS.fullmatch(own) and own not in names else free_letter(names + [x.get("name") for x in m["frames"]]))
    return {"id": str(m["id"]), "name": named(m["name"]), "devices": devices, "back": back, "runs": times(m.get("runs", 0 if back else 1)),
            "pace": between(m["pace"], PACES, "The pace"),
            "frames": [{"name": name, "at": places(f["at"], devices), "ease": between(f.get("ease", EASED), EASE, "The easing"), "seconds": between(f["seconds"], SECONDS, "The time"),
                        "hold": between(f["hold"], HOLD, "The pause"),
                        **({"pic": f["pic"]} if PICTURE_ID.fullmatch(str(f.get("pic"))) else {})} for name, f in zip(names, m["frames"])]}


def free_letter(taken: Iterable[Any]) -> str:
    """What a position is called: the first letter that no other one in the move has. It keeps it when the order changes."""
    taken = set(taken)
    return next(x for x in (a + b for a in ("", *"ABCDEFGHIJ") for b in "ABCDEFGHIJKLMNOPQRSTUVWXYZ") if x not in taken)


def eased(seconds: float, first: float, last: float) -> float:
    """The least time for a way that takes so long at full speed, with so many seconds to pick up speed and to slow down.
    On a short way there is less of both."""
    half = (first + last) / 2
    return seconds + half if seconds >= half else 2 * seconds


def small(jpeg: bytes, rotation: int) -> bytes:
    """A camera's picture as the screens show it, turned clockwise and small."""
    from PIL import Image

    im = Image.open(io.BytesIO(jpeg))
    im.draft("RGB", (PICTURE[0] * 2, PICTURE[0] * 2))      # decoded small already, which is most of the work
    im = im.convert("RGB")
    if rotation:
        im = im.rotate(-rotation, expand=True)
    im.thumbnail(PICTURE)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()


def named(value: Any) -> str:
    out = words(value, 41)
    if not 1 <= len(out) <= 40:
        raise KitError("The name needs 1 to 40 letters")
    return out


def times(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MOST_RUNS:
        raise KitError(f"It can play 1 to {MOST_RUNS} times, or 0 to go on until it is stopped")
    return value


class Moves:
    def __init__(self, kit: "Kit") -> None:
        self.kit = kit
        self.switcher: Switcher | None = None
        self.look: Callable[[str], tuple[bytes, int] | None] = lambda _camera: None      # a camera's picture now, and how far it is turned
        self.live = LIVE[0]
        self._agreed: tuple[str, Any] | None = None      # the camera that may be moved while it is live, and the cut it became live with
        self.moves: list[dict[str, Any]] = []
        self.playing: dict[str, asyncio.Task] = {}
        self.next: dict[str, int] = {}            # which keyframe each one that plays is on its way to
        self.legs: dict[str, dict[str, Any]] = {}      # {from, run, seconds, hold, began}: the way to that keyframe, for a playhead
        self.problems: dict[str, str] = {}
        self.waiting: set[str] = set()            # moves that stand still until one that was lost is there again
        self.beat: dict[tuple[str, int], float] = {}      # {(device, seconds set): how long that really takes} for one that plays by itself
        self.turned: dict[str, float] = {}        # when each camera last turned round
        self._held: dict[str, tuple[str, int, asyncio.TimerHandle]] = {}      # device: axis, way, when it lets go by itself

    # ----- what screens see -----------------------------------------------------------
    def to_list(self) -> list[dict[str, Any]]:
        out = []
        for m in self.moves:
            frames = [{**f, "least": round(self._quickest(m["frames"][i - 1], f), 1) if i else 0} for i, f in enumerate(m["frames"])]
            leg = self.legs.get(m["id"]) if m["id"] in self.playing else None
            out.append({**m, "frames": frames, "playing": self.next.get(m["id"]) if m["id"] in self.playing else None,
                        "leg": {**{k: v for k, v in leg.items() if k != "began"}, "gone": round(time.monotonic() - leg["began"], 2)} if leg else None,
                        "problem": self.problems.get(m["id"], "")})
        return out

    # ----- one device ---------------------------------------------------------------
    def _movers(self, ids: Iterable[str]) -> dict[str, "Device"]:
        out = {}
        for d in ids:
            device = self.kit.get(d)
            if not device.worker or not device.ready:
                raise KitError(f"{device.entry['name']}: {device.problem or 'not connected yet'}")
            if "move" not in device.worker.can:
                raise KitError(f"{device.entry['name']} doesn't move")
            out[d] = device
        return out

    def _can(self, ids: Iterable[str]) -> dict[str, "Device"]:
        """The same, for setting off: none of them has its motors off."""
        out = self._movers(ids)
        for device in out.values():
            if device.worker and device.worker.off:
                raise KitError(f"{device.entry['name']}: {device.worker.off}")
        return out

    async def _by_hand(self, ids: Iterable[str]) -> None:
        """One whose motors are off is moved by hand, and says a moment later where it is."""
        if any(d.worker and d.worker.off for d in self._movers(ids).values()):
            for looks, longest in ((True, BY_HAND), (False, FOUND)):      # until it has begun to look, and until it knows
                end = time.monotonic() + longest
                while time.monotonic() < end and any(d.worker and d.worker.off and d.worker.rest for d in self._movers(ids).values()) != looks:
                    await asyncio.sleep(STEP)

    @staticmethod
    def _within(device: "Device", to: dict[str, Any]) -> dict[str, float]:
        assert device.worker
        out = {a["key"]: float(min(a["max"], max(a["min"], to[a["key"]]))) for a in device.worker.axes if number(to.get(a["key"]))}
        if not out:
            raise KitError(f"{device.entry['name']} can't go there")
        if any(k not in device.worker.at for k in out):
            raise KitError(f"{device.entry['name']} doesn't say where it is")
        return out

    def _seconds(self, device: "Device", to: dict[str, float]) -> float:
        """How long it takes at the speed a person set."""
        assert device.worker
        return max(abs(to[a["key"]] - device.worker.at[a["key"]]) / (a["fastest"] * device.speed / 100)
                   for a in device.worker.axes if a["key"] in to)

    async def go(self, device_id: str, to: Any) -> None:
        device = self._movers([device_id])[device_id]
        to = self._within(device, to if isinstance(to, dict) else {})
        if not await self._may([device_id]):
            return
        await self._leave(device_id)
        self._let_go(device_id)
        await self._send({device_id: to}, eased(self._seconds(device, to), HAND, HAND), ease={"in": HAND, "out": HAND})

    async def jog(self, device_id: str, axis: Any, way: Any, on: Any) -> None:
        """A button that is held. A screen says so again twice a second: when it doesn't, the device stops by itself."""
        if on is not True:
            if device_id in self._held:
                self._let_go(device_id)
                await self.stop([device_id])
            return
        device = self._movers([device_id])[device_id]
        a = next((a for a in device.worker.axes if a["key"] == axis), None) if device.worker else None
        if a is None or way not in (-1, 1):
            raise KitError("It can't go that way")
        if device_id not in self._held and not await self._may([device_id]):
            return
        await self._leave(device_id)
        was = self._held.get(device_id)
        self._let_go(device_id)
        self._held[device_id] = (axis, way, asyncio.get_running_loop().call_later(HELD, self._forgotten, device_id))
        if was and was[:2] == (axis, way):
            return
        to = self._within(device, {axis: a["max"] if way > 0 else a["min"]})
        await self._send({device_id: to}, self._seconds(device, to))

    async def drive(self, device_id: str, ways: Any) -> None:
        """A joystick: how far it is pushed on each axis, -1 to 1 of the speed that is set. A screen says so again several times a second:
        when it doesn't, the device stops by itself. Each time is a new short move, so a plug-in needs nothing more for it."""
        device = self._movers([device_id])[device_id]
        assert device.worker
        ways = ways if isinstance(ways, dict) else {}
        axes = [a for a in device.worker.axes if number(ways.get(a["key"]))]
        if not axes:
            raise KitError("It can't go that way")
        pushed = {a["key"]: min(1.0, max(-1.0, ways[a["key"]])) for a in axes}
        if not any(pushed.values()):
            if device_id in self._held:
                self._let_go(device_id)
                await self.stop([device_id])
            return
        if device_id not in self._held and not await self._may([device_id]):
            return
        await self._leave(device_id)
        self._let_go(device_id)
        self._held[device_id] = ("", 0, asyncio.get_running_loop().call_later(STICK, self._forgotten, device_id))
        at = device.worker.at
        to = self._within(device, {a["key"]: at.get(a["key"], 0) + pushed[a["key"]] * a["fastest"] * device.speed / 100 * AHEAD
                                   for a in axes if pushed[a["key"]]})
        # Gently pushed it goes a short way each time, which is still a way
        await self._send({device_id: to}, AHEAD, {device_id: {k: 1 if way > 0 else -1 for k, way in pushed.items() if way}})

    async def spot(self, device_id: str, index: Any, keep: Any) -> None:
        """A place of one device. keep: where it is now. Otherwise it goes there, at the speed that is set."""
        device = self._movers([device_id])[device_id]
        assert device.worker
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < SPOTS:
            raise KitError("There is no such place")
        spots = device.entry.setdefault("spots", [None] * SPOTS)
        if keep is True:
            await self._by_hand([device_id])
            spots[index] = {k: round(v, 2) for k, v in device.worker.at.items()}
            await self._saved()
        elif spots[index] is None:
            raise KitError("Nothing is kept there yet")
        else:
            await self.go(device_id, spots[index])

    def _let_go(self, device_id: str) -> None:
        if held := self._held.pop(device_id, None):
            held[2].cancel()

    def _forgotten(self, device_id: str) -> None:
        async def stop() -> None:
            try:
                await self.stop([device_id])
            except KitError as exc:
                log.warning("kit: stopping what nobody holds any more: %s", exc)
        if self._held.pop(device_id, None):
            log.info("kit: a button was let go of, as no screen says it is held")
            self.kit.keep_task(stop())

    async def stop(self, ids: Iterable[str]) -> None:
        """At once, and nothing that was about to move goes on."""
        devices = [self.kit.get(d) for d in ids]
        for d in devices:
            d.order += 1
            self._let_go(d.entry["id"])
        failed = [r for r in await asyncio.gather(*(d.do("stop") for d in devices if d.ready), return_exceptions=True) if isinstance(r, BaseException)]
        if failed:
            raise failed[0]

    # ----- setting off ----------------------------------------------------------------
    @staticmethod
    def _headings(device: "Device", frm: dict[str, float], to: dict[str, float]) -> dict[str, int]:
        """Which way each axis goes. One that hardly moves goes no way."""
        assert device.worker
        out = {}
        for a in device.worker.axes:
            k = a["key"]
            if k in to and k in frm and abs(to[k] - frm[k]) > NEAR * (a["max"] - a["min"]):
                out[k] = 1 if to[k] > frm[k] else -1
        return out

    def _turning(self, frm: Places, to: Places, headings: dict[str, dict[str, int]], ways: dict[str, dict[str, int]] | None = None) -> set[str]:
        """The cameras on whatever turns round. ways: which way each goes, if that is known."""
        out = set()
        for d, there in to.items():
            device = self.kit.get(d)
            if device.worker and device.camera and any(
                    headings.get(d, {}).get(k, way) != way for k, way in (ways[d] if ways else self._headings(device, frm.get(d, {}), there)).items()):
                out.add(device.camera)
        return out

    async def _send(self, to: Places, seconds: float, ways: dict[str, dict[str, int]] | None = None, played: bool = False,
                    ease: dict[str, Any] | None = None) -> None:
        """ease: {in, out: seconds to pick up speed and to slow down, from, to: Places with how fast each goes at the start and at the end}"""
        devices = self._can(to)
        now = {d: dict(device.worker.at) for d, device in devices.items() if device.worker}
        orders = {d: device.order for d, device in devices.items()}
        turning = self._turning(now, to, {d: device.heading for d, device in devices.items()}, ways)
        turned = turning
        if not played and self._agreed_to(turning):      # a person moves it by hand, and wants that seen
            turning = set()
        if self._cut_away(turning, now=True):
            await asyncio.sleep(SETTLE)
            if any(device.order != orders[d] for d, device in devices.items()):
                return      # stopped, or sent somewhere else, in the meantime
        for d, device in devices.items():
            device.order += 1
            device.heading.update(ways[d] if ways else self._headings(device, now[d], to[d]))
        self.turned.update(dict.fromkeys(turned, time.monotonic()))
        if self.switcher:
            self.switcher.turned(turned)

        async def set_off(d: str) -> None:
            own = {"ease": {"in": ease["in"], "out": ease["out"], "from": ease.get("from", {}).get(d, {}), "to": ease.get("to", {}).get(d, {})}} if ease else {}
            try:
                await devices[d].do("move", to=to[d], seconds=round(max(0.05, seconds), 3), **own)
            except KitError as exc:
                raise KitError(f"{devices[d].entry['name']}: {exc}") from None
        for r in await asyncio.gather(*(set_off(d) for d in devices), return_exceptions=True):
            if isinstance(r, BaseException):
                raise r

    # ----- the live picture -----------------------------------------------------------
    def set_live(self, how: Any) -> None:
        if how not in LIVE:
            raise KitError("There is no such choice")
        self.live, self._agreed = how, None

    def _last_cut(self) -> Any:
        return self.switcher.recent[-1] if self.switcher and self.switcher.recent else None

    def _agreed_to(self, cameras: set[str]) -> bool:
        """Whether a person said that this one may move while it is live. It counts until the next cut."""
        return self._agreed is not None and cameras == {self._agreed[0]} and self._agreed[1] is self._last_cut()

    def answer(self, camera: Any, to: Any) -> None:
        """What a person says when asked (LiveThere). to: the camera that goes live instead, or None to move this one live."""
        s = self.switcher
        if not s or not s.on:
            return
        if to is None:
            self._agreed = (str(camera), self._last_cut())
            return
        if not any(c.id == to for c in s.cameras):
            raise KitError("That camera isn't here any more")
        if s.pending:
            s.cut(source="kit")       # asking again while it counts down stops it
        s.cut(to, countdown=False, source="kit")

    async def _may(self, ids: Iterable[str]) -> bool:
        """Before a person moves these: what they chose for a camera that is live, or about to be. False if they were stopped, or told
        something else, while the picture changed."""
        s = self.switcher
        if not s or not s.on or self.live == "move":
            return True
        devices = [self.kit.get(d) for d in ids]
        live, coming = s.live(), s.pending["camera_id"] if s.pending else None
        on = {d.camera for d in devices if d.camera} & {live.id if live else "", coming}
        if not on or self._agreed_to(on):
            return True
        camera = next(c for c in s.cameras if c.id in on)
        others = [c for c in s.cameras if c.id not in {d.camera for d in devices} and c.state.connected]
        if self.live == "never":
            raise KitError(f"{camera.name} is live, so it isn't moved. You can change that under Kit, Set up")
        if self.live == "ask":
            raise LiveThere(camera, others)
        if not others and live and live.id in on:
            raise KitError(f"{camera.name} is live, and there is no other camera to go to first")
        orders = [d.order for d in devices]
        if self._cut_away({d.camera for d in devices if d.camera}, now=True):
            await asyncio.sleep(SETTLE)
        return orders == [d.order for d in devices]

    def _lead(self) -> float:
        s = self.switcher
        return s.countdown_seconds + 0.5 if s and s.countdown else LEAD

    def _cut_away(self, turning: set[str], now: bool = False) -> bool:
        """Makes another camera live if one that is about to turn round is. ``now``: at once, without the countdown.
        True if the picture changed just now."""
        s = self.switcher
        if not turning or not s or not s.on:
            return False
        live, coming = s.live(), s.pending["camera_id"] if s.pending else None
        if coming in turning:
            s.cut(source="kit")       # asking again while it counts down stops it
            coming = None
        if live is None or live.id not in turning or (coming and not now):
            return False
        before = [c["camera_id"] for c in reversed(s.recent)]
        others = [c for c in s.cameras if c.id not in turning and c.state.connected]
        if not others:
            log.info("kit: %s turns round while it is live, as there is no other camera", live.id)
            return False
        other = next((c for c in others if c.id == coming), None) or min(others, key=lambda c: before.index(c.id) if c.id in before else len(before))
        if coming:
            s.cut(source="kit")
        s.cut(other.id, countdown=False if now else None, source="kit")
        return s.live() is other

    # ----- moves ----------------------------------------------------------------------
    def get(self, move_id: str) -> dict[str, Any]:
        for m in self.moves:
            if m["id"] == move_id:
                return m
        raise KitError("That move isn't here any more")

    def _quickest(self, a: dict[str, Any], b: dict[str, Any]) -> float:
        """The same from one position in a move to another, with the easing at both."""
        return eased(self._least(a["at"], b["at"]), a["ease"], b["ease"])

    def _least(self, a: Places, b: Places) -> float:
        """The least time from one keyframe to the next, in seconds."""
        out = 0.0
        for d, to in b.items():
            device = next((x for x in self.kit.devices if x.entry["id"] == d), None)
            for axis in device.worker.axes if device and device.worker else []:
                k = axis["key"]
                if k in to and k in a.get(d, {}):
                    out = max(out, abs(to[k] - a[d][k]) / axis["fastest"])
        return out

    async def add(self, name: Any, devices: Any) -> dict[str, Any]:
        if not isinstance(devices, list) or not devices or not all(isinstance(d, str) for d in devices):
            raise KitError("Choose what moves in it")
        if len(self.moves) >= MOST_MOVES:
            raise KitError(f"Up to {MOST_MOVES} moves")
        self._movers(devices)
        m = {"id": uuid.uuid4().hex[:8], "name": named(name), "devices": list(dict.fromkeys(devices)), "back": False, "runs": 1, "pace": 100, "frames": []}
        self.moves.append(m)
        await self._saved()
        return m

    async def change(self, move_id: str, data: dict[str, Any]) -> None:
        """{name?, back?: there and back, runs?: how often, 0 until it is stopped, pace?, seconds?: [for every position],
        order?: [the numbers the positions have now, in the new order], ease?: for every position}. While it plays,
        a new pace counts from the next keyframe, and so do the runs."""
        m = self.get(move_id)
        new = {}
        if "name" in data:
            new["name"] = named(data["name"])
        if "back" in data:
            if not isinstance(data["back"], bool):
                raise KitError("There and back is on or off")
            new["back"] = data["back"]
        if "runs" in data:
            new["runs"] = times(data["runs"])
        if "seconds" in data:
            if move_id in self.playing:
                raise KitError("Stop the move first")
            if not isinstance(data["seconds"], list) or len(data["seconds"]) != len(m["frames"]):
                raise KitError("Its positions have changed in the meantime")
            new["frames"] = [{**f, "seconds": between(s, SECONDS, "The time")} for f, s in zip(m["frames"], data["seconds"])]
        if "order" in data:
            if move_id in self.playing:
                raise KitError("Stop the move first")
            frames, order = new.get("frames", m["frames"]), data["order"]
            if not isinstance(order, list) or [i for i in order if isinstance(i, bool)] or sorted(order, key=str) != sorted(range(len(frames)), key=str):
                raise KitError("Its positions have changed in the meantime")
            # The times stay where they are, between the first and the second and so on. The whole move the other way round takes them along
            times_now = [f["seconds"] for f in frames]
            if len(order) > 1 and order == list(range(len(order)))[::-1]:
                times_now = [times_now[0], *times_now[:0:-1]]
            new["frames"] = [{**frames[i], "seconds": s} for i, s in zip(order, times_now)]
        if "ease" in data:
            ease = between(data["ease"], EASE, "The easing")
            new["frames"] = [{**f, "ease": ease} for f in new.get("frames", m["frames"])]
        if "pace" in data:
            new["pace"] = round(between(data["pace"], PACES, "The pace"))
        m.update(new)
        await self._saved()

    async def remove(self, move_id: str) -> None:
        m = self.get(move_id)
        await self.end(move_id)
        self.moves.remove(m)
        self.problems.pop(move_id, None)
        await self._saved()
        await self._tear(m["frames"])

    # ----- the small picture of each position -------------------------------------------
    def picture(self, move_id: str, pic: str) -> Path | None:
        """The file, if that move has it."""
        return self.kit.pictures / f"{pic}.jpg" if any(f.get("pic") == pic for f in self.get(move_id)["frames"]) else None

    async def _photograph(self, m: dict[str, Any]) -> dict[str, str]:
        """{pic: its id} of what the camera on them sees now. Nothing without a picture: a position works without one."""
        cameras = dict.fromkeys(self.kit.get(d).camera for d in m["devices"])
        seen = next((s for c in cameras if c and (s := self.look(c))), None)
        if not seen:
            return {}
        pic = uuid.uuid4().hex[:8]

        def write() -> None:
            self.kit.pictures.mkdir(parents=True, exist_ok=True)
            (self.kit.pictures / f"{pic}.jpg").write_bytes(small(*seen))
        try:
            await asyncio.to_thread(write)
        except Exception as exc:  # noqa: BLE001 - a picture that can't be read, or a full disk
            log.warning("no picture for a position: %r", exc)
            return {}
        return {"pic": pic}

    async def _tear(self, frames: Iterable[dict[str, Any]]) -> None:
        """Their pictures aren't needed any more."""
        gone = [self.kit.pictures / f"{f['pic']}.jpg" for f in frames if f.get("pic")]

        def clear() -> None:
            for path in gone:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    log.warning("couldn't remove %s: %s", path, exc)
        if gone:
            await asyncio.to_thread(clear)

    async def forget(self, device_id: str) -> None:
        """A device was removed: it leaves its moves, and one with nothing left goes."""
        for m in list(self.moves):
            if device_id in m["devices"]:
                await self.end(m["id"])
                m["devices"].remove(device_id)
                for f in m["frames"]:
                    f["at"].pop(device_id, None)
                if not m["devices"]:
                    self.moves.remove(m)
                    await self._tear(m["frames"])

    def left_alone(self, devices: Iterable[str]) -> dict[str, set[str]]:
        """What each of them leaves alone in a move or a scene: a slider's own pan head stands still when a gimbal on it does the panning."""
        ids = set(devices)
        found = [d for d in self.kit.devices if d.entry["id"] in ids]
        gimbals = {d.camera for d in found if d.entry["device"] == "gimbal"}
        return {d.entry["id"]: {"pan"} if d.entry["device"] != "gimbal" and d.camera in gimbals else set() for d in found}

    async def frame(self, move_id: str, index: Any, data: dict[str, Any]) -> None:
        """A keyframe. index None: a new one where everything is now, at the end or at {time?: seconds from the start}.
        Otherwise {here?: true, seconds?, hold?, ease?, remove?: true}. {at: {device: {axis: where}}} instead of where everything is now."""
        m, pic, was = self.get(move_id), {}, []
        if isinstance(data.get("at"), dict):
            here = {d: self._within(self._movers([d])[d], there) for d, there in places(data["at"], m["devices"]).items()}
            if not here:
                raise KitError("Say where it goes")
        elif index is None or data.get("here") is True:
            await self._by_hand(m["devices"])
            leave = self.left_alone(m["devices"])
            here = {d: {k: round(v, 2) for k, v in self._within(device, device.worker.at).items() if k not in leave[d]} for d, device in self._movers(m["devices"]).items() if device.worker}
        if move_id in self.playing:
            raise KitError("Stop the move first")
        if index is None and len(m["frames"]) >= MOST_FRAMES:
            raise KitError(f"Up to {MOST_FRAMES} positions")
        if index is not None and (isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(m["frames"])):
            raise KitError("That position isn't here any more")
        if (index is None or data.get("here") is True) and not isinstance(data.get("at"), dict):
            pic = await self._photograph(m)
            if move_id in self.playing or index is not None and index >= len(m["frames"]):      # in the meantime
                await self._tear([pic])
                raise KitError("Its positions have changed in the meantime")
        frames, marks = m["frames"], not isinstance(data.get("at"), dict) and (index is None or data.get("here") is True)
        if index is None:
            when = between(data["time"], (0.0, 1e6), "The time") if data.get("time") is not None and frames else None
            index, left = 0, 0.0        # the keyframe it comes before, and when the one before that is left
            for f in frames:
                there = left + f["seconds"] if index else 0.0
                if when is not None and there > when:      # in between: the ones after it stay when they are
                    f["seconds"] = max(SECONDS[0], round(there - when, 2))
                    break
                left, index = there + f["hold"], index + 1
            if when is None:            # at the speeds that are set now
                slowest = min(self.kit.get(d).speed for d in m["devices"])
                takes = max(1.0, eased(self._least(frames[-1]["at"], here) * 100 / slowest, frames[-1]["ease"], EASED)) if frames else 1.0
            else:
                takes = when - left
            frames.insert(index, {"name": free_letter(f["name"] for f in frames), "at": here, "ease": EASED, "seconds": min(SECONDS[1], max(SECONDS[0], round(takes, 1))), "hold": 0.0, **pic})
        else:
            if data.get("remove") is True:
                gone = frames.pop(index)
                was = [gone]
                if 0 < index < len(frames):      # the ones after it stay when they are
                    frames[index]["seconds"] = min(SECONDS[1], round(frames[index]["seconds"] + gone["seconds"] + gone["hold"], 2))
            else:
                new = dict(frames[index])
                if "seconds" in data:
                    new["seconds"] = between(data["seconds"], SECONDS, "The time")
                if "hold" in data:
                    new["hold"] = between(data["hold"], HOLD, "The pause")
                if "ease" in data:
                    new["ease"] = between(data["ease"], EASE, "The easing")
                if data.get("here") is True or isinstance(data.get("at"), dict):
                    was = [frames[index]]
                    new = {**{k: v for k, v in new.items() if k != "pic"}, "at": here, **pic}
                frames[index] = new
        await self._saved()
        await self._tear(was)
        if marks:      # one that plays by itself keeps it at once
            i = next((i for i, f in enumerate(m["frames"]) if f["at"] is here), None)
            for d in here if i is not None else ():
                device = self.kit.get(d)
                if device.ready and device.worker and "mark" in device.worker.can:
                    try:
                        await device.do("mark", index=i)
                    except KitError as exc:
                        log.info("kit: a position isn't on %s yet: %s", device.entry["name"], exc)

    async def _saved(self) -> None:
        self.kit.changed()
        await self.kit.save()

    async def go_to(self, move_id: str, index: Any) -> None:
        """To one keyframe, at the speeds that are set: a place to come back to."""
        m = self.get(move_id)
        if not isinstance(index, int) or not 0 <= index < len(m["frames"]):
            raise KitError("That position isn't here any more")
        to = self._places(m, index)
        if not await self._may(to):
            return
        for d in to:
            await self._leave(d)
        await self._send(to, eased(self._together(to), HAND, HAND), ease={"in": HAND, "out": HAND})

    def _places(self, m: dict[str, Any], index: int) -> Places:
        leave = self.left_alone(m["devices"])      # one made in an older Multicam may still have it
        at = {d: there for d in m["devices"] if (there := {k: v for k, v in m["frames"][index]["at"].get(d, {}).items() if k not in leave.get(d, ())})}
        return {d: self._within(device, at[d]) for d, device in self._movers(at).items()}

    def _together(self, to: Places) -> float:
        return max(self._seconds(self.kit.get(d), there) for d, there in to.items())

    async def play(self, move_id: str) -> None:
        m = self.get(move_id)
        if move_id in self.playing:
            return
        if len(m["frames"]) < 2:
            raise KitError("A move needs two positions or more")
        self._can(m["devices"])
        for other in self.moves:
            if other["id"] in self.playing and (both := set(other["devices"]) & set(m["devices"])):
                raise KitError(f"{self.kit.get(both.pop()).entry['name']} is in {other['name']}, which is playing. Stop that first")
        if not await self._may(m["devices"]) or move_id in self.playing:
            return
        for d in m["devices"]:
            self._let_go(d)
        self.problems.pop(move_id, None)
        self.next[move_id] = 0
        self.playing[move_id] = asyncio.create_task(self._play(m), name=f"move-{move_id}")
        self.kit.changed()

    async def end(self, move_id: str, stop: bool = True) -> None:
        """Stops a move, and what moves in it."""
        task = self.playing.pop(move_id, None)
        if not task:
            return
        task.cancel()
        self.kit.changed()
        if stop:
            here = {d.entry["id"] for d in self.kit.devices}
            await self.stop(d for d in self.get(move_id)["devices"] if d in here)
        await asyncio.gather(task, return_exceptions=True)

    async def _leave(self, device_id: str) -> None:
        """A person takes over something that a move has."""
        for m in self.moves:
            if m["id"] in self.playing and device_id in m["devices"]:
                await self.end(m["id"])

    @staticmethod
    def _steps(m: dict[str, Any]) -> Iterator[tuple[int, int, int | None]]:
        """The keyframes in the order they are played: which run it is, the keyframe, and the one it comes from.
        None: to the start, from wherever it is."""
        run, last = 1, len(m["frames"]) - 1
        yield run, 0, None
        while True:
            yield from ((run, i, i - 1) for i in range(1, last + 1))
            home = m["back"]
            if home:
                yield from ((run, i, i + 1) for i in range(last - 1, -1, -1))
            if m["runs"] and run >= m["runs"]:
                return
            run += 1
            if not home:
                yield run, 0, None

    def _takes(self, m: dict[str, Any], before: int, index: int) -> float:
        frames = m["frames"]
        return max(self._quickest(frames[before], frames[index]), frames[max(index, before)]["seconds"] * 100 / m["pace"])

    def _passing(self, m: dict[str, Any], step: tuple[int, int, int | None], then: tuple[int, int, int | None] | None) -> Places:
        """How fast everything goes on through the position where ``step`` ends. What waits there, turns round or ends there isn't in it."""
        _run, index, before = step
        if before is None or then is None or then[2] is None or m["frames"][index]["hold"]:
            return {}
        frm, here, to = self._places(m, before), self._places(m, index), self._places(m, then[1])
        first, second = self._takes(m, before, index), self._takes(m, index, then[1])
        out: Places = {}
        for d, there in here.items():
            for k, v in there.items():
                a, b = ((v - frm[d][k]) / first, (to[d][k] - v) / second) if k in frm.get(d, {}) and k in to.get(d, {}) else (0.0, 0.0)
                if a * b > 0:
                    out.setdefault(d, {})[k] = round(min(a, b, key=abs), 4)
        return out

    def turning_within(self, seconds: float, after: float = 2.0) -> set[str]:
        """The cameras that turn round in the next so many seconds, or did in the last ``after``. Only a move that plays is known ahead:
        what a person does by hand counts once it has turned."""
        now = time.monotonic()
        out = {camera for camera, when in self.turned.items() if now - when < after}
        for m in self.moves:
            leg = self.legs.get(m["id"]) if m["id"] in self.playing else None
            if not leg:
                continue
            try:
                steps = self._steps(m)
                at = (leg["run"], self.next[m["id"]], leg["from"])
                step = next((x for x in steps if x == at or x[0] > at[0]), None)      # leaves the ones that are still to come
                if step != at:      # it was changed while it plays
                    continue
                frm = self._places(m, at[1])
                headings = {d: dict(self.kit.get(d).heading) for d in m["devices"]}
                when = max(now, leg["began"] + leg["seconds"] + leg["hold"])
                for _run, index, before in steps:
                    if when > now + seconds:
                        break
                    to = self._places(m, index)
                    out |= self._turning(frm, to, headings)
                    for d, there in to.items():
                        headings[d].update(self._headings(self.kit.get(d), frm.get(d, {}), there))
                    way = max(self._least(frm, to), 0.1) if before is None else self._takes(m, before, index)
                    when, frm = when + way + m["frames"][index]["hold"], to
            except KitError:      # one of them is away, so the move is about to stop
                continue
        return out

    async def _play(self, m: dict[str, Any]) -> None:
        try:
            if own := self._own(m):
                await self._play_own(m, own)
                return
            steps = self._steps(m)
            step: tuple[int, int, int | None] | None = next(steps)
            then = next(steps, None)
            passing: Places = {}
            again = True      # its way there doesn't start at a position of the move
            while step:
                run, index, before = step
                again = again or before is None
                try:      # working out where to go fails too, if one of them was lost at just that moment
                    frame = m["frames"][index]
                    to = self._places(m, index)
                    ease = {"in": frame["ease"] if again or before is None else m["frames"][before]["ease"], "out": frame["ease"], "from": passing}
                    # To the start: at the speeds that are set
                    seconds = eased(self._together(to), ease["in"], ease["out"]) if again or before is None else self._takes(m, before, index)
                    passing = ease["to"] = self._passing(m, step, then)
                    self.next[m["id"]] = index
                    self.legs[m["id"]] = {"from": None if again else before, "run": run, "seconds": round(seconds, 2), "hold": frame["hold"], "began": time.monotonic()}
                    self.kit.changed()
                    await self._send(to, seconds, played=True, ease=ease)
                    await self._arrive(to, seconds, frame["hold"], self._places(m, then[1]) if then else None, bool(passing))
                except KitError as exc:
                    if m["runs"] == 1 or not await self._back(m, str(exc)):
                        raise
                    again, passing = True, {}
                    continue
                step, then, again = then, next(steps, None), False
        except KitError as exc:
            self.problems[m["id"]] = str(exc)
            try:
                await self.stop(m["devices"])
            except KitError:
                pass
        except asyncio.CancelledError:
            if self.playing.get(m["id"]) is None:
                self.problems.pop(m["id"], None)      # it was waiting for one that was lost
            raise
        except Exception:  # noqa: BLE001 - whatever went wrong, nothing is left moving
            log.exception("the move %s", m["id"])
            self.problems[m["id"]] = "Something went wrong with it"
            await asyncio.gather(self.stop(m["devices"]), return_exceptions=True)
        finally:
            if self.playing.get(m["id"]) is asyncio.current_task():
                del self.playing[m["id"]]
            self.kit.changed()

    # ----- moves that a device plays by itself --------------------------------------------
    def _own(self, m: dict[str, Any]) -> list[str]:
        """Those in it that keep the positions themselves and play them, so that nothing adds up over the hours. None of them, if the move
        has something that they can't do."""
        frames, last = m["frames"], len(m["frames"]) - 1
        if len(frames) > OWN_MOST or any(f["hold"] for f in (frames if m["back"] else frames[1:-1])) or any(self._takes(m, i - 1, i) > OWN_SECONDS[1] for i in range(1, last + 1)):
            return []
        places = [self._places(m, i) for i in range(last + 1)]
        return [d for d in m["devices"] if "run" in self._movers([d])[d].worker.can and all(d in p for p in places)]      # type: ignore[union-attr]

    async def _play_own(self, m: dict[str, Any], own: list[str]) -> None:
        run, again = 1, True
        while True:
            try:
                if again or not m["back"]:
                    await self._own_start(m, own, run)
                run = await self._own_way(m, own, run)
                again = False
            except KitError as exc:
                run = self.legs[m["id"]]["run"]
                why = str(exc)
                if self.legs[m["id"]]["from"] is not None and (lost := [self.kit.get(d).entry["name"] for d in own if not self.kit.get(d).ready]):
                    why += f". {lost[0]} may still be moving by itself: stop it with its own button"
                if m["runs"] == 1 or not await self._back(m, why):
                    raise KitError(why) from exc
                again = True
                continue
            if m["runs"] and run >= m["runs"]:
                return
            run, again = run + 1, True

    def _own_paths(self, own: list[str]) -> dict[str, dict[str, Any]]:
        return {d: device.worker.path for d, device in self._can(own).items() if device.worker}

    async def _own_start(self, m: dict[str, Any], own: list[str], run: int) -> None:
        """Everything goes to the first position. What isn't on the device yet is put there on the way."""
        places = [self._places(m, i) for i in range(len(m["frames"]))]
        devices, others = self._can(m["devices"]), {d: p for d, p in places[0].items() if d not in own}
        self.next[m["id"]] = 0
        self.legs[m["id"]] = {"from": None, "run": run, "seconds": 0.0, "hold": m["frames"][0]["hold"], "began": time.monotonic()}
        self.kit.changed()
        if self._cut_away({devices[d].camera for d in own if devices[d].camera}, now=True):
            await asyncio.sleep(SETTLE)
        for d in own:
            devices[d].order += 1
            await devices[d].do("put", places=[p[d] for p in places])
        seconds, end = None if others else 0.0, time.monotonic() + OWN_WAIT
        while any(p.get("state") != "ready" for p in self._own_paths(own).values()):
            puts = next((p["putting"] for p in self._own_paths(own).values() if p.get("state") == "putting"), None)
            if puts != self.legs[m["id"]].get("putting"):
                self.legs[m["id"]]["putting"] = puts
                self.kit.changed()
            if time.monotonic() > end:
                raise KitError("It didn't get to the start in time, so the move stopped")
            if seconds is None and (p := self._own_paths(own)[own[0]]).get("state") == "start":
                seconds = await self._own_others(m, others, p["seconds"])      # they go there together with it
            await asyncio.sleep(STEP)
        if seconds is None:
            seconds = await self._own_others(m, others, 0)
        if others:
            await self._arrive(others, max(0.0, self.legs[m["id"]]["began"] + seconds - time.monotonic()), 0, None)
        for d in own:
            devices[d].heading = {}
        await asyncio.sleep(m["frames"][0]["hold"])

    async def _own_others(self, m: dict[str, Any], others: Places, seconds: float) -> float:
        """Sends the others to the start, to be there in so many seconds, or as soon as they can."""
        least = max(self._seconds(self.kit.get(d), to) for d, to in others.items())
        ease = min(1.0, seconds / 4) or HAND
        seconds = max(seconds, eased(least, ease, ease))
        self.legs[m["id"]].update(seconds=round(seconds, 2), began=time.monotonic(), putting=None)
        self.kit.changed()
        await self._send(others, seconds, played=True, ease={"in": ease, "out": ease})
        return seconds

    async def _own_way(self, m: dict[str, Any], own: list[str], run: int) -> int:
        """From the first position to the last without a stop, and there and back until all the runs are done. The others follow what
        the first one that plays by itself says. Returns the last run."""
        n, devices, stays = len(m["frames"]), self._can(m["devices"]), m["back"]
        places = [self._places(m, i) for i in range(n)]
        others = [d for d in places[0] if d not in own]
        whole = [min(OWN_SECONDS[1], max(OWN_SECONDS[0], math.ceil(round(self._takes(m, i, i + 1), 2)))) for i in range(n - 1)]
        steady = [self.beat.get((own[0], s), s * OWN_BEAT) for s in whole]       # how long each really takes, once it is up to speed

        def ways() -> Iterator[tuple[int, int, int, bool, bool]]:
            """run, from, to, whether it sets off there, whether it stops there"""
            r = run
            while True:
                yield from ((r, i, i + 1, i == 0, i == n - 2) for i in range(n - 1))
                if not stays:
                    return
                yield from ((r, i + 1, i, i == n - 2, i == 0) for i in range(n - 2, -1, -1))
                r += 1

        def fast(a: int, b: int) -> Places:
            """How fast the others go from a to b."""
            return {d: {x: (v - places[a][d][x]) / steady[min(a, b)] for x, v in places[b][d].items() if x in places[a][d]} for d in others}

        def through(one: Places, two: Places) -> Places:
            return {d: {x: min(v, two[d][x], key=abs) for x, v in there.items() if v * two[d].get(x, 0) > 0} for d, there in one.items()}

        legs = ways()
        leg, then = next(legs), next(legs, None)
        turned = self._turning(places[0], places[1], {d: dict(device.heading) for d, device in devices.items()})
        if self._cut_away(turned, now=True):
            await asyncio.sleep(SETTLE)
        for d in own:
            devices[d].order += 1
        await asyncio.gather(*(devices[d].do("run", seconds=whole, back=stays) for d in own))
        orders = {d: devices[d].order for d in own}
        sets_off, passing, heard, last_run = time.monotonic() + OWN_STARTS - OWN_AHEAD, {}, None, run
        while leg:
            last_run, a, b, first, last = leg
            k = min(a, b)
            if m["runs"] and last_run > m["runs"]:      # fewer than before, in the meantime
                break
            ends = then is None or m["runs"] and then[0] > m["runs"]
            soft = (OWN_SOFT[0] / 2 if first else 0) + (OWN_SOFT[1] / 2 if last else 0)
            await asyncio.sleep(sets_off - time.monotonic())
            began = time.monotonic()
            end = sets_off + (OWN_AHEAD if first else 0) + steady[k] + soft
            for d in own:
                devices[d].heading.update(self._headings(devices[d], places[a][d], places[b][d]))
            self.turned.update(dict.fromkeys(turned, began))
            if self.switcher and turned:
                self.switcher.turned(turned)
            self.next[m["id"]] = b
            self.legs[m["id"]] = {"from": a, "run": last_run, "seconds": round(end - began, 2), "hold": m["frames"][b]["hold"] if last else 0.0, "began": began}
            self.kit.changed()
            on = through(fast(a, b), fast(then[1], then[2])) if then and not last else {}
            to = {d: places[b][d] for d in others}
            if others:
                await self._send(to, end - time.monotonic() - OWN_AHEAD, played=True, ease={"in": OWN_SOFT[0] if first else 0.2, "out": OWN_SOFT[1] if last else 0.2, "from": passing, "to": on})
            coming = self._turning(places[then[1]], places[then[2]], {d: {**self._headings(devices[d], places[a][d], places[b][d])} for d in devices}) if then and not ends else set()
            cut = False
            while True:
                path, now = self._own_paths(own)[own[0]], time.monotonic()
                if any(devices[d].order != orders[d] for d in own):
                    raise KitError("Something else was started, so the move stopped")
                if path.get("state") == "done" and not (ends and last):
                    raise KitError("It stopped on its way, so the move stopped")
                here = path.get("state") == "running" and path["leg"] == k and path["back"] == (b < a)
                if path.get("state") == "done" or now >= end:
                    break
                if now > began + 5 and now - path.get("at", 0) > OWN_QUIET:
                    raise KitError(f"{devices[own[0]].entry['name']} no longer says where it is, so the move stopped")
                if here and path["at"] != (heard and heard[1]) and 0.12 < path["part"] < 0.88:
                    if heard and heard[0] == (last_run, a, b) and path["at"] - heard[1] > 0.5 and path["part"] > heard[2]:
                        found = (path["at"] - heard[3]) / (path["part"] - heard[4])
                        if path["part"] - heard[4] > 0.4 and 0.6 < found / whole[k] < 1.3:
                            steady[k] = self.beat[(own[0], whole[k])] = round(found, 3)
                    heard = ((last_run, a, b), path["at"], path["part"], *(heard[3:] if heard and heard[0] == (last_run, a, b) else (path["at"], path["part"])))
                    right = path["at"] + (1 - path["part"]) * steady[k] + (OWN_SOFT[1] / 2 if last else 0)
                    if abs(right - end) > OFF_BEAT and right - now > 1.5:
                        end = right
                        self.legs[m["id"]]["seconds"] = round(end - began, 2)
                        self.kit.changed()
                        if others:
                            await self._send(to, end - now - OWN_AHEAD, played=True, ease={"in": 0.3, "out": OWN_SOFT[1] if last else 0.2, "from": fast(a, b), "to": on})
                if coming and not cut and now >= end - self._lead():
                    self._cut_away(coming)
                    cut = True
                await asyncio.sleep(max(0.001, min(STEP, end - now)))
            passing, sets_off, turned = on, end + (OWN_TURN - OWN_AHEAD if last else 0), coming
            if ends:
                break
            leg, then = then, next(legs, None)
        if stays:
            for d in own:
                await devices[d].do("stop")
        else:
            while any(p.get("state") != "done" for p in self._own_paths(own).values()):
                if time.monotonic() > end + LATE + 2:
                    raise KitError("It didn't get there in time, so the move stopped")
                await asyncio.sleep(STEP)
        if others:
            await self._arrive(to, 0, 0, None)
        await asyncio.sleep(m["frames"][-1 if not stays else 0]["hold"])
        return last_run

    async def _back(self, m: dict[str, Any], why: str) -> bool:
        """One of them was lost, such as when its Bluetooth dropped. The others stand still until it is there again. False if it wasn't that,
        or if it stays away."""
        devices = [self.kit.get(d) for d in m["devices"]]
        if all(d.ready for d in devices):
            return False
        log.info("the move %s waits: %s", m["name"], why)
        self.problems[m["id"]] = f"{why}. The move goes on when it’s back"
        self.kit.changed()
        await asyncio.gather(*(d.do("stop") for d in devices if d.ready), return_exceptions=True)
        end = time.monotonic() + BACK
        self.waiting.add(m["id"])      # so that it is looked for (Kit.moving)
        try:
            while not all(d.ready and d.worker and d.worker.at for d in devices):
                if time.monotonic() > end:
                    return False
                await asyncio.sleep(STEP)
        finally:
            self.waiting.discard(m["id"])
        await asyncio.sleep(SETTLE)
        log.info("the move %s goes on", m["name"])
        self.problems.pop(m["id"], None)
        return True

    async def _arrive(self, to: Places, seconds: float, hold: float, then: Places | None, passing: bool = False) -> None:
        """Until everything is there and has paused. ``passing``: it goes on without a stop, so what is told next must not come late. Another camera is made live in time, if something turns round after it."""
        devices = self._movers(to)
        end, near = time.monotonic() + seconds, NEAR * (4 if passing else 1)
        turning = self._turning(to, then, {d: device.heading for d, device in devices.items()}) if then else set()
        there, cut, late = 0.0, False, False
        while True:
            now = time.monotonic()
            for d, device in devices.items():
                if not device.ready or not device.worker:
                    raise KitError(f"{device.entry['name']}: {device.problem or 'lost'}")
                if device.worker.off:
                    raise KitError(f"{device.entry['name']}: {device.worker.off}")
            if not there and all(abs(device.worker.at.get(a["key"], 1e9) - to[d][a["key"]]) <= near * (a["max"] - a["min"])
                                 for d, device in devices.items() if device.worker for a in device.worker.axes if a["key"] in to[d]) and now >= end - 0.2:
                there = max(now, end)
            if not there and now > end + LATE + seconds * 0.2:
                if late:
                    raise KitError("It didn't get there in time, so the move stopped")
                late = True      # once more first: if this computer stood still for a moment, where they are hasn't been heard yet
            if turning and not cut and now >= (there or max(end, now)) + hold - self._lead():
                self._cut_away(turning)
                cut = True
            if there and now >= there + hold and (passing or not then or now >= there + hold + REST or not any(d.worker and d.worker.rest for d in devices.values())):
                return
            await asyncio.sleep(max(0.001, min(STEP, end - now)) if passing and now < end else STEP)

    async def close(self) -> None:
        for held in self._held.values():
            held[2].cancel()
        self._held.clear()
        tasks = list(self.playing.values())
        self.playing.clear()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
