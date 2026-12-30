// Two things for whoever watches the pictures while somebody films:
// - beside the script in the PiPrompter's remote, where only the pictures fit, a slim row turns live switching, and Auto, on and
//   off, and every picture has a button to that camera's own settings. The page around the frame asks for it (docs/prompter.md);
// - how loud the prompter's microphone is, always in sight, and a button to hear it in this device's headphones (listen.js).
//   Inside the prompter its own page has both.
"use strict";

const settingsButton = (id) => el("button", { class: "btn cam-set", "data-key": "cam-set", title: "This camera's settings", "aria-label": "This camera's settings",
  onclick: (e) => { e.stopPropagation(); hideControls(); openFocus(id); } }, icon("tools"));

function renderSide() {
  const b = $("#sideLive"), on = liveOn();
  b.classList.toggle("on", on);
  b.setAttribute("aria-pressed", on ? "true" : "false");
  b.title = on ? "Live switching is on: press a camera to cut to it. Press here to turn it off" : "Live switching: press a camera to cut to it";
  b.disabled = !camsOn().length;
  const a = $("#sideAuto"), auto = autoRuns(), several = camsOn().length > 1;
  a.classList.toggle("on", auto);
  a.setAttribute("aria-pressed", auto ? "true" : "false");
  setText(a.firstElementChild, auto ? "Auto on" : "Auto off");
  a.title = auto ? "Multicam chooses the camera. Press here to choose yourself" : several ? "Let Multicam choose the camera, as set on the Cameras page" : "Auto needs two cameras or more";
  a.disabled = !auto && !several;
}
// Auto chooses only while live switching is on, so one press turns on both. Off leaves live switching on, for you to choose
const autoRuns = () => liveOn() && !!state.switcher.auto;
async function toggleAuto() {
  try { setSwitcher((await api("POST", "/api/switcher", autoRuns() ? { auto: false } : { on: true, auto: true })).switcher); renderLive(); }
  catch (e) { toast(e.message, "error"); }
}
// A camera's settings need more room than a row of pictures: the page around the frame can give it
let toldSettings = false;
function tellSettings() {
  const on = !!state.focusId;
  if (!PROMPTER_FILMS || on === toldSettings) return;
  toldSettings = on;
  window.parent.postMessage({ type: "multicam-settings", on }, "*");
}
addEventListener("message", (e) => {
  if (!PROMPTER_FILMS || e.source !== window.parent || e.data?.type !== "multicam-host" || typeof e.data.side !== "boolean") return;
  document.documentElement.classList.toggle("side", e.data.side);
  renderAll();
});

// ---- the sound. Asked for only while this page is looked at, as asking keeps the microphone open
const SOUND_EVERY = 150, SOUND_AGAIN = 10000;
const sound = { timer: null, busy: false, drop: 0 };
const soundAt = (db) => Math.min(1, Math.max(0, ((db ?? -100) + 60) / 60));
const soundWanted = () => !IN_FRAME && !PRACTICE && !window.ONLY_SETTINGS && !document.hidden;
function showSound(s) {
  const bar = $("#soundBar"), was = bar.classList.contains("hidden");
  bar.classList.toggle("hidden", !s);
  $("#app").classList.toggle("sound-on", !!s);
  if (was !== !s) renderGrid();          // the pictures have a little less room, or have it back
  if (!s) { sound.drop = 0; if (listening.on) listening.stop(); return; }
  const hears = s.open && !s.missing;
  sound.drop = hears ? Math.max(soundAt(s.now), sound.drop - 0.05) : 0;       // up at once, down gently
  const [fill, peak] = bar.querySelectorAll(".sound-track > *");
  fill.style.clipPath = `inset(0 ${(100 - sound.drop * 100).toFixed(1)}% 0 0)`;
  peak.style.left = `${(hears ? soundAt(s.peak) * 100 : 0).toFixed(1)}%`;
  const bad = s.missing || s.clipping || ["No sound", "Too loud"].includes(s.state), low = ["Too quiet", "A little quiet", "Waiting for a mic", "Level at zero", "Muted"].includes(s.state);
  const say = s.missing ? "No microphone" : s.clipping ? "Too loud" : !s.open ? "Opening" : bad || low ? s.state : `${Math.round(s.peak)} dB`;
  bar.classList.toggle("bad", !!bad);
  bar.classList.toggle("low", !bad && low);
  setText(bar.querySelector(".sound-say"), say);
  const label = `Microphone: ${bad || low || !s.open ? say.toLowerCase() : "working"}`;
  const meter = bar.querySelector(".sound-meter");
  if (meter.getAttribute("aria-label") !== label) { meter.setAttribute("aria-label", label); meter.title = label; }
}
const listening = Listening({ url: "/api/sound/listen", changed: showListening, say: (text) => toast(text, "warning") });
function showListening() {
  const b = $("#listenBtn"), { on, asking, waiting } = listening;
  setText(b.querySelector("span"), asking ? "Headphones in?" : waiting ? "No sound yet" : on ? "Listening" : "Listen");
  b.classList.toggle("on", on);
  b.classList.toggle("ask", asking);
  b.setAttribute("aria-pressed", on ? "true" : "false");
  b.title = on ? "The microphone is in your headphones. Press to stop" : asking ? "Press again if your headphones are in. A loudspeaker would be heard by the microphone" : "Hear the microphone in your headphones, on this device";
}
async function askSound() {
  clearTimeout(sound.timer);
  if (sound.busy || !soundWanted()) return;
  sound.busy = true;
  let s = null;
  try { s = (await api("GET", "/api/sound")).sound; } catch { /* asked again below */ }
  sound.busy = false;
  if (!soundWanted()) return;
  showSound(s);
  sound.timer = setTimeout(askSound, !s ? SOUND_AGAIN : s.missing ? 2000 : SOUND_EVERY);
}
document.addEventListener("visibilitychange", askSound);
addEventListener("DOMContentLoaded", () => {
  $("#sideLive").addEventListener("click", toggleLive);
  $("#sideAuto").addEventListener("click", toggleAuto);
  $("#listenBtn").addEventListener("click", () => listening.press());
  showListening();
  askSound();
});
