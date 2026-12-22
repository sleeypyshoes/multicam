// The focus wheel: focus by hand from the focus shortcut under a picture, or the camera's Focus settings.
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

const metresText = (m) => (m === null ? "∞" : `${m < 10 ? Number(m.toFixed(m < 1 ? 2 : 1)) : Math.round(m)} m`);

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
  constructor() {
    this.camId = null;
    this.drag = null;      // { id, x, from, moved }
    this.want = null;      // the position asked for, shown until the camera has had time to get there
    this.push = 0;         // drive: how far the knob is pushed, -1 (near) .. 1 (far)
    this.name = el("b", {});
    this.about = el("span", { class: "fw-about" });
    this.auto = el("button", { class: "btn fw-back", "data-key": "wheel-back", onclick: () => backToAutofocus(this.camId) });
    this.tape = el("div", { class: "fw-tape" });
    this.knob = el("div", { class: "fw-knob" });
    this.track = el("div", { class: "fw-track", role: "slider", tabindex: "0", "data-key": "wheel" },
      this.tape, this.knob, el("div", { class: "fw-needle" }));
    this.box = el("div", { class: "focus-wheel hidden" },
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

  paint() {
    const w = this.w;
    if (!w) return;
    const lens = this.cam.state.lens;
    if (w.kind === "position") {
      const at = this.at(), part = (at - w.min) / (w.max - w.min);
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
  }

  // Marks on the ruler: round distances if the lens gives them, else every ten percent
  ticks() {
    const { scale, min, max } = this.w, marks = [];
    if (scale) {
      const metres = [scale[0][1], ...NICE_METRES, null];
      let last = -100;
      for (const m of metres) {
        const p = m === null && scale[scale.length - 1][1] === null ? max : this.positionOf(m);
        const x = p === null ? null : (p - min) / (max - min) * WHEEL_PX;
        if (x === null || x - last < 58) continue;
        last = x;
        marks.push([x, metresText(m)]);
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
    if (this.w.kind === "position") this.ask(d.from - dx / WHEEL_PX * (this.w.max - this.w.min));   // the ruler follows the finger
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
    if (this.w.kind === "position") this.ask(this.at() + way * (this.w.max - this.w.min) * (big ? .02 : .004));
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
      if (camId === this.camId) { this.error = e.message; this.paint(); }
      return false;
    }
  }
}
