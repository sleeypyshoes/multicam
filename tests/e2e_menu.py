"""The live picture beside every section of a camera's settings. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8121
    python tests/e2e_menu.py [http://127.0.0.1:8121] [screenshot folder]
"""
import json
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8121"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
SIZES = {"pc": (1600, 900), "phone": (390, 844), "prompter": (1024, 600), "tablet": (820, 1180), "phone-sideways": (844, 390), "small-phone": (320, 568)}
FIXED = ".focus-box, .focus-view, #focusImg, #tabs, #backBtn, #focusRecBtn, #prevCam, #nextCam, #powerBtn, #holdBtn, .panel-body"
PLACES = "(sel) => JSON.stringify([...document.querySelectorAll(sel)].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }))"
# More settings than the demo has, so sections are longer than the window, as on an A7 IV
MORE = """() => { const x = (key, label, group, value) => ({key, label, group, value, options: [value, 'Other'], type: 'choice', readonly: false});
  const more = [['Image', 30], ['Movie', 12]].flatMap(([g, n]) => Array.from({length: n}, (_, i) => x(`demo_${g}_${i}`, `${g} setting ${i + 1}`, g, 'Auto')));
  const real = renderFocus; renderFocus = function () { const c = focusCam(); if (c && !c.state.extra.some((e) => e.key === 'demo_Image_0')) c.state.extra = [...c.state.extra, ...more]; real(); }; }"""
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(label)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    for name, (w, h) in SIZES.items():
        page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if w < 500 else 1.5).new_page()
        page.set_default_timeout(8000)
        errors, sockets = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("websocket", lambda s: sockets.append(s.url))
        page.goto(BASE)
        page.wait_for_function("typeof state !== 'undefined' && state.cameras.length === 4 && [...players.values()].filter((p) => p.bitmap).length === 4")
        page.evaluate(MORE)
        ids = page.evaluate("state.cameras.map((c) => c.id)")
        streams = len(sockets)
        shot = lambda what: SHOTS and page.screenshot(path=f"{SHOTS}/v014-menu-{name}-{what}.png")

        page.evaluate("(id) => openFocus(id)", ids[0])
        page.wait_for_timeout(500)
        tabs = page.evaluate("[...document.querySelectorAll('#tabs button:not(.hidden)')].map((b) => b.dataset.tab)")
        places, moved, playing = {}, [], []
        for tab in tabs:
            page.evaluate("(t) => { window.jumps = 0; const v = $('.focus-view'), key = () => { const r = v.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].join(); }; const was = key(); window.watching = true; (function look() { if (key() !== was) jumps++; if (watching) requestAnimationFrame(look); })(); openTab(t); }", tab)
            page.wait_for_timeout(350)
            if page.evaluate("() => { watching = false; return jumps; }"):
                moved.append(tab)
            places.setdefault(page.evaluate(PLACES, FIXED), []).append(tab)
            if not page.evaluate("(id) => !!$('#focusImg')._view && $('#focusImg').getBoundingClientRect().width > 50 && players.get(id).fps() > 0", ids[0]):
                playing.append(tab)
            shot(tab.replace("x-", "").lower())
        check(f"{name}: nothing moves between {len(tabs)} sections", len(places) == 1, places)
        check(f"{name}: not even for one frame", not moved, moved)
        check(f"{name}: the picture is live in every section", not playing, playing)
        page.evaluate("openTab('x-Image')")
        was = page.evaluate(PLACES, FIXED)
        page.evaluate("$('.panel-body').scrollTop = 200")
        page.wait_for_timeout(100)
        check(f"{name}: long sections scroll and the picture stays", page.evaluate("$('.panel-body').scrollTop") > 50 and page.evaluate(PLACES, FIXED) == was)
        check(f"{name}: and it needs no extra picture stream", len(sockets) == streams, sockets[streams:])
        r = page.evaluate("(() => { const v = $('.focus-view').getBoundingClientRect(), b = $('.panel-body').getBoundingClientRect(); return [v.x, v.y, v.width, v.height, b.x, b.y, b.width, b.height, $('.focus-box').clientWidth]; })()")
        if w > h:
            check(f"{name}: the picture is on the left, big, with the settings beside it", r[2] > .36 * r[8] and r[0] + r[2] <= r[4], r)
        else:
            check(f"{name}: the picture is a band across the top, with the settings under it", r[2] > .85 * w and r[1] + r[3] <= r[5], r)
        check(f"{name}: there is room for the settings", r[7] > 100, r)
        page.evaluate("setText($('#focusRecBtn .label'), 'Stop recording')")
        check(f"{name}: Stop recording fits its button", page.evaluate("$('#focusRecBtn').scrollWidth <= $('#focusRecBtn').clientWidth"))
        page.evaluate("renderFocus()")

        # Choosing a value: beside the picture, never over it
        page.evaluate("openTab('exposure')")
        page.click("#exposureSettings .setting >> nth=0")
        page.wait_for_timeout(400)
        shot("choosing")
        over = page.evaluate("(() => { const v = $('.focus-view').getBoundingClientRect(); return [.05, .5, .95].every((x) => [.05, .5, .95].every((y) => $('.focus-view').contains(document.elementFromPoint(v.x + v.width * x, v.y + v.height * y)))); })()")
        check(f"{name}: the choices leave the whole picture in sight", over)
        check(f"{name}: and moving nothing", page.evaluate(PLACES, FIXED) == was)
        first = page.evaluate("(() => { const b = document.querySelector('#pickerOptions button').getBoundingClientRect(); return $('#picker').contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)); })()")
        check(f"{name}: the choices can be tapped", first)
        page.click("#pickerClose")
        off = page.evaluate("[...document.querySelectorAll('#focus button')].filter((e) => e.offsetParent && !e.closest('.tabs, .picker, .panel-body')).filter((e) => { const r = e.getBoundingClientRect(), b = $('.focus-box').getBoundingClientRect(); return r.left < b.left || r.right > b.right + 1 || e.scrollWidth > e.clientWidth + 1; }).map((e) => e.id)")
        check(f"{name}: every button fits", not off, off)

        # Focus, tools and rotation on the picture, away from the Monitor section
        page.evaluate("(id) => applySetting(id, 'focus_mode', 'AF-C')", ids[0])
        page.wait_for_function("focusCam().state.touch?.available")
        b = page.locator("#focusImg").bounding_box()
        page.mouse.click(b["x"] + b["width"] * .7, b["y"] + b["height"] * .6)
        page.wait_for_function("focusCam().state.touch.point")
        x, y = page.evaluate("focusCam().state.touch.point")
        check(f"{name}: tap to focus works in the Exposure section", abs(x - .7) < .02 and abs(y - .6) < .02, (x, y))
        page.click("#focusReset")
        page.wait_for_function("!focusCam().state.touch.point")
        page.evaluate("openTab('monitor')")
        page.click("#toolButtons button:has-text('False colour')")
        page.click("#toolButtons button:has-text('Histogram')")
        page.evaluate("openTab('exposure')")
        page.wait_for_timeout(500)
        check(f"{name}: the monitoring tools show in every section", page.evaluate("shown = (e) => !$(e).classList.contains('hidden') && $(e).getBoundingClientRect().width > 0, shown('#histogram') && shown('#legend')"))
        shot("tools-on")
        page.evaluate("openTab('monitor')")
        page.click("#toolButtons button:has-text('False colour')")
        page.click("#toolButtons button:has-text('Histogram')")
        page.evaluate("openTab('exposure')")
        page.evaluate("(id) => turnCam(id)", ids[0])
        page.wait_for_timeout(700)
        check(f"{name}: a turned picture is upright in it", page.evaluate("$('#focusImg').width < $('#focusImg').height"))
        now, then = (json.loads(j) for j in (page.evaluate(PLACES, FIXED), was))
        check(f"{name}: in the same box", now[:2] == then[:2] and now[3:] == then[3:], (now, then))
        shot("vertical")
        page.evaluate("setRotationOf(null, 0)")
        page.click("#holdBtn")
        page.wait_for_function("focusCam().held")
        page.wait_for_timeout(200)
        now = json.loads(page.evaluate(PLACES, FIXED))
        check(f"{name}: holding the camera moves nothing", now[1] == then[1] and now[3] == then[3] and now[-1] == then[-1], (now, then))
        page.click("#holdBtn")
        page.wait_for_function("!focusCam().held")

        # Another camera, then off: the box stays
        page.click("#nextCam")
        page.wait_for_timeout(500)
        check(f"{name}: the next camera's picture, in the same place", page.evaluate("$('#focusImg')._view.camId") == ids[1] and json.loads(page.evaluate(PLACES, FIXED))[1] == then[1])
        page.click("#powerBtn")
        page.wait_for_function("!hasPicture(focusCam())")
        page.wait_for_timeout(300)
        check(f"{name}: a camera that's off says so in the box", page.locator("#focusOffline").is_visible() and json.loads(page.evaluate(PLACES, ".focus-view"))[0] == then[1],
              (page.locator("#focusOffline").is_visible(), page.evaluate(PLACES, ".focus-view"), then[1]))
        page.click("#powerBtn")
        page.wait_for_function("hasPicture(focusCam())")
        page.click("#backBtn")
        check(f"{name}: Done closes it", page.evaluate("state.focusId") is None and page.evaluate("!$('#focusImg')._view"))
        check(f"{name}: no page errors", not errors, errors)
        page.context.close()
    browser.close()
print("ALL PASSED" if not failures else f"{len(failures)} FAILED")
sys.exit(bool(failures))
