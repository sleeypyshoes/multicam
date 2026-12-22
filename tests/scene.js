// Painted stand-in pictures for the browser checks: a presenter at a desk, as a camera would send them (a vertical shot on its side)
async () => {
  const paint = (w, h) => { const c = new OffscreenCanvas(w, h), x = c.getContext('2d'), s = Math.min(w, h);
    const wall = x.createLinearGradient(0, 0, w, h); wall.addColorStop(0, '#6b7f8c'); wall.addColorStop(1, '#2d3942'); x.fillStyle = wall; x.fillRect(0, 0, w, h);
    x.fillStyle = '#e9c98a'; x.beginPath(); x.arc(w * .14, h * .3, s * .07, 0, 7); x.fill();
    x.fillStyle = '#4d3a2a'; x.fillRect(w * .76, h * .16, w * .2, h * .5);
    ['#b5533c', '#3c7a6b', '#c9a24b', '#54648f', '#8d4a6a'].forEach((k, i) => { x.fillStyle = k; x.fillRect(w * .775 + i * w * .034, h * .2, w * .026, h * .17); x.fillRect(w * .775 + (4 - i) * w * .034, h * .43, w * .026, h * .18); });
    const cx = w * .5, u = s / 100;
    x.fillStyle = '#27425e'; x.beginPath(); x.ellipse(cx, h * .5 + 42 * u, 29 * u, 34 * u, 0, 0, 7); x.fill();
    x.fillStyle = '#c98f6b'; x.fillRect(cx - 5 * u, h * .5 - 2 * u, 10 * u, 14 * u);
    x.fillStyle = '#d9a17c'; x.beginPath(); x.ellipse(cx, h * .5 - 12 * u, 11.5 * u, 15 * u, 0, 0, 7); x.fill();
    x.fillStyle = '#35251c'; x.beginPath(); x.ellipse(cx, h * .5 - 20 * u, 12.5 * u, 10 * u, 0, Math.PI, 0); x.fill();
    x.fillStyle = '#1d1d1d'; for (const d of [-4, 4]) { x.beginPath(); x.arc(cx + d * u, h * .5 - 12 * u, 1.1 * u, 0, 7); x.fill(); }
    x.strokeStyle = '#8d4b3c'; x.lineWidth = u; x.beginPath(); x.arc(cx, h * .5 - 7 * u, 4 * u, .4, 2.7); x.stroke();
    x.fillStyle = '#7a5a3f'; x.fillRect(0, h * .5 + 38 * u, w, h); x.fillStyle = '#f0ece4'; x.fillRect(cx + 16 * u, h * .5 + 31 * u, 6 * u, 8 * u);
    return c; };
  const side = (c) => { const o = new OffscreenCanvas(c.height, c.width), x = o.getContext('2d'); x.translate(0, c.width); x.rotate(-Math.PI / 2); x.drawImage(c, 0, 0); return o; };
  window.SCENES = { wide: paint(1920, 1080), tall: side(paint(1080, 1920)), open: paint(1620, 1080) };
  window.sceneOf = {};
  Player.prototype.decode = async function () { this.next = null; const now = performance.now(); this.frameAt = now; this.times = [...this.times.filter((t) => now - t < 3000), now];
    const want = SCENES[sceneOf[this.id] || 'wide']; if (this.src !== want) { this.src = want; const b = await createImageBitmap(want); this.bitmap?.close(); this.bitmap = b; } this.redraw(); };
  }
