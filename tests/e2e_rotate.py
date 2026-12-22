"""Turned pictures and the frame rate on each picture, in the page. Needs a browser, so it's not part of the pytest run. Start a demo with four cameras:

    python -m multicam --demo 4 --port 8093
    python tests/e2e_rotate.py desktop|phone|prompter [http://127.0.0.1:8093] [screenshot folder]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

MODE = sys.argv[1] if len(sys.argv) > 1 else "desktop"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8093"
SHOTS = Path(sys.argv[3]) if len(sys.argv) > 3 else None
SIZE = {"desktop": (1600, 900), "phone": (390, 844), "prompter": (1920, 1080)}[MODE]
PARENT = f"""<!DOCTYPE html><body style="margin:0;background:#000"><div style="height:64px"></div>
<iframe src="{BASE}/" style="border:0;width:100vw;height:calc(100vh - 64px);display:block"></iframe>"""
failures = []

# Every frame the browser shows for `ms`: where each tile and its rotate button are, and whether each picture fits its tile
WATCH = """(ms) => { window.seen = []; const end = performance.now() + ms;
  const look = () => {
    const tiles = [...document.querySelectorAll('#grid .tile[data-id]')];
    const at = (e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); };
    const layout = JSON.stringify(tiles.map((t) => [t.dataset.id, at(t), at(t.querySelector('[data-key=rotate]'))]));
    const off = tiles.filter((t) => { const p = t.querySelector('.pic').getBoundingClientRect(), c = t.querySelector('canvas').getBoundingClientRect();
      const tight = Math.min(Math.abs(p.width - c.width), Math.abs(p.height - c.height)) < 2;
      return !tight || c.width > p.width + 1 || c.height > p.height + 1; }).length;
    if (seen.at(-1)?.layout !== layout || (off && !seen.at(-1).off)) seen.push({ layout, off });
    if (performance.now() < end) setTimeout(() => requestAnimationFrame(look), 0);   // after this frame's drawing
  };
  requestAnimationFrame(look); }"""

# The picture on screen, turned back and shrunk, against the camera's own: right way round, and mirrored for comparison
SAME = """(id) => { const p = players.get(id), v = [...p.views].find((x) => x.canvas.isConnected); drawView(v, p);
  const small = (draw) => { const c = document.createElement('canvas'); c.width = 32; c.height = 18; const x = c.getContext('2d');
    x.imageSmoothingQuality = 'high'; draw(x); return x.getImageData(0, 0, 32, 18).data; };
  const rot = rotationOf(id), up = rot % 180 === 90;
  const back = (flip) => small((x) => { x.translate(16, 9); x.scale(flip ? -1 : 1, 1); x.rotate(-rot * Math.PI / 180);
    x.drawImage(v.canvas, up ? -9 : -16, up ? -16 : -9, up ? 18 : 32, up ? 32 : 18); });
  const own = small((x) => x.drawImage(p.bitmap, 0, 0, 32, 18));
  const apart = (a) => a.reduce((s, q, i) => s + Math.abs(q - own[i]), 0) / (32 * 18 * 3);
  return { off: apart(back(false)), mirrored: apart(back(true)), shape: v.canvas.width / v.canvas.height }; }"""


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + f"{MODE}: {label}" + (f"  ({str(detail)[:400]})" if not ok else ""))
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
        if MODE == "prompter":
            page.route(BASE + "/__prompter/", lambda r: r.fulfill(body=PARENT, content_type="text/html"))
            page.goto(BASE + "/__prompter/")
            f = page.frame(url=BASE + "/")
        else:
            page.goto(BASE)
            f = page.main_frame
        f.wait_for_function("typeof state !== 'undefined' && state.cameras.filter((c) => c.state.connected && c.state.touch).length === 4"
                            " && [...players.values()].filter((p) => p.bitmap).length === 4")
        ids = f.evaluate("state.cameras.map((c) => c.id)")
        tile = lambda i: f".tile[data-id='{ids[i]}']"
        turn = lambda i: f.click(f"{tile(i)} [data-key=rotate]")

        def shot(name):
            if SHOTS:
                page.wait_for_timeout(300)
                page.screenshot(path=str(SHOTS / f"v014-rotate-{MODE}-{name}.png"))

        def everyone(r):
            f.evaluate("(r) => api('POST', '/api/rotation', {rotation: r})", r)
            f.wait_for_function("(r) => state.cameras.every((c) => c.rotation === r)", arg=r)
            page.wait_for_timeout(1300)

        def watched(do, ms=2200):
            f.evaluate(WATCH, ms)
            page.wait_for_timeout(100)
            do()
            page.wait_for_timeout(ms)
            return f.evaluate("seen")

        everyone(0)
        # One, two and three upright: nothing on the page moves at all. A phone fits the mix, once after each turn
        seen = watched(lambda: (turn(0), page.wait_for_timeout(1200), turn(3)), 3600)
        check("turning a picture among wide ones moves no tile and no button", len(seen) == 1 or (MODE == "phone" and len(seen) <= 3), [s["layout"] for s in seen])
        check("every picture always fits its tile", not any(s["off"] for s in seen), seen)
        check("turned 90 degrees", f.evaluate("state.cameras.map((c) => c.rotation)") == [90, 0, 0, 90])
        shot("grid-mixed")

        # All upright: the grid changes once, after the tapping is over, in one step
        turn(1)
        seen = watched(lambda: (turn(2), turn(2), page.wait_for_timeout(300), turn(2)), 3000)
        steps = len(seen) - 1
        wide_screen = MODE != "phone"
        check("the last one turned, back and turned again: one change of layout, in one step", steps == 1, [s["layout"] for s in seen])
        check("... with no picture out of place in between", not any(s["off"] for s in seen), seen)
        order = f.evaluate("[...document.querySelectorAll('#grid .tile[data-id]')].map((t) => t.dataset.id)")
        check("the cameras keep their order", order == ids)
        if wide_screen:
            tops = f.evaluate("[...document.querySelectorAll('#grid .tile[data-id]')].map((t) => Math.round(t.getBoundingClientRect().top))")
            check("all upright: side by side in one row", len(set(tops)) == 1, tops)
        shot("grid-all-upright")
        f.evaluate("location.reload()") if MODE != "prompter" else page.reload()
        page.wait_for_timeout(500)
        f = page.frame(url=BASE + "/") if MODE == "prompter" else page.main_frame
        f.wait_for_function("typeof state !== 'undefined' && state.cameras.length === 4 && [...players.values()].filter((p) => p.bitmap).length === 4")
        check("kept after a reload", f.evaluate("state.cameras.map((c) => c.rotation)") == [90, 90, 270, 90])

        # The drawing, with and without the GPU tools, against the camera's own picture
        for rot in (90, 180, 270, 0):
            everyone(rot)
            for gpu in (False, True):
                f.evaluate("(on) => { tools.zebra = on; tools.zebraLevel = 100; tools.focusBoxes = false; }", gpu)
                got = f.evaluate(SAME, ids[0])
                check(f"{rot} degrees{', GPU tools' if gpu else ''}: turned the right way, not mirrored or stretched",
                      got["off"] < 6 and got["mirrored"] > 3 * got["off"] and (got["shape"] < 1) == (rot in (90, 270)), got)
            f.evaluate("tools.zebra = false; tools.focusBoxes = true")

        # Taps: the camera gets the place in its own frame, and the mark is where the finger was
        for rot, want in ((90, (.7, .75)), (180, (.75, .3)), (270, (.3, .25)), (0, (.25, .7))):
            everyone(rot)
            r = f.evaluate("(s) => { const r = document.querySelector(s + ' canvas').getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }", tile(1))
            top = 64 if MODE == "prompter" else 0
            with page.expect_request(lambda q: "/settings" in q.url or "/setting" in q.url) as asked:
                page.mouse.click(r[0] + r[2] * .25, top + r[1] + r[3] * .7)
            x, y = (float(v) for v in str(asked.value.post_data_json["value"]).split(","))
            check(f"{rot} degrees: a tap reaches the camera's own place", abs(x - want[0]) < .02 and abs(y - want[1]) < .02, (x, y, want))
            u, v = f.evaluate("(id) => { const t = tapMarks.get(id); return toScreen(rotationOf(id), t.x, t.y); }", ids[1])
            check(f"{rot} degrees: marked where it was tapped", abs(u - .25) < .02 and abs(v - .7) < .02, (u, v))
            page.wait_for_timeout(200)

        # The preview's frame rate on each picture
        badge = f"{tile(2)} .fps-badge"
        read = lambda: f.evaluate("(s) => { const e = document.querySelector(s), r = e.getBoundingClientRect(); return [e.textContent, e.className, Math.round(r.width * 10), parseFloat(e.querySelector('.num').textContent)]; }", badge)
        page.wait_for_timeout(3200)
        normal = read()
        true_rate = f.evaluate("(id) => { const t = players.get(id).times; return 1000 * (t.length - 1) / (t.at(-1) - t[0]); }", ids[2])
        check("fps: says it is the preview, with the rate of this screen", normal[0].startswith("Preview ") and normal[0].endswith(" fps")
              and abs(normal[3] - true_rate) < 2 and " low" not in normal[1] and " bad" not in normal[1], (normal, true_rate))
        shot("fps")
        everyone(90)
        ready = read()
        f.evaluate("(id) => players.get(id).ws.send('fps=5')", ids[2])   # as if the network only let 5 through
        page.wait_for_timeout(4000)
        low = read()
        check("fps: amber under half of what it should be", " low" in low[1] and 4 < low[3] < 6, low)
        f.evaluate("(id) => players.get(id).ws.send('fps=1')", ids[2])
        page.wait_for_timeout(4500)
        bad = read()
        check("fps: red under 3", " bad" in bad[1] and bad[3] < 2, bad)
        check("fps: the badge never changes size", ready[2] == low[2] == bad[2], (ready, low, bad))
        shot("fps-slow")
        f.evaluate("(id) => players.get(id).ws.send('fps=0')", ids[2])
        page.wait_for_timeout(3300)
        # A camera that sends every picture twice: half as many count, and the picture isn't called frozen
        rate = f.evaluate("""async (id) => { const p = players.get(id), real = p.ws.onmessage; let seq = 5e6, shown = 0; const draw = p.redraw;
          p.redraw = function () { shown++; draw.call(p); };
          p.ws.onmessage = (e) => { for (let i = 0; i < 3; i++) { const b = e.data.slice(0); new DataView(b).setUint32(0, seq++); real({ data: b }); } };
          p.times = []; shown = 0; const from = performance.now(); await new Promise((r) => setTimeout(r, 3000));
          const got = [p.rate(), shown / (performance.now() - from) * 1000]; p.ws.onmessage = real; delete p.redraw; return got; }""", ids[2])
        check("fps: a repeated picture doesn't count and isn't drawn again", rate[0] < normal[3] * 1.3 and abs(rate[0] - rate[1]) < 2, (rate, normal))
        covered = f.evaluate("""(s) => { const id = state.cameras[2].id, e = document.querySelector(s), b = e.getBoundingClientRect(),
          c = e.closest('.pic').querySelector('canvas').getBoundingClientRect(), keep = focusBoxes.get(id), out = [];
          const u = (b.left + b.width / 2 - c.left) / c.width, v = (b.top - c.top) / c.height, [x, y] = toCamera(rotationOf(id), Math.min(1, Math.max(0, u)), Math.min(.97, v));
          focusBoxes.set(id, [{ x: x - .08, y: y - .08, w: .16, h: .16, state: 'focused' }]); markFps(); out.push(e.classList.contains('away'));
          focusBoxes.set(id, [{ x: .45, y: .45, w: .1, h: .1, state: 'focused' }]); markFps(); out.push(e.classList.contains('away'));
          focusBoxes.set(id, keep); return out; }""", badge)
        inside = f.evaluate("(s) => { const e = document.querySelector(s), b = e.getBoundingClientRect(), c = e.closest('.pic').querySelector('canvas').getBoundingClientRect(); return b.right > c.left; }", badge)
        check("fps: steps aside for a focus frame, on a turned picture too", MODE == "phone" or covered == [inside, False], (covered, inside))
        f.evaluate("openTools()")
        f.click("#toolRows .tool-row:has(b:text-is('Preview fps')) button")
        check("fps: off in Tools", f.locator(".fps-badge:not(.hidden)").count() == 0)
        f.click("#toolRows .tool-row:has(b:text-is('Preview fps')) button")
        check("fps: and on again", f.locator(".fps-badge:not(.hidden)").count() == 4)
        f.evaluate("closeTools()")
        everyone(0)

        # Two cameras: the wide one gets the width the upright one doesn't need
        f.evaluate("api('POST', '/api/layout', {layout: '2'})")
        page.wait_for_timeout(400)
        seen = watched(lambda: turn(0))
        check("one of two turned: at most one change of layout", len(seen) - 1 == 1 and not any(s["off"] for s in seen), seen)
        shot("two-mixed")
        f.evaluate("api('POST', '/api/layout', {layout: 'auto'})")

        # Live switching: the switcher stays put whichever way the live picture is
        f.evaluate("api('POST', '/api/switcher', {on: true, countdown: false})")
        f.wait_for_selector(".switch-card")
        page.wait_for_timeout(500)
        cards = "JSON.stringify([...document.querySelectorAll('.switch-card, .switch-item [data-key=rotate], #countRow')].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }))"
        was = f.evaluate(cards)
        f.click(f".switch-item[data-cam='{ids[1]}'] [data-key=rotate]")
        f.evaluate("(id) => api('POST', '/api/switch', {camera_id: id})", ids[1])
        page.wait_for_timeout(1500)
        check("live switching: turning and cutting move nothing in the switcher", f.evaluate(cards) == was)
        over = f.evaluate("[...document.querySelectorAll('.card-strip button')].filter((e) => { const r = e.getBoundingClientRect(), t = e.closest('.switch-item').getBoundingClientRect(); return r.width && r.right > t.right + 1; }).map((e) => e.dataset.key)")
        check("live switching: no button runs off its card", not over, over)
        shape = f.evaluate("(() => { const c = document.querySelector('.tile.on-air canvas'); return c.width / c.height; })()")
        check("live switching: the live picture is upright", shape < 1, shape)
        shot("live")
        f.evaluate("api('POST', '/api/switcher', {on: false})")
        f.wait_for_selector(".switch-card", state="detached")

        # The large view on the Monitor tab
        f.evaluate("(id) => { openFocus(id); openTab('monitor'); }", ids[0])
        f.wait_for_selector("#toolButtons button")
        page.wait_for_timeout(400)
        shape = f.evaluate("(() => { const c = document.querySelector('#focusImg'); return c.width / c.height; })()")
        check("Monitor: the picture is upright", shape < 1, shape)
        shot("monitor")
        f.click("#toolButtons button:has-text('Rotate')")
        page.wait_for_timeout(300)
        check("Monitor: Rotate turns it on", f.evaluate("focusCam().rotation") == 180)
        f.evaluate("closeFocus(); openTools()")
        f.click("#rotateRows button:has-text('Vertical (270')")
        f.wait_for_function("state.cameras.every((c) => c.rotation === 270)")
        shot("tools")
        f.click("#rotateRows button:has-text('Horizontal')")
        f.wait_for_function("state.cameras.every((c) => c.rotation === 0)")
        f.evaluate("closeTools()")
        page.wait_for_timeout(1300)
        check("back to wide: the grid as it was", f.evaluate("$('#grid').className").replace(" fitted", "") == "grid n4")
        over = f.evaluate("[...document.querySelectorAll('.bottom button')].filter((e) => { const r = e.getBoundingClientRect(), t = e.closest('.tile').getBoundingClientRect(); return r.width && (r.right > t.right + 1 || r.left < t.left - 1); }).map((e) => [e.dataset.key, Math.round(e.getBoundingClientRect().right - e.closest('.tile').getBoundingClientRect().right)])")
        check("no button runs off its tile", not over, over)
        check("no page errors", not errors, errors)
        browser.close()
    print("ALL PASSED" if not failures else f"{len(failures)} FAILED")
    sys.exit(bool(failures))


main()
