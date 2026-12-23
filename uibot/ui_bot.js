// Headless UI test: loads the real ui.html in jsdom, serves the real API JSON captured from the live container,
// then clicks through every tab and control and asserts the DOM looks right. Usage: node ui_bot.js <ui.html> <dir with state.json history.json settings.json trash.json>
const fs = require("fs"), path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");
const [,, uiPath, dataDir] = process.argv;
const html = fs.readFileSync(uiPath, "utf8");
const data = {}; for (const n of ["state", "history", "settings", "trash"]) data[n] = fs.readFileSync(path.join(dataDir, n + ".json"), "utf8");
// #150: the Whisper address box. Added here when the fixture predates it, so the captured fixtures (and the screenshots made from them) stay as they are
{ const st = JSON.parse(data.settings); if (Array.isArray(st.items) && !st.items.some(i => i.name === "WHISPER_URLS")) { st.items.push({ name: "WHISPER_URLS", kind: "urls", default: "", env: null, saved: null, value: "", source: "default", help: "Whisper (speech-to-text) address", notes: ["Whisper is not set up. It is optional and checks subtitle timing and the spoken language. Add its address in Settings, or turn on Whisper in Bazarr's providers."] }); data.settings = JSON.stringify(st); } }
let WHISPER_TEST = { kind: "whisper", ok: true, name: "Whisper Asr Webservice 1.9.1", urls: ["http://192.168.1.10:9000"], endpoints: [] };   // what Test on the Whisper box answers
const errors = []; const vc = new VirtualConsole(); vc.on("jsdomError", e => errors.push(String(e.message || e))); vc.on("error", m => errors.push(String(m)));
const posts = [];
const BUSYW = fs.existsSync(path.join(dataDir, "edge.json")) && JSON.parse(fs.readFileSync(path.join(dataDir, "edge.json"), "utf8")).case === "busy";   // posts answer slowly, and the server then reports the pressed row as being fixed
const DEEP = fs.existsSync(path.join(dataDir, "edge.json")) && JSON.parse(fs.readFileSync(path.join(dataDir, "edge.json"), "utf8")).case === "deeplink";   // open straight on #setup with a slow state answer
const dom = new JSDOM(html, { runScripts: "dangerously", pretendToBeVisual: true, url: "http://auditarr.test/" + (DEEP ? "#setup" : ""), virtualConsole: vc, beforeParse(w) {
  w.fetch = async (url, opts) => {
    const u = String(url); const body = (s) => ({ ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => JSON.parse(s), text: async () => s });
    if (opts && opts.method === "POST" && BUSYW && u.includes("api/act")) { await new Promise(r => setTimeout(r, 150)); const st = JSON.parse(data.state), id = JSON.parse(opts.body).id; st.findings.forEach(f => { if (f.id === id) f.busy = { what: "checking the subtitle timing", state: "waiting", mins: 0 }; }); data.state = JSON.stringify(st); }
    if (opts && opts.method === "POST" && u.includes("api/test_connection") && /"kind":"whisper"/.test(opts.body)) { posts.push({ url: u, body: opts.body }); return body(JSON.stringify(WHISPER_TEST)); }
    if (opts && opts.method === "POST") { posts.push({ url: u, body: opts.body }); return body(JSON.stringify({ ok: true, silenced: 1, note: "test", done: 1, failed: [], failed_count: 0, saved: {}, applies: "x", queued: 1, dest: "/data/media/.trash/x.mkv" })); }
    if (u.includes("api/state")) { if (DEEP) await new Promise(r => setTimeout(r, 80)); return body(data.state); } if (u.includes("api/history")) return body(data.history);
    if (u.includes("api/settings")) return body(data.settings); if (u.includes("api/trash")) return body(data.trash);
    if (u.includes("api/setup")) return body(JSON.stringify({ services: ["sonarr", "radarr", "whisparr", "bazarr", "plex", "prowlarr"].map(k => ({ kind: k, ok: false, url: "", has_key: false, source: "not configured", optional: k === "whisparr" || k === "prowlarr", error: "not configured" })), first_run_done: false, runs: 0, complete: false, media_visible: null, roots: [], hint: "mount the media", whisper: { set_up: false, urls: [], source: "", said_from: "", say: "Whisper is not set up. It is optional and checks subtitle timing and the spoken language. Add its address in Settings, or turn on Whisper in Bazarr's providers." } }));
    if (u.includes("api/hooks") && fs.existsSync(path.join(dataDir, "edge.json")) && fs.existsSync(path.join(dataDir, "hooks.json"))) return body(fs.readFileSync(path.join(dataDir, "hooks.json"), "utf8"));   // edge worlds that bring their own hook status
    if (u.includes("api/about") && fs.existsSync(path.join(dataDir, "edge.json")) && fs.existsSync(path.join(dataDir, "about.json"))) return body(fs.readFileSync(path.join(dataDir, "about.json"), "utf8"));   // edge worlds that bring their own About answer
    if (u.includes("api/run")) return body("{}"); return { ok: false, status: 404, headers: { get: () => "" }, json: async () => ({}) };
  };
  w.setInterval = () => 0; // no background polling in the test
  w.localStorage.setItem("auditarr.tour", "1");   // U11: this page has already seen the guided first visit, like every returning visitor; tourPersona() below opens fresh pages of its own to test the tour
  w.HTMLElement.prototype.scrollIntoView = function () {}; w.scrollTo = () => {};   // jsdom has no layout; the live page scrolls on some clicks
} });
const w = dom.window, d = w.document, $ = s => d.querySelector(s), $$ = s => [...d.querySelectorAll(s)];
const results = []; const check = (name, cond, info = "") => { results.push([cond, name, info]); };
process.on("uncaughtException", e => errors.push("uncaught: " + String(e && e.stack ? e.stack.split("\n")[0] : e)));   // a page handler that throws must fail a check, not kill the bot
process.on("unhandledRejection", e => errors.push("unhandled: " + String(e && e.stack ? e.stack.split("\n")[0] : e)));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const fixture = n => fs.readFileSync(fs.existsSync(path.join(dataDir, n + ".json")) ? path.join(dataDir, n + ".json") : path.join(__dirname, "fixtures", n + ".json"), "utf8");   // an answer the world does not bring comes from the base fixtures
const EDGE = fs.existsSync(path.join(dataDir, "edge.json")) ? JSON.parse(fs.readFileSync(path.join(dataDir, "edge.json"), "utf8")).case : null;
async function edgeChecks(S) {
  const txt = sel => ($(sel) || { textContent: "" }).textContent;
  if (EDGE === "empty") {
    check("empty: Today says nothing needs you", /nothing needs you/.test(txt("#today-sum")), txt("#today-sum"));
    check("empty: findings area shows a friendly empty note", /nothing matches|nothing/i.test(txt("#findings")) && $$("#findings tr[id^=r-]").length === 0, txt("#findings").slice(0, 60));
    for (const t of ["trash", "actions", "space", "settings"]) { $(`nav button[data-tab=${t}]`).click(); await sleep(150); }
    check("empty: trash/actions/space show empty notes, not errors", /empty/.test(txt("#trash")) && /no actions|no background jobs|no re-grabs/.test(txt("#tab-actions")) && /nothing here/.test(txt("#space")), txt("#space").slice(0, 60));
  }
  if (EDGE === "fresh") {
    check("fresh: banner says nothing is connected", /not connected to anything yet/.test(txt("#setup-banner")), txt("#setup-banner").slice(0, 80));
    check("fresh: the Setup tab opened by itself", !$("#tab-setup").classList.contains("hidden"));
    await sleep(200); check("fresh: setup shows the three steps and a card per app", /Connect your apps/.test(txt("#setup")) && $$("#setup .card").length >= 4 && $$("#setup button[data-test]").length >= 4, $$("#setup .card").length + " cards");   // fixed: one card per supported app (Sonarr, Radarr, Whisparr, Bazarr, Plex)
    check("fresh: first-audit button is disabled until an arr is connected", !!$("#runnow2") && $("#runnow2").disabled);
    $("#setup button[data-test]").click(); await sleep(100); check("fresh: Test posts to /api/test_connection", posts.some(p => p.url.includes("api/test_connection")));
    const pc = $("#setup .card[data-svc=prowlarr]");   // #134: Prowlarr is an optional card of its own, and its address and key are saved like the others
    check("fresh: Setup has a Prowlarr card, marked optional, that says what it is for and that it is only read", !!pc && /Prowlarr/.test(pc.querySelector("h3").textContent) && /optional/.test(pc.querySelector(".st").textContent) && /Indexer not working/.test(pc.textContent) && /only reads/.test(pc.textContent) && /:9696$/.test(pc.querySelector("[data-f=url]").placeholder) && !!pc.querySelector("button[data-test=prowlarr]"), pc ? pc.textContent.slice(0, 200) : "no card");
    if (pc) { pc.querySelector("[data-f=url]").value = "http://192.168.1.10:9696"; pc.querySelector("[data-f=key]").value = "0123456789abcdef0123456789abcdef"; }
    const card = $("#setup .card[data-svc=sonarr]"); card.querySelector("[data-f=url]").value = "http://192.168.1.10:8989"; card.querySelector("[data-f=key]").value = "abcdef0123456789abcdef0123456789";
    let threw = ""; try { $("#save-setup").click(); await sleep(150); } catch (e) { threw = String(e); }
    const saved = posts.find(p => p.url.includes("api/settings")); let sb = saved && saved.body; try { sb = typeof sb === "string" ? JSON.parse(sb) : sb; } catch (e) { sb = null; }
    check("fresh: Save connections posts the typed address and key to /api/settings", !!sb && sb.set && sb.set.SONARR_URL === "http://192.168.1.10:8989" && sb.set.SONARR_APIKEY === "abcdef0123456789abcdef0123456789", threw || JSON.stringify(sb).slice(0, 160) || "no post");
    check("fresh: Save connections posts Prowlarr's address and key too", !!sb && sb.set && sb.set.PROWLARR_URL === "http://192.168.1.10:9696" && sb.set.PROWLARR_APIKEY === "0123456789abcdef0123456789abcdef", JSON.stringify(sb || {}).slice(0, 300));
    check("fresh: Save connections does not throw", errors.length === 0 && !threw, errors.concat(threw ? [threw] : []).slice(0, 2).join(" | "));
  }
  if (EDGE === "huge") {
    const t0 = Date.now(); const renderCount = $$("#findings tr[id^=r-]").length;
    check("huge: 2000-finding show renders", renderCount > 0 && /Giant Show/.test(txt("#findings")), renderCount + " rows");
    $("#f-group").value = "library"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(50);
    check("huge: library grouping caps a giant group at 300 rows with a hint", /showing 300 of/.test(txt("#findings")), txt("#findings").slice(0, 80));
    check("huge: re-render under 4 s", Date.now() - t0 < 4000, (Date.now() - t0) + " ms");
  }
  if (EDGE === "down") {
    check("down: header chip names the unreachable services", /bazarr, plex, whisparr unreachable/.test(txt("#s-health")), txt("#s-health"));
    check("down: Today lists the outage first", /could not be reached/.test(txt("#today-body")));
    check("down: AI engine chip shows the CPU fallback", /AI engine: server CPU/.test(txt("#s-health")));
    $("nav button[data-tab=actions]").click(); await sleep(100); check("down: jobs panel explains the missing live info", /no live info/.test(txt("#jobs")), txt("#jobs").slice(0, 80));
  }
  if (EDGE === "errors") {
    check("errors: Today shows 'unavailable' instead of crashing", /unavailable/.test(txt("#today-sum")), txt("#today-sum"));
    check("errors: health chip shows stale with the age", /stale/.test(txt("#s-health")) && /41 h/.test(txt("#s-health")), txt("#s-health"));
    check("errors: failing tests are visible in the header", /tests 2 failing/.test(txt("#s-health")), txt("#s-health"));
    $("nav button[data-tab=space]").click(); await sleep(100); check("errors: Space shows the error text", /Tautulli unreachable/.test(txt("#space")));
    $("nav button[data-tab=history]").click(); await sleep(200); check("errors: History names the failing checks", /settings save/.test(txt("#history")) && /tab trash visible/.test(txt("#history")));
  }
  if (EDGE === "deeplink") {
    await sleep(300); const avail = Object.keys(JSON.parse(data.state).devices.available || {});
    check("deeplink: opening straight on Setup lists every player without pressing anything", avail.length > 0 && $$("#devices .dev").length === avail.length, `${$$("#devices .dev").length} of ${avail.length}`);
    check("deeplink: and the sign-in step is drawn from the real state", /Protect the page|Sign-in is on|Turn sign-in on/.test($("#setup").textContent));
    // #43: every tab the page's nav has, opened straight from its link on a fresh load while the state answers late, must draw what pressing that tab after loading draws
    const norm = p => p.q("#tab-" + p.t).textContent.replace(/\s+/g, " ").trim();
    for (const t of $$("nav button[data-tab]").map(b => b.dataset.tab)) {
      const deep = await openPage({ hash: "#" + t, slow: 80, full: true }), clicked = await openPage({ full: true }); deep.t = clicked.t = t; await clicked.press(`nav button[data-tab="${t}"]`); await sleep(250);
      const shown = [...deep.d.querySelectorAll("section[id^=tab-]")].filter(s => !s.classList.contains("hidden")).map(s => s.id), txt = norm(deep), toast = deep.q("#toast").textContent;
      check(`deeplink #${t}: the page opens on that tab and only that tab`, shown.join() === "tab-" + t && deep.q(`nav button[data-tab="${t}"]`).classList.contains("on"), shown.join());
      check(`deeplink #${t}: no error message and no JavaScript error`, !/could not load right now|status unavailable|could not search|did not answer/i.test(txt) && !/failed|unavailable|did not answer/i.test(toast) && deep.errs.length === 0, (deep.errs[0] || toast || txt).slice(0, 160));
      check(`deeplink #${t}: content drawn from the data (nothing still loading, no undefined or NaN)`, txt && !/loading…|\bundefined\b|\bNaN\b/.test(txt), txt.slice(0, 160));
      check(`deeplink #${t}: shows the same as pressing the tab after the page loaded`, txt === norm(clicked), [txt, norm(clicked)].map(x => x.slice(0, 80)).join(" | "));
      deep.close(); clicked.close();
    }
  }
  if (EDGE === "mp4mkv") {
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "show"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    const ids = S.findings.filter(f => f.check === "MP4_IN_MKV").map(f => f.id);
    check("mp4mkv: every such row offers Rewrap the file as its main button", ids.length > 0 && ids.every(id => $(`#findings button.primary[data-act=remuxmkv][data-id="${id}"]`)), ids.length);
    check("mp4mkv: no row offers a re-download for it", ids.every(id => !$(`#findings button[data-act=regrab][data-id="${id}"]`)));
    const bulk = $("button[data-bulk=remuxmkv]"); check("mp4mkv: the show gets one bulk Rewrap for all its files", bulk && bulk.dataset.ids.split(",").length === ids.length && bulk.textContent.includes(`Rewrap all ${ids.length} files`), bulk ? bulk.textContent : "none");
    const n0 = posts.length; $(`#findings button[data-act=remuxmkv][data-id="${ids[0]}"]`).click(); await sleep(30);
    check("mp4mkv: pressing it asks first and posts nothing yet", !!$(".confirm") && posts.length === n0);
    $(".confirm button.primary").click(); await sleep(120);
    check("mp4mkv: saying yes posts Rewrap for that finding", posts.slice(n0).some(p => p.url.includes("api/act") && JSON.parse(p.body).action === "remuxmkv" && JSON.parse(p.body).id === ids[0]), posts.slice(n0).map(p => p.url + " " + p.body).join(" | "));
  }
  if (EDGE === "langgroup") {   // #64: the show-level 'Set audio language' was never drawn
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "show"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    const ids = S.findings.filter(f => /^lg/.test(f.id)).map(f => f.id), bulk = $("button[data-bulk=fixtag]");
    check("langgroup: a show with several unlabelled files gets one Set audio language for all of them", ids.length > 1 && bulk && bulk.dataset.ids === ids.join(",") && bulk.textContent.includes("×" + ids.length), bulk ? bulk.textContent + " " + bulk.dataset.ids : "no group button");
    const box = bulk && $("#" + bulk.dataset.langbox); check("langgroup: the group button comes with a language box filled from the show's original language", box && box.value === "jpn", box ? box.value : "no box");
  }
  if (EDGE === "stuck") {   // F16 (#20): off the app's queue only, never out of the download client
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "check"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    check("stuck: both queue rows offer Take off the queue as their main button", ["stk1", "stk2"].every(id => $(`#findings button.primary[data-act=unqueue][data-id="${id}"]`)));
    check("stuck: no queue row offers a re-download or a search", ["stk1", "stk2"].every(id => !$(`#findings button[data-act=regrab][data-id="${id}"]`) && !$(`#findings button[data-act=search][data-id="${id}"]`)));
    check("stuck: the failing-indexer row has no fix button, only Ignore", !$('#r-stk3 button[data-act]') && !!$('#r-stk3 button[data-ign]'));
    check("stuck: a failing indexer reported by Prowlarr is a row of its own with no fix button, only Ignore, shown as Prowlarr with a link to it (#134)", !!$('#r-stk4') && !$('#r-stk4 button[data-act]') && !!$('#r-stk4 button[data-ign]') && !!$('#r-stk4 a[href="http://prowlarr.test"]') && /prowlarr/i.test($('#r-stk4 a[href="http://prowlarr.test"]').textContent) && /Prowlarr says/.test($('#r-stk4').textContent), ($('#r-stk4') || {}).textContent);
    check("stuck: the button's tooltip says nothing is deleted", /nothing is deleted/.test(($('button[data-act=unqueue][data-id="stk1"]') || {}).title || ""));
    check("stuck: the row links to the app's queue page", !!$('#r-stk1 a[href="http://sonarr.test/activity/queue"]'));
    const n0 = posts.length; $('#findings button[data-act=unqueue][data-id="stk2"]').click(); await sleep(30);
    const ask = ($(".confirm") || {}).textContent || "";
    check("stuck: pressing it asks first, posts nothing yet, and says the download stays in the client", posts.length === n0 && /Nothing is deleted/.test(ask) && /stays in your download client/.test(ask), ask);
    $(".confirm button.primary").click(); await sleep(120);
    check("stuck: saying yes posts Take off the queue for that row", posts.slice(n0).some(p => p.url.includes("api/act") && JSON.parse(p.body).action === "unqueue" && JSON.parse(p.body).id === "stk2"), posts.slice(n0).map(p => p.body).join(" | "));
  }
  if (EDGE === "subsgroup") {
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "show"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    const ids = b => (($(`button[data-bulk=${b}]`) || {}).dataset || {}).ids || "";
    check("subsgroup: one Make AI subtitles for the show: its rows without subtitles plus the timing rows Re-time cannot help", ids("whisper") === "sg1,sg3,sg4,sg5,sg6", ids("whisper"));
    check("subsgroup: one Re-time for the timing rows Re-time can still fix", ids("subsync_fix") === "sg0,sg2", ids("subsync_fix"));
    check("subsgroup: one Check timing again for every timing row", ids("subsync") === "sg0,sg1,sg2,sg3,sg6,sg7", ids("subsync"));
    check("subsgroup: a row Bazarr already re-timed offers AI subtitles, not Re-time", !$('button[data-act=subsync_fix][data-id="sg1"]') && !!$('button.primary[data-act=whisper][data-id="sg1"]'));
    const w6 = $('button[data-act=whisper][data-id="sg6"]');
    check("subsgroup: a timing row whose AI subtitles still drift offers them once more, in pieces, and no Re-time", w6 && /again in pieces/.test(w6.textContent) && !$('button[data-act=subsync_fix][data-id="sg6"]'), w6 ? w6.textContent : "none");
    check("subsgroup: a row whose AI subtitles were made in pieces offers Find subtitles, never AI subtitles or Re-time again", !$('button[data-act=whisper][data-id="sg7"]') && !$('button[data-act=subsync_fix][data-id="sg7"]') && !!$('button[data-act=subsearch][data-id="sg7"]'));
    check("subsgroup: a no-subtitles row whose AI subtitles are on their way offers no second press", !$('button[data-act=whisper][data-id="sg8"]'));
    const b = $("button[data-bulk=whisper]");
    if (b) {
      const n0 = posts.length; b.click(); await sleep(20); $(".confirm button.primary").click(); await sleep(150);
      const p = posts.slice(n0).find(p => p.url.includes("api/act_bulk"));
      check("subsgroup: saying yes posts one group request with all its rows", p && JSON.parse(p.body).action === "whisper" && JSON.parse(p.body).ids.join(",") === ids("whisper"), posts.slice(n0).map(p => p.url + " " + p.body).join(" | "));
    }
  }
  if (EDGE === "busy") {
    check("busy: the header counts a job on hold as waiting, not running", /content checks: 1 running \(2m5s\), 1 waiting/.test(txt("#s-health")), txt("#s-health").slice(0, 200));   // #98
    $("nav button[data-tab=actions]").click(); await sleep(100);
    const jr = $$("#jobs tr").find(r => /S00E31/.test(r.textContent)), rr = $$("#jobs tr").find(r => /S00E30/.test(r.textContent));
    check("busy: a job on hold shows 'waiting' and why, with no running timer", jr && /waiting/.test(jr.textContent) && /watching on Plex/.test(jr.textContent) && !/running/.test(jr.textContent) && !/\d+m\d+s/.test(jr.textContent), jr && jr.textContent);
    check("busy: the running job keeps its timer", rr && /running/.test(rr.textContent) && /2m5s/.test(rr.textContent), rr && rr.textContent);
    $("nav button[data-tab=findings]").click(); await sleep(100);
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "show"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    const ids = S.findings.filter(f => /^busy/.test(f.id)).map(f => f.id), [run, marked, free] = ids;
    check("busy: a row the server is working on is not in the list, it is under Being fixed now", ids.length === 3 && !$(`#r-${run}`) && !!$(`#busyf #b-${run}`) && /making AI subtitles/.test(txt(`#b-${run}`)), txt("#busyf").slice(0, 200));   // fixed: the busy fixture writes exactly three rows (running, marked working, free)
    check("busy: a row marked working (AI subtitles queued) is there too", !$(`#r-${marked}`) && !!$(`#busyf #b-${marked}`));
    check("busy: the count says how many are being fixed", /2 being fixed/.test(txt("#f-count")), txt("#f-count"));
    check("busy: the rows being fixed offer no buttons", !$$("#busyf button").length);
    const btn = $(`#findings button.primary[data-act=subsync_fix][data-id="${free}"]`); check("busy: the other row still offers Re-time the subtitles", !!btn);
    if (btn) {
      btn.click(); await sleep(20); $(".confirm button.primary").click(); await sleep(40);
      check("busy: pressing yes moves the row to Being fixed now at once, before the server answers", !$(`#r-${free}`) && !!$(`#busyf #b-${free}`) && !posts.some(p => p.url.includes("api/act")), txt("#busyf").slice(0, 300));
      await sleep(400);
      check("busy: after the answer it stays there while the server reports the job", !$(`#r-${free}`) && /checking the subtitle timing/.test(txt(`#b-${free}`)) && /waiting its turn/.test(txt(`#b-${free}`)), txt("#busyf").slice(0, 300));
    }
  }
  if (EDGE === "hookblocked") {   // 2026-12-16: the hook address led to a sign-in page; Setup said "connected" for 17 days while no import message arrived
    $("nav button[data-tab=setup]").click(); await sleep(250); const hk = txt("#hooks");
    check("hookblocked: each app says its messages do not arrive, not just 'connected'", ($("#hooks").innerHTML.match(/connected, but nothing arrives/g) || []).length === 2 && !/chip low">connected</.test($("#hooks").innerHTML), hk.slice(0, 160));
    check("hookblocked: the reason is shown in plain words, with the address the apps use", /sign-in page/.test(txt("#hook-why")) && /192\.0\.2\.7/.test(hk), hk.slice(0, 200));
    const inp = $("#hook-url"); check("hookblocked: there is a field for the hook address, showing the automatic one as a hint", !!inp && inp.value === "" && /192\.0\.2\.7/.test(inp.placeholder));
    if (inp) {
      let n0 = posts.length; inp.value = "  http://192.168.1.10:3091/  "; $("#hook-save").click(); await sleep(120); const sv = posts.slice(n0).find(p => p.url.includes("api/settings"));
      check("hookblocked: Save address posts the typed address", !!sv && JSON.parse(sv.body).set && JSON.parse(sv.body).set.HOOK_URL === "http://192.168.1.10:3091/", sv ? sv.body : posts.slice(n0).map(p => p.url).join(","));
      n0 = posts.length; $("#hook-url").value = ""; $("#hook-save").click(); await sleep(120); const rs = posts.slice(n0).find(p => p.url.includes("api/settings"));
      check("hookblocked: an empty field puts the automatic address back", !!rs && JSON.stringify(JSON.parse(rs.body).reset) === '["HOOK_URL"]', rs ? rs.body : "no post");
    }
  }
  if (EDGE === "signin") {
    check("signin: no Sign out when the home network let you in", $("#logout").classList.contains("hidden"));
    $("nav button[data-tab=setup]").click(); await sleep(250); const cb = $("#lan-nologin");
    check("signin: Setup shows the home-network box, ticked, with the router warning", cb && cb.checked && /router forwards this port/.test($("#authbox").textContent), cb ? $("#authbox").textContent.slice(0, 120) : "no checkbox");
    if (cb) { const n0 = posts.length; cb.checked = false; cb.dispatchEvent(new w.Event("change", { bubbles: true })); await sleep(120);
      check("signin: unticking it posts the change", posts.slice(n0).some(p => p.url.includes("api/local_login") && JSON.parse(p.body).on === false), posts.slice(n0).map(p => p.url).join(",")); }
  }
  if (EDGE === "arrgap") {
    $$(".sev").forEach(c => { c.checked = true; }); const gapIds = new Set(S.findings.filter(f => /^gap/.test(f.id)).map(f => f.id)); const seen = { trash: 0, rescan: 0, leak: [] };
    for (const by of ["show", "check", "library"]) {
      $("#f-group").value = by; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
      for (const b of $$("button[data-bulk=quarantine]")) { seen.trash++; const leak = b.dataset.ids.split(",").filter(i => gapIds.has(i)); if (leak.length) seen.leak.push(by + ":" + leak.join(",")); }
      seen.rescan += $$("button[data-bulk=arrrescan]").length;
    }
    check("arrgap: no bulk Move to trash ever holds a file from a folder an arr lists", seen.leak.length === 0, seen.leak.join(" | "));
    check("arrgap: real strays elsewhere still get a bulk Move to trash", seen.trash > 0, seen.trash + " bulk trash buttons");
    check("arrgap: the listed folder gets a bulk Rescan the folder", seen.rescan > 0, seen.rescan + " bulk rescan buttons");
    check("arrgap: every such row offers Rescan the folder", [...gapIds].every(id => !!$(`#findings button[data-act=arrrescan][data-id="${id}"]`)));
  }
  if (EDGE === "logkinds") {   // #61: About lists last night's log errors by kind, a kind not seen before marked new
    $("nav button[data-tab=about]").click(); await sleep(200); const li = $$("#log-kinds li").map(x => x.textContent);
    check("logkinds: About lists each kind of log error once with its count", li.length === 2 && /track prefs failed/.test(li[0]) && /1 time$/.test(li[0]) && /database is locked/.test(li[1]) && /2 times$/.test(li[1]), li.join(" | "));
    check("logkinds: only the kind not seen in the runs before is marked new", /^new · /.test(li[0]) && !/new/.test(li[1]), li.join(" | "));
    $("nav button[data-tab=findings]").click(); await sleep(50);
  }
  if (EDGE === "tried") {   // #49: a fix that changed nothing is not offered again for that file; the row says when, and what next
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "show"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    const btn = (a, id) => $(`#findings button[data-act=${a}][data-id="${id}"]`), txt = id => ($(`#r-${id}`) || {}).textContent || "", bulk = a => (($(`button[data-bulk=${a}]`) || {}).dataset || {}).ids;
    check("tried: Fix the time bar is gone from the row it changed nothing on, and the row says when it was tried", !btn("fixheader", "tr0") && /Tried on 2026-12-10, no change\./.test(txt("tr0")), txt("tr0").slice(0, 300));
    check("tried: the same problem on another file keeps its button", !!btn("fixheader", "tr1") && !/Tried on/.test(txt("tr1")));
    check("tried: Re-time is gone, Find subtitles and Make AI subtitles are offered, and the row names them as the next step", !btn("subsync_fix", "tr2") && !!btn("subsearch", "tr2") && !!btn("whisper", "tr2") && /no change\. Next: 'Find subtitles'/.test(txt("tr2")), txt("tr2").slice(0, 300));
    check("tried: Fix audio delay is gone and the row points to a better copy", !btn("fixsync", "tr3") && /Next: 'Download a better copy'/.test(txt("tr3")) && !!btn("fixsync", "tr4"));
    check("tried: the group button leaves the retired row out", bulk("fixsync") === "tr4,tr5", bulk("fixsync"));
  }
  if (EDGE === "orphanskip") {   // #97: skip a folder of your own instead of switching the check for unknown files off everywhere
    $$(".sev").forEach(c => { c.checked = true; }); const ANIME = "/data/media/tv/Anime", walked = f => f.app === "disk" && ["ORPHAN_FILE", "DUPLICATE_VIDEO"].includes(f.check);
    const inAnime = S.findings.filter(f => walked(f) && f.path.startsWith(ANIME + "/")), offer = inAnime.filter(f => f.check === "ORPHAN_FILE");
    $("#f-group").value = "check"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    const hdr = $$(".grp-head button[data-skipdir]"), hA = hdr.find(b => b.dataset.skipdir === ANIME);
    check("orphanskip: the Unknown file group header offers to skip the folder most of its rows share, with how many rows", hA && hA.textContent.includes("Anime") && hA.textContent.includes("×" + offer.length) && hA.title.startsWith(ANIME), hdr.map(b => b.textContent).join(" | "));
    check("orphanskip: ...and a second folder that several rows share gets its own button", hdr.some(b => b.dataset.skipdir === "/data/media/tv/Home Videos" && b.textContent.includes("×2")), hdr.map(b => b.dataset.skipdir).join(" | "));   // fixed: the world puts two home videos in one folder
    check("orphanskip: every unknown file below a folder of the root offers Skip this folder for that top folder", offer.every(f => { const b = $(`#r-${f.id} button[data-skipdir]`); return b && b.dataset.skipdir === ANIME && b.textContent === "Skip this folder"; }), offer.map(f => f.id).join(","));
    check("orphanskip: a file straight in the root folder offers no skip (it would skip the whole root)", !!$("#r-osroot") && !$("#r-osroot button[data-skipdir]"));
    check("orphanskip: a file inside a folder an arr lists offers Rescan, never a skip", !!$("#r-osgap button[data-act=arrrescan]") && !$("#r-osgap button[data-skipdir]"));
    check("orphanskip: a duplicate file has no skip button of its own", !!$("#r-osdup") && !$("#r-osdup button[data-skipdir]"));
    const n0 = posts.length, rb = $(`#r-${offer[0].id} button[data-skipdir]`); rb.click(); await sleep(30); const ask = ($(".confirm") || {}).textContent || "";
    check("orphanskip: pressing it asks first, names the exact folder and how many current findings it takes away, and posts nothing yet", posts.length === n0 && ask.includes(ANIME) && ask.includes(`${inAnime.length} current findings`) && /every other folder is still checked/.test(ask), ask);
    $(".confirm button.primary").click(); await sleep(150);
    const sent = posts.slice(n0).find(p => p.url.includes("api/orphan_skip")), sb = sent ? JSON.parse(sent.body) : {};
    check("orphanskip: saying yes posts that one folder to the skip list", sent && sb.folder === ANIME && !sb.remove, posts.slice(n0).map(p => p.url + " " + p.body).join(" | "));
    const undo = [...$("#toast").querySelectorAll("button")].find(b => b.textContent === "Undo");
    check("orphanskip: the message that follows offers Undo", !!undo && !$("#toast").classList.contains("hidden"), $("#toast").textContent);
    if (undo) { const n1 = posts.length; undo.click(); await sleep(150); const back = posts.slice(n1).find(p => p.url.includes("api/orphan_skip")), bb = back ? JSON.parse(back.body) : {};
      check("orphanskip: Undo takes the same folder off the list again", back && bb.folder === ANIME && bb.remove === true, posts.slice(n1).map(p => p.url + " " + p.body).join(" | ")); }
    const hA2 = $$(".grp-head button[data-skipdir]").find(b => b.dataset.skipdir === ANIME), n2 = posts.length; hA2.click(); await sleep(30); const ask2 = ($(".confirm") || {}).textContent || "";
    check("orphanskip: the group button asks the same question for the same folder", ask2.includes(ANIME) && ask2.includes(`${inAnime.length} current findings`) && posts.length === n2, ask2);
    $(".confirm button:not(.primary)").click(); await sleep(30); check("orphanskip: saying no posts nothing", posts.length === n2);
    $("nav button[data-tab=setup]").click(); await sleep(250); const sk = S.orphan_skip.folders;
    check("orphanskip: Setup says how many folders are skipped and lists each one", new RegExp(`skips ${sk.length} folders`).test(txt("#skip-count")) && sk.every(f => txt("#skip-list").includes(f)), txt("#skip-count") + " / " + txt("#skip-list"));
    check("orphanskip: ...with the plain note for a folder outside every root folder", /not inside any Sonarr or Radarr root folder/.test(txt("#skip-list")), txt("#skip-list"));
    $("nav button[data-tab=settings]").click(); await sleep(200); const box = $("#settings [data-set=ORPHAN_SKIP]");
    check("orphanskip: Settings shows the list in its own box, in the simple view too, with the same note under it", box && box.value === sk.join(",") && !box.closest("tr").classList.contains("adv-only") && /not inside any Sonarr or Radarr root folder/.test(txt("#settings [data-notes=ORPHAN_SKIP]")), box ? box.value : "no box");
  }
  if (EDGE === "everyarr") {   // #42: what one real audit made with Sonarr, Radarr, Whisparr and Sportarr connected at once (tests/e2e_every_arr.py writes this world from the daemon)
    const LIB = { sonarr: "TV", radarr: "Movies", whisparr: "XXX", sportarr: "Sports" }, runTxt = txt("#s-run");
    check("everyarr: the header counts the files of every arr", Object.keys(LIB).every(a => new RegExp(`\\b${a} [1-9]`).test(runTxt)), runTxt.slice(0, 160));
    check("everyarr: the library filter offers every arr's library", Object.values(LIB).every(l => $$("#f-lib option").some(o => o.value === l)), $$("#f-lib option").map(o => o.value).join(","));
    $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "library"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; });
    for (const [app, lib] of Object.entries(LIB)) {
      const mine = S.findings.filter(f => f.app === app), rows = mine.map(f => $(`#r-${f.id}`));
      check(`everyarr: every ${app} row is on the page, under ${lib}`, mine.length > 0 && rows.every(r => r && r.closest("details.grp-d").dataset.k === lib), `${rows.filter(Boolean).length} of ${mine.length} rows`);
      check(`everyarr: each ${app} row links to its title in ${app}, named ${app}`, mine.length > 0 && mine.every(f => { const a = $(`#r-${f.id} a[title="open in ${app}"]`); return f.arr && a && a.getAttribute("href") === f.arr && a.textContent === app; }), mine.map(f => f.arr).join(" "));
    }
    const shown = txt("#findings") + txt("#s-run") + txt("#today-body");
    check("everyarr: nothing on the page reads undefined, NaN or [object Object]", !/undefined|NaN|\[object /.test(shown), (shown.match(/.{0,40}(undefined|NaN|\[object ).{0,40}/) || [""])[0]);
  }
  check(`${EDGE}: no JavaScript errors`, errors.length === 0, errors.slice(0, 3).join(" | "));
  let bad = 0; for (const [ok, name, info] of results) { console.log((ok ? "PASS " : "FAIL ") + name + (info ? `  [${info}]` : "")); if (!ok) bad++; }
  console.log(`\n${bad} failure(s) of ${results.length} (edge case: ${EDGE})`); process.exit(bad ? 1 : 0);
}
// U11 the guided first visit. Every other check in this file runs on a page that has seen the tour already (the storage line above); this persona opens fresh pages of its own:
// a first open, the walk through the steps pointing at real elements, Skip on every step, never again on the next load, Show the tour again, Escape, and the cases where it must stay away.
async function openPage({ state = data.state, settings = data.settings, seen = null, storage = true, hash = "", demo = false, slow = 0, full = false, setup = null } = {}) {   // slow: the state answers that late; full: about/hooks/setup answered from the fixtures too; settings: a world's own Settings answer
  const errs = [], sent = []; const vc2 = new VirtualConsole(); vc2.on("jsdomError", e => errs.push(String(e.message || e))); vc2.on("error", m => errs.push(String(m)));
  const dm = new JSDOM(html, { runScripts: "dangerously", pretendToBeVisual: true, url: "http://auditarr.test/" + hash, virtualConsole: vc2, beforeParse(pw) {
    pw.fetch = async (url, opts) => {
      const u = String(url); const body = (t) => ({ ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => JSON.parse(t), text: async () => t });
      if (opts && opts.method === "POST") { sent.push({ url: u, body: opts.body }); return body(u.includes("api/tryone") ? JSON.stringify({ ok: true, title: "Harbour Lights", files: 18 }) : "{}"); }
      if (setup && u.includes("api/setup")) return body(JSON.stringify(setup));   // a world that brings its own Setup answer
      if (u.includes("api/state")) { if (slow) await sleep(slow); return body(state); } if (u.includes("api/history")) return body(data.history); if (u.includes("api/settings")) return body(settings); if (u.includes("api/trash")) return body(data.trash);
      for (const n of full ? ["about", "hooks", "setup"] : []) if (u.includes("api/" + n)) return body(fixture(n));
      if (u.includes("api/setup")) return body(JSON.stringify({ services: [], first_run_done: true, runs: 1, complete: true, roots: [] }));
      return { ok: false, status: 404, headers: { get: () => "" }, json: async () => ({}) };
    };
    pw.setInterval = () => 0; pw.HTMLElement.prototype.scrollIntoView = function () {}; pw.scrollTo = () => {};
    if (demo) pw.DEMO = {};   // what uibot/make_demo.py defines on the static demo page
    if (!storage) Object.defineProperty(pw, "localStorage", { get() { throw new Error("storage refused"); } });   // a private window
    else if (seen) pw.localStorage.setItem("auditarr.tour", seen);
  } });
  const pw = dm.window, pd = pw.document; for (let i = 0; i < 100 && !pd.querySelector("#f-count").textContent; i++) await sleep(50);   // a 2,000-row world takes a moment to draw
  await sleep(250);
  return { w: pw, d: pd, q: sel => pd.querySelector(sel), errs, sent, on: () => !!pd.querySelector("#tour"), step: () => (pd.querySelector("#tour") || { dataset: {} }).dataset.step || "", n: () => (pd.querySelector("#tour-n") || {}).textContent || "",
    press: async sel => { pd.querySelector(sel).click(); await sleep(40); }, stored: () => { try { return pw.localStorage.getItem("auditarr.tour"); } catch (e) { return null; } }, close: () => pw.close() };
}
async function lossGuardPersona() {   // loss guard: the two Today notices about what the apps delete themselves, and the setting that sizes one of them
  const loss = { kind: "loss", sev: "medium", check: "NIGHT_LOSS", files: 576, title: "Harbour Lights (Sonarr): 576 of its 576 files gone since the audit on 2026-12-20 05:00",
                 why: "Sonarr's History shows that Sonarr deleted 576 of these files. Its recycling bin is off, so deleted files can only come back from a backup." };
  const bin = { kind: "recycle", sev: "low", check: "RECYCLE_BIN", app: "sonarr", title: "Sonarr keeps no copy of what it deletes",
                why: "Deleting something in Sonarr removes its files for good. Set a folder under Settings → Media Management → Recycling Bin (Show Advanced), and deleted files wait there first. Auditarr looks again once a day." };
  // on a real server (the staged copy, the nightly check) Today may carry its own loss and recycling-bin lines (2026-12-23: Radarr, Sonarr and
  // Whisparr have no bin): the persona checks its two lines alone, so those are taken out first
  const o = JSON.parse(data.state), live = ((o.today && o.today.needs) || []).filter(n => n.kind !== "loss" && n.kind !== "recycle");
  o.today = Object.assign({}, o.today || {}, { needs: [loss].concat(live, [bin]) });
  o.names = Object.assign({}, o.names || {}, { NIGHT_LOSS: "Many files gone at once", RECYCLE_BIN: "No recycling bin" });
  const set = JSON.parse(data.settings);   // the fixture may come from a copy older than the setting: the item as the server lists it
  if (!set.items.some(i => i.name === "NIGHT_LOSS_FILES")) set.items.push({ name: "NIGHT_LOSS_FILES", kind: "int", default: "50", env: null, saved: null, value: "50", source: "default", help: "when one audit finds more than this many files gone or no longer listed since the audit before, from one show or movie or from all of one app's titles together, Today says so (0 = off)" });
  const p = await openPage({ state: JSON.stringify(o), settings: JSON.stringify(set) }); const txt = sel => (p.q(sel) || { textContent: "" }).textContent;
  const items = [...p.d.querySelectorAll("#today-body li")].filter(l => l.querySelector(".chip")), li = items.find(l => /Harbour Lights/.test(l.textContent)), lb = items.find(l => /keeps no copy/.test(l.textContent));
  check("loss guard: Today lists 'Many files gone at once' first under Needs you, with the title, how many files went and what Sonarr's History says", !!li && items[0] === li && /^Waiting Many files gone at once Harbour Lights \(Sonarr\): 576 of its 576 files gone since the audit on 2026-12-20 05:00/.test(li.textContent.trim()) && /Sonarr deleted 576 of these files/.test(li.textContent) && /only come back from a backup/.test(li.textContent), items.map(l => l.textContent.slice(0, 90)).join(" | "));
  check("loss guard: the recycling-bin line is FYI, names the app and says where to set it", !!lb && /^FYI No recycling bin Sonarr keeps no copy of what it deletes/.test(lb.textContent.trim()) && /removes its files for good/.test(lb.textContent) && /Settings → Media Management → Recycling Bin/.test(lb.textContent), lb ? lb.textContent.slice(0, 200) : "no line");
  check("loss guard: the loss line has no button (the fix is in the app itself) and counts in the summary; the recycling-bin line does not count (QA r7 L6)", !!li && !!lb && !li.querySelector("button") && new RegExp("^" + (items.length - 1) + " need you").test(txt("#today-sum")), txt("#today-sum").slice(0, 80));
  const ok = lb && lb.querySelector("button[data-binok]");
  check("loss guard: the recycling-bin line has a 'Got it' button for that app", !!ok && ok.textContent === "Got it" && ok.dataset.binok === "sonarr", lb ? lb.innerHTML.slice(-300) : "no line");
  if (ok) { ok.click(); await sleep(40); }
  const yes = lb && lb.querySelector(".confirm button.primary");
  check("loss guard: 'Got it' asks first and sends nothing yet", !!yes && /hide this line until the setting changes/.test(lb.textContent) && !p.sent.some(x => x.url.includes("api/recycle_ok")), lb ? lb.textContent.slice(-120) : "");
  if (yes) { yes.click(); await sleep(150); }
  const hid = p.sent.find(x => x.url.includes("api/recycle_ok")); let hb = null; try { hb = JSON.parse(hid.body); } catch (e) {}
  check("loss guard: yes posts that app to /api/recycle_ok, and nothing else", !!hb && hb.app === "sonarr" && Object.keys(hb).length === 1, JSON.stringify(p.sent.map(x => x.url)).slice(0, 200));
  await p.press("nav button[data-tab=settings]"); await sleep(150);
  const inp = p.q("#settings [data-set=NIGHT_LOSS_FILES]"), tr = inp && inp.closest("tr"), grp = tr && tr.closest("details");
  check("loss guard: Settings shows NIGHT_LOSS_FILES in the simple view under 'What counts as a problem', with a plain label and its value", !!inp && inp.value === "50" && !tr.classList.contains("adv-only") && /What counts as a problem/.test(grp.querySelector("summary").textContent) && /more than this many files go between two audits, from one show or movie or from one app as a whole \(0 = never\)/.test(tr.cells[0].textContent), tr ? tr.textContent.slice(0, 200) : "no control");
  if (inp) { inp.value = "200"; await p.press("#save-settings"); await sleep(100); }
  const sent = p.sent.find(x => x.url.includes("api/settings")); let sb = null; try { sb = JSON.parse(sent.body); } catch (e) {}
  check("loss guard: Save posts the new number, and nothing else", !!sb && sb.set && sb.set.NIGHT_LOSS_FILES === "200" && Object.keys(sb.set).length === 1, JSON.stringify(sb).slice(0, 200));
  check("loss guard: no JavaScript error on the way", p.errs.length === 0, p.errs.slice(0, 2).join(" | ")); p.close();
}
async function tryOnePersona() {   // #19: one show before the whole library, and progress in words on the first page
  const world = f => { const o = JSON.parse(data.state); f(o); return JSON.stringify(o); };
  const idle = { phase: "idle", detail: "", done: 0, total: 0, recent: [], actions: [], say: "", trial: null };
  const ahead = o => { o.setup = { arrs: ["sonarr"], bazarr: false, plex: false, first_run_done: false, degraded: [] }; o.progress = idle; };   // connected, the first audit not started yet
  const setupAhead = { services: [], first_run_done: false, runs: 0, complete: true, roots: [], trial: null };
  const txt = (p, sel) => (p.q(sel) || { textContent: "" }).textContent;
  let p = await openPage({ hash: "#setup", state: world(ahead), setup: setupAhead }); await sleep(200);
  check("try one show: Setup offers it under the first-audit button, with a box for the title and how long it takes", !!p.q("#tryone") && !p.q("#tryone").disabled && !!p.q("#tryone-show") && !!p.q("#runnow2") && /Try it on one show first/.test(txt(p, "#setup")) && /about two minutes/.test(txt(p, "#setup")) && /Nothing in your library is changed/.test(txt(p, "#setup")), txt(p, "#setup").slice(-300));
  check("try one show: the 'no audit yet' banner mentions it too", /Try it on one show first/.test(txt(p, "#setup-banner")), txt(p, "#setup-banner").slice(0, 200));
  check("try one show: nothing is shown as running before it is pressed", p.q("#today-run").classList.contains("hidden") && txt(p, "#today-run") === "");
  if (p.q("#tryone-show")) p.q("#tryone-show").value = "  Harbour Lights "; if (p.q("#tryone")) { p.q("#tryone").focus(); await p.press("#tryone"); } await sleep(200);
  const went = p.sent.find(x => x.url.includes("api/tryone")); let wb = null; try { wb = JSON.parse(went.body); } catch (e) {}
  check("try one show: the press posts the typed title to /api/tryone, and nothing starts a whole audit", !!wb && wb.show === "Harbour Lights" && !p.sent.some(x => /api\/run/.test(x.url)), JSON.stringify(p.sent).slice(0, 200));
  check("try one show: the toast names the show that is being tried", /Trying it on Harbour Lights/.test(txt(p, "#toast")), txt(p, "#toast"));
  check("try one show: no JavaScript error on the way", p.errs.length === 0, p.errs.slice(0, 2).join(" | ")); p.close();
  p = await openPage({ hash: "#setup", state: world(ahead), setup: { ...setupAhead, complete: false } }); await sleep(200);
  check("try one show: the button waits, like the first-audit button, until an app is connected", !!p.q("#tryone") && p.q("#tryone").disabled && p.q("#runnow2").disabled); p.close();
  const trying = o => { ahead(o); o.progress = { ...idle, phase: "ffprobe", done: 4, total: 18, detail: "Harbour Lights (2019) - S01E04.mkv", say: "opened 4 of 18 · less than a minute left", trial: { title: "Harbour Lights", state: "running" } }; };
  p = await openPage({ hash: "#setup", state: world(trying), setup: setupAhead }); await sleep(200);
  check("try one show: while it runs Setup names the show, shows the count in words, and offers no second start", /Trying it on Harbour Lights:/.test(txt(p, "#setup")) && /opened 4 of 18 · less than a minute left/.test(txt(p, "#setup")) && /one show takes a couple of minutes/.test(txt(p, "#setup")) && !p.q("#tryone") && !p.q("#runnow2"), txt(p, "#setup").slice(-300));
  check("try one show: Today says which show is being tried and how far it is", !p.q("#today-run").classList.contains("hidden") && /Trying it on Harbour Lights\./.test(txt(p, "#today-run")) && txt(p, "#today-say") === "opened 4 of 18 · less than a minute left", txt(p, "#today-run")); p.close();
  const tried = { title: "Harbour Lights", app: "sonarr", files: 18, findings: 3, seconds: 95, state: "done" };
  p = await openPage({ hash: "#setup", state: world(o => { ahead(o); o.progress = { ...idle, phase: "done", trial: tried }; }), setup: { ...setupAhead, trial: tried } }); await sleep(200);
  check("try one show: afterwards Setup says what was tried and what came of it, and still offers the first audit", /Tried on Harbour Lights: 18 files checked, 3 things found/.test(txt(p, "#tryone-result")) && !!p.q("#tryone-result button[data-tab=findings]") && !!p.q("#runnow2") && /Try another show/.test(txt(p, "#tryone")), txt(p, "#tryone-result"));
  check("try one show: afterwards the banner says the try is done and the whole library is still ahead", /The try on Harbour Lights is done/.test(txt(p, "#setup-banner")) && /first audit/.test(txt(p, "#setup-banner")), txt(p, "#setup-banner").slice(0, 200));
  check("try one show: nothing is shown as running once it is done", p.q("#today-run").classList.contains("hidden"));
  await p.press("#tryone-result button[data-tab=findings]"); check("try one show: 'Show the findings' opens the Findings tab", !p.q("#tab-findings").classList.contains("hidden") && p.errs.length === 0, p.errs.slice(0, 2).join(" | ")); p.close();
  p = await openPage({ hash: "#setup", state: world(ahead), setup: { ...setupAhead, trial: { ...tried, findings: 0, files: 1 } } }); await sleep(200);
  check("try one show: a clean show says so, and one file is 'file' not 'files'", /Tried on Harbour Lights: 1 file checked, nothing wrong found/.test(txt(p, "#tryone-result")), txt(p, "#tryone-result")); p.close();
  p = await openPage({ state: world(o => { o.progress = { ...idle, phase: "checking", done: 1200, total: 14000, detail: "running checks", say: "checked 1,200 of 14,000 · about 18 minutes left" }; }) });
  check("progress: Today says how far a running audit is, in words, without opening the Live tab", !p.q("#today-run").classList.contains("hidden") && /An audit is running\./.test(txt(p, "#today-run")) && /Running the checks on every file/.test(txt(p, "#today-run")) && txt(p, "#today-say") === "checked 1,200 of 14,000 · about 18 minutes left" && p.q("#tab-live").classList.contains("hidden"), txt(p, "#today-run")); p.close();
  p = await openPage({ state: world(o => { o.progress = { ...idle, phase: "listing", detail: "asking for every file" }; }) });
  check("progress: a step with nothing to count shows the step alone, never an empty count", !p.q("#today-run").classList.contains("hidden") && /Asking Sonarr/.test(txt(p, "#today-run")) && !p.q("#today-say") && !/ of |undefined|NaN/.test(txt(p, "#today-run")), txt(p, "#today-run")); p.close();
  p = await openPage({ state: world(o => { o.progress = { ...idle, phase: "checking", done: 5, total: 10, say: "<img src=x onerror=alert(1)>", trial: { title: "<b>Bold & Brash</b>", state: "running" } }; }) });
  check("progress: a title or sentence with markup in it is shown as text", !p.q("#today-run img") && !p.q("#today-run b b") && /<b>Bold & Brash<\/b>/.test(txt(p, "#today-run")) && p.errs.length === 0, p.q("#today-run").innerHTML.slice(0, 200)); p.close();
  p = await openPage({ state: world(o => { o.progress = { ...idle }; }) }); check("progress: with nothing running Today has no such line", p.q("#today-run").classList.contains("hidden") && txt(p, "#today-run") === ""); p.close();
}
async function tourPersona() {
  const S0 = JSON.parse(data.state), st = S0.setup || {}, viewer = !!(S0.auth && S0.auth.role === "viewer");
  const waits = (Array.isArray(st.arrs) && st.arrs.length === 0) || st.first_run_done === false;   // setup or the first audit still ahead: the Setup page leads, the tour waits
  let p = await openPage(); const rows = p.d.querySelectorAll("#findings tr[id^=r-]").length, onFindings = !p.q("#tab-findings").classList.contains("hidden");
  const expect = rows > 0 && !waits && !S0.sandbox && onFindings;
  check(`tour: a first open ${expect ? "starts the guided visit" : "shows no guided visit (" + (S0.sandbox ? "the playground" : waits ? "setup comes first" : rows ? "another tab is open" : "no row to point at") + ")"}`, p.on() === expect, `tour ${p.on()} · rows ${rows} · waits ${waits}`);
  check("tour: a first open raises no JavaScript error", p.errs.length === 0, p.errs.slice(0, 2).join(" | "));
  if (!expect || EDGE) { p.close(); return; }   // the edge worlds check only whether it appears; the full walk runs on the main fixtures and on the live page
  const total = viewer ? 2 : 3, card = p.q("#tour-card"), label = p.d.getElementById(card.getAttribute("aria-labelledby") || "x"), desc = p.d.getElementById(card.getAttribute("aria-describedby") || "x");
  check("tour: the card is a dialog with a label and a description, and focus moved into it", card.getAttribute("role") === "dialog" && card.getAttribute("aria-modal") === "true" && !!label && !!label.textContent.trim() && !!desc && !!desc.textContent.trim() && card.contains(p.d.activeElement), `focus on ${p.d.activeElement && (p.d.activeElement.id || p.d.activeElement.tagName)}`);
  check("tour: step 1 points at Today and says what 'needs you' means", p.step() === "today" && /Needs you/.test(desc.textContent) && p.n() === `1 of ${total}` && p.q("#tour-back").classList.contains("hidden") && !!p.q("#tour-skip"), `${p.step()} · ${p.n()}`);
  await p.press("#tour-next"); const rowId = p.w.eval("TOURROW"), row = p.d.getElementById(rowId);
  check("tour: step 2 points at one real row of the list, with its group opened so the row can be seen", p.step() === "row" && !!row && !!row.closest("#findings") && row.closest("details").open && !!row.querySelector(".plain") && p.n() === `2 of ${total}`, `${p.step()} · row ${rowId}`);
  await p.w.eval("load()"); await sleep(60);
  check("tour: a redraw of the list under the tour keeps the step, the row and the focus", p.on() && p.step() === "row" && p.w.eval("TOURROW") === rowId && card.contains(p.d.activeElement));
  await p.press("#tour-back"); check("tour: Back returns to the step before", p.step() === "today" && card.contains(p.d.activeElement), p.step());
  await p.press("#tour-next");
  if (!viewer) { await p.press("#tour-next"); check("tour: step 3 points at that row's buttons and ends with Done", p.step() === "buttons" && !!row.querySelector("td.act button") && p.q("#tour-next").textContent === "Done" && /Nothing is ever deleted/.test(desc.textContent) && /undone/.test(desc.textContent), `${p.step()} · ${p.q("#tour-next").textContent}`); }
  else check("tour: a view-only account gets two steps, none about buttons it does not have", p.q("#tour-next").textContent === "Done" && p.step() === "row", p.step());
  await p.press("#tour-next"); const mark = p.stored();
  check("tour: Done closes it and remembers that it was seen", !p.on() && mark === "1", `stored ${mark}`); p.close();
  p = await openPage({ seen: mark }); check("tour: it does not appear on the next load", !p.on());
  p.q("nav button[data-tab=trash]").click(); await p.press("nav button.help");
  check("tour: the ? help panel offers Show the tour again", !p.q("#helpbox").classList.contains("hidden") && !!p.q("#tour-again"));
  await p.press("#tour-again");
  check("tour: Show the tour again brings it back on the Findings tab and puts the help panel away", p.on() && p.step() === "today" && p.q("#helpbox").classList.contains("hidden") && !p.q("#tab-findings").classList.contains("hidden"));
  p.d.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true })); const afterTab = p.d.activeElement;
  check("tour: Tab stays inside the card", p.q("#tour-card").contains(afterTab), afterTab && (afterTab.id || afterTab.tagName));
  p.d.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); await sleep(30);
  check("tour: Escape closes it and focus returns to the ? that opened the help", !p.on() && p.d.activeElement === p.q("nav button.help"), p.d.activeElement && (p.d.activeElement.id || p.d.activeElement.className)); p.close();
  for (let i = 0; i < total; i++) {
    p = await openPage(); for (let k = 0; k < i; k++) await p.press("#tour-next"); const at = p.n(); await p.press("#tour-skip"); const kept = p.stored(); p.close();
    const again = await openPage({ seen: kept }); check(`tour: Skip the tour works on step ${i + 1} and it stays away on the next load`, at === `${i + 1} of ${total}` && kept === "1" && !again.on(), `${at} · stored ${kept}`); again.close();
  }
  p = await openPage({ storage: false }); const shown = p.on(); if (shown) await p.press("#tour-skip"); await p.w.eval("load()"); await sleep(80);
  check("tour: where the browser refuses storage (a private window) it still shows once, and does not come back while the page stays open", shown && !p.on() && p.errs.length === 0, p.errs.slice(0, 2).join(" | ")); p.close();
  const world = f => { const o = JSON.parse(data.state); f(o); return JSON.stringify(o); };
  p = await openPage({ state: world(o => { o.sandbox = true; }) }); check("tour: the playground does not start it by itself", !p.on());
  await p.press("nav button.help"); await p.press("#tour-again"); check("tour: but Show the tour again works in the playground too", p.on()); p.close();
  p = await openPage({ demo: true }); const demoQuiet = !p.on(); await p.press("nav button.help"); await p.press("#tour-again"); check("tour: the static demo does not start it by itself either, and offers it in the help", demoQuiet && p.on()); p.close();
  p = await openPage({ state: world(o => { o.setup = { arrs: ["sonarr"], bazarr: false, plex: false, first_run_done: false, degraded: [] }; }) }); check("tour: it waits while the first audit has not finished, even with rows already listed", !p.on()); p.close();
  p = await openPage({ state: world(o => { o.setup = { arrs: [], bazarr: false, plex: false, first_run_done: false, degraded: [] }; }) }); check("tour: it never sits on top of the Setup page of a blank install", !p.on() && !p.q("#tab-setup").classList.contains("hidden")); p.close();
  p = await openPage({ hash: "#setup" }); const away = !p.on(); await p.press("nav button[data-tab=findings]"); check("tour: opened on another tab it waits, and starts when Findings is shown", away && p.on() && p.step() === "today"); p.close();
  p = await openPage({ state: world(o => { o.findings = []; }) }); const quiet = !p.on(); await p.press("nav button.help"); await p.press("#tour-again");
  check("tour: with nothing listed it does not start by itself; asked for, it is one step that says where findings will appear", quiet && p.on() && p.n() === "1 of 1" && /Nothing is listed right now/.test(p.q("#tour-p").textContent) && p.q("#tour-next").textContent === "Done", p.n());
  await p.press("#tour-next"); check("tour: and its Done closes it", !p.on()); p.close();
  if (!viewer) { p = await openPage({ state: world(o => { o.auth = { enabled: true, user: "owner", viewer: "guest", via: "login", role: "viewer" }; }) }); await p.press("#tour-next");
    check("tour: a view-only account is shown two steps and no step about buttons", p.n() === "2 of 2" && p.step() === "row" && p.q("#tour-next").textContent === "Done", p.n()); p.close(); }
}
(async () => {
  await sleep(400);
  await tourPersona();
  if (!EDGE) await tryOnePersona();
  if (!EDGE) await lossGuardPersona();
  const S = JSON.parse(data.state), F = S.findings;
  const FL = F.filter(f => !(f.busy || /^\[working: .+? \d\d:\d\d\]/.test(f.detail || "")));   // rows in the list: being-fixed rows sit in their own box (2026-11-13: 8 AI-subtitle redos running made the live check fail)
  if (EDGE && !["tidy", "livebusy", "agreed"].includes(EDGE)) return edgeChecks(S);   // tidy = a clean library, livebusy = every row of some kinds being fixed (seen live 2026-11-13), agreed = a re-grab hidden because two releases agree (seen live 2026-11-24): all must pass the full suite
  check("header shows last run + files", /last run/.test($("#s-run").textContent) && /files/.test($("#s-run").textContent), $("#s-run").textContent.slice(0, 90));
  const appsSeen = Object.entries((S.run || {}).files_by_app || {}).filter(([, n]) => n > 0).map(([a]) => a);   // only the apps this install has (a demo may run without Whisparr)
  if (appsSeen.length) check("header shows per-app counts", appsSeen.every(a => new RegExp(a + " \\d+").test($("#s-run").textContent)), $("#s-run").textContent.slice(0, 120));
  check("health chip rendered", /healthy|running|stale|failed/.test($("#s-health").textContent), $("#s-health").textContent);
  check("severity chips", $$("#s-sev .chip").length === 4);   // fixed: four severities exist, always
  check("Today panel rendered", /need you|nothing needs you/.test($("#today-sum").textContent) && /Needs you/.test($("#today-body").textContent), $("#today-sum").textContent.slice(0, 90));
  const libs = [...new Set(F.map(f => f.library))].sort();
  check("library dropdown lists every library", $$("#f-lib option").length === libs.length + 1, $$("#f-lib option").map(o => o.textContent).join(" | "));
  const kinds = [...new Set(F.map(f => f.check))]; check("check dropdown lists every kind of problem", $$("#f-check option").length === kinds.length + 1, $$("#f-check option").length + " options for " + kinds.length + " kinds");
  const shows = new Set(FL.map(f => (f.title || "").replace(/ S\d+E\d+.*$/, "").replace(/ \(\d{4}\)$/, "")));
  const groups0 = $$("#findings details.grp-d").length; check("findings grouped by show", groups0 > 0 && groups0 <= shows.size && (shows.size < 2 || groups0 > 1), `${groups0} groups for ${shows.size} titles`);
  check("a Whisparr scene's title (site - scene (date)) groups under its site, like an episode under its show", w.eval("showOf('Studio Scenes - First Scene (2024-03-01)')") === "Studio Scenes" && w.eval("showOf('Alpha Show S01E02')") === "Alpha Show", w.eval("showOf('Studio Scenes - First Scene (2024-03-01)')"));   // #42
  const plexN = FL.filter(f => f.plex && f.severity !== "low").length, arrN = FL.filter(f => f.arr && f.severity !== "low").length, plexLinks = $$("#findings a[title='open in Plex']").length, anyLinks = $$("#findings a[title^='open in']").length;
  check("rows have Plex + arr links when the data has them", (plexN === 0 || plexLinks > 0) && (arrN === 0 || anyLinks > 0), `${plexLinks} plex links for ${plexN} findings with one`);
  // severity filter: 'low' is unchecked by default -> enabling it adds rows
  const rows0 = $$("#findings tr[id^=r-]").length; $$(".sev").find(c => c.value === "low").click(); $$(".sev").find(c => c.value === "low").dispatchEvent(new w.Event("change")); await sleep(50);
  const rows1 = $$("#findings tr[id^=r-]").length, lowN = F.filter(f => f.severity === "low").length;
  check("enabling low severity shows the low rows", rows1 >= rows0 && (lowN === 0 || rows1 > rows0 || rows0 >= F.length), `${rows0} -> ${rows1} (${lowN} low findings)`);
  // library filter
  const sel = $("#f-lib"); sel.value = libs[0]; sel.dispatchEvent(new w.Event("change")); await sleep(50);
  check("library filter narrows the count line", new RegExp(libs[0]).test($("#f-count").textContent) && $$("#findings tr[id^=r-]").length <= rows1, $("#f-count").textContent.slice(0, 80));
  sel.value = ""; sel.dispatchEvent(new w.Event("change")); await sleep(50);
  // group by library
  $("#f-group").value = "library"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(50);
  const libsL = new Set(FL.map(f => f.library)).size; check("group by library -> one section per library", $$("#findings details.grp-d").length === libsL, $$("#findings details.grp-d").length + " vs " + libsL);
  $("#f-group").value = "check"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(50);
  const kindsL = new Set(FL.map(f => f.check)).size; check("group by check works", $$("#findings details.grp-d").length === kindsL, $$("#findings details.grp-d").length + " vs " + kindsL);
  $("#f-group").value = "show"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(50);
  // check-specific buttons
  const has = code => F.some(f => f.check === code);
  const shown = code => F.filter(f => f.check === code && $(`#r-${f.id}`));   // only rows the page draws under the current filters can carry buttons (low rows are hidden by default; seen on production 2026-11-12)
  const btn = (sel) => $$(sel).length;
  if (has("MISSING_EPISODE")) check("missing episodes get a search button, no re-grab", btn("button[data-act=search]") > 0 && !F.filter(f => f.check === "MISSING_EPISODE").some(f => $(`#r-${f.id} button[data-act=regrab]`)));
  if (has("AUDIO_OFFSET")) check("intentional audio offsets hide fix sync", !F.filter(f => f.check === "AUDIO_OFFSET" && /intentional/.test(f.detail)).some(f => $(`#r-${f.id} button[data-act=fixsync]`)));
  if (shown("DUB_ONLY").length) check("dub-only rows get re-grab", shown("DUB_ONLY").some(f => $(`#r-${f.id} button[data-act=regrab]`)));
  if (shown("NO_SUBS").some(f => f.app === "sonarr")) check("no-subs rows get find subs", shown("NO_SUBS").filter(f => f.app === "sonarr").some(f => $(`#r-${f.id} button[data-act=subsearch]`)));
  if (shown("HI10P").length) check("HI10P movies get re-grab, anime does not", shown("HI10P").every(f => !!$(`#r-${f.id} button[data-act=regrab]`) === (f.library !== "Anime" && !/^\[(two releases agree|working:)/.test(f.detail || ""))));   // the page hides it on purpose when the replacement has the same problem, and while a job is running
  const BULKABLE = new Set(["NO_SUBS", "UND_AUDIO_NO_SUBS", "RUNTIME_SHORT", "SAMPLE_FILE", "RES_MISLABELED", "CORRUPT_HEADER", "NO_AUDIO", "NO_VIDEO", "RUNTIME_LONG", "DUB_ONLY", "AV1"]);   // mirrors the page's bulk rules
  const perTitle = F.filter(f => BULKABLE.has(f.check) || f.app === "disk").reduce((m, f) => { const k = (f.title || "").replace(/ S\d+E\d+.*$/, ""); m[k] = (m[k] || 0) + 1; return m; }, {}); const biggest = Math.max(0, ...Object.values(perTitle));
  check("group headers offer bulk buttons when a title has several fixable rows", biggest < 2 || btn("button[data-bulk]") > 0, `${btn("button[data-bulk]")} bulk buttons, biggest title has ${biggest} fixable rows`);
  check("fix-tag box pre-filled with a language", $$("input[id^=lang-]").every(i => /^[a-z]{3}$/.test(i.value)), $$("input[id^=lang-]").length + " boxes");
  // ignore -> inline confirm -> no
  const ign = $("button[data-ign]"); ign.click(); await sleep(30);
  check("ignore shows inline confirm", !!$(".confirm")); $(".confirm button:last-child").click(); await sleep(30); check("confirm 'no' restores the button", !$(".confirm") && !!$("button[data-ign]"));
  // ignore -> yes -> POST sent
  $("button[data-ign]").click(); await sleep(30); $(".confirm button.primary").click(); await sleep(100);
  check("ignore 'yes' posts to /api/ignore", posts.some(p => p.url.includes("api/ignore")), posts.map(p => p.url).join(","));
  // a group the user opened must survive a background refresh
  const closed = $$("#findings details.grp-d").find(d => !d.open); if (closed) { closed.open = true; const k = closed.dataset.k; await w.load(); await sleep(100); check("open group survives a background refresh", !!$$("#findings details.grp-d").find(d => d.dataset.k === k && d.open), k); }
  // tabs
  for (const t of ["trash", "actions", "history", "settings", "live"]) { $(`nav button[data-tab=${t}]`).click(); await sleep(150); check(`tab ${t} visible`, !$(`#tab-${t}`).classList.contains("hidden")); }
  check("trash tab lists items or empty note", $("#trash").textContent.length > 10);   // fixed: either a table or the sentence "nothing in the trash" is rendered
  check("actions tab shows the re-grab tracker", /pending|imported|same_defect|restored|no re-grabs/.test($("#regrabs").textContent));
  check("history tab draws the chart + runs table", !!$("#history svg") && $$("#history table tr").length > 2, $$("#history table tr").length + " rows");
  const SET = JSON.parse(data.settings);
  check("settings tab renders one control per setting", $$("#settings [data-set]").length === SET.items.length, `${$$("#settings [data-set]").length}/${SET.items.length}`);
  $$("#settings [data-set]")[0].value = "dryrun"; $("#save-settings").click(); await sleep(100);
  check("settings save posts to /api/settings", posts.some(p => p.url.includes("api/settings")));
  // #150: a place for the Whisper address, with a Test like the other apps' Test, shown in the simple view
  { const box = $("#settings [data-set=WHISPER_URLS]"), row = box && box.closest("tr"), grp = box && box.closest("details");
    check("Settings has a Whisper address box with an example address and a Test button, in the simple view", !!box && /^http:\/\/192\.168\.1\.10:9000$/.test(box.placeholder) && !!$("#whisper-test") && !row.classList.contains("adv-only") && !grp.classList.contains("adv-only") && /Whisper \(speech-to-text\)/.test(grp.querySelector("summary").textContent), box && box.outerHTML.slice(0, 160));
    check("...with the plain state under it (not set up, or which address and where it came from)", !!row && /Whisper is not set up\.|Auditarr uses Whisper at \S+(, \S+)*, (saved in Settings|set on the container|found on this Docker network|taken from Bazarr|found here before)|Whisper did not answer at \S+(, \S+)* just now/.test(row.textContent), row && row.textContent.slice(0, 200));
    if (box) { box.value = " http://192.168.1.10:9000 "; const n0 = posts.length; $("#whisper-test").click(); await sleep(60); const p = posts.slice(n0).find(x => x.url.includes("api/test_connection")), b = p ? JSON.parse(p.body) : {};
      check("Test posts the typed address as a Whisper test", b.kind === "whisper" && b.url === "http://192.168.1.10:9000", p && p.body);
      check("...and shows that Whisper answers, with its name", /Whisper answers · Whisper Asr Webservice/.test($("#whisper-st").textContent) && $("#whisper-test").textContent === "Test" && !$("#whisper-test").disabled, $("#whisper-st").textContent);
      WHISPER_TEST = { kind: "whisper", ok: false, error: "That host name cannot be found.", fix: "Check the spelling of the address.", endpoints: [] }; $("#whisper-test").click(); await sleep(60);
      check("...or why it does not, in words", /That host name cannot be found\. Check the spelling/.test($("#whisper-st").textContent) && $("#whisper-st .chip.critical"), $("#whisper-st").innerHTML.slice(0, 200));
      box.value = ""; WHISPER_TEST = { kind: "whisper", ok: false, unset: true, error: "Whisper is not set up.", fix: "Type the address of your Whisper service, for example http://192.168.1.10:9000.", endpoints: [] }; const n1 = posts.length; $("#whisper-test").click(); await sleep(60);
      check("...an empty box tests what is in use, and 'not set up' is not shown as an error", posts.slice(n1).some(x => x.url.includes("api/test_connection") && JSON.parse(x.body).url === "") && $("#whisper-st .chip.medium") && !$("#whisper-st .chip.critical"), $("#whisper-st").innerHTML.slice(0, 200));
      WHISPER_TEST = { kind: "whisper", ok: true, name: "Whisper Asr Webservice 1.9.1", urls: ["http://192.168.1.10:9000"], endpoints: [] }; } }
  check("live tab shows phase", /phase/.test($("#l-st").textContent));
  $("nav button[data-tab=space]").click(); await sleep(100); const sp = S.space || {};
  if ((sp.watched_cold || []).length || (sp.never_watched || []).length) check("space tab lists cold + never-watched with archive buttons", $$("#space table").length >= 1 && $$("#space button[data-archive]").length >= 1 && /Watched/.test($("#space").textContent) && /Never watched/.test($("#space").textContent), $$("#space table").length + " tables, " + $$("#space button[data-archive]").length + " archive buttons");
  $("nav button[data-tab=findings]").click(); await sleep(50);
  // whisper tool
  $("#w-show").value = "Paper Lanterns"; $("#w-season").value = "1"; $("#w-go").click(); await sleep(30); $(".confirm button.primary").click(); await sleep(100);
  check("whisper tool posts show+season", posts.some(p => p.url.includes("api/whisper") && /Paper Lanterns/.test(p.body)));
  check("whole-show button comes back after its confirm (no box stuck on 'working…')", !!$("#w-go") && !$$(".confirm").some(c => /working/.test(c.textContent)));   // seen on the public demo 2026-11-11
  // ---- usability (Layer 1): plain words first, codes only as tooltips, verbs on buttons, help and undo
  const rowsAll = $$("#findings tr[id^=r-]"); check("every row leads with a plain-language sentence", rowsAll.length > 0 && rowsAll.every(r => r.querySelector(".plain") && r.querySelector(".plain").textContent.trim().length > 15), rowsAll.length + " rows");   // fixed: a sentence is longer than 15 characters; not a row count
  const codeOf = Object.fromEntries(F.map(f => [`r-${f.id}`, f.check]));   // the exact code per row: HI10P and AV1 have no underscore, so a pattern cannot recognise them
  const rawCode = /\b[A-Z]{2,}_[A-Z_]{2,}\b/; check("group headers show no raw check codes", $$("#findings .grp-head").every(sm => !rawCode.test(sm.textContent)), ($$("#findings .grp-head").find(sm => rawCode.test(sm.textContent)) || {}).textContent);
  check("row problem column shows names, codes only in tooltips", rowsAll.slice(0, 200).every(r => !rawCode.test(r.children[1].textContent) && codeOf[r.id] === r.children[1].title), (rowsAll.find(r => rawCode.test(r.children[1].textContent)) || { children: [0, { textContent: "" }] }).children[1].textContent);
  const jargon = /^(re-grab|regrab|fix tag|fixtag|subsearch|plexrefresh|fixsync|fixheader|remuxmkv|subtag|acceptlang|verify content|quarantine)$/i;
  check("buttons use plain verbs, not arr jargon", !$$("#findings button").some(x => jargon.test(x.textContent.trim())), ($$("#findings button").find(x => jargon.test(x.textContent.trim())) || {}).textContent);
  check("severity chips use plain words", $$("#s-sev .chip").every(c => /won't play|wrong|waiting|FYI/i.test(c.textContent)), $$("#s-sev .chip").map(c => c.textContent).join(","));
  if (shown("NO_SUBS").some(f => f.app === "sonarr")) check("no-subs rows offer AI subtitles", shown("NO_SUBS").filter(f => f.app === "sonarr").some(f => $(`#r-${f.id} button[data-act=whisper]`)));
  check("page starts in simple view (technical tabs hidden)", d.body.classList.contains("simple") && $("nav button[data-tab=history]").classList.contains("adv-only"));
  $("#adv-toggle").click(); await sleep(30); check("Advanced toggle switches the view", !d.body.classList.contains("simple") && /Simple/.test($("#adv-toggle").textContent)); $("#adv-toggle").click(); await sleep(30);
  $("button[data-help=start]").click(); await sleep(30); check("help button opens the help panel", !$("#helpbox").classList.contains("hidden") && /How this page works/.test($("#helpbox").textContent));
  $("#help-close").click(); await sleep(30); check("help panel closes", $("#helpbox").classList.contains("hidden"));
  const rg = $("#findings button[data-act=regrab]"); if (rg) { rg.click(); await sleep(30); $(".confirm button.primary").click(); await sleep(150); check("file moves offer Undo in the toast", /Undo/.test($("#toast").textContent) && !!$("#toast button"), $("#toast").textContent.slice(0, 80)); }
  if (!EDGE) { $("nav button[data-tab=setup]").click(); await sleep(250); const ws = $("#whisper-setup");
    check("#150: Setup says Whisper is optional and not set up, with the way to Settings", !!ws && /not set up/.test(ws.querySelector(".chip").textContent) && /optional/.test(ws.textContent) && !!ws.querySelector("button[data-tab=settings]"), ws && ws.textContent.slice(0, 160)); }
  // #150: Whisper not set up: the rows that need it say so instead of offering a press that can only fail, and the jobs list says it once
  { const keep = data.state, st = JSON.parse(keep), sev0 = $$(".sev").map(c => c.checked), grp0 = $("#f-group").value;
    st.whisper_engine = { set_up: false, active: "", note: "Whisper is not set up. It is optional and checks subtitle timing and the spoken language. Add its address in Settings, or turn on Whisper in Bazarr's providers.", said_from: "" }; st.whisper_live = [];
    const rowsOf = () => F.filter(f => f.check === "UND_AUDIO_NO_SUBS" && f.app === "sonarr").map(f => $(`#r-${f.id}`)).filter(Boolean);
    const showAll = async () => { $$(".sev").forEach(c => { c.checked = true; }); $("#f-group").value = "check"; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); $$("#findings details.grp-d").forEach(d => { d.open = true; }); await sleep(50); };
    data.state = JSON.stringify(st); $("nav button[data-tab=findings]").click(); await w.load(); await sleep(100); await showAll(); const off = rowsOf();
    if (F.some(f => f.check === "UND_AUDIO_NO_SUBS" && f.app === "sonarr")) check("Whisper not set up: rows that need it say so and offer no 'Detect the language' press", off.length > 0 && off.every(r => !r.querySelector("button[data-act=langdetect]") && /Whisper is not set up/.test(r.textContent)), `${off.length} rows`);
    $("nav button[data-tab=actions]").click(); await sleep(100);
    check("...and the jobs list says it once, with the way to Settings", $$("#whisper-off").length === 1 && /Whisper is not set up\./.test($("#whisper-off").textContent) && !!$("#whisper-off button[data-tab=settings]"), $("#jobs").textContent.slice(0, 160));
    // QA r7 M4: found before, not reachable now: the presses stay (they say 'did not answer' when they run), the jobs list says it did not answer
    st.whisper_engine = { set_up: true, down: true, active: "", note: "Whisper did not answer at http://192.168.1.10:9000 just now. It worked here before, so the checks that need it wait and run when it is back.", said_from: "found here before" };
    data.state = JSON.stringify(st); $("nav button[data-tab=findings]").click(); await w.load(); await sleep(100); await showAll(); const dn = rowsOf();
    if (F.some(f => f.check === "UND_AUDIO_NO_SUBS" && f.app === "sonarr")) check("Whisper found before but not answering now: the rows keep their press and never say 'not set up'", dn.length > 0 && dn.some(r => r.querySelector("button[data-act=langdetect]")) && !dn.some(r => /not set up/.test(r.textContent)), `${dn.length} rows`);
    $("nav button[data-tab=actions]").click(); await sleep(100);
    check("...and the jobs list says it did not answer, not 'not set up'", $$("#whisper-down").length === 1 && !$("#whisper-off") && /did not answer/.test($("#whisper-down").textContent) && !/not set up/.test($("#jobs").textContent), $("#jobs").textContent.slice(0, 160));
    data.state = keep; $("nav button[data-tab=findings]").click(); await w.load(); await sleep(100); await showAll(); const on = rowsOf();
    if (F.some(f => f.check === "UND_AUDIO_NO_SUBS" && f.app === "sonarr")) check("...with Whisper there, the rows offer the press again and the line is gone", on.length > 0 && on.some(r => r.querySelector("button[data-act=langdetect]")) && !on.some(r => /Whisper is not set up/.test(r.textContent)) && !$("#whisper-off") && !$("#whisper-down"), `${on.length} rows`);
    $$(".sev").forEach((c, i) => { c.checked = sev0[i]; }); $("#f-group").value = grp0; $("#f-group").dispatchEvent(new w.Event("change")); await sleep(80); }
  // Q32: press every button once. The Save-connections bug lived in a button no test ever pressed. Confirm boxes are accepted; nothing may throw.
  const HOOKS = ["data-act", "data-bulk", "data-archive", "data-restore", "data-jump", "data-hook", "data-test", "data-use", "data-retry", "data-searchshow", "data-igncheck", "data-ignshow", "data-ign", "data-purge"];
  const IDS = ["about-check", "apply-refresh", "dev-save", "discover", "reset-settings", "run-selftest", "s-go", "w-go", "theme-toggle", "runnow", "runnow2", "tryone", "save-setup", "save-settings", "adv-toggle", "hook-save", "whisper-test"];
  const NAVIGATES = new Set(["logout", "update-now"]);   // these leave or reload the page, which jsdom cannot do; covered by tests/authz.py and the deploy drill
  const errorsBefore = errors.length; const pressedHooks = new Set(), pressedIdSet = new Set(); let pressedTotal = 0;
  for (const tab of ["findings", "trash", "actions", "space", "history", "settings", "setup", "about"]) {
    const tb = $(`nav button[data-tab=${tab}]`); if (!tb) continue; tb.click(); await sleep(120);
    const seen = new Set();   // one press per kind of button (id, or hook + its value): hundreds of identical row buttons share one handler
    const sig = b => b.id || HOOKS.filter(h => b.hasAttribute(h)).map(h => (h === "data-act" || h === "data-bulk") ? `${h}=${b.getAttribute(h)}` : h).join("|") || b.textContent.trim().slice(0, 24);   // per action kind, not per row
    for (let round = 0; round < 2; round++) {   // re-renders after a press can reveal new kinds of button
      for (const b of $$(`#tab-${tab} button`)) {
        if (b.disabled || b.dataset.tab || b.dataset.help || b.closest(".confirm") || NAVIGATES.has(b.id)) continue;
        const k = sig(b); if (seen.has(k)) continue; seen.add(k); pressedTotal++;
        for (const h of HOOKS) if (b.hasAttribute(h)) pressedHooks.add(h);
        if (b.id && IDS.includes(b.id)) pressedIdSet.add(b.id);
        const t1 = Date.now(); try { b.click(); } catch (e) { errors.push(`click ${k}: ${e}`); }
        await sleep(15); if (process.env.SWEEP_LOG) console.log(`sweep ${tab} ${k} ${Date.now() - t1} ms`);
        const yes = $(".confirm button.primary"); if (yes) { try { yes.click(); } catch (e) { errors.push(`confirm ${k}: ${e}`); } await sleep(30); }
      }
    }
  }
  for (const b of $$("button").filter(b => !b.closest("[id^=tab-]") && !b.dataset.tab && !b.dataset.help && !b.disabled && !b.closest(".confirm") && !NAVIGATES.has(b.id))) {   // header and nav extras: refresh, update chip, theme, view toggle
    const k = b.id || b.textContent.trim().slice(0, 24); pressedTotal++; if (b.id && IDS.includes(b.id)) pressedIdSet.add(b.id);
    try { b.click(); } catch (e) { errors.push(`click ${k}: ${e}`); }
    await sleep(15); const yes = $(".confirm button.primary"); if (yes) { try { yes.click(); } catch (e) { errors.push(`confirm ${k}: ${e}`); } await sleep(30); }
  }
  $("nav button[data-tab=findings]").click(); await sleep(50);
  check("every button on every tab can be pressed without a JavaScript error", errors.length === errorsBefore, errors.slice(errorsBefore, errorsBefore + 3).join(" | ") || `${pressedTotal} presses`);
  const namedPresent = IDS.filter(id => $("#" + id) && !$("#" + id).disabled && !NAVIGATES.has(id)); const missedIds = namedPresent.filter(id => !pressedIdSet.has(id));
  const bulkOffered = HOOKS.includes("data-bulk") && $$("button[data-bulk]").length > 0;   // group-wide buttons exist only when a group holds more than one row of the same kind: a live page may have none (seen on staging 2026-11-12)
  check("the press-everything sweep reached the action hooks the fixture offers and every enabled named button on the page", pressedHooks.has("data-act") && (pressedHooks.has("data-bulk") || !bulkOffered) && missedIds.length === 0, `${[...pressedHooks].join(",")} · ${pressedIdSet.size}/${namedPresent.length} named buttons; missed: ${missedIds.join(",") || "none"}`);
  check("no JavaScript errors during the session", errors.length === 0, errors.slice(0, 3).join(" | "));
  let bad = 0; for (const [ok, name, info] of results) { console.log((ok ? "PASS " : "FAIL ") + name + (info ? `  [${info}]` : "")); if (!ok) bad++; }
  console.log(`\n${bad} failure(s) of ${results.length}`); process.exit(bad ? 1 : 0);
})().catch(e => { console.error("BOT CRASH", e); process.exit(2); });
