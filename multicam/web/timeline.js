// The move under a camera's picture: its keyframes on a line, as far apart as the time between them (stick.js shows it).
// Drag one to change when it is reached: the ones beside it stay. Tap one to change it, or tap the line to put the next one there.
"use strict";

const LINE_LEAST = 10, LINE_SPARE = 1.25;      // seconds it always shows, and room after the last one to drag it into
const LINE_SNAP = 0.1, LINE_TAP = 5;           // seconds, and px a finger may slip before it is a drag
const RUNS = [[1, "Once"], ...[2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => [n, `${n} runs`]), [0, "On repeat"]];
// picked: the keyframe that is being changed. mark: seconds from the start, where the next one goes. drag: {i, seconds, span, moved, x} until it is saved
const line = { id: "", picked: null, mark: null, drag: null, problem: "" };

/** The move of just these devices that was made last. */
const stickMove = (movers) => kit.moves.findLast((m) => m.devices.length === movers.length && movers.every((d) => m.devices.includes(d.id)));
const tenth = (s) => Math.round(s * 10) / 10;
/** When each keyframe is reached and left, in seconds from the first. */
function lineTimes(m, seconds = m.frames.map((f) => f.seconds)) {
  let left = 0;
  return m.frames.map((f, i) => { const at = i ? left + seconds[i] : 0; left = at + f.hold; return { at, left }; });
}
function lineSpan(m) {
  const end = m ? lineTimes(m).at(-1)?.left || 0 : 0;
  return Math.max(LINE_LEAST, end * LINE_SPARE);
}
const lineStep = (span) => [1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => span / s <= 12) || 1200;
const lineMovers = () => stickMovers(stick.on);

// ----- what it does
/** Another keyframe where it is now: at the end, or where the line was tapped. In a new move if there is none yet. */
async function stickFrame(movers) {
  const cam = state.cameras.find((c) => c.id === stick.on), was = stickMove(movers);
  if (was && was.playing !== null) return toast("Stop the move first");
  const id = was?.id || (await moveApi("POST", "", { name: `Move for ${cam.name}`.slice(0, 40), devices: movers.map((d) => d.id) }))?.id;
  if (!id || !await moveApi("POST", `/${id}/frame`, line.mark === null || !was ? {} : { time: line.mark })) return;
  Object.assign(line, { mark: null, picked: null });
  if (!was?.frames.length) toast("That’s the first keyframe. Move it somewhere else and add another");
  placeStick();
}
function playStick(movers) {
  const m = stickMove(movers);
  if (!m || m.frames.length < 2) return toast("Add two keyframes first");
  moveApi("POST", `/${m.id}/${m.playing === null ? "play" : "stop"}`, {});
}
async function clearLine(m) {
  if (await ask(`Remove ${m.name} and its ${m.frames.length === 1 ? "keyframe" : `${m.frames.length} keyframes`}?`, "Remove")) moveApi("DELETE", `/${m.id}`);
}
/** When keyframe i may be reached, with the ones beside it where they are and nothing going faster than it can. */
function lineLimits(m, i) {
  const times = lineTimes(m), next = m.frames[i + 1], quick = (f) => Math.max(0.2, f.least);
  return [times[i - 1].left + quick(m.frames[i]), next ? times[i + 1].at - quick(next) - m.frames[i].hold : Infinity];
}
function moveFrame(m, i, at) {
  const [from, to] = lineLimits(m, i), seconds = m.frames.map((f) => f.seconds), was = lineTimes(m)[i].at;
  const by = Math.max(from, Math.min(Math.max(from, to), Math.round(at / LINE_SNAP) * LINE_SNAP)) - was;
  seconds[i] = Math.round((seconds[i] + by) * 100) / 100;
  if (i + 1 < seconds.length) seconds[i + 1] = Math.round((seconds[i + 1] - by) * 100) / 100;
  return seconds;
}
async function saveLine(m, seconds) {
  await moveApi("PATCH", `/${m.id}`, { seconds });
  setTimeout(() => { if (line.drag && line.drag.x === null) { line.drag = null; placeStick(); } }, 200);      // what is saved is here by then
}

