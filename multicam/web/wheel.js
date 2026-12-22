// The focus wheel: focus by hand from the focus shortcut under a picture (a slim bar over the camera's strip,
// so the picture stays in view), or from the camera's Focus settings.
//
// Two kinds, by what the camera offers:
//  position  the camera knows where its focus is (A7 IV): a ruler you drag under a fixed needle, in metres
//            when the lens gives its distances, else in percent
//  drive     the camera only takes steps nearer or further (A7 III): push the knob and hold it. The further
//            you push, the bigger the steps; it springs back and stops when you let go
// Moving either one while the camera is on autofocus switches it to manual focus first. The wheel keeps its
// own elements for as long as its panel exists, so nothing is replaced under a finger halfway a drag.
const WHEEL_PX = 2400;          // length of the whole ruler, near to far
const WHEEL_GRAB = 4;           // px before a touch counts as moving the wheel, so a tap changes nothing
const WHEEL_SETTLE_MS = 1500;   // keep showing what was asked this long; the lens takes a moment to get there
const DRIVE_GAP_MS = 120;       // at least this long between two steps
const NICE_METRES = [0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.8, 1, 1.2, 1.5, 2, 3, 5, 7, 10, 20, 50];
const lastAf = {};              // camera -> the autofocus mode it was on, to go back to

// Cameras give a very large distance for infinity (the A7 IV: 655 m)
const metresText = (m) => (m === null || m >= 200 ? "∞" : `${m < 10 ? Number(m.toFixed(m < 1 ? 2 : 1)) : Math.round(m)} m`);

// Position to metres along the lens's table; null is infinity. Between two points, by 1/distance, as lenses go.
function metresAt(scale, pos) {
  const inv = (m) => (m === null ? 0 : 1 / m);
  if (pos <= scale[0][0]) return scale[0][1];
  for (let i = 1; i < scale.length; i++) {
    const [p0, m0] = scale[i - 1], [p1, m1] = scale[i];
    if (pos > p1) continue;
    const v = inv(m0) + (inv(m1) - inv(m0)) * (p1 === p0 ? 1 : (pos - p0) / (p1 - p0));
    return v < 0.005 ? null : 1 / v;
  }
  return scale[scale.length - 1][1];
}

// Some cameras count from far to near (the A7 IV does). The ruler always has near on the left.
const farFirst = (scale) => !!scale && (scale[0][1] ?? Infinity) > (scale[scale.length - 1][1] ?? Infinity);

const wheelText = ({ scale, min, max }, pos) => (scale ? metresText(metresAt(scale, pos)) : `${Math.round((pos - min) / (max - min) * 100)}%`);

// What the wheel can do on this camera now, or null if it has none
function wheelOf(cam) {
  if (!cam) return null;
  const mode = extraOf(cam, "focus_mode"), pos = extraOf(cam, "focus_position"), nudge = extraOf(cam, "focus_nudge");
  const manual = !!mode && isManualFocus(mode.value), changes = !!mode && !mode.readonly;
  if (changes && !manual && mode.value) lastAf[cam.id] = mode.value;
  const autos = changes ? (mode.options || []).filter((o) => /^(AF|Auto|Single|Continuous)/i.test(focusShort(o))) : [];
  const back = manual ? autos.find((o) => o === lastAf[cam.id]) || autos.find((o) => focusShort(o) === "AF-C") || autos[0] || null : null;
  const toManual = manual ? null : changes ? (mode.options || []).find(isManualFocus) || null : null;
  const base = { manual, back, mode: mode ? focusShort(mode.value) : null };
  const off = !cam.state.connected ? "Not connected" : cam.held ? HELD : null;
  if (pos?.type === "range" && pos.max > pos.min) {
    return { ...base, kind: "position", min: pos.min, max: pos.max, value: Number(pos.value) || pos.min,
      scale: pos.scale?.length > 1 ? pos.scale : null, lock: off || (pos.readonly ? pos.hint : null) };
  }
  if (nudge?.options?.length) {
    const stuck = nudge.readonly && !toManual ? nudge.hint : !manual && mode && !toManual ? "The camera won't switch to manual focus right now" : null;
    return { ...base, kind: "drive", steps: nudge.options, toManual, lock: off || stuck };
  }
  return null;
}

