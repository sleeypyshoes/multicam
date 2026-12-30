// Every battery in one small list, from any page: a button that says the lowest level of the lights, on the Cameras page, on the Room page and
// beside the script in the PiPrompter's remote. What each light runs on can be chosen there too, for a swap in the middle of a day.
// The levels are the V-locks' (batteries.py) and the cameras' own. A Bluetooth light's own figure isn't shown: it isn't true (docs/lights.md).
"use strict";

const charge = { from: null, picking: "" };      // from: the button it was opened with. picking: the light whose battery is being chosen
const CHARGE_BUTTONS = ["#chargeBtn", "#roomCharge", "#sideCharge"];

/** A battery drawn as full as it is. */
function chargePic(percent, how = "") {
  const inside = el("i", {});
  inside.style.width = `${percent ?? 0}%`;
  return el("span", { class: `charge-pic ${how}`, "aria-hidden": "true" }, inside);
}
const chargeHow = (b) => (b.low ? "low" : b.missed || b.percent === null ? "old" : "");
// Lights that are joined over Bluetooth can be on a V-lock. A lamp of the house, a strip or a plug-in's light only when one was put on it
const mayHaveBattery = (light) => (!light.home && !light.strip && !light.kit) || !!batteryOn(light.id);

/** [{group, rows: [{id, name, says, percent, how, light}]}]. light: its battery can be chosen. */
function chargeRows() {
  const of = (b) => ({ percent: b.percent, how: chargeHow(b), says: `${b.name}${b.missed ? `. ${batteryWhen(b)}` : b.at ? "" : ". Not read yet"}` });
  const lights = studio.lights.filter(mayHaveBattery), on = new Set(lights.map((l) => l.id));
  const cams = camsOn().filter((c) => c.state.connected && c.state.battery != null);
  const rest = studio.batteries.filter((b) => !on.has(b.powers));
  return [
    { group: "Lights", rows: lights.map((l) => {
      const b = batteryOn(l.id);
      return { id: l.id, name: l.name, light: true, ...(b ? of(b) : { percent: null, how: "old", says: "No battery chosen" }) };
    }) },
    { group: "Cameras", cams: true, rows: cams.map((c) => ({ id: c.id, name: c.name, percent: c.state.battery, how: batteryLow(c.state) ? "low" : "",
      says: c.state.battery_time?.state === "charging" ? "Charging" : c.state.battery_time?.minutes != null ? `About ${fmtMinutes(c.state.battery_time.minutes)} left` : "Its own battery" })) },
    { group: "Everything else", rows: [...rest.filter((b) => poweredBy(b)).map((b) => ({ id: b.id, name: poweredBy(b), ...of(b) })),
      ...(batteries.pi ? [{ id: "pi", name: "Pi's own battery", percent: batteries.pi.percent, how: batteries.pi.low ? "low" : "", says: batteries.pi.plugged ? "On power" : "Not on power" }] : [])] },
    { group: "Spare", spare: true, rows: rest.filter((b) => !poweredBy(b)).map((b) => ({ id: b.id, name: b.name, ...of(b), says: b.missed ? batteryWhen(b) : b.at ? "" : "Not read yet" })) },
  ].filter((g) => g.rows.length);
}
/** The lowest of what is in use and was read lately. A flat spare on a shelf is no news, and the cameras' levels are on their own pictures. */
function lowestCharge(groups) {
  return groups.filter((g) => !g.spare && !g.cams).flatMap((g) => g.rows).filter((r) => r.percent !== null && r.how !== "old")
    .sort((a, b) => (b.how === "low") - (a.how === "low") || a.percent - b.percent)[0] || null;
}

function renderCharge() {
  const groups = chargeRows(), lowest = lowestCharge(groups);
  const words = lowest ? `Batteries. Lowest: ${lowest.name}, ${lowest.percent}%${lowest.how === "low" ? ", low" : ""}` : "Batteries";
  for (const id of CHARGE_BUTTONS) {
    const btn = $(id);
    btn.classList.toggle("hidden", !groups.length);
    btn.classList.toggle("low", lowest?.how === "low");
    setText(btn.querySelector(".charge-say"), lowest ? `${lowest.percent}%` : "–");
    if (btn.title !== words) { btn.title = words; btn.setAttribute("aria-label", words); }
    fill(btn.querySelector(".charge-now"), [lowest?.percent, lowest?.how], () => [chargePic(lowest?.percent, lowest ? lowest.how : "old")]);
  }
  renderSideCams();
  if (chargeOpen()) drawCharge(groups);
}
/** Beside the script: each camera's battery in the order of the pictures, whatever they show, so that one look is enough while recording. */
function renderSideCams() {
  const says = camsOn().map((c) => {
    const s = c.state, there = s.connected && s.battery != null, charging = s.battery_time?.state === "charging", left = there && !charging && s.battery_time?.minutes != null ? fmtMinutes(s.battery_time.minutes) : "";
    return { name: c.name, percent: there ? s.battery : null, how: !there ? "old" : batteryLow(s) ? "low" : "", left: charging && there ? "⚡" : left };
  });
  document.documentElement.classList.toggle("side-has-cams", says.length > 0);
  fill($("#sideCams"), says, () => says.map((c) => el("span", { class: `side-cam ${c.how}` }, el("small", {}, c.name),
    el("span", { class: "side-cam-level" }, chargePic(c.percent, c.how), el("b", {}, c.percent === null ? "–" : `${c.percent}%`), c.left ? el("i", {}, c.left) : null))));
  $("#sideCams").setAttribute("aria-label", `Batteries. ${says.map((c) => `${c.name}: ${c.percent === null ? "not known" : `${c.percent}%${c.how === "low" ? ", low" : ""}`}`).join(". ")}`);
}

