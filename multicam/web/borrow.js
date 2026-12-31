// Cameras of other devices with Studio on them (docs/lending.md): "Add a camera" with those there are, and, on the device that has one,
// the question the first time another machine wants to use it, and a line at the top while one does.
"use strict";

const lend = { now: null, sheet: null, answering: "" };
/** Not on a relay box or in the practice, where adding a camera stays as it was. */
const borrows = () => !!lend.now && !PRACTICE;
/** How to speak of a machine: "the iPad", but "Desktop". The same words as in cameras/borrowed.py. */
const theMachine = (name) => (["iPad", "iPhone", "Pi", "Android tablet", "Android phone"].includes(name) ? `the ${name}` : name || "the other device");
/** The device a borrowed camera is on, or "". */
const onDevice = (cam) => (cam.driver === "borrowed" ? theMachine(cam.options?.machine_name) : "");
const kindLabel = (cam) => (onDevice(cam) ? `On ${onDevice(cam)}` : cam.driver_label);
const thisOne = () => (lend.now?.device && lend.now.device !== "computer" ? lend.now.device : "computer");

function takeLending(now) {
  lend.now = now || null;
  placeCamForm();
  renderLending();
}

// ---- On the device that has the camera
function renderLending() {
  const now = lend.now, own = !IN_STUDIO && !IN_FRAME && !PRACTICE;      // in Studio, its own page says it, over every section
  const ask = own ? now?.asks[0] : null, box = $("#lendAsk");
  box.classList.toggle("hidden", !ask);
  fill(box, [ask, lend.answering], () => (ask ? [el("div", { class: "sheet lend-ask" }, el("h2", { id: "lendAskTitle" }, `Let ${ask.name} use this ${thisOne()}’s cameras?`),
    el("p", {}, `${ask.name} will be able to see through them and record with them, whenever Studio is open on this ${thisOne()}. This ${thisOne()} always shows when that happens.`),
    el("p", {}, "You’re asked once. Change it in Settings, Cameras."),
    el("div", { class: "ask-buttons" }, [["Not now", "decline"], ["Allow", "allow"]].map(([words, what]) => el("button", { class: `btn big${what === "allow" ? " primary" : ""}`,
      ...(lend.answering ? { disabled: "" } : {}), onclick: () => answerLending(what, ask.id) }, words))))] : []));
  // While a camera is used there is always a line of it, even with the menus away
  const using = own ? [...new Map((now?.using || []).map((u) => [`${u.id}|${u.camera}`, u])).values()] : [];
  $("#lendBar").classList.toggle("hidden", !using.length);
  fill($("#lendBar"), using, () => using.map((u) => el("p", {}, u.recording ? el("span", { class: "badge rec" }, el("span", { class: "dot" }), el("span", { class: "lend-time", "data-since": state.recStart[u.camera] || "" }, sinceText(state.recStart[u.camera]))) : null,
    el("span", {}, `${u.name} is ${u.recording ? "recording with" : "using"} ${u.camera_name}`))));
  renderAllowed();
}
const sinceText = (since) => { const s = since ? Math.max(0, Math.floor((Date.now() - since) / 1000)) : 0; return [s >= 3600 ? Math.floor(s / 3600) : null, Math.floor(s / 60) % 60, s % 60].filter((x) => x !== null).map((x) => String(x).padStart(2, "0")).join(":"); };
setInterval(() => document.querySelectorAll(".lend-time").forEach((t) => setText(t, sinceText(Number(t.dataset.since)))), 500);

// How it is afterwards comes over the socket, as every change of it does
async function answerLending(what, id) {
  lend.answering = id;
  renderLending();
  try { await api("POST", "/api/lending", { do: what, id }); } catch (e) { toast(e.message, "error"); }
  lend.answering = "";
  renderLending();
}

/** Settings, Cameras: who was allowed. */
function renderAllowed() {
  const some = borrows() ? lend.now.allowed : [];
  $("#lendAllowed").classList.toggle("hidden", !some.length);
  fill($("#lendAllowed"), some, () => (some.length ? [el("h3", {}, `May use this ${thisOne()}’s cameras`), ...some.map((m) => el("div", { class: "lan-device" }, el("span", {}, m.name),
    el("button", { class: "btn quiet", "aria-label": `Remove ${m.name}`, onclick: async () => {
      if (await ask(`Stop ${m.name} from using the cameras here? What it uses now ends at once. It can ask again.`, "Remove", true)) answerLending("forget", m.id);
    } }, "Remove")))] : []));
}

