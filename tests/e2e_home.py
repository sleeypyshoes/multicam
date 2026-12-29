"""Home Assistant's lights in a browser, with a made-up Home Assistant. Not part of the pytest run. In an empty folder D:

    python tests/fake_home.py 8124
    python -m multicam --config D/config.json --port 8128
    python tests/e2e_home.py [http://127.0.0.1:8128] [http://127.0.0.1:8124] [screenshot folder]
"""
import os
import sys

from playwright.sync_api import sync_playwright

from fake_home import KEY

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8128"
HOUSE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8124"
SHOTS = sys.argv[3] if len(sys.argv) > 3 else None
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    errors, heard = [], []

    def screen(w, h):
        page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("websocket", lambda ws: ws.on("framereceived", lambda data: heard.append(str(data))))
        page.goto(BASE)
        page.wait_for_function("typeof openLights === 'function' && !!studio.home")
        page.evaluate("document.querySelector('#showMe')?.classList.add('hidden'); openLights()")
        return page

    def shot(page, name):
        if SHOTS:
            page.wait_for_timeout(400)
            page.screenshot(path=f"{SHOTS}/{name}.png")

    pc, phone = screen(1280, 860), screen(390, 844)
    pc.click("text=Add from Home Assistant")
    pc.fill("[name=address]", HOUSE)
    check("the link goes to their own Home Assistant", pc.get_attribute(".home-steps a", "href") == f"{HOUSE}/profile/security")
    pc.fill("[name=token]", "wrong" * 10)
    pc.click(".light-form >> text=Connect >> nth=-1")
    pc.wait_for_selector("text=doesn't accept the access key")
    check("a wrong key says so, and what was typed stays", pc.input_value("[name=address]") == HOUSE)
    shot(pc, "home-connect")
    phone.click("text=Add from Home Assistant")
    shot(phone, "home-connect-phone")
    phone.click(".light-form >> text=Cancel")
    pc.fill("[name=token]", KEY)
    pc.click(".light-form >> text=Connect >> nth=-1")
    pc.wait_for_selector("[data-entity]")
    check("the rooms are there, and only lights and plugs", pc.locator(".home-pick h4").all_inner_texts()[:2] == ["Hallway", "Studio"]
          and pc.locator("[data-entity^=lock]").count() == 0)
    pc.click("[data-entity='light.desk'] button")
    pc.wait_for_selector("[data-entity='light.desk'] .home-added")
    pc.click("[data-entity='light.strip'] button")
    pc.wait_for_selector("[data-entity='light.strip'] .home-added")
    pc.click("summary")
    pc.click("[data-entity='switch.softbox'] button")
    pc.wait_for_selector("[data-entity='switch.softbox'] .home-added")
    check("the plugs stay open while adding", pc.locator("details[open]").count() == 1)
    shot(pc, "home-pick")
    pc.click(".home-pick >> text=Done")
    if pc.evaluate("studio.setup"):
        pc.click("#lightTop >> text=Set up")
    pc.wait_for_function("studio.lights.length === 3 && studio.lights.every((l) => l.status === 'ok')")
    card = lambda page, name: page.locator("#lightCards .light-card", has_text=name)

    def opened(page, name):
        page.locator(".room-card", has_text=name).click()
        card(page, name).wait_for()
        return card(page, name).locator("input:not(.room-where input)").count()
    check("a plug has no sliders, a lamp has", (opened(pc, "Softbox plug"), opened(pc, "Desk lamp")) == (0, 2))
    card(pc, "Desk lamp").locator(".light-head .toggle").click()
    phone.wait_for_function("studio.lights.find((l) => l.name === 'Desk lamp').state.on")
    opened(phone, "Desk lamp")
    card(phone, "Desk lamp").locator("[data-key=brightness]").fill("80")
    pc.wait_for_function("studio.lights.find((l) => l.name === 'Desk lamp').state.brightness === 80")
    check("computer and phone show the same", True)
    pc.wait_for_timeout(6500)
    shot(pc, "home-lights")
    shot(phone, "home-lights-phone")
    check("nothing is wider than the phone", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))

    # In a scene
    made = pc.evaluate("""async () => {
      const go = (path, body) => fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((r) => r.json());
      const it = await go('/api/scenes', { name: 'Interview', lights: true, kit: false, live: false, seconds: 1 });
      await go('/api/lights/all', { on: false });
      return it; }""")
    pc.wait_for_function("studio.lights.every((l) => !l.state.on)")
    pc.wait_for_timeout(1200)
    pc.evaluate("(id) => fetch(`/api/scenes/${id}/go`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })", made["id"])
    pc.wait_for_function("studio.lights.find((l) => l.name === 'Desk lamp').state.on && studio.lights.find((l) => l.name === 'Desk lamp').state.brightness === 80")
    pc.wait_for_function("scenes.all.every((s) => sceneRows(s).every((r) => r.state === 'ok'))")
    check("a scene brings the lamps back, and says it is set", True)

    pc.click("#lightTop >> text=Set up")
    card(pc, "Desk lamp").locator("text=Change").click()
    check("what it can do isn't asked", pc.locator("#lightCards [name=kind]").count() == 0)
    pc.click("#lightCards >> text=Cancel")
    pc.click("text=Add from Home Assistant")
    pc.wait_for_selector("[data-entity]")
    pc.click("text=Disconnect")
    pc.click("#askYes")
    pc.wait_for_function("studio.lights.length === 0 && !studio.home.linked")
    check("disconnected, its lights are gone", True)
    check("the key was never sent to a page", not any(KEY in h for h in heard))
    check("no errors on any page", not errors, errors)
    browser.close()
sys.exit(1 if failed else 0)
