// Real-browser UI test (Playwright + Chromium). Serves ui.html with the fixture JSON, opens it at phone and desktop width,
// and checks what jsdom cannot see: layout (no horizontal scroll, controls inside the viewport), plain-language rules in the
// rendered default view, help and confirm interactions. Screenshots land in uibot/screens/.
// Usage: node browser_bot.js <ui.html> <fixtures dir>      Exit 1 on any failure.
const fs = require("fs"), path = require("path"), http = require("http");
const { chromium } = require("playwright");
const [,, uiPath, dataDir] = process.argv;
const LIVE = /^https?:\/\//.test(dataDir || "");   // second arg may be a running Auditarr instead of a fixtures folder: then real buttons hit the real API
const html = LIVE ? "" : fs.readFileSync(uiPath, "utf8");
const fixtures = {}; if (!LIVE) for (const n of ["state", "history", "settings", "trash", "about", "setup", "hooks"]) { const f = path.join(dataDir, n + ".json"); if (fs.existsSync(f) || ["state", "history", "settings", "trash"].includes(n)) fixtures[n] = fs.readFileSync(f, "utf8"); }   // about/setup/hooks are optional: without them those tabs show their 'unavailable' note
// Q35: every tab is photographed at phone and desktop width and compared with uibot/baseline/ by visual_diff.js. The clock is pinned to the fixture's evening
// and motion is off, so a picture only changes when the layout does. TABS is the list visual_diff.js expects a baseline for.
const { TABS, WIDTHS } = require("./shots");
const FIXED_NOW = "2026-11-10T20:45:00Z";
const server = http.createServer((req, res) => {
  const u = req.url.split("?")[0];
  if (req.method === "POST") { res.setHeader("Content-Type", "application/json"); return res.end(JSON.stringify({ ok: true, silenced: 1, note: "test", done: 1, failed: [], failed_count: 0, applies: "x", queued: 1, dest: "/data/media/.trash/x.mkv" })); }
  for (const n of Object.keys(fixtures)) if (u === "/api/" + n) { res.setHeader("Content-Type", "application/json"); return res.end(fixtures[n]); }
  if (u === "/" || u === "/index.html") { res.setHeader("Content-Type", "text/html"); return res.end(html); }
  res.statusCode = 404; res.end("{}");
});
// U11: every persona below has already seen the guided first visit, like any returning visitor, so it does not cover the page they test or photograph; tourPersona() opens pages that have not.
const SEEN_TOUR = () => { try { localStorage.setItem("auditarr.tour", "1"); } catch (e) {} };
const results = []; const check = (name, cond, info = "") => results.push([!!cond, name, String(info).slice(0, 160)]);
const rawCode = /\b[A-Z]{2,}_[A-Z_]{2,}\b/;
// U11 the guided first visit in a real browser, at phone and desktop width: what jsdom cannot see. The ring sits on the real element, the card is on screen and clear of it,
// the buttons are big enough for a thumb, the page behind cannot be pressed, the keyboard stays inside, the ring's edges contrast in light and dark, and seen means seen after a real reload.
async function tourPersona(browser, base, label, width, height) {
  const errs = []; const open = async scheme => { const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: scheme || "light", reducedMotion: "reduce" }); const p = await ctx.newPage(); p.on("pageerror", e => errs.push(String(e))); await p.goto(base); await p.waitForSelector("#findings details.grp-d", { timeout: 15000 }); return [ctx, p]; };
  const shown = async p => { try { await p.waitForSelector("#tour-card", { timeout: 3000 }); return true; } catch (e) { return false; } };
  const gone = async p => { await p.waitForTimeout(700); return (await p.locator("#tour").count()) === 0; };
  const measure = p => p.evaluate(() => {
    const box = el => { const r = el.getBoundingClientRect(); return { l: r.left, t: r.top, r: r.right, b: r.bottom, h: r.height }; };
    const step = document.querySelector("#tour").dataset.step, row = document.getElementById(TOURROW), target = step === "today" ? document.querySelector("#today") : step === "row" ? row : row.querySelector("td.act");
    const g = box(document.querySelector("#tour-ring")), c = box(document.querySelector("#tour-card")), t = box(target), W = window.innerWidth, H = window.innerHeight;
    const btns = [...document.querySelectorAll("#tour-card button:not(.hidden)")].map(box), top = document.elementFromPoint(4, 4);
    return { step, text: document.querySelector("#tour-p").textContent, n: document.querySelector("#tour-n").textContent,
      ringOnTarget: Math.abs(g.l - t.l) < 2 && Math.abs(g.r - t.r) < 2 && g.t >= t.t - 1 && g.b <= t.b + 1 && g.h >= 24 && g.t >= 0 && g.b <= H && g.t < H && Math.max(t.t, 0) >= g.t - 1,
      cardOnScreen: c.l >= 0 && c.r <= W + 1 && c.t >= 0 && c.b <= H + 1, cardClear: c.t >= g.b || c.b <= g.t,
      thumb: btns.length >= 2 && btns.every(b => b.h >= 24 && b.l >= 0 && b.r <= W + 1 && b.b <= H + 1), blocked: !!top && !!top.closest("#tour"),
      focusIn: document.querySelector("#tour-card").contains(document.activeElement), noSideScroll: document.documentElement.scrollWidth <= W + 1, geo: JSON.stringify([g, c, t].map(o => [o.l, o.t, o.r, o.b].map(Math.round))) };
  });
  let ctx, p; try {
  [ctx, p] = await open();
  check(`${label} tour: the guided visit starts on a first open`, await shown(p));
  if (!(await p.locator("#tour-card").count())) { await ctx.close(); return; }
  const want = ["today", "row", "buttons"];
  for (let i = 0; i < want.length; i++) {
    await p.waitForTimeout(150); const m = await measure(p);
    check(`${label} tour: step ${i + 1} rings the real ${want[i] === "today" ? "Today panel" : want[i] === "row" ? "row" : "buttons of that row"}`, m.step === want[i] && m.ringOnTarget && m.n === `${i + 1} of ${want.length}`, `${m.step} ${m.n} ${m.geo}`);
    check(`${label} tour: step ${i + 1} card is on screen, clear of what it points at, with thumb-sized buttons`, m.cardOnScreen && m.cardClear && m.thumb && m.noSideScroll, `${JSON.stringify({ on: m.cardOnScreen, clear: m.cardClear, thumb: m.thumb, side: m.noSideScroll })} ${m.geo}`);
    check(`${label} tour: step ${i + 1} keeps the keyboard in the card and the page behind cannot be pressed`, m.focusIn && m.blocked);
    check(`${label} tour: step ${i + 1} is two short sentences`, m.text.split(/(?<=[.?!])\s+/).length === 2 && m.text.split(/\s+/).length <= 40, m.text);   // fixed: the brief for every step is two sentences, 40 words at most
    if (i === 1) { await p.keyboard.press("Tab"); await p.keyboard.press("Tab"); await p.keyboard.press("Tab"); await p.keyboard.press("Shift+Tab"); check(`${label} tour: Tab and Shift+Tab stay inside the card`, (await measure(p)).focusIn); await p.focus("#tour-next"); }
    if (i === 2) { const axePath = path.join(__dirname, "node_modules", "axe-core", "axe.min.js");
      if (fs.existsSync(axePath)) { await p.addScriptTag({ path: axePath }); const bad = await p.evaluate(async () => (await window.axe.run(document.querySelector("#tour"), { runOnly: ["wcag2a", "wcag2aa"] })).violations.filter(v => v.impact === "serious" || v.impact === "critical").map(v => `${v.id} x${v.nodes.length}`)); check(`${label} tour: no serious/critical accessibility violations in the card`, bad.length === 0, bad.join(", ")); } }
    await p.keyboard.press("Enter");   // Next (Done on the last step) holds the focus: Enter walks the whole tour
  }
  check(`${label} tour: Done on the last step closes it`, await gone(p));
  await p.reload(); await p.waitForSelector("#findings details.grp-d", { timeout: 15000 });
  check(`${label} tour: after a reload it does not come back`, await gone(p));
  await p.click("button[data-help=start]", { timeout: 5000 }); await p.click("#tour-again", { timeout: 5000 });
  check(`${label} tour: Show the tour again in the ? help brings it back`, await shown(p) && !(await p.isVisible("#helpbox")));
  await p.keyboard.press("Escape");
  check(`${label} tour: Escape closes it and focus returns to the ? button`, await gone(p) && await p.evaluate(() => document.activeElement === document.querySelector("nav button.help")));
  await ctx.close();
  for (let i = 0; i < want.length; i++) {   // Skip on every step, each in a browser that has never seen the tour
    [ctx, p] = await open(); const up = await shown(p); for (let k = 0; k < i; k++) await p.click("#tour-next"); await p.click("#tour-skip"); const closed = await gone(p);
    await p.reload(); await p.waitForSelector("#findings details.grp-d", { timeout: 15000 });
    check(`${label} tour: Skip the tour on step ${i + 1} closes it for good`, up && closed && await gone(p)); await ctx.close();
  }
  for (const scheme of ["light", "dark"]) {   // the ring: an accent line against the panel it surrounds, a white line against the dimmed page around it
    [ctx, p] = await open(scheme); await shown(p);
    const c = await p.evaluate(() => {
      const rgb = v => { const e = document.createElement("i"); e.style.color = v; document.body.appendChild(e); const m = getComputedStyle(e).color.match(/[\d.]+/g).map(Number); e.remove(); return m; };
      const lum = ([r, g, b]) => { const f = x => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
      const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };
      const css = getComputedStyle(document.documentElement), v = n => rgb(css.getPropertyValue(n).trim()), sh = getComputedStyle(document.querySelector("#tour-ring")).boxShadow;
      const layers = (sh.match(/rgba?\([^)]*\)/g) || []).map(x => x.match(/[\d.]+/g).map(Number));   // the colours the browser really paints: inner line, outer line, the dimming
      if (layers.length !== 3) return { dim: 0, inner: 0, outer: 0, shadow: sh.slice(0, 140) };   // fixed: the ring is drawn as exactly these three layers
      const a = layers[2].length > 3 ? layers[2][3] : 1, dimmed = v("--bg").map(x => x * (1 - a));
      return { inner: ratio(layers[0], v("--panel")), outer: ratio(layers[1], dimmed), dim: a, shadow: sh.slice(0, 140) };
    });
    check(`${label} tour: the ring stands out in the ${scheme} theme, inside and outside`, c.dim > 0 && c.inner >= 3 && c.outer >= 3, JSON.stringify(c));   // fixed: 3 to 1 is what WCAG asks of the edge of a control
    if (label === "desktop" || scheme === "dark") await p.screenshot({ path: path.join(__dirname, "screens", `tour-${label}-${scheme}.png`) });
    await ctx.close();
  }
  } catch (e) { check(`${label} tour: the persona ran without a stuck step`, false, String(e).split("\n")[0]); try { await ctx.close(); } catch (x) {} }
  check(`${label} tour: no JavaScript errors`, errs.length === 0, errs.slice(0, 2).join(" | "));
}
(async () => {
  let base = dataDir; if (!LIVE) { await new Promise(r => server.listen(0, "127.0.0.1", r)); base = `http://127.0.0.1:${server.address().port}/`; }
  const browser = await chromium.launch(); fs.mkdirSync(path.join(__dirname, "screens"), { recursive: true });
  if (LIVE) {   // Q37 phone persona: a whole task done with a thumb on a phone-sized touch screen in the simple view - find a row, act, confirm, undo
    const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }); await ctx.addInitScript(SEEN_TOUR); const ph = await ctx.newPage(); const pErr = [];
    ph.on("pageerror", e => pErr.push(String(e)));
    const onScreen = async loc => { const r = await loc.boundingBox(); return !!r && r.x >= -1 && r.x + r.width <= 391 && r.y >= -1 && r.y + r.height <= 845 && r.height >= 24; };   // inside the screen and big enough for a thumb
    try {
      await ph.goto(dataDir); await ph.waitForSelector("#findings details.grp-d", { timeout: 15000 });
      check("phone persona: the page opens in the simple view", await ph.evaluate(() => document.body.classList.contains("simple")));
      const q = ph.locator("#f-q"); await q.scrollIntoViewIfNeeded(); check("phone persona: the search box is on screen", await onScreen(q));
      await q.tap(); await q.fill("S01E01"); await ph.waitForTimeout(400);
      const low = ph.locator(".sev[value=low]"); if (!(await low.isChecked())) { await low.scrollIntoViewIfNeeded(); await low.tap(); }   // a duplicate copy is FYI, hidden by default
      await ph.waitForTimeout(150); await ph.evaluate(() => document.querySelectorAll("#findings details.grp-d").forEach(d => d.open = true));
      const btn = ph.locator("#findings tr[id^=r-] button[data-act=quarantine]").first();
      check("phone persona: searching the episode shows its duplicate with Move to trash", (await btn.count()) > 0);
      if (await btn.count()) {
        const rowId = await btn.evaluate(b => b.closest("tr").id); await btn.scrollIntoViewIfNeeded();
        check("phone persona: the button is fully on screen and big enough to tap", await onScreen(btn), JSON.stringify(await btn.boundingBox()));
        await btn.tap(); const yes = ph.locator(".confirm button.primary:not([disabled])").first(); await yes.waitFor({ timeout: 5000 }); await yes.scrollIntoViewIfNeeded();
        check("phone persona: the question and its yes button fit on the screen", await onScreen(yes) && await ph.evaluate(() => { const c = document.querySelector(".confirm"); const r = c && c.getBoundingClientRect(); return !!r && r.right <= innerWidth + 1 && r.left >= -1; }));
        await yes.tap();
        await ph.waitForFunction(() => /Undo/.test(document.querySelector("#toast").textContent), null, { timeout: 20000 }).catch(() => {});
        const undo = ph.locator("#toast button").first();
        check("phone persona: the file moved and a toast with Undo shows", /done/.test(await ph.textContent("#toast")) && (await undo.count()) > 0, await ph.textContent("#toast"));
        check("phone persona: the moved row left the list", !(await ph.locator("#" + rowId).count()));
        if (await undo.count()) {
          check("phone persona: Undo is on screen and big enough to tap", await onScreen(undo), JSON.stringify(await undo.boundingBox()));
          await undo.tap(); await ph.waitForFunction(() => /put back/.test(document.querySelector("#toast").textContent), null, { timeout: 20000 }).catch(() => {});
          check("phone persona: Undo put the file back", /put back/.test(await ph.textContent("#toast")), await ph.textContent("#toast"));
        }
        check("phone persona: no sideways scrolling at any step", await ph.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      }
    } catch (e) { check("phone persona ran without a stuck step", false, String(e).split("\n")[0]); }
    check("phone persona: no JavaScript errors", pErr.length === 0, pErr.slice(0, 2).join(" | ")); await ctx.close();
  }
  for (const [label, width, height] of WIDTHS) {
    if (!LIVE) await tourPersona(browser, base, label, width, height);
    const page = await browser.newPage({ viewport: { width, height } }); await page.addInitScript(SEEN_TOUR); const jsErrors = [];
    const origin = new URL(base).origin;
    page.on("pageerror", e => jsErrors.push(String(e))); page.on("console", m => {   // a third-party resource that the network blocks (a CDN beacon, an analytics script injected by the proxy) is not a page error
      if (m.type() !== "error") return; const loc = m.location && m.location(); const where = loc && loc.url ? loc.url : "";
      if (/Failed to load resource/.test(m.text()) && where && !where.startsWith(origin)) return;
      jsErrors.push(m.text() + (where && !where.startsWith(origin) ? ` (${where})` : "")); });
    await page.goto(base); await page.waitForSelector("#findings details.grp-d", { timeout: 15000 });
    await page.evaluate(() => { const d = document.querySelector("#findings details.grp-d"); if (d) d.open = true; });   // groups start collapsed; open the first one like a person would
    await page.waitForTimeout(50);
    const m = await page.evaluate(() => {
      const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const nav = [...document.querySelectorAll("nav button")].filter(vis);
      return {
        scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
        navInside: nav.every(b => b.getBoundingClientRect().right <= window.innerWidth + 1), navCount: nav.length,
        rows: document.querySelectorAll("#findings tr[id^=r-]").length, plain: document.querySelectorAll("#findings tr[id^=r-] .plain").length,
        rawInSummaries: [...document.querySelectorAll("#findings .grp-head")].filter(s => /\b[A-Z]{2,}_[A-Z_]{2,}\b/.test(s.textContent)).length,
        simple: document.body.classList.contains("simple"), historyHidden: !vis(document.querySelector("nav button[data-tab=history]")),
        firstBtn: (() => { const b = document.querySelector("#findings details.grp-d[open] tr[id^=r-] button"); if (!b) return null; const r = b.getBoundingClientRect(); return { inside: r.right <= window.innerWidth + 1 && r.width > 0, text: b.textContent.trim() }; })(),
        fontOk: parseFloat(getComputedStyle(document.body).fontSize) >= 13,
      };
    });
    check(`${label}: no horizontal page scroll`, m.scrollW <= m.innerW + 1, `scrollWidth ${m.scrollW} vs ${m.innerW}`);
    check(`${label}: every visible nav button fits the screen`, m.navInside && m.navCount >= 5, `${m.navCount} buttons`);   // fixed: the nav always has at least Findings, Trash, Actions, Space and History
    check(`${label}: every row leads with a plain sentence`, m.rows > 0 && m.plain === m.rows, `${m.plain}/${m.rows}`);
    check(`${label}: no raw check codes in group headers`, m.rawInSummaries === 0, m.rawInSummaries + " headers with codes");
    check(`${label}: starts in simple view with History hidden`, m.simple && m.historyHidden);
    check(`${label}: first row button is on screen and a verb`, m.firstBtn && m.firstBtn.inside && !/^(re-grab|fix tag|subsearch)$/i.test(m.firstBtn.text), JSON.stringify(m.firstBtn));
    check(`${label}: body text at least 13px`, m.fontOk);
    // help opens and closes
    await page.click("button[data-help=start]"); await page.waitForTimeout(100);
    check(`${label}: help panel opens`, await page.isVisible("#helpbox") && /How this page works/.test(await page.textContent("#helpbox")));
    await page.click("#help-close"); await page.waitForTimeout(50); check(`${label}: help panel closes`, !(await page.isVisible("#helpbox")));
    // a row button asks for confirmation and 'no' puts it back
    const btn = page.locator("#findings details.grp-d[open] tr[id^=r-] button[data-ign]").first();
    check(`${label}: an open group shows row buttons`, (await btn.count()) > 0);
    if (await btn.count()) { await btn.click(); await page.waitForTimeout(80); check(`${label}: button asks before acting`, await page.isVisible(".confirm")); await page.locator(".confirm button").last().click(); await page.waitForTimeout(80); check(`${label}: 'no' restores the button`, !(await page.isVisible(".confirm"))); }
    // advanced toggle reveals the technical tabs
    await page.click("#adv-toggle"); await page.waitForTimeout(80);
    check(`${label}: Advanced reveals History tab`, await page.isVisible("nav button[data-tab=history]")); await page.click("#adv-toggle");
    if (LIVE && label === "desktop") {   // the real thing: move a duplicate to the trash through the page, then Undo it from the toast
      const low = page.locator(".sev[value=low]"); if (!(await low.isChecked())) await low.click();   // a tiny duplicate is FYI, hidden by default
      await page.waitForTimeout(100); await page.evaluate(() => document.querySelectorAll("#findings details.grp-d").forEach(d => d.open = true));
      const q = page.locator("#findings tr[id^=r-] button[data-act=quarantine]").first();
      check("live: a duplicate row offers Move to trash", (await q.count()) > 0);
      if (await q.count()) {
        await q.click(); await page.waitForTimeout(80); await page.locator(".confirm button.primary:not([disabled])").first().click();
        await page.waitForFunction(() => /Undo/.test(document.querySelector("#toast").textContent), null, { timeout: 20000 }).catch(() => {});
        check("live: Move to trash done, toast offers Undo", /done/.test(await page.textContent("#toast")) && (await page.locator("#toast button").count()) > 0, await page.textContent("#toast"));
        await page.locator("#toast button").first().click();
        await page.waitForFunction(() => /put back/.test(document.querySelector("#toast").textContent), null, { timeout: 20000 }).catch(() => {});
        check("live: Undo put the file back", /put back/.test(await page.textContent("#toast")), await page.textContent("#toast"));
      }
      // Q17 personas: tasks a non-technical person would try, done only through the page, judged by the outcome
      try {
      // 1. "why is this episode missing?"  -> search the title, find the row, read the sentence, see the button
      await page.fill("#f-q", "S01E04"); await page.waitForTimeout(400);
      await page.evaluate(() => document.querySelectorAll("#findings details.grp-d").forEach(d => d.open = true));
      const miss = page.locator("#findings tr[id^=r-]").filter({ has: page.locator("button[data-act=search]") }).first();
      check("persona: searching a title finds the missing episode with a 'Search now' button", (await miss.count()) > 0);
      if (await miss.count()) { const why = await miss.innerText(); check("persona: the row says in plain words why it is missing", /not downloaded|released|not found|nothing found/i.test(why), why.slice(0, 160)); }
      await page.fill("#f-q", ""); await page.waitForTimeout(300);
      // 2. "make AI subtitles for the whole show"  -> open the Tools box, one confirm, a toast that says queued
      await page.evaluate(() => { const d = document.querySelector("#w-show") && document.querySelector("#w-show").closest("details"); if (d) d.open = true; });
      const toastBefore = await page.textContent("#toast");
      await page.fill("#w-show", "Alpha Show"); await page.click("#w-go"); await page.waitForTimeout(100);
      check("persona: whole-show AI subtitles asks before acting", await page.isVisible(".confirm"));
      if (await page.isVisible(".confirm")) {
        await page.locator(".confirm button.primary:not([disabled])").first().click();
        await page.waitForFunction(prev => document.querySelector("#toast").textContent !== prev && document.querySelector("#toast").textContent.trim() !== "", toastBefore, { timeout: 20000 }).catch(() => {});
        const tt = await page.textContent("#toast"); check("persona: toast confirms the subtitles were queued", /queued/i.test(tt), tt);
        await page.waitForSelector("#w-go", { state: "visible", timeout: 5000 }).catch(() => {});
        check("persona: after the whole-show confirm the button comes back (no box stuck on 'working…')", await page.isVisible("#w-go"));   // found on the public demo 2026-11-11
      }
      // 3. "this one is fine, stop showing it"  -> Ignore on a row, confirm, the row is gone
      await page.evaluate(() => document.querySelectorAll("#findings details.grp-d").forEach(d => d.open = true));
      const before = await page.locator("#findings tr[id^=r-]").count(); const ign = page.locator("#findings tr[id^=r-] button[data-ign]").last();
      check("persona: rows offer Ignore", (await ign.count()) > 0);
      if (await ign.count()) {
        const rowId = await ign.evaluate(b => b.closest("tr").id); await ign.click(); await page.waitForTimeout(100); await page.locator(".confirm button.primary:not([disabled])").first().click();
        await page.waitForFunction(id => !document.getElementById(id), rowId, { timeout: 20000 }).catch(() => {});
        check("persona: an ignored finding disappears from the list", !(await page.locator("#" + rowId).count()) && (await page.locator("#findings tr[id^=r-]").count()) < before, `${before} -> ${await page.locator("#findings tr[id^=r-]").count()}`);
      }
      } catch (e) { const lines = String(e).split("\n"); const where = lines.find(l => /waiting for|locator\(/.test(l)) || ""; check("persona tasks ran without a stuck step", false, (lines[0] + " " + where.trim()).slice(0, 220)); }
    }
    // accessibility: axe-core, fail on serious/critical
    const axePath = path.join(__dirname, "node_modules", "axe-core", "axe.min.js");
    if (fs.existsSync(axePath)) {
      await page.addScriptTag({ path: axePath });
      const ax = await page.evaluate(async () => { const r = await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa"] }); return r.violations.map(v => ({ id: v.id, impact: v.impact, n: v.nodes.length, help: v.help, where: v.nodes.slice(0, 4).map(n => n.target.join(" ") + (n.any && n.any[0] && n.any[0].data ? ` (${n.any[0].data.fgColor} on ${n.any[0].data.bgColor} = ${n.any[0].data.contrastRatio})` : "")) })); });
      const bad = ax.filter(v => v.impact === "serious" || v.impact === "critical");
      check(`${label}: no serious/critical accessibility violations`, bad.length === 0, bad.map(v => `${v.id} x${v.n}`).join(", "));
      if (ax.length) console.log(`  (${label} axe: ${ax.map(v => `${v.id}/${v.impact} x${v.n}: ${v.where.join(" | ")}`).join("; ")})`);
    } else console.log("  (axe-core not installed, accessibility scan skipped)");
    // monkey: seeded random clicking; every write must have been preceded by a confirm box, and nothing may throw
    if (!LIVE && label === "desktop") {
      let seed = 42; const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
      await page.evaluate(() => { window.__confirms = 0; window.__posts = 0; new MutationObserver(ms => { for (const m of ms) for (const n of m.addedNodes) if (n.nodeType === 1 && (n.classList.contains("confirm") || (n.querySelector && n.querySelector(".confirm")))) window.__confirms++; }).observe(document.body, { childList: true, subtree: true });
        const of = window.fetch; window.fetch = (u, o) => { if (o && o.method === "POST" && !/api\/(run|settings|selftest)/.test(String(u))) window.__posts++; return of(u, o); }; });
      const before = jsErrors.length;
      for (let i = 0; i < 60; i++) {
        const btns = await page.$$("main button:not(#runnow):not([data-purge]), nav button[data-tab]");
        if (!btns.length) break; const b = btns[Math.floor(rnd() * btns.length)];
        try { if (await b.isVisible()) await b.click({ timeout: 1000 }); } catch (e) {} await page.waitForTimeout(30);
      }
      const m2 = await page.evaluate(() => ({ posts: window.__posts, confirms: window.__confirms }));
      check(`monkey: 60 random clicks without JavaScript errors`, jsErrors.length === before, jsErrors.slice(before, before + 2).join(" | "));
      check(`monkey: every write was preceded by a confirm box`, m2.posts <= m2.confirms, JSON.stringify(m2));
      await page.goto(base); await page.waitForSelector("#findings details.grp-d", { timeout: 15000 });   // fresh page for the screenshot
    }
    await page.evaluate(() => window.scrollTo(0, 0)); await page.waitForTimeout(150);   // baselines are taken from the top of the page
    await page.screenshot({ path: path.join(__dirname, "screens", `ui-${label}${LIVE ? "-live" : ""}.png`), fullPage: false });
    await page.emulateMedia({ colorScheme: "dark" }); await page.goto(base); await page.waitForSelector("#findings details.grp-d", { timeout: 15000 });   // dark variant for the banner / README
    await page.evaluate(() => { const d = document.querySelector("#findings details.grp-d"); if (d) d.open = true; window.scrollTo(0, 0); }); await page.waitForTimeout(150);
    await page.screenshot({ path: path.join(__dirname, "screens", `ui-${label}${LIVE ? "-live" : ""}-dark.png`), fullPage: false }); await page.emulateMedia({ colorScheme: "light" });
    check(`${label}: no JavaScript errors`, jsErrors.length === 0, jsErrors.slice(0, 2).join(" | "));
    await page.close();
    if (!LIVE) {   // Q35: one picture per tab, from a fresh page with a pinned clock
      const ctx = await browser.newContext({ viewport: { width, height }, timezoneId: "UTC", locale: "en-US", reducedMotion: "reduce", colorScheme: "light" }); await ctx.addInitScript(SEEN_TOUR);
      const tp = await ctx.newPage(); const tabErrors = []; tp.on("pageerror", e => tabErrors.push(String(e)));
      await tp.clock.setFixedTime(new Date(FIXED_NOW)); await tp.goto(base); await tp.waitForSelector("#findings details.grp-d", { timeout: 15000 });
      for (const [tab, adv] of TABS) {
        if (adv !== !(await tp.evaluate(() => document.body.classList.contains("simple")))) { await tp.click("#adv-toggle"); await tp.waitForTimeout(80); }
        await tp.evaluate(t => { const b = document.querySelector(`nav button[data-tab=${t}]`); b.scrollIntoView({ inline: "center" }); b.click(); }, tab);   // the phone nav scrolls sideways; a person swipes to the tab
        await tp.waitForTimeout(600); await tp.evaluate(() => { document.activeElement && document.activeElement.blur && document.activeElement.blur(); window.scrollTo(0, 0); }); await tp.waitForTimeout(100);
        const shown = await tp.evaluate(t => { const el = document.getElementById("tab-" + t); return !!el && !el.classList.contains("hidden") && el.innerText.trim().length > 20; }, tab);
        check(`${label}: the ${tab} tab opens and shows content`, shown);
        const tall = Math.min(2400, await tp.evaluate(() => document.documentElement.scrollHeight));   // the top 2400 px: below the header on a phone, not only the header
        await tp.screenshot({ path: path.join(__dirname, "screens", `tab-${tab}-${label}.png`), fullPage: true, clip: { x: 0, y: 0, width, height: tall }, animations: "disabled", caret: "hide" });
      }
      check(`${label}: no JavaScript errors while visiting every tab`, tabErrors.length === 0, tabErrors.slice(0, 2).join(" | "));
      await ctx.close();
    }
  }
  await browser.close(); if (!LIVE) server.close();
  let bad = 0; for (const [ok, name, info] of results) { console.log((ok ? "PASS " : "FAIL ") + name + (info && !ok ? `  [${info}]` : "")); if (!ok) bad++; }
  console.log(`\n${bad} failure(s) of ${results.length}`); process.exit(bad ? 1 : 0);
})().catch(e => { console.error("BROWSER BOT CRASH", e); if (!LIVE) server.close(); process.exit(2); });
