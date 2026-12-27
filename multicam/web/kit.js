// Kit that plug-ins control (kit/): the Kit sheet, and the bar under the cameras with the controls that matter while filming.
// The computer that runs Multicam talks to the devices; this only shows and asks.
"use strict";

const kit = { plugins: [], devices: [], moves: [], planning: false, pretend: false, setup: false, adding: "", changing: "", using: "" };
const kitOpen = () => !$("#kitSheet").classList.contains("hidden");
const KIT_AGAIN = 500;      // ms between two "still held" of a button: Multicam lets go by itself when they stop coming

function openKit() {
  $("#kitSheet").classList.remove("hidden");
  renderKit();
}
function closeKit() {
  $("#kitSheet").classList.add("hidden");
  Object.assign(kit, { setup: false, adding: "", changing: "", planning: false });
}
const onStick = () => JSON.stringify(kit.devices.map((d) => [d.camera, kitMoves(d)]));      // which cameras have a joystick
function takeKit(msg) {
  const before = onStick();
  Object.assign(kit, { plugins: msg.plugins, devices: msg.devices, moves: msg.moves || [], live: msg.live, pretend: msg.pretend });
  for (const m of kit.moves) if (m.leg) m.leg.since = performance.now() - m.leg.gone * 1000;      // when it set off, by this screen's own clock
  $("#kitBtn").classList.toggle("hidden", PRACTICE || !(kit.plugins.length || kit.devices.length));
  fitTopbar();
  renderKitBar();
  if (kitOpen()) renderKit();
  if (onStick() !== before) renderAll();
  placeStick();
}
const kitApi = (method, path, body) => kitAsk(method, `/api/kit${path}`, body);
const moveApi = (method, path, body) => kitAsk(method, `/api/moves${path}`, body);
async function kitAsk(method, path, body) {
  try { return await api(method, path, body); } catch (e) {
    if (!e.data?.live) { toast(e.message, "error"); return null; }
    // What is held (a button, the joystick) was let go of to answer, so that is for the person to press again
    return await liveQuestion(e.data) && !/\/(jog|drive)$/.test(path) ? kitAsk(method, path, body) : null;
  }
}
/** "This camera is live": to another one first, or move it all the same. False: neither. */
let liveAsking = false;
async function liveQuestion({ live, cameras }) {
  if (liveAsking) return false;
  liveAsking = true;
  try {
    const to = await ask(`${live.name} is live. ${cameras.length ? "Go to another camera before it moves?" : "Move it all the same?"}`, "Move it live", false,
      cameras.map((c) => [`Go to ${c.name}`, c.id]));
    if (to === false) return false;
    await api("POST", "/api/kit/live", { camera: live.id, to: to === true ? null : to });
    return true;
  } catch (e) { toast(e.message, "error"); return false; } finally { liveAsking = false; }
}
const LIVE_CHOICES = [["ask", "Ask me first"], ["cut", "Go to another camera first"], ["never", "Don’t move it"], ["move", "Just move it"]];
function kitLive() {
  const select = el("select", { "aria-label": "Moving a camera that is live", onchange: (e) => kitApi("PATCH", "", { live: e.target.value }) },
    LIVE_CHOICES.map(([value, label]) => el("option", { value }, label)));
  select.value = kit.live;
  return el("section", { class: "light-card kit-live" }, el("label", { class: "kit-choice" }, el("span", {}, "Moving a camera that’s live"), select),
    el("p", { class: "hint" }, "For when live switching is on. Stop always works. A move with keyframes still goes to another camera just before it turns round."));
}

// ----- controls. A light's own ones use them too (lights.js)
const kitSending = new Map();
async function oneByOne(at, send) {      // one message at a time for each control, always with the newest value
  if (kitSending.has(at)) { kitSending.set(at, send); return; }
  kitSending.set(at, null);
  await send();
  const next = kitSending.get(at);
  kitSending.delete(at);
  if (next) oneByOne(at, next);
}
const sendKit = (id, key, value) => oneByOne(`${id}/${key}`, () => kitApi("POST", `/${id}/set`, { key, value }));

