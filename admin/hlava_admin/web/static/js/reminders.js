// Pripomienky: prehľad čakajúcich a prebehnutých, mazanie, odstránenie duplicít.
"use strict";

(() => {
  const pendingEl = document.getElementById("rem-pending");
  const doneEl = document.getElementById("rem-done");
  const dedupe = document.getElementById("rem-dedupe");
  const clear = document.getElementById("rem-clear");

  const pad = n => String(n).padStart(2, "0");
  function when(ts) {
    const d = new Date(ts * 1000), now = new Date();
    const time = `${d.getHours()}:${pad(d.getMinutes())}`;
    const day = new Date(d); day.setHours(0, 0, 0, 0);
    const today = new Date(now); today.setHours(0, 0, 0, 0);
    const diff = Math.round((day - today) / 86400000);
    return diff === 0 ? `dnes ${time}` : diff === 1 ? `zajtra ${time}` : diff === -1 ? `včera ${time}`
      : `${d.getDate()}. ${d.getMonth() + 1}. ${time}`;
  }
  function left(sec) {
    if (sec <= 0) return "teraz";
    if (sec < 60) return `o ${Math.round(sec)} s`;
    if (sec < 3600) return `o ${Math.round(sec / 60)} min`;
    const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    return `o ${h} h${m ? ` ${m} min` : ""}`;
  }

  function row(r, now, pending) {
    const el = document.createElement("div");
    el.className = "rem" + (r.duplicate ? " dup" : "");
    const t = document.createElement("div");
    t.className = "rem-when";
    t.textContent = when(r.due);
    if (pending) {
      const l = document.createElement("span");
      l.className = "muted small"; l.textContent = " · " + left(r.due - now);
      t.appendChild(l);
    }
    const body = document.createElement("div");
    body.className = "rem-text"; body.textContent = r.text;
    el.append(t, body);
    if (r.duplicate) {
      const d = document.createElement("span");
      d.className = "tag warn"; d.textContent = "duplicita";
      el.appendChild(d);
    }
    if (pending) {
      const del = document.createElement("button");
      del.className = "mini danger"; del.textContent = "Zmazať";
      del.addEventListener("click", async () => {
        try { await api("DELETE", `/api/reminders/${r.id}`); load(); } catch (e) { alert(e.message); }
      });
      el.appendChild(del);
    }
    return el;
  }

  async function load() {
    try {
      const d = await api("GET", "/api/reminders");
      pendingEl.innerHTML = ""; doneEl.innerHTML = "";
      if (!d.pending.length) pendingEl.innerHTML = '<p class="muted">Žiadne čakajúce pripomienky.</p>';
      d.pending.forEach(r => pendingEl.appendChild(row(r, d.now, true)));
      if (!d.done.length) doneEl.innerHTML = '<p class="muted">Zatiaľ nič.</p>';
      d.done.forEach(r => doneEl.appendChild(row(r, d.now, false)));
      dedupe.hidden = !d.duplicates;
      dedupe.textContent = `Zmazať duplicity (${d.duplicates})`;
      clear.hidden = !d.done.length;
    } catch (e) { pendingEl.textContent = e.message; }
  }

  dedupe.addEventListener("click", async () => {
    try { await api("POST", "/api/reminders/dedupe"); load(); } catch (e) { alert(e.message); }
  });
  clear.addEventListener("click", async () => {
    if (!confirm("Vymazať zoznam prebehnutých pripomienok?")) return;
    try { await api("DELETE", "/api/reminders"); load(); } catch (e) { alert(e.message); }
  });
  load();
  setInterval(load, 15000);        // „o X min“ sa priebežne aktualizuje
})();
