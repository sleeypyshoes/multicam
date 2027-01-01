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
        box = None
        for _ in range(20):      # it is built again after a change, and for that moment it has no place
            box = page.locator(what).bounding_box()
            if box:
                break
            page.wait_for_timeout(50)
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
    # The page is at its end here, where the map is partly off the top: bring it back, as a person would
    pc.evaluate("document.querySelector('#lightSheet .sheet-body').scrollTop = 0")
    wide = pc.locator(".room-map").bounding_box()["width"]      # the map is smaller with the cameras' pictures above it
    drag(pc, f"[data-pin='{cam}']", wide * 0.22, wide * 0.09)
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

    # The same room as a list (room-list.js): one line each, groups that open with an arrow, a menu, and an order of your own
    order = lambda: [t["id"] for t in call("GET", "/api/room")["things"]]
    other = lights[1]["id"] if lights[0]["id"] == key else lights[0]["id"]
    pc.click("[data-room-tab=list]")
    soon("List has a line for each light", lambda: pc.locator(f".room-row[data-row='{key}']").count() == 1 and pc.locator(f".room-row[data-row='{other}']").count() == 1)
    check("and the map is put away", not pc.locator("#roomCanvas").is_visible())
    row = pc.locator(f".room-row[data-row='{key}']")
    check("a line says what the light is doing", row.locator(".room-says-now").inner_text().startswith("On"), row.locator(".room-says-now").inner_text())
    check("a group's heading is bigger than its lines", pc.evaluate("parseFloat(getComputedStyle(document.querySelector('.room-gname b')).fontSize) > parseFloat(getComputedStyle(document.querySelector('.room-row-name strong')).fontSize)"))
    row.locator(".room-switch").click()
    soon("its switch turns the light off", lambda: not next(x for x in call("GET", "/api/lights")["lights"] if x["id"] == key)["state"]["on"])
    soon("and the line says so", lambda: row.locator(".room-switch").get_attribute("aria-checked") == "false" and row.locator(".room-says-now").inner_text().startswith("Off"))
    row.locator(".room-switch").click()
    soon("and on again", lambda: next(x for x in call("GET", "/api/lights")["lights"] if x["id"] == key)["state"]["on"])
    row.locator(".room-quick input").fill("40")
    soon("its slider sets how bright", lambda: next(x for x in call("GET", "/api/lights")["lights"] if x["id"] == key)["state"]["brightness"] == 40)
    check("the arrow points right while a line is shut", row.locator(".room-row-name").get_attribute("aria-expanded") == "false")
    # Only what was just opened slides in. The list is built again at every change, and mustn't flash and jump each time
    pc.wait_for_timeout(300)
    pc.evaluate("window.slid = []; document.addEventListener('animationstart', (e) => { if (e.animationName === 'room-opens') window.slid.push(e.target.className); })")
    row.locator(".room-row-name").click()
    pc.wait_for_selector(f".room-row[data-row='{key}'] .room-row-body")
    pc.wait_for_timeout(300)
    slid = pc.evaluate("window.slid")
    check("opening a line slides in its controls and nothing else", len(slid) == 1 and "room-row-body" in slid[0], slid)
    pc.evaluate("window.slid = []")
    pc.locator(f".room-row[data-row='{other}'] .room-switch").click()
    soon("another light changes", lambda: pc.locator(f".room-row[data-row='{other}'] .room-switch").get_attribute("aria-checked") != str(next(x for x in lights if x["id"] == other)["state"]["on"]).lower())
    pc.wait_for_timeout(300)
    check("and the list doesn't slide in again for it", pc.evaluate("window.slid") == [] and pc.locator(f".room-row[data-row='{key}'] .room-row-body").count() == 1, pc.evaluate("window.slid"))
    pc.locator(f".room-row[data-row='{other}'] .room-switch").click()
    pc.wait_for_timeout(300)
    row.locator(".room-row-name").click()
    pc.wait_for_selector(f".room-row[data-row='{key}'] .room-row-body", state="detached")
    row.locator(".room-row-name").click()
    soon("a click opens the line, with its controls under it", lambda: row.locator(".room-row-body").is_visible() and row.locator(".room-row-name").get_attribute("aria-expanded") == "true")
    check("the arrow has turned down", "matrix(0, 1, -1, 0" in row.locator(".room-arrow").evaluate("x => (x.getAnimations().forEach(a => a.finish()), getComputedStyle(x).transform)"))
    shot(pc, "list")
    row.locator(".room-row-name").click()
    soon("and a second click shuts it", lambda: row.locator(".room-row-body").count() == 0)
    pc.click(".room-ghead[data-group=lights] .room-gname")
    soon("a group folds away", lambda: pc.locator(".room-group[data-group=lights] .room-row").count() == 0)
    pc.click(".room-ghead[data-group=lights] .room-gname")
    soon("and opens again", lambda: pc.locator(".room-group[data-group=lights] .room-row").count() == 2)
    pc.fill("#roomFind", "colour")
    soon("typing finds a line", lambda: pc.locator(".room-row").count() == 1 and pc.locator(f".room-row[data-row='{key}']").count() == 0)
    pc.fill("#roomFind", "")
    soon("and clearing it brings the rest back", lambda: pc.locator(f".room-row[data-row='{key}']").count() == 1)
    call("POST", "/api/room", {"order": [key, other]})
    soon("the list follows the order kept", lambda: pc.locator(".room-group[data-group=lights] .room-row").first.get_attribute("data-row") == key)
    row.click(button="right", position={"x": 300, "y": 20})
    soon("a right-click opens the line's menu", lambda: pc.locator("#roomMenu").is_visible())
    check("which doesn't offer to make a lamp a camera", "Move to Cameras" not in pc.locator("#roomMenu").inner_text(), pc.locator("#roomMenu").inner_text())
    shot(pc, "list-menu")
    pc.click("#roomMenu >> text=Move down")
    soon("Move down is kept", lambda: (o := order()).index(key) > o.index(other), lambda: str(order()))
    soon("and shown", lambda: pc.locator(".room-group[data-group=lights] .room-row").first.get_attribute("data-row") == other)
    row.locator(".room-dots").click()
    pc.keyboard.press("Escape")
    soon("Escape shuts the menu, not the page", lambda: pc.locator("#roomMenu").count() == 0 and pc.locator("#lightSheet").is_visible())
    pc.locator(f".room-row[data-row='{other}']").scroll_into_view_if_needed()
    row.scroll_into_view_if_needed()
    grab, onto = row.locator(".room-row-name strong").bounding_box(), pc.locator(f".room-row[data-row='{other}']").bounding_box()
    pc.mouse.move(grab["x"] + 10, grab["y"] + 8)
    pc.mouse.down()
    pc.mouse.move(grab["x"] + 14, grab["y"] - 6, steps=4)
    pc.mouse.move(grab["x"] + 14, onto["y"] + 6, steps=6)
    check("a line being dragged shows where it will land", pc.locator(f".room-row[data-row='{other}'].before").count() == 1)
    pc.mouse.up()
    soon("dragging a line changes the order", lambda: (o := order()).index(key) < o.index(other), lambda: str(order()))
    check("and the drag didn't open the line", row.locator(".room-row-body").count() == 0)
    pc.click("#lightCards >> text=New group")
    pc.fill(".room-name-form input", "Desk")
    pc.keyboard.press("Enter")
    soon("a new group is kept", lambda: any(g["name"] == "Desk" for g in call("GET", "/api/room")["groups"]))
    desk = next(g["id"] for g in call("GET", "/api/room")["groups"] if g["name"] == "Desk")
    soon("and shown, empty", lambda: pc.locator(f".room-group[data-group='{desk}']").count() == 1)
    row.locator(".room-dots").click()
    pc.click("#roomMenu >> text=Move to Desk")
    soon("the menu moves a line into it", lambda: thing(key)["group"] == desk and pc.locator(f".room-group[data-group='{desk}'] .room-row[data-row='{key}']").count() == 1)
    pc.click(f".room-ghead[data-group='{desk}'] .room-dots")
    pc.click("#roomMenu >> text=Remove the group")
    pc.click("#askYes")
    soon("removing the group puts the line back where it came from", lambda: thing(key)["group"] == "lights" and not any(g["id"] == desk for g in call("GET", "/api/room")["groups"]))
    pc.click("#lightTop >> text=Add a device")
    soon("Add a device opens, with a tab for each place to add from", lambda: pc.locator("#roomAdd [data-add-tab]").count() >= 2 and pc.locator("#roomAdd").is_visible())
    shot(pc, "list-add")
    pc.keyboard.press("Escape")
    soon("Escape shuts it and leaves the page open", lambda: not pc.locator("#roomAdd").is_visible() and pc.locator("#lightSheet").is_visible())
    pc.reload()
    pc.wait_for_function("typeof openLights === 'function' && room.things.length > 2")
    pc.evaluate("document.querySelector('#showMe')?.classList.add('hidden'); openLights()")
    soon("List is still chosen after a reload", lambda: pc.locator(".room-row").count() >= 2)
    pc.click("[data-room-tab=map]")
    pc.wait_for_selector("#roomCanvas")

    # The cameras' live pictures above the lights (room-cams.js), to judge a light by while it is changed
    live = "[...document.querySelectorAll('.room-cam')].every((t) => t.querySelector('canvas').getBoundingClientRect().width > 100 && performance.now() - players.get(t.dataset.cam).frameAt < 1500)"
    soon("each camera's live picture is above the lights", lambda: pc.locator(".room-cam").count() == 2 and pc.evaluate(live))
    check("under the heading and over the lights", pc.evaluate("document.querySelector('#roomCams').getBoundingClientRect().bottom <= document.querySelector('#lightSheet .sheet-body').getBoundingClientRect().top"))
    place = pc.locator("#roomCams").bounding_box()
    pc.evaluate("document.querySelector('#lightSheet .sheet-body').scrollTop = 500")
    check("the page below scrolls", pc.evaluate("document.querySelector('#lightSheet .sheet-body').scrollTop") > 100)
    check("and the pictures stay where they are", pc.locator("#roomCams").bounding_box() == place and pc.locator(".room-cam").first.is_visible(), place)
    pc.evaluate("document.querySelector('#lightSheet .sheet-body').scrollTop = 0")
    small = pc.locator(".room-cam canvas").first.bounding_box()["width"]
    second = pc.locator(".room-cam").nth(1).get_attribute("data-cam")
    pc.locator(".room-cam").nth(1).click()
    soon("a press makes that picture large and puts the other away", lambda: pc.locator(".room-cam").count() == 1 and pc.locator(".room-cam").get_attribute("data-cam") == second
         and pc.locator(".room-cam").get_attribute("aria-pressed") == "true" and pc.locator(".room-cam canvas").bounding_box()["width"] > small * 1.5)
    check("the lights can still be reached under it", pc.evaluate("document.querySelector('#lightSheet .sheet-body').clientHeight") > 250)
    shot(pc, "cameras-large")
    pc.locator(".room-cam").click()
    soon("a second press brings them all back", lambda: pc.locator(".room-cam").count() == 2 and pc.evaluate(live))
    pc.wait_for_selector("#roomCanvas")
    check("the map still fits under them", (b := pc.locator(".room-map").bounding_box())["height"] + b["y"] <= 900 and b["width"] >= 300, b)
    shot(pc, "cameras")
    check("Cameras at the top says they are shown", pc.get_attribute("#roomCamsBtn", "aria-pressed") == "true")
    pc.click("#roomCamsBtn")
    soon("Cameras puts them away", lambda: not pc.locator("#roomCams").is_visible() and pc.get_attribute("#roomCamsBtn", "aria-pressed") == "false")
    pc.reload()
    pc.wait_for_function("typeof openLights === 'function' && room.things.length > 2 && state.cameras.length === 2")
    pc.evaluate("document.querySelector('#showMe')?.classList.add('hidden'); openLights()")
    pc.wait_for_selector("#roomCanvas")
    check("and they stay away after a reload", not pc.locator("#roomCams").is_visible() and pc.locator("#roomCamsBtn").is_visible())
    pc.click("#roomCamsBtn")
    soon("until Cameras is pressed again", lambda: pc.locator(".room-cam").count() == 2 and pc.evaluate(live))
    pc.click("#lightClose")
    soon("no picture is kept coming for a shut page", lambda: pc.locator(".room-cam").count() == 0 and pc.evaluate("[...players.values()].every((p) => [...p.views].every((v) => !v.canvas.closest('.room-cam')))"))
    pc.evaluate("openLights()")

    pi = screen(800, 480)
    soon("the map fits the Pi's screen", lambda: (b := pi.locator(".room-map").bounding_box())["height"] + b["y"] <= 480)      # once the sheet is up
    check("which is too low for the pictures as well, so they start away", not pi.locator("#roomCams").is_visible() and pi.get_attribute("#roomCamsBtn", "aria-pressed") == "false")
    pi.click("#roomCamsBtn")
    soon("and come with Cameras", lambda: pi.locator(".room-cam").count() == 2 and pi.locator(".room-cam canvas").first.bounding_box()["width"] > 100)
    shot(pi, "pi-cameras")
    pi.click("#roomCamsBtn")
    shot(pi, "pi")
    phone = screen(390, 844, has_touch=True, is_mobile=True)
    soon("a phone has the pictures too, side by side", lambda: phone.locator(".room-cam").count() == 2 and phone.evaluate("new Set([...document.querySelectorAll('.room-cam')].map((t) => Math.round(t.getBoundingClientRect().top))).size === 1"))
    check("and its heading is one line", phone.locator("#lightSheet .sheet-head").bounding_box()["height"] < 70, phone.locator("#lightSheet .sheet-head").bounding_box())
    check("nothing is wider than a phone", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    phone.tap(pin)
    phone.wait_for_selector(".room-open")
    check("nor with a card open", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    shot(phone, "phone")
    phone.tap(".room-shut") if phone.locator(".room-shut").count() else None
    phone.tap("[data-room-tab=list]")
    phone.wait_for_selector(".room-row")
    check("nor as a list", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    check("a line is tall enough for a finger", phone.locator(".room-row-head").first.bounding_box()["height"] >= 48)
    shot(phone, "phone-list")
    quick = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
    quick.on("pageerror", lambda e: errors.append(str(e)))
    held = []
    quick.route("**/api/drivers", held.append)      # the camera types are slow to come
    quick.add_init_script("localStorage.setItem('showMeSeen', '1')")
    quick.goto(BASE)
    quick.click("#camerasBtn")
    soon("a button works the instant the page opens", lambda: quick.locator("#manager").is_visible())      # it fades in
    for route in held:
        route.continue_()
    soon("and the cameras come with their types", lambda: quick.evaluate("state.cameras.length === 2 && state.drivers.length > 0"))
    check("no errors in any page", not errors, errors)
    browser.close()

sys.exit(1 if failed else 0)