/** A button that does something for as long as it is held. say(true) again and again, say(false) at the end. */
function holdButton(label, say, attrs = {}) {
  let timer = null;
  const end = () => {
    if (timer === null) return;
    clearInterval(timer);
    timer = null;
    button.classList.remove("on");
    removeEventListener("blur", end);
    say(false);
  };
  const begin = () => {
    if (timer !== null) return;
    button.classList.add("on");
    say(true);
    timer = setInterval(() => { if (button.isConnected && !document.hidden) say(true); else end(); }, KIT_AGAIN);
    addEventListener("blur", end);
  };
  const isKey = (e) => e.key === "Enter" || e.key === " ";
  const button = el("button", { class: "btn hold", title: "Hold it down", ...attrs,
    onpointerdown: (e) => { if (e.button) return; button.setPointerCapture?.(e.pointerId); begin(); },
    onpointerup: end, onpointercancel: end, onlostpointercapture: end, oncontextmenu: (e) => e.preventDefault(),
    onkeydown: (e) => { if (isKey(e)) { e.preventDefault(); if (!e.repeat) begin(); } }, onkeyup: (e) => { if (isKey(e)) end(); }, onblur: end }, label);
  return button;
}

function kitControl(d, c) {
  const name = `${d.name}: ${c.label}`;
  if (c.type === "button") return el("button", { class: "btn", "data-key": c.key, onclick: () => sendKit(d.id, c.key, true) }, c.label);
  if (c.type === "hold") return holdButton(c.label, (on) => sendKit(d.id, c.key, on), { "data-key": c.key });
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
    if (!["slider", "gimbal"].includes(d.device)) sendKit(d.id, c.key, Number(input.value));      // what moves goes only where the finger lets go
  };
  input.onchange = () => { kit.using = ""; sendKit(d.id, c.key, Number(input.value)); };
  return el("label", { class: "light-slider" }, el("span", {}, c.label), input, value);
}

// ----- what moves: where it is on each axis, and two buttons to hold. Multicam works out the rest (kit/moves.py)
const axisSays = (a, v) => (v === undefined ? "–" : `${Number.isInteger(v) ? v : v.toFixed(1)}${a.unit}`);
const jog = (d, a, way) => holdButton(way > 0 ? "+" : "−", (on) => oneByOne(`${d.id} jog`, () => kitApi("POST", `/${d.id}/jog`, { axis: a.key, way, on })),
  { class: "btn hold jog", "aria-label": `${d.name}: ${a.label} ${way > 0 ? "+" : "−"}`, "data-jog": `${a.key} ${way}` });
function axisSlider(d, a) {
  const at = `${d.id} ${a.key}`, value = el("output", {});
  const input = el("input", { type: "range", min: a.min, max: a.max, step: "any", "data-axis": a.key, "aria-label": `${d.name}: ${a.label}` });
  input._axis = a;
  input.oninput = () => { kit.using = at; setText(value, axisSays(a, Math.round(Number(input.value) * 10) / 10)); };
  input.onchange = () => { kit.using = ""; oneByOne(at, () => kitApi("POST", `/${d.id}/go`, { to: { [a.key]: Number(input.value) } })); };
  return el("div", { class: "axis" }, jog(d, a, -1), el("label", { class: "light-slider" }, el("span", {}, a.label), input, value), jog(d, a, 1));
}
function axisButtons(d, a) {      // for several of them side by side
  const value = el("output", { "data-axis": a.key });
  value._axis = a;
  return el("div", { class: "axis small" }, jog(d, a, -1), el("span", {}, a.label, value), jog(d, a, 1));
}
function speedSlider(d) {
  const at = `${d.id} speed`, value = el("output", {});
  const input = el("input", { type: "range", min: 2, max: 100, step: 1, "data-speed": "", "aria-label": `${d.name}: speed` });
  input.oninput = () => { kit.using = at; setText(value, `${input.value}%`); };
  input.onchange = () => { kit.using = ""; oneByOne(at, () => kitApi("PATCH", `/${d.id}`, { speed: Number(input.value) })); };
  return el("label", { class: "light-slider" }, el("span", {}, "Speed"), input, value);
}
const kitMoves = (d) => d.status === "ready" && d.can.includes("move") && d.axes.length > 0;

