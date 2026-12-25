"""For e2e_pin.py: multicam with one simulated camera, where the address 127.0.0.2 stands in for a phone on the Wi-Fi
(it needs the PIN) and 127.0.0.1 is this computer. Nothing listens on the real network.

    python tests/pin_server.py PORT FOLDER
"""
import asyncio
import sys
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from multicam import lan as lanmod, server as srv  # noqa: E402
from multicam.lan import LanAccess  # noqa: E402
from multicam.manager import CameraManager  # noqa: E402


async def main(port: int, folder: Path) -> None:
    manager = CameraManager(folder / "config.json")
    manager.config.update({"lan_access": True, "lan_pin": "1357",
                           "cameras": [{"id": "s1", "name": "Sim", "driver": "simulated", "options": {}}]})
    manager.load()
    here = lambda request: request.host.startswith("127.0.0.1:")  # noqa: E731
    lanmod.on_this_computer = srv.on_this_computer = here

    lanmod.is_loopback = lambda remote: False     # both addresses are this computer's: let the ones above decide

    class Lan(LanAccess):
        def allowed(self, request):
            return here(request) or self.signed_in(request)

    lan = Lan(manager.config, manager.save, port=port, key_path=folder / "host.key")
    lan.urls = lambda: [f"http://127.0.0.2:{port}/"]
    lan.firewall_status = lambda: {"state": "n/a"}
    runner = web.AppRunner(srv.make_app(manager, lan=lan))
    await runner.setup()
    for address in ("127.0.0.1", "127.0.0.2"):
        await web.TCPSite(runner, address, port).start()
    # A pretend PiPrompter on the next port: a page with multicam in its frame, which notes what the frame says
    page = f"""<!DOCTYPE html><body style="margin:0"><script>window.said = [];
      addEventListener("message", (e) => said.push(e.data.type));</script>
      <iframe id=f src="http://127.0.0.2:{port}/?view=remote" style="border:0;width:100vw;height:100vh"></iframe>"""
    host = web.Application()
    host.router.add_get("/", lambda _r: web.Response(text=page, content_type="text/html"))
    host_runner = web.AppRunner(host)
    await host_runner.setup()
    await web.TCPSite(host_runner, "127.0.0.2", port + 1).start()
    manager.start()
    await asyncio.sleep(150)


asyncio.run(main(int(sys.argv[1]), Path(sys.argv[2])))
