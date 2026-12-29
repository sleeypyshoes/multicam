"""Kit that plug-ins control, in a browser, with GORILLAGEAR Studio beside it. Starts and stops both by itself. Not part of the pytest run:

    python tests/e2e_kit.py <Studio, built> [screenshot folder]
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

STUDIO, SHOTS = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
HUB, BASE = "http://127.0.0.1:8371", "http://127.0.0.1:8372"
LAMP = """/* suite-app
{"suite":1,"id":"mine.lamp","name":"Panel lamp","what":"A lamp on the home network","kind":"plugin","type":"kit","version":"1.0.0","for":["multicam"],
 "kit":{"device":"light","light":{"colour":true,"kelvin":[2500,8500]},"connect":{"how":"http","ports":[80]}}}
*/
kit({ connect() { device.controls([{ key: 'fan', type: 'switch', label: 'Quiet fan', value: false }]); },
  light(state) { device.note('Now ' + state.brightness); }, set(key, value) { device.show({ [key]: value }); } });"""
CAMERA = """/* suite-app
{"suite":1,"id":"mine.camera","name":"Garden camera","kind":"plugin","type":"kit","version":"1.0.0","for":["multicam"],
 "kit":{"device":"camera","connect":{"how":"bluetooth","names":["Garden"]}}}
*/
kit({ connect() {} });"""
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


def ask(path, body=None, base=HUB):
    r = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=10) as answer:
        return json.load(answer)


def add(tried):
    assert "try" in tried, tried
    ask("/api/build/add", {"try": tried["try"]})


with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
    env = {**os.environ, "GORILLAGEAR_STUDIO_DIR": folder}
    running = [subprocess.Popen([STUDIO, "--service", "--installed", "--port", "8371", "--dir", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable, "-m", "multicam", "--demo", "4", "--port", "8372"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    try:
        for base, path in ((HUB, "/api/state"), (BASE, "/api/ping")):
            for _ in range(100):
                try:
                    ask(path, base=base)
                    break
                except OSError:
                    time.sleep(.1)
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        errors = []

        def screen(w, h, scale=2):
            page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale).new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE)
            page.wait_for_function("typeof state !== 'undefined' && state.cameras.length > 0")
            page.evaluate("document.querySelector('#showMe').classList.add('hidden')")
            return page

        def shot(page, name):
            wide = page.evaluate("""[...document.querySelectorAll('.sheet-backdrop:not(.hidden) .sheet *, .kit-row')].filter((e) => {
                const r = e.getBoundingClientRect(); return r.width && (r.right > innerWidth + 1 || r.left < -1) && !e.closest('.kit-bar'); }).map((e) => e.className || e.tagName)""")
            check(f"nothing runs off the side ({name})", not wide, wide)
            if SHOTS:
                page.wait_for_timeout(400)
                page.screenshot(path=f"{SHOTS}/{name}.png")

        pc, phone, pi = screen(1280, 800), screen(390, 844), screen(800, 480)
        check("no Kit button without a plug-in", not pc.is_visible("#kitBtn"))
        for example in ("pretend-slider", "pretend-gimbal"):
            add(ask("/api/build/example", {"id": f"gorillagear.{example}"}))
        for code in (LAMP, CAMERA):
            add(ask("/api/build/check", {"app": "multicam", "answer": code}))
        pc.wait_for_selector("#kitBtn:visible", timeout=15000)
        check("the Kit button comes by itself when a plug-in is switched on", True)

        pc.click("#kitBtn")
        shot(pc, "kit-none")
        pc.click("text=Add with Pretend slider")
        pc.fill(".light-form [name=called]", "Slider <b>1</b>")
        shot(pc, "kit-add")
        pc.click(".light-form [type=submit]")
        card = pc.locator("#kitCards .kit-card").first
        card.locator("[data-axis]").first.wait_for()
        check("its name is only words", card.locator("b b").count() == 0)
        AT, still = "Object.values(kit.devices[0].at)[0]", "(() => { const v = Object.values(kit.devices[0].at)[0], w = window.was; window.was = v; return v === w; })()"

        def at(page=pc):
            return page.evaluate(AT)

        def speed(value, n=0):
            pc.locator("#kitCards .kit-card").nth(n).locator("[data-speed]").fill(str(value))
            pc.wait_for_function(f"kit.devices[{n}].speed === {value}")

        def stands(page=pc):
            page.wait_for_function(still, polling=400)
        speed(100)
        slider = card.locator("[data-axis]").first
        box, sent = slider.bounding_box(), []
        pc.on("request", lambda r: sent.append(r.url) if r.url.endswith("/go") else None)
        pc.mouse.move(box["x"] + 10, box["y"] + box["height"] / 2)
        pc.mouse.down()
        for i in range(30):
            pc.mouse.move(box["x"] + 10 + box["width"] * i / 32, box["y"] + box["height"] / 2)
        check("a drag moves nothing yet", not sent, sent)
        pc.mouse.up()
        pc.wait_for_function(f"{AT} > 15")
        check("letting go sends it there, once", len(sent) == 1, sent)
        shot(pc, "kit-moving")
        card.locator(".kit-stop").click()
        stands()
        check("Stop stops it", 15 < at() < 80, at())

        speed(20)
        before, box = at(), card.locator("[data-jog$=' -1']").first.bounding_box()
        pc.mouse.move(box["x"] + 20, box["y"] + 20)
        pc.mouse.down()
        pc.wait_for_timeout(1700)       # longer than Multicam waits for the next "still held"
        a = at()
        pc.wait_for_timeout(300)
        b = at()
        pc.mouse.up()
        stands()
        check("it moves while the button is held, and stands still after", before > a > b >= at() > 0, (before, a, b, at()))

        # A second slider and a gimbal, and a move with all three
        for example, name in (("Pretend slider", "Slider 2"), ("Pretend gimbal", "Gimbal")):
            pc.click("#kitTop >> text=Set up")
            pc.click(f"text=Add with {example}")
            pc.fill(".light-form [name=called]", name)
            pc.click(".light-form [type=submit]")
            pc.wait_for_function(f"kit.devices.some((d) => d.name === '{name}' && d.status === 'ready')")
            pc.click("#kitTop >> text=Set up")
        for n in range(3):
            speed(100, n)
        pc.click("text=New move")
        pc.fill("#kitMoveAdd [name=move]", "Slow slide")
        for box in pc.locator("#kitMoveAdd [type=checkbox]").all():
            box.check()
        shot(pc, "move-new")
        pc.click("#kitMoveAdd [type=submit]")
        pc.wait_for_selector("#askText:has-text('Which camera is on it?')")
        pc.wait_for_function("kit.moves[0]?.devices.length === 3")
        check("a new move asks which camera goes along", True)
        pc.click("#askNo")
        move = pc.locator(".move-card")
        ids = pc.evaluate("kit.devices.map((d) => [d.id, d.axes[0].key])")

        def go(*where):
            for (d, axis), v in zip(ids, where):
                ask(f"/api/kit/{d}/go", {"to": {axis: v}}, BASE)
            pc.wait_for_function(f"{json.dumps(where)}.every((v, i) => Math.abs(kit.devices[i].at[kit.devices[i].axes[0].key] - v) < .2)", timeout=20000)
        go(10, 20, -30)
        slow = pc.evaluate("kit.moves[0].id")
        ask(f"/api/moves/{slow}/frame", {}, BASE)
        go(40, 60, 30)
        ask(f"/api/moves/{slow}/frame", {}, BASE)
        pc.evaluate("(id) => moveApi('PATCH', `/${id}`, { seconds: [1, 5], back: true })", slow)
        move.locator("text=2 positions, 10 s there and back, once").wait_for()
        check("two positions, and what the move is", True)

        # The joystick over the picture of a camera that is on the gimbal, and on the second slider
        gimbal, slider = (next(d["id"] for d in ask("/api/kit", base=BASE)["devices"] if d["name"] == n) for n in ("Gimbal", "Slider 2"))
        on = pc.evaluate("state.cameras[1].id")
        pc.keyboard.press("Escape")
        for d in (gimbal, slider):
            pc.evaluate("([d, c]) => kitApi('PATCH', `/${d}`, { camera: c, speed: 30 })", [d, on])
        pc.click(".stick-open:visible")
        where = lambda d: pc.evaluate("(id) => ({ ...kit.devices.find((d) => d.id === id).at })", d)      # noqa: E731
        was, r = where(gimbal), pc.locator(".stick-base").bounding_box()
        x, y = r["x"] + r["width"] / 2, r["y"] + r["height"] / 2
        pc.mouse.move(x, y)
        pc.mouse.down()
        pc.mouse.move(x + r["width"] * .3, y - r["height"] * .2)
        pc.wait_for_timeout(1200)
        shot(pc, "kit-stick")
        pc.mouse.up()
        pc.wait_for_timeout(400)
        now = where(gimbal)
        check("the joystick moves both ways at once", now["pan"] > was["pan"] + 3 and now["tilt"] > was["tilt"] + 1, (was, now))
        pc.wait_for_timeout(500)
        check("letting go stops it", where(gimbal) == now, (now, where(gimbal)))
        check("the slider under it stood still", abs(where(slider)["slide"] - 60) < 1, where(slider))
        pc.keyboard.press("1")
        pc.wait_for_selector(".stick-spot.kept")
        pc.keyboard.down("ArrowLeft")
        pc.wait_for_timeout(800)
        pc.keyboard.up("ArrowLeft")
        pc.wait_for_timeout(300)
        check("the arrow keys move it, whatever has the focus", where(gimbal)["pan"] < now["pan"] - 1, where(gimbal))
        pc.keyboard.down("d")
        pc.evaluate("stickPad(0, -.9, 0)")      # a controller's right stick, at the same time
        pc.wait_for_timeout(900)
        pc.keyboard.up("d")
        pc.evaluate("stickPad(0, 0, 0)")
        pc.wait_for_timeout(500)
        both = where(gimbal), where(slider)
        check("a key slides it while a controller tilts it", both[1]["slide"] > 61 and both[0]["tilt"] > now["tilt"] + 1, both)
        pc.wait_for_timeout(500)
        check("and both stop", (where(gimbal), where(slider)) == both, (where(gimbal), where(slider)))
        pc.locator(".stick-spot").first.click()
        pc.wait_for_function("([id, pan]) => Math.abs(kit.devices.find((d) => d.id === id).at.pan - pan) < .2", arg=[gimbal, now["pan"]])
        check("a place it comes back to", True)
        moves = pc.evaluate("kit.moves.length")
        pc.click(".move-name")
        pc.click(".move-menu >> text=New move")
        pc.keyboard.press("k")
        pc.wait_for_function("([n]) => kit.moves.length === n + 1 && kit.moves[n].frames.length === 1", arg=[moves])
        pc.click(".stick-centre")
        pc.wait_for_function("(id) => kit.devices.find((d) => d.id === id).at.pan === 0", arg=gimbal)
        pc.click(".stick-frame")
        pc.wait_for_function("kit.moves.at(-1).frames.length === 2")
        pc.wait_for_function("[...document.querySelectorAll('.pos img')].filter((i) => i.naturalWidth > 100).length === 2")
        check("each position has a small picture", True)
        pc.evaluate("moveApi('PATCH', `/${kit.moves.at(-1).id}`, { seconds: [1, 4] })")
        pc.wait_for_function("kit.moves.at(-1).frames[1].seconds === 4")
        pc.wait_for_timeout(200)
        at_b = pc.locator(".pos").nth(1).bounding_box()
        x, y = at_b["x"] + at_b["width"] / 2, at_b["y"] + 30
        pc.mouse.move(x, y)
        pc.mouse.down()
        pc.mouse.move(x - 300, y, steps=5)
        pc.mouse.up()
        pc.wait_for_function("kit.moves.at(-1).frames[1].seconds < 3.5")
        check("a position dragged closer is reached sooner", True)
        pc.locator(".pos").nth(1).click()
        pc.locator("[aria-label='Wait here: more']").click()
        pc.wait_for_function("kit.moves.at(-1).frames[1].hold === 0.5")
        pc.locator("[aria-label='Get here in: more']").click()
        pc.wait_for_timeout(300)
        pc.fill("[aria-label='Ease, in seconds']", "2,5")
        pc.keyboard.press("Enter")
        pc.wait_for_function("kit.moves.at(-1).frames[1].ease === 2.5")
        pc.click("text=Swap with A")
        pc.wait_for_function("kit.moves.at(-1).frames.map((f) => f.name).join('') === 'BA'")
        pc.click("text=Reverse")
        pc.wait_for_function("kit.moves.at(-1).frames.map((f) => f.name).join('') === 'AB'")
        check("easing typed, two swapped, and the move the other way round", True)
        pc.locator(".pos").nth(1).click()
        shot(pc, "kit-position")
        pc.locator(".pos").first.click()
        pc.click("text=Add one after")
        pc.click(".pos-gap .stick-frame")
        pc.wait_for_function("kit.moves.at(-1).frames.length === 3")
        pc.locator(".pos").nth(1).click()
        pc.click("[aria-label='Remove position C']")
        pc.wait_for_function("kit.moves.at(-1).frames.length === 2")
        check("one put in between, and taken out", True)
        shot(pc, "kit-move")
        pc.evaluate("moveApi('PATCH', `/${kit.moves.at(-1).id}`, { seconds: [1, 1.5] })")
        pc.select_option(".runs", "2")
        pc.wait_for_function("kit.moves.at(-1).runs === 2")
        pc.keyboard.press(" ")
        pc.wait_for_selector(".prog-run:has-text('Round 2 of 2')", timeout=20000)
        check("it says how far it is, without the sticks", pc.locator(".prog-to").is_visible() and not pc.locator(".stick-base").is_visible())
        pc.wait_for_selector(".stick-play:has-text('Play')", timeout=20000)
        check("a move played twice", abs(where(gimbal)["pan"]) < 1, where(gimbal))
        on = pc.evaluate("stick.on")
        pc.evaluate("(id) => kitApi('PATCH', `/${id}`, { camera: state.cameras.find((c) => c.id !== stick.on).id })", slider)
        pc.locator(".rigs .btn:not(.on)").click()
        pc.wait_for_function("([was, id]) => stick.on !== was && stickMovers(stick.on)[0].id === id", arg=[on, slider])
        pc.locator(".rigs .btn:not(.on)").click()
        pc.wait_for_function("(was) => stick.on === was", arg=on)
        pc.evaluate("([id, camera]) => kitApi('PATCH', `/${id}`, { camera })", [slider, on])
        pc.wait_for_function("document.querySelectorAll('.rigs .btn').length === 0")
        check("another camera with its own slider is one tap away", True)
        pc.click(".move-name")
        pc.fill(".move-menu input", "Turn <b>1</b>")
        pc.keyboard.press("Enter")
        pc.wait_for_selector(".move-name:has-text('Turn <b>1</b>')")
        pc.click("text=Remove this move")
        pc.click("#askYes")
        pc.wait_for_function("([n]) => kit.moves.length === n", arg=[moves])
        pc.click(".stick-close")
        for d in (gimbal, slider):
            pc.evaluate("(d) => kitApi('PATCH', `/${d}`, { camera: '', speed: 100 })", d)
        pc.click("#kitBtn")

        # Opened from the Kit page, on the camera that goes along
        pc.evaluate("([d, c]) => kitApi('PATCH', `/${d}`, { camera: c })", [slider, on])
        pc.wait_for_function("(d) => kit.devices.find((x) => x.id === d).camera", arg=slider)
        move.locator("text=Open").click()
        pc.wait_for_selector(".move-name:has-text('Slow slide')")
        check("a move opens on its camera's picture", pc.evaluate("state.focusId") == on and pc.locator(".pos").count() == 2)
        pc.keyboard.press("Escape")
        pc.wait_for_selector("#focus", state="hidden")
        pc.evaluate("(d) => kitApi('PATCH', `/${d}`, { camera: '' })", slider)
        pc.click("#kitBtn")

        # The first camera is on the first slider, and live
        pc.click("#kitTop >> text=Set up")
        cam = pc.evaluate("state.cameras[0].id")
        card.locator("select").select_option(cam)
        pc.wait_for_function(f"kit.devices[0].camera === '{cam}'")
        shot(pc, "kit-camera")
        pc.click("#kitTop >> text=Set up")
        ask("/api/switcher", {"on": True, "countdown": False}, BASE)
        move.locator("text='Play'").click()
        pc.wait_for_selector("#askText:has-text('Camera 1 is live')")
        shot(pc, "kit-live")
        check("a camera that is live isn't moved before a person says so", pc.evaluate("kit.moves[0].playing") is None)
        pc.click("text=Go to Camera 2")
        pc.wait_for_function("kit.moves[0].playing === 1 && state.switcher.camera_id === state.cameras[1].id", timeout=15000)
        ask("/api/switch", {"camera_id": cam}, BASE)
        shot(pc, "move-playing")
        pc.wait_for_function(f"state.switcher.camera_id === '{cam}'")
        pc.wait_for_function(f"state.switcher.camera_id !== '{cam}'", timeout=8000)
        live = ask("/api/state", base=BASE)["switcher"]["camera_id"]
        check("another camera is live before the slider turns round", live != cam and pc.evaluate("kit.moves[0].playing") == 1 and at() < 40, (live, at()))
        pc.wait_for_function("kit.moves[0].playing === 0")
        move.locator(".kit-stop").click()
        pc.wait_for_function("kit.moves[0].playing === null")
        stands()
        check("stopping a move stops all of it", True)
        speed(5)
        pc.click("#kitClose")
        overlap = "(() => { const g = document.querySelector('#grid').getBoundingClientRect(), b = document.querySelector('#kitBar').getBoundingClientRect(); return b.height > 40 && g.bottom <= b.top + 1; })()"
        for name, page in (("pc", pc), ("phone", phone), ("pi", pi)):
            page.wait_for_selector("#kitBar .kit-stop")
            check(f"under the cameras, over none of them ({name})", page.evaluate(overlap))
            seen = page.evaluate("(() => { const r = document.querySelector('#kitBar .kit-stop').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.height >= 44; })()")
            check(f"Stop is on the screen without scrolling ({name})", seen)
            shot(page, f"bar-{name}")
        inside = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=2).new_page()
        inside.goto(HUB + "/api/ping")
        inside.set_content(f'<body style="margin:0"><iframe name="studio" src="{BASE}" style="border:0;width:100vw;height:100vh"></iframe>')
        framed = inside.frame_locator("iframe")
        framed.locator("#kitBar .kit-stop").first.wait_for()
        check("it is in Studio's Cameras section too", framed.locator("html.in-studio #kitBtn").is_visible())
        pc.click("#kitBar [aria-label='Play Slow slide']")
        phone.wait_for_function("kit.moves[0].playing !== null")
        phone.locator("#kitBar .kit-stop").first.click()
        pc.wait_for_function("kit.moves[0].playing === null")
        stands()
        check("the phone can stop what the computer started", True)
        for name, page in (("phone", phone), ("pi", pi)):
            page.evaluate("openKit()")
            shot(page, f"kit-{name}")
            page.keyboard.press("Escape")
            page.wait_for_selector("#kitSheet", state="hidden")
            check(f"Escape closes it ({name})", True)

        pc.click("#lightsBtn")
        pc.locator("#lightAdd, #lightTop").locator("text=Add a device").first.click()      # a plug-in's light is added from the same sheet, under Nearby
        pc.click("#roomAdd >> text=Add with Panel lamp")
        pc.fill(".light-form [name=called]", "Panel")
        pc.fill(".light-form [name=kit-address]", "192.168.1.50")
        pc.click(".light-form [type=submit]")
        pc.wait_for_function("studio.lights.some((l) => l.name === 'Panel')")
        pc.click("#roomAdd .room-add-foot >> text=Done")
        pc.locator("#lightCards .room-card", has_text="Panel").click()
        light = pc.locator("#lightCards .light-card", has_text="Panel")
        light.locator("[data-key=brightness]").fill("70")
        light.locator("text=Now 70").wait_for()
        light.locator("text=Quiet fan").click()
        pc.wait_for_function("studio.lights[0].kit.values.fan === true")
        check("a plug-in's light is with the lights, with what it can do more", True)
        shot(pc, "light")
        pc.click("#lightClose")

        pc.click("#camerasBtn")
        pc.click("#camAddBtn")
        pc.click("#camSheet [data-cam-tab=new]")
        pc.wait_for_function("state.drivers.some((d) => d.id === 'kit:mine.camera')")
        pc.select_option("#driverSelect", "kit:mine.camera")
        pc.click("#discoverBtn")
        pc.locator("text=Use Pretend Garden").click()
        check("a plug-in's camera is found in Add a camera", pc.input_value("#driverFields [name=address]") == "pretend")
        pc.click("#camSheetDone")
        pc.evaluate("closeManager()")

        pc.click("#kitBtn")
        pc.click("#kitTop >> text=Set up")
        shot(pc, "kit-setup")
        for button in pc.locator("text=Show under the cameras").all():
            button.click()
        pc.wait_for_selector("#kitBar", state="hidden")
        check("the pictures get the room back", pc.evaluate("!document.querySelector('#app').classList.contains('kit-on')"))
        card.locator("text='Change'").click()
        pc.fill(".light-form [name=called]", "Slider")
        pc.click(".light-form [type=submit]")
        card.locator("text=Slider").first.wait_for()
        card.locator("text=Remove").click()
        pc.click("#askYes")
        pc.wait_for_function("kit.devices.length === 2 && kit.moves[0].devices.length === 2")
        check("changed and removed", True)
        check("no errors in the page", not errors, errors)
    except Exception:
        if SHOTS:
            pc.screenshot(path=f"{SHOTS}/failed.png")
        print(pc.evaluate("JSON.stringify(kit)"), errors)
        raise
    finally:
        for r in running:
            r.terminate()
        for r in running:
            r.wait(10)
print("FAILED: " + ", ".join(failed) if failed else "all fine")
sys.exit(bool(failed))
