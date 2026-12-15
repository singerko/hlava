// Prehrávanie reči hlavy v prehliadači (reproduktor počítača): fronta viet bez medzier,
// Stop, a obálka zvuku do oscilogramu „hlas“ (rovnako ako pri zosilňovači Pi).
"use strict";

const Voice = (() => {
  let ctx = null, nextTime = 0, items = [], raf = 0, onIdle = () => {};

  function unlock() {          // AudioContext sa smie spustiť len po kliknutí/klávese
    if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)();
    if (ctx.state === "suspended") ctx.resume();
    return ctx;
  }

  function envelope(buf) {     // min/max za každých 10 ms -> 100 bodov/s ako oscilogram zo senses
    const data = buf.getChannelData(0), step = Math.max(1, Math.round(buf.sampleRate / 100));
    const n = Math.ceil(data.length / step), mins = new Float32Array(n), maxs = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      let lo = 0, hi = 0;
      for (let k = i * step, e = Math.min(data.length, k + step); k < e; k++) {
        const v = data[k]; if (v < lo) lo = v; if (v > hi) hi = v;
      }
      mins[i] = lo; maxs[i] = hi;
    }
    return { mins, maxs };
  }

  function osc() { return typeof oscs !== "undefined" ? oscs.out : null; }

  function setSpeaking(on) {
    const row = document.querySelector('.osc-row[data-src="out"]');
    if (row) {
      row.classList.toggle("speaking", on);
      const txt = row.querySelector(".osc-text");
      if (txt && on) { txt.textContent = "hovorí (prehliadač)"; txt.className = "osc-text ok"; }
      if (txt && !on) { txt.textContent = "ticho"; txt.className = "osc-text muted"; }
    }
    const o = osc();
    if (o && on) o.enabled = true;
  }

  function tick() {
    raf = 0;
    if (!ctx) return;
    const now = ctx.currentTime, o = osc();
    for (const it of items) {
      const due = Math.min(it.env.mins.length, Math.floor((now - it.start) * 100));
      if (due > it.pushed && o) {
        o.push(it.env.mins.subarray(it.pushed, due), it.env.maxs.subarray(it.pushed, due), false);
        it.pushed = due;
      }
    }
    items = items.filter(it => it.pushed < it.env.mins.length || now < it.end);
    if (items.length) raf = requestAnimationFrame(tick);
    else { setSpeaking(false); onIdle(); }
  }

  // Prehliadač pustí zvuk až po kliknutí/klávese na stránke (aj po jej obnovení). Scenár z konzoly
  // alebo pripomienka môžu prísť skôr – vtedy sa reč zahodí (nehrala by naraz neskôr) a ukáže sa výzva.
  function blocked() {
    let el = document.getElementById("audio-blocked");
    if (!el) {
      el = document.createElement("button");
      el.id = "audio-blocked"; el.type = "button";
      el.textContent = "🔇 Prehliadač blokuje zvuk hlavy – klikni sem (alebo kamkoľvek na stránku)";
      el.addEventListener("click", () => { unlock(); el.hidden = true; });
      document.body.appendChild(el);
    }
    el.hidden = false;
  }
  for (const ev of ["pointerdown", "keydown"]) {
    document.addEventListener(ev, () => {
      if (!ctx || ctx.state !== "running") unlock();
      const el = document.getElementById("audio-blocked");
      if (el) el.hidden = true;
    }, { capture: true });
  }

  // Vety sa dekódujú asynchrónne – kratšia by sa dekódovala skôr a predbehla dlhšiu predchádzajúcu.
  // Preto idú cez jednu frontu v poradí, ako prišli; stop() zahodí aj tie, čo sa ešte dekódujú.
  let chain = Promise.resolve(), gen = 0;
  function play(b64) {
    const g = gen;
    const p = chain.then(() => g === gen ? playNow(b64, g) : undefined);
    chain = p.catch(() => {});
    return p;
  }

  async function playNow(b64, g) {
    const c = unlock();
    if (c.state !== "running") { blocked(); return; }
    const bytes = Uint8Array.from(atob(b64), ch => ch.charCodeAt(0));
    const buf = await c.decodeAudioData(bytes.buffer);
    if (g !== gen) return;                     // medzitým Stop
    const src = c.createBufferSource();
    src.buffer = buf;
    src.connect(c.destination);
    const start = Math.max(c.currentTime + 0.05, nextTime);
    src.start(start);
    nextTime = start + buf.duration;
    items.push({ src, start, end: nextTime, env: envelope(buf), pushed: 0 });
    setSpeaking(true);
    if (!raf) raf = requestAnimationFrame(tick);
  }

  function stop() {
    gen++;
    for (const it of items) { try { it.src.stop(); } catch { /* už skončil */ } }
    items = []; nextTime = 0;
    if (raf) cancelAnimationFrame(raf), raf = 0;
    setSpeaking(false);
  }

  const busy = () => items.length > 0;
  return { unlock, play, stop, busy, set onIdle(fn) { onIdle = fn; } };
})();
