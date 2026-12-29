// Display page: receives slides over WebSocket and draws them, fitting text to the screen.
// URL: /display?layout=fullscreen|lower-third&theme=NAME&name=Main&debug=1
(() => {
  "use strict";
  const params = new URLSearchParams(location.search);
  const layout = params.get("layout") || "fullscreen";
  const themeOverride = params.get("theme");
  // Preview screens (inside the operator console) draw the preview instead of what's live.
  const isPreview = !!params.get("preview");
  const screen = document.getElementById("screen");
  const band = document.getElementById("band");
  const measure = document.getElementById("measure");
  const layers = [document.getElementById("layer-a"), document.getElementById("layer-b")];
  let front = 0;
  let themes = {}, layoutThemes = {}, theme = null;
  let slide = null, pages = [], fontVh = 7, page = 0;
  let ws = null, retry = 500;

  screen.classList.add(layout === "lower-third" ? "lower-third" : "fullscreen", "empty");
  if (params.get("debug")) screen.classList.add("debug");

  // ------------------------------------------------------------ theme
  function applyTheme() {
    const name = themeOverride || layoutThemes[layout] || "classic";
    theme = themes[name] || themes.classic || theme;
    if (!theme) return;
    const r = document.documentElement.style;
    r.setProperty("--bg", theme.background);
    r.setProperty("--fg", theme.color);
    r.setProperty("--font", theme.font_family);
    r.setProperty("--font-size", theme.font_size_vh + "vh");
    r.setProperty("--line-height", theme.line_height);
    r.setProperty("--align", theme.text_align);
    r.setProperty("--shadow", theme.text_shadow || "none");
    r.setProperty("--pad", theme.padding_vh + "vh");
    r.setProperty("--ref-size", theme.reference_size_vh + "vh");
    r.setProperty("--ref-color", theme.reference_color);
    r.setProperty("--band", theme.band || "transparent");
    r.setProperty("--band-height", theme.band_height_vh + "vh");
    r.setProperty("--fade", (theme.fade_ms || 0) + "ms");
    screen.classList.toggle("upper", !!theme.uppercase);
    if (slide) layout_(slide);
  }

  // ------------------------------------------------------------ fitting
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const isSong = () => slide && slide.kind === "song";
  function html(items) {
    if (isSong()) return items.map((it) => esc(it.text).replace(/\n/g, "<br>")).join("<br>");
    return items.map((it) => {
      const vn = theme.verse_numbers && it.n != null && !it.cont ? `<span class="vn">${it.n}</span>` : "";
      return vn + esc(it.text);
    }).join(" ");
  }
  function paginateSong(items) {
    // Songs: every slide (section) is its own page. A slide too tall even at the smallest
    // size is split between lines.
    const min = theme.min_font_vh, max = theme.max_font_vh;
    const out = [];
    for (const it of items) {
      if (fits([it], min)) { out.push([it]); continue; }
      const lines = it.text.split("\n");
      let cur = [];
      for (const ln of lines) {
        if (cur.length && !fits([{ ...it, text: cur.concat(ln).join("\n") }], min)) { out.push([{ ...it, text: cur.join("\n") }]); cur = [ln]; }
        else cur.push(ln);
      }
      if (cur.length) out.push([{ ...it, text: cur.join("\n") }]);
    }
    let size = max;
    for (const p of out) {
      if (fits(p, size)) continue;
      let lo = min, hi = size;
      for (let i = 0; i < 9; i++) { const mid = (lo + hi) / 2; if (fits(p, mid)) lo = mid; else hi = mid; }
      size = Math.min(size, lo);
    }
    return { pages: out.length ? out : [[]], size };
  }
  function textBox() {
    // The text area inside a layer: layer height minus the reference line.
    const L = layers[front];
    const ref = L.querySelector(".ref");
    const box = L.getBoundingClientRect();
    const refH = ref ? ref.getBoundingClientRect().height * 1.6 : innerHeight * theme.reference_size_vh / 100 * 1.6;
    return { w: box.width, h: Math.max(10, box.height - refH) };
  }
  let boxSize = null;
  function fits(items, vh) {
    measure.style.width = boxSize.w + "px";
    measure.style.fontSize = vh + "vh";
    measure.innerHTML = html(items);
    return measure.scrollHeight <= boxSize.h + 1;
  }
  function splitWords(v, vh) {
    // A verse too long for one screen even at the smallest size: split it at words.
    const words = v.text.split(/\s+/), out = [];
    let cur = [];
    for (const w of words) {
      const trial = { ...v, text: cur.concat(w).join(" ") };
      if (cur.length && !fits([trial], vh)) { out.push({ ...v, text: cur.join(" ") + " …" }); cur = [w]; }
      else cur.push(w);
    }
    if (cur.length) out.push({ ...v, text: cur.join(" ") });
    return out.map((p, i) => ({ ...p, cont: i > 0 }));
  }
  function paginate(items) {
    if (isSong()) return paginateSong(items);
    const pref = theme.font_size_vh, min = theme.min_font_vh, max = theme.max_font_vh;
    const out = [];
    let cur = [];
    for (const v of items) {
      if (fits(cur.concat(v), pref)) { cur.push(v); continue; }
      if (cur.length) { out.push(cur); cur = []; }
      if (fits([v], pref)) { cur = [v]; continue; }
      if (fits([v], min)) { out.push([v]); continue; }          // one long verse, a bit smaller
      for (const part of splitWords(v, min)) out.push([part]); // longer still: split it
    }
    if (cur.length) out.push(cur);
    // One size for the whole slide: the biggest that fits every page, between min and max.
    let size = max;
    for (const p of out) {
      let lo = min, hi = max;
      if (fits(p, hi)) { continue; }
      for (let i = 0; i < 9; i++) { const mid = (lo + hi) / 2; if (fits(p, mid)) lo = mid; else hi = mid; }
      size = Math.min(size, lo);
    }
    return { pages: out.length ? out : [[]], size };
  }

  // ------------------------------------------------------------ drawing
  function refLine(s, i, n) {
    if (s.kind === "song") {
      const label = pages[i] && pages[i][0] && pages[i][0].n ? ` <span class="pg">${esc(pages[i][0].n)}</span>` : "";
      return `<div class="ref">${esc(s.title)}${label}</div>` + (s.attribution ? `<div class="attr">${esc(s.attribution)}</div>` : "");
    }
    const tr = s.translation ? ` <span class="tr">(${esc(s.translation)})</span>` : "";
    const pg = n > 1 ? `<span class="pg">${i + 1}/${n}</span>` : "";
    return `<div class="ref">${esc(s.title)}${tr}${pg}</div>` + (s.attribution ? `<div class="attr">${esc(s.attribution)}</div>` : "");
  }
  function layout_(s) {
    // Measure using the current front layer's geometry with the reference line in place.
    const L = layers[front];
    if (!L.querySelector(".ref")) L.innerHTML = `<div class="text"></div>${refLine(s, 0, 1)}`;
    boxSize = textBox();
    const r = paginate(s.verses || []);
    pages = r.pages; fontVh = r.size;
  }
  function draw(ackId) {
    const back = 1 - front;
    const L = layers[back];
    const n = pages.length, i = Math.min(page, n - 1);
    L.className = "layer" + (theme.reference_position === "top" ? " ref-top" : "");
    L.innerHTML = `<div class="text" style="font-size:${fontVh}vh"><div>${html(pages[i] || [])}</div></div>` + refLine(slide, i, n);
    layers[front].classList.remove("on");
    L.classList.add("on");
    front = back;
    screen.classList.remove("empty");
    if (ackId != null) ack(ackId, i, n);
  }
  function show(s, noAck) {
    slide = s; page = 0;
    layout_(s);
    draw(noAck ? null : s.id);
  }
  function clear() {
    slide = null; pages = [];
    layers.forEach((l) => l.classList.remove("on"));
    screen.classList.add("empty");
  }
  function ack(id, i, n) {
    // Two animation frames: the browser has painted the new content.
    requestAnimationFrame(() => requestAnimationFrame(() => send({ type: "ack", id, page: i, pages: n, font_vh: Math.round(fontVh * 10) / 10 })));
  }

  // ------------------------------------------------------------ connection
  function send(m) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(m)); }
  function onMessage(m) {
    switch (m.type) {
      case "state": {
        themes = m.themes; layoutThemes = m.layout_themes; applyTheme();
        if (!isPreview) screen.classList.toggle("blackout", !!m.blackout);
        const s = isPreview ? m.preview : m.slide;
        if (s) { slide = s; layout_(slide); page = isPreview ? 0 : (m.page || 0); draw(null); } else clear();
        break;
      }
      case "preview": if (isPreview) { if (m.slide) show(m.slide, true); else clear(); } break;
      case "show": if (!isPreview) show(m.slide); break;
      case "clear": if (!isPreview) clear(); break;
      case "blackout": if (!isPreview) screen.classList.toggle("blackout", !!m.on); break;
      case "page": if (!isPreview && slide) { page = Math.max(0, Math.min(m.page, pages.length - 1)); draw(slide.id); } break;
      case "theme": themes = m.themes; layoutThemes = m.layout_themes; applyTheme(); if (slide) draw(null); break;
    }
  }
  function connect() {
    const url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/display";
    ws = new WebSocket(url);
    ws.onopen = () => {
      retry = 500;
      screen.classList.remove("offline");
      send({ type: "hello", layout, name: params.get("name") || "", preview: isPreview, w: innerWidth, h: innerHeight });
    };
    ws.onmessage = (e) => onMessage(JSON.parse(e.data));
    ws.onclose = () => {
      // Keep showing whatever is on screen; reconnect quietly.
      screen.classList.add("offline");
      setTimeout(connect, retry);
      retry = Math.min(retry * 2, 5000);
    };
  }
  addEventListener("resize", () => { if (slide) { layout_(slide); draw(null); } });
  window.__display = { get state() { return { slide, pages: pages.length, page, fontVh, theme: theme && theme.name, preview: isPreview }; } };
  connect();
})();
