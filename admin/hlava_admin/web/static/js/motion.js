// Pohyb hlavy: malý widget na Prehľade. Smery sú z pohľadu človeka oproti hlave (zrkadlo);
// os, ktorá sa hýbe naopak, sa otočí zaškrtnutím ⇄ (uloží sa do nastavení motion_flip).
"use strict";

(() => {
  const card = document.getElementById("motion");
  if (!card) return;
  const dot = document.getElementById("mo-dot");
  const neckBtn = document.getElementById("mo-neck");
  const logEl = document.getElementById("mo-log");
  const form = document.getElementById("mo-form");
  const cmdIn = document.getElementById("mo-cmd");
  const sliders = [...card.querySelectorAll("input[data-axis]")];
  const NECK_AXES = new Set(["Y", "N", "T"]);
  let flip = {};
  try { flip = JSON.parse(card.dataset.flip || "{}"); } catch { /* predvolené */ }
  let state = null, armingYaw = false;
  const warnEl = document.getElementById("mo-warn");
  let warnTimer = null;
  function warn(text) {
    warnEl.textContent = text; warnEl.hidden = false;
    clearTimeout(warnTimer); warnTimer = setTimeout(() => { warnEl.hidden = true; }, 5000);
  }
  const local = [];                 // naše príkazy a odpovede vo výpise

  // ---------- odosielanie: vždy len jeden príkaz naraz, posuvník posiela posledné hodnoty ----------
  let inFlight = false;
  const pending = new Map();        // os -> príkaz (posuvníky – stačí posledná hodnota)
  const queue = [];                 // tlačidlá a ručné príkazy (v poradí)
  async function pump() {
    if (inFlight) return;
    let cmd = queue.shift(), fromSlider = false;
    if (!cmd && pending.size) {
      const [k, v] = pending.entries().next().value;
      pending.delete(k); cmd = v; fromSlider = true;
    }
    if (!cmd) return;
    inFlight = true;
    try {
      const r = await api("POST", "/api/motion", { cmd });
      if (!r.ok || !fromSlider) note(`> ${cmd}  ${r.reply || "OK"}`);   // posuvníky len pri chybe
    } catch (e) { note(`> ${cmd}  ${e.message}`); }
    inFlight = false;
    pump();
  }
  function send(cmd, key) {
    if (key) pending.set(key, cmd); else queue.push(cmd);
    pump();
  }
  function note(line) {
    local.push(line);
    if (local.length > 20) local.shift();
    renderLog();
  }

  // ---------- os: hodnota z pohľadu človeka <-> hodnota pre Arduino ----------
  const FLIPPABLE = new Set(["Y", "E", "T"]);
  function toHead(ax, v) { return FLIPPABLE.has(ax) && flip[ax] ? -v : v; }

  sliders.forEach(sl => {
    const ax = sl.dataset.axis;
    const out = card.querySelector(`output[data-out="${ax}"]`);
    sl.addEventListener("pointerdown", () => { sl.dataset.drag = "1"; });
    ["pointerup", "pointercancel", "change"].forEach(ev => sl.addEventListener(ev, () => { delete sl.dataset.drag; }));
    sl.addEventListener("input", () => {
      out.textContent = sl.value;
      const neck = state?.neck || [];
      if (ax === "Y" && !neck[0] && !armingYaw) {          // otáčanie si servo zapne samo (ako G/R v Arduine)
        armingYaw = true;
        send("K 1");
        note("zapínam servo otáčania (K 1)");
      }
      if ((ax === "N" || ax === "T") && !(neck[1] && neck[2])) warn("Sklon a náklon potrebujú zapnutý krk – klikni na „krk: vypnutý“.");
      send(`${ax} ${Math.round(toHead(ax, +sl.value))}`, ax);
    });
    sl.addEventListener("dblclick", () => { sl.value = 0; sl.dispatchEvent(new Event("input")); });
  });

  card.querySelectorAll("button[data-cmd]").forEach(b => b.addEventListener("click", () => {
    let cmd = b.dataset.cmd;
    if (b.dataset.side && flip.lids) cmd = cmd === "BL" ? "BR" : "BL";
    send(cmd);
    if (cmd === "C") sliders.forEach(sl => { sl.value = 0; card.querySelector(`output[data-out="${sl.dataset.axis}"]`).textContent = "0"; });
  }));

  neckBtn.addEventListener("click", () => {
    const on = state?.neck?.some(Boolean);
    if (on && !confirm("Vypnúť serva krku? Hlava môže klesnúť.")) return;
    send(on ? "K 0" : "K 4");
  });

  card.querySelectorAll("input[data-flip]").forEach(cb => {
    cb.checked = !!flip[cb.dataset.flip];
    cb.addEventListener("change", async () => {
      flip = { ...flip, [cb.dataset.flip]: cb.checked };
      try { await api("PUT", "/api/settings", { motion_flip: flip }); } catch (e) { alert(e.message); }
      if (state) show(state);       // posuvníky ukážu hodnoty v novom smere
      animate();
    });
  });

  form.addEventListener("submit", ev => {
    ev.preventDefault();
    const c = cmdIn.value.trim();
    if (!c) return;
    send(c.toUpperCase());
    cmdIn.value = "";
  });

  // ---------- stav z Arduina ----------
  function renderLog() {
    const lines = [...(state?.log || []), ...local.slice(-6)];
    logEl.textContent = lines.slice(-16).join("\n");
    logEl.scrollTop = logEl.scrollHeight;
  }

  function show(m) {
    state = m;
    const ok = m.connected && m.ready;
    dot.className = "mo-dot " + (ok ? "ok" : m.connected ? "" : "err");
    dot.title = ok ? `Arduino pripojené (${m.port})` : (m.error || "Arduino sa pripája…");
    card.classList.toggle("off", !m.connected);
    const neck = (m.neck || []).filter(Boolean).length;
    if (m.neck?.[0]) armingYaw = false;
    neckBtn.textContent = neck === 3 ? "krk: zapnutý" : neck ? `krk: ${neck}/3` : "krk: vypnutý";
    neckBtn.classList.toggle("danger", neck > 0);
    neckBtn.title = neck ? "Vypnúť serva krku (K 0)" : "Zapnúť serva krku (K 4) – hlava sa vyrovná do stredu";
    sliders.forEach(sl => {
      const ax = sl.dataset.axis;
      const row = sl.closest(".mo-row");
      const need = ax === "Y" ? false : NECK_AXES.has(ax) && !(m.neck?.[1] && m.neck?.[2]);
      row.classList.toggle("muted", need);
      row.title = ax === "Y" && !m.neck?.[0] ? "Servo otáčania sa zapne samo pri pohnutí"
        : need ? "Krk je vypnutý – zapni ho tlačidlom krk" : "";
      if (sl.dataset.drag || pending.has(ax)) return;
      const t = m.targets || {};
      const v = ax === "L" ? (t.LR ?? 0) : toHead(ax, t[ax] ?? 0);     // toHead je sám sebe inverzný
      sl.value = Math.round(v);
      card.querySelector(`output[data-out="${ax}"]`).textContent = sl.value;
    });
    renderLog();
    if (m.blink && lastBlinkN !== null && m.blink.n !== lastBlinkN) { blinkAt = performance.now(); blinkCmd = m.blink.cmd; }
    if (m.blink) lastBlinkN = m.blink.n;
    animate();
  }


  // ---------- obrázok hlavy: očakávaná poloha (podľa cieľov, s vyhladením ako v Arduine) ----------
  // Hodnoty z pohľadu človeka oproti hlave: + = doprava (Y otočenie, E oči, T = pravá strana nižšie).
  const fig = document.getElementById("mo-fig");
  const FIG = (() => {
    if (!fig) return null;
    const NS = "http://www.w3.org/2000/svg";
    const el = (tag, attrs, parent = fig) => {
      const e = document.createElementNS(NS, tag);
      Object.entries(attrs).forEach(([k, v]) => e.setAttribute(k, v));
      parent.appendChild(e);
      return e;
    };
    const ORANGE = "#f07a1c", DARK = "#1f1f22", WHITE = "#f1ede6";
    const defs = el("defs", {});
    const clip = el("clipPath", { id: "mo-eyeclip" }, defs);
    el("circle", { cx: 0, cy: 0, r: 26 }, clip);
    // podstavec (nehýbe sa)
    el("rect", { x: 58, y: 158, width: 104, height: 38, rx: 10, fill: "#2a2b2e" });
    el("rect", { x: 54, y: 148, width: 112, height: 14, rx: 6, fill: "#b8bbbf" });
    el("rect", { x: 94, y: 134, width: 32, height: 18, rx: 2, fill: "#a5a9ae" });
    const neck = el("g", { class: "neck" });
    const plate = el("polygon", { fill: ORANGE }, neck);
    const servos = [0, 1].map(() => el("polygon", { fill: "#2c2c31", stroke: "#5b5b63", "stroke-width": 1 }, neck));
    const horns = [0, 1].map(() => el("circle", { r: 3.2, fill: "#555" }, neck));
    const bracket = el("polygon", { fill: "#2c2c31", stroke: "#5b5b63", "stroke-width": 1 }, neck);
    const legs = [0, 1].map(() => {
      el("line", { stroke: "#6a6a72", "stroke-width": 7, "stroke-linecap": "round" }, neck);       // obrys
      return el("line", { stroke: "#26262b", "stroke-width": 5, "stroke-linecap": "round" }, neck);
    });
    const platform = el("polygon", { fill: ORANGE }, neck);
    const eyes = [0, 1].map(() => {
      const g = el("g", {}, neck);
      el("circle", { r: 26, fill: WHITE }, g);
      const pupil = el("ellipse", { rx: 10, ry: 10, fill: DARK }, g);
      const inner = el("g", { "clip-path": "url(#mo-eyeclip)" }, g);
      const lid = el("rect", { x: -30, width: 60, fill: ORANGE }, inner);
      const low = el("rect", { x: -30, width: 60, height: 40, fill: ORANGE }, inner);  // spodné viečko (miska)
      el("circle", { r: 27, fill: "none", stroke: "#d86a12", "stroke-width": 2.5 }, g);
      return { g, pupil, lid, low };
    });
    const label = el("text", { x: 110, y: 12, "text-anchor": "middle" });
    return { neck, plate, servos, horns, legs, bracket, platform, eyes, label };
  })();

  const pose = { Y: 0, N: 0, T: 0, E: 0, LL: 0, LR: 0 };      // čo je nakreslené (vyhladené)
  let blinkAt = 0, blinkCmd = "", lastBlinkN = null, animating = false, lastT = 0;

  function figTargets() {
    const v = {};
    sliders.forEach(sl => { v[sl.dataset.axis] = +sl.value; });
    const t = state?.targets || {};
    let right = t.LR ?? 0, left = t.LL ?? 0;                    // Arduino: strany pri pohľade spredu
    if (flip.lids) [right, left] = [left, right];
    const L = sliders.find(s => s.dataset.axis === "L");
    if (L?.dataset.drag) right = left = +L.value;
    return { Y: v.Y || 0, N: v.N || 0, T: v.T || 0, E: v.E || 0, LR: right, LL: left };
  }

  function blinkAmount(side, now) {                          // 0..1, zatvorenie počas žmurknutia
    if (!blinkAt) return 0;
    const dt = (now - blinkAt) / 1000;
    if (dt > 0.32) return 0;
    let which = blinkCmd === "B" ? "both" : blinkCmd === "BR" ? "R" : "L";
    if (flip.lids && which !== "both") which = which === "R" ? "L" : "R";
    if (which !== "both" && which !== side) return 0;
    return dt < 0.12 ? dt / 0.12 : 1 - (dt - 0.12) / 0.2;
  }

  function draw(now) {
    const f = FIG;
    const cx = 110, th = pose.Y / 100 * 0.7, cos = Math.cos(th), sin = Math.sin(th);
    const roll = pose.T / 100 * 0.24, cr = Math.cos(roll), sr = Math.sin(roll);
    const py = 86 + pose.N / 100 * 20;
    const depthPlat = 16;
    // bod plošiny (relatívne k jej stredu) -> obrazovka: náklon, potom otočenie okolo zvislej osi
    const P = (x, y, depth = depthPlat) => {
      const rx = x * cr - y * sr, ry = x * sr + y * cr;
      return [cx + rx * cos + depth * sin, py + ry];
    };
    const B = (x, y) => [cx + x * cos, y];                    // spodná doska (os otáčania)
    const pts = a => a.map(p => p.map(n => n.toFixed(1)).join(",")).join(" ");
    f.plate.setAttribute("points", pts([B(-50, 118), B(50, 118), B(50, 138), B(-50, 138)]));
    [-1, 1].forEach((s, i) => {
      f.servos[i].setAttribute("points", pts([B(s * 12, 113), B(s * 42, 113), B(s * 42, 130), B(s * 12, 130)]));
      const h = B(s * 40, 126);
      f.horns[i].setAttribute("cx", h[0]); f.horns[i].setAttribute("cy", h[1]);
      const a = P(s * 34, 3);
      [f.legs[i].previousSibling, f.legs[i]].forEach(l => {
        l.setAttribute("x1", h[0]); l.setAttribute("y1", h[1]); l.setAttribute("x2", a[0]); l.setAttribute("y2", a[1]);
      });
    });
    f.bracket.setAttribute("points", pts([P(-12, 3), P(12, 3), P(12, 24), P(-12, 24)]));
    f.platform.setAttribute("points", pts([P(-60, -4), P(60, -4), P(60, 4), P(-60, 4)]));
    const rollDeg = roll * 180 / Math.PI;
    [-1, 1].forEach((s, i) => {
      const e = f.eyes[i];
      const [ex, ey] = P(s * 34, -30, 34);
      e.g.setAttribute("transform", `translate(${ex.toFixed(1)},${ey.toFixed(1)}) rotate(${rollDeg.toFixed(1)})`);
      const ox = Math.max(-1, Math.min(1, pose.E / 100 * 0.75 + sin * 0.5)) * 13;
      const oy = pose.N / 100 * 7;
      e.pupil.setAttribute("cx", ox.toFixed(1)); e.pupil.setAttribute("cy", oy.toFixed(1));
      e.pupil.setAttribute("rx", (10 * (1 - Math.abs(ox) / 13 * 0.3)).toFixed(1));
      const side = s < 0 ? "L" : "R";
      const lid = Math.min(1, (side === "R" ? pose.LR : pose.LL) / 100 + blinkAmount(side, now));
      // horné viečko ide dolu, spodné hore – stretnú sa v strede oka
      e.lid.setAttribute("y", -30);
      e.lid.setAttribute("height", (9 + lid * 21).toFixed(1));
      e.low.setAttribute("y", (17 - lid * 17).toFixed(1));
    });
    const neckOn = (state?.neck || []).some(Boolean);
    f.neck.classList.toggle("off", !!state && !neckOn);
    f.label.textContent = state?.seq ? `beží: ${state.seq}` : !state?.connected ? (state?.error === "Hlava nedostupná" ? "Hlava nedostupná" : "Arduino nepripojené") : !neckOn ? "krk vypnutý" : "";
  }

  function tick(now) {
    const dt = Math.min(0.1, (now - (lastT || now)) / 1000);
    lastT = now;
    const tg = figTargets(), k = 1 - Math.exp(-dt / 0.28);
    let moving = blinkAt && now - blinkAt < 340;
    for (const a in pose) {
      const d = tg[a] - pose[a];
      if (Math.abs(d) > 0.2) { pose[a] += d * k; moving = true; } else pose[a] = tg[a];
    }
    draw(now);
    if (moving) requestAnimationFrame(tick); else { animating = false; lastT = 0; }
  }
  function animate() {
    if (!FIG || animating) return;
    animating = true;
    requestAnimationFrame(tick);
  }
  sliders.forEach(sl => sl.addEventListener("input", animate));

  Live.on("motion", show);
  Live.on("conn", c => {
    if (c.web === false || c.senses === false) show({ ...(state || {}), connected: false, ready: false,
                                     error: c.web ? "služba senses nebeží" : "Hlava nedostupná" });
    else api("GET", "/api/motion").then(show).catch(() => {});
  });
  api("GET", "/api/motion").then(show).catch(() => {});
})();
