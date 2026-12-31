"""The room: where the lights, cameras and people are, in metres. The Room page draws it, and an AI can read and change all of it.

x goes from left to right, y from the back wall to the front, z up from the floor. Turned 0 looks at the back wall, 90 to the right, 180 to the
front; tilted is up from level, so -90 is straight down. It is kept in config.json, so it goes along when another computer takes the set-up over.

Nothing here moves or switches a real thing: it only says where things are. Lights know their place from it too, for animations (lights.py).
"""

from __future__ import annotations

import asyncio
import copy
import math
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .lights import HOME, LightError, text

if TYPE_CHECKING:
    from .manager import CameraManager

MOST_BACK, MOST = 30, 60       # changes that can be put back; rooms, people or groups at most
ROOM = {"w": (1.0, 40.0, 4.2), "d": (1.0, 40.0, 3.6), "h": (1.8, 12.0, 2.4)}       # least, most, to begin with
PLACE = {"x": (0, 40), "y": (0, 40), "z": (0, 12), "yaw": (0, 360), "tilt": (-90, 90), "spread": (5, 170), "len": (0.1, 20)}
PICTURES = ("light", "softbox", "lamp", "ceiling", "strip")
GROUPS = [{"id": "lights", "name": "Lights"}, {"id": "strips", "name": "LED strips"}, {"id": "air", "name": "Blinds and air"}, {"id": "cams", "name": "Cameras"}, {"id": "people", "name": "People"}]
AREA = {"w": (0.3, 40.0, 1.2), "d": (0.3, 40.0, 0.8)}      # least, most, to begin with
MOST_PHOTOS, MOST_BYTES, MOST_WORDS = 6, 6_000_000, 2000      # of a room
MODEL = re.compile(r"[a-z0-9]{0,40}")      # the 3D room that Studio keeps for it: the id of a set-up there, or "now", "studio" or none
EYES = 1.45      # how high a light is meant to look at a person
Vec = tuple[float, float, float]


def number(value: Any, low: float, high: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise LightError(f"{what} is a number from {low:g} to {high:g}")
    return round(float(value), 2)


def towards(yaw: float, tilt: float) -> Vec:
    y, t = math.radians(yaw), math.radians(tilt)
    return math.sin(y) * math.cos(t), -math.cos(y) * math.cos(t), math.sin(t)


def aim(a: dict[str, Any], b: dict[str, Any], up: float) -> dict[str, float]:
    """Turned and tilted so that ``a`` points at ``b``, ``up`` metres high."""
    x, y = b["x"] - a["x"], b["y"] - a["y"]
    return {"yaw": round(math.degrees(math.atan2(x, -y)) % 360), "tilt": round(math.degrees(math.atan2(up - a["z"], math.hypot(x, y) or 0.01)))}


def off_by(a: dict[str, Any], x: float, y: float, z: float) -> float:
    """How many degrees a point is from the middle of where ``a`` points."""
    v, n = (x - a["x"], y - a["y"], z - a["z"]), towards(a["yaw"], a["tilt"])
    far = math.hypot(*v)
    return 0.0 if far < 0.05 else math.degrees(math.acos(max(-1.0, min(1.0, sum(p * q for p, q in zip(v, n)) / far))))


def on_back_wall(a: dict[str, Any], room: dict[str, Any]) -> bool:
    """Whether some of its light falls on the back wall, before it meets another wall, the floor or the ceiling."""
    n = towards(a["yaw"], a["tilt"])
    up = (1.0, 0.0, 0.0) if abs(n[2]) > 0.95 else (0.0, 0.0, 1.0)

    def cross(p: Vec, q: Vec) -> Vec:
        return p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]

    u = cross(n, up)
    size = math.hypot(*u)
    u = (u[0] / size, u[1] / size, u[2] / size)
    w, half = cross(u, n), math.radians(a["spread"] / 2)
    for i in range(25):
        turn, out = math.radians(i * 15), 0.0 if i == 24 else math.sin(half)
        v = [n[j] * (1.0 if i == 24 else math.cos(half)) + (u[j] * math.cos(turn) + w[j] * math.sin(turn)) * out for j in range(3)]
        if v[1] > -1e-6:
            continue
        far = -a["y"] / v[1]
        if 0 <= a["x"] + v[0] * far <= room["w"] and 0 <= a["z"] + v[2] * far <= room["h"]:
            return True
    return False


