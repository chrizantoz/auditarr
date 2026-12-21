"""Every status sentence on Today and About is tied to the data field it is derived from (#44, the lesson of #31: Today said
"a self-test is failing" while every self-test passed - the sentence and the data behind it had drifted apart).

ROWS is the table: page, sentence, the field it reads, and the worlds it shows in. WORLDS puts ONE field in its other state each, through the
real files and tables the app reads (selftest.json, uibot.json, demo-canary.json, kv backup_last, the run and action tables, DEPS, ...).
Three checks:
  1. the matrix: in every world, every sentence shows exactly where its row says - so a sentence cannot show for a field it does not name;
  2. the source lint: every status line audit.py can put on Today (kinds in STATUS_KINDS) or About has a row, and every row is still in the source;
  3. the page's two all-clear sentences sit in the 'the list is empty' branch, and the list is not empty in any world they speak about.
A new status sentence fails check 2 until it gets a row here; a new Today kind fails until it is listed as a status kind or an item kind.
Run: python tests/status_sentences.py   Exit 1 on failure."""
import ast, json, os, re, shutil, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-sentences-"); os.environ.update(CONFIG_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", UPDATE_CHECK="0",
                                                                     SONARR_APIKEY="", RADARR_APIKEY="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
conn = audit.db(); audit.load_settings(conn); TOOLS_MISSING = set(); R = audit.REPORT_DIR; os.makedirs(R, exist_ok=True)
shutil.which = lambda t, *a, **k: None if t in TOOLS_MISSING else "/usr/bin/" + t   # About asks which tools exist; the answer must not depend on this machine

# ---- the worlds: each puts one field in its other state. name -> (the field, what it is set to)
def put(name, obj): json.dump(obj, open(os.path.join(R, name + ".json"), "w"))
def backup(ok): conn.execute("INSERT OR REPLACE INTO kv VALUES('backup_last',?)", (json.dumps(dict(ok=ok, ts="2026-01-01T03:00:00", file="backup.db", mb=1, findings=0, integrity="ok" if ok else "file is not a database")),)); conn.commit()
def last_run(age_h): conn.execute("DELETE FROM run"); conn.execute("INSERT INTO run(started,finished,files,probed,active,new,resolved) VALUES(?,?,1,1,0,0,0)", (time.time() - age_h * 3600 - 60, time.time() - age_h * 3600)); conn.commit()
def failed_action(): conn.execute("INSERT INTO action VALUES(?,?,?,?,?,?,?,?)", (time.time() - 600, "live", "regrab", "sonarr", "1", "Example Show S01E01", "", "ERROR TimeoutError()")); conn.commit()
DEMO_OK = dict(ts="2026-01-01T04:00:00", demos={"auditarr": dict(passed=3, total=3, failed=[])})
def all_good():
    put("selftest", dict(ts="2026-01-01T02:00:00", passed=10, total=10, failed=[])); put("uibot", dict(ts="2026-01-01T02:05:00", passed=5, total=5, failed=[], revision="abc1234", page_revision="abc1234"))
    put("demo-canary", DEMO_OK); backup(True); last_run(1); conn.execute("DELETE FROM action"); conn.commit()
    audit.DEPS.clear(); audit.DEPS["sonarr"] = dict(ok=True, error="", ts=time.time()); audit.PROGRESS["phase"] = "idle"; del audit.ERRORS[:]; TOOLS_MISSING.clear()
    if os.path.exists(os.path.join(R, "errors.log")): os.remove(os.path.join(R, "errors.log"))
    audit.APP_VERSION = "1.0.0"; audit.LATEST.update(tag="", url="")
