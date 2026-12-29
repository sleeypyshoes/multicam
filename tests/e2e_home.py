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
    # Home Assistant is connected inside Add a device, not in Set up or Settings
    add = lambda page: page.locator("#lightAdd, #lightTop").locator("text=Add a device").first.click()
    add(pc)
    check("not connected yet, the sheet opens on Home Assistant and asks for it there", pc.locator("#roomAdd [data-add-tab=home][aria-pressed=true]").count() == 1
          and pc.locator("#roomAdd [name=address]").count() == 1 and pc.locator("#lightSheet >> text=Add from Home Assistant").count() == 0)
    pc.fill("[name=address]", HOUSE)
    check("the link goes to their own Home Assistant", pc.get_attribute(".home-steps a", "href") == f"{HOUSE}/profile/security")
    pc.fill("[name=token]", "wrong" * 10)
    pc.click(".light-form >> text=Connect >> nth=-1")
    pc.wait_for_selector("text=doesn't accept the access key")
    check("a wrong key says so, and what was typed stays", pc.input_value("[name=address]") == HOUSE)
    shot(pc, "home-connect")
    add(phone)
    shot(phone, "home-connect-phone")
    phone.click(".light-form >> text=Cancel")
    pc.fill("[name=token]", KEY)
    pc.click(".light-form >> text=Connect >> nth=-1")
    pc.wait_for_selector("[data-entity]")
    rooms = pc.locator("#roomAdd .room-found-area h3").all_inner_texts()
    check("once connected the list is there in the same sheet, by room, with no locks", rooms[:2] == ["Hallway", "Studio"] and pc.locator("[data-entity^=lock]").count() == 0, str(rooms))
    for entity in ("light.desk", "light.strip", "switch.softbox"):
        pc.click(f"#roomAdd [data-entity='{entity}'] button")
        pc.wait_for_selector(f"#roomAdd [data-entity='{entity}'] .room-added")
    shot(pc, "home-pick")
    pc.click("#roomAdd .room-add-foot >> text=Done")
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

    # Blinds, a fan and air conditioning
    add(pc)
    pc.wait_for_selector("#roomAdd [data-entity]", state="attached")
    check("no garage door, no gate and no heating is offered", pc.locator("[data-entity='cover.garage'], [data-entity='cover.side'], [data-entity='climate.heating']").count() == 0)
    shot(pc, "home-air-pick")
    for entity in ("cover.window", "fan.studio", "climate.studio"):
        pc.click(f"#roomAdd [data-entity='{entity}'] >> text=Add")
        pc.wait_for_selector(f"#roomAdd [data-entity='{entity}'] >> text=Added")
    pc.click("#roomAdd .room-add-foot >> text=Done")
    pc.wait_for_function("studio.air.length === 3 && studio.air.every((x) => x.state)")
    check("the blind is on the map, the fan isn't", pc.evaluate("onMap().filter((t) => ['blind', 'fan', 'air'].includes(t.kind)).map((t) => t.kind).join()") == "blind")
    opened(pc, "Window blind")
    blind = card(pc, "Window blind")
    blind.locator("[data-key=air-open]").fill("30")
    blind.locator("[data-key=air-open]").dispatch_event("change")
    pc.wait_for_function("studio.air.find((x) => x.kind === 'blind').moving === 'closing'")
    shot(pc, "home-blind")
    pc.wait_for_function("(() => { const x = studio.air.find((a) => a.kind === 'blind'); return x.state.open === 30 && !x.to; })()")
    phone.wait_for_function("studio.air.find((x) => x.kind === 'blind')?.state.open === 30")
    check("a blind goes where it is told, and both screens say so", True)
    pc.click("text=3D")
    pc.wait_for_timeout(900)
    shot(pc, "home-blind-3d")
    pc.click("text=From above")
    opened(phone, "Air conditioning")
    card(phone, "Air conditioning").locator(".toggle", has_text="Off").click()
    phone.wait_for_function("studio.air.find((x) => x.kind === 'air').state.on")
    shot(phone, "home-air-phone")
    check("still nothing is wider than the phone", phone.evaluate("document.querySelector('.light-body').scrollWidth <= document.querySelector('.light-body').clientWidth"))
    pc.click("text=Save this look")
    pc.fill("[name=look]", "Dark")
    pc.uncheck(".scene-keeps label:has-text('Studio fan') input")
    pc.uncheck(".scene-keeps label:has-text('Air conditioning') input")
    shot(pc, "home-look-ticks")
    pc.click("text=Save look")
    pc.wait_for_function("studio.looks.some((l) => l.name === 'Dark')")
    check("a look has only what was ticked", pc.evaluate("Object.values(studio.looks.find((l) => l.name === 'Dark').air).map((s) => `${s.kind} ${s.open}`).join()") == "blind 30")
    blind.get_by_role("button", name="Open", exact=True).click()
    pc.wait_for_function("(() => { const x = studio.air.find((a) => a.kind === 'blind'); return x.state.open === 100 && !x.to; })()")
    pc.click("#lightLooks >> text=Dark")
    pc.wait_for_selector("text=Window blind is closing")
    pc.wait_for_function("(() => { const x = studio.air.find((a) => a.kind === 'blind'); return x.state.open === 30 && !x.to; })()")
    check("the look closes the blind, and says so", True)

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

    # Add a device (room-list.js): one sheet for all that Home Assistant has, with a search and a kind to narrow it by
    pc.click("#lightTop >> text=Add a device")
    pc.wait_for_selector("#roomAdd .room-found")
    seen = lambda: [r.get_attribute("data-entity") for r in pc.locator("#roomAdd .room-found:visible").all()]
    check("Add a device opens on Home Assistant", pc.locator("#roomAdd [data-add-tab=home]").get_attribute("aria-pressed") == "true")
    check("with blinds, fans and air conditioning as well as lamps", {"cover.window", "fan.studio", "climate.studio", "light.hall"} <= set(seen()), seen())
    check("and never a garage door or a lock", not any(e.startswith(("lock.", "cover.garage")) for e in seen()), seen())
    check("what is already here says Added", "Added" in pc.locator("#roomAdd [data-entity='light.desk']").inner_text())
    pc.fill("#roomAdd .room-find", "blind")
    check("typing narrows it", seen() == ["cover.window"], seen())
    pc.fill("#roomAdd .room-find", "zzzz")
    check("and says when nothing fits", pc.locator("#roomAdd .room-found-none").is_visible() and not seen())
    pc.fill("#roomAdd .room-find", "")
    pc.click("#roomAdd [data-add-kind=air]")
    check("a kind narrows it too", set(seen()) == {"fan.studio", "climate.studio"}, seen())
    pc.click("#roomAdd [data-add-kind=blind]")
    check("blinds are a kind of their own", set(seen()) == {"cover.window", "cover.curtain", "cover.who_knows"}, seen())
    shot(pc, "home-add-a-device")
    pc.get_by_role("button", name="Add Curtain", exact=True).click()
    pc.wait_for_function("studio.air.some((a) => a.name === 'Curtain')")
    pc.get_by_role("button", name="Undo adding Curtain").wait_for()
    check("Add brings it in, and the row says Added", "Added" in pc.locator("#roomAdd [data-entity='cover.curtain']").inner_text())
    check("the kind chosen is still chosen", set(seen()) == {"cover.window", "cover.curtain", "cover.who_knows"}, seen())
    pc.get_by_role("button", name="Undo adding Curtain").click()
    pc.wait_for_function("!studio.air.some((a) => a.name === 'Curtain')")
    pc.get_by_role("button", name="Add Curtain", exact=True).wait_for()
    check("Undo takes it out again", True)
    # A blind that Home Assistant doesn't describe is listed, and asks what it is before it is added
    unsure = pc.locator("#roomAdd [data-entity='cover.who_knows']")
    check("a cover that doesn't say what it is, is listed as that", "doesn't say what this is" in unsure.inner_text(), unsure.inner_text())
    pc.get_by_role("button", name="Add Something that opens", exact=True).click()
    pc.wait_for_selector("#ask:not(.hidden)")
    check("adding it asks first, over the sheet", "blind or a curtain" in pc.inner_text("#askText") and pc.evaluate("(() => { const b = document.querySelector('#askYes').getBoundingClientRect(); return document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)?.id === 'askYes'; })()"), pc.inner_text("#askText"))
    pc.click("#askNo")
    pc.wait_for_timeout(300)
    check("No adds nothing", not pc.evaluate("studio.air.some((a) => a.name === 'Something that opens')") and "Added" not in unsure.inner_text())
    pc.get_by_role("button", name="Add Something that opens", exact=True).click()
    pc.click("#askYes")
    pc.wait_for_function("studio.air.some((a) => a.name === 'Something that opens' && a.kind === 'blind')")
    check("Yes adds it as a blind", True)
    pc.get_by_role("button", name="Undo adding Something that opens").click()
    pc.wait_for_function("!studio.air.some((a) => a.name === 'Something that opens')")
    # A laptop's window is short, and a real home has a long list: the sheet stays inside the window and its list scrolls
    pc.click("#roomAdd [data-add-kind=all]")
    pc.set_viewport_size({"width": 1280, "height": 520})
    inside = "(() => { const r = document.querySelector('#roomAdd .room-add-panel').getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; })()"
    check("in a short window the sheet stays inside it", pc.evaluate(inside), pc.evaluate("JSON.stringify(document.querySelector('#roomAdd .room-add-panel').getBoundingClientRect())"))
    check("and the list is longer than its box, so it scrolls", pc.evaluate("(() => { const b = document.querySelector('#roomAdd .room-add-body'); return b.scrollHeight > b.clientHeight + 40; })()"))
    last = pc.locator("#roomAdd .room-found:visible").last
    pc.locator("#roomAdd .room-add-body").hover()
    pc.mouse.wheel(0, 5000)
    pc.wait_for_function("document.querySelector('#roomAdd .room-add-body').scrollTop > 40")
    box, body = last.bounding_box(), pc.locator("#roomAdd .room-add-body").bounding_box()
    check("the wheel brings the last device into view", box["y"] >= body["y"] - 1 and box["y"] + box["height"] <= body["y"] + body["height"] + 1 and box["y"] + box["height"] <= 520, (box, body))
    check("and Done is still on the screen", pc.locator("#roomAdd >> text=Done").bounding_box()["y"] + 20 <= 520)
    sliding = "document.getAnimations().filter((a) => a.animationName === 'room-opens').length"
    pc.wait_for_timeout(300)
    check("nothing is sliding in once the sheet is open", pc.evaluate(sliding) == 0)
    low = pc.locator("#roomAdd .room-found:visible:not([data-kind=plug]) >> role=button[name=/^Add /]").last
    name = low.get_attribute("aria-label")[4:]
    low.scroll_into_view_if_needed()
    was = pc.evaluate("document.querySelector('#roomAdd .room-add-body').scrollTop")
    pc.evaluate("window.slid = 0; document.addEventListener('animationstart', (e) => { if (e.animationName === 'room-opens') window.slid++; })")
    low.click()
    if pc.locator("#ask:not(.hidden)").count():
        pc.click("#askYes")
    pc.get_by_role("button", name=f"Undo adding {name}").wait_for()
    now = pc.evaluate("document.querySelector('#roomAdd .room-add-body').scrollTop")
    check("adding one far down leaves the list where it was", was > 40 and abs(now - was) <= 2, (was, now))
    check("and the sheet doesn't slide in again", pc.evaluate("window.slid") == 0, pc.evaluate("window.slid"))
    check("and the keyboard stays on that device", pc.evaluate("document.activeElement.closest('.room-found')?.querySelector('strong')?.textContent") == name, pc.evaluate("document.activeElement.outerHTML.slice(0, 120)"))
    pc.get_by_role("button", name=f"Undo adding {name}").click()
    pc.get_by_role("button", name=f"Add {name}", exact=True).wait_for()
    shot(pc, "home-add-a-device-short-window")
    for tab in ("near", "strip", "home"):
        pc.click(f"#roomAdd [data-add-tab={tab}]")
        pc.wait_for_timeout(200)
        check(f"the {tab} tab stays inside a short window too", pc.evaluate(inside))
    pc.set_viewport_size({"width": 1280, "height": 860})
    pc.click("#roomAdd [data-add-tab=strip]")
    check("the LED strip tab offers a strip", pc.locator("#roomAdd >> text=Add an LED strip").count() == 1)
    pc.click("#roomAdd >> text=Done")
    pc.click("[data-room-tab=list]")
    blind = pc.locator(".room-row", has_text="Window blind")
    blind.wait_for()
    check("the blind is a line in the list, under Blinds and air", pc.locator(".room-group[data-group=air] .room-row", has_text="Window blind").count() == 1)
    check("which says where it comes from", "Home Assistant" in blind.locator(".room-from").inner_text())
    blind.locator(".room-quick input").fill("40")
    blind.locator(".room-quick input").dispatch_event("change")
    pc.wait_for_function("studio.air.find((a) => a.name === 'Window blind')?.state.open === 40")
    check("its slider moves the blind", True)
    blind.locator(".room-dots").click()
    pc.locator("#roomMenu button", has_text="Close").first.click()
    pc.wait_for_function("studio.air.find((a) => a.name === 'Window blind')?.state.open === 0")
    check("and the menu closes it", True)
    shot(pc, "home-list")
    pc.evaluate("document.querySelectorAll('#toasts > *').forEach((t) => t.remove())")      # the notes from all the adding above lie over the menu
    blind.locator(".room-dots").click()
    pc.click("#roomMenu >> text=Remove")
    pc.click("#askYes")
    pc.wait_for_function("!studio.air.some((a) => a.name === 'Window blind')")
    check("Remove in the menu asks, then takes it out", True)
    pc.click("[data-room-tab=map]")

    pc.click("#lightTop >> text=Set up")
    card(pc, "Desk lamp").locator("text=Change").click()
    check("what it can do isn't asked", pc.locator("#lightCards [name=kind]").count() == 0)
    pc.click("#lightCards >> text=Cancel")
    check("Set up has nothing of its own to add with", pc.locator("#lightAdd button").count() == 0)
    pc.click("#lightTop >> text=Set up")
    add(pc)
    pc.wait_for_selector("#roomAdd [data-entity]")
    pc.click("#roomAdd >> text=Disconnect")
    pc.click("#askYes")
    pc.wait_for_function("studio.lights.length === 0 && !studio.home.linked")
    check("disconnected, its lights are gone", True)
    check("the key was never sent to a page", not any(KEY in h for h in heard))
    check("no errors on any page", not errors, errors)
    browser.close()
sys.exit(1 if failed else 0)
