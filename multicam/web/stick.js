// The screen for moving a camera that stands on a gimbal, a slider or both ("Camera on it", kit.js): its picture as big as it goes.
// One stick slides it, the other pans and tilts it. How far one is pushed is how fast it goes, up to the speed that is set. It says so
// again and again while it is held, and Multicam stops the device by itself when that ends (kit/moves.py). Under the picture is
// its move, position by position (timeline.js). The keyboard and a controller do the same while it is open.
"use strict";

const STICK_AGAIN = 120;      // ms between two messages while it is pushed
const STICK_DEAD = 0.08, STICK_CURVE = 1.6;      // gently pushed goes slowly, for the last bit
const STICK_SPEEDS = [2, 5, 10, 20, 30, 50, 75, 100];
const STICK_HOLD = 600;       // ms on a place's button to keep another place there
const SWIPE_FULL = 40, SWIPE_END = 160;      // two fingers on a touchpad: how much is all the way, and ms without more that is letting go
const STICK_PORTRAIT = matchMedia("(max-aspect-ratio: 1/1)");      // it is under the picture then, not over it
// pushed: who pushes what, each {x, y: pan and tilt, s: slide}, -1 to 1. moving: the devices that were told so. took: it opened the large view
const stick = { on: "", pushed: new Map(), moving: new Set(), timer: null, took: false };

const stickMovers = (camId) => (IN_FRAME && PRACTICE ? [] : kit.devices.filter((d) => d.camera === camId && kitMoves(d)));
/** What pans and tilts, and what slides: each [device, axis]. With a gimbal on a slider's own pan head it is the gimbal that pans. */
function stickAxes(movers) {
  const all = movers.flatMap((d) => d.axes.map((a) => [d, a])), y = all.find(([, a]) => a.key === "tilt");
  const pans = all.filter(([, a]) => a.key === "pan"), x = pans.find(([d]) => d === y?.[0]) || pans[0];
  const others = all.filter(([, a]) => !["pan", "tilt", "roll"].includes(a.key));
  return { x: x || (y ? undefined : others[1]), y, s: others[0] };
}
function stickCurve(x, y) {
  const far = Math.min(1, Math.hypot(x, y));
  if (far <= STICK_DEAD) return [0, 0];
  const fast = ((far - STICK_DEAD) / (1 - STICK_DEAD)) ** STICK_CURVE, size = Math.hypot(x, y);
  return [(x / size) * fast, (y / size) * fast];
}

// ----- open and closed
function openStick(camId) {
  if (stick.on === camId) return closeStick();
  if (aim.on) closeAim();
  closeStick();
  closeQuick(); closeFocusBar();
  stick.on = camId;
  stick.took = state.focusId !== camId;
  if (stick.took) openFocus(camId);
  lendStick(true);
  placeStick();
  renderAll();
}
function closeStick() {
  if (!stick.on) return;
  stickRest();
  const took = stick.took && state.focusId === stick.on;
  Object.assign(stick, { on: "", took: false });
  Object.assign(line, { menu: false, picked: null, after: null, drag: null });
  document.body.append(stickBox, moveHead, moveBar);
  $("#focus").classList.remove("moving");
  lendStick(false);
  if (took) closeFocus();
  renderAll();
}
let stickBox = null, moveHead = null, moveBar = null, moveOff = null, stickShape = "";
/** Puts it over the large view of its camera, or under it on a screen held upright, with what the camera stands on now. */
function placeStick() {
  if (!stick.on) return;
  const movers = stickMovers(stick.on);
  if (state.focusId !== stick.on || !movers.length) return closeStick();
  const host = STICK_PORTRAIT.matches ? $(".focus-box") : $(".focus-side");
  $("#focus").classList.add("moving");
  if (moveBar.parentElement !== $(".focus-box")) $(".focus-box").append(moveHead, moveBar);
  if (stickBox.parentElement !== host) { stickRest(); host.append(stickBox); }
  const shape = JSON.stringify(movers.map((d) => [d.id, d.name, d.device, d.axes]));
  if (shape !== stickShape) { stickRest(); stickShape = shape; stickBox.replaceChildren(...stickParts(movers)); }
  showStick(movers);
}
function showStick(movers) {
  fill(moveHead.querySelector(".rigs"), [stick.on, rigs().map((c) => [c.id, c.name, rigPlays(c.id)])], rigTabs);
  setText(stickBox.querySelector(".stick-tools output"), `${movers[0].speed}%`);
  const off = movers.filter((d) => d.off);
  setText(moveOff, off.map((d) => `${d.name}: ${d.off}`).join(". "));
  moveOff.classList.toggle("hidden", !off.length);
  showTimeline(movers);
  stickBox.querySelector(".stick-spots").classList.toggle("hidden", !movers.some((d) => d.spots.some(Boolean)));      // keys 1 to 4 keep the first ones
  stickBox.querySelectorAll(".stick-spot").forEach((b, i) => {
    const kept = movers.some((d) => d.spots[i]);
    b.classList.toggle("kept", kept);
    b.title = kept ? `Go to place ${i + 1}. Hold it to keep another place there` : `Keep this place as ${i + 1}`;
    b.setAttribute("aria-label", b.title);
  });
}

