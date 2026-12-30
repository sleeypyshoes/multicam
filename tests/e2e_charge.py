"""Every battery in one small list, on the Cameras page, the Room page and beside the script in the remote. Not part of the pytest run:

    python -m multicam --demo 3 --port 8174 --no-window
    python tests/e2e_charge.py [http://127.0.0.1:8174] [screenshot folder]
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8174"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
PARENT = """<!DOCTYPE html><html><body style="margin:0;background:#000"><iframe id="f" src="BASE/?view=remote" style="border:0;width:100vw;height:100vh;display:block"></iframe>
<script>addEventListener("message", (e) => { if (e.data.ready) { say({type: "multicam-host", clean: true}); say({type: "multicam-host", side: true}); say({type: "multicam-set-clean", on: true}); } });
window.say = (m) => document.getElementById("f").contentWindow.postMessage(m, "*");</script></body></html>"""
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


def call(method, path, body=None):
    asked = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json", "Origin": BASE}, method=method)
    return json.load(urllib.request.urlopen(asked))


def shot(page, name):
    if SHOTS:
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / f"{name}.png"))


def inside(page, name):
    box = page.evaluate("(() => { const r = document.querySelector('#chargePanel').getBoundingClientRect(); return [r.left, r.top, innerWidth - r.right, innerHeight - r.bottom, r.height]; })()")
    check(f"{name}: the whole list is on the screen", min(box[:4]) >= 0 and box[4] > 100, box)


have = [x["name"] for x in call("GET", "/api/lights")["lights"]]
for found, name in zip([f for f in call("POST", "/api/lights/find")["found"] if f["free"]], ("Key light", "Hair light")):
    if name not in have:
        call("POST", "/api/lights", {"key": found["key"], "name": name, "kind": "colour"})

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    pc = browser.new_page(viewport={"width": 1366, "height": 768}, device_scale_factor=2)
    pc.on("pageerror", lambda e: check("no error on the page", False, e))
    pc.goto(BASE)
    pc.wait_for_function("studio.lights.length === 2 && camsOn().every(c => c.state.connected)")
    pc.click("#chargeBtn")
    check("a light with no battery says so", "No battery chosen" in pc.inner_text("#chargePanel"))
    pc.keyboard.press("Escape")
    check("Escape closes it, and goes back to the button", not pc.is_visible("#chargePanel") and pc.evaluate("document.activeElement.id") == "chargeBtn")

    if not call("GET", "/api/lights")["batteries"]:
        for f, name in zip(call("POST", "/api/batteries/find")["found"], ("V-lock 1", "V-lock 2")):
            call("POST", "/api/batteries", {"key": f["key"], "name": name, "powers": ""})
    pc.wait_for_function("studio.batteries.length === 2")
    ids = {b["name"]: b["id"] for b in call("GET", "/api/lights")["batteries"]}
    check("a flat spare isn't what the button says", pc.inner_text("#chargeBtn .charge-say") == "–", pc.inner_text("#chargeBtn"))
    pc.click("#chargeBtn")
    pc.locator(".charge-row", has_text="Key light").click()
    shot(pc, "2-choose")
    pc.locator(".charge-picks .charge-row", has_text="V-lock 1").click()
    pc.wait_for_function("batteryOn(studio.lights[0].id)?.name === 'V-lock 1'")
    pc.locator(".charge-row", has_text="Hair light").click()
    pc.locator(".charge-picks .charge-row", has_text="V-lock 2").click()
    pc.wait_for_function("batteryOn(studio.lights[1].id)?.name === 'V-lock 2'")
    pc.wait_for_selector(".charge-group")
    text = pc.inner_text("#chargePanel")
    check("each light has the level of its battery", "92%" in text and "12%" in text and "Low" in text, text)
    check("the cameras are there too", "Cameras" in text)
    check("the button says the lowest, as a warning", "12%" in pc.inner_text("#chargeBtn") and pc.evaluate("document.querySelector('#chargeBtn').classList.contains('low')"))
    check("the button draws it", pc.evaluate("(() => { const r = document.querySelector('#chargeBtn .charge-pic').getBoundingClientRect(); return [r.width, r.height]; })()") == [24, 12])
    inside(pc, "Cameras page")
    shot(pc, "1-cameras-page")
    pc.mouse.click(300, 600)
    check("a press beside it closes it", not pc.is_visible("#chargePanel"))

    pc.click("#lightsBtn")
    pc.wait_for_selector("#roomCharge")
    row = pc.locator(".room-row", has_text="Hair light")
    if row.count():
        check("a light's row on the Room page has its level", "12%" in row.inner_text() and row.locator(".charge-pic").is_visible(), row.inner_text())
    else:
        check("a light's card on the Room page has its level", "12%" in pc.locator(".room-card", has_text="Hair light").inner_text())
    shot(pc, "3-room-page")
    pc.click("#roomCharge")
    inside(pc, "Room page")
    shot(pc, "4-room-page-open")
    pc.keyboard.press("Escape")
    check("Escape closes the list and not the page", not pc.is_visible("#chargePanel") and pc.is_visible("#lightSheet"))
    pc.click("#roomCharge")
    pc.locator(".charge-row", has_text="Key light").click()
    pc.locator(".charge-picks .charge-row", has_text="Mains").click()
    pc.wait_for_function("!batteryOn(studio.lights[0].id)")
    check("a light can go back to the mains", "No battery chosen" in pc.locator(".charge-row", has_text="Key light").inner_text())
    call("PATCH", f"/api/batteries/{ids['V-lock 1']}", {"powers": pc.evaluate("studio.lights[0].id")})
    pc.wait_for_timeout(1500)      # opening the list has them read again: after that
    pc.evaluate("takeLights({ ...studio, batteries: studio.batteries.map((b) => ({ ...b, low: false, missed: true })) })")
    check("an old level says so", "Not heard since" in pc.inner_text("#chargePanel"), pc.inner_text("#chargePanel"))
    check("and isn't the lowest", "12%" not in pc.inner_text("#roomCharge"))
    pc.close()

    for name, width, height in (("phone", 390, 844), ("pi", 800, 480)):
        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
        page.on("pageerror", lambda e: check("no error on the page", False, e))
        page.goto(BASE)
        page.wait_for_function("studio.batteries.length === 2 && camsOn().every(c => c.state.connected)")
        page.wait_for_timeout(500)
        if page.is_visible("#chargeBtn"):
            page.click("#chargeBtn")
        else:
            page.click("#moreBtn")
            page.click("#more-chargeBtn")
        inside(page, name)
        shot(page, f"5-{name}")
        check(f"{name}: the top bar is one line", page.evaluate("document.querySelector('.topbar').scrollWidth <= document.querySelector('.topbar').clientWidth"))
        page.close()

    for name, width, height in (("remote", 420, 800), ("remote-narrow", 280, 700), ("remote-strip", 390, 200)):
        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
        page.route("**/parent", lambda r: r.fulfill(content_type="text/html", body=PARENT.replace("BASE", BASE)))
        page.goto(BASE + "/parent")
        page.wait_for_timeout(2500)
        frame = next(f for f in page.frames if "view=remote" in f.url)
        fits = frame.evaluate("[...document.querySelectorAll('#sideBar .btn')].every(b => b.scrollWidth <= b.clientWidth + 1 && b.getBoundingClientRect().right <= innerWidth)")
        check(f"{name}: the row has room for all three", fits)
        shot(page, f"6-{name}")
        cams = lambda: frame.evaluate("[...document.querySelectorAll('.side-cam')].map(c => [c.querySelector('b').textContent, c.querySelector('b').getClientRects().length && c.scrollWidth <= c.clientWidth])")
        want = lambda: frame.evaluate("camsOn().map(c => [c.state.battery + '%', true])")
        check(f"{name}: each camera's battery is in view", cams() == want(), [cams(), want()])
        frame.evaluate("Promise.all(state.cameras.map(c => api('POST', `/api/cameras/${c.id}/record`, {on: true})))")
        frame.click("#sideLive")
        page.wait_for_timeout(1000)
        check(f"{name}: also while they record, with live switching on", cams() == want() and frame.evaluate("state.cameras.every(c => c.state.recording) && liveOn()"), [cams(), want()])
        check(f"{name}: above the pictures, not over them", frame.evaluate("document.querySelector('#sideCams').getBoundingClientRect().bottom <= document.querySelector('#grid').getBoundingClientRect().top + 1"))
        frame.evaluate("state.cameras[0].state.battery = 11; renderCharge()")
        check(f"{name}: drawn as full as it is", frame.evaluate("document.querySelectorAll('.side-cam .charge-pic i')[1].getBoundingClientRect().width") > 8)
        check(f"{name}: a low one stands out", frame.evaluate("document.querySelector('.side-cam').classList.contains('low')"))
        shot(page, f"8-{name}-recording")
        frame.evaluate("Promise.all(state.cameras.map(c => api('POST', `/api/cameras/${c.id}/record`, {on: false})))")
        frame.click("#sideLive")
        page.wait_for_timeout(500)
        frame.click("#sideCharge")
        inside(frame, name)
        check(f"{name}: the low one", "12%" in frame.inner_text("#chargePanel"))
        shot(page, f"7-{name}-open")
        page.close()
    browser.close()

print("\n" + (f"{len(failed)} failed: {failed}" if failed else "all ok"))
sys.exit(bool(failed))
