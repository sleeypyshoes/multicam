// Multicam viewer touchscreen UI. Plain JS, no build step.
"use strict";

const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null) e.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined) e.append(kid);
  return e;
};

const icon = (name) => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
};
// Rebuild an element's contents only when what it shows has changed. Cameras report in several
// times a second, and replacing a button under someone's finger loses the press.
function fill(box, shows, build) {
  const key = JSON.stringify(shows);
  if (box._shows === key) return;
  box._shows = key;
  box.replaceChildren(...build().flat().filter((k) => k != null));
}
const setText = (e, text) => { if (e.textContent !== text) e.textContent = text; };

// What is being recorded. Only some cameras offer these.
const RECORDING_ORDER = ["mode", "resolution", "frame_rate", "field_of_view", "stabilisation", "colour"];
const SETTING_ORDER = ["iso", "shutter", "aperture", "white_balance"];
const SETTING_SHORT = { iso: "ISO", shutter: "", aperture: "", white_balance: "WB" };
const KELVIN_KEY = "kelvin";   // the typed colour temperature, an extra setting on some cameras
let SETTING_LABELS = { iso: "ISO", shutter: "Shutter", aperture: "Aperture", white_balance: "White balance" };
// Camera-specific extra settings (state.extra) get a tab per group. "Exposure" ones join the Exposure tab.
const EXTRA_TABS = ["Focus", "Image", "Movie", "Still", "Preview", "Other"];
const extraOf = (cam, key) => (cam?.state.extra || []).find((e) => e.key === key);
const labelOf = (cam, key) => extraOf(cam, key)?.label || SETTING_LABELS[key] || key;
// A relay box's app version, and a warning if it isn't the same as this app's.
function boxVersion(cam) {
  const v = cam.driver === "device" ? null : cam.state.box_version;     // this phone or tablet itself is no box
  if (v === null || v === undefined) return null;
  if (!v) return { text: "Relay box older than v0.7.2", warn: true };
  const same = !state.version || v === state.version;
  return { text: `Relay box v${v}${same ? "" : ` (this app is v${state.version})`}`, warn: !same };
}

// "Update box" by a relay box whose version isn't this app's: sends it this app's own version.
function boxUpdateButton(cam, box) {
  if (!box || !box.warn || !state.version) return null;
  const busy = state.boxUpdating[cam.id];
  return el("button", { class: "btn box-update", disabled: busy ? "" : null,
    onclick: (e) => { e.stopPropagation(); updateBox(cam); } },
  busy ? "Updating box…" : `Update box to v${state.version}`);
}

async function updateBox(cam) {
  if (!await ask(`Send v${state.version} to the relay box of ${cam.name}? It restarts, so its picture stops for about half a minute.`, "Update box")) return;
  state.boxUpdating[cam.id] = true;
  renderAll();
  toast(`Updating ${cam.name}'s relay box…`);
  try {
    const r = await api("POST", `/api/cameras/${cam.id}/update_box`);
    toast(`${cam.name}: relay box now v${r.version}`, "ok");
  } catch (e) { toast(`${cam.name}: ${e.message}`, "error"); }
  delete state.boxUpdating[cam.id];
  renderAll();
}

// ---------------------------------------------------------------- app updates
function renderUpdate() {
  const u = state.update, btn = $("#updateBtn");
  let text = "", title = "";
  if (u && (u.available || u.install_app)) {
    // install_app: this copy runs from a folder and the release has a Windows installer to move it onto
    const what = u.available ? `update to v${u.latest}` : "install the Windows app";
    if (!u.can_apply) { text = `v${u.latest} available`; title = "Download it from the releases page"; }
    else if (u.status === "downloading") text = `Downloading v${u.latest}… ${Math.round((u.progress || 0) * 100)}%`;
    else if (u.status === "ready") {
      text = u.available ? `Restart to update to v${u.latest}` : "Restart to install the Windows app";
      title = u.installer ? "Closes the app, installs the new version and opens it again" : "Restarts the app with the new version";
    } else if (u.available) {
      text = `Update available: v${u.latest}`;
      title = u.error ? `Last try: ${u.error}` : "Download and check it now; it's installed when the app restarts";
    } else {
      text = "Install as a Windows app";
      title = u.error ? `Last try: ${u.error}` : "Moves Multicam to a normal installed app (Start menu, updates itself). Your cameras and settings stay.";
    }
    if (u.error && u.status === "error") title = `Couldn't ${what}: ${u.error}`;
  }
  btn.classList.toggle("hidden", !text);
  setText(btn, text);
  btn.title = title;
  btn.disabled = u?.status === "downloading";
  if (u?.last && !state.lastShown) {
    state.lastShown = true;
    if (u.last.ok && u.last.old_folder) toast(`Multicam is now installed (Start menu > Multicam Viewer). Your cameras and settings came along. You can delete the old folder: ${u.last.old_folder}`, "ok", 0);
    else if (u.last.ok) toast(`Updated to v${u.last.version}`, "ok");
    else if (u.last.error) toast(`Update: ${u.last.error}`, "error");
  }
}

async function onUpdateClick() {
  const u = state.update;
  if (!u) return;
  if (!u.can_apply) { if (u.notes_url) window.open(u.notes_url, "_blank"); return; }
  try {
    if (u.status === "ready") {
      if (state.cameras.some((c) => c.state.recording && c.state.connected)
        && !await ask("A camera is recording. Restarting the app doesn't stop the cameras recording, but the picture goes away for a moment. Restart now?", "Restart now")) return;
      await api("POST", "/api/update/restart");
      toast(u.installer ? "Installing… Multicam opens again in a moment." : "Restarting into the new version…", "info", 8000);
    } else {
      const r = await api("POST", "/api/update/download");
      state.update = r.update;
      renderUpdate();
    }
  } catch (e) { toast(`Update: ${e.message}`, "error"); }
}

const state = {
  cameras: [],
  layout: "auto",
  version: "",    // this app's version
  update: null,   // this app's update state (from GitHub Releases)
  boxUpdating: {},
  previewQuality: "",   // the preview quality last chosen for every camera
  previewPresets: [],
  focusId: null,
  drivers: [],
  recStart: {},   // camId -> ms timestamp when recording started (for timers)
  editingId: null,
  toolCam: null,  // camera whose desqueeze/LUT the tool options show
  luts: [],
  ownLuts: [],   // the ones that come with the app
  tab: "exposure",
  picking: null,  // [camera id, setting] while its values are open
  pending: {},    // "camera id/setting" -> the value asked for, until the camera confirms it
  quick: null,    // the quick picker under a tile: { camId, key, asked, error }
  recArm: null,   // a tile's REC button after its first tap: { camId, until, timer }
  holdRec: false, // a camera on hold has its REC button locked too
  recBusy: {},    // camId -> true while a tile's record command is on its way
  ws: null,       // the /ws connection, for sending marks
  take: null,     // the take (recording) in progress: { id, started, switches, marks }
  switcher: { on: false, camera_id: null, countdown: false, pending: null },   // shared by every viewer
  cutDue: 0,      // Date.now() when a counting-down cut happens (from the server's remaining_ms)
  logOpen: null,  // the take whose events the cut log shows
};
const IN_FRAME = window.parent !== window && !IN_STUDIO;   // shown inside the PiPrompter (in-studio.js: a section of Studio is a page of its own)
const PROMPTER_FILMS = IN_FRAME && !PRACTICE;   // its button records, and it logs the marks and cuts: never those of the practice
document.documentElement.classList.toggle("in-frame", IN_FRAME);
// How big things are. "glass": the prompter's own screen, read from metres away. "remote": any window or phone.
// The page around the frame says which (/?view=remote); one that says nothing is an older prompter, so glass.
const VIEW = new URLSearchParams(location.search).get("view");
const LOGIN = VIEW === "glass" || VIEW === "remote" ? `/login?view=${VIEW}` : "/login";
document.documentElement.classList.toggle("glass", VIEW === "glass" || (IN_FRAME && VIEW !== "remote"));

// ---------------------------------------------------------------- API
async function api(method, path, body) {
  const res = await fetch(path.startsWith("/api/window/") ? path : BASE + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data.pin) location.href = LOGIN;   // a phone whose PIN was changed
  if (!res.ok || data.ok === false) {
    const err = new Error(data.error || `HTTP ${res.status}`);
    err.data = data;   // what the answer said: Record all gives a reason for each camera
    throw err;
  }
  return data;
}

// Messages. Cards in the bottom right corner: tap one (or B, or Escape) to close it. Errors stay until then.
// Inside a prompter that shows them itself ({type: "multicam-host", toasts: true}), they are passed up instead.
const TOAST_MS = { ok: 4000, info: 4000, warning: 6000, error: 0 };   // 0: until closed
const TOASTS_MAX = 3;
const toasts = { cards: [], host: false, n: 0 };   // cards: { id, kind, text, node, timer }, oldest first

function toast(text, kind = "info", ms = TOAST_MS[kind]) {
  text = String(text);
  if (toasts.host) { hostToast(kind, text); return; }
  let card = toasts.cards.find((c) => c.kind === kind && c.text === text);
  if (card) {   // said again: the card that is there stays longer
    clearTimeout(card.timer);
    card.node.classList.remove("again");
    void card.node.offsetWidth;
    card.node.classList.add("again");
  } else {
    // Too many: the oldest goes, an error only when all of them are
    if (toasts.cards.length >= TOASTS_MAX) closeToast(toasts.cards.find((c) => c.kind !== "error") || toasts.cards[0]);
    card = { id: ++toasts.n, kind, text };
    card.node = el("div", { class: `toast ${kind}`, role: kind === "error" ? "alert" : "status",
      onclick: (e) => { e.stopPropagation(); closeToast(card); } },
    el("span", { class: "t" }, text), el("button", { "aria-label": "Close message", title: "Close" }, icon("close")));
    toasts.cards.push(card);
    $("#toasts").append(card.node);
    placeToasts();
  }
  card.timer = ms ? setTimeout(() => closeToast(card), ms) : null;
}
/** What was done, with a button that undoes it. In a prompter that shows the messages itself there is no button. */
const undoToast = (text, undo) => actionToast(text, "ok", 10000, "Undo", undo);
function actionToast(text, kind, ms, word, does) {
  toast(text, kind, ms);
  const card = toasts.cards.find((c) => c.kind === kind && c.text === text);
  card?.node.querySelector(".undo")?.remove();
  card?.node.querySelector(".t").after(el("button", { class: "undo", onclick: (e) => { e.stopPropagation(); closeToast(card); does(); } }, word));
}
function closeToast(card) {
  clearTimeout(card.timer);
  card.node.remove();
  toasts.cards = toasts.cards.filter((c) => c !== card);
}
// The newest card, for B and Escape. Says whether there was one
function closeNewestToast() {
  const card = toasts.cards[toasts.cards.length - 1];
  if (card) closeToast(card);
  return !!card;
}
// Above whatever row of buttons (or captions) is in that corner, so a card never covers one
const TOAST_CLEAR = "#recFloat, .captions, .tile .bottom, .card-strip, .off-tile, .form-actions, .pane-foot";
function placeToasts() {
  if (!toasts.cards.length) return;
  const box = $("#toasts"), app = $("#app").getBoundingClientRect(), left = box.getBoundingClientRect().left;
  const rows = [...document.querySelectorAll(phoneLook() ? TOAST_CLEAR.replace(".tile .bottom", ".tile .readouts") : TOAST_CLEAR)]
    .filter((n) => getComputedStyle(n).visibility !== "hidden").map((n) => n.getBoundingClientRect())
    .filter((r) => r.height && r.right > left && r.bottom > app.top).sort((a, b) => b.bottom - a.bottom);
  let edge = app.bottom - 12;
  for (const r of rows) if (r.top < edge && r.bottom > edge - 60) edge = r.top - 8;
  box.style.bottom = `${Math.max(12, Math.min(app.bottom - edge, app.height * .4))}px`;
}
function hostToast(kind, text) {
  window.parent.postMessage({ type: "multicam-toast", id: ++toasts.n, kind, text }, "*");
}
function hostMessage(e) {
  if (!fromParent(e, "multicam-host")) return;
  if (typeof e.data.theme === "string") { Theme.follow(e.data.theme); renderTheme(); }
  if (typeof e.data.toasts !== "boolean") return;
  toasts.host = e.data.toasts;
  if (toasts.host) for (const card of [...toasts.cards]) { closeToast(card); hostToast(card.kind, card.text); }
}

// ---------------------------------------------------------------- live updates
function connectWs() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${BASE}/ws`);
  state.ws = ws;
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "snapshot") {
      state.cameras = msg.cameras;
      state.cameras.forEach(keepTurn);
      state.layout = msg.layout;
      state.version = msg.version || "";
      state.previewQuality = msg.preview_quality || "";
      state.previewPresets = msg.preview_presets || [];
      state.update = msg.update || null;
      state.take = msg.take || null;
      state.holdRec = !!msg.hold_rec;
      state.elsewhere = msg.elsewhere || "";
      setSwitcher(msg.switcher);
      takeRoom(msg.room);
      takeLights(msg.lights);
      takeKit(msg.kit);
      takeScenes(msg.scenes);
      takeLending(msg.lending);
      state.cameras.forEach(trackRec);
      state.cameras.forEach((c) => { setFocusBoxes(c.id, c.state.focus_boxes); setRotation(c.id, c.rotation); takeGuides(c); });
      renderAll();
    } else if (msg.type === "pin_locked") {
      toast(`Many wrong PINs were tried. No new device can sign in with the PIN for ${Math.ceil(msg.seconds / 60)} minutes`, "error");
    } else if (msg.type === "freestyle_mark") {
      toast(msg.take_id ? "Marked" : "Marked (nothing is recording)", msg.take_id ? "ok" : "warning");
    } else if (msg.type === "camera_alert") {
      toast(msg.text, msg.level);
    } else if (msg.type === "room") {
      takeRoom(msg);
    } else if (msg.type === "lights") {
      takeLights(msg);
      renderScenes();
    } else if (msg.type === "kit") {
      takeKit(msg);
      renderScenes();
    } else if (msg.type === "lending") {
      takeLending(msg.lending);
    } else if (msg.type === "scenes") {
      takeScenes(msg);
    } else if (msg.type === "take") {
      state.take = msg.take?.recording ? msg.take : null;
      if (!$("#logSheet").classList.contains("hidden")) loadLog();
    } else if (msg.type === "switcher") {
      setSwitcher(msg.switcher);
      renderLive();
      renderScenes();
    } else if (msg.type === "switch") {
      // Tell the PiPrompter (when multicam is in its frame), whichever viewer made the cut
      if (PROMPTER_FILMS) window.parent.postMessage({ type: "multicam-switch", camera_id: msg.camera_id,
        camera_name: msg.camera_name, at: msg.at, ts: msg.ts, countdown: msg.countdown }, "*");
    } else if (msg.type === "update") {
      state.update = msg.update;
      renderUpdate();
    } else if (msg.type === "focus_boxes") {
      setFocusBoxes(msg.camera_id, msg.boxes);
    } else if (msg.type === "camera") {
      setFocusBoxes(msg.camera.id, msg.camera.state.focus_boxes);
      keepTurn(msg.camera);
      setRotation(msg.camera.id, msg.camera.rotation);
      const i = state.cameras.findIndex((c) => c.id === msg.camera.id);
      if (i >= 0) state.cameras[i] = msg.camera; else state.cameras.push(msg.camera);
      takeGuides(msg.camera);
      trackRec(msg.camera);
      updateCamera(msg.camera);
      renderScenes();
    }
  };
  ws.onclose = () => {
    // A phone signed out (new PIN, or phone access turned off) goes back to the PIN page
    fetch(`${BASE}/api/state`).then((r) => { if (r.status === 401 || r.status === 403) location.href = LOGIN; }).catch(() => {});
    setTimeout(connectWs, 1000);
  };
}

function trackRec(cam) {
  const s = cam.state;
  if (!s.recording) { delete state.recStart[cam.id]; return; }
  const start = Date.now() - (s.recording_for ?? 0) * 1000;     // from the server, so a page opened later is right too
  if (!state.recStart[cam.id] || (s.recording_for != null && Math.abs(state.recStart[cam.id] - start) > 2000)) state.recStart[cam.id] = start;
}
const unsureRec = (cam) => !!cam.state.recording_unsure;
// What a camera's own timer says. One that stops by itself (the A7 III) counts down, if its start was seen
function recText(cam) {
  if (unsureRec(cam)) return "REC?";
  const s = cam.state, ran = Date.now() - (state.recStart[cam.id] || Date.now());
  return s.recording_limit && s.recording_for != null && ran < s.recording_limit * 1000
    ? `${fmtTimer(s.recording_limit * 1000 - ran)} left` : fmtTimer(ran);
}
// Unsure: it dropped out while recording, or its time limit has passed. Only a person can look at the camera
async function settleCamera(cam) {
  if (cam.held && state.holdRec) return heldToast(cam);
  const lost = cam.state.recording_unsure === "lost";
  if (!await ask(`${cam.name} ${lost ? "dropped out while it was recording" : "has passed its time limit"}, so it may still be recording. Has it stopped?`,
    "It has stopped")) return;
  try { await api("POST", `/api/cameras/${cam.id}/stopped`); }
  catch (e) { toast(`${cam.name}: ${e.message}`, "error"); }
}

function fmtTimer(ms) {
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return (h ? `${h}:` : "") + `${pad(m)}:${pad(sec)}`;
}

// ---------------------------------------------------------------- cameras turned off, cameras on hold
// Off: still in the list, but multicam doesn't look for it or connect to it. Hold: nobody can change its
// settings, on any screen, until it is released. Both are kept by the server and the same for every viewer.
const isOn = (cam) => cam.enabled !== false;
const camsOn = () => state.cameras.filter(isOn);
const HELD = "On hold. Tap the padlock to release it";
const heldToast = (cam) => toast(`${cam.name} is on hold. Tap its padlock to release it`, "warning");
const recLocked = (cam) => !!cam.held && state.holdRec;

// A question in the page itself: a browser drops its own without a word inside another site's page, as in the PiPrompter.
// (test_asking.py keeps those out.) Red is for what stops a recording
let answer = null;
// more: [[label, answer]], other answers than yes and no, above those two
function ask(text, yes, red = false, more = []) {
  answer?.(false);
  const from = document.activeElement;
  $("#askYes").classList.toggle("recording", red);
  setText($("#askText"), text);
  setText($("#askYes"), yes);
  $("#askYes").classList.toggle("primary", !more.length);
  $("#askMore").replaceChildren(...more.map(([label, value]) => el("button", { class: "btn big primary", onclick: () => answer?.(value) }, label)));
  $("#ask").classList.remove("hidden");
  $("#askNo").focus({ preventScroll: true });
  return new Promise((done) => { answer = (ok) => { answer = null; $("#ask").classList.add("hidden"); from?.focus?.({ preventScroll: true }); done(ok); }; });
}

async function turnCamera(cam, on) {
  if (!on && (cam.state.recording || unsureRec(cam))) {
    const reach = cam.state.connected;   // one that dropped out can't be stopped from here
    if (!await ask(reach ? `${cam.name} is recording. Stop it and turn it off?`
      : `${cam.name} was recording when it dropped out. Turning it off here doesn't stop it: it records on until you stop it on the camera. Turn it off here?`,
    reach ? "Stop and turn off" : "Turn off", true)) return;
    if (reach && !await stopRecording(cam.id)) {
      toast(`${cam.name} didn't stop recording, so it is still on`, "error");
      return;
    }
  }
  try {
    await api("POST", `/api/cameras/${cam.id}/enabled`, { on });
    toast(on ? `${cam.name} is on` : `${cam.name} is off. Turn it on again here or in Cameras`, on ? "ok" : "info");
  } catch (e) { toast(`${cam.name}: ${e.message}`, "error"); }
}

// True once the camera itself says it has stopped
async function stopRecording(camId) {
  const rolls = () => { const s = state.cameras.find((c) => c.id === camId)?.state; return !!(s?.recording || s?.recording_unsure); };
  try { if (rolls()) await api("POST", `/api/cameras/${camId}/record`, { on: false }); } catch { return false; }
  for (let i = 0; i < 40 && rolls(); i++) await new Promise((r) => setTimeout(r, 200));
  return !rolls();
}

async function holdCamera(cam, on) {
  try {
    await api("POST", `/api/cameras/${cam.id}/hold`, { on });
    toast(on ? `${cam.name} is on hold: nobody can change its settings` : `${cam.name} released`, "ok");
  } catch (e) { toast(`${cam.name}: ${e.message}`, "error"); }
}

// The two switches at the top of a camera's settings
// ---------------------------------------------------------------- turned pictures
// For viewing only, and the same on every screen. The camera isn't touched, so it works on hold too.
const turning = new Map();   // camId -> { rotation, asks }: asked for here and not answered yet
async function setRotationOf(cam, rotation) {
  if (!cam) return api("POST", "/api/rotation", { rotation }).catch((e) => toast(e.message, "error"));
  const was = cam.rotation, id = cam.id;
  turning.set(id, { rotation, asks: (turning.get(id)?.asks || 0) + 1 });
  showRotation(cam, rotation);   // at once, so quick taps add up
  let failed = false;
  try { await api("POST", `/api/cameras/${id}/rotation`, { rotation }); } catch (e) { failed = true; toast(e.message, "error"); }
  const t = turning.get(id);
  if (--t.asks) return;
  turning.delete(id);
  const now = state.cameras.find((c) => c.id === id);
  if (failed && now) showRotation(now, was);
}
function showRotation(cam, rotation) {
  cam.rotation = rotation;
  setRotation(cam.id, rotation);
  updateCamera(cam);
}
// News from the server that is older than the last tap mustn't turn the picture back for a moment
const keepTurn = (cam) => { if (turning.has(cam.id)) cam.rotation = turning.get(cam.id).rotation; };
function turnCam(camId) {
  const cam = state.cameras.find((c) => c.id === camId);
  if (cam) setRotationOf(cam, ((cam.rotation || 0) + 90) % 360);
}

function renderRotateRows() {
  const cams = state.cameras, item = (label, r) => [label, cams.every((c) => (c.rotation || 0) === r), () => setRotationOf(null, r)];
  fill($("#rotateRows"), cams.map((c) => c.rotation), () => cams.length ? [
    optionRow("Rotate all", [item("Horizontal", 0), item("Vertical (90°)", 90), item("Vertical (270°)", 270)],
      "Turns the pictures on every screen, for viewing only. Recordings aren't changed. ⟳ under a picture turns just that one.")] : []);
}

