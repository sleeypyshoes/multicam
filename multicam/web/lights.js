// Studio lights: the Lights sheet. Every light with its controls, looks to bring back, and adding a light.
// The computer that runs Multicam talks to the lights (lights.py); this only shows and asks.
"use strict";

const studio = { lights: [], looks: [], batteries: [], low: null, doing: "", pretend: false, plugins: [], found: null, adding: null, withPlugin: "", naming: false, setup: false, dragging: "",
  animations: [], animation: null, places: {}, back: 0,      // what shows.js draws
  home: null, homeOpen: false, homeKey: false, homeFound: null, homeBusy: "" };      // Home Assistant: {linked, url, problem}, and what is open of its part
const lightsOpen = () => !$("#lightSheet").classList.contains("hidden");

function openLights() {
  $("#lightSheet").classList.remove("hidden");
  renderLights();
  if (studio.lights.length) api("POST", "/api/lights/check").catch((e) => toast(e.message, "error"));
  if (studio.batteries.length) api("POST", "/api/batteries/check").catch((e) => toast(e.message, "error"));
}
function closeLights() {
  if (window.ONLY_SETTINGS) return;
  $("#lightSheet").classList.add("hidden");
  Object.assign(studio, { found: null, adding: null, withPlugin: "", naming: false, setup: false, dragging: "", homeOpen: false, homeKey: false, homeFound: null });
}
function takeLights(msg) {
  Object.assign(studio, { lights: msg.lights, looks: msg.looks, batteries: msg.batteries, doing: msg.doing, pretend: msg.pretend, plugins: msg.plugins || [], home: msg.home || null,
    animations: msg.animations || [], animation: msg.animation || null, places: msg.places || {}, back: msg.back || 0 });
  // Said once when a battery gets low, on every page, and which battery that is: it may be on a shelf, far from any screen.
  // Those already low when the page opens only show here. One that isn't heard for a while and comes back as low was said already
  const was = studio.low;
  if (was) for (const b of studio.batteries) if (b.low && !was.includes(b.id)) toast(`${b.name}, a SmallRig V-lock battery, is low: ${b.percent}%. This isn't the battery of this device or of a camera`, "error");
  studio.low = studio.batteries.filter((b) => b.low || b.missed && was?.includes(b.id)).map((b) => b.id);
  if (lightsOpen()) renderLights();
}
async function lightsApi(method, path, body) {
  try { return await api(method, path, body); } catch (e) { toast(e.message, "error"); return null; }
}

// What a slider's track looks like: the light it gives, so these are colours of light, not of the app
const warmth = (k) => {   // Tanner Helland's fit of the colour of a black body
  const t = k / 100, c = (v) => Math.round(Math.min(255, Math.max(0, v)));
  return `rgb(${t <= 66 ? 255 : c(329.7 * (t - 60) ** -0.1332)},${c(t <= 66 ? 99.47 * Math.log(t) - 161.1 : 288.1 * (t - 60) ** -0.0755)},${
    t >= 66 ? 255 : c(138.5 * Math.log(t - 10) - 305)})`;
};
const TRACKS = {
  kelvin: (light) => { const [a, b] = light.kelvin_range; return [0, 1, 2, 3, 4].map((i) => warmth(a + (b - a) * i / 4)); },
  hue: () => [0, 60, 120, 180, 240, 300, 360].map((h) => `hsl(${h} 100% 50%)`),
  saturation: (light) => ["hsl(0 0% 100%)", `hsl(${light.state.hue} 100% 50%)`],
};

// While a slider moves, one message at a time, always with the newest value
const sending = new Map();
async function sendLight(id, change) {
  const waiting = sending.get(id);
  if (waiting) { Object.assign(waiting, change, waiting.effect && change.effect ? { effect: { ...waiting.effect, ...change.effect } } : {}); return; }
  const next = {};
  sending.set(id, next);
  await lightsApi("POST", `/api/lights/${id}/state`, change);
  sending.delete(id);
  if (Object.keys(next).length) sendLight(id, next);
}

