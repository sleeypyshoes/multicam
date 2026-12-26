"""What do the lights in Multicam answer, byte for byte? For adding a kind of light whose answers aren't understood yet.

    python tools/ask_lights.py FOLDER [--try]

FOLDER holds lights-mesh.json. Stop Multicam first: only one program at a time may use those keys. ``--try`` also switches each light
on at 20 %, white, asks again, and switches it off. The keys themselves are never shown.
"""
import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from multicam.lights import MeshLights  # noqa: E402

WHITE = {"on": True, "mode": "white", "kelvin": 4300, "brightness": 20}


async def ask(client, address: str) -> None:
    for what, read in (("status", client.read_status), ("version", client.read_version), ("battery", client.read_capacity)):
        for attempt in (1, 2):
            try:
                print(f"  {what} {attempt}: {await read(address, timeout_s=4.0, close_on_timeout=False)}", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"  {what} {attempt}: not understood: {exc}", flush=True)


async def main(folder: Path, try_it: bool) -> None:
    keys = folder / "lights-mesh.json"
    if not keys.is_file():
        sys.exit(f"There is no {keys}")
    driver = MeshLights(keys)
    try:
        await driver.client.connect()
        for node in driver.client.list_nodes():
            print(f"{node['name']} ({node['uuid']}, 0x{node['vendor_element_address']:04x})", flush=True)
            await ask(driver.client, node["uuid"])
            if try_it:
                print("  switched on", flush=True)
                await driver.send(node["uuid"], WHITE, True)
                await asyncio.sleep(1)
                await ask(driver.client, node["uuid"])
                await driver.send(node["uuid"], {**WHITE, "on": False}, False)
    finally:
        await driver.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--try", dest="try_it", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="  %(message)s", stream=sys.stdout)
    logging.getLogger("mesh_light.mesh").setLevel(logging.DEBUG)
    asyncio.run(main(args.folder, args.try_it))
