// The 3D room on the Room page. The room itself is drawn by Studio (its room builder's page, in a frame here): this file tells it what
// stands where and how it shines, and does what is pressed or moved in it. Where things are stays with room.py, as for the map, so an
// AI and every other screen see the same room. Without Studio there is no 3D room, and the page has its map.
"use strict";

const room3d = { frame: null, ready: false, sent: "", drawn: ["light", "strip", "camera", "person", "blind"] };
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
  const things = room.things.filter((t) => t.room === room.now && t.shown && !t.worn && room3d.drawn.includes(t.kind) && (t.kind !== "light" && t.kind !== "strip" || lightOf(t.id))).map((t) => {
    const lit = t.kind === "person" || t.kind === "camera" ? [] : shines(t);
    return { id: t.id, name: t.name, kind: t.kind, pic: t.pic, placed: t.placed || t.kind === "person", x: t.x, y: t.y, z: t.z, yaw: t.yaw, tilt: t.tilt, spread: t.spread, len: t.len || 0,
      on: lit.length > 0, colour: lit[0] || "", power: lit.length ? Math.round(strength(t)) : 0 };
  });
  const says = { type: "room3d", room: { name: r.name, model: r.model || "" }, things, open: room.open }, key = JSON.stringify(says);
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
  } else if (m.type === "room3d-map") goRoomTab("map");
});
document.addEventListener("studio-room", () => { if (lightsOpen()) renderLights(); });