function renderSwitches(cam) {
  const on = isOn(cam), held = !!cam.held;
  fill($("#camSwitches"), [cam.id, on, held, state.holdRec], () => [
    el("button", { class: "btn toggle" + (on ? " on" : ""), id: "powerBtn", title: on ? "Camera on" : "Turn on", "aria-pressed": on ? "true" : "false",
      ...(held && on ? { disabled: "" } : {}), onclick: () => turnCamera(focusCam(), !on) }, icon("power"), el("span", { class: "label" }, on ? "Camera on" : "Turn on")),
    el("button", { class: "btn toggle" + (held ? " on" : ""), id: "holdBtn", title: held ? "Release" : "Hold", "aria-pressed": held ? "true" : "false",
      onclick: () => holdCamera(focusCam(), !held) }, icon(held ? "lock" : "unlock"), el("span", { class: "label" }, held ? "Release" : "Hold")),
    el("span", { class: "hint" }, held ? `On hold: nobody can change this camera${state.holdRec ? "" : ". Its Record button still works"}`
      : on ? "Off stops looking for the camera. Hold locks its settings for everyone."
        : "Off: multicam isn't looking for this camera. Its setup is kept.")]);
}

// ---------------------------------------------------------------- grid
function gridCount() {
  const n = camsOn().length;
  if (state.layout === "1") return 1;
  if (state.layout === "2") return 2;
  if (state.layout === "4") return 4;
  // auto: fit cameras, plus an "add" slot if there's room and fewer than 2 cams
  if (n <= 1) return 1;
  if (n === 2) return 2;
  return Math.max(4, n);
}
// More than four: as many columns as make the pictures largest. Under each is a strip with its values and
// buttons. Where that leaves little for the picture (LOW) the buttons go: they are all there with a tap on the camera.
// The grid scrolls rather than let a picture get smaller than can be used.
const LOW = 250, LEAST_WIDE = 200, LEAST_HIGH = 160;
const stripUnder = (high) => (high < LOW ? 40 : 96);
function columnsFor(n, W, H, aspect) {
  let best = 1, size = 0;
  for (let cols = 1; cols <= Math.max(1, Math.min(n, Math.floor(W / LEAST_WIDE))); cols++) {
    const high = Math.max(LEAST_HIGH, H / Math.ceil(n / cols)), wide = Math.min(W / cols, (high - stripUnder(high)) * aspect);
    if (wide > size * 1.02) { best = cols; size = wide; }
  }
  return best;
}

