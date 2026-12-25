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
    cards = pc.locator(".light-card")
    check("two lights, and only the colour one has colour", cards.count() == 2 and cards.nth(0).locator(".light-mode").count() == 1
          and cards.nth(1).locator(".light-mode").count() == 0)

    pc.wait_for_function("studio.lights[0].battery")
    check("a battery's level and time left", "Battery 64%, about 1h 30m left" in cards.nth(0).inner_text() and "Battery" not in cards.nth(1).inner_text(),
          cards.nth(0).inner_text())
    pc.evaluate("""() => { const was = studio.lights[0].battery, tell = (battery) => takeLights({ ...studio, lights: studio.lights.map((l, i) => i ? l : { ...l, battery }) });
      window.toasts = 0; const real = toast; toast = (...a) => { window.toasts++; real(...a); };
      const low = { percent: 12, minutes: 10, charging: false, low: true }; tell(low); tell({ ...low, percent: 11 }); toast = real; window.wasBattery = was; }""")
    check("a low battery is said once, and shown", pc.evaluate("window.toasts") == 1 and "Battery low, 11%, about 10m left" in cards.nth(0).inner_text(),
          cards.nth(0).inner_text())
    shot(pc, "lights-low")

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
    practice = browser.new_page()
    practice.goto(BASE + "/practice/")
    check("not in the practice", not practice.is_visible("#lightsBtn"))
    check("no errors on any page", not errors, errors)
    browser.close()
sys.exit(1 if failed else 0)
