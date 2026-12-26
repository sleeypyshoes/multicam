"""tools/ask_kit.py must never send a device anything: it may only read the standard facts and listen."""

import asyncio
from types import SimpleNamespace as S

import pytest

pytest.importorskip("bleak")
from tools import ask_kit  # noqa: E402

FULL = "0000{}-0000-1000-8000-00805f9b34fb"


class Client:
    done: list = []

    def __init__(self, device, timeout):
        def c(n, *properties):
            return S(uuid=FULL.format(n), properties=properties)
        self.services = [S(uuid=FULL.format("ffe5"), characteristics=[c("ffe9", "read", "write"), c("ffe4", "notify")]),
                         S(uuid=FULL.format("180f"), characteristics=[c("2a19", "read")])]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def read_gatt_char(self, c):
        self.done.append(("read", ask_kit.short(c.uuid)))
        return b"\x47"

    async def start_notify(self, c, heard):
        self.done.append(("listen", ask_kit.short(c.uuid)))
        for data in (b"\x01\x02", b"\x01\x02", b"\x03"):
            heard(c, data)

    def __getattr__(self, name):
        raise AssertionError(f"it used {name}")


def test_only_reads_and_listens(monkeypatch, capsys):
    monkeypatch.setattr(ask_kit, "BleakClient", Client)
    Client.done = []
    asyncio.run(ask_kit.ask("slider", 0.01))
    said = capsys.readouterr().out
    assert Client.done == [("read", "2a19"), ("listen", "ffe4")]      # not the unknown one that can be read
    assert "Battery: 71%" in said and said.count("01 02") == 1 and "ffe9  read, write" in said