// ----- the line
function lineDown(e) {
  const m = stickMove(lineMovers());
  if (e.button || !m?.frames.length || line.drag) return;
  const track = e.currentTarget, dot = e.target.closest("[data-frame]"), i = dot ? Number(dot.dataset.frame) : null;
  e.preventDefault();
  track.setPointerCapture(e.pointerId);
  line.drag = { i, x: e.clientX, moved: false, span: lineSpan(m), seconds: m.frames.map((f) => f.seconds) };
}
const lineAt = (track, x, span) => { const r = track.getBoundingClientRect(); return Math.max(0, Math.min(1, (x - r.left) / r.width)) * span; };
function lineMove(e) {
  const d = line.drag, m = stickMove(lineMovers());
  if (!d || d.x === null || !m || d.i >= m.frames.length) return;
  if (!d.moved && Math.abs(e.clientX - d.x) < LINE_TAP) return;
  d.moved = true;
  if (!d.i || m.playing !== null) return;      // the first one is the start
  const grabbed = lineAt(e.currentTarget, d.x, d.span) - lineTimes(m)[d.i].at;
  d.seconds = moveFrame(m, d.i, lineAt(e.currentTarget, e.clientX, d.span) - grabbed);
  showTimeline(lineMovers());
}
function lineUp(e) {
  const d = line.drag, m = stickMove(lineMovers());
  if (!d || d.x === null) return;
  if (!m || e.type !== "pointerup") line.drag = null;
  else if (d.moved && d.i && m.playing === null) { d.x = null; line.picked = d.i; line.mark = null; saveLine(m, d.seconds); }
  else {
    line.drag = null;
    if (d.i !== null) pickFrame(d.i);
    else if (!d.moved && m.playing === null) {
      const at = tenth(lineAt(e.currentTarget, e.clientX, d.span)), near = line.mark !== null && Math.abs(at - line.mark) < d.span / 60;
      Object.assign(line, { mark: near ? null : at, picked: null });
    }
  }
  showTimeline(lineMovers());
}
function pickFrame(i) {
  Object.assign(line, { picked: line.picked === i ? null : i, mark: null });
  showTimeline(lineMovers());
}

// ----- what it looks like
const timelineParts = () => [el("div", { class: "line", onpointerdown: lineDown, onpointermove: lineMove, onpointerup: lineUp, onpointercancel: lineUp },
  el("div", { class: "line-marks" }), el("div", { class: "line-head hidden" })), el("div", { class: "stick-row line-row" })];
