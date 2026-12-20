"""Phones and tablets on the same Wi-Fi ("Allow phones and tablets on this Wi-Fi").

Off by default: the app then only listens on 127.0.0.1, this computer's own
screen. Turned on, it also listens on this computer's local network
addresses (same port), and every device other than this computer must enter
a PIN once. The PIN is shown only on this computer's screen; a right PIN gets
a cookie, so the phone isn't asked again. Changing the PIN signs every phone
out. Turning it off closes the network port at once.

Nothing here changes Windows Firewall. ``firewall_status`` only reads the
rules, so the screen can say what to allow if inbound connections are blocked.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from typing import Any

from aiohttp import web

log = logging.getLogger(__name__)

COOKIE = "multicam_pin"
COOKIE_AGE = 365 * 24 * 3600
MAX_TRIES = 5           # wrong PINs from one address before it must wait
LOCKOUT = 60            # seconds
# Reachable before the PIN: the PIN page itself, and what "Add to Home screen" needs
OPEN_PATHS = {"/login", "/api/login", "/manifest.webmanifest", "/favicon.ico"}
OPEN_PREFIXES = ("/static/icon", "/static/login")


def is_loopback(remote: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((remote or "").split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback


def lan_addresses() -> list[str]:
    """This computer's private IPv4 addresses (home or office network), best guess first."""
    found: list[str] = []
    try:   # the address used to reach the network; no packet is sent
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 9))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        ip = ipaddress.ip_address(a)
        if ip.is_private and not ip.is_loopback and not ip.is_link_local and a not in out:
            out.append(a)
    return out


class LanAccess:
    def __init__(self, config: dict, save, port: int = 8080, listening_everywhere: bool = False):
        self.config = config
        self._save = save
        self.port = port
        # Started with --host 0.0.0.0: already on the network, nothing to open or close here
        self.listening_everywhere = listening_everywhere
        self.runner: web.AppRunner | None = None
        self._sites: dict[str, web.TCPSite] = {}
        self._fails: dict[str, list[float]] = {}
        self._firewall: tuple[float, dict] | None = None
        self.error: str | None = None

    # ----- settings --------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.config.get("lan_access"))

    @property
    def pin(self) -> str:
        if not re.fullmatch(r"\d{4,8}", str(self.config.get("lan_pin") or "")):
            self.config["lan_pin"] = f"{secrets.randbelow(10000):04d}"
            self._save()
        return self.config["lan_pin"]

    def _secret(self) -> bytes:
        if not self.config.get("lan_secret"):
            self.config["lan_secret"] = secrets.token_hex(16)
            self._save()
        return bytes.fromhex(self.config["lan_secret"])

    def token(self) -> str:
        return hmac.new(self._secret(), self.pin.encode(), hashlib.sha256).hexdigest()

    def new_pin(self) -> str:
        self.config["lan_pin"] = f"{secrets.randbelow(10000):04d}"
        self._save()
        return self.config["lan_pin"]

    async def set_enabled(self, on: bool) -> None:
        self.config["lan_access"] = bool(on)
        self.pin  # noqa: B018 - makes sure there is one
        self._save()
        await self.apply()

    def urls(self) -> list[str]:
        return [f"http://{a}:{self.port}/" for a in lan_addresses()]

    def state(self) -> dict[str, Any]:
        """For this computer's own screen only (it holds the PIN)."""
        return {"enabled": self.enabled, "pin": self.pin if self.enabled else None,
                "urls": self.urls() if self.enabled else [], "listening": sorted(self._sites),
                "error": self.error, "everywhere": self.listening_everywhere}

    # ----- listening -----------------------------------------------------------------
    async def apply(self) -> None:
        """Open or close the network addresses to match the setting."""
        if not self.runner or self.listening_everywhere:
            return
        want = set(lan_addresses()) if self.enabled else set()
        for addr in list(self._sites):
            if addr not in want:
                await self._sites.pop(addr).stop()
                log.info("phones: stopped listening on %s", addr)
        self.error = None
        for addr in sorted(want - set(self._sites)):
            site = web.TCPSite(self.runner, addr, self.port)
            try:
                await site.start()
            except OSError as exc:
                self.error = f"Couldn't listen on {addr}:{self.port} ({exc.strerror or exc})"
                log.warning("phones: %s", self.error)
                continue
            self._sites[addr] = site
            log.info("phones: listening on %s:%s", addr, self.port)
        if self.enabled and not want:
            self.error = "This computer isn't on a local network right now"

    # ----- the PIN gate --------------------------------------------------------------
    def allowed(self, request: web.Request) -> bool:
        if is_loopback(request.remote):
            return True
        if not self.enabled:
            # Only reachable from elsewhere when started with --host on purpose: as before v0.8
            return self.listening_everywhere
        cookie = request.cookies.get(COOKIE, "")
        return bool(cookie) and hmac.compare_digest(cookie, self.token())

    def try_pin(self, remote: str, pin: str) -> str | None:
        """None if right; else why not."""
        now = time.monotonic()
        fails = [t for t in self._fails.get(remote, []) if now - t < LOCKOUT]
        if len(fails) >= MAX_TRIES:
            return f"Too many wrong PINs. Try again in {int(LOCKOUT - (now - fails[0])) + 1} s."
        if self.enabled and hmac.compare_digest(str(pin).strip(), self.pin):
            self._fails.pop(remote, None)
            return None
        fails.append(now)
        self._fails[remote] = fails
        return "That PIN isn't right" if self.enabled else "Phone access is turned off on the computer"

    def middleware(self):
        @web.middleware
        async def gate(request: web.Request, handler):
            if self.allowed(request) or request.path in OPEN_PATHS or request.path.startswith(OPEN_PREFIXES):
                return await handler(request)
            if request.path.startswith(("/api/", "/ws", "/stream/", "/snapshot/")):
                return web.json_response({"ok": False, "error": "Enter the PIN first", "pin": True}, status=401)
            raise web.HTTPFound("/login")
        return gate

    # ----- Windows Firewall (read only) ------------------------------------------------
    def firewall_status(self) -> dict[str, Any]:
        """Is something in Windows Firewall likely to stop phones reaching the app? Never changes a rule."""
        if sys.platform != "win32":
            return {"state": "n/a"}
        if self._firewall and time.monotonic() - self._firewall[0] < 30:
            return self._firewall[1]
        result = _read_firewall(self.port)
        self._firewall = (time.monotonic(), result)
        return result


