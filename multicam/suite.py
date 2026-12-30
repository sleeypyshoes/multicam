"""Multicam as one app of the GORILLAGEAR Studio suite: what it can do, and how the others find it.

``suite-app.json`` says what multicam is and offers (the same file is in the repo's top folder). Two
small files in a folder the suite shares say that it is installed and that it is running. Neither proves
anything: a program that finds one asks GET /api/ping first. See docs/suite.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp

from . import API_VERSION, __version__

log = logging.getLogger(__name__)

APP = "multicam"
MANIFEST = Path(__file__).with_name("suite-app.json")


def shared_folder() -> Path:
    """The folder every app of the suite uses on this computer, for this user."""
    if chosen := os.environ.get("GORILLAGEAR_STUDIO_DIR"):     # tests, and a second copy beside the real one
        return Path(chosen)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData/Local") / "GorillaGear" / "Studio"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/GorillaGear/Studio"
    return Path.home() / ".local/share/gorillagear/studio"


def machine() -> str:
    """windows, mac or pi (linux: any other Linux computer)."""
    if sys.platform in ("win32", "darwin"):
        return "windows" if sys.platform == "win32" else "mac"
    try:
        model = Path("/proc/device-tree/model").read_text(encoding="utf-8", errors="replace")
    except OSError:
        model = ""
    return "pi" if "raspberry pi" in model.lower() else "linux"


def manifest() -> dict[str, Any]:
    """The manifest as it holds on this computer."""
    out = json.loads(MANIFEST.read_text(encoding="utf-8"))
    out.update(api=API_VERSION, version=__version__)
    # On a Pi the PiPrompter's release brings the multicam it was tested with
    if machine() == "pi" and (shared_folder() / "apps" / "piprompter.json").is_file():
        out["updates"] = "piprompter"
    if held_by_studio():
        out["updates"] = "hub"
    return out


def held_by_studio() -> bool:
    """Whether this copy came with GORILLAGEAR Studio, which then updates all its parts together."""
    holds = _read(shared_folder() / "apps" / "hub.json").get("holds")
    return isinstance(holds, list) and APP in holds


def ping_fields(busy: list[str], unsure: list[str]) -> dict[str, Any]:
    m = manifest()
    return {"id": m["id"], "kind": m["kind"], "suite": m["suite"], "machine": machine(), "busy": busy,
            "unsure": unsure, "ts": round(time.time() * 1000)}


async def asks_at() -> dict[str, Any]:
    """{port, path} of the PiPrompter's page where a device can ask to come in, or {} if none here has one."""
    port = _read(shared_folder() / "running" / "piprompter.json").get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        return {}
    try:
        async with (aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as http,
                    http.get(f"http://127.0.0.1:{port}/api/ping", allow_redirects=False) as r):
            said = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return {}
    path = said.get("let_in") if isinstance(said, dict) and said.get("app") == "piprompter" else None
    return {"port": port, "path": path} if isinstance(path, str) and re.fullmatch(r"/[a-z-]{1,40}", path) else {}


async def pi_battery() -> dict[str, Any] | None:
    """{percent, plugged, low, minutes_left} of the battery that is built into this Pi, as the PiPrompter on it says. None: it has none."""
    port = _read(shared_folder() / "running" / "piprompter.json").get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        return None
    try:
        async with (aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as http,
                    http.get(f"http://127.0.0.1:{port}/ups", allow_redirects=False) as r):
            said = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return None
    if not isinstance(said, dict) or said.get("available") is not True or not isinstance(said.get("battery"), (int, float)):
        return None
    left = said.get("minutes_left")
    return {"percent": round(said["battery"]), "plugged": said.get("plugged") is True, "low": said.get("low") is True, "minutes_left": left if isinstance(left, (int, float)) else None}


SOUND_KEPT = 0.1        # seconds: several pages looking are one question to the prompter
_sound: dict[str, Any] = {"at": 0.0, "said": None, "asking": None}


