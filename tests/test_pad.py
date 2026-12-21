"""Controller navigation (web/pad.js): the messages a page holding multicam in a frame relies on."""
from pathlib import Path

PAD = (Path(__file__).parents[1] / "multicam" / "web" / "pad.js").read_text(encoding="utf-8")
PAGE = (Path(__file__).parents[1] / "multicam" / "web" / "index.html").read_text(encoding="utf-8")


def test_loaded_after_app_js():
    assert PAGE.index('src="/static/app.js"') < PAGE.index('src="/static/pad.js"')


def test_only_its_parent_can_drive_it():
    assert 'if (e.source !== window.parent || !e.data || e.data.type !== "multicam-pad") return;' in PAD


def test_it_says_when_it_is_ready_and_when_it_has_nowhere_to_go():
    assert 'tell({ ready: true, version: 1 });' in PAD
    assert 'tell({ edge: "up" });' in PAD
    assert 'if (!anyOpen()) { tell({ back: true }); return; }' in PAD


def test_b_closes_the_top_layer_as_escape_does():
    assert 'new KeyboardEvent("keydown", { key: "Escape", bubbles: true })' in PAD


def test_a_controller_on_this_machine_only_when_multicam_is_the_whole_page():
    assert "if (inFrame || !navigator.getGamepads) return;" in PAD
