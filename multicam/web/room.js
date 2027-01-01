// The Room page, in place of the plain cards of Lights: a map of the room in metres, seen from above until it is dragged round, and small
// cards beside it that open for the rest. The computer keeps where things are (room.py), so every screen and an AI see the same room.
"use strict";

const room = { rooms: [], now: "", groups: [], things: [], areas: [], at: "", back: 0,        // as the computer says
  az: 0, el: 90, zoom: 1, open: "", look: "", area: "", shut: { cams: true, people: true }, size: false, held: null, turning: 0, find: "",
  tab: (() => { try { return { list: "list", plan: "map" }[localStorage.getItem("roomTab")] || "3d"; } catch { return "3d"; } })(), kept: true, rows: {}, sort: "mine", naming: "", add: null,      // the list (room-list.js)
  names: (() => { try { return localStorage.getItem("roomNames") === "1"; } catch { return false; } })() };
const ROOM_W = 1000, ROOM_H = 800, ROOM_EDGE = 56, RAD = Math.PI / 180;
const within = (v, low, high) => Math.max(low, Math.min(high, v));
const roomHere = () => room.rooms.find((r) => r.id === room.now) || { id: "", name: "", w: 4, d: 4, h: 2.4 };
/** What the page shows the room as. The 3D room is Studio's (room3d.js), so without Studio it is the map. */
// A map remembered from last time gives way once the room has a 3D room: that is what the page is for (Suhail, 1 Jan). Pressing Map still shows it
const roomTab = () => (room.tab === "3d" ? (window.STUDIO_ROOM ? "3d" : "map") : room.tab === "map" && room.kept && window.STUDIO_ROOM && roomHere().model ? "3d" : room.tab);
const thingOf = (id) => room.things.find((t) => t.id === id);
const lightOf = (id) => studio.lights.find((l) => l.id === id);
const roomView = () => (room.el > 84 ? "top" : room.el < 10 ? "side" : "turned");
const pointing = (yaw, tilt) => { const c = Math.cos(tilt * RAD); return [Math.sin(yaw * RAD) * c, -Math.cos(yaw * RAD) * c, Math.sin(tilt * RAD)]; };
const heading = (t) => pointing(t.yaw, t.kind === "person" || flat(t) ? 0 : t.tilt);
const flat = (t) => t.kind === "strip" || t.kind === "blind";      // along a wall: a line on the map, with no icon

function takeRoom(msg) {
  if (!msg || room.held) return;      // nothing jumps under a finger; what it does is sent when it lets go
  Object.assign(room, { rooms: msg.rooms, now: msg.now, groups: msg.groups, things: msg.things, areas: msg.areas || [], at: msg.at || "", back: msg.back });
  if (lightsOpen()) renderLights();
}
/** Asks for a change. Meanwhile what was dragged stays where it was put. */
async function roomChange(change, said = "") {
  const done = await lightsApi("POST", "/api/room", change);
  if (!done) { const now = await lightsApi("GET", "/api/room"); if (now) takeRoom(now); return null; }
  if (said) {      // Undo is for the last change, so only the last one offers it
    if (toasts.cards.includes(room.said)) closeToast(room.said);
    undoToast(said, () => lightsApi("POST", "/api/room/back"));
    room.said = toasts.cards.find((c) => c.text === said);
  }
  return done;
}
const putThing = (id, at, said) => roomChange({ things: { [id]: at } }, said);

// ---- Colours of light, as they leave the light
const hex2 = (v) => Math.round(within(v, 0, 255)).toString(16).padStart(2, "0");
function hslHex(h, s, l) { const a = s * Math.min(l, 1 - l), f = (n) => { const k = (n + h / 30) % 12; return hex2(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)))); }; return `#${f(0)}${f(8)}${f(4)}`; }
function lightHex(light, s = light.state) {
  if (light.kind === "switch" || light.kind === "dim") return warmHex(2900);
  return s.mode === "colour" ? hslHex(s.hue, 1, 1 - s.saturation / 200) : warmHex(s.kelvin);
}
const warmHex = (k) => `#${warmth(k).match(/\d+/g).map((v) => hex2(Number(v))).join("")}`;
/** A look that the map shows before anybody goes to it. This screen's own; nothing in the room changes for it. */
const shownLook = () => studio.looks.find((l) => l.id === room.look);
const onMapNow = (light) => shownLook()?.lights[light.id] || light.state;
function shines(t, now = false) {      // the colours it gives on the map, or really: none when it is off
  if (t.kind === "blind") return blindAt(t, now) > 0 ? [warmHex(8000)] : [];      // daylight
  const light = lightOf(t.id), s = light && (now ? light.state : onMapNow(light));
  if (!s?.on) return [];
  const effect = s.effect;
  return [lightHex(light, s), ...(t.kind === "strip" && effect?.name && effect.name !== "Solid" ? effect.colours.filter((c) => c !== "#000000") : [])];
}
const blindAt = (t, now = false) => (!now && shownLook()?.air?.[t.id] || airOf(t.id)?.state)?.open || 0;
const strength = (t, light = lightOf(t.id)) => (t.kind === "blind" ? blindAt(t) * 0.35 : light.kind === "switch" ? 100 : onMapNow(light).brightness);

