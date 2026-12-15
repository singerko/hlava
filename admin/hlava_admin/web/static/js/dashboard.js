// Dashboard: panel stavu so sparklinami, zariadenia (checkboxy), prázdne oscilogramy.
"use strict";

const HISTORY_MAX = 300;               // 10 min pri 2 s
const history = [];
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

const fmt = {
  num: (v, d = 1) => (v === null || v === undefined) ? "—" : Number(v).toFixed(d),
  uptime(s) {
    if (s == null) return "—";
    const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
  },
  yes: ok => ok ? "OK" : "nie",
};

function setK(key, text) {
  document.querySelectorAll(`[data-k="${key}"]`).forEach(el => { el.textContent = text; });
}

// ---------- sparkline ----------
function drawSpark(canvas, values) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== w * dpr) { canvas.width = w * dpr; canvas.height = h * dpr; }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const pts = values.filter(v => v !== null && v !== undefined);
  if (pts.length < 2) return;
  let lo = Math.min(...pts), hi = Math.max(...pts);
  if (hi - lo < 1e-6) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.15; lo -= pad; hi += pad;
  const n = values.length;
  const x = i => (HISTORY_MAX - n + i) / (HISTORY_MAX - 1) * w;
  const y = v => h - (v - lo) / (hi - lo) * h;
  ctx.beginPath();
  let started = false;
  values.forEach((v, i) => {
    if (v === null || v === undefined) { started = false; return; }
    if (!started) { ctx.moveTo(x(i), y(v)); started = true; } else ctx.lineTo(x(i), y(v));
  });
  ctx.strokeStyle = css("--accent");
  ctx.lineWidth = 1.5;
  ctx.stroke();
}

function redrawSparks() {
  document.querySelectorAll("canvas.spark").forEach(c => {
    drawSpark(c, history.map(p => p[c.dataset.series]));
  });
}

// ---------- stav ----------
function renderStatus(s) {
  const lv = s.levels || {};
  document.querySelectorAll("[data-level]").forEach(el => {
    el.classList.remove("ok", "warn", "crit");
    const l = lv[el.dataset.level];
    if (l) el.classList.add(l);
  });
  setK("cpu_temp", fmt.num(s.cpu_temp));
  setK("cpu_pct", fmt.num(s.cpu_pct, 0));
  setK("load", s.load ? s.load.map(v => v.toFixed(2)).join(" / ") : "—");
  setK("ram", s.ram ? `${s.ram.used.toFixed(1)} / ${s.ram.total.toFixed(1)} GB` : "—");
  setK("swap", s.ram ? `${s.ram.swap.toFixed(2)} GB` : "—");
  setK("ext5v", fmt.num(s.power?.ext5v, 2));
  setK("watts", fmt.num(s.power?.watts, 1));
  setK("freq", s.freq_mhz ?? "—");
  const th = s.throttled || {};
  setK("throttled", th.now?.length ? th.now.join(", ") : "OK");
  setK("throttled_boot", th.since_boot?.length ? "od štartu: " + th.since_boot.join(", ") : "od štartu bez problémov");
  const h = s.hailo || {};
  setK("hailo_temp", h.temp ? h.temp.map(t => t.toFixed(1)).join(" / ") : "—");
  setK("hailo_info", h.ok
    ? `${h.arch || "Hailo"} · FW ${h.fw || "?"} · ${h.loaded?.length ? "využíva: " + h.loaded.join(", ") : "nevyužité"}`
    : (h.error ? "chyba: " + h.error : "nenájdené"));
  setK("ip", s.ip || "—");
  setK("wifi", s.wifi_dbm != null ? `${s.wifi_dbm} dBm` : "—");
  setK("disk", fmt.num(s.disk_free_gb, 1));
  setK("uptime", fmt.uptime(s.uptime_s));
  const hw = s.hw || {};
  setK("hw_camera", hw.camera ? (hw.camera.ok ? (hw.camera.info || "OK") : "nenájdená") : "—");
  setK("hw_sound", hw.sound_card ? fmt.yes(hw.sound_card.ok) : "—");
  setK("hw_arduino", hw.arduino ? (hw.arduino.ok ? "pripojené" : "nepripojené") : "—");
  const cam = document.getElementById("camera-hw");
  if (cam && hw.camera) cam.textContent = hw.camera.ok ? `Kamera nájdená: ${hw.camera.info || ""}` : "Kamera nenájdená";

  const cores = document.getElementById("cores");
  if (cores && s.per_core) {
    cores.innerHTML = s.per_core.map(p => `<span style="height:${Math.max(p, 4)}%" title="${p} %"></span>`).join("");
  }
  lastStatusAt = Date.now();
  lastStatusTime = new Date((s.ts || Date.now() / 1000) * 1000).toLocaleTimeString("sk-SK");
  refreshStale();
}

