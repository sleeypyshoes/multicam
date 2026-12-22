"""Cameras turned off and cameras on hold, in the page. Needs a browser, so it's not part of the pytest run.
Start a demo with three cameras for each run (it adds a fourth that is never found):

    python -m multicam --demo 3 --port 8093
    python tests/e2e_hold.py desktop|phone|prompter [http://127.0.0.1:8093] [screenshot folder]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

MODE = sys.argv[1] if len(sys.argv) > 1 else "desktop"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8093"
SHOTS = Path(sys.argv[3]) if len(sys.argv) > 3 else None
SIZE = {"desktop": (1600, 900), "phone": (390, 844), "prompter": (1920, 1080)}[MODE]
PARENT = f"""<!DOCTYPE html><body style="margin:0;background:#000"><div style="height:64px"></div>
<iframe id="f" src="{BASE}/" style="border:0;width:100vw;height:calc(100vh - 64px);display:block"></iframe>
<script>window.pad = (action) => document.getElementById("f").contentWindow.postMessage({{type: "multicam-pad", action}}, "*");</script>"""
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + f"{MODE}: {label}" + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(label)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_context(viewport={"width": SIZE[0], "height": SIZE[1]}, has_touch=MODE == "phone",
                                   device_scale_factor=2 if MODE == "phone" else 1).new_page()
        page.add_init_script("localStorage['multicam.clean'] ??= '0'")   # phones start with the clean view, see e2e_clean.py
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        if MODE == "prompter":
            page.route(BASE + "/__prompter/", lambda r: r.fulfill(body=PARENT, content_type="text/html"))
            page.goto(BASE + "/__prompter/")
            f = page.frame(url=BASE + "/")
        else:
            page.goto(BASE)
            f = page.main_frame
        f.wait_for_function("typeof state !== 'undefined' && state.cameras.filter((c) => c.state.connected && c.state.touch).length === 3")
        f.evaluate("api('POST', '/api/cameras', {driver: 'relay', name: 'Nano', options: {host: '127.0.0.1:9'}})")
        f.wait_for_function("state.cameras.length === 4")
        a, b, _, gone = f.evaluate("state.cameras.map((c) => c.id)")
        cam = "(id) => state.cameras.find((c) => c.id === id)"

        def shot(name):
            if SHOTS:
                page.wait_for_timeout(350)
                page.screenshot(path=str(SHOTS / f"v014-{MODE}-{name}.png"))

        def inside():
            return f.evaluate("""[...document.querySelectorAll('button')].filter((e) => e.offsetParent && !e.closest('.tabs, .toasts')
              && getComputedStyle(e).visibility !== 'hidden').filter((e) => { const r = e.getBoundingClientRect();
              return r.width && (r.left < -1 || r.right > innerWidth + 1); }).map((e) => e.id || e.className)""")

        # ----- off
        phone = MODE == "phone"   # there a camera that never connected is a slim row from the start
        tile = f.locator(f'.off-tile[data-off="{gone}"]' if phone else f'.tile[data-id="{gone}"]')
        turn_off = tile.get_by_text("Turn off") if phone else tile.locator(".turn-off")
        turn_off.wait_for()
        shot("1-searching")
        check("a camera that isn't found offers Turn off, inside its tile", turn_off.evaluate(
            "(b) => { const r = b.getBoundingClientRect(), t = b.closest('.pic, .off-tile').getBoundingClientRect(); return r.top >= t.top && r.bottom <= t.bottom; }"))
        turn_off.click()
        off = f.locator(f'.off-tile[data-off="{gone}"]')
        off.get_by_text("Turn on").wait_for()
        check("off, it is a slim row and no longer a tile", (phone or tile.count() == 0) and off.bounding_box()["height"] < 70, off.bounding_box())
        check("the summary leaves it out", "3/3 live" in f.text_content("#summary") and "1 off" in f.text_content("#summary"), f.text_content("#summary"))
        check("nothing sticks out", not inside(), inside())
        shot("2-off")
        off.get_by_text("Turn on").click()
        turn_off.wait_for()
        check("Turn on brings it back", f.evaluate(cam, gone)["enabled"])
        turn_off.click()
        off.get_by_text("Turn on").wait_for()

        # ----- hold
        held = f.locator(f'.tile[data-id="{a}"]')
        if MODE == "prompter":   # by controller: down into the strip, along to the padlock, A
            for i in range(3):
                page.evaluate("pad('enter')")
            for action in ["up"] * 4 + ["down"]:
                page.evaluate("(x) => pad(x)", action)
            page.wait_for_timeout(100)
            f.evaluate("document.querySelector('.pad-on')?.closest('.tile')?.dataset.id")
            page.evaluate("pad('down')")   # from the top row to a picture, then to its strip
            page.wait_for_timeout(100)
            page.evaluate("pad('down')")
            page.wait_for_timeout(100)
            for _i in range(14):
                if f.evaluate("document.querySelector('.pad-on')?.dataset.key") == "hold":
                    break
                page.evaluate("pad('right')")
                page.wait_for_timeout(50)
            on = f.evaluate("[document.querySelector('.pad-on')?.dataset.key, document.querySelector('.pad-on')?.closest('.tile')?.dataset.id]")
            check("the controller reaches the padlock", on[0] == "hold", on)
            a = on[1] or a
            held = f.locator(f'.tile[data-id="{a}"]')
            page.evaluate("pad('a')")
        else:
            held.locator(".chip.hold").click()
        f.wait_for_function("(id) => state.cameras.find((c) => c.id === id).held", arg=a)
        held.locator(".chip.hold.on").wait_for()
        before = f.evaluate(cam, a)["state"]
        check("its values stay on screen, with a padlock", held.locator(".q.iso .icon").count() == 1 and before["settings"]["iso"] in held.locator(".q.iso").inner_text())
        held.locator(".q.iso").click(force=True)
        page.wait_for_timeout(150)
        check("a tap on a value opens nothing and says why", not f.locator("#quick").is_visible() and "on hold" in f.locator(".toast").last.text_content(), f.locator(".toast").last.text_content())
        held.locator(".pic canvas").click()
        page.wait_for_timeout(300)
        check("a tap on the picture doesn't focus", f.evaluate(cam, a)["state"]["touch"] == before["touch"])
        error = f.evaluate("(id) => api('POST', `/api/cameras/${id}/setting`, {key: 'iso', value: '400'}).then(() => '', (e) => e.message)", a)
        check("the server refuses as well", "Camera is on hold" in error, error)
        shot("3-hold")

        other = f.locator(f'.tile[data-id="{b if b != a else f.evaluate("state.cameras[0].id")}"]')
        other_id = other.get_attribute("data-id")
        other.locator(".q.iso").click()
        f.locator("#quick").wait_for()
        f.evaluate("(id) => api('POST', `/api/cameras/${id}/hold`, {on: true})", other_id)   # another viewer
        f.wait_for_function("document.querySelector('#quick').classList.contains('hidden')")
        check("a picker that is open closes when someone holds the camera", True)
        f.evaluate("(id) => api('POST', `/api/cameras/${id}/hold`, {on: false})", other_id)

        # ----- ⋯
        held.locator(".chip.more").click()
        f.locator("#holdBtn").wait_for()
        page.wait_for_timeout(300)
        live = f.evaluate("[...document.querySelectorAll('#focus .setting, #focus .settings button, #focus .settings input')].filter((e) => !e.disabled && e.tagName !== 'DIV').length")
        check("every setting under ⋯ is locked", live == 0, live)
        check("Record still works on it", f.locator("#focusRecBtn").is_enabled())
        check("nothing sticks out under ⋯", not inside(), inside())
        shot("4-settings")
        f.locator("#holdBtn").click()
        f.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).held", arg=a)
        f.locator("#powerBtn:not([disabled])").click()
        f.wait_for_function("(id) => state.cameras.find((c) => c.id === id).enabled === false", arg=a)
        check("and off from there, with the way back", f.locator("#powerBtn").get_attribute("title") == "Turn on", f.locator("#powerBtn").get_attribute("title"))
        f.locator("#powerBtn").click()
        f.wait_for_function("(id) => state.cameras.find((c) => c.id === id).state.connected", arg=a)
        f.locator("#backBtn").click()

        # ----- Tools, Cameras, Live
        f.evaluate("openTools()")
        f.locator("#holdRows").get_by_text("Hold all").click()
        f.wait_for_function("state.cameras.every((c) => c.held)")
        f.locator("#holdRows").get_by_text("Locked").click()
        f.wait_for_function("state.holdRec")
        shot("5-tools")
        check("REC can be locked too", held.locator(".rec-btn").get_attribute("aria-disabled") == "true")
        f.locator("#holdRows").get_by_text("Works").click()
        f.locator("#holdRows").get_by_text("Release all").click()
        f.wait_for_function("!state.holdRec && state.cameras.every((c) => !c.held)")
        f.locator("#toolSheetClose").click()
        f.evaluate("openManager()")
        page.wait_for_timeout(300)
        check("Cameras has the switch", f.locator(f"#power-{gone}").inner_text() == "Off" and not inside(), inside())
        check("the names there have room", f.evaluate("[...document.querySelectorAll('.cam-row .info')].every((e) => e.clientWidth > 120)"))
        shot("6-cameras")
        f.locator("#managerClose").click()
        f.evaluate("(id) => api('POST', `/api/cameras/${id}/hold`, {on: true})", a)
        f.locator("#liveBtn").click()
        f.locator(".switch-item").first.wait_for()
        check("the switcher has only the cameras that are on", f.locator(".switch-item").count() == 3, f.locator(".switch-item").count())
        shot("7-live")
        f.locator("#liveBtn").click()
        check("no errors in the page", not errors, errors)
        browser.close()
    print(f"{len(failures)} failed" if failures else "all passed")
    sys.exit(bool(failures))


main()
