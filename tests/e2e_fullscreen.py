"""Record from full screen, inside the prompter. Needs a browser, so it's not part of the pytest run:

    python -m multicam --demo 2 --port 8111
    python tests/e2e_fullscreen.py [http://127.0.0.1:8111] [screenshot folder]

The parent page here does what the prompter does: a press of record opens a menu of its own over the frame.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8111"
PARENT = """<!DOCTYPE html><body style="margin:0;background:#000">
<iframe id="f" allow="fullscreen" src="%s/" style="border:0;width:100vw;height:100vh;display:block"></iframe>
<div id="pick" hidden style="position:fixed;left:40px;bottom:40px;width:300px;height:120px;background:#fff">New freestyle</div>
<script>
const WHOLE = %s, f = document.getElementById("f"), pick = document.getElementById("pick"); window.presses = 0; window.rolling = false;
const say = (m) => f.contentWindow.postMessage(m, "*");
const state = () => say({type: "multicam-record-state", state: rolling ? "recording" : "idle"});
const full = () => WHOLE && say({type: "multicam-fullscreen-state", on: !!document.fullscreenElement});
addEventListener("message", (e) => { const d = e.data;
  if (d.type === "multicam-pad" && d.ready) { state(); full(); }
  if (d.type === "multicam-pad" && d.action === "record" && d.press) { presses++; if (rolling) { rolling = false; state(); } else pick.hidden = false; }
  if (d.type === "multicam-fullscreen" && WHOLE) (d.on ? document.documentElement.requestFullscreen() : document.exitFullscreen()).catch((x) => { window.refused = String(x); }); });
addEventListener("message", (e) => { if (e.data.type === "multicam-full-key") (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen()).catch((x) => { window.refused = String(x); }); });
document.addEventListener("fullscreenchange", full);
</script>"""
failures = []


class Prompter(BaseHTTPRequestHandler):   # another origin than multicam, as the prompter's page is
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write((PARENT % (BASE, "true" if "whole" in self.path else "false")).encode())

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Prompter)
threading.Thread(target=server.serve_forever, daemon=True).start()
HOST = f"http://localhost:{server.server_port}/"


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + (f"  ({detail})" if not ok else ""))
    if not ok:
        failures.append(label)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    for whole in (False, True):
        kind = "prompter that can go full screen" if whole else "prompter of today"
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        if "-v" in sys.argv:
            page.on("console", lambda m: print("console", m.text))
            page.on("framenavigated", lambda r: print("nav", r.url))
            page.on("requestfailed", lambda r: print("failed", r.url, r.failure))
        page.goto(HOST + ("whole" if whole else "today"))
        f = page.frame_locator("#f")
        f.locator("#recAllBtn:not(.hidden)").wait_for()
        page.wait_for_timeout(500)
        shows = "() => !!document.fullscreenElement"
        seen = "() => { const r = pick.getBoundingClientRect(); return !pick.hidden && document.elementFromPoint(r.x + 50, r.y + 50) === pick; }"
        f.locator("#fullBtn, .topbar .full-btn").first.click()
        page.wait_for_function(shows)
        check(f"{kind}: the button makes it full screen", page.evaluate("document.fullscreenElement.id || 'page'") == ("page" if whole else "f"))
        f.locator("html.is-fullscreen").wait_for()
        check(f"{kind}: and offers the way out", f.locator("[aria-label='Exit full screen']").count() > 0)
        f.locator("#recAllBtn").click()
        page.wait_for_function("presses > 0")
        page.wait_for_timeout(500)
        check(f"{kind}: Record from full screen shows the prompter's menu", page.evaluate(seen))
        check(f"{kind}: {'still full screen' if whole else 'full screen ended for it'}", page.evaluate(shows) == whole)
        if len(sys.argv) > 2:
            page.screenshot(path=f"{sys.argv[2]}/fullscreen-{'new' if whole else 'today'}.png")
        # While recording, a press only stops: it stays full screen
        page.evaluate("() => { pick.hidden = true; rolling = true; state(); }")
        if not whole:
            f.locator("#fullBtn, .topbar .full-btn").first.click()
            page.wait_for_function(shows)
        page.wait_for_timeout(300)
        f.locator("#recAllBtn").click()
        page.wait_for_function("presses === 2 && !rolling")
        check(f"{kind}: stopping stays full screen", page.evaluate(shows))
        f.locator("#fullBtn, .topbar .full-btn").first.click()
        page.wait_for_function("() => !document.fullscreenElement")
        page.wait_for_timeout(200)
        check(f"{kind}: and the button ends it", f.locator("html.is-fullscreen").count() == 0)
        # Alt+Enter in the frame: the whole page, whether or not the prompter said how it stands, and the button chosen isn't pressed
        pressed = page.evaluate("presses")
        f.locator("#recAllBtn").focus()
        page.keyboard.press("Alt+Enter")
        page.wait_for_function(shows)
        check(f"{kind}: Alt+Enter makes the whole page full screen", page.evaluate("document.fullscreenElement === document.documentElement"))
        page.keyboard.press("Alt+Enter")
        page.wait_for_function("() => !document.fullscreenElement")
        page.wait_for_timeout(200)
        check(f"{kind}: and presses no button", page.evaluate("presses") == pressed, page.evaluate("presses"))
        check(f"{kind}: no errors", not errors and not page.evaluate("window.refused"), errors)
        page.close()
    page = browser.new_page(viewport={"width": 1280, "height": 720})
    page.goto(BASE)
    page.locator("#recAllBtn:not(.hidden)").wait_for()
    for on in (True, False):
        page.keyboard.press("Alt+Enter")
        page.wait_for_function(f"() => !!document.fullscreenElement === {str(on).lower()}")
        check(f"on its own page: Alt+Enter {'in' if on else 'out'}", True)
    browser.close()
print("ALL PASSED" if not failures else f"{len(failures)} FAILED")
sys.exit(bool(failures))
