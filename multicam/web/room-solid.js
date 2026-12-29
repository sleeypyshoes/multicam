// The things of the Room page (room.js) as they are drawn: a plain icon each, seen from above, and a solid shape for when the room is
// turned. No library: a few flat faces for each thing, far ones first, so a Raspberry Pi draws it too.
"use strict";

// Facing up, so that the map can turn each one to where it points
const ROOM_PICS = {
  light: '<path d="M4 3.5h16l-3.600 7H7.600z"/><path d="M8.5 12h7v6.5a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2z"/>',
  softbox: '<path d="M2 2.5h20l-6 9.5H8z"/><path d="M9 13.5h6v5a2 2 0 0 1-2 2h-2a2 2 0 0 1-2-2z"/>',
  lamp: '<path fill-rule="evenodd" d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 4.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9z"/><circle cx="12" cy="12" r="2.3"/>',
  ceiling: '<circle cx="12" cy="12" r="6"/><path d="M11 1.5h2v3h-2zM11 19.5h2v3h-2zM1.5 11h3v2h-3zM19.5 11h3v2h-3zM4 5.400 5.400 4l2.100 2.100-1.400 1.400zM16.5 17.900l1.400-1.400L20 18.600 18.600 20zM18.600 4 20 5.400l-2.100 2.100-1.400-1.400zM6.100 16.5l1.400 1.400L5.400 20 4 18.600z"/>',
  strip: '<path fill-rule="evenodd" d="M3.5 8h17A1.5 1.5 0 0 1 22 9.5v5a1.5 1.5 0 0 1-1.5 1.5h-17A1.5 1.5 0 0 1 2 14.5v-5A1.5 1.5 0 0 1 3.5 8zM5 10.5v3h3v-3zm5.5 0v3h3v-3zm5.5 0v3h3v-3z"/>',
  camera: '<path d="M8 2.5h8v6H8z"/><path d="M5 10h14a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2z"/>',
  person: '<path d="M12 3.200 14.200 6H9.800z"/><circle cx="12" cy="10.5" r="4.600"/><path d="M6 11.200C3 12.3 1.5 14.200 1.5 16.5 1.5 18.5 3 19.5 5 19.5h14c2 0 3.5-1 3.5-3 0-2.3-1.5-4.200-4.5-5.3-.3 3.100-2.900 5.5-6 5.5s-5.700-2.400-6-5.5z"/>',
  blind: '<path d="M3 3h18v2.500H3zM4 7h16v2H4zM4 10.500h16v2H4zM4 14h16v2H4zM3 18h18v3H3z"/>',
  fan: '<path d="M11 10.500C8 9 7 3 11.500 2.500 15 2.200 15 7 13 10.500zM13.500 11c1.500-3 7.500-4 8 .5.300 3.500-4.500 3.500-8 1.500zM13 13.500c3 1.500 4 7.500-.5 8-3.500.300-3.500-4.500-1.500-8zM10.500 13c-1.500 3-7.500 4-8-.5-.300-3.500 4.500-3.500 8-1.500z"/>',
  air: '<path fill-rule="evenodd" d="M4 4h16a2 2 0 0 1 2 2v6H2V6a2 2 0 0 1 2-2zm1 5v1.500h14V9z"/><path d="M6 14h2v5H6zM11 14h2v7h-2zM16 14h2v5h-2z"/>',
  stand: '<circle cx="12" cy="7.5" r="4.5"/><path d="M3 21.5c0-5 3.5-8 9-8s9 3 9 8z"/>',
};
function roomPic(name, cls = "room-pic") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = ROOM_PICS[name] || ROOM_PICS.light;      // only ever from the list above
  return svg;
}