async def sound() -> dict[str, Any] | None:
    """How loud the microphone of the PiPrompter on this computer is, in dB below the loudest it can take:
    {now, peak, clipping, open, missing, state}. None: no prompter here says. Asking keeps that microphone open for a few seconds."""
    if _sound["asking"] is None:
        if time.monotonic() - _sound["at"] < SOUND_KEPT:
            return _sound["said"]
        _sound["asking"] = asyncio.ensure_future(_ask_sound())
    return await asyncio.shield(_sound["asking"])


async def _ask_sound() -> dict[str, Any] | None:
    said = None
    try:
        port = _read(shared_folder() / "running" / "piprompter.json").get("port")
        if isinstance(port, int) and 0 < port < 65536:
            async with (aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as http,
                        http.get(f"http://127.0.0.1:{port}/level", allow_redirects=False) as r):
                said = await r.json(content_type=None) if r.status == 200 else None
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        said = None
    finally:
        _sound["asking"] = None
    if isinstance(said, dict) and all(isinstance(said.get(k), (int, float)) for k in ("now", "peak")):
        said = {"now": said["now"], "peak": said["peak"], **{k: said.get(k) is True for k in ("clipping", "open", "missing")},
                "state": str(said.get("state") or "")[:40]}
    else:
        said = None
    _sound.update(at=time.monotonic(), said=said)
    return said


async def listen() -> AsyncIterator[tuple[str, bytes]]:
    """The microphone of the PiPrompter on this computer, live: its rate and a piece of its bare sound (16-bit mono), again and
    again until it stops coming. Ends at once if no prompter here has it. Listening keeps that microphone open."""
    port = _read(shared_folder() / "running" / "piprompter.json").get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        return
    try:
        async with (aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=2, sock_read=10)) as http,
                    http.get(f"http://127.0.0.1:{port}/listen.pcm", allow_redirects=False) as r):
            rate = r.headers.get("X-Rate", "")
            if r.status != 200 or not re.fullmatch(r"\d{4,6}", rate):
                return
            async for piece in r.content.iter_any():
                yield rate, piece
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return


async def studio(show: bool = False) -> dict[str, Any]:
    """{port, open} of GORILLAGEAR Studio if it is running on this computer, or {}. ``open``: other devices may use it too.
    ``show``: also ask it to bring its own window forward, and say in ``shown`` whether it did."""
    port = _read(shared_folder() / "running" / "hub.json").get("port")
    if not isinstance(port, int) or not 0 < port < 65536:
        return {}
    at = f"http://127.0.0.1:{port}/api/"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4 if show else 2, sock_connect=1)) as http:
            async with http.get(at + "ping", allow_redirects=False) as r:
                said = await r.json(content_type=None)
            if not isinstance(said, dict) or said.get("id") != "hub":
                return {}
            found = {"port": port, "open": said.get("open") is True}
            if show:
                async with http.post(at + "window/show", json={}, allow_redirects=False) as r:
                    found["shown"] = r.status == 200
            return found
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return {}


async def film(project: str, part: str) -> bool:
    """Tells GORILLAGEAR Studio which part of its running order is filmed from now on. Whether it heard."""
    port = (await studio()).get("port")
    if not port:
        return False
    try:
        async with (aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6, sock_connect=1)) as http,
                    http.post(f"http://127.0.0.1:{port}/api/filming", json={"project": project, "part": part, "from": APP}, allow_redirects=False) as r):
            return r.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return False


async def use_here(force: bool) -> dict[str, Any] | None:
    """Asks GORILLAGEAR Studio for the cameras and lights to be used on this computer from now on. What it says: {ok}, with ask if a
    person has to say yes first, or {ok: False, error}. None: no Studio here that can do that."""
    port = (await studio()).get("port")
    if not port:
        return None
    try:
        async with (aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60, sock_connect=1)) as http,
                    http.post(f"http://127.0.0.1:{port}/api/setup/here", json={"force": force}, allow_redirects=False) as r):
            said = await r.json(content_type=None)
            if r.status in (404, 405) or not isinstance(said, dict):
                return None
            return {**said, "ok": r.status == 200}
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return {"ok": False, "error": "Studio didn't answer. Try again"}


