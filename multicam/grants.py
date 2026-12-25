"""Signing a phone in on the word of a program on this computer (the PiPrompter), instead of with the PIN.

That program proves who it is with ``host.key``, a random key beside the config file which only this user can
read. For a device it has let in itself it asks for a code (POST /api/auth/grant); the device's own browser
swaps the code for a cookie of its own. A code works once, for a minute. Neither the key, a code nor a cookie
is ever logged, and only a fingerprint of each cookie is kept: a device's on the suite's list (signin.py), this
computer's own screen's in the config file. See docs/prompter.md.

A PiPrompter that uses that list itself has no need of codes. They stay for older ones, and for its own screen.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from .signin import SignIns, hash_of

log = logging.getLogger(__name__)

KEY_HEADER = "X-Multicam-Host-Key"
CODE_AGE = 60           # seconds
PER_MINUTE = 30         # grants, and wrong keys, looked at in a minute
DEVICE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
VIA = ("wifi", "internet", "kiosk")      # kiosk: this computer's own screen, good only from this computer
IN_ADDRESS = re.compile(r"([?&]grant=)[^&\s\"']+")


class HideCodes(logging.Filter):
    """Keeps codes out of the web server's own log of addresses asked for."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = IN_ADDRESS.sub(r"\1(hidden)", record.getMessage())
        record.args = None
        for name in ("first_request_line", "request_header"):
            if name in record.__dict__:
                record.__dict__[name] = IN_ADDRESS.sub(r"\1(hidden)", str(record.__dict__[name]))
        return True


def read_key(path: Path) -> bytes | None:
    """The key in ``path``, made on the first start. None if it can't be kept there: then there are no grants."""
    try:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(secrets.token_hex(32) + "\n")
            log.info("made %s, for the program that shows multicam in a frame", path)
        except FileExistsError:
            os.chmod(path, 0o600)
        text = path.read_text(encoding="ascii").strip()
    except (OSError, ValueError) as exc:
        log.warning("no host key (%s): devices sign in with the PIN only", exc)
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", text):
        log.warning("%s isn't a key: delete it and restart to get a new one", path)
        return None
    return text.encode()


class Grants:
    def __init__(self, config: dict, save, key_path: Path | None, signins: SignIns | None = None):
        self.config = config
        self.signins = signins or SignIns(None)
        self._save = save
        self.key = read_key(key_path) if key_path else None
        self._codes: dict[str, tuple[float, dict]] = {}    # fingerprint of a code -> (until, the device)
        self._asked: dict[bool, list[float]] = {True: [], False: []}
        logging.getLogger("aiohttp.access").addFilter(HideCodes())

    # ----- this computer's own screen ------------------------------------------------------
    @property
    def screens(self) -> list[dict[str, Any]]:
        """Kept here and not on the shared list: such a cookie is good only from this computer, which other apps don't check."""
        return [d for d in self.config.get("lan_devices", []) if d["via"] == "kiosk"]

    def shown(self) -> list[dict[str, Any]]:
        """For the Phones list: never the cookies' fingerprints."""
        return [*({k: d[k] for k in ("id", "name", "via", "added")} for d in self.screens), *self.signins.shown()]

    def screen(self, cookie: str) -> dict[str, Any] | None:
        """The screen whose cookie this is, or None."""
        mark = hash_of(cookie)
        return next((d for d in self.screens if hmac.compare_digest(d["cookie"], mark)), None)

    def remove(self, device_id: str) -> bool:
        """Sign a device out, and keep it out until a person lets it in again (approved_again)."""
        if not self.signins.remove(device_id):
            return False
        self._codes = {k: v for k, v in self._codes.items() if v[1]["id"] != device_id}
        log.info("phones: %s removed", device_id)
        return True

    def forget_codes(self) -> None:
        self._codes.clear()

    # ----- a code for a device, and the cookie for a code ---------------------------------
    def _too_many(self, good: bool) -> bool:
        now = time.monotonic()
        recent = self._asked[good] = [t for t in self._asked[good] if now - t < 60]
        if len(recent) >= PER_MINUTE:
            return True
        recent.append(now)
        return False

    def key_fits(self, key: str) -> bool:
        return self.key is not None and hmac.compare_digest(key.encode("utf-8", "replace"), self.key)

    def ask(self, key: str, body: Any) -> tuple[int, dict[str, Any]]:
        """(HTTP status, answer). The caller has made sure the request comes from this computer itself."""
        if self.key is None:
            return 404, {"error": "Not available here"}
        good = self.key_fits(key)
        if self._too_many(good):
            return 429, {"error": "Too many at once. Try again in a minute"}
        if not good:
            log.warning("phones: a grant was asked for with a wrong key")
            return 403, {"error": "Wrong key"}
        if not isinstance(body, dict):
            return 400, {"error": "Not understood"}
        device_id, via = body.get("device_id"), body.get("via")
        name = " ".join("".join(c if c.isprintable() else " " for c in str(body.get("device_name") or "")).split())[:60]
        if not isinstance(device_id, str) or not DEVICE_ID.fullmatch(device_id) or not name:
            return 400, {"error": "device_id (letters, digits and _.:- up to 64) and device_name are needed"}
        if via not in VIA:
            return 400, {"error": "via is wifi, internet or kiosk"}
        if via == "internet" and body.get("internet_auth") is not True:
            log.warning("phones: refused %s (%r): not signed in on the internet entrance", device_id, name)
            return 403, {"error": "From the internet only after signing in there"}
        if device_id in self.signins.removed() and body.get("approved_again") is not True:
            return 403, {"error": "This device was removed in multicam", "removed": True}
        now = time.monotonic()
        self._codes = {k: v for k, v in self._codes.items() if v[0] > now}
        code = secrets.token_urlsafe(32)
        self._codes[hash_of(code)] = (now + CODE_AGE, {"id": device_id, "name": name, "via": via})
        log.info("phones: a code for %s (%r, %s)", device_id, name, via)
        return 200, {"ok": True, "code": code, "expires_in": CODE_AGE}

    def swap(self, code: str, here: bool = False, elsewhere: bool = True) -> str | None:
        """The cookie for a code, which is then used up. None for one that is wrong, used or too old.
        ``here``: asked by this computer itself, as a kiosk's code must be. ``elsewhere``: other devices may too."""
        until, device = self._codes.pop(hash_of(str(code)), (0.0, {}))
        if until <= time.monotonic() or not (here if device["via"] == "kiosk" else elsewhere):
            return None
        cookie = "g." + secrets.token_urlsafe(32)
        if device["via"] == "kiosk":
            self.config["lan_devices"] = [*(d for d in self.config.get("lan_devices", []) if d["id"] != device["id"]),
                                          {**device, "added": int(time.time()), "cookie": hash_of(cookie)}]
            self._save()
        else:
            try:
                self.signins.add(hash_of(cookie), device["name"], device["via"], device["id"], instead="code")
            except OSError as exc:
                log.warning("phones: %s couldn't be let in: %s", device["id"], exc)
                return None
        log.info("phones: %s (%r) signed in via the PiPrompter", device["id"], device["name"])
        return cookie