class Room:
    def __init__(self, manager: "CameraManager") -> None:
        self.m = manager
        self._back: list[dict[str, Any]] = []
        self._shown: Any = None

    # ----- what is kept -------------------------------------------------------------
    def _kept(self) -> dict[str, Any]:
        """As it is in config.json, or as it begins. A part that can't be read begins again, and what is in no room now is left out."""
        kept = self.m.config.get("room")
        kept = kept if isinstance(kept, dict) else {}
        rooms = [r for r in map(self._read_room, self._list(kept, "rooms")) if r] or self._begun()
        own = [{"id": str(o["id"]), "name": str(o["name"]), "kind": o["kind"]} for o in self._list(kept, "own") if o.get("id") and o.get("name") and o.get("kind") in ("person", "camera")] \
            if "own" in kept else [{"id": "me", "name": "Presenter", "kind": "person"}]
        groups = [{"id": str(g["id"]), "name": str(g["name"])} for g in self._list(kept, "groups") if g.get("id") and g.get("name")]
        groups += [g for g in GROUPS if g["id"] not in {x["id"] for x in groups}]
        areas = [a for a in (self._read_area(a, rooms) for a in self._list(kept, "areas")) if a]
        things = kept.get("things")
        return copy.deepcopy({"rooms": rooms, "now": kept.get("now") if kept.get("now") in [r["id"] for r in rooms] else rooms[0]["id"], "own": own, "groups": groups, "areas": areas,
                              "things": {str(k): v for k, v in things.items() if isinstance(v, dict)} if isinstance(things, dict) else {},
                              "order": [str(i) for i in kept.get("order") or []] if isinstance(kept.get("order"), list) else []})

    @staticmethod
    def _begun() -> list[dict[str, Any]]:
        return [{"id": "room", "name": "My room", **{k: v[2] for k, v in ROOM.items()}, "model": "", "match": {}, "about": "", "photos": []}]

    @staticmethod
    def _list(kept: dict[str, Any], what: str) -> list[dict[str, Any]]:
        return [x for x in kept[what] if isinstance(x, dict)] if isinstance(kept.get(what), list) else []

    @staticmethod
    def _model(value: Any) -> str:
        return value if isinstance(value, str) and MODEL.fullmatch(value) else ""

    @staticmethod
    def _match(value: Any) -> dict[str, str]:
        """Which real thing is which in the plan of its 3D room: {what the plan calls it: a thing's id, or nothing if it isn't here today}."""
        return {k: v for k, v in list(value.items())[:MOST] if isinstance(k, str) and isinstance(v, str) and 0 < len(k) <= 80} if isinstance(value, dict) else {}

    @staticmethod
    def _read_room(r: dict[str, Any]) -> dict[str, Any] | None:
        try:
            return {"id": str(r["id"]), "name": text(r["name"], "A name"), **{k: number(r.get(k, start), low, high, k) for k, (low, high, start) in ROOM.items()},
                    "model": Room._model(r.get("model")), "match": Room._match(r.get("match")), "about": str(r.get("about") or "")[:MOST_WORDS], "photos": [p for p in r.get("photos") or [] if isinstance(p, str) and p.isalnum()][:MOST_PHOTOS]}
        except (LightError, KeyError, TypeError):
            return None

    @staticmethod
    def _read_area(a: dict[str, Any], rooms: list[dict[str, Any]]) -> dict[str, Any] | None:
        room = next((r for r in rooms if r["id"] == a.get("room")), None)
        try:
            at = {**{k: number(a.get(k, start), low, high, k) for k, (low, high, start) in AREA.items()}, **{k: number(a.get(k, 0), 0, 40, k) for k in ("x", "y")}}
            return {"id": str(a["id"]), "room": room["id"], "name": text(a["name"], "A name"), **Room._inside(at, room), **{k: str(a.get(k) or "") for k in ("look", "scene")}} if room else None
        except (LightError, KeyError):
            return None

    @staticmethod
    def _inside(a: dict[str, float], room: dict[str, Any]) -> dict[str, float]:
        """An area stays in its room, also when that is made smaller."""
        w, d = min(a["w"], room["w"]), min(a["d"], room["d"])
        return {"x": round(min(a["x"], room["w"] - w), 2), "y": round(min(a["y"], room["d"] - d), 2), "w": round(w, 2), "d": round(d, 2)}

    def _known(self, kept: dict[str, Any]) -> list[dict[str, Any]]:
        """Everything that can be in a room: what it is, before where."""
        out = [{"id": x["id"], "name": x["name"], "kind": "strip" if x.get("strip") else "light", "pic": "strip" if x.get("strip") else self._picture(x), "group": "strips" if x.get("strip") else "lights"}
               for x in self.m.lights.lights]
        out += [{"id": x["id"], "name": x["name"], "kind": x["kind"], "pic": x["kind"], "group": "air"} for x in self.m.lights.air.all]
        out += [{"id": c.id, "name": c.name, "kind": "camera", "pic": "camera", "group": "cams"} for c in self.m.cameras]
        out += [{**o, "pic": o["kind"], "group": "people" if o["kind"] == "person" else "cams", "own": True} for o in kept["own"]]
        return out

    @staticmethod
    def _picture(light: dict[str, Any]) -> str:
        name = light["name"].lower()
        if any(w in name for w in ("ceiling", "pendant", "downlight", "spotlights")):
            return "ceiling"
        return "softbox" if "softbox" in name else "lamp" if light["address"].startswith(HOME) else "light"

    def _all(self, kept: dict[str, Any]) -> list[dict[str, Any]]:
        """Everything, with where it is. What nobody has placed yet stands somewhere likely, and says so."""
        rooms, known = {r["id"]: r for r in kept["rooms"]}, self._known(kept)
        people = {o["id"] for o in kept["own"] if o["kind"] == "person"}
        likely, cams, out = self.m.lights.places(), [k["id"] for k in known if k["kind"] == "camera"], []
        for k in sorted(known, key=lambda k: k["kind"] != "person"):      # people first: the rest points at them
            at = kept["things"].get(k["id"], {})
            room = rooms.get(str(at.get("room"))) or kept["rooms"][0]
            w, d, h = room["w"], room["d"], room["h"]
            first = next((p for p in out if p["kind"] == "person" and p["room"] == room["id"]), None) or {"x": w / 2, "y": d * 0.4}
            if k["kind"] == "person":
                n = sum(p["kind"] == "person" for p in out)
                start = {"x": w / 2 + n * 0.8, "y": d * 0.4, "z": 0, "yaw": 180, "tilt": 0, "spread": 60}
            elif k["kind"] == "camera":
                i = cams.index(k["id"])
                start = {"x": w * (i + 1) / (len(cams) + 1), "y": d - 0.35, "z": 1.3, "spread": 45}
            elif k["kind"] == "blind":      # along the left wall, as a strip is along the back one
                start = {"x": 0.04, "y": d / 2, "z": min(1.5, h), "yaw": 90, "tilt": 0, "spread": 80, "len": min(1.0, d)}
            elif k["kind"] == "fan":
                start = {"x": w - 0.4, "y": d - 0.4, "z": 1.0, "spread": 30}
            elif k["kind"] == "air":
                start = {"x": w / 2, "y": 0.1, "z": h - 0.3, "yaw": 180, "tilt": -25, "spread": 70}
            else:
                px, py, *end = likely.get(k["id"]) or [0.5, 0.3]
                start = {"x": px * w, "y": 0.35, "z": (1 - py) * h, "spread": {"light": 55, "softbox": 90, "ceiling": 110, "strip": 130}.get(at.get("pic") or k["pic"], 120)}
                if k["kind"] == "strip":
                    start.update(x=(px + end[0]) / 2 * w if end else px * w, y=0.05, yaw=180, tilt=0, len=round(max(0.3, abs(end[0] - px) * w), 2) if end else 1.0)
            given = {f: at[f] for f, (low, high) in PLACE.items() if isinstance(at.get(f), (int, float)) and not isinstance(at[f], bool) and low <= at[f] <= high and (f != "len" or k["kind"] in ("strip", "blind"))}
            one = {**k, "placed": "x" in given and "y" in given, "room": room["id"], **start, **given}
            one.update(x=round(min(one["x"], w), 2), y=round(min(one["y"], d), 2), z=round(min(one["z"], h), 2))
            if one.get("pic") == "ceiling" and "tilt" not in given:
                one.update(yaw=0, tilt=-90)
            if "yaw" not in one or "tilt" not in one:
                one.update({**aim(one, first, EYES), **{f: one[f] for f in ("yaw", "tilt") if f in one}})
            if str(at.get("worn")) in people and k["kind"] == "camera":
                who = next(p for p in out if p["id"] == at["worn"])
                one.update(worn=who["id"], placed=True, **{f: who[f] for f in ("room", "x", "y", "yaw")}, z=min(1.65, h), tilt=-8)
            if at.get("pic") in PICTURES and k["kind"] == "light":
                one["pic"] = at["pic"]
            if at.get("group") in [g["id"] for g in kept["groups"]]:
                one["group"] = at["group"]
            one["shown"] = at.get("shown", k["kind"] not in ("fan", "air")) is not False
            out.append(one)
        order = {i: n for n, i in enumerate(kept["order"])}
        place = {k["id"]: n for n, k in enumerate(known)}
        return sorted(out, key=lambda o: (order.get(o["id"], len(order)), place[o["id"]]))

    def says(self, one: dict[str, Any], things: list[dict[str, Any]], room: dict[str, Any]) -> str:
        """What it does where it is, in words, worked out from the map."""
        here = [t for t in things if t["room"] == room["id"]]
        who = next((t for t in here if t["kind"] == "person"), None)
        if one["kind"] == "person" or not one["placed"]:
            return "" if one["placed"] or one["kind"] == "person" else "Not placed yet. Drag it to where it is"
        if one.get("worn"):
            return f"Worn by {next(t['name'] for t in things if t['id'] == one['worn'])}, so it goes where they go"
        if one["kind"] == "strip":
            return "A glow along the wall"
        if one["kind"] == "blind":
            return "Daylight comes in here when it's open"
        if not who or one["kind"] in ("fan", "air"):
            return ""
        name = "the presenter" if who["name"] == "Presenter" else who["name"]
        on = off_by(one, who["x"], who["y"], EYES) <= one["spread"] / 2 + 4
        if one["kind"] == "camera":
            seen = [t["name"] for t in here if t["kind"] == "light" and off_by(one, t["x"], t["y"], t["z"]) < one["spread"] / 2]
            return (f"Sees {name}" if on else f"{name[0].upper()}{name[1:]} is out of this shot") + (f". {' and '.join(seen)} would be in the shot" if seen else "")
        deep, side = one["y"] - who["y"], one["x"] - who["x"]
        way = "from above" if one["tilt"] < -75 else ("from the front" if deep > 0.35 else "from behind" if deep < -0.35 else "from the side") + ("" if abs(side) < 0.3 else ", on their left" if side > 0 else ", on their right")
        wall = "Some of it falls on the back wall" if on_back_wall(one, room) else "It stays off the back wall"
        return (f"Lights {name} {way}. " if on else f"Misses {name}. ") + wall

    @staticmethod
    def presenter(things: list[dict[str, Any]], room: str) -> dict[str, Any] | None:
        people = [t for t in things if t["kind"] == "person" and t["room"] == room]
        return next((p for p in people if p["id"] == "me"), people[0] if people else None)

    @staticmethod
    def _at(who: dict[str, Any] | None, areas: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The area somebody is in: the smallest, if one is in another."""
        its = [a for a in areas if who and a["room"] == who["room"] and a["x"] <= who["x"] <= a["x"] + a["w"] and a["y"] <= who["y"] <= a["y"] + a["d"]]
        return min(its, key=lambda a: a["w"] * a["d"], default=None)

    @staticmethod
    def _for(area: dict[str, Any], things: list[dict[str, Any]], kind: str) -> list[str]:
        """The lights that light somebody there, or the cameras that see them: the one that points at it best first. Only what was placed counts."""
        x, y, out = area["x"] + area["w"] / 2, area["y"] + area["d"] / 2, []
        for t in things:
            if t["kind"] == kind and t["placed"] and t["room"] == area["room"] and not t.get("worn") and t["pic"] != "ceiling":
                off = off_by(t, x, y, EYES)
                if off <= t["spread"] / 2 + (4 if kind == "light" else 0):
                    out.append((off, t["id"]))
        return [i for _, i in sorted(out)]

    def to_dict(self) -> dict[str, Any]:
        kept = self._kept()
        things, rooms = self._all(kept), {r["id"]: r for r in kept["rooms"]}
        areas = [{**a, "lights": self._for(a, things, "light"), "cameras": self._for(a, things, "camera")} for a in kept["areas"]]
        for r in kept["rooms"]:
            r["photos"] = [p for p in r["photos"] if self._photo(p).is_file()]      # they stay on this computer when the rest goes along to another
        return {"areas": areas, "at": (self._at(self.presenter(things, kept["now"]), areas) or {}).get("id", ""), "rooms": kept["rooms"], "now": kept["now"], "groups": kept["groups"], "things": [{**t, "says": self.says(t, things, rooms[t["room"]])} for t in things], "back": len(self._back)}

    def changed(self) -> None:
        self.m.emit({"type": "room", **self.to_dict()})

    def heard(self, msg: dict[str, Any]) -> None:
        """Something else was told to every screen: a light or a camera may be new, gone or called otherwise."""
        if msg.get("type") == "room":
            return
        now = [(x["id"], x["name"], bool(x.get("strip"))) for x in self.m.lights.lights] + [(x["id"], x["name"], False) for x in self.m.lights.air.all] + [(c.id, c.name, False) for c in self.m.cameras]
        if self._shown is not None and now != self._shown:
            self._shown = now
            self.changed()
        self._shown = now

    # ----- changing it ----------------------------------------------------------------
    async def change(self, data: dict[str, Any]) -> dict[str, Any]:
        """All of it or, if any part is wrong, none of it. See docs/lights.md for what can be sent. {made: the ids of what is new}"""
        kept, before, made = self._kept(), copy.deepcopy(self.m.config.get("room")), []
        known = {"things", "room", "now", "add", "remove", "group", "order", "area"}
        if not data or set(data) - known:
            raise LightError(f"Send any of {', '.join(sorted(known))}")
        for what, given in (data.get("add") or {}).items():
            made.append(self._add(kept, what, given))
        if "room" in data:
            self._size(kept, data["room"])
        if "now" in data:
            kept["now"] = self._one(kept["rooms"], data["now"], "room")["id"]
        if "area" in data:
            self._area(kept, data["area"])
        if "group" in data:
            group = data["group"] if isinstance(data["group"], dict) else {}
            self._one(kept["groups"], group.get("id"), "group")["name"] = text(group.get("name"), "A name")
        if "things" in data:
            if not isinstance(data["things"], dict):
                raise LightError("things are by their ids: {id: {x, y}}")
            for thing, given in data["things"].items():
                self._put(kept, str(thing), {k: v for k, v in given.items() if k != "point_at"} if isinstance(given, dict) else given)
            for thing, given in data["things"].items():      # once everything is where it goes
                if "point_at" in given:
                    self._put(kept, str(thing), {"point_at": given["point_at"]})
        if "order" in data:
            ids = [t["id"] for t in self._known(kept)]
            if not isinstance(data["order"], list) or set(map(str, data["order"])) - set(ids):
                raise LightError("order is a list of the ids of things")
            kept["order"] = list(dict.fromkeys(map(str, data["order"])))
        if "remove" in data:
            self._remove(kept, str(data["remove"]))
        there = {t["id"] for t in self._known(kept)}
        kept["things"] = {k: v for k, v in kept["things"].items() if k in there}
        self._keep(kept)
        self._back = [*self._back, {"room": before}][-MOST_BACK:]
        await self._tell_lights(kept, [*(data.get("things") or {})] if "room" not in data else None)
        self.changed()
        return {"made": made}

    def _keep(self, kept: Any) -> None:
        was = self.m.config.get("room")
        if kept is None:
            self.m.config.pop("room", None)
        else:
            self.m.config["room"] = kept
        try:
            self.m.save()
        except OSError as exc:
            self.m.config["room"] = was
            raise LightError("Couldn't save the room on this computer. Is its disk full?") from exc

    async def put_back(self) -> None:
        if not self._back:
            raise LightError("Nothing to put back")
        was, photos = copy.deepcopy(self._back[-1]["room"]), {r["id"]: r["photos"] for r in self._kept()["rooms"]}
        if any(photos.values()):      # its photos stay as they are now
            was = {**(was or {}), "rooms": [{**r, "photos": photos.get(r["id"], r.get("photos") or [])} for r in (was or {}).get("rooms") or self._begun()]}
        self._keep(was)
        self._back.pop()
        await self._tell_lights(self._kept(), None)
        self.changed()

    @staticmethod
    def _one(some: list[dict[str, Any]], which: Any, what: str) -> dict[str, Any]:
        found = next((x for x in some if x["id"] == which), None)
        if not found:
            raise LightError(f"There is no such {what}")
        return found

    def _add(self, kept: dict[str, Any], what: str, given: Any) -> str:
        new = {"id": uuid.uuid4().hex[:8]}
        some = {"room": kept["rooms"], "person": kept["own"], "camera": kept["own"], "group": kept["groups"], "area": kept["areas"]}.get(what)
        if some is None:
            raise LightError("Add a room, an area, a person, a camera or a group")
        if len(some) >= MOST:
            raise LightError("That's as many as there can be")
        if what == "room":
            given = given if isinstance(given, dict) else {"name": given}
            some.append({**new, "name": text(given.get("name"), "A name"), **{k: v[2] for k, v in ROOM.items()}, "about": "", "photos": []})
            self._size(kept, {**given, "id": new["id"]})
            kept["now"] = new["id"]
        elif what == "area":
            given, room = given if isinstance(given, dict) else {"name": given}, self._one(kept["rooms"], kept["now"], "room")
            w, d = AREA["w"][2], AREA["d"][2]
            some.append({**new, "room": room["id"], "name": text(given.get("name"), "A name"), **self._inside({"x": room["w"] * 0.35, "y": room["d"] * 0.55, "w": w, "d": d}, room), "look": "", "scene": ""})
            self._area(kept, {**given, "id": new["id"]})
        elif what == "group":
            some.insert(0, {**new, "name": text(given, "A name")})
        else:
            some.append({**new, "name": text(given, "A name"), "kind": what})
            kept["things"][new["id"]] = {"room": kept["now"]}
        return new["id"]

    def _size(self, kept: dict[str, Any], given: Any) -> None:
        if not isinstance(given, dict) or set(given) - {"id", "name", "about", "model", "match", *ROOM}:
            raise LightError("A room has a name, w, d and h, in metres, and about, in words")
        room = self._one(kept["rooms"], given.get("id", kept["now"]), "room")
        if "name" in given:
            room["name"] = text(given["name"], "A name")
        if "about" in given:
            if not isinstance(given["about"], str) or len(given["about"]) > MOST_WORDS:
                raise LightError(f"about is up to {MOST_WORDS} letters")
            room["about"] = given["about"].strip()
        if "model" in given:
            if not isinstance(given["model"], str) or not MODEL.fullmatch(given["model"]):
                raise LightError("model is the id of a 3D room in Studio")
            if given["model"] != room.get("model"):
                room["match"] = {}      # another room has another plan
            room["model"] = given["model"]
        if "match" in given:
            match = self._match(given["match"])
            if match != given["match"]:
                raise LightError("match is {what the plan calls it: the id of a thing, or nothing}")
            for thing in filter(None, match.values()):
                self._one(self._known(kept), thing, "thing in the room")
            if len(set(filter(None, match.values()))) < len([v for v in match.values() if v]):
                raise LightError("One thing can't be two in the plan")
            room["match"] = match
        for k, (low, high, _) in ROOM.items():
            if k in given:
                room[k] = number(given[k], low, high, {"w": "How wide", "d": "How deep", "h": "How high"}[k])

    def _area(self, kept: dict[str, Any], given: Any) -> None:
        if not isinstance(given, dict) or set(given) - {"id", "name", "room", "x", "y", "w", "d", "look", "scene"}:
            raise LightError("An area has a name, x, y, w, d, and a look or a scene")
        area = self._one(kept["areas"], given.get("id"), "area")
        if "name" in given:
            area["name"] = text(given["name"], "A name")
        if "room" in given:
            area["room"] = self._one(kept["rooms"], given["room"], "room")["id"]
        for k in ("w", "d", "x", "y"):
            if k in given:
                area[k] = number(given[k], *(AREA[k][:2] if k in AREA else (0, 40)), {"x": "x", "y": "y", "w": "How wide", "d": "How deep"}[k])
        area.update(self._inside(area, self._one(kept["rooms"], area["room"], "room")))
        if given.get("look") and given.get("scene"):
            raise LightError("An area has a look or a scene, not both")
        for k, other, there in (("look", "scene", self.m.lights.looks), ("scene", "look", self.m.scenes.scenes)):
            if k in given:
                area[k] = self._one(there, given[k], k)["id"] if given[k] else ""
                if given[k]:
                    area[other] = ""

    async def go(self, area_id: str) -> dict[str, Any]:
        """"We're at the table now": the presenter is there on the map, and the lights and the live camera follow. With a look or a scene of its own
        that is what comes; without, the lights that light it come on, and the ones that were only for the last place go off."""
        kept = self._kept()
        area, things, lights = self._one(kept["areas"], area_id, "area"), self._all(kept), self.m.lights
        who, on, off, notes = self.presenter(things, area["room"]), [], [], []
        was = self._at(who, kept["areas"])
        look = next((x for x in lights.looks if x["id"] == area["look"]), None)
        scene = next((x for x in self.m.scenes.scenes if x["id"] == area["scene"]), None)
        if scene:
            await self.m.scenes.go(scene["id"])      # first, as it may have to ask about the live camera
        elif look:
            notes += lights.use_look(look["id"])
        else:
            its = self._for(area, things, "light")
            state = {x["id"]: x["state"]["on"] for x in lights.lights}
            on = [i for i in its if not state[i]]
            off = [i for i in (self._for(was, things, "light") if was and was["id"] != area["id"] else []) if i not in its and state[i]]
            if on or off:
                lights.switch(on, off)
            if not its:
                notes.append("No light on the map lights it, so the lights stayed as they were")
        if who:
            await self.change({"things": {who["id"]: {"x": round(area["x"] + area["w"] / 2, 2), "y": round(area["y"] + area["d"] / 2, 2)}}, "now": area["room"]})
        camera, s = None, self.m.switcher
        if not scene:
            ready = {c.id: c for c in self.m.cameras if c.enabled and c.state.connected}
            seen = [i for i in self._for(area, things, "camera") if i in ready]
            if seen and s.on:
                live = s.live()
                camera = live if live and live.id in seen else ready[seen[0]]
                if camera is not live and not (s.pending and s.pending["camera_id"] == camera.id):
                    s.cut(camera_id=camera.id, source="area")
            elif not seen:
                notes.append("No camera on the map sees it")
        names = {x["id"]: x["name"] for x in lights.lights}
        return {"name": area["name"], "look": look["name"] if look else "", "scene": scene["name"] if scene else "", "on": [names[i] for i in on], "off": [names[i] for i in off],
                "live": camera.name if camera else "", "notes": notes}

    # ----- photos of it, for an AI to work out where things are ------------------------
    def _photo(self, photo_id: str) -> Path:
        return self.m.scenes.pictures / "room" / f"{photo_id}.jpg"

    def photo(self, photo_id: str) -> Path | None:
        kept = any(photo_id in r["photos"] for r in self._kept()["rooms"])
        return path if kept and (path := self._photo(photo_id)).is_file() else None

    async def add_photo(self, room_id: str, jpeg: bytes) -> str:
        """Not something that Undo on the map takes back: only the person removes a photo."""
        room, new = self._one(self._kept()["rooms"], room_id, "room"), uuid.uuid4().hex[:12]
        if not jpeg.startswith(b"\xff\xd8") or len(jpeg) > MOST_BYTES:
            raise LightError("That photo can't be used")
        if len(room["photos"]) >= MOST_PHOTOS:
            raise LightError(f"Up to {MOST_PHOTOS} photos of a room")

        def write() -> None:
            self._photo(new).parent.mkdir(parents=True, exist_ok=True)
            self._photo(new).write_bytes(jpeg)
        try:
            await asyncio.to_thread(write)
        except OSError as exc:
            raise LightError("Couldn't save the photo on this computer. Is its disk full?") from exc
        kept = self._kept()      # as it is by now
        self._one(kept["rooms"], room_id, "room")["photos"].append(new)
        self._keep(kept)
        self.changed()
        return new

    async def remove_photo(self, photo_id: str) -> None:
        """For good, and from every earlier map too."""
        path = self.photo(photo_id)
        if not path:
            raise LightError("There is no such photo")
        kept = self._kept()
        for r in kept["rooms"]:
            r["photos"] = [p for p in r["photos"] if p != photo_id]
        self._keep(kept)
        await asyncio.to_thread(path.unlink, missing_ok=True)
        self.changed()

    def _put(self, kept: dict[str, Any], thing: str, given: Any) -> None:
        known = self._one(self._known(kept), thing, "thing in the room")
        if not isinstance(given, dict) or set(given) - {*PLACE, "room", "worn", "shown", "pic", "group", "name", "point_at"}:
            raise LightError("A thing has x, y, z, yaw, tilt, spread, len, room, worn, shown, pic, group, name or point_at")
        at = kept["things"].setdefault(thing, {})
        if "name" in given:
            own = next((o for o in kept["own"] if o["id"] == thing), None)
            if not own:
                raise LightError("Change its name where it was added")
            own["name"] = text(given["name"], "A name")
        if "room" in given:
            at["room"] = self._one(kept["rooms"], given["room"], "room")["id"]
        if "worn" in given:
            if known["kind"] != "camera":
                raise LightError("Only a camera can be worn")
            if given["worn"]:
                at["worn"] = self._one([o for o in kept["own"] if o["kind"] == "person"], given["worn"], "person")["id"]
            else:
                at.pop("worn", None)
        if "shown" in given:
            if not isinstance(given["shown"], bool):
                raise LightError("shown is true or false")
            at["shown"] = given["shown"]
        if "pic" in given:
            if known["kind"] != "light" or given["pic"] not in PICTURES[:4]:
                raise LightError(f"A light is drawn as {', '.join(PICTURES[:4])}")
            at["pic"] = given["pic"]
        if "group" in given:
            at["group"] = self._one(kept["groups"], given["group"], "group")["id"]
        room = self._one(kept["rooms"], at.get("room", kept["rooms"][0]["id"]), "room")
        for f, (low, high) in PLACE.items():
            if f in given:
                at[f] = number(given[f], low, {"x": room["w"], "y": room["d"], "z": room["h"]}.get(f, high), f)
        if {"x", "y"} & set(given):      # one of them is enough to say that somebody placed it
            now = next(t for t in self._all(kept) if t["id"] == thing)
            for f in ("x", "y", "z", "yaw", "tilt") if known["kind"] != "person" else ("x", "y", "yaw"):
                at.setdefault(f, now[f])
        if "point_at" in given:
            all_ = self._all(kept)
            to, me = self._one(all_, given["point_at"], "thing in the room"), next(t for t in all_ if t["id"] == thing)
            if to is me or to["room"] != me["room"]:
                raise LightError("It can only point at something else in the same room")
            at.update(aim(me, to, EYES if to["kind"] == "person" else to["z"]))

    def _remove(self, kept: dict[str, Any], which: str) -> None:
        if any(r["id"] == which for r in kept["rooms"]):
            if len(kept["rooms"]) == 1:
                raise LightError("This is the only room")
            kept["rooms"] = [r for r in kept["rooms"] if r["id"] != which]
            kept["areas"] = [a for a in kept["areas"] if a["room"] != which]
            for thing in [k for k, v in kept["things"].items() if v.get("room") == which]:
                del kept["things"][thing]      # it still works, and waits in the first room to be placed
            kept["now"] = kept["rooms"][0]["id"] if kept["now"] == which else kept["now"]
        elif any(a["id"] == which for a in kept["areas"]):
            kept["areas"] = [a for a in kept["areas"] if a["id"] != which]
        elif any(o["id"] == which for o in kept["own"]):
            kept["own"] = [o for o in kept["own"] if o["id"] != which]
            for at in kept["things"].values():
                if at.get("worn") == which:
                    del at["worn"]
        elif any(g["id"] == which for g in kept["groups"]) and which not in {g["id"] for g in GROUPS}:
            kept["groups"] = [g for g in kept["groups"] if g["id"] != which]
            for at in kept["things"].values():
                if at.get("group") == which:
                    del at["group"]
        else:
            raise LightError("Only a room, an area, a group, or a person or camera that was added here can be removed here")

    # ----- animations go by the same places ---------------------------------------------
    async def _tell_lights(self, kept: dict[str, Any], which: list[str] | None) -> None:
        rooms, tell = {r["id"]: r for r in kept["rooms"]}, {}
        for t in self._all(kept):
            if t["kind"] not in ("light", "strip") or not t["placed"] or (which is not None and t["id"] not in which):
                continue
            r = rooms[t["room"]]
            x, z = t["x"] / r["w"], 1 - t["z"] / r["h"]
            if t["kind"] == "light":
                tell[t["id"]] = [x, z]
                continue
            old = self.m.lights.places()[t["id"]]
            half = (t["len"] / 2 / r["w"] if abs(math.sin(math.radians(t["yaw"]))) < 0.7 else 0.02) * (-1 if old[2] < old[0] else 1)      # which end is first stays
            tell[t["id"]] = [x - half, z, x + half, z]
        tell = {k: [round(min(1.0, max(0.0, v)), 4) for v in at] for k, at in tell.items()}
        if tell:
            await self.m.lights.put_places(tell)

    async def from_places(self, ids: list[str]) -> None:
        """Somebody said where lights are as seen from the front: across and up. How far from the wall stays."""
        kept, places = self._kept(), self.m.lights.places()
        for t in self._all(kept):
            if t["id"] not in ids or not t["placed"]:
                continue
            r, (x, z, *end) = self._one(kept["rooms"], t["room"], "room"), places[t["id"]]
            at = kept["things"][t["id"]]
            at.update(x=round((x + end[0]) / 2 * r["w"] if end else x * r["w"], 2), z=round((1 - ((z + end[1]) / 2 if end else z)) * r["h"], 2))
        self._keep(kept)
        self.changed()
