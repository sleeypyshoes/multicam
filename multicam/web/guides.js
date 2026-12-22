// Guides: lines over the preview, chosen per camera and the same on every screen (the server keeps them); one screen can
// hide them for itself. Nothing here changes the picture's size or place, the stream or the recording. Lines are drawn
// the way up you see the picture, so they follow Rotate.
"use strict";

const GUIDE_RATIOS = [["16:9", 16 / 9], ["9:16", 9 / 16], ["4:5", 4 / 5], ["1:1", 1], ["4:3", 4 / 3], ["1.85:1", 1.85], ["2.39:1", 2.39]];
const GUIDE_COLOURS = [["White", "--gg-text"], ["Yellow", "--gg-focus"], ["Green", "--gg-ok"], ["Orange", "--gg-warn"], ["Accent", "--gg-accent-text"]];
const GUIDE_WIDTHS = [["Thin", 1], ["Medium", 2], ["Thick", 3.5]];
const NO_GUIDES = { on: false, thirds: false, centre: false, action: false, title: false, frames: [], own: [], shade: 50,
  lines: [], colour: "White", width: "Thin" };
const guideStore = new Map();   // camId -> as the server has them, or as chosen here and still on their way there
const guidesOf = (id) => ({ ...NO_GUIDES, ...guideStore.get(id) });
const guidesShow = (id) => !tools.hideGuides && guidesOf(id).on && anyGuide(guidesOf(id));
const anyGuide = (g) => g.thirds || g.centre || g.action || g.title || g.frames.length > 0 || g.lines.length > 0;
const ratioOf = (name) => GUIDE_RATIOS.find(([n]) => n === name)?.[1] || (([w, h]) => w / h)(name.split(":").map(Number));
const GUIDES_SEND_MS = 200;     // a slider being dragged is sent now and then, not at every step
const guidesSending = new Map();   // camId -> { timer, asks }
function setGuides(id, change) {
  guideStore.set(id, { ...guidesOf(id), ...change });
  players.get(id)?.redraw();
  const sending = guidesSending.get(id) || { asks: 0 };
  guidesSending.set(id, sending);
  sending.timer ??= setTimeout(async () => {
    sending.timer = null;
    sending.asks++;
    const cam = () => state.cameras.find((c) => c.id === id);
    try {
      const { guides } = await api("POST", `/api/cameras/${id}/guides`, { guides: guidesOf(id) });
      if (cam()) cam().guides = guides;   // the answer may be here before the message to every screen
    } catch (e) { toast(e.message, "error"); }
    if (--sending.asks || sending.timer) return;
    guidesSending.delete(id);
    if (cam()) takeGuides(cam());   // what the server has: also when it refused
  }, GUIDES_SEND_MS);
}
// From the server. Not while something chosen here is on its way: that would jump back for a moment
function takeGuides(cam) {
  if (guidesSending.has(cam.id) || JSON.stringify(guideStore.get(cam.id) ?? null) === JSON.stringify(cam.guides ?? null)) return;
  if (cam.guides) guideStore.set(cam.id, cam.guides); else guideStore.delete(cam.id);
  players.get(cam.id)?.redraw();
  if (guidePanel.id === cam.id && !$("#guideSheet").classList.contains("hidden") && !document.activeElement?.closest("#guideRows input")) renderGuides();
}
// The first guides of a camera: what this screen had before v0.15, when every screen had its own, or else thirds
function firstGuides() {
  if (!tools.guides) return { on: true, thirds: true };
  const frame = { "2.39": "2.39:1", "1.85": "1.85:1" }[tools.frame] || tools.frame;
  const old = { on: true, thirds: !!tools.thirds, centre: !!tools.centre, action: !!tools.safe, frames: GUIDE_RATIOS.some(([n]) => n === frame) ? [frame] : [] };
  return anyGuide({ ...NO_GUIDES, ...old }) ? old : { on: true, thirds: true };
}

