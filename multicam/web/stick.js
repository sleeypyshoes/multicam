// A joystick over a camera's picture, for what that camera stands on: a gimbal, a slider or both ("Camera on it", kit.js).
// How far it is pushed is how fast it goes, up to the speed that is set. It says so again and again while it is held, and Multicam
// stops the device by itself when that ends (kit/moves.py). A controller's right stick does the same while it is open.
"use strict";

const STICK_AGAIN = 120;      // ms between two messages while it is pushed
const STICK_DEAD = 0.08, STICK_CURVE = 1.6;      // gently pushed goes slowly, for the last bit
const STICK_SPEEDS = [2, 5, 10, 20, 30, 50, 75, 100];
const STICK_HOLD = 600;       // ms on a place's button to keep another place there
const stick = { on: "", x: 0, y: 0, timer: null, lever: null, from: "" };

const stickMovers = (camId) => (IN_FRAME && PRACTICE ? [] : kit.devices.filter((d) => d.camera === camId && kitMoves(d)));
/** Which axis is left and right, which is up and down, and what else there is (a slider under a gimbal): each [device, axis]. */
function stickAxes(movers) {
  const all = movers.flatMap((d) => d.axes.map((a) => [d, a])), named = (key) => all.find(([, a]) => a.key === key);
  const x = named("pan") || all.find(([, a]) => a.key !== "tilt"), y = named("tilt") || all.find((e) => e !== x && e[0] === x?.[0]);
  return { x, y, rest: all.filter((e) => e !== x && e !== y && e[1].key !== "roll").slice(0, 1) };
}
function stickCurve(x, y) {
  const far = Math.min(1, Math.hypot(x, y));
  if (far <= STICK_DEAD) return [0, 0];
  const fast = ((far - STICK_DEAD) / (1 - STICK_DEAD)) ** STICK_CURVE, size = Math.hypot(x, y);
  return [(x / size) * fast, (y / size) * fast];
}

/** The move of just these devices that was made last: the one that the buttons beside the joystick add to and play. */
const stickMove = (movers) => kit.moves.findLast((m) => m.devices.length === movers.length && movers.every((d) => m.devices.includes(d.id)));

// ----- open and closed
function openStick(camId) {
  if (stick.on === camId) return closeStick();
  if (aim.on) closeAim();
  closeStick();
  closeQuick(); closeFocusBar();
  stick.on = camId;
  // In live switching the picture may leave this camera before it turns: its own view stays
  if (liveOn() && state.focusId !== camId) openFocus(camId);
  lendStick(true);
  placeStick();
  renderAll();
}
function closeStick() {
  if (!stick.on) return;
  stickRest();
  stick.on = "";
  $("#stickPad").remove();
  document.body.append(stickBox);
  lendStick(false);
  renderAll();
}
let stickBox = null, stickShape = "", stickProblem = "";
/** Puts it over the picture of its camera, wherever that is now, with what the camera stands on now. */
function placeStick() {
  if (!stick.on) return;
  const movers = stickMovers(stick.on);
  const host = state.focusId === stick.on ? $(".focus-view") : document.querySelector(`.tile[data-id="${stick.on}"] .pic`);
  if (!host || !movers.length) return closeStick();
  if (stickBox.parentElement !== host) { stickRest(); host.append(stickBox); }
  const shape = JSON.stringify(movers.map((d) => [d.id, d.name, d.device, d.axes]));
  if (shape !== stickShape) { stickRest(); stickShape = shape; stickBox.replaceChildren(...stickParts(movers)); }
  showStick(movers);
}
function showStick(movers) {
  const { x, y, rest } = stickAxes(movers);
  setText(stickBox.querySelector(".stick-at"), [x, y, ...rest].filter(Boolean).map(([d, a]) => `${a.label} ${axisSays(a, d.at[a.key])}`).join("  "));
  setText(stickBox.querySelector(".stick-speed output"), `${movers[0].speed}%`);
  const m = stickMove(movers);
  fill(stickBox.querySelector(".stick-moves"), [movers.map((d) => d.id), m && [m.id, m.name, m.playing, m.frames.length]], () => stickMoveRow(movers).filter(Boolean));
  if (m?.problem && m.problem !== stickProblem) toast(`${m.name}: ${m.problem}`, "error");
  stickProblem = m?.problem || "";
  stickBox.querySelectorAll(".stick-spot").forEach((b, i) => {
    const kept = movers.some((d) => d.spots[i]);
    b.classList.toggle("kept", kept);
    b.title = kept ? `Go to place ${i + 1}. Hold it to keep another place there` : `Keep this place as ${i + 1}`;
    b.setAttribute("aria-label", b.title);
  });
}

