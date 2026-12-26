// Kit that plug-ins control (kit/): the Kit sheet, and the bar under the cameras with the controls that matter while filming.
// The computer that runs Multicam talks to the devices; this only shows and asks.
"use strict";

const kit = { plugins: [], devices: [], pretend: false, setup: false, adding: "", changing: "", using: "" };
const kitOpen = () => !$("#kitSheet").classList.contains("hidden");
const KIT_AGAIN = 500;      // ms between two "still held" of a button: Multicam lets go by itself when they stop coming

function openKit() {
  $("#kitSheet").classList.remove("hidden");
  renderKit();
}
function closeKit() {
  $("#kitSheet").classList.add("hidden");
  Object.assign(kit, { setup: false, adding: "", changing: "" });
}
function takeKit(msg) {
  Object.assign(kit, { plugins: msg.plugins, devices: msg.devices, pretend: msg.pretend });
  $("#kitBtn").classList.toggle("hidden", PRACTICE || !(kit.plugins.length || kit.devices.length));
  fitTopbar();
  renderKitBar();
  if (kitOpen()) renderKit();
}
async function kitApi(method, path, body) {
  try { return await api(method, `/api/kit${path}`, body); } catch (e) { toast(e.message, "error"); return null; }
}

// ----- controls. A light's own ones use them too (lights.js)
const kitSending = new Map();
async function sendKit(id, key, value) {      // one message at a time for each control, always with the newest value
  const at = `${id}/${key}`;
  if (kitSending.has(at)) { kitSending.set(at, { value }); return; }
  kitSending.set(at, null);
  await kitApi("POST", `/${id}/set`, { key, value });
  const next = kitSending.get(at);
  kitSending.delete(at);
  if (next) sendKit(id, key, next.value);
}

function holdButton(d, c) {
  let timer = null;
  const end = () => {
    if (timer === null) return;
    clearInterval(timer);
    timer = null;
    button.classList.remove("on");
    removeEventListener("blur", end);
    sendKit(d.id, c.key, false);
  };
  const begin = () => {
    if (timer !== null) return;
    button.classList.add("on");
    sendKit(d.id, c.key, true);
    timer = setInterval(() => { if (button.isConnected && !document.hidden) sendKit(d.id, c.key, true); else end(); }, KIT_AGAIN);
    addEventListener("blur", end);
  };
  const isKey = (e) => e.key === "Enter" || e.key === " ";
  const button = el("button", { class: "btn hold", "data-key": c.key, title: "Hold it down",
    onpointerdown: (e) => { if (e.button) return; button.setPointerCapture?.(e.pointerId); begin(); },
    onpointerup: end, onpointercancel: end, onlostpointercapture: end, oncontextmenu: (e) => e.preventDefault(),
    onkeydown: (e) => { if (isKey(e)) { e.preventDefault(); if (!e.repeat) begin(); } }, onkeyup: (e) => { if (isKey(e)) end(); }, onblur: end }, c.label);
  return button;
}

function kitControl(d, c) {
  const name = `${d.name}: ${c.label}`;
  if (c.type === "button") return el("button", { class: "btn", "data-key": c.key, onclick: () => sendKit(d.id, c.key, true) }, c.label);
  if (c.type === "hold") return holdButton(d, c);
  if (c.type === "switch") return el("button", { class: "btn toggle", "data-key": c.key, "data-type": "switch", "aria-label": name,
    onclick: (e) => sendKit(d.id, c.key, e.currentTarget.getAttribute("aria-pressed") !== "true") }, c.label);
  if (c.type === "text") return el("p", { class: "kit-text" }, el("span", { class: "hint" }, c.label), el("b", { "data-key": c.key, "data-type": "text" }));
  if (c.type === "choice") return el("label", { class: "kit-choice" }, el("span", {}, c.label), el("select", { "data-key": c.key, "aria-label": name,
    onchange: (e) => sendKit(d.id, c.key, e.target.value) }, c.options.map((o) => el("option", { value: o }, o))));
  const value = el("output", {}), at = `${d.id}/${c.key}`;
  const input = el("input", { type: "range", min: c.min, max: c.max, step: c.step, "data-key": c.key, "data-unit": c.unit, "aria-label": name });
  input.oninput = () => {
    kit.using = at;
    setText(value, `${input.value}${c.unit}`);
    if (d.device !== "slider") sendKit(d.id, c.key, Number(input.value));      // a slider goes only where the finger lets go
  };
  input.onchange = () => { kit.using = ""; sendKit(d.id, c.key, Number(input.value)); };
  return el("label", { class: "light-slider" }, el("span", {}, c.label), input, value);
}

