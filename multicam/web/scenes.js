// Scenes: the lights, where sliders and gimbals are, and the live camera, saved together and brought back with one press. The strip
// under the cameras (the running order from Studio, or every scene), the sheet to save and change them, and Get ready for the day.
// The computer that runs Multicam does the work (scenes.py); this only shows and asks.
"use strict";

const SCENES_KEY = "multicam-scenes";      // whether the strip shows on this screen
const scenes = { all: null, order: null, now: "", going: null, notes: [], stopped: false, tab: "order", sheet: "", photo: null, ready: null, hushed: "" };
const sceneById = (id) => scenes.all?.find((s) => s.id === id);
const sceneApi = (method, path, body) => kitAsk(method, `/api/scenes${path}`, body);      // asks first when a camera is live and has to move
const scenesHere = () => !!scenes.all && !IN_FRAME && !PRACTICE;
const scenesShown = () => scenesHere() && (localStorage.getItem(SCENES_KEY) ?? (scenes.all.length || scenes.order ? "1" : "0")) === "1";

let studioWants = "";                    // what Studio asked to see before there was anything to show it with

function takeScenes(msg) {
  if (!msg) return;
  if (!scenes.order && msg.order) scenes.tab = "order";
  Object.assign(scenes, { all: msg.scenes, order: msg.order, now: msg.now, going: msg.going, notes: msg.notes, stopped: msg.stopped });
  if (scenes.going) scenes.hushed = "";
  $("#scenesBtn").classList.toggle("hidden", !scenesHere());
  fitTopbar();
  renderScenes();
  const wants = studioWants;
  scenes.known = true;
  studioWants = "";
  if (wants) studioShows(wants);
}

/** Studio shows this page for a reason: a part whose scene has a question, Get ready, or the scenes themselves. */
function studioShows(what) {
  if (!["part", "ready", "scenes", "lights"].includes(what)) return;
  if (!scenes.known) { studioWants = what; return; }
  closeScenes();
  if (what === "lights") return;
  localStorage.setItem(SCENES_KEY, "1");
  renderScenes();
  const part = scenes.order?.parts[orderPart()];
  if (what === "part" && part) goPart(part);
  if (what === "ready") openReady();
}
function renderScenes() {
  if (!scenes.all) return;
  renderSceneBar();
  if (scenes.sheet) renderSceneSheet();
}

// ----- how far a scene is there: looked up each time, so it never says "set" once somebody changed something
const nearly = (d, at) => d.axes.every((a) => at[a.key] === undefined || Math.abs((d.at?.[a.key] ?? Infinity) - at[a.key]) <= (a.max - a.min) * 0.005);
const sameEffect = (light, want) => !want.effect || !light.state.effect || JSON.stringify(want.effect) === JSON.stringify(light.state.effect);
const sameLight = (light, want) => light.state.on === want.on && sameEffect(light, want) && (!want.on || light.kind === "switch" || (light.state.brightness === want.brightness && (light.kind === "dim" || ((light.kind === "white" || light.state.mode === want.mode)
  && (want.mode === "colour" && light.kind !== "white" ? light.state.hue === want.hue && light.state.saturation === want.saturation
    : Math.abs(light.state.kelvin - Math.min(light.kelvin_range[1], Math.max(light.kelvin_range[0], want.kelvin))) < 100)))));
