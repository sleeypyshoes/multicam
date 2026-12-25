"""This computer's own IPv4 addresses."""

from __future__ import annotations

import re
import socket
import subprocess
import sys


def own_addresses() -> list[str]:
    """All of them, 127.x too. A Mac is asked for its interfaces: it can take several seconds to look its own name up."""
    try:
        if sys.platform == "darwin":
            said = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=5).stdout
            return re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", said, re.M)
        return [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except (OSError, subprocess.SubprocessError):
        return []
