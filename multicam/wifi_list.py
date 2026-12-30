"""Names of Wi-Fi networks to choose from in the "Add camera" screen. Never reads passwords.

Windows only lets an app list nearby networks when Location is on in its privacy settings, so the
network in use and the networks saved on this computer are offered as well.
"""

from __future__ import annotations

import re
import subprocess
import sys
from typing import Any

# cameras' own hotspots: never a network for a camera to join
CAMERA_HOTSPOT = re.compile(r"^(DIRECT-|Osmo|OSMO|DJI)")


def _run(*command: str, wait: float = 12) -> str:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        done = subprocess.run(command, capture_output=True, timeout=wait, stdin=subprocess.DEVNULL, **flags)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""


def parse_nearby(text: str) -> dict[str, int]:
    """{name: signal %} from `netsh wlan show networks mode=bssid`, whatever the Windows language."""
    found: dict[str, int] = {}
    name = ""
    for line in text.splitlines():
        if m := re.match(r"SSID \d+\s*:\s*(.*)", line):
            name = m[1].strip()
            if name:
                found.setdefault(name, 0)
        elif name and (m := re.search(r":\s*(\d+)%", line)):
            found[name] = max(found[name], int(m[1]))
    return found


def parse_saved(text: str) -> list[str]:
    return [m[1].strip() for line in text.splitlines() if (m := re.match(r"\s{2,}\S.*?:\s(.+)$", line))]


def _windows() -> tuple[str, dict[str, int], list[str], bool]:
    text = _run("netsh", "wlan", "show", "networks", "mode=bssid")
    nearby = parse_nearby(text)
    saved = parse_saved(_run("netsh", "wlan", "show", "profiles"))
    current = _run("powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                   "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                   "Get-NetConnectionProfile | Where-Object { (Get-NetAdapter -InterfaceIndex $_.InterfaceIndex)"
                   ".PhysicalMediaType -like '*802.11*' } | Select-Object -First 1 -ExpandProperty Name").strip()
    if current not in saved:                        # Windows numbers repeats: "Home 5" is the network "Home"
        base = re.sub(r" \d+$", "", current)
        current = base if base in saved else ""
    return current, nearby, saved, not text


def _hotspots() -> list[str]:
    """The networks this computer makes itself (Linux). A scan needn't show them: a radio that is one doesn't hear itself."""
    found = []
    for line in _run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show", "--active").splitlines():
        uuid, _, kind = line.partition(":")
        if kind == "802-11-wireless":
            mode, _, name = _run("nmcli", "-e", "no", "-g", "802-11-wireless.mode,802-11-wireless.ssid", "connection", "show", uuid).partition("\n")
            if mode.strip() == "ap" and name.strip("\n"):
                found.append(name.strip("\n"))
    return found


def _radios() -> list[str]:
    """This computer's Wi-Fi adapters (Linux)."""
    rows = [line.split(":", 1) for line in _run("nmcli", "-t", "-f", "DEVICE,TYPE", "device").splitlines()]
    return [row[0] for row in rows if len(row) == 2 and row[1] == "wifi"]


def _makes_a_network(device: str) -> bool:
    connection = _run("nmcli", "-e", "no", "-g", "GENERAL.CONNECTION", "device", "show", device).strip("\n")
    return bool(connection) and _run("nmcli", "-g", "802-11-wireless.mode", "connection", "show", connection).strip() == "ap"


def _search() -> bool:
    """Has each adapter look for networks, but one that runs a hotspot. False if one of them didn't finish."""
    return all([bool(_run("nmcli", "device", "wifi", "list", "ifname", device, "--rescan", "yes", wait=30))
                for device in _radios() if not _makes_a_network(device)])


def _linux() -> tuple[str, dict[str, int], list[str], bool]:
    """
    What NetworkManager already knows, at once. nmcli searches by itself if that is old, which took so long on a Pi that
    nothing was listed at all, and an adapter leaves its network to listen: the cameras' pictures stop meanwhile (_search).
    """
    nearby: dict[str, int] = {}
    current = ""
    for line in _run("nmcli", "-t", "-f", "IN-USE,SIGNAL,SSID", "device", "wifi", "list", "--rescan", "no").splitlines():
        used, signal, name = (line.split(":", 2) + ["", ""])[:3]
        name = name.replace("\\:", ":")
        if name:
            nearby[name] = max(nearby.get(name, 0), int(signal or 0))
            current = name if used == "*" else current
    return current, nearby, [], False


def networks(look: bool = False) -> dict[str, Any]:
    """{"networks": [{"name", "signal", "current", "nearby"}], "blocked": nearby search not allowed}. `look`: search for more first (Linux); "missed": it didn't finish."""
    missed = look and sys.platform == "linux" and not _search()
    current, nearby, saved, blocked = _windows() if sys.platform == "win32" else _linux()
    own = _hotspots() if sys.platform == "linux" else []      # first: a camera there is always in reach
    names = own + ([current] if current else []) + sorted(nearby, key=lambda n: -nearby[n]) + sorted(saved, key=str.lower)
    return {"blocked": blocked, "missed": missed, "networks": [
        {"name": n, "signal": nearby.get(n), "current": n == current, "nearby": n in nearby or n in own, **({"own": True} if n in own else {})}
        for n in dict.fromkeys(names) if not CAMERA_HOTSPOT.match(n)]}