/** [{what, state: "ok" | "wait" | "bad" | "off", says}] for each part of a scene. */
function sceneRows(scene) {
  const going = scenes.going?.id === scene.id, not = going ? "wait" : "off", rows = [];
  const lights = studio.lights.filter((l) => scene.lights?.[l.id]);
  if (lights.length) {
    const away = lights.filter((l) => l.status === "away");
    rows.push(away.length ? { what: away.map((l) => l.name).join(", "), state: "bad", says: "not answering" }
      : { what: "Lights", ...(lights.every((l) => sameLight(l, scene.lights[l.id])) ? { state: "ok", says: "set" } : { state: not, says: going ? "fading" : "changed since" }) });
  }
  for (const d of kit.devices.filter((x) => scene.places?.[x.id])) {
    rows.push({ what: d.name, ...(d.status !== "ready" ? { state: "bad", says: "not answering" } : nearly(d, scene.places[d.id]) ? { state: "ok", says: "in place" }
      : { state: not, says: going ? "moving" : "moved since" }) });
  }
  for (const x of studio.air.filter((a) => scene.air?.[a.id])) {
    rows.push({ what: x.name, ...(!x.state || x.problem ? { state: "bad", says: "not answering" } : sameAir(x, scene.air[x.id]) ? { state: "ok", says: "set" } : { state: x.to ? "wait" : not, says: x.to || going ? "on its way" : "changed since" }) });
  }
  const cam = state.cameras.find((c) => c.id === scene.live);
  if (cam) {
    rows.push({ what: cam.name, ...(liveOn() && state.switcher.camera_id === cam.id ? { state: "ok", says: "live" } : !cam.state.connected ? { state: "bad", says: "not answering" }
      : { state: not, says: going ? "live once it’s still" : "not live now" }) });
  }
  return rows;
}
const TICKS = { ok: "✓", bad: "!", wait: "…", off: "–" };
const rowOf = (r) => el("li", { class: `scene-row ${r.state}` }, el("i", { "aria-hidden": "true" }, TICKS[r.state]), el("span", {}, el("b", {}, r.what), ` ${r.says}`));

function scenePicture(scene, cam = scene.live) {
  const shown = scene.pictures.includes(cam) ? cam : scene.pictures[0];
  const box = el("span", { class: "scene-pic" });
  if (shown) box.append(turnedPicture(`${BASE}/api/scenes/${scene.id}/pictures/${shown}.jpg?v=${scene.saved}`, shown));
  else box.append(icon("scene"));
  return box;
}
function turnedPicture(src, camId) {
  const turn = state.cameras.find((c) => c.id === camId)?.rotation || 0, img = el("img", { src, alt: "", draggable: "false" });
  if (turn) { img.style.setProperty("--turn", `${turn}deg`); img.classList.add(turn % 180 ? "sideways" : "turned"); }
  img.onerror = () => img.remove();
  return img;
}