const chargeOpen = () => !$("#chargePanel").classList.contains("hidden");
function toggleCharge(btn) {
  if (chargeOpen()) { closeCharge(); return; }
  Object.assign(charge, { from: btn, picking: "" });
  $("#chargePanel").classList.remove("hidden");
  for (const id of CHARGE_BUTTONS) $(id).setAttribute("aria-expanded", String($(id) === btn));
  renderCharge();
  $("#chargePanel button")?.focus({ preventScroll: true });
  askPiBattery().then(renderCharge);
  if (studio.batteries.length) api("POST", "/api/batteries/check").catch(() => { /* the last levels stay, and say how old they are */ });
}
function closeCharge(back = true) {
  if (!chargeOpen()) return;
  $("#chargePanel").classList.add("hidden");
  for (const id of CHARGE_BUTTONS) $(id).setAttribute("aria-expanded", "false");
  if (back) charge.from?.focus({ preventScroll: true });
}
function placeCharge() {
  const box = $("#chargePanel"), shown = charge.from?.getClientRects().length ? charge.from : $("#moreBtn"), at = shown.getBoundingClientRect(), top = Math.min(at.bottom + 6, innerHeight * 0.4);
  box.style.top = `${top}px`;
  box.style.maxHeight = `${innerHeight - top - 8}px`;
  box.style.left = `${Math.max(8, Math.min(at.right - box.offsetWidth, innerWidth - box.offsetWidth - 8))}px`;
}

function drawCharge(groups = chargeRows()) {
  const box = $("#chargePanel"), light = studio.lights.find((l) => l.id === charge.picking), held = box.contains(document.activeElement) && document.activeElement.dataset.key;
  if (!light) charge.picking = "";
  fill(box, [light?.id, light?.name, groups, light && studio.batteries], () => (light ? chargePicker(light) : chargeList(groups)));
  if (held && !box.contains(document.activeElement)) (box.querySelector(`[data-key="${CSS.escape(held)}"]`) || box.querySelector("button"))?.focus({ preventScroll: true });
  placeCharge();
}
const chargeLevel = (r) => [chargePic(r.percent, r.how), el("b", { class: `charge-level ${r.how}` }, r.percent === null ? "–" : `${r.percent}%`)];
const chargeWords = (r) => el("span", { class: "charge-words" }, el("b", {}, r.name), r.says || r.how === "low" ? el("small", { class: r.how === "low" ? "light-problem" : "" }, [r.says, r.how === "low" ? "Low" : ""].filter(Boolean).join(". ")) : null);
function chargeList(groups) {
  return [el("div", { class: "charge-head" }, el("b", {}, "Batteries"), el("button", { class: "btn quiet square", "aria-label": "Close", "data-key": "charge-close", onclick: () => closeCharge() }, icon("close"))),
    ...groups.flatMap((g) => [el("small", { class: "charge-group" }, g.group), ...g.rows.map((r) => (r.light
      ? el("button", { class: "charge-row", "data-charge": r.id, "data-key": `charge-${r.id}`, title: "Choose which battery it is on", onclick: () => { charge.picking = r.id; drawCharge(); } }, chargeWords(r), ...chargeLevel(r), icon("next"))
      : el("div", { class: "charge-row", "data-charge": r.id }, chargeWords(r), ...chargeLevel(r))))])];
}
function chargePicker(light) {
  const now = batteryOn(light.id), back = () => { charge.picking = ""; drawCharge(); };
  const put = async (battery, powers) => { if (await lightsApi("PATCH", `/api/batteries/${battery.id}`, { powers })) back(); };
  const pick = (key, on, go, ...inside) => el("button", { class: `charge-row${on ? " on" : ""}`, role: "radio", "aria-checked": String(on), "data-key": key, onclick: go }, ...inside);
  return [el("div", { class: "charge-head" }, el("button", { class: "btn quiet square", "aria-label": "Back to every battery", "data-key": "charge-back", onclick: back }, icon("back")), el("b", {}, `What is ${light.name} on?`)),
    el("div", { class: "charge-picks", role: "radiogroup", "aria-label": `What ${light.name} is on` },
      studio.batteries.map((b) => pick(`pick-${b.id}`, b === now, () => (b === now ? back() : put(b, light.id)), chargeWords({ name: b.name, says: b === now ? "" : poweredBy(b) ? `On ${poweredBy(b)} now` : "Spare" }), ...chargeLevel({ percent: b.percent, how: chargeHow(b) }))),
      pick("pick-none", !now, () => (now ? put(now, "") : back()), chargeWords({ name: "Mains, or another battery", says: "No level to show" }))),
    el("button", { class: "btn quiet charge-add", "data-key": "charge-add", onclick: () => { closeCharge(false); if (!lightsOpen()) openLights(); lookForBatteries(); } }, icon("plus"), "Add a battery")];
}

function initCharge() {
  for (const id of CHARGE_BUTTONS) $(id).onclick = () => toggleCharge($(id));
  $("#sideCams").onclick = () => toggleCharge($("#sideCams"));
  document.addEventListener("pointerdown", (e) => { if (chargeOpen() && !e.target.closest(["#chargePanel", "#sideCams", ...CHARGE_BUTTONS].join())) closeCharge(false); }, true);
  addEventListener("resize", () => { if (chargeOpen()) placeCharge(); });
}
