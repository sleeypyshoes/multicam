"""Stands in for the two Studios between a machine that borrows a camera and the one that has it: what Multicam asks at /api/borrow/<id>/...
arrives at /lend/... of the other one, with who asks (internal/hub/lend.go in Studio does this for real)."""
import asyncio
import json
import re


class FakeStudio:
    def __init__(self, shared):
        self.shared, self.to, self.who, self.name, self.called, self.asked = shared, {}, "signed-desktop", "Desktop", {}, []
        self.server = None

    async def start(self):
        self.server = await asyncio.start_server(self._one, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        (self.shared / "running").mkdir(parents=True, exist_ok=True)
        (self.shared / "running" / "hub.json").write_text(json.dumps({"port": port}))

    def close(self):
        self.server.close()

    async def _one(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            first, _, rest = head.partition("\r\n")
            method, path, _v = first.split(" ")
            self.asked.append(f"{method} {path}")
            if path == "/api/ping":
                return self._say(writer, {"id": "hub"})
            assert re.search("(?i)^x-studio-borrow: 1", rest, re.M)
            if path == "/api/borrow":
                return self._say(writer, {"name": self.name, "machines": [{"id": i, "name": i, "kind": "iphone"} for i in self.to]})
            machine, _, inner = path.removeprefix("/api/borrow/").partition("/")
            port = self.to.get(machine)
            if not port:
                return self._say(writer, {"error": f"{machine} isn't answering. Open Studio on it to use its cameras."}, 502)
            there, onward = await asyncio.open_connection("127.0.0.1", port)
            if "upgrade: websocket" not in rest.lower():
                rest = re.sub("(?i)^connection:.*\r\n", "", rest, flags=re.M)
                rest = "Connection: close\r\n" + rest
            rest = re.sub("(?i)^host:.*", f"Host: 127.0.0.1:{port}\r", rest, flags=re.M)
            onward.write(f"{method} /lend/{inner} HTTP/1.1\r\nX-Studio-Who: {self.who}\r\nX-Studio-Name: {self.name}\r\n{rest}".encode("latin-1"))

            async def back():
                if machine in self.called:
                    writer.write(await there.readline() + f"X-Studio-Called: {self.called[machine]}\r\n".encode())
                await self._pipe(there, writer)
            await asyncio.wait([asyncio.ensure_future(self._pipe(reader, onward)), asyncio.ensure_future(back())], return_when=asyncio.FIRST_COMPLETED)
            await asyncio.sleep(0.05)
            onward.close()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    @staticmethod
    async def _pipe(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except (ConnectionError, RuntimeError):
            pass

    @staticmethod
    def _say(writer, body, status=200):
        data = json.dumps(body).encode()
        writer.write(f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
