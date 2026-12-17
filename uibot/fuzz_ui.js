// Q34: fuzz the page's data. Loads ui.html once in jsdom, then feeds it hundreds of mangled copies of the real state
// (missing fields, nulls, empty lists, wrong types, huge strings, odd unicode) and re-renders every tab. No JavaScript error allowed.
// Usage: node fuzz_ui.js <ui.html> <fixtures dir> [iterations=400] [seed=7]      Exit 1 when any mangled state throws.
// #56: first replays every case in uibot/found/ (a state that broke the page once); a new failure is saved there as a small JSON file to commit. Iterations 0 = replay only.
const fs = require("fs"), path = require("path"), crypto = require("crypto");
const { JSDOM, VirtualConsole } = require("jsdom");
const [,, uiPath, dataDir, nArg, seedArg] = process.argv; const N = +(nArg || 400); let seed = +(seedArg || 7); const seed0 = seed;
const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff; const pick = a => a[Math.floor(rnd() * a.length)];
const html = fs.readFileSync(uiPath, "utf8");
const data = {}; for (const n of ["state", "history", "settings", "trash"]) data[n] = JSON.parse(fs.readFileSync(path.join(dataDir, n + ".json"), "utf8"));
let current = { ...data }; const errors = [];
const vc = new VirtualConsole(); vc.on("jsdomError", e => errors.push(String(e.message || e))); vc.on("error", m => errors.push(String(m)));
const dom = new JSDOM(html, { runScripts: "dangerously", pretendToBeVisual: true, url: "http://auditarr.test/", virtualConsole: vc, beforeParse(w) {
  w.fetch = async (url, opts) => {
    const u = String(url); const body = (o) => ({ ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => JSON.parse(JSON.stringify(o)), text: async () => JSON.stringify(o) });
    if (opts && opts.method === "POST") return body({ ok: true, note: "test", done: 1, failed: [], failed_count: 0, saved: {}, queued: 1 });
    for (const n of ["state", "history", "settings", "trash"]) if (u.includes("api/" + n)) return body(current[n]);
    if (u.includes("api/setup")) return body(current.setup || { services: [], first_run_done: true, runs: 3, complete: true, roots: [] });
    if (u.includes("api/about")) return body(current.about || { version: "dev", stats: {}, health: [], links: {}, releases: [], tools: {}, errors: [] });
    return { ok: false, status: 404, headers: { get: () => "" }, json: async () => ({}) };
  };
  w.setInterval = () => 0; w.scrollTo = () => {}; w.HTMLElement.prototype.scrollIntoView = function () {};
  // U11: on purpose this page has NOT seen the guided first visit: the tour stays open through every mangled state, so it is fuzzed too (rows vanishing under it, odd ids, missing fields)
} });
const w = dom.window, d = w.document, $ = s => d.querySelector(s), $$ = s => [...d.querySelectorAll(s)];
const sleep = ms => new Promise(r => setTimeout(r, ms));
const BIG = "x".repeat(5000), ODD = "🧪 ünïcödé ‮ reversed <b>&amp;</b> \u0000";
function mangle(obj, log, depth = 0) {   // one random mutation somewhere in a deep copy
  const o = JSON.parse(JSON.stringify(obj)); let node = o, trail = [];
  for (let i = 0; i < 1 + Math.floor(rnd() * 4); i++) {
    const keys = node && typeof node === "object" ? Object.keys(node) : [];
    if (!keys.length) break;
    const k = pick(keys); if (node[k] && typeof node[k] === "object" && rnd() < 0.75) { trail.push(k); node = node[k]; } else { trail.push(k); break; }
  }
  const parent = trail.length > 1 ? trail.slice(0, -1).reduce((a, k) => a[k], o) : o; const key = trail[trail.length - 1];
  if (key === undefined) return o;
  const op = pick(["delete", "null", "empty-string", "empty-list", "empty-object", "number", "string", "huge", "odd", "negative", "bool", "truncate"]);
  const v = parent[key];
  if (op === "delete") delete parent[key]; else if (op === "null") parent[key] = null; else if (op === "empty-string") parent[key] = ""; else if (op === "empty-list") parent[key] = [];
  else if (op === "empty-object") parent[key] = {}; else if (op === "number") parent[key] = 42; else if (op === "string") parent[key] = "nope"; else if (op === "huge") parent[key] = BIG;
  else if (op === "odd") parent[key] = ODD; else if (op === "negative") parent[key] = -1; else if (op === "bool") parent[key] = false;
  else if (op === "truncate" && Array.isArray(v)) parent[key] = v.slice(0, 1);
  log.push(`${trail.join(".")} <- ${op}`); return o;
}
const FOUND = path.join(__dirname, "found"), DATA = path.relative(__dirname, path.resolve(dataDir)) || ".";
const SETUP = { services: ["sonarr", "radarr", "bazarr", "plex"].map(k => ({ kind: k, ok: true, url: "http://x", has_key: true, source: "env", optional: false, version: "1" })), first_run_done: true, runs: 3, complete: true, roots: [{ path: "/data", visible: true }] };
const ABOUT = { version: "v1", revision: "abc", stats: { files: 1 }, health: [{ level: "ok", text: "fine", link: "" }], links: { demo: "http://x" }, releases: [{ tag: "v1", name: "v1", url: "", published: "2026-01-01", prerelease: false, summary: "" }], tools: { ffmpeg: true }, errors: [], uptime_s: 5 };
const basisOf = (target, d) => target === "setup" ? SETUP : target === "about" ? ABOUT : d[target];
const canon = v => JSON.parse(JSON.stringify(v)), same = (a, b) => JSON.stringify(a) === JSON.stringify(b), isObj = v => !!v && typeof v === "object" && !Array.isArray(v);
const sorted = v => Array.isArray(v) ? v.map(sorted) : isObj(v) ? Object.fromEntries(Object.keys(v).sort().map(k => [k, sorted(v[k])])) : v;
function diff(b, m, p = [], out = []) {   // #56: the few changes that turn the sample answer b into the mangled answer m (exact, and small enough to commit)
  if (same(b, m)) return out;
  if (Array.isArray(b) && Array.isArray(m) && m.length <= b.length) { if (m.length < b.length) out.push({ op: "truncate", path: p, length: m.length }); m.forEach((v, i) => diff(b[i], v, [...p, i], out)); }
  else if (isObj(b) && isObj(m) && same(Object.keys(m), Object.keys(b).filter(k => k in m))) for (const k of Object.keys(b)) { if (!(k in m)) out.push({ op: "delete", path: [...p, k] }); else diff(b[k], m[k], [...p, k], out); }
  else out.push({ op: "set", path: p, value: m });
  return out;
}
function apply(base, changes) {   // the other way round: sample answer + saved changes = the exact state that broke the page
  let o = canon(base);
  for (const c of changes) {
    if (!c.path.length) { o = canon(c.value); continue; }
    const parent = c.path.slice(0, -1).reduce((a, k) => a && typeof a === "object" ? a[k] : undefined, o), k = c.path[c.path.length - 1];
    if (!parent || typeof parent !== "object" || !(k in parent) || (c.op === "truncate" && !Array.isArray(parent[k]))) throw new Error(`${c.path.join(".")} is not in the sample data any more`);
    if (c.op === "set") parent[k] = canon(c.value); else if (c.op === "delete") delete parent[k]; else if (c.op === "truncate") parent[k] = parent[k].slice(0, c.length); else throw new Error(`unknown change ${c.op}`);
  }
  return o;
}
let tabs = [];
async function render(state) {   // one state through the page: load, then every tab; returns the errors it caused ("" = clean)
  current = state; const before = errors.length;
  try {
    await w.eval("load()"); await sleep(20);
    for (const t of tabs) { const b = $(`nav button[data-tab=${t}]`); if (b) { b.click(); await sleep(t === "about" || t === "setup" || t === "trash" ? 40 : 10); } }
  } catch (e) { errors.push(String(e)); }
  current = { ...data }; return errors.slice(before).join(" | ").slice(0, 200);
}
const dataDirs = {}; const loadData = dir => dataDirs[dir] ||= Object.fromEntries(["state", "history", "settings", "trash"].map(n => [n, JSON.parse(fs.readFileSync(path.join(dir, n + ".json"), "utf8"))]));
async function replay(file) {
  let c, d, m;
  try { c = JSON.parse(fs.readFileSync(file, "utf8")); d = c.data === "fuzz_ui.js" ? data : loadData(path.resolve(__dirname, c.data)); m = apply(basisOf(c.target, d), c.changes); }
  catch (e) { return `cannot replay it: ${e.message} (fix or delete the case)`; }
  return render({ ...d, [c.target]: m });
}
process.on("unhandledRejection", e => errors.push("unhandled: " + String(e && e.stack ? e.stack.split("\n")[0] : e)));   // a page promise that rejects must count as a failure, not kill the fuzzer
process.on("uncaughtException", e => errors.push("uncaught: " + String(e && e.stack ? e.stack.split("\n")[0] : e)));
(async () => {
  await sleep(400); const baseErrors = errors.length, tourOpen = !!$("#tour");
  tabs = $$("nav button[data-tab]").map(b => b.dataset.tab); const failures = [];
  const cases = fs.existsSync(FOUND) ? fs.readdirSync(FOUND).filter(f => f.endsWith(".json")).sort() : [], again = [];   // #56: every state that broke the page once, replayed before any new fuzzing
  for (const f of cases) { const err = await replay(path.join(FOUND, f)); if (err) { again.push(f); console.log(`FAIL found once, breaks the page again: uibot/found/${f}  ->  ${err}`); } }
  console.log(`${cases.length - again.length} of ${cases.length} saved cases in uibot/found/ replayed clean`);
  for (let i = 0; i < N; i++) {
    const log = [];
    const target = pick(["state", "state", "state", "state", "history", "settings", "trash", "setup", "about"]);
    const basis = basisOf(target, data);
    let m = basis; for (let k = 0; k < 1 + Math.floor(rnd() * 3); k++) m = mangle(m, log);
    const err = await render({ ...data, [target]: m });
    if (err) failures.push({ target, log, err, i, basis, m });
  }
  for (const f of failures.slice(0, 12)) console.log(`FAIL ${f.target}: ${f.log.join("; ")}  ->  ${f.err}`);
  const saved = [], kinds = new Set();   // #56: save one state per kind of error as a permanent case (sorted keys, named by its content: the same find gives the same file)
  for (const f of failures) {
    const kind = f.err.replace(/\d+/g, "#"); if (kinds.has(kind) || saved.length >= 5) continue; kinds.add(kind);
    const changes = diff(canon(f.basis), canon(f.m)); if (!same(apply(f.basis, changes), canon(f.m))) { console.log(`could not save the state of ${f.target}: ${f.log.join("; ")} exactly`); continue; }
    const name = `${f.target}-${crypto.createHash("sha256").update(JSON.stringify(sorted({ target: f.target, changes }))).digest("hex").slice(0, 10)}.json`;
    fs.mkdirSync(FOUND, { recursive: true });
    fs.writeFileSync(path.join(FOUND, name), JSON.stringify(sorted({ target: f.target, data: f.target === "setup" || f.target === "about" ? "fuzz_ui.js" : DATA, changes, error: f.err, found: { seed: seed0, state: f.i + 1, mutations: f.log } }), null, 1) + "\n");
    const err = await replay(path.join(FOUND, name)); saved.push(name);
    console.log(`SAVED uibot/found/${name}: ${err ? "breaks the page again on its own" : "did NOT break the page on its own (it may need the states fuzzed before it)"}`);
  }
  if (saved.length) console.log(`\nKeep each as a permanent test case, replayed first on every run (in CI: download the fuzz-found-cases artifact, unzip it into uibot/found/, git status shows the new ones):\n  git add ${saved.map(n => "uibot/found/" + n).join(" ")} && git commit -m "Fuzzer case: a state that broke the page"\nThen fix the page until 'node fuzz_ui.js ../ui.html ${DATA} 0' (replay only) passes.`);
  await w.eval("load()"); await sleep(30);
  console.log(`(the guided first visit was ${tourOpen ? "open" : "not open"} while fuzzing)`);
  console.log(`\n${failures.length} of ${N} mangled states broke the page (${baseErrors} errors before fuzzing)`); process.exit(failures.length || again.length ? 1 : 0);
})();
