"""Flip and lenses on the picture of a phone's or tablet's own camera, and in the Add form. Needs a browser, so it's not part of the pytest run:

    python tests/fake_phone.py 8094
    python tests/e2e_lenses.py ipad|side|phone|desktop [http://127.0.0.1:8094] [screenshot folder]
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

MODE = sys.argv[1] if len(sys.argv) > 1 else "ipad"
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8094"
SHOTS = Path(sys.argv[3]) if len(sys.argv) > 3 else None
SIZE = {"desktop": (1600, 900), "phone": (390, 844), "ipad": (744, 1133), "side": (1133, 744)}[MODE]
failures = []

# What else can be pressed under a button of the row
UNDER = """(sel) => { const row = document.querySelector(sel), mine = [...row.querySelectorAll('button')];
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  return [...document.querySelectorAll('button, .badge, a')].filter((b) => !row.contains(b) && b.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }))
    .filter((b) => mine.some((m) => hit(m.getBoundingClientRect(), b.getBoundingClientRect()))).map((b) => b.className + ' ' + b.textContent.trim()); }"""


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + f"{MODE}: {label}" + (f"  ({str(detail)[:400]})" if not ok else ""))
    if not ok:
        failures.append(label)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"), channel=None if os.environ.get("CHROMIUM") else "msedge")
        page = browser.new_context(viewport={"width": SIZE[0], "height": SIZE[1]}, has_touch=MODE != "desktop").new_page()
        page.add_init_script("localStorage['multicam.clean'] ??= '0'")
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def shot(name):
            if SHOTS:
                page.screenshot(path=SHOTS / f"{MODE}-{name}.png")

        page.goto(BASE)
        page.wait_for_function("typeof state !== 'undefined' && state.cameras.some((c) => c.state.connected && c.state.extra.length)")
        page.evaluate("document.querySelector('.show-me')?.remove()")
        side = "extraOf(state.cameras[0], 'lens').value"
        row, flip = ".tile .lens-row", ".tile .lens-row .flip"
        if page.evaluate(side) == "Back":
            page.click(flip)
            page.wait_for_function(f"{side} === 'Front'")
        check("the front has a flip and no lenses", page.locator(flip).is_visible() and page.locator(row + " .lenses").count() == 0)
        shot("front")
        page.click(flip)
        page.wait_for_function(f"{side} === 'Back'")
        page.wait_for_selector(row + " .lenses .on")
        check("the back has its three lenses", page.locator(row + " .lenses .btn").all_inner_texts() == ["0.5×", "1×", "3×"])
        check("nothing else is under them", not page.evaluate(UNDER, row), page.evaluate(UNDER, row))
        small = page.evaluate("(s) => [...document.querySelectorAll(s)].map((b) => b.getBoundingClientRect()).filter((r) => r.width < 40 || r.height < 40).length", row + " .btn")
        check("big enough for a finger", small == 0)
        page.click(row + " [data-key='lens-3×']")
        page.wait_for_function("extraOf(state.cameras[0], 'lens_zoom').value === '3×'")
        check("pressing a lens changes it, and doesn't open the camera", page.locator("#focusLens").is_hidden())
        shot("back")

        page.evaluate("api('POST', `/api/cameras/${state.cameras[0].id}/record`, { on: true })")
        page.wait_for_selector(flip + "[aria-disabled]")
        page.click(flip, force=True)       # it can be pressed, to be told why not
        page.wait_for_function("document.body.innerText.includes('Stop recording to change camera')")
        page.click(row + " [data-key='lens-1×']")
        page.wait_for_function("extraOf(state.cameras[0], 'lens_zoom').value === '1×'")
        check("while it records it won't flip and says why, and the lens still changes", page.evaluate(side) == "Back")
        shot("recording")
        page.evaluate("api('POST', `/api/cameras/${state.cameras[0].id}/record`, { on: false })")
        page.wait_for_selector(flip + ":not([aria-disabled])")

        page.evaluate("openFocus(state.cameras[0].id)")
        page.wait_for_selector("#focusLens .lenses")
        check("full screen, nothing else is under them", not page.evaluate(UNDER, "#focusLens"), page.evaluate(UNDER, "#focusLens"))
        shot("full")
        page.evaluate("closeFocus()")

        page.evaluate("openManager()")
        page.click("#camAddBtn")
        page.click("#camSheet [data-cam-tab=new]")
        page.select_option("#driverSelect", "device")
        lens = page.locator("select[name=lens_zoom]")
        page.select_option("select[name=lens]", "Front")
        check("adding the front asks for no lens", not lens.is_visible())
        page.select_option("select[name=lens]", "Back")
        check("adding the back asks which lens", lens.is_visible() and lens.input_value() == "1×")
        shot("add")
        check("no errors on the page", not errors, errors)
        browser.close()
    print(f"{len(failures)} failed" if failures else "all passed")
    sys.exit(bool(failures))


main()
