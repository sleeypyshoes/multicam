"""An iPad's camera in the Cameras of a desktop, in two browser windows: adding it, the question on the iPad, REC, and the end of it.

    python tests/e2e_lending.py [screenshot folder]

Plays both itself: tests/fake_phone.py is the iPad, and tests/fake_studio.py what the two Studios do in between.
"""
import asyncio
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
TMP = Path(tempfile.mkdtemp())
os.environ.update(GORILLAGEAR_STUDIO_DIR=str(TMP / "shared"), MULTICAM_WEBCAM_CLIPS=str(TMP / "films"))

from aiohttp import web  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from fake_studio import FakeStudio  # noqa: E402
from multicam.manager import CameraManager  # noqa: E402
from multicam.server import make_app  # noqa: E402

PAD, DESK = 8194, 8193
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + (f"  ({str(detail)[:400]})" if not ok else ""), flush=True)
    if not ok:
        failures.append(label)


async def desktop(ready):
    studio = FakeStudio(TMP / "shared")
    await studio.start()
    studio.to.update({"iPad": PAD, "Laptop": 0})
    manager = CameraManager(TMP / "config.json")
    manager.config["cameras"] = [{"id": "a", "name": "A7 IV", "driver": "simulated"}]
    manager.load()
    manager.start()
    runner = web.AppRunner(make_app(manager))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", DESK).start()
    ready.set()
    await asyncio.Event().wait()


def main():
    pad_app = subprocess.Popen([sys.executable, str(Path(__file__).with_name("fake_phone.py")), str(PAD)], stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "GORILLAGEAR_STUDIO_DIR": str(TMP / "pad")})
    ready = threading.Event()
    threading.Thread(target=lambda: asyncio.run(desktop(ready)), daemon=True).start()
    try:
        ready.wait(20)
        pad_app.stdout.readline()
        run()
    finally:
        pad_app.terminate()
    print(f"{len(failures)} failed" if failures else "all passed")
    sys.exit(bool(failures))


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM", "/opt/pw-browsers/chromium"))
        errors = []

        def window(port, width, height, touch=False):
            page = browser.new_context(viewport={"width": width, "height": height}, has_touch=touch, device_scale_factor=2).new_page()
            page.add_init_script("localStorage['multicam.clean'] ??= '0'")
            page.set_default_timeout(15000)
            page.add_locator_handler(page.locator("#showMe button", has_text="Skip"), lambda skip: skip.click())
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}")
            page.wait_for_function("state.cameras.length > 0")
            return page

        def shot(page, name):
            if SHOTS:
                page.wait_for_timeout(400)
                page.screenshot(path=str(SHOTS / f"{name}.png"))

        pc, pad = window(DESK, 1440, 900), window(PAD, 1133, 744, True)
        pc.click("#camerasBtn")
        check("the form to add one is in the sheet, not in the list", not pc.is_visible("#camForm"))
        pc.click("#camAddBtn")
        front = pc.locator('#camSheet .room-near[data-key$="@Front"]')
        front.wait_for()
        said = pc.inner_text("#camSheet .room-add-body")
        check("both sides of the iPad are offered", "Front camera" in said and "Back camera" in said, said)
        check("a device that is away says what to do", "Laptop" in said and "not answering. Open Studio on it to use its cameras" in said, said)
        shot(pc, "add")
        front.locator("button").click()
        pc.locator("#camSheet .room-near-done").wait_for()
        pc.locator("#camSheet", has_text="Press Allow on the iPad").wait_for()
        check("it waits for the iPad", True)
        pad.wait_for_selector("#lendAsk:not(.hidden) .lend-ask")
        check("the iPad asks, by name", "Let Desktop use this iPad’s cameras?" in pad.inner_text("#lendAsk"), pad.inner_text("#lendAsk"))
        shot(pad, "asks")
        pad.click("#lendAsk .btn.primary")
        pc.wait_for_function("state.cameras.some((c) => c.driver === 'borrowed' && c.state.connected)")
        check("the question goes", pad.locator("#lendAsk").evaluate("(e) => e.classList.contains('hidden')"))
        shot(pc, "added")
        pc.click("#camSheet [data-cam-tab=new]")
        check("a new camera has the form as before", pc.is_visible("#camForm") and pc.is_visible("#driverSelect"))
        check("the borrowed kind isn't a type to choose", "On another device" not in pc.inner_text("#driverSelect"))
        shot(pc, "new")
        pc.press("#camSheet", "Escape")
        check("Escape closes only the sheet", pc.is_visible("#managerClose") and not pc.is_visible("#camSheet"))
        check("the list says where it is", "On the iPad" in pc.inner_text("#camList"), pc.inner_text("#camList"))
        pc.locator("#camList .cam-row", has_text="iPad front").locator("text=Edit").click()
        check("it can be renamed, and nothing else", pc.is_visible("#camForm [name=name]") and not pc.is_visible("#driverSelect"))
        pc.fill("#camForm [name=name]", "Close-up")
        pc.click("#saveCamBtn")
        pc.wait_for_function("state.cameras.some((c) => c.name === 'Close-up' && c.state.connected)")
        check("and it stays connected with its new name", True)
        shot(pc, "list")
        pc.click("#managerClose")
        tile = pc.locator(".tile", has_text="Close-up")
        check("the picture says which device it is on", "on the iPad" in tile.inner_text(), tile.inner_text())
        pad.locator("#lendBar", has_text="Desktop is using this iPad’s front camera").wait_for()
        check("the iPad says that it is used", True)
        pc.evaluate("toggleRecord(state.cameras.find((c) => c.name === 'Close-up'))")
        pad.locator("#lendBar", has_text="Desktop is recording with this iPad’s front camera").wait_for()
        check("... and that it records", pad.is_visible("#lendBar .badge.rec"))
        pc.wait_for_function("state.cameras.find((c) => c.name === 'Close-up').state.recording")
        shot(pc, "recording")
        shot(pad, "in-use")
        pc.evaluate("toggleRecord(state.cameras.find((c) => c.name === 'Close-up'))")
        pad.locator("#lendBar", has_text="is using").wait_for()
        pad.evaluate("openManager()")
        pad.locator("#lendAllowed", has_text="Desktop").wait_for()
        shot(pad, "allowed")
        pad.locator("#lendAllowed button").click()
        pad.click("#askYes")
        pc.wait_for_function("(state.cameras.find((c) => c.name === 'Close-up').state.error || '').includes('allowed')")
        pad.wait_for_function("document.querySelector('#lendBar').classList.contains('hidden')")
        check("taken off the list, its picture ends", True)
        pc.set_viewport_size({"width": 390, "height": 844})
        pc.evaluate("openAddCamera()")
        pc.wait_for_timeout(600)
        check("it fits a phone", pc.evaluate("document.querySelector('#camSheet .room-add-panel').scrollWidth <= innerWidth"))
        shot(pc, "phone")
        check("no errors on the page", not errors, errors)
        browser.close()


main()
