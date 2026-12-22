"""Little room: the controls lie over the pictures and never change their size. And the page always starts, however late its
scripts come. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8128
    python tests/e2e_overlay.py sizes|loads http://127.0.0.1:8128 <screenshot folder>
"""
import os
import random
import sys

from playwright.sync_api import sync_playwright

MODE, BASE, OUT = sys.argv[1:4]
SCENE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scene.js"), encoding="utf-8").read().split("\n", 1)[1]
HOST = """<body style="margin:0"><iframe style="position:fixed;inset:0;width:100%;height:100%;border:0" src="SRC"></iframe><script>
if ("OWN") addEventListener("message", (e) => { if (e.data.ready) e.source.postMessage({type: "multicam-host", clean: true}, "*"); });</script></body>"""
READY = "typeof state!=='undefined'&&state.cameras.length===4&&[...players.values()].filter(p=>p.bitmap).length===4"
FAKE = """() => { const f = fillTile; fillTile = (t, cam) => { const s = cam.state, i = state.cameras.indexOf(cam);
  if (!i) { s.recording = true; state.recStart[cam.id] ??= Date.now() - 754000; } if (i === 1) s.battery = 11;
  cam.name = ['Sony A7 IV', 'Sony A7 III', 'Osmo Nano', 'Phone'][i]; return f(t, cam); };
  state.cameras.forEach(updateCamera); }"""
RECTS = "JSON.stringify([...document.querySelectorAll('.tile,.tile .pic canvas')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height].map(Math.round)}))"
OVER = """(()=>{const vis=[...document.querySelectorAll('.tile .badge,.tile .readouts,.tile .quick-actions,.topbar,#cleanFloat')].filter(e=>e.checkVisibility({checkVisibilityCSS:true,checkOpacity:true})).map(e=>[e.className||e.id,e.getBoundingClientRect()]);
 const bad=[];for(let i=0;i<vis.length;i++)for(let j=i+1;j<vis.length;j++){const a=vis[i][1],b=vis[j][1];if(a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1)bad.push([vis[i][0],vis[j][0]])}return bad})()"""
WIDE = "[...document.querySelectorAll('.tile .readouts,.tile .quick-actions,.topbar')].filter(e=>e.checkVisibility()&&(e.scrollWidth>e.clientWidth+1||[...e.children].some(c=>c.checkVisibility()&&c.getBoundingClientRect().left<e.getBoundingClientRect().left-1)||e.getBoundingClientRect().left<e.closest('.tile, #app').getBoundingClientRect().left-1)).map(e=>e.className)"
bad = 0


def check(name, ok, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", name, "" if ok else more)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for name, w, h, view, own in (("phone-sideways", 640, 360, "remote", 1), ("phone-sideways-big", 915, 412, "remote", 1), ("phone-sideways-707", 707, 360, "remote", 1), ("phone-upright", 412, 690, "remote", 1),
                                  ("tablet", 1024, 700, "remote", 1), ("prompter-1024", 1024, 600, "glass", 0), ("prompter-1024-own-button", 1024, 600, "glass", 1),
                                  ("phone-sideways-alone", 844, 390, "", 0)) if MODE == "sizes" else ():
        pg = b.new_page(viewport=dict(width=w, height=h), device_scale_factor=2 if w < 950 else 1.5)
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        if view:
            pg.route("**/host.html", lambda r: r.fulfill(content_type="text/html", body=HOST.replace("SRC", f"{BASE}/?view={view}").replace('"OWN"', str(own))))
            pg.goto(BASE + "/host.html")
            pg.wait_for_timeout(600)
        else:
            pg.goto(BASE)
        v = pg.frames[1] if view else pg.main_frame
        v.wait_for_function(READY)
        v.evaluate(SCENE)
        v.evaluate(FAKE)
        v.evaluate("setClean(true)")
        pg.wait_for_timeout(500)
        was = v.evaluate(RECTS)
        check(f"{name}: clean: nothing overlaps", not v.evaluate(OVER), v.evaluate(OVER))
        v.evaluate("setClean(false)")
        pg.wait_for_timeout(400)
        check(f"{name}: with the controls every picture has the same size and place", v.evaluate(RECTS) == was, (was, v.evaluate(RECTS)))
        check(f"{name}: nothing overlaps", not v.evaluate(OVER), v.evaluate(OVER))
        check(f"{name}: everything fits", not v.evaluate(WIDE), v.evaluate(WIDE))
        pg.screenshot(path=f"{OUT}/v015-overlay-{name}.png")
        v.evaluate("setClean(true); showControls(state.cameras[1].id)")
        pg.wait_for_timeout(300)
        check(f"{name}: one camera's controls too", v.evaluate(RECTS) == was and not v.evaluate(OVER), v.evaluate(OVER))
        check(f"{name}: no page errors", not errors, errors)
        pg.close()

    # 50 loads, each script held up for up to a third of a second, some on a slow processor
    errors, late = [], 0
    ctx = b.new_context()
    for k in range(50 if MODE == "loads" else 0):
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        slow = {n: random.Random(k * 10 + i).choice([0, 0, 60, 330]) for i, n in enumerate(("picture", "guides", "wheel", "app", "clean", "pad"))}
        if k % 2:
            ctx.new_cdp_session(pg).send("Emulation.setCPUThrottlingRate", {"rate": 4})

        def hold(route):
            name = route.request.url.rsplit("/", 1)[1].split(".")[0]
            pg.wait_for_timeout(slow.get(name, 0))
            route.continue_()
        pg.route("**/static/*.js", hold)
        pg.goto(BASE, wait_until="commit")
        try:
            pg.wait_for_function("typeof state!=='undefined'&&state.cameras.length===4&&document.querySelector('#cleanBtn').title&&document.querySelector('.tile[data-id]')", timeout=8000)
        except Exception:   # noqa: BLE001
            late += 1
        pg.close()
    if MODE == "loads":
        check("50 loads with late scripts: the page always starts", not late, late)
        check("and without errors", not errors, errors[:3])
    b.close()
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
