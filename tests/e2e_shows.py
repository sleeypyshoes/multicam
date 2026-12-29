"""LED strips, animations and where they are in the room, in a browser, with a made-up controller and house. Not part of the pytest run. In an
empty folder D:

    python tests/fake_wled.py 8126
    python tests/fake_home.py 8124 http://127.0.0.1:8126
    python -m multicam --config D/config.json --port 8128
    python tests/e2e_shows.py [http://127.0.0.1:8128] [http://127.0.0.1:8124] [http://127.0.0.1:8126] [screenshot folder]
"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

from fake_home import KEY

BASE, HOUSE, ROW = [sys.argv[i] if len(sys.argv) > i else f"http://127.0.0.1:{port}" for i, port in ((1, 8128), (2, 8124), (3, 8126))]
SHOTS = sys.argv[4] if len(sys.argv) > 4 else None
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


def call(method, path, body=None):
    asked = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json", "Origin": BASE}, method=method)
    return json.load(urllib.request.urlopen(asked))


def row(what="json/state"):
    return json.load(urllib.request.urlopen(f"{ROW}/{what}"))


def soon(name, true, detail=lambda: ""):
    until = time.monotonic() + 6
    while time.monotonic() < until and not true():
        time.sleep(0.1)
    check(name, true(), detail())


call("POST", "/api/lights/home", {"url": HOUSE, "token": KEY})
for entity in ("light.wled_1", "light.desk"):
    call("POST", "/api/lights/home/add", {"entity": entity})

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    errors = []

    def screen(w, h):
        page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.wait_for_function("typeof openLights === 'function' && !!studio.home")
        page.evaluate("document.querySelector('#showMe')?.classList.add('hidden'); openLights()")
        return page

    def shot(page, name, of=None):
        if SHOTS:
            page.wait_for_timeout(400)
            if of:
                page.locator(of).scroll_into_view_if_needed()
            page.screenshot(path=f"{SHOTS}/{name}.png")

    pc = screen(1280, 900)
    pc.locator("#lightAdd, #lightTop").locator("text=Add a device").first.click()
    pc.click("#roomAdd [data-add-tab=strip]")
    check("the LED strip tab asks for the controller straight away", pc.evaluate("document.activeElement?.name") == "controller" or pc.locator("#roomAdd [name=controller]").count() == 1)
    pc.fill("[name=controller]", ROW)
    pc.click(".light-form >> text=Look")
    pc.wait_for_selector("text=Shelf strips 1")
    check("one that came from Home Assistant counts as added", pc.locator(".home-pick .home-added").count() == 1)
    pc.click("[aria-label='Add Shelf strips 1']")
    pc.wait_for_selector(".home-pick .home-added >> nth=1")
    pc.click(".home-pick >> text=Done")
    pc.click("#roomAdd .room-add-foot >> text=Done")
    pc.click("#lightTop >> text=Set up")
    pc.wait_for_selector(".light-cut >> nth=1")
    shot(pc, "strip-set-up")
    pc.locator(".light-cut").last.locator("[name=last]").fill("70")
    pc.locator(".light-cut").last.locator("text=Set").click()
    soon("a strip can be made shorter", lambda: row()["seg"][0]["stop"] == 70)
    pc.click("#lightTop >> text=Set up")

    lights = call("GET", "/api/lights")["lights"]
    strip, lamp, other = lights
    card = pc.locator(f"[data-light='{strip['id']}']")
    seen = {}
    for one in (lamp, other, strip):
        pc.locator(f".room-card[data-thing='{one['id']}']").click()
        pc.locator(f"[data-light='{one['id']}']").wait_for()
        seen[one["id"]] = pc.locator("[data-effect]").count()
    check("only strips have effects", seen == {strip["id"]: 1, other["id"]: 1, lamp["id"]: 0}, seen)
    card.locator("[data-effect]").select_option("Candle")
    soon("choosing an effect sets it", lambda: row()["seg"][1]["fx"] == 3)
    card.locator("[data-key=speed]").wait_for()
    check("its own first speed shows", card.locator("[data-key=speed]").input_value() == "38", card.locator("[data-key=speed]").input_value())
    card.locator("[data-key=speed]").fill("12")
    soon("a slider sets its speed", lambda: row()["seg"][1]["sx"] == 31)
    card.locator("input[type=color]").fill("#ff5533")
    soon("a second colour in the effect", lambda: row()["seg"][1]["col"][1] == [255, 85, 51], lambda: row()["seg"][1]["col"])
    card.locator(".light-more:not(.room-where) summary").click()
    card.locator("text=Turn round").click()
    soon("the other way round", lambda: row()["seg"][1]["rev"] is True)
    check("More stays open", card.locator(".light-more:not(.room-where)").get_attribute("open") is not None)
    shot(pc, "strip-effect")
    time.sleep(3.2)         # changes to the same light close together count as one
    card.locator("text=Hold still").click()
    soon("held still", lambda: row()["seg"][1]["frz"] is True)
    pc.click("text=Put it back")
    soon("Put it back undoes the last thing", lambda: row()["seg"][1]["frz"] is False and row()["seg"][1]["rev"] is True and row()["seg"][1]["fx"] == 3)
    # changing one's mind: the effect that was there comes back as it was, and an effect can be taken off
    card.locator("[data-effect]").select_option("Blink")
    soon("another effect is tried", lambda: row()["seg"][1]["fx"] == 1, lambda: row()["seg"][1])
    card.locator("text=Cancel, back to Candle").click()
    soon("Cancel brings the first back as it was", lambda: (lambda s: s["fx"] == 3 and s["sx"] == 31 and s["rev"])(row()["seg"][1]), lambda: row()["seg"][1])
    soon("and there is nothing left to cancel", lambda: card.locator("text=Cancel, back").count() == 0)
    card.locator("text=No effect").click()
    soon("No effect takes it off", lambda: row()["seg"][1]["fx"] == 0)
    check("the list says None", card.locator("[data-effect] option:checked").inner_text() == "None")
    card.locator("[data-effect]").select_option("Candle")
    soon("and it can be chosen again", lambda: row()["seg"][1]["fx"] == 3)

    call("POST", f"/api/lights/{lamp['id']}/state", {"on": True, "brightness": 60, "mode": "colour", "hue": 20, "saturation": 90})
    pc.click(".show-motions >> text=Travelling glow")
    pc.wait_for_selector(".show-now")
    soon("a glow paints the strips LED by LED", lambda: len(set(row("leds")[81:164])) > 5)
    check("the lamp is in it", pc.locator("#lightShow .choices .btn.on").count() >= 3)
    pc.locator(".show-now [data-key=seconds]").fill("30")
    pc.click("text=Choose colours")
    soon("its settings are changed while it runs", lambda: call("GET", "/api/lights")["animation"]["seconds"] == 30 and call("GET", "/api/lights")["animation"]["colours"] == ["#ff8800"])
    pc.click("text=Two, in opposite directions")
    soon("a second glow, with colours for both", lambda: (a := call("GET", "/api/lights")["animation"])["both"] and len(a["colours"]) == 2)
    pc.wait_for_selector("text=Second glow")
    shot(pc, "two-glows", "text=Second glow")
    check("the strips get many pictures a second", call("GET", "/api/lights")["pictures"] > 15, call("GET", "/api/lights")["pictures"])
    pc.click("text=Flash once")
    soon("a flash is at full brightness", lambda: row()["seg"][1]["bri"] == 255)
    soon("and goes back", lambda: row()["seg"][1]["bri"] != 255 and call("GET", "/api/lights")["animation"])
    call("POST", "/api/looks", {"name": "Storm"})
    pc.wait_for_selector("text=Looks come")
    pc.locator("label", has_text="Looks come").locator("select").select_option("3")
    shot(pc, "look-time", "text=Looks come")
    pc.click("text=Save this animation")
    pc.fill("[name=animation]", "Shelf glow")
    pc.click(".show-now >> .btn.primary")
    pc.wait_for_selector("#lightShow .look-group >> text=Shelf glow")
    shot(pc, "together", "#lightShow")

    # where a strip is on the map of the room, and what animations make of it
    places = lambda: call("GET", "/api/lights")["places"]
    if not card.count():
        pc.locator(f".room-card[data-thing='{strip['id']}']").click()
    handle = pc.locator(f"[data-pin='{strip['id']}']")
    handle.scroll_into_view_if_needed()
    before, box = places().get(strip["id"]), handle.bounding_box()
    pc.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pc.mouse.down()
    pc.mouse.move(box["x"] + box["width"] / 2 + 60, box["y"] + box["height"] / 2 + 40, steps=5)
    pc.mouse.up()
    soon("dragging a strip places it for animations too", lambda: places()[strip["id"]] != before)
    after = places()[strip["id"]]
    card.locator(".room-where summary").click()
    card.locator("text=Swap its ends").click()
    soon("its ends can be swapped", lambda: places()[strip["id"]] == after[2:] + after[:2], lambda: (after, places()))
    pc.locator(f"[data-pin='{lamp['id']}']").press("ArrowRight")
    soon("the arrow keys move a lamp", lambda: lamp["id"] in places())
    shot(pc, "strip-room", "#roomMap")

    phone = screen(390, 844)
    phone.wait_for_selector(".show-now")
    check("nothing is wider than a phone", phone.evaluate("document.querySelector('#lightSheet .sheet-body').scrollWidth <= document.querySelector('#lightSheet .sheet-body').clientWidth"))
    shot(phone, "phone-strip")
    shot(phone, "phone-together", "#lightShow")
    shot(phone, "phone-room", "#roomMap")
    pc.click(".show-now >> text=Stop")
    soon("Stop gives the strip its own effect back", lambda: not row()["seg"][1]["frz"] and row()["seg"][1]["fx"] == 3)
    none = pc.locator(".show-motions >> text=None")
    soon("None is what is on", lambda: none.get_attribute("aria-pressed") == "true")
    for stop, how in ((".show-motions >> text=None", "None stops an animation"), (".show-motions >> text=Breathe", "and so does pressing it again")):
        pc.click(".show-motions >> text=Breathe")
        pc.wait_for_selector(".show-now")
        pc.click(stop)
        soon(how, lambda: not call("GET", "/api/lights")["animation"])
        pc.locator(".show-now").wait_for(state="detached")
    check("no errors on the pages", not errors, errors)
    browser.close()

print("\nall ok" if not failed else f"\n{len(failed)} failed: {failed}")
sys.exit(bool(failed))
