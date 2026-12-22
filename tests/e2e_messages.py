"""The messages in the corner, and the sizes on the prompter's glass, on its remote and in a window.

Not part of the pytest run (needs a browser). Start a demo first, then run with Playwright:

    python -m multicam --demo 4 --port 8093
    python tests/e2e_messages.py [http://127.0.0.1:8093] [screenshot folder] [sizes | messages]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
PART = sys.argv[3] if len(sys.argv) > 3 else "all"   # the two parts can run side by side
PARENT = """<!DOCTYPE html><html><body style="margin:0;background:#000;overflow:hidden">
<div style="height:6vw;background:#111"></div>
<iframe id="f" src="SRC" style="border:0;width:100vw;height:calc(100vh - 6vw);display:block"></iframe>
<script>
  window.msgs = [];
  const w = () => document.getElementById("f").contentWindow;
  addEventListener("message", (e) => { msgs.push(e.data);
    if (e.data.ready) w().postMessage({type: "multicam-record-state", state: "idle"}, "*"); });
  window.say = (m) => w().postMessage(m, "*");
  window.pad = (action) => say({type: "multicam-pad", action});
</script></body></html>"""
SIZES = """() => { const px = (s) => parseFloat(getComputedStyle(document.querySelector(s)).fontSize);
  return { bar: Math.round(document.querySelector('#toolsBtn').getBoundingClientRect().height), barFont: px('#toolsBtn'),
    strip: px('.tile .bottom') }; }"""
# Cards inside the window, off its middle, off the record button and off the row of buttons under them
PLACED = """() => { const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  const r = (n) => n.getBoundingClientRect(), cards = [...document.querySelectorAll('.toast')].map(r);
  // (three long ones in a low window may reach the picture above's row, never the one under them)
  const rows = [...document.querySelectorAll(document.documentElement.classList.contains('phone') ? '.tile .readouts' : '.tile .bottom')].map(r), low = Math.max(...rows.map((k) => k.bottom));
  const keep = [...document.querySelectorAll('#recAllBtn, .captions:not(.hidden)')].map(r).concat(rows.filter((k) => k.bottom > low - 5));
  const mid = { left: innerWidth / 2 - 2, right: innerWidth / 2 + 2, top: innerHeight / 2 - 2, bottom: innerHeight / 2 + 2 };
  return { n: cards.length, inside: cards.every((c) => c.left >= 0 && c.right <= innerWidth && c.top >= 0 && c.bottom <= innerHeight),
    clear: cards.every((c) => !keep.some((k) => hit(c, k))), middle: cards.some((c) => hit(c, mid)),
    cross: [...document.querySelectorAll('.toast button')].every((b) => r(b).width >= 44 && r(b).height >= 44), width: cards[0]?.width }; }"""
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + ("" if ok else f"  ({detail})"))
    if not ok:
        failures.append(label)


def opened(browser, how, w, h, **more):
    """how: window, or what the frame's address says: none, glass, remote"""
    page = browser.new_page(viewport={"width": w, "height": h}, **more)
    page.add_init_script("localStorage['multicam.clean'] ??= '0'")   # phones start with the clean view, see e2e_clean.py
    page.set_default_timeout(15000)
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    src = BASE + "/" + ("" if how in ("window", "none") else f"?view={how}")
    page.route(BASE + "/__prompter/", lambda r: r.fulfill(body=PARENT.replace("SRC", src), content_type="text/html"))
    page.goto(BASE + "/" if how == "window" else BASE + "/__prompter/")
    f = page if how == "window" else page.frames[1]
    f.wait_for_function("() => typeof state !== 'undefined' && state.cameras.length && state.cameras.every((c) => c.state.connected)")
    f.locator(".tile .bottom .q").first.wait_for()
    page.wait_for_timeout(300)
    return page, f


def cards(f):
    return f.evaluate("[...document.querySelectorAll('.toast')].map((t) => [t.classList[1], t.querySelector('.t').textContent])")


def sizes(browser):
    # ----- sizes
    for w, h, scale in ((1280, 720, 1), (1530, 732, 2.5), (1920, 1080, 1), (2560, 1440, 1), (3840, 2160, 1), (390, 844, 1)):
        got = {}
        for how in ("window", "none", "glass", "remote"):
            page, f = opened(browser, how, w, h, device_scale_factor=scale)
            got[how] = f.evaluate(SIZES)
            f.evaluate("() => { toast('Wide: ISO 6400 isn\\'t available while recording', 'error'); toast('Close is on hold. Tap its padlock to release it', 'warning'); toast('Marked', 'ok'); }")
            page.wait_for_timeout(400)
            at = f.evaluate(PLACED)
            check(f"{w}x{h} {how}: cards in the corner, clear of the buttons", at["n"] == 3 and at["inside"] and at["clear"]
                  and at["cross"] and (w < 1000 or not at["middle"]), at)
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"v014-size-{how}-{w}x{h}.png"))
            check(f"{w}x{h} {how}: no page errors", not page.errors, page.errors)
            page.close()
        print("     ", w, h, got)
        check(f"{w}x{h}: framed without a word is the glass, the remote is as a window", got["none"] == got["glass"]
              and abs(got["remote"]["strip"] - got["window"]["strip"]) < 1 and got["remote"]["bar"] == got["window"]["bar"], got)
        check(f"{w}x{h}: the remote's bar stays moderate, the glass is no smaller", got["remote"]["bar"] <= 60
              and got["remote"]["barFont"] <= 20 and got["remote"]["strip"] <= 22 and got["glass"]["bar"] >= got["remote"]["bar"], got)


