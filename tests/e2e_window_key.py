"""F11 and Alt+Enter in the desktop app's own window, with a stand-in for the window (headless, nothing on screen): quick presses count.

    python tests/e2e_window_key.py [http://127.0.0.1:8093]
"""
import json
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + (f"  ({detail})" if not ok else ""))
    if not ok:
        failures.append(label)


with sync_playwright() as p:
    page = p.chromium.launch(channel="msedge").new_page()
    page.set_default_timeout(10000)
    page.add_init_script("window.chrome = window.chrome || {}; window.chrome.webview = {}")
    window, held = {"on": False}, []

    def answer(route):
        if route.request.method == "POST":
            window["on"] = route.request.post_data_json["on"]
            held.append((route, json.dumps({"ok": True, "window": True, "on": window["on"]})))   # answered later
        else:
            route.fulfill(content_type="application/json", body=json.dumps({"ok": True, "window": True, "on": window["on"]}))

    page.route("**/api/window/fullscreen", answer)
    page.goto(BASE)
    page.wait_for_function("ownWindow.is === true && state.cameras.length > 0")
    for presses in (1, 2, 3, 2):
        before = window["on"]
        for _ in range(presses):
            page.keyboard.press("F11" if presses != 3 else "Alt+Enter")
        page.wait_for_timeout(300)
        check(f"{presses} presses before any answer: each one asked", len(held) == presses, len(held))
        for route, body in held:
            route.fulfill(content_type="application/json", body=body)
        held.clear()
        page.wait_for_timeout(200)
        want = before ^ (presses % 2 == 1)
        check(f"{presses} presses: the window and the page agree", window["on"] == want == page.evaluate("ownWindow.on"), (want, window))
sys.exit(f"{len(failures)} FAILED" if failures else print("all passed"))