function drawCamGuides(view, w, h, scale) {
  const g = guidesOf(view.camId), { ctx } = view;
  if (!guidesShow(view.camId)) return;
  const css = getComputedStyle(view.canvas), colour = (name) => css.getPropertyValue(name).trim();
  const frames = g.frames.map((name) => {
    const r = ratioOf(name), fw = Math.min(w, h * r), fh = fw / r;
    return { name, x: (w - fw) / 2, y: (h - fh) / 2, w: fw, h: fh };
  });
  const width = (GUIDE_WIDTHS.find(([n]) => n === g.width)?.[1] || 1) * scale;
  ctx.save();
  if (frames.length && g.shade) {   // only what is outside every frame
    ctx.save();
    for (const f of frames) {
      const out = new Path2D();
      out.rect(0, 0, w, h); out.rect(f.x, f.y, f.w, f.h);
      ctx.clip(out, "evenodd");
    }
    ctx.globalAlpha = g.shade / 100;
    ctx.fillStyle = colour("--gg-picture");
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
  }
  const lines = new Path2D(), fine = new Path2D();
  const line = (p, x1, y1, x2, y2) => { p.moveTo(x1, y1); p.lineTo(x2, y2); };
  const edge = width / 2;   // a line along the picture's edge stays whole
  for (const f of frames) lines.rect(Math.max(f.x, edge), Math.max(f.y, edge), Math.min(f.w, w - width), Math.min(f.h, h - width));
  // One frame: the other guides belong to it. None or several: to the whole picture.
  const { x, y, w: fw, h: fh } = frames.length === 1 ? frames[0] : { x: 0, y: 0, w, h };
  if (g.thirds) for (const t of [1 / 3, 2 / 3]) {
    line(fine, x + fw * t, y, x + fw * t, y + fh);
    line(fine, x, y + fh * t, x + fw, y + fh * t);
  }
  if (g.centre) {
    const s = Math.min(fw, fh) * 0.06, cx = x + fw / 2, cy = y + fh / 2;
    line(lines, cx - s, cy, cx + s, cy); line(lines, cx, cy - s, cx, cy + s);
  }
  for (const [on, part] of [[g.action, 0.9], [g.title, 0.8]]) if (on)
    fine.rect(x + fw * (1 - part) / 2, y + fh * (1 - part) / 2, fw * part, fh * part);
  for (const l of g.lines) l.dir === "h" ? line(lines, x, y + fh * l.at / 100, x + fw, y + fh * l.at / 100)
    : line(lines, x + fw * l.at / 100, y, x + fw * l.at / 100, y + fh);
  for (const p of [fine, lines]) {   // a dark edge under each line, so it shows on any picture
    ctx.globalAlpha = 0.55; ctx.strokeStyle = colour("--gg-picture"); ctx.lineWidth = width + 2 * scale; ctx.stroke(p);
  }
  ctx.strokeStyle = colour(GUIDE_COLOURS.find(([n]) => n === g.colour)?.[1] || "--gg-text");
  ctx.lineWidth = width;
  ctx.globalAlpha = 0.7; ctx.stroke(fine);
  ctx.globalAlpha = 1; ctx.stroke(lines);
  if (frames.length > 1) {   // which is which
    const size = Math.max(10 * scale, Math.min(w, h) * 0.035);
    ctx.font = `600 ${size}px ${colour("--gg-font") || "sans-serif"}`;
    ctx.textBaseline = "bottom"; ctx.lineJoin = "round";
    for (const f of frames) {
      const at = [f.x + size * 0.5, f.y + f.h - size * 0.4];
      ctx.strokeStyle = colour("--gg-picture"); ctx.lineWidth = 3 * scale; ctx.strokeText(f.name, ...at);
      ctx.fillStyle = colour(GUIDE_COLOURS.find(([n]) => n === g.colour)?.[1] || "--gg-text"); ctx.fillText(f.name, ...at);
    }
  }
  ctx.restore();
}

// ---------------------------------------------------------------- the panel
const guidePanel = { id: null, dir: "h" };

function openGuides(id = state.focusId || state.toolCam || state.cameras[0]?.id) {
  if (!id) return;
  guidePanel.id = id;
  const g = guidesOf(id);
  if (!g.on) setGuides(id, anyGuide(g) ? { on: true } : firstGuides());
  $("#guideSheet").classList.remove("hidden");
  renderGuides();
}
function closeGuides() {
  $("#guideSheet").classList.add("hidden");
  detachView($("#guideImg"));
  if (state.focusId) renderToolButtons();
  if (!$("#toolSheet").classList.contains("hidden")) renderTools();
}

function hideGuides() { tools.hideGuides = !tools.hideGuides; saveTools(); }

