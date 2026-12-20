"""Self-update from GitHub Releases (Windows desktop app).

With ``update_repo`` ("owner/name") set in config.json, the app looks at
https://api.github.com/repos/<repo>/releases/latest when it starts and every
few hours. If that release is newer than this app, the top bar offers it.
Pressing the button downloads the release zip, checks its size (and sha256
when the release has a ``.sha256`` file), unpacks it to a staging folder and
writes ``pending.json``. Restarting then swaps it in before the app starts
(see selfupdate.py), keeping the previous version as a backup and going back
to it if the new one doesn't start. Files under %USERPROFILE%\\.multicam (the
settings, LUTs, the Sony helper) are never touched.

Only a copy unpacked from a release zip updates itself: a git checkout (a
developer's) is never swapped.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import aiohttp

from . import __version__, selfupdate

log = logging.getLogger(__name__)

API = "https://api.github.com"
CHECK_EVERY = 4 * 3600
FIRST_CHECK = 15            # seconds after start
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
APP_DIR = Path(__file__).resolve().parent.parent


class Updater:
    def __init__(self, config: dict, home: Path | None, port: int = 8080, app_dir: Path = APP_DIR,
                 api: str = API, current: str = __version__, emit: Callable[[dict], None] | None = None):
        self.config = config
        self.home = Path(home) if home else None
        self.port = port
        self.app_dir = Path(app_dir)
        self.api = api.rstrip("/")
        self.current = current
        self.emit = emit
        self.release: dict[str, Any] | None = None
        self.status = "idle"       # idle | checking | downloading | ready | error
        self.error: str | None = None
        self.progress = 0.0
        self.checked: float | None = None
        self._task: asyncio.Task | None = None
        self._busy = asyncio.Lock()
        self.last = self._read_last()

    # ----- where things are ------------------------------------------------------------
    @property
    def repo(self) -> str:
        return str(self.config.get("update_repo") or "").strip()

    @property
    def upd_dir(self) -> Path | None:
        return self.home / "update" if self.home else None

    @property
    def can_apply(self) -> bool:
        """Only a Windows copy unpacked from a release, with a place for the staging folder."""
        return (sys.platform == "win32" and self.upd_dir is not None
                and (self.app_dir / "start-windows.bat").is_file() and not (self.app_dir / ".git").exists())

    def _read_last(self) -> dict | None:
        """How the last update went (written by the swap), shown once after the restart."""
        if not self.upd_dir:
            return None
        f = self.upd_dir / "last.json"
        try:
            last = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return last if time.time() - float(last.get("time", 0)) < 3600 else None

    # ----- state for the screen -----------------------------------------------------------
    @property
    def latest(self) -> str | None:
        return (self.release or {}).get("version")

    @property
    def available(self) -> bool:
        return bool(self.latest and selfupdate.is_newer(self.latest, self.current))

    def state(self) -> dict[str, Any]:
        return {
            "repo": self.repo, "current": self.current, "latest": self.latest, "available": self.available,
            "status": self.status, "error": self.error, "progress": round(self.progress, 2),
            "can_apply": self.can_apply, "checked": self.checked,
            "notes_url": (self.release or {}).get("url"), "last": self.last,
        }

    def _changed(self) -> None:
        if self.emit:
            self.emit({"type": "update", "update": self.state()})

    # ----- background checks -----------------------------------------------------------
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="update-check")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK)
        while True:
            if self.repo:
                try:
                    await self.check()
                except Exception:  # noqa: BLE001 - never let a check stop the loop
                    log.exception("update check failed")
            await asyncio.sleep(CHECK_EVERY)

    async def check(self) -> dict[str, Any]:
        if not REPO_RE.match(self.repo):
            raise selfupdate.UpdateError("Set update_repo to the GitHub repository, like owner/name")
        if self.status in ("downloading",):
            return self.state()
        self.status, self.error = "checking", None
        self._changed()
        try:
            async with aiohttp.ClientSession(headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": "multicam-viewer-updater"}) as s:
                async with s.get(f"{self.api}/repos/{self.repo}/releases/latest",
                                 timeout=aiohttp.ClientTimeout(total=20)) as r:
                    if r.status == 404:
                        raise selfupdate.UpdateError(f"No releases found for {self.repo}")
                    if r.status != 200:
                        raise selfupdate.UpdateError(f"GitHub answered {r.status}")
                    data = await r.json(content_type=None)
            self.release = pick_assets(data)
            self.checked = time.time()
            self.status = "ready" if self._staged_version() == self.latest and self.available else "idle"
            log.info("update check: latest %s, this is %s", self.latest, self.current)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            self.status, self.error = "error", f"Couldn't reach GitHub ({exc.__class__.__name__})"
        except selfupdate.UpdateError as exc:
            self.status, self.error = "error", str(exc)
        self._changed()
        return self.state()

    def _staged_version(self) -> str | None:
        if not self.upd_dir:
            return None
        try:
            return json.loads((self.upd_dir / "pending.json").read_text(encoding="utf-8")).get("version")
        except (OSError, ValueError):
            return None

    # ----- download and stage ---------------------------------------------------------
    async def download(self) -> dict[str, Any]:
        """Fetch, verify and unpack the latest release; it's swapped in at the next start."""
        if not self.can_apply:
            raise selfupdate.UpdateError("This copy can't update itself (only the Windows app from a release zip can)")
        if not self.available or not self.release or not self.release.get("zip"):
            raise selfupdate.UpdateError("No newer release to download")
        async with self._busy:
            rel = self.release
            upd = self.upd_dir
            upd.mkdir(parents=True, exist_ok=True)
            zip_path = upd / "download.zip"
            self.status, self.error, self.progress = "downloading", None, 0.0
            self._changed()
            try:
                async with aiohttp.ClientSession(headers={"User-Agent": "multicam-viewer-updater"}) as s:
                    expected = None
                    if rel.get("sha256_url"):
                        async with s.get(rel["sha256_url"], timeout=aiohttp.ClientTimeout(total=30)) as r:
                            if r.status != 200:
                                raise selfupdate.UpdateError(f"Couldn't get the checksum ({r.status})")
                            expected = (await r.text()).split()[0].strip().lower()
                    await self._fetch(s, rel["zip"], rel.get("size"), zip_path)
                got = await asyncio.to_thread(selfupdate.sha256_file, zip_path)
                if expected and got != expected:
                    raise selfupdate.UpdateError("The download doesn't match its checksum, so it wasn't used")
                version = await asyncio.to_thread(selfupdate.zip_version, zip_path)
                if version != rel["version"]:
                    raise selfupdate.UpdateError(f"The zip holds v{version}, not v{rel['version']}")
                staged = await asyncio.to_thread(selfupdate.safe_extract, zip_path, upd / "staged")
                # The swap runs from a copy of this version's selfupdate.py, outside the app folder
                shutil.copyfile(Path(selfupdate.__file__), upd / "apply_update.py")
                (upd / "pending.json").write_text(json.dumps({
                    "version": version, "from": self.current, "staged": str(staged),
                    "app_dir": str(self.app_dir), "port": self.port, "sha256": got}, indent=2), encoding="utf-8")
                zip_path.unlink(missing_ok=True)
                self.status, self.progress = "ready", 1.0
                log.info("update v%s downloaded and verified (sha256 %s)", version, got)
            except selfupdate.UpdateError as exc:
                self.status, self.error = "error", str(exc)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                self.status, self.error = "error", f"Download failed ({exc.__class__.__name__}: {exc})"
            finally:
                if self.status != "ready":
                    zip_path.unlink(missing_ok=True)
                self._changed()
            return self.state()

    async def _fetch(self, s: aiohttp.ClientSession, url: str, size: int | None, dest: Path) -> None:
        got = 0
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=60)) as r:
            if r.status != 200:
                raise selfupdate.UpdateError(f"Download failed (GitHub answered {r.status})")
            total = size or r.content_length
            with open(dest, "wb") as f:
                async for chunk in r.content.iter_chunked(1 << 16):
                    got += len(chunk)
                    if got > selfupdate.MAX_ZIP:
                        raise selfupdate.UpdateError("The download is far bigger than expected")
                    f.write(chunk)
                    if total:
                        p = min(0.99, got / total)
                        if p - self.progress >= 0.05:
                            self.progress = p
                            self._changed()
        if size and got != size:
            raise selfupdate.UpdateError(f"The download is incomplete ({got} of {size} bytes)")

    # ----- restart -------------------------------------------------------------------
    def restart(self) -> None:
        """Start start-windows.bat, which waits for this app to quit and swaps the update in."""
        if self._staged_version() is None:
            raise selfupdate.UpdateError("No update is ready")
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen(["cmd", "/c", str(self.app_dir / "start-windows.bat")], cwd=str(self.app_dir),
                         creationflags=flags, env={k: v for k, v in os.environ.items() if k != "MULTICAM_UPDATING"})


def pick_assets(data: dict) -> dict[str, Any]:
    """From a GitHub release: its version, the app zip and its .sha256, if any."""
    tag = str(data.get("tag_name") or data.get("name") or "")
    if not selfupdate.parse_version(tag):
        raise selfupdate.UpdateError(f"The latest release's tag ({tag or 'none'}) isn't a version number")
    assets = data.get("assets") or []
    zips = [a for a in assets if str(a.get("name", "")).lower().endswith(".zip")]
    zips.sort(key=lambda a: not str(a.get("name", "")).startswith(selfupdate.RELEASE_ROOT))
    z = zips[0] if zips else None
    sha = None
    if z:
        sha = next((a for a in assets if a.get("name") in (z["name"] + ".sha256", z["name"][:-4] + ".sha256")), None)
    return {
        "version": tag.lstrip("vV"),
        "url": data.get("html_url"),
        "zip": z.get("browser_download_url") if z else None,
        "size": int(z["size"]) if z and z.get("size") else None,
        "sha256_url": sha.get("browser_download_url") if sha else None,
    }