async function backToAutofocus(camId) {
  const cam = state.cameras.find((c) => c.id === camId), w = wheelOf(cam);
  if (cam?.held) return heldToast(cam);
  if (w?.back) await applySetting(camId, "focus_mode", w.back);
}

class FocusWheel {
  constructor(slim = false) {
    this.slim = slim;      // only the track: the bar around it shows the rest
    this.camId = null;
    this.drag = null;      // { id, x, from, moved }
    this.want = null;      // the position asked for, shown until the camera has had time to get there
    this.push = 0;         // drive: how far the knob is pushed, -1 (near) .. 1 (far)
    this.name = el("b", {});
    this.about = el("span", { class: "fw-about" });
    this.auto = el("button", { class: "btn fw-back", "data-key": "wheel-back", onclick: () => backToAutofocus(this.camId) });
    this.tape = el("div", { class: "fw-tape" });
    this.knob = el("div", { class: "fw-knob" });
    this.track = el("div", { class: "fw-track gg-on-picture", role: "slider", tabindex: "0", "data-key": "wheel" },
      this.tape, this.knob, el("div", { class: "fw-needle" }));
    this.box = slim ? el("div", { class: "focus-wheel slim hidden" }, this.track) : el("div", { class: "focus-wheel hidden" },
      el("div", { class: "fw-head" }, el("div", { class: "fw-text" }, this.name, this.about), this.auto),
      this.track,
      el("div", { class: "fw-ends" }, el("span", {}, "Near"), el("span", {}, "Far")));
    const t = this.track;
    t.addEventListener("pointerdown", (e) => this.down(e));
    t.addEventListener("pointermove", (e) => this.moved(e));
    for (const end of ["pointerup", "pointercancel", "lostpointercapture"]) t.addEventListener(end, (e) => this.up(e));
    t.addEventListener("keydown", (e) => {
      const way = { ArrowLeft: -1, ArrowRight: 1, ArrowDown: -1, ArrowUp: 1 }[e.key];
      if (way) { e.preventDefault(); e.stopPropagation(); this.step(way, e.shiftKey); }
    });
    addEventListener("blur", () => this.stop());
    document.addEventListener("visibilitychange", () => { if (document.hidden) this.stop(); });
  }

  get cam() { return state.cameras.find((c) => c.id === this.camId); }

  // Called whenever the camera's state or the panel changes. null: nothing to show.
  update(camId) {
    if (camId !== this.camId) { this.stop(); this.want = null; this.camId = camId; }
    const w = this.w = wheelOf(this.cam);
    this.box.classList.toggle("hidden", !w);
    if (!w) return this.stop();
    if (w.lock) this.stop();
    this.box.classList.toggle("locked", !!w.lock);
    this.box.classList.toggle("manual", w.manual);
    this.box.classList.toggle("drive", w.kind === "drive");
    this.track.setAttribute("aria-disabled", w.lock ? "true" : "false");
    this.auto.classList.toggle("off", !w.back || !!w.lock && this.cam.held);
    setText(this.auto, `Back to ${focusShort(w.back || lastAf[camId] || "AF-C")}`);
    this.auto.disabled = !w.back || !this.cam.state.connected;
    this.paint();
  }

  at() { return this.want ?? this.w.value; }

  label(pos) { return wheelText(this.w, pos); }

  // How far along the ruler a position is, 0 (left, near) .. 1; and which way positions count along it
  along(pos) { const p = (pos - this.w.min) / (this.w.max - this.w.min); return farFirst(this.w.scale) ? 1 - p : p; }
  get way() { return farFirst(this.w.scale) ? -1 : 1; }

