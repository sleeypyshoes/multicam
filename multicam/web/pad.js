// Game controller navigation.
//
// Two ways in: a page that shows multicam in a frame (the PiPrompter) passes its controller's
// moves as messages, {type: "multicam-pad", action}; or, when multicam is the whole page, a
// controller plugged into this machine is read directly. Either way a highlight walks the
// buttons and tiles of whatever is on top (a pop-up, a sheet, the focus view, else the grid),
// A presses, B closes the top layer as Escape does. Messages back to the frame's parent:
// {ready} once loaded, {edge: "up"} when up has nowhere to go, {back} when B has nothing to close,
// {mark: true} when the Mark button is pressed (see docs/prompter.md).
// Buttons the PiPrompter keeps for itself (View, Menu, X while recording, both stick presses) are
// never needed here. X is "mark" only when multicam is the whole page; inside the prompter, the
// prompter marks with X itself, and may send {action: "mark"} instead.
(() => {
  "use strict";
  const PICK = 'button, a[href], select, input:not([type="hidden"]), textarea, .tile';
  const LAYERS = ["#quick", "#copySheet", "#logSheet", "#toolSheet", "#picker", "#manager", "#focus"];
  const inFrame = window.parent !== window;
  let cur = null;

  const style = document.createElement("style");
  style.textContent = ".pad-on { outline: 3px solid #f5b942 !important; outline-offset: 2px; border-radius: 6px; }";
  document.head.append(style);

  const shown = (el) => !!el && !el.classList.contains("hidden") && !el.closest(".hidden, [hidden]");
  function layer() {
    for (const id of LAYERS) { const el = document.querySelector(id); if (shown(el)) return el; }
    return document.body;
  }
  function items(scope) {
    return [...scope.querySelectorAll(PICK)].filter((el) => {
      if (el.disabled || !shown(el)) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
    });
  }
  function mark(el) {
    if (cur) cur.classList.remove("pad-on");
    cur = el || null;
    if (!cur) return;
    cur.classList.add("pad-on");
    cur.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  // Where the highlight starts in a layer: what the page itself focused (a pop-up focuses the
  // current value), else the first camera on the grid, else the layer's first control
  function first(scope, list) {
    const focused = scope !== document.body && document.activeElement;
    if (focused && list.includes(focused)) return focused;
    return (scope === document.body && list.find((el) => el.classList.contains("tile"))) || list[0];
  }
  // After A or B the top layer may change (a pop-up opens or closes): highlight something in it
  function settle(scope) {
    setTimeout(() => {
      const now = layer(), list = items(now);
      if (now !== scope || !cur || !list.includes(cur)) mark(first(now, list));
    }, 60);
  }
  function centre(el) { const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }

  // The nearest item that way: distance along the direction, plus twice the distance across it
  function nearest(list, from, dir) {
    const [x, y] = centre(from);
    let best = null, score = Infinity;
    for (const el of list) {
      if (el === from || el.contains(from)) continue;
      const [ex, ey] = centre(el);
      const dx = ex - x, dy = ey - y;
      const along = { up: -dy, down: dy, left: -dx, right: dx }[dir];
      if (along <= 4) continue;
      const across = dir === "up" || dir === "down" ? Math.abs(dx) : Math.abs(dy);
      const s = along + 2 * across;
      if (s < score) { score = s; best = el; }
    }
    return best;
  }
  function tell(msg) { if (inFrame) window.parent.postMessage({ type: "multicam-pad", ...msg }, "*"); }
  const rolling = () => typeof state !== "undefined" && state.cameras.some((c) => c.state.recording);
  function anyOpen() { return !!(typeof state !== "undefined" && state.quick) || LAYERS.some((id) => shown(document.querySelector(id))); }

  function act(action, amount) {
    if (action === "mark" || (action === "x" && !inFrame && rolling())) { if (typeof doMark === "function") doMark(); return; }
    const scope = layer(), list = items(scope);
    if (!cur || !list.includes(cur)) {
      if (action === "b") { back(); return; }
      mark(first(scope, list));
      if (["up", "down", "left", "right"].includes(action)) return;
    }
    if (action === "scroll") { (scope === document.body ? document.scrollingElement : scope).scrollBy(0, amount || 0); return; }
    if (cur && cur.tagName === "SELECT" && (action === "left" || action === "right")) {
      const i = Math.max(0, Math.min(cur.options.length - 1, cur.selectedIndex + (action === "right" ? 1 : -1)));
      if (i !== cur.selectedIndex) { cur.selectedIndex = i; cur.dispatchEvent(new Event("change", { bubbles: true })); }
      return;
    }
    if (["up", "down", "left", "right"].includes(action)) {
      const next = cur && nearest(list, cur, action);
      if (next) mark(next);
      else if (action === "up" && scope === document.body) { mark(null); tell({ edge: "up" }); }
      return;
    }
    if (action === "a" && cur) {
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(cur.tagName)) cur.focus();
      else { cur.click(); settle(scope); }
      return;
    }
    if (action === "b") { back(); settle(scope); }
    if (action === "lb" || action === "rb") {
      // In one camera's view: the next camera. With live switching on, on the grid: cut (see app.js)
      if (typeof state !== "undefined" && state.focusId && typeof stepFocus === "function") stepFocus(action === "rb" ? 1 : -1);
      else if (scope === document.body && typeof liveStep === "function") liveStep(action === "rb" ? 1 : -1);
    }
  }
  function back() {
    if (!anyOpen()) { tell({ back: true }); return; }
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  }

  // From the page that holds multicam in a frame
  window.addEventListener("message", (e) => {
    if (e.source !== window.parent || !e.data || e.data.type !== "multicam-pad") return;
    if (e.data.action === "enter") { const scope = layer(), list = items(scope); mark(cur && list.includes(cur) ? cur : first(scope, list)); return; }
    if (e.data.action === "leave") { mark(null); return; }
    act(String(e.data.action || ""), Number(e.data.amount) || 0);
  });
  tell({ ready: true, version: 1, captions: true, switcher: true });

  // A controller on this machine, when multicam is the whole page
  if (inFrame || !navigator.getGamepads) return;
  // X marks "that went wrong" while recording, as it does in the PiPrompter (which keeps X then)
  const BUTTONS = { 0: "a", 1: "b", 2: "x", 4: "lb", 5: "rb", 12: "up", 13: "down", 14: "left", 15: "right" };
  const was = {};
  let held = null, heldAt = 0;
  function poll(ts) {
    for (const pad of navigator.getGamepads()) {
      if (!pad) continue;
      pad.buttons.forEach((b, i) => {
        const key = pad.index + ":" + i;
        if (b.pressed && !was[key] && BUTTONS[i]) act(BUTTONS[i]);
        was[key] = b.pressed;
      });
      const [x = 0, y = 0] = pad.axes;
      const dir = Math.abs(x) > 0.6 ? (x > 0 ? "right" : "left") : Math.abs(y) > 0.6 ? (y > 0 ? "down" : "up") : null;
      if (dir !== held) { held = dir; heldAt = ts; if (dir) act(dir); }
      else if (dir && ts - heldAt > 350) { heldAt = ts - 200; act(dir); }
      const ry = pad.axes[3] || 0;
      if (Math.abs(ry) > 0.2) act("scroll", ry * 18);
    }
    requestAnimationFrame(poll);
  }
  window.addEventListener("gamepadconnected", () => requestAnimationFrame(poll), { once: true });
})();
