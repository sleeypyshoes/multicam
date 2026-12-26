"""Which plug-ins control kit here: those a person switched on in GORILLAGEAR Studio, and agreed to as they are now.

Studio keeps them in the folder the suite shares: ``plugins/<id>/suite-app.json`` and ``kit.js``, and ``switches.json``. Its
internal/plugins/kit.go has the same rules. Nothing here trusts that they were followed.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import suite

DEVICES = ("camera", "light", "slider", "gimbal", "other")
NETWORK = ("http", "tcp", "udp")
MOST_CODE = 1 << 20
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,38}\.[a-z0-9][a-z0-9-]{0,48}")
KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
NAME = re.compile(r"[^|,\x00-\x1f]{2,40}")
UUID = re.compile(r"[0-9a-f]{4}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

NOT_ON = "Its plug-in isn't switched on. Switch it on in GORILLAGEAR Studio, under Plug-ins"
NO_RUNNER = "Plug-ins that control kit need GORILLAGEAR Studio. Install it, or open it once"


class KitError(Exception):
    """Worth showing to a person."""


@dataclass(frozen=True)
class Plugin:
    id: str
    name: str
    what: str
    device: str
    how: str                                  # http, tcp, udp, bluetooth or none
    ports: tuple[int, ...] = ()
    https: bool = False
    names: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    fields: tuple[dict[str, Any], ...] = ()
    colour: bool = False                      # a light
    kelvin: tuple[int, int] = (2700, 6500)
    folder: Path = field(default=Path(), compare=False)

    def uses(self) -> list[str]:
        """What a person agrees to, in the same words as Studio's (kit.go)."""
        out = [f"kit.{self.device}"]
        if self.how in NETWORK:
            out.append(f"reach.{'https' if self.https else self.how}:{','.join(str(p) for p in sorted(set(self.ports)))}")
        elif self.how == "bluetooth":
            out.append(f"reach.bluetooth:{','.join(sorted(self.names))}|{','.join(sorted(self.services))}")
        return out

    def all_fields(self) -> list[dict[str, Any]]:
        """What a person fills in to add one of these."""
        first = {"bluetooth": [{"key": "address", "label": "Device (use Find)", "placeholder": "Bluetooth address", "secret": False}],
                 "none": []}.get(self.how, [{"key": "address", "label": "Its address on your network", "placeholder": "192.168.1.50", "secret": False}])
        return first + [dict(f) for f in self.fields]

    def secrets(self) -> set[str]:
        return {f["key"] for f in self.fields if f["secret"]}

    def code(self) -> str:
        try:
            with open(self.folder / "kit.js", encoding="utf-8") as f:
                code = f.read(MOST_CODE + 1)
        except (OSError, ValueError) as exc:
            raise KitError(f"The plug-in {self.name} can't be read") from exc
        if len(code) > MOST_CODE:
            raise KitError(f"The plug-in {self.name} is too large")
        return code

    def shown(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "what": self.what, "device": self.device, "how": self.how, "fields": self.all_fields(),
                "colour": self.colour}


def _words(value: Any, most: int) -> str:
    return " ".join(value.split())[:most] if isinstance(value, str) else ""


def _list(value: Any, most: int, good: re.Pattern[str]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > most or not all(isinstance(v, str) and good.fullmatch(v) for v in value):
        raise ValueError("a list that isn't right")
    return tuple(value)


def parse(data: dict[str, Any], folder: Path) -> Plugin:
    """ValueError, KeyError or TypeError for one that isn't as it should be."""
    kit = data["kit"]
    how, connect = kit["connect"]["how"], kit["connect"]
    if data["type"] != "kit" or data["for"] != [suite.APP] or data.get("suite") != 1 or not ID.fullmatch(data["id"]) or data["id"] != folder.name:
        raise ValueError("not a plug-in for kit")
    if kit["device"] not in DEVICES or how not in (*NETWORK, "bluetooth", "none"):
        raise ValueError("a device or a way to reach it that isn't known")
    ports = tuple(connect.get("ports") or ())
    if (how in NETWORK) != (0 < len(ports) <= 4) or not all(type(p) is int and 0 < p < 65536 for p in ports):
        raise ValueError("ports")
    names, services = _list(connect.get("names"), 10, NAME), _list(connect.get("services"), 10, UUID)
    if (how == "bluetooth") != bool(names or services):
        raise ValueError("names or services")
    fields = []
    for f in connect.get("fields") or []:
        if not KEY.fullmatch(f["key"]) or f["key"] in ("address", "name") or len(fields) >= 6:
            raise ValueError("a field")
        fields.append({"key": f["key"], "label": _words(f["label"], 80), "placeholder": _words(f.get("placeholder"), 80), "secret": f.get("secret") is True})
    light = kit.get("light") or {}
    low, high = light["kelvin"] if kit["device"] == "light" else (2700, 6500)
    if not all(type(k) is int for k in (low, high)) or not 1000 <= low <= high <= 20000:
        raise ValueError("kelvin")
    return Plugin(id=data["id"], name=_words(data["name"], 60) or data["id"], what=_words(data.get("what"), 200), device=kit["device"], how=how,
                  ports=ports, https=how == "http" and connect.get("https") is True, names=names, services=services, fields=tuple(fields),
                  colour=light.get("colour") is True, kelvin=(low, high), folder=folder)


def switched_on() -> dict[str, Plugin]:
    """{id: Plugin} of those that are on. One that now wants more than was agreed to is off, as in Studio."""
    home = suite.shared_folder()
    switches = suite._read(home / "switches.json")
    on, allowed = switches.get("plugins"), switches.get("allowed")
    version = switches.get("version", 0)
    if not isinstance(on, dict) or not isinstance(allowed, dict) or not isinstance(version, int) or version > 1:
        return {}
    out = {}
    for name in sorted(k for k, v in on.items() if v is True and ID.fullmatch(k)):
        folder = home / "plugins" / name
        try:
            plugin = parse(suite._read(folder / "suite-app.json"), folder)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue        # a page or a pack, or one that Studio refuses too
        agreed = allowed.get(name)
        if isinstance(agreed, list) and set(plugin.uses()) <= {a for a in agreed if isinstance(a, str)}:
            out[name] = plugin
    return out


def signature() -> tuple:
    """Changes when a plug-in is added, changed, switched or removed. Cheap enough to look at every few seconds."""
    home, out = suite.shared_folder(), []
    try:
        folders = sorted(p.name for p in (home / "plugins").iterdir())
    except OSError:
        folders = []
    for path in (home / "switches.json", *(home / "plugins" / f / n for f in folders for n in ("suite-app.json", "kit.js"))):
        try:
            s = path.stat()
            out.append((str(path), s.st_mtime_ns, s.st_size))
        except OSError:
            pass
    return tuple(out)


def runner() -> list[str]:
    """Studio's program that runs a plug-in's code closed off: what to start, or KitError."""
    if chosen := os.environ.get("GORILLAGEAR_KIT_RUNNER"):       # a list in JSON: development and tests
        return list(json.loads(chosen))
    said = suite._read(suite.shared_folder() / "apps" / "hub.json").get("kit_runner")
    if not isinstance(said, list) or not said or not all(isinstance(a, str) and a for a in said) or not Path(said[0]).is_file():
        raise KitError(NO_RUNNER)
    return said