def messages(browser):
    # ----- messages in a window
    page, f = opened(browser, "window", 1280, 720)
    f.evaluate("toast('One', 'ok')")
    check("a card says its kind", cards(f) == [["ok", "One"]], cards(f))
    f.evaluate("toast('One', 'ok')")
    check("the same again refreshes it", len(cards(f)) == 1, cards(f))
    f.evaluate("toast('Bad', 'error'); toast('Two'); toast('Three')")
    check("three at most, and an error outlasts the rest", cards(f) == [["error", "Bad"], ["info", "Two"], ["info", "Three"]], cards(f))
    page.locator(".toast", has_text="Two").click()
    check("a tap anywhere closes it", [c[1] for c in cards(f)] == ["Bad", "Three"], cards(f))
    page.locator(".toast", has_text="Three").locator("button").click()
    check("so does the cross", [c[1] for c in cards(f)] == ["Bad"], cards(f))
    f.evaluate("toast('Info'); toast('Careful', 'warning')")
    page.wait_for_timeout(4600)
    check("after 4 s ok and info are gone, warnings not yet", [c[1] for c in cards(f)] == ["Bad", "Careful"], cards(f))
    page.wait_for_timeout(2000)
    check("after 6 s warnings are gone, errors stay", [c[1] for c in cards(f)] == ["Bad"], cards(f))
    page.locator(".tile .q.iso").first.click()
    page.locator("#quick:not(.hidden)").wait_for()
    page.keyboard.press("Escape")
    check("Escape closes a pop-up before a message", len(cards(f)) == 1 and "hidden" in page.locator("#quick").get_attribute("class"), cards(f))
    page.keyboard.press("Escape")
    check("then the message", not cards(f), cards(f))
    texts = page.evaluate("""() => { const c = {id: 'x', key: 'shutter', label: 'Shutter'}; return [quickName('shutter', 'Auto'), quickName('shutter', '1/50'),
      quickName('aperture', 'Auto'), quickName('aperture', 'f/2.8'), quickName('iso', 'Auto'), quickName('white_balance', 'Auto')]; }""")
    check("a bare Auto says what is on auto", texts == ["Shutter", "", "Iris", "", "ISO", "WB"], texts)
    check("no page errors", not page.errors, page.errors)
    page.close()

    # ----- in a prompter
    page, f = opened(browser, "glass", 1920, 1080)
    check("ready says messages can be passed up", page.evaluate("msgs.find((m) => m.ready).toasts") is True)
    page.evaluate("pad('enter'); pad('down')")
    page.wait_for_timeout(150)
    on = "document.querySelector('.pad-on')?.outerHTML.slice(0, 60)"
    before = f.evaluate(on)
    f.evaluate("toast('First', 'error'); toast('Second', 'error')")
    page.evaluate("pad('b')")
    page.wait_for_timeout(100)
    check("B closes the newest card, and the highlight stays", [c[1] for c in cards(f)] == ["First"] and f.evaluate(on) == before, (cards(f), before))
    check("and doesn't leave multicam", not page.evaluate("msgs.some((m) => m.back)"))
    f.evaluate("openTools()")
    page.wait_for_timeout(300)
    page.evaluate("pad('b')")
    page.wait_for_timeout(300)
    check("with a sheet open, B closes the sheet", [c[1] for c in cards(f)] == ["First"]
          and f.evaluate("document.querySelector('#toolSheet').classList.contains('hidden')"), cards(f))
    page.evaluate("say({type: 'multicam-captions', phrases: [{text: 'Welcome back to the workshop'}]})")
    page.wait_for_timeout(600)
    check("above the captions", f.evaluate(PLACED)["clear"], f.evaluate(PLACED))
    page.evaluate("say({type: 'multicam-host', toasts: true})")
    page.wait_for_timeout(100)
    sent = page.evaluate("msgs.filter((m) => m.type === 'multicam-toast')")
    check("a prompter that shows them gets the ones still up", not cards(f) and [(m["kind"], m["text"]) for m in sent] == [("error", "First")], sent)
    f.evaluate("toast('Hello', 'warning'); toast('Hello', 'warning')")
    page.wait_for_timeout(100)
    sent = page.evaluate("msgs.filter((m) => m.type === 'multicam-toast')")
    check("and every one after, none drawn here", not cards(f) and [m["text"] for m in sent] == ["First", "Hello", "Hello"]
          and len({m["id"] for m in sent}) == 3, sent)
    page.evaluate("pad('enter')")
    for _i in range(4):   # out of a strip, if the highlight is in one
        page.evaluate("pad('b')")
    page.wait_for_timeout(100)
    check("B with nothing open asks the prompter", page.evaluate("msgs.some((m) => m.action === 'toast-close') && !msgs.some((m) => m.back)"))
    page.evaluate("say({type: 'multicam-host', toasts: false})")
    page.wait_for_timeout(100)
    f.evaluate("toast('Mine', 'ok')")
    check("and back, when it says so", cards(f) == [["ok", "Mine"]], cards(f))
    check("no page errors in the frame", not page.errors, page.errors)


def main():
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        if PART != "messages":
            sizes(browser)
        if PART != "sizes":
            messages(browser)
        browser.close()
    print("\n" + (f"{len(failures)} failed" if failures else "all passed"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
