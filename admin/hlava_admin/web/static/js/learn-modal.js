// Okno učenia: zmrazená snímka, výber rámčeka (klik na detekciu alebo vlastný obdĺžnik), názov.
"use strict";

const LearnModal = (() => {
  let el, img, cv, ctx, snap = null, sel = null, drag = null, onChange = () => {};

  function build() {
    el = document.createElement("div");
    el.className = "modal-back";
    el.hidden = true;
    el.innerHTML = `
      <div class="modal learn-modal" role="dialog" aria-label="Naučiť">
        <div class="card-head">
          <h2>📸 Naučiť – čo je na snímke?</h2>
          <button class="link" data-act="close" title="Zavrieť">✕</button>
        </div>
        <div class="learn-stage">
          <img alt="Zmrazená snímka">
          <canvas></canvas>
        </div>
        <p class="muted small learn-hint">Klikni na rámček (napr. „osoba“) alebo myšou nakresli vlastný obdĺžnik okolo predmetu.</p>
        <form class="learn-form">
          <input name="name" list="learn-names" placeholder="Názov, napr. Martin alebo môj hrnček" maxlength="60" autocomplete="off" required>
          <datalist id="learn-names"></datalist>
          <label><input type="radio" name="kind" value="person" checked> osoba</label>
          <label><input type="radio" name="kind" value="object"> predmet</label>
          <button class="primary" type="submit" disabled>Naučiť</button>
        </form>
        <div class="learn-msg small"></div>
        <div class="learn-foot">
          <button class="mini" data-act="new">Nová snímka</button>
          <span class="muted small">Tip: pridaj 3–5 snímok z rôznych uhlov a pri inom svetle.</span>
        </div>
      </div>`;
    document.body.appendChild(el);
    img = el.querySelector("img");
    cv = el.querySelector("canvas");
    ctx = cv.getContext("2d");
    el.addEventListener("click", ev => {
      const act = ev.target.dataset.act;
      if (act === "close" || ev.target === el) close();
      if (act === "new") ev.preventDefault(), snapshot();
    });
    document.addEventListener("keydown", ev => { if (ev.key === "Escape" && !el.hidden) close(); });
    img.addEventListener("load", draw);
    window.addEventListener("resize", draw);
    cv.addEventListener("pointerdown", ev => {
      const p = pt(ev); drag = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
      cv.setPointerCapture(ev.pointerId);
    });
    cv.addEventListener("pointermove", ev => { if (drag) { const p = pt(ev); drag.x1 = p.x; drag.y1 = p.y; draw(); } });
    cv.addEventListener("pointerup", ev => {
      if (!drag) return;
      const d = drag; drag = null;
      const w = Math.abs(d.x1 - d.x0), h = Math.abs(d.y1 - d.y0);
      if (w < 0.02 && h < 0.02) pickAt(d.x0, d.y0);
      else select({ box: [Math.min(d.x0, d.x1), Math.min(d.y0, d.y1), w, h], cls: null, label: "vlastný výber" });
    });
    el.querySelector("form").addEventListener("submit", save);
  }

  function pt(ev) {
    const r = cv.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)),
             y: Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height)) };
  }

  function pickAt(x, y) {
    const hits = (snap?.items || []).filter(it => x >= it.box[0] && x <= it.box[0] + it.box[2] && y >= it.box[1] && y <= it.box[1] + it.box[3]);
    hits.sort((a, b) => a.box[2] * a.box[3] - b.box[2] * b.box[3]);      // najmenší = najpresnejší
    if (hits.length) select(hits[0]); else { sel = null; draw(); updateForm(); }
  }

  function select(it) {
    sel = it;
    const form = el.querySelector("form");
    form.kind.value = it.cls === 0 ? "person" : (it.cls == null && form.kind.value === "person" ? "person" : "object");
    if (it.name && !form.name.value) form.name.value = it.name;
    draw(); updateForm(); form.name.focus();
  }

  function updateForm() {
    el.querySelector("button[type=submit]").disabled = !sel;
    el.querySelector(".learn-hint").textContent = sel
      ? `Vybraté: ${sel.name || sel.label}. Napíš, čo to je, a potvrď.`
      : "Klikni na rámček (napr. „osoba“) alebo myšou nakresli vlastný obdĺžnik okolo predmetu.";
  }

  function draw() {
    const w = img.clientWidth, h = img.clientHeight, dpr = window.devicePixelRatio || 1;
    if (!w) return;
    cv.width = w * dpr; cv.height = h * dpr; cv.style.width = w + "px"; cv.style.height = h + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.font = "13px system-ui, sans-serif";
    const box = (b, color, width, dash, text) => {
      ctx.setLineDash(dash); ctx.lineWidth = width; ctx.strokeStyle = color;
      ctx.strokeRect(b[0] * w, b[1] * h, b[2] * w, b[3] * h);
      if (text) {
        ctx.setLineDash([]);
        const tw = ctx.measureText(text).width + 8;
        ctx.fillStyle = color; ctx.fillRect(b[0] * w, Math.max(0, b[1] * h - 18), tw, 18);
        ctx.fillStyle = "#06121f"; ctx.fillText(text, b[0] * w + 4, Math.max(13, b[1] * h - 5));
      }
    };
    for (const it of snap?.items || []) {
      if (it === sel) continue;
      box(it.box, it.name ? "#6fd06f" : "rgba(90,169,255,.85)", 1.5, [5, 4], it.name || it.label);
    }
    if (sel) box(sel.box, "#ffd166", 3, [], sel.name || sel.label);
    if (drag) box([Math.min(drag.x0, drag.x1), Math.min(drag.y0, drag.y1), Math.abs(drag.x1 - drag.x0), Math.abs(drag.y1 - drag.y0)], "#ffd166", 2, [4, 3]);
  }

  function msg(text, cls = "") {
    const m = el.querySelector(".learn-msg"); m.className = "learn-msg small " + cls; m.textContent = text;
  }

  async function loadNames() {
    try {
      const d = await api("GET", "/api/known");
      el.querySelector("#learn-names").innerHTML = d.items.map(i => `<option value="${escapeAttr(i.name)}">`).join("");
    } catch { /* nevadí */ }
  }

  async function snapshot() {
    sel = null; updateForm(); msg("Robím snímku…");
    try {
      img.style.visibility = "hidden";
      snap = await api("POST", "/api/learn/snapshot");
      img.onload = () => { img.style.visibility = ""; draw(); };
      img.src = `/api/learn/snapshot/${snap.id}.jpg`;
      const persons = snap.items.filter(i => i.cls === 0).length;
      const n = snap.items.length;
      const cnt = n === 1 ? "je 1 rámček" : n < 5 ? `sú ${n} rámčeky` : `je ${n} rámčekov`;
      msg(n ? `Na snímke ${cnt}${persons ? `, z toho ${persons}× osoba` : ""}.` : "Detekcia na snímke nič nenašla – nakresli rámček sám.");
      if (!snap.models.face) msg("Chýbajú modely tváre na Pi – osoby sa učiť nedajú.", "err");
      if (persons === 1 && snap.items.length >= 1) select(snap.items.find(i => i.cls === 0));
    } catch (e) { msg(e.message, "err"); }
  }

  async function save(ev) {
    ev.preventDefault();
    if (!sel || !snap) return;
    const form = ev.target, btn = form.querySelector("button[type=submit]");
    btn.disabled = true; msg("Učím sa…");
    try {
      const r = await api("POST", "/api/learn/add", {
        snapshot: snap.id, box: sel.box, name: form.name.value, kind: form.kind.value, cls: sel.cls ?? null,
      });
      msg(`✔ Naučené: ${r.name} (${r.examples} ${r.examples === 1 ? "príklad" : r.examples < 5 ? "príklady" : "príkladov"})` +
          (r.examples < 3 ? " – pridaj ešte snímku z iného uhla (Nová snímka)." : "."), "ok");
      sel.name = r.name; sel = null; draw(); updateForm(); loadNames(); onChange();
    } catch (e) { msg(e.message, "err"); btn.disabled = false; }
  }

  function escapeAttr(s) { return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

  function open(opts = {}) {
    if (!el) build();
    onChange = opts.onChange || (() => {});
    el.querySelector("form").reset();
    el.hidden = false;
    loadNames();
    snapshot();
  }
  function close() { el.hidden = true; snap = null; sel = null; }
  // pri zatvorení okna sa popis scény rozbehne sám (po 2 min od poslednej snímky)

  return { open };
})();
