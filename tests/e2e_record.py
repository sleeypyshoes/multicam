"""Recording and Turn off are always within reach: one way to record in every clean view and never two, and Turn off on every
picture, clear of everything else. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8129
    python tests/e2e_record.py looks|works http://127.0.0.1:8129 <screenshot folder>
"""
import os
import sys

from playwright.sync_api import sync_playwright

MODE, BASE, OUT = sys.argv[1:4]
SCENE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scene.js"), encoding="utf-8").read().split("\n", 1)[1]
bad = 0
# A stand-in for the prompter, on another origin's terms: it owns the clean view (OWN) and its strip along the bottom, or not
HOST = """<body style="margin:0;background:#0C0B14"><iframe style="position:fixed;left:0;top:0;width:100%;height:calc(100% - LIFTpx);border:0" src="SRC"></iframe>
<div style="position:fixed;bottom:0;height:LIFTpx;width:100%;background:#141220"></div><script>window.got = [];
const host = (m) => frames[0].postMessage(m, "*"), rec = (state, more) => host({ type: "multicam-record-state", state, ...more });
addEventListener("message", (e) => { got.push(e.data); if (e.data.ready) { rec("idle"); if (OWN) host({ type: "multicam-host", clean: true }); } });</script></body>"""
SEEN = "const seen = (e) => !!e && e.checkVisibility({ checkVisibilityCSS: true, checkOpacity: true });"
LOOK = "() => { " + SEEN + """ const box = (e) => { if (!e.matches('.offline span')) return e.getBoundingClientRect();
    const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); };
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1, out = [], W = innerWidth, H = innerHeight;
  const float = document.querySelector('#recFloat'), row = document.querySelector('#recAllBtn');
  const fixed = [...document.querySelectorAll('.topbar, #cleanFloat, .focus-bar, .pane-head .btn, .switch-card, .off-tile')].filter(seen);
  const inTiles = [...document.querySelectorAll('.tile[data-id]')].flatMap((t) => [...t.querySelectorAll('.badge, .readouts, .quick-actions, .frozen, .focus-reset, .offline b, .offline span')].filter(seen));
  const tops = [float, ...document.querySelectorAll('.tile[data-id] .turn-off')].filter(seen);
  for (const m of tops) { const b = box(m), who = m.id || 'turn-off of ' + m.closest('.tile').querySelector('.label').textContent;
    for (const o of fixed.concat(inTiles, tops)) if (o !== m && hit(b, box(o))) out.push(`${who} over ${o.id || o.className || o.tagName}`);
    if (b.left < 0 || b.top < 0 || b.right > W || b.bottom > H) out.push(who + ' sticks out');
    if (Math.min(b.width, b.height) < 39.5) out.push(`${who} is ${b.width}x${b.height}`);
    if (!m.contains(document.elementFromPoint((b.left + b.right) / 2, (b.top + b.bottom) / 2))) out.push(who + " can't be pressed"); }
  for (const t of document.querySelectorAll('.tile[data-id]')) if (!seen(t.querySelector('.turn-off'))) out.push('no Turn off on ' + t.querySelector('.label').textContent);
  return { wrong: out, float: seen(float), row: seen(row) }; }"""
READY = "typeof state!=='undefined'&&state.cameras.length===4&&document.querySelectorAll('.tile[data-id]').length===4&&[...players.values()].filter(p=>p.bitmap).length===4"


