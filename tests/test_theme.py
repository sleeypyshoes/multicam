"""multicam carries its own copy of the shared GorillaGear theme. It is made in the gorilla-gear-theme repo."""
import hashlib
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "multicam" / "web"


def test_the_theme_copy_is_not_edited_by_hand():
    first, body = (WEB / "gg-theme.css").read_text(encoding="utf-8").split("\n", 1)
    stamp = re.match(r"/\* gorilla-gear-theme \S+ sha256:([0-9a-f]{16})", first)
    assert stamp and hashlib.sha256(body.encode()).hexdigest()[:16] == stamp[1], \
        "gg-theme.css was changed here. Change it in the gorilla-gear-theme repo and copy it in again."


def test_every_theme_name_and_file_used_exists():
    theme = (WEB / "gg-theme.css").read_text(encoding="utf-8")
    known = set(re.findall(r"(--gg-[\w-]+):", theme))
    for page in ("style.css", "login.html"):
        used = set(re.findall(r"var\((--gg-[\w-]+)", (WEB / page).read_text(encoding="utf-8")))
        assert used and used <= known, (page, used - known)
    for name in re.findall(r'url\("([^"]+)"\)', theme):
        assert (WEB / name).exists(), name
