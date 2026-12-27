"""Scenes in a browser, with GORILLAGEAR Studio's pretend slider and gimbal and pretend lights. Starts and stops both by itself. Not part of
the pytest run:

    python tests/e2e_scenes.py <Studio, built> [screenshot folder]
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

STUDIO, SHOTS = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
HUB, BASE = "http://127.0.0.1:8373", "http://127.0.0.1:8374"
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


def ask(path, body=None, base=BASE, method=None):
    r = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(r, timeout=20) as answer:
        return json.load(answer)


def until(what, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(.1)
    raise SystemExit("waited too long")


with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
    env = {**os.environ, "GORILLAGEAR_STUDIO_DIR": folder}
    os.mkdir(os.path.join(folder, "apps"))      # a demo doesn't tell Studio about itself
    with open(os.path.join(folder, "apps", "multicam.json"), "w") as f:
        json.dump({"id": "multicam", "name": "Multicam", "kind": "app", "window": {"desktop": True, "none": True}, "serves": {"port": 8374, "page": "/"}, "launch": []}, f)
    running = [subprocess.Popen([STUDIO, "--service", "--installed", "--port", "8373", "--dir", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable, "-m", "multicam", "--demo", "4", "--port", "8374"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    try:
        for base, path in ((HUB, "/api/state"), (BASE, "/api/ping")):
            for _ in range(100):
                try:
                    ask(path, base=base)
                    break
                except OSError:
                    time.sleep(.1)
        for example in ("pretend-slider", "pretend-gimbal"):
            ask("/api/build/add", {"try": ask("/api/build/example", {"id": f"gorillagear.{example}"}, HUB)["try"]}, HUB)
        until(lambda: len(ask("/api/kit")["plugins"]) == 2)
        cams = [c["id"] for c in until(lambda: [c for c in ask("/api/state")["cameras"] if c["state"]["connected"]] if all(
            c["state"]["connected"] for c in ask("/api/state")["cameras"]) else None)]
        gimbal = ask("/api/kit", {"plugin": "gorillagear.pretend-gimbal", "name": "Gimbal", "options": {"address": "pretend"}})["id"]
        slider = ask("/api/kit", {"plugin": "gorillagear.pretend-slider", "name": "Slider", "options": {"address": "pretend"}})["id"]
        for light in ask("/api/lights/find", {})["found"]:
            ask("/api/lights", {"key": light["key"], "name": "Key light" if "white" in light["key"] else "Back light", "kind": "white" if "white" in light["key"] else "colour"})
        devices = lambda: {d["id"]: d for d in ask("/api/kit")["devices"]}      # noqa: E731
        until(lambda: all(d["status"] == "ready" and d["at"] for d in devices().values()))
        ask(f"/api/kit/{gimbal}", {"camera": cams[1], "speed": 100}, method="PATCH")
        ask(f"/api/kit/{slider}", {"camera": cams[2], "speed": 100}, method="PATCH")
        ask("/api/kit", {"live": "move"}, method="PATCH")
        ask("/api/switcher", {"on": True})
        key, back = [x["id"] for x in sorted(ask("/api/lights")["lights"], key=lambda x: x["name"] != "Key light")]
        axes = {d["id"]: [a["key"] for a in d["axes"]] for d in devices().values()}
        print(axes)

        def place(pan, slide, live, brightness):
            ask(f"/api/kit/{gimbal}/go", {"to": {axes[gimbal][0]: pan}})
            ask(f"/api/kit/{slider}/go", {"to": {axes[slider][0]: slide}})
            ask(f"/api/lights/{key}/state", {"brightness": brightness})
            until(lambda: abs(devices()[gimbal]["at"][axes[gimbal][0]] - pan) < 1 and abs(devices()[slider]["at"][axes[slider][0]] - slide) < 1)
            if ask("/api/switcher")["switcher"]["camera_id"] != cams[live]:
                ask("/api/switch", {"camera_id": cams[live]})
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        errors = []

        def screen(w, h, scale=1):
            page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale).new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE)
            page.wait_for_function("typeof state !== 'undefined' && state.cameras.length > 0")
            page.evaluate("document.querySelector('#showMe').classList.add('hidden')")
            return page

        def shot(page, name):
            wide = page.evaluate("""[...document.querySelectorAll('.sheet-backdrop:not(.hidden) .sheet *, .scene-now *')].filter((e) => {
                const r = e.getBoundingClientRect(); return r.width && (r.right > innerWidth + 1 || r.left < -1) && !e.closest('.ready-pic, .scene-pic'); }).map((e) => e.className || e.tagName)""")
            check(f"nothing runs off the side ({name})", not wide, wide)
            if SHOTS:
                page.wait_for_timeout(500)
                page.screenshot(path=f"{SHOTS}/{name}.png")

        pc, phone, pi = screen(1280, 800), screen(390, 844), screen(800, 480)
        check("no strip before there is a scene", not pc.is_visible("#sceneBar"))
        pc.click("#scenesBtn")
        shot(pc, "scenes-none")

        def save(name, project=""):
            pc.click(".scene-tools >> text=Save scene")
            pc.fill("#sceneBody [name=name]", name)
            pc.fill("#sceneBody [name=project]", project)
            if name == "Interview":
                shot(pc, "scenes-save")
            pc.click("#sceneBody >> text=Save scene")
            pc.wait_for_selector("#sceneSheet", state="hidden")
        place(20, 20, 1, 80)
        save("At the desk", "Coffee machine review")
        place(-60, 80, 2, 20)
        save("Product close-up", "Coffee machine review")
        place(60, 50, 1, 50)
        save("Interview")
        ask("/api/kit", {"live": "ask"}, method="PATCH")
        by = {s["name"]: s for s in ask("/api/scenes")["scenes"]}
        check("three scenes, each with a picture from every camera", len(by) == 3 and all(len(s["pictures"]) == 4 for s in by.values()), by)
        order = {"project": "p1", "name": "Coffee machine review", "part": "", "parts": [
            {"id": f"part{i}", "name": n, "scene": by[s]["id"] if s else "", "scene_name": s} for i, (n, s) in enumerate((
                ("Intro", "At the desk"), ("The machine", "Product close-up"), ("Making a coffee", ""), ("Chat with a barista", "Interview"), ("Verdict", "At the desk")))]}
        ask("/api/scenes/order", order, method="PUT")
        pc.wait_for_selector(".scene-tiles >> text=1. Intro")
        shot(pc, "scenes-order")
        shot(phone, "scenes-phone")
        shot(pi, "scenes-pi")
        # The machine: another camera goes live, so nothing is asked
        ask("/api/scenes/stop", {})
        pc.click(".scene-tiles >> text=2. The machine")
        pc.wait_for_selector(".scene-now .kit-stop")
        shot(pc, "scenes-going")
        until(lambda: not ask("/api/scenes")["going"])
        pc.wait_for_function("document.querySelectorAll('.scene-now .scene-row.ok').length === 4")
        check("all four parts say they are set", True)
        check("its camera is live", ask("/api/switcher")["switcher"]["camera_id"] == cams[2])
        shot(pc, "scenes-there")
        phone.click(".scene-next")
        until(lambda: ask("/api/scenes")["order"]["part"] == "part2")
        check("a part with no scene changes nothing", not ask("/api/scenes")["going"] and ask("/api/switcher")["switcher"]["camera_id"] == cams[2])
        # Back to the desk with its own camera live already: it asks
        ask("/api/switch", {"camera_id": cams[1]})
        phone.click(".scene-next")
        phone.wait_for_selector("#ask:not(.hidden)")
        shot(phone, "scenes-ask")
        phone.click("#askMore button >> nth=0")
        until(lambda: ask("/api/scenes")["now"] == by["Interview"]["id"] and not ask("/api/scenes")["going"])
        check("shown another camera meanwhile, and back", ask("/api/switcher")["switcher"]["camera_id"] == cams[1])
        shot(phone, "scenes-phone-there")
        # Get ready
        pc.click(".scene-tools >> text=Get ready")
        pc.wait_for_selector("#ask:not(.hidden)")
        pc.click("#askYes")
        until(lambda: ask("/api/scenes")["now"] == by["At the desk"]["id"] and not ask("/api/scenes")["going"])
        pc.wait_for_timeout(500)
        check("Everything is connected", "Everything is connected" in pc.inner_text("#readySum"), pc.inner_text("#readySum"))
        shot(pc, "scenes-ready")
        place(26, 20, 1, 80)
        pc.wait_for_function("document.querySelector('#readyGood').textContent === 'Keep it like this'")
        shot(pc, "scenes-ready-off")
        pc.click("#readyGood")
        pc.click("#askMore button >> nth=0")
        pc.wait_for_function("document.querySelector('#readySeen').textContent.startsWith('1 of')")
        pans = [s["places"][gimbal][axes[gimbal][0]] for s in ask("/api/scenes")["scenes"]]
        check("every scene is shifted by the same amount", all(abs(a - b) < 2 for a, b in zip(pans, (26, -54, 66))), pans)
        pc.click("#readyStart")
        until(lambda: ask("/api/scenes")["order"]["part"] == "part0")
        pi.click(".scene-tools >> text=Change or delete")
        shot(pi, "scenes-list-pi")
        card = pi.locator(".scene-card", has_text="Outside look")
        ask("/api/scenes", {"name": "Outside look", "lights": True})
        card.wait_for()
        card.locator("text=Save its lights as a look").click()
        until(lambda: [x for x in ask("/api/lights")["looks"] if x["name"] == "Outside look"])
        card.locator("text=Delete").click()
        until(lambda: "Outside look" not in [s["name"] for s in ask("/api/scenes")["scenes"]])
        shot(pi, "scenes-deleted-pi")
        pi.locator(".toast .undo").last.click()
        check("a deleted scene is back with Undo", until(lambda: "Outside look" in [s["name"] for s in ask("/api/scenes")["scenes"]]))
        ask(f"/api/scenes/{next(s['id'] for s in ask('/api/scenes')['scenes'] if s['name'] == 'Outside look')}", method="DELETE")
        pi.click("#sceneClose")
        phone.click(".scene-tools >> text=Get ready")
        phone.wait_for_timeout(800)
        shot(phone, "scenes-ready-phone")
        # The same scenes from Studio's own page, with Multicam inside it.
        studio = browser.new_page(viewport={"width": 1366, "height": 820})
        studio.set_default_timeout(12000)
        studio.on("pageerror", lambda e: errors.append(str(e)))
        studio.add_init_script("localStorage.setItem('showMeSeen', '1')")
        studio.goto(HUB)
        project = ask("/api/projects", {"name": "Espresso machine review"}, HUB)["id"]
        parts = [ask(f"/api/projects/{project}/parts", {"name": n}, HUB)["id"] for n in ("Intro", "Close shots", "Outside")]
        studio.click(".nav [data-to=projects]")
        studio.click(".pj-project")
        for part, scene in ((parts[0], "At the desk"), (parts[1], next(n for n in by if n != "At the desk"))):
            studio.click(f"[data-do=pjpart][data-part='{part}'].pj-name")
            studio.click(f".pj-scene[data-id='{by[scene]['id']}']")
            studio.wait_for_selector(f".pj-scene[data-id='{by[scene]['id']}'][aria-pressed=true]")
        studio.wait_for_function("[...document.querySelectorAll('.pj-scene img')].every((i) => i.naturalWidth)")
        shot(studio, "studio-part")
        studio.set_viewport_size({"width": 390, "height": 844})
        shot(studio, "studio-part-phone")
        studio.set_viewport_size({"width": 1366, "height": 820})
        studio.click("[data-do=pjready]")
        inside = studio.frame_locator("#frames iframe")
        inside.locator("#readySum").wait_for(timeout=20000)
        until(lambda: (ask("/api/scenes")["order"] or {}).get("project") == project)
        check("Get ready opens in Studio, on this project", inside.locator("#readyStart").inner_text() == "Start with Intro")
        until(lambda: ask("/api/scenes")["now"] == by["At the desk"]["id"] and not ask("/api/scenes")["going"])
        shot(studio, "studio-ready")
        studio.click(".nav [data-to=projects]")
        studio.click(".pj-project")
        studio.click(f"[data-do=pjfilm][data-part='{parts[1]}']")
        until(lambda: ask("/api/scenes")["order"]["part"] == parts[1])
        inside.locator("#sceneBar").wait_for()
        until(lambda: ask("/api/scenes")["now"] != by["At the desk"]["id"] and not ask("/api/scenes")["going"], 30)
        check("Film this goes to the part's scene", ask("/api/projects", base=HUB)["filming"]["part"] == parts[1])
        studio.wait_for_timeout(500)
        shot(studio, "studio-filming")
        inside.locator("#sceneBar >> text=Outside").first.click()
        until(lambda: ask("/api/projects", base=HUB)["filming"]["part"] == parts[2])
        check("a part chosen in Multicam is the one Studio films", True)
        # A look in place of a scene: only the lights change
        ask(f"/api/lights/{key}/state", {"on": True, "brightness": 33})
        dim = ask("/api/looks", {"name": "Dim"})["id"]
        ask(f"/api/lights/{key}/state", {"brightness": 90})
        ask(f"/api/projects/{project}/parts/{parts[2]}", {"look": {"id": dim, "name": "Dim"}}, HUB)
        live = ask("/api/switcher")["switcher"]["camera_id"]
        said = ask("/api/filming", {"project": project, "part": parts[2]}, HUB)
        bright = lambda: next(x["state"]["brightness"] for x in ask("/api/lights")["lights"] if x["id"] == key)      # noqa: E731
        until(lambda: bright() == 33)
        check("a part's look sets the lights and nothing else", said.get("scene") == "ready" and not ask("/api/scenes")["going"] and ask("/api/switcher")["switcher"]["camera_id"] == live, said)
        ask(f"/api/projects/{project}/parts/{parts[2]}", {"name": "In the garden"}, HUB)
        until(lambda: ask("/api/scenes")["order"]["parts"][2]["name"] == "In the garden")
        check("a new name reaches Multicam", True)
        check("no errors on the page", not errors, errors)
        browser.close()
    finally:
        for r in reversed(running):
            r.terminate()
            r.wait(10)
sys.exit(f"{len(failed)} failed" if failed else 0)
