"""Choosing the Wi-Fi a camera joins, while the list of networks takes its time. Needs a browser, so it's not part of the pytest run:

    python tests/fake_webcam.py 8095
    python tests/e2e_wifi_field.py desktop|phone [http://127.0.0.1:8095] [screenshot folder]
"""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

MODE = sys.argv[1] if len(sys.argv) > 1 else "desktop"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8095"
SHOTS = Path(sys.argv[3]) if len(sys.argv) > 3 else None
SELECT = "#driverFields .webcam-field select"
HINT = "#driverFields .webcam-field .hint"
FOUND = {"ok": True, "blocked": False, "remembered": ["Old hotspot"], "networks": [
    {"name": "Router", "signal": 88, "current": True, "nearby": True}, {"name": "Cafe", "signal": 40, "current": False, "nearby": True}]}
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
        errors, waiting, asked = [], [], []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def wifi(route):
            asked.append(route.request.url)
            waiting.append(route)

        def answer(body=None, status=200):
            while not waiting:
                page.wait_for_timeout(50)
            waiting.pop(0).fulfill(status=status, content_type="application/json", body=json.dumps(body or FOUND))
            page.wait_for_function("(s) => !document.querySelector(s)?.disabled", arg="#driverFields .webcam-field button")
        page.route("**/api/wifi*", wifi)
        page.goto(BASE)
        late = []
        page.route("**/api/drivers", late.append)       # a slow machine: Edit is pressed before the types of camera are in
        page.reload()
        page.evaluate("document.querySelector('#manager').classList.contains('hidden') && openManager()")
        editing = "(o) => editCamera({ id: 'x', name: 'Action', driver: 'dji_osmo', options: o })"

        page.evaluate(editing, {"network": "Old hotspot"})
        while not late:
            page.wait_for_timeout(50)
        page.unroute("**/api/drivers")
        for each in late:
            each.continue_()
        page.wait_for_selector(SELECT)
        check("the type is right when the types come in late", page.input_value("#driverSelect") == "dji_osmo", page.input_value("#driverSelect"))
        check("it says it is looking", "Looking" in page.inner_text(HINT), page.inner_text(HINT))
        check("another network can be chosen before the list is in", page.locator(SELECT + " option", has_text="Another network").count() == 1)
        page.select_option(SELECT, "")
        answer()
        check("what was chosen meanwhile stays", page.input_value(SELECT) == "", page.input_value(SELECT))
        page.select_option(SELECT, "Router")
        page.click("#driverFields .webcam-field button")
        check("a search is asked for by the button, and says what it does", asked[-1].endswith("look=1") and "may stop" in page.inner_text(HINT), asked)
        if SHOTS:
            page.locator("#camForm").screenshot(path=str(SHOTS / f"{MODE}-wifi-looking.png"))
        answer({**FOUND, "networks": FOUND["networks"][1:]})
        check("a choice the new list doesn't hold is still there", page.input_value(SELECT) == "Router", page.input_value(SELECT))
        page.click("#driverFields .webcam-field button")
        answer({"ok": False, "error": "The cameras are recording. Look for networks when they have stopped"}, 409)
        check("a refusal is said, and the choice stays", "recording" in page.inner_text(HINT) and page.input_value(SELECT) == "Router", page.inner_text(HINT))

        page.evaluate(editing, {"network": "Old hotspot"})
        page.select_option(SELECT, "/other/")
        page.fill("#driverFields .webcam-field input", "Hidden one")
        waiting.pop(0).fulfill(status=200, content_type="application/json", body=json.dumps(FOUND))
        page.wait_for_timeout(400)
        check("a name being typed is left alone", page.input_value("#driverFields .webcam-field input") == "Hidden one")

        page.evaluate(editing, {"network": "Old hotspot"})
        answer()
        check("with nothing touched the saved one is chosen", page.input_value(SELECT) == "Old hotspot")
        if SHOTS:
            page.locator("#camForm").screenshot(path=str(SHOTS / f"{MODE}-wifi-list.png"))

        page.evaluate("resetForm()")
        page.select_option("#driverSelect", "dji_osmo")
        answer({"ok": True, "blocked": False, "remembered": [], "networks": []})
        check("with no networks a new camera isn't given its own Wi-Fi", page.input_value(SELECT) == "/choose/" and "Another network" in page.inner_text(HINT),
              page.input_value(SELECT) + page.inner_text(HINT))
        sent = []
        page.route("**/api/cameras", lambda route: (sent.append(route.request.post_data), route.abort()))
        page.click("#saveCamBtn")
        page.wait_for_selector("text=Choose the Wi-Fi for the camera to join")
        check("and it can't be added until one is chosen", not sent, sent)
        if SHOTS:
            page.locator("#camForm").screenshot(path=str(SHOTS / f"{MODE}-wifi-none.png"))
        check("nothing went wrong in the page", not errors, errors)
        browser.close()
    print("FAILED: " + ", ".join(failures) if failures else "all good")
    sys.exit(bool(failures))


main()
