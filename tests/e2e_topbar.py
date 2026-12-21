"""The top bar is one line and nothing in it moves, at any width, idle and recording, captions on and off.

Not part of the pytest run (needs a browser). Start a demo first, then run with Playwright:

    python -m multicam --demo 4 --port 8093
    python tests/e2e_topbar.py [http://127.0.0.1:8093] [screenshot folder]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
WIDTHS = (2560, 1920, 1600, 1366, 1280, 1100, 1024, 900, 820, 768, 700, 600, 520, 430, 390, 375, 360)
# The PiPrompter's camera view: its bar is 6vw high, multicam has the rest
PARENT = """<!DOCTYPE html><html><body style="margin:0;background:#000;overflow:hidden;color:#ccc;font:700 1.7vw 'Segoe UI'">
<div style="height:6vw;background:#111;position:relative"><span style="position:absolute;left:2vw;top:1.2vw;width:25vw;height:3.6vw;
box-sizing:border-box;border:.2vw solid #fff;border-radius:.8vw;display:flex;align-items:center;justify-content:center">Prompter | Multicam</span></div>
<iframe id="f" src="BASE/" style="border:0;width:100vw;height:calc(100vh - 6vw);display:block"></iframe>
<script>
  window.msgs = [];
  const w = () => document.getElementById("f").contentWindow;
  addEventListener("message", (e) => { if (e.data?.type !== "multicam-pad") return; msgs.push(e.data);
    if (e.data.ready) w().postMessage({type: "multicam-record-state", state: "idle"}, "*"); });   // at once, as the prompter does
  window.say = (m) => w().postMessage(m, "*");
