// The cameras' live pictures on the Room page, so that a light can be judged while it is changed. They sit above the lights and
// stay there while the page below scrolls. A press on one makes it large, a second press brings them all back, and Cameras at
// the top of the page puts them away. They are the pictures of the Cameras page (picture.js): a camera shown there is asked
// for nothing more, and one that is shown only here comes at the slower rate.
// A screen too low to hold them and the map (the Pi's own) starts with them away, until Cameras is pressed there.
"use strict";

const ROOM_CAMS_LOW = 560;
const roomCams = { big: "", on: (() => {
  let kept = null;
  try { kept = localStorage.getItem("roomCams"); } catch { /* a private window */ }
  return kept === null ? innerHeight >= ROOM_CAMS_LOW : kept !== "0";
})() };
const ROOM_CAMS_MOST = 6;      // more would be too small to judge a light by
// The cameras that have a picture, while the Room page is open. Not in Studio's Settings, where this page is only its settings
const roomCamsOffered = () => (lightsOpen() && !window.ONLY_SETTINGS ? camsOn().filter(hasPicture).slice(0, ROOM_CAMS_MOST) : []);
// Those whose pictures are wanted now: syncPlayers (app.js) keeps them coming
const roomCamsShown = () => (roomCams.on ? roomCamsOffered().filter((c) => !roomCams.big || c.id === roomCams.big) : []);

function renderRoomCams() {
  const box = $("#roomCams"), btn = $("#roomCamsBtn"), offered = roomCamsOffered();
  if (roomCams.big && !offered.some((c) => c.id === roomCams.big)) roomCams.big = "";
  const shown = roomCamsShown();
  btn.classList.toggle("hidden", !offered.length);
  btn.classList.toggle("on", roomCams.on);
  btn.setAttribute("aria-pressed", String(roomCams.on));
  box.classList.toggle("hidden", !shown.length);
  // The map makes room for them (style.css)
  $("#lightSheet").classList.toggle("with-cams", shown.length > 0);
  $("#lightSheet").classList.toggle("cams-big", !!roomCams.big);
  const old = [...box.querySelectorAll("canvas")];
  fill(box, [shown.map((c) => [c.id, c.name]), roomCams.big], () => shown.map((c) => el("button",
    { class: "room-cam gg-on-picture", "data-cam": c.id, "aria-pressed": String(roomCams.big === c.id),
      title: roomCams.big ? "Show every camera" : "Make this picture larger",
      onclick: () => { roomCams.big = roomCams.big === c.id ? "" : c.id; syncPlayers(); } },
    el("span", { class: "room-cam-pic" }, el("canvas"), el("span", { class: "frozen hidden" })),
    el("span", { class: "badge" }, el("span", { class: "dot hidden" }), el("span", { class: "label" }, c.name)))));
  for (const canvas of old) if (!canvas.isConnected) detachView(canvas);
  for (const tile of box.children) {
    const cam = shown.find((c) => c.id === tile.dataset.cam);
    attachView(tile.querySelector("canvas"), cam.id);
    tile.classList.toggle("recording", !!cam.state.recording);
    tile.querySelector(".dot").classList.toggle("hidden", !cam.state.recording);
    markFrozen(tile.querySelector(".room-cam-pic"), cam);
  }
}

function initRoomCams() {
  $("#roomCamsBtn").onclick = () => {
    roomCams.on = !roomCams.on;
    try { localStorage.setItem("roomCams", roomCams.on ? "1" : "0"); } catch { /* a private window: until the page is left */ }
    syncPlayers();
  };
}
