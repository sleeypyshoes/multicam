"""This computer's own IPv4 addresses."""

from __future__ import annotations

import re
import socket
import subprocess
import sys


def _said(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def own_addresses() -> list[str]:
    """All of them, 127.x too. A Mac is asked for its interfaces: it can take several seconds to look its own name up.
    So is Linux: its own name has one address, however many networks it is on (a Pi with a hotspot of its own)."""
    if sys.platform == "darwin":
        return re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", _said("/sbin/ifconfig"), re.M)
    try:
        found = [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        found = []
    if sys.platform == "linux":
        found += [a for a in _said("hostname", "-I").split() if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", a)]
    return list(dict.fromkeys(found))