// ----- moving
function stickNow() {
  const sum = (key) => Math.max(-1, Math.min(1, [...stick.pushed.values()].reduce((n, p) => n + (p[key] || 0), 0)));
  return { x: sum("x"), y: sum("y"), s: sum("s") };
}
function stickSays() {
  const now = stickNow(), { x, y, s } = stickAxes(stickMovers(stick.on)), [sx, sy] = stickCurve(now.x, now.y), ways = new Map();
  const push = (e, way) => { if (e) { if (!ways.has(e[0].id)) ways.set(e[0].id, {}); ways.get(e[0].id)[e[1].key] = Math.round(way * 1000) / 1000; } };
  push(x, sx);
  push(y, -sy);      // up on the screen is up
  push(s, stickCurve(now.s, 0)[0]);
  for (const [id, w] of ways) {
    const pushed = Object.values(w).some(Boolean);
    if (!pushed && !stick.moving.delete(id)) continue;      // it stands still already
    if (pushed) stick.moving.add(id);
    oneByOne(`${id} stick`, async () => { if (!(await kitApi("POST", `/${id}/drive`, { ways: w })) && stick.timer) stickRest(); });
  }
}
/** part: {x?, y?, s?}, or null when that hand, the keyboard or the controller lets go. */
function stickPush(from, part) {
  if (part && Object.values(part).some(Boolean)) stick.pushed.set(from, part); else if (!stick.pushed.delete(from)) return;
  drawStick();
  if (!stick.pushed.size) return stickRest();
  if (stick.timer) return;
  stick.timer = setInterval(() => { if (document.hidden || !stick.on) stickRest(); else stickSays(); }, STICK_AGAIN);
  stickSays();
}
function stickRest() {
  stick.pushed.clear();
  stickKeys.clear();
  if (!stick.timer) return;
  clearInterval(stick.timer);
  stick.timer = null;
  stickSays();      // all 0: it stops
  drawStick();
}
/** The controller's sticks, -1 to 1, without their dead zones. The left one slides. */
const stickPad = (x, y, s = 0) => stickPush("pad", { x, y, s });
function drawStick() {
  const { x, y, s } = stickNow(), far = Math.max(1, Math.hypot(x, y));
  for (const [name, kx, ky] of [[".stick-base", x / far, y / far], [".stick-lever", s, 0]]) {
    const handle = stickBox.querySelector(name);
    if (!handle) continue;
    handle.firstElementChild.style.transform = `translate(calc(-50% + ${kx} * var(--reach)), calc(-50% + ${ky} * var(--reach)))`;
    handle.classList.toggle("on", !!(kx || ky));
  }
}
function stickHandle(className, label, says, slides, both) {
  const name = slides ? "slide" : "turn", part = (x, y) => (slides ? { s: x } : { x, y });
  let swipe = null;
  const push = (e) => {
    const r = handle.getBoundingClientRect(), way = (v, from, size) => ((v - from) / size - .5) / (slides ? .38 : .32);
    const x = way(e.clientX, r.left, r.width), y = both ? way(e.clientY, r.top, r.height) : 0, far = Math.max(1, Math.hypot(x, y));
    stickPush(name, part(x / far, y / far));
  };
  const end = () => stickPush(name, null);
  const handle = el("div", { class: className, role: "application", "aria-label": label,
    onpointerdown: (e) => { if (e.button) return; handle.setPointerCapture(e.pointerId); push(e); },
    onpointermove: (e) => { if (handle.hasPointerCapture(e.pointerId)) push(e); },
    onpointerup: end, onpointercancel: end, onlostpointercapture: end }, el("span", { class: "stick-knob" }));
  handle.addEventListener("wheel", (e) => {      // two fingers on a touchpad push it along with them
    e.preventDefault();
    if (e.ctrlKey) return;
    const to = (d) => Math.max(-1, Math.min(1, -d / SWIPE_FULL));
    stickPush(`${name} swipe`, part(to(slides && !e.deltaX ? e.deltaY : e.deltaX), both ? to(e.deltaY) : 0));
    clearTimeout(swipe);
    swipe = setTimeout(() => stickPush(`${name} swipe`, null), SWIPE_END);
  }, { passive: false });
  return el("div", { class: "stick-main" }, handle, el("span", { class: "stick-label" }, el("b", {}, label), el("span", { class: "stick-keys" }, says)));
}

