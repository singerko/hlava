// Nastavenia: každá zmena sa hneď uloží (PUT /api/settings).
"use strict";

function toast(text) {
  const el = document.getElementById("toast");
  el.textContent = text; el.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => { el.hidden = true; }, 3000);
}

function flash(el, ok) {
  el.classList.remove("saved", "invalid");
  el.classList.add(ok ? "saved" : "invalid");
  if (ok) setTimeout(() => el.classList.remove("saved"), 900);
}

async function save(el, payload, errKey) {
  try {
    await api("PUT", "/api/settings", payload);
    flash(el, true);
  } catch (e) {
    flash(el, false);
    toast("Neuložené: " + (e.data?.errors?.[errKey] || e.message));
  }
}

function valueOf(el) {
  if (el.type === "checkbox") return el.checked;
  if (el.type === "number" || el.type === "range" || el.dataset.type === "int") return Number(el.value);
  return el.value;
}

document.querySelectorAll("[data-setting]").forEach(el => {
  const out = el.parentElement.querySelector("output");
  if (out) el.addEventListener("input", () => { out.textContent = el.value; });
  el.addEventListener("change", () => save(el, { [el.dataset.setting]: valueOf(el) }, el.dataset.setting));
});

document.querySelectorAll("[data-threshold]").forEach(el => {
  el.addEventListener("change", () => save(el, { thresholds: { [el.dataset.threshold]: Number(el.value) } }, "thresholds"));
});

document.getElementById("pw-form").addEventListener("submit", async ev => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api("POST", "/api/password", { old: f.old.value, new: f.new.value });
    f.reset(); toast("Heslo zmenené.");
  } catch (e) { toast(e.message); }
});

Live.connect();  // indikátor spojenia a upozornenia aj na tejto stránke

// ---------- jazykový model: zdroje ----------
document.querySelectorAll(".llm-src").forEach(box => {
  const sid = box.dataset.src;
  box.querySelectorAll("[data-field]").forEach(inp => inp.addEventListener("change", () =>
    save(inp, { llm_sources: { [sid]: { [inp.dataset.field]: inp.value } } }, "llm_sources")));
  box.querySelector("input[type=radio]").addEventListener("change", async ev => {
    document.querySelectorAll(".llm-src").forEach(b => b.classList.toggle("active", b === box));
    await save(ev.target, { llm_source: sid }, "llm_source");
  });
  box.querySelector("[data-act=test]").addEventListener("click", async ev => {
    const out = box.querySelector("[data-out]");
    ev.target.disabled = true; out.className = "small muted"; out.textContent = "Testujem… (prvá odpoveď môže trvať dlhšie)";
    try {
      const r = await api("POST", "/api/llm/test", { source: sid });
      box.querySelector("datalist").innerHTML = r.models.map(m => `<option value="${m.replace(/"/g, "&quot;")}">`).join("");
      if (r.ok) { out.className = "small ok"; out.textContent = `✔ ${r.model || "model"} · ${(r.ms / 1000).toFixed(1)} s: „${r.reply}“`; }
      else { out.className = "small err"; out.textContent = "✖ " + r.error; }
    } catch (e) { out.className = "small err"; out.textContent = "✖ " + e.message; }
    ev.target.disabled = false;
  });
  box.querySelector("[data-act=key]").addEventListener("click", async () => {
    const inp = box.querySelector("[data-key]");
    try {
      const r = await api("PUT", `/api/secrets/llm_key/${sid}`, { value: inp.value });
      inp.value = ""; inp.placeholder = r.set ? "••••••••" : "voliteľné";
      box.querySelector("[data-keystate]").textContent = r.set ? "(nastavený)" : "(nenastavený)";
      toast(r.set ? "Kľúč uložený (len na Pi, do prehliadača sa nevracia)." : "Kľúč zmazaný.");
    } catch (e) { toast(e.message); }
  });
});