// ---------------------------------------------------------------- battery, card, box power
// "45m", "1h 12m": short enough for a tile.
function fmtMinutes(m) {
  if (m == null) return "";
  m = Math.max(0, Math.floor(m));
  if (m < 60) return `${m}m`;
  if (m >= 100 * 60) return "99h+";
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

// The battery badge on a tile: "82% · 45m", with a bolt while charging.
function batteryShort(s) {
  const bt = s.battery_time;
  const pct = s.battery != null ? `${s.battery}%` : "";
  if (bt?.state === "charging") return `⚡ ${pct}`.trim();
  if (bt?.minutes != null) return pct ? `${pct} · ${fmtMinutes(bt.minutes)}` : fmtMinutes(bt.minutes);
  return pct;
}

// The single-camera view: "Battery 82% · about 45 min left".
function batteryLong(s) {
  const bt = s.battery_time;
  if (s.battery == null && bt?.minutes == null) return null;
  const pct = s.battery != null ? `Battery ${s.battery}%` : "Battery";
  if (!s.connected || !bt) return pct;
  const more = {
    charging: "charging / on power",
    estimating: "estimating time left…",
    steady: "not draining, time left —",
  }[bt.state];
  if (more) return `${pct} · ${more}`;
  const exact = bt.state === "native";
  return `${pct} · ${exact ? "" : "about "}${fmtMinutes(bt.minutes)} left`;
}

const batteryLow = (s) => (s.battery != null && s.battery <= 20) ||
  (s.battery_time?.minutes != null && s.battery_time.minutes < 15 && s.battery_time.state !== "charging");

// The card badge on a tile: "1h 12m", "≈38m", or a problem such as "No card".
function cardShort(s) {
  const c = s.storage;
  if (!c) return null;
  if (c.status) return c.status;
  if (c.minutes != null) return `${c.approx ? "≈" : ""}${fmtMinutes(c.minutes)}`;
  if (c.free_gb != null) return `${c.free_gb} GB`;
  if (c.shots != null) return `${c.shots} shots`;
  return null;
}

function cardLong(s) {
  const c = s.storage;
  if (!c) return null;
  const slot = c.slot ? ` (${c.slot})` : "";
  if (c.status) return `Card${slot}: ${c.status}`;
  if (c.note && c.minutes == null && c.free_gb == null && c.shots == null) return `Card time: ${c.note.charAt(0).toLowerCase()}${c.note.slice(1)}`;
  const parts = [];
  if (c.minutes != null) parts.push(`${c.approx ? "about " : ""}${fmtMinutes(c.minutes)} of recording left`);
  if (c.free_gb != null) parts.push(`${c.free_gb} GB free${c.total_gb ? ` of ${c.total_gb} GB` : ""}`);
  if (c.shots != null && c.minutes == null) parts.push(`${c.shots} photos left`);
  if (c.approx && c.bitrate_mbps) parts.push(`at ${c.bitrate_mbps} Mbit/s`);
  return parts.length ? `Card${slot}: ${parts.join(" · ")}` : null;
}

// A relay box's own power: "Box battery 78% · 2h 10m", "Supply voltage too low", ...
function boxPowerLong(s) {
  const p = s.box_power;
  if (!p) return null;
  const bits = [];
  const ups = p.ups;
  if (ups) {
    const time = ups.charging ? "charging" : ups.minutes != null ? `${fmtMinutes(ups.minutes)} left` : null;
    bits.push(`Box battery ${ups.percent}%${time ? ` · ${time}` : ""}`);
  }
  const th = p.throttled;
  if (p.low && p.message) bits.push(`Low power: ${p.message}`);
  else if (th?.under_voltage_since_boot) bits.push("Box power dipped too low since it started (OK now)");
  else if (!ups && th) bits.push("Box power OK");
  if (th?.throttled_now || th?.freq_capped_now) bits.push("box slowed down to save power or heat");
  return bits.join(" · ") || null;
}

function statusOf(cam) {
  const s = cam.state;
  if (!isOn(cam)) return ["", "Off"];
  if (s.connected) return ["ok", "Live"];
  if (s.connecting) return ["wait", s.note || "Connecting…"];
  if (s.error) return ["err", s.error];
  return ["", "Offline"];
}

// Turning a picture never moves a tile or its buttons. Only when turning is over does the grid change, once and in
// one step, and only where upright pictures gain from it: every picture upright (all side by side), or one of two
// (it needs less width). On phones and in the clean view a mix is fitted too: see placePictures().
const isUpright = (cam) => (cam.rotation || 0) % 180 === 90;
const GRID_SETTLES_MS = 1000;
// Upright on screen: turned, or a camera that sends an upright picture itself (then a turn makes it wide)
const sentTall = new Map();
function showsTall(cam) {
  const b = players.get(cam.id)?.bitmap;
  if (b) sentTall.set(cam.id, b.height > b.width);
  return isUpright(cam) !== !!sentTall.get(cam.id);
}
// The cameras in the grid, how many places it has, and those a phone shows as one slim row each (never connected yet)
function gridCams() {
  const waiting = phoneLook() && !onGlass() ? notSeen() : [], on = camsOn().filter((c) => !waiting.includes(c));
  const n = phoneLook() && state.layout === "auto" ? Math.max(1, on.length) : gridCount();
  return { waiting, on, n, shown: on.slice(0, n) };
}
let gridShape = null, gridNext = null, gridTimer = null;   // "uw": the first shown camera is upright, the second is wide

function settleGrid() {
  if (liveOn()) { clearTimeout(gridTimer); gridShape = gridNext = null; return; }
  const want = gridCams().shown.map((c) => (showsTall(c) ? "u" : "w")).join("");
  if (gridShape?.length !== want.length) { clearTimeout(gridTimer); gridShape = gridNext = want; }
  if (want === gridNext) return;
  gridNext = want;
  clearTimeout(gridTimer);
  if (want !== gridShape) gridTimer = setTimeout(() => { gridShape = gridNext; renderGrid(); drawAllNow(); }, GRID_SETTLES_MS);
}

function renderGrid() {
  settleGrid();
  if (liveOn()) return renderLiveGrid();
  const grid = $("#grid");
  const { waiting, on, n, shown } = gridCams(), off = [...waiting, ...state.cameras.filter((c) => !isOn(c))];
  grid.className = "grid" + (n === 2 ? " n2" : n === 4 ? " n4" : n > 4 ? " many" : "")
    + (n <= 4 && /^uu+$/.test(gridShape) ? " all-upright" : n === 2 && /^(uw|wu)$/.test(gridShape) ? ` ${gridShape}` : "");
  grid.style.setProperty("--shown", shown.length);
  if (n > 4) {
    grid.style.setProperty("--cols", columnsFor(n, grid.clientWidth, grid.clientHeight, ASPECT[/^u+$/.test(gridShape) ? "u" : "w"]));
    grid.classList.toggle("low-tiles", !phoneLook() && grid.clientHeight / Math.ceil(n / Number(grid.style.getPropertyValue("--cols"))) < LOW);
    grid.style.setProperty("--least", `${LEAST_HIGH}px`);
  }
  const old = new Map([...grid.querySelectorAll(".tile[data-id]")].map((t) => [t.dataset.id, t]));
  fill(grid, [n, shown.map((c) => c.id), !PRACTICE, off.map((c) => [c.id, c.name, isOn(c), unsureRec(c), c.elsewhere])], () =>
    [...Array.from({ length: n }, (_, i) => {
      const cam = shown[i];
      if (cam) return old.get(cam.id) || buildTile(cam);
      if (off.length && !on.length) return el("div", { class: "tile gg-on-picture empty" }, i || state.elsewhere ? null : "Every camera is off");
      return i === on.length && !PRACTICE
        ? el("div", { class: "tile gg-on-picture empty add", onclick: () => openAddCamera() }, icon("plus"), "Add camera")
        : el("div", { class: "tile gg-on-picture empty" });
    }),
    // The cameras that are off: one slim row under the pictures
    off.length ? el("div", { class: "off-row" }, off.map((c) => el("div", { class: "off-tile", "data-off": c.id },
      icon("power"), el("b", {}, c.name), el("span", { class: unsureRec(c) ? "unsure" : "", title: unsureRec(c) ? "It may still be recording" : null }, unsureRec(c) ? "REC?" : isOn(c) ? "Not connected" : "Off"),
      unsureRec(c) ? el("button", { class: "btn", "data-key": "settle", onclick: () => settleCamera(c) }, "It has stopped") : null,
      c.elsewhere ? null : el("button", { class: "btn", id: `turn-on-${c.id}`, onclick: () => turnCamera(c, !isOn(c)) }, isOn(c) ? "Turn off" : "Turn on")))) : null]);
  fitGrid(grid, shown, gridShape);
  for (const cam of shown) fillTile(grid.querySelector(`.tile[data-id="${cam.id}"]`), cam);
  if (state.quick && !grid.querySelector(`.tile[data-id="${state.quick.camId}"]`)) closeQuick();
  renderFocusBar();
  syncPlayers();
}

// ---------------------------------------------------------------- pictures
const hasPicture = (cam) => isOn(cam) && (cam.state.connected || cam.state.has_frame);

function syncPlayers() {
  for (const id of [...players.keys()]) {
    const cam = state.cameras.find((c) => c.id === id);
    if (!cam || !hasPicture(cam)) players.get(id).destroy();
  }
  const shown = [...(liveOn() ? liveOrder() : camsOn().slice(0, gridCount()))];
  if (state.focusId && !shown.includes(focusCam())) shown.push(focusCam());
  const waiting = liveOn() && (IN_FRAME || streamLight)
    ? shown.filter((c) => c && c.id !== liveCam().id && c.id !== state.focusId).map((c) => c.id) : [];
  // The Room page's own pictures (room-cams.js). A camera that only shows there comes at the slower rate
  for (const c of [...roomCamsShown(), ...lineCams(), ...throughCams()]) if (!shown.includes(c)) { shown.push(c); waiting.push(c.id); }
  playOnly(shown.filter((c) => c && hasPicture(c)).map((c) => c.id), waiting);
  for (const tile of document.querySelectorAll(".tile[data-id]")) {
    const cam = state.cameras.find((c) => c.id === tile.dataset.id);
    const canvas = tile.querySelector(".pic canvas");
    if (cam && hasPicture(cam)) attachView(canvas, cam.id); else detachView(canvas);
  }
  for (const card of document.querySelectorAll(".switch-card[data-cam]")) {
    const cam = state.cameras.find((c) => c.id === card.dataset.cam);
    const canvas = card.querySelector("canvas");
    if (cam && hasPicture(cam)) attachView(canvas, cam.id); else detachView(canvas);
  }
  renderRoomCams();
}

// Say clearly when the picture on screen isn't live.
function markFrozen(box, cam) {
  const p = players.get(cam.id);
  let text = "";
  if (hasPicture(cam)) {
    if (!cam.state.connected) text = "NOT LIVE · Reconnecting…";
    else if (p && p.bitmap && p.abort && performance.now() - p.frameAt > 2500) text = "NOT LIVE · Picture frozen";
  }
  const mark = box.querySelector(".frozen");
  mark.classList.toggle("hidden", !text);
  if (mark.textContent !== text) mark.textContent = text;
  box.classList.toggle("is-frozen", !!text);
}

const fpsText = () => ` · preview ${players.get(state.focusId)?.fps() ?? 0} fps`;

// ---- the preview's frame rate, in the corner of each picture
const fpsBadge = () => el("span", { class: "fps-badge hidden", title: "New pictures a second on this screen. The camera records at its own frame rate" },
  "Preview ", el("span", { class: "num" }), " fps");
const LIGHT_FPS = 15;   // most in the light copy, and what "Camera max" should reach at least
function fpsTarget(cam) {
  const chosen = Number(extraOf(cam, "preview_fps")?.value) || LIGHT_FPS;   // "Camera max" isn't a number
  return Math.min(chosen, streamLight ? LIGHT_FPS : chosen, players.get(cam.id)?.limit || chosen);
}
function fillFps(pic, cam) {
  const badge = pic.querySelector(".fps-badge"), p = players.get(cam.id);
  const show = tools.fps && hasPicture(cam) && cam.state.connected && !!p?.bitmap;
  badge.classList.toggle("hidden", !show);
  if (!show) return;
  const rate = p.rate();
  setText(badge.querySelector(".num"), rate === null ? "–" : rate.toFixed(1));
  badge.classList.toggle("bad", rate !== null && rate < 3);
  badge.classList.toggle("low", rate !== null && rate >= 3 && rate < fpsTarget(cam) / 2);
  // Never over a focus frame or the button that lets focus go
  const b = badge.getBoundingClientRect(), c = pic.querySelector("canvas").getBoundingClientRect();
  const over = (x1, y1, x2, y2) => x1 < b.right + 4 && x2 > b.left - 4 && y1 < b.bottom + 4 && y2 > b.top - 4;
  const reset = pic.querySelector(".focus-reset:not(.hidden)")?.getBoundingClientRect(), rot = cam.rotation || 0;
  const covers = (reset && over(reset.left, reset.top, reset.right, reset.bottom))
    || (tools.focusBoxes && (focusBoxes.get(cam.id) || []).some((f) => {
      const [u1, v1] = toScreen(rot, f.x, f.y), [u2, v2] = toScreen(rot, f.x + f.w, f.y + f.h);
      return over(c.left + Math.min(u1, u2) * c.width, c.top + Math.min(v1, v2) * c.height,
        c.left + Math.max(u1, u2) * c.width, c.top + Math.max(v1, v2) * c.height);
    }));
  badge.classList.toggle("away", !!covers);
}
function markFps() {
  for (const cam of state.cameras) for (const pic of document.querySelectorAll(
    `.tile[data-id="${cam.id}"] .pic, .switch-card[data-cam="${cam.id}"] .card-pic`)) fillFps(pic, cam);
}

function markAllFrozen() {
  if ($("#focusFps")) $("#focusFps").textContent = fpsText();
  for (const cam of state.cameras) {
    const tile = document.querySelector(`.tile[data-id="${cam.id}"] .pic`);
    if (tile) markFrozen(tile, cam);
    if (state.focusId === cam.id) markFrozen($(".focus-view"), cam);
    const inRoom = document.querySelector(`.room-cam[data-cam="${cam.id}"] .room-cam-pic`);
    if (inRoom) markFrozen(inRoom, cam);
  }
}

function buildTile(cam) {
  const tile = el("div", { class: "tile gg-on-picture", "data-id": cam.id, onclick: (e) => tileTap(e, cam.id) },
    el("div", { class: "pic", oncontextmenu: (e) => e.preventDefault() },
      el("canvas"),
      el("div", { class: "offline" }),
      fpsBadge(),
      el("div", { class: "frozen hidden" }),
      el("div", { class: "cut-count hidden" }),
      el("button", { class: "btn turn-off", "data-key": "turn-off", title: "Turn this camera off: multicam stops looking for it and keeps its setup",
        "aria-label": `Turn off ${cam.name}`, onclick: (e) => {
          e.stopPropagation();
          const now = state.cameras.find((c) => c.id === cam.id);
          if (now) now.held ? heldToast(now) : turnCamera(now, false);
        } }, icon("power"), el("span", { class: "word" }, "Turn off")),
      settingsButton(cam.id),
      el("div", { class: "lens-row hidden" }),
      stickButton(cam.id, "btn stick-open hidden"),
      el("div", { class: "top-left" },
        el("span", { class: "badge tally hidden" }, "LIVE"),
        el("span", { class: "badge name" }, el("span", { class: "status" }), el("span", { class: "label" }), el("span", { class: "from" })),
        el("span", { class: "badge held hidden", title: "On hold" }, icon("lock")),
        el("button", { class: "badge log hidden", tabindex: "-1", onclick: (e) => { e.stopPropagation(); if (!flipLut(cam.id)) openFocus(cam.id); } })),
      el("div", { class: "top-right" },
        el("span", { class: "badge rec hidden" }, el("span", { class: "dot" }), el("span", { class: "timer" }, "00:00")),
        el("span", { class: "badge power hidden" }, "Low power"),
        el("span", { class: "badge card hidden" }, icon("card"), el("span", { class: "card-text" })),
        el("span", { class: "badge batt hidden" })),
      el("button", { class: "btn focus-reset hidden", tabindex: "-1",
        onclick: (e) => { e.stopPropagation(); applySetting(cam.id, "focus_reset", "1"); } })),
    el("div", { class: "bottom" }));
  fillTile(tile, cam);
  return tile;
}

// "LOG" while the camera is in log, and whether its picture has a viewing LUT on it on this screen. A tap turns that on or off.
function fillLog(badge, cam) {
  const colour = cam.state.colour, lut = lutOf(cam.id);
  badge.classList.toggle("hidden", !cam.state.connected || !colour?.log);
  if (!colour?.log) return;
  setText(badge, `${colour.sure ? "LOG" : "LOG?"}${lut ? " · LUT" : ""}`);
  badge.title = `${colour.text}. ${lut ? `Shown with ${lut}, tap to see it as it is recorded` : "Shown as it is recorded, so it looks grey and dark. Tap to put a viewing LUT on"}`;
  badge.setAttribute("aria-label", badge.title);
}

function fillTile(tile, cam) {
  const s = cam.state;
  const [cls, text] = statusOf(cam);
  tile.classList.toggle("recording", s.recording && !unsureRec(cam));
  tile.classList.toggle("upright", isUpright(cam));
  tile.classList.toggle("ctl", clean.cam === cam.id);
  fillTally(tile, cam);
  tile.querySelector(".status").className = "status " + cls;
  setText(tile.querySelector(".label"), cam.name);
  setText(tile.querySelector(".from"), onDevice(cam) ? `on ${onDevice(cam)}` : "");
  const off = tile.querySelector(".offline");
  off.classList.toggle("hidden", hasPicture(cam));
  fill(off, [cam.name, text], () => [el("b", {}, cam.name), el("span", {}, text)]);
  tile.querySelector(".turn-off").setAttribute("aria-label", `Turn off ${cam.name}`);
  tile.querySelector(".stick-open").classList.toggle("hidden", !stickMovers(cam.id).length || stick.on === cam.id);
  fillLenses(tile.querySelector(".lens-row"), cam);
  markFrozen(tile.querySelector(".pic"), cam);
  fillTouch(tile.querySelector(".pic canvas"), tile.querySelector(".focus-reset"), cam);
  const batt = tile.querySelector(".badge.batt");
  const battText = s.connected ? batteryShort(s) : "";
  batt.classList.toggle("hidden", !battText);
  batt.classList.toggle("low", batteryLow(s));
  setText(batt, battText);
  const card = tile.querySelector(".badge.card");
  const cardText = s.connected ? cardShort(s) : null;
  card.classList.toggle("hidden", !cardText);
  card.classList.toggle("low", s.storage?.level === "low");
  card.classList.toggle("critical", s.storage?.level === "critical");
  card.title = cardLong(s) || "";
  setText(card.querySelector(".card-text"), cardText || "");
  const power = tile.querySelector(".badge.power");
  power.classList.toggle("hidden", !s.box_power?.low);
  power.title = boxPowerLong(s) || "";
  // The clean view keeps only what needs you: a battery under 15% or 15 minutes, a card that is low or has a problem
  batt.classList.toggle("fine", !(s.battery < 15 && s.battery != null) && !(s.battery_time?.minutes != null && s.battery_time.minutes < 15 && s.battery_time.state !== "charging"));
  card.classList.toggle("fine", !["low", "critical"].includes(s.storage?.level));
  tile.querySelector(".badge.held").classList.toggle("hidden", !cam.held);
  fillLog(tile.querySelector(".badge.log"), cam);
  const bottom = tile.querySelector(".bottom");
  bottom.classList.toggle("stale", !s.connected);
  fillStrip(bottom, cam);
  // The strip's REC button shows the timer; the badge is for a camera that dropped while recording,
  // for the thumbnails in live switching, which have no strip, and while the focus bar lies over the strip.
  const thumb = liveOn() && !tile.classList.contains("on-air");
  const rec = tile.querySelector(".badge.rec");
  rec.classList.toggle("unsure", unsureRec(cam));
  setText(rec.querySelector(".timer"), recText(cam));
  rec.classList.toggle("hidden", !(s.recording || unsureRec(cam)) || (s.connected && !thumb && focusBar.on?.camId !== cam.id && !cleanHides(cam.id)));
}

// A phone's or tablet's camera, on its picture as in a camera app: flip between front and back, and the lenses of that side
function fillLenses(row, cam) {
  const s = cam.state, side = extraOf(cam, "lens"), lens = extraOf(cam, "lens_zoom");
  const sides = side?.options || [], some = lens?.options || [];
  const there = s.connected && (sides.length > 1 || some.length > 1);
  row.classList.toggle("hidden", !there);
  if (!there) return;
  const asked = (item) => state.pending[`${cam.id}/${item.key}`];
  const why = (item) => (cam.held ? HELD : item.readonly ? item.hint || "It can't be changed right now" : null);
  const press = (item, value) => (e) => {
    e.stopPropagation();
    if (cam.held) heldToast(cam);
    else if (item.readonly) toast(why(item));
    else if (asked(item) === undefined && value !== item.value) applySetting(cam.id, item.key, value);
  };
  fill(row, [cam.id, cam.name, cam.held, side && [side.value, sides, side.readonly, asked(side)], lens && [lens.value, some, lens.readonly, asked(lens)]], () => {
    const next = sides[(sides.indexOf(side?.value) + 1) % sides.length];
    return [sides.length > 1 ? el("button", { class: "btn flip" + (asked(side) !== undefined ? " pending" : ""), "data-key": "flip",
      title: why(side) || `Flip to the ${next.toLowerCase()} camera`, "aria-label": `Flip ${cam.name} to the ${next.toLowerCase()} camera`,
      ...(why(side) ? { "aria-disabled": "true" } : {}), onclick: press(side, next) }, icon("flip")) : null,
    some.length > 1 ? el("div", { class: "lenses", role: "group", "aria-label": `Lens of ${cam.name}` }, some.map((v) => {
      const on = (asked(lens) ?? lens.value) === v;
      return el("button", { class: "btn" + (on ? " on" : ""), "data-key": `lens-${v}`, "aria-pressed": on ? "true" : "false", title: why(lens) || `${v} lens`,
        ...(why(lens) ? { "aria-disabled": "true" } : {}), onclick: press(lens, v) }, v);
    })) : null];
  });
}

function updateCamera(cam) {
  const tile = document.querySelector(`.tile[data-id="${cam.id}"]`);
  if (tile && isOn(cam)) { fillTile(tile, cam); settleGrid(); }
  else renderGrid();
  fillCardStrip(cam);
  if (state.quick?.camId === cam.id) renderQuick();
  if (focusBar.on) renderFocusBar();
  syncPlayers();
  if (state.focusId === cam.id) renderFocus();
  renderTop();
  if (!$("#manager").classList.contains("hidden")) renderCamList();
  renderCamSheet();
  if (!$("#toolSheet").classList.contains("hidden")) { renderPreviewRows(); renderHoldRows(); renderRotateRows(); }
}

// ---------------------------------------------------------------- theme (theme.js)
function renderTheme() {
  const now = Theme.current();
  fill($("#themeBox"), [Theme.host], () => [el("b", {}, "Theme"),
    Theme.host ? el("span", { class: "hint" }, "Follows the PiPrompter's theme")
      : el("div", { class: "theme-choices" }, Theme.NAMES.map(([name, label]) =>
        el("button", { class: "btn", "data-key": `theme-${name}`,
          onclick: () => { Theme.choose(name); renderTheme(); } }, el("i", { class: "theme-dot", "data-gg-theme": name }), label))),
    Theme.host ? null : el("span", { class: "hint" }, "For this screen only")]);
  for (const b of $("#themeBox").querySelectorAll("button")) {   // the same buttons, so the controller stays where it is
    const on = b.dataset.key === `theme-${now}`;
    b.classList.toggle("on", on);
    b.setAttribute("aria-pressed", on ? "true" : "false");
  }
}

// ---------------------------------------------------------------- top bar
function renderTop() {
  setText($("#appVersion"), state.version ? `v${state.version}` : "");
  setText($("#managerVersion"), state.version ? `Multicam v${state.version}` : "");
  renderUpdate();
  const live = state.cameras.filter((c) => c.state.connected).length;
  const recording = state.cameras.filter((c) => c.state.recording && c.state.connected).length, unsure = state.cameras.filter(unsureRec).length;
  const on = camsOn().length, off = state.cameras.length - on;
  $("#summary").textContent = state.cameras.length
    ? `${live}/${on} live${recording ? ` · ${recording} recording` : ""}${unsure ? ` · ${unsure} may be recording` : ""}${off ? ` · ${off} off` : ""}`
    : "No cameras yet";
  // Inside the PiPrompter the button is its freestyle button: it shows what the prompter says
  const btn = $("#recAllBtn"), rolls = PROMPTER_FILMS ? shoot.recording : recording > 0;
  btn.classList.toggle("hidden", PROMPTER_FILMS && !shoot.known);
  btn.classList.toggle("recording", rolls);
  setText($("#recAllLabel"), rolls ? "Stop all" : PROMPTER_FILMS && shoot.starting ? "Starting…" : "Record all");
  btn.title = PROMPTER_FILMS ? shoot.label : "";
  btn.disabled = !PROMPTER_FILMS && live === 0;
  const rolling = state.cameras.some((c) => c.state.recording);
  const mark = $("#markBtn");
  mark.classList.toggle("off", !rolling);   // keeps its place, so nothing in the bar moves
  mark.disabled = !rolling;
  setText($("#recAllTime"), recAllTimer());
  setText($("#layoutLabel"), { auto: "Auto", "1": "1", "2": "1×2", "4": "2×2" }[state.layout] || "Auto");
  renderCharge();
  fitTopbar();
  renderRecFloat();
}

// The top bar is always one line: what doesn't fit is made shorter, then goes into the More menu (the
// steps are in style.css). Measured, not guessed from the window's width, as the bar's buttons vary.
let fittedFor = "";
function fitTopbar() {
  const bar = $(".topbar"), brand = $(".brand"), hidden = (id) => $(id).classList.contains("hidden");
  const what = [bar.clientWidth, getComputedStyle(bar).height, hidden("#homeBtn"), hidden("#fullBtn"), hidden("#layoutBtn"), hidden("#recAllBtn"),
    hidden("#lightsBtn"), hidden("#kitBtn"), hidden("#scenesBtn"), hidden("#addBtn"), hidden("#showMeBtn"), hidden("#chargeBtn"), hidden("#updateBtn"), $("#updateBtn").textContent, state.version].join("|");
  if (what === fittedFor || !bar.clientWidth) return;
  fittedFor = what;
  const summary = $("#summary");
  summary.classList.remove("hidden");
  const fits = () => bar.scrollWidth <= bar.clientWidth && brand.scrollWidth <= brand.clientWidth + 1;
  for (let step = 0; step <= 5; step++) {
    for (let i = 0; i <= 4; i++) bar.classList.toggle(`fit-${i}`, i < step);
    if (fits()) break;
  }
  summary.classList.toggle("hidden", summary.clientWidth < 80);   // a few letters and dots say nothing
  if (!bar.classList.contains("fit-3")) closeMore();
}

const MORE = [["#homeBtn", () => "Back to Studio"], ["#layoutBtn", () => `Layout: ${$("#layoutLabel").textContent}`], ["#toolsBtn", () => "Tools"],
  ["#chargeBtn", () => ($("#chargeBtn").querySelector(".charge-say").textContent === "–" ? "Batteries" : `Batteries, lowest ${$("#chargeBtn").querySelector(".charge-say").textContent}`)], ["#lightsBtn", () => "Room"], ["#kitBtn", () => "Kit"], ["#scenesBtn", () => "Scenes"], ["#addBtn", () => "Add a device"], ["#showMeBtn", () => "Show me how"], ["#camerasBtn", () => "Cameras"], ["#fullBtn", () => $("#fullBtn").title || "Full screen"]];
function openMore() {
  $("#moreMenu").replaceChildren(...MORE.filter(([id]) => !(IN_STUDIO && id === "#fullBtn") && !$(id).classList.contains("hidden")).map(([id, label]) => {
    const text = el("span", {}, label());
    return el("button", { class: "btn quiet", role: "menuitem", id: `more-${id.slice(1)}`, onclick: () => {
      if (id !== "#layoutBtn") closeMore();   // the layout has several steps to go through
      $(id).click();
    } }, $(id).querySelector(".icon").cloneNode(true), text);
  }));
  $("#moreMenu").classList.remove("hidden");
  $("#moreBtn").setAttribute("aria-expanded", "true");
}
function closeMore() {
  $("#moreMenu").classList.add("hidden");
  $("#moreBtn").setAttribute("aria-expanded", "false");
}
const moreOpen = () => !$("#moreMenu").classList.contains("hidden");

// How long the longest-running camera has been recording, for Stop all ("" when none is)
function recAllTimer() {
  if (PROMPTER_FILMS) return shoot.recording && shoot.started ? fmtTimer(Math.max(0, Date.now() - shoot.started)) : "";
  const starts = state.cameras.filter((c) => c.state.recording && state.recStart[c.id]).map((c) => state.recStart[c.id]);
  return starts.length ? fmtTimer(Date.now() - Math.min(...starts)) : "";
}

function tickTimers() {
  setText($("#recAllTime"), recAllTimer());
  renderRecFloat();
  for (const cam of state.cameras) {
    if (!state.recStart[cam.id]) continue;
    const t = recText(cam);
    document.querySelectorAll(`.tile[data-id="${cam.id}"] .timer`).forEach((e) => (e.textContent = t));
    if (state.focusId === cam.id) setText($("#focusRec .timer"), t);
  }
}

// ---------------------------------------------------------------- focus view
function focusCam() { return state.cameras.find((c) => c.id === state.focusId); }

function openFocus(id) {
  closeQuick();
  closeFocusBar();
  state.focusId = id;
  closePicker();
  $("#focus").classList.remove("hidden");
  $(".panel-body").scrollTop = 0;
  renderFocus();
  tabInView();
  placeStick();
  tellSettings();
}

function closeFocus() {
  state.focusId = null;
  tellSettings();
  closePicker();
  detachView($("#focusImg"));
  $("#focus").classList.add("hidden");
  renderGrid();
  closeStick();
}

function stepFocus(dir) {
  const i = state.cameras.findIndex((c) => c.id === state.focusId);
  if (i < 0 || state.cameras.length < 2) return;
  const next = state.cameras[(i + dir + state.cameras.length) % state.cameras.length];
  state.focusId = next.id;
  closePicker();
  renderFocus();
}

function renderFocus() {
  if (stick.on && stick.on !== state.focusId) closeStick();
  fillStickOpen();
  const cam = focusCam();
  if (!cam) return closeFocus();
  const s = cam.state;
  fillLenses($("#focusLens"), cam);
  markFrozen($(".focus-view"), cam);
  const [, text] = statusOf(cam);
  $("#focusOffline").classList.toggle("hidden", hasPicture(cam));
  fill($("#focusOffline"), [cam.name, text], () => [el("b", {}, cam.name), el("span", {}, text)]);
  setText($("#focusName"), cam.name);
  $("#focusRec").classList.toggle("hidden", !s.recording && !unsureRec(cam));
  $("#focusRec").classList.toggle("unsure", unsureRec(cam));
  setText($("#focusRec .timer"), recText(cam));
  $("#focusLive").classList.toggle("hidden", !(liveOn() && state.switcher.camera_id === cam.id));
  const format = ["mode", "resolution", "frame_rate"].map((k) => s.settings[k]).filter(Boolean).join(" · ");
  $("#focusFormat").classList.toggle("hidden", !format || !s.connected);
  setText($("#focusFormat"), format);
  fillLog($("#focusLog"), cam);
  const multi = state.cameras.length > 1;
  $("#prevCam").classList.toggle("hidden", !multi);
  $("#nextCam").classList.toggle("hidden", !multi);

  const about = [s.model || cam.driver_label, s.connected ? null : text].filter(Boolean).join(" · ");
  const battLine = batteryLong(s);
  const cardLine = s.connected ? cardLong(s) : null;
  const powerLine = boxPowerLong(s);
  const box = boxVersion(cam);
  const lv = s.storage?.level;
  // Short, and what needs you first, as the end is cut off when there is no room. The whole story: the tooltip, or a tap
  const batt = batteryShort(s), card = s.connected ? cardShort(s) : null, power = s.box_power;
  const gb = s.storage?.minutes != null && s.storage.free_gb != null ? ` (${s.storage.free_gb} GB)` : "";
  fill($("#focusMeta"), [about, s.connected, box, state.boxUpdating[cam.id], battLine, cardLine, lv, powerLine,
    batteryLow(s), s.box_power?.low], () => {
    const bits = [[batt && `Battery ${batt}`, batteryLow(s) && "warn"],
      [card && (/^card|^no card/i.test(card) ? card : `Card ${card}${gb}`), lv === "critical" ? "bad" : lv === "low" && "warn"],
      [powerLine && (power?.low || !box ? powerLine : null), power?.low && "bad"],
      [box && (cam.state.box_version ? `Box v${cam.state.box_version}` : box.text), box?.warn && "warn"]].filter(([line]) => line)
      .sort((a, b) => !!b[1] - !!a[1]);
    $("#focusMeta").title = [about, battLine, cardLine, powerLine, box?.text].filter(Boolean).join("\n");
    return [boxUpdateButton(cam, box), ...bits.filter(([, bad]) => bad).map(([line, bad]) => el("span", { class: `meta-line ${bad}` }, line)),
      el("span", { class: "meta-line" }, about, s.connected ? el("span", { id: "focusFps" }, fpsText()) : null),
      ...bits.filter(([, bad]) => !bad).map(([line]) => el("span", { class: "meta-line" }, line))];
  });

  const recBtn = $("#focusRecBtn");
  const unsure = unsureRec(cam);
  recBtn.classList.toggle("recording", s.recording && !unsure);
  setText(recBtn.querySelector(".label"), unsure && !s.connected ? "It has stopped" : s.recording || unsure ? "Stop recording" : "Record");
  recBtn.disabled = !(s.connected || unsure) || recLocked(cam);
  renderSwitches(cam);

  const recordingKeys = RECORDING_ORDER.filter((k) => s.settings[k] !== undefined);
  renderSettings($("#exposureSettings"), cam, SETTING_ORDER);
  renderSettings($("#recordingSettings"), cam, recordingKeys);
  const extra = (s.extra || []).filter((e) => e.key !== "focus_position");   // that's the focus wheel, above the settings
  renderExtra($("#exposureExtra"), cam, inSections("Exposure", extra.filter((e) => e.group === "Exposure")));
  const groups = EXTRA_TABS.filter((g) => extra.some((e) => e.group === g));
  syncExtraTabs(groups);
  for (const g of groups) renderExtra(document.querySelector(`.tab[data-tab="x-${g}"] .settings`), cam,
    inSections(g, [...(g === "Focus" ? touchItems(cam) : []), ...extra.filter((e) => e.group === g)], s.colour));
  const focusTab = document.querySelector('.tab[data-tab="x-Focus"]');
  if (focusTab && wheels.menu.box.parentElement !== focusTab) focusTab.prepend(wheels.menu.box);
  wheels.menu.update(cam.id);
  fillTouch($("#focusImg"), $("#focusReset"), cam);
  const tabs = ["exposure", "monitor", ...(recordingKeys.length ? ["recording"] : []), ...groups.map((g) => `x-${g}`)];
  showTab(tabs.includes(state.tab) ? state.tab : "exposure", recordingKeys.length > 0);
  if (hasPicture(cam)) attachView($("#focusImg"), cam.id, $("#histogram")); else detachView($("#focusImg"));
  syncPlayers();
  $("#copyBtn").classList.toggle("hidden", !multi);
  $("#copyBtn").disabled = !s.connected;
  renderPicker();
  renderToolButtons();
}

function openTab(tab) {
  state.tab = tab;
  $(".panel-body").scrollTop = 0;
  renderFocus();
  tabInView();
}
// The chosen section in view, with a bit of the one beside it; and which edges have more to scroll to
function tabInView() {
  const tabs = $("#tabs"), on = tabs.querySelector(".on");
  if (on) {
    const a = tabs.getBoundingClientRect(), b = on.getBoundingClientRect(), beside = 56;
    if (b.left < a.left + beside) tabs.scrollLeft -= a.left + beside - b.left;
    else if (b.right > a.right - beside) tabs.scrollLeft += b.right - a.right + beside;
  }
  hintTabs();
}
function hintTabs() {
  const tabs = $("#tabs"), left = tabs.scrollLeft, more = tabs.scrollWidth - tabs.clientWidth - left;
  tabs.classList.toggle("more-left", left > 4);
  tabs.classList.toggle("more-right", more > 4);
}

// LB / RB on a controller: the tab before or after
function stepTab(dir) {
  const tabs = [...$("#tabs").children].filter((b) => !b.classList.contains("hidden"));
  const i = tabs.findIndex((b) => b.classList.contains("on"));
  closePicker();
  openTab(tabs[(i + dir + tabs.length) % tabs.length].dataset.tab);
}

function showTab(tab, hasRecording) {
  for (const b of $("#tabs").children) {
    b.classList.toggle("on", b.dataset.tab === tab);
    if (b.dataset.tab === "recording") b.classList.toggle("hidden", !hasRecording);
  }
  for (const t of document.querySelectorAll(".tab")) t.classList.toggle("on", t.dataset.tab === tab);
}

// One tab button and tab per group of extra settings, placed before Monitor.
const wheels = { quick: new FocusWheel(), menu: new FocusWheel() };

function syncExtraTabs(groups) {
  const bar = $("#tabs"), body = $(".panel-body");
  for (const b of [...bar.querySelectorAll("[data-tab^='x-']")]) if (!groups.includes(b.dataset.tab.slice(2))) b.remove();
  for (const t of [...body.querySelectorAll(".tab[data-tab^='x-']")]) if (!groups.includes(t.dataset.tab.slice(2))) t.remove();
  for (const g of groups) {
    if (bar.querySelector(`[data-tab="x-${g}"]`)) continue;
    bar.insertBefore(el("button", { "data-tab": `x-${g}` }, g), bar.querySelector("[data-tab='monitor']"));
    body.insertBefore(el("div", { class: "tab", "data-tab": `x-${g}` }, el("div", { class: "settings" })),
      body.querySelector(".tab[data-tab='monitor']"));
  }
}

// How each tab is laid out: [heading, settings], most used first. A camera shows the ones it has; any that
// aren't listed come last. The first heading of a tab can be null.
const SECTIONS = {
  Exposure: [[null, ["exposure_comp", "metering", "exposure_mode", "ae_lock"]],
    ["White balance", ["kelvin", "wb_lock", "wb_priority", "wb_shift_ab", "wb_shift_gm"]],
    ["Auto exposure", ["iso_auto_min", "iso_auto_max", "auto_slow_shutter", "face_metering"]]],
  Focus: [["Tap to focus", ["touch_info", "touch_function", "remote_touch_function", "focus_aim", "focus_reset"]],
    ["Focus", ["focus_mode", "focus_area", "autofocus", "af_hold", "tracking", "tracking_af_on"]],
    ["Faces and subjects", ["subject_recognition", "recognition_target", "eye_select", "face_eye_af", "registered_face_priority"]],
    ["How autofocus behaves", ["af_transition_speed", "af_subject_shift", "af_assist"]],
    ["Manual focus", ["focus_nudge", "magnifier", "magnifier_move", "magnifier_time", "touch_function_mf"]],
    ["On the camera's own screen", ["touch_operation", "face_frame_display", "focus_map"]],
    ["Photos", ["af_tracking_sensitivity", "af_priority_s", "af_priority_c", "af_with_shutter", "pre_af", "af_illuminator",
      "aperture_drive_af", "magnifier_initial", "magnifier_af"]]],
  Image: [["Look", ["picture_profile", "pp_gamma", "pp_colour_mode", "log_shooting", "log_gamut", "creative_look", "dro", "soft_skin", "picture_effect"]],
    ["In this picture profile", ["pp_black_level", "pp_black_gamma_range", "pp_black_gamma_level", "pp_knee_mode",
      "pp_knee_max_point", "pp_knee_sensitivity", "pp_knee_point", "pp_knee_slope",
      "pp_saturation", "pp_colour_phase", "pp_depth_red", "pp_depth_green",
      "pp_depth_blue", "pp_depth_cyan", "pp_depth_magenta", "pp_depth_yellow",
      "pp_detail_level", "pp_detail_mode", "pp_detail_vh", "pp_detail_bw",
      "pp_detail_limit", "pp_detail_crispening", "pp_detail_highlight"]],
    ["Adjust the creative look", ["look_contrast", "look_highlights", "look_shadows", "look_fade", "look_saturation",
      "look_sharpness", "look_clarity"]],
    ["Lens corrections", ["lens_breathing", "lens_shading", "lens_chromatic", "lens_distortion"]],
    ["What the camera's screen shows", ["gamma_assist", "gamma_assist_type", "liveview_effect"]]],
  Movie: [["Recording", ["movie_format", "movie_frame_rate", "movie_setting", "movie_media"]],
    ["Stabiliser and crop", ["steadyshot", "aps_c"]],
    ["Sound", ["audio_recording", "wind_noise", "audio_level"]],
    ["Cards and proxies", ["auto_switch_media", "proxy_recording", "proxy_format"]],
    ["Slow and quick motion", ["sq_record_rate", "sq_frame_rate"]],
    ["Time code", ["timecode_run", "timecode_make", "userbit_time"]]],
  Other: [["Camera", ["priority_key", "liveview_quality", "overheating", "auto_power_off_temp", "usb_power", "zoom_setting",
      "body_lock", "beeps"]],
    ["HDMI", ["hdmi_info", "hdmi_resolution", "hdmi_rec_media", "hdmi_audio", "hdmi_timecode", "hdmi_control"]],
    ["The camera's own screen", ["display_mode", "finder_monitor", "grid_lines", "grid_type", "screen_counter"]]],
};

function inSections(group, items, colour = null) {
  const plan = SECTIONS[group];
  if (!plan) return items;
  const left = new Map(items.map((e) => [e.key, e])), out = [];
  if (group === "Image" && items.length) out.push({ key: "h:log", type: "text", label: "Log",
    value: colour ? (colour.log ? (colour.sure ? "In log" : "Probably") : colour.sure ? "Not in log" : "Probably not") : "Not known",
    hint: colour ? `${colour.text}${colour.log ? ". The picture here has a viewing LUT while LUT is on; the recording doesn't" : ""}`
      : "This camera doesn't say over this connection" });
  const add = (heading, some) => {
    if (some.length && heading) out.push({ key: `h:${heading}`, type: "heading", label: heading });
    out.push(...some);
  };
  for (const [heading, keys] of plan) {
    const some = keys.map((k) => left.get(k)).filter(Boolean);
    for (const e of some) left.delete(e.key);
    add(heading, some);
  }
  add(out.length ? "More" : null, [...left.values()]);
  return out;
}

function renderExtra(box, cam, items) {
  const s = cam.state;
  const rows = items.map((e) => ({ ...e, asked: state.pending[`${cam.id}/${e.key}`] }));
  fill(box, [cam.id, s.connected, rows, cam.held], () => rows.map((e) => {
    if (e.type === "heading") return el("h4", {}, e.label);
    const value = String(e.asked ?? e.value ?? "—");
    const off = !s.connected || cam.held || e.readonly ? { disabled: "" } : {};
    const cls = "setting" + (e.asked !== undefined ? " pending" : "");
    const head = el("small", {}, e.label);
    const hint = e.hint ? el("em", { class: "hint" }, e.hint) : null;
    if (e.type === "button" && e.options.length === 1) {   // one button: the same size as a setting
      return el("button", { class: cls + " one", onclick: () => (e.key === "focus_aim" ? openAim(cam.id, "focus") : applySetting(cam.id, e.key, e.options[0])), ...off },
        head, el("span", { class: "long" }, e.options[0]), hint);
    }
    if (e.type === "button") {
      return el("div", { class: "setting wide action" }, head, hint,
        el("div", { class: "action-row", style: `--n:${e.options.length > 4 ? 3 : e.options.length || 1}` }, (e.options.length ? e.options : ["Go"]).map((o) =>
          el("button", { class: "btn", onclick: () => applySetting(cam.id, e.key, o), ...off }, o))));
    }
    if (e.type === "range") {
      // Type any number, or drag. The camera snaps it to its own finest step if it has to, and says so.
      const unit = e.key === "kelvin" ? "K" : "";
      const num = el("input", { type: "number", min: e.min, max: e.max, step: "any", inputmode: "numeric",
        value: Number(value) || "", placeholder: "—", "aria-label": `${e.label} (type a value)`, ...off });
      const input = el("input", { type: "range", min: e.min, max: e.max, step: e.step || 1,
        value: Number(value) || e.min, "aria-label": e.label, ...off });
      const send = (v) => {
        const n = Number(v);
        if (!Number.isFinite(n) || String(v).trim() === "") return;
        if (n < e.min || n > e.max) toast(`${e.label}: ${e.min}–${e.max}${unit}`, "warning");
        applySetting(cam.id, e.key, String(Math.min(e.max, Math.max(e.min, n))));
      };
      input.addEventListener("input", () => { num.value = input.value; });
      input.addEventListener("change", () => send(input.value));
      num.addEventListener("change", () => send(num.value));
      num.addEventListener("keydown", (ev) => { if (ev.key === "Enter") num.blur(); });
      const entry = el("div", { class: "range-entry" }, num, unit ? el("span", { class: "unit" }, unit) : null,
        el("span", { class: "range-limits" }, `${e.min}–${e.max}${unit}`));
      return el("div", { class: cls + " wide range" }, head, entry, input, hint);
    }
    const big = el("span", { class: value.length > 7 ? "long" : "" }, value);
    if (e.type === "text") return el("button", { class: "setting" + (hint ? " wide" : ""), disabled: "" }, head, big, hint);
    const toggle = e.type === "toggle";
    return el("button", { class: cls + (toggle ? " toggle" + (value === "On" ? " on" : "") : ""),
      onclick: toggle ? () => applySetting(cam.id, e.key, value === "On" ? "Off" : "On") : () => openPicker(cam.id, e.key),
      ...off }, head, big, hint);
  }));
}

// The white balance, with its number when it is one: "5600K" rather than "Kelvin"
function wbText(s) {
  const value = s.settings.white_balance, k = parseInt(s.extra.find((e) => e.key === KELVIN_KEY)?.value, 10);
  return /^(kelvin|colou?r temp)/i.test(value) && k > 0 ? `${k}K` : value;
}

function renderSettings(box, cam, keys) {
  const s = cam.state;
  const rows = keys.map((k) => {
    const value = (k === "white_balance" ? wbText(s) : s.settings[k]) ?? "—", asked = state.pending[`${cam.id}/${k}`];
    return { k, value: asked ?? value, pending: asked !== undefined,
      locked: !s.connected || cam.held || !(s.options[k] || []).length || (s.recording && RECORDING_ORDER.includes(k)) };
  });
  fill(box, [cam.id, rows], () => rows.map(({ k, value, pending, locked }) =>
    el("button", { class: "setting" + (pending ? " pending" : ""), "data-setting": k, onclick: () => openPicker(cam.id, k),
      ...(locked ? { disabled: "" } : {}) },
    el("small", {}, SETTING_LABELS[k] || k), el("span", { class: value.length > 7 ? "long" : "" }, value))));
}

// ---------------------------------------------------------------- touch to focus
// Tap a picture, in the grid or in the large view, to focus there. cam.state.touch is null on cameras without it.

async function focusAt(camId, canvas, clientX, clientY) {
  const cam = state.cameras.find((c) => c.id === camId), touch = cam?.state.touch;
  if (!touch || !cam.state.connected) return;
  if (cam.held) return heldToast(cam);
  const r = canvas.getBoundingClientRect();
  const u = (clientX - r.left) / r.width, v = (clientY - r.top) / r.height;
  if (!(u >= 0 && u <= 1 && v >= 0 && v <= 1)) return;   // the black beside the picture
  return focusOn(camId, ...toCamera(cam.rotation || 0, u, v));   // the camera's own frame, whichever way the picture is shown
}
// x, y: 0..1 in the camera's own frame. A tap, and the cross of the controller (focuspoint.js)
async function focusOn(camId, x, y) {
  const cam = state.cameras.find((c) => c.id === camId), touch = cam?.state.touch;
  if (!touch || !cam.state.connected) return;
  if (cam.held) return heldToast(cam);
  if (!touch.available) { markTap(camId, x, y, "error"); toast(`${cam.name}: ${touch.reason}`, "warning"); return; }
  markTap(camId, x, y, "asking");
  const result = await applySetting(camId, "focus_point", `${x.toFixed(4)},${y.toFixed(4)}`);
  const last = tapMarks.get(camId);
  if (last && last.x === x && last.y === y) markTap(camId, x, y, result.ok ? "ok" : "error");
}

// A tap on a camera's picture focuses there; ⋯ opens the camera. In live switching a tap also cancels a cut
// that is counting down. A on a controller has no place on the picture: it uses the middle, or lets go again.
const toldNoTouch = new Set();
function tileTap(e, camId) {
  const tile = e.currentTarget, pad = e.detail === 0;
  if (!pad && !e.target.closest(".pic")) return;
  if (liveOn() && (state.switcher.pending || camId !== state.switcher.camera_id)) return cutTo({ camera_id: camId });
  if (cleanHides(camId)) return showControls(camId);   // the first tap only brings the controls; the next one focuses
  const cam = state.cameras.find((c) => c.id === camId);
  if (!cam?.state.connected) return;
  if (cam.held) return heldToast(cam);
  if (!cam.state.touch) {
    if (!toldNoTouch.has(camId)) toast(`${cam.name}: tap to focus isn't available on this camera. ⋯ opens its settings`, "warning");
    toldNoTouch.add(camId);
    return;
  }
  const canvas = tile.querySelector(".pic canvas");
  if (!pad) return focusAt(camId, canvas, e.clientX, e.clientY);
  if (cam.state.touch.reset) return applySetting(camId, "focus_reset", "1");
  const r = canvas.getBoundingClientRect();
  focusAt(camId, canvas, r.left + r.width / 2, r.top + r.height / 2);
}

// The top of the Focus tab: whether a tap works now, and the way back
function touchItems(cam) {
  const t = cam.state.touch;
  if (!t) return [];
  const items = [];
  if (!t.available || !extraOf(cam, "touch_function")) items.push({ key: "touch_info", label: "Tap to focus", type: "text",
    options: [], value: t.available ? "Tap the picture" : "Not now", hint: t.available ? null : t.reason });
  // always there, so nothing moves when you tap
  if (aimShown()) items.push({ key: "focus_aim", label: "With the controller", type: "button", options: ["Focus point"], readonly: !t.available });
  items.push({ key: "focus_reset", label: "Let go", type: "button", options: [t.reset || "Nothing to cancel"], readonly: !t.reset });
  return items;
}

// The crosshair over a picture that can be tapped, and the button that lets go again
function fillTouch(canvas, btn, cam) {
  const t = cam.state.connected && !cam.held ? cam.state.touch : null;
  canvas.classList.toggle("can-focus", !!t?.available);
  btn.classList.toggle("hidden", !t?.reset);
  btn.disabled = state.pending[`${cam.id}/focus_reset`] !== undefined;
  setText(btn, t?.reset || "");
}

// ---------------------------------------------------------------- live switching
// One camera is "live": the one the presenter should look at. Nothing is mixed: a cut only notes the
// time, for the edit (see docs/prompter.md). Every viewer shows the same live camera.
const liveOn = () => !!state.switcher.on && camsOn().length > 0;

function setSwitcher(s) {
  state.switcher = s || { on: false, camera_id: null, countdown: false, pending: null };
  state.cutDue = state.switcher.pending ? Date.now() + state.switcher.pending.remaining_ms : 0;
}

// The live camera, then the others: the cameras that get pictures while switching
function liveOrder() {
  const live = liveCam();
  return [live, ...camsOn().filter((c) => c !== live)];
}
const liveCam = () => camsOn().find((c) => c.id === state.switcher.camera_id) || camsOn()[0];
const COUNTDOWN_CHOICES = [0, 2, 3, 5, 10];   // seconds; 0 = cut at once
const pendingSeconds = () => Math.max(1, Math.ceil((state.cutDue - Date.now()) / 1000));

// The live picture on the left, the switcher on the right. Both are kept between renders, so a
// cut changes the picture but the controller's highlight stays where it is in the switcher.
function renderLiveGrid() {
  const grid = $("#grid");
  grid.className = "grid live";
  fill(grid, ["live"], () => [el("div", { class: "live-main" }), buildPane()]);
  const main = grid.querySelector(".live-main"), live = liveCam();
  const old = main.querySelector(".tile[data-id]");
  fill(main, [live.id], () => [old?.dataset.id === live.id ? old : buildTile(live)]);
  fillTile(main.querySelector(".tile[data-id]"), live);
  renderPane();
  if (state.quick && !grid.querySelector(stripOf(state.quick))) closeQuick();
  renderFocusBar();
  syncPlayers();
}

function buildPane() {
  return el("aside", { class: "switch-pane", "aria-label": "Live switcher" },
    el("div", { class: "pane-head" },
      el("span", { class: "pane-title" }, "Cameras"),
      el("span", { class: "pane-hint", id: "paneHint" }),
      el("button", { class: "btn quiet", id: "gridBackBtn", title: "Live switching off: back to all the cameras",
        onclick: toggleLive }, icon("grid"), "Back to grid")),
    el("button", { class: "btn cut-pending hidden", id: "livePending", onclick: () => cutTo({ step: 1 }) }),   // asking again cancels
    el("div", { class: "switch-cards", id: "switchCards" }),
    el("div", { class: "pane-section who-chooses" }, el("small", {}, "Who chooses the camera"), el("div", { class: "count-row", id: "autoRow" })),
    el("div", { class: "pane-section auto-rules hidden", id: "autoRules" }),
    el("div", { class: "pane-section" }, el("small", {}, "Countdown before a cut"), el("div", { class: "count-row", id: "countRow" })),
    el("div", { class: "pane-section pane-recent" }, el("small", {}, "Last cuts"), el("ol", { class: "recent-cuts", id: "recentCuts" })),
    el("div", { class: "pane-foot" }, el("button", { class: "btn quiet", id: "logBtn", onclick: openLog }, "Cut log")));
}

function renderPane() {
  const s = state.switcher, cams = camsOn();
  const cards = $("#switchCards");
  if (!cards) return;
  fill(cards, cams.map((c) => c.id), () => cams.map((cam, i) => el("div", { class: "switch-item gg-on-picture", "data-cam": cam.id }, el("button", { class: "switch-card", id: `switch-${cam.id}`,
    "data-cam": cam.id, onclick: () => cardTap(cam.id) },
  el("div", { class: "card-pic" }, el("canvas"), fpsBadge(), el("span", { class: "card-num" }, String(i + 1)), el("span", { class: "card-state" })),
  el("div", { class: "card-label" }, el("b", {}), el("span", { class: "card-sub" }))),
  settingsButton(cam.id),
  el("div", { class: "bottom card-strip" }))));
  for (const item of cards.children) {
    const cam = cams.find((c) => c.id === item.dataset.cam), card = item.querySelector(".switch-card");
    if (!cam) continue;
    fillCardStrip(cam);
    const live = cam.id === s.camera_id, next = s.pending?.camera_id === cam.id;
    card.classList.toggle("live", live);
    card.classList.toggle("next", next);
    card.classList.toggle("offline", !hasPicture(cam));
    setText(card.querySelector(".card-state"), next ? `NEXT ${pendingSeconds()}` : live ? "LIVE" : "");
    setText(card.querySelector(".card-label b"), cam.name);
    setText(card.querySelector(".card-sub"), cam.state.connected ? (cam.state.recording ? "Recording" : "") : statusOf(cam)[1]);
    card.setAttribute("aria-label", `${cam.name}${live ? ", live" : next ? `, live in ${pendingSeconds()} seconds` : ""}. Press to cut to it`);
  }
  const p = s.pending, pend = $("#livePending");
  pend.classList.toggle("hidden", !p);
  if (p) setText(pend, `Cut to ${p.camera_name} in ${pendingSeconds()} · Cancel`);
  const secs = s.countdown ? s.countdown_seconds : 0;
  setText($("#paneHint"), s.auto ? "Tap a camera to take over for a while" : (secs ? `Tap a camera: live in ${fmtSeconds(secs)}` : "Tap a camera to cut to it")
    + (cams.length > 1 ? ` · keys 1–${Math.min(9, cams.length)}` : ""));
  fill($("#autoRow"), [!!s.auto], () => [[false, "Me", "You choose, by tapping a camera"],
    [true, "Auto", "Multicam chooses. Below, say which camera is the main one and how often it uses the others"]].map(([auto, name, title]) =>
    el("button", { class: "btn quiet" + (auto === !!s.auto ? " on" : ""), "aria-pressed": auto === !!s.auto ? "true" : "false",
      "data-key": `auto-${auto}`, title, onclick: () => setAuto(auto) }, name)));
  renderAutoRules(s, cams);
  const custom = secs && !COUNTDOWN_CHOICES.includes(secs);
  fill($("#countRow"), [secs], () => [
    ...COUNTDOWN_CHOICES.map((n) => el("button", { class: "btn quiet" + (n === secs ? " on" : ""), "aria-pressed": n === secs ? "true" : "false",
      "data-key": `count-${n}`, onclick: () => setCountdown(n) }, n ? `${n} s` : "Off")),
    el("input", { type: "number", min: 0.5, max: 60, step: 0.5, inputmode: "decimal", id: "countCustom", placeholder: "Other",
      title: "Any length from 0.5 to 60 seconds", "aria-label": "Countdown in seconds", value: custom ? secs : "",
      onchange: (e) => { const n = Number(e.target.value); if (e.target.value !== "" && Number.isFinite(n)) setCountdown(n); } }),
  ]);
  const recent = (s.recent || []).slice(0, 4);
  fill($("#recentCuts"), recent.map((c) => c.ts), () => recent.length
    ? recent.map((c) => el("li", {}, el("span", { class: "t" }, clock(c)), el("span", {}, c.camera_name), c.countdown ? el("span", { class: "c" }, "after the countdown") : null))
    : [el("li", { class: "hint" }, "No cuts yet")]);
}
// How Auto chooses: the main camera, how often it uses each of the others, and how quickly it cuts
const OFTEN = [["never", "Never"], ["rarely", "Rarely"], ["sometimes", "Sometimes"], ["often", "Often"]];
const PACES = [["calm", "Calm", "about 15 seconds"], ["normal", "Normal", "about 10 seconds"], ["quick", "Quick", "about 6 seconds"]];
function swingBar(swing) {
  const says = (v) => (v <= 0 ? "Robotic" : v >= 100 ? "As loose as it goes" : `${v} out of 100`);
  const range = el("input", { type: "range", min: 0, max: 100, step: 10, value: swing, "data-key": "swing", "aria-label": "Swing, from robotic to human", "aria-valuetext": says(swing) });
  range.addEventListener("input", () => range.setAttribute("aria-valuetext", says(Number(range.value))));
  range.addEventListener("change", () => setAutoRules({ auto_swing: Number(range.value) }));
  return el("div", { class: "often-row" }, el("span", {}, "Robotic"), range, el("span", {}, "Human"));
}
function renderAutoRules(s, cams) {
  const box = $("#autoRules"), rules = s.auto_rules, several = cams.length > 1;
  box.classList.toggle("hidden", !s.auto || !rules || !several);
  if (!s.auto || !rules || !several || box.querySelector("input:active")) return;      // not while a slider is held
  const choice = (key, on, name, body, title) => el("button", { class: "btn quiet" + (on ? " on" : ""), "aria-pressed": on ? "true" : "false",
    "data-key": key, title: title || null, onclick: () => setAutoRules(body) }, name);
  const held = box.contains(document.activeElement) && document.activeElement.dataset.key;     // for going on with the keyboard
  fill(box, [JSON.stringify(rules), ...cams.map((c) => c.id + c.name)], () => [
    el("small", {}, "Main camera"),
    el("div", { class: "count-row" }, cams.map((c) => choice(`main-${c.id}`, c.id === rules.main, c.name, { auto_main: c.id }))),
    el("small", {}, "How often it uses the others"),
    el("div", { class: "often-rows" }, cams.filter((c) => c.id !== rules.main).map((c) => {
      const at = Math.max(0, OFTEN.findIndex(([word]) => word === (rules.often[c.id] || "sometimes")));
      const says = el("span", { class: "often-word" }, OFTEN[at][1]);
      const range = el("input", { type: "range", min: 0, max: OFTEN.length - 1, step: 1, value: at, "data-key": `often-${c.id}`,
        "aria-label": `How often Auto uses ${c.name}`, "aria-valuetext": OFTEN[at][1] });
      range.addEventListener("input", () => { setText(says, OFTEN[range.value][1]); range.setAttribute("aria-valuetext", OFTEN[range.value][1]); });
      range.addEventListener("change", () => setAutoRules({ auto_often: { [c.id]: OFTEN[range.value][0] } }));
      return el("label", { class: "often-row" }, el("span", { class: "often-name" }, c.name), range, says);
    })),
    el("small", {}, "How quickly it cuts"),
    el("div", { class: "count-row" }, PACES.map(([word, name, long]) => choice(`pace-${word}`, word === rules.pace, name, { auto_pace: word }, `The main camera stays for ${long}`)),
      el("span", { class: "hint" }, `Main camera: ${(PACES.find(([word]) => word === rules.pace) || PACES[1])[2]}`)),
    el("small", {}, "Swing"),
    swingBar(rules.swing),
    el("span", { class: "hint" }, "Further right, shots vary more in length, the order is looser, and cuts skip more sentence ends."),
  ]);
  if (held && !box.contains(document.activeElement)) box.querySelector(`[data-key="${CSS.escape(held)}"]`)?.focus({ preventScroll: true });
}
// The quick settings under a camera in the switcher: the live one or one that is waiting
function fillCardStrip(cam) {
  const item = document.querySelector(`.switch-item[data-cam="${cam.id}"]`);
  if (!item) return;
  item.classList.toggle("upright", isUpright(cam));
  item.classList.toggle("ctl", clean.cam === cam.id);
  const strip = item.querySelector(".card-strip");
  strip.classList.toggle("stale", !cam.state.connected);
  fillStrip(strip, cam, true);
}
const fmtSeconds = (n) => `${Number(n) % 1 ? Number(n).toFixed(1) : Number(n)} s`;

// A tap (or A) on a camera in the switcher: cut to it. While a countdown runs, any press cancels it.
function cardTap(camId) {
  if (state.switcher.pending || camId !== state.switcher.camera_id) cutTo({ camera_id: camId });
}

function fillTally(tile, cam) {
  const on = liveOn();
  const live = on && state.switcher.camera_id === cam.id;
  const next = on && state.switcher.pending?.camera_id === cam.id;
  tile.classList.toggle("on-air", live);
  tile.classList.toggle("next", next);
  tile.querySelector(".badge.tally").classList.toggle("hidden", !live);
  const count = tile.querySelector(".cut-count");
  count.classList.toggle("hidden", !next);
  if (next) setText(count, String(Math.max(1, Math.ceil((state.cutDue - Date.now()) / 1000))));
}

function renderLive() {
  const on = liveOn(), s = state.switcher;
  $("#app").classList.toggle("live-on", on);
  $("#layoutBtn").classList.toggle("hidden", on);   // live switching has a layout of its own
  const btn = $("#liveBtn");
  btn.classList.toggle("on", on);
  btn.setAttribute("aria-pressed", on ? "true" : "false");
  btn.disabled = !camsOn().length;
  renderSide();
  fitTopbar();
  renderPending();
  renderGrid();
  if (state.focusId) renderFocus();
}

// The countdown, in the switcher and on the camera that is about to go live
function renderPending() {
  if (liveOn()) renderPane();
  for (const tile of document.querySelectorAll(".tile[data-id]")) {
    const cam = state.cameras.find((c) => c.id === tile.dataset.id);
    if (cam) fillTally(tile, cam);
  }
}

async function cutTo(body) {
  try {
    const r = await api("POST", "/api/switch", body);
    setSwitcher(r.switcher);
    renderLive();
  } catch (e) { toast(e.message, "error"); }
}
// LB / RB on a controller: the camera before or after the live one
function liveStep(dir) { if (liveOn()) cutTo({ step: dir, source: "pad" }); }

async function toggleLive() {
  try { setSwitcher((await api("POST", "/api/switcher", { on: !state.switcher.on })).switcher); renderLive(); }
  catch (e) { toast(e.message, "error"); }
}
async function setAutoRules(body) {
  try { setSwitcher((await api("POST", "/api/switcher", body)).switcher); }
  catch (e) { toast(e.message, "error"); }
  renderPane();
}
async function setAuto(auto) {
  try { setSwitcher((await api("POST", "/api/switcher", { auto })).switcher); renderLive(); }
  catch (e) { toast(e.message, "error"); renderPane(); }
}
// 0: cut at once; otherwise the countdown on, that long (the server keeps it)
async function setCountdown(seconds) {
  const body = seconds ? { countdown: true, countdown_seconds: seconds } : { countdown: false };
  try { setSwitcher((await api("POST", "/api/switcher", body)).switcher); renderLive(); }
  catch (e) { toast(e.message, "error"); renderPane(); }
}

// ---------------------------------------------------------------- cut log
function openLog() { $("#logSheet").classList.remove("hidden"); loadLog(); }
function closeLog() { $("#logSheet").classList.add("hidden"); }

// The small copy of each camera's picture kept with a take, for looking back at it in the PiPrompter
function renderPictures(p) {
  const set = (change) => () => api("POST", "/api/take_pictures", change).then(renderPictures).catch((e) => toast(e.message, "error"));
  const used = p.used_bytes >= 1e9 ? `${(p.used_bytes / 1e9).toFixed(1)} GB` : `${Math.ceil(p.used_bytes / 1e6)} MB`;
  for (const box of [$("#picRows"), $("#toolPicRows")]) box.replaceChildren(
    optionRow("Review copies", [["On", p.on, set({ on: true })], ["Off", !p.on, set({ on: false })]],
      p.paused ? `Paused: less than ${p.min_free_gb} GB free on this computer` : ["Keeps a small copy of every camera with each take, to look at when reviewing it on the prompter. "
        + "This slows a Raspberry Pi down; a PC has no trouble with it. Your recordings aren't affected.", p.used_bytes ? ` Using ${used}.` : ""].join("")),
    ...(p.on ? [optionRow("Delete them after", [[1, "1 day"], [7, "7 days"], [30, "30 days"], [0, "Only when space runs low"]]
      .map(([d, text]) => [text, p.keep_days === d, set({ keep_days: d })]))] : []));
}

const loadPictures = () => api("GET", "/api/take_pictures").then(renderPictures).catch(() => {});

async function loadLog() {
  loadPictures();
  try {
    const r = await api("GET", "/api/takes");
    let events = null;
    if (state.logOpen && r.takes.some((t) => t.id === state.logOpen)) {
      events = (await api("GET", `/api/takes/${state.logOpen}.json`)).events || [];
    }
    renderLog(r.takes, events);
  } catch (e) { toast(`Couldn't read the log: ${e.message}`, "error"); }
}

const clock = (st) => (st ? new Date(st.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");
const day = (st) => (st ? new Date(st.ts).toLocaleDateString([], { day: "numeric", month: "short" }) : "");

function renderLog(takes, events) {
  const rows = [];
  if (!takes.length) rows.push(el("p", { class: "hint" }, "Nothing yet. Each recording gets a log here: when it started, every cut and every mark."));
  for (const t of takes) {
    if (t.newer) { rows.push(el("div", { class: "take" }, el("b", {}, t.id), el("p", { class: "hint" }, t.error))); continue; }
    const length = t.recording ? "recording now" : t.ended ? fmtTimer(t.ended.ts - t.started.ts) : "";
    const cuts = t.switches;
    const open = state.logOpen === t.id;
    rows.push(el("div", { class: "take" + (t.recording ? " now" : "") },
      el("button", { class: "take-head", "aria-expanded": open ? "true" : "false",
        onclick: () => { state.logOpen = open ? null : t.id; loadLog(); } }, roomArrow(),
      el("b", {}, `${day(t.started)} ${clock(t.started)}`),
      el("span", {}, [length, `${cuts} cut${cuts === 1 ? "" : "s"}`, `${t.marks} mark${t.marks === 1 ? "" : "s"}`].filter(Boolean).join(" · "))),
      el("span", { class: "take-files" },
        el("a", { class: "btn quiet", href: `${BASE}/api/takes/${t.id}.csv`, download: `multicam-take-${t.id}.csv` }, "CSV"),
        el("a", { class: "btn quiet", href: `${BASE}/api/takes/${t.id}.json`, download: `multicam-take-${t.id}.json` }, "JSON")),
      open && events ? el("ol", { class: "take-events" }, events.filter((e) => e.kind !== "auto").map((e) => el("li", {},
        el("span", { class: "t" }, fmtTimer(Math.max(0, e.ts - t.started.ts)) + `.${String(Math.floor(Math.max(0, e.ts - t.started.ts) % 1000 / 100))}`),
        e.kind === "mark" ? el("span", { class: "k mark" }, "Mark")
          : e.kind === "turn" ? el("span", { class: "k" }, `${e.camera_name} turns round`)
          : el("span", { class: "k" }, e.source === "start" ? `Live at the start: ${e.camera_name}`
            : e.source === "on" ? `Switching on: ${e.camera_name}` : `${e.source === "auto" ? "Auto cut" : "Cut"} to ${e.camera_name}${e.countdown ? " (countdown)" : ""}`)))) : null));
  }
  $("#logRows").replaceChildren(...rows);
}

// ---------------------------------------------------------------- captions
// Inside the PiPrompter, the prompter sends what its recogniser hears:
// {type: "multicam-captions", phrases: [{at, end, text}]}, newest last. Only from the page that holds
// multicam in its frame; ignored when multicam is the whole page.
const CAPTION_HOLD_MS = 6000;   // the bar clears this long after the last phrase
const captions = { text: "", at: 0, timer: null };

function parentOrigin() {
  try {
    if (location.ancestorOrigins?.length) return location.ancestorOrigins[0];
    return document.referrer ? new URL(document.referrer).origin : null;
  } catch { return null; }
}

// A message of that type from the page that holds multicam in its frame, and from nothing else
function fromParent(e, type) {
  if (!IN_FRAME || e.source !== window.parent || e.data?.type !== type) return false;
  const origin = parentOrigin();
  return !origin || e.origin === origin;
}

function captionMessage(e) {
  if (!fromParent(e, "multicam-captions")) return false;
  const phrases = Array.isArray(e.data.phrases) ? e.data.phrases : [];
  const text = phrases.slice(-2).map((p) => String(p?.text ?? "").trim()).filter(Boolean).join(" ").slice(-300);
  captions.text = text;
  captions.at = Date.now();
  clearTimeout(captions.timer);
  captions.timer = setTimeout(() => { captions.text = ""; renderCaptions(); }, CAPTION_HOLD_MS);
  renderCaptions();
  return true;
}

function renderCaptions() {
  const show = IN_FRAME && tools.captions && !!captions.text;
  $("#captions").classList.toggle("hidden", !show);
  $("#app").classList.toggle("captions-on", show);
  setText($("#captions span"), show ? captions.text : "");
}

// ---------------------------------------------------------------- the prompter's record button
// Inside the PiPrompter, Record all is the prompter's own record button (its freestyle): a press only
// tells the prompter, which starts or stops it and says how things stand:
// {type: "multicam-record-state", state: "idle" | "starting" | "recording", started_at, take_label?}.
// Until it has said so once the button isn't shown: an older prompter has its own.
const shoot = { known: false, starting: false, recording: false, started: 0, label: "" };

function recordStateMessage(e) {
  if (!fromParent(e, "multicam-record-state")) return;
  const d = e.data;
  if (!["idle", "starting", "recording"].includes(d.state)) return;
  shoot.known = true;
  shoot.starting = d.state === "starting";
  shoot.recording = d.state === "recording";
  shoot.started = shoot.recording ? Number(d.started_at) || 0 : 0;
  shoot.label = typeof d.take_label === "string" ? d.take_label.slice(0, 200) : "";
  renderTop();
}

// From the start: the prompter answers pad.js's "ready" at once, before init() has its answers
window.addEventListener("message", captionMessage);
window.addEventListener("message", recordStateMessage);
window.addEventListener("message", hostMessage);
window.addEventListener("message", fullscreenMessage);

// ---------------------------------------------------------------- mark
// "That went wrong". Inside the PiPrompter the prompter is told directly (it logs the mark as it does
// its own X button), and multicam logs it too, marked "framed" so the prompter can skip that copy.
function doMark() {
  if (PROMPTER_FILMS) window.parent.postMessage({ type: "multicam-pad", mark: true, at: new Date().toISOString() }, "*");
  const msg = { type: "freestyle_mark", framed: PROMPTER_FILMS };
  if (state.ws?.readyState === WebSocket.OPEN) state.ws.send(JSON.stringify(msg));
  else api("POST", "/api/mark", msg).then(() => toast("Marked", "ok")).catch((e) => toast(`Couldn't mark: ${e.message}`, "error"));
}

async function toggleRecord(cam) {
  try { await api("POST", `/api/cameras/${cam.id}/record`, { on: !cam.state.recording && !unsureRec(cam) }); }
  catch (e) { toast(`${cam.name}: ${e.message}`, "error"); }
}

// ---------------------------------------------------------------- monitoring tools
const TOOL_BUTTONS = [["zebra", "Zebra"], ["peaking", "Peaking"], ["falseColour", "False colour"],
  ["histogram", "Histogram"]];

function renderToolButtons() {
  const id = state.focusId, mine = camTools(id);
  const button = (label, on, onclick) => el("button", { class: "btn toggle" + (on ? " on" : ""), onclick }, label);
  const flip = (key) => () => { tools[key] = !tools[key]; saveTools(); renderToolButtons(); };
  const cam = focusCam();
  if (!cam) return;
  $(".focus-view").classList.toggle("upright", isUpright(cam));
  const guides = guidesOf(id);
  fill($("#toolButtons"), [id, tools, mine, cam.rotation, guides, lutOf(id)], () => [
    button(cam.rotation ? `Rotate · ${cam.rotation}°` : "Rotate", !!cam.rotation, () => turnCam(id)),
    ...TOOL_BUTTONS.map(([key, label]) => button(label, tools[key], flip(key))),
    button(tools.hideGuides && guides.on ? "Guides · hidden here" : "Guides", guidesShow(id), () => {
      if (tools.hideGuides || !anyGuide(guides)) return openGuides(id);
      setGuides(id, { on: !guides.on });
      renderToolButtons();
    }),
    button("LUT", !!lutOf(id), () => { if (!flipLut(id)) openTools(); }),
    button(mine.squeeze > 1 ? `Desqueeze ${mine.squeeze}×` : "Desqueeze", mine.squeeze > 1, () => openTools()),
    button("Options…", false, () => openTools())]);
  $("#legend").classList.toggle("hidden", !tools.falseColour);
  $("#histogram").classList.toggle("hidden", !tools.histogram);
}

// On or off on this screen. False if there is none to put on: choose one first
function flipLut(id) {
  if (lutOf(id)) setCamTools(id, { lutOn: false, lutOff: true });
  else if (camTools(id).lut) setCamTools(id, { lutOn: true });
  else if (ownLut(id)) setCamTools(id, { lutOn: null });
  else return false;
  const cam = state.cameras.find((c) => c.id === id);
  if (cam) updateCamera(cam);
  return true;
}

function openTools() {
  state.toolCam = state.focusId || (state.cameras.find((c) => c.id === state.toolCam) || state.cameras[0])?.id;
  $("#toolSheet").classList.remove("hidden");
  renderPreviewRows();
  renderHoldRows();
  renderRotateRows();
  renderTools();
  loadPictures();
  loadLutList();
}
// Hold for every camera at once, and whether it locks a camera's own REC button too
function renderHoldRows() {
  const cams = state.cameras, held = cams.filter((c) => c.held).length;
  const send = (body) => () => api("POST", "/api/hold", body).catch((e) => toast(e.message, "error"));
  fill($("#holdRows"), [cams.length, held, state.holdRec], () => cams.length ? [
    optionRow("Hold", [["Hold all", held === cams.length, send({ on: true })], ["Release all", false, send({ on: false })]],
      `Nobody can change the settings or focus of a camera on hold, on any screen. ${held ? `On hold now: ${held} of ${cams.length}.` : "None is on hold now."}`),
    optionRow("REC on hold", [["Works", !state.holdRec, send({ rec: false })], ["Locked", state.holdRec, send({ rec: true })]],
      "A held camera's own REC button. Record all always includes it."),
  ] : []);
}

// Preview quality for every camera at once, and what it does on each one.
function renderPreviewRows() {
  const cams = state.cameras.map((c) => [c, extraOf(c, "preview_quality"), extraOf(c, "preview_saves")]);
  const shows = [state.previewPresets, state.previewQuality, state.previewBusy,
    cams.map(([c, q, s]) => [c.name, q?.value, s?.value, c.state.connected, isOn(c)])];
  fill($("#previewRows"), shows, () => {
    if (!state.previewPresets.length || !state.cameras.length) return [];
    const all = cams.filter(([, q]) => q);
    const same = (p) => all.length > 0 && all.every(([, q]) => q.value === p);
    return [
      optionRow("Preview quality", state.previewPresets.map((p) =>
        [state.previewBusy === p ? `${p}…` : p, same(p), () => setPreviewAll(p)]),
      "Every camera at once. Lighter = smoother, less data. Recording isn't affected."),
      ON_THIS_COMPUTER ? null : optionRow("On this phone", [
        ["Light picture", streamLight, () => setStreamLight(true)],
        ["Full picture", !streamLight, () => setStreamLight(false)]],
      "Light: a smaller copy made by the computer, smoother over Wi-Fi."),
      el("div", { class: "preview-cams" }, cams.flatMap(([c, q, s]) => [
        el("b", {}, c.name),
        el("span", { class: "q" }, q ? q.value : "—"),
        el("span", { class: "hint" }, !isOn(c) ? "Off" : s ? s.value
          : q ? "" : (c.state.connected ? "No preview quality setting" : "Not connected"))]))];
  });
}

function setStreamLight(light) {
  localStorage.setItem("multicam.streamFull", light ? "0" : "1");
  location.reload();
}

async function setPreviewAll(preset) {
  state.previewBusy = preset;
  renderPreviewRows();
  try {
    const res = await api("POST", "/api/preview_quality", { preset });
    state.previewQuality = preset;
    const failed = Object.entries(res.errors || {});
    if (failed.length) {
      const name = (id) => state.cameras.find((c) => c.id === id)?.name || id;
      toast(failed.map(([id, err]) => `${name(id)}: ${err}`).join(" · "), "error");
    } else toast(`Preview quality: ${preset} on every camera`, "ok");
  } catch (e) { toast(`Couldn't change the preview quality: ${e.message}`, "error"); }
  state.previewBusy = null;
  renderPreviewRows();
}

function closeTools() { $("#toolSheet").classList.add("hidden"); if (state.focusId) renderToolButtons(); }

// A row of buttons: [label, isOn, onclick]
function optionRow(label, items, hint) {
  return el("div", { class: "tool-row" }, el("b", {}, label),
    el("div", { class: "choices" }, items.map(([text, on, onclick]) =>
      el("button", { class: "btn toggle" + (on ? " on" : ""), onclick }, text)),
    hint ? el("span", { class: "hint" }, hint) : null));
}

function renderTools() {
  const set = (change) => () => {
    Object.assign(tools, change);
    saveTools();
    renderTools();
    if (state.focusId) renderToolButtons();
  };
  const flip = (key, label = "On") => [label, tools[key], set({ [key]: !tools[key] })];
  const rows = [
    el("h3", {}, "Monitoring"),
    optionRow("Zebra", [flip("zebra"), ...[70, 80, 90, 95, 100].map((v) =>
      [`${v}%`, tools.zebraLevel === v, set({ zebraLevel: v, zebra: true })])], "Stripes on anything this bright or brighter"),
    optionRow("Peaking", [flip("peaking"),
      ...Object.keys(PEAK_LEVELS).map((v) => [v, tools.peakLevel === v, set({ peakLevel: v, peaking: true })]),
      ...Object.keys(PEAK_COLOURS).map((v) => [v, tools.peakColour === v, set({ peakColour: v, peaking: true })])],
    "A guide only: the preview is small, so check critical focus on the camera"),
    optionRow("Exposure", [flip("falseColour", "False colour"), flip("histogram", "Histogram")],
      "The histogram shows on the picture in a camera's settings (⋯)"),
    optionRow("Focus boxes", [flip("focusBoxes")], "The camera's own frames, where it sends them: green is in focus"),
    optionRow("Preview fps", [["On", tools.fps, () => { set({ fps: !tools.fps })(); markFps(); }]],
      "New pictures a second on this screen, not the recording's frame rate. Amber: under half of what it should be. Red: under 3"),
    optionRow("Guides", [["Hide on this screen", !!tools.hideGuides, () => { hideGuides(); renderTools(); if (state.focusId) renderToolButtons(); }]],
      "The lines you set up for a camera, further down, are on every screen"),
  ];
  if (IN_FRAME) rows.push(optionRow("Captions", [["On", tools.captions, () => { set({ captions: !tools.captions })(); renderCaptions(); }]],
    "The PiPrompter's live captions, under the pictures"));
  const cam = state.cameras.find((c) => c.id === state.toolCam);
  if (cam) {
    const mine = camTools(cam.id);
    const setCam = (change) => () => {
      setCamTools(cam.id, change);
      renderTools();
      if (state.focusId) renderToolButtons();
    };
    rows.push(el("h3", {}, `Just for ${cam.name}`));
    if (!state.focusId && state.cameras.length > 1) rows.push(optionRow("Camera", state.cameras.map((c) =>
      [c.name, c.id === cam.id, () => { state.toolCam = c.id; renderTools(); }])));
    rows.push(optionRow("Desqueeze", [1, 1.33, 1.5, 1.6, 1.8, 2].map((v) =>
      [v === 1 ? "Off" : `${v}×`, mine.squeeze === v, setCam({ squeeze: v })])));
    const guides = guidesOf(cam.id);
    rows.push(optionRow("Guides", [["On", guides.on && anyGuide(guides), () => {
      if (!anyGuide(guides)) return openGuides(cam.id);
      setGuides(cam.id, { on: !guides.on }); renderTools();
      if (state.focusId) renderToolButtons();
    }], ["Set up guides…", false, () => openGuides(cam.id)]], "Thirds, safe areas, frame lines for other shapes, and your own. On every screen"));
    const current = lutOf(cam.id), auto = mine.lutOn === null;
    rows.push(optionRow("LUT", [["Automatic", auto, setCam({ lutOn: null, lut: "" })],
      ["Off", !auto && !current, setCam({ lutOn: false, lutOff: true })],
      ...[...state.ownLuts, ...state.luts].map((n) => [n, !auto && current === n, setCam({ lut: n, lutOn: true })]),
      ["Load .cube…", false, () => $("#lutFile").click()],
      ...(state.luts.includes(current) ? [[`Delete ${current}`, false, () => deleteLut(current)]] : [])],
    `${cam.state.colour ? `${cam.state.colour.text}. ` : ""}Automatic puts one on while the camera is in log${auto && current ? ` (now: ${current})` : ""}. Preview only: the recording isn't changed`));
  }
  $("#toolRows").replaceChildren(...rows);
}

async function loadLutList() {
  try {
    const got = await api("GET", "/api/luts");
    state.luts = got.luts; state.ownLuts = got.built_in || [];
    renderTools();
  }
  catch (e) { toast(`Couldn't list LUTs: ${e.message}`, "error"); }
}

async function uploadLut(ev) {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  try {
    const text = await file.text();
    const lut = parseCube(text);   // check it before saving
    const name = file.name.replace(/\.cube$/i, "").replace(/[^\w .()+-]/g, "_").replace(/^\W+/, "").slice(0, 80) || "LUT";
    const res = await fetch(`${BASE}/api/luts/${encodeURIComponent(name)}`, { method: "PUT", body: text });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error);
    luts.set(name, lut);
    gpu.lutName = null;   // it may have replaced one with the same name
    if (state.toolCam) setCamTools(state.toolCam, { lut: name, lutOn: true });
    await loadLutList();
    if (state.focusId) renderToolButtons();
  } catch (e) { toast(e.message, "error"); }
}

async function deleteLut(name) {
  try {
    await api("DELETE", `/api/luts/${encodeURIComponent(name)}`);
    luts.delete(name);
    for (const id of Object.keys(tools.cams)) if (tools.cams[id].lut === name) Object.assign(tools.cams[id], { lut: "", lutOn: null });
    saveTools();
    await loadLutList();
  } catch (e) { toast(e.message, "error"); }
}

// ---------------------------------------------------------------- copy settings
const copy = { to: new Set(), keys: new Set(SETTING_ORDER), busy: false, results: null };

function openCopy() {
  const others = state.cameras.filter((c) => c.id !== state.focusId);
  copy.to = new Set(others.filter((c) => c.state.connected && !c.held).map((c) => c.id));
  copy.results = null;
  $("#copySheet").classList.remove("hidden");
  renderCopy();
}
function closeCopy() { $("#copySheet").classList.add("hidden"); }

function renderCopy() {
  const from = focusCam();
  if (!from) return closeCopy();
  const flip = (set, v) => () => { if (set.has(v)) set.delete(v); else set.add(v); copy.results = null; renderCopy(); };
  $("#copyTitle").textContent = `Copy settings from ${from.name}`;
  const rows = [
    optionRow("Settings", SETTING_ORDER.map((k) =>
      [`${SETTING_LABELS[k] || k}: ${from.state.settings[k] ?? "—"}`, copy.keys.has(k), flip(copy.keys, k)])),
    optionRow("To", camsOn().filter((c) => c.id !== from.id).map((c) =>
      [c.held ? `${c.name} (on hold)` : c.state.connected ? c.name : `${c.name} (offline)`, copy.to.has(c.id), flip(copy.to, c.id)])),
  ];
  if (copy.results) for (const [id, items] of Object.entries(copy.results)) {
    const cam = state.cameras.find((c) => c.id === id);
    rows.push(el("div", { class: "copy-result" }, el("b", {}, cam ? cam.name : "Camera"), items.map((r) => {
      const label = SETTING_LABELS[r.key] || r.key;
      const text = { copied: r.note ? `✓ ${label} ${r.note}` : `✓ ${label} ${r.value}`,
        closest: r.note ? `≈ ${label}: ${r.note} (copying ${r.wanted})` : `≈ ${label} ${r.value} (closest to ${r.wanted})`,
        skipped: `✕ ${label} not copied: ${r.reason}` }[r.status];
      return el("div", { class: r.status }, text);
    })));
  }
  rows.push(el("button", { class: "btn primary big", id: "copyGo", onclick: doCopy,
    ...(copy.busy || !copy.to.size || !copy.keys.size ? { disabled: "" } : {}) }, copy.busy ? "Copying…" : "Copy"));
  $("#copyRows").replaceChildren(...rows);
}

async function doCopy() {
  copy.busy = true;
  renderCopy();
  try {
    const r = await api("POST", `/api/cameras/${state.focusId}/copy_settings`, { to: [...copy.to], keys: [...copy.keys] });
    copy.results = r.results;
  } catch (e) { toast(e.message, "error"); }
  copy.busy = false;
  renderCopy();
}

// ---------------------------------------------------------------- setting picker
function openPicker(camId, key) {
  state.picking = [camId, key];
  $("#picker").classList.remove("hidden");
  renderPicker();
  $("#pickerOptions .current")?.scrollIntoView({ block: "center" });
}
function closePicker() { state.picking = null; $("#picker").classList.add("hidden"); }

// Stays open while you try values, so you can watch the picture change.
function renderPicker() {
  if (!state.picking) return;
  const [camId, key] = state.picking;
  const cam = state.cameras.find((c) => c.id === camId);
  const extra = extraOf(cam, key);
  const values = (extra ? extra.options : cam?.state.options[key]) || [];
  if (!cam || !cam.state.connected || cam.held || !values.length) return closePicker();
  setText($("#pickerTitle"), labelOf(cam, key));
  const box = $("#pickerOptions");
  box.classList.toggle("words", values.some((v) => v.length > 8));
  const current = state.pending[`${camId}/${key}`] ?? (extra ? extra.value : cam.state.settings[key]);
  fill(box, [camId, key, values], () => values.map((v) => el("button", { "data-value": v, onclick: () => applySetting(camId, key, v) }, v)));
  [...box.children].forEach((b, i) => b.classList.toggle("current", values[i] === current));
}

// Shows what was asked at once (dimmed) wherever the setting is on screen, then what the camera reports.
// quiet: the caller shows an error itself (the quick picker shows it inline).
async function applySetting(camId, key, value, quiet = false) {
  const id = `${camId}/${key}`;
  state.pending[id] = value;
  refreshCam(camId);
  let result;
  try {
    const r = await api("POST", `/api/cameras/${camId}/setting`, { key, value });
    const i = state.cameras.findIndex((c) => c.id === camId);
    if (i >= 0 && r.camera) state.cameras[i] = r.camera;
    if (r.note) toast(`${r.camera?.name || "Camera"}: ${r.note}`);
    if (RECORDING_ORDER.includes(key) && state.picking?.join("/") === id) closePicker();
    result = { ok: true, note: r.note || null };
  } catch (e) {
    if (!quiet) toast(`${state.cameras.find((c) => c.id === camId)?.name || "Camera"}: ${e.message}`, "error");
    result = { ok: false, error: e.message };
  }
  if (state.pending[id] === value) delete state.pending[id];
  refreshCam(camId);
  return result;
}

function refreshCam(camId) {
  const cam = state.cameras.find((c) => c.id === camId);
  const tile = cam && document.querySelector(`.tile[data-id="${camId}"]`);
  if (tile) fillTile(tile, cam);
  if (cam) fillCardStrip(cam);
  if (state.focusId === camId) renderFocus();
}

// ---------------------------------------------------------------- quick settings strip (under each tile)
// Each value under a picture is a button: tap it to change it right there, without opening the camera.
// After the values come the extra quick controls a camera supports: exposure compensation, focus mode,
// a one-shot autofocus, REC (two taps, so it can't start by accident) and ⋯ for all settings.
// Stabilisation and field of view are what gets changed on an action camera; the others don't have them.
const FORMAT_QUICK = ["stabilisation", "field_of_view"];
const QUICK_READOUTS = [...SETTING_ORDER, ...FORMAT_QUICK, "exposure_comp"];      // where there is no room, the last ones go
const QUICK_SHORT = { ...SETTING_SHORT, exposure_comp: "EV", stabilisation: "Stab", field_of_view: "FOV" };
// 1/50 and f/2.8 say what they are; a bare "Auto" doesn't
const AUTO_SHORT = { shutter: "Shutter", aperture: "Iris" };
// RockSteady+ is RS+ here, as DJI writes it too; the whole names are in the list to choose from
const formatShort = (v) => String(v).replace("RockSteady", "RS").replace("HorizonSteady", "H-Steady").replace("HorizonBalancing", "H-Bal").replace("Ultra Wide", "Ultra");
const quickName = (key, text) => (/^auto/i.test(text) && AUTO_SHORT[key]) || QUICK_SHORT[key];
const FOCUS_SHORT = { Manual: "MF", "Manual Focus": "MF", Automatic: "AF-S", "Automatic Continuous": "AF-C",
  "Single AF": "AF-S", "Continuous AF": "AF-C", "Preset Focus": "PF" };
const focusShort = (v) => FOCUS_SHORT[v] || String(v ?? "—");
const areaShort = (v) => String(v ?? "—").replace("Tracking: ", "Track ").replace("Expand Flexible Spot", "Expand")
  .replace("Flexible Spot: ", "Spot ");
const isManualFocus = (v) => focusShort(v) === "MF";
const REC_ARM_MS = 3000;

// Exposure compensation comes from some cameras in a jumble (0, +5.0, +4.7 … -5.0): show it in order.
function sortedOptions(key, values) {
  if (key !== "exposure_comp" || !values.every((v) => Number.isFinite(Number(v)))) return values;
  return [...values].sort((a, b) => Number(a) - Number(b));
}
const evText = (v) => (v === undefined || v === null ? "—" : Number(v) === 0 ? "±0" : String(v));

// What a quick setting shows and offers. extra: the camera's extra setting of that name, if any.
function quickItem(cam, key) {
  const s = cam.state, extra = extraOf(cam, key);
  if (extra) return { key, label: extra.label, value: extra.value, options: extra.options || [], extra };
  if (s.settings[key] === undefined) return null;
  return { key, label: SETTING_LABELS[key] || key, value: s.settings[key], options: s.options[key] || [] };
}

// Why a quick setting can't be changed right now, or null if it can. Shown as the button's tooltip.
function quickLock(cam, item) {
  const s = cam.state;
  if (!s.connected) return "Not connected";
  if (cam.held) return HELD;
  if (item.extra?.readonly) {
    return item.key === "exposure_comp"
      ? item.extra.hint || "The camera won't change exposure compensation in its current mode (for example M with a fixed ISO)"
      : item.extra.hint || `The camera won't change ${item.label.toLowerCase()} right now`;
  }
  if (FORMAT_QUICK.includes(item.key) && s.recording) return "Stop recording first";
  if (!item.options.length) {
    return item.key === "aperture" ? "Fixed on this camera, or set on the lens" : `${item.label} can't be changed from here on this camera`;
  }
  return null;
}

// pane: in the live switcher, where there is less room: without AF and REC
function fillStrip(bottom, cam, pane = false) {
  const s = cam.state, now = Date.now();
  const items = QUICK_READOUTS.map((k) => quickItem(cam, k)).filter(Boolean).map((it) => {
    const asked = state.pending[`${cam.id}/${it.key}`];
    return { ...it, shown: asked ?? (it.key === "white_balance" ? wbText(cam.state) : it.value), pending: asked !== undefined, lock: quickLock(cam, it) };
  });
  const focus = s.connected ? quickItem(cam, "focus_mode") : null;
  if (focus) Object.assign(focus, { shown: state.pending[`${cam.id}/focus_mode`] ?? focus.value,
    pending: state.pending[`${cam.id}/focus_mode`] !== undefined, lock: quickLock(cam, focus) });
  const area = focus && quickItem(cam, "focus_area");
  if (area) area.shown = state.pending[`${cam.id}/focus_area`] ?? area.value;
  const wheel = s.connected ? wheelOf(cam) : null;
  if (focus && (focusSections(cam).length || (wheel && !wheel.lock))) focus.lock = null;   // something in the focus panel can be changed
  const af = s.connected && !pane ? extraOf(cam, "autofocus") : null;
  const afBusy = state.pending[`${cam.id}/autofocus`] !== undefined;
  const afLock = af && (cam.held ? HELD : af.readonly ? "The camera won't autofocus right now"
    : focus && isManualFocus(focus.shown) ? "Focus mode is MF: switch to an AF mode first" : null);
  const distance = wheel?.kind === "position" && focus && isManualFocus(focus.shown) ? wheelText(wheel, wheel.value) : null;
  const back = focus && wheel?.back && isManualFocus(focus.shown) ? wheel.back : null;   // AF turns into the way back to it
  const armed = state.recArm?.camId === cam.id && state.recArm.until > now;
  const open = state.quick?.camId === cam.id && state.quick.pane === pane ? state.quick.key : null;
  const shows = [items.map((i) => [i.key, i.shown, i.pending, i.lock]), focus && [focus.shown, focus.pending, focus.lock],
    area && area.shown,
    af && [afBusy, afLock], back, distance, s.connected, s.recording, s.recording_unsure, armed, open, state.recBusy[cam.id], cam.held, recLocked(cam), cam.rotation,
    aimShown() && s.connected && [aimLock(cam)], stickMovers(cam.id).length > 0, stick.on === cam.id];
  fill(bottom, shows, () => {
    const readouts = items.map((it) => {
      const text = it.key === "exposure_comp" ? evText(it.shown) : FORMAT_QUICK.includes(it.key) ? formatShort(it.shown) : String(it.shown);
      return el("button", { class: `q ${it.key}` + (it.pending ? " pending" : "") + (open === it.key ? " open" : ""),
        "data-key": it.key, title: it.lock || `${it.label}: tap to change`,
        "aria-label": `${it.label} ${FORMAT_QUICK.includes(it.key) ? it.shown : text}${it.lock ? ` (${it.lock})` : ""}`, "aria-haspopup": "dialog",
        ...(it.lock ? { "aria-disabled": "true" } : {}),
        onclick: (e) => { e.stopPropagation(); if (cam.held) heldToast(cam); else if (!it.lock) openQuick(cam.id, it.key, e.currentTarget); } },
      cam.held ? icon("lock") : null, quickName(it.key, text) ? el("small", {}, quickName(it.key, text)) : null, el("span", { class: "v" }, text));
    });
    const actions = [];
    if (focus) actions.push(el("button", { class: "chip q focus_mode" + (isManualFocus(focus.shown) ? " mf" : "") + (focus.pending ? " pending" : "") + (open === "focus_mode" ? " open" : ""),
      "data-key": "focus_mode", title: focus.lock || `Focus: ${focus.shown}${area ? `, ${area.shown}` : ""}. Tap to change`,
      "aria-label": `Focus ${focus.shown}${area ? `, ${area.shown}` : ""}`, "aria-haspopup": "dialog", ...(focus.lock ? { "aria-disabled": "true" } : {}),
      onclick: (e) => { e.stopPropagation(); if (cam.held) heldToast(cam); else if (!focus.lock) openQuick(cam.id, "focus_mode", e.currentTarget); } },
    el("span", {}, focusShort(focus.shown)),
    distance ? el("span", { class: "area" }, distance) : area && !isManualFocus(focus.shown) ? el("span", { class: "area" }, areaShort(area.shown)) : null));
    // beside the focus mode, on its right: that one can grow to the left without moving anything
    if (aimShown() && s.connected) {
      const lock = aimLock(cam);
      actions.push(el("button", { class: "chip aim", "data-key": "aim", title: lock || "Focus point: move a cross over the picture and focus there",
        "aria-label": `Focus point on ${cam.name}`, ...(lock ? { "aria-disabled": "true" } : {}),
        onclick: (e) => { e.stopPropagation(); if (pane && !cam.held && !lock) openFocus(cam.id); openAim(cam.id, pane ? "focus" : "tile"); } }, icon("aim")));
    }
    if (pane && stickMovers(cam.id).length) actions.push(stickButton(cam.id, "chip stick"));      // a tile has it on its picture
    if (af && back) actions.push(el("button", { class: "chip af back", "data-key": "autofocus",
      title: cam.held ? HELD : `Autofocus is off. Tap to go back to ${back}`, "aria-label": `Back to ${back}`, ...(cam.held ? { "aria-disabled": "true" } : {}),
      onclick: (e) => { e.stopPropagation(); backToAutofocus(cam.id); } }, focusShort(back)));
    else if (af) actions.push(el("button", { class: "chip af" + (afBusy ? " pending" : ""), "data-key": "autofocus",
      title: afLock || "Focus now (one-shot autofocus)", "aria-label": "Autofocus now", ...(afLock ? { "aria-disabled": "true" } : {}),
      onclick: (e) => { e.stopPropagation(); if (cam.held) heldToast(cam); else if (!afLock && !afBusy) quickAutofocus(cam); } }, afBusy ? "AF…" : "AF"));
    if (!s.connected && !pane && unsureRec(cam)) {      // in REC's place: only a person can say
      actions.push(el("button", { class: "chip rec-btn unsure", "data-key": "record", title: "It may still be recording. Tap if it has stopped",
        "aria-label": `${cam.name} may still be recording, tap if it has stopped`,
        onclick: (e) => { e.stopPropagation(); settleCamera(cam); } }, el("span", { class: "rec-word" }, "It has stopped")));
    }
    if (s.connected && !pane) {
      const busy = state.recBusy[cam.id], unsure = unsureRec(cam), rolls = s.recording || unsure;
      const label = armed ? (rolls ? "Tap to stop" : "Tap to record") : s.recording && !unsure ? null : unsure ? "REC?" : "REC";
      actions.push(el("button", { class: "chip rec-btn" + (unsure ? " unsure" : s.recording ? " on" : "") + (armed ? " armed" : "") + (busy ? " pending" : ""),
        "data-key": "record", "aria-pressed": rolls ? "true" : "false",
        ...(recLocked(cam) ? { "aria-disabled": "true" } : {}),
        title: recLocked(cam) ? HELD : unsure ? "It may have stopped by itself. Tap twice to stop it, to be certain" : s.recording ? "Recording. Tap twice to stop" : "Tap twice to start recording on this camera",
        "aria-label": armed ? label : unsure ? `${cam.name} may be recording, tap twice to stop` : s.recording ? `Recording ${cam.name}, tap twice to stop` : `Record on ${cam.name}, tap twice`,
        onclick: (e) => { e.stopPropagation(); if (recLocked(cam)) heldToast(cam); else quickRecord(cam.id); } },
      el("span", { class: "dot" }), s.recording && !unsure && !armed ? el("span", { class: "timer" }, recText(cam)) : el("span", { class: "rec-word" }, label)));
    }
    actions.push(el("button", { class: "chip rotate", "data-key": "rotate",
      title: `Turn the picture 90° on every screen, for viewing only${cam.rotation ? `. Now ${cam.rotation}°` : ""}`, "aria-label": `Rotate ${cam.name}`,
      onclick: (e) => { e.stopPropagation(); turnCam(cam.id); } }, icon("rotate")));
    actions.push(el("button", { class: "chip hold" + (cam.held ? " on" : ""), "data-key": "hold", "aria-pressed": cam.held ? "true" : "false",
      title: cam.held ? "On hold: nobody can change its settings. Tap to release" : "Hold: lock this camera's settings for everyone",
      "aria-label": cam.held ? `Release ${cam.name}` : `Hold ${cam.name}`,
      onclick: (e) => { e.stopPropagation(); holdCamera(cam, !cam.held); } }, icon(cam.held ? "lock" : "unlock")));
    actions.push(el("button", { class: "chip more", "data-key": "more", title: "All settings for this camera", "aria-label": `All settings for ${cam.name}`,
      onclick: (e) => { e.stopPropagation(); openFocus(cam.id); } }, "⋯"));
    return [el("div", { class: "readouts" }, readouts), el("div", { class: "quick-actions" }, actions)];
  });
}

async function quickAutofocus(cam) {
  const r = await applySetting(cam.id, "autofocus", extraOf(cam, "autofocus")?.options?.[0] || "Focus now", true);
  if (!r.ok) toast(`${cam.name}: ${r.error}`, "error");
}

// REC on a tile: the first tap arms it for 3 seconds ("Tap to record"), the second does it.
function quickRecord(camId) {
  const cam = state.cameras.find((c) => c.id === camId);
  if (!cam || state.recBusy[camId]) return;
  const armed = state.recArm?.camId === camId && state.recArm.until > Date.now();
  clearTimeout(state.recArm?.timer);
  if (!armed) {
    state.recArm = { camId, until: Date.now() + REC_ARM_MS,
      timer: setTimeout(() => { state.recArm = null; refreshCam(camId); }, REC_ARM_MS) };
    refreshCam(camId);
    return;
  }
  state.recArm = null;
  state.recBusy[camId] = true;
  refreshCam(camId);
  toggleRecord(cam).finally(() => { delete state.recBusy[camId]; refreshCam(camId); });
}

// The focus button on the strip opens one panel with what you change while filming, not only the mode.
function focusSections(cam) {
  return ["focus_mode", "touch_function", "focus_area", "tracking", "subject_recognition", "recognition_target"]
    .map((k) => quickItem(cam, k)).filter((it) => it && it.options.length > 1 && !quickLock(cam, it));
}
const quickSections = (cam, key) => {
  if (key === "focus_mode") return focusSections(cam);
  const item = quickItem(cam, key);
  return item && !quickLock(cam, item) ? [item] : [];
};

// ---------------------------------------------------------------- quick picker
// A small popover over the picture, anchored to the value tapped (a sheet from the bottom on a phone).
// One tap sets the value; it closes once the camera confirms, or shows the camera's error and stays open.
const quickAsSheet = () => innerWidth < 600 || innerHeight < 420;

// Which strip a picker belongs to: under the camera's picture, or in the live switcher (pane)
const stripOf = ({ camId, pane }) => `${pane ? `.switch-item[data-cam="${camId}"]` : `.tile[data-id="${camId}"]`} .bottom`;

function openQuick(camId, key, anchor) {
  const pane = !!anchor.closest(".card-strip");
  const wheel = key === "focus_mode" && wheelOf(state.cameras.find((c) => c.id === camId));
  if (wheel && !wheel.lock) return openFocusBar(camId, pane);
  if (state.quick?.camId === camId && state.quick.key === key && state.quick.pane === pane) return closeQuick(true);
  state.quick = { camId, key, pane, asked: null, error: null };
  const pop = $("#quick");
  pop.classList.toggle("sheet-mode", quickAsSheet());
  $("#quickBackdrop").classList.toggle("dim", quickAsSheet());
  $("#quickBackdrop").classList.remove("hidden");
  pop.classList.remove("hidden");
  pop._built = null;
  renderQuick();
  pop.style.minHeight = "";
  placeQuick(anchor);
  // Manual focus has fewer settings: keep the panel's size, so the wheel stays under the finger
  if (key === "focus_mode") pop.style.minHeight = `${pop.offsetHeight}px`;
  refreshCam(camId);
  const current = pop.querySelector(".qp-options .current");
  current?.scrollIntoView({ block: "center" });
  (current || pop.querySelector(".qp-options button") || pop.querySelector("input") || $("#quickClose")).focus({ preventScroll: true });
}

function closeQuick(returnFocus = false) {
  if (!state.quick) return;
  const { camId, key } = state.quick, strip = stripOf(state.quick);
  state.quick = null;
  wheels.quick.update(null);
  $("#quick").classList.add("hidden");
  $("#quickBackdrop").classList.add("hidden");
  refreshCam(camId);
  if (returnFocus) document.querySelector(`${strip} [data-key="${key}"]`)?.focus({ preventScroll: true });
}

function placeQuick(anchor) {
  const pop = $("#quick"), app = $("#app").getBoundingClientRect();
  if (pop.classList.contains("sheet-mode")) { Object.assign(pop.style, { left: "", top: "", bottom: "", maxHeight: "" }); return; }
  const r = anchor.getBoundingClientRect(), gap = 8;
  const above = r.top - app.top - gap * 2, below = app.bottom - r.bottom - gap * 2;
  const up = above >= 260 || above >= below;
  pop.style.maxHeight = `${Math.max(160, Math.min(440, up ? above : below))}px`;
  const w = pop.offsetWidth;
  const left = Math.min(Math.max(app.left + gap, r.left + r.width / 2 - w / 2), app.right - w - gap);
  pop.style.left = `${left - app.left}px`;
  if (up) { pop.style.top = ""; pop.style.bottom = `${app.bottom - r.top + gap}px`; }
  else { pop.style.bottom = ""; pop.style.top = `${r.bottom - app.top + gap}px`; }
}

function renderQuick() {
  const q = state.quick;
  if (!q) return;
  const cam = state.cameras.find((c) => c.id === q.camId);
  const sections = cam ? quickSections(cam, q.key) : [];
  const wheel = cam && q.key === "focus_mode" ? wheelOf(cam) : null;
  if (!sections.length && !(wheel && !cam.held)) return closeQuick();
  const item = sections[0] || quickItem(cam, q.key), many = sections.length > 1 || !!wheel;
  if (wheel && wheels.quick.box.parentElement !== $("#quickWheel")) $("#quickWheel").append(wheels.quick.box);
  wheels.quick.update(wheel ? q.camId : null);
  const pop = $("#quick");
  const kelvin = q.key === "white_balance" ? extraOf(cam, KELVIN_KEY) : null;
  const key = JSON.stringify([q.camId, q.key, sections.map((it) => [it.key, it.options]), !!kelvin, kelvin?.min, kelvin?.max]);
  if (pop._built !== key) {
    pop._built = key;
    setText($("#quickTitle"), many ? "Focus" : item.label);
    setText($("#quickCam"), cam.name);
    const box = $("#quickOptions");
    const at = box.parentElement.scrollTop, had = box.contains(document.activeElement) && document.activeElement.dataset;
    box.replaceChildren(...sections.flatMap((it) => {
      const values = sortedOptions(it.key, it.options);
      return [many ? el("small", { class: "qp-name" }, it.label) : null,
        el("div", { class: "qp-options" + (values.some((v) => String(v).length > 7) ? " words" : "") },
          values.map((v) => el("button", { "data-key": it.key, "data-value": v,
            onclick: () => quickApply(q.camId, it.key, v) }, it.key === "exposure_comp" ? evText(v) : v)))].filter(Boolean);
    }));
    box.parentElement.scrollTop = at;
    if (had) quickButtons().find((b) => b.dataset.key === had.key && b.dataset.value === had.value)?.focus({ preventScroll: true });
    $("#quickKelvin").replaceChildren(...(kelvin ? kelvinEntry(cam, kelvin) : []));
  }
  $("#quickKelvin").classList.toggle("hidden", !kelvin || kelvin.readonly);
  for (const b of quickButtons()) {
    const it = sections.find((i) => i.key === b.dataset.key), v = b.dataset.value, asked = q.asked !== null && q.askedKey === it.key;
    b.classList.toggle("current", v === String(asked ? q.asked : it.value));
    b.classList.toggle("asking", asked && v === q.asked);
    b.setAttribute("aria-pressed", v === String(it.value) ? "true" : "false");
  }
  if (kelvin) {
    const num = $("#quickKelvin input[type=number]"), range = $("#quickKelvin input[type=range]");
    const k = Number(kelvin.value) || null;
    if (num && document.activeElement !== num && document.activeElement !== range && q.asked === null) {
      num.value = k ?? "";
      range.value = k ?? Math.round((kelvin.min + kelvin.max) / 2 / (kelvin.step || 100)) * (kelvin.step || 100);
    }
  }
  const status = $("#quickStatus");
  const label = q.askedKey === KELVIN_KEY ? "Kelvin" : (sections.find((i) => i.key === q.askedKey) || item).label;
  const text = q.error ? q.error : q.asked !== null ? `Setting ${label.toLowerCase()} to ${q.key === "exposure_comp" ? evText(q.asked) : q.asked}…` : "";
  status.className = "qp-status" + (q.error ? " error" : q.asked !== null ? " busy" : "");
  status.setAttribute("role", q.error ? "alert" : "status");
  setText(status, text);
  pop.classList.toggle("busy", q.asked !== null);
}

// The free colour temperature from v0.7.1: type a number or drag; the camera snaps it to its step.
function kelvinEntry(cam, e) {
  const num = el("input", { type: "number", min: e.min, max: e.max, step: "any", inputmode: "numeric",
    placeholder: "—", "aria-label": "Colour temperature in kelvin" });
  const range = el("input", { type: "range", min: e.min, max: e.max, step: e.step || 100, "aria-label": "Colour temperature" });
  const send = (v) => {
    const n = Number(v);
    if (!Number.isFinite(n) || String(v).trim() === "") return;
    quickApply(cam.id, KELVIN_KEY, String(Math.min(e.max, Math.max(e.min, Math.round(n)))));
  };
  range.addEventListener("input", () => { num.value = range.value; });
  range.addEventListener("change", () => send(range.value));
  num.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); send(num.value); } });
  num.addEventListener("change", () => send(num.value));
  return [el("div", { class: "qp-kelvin-head" }, el("b", {}, "Kelvin"), el("span", { class: "hint" }, `${e.min}–${e.max}K`)),
    el("div", { class: "qp-kelvin-row" }, num, el("span", { class: "unit" }, "K"), range)];
}

