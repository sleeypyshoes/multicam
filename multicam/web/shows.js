// The Lights sheet, for what moves: the effects of an LED strip (wled.py), animations that lights share, and the plan of where each
// light is (animate.py). lights.js puts these parts in its page.
"use strict";

const shows = { can: {}, asked: {}, naming: false, more: {}, address: null, found: null, busy: false, placing: "", before: {} };
const MOTIONS = [["flicker", "Flicker", "Like candles, all from the same draught"], ["glow", "Travelling glow", "A glow that passes from one light to the next"],
  ["wave", "Flowing colours", "Colours that drift along all of them"], ["swap", "Swap colours", "The lights slowly pass their colours on"],
  ["seesaw", "Take turns", "One dims as another brightens"], ["breathe", "Breathe", "All of them, slowly up and down"]];
const DIRECTIONS = [["across", "Side to side"], ["down", "Top to bottom"], ["out", "From the middle"]];
const motionName = (a) => a.name || (MOTIONS.find(([id]) => id === a.motion) || ["", "Made by hand"])[1];
const TRYING = 2 * 60 * 1000;       // after this long without another choice, an effect is taken as chosen
const EFFECT_SLIDERS = ["speed", "intensity", "c1", "c2", "c3"], EFFECT_SWITCHES = ["o1", "o2", "o3"];

function choiceOf(label, options, now, choose, attributes = {}) {
  return el("label", { class: "light-choice" }, el("span", {}, label), el("select", { ...attributes, onchange: (e) => { const value = e.target.value; e.target.blur(); choose(value); } },
    options.map(([value, name]) => typeof name === "string" ? el("option", { value, ...(value === now ? { selected: "" } : {}) }, name)
      : el("optgroup", { label: value }, name.map((n) => el("option", { value: n, ...(n === now ? { selected: "" } : {}) }, n))))));
}
function sliderOf(who, id, key, label, value, low, high, unit, send, step = 1) {
  const said = el("output", {}), input = el("input", { type: "range", min: low, max: high, step, "aria-label": `${who}: ${label}`, "data-key": key });
  const show = () => setText(said, `${input.value}${unit}`);
  input.value = value;
  show();
  input.oninput = () => { studio.dragging = id; show(); send(Number(input.value)); };
  input.onchange = () => { studio.dragging = ""; };
  return el("label", { class: "light-slider" }, el("span", {}, label), input, said);
}
const colourOf = (label, value, choose) => el("label", { class: "light-colour" }, el("input", { type: "color", value, "aria-label": label, onchange: (e) => { e.target.blur(); choose(e.target.value); } }), el("span", {}, label));