function renderGuides() {
  const id = guidePanel.id, cam = state.cameras.find((c) => c.id === id), g = guidesOf(id);
  if (!cam) return closeGuides();
  const set = (change) => () => { setGuides(id, { on: true, ...change }); renderGuides(); };
  const flip = (key, label) => [label, g[key], set({ [key]: !g[key] })];
  const number = (attrs) => el("input", { type: "number", class: "guide-number", ...attrs });
  attachView($("#guideImg"), id);
  $("#guideCams").replaceChildren(...(state.cameras.length > 1 ? state.cameras.map((c) => el("button",
    { class: "btn toggle" + (c.id === id ? " on" : ""), onclick: () => { guidePanel.id = c.id; renderGuides(); } }, c.name)) : []));
  const chosen = $("#guideCams .on"), strip = $("#guideCams");   // a phone's strip scrolls sideways
  if (chosen) strip.scrollLeft = chosen.offsetLeft - strip.offsetLeft - (strip.clientWidth - chosen.offsetWidth) / 2;

  const w = number({ min: 0.1, step: "any", placeholder: "W", "aria-label": "Width" });
  const h = number({ min: 0.1, step: "any", placeholder: "H", "aria-label": "Height" });
  const addRatio = () => {
    const g = guidesOf(id);   // another screen may have changed them while this was being typed
    const [a, b] = [Number(w.value), Number(h.value)], r = a / b, name = `${a}:${b}`;
    if (!(r >= 0.2 && r <= 5)) return toast("Enter a width and height, such as 5 and 4", "error");
    const known = GUIDE_RATIOS.some(([n]) => n === name) || g.own.includes(name);
    set({ own: known ? g.own : [...g.own, name], frames: [...new Set([...g.frames, name])] })();
  };
  const at = number({ min: 0, max: 100, step: "any", placeholder: "%", "aria-label": "Place in %" });
  const addLine = () => {
    const g = guidesOf(id);
    const v = Number(at.value);
    if (at.value === "" || !(v >= 0 && v <= 100)) return toast("Enter a place from 0 to 100%", "error");
    if (g.lines.some((l) => l.dir === guidePanel.dir && l.at === v)) return;
    set({ lines: [...g.lines, { dir: guidePanel.dir, at: v }] })();
  };
  const plain = (text, onclick, more = {}) => el("button", { class: "btn", onclick, ...more }, text);
  const row = (label, items, hint) => el("div", { class: "tool-row" }, el("b", {}, label),
    el("div", { class: "choices" }, items), hint ? el("span", { class: "hint" }, hint) : null);

  const shade = el("input", { type: "range", min: 0, max: 100, step: 5, value: g.shade, "aria-label": "Shading outside the frame" });
  const shown = el("output", {}, g.shade ? `${g.shade}%` : "Off");
  shade.oninput = () => { setGuides(id, { shade: Number(shade.value) }); shown.textContent = Number(shade.value) ? `${shade.value}%` : "Off"; };
  shade.disabled = !g.frames.length;

  const names = [...GUIDE_RATIOS.map(([n]) => n), ...g.own];
  $("#guideRows").replaceChildren(
    row("Guides", [
      el("button", { class: "btn toggle" + (g.on ? " on" : ""), onclick: () => { setGuides(id, { on: !g.on }); renderGuides(); } }, "On"),
      state.cameras.length > 1 ? plain("Apply to all cameras", async () => {
        try { await api("POST", "/api/guides", { guides: guidesOf(id) }); toast("These guides are on every camera", "ok"); } catch (e) { toast(e.message, "error"); }
      }) : null,
      plain("Clear", () => { setGuides(id, { ...NO_GUIDES, on: true }); renderGuides(); })].filter(Boolean),
    "The same on every screen. Only on the preview, never in the recording"),
    optionRow("This screen", [["Hide guides", !!tools.hideGuides, () => { hideGuides(); renderGuides(); }]],
      tools.hideGuides ? "Hidden on this screen, still on the others" : "For a screen that should stay free of lines, such as the one the presenter sees"),
    optionRow("Lines", [flip("thirds", "Thirds"), flip("centre", "Centre cross")]),
    optionRow("Safe areas", [flip("action", "Action 90%"), flip("title", "Title 80%")]),
    optionRow("Frame lines", names.map((n) => [n, g.frames.includes(n),
      set({ frames: g.frames.includes(n) ? g.frames.filter((x) => x !== n) : [...g.frames, n] })]),
    "Choose one or more. With one, the other guides move inside it."),
    row("Own frame", [w, el("span", { class: "guide-colon" }, ":"), h, plain("Add", addRatio),
      ...g.own.map((n) => plain(`Remove ${n}`, set({ own: g.own.filter((x) => x !== n), frames: g.frames.filter((x) => x !== n) })))]),
    row("Shade outside", [shade, shown]),
    row("Own lines", [
      ...[["h", "Across"], ["v", "Down"]].map(([d, label]) => el("button", { class: "btn toggle" + (guidePanel.dir === d ? " on" : ""),
        onclick: () => { guidePanel.dir = d; renderGuides(); } }, label)),
      at, plain("Add", addLine),
      ...g.lines.map((l) => plain(`${l.dir === "h" ? "Across" : "Down"} ${l.at}% ×`, set({ lines: g.lines.filter((x) => x !== l) }),
        { "aria-label": `Remove the line at ${l.at}%` }))],
    guidePanel.dir === "h" ? "Measured from the top" : "Measured from the left"),
    row("Colour", GUIDE_COLOURS.map(([n, name]) => el("button", { class: "btn toggle guide-colour" + (g.colour === n ? " on" : ""), onclick: set({ colour: n }) },
      el("i", { class: "gg-on-picture", style: `--swatch: var(${name})` }), n))),
    optionRow("Thickness", GUIDE_WIDTHS.map(([n]) => [n, g.width === n, set({ width: n })])));
}
document.addEventListener("DOMContentLoaded", () => {
  $("#guideClose").onclick = closeGuides;
  $("#guideSheet").onclick = (e) => { if (e.target.id === "guideSheet") closeGuides(); };
});
