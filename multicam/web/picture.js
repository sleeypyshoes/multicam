// Live pictures and monitoring tools (zebra, peaking, false colour, LUTs, guides...).
//
// Each camera has one Player that receives its pictures over a WebSocket and keeps
// the last one. Views (a <canvas> in a tile or the full view) are drawn from it, so
// the last frame stays up when the camera drops out. The tools run on the GPU
// (WebGL2). They measure the picture as the camera sends it, before any LUT.
"use strict";

// ---------------------------------------------------------------- saved choices
const FRAME_SHAPES = { "Off": 0, "2.39": 2.39, "1.85": 1.85, "1:1": 1, "4:5": 4 / 5, "9:16": 9 / 16 };
const PEAK_COLOURS = { Red: [1, 0.05, 0.05], Green: [0.1, 1, 0.2], Blue: [0.2, 0.5, 1], Yellow: [1, 0.95, 0.1] };
const PEAK_LEVELS = { Low: 0.34, Medium: 0.2, High: 0.11 };
const SLOG3 = "S-Log3 (built in)";
// Phones and other devices on the Wi-Fi get a lighter copy of each picture (made once on the computer),
// unless "Full picture" is chosen in Tools. This computer's own screen always gets the full one.
const ON_THIS_COMPUTER = ["127.0.0.1", "localhost", "[::1]", "::1"].includes(location.hostname);
let streamLight = ON_THIS_COMPUTER ? false : localStorage.getItem("multicam.streamFull") !== "1";

const tools = {
  zebra: false, zebraLevel: 95,
  peaking: false, peakColour: "Red", peakLevel: "Medium",
  falseColour: false, histogram: false,
  guides: false, thirds: true, centre: false, safe: false, frame: "Off",
  focusBoxes: true,   // the camera's own focus, face and tracking frames
  fps: true,          // each picture's own frame rate on this screen, in its corner
  captions: true,   // the PiPrompter's live captions, when multicam is in its frame
  cams: {},   // camId -> { squeeze: 1, lut: "", lutOn: false }
};
try { Object.assign(tools, JSON.parse(localStorage.getItem("multicam.tools") || "{}")); } catch { /* start fresh */ }

function saveTools() {
  try { localStorage.setItem("multicam.tools", JSON.stringify(tools)); } catch { /* not saved, still works */ }
  redrawAll();
}
const camTools = (id) => ({ squeeze: 1, lut: "", lutOn: false, ...tools.cams[id] });
function setCamTools(id, change) {
  tools.cams[id] = { ...camTools(id), ...change };
  saveTools();
}

// ---------------------------------------------------------------- LUTs
const luts = new Map();   // name -> { size, data, min, max } | "loading" | "failed"

function parseCube(text) {
  let size = 0, min = [0, 0, 0], max = [1, 1, 1], n = 0, data = null;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line[0] === "#") continue;
    const p = line.split(/\s+/);
    if (p[0] === "LUT_3D_SIZE") {
      size = Number(p[1]);
      if (!(size >= 2 && size <= 129)) throw new Error("Unsupported LUT size");
      data = new Uint8Array(size ** 3 * 4);
    } else if (p[0] === "LUT_1D_SIZE") throw new Error("1D LUTs aren't supported, only 3D");
    else if (p[0] === "DOMAIN_MIN") min = p.slice(1, 4).map(Number);
    else if (p[0] === "DOMAIN_MAX") max = p.slice(1, 4).map(Number);
    else if (/^[-+.\d]/.test(line)) {
      if (!data || n >= size ** 3 || p.length < 3) throw new Error("The LUT file is damaged");
      for (let i = 0; i < 3; i++) {
        const v = Number(p[i]);
        if (Number.isNaN(v)) throw new Error("The LUT file is damaged");
        data[n * 4 + i] = Math.round(Math.min(1, Math.max(0, v)) * 255);
      }
      data[n * 4 + 3] = 255;
      n++;
    }
  }
  if (!size || n !== size ** 3) throw new Error("The LUT file is incomplete");
  return { size, data, min, max };
}