// ----- the effects of one strip -----
async function askEffects(light) {
  if (shows.asked[light.id]) return;
  shows.asked[light.id] = true;
  try { shows.can[light.id] = await api("GET", `/api/lights/${light.id}/effects`); } catch { setTimeout(() => { shows.asked[light.id] = false; renderLights(); }, 3000); return; }
  renderLights();
}
function effectPart(light) {
  if (!light.strip) return [];
  const can = shows.can[light.id], now = light.state.effect;
  if (!can) { askEffects(light); return []; }
  if (!now) return [];
  const set = (change) => { delete shows.before[light.id]; sendLight(light.id, { effect: change }); };      // one that is adjusted is kept
  const effect = can.effects.find((e) => e.name === now.name) || { labels: {}, colours: [], palette: false };
  const quiet = can.effects.filter((e) => !e.sound).map((e) => e.name), loud = can.effects.filter((e) => e.sound).map((e) => e.name);
  const by = (a, b) => (a === "Solid" ? -1 : b === "Solid" ? 1 : a.localeCompare(b));
  const plain = quiet.includes("Solid") ? [["Solid", "None"]] : [];
  const names = [...plain, ["Effects", quiet.filter((n) => n !== "Solid").sort(by)], ...(loud.length ? [["Follow the sound", loud.sort(by)]] : [])];
  if (!quiet.includes(now.name) && !loud.includes(now.name)) names[plain.length][1].push(now.name);
  const slider = (key) => effect.labels[key] && sliderOf(light.name, light.id, key, effect.labels[key], now[key], 0, 100, "%", (value) => set({ [key]: value }));
  const toggle = (key, label, title) => el("button", { class: `btn toggle${now[key] ? " on" : ""}`, "aria-pressed": String(now[key]), title, onclick: () => set({ [key]: !now[key] }) }, label);
  const colours = [1, 2].filter((i) => effect.colours[i]).map((i) => colourOf({ Background: "Second colour", Bg: "Background" }[effect.colours[i]] || (/^\d$/.test(effect.colours[i]) ? `Colour ${effect.colours[i]}` : effect.colours[i]),
    now.colours[i - 1], (c) => set({ colours: i === 1 ? [c] : [now.colours[0], c] })));
  // While someone tries effects, how the strip was before the first of them is kept, so that Cancel can bring it back
  const tried = shows.before[light.id], trying = tried?.picked === now.name && Date.now() - tried.at < TRYING, before = trying ? tried.was : null;
  const choose = (name) => { set({ name }); shows.before[light.id] = { was: before || now, picked: name, at: Date.now() }; };
  return [choiceOf("Effect", names, now.name, choose, { "data-effect": light.id }),
    now.name === "Solid" ? null : el("div", { class: "choices" }, el("button", { class: "btn", title: "Only the light's own colour", onclick: () => set({ name: "Solid" }) }, "No effect"),
      before && before.name !== "Solid" && before.name !== now.name ? el("button", { class: "btn quiet", title: `Back to ${before.name}, as it was`, onclick: () => set(before) }, `Cancel, back to ${before.name}`) : null),
    slider("speed"), slider("intensity"), colours.length ? el("div", { class: "light-colours" }, colours) : null,
    effect.palette && now.name !== "Solid" ? choiceOf("Palette", can.palettes.map((p) => [p, p.replace(/^\* /, "")]), now.palette, (palette) => set({ palette })) : null,
    now.name === "Solid" ? null : el("details", { class: "light-more", ...(shows.more[light.id] ? { open: "" } : {}), ontoggle: (e) => { shows.more[light.id] = e.target.open; } }, el("summary", {}, "More"),
      ...EFFECT_SLIDERS.slice(2).map(slider),
      el("div", { class: "choices" }, ...EFFECT_SWITCHES.filter((k) => effect.labels[k]).map((k) => toggle(k, effect.labels[k])),
        toggle("reverse", "Turn round", "Runs the other way"), toggle("mirror", "Mirror", "The same from both ends"), toggle("freeze", "Hold still", "Stops where it is"),
        can.listens ? toggle("sound", "Listen to sound", "For every strip on this controller. It needs a microphone on the controller") : null))].filter(Boolean);
}

// ----- which LEDs of the whole row a strip is, under Set up -----
function cutPart(light) {
  if (!light.strip) return null;
  const s = light.strip, number = (name, label, value) => el("label", {}, label, el("input", { name, type: "number", min: 1, max: s.leds, required: "", value }));
  return el("form", { class: "light-cut", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    const { first, last } = e.target.elements;
    document.activeElement?.blur();
    if (await lightsApi("POST", `/api/lights/${light.id}/strip`, { first: Number(first.value), last: Number(last.value) })) toast(`${light.name} is LED ${first.value} to ${last.value}`, "ok");
  } }, number("first", "First LED", s.first), number("last", `Last LED, of ${s.leds}`, s.last), el("button", { class: "btn", type: "submit" }, "Set"));
}

