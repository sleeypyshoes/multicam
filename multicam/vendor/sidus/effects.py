"""What a light with effects of its own is told to play one: messages of the same 10 bytes as in protocol.py, of kind 0x22 for the effects of the
whole light and 0x21 for those that move along it. Where each setting goes in a message comes from the projects in NOTICE.md; how our 0 to 100 becomes
a light's own number is ours."""

from __future__ import annotations

from dataclasses import dataclass

from .protocol import _message, _within

WHOLE, ALONG = 0xA2, 0xA1      # 0x22 and 0x21, with the bit that says it is a command
NEUTRAL = 100                  # neither green nor magenta
MIDDLE = 5600 // 50            # the white that a colour is mixed with
STARTS, STAGED = 1, 3          # an effect of the whole light: play, and "more comes"
RUNS, MORE = 2, 3              # ... and one along the light

NUMBERS = {"Paparazzi": 0, "Party lights": 10, "Fireworks": 11, "Lightning": 12, "TV": 13, "Fire": 14, "Faulty bulb": 15, "Pulsing": 16, "Cop car": 17}
MOVING = {"Colour fade": 0, "Colour cycle": 1, "One pixel chase": 2, "Two pixel chase": 3, "Three pixel chase": 4, "Pixel fire": 5, "Rainbow": 7}
RED_AND_BLUE = 2


@dataclass(frozen=True)
class Colour:
    """A white by its ``kelvin``, or else a colour."""
    kelvin: int = 0
    hue: int = 0
    saturation: int = 0


def _put(*fields: tuple[float, int, int]) -> int:
    """(value, first bit, how many bits) each."""
    out = 0
    for value, start, width in fields:
        out |= _within(value, 0, (1 << width) - 1) << start
    return out


def _one(c: Colour, mode: int, first: int, middle: int) -> int:
    """One colour. ``mode``, ``first`` and ``middle``: the bits where the kind, the kelvin or hue, and the middle white begin."""
    if c.kelvin:
        return _put((0, mode, 2), (c.kelvin // 50, first, 9), (NEUTRAL, first - 8, 8))
    return _put((1, mode, 2), (c.hue, first, 9), (c.saturation, first - 7, 7), (MIDDLE, middle, 9))


def _between(c: Colour, low: float, high: float) -> int:
    """From one white or hue to another, for a fire or a TV."""
    if c.kelvin:
        return _put((0, 58, 3), (min(10000, c.kelvin * high) // 50, 49, 9), (max(2000, c.kelvin * low) // 50, 40, 9), (NEUTRAL, 32, 8))
    return _put((1, 58, 3), (min(360, c.hue + 20), 49, 9), (max(0, c.hue - 20), 40, 9), (c.saturation, 33, 7), (MIDDLE, 24, 9))


def messages(name: str, percent: float, speed: float, reverse: bool, own: Colour, others: list[Colour | None]) -> list[bytes]:
    """``others``: the second and the third colour, None for no light. In the order to send them."""
    bright = percent * 10
    return _whole(name, bright, speed, own) if name in NUMBERS else _along(name, bright, speed, reverse, own, others)


def _whole(name: str, bright: float, speed: float, own: Colour) -> list[bytes]:
    def say(fields: int, state: int = STARTS) -> bytes:
        return _message(WHOLE, fields | state << 62 | NUMBERS[name] << 64)
    longest = 5 + 200 * (1 - speed / 100) ** 2       # the pause between two, in tenths of a second
    often = 1 + 99 * (speed / 100) ** 2              # tenths of a time a second
    pauses = _put((longest, 42, 9), (longest / 3, 33, 9))
    colour = 1 << 61 | _one(own, 58, 49, 33)
    if name in ("Paparazzi", "Lightning", "Faulty bulb"):
        return [say(_put((bright, 51, 10)) | pauses, STAGED), say(colour)]
    if name == "TV":
        return [say(_put((bright, 51, 10)) | pauses, STAGED), say(1 << 61 | _between(own, 0.6, 1.5))]
    if name == "Fire":
        return [say(_put((bright, 51, 10), (often, 43, 8)), STAGED), say(1 << 61 | _between(own, 0.6, 1.0))]
    if name == "Pulsing":
        return [say(_put((bright, 52, 10), (often, 44, 8)) | _one(own, 41, 32, 16))]
    if name == "Cop car":
        return [say(_put((bright, 52, 10), (1 + speed * 0.09, 48, 4), (RED_AND_BLUE, 45, 3)))]
    if name == "Party lights":
        return [say(_put((bright, 52, 10), (100, 42, 10), (1 + speed * 0.09, 36, 6)))]
    return [say(_put((bright, 52, 10), (longest, 43, 9), (longest / 3, 34, 9)))]      # Fireworks


def _along(name: str, bright: float, speed: float, reverse: bool, own: Colour, others: list[Colour | None]) -> list[bytes]:
    def say(fields: int, state: int = RUNS) -> bytes:
        return _message(ALONG, fields | state << 62 | MOVING[name] << 64)

    def colours(them: list[Colour | None]) -> list[bytes]:
        return [say(1 << 60 | _put((n, 56, 4), (bright, 46, 10)) | (_one(c, 44, 35, 19) if c else 2 << 44), MORE) for n, c in enumerate(them)]
    along = 1 + 639 * (speed / 100) ** 2             # centimetres a second
    second, third = others
    way = 0 if reverse else 1
    if name == "Rainbow":
        return [say(_put((bright, 52, 10), (1 - way, 49, 3), (along, 39, 10)))]
    if name == "Pixel fire":
        fire = 1 << 60 | _put((bright, 50, 10), (bright / 3, 40, 10)) | _one(own, 38, 29, 13)
        under = 2 << 60 | _put((bright / 3, 50, 10)) | (_one(second, 48, 39, 23) if second else 2 << 48)
        return [say(fire, MORE), say(under, MORE), say(_put((1 + 99 * (speed / 100) ** 2, 50, 10)))]
    if name in ("Colour fade", "Colour cycle"):
        them = [own, *(c for c in (second, third) if c)]
        if len(them) == 1:
            them.append(None)      # it needs two
        last = _put((len(them), 56, 4), (way, 52, 4))
        last |= _put((along, 42, 10)) if name == "Colour fade" else _put((100 - speed * 0.99, 42, 10))      # a cycle has tenths of a second for each
        return [*colours(them), say(last)]
    them = {"One pixel chase": [second, own], "Two pixel chase": [third, own, second], "Three pixel chase": [None, own, second, third]}[name]
    return [*colours(them), say(_put((way, 56, 2), (1, 53, 3), (along, 43, 10)))]