// S-Log3 / S-Gamut3.Cine to a normal-looking Rec.709 picture, with soft highlights.
function makeSlog3Lut() {
  const size = 33, data = new Uint8Array(size ** 3 * 4);
  const lin = (v) => {
    const c = v * 1023;
    return c >= 171.2102946929 ? 10 ** ((c - 420) / 261.5) * 0.19 - 0.01
      : (c - 95) * 0.01125 / (171.2102946929 - 95);
  };
  const out = (x) => {
    x = Math.max(0, x);
    if (x > 0.5) x = 0.5 + 0.5 * (x - 0.5) / (x + 0.1);   // roll highlights off instead of clipping
    return x < 0.018 ? 4.5 * x : 1.099 * x ** 0.45 - 0.099;
  };
  let i = 0;
  for (let b = 0; b < size; b++) for (let g = 0; g < size; g++) for (let r = 0; r < size; r++) {
    const R = lin(r / (size - 1)), G = lin(g / (size - 1)), B = lin(b / (size - 1));
    data[i++] = 255 * Math.min(1, out(1.6269474 * R - 0.5401385 * G - 0.0868089 * B));
    data[i++] = 255 * Math.min(1, out(-0.1785155 * R + 1.4179409 * G - 0.2394254 * B));
    data[i++] = 255 * Math.min(1, out(-0.0444361 * R - 0.1959199 * G + 1.2403560 * B));
    data[i++] = 255;
  }
  return { size, data, min: [0, 0, 0], max: [1, 1, 1] };
}

function getLut(name) {
  const have = luts.get(name);
  if (have) return typeof have === "object" ? have : null;
  if (name === SLOG3) { luts.set(name, makeSlog3Lut()); return luts.get(name); }
  luts.set(name, "loading");
  fetch(`/api/luts/${encodeURIComponent(name)}`)
    .then((r) => { if (!r.ok) throw new Error("not found"); return r.text(); })
    .then((t) => { luts.set(name, parseCube(t)); redrawAll(); })
    .catch(() => {
      luts.set(name, "failed");
      if (typeof toast === "function") toast(`Couldn't load the LUT “${name}”`, "error");
    });
  return null;
}

// ---------------------------------------------------------------- GPU tools
// False colour bands: upper limit (% brightness), colour, meaning. null keeps it grey.
const FALSE_BANDS = [
  [2, [0.45, 0.1, 0.65], "Crushed"],
  [10, [0.1, 0.25, 0.95], "Very dark"],
  [38, null, ""],
  [46, [0.15, 0.75, 0.25], "Mid grey"],
  [54, null, ""],
  [64, [1, 0.6, 0.7], "Light skin"],
  [92, null, ""],
  [98, [1, 0.9, 0.1], "Nearly clipped"],
  [101, [1, 0.1, 0.1], "Clipped"],
];

const VERT = `#version 300 es
in vec2 p; out vec2 uv;
void main() { uv = vec2(p.x, 1.0 - p.y); gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0); }`;

const FRAG = `#version 300 es
precision highp float;
precision mediump sampler3D;
uniform sampler2D img;
uniform sampler3D lut;
uniform vec2 texel;
uniform float lutSize, zebra, stripe, peak;
uniform vec3 lutMin, lutMax, peakColour;
uniform bool falseColour;
in vec2 uv; out vec4 o;
float Y(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
float at(float x, float y) { return Y(texture(img, uv + vec2(x, y) * texel).rgb); }
vec3 band(float y) {
  float v = y * 100.0;
${FALSE_BANDS.map(([top, c]) => `  if (v < ${top.toFixed(1)}) return ${c ? `vec3(${c.map((x) => x.toFixed(3)).join(", ")})` : "vec3(y)"};`).join("\n")}
  return vec3(y);
}
void main() {
  vec3 src = texture(img, uv).rgb, c = src;
  float y = Y(src);
  if (lutSize > 0.0) {
    vec3 q = clamp((src - lutMin) / (lutMax - lutMin), 0.0, 1.0);
    c = texture(lut, (q * (lutSize - 1.0) + 0.5) / lutSize).rgb;
  }
  if (falseColour) c = band(y);
  if (peak > 0.0) {
    // fine detail only: a soft edge changes too gradually to count
    float d = abs(4.0 * y - at(1.0, 0.0) - at(-1.0, 0.0) - at(0.0, 1.0) - at(0.0, -1.0));
    if (d > peak) c = peakColour;
  }
  if (zebra > 0.0 && y >= zebra && mod(gl_FragCoord.x + gl_FragCoord.y, stripe * 2.0) < stripe)
    c = vec3(y > 0.5 ? 0.0 : 1.0);
  o = vec4(c, 1.0);
}`;

