"""Listening over Bluetooth, one at a time.

Linux lets a program search for devices once at a time, and tells a second search "Operation already in progress". The lights, the
batteries, a DJI camera and plug-ins each search by themselves, so one that comes second waits for its turn here instead of failing.
"""
from __future__ import annotations

import asyncio
import logging

import bleak

log = logging.getLogger(__name__)

PATIENCE = 45.0        # seconds: longer than anybody here listens
AGAIN = 0.5


def busy(error: Exception) -> bool:
    return "inprogress" in str(error).replace(" ", "").lower()


class BleakScanner(bleak.BleakScanner):
    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        until, waited = loop.time() + PATIENCE, False
        while True:
            try:
                return await super().start()
            except Exception as error:
                if not busy(error) or loop.time() >= until:
                    raise
                if not waited:
                    waited = True
                    log.info("Bluetooth is searching for something else: waiting for a turn")
            await asyncio.sleep(AGAIN)
