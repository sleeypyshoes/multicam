// Focus point: choosing where a camera focuses with a controller. A cross lies over that camera's picture: the right stick
// moves it, the d-pad (or the left stick) nudges it, A focuses there as a tap would, and B leaves. It opens from the
// button in a camera's strip, or under Focus in its settings.
//
// Inside the PiPrompter the controller is the prompter's. It lends its right stick while the cross is up:
//   to the parent    {type: "multicam-pad-capture", stick: "right", on}
//   from the parent  {type: "multicam-pad", action: "stick", x, y}, and {type: "multicam-pad-capture", on: false} to end it
// A parent that can says {type: "multicam-host", padStick: true}. With an older one the d-pad moves the cross by itself.
"use strict";

const AIM_SPEED = 0.7;     // of the picture's longer side, in a second, with the stick all the way over
const AIM_NUDGE = 0.02;    // of it, for one press of the d-pad
const AIM_DEAD = 0.15;     // how far a stick on this machine has to go before it counts (the PiPrompter does this itself)
const aim = { on: null, x: .5, y: .5, sx: 0, sy: 0, at: 0, stick: !IN_FRAME, pad: false };
// on: { camId, place: "tile" | "focus" }; x, y: in the camera's own frame, 0..1; stick: there is one to move it with

// ---------------------------------------------------------------- where it is (nothing here knows the page: tests run it)
// The part of the picture that can be seen, in parts of the whole: less than all of it when it is shown twice as large
function aimRange(canvas, box) {
  const part = (v, from, size) => Math.min(1, Math.max(0, (v - from) / size));
  return { u0: part(box.left, canvas.left, canvas.width), u1: part(box.right, canvas.left, canvas.width),
    v0: part(box.top, canvas.top, canvas.height), v1: part(box.bottom, canvas.top, canvas.height) };
}
// From a place in the camera's frame, du, dv across the picture as it is shown (turned by rot), to a place in the camera's frame
function aimMove(rot, x, y, du, dv, range) {
  const [u, v] = toScreen(rot, x, y);
  return toCamera(rot, Math.min(range.u1, Math.max(range.u0, u + du)), Math.min(range.v1, Math.max(range.v0, v + dv)));
}
// A stick's position without its dead zone: still 0 at the edge of it, 1 all the way over
function aimStickOf(x, y) {
  const far = Math.hypot(x, y);
  if (far <= AIM_DEAD) return [0, 0];
  const size = Math.min(1, (far - AIM_DEAD) / (1 - AIM_DEAD));
  return [(x / far) * size, (y / far) * size];
}

// ---------------------------------------------------------------- the camera
const aimCam = () => aim.on && state.cameras.find((c) => c.id === aim.on.camId);
const aimCanvas = () => aim.on && (aim.on.place === "focus" ? $("#focusImg") : document.querySelector(`.tile[data-id="${aim.on.camId}"] .pic canvas`));
// Why this camera can't, or null
function aimLock(cam) {
  const t = cam.state.touch;
  if (!cam.state.connected) return "Not connected";
  if (cam.held) return HELD;
  if (!t) return cam.driver === "dji_osmo" ? "This camera has fixed focus" : "This camera can't focus on a chosen point from here";
  return t.available ? null : t.reason;
}
// A controller is in use here, so the button is worth its place. The prompter's own screen always has one
const aimShown = () => aim.pad || document.documentElement.classList.contains("glass");
function padSeen() {
  if (aim.pad) return;
  const shown = aimShown();
  aim.pad = true;
  if (!shown) renderAll();
}

function openAim(camId, place) {
  const cam = state.cameras.find((c) => c.id === camId), lock = cam && aimLock(cam);
  if (!cam) return;
  if (cam.held) return heldToast(cam);
  if (lock) return toast(`${cam.name}: ${lock}`, "warning");
  if (aim.on) closeAim();
  closeStick();
  closeQuick(); closeFocusBar();
  aim.on = { camId, place };
  const canvas = aimCanvas(), r = canvas?.getBoundingClientRect();
  if (!r?.width) { aim.on = null; return; }
  const [x, y] = cam.state.touch.point || [.5, .5];
  [aim.x, aim.y] = aimMove(cam.rotation || 0, x, y, 0, 0, aimRange(r, canvas.parentElement.getBoundingClientRect()));
  Object.assign(aim, { sx: 0, sy: 0, at: 0 });
  canvas.parentElement.parentElement.classList.toggle("aiming", place === "tile");
  canvas.parentElement.classList.toggle("aiming", place === "focus");
  aimHint();
  for (const id of ["#aimCross", "#aimHint"]) $(id).classList.remove("hidden");
  lendStick(true);
  drawAim();
  requestAnimationFrame(aimStep);
}
function closeAim() {
  if (!aim.on) return;
  aim.on = null;
  for (const e of document.querySelectorAll(".aiming")) e.classList.remove("aiming");
  for (const id of ["#aimCross", "#aimHint"]) $(id).classList.add("hidden");
  lendStick(false);
  keepControls();
}
function lendStick(on) {
  if (IN_FRAME) window.parent.postMessage({ type: "multicam-pad-capture", stick: "right", on }, "*");
}
function aimHint() {
  $("#aimHint").replaceChildren(...[[aim.stick ? "Stick" : "D-pad", "move"], ["A", "focus"], ["B", "back"]]
    .map(([key, does]) => el("span", {}, el("b", {}, key), ` ${does}`)));
}

