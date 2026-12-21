"""How long a camera's battery and memory card will last.

Shared by every driver (see ``Camera.battery_time`` and ``CameraState.storage`` in base.py):

* :class:`BatteryEstimator` turns the battery percentage a camera reports into a time left, from how fast
  it has been falling over the last quarter of an hour. Cameras that report minutes themselves skip it.
* :func:`storage_info` describes the card: minutes of recording left and free space. When a camera only
  gives free bytes, the minutes come from the recording bitrate (see :func:`bitrate_from_text`).
"""

from __future__ import annotations

import re
from collections import deque
from typing import Any

# ----------------------------------------------------------------- battery
WINDOW = 15 * 60     # seconds of battery readings the estimate is fitted over
MIN_SPAN = 5 * 60    # readings must cover this long before there's an estimate
MIN_DROP = 2         # ... and the battery must have fallen this many percent
SAMPLE_EVERY = 30    # seconds between stored readings when the value hasn't changed
RISE_RESET = 2       # a rise of this many percent means it was charged or swapped: start again
MAX_MINUTES = 24 * 60


class BatteryEstimator:
    """Minutes of battery left, from a straight-line fit of the percentage over the last ``window`` seconds.

    Percentages are whole numbers, so a reading only changes every minute or two: the fit over many
    readings smooths that out. Until there are ``min_span`` seconds of readings and a drop of ``min_drop``
    percent, :meth:`estimate` says "estimating". A battery that hasn't fallen over a whole window (on mains
    or USB power) is "steady".
    """

    def __init__(self, window: float = WINDOW, min_span: float = MIN_SPAN, min_drop: float = MIN_DROP):
        self.window, self.min_span, self.min_drop = window, min_span, min_drop
        self.samples: deque[tuple[float, float]] = deque()
        self.charging = False

    def reset(self) -> None:
        self.samples.clear()

    def add(self, t: float, percent: float | None, charging: bool | None = False) -> None:
        if percent is None:
            return
        self.charging = bool(charging)
        if self.charging:
            self.samples.clear()
            return
        if self.samples:
            last_t, last_p = self.samples[-1]
            if percent >= last_p + RISE_RESET:
                self.samples.clear()             # charged or a fresh battery
            elif percent == last_p and t - last_t < SAMPLE_EVERY:
                return
        self.samples.append((t, float(percent)))
        while self.samples and self.samples[0][0] < t - self.window:
            self.samples.popleft()

    def minutes(self, now: float | None = None) -> float | None:
        """Minutes left, or None while estimating or when the battery isn't falling."""
        est = self.estimate(now)
        return est["minutes"]

    def estimate(self, now: float | None = None) -> dict[str, Any]:
        """{"minutes": float or None, "state": "estimate" | "estimating" | "steady" | "charging"}."""
        if self.charging:
            return {"minutes": None, "state": "charging"}
        pts = list(self.samples)
        if not pts:
            return {"minutes": None, "state": "estimating"}
        if now is not None and now - pts[-1][0] > 1:
            pts.append((now, pts[-1][1]))        # the last reading still holds now
        pts = [p for p in pts if p[0] >= pts[-1][0] - self.window]
        span = pts[-1][0] - pts[0][0]
        drop = max(p for _, p in pts) - pts[-1][1]
        if span < self.min_span or drop < self.min_drop:
            steady = span >= self.window * 0.95 and drop < self.min_drop
            return {"minutes": None, "state": "steady" if steady else "estimating"}
        slope = _slope(pts)                       # percent per second
        if slope >= -1e-9:
            return {"minutes": None, "state": "steady"}
        left = pts[-1][1] / -slope / 60
        return {"minutes": min(left, MAX_MINUTES), "state": "estimate"}


def _slope(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mp = sum(p for _, p in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)
    if var <= 0:
        return 0.0
    return sum((t - mt) * (p - mp) for t, p in pts) / var


# ----------------------------------------------------------------- storage
DEFAULT_BITRATE = 100.0   # Mbit/s assumed when the camera doesn't say (XAVC S 4K 100M)
LOW_MINUTES = 10          # amber below this
CRITICAL_MINUTES = 3      # red below this

_BITRATE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:M(?:bps|b/s|bit/s|bits/s)?|Mbit)(?![A-Za-z])")


def bitrate_from_text(text: Any) -> float | None:
    """The bitrate in Mbit/s in a recording-setting label, e.g. "XAVC S 4K 100M 4:2:0 8bit" -> 100."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if text > 0 else None
    m = _BITRATE.search(str(text))
    if not m:
        return None
    v = float(m.group(1))
    return v if 1 <= v <= 2000 else None


def minutes_from_bytes(free_bytes: float, mbps: float) -> float:
    """Minutes of recording that fit in ``free_bytes`` at ``mbps`` megabits per second."""
    if free_bytes <= 0 or mbps <= 0:
        return 0.0
    return free_bytes * 8 / (mbps * 1_000_000) / 60


def level_for(minutes: float | None) -> str | None:
    if minutes is None:
        return None
    if minutes < CRITICAL_MINUTES:
        return "critical"
    if minutes < LOW_MINUTES:
        return "low"
    return "ok"


def storage_info(*, seconds: float | None = None, free_bytes: float | None = None,
                 total_bytes: float | None = None, bitrate_mbps: float | None = None,
                 status: str | None = None, shots: int | None = None, slot: str | None = None,
                 note: str | None = None) -> dict[str, Any]:
    """What the screen shows about a camera's card.

    ``seconds``: recording time left as the camera reports it. Otherwise it is worked out from
    ``free_bytes`` and ``bitrate_mbps`` (``DEFAULT_BITRATE`` if not known, and then marked approximate).
    ``status``: a problem to show instead, e.g. "No card".
    ``note``: why nothing is known, for the single-camera view (no badge on the tile).
    """
    minutes: float | None = None
    approx = False
    used_rate = None
    if status is None:
        if seconds is not None and seconds >= 0:
            minutes = seconds / 60
        elif free_bytes is not None and free_bytes >= 0:
            used_rate = bitrate_mbps or DEFAULT_BITRATE
            approx = not bitrate_mbps
            minutes = minutes_from_bytes(free_bytes, used_rate)
    gb = lambda b: round(b / 1e9, 1) if b is not None and b >= 0 else None  # noqa: E731
    return {
        "minutes": round(minutes, 1) if minutes is not None else None,
        "free_gb": gb(free_bytes),
        "total_gb": gb(total_bytes),
        "approx": approx,
        "bitrate_mbps": used_rate,
        "shots": shots if shots is not None and shots >= 0 else None,
        "status": status,
        "slot": slot,
        "note": note,
        "level": "critical" if status else level_for(minutes),
    }


def same_storage(a: dict | None, b: dict | None) -> bool:
    """True if two storage_info results would look the same on screen (whole minutes, 0.1 GB)."""
    if a is None or b is None:
        return a is b
    keys = set(a) | set(b)
    for k in keys:
        x, y = a.get(k), b.get(k)
        if k == "minutes" and x is not None and y is not None:
            if int(x) != int(y):
                return False
        elif x != y:
            return False
    return True
