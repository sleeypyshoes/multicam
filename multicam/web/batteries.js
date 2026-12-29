// Batteries: a card for each with its level and what it powers, a panel to change one, and adding one that is close by (batteries.py).
// It stands on its own in #batteryList and #batteryPanel, so any page that has those two boxes can show it.
"use strict";

const batteries = { open: "", draft: {}, found: null, looking: false, pi: null };      // open: the id of one, or "add". pi: the one built into this Pi
const SPARE = "Nothing, it's a spare";

/** Everything a battery can be on: [id, name]. */
function batteryKit() {
  const asLight = studio.lights.map((l) => l.kit?.id).filter(Boolean);
  return [...studio.lights.map((l) => [l.id, l.name]), ...state.cameras.map((c) => [c.id, c.name]),
    ...kit.devices.filter((d) => !asLight.includes(d.id)).map((d) => [d.id, d.name]), ["pi", "The Pi and prompter"]];
}
const poweredBy = (b) => batteryKit().find(([id]) => id === b.powers)?.[1] || "";      // "" too when that was removed
const batteryOn = (id) => studio.batteries.find((b) => b.powers === id);
const batteryModel = (b) => b.model.replace("-", " ");
/** Said once on every page when one gets low (takeLights). */
function lowBattery(b) {
  const on = poweredBy(b);
  actionToast(`${b.name}, ${on ? `on ${on === "The Pi and prompter" ? "the Pi and prompter" : on}` : "a V-lock battery that isn't on anything"}, is at ${b.percent}%`, "warning", 0, "Show it", () => {
    if (!lightsOpen()) openLights();
    openBattery(b.id);
  });
}
function batteryWhen(b) {
  const clock = b.at && new Date(b.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (b.missed) return clock ? `Not heard since ${clock}` : "Not heard. Is it on and close by?";
  if (!b.at) return "Not read yet";
  const minutes = Math.floor((Date.now() / 1000 - b.at) / 60);
  return minutes < 1 ? "Read just now" : minutes < 60 ? `Read ${minutes} minute${minutes === 1 ? "" : "s"} ago` : `Read at ${clock}`;
}
/** The line on the card of what it powers. */
function chargeOf(id) {
  const b = batteryOn(id);
  return b?.at ? el("span", { class: b.low ? "light-problem" : "hint" }, `${b.name}: ${b.percent}%${b.low ? ", low" : b.missed ? " when last heard" : ""}`) : null;
}

function batteryPicture() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 10 12");
  svg.setAttribute("class", "battery-pic");
  svg.setAttribute("aria-hidden", "true");
  for (const [part, d] of [["body", "M3 0h4v1H3zM1 1h8v11H1z"], ["face", "M2 3h6v5H2z"], ["bolt", "M5 3h1v1H5zM4 4h1v1H4zM4 5h3v1H4zM5 6h1v1H5zM4 7h1v1H4z"]]) {
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("class", part);
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}
function batteryCard(b) {
  const on = poweredBy(b), bar = el("i", {});
  bar.style.width = `${b.percent ?? 0}%`;
  return el("button", { class: `battery-card${b.low ? " low" : b.missed || !b.at ? " old" : ""}${batteries.open === b.id ? " chosen" : ""}`, "data-battery": b.id, "aria-pressed": String(batteries.open === b.id),
    onclick: () => openBattery(b.id) },
  el("span", { class: "battery-head" }, batteryPicture(), el("span", { class: "battery-name" }, el("b", {}, b.name), el("span", {}, on ? `Powers ${on === "The Pi and prompter" ? "the Pi and prompter" : on}` : b.powers === "" ? "A spare" : "Not matched to anything yet")),
    b.at ? el("b", { class: "battery-level" }, `${b.percent}%`) : null),
  el("span", { class: "battery-bar" }, bar), el("span", { class: "battery-says" }, b.low ? "Low, charge it" : batteryWhen(b)));
}
/** The Pi's own: only to see, as it can't be taken out. PiPrompter reads it, and warns when it runs low. */
function piCard(b) {
  const bar = el("i", {}), left = b.minutes_left;
  bar.style.width = `${b.percent}%`;
  return el("div", { class: `battery-card${b.low ? " low" : ""}`, id: "piBattery" }, el("span", { class: "battery-head" }, batteryPicture(), el("span", { class: "battery-name" }, el("b", {}, "Pi's own battery"), el("span", {}, "Built into the Pi")),
    el("b", { class: "battery-level" }, `${b.percent}%`)), el("span", { class: "battery-bar" }, bar),
  el("span", { class: "battery-says" }, b.plugged ? "On power" : b.low ? "Low, plug it in" : left ? `About ${left < 60 ? `${Math.round(left)} minutes` : `${Math.round(left / 6) / 10} hours`} left` : "Not on power"));
}
async function askPiBattery() {
  try { batteries.pi = (await api("GET", "/api/batteries/pi")).battery; } catch { batteries.pi = null; }
  if (lightsOpen()) renderBatteries();
}
function batteryList() {
  const all = [...studio.batteries, batteries.pi].filter(Boolean), shut = !!room.shut.batteries, low = all.filter((b) => b.low).length;
  return [el("div", { class: "battery-top room-group-head" }, el("button", { class: "btn quiet", "aria-expanded": String(!shut), onclick: () => { room.shut.batteries = !shut; renderLights(); } }, el("b", {}, "Batteries"), el("span", { class: "hint" }, all.length ? `${all.length}${low ? all.length > 1 && low === all.length ? ", all low" : low === 1 && all.length === 1 ? ", low" : `, ${low === 1 ? "one is" : `${low} are`} low` : ""}` : "")),
    el("button", { class: "btn quiet", onclick: lookForBatteries }, icon("plus"), "Add a battery")),
  shut ? null : all.length ? el("div", { class: "battery-cards" }, studio.batteries.map(batteryCard), batteries.pi ? piCard(batteries.pi) : null) : el("p", { class: "hint" }, "See how full your SmallRig V-lock batteries are, and be told when one runs low. They need Bluetooth.")];
}

function openBattery(id) {
  const b = studio.batteries.find((x) => x.id === id);
  if (!b) return;
  Object.assign(batteries, { open: id, found: null, draft: { name: b.name, powers: poweredBy(b) ? b.powers : b.powers === null ? null : "" } });
  renderLights();
  showPanel();
}
// It is at the end of a long page: as much of the panel in view as fits, its top first
function showPanel() {
  const panel = $("#batteryPanel"), page = panel.closest(".sheet-body");
  panel.scrollIntoView({ block: page && panel.offsetHeight > page.clientHeight ? "start" : "nearest" });
}
function closeBattery() {
  Object.assign(batteries, { open: "", found: null, draft: {} });
  renderLights();
}
const batteryName = (draft) => el("label", {}, "Name", el("input", { name: "battery", maxlength: 40, required: "", value: draft.name, oninput: (e) => { draft.name = e.target.value; } }));

// Where the panel is in the place of the list
const batteryBack = () => el("button", { class: "btn quiet square battery-back", type: "button", "aria-label": "Back to the list", onclick: closeBattery }, icon("back"));

function changePart(b) {
  const draft = batteries.draft;
  const row = ([id, name]) => {
    const other = id && studio.batteries.find((x) => x.id !== b.id && x.powers === id);
    return el("button", { class: `battery-pick${draft.powers === id ? " on" : ""}`, type: "button", role: "radio", "aria-checked": String(draft.powers === id), onclick: () => { draft.powers = id; renderLights(); } },
      el("span", {}, name), draft.powers === id ? el("span", { "aria-hidden": "true" }, "✓") : other ? el("small", {}, `has ${other.name}`) : null);
  };
  const swapped = draft.powers && studio.batteries.find((x) => x.id !== b.id && x.powers === draft.powers);
  return [el("div", { class: "battery-head" }, batteryBack(), batteryPicture(), el("span", { class: "battery-name" }, el("h3", {}, b.name),
    el("span", { class: b.low ? "light-problem" : "" }, `${b.at ? `${b.percent}%${b.low ? ", low" : ""}. ` : ""}${batteryWhen(b)}`))),
  el("form", { class: "cam-form", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    if (await lightsApi("PATCH", `/api/batteries/${b.id}`, { name: draft.name, ...(draft.powers === null ? {} : { powers: draft.powers }) })) closeBattery();
  } }, batteryName(draft),
  el("div", { class: "battery-field" }, el("span", {}, "What it powers"), el("div", { class: "battery-picks", role: "radiogroup", "aria-label": "What it powers" }, [...batteryKit(), ["", SPARE]].map(row))),
  swapped ? el("p", { class: "hint" }, `${swapped.name} becomes a spare.`) : null,
  b.model || b.celsius !== null ? el("p", { class: "hint" }, [b.model && batteryModel(b), b.celsius !== null && `${Math.round(b.celsius)} °C`].filter(Boolean).join(", ")) : null,
  el("div", { class: "battery-do" }, el("button", { class: "btn primary", type: "submit" }, "Save"), el("button", { class: "btn quiet", type: "button", onclick: closeBattery }, "Cancel"),
    el("button", { class: "btn quiet battery-remove", type: "button", onclick: () => removeBattery(b) }, "Remove")))];
}
async function removeBattery(b) {
  if (!await lightsApi("DELETE", `/api/batteries/${b.id}`)) return;
  if (batteries.open === b.id) closeBattery();
  undoToast(`${b.name} is off your list`, async () => {
    const back = await lightsApi("POST", `/api/batteries/${b.id}/restore`);
    if (back) toast(`${back.name} is back`, "ok");
  });
}