/** Another keyframe where it is now, in a new move if there is none yet. */
async function stickFrame(movers) {
  const cam = state.cameras.find((c) => c.id === stick.on);
  const id = stickMove(movers)?.id || (await moveApi("POST", "", { name: `Move for ${cam.name}`.slice(0, 40), devices: movers.map((d) => d.id) }))?.id;
  if (id && await moveApi("POST", `/${id}/frame`, {}) && kit.moves.find((m) => m.id === id)?.frames.length <= 1) toast("Kept as the first keyframe. Move it somewhere else and add another");
}
async function stickClear(m) {
  if (await ask(`Remove ${m.name} and its ${m.frames.length === 1 ? "keyframe" : `${m.frames.length} keyframes`}?`, "Remove")) moveApi("DELETE", `/${m.id}`);
}
function stickMoveRow(movers) {
  const m = stickMove(movers), plays = m && m.playing !== null, count = m ? m.frames.length : 0;
  return [el("button", { class: "btn stick-frame", disabled: plays ? "" : null, title: "Add a keyframe where it is now", onclick: () => stickFrame(movers) }, icon("plus"), "Keyframe"),
    count ? plays ? el("button", { class: "btn kit-stop stick-play", onclick: () => moveApi("POST", `/${m.id}/stop`, {}) }, `Stop ${m.playing + 1}/${count}`)
      : el("button", { class: "btn stick-play", disabled: count < 2 ? "" : null, title: count < 2 ? "It needs two keyframes or more" : `Play ${m.name}. Its times are under Kit`,
        onclick: () => moveApi("POST", `/${m.id}/play`, {}) }, `Play ${count}`) : null,
    count && !plays ? el("button", { class: "btn", title: "Remove its keyframes and start again", "aria-label": `Remove ${m.name}`, onclick: () => stickClear(m) }, "Clear") : null];
}

// ----- moving
function stickSays() {
  const movers = stickMovers(stick.on), { x, y, rest } = stickAxes(movers), [sx, sy] = stickCurve(stick.x, stick.y), ways = new Map();
  const push = (e, way) => { if (e) { if (!ways.has(e[0].id)) ways.set(e[0].id, {}); ways.get(e[0].id)[e[1].key] = Math.round(way * 1000) / 1000; } };
  if (stick.lever === null) { push(x, sx); push(y, -sy); }      // up on the screen is up
  else push(rest[stick.lever], Math.sign(stick.x) * stickCurve(Math.abs(stick.x), 0)[0]);
  for (const [id, w] of ways) oneByOne(`${id} stick`, async () => { if (!(await kitApi("POST", `/${id}/drive`, { ways: w })) && stick.timer) stickRest(); });
}
function stickPush(x, y, from, lever = null) {
  if (stick.from && stick.from !== from) return;      // one hand at a time
  Object.assign(stick, { x, y, from, lever });
  drawStick();
  if (stick.timer) return;
  stick.timer = setInterval(() => { if (document.hidden || !stick.on) stickRest(); else stickSays(); }, STICK_AGAIN);
  stickSays();
}
function stickRest() {
  if (!stick.timer) return;
  clearInterval(stick.timer);
  Object.assign(stick, { x: 0, y: 0, timer: null });
  stickSays();      // all 0: it stops
  Object.assign(stick, { from: "", lever: null });
  drawStick();
}
/** The controller's stick, -1 to 1, without its dead zone. */
function stickPad(x, y) {
  if (x || y) stickPush(x, y, "pad"); else if (stick.from === "pad") stickRest();
}
function drawStick() {
  const at = (knob, x, y) => { knob.style.transform = `translate(calc(-50% + ${x} * var(--reach)), calc(-50% + ${y} * var(--reach)))`; };
  const far = Math.max(1, Math.hypot(stick.x, stick.y)), main = stick.lever === null;
  const knob = stickBox.querySelector(".stick-base .stick-knob");
  if (knob) at(knob, main ? stick.x / far : 0, main ? stick.y / far : 0);
  stickBox.querySelectorAll(".stick-lever .stick-knob").forEach((k, i) => at(k, stick.lever === i ? stick.x : 0, 0));
  stickBox.querySelectorAll(".stick-base, .stick-lever").forEach((e, i) => e.classList.toggle("on", !!stick.timer && (main ? i === 0 : i === stick.lever + 1)));
}
function stickHandle(className, label, lever, both) {
  const KEYS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }, down = new Set();
  const push = (e) => {
    const r = handle.getBoundingClientRect(), part = (v, from, size) => ((v - from) / size - .5) / (lever === null ? .32 : .38);
    const x = part(e.clientX, r.left, r.width), y = both ? part(e.clientY, r.top, r.height) : 0, far = Math.max(1, Math.hypot(x, y));
    stickPush(x / far, y / far, "hand", lever);
  };
  const end = () => { if (stick.from === "hand") stickRest(); };
  const keys = () => {
    const [x, y] = [...down].reduce(([a, b], k) => [a + KEYS[k][0], b + (both ? KEYS[k][1] : 0)], [0, 0]);
    if (x || y) stickPush(x, y, "keys", lever); else if (stick.from === "keys") stickRest();
  };
  const handle = el("div", { class: className, tabindex: 0, role: "application", "aria-label": `${label}. Arrow keys move it`,
    onpointerdown: (e) => { if (e.button) return; handle.setPointerCapture(e.pointerId); push(e); },
    onpointermove: (e) => { if (handle.hasPointerCapture(e.pointerId)) push(e); },
    onpointerup: end, onpointercancel: end, onlostpointercapture: end,
    onkeydown: (e) => { if (!KEYS[e.key]) return; e.preventDefault(); e.stopPropagation(); if (!e.repeat) { down.add(e.key); keys(); } },
    onkeyup: (e) => { if (down.delete(e.key)) keys(); }, onblur: () => { down.clear(); if (stick.from === "keys") stickRest(); } }, el("span", { class: "stick-knob" }));
  return handle;
}