// What the device says now, put into controls that stay where they are
function showKitValues(box, d) {
  for (const e of box.querySelectorAll("[data-key]")) {
    const v = d.values[e.dataset.key];
    if (v === undefined || kit.using === `${d.id}/${e.dataset.key}`) continue;
    if (e.type === "range") { if (e.value !== String(v)) e.value = v; setText(e.nextElementSibling, `${v}${e.dataset.unit}`); }
    else if (e.tagName === "SELECT") { if (e !== document.activeElement) e.value = v; }
    else if (e.dataset.type === "switch") { e.classList.toggle("on", v === true); e.setAttribute("aria-pressed", String(v === true)); }
    else if (e.dataset.type === "text") setText(e, String(v));
  }
}

const kitStop = (d) => el("button", { class: "btn kit-stop", "aria-label": `Stop ${d.name}`, onclick: () => kitApi("POST", `/${d.id}/stop`, {}) }, icon("stop"), "Stop");
const KIT_SAYS = { off: "Its plug-in is switched off", starting: "Connecting…", away: "Not connected" };
const kitSays = (d) => (d.status === "ready" ? "" : d.problem || KIT_SAYS[d.status]);
function kitControls(d, only = () => true) {
  if (d.status !== "ready") return [];
  const some = d.controls.filter(only), press = (c) => ["button", "hold", "switch"].includes(c.type);
  const buttons = some.filter(press).map((c) => kitControl(d, c));
  return [...some.filter((c) => !press(c)).map((c) => kitControl(d, c)), buttons.length ? el("div", { class: "choices" }, buttons) : null];
}

// ----- the sheet
function kitCard(d) {
  const says = kitSays(d);
  return el("section", { class: "light-card kit-card", "data-device": d.id },
    el("div", { class: "light-head" }, el("div", {}, el("b", {}, d.name),
      says ? el("span", { class: "light-problem" }, says) : d.note || d.battery !== null
        ? el("span", { class: "hint" }, [d.note, d.battery !== null ? `Battery ${d.battery}%` : ""].filter(Boolean).join(" · ")) : null),
    d.can.includes("stop") && d.status === "ready" ? kitStop(d) : null),
    ...(kit.setup ? [el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => { kit.changing = d.id; renderKit(); } }, "Change"),
      el("button", { class: `btn toggle${d.beside ? " on" : ""}`, "aria-pressed": String(d.beside), onclick: () => kitApi("PATCH", `/${d.id}`, { beside: !d.beside }) }, "Show under the cameras"),
      el("button", { class: "btn", onclick: () => removeKit(d) }, "Remove"))] : kitControls(d)));
}
async function removeKit(d) {
  if (await ask(`Remove ${d.name}?`, "Remove")) kitApi("DELETE", `/${d.id}`);
}

/** Adding or changing something that a plug-in controls: its name, and what the plug-in needs to reach it. */
function kitForm(plugin, { name = "", options = {}, title, yes, done, save }) {
  const found = el("div", { class: "found" });
  const form = el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    const given = {};
    for (const f of plugin.fields) given[f.key] = form.elements[`kit-${f.key}`].value;
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    if (await save(form.elements.called.value, given)) done(); else button.disabled = false;
  } }, el("h3", {}, title), plugin.what ? el("p", { class: "hint" }, plugin.what) : null,
  el("label", {}, "Name", el("input", { name: "called", maxlength: 40, required: "", value: name, placeholder: "e.g. Slider" })),
  plugin.fields.map((f) => el("label", {}, f.label, el("input", { name: `kit-${f.key}`, type: f.secret ? "password" : "text", maxlength: 500, value: options[f.key] || "",
    placeholder: f.secret && title.startsWith("Change") ? "Left as it is" : f.placeholder, ...(f.key === "address" ? { required: "" } : {}) }))),
  plugin.how === "bluetooth" ? el("button", { class: "btn wide", type: "button", onclick: async (e) => {
    const button = e.currentTarget;
    button.disabled = true;
    setText(button, "Looking…");
    const answer = await kitApi("POST", "/find", { plugin: plugin.id });
    button.disabled = false;
    setText(button, "Find");
    if (!answer) return;
    found.replaceChildren(...answer.found.map((f) => el("button", { class: "btn", type: "button", onclick: () => {
      form.elements["kit-address"].value = f.address;
      if (!form.elements.called.value) form.elements.called.value = f.name.slice(0, 40);
    } }, `Use ${f.name}`)));
    if (!answer.found.length) found.append(el("p", { class: "hint" }, "Nothing found. Switch it on, bring it close, and close its own app on your phone."));
  } }, "Find") : null, found,
  el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: done }, "Cancel"),
    el("button", { class: "btn primary", type: "submit" }, yes)));
  return form;
}
function kitAdd() {
  const plugin = kit.plugins.find((p) => p.id === kit.adding);
  const others = kit.plugins.filter((p) => p.device !== "light");
  if (plugin) return [kitForm(plugin, { title: `Add with ${plugin.name}`, yes: "Add", done: () => { kit.adding = ""; renderKit(); },
    save: (name, options) => kitApi("POST", "", { plugin: plugin.id, name, options }) })];
  return [...others.map((p) => el("button", { class: "btn wide", onclick: () => { kit.adding = p.id; renderKit(); $("#kitAdd input")?.focus(); } }, icon("plus"), `Add with ${p.name}`)),
    el("p", { class: "hint" }, others.length ? "More come from plug-ins, which you can make with your own AI in GORILLAGEAR Studio, under Plug-ins."
      : "Switch on a plug-in for a slider or another device in GORILLAGEAR Studio, under Plug-ins.")];
}
function kitChange(d) {
  const plugin = kit.plugins.find((p) => p.id === d.plugin) || { fields: [], how: "none" };
  return kitForm(plugin, { name: d.name, options: d.options, title: `Change ${d.name}`, yes: "Save", done: () => { kit.changing = ""; renderKit(); },
    save: (name, options) => kitApi("PATCH", `/${d.id}`, plugin.id ? { name, options } : { name }) });
}