function lightSlider(light, key, label, low, high, step, unit) {
  const value = el("output", {}), input = el("input", { type: "range", min: low, max: high, step, "aria-label": `${light.name}: ${label}`, "data-key": key });
  const show = () => setText(value, `${input.value}${unit}`);
  input.value = light.state[key];
  show();
  if (TRACKS[key]) { input.classList.add("coloured"); input.style.setProperty("--track", `linear-gradient(to right, ${TRACKS[key](light).join(", ")})`); }
  input.oninput = () => { studio.dragging = light.id; show(); sendLight(light.id, { [key]: Number(input.value) }); };
  input.onchange = () => { studio.dragging = ""; };
  return el("label", { class: "light-slider" }, el("span", {}, label), input, value);
}

const LIGHT_SAYS = { ok: "", "": "Not checked yet" };
function lightCard(light) {
  const s = light.state, set = (change) => () => sendLight(light.id, change);
  const says = light.problem || LIGHT_SAYS[light.status] || (studio.animation?.lights.includes(light.id) ? "Moving with the others" : "");
  const card = el("section", { class: `light-card${s.on ? "" : " off"}`, "data-light": light.id },
    el("div", { class: "light-head" }, el("div", {}, el("b", {}, light.name), says ? el("span", { class: light.problem ? "light-problem" : "hint" }, says) : null),
      el("button", { class: `btn toggle${s.on ? " on" : ""}`, "aria-pressed": String(s.on), "aria-label": `${light.name}: ${s.on ? "on" : "off"}`,
        onclick: set({ on: !s.on }) }, icon("power"), s.on ? "On" : "Off")));
  if (studio.setup) {
    card.append(el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => renameLight(light) }, "Change"),
      el("button", { class: "btn", onclick: () => removeLight(light) }, "Remove")), ...[cutPart(light)].filter(Boolean));
    return card;
  }
  if (light.kind === "colour") card.append(el("div", { class: "choices light-mode" }, [["White", "white"], ["Colour", "colour"]].map(([name, mode]) =>
    el("button", { class: `btn toggle${s.mode === mode ? " on" : ""}`, "aria-pressed": String(s.mode === mode), onclick: set({ mode, on: true }) }, name))));
  if (light.kind !== "switch") card.append(lightSlider(light, "brightness", "Brightness", 0, 100, 1, "%"));
  if (light.kind === "switch" || light.kind === "dim") return card;
  if (s.mode === "colour") card.append(lightSlider(light, "hue", "Colour", 0, 360, 1, "°"), lightSlider(light, "saturation", "Strength", 0, 100, 1, "%"));
  else card.append(lightSlider(light, "kelvin", "Warm to cool", ...light.kelvin_range, 100, "K"));
  if (light.strip?.taken_over) card.append(el("span", { class: "hint" }, "Another program on your network is sending this strip its colours now, so it shows those and not what you choose here."));
  card.append(...effectPart(light));
  if (light.kit) {      // what its plug-in can do more
    if (light.kit.note) card.append(el("span", { class: "hint" }, light.kit.note));
    card.append(...kitControls(light.kit).filter(Boolean));
    showKitValues(card, { ...light.kit, id: light.kit.id, values: Object.fromEntries(light.kit.controls.map((c) => [c.key, light.kit.values[c.key]])) });
  }
  return card;
}

