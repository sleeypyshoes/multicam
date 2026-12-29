// Blinds, fans and air conditioning, from the person's own Home Assistant: their cards on the Room page, and which of them a look or a scene
// has. The computer talks to Home Assistant (air.py); this only shows and asks.
"use strict";

const AIR_MODES = { cool: "Cooling", heat: "Heating", heat_cool: "Heating or cooling", auto: "Automatic", dry: "Drying", fan_only: "Fan only" };
const airOf = (id) => studio.air.find((x) => x.id === id);
const setAir = (x, change) => lightsApi("POST", `/api/air/${x.id}/state`, change);
const openWords = (n) => (n <= 0 ? "Closed" : n >= 100 ? "Open" : `${n}% open`);

/** How one is, in a word or two for its small card, or whole. s: as a look has it. */
function airSays(x, whole = false, s = x.state) {
  if (!s) return "";
  if (x.kind === "blind") return whole || s.open <= 0 || s.open >= 100 ? openWords(s.open) : `${s.open}%`;
  if (!s.on) return "Off";
  if (x.kind === "fan") return s.speed ? `${whole ? "On, " : ""}${s.speed}%` : "On";
  return [whole && AIR_MODES[s.mode], s.temp === undefined ? !whole && "On" : `${s.temp}°`].filter(Boolean).join(", ") || "On";
}
const airMoves = (x) => ({ opening: "Opening", closing: "Closing" })[x.moving] || (x.to && x.kind === "blind" ? "Waiting for it" : "");
const airOn = (x) => (x.kind === "blind" ? (x.state?.open || 0) > 0 : !!x.state?.on);

/** A slider that is only sent when it is let go: a blind that follows a finger would start and stop all the way. */
function calmSlider(x, key, label, value, low, high, unit, step, send) {
  const row = sliderOf(x.name, x.id, `air-${key}`, label, value, low, high, unit, () => {}, step), input = row.querySelector("input");
  input.addEventListener("change", () => send(Number(input.value)));
  return row;
}
function airControls(x) {
  if (x.problem && !x.state) return [];
  const s = x.state || {}, to = x.to || {}, power = x.kind === "blind" ? null
    : el("button", { class: `btn toggle${s.on ? " on" : ""}`, "aria-pressed": String(!!s.on), "aria-label": `${x.name}: ${s.on ? "on" : "off"}`, onclick: () => setAir(x, { on: !s.on }) }, s.on ? "On" : "Off");
  if (x.kind === "blind") return [x.can.position ? calmSlider(x, "open", "How far open", to.open ?? s.open, 0, 100, "%", 1, (open) => setAir(x, { open })) : null,
    el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => setAir(x, { open: 100 }) }, "Open"), x.can.stop ? el("button", { class: "btn", onclick: () => setAir(x, { stop: true }) }, "Stop") : null,
      el("button", { class: "btn", onclick: () => setAir(x, { open: 0 }) }, "Close"))];
  if (x.kind === "fan") return [el("div", { class: "choices" }, power), x.can.speed ? calmSlider(x, "speed", "Speed", to.speed ?? s.speed ?? 0, 0, 100, "%", x.can.speed > 1 ? "any" : 1, (n) => setAir(x, n < 1 ? { on: false } : { on: true, speed: Math.round(n) })) : null];
  return [el("div", { class: "choices" }, power), x.can.modes.length > 1 ? choiceOf("It is", [...(s.on ? [] : [["", "Off"]]), ...x.can.modes.map((m) => [m, AIR_MODES[m]])], s.on ? s.mode : "", (mode) => mode && setAir(x, { on: true, mode })) : null,
    x.can.temp ? calmSlider(x, "temp", "Temperature", to.temp ?? s.temp ?? x.can.temp[0], x.can.temp[0], x.can.temp[1], "°", x.can.temp[2], (temp) => setAir(x, { temp })) : null];
}
function airCard(x) {
  const moving = airMoves(x);
  return el("section", { class: "light-card" }, el("div", { class: "light-head" }, el("div", {}, el("b", {}, x.name), el("span", { class: "hint" }, [moving, airSays(x, true), x.warm == null ? "" : `${x.warm}° in the room`].filter(Boolean).join(". ")))),
    x.problem ? el("span", { class: "light-problem" }, x.problem) : null, ...airControls(x));
}
function airNameForm(x) {
  return el("form", { class: "scene-rename", autocomplete: "off", onsubmit: async (e) => { e.preventDefault(); if (await lightsApi("PATCH", `/api/air/${x.id}`, { name: e.target.elements.name.value })) toast("Renamed", "ok"); } },
    el("input", { name: "name", maxlength: 40, required: "", value: x.name, "aria-label": `Name of ${x.name}` }), el("button", { class: "btn", type: "submit" }, "Rename"),
    el("button", { class: "btn", type: "button", onclick: async () => { if (await ask(`Remove ${x.name}? It leaves your looks and scenes, and stays in Home Assistant.`, "Remove")) { room.open = ""; lightsApi("DELETE", `/api/air/${x.id}`); } } }, "Remove"));
}

// ----- which of them a look or a scene has. Only what is ticked is ever moved by it
const airTicks = () => studio.air.map((x) => el("label", {}, el("input", { type: "checkbox", name: "air", value: x.id, ...(x.state ? { checked: "" } : { disabled: "" }) }),
  el("span", {}, el("b", {}, x.name), el("small", {}, x.state ? `${airSays(x, true)}, as it is now` : "Not answering"))));
const airTicked = (form) => [...form.querySelectorAll("[name=air]:checked")].map((i) => i.value);
/** What the computer says of the blinds and fans that a look moves, or leaves. */
const airNotes = (done) => { for (const note of done?.notes || []) toast(note, "warning"); };
const sameAir = (x, s) => !!x.state && (x.kind === "blind" ? Math.abs(x.state.open - s.open) <= 3 : !s.on ? !x.state.on : ["on", "speed", "mode", "temp"].every((k) => s[k] === undefined || s[k] === x.state[k]));
