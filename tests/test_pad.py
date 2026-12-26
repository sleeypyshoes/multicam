"""Controller navigation (web/pad.js): the messages a page holding multicam in a frame relies on."""
from pathlib import Path

from multicam import API_VERSION

PAD = (Path(__file__).parents[1] / "multicam" / "web" / "pad.js").read_text(encoding="utf-8")
PAGE = (Path(__file__).parents[1] / "multicam" / "web" / "index.html").read_text(encoding="utf-8")


def test_loaded_after_app_js():
    assert PAGE.index('src="/static/app.js"') < PAGE.index('src="/static/pad.js"')


def test_only_its_parent_can_drive_it():
    assert 'if (e.source !== window.parent || !e.data || e.data.type !== "multicam-pad") return;' in PAD


def test_it_says_when_it_is_ready_and_when_it_has_nowhere_to_go():
    # the same contract version as GET /api/ping (docs/prompter.md)
    assert f'tell({{ ready: true, version: {API_VERSION}, captions: true, switcher: true, recordButton: true, toasts: true, theme: true, clean: true, focusPoint: true, recordInClean: VIEW !== "remote" }});' in PAD
    assert 'tell({ edge: "up" });' in PAD
    assert ': { back: true }); return; }' in PAD


def test_b_closes_the_top_layer_as_escape_does():
    assert 'new KeyboardEvent("keydown", { key: "Escape", bubbles: true })' in PAD


def test_a_controller_on_this_machine_only_when_multicam_is_the_whole_page():
    assert "if (inFrame || !navigator.getGamepads) return;" in PAD


def test_x_marks_only_when_multicam_is_the_whole_page():
    # Inside the PiPrompter, X while recording is the prompter's own mark; it may send "mark" instead
    assert 'if (action === "mark" || (action === "x" && !inFrame && rolling())) {' in PAD
    assert '2: "x"' in PAD


def test_lb_and_rb_pick_a_camera_in_the_switcher():
    # LB/RB move the highlight between the switcher's cameras; A cuts. Off, the first press turns it on
    assert "} else stepCard(step);" in PAD
    assert "toggleLive();" in PAD
    assert '"#logSheet"' in PAD


def test_buttons_the_prompter_keeps_are_not_used():
    # View, Menu and both stick presses belong to the PiPrompter (HANDOVER-multicam-freestyle.md)
    for action in ('"menu"', '"ls"', '"rs"', '"view"'):
        assert action not in PAD


def test_rt_jumps_to_record_all():
    assert 'if (action === "rt") { toRecordAll(); return; }' in PAD
    assert '7: "rt"' in PAD
    assert '["recAllBtn", "recFloat"]' in PAD
    # Inside an older PiPrompter that button isn't there: the press is passed up (e2e_pad.py does both)
    assert 'else if (inFrame) tell({ action: "record" });' in PAD


def test_a_tile_is_its_picture_for_moving_about():
    assert 'el.classList.contains("tile") && el.querySelector(".pic")' in PAD


def test_the_top_bar_keeps_its_layout_while_recording():
    css = (Path(__file__).parents[1] / "multicam" / "web" / "style.css").read_text(encoding="utf-8")
    assert ".mark-btn.off { visibility: hidden; }" in css
    assert ".top-actions .rec-all { margin-left: 6px; width: 12em; padding: 0; }" in css
    assert "font-variant-numeric: tabular-nums" in css
    assert 'class="btn mark-btn off" id="markBtn"' in PAGE


def test_the_highlight_is_inside_a_picture_in_the_clean_view():
    css = (Path(__file__).parents[1] / "multicam" / "web" / "style.css").read_text(encoding="utf-8")
    # Nothing may come after these for a tile's border in the clean view: recording's red alone would hide the highlight
    assert ".clean .tile.pad-on::after { box-shadow: inset 0 0 0 4px var(--focus-ring); }" in css
    assert ".clean .tile.pad-on.recording::after { box-shadow: inset 0 0 0 4px var(--focus-ring), inset 0 0 0 7px var(--rec); }" in css