  paint() {
    const w = this.w;
    if (!w) return;
    const lens = this.cam.state.lens;
    if (w.kind === "position") {
      const at = this.at(), part = this.along(at);
      const key = JSON.stringify([w.min, w.max, w.scale]);
      if (this.tape._key !== key) { this.tape._key = key; this.tape.replaceChildren(...this.ticks()); }
      this.tape.style.transform = `translateX(${(-part * WHEEL_PX).toFixed(1)}px)`;
      setText(this.name, `${w.manual ? "MF" : w.mode || "Focus"} · ${this.label(at)}`);
      this.track.setAttribute("aria-valuemin", w.min);
      this.track.setAttribute("aria-valuemax", w.max);
      this.track.setAttribute("aria-valuenow", Math.round(at));
      this.track.setAttribute("aria-valuetext", this.label(at));
    } else {
      this.tape._key = null;
      this.tape.replaceChildren();
      setText(this.name, `${w.manual ? "MF" : w.mode || "Focus"} · ${this.push ? (this.push < 0 ? "moving nearer" : "moving further") : "push and hold"}`);
      this.track.setAttribute("aria-valuemin", -100);
      this.track.setAttribute("aria-valuemax", 100);
      this.track.setAttribute("aria-valuenow", Math.round(this.push * 100));
      this.track.setAttribute("aria-valuetext", this.push ? (this.push < 0 ? "Nearer" : "Further") : "Still");
    }
    this.track.setAttribute("aria-label", w.kind === "drive" ? "Move the focus nearer or further" : "Focus distance");
    this.knob.style.left = `${50 + this.push * 42}%`;
    setText(this.about, this.error || w.lock || (w.manual ? `Autofocus is off${lens ? ` · ${lens}` : ""}` : "Moving this switches to manual focus"));
    this.box.classList.toggle("error", !!this.error);
    this.onpaint?.();
  }

  // Marks on the ruler: round distances if the lens gives them, else every ten percent
  ticks() {
    const { scale } = this.w, marks = [];
    if (scale) {
      const far = scale[farFirst(scale) ? 0 : scale.length - 1], near = scale[farFirst(scale) ? scale.length - 1 : 0];
      // The two ends first, then what fits between them
      const wanted = [near, far, ...NICE_METRES.map((m) => [this.positionOf(m), m])].filter(([p]) => p !== null);
      for (const [p, m] of wanted) {
        const x = this.along(p) * WHEEL_PX;
        if (marks.every(([other]) => Math.abs(other - x) >= 58)) marks.push([x, metresText(m)]);
      }
    } else for (let i = 0; i <= 10; i++) marks.push([i * WHEEL_PX / 10, `${i * 10}%`]);
    return marks.map(([x, text]) => el("span", { style: `left:${x.toFixed(1)}px` }, text));
  }

  positionOf(m) {
    const { scale } = this.w, inv = (v) => (v === null ? 0 : 1 / v), v = inv(m);
    if (m === null) return null;
    for (let i = 1; i < scale.length; i++) {
      const a = inv(scale[i - 1][1]), b = inv(scale[i][1]);
      if (a !== b && v <= Math.max(a, b) && v >= Math.min(a, b)) return scale[i - 1][0] + (scale[i][0] - scale[i - 1][0]) * (a - v) / (a - b);
    }
    return null;
  }

  // ----- a finger, the mouse, arrow keys or a controller
  refuse() {
    if (!this.w?.lock) return false;
    if (this.cam?.held) heldToast(this.cam); else toast(`${this.cam?.name || "Camera"}: ${this.w.lock}`, "warning");
    return true;
  }

  down(e) {
    if (e.button > 0 || !this.w || this.refuse()) return;
    this.error = null;
    this.drag = { id: e.pointerId, x: e.clientX, from: this.w.kind === "position" ? this.at() : 0, moved: false };
    this.track.setPointerCapture(e.pointerId);
  }

  moved(e) {
    const d = this.drag;
    if (!d || e.pointerId !== d.id) return;
    const dx = e.clientX - d.x;
    if (!d.moved && Math.abs(dx) < WHEEL_GRAB) return;
    if (!d.moved) { d.moved = true; this.box.classList.add("moving"); }
    if (this.w.kind === "position") this.ask(d.from - this.way * dx / WHEEL_PX * (this.w.max - this.w.min));   // the ruler follows the finger
    else this.drive(dx / (this.track.clientWidth * .42));
  }