// ---- Room and screen. x goes right, y from the back wall to the front, z up, in metres. az turns the room, el is how far up it is seen from
function roomFrame() {
  const r = roomHere(), W = ROOM_W - 2 * ROOM_EDGE, H = ROOM_H - 2 * ROOM_EDGE, a = room.az * RAD, e = room.el * RAD, se = Math.sin(e), ce = Math.cos(e), wide = Math.hypot(r.w, r.d);
  const flat = Math.min(W / r.w, H / r.d), any = Math.min(W / wide, H / (wide * se + r.h * ce)), t = Math.min(1, Math.max((90 - room.el) / 30, Math.abs(Math.sin(a)) * 3));
  return { k: (flat + (any - flat) * t) * room.zoom, ca: Math.cos(a), sa: Math.sin(a), se, ce, r };
}
function onScreen(x, y, z = 0, f = roomFrame()) {
  const X = x - f.r.w / 2, Y = y - f.r.d / 2;
  return [ROOM_W / 2 + (X * f.ca + Y * f.sa) * f.k, ROOM_H / 2 + ((Y * f.ca - X * f.sa) * f.se - (z - f.r.h / 2) * f.ce) * f.k];
}
const nearness = (x, y, z, f = roomFrame()) => ((y - f.r.d / 2) * f.ca - (x - f.r.w / 2) * f.sa) * f.ce + z * f.se;
/** The place in the room under a point on the screen, at the height of t; seen from the side, at its depth. */
function inRoom(px, py, t) {
  const f = roomFrame(), a = (px - ROOM_W / 2) / f.k, b = (py - ROOM_H / 2) / f.k, side = roomView() === "side", own = (t.y - f.r.d / 2) * f.ca - (t.x - f.r.w / 2) * f.sa;
  const deep = side ? own : (b + (t.z - f.r.h / 2) * f.ce) / f.se;
  return { x: a * f.ca - deep * f.sa + f.r.w / 2, y: a * f.sa + deep * f.ca + f.r.d / 2, ...(side ? { z: f.r.h / 2 - (b - own * f.se) / f.ce } : {}) };
}
function turnRoom(az, el) {      // goes there by turning, the short way round
  cancelAnimationFrame(room.turning);
  const from = { az: room.az, el: room.el, zoom: room.zoom }, way = ((az - from.az + 540) % 360) - 180, began = performance.now(), quick = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const step = (now) => {
    const x = quick ? 1 : within((now - began) / 650, 0, 1), e = x * x * (3 - 2 * x);
    Object.assign(room, { az: x === 1 ? az : from.az + way * e, el: from.el + (el - from.el) * e, zoom: from.zoom + (1 - from.zoom) * e });
    drawRoom();
    if (x < 1) room.turning = requestAnimationFrame(step);
  };
  step(began);
}

/** Where the light of t ends: on the first wall, floor or ceiling it meets, as an outline on the screen. */
function beamOf(t, f) {
  const r = f.r, n = heading(t), u = Solid.unit(Solid.cross(n, Math.abs(n[2]) > 0.95 ? [1, 0, 0] : [0, 0, 1])), w = Solid.cross(u, n), half = (t.spread / 2) * RAD, points = [];
  const along = Math.abs(n[0]) > 0.7 ? "y" : "x", from = flat(t) ? [-1, 1].map((s) => ({ ...t, [along]: t[along] + s * t.len / 2 })) : [t];
  for (const o of from) {
    const p = [o.x, o.y, o.z];
    points.push(p);
    for (let i = 0; i <= 24; i++) {
      const a = i * 15 * RAD, v = i === 24 ? n : n.map((q, j) => q * Math.cos(half) + (u[j] * Math.cos(a) + w[j] * Math.sin(a)) * Math.sin(half));
      const far = Math.min(...[r.w, r.d, r.h].map((max, j) => (v[j] > 1e-6 ? (max - p[j]) / v[j] : v[j] < -1e-6 ? -p[j] / v[j] : 99)).map((q) => Math.max(0, q)));
      points.push(Solid.add(p, v, far));
    }
  }
  const sorted = points.map((p) => onScreen(...p, f)).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const hull = (ps) => {      // the outline round them all
    const o = [];
    for (const q of ps) { while (o.length > 1 && (o.at(-1)[0] - o.at(-2)[0]) * (q[1] - o.at(-2)[1]) - (o.at(-1)[1] - o.at(-2)[1]) * (q[0] - o.at(-2)[0]) <= 0) o.pop(); o.push(q); }
    return o.slice(0, -1);
  };
  return [...hull(sorted), ...hull([...sorted].reverse())];
}
const onMap = () => room.things.filter((t) => t.room === room.now && t.shown);

