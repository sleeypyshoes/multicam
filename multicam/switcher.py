"""The live switcher: which camera is "live" (the one the presenter should look at), for a
pre-recorded show cut as it is recorded.

Nothing is mixed: a cut only notes the time and the camera, in the take's log and as a ``switch``
event on /ws, so the PiPrompter (or an editor) can cut the cameras' own full-quality files to the
same choices. Every viewer sees the same live camera. With the countdown on, a cut happens
a few seconds after it is asked for (COUNTDOWN_SECONDS unless set, kept in the config), so the
presenter can turn to the new camera in time; asking again while it counts down cancels it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from .autolive import SCRIPT, SOURCE as AUTO, Auto
from .cameras import CameraError
from .takes import now_iso, stamp

if TYPE_CHECKING:
    from .manager import CameraManager

log = logging.getLogger(__name__)

COUNTDOWN_SECONDS = 5.0
COUNTDOWN_LIMITS = (0.5, 60.0)   # seconds
RECENT_CUTS = 8                  # the last few cuts, shown beside the cameras


class Switcher:
    def __init__(self, manager: "CameraManager", countdown_seconds: float = COUNTDOWN_SECONDS):
        self.m = manager
        self._default_seconds = countdown_seconds
        self.recent: deque[dict[str, Any]] = deque(maxlen=RECENT_CUTS)
        self.pending: dict[str, Any] | None = None   # {camera_id, due (time.time())}
        self._timer: asyncio.TimerHandle | None = None
        self.auto = Auto(self)      # chooses the cameras by itself, when it is on

    # ----- saved with the config ----------------------------------------------------
    @property
    def _cfg(self) -> dict[str, Any]:
        cfg = self.m.config.get("switcher")
        if not isinstance(cfg, dict):
            cfg = self.m.config["switcher"] = {}
        return cfg

    @property
    def on(self) -> bool:
        return bool(self._cfg.get("on")) and bool(self.cameras)

    @property
    def countdown(self) -> bool:
        return bool(self._cfg.get("countdown"))

    @property
    def countdown_seconds(self) -> float:
        v = self._cfg.get("countdown_seconds")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= COUNTDOWN_LIMITS[1]:
            return float(v)
        return self._default_seconds

    @countdown_seconds.setter
    def countdown_seconds(self, seconds: float) -> None:
        self._cfg["countdown_seconds"] = float(seconds)

    @property
    def cameras(self) -> list:
        """The cameras that can be live: not the ones turned off."""
        return [c for c in self.m.cameras if c.enabled]

    def live(self):
        """The live camera (the first one if the saved one has gone or is off), or None with no cameras."""
        cams = self.cameras
        return next((c for c in cams if c.id == self._cfg.get("camera_id")), cams[0] if cams else None)

    def _camera(self, cam_id: str | None):
        return next((c for c in self.m.cameras if c.id == cam_id), None)

    # ----- what viewers see ----------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        live = self.live()
        pending = None
        if self.pending:
            target = self._camera(self.pending["camera_id"])
            pending = {"camera_id": self.pending["camera_id"], "camera_name": target.name if target else "",
                       "cut_at": now_iso(self.pending["due"]), "cut_ts": round(self.pending["due"] * 1000),
                       "remaining_ms": max(0, round((self.pending["due"] - time.time()) * 1000))}
        return {"on": self.on, "auto": bool(self._cfg.get("auto")), "auto_rules": self.auto.settings(),
                "camera_id": live.id if live else None, "camera_name": live.name if live else "",
                "countdown": self.countdown, "countdown_seconds": self.countdown_seconds, "pending": pending,
                "recent": list(reversed(self.recent))}

    def _broadcast(self) -> None:
        self.m.emit({"type": "switcher", "switcher": self.to_dict()})

    # ----- changing it --------------------------------------------------------------------
    def configure(self, on: bool | None = None, countdown: bool | None = None,
                  countdown_seconds: float | None = None, auto: bool | None = None, auto_main: str | None = None,
                  auto_often: dict[str, str] | None = None, auto_pace: str | None = None,
                  auto_swing: float | None = None) -> dict[str, Any]:
        """Live switching on or off, the countdown on or off, and how long it is (ValueError if
        that isn't a number of seconds within COUNTDOWN_LIMITS), Auto on or off, and how Auto chooses
        (autolive.py, change)."""
        if countdown_seconds is not None:
            seconds = float(countdown_seconds)
            lo, hi = COUNTDOWN_LIMITS
            if not math.isfinite(seconds) or not lo <= seconds <= hi:
                raise ValueError(f"The countdown can be {lo:g} to {hi:g} seconds")
        before = self.auto.settings()
        self.auto.change(auto_main, auto_often, auto_pace, auto_swing)
        was_on, was_auto = self.on, bool(self._cfg.get("auto"))
        if countdown_seconds is not None:
            self.countdown_seconds = round(seconds, 1)
        if on is not None:
            self._cfg["on"] = bool(on)
        if countdown is not None:
            self._cfg["countdown"] = bool(countdown)
        if auto is not None:
            self._cfg["auto"] = bool(auto)
        if not self.on or countdown is False or (auto is False and self.pending and self.pending["source"] == AUTO):
            self._cancel()
        self.auto.check()
        if self.on and not was_on:
            self._log_live("on")   # a take already rolling learns which camera was live from here
        if self.auto.settings() != before or bool(self._cfg.get("auto")) != was_auto:
            self._log_rules()
        self.m.save()
        self._broadcast()
        return self.to_dict()

    def cut(self, camera_id: str | None = None, step: int = 0, countdown: bool | None = None,
            source: str = "page") -> str:
        """Make a camera live: ``camera_id``, or ``step`` +1/-1 from the live one in camera order.

        Returns "cut", "counting" (the countdown started), "cancelled" (one was counting down:
        asking again stops it) or "already" (that camera is live already). A person who asks for another camera
        than Auto is counting down to gets it, as the countdown isn't theirs."""
        if not self.on:
            raise CameraError("Live switching is off")
        if self.pending:
            autos = self.pending["source"] == AUTO and source != AUTO
            theirs = autos and camera_id is not None and camera_id != self.pending["camera_id"]
            self._cancel()
            if autos:
                self.auto.cut_made(source)      # what is live now is what they want
            if not theirs:
                self._broadcast()
                return "cancelled"
        live = self.live()
        if camera_id is None and step:
            cams = self.cameras
            i = cams.index(live) if live in cams else 0
            target = cams[(i + (1 if step > 0 else -1)) % len(cams)]
        else:
            target = self._camera(camera_id)
            if target is None:
                raise CameraError("No such camera")
            if not target.enabled:
                raise CameraError(f"{target.name} is turned off")
        if target is live:
            self.auto.cut_made(source)          # they want it to stay
            self._broadcast()
            return "already"
        if self.countdown if countdown is None else countdown:
            self.pending = {"camera_id": target.id, "due": time.time() + self.countdown_seconds, "source": source}
            self._timer = asyncio.get_running_loop().call_later(self.countdown_seconds, self._fire)
            log.info("cut to %s in %.0f s", target.id, self.countdown_seconds)
            self._broadcast()
            return "counting"
        self._do_cut(target, False, source)
        return "cut"

    def script(self, camera_id: str | None) -> str:
        """The reader got to a camera mark in the script (None: one that gives it back to Auto). Only while Auto chooses, and never
        over a person's own cut. Returns "cut" or "already", or why nothing was cut (Auto.marked)."""
        cam = self._camera(camera_id) if camera_id else None
        if camera_id and cam is None:
            raise CameraError("No such camera")
        what = self.auto.marked(cam)
        if what != "cut":
            return what
        if self.pending:                        # Auto's own, or it would have been held
            self._cancel()
        return self.cut(cam.id, countdown=False, source=SCRIPT)

    def _fire(self) -> None:
        self._timer = None
        pending, self.pending = self.pending, None
        target = pending and self._camera(pending["camera_id"])
        if target and target.enabled:
            self._do_cut(target, True, pending.get("source", "page"))
        else:
            self._broadcast()

    def _cancel(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        self.pending = None

    def _do_cut(self, cam, countdown: bool, source: str) -> None:
        self._cfg["camera_id"] = cam.id
        self.m.save()
        self.auto.cut_made(source)
        entry = {**stamp(), "camera_id": cam.id, "camera_name": cam.name, "countdown": countdown, "source": source}
        take = self.m.takes.add("switch", entry)
        self.recent.append({k: entry[k] for k in ("at", "ts", "camera_id", "camera_name", "countdown")})
        log.info("live: %s%s", cam.id, " (after the countdown)" if countdown else "")
        self.m.emit({"type": "switch", **entry, "take_id": take["id"] if take else None})
        self._broadcast()

    def _log_live(self, source: str) -> None:
        """At a take's start (or the switcher turned on during one): which camera is live."""
        live = self.live()
        if self.on and live and self.m.takes.current:
            self.m.takes.add("switch", {**stamp(), "camera_id": live.id, "camera_name": live.name,
                                        "countdown": False, "source": source})

    def _log_rules(self) -> None:
        """How Auto chooses, in the take, so that an edit made afterwards chooses the same way. Only once somebody uses it."""
        if self._cfg.get("auto") or any(k in self._cfg for k in ("auto_main", "auto_often", "auto_pace", "auto_swing")):
            self.m.takes.add("auto", {**stamp(), "on": self.auto.on, **self.auto.settings()})

    def turned(self, cameras: set[str]) -> None:
        """What these stand on turns round now. Noted in the take, live or not, so that an edit can leave the moment out."""
        for cam in map(self._camera, sorted(cameras)):
            if cam:
                self.m.takes.add("turn", {**stamp(), "camera_id": cam.id, "camera_name": cam.name, "source": "kit"})

    def take_started(self) -> None:
        self._log_live("start")
        self._log_rules()

    def camera_off(self, cam, was_live: bool) -> None:
        """A camera was turned off. If it was the live one, the first one left is live now: a cut like any other."""
        if self.pending and self.pending["camera_id"] == cam.id:
            self._cancel()
        if was_live and self.on:
            self._do_cut(self.live(), False, "camera_off")
        else:
            self._broadcast()

    def camera_removed(self) -> None:
        if self.pending and not self._camera(self.pending["camera_id"]):
            self._cancel()
        self._broadcast()