// ----- the keyboard, for as long as it is open
const STICK_KEYS = { ArrowLeft: { x: -1 }, ArrowRight: { x: 1 }, ArrowUp: { y: -1 }, ArrowDown: { y: 1 }, a: { s: -1 }, d: { s: 1 } };
/** Escape closes what is open on it first. */
function stickBack() {
  if (!line.menu && line.picked === null && line.after === null) return closeStick();
  Object.assign(line, { menu: false, picked: null, after: null });
  placeStick();
}
const stickKeys = new Set();
const stickKey = (e) => (e.key.length === 1 ? e.key.toLowerCase() : e.key);
function pushKeys() {
  const sum = (key) => [...stickKeys].reduce((n, k) => n + (STICK_KEYS[k][key] || 0), 0);
  stickPush("keys", { x: sum("x"), y: sum("y"), s: sum("s") });
}
function stickKeyDown(e) {
  if (!stick.on || e.ctrlKey || e.metaKey || e.altKey || layerOpenOver()) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.key !== "Escape") return;
  const key = stickKey(e), movers = stickMovers(stick.on);
  const does = STICK_KEYS[key] ? () => { stickKeys.add(key); pushKeys(); }
    : { Escape: stickBack, " ": () => playStick(movers), k: () => stickFrame(movers), "+": () => stickFaster(1), "=": () => stickFaster(1), "-": () => stickFaster(-1),
      1: () => stickSpot(0), 2: () => stickSpot(1), 3: () => stickSpot(2), 4: () => stickSpot(3) }[key];
  if (!does) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (!e.repeat) does();
}
function stickKeyUp(e) {
  if (e.key === " " && stick.on && !/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) e.preventDefault();      // or it presses the button that has the focus too
  if (stickKeys.delete(stickKey(e))) pushKeys();
}
/** The controller's own buttons while it is open: X adds a position, Y plays or stops. True if it was one of them. */
function stickPadButton(action) {
  if (!stick.on || layerOpenOver()) return false;
  if (action === "x") stickFrame(stickMovers(stick.on)); else if (action === "y") playStick(stickMovers(stick.on)); else return false;
  return true;
}
const layerOpenOver = () => !!document.querySelector(".sheet-backdrop:not(.hidden), #ask:not(.hidden)");

// ----- its parts
const stickAll = (send) => Promise.all(stickMovers(stick.on).map((d) => send(d.id, d)));
const stopAllHere = () => { stickRest(); stickAll((id) => kitApi("POST", `/${id}/stop`, {})); };
function stickFaster(by) {
  const speed = stickMovers(stick.on)[0].speed, next = by > 0 ? STICK_SPEEDS.find((s) => s > speed) : STICK_SPEEDS.findLast((s) => s < speed);
  if (next) stickAll((id) => kitApi("PATCH", `/${id}`, { speed: next }));
}
async function keepSpot(i) {
  if ((await stickAll((id) => kitApi("POST", `/${id}/spot`, { spot: i, keep: true }))).every(Boolean)) toast(`Kept. Tap ${i + 1} to come back here, or hold it to change it`);
}
function stickSpot(i) {
  const there = stickMovers(stick.on).filter((d) => d.spots[i]);
  if (there.length) there.forEach((d) => kitApi("POST", `/${d.id}/spot`, { spot: i })); else keepSpot(i);
}
function spotButton(i) {
  let timer = null, held = false;
  const end = () => clearTimeout(timer);
  return el("button", { class: "btn stick-spot", oncontextmenu: (e) => e.preventDefault(),
    onpointerdown: () => { held = false; timer = setTimeout(() => { held = true; keepSpot(i); }, STICK_HOLD); },
    onpointerup: end, onpointerleave: end, onpointercancel: end,
    onclick: () => { if (held) held = false; else stickSpot(i); } }, `${i + 1}`);
}
function stickParts(movers) {
  const { x, y, s } = stickAxes(movers), level = movers.filter((d) => d.device === "gimbal" && d.axes.every((a) => a.min <= 0 && a.max >= 0));
  return [s ? stickHandle("stick-lever", s[1].label, "A  D", true, false) : null,
    el("div", { class: "stick-mid" }, el("div", { class: "pos-pop" }),
      el("div", { class: "stick-row stick-tools" },
        el("div", { class: "stick-speed", role: "group", "aria-label": "Speed of the sticks" }, el("span", {}, "Speed"), el("button", { class: "btn", "aria-label": "Slower", onclick: () => stickFaster(-1) }, "−"),
          el("output", { title: "The speed when a stick is pushed all the way" }), el("button", { class: "btn", "aria-label": "Faster", onclick: () => stickFaster(1) }, "+")),
        level.length ? el("button", { class: "btn stick-centre", title: "Straight ahead and level",
          onclick: () => level.forEach((d) => kitApi("POST", `/${d.id}/go`, { to: Object.fromEntries(d.axes.map((a) => [a.key, 0])) })) }, "Centre") : null,
        el("button", { class: "btn kit-stop", onclick: stopAllHere }, icon("stop"), "Stop")),
      el("div", { class: "stick-row stick-spots" }, el("span", {}, "Places"), [0, 1, 2, 3].map(spotButton))),
    x || y ? stickHandle(`stick-base${y ? "" : " flat"}`, [x, y].filter(Boolean).map(([, a]) => a.label).join(" and ").replace(/ and \w/, (t) => t.toLowerCase()), y ? "← → ↑ ↓" : "← →", false, !!y) : null,
    el("div", { class: "move-prog" }, el("span", { class: "prog-to" }), el("span", { class: "prog-run" }), el("span", { class: "prog-time" }))].filter(Boolean);
}
/** The button that opens it: on a tile's picture, and in the strip of a card in the live switcher. */
const stickButton = (camId, className) => el("button", { class: className, "data-key": "stick", title: "Move this camera with a joystick", "aria-label": "Joystick",
  onclick: (e) => { e.stopPropagation(); openStick(camId); } }, icon("stick"));