  up(e) {
    if (!this.drag || e.pointerId !== this.drag.id) return;
    this.stop();
  }

  stop() {
    this.drag = null;
    this.box.classList.remove("moving");
    if (this.push) { this.push = 0; this.paint(); }
  }

  // One small step (shift: a bigger one), from the arrow keys or a controller's left and right
  step(way, big = false) {
    if (!this.w || this.refuse()) return;
    this.error = null;
    if (this.w.kind === "position") this.ask(this.at() + this.way * way * (this.w.max - this.w.min) * (big ? .02 : .004));
    else if (!this.running) this.run(() => way * (big ? .6 : .1), 1);
  }

  // ----- position: send the newest place asked for, one at a time
  ask(pos) {
    this.want = Math.round(Math.min(this.w.max, Math.max(this.w.min, pos)));
    clearTimeout(this.settling);
    this.paint();
    if (!this.sending) this.send();
  }

  async send() {
    const camId = this.camId;
    this.sending = true;
    let sent = null;
    while (this.want !== null && this.want !== sent && camId === this.camId) {
      sent = this.want;
      if (!(await this.post(camId, "focus_position", String(sent)))) { this.want = null; this.stop(); break; }
    }
    this.sending = false;
    if (camId !== this.camId) { if (this.want !== null) this.send(); return; }
    clearTimeout(this.settling);
    this.settling = setTimeout(() => { if (!this.drag) { this.want = null; this.paint(); } }, WHEEL_SETTLE_MS);
    this.paint();
  }

  // ----- drive: keep stepping while the knob is pushed
  drive(push) {
    this.push = Math.max(-1, Math.min(1, push));
    this.paint();
    if (!this.running) this.run(() => this.push);
  }

  async run(pushed, times = Infinity) {
    const camId = this.camId;
    this.running = true;
    try {
      if (!this.w.manual && this.w.toManual && !(await this.post(camId, "focus_mode", this.w.toManual))) return this.stop();
      for (let i = 0; i < times && pushed() && camId === this.camId && this.w && !this.w.lock; i++) {
        const p = pushed(), size = Math.abs(p) < .4 ? 1 : Math.abs(p) < .8 ? 3 : 7;
        const step = `${p < 0 ? "Near" : "Far"} ${size}`, began = performance.now();
        if (!(await this.post(camId, "focus_nudge", this.w.steps.includes(step) ? step : this.w.steps.find((s) => s.startsWith(p < 0 ? "Near" : "Far"))))) return this.stop();
        await new Promise((r) => setTimeout(r, Math.max(0, DRIVE_GAP_MS - (performance.now() - began))));
      }
    } finally { this.running = false; }
  }

  async post(camId, key, value) {
    try {
      const r = await api("POST", `/api/cameras/${camId}/setting`, { key, value });
      const i = state.cameras.findIndex((c) => c.id === camId);
      if (i >= 0 && r.camera) state.cameras[i] = r.camera;
      refreshCam(camId);
      return true;
    } catch (e) {
      if (this.slim) toast(`${this.cam?.name || "Camera"}: ${e.message}`, "error");
      else if (camId === this.camId) { this.error = e.message; this.paint(); }
      return false;
    }
  }
}

// ---------------------------------------------------------------- the focus bar
// Under a picture the wheel lies over the camera's own strip and takes exactly its place: the picture stays in
// view and nothing on the page moves. It stays until it's closed, so the focus can be pulled while filming.
const focusBar = { on: null, wheel: null };   // on: { camId, pane, zoom }

function openFocusBar(camId, pane) {
  closeQuick();
  const strip = document.querySelector(stripOf({ camId, pane }));
  // A small card has no room for a ruler; the camera's settings have the wheel beside a large picture
  if (!strip || strip.offsetWidth < 340) return openFocusSettings(camId);
  if (focusBar.on) closeFocusBar();
  focusBar.on = { camId, pane, zoom: false };
  $("#focusBar").classList.remove("hidden");
  $("#fbWheel").append(focusBar.wheel.box);
  renderFocusBar();
  refreshCam(camId);
  focusBar.wheel.track.focus({ preventScroll: true });
}