function lookRows() {
  const projects = [...new Set(studio.looks.map((l) => l.project))].sort((a, b) => a.localeCompare(b));
  return projects.map((project) => el("div", { class: "look-group" }, el("span", { class: "hint" }, project || (projects.length > 1 ? "For any project" : "")),
    el("div", { class: changingLooks() ? "light-cards" : "choices" }, studio.looks.filter((l) => l.project === project).map((look) => changingLooks() ? lookCard(look)
      : el("button", { class: "btn", onclick: () => lightsApi("POST", `/api/looks/${look.id}/use`, { seconds: lookSeconds() }) }, look.name)))));
}
// How slowly a look comes when it is pressed here: this screen's own choice
const LOOK_TIMES = [["0", "At once"], ["1", "Over 1 second"], ["3", "Over 3 seconds"], ["5", "Over 5 seconds"], ["10", "Over 10 seconds"], ["30", "Over 30 seconds"]];
function lookSeconds() { try { return Number(localStorage.getItem("lookSeconds")) || 0; } catch { return 0; } }
const lookTime = () => choiceOf("Looks come", LOOK_TIMES, String(lookSeconds()), (s) => { try { localStorage.setItem("lookSeconds", s); } catch { /* a private window: at once, as before */ } });
const changingLooks = () => studio.setup || studio.looksOpen;
function lookCard(look) {
  return el("section", { class: "light-card" },
    nameForm(look, (body) => lightsApi("PATCH", `/api/looks/${look.id}`, body)),
    el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => lookAgain(look) }, "Save again as it is now"),
      el("button", { class: "btn", "aria-label": `Archive the look ${look.name}`, onclick: () => removeLook(look, true) }, "Archive"),
      el("button", { class: "btn", "aria-label": `Delete the look ${look.name}`, onclick: () => removeLook(look) }, "Delete")));
}
/** The name and the project of a look or a scene, to change. */
function nameForm(thing, change) {
  return el("form", { class: "scene-rename", autocomplete: "off", onsubmit: async (e) => { e.preventDefault(); if (await change({ name: e.target.elements.name.value, project: e.target.elements.project.value })) toast("Renamed", "ok"); } },
    el("input", { name: "name", maxlength: 40, required: "", value: thing.name, "aria-label": `Name of ${thing.name}` }),
    el("input", { name: "project", maxlength: 80, value: thing.project, placeholder: "Any project", "aria-label": `Project of ${thing.name}` }), el("button", { class: "btn", type: "submit" }, "Rename"));
}
const putBack = (undo) => async () => { const back = await lightsApi("POST", `/api/removed/${undo}/restore`); if (back) toast(`${back.name} is back`, "ok"); };
async function lookAgain(look) {
  const done = await lightsApi("PATCH", `/api/looks/${look.id}`, { again: true });
  if (done) undoToast(`${look.name} is how the lights are now`, putBack(done.undo));
}

async function saveLook(form, replace = false) {
  const name = form.elements.look.value, project = form.elements.project.value;
  try {
    await api("POST", "/api/looks", { name, project, replace });
  } catch (e) {
    if (e.data?.exists && await ask(`${e.message}. Replace it with how the lights are now?`, "Replace")) return saveLook(form, true);
    if (!e.data?.exists) toast(e.message, "error");
    return;
  }
  studio.naming = false;
  toast("Look saved", "ok");
  renderLights();
}
/** Archived or deleted, it is on that page of Studio's projects, and can be restored there. */
async function removeLook(look, archive = false) {
  const does = archive ? "Archive" : "Delete";
  if (toasts.host && !await ask(`${does} the look ${look.name}?`, does)) return;      // no Undo is shown there
  const done = await lightsApi("DELETE", `/api/looks/${look.id}${archive ? "?archive=1" : ""}`);
  if (done) undoToast(`${does}d ${look.name}`, putBack(done.undo));
}
function lookForm() {
  return el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); saveLook(e.target); } },
    el("label", {}, "Name of this look", el("input", { name: "look", maxlength: 40, required: "", placeholder: "e.g. Interview, Product" })),
    el("label", {}, "Project, if it is for one", el("input", { name: "project", maxlength: 40, list: "lookProjects" })),
    el("datalist", { id: "lookProjects" }, [...new Set(studio.looks.map((l) => l.project))].filter(Boolean).map((p) => el("option", { value: p }))),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: () => { studio.naming = false; renderLights(); } }, "Cancel"),
      el("button", { class: "btn primary", type: "submit" }, "Save look")));
}

const kindChoice = (now) => el("label", {}, "What it can do", el("select", { name: "kind" },
  [["white", "White, warm to cool (RC 100B)"], ["colour", "White and colour (RC 100C)"]].map(([value, name]) =>
    el("option", { value, ...(value === now ? { selected: "" } : {}) }, name))));
