"""Which monitors a relay box takes new software from.

A box gets to know a monitor in its first ten minutes switched on: the monitor hands over a key it made
itself, and the box keeps it. After that, new software is taken only when it comes with a signature made
with a key the box knows. Pictures, settings and recording are not part of this: they stay open to the
network the box is on.

A box that had no list yet (it has just been updated from an older version, or is new) gets ten minutes
once from its first start with one, so the monitor that updated it is the one it knows.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

MEET_FOR = 600        # seconds after switching on in which a box gets to know a new monitor
MOST = 8              # monitors a box remembers; the one not seen for longest makes way
KEY_HEADER = "X-Monitor-Key"
SIGNATURE_HEADER = "X-Monitor-Signature"
NOT_KNOWN = ("This box only takes new software from a monitor it knows. Switch the box off and on, "
             "then update it within 10 minutes.")
TOO_LATE = "A box gets to know a new monitor in its first 10 minutes switched on. Switch it off and on first."


def switched_on_for() -> float:
    """Seconds since this machine started (Linux); elsewhere, since this program did."""
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return time.monotonic() - _STARTED


_STARTED = time.monotonic()


def sign(key: str, sha256: str) -> str:
    """What a monitor sends with an update: only someone with the key can make it for that file."""
    return hmac.new(key.encode(), sha256.strip().lower().encode(), hashlib.sha256).hexdigest()


def _keep(path: Path, text: str) -> None:
    """Saved in one step, for its owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with open(part, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.chmod(part, 0o600)
    except OSError:
        pass
    os.replace(part, path)


def monitor_key(path: Path | None) -> str:
    """This monitor's own key, made the first time it is wanted. With nowhere to keep it, one for now."""
    if path is None:
        return _FOR_NOW
    try:
        key = path.read_text(encoding="utf-8").strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        _keep(path, key + "\n")
    except OSError:
        log.exception("couldn't keep this monitor's key for its relay boxes in %s", path)
    return key


_FOR_NOW = secrets.token_hex(32)


class Monitors:
    """On a relay box: the monitors it knows."""

    def __init__(self, path: Path | None, on_for: Callable[[], float] = switched_on_for):
        self.path, self.on_for = Path(path) if path else None, on_for
        self.keys: list[str] = []
        self._once_until = 0.0
        if self.path is None:                                   # nowhere to keep it: as a box with no list yet
            self._once_until = time.monotonic() + MEET_FOR
            return
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.keys = [k for k in saved.get("monitors", []) if isinstance(k, str) and len(k) >= 32][:MOST]
        except FileNotFoundError:
            self._once_until = time.monotonic() + MEET_FOR      # no list yet: once, from this start
            self._save()
        except (OSError, ValueError, AttributeError):
            log.error("%s can't be read, so this box knows no monitor until it is switched off and on", self.path)

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            _keep(self.path, json.dumps({"version": 1, "monitors": self.keys}))
        except OSError:
            log.exception("couldn't save the monitors this box knows in %s", self.path)

    def meeting(self) -> bool:
        """Whether a monitor that isn't known yet can be now."""
        return self.on_for() < MEET_FOR or time.monotonic() < self._once_until

    def meet(self, key: str) -> bool:
        """A monitor says who it is. True if the box knows it, now or already."""
        key = (key or "").strip()
        if len(key) < 32 or len(key) > 200:
            return False
        known = next((k for k in self.keys if hmac.compare_digest(k, key)), None)
        if known is None and not self.meeting():
            return False
        if self.keys[:1] != [key]:
            self.keys = [key, *(k for k in self.keys if k is not known)][:MOST]     # the last one seen is first
            self._save()
        return True

    def takes(self, sha256: str, signature: str) -> bool:
        """Whether an update with this signature is from a monitor the box knows (or any, while it is meeting them)."""
        if self.meeting():
            return True
        signature = (signature or "").strip().lower()
        return bool(signature) and any(hmac.compare_digest(sign(k, sha256), signature) for k in self.keys)
