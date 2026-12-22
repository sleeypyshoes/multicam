"""Controller navigation in the PiPrompter's frame, driven like the prompter drives it.

Not part of the pytest run (needs a browser). Start a demo first, then run with Playwright:

    python -m multicam --demo 4 --port 8093
    python tests/e2e_pad.py [http://127.0.0.1:8093] [screenshot folder]

A fake prompter page (served by Playwright at <demo>/__prompter/, so the browser lets it frame the demo) holds multicam in a frame below a bar,
at 1920x1080, and sends {type: "multicam-pad", action} messages as the prompter does.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
PARENT = """<!DOCTYPE html><html><body style="margin:0;background:#000">
<div style="height:64px;background:#111;color:#fff">prompter bar</div>
<iframe id="f" src="BASE/" style="border:0;width:1920px;height:1016px;display:block"></iframe>
<script>
  window.msgs = [];
  addEventListener("message", (e) => { if (e.data && e.data.type === "multicam-pad") msgs.push(e.data); });
  window.say = (state, more) => document.getElementById("f").contentWindow.postMessage({type: "multicam-record-state", state, ...more}, "*");
  window.pad = (action) => document.getElementById("f").contentWindow.postMessage({type: "multicam-pad", action}, "*");
</script></body></html>""".replace("BASE/", BASE + "/")

WHERE = """() => {
  const el = document.querySelector('.pad-on');
  if (!el) return null;
  const tile = el.closest('.tile[data-id]');
  if (el.id) return '#' + el.id;
  if (tile && el === tile) return 'tile:' + tile.dataset.id;
  if (tile && el.dataset.key) return 'strip:' + tile.dataset.id + ':' + el.dataset.key;
  const item = el.closest('.switch-item');
  if (item) return 'card:' + item.dataset.cam + ':' + el.dataset.key;
  if (tile) return 'strip:' + tile.dataset.id + ':' + (el.className.split(' ')[1] || el.className);
  return el.tagName + '.' + el.className + ':' + el.textContent.trim().slice(0, 20);
}"""

failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(label)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.route(BASE + "/__prompter/", lambda r: r.fulfill(body=PARENT, content_type="text/html"))
        page.goto(BASE + "/__prompter/")
        page.wait_for_function("msgs.some((m) => m.ready)")
        ready = page.evaluate("msgs.find((m) => m.ready)")
        ping = page.request.get(BASE + "/api/ping").json()
        check("ready and /api/ping give the same contract version", ready["version"] == ping.get("api"), f"{ready} {ping}")
        # The prompter starts and stops the cameras: its name comes back, and the page in the frame follows
        # (the feed is read from the frame: the browser won't let the made-up prompter page open it)
        inner = page.frames[1]
        inner.evaluate("""(base) => { window.feed = []; const ws = new WebSocket(base.replace('http', 'ws') + '/ws');
            ws.onmessage = (e) => feed.push(JSON.parse(e.data)); }""", BASE)
        inner.wait_for_function("feed.some((m) => m.type === 'snapshot' && m.cameras.every((c) => c.state.connected))", timeout=10000)
        for on, state in ((True, "started"), (False, "stopped")):
            page.request.post(BASE + "/api/record_all", data={"on": on, "source": "piprompter"})
            inner.wait_for_function("(s) => feed.some((m) => m.type === 'recording' && m.state === s)", arg=state)
            ev = inner.evaluate("(s) => feed.find((m) => m.type === 'recording' && m.state === s)", state)
            check(f"the prompter's name comes back when it has {state} the cameras", ev["source"] == "piprompter", ev)
            inner.wait_for_function("(on) => state.cameras.every((c) => c.state.recording) === on", arg=on)
            check(f"the page in the frame shows it {state}", True)
        frame = page.frame_locator("#f")
        f = page.frames[1]
        f.wait_for_selector(".tile[data-id] .bottom button")
        # Start from the plain grid, whatever an earlier run left
        f.evaluate("() => api('POST', '/api/switcher', {on: false, countdown: false})")
        f.evaluate("() => api('POST', '/api/layout', {layout: 'auto'}).catch(() => {})")
        f.wait_for_function("() => document.querySelectorAll('#grid > .tile[data-id]').length === 4", timeout=5000)
        ids = f.eval_on_selector_all(".tile[data-id]", "els => els.map(e => e.dataset.id)")
        check("2x2 grid has four cameras", len(ids) == 4, ids)

        def press(*actions):
            for a in actions:
                page.evaluate("(a) => pad(a)", a)
                page.wait_for_timeout(90)
            return f.evaluate(WHERE)

        def shot(name):
            if SHOTS:
                SHOTS.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(SHOTS / f"{name}.png"))

        # ---- 2x2 grid: rows and columns
        at = press("enter")
        check("enter starts on the first camera", at == f"tile:{ids[0]}", at)
        check("right goes to the camera beside it", press("right") == f"tile:{ids[1]}")
        check("left comes back", press("left") == f"tile:{ids[0]}")
        at = press("down")
        check("down from a picture goes to its own strip", at and at.startswith(f"strip:{ids[0]}:"), at)
        strip_item = at
        at = press("down")
        check("down from the strip goes to the picture below", at == f"tile:{ids[2]}", at)
        at = press("up")
        check("up from the picture below returns to the strip above (where it was)", at == strip_item, at)
        check("up from a strip goes to its own picture", press("up") == f"tile:{ids[0]}")
        at = press("right", "down", "down")
        check("same column on the right: picture, strip, picture below", at == f"tile:{ids[3]}", at)
        at = press("up", "up", "up")
        check("up from the top row reaches the top bar", at and at.startswith("#"), at)
        bar_item = at
        at = press("down")
        check("down from the bar returns to the camera you left", at == f"tile:{ids[1]}", at)
        at = press("up")
        check("back up returns to the same bar button", at == bar_item, at)
        page.evaluate("msgs.length = 0")
        at = press("up")
        check("up from the bar hands over to the prompter", at is None and page.evaluate("msgs.some(m => m.edge === 'up')"), at)
        at = press("enter")
        check("entering again goes back to where you were", at == bar_item, at)
        # Along the strip and across into the next camera's strip
        press("down", "down")   # tile 1 -> its strip
        seen = set()
        for _ in range(25):
            at = press("right")
            seen.add(at.split(":")[1] if at and at.startswith("strip:") else at)
        check("right along a strip carries on into the next camera's strip, never to a picture",
              seen <= {ids[1]} | {ids[0]} and not any(s and s.startswith("tile") for s in seen), seen)
        shot("grid-strip")

        # ---- Quick picker: opens on A, wraps, B returns to the value
        # Left along the strips, back into the first camera's strip and its first value
        for _ in range(25):
            press("left")
        check("the first value of the first camera's strip", f.evaluate(WHERE).startswith(f"strip:{ids[0]}:"))
        on = f.evaluate(WHERE)
        press("a")
        page.wait_for_timeout(200)
        quick_open = f.evaluate("() => !!document.querySelector('#quick') && !document.querySelector('#quick').classList.contains('hidden')")
        check("A on a value opens its picker", quick_open, on)
        if quick_open:
            inside = f.evaluate("() => !!document.querySelector('#quick .pad-on')")
            check("the highlight moves into the picker", inside)
            n = f.evaluate("() => document.querySelectorAll('#quick button').length")
            seen = set()
            for _ in range(n + 3):
                press("down")
                seen.add(f.evaluate("() => document.querySelector('.pad-on')?.textContent"))
            check("down keeps moving in the picker (wraps at the end)", len(seen) > 1, seen)
            shot("picker")
            at = press("b")
            page.wait_for_timeout(150)
            at = f.evaluate(WHERE)
            check("B closes the picker and returns to the value", at == on, f"{at} vs {on}")

        # ---- A prompter that doesn't say how its recording stands (before multicam 0.13): no record button,
        # and RT is passed up, whatever is open
        boxes = "() => [...document.querySelectorAll('.top-actions > .btn')].filter(b => b.offsetParent).map(b => { const r = b.getBoundingClientRect(); return [b.id, Math.round(r.left), Math.round(r.top), Math.round(r.width)]; })"
        before = f.evaluate(boxes)
        check("Record all isn't shown inside an older prompter", "recAllBtn" not in [x[0] for x in before], before)
        check("and leaves no gap at the end of the bar", before[-1][1] + before[-1][3] > 1920 - 20, before[-1])
        records = "msgs.filter((m) => m.action === 'record').length"
        press("down", "rt")
        page.wait_for_timeout(100)
        check("RT is passed up to the prompter", page.evaluate(records) == 1 and
              not f.evaluate("() => state.cameras.some(c => c.state.recording)"))
        f.evaluate("() => api('POST', '/api/record_all', {on: true, source: 'piprompter'})")
        f.wait_for_function("() => !document.querySelector('#markBtn').disabled", timeout=8000)
        page.wait_for_timeout(300)
        check("top bar buttons keep their place and size while recording", before == f.evaluate(boxes), f"{before} -> {f.evaluate(boxes)}")
        shot("recording")
        for width in (1920, 1280, 1024):
            page.evaluate("(w) => { document.getElementById('f').style.width = w + 'px'; }", width)
            page.wait_for_timeout(150)
            row = f.evaluate(boxes)
            check(f"the bar stays on one row at {width}", len({x[2] for x in row}) == 1 and row[-1][1] + row[-1][3] <= width, row)
        page.evaluate("document.getElementById('f').style.width = '1920px'")
        page.wait_for_timeout(150)
        f.evaluate("() => api('POST', '/api/record_all', {on: false, source: 'piprompter'})")
        f.wait_for_function("() => document.querySelector('#markBtn').disabled", timeout=8000)

        # ---- A camera's settings: LB/RB for the tabs, d-pad inside, B closes, RT from anywhere
        f.evaluate("() => { state.tab = 'exposure'; openFocus(state.cameras[0].id); }")
        page.wait_for_timeout(200)
        press("down")
        check("the highlight starts in the settings", f.evaluate("() => !!document.querySelector('.tab.on .pad-on')"), f.evaluate(WHERE))
        tab = "() => document.querySelector('#tabs .on').textContent"
        press("rb")
        t1 = f.evaluate(tab)
        inside = f.evaluate("() => !!document.querySelector('.tab.on .pad-on')")
        press("lb")
        check("RB and LB go through the tabs, into their settings", t1 != "Exposure" and inside and f.evaluate(tab) == "Exposure", t1)
        here = f.evaluate(WHERE)
        check("the d-pad moves through the settings", press("right") != here)
        press("a")
        page.wait_for_timeout(350)
        check("A opens a setting's values", f.evaluate("() => !!document.querySelector('#picker:not(.hidden) .pad-on')"))
        press("b")
        page.wait_for_timeout(350)
        PLACED = "() => JSON.stringify($('.focus-view').getBoundingClientRect())"
        check("B closes the values, not the settings", f.evaluate("() => !!state.focusId && !state.picking"))
        press("b")
        page.wait_for_timeout(350)
        check("B again closes the settings", f.evaluate("() => !state.focusId"))
        # The picture and its switches are beside the settings: across to them and back
        f.evaluate("() => { state.tab = 'exposure'; openFocus(state.cameras[0].id); }")
        page.wait_for_timeout(300)
        was = f.evaluate(PLACED)
        press("enter")
        spots = [press("left") for _ in range(6)]
        check("left from the settings reaches the switches under the picture", "#powerBtn" in spots and "#holdBtn" in spots, spots)
        spots = [press("right") for _ in range(3)]
        check("right from the switches goes back to the settings", any(s and s not in ("#powerBtn", "#holdBtn") for s in spots), spots)
        spots = [press("up") for _ in range(5)]
        check("up reaches the sections or the buttons over them", any("tab" in str(s) or s in ("#focusRecBtn", "#backBtn", "#prevCam", "#nextCam") for s in spots), spots)
        check("and the picture hasn't moved", f.evaluate(PLACED) == was)
        f.evaluate("() => closeFocus()")
        page.wait_for_timeout(200)
        press("enter")
        f.evaluate("() => openFocus(state.cameras[0].id)")
        page.wait_for_timeout(150)
        press("rt")
        page.wait_for_timeout(100)
        check("RT closes a camera's settings on its way up", page.evaluate(records) == 2 and f.evaluate("() => !state.focusId"))

        # ---- The prompter says how its recording stands: the button is there, and is the prompter's
        presses = "msgs.filter((m) => m.action === 'record' && m.press === true).length"
        page.evaluate("say('idle')")
        page.wait_for_timeout(150)
        idle = f.evaluate(boxes)
        check("the record button is shown once the prompter has said idle", idle[-1][0] == "recAllBtn", idle)
        press("enter", "rt")
        page.wait_for_timeout(100)
        check("RT goes to it and presses nothing", f.evaluate(WHERE) == "#recAllBtn" and page.evaluate(records) == 2, f.evaluate(WHERE))
        press("a")
        page.wait_for_timeout(300)
        check("A on it only tells the prompter", page.evaluate(presses) == 1 and
              not f.evaluate("() => state.cameras.some(c => c.state.recording)"))
        page.evaluate("say('recording', {started_at: Date.now() - 65000, take_label: 'New freestyle'})")
        page.wait_for_timeout(150)
        text = f.evaluate("() => document.querySelector('#recAllBtn').textContent + '|' + document.querySelector('#recAllBtn').title")
        check("while the prompter records it says Stop all, with the time", text.startswith("Stop all01:0") and text.endswith("|New freestyle"), text)
        check("nothing in the bar moved", f.evaluate(boxes) == idle, f"{idle} -> {f.evaluate(boxes)}")
        f.evaluate("() => { state.tab = 'exposure'; openFocus(state.cameras[0].id); }")
        page.wait_for_timeout(150)
        press("rt")
        page.wait_for_timeout(100)
        check("RT gets to it from a camera's settings", f.evaluate(WHERE) == "#recAllBtn" and f.evaluate("() => !state.focusId"))
        page.evaluate("say('idle')")

        # ---- Y: into the highlighted camera's quick settings and back
        press("enter")
        while not (at := f.evaluate(WHERE) or "").startswith("tile:"):
            press("down")
        check("down goes to the camera's strip", press("down").startswith("strip:" + at[5:]), f.evaluate(WHERE))
        check("B in the strip goes back to its picture", press("b") == at, f.evaluate(WHERE))
        check("Y changes to the clean view, and the highlight stays", press("y") == at and f.evaluate("clean.on"))
        check("Y again brings the controls back", press("y") == at and not f.evaluate("clean.on"))

        # ---- Live switching: LB turns it on; the highlight picks a camera, A cuts, and stays put
        f.evaluate("() => { if (state.switcher.on) toggleLive(); }")
        f.evaluate("() => api('POST', '/api/switcher', {countdown: false})")
        page.wait_for_timeout(300)
        press("down")
        press("lb")
        f.wait_for_function("() => state.switcher.on && document.querySelector('.switch-card')", timeout=4000)
        page.wait_for_timeout(400)
        at = f.evaluate(WHERE)
        live0 = f.evaluate("() => state.switcher.camera_id")
        check("LB with live switching off turns it on and highlights the live camera in the switcher",
              at == f"#switch-{live0}", at)
        at = press("rb")
        target = at.removeprefix("#switch-") if at else None
        check("RB moves the highlight to the next camera without cutting",
              target and target != live0 and f.evaluate("() => state.switcher.camera_id") == live0, at)
        press("a")
        f.wait_for_function(f"() => state.switcher.camera_id === {target!r}", timeout=4000)
        page.wait_for_timeout(300)
        check("A cuts to the highlighted camera", True)
        check("after the cut the highlight stays on that camera in the switcher", f.evaluate(WHERE) == f"#switch-{target}")
        shot("live-cut")
        # D-pad around the switcher (2 by 2): right, down, left, up goes round all four
        for _ in range(4):
            if f.evaluate(WHERE) == f"#switch-{ids[0]}":
                break
            press("rb")
        walk = [press(d) for d in ("right", "down", "left", "up")]
        check("the d-pad walks the switcher's cameras as they sit on screen",
              walk == [f"#switch-{ids[1]}", f"#switch-{ids[3]}", f"#switch-{ids[2]}", f"#switch-{ids[0]}"], walk)
        at = press("left")
        check("left from the switcher goes to the live picture", at and at.startswith("tile:"), at)
        at = press("right")
        check("and right comes back to the camera you were on", at == f"#switch-{ids[0]}", at)
        # Y: the quick settings of a camera that is waiting, without cutting to it
        wait_id = next(i for i in ids if i != f.evaluate("() => state.switcher.camera_id"))
        while f.evaluate(WHERE) != f"#switch-{wait_id}":
            press("rb")
        live_before = f.evaluate("() => state.switcher.camera_id")
        at = press("y")
        check("Y on a waiting camera goes to its quick settings", at == f"card:{wait_id}:iso", at)
        iso = f"() => state.cameras.find(c => c.id === {wait_id!r}).state.settings.iso"
        was = f.evaluate(iso)
        press("a")
        page.wait_for_timeout(350)
        shot("live-quick")
        # as slow to confirm as a camera on Wi-Fi: the highlight still has to find its way back
        f.evaluate("() => { const real = window.fetch; window.fetch = async (...a) => { const r = await real(...a); if (String(a[0]).endsWith('/setting')) await new Promise(d => setTimeout(d, 700)); return r; }; }")
        press("right", "a")
        f.wait_for_function(f"() => !state.quick && state.cameras.find(c => c.id === {wait_id!r}).state.settings.iso !== {was!r}", timeout=4000)
        page.wait_for_timeout(200)
        check("A changes it there", True)
        check("the highlight is still on that value", f.evaluate(WHERE) == f"card:{wait_id}:iso", f.evaluate(WHERE))
        check("right goes along the values", press("right") == f"card:{wait_id}:shutter", f.evaluate(WHERE))
        f.evaluate("() => { while (closeNewestToast()); }")   # B closes a message that is still up first
        check("B goes back to the camera, and nothing was cut", press("b") == f"#switch-{wait_id}"
              and f.evaluate("() => state.switcher.camera_id") == live_before, f.evaluate(WHERE))
        f.evaluate("([id, v]) => applySetting(id, 'iso', v)", [wait_id, was])
        keys = f.evaluate(f"() => [...document.querySelectorAll('.switch-item[data-cam=\"{wait_id}\"] .bottom [data-key]')].filter(b => b.offsetParent).map(b => b.dataset.key)")
        check("ISO to exposure compensation, focus and all settings are there",
              keys == ["iso", "shutter", "aperture", "white_balance", "exposure_comp", "focus_mode", "rotate", "hold", "more"], keys)
        # Countdown: set 3 s, A starts it, the card shows NEXT, A again cancels
        f.evaluate("() => setCountdown(3)")
        page.wait_for_timeout(300)
        check("the countdown length shows as chosen", f.evaluate(
            "() => document.querySelector('#countRow .btn.on')?.textContent") == "3 s")
        cards = f.evaluate("() => [...document.querySelectorAll('.switch-card')].map(c => c.id)")
        live_now = f"#switch-{f.evaluate('() => state.switcher.camera_id')}"
        other = next(c for c in cards if "#" + c != live_now)
        while (at := f.evaluate(WHERE)) != "#" + other:
            at = press("rb")
        press("a")
        f.wait_for_function("() => !!state.switcher.pending", timeout=3000)
        page.wait_for_timeout(250)
        check("A with a countdown set shows NEXT and the seconds on that camera",
              f.evaluate(f"() => document.querySelector('#{other} .card-state').textContent").startswith("NEXT"))
        shot("live-countdown")
        press("a")
        f.wait_for_function("() => !state.switcher.pending", timeout=3000)
        check("pressing again during the countdown cancels it", f.evaluate("() => '#switch-' + state.switcher.camera_id") == live_now)
        f.evaluate("() => setCountdown(0)")
        # Keyboard: 1 cuts to the first camera
        page.wait_for_timeout(200)
        key = next(i for i, c in enumerate(ids) if c != f.evaluate("() => state.switcher.camera_id")) + 1
        f.locator("body").press(str(key))
        f.wait_for_function(f"() => state.switcher.camera_id === {ids[key - 1]!r}", timeout=3000)
        check("a number key cuts to that camera", True)
        check("the last cuts are listed", f.evaluate("() => document.querySelectorAll('#recentCuts li').length") >= 2)
        # Back to grid
        f.evaluate("() => document.getElementById('gridBackBtn').click()")
        f.wait_for_function("() => !state.switcher.on", timeout=3000)
        check("Back to grid turns live switching off", True)
        browser.close()
    print("\n" + (f"{len(failures)} failed: {failures}" if failures else "all passed"))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
