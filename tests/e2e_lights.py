"""Studio lights in a browser, with pretend lights. Not part of the pytest run:

    python -m multicam --demo 4 --port 8127
    python tests/e2e_lights.py [http://127.0.0.1:8127] [screenshot folder]
"""
import os
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8127"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))   # CHROMIUM: another browser than Playwright's own
    errors = []

    def screen(w, h, scale=1):
        page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.wait_for_function("typeof state !== 'undefined' && state.cameras.length > 0")
        page.evaluate("document.querySelector('#showMe').classList.add('hidden')")
        return page

    def shot(page, name):
        if SHOTS:
            page.wait_for_timeout(400)
            page.screenshot(path=f"{SHOTS}/{name}.png")

    pc, phone = screen(1280, 800, 2), screen(390, 844, 2)
    pc.click("#lightsBtn")
    shot(pc, "lights-none")
    for name, kind in (("Key", "colour"), ("Back", "white")):
        if pc.locator("#lightTop >> text=Set up").count():
            pc.click("#lightTop >> text=Set up")
        pc.click("text=Add a light")
        row = pc.locator(".light-add .cam-row", has_text=kind)
        row.locator("button").click()
        pc.fill(".light-form [name=light]", name)
        pc.select_option(".light-form [name=kind]", kind)
        pc.click(".light-form >> text=Add light")
        pc.wait_for_function("(n) => studio.lights.some((l) => l.name === n)", arg=name)
        if pc.evaluate("studio.setup"):
            pc.click("#lightTop >> text=Set up")
    cards = pc.locator("#lightCards .light-card")
    pc.locator(".room-card", has_text="Back").click()
    white = cards.count() == 1 and cards.nth(0).locator(".light-mode").count() == 0
    pc.locator(".room-card", has_text="Key").click()
    check("one card opens at a time, and only the colour light has colour", white and cards.count() == 1 and cards.nth(0).locator(".light-mode").count() == 1)

    asked = []
    pc.on("request", lambda r: asked.append(r.url) if r.url.endswith("/state") else None)
    slider = cards.nth(0).locator("[data-key=brightness]")
    box = slider.bounding_box()
    pc.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pc.mouse.down()
    for i in range(40):
        pc.mouse.move(box["x"] + box["width"] * (.5 + i / 100), box["y"] + box["height"] / 2)
    held = slider.evaluate("(e) => e.isConnected") and pc.evaluate("studio.dragging !== ''")
    pc.mouse.up()
    check("a slider isn't replaced under the finger", held)
    phone.evaluate("openLights()")
    phone.wait_for_function("studio.lights[0]?.state.brightness > 80", timeout=4000)
    check("the phone follows", True)
    check("the last value is what stays", pc.evaluate("studio.lights[0].state.brightness") == int(slider.input_value()), slider.input_value())

    cards.nth(0).locator("text=Colour").first.click()
    pc.wait_for_selector("[data-key=hue]")
    cards.nth(0).locator("[data-key=hue]").fill("210")
    pc.wait_for_function("studio.lights[0].state.hue === 210")
    pc.click("text=Save this look")
    pc.fill("[name=look]", "Blue <b>key</b>")
    pc.fill("[name=project]", "Bike review")
    phone.click("text=All off")
    pc.wait_for_function("studio.lights.every((l) => !l.state.on)")
    check("typing isn't lost when another screen changes a light", pc.input_value("[name=look]") == "Blue <b>key</b>")
    phone.click("text=All on")
    pc.wait_for_function("studio.lights.every((l) => l.state.on)")
    pc.click("text=Save look")
    pc.wait_for_function("studio.looks.length === 1")
    check("a name is text, never markup", pc.locator("#lightLooks b").count() == 0)
    phone.click("text=All off")
    pc.wait_for_function("studio.lights.every((l) => !l.state.on)")
    pc.click("#lightLooks >> text=Blue")
    pc.wait_for_function("studio.lights.every((l) => l.state.on) && studio.lights[0].state.hue === 210")
    check("a look brings everything back", True)
    pc.click("text=Save this look")
    pc.fill("[name=look]", "blue <B>key</b>")
    pc.fill("[name=project]", "Bike review")
    pc.click("text=Save look")
    pc.wait_for_selector("#ask:not(.hidden)")
    check("asks before it replaces a look", "already" in pc.inner_text("#askText"))
    pc.click("#askNo")
    pc.click("#lightLooks >> text=Cancel")
    pc.wait_for_timeout(5000)      # messages go
    shot(pc, "lights-pc")
    shot(phone, "lights-phone")
    check("nothing is wider than the phone", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    pi = screen(800, 480)
    pi.evaluate("openLights()")
    shot(pi, "lights-pi")
    pi.keyboard.press("Escape")
    check("Escape closes it", not pi.evaluate("lightsOpen()"))
    shot(pi, "pi-bar")

    looks = "studio.looks.map((l) => l.name).sort().join()"
    before = pc.evaluate(looks)
    first = pc.evaluate("lookRows() && studio.looks[0].name")
    pc.click("#lightLooks >> text=Change or delete")
    shot(pc, "lights-looks-pc")
    look = pc.locator("#lightLooks .light-card", has=pc.locator(f"[aria-label='Name of {first}']"))
    look.locator("[name=name]").fill("Renamed look")
    look.locator("text=Rename").click()
    pc.wait_for_function("studio.looks[0].name === 'Renamed look'")
    pc.locator("[aria-label='Delete the look Renamed look']").click()
    pc.wait_for_function("!studio.looks.some((l) => l.name === 'Renamed look')")
    pc.locator(".toast .undo").click()
    pc.wait_for_function("studio.looks.some((l) => l.name === 'Renamed look')")
    check("a look is renamed, deleted and back with Undo", pc.evaluate(looks) == ",".join(sorted("Renamed look" if n == first else n for n in before.split(","))))
    pc.click("#lightLooks >> text=Done")
    pc.click("#lightTop >> text=Set up")
    shot(pc, "lights-setup")
    was = pc.evaluate("studio.lights[0].kind")
    cards.nth(0).locator("text=Change").click()
    check("the form shows what the light can do now", pc.input_value("#lightCards [name=kind]") == was)
    other = "white" if was == "colour" else "colour"
    pc.select_option("#lightCards [name=kind]", other)
    pc.click("#lightCards >> text=Save")
    pc.wait_for_function("k => studio.lights[0].kind === k && !studio.renaming", arg=other)
    check("what a light can do can be put right", True)
    cards.nth(1).locator("text=Remove").click()
    pc.click("#askYes")
    pc.wait_for_function("studio.lights.length === 1")
    check("a light can be removed", True)
    pc.click("#lightTop >> text=Set up")      # batteries need no Set up, as Studio's Set up is another page
    pc.click("text=Add a battery")
    pc.wait_for_function("batteries.found?.length === 2")
    check("looking adds nothing", pc.evaluate("studio.batteries.length") == 0)
    shot(pc, "batteries-add")
    form = pc.locator("[data-found]")
    camera = pc.evaluate("state.cameras[0].id")
    form.nth(0).locator("[name=battery]").fill("<i>Shelf</i>")
    form.nth(0).locator("select").select_option(camera)
    form.nth(0).locator("text=Add it").click()
    pc.wait_for_function("studio.batteries.length === 1 && document.querySelectorAll('[data-found]').length === 1")
    check("the name and the match of a new one are kept", pc.evaluate("[studio.batteries[0].name, studio.batteries[0].powers]") == ["<i>Shelf</i>", camera])
    check("the other one still has its form", form.nth(0).locator("[name=battery]").input_value() == "Spare 2")
    form.nth(0).locator("text=Add it").click()
    pc.wait_for_function("studio.batteries.length === 2")
    check("one that is low when it is added isn't warned of too", pc.locator(".toast.warning").count() == 0)
    pc.click("#batteryPanel >> text=Done")
    rows = pc.locator("[data-battery]")
    check("two batteries, the low one says so", "92%" in rows.nth(0).inner_text() and "Powers" in rows.nth(0).inner_text() and "Low, charge it" in rows.nth(1).inner_text()
          and "A spare" in rows.nth(1).inner_text(), rows.nth(1).inner_text())
    check("a battery's name is text", "<i>Shelf</i>" in rows.nth(0).inner_text())
    rows.nth(1).click()
    check("the panel is in view, down the page", pc.evaluate("(() => { const p = document.querySelector('#batteryPanel').getBoundingClientRect(), s = document.querySelector('#lightSheet .light-body').getBoundingClientRect(); return p.top >= s.top - 1 && (p.bottom <= s.bottom + 1 || p.top <= s.top + 1); })()"), pc.evaluate("[document.querySelector('#lightSheet .light-body').getBoundingClientRect().top, document.querySelector('#batteryPanel').getBoundingClientRect().top, document.querySelector('#batteryPanel').getBoundingClientRect().bottom, document.querySelector('#lightSheet .light-body').getBoundingClientRect().bottom]"))
    pc.fill("#batteryPanel [name=battery]", "Key V-lock")
    pc.locator(".battery-pick", has_text=pc.evaluate("studio.lights[0].name")).click()
    check("a choice keeps the name that was typed", pc.input_value("#batteryPanel [name=battery]") == "Key V-lock")
    shot(pc, "batteries-change")
    pc.locator(".battery-pick", has_text="has <i>Shelf</i>").click()
    check("it says what becomes of the other one", "<i>Shelf</i> becomes a spare" in pc.inner_text("#batteryPanel"))
    pc.locator(".battery-pick", has_text=pc.evaluate("studio.lights[0].name")).click()
    pc.click("#batteryPanel >> text=Save")
    pc.wait_for_function("studio.batteries[1].name === 'Key V-lock' && studio.batteries[1].powers === studio.lights[0].id && !batteries.open")
    check("the light it powers shows its charge", "Key V-lock: 12%, low" in pc.inner_text("#lightCards"), pc.inner_text("#lightCards"))
    rows.nth(0).click()
    pc.click("#batteryPanel >> text=Remove")
    pc.wait_for_function("studio.batteries.length === 1")
    pc.click(".toast:has-text('off your list') .undo")
    pc.wait_for_function("studio.batteries.length === 2")
    check("a removed one comes back with Undo, in its place", pc.evaluate("studio.batteries[0].name") == "<i>Shelf</i>")
    pc.evaluate("""() => { const tell = (percent, missed = false) => takeLights({ ...studio, batteries: studio.batteries.map((b, i) => i ? b : { ...b, percent, missed, low: percent <= 15 && !missed }) });
      const real = toast; window.said = []; toast = (words, ...more) => { window.said.push(words); real(words, ...more); }; tell(14); tell(13); tell(13, true); tell(12); toast = real; }""")
    check("one that gets low is said once, with what it is on, also if it isn't heard for a while", pc.evaluate("window.said") == [f"<i>Shelf</i>, on {pc.evaluate('state.cameras[0].name')}, is at 14%"], pc.evaluate("window.said"))
    shot(pc, "batteries-low")
    pc.click("#lightClose")
    pc.click(".toast.warning .undo")
    check("Show it opens that one", pc.is_visible("#batteryPanel") and pc.evaluate("batteries.open === studio.batteries[0].id"))
    pc.click("#batteryPanel >> text=Cancel")
    pc.route("**/api/batteries/pi", lambda r: r.fulfill(json={"battery": {"percent": 88, "plugged": True, "low": False, "minutes_left": None}}))
    pc.evaluate("askPiBattery()")
    pc.wait_for_selector("#piBattery")
    check("the Pi's own battery is there to see", "88%" in pc.inner_text("#piBattery") and "On power" in pc.inner_text("#piBattery") and "3," in pc.inner_text(".battery-top"), pc.inner_text(".battery-top"))
    pc.click(".battery-top >> text=Batteries")
    check("the group folds", pc.locator(".battery-card").count() == 0)
    pc.click(".battery-top >> text=Batteries")
    pc.locator("#lightBatteries").scroll_into_view_if_needed()
    shot(pc, "batteries-room")
    pc.locator("[data-battery]").nth(0).click()
    check("in the room the panel takes the place of the list", not pc.is_visible("#lightCards") and pc.is_visible("#batteryPanel") and pc.is_visible("#roomMap"))
    shot(pc, "batteries-room-change")
    pc.click(".battery-back")
    check("and the arrow brings the list back", pc.is_visible("#lightCards") and not pc.is_visible("#batteryPanel"))
    phone.locator("#lightBatteries").scroll_into_view_if_needed()
    shot(phone, "batteries-phone")
    phone.locator("[data-battery]").nth(1).click()
    check("on a phone the panel takes the place of the cards", not phone.is_visible("#batteryList") and phone.is_visible("#batteryPanel"))
    shot(phone, "batteries-phone-change")
    practice = browser.new_page()
    practice.goto(BASE + "/practice/")
    check("not in the practice", not practice.is_visible("#lightsBtn"))
    check("no errors on any page", not errors, errors)
    browser.close()
sys.exit(1 if failed else 0)
