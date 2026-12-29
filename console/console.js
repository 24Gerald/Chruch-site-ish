// Operator console: talks to the engine over /ws/console. No build step.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const token = new URLSearchParams(location.search).get("token") || "";
  let ws = null, retry = 500, reqId = 0;
  const pending = new Map();
  const state = { queue: [], live: null, preview: null, settings: {}, translations: [], results: [], sel: 0 };

  // ------------------------------------------------------------ connection
  function connect() {
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/console" + (token ? "?token=" + encodeURIComponent(token) : ""));
    ws.onopen = () => { retry = 500; $("conn").classList.add("on"); };
    ws.onclose = () => {
      $("conn").classList.remove("on");
      $("engine").textContent = "reconnecting…";
      setTimeout(connect, retry); retry = Math.min(retry * 2, 5000);
    };
    ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  }
  function cmd(name, args = {}) {
    return new Promise((resolve) => {
      if (!ws || ws.readyState !== 1) { toast("Not connected to the engine"); return resolve(null); }
      const req = ++reqId;
      pending.set(req, resolve);
      ws.send(JSON.stringify({ cmd: name, req, ...args }));
    });
  }
  let toastTimer;
  function toast(text, info) {
    const t = $("toast");
    t.textContent = text; t.className = "show" + (info ? " info" : "");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.className = ""), 3500);
  }

  // ------------------------------------------------------------ incoming
  function onMessage(m) {
    switch (m.type) {
      case "init":
        state.settings = m.settings; state.translations = m.translations;
        fillSelect($("translation"), m.translations.map((t) => [t.code, `${t.code} – ${t.name}`]), m.settings.translation);
        fillSelect($("live-in"), [["", "—"]].concat(m.translations.map((t) => [t.code, t.code])), "");
        fillSelect($("theme"), Object.entries(m.themes), m.layout_themes.fullscreen);
        $("transcript").innerHTML = "";
        m.transcript.forEach((t) => addFinal(t));
        setPartial(m.partial);
        renderSettings(); renderQueue(m.queue); renderSuggestions(m.suggestions || []); renderLive(m.live); renderPreview(m.preview);
        $("log").innerHTML = ""; m.log.forEach(addLog);
        $("engine").textContent = m.engine;
        renderDisplays(m.displays);
        break;
      case "transcript": if (m.kind === "final") { addFinal(m.text); setPartial(""); } else setPartial(m.text); break;
      case "queue": renderQueue(m.items); break;
      case "suggestions": renderSuggestions(m.items); break;
      case "live": renderLive(m); break;
      case "preview": renderPreview(m.slide); break;
      case "settings": state.settings = m; renderSettings(); break;
      case "log": addLog(m.entry); break;
      case "level": {
        const pct = Math.max(0, Math.min(100, (m.db + 60) / 60 * 100));
        $("level").style.width = pct + "%"; $("level").classList.toggle("speech", m.speech);
        break;
      }
      case "engine": $("engine").textContent = m.status; break;
      case "themes": $("theme").value = m.layout_themes.fullscreen; break;
      case "result": {
        const r = pending.get(m.req); pending.delete(m.req);
        if (!m.ok) toast(m.error);
        if (r) r(m.ok ? m.data : null);
        break;
      }
      case "error": toast(m.error); break;
    }
  }
  function fillSelect(sel, items, value) {
    sel.innerHTML = items.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
    if (value != null) sel.value = value;
  }
  function renderSettings() {
    $("auto").checked = !!state.settings.auto;
    $("detection").checked = !!state.settings.detection;
    $("follow").checked = !!state.settings.follow;
    $("suggest").checked = state.settings.suggest !== false;
    if (state.settings.translation) $("translation").value = state.settings.translation;
  }
  function renderDisplays(list) {
    const real = (list || []).filter((d) => !d.preview && !String(d.name).startsWith("console"));
    $("displays").textContent = real.length ? `${real.length} screen${real.length > 1 ? "s" : ""} connected` : "no screens connected";
  }

  // ------------------------------------------------------------ transcript
  function addFinal(text) {
    const box = $("transcript");
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    let p = box.querySelector("p.cur");
    if (!p) { p = document.createElement("p"); p.className = "cur"; box.insertBefore(p, box.querySelector(".partial")); }
    p.insertAdjacentText("beforeend", (p.textContent ? " " : "") + text);
    if (/[.?!]$/.test(text.trim()) && p.textContent.length > 160) p.classList.remove("cur"); // new paragraph now and then
    while (box.children.length > 120) box.removeChild(box.firstChild);
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
  function setPartial(text) {
    const box = $("transcript");
    let el = box.querySelector(".partial");
    if (!el) { el = document.createElement("p"); el.className = "partial"; box.appendChild(el); }
    el.textContent = text || "";
    box.scrollTop = box.scrollHeight;
  }

  // ------------------------------------------------------------ queue
  function renderQueue(items) {
    const known = new Set(state.queue.map((q) => q.id));
    state.queue = items;
    $("queue").innerHTML = items.map((q, i) => `
      <li data-id="${q.id}" class="${known.has(q.id) ? "" : "new"}">
        <span class="n">${i < 9 ? i + 1 : ""}</span>
        <div><div class="ref">${esc(q.display)}${q.translation ? ` <span class="muted">${esc(q.translation)}</span>` : ""}
          <span class="conf" title="confidence ${Math.round(q.confidence * 100)}%"><i style="width:${Math.round(q.confidence * 100)}%"></i></span></div>
          <div class="why" title="${esc(q.heard)}">${esc(q.reason || "")}${q.heard ? ` · “${esc(q.heard.slice(-70))}”` : ""}</div></div>
        <div class="act"><button data-a="preview">Preview</button><button data-a="show">Live</button><button data-a="dismiss" title="dismiss">✕</button></div>
      </li>`).join("");
    $("queue-empty").style.display = items.length ? "none" : "";
  }
  $("queue").addEventListener("click", (e) => {
    const b = e.target.closest("button"), li = e.target.closest("li");
    if (!b || !li) return;
    const id = +li.dataset.id;
    cmd({ preview: "preview_queue", show: "show_queue", dismiss: "dismiss" }[b.dataset.a], { id });
  });
  $("clear-queue").onclick = () => cmd("clear_queue");

  // ------------------------------------------------------------ suggestions
  function renderSuggestions(items) {
    $("suggestions").innerHTML = items.map((x) => `
      <li data-id="${x.id}" title="heard: ${esc(x.heard)}">
        <div><div class="ref">${esc(x.display)}${x.reading ? '<span class="badge">being read</span>' : ""}
          <span class="conf"><i style="width:${Math.round(x.confidence * 100)}%"></i></span></div>
          <div class="txt">${esc(x.text)}</div></div>
        <div class="act"><button data-a="preview">Preview</button><button data-a="show">Live</button><button data-a="dismiss" title="dismiss">✕</button></div>
      </li>`).join("");
  }
  $("suggestions").addEventListener("click", (e) => {
    const b = e.target.closest("button"), li = e.target.closest("li");
    if (!b || !li) return;
    cmd({ preview: "preview_suggestion", show: "show_suggestion", dismiss: "dismiss_suggestion" }[b.dataset.a], { id: +li.dataset.id });
  });
  $("suggest").onchange = (e) => cmd("settings", { suggest: e.target.checked });

  // ------------------------------------------------------------ preview / live
  function renderPreview(slide) {
    state.preview = slide;
    $("preview-title").textContent = slide ? `${slide.title} ${slide.translation ? "(" + slide.translation + ")" : ""}` : "";
    $("go-live").disabled = !slide;
  }
  function renderLive(m) {
    state.live = m;
    const s = m.slide;
    $("live-title").textContent = s ? `${s.title} ${s.translation ? "(" + s.translation + ")" : ""}` : (m.blackout ? "" : "nothing on screen");
    $("blackout").classList.toggle("on", !!m.blackout);
    $("blackout").firstChild.textContent = m.blackout ? "Blackout ON " : "Blackout ";
    $("live-note").textContent = s && s.note ? s.note : "";
    $("live-in").value = "";
    // Songs: one button per slide, to jump around (back to the chorus, skip a verse).
    const parts = $("song-parts");
    if (s && s.kind === "song") {
      parts.innerHTML = s.verses.map((v, i) => `<button data-p="${i}" class="${i === (m.page || 0) ? "cur" : ""}">${esc(v.n || i + 1)}</button>`).join("");
      parts.style.display = "";
    } else { parts.innerHTML = ""; parts.style.display = "none"; }
  }
  $("go-live").onclick = () => cmd("go_live");
  $("song-parts").addEventListener("click", (e) => { const b = e.target.closest("button[data-p]"); if (b) cmd("page", { page: +b.dataset.p }); });
  $("prev").onclick = () => cmd("page", { page: "prev" });
  $("next").onclick = () => cmd("page", { page: "next" });
  $("clear").onclick = () => cmd("clear");
  $("blackout").onclick = () => cmd("blackout", { on: !(state.live && state.live.blackout) });
  $("undo").onclick = () => cmd("undo");
  $("live-in").onchange = (e) => { if (e.target.value) cmd("live_in", { translation: e.target.value }); };

  // ------------------------------------------------------------ settings
  $("auto").onchange = (e) => cmd("settings", { auto: e.target.checked }).then((r) => r && toast(r.auto ? "Auto-projection on" : "Auto-projection off: everything goes to the queue", true));
  $("detection").onchange = (e) => cmd("settings", { detection: e.target.checked }).then((r) => r && toast(r.detection ? "Listening for verses" : "Not listening for verses (transcript continues)", true));
  $("follow").onchange = (e) => cmd("settings", { follow: e.target.checked }).then((r) => r && toast(r.follow ? "Following songs: recognised songs go to the queue; live song slides move with the singing" : "Not following songs (slides move only by hand)", true));
  $("translation").onchange = (e) => cmd("settings", { translation: e.target.value });
  $("theme").onchange = (e) => cmd("theme", { layout: "fullscreen", theme: e.target.value });

  // ------------------------------------------------------------ search
  let searchTimer;
  $("search").addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = $("search").value.trim();
    if (!q) return closeResults();
    searchTimer = setTimeout(async () => {
      const r = await cmd("search", { q });
      if (!r || $("search").value.trim() !== q) return;
      const verses = (r.refs.length ? r.refs : r.verses).map((x) => ({ ...x, kind: "verse" }));
      const songs = (r.songs || []).map((x) => ({ kind: "song", id: x.id, display: "♪ " + x.title, text: x.line + (x.license === "unknown" ? "  (licence not checked)" : "") }));
      // A typed reference first; otherwise songs whose title matches come before word hits in verses.
      state.results = r.refs.length ? verses.concat(songs) : songs.concat(verses);
      state.sel = 0;
      renderResults(r);
    }, 120);
  });
  function renderResults(r) {
    const box = $("results");
    if (!state.results.length) { box.innerHTML = `<div class="result muted">No match in ${esc(r.translation)}</div>`; box.classList.add("open"); return; }
    box.innerHTML = state.results.map((x, i) => `<div class="result${i === state.sel ? " sel" : ""}" data-i="${i}"><b>${esc(x.display)}</b><span class="t">${esc(x.text)}</span></div>`).join("");
    box.classList.add("open");
  }
  function closeResults() { $("results").classList.remove("open"); state.results = []; }
  $("results").addEventListener("mousedown", (e) => {
    const el = e.target.closest(".result[data-i]");
    if (!el) return;
    e.preventDefault();
    pickResult(+el.dataset.i, e.shiftKey);
  });
  function pickResult(i, live) {
    const x = state.results[i];
    if (!x) return;
    if (x.kind === "song") cmd(live ? "show_song" : "preview_song", { id: x.id });
    else cmd(live ? "show_ref" : "preview_ref", { ref: x.ref });
    closeResults(); $("search").value = ""; $("search").blur();
  }
  $("search").addEventListener("keydown", (e) => {
    // Keys handled here must not also reach the page shortcuts (Enter would go live straight away).
    if (["Enter", "ArrowDown", "ArrowUp", "Escape"].includes(e.key)) e.stopPropagation();
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      state.sel = Math.max(0, Math.min(state.results.length - 1, state.sel + (e.key === "ArrowDown" ? 1 : -1)));
      [...$("results").children].forEach((c, i) => c.classList.toggle("sel", i === state.sel));
    } else if (e.key === "Enter") { e.preventDefault(); pickResult(state.sel, e.shiftKey); }
    else if (e.key === "Escape") { closeResults(); $("search").blur(); }
  });
  $("search").addEventListener("blur", () => setTimeout(closeResults, 150));

  // ------------------------------------------------------------ log
  function addLog(e) {
    if (e.action === "superseded") return; // bookkeeping for the report, not for the operator
    const line = document.createElement("div");
    if (e.action === "queued" || e.action === "dismissed") line.style.opacity = "0.55";
    const what = e.title ? `<span>${esc(e.title)}</span> ${esc(e.translation || "")}` : `<span>${esc(e.action)}</span>`;
    const conf = e.confidence != null ? ` · ${Math.round(e.confidence * 100)}%` : "";
    const label = e.action === "show" ? "" : e.title ? `${esc(e.action)}: ` : "";
    line.innerHTML = `${esc(e.time.slice(11))}  <span class="src">${esc(e.source || "")}</span> ${label}${what}${conf}`;
    const box = $("log");
    box.prepend(line);
    while (box.children.length > 200) box.removeChild(box.lastChild);
  }

  // ------------------------------------------------------------ keyboard
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName);
    if (typing) { if (e.key === "Escape") document.activeElement.blur(); return; }
    if ($("help").open) return;
    const k = e.key;
    if (/^[1-9]$/.test(k) || (e.shiftKey && /^Digit[1-9]$/.test(e.code))) {
      const n = +(e.code.startsWith("Digit") ? e.code.slice(5) : k) - 1;
      const q = state.queue[n];
      if (q) cmd(e.shiftKey ? "show_queue" : "preview_queue", { id: q.id });
      e.preventDefault(); return;
    }
    const actions = {
      Enter: () => state.preview ? cmd("go_live") : toast("Nothing in preview", true),
      Escape: () => cmd("clear"),
      ArrowLeft: () => cmd("page", { page: "prev" }), PageUp: () => cmd("page", { page: "prev" }),
      ArrowRight: () => cmd("page", { page: "next" }), PageDown: () => cmd("page", { page: "next" }),
      b: () => $("blackout").click(), u: () => cmd("undo"),
      x: () => state.queue[0] && cmd("dismiss", { id: state.queue[0].id }),
      a: () => $("auto").click(), d: () => $("detection").click(), s: () => $("follow").click(),
      "/": () => $("search").focus(), "?": () => $("help").showModal(),
    };
    if (e.ctrlKey && k.toLowerCase() === "z") { cmd("undo"); e.preventDefault(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const fn = actions[k] || actions[k.toLowerCase()];
    if (fn) { fn(); e.preventDefault(); }
  });
  $("help-btn").onclick = () => $("help").showModal();

  // Display list refresh (connected screens) every few seconds.
  setInterval(() => fetch("/api/state").then((r) => r.json()).then((s) => renderDisplays(s.displays)).catch(() => {}), 4000);
  window.__console = { state, cmd };
  connect();
})();