const quickButtons = () => [...$("#quickOptions").querySelectorAll("button")];

async function quickApply(camId, key, value) {
  const q = state.quick;
  if (!q || q.asked !== null) return;
  q.asked = value;
  q.askedKey = key;
  q.error = null;
  renderQuick();
  const r = await applySetting(camId, key, value, true);
  if (state.quick !== q) return;   // closed meanwhile
  const cam = state.cameras.find((c) => c.id === camId);
  if (r.ok && cam && (quickSections(cam, q.key).length > 1 || (q.key === "focus_mode" && wheelOf(cam)))) {   // a panel stays open for the next change
    q.asked = null;
    renderQuick();
  } else if (r.ok) {
    closeQuick(true);
    flashReadout(stripOf(q), key === KELVIN_KEY ? "white_balance" : key);
  } else {
    q.asked = null;
    q.error = r.error;
    renderQuick();
  }
}

function flashReadout(strip, key) {
  const b = document.querySelector(`${strip} [data-key="${key}"]`);
  if (!b) return;
  b.classList.remove("confirmed");
  void b.offsetWidth;
  b.classList.add("confirmed");
  setTimeout(() => b.classList.remove("confirmed"), 1200);
}

// Arrow keys move between the values (up and down by a row), Home/End to the ends, Enter picks.
function quickKeys(e) {
  if (!state.quick) return;
  const opts = quickButtons();
  const i = opts.indexOf(document.activeElement);
  if (e.key === "Tab") {   // keep the keyboard inside the picker while it's open
    const all = [...$("#quick").querySelectorAll("button, input, [role=slider]")].filter((b) => b.offsetParent !== null);
    const at = all.indexOf(document.activeElement);
    if (e.shiftKey && at <= 0) { e.preventDefault(); all[all.length - 1].focus(); }
    else if (!e.shiftKey && at === all.length - 1) { e.preventDefault(); all[0].focus(); }
    return;
  }
  if (i < 0) return;
  const cols = Math.max(1, opts.filter((b) => b.offsetTop === opts[0].offsetTop).length);
  const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols, Home: -opts.length, End: opts.length }[e.key];
  if (step === undefined) return;
  e.preventDefault();
  e.stopPropagation();
  const next = opts[Math.min(opts.length - 1, Math.max(0, i + step))];
  next.focus();
  next.scrollIntoView({ block: "nearest" });
}