// Built again only when what there is has changed, never for a new value: nothing moves under a finger
const kitShape = (d) => [d.id, d.name, d.status, d.problem, d.note, d.battery, d.can, d.controls, d.beside];
function renderKit() {
  const any = kit.devices.length > 0, moving = kit.devices.filter((d) => d.status === "ready" && d.can.includes("stop"));
  fill($("#kitTop"), [any, kit.setup, kit.pretend, moving.length], () => any ? [el("div", { class: "choices" },
    moving.length > 1 ? el("button", { class: "btn kit-stop", onclick: () => kitApi("POST", "/stop", {}) }, icon("stop"), "Stop everything") : null,
    el("button", { class: `btn toggle${kit.setup ? " on" : ""}`, "aria-pressed": String(kit.setup),
      onclick: () => { Object.assign(kit, { setup: !kit.setup, changing: "", adding: "" }); renderKit(); } }, "Set up"),
    kit.pretend ? el("span", { class: "hint" }, "A demo: nothing is really connected") : null)] : []);
  const cards = $("#kitCards");
  kitEach(cards, kit.devices, (d) => [kitShape(d), kit.setup, kit.changing === d.id], (d) => (kit.setup && kit.changing === d.id ? kitChange(d) : kitCard(d)));
  fill($("#kitAdd"), [any, kit.setup, kit.adding, kit.plugins], () => !any || kit.setup ? kitAdd() : []);
}
/** One child for each device. One stays as it is until its shape changes; its values are put in each time. */
function kitEach(box, devices, shape, build) {
  const old = new Map([...box.children].map((e) => [e._id, e]));
  const now = devices.map((d) => {
    const key = JSON.stringify(shape(d)), was = old.get(d.id);
    if (was?._shape === key) return was;
    const made = build(d);
    made._id = d.id;
    made._shape = key;
    return made;
  });
  if (now.length !== box.children.length || now.some((e, i) => box.children[i] !== e)) box.replaceChildren(...now);
  now.forEach((e, i) => showKitValues(e, devices[i]));
}

// ----- under the cameras
function renderKitBar() {
  const some = IN_FRAME || PRACTICE ? [] : kit.devices.filter((d) => d.beside && d.status !== "off");
  $("#kitBar").classList.toggle("hidden", !some.length);
  $("#app").classList.toggle("kit-on", some.length > 0);
  const shape = (d) => [d.id, d.name, d.status, d.can, d.controls.filter((c) => c.main)];
  kitEach($("#kitBar"), some, shape, (d) => el("section", { class: "kit-row", "data-device": d.id, "aria-label": d.name },
    el("button", { class: "kit-name", title: "All its controls", onclick: openKit }, el("b", {}, d.name), d.status === "ready" ? null : el("span", { class: "light-problem" }, KIT_SAYS[d.status])),
    d.can.includes("stop") && d.status === "ready" ? kitStop(d) : null, ...kitControls(d, (c) => c.main)));
}

function initKit() {
  $("#kitBtn").onclick = openKit;
  $("#kitClose").onclick = closeKit;
  document.addEventListener("studio-shows", (e) => { if (e.detail === "lights" && kitOpen()) closeKit(); });
  $("#kitSheet").onclick = (e) => { if (e.target.id === "kitSheet") closeKit(); };
}