async function findBatteries() {
  const answer = await lightsApi("POST", "/api/batteries/find");
  if (answer && !studio.batteries.length) toast("No batteries found. It's for SmallRig batteries with Bluetooth: switch it on and bring it close", "error");
}
async function removeBattery(b) {
  if (await ask(`Remove ${b.name} from this list?`, "Remove")) lightsApi("DELETE", `/api/batteries/${b.id}`);
}
function batteryRow(b) {
  const when = b.at ? new Date(b.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
  const says = b.missed ? `Not heard now${when ? `, this was at ${when}` : ". Is it on and close by?"}` : !b.at ? "Not read yet" : b.low ? "Low, charge it" : "";
  if (studio.setup && studio.renaming === b.id) {
    const done = () => { studio.renaming = ""; renderLights(); };
    return el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: async (e) => {
      e.preventDefault();
      if (await lightsApi("PATCH", `/api/batteries/${b.id}`, { name: e.target.elements.battery.value })) done();
    } }, el("label", {}, "Name", el("input", { name: "battery", maxlength: 40, required: "", value: b.name })),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: done }, "Cancel"),
      el("button", { class: "btn primary", type: "submit" }, "Save")));
  }
  return el("div", { class: "cam-row", "data-battery": b.id }, el("div", { class: "info" }, el("b", {}, b.name),
    says ? el("span", { class: b.low && !b.missed ? "light-problem" : "" }, says) : null),
  b.at ? el("b", { class: `battery-level${b.low ? " light-problem" : ""}` }, `${b.percent}%`) : null,
  studio.setup ? [el("button", { class: "btn", onclick: () => { studio.renaming = b.id; renderLights(); } }, "Rename"),
    el("button", { class: "btn", onclick: () => removeBattery(b) }, "Remove")] : null);
}
function batteryPart() {
  const offer = studio.setup || !studio.lights.length;
  if (!studio.batteries.length && !offer) return [];
  return [el("h3", {}, "Batteries"), ...studio.batteries.map(batteryRow),
    offer ? el("button", { class: "btn wide", ...(studio.doing ? { disabled: "" } : {}), onclick: findBatteries }, icon("plus"),
      studio.doing === "batteries" ? "Looking…" : "Find batteries") : null,
    offer && !studio.batteries.length ? el("p", { class: "hint" }, "For SmallRig V-lock batteries with Bluetooth, on a light, a camera or the shelf.") : null];
}

async function findLights() {
  studio.found = null;
  const answer = await lightsApi("POST", "/api/lights/find");
  if (!answer) return;
  studio.found = answer.found;
  renderLights();
}
async function addLight(form) {
  const kind = form.elements.kind.value, name = form.elements.light.value;
  const answer = await lightsApi("POST", "/api/lights", { key: studio.adding.key, name, kind });
  if (!answer) return;
  Object.assign(studio, { found: null, adding: null });
  toast(`${name} is added`, "ok");
  renderLights();
}
async function renameLight(light) {
  studio.renaming = light.id;
  renderLights();
}
function renameForm(light) {
  const done = () => { studio.renaming = ""; renderLights(); };
  return el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    if (await lightsApi("PATCH", `/api/lights/${light.id}`, { name: e.target.elements.light.value, ...(light.kit || light.home ? {} : { kind: e.target.elements.kind.value }) })) done();
  } }, el("label", {}, "Name", el("input", { name: "light", maxlength: 40, required: "", value: light.name })), light.kit || light.home ? null : kindChoice(light.kind),
  el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: done }, "Cancel"),
    el("button", { class: "btn primary", type: "submit" }, "Save")));
}
async function removeLight(light) {
  if (!await ask(`Remove ${light.name}? It leaves your looks${light.home ? ", and stays in Home Assistant" : light.kit ? "" : ", and can then be added to SmallGoGo"}.`, "Remove")) return;
  try { await api("DELETE", `/api/lights/${light.id}`); } catch (e) {
    if (await ask(`${light.name}: ${e.message} Remove it here anyway? You then have to reset the light's Bluetooth before anything else can use it.`, "Remove anyway")) {
      await lightsApi("DELETE", `/api/lights/${light.id}?force=1`);
    }
  }
}