class Solid {
  /** at: a point in the room as one on the screen. depth: how near it is to who looks. view: the way they look from. light: where light comes from. */
  constructor(at, depth, view, light) { Object.assign(this, { at, depth, view, light, items: [], faint: 1 }); }
  static cross(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }
  static unit(a) { const l = Math.hypot(...a) || 1; return a.map((v) => v / l); }
  static add(p, v, t = 1) { return p.map((q, i) => q + v[i] * t); }
  static dot(a, b) { return a.reduce((sum, v, i) => sum + v * b[i], 0); }
  static rgb(c) { return [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)); }
  shade(c, n) { const s = 0.62 + 0.38 * Math.max(0, Solid.dot(n, this.light)); return `rgb(${Solid.rgb(c).map((v) => Math.round(v * s)).join()})`; }

  /** A flat face. Which side is outside is known by the middle of the thing it belongs to. */
  face(ps, mid, c, glow) {
    let n = Solid.unit(Solid.cross(Solid.add(ps[1], ps[0], -1), Solid.add(ps[2], ps[0], -1)));
    const m = ps[0].map((_, i) => ps.reduce((sum, p) => sum + p[i], 0) / ps.length);
    if (Solid.dot(n, Solid.add(m, mid, -1)) < 0) n = n.map((v) => -v);
    if (Solid.dot(n, this.view) > 0) this.items.push({ faint: this.faint, near: this.depth(...m), ps, c: glow ? c : this.shade(c, n), glow });
  }
  tube(a, b, r0, r1, c, { sides = 10, turn = 0, cap = "" } = {}) {
    const n = Solid.unit(Solid.add(b, a, -1)), u = Solid.unit(Solid.cross(n, Math.abs(n[2]) > 0.95 ? [1, 0, 0] : [0, 0, 1])), w = Solid.cross(u, n);
    const ring = (p, r) => Array.from({ length: sides }, (_, i) => { const t = ((i + turn) / sides) * 2 * Math.PI; return p.map((q, j) => q + (u[j] * Math.cos(t) + w[j] * Math.sin(t)) * r); });
    const A = ring(a, r0), B = ring(b, r1), mid = a.map((q, i) => (q + b[i]) / 2);
    for (let i = 0; i < sides; i++) this.face([A[i], A[(i + 1) % sides], B[(i + 1) % sides], B[i]], mid, c);
    if (r0 > 0.02) this.face(A, mid, c);
    if (r1 > 0.02) this.face(B, mid, cap || c, !!cap);
  }
  box(p, n, u, w, sx, sy, sz, c) {
    const q = (i, j, k) => p.map((v, t) => v + n[t] * i * sx / 2 + u[t] * j * sy / 2 + w[t] * k * sz / 2);
    for (const s of [-1, 1]) {
      this.face([q(s, -1, -1), q(s, 1, -1), q(s, 1, 1), q(s, -1, 1)], p, c);
      this.face([q(-1, s, -1), q(1, s, -1), q(1, s, 1), q(-1, s, 1)], p, c);
      this.face([q(-1, -1, s), q(1, -1, s), q(1, 1, s), q(-1, 1, s)], p, c);
    }
  }
  ball(p, r, c) { this.items.push({ faint: this.faint, near: this.depth(...p) + r, ball: p, r, c }); }
  /** A flat spot on a ball whose middle is mid: only seen from its own side. */
  dot(p, mid, r, c) { const n = Solid.unit(Solid.add(p, mid, -1)); if (Solid.dot(n, this.view) > 0.12) this.items.push({ faint: this.faint, near: this.depth(...mid) + 0.24, ps: [Solid.add(p, [0, 0, 1], -r), Solid.add(p, [0, 0, 1], r)], c, wide: r * 1.7, rod: true }); }
  rod(a, b, c, wide, glow) { this.items.push({ faint: this.faint, near: Math.max(this.depth(...a), this.depth(...b)) - 0.02, ps: [a, b], c, wide, rod: true, glow }); }
  stand(x, y, top, c) {
    const from = Math.min(0.42, top * 0.4);
    this.tube([x, y, from], [x, y, top], 0.018, 0.014, c, { sides: 6 });
    for (let i = 0; i < 3; i++) { const t = (i / 3) * 2 * Math.PI + 0.5; this.tube([x, y, from + 0.1], [x + Math.cos(t) * 0.3, y + Math.sin(t) * 0.3, 0.01], 0.014, 0.012, c, { sides: 5 }); }
  }
  /** g: the canvas. k: how many of its pixels a metre is. */
  draw(g, k) {
    this.items.sort((a, b) => a.near - b.near);
    for (const f of this.items) {
      g.globalAlpha = f.faint;
      if (f.ball) {
        const [x, y] = this.at(...f.ball), r = f.r * k, h = g.createRadialGradient(x - r * 0.35, y - r * 0.4, r * 0.1, x, y, r);
        h.addColorStop(0, f.c);
        h.addColorStop(1, this.shade(f.c, [0, 0, -1]));
        g.fillStyle = h;
        g.beginPath(); g.arc(x, y, r, 0, 7); g.fill();
        continue;
      }
      g.beginPath();
      f.ps.forEach((p, i) => { const q = this.at(...p); if (i) g.lineTo(...q); else g.moveTo(...q); });
      if (f.glow) { g.shadowColor = f.c; g.shadowBlur = 26; }
      g.strokeStyle = f.c;
      if (f.rod) { g.lineWidth = f.wide * k; g.lineCap = "round"; } else { g.closePath(); g.fillStyle = f.c; g.fill(); g.lineWidth = 0.8; g.lineJoin = "round"; }
      g.stroke();
      g.shadowBlur = 0;
    }
    g.globalAlpha = 1;
  }
}

