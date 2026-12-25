"""Phones and tablets on the same Wi-Fi ("Allow phones and tablets on this Wi-Fi").

Off by default: the app then only listens on 127.0.0.1, this computer's own
screen. Turned on, it also listens on this computer's local network
addresses (same port), and every device other than this computer must enter
a PIN once. The PIN is shown on this computer's screen and on devices already
signed in (so a computer without a screen, like a Pi, can do without one), and
by ``python -m multicam pin`` on the computer itself. A right PIN gets a
cookie, so the phone isn't asked again. The suite's switch can do without the PIN: then whoever is on the same network is
in, but only a device that was let in sees or changes the PIN, the list and the switch. The PIN and the list of devices let in
are shared with the other apps of the suite (signin.py): in with one is in
with all. Changing the PIN signs every other phone out. Turning it off closes the network port at once; only this
computer's own screen can do that, as a phone would shut itself out.

Nothing here changes Windows Firewall. ``firewall_status`` only reads the
rules, so the screen can say what to allow if inbound connections are blocked.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import math
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from aiohttp import web
from yarl import URL

from .grants import KEY_HEADER, Grants
from .signin import COOKIE, COOKIE_AGE, FORWARDED, PIN_IS, SignIns, hash_of, name_from, near, new_pin, new_token, now_ms, only_framed_by_us

log = logging.getLogger(__name__)

# Up to 0.17 every phone that typed the PIN had this cookie with the same value, and one let in by the PiPrompter had its own
# in it. The computer's own screen (via kiosk) still has. The PiPrompter's older cookie holds a token on the shared list too
OLD_COOKIE = "multicam_pin"
COOKIES = (COOKIE, "piprompter_device", OLD_COOKIE)
OLD_LASTS = 30 * 86400 * 1000     # ms a cookie that phones share is still taken for: each gets its own at its next visit
WATCH = 1.0             # seconds between two looks at whether another app changed the list or the PIN
MAX_TRIES = 5           # wrong PINs from one address before it must wait
LOCKOUT = 60            # seconds
# From all addresses together, so that changing address doesn't help: then nobody new gets in with the PIN for a while
MAX_TRIES_ALL, ALL_WITHIN, LOCKOUT_ALL = 20, 600, 600
LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}
# Endings that only a local network gives a computer's name: nobody can own such a name on the internet
LOCAL_ENDINGS = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
CUT_AFTER = 1.0         # seconds
# Reachable before the PIN: the PIN page itself, and what "Add to Home screen" needs
OPEN_PATHS = {"/login", "/api/login", "/api/auth/grant", "/api/auth/exchange", "/api/ask", "/manifest.webmanifest", "/favicon.ico"}
NOT_PAGES = ("/api/", "/ws", "/stream/", "/frames/", "/snapshot/")
NOT_PAGES += tuple("/practice" + p for p in NOT_PAGES)      # practice.py
OFF = "Phone access is turned off in multicam"
OFF_PAGE = f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<title>Multicam</title><body style="font: 18px/1.5 system-ui, sans-serif; max-width: 30em; margin: 20vh auto; padding: 0 20px">
<h1 style="font-size: 24px">{OFF}</h1>
<p>Turn it on with Cameras &gt; Phones and tablets on the computer that runs multicam, then open this page again.</p>"""
STAYS_OPEN = ("/ws", "/stream/", "/frames/", "/practice/ws", "/practice/stream/", "/practice/frames/")
OPEN_PREFIXES = ("/static/icon", "/static/login", "/static/gg-")


def give(resp: web.StreamResponse, token: str, name: str = COOKIE) -> None:
    resp.set_cookie(name, token, max_age=COOKIE_AGE, httponly=True, samesite="Lax", path="/")


