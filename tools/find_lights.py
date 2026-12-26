"""Which SmallRig (Bluetooth Mesh) lights can this computer hear? Only listens: it connects to nothing and changes nothing.

    pip install bleak
    python tools/find_lights.py [seconds]
"""
import asyncio
import sys

from bleak import BleakScanner

READY, TAKEN = (f"0000{n}-0000-1000-8000-00805f9b34fb" for n in ("1827", "1828"))   # Mesh Provisioning and Mesh Proxy services


async def main(seconds: float) -> int:
    found = {}

    def heard(device, adv):
        services = {*adv.service_uuids, *adv.service_data}
        if services & {READY, TAKEN}:
            found[device.address] = (adv.local_name or device.name or "no name", adv.rssi, TAKEN in services)

    try:
        async with BleakScanner(heard):
            await asyncio.sleep(seconds)
    except Exception as exc:  # noqa: BLE001
        print(f"Bluetooth isn't answering on this computer: {exc}")
        return 2
    for name, rssi, taken in sorted(found.values(), key=lambda f: -f[1]):
        print(f"{name}: signal {rssi} dBm, {'belongs to an app such as SmallGoGo' if taken else 'ready to be added'}")
    if not found:
        print("No Bluetooth Mesh lights heard. Are they on, close by, and is SmallGoGo closed?")
    return 0 if found else 1


sys.exit(asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 15)))
