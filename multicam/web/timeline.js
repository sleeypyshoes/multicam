// The move of a camera on a slider or a gimbal: its positions in a row under the picture, each with a small picture of what the camera
// saw there, as far apart as the time between them (stick.js shows it all). Tap one to change it. Drag one to change when it is reached:
// the ones beside it stay. A finger drags only the one that is chosen, or it scrolls the row.
"use strict";

const LINE_SNAP = 0.1, LINE_TAP = 5;      // seconds, and px a finger may slip before it is a drag
const GAP_LEAST = 84, GAP_PX = 20;        // px between two positions at least, and px a second when the row is full
const MOST_SECONDS = 600, MOST_EASE = 5;      // kit/moves.py
const RUNS = [2, 3, 4, 5, 6, 7, 8, 9, 10];
// chosen: camera → its move that is shown, or "new". picked: the position that is being changed. after: the next one goes after this one.
// drag: {i, x, moved, px: a second, seconds} until it is saved. menu: the list of moves is open
const line = { id: "", chosen: new Map(), picked: null, after: null, drag: null, menu: false, problem: "" };

const letter = (m, i) => m.frames[i].name;      // it keeps it when the order changes
const lineMovers = () => stickMovers(stick.on);
const movesOf = (movers) => kit.moves.filter((m) => m.devices.some((id) => movers.some((d) => d.id === id)));
/** The move that is shown: the one that was chosen, or the last one made for just these devices. */
function stickMove(movers) {
  const mine = movesOf(movers), chosen = line.chosen.get(stick.on);
  if (chosen === "new") return undefined;
  return mine.find((m) => m.id === chosen) || mine.findLast((m) => m.devices.length === movers.length) || mine.at(-1);
}

// ----- its times. A pace that was set in an older Multicam is counted in, and goes with the first change
const tenth = (s) => Math.round(s * 10) / 10;
const lineSeconds = (m) => m.frames.map((f) => Math.max(f.least, (f.seconds * 100) / m.pace));
/** The ways of one round, in the order they are gone: {from, to, seconds, hold}. */
function roundWays(m, seconds = lineSeconds(m)) {
  const there = m.frames.slice(1).map((f, i) => ({ from: i, to: i + 1, seconds: seconds[i + 1], hold: f.hold }));
  return m.back ? [...there, ...there.map((w) => ({ from: w.to, to: w.from, seconds: w.seconds, hold: m.frames[w.from].hold })).reverse()] : there;
}
const roundTakes = (m, seconds) => roundWays(m, seconds).reduce((n, w) => n + w.seconds + w.hold, 0);
const minutes = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const runsSay = (m) => (m.runs === 1 ? "once" : m.runs ? `${m.runs} times` : "on repeat");

// ----- what it does
function chooseMove(id) {
  line.chosen.set(stick.on, id);
  line.menu = false;
  placeStick();
}
/** Where the camera is now, as another position: at the end, or after the one that was asked for. In a new move if there is none yet. */
async function stickFrame(movers) {
  let m = stickMove(movers);
  if (m && m.playing !== null) return toast("Stop the move first");
  if (!m) {
    const n = [...Array(99).keys()].find((i) => !kit.moves.some((x) => x.name === `Move ${i + 1}`)) + 1;
    const id = (await moveApi("POST", "", { name: `Move ${n || ""}`.trim(), devices: movers.map((d) => d.id) }))?.id;
    if (!id) return;
    line.chosen.set(stick.on, id);
    m = { id, frames: [], pace: 100 };
  }
  const after = m.frames[line.after + 1] && line.after !== null ? line.after : null;
  if (after !== null && m.pace !== 100 && !await saveLine(m, lineSeconds(m))) return;
  const seconds = after === null ? [] : lineSeconds(m), time = after === null ? {} : { time: tenth(m.frames.slice(0, after + 1).reduce((n, f, i) => n + (i ? seconds[i] : 0) + f.hold, 0) + seconds[after + 1] / 2) };
  if (!await moveApi("POST", `/${m.id}/frame`, time)) return;
  Object.assign(line, { picked: null, after: null });
  placeStick();
  if (after === null) setTimeout(() => { const strip = moveBar.querySelector(".pos-strip"); strip?.scrollTo({ left: strip.scrollWidth, behavior: "smooth" }); }, 150);
}
function playStick(movers) {
  const m = stickMove(movers);
  if (!m || m.frames.length < 2) return toast("Add two positions first");
  Object.assign(line, { picked: null, after: null });
  moveApi("POST", `/${m.id}/${m.playing === null ? "play" : "stop"}`, {});
}
async function removeMove(m) {
  line.menu = false;
  if (await ask(`Remove ${m.name}?`, "Remove")) await moveApi("DELETE", `/${m.id}`);
  placeStick();
}
const saveLine = (m, seconds) => moveApi("PATCH", `/${m.id}`, { seconds: seconds.map((s) => Math.round(s * 100) / 100), pace: 100 });
/** The whole move slower or faster. Nothing goes faster than it can. */
function paceLine(m, by) {
  const was = lineSeconds(m), now = was.map((s, i) => Math.max(0.2, m.frames[i].least, s * by));
  if (by < 1 && now.every((s, i) => !i || s > was[i] - 0.05)) return toast("That’s as fast as it can go");
  saveLine(m, now);
}
/** Position i is reached so much later. The one after it stays when it is. */
function moveFrame(m, i, by) {
  const seconds = lineSeconds(m), quick = (k) => Math.max(0.2, m.frames[k].least), next = i + 1 < seconds.length;
  by = Math.max(quick(i) - seconds[i], next ? Math.min(by, seconds[i + 1] - quick(i + 1)) : by);
  seconds[i] += by;
  if (next) seconds[i + 1] -= by;
  return seconds;
}
/** Position i takes this long to get to. Everything after it moves along. */
function takesFrame(m, i, s) {
  const seconds = lineSeconds(m);
  seconds[i] = Math.max(0.2, m.frames[i].least, s);
  return seconds;
}
function pickFrame(i) {
  Object.assign(line, { picked: line.picked === i ? null : i, after: null });
  showTimeline(lineMovers());
}

