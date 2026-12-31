// The 3D room on the Room page. The room itself is drawn by Studio (its room builder's page, in a frame here): this file tells it what
// stands where and how it shines, and does what is pressed or moved in it. Where things are stays with room.py, as for the map, so an
// AI and every other screen see the same room. Without Studio there is no 3D room, and the page has its map.
"use strict";

const room3d = { frame: null, ready: false, sent: "", drawn: ["light", "strip", "camera", "person", "blind"],
  plan: [], planning: false, line: null };      // the lights, cameras and people of the set-up, as they were planned, and whether they are being put there
const room3dAt = () => new URL(window.STUDIO_ROOM).origin;

function showRoom3d(on) {
  const box = $("#room3d");
  box.classList.toggle("hidden", !on);
  if (!on) return;
  if (room3d.frame?.dataset.at !== window.STUDIO_ROOM) {
    Object.assign(room3d, { ready: false, sent: "" });
    room3d.frame = el("iframe", { title: "The room in 3D", src: window.STUDIO_ROOM, "data-at": window.STUDIO_ROOM });
    box.replaceChildren(room3d.frame);
  }
  tellRoom3d();
}
/** Everything it draws, whenever any of it changed. A look that is only being shown is drawn too, as on the map. */
function tellRoom3d() {
  if (!room3d.ready || !room3d.frame) return;
  const r = roomHere();
  const doing = room3d.planning && room3d.plan.length > 0, faint = doing ? planned().filter((q) => q.real !== "" && !q.there).map((q) => q.key) : [];
  const things = room.things.filter((t) => (!doing || t.placed) && t.room === room.now && t.shown && !t.worn && room3d.drawn.includes(t.kind) && (t.kind !== "light" && t.kind !== "strip" || lightOf(t.id))).map((t) => {
    const lit = t.kind === "person" || t.kind === "camera" ? [] : shines(t);
    return { id: t.id, name: t.name, kind: t.kind, pic: t.pic, placed: t.placed || t.kind === "person", x: t.x, y: t.y, z: t.z, yaw: t.yaw, tilt: t.tilt, spread: t.spread, len: t.len || 0,
      on: lit.length > 0, colour: lit[0] || "", power: lit.length ? Math.round(strength(t)) : 0 };
  });
  const says = { type: "room3d", room: { name: r.name, model: r.model || "" }, things, open: room.open, planning: doing, faint, shots: room3d.line?.key || "" }, key = JSON.stringify(says);
  if (key === room3d.sent) return;
  room3d.sent = key;
  room3d.frame.contentWindow.postMessage(says, room3dAt());
}
addEventListener("message", (e) => {
  if (!room3d.frame || e.source !== room3d.frame.contentWindow || e.origin !== room3dAt()) return;
  const m = e.data || {}, t = thingOf(m.id), r = roomHere();
  if (m.type === "room3d-ready") { Object.assign(room3d, { ready: true, sent: "" }); tellRoom3d(); }
  else if (m.type === "room3d-press" && t) openThing(t.id);
  else if (m.type === "room3d-move" && t) {
    const x = Math.round(within(Number(m.x) || 0, 0, r.w) * 100) / 100, y = Math.round(within(Number(m.y) || 0, 0, r.d) * 100) / 100;
    room3d.sent = "";      // if it can't be kept, the room is told again where it was
    putThing(t.id, { room: room.now, x, y }, `${t.name}: ${y.toFixed(1)} m from the back wall`);
  } else if (m.type === "room3d-pick") {
    const own = String(m.name || "").trim().slice(0, 40);
    roomChange({ room: { id: r.id, model: String(m.model || ""), w: Number(m.w), d: Number(m.d), h: Number(m.h), ...(own && r.name === "My room" ? { name: own } : {}) } }, `This is ${own || "your 3D room"} now`);
  } else if (m.type === "room3d-plan") { endLine(); room3d.plan = Array.isArray(m.pieces) ? m.pieces.filter((q) => q && PLAN_KINDS[q.kind]).slice(0, 40) : []; renderLights(); }
  else if (m.type === "room3d-shot") {
    if (room3d.line?.key === m.key && m.picture instanceof ImageBitmap) { room3d.line.node.querySelector(".line-plan").getContext("2d").drawImage(m.picture, 0, 0, 640, 360); room3d.line.node.classList.add("drawn"); }
  } else if (m.type === "room3d-faint") document.querySelector(`#lightCards [data-planned="${CSS.escape(String(m.key))}"]`)?.scrollIntoView({ block: "center" });
  else if (m.type === "room3d-map") goRoomTab("map");
});
document.addEventListener("studio-room", () => { if (lightsOpen()) renderLights(); });