async function lookForBatteries() {
  if (batteries.looking) return;
  Object.assign(batteries, { open: "add", found: null, draft: {}, looking: true });
  renderLights();
  showPanel();
  const answer = await lightsApi("POST", "/api/batteries/find");
  batteries.looking = false;
  if (batteries.open === "add" && answer) {
    batteries.found = answer.found;
    const names = studio.batteries.map((b) => b.name);
    for (const f of answer.found) {
      let n = 1;
      while (names.includes(`Spare ${n}`)) n++;
      names.push(`Spare ${n}`);
      batteries.draft[f.key] = { name: `Spare ${n}`, powers: "" };
    }
  }
  renderLights();
  if (batteries.open === "add") showPanel();
}
function foundPart(f) {
  const ours = studio.batteries.find((b) => b.id === f.id), level = f.percent === null ? "Its level can't be read now" : `${f.percent}%`;
  if (ours) return el("div", { class: "battery-found" }, el("div", { class: "battery-head" }, batteryPicture(), el("span", { class: "battery-name" }, el("b", {}, ours.name), el("span", {}, `${level}, already on your list`))));
  const draft = batteries.draft[f.key];
  return el("form", { class: "battery-found cam-form", autocomplete: "off", "data-found": f.key, onsubmit: async (e) => {
    e.preventDefault();
    const answer = await lightsApi("POST", "/api/batteries", { key: f.key, ...draft });
    if (!answer) return;
    f.id = answer.id;
    toast(`${draft.name} is on your list`, "ok");
    renderLights();
  } }, el("div", { class: "battery-head" }, batteryPicture(), el("span", { class: "battery-name" }, el("b", {}, `New: ${batteryModel(f)}`), el("span", {}, f.percent === null ? level : `${level}, close by`))),
  batteryName(draft),
  el("label", {}, "What it powers", el("select", { name: "powers", onchange: (e) => { draft.powers = e.target.value; } }, [["", SPARE], ...batteryKit()].map(([id, name]) => {
    const other = id && batteryOn(id);
    return el("option", { value: id, ...(draft.powers === id ? { selected: "" } : {}) }, other ? `${name} (in place of ${other.name})` : name);
  }))),
  el("button", { class: "btn primary", type: "submit" }, "Add it"));
}
const addBatteryPart = () => [el("div", { class: "battery-head" }, batteryBack(), el("h3", {}, "Add a battery")),
  el("p", { class: "hint" }, "Switch the battery on and keep it close. Works with SmallRig V-locks that have Bluetooth."),
  ...(batteries.found || []).map(foundPart),
  batteries.found && !batteries.found.length ? el("p", {}, "No battery found. Close SmallRig's own app if it is open, as only one can be connected at a time.") : null,
  el("div", { class: "battery-do" }, el("button", { class: "btn", ...(batteries.looking ? { disabled: "" } : {}), onclick: lookForBatteries }, batteries.looking ? "Looking…" : "Look again"),
    el("button", { class: "btn quiet", onclick: closeBattery }, "Done"))];

