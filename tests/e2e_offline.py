"""A camera that isn't connected: its message is whole, and clear of the name, the buttons, the values and the top row, with the
controls on and off. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 4 --port 8128
    python tests/e2e_offline.py http://127.0.0.1:8128 <screenshot folder>
"""
import sys

from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1:3]
bad = 0
HOST = """<body style="margin:0"><iframe style="position:fixed;inset:0;width:100%;height:100%;border:0" src="SRC"></iframe><script>
if (OWN) addEventListener("message", (e) => { if (e.data.ready) e.source.postMessage({type: "multicam-host", clean: true}, "*"); });</script></body>"""
SAY = ["Looking for the camera over Bluetooth...", "Relay box online. Camera: No camera found on USB. Check the cable, and set the camera's USB Connection to PC Remote.",
       "Connecting...", "Can't reach the relay box at http://relaybox.local:8080. Is it on and on the same Wi-Fi?"]
# The four cameras off, as the page would be told; the updates of the running ones don't bring them back
OFF = """async ([say, shape]) => { for (const c of state.cameras) await api("POST", `/api/cameras/${c.id}/rotation`, { rotation: shape === "upright" ? 90 : 0 });
  await new Promise((r) => setTimeout(r, 900)); const f = fillTile;
  fillTile = (t, cam) => { const i = state.cameras.indexOf(cam);
    Object.assign(cam.state, { connected: false, has_frame: false, recording: false, connecting: i !== 3, note: say[i], error: say[i] });
    f(t, cam); };
  state.cameras.forEach(updateCamera); }"""
LOOK = """() => { const seen = (e) => e.checkVisibility({ checkVisibilityCSS: true, checkOpacity: true }), box = (e) => e.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1, out = [];
  const over = [...document.querySelectorAll('.topbar, #cleanFloat')].filter(seen);
  for (const tile of document.querySelectorAll('.tile[data-id]')) {
    const name = tile.querySelector('.label').textContent, t = box(tile), text = tile.querySelector('.offline span');
    if (!seen(text)) { out.push(name + ': no message'); continue; }
    const mine = [...tile.querySelectorAll('.offline > *')].filter(seen);
    const others = over.concat([...tile.querySelectorAll('.badge, .quick-actions, .readouts, .turn-off')].filter(seen));
    for (const m of mine) {
      const r = document.createRange(); r.selectNodeContents(m); const b = m.tagName === 'BUTTON' ? box(m) : r.getBoundingClientRect();
      for (const o of others) if (hit(b, box(o))) out.push(`${name}: ${m.tagName} under ${o.id || o.className}`);
      if (b.top < t.top - 1 || b.bottom > t.bottom + 1 || b.left < t.left - 1 || b.right > t.right + 1) out.push(`${name}: ${m.tagName} sticks out`);
      for (const o of mine) if (o !== m && hit(b, box(o))) out.push(`${name}: ${m.tagName} on ${o.tagName}`);
    } }
  return out; }"""


def check(name, wrong):
    global bad
    bad += bool(wrong)
    print("FAIL" if wrong else "ok  ", name, wrong or "")


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    for name, w, h, view, own in (("phone", 412, 750, "remote", 1), ("phone-small", 360, 560, "remote", 1), ("phone-sideways", 800, 360, "remote", 1),
                                  ("phone-sideways-small", 640, 360, "remote", 1), ("phone-alone", 390, 844, "", 0), ("prompter-1024", 1024, 600, "glass", 0),
                                  ("prompter-1920", 1920, 1080, "glass", 0), ("remote-pc", 1400, 850, "remote", 1), ("pc", 1600, 900, "", 0)):
        for shape in ("wide", "upright"):
            pg = b.new_page(viewport=dict(width=w, height=h), device_scale_factor=2 if w < 950 else 1)
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            if view:
                pg.route("**/host.html", lambda r: r.fulfill(content_type="text/html", body=HOST.replace("SRC", f"{BASE}/?view={view}").replace("OWN", str(own))))
            pg.goto(BASE + ("/host.html" if view else ""))
            pg.wait_for_timeout(700)
            v = pg.frames[1] if view else pg.main_frame
            v.wait_for_function("typeof state!=='undefined'&&state.cameras.length===4&&document.querySelectorAll('.tile[data-id]').length===4")
            v.evaluate(OFF, [SAY, shape])
            check(f"{name}: the pictures are {shape}", v.evaluate("(want) => state.cameras.every((c) => isUpright(c) === want) ? '' : 'they are not'", shape == "upright"))
            for step, js in (("clean", "setClean(true)"), ("controls", "setClean(false)"), ("one", "setClean(true); showControls(state.cameras[1].id)")):
                v.evaluate(js)
                pg.wait_for_timeout(300)
                check(f"{name} {shape} {step}: the messages are clear", v.evaluate(LOOK))
                if step != "one":
                    pg.screenshot(path=f"{OUT}/v0151-{name}-{shape}-{step}.png")
            check(f"{name} {shape}: no page errors", errors)
            pg.close()
    b.close()
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
