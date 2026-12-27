"""What does a Bluetooth device offer, such as a slider? The first step to a plug-in for it: give what this prints to your AI, with docs/kit.md.

    pip install bleak
    python tools/ask_kit.py                          # what is near
    python tools/ask_kit.py Shark                    # what the one with this in its name (or this address) offers
    python tools/ask_kit.py Shark --listen 60        # and what it says by itself for 60 seconds, while you move it by hand or on its own screen

It sends the device no commands. With a name it connects, and reads only the standard facts (maker, model, version, battery); --listen also
switches on the messages it sends by itself, until this ends. Close the device's own app on your phone first: most let only one in.
"""
import argparse
import asyncio
import sys
import time

from bleak import BleakClient, BleakScanner

STANDARD = {f"0000{n}-0000-1000-8000-00805f9b34fb": name for n, name in (
    ("2a00", "Name"), ("2a19", "Battery"), ("2a24", "Model"), ("2a26", "Firmware"), ("2a27", "Hardware"), ("2a28", "Software"), ("2a29", "Maker"))}

UPDATES = "fe59"        # where new firmware goes in, on many devices. Never touched


def short(uuid: str) -> str:
    return uuid[4:8] if uuid.startswith("0000") and uuid.endswith("-0000-1000-8000-00805f9b34fb") else uuid


async def near(seconds: float) -> list:
    found = await BleakScanner.discover(timeout=seconds, return_adv=True)
    return sorted(((d, a, a.local_name or d.name or "") for d, a in found.values()), key=lambda f: -f[1].rssi)


async def ask(device, seconds: float) -> None:
    async with BleakClient(device, timeout=20) as client:
        print("\nIt offers:")
        talks = []
        for service in client.services:
            print(f"  service {short(service.uuid)}")
            for c in service.characteristics:
                says = ""
                if c.uuid in STANDARD and "read" in c.properties:
                    try:
                        value = bytes(await client.read_gatt_char(c))
                        says = f"  {STANDARD[c.uuid]}: " + (f"{value[0]}%" if short(c.uuid) == "2a19" and value else value.decode("utf-8", "replace").strip("\0"))
                    except Exception as exc:  # noqa: BLE001
                        says = f"  {STANDARD[c.uuid]}: it wouldn't say ({exc})"
                print(f"    {short(c.uuid)}  {', '.join(c.properties)}{says}")
                if {"notify", "indicate"} & set(c.properties) and short(service.uuid) != UPDATES:
                    talks.append(c)
        if not seconds:
            return
        print(f"\nListening for {seconds:.0f} seconds. Move it by hand, or on its own screen, and note what you did and when:")
        began, last = time.monotonic(), {}

        def heard(c, data) -> None:
            if last.get(c.uuid) != bytes(data):      # only what is new: many say the same several times a second
                last[c.uuid] = bytes(data)
                print(f"  {time.monotonic() - began:6.2f}s  {short(c.uuid)}  {bytes(data).hex(' ')}", flush=True)

        for c in talks:
            try:
                await client.start_notify(c, heard)
            except Exception as exc:  # noqa: BLE001
                print(f"  {short(c.uuid)} can't be listened to: {exc}")
        await asyncio.sleep(seconds)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("name", nargs="?", default="", help="part of its name, or its address")
    ap.add_argument("--listen", type=float, default=0, metavar="SECONDS")
    args = ap.parse_args()
    try:
        found = await near(10)
    except Exception as exc:  # noqa: BLE001
        print(f"Bluetooth isn't answering on this computer: {exc}")
        return 2
    want = args.name.lower()
    fits = [f for f in found if want and (want in f[2].lower() or want == f[0].address.lower())]
    for device, adv, name in fits or found:
        extra = "".join(f", maker {n:04x}: {bytes(d).hex()}" for n, d in adv.manufacturer_data.items())
        print(f"{name or 'no name'}  {device.address}  {adv.rssi} dBm  services {', '.join(map(short, adv.service_uuids)) or 'not said'}{extra}")
    if not want:
        return 0
    if len(fits) != 1:
        print("\nNothing with that name is near. Is it on, and is its own app closed?" if not fits else "\nMore than one fits. Run it again with the address.")
        return 1
    try:
        await ask(fits[0][0], args.listen)
    except Exception as exc:  # noqa: BLE001
        print(f"It didn't let this computer in: {exc}. Is its own app closed?")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