// ----- the strip under the cameras
const orderPart = () => scenes.order?.parts.findIndex((p) => p.id === scenes.order.part) ?? -1;
const goScene = (scene) => sceneApi("POST", `/${scene.id}/go`, {});
async function goPart(part) {
  const answer = await sceneApi("POST", "/part", { part: part.id });
  airNotes(answer);
  if (answer?.told === false) toast("Studio didn’t hear that, so what you record now isn’t put in this part", "warning");
  return answer;
}
function sceneList() {      // this project's first, then the ones for any project, then the rest
  const mine = scenes.order?.name.toLowerCase(), rank = (s) => (mine && s.project.toLowerCase() === mine ? 0 : s.project ? 2 : 1);
  return [...scenes.all].sort((a, b) => rank(a) - rank(b) || a.project.localeCompare(b.project));
}
function sceneTile(key, title, sub, scene, chosen, press) {
  return el("button", { class: `scene-tile${chosen ? " on" : ""}`, "data-key": key, "aria-pressed": String(chosen), onclick: press },
    scene ? scenePicture(scene) : el("span", { class: "scene-pic none" }), el("span", { class: "scene-words" }, el("b", {}, title), el("small", {}, sub)));
}
function renderSceneBar() {
  const shown = scenesShown(), bar = $("#sceneBar");
  bar.classList.toggle("hidden", !shown);
  $("#app").classList.toggle("scenes-on", shown);
  $("#scenesBtn").setAttribute("aria-pressed", String(shown));
  if (!shown) return;
  const { order } = scenes, inOrder = !!order && scenes.tab === "order", at = orderPart();
  const heading = sceneById(scenes.going?.id) || sceneById(scenes.now), rows = heading ? sceneRows(heading) : [];
  const next = order?.parts[at + 1], notes = scenes.hushed === JSON.stringify(scenes.notes) ? [] : scenes.notes;
  const title = scenes.going ? (scenes.going.phase === "last" ? heading?.name : `Going to ${heading?.name}`) : heading ? heading.name : scenes.stopped ? "Stopped" : "Scenes";
  const says = scenes.going ? "" : scenes.stopped ? "Everything stays where it is now." : heading ? "" : scenes.all.length ? "Press one to go to it." : "";
  fill(bar.querySelector(".scene-now"), [title, says, rows, notes, !!scenes.going], () => [
    el("div", { class: "scene-head" }, el("b", { title }, title),
      scenes.going ? el("button", { class: "btn kit-stop", onclick: () => sceneApi("POST", "/stop", {}) }, icon("stop"), "Stop") : null),
    says ? el("span", { class: "hint" }, says) : null,
    notes.length ? el("div", { class: "scene-notes", role: "status" }, el("p", {}, `${notes.join(". ")}.`),
      heading && !scenes.going ? el("button", { class: "btn", onclick: () => goScene(heading) }, "Try again") : null,
      el("button", { class: "btn quiet square", "aria-label": "Close", onclick: () => { scenes.hushed = JSON.stringify(scenes.notes); renderSceneBar(); } }, icon("close")))
      : el("ul", { class: "scene-rows" }, rows.map(rowOf))]);
  const tab = (id, name) => el("button", { class: `btn toggle${scenes.tab === id ? " on" : ""}`, "aria-pressed": String(scenes.tab === id), onclick: () => { scenes.tab = id; renderSceneBar(); } }, name);
  fill(bar.querySelector(".scene-tools"), [inOrder, order?.name, next?.name, scenes.all.length > 0], () => [
    ...(order ? [tab("order", "Running order"), tab("all", "All scenes")] : []),
    el("button", { class: "btn", onclick: () => openScenes("save") }, icon("plus"), "Save scene"),
    ...(scenes.all.length ? [el("button", { class: "btn", onclick: () => openReady() }, "Get ready"), el("button", { class: "btn quiet", onclick: () => openScenes("list") }, "Change or delete")] : []),
    inOrder && next ? el("button", { class: "btn primary scene-next", onclick: () => goPart(next) }, el("span", {}, at < 0 ? `Start: ${next.name}` : `Next: ${next.name}`), icon("next")) : null]);
  const tiles = bar.querySelector(".scene-tiles"), on = scenes.going?.id || scenes.now;
  fill(tiles, [inOrder, order?.parts, order?.part, inOrder ? null : on, scenes.all.map((s) => [s.id, s.name, s.project, s.live, s.saved, s.pictures]), studio.looks.map((l) => [l.id, l.name]), state.cameras.map((c) => [c.name, c.rotation])], () => (inOrder
    ? order.parts.map((p, i) => { const s = sceneById(p.scene), look = studio.looks.find((l) => l.id === p.look), other = p.scene_name || p.look_name; return sceneTile(p.id, `${i + 1}. ${p.name}`, s ? s.name : look ? `Lights: ${look.name}` : other ? `${other} isn’t on this computer` : "No scene", s, p.id === order.part, () => goPart(p)); })
    : scenes.all.length ? sceneList().map((s) => { const cam = state.cameras.find((c) => c.id === s.live); return sceneTile(s.id, s.name, s.project || (cam ? `${cam.name} goes live` : "Live camera left as it is"), s, s.id === on, () => goScene(s)); })
      : [el("p", { class: "hint" }, "Set the lights, sliders, gimbals and live camera how you like them, then save them as a scene. One press brings them all back.")]));
  const chosen = tiles.querySelector(".on")?.dataset.key;      // kept in sight when it changes, not when somebody scrolls
  if (chosen !== tiles._chosen) { tiles._chosen = chosen; tiles.querySelector(".on")?.scrollIntoView({ block: "nearest", inline: "center" }); }
}
function toggleScenes() {
  localStorage.setItem(SCENES_KEY, scenesShown() ? "0" : "1");
  renderScenes();
}

