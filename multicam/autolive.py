"""Auto, for live switching: chooses which camera is live by itself, in the style of AnySync's automatic cut.

The first camera is the main one: it is held longest, and every other shot goes back to it. The others take
turns. The PiPrompter hears who is speaking and says so (``heard``); a cut then waits for a pause between
sentences. With nobody listening it goes by time alone.

A person always wins: a cut somebody else makes stays for at least HELD seconds before Auto goes on from it.
During a recording only cameras that are recording are chosen, as the edit has no picture of the others, and
never one that turns round on its slider or gimbal just now or in the next few seconds.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .switcher import Switcher

log = logging.getLogger(__name__)

SOURCE = "auto"
# As in AnySync's autocut.js: the usual length of a shot in seconds, how much that varies, and the shortest
MAIN_SHOT, OTHER_SHOT, SPREAD, SHORTEST = 9.5, 5.0, 0.42, 3.0
PAUSE = 0.7             # nobody speaking for this long is the end of a sentence
SHORT_PAUSE = 0.35      # enough once a shot has run twice as long as wanted
LATEST = 4.0            # times as long as wanted: then it cuts without a pause, as somebody may never stop for breath
LISTENED = 10.0         # what was heard counts for this long. Whoever listens says it again before then
HELD = 15.0             # a person's cut stays at least this long
LOST = 1.0              # the live camera has been gone for this long: cut to one that is there
TICK = 0.1


class Auto:
    def __init__(self, switcher: "Switcher", rand: random.Random | None = None):
        self.s = switcher
        self.rand = rand or random.Random()
        self.turning_within: Any = None         # (seconds) -> the ids of cameras that turn round by then (kit/moves.py)
        self._task: asyncio.Task | None = None
        self._since = self._now()               # when the live camera became live
        self._want = MAIN_SHOT
        self._last_other = ""                   # the last one that isn't the main camera, for taking turns
        self._speaking: bool | None = None
        self._quiet_since = 0.0
        self._heard_at = -math.inf
        self._gone_since: float | None = None

    @staticmethod
    def _now() -> float:
        return time.monotonic()

    @property
    def on(self) -> bool:
        return self.s.on and bool(self.s._cfg.get("auto"))

    def check(self) -> None:
        """Starts or stops choosing, after live switching or Auto was turned on or off."""
        if self.on and (self._task is None or self._task.done()):
            self._began(SOURCE)
            self._task = asyncio.get_running_loop().create_task(self._run(), name="auto-live")
        elif not self.on:
            self.stop()

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    def cut_made(self, source: str) -> None:
        self._began(source)

    def _began(self, source: str) -> None:
        """A shot begins: how long should it be?"""
        cams, live = self.s.cameras, self.s.live()
        main = not cams or live is cams[0]
        if live and not main:
            self._last_other = live.id
        self._since, self._gone_since = self._now(), None
        self._want = max(SHORTEST, (MAIN_SHOT if main else OTHER_SHOT) * math.exp(SPREAD * self.rand.gauss(0, 1)))
        if source not in (SOURCE, "kit", "camera_off"):
            self._want = max(HELD, self._want)

    def heard(self, speaking: bool, quiet_for: float = 0.0) -> None:
        """Whether somebody is speaking, from whoever listens (the PiPrompter), and if not, for how many seconds nobody has."""
        now = self._now()
        if speaking:
            self._speaking = True
        elif self._speaking is not False or now - self._heard_at > LISTENED:
            self._speaking, self._quiet_since = False, now - quiet_for
        self._heard_at = now

    def _pause(self) -> float | None:
        """For how long nobody has spoken: 0 while somebody does, None when nobody listens."""
        if self._now() - self._heard_at > LISTENED:
            return None
        return 0.0 if self._speaking else self._now() - self._quiet_since

    def _choices(self) -> list:
        """The cameras that could be live now."""
        recording = any(c.state.recording for c in self.s.cameras)
        ahead = (self.s.countdown_seconds if self.s.countdown else 0.0) + SHORTEST
        turning = self.turning_within(ahead) if self.turning_within else set()
        return [c for c in self.s.cameras if c.state.connected and (c.state.recording or not recording) and c.id not in turning]

    def _next(self, live) -> Any:
        """Back to the main camera, or the next of the others in turn. None: there is no other."""
        cams = self.s.cameras
        good = [c for c in self._choices() if c is not live]
        if live is not cams[0] and cams[0] in good:
            return cams[0]
        ids = [c.id for c in cams]
        last = ids.index(self._last_other) if self._last_other in ids else 0
        turn = [c for c in (cams[(last + 1 + k) % len(cams)] for k in range(len(cams))) if c is not cams[0] and c in good]
        return turn[0] if turn else None

    def step(self) -> None:
        """Cut now, if it is time to."""
        live = self.s.live()
        if not self.on or self.s.pending or live is None:
            return
        now = self._now()
        recording = any(c.state.recording for c in self.s.cameras)
        if live.state.connected and (live.state.recording or not recording):
            self._gone_since = None
            ran, pause = now - self._since, self._pause()
            if ran < self._want:
                return
            if pause is not None and ran < LATEST * self._want and pause < (SHORT_PAUSE if ran >= 2 * self._want else PAUSE):
                return
            countdown = None
        else:                       # there is nothing to see: no pause and no countdown to wait for
            self._gone_since = self._gone_since or now
            if now - self._gone_since < LOST:
                return
            countdown = False
        other = self._next(live)
        if other:
            self.s.cut(other.id, countdown=countdown, source=SOURCE)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            try:
                self.step()
            except Exception:       # noqa: BLE001 - one bad moment must not end the show's switching
                log.exception("auto: couldn't choose a camera")
