// Drive the operator console with the keyboard, like an operator would.
//   python -m projector serve &   then   node console/tests/smoke.mjs [http://127.0.0.1:8765] [screenshot.png]
import { createRequire } from "module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const base = process.argv[2] || "http://127.0.0.1:8765";
const shotPath = process.argv[3] || "";
const fail = [];
const check = (ok, msg) => { console.log((ok ? "ok   " : "FAIL ") + msg); if (!ok) fail.push(msg); };
const api = (path, body) => fetch(base + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}).then((r) => r.json());
const live = async () => (await api("/api/state")).live;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1600, height: 950 }, deviceScaleFactor: shotPath ? 2 : 1 });
await page.goto(base + "/console");
await page.waitForFunction(() => document.getElementById("conn").classList.contains("on"));
await api("/api/command", { cmd: "clear" });
check(true, "console connected");

// search by words, preview with Enter, go live with Enter
await page.keyboard.press("/");
await page.keyboard.type("the lord is my shepherd");
await page.waitForSelector("#results.open .result[data-i]");
check((await page.textContent("#results .result b")).startsWith("Psalms 23:1"), "word search finds Psalm 23:1 first");
await page.fill("#search", "");  // still in the search box
await page.keyboard.type("ps 23");
await page.waitForFunction(() => document.querySelector("#results .result b")?.textContent === "Psalms 23");
await page.keyboard.press("Enter");
await page.waitForFunction(() => document.getElementById("preview-title").textContent.includes("Psalm 23"));
check(!(await live()), "Enter in search previews (nothing live yet)");
await page.keyboard.press("Enter");
await page.waitForFunction(() => document.getElementById("live-title").textContent.includes("Psalm 23"));
check((await live())?.ref === "PSA.23", "Enter puts the preview live");
check(!(await page.isVisible("#toast.show")), "one Enter in search only previews (no stray go-live)");
check(await page.evaluate(() => window.__console.state.preview === null), "preview is cleared once it goes live");

// pages with arrow keys
await page.keyboard.press("ArrowRight");
await page.waitForFunction(async () => (await (await fetch("/api/state")).json()).page === 1);
check(true, "→ moves to page 2");
await page.keyboard.press("ArrowLeft");

// blackout, clear, undo
await page.keyboard.press("b");
await page.waitForFunction(() => document.getElementById("blackout").classList.contains("on"));
check(true, "B toggles blackout on");
await page.keyboard.press("b");
await page.waitForFunction(() => !document.getElementById("blackout").classList.contains("on"));
await page.keyboard.press("Escape");
await page.waitForFunction(() => document.getElementById("live-title").textContent === "nothing on screen");
check(!(await live()), "Esc clears the screen");
await page.keyboard.press("u");
await page.waitForFunction(() => document.getElementById("live-title").textContent.includes("Psalm 23"));
check((await live())?.ref === "PSA.23", "U undoes the clear");

// translation switch for what's live
await page.selectOption("#live-in", "BSB");
await page.waitForFunction(() => document.getElementById("live-title").textContent.includes("(BSB)"));
check((await live())?.translation === "BSB", "'Show in' switches the live slide to BSB");

// songs: search, preview, live, jump with the section buttons
await page.keyboard.press("/");
await page.keyboard.type("amazing grace");
await page.waitForFunction(() => document.querySelector("#results .result b")?.textContent.startsWith("♪ Amazing Grace"));
check(true, "song search offers Amazing Grace first");
await page.keyboard.press("Enter");
await page.waitForFunction(() => document.getElementById("preview-title").textContent.includes("Amazing Grace"));
await page.keyboard.press("Enter");
await page.waitForFunction(() => document.querySelectorAll("#song-parts button").length === 5);
await page.click('#song-parts button[data-p="2"]');
await page.waitForFunction(async () => (await (await fetch("/api/state")).json()).page === 2);
check((await api("/api/state")).live?.kind === "song", "song live; 'Verse 3' button jumps to page 3");

// the log has every change
const log = await api("/api/log");
check(log.filter((e) => e.action === "show").length >= 3 && log.some((e) => e.action === "clear"), `service log has ${log.length} entries`);
await page.waitForTimeout(500);
if (shotPath) await page.screenshot({ path: shotPath });
await browser.close();
console.log(fail.length ? `\n${fail.length} check(s) failed` : "\nall console checks passed");
process.exit(fail.length ? 1 : 0);