// ---- Add a camera
/** The form is one and the same: on the "A new camera" side of the sheet, and in the list of cameras to change one. */
function placeCamForm() {
  const form = $("#camForm"), adding = borrows(), editing = !!state.editingId;
  $("#camAdd").classList.toggle("hidden", !adding || editing);
  form.classList.toggle("hidden", adding && !editing && !lend.sheet);
  const home = adding && lend.sheet && !editing ? $("#camSheetNew") : $("#camAdd").parentElement;
  if (form.parentElement !== home) home.append(form);
}

function openAddCamera(tab = "here") {
  if (!borrows()) return openManager();
  lend.from = document.activeElement;
  lend.sheet = { tab, machines: null, own: null, why: "", busy: "", problems: {} };
  resetForm();
  loadDrivers().then(() => { renderDriverFields(); lookHere(); });
  $("#camSheet").classList.remove("hidden");
  showCamTab(tab);
  $("#camSheet").focus({ preventScroll: true });
  lookOnDevices();
}
function shutAddCamera() {
  lend.sheet = null;
  $("#camSheet").classList.add("hidden");
  placeCamForm();
  if (lend.from?.isConnected) lend.from.focus({ preventScroll: true });
}
function showCamTab(tab) {
  lend.sheet.tab = tab;
  for (const b of document.querySelectorAll("#camSheet [data-cam-tab]")) { b.classList.toggle("on", b.dataset.camTab === tab); b.setAttribute("aria-pressed", String(b.dataset.camTab === tab)); }
  $("#camSheetHere").classList.toggle("hidden", tab !== "here");
  $("#camSheetNew").classList.toggle("hidden", tab !== "new");
  renderCamSheet();
}

/** What is plugged in here or built in. */
async function lookHere() {
  const sheet = lend.sheet, has = (id) => state.drivers.find((d) => d.id === id);
  if (!sheet) return;
  const own = [], lenses = has("device")?.fields.find((f) => f.type === "lens")?.lenses;
  if (has("device")) for (const side of lenses ? Object.keys(lenses) : [""]) own.push({ name: side ? `${side} camera` : "Its own camera", side, device: true });
  if (has("webcam")) {
    try { own.push(...(await api("GET", "/api/discover?driver=webcam")).found.map((c) => ({ name: c.name, webcam: c.device }))); } catch (e) { sheet.ownWhy = e.message; }
  }
  sheet.own = own;
  renderCamSheet();
}
/** The machines first, then what each of them has, as it answers. */
async function lookOnDevices() {
  const sheet = lend.sheet;
  try {
    const said = await api("GET", "/api/borrow");
    sheet.why = said.why || "";
    sheet.machines = said.machines;
  } catch (e) { Object.assign(sheet, { machines: [], why: e.message }); }
  renderCamSheet();
  await Promise.all(sheet.machines.map(async (m) => {
    try { Object.assign(m, await api("GET", `/api/borrow/${encodeURIComponent(m.id)}?name=${encodeURIComponent(m.name)}`)); }
    catch (e) { m.problem = /isn.t answering/.test(e.message) ? "not answering. Open Studio on it to use its cameras" : e.message; }
    if (lend.sheet === sheet) renderCamSheet();
  }));
}

const sideOf = (id) => (id.includes("@") ? id.slice(id.indexOf("@") + 1) : null);
function nameFor(machine, c) {
  const side = sideOf(c.id), name = side === null ? c.name : `${machine} ${side.toLowerCase()}`.trim();
  return state.cameras.some((x) => x.name === name) ? `${name}, ${machine}` : name;
}
async function addHere(key, entry) {
  const sheet = lend.sheet;
  sheet.busy = key;
  delete sheet.problems[key];
  renderCamSheet();
  try { await api("POST", "/api/cameras", entry); } catch (e) { sheet.problems[key] = e.message; }
  sheet.busy = "";
  if (lend.sheet === sheet) renderCamSheet();
}