// ----- the sheet: saving one, and changing them
function openScenes(what) {
  Object.assign(scenes, { sheet: what, photo: null });
  $("#sceneSheet").classList.remove("hidden");
  renderSceneSheet(true);
}
function closeScenes() {
  if (scenes.ready) detachView($("#sceneNow"));
  Object.assign(scenes, { sheet: "", photo: null, ready: null });
  $("#sceneSheet").classList.add("hidden");
}
function renderSceneSheet(again = false) {
  const body = $("#sceneBody");
  if (again) body._shows = "";
  setText($("#sceneTitle"), { save: "Save scene", list: "Scenes", ready: "Get ready" }[scenes.sheet]);
  if (scenes.sheet === "ready") return renderReady();
  if (scenes.sheet === "list") return fill(body, ["list", scenes.all], () => [el("div", { class: "light-cards" }, sceneList().map(sceneCard))]);
  fill(body, ["save"], () => [saveForm()]);
  fillKeeps();
}

const whatLights = () => studio.lights.map((l) => `${l.name} ${l.state.on ? `${l.state.brightness}%` : "off"}`).join(", ");
const movers = () => kit.devices.filter((d) => d.status === "ready" && d.can.includes("move"));
function keeps() {
  return [["lights", "Lights", studio.lights.length ? whatLights() : "", "No lights yet"], ["kit", "Gimbals and sliders", movers().map((d) => d.name).join(", "), "None connected"],
    ["live", "Live camera", liveOn() ? liveCam().name : "", "Turn on Live first"]];
}
function fillKeeps() {      // how things are now, while the form is open
  for (const [key, , now, none] of keeps()) {
    const box = $(`#sceneBody [name="${key}"]`);
    if (!box) continue;
    if (box.disabled !== !now) Object.assign(box, { disabled: !now, checked: !!now });
    setText(box.closest("label").querySelector("small"), now ? (box.checked ? now : "Left as it is") : none);
  }
}
const SECONDS = [[0, "At once"], [2, "2 seconds"], [5, "5 seconds"]];
const secondsChoice = (now, set) => el("div", { class: "choices" }, SECONDS.map(([n, name]) => el("button", { class: `btn toggle${n === now ? " on" : ""}`, type: "button", "aria-pressed": String(n === now),
  onclick: (e) => { for (const b of e.currentTarget.parentNode.children) { const on = b === e.currentTarget; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); } set(n); } }, name)));
const projectsOf = () => [...new Set([scenes.order?.name, ...scenes.all.map((s) => s.project), ...studio.looks.map((l) => l.project)].filter(Boolean))];
const projectField = (now) => [el("label", {}, "Project, if it is for one", el("input", { name: "project", maxlength: 80, list: "sceneProjects", value: now })),
  el("datalist", { id: "sceneProjects" }, projectsOf().map((p) => el("option", { value: p })))];
function saveForm() {
  let seconds = 2;
  const says = el("span", { class: "hint" }, "Shows where the tripods and lights stood. On a phone this opens its camera.");
  return el("form", { class: "light-form cam-form scene-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); saveScene(e.target, seconds); } },
    el("label", {}, "Name", el("input", { name: "name", maxlength: 40, required: "", placeholder: "e.g. Interview, Product close-up" })), ...projectField(scenes.order?.name || ""),
    el("fieldset", { class: "scene-keeps" }, el("legend", {}, "What it keeps"), keeps().map(([key, name, now]) => el("label", {},
      el("input", { type: "checkbox", name: key, ...(now ? { checked: "" } : { disabled: "" }), onchange: fillKeeps }), el("span", {}, el("b", {}, name), el("small", {})))), airTicks()),
    el("div", { class: "scene-field" }, el("span", {}, "Lights change over"), secondsChoice(2, (n) => { seconds = n; })),
    el("div", { class: "scene-field" }, el("span", {}, "Photo of the room"), photoButton("Add a photo", async (jpeg) => { scenes.photo = jpeg; setText(says, "Photo added"); }), says),
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: closeScenes }, "Cancel"), el("button", { class: "btn primary", type: "submit" }, "Save scene")));
}
async function saveScene(form, seconds, replace = false) {
  const { name, project, lights, kit: moving, live } = form.elements;
  try {
    const { id } = await api("POST", "/api/scenes", { name: name.value, project: project.value, lights: lights.checked, kit: moving.checked, live: live.checked, seconds, replace, air: airTicked(form) });
    if (scenes.photo) await sendPhoto(id, scenes.photo);
  } catch (e) {
    if (e.data?.exists && await ask(`${e.message}. Replace it with how everything is now?`, "Replace")) return saveScene(form, seconds, true);
    if (!e.data?.exists) toast(e.message, "error");
    return;
  }
  scenes.tab = "all";
  localStorage.setItem(SCENES_KEY, "1");
  closeScenes();
  toast("Scene saved", "ok");
  renderScenes();
}