function closeFocusBar(returnFocus = false) {
  const was = focusBar.on;
  if (!was) return;
  focusBar.on = null;
  focusBar.wheel.update(null);
  $("#focusBar").classList.add("hidden");
  for (const e of document.querySelectorAll(".punched")) e.classList.remove("punched");
  refreshCam(was.camId);
  if (returnFocus) document.querySelector(`${stripOf(was)} [data-key="focus_mode"]`)?.focus({ preventScroll: true });
}

function openFocusSettings(camId) {
  closeFocusBar();
  openFocus(camId);
  openTab("x-Focus");
}

function renderFocusBar() {
  const on = focusBar.on;
  if (!on) return;
  const cam = state.cameras.find((c) => c.id === on.camId), strip = document.querySelector(stripOf(on));
  if (!cam || cam.held || !strip || !wheelOf(cam)) return closeFocusBar();
  focusBar.wheel.update(on.camId);
  const w = focusBar.wheel.w, mode = extraOf(cam, "focus_mode"), bar = $("#focusBar");
  bar.setAttribute("aria-label", `Focus, ${cam.name}`);
  const af = $("#fbAuto"), mf = $("#fbManual"), stuck = !cam.state.connected || !mode || mode.readonly;
  setText(af, w.manual ? focusShort(w.back || lastAf[cam.id] || "AF-C") : w.mode || "AF");
  af.setAttribute("aria-pressed", w.manual ? "false" : "true");
  mf.setAttribute("aria-pressed", w.manual ? "true" : "false");
  af.disabled = stuck || (w.manual && !w.back);
  mf.disabled = stuck;
  af.title = w.manual ? "Back to autofocus" : "Autofocus is on";
  $("#fbZoom").setAttribute("aria-pressed", on.zoom ? "true" : "false");
  for (const e of document.querySelectorAll(".punched")) if (!on.zoom || !e.contains(strip)) e.classList.remove("punched");
  strip.parentElement.classList.toggle("punched", on.zoom);
  placeFocusBar();
}

// Exactly over the strip, whatever its height: one row, or two where the strip has two
function placeFocusBar() {
  const strip = focusBar.on && document.querySelector(stripOf(focusBar.on));
  if (!strip) return;
  const r = (phoneLook() && strip.querySelector(".readouts") || strip).getBoundingClientRect(), app = $("#app").getBoundingClientRect(), bar = $("#focusBar");
  Object.assign(bar.style, { left: `${r.left - app.left}px`, top: `${r.top - app.top}px`, width: `${r.width}px`, height: `${r.height}px` });
  bar.classList.toggle("two", r.height >= 84);
}

function initFocusBar() {
  const wheel = focusBar.wheel = new FocusWheel(true);
  wheel.onpaint = () => {
    if (!wheel.w) return;
    setText($("#fbValue"), wheel.w.kind === "position" ? wheel.label(wheel.at()) : wheel.push ? (wheel.push < 0 ? "Nearer" : "Further") : "Hold");
    $("#fbValue").classList.toggle("mf", wheel.w.manual);
  };
  $("#fbAuto").onclick = () => { if (wheel.w?.manual) backToAutofocus(focusBar.on.camId); };
  $("#fbManual").onclick = () => {
    const camId = focusBar.on.camId, mode = extraOf(state.cameras.find((c) => c.id === camId), "focus_mode");
    const mf = (mode?.options || []).find(isManualFocus);
    if (mf && !isManualFocus(mode.value)) wheel.post(camId, "focus_mode", mf);
  };
  $("#fbZoom").onclick = () => { focusBar.on.zoom = !focusBar.on.zoom; renderFocusBar(); };
  $("#fbMore").onclick = () => openFocusSettings(focusBar.on.camId);
  $("#fbClose").onclick = () => closeFocusBar(true);
  addEventListener("resize", placeFocusBar);
  addEventListener("scroll", placeFocusBar, true);
  new ResizeObserver(placeFocusBar).observe($("#grid"));
}
