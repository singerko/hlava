// História rozhovorov: zoznam, hľadanie, prezeranie, zmazanie.
"use strict";

(() => {
  const list = document.getElementById("hist-list");
  const logEl = document.getElementById("hist-log");
  const q = document.getElementById("hist-q");
  const del = document.getElementById("hist-del");
  const title = document.getElementById("hist-title");
  const view = document.querySelector(".hist-view");
  const names = { user: view?.dataset.user || "Ty", assistant: view?.dataset.head || "Hlava" };
  let selected = null, timer = null;

  const fmtDate = ts => new Date(ts * 1000).toLocaleString("sk-SK", { day: "numeric", month: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const msgs = n => n === 1 ? "1 správa" : n < 5 ? `${n} správy` : `${n} správ`;

  async function loadList() {
    try {
      const d = await api("GET", "/api/chat/conversations?q=" + encodeURIComponent(q.value.trim()));
      document.getElementById("hist-count").textContent = d.items.length ? `${d.items.length}` : "";
      list.innerHTML = "";
      if (!d.items.length) { list.innerHTML = `<p class="muted">${q.value ? "Nič sa nenašlo." : "Zatiaľ žiadne rozhovory."}</p>`; return; }
      for (const c of d.items) {
        const b = document.createElement("button");
        b.className = "hist-item" + (c.id === selected ? " active" : "");
        b.dataset.id = c.id;
        b.textContent = c.title || "(bez otázky)";
        const m = document.createElement("span");
        m.className = "muted small";
        m.textContent = `${fmtDate(c.last || c.created)} · ${msgs(c.n)}${c.id === d.current ? " · aktuálny" : ""}`;
        b.appendChild(m);
        b.addEventListener("click", () => open(c));
        list.appendChild(b);
      }
    } catch (e) { list.innerHTML = ""; list.textContent = e.message; }
  }

  async function open(c) {
    selected = c.id;
    list.querySelectorAll(".hist-item").forEach(b => b.classList.toggle("active", +b.dataset.id === c.id));
    title.textContent = c.title || "Rozhovor";
    del.hidden = false;
    logEl.innerHTML = "";
    const d = await api("GET", `/api/chat/conversations/${c.id}`);
    for (const m of d.messages) {
      const el = document.createElement("div");
      el.className = `msg ${m.role}` + (m.model === "pripomienka" ? " reminder" : "");
      const who = document.createElement("span");
      who.className = "msg-who"; who.textContent = (names[m.role] || m.role) + ":";
      const body = document.createElement("span");
      body.className = "msg-body"; body.textContent = m.text;
      el.append(who, " ", body);
      if (m.external) el.append(" 🌐");
      if (m.sources?.length) {          // odkiaľ sú informácie z internetu
        const box = document.createElement("div");
        box.className = "msg-sources"; box.append("Zdroje: ");
        m.sources.forEach((src, i) => {
          const a = document.createElement("a");
          a.href = src.url; a.target = "_blank"; a.rel = "noopener noreferrer";
          let host = src.url; try { host = new URL(src.url).hostname.replace(/^www\./, ""); } catch { /* */ }
          a.textContent = `[${i + 1}] ${host}`; a.title = (src.title ? src.title + "\n" : "") + src.url;
          box.append(i ? " " : "", a);
        });
        el.appendChild(box);
      }
      el.title = fmtDate(m.created) + (m.role === "assistant"
        ? ` · ${m.model || "model"}${m.latency_ms != null ? ` · ${(m.latency_ms / 1000).toFixed(1)} s` : ""}${m.external ? " · externé" : ""}` : "");
      logEl.appendChild(el);
    }
  }

  del.addEventListener("click", async () => {
    if (!selected || !confirm("Naozaj zmazať tento rozhovor?")) return;
    try {
      await api("DELETE", `/api/chat/conversations/${selected}`);
      selected = null; del.hidden = true; title.textContent = "Vyber rozhovor"; logEl.innerHTML = "";
      loadList();
    } catch (e) { alert(e.message); }
  });
  q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(loadList, 250); });

  loadList();
})();