function paintRoom() {
  const c = $("#roomCanvas");
  if (!c) return;
  const g = c.getContext("2d"), f = roomFrame(), r = f.r, view = roomView(), look = getComputedStyle(c), colour = (name) => look.getPropertyValue(name).trim(), at = (x, y, z = 0) => onScreen(x, y, z, f);
  const scale = Math.min(2, window.devicePixelRatio || 1) * Math.max(0.3, c.clientWidth / ROOM_W), W = Math.round(ROOM_W * scale), H = Math.round(ROOM_H * scale);
  if (c.width !== W || c.height !== H) Object.assign(c, { width: W, height: H });
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.clearRect(0, 0, ROOM_W, ROOM_H);
  const path = (ps, close = true) => { g.beginPath(); ps.forEach((p, i) => (i ? g.lineTo(...p) : g.moveTo(...p))); if (close) g.closePath(); };
  const line = (ps, col, wide, dash = [], close = true) => { path(ps, close); g.strokeStyle = colour(col); g.lineWidth = wide; g.setLineDash(dash); g.stroke(); g.setLineDash([]); };
  const floor = [at(0, 0), at(r.w, 0), at(r.w, r.d), at(0, r.d)];
  path(floor);
  g.fillStyle = colour("--raised");
  g.fill();
  // The walls behind, as a doll's house has them: the ones in front would hide the room
  if (view !== "top") for (const [a, b, x, y] of [[0, 0, r.w, 0], [r.w, 0, r.w, r.d], [r.w, r.d, 0, r.d], [0, r.d, 0, 0]]) {
    if (nearness((a + x) / 2, (b + y) / 2, 0, f) >= nearness(r.w / 2, r.d / 2, 0, f) - 0.05) continue;
    path([at(a, b), at(a, b, r.h), at(x, y, r.h), at(x, y)]);
    g.fill();
    line([at(a, b), at(a, b, r.h), at(x, y, r.h), at(x, y)], "--line", 3);
  }
  for (let i = 1; i < r.w; i++) line([at(i, 0), at(i, r.d)], "--raised-2", 1.5, [], false);
  for (let i = 1; i < r.d; i++) line([at(0, i), at(r.w, i)], "--raised-2", 1.5, [], false);
  for (const a of areasHere()) {
    path([at(a.x, a.y), at(a.x + a.w, a.y), at(a.x + a.w, a.y + a.d), at(a.x, a.y + a.d)]);
    g.fillStyle = `${colour("--accent-text")}${a.id === room.at ? "3d" : "1a"}`;
    g.fill();
    if (a.id === room.area) line([at(a.x, a.y), at(a.x + a.w, a.y), at(a.x + a.w, a.y + a.d), at(a.x, a.y + a.d)], "--accent-text", 2);
  }
  const things = onMap(), chosen = things.find((t) => t.id === room.open);
  for (const t of things) {
    const lit = shines(t);
    if (!lit.length) continue;
    const [x, y] = at(t.x, t.y, t.z), strong = (0.16 + strength(t) / 200) * (chosen && chosen !== t ? 0.65 : 1), far = (flat(t) ? 0.34 : 0.62) * ROOM_W, glow = g.createRadialGradient(x, y, 0, x, y, far);
    for (const [where, part] of [[0, strong], [0.55, strong * 0.38], [1, 0.03]]) glow.addColorStop(where, lit[0] + hex2(part * 255));
    path(beamOf(t, f));
    g.fillStyle = glow;
    g.fill();
  }
  line(floor, "--line", 6);
  for (const t of things) if (t.kind === "camera" && !t.worn && (t === chosen || view === "top")) line(beamOf(t, f), "--muted", 2, [3, 8]);
  if (view === "top") {
    for (const t of things.filter(flat)) {
      const a = Math.abs(heading(t)[0]) > 0.7 ? [0, 1] : [1, 0], end = (s) => at(t.x + a[0] * s * t.len / 2, t.y + a[1] * s * t.len / 2, t.z);
      path([end(-1), end(1)], false);
      Object.assign(g, { strokeStyle: shines(t)[0] || colour("--muted"), lineWidth: 9, lineCap: "round" });
      g.stroke();
      g.lineCap = "butt";
    }
  } else {
    const S = new Solid(at, (x, y, z) => nearness(x, y, z, f), [-f.sa * f.ce, f.ca * f.ce, f.se], Solid.unit([0.35 - f.sa * 0.5, 0.2 + f.ca * 0.5, 0.9]));
    for (const t of things) buildThing(S, t, r.h, heading(t), shines(t), t.kind === "blind" ? blindAt(t) : 0);
    S.draw(g, f.k);
  }
  if (chosen && chosen.kind !== "person") {
    if (!["camera", "fan", "air"].includes(chosen.kind)) line(beamOf(chosen, f), "--accent-text", 2);
    if (view !== "top") line([at(chosen.x, chosen.y, chosen.z), at(chosen.x, chosen.y)], "--accent-text", 2, [4, 6], false);
    if (canAim(chosen)) line([at(chosen.x, chosen.y, chosen.z), aimTip(chosen, f)], "--accent-text", 3, [], false);
  }
  if (view === "top") {
    const [x, y] = [ROOM_W - ROOM_EDGE, ROOM_H - 20];
    line([[x - f.k, y], [x, y]], "--muted", 2, [], false);
    Object.assign(g, { fillStyle: colour("--muted"), font: "20px sans-serif", textAlign: "right" });
    g.fillText("1 m", x, y - 8);
  }
}
const areasHere = () => room.areas.filter((a) => a.room === room.now);
const canAim = (t) => !flat(t) && t.kind !== "air" && t.kind !== "person" && t.pic !== "ceiling" && !t.worn;
function aimTip(t, f) {
  const side = roomView() === "side", n = pointing(t.yaw, side ? t.tilt : 0), far = side ? 0.6 / Math.max(0.35, Math.hypot(n[1], n[2])) : 0.72;
  return onScreen(t.x + n[0] * far, t.y + n[1] * far, t.z + n[2] * far, f);
}

/** What moves with the view: the picture, and over it the buttons that things are moved by. */
function drawRoom() {
  paintRoom();
  const f = roomFrame(), view = roomView(), map = $("#roomMap .room-map"), put = (node, [x, y]) => { node.style.left = `${x / ROOM_W * 100}%`; node.style.top = `${y / ROOM_H * 100}%`; };
  if (!map) return;
  map.dataset.view = view;
  for (const b of document.querySelectorAll("#roomMap [data-view-is]")) { const on = b.dataset.viewIs === view; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); }
  for (const pin of map.querySelectorAll(".room-pin")) {
    const t = thingOf(pin.dataset.pin);
    if (!t) continue;
    put(pin, onScreen(t.x, t.y, t.kind === "person" && view !== "top" ? 1.2 : t.z, f));
    const n = pointing(t.yaw, 0), a = onScreen(t.x, t.y, t.z, f), b = onScreen(t.x + n[0], t.y + n[1], t.z, f), round = t.pic === "lamp" || t.pic === "ceiling";
    pin.querySelector(".room-pic").style.transform = round ? "" : `rotate(${Math.round(Math.atan2(b[0] - a[0], a[1] - b[1]) / RAD)}deg)`;
  }
  for (const label of map.querySelectorAll(".room-area")) {
    const a = room.areas.find((x) => x.id === label.dataset.area);
    if (a) put(label, view === "top" ? onScreen(a.x, a.y, 0, f) : onScreen(a.x + a.w / 2, a.y + a.d / 2, 0, f));
  }
  const aim = map.querySelector(".room-aim"), t = thingOf(room.open);
  if (aim && t) put(aim, aimTip(t, f));
}