// ---------- staré údaje: Pi/web nedostupný, senses nebeží alebo dlho neprišiel stav ----------
let lastStatusAt = 0, lastStatusTime = "", staleSince = "";
function refreshStale() {
  const why = connState.web === false ? "Hlava nedostupná" : connState.senses === false ? "senses nedostupné"
    : lastStatusAt && Date.now() - lastStatusAt > 15000 ? "žiadne nové údaje" : "";
  const card = document.querySelector(".card.status");
  const upd = document.getElementById("st-updated");
  if (!card || !upd) return;
  if (why && !staleSince) staleSince = new Date().toLocaleTimeString("sk-SK");
  if (!why) staleSince = "";
  card.classList.toggle("stale", !!why);
  upd.classList.toggle("st-stale", !!why);
  upd.textContent = why ? `${why} od ${staleSince}` + (lastStatusTime ? ` · posledné údaje ${lastStatusTime}` : "")
    : lastStatusTime ? "aktualizované " + lastStatusTime : "—";
}
Live.on("conn", refreshStale);
setInterval(refreshStale, 3000);

Live.on("history", m => { history.length = 0; history.push(...m.items); redrawSparks(); });
Live.on("status", s => {
  renderStatus(s);
  history.push({
    cpu_temp: s.cpu_temp, cpu_pct: s.cpu_pct, load: s.load?.[0], ram: s.ram?.used,
    watts: s.power?.watts, hailo_temp: s.hailo?.temp ? Math.max(...s.hailo.temp) : null,
  });
  while (history.length > HISTORY_MAX) history.shift();
  redrawSparks();
});

// ---------- zariadenia ----------
function renderDevices(devs) {
  for (const [name, d] of Object.entries(devs)) {
    document.querySelectorAll(`.dev[data-dev="${name}"]`).forEach(el => {
      const cb = el.querySelector("input");
      if (document.activeElement !== cb) cb.checked = d.enabled;
      el.classList.toggle("err", !!d.error);
      el.classList.toggle("on", d.enabled && !d.error);
      el.querySelector(".dev-state").textContent =
        d.error ? "chyba: " + d.error : d.enabled ? (d.active ? "zapnuté" : "zapína sa…") : "vypnuté";
    });
    document.querySelectorAll(`.osc-row[data-dev="${name}"]`).forEach(row => {
      const on = d.enabled && !d.error;
      row.classList.toggle("off", !on);
      const osc = oscs[row.dataset.src];
      if (osc) { osc.enabled = on; if (!on) osc.clear(); }
      if (!on) {
        row.querySelector(".osc-text").textContent = d.error ? "chyba: " + d.error : "vypnuté";
        row.querySelector(".osc-text").className = "osc-text muted";
        row.querySelector(".lvl-bar").style.width = "0";
      }
      if (name === "speaker") { const b = document.getElementById("test-tone"); if (b) b.disabled = !on; }
    });
  }
}
Live.on("devices", m => renderDevices(m.devices));

document.querySelectorAll(".dev input").forEach(cb => {
  cb.addEventListener("change", async () => {
    const name = cb.closest(".dev").dataset.dev;
    cb.disabled = true;
    try {
      const res = await api("POST", "/api/devices", { device: name, enabled: cb.checked });
      renderDevices(res.devices);
      if (res.warning) alert(res.warning);
    } catch (e) {
      cb.checked = !cb.checked;
      alert("Nepodarilo sa zmeniť zariadenie: " + e.message);
    } finally { cb.disabled = false; }
  });
});

window.addEventListener("resize", redrawSparks);
Live.connect();

// ---------- kamera ----------
const camImg = document.getElementById("cam-img");
const camInfo = document.getElementById("cam-info");
const detList = document.getElementById("det-list");
const detCb = document.getElementById("detection");
let camState = {};
let lastDet = { items: [], active: false };

