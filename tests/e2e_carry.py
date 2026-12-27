"""One set-up on two computers, with two of GORILLAGEAR Studio and two of Multicam, a PIN, pretend cameras and Studio's pretend slider and
gimbal. Both are on this computer, and reach each other over its network address. Starts and stops everything by itself. Not part of the
pytest run (the lights are in test_carry.py):

    python tests/e2e_carry.py <Studio, built> [screenshot folder]
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

STUDIO, SHOTS = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
failed = []


def own_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))     # sends nothing
        return s.getsockname()[0]


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        failed.append(name)


def until(what, seconds=15, name="something"):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(.1)
    raise SystemExit(f"waited too long for {name}")


class Computer:
    def __init__(self, folder, name, kind, port):
        self.dir, self.name, self.port = os.path.join(folder, name), name, port
        self.hub, self.cams = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port + 1}"
        os.makedirs(os.path.join(self.dir, "studio", "apps"))
        with open(os.path.join(self.dir, "studio", "apps", "multicam.json"), "w") as f:
            json.dump({"id": "multicam", "name": "Multicam", "kind": "app", "window": {"desktop": True, "none": True}, "serves": {"port": port + 1, "page": "/"}, "launch": []}, f)
        with open(os.path.join(self.dir, "studio", "security.json"), "w") as f:
            json.dump({"version": 1, "pin_required": False}, f)
        studio = os.path.join(self.dir, "studio")
        env = {**os.environ, "GORILLAGEAR_STUDIO_DIR": studio}
        quiet = {"stdout": open(os.path.join(self.dir, "log"), "w"), "stderr": subprocess.STDOUT}
        self.running = [
            subprocess.Popen([STUDIO, "--service", "--installed", "--port", str(port), "--dir", studio, "--machine", name, "--kind", kind], **quiet),
            subprocess.Popen([sys.executable, "-m", "multicam", "--config", os.path.join(self.dir, "config.json"), "--port", str(port + 1), "--no-window"], env=env, **quiet)]

    def ask(self, path, body=None, method=None, base=None):
        r = urllib.request.Request((base or self.cams) + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=60) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as e:
            return {"status": e.code, **json.loads(e.read() or b"{}")}

    def studio(self, path, body=None):
        return self.ask(path, body, base=self.hub)

    def up(self):
        for base, path in ((self.hub, "/api/state"), (self.cams, "/api/ping")):
            def there():
                try:
                    return self.ask(path, base=base)
                except OSError:
                    return None
            until(there, name=f"{self.name} {base}")

    def cameras(self):
        return {c["name"]: c["state"]["connected"] for c in self.ask("/api/state")["cameras"]}

    def kit(self):
        return {d["name"]: d["status"] for d in self.ask("/api/kit")["devices"]}


with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
    pi, pc = Computer(folder, "autocue", "pi", 8473), Computer(folder, "laptop", "windows", 8483)
    try:
        pi.up(), pc.up()
        # The Pi is set up: two cameras, a slider and a gimbal, a scene
        for name in ("Wide", "Close"):
            pi.ask("/api/cameras", {"driver": "simulated", "name": name})
        for example, name in (("pretend-slider", "Slider"), ("pretend-gimbal", "Gimbal")):
            pi.studio("/api/build/add", {"try": pi.studio("/api/build/example", {"id": f"gorillagear.{example}"})["try"]})
            until(lambda: any(x["id"].endswith(example) for x in pi.ask("/api/kit")["plugins"]), name=example)
            pi.ask("/api/kit", {"plugin": f"gorillagear.{example}", "name": name, "options": {"address": "pretend"}})
        until(lambda: pi.kit() == {"Slider": "ready", "Gimbal": "ready"} and pi.cameras() == {"Wide": True, "Close": True}, name="the Pi's kit")
        time.sleep(1)
        made = pi.ask("/api/scenes", {"name": "Hello", "lights": False, "kit": True, "live": False, "seconds": 1})
        pc.ask("/api/cameras", {"driver": "simulated", "name": "Desk"})

        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
        errors = []

        def screen(url, w=1280, h=800):
            page = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if SHOTS else 1).new_page()
            page.set_default_timeout(15000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url)
            return page

        def shot(page, name):
            if SHOTS:
                os.makedirs(SHOTS, exist_ok=True)
                page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))

        def settings(computer, w=1280, h=800):
            page = screen(computer.hub, w, h)
            page.locator("#showme .sm-card").wait_for()
            page.keyboard.press("Escape")
            if w < 600:
                page.locator('[data-do=more]:visible').click()
            page.locator('[data-to=settings]:visible').first.click()
            page.locator('.set-list [data-to=cameras]').click()
            return page

        on_pc = settings(pc)
        on_pc.get_by_text("Set them up once").wait_for()
        shot(on_pc, "1-not-linked")
        pc.studio("/api/settings", {"link": f"{own_address()}:{pi.port}"})
        on_pc.get_by_text("The other machine has to know this one").wait_for()
        shot(on_pc, "2-pin")
        check("nothing without the PIN", "PIN" in pc.studio("/api/setup/here", {}).get("error", "") and pc.cameras().keys() == {"Desk"})
        pi.studio("/api/pin", {"pin": "4321", "on": True})
        on_pc.locator("#linkpin").fill("4321")
        on_pc.get_by_role("button", name="Sign in").click()
        on_pc.get_by_text("Each has cameras and lights of its own").wait_for(timeout=40000)
        pi.studio("/api/pin", {"on": False})       # the sign-in stays
        shot(on_pc, "3-each-its-own")
        on_pc.locator("[data-do=usehere]").click()
        on_pc.get_by_text("This machine uses the cameras and lights").wait_for(timeout=30000)
        shot(on_pc, "4-here")
        until(lambda: pc.cameras() == {"Desk": True, "Wide": True, "Close": True}, name="the cameras on the laptop")
        check("the cameras came along, and the Pi let go", pi.cameras() == {"Wide": False, "Close": False}, pi.cameras())
        check("the plug-ins wait for a yes here", on_pc.get_by_text("needs its plug-in switched on here").count() == 2 and set(pc.kit()) == {"Slider", "Gimbal"}
              and "ready" not in pc.kit().values(), pc.kit())
        check("the scene came along", [s["name"] for s in pc.ask("/api/scenes")["scenes"]] == ["Hello"], made)
        scene = pc.ask("/api/scenes")["scenes"][0]
        pictures = [f"/api/scenes/{scene['id']}/pictures/{c}.jpg" for c in scene["pictures"]]

        def arrived():
            try:
                return len(pictures) == 2 and all(urllib.request.urlopen(pc.cams + x).read(2) == b"\xff\xd8" for x in pictures)
            except urllib.error.HTTPError:
                return False
        until(arrived, name="the pictures of the scene")
        for x in pc.studio("/api/plugins")["plugins"]:
            pc.studio(f"/api/plugins/{x['id']}/switch", {"on": True})
        until(lambda: pc.kit() == {"Slider": "ready", "Gimbal": "ready"}, name="the slider and the gimbal on the laptop")
        check("and the Pi's let go", "ready" not in pi.kit().values(), pi.kit())
        check("nothing there moves them", pi.ask("/api/kit/stop", {}).get("elsewhere") is True)

        # Not in the middle of a recording. Then back, from the Pi's own Multicam, which has no link
        for size, name in (((1280, 800), "laptop"), ((390, 844), "phone"), ((800, 480), "pi")):
            page = screen(pi.cams, *size)
            page.locator("#awayBar").get_by_text("laptop uses the cameras and lights now").wait_for()
            page.keyboard.press("Escape")
            box = page.locator("#awayBar").bounding_box()
            check("nothing there looks usable", not page.locator("#kitBar:visible, #sceneBar:visible, .off-tile button:visible").count())
            check(f"the notice fits on a {name}", box["x"] >= 0 and box["x"] + box["width"] <= size[0], box)
            shot(page, f"5-multicam-{name}")
        pc.ask("/api/record_all", {"on": True})
        until(lambda: pc.ask("/api/ping")["busy"], name="the recording")
        page.locator("#awayBar button").click()
        page.get_by_text("A camera is recording").first.wait_for(timeout=30000)
        check("not while the laptop records", pi.cameras() == {"Wide": False, "Close": False})
        shot(page, "6-recording")
        pc.ask("/api/record_all", {"on": False})
        until(lambda: not pc.ask("/api/ping")["busy"], name="the end of the recording")
        page.locator("#awayBar button").click()
        page.locator("#awayBar").wait_for(state="hidden", timeout=40000)
        until(lambda: pi.cameras() == {"Wide": True, "Close": True, "Desk": True} and pi.kit() == {"Slider": "ready", "Gimbal": "ready"}, name="the kit on the Pi")
        check("the laptop let go", not any(pc.cameras().values()) and "ready" not in pc.kit().values(), (pc.cameras(), pc.kit()))
        on_pc.get_by_text("autocue uses the cameras and lights").wait_for()
        shot(on_pc, "7-there")
        on_phone = settings(pc, 390, 844)
        on_phone.get_by_text("autocue uses the cameras and lights").wait_for()
        check("it fits on a phone", on_phone.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        shot(on_phone, "8-phone")

        # The Pi is switched off
        for x in pi.running:
            x.terminate()
        for x in pi.running:
            x.wait(20)
        on_pc.once("dialog", lambda d: d.accept())
        on_pc.locator("[data-do=usehere]").click()
        on_pc.get_by_text("This machine uses the cameras and lights").wait_for()
        until(lambda: all(pc.cameras().values()), 40, "the cameras, without the Pi")
        check("they can be used without the other", True)
        check("no errors on the pages", not errors, errors)
    except SystemExit:
        for x in (pi, pc):
            print(x.name, open(os.path.join(x.dir, "log")).read()[-3000:])
        raise
    finally:
        for x in (*pi.running, *pc.running):
            x.terminate()
sys.exit(1 if failed else 0)