const gpu = {
  canvas: document.createElement("canvas"), gl: null, u: {}, lutName: null, failed: false,

  init() {
    const gl = this.canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false });
    if (!gl) { this.failed = true; return; }
    const prog = gl.createProgram();
    for (const [type, code] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, code); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) console.error(gl.getShaderInfoLog(s));
      gl.attachShader(prog, s);
    }
    gl.bindAttribLocation(prog, 0, "p");
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      console.error("Monitoring tools unavailable:", gl.getProgramInfoLog(prog));
      this.failed = true;
      return;
    }
    gl.useProgram(prog);
    for (const n of ["img", "lut", "texel", "lutSize", "zebra", "stripe", "peak", "lutMin", "lutMax",
      "peakColour", "falseColour"]) this.u[n] = gl.getUniformLocation(prog, n);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const texture = (unit, kind) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(kind, gl.createTexture());
      for (const w of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, gl.TEXTURE_WRAP_R]) gl.texParameteri(kind, w, gl.CLAMP_TO_EDGE);
      gl.texParameteri(kind, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(kind, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    };
    texture(1, gl.TEXTURE_3D);
    gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGBA8, 1, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
    texture(0, gl.TEXTURE_2D);
    gl.uniform1i(this.u.img, 0);
    gl.uniform1i(this.u.lut, 1);
    this.lutName = null;
    this.gl = gl;
  },

  // Draws the picture with the tools onto ctx. Returns false if it can't.
  draw(ctx, bitmap, w, h, lutName, scale) {
    if (!this.gl && !this.failed) this.init();
    const gl = this.gl, u = this.u;
    if (!gl || gl.isContextLost()) return false;
    if (this.canvas.width < w) this.canvas.width = w;
    if (this.canvas.height < h) this.canvas.height = h;
    gl.viewport(0, 0, w, h);
    const lut = lutName ? getLut(lutName) : null;
    if (lut && this.lutName !== lutName) {
      gl.activeTexture(gl.TEXTURE1);
      gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGBA8, lut.size, lut.size, lut.size, 0, gl.RGBA, gl.UNSIGNED_BYTE, lut.data);
      this.lutName = lutName;
    }
    gl.activeTexture(gl.TEXTURE0);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bitmap);
    gl.uniform2f(u.texel, 1 / bitmap.width, 1 / bitmap.height);
    gl.uniform1f(u.lutSize, lut ? lut.size : 0);
    if (lut) { gl.uniform3fv(u.lutMin, lut.min); gl.uniform3fv(u.lutMax, lut.max); }
    // 100% means clipped; leave a little room for JPEG rounding
    gl.uniform1f(u.zebra, tools.zebra ? Math.min(tools.zebraLevel / 100, 0.99) : 0);
    gl.uniform1f(u.stripe, 5 * scale);
    gl.uniform1f(u.peak, tools.peaking ? PEAK_LEVELS[tools.peakLevel] || 0.2 : 0);
    gl.uniform3fv(u.peakColour, PEAK_COLOURS[tools.peakColour] || PEAK_COLOURS.Red);
    gl.uniform1i(u.falseColour, tools.falseColour ? 1 : 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    ctx.drawImage(this.canvas, 0, this.canvas.height - h, w, h, 0, 0, w, h);
    return true;
  },
};
gpu.canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); gpu.gl = null; });
gpu.canvas.addEventListener("webglcontextrestored", () => { gpu.gl = null; redrawAll(); });

// ---------------------------------------------------------------- players
const players = new Map();   // camId -> Player
const RATE_MS = 3000;        // the frame rate shown is over this long