/** A button that takes a photo with a phone, or picks one: made smaller here, and given as a JPEG. */
function photoButton(name, take, pick = false) {      // pick: also one that was taken before. Smaller, as an AI is sent several
  const input = el("input", { type: "file", accept: "image/*", ...(pick ? {} : { capture: "environment" }), class: "hidden" });
  input.onchange = async () => {
    try {
      const bitmap = await createImageBitmap(input.files[0]), part = Math.min(1, (pick ? 1400 : 1920) / Math.max(bitmap.width, bitmap.height));
      const canvas = el("canvas", { width: Math.round(bitmap.width * part), height: Math.round(bitmap.height * part) });
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      await take(await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.85)));
    } catch { toast("That photo can’t be used", "error"); }
    input.value = "";
  };
  return el("span", {}, input, el("button", { class: "btn", type: "button", onclick: () => input.click() }, icon("camera"), name));
}
async function sendPhoto(id, jpeg) {
  const r = await fetch(`${BASE}/api/scenes/${id}/room`, { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: jpeg });
  if (!r.ok) throw new Error("Couldn’t keep the photo");
}

function sceneCard(s) {
  const change = (body) => sceneApi("PATCH", `/${s.id}`, body), cam = state.cameras.find((c) => c.id === s.live);
  const has = [s.lights && "Lights", s.places && "gimbals and sliders", cam && `${cam.name} live`].filter(Boolean).join(", ");
  return el("section", { class: "light-card scene-card" }, el("div", { class: "scene-card-head" }, scenePicture(s),
    el("div", {}, el("b", {}, s.name), el("span", { class: "hint" }, s.project || "Any project"), el("span", { class: "hint" }, has))),
  nameForm(s, change),
  secondsChoice(s.seconds, (n) => change({ seconds: n })), scenePlays(s, change),
  el("div", { class: "choices" }, el("button", { class: "btn", onclick: () => saveAgain(s) }, "Save again as it is now"),
    photoButton(s.room ? "New photo" : "Add a photo", async (jpeg) => { try { await sendPhoto(s.id, jpeg); } catch (e) { toast(e.message, "error"); } }),
    s.lights ? el("button", { class: "btn", onclick: () => sceneAsLook(s) }, "Save its lights as a look") : null,
    el("button", { class: "btn", "aria-label": `Archive the scene ${s.name}`, onclick: () => removeScene(s, true) }, "Archive"),
    el("button", { class: "btn", "aria-label": `Delete the scene ${s.name}`, onclick: () => removeScene(s) }, "Delete")));
}
async function removeScene(s, archive = false) {
  const does = archive ? "Archive" : "Delete";
  if (toasts.host && !await ask(`${does} the scene ${s.name}?`, does)) return;
  const done = await sceneApi("DELETE", `/${s.id}${archive ? "?archive=1" : ""}`);
  if (done) undoToast(`${does}d ${s.name}`, putBack(done.undo));
}
async function sceneAsLook(s) {
  if (await lightsApi("POST", "/api/looks", { scene: s.id })) toast(`${s.name} is a look now, under Lights. The scene is still here`, "ok");
}
/** The move with keyframes that it starts, if there are any (kit/moves.py). */
function scenePlays(s, change) {
  const moves = kit.moves.filter((m) => m.frames.length > 1);
  if (!moves.length && !s.plays) return null;
  const select = el("select", { "aria-label": `Move that ${s.name} starts`, onchange: (e) => change({ plays: e.target.value }) }, el("option", { value: "" }, "No move"),
    moves.map((m) => el("option", { value: m.id }, m.name)), s.plays && !moves.some((m) => m.id === s.plays) ? el("option", { value: s.plays }, "Removed") : null);
  select.value = s.plays;
  return el("label", { class: "kit-choice" }, el("span", {}, "Then play"), select);
}
async function saveAgain(s) {
  const done = await sceneApi("POST", "", { id: s.id, name: s.name, project: s.project, seconds: s.seconds, lights: !!s.lights, kit: !!s.places, live: !!s.live });
  if (done) undoToast(`${s.name} is how everything is now`, putBack(done.undo));
}