// What the device says now, put into controls that stay where they are
function showKitValues(box, d) {
  for (const e of box.querySelectorAll("[data-axis]")) {
    const v = d.at[e.dataset.axis];
    if (v === undefined || kit.using === `${d.id} ${e.dataset.axis}`) continue;
    if (e.tagName === "INPUT") { e.value = v; setText(e.nextElementSibling, axisSays(e._axis, v)); } else setText(e, axisSays(e._axis, v));
  }
  const speed = box.querySelector("[data-speed]");
  if (speed && kit.using !== `${d.id} speed`) { speed.value = d.speed; setText(speed.nextElementSibling, `${d.speed}%`); }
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
      el("button", { class: "btn", onclick: () => removeKit(d) }, "Remove")), d.device === "slider" || d.device === "gimbal" || d.axes.length ? kitCamera(d) : null].filter(Boolean)
      : [...(kitMoves(d) ? [...d.axes.map((a) => axisSlider(d, a)), speedSlider(d)] : []), ...kitControls(d)].filter(Boolean)));
}
function kitCamera(d) {
  const cams = state.cameras.map((c) => el("option", { value: c.id }, c.name)), select = el("select", { "aria-label": `Camera on ${d.name}`,
    onchange: (e) => kitApi("PATCH", `/${d.id}`, { camera: e.target.value }) }, el("option", { value: "" }, "None"), cams);
  select.value = state.cameras.some((c) => c.id === d.camera) ? d.camera : "";
  return el("div", {}, el("label", { class: "kit-choice" }, el("span", {}, "Camera on it"), select),
    el("p", { class: "hint" }, "It gets a joystick button on its picture."));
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

// ----- moves: keyframes that take one or more of them along
const secondsSay = (s) => `${Math.round(s * 10) / 10} s`;
const moveSays = (m) => (m.playing !== null ? `Playing: keyframe ${m.playing + 1} of ${m.frames.length}` : m.frames.length < 2 ? "Put everything where you want it, then add a keyframe. It needs two or more."
  : `${m.frames.length} keyframes, ${m.back ? "there and back, " : ""}${m.runs ? m.runs === 1 ? "once" : `${m.runs} times` : "on repeat"}`);
const playButton = (m) => (m.playing !== null ? el("button", { class: "btn kit-stop", onclick: () => moveApi("POST", `/${m.id}/stop`, {}) }, icon("stop"), "Stop")
  : el("button", { class: "btn primary", disabled: m.frames.length < 2 ? "" : null, onclick: () => moveApi("POST", `/${m.id}/play`, {}) }, "Play"));
function frameSays(m, f) {
  return m.devices.map((id) => {
    const d = kit.devices.find((x) => x.id === id), at = f.at[id] || {};
    const where = d?.axes.length ? d.axes.filter((a) => a.key in at).map((a) => `${d.axes.length > 1 ? `${a.label.toLowerCase()} ` : ""}${axisSays(a, Math.round(at[a.key] * 10) / 10)}`) : [];
    return `${d ? d.name : "Removed"}${where.length ? `: ${where.join(", ")}` : ""}`;
  }).join(" · ");
}
function frameRow(m, f, i) {
  const send = (what) => moveApi("POST", `/${m.id}/frame`, { frame: i, ...what }), busy = m.playing !== null ? "" : null;
  const box = (key, label, min) => el("label", {}, label, el("input", { type: "number", inputmode: "decimal", min, max: 600, step: "any", value: f[key], disabled: busy, "data-frame": key,
    onchange: (e) => { if (e.target.value !== "") send({ [key]: Number(e.target.value) }); } }), "s");
  const least = i ? f.least : 0;
  return el("li", { class: m.playing === i ? "on" : "" },
    el("div", { class: "frame-where" }, el("b", {}, `${i + 1}`), el("span", {}, frameSays(m, f))),
    el("div", { class: "frame-times" }, i ? box("seconds", "Takes", 0.2) : null, box("hold", "Pause", 0),
      least > (f.seconds * 100) / m.pace ? el("span", { class: "hint" }, `As fast as it can: ${secondsSay(least)}`) : null),
    el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => moveApi("POST", `/${m.id}/go`, { frame: i }) }, "Go"),
      el("button", { class: "btn", disabled: busy, onclick: () => send({ here: true }) }, "Set to here"),
      el("button", { class: "btn", disabled: busy, "aria-label": `Remove keyframe ${i + 1}`, onclick: () => send({ remove: true }) }, "Remove")));
}
function moveCard(m) {
  const busy = m.playing !== null ? "" : null, value = el("output", {}, `${m.pace}%`), pace = el("input", { type: "range", min: 25, max: 400, step: 5, "aria-label": `${m.name}: pace` });
  pace.value = m.pace;
  pace.oninput = () => { kit.using = `${m.id} pace`; setText(value, `${pace.value}%`); };
  pace.onchange = () => { kit.using = ""; moveApi("PATCH", `/${m.id}`, { pace: Number(pace.value) }); };
  return el("section", { class: "light-card move-card", "data-move": m.id },
    el("div", { class: "light-head" }, el("div", {}, el("b", {}, m.name), m.problem ? el("span", { class: "light-problem" }, m.problem) : el("span", { class: "hint" }, moveSays(m))), playButton(m)),
    m.frames.length ? el("ol", { class: "frames" }, m.frames.map((f, i) => frameRow(m, f, i))) : null,
    m.frames.length > 1 ? el("label", { class: "light-slider" }, el("span", {}, "Pace"), pace, value) : null,
    el("div", { class: "choices" }, el("button", { class: "btn", disabled: busy, onclick: () => moveApi("POST", `/${m.id}/frame`, {}) }, icon("plus"), "Keyframe here"),
      el("button", { class: `btn toggle${m.back ? " on" : ""}`, "aria-pressed": String(m.back),
        onclick: () => moveApi("PATCH", `/${m.id}`, { back: !m.back }) }, "There and back"), runsChoice(m),
      kit.setup ? el("button", { class: "btn", onclick: async () => { if (await ask(`Remove ${m.name}?`, "Remove")) moveApi("DELETE", `/${m.id}`); } }, "Remove move") : null));
}
function newMove(movers) {
  const done = () => { kit.planning = false; renderKit(); };
  return el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    const devices = [...e.target.querySelectorAll(":checked")].map((c) => c.value);
    if (await moveApi("POST", "", { name: e.target.elements.move.value, devices })) done();
  } }, el("h3", {}, "New move"), el("label", {}, "Name", el("input", { name: "move", maxlength: 40, required: "", placeholder: "e.g. Slow slide" })),
  el("fieldset", { class: "move-with" }, el("legend", {}, "What moves in it"), movers.map((d) => el("label", {},
    el("input", { type: "checkbox", value: d.id, ...(movers.length === 1 ? { checked: "" } : {}) }), d.name))),
  el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: done }, "Cancel"), el("button", { class: "btn primary", type: "submit" }, "Make it")));
}
function renderMoves() {
  const movers = kit.devices.filter(kitMoves), some = movers.length > 0 || kit.moves.length > 0;
  $("#kitMoves").classList.toggle("hidden", !some);
  kitEach($("#kitMoveCards"), kit.moves, (m) => [m, kit.setup, m.devices.map((id) => { const d = kit.devices.find((x) => x.id === id); return d && [d.name, d.axes]; })], moveCard);
  fill($("#kitMoveAdd"), [kit.planning, movers.map((d) => [d.id, d.name])], () => (kit.planning ? [newMove(movers)]
    : movers.length ? [el("button", { class: "btn wide", onclick: () => { kit.planning = true; renderKit(); $("#kitMoveAdd input").focus(); } }, icon("plus"), "New move")] : []));
}

