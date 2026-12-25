"""A camera that drops out while it records says so everywhere, and a person can say that it has stopped. Starts its own
multicam with made-up cameras. Needs a browser, so it's not part of the pytest run:

    python tests/e2e_unsure.py <port> <screenshot folder>
"""
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import TimeoutError, sync_playwright

PORT, OUT = int(sys.argv[1]), Path(sys.argv[2])
BASE = f"http://127.0.0.1:{PORT}"
CAMERAS = [("desk", "Desk", {}), ("a7", "A7 III", {"model": "ILCE-7M3"}), ("side", "Side", {"drop_after": 22, "away_for": 900}), ("top", "Top", {})]
SIZES = {"desktop": (1440, 900, False), "phone": (390, 844, True), "wide-phone": (844, 390, True), "prompter": (1080, 1920, True)}
LOOK = """() => { const seen = (e) => !!e && e.checkVisibility({ checkVisibilityCSS: true, checkOpacity: true }), out = [];
  const tile = document.querySelector('.tile[data-id="side"]'), all = [...tile.querySelectorAll('button, .badge, .label, .offline b, .offline span')].filter(seen);
  const chip = all.find((e) => e.matches('button') && e.textContent.includes('It has stopped'));
  if (!chip) { if (!document.documentElement.classList.contains('clean')) out.push('no way to say it has stopped'); }     // a clean view has it a tap away
  else { const r = chip.getBoundingClientRect(), t = tile.getBoundingClientRect();
    if (r.left < t.left - 1 || r.right > t.right + 1 || r.top < t.top - 1 || r.bottom > t.bottom + 1) out.push('it sticks out of the picture');
    if (Math.min(r.width, r.height) < 31.5) out.push(`it is ${r.width}x${r.height}`);
    if (!chip.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2))) out.push("it can't be pressed");
    for (const o of all) { if (o === chip || chip.contains(o) || o.contains(chip)) continue; const b = o.getBoundingClientRect();
      if (r.left < b.right - 1 && b.left < r.right - 1 && r.top < b.bottom - 1 && b.top < r.bottom - 1) out.push('it lies over ' + (o.textContent.trim() || o.className)); } }
  if (!all.some((e) => e.textContent.includes('REC?'))) out.push("the picture doesn't say REC?");
  return out; }"""
TILES = "() => [...document.querySelectorAll('.tile[data-id]')].map((t) => { const r = t.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round).join() }).join(' ')"
bad = 0


def check(name, ok, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "BAD ", name, more if not ok else "", flush=True)


def ask(path, body=None):
    r = urllib.request.Request(BASE + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=10))


def until(test, what, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if test():
                return
        except OSError:
            pass
        time.sleep(0.3)
    sys.exit("waited too long for " + what)


OUT.mkdir(parents=True, exist_ok=True)
config = Path(tempfile.mkdtemp()) / "config.json"
config.write_text(json.dumps({"cameras": [{"id": i, "name": n, "driver": "simulated", "options": {**o, "index": x}} for x, (i, n, o) in enumerate(CAMERAS)]}))
server = subprocess.Popen([sys.executable, "-m", "multicam", "--port", str(PORT), "--config", str(config)])
try:
    until(lambda: len([c for c in ask("/api/state")["cameras"] if c["state"]["connected"]]) == 4, "the cameras")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        pages, errors = {}, []
        for name, (w, h, touch) in SIZES.items():
            page = pages[name] = browser.new_context(viewport={"width": w, "height": h}, has_touch=touch, device_scale_factor=2).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE)
            page.wait_for_function("typeof state !== 'undefined' && state.cameras.length === 4 && document.querySelectorAll('.tile[data-id]').length === 4")
        ask("/api/record_all", {"on": True})
        time.sleep(2)
        before = {n: pg.evaluate(TILES) for n, pg in pages.items()}
        text = pages["desktop"].locator('.tile[data-id="a7"]').inner_text()
        check("the A7 III counts down", " left" in text and ("28:" in text or "29:" in text), text)
        pages["desktop"].screenshot(path=OUT / "recording.png")
        until(lambda: ask("/api/ping")["unsure"], "the dropout")
        try:
            pages["desktop"].get_by_text("may still be recording").first.wait_for(timeout=15000)    # told after ten seconds
            check("a notice tells it", True)
        except TimeoutError:
            check("a notice tells it", False)
        for name, page in pages.items():
            page.wait_for_timeout(500)
            page.screenshot(path=OUT / f"unsure-{name}.png")
            check(f"{name}: said, and in reach", not (wrong := page.evaluate(LOOK)), wrong)
            check(f"{name}: nothing moved", page.evaluate(TILES) == before[name])
        phone = pages["phone"]
        phone.locator('.tile[data-id="side"]').click(position={"x": 180, "y": 90})
        phone.wait_for_timeout(700)
        phone.screenshot(path=OUT / "phone-tapped.png")
        chip = phone.locator('.tile[data-id="side"] .rec-btn.unsure')
        solid = chip.is_visible() and chip.evaluate("(e) => getComputedStyle(e).backgroundColor !== 'rgba(0, 0, 0, 0)'")
        check("on a phone it is a tap away, and it can be read", solid)
        phone.keyboard.press("Escape")
        answer = ask("/api/record_all", {"on": False})
        check("Stop all says which it couldn't reach", bool(answer["errors"].get("side")) and ask("/api/ping")["busy"] == ["recording"], answer)
        time.sleep(1)
        pages["desktop"].screenshot(path=OUT / "after-stop-all.png")
        ask("/api/cameras/side/enabled", {"on": False})
        time.sleep(1)
        pages["phone"].screenshot(path=OUT / "off-phone.png")
        pages["desktop"].screenshot(path=OUT / "off-desktop.png")
        ping = ask("/api/ping")
        check("turned off: nothing waits for it, and it is still said", ping["busy"] == [] and ping["unsure"] == ["recording"], ping)
        pages["phone"].get_by_role("button", name="It has stopped").first.click()
        time.sleep(0.5)
        pages["phone"].screenshot(path=OUT / "asked.png")
        check("no notice over the question", pages["phone"].evaluate("""() => ['#askText', '#askYes', '#askNo'].every((q) => {
            const e = document.querySelector(q), r = e.getBoundingClientRect();
            return e.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)); })"""))
        pages["phone"].locator("#askYes").click()
        time.sleep(1)
        ping = ask("/api/ping")
        check("a person says it has stopped", ping["busy"] == [] == ping["unsure"], ping)
        check("and it is gone everywhere", all(pg.get_by_role("button", name="It has stopped").count() == 0 for pg in pages.values()))
        check("no errors in the pages", not errors, errors)
finally:
    server.terminate()
sys.exit(bad and 1)
