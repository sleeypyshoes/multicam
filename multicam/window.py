"""Run the viewer as a desktop app: the local server plus a window showing it.

On Windows the window is the app's own (pywebview on the WebView2 runtime that comes with
Windows 10 and 11): it has the app's icon and its own taskbar button. Where that isn't
available, Edge, Chrome or Chromium is used in "app" mode, which has no tabs or address bar.
That window gets its own browser profile, so the app lives exactly as long as a browser holds
that profile open. Either way, closing the window shuts everything down.

The window only goes to the viewer once the server answers. Until then it shows "Starting".
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

from aiohttp import web

log = logging.getLogger(__name__)

HOME = Path.home() / ".multicam"
PROFILE_DIR = HOME / "window"            # the browser's profile (fallback window)
WEBVIEW_DIR = HOME / "webview"           # WebView2's own data (the app's window)
PLACEMENT_FILE = HOME / "window.json"    # where the window was last time
RUNNING_FILE = HOME / "running.json"     # port of the running app, for a second start to find it
APP_ID = "MulticamViewer.App"            # taskbar identity; packaging/multicam.iss gives the shortcuts the same
DEFAULT_SIZE = (1280, 800)
READY_TIMEOUT = 30.0
BG = "#0C0B14"                           # the shared theme's --gg-bg, --gg-muted and so on: no stylesheet here yet
WORDMARK = (Path(__file__).parent / "web" / "gg-wordmark.svg").read_text(encoding="utf-8")

STARTING_HTML = f"""<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;height:100%;background:{BG};color:#A9A6C4;font:16px system-ui,sans-serif}}
body{{display:flex;align-items:center;justify-content:center;flex-direction:column;gap:14px}}
.s{{width:28px;height:28px;border:3px solid #262338;border-top-color:#ABA1FF;border-radius:50%;
animation:r 0.9s linear infinite}}@keyframes r{{to{{transform:rotate(360deg)}}}}
.w svg{{display:block;height:22px;color:#F3F1FF}}
</style></head><body><div class="s"></div><div>Starting Multicam Viewer\u2026</div><div class="w">{WORDMARK}</div></body></html>"""

FAILED_HTML = f"""<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;height:100%;background:{BG};color:#A9A6C4;font:16px system-ui,sans-serif}}
body{{display:flex;align-items:center;justify-content:center;flex-direction:column;gap:8px;text-align:center;padding:24px}}
</style></head><body><div><b>Multicam Viewer couldn't start.</b></div>
<div>Close this window and open the app again. If it keeps happening, the details are in
%USERPROFILE%\\.multicam\\multicam.log</div></body></html>"""


def set_app_id(app_id: str = APP_ID) -> None:
    """Give this process its own taskbar identity, the same one as the app's shortcuts."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except (OSError, AttributeError):
        pass


async def wait_until_serving(host: str, port: int, timeout: float = READY_TIMEOUT) -> bool:
    """Poll the app's own server until it answers GET /api/ping (or the time runs out)."""
    from aiohttp import ClientSession, ClientTimeout

    deadline = time.monotonic() + timeout
    async with ClientSession(timeout=ClientTimeout(total=2)) as session:
        while True:
            try:
                async with session.get(f"http://{host}:{port}/api/ping") as r:
                    if r.status == 200 and (await r.json()).get("app") == "multicam-viewer":
                        return True
            except Exception:  # not listening yet, or busy starting
                pass
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.2)


def url_host(host: str) -> str:
    return "127.0.0.1" if host in ("0.0.0.0", "::", "") else host


def write_running(port: int) -> None:
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        RUNNING_FILE.write_text(json.dumps({"port": port, "pid": os.getpid()}), encoding="utf-8")
    except OSError:
        pass


def clear_running() -> None:
    try:
        if json.loads(RUNNING_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
            RUNNING_FILE.unlink()
    except (OSError, ValueError):
        pass


def read_running() -> dict | None:
    try:
        return json.loads(RUNNING_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_browser() -> str | None:
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(base)
        if not root:
            continue
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            if (Path(root) / rel).exists():
                return str(Path(root) / rel)
    if sys.platform == "darwin":
        for name in ("Google Chrome", "Microsoft Edge", "Chromium"):
            for apps in (Path("/Applications"), Path.home() / "Applications"):
                if (found := apps / f"{name}.app/Contents/MacOS/{name}").is_file():
                    return str(found)
    for name in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge"):
        if found := shutil.which(name):
            return found
    return None


async def start_site(app: web.Application, host: str, port: int, window: bool = True):
    """Start listening; returns (runner, port). With a window, a busy port means use a free one."""
    # don't wait long for open live view streams when quitting
    if "desktop" not in app:
        app["desktop"] = {}   # set before the app starts; filled in by the window code
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    try:
        try:
            await web.TCPSite(runner, host, port).start()
        except OSError:
            if not window:
                raise
            log.warning("port %s is busy, using a free one", port)
            await web.TCPSite(runner, host, 0).start()
    except BaseException:
        await runner.cleanup()
        raise
    port = runner.addresses[0][1]
    here = app.get("presence")
    if here:   # so the suite's other apps can find this one (suite.py)
        await asyncio.to_thread(here.running, port)
    lan = app.get("lan")
    if lan:   # phones and tablets on the Wi-Fi, if turned on (see lan.py)
        lan.runner, lan.port = runner, port
        await lan.apply()
    return runner, port


async def _serve(app: web.Application, host: str, port: int, window: bool = True) -> None:
    """Serve, and with ``window`` show it in a browser's app window (the fallback window)."""
    if not window and app.get("presence"):
        app["presence"].close_on_stop()      # before start_site writes the note, or a stop just after it leaves the note behind
    runner, port = await start_site(app, host, port, window)
    try:
        if not window:
            await (app.get("quit") or asyncio.Event()).wait()
            return
        write_running(port)
        url = f"http://{url_host(host)}:{port}/"
        if not await wait_until_serving(url_host(host), port):
            log.error("the server didn't answer within %s s", READY_TIMEOUT)
        await browser_window(app, url)
    finally:
        clear_running()
        if app.get("presence"):
            app["presence"].closed()
        await runner.cleanup()


async def browser_window(app: web.Application, url: str) -> None:
    """Show ``url`` in a browser's app window; return once it's closed or the app asks to quit."""
    quit_event: asyncio.Event = app.get("quit") or asyncio.Event()
    browser = find_browser()
    if not browser:
        webbrowser.open(url)
        print(f"Viewer running at {url} - press Ctrl+C to quit")
        await quit_event.wait()
        return
    again: asyncio.Queue = asyncio.Queue()
    full = bool(app.get("start_fullscreen"))

    async def show_again(want=None):
        # A second start of the app. A browser that has a window ignores how the next one is asked for (tried with Chrome
        # and Edge), so that one closes and opens afresh, in front
        await again.put(want)
        return True
    app["desktop"]["reopen"] = show_again
    asked = asyncio.ensure_future(quit_event.wait())     # the app can ask to quit too (to restart into an update)
    proc = None
    try:
        while True:
            proc = await asyncio.create_subprocess_exec(*browser_command(browser, url, full))
            other = asyncio.ensure_future(again.get())
            try:
                await _until_closed(proc, asked, other, lambda: app["desktop"].get("pages", 0))
                if asked.done() or not other.done():
                    return
                full = full if other.result() is None else other.result()
                await close_window(proc)
            finally:
                other.cancel()
    finally:
        app["desktop"].pop("reopen", None)
        asked.cancel()
        if proc is not None:
            await close_window(proc)


def browser_command(browser: str, url: str, full: bool) -> list[str]:
    return [browser, f"--app={url}", f"--user-data-dir={PROFILE_DIR}", "--no-first-run",
            "--no-default-browser-check", "--disable-background-mode",
            f"--window-size={DEFAULT_SIZE[0]},{DEFAULT_SIZE[1]}", *(["--start-fullscreen"] if full else [])]


async def _until_closed(proc, asked: asyncio.Future, other: asyncio.Future, pages: Callable[[], int]) -> None:
    """Until the window is closed, the app asks to quit, or it is started a second time."""
    closed = asyncio.ensure_future(proc.wait())
    ends: set[asyncio.Future] = {asked, other}
    try:
        gone = PageGone()
        while not closed.done() and not any(f.done() for f in ends):
            await asyncio.wait({closed, *ends}, timeout=1 if sys.platform == "darwin" else None,
                               return_when=asyncio.FIRST_COMPLETED)
            if sys.platform == "darwin" and gone(pages(), time.monotonic()):
                return
        # The process we started can exit while the window lives on in another one,
        # e.g. when an earlier window still holds the profile, or the browser restarts
        # itself (after an update or an unclean exit). In that hand-over the profile can
        # be free for a moment: give the new process time to take it before deciding the
        # window is gone, or the window is left showing "can't reach this page".
        grace = time.monotonic() + PROFILE_GRACE
        while not any(f.done() for f in ends):
            if profile_in_use():
                grace = 0
            elif time.monotonic() >= grace:
                return
            await asyncio.wait(ends, timeout=0.25 if grace else 1, return_when=asyncio.FIRST_COMPLETED)
    finally:
        closed.cancel()


def show_service(url: str, full: bool) -> bool:
    """A window of a Multicam that runs as a service (a Pi with a desktop): this program only opens it, and it lives on by itself."""
    browser = find_browser()
    if not browser:
        return webbrowser.open(url)
    pid = _profile_pid(PROFILE_DIR)
    if pid and sys.platform != "win32":
        command = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        if f"--user-data-dir={PROFILE_DIR}" in command:      # the window from last time makes way
            os.kill(pid, signal.SIGTERM)
            for _ in range(40):
                if not profile_in_use():
                    break
                time.sleep(0.2)
    subprocess.Popen(browser_command(browser, url, full), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return True


MAC_GONE = 15.0


class PageGone:
    """A Mac's browser runs on when its last window is closed, so its process says nothing. The page does: it holds a line
    to the server, put away in the Dock too, and takes it up again in seconds after a break. ``lines`` counts them."""

    def __init__(self):
        self.seen = False
        self.since: float | None = None

    def __call__(self, lines: int, now: float) -> bool:
        if lines:
            self.seen, self.since = True, None
        elif self.seen and self.since is None:
            self.since = now
        return self.since is not None and now - self.since >= MAC_GONE


PROFILE_GRACE = 3.0


def profile_in_use(profile: Path | None = None) -> bool:
    """True while a browser has the window's profile open (it holds a lock on it)."""
    profile = profile or PROFILE_DIR
    if sys.platform == "win32":
        try:
            with open(profile / "lockfile", "a"):
                return False
        except PermissionError:
            return True
        except OSError:
            return False
    pid = _profile_pid(profile)
    try:
        if pid is not None:
            os.kill(pid, 0)
        return pid is not None
    except OSError:
        return False


def _profile_pid(profile: Path) -> int | None:
    """Not on Windows, it's a link named "host-pid", which a crashed browser leaves behind."""
    try:
        return int(os.readlink(profile / "SingletonLock").rsplit("-", 1)[1])
    except (OSError, ValueError, IndexError):
        return None


def _profile_browser_pids(profile: Path) -> list[int]:
    """Main browser processes using our profile (Windows), found by their command line."""
    script = (
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and "
        "$_.CommandLine.Contains($env:MC_PROFILE) -and -not $_.CommandLine.Contains('--type=') } "
        "| ForEach-Object { $_.ProcessId }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "MC_PROFILE": f"--user-data-dir={profile}"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.split() if x.isdigit()]


def _ask_to_close(pid: int, force: bool = False) -> None:
    """Close a browser's windows the way the close button does, so its profile is left tidy."""
    args = ["taskkill", "/PID", str(pid)] + (["/T", "/F"] if force else [])
    subprocess.run(args, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


async def _wait_free(seconds: float, profile: Path) -> bool:
    for _ in range(int(seconds * 4)):
        if not profile_in_use(profile):
            return True
        await asyncio.sleep(0.25)
    return not profile_in_use(profile)


async def close_window(proc, profile: Path | None = None) -> None:
    """Close the window we opened, gently first. A browser killed outright can refuse
    to start cleanly with the same profile next time (it did after updates)."""
    profile = profile or PROFILE_DIR
    if proc.returncode is None:
        if sys.platform == "win32":
            await asyncio.to_thread(_ask_to_close, proc.pid)
        else:
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 8)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
    if sys.platform != "win32" or not profile_in_use(profile):
        return
    # the window lives in another browser process (see _serve): close that one too
    pids = await asyncio.to_thread(_profile_browser_pids, profile)
    for pid in pids:
        await asyncio.to_thread(_ask_to_close, pid)
    if not await _wait_free(8, profile):
        for pid in pids:
            await asyncio.to_thread(_ask_to_close, pid, True)


def run_in_window(app: web.Application, host: str, port: int) -> None:
    set_app_id()
    webview = load_webview()
    try:
        if webview is None:
            asyncio.run(_serve(app, host, port))
        else:
            run_webview(webview, app, host, port)
    except KeyboardInterrupt:
        pass


# ----- the app's own window (pywebview + WebView2) ---------------------------------------
def webview2_installed() -> bool:
    """True if the WebView2 runtime is on this PC (it comes with Windows 11 and current Windows 10)."""
    if sys.platform != "win32":
        return False
    import winreg

    key = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, key.replace("SOFTWARE\\", "SOFTWARE\\WOW6432Node\\")),
                       (winreg.HKEY_LOCAL_MACHINE, key), (winreg.HKEY_CURRENT_USER, key)):
        try:
            with winreg.OpenKey(root, path) as k:
                version = winreg.QueryValueEx(k, "pv")[0]
            if version and version != "0.0.0.0":
                return True
        except OSError:
            continue
    return False


def load_webview():
    """The pywebview module if the app's own window can be used here, else None (browser window)."""
    if os.environ.get("MULTICAM_BROWSER_WINDOW") or not webview2_installed():
        return None
    try:
        import webview  # pywebview

        return webview
    except Exception as exc:  # not installed (running from source), or .NET missing
        log.info("app window not available (%s); using a browser window", exc)
        return None


def load_dotnet() -> None:
    """Load what the window is made of (.NET) now, while nothing else runs. Left to pywebview it loads as the window
    opens, and holds up the whole program for seconds: a server that is already listening answers nobody."""
    try:
        import webview.platforms.winforms  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - run_webview tries again, and has the browser window to fall back on
        log.info("window: .NET didn't load early: %s", exc)


def _on_screen(x: int, y: int, w: int, h: int) -> bool:
    """True if a good part of the window's title bar is on a monitor (one may have gone)."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        # middle of the title bar, in logical pixels: near enough to physical for this check
        scale = user32.GetDpiForSystem() / 96 if hasattr(user32, "GetDpiForSystem") else 1
        pt = wintypes.POINT(int((x + w // 2) * scale), int((y + 15) * scale))
        return bool(user32.MonitorFromPoint(pt, 0))   # MONITOR_DEFAULTTONULL
    except (OSError, AttributeError):
        return True


def load_placement() -> dict:
    """Where the window was last time (logical pixels); falls back to the old browser window's place."""
    place = {}
    try:
        place = json.loads(PLACEMENT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        place = _browser_placement()
    out = {"width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1], "x": None, "y": None, "maximized": False}
    try:
        w, h = int(place.get("width", 0)), int(place.get("height", 0))
        if 400 <= w <= 10000 and 300 <= h <= 10000:
            out["width"], out["height"] = w, h
        if place.get("x") is not None and place.get("y") is not None:
            x, y = int(place["x"]), int(place["y"])
            if _on_screen(x, y, out["width"], out["height"]):
                out["x"], out["y"] = x, y
        out["maximized"] = bool(place.get("maximized"))
    except (TypeError, ValueError):
        pass
    return out


def _browser_placement() -> dict:
    """The size and place Edge remembered for the app window (versions before 0.9.4)."""
    try:
        prefs = json.loads((PROFILE_DIR / "Default" / "Preferences").read_text(encoding="utf-8"))
        found = prefs["browser"]["app_window_placement"]
        while isinstance(found, dict) and "left" not in found:
            found = next(iter(found.values()))
        return {"x": found["left"], "y": found["top"], "width": found["right"] - found["left"],
                "height": found["bottom"] - found["top"], "maximized": found.get("maximized", False)}
    except (OSError, ValueError, KeyError, TypeError, StopIteration, AttributeError):
        return {}


def save_placement(place: dict) -> None:
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        PLACEMENT_FILE.write_text(json.dumps(place), encoding="utf-8")
    except OSError:
        pass


def _native_placement(window) -> dict | None:
    """The window's normal (not maximized) size and place, and whether it's maximized."""
    try:
        form = window.native
        scale = form._scale
        state = str(form.WindowState)
        maximized = state == "Maximized"
        b = form.RestoreBounds if maximized else form.Bounds   # the normal size and place
        if state == "Minimized" or b.Width <= 0:
            return None
        return {"x": int(b.X / scale), "y": int(b.Y / scale), "width": int(b.Width / scale),
                "height": int(b.Height / scale), "maximized": maximized}
    except Exception:
        return None


def _bring_to_front(window) -> None:
    try:
        form = window.native
        import ctypes

        hwnd = form.Handle.ToInt32()
        # Only when minimized: it would also shrink a maximized or full screen window
        if ctypes.windll.user32.IsIconic(hwnd):
            ctypes.windll.user32.ShowWindow(hwnd, 9)        # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception as exc:
        log.debug("bring to front: %s", exc)


class FullScreen:
    """The window full screen, and back to exactly how it was. pywebview's own way back makes a maximized
    window a normal one of that size, and forgets where the normal one was."""

    def __init__(self, window):
        self.window = window
        self.before: dict | None = None       # the window's place as save_placement wants it
        self._bounds = None
        self._maximized = False
        self._lock = threading.Lock()

    @property
    def on(self) -> bool:
        return bool(getattr(self.window.native, "is_fullscreen", False))

    def set(self, on: bool | None) -> bool:
        """Change it (None: leave it), and say how it is now. Not from the window's own thread."""
        with self._lock:
            try:
                if on is None or on == self.on:
                    return self.on
                from System import Action  # .NET, via pythonnet

                form = self.window.native
                if on:
                    self.before = _native_placement(self.window)

                    def enter():      # read on the window's own thread: a window still changing size answers wrongly elsewhere
                        self._maximized = str(form.WindowState) == "Maximized"
                        self._bounds = form.RestoreBounds if str(form.WindowState) != "Normal" else form.Bounds
                    form.Invoke(Action(enter))
                    self.window.toggle_fullscreen()
                else:
                    self.window.toggle_fullscreen()

                    def leave():
                        if self._bounds is not None:
                            form.Bounds = self._bounds
                        if self._maximized:
                            form.WindowState = type(form.WindowState).Maximized
                    form.Invoke(Action(leave))
            except Exception as exc:  # noqa: BLE001 - never worth losing the window over
                log.warning("window: full screen: %s", exc)
            return self.on

    def placement(self) -> dict | None:
        """Where the window is, or was before it went full screen."""
        return self.before if self.on else _native_placement(self.window)


def _hook_fullscreen(window, full: FullScreen) -> None:
    """The viewer's Full screen button: make the whole window full screen, as a browser does."""
    try:
        from System import Action  # .NET, via pythonnet (pywebview's WinForms window)

        form = window.native

        def changed(sender, _args):
            want = bool(sender.ContainsFullScreenElement)
            if want != full.on:
                threading.Thread(target=full.set, args=(want,), daemon=True).start()

        def hook():   # WebView2 may only be touched on the window's own thread
            form.browser.webview.CoreWebView2.ContainsFullScreenElementChanged += changed
        form.Invoke(Action(hook))
        log.info("window: full screen follows the page")
    except Exception as exc:
        log.warning("window: full screen hook failed: %s", exc)


def run_webview(webview, app: web.Application, host: str, port: int) -> None:
    """Server in a background thread, the window on this (main) thread, as pywebview needs."""
    state: dict = {}
    ready = threading.Event()
    place = load_placement()
    window = webview.create_window(
        "Multicam Viewer", html=STARTING_HTML, width=place["width"], height=place["height"],
        x=place["x"], y=place["y"], maximized=place["maximized"], background_color=BG,
        min_size=(480, 360), text_select=True, zoomable=True,
    )
    last_place = {"value": None}
    full = FullScreen(window)

    def server_thread():
        async def main():
            runner, real_port = await start_site(app, host, port, True)
            loop = asyncio.get_running_loop()
            state.update(loop=loop, port=real_port)
            write_running(real_port)

            async def show_window():
                if state.get("closed"):
                    return False
                await asyncio.to_thread(_bring_to_front, window)
                return True
            app["desktop"]["show"] = show_window

            async def fullscreen(on):
                return False if state.get("closed") else await asyncio.to_thread(full.set, on)
            app["desktop"]["fullscreen"] = fullscreen
            ready.set()
            try:
                await app["quit"].wait()
            finally:
                clear_running()
                if app.get("presence"):
                    app["presence"].closed()
                await runner.cleanup()
        try:
            asyncio.run(main())
        except BaseException as exc:  # couldn't start: the window says so
            state["error"] = exc
            log.exception("server stopped")
        finally:
            ready.set()
            if not state.get("closed"):
                try:
                    window.destroy()   # the app asked to quit (e.g. to update), or the server died
                except Exception:
                    pass

    def quit_server():
        loop = state.get("loop")
        if loop and not loop.is_closed():
            loop.call_soon_threadsafe(app["quit"].set)

    def on_closing():
        last_place["value"] = full.placement()

    def on_closed():
        state["closed"] = True
        if last_place["value"]:
            save_placement(last_place["value"])
        quit_server()

    def go_to_viewer():
        # runs once the window is up: wait for the server, then show the viewer
        if app.get("start_fullscreen") and window.events.shown.wait(20):
            full.set(True)
        if not ready.wait(READY_TIMEOUT) or "port" not in state:
            log.error("the server didn't start: %s", state.get("error"))
            window.load_html(FAILED_HTML)
            return
        p = state["port"]
        ok = asyncio.run_coroutine_threadsafe(
            wait_until_serving(url_host(host), p), state["loop"]).result(READY_TIMEOUT + 5)
        if not ok:
            log.error("the server didn't answer within %s s", READY_TIMEOUT)
            window.load_html(FAILED_HTML)
            return
        window.load_url(f"http://{url_host(host)}:{p}/")

    def on_loaded():
        if not state.get("fs_hooked"):   # WebView2 is ready by the first page load
            state["fs_hooked"] = True
            _hook_fullscreen(window, full)

    window.events.loaded += on_loaded
    window.events.closing += on_closing
    window.events.closed += on_closed
    WEBVIEW_DIR.mkdir(parents=True, exist_ok=True)
    load_dotnet()
    thread = threading.Thread(target=server_thread, name="server", daemon=True)
    thread.start()
    try:
        webview.start(go_to_viewer, gui="edgechromium", private_mode=False,
                      storage_path=str(WEBVIEW_DIR), debug=bool(os.environ.get("MULTICAM_WEBVIEW_DEBUG")))
    except Exception:
        log.exception("app window failed; using a browser window")
        state["closed"] = True
        if ready.wait(READY_TIMEOUT) and "port" in state:
            url = f"http://{url_host(host)}:{state['port']}/"
            asyncio.run_coroutine_threadsafe(browser_window(app, url), state["loop"]).result()
    state["closed"] = True
    quit_server()
    thread.join(10)


def run_server(app: web.Application, host: str, port: int) -> None:
    """Serve without a window (e.g. the Pi touchscreen, whose kiosk browser opens the page)."""
    try:
        asyncio.run(_serve(app, host, port, window=False))
    except KeyboardInterrupt:
        pass
