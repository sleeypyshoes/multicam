"""Bluetooth searches take turns (listening.py)."""
import asyncio

import bleak
import pytest

from multicam import listening

BUSY = "[org.bluez.Error.InProgress] Operation already in progress"


@pytest.fixture
def radio(monkeypatch):
    """A Bluetooth that takes one search at a time, as Linux's does."""
    state = {"on": None, "tries": 0, "wrong": ""}

    async def start(self):
        state["tries"] += 1
        if state["wrong"] or state["on"] is not None:
            raise bleak.BleakError(state["wrong"] or BUSY)
        state["on"] = self

    async def stop(self):
        state["on"] = None
    monkeypatch.setattr(bleak.BleakScanner, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(bleak.BleakScanner, "start", start)
    monkeypatch.setattr(bleak.BleakScanner, "stop", stop)
    monkeypatch.setattr(listening, "AGAIN", 0.01)
    return state


async def test_a_second_search_waits_for_the_first(radio):
    """The lights' search while the batteries are being looked for: both get theirs, one after the other."""
    order = []

    async def search(name):
        async with listening.BleakScanner():
            order.append(name)
            await asyncio.sleep(0.05)
            order.append(name)
    await asyncio.gather(search("batteries"), search("lights"))
    assert order == ["batteries", "batteries", "lights", "lights"]


async def test_it_doesnt_wait_for_ever(radio, monkeypatch):
    """A search that never ends is said to be in the way."""
    monkeypatch.setattr(listening, "PATIENCE", 0.05)
    async with listening.BleakScanner():
        with pytest.raises(bleak.BleakError, match="in progress"):
            await listening.BleakScanner().start()


async def test_bluetooth_that_is_off_is_said_at_once(radio):
    """Only a busy one is waited for."""
    radio["wrong"] = "No Bluetooth adapters found."
    with pytest.raises(bleak.BleakError, match="No Bluetooth"):
        await listening.BleakScanner().start()
    assert radio["tries"] == 1


def test_everybody_here_takes_turns():
    """Nothing in Multicam searches past this."""
    import re
    from pathlib import Path
    for path in Path(listening.__file__).parent.rglob("*.py"):
        if path.name not in ("listening.py", "__main__.py"):
            assert not re.search(r"from bleak import .*BleakScanner", path.read_text(encoding="utf-8")), path