// ----- Get ready: is it all connected, and does each picture still match?
function openReady(part) {
  const first = part || scenes.order?.parts.find((p) => sceneById(p.scene)), scene = first ? sceneById(first.scene) : sceneById(scenes.now) || sceneList()[0];
  if (!scene) return toast("Save a scene first", "warning");
  scenes.ready = { scene: scene.id, part: first?.id || "", cam: "", look: "both", seen: {} };
  openScenes("ready");
  if (studio.lights.length) api("POST", "/api/lights/check").catch((e) => toast(e.message, "error"));
  if (studio.batteries.length) api("POST", "/api/batteries/check").catch(() => {});
  goScene(scene);
}
function readyChecks(scene) {
  return [...studio.lights.filter((l) => scene.lights?.[l.id]).map((l) => ({ what: l.name, state: l.status === "away" ? "bad" : l.status === "ok" ? "ok" : "wait",
    says: l.status === "away" ? "not answering. Is it switched on?" : l.status === "ok" ? "connected" : l.problem || "checking" })),
  ...studio.batteries.map((b) => ({ what: b.name, state: b.low ? "bad" : b.missed || !b.at ? "wait" : "ok", says: b.at ? `${b.percent}%${b.low ? ", charge it" : ""}` : "not read yet" })),
  ...kit.devices.filter((d) => scene.places?.[d.id]).map((d) => ({ what: d.name, state: d.status === "ready" ? "ok" : "bad", says: d.status === "ready" ? "connected" : "not answering. Is it switched on?" })),
  ...camsOn().map((c) => ({ what: c.name, state: c.state.connected ? "ok" : "bad", says: c.state.connected ? "connected" : "not answering. Is it switched on?" }))];
}
function renderReady() {
  const r = scenes.ready, scene = sceneById(r.scene);
  if (!scene) return closeScenes();
  const cams = camsOn().filter((c) => scene.pictures.includes(c.id));
  if (!cams.some((c) => c.id === r.cam)) r.cam = (cams.find((c) => c.id === scene.live) || cams[0])?.id || "";
  const cam = cams.find((c) => c.id === r.cam), device = cam && kit.devices.find((d) => d.camera === cam.id && scene.places?.[d.id] && d.status === "ready" && kitMoves(d));
  const checks = readyChecks(scene), bad = checks.filter((c) => c.state === "bad").length, off = device && !scenes.going && !nearly(device, scene.places[device.id]);
  const body = $("#sceneBody"), part = scenes.order?.parts.find((p) => p.id === r.part), look = (k) => () => { r.look = k; renderReady(); };
  fill(body, ["ready", scene.id, scene.saved, r.cam, cams.map((c) => [c.id, c.name, c.rotation]), device?.id, device?.axes], () => {
    const picked = cam ? el("section", { class: "ready-match" }, el("h3", {}, "Does each picture still match?"),
      el("div", { class: "choices", id: "readyCams" }, cams.map((c) => el("button", { class: `btn toggle${c.id === r.cam ? " on" : ""}`, "data-cam": c.id, "aria-pressed": String(c.id === r.cam), onclick: () => { r.cam = c.id; renderReady(); } }, c.name))),
      el("div", { class: "ready-pic gg-on-picture" }, el("canvas", { id: "sceneNow" }), el("div", { class: "ready-saved" }, turnedPicture(`${BASE}/api/scenes/${scene.id}/pictures/${cam.id}.jpg?v=${scene.saved}`, cam.id))),
      el("div", { class: "choices", id: "readyLook" }, [["now", "Now"], ["both", "Both"], ["saved", "Saved"]].map(([k, name]) => el("button", { class: "btn toggle", "data-look": k, onclick: look(k) }, name))),
      device ? el("div", { class: "choices" }, device.axes.map((a) => axisButtons(device, a))) : null,
      el("p", { class: "hint" }, device ? "If they don’t line up, move the tripod back, or use the arrows and keep it like this." : "If they don’t line up, move the tripod until they do."),
      el("div", { class: "choices" }, el("button", { class: "btn", id: "readyGood", onclick: () => looksRight(scene, cam, device) }), el("span", { class: "hint", id: "readySeen" })))
      : el("section", { class: "ready-match" }, el("p", { class: "hint" }, "No camera had a picture when this scene was saved, so there is nothing to compare."));
    return [el("div", { class: "ready" }, el("section", { class: "ready-kit" }, el("h3", {}, "Is it all connected?"), el("ul", { class: "scene-rows", id: "readyChecks" }),
      el("button", { class: "btn", id: "readyAgain", onclick: () => { api("POST", "/api/lights/check").catch(() => {}); goScene(scene); } }, "Try again"),
      scene.room ? el("figure", {}, el("figcaption", {}, "Where everything stood"), el("img", { class: "room-photo", src: `${BASE}/api/scenes/${scene.id}/pictures/room.jpg?v=${scene.saved}`, alt: "The room when this scene was saved" })) : null), picked),
    el("div", { class: "ready-foot" }, el("span", { class: "hint", id: "readySum" }), el("button", { class: "btn kit-stop", id: "readyStop", onclick: () => sceneApi("POST", "/stop", {}) }, icon("stop"), "Stop"), el("button", { class: "btn primary big", id: "readyStart", onclick: startReady }))];
  });
  fill($("#readyChecks"), checks, () => checks.map(rowOf));
  $("#readyStop").classList.toggle("hidden", !scenes.going);
  $("#readyAgain").classList.toggle("hidden", !bad);
  setText($("#readySum"), scenes.going ? `Going to ${scene.name}…` : bad ? `${bad === 1 ? "One thing isn’t" : `${bad} things aren’t`} answering. You can start without ${bad === 1 ? "it" : "them"}.` : "Everything is connected.");
  setText($("#readyStart"), part ? `Start with ${part.name}` : "Done");
  if (!cam) return;
  attachView($("#sceneNow"), cam.id);
  body.querySelector(".ready-pic").dataset.look = r.look;
  for (const b of $("#readyLook").querySelectorAll("[data-look]")) { b.classList.toggle("on", b.dataset.look === r.look); b.setAttribute("aria-pressed", String(b.dataset.look === r.look)); }
  for (const b of $("#readyCams").children) setText(b, `${cams.find((c) => c.id === b.dataset.cam).name}${r.seen[b.dataset.cam] ? " ✓" : ""}`);
  setText($("#readyGood"), off ? "Keep it like this" : "Looks right");
  setText($("#readySeen"), `${cams.filter((c) => r.seen[c.id]).length} of ${cams.length} checked`);
}
async function looksRight(scene, cam, device) {
  const r = scenes.ready, now = kit.devices.find((d) => d.id === device?.id);
  if (now && !nearly(now, scene.places[now.id])) {
    const more = scenes.all.filter((s) => s.id !== scene.id && s.places?.[now.id]).length;
    const others = more > 0 && await ask(`${now.name} is a little off from where it was. Shift it by the same amount in ${more === 1 ? "the other scene" : `the other ${more} scenes`} too?`, "Only this scene", false, [["Shift them all", "all"]]);
    if (more > 0 && !others) return;
    if (!await sceneApi("POST", `/${scene.id}/line_up`, { device: now.id, others: others === "all" })) return;
  }
  if (scenes.ready !== r) return;
  r.seen[cam.id] = true;
  r.cam = camsOn().find((c) => scene.pictures.includes(c.id) && !r.seen[c.id])?.id || cam.id;
  renderReady();
}
async function startReady() {
  const part = scenes.order?.parts.find((p) => p.id === scenes.ready.part);
  if (part && !await goPart(part)) return;
  localStorage.setItem(SCENES_KEY, "1");
  if (part) scenes.tab = "order";
  closeScenes();
  renderScenes();
}

function initScenes() {
  $("#scenesBtn").onclick = toggleScenes;
  $("#sceneClose").onclick = closeScenes;
  $("#sceneSheet").onclick = (e) => { if (e.target.id === "sceneSheet") closeScenes(); };
  document.addEventListener("studio-shows", (e) => studioShows(e.detail));
}
