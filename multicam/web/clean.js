// The clean view: only the pictures, with what needs you on them (recording, live, on hold, a warning). A tap (or A)
// on a camera slides that camera's controls over its own picture; they go away again by themselves. Kept per screen.
"use strict";

const CLEAN_SHOWS_MS = 5000;
const CLEAN_KEY = "multicam.clean";
function cleanAtFirst() {
  try { const saved = localStorage.getItem(CLEAN_KEY); if (saved) return saved === "1"; } catch { /* private window */ }
  if (PRACTICE) return false;
  return VIEW === "remote" || (VIEW !== "glass" && Math.min(innerWidth, innerHeight) < 500);   // phones start clean
}
const clean = { on: cleanAtFirst(), cam: null, timer: null };
const tellClean = () => { if (PROMPTER_FILMS) for (const [type, on] of [["multicam-controls", !clean.on], ["multicam-clean", clean.on]])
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
  renderRecFloat();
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
    if (state.quick || focusBar.on || aim.on || state.recArm || state.focusId) keepControls(); else hideControls();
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
// Of a long list only the even ones, as every camera doubles their number.
function splits(list) {
  if (list.length < 2) return [[list]];
  if (list.length > 8) return list.map((_, k) => Array.from({ length: k + 1 }, (_g, g) =>
    list.slice(Math.round(g * list.length / (k + 1)), Math.round((g + 1) * list.length / (k + 1)))));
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
  // More pictures than fit at a size that can be used: it gets taller than the screen, and scrolls
  let high = grid.clientHeight - offs, cells = fit ? placePictures(shape, grid.clientWidth, high) : [];
  const least = phoneLook() ? 124 : 90;
  while (cells.length > 4 && high < cells.length * least && Math.min(...cells.map((c) => c.h)) * high < least) {
    high = Math.min(high * 1.1, cells.length * least);
    cells = placePictures(shape, grid.clientWidth, high);
  }
  grid.style.setProperty("--high", high > grid.clientHeight - offs ? `${high}px` : `calc(100% - ${offs}px)`);
  tiles.forEach((tile, i) => { for (const k of ["x", "y", "w", "h"]) if (cells[i]) tile.style.setProperty(`--${k}`, cells[i][k]); });
  // The tile whose badges make room for the button in the top right corner
  const oneColumn = getComputedStyle(grid).gridTemplateColumns.split(" ").length === 1;
  const corner = fit ? cells.findIndex((c) => c.y < .001 && c.x + c.w > .999) : oneColumn ? 0 : Math.min(tiles.length, getComputedStyle(grid).gridTemplateColumns.split(" ").length) - 1;
  tiles.forEach((tile, i) => { tile.classList.toggle("corner", i === corner); tile.classList.toggle("at-top", !!cells[i] && cells[i].y < .001);
    // Too low for anything between its two rows of controls: Turn off goes beside the values
    tile.classList.toggle("low", phoneLook() && !!cells[i] && tile.offsetHeight < 200 && tile.offsetWidth > 300); });
}
// ---- Record all in the clean view, where the top row and its button are hidden (inside the PiPrompter). It is that same
// button: a press goes through it, and what it shows comes from there. Never both at once. A page that owns the clean view
// (host-clean) has its own record button, so there ours only shows when that page asks for it.
const recFloat = { host: null, on: false, lift: 0, x: null, y: null, size: "", soon: 0 };   // host, lift: {type: "multicam-host", recordFloat, recordBottom}
function renderRecFloat() {
  const b = $("#recFloat"), row = $("#recAllBtn");
  const show = clean.on && (recFloat.host ?? !document.documentElement.classList.contains("host-clean"))
    && !row.classList.contains("hidden") && !row.checkVisibility();
  b.classList.toggle("hidden", !show);
  if (show !== recFloat.on) {
    recFloat.on = show;
    if (PROMPTER_FILMS) window.parent.postMessage({ type: "multicam-record-in-clean", on: show }, "*");
  }
  if (!show) { recFloat.x = null; return; }
  const rolls = row.classList.contains("recording"), starting = !rolls && PROMPTER_FILMS && shoot.starting;
  b.classList.toggle("recording", rolls);
  b.classList.toggle("starting", starting);
  b.disabled = row.disabled;
  setText($("#recFloatText"), rolls ? recAllTimer() : starting ? "Starting…" : "");
  const label = rolls ? "Stop all" : starting ? "Starting to record" : "Record all";
  if (b.getAttribute("aria-label") !== label) { b.setAttribute("aria-label", label); b.title = label; }
  if (!recFloat.soon) recFloat.soon = requestAnimationFrame(() => { recFloat.soon = 0; placeRecFloat(); });
}
// At the bottom, in the middle, above the strip a camera's controls come up in, so it needn't move when they do. It goes
// elsewhere only when something to read or press would be under it, and then stays put as long as that place is free.
const REC_AVOID = ".tile.ctl > .bottom, .tile .badge, .tile .frozen, .tile .focus-reset, .focus-bar, .aim-hint, .card-strip, .switch-card, .switch-pane .btn, .off-tile, .captions, #cleanFloat, .offline b, .offline span, .turn-off";
const REC_STRIPS = ".tile > .bottom, .tile > .bottom .quick-actions, .tile > .bottom .readouts";   // hidden until a tap
function placeRecFloat() {
  const b = $("#recFloat"), app = $("#app").getBoundingClientRect();
  if (b.classList.contains("hidden") || !app.width) return;
  const h = b.offsetHeight, w = Math.max(b.offsetWidth, h * 2.6), gap = 8, W = app.width, H = app.height - recFloat.lift;   // w: with its time
  const phone = phoneLook(), box = (n) => {
    if (!n.matches(".offline span")) return n.getBoundingClientRect();
    const r = document.createRange(); r.selectNodeContents(n); return r.getBoundingClientRect();
  };
  const boxes = (list) => list.map(box).filter((r) => r.width && r.height)
    .map((r) => ({ l: r.left - app.left - gap, r: r.right - app.left + gap, t: r.top - app.top - gap, b: r.bottom - app.top + gap }));
  const seen = (n) => n.checkVisibility({ checkVisibilityCSS: true });
  // On a phone the strip is the whole picture; its two rows are what counts
  const part = (n) => (phone && n.matches(".tile > .bottom") ? [] : [n]);
  const strips = [...document.querySelectorAll(REC_STRIPS)].flatMap(part);
  const hard = boxes([...document.querySelectorAll(REC_AVOID)].flatMap(part).concat(strips.filter((n) => n.closest(".ctl"))).filter(seen));
  const soft = boxes(strips);
  const under = (list, x, y) => list.reduce((sum, o) => sum
    + Math.max(0, Math.min(o.r, x + w / 2) - Math.max(o.l, x - w / 2)) * Math.max(0, Math.min(o.b, y + h) - Math.max(o.t, y)), 0);
  const cost = (x, y) => under(hard, x, y) * 100 + under(soft, x, y) + (H - y - h) * 2 + (x === W / 2 ? 0 : 400);
  let best = null;
  for (const x of [W / 2, W / 4, W * 3 / 4, w / 2 + gap, W - w / 2 - gap]) for (let y = H - h - gap; y >= gap; y -= 6) {
    const c = cost(x, y);
    if (!best || c < best.c) best = { x, y, c };
  }
  if (!best) return;
  const size = [W, H, h].join("x"), stay = recFloat.x !== null && recFloat.size === size
    && (!under(hard, recFloat.x, recFloat.y) || cost(recFloat.x, recFloat.y) <= best.c);
  if (!stay) Object.assign(recFloat, { x: best.x, y: best.y, size });
  b.style.left = `${recFloat.x}px`;
  b.style.top = `${recFloat.y}px`;
}
// The page around the frame may own the button: {type: "multicam-host", clean: true}, then {type: "multicam-set-clean", on}
addEventListener("message", (e) => {
  if (!PROMPTER_FILMS || e.source !== window.parent || !e.data) return;
  if (e.data.type === "multicam-host" && (e.data.clean === true || e.data.cleanToggle === true)) {
    document.documentElement.classList.add("host-clean");
    fittedFor = "";
    renderAll();
  }
  if (e.data.type === "multicam-host" && (typeof e.data.recordFloat === "boolean" || Number.isFinite(e.data.recordBottom))) {
    if (typeof e.data.recordFloat === "boolean") recFloat.host = e.data.recordFloat;
    if (Number.isFinite(e.data.recordBottom)) recFloat.lift = Math.max(0, Math.min(e.data.recordBottom, innerHeight / 2));
    renderRecFloat();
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
  new ResizeObserver(() => { if (gridCams().n > 4) renderGrid(); }).observe($("#grid"));   // the bars under it come and go
  initLongPress();
  markClean();
  for (const id of ["#cleanBtn", "#cleanFloat"]) $(id).onclick = () => setClean(!clean.on);
  $("#recFloat").onclick = () => $("#recAllBtn").click();
  document.addEventListener("pointerdown", (e) => {
    if (!clean.cam) return;
    const inside = e.target.closest(`.tile[data-id="${clean.cam}"], #quick, #quickBackdrop, #focusBar, #focus, #recFloat, .toasts`);
    if (inside) keepControls(); else hideControls();
  }, true);
}