// ---- The plan: which real thing is which in it, and where each should stand. What is matched is kept with the room (its match)
const PLAN_KINDS = { camera: "Cameras", light: "Lights", person: "People" };
const planNear = 0.1;      // metres from the plan that still count as there
const wordsOf = (s) => String(s).toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 2 && !["the", "light", "camera", "key", "person"].includes(w));
function alike(q, t) {
  const a = q.name.trim().toLowerCase(), b = t.name.trim().toLowerCase();
  return a === b ? 3 : a.length > 2 && b.length > 2 && (a.includes(b) || b.includes(a)) ? 2 : wordsOf(`${q.name} ${q.hire}`).some((w) => wordsOf(t.name).some((v) => v.includes(w) || w.includes(v))) ? 1 : 0;
}
/** Each piece of the plan with its real thing: as somebody chose, or by its name. Where only one way is left it is that; else real is null, for a person to say. */
function planned() {
  const kept = roomHere().match || {}, r = roomHere(), real = {}, fits = (q) => room.things.filter((t) => t.kind === q.kind && !t.worn);
  for (const q of room3d.plan) if (kept[q.key] === "" || fits(q).some((t) => t.id === kept[q.key])) real[q.key] = kept[q.key];
  const free = (q) => fits(q).filter((t) => !Object.values(real).includes(t.id)), left = (kind) => room3d.plan.filter((q) => q.kind === kind && !(q.key in real));
  for (const least of [3, 2, 1]) for (const q of room3d.plan) if (!(q.key in real)) { const t = free(q).find((x) => alike(q, x) >= least); if (t) real[q.key] = t.id; }
  for (const kind of Object.keys(PLAN_KINDS)) {
    const its = left(kind), some = its.length ? free(its[0]) : [];
    if (some.length && some.length <= its.length) some.forEach((t, i) => { real[its[i].key] = t.id; });
  }
  return room3d.plan.map((q) => {
    const t = thingOf(real[q.key]), x = Math.round(within(Number(q.x) || 0, 0, r.w) * 100) / 100, y = Math.round(within(Number(q.y) || 0, 0, r.d) * 100) / 100;
    const off = t?.placed && t.room === room.now ? Math.hypot(t.x - x, t.y - y) : null;
    return { ...q, x, y, z: within(Number(q.z) || 0, 0, r.h), real: q.key in real ? real[q.key] : null, thing: t, off, there: off !== null && off <= planNear };
  });
}
const matching = (all) => Object.fromEntries(all.filter((q) => q.real !== null).map((q) => [q.key, q.real]));
const planPlace = (q) => ({ room: room.now, x: q.x, y: q.y, yaw: q.yaw, ...(q.kind === "person" ? {} : { z: Math.round(q.z * 100) / 100, tilt: q.tilt, spread: q.spread }), ...(q.pic && lightOf(q.real) ? { pic: q.pic } : {}) });
function putThere(some) {
  const all = planned(), its = all.filter((q) => some.includes(q.key) && q.real);
  if (its.length) roomChange({ room: { id: room.now, match: matching(all) }, things: Object.fromEntries(its.map((q) => [q.real, planPlace(q)])) }, its.length === 1 ? `${its[0].thing.name} is where the plan has it` : `${its.length} things are where the plan has them`);
}
async function matchTo(key, id) {
  let all = planned();
  const q = all.find((x) => x.key === key), other = id && all.find((x) => x.real === id && x !== q), was = q.real;
  if (id === "+") {      // a person in the plan who isn't in the room yet
    const made = (await roomChange({ add: { person: q.name } }))?.made?.[0];
    if (!made) return;
    id = made;
  }
  if (other) other.real = was || null;
  q.real = id;
  roomChange({ room: { id: room.now, match: matching(all) } }, other && was ? `Swapped: ${thingOf(was).name} is now ${other.name}` : "");
}
function planButton() {
  if (roomTab() !== "3d" || !room3d.plan.length) return null;
  const all = planned().filter((q) => q.real !== ""), there = all.filter((q) => q.there).length;
  return el("button", { class: `btn toggle${room3d.planning ? " on" : ""}`, "aria-pressed": String(room3d.planning), "data-key": "plan", onclick: () => {
    room3d.planning = !room3d.planning;
    endLine();
    renderLights();
    if (room3d.planning) $("#lightCards").scrollIntoView({ block: "nearest" });
  } }, `Set up from your plan, ${there} of ${all.length} there`);
}
/** A colour of the plan as a light is set: a white by its warmth where it is near one, else a colour. */
function litAs(hex, light) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)), high = Math.max(r, g, b), span = high - Math.min(r, g, b);
  let best = 5600, off = Infinity;
  for (let k = 2000; k <= 10000; k += 100) { const [x, y, z] = warmth(k).match(/[\d.]+/g).map(Number), far = Math.hypot(x - r * 255 / (high || 1), y - g * 255 / (high || 1), z - b * 255 / (high || 1)); if (far < off) { off = far; best = k; } }
  if (light.kind !== "colour" || off < 28) return { mode: "white", kelvin: best };
  const h = !span ? 0 : high === r ? (g - b) / span : high === g ? 2 + (b - r) / span : 4 + (r - g) / span;
  return { mode: "colour", hue: Math.round((h * 60 + 360) % 360), saturation: Math.round(span / (high || 1) * 100) };
}
const planLit = () => planned().filter((q) => q.kind === "light" && lightOf(q.real) && /^#[0-9a-f]{6}$/i.test(q.colour || ""));
/** The plan's lighting as a look of the real lights. The room shows it, and nothing real changes until somebody goes to it. */
async function planLook(replace = false) {
  const lights = Object.fromEntries(planLit().map((q) => [q.real, { on: !!q.on, brightness: Math.round(within(Number(q.power) || 0, 0, 100)), ...litAs(q.colour, lightOf(q.real)) }]));
  try {
    room.look = (await api("POST", "/api/looks", { name: roomHere().name, lights, air: [], replace })).id;
    room3d.planning = false;
    renderLights();
    toast(`${roomHere().name} is a look now`, "ok");
    $("#lightTop").scrollIntoView({ block: "nearest" });
  } catch (e) {
    if (e.data?.exists && await ask(`${e.message}. Replace it with the lighting in your plan?`, "Replace")) return planLook(true);
    if (!e.data?.exists) toast(e.message, "error");
  }
}
// ---- Lining up a camera: its planned shot beside its live picture, or over it. The person moves the real one
const lineCams = () => (room3d.line && lightsOpen() && room3d.planning && roomTab() === "3d" ? camsOn().filter((c) => c.id === room3d.line.cam && hasPicture(c)) : []);
function lineUp(q) {
  endLine();
  if (q) {
    const plan = el("canvas", { class: "line-plan", width: 640, height: 360 }), real = el("canvas"), node = el("section", { class: "plan line" });
    const mix = el("input", { type: "range", min: 0, max: 100, value: 50, "aria-label": "How much of the plan shows" }), show = () => { plan.style.opacity = node.classList.contains("over") ? mix.value / 100 : 1; };
    const way = (over, words) => el("button", { class: `btn toggle${over ? "" : " on"}`, "aria-pressed": String(!over), "data-key": over ? "line-over" : "line-beside", onclick: (e) => {
      node.classList.toggle("over", over);
      for (const b of e.currentTarget.parentElement.children) { const on = b === e.currentTarget; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); }
      show();
    } }, words);
    mix.oninput = show;
    node.append(el("div", { class: "plan-head" }, el("h3", {}, `${q.name}, ${q.thing.name}`), el("button", { class: "btn", "data-key": "line-back", onclick: () => { endLine(); renderLights(); syncPlayers(); } }, "Back")),
      el("p", { class: "hint" }, `Move the real camera until its picture matches the plan. ${q.says}${q.says ? ", " : ""}${q.z.toFixed(1)} m high.`),
      el("div", { class: "line-ways", role: "group", "aria-label": "Show the plan" }, way(false, "One above the other"), way(true, "On top")),
      el("div", { class: "line-pics" }, el("div", { class: "line-pic gg-on-picture" }, plan, el("span", { class: "badge" }, "The plan")), el("div", { class: "line-pic gg-on-picture line-real" }, real, el("span", { class: "badge" }, `${q.thing.name}, now`))),
      el("label", { class: "line-mix" }, el("span", {}, "How much of the plan shows"), mix),
      el("button", { class: "btn primary", "data-key": "line-done", onclick: () => { endLine(); putThere([q.key]); renderLights(); syncPlayers(); } }, "It matches"));
    room3d.line = { key: q.key, cam: q.real, node, real };
    attachView(real, q.real);
  }
  renderLights();
  syncPlayers();
}
function endLine() {
  if (room3d.line) detachView(room3d.line.real);
  room3d.line = null;
}
function planRow(q) {
  const some = room.things.filter((t) => t.kind === q.kind && !t.worn), light = lightOf(q.real), pick = el("select", { "aria-label": `Which one is ${q.name}`, "data-key": "plan-real", onchange: (e) => { const to = e.target.value; e.target.blur(); matchTo(q.key, to); } },
    q.real === null ? el("option", { value: "?", selected: "", disabled: "" }, "Choose which one") : null,
    some.map((t) => el("option", { value: t.id, ...(t.id === q.real ? { selected: "" } : {}) }, t.name)), q.kind === "person" ? el("option", { value: "+" }, `Add ${q.name}`) : null,
    el("option", { value: "", ...(q.real === "" ? { selected: "" } : {}) }, "Not here today"));
  const m = (n) => `${n.toFixed(1)} m`, says = [`${m(q.x)} from the left wall, ${m(q.y)} from the back wall${q.kind === "person" ? "" : `, ${m(q.z)} high`}`, q.says].filter(Boolean).join(". ");
  return el("div", { class: `plan-row${q.there ? " there" : ""}`, "data-planned": q.key, "data-light": q.key },
    el("div", { class: "plan-what" }, roomPic(q.kind === "person" ? "stand" : q.kind === "camera" ? "camera" : q.pic || "light"), el("div", {}, el("b", {}, q.name), el("p", { class: "hint" }, says))),
    el("div", { class: "plan-acts" }, pick,
      light && light.kind !== "switch" ? el("button", { class: "btn", "data-key": "plan-flash", title: "The real light goes on for a moment, or off if it is on, so you see which one it is", onclick: () => lightsApi("POST", `/api/lights/${light.id}/blink`, {}) }, "Flash") : null,
      q.kind === "camera" && camsOn().some((c) => c.id === q.real && hasPicture(c)) ? el("button", { class: "btn", "data-key": "plan-line", onclick: () => lineUp(q) }, "Line it up") : null,
      q.real ? el("button", { class: `btn${q.there ? "" : " primary"}`, "data-key": "plan-there", ...(q.there ? { disabled: "" } : {}), onclick: () => putThere([q.key]) }, q.there ? "✓ There" : "It's there") : null),
    q.real && !q.there && q.off !== null ? el("p", { class: "hint" }, `${q.thing.name} is ${q.off < 1 ? `${Math.round(q.off * 100)} cm` : m(q.off)} from there now. If it has to stay, that's fine.`) : null);
}
/** In place of the lights beside the 3D room, while somebody puts the kit out. */
function planPart() {
  if (room3d.line) return [room3d.line.node];
  const all = planned(), to = all.filter((q) => q.real && !q.there), here = all.filter((q) => q.real !== "");
  return [el("section", { class: "plan" },
    el("div", { class: "plan-head" }, el("h3", {}, "Set up from your plan"), el("button", { class: "btn", "data-key": "plan-done", onclick: () => { room3d.planning = false; renderLights(); } }, "Done")),
    el("p", { class: "hint" }, "Say which real one each is, and put it where the plan has it. What is faint in the room is only planned. If one has to stand elsewhere, drag it there once it's in the room."),
    Object.entries(PLAN_KINDS).map(([kind, name]) => { const its = all.filter((q) => q.kind === kind); return its.length ? el("div", { class: "plan-group" }, el("h4", {}, name), its.map(planRow), kind === "light" && planLit().length ? el("button", { class: "btn", "data-key": "plan-look", onclick: () => planLook() }, "Make a look of its lighting") : null) : null; }),
    to.length > 1 ? el("button", { class: "btn", onclick: () => putThere(to.map((q) => q.key)) }, "They're all there") : null,
    here.length && here.every((q) => q.there) ? [el("p", { class: "hint", role: "status" }, "Everything is where the plan has it. Save it as a scene, and one press brings the lights, gimbals, sliders and live camera back like this."),
      el("button", { class: "btn", "data-key": "plan-scene", onclick: () => openScenes("save") }, "Save it as a scene")] : null)];
}