const fillStickOpen = () => $("#focusStick").classList.toggle("hidden", !stickMovers(state.focusId).length || stick.on === state.focusId);

/** Every camera that something moves: a slider, a gimbal, or the two together. Each has its own moves, and goes on while another is shown. */
const rigs = () => state.cameras.filter((c) => stickMovers(c.id).length);
const rigPlays = (camId) => { const on = stickMovers(camId); return kit.moves.some((m) => m.playing !== null && m.devices.some((id) => on.some((d) => d.id === id))); };
function rigTabs() {
  const all = rigs();
  return all.length < 2 ? [] : all.map((c) => el("button", { class: `btn${c.id === stick.on ? " on" : ""}`, "aria-pressed": String(c.id === stick.on),
    onclick: () => { if (c.id !== stick.on) openStick(c.id); } }, rigPlays(c.id) ? icon("play") : null, el("span", {}, c.name)));
}

/** The names, the parts and the cables: the Kit page, with Set up on. */
function openKitSetup() {
  line.menu = false;
  kit.setup = true;
  openKit();
  placeStick();
}
function initStick() {
  stickBox = $("#stickPad");
  moveHead = el("div", { class: "move-head" }, el("button", { class: "btn quiet stick-close", title: "Back to the cameras", onclick: closeStick }, icon("back"), el("span", {}, "Back")),
    el("button", { class: "btn move-name", title: "Another move, or a new one", "aria-haspopup": "true", onclick: () => { line.menu = !line.menu; placeStick(); } }),
    el("div", { class: "rigs", role: "group", "aria-label": "The camera that is moved" }), el("button", { class: "btn quiet move-setup", onclick: openKitSetup }, "Set up"), el("div", { class: "move-menu hidden" }));
  moveBar = el("div", { class: "move-bar" }, el("div", { class: "pos-strip", role: "group", "aria-label": "The positions of the move",
    onpointerdown: lineDown, onpointermove: lineMove, onpointerup: lineUp, onpointercancel: lineUp }), el("div", { class: "move-row" }));
  moveOff = el("p", { class: "move-off hidden", role: "alert" });
  moveBar.prepend(moveOff);
  document.body.append(moveHead, moveBar);
  new ResizeObserver(() => { if (stick.on) placeStick(); }).observe(moveBar);
  addEventListener("pointerdown", (e) => { if (line.menu && !e.target.closest(".move-menu, .move-name")) { line.menu = false; placeStick(); } }, true);
  $("#focusStick").onclick = () => openStick(state.focusId);
  for (const kind of ["click", "pointerdown", "pointerup", "dblclick", "touchstart", "touchend"]) stickBox.addEventListener(kind, (e) => e.stopPropagation());      // the picture under it focuses where it is tapped
  for (const kind of ["blur", "pagehide"]) addEventListener(kind, stickRest);
  addEventListener("keydown", stickKeyDown, true);
  addEventListener("keyup", stickKeyUp, true);
  STICK_PORTRAIT.addEventListener("change", placeStick);
}
