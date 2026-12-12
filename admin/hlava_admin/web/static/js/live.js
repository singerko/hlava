// Spoločné: WebSocket /ws/live s automatickým znovupripojením, API pomocníci.
"use strict";

const Live = {
  handlers: {},
  ws: null,
  on(type, fn) { (this.handlers[type] ??= []).push(fn); },
  emit(msg) { (this.handlers[msg.t] || []).forEach(fn => fn(msg)); },
  connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/live`);
    this.ws = ws;
    ws.onopen = () => setConn("web", true);
    ws.onmessage = ev => { try { this.emit(JSON.parse(ev.data)); } catch (e) { console.error(e); } };
    ws.onclose = ev => {
      setConn("web", false);
      if (ev.code === 4401) { location.href = "/login"; return; }
      setTimeout(() => this.connect(), 2000);
    };
    clearInterval(this._ping);
    this._ping = setInterval(() => { if (ws.readyState === 1) ws.send("ping"); }, 25000);
  },
};

const connState = { web: null, senses: null };      // null = ešte nevieme (načítava sa)
function setConn(part, ok) {
  connState[part] = ok;
  const el = document.getElementById("conn");
  if (!el) return;
  if (!connState.web) { el.textContent = "odpojené"; el.className = "pill crit"; }
  else if (connState.senses === false) { el.textContent = "senses nedostupné"; el.className = "pill warn"; }
  else { el.textContent = "pripojené"; el.className = "pill ok"; }
  document.body.classList.toggle("offline", !connState.web);       // údaje na stránke sú staré
  Live.emit({ t: "conn", ...connState });
}
Live.on("senses", m => setConn("senses", m.ok));

async function api(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 401) { location.href = "/login"; throw new Error("neprihlásený"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { const err = new Error(data.detail || res.statusText); err.data = data; err.status = res.status; throw err; }
  return data;
}

function showAlerts(list) {
  const el = document.getElementById("alerts");
  if (!el) return;
  if (list && list.length) { el.textContent = "⚠ " + list.join(" · "); el.hidden = false; }
  else el.hidden = true;
}
Live.on("status", m => showAlerts(m.alerts));
