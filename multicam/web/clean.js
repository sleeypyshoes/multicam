// The clean view: only the pictures, with what needs you on them (recording, live, on hold, a warning). A tap (or A)
// on a camera slides that camera's controls over its own picture; they go away again by themselves. Kept per screen.
"use strict";

const CLEAN_SHOWS_MS = 5000;
const CLEAN_KEY = "multicam.clean";
function cleanAtFirst() {
  try { const saved = localStorage.getItem(CLEAN_KEY); if (saved) return saved === "1"; } catch { /* private window */ }
  return VIEW === "remote" || (VIEW !== "glass" && Math.min(innerWidth, innerHeight) < 500);   // phones start clean
}
const clean = { on: cleanAtFirst(), cam: null, timer: null };
const tellClean = () => { if (IN_FRAME) for (const [type, on] of [["multicam-controls", !clean.on], ["multicam-clean", clean.on]])
  window.parent.postMessage({ type, on }, "*"); };
const cleanHides = (id) => clean.on && clean.cam !== id;   // this camera shows its picture only

function markClean() {
  document.documentElement.classList.toggle("clean", clean.on);
  for (const b of document.querySelectorAll("#cleanBtn, #cleanFloat")) {
    const label = clean.on ? "Show controls" : "Clean view: only the pictures";
    b.setAttribute("aria-pressed", clean.on ? "true" : "false");
    b.title = label; b.setAttribute("aria-label", label);
    b.querySelector("use").setAttribute("href", clean.on ? "#i-eye-off" : "#i-eye");
  }
}
function setClean(on) {
  hideControls();
  closeQuick(); closeFocusBar();
  clean.on = on;
  try { localStorage.setItem(CLEAN_KEY, on ? "1" : "0"); } catch { /* until this page closes */ }
  markClean();
  fittedFor = "";   // the top row may be back, with another width
  renderAll();
  drawAllNow();
  tellClean();
}
function showControls(id) {
  if (clean.cam !== id) { hideControls(); clean.cam = id; }
  const tile = document.querySelector(`.tile[data-id="${id}"]`);
  const cam = state.cameras.find((c) => c.id === id);
  if (tile && cam) fillTile(tile, cam);
  if (cam) fillCardStrip(cam);
  players.get(id)?.redraw();
  keepControls();
}
function hideControls() {
  const id = clean.cam;
  clearTimeout(clean.timer);
  clean.cam = null;
  const tile = document.querySelector(".tile.ctl"), cam = state.cameras.find((c) => c.id === id);
  if (tile && cam) fillTile(tile, cam);
  if (cam) fillCardStrip(cam);
  players.get(id)?.redraw();
}
// Not while something of it is still in use: a value being chosen, the focus wheel, REC waiting for its second tap
function keepControls() {
  clearTimeout(clean.timer);
  if (!clean.cam) return;
  clean.timer = setTimeout(() => {
    if (state.quick || focusBar.on || state.recArm || state.focusId) keepControls(); else hideControls();
  }, CLEAN_SHOWS_MS);
}
// ---- where there is little room (a phone either way up, the PiPrompter's remote, its small screen): the controls lie
// over the pictures, which have the same size and place with controls on or off
const onGlass = () => document.documentElement.classList.contains("glass");
const phoneLook = () => !liveOn() && ((innerWidth < 620 && innerHeight > innerWidth) || innerHeight < 500
  || (IN_FRAME && (VIEW === "remote" || innerHeight <= 620)));
const everSeen = new Set();   // cameras that have had a picture since the page opened: these keep their place when they drop out
function notSeen() {
  for (const c of state.cameras) if (c.state.connected || c.state.has_frame) everSeen.add(c.id);
  const none = camsOn().filter((c) => !everSeen.has(c.id));
  return none.length === camsOn().length ? [] : none;
}

// ---- where each picture goes when nothing but pictures counts: on a phone held upright, and in the clean view as soon
// as one picture is upright. All of one shape: equal cells. A mix: each gets the room its own shape needs, and the
// upright ones may be put together if that makes the pictures clearly larger. No picture is left tiny.
const ASPECT = { u: 9 / 16, w: 16 / 9 };
const fitted = (shape) => phoneLook() || (clean.on && shape.includes("u"));