// ----- Home Assistant: connected once, then only what is picked here is ever used -----
const HOME_ADDRESS = "http://homeassistant.local:8123";
const HOME_CAN = { colour: "White and colour", white: "White, warm to cool", dim: "Brightness only", switch: "On and off only" };
async function homeDo(busy, method, path, body) {
  Object.assign(studio, { homeBusy: busy });
  renderLights();
  const answer = await lightsApi(method, `/api/lights/home${path}`, body);
  studio.homeBusy = "";
  return answer;
}
async function openHome() {
  studio.homeOpen = true;
  if (studio.home.linked && !studio.homeKey) studio.homeFound = (await homeDo("finding", "GET", ""))?.found || null;
  renderLights();
}
async function linkHome(form) {
  if (studio.homeBusy) return;
  const url = form.elements.address.value, token = form.elements.token.value;
  // The form isn't drawn anew meanwhile, so what was typed is still there if the key or the address is wrong
  const button = form.querySelector("[type=submit]");
  button.disabled = true;
  const answer = await lightsApi("POST", "/api/lights/home", { url, token });
  button.disabled = false;
  if (!answer) return;
  studio.homeKey = false;
  studio.home = { ...studio.home, linked: true, problem: "" };
  toast("Home Assistant is connected", "ok");
  openHome();
}
async function addFromHome(f) {
  if (await homeDo(f.entity, "POST", "/add", { entity: f.entity })) f.added = true;
  renderLights();
}
async function unlinkHome() {
  const its = studio.lights.filter((l) => l.home).length;
  if (!await ask(`Disconnect Home Assistant? Its access key is deleted from this computer${its ? `, and its ${its === 1 ? "light leaves" : `${its} lights leave`} this page, your looks and your scenes` : ""}. Nothing changes in Home Assistant.`, "Disconnect")) return;
  if (await homeDo("leaving", "DELETE", "")) Object.assign(studio, { homeOpen: false, homeFound: null });
  renderLights();
}
function homeForm() {
  const address = studio.home.url || HOME_ADDRESS;
  const link = el("a", { target: "_blank", rel: "noopener", href: `${address}/profile/security` }, "Open that page");
  const form = el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); linkHome(e.target); } },
    el("h3", {}, "Connect Home Assistant"),
    el("label", {}, "Its address at home", el("input", { name: "address", maxlength: 300, required: "", inputmode: "url", autocapitalize: "off", spellcheck: "false", value: address,
      oninput: (e) => { link.href = `${/^https?:/i.test(e.target.value) ? "" : "http://"}${e.target.value.trim().replace(/\/+$/, "")}/profile/security`; } })),
    el("ol", { class: "hint home-steps" }, el("li", {}, "In Home Assistant, press your name at the bottom left, then Security. ", link),
      el("li", {}, "At the bottom, under Long-lived access tokens, press Create token and call it Studio"), el("li", {}, "Copy it and paste it here")),
    el("label", {}, "Access key", el("input", { name: "token", type: "password", maxlength: 2000, required: "", autocomplete: "off" })),
    el("p", { class: "hint" }, "It stays on this computer. You then pick which lights to use, and everything else in your home is left alone."),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: () => { Object.assign(studio, { homeOpen: false, homeKey: false }); renderLights(); } }, "Cancel"),
      el("button", { class: "btn primary", type: "submit" }, "Connect")));
  return form;
}
function homePart() {
  if (!studio.home) return [];
  if (!studio.homeOpen) return [el("button", { class: "btn wide", onclick: openHome }, icon("plus"), "Add from Home Assistant"),
    studio.home.problem ? el("p", { class: "light-problem" }, studio.home.problem) : null];
  if (!studio.home.linked || studio.homeKey) return [homeForm()];
  const row = (f) => el("div", { class: "cam-row", "data-entity": f.entity }, el("div", { class: "info" }, el("b", {}, f.name),
    el("span", {}, `${HOME_CAN[f.kind]}${f.away ? ". Not reached by Home Assistant now" : ""}`)),
  f.added ? el("span", { class: "hint home-added" }, "Added") : el("button", { class: "btn", ...(studio.homeBusy ? { disabled: "" } : {}), "aria-label": `Add ${f.name}`, onclick: () => addFromHome(f) }, "Add"));
  const found = studio.homeFound || [];
  const rooms = (list) => [...new Set(list.map((f) => f.area))].flatMap((area) => [el("h4", {}, area || "No room"), ...list.filter((f) => f.area === area).map(row)]);
  const lamps = found.filter((f) => !f.plug), plugs = found.filter((f) => f.plug);
  return [el("section", { class: "home-pick" }, el("h3", {}, "From Home Assistant"),
    el("p", { class: "hint" }, studio.homeBusy === "finding" ? "Looking…" : "Only what you add can be used here, in your scenes, or by an AI you've connected. The rest of your home is left alone."),
    studio.homeFound && !found.length ? el("p", { class: "empty-note" }, "Home Assistant has no lights or plugs") : null,
    ...rooms(lamps),
    plugs.length ? el("details", { ...(studio.homePlugs ? { open: "" } : {}), ontoggle: (e) => { studio.homePlugs = e.target.open; } }, el("summary", {}, "Plugs and switches"),
      el("p", { class: "hint" }, "For a lamp on a smart plug. All off, and your scenes, switch it off too, so never add one that a computer or a drive is on."), ...rooms(plugs)) : null,
    el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => { Object.assign(studio, { homeOpen: false, homeFound: null }); renderLights(); } }, "Done"),
      el("button", { class: "btn quiet", onclick: () => { studio.homeKey = true; renderLights(); } }, "New access key"),
      el("button", { class: "btn quiet", onclick: unlinkHome }, "Disconnect")))];
}

