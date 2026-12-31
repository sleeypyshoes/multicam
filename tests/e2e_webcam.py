"""Adding a webcam on the "Add camera" screen, and recording it. Needs a browser, so it's not part of the pytest run:

    python tests/fake_webcam.py 8095
    python tests/e2e_webcam.py desktop|phone [http://127.0.0.1:8095] [screenshot folder]
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

MODE = sys.argv[1] if len(sys.argv) > 1 else "desktop"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8095"
SHOTS = Path(sys.argv[3]) if len(sys.argv) > 3 else None
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + f"{MODE}: {label}" + (f"  ({str(detail)[:400]})" if not ok else ""))
    if not ok:
        failures.append(label)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM", "/opt/pw-browsers/chromium"))
        page = browser.new_context(viewport={"width": 1280, "height": 800} if MODE == "desktop" else {"width": 390, "height": 844},
                                   has_touch=MODE != "desktop", device_scale_factor=2).new_page()
        page.add_init_script("localStorage['multicam.clean'] ??= '0'")
        page.set_default_timeout(8000)
        page.add_locator_handler(page.locator("#showMe button", has_text="Skip"), lambda skip: skip.click())        # the first-time guide
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def shot(name):
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"{MODE}-{name}.png"))

        def cameras():
            return page.evaluate("async () => (await (await fetch('/api/state')).json()).cameras")

        for cam in (page.goto(BASE), cameras())[1]:
            page.evaluate("(id) => fetch('/api/cameras/' + id, { method: 'DELETE', headers: { 'X-Requested-With': 'multicam' } })", cam["id"])
        page.goto(BASE)
        page.evaluate("document.querySelector('#manager').classList.contains('hidden') && openManager()")
        page.click("#camAddBtn")
        page.click("#camSheet [data-cam-tab=new]")
        page.select_option("#driverSelect", "webcam")
        page.wait_for_selector(".webcam-field option[data-name]", state="attached")
        check("the first free one is chosen, and names the camera", page.input_value("#camForm [name=name]") == "Integrated Camera", page.input_value("#camForm [name=name]"))
        page.select_option(".webcam-field select", "usb-2")
        check("another one names it anew", page.input_value("#camForm [name=name]") == "HD Pro Webcam C920")
        page.fill("#camForm [name=name]", "Desk")
        page.select_option(".webcam-field select", "usb-1")
        check("a name somebody typed stays", page.input_value("#camForm [name=name]") == "Desk")
        page.locator("#driverHint").scroll_into_view_if_needed()
        shot("add")
        page.click("#saveCamBtn")
        page.wait_for_function("async () => (await (await fetch('/api/state')).json()).cameras.some((c) => c.state.connected)")
        page.select_option("#driverSelect", "webcam")
        page.wait_for_selector(".webcam-field option[disabled]", state="attached")
        check("one that is in use can't be added twice", "added already, as Desk" in page.inner_text(".webcam-field option[disabled]"))
        check("the other one is offered", page.input_value(".webcam-field select") == "usb-2")
        page.click("#camSheetDone")
        page.click("#managerClose")
        page.wait_for_timeout(1200)
        shot("live")
        check("nothing went wrong in the page", not errors, errors)
        browser.close()
    print("FAILED: " + ", ".join(failures) if failures else "all good")
    sys.exit(bool(failures))


main()
