// The Room page as a list: every light and device on one line, in groups that open with an arrow. And Add a device, one sheet
// for Home Assistant, what is nearby and LED strips. The map and the small cards are room.js; both show the same room.
"use strict";

const ROOM_SORTS = [["mine", "My order"], ["name", "By name"], ["on", "On first"]];
const OWN_GROUPS = ["lights", "strips", "air", "cams", "people"];      // these come with the page and can't be removed

function goRoomTab(id) {
  room.tab = id; room.kept = false;
  try { localStorage.setItem("roomTab", id === "map" ? "plan" : id); } catch { /* a private window */ }      // "map" and "flat" were kept before the 3D room was what the page opens on
  renderLights();
}
function roomTabs() {
  const tab = (id, words) => el("button", { class: `btn toggle${roomTab() === id ? " on" : ""}`, "aria-pressed": String(roomTab() === id), "data-room-tab": id, onclick: () => goRoomTab(id) }, words);
  return el("div", { class: "room-tabs", role: "group", "aria-label": "Show the room as" }, window.STUDIO_ROOM ? tab("3d", "3D room") : null, tab("map", "Map"), tab("list", "List"));
}
function roomArrow() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", "room-arrow");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = '<path d="M6 3l5 5-5 5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>';
  return svg;
}
const thingOn = (t) => { const light = lightOf(t.id), air = airOf(t.id); return light ? !!light.state.on : air ? airOn(air) : false; };
function cameFrom(t) {
  const light = lightOf(t.id);
  if (light) return light.home ? "Home Assistant" : light.strip ? "LED strip, Wi-Fi" : light.kit ? "A plug-in" : "Bluetooth";
  return airOf(t.id) ? "Home Assistant" : t.kind === "camera" ? "Cameras" : "";
}
function rowSays(t) {
  const light = lightOf(t.id), air = airOf(t.id), s = light?.state;
  if (light) return !s.on ? "Off" : light.kind === "switch" ? "On" : `On, ${s.brightness}%${s.mode !== "colour" && (light.kind === "colour" || light.kind === "white") ? `, ${s.kelvin}K` : ""}`;
  if (air) return [airMoves(air), airSays(air, true)].filter(Boolean).join(". ");
  return t.worn ? "Worn" : "";
}

/** The one slider a row has: how bright, how far open, how fast or how warm. The rest is inside the row. */
function rowSlider(t) {
  const light = lightOf(t.id), air = airOf(t.id), s = air?.state || {}, to = air?.to || {};
  const make = (words, value, low, high, unit, step, live, done) => {
    const said = el("output", {}), input = el("input", { type: "range", min: low, max: high, step, "aria-label": `${t.name}: ${words}`, "data-key": `row-${words}` });
    const show = () => setText(said, `${Math.round(input.value)}${unit}`);
    input.value = value;
    show();
    input.oninput = () => { studio.dragging = t.id; show(); live?.(Number(input.value)); };
    input.onchange = () => { studio.dragging = ""; done?.(Number(input.value)); };
    return el("span", { class: "room-quick" }, input, said);
  };
  if (light) return light.kind !== "switch" && light.state.on ? make("Brightness", light.state.brightness, 0, 100, "%", 1, (brightness) => sendLight(light.id, { brightness })) : null;
  if (!air || air.problem && !air.state) return null;
  // A blind or a fan that followed a finger would start and stop all the way, so these are sent when the slider is let go
  if (air.kind === "blind") return air.can.position ? make("How far open", to.open ?? s.open ?? 0, 0, 100, "%", 1, null, (open) => setAir(air, { open })) : null;
  if (!s.on) return null;
  if (air.kind === "fan") return air.can.speed ? make("Speed", to.speed ?? s.speed ?? 0, 0, 100, "%", air.can.speed > 1 ? "any" : 1, null, (n) => setAir(air, n < 1 ? { on: false } : { on: true, speed: Math.round(n) })) : null;
  return air.can.temp ? make("Temperature", to.temp ?? s.temp ?? air.can.temp[0], air.can.temp[0], air.can.temp[1], "°", air.can.temp[2], null, (temp) => setAir(air, { temp })) : null;
}
function rowSwitch(t) {
  const light = lightOf(t.id), air = airOf(t.id), on = thingOn(t);
  if (!light && (!air || air.kind === "blind")) return el("span", { class: "room-switch none" });
  return el("button", { class: "room-switch", role: "switch", "aria-checked": String(on), "aria-label": `${t.name}: on`, "data-key": "row-on",
    onclick: () => (light ? sendLight(light.id, { on: !on }) : setAir(air, { on: !on })) });
}