// What the things are made of. These are drawings of real things, so they are the same in every theme
const STUFF = { metal: "#8e89ab", dark: "#57526f", body: "#6d6788", cloth: "#7b6cf0", soft: "#d8d2f5", glass: "#241f36", unlit: "#3b3750", white: "#edeaf8", frame: "#cfc9e8", day: "#a9cdf2", night: "#4a5570" };
/** One thing, standing where it is and pointing where it points (dir). lit: the colours it shows, or none when it is off. open: of a blind, in 100. */
function buildThing(S, t, height, dir, lit, open = 0) {
  const { metal, dark, body, cloth, soft, glass, unlit, white, frame, day, night } = STUFF, A = Solid.add, up0 = [0, 0, 1];
  const p = [t.x, t.y, t.z], side = Solid.unit(Solid.cross(dir, Math.abs(dir[2]) > 0.95 ? [1, 0, 0] : up0)), up = Solid.cross(side, dir), cap = lit[0] || unlit;
  if (t.kind === "strip") {
    const along = Math.abs(dir[0]) > 0.7 ? 1 : 0, n = 26, at = (i) => { const q = [...p]; q[along] += (i / n - 0.5) * t.len; return q; };
    for (let i = 0; i < n; i++) S.rod(at(i + 0.12), at(i + 0.88), lit.length ? lit[Math.floor(i / n * lit.length)] : unlit, 0.035, lit.length > 0);
  } else if (t.kind === "blind") {      // a window, with as many slats down as it is closed
    const along = Math.abs(dir[0]) > 0.7 ? 1 : 0, h = Math.min(1.2, 2 * Math.min(t.z, height - t.z)), n = 14, at = (s, z) => { const q = [...p]; q[along] += s * t.len / 2; q[2] += z; return q; };
    S.face([at(-1, -h / 2), at(1, -h / 2), at(1, h / 2), at(-1, h / 2)], A(p, dir, -1), open > 0 ? day : night);
    for (let i = 0; i < n * (1 - open / 100); i++) S.rod(at(-0.97, h / 2 - (i + 0.5) * h / n), at(0.97, h / 2 - (i + 0.5) * h / n), white, 0.055);
    for (const [a, b, c, d] of [[-1, -1, 1, -1], [1, -1, 1, 1], [1, 1, -1, 1], [-1, 1, -1, -1]]) S.rod(at(a, b * h / 2), at(c, d * h / 2), frame, 0.04);
  } else if (t.kind === "fan") {
    S.tube([t.x, t.y, 0], [t.x, t.y, 0.04], 0.17, 0.16, dark, { sides: 14 });
    S.tube([t.x, t.y, 0.04], p, 0.018, 0.018, metal, { sides: 6 });
    S.tube(A(p, dir, -0.06), A(p, dir, 0.05), 0.2, 0.22, body, { sides: 16 });
    S.tube(A(p, dir, 0.05), A(p, dir, 0.07), 0.05, 0.05, white, { sides: 8 });
  } else if (t.kind === "air") {
    S.box(p, Solid.unit([dir[0], dir[1], 0]), side, up0, 0.2, 0.85, 0.28, white);
  } else if (t.pic === "light" || t.pic === "softbox") {
    S.stand(t.x, t.y, t.z - 0.05, metal);
    S.tube(A(p, dir, -0.2), A(p, dir, 0.02), 0.075, 0.075, body);
    if (t.pic === "light") S.tube(A(p, dir, 0.02), A(p, dir, 0.2), 0.08, 0.17, dark, { cap, sides: 14 });
    else S.tube(p, A(p, dir, 0.38), 0.1, 0.46, dark, { cap, sides: 4, turn: 0.5 });
  } else if (t.pic === "lamp") {
    if (t.z < 1.3) { S.tube([t.x, t.y, 0], [t.x, t.y, 0.04], 0.15, 0.14, dark, { sides: 14 }); S.tube([t.x, t.y, 0.04], p, 0.016, 0.016, metal, { sides: 6 }); }
    S.tube([t.x, t.y, t.z - 0.1], [t.x, t.y, t.z + 0.14], 0.19, 0.11, lit[0] || body, { sides: 14 });
  } else if (t.pic === "ceiling") {
    S.tube([t.x, t.y, height], p, 0.012, 0.012, metal, { sides: 5 });
    S.tube([t.x, t.y, t.z - 0.02], [t.x, t.y, t.z - 0.1], 0.08, 0.2, body, { cap, sides: 14 });
  } else if (t.kind === "camera" && t.worn) {
    const h = [t.x + dir[0] * 0.13, t.y + dir[1] * 0.13, t.z];
    S.box(h, dir, side, up, 0.06, 0.1, 0.07, dark);
    S.tube(A(h, dir, 0.03), A(h, dir, 0.05), 0.024, 0.024, body, { cap: glass, sides: 8 });
  } else if (t.kind === "camera") {
    S.stand(t.x, t.y, t.z - 0.06, metal);
    S.box(p, dir, side, up, 0.12, 0.19, 0.14, dark);
    S.box(A(p, up, 0.085), dir, side, up, 0.08, 0.08, 0.04, dark);
    S.tube(A(p, dir, 0.05), A(p, dir, 0.2), 0.055, 0.06, body, { cap: glass, sides: 12 });
  } else if (t.kind === "person") {      // nobody in particular: a round head, a body like a bean, and hands that float beside it
    const q = (s, f, z) => [t.x + side[0] * s + dir[0] * f, t.y + side[1] * s + dir[1] * f, z];
    for (const s of [-0.1, 0.1]) { S.tube(q(s, 0, 0.06), q(s, 0, 0.6), 0.062, 0.08, soft, { sides: 14 }); S.tube(q(s, -0.05, 0.045), q(s, 0.13, 0.045), 0.05, 0.045, soft, { sides: 10 }); }
    const bean = [[0.54, 0.1], [0.57, 0.145], [0.63, 0.168], [0.74, 0.175], [0.88, 0.174], [1.02, 0.17], [1.13, 0.158], [1.21, 0.132], [1.27, 0.09], [1.3, 0.04]];
    bean.slice(1).forEach(([z, r], i) => S.tube(q(0, 0, bean[i][0]), q(0, 0, z), bean[i][1], r, cloth, { sides: 28 }));
    for (const s of [-1, 1]) S.ball(q(s * 0.27, 0.07, 0.84), 0.062, soft);
    S.ball(q(0, 0, 1.52), 0.215, soft);
    for (const s of [-0.075, 0.075]) S.dot(q(s, 0.2, 1.55), q(0, 0, 1.52), 0.024, dark);      // which way they look
  }
}