def check(name, ok, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", name, "" if ok else more)


def open_page(b, w, h, view, own=0, lift=0, scale=1):
    pg = b.new_page(viewport=dict(width=w, height=h), device_scale_factor=scale)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    if view:
        body = HOST.replace("SRC", f"{BASE}/?view={view}").replace("OWN", str(own)).replace("LIFT", str(lift))
        pg.route("**/host.html", lambda r: r.fulfill(content_type="text/html", body=body))
    pg.goto(BASE + ("/host.html" if view else ""))
    pg.wait_for_timeout(700)
    v = pg.frames[1] if view else pg.main_frame
    v.wait_for_function(READY)
    return pg, v


SIZES = (("phone", 412, 860, "remote", 1, 119), ("phone-sideways", 800, 360, "remote", 1, 0), ("phone-alone", 390, 844, "", 0, 0),
         ("phone-alone-sideways", 844, 390, "", 0, 0), ("prompter-1024", 1024, 600, "glass", 0, 0), ("prompter-1920", 1920, 1080, "glass", 0, 0),
         ("remote-own-button", 412, 740, "remote", 0, 0), ("pc", 1920, 1080, "", 0, 0))
DROP = """(which) => { const f = fillTile; fillTile = (t, cam) => { if (which.includes(state.cameras.indexOf(cam)))
  Object.assign(cam.state, { connected: false, has_frame: false, recording: false, connecting: true, note: "Relay box online. Camera: No camera found on USB. Check the cable, and set the camera's USB Connection to PC Remote." }); f(t, cam); };
  state.cameras.forEach(updateCamera); }"""

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    if MODE == "looks":
        for name, w, h, view, own, lift in SIZES:
            pg, v = open_page(b, w, h, view, own, lift, 2 if w < 1000 else 1)
            v.evaluate(SCENE)
            v.evaluate("() => state.cameras.forEach((c, i) => { c.name = ['Sony A7 IV', 'Sony A7 III', 'Osmo Nano', 'Phone'][i]; updateCamera(c); })")
            say = (lambda s: pg.evaluate(s)) if view else (lambda s: None)
            asked = [False] + ([True] if own else [])   # with clean: true the button is the page's, unless it asks for ours
            for ours in asked:
                if ours:
                    say("host({ type: 'multicam-host', recordFloat: true })")
                tag = name + ("-ours" if ours else "")
                want_float = bool(view) and (ours or not own)
                for step, js in (("clean", "setClean(true)"), ("one", "showControls(state.cameras[3].id)"), ("recording", "hideControls()"),
                                 ("controls", "setClean(false)")):
                    v.evaluate(js)
                    if step == "recording":
                        say("rec('recording', { started_at: Date.now() - 754000 })")
                    pg.wait_for_timeout(700)
                    got = v.evaluate(LOOK)
                    check(f"{tag} {step}: nothing is covered", not got["wrong"], got["wrong"])
                    if step == "controls":
                        check(f"{tag} {step}: no floating button", not got["float"], got)
                    elif own and not ours:
                        check(f"{tag} {step}: the page's own button counts, ours is away", not got["float"] and not got["row"], got)
                    else:
                        check(f"{tag} {step}: one record button, not two", got["float"] == want_float and got["row"] != got["float"], got)
                    pg.screenshot(path=f"{OUT}/v0151-rec-{tag}-{step}.png")
                say("rec('idle')")
            for step, js in (("focus", "setClean(true); showControls(state.cameras[3].id); const c = state.cameras[3]; if (stripOf) openFocusBar(c.id, false)"),
                             ("dropped-2", "closeFocusBar(); hideControls()"), ("dropped-4", "0")):
                if step.startswith("dropped"):
                    v.evaluate(DROP, [2, 3] if step.endswith("2") else [0, 1, 2, 3])
                v.evaluate(f"() => {{ {js} }}")
                pg.wait_for_timeout(700)
                got = v.evaluate(LOOK)
                check(f"{name} {step}: nothing is covered", not got["wrong"], got["wrong"])
                pg.screenshot(path=f"{OUT}/v0151-rec-{name}-{step}.png")
                if v.evaluate("!!state.focusId"):
                    v.evaluate("closeFocus()")
            check(f"{name}: no page errors", not pg.errors, pg.errors)
            pg.close()
    else:
        pg, v = open_page(b, 1024, 600, "glass")
        presses = lambda: pg.evaluate("got.filter((m) => m.action === 'record' && m.press).length")
        text = lambda: v.evaluate("[document.querySelector('#recFloat').className.replace(/btn|rec-float|gg-on-picture|pad-on/g, '').trim(), document.querySelector('#recFloatText').textContent]")
        pad = lambda a: (pg.evaluate("(a) => host({ type: 'multicam-pad', action: a })", a), pg.wait_for_timeout(200))
        cur = lambda: v.evaluate("(() => { const e = document.querySelector('.pad-on'); return e && (e.id || e.dataset.key || e.className.split(' ')[0]); })()")
        v.evaluate("setClean(true)")
        pg.wait_for_timeout(300)
        check("the page is told it is there", pg.evaluate("got.filter((m) => m.type === 'multicam-record-in-clean').pop()?.on") is True)
        v.click("#recFloat")
        pg.wait_for_timeout(200)
        check("a press asks the prompter", presses() == 1, presses())
        check("and claims nothing by itself", text() == ["", ""], text())
        pg.evaluate("rec('starting')")
        pg.wait_for_timeout(100)
        check("starting says so", text() == ["starting", "Starting…"], text())
        pg.evaluate("rec('recording', { started_at: Date.now() - 65000 })")
        pg.wait_for_timeout(100)
        check("recording shows the time", text()[0] == "recording" and text()[1].startswith("01:0"), text())
        pg.wait_for_timeout(1600)
        check("which runs", text()[1] >= "01:06", text())
        pg.evaluate("rec('idle')")
        pg.wait_for_timeout(100)
        check("and idle again", text() == ["", ""], text())
        v.evaluate("state.cameras[0].state.recording = true; renderTop()")
        check("a camera recording by itself doesn't change it", text()[0] == "", text())
        pg.evaluate("host({ type: 'multicam-host', recordFloat: false })")
        pg.wait_for_timeout(200)
        check("recordFloat: false hides it, and says so", not v.is_visible("#recFloat") and pg.evaluate("got.filter((m) => m.type === 'multicam-record-in-clean').pop().on") is False)
        pad("enter"); pad("rt")
        check("then RT is passed up, starting nothing", pg.evaluate("got[got.length - 1].action === 'record' && !got[got.length - 1].press"))
        pg.evaluate("host({ type: 'multicam-host', recordFloat: true })")
        pg.wait_for_timeout(200)
        pad("rt")
        check("RT goes to it", cur() == "recFloat", cur())
        n = presses(); pad("a")
        check("A presses it", presses() == n + 1)
        pad("up")
        check("up goes to a picture", cur() == "tile", cur())
        for _ in range(3):
            pad("down")
        check("down from the lowest picture reaches it", cur() == "recFloat", cur())
        pad("left")
        # Turn off with the controller: at the end of the camera's strip
        pad("a")
        check("A on a picture: its strip, not Turn off", cur() not in ("turn-off", "tile", None), cur())
        for _ in range(16):
            pad("right")
        check("right along the strip ends at Turn off", cur() == "turn-off", cur())
        pad("left")
        check("left goes back into the strip", cur() not in ("turn-off", "tile"), cur())
        pad("right"); pad("b")
        check("B goes back to the picture", cur() == "tile", cur())
        # Turn off, while it records and not
        v.evaluate("state.cameras[0].state.recording = false; renderTop()")
        ids = v.evaluate("state.cameras.map((c) => c.id)")
        server = lambda i: v.evaluate("(id) => { const c = state.cameras.find((c) => c.id === id); return [c.enabled, c.state.recording]; }", ids[i])
        api = lambda path, on: v.evaluate("([p, on]) => api('POST', p, { on })", [path, on])
        api(f"/api/cameras/{ids[1]}/record", True)
        v.wait_for_function("(id) => state.cameras.find((c) => c.id === id).state.recording", arg=ids[1])
        off = lambda i: v.click(f'.tile[data-id="{ids[i]}"] .turn-off')
        off(1)
        pg.wait_for_timeout(300)
        check("a camera that records asks first", v.is_visible("#ask") and "is recording. Stop it and turn it off?" in v.text_content("#askText"), v.text_content("#askText"))
        pg.screenshot(path=f"{OUT}/v0151-rec-ask.png")
        pad("down")
        check("the controller is in the question", cur() in ("askNo", "askYes"), cur())
        pad("b")
        pg.wait_for_timeout(400)
        check("B: it goes on recording", server(1) == [True, True] and not v.is_visible("#ask"), server(1))
        off(1); v.click("#askNo"); pg.wait_for_timeout(300)
        check("Cancel: the same", server(1) == [True, True], server(1))
        off(1); v.click("#askYes")
        v.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).enabled", arg=ids[1])
        check("Yes: stopped, then off", server(1) == [False, False], server(1))
        off(2)
        v.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).enabled", arg=ids[2])
        check("one that doesn't record goes off at once", True)
        # One that won't stop stays on
        api(f"/api/cameras/{ids[0]}/record", True)
        v.wait_for_function("(id) => state.cameras.find((c) => c.id === id).state.recording", arg=ids[0])
        pg.route("**/record", lambda r: r.fulfill(status=502, content_type="application/json", body='{"ok": false, "error": "No answer"}'))
        off(0); v.click("#askYes"); pg.wait_for_timeout(500)
        check("one that won't stop is left on", server(0) == [True, True], server(0))
        pg.unroute("**/record")
        api(f"/api/cameras/{ids[0]}/hold", True); pg.wait_for_timeout(300)
        off(0); pg.wait_for_timeout(300)
        check("on hold, it says so and stays on", server(0)[0] and not v.is_visible("#ask"))
        # The other questions: asked in the page, and nothing happens until the answer is yes. Nothing real is reached
        calls = []
        def stub(r):
            calls.append((r.request.url.split("/api/")[1], r.request.post_data))
            r.fulfill(content_type="application/json", body='{"ok": true, "version": "9.9.9", "enabled": true, "pin": "0000", "urls": []}')
        pg.route("**/api/cameras/*/update_box", stub)
        pg.route("**/api/update/restart", stub)
        pg.route("**/api/lan", stub)
        check("an address of this computer has the phone box", v.evaluate("ON_THIS_COMPUTER"))
        v.evaluate("openManager()")
        pg.wait_for_timeout(600)
        v.evaluate("state.update = { can_apply: true, status: 'ready', available: true }")
        for name, js, words in (("a relay box's update", "updateBox(state.cameras[0])", "relay box"),
                                ("a restart while recording", "state.cameras[0].state.recording = true; onUpdateClick()", "Restart now?"),
                                ("a new PIN", "[...document.querySelectorAll('#lanBox button')].find((b) => b.textContent === 'New PIN').click()", "new PIN")):
            for how in ("b", "a"):
                calls.clear()
                v.evaluate(f"() => {{ {js} }}")
                pg.wait_for_timeout(350)
                check(f"{name} is asked in the page", v.is_visible("#ask") and words in v.text_content("#askText") and not calls, (v.text_content("#askText"), calls))
                check(f"{name}: on top, and Cancel is the one marked", v.evaluate("document.querySelector('#ask .sheet').contains(document.elementFromPoint(...(({x, y, width: w, height: h}) => [x + w / 2, y + h / 2])(document.querySelector('#askYes').getBoundingClientRect())))"))
                pad("enter")
                check(f"{name}: the controller starts on Cancel", cur() == "askNo", cur())
                if how == "a":
                    pg.screenshot(path=f"{OUT}/v0151-ask-{name.split()[-1]}.png")
                    pad("right")
                pad(how)
                pg.wait_for_timeout(500)
                check(f"{name}: {'B does nothing' if how == 'b' else 'yes does it'}", len(calls) == (how == "a") and not v.is_visible("#ask"), calls)
        check("no page errors", not pg.errors, pg.errors)
    b.close()
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
