// Stránka Učenie: zoznam naučeného, hľadanie, zabudnutie, premenovanie, mazanie príkladov.
"use strict";

const listEl = document.getElementById("known-list");
const qEl = document.getElementById("known-q");
const kindEl = document.getElementById("known-kind");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function when(ts) {
  if (!ts) return "ešte nie";
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "práve teraz";
  if (s < 3600) return `pred ${Math.round(s / 60)} min`;
  if (s < 86400) return `pred ${Math.round(s / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString("sk-SK");
}

async function load() {
  try {
    const d = await api("GET", `/api/known?q=${encodeURIComponent(qEl.value.trim())}&kind=${kindEl.value}`);
    document.getElementById("known-count").textContent = `${d.items.length} ${d.items.length === 1 ? "položka" : d.items.length < 5 && d.items.length ? "položky" : "položiek"}`;
    if (!d.models.face) listEl.insertAdjacentHTML("beforebegin", "");
    if (!d.items.length) {
      listEl.innerHTML = `<p class="muted">${qEl.value || kindEl.value ? "Nič sa nenašlo." : "Zatiaľ nič naučené. Klikni na „📸 Naučiť nové“."}</p>`;
      return;
    }
    listEl.innerHTML = d.items.map(it => `
      <div class="known-item" data-id="${it.id}">
        <div class="known-head">
          <span class="known-name">${esc(it.name)}</span>
          <span class="tag">${it.kind === "person" ? "osoba" : "predmet"}</span>
          <span class="muted small">${it.n} ${it.n === 1 ? "príklad" : it.n < 5 ? "príklady" : "príkladov"} · naučené ${when(it.created)} · naposledy videné ${when(it.last_seen)}</span>
          ${it.n < 3 ? '<span class="small warn-text">málo príkladov</span>' : ""}
          <span class="known-actions">
            <button class="mini" data-act="rename">Premenovať</button>
            <button class="mini danger" data-act="forget">Zabudnúť</button>
          </span>
        </div>
        <div class="known-thumbs">
          ${it.examples.map(ex => `
            <figure data-ex="${ex.id}">
              <img loading="lazy" src="/api/known/example/${ex.id}.jpg" alt="príklad">
              <button class="thumb-del" data-act="del-ex" title="Odstrániť tento príklad">✕</button>
            </figure>`).join("")}
        </div>
      </div>`).join("");
  } catch (e) {
    listEl.innerHTML = `<p class="err">${esc(e.message)}</p>`;
  }
}

listEl.addEventListener("click", async ev => {
  const act = ev.target.dataset.act;
  if (!act) return;
  const item = ev.target.closest(".known-item");
  const id = item.dataset.id, name = item.querySelector(".known-name").textContent;
  try {
    if (act === "forget") {
      if (!confirm(`Naozaj zabudnúť „${name}“? Zmažú sa aj všetky príklady.`)) return;
      await api("DELETE", `/api/known/${id}`);
    } else if (act === "rename") {
      const nn = prompt(`Nový názov pre „${name}“ (ak už existuje, zlúčia sa):`, name);
      if (!nn || nn.trim() === name) return;
      await api("POST", `/api/known/${id}/rename`, { name: nn });
    } else if (act === "del-ex") {
      const fig = ev.target.closest("figure");
      const last = item.querySelectorAll("figure").length === 1;
      if (!confirm(last ? `Je to posledný príklad – „${name}“ sa tým zabudne. Pokračovať?` : "Odstrániť tento príklad?")) return;
      await api("DELETE", `/api/known/example/${fig.dataset.ex}`);
    }
    load();
  } catch (e) { alert(e.message); }
});

let t;
qEl.addEventListener("input", () => { clearTimeout(t); t = setTimeout(load, 200); });
kindEl.addEventListener("change", load);
document.getElementById("learn-new").addEventListener("click", () => LearnModal.open({ onChange: load }));
document.getElementById("recognition").addEventListener("change", ev =>
  api("PUT", "/api/settings", { recognition: ev.target.checked }).catch(e => alert(e.message)));
for (const k of ["face_match", "object_match"]) {
  const inp = document.getElementById(k), out = document.getElementById(k + "_v");
  inp.addEventListener("input", () => { out.textContent = Number(inp.value).toFixed(2); });
  inp.addEventListener("change", () => api("PUT", "/api/settings", { [k]: Number(inp.value) }).catch(e => alert(e.message)));
}
load();

// ---------- opravy slovenčiny ----------
const corrList = document.getElementById("corr-list");
const corrQ = document.getElementById("corr-q");
async function loadCorr() {
  try {
    const d = await api("GET", `/api/corrections?q=${encodeURIComponent(corrQ.value.trim())}`);
    const active = ["scene", "chat"].flatMap(k =>      // vzory sa vyberajú zvlášť pre popis scény a pre chat
      d.items.filter(c => c.kind === k && c.use_prompt && c.source).slice(0, d.examples).map(c => c.id));
    document.getElementById("corr-count").textContent = `${d.items.length} opráv · ako vzor sa používa ${active.length}`;
    corrList.innerHTML = d.items.length ? d.items.map(c => `
      <div class="corr" data-id="${c.id}">
        <div class="corr-bad">✖ ${esc(c.model_text)}</div>
        <div class="corr-good">✔ ${esc(c.corrected)}</div>
        <div class="corr-meta muted small">
          <span class="tag">${c.kind === "chat" ? "chat" : "popis scény"}</span>
          ${when(c.created)}${c.model ? " · " + esc(c.model) : ""}
          ${active.includes(c.id) ? '<span class="tag known">vzor v zadaní</span>' : ""}
          <label><input type="checkbox" data-act="prompt" ${c.use_prompt ? "checked" : ""}> používať ako vzor</label>
          <button class="mini danger" data-act="del">Zmazať</button>
        </div>
      </div>`).join("") : `<p class="muted">${corrQ.value ? "Nič sa nenašlo." : "Zatiaľ žiadne opravy."}</p>`;
  } catch (e) { corrList.innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}
corrList.addEventListener("click", async ev => {
  const act = ev.target.dataset.act; if (!act) return;
  const id = ev.target.closest(".corr").dataset.id;
  try {
    if (act === "del") { if (!confirm("Zmazať túto opravu?")) return; await api("DELETE", `/api/corrections/${id}`); }
    if (act === "prompt") await api("PATCH", `/api/corrections/${id}`, { use_prompt: ev.target.checked });
    loadCorr();
  } catch (e) { alert(e.message); }
});
let tc; corrQ.addEventListener("input", () => { clearTimeout(tc); tc = setTimeout(loadCorr, 200); });
document.getElementById("llm_examples").addEventListener("change", ev =>
  api("PUT", "/api/settings", { llm_examples: Number(ev.target.value) }).then(loadCorr).catch(e => alert(e.message)));
loadCorr();
