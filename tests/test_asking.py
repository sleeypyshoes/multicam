"""Questions are asked in the page itself (ask() in app.js): inside another site's page, as in the PiPrompter, a browser drops
confirm(), alert() and prompt() without a word, so the button that asks would do nothing."""
import re
from pathlib import Path

import pytest

WEB = Path(__file__).parents[1] / "multicam" / "web"
BUILT_IN = re.compile(r"(?<![\w$.])(?:(?:window|self|globalThis|top|parent)\s*\.\s*)?(?:confirm|alert|prompt)\s*(?:\?\.\s*)?\(")


@pytest.mark.parametrize("name", sorted(p.name for p in [*WEB.glob("*.js"), *WEB.glob("*.html")]))
def test_no_browser_dialogs(name):
    lines = (WEB / name).read_text(encoding="utf-8").splitlines()
    assert not [f"{name}:{n}: {line.strip()[:100]}" for n, line in enumerate(lines, 1) if BUILT_IN.search(line)]


def test_the_check_finds_them():
    for bad in ("if (!confirm(`Sure?`)) return;", "window.alert('x')", "x = prompt ('y')", "() => confirm?.('z')"):
        assert BUILT_IN.search(bad), bad
    for good in ("await ask('Sure?', 'Yes')", "prompter(1)", "this.confirm(1)", "reconfirm('x')"):
        assert not BUILT_IN.search(good), good
