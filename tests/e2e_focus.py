"""Touch to focus in the page. Needs a browser, so it's not part of the pytest run. Start a demo first:

    python -m multicam --demo 4 --port 8093
    python tests/e2e_focus.py [http://127.0.0.1:8093] [screenshot folder]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
failures = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(label)


def touch(page, cam):
    return page.evaluate("(id) => state.cameras.find((c) => c.id === id).state.touch", cam)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for name, size, finger in (("desktop", (1600, 900), False), ("phone", (390, 844), True)):
            page = browser.new_context(viewport={"width": size[0], "height": size[1]}, has_touch=finger).new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE)
            page.wait_for_function("() => state.cameras.length === 4 && state.cameras.every((c) => c.state.connected && c.state.touch)")
            cam = page.evaluate("state.cameras[0].id")
            page.evaluate("(id) => api('POST', `/api/cameras/${id}/setting`, {key: 'focus_mode', value: 'AF-C'})", cam)
            page.evaluate("(id) => api('POST', `/api/cameras/${id}/setting`, {key: 'focus_reset', value: '1'})", cam)
            page.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).state.touch.reset", arg=cam)
            pic = page.locator(f'.tile[data-id="{cam}"] .pic canvas')
            box = pic.bounding_box()
            at = (box["x"] + box["width"] * .3, box["y"] + box["height"] * .4)

            before = page.locator(".tile[data-id] .pic").first.bounding_box()
            (page.touchscreen.tap if finger else page.mouse.click)(*at)
            page.wait_for_function("(id) => state.cameras.find((c) => c.id === id).state.touch.point", arg=cam)
            x, y = touch(page, cam)["point"]
            check(f"{name}: a tap in the grid focuses there", abs(x - .3) < .02 and abs(y - .4) < .02, (x, y))
            check(f"{name}: and doesn't open the camera", page.evaluate("state.focusId") is None)
            tile = page.locator(f'.tile[data-id="{cam}"]')
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"grid-{name}.png"))
            tile.locator(".focus-reset").click()
            page.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).state.touch.point", arg=cam)
            check(f"{name}: the button on the picture lets go", True)

            chip = tile.locator(".chip.focus_mode")
            if chip.is_visible():
                chip.click()
                heads = page.locator("#quick .qp-name").all_inner_texts()
                check(f"{name}: the focus button has mode and area together", heads == ["Focus mode", "Focus area"], heads)
                page.locator('#quick button[data-key="focus_area"][data-value="Zone"]').click()
                page.wait_for_function("(id) => quickItem(state.cameras.find((c) => c.id === id), 'focus_area').value === 'Zone' && state.quick?.asked === null", arg=cam)
                check(f"{name}: and stays open for the next change", page.locator("#quick").is_visible())
                if SHOTS:
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(SHOTS / f"panel-{name}.png"))
                page.locator('#quick button[data-key="focus_area"][data-value="Wide"]').click()
                page.wait_for_function("state.quick?.asked === null")
                page.keyboard.press("Escape")

            tile.locator(".chip.more").click()
            page.wait_for_timeout(400)
            check(f"{name}: ⋯ opens the camera", page.evaluate("state.focusId") == cam)
            after = page.locator(".tile[data-id] .pic").first.bounding_box()
            check(f"{name}: over the pictures, which don't move", before == after, (before, after))
            sheet = page.locator(".focus-box").bounding_box()
            check(f"{name}: as a large pop-up", sheet["width"] > .75 * size[0] and sheet["height"] > .85 * size[1], sheet)
            check(f"{name}: without a picture of its own", not page.locator("#focusImg").is_visible())
            seq = "(id) => players.get(id)?.fps()"
            page.wait_for_timeout(1200)
            check(f"{name}: every picture under it keeps playing", all(page.evaluate(seq, c) > 0 for c in page.evaluate("[...document.querySelectorAll('.tile[data-id]')].map(t => t.dataset.id)")))
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"popup-{name}.png"))
            check(f"{name}: with nothing wider than the screen", page.evaluate(
                "[...document.querySelectorAll('#focus button, #focus .setting')].filter(e => e.offsetParent && !e.closest('.tabs')).every(e => { const r = e.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth + 1; })"))
            page.locator('.tabs button', has_text="Monitor").click()
            page.wait_for_timeout(500)
            b = page.locator("#focusImg").bounding_box()
            to = (b["x"] + b["width"] * .7, b["y"] + b["height"] * .5)
            (page.touchscreen.tap if finger else page.mouse.click)(*to)
            page.wait_for_function("(id) => state.cameras.find((c) => c.id === id).state.touch.point?.[0] > .6", arg=cam)
            x, y = touch(page, cam)["point"]
            check(f"{name}: a tap on the big picture focuses there", abs(x - .7) < .02 and abs(y - .5) < .02, (x, y))
            page.wait_for_function("(id) => Math.abs(focusBoxes.get(id)?.[0]?.x - .65) < .02", arg=cam)
            check(f"{name}: the focus box follows", True)
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"focus-{name}.png"))
            reset = page.locator("#focusReset")
            check(f"{name}: the way back is offered", reset.is_visible() and reset.inner_text() == "Cancel touch focus")
            reset.click()
            page.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).state.touch.point", arg=cam)
            page.wait_for_timeout(100)
            check(f"{name}: and goes once used", not reset.is_visible())

            page.evaluate("(id) => applySetting(id, 'focus_mode', 'Manual')", cam)
            page.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).state.touch.available", arg=cam)
            (page.touchscreen.tap if finger else page.mouse.click)(*to)
            page.wait_for_function("document.querySelector('.toast:not(.hidden)')")
            check(f"{name}: manual focus says why not", "manual focus" in page.text_content(".toast"), page.text_content(".toast"))
            page.evaluate("(id) => applySetting(id, 'focus_mode', 'AF-C')", cam)
            page.wait_for_timeout(300)
            page.locator('.tabs button', has_text="Focus").click()
            page.wait_for_timeout(300)
            check(f"{name}: the Focus tab has the area and touch",
                  all(t in page.inner_text(".tab.on") for t in ("Focus area", "Tap to focus")), page.inner_text(".tab.on"))
            if SHOTS:
                page.screenshot(path=str(SHOTS / f"focus-tab-{name}.png"))
            check(f"{name}: no page errors", not errors, errors)
            page.locator("#backBtn").click()
            check(f"{name}: Done closes it", page.evaluate("state.focusId") is None)
            page.wait_for_timeout(300)
            page.evaluate("(id) => { const c = state.cameras.find((c) => c.id === id); c.state.touch = null; toldNoTouch.clear(); }", cam)
            page.evaluate("document.querySelector('.toast').classList.add('hidden')")
            tile.locator(".pic canvas").click(position={"x": 60, "y": 60})
            check(f"{name}: a camera that can't says so, and doesn't open", page.evaluate("state.focusId") is None
                  and "isn't available" in page.text_content(".toast"), page.text_content(".toast"))
            page.context.close()
        browser.close()
    print(f"{len(failures)} failed" if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