// ----- a controller that Home Assistant doesn't have -----
function stripAddPart() {
  if (studio.pretend) return [];
  if (shows.address === null) return [el("button", { class: "btn wide", onclick: () => { shows.address = ""; renderLights(); $("[name=controller]")?.focus(); } }, icon("plus"), "Add an LED strip (WLED)")];
  const close = () => { Object.assign(shows, { address: null, found: null }); renderLights(); };
  if (shows.found) return [el("section", { class: "home-pick" }, el("h3", {}, shows.found.name),
    ...shows.found.strips.map((s) => el("div", { class: "cam-row" }, el("div", { class: "info" }, el("b", {}, s.name), el("span", {}, `${s.leds} LEDs`)),
      s.added ? el("span", { class: "hint home-added" }, "Added") : el("button", { class: "btn", "aria-label": `Add ${s.name}`, onclick: async () => {
        if (await lightsApi("POST", "/api/lights/strips/add", { url: shows.found.url, seg: s.seg })) { s.added = true; renderLights(); }
      } }, "Add"))), el("div", { class: "choices" }, el("button", { class: "btn", onclick: close }, "Done")))];
  return [el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    const button = e.target.querySelector("[type=submit]"), url = e.target.elements.controller.value;
    button.disabled = true;
    shows.found = await lightsApi("POST", "/api/lights/strips", { url });
    button.disabled = false;
    if (shows.found) { document.activeElement?.blur(); renderLights(); }
  } }, el("h3", {}, "Add an LED strip"), el("label", {}, "The WLED controller's address", el("input", { name: "controller", maxlength: 200, required: "", inputmode: "url", autocapitalize: "off", spellcheck: "false", placeholder: "192.168.1.60 or wled.local" })),
    el("p", { class: "hint" }, "Strips that you added from Home Assistant are reached by themselves, so they don't need this."),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: close }, "Cancel"), el("button", { class: "btn primary", type: "submit" }, "Look")))];
}

