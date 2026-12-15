// Pohľad na hlavu: webkamera počítača, na ktorom beží prehliadač (napr. pri nahrávaní videa).
// Obraz sa zobrazuje len lokálne, na server sa nič neposiela. Voľba sa pamätá v localStorage.
"use strict";

(() => {
  const video = document.getElementById("hc-video");
  if (!video) return;
  const btn = document.getElementById("hc-btn");
  const sel = document.getElementById("hc-dev");
  const mirror = document.getElementById("hc-mirror");
  const msg = document.getElementById("hc-msg");
  const info = document.getElementById("hc-info");
  const KEY = "hlava.headcam";
  let cfg = {};
  try { cfg = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { /* predvolené */ }
  const save = () => localStorage.setItem(KEY, JSON.stringify(cfg));
  let stream = null;

  mirror.checked = !!cfg.mirror;
  video.classList.toggle("mirror", mirror.checked);
  mirror.addEventListener("change", () => {
    cfg.mirror = mirror.checked; save();
    video.classList.toggle("mirror", mirror.checked);
  });

  function stop() {
    stream?.getTracks().forEach(t => t.stop());
    stream = null;
    video.srcObject = null; video.hidden = true; msg.hidden = false;
    btn.textContent = "Zapnúť kameru";
    info.textContent = "";
  }

  async function listDevices() {
    const devs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "videoinput");
    sel.innerHTML = "";
    devs.forEach((d, i) => sel.add(new Option(d.label || `kamera ${i + 1}`, d.deviceId)));
    if (cfg.deviceId && devs.some(d => d.deviceId === cfg.deviceId)) sel.value = cfg.deviceId;
    sel.hidden = devs.length < 2;
  }

  const PREFER = /capture|hdmi|mirabox|elgato|cam link|usb video/i;

  // Plynulý obraz má prednosť pred rozlíšením. Pri USB 2.0 dá nekomprimovaný YUYV len 5–10 fps, preto min. 24 fps
  // (prinúti MJPG). Strop 30 fps a 720p: pri 1080p60 Firefox cez PipeWire nestíhal dekódovať a obraz zamŕzal;
  // box je na obrazovke aj tak menší ako 720p.
  // 720p60 → 720p50 → 30 fps (MiraBox dáva 60 aj 50 v MJPG): rýchle pohyby hlavy (žmurk) pri 30 fps občas
  // vypadli. Kamera bez 60/50 fps (napr. C920) prejde na ďalší režim.
  const MODES = [
    { width: { ideal: 1280, max: 1280 }, height: { ideal: 720, max: 720 }, frameRate: { min: 55, ideal: 60, max: 60 } },
    { width: { ideal: 1280, max: 1280 }, height: { ideal: 720, max: 720 }, frameRate: { min: 45, ideal: 50, max: 50 } },
    { width: { ideal: 1280, max: 1280 }, height: { ideal: 720, max: 720 }, frameRate: { min: 24, ideal: 30, max: 30 } },
    { width: { ideal: 1920 }, height: { ideal: 1080 }, frameRate: { min: 24, ideal: 30, max: 30 } },
    { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30 } },
  ];

  async function openCam(deviceId) {
    let err;
    for (const m of MODES) {
      const c = deviceId ? { ...m, deviceId: { exact: deviceId } } : m;
      try { return await navigator.mediaDevices.getUserMedia({ video: c, audio: false }); }
      catch (e) { err = e; if (e.name !== "OverconstrainedError") throw e; }
    }
    throw err;
  }

  function showInfo() {
    const s = stream?.getVideoTracks()[0]?.getSettings();
    info.textContent = s ? `${s.width}×${s.height} · ${Math.round(s.frameRate || 0)} fps` : "";
  }

  async function start(retry = false) {
    if (!navigator.mediaDevices?.getUserMedia) {
      msg.textContent = "Prehliadač nepovolí kameru (stránka musí byť cez https).";
      return;
    }
    stop();
    msg.textContent = "Zapínam kameru…";
    try {
      stream = await openCam(cfg.deviceId).catch(e => {
        if (!cfg.deviceId || e.name !== "OverconstrainedError" && e.name !== "NotFoundError") throw e;
        return openCam(null);                         // uložená kamera už neexistuje -> predvolená
      });
      if (!cfg.deviceId && !retry) {                  // prvé zapnutie: uprednostni záznamovú kartu (HDMI capture)
        const devs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "videoinput");
        const cur = stream.getVideoTracks()[0]?.getSettings().deviceId;
        const pick = devs.find(d => PREFER.test(d.label));
        if (pick && pick.deviceId !== cur) { cfg.deviceId = pick.deviceId; return start(true); }
      }
      video.srcObject = stream; video.hidden = false; msg.hidden = true;
      btn.textContent = "Vypnúť";
      showInfo();
      cfg.on = true;
      cfg.deviceId = stream.getVideoTracks()[0]?.getSettings().deviceId || cfg.deviceId;
      save();
      await listDevices();
    } catch (e) {
      stop();
      cfg.on = false; save();
      msg.textContent = e.name === "NotAllowedError" ? "Prístup ku kamere bol zamietnutý (povoľ ho v prehliadači)."
        : e.name === "NotFoundError" ? "Tento počítač nemá kameru."
        : e.name === "NotReadableError" ? "Kameru práve používa iný program (napr. ffplay/OBS) – zavri ho a skús znova." : `Kamera sa nezapla: ${e.message}`;
    }
  }

  btn.addEventListener("click", () => {
    if (stream) { stop(); cfg.on = false; save(); msg.textContent = "Kamera tohto počítača (obraz zostáva len v prehliadači)"; }
    else start();
  });
  sel.addEventListener("change", () => { cfg.deviceId = sel.value; save(); start(); });
  navigator.mediaDevices?.addEventListener?.("devicechange", () => { if (stream) listDevices(); });

  if (cfg.on) start();
})();
