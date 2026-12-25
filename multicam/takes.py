"""One log per recording (a "take"): the marks and live switches made while the cameras rolled.

A take starts when the first camera starts recording and ends when the last one stops. Each is
saved as a JSON file in a ``takes`` folder next to the config, and can be downloaded as JSON or
CSV from the app (Live > Cut log) for the edit.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FORMAT, VERSION = "take", 1      # what a take file says it is. A file without them is from before 0.16
NEWER = "Made by a newer version, please update"
KEEP = 200   # the newest takes kept; older ones are removed
CSV_FIELDS = ["kind", "at", "seconds_in", "camera_id", "camera_name", "source", "countdown"]


def now_iso(ts: float | None = None) -> str:
    """A time of day for the prompter and logs: local time with its UTC offset, to the millisecond."""
    return datetime.fromtimestamp(time.time() if ts is None else ts).astimezone().isoformat(timespec="milliseconds")


def stamp(ts: float | None = None) -> dict[str, Any]:
    ts = time.time() if ts is None else ts
    return {"at": now_iso(ts), "ts": round(ts * 1000)}


def is_newer(take: dict[str, Any]) -> bool:
    """Written by a later multicam, in a form this one doesn't know: never read as ours, changed or deleted."""
    version = take.get("version", VERSION)
    return take.get("format", FORMAT) != FORMAT or not isinstance(version, int) or version > VERSION


class TakeLog:
    def __init__(self, folder: Path, keep: int = KEEP):
        self.folder = folder
        self.keep = keep
        self.current: dict[str, Any] | None = None

    # ----- the take being recorded ----------------------------------------------
    # ``source`` is who started or stopped it: None when multicam wasn't asked
    def start(self, cameras: list[dict[str, str]], ts: float | None = None,
              source: str | None = None) -> dict[str, Any]:
        ts = time.time() if ts is None else ts
        take_id = datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")
        n = 2
        while (self.folder / f"{take_id}.json").exists():
            take_id = datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S") + f"-{n}"
            n += 1
        self.current = {"format": FORMAT, "version": VERSION, "id": take_id, "started": {**stamp(ts), "source": source}, "ended": None,
                        "cameras": cameras, "events": []}
        self.save()
        return self.current

    def stop(self, ts: float | None = None, source: str | None = None) -> dict[str, Any] | None:
        take, self.current = self.current, None
        if take:
            take["ended"] = {**stamp(ts), "source": source}
            self._write(take)
            self._prune()
        return take

    def add(self, kind: str, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Log an event in the take being recorded (none: not logged). Returns the take."""
        if not self.current:
            return None
        self.current["events"].append({"kind": kind, **entry})
        self.save()
        return self.current

    def save(self) -> None:
        if self.current:
            self._write(self.current)

    def _write(self, take: dict[str, Any]) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / f"{take['id']}.tmp"
            tmp.write_text(json.dumps(take, indent=1), encoding="utf-8")
            tmp.replace(self.folder / f"{take['id']}.json")
        except OSError:
            log.exception("couldn't save take %s", take["id"])

    def _prune(self) -> None:
        for old in sorted(self.folder.glob("*.json"))[:-self.keep]:
            try:
                take = json.loads(old.read_text(encoding="utf-8"))
                if isinstance(take, dict) and is_newer(take):
                    continue
            except (OSError, ValueError):
                pass
            old.unlink(missing_ok=True)

    # ----- earlier takes ------------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        out = []
        for path in sorted(self.folder.glob("*.json"), reverse=True):
            try:
                take = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(take, dict):
                continue
            if is_newer(take):
                out.append({"id": path.stem, "started": None, "ended": None, "recording": False, "switches": 0, "marks": 0,
                            "newer": True, "error": NEWER})
                continue
            out.append(summary(take, recording=bool(self.current and self.current["id"] == take.get("id"))))
        return out

    def load(self, take_id: str) -> dict[str, Any] | None:
        if self.current and self.current["id"] == take_id:
            return self.current
        path = self.folder / f"{take_id}.json"
        if path.parent != self.folder or not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def summary(take: dict[str, Any], recording: bool = False) -> dict[str, Any]:
    events = take.get("events", [])
    return {"id": take.get("id"), "started": take.get("started"), "ended": take.get("ended"),
            "recording": recording,
            # cuts: not the entry saying which camera was live as the take (or switching) started
            "switches": sum(e.get("kind") == "switch" and e.get("source") not in ("start", "on") for e in events),
            "marks": sum(e.get("kind") == "mark" for e in events)}


def to_csv(take: dict[str, Any]) -> str:
    """One row an event, with the seconds since the take started (for lining up in an edit)."""
    start = (take.get("started") or {}).get("ts") or 0
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_FIELDS, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    rows = [{"kind": "start", **(take.get("started") or {})}, *take.get("events", [])]
    if take.get("ended"):
        rows.append({"kind": "end", **take["ended"]})
    for e in rows:
        w.writerow({**e, "seconds_in": f"{((e.get('ts') or start) - start) / 1000:.3f}",
                    "countdown": "yes" if e.get("countdown") else ""})
    return buf.getvalue()