// ---- Moving things. What is held is moved here and sent once it is let go
function holdRoom(e, held) {
  if (e.button) return;
  e.stopPropagation();
  cancelAnimationFrame(room.turning);
  const map = $("#roomMap .room-map"), area = held.does === "area" && room.areas.find((a) => a.id === held.id), t = area ? { x: area.x, y: area.y, z: 0 } : held.id && thingOf(held.id), from = { x: e.clientX, y: e.clientY, az: room.az, el: room.el };
  let moved = false;
  const box = map.getBoundingClientRect(), spot = (m) => [((m.clientX - box.left) / box.width) * ROOM_W, ((m.clientY - box.top) / box.height) * ROOM_H];
  const move = (m) => {
    if (m.pointerId !== e.pointerId) return;
    if (!moved && Math.hypot(m.clientX - from.x, m.clientY - from.y) < 5) return;
    if (!moved) { moved = true; room.held = held; if (t && t.worn && held.does === "move") { t.worn = ""; held.off = true; } }
    if (held.does === "turn") {
      const el = within(from.el + (m.clientY - from.y) * 0.4, 0, 90);
      Object.assign(room, { az: from.az - (m.clientX - from.x) * 0.45, el: el > 85 ? 90 : el });
    } else {
      const r = roomHere(), q = inRoom(...spot(m), t), side = roomView() === "side";
      if (area) { if (!side) { held.grip = held.grip || [q.x - area.x, q.y - area.y]; Object.assign(area, { x: within(q.x - held.grip[0], 0, r.w - area.w), y: within(q.y - held.grip[1], 0, r.d - area.d) }); } }
      else if (held.does === "aim" && side) t.tilt = Math.round(within(Math.atan2(q.z - t.z, Math.max(0.05, Math.hypot(q.x - t.x, q.y - t.y))) / RAD, -90, 60));
      else if (held.does === "aim") t.yaw = Math.round((Math.atan2(q.x - t.x, t.y - q.y) / RAD + 360) % 360);
      else {
        Object.assign(t, { x: within(q.x, 0.04, r.w - 0.04), y: within(q.y, 0.04, r.d - 0.04), ...(side && t.kind !== "person" ? { z: within(q.z, 0.05, r.h - 0.05) } : {}) });
        if (flat(t) && !side) Object.assign(t, [[q.x, { x: 0.04, yaw: 90 }], [r.w - q.x, { x: r.w - 0.04, yaw: 270 }], [q.y, { y: 0.05, yaw: 180 }], [r.d - q.y, { y: r.d - 0.05, yaw: 0 }]].sort((a, b) => a[0] - b[0])[0][1]);
      }
    }
    drawRoom();
  };
  const end = (m) => {
    if (m.pointerId !== e.pointerId) return;
    for (const [type, does] of [["pointermove", move], ["pointerup", end], ["pointercancel", end]]) window.removeEventListener(type, does);
    room.held = null;
    if (!moved) return;
    room.dragged = true;      // the click that comes after a drag is not a press
    setTimeout(() => { room.dragged = false; }, 0);
    if (!t) return;
    if (area) { roomChange({ area: { id: area.id, x: Math.round(area.x * 100) / 100, y: Math.round(area.y * 100) / 100 } }, `${area.name} is moved on the map`); return; }
    if (held.does === "aim") { putThing(t.id, roomView() === "side" ? { tilt: t.tilt } : { yaw: t.yaw }, `${t.name} is turned on the map`); return; }
    const who = t.kind === "camera" && roomWearer(t), round = (v) => Math.round(v * 100) / 100;
    if (who) { putThing(t.id, { worn: who.id }, `${who.name} wears ${t.name} now. It goes where they go`); return; }
    putThing(t.id, { room: room.now, x: round(t.x), y: round(t.y), ...(t.kind === "person" ? {} : { z: round(t.z) }), ...(flat(t) ? { yaw: t.yaw } : {}), ...(held.off ? { worn: "", tilt: 0 } : {}) },
      held.off ? `${t.name} is off again` : `${t.name}: ${t.y.toFixed(1)} m from the back wall${t.kind === "person" ? "" : `, ${t.z.toFixed(1)} m up`}`);
  };
  for (const [type, does] of [["pointermove", move], ["pointerup", end], ["pointercancel", end]]) window.addEventListener(type, does);
}
function roomWearer(t) {      // a camera that is dropped on somebody
  const a = onScreen(t.x, t.y, t.z);
  return onMap().find((p) => { const b = onScreen(p.x, p.y, 1.65); return p.kind === "person" && Math.hypot(a[0] - b[0], a[1] - b[1]) < 46; });
}
function nudge(e, t) {
  const by = { ArrowLeft: [-0.1, 0], ArrowRight: [0.1, 0], ArrowUp: [0, -0.1], ArrowDown: [0, 0.1] }[e.key];
  if (!by || t.worn) return;
  e.preventDefault();
  const r = roomHere(), side = roomView() === "side", round = (v) => Math.round(v * 100) / 100;
  if (side && t.kind !== "person") Object.assign(t, { y: round(within(t.y + by[0], 0, r.d)), z: round(within(t.z - by[1], 0, r.h)) });
  else Object.assign(t, { x: round(within(t.x + by[0], 0, r.w)), y: round(within(t.y + by[1], 0, r.d)) });
  drawRoom();
  clearTimeout(room.nudged);
  room.held = room.held || { does: "nudge" };
  room.nudged = setTimeout(() => { room.held = null; putThing(t.id, { room: room.now, x: t.x, y: t.y, ...(t.kind === "person" ? {} : { z: t.z }) }); }, 400);
}

