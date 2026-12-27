"""Multicam's own settings inside GORILLAGEAR Studio's (settings-page.js, in-studio.js): what is there, and that the PIN isn't twice."""

from pathlib import Path

WEB = Path(__file__).parents[1] / "multicam" / "web"
PAGE, APP, SETTINGS, SHARED = ((WEB / n).read_text(encoding="utf-8") for n in ("index.html", "app.js", "settings-page.js", "in-studio.js"))


def test_the_page_has_them_before_it_starts():
    """in-studio.js first of all, and settings-page.js before app.js calls it."""
    scripts = [line.split('src="/static/')[1].split('"')[0] for line in PAGE.splitlines() if '<script src="/static/' in line]
    assert scripts[0] == "in-studio.js"
    assert scripts.index("settings-page.js") < scripts.index("app.js")
    assert APP.index("if (window.ONLY_SETTINGS) initSettingsPage();") < APP.index("window.studioReady?.();")


def test_every_box_it_moves_is_on_the_page():
    """It shows the camera window's own list and form, not copies of them."""
    for box in ("camList", "camForm", "lightCards", "lightAdd", "lanBox"):
        assert f'$("#{box}")' in SETTINGS and PAGE.count(f'id="{box}"') == 1, box


def test_the_search_only_lists_what_has_a_card():
    """Studio opens a setting by its name: each has a card called that."""
    names = [part.split('"')[0] for part in SETTINGS.split('name: "')[1:]]
    assert names and all(f'", "{name}"' in SETTINGS for name in names)


def test_cameras_opens_studios_settings():
    """With a Studio that has the one Settings. Any other keeps this window."""
    assert 'function openManager() {\n  if (window.toStudioSettings?.("cameras")) return;' in APP
    assert "if (one) tell(" in SHARED and "return one; };" in SHARED


def test_it_is_drawn_again_at_every_change():
    """The list and the lights are only drawn while their window is open: here both stay open, whatever Escape does."""
    lights = (WEB / "lights.js").read_text(encoding="utf-8")
    for box in ("manager", "lightSheet"):
        assert f'$("#{box}").classList.remove("hidden");' in SETTINGS
    assert "function closeManager() { if (!window.ONLY_SETTINGS)" in APP
    assert "function closeLights() {\n  if (window.ONLY_SETTINGS) return;" in lights


def test_the_pin_is_only_studios_there():
    """Studio has a row for it, for every part at once."""
    assert "function needSwitch(lan) {\n  if (window.ONLY_SETTINGS) return null;" in APP
    assert "lan.needed && !window.ONLY_SETTINGS" in APP and "!lan.needed || window.ONLY_SETTINGS" in APP
