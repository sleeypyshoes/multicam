// Game controller navigation.
//
// Two ways in: a page that shows multicam in a frame (the PiPrompter) passes its controller's
// moves as messages, {type: "multicam-pad", action}; or, when multicam is the whole page, a
// controller plugged into this machine is read directly. Either way a highlight walks the
// buttons and tiles of whatever is on top (a pop-up, a sheet, the focus view, else the page),
// A presses, B closes the top layer as Escape does. Messages back to the frame's parent:
// {ready} once loaded, {edge: "up"} when up has nowhere to go, {back} when B has nothing to close,
// {action: "toast-close"} instead of {back} when the parent shows our messages,
// {mark: true} when the Mark button is pressed (see docs/prompter.md).
// Buttons the PiPrompter keeps for itself (View, Menu, X while recording, both stick presses) are
// never needed here. X is "mark" only when multicam is the whole page; inside the prompter, the
// prompter marks with X itself, and may send {action: "mark"} instead.
//
// How the highlight moves (spatial navigation): it goes to the nearest control that lies wholly
// in the direction pressed, judged by edges, not centres. Controls that line up with the current
// one (share some of its width going up or down, some of its height going left or right) always
// win over ones off to the side, so the highlight never drifts across the page. A camera tile
// counts as its picture only; the strip of buttons under it is a row of its own. So on the grid:
// down goes picture, its strip, the picture below; up goes back the same way, and up from the top
// row reaches the top bar. Where a strip lies on its picture (a phone, a small prompter
// screen) it is the same. Each part of the page (top bar, live bar, pictures, each strip) remembers where you were, and going back into it returns there. Pop-ups wrap top to bottom;
// the page doesn't (up from the top bar hands over to the PiPrompter instead).
//
// Y steps into the quick settings of the highlighted camera (its strip), and Y or B steps back out.
// The strips in the live switcher are only reached that way, so the d-pad still goes straight from
// camera to camera there.
//
// RT jumps to Record all / Stop all from anywhere (closing pop-ups first), so stopping is one
// press away. Inside the PiPrompter that button is the prompter's: pressing it posts {action: "record",
// press: true}. While it isn't shown (an older prompter), RT is passed up as {action: "record"}. In the clean view the
// floating one takes its place: RT, or down from the lowest picture; any other way leaves it again.
// Live switching: the cameras in the switcher keep their places, so the highlight
// stays on the camera you picked after a cut; A on a camera cuts to it (after the countdown, if
// one is set). LB/RB move the highlight to the previous or next camera there without cutting;
// on the grid with live switching off, the first LB/RB turns it on.
(() => {
  "use strict";
  const PICK = 'button, a[href], select, [role="slider"]:not([aria-disabled="true"]), input:not([type="hidden"]), textarea, .tile';
  const LAYERS = ["#ask", "#showMe", "#moreMenu", "#chargePanel", "#quick", "#guideSheet", "#copySheet", "#logSheet", "#sceneSheet", "#lightSheet", "#kitSheet", "#toolSheet", "#picker", "#manager", "#focus", "#focusBar"];
  const DIRS = ["up", "down", "left", "right"];
  const SLACK = 6;   // px two controls may overlap and still count as one beyond the other
  const inFrame = window.parent !== window && !window.IN_STUDIO;
  let cur = null;
  const lastIn = new Map();     // part of the page -> where the highlight was in it
  const lastLayer = new Map();  // layer -> where the highlight was in it

  const style = document.createElement("style");
  style.textContent = ".pad-on { outline: 3px solid var(--focus-ring, #FFD93D) !important; outline-offset: 2px; border-radius: 6px; }";
  document.head.append(style);

  const shown = (el) => !!el && !el.classList.contains("hidden") && !el.closest(".hidden, [hidden]");
  function layer() {
    for (const id of LAYERS) { const el = document.querySelector(id); if (shown(el)) return el; }
    return document.body;
  }
  const layerKey = (scope) => (scope === document.body ? "page" : "#" + scope.id);
  function items(scope) {   // (never the message cards: B closes those)
    return [...scope.querySelectorAll(PICK)].filter((el) => {
      if (el.closest(".toasts") || el.disabled || !shown(el)) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
    });
  }

  // ---------------------------------------------------------------- geometry
  // A tile is its picture; its strip of buttons is separate
  function rect(el) {
    const box = (el.classList.contains("tile") && el.querySelector(".pic")) || el;
    return box.getBoundingClientRect();
  }
  // Which part of the page a control belongs to
  function part(el) {
    if (el.closest(".card-strip")) return "cardstrip:" + el.closest(".switch-item").dataset.cam;
    const strip = el.closest(".tile .bottom");
    if (strip) return "strip:" + (strip.closest(".tile").dataset.id || "");
    if (el.matches(".turn-off")) return "off:" + (homeOf(el)?.dataset.id || "");
    if (el.closest(".topbar")) return "bar";
    if (el.closest(".switch-cards")) return "switcher";
    if (el.closest(".switch-pane")) return "switcher-tools";
    if (el.closest("#grid")) return "grid";
    const panel = el.closest(".panel, .focus-view, .sheet-head, .options, .tabs");
    return panel ? panel.className.split(" ")[0] : "other";
  }
  // Whether b lies beyond a in that direction (edges, with a little slack)
  function beyond(a, b, dir) {
    if (dir === "down") return b.top >= a.bottom - SLACK;
    if (dir === "up") return b.bottom <= a.top + SLACK;
    if (dir === "right") return b.left >= a.right - SLACK;
    return b.right <= a.left + SLACK;
  }
  // How far, and how well lined up: [gap along the direction, gap across it, centre offset across]
  function measure(a, b, dir) {
    const vertical = dir === "up" || dir === "down";
    const along = { down: b.top - a.bottom, up: a.top - b.bottom, right: b.left - a.right, left: a.left - b.right }[dir];
    const [a0, a1, b0, b1] = vertical ? [a.left, a.right, b.left, b.right] : [a.top, a.bottom, b.top, b.bottom];
    const across = Math.max(0, b0 - a1, a0 - b1);
    const centre = Math.abs((b0 + b1) / 2 - (a0 + a1) / 2);
    return [Math.max(0, along), across, centre];
  }
  function score(a, b, dir) {
    const [along, across, centre] = measure(a, b, dir);
    // Lined up beats off to the side, whatever the distance; then nearest, then most centred
    return (across > 0 ? 1e6 + across * 4 : 0) + along + centre * 0.25;
  }
  function nearest(list, from, dir) {
    const a = rect(from);
    let best = null, bestScore = Infinity;
    for (const el of list) {
      if (el === from) continue;
      const b = rect(el);
      if (!beyond(a, b, dir)) continue;
      const s = score(a, b, dir);
      if (s < bestScore) { bestScore = s; best = el; }
    }
    return best;
  }
  // Into another part of the page: where you last were in it, if that is still that way
  function preferRemembered(list, from, best, dir) {
    if (!best || part(best) === part(from)) return best;
    const back = find(lastIn.get(part(best)), list);
    return back && beyond(rect(from), rect(back), dir) ? back : best;
  }
  // In a pop-up, past the last control wraps round to the first in line the other way
  function wrapped(list, from, dir) {
    const opposite = { up: "down", down: "up", left: "right", right: "left" }[dir];
    const a = rect(from);
    let best = null, far = -Infinity;
    for (const el of list) {
      if (el === from) continue;
      const b = rect(el);
      if (!beyond(a, b, opposite)) continue;
      const [along, across] = measure(a, b, opposite);
      if (across > 0) continue;
      if (along > far) { far = along; best = el; }
    }
    return best;
  }

  // ---------------------------------------------------------------- remembering
  // Pages rebuild their buttons, so remember a way to find one again, not only the element
  function describe(el) {
    const tile = el.closest(".tile[data-id]");
    if (el.id) return { sel: "#" + CSS.escape(el.id), el };
    if (tile && el === tile) return { sel: `.tile[data-id="${CSS.escape(tile.dataset.id)}"]`, el };
    if (tile && el.dataset.key) return { sel: `.tile[data-id="${CSS.escape(tile.dataset.id)}"] [data-key="${CSS.escape(el.dataset.key)}"]`, el };
    const item = el.closest(".switch-item");
    if (item && el.dataset.key) return { sel: `.switch-item[data-cam="${CSS.escape(item.dataset.cam)}"] [data-key="${CSS.escape(el.dataset.key)}"]`, el };
    if (el.dataset.tab) return { sel: `button[data-tab="${CSS.escape(el.dataset.tab)}"]`, el };
    return { el };
  }
  function find(memo, list) {
    if (!memo) return null;
    if (memo.el && memo.el.isConnected && list.includes(memo.el)) return memo.el;
    const again = memo.sel && document.querySelector(memo.sel);
    return again && list.includes(again) ? again : null;
  }

  function mark(el) {
    if (cur) cur.classList.remove("pad-on");
    cur = el || null;
    if (!cur) return;
    cur.classList.add("pad-on");
    const memo = describe(cur);
    lastIn.set(part(cur), memo);
    lastLayer.set(layerKey(layer()), memo);
    cur.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  // Where the highlight starts in a layer: what the page itself focused (a pop-up focuses the
  // current value), else where it last was in that layer, else the first camera on the grid,
  // else the layer's first control
  function first(scope, list) {
    const focused = scope !== document.body && document.activeElement;
    if (focused && list.includes(focused)) return focused;
    const back = find(lastLayer.get(layerKey(scope)), list);
    if (back) return back;
    const inTab = scope.id === "focus" && list.find((el) => el.closest(".tab.on"));
    if (inTab) return inTab;   // the settings themselves, not the buttons above them
    return (scope === document.body && list.find((el) => el.classList.contains("tile"))) || list[0];
  }
  // After A or B the top layer may change (a pop-up opens or closes): highlight something in it.
  // The quick picker closes only when the camera has confirmed, so it is watched until then.
  let settling = null;
  function settle(scope) {
    clearTimeout(settling);
    let looks = 0;
    const look = () => {
      if (aim.on) return;   // its button is out of sight until the cross goes: the highlight waits there
      const now = layer(), list = items(now);
      if (now !== scope || !cur || !list.includes(cur)) mark(first(now, list));
      scope = now;
      if (now.id === "quick" && ++looks < 100) settling = setTimeout(look, 100);
    };
    settling = setTimeout(look, 60);
  }

  function tell(msg) { if (inFrame) window.parent.postMessage({ type: "multicam-pad", ...msg }, "*"); }
  const rolling = () => typeof state !== "undefined" && state.cameras.some((c) => c.state.recording);
  function anyOpen() { return !!(typeof state !== "undefined" && state.quick) || LAYERS.some((id) => shown(document.querySelector(id))); }

  // A camera's strip and its picture, from anything in either
  const homeOf = (el) => el?.closest(".tile[data-id], .switch-item");
  const stripOf = (el) => el?.closest(".tile .bottom, .card-strip, .tile .turn-off");   // Turn off belongs with the strip, to its right
  const pictureOf = (home) => (home.classList.contains("tile") ? home : home.querySelector(".switch-card"));
  // Where the highlight goes in a strip it hasn't been in yet: the focus point, when that camera can use it
  const entry = (strip) => strip.find((el) => el.matches(".chip.aim:not([aria-disabled])"));
  function toStrip(list) {
    if (stripOf(cur)) { mark(pictureOf(homeOf(cur))); return; }
    const home = homeOf(cur) || document.querySelector(".tile.on-air") || document.querySelector(".tile[data-id]");
    const strip = home && list.filter((el) => stripOf(el) && homeOf(el) === home && !el.matches(".turn-off"));
    if (strip?.length) mark(find(lastIn.get(part(strip[0])), strip) || entry(strip) || strip[0]);
  }

  function move(scope, list, dir) {
    const inside = cur.closest(".card-strip");
    if (inside) {
      const next = nearest(list.filter((el) => inside.contains(el)), cur, dir);
      if (next) { mark(next); return; }
      if (dir === "up") { mark(pictureOf(homeOf(cur))); return; }
      if (dir !== "down") return;
    }
    // Where the strip lies on its picture (phoneLook) no direction leads to it: down from the picture goes in, up comes out
    if (scope === document.body && (dir === "down" || dir === "up")) {
      const home = cur.closest(".tile[data-id]"), strip = home ? list.filter((el) => el.closest(".tile .bottom") && homeOf(el) === home) : [];
      if (cur === home && dir === "down" && strip.length) {
        const to = find(lastIn.get("strip:" + home.dataset.id), strip) || entry(strip) || (phoneLook() && (strip.find((el) => el.closest(".quick-actions")) || strip[0]));
        if (to) { mark(to); return; }
      }
      if (phoneLook() && strip.includes(cur) && dir === "up" && !nearest(strip, cur, dir)) { mark(home); return; }
    }
    // Turn off lies on the picture: right from the end of that camera's strip, and back. Not passed on the way elsewhere
    const offOf = (el) => homeOf(el)?.querySelector(".turn-off");
    if (cur.matches(".turn-off")) {
      if (dir === "right") return;
      const home = homeOf(cur), strip = list.filter((el) => el.closest(".tile .bottom") && homeOf(el) === home);
      mark(dir === "up" || !strip.length ? home : find(lastIn.get("strip:" + home.dataset.id), strip) || strip[strip.length - 1]);
      return;
    }
    const own = cur.closest(".tile .bottom");
    if (own && dir === "right" && !nearest(list.filter((el) => own.contains(el)), cur, dir) && list.includes(offOf(cur))) { mark(offOf(cur)); return; }
    list = list.filter((el) => !el.matches(".turn-off"));
    const float = list.find((el) => el.id === "recFloat");   // it lies on a picture, so not a matter of what is beyond what
    list = list.filter((el) => !el.closest(".card-strip") && el !== float);
    if (cur === float && float) {
      const pics = list.filter((el) => el.matches(".tile[data-id], .switch-card"));
      const back = dir === "down" ? null : find(lastIn.get("grid"), pics) || find(lastIn.get("switcher"), pics) || pics[0];
      if (back) mark(back);
      return;
    }
    let next = nearest(list, cur, dir);
    if (scope === document.body) next = preferRemembered(list, cur, next, dir);
    else if (!next && (dir === "up" || dir === "down")) next = wrapped(list, cur, dir);
    if (next) mark(next);
    else if (dir === "down" && float) mark(float);
    else if (dir === "up" && scope === document.body) { mark(null); tell({ edge: "up" }); }
  }
  // RT: straight to Record all / Stop all, closing whatever is open over the page
  function toRecordAll() {
    for (let i = 0; i < LAYERS.length + 1 && anyOpen(); i++) {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    }
    setTimeout(() => {
      const list = items(document.body), btn = ["recAllBtn", "recFloat"].map((id) => document.getElementById(id)).find((b) => list.includes(b));
      if (btn) mark(btn);
      else if (inFrame) tell({ action: "record" });
    }, 60);
  }

  function act(action, amount) {
    padSeen();
    keepControls();
    if (action === "mark" || (action === "x" && !inFrame && rolling())) { if (typeof doMark === "function") doMark(); return; }
    if (stick.on && stickPadButton(action)) return;
    if (aim.on && aimAct(action)) { if (!aim.on) settle(layer()); return; }
    if (action === "rt") { toRecordAll(); return; }
    // Nothing open over the page: B closes the newest message first, and the highlight stays put
    if (action === "b" && !anyOpen() && typeof closeNewestToast === "function" && closeNewestToast()) return;
    const scope = layer(), list = items(scope);
    if (!cur || !list.includes(cur)) {
      if (action === "b") { back(); return; }
      mark(first(scope, list));
      if (DIRS.includes(action)) return;
    }
    if (action === "scroll") { (scope === document.body ? document.scrollingElement
      : scope.querySelector(".panel-body, .sheet-body, .options, .manager-body") || scope).scrollBy(0, amount || 0); return; }
    if (cur && cur.tagName === "SELECT" && (action === "left" || action === "right")) {
      const i = Math.max(0, Math.min(cur.options.length - 1, cur.selectedIndex + (action === "right" ? 1 : -1)));
      if (i !== cur.selectedIndex) { cur.selectedIndex = i; cur.dispatchEvent(new Event("change", { bubbles: true })); }
      return;
    }
    // The focus wheel: left and right move it, up and down go past it
    if (cur?.getAttribute("role") === "slider" && (action === "left" || action === "right")) {
      cur.dispatchEvent(new KeyboardEvent("keydown", { key: action === "right" ? "ArrowRight" : "ArrowLeft", bubbles: true }));
      return;
    }
    if (DIRS.includes(action)) { if (cur) move(scope, list, action); return; }
    if (action === "a" && cur) {
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(cur.tagName)) cur.focus();
      else {
        const tile = cur.classList.contains("tile") && cleanHides(cur.dataset.id) ? cur : null;
        cur.click(); settle(scope);
        if (tile && clean.cam === tile.dataset.id) toStrip(items(scope));   // A on a clean picture: straight into its controls
      }
      return;
    }
    if (action === "y") {
      if (scope !== document.body) return;
      const home = homeOf(cur);
      if (liveOn()) {   // in the clean view that camera's settings come up first, and go when you leave them
        if (clean.on) { if (stripOf(cur)) hideControls(); else if (home) showControls(home.dataset.id || home.dataset.cam); }
        if (stripOf(cur)) mark(pictureOf(home)); else toStrip(items(scope));
        return;
      }
      setClean(!clean.on);
      if (home && (stripOf(cur) || !cur.isConnected)) mark(pictureOf(home));
      return;
    }
    if (action === "b" && scope === document.body && stripOf(cur)) { const home = homeOf(cur); hideControls(); mark(pictureOf(home)); return; }
    if (action === "b") { back(); settle(scope); }
    if (action === "lb" || action === "rb") {
      const step = action === "rb" ? 1 : -1;
      // In a camera's settings: the tab before or after. On the page: the next camera in the switcher
      // (A cuts to it), turning live switching on first
      if (scope.id === "focus") {
        stepTab(step);
        const now = items(scope);
        mark(now.find((el) => el.closest(".tab.on")) || now[0]);
      }
      else if (scope === document.body && typeof liveOn === "function") {
        if (!liveOn()) {
          if (state.cameras.length && typeof toggleLive === "function") {
            toggleLive();
            if (typeof toast === "function") toast("Live switching on: pick a camera, A cuts to it");
            setTimeout(() => stepCard(0), 250);
          }
        } else stepCard(step);
      }
    }
  }
  // The highlight to the camera before or after it in the switcher (from elsewhere: next to the live one)
  function stepCard(step) {
    const cards = items(document.body).filter((el) => el.classList.contains("switch-card"));
    if (!cards.length) return;
    let i = cards.indexOf(cur);
    if (i < 0) { i = Math.max(0, cards.findIndex((el) => el.classList.contains("live"))); if (!step) { mark(cards[i]); return; } }
    mark(cards[(i + step + cards.length) % cards.length]);
  }
  function back() {
    // The prompter shows the messages: it closes one, or takes this as {back} when it has none
    if (!anyOpen()) { tell(typeof toasts !== "undefined" && toasts.host ? { action: "toast-close" } : { back: true }); return; }
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  }

  // From the page that holds multicam in a frame
  window.addEventListener("message", (e) => {
    if (e.source !== window.parent || !e.data || e.data.type !== "multicam-pad") return;
    if (e.data.action === "stick") { if (stick.on && !aim.on) stickPad(Number(e.data.x) || 0, Number(e.data.y) || 0, Number(e.data.slide) || 0); else aimStick(e.data.x, e.data.y); return; }
    if (e.data.action === "enter") { const scope = layer(), list = items(scope); mark(cur && list.includes(cur) ? cur : first(scope, list)); return; }
    if (e.data.action === "leave") { closeAim(); mark(null); return; }
    act(String(e.data.action || ""), Number(e.data.amount) || 0);
  });
  tellClean();
  // recordInClean: whether Record will be here in the clean view. A remote takes that view over, and has its own (clean.js)
  tell({ ready: true, version: 7, captions: true, switcher: true, recordButton: true, toasts: true, theme: true, clean: true, focusPoint: true, recordInClean: VIEW !== "remote" });
  // For tests: the pure geometry, on rectangles
  window.__padGeometry = { beyond, measure, score };

  // A controller on this machine, when multicam is the whole page
  if (inFrame || !navigator.getGamepads) return;
  // X marks "that went wrong" while recording, as it does in the PiPrompter (which keeps X then)
  const BUTTONS = { 0: "a", 1: "b", 2: "x", 3: "y", 4: "lb", 5: "rb", 7: "rt", 12: "up", 13: "down", 14: "left", 15: "right" };
  const was = {};
  let held = null, heldAt = 0, steers = null;   // steers: the controller whose stick moves the focus point
  function poll(ts) {
    for (const pad of navigator.getGamepads()) {
      if (!pad) continue;
      pad.buttons.forEach((b, i) => {
        const key = pad.index + ":" + i;
        if (b.pressed && !was[key] && BUTTONS[i]) act(BUTTONS[i]);
        was[key] = b.pressed;
      });
      const [x = 0, y = 0, rx = 0, ry = 0] = pad.axes;
      const dir = Math.abs(x) > 0.6 ? (x > 0 ? "right" : "left") : Math.abs(y) > 0.6 ? (y > 0 ? "down" : "up") : null;
      if (stick.on && !aim.on) {      // both sticks are for moving the camera, the D-pad still goes from button to button
        const [sx, sy] = aimStickOf(rx, ry), [slide] = aimStickOf(x, 0), any = sx || sy || slide;
        if (any || steers === pad.index) { stickPad(sx, sy, slide); steers = any ? pad.index : null; }
        held = null;
        continue;
      }
      if (dir !== held) { held = dir; heldAt = ts; if (dir) act(dir); }
      else if (dir && ts - heldAt > 350) { heldAt = ts - 200; act(dir); }
      if (aim.on) { const [sx, sy] = aimStickOf(rx, ry); if (sx || sy || steers === pad.index) { aimStick(sx, sy); steers = sx || sy ? pad.index : null; } }
      else if (Math.abs(ry) > 0.2) act("scroll", ry * 18);
    }
    requestAnimationFrame(poll);
  }
  window.addEventListener("gamepadconnected", () => requestAnimationFrame(poll), { once: true });
})();
