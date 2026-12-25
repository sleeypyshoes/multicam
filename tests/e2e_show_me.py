"""Show me how, from the first start to the last step: by mouse, by touch and with a controller, in the window and in the
PiPrompter's frame. The real cameras (none here, then one) are never touched.

Not part of the pytest run (needs a browser). Start one that has nothing set up, then run with Playwright:

    python -m multicam --config /tmp/new/config.json --port 8094
    python tests/e2e_show_me.py [http://127.0.0.1:8094] [screenshot folder] [first|phones|controller|prompter]
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8094"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
PARENT = """<!DOCTYPE html><html><body style="margin:0;background:#000"><iframe id="f" src="BASE/?view=VIEW" style="border:0;width:100vw;height:100vh;display:block"></iframe>
<script>window.msgs = []; addEventListener("message", (e) => { msgs.push(e.data);
  if (e.data.ready) say({type: "multicam-record-state", state: "idle"}); });
window.say = (m) => document.getElementById("f").contentWindow.postMessage(m, "*");</script></body></html>"""
PAD = "window.__pad = {index: 0, axes: [0, 0, 0, 0], buttons: Array.from({length: 17}, () => ({pressed: false}))}; navigator.getGamepads = () => [window.__pad];"
PART = sys.argv[3] if len(sys.argv) > 3 else ""      # only the first needs nothing set up; each can have a server of its own
problems, failures = [], []


def check(label, ok, detail=""):
    print("ok  " if ok else "FAIL", label, "" if ok else f"({detail})")
    if not ok:
        failures.append(label)


def step(page, n):
    page.wait_for_function("(n) => showMe.step === n", arg=n, timeout=30000)


def laid_out(page, label):
    """Nothing of the page lies under the strip, and the strip's own words and buttons are all on the screen."""
    page.wait_for_timeout(350)
    bad = page.evaluate("""() => { const top = document.querySelector('#coach').getBoundingClientRect().top, bad = [];
      for (const q of ['#app', '.tile', '.tile .bottom .chip', '#backBtn']) for (const n of document.querySelectorAll(q))
        if (n.checkVisibility({checkVisibilityCSS: true}) && n.getBoundingClientRect().bottom > top + 1) bad.push(q);
      for (const n of document.querySelectorAll('#coach .btn:not(.hidden), #coachPill, #coachSay')) { const r = n.getBoundingClientRect();
        if (r.left < 0 || r.right > innerWidth + 1 || r.bottom > innerHeight + 1 || n.scrollWidth > n.clientWidth + 1) bad.push(n.id); }
      return bad; }""")
    check(f"{label}: nothing covered or cut off", not bad, bad)


def shot(page, name):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SHOTS / f"{name}.png"))


def through(page, tap, label, shots):
    """Every step, pressing only what the page points at."""
    page.wait_for_function("() => state.cameras.length === 4 && state.cameras.every((c) => c.state.connected)")
    step(page, 0)
    laid_out(page, f"{label}, first step")
    shot(shots, f"{label}-1")
    tap('.tile.sm-want, .tile .sm-want')
    step(page, 1)
    tap('#exposureSettings .sm-want')
    laid_out(page, f"{label}, ISO")
    shot(shots, f"{label}-2")
    tap('#picker .sm-want')
    step(page, 2)
    tap('#backBtn.sm-want')
    step(page, 3)
    tap('#recAllBtn.sm-want')
    step(page, 4)
    page.wait_for_function("() => !state.cameras[2].state.connected", timeout=15000)
    laid_out(page, f"{label}, a camera gone")
    shot(shots, f"{label}-3")
    step(page, 5)
    check(f"{label}: the camera came back recording", page.evaluate("() => state.cameras.every((c) => c.state.recording)"))
    tap('#recAllBtn.sm-want')
    step(page, 6)
    check(f"{label}: all have stopped", page.evaluate("() => state.cameras.every((c) => !c.state.recording)"))
    shot(shots, f"{label}-4")


def first_start(new):
    # The first start: the offer, then the practice, by mouse
    page = new(1366, 768)
    page.goto(BASE + "/")
    page.locator("#showMe:not(.hidden)").wait_for()
    page.wait_for_timeout(400)
    shot(page, "welcome")
    page.get_by_role("button", name="Show me how", exact=True).last.click()
    page.wait_for_url("**/practice/")
    through(page, lambda q: page.locator(q).first.click(), "mouse", page)
    page.get_by_role("button", name="Go through it again").click()
    step(page, 0)
    page.wait_for_function("() => state.cameras[1].state.settings.iso === '100'")
    page.get_by_role("button", name="Skip", exact=True).click()
    step(page, 1)
    page.evaluate("() => { localStorage.setItem('multicam.tools', 'x'); }")
    page.locator("#coachLeave").click()      # the strip's: the end box, with one of its own, may still be fading out
    page.wait_for_url(BASE + "/")
    page.wait_for_function("() => state.ws?.readyState === 1 && state.version")
    page.wait_for_timeout(400)
    check("asked only once", page.locator("#showMe.hidden").count() == 1)
    check("no pretend camera among the real ones", page.evaluate("() => state.cameras.length") == 0)
    check("nothing kept on this screen", page.evaluate("() => localStorage.getItem('multicam.tools')") is None)

    # A real camera that records: no way in, and a warning for whoever is in there
    cam = page.evaluate("() => api('POST', '/api/cameras', {driver: 'simulated', name: 'Real'}).then((r) => r.camera.id)")
    page.wait_for_function("() => state.cameras[0]?.state.connected")
    inside = new(1280, 720)
    inside.goto(BASE + "/practice/")
    inside.wait_for_function("() => state.cameras.length === 4")
    page.evaluate("() => api('POST', '/api/record_all', {on: true})")
    page.wait_for_function("() => state.cameras[0].state.recording")
    page.locator("#showMeBtn").click()
    check("no practice while recording", "/practice" not in page.url and page.locator(".toast.warning").count() == 1)
    inside.wait_for_function("() => showMe.filming", timeout=9000)
    inside.wait_for_timeout(400)
    shot(inside, "real-recording")
    inside.reload()
    check("a reload goes to the real cameras then", "/practice" not in inside.url)
    page.evaluate("() => api('POST', '/api/record_all', {on: false})")
    inside.context.close()
    page.evaluate("(id) => api('DELETE', '/api/cameras/' + id)", cam)