// ----- its parts
function stickParts(movers) {
  const { x, y, rest } = stickAxes(movers), ids = movers.map((d) => d.id), all = (send) => Promise.all(ids.map(send));
  const now = () => stickMovers(stick.on);
  const faster = (by) => {
    const speed = now()[0].speed, next = by > 0 ? STICK_SPEEDS.find((s) => s > speed) : STICK_SPEEDS.findLast((s) => s < speed);
    if (next) all((id) => kitApi("PATCH", `/${id}`, { speed: next }));
  };
  const spot = (i) => {
    let timer = null, held = false;
    const keep = async () => { if ((await all((id) => kitApi("POST", `/${id}/spot`, { spot: i, keep: true }))).every(Boolean)) toast(`Kept. Tap ${i + 1} to come back here, or hold it to change it`); };
    return el("button", { class: "btn stick-spot", oncontextmenu: (e) => e.preventDefault(),
      onpointerdown: () => { held = false; timer = setTimeout(() => { held = true; keep(); }, STICK_HOLD); },
      onpointerup: () => clearTimeout(timer), onpointerleave: () => clearTimeout(timer), onpointercancel: () => clearTimeout(timer),
      onclick: () => {
        if (held) { held = false; return; }
        const there = now().filter((d) => d.spots[i]);
        if (there.length) there.forEach((d) => kitApi("POST", `/${d.id}/spot`, { spot: i })); else keep();
      } }, `${i + 1}`);
  };
  const level = movers.filter((d) => d.device === "gimbal" && d.axes.every((a) => a.min <= 0 && a.max >= 0));
  return [el("div", { class: "stick-side" },
    el("div", { class: "stick-at" }),
    el("div", { class: "stick-row" }, el("button", { class: "btn stick-close", "aria-label": "Close the joystick", title: "Close", onclick: closeStick }, icon("close")),
      el("button", { class: "btn kit-stop", "aria-label": "Stop", title: "Stop", onclick: () => { stickRest(); all((id) => kitApi("POST", `/${id}/stop`, {})); } }, icon("stop")),
      el("div", { class: "stick-speed", role: "group", "aria-label": "Speed" }, el("button", { class: "btn", "aria-label": "Slower", onclick: () => faster(-1) }, "−"), el("output", { title: "The speed when it is pushed all the way" }),
        el("button", { class: "btn", "aria-label": "Faster", onclick: () => faster(1) }, "+"))),
    el("div", { class: "stick-row" }, [0, 1, 2, 3].map(spot), level.length ? el("button", { class: "btn stick-centre", title: "Straight ahead and level",
      onclick: () => level.forEach((d) => kitApi("POST", `/${d.id}/go`, { to: Object.fromEntries(d.axes.map((a) => [a.key, 0])) })) }, "Centre") : null),
    el("div", { class: "stick-row stick-moves" })),
  el("div", { class: "stick-main" }, stickHandle(`stick-base${y ? "" : " flat"}`, movers.map((d) => d.name).join(" and "), null, !!y),
    rest.map(([d, a], i) => stickHandle("stick-lever", `${d.name}: ${a.label}`, i, false)))];
}
/** The button that opens it: on a tile's picture, and in the strip of a card in the live switcher. */
const stickButton = (camId, className) => el("button", { class: className, "data-key": "stick", title: "Move this camera with a joystick", "aria-label": "Joystick",
  onclick: (e) => { e.stopPropagation(); openStick(camId); } }, icon("stick"));
const fillStickOpen = () => $("#focusStick").classList.toggle("hidden", !stickMovers(state.focusId).length || stick.on === state.focusId);

function initStick() {
  stickBox = $("#stickPad");
  $("#focusStick").onclick = () => openStick(state.focusId);
  for (const kind of ["click", "pointerdown", "pointerup", "dblclick", "touchstart"]) stickBox.addEventListener(kind, (e) => e.stopPropagation());      // the picture under it focuses where it is tapped
  for (const kind of ["blur", "pagehide"]) addEventListener(kind, stickRest);
}
