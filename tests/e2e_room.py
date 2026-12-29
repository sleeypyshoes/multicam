"""The Room page in a browser, with pretend lights and cameras. Not part of the pytest run:

    python -m multicam --demo 2 --port 8172
    python tests/e2e_room.py [http://127.0.0.1:8172] [screenshot folder]
"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8172"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


def call(method, path, body=None):
    asked = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json", "Origin": BASE}, method=method)
    return json.load(urllib.request.urlopen(asked))


def soon(name, true, detail=lambda: ""):
    until = time.monotonic() + 5
    while time.monotonic() < until and not true():
        time.sleep(0.1)
    check(name, true(), detail())


def thing(which):
    return next(t for t in call("GET", "/api/room")["things"] if which in (t["id"], t["name"]))


names = [x["name"] for x in call("GET", "/api/lights")["lights"]]
for found, name in zip([f for f in call("POST", "/api/lights/find")["found"] if f["free"]], ("Key light", "Colour light")):
    if name not in names:
        call("POST", "/api/lights", {"key": found["key"], "name": name, "kind": "colour"})
key = thing("Key light")["id"]
call("POST", "/api/room", {"room": {"name": "Home studio", "w": 4.2, "d": 3.6, "h": 2.4}, "things": {
    key: {"x": 0.8, "y": 2.7, "z": 1.9, "point_at": "me"}, "me": {"x": 2.1, "y": 1.4}, thing("Colour light")["id"]: {"x": 3.5, "y": 0.6, "z": 1.8, "point_at": "me"}}})
call("POST", f"/api/lights/{key}/state", {"on": True, "brightness": 70, "mode": "white", "kelvin": 3200})

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    errors = []

    def screen(w, h, **more):
        page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2, **more).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.wait_for_function("typeof openLights === 'function' && room.things.length > 2")
        page.evaluate("document.querySelector('#showMe')?.classList.add('hidden'); openLights()")
        page.wait_for_selector("#roomCanvas")
        return page

    def shot(page, name):
        if SHOTS:
            page.wait_for_timeout(300)
            page.screenshot(path=f"{SHOTS}/room-{name}.png")

    def middle(page, what):
        box = page.locator(what).bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def drag(page, what, dx, dy):
        x, y = middle(page, what)
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=6)
        page.mouse.up()

    pc = screen(1280, 900)
    pin = f"[data-pin='{key}']"
    shot(pc, "pc")
    before = thing(key)
    drag(pc, pin, 60, -40)
    soon("a light is dragged to where it is", lambda: thing(key)["x"] > before["x"] + 0.3 and thing(key)["y"] < before["y"] - 0.2, lambda: thing(key))
    check("a drag is not a press", pc.evaluate("room.open") == "")
    pc.click("text=Undo on the map")
    soon("and put back", lambda: thing(key)["x"] == before["x"])
    pc.click(pin)
    pc.wait_for_selector(f".room-open[data-thing='{key}']")
    check("pressing it opens its card, with its sliders", pc.locator(".room-open [data-key=brightness]").input_value() == "70")
    check("its card says what it does", "Lights the presenter from the front" in pc.inner_text(".room-says"), pc.inner_text(".room-says"))
    drag(pc, ".room-aim", -40, -90)
    soon("it is turned by its handle", lambda: thing(key)["yaw"] != before["yaw"])
    pc.click(".room-where summary")
    pc.click(".room-where >> text=Point at Presenter")
    soon("and pointed at the presenter", lambda: thing(key)["yaw"] == before["yaw"], lambda: thing(key))
    pc.locator(".room-where [data-key=room-z]").fill("1.2")
    soon("a slider sets its height", lambda: thing(key)["z"] == 1.2)
    pc.focus(pin)
    pc.keyboard.press("ArrowRight")
    soon("the arrow keys move it", lambda: thing(key)["x"] == round(before["x"] + 0.1, 2), lambda: thing(key))

    x, y = middle(pc, ".room-map")
    pc.mouse.move(x - 200, y + 150)
    pc.mouse.down()
    pc.mouse.move(x - 100, y + 60, steps=8)
    pc.mouse.up()
    check("dragging the map spins the room", pc.locator(".room-map").get_attribute("data-view") == "turned", pc.evaluate("[room.az, room.el]"))
    shot(pc, "pc-spun")
    check("what the map shows is drawn", pc.evaluate("(() => { const c = document.querySelector('#roomCanvas'); return c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some((v) => v); })()"))
    pc.click("#roomMap >> text=From the side")
    pc.wait_for_function("room.el === 0 && room.az === 90")
    drag(pc, pin, 0, -60)
    soon("from the side it is moved up", lambda: thing(key)["z"] > 1.4, lambda: thing(key))
    shot(pc, "pc-side")
    pc.click("#roomMap >> text=From above")
    pc.wait_for_function("room.el === 90 && room.az === 0")

    pc.click("#roomMap >> text=Names")
    cam = pc.evaluate("room.things.find((t) => t.kind === 'camera').id")
    check("Names shows every name on the map", pc.locator(f"[data-pin='{cam}'] > span").is_visible())
    cx, cy = middle(pc, f"[data-pin='{cam}']")
    mx, my = middle(pc, "[data-pin=me]")
    drag(pc, f"[data-pin='{cam}']", mx - cx, my - cy)
    soon("a camera dropped on somebody is worn", lambda: thing(cam).get("worn") == "me")
    shot(pc, "pc-worn")
    pc.wait_for_selector(f"[data-pin='{cam}'].worn")
    drag(pc, f"[data-pin='{cam}']", 150, 60)
    soon("and taken off by dragging", lambda: not thing(cam).get("worn"))
    pc.click("#roomMap >> text=Names")

    pc.click("#roomMap >> text=Home studio, ")
    pc.fill(".room-form [name=about]", "The window is on the left.")
    pc.locator(".room-form [name=about]").blur()
    png = pc.screenshot(clip={"x": 0, "y": 0, "width": 300, "height": 200})
    pc.locator(".room-form input[type=file]").set_input_files({"name": "room.png", "mimeType": "image/png", "buffer": png})
    pc.wait_for_function("document.querySelectorAll('.room-photos img').length === 1 && document.querySelector('.room-photos img').naturalWidth === 300 * devicePixelRatio")
    check("a photo is added, and what was typed is kept", pc.input_value(".room-form [name=about]") == "The window is on the left.")
    soon("the words are there for an AI", lambda: call("GET", "/api/room")["rooms"][0]["about"] == "The window is on the left.")
    shot(pc, "room-form")
    pc.click("[aria-label='Remove this photo']")
    pc.click("#askYes")
    pc.locator(".room-photos img").wait_for(state="detached")
    pc.fill(".room-form [name=w]", "5")
    pc.click("text=Save room")
    soon("the room has a size", lambda: call("GET", "/api/room")["rooms"][0]["w"] == 5)
    pc.wait_for_selector(".room-form", state="detached")
    # areas: the desk, the table
    for old in call("GET", "/api/room")["areas"]:
        call("POST", "/api/room", {"remove": old["id"]})
    pc.click("text=Add an area")
    pc.fill(".room-look [name=name]", "Table")
    pc.click(".room-look >> text=Rename")
    label = pc.locator(".room-area", has_text="Table")
    label.wait_for()
    label.scroll_into_view_if_needed()
    was, box = call("GET", "/api/room")["areas"][0], label.bounding_box()
    pc.mouse.move(box["x"] + 10, box["y"] + 10)
    pc.mouse.down()
    pc.mouse.move(box["x"] + 70, box["y"] - 30, steps=5)
    shot(pc, "room-area")
    pc.mouse.up()
    pc.wait_for_function("(x) => room.areas[0].x > x + 0.1 && !room.held", arg=was["x"])
    moved = call("GET", "/api/room")["areas"][0]
    check("an area is dragged on the map", moved["x"] > was["x"] and moved["y"] < was["y"], (was, moved))
    pc.locator(".room-areas .btn", has_text="Table").click()
    pc.wait_for_selector(".room-areas .btn.on >> text=Table")
    me = next(t for t in call("GET", "/api/room")["things"] if t["id"] == "me")
    check("going there takes the presenter along", abs(me["x"] - moved["x"] - moved["w"] / 2) < .02, (me, moved))
    pc.click(".room-look >> text=Remove this area")
    pc.locator(".room-area").wait_for(state="detached")
    check("an area can be removed", True)
    # a look on the map before going to it
    lights = call("GET", "/api/lights")["lights"]
    for one in lights:
        call("POST", f"/api/lights/{one['id']}/state", {"on": True, "mode": "white", "brightness": 80, "kelvin": 5600})
    call("POST", f"/api/lights/{lights[0]['id']}/state", {"on": True, "brightness": 20, "kelvin": 3200})
    call("POST", "/api/looks", {"name": "Shown first", "replace": True})
    call("POST", f"/api/lights/{lights[0]['id']}/state", {"on": True, "brightness": 90, "kelvin": 5600})
    pc.wait_for_function("studio.looks.some((l) => l.name === 'Shown first') && studio.lights[0].state.brightness === 90")
    pc.locator("label", has_text="Show a look on the map").locator("select").select_option(label="Shown first")
    told = pc.locator(".room-look").inner_text()
    check("it says what the look would change", f"{lights[0]['name']}: 20%, 3200K" in told and "Now 90%, 5600K" in told and "1 light stays as it is" in told, told)
    check("and nothing has changed", call("GET", "/api/lights")["lights"][0]["state"]["brightness"] == 90)
    shot(pc, "room-look")
    shown = "studio.lights[0].state.brightness"
    pc.click(".room-look >> text=Go to this look")
    pc.wait_for_function(f"{shown} === 20")
    pc.locator(".room-look").wait_for(state="detached")
    check("going to it changes the lights", True)
    if not pc.locator(f"#lightCards .room-open[data-thing='{lights[0]['id']}']").count():
        pc.locator(f".room-card[data-thing='{lights[0]['id']}']").click()
    pc.click(".room-open >> text=All off except this")
    pc.wait_for_function("studio.lights.filter((l) => l.state.on).length === 1 && studio.lights[0].state.on")
    check("all off except this one", True)
    pc.fill("#roomFind", lights[0]["name"][:4].upper())
    soon("search leaves only what matches", lambda: 0 < pc.locator("#lightCards [data-thing]").count() < len(call("GET", "/api/room")["things"]) and pc.locator(f"#lightCards [data-thing='{lights[0]['id']}']").count() == 1)
    check("and typing keeps its place", pc.evaluate("document.activeElement.id") == "roomFind")
    pc.fill("#roomFind", "zzzz")
    soon("it says when nothing matches", lambda: "zzzz" in pc.locator("#lightCards").inner_text() and pc.locator("#lightCards [data-thing]").count() == 0)
    pc.fill("#roomFind", "")
    soon("and clearing it brings everything back", lambda: pc.locator(f"#lightCards [data-thing='{lights[1]['id']}']").count() == 1)
    call("DELETE", f"/api/looks/{next(x['id'] for x in call('GET', '/api/lights')['looks'] if x['name'] == 'Shown first')}")
    pc.click("#lightCards >> text=All off")
    soon("a group is switched together", lambda: not any(x["state"]["on"] for x in call("GET", "/api/lights")["lights"]))
    call("POST", "/api/lights/all", {"on": True})

    pi = screen(800, 480)
    soon("the map fits the Pi's screen", lambda: (b := pi.locator(".room-map").bounding_box())["height"] + b["y"] <= 480)      # once the sheet is up
    shot(pi, "pi")
    phone = screen(390, 844, has_touch=True, is_mobile=True)
    check("nothing is wider than a phone", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    phone.tap(pin)
    phone.wait_for_selector(".room-open")
    check("nor with a card open", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    shot(phone, "phone")
    check("no errors in any page", not errors, errors)
    browser.close()

sys.exit(1 if failed else 0)
