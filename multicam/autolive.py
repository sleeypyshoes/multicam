"""Auto, for live switching: chooses which camera is live by itself, in the style of AnySync's automatic cut.

One camera is the main one (the first, unless another is chosen): it is held longest, and most other shots go back
to it. Which other one comes next goes by how often each should be used; when they are all to be used rarely, the main camera often stays for another while. Swing says how human all of this is: at 0 it is as
regular as a machine, at 100 very loose. The PiPrompter hears who is speaking and says so (``heard``); a cut then waits for a pause between
sentences. With nobody listening it goes by time alone.

With a microphone for each person (a podcast) whoever listens also says whose camera to be on, and Auto then follows whoever is talking,
with the wide camera now and then in a long answer (_follow).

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
from collections import deque
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .switcher import Switcher

log = logging.getLogger(__name__)

SOURCE = "auto"
SCRIPT = "script"       # a mark in the prompter's script: Auto goes on from it as from its own cuts
# These, and how a camera is drawn (_next), are the same in AnySync's autocut.js: change both.
# How quickly it cuts: the usual length of the main camera's shots and of the others' in seconds, and the shortest
PACES = {"calm": (15.0, 9.0, 6.0), "normal": (10.0, 7.0, 5.0), "quick": (6.5, 4.0, 3.0)}
PACE = "normal"
# Swing, from 0 (a machine) to 100 (very loose). Each of these is for 100, and goes down evenly to nothing at 0
SWING = 50
SPREAD = 0.84           # how much a shot's length varies
LONG_HOLD = 0.16        # how often the main camera is held twice as long
PASS_OVER = 0.5         # how often the end of a sentence is let go by, though it is time to cut
LINGER = 0.5            # up to so many seconds later than the end of a sentence was noticed
LONGEST = 3.0           # times as long as usual: no shot is meant to be longer
# How often a camera is used. Together they are the chance that the main camera is left when its shot is over (1 or more: always)
OFTEN = {"never": 0.0, "rarely": 0.15, "sometimes": 1.0, "often": 3.0}
USUAL = "sometimes"
MAIN_WEIGHT = 3.0       # of going back to the main camera, beside the others' own
OFTEN_LONGER = 1.5      # a camera to be used often is also held longer
PAUSE = 0.7             # nobody speaking for this long is the end of a sentence
SHORT_PAUSE = 0.35      # enough once a shot has run twice as long as wanted
LATEST = 4.0            # times as long as wanted: then it cuts without a pause, as somebody may never stop for breath
LISTENED = 10.0         # what was heard counts for this long. Whoever listens says it again before then
SOONEST = 1.5           # following whoever talks: no shot is shorter, however quickly they answer each other
STAYS = 3.0             # times the main camera's usual shot that one person talks before the wide camera is shown
ASIDE = 4.0             # and for how long it is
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
        self._want = PACES[PACE][0]
        self._shots: deque[str] = deque(maxlen=8)       # the cameras of the last shots
        self._due: dict[str, float] = {}        # how far behind each camera is with its turns
        self._seen_pause: float | None = None   # the pause that was looked at last (when it began)
        self._cut_at: float | None = None       # the moment in it to cut at; None: it is let go by
        self._speaking: bool | None = None
        self._quiet_since = 0.0
        self._heard_at = -math.inf
        self._talks: str | None = None          # the camera of whoever is talking, when that is known
        self._wide: str | None = None           # and the one that shows everybody
        self._stay = 0.0                        # how long this shot of one person lasts before the wide one
        self._gone_since: float | None = None
        self._theirs_until = -math.inf          # a person's cut stays until then

    @staticmethod
    def _now() -> float:
        return time.monotonic()

    @property
    def on(self) -> bool:
        return self.s.on and bool(self.s._cfg.get("auto"))

    # ----- how it chooses, kept with the config ------------------------------------------
    @property
    def pace(self) -> str:
        pace = self.s._cfg.get("auto_pace")
        return pace if isinstance(pace, str) and pace in PACES else PACE

    @property
    def swing(self) -> float:
        """From 0 to 1."""
        v = self.s._cfg.get("auto_swing")
        return (v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100 else SWING) / 100

    def main(self):
        """The main camera: the first one when none was chosen, or that one is gone or off."""
        cams = self.s.cameras
        return next((c for c in cams if c.id == self.s._cfg.get("auto_main")), cams[0] if cams else None)

    def often(self, cam) -> str:
        kept = self.s._cfg.get("auto_often")
        word = kept.get(cam.id) if isinstance(kept, dict) else None
        return word if isinstance(word, str) and word in OFTEN else USUAL

    def settings(self) -> dict[str, Any]:
        main = self.main()
        return {"main": main.id if main else None, "pace": self.pace, "swing": round(self.swing * 100),
                "often": {c.id: self.often(c) for c in self.s.cameras if c is not main}}

    def change(self, main: str | None = None, often: dict[str, str] | None = None, pace: str | None = None,
               swing: float | None = None) -> None:
        """Which camera is the main one, how often others are used ({camera id: a word in OFTEN}), how quickly it cuts and its swing.
        ValueError when one of them isn't right; nothing is changed then."""
        ids = {c.id for c in self.s.m.cameras}
        if main is not None and (not isinstance(main, str) or main not in ids):
            raise ValueError("auto_main: no such camera")
        if pace is not None and (not isinstance(pace, str) or pace not in PACES):
            raise ValueError(f"auto_pace can be {', '.join(PACES)}")
        if often is not None and (not isinstance(often, dict) or any(k not in ids or not isinstance(v, str) or v not in OFTEN for k, v in often.items())):
            raise ValueError(f"auto_often is a camera's id with one of {', '.join(OFTEN)}")
        if swing is not None and (isinstance(swing, bool) or not isinstance(swing, (int, float)) or not 0 <= swing <= 100):
            raise ValueError("auto_swing is a number from 0 to 100")
        if swing is not None:
            self.s._cfg["auto_swing"] = round(swing)
        if main is not None:
            self.s._cfg["auto_main"] = main
        if pace is not None and pace != self.pace:
            old = PACES[self.pace]
            self.s._cfg["auto_pace"] = pace
            if self._want < HELD:       # the shot that is on goes by it too, but a person's stays as long as it was going to
                self._want *= PACES[pace][0] / old[0]
        if often:
            kept = self.s._cfg.get("auto_often")
            self.s._cfg["auto_often"] = {k: v for k, v in {**(kept if isinstance(kept, dict) else {}), **often}.items() if k in ids}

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
        self._since, self._gone_since = self._now(), None
        live = self.s.live()
        if live and (not self._shots or self._shots[-1] != live.id):
            self._shots.append(live.id)
        self._seen_pause = self._cut_at = None
        self._want = self._length(live)
        self._stay = STAYS * PACES[self.pace][0] * max(0.5, min(2.0, math.exp(SPREAD * self.swing * self.rand.gauss(0, 1))))
        if source not in (SOURCE, SCRIPT, "kit", "camera_off"):
            self._want = max(HELD, self._want)
            self._theirs_until = self._since + HELD

    def marked(self, cam) -> str:
        """The script has a mark for this camera here, or for Auto itself (None). "cut": do it. Else why not: Auto is "off", a person
        chose the live one a moment ago ("held"), or it has no picture for the edit now or turns round ("not_now")."""
        if not self.on:
            return "off"
        if self._now() < self._theirs_until:
            return "held"
        if cam is None:
            self._want = 0.0                    # at the next good moment
            return "auto"
        return "cut" if cam is self.s.live() or cam in self._choices() else "not_now"

    def _length(self, cam) -> float:
        main, other, shortest = PACES[self.pace]
        usual = main if cam is None or cam is self.main() else other * (OFTEN_LONGER if self.often(cam) == "often" else 1)
        long = 2 if usual == main and self.rand.random() < LONG_HOLD * self.swing else 1
        return max(shortest, min(LONGEST, long * math.exp(SPREAD * self.swing * self.rand.gauss(0, 1))) * usual)

    def heard(self, speaking: bool, quiet_for: float = 0.0, camera: str | None = None, wide: str | None = None) -> None:
        """Whether somebody is speaking, from whoever listens (the PiPrompter), and if not, for how many seconds nobody has.
        ``camera``: the one to be on for whoever is talking, or talked last. ``wide``: the one that shows everybody."""
        self._talks, self._wide = camera, wide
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
        ahead = (self.s.countdown_seconds if self.s.countdown else 0.0) + PACES[self.pace][2]
        turning = self.turning_within(ahead) if self.turning_within else set()
        return [c for c in self.s.cameras if c.state.connected and (c.state.recording or not recording) and c.id not in turning]

    def _next(self, live, must: bool = False) -> Any:
        """The camera to cut to: drawn by how often each should be used. None: there is no other, or the main one stays on.
        ``must``: the live one has no picture, so it is left whatever happens."""
        good, main = [c for c in self._choices() if c is not live], self.main()
        weights = {c.id: MAIN_WEIGHT if c is main else OFTEN[self.often(c)] for c in good}
        good_ones = [c for c in good if weights[c.id]]
        if not good_ones:
            return good[0] if good and must else None
        total = sum(weights.values())
        by_turns = self.rand.random() >= self.swing         # or else drawn
        if live is main and not must:
            self._due[main.id] = self._due.get(main.id, 0.0) + total        # how much it is due to be left
            if (self._due[main.id] < 1 - 1e-9) if by_turns else (self.rand.random() >= total):
                return None
            self._due[main.id] = 0.0
        if by_turns and live is not main and main in good_ones:
            return main
        fresh = [c for c in good_ones if not self._again(c)] if self.swing else []
        if 4 * sum(weights[c.id] for c in fresh) >= sum(weights[c.id] for c in good_ones):     # not to use one much more than it should be
            good_ones = fresh
        others = [c for c in good_ones if c is not main]
        if by_turns and others:         # the one that is furthest behind
            total = sum(weights[c.id] for c in others)
            for c in others:
                self._due[c.id] = self._due.get(c.id, 0.0) + weights[c.id] / total
            pick = max(others, key=lambda c: self._due[c.id])
            self._due[pick.id] -= 1
            return pick
        return self.rand.choices(good_ones, [weights[c.id] for c in good_ones])[0]

    def _again(self, cam) -> bool:
        """Whether this one would make the last shots a pattern: the same two cameras three times over, or the same four twice.
        Also with the main camera after it, as that is what mostly follows."""
        shots, main = [*self._shots, cam.id], self.main()
        ways = [shots] if cam is main else [shots, [*shots, main.id]]
        return any(len(w) >= n * times and w[-n * times:] == w[-n:] * times for w in ways for n, times in ((2, 3), (4, 2)))

    def _lands(self, now: float, pause: float, ran: float) -> bool:
        """Whether to cut now, with somebody listening: at the end of a sentence, or a little after it, but not of every one."""
        if self._cut_at is not None:            # they may have gone on speaking: it is still only a moment later
            return now >= self._cut_at
        if pause < (SHORT_PAUSE if ran >= 2 * self._want else PAUSE) or self._seen_pause == self._quiet_since:
            return False
        self._seen_pause = self._quiet_since
        if ran >= 2 * self._want or self.rand.random() >= PASS_OVER * self.swing:
            self._cut_at = now + LINGER * self.swing * self.rand.random()
        return self._cut_at is not None and now >= self._cut_at

    def _follow(self, live, now: float, ran: float) -> bool:
        """The camera of whoever is talking, if that is known. False: Auto chooses as it does without."""
        if self._talks is None or now - self._heard_at > LISTENED:
            return False
        good = self._choices()
        talks, wide = (next((c for c in self.s.cameras if c.id == which), None) for which in (self._talks, self._wide))
        if talks is None or (talks is not live and talks not in good):
            return False
        if now < self._theirs_until:
            return True
        if talks is live:
            if ran >= self._stay and wide in good and wide is not live and self.often(wide) != "never":
                self.s.cut(wide.id, source=SOURCE)
        elif ran >= (ASIDE if live is wide else SOONEST):
            self.s.cut(talks.id, source=SOURCE)
        return True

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
            if self._follow(live, now, ran):
                return
            if ran < self._want:
                return
            if pause is not None and ran < LATEST * self._want and not self._lands(now, pause, ran):
                return
            countdown = None
        else:                       # there is nothing to see: no pause and no countdown to wait for
            self._gone_since = self._gone_since or now
            if now - self._gone_since < LOST:
                return
            countdown = False
        other = self._next(live, must=countdown is False)
        if other is None and countdown is None:     # it stays, for as long as another shot
            self._want, self._seen_pause, self._cut_at = ran + self._length(live), None, None
        elif other:
            self.s.cut(other.id, countdown=countdown, source=SOURCE)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            try:
                self.step()
            except Exception:       # noqa: BLE001 - one bad moment must not end the show's switching
                log.exception("auto: couldn't choose a camera")
