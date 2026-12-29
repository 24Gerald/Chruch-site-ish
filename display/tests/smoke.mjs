// Browser check of the display page against a running server.
//   node display/tests/smoke.mjs [http://127.0.0.1:8765] [screenshot-dir]
// Checks: renders, fits text inside the screen, paginates long passages, acks quickly,
// survives a reload with the right content. Exit code 1 on failure.
import { createRequire } from "module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const base = process.argv[2] || "http://127.0.0.1:8765";
const shots = process.argv[3] || "";
const post = (path, body = {}) =>
  fetch(base + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
const fail = [];
const check = (ok, msg) => { console.log((ok ? "ok   " : "FAIL ") + msg); if (!ok) fail.push(msg); };

const browser = await chromium.launch();
async function open(query, w = 1280, h = 720) {
  const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: shots ? 2 : 1 });
  await page.goto(`${base}/display?${query}`);
  await page.waitForFunction(() => window.__display && window.__display.state.theme);
  return page;
}
const state = (p) => p.evaluate(() => window.__display.state);
const overflowing = (p) => p.evaluate(() => [...document.querySelectorAll(".layer.on .text")].some((t) => t.scrollHeight > t.clientHeight + 2));
const shot = async (p, name) => { if (shots) await p.screenshot({ path: `${shots}/${name}.png` }); };

const full = await open("layout=fullscreen&name=main");
const lower = await open("layout=lower-third&name=stream");

// 1. a single verse: big, fits, fast
let t0 = Date.now();
await post("/api/show", { ref: "JHN.3.16", translation: "KJV" });
await full.waitForFunction(() => window.__display.state.slide && window.__display.state.slide.ref === "JHN.3.16");
const ms = Date.now() - t0;
let s = await state(full);
check(s.pages === 1 && s.fontVh > 7, `John 3:16 on one page, grown to ${s.fontVh.toFixed(1)}vh`);
check(!(await overflowing(full)), "John 3:16 fits the screen");
check(ms < 500, `API call to rendered: ${ms} ms`);
await full.waitForTimeout(400);
await shot(full, "1-fullscreen-classic-john-3-16");

// 2. a long passage: paginated, every page fits
await post("/api/show", { ref: "ROM.8.28-39", translation: "BSB" });
await full.waitForFunction(() => window.__display.state.slide.ref === "ROM.8.28-39");
s = await state(full);
check(s.pages >= 2, `Romans 8:28-39 split into ${s.pages} pages at ${s.fontVh.toFixed(1)}vh`);
let allFit = true;
for (let i = 0; i < s.pages; i++) {
  await post("/api/page", { page: i });
  await full.waitForFunction((i) => window.__display.state.page === i, i);
  await full.waitForTimeout(50);
  if (await overflowing(full)) allFit = false;
}
check(allFit, "every page of Romans 8:28-39 fits");
await post("/api/page", { page: 0 });
await full.waitForTimeout(400);
await shot(full, "2-fullscreen-classic-romans-8-page-1");

// 3. lower third over a camera shot (transparent page)
await lower.evaluate(() => { document.body.style.background = "linear-gradient(120deg,#5b6b7a,#2f3b45 60%,#8a7a5a)"; });
await post("/api/show", { ref: "PSA.23.1-3", translation: "KJV" });
await lower.waitForFunction(() => window.__display.state.slide.ref === "PSA.23.1-3");
await lower.waitForTimeout(400);
check(!(await overflowing(lower)), "lower third fits its band");
await shot(lower, "3-lower-third-psalm-23");

// 4. other themes
for (const theme of ["modern", "high-contrast"]) {
  await post("/api/theme", { layout: "fullscreen", theme });
  await full.waitForFunction((t) => window.__display.state.theme === t, theme);
  await post("/api/show", { ref: "PHP.4.13", translation: "WEB" });
  await full.waitForFunction(() => window.__display.state.slide.ref === "PHP.4.13");
  await full.waitForTimeout(400);
  check(!(await overflowing(full)), `${theme} theme fits`);
  await shot(full, `4-fullscreen-${theme}-philippians-4-13`);
}
await post("/api/theme", { layout: "fullscreen", theme: "classic" });

// 5. one very long verse (Esther 8:9) at a small screen: split mid-verse, still fits
const small = await open("layout=fullscreen", 450, 800); // narrow portrait screen: forces a split
await post("/api/show", { ref: "EST.8.9", translation: "KJV" });
await small.waitForFunction(() => window.__display.state.slide.ref === "EST.8.9");
s = await state(small);
check(s.pages >= 2 && !(await overflowing(small)), `Esther 8:9 (longest verse) split into ${s.pages} pages on a 450x800 portrait screen`);

// 5b. a song: one page per section, line breaks kept, every page fits (needs the console API: python -m projector serve)
const songRes = await fetch(base + "/api/command", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ cmd: "show_song", id: "amazing-grace" }) });
if (songRes.ok) {
  await full.waitForFunction(() => window.__display.state.slide && window.__display.state.slide.kind === "song");
  s = await state(full);
  let songFits = true;
  for (let i = 0; i < s.pages; i++) {
    await post("/api/page", { page: i });
    await full.waitForFunction((i) => window.__display.state.page === i, i);
    await full.waitForTimeout(50);
    if (await overflowing(full)) songFits = false;
  }
  const brs = await full.evaluate(() => document.querySelectorAll(".layer.on .text br").length);
  check(s.pages === 5 && songFits && brs >= 3, `Amazing Grace: ${s.pages} pages (one per verse), line breaks kept, every page fits`);
  await post("/api/page", { page: 0 });
  await full.waitForTimeout(400);
  await shot(full, "5-fullscreen-song-amazing-grace");
} else {
  console.log("skip song check (no console API on this server)");
}

// 6. reload: comes back showing the same thing
const before = (await state(full)).slide.ref;
await full.reload();
await full.waitForFunction(() => window.__display && window.__display.state.slide);
s = await state(full);
check(s.slide.ref === before, `after a reload the display shows what is live (${before})`);

// 7. blackout and clear
await post("/api/blackout", { on: true });
await full.waitForFunction(() => document.getElementById("screen").classList.contains("blackout"));
check(true, "blackout on");
await post("/api/blackout", { on: false });
await post("/api/clear");
await full.waitForFunction(() => window.__display.state.slide === null);
check(true, "clear");

// 8. push-to-paint latency reported by the displays
const lat = await fetch(base + "/api/latency").then((r) => r.json());
const ack = lat.summary.stages_ms.display_ack;
check(ack && ack.p90 < 100, `display ack after push: p50 ${ack && ack.p50} ms, p90 ${ack && ack.p90} ms (target < 50 ms on a real PC)`);

await browser.close();
console.log(fail.length ? `\n${fail.length} check(s) failed` : "\nall display checks passed");
process.exit(fail.length ? 1 : 0);