// ----- dragging
function lineDown(e) {
  const m = stickMove(lineMovers()), card = e.target.closest("[data-frame]"), i = card ? Number(card.dataset.frame) : null;
  if (e.button || !m || i === null || (line.drag && line.drag.x !== null)) return;
  e.currentTarget.setPointerCapture(e.pointerId);
  line.drag = { i, x: e.clientX, moved: false, may: i > 0 && m.playing === null && (e.pointerType === "mouse" || line.picked === i), px: rowScale(m), seconds: lineSeconds(m) };
}
function lineMove(e) {
  const d = line.drag, m = stickMove(lineMovers());
  if (!d || d.x === null || !m || d.i >= m.frames.length) return;
  if (!d.moved && Math.abs(e.clientX - d.x) < LINE_TAP) return;
  d.moved = true;
  if (!d.may) return;
  d.seconds = moveFrame(m, d.i, Math.round((e.clientX - d.x) / (d.px || GAP_PX) / LINE_SNAP) * LINE_SNAP);
  showTimeline(lineMovers());
}
async function lineUp(e) {
  const d = line.drag, m = stickMove(lineMovers());
  if (!d || d.x === null) return;
  if (m && e.type === "pointerup" && d.moved && d.may) {
    d.x = null;
    await saveLine(m, d.seconds);
    await new Promise((done) => { setTimeout(done, 200); });      // what is saved is here by then
  }
  if (line.drag === d) line.drag = null;
  if (m && e.type === "pointerup" && !d.moved) pickFrame(d.i); else showTimeline(lineMovers());
}
/** px a second between the positions, so that they fill the row. 0: there is no room for that. */
function rowScale(m, seconds = lineSeconds(m)) {
  const strip = moveBar.querySelector(".pos-strip"), card = parseFloat(getComputedStyle(strip).getPropertyValue("--pos")), n = m.frames.length;
  const left = strip.clientWidth - card * (n + 1) - GAP_LEAST * n, all = seconds.slice(1).reduce((a, b) => a + b, 0);
  return all ? Math.max(0, left / all) : 0;
}