// Built again only when what there is has changed, never for a new value: nothing moves under a finger
const kitShape = (d) => [d.id, d.name, d.status, d.problem, d.note, d.battery, d.can, d.controls, d.beside, d.axes, d.camera, kit.setup && state.cameras.map((c) => [c.id, c.name])];
function renderKit() {
  const any = kit.devices.length > 0, moving = kit.devices.filter((d) => d.status === "ready" && d.can.includes("stop"));
  const lives = kit.setup && kit.devices.some((d) => d.axes.length);
  fill($("#kitTop"), [any, kit.setup, kit.pretend, moving.length, lives && kit.live], () => any ? [el("div", { class: "choices" },
    moving.length > 1 ? el("button", { class: "btn kit-stop", onclick: () => kitApi("POST", "/stop", {}) }, icon("stop"), "Stop everything") : null,
    el("button", { class: `btn toggle${kit.setup ? " on" : ""}`, "aria-pressed": String(kit.setup),
      onclick: () => { Object.assign(kit, { setup: !kit.setup, changing: "", adding: "" }); renderKit(); } }, "Set up"),
    kit.pretend ? el("span", { class: "hint" }, "A demo: nothing is really connected") : null), lives ? kitLive() : null].filter(Boolean) : []);
  const cards = $("#kitCards");
  kitEach(cards, kit.devices, (d) => [kitShape(d), kit.setup, kit.changing === d.id], (d) => (kit.setup && kit.changing === d.id ? kitChange(d) : kitCard(d)));
  fill($("#kitAdd"), [any, kit.setup, kit.adding, kit.plugins], () => !any || kit.setup ? kitAdd() : []);
  renderMoves();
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
  now.forEach((e, i) => { if (devices[i].at) showKitValues(e, devices[i]); });
}

