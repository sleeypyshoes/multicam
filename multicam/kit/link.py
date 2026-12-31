"""The way from a plug-in to its one device. Whatever the plug-in asks for, only that device is ever reached: the address a person
typed, on their own network and at the ports they agreed to, or the Bluetooth device they picked. Never the internet, never this computer.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from typing import Any, Awaitable, Callable

import aiohttp
from yarl import URL

from ..addresses import own_addresses
from .plugins import KitError, Plugin

log = logging.getLogger(__name__)

MOST = 1 << 20                 # bytes in one message or answer
CONNECT = 6.0                  # seconds
HEAR = 6.0                     # ... of listening for Bluetooth devices
HEAR_ITS_OWN = 25.0            # ... for one that was added: it ends as soon as that is heard, and a faint one may be heard once in 10 seconds
OWN_NETWORK = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")]
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
NOT_THEIRS = ("host", "content-length", "transfer-encoding", "connection", "upgrade", "expect")      # headers that are Multicam's to set
AWAY = "Not reached. Is it switched on, and on the same network as this computer?"
AWAY_BLUETOOTH = "Not reached. Is it switched on and close by, and is its own app closed on your phone?"
NEEDS = "Bluetooth needs one extra part (bleak). For a copy run with Python: pip install bleak"
NO_BLUETOOTH = "Bluetooth isn't answering. Check that this computer has Bluetooth and that it is turned on"

Heard = Callable[[str, bytes], None]      # what the device sent by itself: (which characteristic or "", bytes)


async def find_address(host: str, here_too: bool = False) -> str:
    """The IP address of a device on the person's own network. KitError for any other. ``here_too``: tests, whose devices are on this computer."""
    host = host.strip()
    if not host:
        raise KitError("Type in its address first")
    if not re.fullmatch(r"[A-Za-z0-9.:_%-]{1,253}", host):
        raise KitError("That isn't an address. It looks like 192.168.1.50, with nothing in front or behind")
    try:
        found = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM), CONNECT)
    except (OSError, UnicodeError, asyncio.TimeoutError) as exc:
        raise KitError(f"{host} can't be found on this network") from exc
    addresses = sorted({f[4][0] for f in found}, key=lambda a: ":" in a)      # IPv4 first
    own = set(await asyncio.to_thread(own_addresses))
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if here_too and ip.is_loopback:
            return address
        if any(ip in net for net in OWN_NETWORK if net.version == ip.version):
            if str(ip) in own or await asyncio.to_thread(_mine, address):
                raise KitError("That is this computer. Type in the address of the device itself")
            return address
    raise KitError("That isn't on your own network. A plug-in can only reach a device there, never the internet")


def _mine(address: str) -> bool:
    """Whether it is one of this computer's own addresses: only those can be listened on."""
    try:
        family, kind, proto, _, where = socket.getaddrinfo(address, 0, type=socket.SOCK_DGRAM)[0]
        with socket.socket(family, kind, proto) as s:
            s.bind(where)
        return True
    except OSError:
        return False


class Link:
    """None at all: a plug-in that isn't connected to anything."""

    def __init__(self, plugin: Plugin, address: str, heard: Heard, lost: Callable[[str], None], here_too: bool = False) -> None:
        self.plugin, self.address, self.heard, self.lost, self.here_too = plugin, address, heard, lost, here_too

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def ask(self, what: str, m: dict[str, Any]) -> dict[str, Any]:
        """Does one thing with the device. ``m`` is the plug-in's own message, so nothing in it is taken for granted."""
        do: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = getattr(self, f"do_{what}", None) if what in (
            "http", "send", "read", "write", "subscribe") else None
        if do is None:
            how = {"none": "isn't connected to anything"}.get(self.plugin.how, f"reaches its device by {self.plugin.how}")
            raise KitError(f"This plug-in {how}, so it can't use link.{what}")
        return await do(m)


