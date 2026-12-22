#!/usr/bin/env python3
"""Write requirements-pi.lock: the exact Python packages of an install on a Pi, with their hashes from PyPI.

    python scripts/lock-pi.py

To take newer packages, change PINS (try them on a Pi first) and run it again.
"""

import json
import re
import urllib.request
from pathlib import Path

# The Intel wheels are only for trying a release out at GitHub.
# aiohttp and Pillow, bleak and av (the DJI cameras), and what those need. As they run on a Pi 4.
PINS = {"aiohappyeyeballs": "2.7.1", "aiohttp": "3.14.5", "aiosignal": "1.4.0", "attrs": "26.1.0", "av": "19.1.0",
        "bleak": "3.1.0", "dbus-fast": "5.2.0", "frozenlist": "1.8.0", "idna": "3.22", "multidict": "7.3.0",
        "pillow": "13.0.0", "propcache": "0.5.4", "typing-extensions": "", "yarl": "1.25.1"}
FOR_311 = {"av": "18.1.1"}   # Raspberry Pi OS Bookworm has Python 3.11, which newer ones have dropped
WANTED = re.compile(r"-none-any\.whl$|-(cp31[1-9]-cp31[1-9]|cp3\d+-abi3)-manylinux.*(aarch64|x86_64)\.whl$")
OUT = Path(__file__).resolve().parents[1] / "requirements-pi.lock"

lines = ["# Made by scripts/lock-pi.py. Don't edit."]
for name, version, when in [(n, v, ' ; python_version >= "3.12"' if n in FOR_311 else "") for n, v in PINS.items()] + [
        (n, v, ' ; python_version < "3.12"') for n, v in FOR_311.items()]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version + '/' if version else ''}json", timeout=30) as r:
        data = json.load(r)
    hashes = sorted({f["digests"]["sha256"] for f in data["urls"] if WANTED.search(f["filename"])})
    if not any("aarch64" in f["filename"] or f["filename"].endswith("-none-any.whl") for f in data["urls"] if WANTED.search(f["filename"])):
        raise SystemExit(f"{name} {version} has no wheel for the Pi")
    lines.append(f"{name}=={data['info']['version']}{when}" + "".join(f" \\\n    --hash=sha256:{h}" for h in hashes))
OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
print(f"{OUT}: {len(PINS)} packages")
