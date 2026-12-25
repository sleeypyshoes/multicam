"""Is the camera recording? What it says itself, what it was told, and what can't be known.

``state.recording`` is what other programs act on. ``state.recording_unsure`` says that it can't be relied on, and why:

* ``"lost"``: the camera was recording when it dropped out. It goes on recording, or its battery is empty, or someone stopped
  it: nobody can tell until it is back.
* ``"limit"``: it stops by itself at a time limit (the A7 III, about 29 minutes) that has passed, and it doesn't say whether it has.

An unsure camera counts as recording for ``HOLD`` seconds. After that ``recording`` is False, so nothing waits for ever, and
``recording_unsure`` stays until the camera says how it is, it is told to stop, or a person says it has stopped.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

HOLD = 600.0             # seconds an unsure camera still counts as recording
LIMITS = ((re.compile(r"ILCE-7M3\b|A7 ?III\b"), 29 * 60.0),)      # cameras that stop by themselves: model -> seconds
PAST_LIMIT = 30.0        # seconds past the limit before a camera that can't say is taken to have perhaps stopped
SOON = 120.0             # seconds before the limit that everyone is told
LOST_TOLD = 10.0         # seconds a camera is out of touch before everyone is told: most are back sooner
ASKED = 20.0             # seconds after a stop was asked for in which the camera stopping is no surprise
SETTLE = 2.0             # seconds a surprising stop has to last, so that a passing answer raises no alarm
START_SETTLE = 8.0       # ... just after a start
STOP_DUE = 1800.0        # seconds an absent camera is still told to stop when it is back


def limit_of(model: str | None) -> float | None:
    return next((seconds for pattern, seconds in LIMITS if model and pattern.search(model)), None)


class Rolling:
    def __init__(self, state: Any, clock: Callable[[], float] = time.monotonic):
        self.state, self.clock = state, clock
        self.known = True              # the camera itself reports it. False: only what it was told is known
        self.unsure_at = 0.0
        self.stop_due = False          # Stop all was pressed while it was away
        self._due_at = 0.0
        self._idle = False             # it said that it wasn't recording, so its next start is seen
        self._asked: dict[bool, float] = {}       # start / stop -> when last asked for
        self._stopped_at: float | None = None     # stopped, and nobody asked: told once it has lasted
        self._away = False
        self._told: set[str] = set()

    # ----- what happens -----------------------------------------------------------------
    def asked(self, on: bool) -> None:
        self._asked[on] = self.clock()

    def since_asked(self, on: bool) -> float:
        return self.clock() - self._asked[on] if on in self._asked else float("inf")

    def _began(self, since: float | None) -> None:
        self.state.recording_since = since
        self._told.clear()
        self._stopped_at = None

    def said(self, on: bool) -> bool:
        """The camera itself says so. True if that is news."""
        s, now = self.state, self.clock()
        was, unsure = bool(s.recording or s.recording_unsure), s.recording_unsure
        if on == s.recording and not unsure:
            self._idle = not on
            return False
        s.recording, s.recording_unsure = on, None
        if on:
            limit = self.limit()
            if not was:
                self._began(now if self._idle or self.since_asked(True) < ASKED else None)
            elif limit and s.recording_since is not None and now - s.recording_since > limit + PAST_LIMIT:
                s.recording_since = None        # a new clip, begun while nobody could see it
        else:
            s.recording_since = None
            asked = self.since_asked(False) <= min(ASKED, self.since_asked(True))
            if was and not asked and not self.stop_due:
                self._stopped_at, self._away = now, unsure == "lost"
        self._idle = not on
        return True

    def told(self, on: bool) -> None:
        """It carried out a command."""
        s = self.state
        if on and (not s.recording or s.recording_unsure):
            self._began(self.clock())
        if not on:
            s.recording_since = None
            self._stopped_at = None
        s.recording, s.recording_unsure = on, None
        self._idle = not on

    def lost(self) -> None:
        """The connection is gone."""
        self._idle = False
        if self.state.recording and self.state.recording_unsure != "lost":
            if not self.state.recording_unsure:
                self.unsure_at = self.clock()
            self.state.recording_unsure = "lost"

    def let_go(self) -> None:
        """Multicam stops looking at it (turned off, set up again): nothing here waits for it, but it may still be recording."""
        self.lost()
        self.state.recording = False
        self.state.recording_since = None
        self.stop_due = False
        self._stopped_at = None

    def restore(self) -> None:
        """It was recording, or perhaps, when multicam was last closed."""
        self.state.recording, self.state.recording_unsure, self.unsure_at = True, "lost", self.clock()

    def settled(self) -> None:
        """A person says that it has stopped."""
        self.told(False)
        self.stop_due = False

    def stop_when_back(self) -> None:
        self.stop_due, self._due_at = True, self.clock()

    # ----- as time passes ------------------------------------------------------------------
    def limit(self) -> float | None:
        return limit_of(self.state.model)

    def check(self) -> tuple[bool, list[str]]:
        """Called every few seconds: (did the state change, what everyone should be told: see ``TEXTS`` in manager.py)."""
        s, now, changed, tell = self.state, self.clock(), False, []
        limit, since = self.limit(), s.recording_since
        if s.recording and not s.recording_unsure and limit and since is not None:
            ran = now - since
            if limit - SOON <= ran < limit and "soon" not in self._told:
                self._told.add("soon")
                tell.append("soon")
            if ran >= limit + PAST_LIMIT and not self.known:
                s.recording_unsure, self.unsure_at, changed = "limit", now, True
                tell.append("limit")
        if s.recording_unsure == "lost" and s.recording and now - self.unsure_at >= LOST_TOLD and "lost" not in self._told:
            self._told.add("lost")
            tell.append("lost")
        if not s.recording_unsure:
            self._told.discard("lost")
        if s.recording and s.recording_unsure and now - self.unsure_at >= HOLD:
            s.recording, changed = False, True
        if self._stopped_at is not None and not s.recording and now - self._stopped_at >= SETTLE and self.since_asked(True) >= START_SETTLE:
            self._stopped_at = None
            tell.append("stopped_away" if self._away else "stopped")
        if self.stop_due and now - self._due_at >= STOP_DUE:
            self.stop_due, changed = False, True
        return changed, tell