function addPart() {
  const plugin = studio.plugins.find((p) => p.id === studio.withPlugin);
  if (plugin) return kitForm(plugin, { title: `Add with ${plugin.name}`, yes: "Add light", done: () => { studio.withPlugin = ""; renderLights(); },
    save: (name, options) => kitApi("POST", "", { plugin: plugin.id, name, options }) });
  if (studio.adding) return el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); addLight(e.target); } },
    el("h3", {}, `Add ${studio.adding.name}`),
    el("label", {}, "Name", el("input", { name: "light", maxlength: 40, required: "", placeholder: "e.g. Key, Back" })),
    kindChoice("white"),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: () => { studio.adding = null; renderLights(); } }, "Cancel"),
      el("button", { class: "btn primary", type: "submit", ...(studio.doing ? { disabled: "" } : {}) }, studio.doing === "adding" ? "Adding, up to a minute…" : "Add light")));
  const rows = (studio.found || []).map((f) => el("div", { class: "cam-row" }, el("div", { class: "info" }, el("b", {}, f.name),
    el("span", {}, f.free ? "Ready to add" : "Belongs to SmallGoGo or another app. To free it, close the app and hold RESET on the light for 5 seconds")),
  f.free ? el("button", { class: "btn", onclick: () => { studio.adding = f; renderLights(); } }, "Add") : null));
  return el("div", { class: "light-add" },
    el("button", { class: "btn wide", ...(studio.doing ? { disabled: "" } : {}), onclick: findLights }, icon("plus"), studio.doing === "finding" ? "Looking…" : "Add a light"),
    studio.found && !rows.length ? el("p", { class: "empty-note" }, "No lights found. Switch the light on, bring it close, and close SmallGoGo on your phone") : null,
    el("div", { class: "found" }, rows),
    studio.plugins.map((p) => el("button", { class: "btn wide", onclick: () => { studio.withPlugin = p.id; renderLights(); $("#lightAdd input")?.focus(); } }, icon("plus"), `Add with ${p.name}`)),
    homePart(),
    stripAddPart(),
    studio.lights.length && !studio.found ? null : el("p", { class: "hint" },
      "Add a light is for SmallRig lights that work with the SmallGoGo app. A light works with one app at a time, so remove it from SmallGoGo before you add it here. "
      + "You can go back at any time: remove it here first."));
}

