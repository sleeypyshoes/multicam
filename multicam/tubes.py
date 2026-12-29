"""The effects that a Bluetooth tube has of its own (Aputure's MT Pro), with the same settings as an LED strip's (wled.py), so the page, looks,
marks in a script and an AI use them alike. The light plays them itself. What it is told is in vendor/sidus/effects.py.

A light is known by what it called itself when it was added: its address begins with the maker's number for the model."""

from __future__ import annotations

from typing import Any

from . import wled
from .vendor.sidus import effects as sidus

MODELS = {b"000F5-".hex(): "MT Pro"}      # tried on a real one. Others may take other messages
OWN, SECOND, THIRD, UNDER = "Colour", "Second colour", "Third colour", "Background"
SWITCHES = ["reverse"]      # of those under More in the page


def _one(name: str, speed: str = "Speed", colours: tuple[str, ...] = (OWN,), first: tuple[str, str] = ("#0000ff", "#000000"), way: bool = False,
         flashes: bool = False) -> dict[str, Any]:
    return {"name": name, "labels": {"speed": speed} if speed else {}, "colours": list(colours), "palette": False, "sound": False,
            "way": way, "flashes": flashes, "first": list(first)}


EFFECTS = [
    _one("Solid", ""),
    # In the light's menu as System FX
    _one("Paparazzi", "How often", flashes=True), _one("Lightning", "How often", flashes=True), _one("TV"), _one("Fire"),
    _one("Faulty bulb", "How often", flashes=True), _one("Pulsing"), _one("Cop car", colours=(), flashes=True), _one("Party lights", colours=(), flashes=True),
    _one("Fireworks", "How often", colours=(), flashes=True),
    # ... and as Pixel FX, which move along the tube
    _one("Colour fade", colours=(OWN, SECOND, THIRD), way=True), _one("Colour cycle", colours=(OWN, SECOND, THIRD), way=True),
    _one("One pixel chase", colours=(OWN, UNDER), first=("#000000", "#000000"), way=True), _one("Two pixel chase", colours=(OWN, SECOND, UNDER), way=True),
    _one("Three pixel chase", colours=(OWN, SECOND, THIRD), first=("#0000ff", "#00ff00"), way=True),
    _one("Pixel fire", colours=(OWN, UNDER), first=("#ff2000", "#000000")), _one("Rainbow", colours=(), way=True)]


def model(address: str) -> str:
    """Which of these a light is, or nothing."""
    return next((name for start, name in MODELS.items() if address.startswith(start)), "")


class Tube:
    """What such a light can do, asked as a strip's controller is."""
    effects, palettes = EFFECTS, []

    @staticmethod
    def effect(name: str) -> dict[str, Any]:
        for effect in EFFECTS:
            if effect["name"].casefold() == name.strip().casefold():
                return effect
        raise wled.StripError(f"This light has no effect called {name[:40]}")

    def known(self, change: dict[str, Any], now: dict[str, Any] | None) -> dict[str, Any]:
        """As Controller.known: the name as it is here, and an effect chosen anew starts with its own settings."""
        out = {k: v for k, v in change.items() if k != "palette"}
        if isinstance(change.get("name"), str):
            effect = self.effect(change["name"])
            out["name"] = effect["name"]
            if not now or now["name"] != effect["name"]:
                given = change.get("colours")
                out = {"speed": 50, "reverse": False, **out}
                out["colours"] = [*given, *effect["first"][len(given):]] if isinstance(given, list) else list(effect["first"])
        return out or {"name": (now or wled.EFFECT)["name"]}


TUBE = Tube()


def messages(state: dict[str, Any]) -> list[bytes] | None:
    """What the light is told for the effect in ``state``. None: it has none, only its own colour."""
    effect = state.get("effect")
    if not effect or effect["name"] == "Solid":
        return None
    return sidus.messages(TUBE.effect(effect["name"])["name"], state["brightness"], effect["speed"], effect["reverse"], _look(state),
                          [_hex_look(c) for c in effect["colours"]])


def _look(state: dict[str, Any]) -> sidus.Colour:
    return sidus.Colour(hue=state["hue"], saturation=state["saturation"]) if state["mode"] == "colour" else sidus.Colour(kelvin=state["kelvin"])


def _hex_look(value: str) -> sidus.Colour | None:
    """None for black: no light."""
    rgb = [int(value[i:i + 2], 16) for i in (1, 3, 5)]
    if not any(rgb):
        return None
    hue, saturation = wled._hs(rgb)
    return sidus.Colour(hue=round(hue), saturation=round(saturation))
