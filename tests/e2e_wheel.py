"""The focus wheel in the page. Needs a browser, so it's not part of the pytest run. Start a demo first:

    python -m multicam --demo 4 --port 8093
    python tests/e2e_wheel.py [http://127.0.0.1:8093] [screenshot folder]

Demo cameras 1 and 3 focus by position like the A7 IV (1 in metres, 3 in percent), 2 and 4 in steps like the A7 III.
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


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for name, size, finger, query in (("pc", (1600, 900), False, ""), ("phone", (390, 844), True, ""),
                                          ("prompter", (1024, 600), True, ""), ("glass", (1920, 1080), False, "?view=glass")):
            page = browser.new_context(viewport={"width": size[0], "height": size[1]}, has_touch=finger).new_page()
            page.set_default_timeout(8000)
            page.add_init_script("localStorage['multicam.clean'] ??= '0'")   # phones start with the clean view, see e2e_clean.py
            errors, sent = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: sent.append(r.post_data_json) if r.url.endswith("/setting") else None)
            page.goto(BASE + query)
            page.wait_for_function("() => state.cameras.length === 4 && state.cameras.every((c) => c.state.connected)")
            ids = page.evaluate("state.cameras.map((c) => c.id)")
            val = lambda i, k: page.evaluate("([id, k]) => extraOf(state.cameras.find((c) => c.id === id), k)?.value", [ids[i], k])
            put = lambda i, k, v: page.evaluate("([id, key, value]) => api('POST', `/api/cameras/${id}/setting`, {key, value})", [ids[i], k, v])
            shot = lambda what: SHOTS and page.screenshot(path=str(SHOTS / f"v0141-focus-{name}-{what}.png"))
            wait_mode = lambda i, m: page.wait_for_function(
                "([id, m]) => extraOf(state.cameras.find((c) => c.id === id), 'focus_mode').value === m", arg=[ids[i], m])
            for i in range(4):
                put(i, "focus_mode", "AF-C")
                wait_mode(i, "AF-C")

            tiles = "[...document.querySelectorAll('.tile, .tile .pic, .tile .bottom')].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })"
            still = page.evaluate(tiles)

            def over(i):
                """The bar lies exactly over the camera's strip, so no picture is covered and nothing has moved."""
                bar = page.locator("#focusBar").bounding_box()
                strip = page.locator(f'.tile[data-id="{ids[i]}"] .bottom' + (" .readouts" if name == "phone" else "")).bounding_box()   # a phone: over the values
                check(f"{name}: camera {i + 1}: the bar takes the strip's place", all(abs(bar[k] - strip[k]) < 1 for k in bar), (bar, strip))
                check(f"{name}: camera {i + 1}: nothing moved", page.evaluate(tiles) == still)
                check(f"{name}: camera {i + 1}: everything fits in the bar", page.evaluate("""() => {
                    const b = document.querySelector('#focusBar').getBoundingClientRect();
                    const rs = [...document.querySelectorAll('#focusBar button, #fbValue, #fbWheel')].map((e) => e.getBoundingClientRect()).filter((r) => r.width);
                    return document.querySelector('#fbWheel').offsetWidth > 120 && rs.every((r) => r.left >= b.left && r.right <= b.right + .5 && r.top >= b.top && r.bottom <= b.bottom + .5)
                      && rs.every((r, i) => rs.every((q, j) => i === j || r.right <= q.left + .5 || q.right <= r.left + .5 || r.bottom <= q.top + .5 || q.bottom <= r.top + .5)); }"""))

            def open_wheel(i):
                chip = page.locator(f'.tile[data-id="{ids[i]}"] .chip.focus_mode')
                if chip.is_visible():
                    chip.click()
                    page.wait_for_timeout(350)
                    over(i)
                    return page.locator("#focusBar")
                page.locator(f'.tile[data-id="{ids[i]}"] .chip.more').click()
                page.wait_for_timeout(400)
                page.locator('#focus button[data-tab="x-Focus"]').click()
                page.wait_for_timeout(200)
                return page.locator("#focus .focus-wheel")

            def close():
                page.keyboard.press("Escape")
                page.wait_for_timeout(350)

            # --- by position
            wheel = open_wheel(0)
            check(f"{name}: the wheel is one tap from the picture" if name != "phone" else f"{name}: the wheel can be reached", wheel.is_visible())
            track = wheel.locator(".fw-track")
            shot("af")
            before = track.bounding_box()
            at, n = val(0, "focus_position"), len(sent)
            cx, cy = before["x"] + before["width"] / 2, before["y"] + before["height"] / 2
            page.mouse.click(cx, cy)
            page.wait_for_timeout(200)
            bar = True
            text = lambda: wheel.locator("#fbValue" if bar else "b").inner_text()
            back_to_af = wheel.locator("#fbAuto" if bar else ".fw-back")
            check(f"{name}: a tap on it changes nothing", val(0, "focus_mode") == "AF-C" and len(sent) == n, sent[n:])
            page.mouse.move(cx, cy)
            page.mouse.down()
            spots = []
            for k in range(1, 13):
                page.mouse.move(cx - k * 9, cy)
                page.wait_for_timeout(30)
                spots.append(track.bounding_box())
            shot("moving")
            wait_mode(0, "Manual")
            spots.append(track.bounding_box())
            page.mouse.up()
            check(f"{name}: dragging it switches to manual focus", True)
            check(f"{name}: and it stays put under the finger", all(b == before for b in spots), spots[-1])
            page.wait_for_function("([id, was]) => Number(extraOf(state.cameras.find((c) => c.id === id), 'focus_position').value) < Number(was) - 2000", arg=[ids[0], at])
            page.wait_for_timeout(400)      # the last bit of the drag is on its way
            moved = int(at) - int(val(0, "focus_position"))      # this lens counts from far to near
            check(f"{name}: by as much as it was dragged", abs(moved - 108 / 2400 * 65535) < 60, moved)
            check(f"{name}: in metres, as this lens has them", " m" in text(), text())
            marks = page.evaluate("""(root) => [...document.querySelector(root).querySelectorAll('.fw-tape span')]
                .map((s) => [parseFloat(s.style.left), s.textContent]).sort((a, b) => a[0] - b[0]).map((m) => m[1])""", "#focusBar" if bar else "#focus .focus-wheel")
            far = [float(m.split()[0]) if m != "∞" else 1e9 for m in marks]
            check(f"{name}: distances on the ruler, near on the left", len(marks) > 8 and far == sorted(far) and marks[-1] == "∞", marks)
            if bar:
                check(f"{name}: saying autofocus is off", wheel.locator("#fbManual").get_attribute("aria-pressed") == "true" and back_to_af.inner_text() == "AF-C")
                if name != "phone":   # no room for 2x in a phone's one row
                    page.locator("#fbZoom").click()
                    check(f"{name}: a closer look at this picture only", page.evaluate(
                        "[...document.querySelectorAll('.tile canvas')].map((c) => getComputedStyle(c).transform)") == ["matrix(2, 0, 0, 2, 0, 0)", "none", "none", "none"])
                    check(f"{name}: with nothing moved", page.evaluate(tiles) == still)
                    shot("closer")
                    page.locator("#fbZoom").click()
            else:
                check(f"{name}: saying autofocus is off", "Autofocus is off" in wheel.inner_text() and back_to_af.inner_text() == "Back to AF-C")
            page.wait_for_timeout(1700)
            shot("mf")
            n = int(val(0, "focus_position"))
            track.focus()
            page.keyboard.press("ArrowLeft")
            page.wait_for_function("([id, was]) => Number(extraOf(state.cameras.find((c) => c.id === id), 'focus_position').value) === was + 262", arg=[ids[0], n])
            check(f"{name}: the arrow keys move it a little", True)
            back = track.bounding_box()
            back_to_af.click()
            wait_mode(0, "AF-C")
            page.wait_for_timeout(200)
            check(f"{name}: one tap goes back to AF-C", back_to_af.get_attribute("aria-pressed") == "true" if bar else not back_to_af.is_visible())
            check(f"{name}: and nothing moves", track.bounding_box() == back, (back, track.bounding_box()))
            close()
            if name == "phone":
                close()

            # --- the strip under the picture
            tile = page.locator(f'.tile[data-id="{ids[0]}"]')
            check(f"{name}: the focus button is under the picture", tile.locator(".chip.focus_mode").is_visible() or name == "phone")
            if tile.locator(".chip.focus_mode").is_visible():
                places = "(id) => [...document.querySelectorAll(`.tile[data-id=\"${id}\"] .quick-actions button`)].filter((b) => !b.matches('.focus_mode')).map((b) => [b.offsetLeft, b.offsetWidth])"
                was = page.evaluate(places, ids[0])
                put(0, "focus_mode", "Manual")
                wait_mode(0, "Manual")
                page.wait_for_timeout(200)
                mf = tile.locator(".chip.focus_mode")
                check(f"{name}: MF is amber under the picture", mf.inner_text().startswith("MF") and mf.evaluate("(e) => getComputedStyle(e).backgroundColor") == "rgb(255, 159, 67)")
                check(f"{name}: and its buttons keep their places", page.evaluate(places, ids[0]) == was, (was, page.evaluate(places, ids[0])))
                shot("strip")
                if not tile.locator(".chip.af.back").is_visible():
                    put(0, "focus_mode", "AF-C")
                else:
                    tile.locator(".chip.af.back").click()
                wait_mode(0, "AF-C")
                check(f"{name}: the button beside it goes back to AF-C", True)

            # --- percent, without a lens table
            wheel = open_wheel(2)
            check(f"{name}: percent when the lens gives no distances", "%" in text())
            close()
            if name == "phone":
                close()

            # --- in steps
            wheel = open_wheel(1)
            track = wheel.locator(".fw-track")
            b = track.bounding_box()
            cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
            n = len(sent)
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + b["width"] * .12, cy)
            page.wait_for_timeout(600)
            page.mouse.move(cx + b["width"] * .45, cy)
            page.wait_for_timeout(600)
            shot("steps")
            page.mouse.up()
            page.wait_for_timeout(350)
            asked = [s["value"] for s in sent[n:]]
            check(f"{name}: steps: manual focus first", asked[0] == "Manual", asked[:3])
            check(f"{name}: steps: small ones, then big ones", "Far 1" in asked and asked[-1] == "Far 7", asked)
            n = len(sent)
            page.wait_for_timeout(500)
            check(f"{name}: steps: letting go stops it", len(sent) == n, sent[n:])
            knob = wheel.locator(".fw-knob").bounding_box()
            check(f"{name}: steps: and the knob springs back", abs(knob["x"] + knob["width"] / 2 - cx) < 2, knob)
            put(1, "focus_mode", "AF-C")
            wait_mode(1, "AF-C")

            # --- on hold
            n = len(sent)
            page.evaluate("(id) => api('POST', `/api/cameras/${id}/hold`, {on: true})", ids[1])
            page.wait_for_function("(id) => state.cameras.find((c) => c.id === id).held", arg=ids[1])
            page.wait_for_timeout(300)
            if wheel.is_visible():     # the shortcut panel closes; the camera's settings stay, locked
                page.mouse.move(cx, cy)
                page.mouse.down()
                page.mouse.move(cx + 80, cy)
                page.wait_for_timeout(300)
                page.mouse.up()
                check(f"{name}: hold: the wheel is locked", track.get_attribute("aria-disabled") == "true")
            check(f"{name}: hold: nothing is sent to the camera", len(sent) == n, sent[n:])
            page.evaluate("(id) => api('POST', `/api/cameras/${id}/hold`, {on: false})", ids[1])
            page.wait_for_function("(id) => !state.cameras.find((c) => c.id === id).held", arg=ids[1])
            close()
            close()

            # --- a controller, on the strip
            pad = lambda a: (page.evaluate("(a) => window.postMessage({type: 'multicam-pad', action: a}, '*')", a), page.wait_for_timeout(120))
            if bar:
                on = lambda sel: page.evaluate("(s) => !!document.querySelector('.pad-on')?.matches(s)", sel)
                page.evaluate("document.activeElement?.blur()")
                wheel = open_wheel(0)
                was = int(val(0, "focus_position"))
                pad("right")      # the first press shows the highlight
                pad("right")
                check(f"{name}: pad: the highlight is on the bar's wheel", on("#focusBar .fw-track"))
                page.wait_for_function("([id, was]) => Number(extraOf(state.cameras.find((c) => c.id === id), 'focus_position').value) < was", arg=[ids[0], was])
                pad("b")
                page.wait_for_timeout(200)
                check(f"{name}: pad: B closes the bar", not page.locator("#focusBar").is_visible())
                put(0, "focus_mode", "AF-C")
                wait_mode(0, "AF-C")
                if name != "phone":   # a phone's bar has no ⋯: the one over the picture is there
                    open_wheel(0)
                    page.locator("#fbMore").click()
                    page.wait_for_timeout(400)
                    check(f"{name}: ⋯ in the bar opens all focus settings", page.locator("#focus .focus-wheel").is_visible() and not page.locator("#focusBar").is_visible())
                    close()

            # --- a controller, in the camera's settings
            page.locator(f'.tile[data-id="{ids[0]}"] .chip.more').click()
            page.wait_for_timeout(400)
            page.locator('#focus button[data-tab="x-Focus"]').click()
            page.wait_for_timeout(200)
            pad = lambda a: (page.evaluate("(a) => window.postMessage({type: 'multicam-pad', action: a}, '*')", a), page.wait_for_timeout(60))
            for _ in range(14):
                pad("down")
                if page.evaluate("document.querySelector('.pad-on')?.matches('#focus .fw-track')"):
                    break
            check(f"{name}: pad: the highlight reaches the wheel", page.evaluate("document.querySelector('.pad-on')?.matches('#focus .fw-track')"))
            was = int(val(0, "focus_position"))
            for _ in range(3):
                pad("right")
            page.wait_for_function("([id, was]) => Number(extraOf(state.cameras.find((c) => c.id === id), 'focus_position').value) === was - 786", arg=[ids[0], was])
            check(f"{name}: pad: right moves the focus", val(0, "focus_mode") == "Manual")
            shot("menu")
            pad("down")
            check(f"{name}: pad: down goes on past it", not page.evaluate("document.querySelector('.pad-on')?.matches('.fw-track')"))
            check(f"{name}: nothing is wider than the screen", page.evaluate(
                "[...document.querySelectorAll('.focus-wheel')].filter((e) => e.offsetParent).every((e) => { const r = e.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth; })"))
            put(0, "focus_mode", "AF-C")
            close()
            check(f"{name}: no errors on the page", not errors, errors)
            page.close()
        browser.close()
    print("ALL PASSED" if not failures else f"{len(failures)} FAILED: {failures}")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