class Http(Link):
    ip = ""

    async def open(self) -> None:
        self.ip = await find_address(self.address, self.here_too)
        # The certificate of a device at home can't be checked: it has no name that anyone could vouch for
        self.http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), connector=aiohttp.TCPConnector(ssl=False, limit=8), auto_decompress=True)

    async def close(self) -> None:
        if self.ip:
            await self.http.close()

    def url(self, path: Any, port: Any) -> URL:
        port = port or self.plugin.ports[0]
        if port not in self.plugin.ports:
            raise KitError(f"It may not use port {port}. Its manifest lists {', '.join(str(p) for p in self.plugin.ports)}")
        if not isinstance(path, str) or not re.fullmatch(r"/[\x21-\x7e]{0,1999}", path):
            raise KitError("A path starts with / and has no spaces in it")
        ip = f"[{self.ip}]" if ":" in self.ip else self.ip
        url = URL(f"{'https' if self.plugin.https else 'http'}://{ip}:{port}{path.split('#')[0]}", encoded=True)
        if url.port != port or url.user or url.raw_host != self.ip:
            raise KitError("That path can't be used")
        return url

    def headers(self, given: Any) -> dict[str, str]:
        given = given if isinstance(given, dict) else {}
        return {**{k: v for k, v in given.items() if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9-]{1,80}", k)
                                                  and k.lower() not in NOT_THEIRS and re.fullmatch(r"[^\x00-\x08\x0a-\x1f\x7f]{0,2000}", v)}}

    async def do_http(self, m: dict[str, Any]) -> dict[str, Any]:
        method = m.get("method")
        if method not in METHODS:
            raise KitError(f"There is no {method} in http")
        try:
            url = self.url(m.get("path"), m.get("port"))
            host = self.address.strip() if ":" not in self.address else url.raw_host
            headers = {"Host": host if url.is_default_port() else f"{host}:{url.port}", **self.headers(m.get("headers"))}
            async with self.http.request(method, url, headers=headers, data=m["body"] or None,
                                         allow_redirects=False, timeout=aiohttp.ClientTimeout(total=min(30.0, max(0.5, float(m.get("timeout") or 5))))) as r:
                body = bytearray()
                async for part in r.content.iter_chunked(65536):
                    body += part
                    if len(body) > MOST:
                        raise KitError("Its answer is longer than 1 MB")
                return {"status": r.status, "headers": {k.lower(): v for k, v in r.headers.items()}, "body": bytes(body)}
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as exc:
            log.info("kit %s: %s", self.plugin.id, exc or type(exc).__name__)
            raise KitError(AWAY) from exc


class Tcp(Link):
    writer: asyncio.StreamWriter | None = None
    reading: asyncio.Task | None = None

    async def open(self) -> None:
        ip = await find_address(self.address, self.here_too)
        try:
            reader, self.writer = await asyncio.wait_for(asyncio.open_connection(ip, self.plugin.ports[0]), CONNECT)
        except (OSError, asyncio.TimeoutError) as exc:
            raise KitError(AWAY) from exc
        self.reading = asyncio.create_task(self._read(reader))

    async def _read(self, reader: asyncio.StreamReader) -> None:
        try:
            while data := await reader.read(65536):
                self.heard("", data)
        except OSError:
            pass
        self.lost("The connection to it was closed")

    async def close(self) -> None:
        if self.reading:
            self.reading.cancel()
        if self.writer:
            self.writer.close()

    async def do_send(self, m: dict[str, Any]) -> dict[str, Any]:
        assert self.writer
        try:
            self.writer.write(m["body"])
            await asyncio.wait_for(self.writer.drain(), CONNECT)
        except (OSError, asyncio.TimeoutError) as exc:
            raise KitError(AWAY) from exc
        return {}


class Udp(Link, asyncio.DatagramProtocol):
    """Connected, so nothing is heard but its own device."""

    transport: asyncio.DatagramTransport | None = None

    async def open(self) -> None:
        ip = await find_address(self.address, self.here_too)
        try:
            self.transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, remote_addr=(ip, self.plugin.ports[0]))
        except OSError as exc:
            raise KitError(AWAY) from exc

    def connection_made(self, transport: Any) -> None:
        pass

    def connection_lost(self, exc: Exception | None) -> None:
        pass

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self.heard("", data)

    def error_received(self, exc: Exception) -> None:
        log.info("kit %s: %s", self.plugin.id, exc)

    async def close(self) -> None:
        if self.transport:
            self.transport.close()

    async def do_send(self, m: dict[str, Any]) -> dict[str, Any]:
        assert self.transport
        if len(m["body"]) > 65000:
            raise KitError("That is too long for one udp message")
        self.transport.sendto(m["body"])
        return {}


def full(uuid: Any) -> str:
    """A Bluetooth id in its long form."""
    uuid = uuid.lower() if isinstance(uuid, str) else ""
    if re.fullmatch(r"[0-9a-f]{4}", uuid):
        return f"0000{uuid}-0000-1000-8000-00805f9b34fb"
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", uuid):
        raise KitError("A characteristic is named by its id, such as 2a19 or a full one")
    return uuid


