"""Try the effects of one Bluetooth tube, away from Multicam: it is added with keys of its own, plays each effect, and is freed again.

    python tools/try_tube.py UID FOLDER [effect ...]

UID: the BT UID in the light's own menu. It has to be free. FOLDER: an empty one, for the keys. Never one that Multicam uses."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from multicam import tubes  # noqa: E402
from multicam.lights import START, Lights  # noqa: E402

SECONDS = 7


def say(*words: object) -> None:
    print(time.strftime("%H:%M:%S"), *words, flush=True)


async def main(uid: str, folder: Path, names: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        sys.exit("That folder isn't empty")
    lights = Lights(folder, lambda message: None)
    found: list[dict] = []
    for _ in range(5):      # just after a reset it can take a while to be heard
        found = found or [f for f in await lights.find() if f.get("uid") == uid.upper() and f["free"]]
    if not found:
        sys.exit("That light isn't here, or it isn't free")
    light = await lights.add(found[0]["key"], "Tube", "colour")
    say("added", light["kind"], light["kelvin"])
    driver = lights.driver()
    try:
        for name in names or [e["name"] for e in tubes.EFFECTS[1:]]:
            colour = {"mode": "white", "kelvin": 3200} if name in ("Fire", "TV", "Faulty bulb", "Lightning", "Paparazzi") else {"mode": "colour", "hue": 280, "saturation": 100}
            lights.set(light["id"], {"on": True, "brightness": 30, **colour, "effect": {"name": name}})
            say("PLAYS", name)
            await asyncio.sleep(SECONDS)
            heard: list[str] = []

            def hear(access: bytes) -> dict | None:
                heard.append(access.hex())
                return driver.sidus.read(access)
            try:
                said = await driver.client.read_payload(light["address"], driver.sidus.ask(), hear, timeout_s=2, close_on_timeout=False)
            except Exception as exc:  # noqa: BLE001
                said = repr(exc)
            say("  it says", said, heard)
            lights.set(light["id"], {**START, "brightness": 20, "effect": {"name": "Solid"}})
            await asyncio.sleep(2)
            say("  then plain:", await driver.read(light["address"]))
    finally:
        lights.set(light["id"], {"on": False})
        await asyncio.sleep(2)
        await lights.remove(light["id"])
        say("freed")
        await lights.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(main(sys.argv[1], Path(sys.argv[2]), sys.argv[3:]))