function renderBatteries() {
  const b = studio.batteries.find((x) => x.id === batteries.open);
  if (batteries.open && batteries.open !== "add" && !b) Object.assign(batteries, { open: "", draft: {} });      // removed on another screen
  const names = batteryKit(), focus = document.activeElement?.closest?.("[data-battery]")?.dataset.battery;
  fill($("#batteryList"), [studio.batteries, studio.batteries.map(batteryWhen), names, batteries.open, batteries.pi, !!room.shut.batteries], batteryList);
  if (focus && !document.activeElement?.closest("[data-battery]")) document.querySelector(`[data-battery="${focus}"]`)?.focus({ preventScroll: true });
  fill($("#batteryPanel"), [batteries.open, b && [b, batteryWhen(b)], batteries.found, batteries.looking, batteries.draft.powers, names, studio.batteries.map((x) => [x.id, x.name, x.powers])],
    () => b ? changePart(b) : batteries.open === "add" ? addBatteryPart() : []);
  $("#lightBatteries").classList.toggle("with-panel", !!batteries.open);
  $("#lightBatteries").parentNode.classList.toggle("battery-open", !!batteries.open);
}
// "Read 2 minutes ago" goes on while nothing else changes
setInterval(() => { if (!lightsOpen()) return; if (studio.batteries.length) renderLights(); askPiBattery(); }, 30000);