// ----- lights that move together -----
let showWaits = null;
async function changeShow(change) {      // while a slider moves, one message at a time, always with the newest value
  if (showWaits) { Object.assign(showWaits, change); return; }
  showWaits = {};
  await lightsApi("POST", "/api/lights/animate", { change: true, ...change });
  const next = showWaits;
  showWaits = null;
  if (Object.keys(next).length) changeShow(next);
}
async function saveShow(form, replace = false) {
  try { await api("POST", "/api/animations", { name: form.elements.animation.value, replace }); } catch (e) {
    if (e.data?.exists && await ask(`${e.message}. Replace it with the one that is on?`, "Replace")) return saveShow(form, true);
    if (!e.data?.exists) toast(e.message, "error");
    return;
  }
  shows.naming = false;
  document.activeElement?.blur();
  toast("Animation saved", "ok");
  renderLights();
}
function movingPart(a) {
  const own = a.motion === "frames", max = Math.max(60, a.seconds);
  const slider = (key, label, low, high, unit) => sliderOf("Animation", "show", key, label, a[key], low, high, unit, (value) => changeShow({ [key]: value }));
  const at = (i) => a.colours[i] || "#ff8800";
  return el("div", { class: "light-card show-now" }, el("div", { class: "light-head" }, el("div", {}, el("b", {}, motionName(a)), el("span", { class: "hint" }, "Turn a light up or down in its own box. A new effect or off takes it out.")),
    el("button", { class: "btn", onclick: () => lightsApi("POST", "/api/lights/still") }, "Stop")),
  own ? null : slider("seconds", a.motion === "flicker" ? "Slower" : "Once round", 1, max, " s"),
  own || a.motion === "swap" || a.motion === "wave" ? null : slider("depth", "How much it changes", 1, 100, "%"),
  a.motion === "glow" ? slider("width", "How wide the glow is", 5, 100, "%") : null,
  ["glow", "wave", "swap", "seesaw"].includes(a.motion) ? choiceOf("Which way", DIRECTIONS, a.direction, (direction) => changeShow({ direction })) : null,
  a.motion === "glow" ? el("div", { class: "choices" }, el("button", { class: `btn toggle${a.back ? " on" : ""}`, "aria-pressed": String(a.back), onclick: () => changeShow({ back: !a.back }) }, "There and back"),
    el("button", { class: `btn toggle${a.both ? " on" : ""}`, "aria-pressed": String(a.both), title: "A second glow that goes the other way, in the second colour", onclick: () => changeShow({ both: !a.both, ...(!a.both && a.colours.length < 2 ? { colours: [a.colours[0] || "#7744ff", "#ff3399"] } : {}) }) }, "Two, in opposite directions")) : null,
  own ? null : el("div", { class: "light-colours" }, a.colours.map((_, i) => colourOf((a.motion === "glow" && a.both && ["First glow", "Second glow", "Between them"][i]) || `Colour ${i + 1}`, at(i), (c) => changeShow({ colours: a.colours.map((x, n) => (n === i ? c : x)) }))),
    a.colours.length < 8 ? el("button", { class: "btn", onclick: () => changeShow({ colours: [...a.colours, ["#ff8800", "#ff3355", "#7744ff", "#0099ff"][a.colours.length % 4]] }) }, icon("plus"), a.colours.length ? "Colour" : "Choose colours") : null,
    a.colours.length ? el("button", { class: "btn quiet", onclick: () => changeShow({ colours: [] }) }, "Use the lights' own") : null),
  shows.naming ? el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); saveShow(e.target); } },
    el("label", {}, "Name of this animation", el("input", { name: "animation", maxlength: 40, required: "", value: a.name })),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: () => { shows.naming = false; renderLights(); } }, "Cancel"), el("button", { class: "btn primary", type: "submit" }, "Save")))
    : el("button", { class: "btn wide", onclick: () => { shows.naming = true; renderLights(); $("[name=animation]").focus(); } }, icon("plus"), "Save this animation"));
}
function showPart() {
  const able = studio.lights.filter((l) => l.kind !== "switch"), a = studio.animation;
  if (!able.length) return [];
  const taking = a ? a.lights : able.filter((l) => l.state.on).map((l) => l.id);
  return [el("h3", {}, "Move together"),
    el("p", { class: "hint" }, a ? "These take part. Press one to take it out or put it in." : "One slow animation for several lights, strips and lamps alike. The lights that are on take part."),
    a ? el("div", { class: "choices" }, able.map((l) => { const on = taking.includes(l.id); return el("button", { class: `btn toggle${on ? " on" : ""}`, "aria-pressed": String(on),
      onclick: () => changeShow({ lights: on ? taking.filter((x) => x !== l.id) : [...taking, l.id] }), ...(on && taking.length === 1 ? { disabled: "" } : {}) }, l.name); })) : null,
    el("div", { class: "show-motions" }, el("button", { class: `btn toggle${a ? "" : " on"}`, "aria-pressed": String(!a), title: "The lights keep their own colours and effects", onclick: () => { if (a) lightsApi("POST", "/api/lights/still"); } }, "None"), MOTIONS.map(([id, name, hint]) => el("button", { class: `btn toggle${a?.motion === id ? " on" : ""}`, "aria-pressed": String(a?.motion === id), title: hint,
      ...(taking.length ? {} : { disabled: "" }), onclick: () => (a?.motion === id ? lightsApi("POST", "/api/lights/still") : a ? changeShow({ motion: id, name: "" }) : lightsApi("POST", "/api/lights/animate", { motion: id, ...(id === "flicker" ? { seconds: 3 } : {}) })) }, name))),
    a ? movingPart(a) : null,
    studio.animations.length ? el("div", { class: "look-group" }, el("span", { class: "hint" }, "Your animations"), el("div", { class: "choices" }, studio.animations.map((s) => studio.setup
      ? el("button", { class: "btn", "aria-label": `Delete the animation ${s.name}`, onclick: async () => { if (await ask(`Delete the animation ${s.name}? Looks and scenes that have it keep it.`, "Delete")) lightsApi("DELETE", `/api/animations/${s.id}`); } }, s.name, icon("close"))
      : el("button", { class: "btn", onclick: () => lightsApi("POST", `/api/animations/${s.id}/use`) }, s.name)))) : null];
}