function openThing(id) {
  room.open = room.open === id ? "" : id;
  const t = thingOf(room.open);
  if (t) room.shut[t.group] = false;
  renderLights();
  if (t) document.querySelector(`#lightCards [data-thing="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
}

// ---- The map
function mapPart() {
  const view = (name, words, az, height) => el("button", { class: "btn toggle", "data-view-is": name, "aria-pressed": "false", onclick: () => turnRoom(az, height) }, words);
  const pin = (t) => {
    const lit = shines(t), node = el("button", { class: `room-pin${t.id === room.open ? " on" : ""}${t.worn ? " worn" : ""}${flat(t) ? " bare" : ""}${t.placed || t.kind === "person" ? "" : " unplaced"}`, "data-pin": t.id, "aria-pressed": String(t.id === room.open), "aria-label": t.name,
      onclick: () => { if (!room.dragged) openThing(t.id); }, onpointerdown: (e) => holdRoom(e, { does: "move", id: t.id }), onkeydown: (e) => nudge(e, t) }, roomPic(t.pic), el("span", {}, t.name));
    if (lit.length) node.style.color = lit[0];
    return node;
  };
  const chosen = onMap().find((t) => t.id === room.open), waiting = room.things.filter((t) => !t.placed && t.shown && t.kind !== "person" && t.room === room.now);
  const canvas = el("canvas", { id: "roomCanvas", "aria-hidden": "true" });
  const map = el("div", { class: `room-map${room.names ? " names" : ""}`, role: "group", "aria-label": "Map of the room. Drag it to spin round", onpointerdown: (e) => holdRoom(e, { does: "turn" }) }, canvas,
    areasHere().map((a) => el("button", { class: `room-area${a.id === room.at ? " on" : ""}`, "data-area": a.id, "aria-label": `${a.name}, an area. Press to change it`, "aria-expanded": String(a.id === room.area), onpointerdown: (e) => holdRoom(e, { does: "area", id: a.id }),
      onclick: () => { if (!room.dragged) { room.area = room.area === a.id ? "" : a.id; renderLights(); } } }, a.name)), onMap().map(pin),
    chosen && canAim(chosen) ? el("button", { class: "room-aim", "aria-label": `Turn ${chosen.name}`, onpointerdown: (e) => holdRoom(e, { does: "aim", id: chosen.id }),
      onkeydown: (e) => { const by = { ArrowLeft: -5, ArrowRight: 5 }[e.key]; if (by) { e.preventDefault(); putThing(chosen.id, { yaw: (chosen.yaw + by + 360) % 360 }); } } }) : null);
  map.addEventListener("wheel", (e) => { e.preventDefault(); room.zoom = within(room.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1), 0.7, 3); drawRoom(); }, { passive: false });
  const r = roomHere(), deep = roomTab() === "3d";
  return [deep ? null : el("div", { class: "choices room-views", role: "group", "aria-label": "See it from" }, view("top", "From above", 0, 90), view("turned", window.STUDIO_ROOM ? "At an angle" : "3D", 32, 32), view("side", "From the side", 90, 0)),
    deep ? null : el("div", { class: "room-box" }, map),
    ...areaPart(),
    ...(deep ? lookPart().slice(0, 1) : lookPart()),      // beside the 3D room, what it would change is at the top of the lights: there is no space under it
    waiting.length && !deep ? el("p", { class: "hint" }, `${waiting.length === 1 ? `${waiting[0].name} isn't` : `${waiting.length} things aren't`} placed yet. Drag ${waiting.length === 1 ? "it" : "them"} to where ${waiting.length === 1 ? "it is" : "they are"} in your room.`) : null,
    el("div", { class: "choices" }, deep ? planButton() : el("button", { class: `btn toggle${room.names ? " on" : ""}`, "aria-pressed": String(room.names), onclick: () => { room.names = !room.names; try { localStorage.setItem("roomNames", room.names ? "1" : "0"); } catch { /* a private window */ } renderLights(); } }, "Names"),
      el("button", { class: `btn toggle${room.size ? " on" : ""}`, "aria-pressed": String(room.size), onclick: () => { room.size = !room.size; renderLights(); } }, `${r.name}, ${r.w} × ${r.d} m`),
      el("button", { class: "btn", ...(room.back ? {} : { disabled: "" }), title: "The map as it was before the last change", onclick: () => lightsApi("POST", "/api/room/back") }, "Undo on the map")),
    room.size ? roomForm(r) : null];
}
function roomForm(r) {
  const size = (name, words, value) => el("label", {}, words, el("input", { name, type: "number", inputmode: "decimal", step: "0.1", min: name === "h" ? 1.8 : 1, max: name === "h" ? 12 : 40, required: "", value }));
  const add = async (what, words, name) => { const done = await roomChange({ add: { [what]: name } }, `${name} is added`); if (done && what !== "room") { room.open = done.made[0]; renderLights(); } };
  return el("form", { class: "light-form cam-form room-form", autocomplete: "off", onsubmit: async (e) => {
    e.preventDefault();
    const f = e.target.elements;
    if (await roomChange({ room: { id: r.id, name: f.name.value, w: Number(f.w.value), d: Number(f.d.value), h: Number(f.h.value), about: f.about.value } }, "The room is saved")) { room.size = false; renderLights(); }
  } }, room.rooms.length > 1 ? choiceOf("Room", room.rooms.map((o) => [o.id, o.name]), r.id, (id) => roomChange({ now: id })) : null,
  el("label", {}, "Name", el("input", { name: "name", maxlength: 40, required: "", value: r.name })),
  el("div", { class: "light-cut" }, size("w", "Width, metres", r.w), size("d", "Depth, metres", r.d), size("h", "Height, metres", r.h)),
  el("label", {}, "Where things are, in your own words", el("textarea", { name: "about", rows: 3, maxlength: 2000, onchange: (e) => roomChange({ room: { id: r.id, about: e.target.value } }), placeholder: "The key light is front left, the window is on the left, and there's a strip along the shelf behind me." }, r.about || "")),
  el("div", { class: "room-photos" }, (r.photos || []).map((p) => el("figure", {}, el("img", { src: `${BASE}/api/room/photos/${p}.jpg`, alt: `Photo of ${r.name}` }),
    el("button", { class: "btn square", type: "button", "aria-label": "Remove this photo", onclick: async () => { if (await ask("Remove this photo? It can't be brought back.", "Remove")) lightsApi("DELETE", `/api/room/photos/${p}`); } }, icon("close"))))),
  el("div", { class: "choices" }, (r.photos || []).length < 6 ? photoButton("Add a photo of the room", async (jpeg) => {
    const sent = await fetch(`${BASE}/api/room/${r.id}/photos`, { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: jpeg });
    if (!sent.ok) toast((await sent.json().catch(() => ({}))).error || "Couldn't keep the photo", "error");
  }, true) : null),
  el("p", { class: "hint" }, "Then ask Claude, or the AI you connected: \"Set up my room\". It reads your words and photos and places everything, and you can drag what isn't right. An AI you connect can see these photos. Without one, drag things into place yourself."),
  el("div", { class: "choices" }, el("button", { class: "btn", type: "button", onclick: () => add("person", "", "Guest") }, icon("plus"), "A person"),
    el("button", { class: "btn", type: "button", onclick: () => add("camera", "", "Camera") }, icon("plus"), "Another camera"), el("button", { class: "btn", type: "button", onclick: () => add("room", "", "New room") }, icon("plus"), "Another room"),
    room.rooms.length > 1 ? el("button", { class: "btn", type: "button", onclick: () => roomChange({ remove: r.id }, `${r.name} is removed. Its lights still work`) }, "Remove this room") : null),
  el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: () => { room.size = false; renderLights(); } }, "Cancel"), el("button", { class: "btn primary", type: "submit" }, "Save room")));
}

// ---- The cards beside it
function smallSays(t) {
  const light = lightOf(t.id);
  if (light) return !light.state.on ? "Off" : light.kind === "switch" ? "On" : `${light.state.brightness}%`;
  const air = airOf(t.id);
  if (air) return airSays(air);
  return t.worn ? "Worn" : "";
}
function smallCard(t) {
  const light = lightOf(t.id), air = airOf(t.id), lit = shines(t, true), battery = batteryOn(t.id), pic = roomPic(t.pic === "person" ? "stand" : t.pic);
  if (lit.length) pic.style.color = lit[0];
  return el("button", { class: `room-card${light && !light.state.on || air && !airOn(air) ? " off" : ""}`, "data-thing": t.id, "aria-expanded": "false", onclick: () => openThing(t.id) }, pic, smallSays(t) ? el("b", {}, smallSays(t)) : null, el("span", {}, t.name),
    battery?.at ? el("small", { class: battery.low ? "light-problem" : "" }, `Battery ${battery.percent}%`) : null, light?.problem || air?.problem ? el("small", { class: "light-problem" }, air?.state ? "Look at this" : "Not answering") : air && airMoves(air) ? el("small", {}, airMoves(air)) : null);
}
function wherePart(t) {
  const send = (key) => (v) => { t[key] = v; room.held = room.held || { does: "slide" }; drawRoom(); };
  const slide = (key, words, low, high, step, unit) => {
    const label = sliderOf(t.name, t.id, `room-${key}`, words, t[key], low, high, unit, send(key), step), input = label.querySelector("input");
    input.addEventListener("change", () => { room.held = null; putThing(t.id, { [key]: Number(input.value) }); });
    return label;
  };
  const r = roomHere(), who = room.things.filter((p) => p.kind === "person" && p.room === t.room && p !== t), aimed = canAim(t), light = lightOf(t.id), own = t.own;
  const away = t.room !== room.now ? el("button", { class: "btn", onclick: () => putThing(t.id, { room: room.now, x: r.w / 2, y: r.d / 2 }, `${t.name} is in ${r.name} now`) }, `Bring to ${r.name}`) : null;
  return el("details", { class: "light-more room-where", ...(room.where ? { open: "" } : {}) }, el("summary", { onclick: (e) => { room.where = !e.target.closest("details").open; } }, "Where it is"),
    t.worn || t.kind === "person" ? null : slide("z", "Height", 0, r.h, 0.05, " m"), t.kind === "person" || aimed ? slide("yaw", "Turned", 0, 360, 1, "°") : null,
    aimed ? slide("tilt", "Tilted", -90, 60, 1, "°") : null, t.kind === "person" || t.worn || t.kind === "fan" || t.kind === "air" ? null : slide("spread", t.kind === "camera" ? "How wide it sees" : "Spread", 5, 170, 1, "°"),
    flat(t) ? slide("len", t.kind === "blind" ? "Width" : "Length", 0.2, Math.max(r.w, r.d), 0.05, " m") : null,
    light && t.kind === "light" ? choiceOf("Drawn as", [["light", "Studio light"], ["softbox", "Softbox"], ["lamp", "Lamp"], ["ceiling", "Ceiling light"]], t.pic, (pic) => putThing(t.id, { pic })) : null,
    choiceOf("Group", room.groups.map((g) => [g.id, g.name]), t.group, (group) => putThing(t.id, { group })),
    el("div", { class: "choices" }, ...(aimed ? who.map((p) => el("button", { class: "btn", onclick: () => putThing(t.id, { point_at: p.id }, `${t.name} points at ${p.name} on the map. Turn the real one to match`) }, `Point at ${p.name}`)) : []),
      ...(t.kind === "camera" ? t.worn ? [el("button", { class: "btn", onclick: () => putThing(t.id, { worn: "" }, `${t.name} is off again`) }, "Take it off")] : who.map((p) => el("button", { class: "btn", onclick: () => putThing(t.id, { worn: p.id }, `${p.name} wears ${t.name} now. It goes where they go`) }, `Put on ${p.name}`)) : []),
      t.kind === "strip" && studio.places[t.id] ? el("button", { class: "btn", title: "Which end the first LED is at, for animations", onclick: () => { const [a, b, c, d] = studio.places[t.id]; lightsApi("PUT", "/api/lights/places", { [t.id]: [c, d, a, b] }); } }, "Swap its ends") : null,
      el("button", { class: `btn toggle${t.shown ? " on" : ""}`, "aria-pressed": String(t.shown), onclick: () => putThing(t.id, { shown: !t.shown }) }, "On the map"), away,
      own ? el("button", { class: "btn", onclick: () => { room.open = ""; roomChange({ remove: t.id }, `${t.name} is removed`); } }, "Remove") : null));
}
function openCard(t) {
  const light = lightOf(t.id), air = airOf(t.id), card = light ? lightCard(light) : air ? airCard(air) : el("section", { class: "light-card" }, el("div", { class: "light-head" }, el("div", {}, el("b", {}, t.name), chargeOf(t.id))));
  if (t.own) card.append(el("form", { class: "scene-rename", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); putThing(t.id, { name: e.target.elements.name.value }, "Renamed"); } },
    el("input", { name: "name", maxlength: 40, required: "", value: t.name, "aria-label": `Name of ${t.name}` }), el("button", { class: "btn", type: "submit" }, "Rename")));
  card.classList.add("room-open");
  card.dataset.thing = t.id;
  card.querySelector(".light-head").prepend(el("button", { class: "btn square room-shut", "aria-expanded": "true", "aria-label": `Close ${t.name}`, onclick: () => openThing(t.id) }, roomPic(t.pic === "person" ? "stand" : t.pic)));
  const pic = card.querySelector(".room-shut");
  if (shines(t, true).length) pic.style.color = shines(t, true)[0];
  if (light && studio.lights.length > 1) card.append(el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => lightsApi("POST", "/api/lights/all", { only: [light.id] }) }, "All off except this")));
  if (air) card.append(airNameForm(air));
  if (t.says) card.append(el("p", { class: "hint room-says" }, t.says));
  const plan = planCard(t);
  if (plan) card.append(plan);
  card.append(wherePart(t));
  return card;
}
function groupParts() {
  if (roomTab() === "list") return listParts();
  if (roomTab() === "3d" && room3d.planning && room3d.plan.length) return planPart();
  const find = room.find.trim().toLowerCase();      // by a thing's name or its group's; a group that was shut opens to show what was found
  const found = room.groups.map((g) => {
    const its = room.things.filter((t) => t.group === g.id && t.room === room.now && (!find || t.name.toLowerCase().includes(find) || g.name.toLowerCase().includes(find))), lights = its.map((t) => lightOf(t.id)).filter(Boolean), on = lights.filter((l) => l.state.on).length, shut = !find && !!room.shut[g.id];
    if (!its.length) return null;
    return el("section", { class: "room-group", "data-group": g.id }, el("div", { class: "room-group-head" },
      el("button", { class: "btn quiet", "aria-expanded": String(!shut), onclick: () => { room.shut[g.id] = !shut; renderLights(); } }, el("b", {}, g.name), el("span", { class: "hint" }, lights.length ? `${on} of ${lights.length} on` : String(its.length))),
      lights.length ? el("button", { class: "btn quiet", "aria-label": `${g.name}: all ${on ? "off" : "on"}`, onclick: () => lights.forEach((l) => sendLight(l.id, { on: !on })) }, on ? "All off" : "All on") : null),
    shut ? null : el("div", { class: "room-cards" }, its.map((t) => (t.id === room.open ? openCard(t) : smallCard(t)))));
  });
  if (roomTab() === "3d") found.unshift(...lookPart().slice(1));
  return find && !found.some(Boolean) ? [el("p", { class: "hint" }, `Nothing in this room is called “${room.find.trim()}”.`)] : found;
}
// ---- Areas: the desk, the table. Going to one takes the presenter, the lights and the live camera there
async function goArea(a) {
  let done;
  try {
    done = await api("POST", `/api/room/areas/${a.id}/go`, {});
  } catch (e) {
    if (e.data?.live) toast(`${e.data.live.name} is live and would have to move. Go to the scene ${(scenes.all || []).find((s) => s.id === a.scene)?.name || ""} in Scenes, which asks what to do.`, "error"); else toast(e.message, "error");
    return;
  }
  const list = (names) => (names.length > 2 ? `${names.length} lights` : names.join(" and "));
  toast([`At ${done.name}`, done.look || done.scene, done.on.length && `${list(done.on)} on`, done.off.length && `${list(done.off)} off`, done.live && `${done.live} is live`, ...done.notes].filter(Boolean).join(". "), "ok");
}
function areaPart() {
  const areas = areasHere(), a = areas.find((x) => x.id === room.area), change = (what, said) => roomChange({ area: { id: a.id, ...what } }, said);
  const add = async () => { const done = await roomChange({ add: { area: "New area" } }); if (done) { room.area = done.made[0]; renderLights(); } };
  const row = el("div", { class: "choices room-areas" }, el("span", { class: "hint" }, areas.length ? "We're at" : "Work in several places in this room?"),
    areas.map((x) => el("button", { class: `btn toggle${x.id === room.at ? " on" : ""}`, "aria-pressed": String(x.id === room.at), title: "The lights and the live camera follow", onclick: () => goArea(x) }, x.name)), el("button", { class: "btn quiet", onclick: add }, icon("plus"), "Add an area"));
  if (!a) return [row];
  const r = roomHere(), size = (key, words, most) => {
    const label = sliderOf(a.name, a.id, `area-${key}`, words, a[key], 0.3, most, " m", (v) => { a[key] = v; room.held = room.held || { does: "slide" }; drawRoom(); }, 0.1);
    label.querySelector("input").addEventListener("change", (e) => { room.held = null; change({ [key]: Number(e.target.value) }); });
    return label;
  };
  const called = (ids, from) => ids.map((i) => from.find((x) => x.id === i)?.name).filter(Boolean).join(", ");
  return [row, el("section", { class: "light-card room-look", "aria-label": a.name },
    el("form", { class: "scene-rename", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); change({ name: e.target.elements.name.value }, "Renamed"); } },
      el("input", { name: "name", maxlength: 40, required: "", value: a.name, "aria-label": "Name of this area" }), el("button", { class: "btn", type: "submit" }, "Rename")),
    size("w", "Width", r.w), size("d", "Depth", r.d),
    el("label", { class: "light-choice" }, el("span", {}, "What comes on there"), el("select", { onchange: (e) => { const [kind, id] = e.target.value.split(":"); e.target.blur(); change(kind ? { [kind]: id } : { look: "", scene: "" }); } },
      el("option", { value: "" }, "The lights that light it"),
      [["look", "Looks", studio.looks], ["scene", "Scenes", scenes.all || []]].map(([kind, name, all]) => all.length ? el("optgroup", { label: name }, all.map((x) => el("option", { value: `${kind}:${x.id}`, ...(a[kind] === x.id ? { selected: "" } : {}) }, x.name))) : null))),
    a.look || a.scene ? null : el("p", { class: "hint" }, a.lights.length ? `On the map it is lit by ${called(a.lights, studio.lights)}.` : "Nothing on the map lights it yet. Place your lights and turn them to it."),
    el("p", { class: "hint" }, a.cameras.length ? `${called(a.cameras, room.things)} ${a.cameras.length === 1 ? "sees" : "see"} it.` : "No camera on the map sees it yet."),
    el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => { room.area = ""; renderLights(); } }, "Done"), el("button", { class: "btn", onclick: () => { room.area = ""; roomChange({ remove: a.id }, `${a.name} is removed`); } }, "Remove this area")))];
}
// ---- A look on the map, before going to it
function howLit(light, s) {
  if (!s.on) return "off";
  if (light.kind === "switch") return "on";
  const effect = light.effects && s.effect?.name && s.effect.name !== "Solid" ? `, ${s.effect.name}` : "";
  return `${s.brightness}%${effect || (light.kind === "dim" ? "" : s.mode === "colour" ? ", in colour" : `, ${s.kelvin}K`)}`;
}
function lookPart() {
  if (!studio.looks.length) return [];
  const look = shownLook(), show = (id) => { room.look = id; renderLights(); };
  const pick = choiceOf(roomTab() === "3d" ? "Show a look in the room" : "Show a look on the map", [["", "As the lights are now"], ...studio.looks.map((l) => [l.id, l.project ? `${l.name}, ${l.project}` : l.name])], look ? look.id : "", show);
  if (!look) return [pick];
  const inIt = studio.lights.filter((l) => look.lights[l.id]), others = studio.lights.filter((l) => !look.lights[l.id] && l.state.on);
  const other = inIt.filter((l) => howLit(l, look.lights[l.id]) !== howLit(l, l.state) || (l.state.on && lightHex(l, look.lights[l.id]) !== lightHex(l))), same = inIt.length - other.length;
  const air = studio.air.filter((x) => look.air?.[x.id] && !sameAir(x, look.air[x.id]));
  const go = async (only) => { const done = await lightsApi("POST", `/api/looks/${look.id}/use`, { seconds: lookSeconds(), ...(only ? { only } : {}) }); if (done) { airNotes(done); show(""); toast(only ? `${look.name}, and nothing else` : look.name, "ok"); } };
  return [pick, el("section", { class: "light-card room-look", "aria-label": `What ${look.name} would change` }, el("b", {}, `${look.name}, before you go to it`),
    el("p", { class: "hint" }, roomTab() === "3d" ? "Only this picture shows it. The real lights haven't changed." : "Only the map shows it. Nothing in the room has changed."),
    el("ul", {}, other.map((l) => { const to = look.lights[l.id], dot = el("i", { "aria-hidden": "true" }); if (to.on) dot.style.background = lightHex(l, to); return el("li", {}, dot, el("span", {}, el("b", {}, l.name), `: ${howLit(l, to)}`), el("small", { class: "hint" }, `Now ${howLit(l, l.state)}`)); }),
      air.map((x) => el("li", {}, el("i", { "aria-hidden": "true" }), el("span", {}, el("b", {}, x.name), `: ${airSays(x, true, look.air[x.id])}`), el("small", { class: "hint" }, x.state ? `Now ${airSays(x, true)}` : "Not answering")))),
    same ? el("p", { class: "hint" }, !other.length ? "The lights in it are like this already." : `${same === 1 ? "1 light stays" : `${same} lights stay`} as ${same === 1 ? "it is" : "they are"}.`) : null,
    look.animation ? el("p", { class: "hint" }, "Its animation starts when you go to it. The map doesn't show that.") : null,
    others.length ? el("p", { class: "hint" }, `Not in this look, and on now: ${others.map((l) => l.name).join(", ")}.`) : null,
    el("div", { class: "choices" }, el("button", { class: "btn primary", onclick: () => go(false) }, "Go to this look"), others.length ? el("button", { class: "btn", onclick: () => go(true) }, "All off except this") : null,
      el("button", { class: "btn quiet", onclick: () => show("") }, "Stop showing it")))];
}
/** What the cards show, so that they are only drawn again when that changes. */
const roomShows = () => [roomTab(), room3d.line?.key, room3d.plan, room3d.planning, room.rows, room.sort, room.naming, studio.batteries.map((b) => [b.powers, b.percent, b.low]), room.find, room.things, room.groups, room.now, room.open, room.shut, room.names, room.size, room.rooms, room.back, room.areas, room.at, room.area, (scenes.all || []).map((s) => [s.id, s.name]), room.look, studio.looks, studio.air, studio.lights.map((l) => [l.id, l.state, l.kind])];
const roomThere = () => !studio.setup && room.things.some((t) => t.kind !== "person");
function renderRoom() {
  const there = roomThere(), list = there && roomTab() === "list";
  showRoom3d(there && roomTab() === "3d");
  $("#roomMap").classList.toggle("hidden", !there || list);
  $("#lightCards").classList.toggle("room-side", there);
  $("#lightCards").classList.toggle("room-rows", list);
  $("#lightCards").parentElement.parentElement.classList.toggle("listing", list);
  if (there && !list) fill($("#roomMap"), roomShows(), mapPart); else fill($("#roomMap"), [], () => []);
  drawRoom();
  const many = there && !(roomTab() === "3d" && room3d.planning && room3d.plan.length) && (list || room.things.filter((t) => t.room === room.now).length > 4);      // few enough to see at once need no search
  if (!many && room.find) room.find = $("#roomFind").value = "";
  $("#roomFind").classList.toggle("hidden", !many);
  return there;
}
document.getElementById("roomFind").addEventListener("input", (e) => { room.find = e.target.value; studio.form = null; renderLights(); });      // the page isn't rebuilt under somebody typing, and this field is outside what is rebuilt
new ResizeObserver(() => { if (document.getElementById("roomCanvas")) paintRoom(); }).observe(document.documentElement);
new MutationObserver(() => { if (document.getElementById("roomCanvas")) paintRoom(); }).observe(document.documentElement, { attributeFilter: ["data-gg-theme"] });