def phones(new):
    # Phones, both ways up
    for name, w, h in (("phone", 390, 844), ("phone-side", 844, 390)):
        phone = new(w, h, has_touch=True, is_mobile=True, device_scale_factor=2)
        phone.goto(BASE + "/practice/")
        through(phone, lambda q, x=phone: x.locator(q).first.tap(), name, phone)
        phone.context.close()


def controller(new):
    # A controller: only the d-pad, A and B
    pad = new(1366, 768, PAD)
    pad.goto(BASE + "/practice/")
    pad.evaluate("() => window.dispatchEvent(new Event('gamepadconnected'))")

    def press(i):
        for on in (True, False):
            pad.evaluate("([i, on]) => { __pad.buttons[i].pressed = on; }", [i, on])
            pad.wait_for_timeout(60)

    def drive(q):
        """To what is pointed at, the shortest way the highlight can walk, then A."""
        if "#backBtn" in q:      # as its words say
            press(1)
            pad.wait_for_timeout(200)
            press(1)
            return
        pad.locator(q).first.wait_for()
        seen = set()
        for _ in range(60):
            here = pad.evaluate("""(q) => { const at = document.querySelector('.pad-on'), home = document.querySelector(q).closest('.tile'),
              to = home && at && at.closest('.tile') !== home ? home : document.querySelector(q);      // first to that camera, as a person would
              if (!at) return null; if (at === to) return 'there';
              const a = at.getBoundingClientRect(), b = to.getBoundingClientRect();
              return [b.left + b.width / 2 - a.left - a.width / 2, b.top + b.height / 2 - a.top - a.height / 2, at.outerHTML.slice(0, 80)]; }""", q)
            if here == "there":
                press(0)
                return
            if here is None:
                press(13)
                continue
            dx, dy, at = here
            ways = [13 if dy > 0 else 12, 15 if dx > 0 else 14]
            if abs(dy) < 20:
                ways.reverse()
            way = next((x for x in ways if (at, x) not in seen), [12, 13, 14, 15][len(seen) % 4])
            seen.add((at, way))
            press(way)
        check(f"controller reaches {q}", False, here)

    through(pad, drive, "controller", pad)
    check("words for a controller", pad.evaluate("() => showMe.pad"))
    press(1)
    pad.wait_for_timeout(300)
    check("B closes the last card", pad.locator("#showMe.hidden").count() == 1)
    pad.context.close()


def prompter(new):
    # In the PiPrompter's frame: its own record button is never pressed, and it is told of no mark, cut or clean view
    for view, w, h in (("glass", 1920, 960), ("remote", 390, 700)):
        host = new(w, h)
        host.route(BASE + "/__prompter/", lambda r: r.fulfill(body=PARENT.replace("BASE", BASE).replace("VIEW", view), content_type="text/html"))
        host.goto(BASE + "/__prompter/")
        f = host.frames[1]
        f.wait_for_function("() => state.version")
        f.evaluate("() => openPractice()")
        host.wait_for_timeout(1500)
        f = host.frames[1]
        check(f"{view}: keeps how big things are", f.url.endswith(f"/practice/?view={view}"), f.url)
        host.evaluate("() => { msgs.length = 0; }")
        f.wait_for_function("() => typeof showMe !== 'undefined'")
        through(f, lambda q, x=f: x.locator(q).first.click(), view, host)
        f.evaluate("() => { doMark(); setClean(true); setClean(false); }")
        host.wait_for_timeout(200)
        said = host.evaluate("() => msgs.filter((m) => m.press || m.mark || /switch|clean|controls/.test(m.type))")
        check(f"{view}: the prompter hears nothing of it", not said, said)
        host.context.close()


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))

        def new(w, h, script="", **more):
            context = browser.new_context(viewport={"width": w, "height": h}, **more)
            if script:
                context.add_init_script(script)
            page = context.new_page()
            page.on("pageerror", lambda e: problems.append(str(e)))
            return page

        for name, part in (("first", first_start), ("phones", phones), ("controller", controller), ("prompter", prompter)):
            if PART in ("", name):
                part(new)
        browser.close()
    check("no page errors", not problems, problems)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