// ---------------------------------------------------------------- camera manager
async function loadDrivers() {
  try {
    const d = await api("GET", "/api/drivers"), sel = $("#driverSelect"), was = sel.value;
    SETTING_LABELS = { ...SETTING_LABELS, ...d.settings };
    if (JSON.stringify(d.drivers) === JSON.stringify(state.drivers)) return;
    state.drivers = d.drivers;
    sel.replaceChildren(...d.drivers.map((drv) => el("option", { value: drv.id }, drv.label)));
    if (d.drivers.some((drv) => drv.id === was)) sel.value = was;
    if (state.editing && sel.value !== state.editing.driver) editCamera(state.editing);      // Edit was pressed before the types were in
  } catch (e) { toast("Could not load camera types", "error"); }
}
function openManager() {
  if (window.toStudioSettings?.("cameras")) return;      // Studio has the one Settings, with this in it (settings-page.js)
  $("#manager").classList.remove("hidden");
  resetForm();
  loadDrivers();      // a plug-in for a camera may have been switched on since
  renderCamList();
  renderTheme();
  loadLan();
}

// ---------------------------------------------------------------- phones and tablets
async function loadLan(change) {
  try {
    state.lan = await api(change ? "POST" : "GET", "/api/lan", change);
  } catch (e) {
    if (change) toast(e.message, "error");
    else { $("#lanBox").classList.add("hidden"); return; }   // not offered here (e.g. a relay box)
  }
  renderLan();
}