def _netsh(*args: str) -> str:
    try:
        return subprocess.run(["netsh", "advfirewall", *args], capture_output=True, text=True, timeout=15,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _read_firewall(port: int) -> dict[str, Any]:
    # In a venv on Windows, Scripts\pythonw.exe starts the real Python, and that is what listens
    # (and what Windows Firewall asks about): check both, and name the real one.
    real = getattr(sys, "_base_executable", "") or sys.executable
    exes = {os.path.normcase(os.path.abspath(p)) for p in (sys.executable, real) if p}
    prof = _netsh("show", "currentprofile")
    m = re.search(r"^(\w+) Profile Settings", prof, re.M)
    profile = m[1] if m else "?"
    on = bool(re.search(r"^State\s+ON", prof, re.M))
    how = {"exe": real, "port": port, "profile": profile,
           "fix": ("Windows Security > Firewall & network protection > Allow an app through firewall > "
                   f"Change settings > Allow another app > {real}, then tick Private.")}
    if not prof:
        return {**how, "state": "unknown"}
    if not on:
        return {**how, "state": "off"}
    rules = _netsh("firewall", "show", "rule", "name=all", "dir=in", "verbose")
    allow, block = False, False
    for block_text in rules.split("Rule Name:")[1:]:
        fields = dict((k.strip().lower(), v.strip()) for k, v in
                      (line.split(":", 1) for line in block_text.splitlines() if ":" in line))
        if fields.get("enabled", "").lower() != "yes":
            continue
        program = os.path.normcase(fields.get("program", ""))
        ports = fields.get("localport", "")
        profiles = fields.get("profiles", "").lower()
        if profile.lower() not in profiles and "any" not in profiles:
            continue
        if fields.get("protocol", "").upper() not in ("TCP", "ANY"):
            continue
        if program in exes or (ports != "Any" and str(port) in re.split(r"[,\s]+", ports)):
            if fields.get("action", "").lower() == "block":
                block = True
            elif fields.get("action", "").lower() == "allow":
                allow = True
    if block:
        state = "blocked"
    elif allow:
        state = "allowed"
    else:
        state = "ask"    # Windows asks the first time: answer Allow (Private networks)
    if profile.lower() == "public" and state != "allowed":
        state = "blocked"
    return {**how, "state": state}