// ----- under the cameras
function renderKitBar() {
  const some = IN_FRAME || PRACTICE ? [] : kit.devices.filter((d) => d.beside && d.status !== "off");
  const moves = some.length ? kit.moves.filter((m) => m.frames.length > 1) : [];
  $("#kitBar").classList.toggle("hidden", !some.length);
  $("#app").classList.toggle("kit-on", some.length > 0);
  const shape = (d) => (d.id === "all" ? "all" : d.moves ? d.moves.map((m) => [m.id, m.name, m.playing !== null]) : [d.id, d.name, d.status, d.can, d.axes, d.controls.filter((c) => c.main)]);
  const all = some.filter((d) => d.status === "ready" && d.can.includes("stop")).length > 1;
  kitEach($("#kitBar"), [...(all ? [{ id: "all" }] : []), ...(moves.length ? [{ id: "moves", moves }] : []), ...some], shape, (d) => (d.id === "all" ? stopAll() : d.moves ? movesRow(d.moves) : el("section", { class: "kit-row", "data-device": d.id, "aria-label": d.name },
    el("button", { class: "kit-name", title: "All its controls", onclick: openKit }, el("b", {}, d.name), d.status === "ready" ? null : el("span", { class: "light-problem" }, KIT_SAYS[d.status])),
    d.can.includes("stop") && d.status === "ready" ? kitStop(d) : null,
    ...(kitMoves(d) ? d.axes.length === 1 ? [axisSlider(d, d.axes[0])] : [el("div", { class: "choices" }, d.axes.map((a) => axisButtons(d, a)))] : []), ...kitControls(d, (c) => c.main))));
}
const stopAll = () => el("button", { class: "btn kit-stop kit-all", "aria-label": "Stop everything", onclick: () => kitApi("POST", "/stop", {}) }, icon("stop"), el("span", {}, "Stop all"));
const movesRow = (moves) => el("section", { class: "kit-row kit-moves", "aria-label": "Moves" }, el("button", { class: "kit-name", title: "All the moves", onclick: openKit }, el("b", {}, "Moves")),
  el("div", { class: "choices" }, moves.map((m) => (m.playing !== null ? el("button", { class: "btn kit-stop", "aria-label": `Stop ${m.name}`, onclick: () => moveApi("POST", `/${m.id}/stop`, {}) }, icon("stop"), m.name)
    : el("button", { class: "btn", "aria-label": `Play ${m.name}`, onclick: () => moveApi("POST", `/${m.id}/play`, {}) }, m.name)))));

function initKit() {
  $("#kitBtn").onclick = openKit;
  $("#kitClose").onclick = closeKit;
  document.addEventListener("studio-shows", (e) => { if (e.detail === "lights" && kitOpen()) closeKit(); });
  $("#kitSheet").onclick = (e) => { if (e.target.id === "kitSheet") closeKit(); };
}
