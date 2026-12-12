// Oscilogram ako vo WAV editore: obálka min/max, najnovšie vpravo, 100 bodov za sekundu.
"use strict";

class Oscilloscope {
  constructor(canvas, { windowS = 5, color = "#5aa9ff" } = {}) {
    this.canvas = canvas;
    this.color = color;
    this.autoZoom = true;
    this.setWindow(windowS);
    this.clipUntil = 0;
    this.enabled = false;
  }

  setWindow(sec) {
    this.n = Math.max(100, Math.round(sec * 100));
    this.min = new Float32Array(this.n);
    this.max = new Float32Array(this.n);
    this.head = 0;
  }

  clear() { this.min.fill(0); this.max.fill(0); this.dirty = true; }

  push(mins, maxs, clip) {
    for (let i = 0; i < mins.length; i++) {
      this.min[this.head] = mins[i];
      this.max[this.head] = maxs[i];
      this.head = (this.head + 1) % this.n;
    }
    if (clip) this.clipUntil = performance.now() + 1000;
    this.dirty = true;
  }

  draw() {
    const c = this.canvas, dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth, h = c.clientHeight;
    if (!w || !h) return 1;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
    }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const mid = h / 2;

    // automatický zoom podľa najväčšej amplitúdy v okne (min. 2 % plného rozsahu)
    let peak = 0;
    for (let i = 0; i < this.n; i++) peak = Math.max(peak, -this.min[i], this.max[i]);
    const zoom = this.autoZoom ? 1 / Math.max(peak * 1.1, 0.02) : 1;

    ctx.strokeStyle = "rgba(139,149,163,.25)";
    ctx.beginPath(); ctx.moveTo(0, mid + .5); ctx.lineTo(w, mid + .5); ctx.stroke();
    if (!this.enabled) return zoom;

    const clipping = performance.now() < this.clipUntil;
    ctx.fillStyle = clipping ? "#ef5350" : this.color;
    const perPx = this.n / w;
    for (let x = 0; x < w; x++) {
      const a = Math.floor(x * perPx), b = Math.max(a + 1, Math.floor((x + 1) * perPx));
      let lo = 0, hi = 0;
      for (let k = a; k < b; k++) {
        const idx = (this.head + k) % this.n;      // najstarší bod je na pozícii head
        if (this.min[idx] < lo) lo = this.min[idx];
        if (this.max[idx] > hi) hi = this.max[idx];
      }
      const y0 = mid - Math.min(1, hi * zoom) * (mid - 1);
      const y1 = mid - Math.max(-1, lo * zoom) * (mid - 1);
      ctx.fillRect(x, y0, 1, Math.max(1, y1 - y0));
    }
    return zoom;
  }
}