function renderCamSheet() {
  const sheet = lend.sheet;
  if (!sheet) return;
  const listed = state.cameras.map((c) => [c.id, c.name, c.driver, c.options, c.state.connected, c.state.error, c.state.note, extraOf(c, "lens")?.value]);
  fill($("#camSheetHere"), [sheet.machines, sheet.own, sheet.ownWhy, sheet.why, sheet.busy, sheet.problems, listed], () => {
    const row = (key, name, hint, mine, entry) => {
      const problem = sheet.problems[key] || mine?.state.error;
      const says = problem || (mine && !mine.state.connected && mine.state.note) || (mine ? "" : hint);
      return el("div", { class: `room-near${mine || entry ? "" : " taken"}`, "data-key": key }, icon("camera"),
        el("div", { class: "room-near-says" }, el("strong", {}, name), says ? el("span", { class: problem ? "hint problem" : "hint", role: mine || problem ? "status" : null }, says) : null),
        mine ? el("span", { class: "room-near-done" }, el("span", { "aria-hidden": "true" }, "✓"), "In your list")
          : entry ? el("button", { class: "btn", "aria-label": `Add ${name}`, ...(sheet.busy ? { disabled: "" } : {}), onclick: () => addHere(key, entry) }, sheet.busy === key ? "Adding…" : "Add") : null);
    };
    const group = (name, about, rows) => el("section", { class: "cam-from" }, el("h3", {}, name, about ? el("span", {}, about) : null), rows.length ? el("div", { class: "room-found-box" }, rows) : null);
    const phone = state.cameras.filter((c) => c.driver === "device");
    const own = (sheet.own || []).map((c) => {
      if (c.webcam) {
        const mine = state.cameras.find((x) => x.driver === "webcam" && x.options?.device === c.webcam);
        return row(`webcam:${c.webcam}`, c.name, "Films are kept on this computer", mine, { driver: "webcam", name: c.name, options: { device: c.webcam } });
      }
      const mine = phone.find((x) => !c.side || (extraOf(x, "lens")?.value || x.options?.lens || "Front") === c.side);
      return row(`own:${c.side}`, c.name, phone.length ? "One of its cameras at a time, for now. Flip it on its picture" : "Films are kept here", mine,
        phone.length ? null : { driver: "device", name: `This ${thisOne()}`, options: c.side ? { lens: c.side } : {} });
    });
    const others = (sheet.machines || []).map((m) => group(m.name, m.problem || [m.power != null ? `${m.power}%` : "", m.cameras ? "on your Wi-Fi" : "looking for its cameras…"].filter(Boolean).join(", "),
      (m.cameras || []).map((c) => {
        const mine = state.cameras.find((x) => x.driver === "borrowed" && x.options?.machine_name === m.name && x.options?.camera === c.id);
        return row(`${m.id}/${c.id}`, c.name, c.note || (c.films ? `Films are kept on ${theMachine(m.name)}, then come here` : "Films are kept on its own card"), mine,
          c.free ? { driver: "borrowed", name: nameFor(m.name, c), options: { machine: m.id, machine_name: m.name, camera: c.id } } : null);
      })));
    return [
      own.length || !sheet.own || sheet.ownWhy ? group(`This ${thisOne()}`, sheet.own ? sheet.ownWhy || "" : "looking for cameras…", own) : null,
      ...others,
      sheet.machines && !sheet.machines.length ? el("p", { class: "hint" }, sheet.why || "To use the cameras of an iPad, a phone, a laptop or a Pi, open Studio on it and add it here, on Studio’s Home, with Add a device.") : null,
      sheet.machines?.length ? el("div", { class: "choices" }, el("button", { class: "btn quiet", onclick: () => { sheet.own = null; lookHere(); lookOnDevices(); } }, "Look again")) : null];
  });
}

function initBorrow() {
  $("#camAddBtn").onclick = () => openAddCamera();
  $("#camSheetClose").onclick = $("#camSheetDone").onclick = shutAddCamera;
  for (const b of document.querySelectorAll("#camSheet [data-cam-tab]")) b.onclick = () => showCamTab(b.dataset.camTab);
  $("#camSheet").addEventListener("click", (e) => { if (e.target.id === "camSheet") shutAddCamera(); });
  $("#camSheet").addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.stopPropagation(); shutAddCamera(); return; }
    if (e.key !== "Tab") return;
    const all = [...e.currentTarget.querySelectorAll("button:not([disabled]), input, select, a[href]")].filter((x) => x.offsetParent), first = all[0], last = all.at(-1);
    if (e.shiftKey && (document.activeElement === first || document.activeElement === e.currentTarget)) { e.preventDefault(); last?.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
  });
}