async function removeDevice(d) {
  if (!await ask(`Remove ${d.name}? It is out at once, of the PiPrompter too, until someone lets it in again.`, "Remove", true)) return;
  try { state.lan = await api("DELETE", `/api/lan/devices/${encodeURIComponent(d.id)}`); renderLan(); toast(`${d.name} removed`, "ok"); }
  catch (e) { toast(e.message, "error"); }
}

// A PIN of your own, typed twice. Other phones then need it; the one that changes it stays signed in.
function pinForm() {
  const box = (name, label) => el("label", {}, label, el("input", { name, type: "text", inputmode: "numeric", pattern: "[0-9]{4,8}",
    minlength: 4, maxlength: 8, required: "", autocomplete: "off", title: "4 to 8 digits" }));
  return el("form", { class: "pin-form", onsubmit: async (e) => {
    e.preventDefault();
    const { pin, again } = e.target.elements;
    if (pin.value !== again.value) { toast("The two PINs aren't the same", "error"); return again.focus(); }
    try { state.lan = await api("POST", "/api/lan", { pin: pin.value, again: again.value }); renderLan(); toast("PIN changed. Other phones and computers need the new one", "ok"); }
    catch (err) { toast(err.message, "error"); }
  } }, box("pin", "Your own PIN, 4 to 8 digits"), box("again", "Type it again"), el("button", { class: "btn" }, "Change PIN"));
}

