"""The desktop app's real window: full screen and back, F11, Esc, the button, a second start, and its remembered place.
Windows only. It opens a window and moves it about for a minute or two, so only run it while nobody uses the computer:

    set MULTICAM_WINDOW_TEST=yes

    python tests/win_fullscreen.py APP_PYTHON      (one with pywebview)
"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

if os.environ.get("MULTICAM_WINDOW_TEST") != "yes":
    sys.exit("This opens a window and moves it about. If nobody is using the computer, set MULTICAM_WINDOW_TEST=yes")

ROOT = Path(__file__).resolve().parents[1]
PORT = 8191
u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
failures = []


def check(what, ok, got=""):
    print("ok  " if ok else "FAIL", what, "" if ok else got, flush=True)
    if not ok:
        failures.append(what)


def tree(pid):
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | % { \"$($_.ProcessId) $($_.ParentProcessId)\" }"],
                         capture_output=True, text=True).stdout.split("\n")
    parents = dict(map(int, x.split()) for x in out if x.strip())
    mine = {pid}
    while more := {p for p, q in parents.items() if q in mine} - mine:
        mine |= more
    return mine


def the_window(pids):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        text = ctypes.create_unicode_buffer(200)
        u.GetWindowTextW(h, text, 200)
        if pid.value in pids and u.IsWindowVisible(h) and "Multicam" in text.value:
            found.append(h)
        return True
    u.EnumWindows(each, 0)
    return found[0] if found else None


def rect(h):
    r = wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def screen(h):
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("all", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
    u.MonitorFromWindow.restype = wintypes.HMONITOR
    info = Info(ctypes.sizeof(Info))
    u.GetMonitorInfoW(wintypes.HMONITOR(u.MonitorFromWindow(h, 2)), ctypes.byref(info))
    return info.all.left, info.all.top, info.all.right, info.all.bottom


def main():
    home = Path(tempfile.mkdtemp(prefix="mcv-window-"))
    env = {**os.environ, "USERPROFILE": str(home), "MULTICAM_INSTANCE": "-fulltest", "GORILLAGEAR_STUDIO_DIR": str(home / "studio")}
    run = [sys.argv[1], "-m", "multicam", "--demo", "2", "--port", str(PORT)]
    driven = [sys.argv[1], str(ROOT / "tests/win_driver.py"), *run[3:]]
    env["PYTHONPATH"] = str(ROOT)
    saved = home / ".multicam" / "window.json"

    class Page:
        def __init__(self, proc):
            self.proc = proc

        def ask(self, **what):
            self.proc.stdin.write(json.dumps(what) + "\n")
            self.proc.stdin.flush()
            for line in self.proc.stdout:
                if line.startswith("ANSWER "):
                    return json.loads(line[7:])

        def js(self, text):
            return self.ask(js=text)

        def press(self, key):
            self.ask(key=key)

    def start(*args):
        proc = subprocess.Popen([*driven, *args], cwd=ROOT, env=env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        pg = Page(proc)
        for _ in range(60):
            time.sleep(0.5)
            if pg.js("typeof ownWindow === 'object' && ownWindow.is && state.cameras.length > 0") is True:
                break
        time.sleep(1)
        return proc, the_window(tree(proc.pid)), pg

    def close(proc, h):
        u.PostMessageW(h, 0x10, 0, 0)      # WM_CLOSE, as the X does
        proc.wait(30)

    proc, h, pg = start("--window")
    try:
        normal, whole = rect(h), screen(h)
        check("--window opens a normal window", normal != whole and not pg.js("ownWindow.on"), (normal, whole))
        check("the full screen button is there", pg.js("!!document.getElementById('fullBtn').offsetParent"))
        for name, on, off in (("the button", lambda: pg.js("document.getElementById('fullBtn').click()"), lambda: pg.js("document.getElementById('fullBtn').click()")),
                              ("F11", lambda: pg.press("F11"), lambda: pg.press("F11")),
                              ("F11, then Esc", lambda: pg.press("F11"), lambda: pg.press("Escape"))):
            on()
            time.sleep(1.2)
            check(f"{name}: covers the whole screen", rect(h) == whole and pg.js("ownWindow.on"), rect(h))
            off()
            time.sleep(1.2)
            check(f"{name}: back exactly where it was", rect(h) == normal and not pg.js("ownWindow.on"), (rect(h), normal))
        pg.press("F11")
        time.sleep(1)
        pg.js("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))")
        time.sleep(0.8)
        check("a controller's B doesn't leave full screen", rect(h) == whole)
        pg.js("openManager()")
        pg.press("Escape")
        time.sleep(0.8)
        check("Esc first closes what is open", rect(h) == whole and pg.js("!document.getElementById('manager').offsetParent"))
        u.ShowWindow(h, 6)       # minimize
        time.sleep(0.5)
        subprocess.run([*run, "--fullscreen"], cwd=ROOT, env=env, timeout=40)
        time.sleep(1)
        check("a second start brings it up, full screen", not u.IsIconic(h) and rect(h) == whole, rect(h))
        subprocess.run([*run, "--window"], cwd=ROOT, env=env, timeout=40)
        time.sleep(1)
        check("a second start with --window makes it normal", rect(h) == normal, rect(h))
        u.ShowWindow(h, 3)       # maximize
        time.sleep(0.6)
        big = rect(h)
        pg.press("F11")
        time.sleep(1.2)
        check("from maximized: covers the whole screen", rect(h) == whole, rect(h))
        pg.press("F11")
        time.sleep(1.2)
        check("and back to maximized", rect(h) == big and bool(u.IsZoomed(h)), (rect(h), big))
        for n in range(8):        # two presses straight after each other, sooner than the first is answered
            pg.press("F11")
            if n % 2:
                time.sleep(0.03 * n)
            pg.press("F11")
            time.sleep(1.2)
            if not (rect(h) == big and u.IsZoomed(h)):
                check(f"two quick presses change nothing, time {n + 1}", False, (rect(h), bool(u.IsZoomed(h))))
        for n in range(12):       # quick changes, and at different moments
            u.ShowWindow(h, 9)
            time.sleep(0.05 * (n % 4))
            u.ShowWindow(h, 3)
            time.sleep(0.05 + 0.05 * (n % 5))
            pg.press("F11")
            time.sleep(0.4)
            full_now = rect(h) == whole
            pg.press("F11")
            time.sleep(0.9)
            if not (full_now and rect(h) == big and u.IsZoomed(h)):
                check(f"maximized, full screen and back, time {n + 1}", False, (full_now, rect(h), bool(u.IsZoomed(h))))
        u.ShowWindow(h, 9)
        time.sleep(0.6)
        check("whose normal size is still known", rect(h) == normal, (rect(h), normal))
        u.MoveWindow(h, normal[0] + 60, normal[1] + 40, 1000, 700, True)
        time.sleep(0.6)
        moved = rect(h)
        pg.press("F11")
        time.sleep(1.2)
    finally:
        close(proc, h)
    check("closed while full screen, the normal place is kept", saved.is_file() and not json.loads(saved.read_text())["maximized"], saved)
    check("nothing left in the suite's folder by a demo", not (home / "studio").exists())

    proc, h, pg = start("--fullscreen")
    try:
        check("--fullscreen starts full screen, and the page knows", rect(h) == screen(h) and pg.js("ownWindow.on"), rect(h))
        pg.press("Escape")
        time.sleep(1.2)
        near = max(abs(a - b) for a, b in zip(rect(h), moved))
        check("Esc leaves it for the place from last time", near <= 2, (rect(h), moved))
    finally:
        close(proc, h)
    print(f"\n{len(failures)} FAILED" if failures else "\nall passed")
    sys.exit(bool(failures))


main()