function lineMarks(m, times, span) {
  const at = (t) => `${(t / span) * 100}%`, step = lineStep(span);
  const ticks = Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => el("span", { class: "line-tick", style: `left:${at(i * step)}` }, `${i * step}`));
  if (!m?.frames.length) return [...ticks, el("span", { class: "line-empty" }, "Move the camera where it should start, then add a keyframe")];
  return [...ticks, el("span", { class: "line-way", style: `left:0;width:${at(times.at(-1).left)}` }),
    ...times.filter((t) => t.left > t.at).map((t) => el("span", { class: "line-pause", style: `left:${at(t.at)};width:${at(t.left - t.at)}` })),
    line.mark !== null ? el("span", { class: "line-mark", style: `left:${at(line.mark)}` }) : null,
    ...m.frames.map((f, i) => el("button", { class: `line-dot${line.picked === i ? " on" : ""}`, "data-frame": i, style: `left:${at(times[i].at)}`, title: frameSays(m, f),
      "aria-label": `Keyframe ${i + 1}, at ${secondsSay(times[i].at)}`, "aria-pressed": String(line.picked === i),
      onclick: (e) => { if (!e.detail) pickFrame(i); } }, el("i", {}), el("b", {}, `${i + 1}`)))];      // a finger or a mouse: lineUp
}
function lineRow(m, movers, times) {
  const count = m?.frames.length || 0, f = m?.frames[line.picked], i = line.picked;
  if (count && m.playing !== null) {
    const run = m.leg?.run || 1;
    return [el("button", { class: "btn kit-stop stick-play", onclick: () => playStick(movers) }, icon("stop"), "Stop"), runsChoice(m),
      el("span", { class: "line-says" }, m.leg?.from === null ? "Going to the start" : `${m.runs === 1 ? "" : m.runs ? `Run ${run} of ${m.runs}, ` : `Run ${run}, `}keyframe ${m.playing + 1} of ${count}`)];
  }
  if (f) {
    const send = (what) => moveApi("POST", `/${m.id}/frame`, { frame: i, ...what }), nudge = (by) => saveLine(m, moveFrame(m, i, times[i].at + by));
    const stepper = (name, value, less, more) => el("div", { class: "stick-speed", role: "group", "aria-label": name }, el("span", {}, name), el("button", { class: "btn", "aria-label": `${name}: less`, onclick: less }, "−"),
      el("output", {}, value), el("button", { class: "btn", "aria-label": `${name}: more`, onclick: more }, "+"));
    return [el("button", { class: "btn line-done", title: "Back to the whole move", onclick: () => pickFrame(i) }, icon("back"), `${i + 1}`),
      i ? stepper("At", secondsSay(times[i].at), () => nudge(-0.5), () => nudge(0.5)) : null,
      stepper("Pause", secondsSay(f.hold), () => send({ hold: Math.max(0, f.hold - 0.5) }), () => send({ hold: f.hold + 0.5 })),
      el("button", { class: "btn", title: "Move the camera there", onclick: () => moveApi("POST", `/${m.id}/go`, { frame: i }) }, "Go"),
      el("button", { class: "btn", title: "Where the camera is now becomes this keyframe", onclick: () => send({ here: true }) }, "Set to here"),
      el("button", { class: "btn", "aria-label": `Remove keyframe ${i + 1}`, onclick: () => { line.picked = null; send({ remove: true }); } }, "Remove")];
  }
  return [el("button", { class: "btn stick-frame", title: "Add a keyframe where the camera is now (K, or X on a controller)", onclick: () => stickFrame(movers) }, icon("plus"),
    line.mark === null ? "Keyframe" : `Keyframe at ${secondsSay(line.mark)}`),
  count ? el("button", { class: "btn stick-play", disabled: count < 2 ? "" : null, title: count < 2 ? "It needs two keyframes or more" : "Space, or Y on a controller", onclick: () => playStick(movers) }, "Play") : null,
  count > 1 ? runsChoice(m) : null,
  count > 1 ? el("button", { class: `btn toggle${m.back ? " on" : ""}`, "aria-pressed": String(m.back), title: "Each run goes back the way it came",
    onclick: () => moveApi("PATCH", `/${m.id}`, { back: !m.back }) }, "There and back") : null,
  count ? el("button", { class: "btn", title: "Remove its keyframes and start again", "aria-label": `Remove ${m.name}`, onclick: () => clearLine(m) }, "Clear") : null];
}
function runsChoice(m) {
  const list = RUNS.some(([n]) => n === m.runs) ? RUNS : [...RUNS, [m.runs, `${m.runs} runs`]];
  const select = el("select", { class: "btn runs", "aria-label": "How often it plays", onchange: () => { select.blur(); moveApi("PATCH", `/${m.id}`, { runs: Number(select.value) }); } },
    list.map(([n, name]) => el("option", { value: n }, name)));
  select.value = m.runs;
  return select;
}
function showTimeline(movers) {
  const m = stickMove(movers), d = line.drag;
  if (line.id !== (m?.id || "")) Object.assign(line, { id: m?.id || "", picked: null, mark: null, drag: null, problem: m?.problem || "" });
  if (line.picked !== null && !m?.frames[line.picked]) line.picked = null;
  const moved = d && m && d.seconds.length === m.frames.length ? d.seconds : undefined, times = m ? lineTimes(m, moved) : [], span = d?.span || lineSpan(m);
  fill(stickBox.querySelector(".line-marks"), [m && [m.id, m.frames], moved, span, line.picked, line.mark], () => lineMarks(m, times, span));
  fill(stickBox.querySelector(".line-row"), [movers.map((x) => x.id), m && [m.id, m.name, m.playing, m.frames, m.runs, m.back, m.leg && [m.leg.from, m.leg.run]], moved, line.picked, line.mark],
    () => lineRow(m, movers, times));
  if (m?.problem && m.problem !== line.problem) toast(`${m.name}: ${m.problem}`, "error");
  line.problem = m?.problem || "";
  if (m?.leg && !line.running) { line.running = true; requestAnimationFrame(lineHead); }
}
/** The playhead: where the move is now, worked out between two messages. */
function lineHead() {
  const m = stick.on && stickMove(lineMovers()), leg = m && m.playing !== null && m.leg, head = stickBox.querySelector(".line-head");
  head?.classList.toggle("hidden", !leg);
  line.running = !!leg;
  if (!leg) return;
  const times = lineTimes(m), to = times[m.playing], gone = (performance.now() - leg.since) / 1000, part = Math.min(1, gone / (leg.seconds || 0.01));
  const pause = Math.max(0, Math.min(leg.hold, gone - leg.seconds)), from = times[leg.from];
  const at = !from ? pause : leg.from < m.playing ? from.left + part * (to.at - from.left) + pause : from.at - part * (from.at - to.left) - pause;
  head.style.left = `${(at / lineSpan(m)) * 100}%`;
  requestAnimationFrame(lineHead);
}