function firewallNote(fw) {
  if (!fw) return null;
  if (fw.state === "allowed" || fw.state === "off" || fw.state === "n/a") return null;
  if (fw.state === "ask") return el("span", { class: "hint" },
    "Windows may ask whether to allow the viewer on your network the first time a phone connects: choose Allow (Private networks).");
  if (fw.state === "unknown") return el("span", { class: "hint" }, "Couldn't read Windows Firewall. If phones can't connect, allow the viewer through it.");
  if (fw.profile === "Public") return el("span", { class: "warn" },
    "Windows treats this Wi-Fi as a Public network, which blocks phones. Make it Private (Settings > Network & internet > Wi-Fi > this network > Private network), or allow the app: " + fw.fix);
  return el("span", { class: "warn" }, "Windows Firewall is blocking phones. Nothing was changed for you; to allow it: " + fw.fix);
}

// The suite's switch. Off, whoever is on the Wi-Fi is in, so that is asked once more
function needSwitch(lan) {
  if (window.ONLY_SETTINGS) return null;      // the PIN is a row of Studio's own there, as are the devices let in
  const turn = async () => {
    if (lan.needed && !await ask("Do without a PIN? Anyone on this Wi-Fi can then use Multicam and the PiPrompter, and delete what's on them.", "Turn off")) return;
    loadLan({ needed: !lan.needed });
  };
  return el("div", { class: "lan-need" },
    el("div", { class: "row" }, el("b", { style: "flex:1" }, "Ask for a PIN"), el("button", { class: "btn toggle" + (lan.needed ? " on" : ""), id: "lanNeed",
      "aria-pressed": lan.needed ? "true" : "false", "aria-label": "Ask for a PIN", onclick: turn }, lan.needed ? "On" : "Off")),
    el("span", { class: "hint" }, lan.needed ? "Once on each device, for the PiPrompter too." : "Anyone on this Wi-Fi can use Multicam and the PiPrompter. Turn it on where you share the Wi-Fi with others."));
}

// Back to GORILLAGEAR Studio, while it is running and this device can reach it. Not inside the PiPrompter, which has its own.
async function lookForStudio() {
  if (IN_FRAME || IN_STUDIO || PRACTICE || document.hidden) return;
  const found = await api("GET", "/api/studio").catch(() => ({}));
  if ($("#homeBtn").classList.toggle("hidden", !found.port) !== !lookForStudio.there) { lookForStudio.there = !!found.port; fitTopbar(); }
}
$("#homeBtn").onclick = async () => {
  const found = await api("POST", "/api/studio", {}).catch(() => ({}));
  if (found.shown) return;    // its own window came forward
  if (found.port) location.href = `http://${location.hostname}:${found.port}/`;
  else lookForStudio();       // closed in the meantime
};
lookForStudio();
setInterval(lookForStudio, 10000);
document.addEventListener("visibilitychange", lookForStudio);

// "Add a device" (add-device.js), for this computer's own screen and devices that are in. In Studio, and in the PiPrompter, theirs has it.
// Where phones can't be let in at all (a relay box) there is nothing to show
if (!IN_FRAME && !IN_STUDIO && !PRACTICE) api("GET", "/api/lan").then(() => { $("#addBtn").classList.remove("hidden"); fitTopbar(); }).catch(() => {});
$("#addBtn").onclick = () => AddDevice.open({ look: async () => {
  const lan = await api("GET", "/api/lan");
  if (!lan.enabled) return { can: { words: "Let them in", do: async () => { state.lan = await api("POST", "/api/lan", { enabled: true }); renderLan(); } } };
  const url = (lan.studio_urls?.length ? lan.studio_urls : lan.urls)[0] || "";
  return { asks: lan.needed, pin: lan.broken ? "" : lan.pin || "", address: url.replace("http://", "").replace(/\/$/, ""), qr: `/api/lan/qr.svg?url=${encodeURIComponent(url)}` };
} });

function renderLan() {
  const box = $("#lanBox"), lan = state.lan;
  if (!lan) return;
  box.classList.remove("hidden");
  const toggle = el("button", { class: "btn toggle" + (lan.enabled ? " on" : ""),
    onclick: () => loadLan({ enabled: !lan.enabled }) }, lan.enabled ? "On" : "Off");
  const kids = [el("div", { class: "row" }, el("h3", { style: "flex:1" }, "Phones and tablets on this Wi-Fi"), lan.own_screen === false ? null : toggle)];
  if (!lan.enabled) {
    kids.push(el("span", { class: "hint" }, "Turn on to watch and control the cameras from a phone or tablet on the same Wi-Fi. " + (!lan.needed ? "They don't need a PIN." : window.ONLY_SETTINGS ? "They need the PIN at the top of this page." : "They need a PIN shown here.")));
  } else if (lan.everywhere) {
    kids.push(el("span", { class: "hint" }, "Phones and tablets on the same Wi-Fi can use Multicam. " + (!lan.needed ? "They don't need a PIN." : window.ONLY_SETTINGS ? "Each needs the PIN at the top of this page, once." : "Each needs the PIN below, once.")),
      needSwitch(lan), ...(lan.needed && !window.ONLY_SETTINGS ? [el("div", { class: "pin" }, lan.pin), pinForm()] : []));
  } else {
    const doors = lan.studio_urls?.length ? lan.studio_urls : lan.urls, url = doors[0];
    kids.push(el("div", { class: "lan-on" },
      el("div", { style: "display:flex;flex-direction:column;gap:8px" },
        el("span", { class: "hint" }, "On the phone, open"),
        ...(doors.length ? doors.map((u) => el("span", { class: "url" }, u)) : [el("span", { class: "warn" }, "No network address")]),
        lan.studio_urls?.length ? el("span", { class: "hint" }, "That is Studio. Press Multicam there.") : null,
        ...(!lan.needed || window.ONLY_SETTINGS ? [] : [el("span", { class: "hint" }, "and enter the PIN"),
        el("div", { class: "pin" }, lan.pin),
        el("div", { class: "row" }, el("button", { class: "btn quiet",
          onclick: async () => { if (await ask("Make a new PIN? Phones and computers already let in will need it, the PiPrompter's remotes too.", "New PIN")) loadLan({ new_pin: true }); } }, "New PIN"), el("button", { class: "btn quiet", onclick: (e) => { e.target.replaceWith(pinForm()); $("#lanBox .pin-form input").focus(); } }, "Choose a PIN"))])),
      url ? el("img", { class: "qr", alt: `QR code for ${url}`, src: `/api/lan/qr.svg?url=${encodeURIComponent(url)}` }) : null),
    needSwitch(lan),
    el("span", { class: "hint" }, "Phones get a lighter picture to save Wi-Fi. To make it a home screen app: Share > Add to Home Screen (iPhone) or ⋮ > Add to Home screen (Android)."));
  }
  if (lan.enabled && lan.devices?.length && !window.ONLY_SETTINGS) kids.push(el("div", { class: "lan-devices" },
    el("span", { class: "hint" }, lan.needed ? "Let in here and to the PiPrompter. Remove takes a device out of both" : "Let in, for when a PIN is asked for. Only these and this computer can change that"),
    ...lan.devices.map((d) => el("div", { class: "lan-device" },
      el("span", {}, d.name, el("small", {}, d.via === "internet" ? "from the internet" : d.via === "kiosk" ? "this computer's own screen" : d.via === "pin" ? "with the PIN" : "allowed in the PiPrompter")),
      d.via === "kiosk" ? null : el("button", { class: "btn quiet", "aria-label": `Remove ${d.name}`, onclick: () => removeDevice(d) }, "Remove")))));
  if (lan.locked) kids.push(el("span", { class: "warn" }, `Many wrong PINs were tried. No new device can sign in with the PIN for ${Math.ceil(lan.locked / 60)} min, or until you change it.`));
  if (lan.enabled && lan.broken) kids.push(el("span", { class: "warn" }, "The PIN or the list of devices can't be read, so no other device gets in. Choose a new PIN here to put it right."));
  if (lan.error) kids.push(el("span", { class: "warn" }, lan.error));
  kids.push(firewallNote(lan.firewall));
  box.replaceChildren(...kids.filter(Boolean));
}
function closeManager() { if (!window.ONLY_SETTINGS) $("#manager").classList.add("hidden"); }

function renderCamList() {
  const rows = state.cameras.map((c) => [c.id, c.name, c.driver_label, ...statusOf(c), boxVersion(c),
    state.boxUpdating[c.id], isOn(c), c.held]);
  fill($("#camList"), rows, () => state.cameras.length ? state.cameras.map((cam, i) => {
    const [cls, text] = statusOf(cam), id = cam.id, box = boxVersion(cam);
    const on = isOn(cam);
    return el("div", { class: "cam-row" + (on ? "" : " off") },
      el("span", { class: "status " + cls }),
      el("div", { class: "info" }, el("b", {}, cam.name), el("span", {}, `${kindLabel(cam)} · ${text}`),
        box ? el("span", { class: "box-version" + (box.warn ? " warn" : "") }, box.text) : null,
        boxUpdateButton(cam, box)),
      el("button", { class: "btn toggle power" + (on ? " on" : ""), id: `power-${id}`, "aria-pressed": on ? "true" : "false",
        "aria-label": `${cam.name}: ${on ? "on" : "off"}`, title: on ? "Turn off: stop looking for this camera, and keep its setup" : "Turn on",
        onclick: () => (cam.held ? heldToast(cam) : turnCamera(state.cameras.find((c) => c.id === id), !on)) }, on ? "On" : "Off"),
      i > 0 ? el("button", { class: "btn quiet", title: "Move up", "aria-label": "Move up",
        onclick: () => api("PATCH", `/api/cameras/${id}`, { index: i - 1 }).catch((e) => toast(e.message, "error")) }, icon("up")) : null,
      el("button", { class: "btn quiet", onclick: () => editCamera(state.cameras.find((c) => c.id === id)) }, "Edit"),
      el("button", { class: "btn quiet", onclick: () => removeCamera(cam) }, "Remove"));
  }) : [el("div", { class: "empty-note" }, "No cameras yet. Add your first one here, or pick “Simulated camera” to try the app without one.")]);
}

function renderDriverFields(values = {}) {
  const id = $("#driverSelect").value;
  const drv = state.drivers.find((d) => d.id === id);
  const box = $("#driverFields");
  box.innerHTML = "";
  for (const f of (drv && drv.fields) || []) {
    if (f.type === "wifi") { box.append(wifiField(f, values)); continue; }
    if (f.type === "lens") { box.append(...lensFields(f, values)); continue; }
    if (f.type === "webcam") { box.append(webcamField(f, values)); continue; }
    const input = el("input", { name: f.key, placeholder: f.placeholder || "", type: f.secret ? "password" : "text", value: values[f.key] || "",
      ...(f.secret ? { "data-secret": "", autocomplete: "off", autocapitalize: "off", spellcheck: "false" } : {}) });
    box.append(el("label", {}, f.label, f.secret ? withEye(input) : input));
  }
  $("#discoverBtn").classList.toggle("hidden", !drv?.find && !["sony_remote_api", "dji_osmo"].includes(id));
  $("#discoverBtn").textContent = drv?.find ? "Find" : id === "dji_osmo" ? "Find DJI cameras" : "Find Sony cameras";
  $("#driverHint").textContent = {
    simulated: "A fake camera with a moving test picture. Useful for trying the app.",
    sony_remote_api: "For the A7 III and older bodies. On the camera: Menu › Network › Ctrl w/ Smartphone › On, then join the camera's Wi-Fi from this device. One camera per Wi-Fi adapter.",
    sony_crsdk: "For the A7 IV and newer bodies. Put the camera on the same Wi-Fi network as this device (Menu › Network › Remote Shoot › PC Remote, connect via Access Point). Needs the Sony SDK helper installed (see docs/sony-sdk.md).",
    relay: "For an A7 III (or other USB camera) on a relay box: a Pi Zero plugged into the camera by USB and joined to the same Wi-Fi as this device. Enter the box's name, e.g. camrelay1.local, or its IP address. See docs/relay-box.md.",
    device: "The camera of the phone or tablet Multicam is running on. You can flip it, or change its lens, on its picture too. It records only while Studio is on the screen.",
    webcam: "The camera built into this computer, one on USB, or an HDMI capture stick. It records on this computer, in a Multicam folder with your videos. Its light is on while it’s turned on here, and most computers let only one program use it at a time: turn it off here to use it in a video call or an interview.",
    gphoto2_usb: "A camera plugged straight into this device by USB. On the A7 III set USB Connection to PC Remote.",
    dji_osmo: "Experimental and unofficial. Turn the camera on, close the DJI Mimo app on your phone, and keep the camera near this device. The first time, approve the prompt on the camera's screen. The camera then joins the Wi-Fi network you choose below (it must allow WPA2, and a VPN must be off). Joining can take a few minutes the first time. The Osmo 360 isn't supported yet.",
  }[id] || drv?.hint || "";
  $("#found").innerHTML = "";
}

// A password box with an eye beside it, to see what was typed or pasted
function withEye(input) {
  const eye = el("button", { type: "button", class: "btn quiet eye", "aria-pressed": "false", "aria-label": "Show the password", title: "Show the password",
    onclick: () => {
      const shown = input.type === "password";
      input.type = shown ? "text" : "password";
      eye.setAttribute("aria-pressed", String(shown));
      eye.title = shown ? "Hide the password" : "Show the password";
      eye.setAttribute("aria-label", eye.title);
      eye.replaceChildren(icon(shown ? "eye-off" : "eye"));
    } }, icon("eye"));
  return el("span", { class: "with-eye" }, input, eye);
}

// Which of a phone's or tablet's cameras: front or back, then the lens where that side has more than one
function lensFields(field, values) {
  const cam = state.cameras.find((c) => c.id === state.editingId);
  const now = (key) => values[key] || extraOf(cam, key)?.value;
  const taken = state.cameras.filter((c) => c.driver === "device" && c !== cam).map((c) => c.options?.lens || extraOf(c, "lens")?.value);
  const sides = Object.keys(field.lenses), options = (some) => some.map((v) => el("option", { value: v }, v));
  const side = el("select", { name: "lens" }, options(sides)), lens = el("select", { name: "lens_zoom" });
  const lensLabel = el("label", {}, "Lens", lens);
  const pick = (want) => {
    const some = field.lenses[side.value] || [];
    lens.replaceChildren(...options(some));
    lens.value = some.includes(want) ? want : some.includes("1×") ? "1×" : some[0] || "";
    lensLabel.classList.toggle("hidden", some.length < 2);
  };
  side.value = [now("lens"), sides.find((s) => !taken.includes(s)), sides[0]].find((s) => sides.includes(s));
  side.onchange = () => pick();
  pick(now("lens_zoom"));
  return [el("label", {}, field.label, side), lensLabel];
}

// The webcams of the computer Multicam runs on. The camera takes the name of the one chosen, until somebody types another
function webcamField(field, values) {
  const select = el("select", { name: field.key }, el("option", { value: values[field.key] || "" }, values.device_name || "Looking for cameras…"));
  const hint = el("span", { class: "hint" }), name = $("#camForm").name, adding = !state.editingId;
  let given = name.value;
  const take = () => {
    const chosen = select.selectedOptions[0]?.dataset.name;
    if (adding && chosen && name.value === given) name.value = given = chosen;
  };
  const look = async () => {
    let found = [];
    hint.textContent = "";
    try { found = (await api("GET", "/api/discover?driver=webcam")).found; } catch (e) { hint.textContent = e.message; }
    if (!select.isConnected) return;
    const now = select.value || values[field.key], own = adding ? "" : state.cameras.find((c) => c.id === state.editingId)?.name;
    const free = (c) => !c.used || c.used === own;
    select.replaceChildren(
      ...(now && !found.some((c) => c.device === now) ? [el("option", { value: now }, `${values.device_name || "The camera"} (not plugged in)`)] : []),
      ...found.map((c) => el("option", { value: c.device, "data-name": c.name, ...(free(c) ? {} : { disabled: "" }) }, free(c) ? c.name : `${c.name} (added already, as ${c.used})`)));
    if (now) select.value = now;
    else select.value = found.find(free)?.device ?? "";
    if (!found.length && !hint.textContent) hint.textContent = "No camera was found. Plug one in, then look again.";
    take();
  };
  select.onchange = take;
  look();
  return el("div", { class: "webcam-field" }, el("label", {}, field.label, select, hint), el("button", { type: "button", class: "btn quiet", onclick: look }, "Look again"));
}

