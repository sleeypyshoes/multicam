"""The theme choice. Needs a browser, so it's not part of the pytest run. Start a demo first:
    python -m multicam --demo 2 --port 8093
    python tests/e2e_theme.py [http://127.0.0.1:8093]
"""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8093"
PARENT = f"""<!DOCTYPE html><body style="margin:0"><iframe id="f" src="{BASE}/" style="border:0;width:100vw;height:100vh"></iframe>
<script>window.ready = null; addEventListener("message", (e) => {{ if (e.data?.type === "multicam-pad" && e.data.ready) ready = e.data; }});
window.say = (m) => document.getElementById("f").contentWindow.postMessage(m, "*");</script>"""
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


NOW = "document.documentElement.dataset.ggTheme"
COLOUR = "(s) => getComputedStyle(document.querySelector(s)).color"
BOTH = "(s) => { const c = getComputedStyle(document.querySelector(s)); return [c.backgroundColor, c.color]; }"
WHITE = "rgb(255, 255, 255)"


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.wait_for_function("state.cameras.length > 0")
        check("Midnight is the default", page.evaluate(NOW) == "midnight", page.evaluate(NOW))
        page.click("#camerasBtn")
        picks = page.locator("#themeBox button")
        check("there are five to choose from", picks.count() == 5, picks.count())
        page.click('[data-key="theme-light"]')
        check("a tap changes it at once", page.evaluate(NOW) == "light")
        check("and marks the choice", page.locator("#themeBox .on").all_inner_texts() == ["Light"])
        page.wait_for_timeout(300)   # the buttons fade between colours
        purple = page.evaluate(BOTH, "#themeBox .on")
        check("light: the chosen theme is white on purple", purple == ["rgb(91, 53, 201)", WHITE], purple)
        page.hover(".cam-row .toggle.on")
        page.wait_for_timeout(300)
        check("light: a camera's On stays so under the pointer", page.evaluate(BOTH, ".cam-row .toggle.on") == purple,
              page.evaluate(BOTH, ".cam-row .toggle.on"))
        page.click("#managerClose")
        page.click("#liveBtn")
        page.wait_for_timeout(300)
        check("light: Live stays white on red under the pointer", page.evaluate(BOTH, "#liveBtn") == ["rgb(198, 40, 40)", WHITE],
              page.evaluate(BOTH, "#liveBtn"))
        page.click("#liveBtn")
        page.click("#recAllBtn")
        page.wait_for_selector("#recAllBtn.recording")
        page.wait_for_timeout(300)
        check("light: Stop all is white on red", page.evaluate(BOTH, "#recAllBtn") == ["rgb(198, 40, 40)", WHITE],
              page.evaluate(BOTH, "#recAllBtn"))
        page.click("#recAllBtn")
        page.wait_for_selector("#recAllBtn:not(.recording)")
        check("light: words on the black under a picture stay light", page.evaluate(COLOUR, ".tile .bottom") == "rgb(243, 241, 255)",
              page.evaluate(COLOUR, ".tile .bottom"))
        check("light: words in the top bar are dark", page.evaluate(COLOUR, ".topbar") == "rgb(22, 22, 22)", page.evaluate(COLOUR, ".topbar"))
        page.reload()
        check("it is remembered", page.evaluate(NOW) == "light")
        page.goto(BASE + "/login")
        check("the PIN page uses it too", page.evaluate(NOW) == "light")
        page.evaluate("localStorage.setItem('multicam.theme', 'nonsense')")
        page.goto(BASE)
        check("an unknown one falls back to the default", page.evaluate(NOW) == "midnight")

        page.evaluate("localStorage.setItem('multicam.theme', 'blue')")
        page.route("**/__prompter/", lambda r: r.fulfill(content_type="text/html", body=PARENT))
        page.goto(BASE + "/__prompter/")
        page.wait_for_function("window.ready")
        frame = page.frames[1]
        check("ready says the theme can be sent", page.evaluate("ready.theme") is True)
        page.evaluate("say({type: 'multicam-host', theme: 'purple'})")
        frame.wait_for_function(f"{NOW} === 'purple'")
        frame.click("#camerasBtn")
        check("in the prompter there is nothing to choose", frame.locator("#themeBox button").count() == 0)
        check("and it isn't saved over this screen's own choice", frame.evaluate("localStorage.getItem('multicam.theme')") == "blue")
        page.evaluate("say({type: 'multicam-host', theme: ''})")
        frame.wait_for_function(f"{NOW} === 'blue'")
        check("giving it back brings the choice back", frame.locator("#themeBox button").count() == 5)
        check("no errors on the page", not errors, errors)
        browser.close()
    print(f"{len(failed)} FAILED: {failed}" if failed else "all passed")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