// ----- what it looks like
const AGAIN = 400, AGAIN_EACH = 110;      // ms to hold − or + before it goes on by itself, and between two steps then
/** Seconds to type over. It says what it became, or what it was if that was no number. */
function secondsBox(name, value, save) {
  const box = el("input", { class: "secs", inputmode: "decimal", autocomplete: "off", maxlength: 5, value: tenth(value), "aria-label": `${name}, in seconds`, onfocus: () => box.select(),
    onkeydown: (e) => { if (e.key === "Enter") box.blur(); }, onchange: () => { const v = parseFloat(box.value.replace(",", ".")); box.value = tenth(v >= 0 ? save(v) ?? v : value); } });
  return el("label", { class: "secs-box" }, box, " s");
}
/** − and +, which go on while they are held, faster and faster, and the number between them to type. It is saved on letting go. */
function stepper(name, value, least, save) {
  let now = value, timer = null, steps = 0;
  const box = secondsBox(name, value, save), input = box.firstElementChild;
  const step = (way) => { now = Math.max(least, Math.min(MOST_SECONDS, now + way * (steps < 6 ? 0.5 : steps < 16 ? 1 : 5))); steps++; input.value = tenth(now); };
  const end = () => { if (!timer) return; clearTimeout(timer); timer = null; if (now !== value) save(now); };
  const again = (way, wait) => { timer = setTimeout(() => { if (!input.isConnected) { timer = null; return; } step(way); again(way, AGAIN_EACH); }, wait); };
  const button = (way, sign, says) => el("button", { class: "btn", "aria-label": `${name}: ${says}`, oncontextmenu: (e) => e.preventDefault(),
    onpointerdown: (e) => { if (e.button || timer) return; e.currentTarget.setPointerCapture(e.pointerId); steps = 0; step(way); again(way, AGAIN); },
    onpointerup: end, onpointercancel: end, onlostpointercapture: end, onclick: (e) => { if (!e.detail) { steps = 0; step(way); save(now); } } }, sign);      // detail 0: the keyboard
  return el("div", { class: "stick-speed", role: "group", "aria-label": name }, el("span", {}, name), button(-1, "−", "less"), box, button(1, "+", "more"));
}
/** Typed: position i takes that long to get to. */
function typeSeconds(m, i, v) {
  const to = takesFrame(m, i, Math.min(MOST_SECONDS, v));
  if (to[i] > v + 0.05) toast(`${secondsSay(to[i])} is as fast as it can go there. Less easing or more speed makes it faster`);
  saveLine(m, to);
  return to[i];
}
/** The same for a whole round. How long it waits anywhere stays. */
function typeRound(m, v) {
  const was = lineSeconds(m), waits = roundWays(m, was).reduce((n, w) => n + w.hold, 0), by = Math.max(0, v - waits) / (roundTakes(m, was) - waits);
  const now = was.map((s, i) => Math.min(MOST_SECONDS, Math.max(0.2, m.frames[i].least, s * by))), takes = roundTakes(m, now);
  if (takes > v + 0.05) toast(`${secondsSay(takes)} is as fast as it can go`);
  saveLine(m, now);
  return takes;
}
/** The positions in another order. The times stay where they are. */
async function orderFrames(m, order, picked = null) {
  if (await moveApi("PATCH", `/${m.id}`, { order })) { line.picked = picked; placeStick(); }
}
function swapFrames(m, i, j) {
  const order = m.frames.map((_, k) => k);
  [order[i], order[j]] = [j, i];
  orderFrames(m, order, j);
}
function posCard(m, f, i) {
  const last = m.frames.length - 1, next = m.playing === i, says = m.playing !== null ? next ? "Next" : "" : i === 0 ? "Start" : i === last ? "End" : "";
  return el("button", { class: `pos${line.picked === i ? " on" : ""}${next ? " next" : ""}`, "data-frame": i, "aria-pressed": String(line.picked === i),
    "aria-label": `Position ${letter(m, i)}${says ? `, ${says.toLowerCase()}` : ""}`, onclick: (e) => { if (!e.detail) pickFrame(i); } },      // a finger or a mouse: lineUp
  el("b", { class: "pos-letter" }, letter(m, i)), says ? el("span", { class: "pos-tag" }, says) : null,
  f.pic ? el("img", { src: `/api/moves/${m.id}/pictures/${f.pic}.jpg`, alt: "", draggable: "false" }) : null,
  f.hold ? el("span", { class: "pos-wait" }, `Waits ${secondsSay(f.hold)}`) : null);
}
function posRow(m, movers, seconds, px) {
  const n = m?.frames.length || 0, free = !m || m.playing === null;
  const add = (label) => el("button", { class: "pos-add stick-frame", title: "Where the camera is now (K, or X on a controller)", onclick: () => stickFrame(movers) }, icon("plus"), label);
  const cards = m ? m.frames.flatMap((f, i) => [i ? el("span", { class: "pos-gap", "data-gap": i, style: `width:${Math.round(GAP_LEAST + px * seconds[i])}px` },
    line.after === i - 1 ? add("Add here") : free ? secondsBox(`From ${letter(m, i - 1)} to ${letter(m, i)}`, seconds[i], (v) => typeSeconds(m, i, v)) : el("span", {}, secondsSay(seconds[i]))) : null, posCard(m, f, i)]) : [];
  return [...cards, n && free && line.after === null ? el("span", { class: "pos-gap end" }) : null, free && line.after === null ? add("Add this position") : null,
    n < 2 && free ? el("p", { class: "pos-hint" }, n ? "Now move the camera to the next place, and add that." : "Move the camera to where it should start, and add that.") : null];
}
function posPop(m) {
  const i = line.picked, f = m?.frames[i];
  if (!f || m.playing !== null) return [];
  const send = (what) => moveApi("POST", `/${m.id}/frame`, { frame: i, ...what }), seconds = lineSeconds(m), last = m.frames.length - 1;
  const swap = (j) => el("button", { class: "btn", title: "They change places", onclick: () => swapFrames(m, i, j) }, `Swap with ${letter(m, j)}`);
  return [el("div", { class: "stick-row" }, el("b", { class: "pos-letter" }, letter(m, i)),
    i ? stepper("Get here in", seconds[i], Math.max(0.2, f.least), (v) => typeSeconds(m, i, v)) : null,
    stepper("Wait here", f.hold, 0, (v) => { const hold = Math.min(MOST_SECONDS, v); send({ hold }); return hold; }),
    stepper("Ease", f.ease, 0, (v) => { const ease = Math.min(MOST_EASE, v); send({ ease }); return ease; }),
    el("button", { class: "btn pos-close", "aria-label": "Close", onclick: () => pickFrame(i) }, icon("close"))),
  el("div", { class: "stick-row" }, i ? swap(i - 1) : null, i < last ? swap(i + 1) : null,
    m.frames.some((x) => x.ease !== f.ease) ? el("button", { class: "btn", onclick: () => moveApi("PATCH", `/${m.id}`, { ease: f.ease }) }, "Ease all like this") : null,
    i < last ? el("button", { class: "btn", title: "Another position between this one and the next", onclick: () => { Object.assign(line, { after: i, picked: null }); showTimeline(lineMovers()); } }, "Add one after") : null),
  el("div", { class: "stick-row" }, el("button", { class: "btn", onclick: () => moveApi("POST", `/${m.id}/go`, { frame: i }) }, "Go there"),
    el("button", { class: "btn", title: "Where the camera is now becomes this position", onclick: () => send({ here: true }) }, "Move it to here"),
    el("button", { class: "btn", "aria-label": `Remove position ${letter(m, i)}`, onclick: () => { line.picked = null; send({ remove: true }); } }, "Remove"),
    el("button", { class: "btn kit-stop", onclick: stopAllHere }, icon("stop"), "Stop"))];
}
function runsChoice(m) {
  const set = (runs) => moveApi("PATCH", `/${m.id}`, { runs }), several = m.runs > 1;
  const press = (label, runs) => el("button", { class: `btn${m.runs === runs ? " on" : ""}`, "aria-pressed": String(m.runs === runs), onclick: () => set(runs) }, label);
  const select = el("select", { class: `btn runs${several ? " on" : ""}`, "aria-label": "How many times it plays", onchange: () => { select.blur(); if (select.value) set(Number(select.value)); } },
    several ? null : el("option", { value: "" }, "Times"), [...new Set([...RUNS, ...(several ? [m.runs] : [])])].map((n) => el("option", { value: n }, `${n} times`)));
  select.value = several ? m.runs : "";
  return el("div", { class: "move-runs", role: "group", "aria-label": "How often it plays" }, press("Once", 1), select, press("On repeat", 0));
}
function playRow(m, movers) {
  const n = m?.frames.length || 0;
  if (n < 2) return [];
  const playing = m.playing !== null;
  return [runsChoice(m), el("button", { class: `btn toggle${m.back ? " on" : ""}`, "aria-pressed": String(m.back), title: "Each round goes back the way it came",
    onclick: () => moveApi("PATCH", `/${m.id}`, { back: !m.back }) }, "There and back"),
  playing ? null : el("button", { class: "btn", title: "The last position first", onclick: () => orderFrames(m, m.frames.map((_, i) => i).reverse()) }, "Reverse"),
  playing ? null : el("div", { class: "move-pace", role: "group", "aria-label": "The whole move" }, el("button", { class: "btn", onclick: () => paceLine(m, 1.25) }, "Slower"),
    secondsBox("One round takes", roundTakes(m), (v) => typeRound(m, v)), el("button", { class: "btn", onclick: () => paceLine(m, 0.8) }, "Faster")),
  el("button", { class: `btn stick-play ${playing ? "kit-stop" : "primary"}`, title: "Space, or Y on a controller", onclick: () => playStick(movers) }, icon(playing ? "stop" : "play"), playing ? "Stop" : "Play")];
}
function moveMenu(m, movers) {
  const name = m ? el("input", { value: m.name, maxlength: 40, "aria-label": "Its name", onkeydown: (e) => { if (e.key === "Enter") name.blur(); },
    onchange: () => { if (name.value.trim()) moveApi("PATCH", `/${m.id}`, { name: name.value }); } }) : null;
  return [...movesOf(movers).map((x) => el("button", { class: `btn${x === m ? " on" : ""}`, "aria-pressed": String(x === m), onclick: () => chooseMove(x.id) }, x.name)),
    el("button", { class: "btn", onclick: () => chooseMove("new") }, icon("plus"), "New move"),
    m ? el("label", {}, "Name", name) : null, m ? el("button", { class: "btn", onclick: () => removeMove(m) }, "Remove this move") : null,
    el("button", { class: "btn", onclick: openKitSetup }, "Set up")];
}
function showTimeline(movers) {
  const m = stickMove(movers), d = line.drag, id = m?.id || "", strip = moveBar.querySelector(".pos-strip");
  if (line.id !== id) Object.assign(line, { id, picked: null, after: null, drag: null, problem: m?.problem || "" });
  if (line.picked !== null && !m?.frames[line.picked]) line.picked = null;
  if (line.after !== null && !m?.frames[line.after + 1]) line.after = null;
  const playing = m ? m.playing : null, seconds = d && m && d.seconds.length === m.frames.length ? d.seconds : m ? lineSeconds(m) : [], px = d ? d.px : m ? rowScale(m, seconds) : 0;
  const what = m && [m.id, m.name, m.frames, m.pace, m.back, m.runs, playing];
  fill(moveHead.querySelector(".move-name"), [m?.name], () => [el("span", {}, m ? m.name : "New move"), icon("next")]);
  moveHead.querySelector(".move-name").setAttribute("aria-expanded", String(line.menu));
  const menu = moveHead.querySelector(".move-menu");
  menu.classList.toggle("hidden", !line.menu);
  if (line.menu) fill(menu, [what && what.slice(0, 2), movesOf(movers).map((x) => [x.id, x.name])], () => moveMenu(m, movers));
  else fill(menu, null, () => []);
  fill(strip, [movers.map((x) => x.id), what, seconds, px, line.picked, line.after], () => posRow(m, movers, seconds, px));
  fill(moveBar.querySelector(".move-row"), [movers.map((x) => x.id), what], () => playRow(m, movers));
  fill(stickBox.querySelector(".pos-pop"), [what, line.picked], () => posPop(m));
  stickBox.classList.toggle("playing", playing !== null);
  moveBar.classList.toggle("playing", playing !== null);
  moveBar.classList.toggle("picked", line.picked !== null);
  if (line.next !== playing) { line.next = playing; if (playing !== null) strip.querySelector(".next")?.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" }); }
  if (m?.problem && m.problem !== line.problem) toast(`${m.name}: ${m.problem}`, "error");
  line.problem = m?.problem || "";
  if (m?.leg && !line.running) { line.running = true; requestAnimationFrame(lineHead); }
}
/** Where the move is now, worked out between two messages: the way it has gone, and the words over the picture. */
function lineHead() {
  const m = stick.on && stickMove(lineMovers()), leg = m && m.playing !== null && m.leg, gaps = moveBar.querySelectorAll("[data-gap]");
  line.running = !!leg;
  if (!leg) { gaps.forEach((g) => g.style.removeProperty("--done")); return; }
  const gone = (performance.now() - leg.since) / 1000, part = Math.min(1, gone / (leg.seconds || 0.01)), start = leg.from === null, back = !start && leg.from > m.playing;
  const at = start ? 0 : back ? leg.from - part : leg.from + part;
  gaps.forEach((g) => g.style.setProperty("--done", `${Math.max(0, Math.min(1, at - Number(g.dataset.gap) + 1)) * 100}%`));
  const ways = roundWays(m), k = ways.findIndex((w) => w.from === leg.from && w.to === m.playing), before = ways.slice(0, Math.max(0, k)).reduce((n, w) => n + w.seconds + w.hold, 0);
  const waits = part === 1 && leg.hold > 0;
  setText(stickBox.querySelector(".prog-to"), leg.putting ? `Getting ready: saving position ${leg.putting[0]} of ${leg.putting[1]} on the slider` : start ? leg.run > 1 ? "Going back to the start" : "Going to the start" : waits ? `Waiting at ${letter(m, m.playing)}` : `On its way to ${letter(m, m.playing)}`);
  setText(stickBox.querySelector(".prog-run"), m.runs === 1 ? "" : `Round ${leg.run}${m.runs ? ` of ${m.runs}` : ""}`);
  setText(stickBox.querySelector(".prog-time"), start ? "" : `${minutes(Math.min(before + gone, roundTakes(m)))} of ${minutes(roundTakes(m))}`);
  requestAnimationFrame(lineHead);
}