// ---------------------------------------------------------------- moving it
function aimBy(dx, dy) {   // in pixels
  const canvas = aimCanvas(), r = canvas.getBoundingClientRect();
  [aim.x, aim.y] = aimMove(aimCam().rotation || 0, aim.x, aim.y, dx / r.width, dy / r.height, aimRange(r, canvas.parentElement.getBoundingClientRect()));
}
// The side its steps and speed are measured by: what can be seen of the picture, not all of it when it is shown larger
function aimSide() {
  const canvas = aimCanvas(), r = canvas.getBoundingClientRect(), range = aimRange(r, canvas.parentElement.getBoundingClientRect());
  return Math.max(r.width * (range.u1 - range.u0), r.height * (range.v1 - range.v0));
}
function aimStep(ts) {
  if (!aim.on) return;
  const cam = aimCam(), canvas = aimCanvas();
  if (!cam || !canvas?.getBoundingClientRect().width) return closeAim();   // turned off, or another picture took its place
  const lock = aimLock(cam);
  if (lock) { toast(`${cam.name}: ${lock}`, "warning"); return closeAim(); }
  const seconds = aim.at ? Math.min(.2, (ts - aim.at) / 1000) : 0, far = Math.hypot(aim.sx, aim.sy);
  aim.at = ts;   // by the clock, so a busy screen that draws less often moves it just as far
  // Gently over goes slowly, for the last bit; all the way over crosses the picture in a second or two
  if (far) { const by = aimSide() * AIM_SPEED * seconds * Math.min(1, far) ** .8; aimBy(aim.sx * by, aim.sy * by); }
  drawAim();
  requestAnimationFrame(aimStep);
}
function drawAim() {
  const canvas = aimCanvas(), app = $("#app").getBoundingClientRect(), r = canvas.getBoundingClientRect(), cross = $("#aimCross"), hint = $("#aimHint");
  const [u, v] = toScreen(aimCam().rotation || 0, aim.x, aim.y);
  cross.style.transform = `translate(${r.left - app.left + u * r.width}px, ${r.top - app.top + v * r.height}px) translate(-50%, -50%)`;
  // The line of help takes the place of the camera's strip; in its settings, the bottom of the picture
  const view = canvas.parentElement, strip = view.parentElement.querySelector(".bottom");
  const b = (aim.on.place === "focus" ? view : (phoneLook() && strip.querySelector(".readouts")) || strip).getBoundingClientRect();
  const h = aim.on.place === "focus" ? 48 : b.height;
  Object.assign(hint.style, { left: `${b.left - app.left}px`, top: `${b.bottom - app.top - h}px`, width: `${b.width}px`, height: `${h}px` });
}
const aimStick = (x, y) => { aim.sx = Math.max(-1, Math.min(1, Number(x) || 0)); aim.sy = Math.max(-1, Math.min(1, Number(y) || 0)); };

// A button of the controller while the cross is up. True: that was for the cross
function aimAct(action) {
  if (action === "rt") { closeAim(); return false; }   // on to Record all
  const step = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] }[action];
  if (step) { const by = aimSide() * AIM_NUDGE; aimBy(step[0] * by, step[1] * by); drawAim(); }
  else if (action === "a") focusOn(aim.on.camId, aim.x, aim.y);
  else if (action === "b") closeAim();
  return true;
}

// (listening from the start: the prompter answers {ready}, which goes out before the page is set up)
addEventListener("message", (e) => {
  if (fromParent(e, "multicam-host") && typeof e.data.padStick === "boolean") { aim.stick = e.data.padStick; if (aim.on) aimHint(); }
  if (fromParent(e, "multicam-pad-capture") && e.data.on === false) { closeAim(); closeStick(); }   // the prompter takes its stick back
});

function initAim() {
  addEventListener("blur", () => { if (!IN_FRAME) closeAim(); });   // a page that isn't in front gets no controller
  addEventListener("pagehide", closeAim);
  document.addEventListener("visibilitychange", () => { if (document.hidden) closeAim(); });
  document.addEventListener("pointerdown", closeAim, true);
  addEventListener("gamepadconnected", padSeen);
  addEventListener("keydown", (e) => {
    const action = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down", Enter: "a", Escape: "b" }[e.key];
    if (!aim.on || !action) return;
    e.preventDefault(); e.stopPropagation();
    aimAct(action);
  }, true);
}