WINDOWS = os.name == "nt"
LOCK_WAIT = 3.0      # seconds; the others hold it for a moment only
LOCK_TURN = 0.06     # seconds an app leaves a lock alone after letting it go: longer than the others wait between two tries
_let_go: dict[Path, float] = {}


@contextmanager
def locked(path: Path, wait: float | None = None) -> Iterator[None]:
    """Hold the suite's lock for one shared file while reading, changing or removing it. Every app does it the
    same way, or it does nothing: on ``<file>.lock``, with flock (not lockf, which doesn't see the others), and on
    Windows on the first byte. The lock ends with the program, and the .lock file stays: removing it would let
    two apps in at once. TimeoutError if another app keeps it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Saving again and again on a slow disk, it would take the lock straight back each time and the others never got it
    time.sleep(max(0.0, _let_go.get(path, 0.0) + LOCK_TURN - time.monotonic()))
    end = time.monotonic() + (LOCK_WAIT if wait is None else wait)
    with open(path.with_name(path.name + ".lock"), "a+b") as f:
        while True:
            try:
                if WINDOWS:
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise TimeoutError(f"another app keeps {path.name} locked") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            if WINDOWS:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            _let_go[path] = time.monotonic()


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict[str, Any]) -> None:
    """Under the file's lock. In one step too, so nobody reads half a file."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _change(path: Path, change: Callable[[], None]) -> None:
    """Make a change to one of the two files below under its lock. Being found by other apps is never worth failing over."""
    try:
        with locked(path):
            change()
    except OSError as exc:       # TimeoutError is one
        log.warning("couldn't change %s: %s", path, exc)


class Presence:
    """The two files of this copy of multicam. ``launch``: the program and arguments that open it, an
    empty list for a service that is always running, None for a copy that isn't installed (run from source)."""

    def __init__(self, launch: list[str] | None):
        self.launch = launch
        self.installed_file = shared_folder() / "apps" / f"{APP}.json"
        self.running_file = shared_folder() / "running" / f"{APP}.json"

    def installed(self) -> None:
        if self.launch is None:
            return

        def change():
            old = _read(self.installed_file)
            same = old.get("version") == __version__ and old.get("launch") == self.launch
            when = old.get("installed_at") if same else None
            _write(self.installed_file, {**manifest(), "launch": self.launch,
                                         "installed_at": when or datetime.now().astimezone().isoformat(timespec="seconds")})
        _change(self.installed_file, change)

    def running(self, port: int) -> None:
        self.installed()
        _change(self.running_file, lambda: _write(self.running_file, {"port": port, "pid": os.getpid()}))

    def closed(self) -> None:
        def change():
            if _read(self.running_file).get("pid") == os.getpid():
                self.running_file.unlink(missing_ok=True)
        _change(self.running_file, change)

    def uninstalled(self) -> None:
        """This copy is being removed. Another copy's entry stays."""
        def change():
            if _read(self.installed_file).get("launch") == self.launch:
                self.installed_file.unlink(missing_ok=True)
        _change(self.installed_file, change)

    def close_on_stop(self) -> None:
        """A service is stopped with SIGTERM, which ends Python at once: remove the file first."""
        if sys.platform == "win32":
            return

        def stop(number, _frame):
            self.closed()
            signal.signal(number, signal.SIG_DFL)
            os.kill(os.getpid(), number)
        signal.signal(signal.SIGTERM, stop)


def this_copy() -> Presence | None:
    """None for a second copy beside the real one (MULTICAM_INSTANCE), unless it has a folder of its own."""
    if os.environ.get("MULTICAM_INSTANCE") and not os.environ.get("GORILLAGEAR_STUDIO_DIR"):
        return None
    if getattr(sys, "frozen", False):
        return Presence([sys.executable])
    if sys.platform.startswith("linux") and os.environ.get("INVOCATION_ID"):    # started by systemd
        return Presence([])
    return Presence(None)