function renderLights() {
  // Nothing is rebuilt under a finger or while someone types; the next message after it catches up
  const focus = document.activeElement, typing = focus?.closest?.("#lightSheet, #settingsPage") && /^(INPUT|SELECT)$/.test(focus.tagName) && focus.type !== "range";
  if (studio.dragging || kit.using) return;
  const form = [studio.naming, studio.adding?.key, studio.withPlugin, studio.renaming, studio.doing, studio.setup, studio.looksOpen, studio.homeOpen, studio.homeKey, studio.home?.linked, studio.homeBusy, shows.address === null, !!shows.found, shows.naming].join();
  if (typing && form === studio.form) return;
  studio.form = form;
  const key = focus?.closest?.("[data-light]") && [focus.closest("[data-light]").dataset.light, focus.dataset.key || focus.textContent];
  const any = studio.lights.length > 0;
  const some = any || studio.batteries.length > 0;
  fill($("#lightTop"), [any, some, studio.setup, studio.pretend, studio.naming, studio.back > 0], () => some ? [
    el("div", { class: "choices" }, any ? el("button", { class: "btn", onclick: () => lightsApi("POST", "/api/lights/all", { on: true }) }, "All on") : null,
      any ? el("button", { class: "btn", onclick: () => lightsApi("POST", "/api/lights/all", { on: false }) }, "All off") : null,
      any ? el("button", { class: "btn", ...(studio.back ? {} : { disabled: "" }), title: "The lights as they were before the last change", onclick: () => lightsApi("POST", "/api/lights/back") }, "Put it back") : null,
      el("button", { class: `btn toggle${studio.setup ? " on" : ""}`, "aria-pressed": String(studio.setup),
        onclick: () => { if (!studio.setup && window.toStudioSettings?.("cameras", "Lights")) return; studio.setup = !studio.setup; studio.naming = false; studio.renaming = ""; renderLights(); } }, "Set up"),
      studio.pretend ? el("span", { class: "hint" }, "Pretend lights, to try it") : null)] : []);
  fill($("#lightCards"), [studio.lights, studio.setup, studio.renaming, studio.animation?.lights, Object.keys(shows.can)], () => studio.lights.map((l) => studio.setup && studio.renaming === l.id ? renameForm(l) : lightCard(l)));
  fill($("#lightShow"), [studio.lights.map((l) => [l.id, l.name, l.kind, l.state.on]), studio.animation, studio.animations, studio.setup, shows.naming], showPart);
  fill($("#lightPlan"), [studio.lights.map((l) => [l.id, l.name, l.kind]), studio.places, shows.placing], planPart);
  fill($("#lightLooks"), [any, studio.looks, studio.naming, studio.setup, studio.looksOpen], () => any || studio.looks.length ? [el("h3", {}, "Looks"),
    studio.looks.length || studio.naming ? null : el("p", { class: "hint" }, "Set the lights how you like them, then save that as a look to bring back with one tap. Effects and animations are part of it."),
    ...lookRows(), studio.naming ? lookForm()
      : el("div", { class: "choices" }, any ? el("button", { class: "btn", onclick: () => { studio.naming = true; renderLights(); $("#lightLooks .cam-form input").focus(); } }, icon("plus"), "Save this look") : null,
        studio.looks.length && !studio.setup ? el("button", { class: `btn toggle${studio.looksOpen ? " on" : ""}`, "aria-pressed": String(!!studio.looksOpen), onclick: () => { studio.looksOpen = !studio.looksOpen; renderLights(); } },
          studio.looksOpen ? "Done" : "Change or delete") : null,
        any ? el("button", { class: "btn", title: "One burst of white, then back to how they are. [flash] in a script does this at a word", onclick: () => lightsApi("POST", "/api/lights/cue", { flash: true }) }, "Flash once") : null),
    studio.looks.length && !changingLooks() ? lookTime() : null] : []);
  fill($("#lightAdd"), [any, studio.setup, studio.found, studio.adding, studio.withPlugin, studio.plugins, studio.doing, studio.home, studio.homeOpen, studio.homeKey, studio.homeFound, studio.homeBusy, shows.address, shows.found], () => studio.homeOpen ? [el("div", { class: "light-add" }, homePart())]
    : !any || studio.setup ? [addPart()] : []);
  fill($("#lightBatteries"), [studio.batteries, any, studio.setup, studio.renaming, studio.doing], batteryPart);
  if (key && !focus.isConnected) {
    [...document.querySelectorAll(`[data-light="${key[0]}"] :is(input, button)`)].find((x) => (x.dataset.key || x.textContent) === key[1])?.focus({ preventScroll: true });
  }
}

function initLights() {
  $("#lightsBtn").classList.toggle("hidden", PRACTICE || IN_STUDIO);
  $("#lightsBtn").onclick = openLights;
  $("#lightClose").onclick = closeLights;
  // Studio's menu has Lights and Cameras: what it asks for is what shows, and the sheet is then a whole page (style.css)
  document.addEventListener("studio-shows", (e) => { if (e.detail === "lights") { if (!lightsOpen()) openLights(); } else if (lightsOpen()) closeLights(); });
  $("#lightSheet").onclick = (e) => { if (e.target.id === "lightSheet") closeLights(); };
}
