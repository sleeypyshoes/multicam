"""SmallRig's V-lock batteries with Bluetooth: how full each one is, on a light, a camera or the shelf, and a warning when one gets low.

Only reads. The level is the standard Battery Level (one byte, percent), which a battery gives without pairing; it isn't in what it broadcasts,
so each one is connected to for a moment every few minutes, and SmallRig's own app can still have it the rest of the time. Seen on two
SmallRig-X99, 25 December 2026. They also have a locked value (ffe5): left alone.

One file beside the config, batteries.json: the address and name of each battery. Used through lights.py, which tells the screens.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

SERVICE, LEVEL, TEMPERATURE = (f"0000{n}-0000-1000-8000-00805f9b34fb" for n in ("ffe0", "2a19", "2a6e"))
MOST = 20
LISTEN = 6.0           # seconds
CONNECT = 15.0
EVERY = 300.0          # seconds between two readings
LOW = 15               # percent, as for a camera's battery


class Radio:
    """The real Bluetooth."""

    async def scan(self) -> dict[str, tuple[Any, str]]:
        """{address: (what to connect to, its name)} of the SmallRig batteries that are on and near."""
        from bleak import BleakScanner

        found: dict[str, tuple[Any, str]] = {}

        def heard(device: Any, adv: Any) -> None:
            name = adv.local_name or device.name or ""
            if name.startswith("SmallRig") and SERVICE in adv.service_uuids:
                found[device.address] = (device, name)
        async with BleakScanner(heard):
            await asyncio.sleep(LISTEN)
        return found

    async def read(self, device: Any) -> tuple[int, float | None]:
        """(percent, degrees)"""
        from bleak import BleakClient

        async with BleakClient(device, timeout=CONNECT) as client:
            level = bytes(await client.read_gatt_char(LEVEL))
            try:
                raw = bytes(await client.read_gatt_char(TEMPERATURE))
            except Exception as exc:  # noqa: BLE001 - the level is what matters
                log.info("a battery doesn't say how warm it is: %s", exc)
                raw = b""
        if len(level) != 1 or level[0] > 100:
            raise ValueError(f"not a level: {level.hex()}")
        return level[0], round(int.from_bytes(raw, "little", signed=True) / 100, 1) if len(raw) == 2 else None


class PretendRadio:
    def __init__(self) -> None:
        self.around = {"pretend-battery-1": (92, 25.9), "pretend-battery-2": (12, 27.8)}

    async def scan(self) -> dict[str, tuple[Any, str]]:
        return {address: (address, "Pretend battery") for address in self.around}

    async def read(self, device: Any) -> tuple[int, float | None]:
        return self.around[device]


class Batteries:
    """``folder``: where the file is kept. None: a demo. ``changed``: tells the screens."""

    def __init__(self, folder: Path | None, changed: Callable[[], None], radio: Any = None) -> None:
        self.file = folder / "batteries.json" if folder else None
        self.radio = radio or (Radio() if folder else PretendRadio())
        self.all: list[dict[str, str]] = []
        self._changed = changed
        self._said: dict[str, dict[str, Any]] = {}        # id -> its last reading
        self._missed: set[str] = set()                    # not heard, or didn't answer, the last time
        self.moving: Callable[[], bool] = lambda: False   # a slider or gimbal: listening now would hold up what it is told
        self._busy = asyncio.Lock()
        self._watch: asyncio.Task | None = None
        self.read_again()

    def read_again(self) -> None:
        self.all = []
        if self.file:
            try:
                for b in json.loads(self.file.read_text(encoding="utf-8")):
                    self.all.append({k: str(b[k]) for k in ("id", "address", "name")})
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.error("the batteries in %s can't be read: %r", self.file, exc)

    def to_list(self) -> list[dict[str, Any]]:
        out = []
        for b in self.all:
            said, missed = self._said.get(b["id"]), b["id"] in self._missed
            out.append({"id": b["id"], "name": b["name"], "percent": None, "celsius": None, "at": None, **(said or {}),
                        # an old level says nothing about now: it may have been charged since, or put away empty
                        "low": bool(said and not missed and said["percent"] <= LOW), "missed": missed})
        return out

    def get(self, battery_id: str) -> dict[str, str]:
        for b in self.all:
            if b["id"] == battery_id:
                return b
        raise KeyError(battery_id)

    async def save(self) -> None:
        if self.file:
            from .vendor.meshlight.state_file import atomic_write

            await asyncio.to_thread(atomic_write, self.file, json.dumps(self.all, indent=2))
        self._changed()

    async def find(self) -> int:
        """Keeps every battery that is near, and reads them all. How many are new."""
        async with self._busy:
            near = await self.radio.scan()
            new = [address for address in sorted(near) if address not in {b["address"] for b in self.all}][:MOST - len(self.all)]
            for address in new:
                taken = {b["name"] for b in self.all}
                name = next(n for i in range(1, MOST + 1) if (n := f"Battery {i}") not in taken)
                self.all.append({"id": uuid.uuid4().hex[:8], "address": address, "name": name})
            if new:
                await self.save()
            await self._read(near)
        self.watch(EVERY)
        return len(new)

    async def check(self) -> None:
        if not self.all or self._busy.locked():
            return
        async with self._busy:
            try:
                near = await self.radio.scan()
            except Exception as exc:  # noqa: BLE001 - no Bluetooth now: what was read last stays, marked as missed
                log.info("listening for batteries: %s", exc)
                near = {}
            await self._read(near)

    async def _read(self, near: dict[str, tuple[Any, str]]) -> None:
        for b in list(self.all):
            try:
                if b["address"] not in near:
                    raise LookupError("not heard")
                percent, celsius = await self.radio.read(near[b["address"]][0])
                self._said[b["id"]] = {"percent": percent, "celsius": celsius, "at": time.time()}
                self._missed.discard(b["id"])
            except Exception as exc:  # noqa: BLE001 - one battery must not keep the others from being read
                log.info("%s: %s", b["name"], exc)
                self._missed.add(b["id"])
            self._changed()

    def watch(self, first: float = 0.0) -> None:
        """Reads them now and then from here on, so that a low one is noticed with the page closed."""
        if self.all and self._watch is None:
            self._watch = asyncio.get_running_loop().create_task(self._again(first), name="batteries")

    async def _again(self, first: float) -> None:
        await asyncio.sleep(first)
        while True:
            while self.moving():
                await asyncio.sleep(1)
            await self.check()
            await asyncio.sleep(EVERY)

    async def remove(self, battery_id: str) -> None:
        self.all.remove(self.get(battery_id))
        self._said.pop(battery_id, None)
        self._missed.discard(battery_id)
        await self.save()

    async def close(self) -> None:
        watch, self._watch = self._watch, None
        if watch:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
