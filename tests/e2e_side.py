"""Beside a script in the PiPrompter's remote: live switching and each camera's settings in reach, also while they record.
And how loud the prompter's microphone is, on the cameras' own page.

Not part of the pytest run (needs a browser). Start a demo, then run with Playwright:

    python -m multicam --demo 4 --port 8097 --no-window
    python tests/e2e_side.py [http://127.0.0.1:8097] [screenshot folder]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8097"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
PARENT = """<!DOCTYPE html><html><body style="margin:0;background:#000"><iframe id="f" src="BASE/?view=remote" style="border:0;width:100vw;height:100vh;display:block"></iframe>
<script>window.msgs = []; addEventListener("message", (e) => { msgs.push(e.data);
  if (e.data.ready) { say({type: "multicam-host", clean: true}); say({type: "multicam-host", side: true}); say({type: "multicam-set-clean", on: true}); } });
window.say = (m) => document.getElementById("f").contentWindow.postMessage(m, "*");</script></body></html>"""
SAYS = {"now": -20, "peak": -12, "clipping": False, "open": True, "missing": False, "state": "Working"}
failures = []


def check(label, ok, detail=""):
    print("ok  " if ok else "FAIL", label, "" if ok else f"({detail})")
    if not ok:
        failures.append(label)


def beside(browser, name, width, height, recording):
    page = browser.new_page(viewport={"width": width, "height": height})
    page.on("pageerror", lambda e: check(f"{name}: no error on the page", False, e))
    page.route("**/parent", lambda r: r.fulfill(content_type="text/html", body=PARENT.replace("BASE", BASE)))
    page.goto(BASE + "/parent")
    page.wait_for_timeout(2500)
    frame = next(f for f in page.frames if "view=remote" in f.url)
    if recording:
        name += ", recording"
        frame.evaluate("Promise.all(state.cameras.map(c => api('POST', `/api/cameras/${c.id}/record`, {on: true}).catch(() => 0)))")
        page.wait_for_timeout(1200)
        check(f"{name}: they record", frame.evaluate("state.cameras.some(c => c.state?.recording || c.recording)"))
    frame.click("#sideLive")
    page.wait_for_timeout(900)
    check(f"{name}: live", frame.evaluate("liveOn()"))
    second = frame.evaluate("state.cameras[1].id")
    frame.click(f"#switch-{second} .card-pic", position={"x": 16, "y": 16})
    page.wait_for_timeout(500)
    check(f"{name}: a press cuts", frame.evaluate("state.switcher.camera_id") == second)
    third = frame.evaluate("state.cameras[2].id")
    frame.click(f'.switch-item[data-cam="{third}"] .cam-set')
    page.wait_for_timeout(700)
    check(f"{name}: its settings, and no cut", frame.evaluate("[state.focusId, state.switcher.camera_id]") == [third, second])
    check(f"{name}: the page around it is told", page.evaluate("msgs.filter(m => m.type === 'multicam-settings').map(m => m.on)") == [True])
    if SHOTS:
        page.screenshot(path=str(SHOTS / f"side-{name}.png"))
    frame.evaluate("closeFocus()")
    page.wait_for_timeout(300)
    check(f"{name}: and when they are closed", page.evaluate("msgs.filter(m => m.type === 'multicam-settings').map(m => m.on)") == [True, False])
    auto(page, frame, name)
    frame.click("#sideLive")
    page.wait_for_timeout(500)
    check(f"{name}: live off again", not frame.evaluate("liveOn()"))
    check(f"{name}: no sound of its own there", not frame.is_visible("#soundBar"))
    page.evaluate("say({type: 'multicam-host', side: false})")
    page.wait_for_timeout(200)
    check(f"{name}: only beside a script", not frame.is_visible("#sideLive"))
    page.close()


def auto(page, frame, name):
    """Auto in one press, from live switching on or off, and off again."""
    def now():
        page.wait_for_timeout(500)
        return frame.evaluate("[liveOn(), !!state.switcher.auto]") + [frame.inner_text("#sideAuto").strip(), frame.get_attribute("#sideAuto", "aria-pressed")]

    rules = frame.evaluate("JSON.stringify(state.switcher.auto_rules)")
    check(f"{name}: Auto starts off", (was := now()) == [True, False, "Auto off", "false"], was)
    frame.click("#sideAuto")
    check(f"{name}: Auto on", (was := now()) == [True, True, "Auto on", "true"], was)
    check(f"{name}: said once", not frame.is_visible("#autoRow"))
    if SHOTS:
        page.screenshot(path=str(SHOTS / f"side-{name}-auto.png"))
    frame.click("#sideAuto")
    check(f"{name}: Auto off, still live", (was := now()) == [True, False, "Auto off", "false"], was)
    frame.click("#sideLive")
    page.wait_for_timeout(500)
    frame.click("#sideAuto")
    check(f"{name}: Auto turns live switching on too", (was := now()) == [True, True, "Auto on", "true"], was)
    frame.click("#sideLive")
    check(f"{name}: not on while live switching is off", (was := now())[0::2] == [False, "Auto off"], was)
    frame.evaluate("api('POST', '/api/switcher', {on: true, auto: false})")
    page.wait_for_timeout(500)
    check(f"{name}: how it chooses is as it was", frame.evaluate("JSON.stringify(state.switcher.auto_rules)") == rules)
    fits = "[...document.querySelectorAll('.side-bar .btn')].every(b => b.scrollWidth <= b.clientWidth + 1)"
    check(f"{name}: the words fit", frame.evaluate(fits))


def sound(browser, name, width, height):
    page = browser.new_page(viewport={"width": width, "height": height})
    said = {"now": SAYS}
    page.route("**/api/sound", lambda r: r.fulfill(json={"sound": said["now"]}))
    page.goto(BASE)
    page.wait_for_timeout(2000)
    told = []
    for more in ({}, {"clipping": True}, {"missing": True, "open": False}, {"state": "Too quiet"}, {"state": "Waiting for a mic"}, {"state": "Level at zero"}):
        said["now"] = SAYS | more
        page.wait_for_timeout(2300 if told[-1:] == ["No microphone"] else 500)
        told.append(page.inner_text("#soundBar .sound-say").strip())
    check(f"{name}: the level", told == ["-12 dB", "Too loud", "No microphone", "Too quiet", "Waiting for a mic", "Level at zero"], told)
    check(f"{name}: over no picture", page.evaluate("document.querySelector('#soundBar').getBoundingClientRect().bottom <= document.querySelector('#grid').getBoundingClientRect().top"))
    page.route("**/api/sound/listen*", lambda r: r.fulfill(headers={"X-Rate": "16000"}, body=b"\0\x10" * 8000))
    said["now"] = SAYS
    words = []
    for _ in range(3):
        page.click("#listenBtn")
        page.wait_for_timeout(400)
        words.append(page.inner_text("#listenBtn").strip())
        if SHOTS:
            page.screenshot(path=str(SHOTS / f"listen-{name}-{len(words)}.png"))
    check(f"{name}: listens, once headphones are in, and stops", words == ["Headphones in?", "Listening", "Listen"], words)
    page.click("#listenBtn")
    said["now"] = None
    page.wait_for_timeout(600)
    check(f"{name}: nothing without a prompter", not page.is_visible("#soundBar"))
    page.close()


with sync_playwright() as p:
    chromium = p.chromium.launch()
    for where in (("a column", 360, 800), ("a narrow column", 200, 600), ("a strip", 390, 160), ("wide", 900, 800)):
        beside(chromium, *where, recording=False)
    for where in (("a column", 360, 800), ("a strip", 390, 160)):
        beside(chromium, *where, recording=True)
    for where in (("a computer", 1440, 900), ("a phone", 390, 844), ("a phone on its side", 844, 390)):
        sound(chromium, *where)
    chromium.close()
print("FAILED: " + ", ".join(failures) if failures else "all well")
sys.exit(bool(failures))