// The ways to split a list into groups that follow each other: [[1, 2], [3]], [[1], [2, 3]], ...
function splits(list) {
  if (list.length < 2) return [[list]];
  return splits(list.slice(1)).flatMap((rest) => [[[list[0]], ...rest], [[list[0], ...rest[0]], ...rest.slice(1)]]);
}
// The best places in W x H, one per letter of the shape, as parts of the whole: [{x, y, w, h}, ...]
function placePictures(shape, W, H) {
  const all = [...shape].map((_, i) => i), mixed = /u/.test(shape) && /w/.test(shape), n = all.length;
  let best = null;
  const consider = (cells, handicap = 1) => {
    // The smallest picture counts most, then all of them together
    const sizes = all.map((i) => { const a = ASPECT[shape[i]], w = Math.min(cells[i].w * W, cells[i].h * H * a); return Math.sqrt(w * w / a); });
    const score = handicap * (4 * Math.min(...sizes) + sizes.reduce((sum, s) => sum + s, 0) / n);
    if (!best || score > best.score * 1.02) best = { cells, score };
  };
  if (!mixed) {
    for (let cols = 1; cols <= n; cols++) {
      const rows = Math.ceil(n / cols);
      consider(all.map((i) => ({ x: (i % cols) / cols, y: Math.floor(i / cols) / rows, w: 1 / cols, h: 1 / rows })));
    }
    return best.cells;
  }
  const part = (list, pick) => list.filter((i) => shape[i] === pick);
  const orders = [[all, 1], [[...part(all, "u"), ...part(all, "w")], .93], [[...part(all, "w"), ...part(all, "u")], .93]];
  for (const [order, handicap] of orders) for (const groups of splits(order)) for (const across of [true, false]) {
    // Rows of pictures as high as each other (or columns as wide as each other), stretched to fill the whole
    const share = (i) => (across ? ASPECT[shape[i]] : 1 / ASPECT[shape[i]]);
    const long = groups.map((g) => g.reduce((sum, i) => sum + share(i), 0)), total = long.reduce((sum, l) => sum + 1 / l, 0);
    const cells = [];
    let at = 0;
    groups.forEach((g, k) => {
      const thick = 1 / long[k] / total;
      let along = 0;
      for (const i of g) {
        const len = share(i) / long[k];
        cells[i] = across ? { x: along, y: at, w: len, h: thick } : { x: at, y: along, w: thick, h: len };
        along += len;
      }
      at += thick;
    });
    consider(cells, handicap);
  }
  return best.cells;
}
function fitGrid(grid, shown, shape) {
  const fit = shown.length > 0 && fitted(shape), offs = grid.querySelectorAll(".off-tile").length ? grid.querySelector(".off-row").offsetHeight : 0;
  document.documentElement.classList.toggle("phone", phoneLook());
  $(".topbar").classList.toggle("gg-on-picture", phoneLook() && IN_FRAME);
  grid.classList.toggle("fitted", fit);
  const tiles = [...grid.querySelectorAll(".tile")];
  const cells = fit ? placePictures(shape, grid.clientWidth, grid.clientHeight - offs) : [];
  grid.style.setProperty("--offs", `${offs}px`);
  tiles.forEach((tile, i) => { for (const k of ["x", "y", "w", "h"]) if (cells[i]) tile.style.setProperty(`--${k}`, cells[i][k]); });
  // The tile whose badges make room for the button in the top right corner
  const oneColumn = getComputedStyle(grid).gridTemplateColumns.split(" ").length === 1;
  const corner = fit ? cells.findIndex((c) => c.y < .001 && c.x + c.w > .999) : oneColumn ? 0 : Math.min(tiles.length, getComputedStyle(grid).gridTemplateColumns.split(" ").length) - 1;
  tiles.forEach((tile, i) => { tile.classList.toggle("corner", i === corner); tile.classList.toggle("at-top", !!cells[i] && cells[i].y < .001); });
}
// The page around the frame may own the button: {type: "multicam-host", clean: true}, then {type: "multicam-set-clean", on}
addEventListener("message", (e) => {
  if (!IN_FRAME || e.source !== window.parent || !e.data) return;
  if (e.data.type === "multicam-host" && (e.data.clean === true || e.data.cleanToggle === true)) {
    document.documentElement.classList.add("host-clean");
    fittedFor = "";
    renderAll();
  }
  if (e.data.type === "multicam-set-clean" && typeof e.data.on === "boolean" && e.data.on !== clean.on) setClean(e.data.on);
});

// A finger held on a picture opens that camera's settings; the tap that would follow is dropped
const LONG_PRESS_MS = 550;
function initLongPress() {
  const grid = $("#grid");
  let timer = null, at = null, opened = false;
  const stop = () => { clearTimeout(timer); timer = null; };
  grid.addEventListener("pointerdown", (e) => {
    stop();
    opened = false;
    const tile = e.isPrimary && e.pointerType !== "mouse" && !e.target.closest("button") && e.target.closest(".pic")?.closest(".tile[data-id]");
    if (!tile) return;
    at = [e.clientX, e.clientY];
    timer = setTimeout(() => { opened = true; hideControls(); openFocus(tile.dataset.id); }, LONG_PRESS_MS);
  });
  grid.addEventListener("pointermove", (e) => { if (timer && Math.hypot(e.clientX - at[0], e.clientY - at[1]) > 12) stop(); });
  for (const end of ["pointerup", "pointercancel"]) document.addEventListener(end, stop);
  document.addEventListener("click", (e) => {
    if (opened && e.detail) { e.stopPropagation(); e.preventDefault(); }   // (a controller's or keyboard's click has no detail)
    opened = false;
  }, true);
}

function initClean() {
  addEventListener("resize", () => renderGrid());
  initLongPress();
  markClean();
  for (const id of ["#cleanBtn", "#cleanFloat"]) $(id).onclick = () => setClean(!clean.on);
  document.addEventListener("pointerdown", (e) => {
    if (!clean.cam) return;
    const inside = e.target.closest(`.tile[data-id="${clean.cam}"], #quick, #quickBackdrop, #focusBar, #focus, .toasts`);
    if (inside) keepControls(); else hideControls();
  }, true);
}