// ----- where they are -----
const inside = (v) => Math.min(1, Math.max(0, Math.round(v * 1000) / 1000));
function planPart() {
  const lights = studio.lights.filter((l) => l.kind !== "switch");
  if (lights.length < 2) return [];
  const NS = "http://www.w3.org/2000/svg", W = 1000, H = 500;
  const svg = document.createElementNS(NS, "svg"), board = el("div", { class: "plan" });
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  board.append(svg);
  const save = (light, at) => { studio.places = { ...studio.places, [light.id]: at }; lightsApi("PUT", "/api/lights/places", { [light.id]: at }); };
  const chosen = lights.find((l) => l.id === shows.placing);
  for (const light of lights) {
    const at = [...studio.places[light.id]], strip = at.length === 4;
    const parts = [];
    const draw = () => {
      if (strip) for (const line of lines) for (const [k, v] of [["x1", at[0] * W], ["y1", at[1] * H], ["x2", at[2] * W], ["y2", at[3] * H]]) line.setAttribute(k, v);
      parts.forEach(({ node, x, y }) => { node.style.left = `${x() * 100}%`; node.style.top = `${y() * 100}%`; });
    };
    const lines = strip ? ["plan-line", "plan-grip"].map((c) => { const line = document.createElementNS(NS, "line"); line.setAttribute("class", `${c}${light === chosen ? " on" : ""}`); svg.append(line); return line; }) : [];
    const by = (which, dx, dy) => {
      const all = which === null, xs = strip && all ? [0, 2] : [which ?? 0];
      for (const i of xs) { if (at[i] + dx < 0) dx = -at[i]; if (at[i] + dx > 1) dx = 1 - at[i]; if (at[i + 1] + dy < 0) dy = -at[i + 1]; if (at[i + 1] + dy > 1) dy = 1 - at[i + 1]; }
      for (const i of xs) { at[i] = inside(at[i] + dx); at[i + 1] = inside(at[i + 1] + dy); }
      draw();
    };
    const drags = (node, which) => {
      node.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        node.setPointerCapture(e.pointerId);
        studio.dragging = light.id;
        let x = e.clientX, y = e.clientY;
        const box = board.getBoundingClientRect(), began = String(at);
        const move = (m) => { by(which, (m.clientX - x) / box.width, (m.clientY - y) / box.height); x = m.clientX; y = m.clientY; };
        const end = () => { node.removeEventListener("pointermove", move); studio.dragging = ""; shows.placing = light.id; if (String(at) !== began) save(light, at); renderLights(); };
        node.addEventListener("pointermove", move);
        node.addEventListener("pointerup", end, { once: true });
        node.addEventListener("pointercancel", end, { once: true });
      });
      node.addEventListener("keydown", (e) => {
        const way = { ArrowLeft: [-0.02, 0], ArrowRight: [0.02, 0], ArrowUp: [0, -0.02], ArrowDown: [0, 0.02] }[e.key];
        if (!way) return;
        e.preventDefault();
        by(which, ...way);
        clearTimeout(node.saves);
        node.saves = setTimeout(() => save(light, at), 400);
      });
    };
    const handle = (cls, label, which, x, y) => { const node = el("button", { class: `plan-handle ${cls}${light === chosen ? " on" : ""}`, "data-key": label, "aria-label": `${label}. Move it with the arrow keys` }); drags(node, which); parts.push({ node, x, y }); board.append(node); };
    if (strip) {
      drags(lines[1], null);
      handle("first", `${light.name}: first LED`, 0, () => at[0], () => at[1]);
      handle("last", `${light.name}: last LED`, 2, () => at[2], () => at[3]);
    } else handle("", light.name, null, () => at[0], () => at[1]);
    const word = el("span", { class: "plan-name" }, light.name);
    parts.push({ node: word, x: () => (strip ? (at[0] + at[2]) / 2 : at[0]), y: () => (strip ? (at[1] + at[3]) / 2 : at[1]) });
    board.append(word);
    draw();
  }
  return [el("h3", {}, "Where they are"), el("p", { class: "hint" }, "Drag each light to where it is, as you see them from the front. Animations move along this plan. The filled end of a strip is its first LED."), board,
    chosen && studio.places[chosen.id].length === 4 ? el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => { const [a, b, c, d] = studio.places[chosen.id]; save(chosen, [c, d, a, b]); renderLights(); } }, `Swap the ends of ${chosen.name}`)) : null];
}