// ---------- hlas (TTS) ----------
(async () => {
  const sel = document.getElementById("tts-voice"), info = document.getElementById("tts-info");
  if (!sel) return;
  try {
    const d = await api("GET", "/api/tts");
    if (!d.available) info.textContent = "Piper alebo hlas na Pi chýba (postup.txt).";
    const cur = sel.value;
    sel.innerHTML = (d.voices.length ? d.voices : [cur]).map(v =>
      `<option value="${v}" ${v === cur ? "selected" : ""}>${v}</option>`).join("");
  } catch (e) { info.textContent = e.message; }
  document.getElementById("tts-test").addEventListener("click", async () => {
    const out = document.querySelector('[data-setting="voice_output"]').value;
    if (out === "browser") Voice.unlock();
    info.textContent = "syntetizujem…";
    try {
      const d = await api("POST", "/api/tts/test", { text: document.getElementById("tts-text").value });
      if (d.wav) await Voice.play(d.wav);
      info.textContent = `syntéza ${d.ms} ms, dĺžka ${d.seconds} s` + (out === "pi" ? " (hrá reproduktor Pi)" : "");
    } catch (e) { info.textContent = "⚠ " + e.message; }
  });
})();

// ---------- internet: kľúč Brave Search API a test hľadania ----------
(() => {
  const save = document.getElementById("brave-save");
  if (!save) return;
  const inp = document.getElementById("brave-key"), state = document.getElementById("brave-state");
  const out = document.getElementById("internet-out");
  save.addEventListener("click", async () => {
    try {
      const r = await api("PUT", "/api/secrets/brave_key", { value: inp.value });
      inp.value = ""; inp.placeholder = r.set ? "••••••••" : "BSA…";
      state.textContent = r.set ? "(nastavený)" : "(nenastavený)";
      out.textContent = r.set ? "Kľúč uložený." : "Kľúč zmazaný.";
    } catch (e) { out.textContent = e.message; }
  });
  const oinp = document.getElementById("openai-key"), ostate = document.getElementById("openai-state");
  document.getElementById("openai-save").addEventListener("click", async () => {
    try {
      const r = await api("PUT", "/api/secrets/openai_key", { value: oinp.value });
      oinp.value = ""; oinp.placeholder = r.set ? "••••••••" : "sk-…";
      ostate.textContent = r.set ? "(nastavený)" : "(nenastavený)";
      out.textContent = r.set ? "Kľúč OpenAI uložený." : "Kľúč OpenAI zmazaný.";
    } catch (e) { out.textContent = e.message; }
  });
  const om = document.getElementById("openai-model");
  om.addEventListener("change", async () => {
    try { await api("PUT", "/api/settings", { openai_model: om.value }); out.textContent = "Model uložený."; }
    catch (e) { out.textContent = "✗ " + e.message; }
  });
  document.getElementById("internet-test").addEventListener("click", async () => {
    out.textContent = "Hľadám…";
    try {
      const r = await api("POST", "/api/internet/test");
      out.textContent = `✓ ${r.engine}: ${r.results.join(" · ")}`;
    } catch (e) { out.textContent = "✗ " + e.message; }
  });
})();

// ---------- zdroje informácií (MCP): zapnutie a skúška ----------
document.querySelectorAll("[data-tool]").forEach(el => {
  el.addEventListener("change", () => save(el, { tools: { [el.dataset.tool]: el.checked } }, "tools"));
});
document.querySelectorAll("[data-tool-test]").forEach(btn => {
  btn.addEventListener("click", async () => {
    const out = document.querySelector(`[data-tool-out="${btn.dataset.toolTest}"]`);
    out.hidden = false; out.textContent = "Zisťujem…";
    try {
      const r = await api("POST", `/api/tools/${btn.dataset.toolTest}/test`);
      out.textContent = r.text;
    } catch (e) { out.textContent = "✗ " + e.message; }
  });
});
