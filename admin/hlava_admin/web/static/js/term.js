// Influencer režim Prehľadu (veľký terminál hlavy, malá kamera, pohľad na hlavu v rohu) a terminál
// (xterm.js ↔ /ws/term – jedna spoločná relácia bash na Pi). Režim sa pamätá v prehliadači,
// prepína ho 🎥 v hlavičke alebo krok scenára „režim: influencer“.
"use strict";

window.Influencer = (() => {
  const root = document.documentElement;
  const box = document.getElementById("term");
  const btn = document.getElementById("infl-toggle");
  const info = document.getElementById("term-info");
  const deskBox = document.getElementById("desk");
  const deskMsg = document.getElementById("desk-msg");
  const tabs = document.getElementById("term-tabs");
  let xt = null, fit = null, ws = null, retry = 0;
  let rfb = null, deskRetry = 0, view = localStorage.getItem("hlava.view") === "desk" ? "desk" : "term";

  // ---------- plocha (noVNC <-> /ws/vnc <-> wayvnc) ----------
  async function deskConnect() {
    if (rfb || !deskBox) return;
    const { default: RFB } = await import("/static/vendor/novnc/core/rfb.js");
    const proto = location.protocol === "https:" ? "wss" : "ws";
    deskMsg.hidden = false; deskMsg.textContent = "pripájam plochu…";
    rfb = new RFB(deskBox, `${proto}://${location.host}/ws/vnc`, { wsProtocols: ["binary"] });
    rfb.scaleViewport = true;
    rfb.resizeSession = false;
    rfb.background = "#0b0f14";
    rfb.addEventListener("connect", () => { deskRetry = 0; deskMsg.hidden = true; });
    rfb.addEventListener("disconnect", () => {
      rfb = null;
      deskMsg.hidden = false; deskMsg.textContent = "plocha nie je pripojená – skúšam znova…";
      if (on() && view === "desk") setTimeout(deskConnect, Math.min(8000, 1000 * ++deskRetry));
    });
  }

  // ružový krúžok tam, kam hlava klikne (súradnice plochy -> pozícia na zmenšenom obraze)
  function point(x, y, ms) {
    const cv = deskBox?.querySelector("canvas");
    if (!cv || !cv.width) return;
    const r = cv.getBoundingClientRect(), k = r.width / cv.width;
    const dot = document.createElement("div");
    dot.className = "spot desk-dot";
    dot.style.left = `${r.left + x * k - 28}px`;
    dot.style.top = `${r.top + y * (r.height / cv.height) - 28}px`;
    document.body.appendChild(dot);
    setTimeout(() => dot.remove(), ms || 1600);
  }

  function showView(v) {
    view = v === "desk" ? "desk" : "term";
    localStorage.setItem("hlava.view", view);
    tabs?.querySelectorAll(".tab").forEach(b => b.classList.toggle("on", b.dataset.view === view));
    if (box) box.hidden = view !== "term";
    if (deskBox) deskBox.hidden = view !== "desk";
    if (info) info.textContent = view === "desk" ? "plocha Pi" : "bash na Pi";
    if (view === "desk") deskConnect();
    else requestAnimationFrame(() => { try { fit?.fit(); } catch { /* skrytý */ } sendSize(); });
  }
  // súradnice plochy pod myšou (na písanie scenára: „plocha: klikni X Y“)
  deskBox?.addEventListener("mousemove", ev => {
    const cv = deskBox.querySelector("canvas");
    if (!cv || !cv.width || !info) return;
    const r = cv.getBoundingClientRect();
    const x = Math.round((ev.clientX - r.left) * cv.width / r.width), y = Math.round((ev.clientY - r.top) * cv.height / r.height);
    if (x >= 0 && y >= 0 && x <= cv.width && y <= cv.height) info.textContent = `plocha Pi · klikni ${x} ${y}`;
  });
  tabs?.addEventListener("click", ev => { const b = ev.target.closest(".tab"); if (b) showView(b.dataset.view); });

  function connect() {
    if (ws && ws.readyState <= 1) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/term`);
    ws.onopen = () => { retry = 0; if (info && view === "term") info.textContent = "bash na Pi"; sendSize(); };
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.t === "out") xt.write(m.d);
    };
    ws.onclose = ev => {
      if (ev.code === 4401) { location.href = "/login"; return; }
      if (info) info.textContent = "odpojené – pripájam…";
      if (on()) setTimeout(connect, Math.min(5000, 500 * ++retry));
    };
  }

  function sendSize() {
    if (ws?.readyState === 1 && xt) ws.send(JSON.stringify({ t: "resize", cols: xt.cols, rows: xt.rows }));
  }

  function start() {
    if (!box || !window.Terminal) return;
    if (!xt) {
      xt = new Terminal({
        fontSize: 16, fontFamily: "ui-monospace, 'DejaVu Sans Mono', monospace", cursorBlink: true,
        scrollback: 5000, theme: { background: "#0b0f14", foreground: "#d8dee9", cursor: "#7ee787" },
      });
      fit = new FitAddon.FitAddon();
      xt.loadAddon(fit);
      xt.open(box);
      xt.onData(d => { if (ws?.readyState === 1) ws.send(JSON.stringify({ t: "in", d })); });
      new ResizeObserver(() => { if (on()) { try { fit.fit(); } catch { /* skrytý */ } sendSize(); } }).observe(box);
    }
    connect();
    requestAnimationFrame(() => { try { fit.fit(); } catch { /* ešte bez rozmerov */ } sendSize(); });
  }

  const on = () => root.classList.contains("influencer");
  function set(mode) {
    const want = mode === "influencer";
    root.classList.toggle("influencer", want);
    localStorage.setItem("hlava.influencer", want ? "1" : "0");
    if (btn) btn.classList.toggle("on", want);
    if (want) { start(); showView(view); }
    window.dispatchEvent(new Event("resize"));
  }

  btn?.addEventListener("click", () => set(on() ? "normal" : "influencer"));
  if (on()) { btn?.classList.add("on"); start(); showView(view); }
  const ensure = v => { if (!on()) set("influencer"); if (view !== v) showView(v); };
  return { set, show: () => ensure("term"), desk: () => ensure("desk"), point, focus: () => xt?.focus() };
})();