// Pictures arrive over a WebSocket (/frames/<id>): one binary message each, a 4-byte sequence
// number then the JPEG. (The page used to read the multipart /stream with fetch(), which Safari on
// iPhone and iPad splits up itself, leaving every tile black.)
const FRAMES_URL = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/frames/`;

// createImageBitmap is the fast way to decode. If a browser lacks it or keeps failing with it,
// fall back to a plain image from an object URL (released as soon as it has loaded).
let bitmapOk = typeof createImageBitmap === "function", bitmapFails = 0;
function decodeJpeg(bytes) {
  const blob = new Blob([bytes], { type: "image/jpeg" });
  if (bitmapOk) {
    return createImageBitmap(blob).then((bmp) => { bitmapFails = 0; return bmp; }, (err) => {
      if (++bitmapFails >= 5) bitmapOk = false;
      throw err;
    });
  }
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob), img = new Image();
    img.onload = () => { URL.revokeObjectURL(url); img.close = () => {}; resolve(img); };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("damaged picture")); };
    img.src = url;
  });
}

const sameBytes = (a, b) => {
  if (!a || a.length !== b.length) return false;   // two different pictures hardly ever have the same length
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
};

class Player {
  constructor(id) {
    this.id = id;
    this.bitmap = null;
    this.frameAt = 0;       // when the last *new* picture arrived
    this.times = [];        // when each new picture of the last RATE_MS was shown, for the frame rate
    this.since = 0;         // when it started playing
    this.last = null;       // the picture before, as it came
    this.views = new Set();
    this.wanted = false;    // on screen: should be playing (unless the page is hidden)
    this.abort = null;      // set while connected or connecting
    this.ws = null;
    this.retry = null;
    this.limit = 0;         // most pictures a second, 0 for all of them
    this.seq = null;
    this.next = null;
    this.decoding = false;
    this.dirty = false;
  }

  start() { this.wanted = true; this.sync(); }
  // Fewer pictures a second (0: all). The server leaves the others out, so they cost nothing here either.
  setLimit(fps) {
    if (fps === this.limit) return;
    this.limit = fps;
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(`fps=${fps}`);
  }
  stop() { this.wanted = false; this.sync(); }

  // Play only while wanted and the page can be seen: a hidden tab or a locked iPad uses nothing.
  sync() {
    const play = this.wanted && !document.hidden;
    if (play && !this.abort) {
      this.abort = new AbortController();
      this.frameAt = this.since = performance.now();
      this.times = [];
      this.connect(this.abort.signal);
    } else if (!play && this.abort) {
      this.abort.abort();
      this.abort = null;
      clearTimeout(this.retry);
      if (this.ws) { this.ws.onclose = null; this.ws.close(); this.ws = null; }
    }
  }

  // New pictures a second over the last 3 seconds; repeats of the same picture don't count. null: too soon to say.
  rate() {
    const now = performance.now(), t = this.times.filter((x) => now - x < RATE_MS);
    if (!this.abort || (now - this.since < 1500 && t.length < 4)) return null;
    if (t.length < 2) return t.length / (RATE_MS / 1000);
    const gap = (t[t.length - 1] - t[0]) / (t.length - 1), quiet = now - t[t.length - 1];
    return 1000 / (quiet > 2 * gap ? (now - t[0]) / t.length : gap);   // none for a while: let it fall
  }
  fps() { return Math.round(this.rate() || 0); }

  destroy() {
    this.stop();
    if (this.bitmap) this.bitmap.close();
    this.bitmap = null;
    players.delete(this.id);
  }

  connect(signal) {
    if (signal.aborted) return;
    this.seq = null;
    const ws = new WebSocket(FRAMES_URL + encodeURIComponent(this.id) + (streamLight ? "?q=light" : ""));
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => { if (this.limit) ws.send(`fps=${this.limit}`); };
    ws.onmessage = (e) => {
      if (signal.aborted || !(e.data instanceof ArrayBuffer) || e.data.byteLength < 5) return;
      const seq = new DataView(e.data).getUint32(0);
      if (seq === this.seq) return;
      this.seq = seq;
      const jpeg = new Uint8Array(e.data, 4);
      // Some cameras send the same picture twice: nothing to decode or draw
      if (this.bitmap && sameBytes(this.last, jpeg)) { this.frameAt = performance.now(); return; }
      this.last = jpeg;
      this.next = jpeg;   // newest wins: replaces any picture not yet decoded
      this.decode(signal);
    };
    // The app restarted, the network blinked or the PIN changed (the main connection in app.js
    // sends the page to the PIN screen): try again shortly.
    ws.onclose = () => {
      if (this.ws === ws) this.ws = null;
      if (!signal.aborted) this.retry = setTimeout(() => this.connect(signal), 1000);
    };
  }

  // Newest picture wins: anything that arrives while decoding replaces the one waiting.
  async decode(signal) {
    if (this.decoding) return;
    this.decoding = true;
    while (this.next && !signal.aborted) {
      const jpeg = this.next;
      this.next = null;
      try {
        const bmp = await decodeJpeg(jpeg);
        if (signal.aborted) { bmp.close(); break; }
        if (this.bitmap) this.bitmap.close();
        this.bitmap = bmp;
        this.frameAt = performance.now();
        this.times = [...this.times.filter((x) => this.frameAt - x < RATE_MS), this.frameAt];
        this.redraw();
      } catch { this.last = null; /* a damaged picture: wait for the next */ }
    }
    this.next = null;
    this.decoding = false;
  }

  redraw() {
    if (this.dirty) return;
    this.dirty = true;
    requestAnimationFrame(() => {
      this.dirty = false;
      for (const v of this.views) drawView(v, this);
    });
  }
}

document.addEventListener("visibilitychange", () => { for (const p of players.values()) p.sync(); });

function playerFor(id) {
  if (!players.has(id)) players.set(id, new Player(id));
  return players.get(id);
}
function redrawAll() { for (const p of players.values()) p.redraw(); }
// At once rather than on the next frame: when the layout changes, the pictures change size in the same step
function drawAllNow() { for (const p of players.values()) for (const v of p.views) drawView(v, p); }

// Shows a camera in a canvas. `hist` is an optional canvas for the histogram.
function attachView(canvas, camId, hist = null) {
  if (canvas._view && canvas._view.camId === camId) return;
  detachView(canvas);
  const view = { canvas, camId, hist, histAt: 0, ctx: canvas.getContext("2d", { alpha: false }) };
  canvas._view = view;
  const p = playerFor(camId);
  p.views.add(view);
  if (p.bitmap) drawView(view, p);
  else canvas.style.width = "0";
}
function detachView(canvas) {
  if (!canvas._view) return;
  players.get(canvas._view.camId)?.views.delete(canvas._view);
  canvas._view = null;
}

// Only stream the cameras on screen. Others keep their last picture but use no CPU.
// `slow`: ids that get at most SLOW_FPS (the cameras waiting in the live switcher, on the PiPrompter or a phone)
const SLOW_FPS = 10;
function playOnly(ids, slow = []) {
  for (const [id, p] of players) {
    if (!ids.includes(id)) p.stop();
    for (const v of p.views) if (!v.canvas.isConnected) p.views.delete(v);
  }
  for (const id of ids) { playerFor(id).setLimit(slow.includes(id) ? SLOW_FPS : 0); playerFor(id).start(); }
}

// ---------------------------------------------------------------- turned pictures
// A camera's picture can be shown turned clockwise by 0, 90, 180 or 270 degrees, the same on every screen. Only the
// drawing turns. Places on the picture (taps, focus frames) stay in the camera's own frame, 0..1 from its top left.
const rotations = new Map();   // camId -> degrees
const rotationOf = (id) => rotations.get(id) || 0;
function setRotation(id, degrees = 0) {
  if (rotationOf(id) === degrees) return;
  rotations.set(id, degrees);
  players.get(id)?.redraw();
}
// A place in the camera's frame -> where it is on the turned picture, and back
const toScreen = (rot, x, y) => (rot === 90 ? [1 - y, x] : rot === 180 ? [1 - x, 1 - y] : rot === 270 ? [y, 1 - x] : [x, y]);
const toCamera = (rot, u, v) => toScreen((360 - rot) % 360, u, v);

// ---------------------------------------------------------------- drawing
function drawView(view, player) {
  const { canvas, ctx } = view, bmp = player.bitmap, box = canvas.parentElement;
  if (!bmp || !box || !box.clientWidth || !box.clientHeight) return;
  const cam = camTools(view.camId);
  const rotation = rotationOf(view.camId), upright = rotation % 180 === 90;
  const own = (bmp.width * cam.squeeze) / bmp.height, shape = upright ? 1 / own : own;
  const cssW = Math.min(box.clientWidth, box.clientHeight * shape), cssH = cssW / shape;
  const scale = Math.min(window.devicePixelRatio || 1, 1920 / cssW);
  const w = Math.max(1, Math.round(cssW * scale)), h = Math.max(1, Math.round(cssH * scale));
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  canvas.style.width = `${cssW}px`;
  canvas.style.height = `${cssH}px`;

  const lut = cam.lutOn && cam.lut ? cam.lut : "";
  const needsGpu = tools.zebra || tools.peaking || tools.falseColour || lut;
  // The picture is drawn the camera's way up (pw x ph) onto a turned canvas; the rest is drawn the viewer's way up
  const [pw, ph] = upright ? [h, w] : [w, h];
  if (rotation) {
    ctx.save();
    ctx.translate(w / 2, h / 2);
    ctx.rotate((rotation * Math.PI) / 180);
    ctx.translate(-pw / 2, -ph / 2);
  }
  if (!needsGpu || !gpu.draw(ctx, bmp, pw, ph, lut, scale)) ctx.drawImage(bmp, 0, 0, pw, ph);
  if (rotation) ctx.restore();
  if (tools.guides) drawGuides(ctx, w, h, scale);
  drawFocus(ctx, view.camId, w, h, scale);

  if (view.hist) {
    view.hist.classList.toggle("hidden", !tools.histogram);
    const now = performance.now();
    if (tools.histogram && now - view.histAt > 150) { view.histAt = now; drawHistogram(view.hist, bmp); }
  }
}

function drawGuides(ctx, w, h, scale) {
  const lines = new Path2D();
  const line = (x1, y1, x2, y2) => { lines.moveTo(x1, y1); lines.lineTo(x2, y2); };
  let [x, y, fw, fh] = [0, 0, w, h];
  const shape = FRAME_SHAPES[tools.frame];
  if (shape) {
    fw = Math.min(w, h * shape); fh = fw / shape;
    x = (w - fw) / 2; y = (h - fh) / 2;
    const outside = new Path2D();
    outside.rect(0, 0, w, h);
    outside.rect(x, y, fw, fh);
    ctx.fillStyle = "rgba(0,0,0,.6)";
    ctx.fill(outside, "evenodd");
    lines.rect(x, y, fw, fh);
  }
  if (tools.thirds) for (const t of [1 / 3, 2 / 3]) {
    line(x + fw * t, y, x + fw * t, y + fh);
    line(x, y + fh * t, x + fw, y + fh * t);
  }
  if (tools.centre) {
    const s = Math.min(fw, fh) * 0.05, cx = x + fw / 2, cy = y + fh / 2;
    line(cx - s, cy, cx + s, cy);
    line(cx, cy - s, cx, cy + s);
  }
  if (tools.safe) lines.rect(x + fw * 0.05, y + fh * 0.05, fw * 0.9, fh * 0.9);
  // dark edge under a light line, so it shows on any picture
  ctx.strokeStyle = "rgba(0,0,0,.55)"; ctx.lineWidth = 3 * scale; ctx.stroke(lines);
  ctx.strokeStyle = "rgba(255,255,255,.85)"; ctx.lineWidth = scale; ctx.stroke(lines);
}

// ---------------------------------------------------------------- focus frames and taps
const focusBoxes = new Map();   // camId -> [{ kind, state, x, y, w, h }] as the camera draws them, 0..1
const tapMarks = new Map();     // camId -> { x, y, at, state: "asking" | "ok" | "error" }: the last tap to focus
const TAP_SHOWS_MS = 1500;
const BOX_COLOURS = { focused: "#3ecf72", searching: "#FF9F43", moving: "#FF9F43" };

function setFocusBoxes(id, boxes) {
  focusBoxes.set(id, boxes || []);
  if (tools.focusBoxes) players.get(id)?.redraw();
}

function markTap(id, x, y, how) {
  tapMarks.set(id, { x, y, at: performance.now(), state: how });
  players.get(id)?.redraw();
  // drawn once more when it's over, so it goes away on a still picture too
  if (how !== "asking") setTimeout(() => players.get(id)?.redraw(), TAP_SHOWS_MS + 50);
}

// Corner brackets, dark-edged like the guides
function bracket(ctx, x, y, w, h, colour, scale) {
  const c = Math.min(w, h) * 0.3, p = new Path2D();
  for (const [cx, cy, sx, sy] of [[x, y, 1, 1], [x + w, y, -1, 1], [x, y + h, 1, -1], [x + w, y + h, -1, -1]]) {
    p.moveTo(cx + c * sx, cy); p.lineTo(cx, cy); p.lineTo(cx, cy + c * sy);
  }
  ctx.strokeStyle = "rgba(0,0,0,.6)"; ctx.lineWidth = 4.5 * scale; ctx.stroke(p);
  ctx.strokeStyle = colour; ctx.lineWidth = 2 * scale; ctx.stroke(p);
}

function drawFocus(ctx, id, w, h, scale) {
  const rot = rotationOf(id);
  if (tools.focusBoxes && !cleanHides(id)) for (const b of focusBoxes.get(id) || []) {
    const [u1, v1] = toScreen(rot, b.x, b.y), [u2, v2] = toScreen(rot, b.x + b.w, b.y + b.h);
    bracket(ctx, Math.min(u1, u2) * w, Math.min(v1, v2) * h, Math.abs(u2 - u1) * w, Math.abs(v2 - v1) * h,
      BOX_COLOURS[b.state] || "#fff", scale);
  }
  const tap = tapMarks.get(id);
  if (!tap || (tap.state !== "asking" && performance.now() - tap.at > TAP_SHOWS_MS)) return;
  const r = Math.max(18 * scale, Math.min(w, h) * 0.05), ring = new Path2D();
  const [u, v] = toScreen(rot, tap.x, tap.y);
  ring.arc(u * w, v * h, r, 0, Math.PI * 2);
  ctx.strokeStyle = "rgba(0,0,0,.6)"; ctx.lineWidth = 5 * scale; ctx.stroke(ring);
  ctx.strokeStyle = tap.state === "error" ? "#ff5a50" : "#FFD93D"; ctx.lineWidth = 2.5 * scale; ctx.stroke(ring);
}

const sampler = document.createElement("canvas");
sampler.width = 192; sampler.height = 108;
const samplerCtx = sampler.getContext("2d", { willReadFrequently: true, alpha: false });

function drawHistogram(canvas, bmp) {
  samplerCtx.drawImage(bmp, 0, 0, sampler.width, sampler.height);
  const px = samplerCtx.getImageData(0, 0, sampler.width, sampler.height).data;
  const bins = [0, 1, 2, 3].map(() => new Float32Array(128));   // r, g, b, brightness
  for (let i = 0; i < px.length; i += 4) {
    bins[0][px[i] >> 1]++; bins[1][px[i + 1] >> 1]++; bins[2][px[i + 2] >> 1]++;
    bins[3][(px[i] * 0.2126 + px[i + 1] * 0.7152 + px[i + 2] * 0.0722) >> 1]++;
  }
  // Scale to the busiest middle bin, so a clipped spike at either end doesn't flatten the rest.
  let top = 1;
  for (const b of bins) for (let i = 2; i < 126; i++) top = Math.max(top, b[i]);
  const ctx = canvas.getContext("2d"), w = canvas.width, h = canvas.height;
  ctx.globalCompositeOperation = "source-over";
  ctx.fillStyle = "#000"; ctx.fillRect(0, 0, w, h);
  const shape = (b) => {
    ctx.beginPath(); ctx.moveTo(0, h);
    b.forEach((v, i) => ctx.lineTo((i / 127) * w, h - Math.min(1, v / top) * (h - 6)));
    ctx.lineTo(w, h); ctx.closePath(); ctx.fill();
  };
  ctx.fillStyle = "#777"; shape(bins[3]);
  ctx.globalCompositeOperation = "lighter";
  ["#a00", "#080", "#22c"].forEach((c, i) => { ctx.fillStyle = c; shape(bins[i]); });
  ctx.globalCompositeOperation = "source-over";
  const total = px.length / 4, clipped = (i) => Math.max(bins[0][i], bins[1][i], bins[2][i]) / total > 0.01;
  ctx.fillStyle = "#ff3b30";
  if (clipped(0)) ctx.fillRect(0, 0, 8, 14);
  if (clipped(127)) ctx.fillRect(w - 8, 0, 8, 14);
}