</script></body></html>""".replace("BASE/", BASE + "/")

LOOK = """() => {
  const bar = document.querySelector('.topbar').getBoundingClientRect();
  const all = [...document.querySelectorAll('.top-actions > .btn')].filter((b) => b.offsetParent);
  const lines = (el) => { const r = document.createRange(); r.selectNodeContents(el);
    return new Set([...r.getClientRects()].filter((c) => c.width > 1).map((c) => Math.round((c.top + c.bottom) / 2 / 6))).size; };
  return { step: [1, 2, 3, 4].filter((i) => document.querySelector('.topbar').classList.contains('fit-' + i)).length,
    boxes: all.map((b) => { const r = b.getBoundingClientRect(); return [b.id, Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; }),
    wrapped: all.filter((b) => [...b.querySelectorAll('span:not(.dot)')].some((s) => s.offsetParent && lines(s) > 1)).map((b) => b.id),
    spills: all.filter((b) => b.scrollWidth > b.clientWidth + 1).map((b) => b.id),
    inside: all.every((b) => { const r = b.getBoundingClientRect(); return r.left >= 0 && r.right <= bar.right + 1 && r.bottom <= bar.bottom + 1; }),
    apart: all.every((b, i) => !i || all[i - 1].getBoundingClientRect().right <= b.getBoundingClientRect().left + 1) };
}"""
failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
        print(f"FAIL {label}  ({detail})")


def main():
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for framed in (True, False):
            where = "prompter" if framed else "window"
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.route(BASE + "/__prompter/", lambda r: r.fulfill(body=PARENT, content_type="text/html"))
            page.goto(BASE + ("/__prompter/" if framed else "/"))
            f = page.frame_locator("#f") if framed else page
            f.locator(".tile[data-id] .bottom button").first.wait_for()
            f = page.frames[1] if framed else page
            f.evaluate("() => { tools.captions = true; if (state.switcher.on) toggleLive(); }")
            f.wait_for_function("() => state.cameras.every((c) => c.state.connected) && !state.switcher.on")
            for width in WIDTHS:
                height = 1080 if width >= 1600 else 768 if width > 820 else 820
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(120)
                seen = {}
                for recording in (False, True):
                    for captions in (False, True) if framed else (False,):
                        f.evaluate("(on) => api('POST', '/api/record_all', {on})", recording)
                        f.wait_for_function("(on) => state.cameras.every((c) => c.state.recording === on)", arg=recording)
                        if framed:
                            page.evaluate("(on) => say({type: 'multicam-record-state', state: on ? 'recording' : 'idle', started_at: Date.now() - 3725000})", recording)
                            page.evaluate("(on) => say({type: 'multicam-captions', phrases: on ? [{text: 'Welcome back to the workshop, today we are fitting the new bench vice'}] : []})", captions)
                        else:   # an hour in: the longest timer
                            f.evaluate("() => { for (const id in state.recStart) state.recStart[id] = Date.now() - 3725000; tickTimers(); }")
                        page.wait_for_timeout(60)
                        got = f.evaluate(LOOK)
                        name = f"{where} {width} {'recording' if recording else 'idle'}{' captions' if captions else ''}"
                        check(f"{name}: one line, nothing cut off or overlapping", not got["wrapped"] and not got["spills"] and got["inside"]
                              and got["apart"] and len({b[2] for b in got["boxes"]}) == 1, got)
                        check(f"{name}: the record button is there", got["boxes"][-1][0] == "recAllBtn", got["boxes"])
                        seen[name] = got["boxes"]
                        if recording:
                            check(f"{name}: says Stop all", f.evaluate("() => document.querySelector('#recAllLabel').textContent") == "Stop all")
                        if SHOTS and width in (1920, 1280, 768, 390) and captions == (framed and recording):
                            page.screenshot(path=str(SHOTS / f"v013-{where}-{width}-{'recording' if recording else 'idle'}.png"))
                same = len({str([x for x in b if x[0] != 'markBtn']) for b in seen.values()}) == 1
                check(f"{where} {width}: nothing moves between idle, recording and captions", same, seen)
                print(f"{where:8} {width:5}  step {got['step']}  buttons {got['boxes'][-1][4]} px high, "
                      f"{', '.join(b[0].removesuffix('Btn') for b in got['boxes'])}")
                f.evaluate("() => api('POST', '/api/record_all', {on: false})")
                if got["step"] >= 3:
                    f.evaluate("() => document.querySelector('#moreBtn').click()")
                    items = f.evaluate("() => [...document.querySelectorAll('#moreMenu .btn')].map((b) => b.id)")
                    check(f"{where} {width}: More has the rest", {"more-toolsBtn", "more-camerasBtn", "more-layoutBtn"} <= set(items), items)
                    f.evaluate("() => document.querySelector('#more-toolsBtn').click()")
                    check(f"{where} {width}: Tools opens from More", f.evaluate(
                        "() => !document.querySelector('#toolSheet').classList.contains('hidden') && document.querySelector('#moreMenu').classList.contains('hidden')"))
                    f.evaluate("() => closeTools()")
            # Live switching: the cameras waiting come at 10 a second in the prompter
            page.set_viewport_size({"width": 1920, "height": 1080})
            f.evaluate("() => toggleLive()")
            f.wait_for_function("() => state.switcher.on && document.querySelector('.switch-card')")
            page.wait_for_timeout(3500)
            rates = f.evaluate("() => state.cameras.map((c) => [c.id === state.switcher.camera_id, players.get(c.id).fps()])")
            print("live, pictures a second:", rates)
            waiting, live = [r for on, r in rates if not on], [r for on, r in rates if on]
            check(f"{where}: the live camera plays at full rate", live[0] > 11, rates)
            check(f"{where}: waiting cameras are slower only in the prompter", max(waiting) <= 11 if framed else min(waiting) > 11, rates)
            got = f.evaluate(LOOK)
            check(f"{where} live: one line", not got["wrapped"] and not got["spills"] and got["inside"] and got["apart"], got)
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"v013-{where}-live.png"))
            f.evaluate("() => toggleLive()")
            f.wait_for_function("() => !state.switcher.on")
            f.evaluate("() => openTools()")
            page.wait_for_timeout(500)
            text = f.evaluate("() => document.querySelector('#toolPicRows').innerText")
            check(f"{where}: review copies are off in Tools, and it says what they cost", "Raspberry Pi" in text
                  and f.evaluate("() => document.querySelector('#toolPicRows .btn.on').textContent") == "Off", text)
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"v013-{where}-tools.png"))
            page.close()
        browser.close()
    print("\n" + (f"{len(failures)} failed" if failures else "all passed"))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
