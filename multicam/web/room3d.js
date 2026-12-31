// The 3D room on the Room page. The room itself is drawn by Studio (its room builder's page, in a frame here): this file tells it what
// stands where and how it shines, and does what is pressed or moved in it. Where things are stays with room.py, as for the map, so an
// AI and every other screen see the same room. Without Studio there is no 3D room, and the page has its map.
"use strict";

const room3d = { frame: null, ready: false, sent: "", drawn: ["light", "strip", "camera", "person", "blind"],
  plan: [], planning: false, line: null, fresh: "", through: null };      // the lights, cameras and people of the set-up, as they were planned, and whether they are being put there
const room3dAt = () => new URL(window.STUDIO_ROOM).origin;

function showRoom3d(on) {
  const box = $("#room3d");
  box.classList.toggle("hidden", !on);
  if (!on) { if (room3d.through) { endThrough(); syncPlayers(); } return; }
  if (room3d.frame?.dataset.at !== window.STUDIO_ROOM) {
    Object.assign(room3d, { ready: false, sent: "" });
    room3d.frame = el("iframe", { title: "The room in 3D", src: window.STUDIO_ROOM, "data-at": window.STUDIO_ROOM });
    endThrough();
    box.replaceChildren(room3d.frame);
  }
  tellRoom3d();
}
/** Everything it draws, whenever any of it changed. A look that is only being shown is drawn too, as on the map. */
function tellRoom3d() {
  if (!room3d.ready || !room3d.frame) return;
  const r = roomHere();
  // The plan is in the room at once, as the real things it was matched to. Faint is only what nobody has said which one it is, and, while
  // the checklist is open, where the plan has what stands elsewhere
  const all = room3d.plan.length ? planned() : [], doing = room3d.planning && all.length > 0, faint = all.filter((q) => q.real === null || doing && q.real && !q.there).map((q) => q.key);
  const match = Object.fromEntries(all.filter((q) => q.real).map((q) => [q.real, q.key]));
  const things = room.things.filter((t) => (!doing || t.placed) && t.room === room.now && t.shown && !t.worn && room3d.drawn.includes(t.kind) && (t.kind !== "light" && t.kind !== "strip" || lightOf(t.id))).map((t) => {
    const lit = t.kind === "person" || t.kind === "camera" ? [] : shines(t);
    return { id: t.id, name: t.name, kind: t.kind, pic: t.pic, placed: t.placed || t.kind === "person", ...(t.kind === "camera" ? { live: camsOn().some((c) => c.id === t.id && hasPicture(c)) } : {}), x: t.x, y: t.y, z: t.z, yaw: t.yaw, tilt: t.tilt, spread: t.spread, len: t.len || 0,
      on: lit.length > 0, colour: lit[0] || "", power: lit.length ? Math.round(strength(t)) : 0 };
  });
  const says = { type: "room3d", room: { name: r.name, model: r.model || "" }, things, match, open: room.open, planning: doing, faint, shots: room3d.line?.key || "" }, key = JSON.stringify(says);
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
    // Moved, turned, raised, tilted or zoomed in the 3D room, as in the builder. Only what it sent is changed
    const two = (v) => Math.round(v * 100) / 100, has = (k) => Number.isFinite(m[k]), to = { room: room.now };
    if (has("x") && has("y")) Object.assign(to, { x: two(within(m.x, 0, r.w)), y: two(within(m.y, 0, r.d)) });
    if (has("z") && t.kind !== "person") to.z = two(within(m.z, 0, r.h));
    if (has("yaw")) to.yaw = Math.round((m.yaw % 360 + 360) % 360);
    if (has("tilt") && t.kind !== "person") to.tilt = Math.round(within(m.tilt, -90, 60));
    if (has("spread") && t.kind === "camera") to.spread = Math.round(within(m.spread, 5, 170) * 10) / 10;
    room3d.sent = "";      // if it can't be kept, the room is told again where it was
    putThing(t.id, to, "x" in to ? `${t.name}: ${to.y.toFixed(1)} m from the back wall` : "z" in to ? `${t.name}: ${to.z.toFixed(2)} m high` : `${t.name} is turned`);
  } else if (m.type === "room3d-view") showThrough(m);
  else if (m.type === "room3d-saved") toast(m.name ? `Saved as “${String(m.name).slice(0, 60)}”. Your plan is as you made it. It is with your rooms in the 3D room builder.` : "That couldn't be saved. Studio may have 40 set-ups already.", m.name ? "ok" : "error");
  else if (m.type === "room3d-pick") {
    const own = String(m.name || "").trim().slice(0, 40);
    room3d.fresh = String(m.model || "");
    roomChange({ room: { id: r.id, model: String(m.model || ""), w: Number(m.w), d: Number(m.d), h: Number(m.h), ...(own && r.name === "My room" ? { name: own } : {}) } }, `This is ${own || "your 3D room"} now`);
  } else if (m.type === "room3d-plan") {
    endLine(); room3d.plan = Array.isArray(m.pieces) ? m.pieces.filter((q) => q && PLAN_KINDS[q.kind]).slice(0, 40) : [];
    if (room3d.fresh && room3d.fresh === r.model && room3d.plan.length) putAll(true);      // a room that was just picked comes with its whole plan put down
    room3d.fresh = "";
    renderLights();
  }
  else if (m.type === "room3d-shot") {
    if (room3d.line?.key === m.key && m.picture instanceof ImageBitmap) { room3d.line.node.querySelector(".line-plan").getContext("2d").drawImage(m.picture, 0, 0, 640, 360); room3d.line.node.classList.add("drawn"); }
  } else if (m.type === "room3d-faint") {
    if (!room3d.planning) { room3d.planning = true; renderLights(); }
    document.querySelector(`#lightCards [data-planned="${CSS.escape(String(m.key))}"]`)?.scrollIntoView({ block: "center" });
  } else if (m.type === "room3d-map") goRoomTab("map");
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
/** The whole plan put down in one go: each piece's real one, by its name, stands where the plan has it. People the plan has and the room hasn't are added.
 *  What nobody can tell apart stays faint, to be said by hand. One Undo takes it back. */
