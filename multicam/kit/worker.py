"""One device: the program that runs its plug-in closed off, and what passes between that and the link to the device.

The program (Studio's, with --kit-run) reads and writes one JSON object to a line. Its messages say what the plug-in's code wants, and
that code can be anybody's: every one is checked here, and one that isn't right is left out.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import math
import os
import re
import subprocess
import time
from typing import Any, Callable

from .link import LINKS, MOST, Link
from .plugins import KEY, KitError, Plugin

log = logging.getLogger(__name__)

READY = 30.0           # seconds a plug-in has to get its device ready
DONE = 10.0            # ... to do what a person asked
HELD = 1.2             # seconds a button counts as held after a screen last said so: a phone that drops out must not leave a slider running
LAST_WORDS = 1.0       # ... to tidy up before its program is ended
ASKING = 60            # things asked of a device at once
LINE = 9 << 20
STOPPED = "The plug-in stopped working"
TYPES = ("switch", "range", "choice", "button", "hold", "text")


def words(value: Any, most: int = 200) -> str:
    return " ".join(value.split())[:most] if isinstance(value, str) else ""


def number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def plain(value: Any) -> bool:
    return isinstance(value, bool) or number(value) or (isinstance(value, str) and len(value) <= 200)


def control(c: Any) -> dict[str, Any]:
    """A control as the page gets it. ValueError, KeyError or TypeError for one that isn't right."""
    if not KEY.fullmatch(c["key"]) or c["type"] not in TYPES or not words(c["label"]):
        raise ValueError("a control")
    out = {"key": c["key"], "type": c["type"], "label": words(c["label"], 60), "main": c.get("main") is True}
    if out["type"] == "range":
        out.update(min=c["min"], max=c["max"], step=c.get("step", 1), unit=words(c.get("unit"), 8))
        if not all(number(out[k]) for k in ("min", "max", "step")) or out["min"] >= out["max"] or out["step"] <= 0:
            raise ValueError("a range")
    if out["type"] == "choice":
        out["options"] = [str(o)[:60] for o in c["options"][:200]]
    return out


def axis(a: Any) -> dict[str, Any]:
    """One way that something can move."""
    out = {"key": a["key"], "label": words(a["label"], 40), "min": a["min"], "max": a["max"], "fastest": a["fastest"], "unit": words(a.get("unit"), 8)}
    if not KEY.fullmatch(out["key"]) or not out["label"] or not all(number(out[k]) for k in ("min", "max", "fastest")) or out["min"] >= out["max"] \
            or out["fastest"] <= 0:
        raise ValueError("an axis")
    return out


def wanted(c: dict[str, Any], value: Any) -> Any:
    """What a person set this control to, as the plug-in gets it."""
    kind = c["type"]
    if kind == "range" and number(value):
        return min(c["max"], max(c["min"], value))
    if kind in ("switch", "hold") and isinstance(value, bool):
        return value
    if kind == "choice" and value in c["options"]:
        return value
    if kind == "button":
        return True
    raise KitError(f"{c['label']} can't be set to that")


