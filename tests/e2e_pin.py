"""Signing in from a phone, and the PIN seen and changed there: no screen on the computer needed (v0.15.3).

    python tests/e2e_pin.py PORT SHOTS_FOLDER SERVER_FOLDER        (with tests/pin_server.py running on PORT)
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], sys.argv[2]
KEY = (Path(sys.argv[3]) / "host.key").read_text().strip()
PHONE, HERE = f"http://127.0.0.2:{PORT}", f"http://127.0.0.1:{PORT}"
failures = []


def check(what, ok, got=""):
    print("ok  " if ok else "FAIL", what, "" if ok else got)
    if not ok:
        failures.append(what)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")

        def device(size, touch=True):
            ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, has_touch=touch)
            pg = ctx.new_page()
            pg.errors = []
            pg.on("pageerror", lambda e: pg.errors.append(str(e)))
            return pg

        def sign_in(pg, pin):
            pg.goto(PHONE + "/")
            pg.fill("#pin", pin)
            pg.click("#go")

        def open_cameras(pg):
            pg.wait_for_function("() => typeof state !== 'undefined' && state.cameras.length > 0")
            pg.evaluate("openManager()")
            pg.wait_for_selector("#lanBox .pin")

        phone = device((390, 844))
        sign_in(phone, "9999")
        phone.wait_for_function("() => document.querySelector('#err').textContent")
        check("a wrong PIN stays out", "isn't right" in phone.text_content("#err") and "/login" in phone.url)
        sign_in(phone, "1357")
        open_cameras(phone)
        check("a signed-in phone sees the PIN", phone.text_content("#lanBox .pin") == "1357", phone.text_content("#lanBox"))
        check("it has no switch to shut itself out", phone.locator("#lanBox .toggle").count() == 0)
        other = device((1024, 600))
        sign_in(other, "1357")
        open_cameras(other)

        phone.click("#lanBox >> text=Choose a PIN")
        fits = phone.evaluate("""() => { const b = document.querySelector('#lanBox').getBoundingClientRect();
          return [...document.querySelectorAll('.pin-form *')].every((e) => { const r = e.getBoundingClientRect(); return r.left >= b.left - 1 && r.right <= b.right + 1 }) }""")
        check("the form fits a phone", fits)
        phone.fill("[name=pin]", "2468")
        phone.fill("[name=again]", "2469")
        phone.click("text=Change PIN")
        phone.wait_for_timeout(300)
        check("two different ones change nothing", phone.evaluate("state.lan.pin") == "1357" and phone.locator(".pin-form").count() == 1)
        phone.locator("#lanBox").scroll_into_view_if_needed()
        phone.screenshot(path=f"{OUT}/v0154-pin-phone.png")
        phone.fill("[name=again]", "2468")
        phone.click("text=Change PIN")
        phone.wait_for_function("() => document.querySelector('#lanBox .pin').textContent === '2468'")
        check("typed twice, it is the new PIN, shown there", phone.locator(".pin-form").count() == 0)
        phone.reload()
        phone.wait_for_timeout(800)
        check("the phone that changed it stays signed in", "/login" not in phone.url, phone.url)
        other.reload()
        other.wait_for_timeout(500)
        check("the other one needs the new PIN", "/login" in other.url, other.url)
        sign_in(other, "2468")
        open_cameras(other)
        other.locator("#lanBox").scroll_into_view_if_needed()
        other.screenshot(path=f"{OUT}/v0154-pin-prompter-1024.png")
        check("and is in with it", other.text_content("#lanBox .pin") == "2468")

        own = device((1280, 800), False)
        own.goto(HERE + "/")
        open_cameras(own)
        check("this computer needs no PIN and has the switch", own.locator("#lanBox .toggle").count() == 1)
        own.locator("#lanBox").scroll_into_view_if_needed()
        own.screenshot(path=f"{OUT}/v0154-pin-pc.png")
        # Inside the prompter's page: let in with a code, no PIN
        framed = device((390, 844))
        framed.goto(f"http://127.0.0.2:{int(PORT) + 1}/")
        framed.wait_for_function("() => said.includes('multicam-needs-grant')")
        inner = framed.frame_locator("#f")
        check("in the frame, the sign-in page asks the prompter", inner.locator("#pin").count() == 1)
        framed.evaluate("f.contentWindow.postMessage({ type: 'multicam-grant', code: 'nonsense' }, '*')")
        framed.wait_for_function("() => said.includes('multicam-grant-refused')")
        check("a wrong code is refused and the PIN can still be typed", inner.locator("#pin").is_visible())
        grant = own.request.post(HERE + "/api/auth/grant", headers={"X-Multicam-Host-Key": KEY},
                                 data={"device_id": "p1", "device_name": "Pretend phone", "via": "wifi"}).json()
        framed.evaluate("(code) => f.contentWindow.postMessage({ type: 'multicam-grant', code }, '*')", grant["code"])
        framed.wait_for_function("() => said.includes('multicam-pad') || said.length > 2", timeout=10000)
        inside = framed.frames[1]
        inside.wait_for_function("() => typeof state !== 'undefined' && state.cameras.length > 0")
        check("with a code it is in, and still the remote's view", inside.evaluate("VIEW") == "remote" and "grant" not in inside.url, inside.url)
        inside.evaluate("openManager()")
        row = inside.locator(".lan-device", has_text="Pretend phone")
        row.wait_for()
        check("it is in the list", "allowed in the PiPrompter" in row.text_content())
        row.scroll_into_view_if_needed()
        framed.screenshot(path=f"{OUT}/v0154-granted-phone.png")
        row.locator("button").click()
        inside.click("#askYes")
        inside.wait_for_url("**/login?view=remote", timeout=10000)
        check("removed, it is out at once", True)
        for name, pg in (("framed", framed), ("phone", phone), ("prompter", other), ("pc", own)):
            check(f"{name}: no page errors", not pg.errors, pg.errors)
        browser.close()
    print(f"\n{len(failures)} FAILED" if failures else "\nall passed")
    sys.exit(bool(failures))


main()