async function putAll(quiet = false) {
  for (const q of planned()) if (q.kind === "person" && q.real === null) { const made = (await roomChange({ add: { person: q.name } }))?.made?.[0]; if (made) await roomChange({ room: { id: room.now, match: { ...matching(planned()), [q.key]: made } } }); }
  const all = planned(), its = all.filter((q) => q.real && !q.there), left = all.filter((q) => q.real === null).length;
  if (!its.length) { if (!quiet) toast("Everything that is matched is where the plan has it already."); return; }
  await roomChange({ room: { id: room.now, match: matching(all) }, things: Object.fromEntries(its.map((q) => [q.real, planPlace(q)])) },
    `Your plan is in the room: ${its.length === 1 ? "1 thing" : `${its.length} things`} put where you planned. Move whatever is different today${left ? `. ${left === 1 ? "1 is" : `${left} are`} faint: say which real one ${left === 1 ? "it is" : "each is"}` : ""}`);
}
// ---- Looking through a camera in the 3D room: its real picture lies over the room's own, so the two can be matched
const throughCams = () => (room3d.through && lightsOpen() && roomTab() === "3d" ? camsOn().filter((c) => c.id === room3d.through.cam && hasPicture(c)) : []);
function endThrough() {
  if (!room3d.through) return;
  detachView(room3d.through.node);
  room3d.through.node.remove();
  room3d.through = null;
}
function showThrough(m) {
  const cam = camsOn().find((c) => c.id === m.id && hasPicture(c)), at = Array.isArray(m.rect) && m.rect.length === 4 && m.rect.every(Number.isFinite) ? m.rect : null;
  if (!cam || !at) { if (room3d.through) { endThrough(); syncPlayers(); } return; }
  if (room3d.through?.cam !== cam.id) {
    endThrough();
    const node = el("canvas", { class: "room3d-real", "aria-hidden": "true" });
    $("#room3d").append(node);
    room3d.through = { cam: cam.id, node };
    attachView(node, cam.id);
    syncPlayers();
  }
  const f = room3d.frame, s = room3d.through.node.style, W = f.clientWidth, H = f.clientHeight, x0 = at[0] * W, y0 = at[1] * H, w = at[2] * W, h = at[3] * H;
  // Not over the 3D room's own buttons: the picture has a hole where each is
  const holes = (Array.isArray(m.holes) ? m.holes : []).filter((r) => Array.isArray(r) && r.length === 4 && r.every(Number.isFinite)).slice(0, 4)
    .map((r) => { const l = within(r[0] * W - x0, 0, w), t = within(r[1] * H - y0, 0, h), rt = within((r[0] + r[2]) * W - x0, 0, w), b = within((r[1] + r[3]) * H - y0, 0, h); return rt > l && b > t ? `M${l} ${t}H${rt}V${b}H${l}Z` : ""; }).join("");
  Object.assign(s, { left: `${f.offsetLeft + f.clientLeft + x0}px`, top: `${f.offsetTop + f.clientTop + y0}px`, width: `${w}px`, height: `${h}px`, opacity: String(within(Number(m.mix) || 0, 0, 1)),
    clipPath: holes ? `path(evenodd, "M0 0H${w}V${h}H0Z${holes}")` : "" });
}
/** In a thing's own card: which piece of the plan it is, and how far it stands from there. */
function planCard(t) {
  if (roomTab() !== "3d" || !PLAN_KINDS[t.kind]) return null;
  const all = planned(), its = all.filter((q) => q.kind === t.kind), q = all.find((x) => x.real === t.id), light = lightOf(t.id);
  if (!its.length) return null;
  const pick = el("select", { "data-key": "card-plan", onchange: (e) => { const key = e.target.value; e.target.blur(); matchTo(key, t.id); } },
    q ? null : el("option", { value: "", selected: "", disabled: "" }, "Not in your plan"), its.map((x) => el("option", { value: x.key, ...(x === q ? { selected: "" } : {}) }, x.thing && x !== q ? `${x.name}, now ${x.thing.name}` : x.name)));
  const far = q && !q.there && q.off !== null ? `${q.off < 1 ? `${Math.round(q.off * 100)} cm` : `${q.off.toFixed(1)} m`} from where you planned it.` : q?.there ? "Where you planned it." : "";
  return el("div", { class: "room-plan" }, el("label", { class: "light-choice" }, el("span", {}, "In your plan this is"), pick), far ? el("p", { class: "hint" }, far) : null,
    el("div", { class: "choices" },
      light && light.kind !== "switch" ? el("button", { class: "btn", "data-key": "card-flash", title: "The real light goes on for a moment, or off if it is on, so you see which one it is", onclick: () => lightsApi("POST", `/api/lights/${light.id}/blink`, {}) }, "Flash") : null,
      q && !q.there ? el("button", { class: "btn", "data-key": "card-there", onclick: () => putThere([q.key]) }, "Put it where planned") : null,
      q && t.kind === "camera" && camsOn().some((c) => c.id === t.id && hasPicture(c)) ? el("button", { class: "btn", "data-key": "card-line", onclick: () => { room3d.planning = true; lineUp(q); } }, "See the planned shot") : null));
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
  if (roomTab() !== "3d" || !roomHere().model) return null;
  const save = el("button", { class: "btn", "data-key": "as-shot", title: "Keeps the room as it really stands as a set-up of its own. Your plan stays as you made it", onclick: () => room3d.frame?.contentWindow.postMessage({ type: "room3d-save" }, room3dAt()) }, "Save as shot");
  const check = el("button", { class: "btn", "data-key": "check-cams", title: "For a copilot that may see through the cameras", onclick: () => toast("Ask your copilot to “check the room against the cameras”. It looks through each one, and shows faint in the room where it thinks things really stand. You take or leave each. See through the cameras has to be on in Settings.", "info", 15000) }, "Check against the cameras");
  if (!room3d.plan.length) return [save, check];
  const all = planned().filter((q) => q.real !== ""), there = all.filter((q) => q.there).length, away = all.filter((q) => q.real && !q.there).length;
  return [away ? el("button", { class: "btn", "data-key": "plan-all", onclick: () => putAll() }, "Put it all where planned") : null, save, check, el("button", { class: `btn toggle${room3d.planning ? " on" : ""}`, "aria-pressed": String(room3d.planning), "data-key": "plan", onclick: () => {
    room3d.planning = !room3d.planning;
    endLine();
    renderLights();
    if (room3d.planning) $("#lightCards").scrollIntoView({ block: "nearest" });
  } }, `Checklist, ${there} of ${all.length} as planned`)];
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
    el("div", { class: "plan-head" }, el("h3", {}, "Your plan, as a checklist"), el("button", { class: "btn", "data-key": "plan-done", onclick: () => { room3d.planning = false; renderLights(); } }, "Done")),
    el("p", { class: "hint" }, "You don't have to go down this list: everything can be moved in the room itself. It shows which real one each is and what stands elsewhere. Faint in the room is where the plan has those."),
    Object.entries(PLAN_KINDS).map(([kind, name]) => { const its = all.filter((q) => q.kind === kind); return its.length ? el("div", { class: "plan-group" }, el("h4", {}, name), its.map(planRow), kind === "light" && planLit().length ? el("button", { class: "btn", "data-key": "plan-look", onclick: () => planLook() }, "Make a look of its lighting") : null) : null; }),
    to.length > 1 ? el("button", { class: "btn", onclick: () => putThere(to.map((q) => q.key)) }, "They're all there") : null,
    here.length && here.every((q) => q.there) ? [el("p", { class: "hint", role: "status" }, "Everything is where the plan has it. Save it as a scene, and one press brings the lights, gimbals, sliders and live camera back like this."),
      el("button", { class: "btn", "data-key": "plan-scene", onclick: () => openScenes("save") }, "Save it as a scene")] : null)];
}