class Worker:
    """``changed()`` after anything it shows has changed, ``keep(value)`` when the plug-in wants something remembered."""

    def __init__(self, plugin: Plugin, options: dict[str, Any], kept: Any, runner: list[str], changed: Callable[[], None],
                 keep: Callable[[Any], None], pretend: bool = False, here_too: bool = False) -> None:
        self.plugin, self.options, self.kept, self.runner, self.changed, self.keep = plugin, options, kept, runner, changed, keep
        self.pretend = pretend
        self.ready = False
        self.note = ""
        self.off = ""                         # why it can't move now, such as motors that are off
        self.rest = False
        self.path: dict[str, Any] = {}        # how far it is with a move that it plays by itself: {state, leg, part, at}
        self.can: list[str] = []
        self.controls: list[dict[str, Any]] = []
        self.values: dict[str, Any] = {}
        self.axes: list[dict[str, Any]] = []      # of something that moves, and where it is on each
        self.at: dict[str, float] = {}
        self.recording: bool | None = None        # None: it never said
        self.battery: int | None = None
        self.picture: dict[str, Any] | None = None
        self.link: Link = Link(plugin, "", self._heard, self._lost) if pretend else LINKS[plugin.how](
            plugin, str(options.get("address") or ""), self._heard, self._lost, here_too)
        self._proc: asyncio.subprocess.Process | None = None
        self._over: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._doing: dict[int, asyncio.Future[None]] = {}
        self._asked = 0
        self._tasks: set[asyncio.Task] = set()
        self._holding: dict[str, asyncio.TimerHandle] = {}
        self._early: list[tuple[str, bytes]] | None = []      # what the device said before the plug-in could listen

    # ----- its whole life -------------------------------------------------------------
    async def run(self) -> None:
        """Reaches the device, and goes on until it is lost: always ends with a KitError that says why."""
        code = await asyncio.to_thread(self.plugin.code)
        try:
            await self.link.open()
            await self._start(code)
            try:
                await asyncio.wait_for(asyncio.shield(self._ready), READY)
            except asyncio.TimeoutError:
                raise KitError("The plug-in didn't get the device ready") from None
            raise KitError(await self._over)
        finally:
            try:
                await self._end()
            finally:
                self.ready = False

    async def _start(self, code: str) -> None:
        self._ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._ready.add_done_callback(lambda f: f.cancelled() or f.exception())
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.runner, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=LINE,
                env={k: v for k, v in os.environ.items() if k.upper() == "SYSTEMROOT"},      # nothing else of this computer is its business
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise KitError(f"The plug-in can't be started ({exc.strerror or exc})") from exc
        self._keep_task(self._listen())
        self._tell({"code": code})
        self._tell({"do": "connect", "pretend": self.pretend, "kept": self.kept if self.kept is not None else {},
                    "options": {f["key"]: self.options.get(f["key"], "") for f in self.plugin.fields}})
        early, self._early = self._early or [], None
        for char, data in early:
            self._heard(char, data)

    async def _end(self) -> None:
        for timer in self._holding.values():
            timer.cancel()
        proc = self._proc
        if proc and proc.returncode is None:
            if not self._over.done():
                try:        # the way back for what it began: a slider that moves, a camera that would stay locked
                    if self.ready and "stop" in self.can and self.plugin.device != "camera":
                        await self.do("stop", LAST_WORDS)
                    self.ready = False      # from here on nothing else is asked of it, however long it takes to end
                    await self.do("bye", LAST_WORDS)
                except KitError:
                    pass
            self.ready = False
            assert proc.stdin
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), LAST_WORDS)
            except asyncio.TimeoutError:
                self._kill()
                await proc.wait()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.link.close()

    def _kill(self) -> None:
        if self._proc and self._proc.returncode is None:
            try:
                self._proc.kill()
            except ProcessLookupError:
                pass

    def _keep_task(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _lost(self, why: str) -> None:
        why = words(why) or STOPPED
        for waiting in self._doing.values():
            if not waiting.done():
                waiting.set_exception(KitError(why))
        if not self._over.done():
            self._over.set_result(why)
            self.ready = False      # before its program has ended, which can take a while
        ready = getattr(self, "_ready", None)
        if ready and not ready.done():
            ready.set_exception(KitError(why))

    # ----- to the program -----------------------------------------------------------------
    def _tell(self, message: dict[str, Any]) -> None:
        if self._proc and self._proc.stdin and not self._proc.stdin.is_closing():
            self._proc.stdin.write(json.dumps(message).encode() + b"\n")

    def _heard(self, char: str, data: bytes) -> None:
        if self._early is not None:
            if len(self._early) < 50:
                self._early.append((char, data))
            return
        if self._proc and self._proc.stdin and self._proc.stdin.transport.get_write_buffer_size() > 4 * MOST:
            return        # it doesn't keep up: what comes too fast is left out, rather than kept without end
        self._tell({"do": "data", "char": char, "body": base64.b64encode(data[:MOST]).decode()})

    async def do(self, what: str, wait: float = DONE, **more: Any) -> None:
        """set, move, light, record, stop or bye. Returns once the plug-in says it is done, KitError if it can't."""
        if not self._proc or self._over.done() or (what != "bye" and not self.ready):
            raise KitError("Not connected")
        if what != "bye" and what not in self.can:
            raise KitError("This plug-in can't do that")
        if what in ("put", "run", "move", "stop"):
            self.path = {}
        self._asked += 1
        number, done = self._asked, asyncio.get_running_loop().create_future()
        self._doing[number] = done
        self._tell({"do": what, "id": number, **more})
        try:
            await asyncio.wait_for(done, wait)
        except asyncio.TimeoutError:
            if what not in ("bye", "stop") or wait >= DONE:
                self._lost("The plug-in didn't answer, so it is started again")
            raise KitError("The plug-in didn't answer") from None
        finally:
            del self._doing[number]

    async def set(self, key: Any, value: Any) -> Any:
        """Returns what it was set to, within the control's range."""
        c = next((c for c in self.controls if c["key"] == key and c["type"] != "text"), None)
        if c is None:
            raise KitError("There is no such control any more")
        value = wanted(c, value)
        if c["type"] == "hold":
            if timer := self._holding.pop(key, None):
                timer.cancel()
            if value:
                self._holding[key] = asyncio.get_running_loop().call_later(HELD, lambda: self._keep_task(self._let_go(key)))
                if timer:
                    return value      # still held: the plug-in knows
            elif not timer:
                return value          # it was let go of already
        await self.do("set", key=key, value=value)
        return value

    async def _let_go(self, key: str) -> None:
        self._holding.pop(key, None)
        log.info("kit %s: %s let go of, as no screen says it is held", self.plugin.id, key)
        try:
            await self.do("set", key=key, value=False)
        except KitError as exc:
            log.warning("kit %s: letting go of %s: %s", self.plugin.id, key, exc)

    # ----- from the program ---------------------------------------------------------------
    async def _listen(self) -> None:
        assert self._proc and self._proc.stdout
        why = STOPPED
        try:
            while line := await self._proc.stdout.readline():
                try:
                    m = json.loads(line)
                    if m["say"] in ("failed", "lost"):
                        why = words(m.get("error")) or STOPPED
                        break
                    self._said(m["say"], m)
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
                    log.info("kit %s sent something that isn't right (%r)", self.plugin.id, exc)
        except ValueError:
            why = "The plug-in sent more than fits"
        self._lost(why)

    def _said(self, say: str, m: dict[str, Any]) -> None:
        if say == "ask":
            self._ask(m)
            return
        if say == "done":
            done = self._doing.get(m["id"])
            if done and not done.done():
                if m.get("error"):
                    done.set_exception(KitError(words(m["error"])))
                else:
                    done.set_result(None)
            return
        if say == "log":
            log.info("kit %s: %s", self.plugin.id, words(m.get("text"), 500))
            return
        if say == "keep":
            if len(json.dumps(m["value"])) <= 20000:
                self.kept = m["value"]
                self.keep(m["value"])
            return
        if say == "can":
            self.can = [c for c in ("set", "move", "stop", "mark", "put", "run", "light", "record") if c in m["can"]]
        elif say == "ready":
            self.ready = True
            if not self._ready.done():
                self._ready.set_result(None)
        elif say == "controls":
            controls = [control(c) for c in m["controls"][:40]]
            if len({c["key"] for c in controls}) != len(controls):
                raise ValueError("two controls with one key")
            self.controls = controls
            self.values.update({c["key"]: c["value"] for c in m["controls"][:40] if plain(c.get("value"))})
        elif say == "values":
            values = {k: v for k, v in m["values"].items() if KEY.fullmatch(k) and plain(v)}
            if len(self.values | values) <= 200:
                self.values.update(values)
        elif say == "axes":
            axes = [axis(a) for a in m["axes"][:6]]
            if len({a["key"] for a in axes}) != len(axes):
                raise ValueError("two axes with one key")
            self.axes, self.at = axes, {}
        elif say == "at":
            self.at.update({a["key"]: float(m["at"][a["key"]]) for a in self.axes if number(m["at"].get(a["key"]))})
            self.rest = m.get("rest") is True      # it would like to stand still for a moment, to see where it really is
        elif say == "path":
            if m["state"] not in ("putting", "start", "ready", "running", "done") or m["state"] == "running" and not (isinstance(m["leg"], int) and number(m["part"])):
                raise ValueError("a path")
            self.path = {"state": m["state"], "leg": m.get("leg", 0), "back": m.get("back") is True, "part": min(1.0, max(0.0, m.get("part", 0))), "at": time.monotonic(),
                         "seconds": float(m.get("seconds", 0)), "putting": [int(m.get("putting", 0)), int(m.get("of", 0))]}
        elif say == "note":
            self.note = words(m.get("text"))
            self.off = self.note if m.get("off") is True else ""
        elif say == "recording":
            self.recording = m["on"] is True
        elif say == "battery":
            self.battery = min(100, max(0, int(m["percent"])))
        elif say == "picture":
            p = m["picture"]
            if p["kind"] not in ("mjpeg", "jpeg") or not isinstance(p["path"], str) or not number(p["fps"]):
                raise ValueError("a picture")
            self.picture = {"kind": p["kind"], "path": p["path"], "port": p.get("port") or 0, "headers": p.get("headers"),
                            "fps": min(30.0, max(0.2, p["fps"])), "at": time.monotonic()}
        else:
            raise ValueError(f"it says {say!r}")
        self.changed()

    def _ask(self, m: dict[str, Any]) -> None:
        number, what = m["id"], str(m["what"])
        if len(self._tasks) > ASKING:
            self._tell({"do": "answer", "id": number, "error": "Too many things are being asked of the device at once"})
            return
        self._keep_task(self._answer(number, what, m))

    async def _answer(self, number: Any, what: str, m: dict[str, Any]) -> None:
        try:
            body = base64.b64decode(m.get("body") or "", validate=True)
            if len(body) > MOST:
                raise KitError("That is more than 1 MB")
            answer = await self.link.ask(what, {**m, "body": body})
        except KitError as exc:
            self._tell({"do": "answer", "id": number, "error": str(exc)})
        except (binascii.Error, TypeError, ValueError, AttributeError) as exc:
            log.info("kit %s asked for something that isn't right (%r)", self.plugin.id, exc)
            self._tell({"do": "answer", "id": number, "error": "That can't be sent"})
        else:
            self._tell({"do": "answer", "id": number, **answer, "body": base64.b64encode(answer.get("body", b"")).decode()})


def as_text(value: Any) -> str:
    """A value the way a camera's settings show one."""
    if isinstance(value, bool):
        return "On" if value else "Off"
    return re.sub(r"\.0$", "", str(value))