// Wi-Fi networks to choose from. "Another network" swaps the list for a box to type in (hidden networks), and is there from
// the start: the list can take a while. What somebody has chosen by then stays chosen. The camera's own Wi-Fi takes this
// device off its network, so it is never what a new camera gets for want of a choice.
const NO_WIFI_YET = "/choose/";
function wifiField(field, values) {
  const OWN = "", OTHER = "/other/";
  const saved = values[field.key];
  const select = el("select", { name: field.key });
  const hint = el("span", { class: "hint" });
  let note = "", remembered = [], chosen = false, looking = true;
  const own = () => el("option", { value: OWN }, "None: use the camera's own Wi-Fi");
  const label = el("label", {}, field.label, select, hint);
  const explain = () => {
    const password = $("#driverFields").querySelector('input[name="password"]');
    password?.closest("label").classList.toggle("hidden", [OWN, NO_WIFI_YET].includes(select.value));
    if (password) password.placeholder = remembered.includes(select.value) ? "Remembered. Leave empty to use it"
      : state.editingId && select.value === saved ? "Leave empty to keep the saved one" : "";
    hint.textContent = select.value === OWN ? "This device will leave your Wi-Fi and lose internet while the camera is connected."
      : looking ? "Looking for more networks. You can choose now." : note;
  };
  const none = (words) => el("option", { value: NO_WIFI_YET, disabled: "" }, words);
  const other = () => el("option", { value: OTHER }, "Another network…");
  if (saved || state.editingId) select.append(...(saved ? [el("option", { value: saved }, saved)] : []), other(), own());
  else select.append(none("Looking for networks…"), other(), own());
  select.value = saved || (state.editingId ? OWN : NO_WIFI_YET);
  select.onchange = () => {
    chosen = true;
    if (select.value !== OTHER) return explain();
    explain();
    const input = el("input", { name: field.key, placeholder: "Network name", autocapitalize: "off", spellcheck: "false" });
    select.replaceWith(input);
    again.remove();
    hint.textContent = "Type it exactly, including capitals.";
    input.focus();
  };
  const list = (networks, blocked, known, missed) => {
    const now = chosen ? select.value : null;
    remembered = known;
    looking = false;
    networks = [...networks, ...known.filter((name) => !networks.some((n) => n.name === name)).map((name) => ({ name }))];
    const here = networks.find((n) => n.own) || networks.find((n) => n.current), last = networks.find((n) => n.name === known.at(-1));
    const likely = (here && known.includes(here.name)) || !(last && (last.nearby || !here)) ? here : last;      // what the last camera joined, where it can be here
    const option = (n) => el("option", { value: n.name },
      n.name + (n.own ? " (this device’s own hotspot)" : n.current ? " (this device is on it)" : n.signal ? ` (${n.signal}%)` : ""));
    const group = (name, some) => (some.length ? [el("optgroup", { label: name }, some.map(option))] : []);
    select.replaceChildren(
      ...(saved && !networks.some((n) => n.name === saved) ? [el("option", { value: saved }, saved)] : []),
      ...group("Nearby", networks.filter((n) => n.current || n.nearby)),
      ...group("Saved on this device", networks.filter((n) => !n.current && !n.nearby)),
      other(), own());
    if (blocked) note = "Windows hides nearby networks from apps unless Location is on (Settings › Privacy & security › Location). Networks saved on this device are listed.";
    else if (missed) note = "The search didn't finish. These are the networks this device knew already.";
    else note = networks.length ? "" : "No networks were found. Choose Another network and type its name.";
    if (!state.editingId && !likely) select.prepend(none("Choose a network"));
    select.value = now ?? saved ?? (state.editingId ? OWN : likely?.name ?? NO_WIFI_YET);
    if (now !== null && select.selectedIndex < 0) { select.prepend(el("option", { value: now }, now)); select.value = now; }
    explain();
  };
  const again = el("button", { type: "button", class: "btn quiet", onclick: () => ask(true) }, "Look again");
  const ask = async (look) => {
    looking = again.disabled = true;
    explain();
    if (look) hint.textContent = "Looking for networks. The cameras' pictures may stop for some seconds.";
    let found = [[], false, []], wrong = "";
    try {
      const r = await api("GET", "/api/wifi" + (look ? "?look=1" : ""));
      found = [r.networks, r.blocked, r.remembered || [], r.missed];
    } catch (e) { wrong = e.message; }
    again.disabled = looking = false;
    if (!select.isConnected) return;            // the form is gone, or the name is being typed
    if (look && wrong) hint.textContent = wrong; else list(...found);
  };
  ask(false);
  return el("div", { class: "webcam-field" }, label, again);
}

function resetForm() {
  state.editingId = state.editing = null;
  const f = $("#camForm");
  f.reset();
  $("#formTitle").textContent = "Add a camera";
  $("#saveCamBtn").textContent = "Add camera";
  $("#cancelEditBtn").classList.add("hidden");
  $("#driverSelect").disabled = false;
  $("#driverSelect").parentElement.classList.remove("hidden");
  placeCamForm();
  f.name.value = `Camera ${state.cameras.length + 1}`;
  renderDriverFields();
}

function editCamera(cam) {
  state.editingId = cam.id;
  state.editing = cam;
  const f = $("#camForm");
  $("#formTitle").textContent = `Edit ${cam.name}`;
  $("#saveCamBtn").textContent = "Save";
  $("#cancelEditBtn").classList.remove("hidden");
  $("#driverSelect").value = cam.driver;
  $("#driverSelect").disabled = true;
  $("#driverSelect").parentElement.classList.toggle("hidden", !!onDevice(cam));
  placeCamForm();
  f.name.value = cam.name;
  renderDriverFields(cam.options);
}

async function removeCamera(cam) {
  try { await api("DELETE", `/api/cameras/${cam.id}`); toast(`Removed ${cam.name}`, "ok"); }
  catch (e) { toast(e.message, "error"); }
}

async function saveCamera(ev) {
  ev.preventDefault();
  const f = $("#camForm");
  const options = {};
  if ($("#driverFields").querySelector(`select option[value="${NO_WIFI_YET}"]:checked`)) return toast("Choose the Wi-Fi for the camera to join", "error");
  $("#driverFields").querySelectorAll("input, select").forEach((i) => {
    const secret = "secret" in i.dataset, value = secret ? i.value : i.value.trim();
    // when editing, an emptied box clears the old value (a blank password keeps the saved one)
    if (value || (state.editingId && !secret)) options[i.name] = value;
  });
  try {
    if (state.editingId) {
      await api("PATCH", `/api/cameras/${state.editingId}`, { name: f.name.value.trim(), options });
      toast("Saved", "ok");
    } else {
      await api("POST", "/api/cameras", { driver: $("#driverSelect").value, name: f.name.value.trim(), options });
      toast(`Added ${f.name.value.trim()}`, "ok");
    }
    resetForm();
  } catch (e) { toast(e.message, "error"); }
}

async function discover() {
  const box = $("#found");
  box.innerHTML = "";
  box.append(el("div", { class: "hint" }, "Searching…"));
  try {
    const id = $("#driverSelect").value, own = id.startsWith("kit:"), dji = id === "dji_osmo" || own;      // both are found by Bluetooth address
    const { found } = await api("GET", `/api/discover?driver=${encodeURIComponent(id)}`);
    box.innerHTML = "";
    if (!found.length) box.append(el("div", { class: "hint" }, own ? "Nothing found. Switch it on, bring it close, and close its own app on your phone." : dji
      ? "No DJI cameras found. Check the camera is on and nearby, Bluetooth is on, and DJI Mimo is closed on your phone."
      : "No cameras found. Check this device is on the camera's Wi-Fi."));
    for (const c of found) {
      const value = dji ? c.address : c.endpoint;
      box.append(el("button", { type: "button", class: "btn", onclick: () => {
        const input = $("#driverFields").querySelector(`input[name="${dji ? "address" : "endpoint"}"]`);
        if (input) input.value = value;
        if (c.name) $("#camForm").name.value = c.name;
      } }, own ? `Use ${c.name}` : dji ? `Use ${c.name} (${c.model}${c.note ? `, ${c.note}` : ""})` : `Use ${c.name} (${value})`));
    }
  } catch (e) { box.innerHTML = ""; toast(e.message, "error"); }
}

// ---------------------------------------------------------------- layout
async function cycleLayout() {
  const order = ["auto", "1", "2", "4"];
  const next = order[(order.indexOf(state.layout) + 1) % order.length];
  try { await api("POST", "/api/layout", { layout: next }); } catch (e) { toast(e.message, "error"); }
}

// ---------------------------------------------------------------- full screen
// Browser bars take a lot of room on a phone or tablet. This makes the whole page full screen,
// so it stays that way while you move between all cameras and one camera. Android Chrome and
// iPad Safari (iPadOS 12+, prefixed before 16.4) can; iPhone Safari can't, so there's no button.
const FS_KEY = "multicam.fullscreen";
// The desktop app's own window (WebView2) goes full screen itself: the button, F11, and --fullscreen at the start
const ownWindow = { is: ON_THIS_COMPUTER && !IN_FRAME && !IN_STUDIO && !!window.chrome?.webview, on: false, asked: 0 };
async function ownWindowFull(change) {
  const nr = ++ownWindow.asked, was = ownWindow.on;
  if (change) ownWindow.on = change.on;      // at once: a second press before the answer means the opposite
  try {
    const r = await api(change ? "POST" : "GET", "/api/window/fullscreen", change);
    if (nr !== ownWindow.asked) return;      // asked again since: that answer counts
    ownWindow.is = r.window;
    ownWindow.on = r.on;
  } catch (e) {
    if (nr === ownWindow.asked) ownWindow.on = was;
    if (change) toast(e.message, "error");
  }
  renderFullscreen();
}
const fsElement = () => document.fullscreenElement || document.webkitFullscreenElement || null;
const fsSupported = () => !!(document.fullscreenEnabled || document.webkitFullscreenEnabled);
// Opened from the Home Screen there are no browser bars to hide.
const standalone = () => matchMedia("(display-mode: standalone), (display-mode: fullscreen)").matches
  || navigator.standalone === true;
// On a phone or tablet that is the whole screen already. On a computer or the Pi it is a window with no bars (kiosk.sh,
// the hub, a Mac), and that can be full screen by itself: opened so, or with F11. The page has no part in that and is
// told only by its display-mode. Asking for a size brings such a window back, as nothing else a page can do does.
const onPhoneHome = () => standalone() && (navigator.standalone !== undefined || /Android/.test(navigator.userAgent));
const LOCKED = new URLSearchParams(location.search).has("kiosk");      // kiosk.sh with no way out
const windowIsFull = () => !IN_FRAME && !IN_STUDIO && !LOCKED && !fsElement() && !ownWindow.is && !onPhoneHome() && matchMedia("(display-mode: fullscreen)").matches;
const WIN_KEY = "multicam.windowSize";
function keepWindowSize() {
  if (!IN_FRAME && !IN_STUDIO && !fsElement() && matchMedia("(display-mode: standalone)").matches) localStorage.setItem(WIN_KEY, `${outerWidth}x${outerHeight}`);
}
const keptWindowSize = () => (localStorage.getItem(WIN_KEY) || "").split("x").map(Number);
function leaveWindowFull() {
  const [w, h] = keptWindowSize();
  resizeTo(w >= 400 ? w : Math.round(screen.availWidth * 0.8), h >= 300 ? h : Math.round(screen.availHeight * 0.8));
}

async function enterFullscreen() {
  const root = document.documentElement;
  try {
    if (root.requestFullscreen) await root.requestFullscreen({ navigationUI: "hide" });
    else if (root.webkitRequestFullscreen) root.webkitRequestFullscreen();
  } catch (e) { /* refused: no tap behind it, or the browser said no */ }
}

async function exitFullscreen() {
  try {
    if (document.exitFullscreen) await document.exitFullscreen();
    else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
  } catch (e) { /* already out */ }
}

// Inside the prompter, only this frame would go full screen, over the prompter's own menus. A prompter that says it
// can (multicam-fullscreen-state) is asked to make its whole page full screen instead.
const hostFs = { known: false, on: false };
function fullscreenMessage(e) {
  if (!fromParent(e, "multicam-fullscreen-state")) return;
  hostFs.known = true;
  hostFs.on = e.data.on === true;
  renderFullscreen();
}

// The record button in the frame: the prompter does the rest. Starting, it first asks which freestyle, in a menu of
// its own that this frame would cover while it alone is full screen, so that ends first. Stopping asks nothing.
async function pressRecord() {
  if (!shoot.recording && !shoot.starting && fsElement()) await Promise.race([exitFullscreen(), new Promise((r) => setTimeout(r, 700))]);
  window.parent.postMessage({ type: "multicam-pad", action: "record", press: true }, "*");
}

function toggleFullscreen() {
  if (ownWindow.is) { ownWindowFull({ on: !ownWindow.on }); return; }
  if (hostFs.known && !fsElement()) { window.parent.postMessage({ type: "multicam-fullscreen", on: !hostFs.on }, "*"); return; }
  if (windowIsFull()) { leaveWindowFull(); return; }
  if (fsElement()) { localStorage.setItem(FS_KEY, "0"); exitFullscreen(); }
  else { localStorage.setItem(FS_KEY, "1"); enterFullscreen(); }
}

// Alt+Enter, on any page and whatever has the focus: it comes first and presses nothing else. As a section of Studio, all of
// Studio goes (in-studio.js); inside the prompter the prompter's page does, which may be in Studio itself.
addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || !e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (e.repeat || LOCKED) return;
  if (IN_FRAME) window.parent.postMessage({ type: "multicam-full-key" }, "*"); else toggleFullscreen();
}, true);

function renderFullscreen() {
  const on = !!fsElement() || hostFs.on || ownWindow.on || windowIsFull();
  document.documentElement.classList.toggle("is-fullscreen", on);
  for (const b of document.querySelectorAll(".full-btn")) {
    b.classList.toggle("hidden", LOCKED || (!ownWindow.is && !hostFs.known && (!fsSupported() || (onPhoneHome() && !on))));
    const label = (on ? "Exit full screen" : "Full screen") + (ownWindow.is ? " (F11 or Alt+Enter)" : "");
    b.setAttribute("aria-label", label);
    b.title = label;
    b.querySelector("use").setAttribute("href", on ? "#i-full-exit" : "#i-full");
  }
  fitTopbar();
}

function initFullscreen() {
  for (const b of document.querySelectorAll(".full-btn")) b.onclick = toggleFullscreen;
  const changed = () => {
    // Left with the system's own way out (Back on Android, the X or a swipe on iPad, Esc):
    // that's a choice too, so a reload won't put it back.
    if (!fsElement() && !document.hidden) localStorage.setItem(FS_KEY, "0");
    renderFullscreen();
  };
  document.addEventListener("fullscreenchange", changed);
  document.addEventListener("webkitfullscreenchange", changed);
  for (const mode of ["standalone", "fullscreen"]) matchMedia(`(display-mode: ${mode})`).addEventListener?.("change", renderFullscreen);
  addEventListener("resize", () => setTimeout(keepWindowSize, 500));
  // A browser keeps a window's size only when it is closed by hand, not when it is opened afresh (window.py)
  const [w, h] = keptWindowSize();
  if (!IN_FRAME && !onPhoneHome() && !ownWindow.is && matchMedia("(display-mode: standalone)").matches && w >= 400 && h >= 300
    && Math.abs(w - outerWidth) + Math.abs(h - outerHeight) > 40) resizeTo(w, h);
  renderFullscreen();
  if (ownWindow.is) {
    let wait;
    ownWindowFull();
    addEventListener("resize", () => { clearTimeout(wait); wait = setTimeout(ownWindowFull, 150); });   // changed from outside
    return;
  }
  // A page can only go full screen from a tap. After a reload (an update, the PC restarting),
  // the first tap anywhere puts it back if it was full screen before.
  if (fsSupported() && !standalone() && localStorage.getItem(FS_KEY) === "1") {
    const again = (e) => {
      document.removeEventListener("click", again, true);
      if (!hostFs.known && !fsElement() && !e.target.closest?.(".full-btn, #recAllBtn, #recFloat")) enterFullscreen();
    };
    document.addEventListener("click", again, true);
  }
}

// ---------------------------------------------------------------- wiring
// Another computer uses the cameras and lights: one at a time can.
function renderAway() {
  $("#awayBar").classList.toggle("hidden", !state.elsewhere);
  document.body.classList.toggle("away", !!state.elsewhere);
  setText($("#awayBar span"), `${state.elsewhere} uses the cameras and lights now.`);
}
async function useHere() {
  const btn = $("#awayBar button");
  btn.disabled = true;
  try {
    let said = await api("POST", "/api/setup/here", {});
    if (said.ask && await ask(said.ask, "Use them here")) said = await api("POST", "/api/setup/here", { force: true });
    if (said.wait) toast(said.wait);
    for (const note of said.notes || []) toast(note, "warning", 0);
  } catch (e) { toast(e.message, "error"); }
  btn.disabled = false;
}

function renderAll() {
  renderTop();
  renderAway();
  renderLive();   // the live bar, then the focus view or the grid
  if (!$("#manager").classList.contains("hidden")) renderCamList();
  renderCamSheet();
  if (!$("#toolSheet").classList.contains("hidden")) { renderPreviewRows(); renderHoldRows(); renderRotateRows(); }
}

// What Record all couldn't do, camera by camera ("Wide: Not connected, so it is not recording").
function recordProblems(e) {
  const said = Object.entries(e.data?.errors || {}).filter(([, why]) => why);
  if (!said.length) return e.message;
  return said.map(([id, why]) => `${state.cameras.find((c) => c.id === id)?.name || "A camera"}: ${why}`).join(". ");
}

async function init() {
  const types = loadDrivers();      // the buttons below work while it is still on its way

  $("#recAllBtn").onclick = async () => {
    if (PROMPTER_FILMS) return pressRecord();
    const anyRec = state.cameras.some((c) => c.state.recording && c.state.connected);
    try {
      await api("POST", "/api/record_all", { on: !anyRec });
    } catch (e) { toast(recordProblems(e), "error"); }
  };
  $("#awayBar button").onclick = useHere;
  $("#markBtn").onclick = doMark;
  $("#askYes").onclick = () => answer?.(true);
  $("#askNo").onclick = () => answer?.(false);
  $("#ask").onclick = (e) => { if (e.target.id === "ask") answer?.(false); };
  initCharge();
  $("#moreBtn").onclick = () => (moreOpen() ? closeMore() : openMore());
  document.addEventListener("pointerdown", (e) => { if (moreOpen() && !e.target.closest("#moreMenu, #moreBtn")) closeMore(); });
  $("#liveBtn").onclick = toggleLive;
  $("#logClose").onclick = closeLog;
  $("#logSheet").onclick = (e) => { if (e.target.id === "logSheet") closeLog(); };
  $("#camerasBtn").onclick = openManager;
  $("#managerClose").onclick = closeManager;
  $("#layoutBtn").onclick = cycleLayout;
  $("#backBtn").onclick = closeFocus;
  $("#focus").onclick = (e) => { if (e.target.id === "focus") closeFocus(); };
  $("#prevCam").onclick = () => stepFocus(-1);
  $("#nextCam").onclick = () => stepFocus(1);
  $("#focusRecBtn").onclick = () => { const c = focusCam(); if (c) unsureRec(c) && !c.state.connected ? settleCamera(c) : toggleRecord(c); };
  $("#focusImg").onclick = (e) => { if (state.focusId) focusAt(state.focusId, e.currentTarget, e.clientX, e.clientY); };
  $("#focusReset").onclick = () => { if (state.focusId) applySetting(state.focusId, "focus_reset", "1"); };
  $("#toolsBtn").onclick = () => openTools();
  $("#updateBtn").onclick = onUpdateClick;
  $("#toolSheetClose").onclick = closeTools;
  $("#toolSheet").onclick = (e) => { if (e.target.id === "toolSheet") closeTools(); };
  $("#focusLog").onclick = () => { if (!flipLut(state.focusId)) openTools(); };
  $("#lutFile").onchange = uploadLut;
  $("#tabs").onclick = (e) => {
    const tab = e.target.dataset.tab;
    if (tab) openTab(tab);
  };
  $("#copyBtn").onclick = openCopy;
  $("#copyClose").onclick = closeCopy;
  $("#copySheet").onclick = (e) => { if (e.target.id === "copySheet") closeCopy(); };
  $("#pickerClose").onclick = closePicker;
  $("#manager").onclick = (e) => { if (e.target.id === "manager") closeManager(); };
  $("#driverSelect").onchange = () => renderDriverFields();
  $("#camForm").onsubmit = saveCamera;
  $("#cancelEditBtn").onclick = resetForm;
  $("#discoverBtn").onclick = discover;
  $("#quickBackdrop").onclick = () => closeQuick();
  $("#quickClose").onclick = () => closeQuick(true);
  $("#quick").addEventListener("keydown", quickKeys);
  // A turned phone or a resized window moves the value it points at. (Not the on-screen keyboard: that
  // only changes the height, and it opens when you type a Kelvin value.)
  let lastWidth = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== lastWidth) closeQuick(); lastWidth = innerWidth; });
  initFullscreen();
  initClean();
  initFocusBar();
  initAim();
  // swipe left/right in focus view to change camera
  let x0 = null;
  $("#focusMeta").onclick = () => toast($("#focusMeta").title.replaceAll("\n", ". "));
  $("#tabs").addEventListener("scroll", hintTabs, { passive: true });
  new ResizeObserver(hintTabs).observe($("#tabs"));
  $("#focus").addEventListener("touchstart", (e) => { x0 = e.touches[0].clientX; }, { passive: true });
  $("#focus").addEventListener("touchend", (e) => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0;
    if (Math.abs(dx) > 80 && e.target.closest(".focus-view")) stepFocus(dx < 0 ? 1 : -1);
    x0 = null;
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "F11" && ownWindow.is) { e.preventDefault(); if (!e.repeat) toggleFullscreen(); return; }
    if (e.key === "Escape") {   // close whatever is on top
      if (answer) { answer(false); return; }
      if (moreOpen()) { closeMore(); return; }
      if (chargeOpen()) { closeCharge(); return; }
      if (state.quick) { e.preventDefault(); closeQuick(true); return; }
      if (focusBar.on && !document.querySelector(".sheet-backdrop:not(.hidden), #focus:not(.hidden)")) { e.preventDefault(); closeFocusBar(true); return; }
      const open = [["#guideSheet", closeGuides], ["#copySheet", closeCopy], ["#logSheet", closeLog], ["#sceneSheet", closeScenes], ["#lightSheet", closeLights], ["#kitSheet", closeKit], ["#toolSheet", closeTools],
        ["#manager", closeManager], ["#picker", closePicker]].find(([id]) => !$(id).classList.contains("hidden"));
      if (open) open[1](); else if (state.focusId) closeFocus(); else if (clean.cam) hideControls();
      else if (ownWindow.on && e.isTrusted) ownWindowFull({ on: false });   // the key itself, not a controller's B
      else if (windowIsFull() && e.isTrusted) leaveWindowFull();
      else closeNewestToast();
      return;
    }
    if (/^(INPUT|SELECT)$/.test(e.target.tagName)) return;
    // Live switching: 1-9 cut to that camera in the switcher
    if (liveOn() && !state.focusId && /^[1-9]$/.test(e.key) && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const cam = camsOn()[Number(e.key) - 1];
      if (cam) { e.preventDefault(); cardTap(cam.id); }
      return;
    }
    if (state.focusId && e.key === "ArrowRight") stepFocus(1);
    if (state.focusId && e.key === "ArrowLeft") stepFocus(-1);
  });
  setInterval(() => { tickTimers(); markAllFrozen(); markFps(); }, 500);
  setInterval(() => { if (state.switcher.pending) renderPending(); }, 200);
  setInterval(placeToasts, 300);   // what is in the corner changes with sheets, captions and layouts
  new ResizeObserver(fitTopbar).observe($(".topbar"));
  document.fonts?.ready.then(() => { fittedFor = ""; fitTopbar(); });
  const resized = new ResizeObserver(redrawAll);
  resized.observe($("#app"));
  resized.observe($("#grid"));   // the live bar and captions change its size, not the window's
  $("#legend").append(...FALSE_BANDS.filter(([, , name]) => name).map(([, c, name]) => el("span", {},
    el("i", { style: `background:rgb(${c.map((v) => Math.round(v * 255)).join(",")})` }), name)));
  initLights();
  initKit();
  initScenes();
  initBorrow();
  initStick();
  initShowMe();
  await types;
  connectWs();
  if (window.ONLY_SETTINGS) initSettingsPage();
  window.studioReady?.();
}

// Once every script of the page is there: they use each other's functions, and one can come late over Wi-Fi
document.addEventListener("DOMContentLoaded", init);