class Radio:
    """The computer's Bluetooth. The tests bring their own."""

    async def scan(self, seconds: float, until: str = "") -> dict[str, tuple[Any, str, list[str], int]]:
        """{address: (what to connect to, its name, the services it says it has, how strong)}. Stops early once ``until`` is heard with a name."""
        try:
            from ..listening import BleakScanner
        except ImportError as exc:
            raise KitError(NEEDS) from exc
        found: dict[str, tuple[Any, str, list[str], int]] = {}
        there = asyncio.Event()

        def heard(device: Any, adv: Any) -> None:
            before = found.get(device.address)
            name = adv.local_name or device.name or (before[1] if before else "")
            found[device.address] = (device, name, sorted({*adv.service_uuids, *(before[2] if before else ())}), adv.rssi)
            if device.address == until and name:
                there.set()
        try:
            async with BleakScanner(heard):
                try:
                    await asyncio.wait_for(there.wait(), seconds)
                except asyncio.TimeoutError:
                    pass
        except Exception as exc:
            log.warning("listening for kit: %s", exc)
            raise KitError(NO_BLUETOOTH) from exc
        return found

    def client(self, device: Any, gone: Callable[[Any], None]) -> Any:
        from bleak import BleakClient

        return BleakClient(device, disconnected_callback=gone, timeout=15.0)


def may_have(plugin: Plugin, name: str, services: list[str]) -> bool:
    """Whether it is the kind of device that this plug-in was agreed to have."""
    return any(name.startswith(n) for n in plugin.names) or bool({full(s) for s in plugin.services} & {s.lower() for s in services})


class Bluetooth(Link):
    client: Any = None
    radio: Any = None
    moving: Callable[[], bool] = staticmethod(lambda: False)      # whether any kit moves now

    async def _look(self, radio: Any) -> dict[str, tuple[Any, str, list[str], int]]:
        """Listens for it, but never while something moves: it can hold up messages to the others, and so a stop too."""
        while True:
            while self.moving():
                await asyncio.sleep(0.2)
            looking = asyncio.create_task(radio.scan(HEAR_ITS_OWN, self.address))
            try:
                while not (await asyncio.wait({looking}, timeout=0.05))[0]:
                    if self.moving():
                        break
                else:
                    return looking.result()
            finally:
                if not looking.done():
                    looking.cancel()
                    await asyncio.gather(looking, return_exceptions=True)

    async def open(self) -> None:
        radio = self.radio or Radio()
        found = (await self._look(radio)).get(self.address)
        if found is None or not (found[1] or found[2]):      # it says who it is in another message, which wasn't heard
            raise KitError(AWAY_BLUETOOTH)
        if not may_have(self.plugin, found[1], found[2]):
            raise KitError("That isn't a device this plug-in may have")
        client = radio.client(found[0], lambda _client: self.lost("It went out of reach"))
        try:
            await client.connect()
        except Exception as exc:
            log.info("kit %s: %s", self.plugin.id, exc)
            raise KitError(AWAY_BLUETOOTH) from exc
        self.client = client

    async def close(self) -> None:
        client, self.client = self.client, None
        if client:
            try:
                await asyncio.wait_for(client.disconnect(), 5)
            except Exception as exc:  # noqa: BLE001
                log.info("kit %s: letting go: %s", self.plugin.id, exc)

    async def _with(self, do: Callable[[Any], Awaitable[Any]]) -> Any:
        if not self.client:
            raise KitError(AWAY_BLUETOOTH)
        try:
            return await asyncio.wait_for(do(self.client), 10)
        except Exception as exc:
            log.info("kit %s: %s", self.plugin.id, exc or type(exc).__name__)
            raise KitError(f"The device refused that, or didn't answer ({str(exc)[:120] or type(exc).__name__})") from exc

    async def do_read(self, m: dict[str, Any]) -> dict[str, Any]:
        char = full(m.get("char"))
        return {"body": bytes(await self._with(lambda c: c.read_gatt_char(char)))}

    async def do_write(self, m: dict[str, Any]) -> dict[str, Any]:
        char = full(m.get("char"))
        await self._with(lambda c: c.write_gatt_char(char, m["body"], response=m.get("answer") is not False))
        return {}

    async def do_subscribe(self, m: dict[str, Any]) -> dict[str, Any]:
        asked = str(m.get("char"))
        char = full(asked)      # what arrives is given back under the name the plug-in used
        await self._with(lambda c: c.start_notify(char, lambda _sender, data: self.heard(asked, bytes(data))))
        return {}


LINKS: dict[str, type[Link]] = {"none": Link, "http": Http, "tcp": Tcp, "udp": Udp, "bluetooth": Bluetooth}


async def nearby(plugin: Plugin, radio: Any = None) -> list[dict[str, Any]]:
    """The Bluetooth devices this plug-in may have: [{"address", "name", "signal"}], the nearest first."""
    found = await (radio or Radio()).scan(HEAR)
    return [{"address": a, "name": name or "No name", "signal": rssi} for a, (_device, name, services, rssi)
            in sorted(found.items(), key=lambda f: -f[1][3]) if may_have(plugin, name, services)]
