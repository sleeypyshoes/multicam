"""Controller navigation (web/pad.js): the messages a page holding multicam in a frame relies on."""
from pathlib import Path

PAD = (Path(__file__).parents[1] / "multicam" / "web" / "pad.js").read_text(encoding="utf-8")
PAGE = (Path(__file__).parents[1] / "multicam" / "web" / "index.html").read_text(encoding="utf-8")


def test_loaded_after_app_js():
    assert PAGE.index('src="/static/app.js"') < PAGE.index('src="/static/pad.js"')


def test_only_its_parent_can_drive_it():
    assert 'if (e.source !== window.parent || !e.data || e.data.type !== "multicam-pad") return;' in PAD


def test_it_says_when_it_is_ready_and_when_it_has_nowhere_to_go():
    assert 'tell({ ready: true, version: 1, captions: true, switcher: true });' in PAD
    assert 'tell({ edge: "up" });' in PAD
    assert 'if (!anyOpen()) { tell({ back: true }); return; }' in PAD


def test_b_closes_the_top_layer_as_escape_does():
    assert 'new KeyboardEvent("keydown", { key: "Escape", bubbles: true })' in PAD


def test_a_controller_on_this_machine_only_when_multicam_is_the_whole_page():
    assert "if (inFrame || !navigator.getGamepads) return;" in PAD


def test_x_marks_only_when_multicam_is_the_whole_page():
    # Inside the PiPrompter, X while recording is the prompter's own mark; it may send "mark" instead
    assert 'if (action === "mark" || (action === "x" && !inFrame && rolling())) {' in PAD
    assert '2: "x"' in PAD


def test_lb_and_rb_cut_when_live_switching_is_on():
    assert 'else if (scope === document.body && typeof liveStep === "function") liveStep(action === "rb" ? 1 : -1);' in PAD
    assert '"#logSheet"' in PAD


def test_buttons_the_prompter_keeps_are_not_used():
    # View, Menu and both stick presses belong to the PiPrompter (HANDOVER-multicam-freestyle.md)
    for action in ('"menu"', '"ls"', '"rs"', '"view"'):
        assert action not in PAD