WORLDS = {
    "all_good":       ("nothing", lambda: None),
    "never_ran":      ("no self-test, UI bot, demo or backup result exists yet", lambda: ([os.remove(os.path.join(R, n + ".json")) for n in ("selftest", "uibot", "demo-canary")], conn.execute("DELETE FROM kv WHERE k='backup_last'"), conn.commit())),
    "selftest_failed": ("tests.selftest.failed", lambda: put("selftest", dict(ts="2026-01-01T02:00:00", passed=9, total=10, failed=[dict(name="api answers", info="500")]))),
    "selftest_empty": ("tests.selftest.total = 0", lambda: put("selftest", dict(ts="2026-01-01T02:00:00", passed=0, total=0, failed=[]))),
    "uibot_failed":   ("tests.uibot.failed", lambda: put("uibot", dict(ts="2026-01-01T02:05:00", passed=4, total=5, failed=["Today tab opens"], revision="abc1234", page_revision="abc1234"))),
    "uibot_drift":    ("tests.uibot_drift", lambda: put("uibot", dict(ts="2026-01-01T02:05:00", passed=5, total=5, failed=[], revision="abc1234", page_revision="fff9999"))),
    "demo_failed":    ("tests.demo.demos[*].failed", lambda: put("demo-canary", dict(ts="2026-01-01T04:00:00", demos={"auditarr": dict(passed=2, total=3, failed=["page loads"])}))),
    "demo_silent":    ("tests.demo.demos[*].total = 0", lambda: put("demo-canary", dict(ts="2026-01-01T04:00:00", demos={"auditarr": dict(passed=0, total=0, failed=[])}))),
    "backup_failed":  ("tests.backup.ok", lambda: backup(False)),
    "service_down":   ("health.degraded", lambda: audit.DEPS.update(sonarr=dict(ok=False, error="refused", ts=time.time()))),
    "audit_stale":    ("health.status = stale", lambda: last_run(audit.STALE_HOURS + 5)),
    "audit_failed":   ("health.status = failed", lambda: audit.PROGRESS.update(phase="failed")),
    "errors":         ("errors_recent()", lambda: audit.ERRORS.append(dict(ts=time.time(), where="example", text="boom", trace=""))),
    "failed_actions": ("health.errors_24h", failed_action),
    "new_version":    ("latest release > this version", lambda: audit.LATEST.update(tag="v9.9.9", url="https://example.invalid/release")),
    "tool_missing":   ("shutil.which(tool)", lambda: TOOLS_MISSING.add("mkvpropedit")),
}
ALL = set(WORLDS)

# ---- the table: page, sentence (as it stands in the source), the field it is derived from, the worlds it shows in
ROWS = [
    ("today", "a self-test on this server is failing",               "tests.selftest.failed, tests.uibot.failed",      {"selftest_failed", "uibot_failed"}),
    ("today", "the nightly check of the public demo is failing",     "tests.demo.demos[*].failed / .total",            {"demo_failed", "demo_silent"}),
    ("today", "the nightly backup proof failed",                     "tests.backup.ok",                                {"backup_failed"}),
    ("today", "a self-test is failing",                              "tests.ok false with no failing test named",      {"selftest_empty"}),
    ("today", "audit is ",                                           "health.status",                                  {"audit_stale", "audit_failed"}),
    ("today", " could not be reached during the last run",           "health.degraded",                                {"service_down"}),
    ("about", "A new version is available: ",                        "latest release > this version",                  {"new_version"}),
    ("about", " could not be reached during the last run",           "health.degraded",                                {"service_down"}),
    ("about", "The last audit is older than expected",               "health.status = stale",                          {"audit_stale"}),
    ("about", "The built-in self-test did not pass last time",       "tests.bots_ok, tests.backup.ok",                 {"selftest_failed", "selftest_empty", "uibot_failed", "backup_failed"}),
    ("about", "The public demo did not pass last night's check: ",   "tests.demo.demos[*].failed / .total",            {"demo_failed", "demo_silent"}),
    ("about", "Public demos checked through their public addresses at ", "tests.demo.demos[*].failed / .total",        ALL - {"demo_failed", "demo_silent", "never_ran"}),
    ("about", "The nightly page check used a UI bot from another build", "tests.uibot_drift",                          {"uibot_drift"}),
    ("about", " error(s) in the last 24 hours",                      "errors_recent()",                                {"errors"}),
    ("about", " failed action(s) in the last 24 hours",              "health.errors_24h",                              {"failed_actions"}),
    ("about", "No errors in the last 24 hours",                      "errors_recent(), health.errors_24h",             ALL - {"errors", "failed_actions"}),
    ("about", " is missing from the container",                      "shutil.which(tool)",                             {"tool_missing"}),
]
STATUS_KINDS = {"tests", "health"}   # Today lines that speak about the state of the app itself: each needs a row above
ITEM_KINDS = {"finding", "regrab", "unfound", "gaveup", "trash", "job", "space", "loss", "recycle"}   # Today lines that list things from the library, the job list or an app's own setting; their text is the item
# the page's own all-clear sentences: (page, sentence, the condition in ui.html it must be the empty branch of, the worlds it speaks about)
ALL_CLEAR = [
    ("today", "Nothing. Everything serious is handled, no re-download is about to roll back, nothing purges today, the self-tests pass.", "needs.length?",
     {"selftest_failed", "selftest_empty", "uibot_failed", "demo_failed", "demo_silent", "backup_failed"}),
    ("about", "No health messages. Everything that should be reachable was reachable, the last run is recent, the self-test passed.", "(a.health||[]).length?",
     {"service_down", "audit_stale", "selftest_failed", "selftest_empty", "uibot_failed"}),
]

