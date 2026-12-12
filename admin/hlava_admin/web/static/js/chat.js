// Chat s hlavou: WebSocket /ws/chat, priebežná odpoveď, Stop, nový rozhovor, oprava odpovede.
"use strict";

(() => {
  const log = document.getElementById("chat-log");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-text");
  const sendBtn = document.getElementById("chat-send");
  if (!log || !form) return;

  const card = log.closest(".chat");
  const names = { user: card?.dataset.user || "Ty", assistant: card?.dataset.head || "Hlava" };
  const speakEl = document.getElementById("chat-speak");
  let ws = null, busy = false, cur = null;   // cur = práve generovaná odpoveď {el, body, question}
  let generating = false, speechPending = false, pendingReminders = [], pendingMotion = "";   // stav: model píše / reč sa ešte syntetizuje

  function refreshBusy() { setBusy(generating || speechPending || Voice.busy()); }
  Voice.onIdle = refreshBusy;
  // reproduktor vypnutý v Zariadeniach = hlava nehovorí ani cez prehliadač
  Live.on("devices", m => {
    if (!speakEl || !m.devices?.speaker) return;
    const on = m.devices.speaker.enabled;
    speakEl.disabled = !on;
    speakEl.parentElement.title = on ? "Hlava odpovie aj hlasom (výstup podľa Nastavení: prehliadač alebo reproduktor Pi)"
                                     : "Reproduktor je vypnutý – zapni ho v Zariadeniach";
    if (!on) Voice.stop();
  });
  const netEl = document.getElementById("chat-internet");
  netEl?.addEventListener("change", () => {
    api("PUT", "/api/settings", { internet: netEl.checked }).catch(e => { netEl.checked = !netEl.checked; alert(e.message); });
  });

  speakEl?.addEventListener("change", () => {
    if (speakEl.checked) Voice.unlock(); else Voice.stop();
    api("PUT", "/api/settings", { speak: speakEl.checked }).catch(e => alert(e.message));
  });

  const fmtMs = ms => ms == null ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
  const scrollDown = () => { log.scrollTop = log.scrollHeight; };

  // Kompaktný riadok „meno: text“; podrobnosti (model, čas) sú v bublinke po prejdení myšou.
  function bubble(role, text) {
    log.querySelector(".chat-empty")?.remove();
    const el = document.createElement("div");
    el.className = `msg ${role}`;
    const who = document.createElement("span");
    who.className = "msg-who";
    who.textContent = (names[role] || role) + ":";
    const body = document.createElement("span");
    body.className = "msg-body";
    body.textContent = text || "";
    el.append(who, " ", body);
    log.appendChild(el);
    scrollDown();
    return { el, body };
  }

  // Dlhá odpoveď (recept, kód, zoznam) – hlava ju nečíta, ukáže sa v bloku na čítanie; kód s tlačidlom Kopírovať.
  const isWritten = t => /```/.test(t) || t.split("\n").filter(l => l.trim()).length >= 4 || t.length > 700;
  function outify(b) {
    const text = b.body.textContent;
    if (!isWritten(text) || b.body.classList.contains("out")) return;
    b.body.classList.add("out");
    b.body.title = "dlhá odpoveď – hlava ju nečíta; nahlas: „prečítaj mi to“ (alebo suroviny / postup)";
    if (!/```/.test(text)) return;
    b.body.textContent = "";
    const re = /```([\w+-]*)\n?([\s\S]*?)(?:```|$)/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) b.body.append(text.slice(last, m.index).replace(/\n+$/, "\n"));
      const pre = document.createElement("pre");
      pre.className = "code";
      const code = document.createElement("code");
      code.textContent = m[2].replace(/\n$/, "");
      const copy = document.createElement("button");
      copy.type = "button"; copy.className = "mini copy"; copy.textContent = "📋";
      copy.title = m[1] ? `Kopírovať (${m[1]})` : "Kopírovať";
      copy.onclick = () => navigator.clipboard?.writeText(code.textContent)
        .then(() => { copy.textContent = "✓"; setTimeout(() => { copy.textContent = "📋"; }, 1200); });
      pre.append(copy, code);
      b.body.append(pre);
      last = re.lastIndex;
    }
    if (last < text.length) b.body.append(text.slice(last).replace(/^\n+/, "\n"));
  }

  function clocks(b, times) {      // ⏰ na konci odpovede = požiadavka spracovaná ako pripomienka
    for (const at of times || []) {
      const r = document.createElement("span");
      r.className = "msg-remind"; r.textContent = ` ⏰ ${at}`;
      r.title = `naplánovaná pripomienka – hlava sa ozve o ${at} (prehľad: Pripomienky)`;
      b.body.after(r);
    }
  }

  function status(b, text) {       // priebežný stav: 🔎 hľadám… / 🔗 čítam…
    let s = b.el.querySelector(".msg-status");
    if (!text) { s?.remove(); return; }
    if (!s) { s = document.createElement("span"); s.className = "msg-status"; b.body.before(s); }
    s.textContent = text + " ";
  }

  function sourcesBox(b, list) {   // odkiaľ sú informácie z internetu
    b.el.querySelector(".msg-sources")?.remove();
    if (!list || !list.length) return;
    const box = document.createElement("div");
    box.className = "msg-sources";
    box.append(list.some(s => s.kind !== "search") ? "Zdroje: " : "");
    list.forEach((s, i) => {
      let host = s.url;
      try { host = new URL(s.url).hostname.replace(/^www\./, ""); } catch { /* nechaj celú adresu */ }
      const a = document.createElement("a");
      a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer";
      // odkaz na vyhľadávanie (recept/návod s obrázkami), nie zdroj odpovede
      a.textContent = s.kind === "search" ? `🔎 ${s.title || "hľadať na internete"}` : `[${i + 1}] ${host}`;
      a.title = (s.title ? s.title + "\n" : "") + s.url;
      if (i) box.append(" ");
      box.appendChild(a);
    });
    b.el.appendChild(box);
  }

  function meta(b, m) {
    const parts = [m.model, m.first_ms != null && `prvé slovo ${fmtMs(m.first_ms)}`,
                   m.ms != null && `spolu ${fmtMs(m.ms)}`, m.external ? "externé (mimo domácej siete)" : "lokálne",
                   m.stopped && "zastavené"].filter(Boolean);
    b.el.title = parts.join(" · ");
    b.el.querySelectorAll(".msg-tools").forEach(x => x.remove());
    const tools = document.createElement("span");
    tools.className = "msg-tools";
    if (m.external) {   // povinné: viditeľné, že obsah odišiel mimo Pi
      const ext = document.createElement("span");
      ext.className = "ext"; ext.textContent = " 🌐"; ext.title = "externý model – otázka odišla mimo domácej siete";
      tools.appendChild(ext);
    }
    if (m.id && m.question) {
      const fix = document.createElement("button");
      fix.className = "mini fix"; fix.textContent = "✎"; fix.title = "Opraviť odpoveď (uloží sa ako vzor na dotrénovanie)";
      fix.addEventListener("click", () => openFix(b, m));
      tools.appendChild(fix);
    }
    b.el.appendChild(tools);
  }

  function openFix(b, m) {
    if (b.el.querySelector(".chat-fix")) return;
    const f = document.createElement("form");
    f.className = "chat-fix";
    const ta = document.createElement("textarea");
    ta.rows = 3; ta.value = b.body.textContent.replace(/ …$/, "");
    const bar = document.createElement("div");
    bar.className = "scene-fix-bar";
    bar.innerHTML = `<span class="muted small">Oprav odpoveď tak, ako by mala znieť.</span>
      <button type="button" class="mini">Zrušiť</button><button class="mini primary">Uložiť opravu</button>`;
    f.append(ta, bar);
    b.el.appendChild(f);
    ta.focus();
    bar.querySelector("button[type=button]").addEventListener("click", () => f.remove());
    f.addEventListener("submit", async ev => {
      ev.preventDefault();
      try {
        await api("POST", "/api/corrections", { kind: "chat", source: m.question,
          model_text: b.body.textContent.replace(/ …$/, ""), corrected: ta.value, model: m.model,
          message_id: m.id });
        const old = b.body.textContent;          // rovnaké odpovede v rozhovore sa opravili tiež
        log.querySelectorAll(".msg.assistant .msg-body").forEach(x => { if (x.textContent === old) x.textContent = ta.value; });
        b.body.textContent = ta.value;
        f.remove();
        b.el.querySelector(".msg-tools")?.append(" ✔");
      } catch (e) { bar.querySelector(".muted").textContent = e.message; }
    });
  }

  function setBusy(on) {
    busy = on;
    sendBtn.textContent = on ? "■ Stop" : "Odoslať";
    sendBtn.classList.toggle("danger", on);
    sendBtn.type = on ? "button" : "submit";
  }

  function render(messages) {
    log.innerHTML = "";
    if (!messages.length) {
      log.innerHTML = `<p class="muted small chat-empty">Napíš hlave otázku – napr. „Čo vidíš?“ alebo „Kto je pred tebou?“</p>`;
      return;
    }
    let lastQ = null;
    for (const m of messages) {
      const b = bubble(m.role, m.text);
      if (m.role === "user") lastQ = m.text;
      else if (m.model === "pripomienka") { b.el.classList.add("reminder"); b.el.title = "pripomienka"; }
      else { outify(b); meta(b, { ...m, ms: m.latency_ms, question: lastQ }); clocks(b, m.remind_at); sourcesBox(b, m.sources); }
    }
  }

  async function load() {
    try { render((await api("GET", "/api/chat")).messages); } catch { /* nevadí */ }
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/chat`);
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.t === "hello") {                   // po nasadení novej verzie sa stránka sama obnoví
        if (window.HLAVA_V && m.v !== window.HLAVA_V) {
          const reload = () => (busy || input.value.trim()) ? setTimeout(reload, 2000) : location.reload();
          reload();
        }
      } else if (m.t === "start") {        // nová odpoveď: ⏰/🤖 z predchádzajúcej sa neprenášajú (napr. vety scenára)
        pendingReminders = []; pendingMotion = "";
        if (cur) cur.body.classList.add("typing");
      } else if (m.t === "web" && cur) {
        status(cur, m.msg);
      } else if (m.t === "token" && cur) {
        status(cur, "");
        cur.body.classList.remove("typing");
        cur.body.textContent += m.text;
        scrollDown();
      } else if (m.t === "done") {
        if (cur) {
          status(cur, "");
          cur.body.classList.remove("typing");
          if (!cur.body.textContent) cur.el.remove();
          else {
            if (m.text) cur.body.textContent = m.text;    // server opravil zacyklený text
            if (m.stopped) cur.body.textContent += " …";
            outify(cur);
            meta(cur, { ...m, question: cur.question });
            clocks(cur, pendingReminders);
            if (pendingMotion) {
              const r = document.createElement("span");
              r.className = "msg-remind"; r.textContent = " 🤖"; r.title = `pohyb hlavy: ${pendingMotion}`;
              cur.body.after(r);
            }
            sourcesBox(cur, m.sources);
          }
        }
        cur = null; generating = false; refreshBusy();
      } else if (m.t && m.t.startsWith("scenario")) {
        scenarioEvent(m);
      } else if (m.t === "motion_set") {        // hlava sa pohla podľa príkazu z chatu
        pendingMotion = m.desc;
      } else if (m.t === "reminder_set") {     // spätná väzba: hlava sa ozve o…
        pendingReminders.push(m.at);
      } else if (m.t === "push") {             // pripomienka, ktorú si hlava naplánovala
        const b = bubble("assistant", m.text);
        b.el.classList.add("reminder");
        b.el.title = "pripomienka";
        if (cur) log.appendChild(cur.el);       // rozpísaná odpoveď ostane posledná
      } else if (m.t === "audio") {
        Voice.play(m.wav).catch(e => console.error(e));
        refreshBusy();
      } else if (m.t === "audio_error") {
        speechPending = false; refreshBusy();
        const e = document.createElement("div");
        e.className = "msg-err small"; e.textContent = "⚠ " + m.msg;
        log.appendChild(e); scrollDown();
      } else if (m.t === "speech_done") {
        speechPending = false; refreshBusy();
      } else if (m.t === "error") {
        if (cur) {
          cur.body.classList.remove("typing");
          const e = document.createElement("div");
          e.className = "msg-err small"; e.textContent = "⚠ " + m.msg;
          cur.el.appendChild(e);
          if (!cur.body.textContent) cur.body.remove();
          cur = null;
        } else bubble("assistant", "⚠ " + m.msg).el.classList.add("error");
        generating = false; refreshBusy();
        scrollDown();
      }
    };
    ws.onclose = ev => {
      if (ev.code === 4401) { location.href = "/login"; return; }
      if (cur) { cur.body.classList.remove("typing"); cur = null; }
      generating = speechPending = false; refreshBusy();
      setTimeout(connect, 2000);
    };
  }

  function ask() {
    if (scnNext()) { input.value = ""; autosize(); return; }   // scenár čaká: Enter = Ďalej, nič sa nepýta
    const text = input.value.trim();
    if (!text || generating) return;
    if (busy) {                               // hlava ešte rozpráva – nová správa ju preruší („pomalšie“)
      Voice.stop();
      if (cur) { cur.body.classList.remove("typing"); cur = null; }
    }
    if (!ws || ws.readyState !== 1) { bubble("assistant", "⚠ Spojenie s chatom sa ešte nadväzuje – skús o chvíľu.").el.classList.add("error"); return; }
    bubble("user", text);
    cur = bubble("assistant", "");
    cur.question = text;
    cur.body.classList.add("typing");
    input.value = ""; autosize();
    const speak = !!speakEl?.checked && !speakEl.disabled;
    if (speak) Voice.unlock();
    generating = true; speechPending = speak; pendingReminders = []; pendingMotion = ""; refreshBusy();
    ws.send(JSON.stringify({ t: "ask", text, speak }));
  }

  // ---------- scenár (video): server vykonáva kroky, tu sa len zobrazujú ----------
  const scn = {
    box: document.getElementById("scn"), text: document.getElementById("scn-text"),
    run: document.getElementById("scn-run"), next: document.getElementById("scn-next"),
    stop: document.getElementById("scn-stop"), status: document.getElementById("scn-status"),
    toggle: document.getElementById("scn-toggle"), file: document.getElementById("scn-file"),
  };
  let scnRunning = false, scnWaiting = false;
  // Prvky Prehľadu, ktoré vie scenár ukázať (ukáž: …, nastav: …) – meno bez diakritiky, stačí začiatok.
  const SPOTS = [
    ["kamera", '.dev[data-dev="camera"] input'], ["obraz kamery", "#cam-img"], ["detekcia", "#detection"],
    ["naucit", "#learn-open"], ["pohlad na hlavu", "#hc-btn"], ["co kamera vidi", "#scene-enabled"],
    ["popis sceny", "#scene-enabled"], ["popis teraz", "#scene-now"], ["model", "#llm-source"],
    ["hlasitost", "#volume"], ["zdroj zvuku", "#audio-source"], ["test", "#test-tone"],
    ["mikrofon 1", '.dev[data-dev="mic0"] input'], ["mikrofon 2", '.dev[data-dev="mic1"] input'],
    ["mikrofon", '.dev[data-dev="mic0"] input'], ["reproduktor", '.dev[data-dev="speaker"] input'],
    ["nahlas", "#chat-speak"], ["internet", "#chat-internet"], ["novy rozhovor", "#chat-new"],
    ["historia", 'a[href="/history"]'], ["pole", "#chat-text"], ["sprava", "#chat-text"], ["odoslat", "#chat-send"],
    ["chat", ".card.chat"], ["zvuk", ".card.audio"], ["zariadenia", ".card.devices"], ["stav", ".card.status"],
    ["pohyb", "#motion"], ["otocenie", '#motion input[data-axis="Y"]'], ["oci", '#motion input[data-axis="E"]'],
    ["naklon", '#motion input[data-axis="T"]'], ["sklon", '#motion input[data-axis="N"]'],
    ["vieck", '#motion input[data-axis="L"]'], ["zmurk", '#motion [data-cmd="B"]'],
    ["rozhliadni", '#motion [data-cmd="G"]'], ["ukazka", '#motion [data-cmd="A"]'], ["stred", '#motion [data-cmd="C"]'],
    ["krk", "#mo-neck"], ["terminal", "#term"], ["plocha", "#desk"], ["influencer", "#infl-toggle"],
  ];
  const fold = t => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  function findSpot(what) {
    const w = fold(what || "");
    if (/^[#.\[]/.test(w)) return document.querySelector(what);        // priamo CSS selektor
    const hit = SPOTS.find(([n]) => w.startsWith(n) || n.startsWith(w));
    return hit ? document.querySelector(hit[1]) : null;
  }
  function spotlight(el, ms) {                // farebný štvorec nad prvkom (pulzuje), sleduje ho pri posune
    const target = el.closest("label.switch, .dev, .mo-row") && el.type === "checkbox"
      ? el.closest("label.switch, .dev") : el.closest(".mo-row") || el;
    if (!target.getClientRects().length) return;           // skrytý prvok (napr. pohyb v influencer režime)
    target.scrollIntoView({ behavior: "smooth", block: "nearest" });
    const box = document.createElement("div");
    box.className = "spot";
    document.body.appendChild(box);
    const place = () => {
      const r = target.getBoundingClientRect(), pad = 6;
      Object.assign(box.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`,
                                 width: `${r.width + 2 * pad}px`, height: `${r.height + 2 * pad}px` });
    };
    place();
    const iv = setInterval(place, 50);
    setTimeout(() => { clearInterval(iv); box.classList.add("out"); setTimeout(() => box.remove(), 400); }, ms);
  }
  function setControl(el, value) {            // nastav: posuvník plynulo na hodnotu, prepínač klikom
    if (el.type === "range") {
      const from = Number(el.value), to = Math.max(Number(el.min), Math.min(Number(el.max), Number(value)));
      if (Number.isNaN(to)) return;
      const t0 = performance.now(), dur = 900;
      const step = now => {
        const k = Math.min(1, (now - t0) / dur);
        el.value = String(Math.round(from + (to - from) * k));
        el.dispatchEvent(new Event("input", { bubbles: true }));
        if (k < 1) requestAnimationFrame(step); else el.dispatchEvent(new Event("change", { bubbles: true }));
      };
      requestAnimationFrame(step);
    } else if (el.type === "checkbox") {
      if (el.checked !== (value === "on") && !el.disabled) el.click();
    } else if (el.tagName === "BUTTON" || el.tagName === "A") {
      el.click();
    }
  }

  function typeThenSend(text, ms) {
    const step = text.length ? Math.max(15, ms / text.length) : 0;
    let i = 0;
    input.value = ""; autosize();
    const tick = () => {
      if (i < text.length) { input.value = text.slice(0, ++i); autosize(); setTimeout(tick, step); return; }
      input.value = ""; autosize();
      bubble("user", text);
      cur = bubble("assistant", "");
      cur.question = text;
      cur.body.classList.add("typing");
      generating = true; speechPending = true; pendingReminders = []; pendingMotion = ""; refreshBusy();
    };
    tick();
  }
  function scnNext() {                        // krok „čakaj“: pokračuj (Enter v chate, ⏭ na 🎬, Ďalej v paneli)
    if (!scnWaiting) return false;
    scnWaiting = false;
    ws?.send(JSON.stringify({ t: "scenario_next" }));
    if (scn.next) scn.next.disabled = true;
    if (scn.toggle) scn.toggle.classList.remove("wait");
    input.placeholder = inputPlaceholder;
    return true;
  }
  const inputPlaceholder = input.placeholder;
  function scnUi(running, msg) {
    scnRunning = running;
    if (scn.run) scn.run.disabled = running;
    if (scn.stop) scn.stop.disabled = !running;
    if (scn.next && !running) scn.next.disabled = true;
    if (!running) { scnWaiting = false; scn.toggle?.classList.remove("wait"); input.placeholder = inputPlaceholder; }
    if (msg != null && scn.status) scn.status.textContent = msg;
    if (scn.toggle) scn.toggle.classList.toggle("on", running);
  }
  function scenarioEvent(m) {
    if (m.t === "scenario_step") {
      scnUi(true, `${m.i + 1}/${m.n} · riadok ${m.line}: ${m.text}`);
      if (scn.next) scn.next.disabled = true;
      if (scn.toggle) scn.toggle.textContent = `🎬 ${m.i + 1}/${m.n}`;
      scnWaiting = false; scn.toggle?.classList.remove("wait"); input.placeholder = inputPlaceholder;   // Enter mohol prísť z konzoly
    } else if (m.t === "scenario_say") {
      cur = bubble("assistant", "");
      cur.body.classList.add("typing");
      generating = true; speechPending = true; refreshBusy();
    } else if (m.t === "scenario_ask") {        // vyzerá ako bežná otázka: text sa „napíše“ do poľa a odošle
      typeThenSend(m.text, m.ms || 0);
    } else if (m.t === "scenario_show") {
      const el = findSpot(m.what);
      if (el) spotlight(el, m.ms || 2500); else console.warn("scenár: prvok nenájdený:", m.what);
    } else if (m.t === "scenario_set") {
      const el = findSpot(m.what);
      if (el) setControl(el, m.value);
    } else if (m.t === "scenario_mode") {
      window.Influencer?.set(m.mode);
    } else if (m.t === "scenario_term") {
      window.Influencer?.show();
    } else if (m.t === "scenario_view") {
      m.view === "desk" ? window.Influencer?.desk() : window.Influencer?.show();
    } else if (m.t === "scenario_point") {
      window.Influencer?.point(m.x, m.y, m.ms);
    } else if (m.t === "scenario_new") {
      log.innerHTML = "";
    } else if (m.t === "scenario_camera") {
      const img = document.getElementById("cam-img");
      if (img && m.on) setTimeout(() => { img.src = "/stream/camera.mjpg?t=" + Date.now(); }, 800);
    } else if (m.t === "scenario_warn") {
      if (scn.status) scn.status.textContent += `  ⚠ ${m.msg}`;
    } else if (m.t === "scenario_wait") {
      scnWaiting = true;
      if (scn.next) scn.next.disabled = false;
      if (scn.status) scn.status.textContent += "  ⏸ čakám na Ďalej";
      if (scn.toggle) { scn.toggle.textContent = "⏭ Ďalej"; scn.toggle.classList.add("wait"); }
    } else if (m.t === "scenario_end") {
      scnUi(false, m.ok ? "✔ Scenár dokončený" + (m.warn ? `  ⚠ ${m.warn}` : "") : `⚠ ${m.msg}`);
      if (scn.toggle) scn.toggle.textContent = "🎬 Scenár";
      if (!m.ok && !scn.box?.hidden) scn.text?.focus();
      if (scn.box && !m.ok) scn.box.hidden = false;
    }
  }
  if (scn.box) {
    scn.text.value = localStorage.getItem("hlava.scenario") || "";
    scn.text.addEventListener("input", () => localStorage.setItem("hlava.scenario", scn.text.value));
    scn.toggle.addEventListener("click", () => {
      if (scnNext()) return;
      scn.box.hidden = !scn.box.hidden;
      if (!scn.box.hidden) scn.text.focus();
    });
    scn.file.addEventListener("change", async () => {
      const f = scn.file.files[0];
      if (!f) return;
      scn.text.value = await f.text();
      localStorage.setItem("hlava.scenario", scn.text.value);
      scn.status.textContent = `načítané: ${f.name}`;
      scn.file.value = "";
    });
    scn.run.addEventListener("click", () => {
      if (!ws || ws.readyState !== 1) { scn.status.textContent = "⚠ Spojenie s chatom sa ešte nadväzuje."; return; }
      if (!scn.text.value.trim()) { scn.status.textContent = "⚠ Napíš alebo načítaj scenár."; return; }
      Voice.unlock();                           // zvuk v prehliadači smie začať len po kliknutí
      if (busy) { Voice.stop(); if (cur) { cur.body.classList.remove("typing"); cur = null; } }
      scnUi(true, "spúšťam…");
      scn.box.hidden = true;                    // na video: panel sa schová, priebeh je na tlačidle 🎬
      ws.send(JSON.stringify({ t: "scenario", text: scn.text.value }));
    });
    scn.next.addEventListener("click", () => { scnNext(); });
    scn.stop.addEventListener("click", () => { Voice.stop(); ws?.send(JSON.stringify({ t: "stop" })); });
    document.addEventListener("keydown", ev => {   // počas „čakaj“: → alebo PageDown = Ďalej (aj s klikačom)
      if (scnWaiting && (ev.key === "ArrowRight" || ev.key === "PageDown") &&
          document.activeElement !== input && document.activeElement !== scn.text) {
        ev.preventDefault(); scnNext();
      }
    });
  }

  function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px"; }

  form.addEventListener("submit", ev => { ev.preventDefault(); ask(); });
  sendBtn.addEventListener("click", () => {
    if (!busy) return;
    Voice.stop();
    if (ws?.readyState === 1 && (generating || speechPending)) ws.send(JSON.stringify({ t: "stop" }));
    speechPending = false; refreshBusy();
  });
  input.addEventListener("keydown", ev => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); ask(); }
  });
  input.addEventListener("input", autosize);
  document.getElementById("chat-new").addEventListener("click", async () => {
    if (busy) return;
    try { render((await api("POST", "/api/chat/new")).messages); input.focus(); } catch (e) { alert(e.message); }
  });

  load();
  connect();
})();