function renderCamInfo() {
  if (!camInfo) return;
  const c = camState;
  if (!c.running) { camInfo.textContent = c.error ? "chyba: " + c.error : "kamera vypnutá"; return; }
  let t = `${c.fps || 0} fps · ${c.rotation}°`;
  if (c.detection) t += lastDet.active && c.infer_ms != null ? ` · detekcia ${c.infer_ms} ms` : " · detekcia sa spúšťa…";
  camInfo.textContent = t;
}

function renderDetections(d) {
  lastDet = d;
  if (!detList) return;
  if (d.error) { detList.innerHTML = `<span class="err">${escapeHtml(d.error)}</span>`; return; }
  if (!d.active) { detList.innerHTML = ""; return; }
  // naučené mená ukazuj vždy; ostatné len pri zapnutej „detekcii objektov“
  const items = d.visible === false ? d.items.filter(it => it.name) : d.items;
  if (!items.length) { detList.innerHTML = d.visible === false ? "" : '<span class="muted">nič nerozpoznané</span>'; return; }
  // zoskup podľa názvu: „osoba ×2 (85 %)“; naučené mená zvlášť (zelené)
  const groups = {};
  for (const it of items) {
    const key = it.name || it.label;
    const g = groups[key] ??= { n: 0, best: 0, known: !!it.name };
    g.n++; g.best = Math.max(g.best, it.name ? it.sim : it.score);
  }
  detList.innerHTML = Object.entries(groups)
    .sort((a, b) => b[1].known - a[1].known)
    .map(([label, g]) => `<span class="tag${g.known ? " known" : ""}" ${g.known ? 'title="naučené – podobnosť"' : ""}>${g.known ? "★ " : ""}${escapeHtml(label)}${g.n > 1 ? " ×" + g.n : ""} <b>${Math.round(g.best * 100)} %</b></span>`)
    .join("");
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

Live.on("camera", m => { camState = m; renderCamInfo(); renderFocus(); });
Live.on("status", s => { if (s.camera) { camState = s.camera; renderCamInfo(); renderFocus(); } });

// ---------- ostrenie kamery (LensPosition v dioptriach: 0 = nekonecno, 10 = 10 cm) ----------
const focusRange = document.getElementById("cam-focus");
const focusVal = document.getElementById("cam-focus-val");
const focusAuto = document.getElementById("cam-focus-auto");
let focusDragging = false, focusTimer = null, focusSent = 0;

function focusLabel(d) {
  if (d < 0) return "auto";
  if (d < 0.05) return "∞";
  const cm = 100 / d;
  return cm >= 100 ? (cm / 100).toFixed(1).replace(".", ",") + " m" : Math.round(cm) + " cm";
}

function renderFocus() {
  if (!focusRange) return;
  const c = camState;
  const none = c.running && c.focus_max == null;     // kamera bez ostrenia
  focusRange.disabled = focusAuto.disabled = none;
  if (none) { focusVal.textContent = "—"; return; }
  if (c.focus_max) focusRange.max = c.focus_max;
  if (focusDragging || c.focus == null) return;
  if (c.focus >= 0) focusRange.value = c.focus;
  focusVal.textContent = focusLabel(c.focus);
  focusAuto.classList.toggle("on", c.focus < 0);
}

async function sendFocus(v) {
  try { await api("PUT", "/api/settings", { camera_focus: v }); }
  catch (e) { focusVal.textContent = "chyba"; console.warn("ostrenie:", e); }
}

if (focusRange) {
  // pocas tahania posielaj najviac ~4× za sekundu, na konci vzdy presnu hodnotu
  focusRange.addEventListener("input", () => {
    focusDragging = true;
    const v = +focusRange.value;
    focusVal.textContent = focusLabel(v);
    focusAuto.classList.remove("on");
    clearTimeout(focusTimer);
    const wait = Math.max(0, 250 - (Date.now() - focusSent));
    focusTimer = setTimeout(() => { focusSent = Date.now(); sendFocus(+focusRange.value); }, wait);
  });
  focusRange.addEventListener("change", () => {
    clearTimeout(focusTimer);
    focusSent = Date.now();
    sendFocus(+focusRange.value).finally(() => { focusDragging = false; });
  });
  focusAuto.addEventListener("click", () => {
    focusVal.textContent = "auto";
    focusAuto.classList.add("on");
    sendFocus(-1);
  });
}
Live.on("detections", renderDetections);

// stream sa po výpadku spojenia znovu pripojí
if (camImg) {
  camImg.addEventListener("error", () => setTimeout(() => { camImg.src = "/stream/camera.mjpg?t=" + Date.now(); }, 2000));
  Live.on("senses", m => { if (m.ok) camImg.src = "/stream/camera.mjpg?t=" + Date.now(); });
}

if (detCb) {
  detCb.addEventListener("change", async () => {
    detCb.disabled = true;
    try {
      await api("PUT", "/api/settings", { detection: detCb.checked });
    } catch (e) {
      detCb.checked = !detCb.checked;
      alert("Nepodarilo sa prepnúť detekciu: " + e.message);
    } finally { detCb.disabled = false; }
  });
}

// ---------- zvuk / oscilogramy ----------
const OSC_WINDOW_S = window.HLAVA?.oscWindow || 5;
const oscs = {};
document.querySelectorAll(".osc-row").forEach(row => {
  oscs[row.dataset.src] = new Oscilloscope(row.querySelector("canvas.osc"), {
    windowS: OSC_WINDOW_S,
    color: row.dataset.src === "out" ? css("--ok") : css("--accent"),
  });
});
const SILENCE_DB = -70;

function renderLevel(src, d) {
  const row = document.querySelector(`.osc-row[data-src="${src}"]`);
  if (!row) return;
  const pct = Math.max(0, Math.min(100, (d.rms_db + 70) / 70 * 100));   // -70..0 dBFS
  const bar = row.querySelector(".lvl-bar");
  bar.style.width = pct + "%";
  bar.className = "lvl-bar" + (d.clip ? " crit" : d.peak_db > -6 ? " warn" : "");
  const txt = row.querySelector(".osc-text");
  let state, cls;
  if (d.clip) { state = "PREBUDENÉ"; cls = "clip"; }
  else if (d.rms_db > SILENCE_DB) { state = src === "out" ? "hovorí" : "signál"; cls = "sig"; }
  else { state = src === "out" ? "ticho" : "ticho – mikrofón nepripojený?"; cls = "muted"; }
  txt.textContent = `${d.rms_db.toFixed(0)} dBFS · špička ${d.peak_db.toFixed(0)} · ${state}`;
  txt.className = "osc-text " + cls;
}

Live.on("audio", m => {
  for (const [src, d] of Object.entries(m.sources)) {
    const o = oscs[src];
    if (!o || !o.enabled) continue;
    o.push(d.min, d.max, d.clip);
    renderLevel(src, d);
  }
});
Live.on("speaking", m => {
  document.querySelector('.osc-row[data-src="out"]')?.classList.toggle("speaking", m.value);
});

(function frame() {
  for (const o of Object.values(oscs)) if (o.dirty || o.enabled) { o.draw(); o.dirty = false; }
  requestAnimationFrame(frame);
})();

const srcSel = document.getElementById("audio-source");
srcSel?.addEventListener("change", async () => {
  try { await api("PUT", "/api/settings", { audio_source: srcSel.value }); }
  catch (e) { alert("Nepodarilo sa zmeniť zdroj: " + e.message); }
});
const vol = document.getElementById("volume"), volOut = document.getElementById("volume-out");
vol?.addEventListener("input", () => { volOut.textContent = vol.value; });
vol?.addEventListener("change", async () => {
  try { await api("PUT", "/api/settings", { volume: Number(vol.value) }); }
  catch (e) { alert("Nepodarilo sa nastaviť hlasitosť: " + e.message); }
});
document.getElementById("test-tone")?.addEventListener("click", async ev => {
  try { await api("POST", "/api/audio/test_tone"); }
  catch (e) { alert(e.message); }
});

// ---------- čo kamera vidí ----------
const sceneText = document.getElementById("scene-text");
const sceneMeta = document.getElementById("scene-meta");
let lastScene = null, sceneStatus = {};

function ago(ts) {
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  return s < 60 ? `pred ${s} s` : `pred ${Math.round(s / 60)} min`;
}

let fixing = false;          // počas opravy sa text v boxe neprepisuje
function renderScene() {
  if (!sceneText || fixing) return;
  const on = document.getElementById("scene-enabled")?.checked;
  const camOn = camState.running;
  sceneText.classList.toggle("busy", !!sceneStatus.busy && on && camOn);
  if (!on) { sceneText.textContent = "Popis scény je vypnutý."; sceneText.classList.add("off"); sceneMeta.textContent = ""; return; }
  if (!camOn) { sceneText.textContent = "Kamera je vypnutá."; sceneText.classList.add("off"); sceneMeta.textContent = ""; return; }
  sceneText.classList.remove("off");
  if (!lastScene || !lastScene.text) { sceneText.textContent = "Čakám na prvý popis…"; sceneMeta.textContent = ""; return; }
  sceneText.textContent = lastScene.text;
  let meta = `${lastScene.engine_label}${lastScene.translated ? " + " + (lastScene.llm || "jazykový model") : ""} · ${(lastScene.ms / 1000).toFixed(1)} s · ${ago(lastScene.ts)}`;
  if (lastScene.translating) meta += " · prekladám do slovenčiny…";
  else if (lastScene.text_en && !lastScene.translated) meta += " · po anglicky (jazykový model nedostupný – Nastavenia)";
  document.getElementById("scene-fix-open").hidden = !lastScene.translated;
  sceneText.title = lastScene.translated ? "Pôvodne (VLM): " + lastScene.text_en : "";
  sceneText.classList.toggle("en", !!lastScene.text_en && !lastScene.translated);
  if (sceneStatus.engine === "auto" && !sceneStatus.vlm_available && lastScene.engine !== "vlm") meta += " · VLM model sa ešte sťahuje";
  sceneMeta.innerHTML = escapeHtml(meta) + (lastScene.error ? ` · <span class="err">${escapeHtml(lastScene.error)}</span>` : "");
}

Live.on("scene", m => { lastScene = m; renderScene(); });
Live.on("status", s => { if (s.scene) { sceneStatus = s.scene; renderScene(); } });
setInterval(renderScene, 1000);

for (const [id, key, conv] of [["scene-enabled", "scene_enabled", el => el.checked],
                               ["scene-engine", "scene_engine", el => el.value],
                               ["scene-interval", "scene_interval_s", el => Number(el.value)]]) {
  document.getElementById(id)?.addEventListener("change", async ev => {
    try { await api("PUT", "/api/settings", { [key]: conv(ev.target) }); renderScene(); }
    catch (e) { alert("Nepodarilo sa uložiť: " + e.message); }
  });
}
document.getElementById("scene-now")?.addEventListener("click", async () => {
  try { await api("POST", "/api/scene/now"); sceneStatus.busy = true; renderScene(); }
  catch (e) { alert(e.message); }
});

// ---------- učenie ----------
document.getElementById("learn-open")?.addEventListener("click", () => {
  if (!camState.running) { alert("Kamera je vypnutá – zapni ju v Zariadeniach."); return; }
  LearnModal.open();
});

// ---------- oprava slovenčiny v popise scény ----------
const fixForm = document.getElementById("scene-fix");
let fixOf = null;
document.getElementById("scene-fix-open")?.addEventListener("click", () => {
  if (!lastScene?.translated) return;
  fixing = true; fixOf = { ...lastScene };
  fixForm.corrected.value = fixOf.text;
  fixForm.hidden = false; sceneText.hidden = true;
  fixForm.corrected.focus();
});
function closeFix() { fixing = false; fixForm.hidden = true; sceneText.hidden = false; renderScene(); }
fixForm?.addEventListener("click", ev => { if (ev.target.dataset.act === "cancel") closeFix(); });
fixForm?.addEventListener("submit", async ev => {
  ev.preventDefault();
  try {
    await api("POST", "/api/corrections", { kind: "scene", source: fixOf.text_en, model_text: fixOf.text,
                                            corrected: fixForm.corrected.value, model: fixOf.llm });
    lastScene = { ...fixOf, text: fixForm.corrected.value.trim() };
    closeFix();
    document.getElementById("scene-meta").insertAdjacentHTML("beforeend", ' · <span class="ok">✔ oprava uložená</span>');
  } catch (e) { alert(e.message); }
});

document.getElementById("llm-source")?.addEventListener("change", async ev => {
  try { await api("PUT", "/api/settings", { llm_source: ev.target.value }); await api("POST", "/api/scene/now"); }
  catch (e) { alert("Nepodarilo sa prepnúť: " + e.message); }
});
