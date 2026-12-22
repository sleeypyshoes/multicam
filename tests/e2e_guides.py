"""Guides: set on one screen, seen on the others, hidden where asked. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8127
    python tests/e2e_guides.py [http://127.0.0.1:8127] [screenshot folder]
"""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8127"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
READY = "typeof state !== 'undefined' && state.cameras.length === 4 && [...players.values()].filter((p) => p.bitmap).length === 4"
PLACES = "JSON.stringify([...document.querySelectorAll('.tile, .tile .pic canvas')].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }))"
# Do the guides change the picture? Draws the same picture with and without them
DRAWN = """(i) => { const id = state.cameras[i].id, p = players.get(id), v = [...p.views][0], c = v.canvas, x = v.ctx;
  drawView(v, p); const a = x.getImageData(0, 0, c.width, c.height).data; const real = guideStore.get(id); guideStore.delete(id);
  drawView(v, p); const b = x.getImageData(0, 0, c.width, c.height).data; if (real) guideStore.set(id, real); drawView(v, p);
  let n = 0; for (let k = 0; k < a.length; k += 4) if (Math.abs(a[k] - b[k]) > 12) n++; return n / (a.length / 4); }"""
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    errors = []

    def screen(w, h, old=None, path="/"):
        page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if w < 500 else 1.5).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        if old:
            page.add_init_script(f"if (!localStorage['multicam.tools']) localStorage['multicam.tools'] = '{old}'")
        page.goto(BASE + path)
        page.wait_for_function(READY)
        return page

    pc = screen(1600, 900, '{"guides":true,"thirds":false,"centre":true,"safe":true,"frame":"9:16"}')
    phone = screen(390, 844)
    glass = screen(1920, 1080, path="/?view=glass")
    guides = lambda page, i=0: page.evaluate("(i) => guidesOf(state.cameras[i].id)", i)
    places = pc.evaluate(PLACES)
    check("none to begin with, and an old screen's own aren't put on every screen", pc.evaluate(DRAWN, 0) == 0 and not guides(phone)["on"])

    pc.evaluate("openGuides(state.cameras[0].id)")
    first = guides(pc)
    check("they start with what this screen had before", first["centre"] and first["action"] and not first["thirds"] and first["frames"] == ["9:16"], first)
    pc.wait_for_timeout(500)
    same = "(g) => JSON.stringify(guidesOf(state.cameras[0].id)) === g"
    now = lambda: pc.evaluate("JSON.stringify(guidesOf(state.cameras[0].id))")
    phone.wait_for_function(same, arg=now(), timeout=4000)
    glass.wait_for_function(same, arg=now(), timeout=4000)
    check("the phone and the prompter have them", True)
    check("and draw them", phone.evaluate(DRAWN, 0) > .2 and glass.evaluate(DRAWN, 0) > .2, [phone.evaluate(DRAWN, 0), glass.evaluate(DRAWN, 0)])

    # A slider: many small changes, few messages, and no jumping back
    sent = []
    pc.on("request", lambda r: sent.append(r.url) if r.url.endswith("/guides") else None)
    slider = pc.locator("#guideRows input[type=range]")
    slider.focus()
    for _ in range(8):
        pc.keyboard.press("ArrowRight")
    check("the slider doesn't jump back", guides(pc)["shade"] == 90, guides(pc)["shade"])
    phone.wait_for_function("guidesOf(state.cameras[0].id).shade === 90", timeout=4000)
    check("few messages for a slider", 1 <= len(sent) <= 4, len(sent))
    pc.locator("#guideRows").get_by_role("button", name="Thirds", exact=True).click()
    ratio = pc.get_by_label("Width", exact=True)
    ratio.fill("5"); pc.get_by_label("Height", exact=True).fill("4")
    pc.locator(".tool-row", has=pc.get_by_text("Own frame")).get_by_role("button", name="Add").click()
    pc.locator(".guide-number[placeholder='%']").fill("22")
    pc.locator(".tool-row", has=pc.get_by_text("Own lines")).get_by_role("button", name="Add").click()
    phone.wait_for_function("(() => { const g = guidesOf(state.cameras[0].id); return g.thirds && g.own[0] === '5:4' && g.frames.includes('5:4') && g.lines[0]?.at === 22; })()", timeout=4000)
    check("thirds, an own frame and an own line reach the phone", True)
    if SHOTS:
        pc.screenshot(path=f"{SHOTS}/v015-guides-pc-setup.png")

    # Changed on another screen while this one has the panel open
    phone.evaluate("setGuides(state.cameras[0].id, { colour: 'Yellow' })")
    pc.wait_for_function("[...document.querySelectorAll('#guideRows .guide-colour.on')].map((b) => b.textContent).join() === 'Yellow'", timeout=4000)
    check("the open panel follows a change from another screen", True)

    # Hidden on one screen only
    glass.evaluate("openGuides(state.cameras[0].id)")
    glass.locator("#guideRows").get_by_role("button", name="Hide guides").click()
    if SHOTS:
        glass.screenshot(path=f"{SHOTS}/v015-guides-prompter-hide.png")
    glass.locator("#guideClose").click()
    check("hidden on the prompter", glass.evaluate(DRAWN, 0) == 0)
    phone.wait_for_timeout(400)
    check("still on the phone", phone.evaluate(DRAWN, 0) > .2)
    glass.reload()
    glass.wait_for_function(READY)
    check("and still hidden after a reload", glass.evaluate(DRAWN, 0) == 0 and guides(glass)["on"])

    pc.locator("#guideRows").get_by_role("button", name="Apply to all cameras").click()
    phone.wait_for_function("state.cameras.every((c) => guidesOf(c.id).lines[0]?.at === 22)", timeout=4000)
    check("Apply to all cameras", True)
    pc.keyboard.press("Escape")
    check("Escape closes the panel", pc.evaluate("$('#guideSheet').classList.contains('hidden')"))
    check("nothing moved", pc.evaluate(PLACES) == places)
    if SHOTS:
        pc.screenshot(path=f"{SHOTS}/v015-guides-pc.png")

    # The switches in a camera's settings and in Tools
    pc.evaluate("openFocus(state.cameras[0].id); openTab('monitor')")
    button = pc.locator("#toolButtons").get_by_role("button", name="Guides")
    button.click()
    check("Monitor: Guides turns them off", not guides(pc)["on"])
    button.click()
    check("and on, as they were", guides(pc)["on"] and guides(pc)["lines"][0]["at"] == 22)
    pc.locator("#backBtn").click()
    pc.click("#toolsBtn")
    pc.locator("#toolSheet").get_by_role("button", name="Hide on this screen").click()
    check("Tools: hidden on this screen", pc.evaluate(DRAWN, 0) == 0)
    pc.locator("#toolSheet").get_by_role("button", name="Hide on this screen").click()
    check("and back", pc.evaluate(DRAWN, 0) > .2)
    pc.evaluate("closeTools()")

    # Refused by the server: back to what it has
    pc.evaluate("setGuides(state.cameras[1].id, { colour: 'Pink' })")
    pc.wait_for_function("guidesOf(state.cameras[1].id).colour === 'Yellow'", timeout=4000)
    check("a refused choice goes back", pc.locator(".toast.error").count() == 1)

    phone.evaluate("openGuides(state.cameras[0].id)")
    phone.wait_for_timeout(300)
    over = phone.evaluate("[...document.querySelectorAll('#guideRows .tool-row')].filter((e) => e.scrollWidth > e.clientWidth + 1).length")
    check("phone: the panel fits", not over, over)
    if SHOTS:
        phone.screenshot(path=f"{SHOTS}/v015-guides-phone-setup.png")
        phone.evaluate("closeGuides()"); phone.wait_for_timeout(300)
        phone.screenshot(path=f"{SHOTS}/v015-guides-phone.png")
    check("no page errors", not errors, errors)
    browser.close()

print("ALL PASSED" if not failed else f"{len(failed)} FAILED")
sys.exit(bool(failed))