// ---- The small menu: the three dots on a row, or a right-click on it
function shutRoomMenu(back = true) {
  const menu = $("#roomMenu");
  if (!menu) return;
  menu.remove();
  document.removeEventListener("pointerdown", room.menuAway, true);
  if (back && room.menuFrom?.isConnected) room.menuFrom.focus({ preventScroll: true });
  room.menuFrom = null;
}
function openRoomMenu(e, name, items) {
  e.preventDefault();
  shutRoomMenu(false);
  items = items.filter(Boolean).filter((it, i, all) => it !== "-" || (i > 0 && i < all.length - 1 && all[i - 1] !== "-"));      // no line first, last or twice
  const from = e.currentTarget, byKeys = !e.clientX && !e.clientY, at = byKeys || e.type === "click" ? from.getBoundingClientRect() : { left: e.clientX, bottom: e.clientY };
  const menu = el("div", { id: "roomMenu", class: "room-menu", role: "menu", "aria-label": name,
    onkeydown: (k) => {
      const all = [...menu.querySelectorAll("button:not([disabled])")], i = all.indexOf(document.activeElement), to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[k.key];
      if (k.key === "Escape" || k.key === "Tab") { k.preventDefault(); k.stopPropagation(); shutRoomMenu(); } else if (to !== undefined) { k.preventDefault(); all[(to + all.length) % all.length]?.focus(); }
    } },
  items.filter(Boolean).map((it) => (it === "-" ? el("hr", {}) : el("button", { role: "menuitem", class: it.red ? "red" : "", ...(it.off ? { disabled: "" } : {}), onclick: () => { shutRoomMenu(); it.go(); } }, it.words))));
  room.menuFrom = from.closest(".room-row, .room-ghead")?.querySelector(".room-dots, .room-gname") || from;
  $("#lightSheet").append(menu);
  const box = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(at.left, innerWidth - box.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(at.bottom + 4, innerHeight - box.height - 8))}px`;
  room.menuAway = (down) => { if (!menu.contains(down.target)) shutRoomMenu(false); };
  document.addEventListener("pointerdown", room.menuAway, true);
  menu.querySelector("button:not([disabled])")?.focus({ preventScroll: true });
}
const inGroup = (group) => room.things.filter((t) => t.group === group && t.room === room.now);
function moveRow(t, by) {
  t = thingOf(t.id) || t;      // the row may be older than the newest list of things
  const its = inGroup(t.group), i = its.indexOf(t), other = its[i + by];
  if (!other) return;
  const ids = room.things.map((x) => x.id), a = ids.indexOf(t.id), b = ids.indexOf(other.id);
  [ids[a], ids[b]] = [ids[b], ids[a]];
  roomChange({ order: ids });
}
const fitsGroup = (t, id) => (id !== "cams" || t.kind === "camera") && (id !== "people" || t.kind === "person");      // a lamp is never a camera or a person
function rowMenu(t) {
  t = thingOf(t.id) || t;
  const light = lightOf(t.id), air = airOf(t.id), on = thingOn(t), its = inGroup(t.group), i = its.indexOf(t), sorted = room.sort !== "mine" || !!room.find.trim();
  return [
    light || air && air.kind !== "blind" ? { words: on ? "Turn off" : "Turn on", go: () => (light ? sendLight(light.id, { on: !on }) : setAir(air, { on: !on })) } : null,
    air?.kind === "blind" ? { words: "Open", go: () => setAir(air, { open: 100 }) } : null, air?.kind === "blind" ? { words: "Close", go: () => setAir(air, { open: 0 }) } : null,
    light && studio.lights.length > 1 ? { words: "All off except this", go: () => lightsApi("POST", "/api/lights/all", { only: [light.id] }) } : null,
    "-",
    { words: room.rows[t.id] ? "Close" : "Open its controls", go: () => openRow(t.id) },
    { words: t.shown ? "Take off the map" : "Show on the map", go: () => putThing(t.id, { shown: !t.shown }, t.shown ? `${t.name} is off the map. It stays in this list` : `${t.name} is on the map`) },
    "-",
    { words: "Move up", off: sorted || i < 1, go: () => moveRow(t, -1) }, { words: "Move down", off: sorted || i < 0 || i >= its.length - 1, go: () => moveRow(t, 1) },
    ...room.groups.filter((g) => g.id !== t.group && fitsGroup(t, g.id)).map((g) => ({ words: `Move to ${g.name}`, go: () => putThing(t.id, { group: g.id }, `${t.name} is in ${g.name}`) })),
    t.own || light || air ? "-" : null,
    t.own ? { words: "Remove", red: true, go: () => { delete room.rows[t.id]; roomChange({ remove: t.id }, `${t.name} is removed`); } }
      : light ? { words: "Remove…", red: true, go: () => removeLight(light) }      // both ask first
        : air ? { words: "Remove…", red: true, go: async () => { if (await ask(`Remove ${air.name}? It leaves your looks and scenes, and stays in Home Assistant.`, "Remove")) lightsApi("DELETE", `/api/air/${air.id}`); } } : null];
}
function groupMenu(g) {
  return [{ words: "Rename", go: () => { room.naming = g.id; renderLights(); $("#lightCards .room-name-form input")?.select(); } },
    OWN_GROUPS.includes(g.id) ? null : { words: "Remove the group", red: true, go: async () => { if (await ask(`Remove the group ${g.name}? What is in it stays, in the group it came with.`, "Remove")) roomChange({ remove: g.id }, `${g.name} is removed`); } }];
}

// ---- Dragging a row to change the order, with a mouse or a pen. A finger scrolls the list, and has Move up and Move down in the menu
function holdRow(e, t) {
  if (e.button || e.pointerType === "touch" || room.sort !== "mine" || room.find.trim()) return;
  const from = { x: e.clientX, y: e.clientY }, row = e.currentTarget.closest(".room-row");
  let over = null, moved = false;
  const clear = () => document.querySelectorAll("#lightCards :is(.before, .after, .into)").forEach((x) => x.classList.remove("before", "after", "into"));
  const move = (m) => {
    if (!moved && Math.hypot(m.clientX - from.x, m.clientY - from.y) < 8) return;
    moved = room.dragged = true;
    room.held = { does: "order" };      // nothing is rebuilt under the row meanwhile
    row.classList.add("lifted");
    clear();
    const at = document.elementFromPoint(m.clientX, m.clientY)?.closest(".room-row, .room-ghead");
    over = null;
    if (!at || at === row || !fitsGroup(t, at.closest("[data-group]")?.dataset.group)) return;
    if (at.matches(".room-row")) {
      const box = at.getBoundingClientRect(), after = m.clientY > box.top + box.height / 2;
      at.classList.add(after ? "after" : "before");
      over = { id: at.dataset.row, after };
    } else { at.classList.add("into"); over = { group: at.dataset.group }; }
  };
  const up = () => {
    removeEventListener("pointermove", move);
    removeEventListener("pointerup", up);
    removeEventListener("pointercancel", up);
    if (!moved) return;
    row.classList.remove("lifted");
    clear();
    room.held = null;
    setTimeout(() => { room.dragged = false; });      // after the click that ends the drag
    if (over) dropRow(t, over); else renderLights();
  };
  addEventListener("pointermove", move);
  addEventListener("pointerup", up);
  addEventListener("pointercancel", up);
}
function dropRow(t, over) {
  t = thingOf(t.id) || t;
  const ids = room.things.map((x) => x.id).filter((id) => id !== t.id), target = over.id ? thingOf(over.id) : inGroup(over.group).find((x) => x !== t), group = over.group || target.group;
  if (target) ids.splice(ids.indexOf(target.id) + (over.after ? 1 : 0), 0, t.id); else ids.push(t.id);
  roomChange({ order: ids, ...(group !== t.group ? { things: { [t.id]: { group } } } : {}) });
}

// ---- The rows
function openRow(id) {
  if (room.dragged) return;
  if (room.rows[id]) delete room.rows[id]; else room.rows[id] = 1;
  room.opening = room.rows[id] ? id : "";      // only what was just opened slides in: the list is built again at every change
  renderLights();
}
function listRow(t) {
  const open = !!room.rows[t.id], light = lightOf(t.id), air = airOf(t.id), lit = shines(t, true), battery = batteryOn(t.id), pic = roomPic(t.pic === "person" ? "stand" : t.pic), says = rowSays(t), from = cameFrom(t);
  const problem = light?.problem || air?.problem ? (air?.state ? "Look at this" : "Not answering") : "";
  if (lit.length) pic.style.color = lit[0];
  const dot = el("i", { class: `room-dot${thingOn(t) ? "" : " off"}` });
  if (lit.length) dot.style.background = lit[0];
  return el("div", { class: `room-row${open ? " open" : ""}${thingOn(t) || !(light || air) ? "" : " off"}`, "data-row": t.id, "data-thing": t.id, "data-light": t.id, oncontextmenu: (e) => { if (!e.target.closest(".room-row-body")) openRoomMenu(e, t.name, rowMenu(t)); } },
    el("div", { class: "room-row-head" },
      el("button", { class: "room-row-name", "aria-expanded": String(open), "data-key": "row-name", onclick: () => openRow(t.id), onpointerdown: (e) => holdRow(e, t) }, roomArrow(), pic, el("strong", {}, t.name),
        problem ? el("span", { class: "light-problem" }, problem) : says ? el("span", { class: "room-says-now" }, light || air ? dot : null, says) : null),
      el("span", { class: "room-from" }, from), rowSlider(t) || el("span", { class: "room-quick none" }),
      el("span", { class: `room-battery${battery?.low ? " light-problem" : ""}` }, battery?.at ? [chargePic(battery.percent, chargeHow(battery)), `${battery.percent}%`] : null), rowSwitch(t),
      el("button", { class: "room-dots", "aria-label": `More for ${t.name}`, "aria-haspopup": "menu", "data-key": "row-more", onclick: (e) => openRoomMenu(e, t.name, rowMenu(t)) }, el("span", { "aria-hidden": "true" }, "···"))),
    open ? el("div", { class: `room-row-body${room.opening === t.id ? " opens" : ""}` }, openCard(t)) : null);
}
function groupNameForm(g) {
  const done = () => { room.naming = ""; renderLights(); };
  return el("form", { class: "room-name-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); const name = e.target.elements.name.value; done(); roomChange(g ? { group: { id: g.id, name } } : { add: { group: name } }, g ? "Renamed" : `${name.trim()} is added, at the top`); },
    onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); done(); } } },
  el("input", { name: "name", maxlength: 40, required: "", value: g?.name || "", placeholder: "e.g. Background lights", "aria-label": g ? `Name of ${g.name}` : "Name of the new group" }),
  el("button", { class: "btn primary", type: "submit" }, g ? "Rename" : "Add group"), el("button", { class: "btn quiet", type: "button", onclick: done }, "Cancel"));
}
function listParts() {
  const find = room.find.trim().toLowerCase(), by = { name: (a, b) => a.name.localeCompare(b.name), on: (a, b) => thingOn(b) - thingOn(a) }[room.sort];
  const groups = room.groups.map((g) => {
    const all = inGroup(g.id), its = all.filter((t) => !find || t.name.toLowerCase().includes(find) || g.name.toLowerCase().includes(find)), lights = its.map((t) => lightOf(t.id)).filter(Boolean), on = lights.filter((l) => l.state.on).length;
    const shut = !find && !!room.shut[g.id], empty = !all.length && !OWN_GROUPS.includes(g.id);      // a group somebody made shows while it is still empty, to drag things into
    if (!its.length && !(empty && !find)) return null;
    if (by) its.sort(by);
    return el("section", { class: `room-group rows${shut ? " shut" : ""}`, "data-group": g.id },
      room.naming === g.id ? groupNameForm(g) : el("div", { class: "room-ghead", "data-group": g.id, oncontextmenu: (e) => openRoomMenu(e, g.name, groupMenu(g)) },
        el("button", { class: "room-gname", "aria-expanded": String(!shut), onclick: () => { room.shut[g.id] = !shut; room.opening = shut ? `group ${g.id}` : ""; renderLights(); } }, roomArrow(), el("b", {}, g.name)),
        el("span", { class: "room-count" }, lights.length ? `${on} of ${lights.length} on` : String(its.length)),
        lights.length ? el("button", { class: "btn quiet", "aria-label": `${g.name}: all ${on ? "off" : "on"}`, onclick: () => lights.forEach((l) => sendLight(l.id, { on: !on })) }, on ? "All off" : "All on") : null,
        el("button", { class: "room-dots", "aria-label": `More for ${g.name}`, "aria-haspopup": "menu", onclick: (e) => openRoomMenu(e, g.name, groupMenu(g)) }, "···")),
      shut ? null : el("div", { class: `room-rows-box${room.opening === `group ${g.id}` ? " opens" : ""}` }, its.length ? its.map(listRow) : el("p", { class: "hint" }, "Nothing in this group yet. Drag a row here, or use Move to in its menu.")));
  });
  const bar = el("div", { class: "room-list-bar" },
    el("label", { class: "room-sort" }, el("span", {}, "Order"), el("select", { "aria-label": "Order of the list", onchange: (e) => { room.sort = e.target.value; renderLights(); } }, ROOM_SORTS.map(([v, words]) => el("option", { value: v, ...(room.sort === v ? { selected: "" } : {}) }, words)))),
    el("button", { class: "btn", onclick: () => { room.naming = "new"; renderLights(); $("#lightCards .room-name-form input")?.focus(); } }, icon("plus"), "New group"));
  room.opening = "";
  return [bar, room.naming === "new" ? groupNameForm(null) : null,
    ...(find && !groups.some(Boolean) ? [el("p", { class: "hint" }, `Nothing in this room is called “${room.find.trim()}”.`)] : groups)];
}

// ---- Add a device: one sheet, three places to add from
const ADD_KINDS = [["all", "All"], ["light", "Lights"], ["blind", "Blinds"], ["air", "Fans and air"], ["plug", "Plugs"]];
const foundKind = (f) => (f.plug ? "plug" : !f.air ? "light" : f.kind === "blind" ? "blind" : "air");
async function openRoomAdd(tab) {
  room.add = { tab: "", kind: "all", find: "", made: {}, opens: true };
  room.addFrom = document.activeElement;
  Object.assign(studio, { found: null, added: [], nearProblem: "", addProblem: "" });      // each opening looks afresh
  toAddTab(tab || (studio.home ? "home" : "near"));
  $("#roomAdd").focus({ preventScroll: true });
}
/** Each tab finds what it can by itself as it is shown: nobody has to press a second button to begin. */
function toAddTab(id) {
  room.add.tab = id;
  if (id === "strip" && shows.address === null && !shows.found) shows.address = "";      // straight to its one question
  renderLights();
  if (id === "home") lookInHome();
  if (id === "near" && !studio.found && !studio.adding && !studio.withPlugin) findLights();
}
async function lookInHome() {
  if (!studio.home?.linked || studio.homeKey || studio.homeBusy) return;
  const found = (await homeDo("finding", "GET", ""))?.found;
  if (found) studio.homeFound = found;
  renderLights();
}
function shutRoomAdd() {
  room.add = null;
  Object.assign(studio, { homeOpen: false, homeKey: false, adding: null, withPlugin: "", found: null, added: [], nearProblem: "", addProblem: "" });
  if (shows.address === "") shows.address = null;
  renderLights();
  if (room.addFrom?.isConnected) room.addFrom.focus({ preventScroll: true });
}
/** Shows and hides what is found as somebody types or picks a kind, without building the list again under them. */
function siftFound() {
  const box = $("#roomAdd"), find = room.add.find.trim().toLowerCase();
  let any = false;
  for (const row of box.querySelectorAll(".room-found")) {
    const fits = (room.add.kind === "all" || row.dataset.kind === room.add.kind) && (!find || row.dataset.name.includes(find));
    row.classList.toggle("hidden", !fits);
    any = any || fits;
  }
  for (const part of box.querySelectorAll(".room-found-area")) part.classList.toggle("hidden", !part.querySelector(".room-found:not(.hidden)"));
  for (const chip of box.querySelectorAll("[data-add-kind]")) { const on = chip.dataset.addKind === room.add.kind; chip.classList.toggle("on", on); chip.setAttribute("aria-pressed", String(on)); }
  box.querySelector(".room-found-none")?.classList.toggle("hidden", any || !box.querySelector(".room-found"));
}
async function addFound(f) {
  // Home Assistant doesn't say what this one is. A garage door or a gate must never end up in a look, so the person says.
  if (f.unsure && !await ask(`Is ${f.name} a blind or a curtain? Home Assistant doesn't say what it is. Add it only if it is one, never a garage door, a gate or a door.`, "Yes, add it")) return;
  const made = await homeDo(f.entity, "POST", "/add", { entity: f.entity, ...(f.unsure ? { sure: true } : {}) });
  if (made) { f.added = true; if (made.id) room.add.made[f.entity] = { id: made.id, air: !!f.air }; toast(`${f.name} is added${roomThere() ? `, in ${f.air ? "Blinds and air" : "Lights"}` : ""}`, "ok"); }
  renderLights();
}
async function unaddFound(f) {
  const made = room.add.made[f.entity];
  if (!made || !await lightsApi("DELETE", made.air ? `/api/air/${made.id}` : `/api/lights/${made.id}`)) return;
  delete room.add.made[f.entity];
  f.added = false;
  renderLights();
}
function homeTab() {
  if (!studio.home.linked || studio.homeKey) {
    const form = homeForm();
    form.querySelector("button.quiet").addEventListener("click", () => { if (!studio.home.linked) shutRoomAdd(); });
    return [form];
  }
  const found = studio.homeFound || [], busy = studio.homeBusy;
  const row = (f) => el("div", { class: "room-found", "data-entity": f.entity, "data-kind": foundKind(f), "data-name": f.name.toLowerCase() },
    roomPic(f.air ? f.kind : "lamp"), el("strong", {}, f.name), el("span", { class: "hint" }, `${f.unsure ? "Home Assistant doesn't say what this is" : HOME_CAN[f.kind]}${f.away ? ". Not reached by Home Assistant now" : ""}`),
    f.added ? el("span", { class: "room-added" }, "Added", room.add.made[f.entity] ? el("button", { class: "btn quiet", ...(busy ? { disabled: "" } : {}), "aria-label": `Undo adding ${f.name}`, onclick: () => unaddFound(f) }, "Undo") : null)
      : el("button", { class: "btn", ...(busy ? { disabled: "" } : {}), "aria-label": `Add ${f.name}`, onclick: () => addFound(f) }, busy === f.entity ? "Adding…" : "Add"));
  const areas = (list, title, note) => [...new Set(list.map((f) => f.area))].map((area) => el("section", { class: "room-found-area" }, el("h3", {}, title ? `${title}${area ? `, ${area}` : ""}` : area || "No room"),
    note ? el("p", { class: "hint" }, note) : null, el("div", { class: "room-found-box" }, list.filter((f) => f.area === area).map(row))));
  const search = el("input", { type: "search", class: "room-find", placeholder: "Find in Home Assistant", "aria-label": "Find in Home Assistant", autocomplete: "off", value: room.add.find, oninput: (e) => { room.add.find = e.target.value; siftFound(); } });
  return [el("p", { class: "hint" }, "Lights, blinds, fans, air conditioning and plugs from your Home Assistant. Only what you add can be used here, in your looks, or by an AI you've connected. The rest of your home is left alone."),
    studio.home.problem ? el("p", { class: "light-problem" }, studio.home.problem) : null,
    search,
    el("div", { class: "choices room-kinds", role: "group", "aria-label": "Show" }, ADD_KINDS.map(([id, words]) => el("button", { class: "btn toggle", "data-add-kind": id, "aria-pressed": "false", onclick: () => { room.add.kind = id; siftFound(); } }, words))),
    el("div", { class: "room-found-list", tabindex: "-1" },
      busy === "finding" && !found.length ? el("p", { class: "hint" }, "Looking…") : null,
      studio.homeFound && !found.length ? el("p", { class: "empty-note" }, "Home Assistant has no lights, plugs, blinds or fans") : null,
      ...areas(found.filter((f) => !f.plug)),
      ...areas(found.filter((f) => f.plug), "Plugs and switches", "For a lamp on a smart plug. All off, and your scenes, switch it off too, so never add one that a computer or a drive is on."),
      el("p", { class: "hint room-found-none hidden" }, "Nothing there fits. Try another word, or All.")),
    el("p", { class: "hint" }, "Garage doors, gates and locks are never listed. A blind that Home Assistant doesn't describe is listed, and you're asked what it is when you add it."),
    el("div", { class: "choices" }, el("button", { class: "btn quiet", ...(busy ? { disabled: "" } : {}), onclick: lookInHome }, "Look again"),
      el("button", { class: "btn quiet", onclick: () => { studio.homeKey = true; renderLights(); } }, "New access key"), el("button", { class: "btn quiet", onclick: async () => { await unlinkHome(); if (room.add) renderLights(); } }, "Disconnect"))];
}
// ---- Nearby: studio lights by Bluetooth, and what a plug-in controls
const signalWords = (rssi) => (typeof rssi !== "number" ? "" : rssi >= -60 ? "Strong signal" : rssi >= -75 ? "Good signal" : "Weak signal: bring it closer before you add it");
/** What a found light is, as far as it says: the number in its own menu, what it can do, and how well it is heard. */
const nearSays = (f) => [f.uid ? `BT UID ${f.uid}, as in the light's own menu` : "", f.kind ? HOME_CAN[f.kind] : "", signalWords(f.signal),
  f.joined ? "Adding it stopped part way. Press Add to finish" : ""].filter(Boolean).join(". ");      // joined: it has our keys already and wasn't set up