def is_loopback(remote: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((remote or "").split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback


def host_name(host: str | None) -> str | None:
    """The name in a Host header, without the port. None without one, "" for nonsense."""
    if not host:
        return None
    try:
        return (URL(f"http://{host}").host or "").lower().rstrip(".")
    except ValueError:
        return ""


def own_host(host: str | None, extra: Any = None) -> bool:
    """Is this Host header a name of this computer? A website can point its own name at this computer (DNS rebinding)
    and would then count as our page, but the browser still says that name here. ``extra``: more names to allow."""
    name = host_name(host)
    if name is None or name in LOCAL_NAMES:
        return True          # none at all: a program, never a browser
    try:
        ipaddress.ip_address(name.split("%")[0])
        return True
    except ValueError:
        pass
    ours = socket.gethostname().lower().rstrip(".")
    short = ours.split(".")[0]
    more = [str(n).lower().rstrip(".") for n in extra] if isinstance(extra, list) else []
    return name in (ours, short, *(short + end for end in LOCAL_ENDINGS), *more)


def on_this_computer(request: web.Request) -> bool:
    """Asked by this computer itself, by one of the names only it has, and not passed on by a program here for
    someone elsewhere."""
    name = host_name(request.headers.get("Host"))
    return (is_loopback(request.remote) and (name is None or name in LOCAL_NAMES)
            and not any(h in request.headers for h in FORWARDED))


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
    def __init__(self, config: dict, save, port: int = 8080, listening_everywhere: bool = False,
                 key_path: Path | None = None, signins: SignIns | None = None):
        self.config = config
        self._save = save
        self.port = port
        # Started with --host 0.0.0.0: already on the network, nothing to open or close here
        self.listening_everywhere = listening_everywhere
        self.runner: web.AppRunner | None = None
        self._sites: dict[str, web.TCPSite] = {}
        self._fails: dict[str, list[float]] = {}
        self._all_fails: list[float] = []
        self._locked_until = 0.0
        self._firewall: tuple[float, dict] | None = None
        self.error: str | None = None
        # Devices the PiPrompter on this computer vouches for
        self.signins = signins or SignIns(None)
        self.grants = Grants(config, save, key_path, self.signins)
        self._moved = bool(self.signins.folder and config.get("lan_moved"))
        if self._valid(config.get("lan_pin")):
            self._move()
        if not self.trust_localhost and self.grants.key is None:
            log.warning("trust_localhost is off, but there is no host key: this computer's own screen can't get in")
        self._open: dict[Any, web.Request] = {}      # connections that stay open (pictures, events) -> what asked for them
        self._seen = self.signins.sign()

    # ----- settings --------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.config.get("lan_access"))

    @staticmethod
    def _valid(pin: Any) -> bool:
        return PIN_IS.fullmatch(str(pin or "")) is not None

    @property
    def pin(self) -> str | None:
        """The PIN, made at the first need. None if its file has gone or is damaged since: a new one has to be set here."""
        self._move()
        return self.signins.pin()

    def _move(self) -> None:
        """Once: the PIN and the devices from before they were shared. The config file says that it's done, so a
        list that goes missing later is never filled again from an old one."""
        if self._moved:
            return
        had = self.config.get("lan_pin") if self._valid(self.config.get("lan_pin")) else None
        rows = [{"id": d["id"], "name": d["name"], "token_sha256": d["cookie"], "via": "internet" if d["via"] == "internet" else "allowed",
                 "added": int(d["added"] * 1000), "seen": int(d["added"] * 1000), "by": "code"}
                for d in self.config.get("lan_devices", []) if d["via"] != "kiosk"]
        try:
            self.signins.move_in(rows, self.config.get("lan_removed", []), had or new_pin())
        except OSError as exc:
            log.warning("phones: couldn't move to the shared sign-in: %s", exc)     # tried again at the next need, and nobody is in meanwhile
            return
        if had and self.config.get("lan_secret") and self.signins.pin() == had:
            self.config["lan_old"] = {"until": now_ms() + OLD_LASTS, "removed": len(self.signins.removed())}
        self._moved = True
        if self.signins.folder:
            self.config["lan_moved"] = True
        self._mirror(save=True)

    def _mirror(self, save: bool = False) -> None:
        """The config file keeps what it had, less what has been taken away since, for going back to an older version."""
        there = {d["token_sha256"] for d in self.signins.rows()}
        new = {"lan_pin": self.signins.pin() or self.config.get("lan_pin"), "lan_removed": self.signins.removed(),
               "lan_devices": [d for d in self.config.get("lan_devices", []) if d["via"] == "kiosk" or d["cookie"] in there]}
        old = self.config.get("lan_old")
        if old and (now_ms() > old["until"] or len(self.signins.removed()) != old["removed"] or self.signins.pin() != self.config.get("lan_pin")):
            new.update(lan_old=None, lan_secret=None)       # an older version makes itself another
        if save or any(self.config.get(k) != v for k, v in new.items()):
            self.config.update(new)
            self._save()
        self._seen = self.signins.sign()

    async def watch(self) -> None:
        """Another app may let a device in, remove one or change the PIN: whoever is out now is cut off."""
        while True:
            await asyncio.sleep(WATCH)
            old = self.config.get("lan_old")
            if self.signins.sign() != self._seen or (old and now_ms() > old["until"]):
                if self.signins.pin() != self.config.get("lan_pin"):
                    self._unlock()
                self._mirror()
                self._cut()

    def token(self) -> str:
        """What the cookie of every phone that typed the PIN held up to 0.17. "" once that is over."""
        secret, old = self.config.get("lan_secret"), self.config.get("lan_old")
        if not secret or not old or not self.signins.ready() or now_ms() > old["until"] or len(self.signins.removed()) != old["removed"]:
            return ""
        return hmac.new(bytes.fromhex(secret), (self.signins.pin() or "").encode(), hashlib.sha256).hexdigest()

    def locked_for(self) -> int:
        """Seconds until the PIN works again after too many wrong ones from everywhere together, or 0."""
        return max(0, math.ceil(self._locked_until - time.monotonic()))

    def _unlock(self) -> None:
        """The PIN is another one now: what was guessed doesn't count."""
        self._fails.clear()
        self._all_fails.clear()
        self._locked_until = 0.0

    def new_pin(self, keep: str = "") -> str:
        pin = new_pin()
        self._put_pin(pin, keep)
        return pin

    def set_pin(self, pin: str, again: str, keep: str = "") -> str | None:
        """A PIN of the person's own choosing. None if it was changed; else why not. ``keep``: the id of the
        device that changes it, which stays signed in."""
        pin, again = str(pin).strip(), str(again).strip()
        if not PIN_IS.fullmatch(pin):
            return "A PIN is 4 to 8 digits"
        if pin != again:
            return "The two PINs aren't the same"
        self._put_pin(pin, keep)
        return None

    def _put_pin(self, pin: str, keep: str) -> None:
        self._move()
        self.signins.set_pin(pin, [keep] if keep else [])
        self._unlock()
        self.grants.forget_codes()
        self._mirror()
        self._cut()

    def need_pin(self, on: bool) -> None:
        """The suite's switch: whether a phone has to be let in at all."""
        self._move()
        self.signins.need(on)
        self._mirror()
        self._cut()

    def let_in(self, agent: str, via: str = "pin") -> str:
        """The token for a device's cookie, once it is on the list. Raises OSError if it can't be put there."""
        token = new_token()
        self.signins.add(hash_of(token), name_from(agent), via)
        self._seen = self.signins.sign()
        return token

    def remove_device(self, device_id: str) -> bool:
        if not self.grants.remove(device_id):
            return False
        self._mirror()
        self._cut()
        return True

    def _cut(self) -> None:
        """End the pictures and events of those no longer signed in. A moment later, so that the device
        that made the change has its new cookie by the time it connects again."""
        def cut() -> None:
            for transport, request in list(self._open.items()):
                if not self.signed_in(request) and not self.open_to(request):
                    transport.close()
        try:
            asyncio.get_running_loop().call_later(CUT_AFTER, cut)
        except RuntimeError:
            pass      # nothing is being served

    @property
    def trust_localhost(self) -> bool:
        """Whether this computer itself gets in without a PIN (the default). Off, for when a program here
        passes on requests without saying so: then its own screen and programs must show who they are."""
        return self.config.get("trust_localhost", True) is not False

    async def set_enabled(self, on: bool) -> None:
        self.config["lan_access"] = bool(on)
        self.pin  # noqa: B018 - makes sure there is one
        self._save()
        if not on:
            self._cut()
        await self.apply()

    def urls(self) -> list[str]:
        return [f"http://{a}:{self.port}/" for a in lan_addresses()]

    def state(self) -> dict[str, Any]:
        """For this computer's own screen and signed-in devices only (it holds the PIN)."""
        return {"enabled": self.enabled, "pin": self.pin if self.enabled else None,
                "urls": self.urls() if self.enabled else [], "listening": sorted(self._sites),
                "error": self.error, "everywhere": self.listening_everywhere, "devices": self.grants.shown(),
                "locked": self.locked_for(), "needed": self.signins.needed(),
                "broken": self.signins.needed() and (self.pin is None or not self.signins.ready())}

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
        return self.is_host(request) or self.signed_in(request) or self.open_to(request)

    def open_to(self, request: web.Request) -> bool:
        """The suite does without a PIN, and this is a device on the same network. With trust_localhost off, a program
        here may be passing somebody else's requests on without saying so."""
        return (self.enabled and not self.signins.needed() and near(request.remote, request.headers)
                and (self.trust_localhost or not is_loopback(request.remote)))

    def is_host(self, request: web.Request) -> bool:
        """This computer's own screen, or a program on it asking for itself."""
        if not on_this_computer(request):
            return False
        if self.trust_localhost or self.grants.key_fits(request.headers.get(KEY_HEADER, "")):
            return True
        return self.grants.screen(request.cookies.get(OLD_COOKIE, "")) is not None

    @staticmethod
    def cookies(request: web.Request) -> tuple[str, ...]:
        return tuple(c for c in (request.cookies.get(name, "") for name in COOKIES) if c)

    def device(self, request: web.Request) -> dict[str, Any] | None:
        """The row of the device asking, or None."""
        return next((row for c in self.cookies(request) if (row := self.signins.find(c))), None)

    def signed_in(self, request: web.Request) -> bool:
        """Is on the suite's list of devices, whichever app let it in."""
        return self.enabled and self.knows(self.cookies(request))

    def knows(self, cookies: tuple[str, ...]) -> bool:
        old = self.token()
        return any(self.signins.find(c) or (old and hmac.compare_digest(c.encode("utf-8", "replace"), old.encode())) for c in cookies)

    def _own_cookie(self, request: web.Request, resp: web.StreamResponse) -> None:
        """A device that is in by a cookie of an older version gets the suite's: with it, the other apps know it too."""
        device = self.device(request)
        if device:
            self.signins.here(device)
            token = next(c for c in self.cookies(request) if hash_of(c) == device["token_sha256"])
        else:
            try:
                token = self.let_in(request.headers.get("User-Agent", ""))
            except OSError as exc:
                log.warning("phones: no cookie of its own for %s: %s", request.remote, exc)
                return
        give(resp, token)

    def swap(self, remote: str, code: str, here: bool = False) -> tuple[str | None, str]:
        """(the cookie for a code from the PiPrompter, or None; why not)."""
        if not self.enabled and not here:
            return None, "Phone access is turned off on the computer"
        now, who = time.monotonic(), f"code {remote}"
        fails = [t for t in self._fails.get(who, []) if now - t < LOCKOUT]
        if len(fails) >= MAX_TRIES:
            return None, "Too many tries. Wait a minute, or use the PIN"
        cookie = self.grants.swap(code, here, self.enabled)
        self._seen = self.signins.sign()
        if cookie is None:
            self._fails[who] = [*fails, now]
            return None, "That code has been used or is too old"
        self._fails.pop(who, None)
        return cookie, ""

    def try_pin(self, remote: str, pin: str) -> str | None:
        """None if right; else why not."""
        now = time.monotonic()
        if wait := self.locked_for():
            return f"Too many wrong PINs. Try again in {math.ceil(wait / 60)} min, or change the PIN on the computer."
        self._fails = {who: when for who, when in self._fails.items() if now - when[-1] < LOCKOUT}
        fails = [t for t in self._fails.get(remote, []) if now - t < LOCKOUT]
        if len(fails) >= MAX_TRIES:
            return f"Too many wrong PINs. Try again in {int(LOCKOUT - (now - fails[0])) + 1} s."
        if self.enabled and self.pin is None:
            return "The PIN has to be set again on the computer itself"
        if self.enabled and self.signins.pin_fits(pin):
            self._fails.pop(remote, None)
            return None
        fails.append(now)
        self._fails[remote] = fails
        self._all_fails = [*(t for t in self._all_fails if now - t < ALL_WITHIN), now]
        if len(self._all_fails) >= MAX_TRIES_ALL:
            self._all_fails.clear()
            self._locked_until = now + LOCKOUT_ALL
            log.warning("phones: %s wrong PINs: no new sign-ins with the PIN for %s minutes", MAX_TRIES_ALL, LOCKOUT_ALL // 60)
        return "That PIN isn't right" if self.enabled else "Phone access is turned off on the computer"

    def middleware(self):
        @web.middleware
        async def gate(request: web.Request, handler):
            if not self.enabled and not on_this_computer(request):
                # Off means off, also when started with --host 0.0.0.0, where the port stays open
                if request.path.startswith(NOT_PAGES):
                    return web.json_response({"ok": False, "error": OFF, "off": True}, status=403)
                return web.Response(text=OFF_PAGE, content_type="text/html", status=403,
                                    headers={"Cache-Control": "no-store"})
            if "grant" in request.query and request.path in ("/", "/login"):
                return self._with_code(request)
            if request.path.startswith(STAYS_OPEN) and self.allowed(request) and not self.is_host(request):
                self._open[request.transport] = request
                try:
                    return await handler(request)
                finally:
                    self._open.pop(request.transport, None)
            if request.path == "/api/ping":    # "is it running?", and which version
                return await handler(request)
            if request.path == "/" and request.method == "GET" and not self.is_host(request) and self.signed_in(request):
                resp = await handler(request)
                self._own_cookie(request, resp)
                if not self.signins.needed():
                    resp.headers["Content-Security-Policy"] = only_framed_by_us(request.host)
                return resp
            if request.path == "/login" and self.open_to(request):
                view = request.query.get("view", "")
                raise web.HTTPFound(f"/?view={view}" if view in ("glass", "remote") else "/")
            if self.allowed(request) or request.path in OPEN_PATHS or request.path.startswith(OPEN_PREFIXES):
                resp = await handler(request)
                if request.path == "/" and not resp.prepared and not self.signins.needed():
                    resp.headers["Content-Security-Policy"] = only_framed_by_us(request.host)
                return resp
            if request.path.startswith(NOT_PAGES):
                return web.json_response({"ok": False, "error": "Enter the PIN first", "pin": True}, status=401)
            view = request.query.get("view", "")   # the prompter's frame says how big things are: kept past the PIN
            raise web.HTTPFound(f"/login?view={view}" if view in ("glass", "remote") else "/login")
        return gate

    def _with_code(self, request: web.Request) -> web.Response:
        """/?grant=<code>: the code becomes a cookie and leaves the address at once."""
        rest = {k: v for k, v in request.query.items() if k != "grant"}
        cookie = None
        if not self.is_host(request):
            cookie, _why = self.swap(request.remote or "?", request.query["grant"], on_this_computer(request))
        path = "/" if cookie or self.allowed(request) else "/login"
        resp = web.Response(status=302, headers={"Location": str(URL(path).with_query(rest)), "Cache-Control": "no-store",
                                                 "Referrer-Policy": "no-referrer"})
        if cookie:
            self.give_code_cookie(resp, cookie)
        return resp

    def give_code_cookie(self, resp: web.StreamResponse, cookie: str) -> None:
        give(resp, cookie, OLD_COOKIE if self.grants.screen(cookie) else COOKIE)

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