# ---- 1. the matrix
shown = {}
for w, (field, flip) in WORLDS.items():
    all_good(); flip()
    shown[w] = dict(today=[n["title"] for n in audit.today_summary(conn)["needs"] if n["kind"] in STATUS_KINDS], about=[m["text"] for m in audit.about_info(conn=conn)["health"]],
                    today_all=len(audit.today_summary(conn)["needs"]))
all_good()
for page, sentence, field, shows in ROWS:
    wrong = [f"{w}: {'missing' if w in shows else 'shown'}" for w in WORLDS if any(sentence in s for s in shown[w][page]) != (w in shows)]
    check(f"{page}: '{sentence.strip()}' follows {field}", shows <= ALL and not wrong, wrong)
for w in WORLDS:   # nothing on the page that no row accounts for
    extra = [(page, s) for page in ("today", "about") for s in shown[w][page] if not any(p == page and sen in s and w in sh for p, sen, _, sh in ROWS)]
    check(f"world {w} ({WORLDS[w][0]}): every status line shown has a row", not extra, extra)

# ---- 2. the source lint
tree = ast.parse(open(os.path.join(ROOT, "audit.py")).read()); fns = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
def strs(node): return [c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str) and len(c.value) >= 8]
def units(fn, lst, key):
    """Each status line the function can make: (line number, kind, its literal text). A name in the expression (which = "..." earlier) counts one unit per text it was given."""
    out = []
    for call in ast.walk(fn):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "append" and isinstance(call.func.value, ast.Name) and call.func.value.id == lst): continue
        d = call.args[0] if call.args else None
        if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "dict"): out.append((call.lineno, None, [])); continue
        kw = {k.arg: k.value for k in d.keywords}; kind = kw["kind"].value if isinstance(kw.get("kind"), ast.Constant) else None
        if key not in kw: out.append((call.lineno, kind, [])); continue
        out.append((call.lineno, kind, strs(kw[key])))
        names = {n.id for n in ast.walk(kw[key]) if isinstance(n, ast.Name)}
        for a in ast.walk(fn):
            if isinstance(a, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in a.targets):
                out += [(a.lineno, kind, [s]) for s in strs(a.value)]
    return out
today_units = units(fns["today_summary"], "needs", "title") + units(fns["night_loss_notices"], "out", "title") + units(fns["recycle_bin_notices"], "out", "title"); about_units = units(fns["about_info"], "msgs", "text")   # loss guard: two Today kinds are made by helpers
unclassified = sorted({f"line {ln}: kind={k!r}" for ln, k, _ in today_units if k not in STATUS_KINDS | ITEM_KINDS})
check("every kind of Today line is listed as a status kind or an item kind", not unclassified, unclassified)
src = dict(today=[(ln, fr) for ln, k, fr in today_units if k in STATUS_KINDS], about=[(ln, fr) for ln, _, fr in about_units])
check("the lint found the status lines in the source", len(src["today"]) >= 6 and len(src["about"]) >= 11, {k: len(v) for k, v in src.items()})
for page in ("today", "about"):
    norow = [f"audit.py:{ln} {fr}" for ln, fr in src[page] if not any(p == page and any(sen in f for f in fr) for p, sen, _, _ in ROWS)]
    check(f"{page}: every status sentence in the source has a row naming its field", not norow, norow)
    stale = [sen for p, sen, _, _ in ROWS if p == page and not any(sen in f for _, fr in src[page] for f in fr)]
    check(f"{page}: every row is still a sentence in the source", not stale, stale)
check("every row names a field and at least one world", all(field.strip() and shows for _, _, field, shows in ROWS))

# ---- 3. the page's all-clear sentences
ui = open(os.path.join(ROOT, "ui.html")).read()
for page, sentence, cond, speaks in ALL_CLEAR:
    line = next((l for l in ui.splitlines() if sentence in l), "")
    check(f"{page}: the all-clear sentence is the empty branch of {cond}", bool(re.search(re.escape(cond) + r".*:'<p[^>]*>(?:🟢 )?" + re.escape(sentence), line)) and ui.count(sentence) == 1, line[:120])
    full = [w for w in speaks if not (shown[w]["today_all"] if page == "today" else shown[w]["about"])]
    check(f"{page}: the all-clear sentence cannot show in a world it speaks about", speaks <= ALL and not full, full)

print(f"\n{sum(results)}/{len(results)} passed"); sys.exit(0 if all(results) else 1)