const nearName = (f) => (f.uid ? `${f.name} ${f.uid}` : f.name);
function nearTab() {
  const plugin = studio.plugins.find((p) => p.id === studio.withPlugin), step = studio.progress, f = studio.adding;
  if (plugin) return [kitForm(plugin, { title: `Add with ${plugin.name}`, yes: "Add light", done: () => { studio.withPlugin = ""; renderLights(); },
    save: (name, options) => kitApi("POST", "", { plugin: plugin.id, name, options }) })];
  if (step?.what === "adding") return [progressPart(step, "Joining can take up to a minute. Keep the light switched on and near this computer.")];
  if (f) return [el("form", { class: "light-form cam-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); addLight(e.target); } },
    el("h3", {}, `Add ${nearName(f)}`),
    nearSays(f) ? el("p", { class: "hint" }, nearSays(f)) : null,
    studio.addProblem ? el("p", { class: "light-problem", role: "alert" }, studio.addProblem) : null,
    el("label", {}, "Name", el("input", { name: "light", maxlength: 40, required: "", placeholder: "e.g. Key, Back", value: f.as || "" })),
    f.kind ? null : kindChoice("white"),      // one that says what it can do isn't asked about
    el("div", { class: "form-actions" }, el("button", { class: "btn quiet", type: "button", onclick: () => { Object.assign(studio, { adding: null, addProblem: "" }); renderLights(); } }, "Back"),
      el("button", { class: "btn primary", type: "submit", ...(studio.doing ? { disabled: "" } : {}) }, studio.addProblem ? "Try again" : "Add light")))];
  const found = studio.found || [], looking = studio.looking || studio.doing === "finding";
  const twins = found.some((a) => !a.uid && found.some((b) => b !== a && !b.uid && b.name === a.name));
  const row = (x) => el("div", { class: `room-near${x.free ? "" : " taken"}`, "data-key": x.key }, roomPic("lamp"),
    el("div", { class: "room-near-says" }, el("strong", {}, nearName(x)), el("span", { class: "hint" }, x.free ? nearSays(x) || "Ready to add"
      : "Belongs to its own app. To free it, close that app and reset the light's Bluetooth: SmallRig, hold RESET for 5 seconds. Aputure, MENU, BT Setting, BT Reset. Then look again.")),
    x.free ? el("button", { class: "btn", "aria-label": `Add ${nearName(x)}`, onclick: () => { Object.assign(studio, { adding: x, addProblem: "" }); renderLights(); $("#roomAdd [name=light]")?.focus(); } }, "Add") : null);
  return [el("p", { class: "hint" }, "Studio lights near this computer, by Bluetooth: SmallRig lights that work with SmallGoGo, and Aputure lights that work with Sidus Link. "
      + "A light works with one app at a time, so remove it from that app first. You can go back at any time: remove it here first."),
    ...studio.added.map((a) => el("p", { class: "room-near-done", role: "status" }, el("span", { "aria-hidden": "true" }, "✓"),
      `${a.name} is added, as ${HOME_CAN[studio.lights.find((l) => l.id === a.id)?.kind || a.kind].toLowerCase()}. It is in your list now.`)),
    looking ? progressPart(step?.what === "finding" ? step : { what: "finding", step: 1, of: 1, words: "Looking for lights nearby", lasts: 6 }) : null,
    studio.nearProblem ? el("p", { class: "light-problem", role: "alert" }, studio.nearProblem) : null,
    !looking && studio.found && !found.length ? el("p", { class: "empty-note" }, studio.added.length ? "No more lights found." : "No lights found. Switch the light on, bring it close, and close SmallGoGo or Sidus Link on your phone. Then look again.") : null,
    found.length ? el("div", { class: "room-found-box" }, found.map(row)) : null,
    twins ? el("p", { class: "hint" }, "Two with the same name? Switch one of them off and look again, so you know which is which.") : null,
    el("div", { class: "choices" }, el("button", { class: "btn quiet", ...(looking || studio.doing ? { disabled: "" } : {}), onclick: findLights }, "Look again"),
      studio.plugins.map((p) => el("button", { class: "btn quiet", onclick: () => { studio.withPlugin = p.id; renderLights(); $("#roomAdd input")?.focus(); } }, `Add with ${p.name}`)))];
}
function renderRoomAdd() {
  const box = $("#roomAdd"), add = room.add;
  box.classList.toggle("hidden", !add);
  $("#lightSheet").classList.toggle("adding", !!add);
  if (!add) { fill(box, [], () => []); return; }
  const tabs = [studio.home ? ["home", "Home Assistant"] : null, ["near", "Nearby"], ["strip", "LED strip"]].filter(Boolean);
  // The sheet is built again when a device is added or found. It stays where it was scrolled to, with the same button under the
  // finger, and only slides in when it opens.
  const was = box.querySelector(".room-add-body"), at = was?.classList.contains(`tab-${add.tab}`) ? was.scrollTop : 0, focus = document.activeElement;
  // While a device is being added its buttons are off, so the place is remembered until one of them can take the keyboard again.
  const held = box.contains(focus) && focus !== box ? { entity: focus.closest("[data-entity]")?.dataset.entity, tab: focus.dataset.addTab, words: focus.getAttribute("aria-label") || focus.textContent }
    : focus === box || focus === document.body ? add.held : null;
  fill(box, [add.tab, Object.keys(add.made), studio.home, studio.homeKey, studio.homeFound, studio.homeBusy, studio.found, studio.adding?.key, studio.withPlugin, studio.plugins, studio.doing, studio.looking, studio.nearProblem, studio.addProblem, studio.added, studio.progress?.step, shows.address, shows.found, studio.lights.map((l) => l.kind)], () => [
    el("div", { class: "room-add-head" }, el("h2", { id: "roomAddTitle" }, "Add a device"), el("button", { class: "btn quiet square", "aria-label": "Close", onclick: shutRoomAdd }, el("span", { "aria-hidden": "true" }, "×"))),
    el("div", { class: "room-tabs", role: "group", "aria-label": "Add from" }, tabs.map(([id, words]) => el("button", { class: `btn toggle${add.tab === id ? " on" : ""}`, "aria-pressed": String(add.tab === id), "data-add-tab": id,
      onclick: () => toAddTab(id) }, words))),
    el("div", { class: `room-add-body tab-${add.tab}` }, ...(add.tab === "home" ? homeTab() : add.tab === "strip" ? [el("p", { class: "hint" }, "An LED strip on a WLED controller, on your Wi-Fi."), stripAddPart()]
      : nearTab()).flat(3).filter(Boolean)),
    el("div", { class: "room-add-foot" }, el("button", { class: "btn primary", onclick: shutRoomAdd }, "Done"))].map((part, i, all) => (i ? null : el("div", { class: `room-add-panel${add.opens ? " opens" : ""}` }, all))).filter(Boolean));
  add.opens = false;
  if (add.tab === "home" && box.querySelector(".room-found")) siftFound();
  const body = box.querySelector(".room-add-body");
  if (body && body !== was && at) body.scrollTop = at;
  add.held = null;
  if (held && !box.contains(document.activeElement) || held && document.activeElement === box) {
    const row = held.entity && box.querySelector(`[data-entity="${CSS.escape(held.entity)}"]`);
    const to = row?.querySelector("button:not([disabled])") || (held.tab && box.querySelector(`[data-add-tab="${CSS.escape(held.tab)}"]`))
      || [...box.querySelectorAll("button:not([disabled])")].find((b) => (b.getAttribute("aria-label") || b.textContent) === held.words);
    if (!to) add.held = held;
    (to || box).focus({ preventScroll: true });
  }
}
document.getElementById("roomAdd").addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("#roomMenu")) { e.stopPropagation(); shutRoomAdd(); return; }
  if (e.key !== "Tab") return;      // the sheet keeps the keyboard while it is open
  const all = [...e.currentTarget.querySelectorAll("button:not([disabled]), input, select, a[href]")].filter((x) => x.offsetParent), first = all[0], last = all.at(-1);
  if (e.shiftKey && (document.activeElement === first || document.activeElement === e.currentTarget)) { e.preventDefault(); last?.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
});
document.getElementById("roomAdd").addEventListener("click", (e) => { if (e.target.id === "roomAdd") shutRoomAdd(); });      // beside the sheet
