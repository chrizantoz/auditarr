"""#140 a season pack must not start one import check per episode at the same moment.
An arr sends one Download message per imported file. Sent to the real webhook of the real request handler here: 24 episodes of one show at once
(two of them twice), then 24 different titles at once. The listing, the file reads, the checks and the report rebuild are counted, and so is how
many checks run at the same moment. One show = one listing and one report rebuild with every file checked once; many titles = never more than
IMPORT_CHECKS at a time, each one checked, the others shown as queued and never as running. A single import still starts a few seconds after its
message, a title whose messages keep coming is not put off for ever, and a check that was waiting or running when the app stopped is back in line
after the restart (twice running at a restart: left to the nightly run).
#147: a Sportarr message names the event, not its league; its check lists the league the event is in and checks that event's files.
Run: python tests/import_queue.py   Exit 1 on failure."""
import json, os, sys, tempfile, threading, time, urllib.request
from http.server import ThreadingHTTPServer
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-importq-")
os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", BAZARR_APIKEY="", PLEX_TOKEN="", DOCKER_API="http://127.0.0.1:9", RUN_ON_START="0")
os.environ.pop("IMPORT_CHECKS", None)
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"), flush=True)
conn = audit.db(); audit.load_settings(conn)
LIMIT = getattr(audit, "IMPORT_CHECKS", 1)   # how many import checks may run at once
check("out of the box one import check runs at a time", LIMIT == 1, LIMIT)

# ---- a made-up library: one show with a 24-episode season, and 24 other shows with one file each
def item(sid, title, ep):
    return dict(app="sonarr", kind="series", fid=sid * 100 + ep, parent_id=sid, label=f"{title} S01E{ep:02d}", path=f"/data/tv/{title}/Season 01/{title} - S01E{ep:02d}.mkv", size=10, orig="eng",
                intent=None, title=title, season=1, ep_titles=[""], quality={}, mi={}, expected=1200, expected_lo=1200, date_added=None, ep_ids=[sid * 1000 + ep], n_eps=1, series_type="standard",
                edge=False, slug=title.lower().replace(" ", "-"), monitored=True)
LIB = {7: [item(7, "Lantern Harbor", e) for e in range(1, 25)]}
for n in range(24): LIB[100 + n] = [item(100 + n, f"Quiet Orchard {n:02d}", 1)]
SEEN = dict(listed=[], probed=0, checked=[], reports=0, now=0, peak=0, pushes=0); LOCK = threading.Lock(); SLOW = {"s": 0.15}
def fake_collect(apps, only=None):
    with LOCK: SEEN["now"] += 1; SEEN["peak"] = max(SEEN["peak"], SEEN["now"]); SEEN["listed"].append(sorted(only)); MINE.listing = True
    time.sleep(SLOW["s"])   # the listing is where a real check spends its time and memory
    return [dict(i) for (_, pid) in only for i in LIB.get(pid, [])], {}
def fake_probe(c, items):
    with LOCK: SEEN["probed"] += len(items)
def fake_check(it, *a, **k):
    with LOCK: SEEN["checked"].append(it["path"])
    return [("NO_SUBS", "low", "no subtitles")] if ((it["label"].endswith("E03") or BARE["all"]) and it["parent_id"] == 7) or it["path"] in BARE_PATHS else []
BARE = {"all": False}   # section 8: every episode of the show has no subtitles
BARE_PATHS = set()   # section 10: these files have no subtitles
def fake_reports(c, *a, **k):
    with LOCK: SEEN["reports"] += 1
MINE = threading.local()
def counted_end(fn):   # the check is over when its report is rebuilt (or it gave up before that)
    def wrapped(*a, **k):
        MINE.listing = False
        try: return fn(*a, **k)
        finally:
            with LOCK: SEEN["now"] -= 1 if MINE.listing else 0
    return wrapped
audit.arr_apps = lambda: {"sonarr": ("http://sonarr.invalid", "k", "series")}
audit.collect = fake_collect; audit.probe_all = fake_probe; audit.check = fake_check; audit.refresh_reports = fake_reports
audit.bazarr_wanted = lambda: ({}, {}); audit.series_language_profile = lambda items: {}; audit.season_runtime_profile = lambda items: {}
audit.load_hardsub = lambda c: None; audit.flush_hardsub = lambda c: None
audit.ntfy = lambda *a, **k: SEEN.__setitem__("pushes", SEEN["pushes"] + 1)
audit.audit_one = counted_end(audit.audit_one)   # 'now' goes up in the listing and down when the whole check returns
REAL_SETTLE = getattr(audit, "IMPORT_SETTLE_S", None); audit.IMPORT_SETTLE_S = 1.5   # the real pause is 8 s (checked below); a short one keeps this test quick
getattr(audit, "start_import_workers", lambda: None)()
ThreadingHTTPServer.request_queue_size = 128   # 26 connections in the same instant: none may wait a second for a retry, that would look like a second pack
srv = ThreadingHTTPServer(("127.0.0.1", 0), audit.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
TOK = audit.hook_token(conn); URL = f"http://127.0.0.1:{srv.server_address[1]}/webhook/sonarr?token={TOK}"
def post(body):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code, {}
def event(it, kind="Download"): return {"eventType": kind, "series": {"id": it["parent_id"], "title": it["title"]}, "episodes": [{"id": it["ep_ids"][0]}], "episodeFile": {"id": it["fid"], "path": it["path"]}}
def burst(bodies):
    out = []; ts = [threading.Thread(target=lambda b=b: out.append(post(b)[0])) for b in bodies]
    for t in ts: t.start()
    for t in ts: t.join()
    return out
def wait(cond, secs):
    t0 = time.time()
    while time.time() - t0 < secs:
        if cond(): return True
        time.sleep(0.05)
    return cond()
def reset():
    with LOCK: SEEN.update(listed=[], probed=0, checked=[], reports=0, peak=0, pushes=0)
def import_jobs(): return [(st, json.loads(raw)) for st, raw in conn.execute("SELECT status, job FROM jobs WHERE job LIKE '%\"type\": \"import-check\"%' ORDER BY id")]

# ---- 1. a season pack: 24 episodes of one show, two of them announced twice, all at the same moment
pack = LIB[7]; codes = burst([event(i) for i in pack] + [event(pack[4]), event(pack[9], "Upgrade")])
check("every message of the pack is accepted", codes == [202] * 26, codes)
done = wait(lambda: len(set(SEEN["checked"])) >= 24 and SEEN["reports"] >= 1 and SEEN["now"] == 0, 30); time.sleep(0.6)
check("all 24 episodes of the pack get checked", done and set(SEEN["checked"]) == {i["path"] for i in pack}, (len(set(SEEN["checked"])), SEEN["now"]))
check("…each of them once: a file announced twice is checked once", len(SEEN["checked"]) == 24, len(SEEN["checked"]))
check("…with one listing of the show, not one per episode", len(SEEN["listed"]) == 1, len(SEEN["listed"]))
check("…and one rebuild of the reports", SEEN["reports"] == 1, SEEN["reports"])
check("never more than IMPORT_CHECKS checks at the same moment", SEEN["peak"] <= LIMIT, SEEN["peak"])
acts = conn.execute("SELECT label, detail, result FROM action WHERE kind='import-check'").fetchall()
check("Actions has one line for the pack, naming the show and how many files", len(acts) == 1 and acts[0][0] == "Lantern Harbor (24 files)" and "download" in acts[0][1] and "upgrade" in acts[0][1], acts[:3])
check("the file with a problem still gets its row", conn.execute("SELECT count(*) FROM finding WHERE check_code='NO_SUBS' AND label='Lantern Harbor S01E03' AND resolved_at IS NULL").fetchone()[0] == 1)
jobs = import_jobs()
check("the pack was one job in the line, finished, with its 24 files and 26 messages on record", len(jobs) == 1 and jobs[0][0] == "done" and len(jobs[0][1].get("paths") or []) == 24 and jobs[0][1].get("events") == 26, [(s, len(j.get("paths") or []), j.get("events")) for s, j in jobs])

# ---- 2. 24 different titles at the same moment: a line, not a crowd
reset(); SLOW["s"] = 0.25; singles = [LIB[100 + n][0] for n in range(24)]; codes = burst([event(i) for i in singles])
states = []; t0 = time.time()
while time.time() - t0 < 40 and not (len(SEEN["checked"]) >= 24 and SEEN["now"] == 0):
    act = (audit.ui_state(conn).get("jobs") or {}).get("active", {}).get("import-check") or {}; states.append((act.get("running", 0), act.get("queued", 0))); time.sleep(0.2)
check("all 24 titles get checked", sorted(SEEN["checked"]) == sorted(i["path"] for i in singles), len(SEEN["checked"]))
check("…never more than IMPORT_CHECKS at the same moment", 1 <= SEEN["peak"] <= LIMIT, SEEN["peak"])
check("…and the page shows the others as queued, never as running", states and max(r for r, _ in states) <= LIMIT and max(q for _, q in states) >= 24 - LIMIT - 4, states[:12])
check("nothing is left in the line afterwards", wait(lambda: not [1 for st, _ in import_jobs() if st in ("queued", "running")], 5), [st for st, _ in import_jobs()])
SLOW["s"] = 0.05

# ---- 3. the promise for one import: checked a few seconds after its message; a title that keeps importing is not put off for ever
J = dict(type="import-check", first=1000.0, last=1000.0)
settle = getattr(audit, "import_settle", lambda job, now=None: 0)
check("the real pause after one import is a few seconds, so its check still comes within about a minute", REAL_SETTLE is not None and 5 <= REAL_SETTLE <= 15, REAL_SETTLE)
check("a single import starts once the pause is over", settle(J, 1000.5) > 0 and settle(J, 1000.0 + audit.IMPORT_SETTLE_S) == 0, (settle(J, 1000.5), settle(J, 1001.0)))
check("each new message for the title restarts the pause", settle(dict(J, last=1005.0), 1005.5) > 0)
check("…but never past the limit after the first message, which is under a minute", settle(dict(J, last=1000.0 + audit.IMPORT_SETTLE_MAX_S), 1000.0 + audit.IMPORT_SETTLE_MAX_S) == 0 and audit.IMPORT_SETTLE_MAX_S + 8 < 60, audit.IMPORT_SETTLE_MAX_S)
check("other jobs never pause for this", settle(dict(type="verify", first=time.time(), last=time.time())) == 0)
reset(); one = LIB[7][0]; t1 = time.time(); post(event(one))
wait(lambda: SEEN["reports"] >= 1, 20); took = time.time() - t1
check("one import is checked right after its pause, and only that file", SEEN["checked"] == [one["path"]] and audit.IMPORT_SETTLE_S <= took < audit.IMPORT_SETTLE_S + 4, (SEEN["checked"], round(took, 1)))
check("…and its line in Actions names the episode, as before", conn.execute("SELECT label FROM action WHERE kind='import-check' ORDER BY ts DESC LIMIT 1").fetchone()[0] == one["label"])

# ---- 4. a message that arrives while the title's check is already running starts one more check: its file is never dropped
wait(lambda: SEEN["now"] == 0, 5); reset(); SLOW["s"] = 1.2; a_, b_ = LIB[7][5], LIB[7][6]; post(event(a_))
wait(lambda: SEEN["now"] == 1, 10); post(event(b_)); wait(lambda: len(SEEN["checked"]) >= 2 and SEEN["now"] == 0, 15)
check("a file imported while its show is being checked is checked too", SEEN["checked"] == [a_["path"], b_["path"]] and len(SEEN["listed"]) == 2, (SEEN["checked"], len(SEEN["listed"])))
SLOW["s"] = 0.05

# ---- 5. the nightly run is on: the import is left to it, as before
reset(); audit.RUN_LOCK.acquire()
try: post(event(LIB[7][8])); left = wait(lambda: not [1 for st, _ in import_jobs() if st in ("queued", "running")], 10)
finally: audit.RUN_LOCK.release()
check("during the nightly run an import is left to that run (no second listing)", left and not SEEN["listed"] and not SEEN["checked"], (left, SEEN["listed"]))

# ---- 6. a restart in the middle of the line: nothing is lost
reset(); now = time.time() - 300
def row(status, it, **more):
    j = dict(type="import-check", app="sonarr", parent_id=it["parent_id"], paths=[it["path"]], whole=False, reasons=["download"], events=1, first=now, last=now, label=it["title"], actor="import hook", **more)
    return conn.execute("INSERT INTO jobs(ts, job, status, started_at) VALUES(?,?,?,?)", (now, json.dumps(j), status, now if status == "running" else None)).lastrowid
w_, r_, x_ = LIB[110][0], LIB[111][0], LIB[112][0]
id_w = row("queued", w_); id_r = row("running", r_); id_x = row("running", x_, restarts=1); conn.commit()
audit.requeue_jobs()
back = wait(lambda: len(SEEN["checked"]) >= 2 and SEEN["now"] == 0, 15); time.sleep(0.5)
st = dict(conn.execute("SELECT id, status FROM jobs WHERE id IN (?,?,?)", (id_w, id_r, id_x)).fetchall())
check("after a restart, the check that was waiting and the one that was running both run", back and sorted(SEEN["checked"]) == sorted([w_["path"], r_["path"]]) and st.get(id_w) == "done" and st.get(id_r) == "done", (SEEN["checked"], st))
check("…a check that was running at two restarts is left to the nightly run, not tried for ever", st.get(id_x) == "failed" and x_["path"] not in SEEN["checked"], st)
id_q = row("queued", LIB[113][0]); conn.commit(); now_real = time.time()
conn.execute("UPDATE jobs SET job=? WHERE id=?", (json.dumps(dict(json.loads(conn.execute("SELECT job FROM jobs WHERE id=?", (id_q,)).fetchone()[0]), first=now_real, last=now_real)), id_q)); conn.commit()
reset(); audit.requeue_jobs(); extra = dict(LIB[113][0], path="/data/tv/Quiet Orchard 13/Season 01/Quiet Orchard 13 - S01E02.mkv", fid=11302, label="Quiet Orchard 13 S01E02"); LIB[113].append(extra)
s_, j_ = post(event(extra)); wait(lambda: SEEN["reports"] >= 1 and SEEN["now"] == 0, 15); time.sleep(0.4)
check("…and a new message for a title that was in line before the restart joins that check", j_.get("joined") is True and len(SEEN["listed"]) == 1 and sorted(SEEN["checked"]) == sorted(i["path"] for i in LIB[113]), (j_, SEEN["listed"], SEEN["checked"]))

# ---- 7. the staging copy (JOBS=off) still checks an import, as it did before the line existed
reset(); os.environ["JOBS"] = "off"
try: post(event(LIB[120][0])); ran = wait(lambda: SEEN["reports"] >= 1, 10)
finally: os.environ.pop("JOBS", None)
check("with JOBS=off an import is still checked", ran and SEEN["checked"] == [LIB[120][0]["path"]], SEEN["checked"])

# ---- 8. the AI-subtitle follow-up is for the files a message named, never for the whole show
class FakeTimer:
    made = []
    def __init__(self, secs, fn, args=()): FakeTimer.made.append(args); self.daemon = True
    def start(self): pass
real_setting, real_gate, real_timer = audit.setting, audit.gate, audit.threading.Timer
audit.setting = lambda name: 5 if name == "AUTO_WHISPER_IMPORT_MINUTES" else real_setting(name)
audit.gate = lambda mode, name: "on" if name == "AUTO_WHISPER" else real_gate(mode, name)
audit.threading.Timer = FakeTimer; BARE["all"] = True; show = LIB[7]
try:
    reset(); FakeTimer.made.clear(); burst([event(i) for i in show[:3]]); ran = wait(lambda: SEEN["reports"] >= 1, 15)
    check("a pack of three files without subtitles gets three follow-ups, one per file", ran and sorted(a[2] for a in FakeTimer.made) == sorted(i["path"] for i in show[:3]), [a[2] for a in FakeTimer.made])
    reset(); FakeTimer.made.clear(); gone = dict(show[0], path="/data/tv/Lantern Harbor/Season 01/still.being.renamed.mkv"); post(event(gone)); ran = wait(lambda: SEEN["reports"] >= 1, 15)
    check("a named file the arr does not list yet: the whole show is checked, as before", ran and len(SEEN["checked"]) == 24, len(SEEN["checked"]))
    check("…but no follow-up is queued for the show's other 24 files", FakeTimer.made == [], len(FakeTimer.made))
    # QA r5 L4: a message that names no file (a hand-made webhook, Sonarr's "On Import Complete") makes the check one of the whole show. The follow-up
    # went to the first file the show lists - an old episode, not the imported one. Now that file gets none; the nightly run covers it, and the log says so.
    logged = []; real_log = audit.log; audit.log = lambda *x: (logged.append(" ".join(str(y) for y in x)), real_log(*x))
    said = lambda: [l for l in logged if l.startswith("import hook: Lantern Harbor") and ("AI subtitles in" in l or "nightly run covers" in l)]
    nofile = {k: v for k, v in event(show[5]).items() if k != "episodeFile"}
    reset(); FakeTimer.made.clear(); post(nofile); ran = wait(lambda: said(), 15)
    check("r5 L4: a message that names no file: the whole show is checked, and no follow-up goes to the first file it lists", ran and len(SEEN["checked"]) == 24 and FakeTimer.made == [], [a[2] for a in FakeTimer.made])
    check("r5 L4: …the log says the message did not say which file, and that the nightly run covers it", any("did not say which file" in l and "nightly run covers" in l for l in said()), said())
    reset(); logged.clear(); FakeTimer.made.clear(); burst([event(show[2]), nofile]); ran = wait(lambda: said(), 15)
    check("r5 L4: with a second message for the show that named its file, that file still gets its follow-up, and only that one", ran and [a[2] for a in FakeTimer.made] == [show[2]["path"]], [a[2] for a in FakeTimer.made])
    audit.log = real_log
finally: audit.setting, audit.gate, audit.threading.Timer = real_setting, real_gate, real_timer; BARE["all"] = False

# ---- 9. #147 a Sportarr import is checked. Sportarr's message names the event, not its league: "series" carries the event's id and title
# (plus league and sport names), and Sportarr's API serves that id as an episode whose seriesId is the league that the listing knows.
LEAGUE, EV_A, EV_B, EV_GONE = 3, 5101, 5102, 5999   # made up
def sport_item(fid, ev, n, part=""):
    p = f"/data/sports/Copper Valley League/Season 2026/Copper Valley League - S2026E{n:03d}{part} - Red Comets vs Blue Herons.mkv"
    return dict(item(LEAGUE, "Copper Valley League", 1), app="sportarr", fid=fid, label=f"Copper Valley League S2026E{n:03d}", path=p, season=2026, ep_ids=[ev])
LIB[LEAGUE] = [sport_item(901, EV_A, 12, " - pt1"), sport_item(902, EV_A, 12, " - pt2"), sport_item(903, EV_B, 13)]
EVENTS = {EV_A: LEAGUE, EV_B: LEAGUE}; ASKED = []; real_api = audit.api
def fake_api(base, key, path, *a, **k):
    if base != "http://sportarr.invalid": return real_api(base, key, path, *a, **k)
    ASKED.append(path); ev = int(path.split("/")[1]) if path.startswith("episode/") else None
    if ev not in EVENTS: raise urllib.error.HTTPError(f"{base}/api/v3/{path}", 404, "Not Found", None, None)
    return {"id": ev, "seriesId": EVENTS[ev], "seasonNumber": 2026, "title": "Red Comets vs Blue Herons", "hasFile": True}
def sport_event(ev, path, upgrade=False):   # the shape Sportarr's webhook sends for a Download (an upgrade is a Download with isUpgrade)
    return {"eventType": "Download", "title": "Sportarr - Event Downloaded", "message": "Red Comets vs Blue Herons", "applicationUrl": "", "instanceName": "Sportarr", "isUpgrade": upgrade,
            "series": {"id": ev, "title": "Red Comets vs Blue Herons", "path": os.path.dirname(path), "league": "Copper Valley League", "sport": "Basketball"},
            "episodeFile": {"relativePath": os.path.basename(path), "path": path, "quality": "WEBDL-1080p", "size": 1000}}
URL_SONARR = URL; URL = URL.replace("/webhook/sonarr?", "/webhook/sportarr?"); real_apps = audit.arr_apps
audit.arr_apps = lambda: {"sonarr": ("http://sonarr.invalid", "k", "series"), "sportarr": ("http://sportarr.invalid", "k", "series")}; audit.api = fake_api
try:
    reset(); pt1, pt2, other = LIB[LEAGUE]; codes = burst([sport_event(EV_A, pt1["path"]), sport_event(EV_A, pt2["path"])]); ran = wait(lambda: SEEN["reports"] >= 1 and SEEN["now"] == 0, 15)
    check("a Sportarr message is accepted", codes == [202, 202], codes)
    check("…its check asks Sportarr which league the event is in, and lists that league", ran and f"episode/{EV_A}" in ASKED and SEEN["listed"] == [[("sportarr", LEAGUE)]], (ASKED, SEEN["listed"]))
    check("…both part files of the event are checked, in one check, and no other file of the league", sorted(SEEN["checked"]) == sorted([pt1["path"], pt2["path"]]), SEEN["checked"])
    acts = conn.execute("SELECT label, detail FROM action WHERE kind='import-check' AND app='sportarr'").fetchall()
    check("…and Actions says it was checked right after import", len(acts) == 1 and "checked right after import" in acts[0][1], acts)
    reset(); ASKED.clear(); renaming = os.path.join(os.path.dirname(pt1["path"]), "still.being.renamed.mkv"); post(sport_event(EV_A, renaming)); ran = wait(lambda: SEEN["reports"] >= 1 and SEEN["now"] == 0, 15)
    check("a Sportarr file not listed yet: the event's own files are checked, not the whole league", ran and sorted(SEEN["checked"]) == sorted([pt1["path"], pt2["path"]]), SEEN["checked"])
    reset(); ASKED.clear(); post(sport_event(EV_GONE, other["path"])); gone_done = wait(lambda: not [1 for st, _ in import_jobs() if st in ("queued", "running")], 15)
    check("an event Sportarr no longer knows is left to the nightly run, without an error", gone_done and ASKED == [f"episode/{EV_GONE}"] and not SEEN["listed"] and not SEEN["checked"], (gone_done, ASKED, SEEN["listed"]))
    reset(); URL = URL_SONARR; post(event(LIB[7][1])); ran = wait(lambda: SEEN["reports"] >= 1 and SEEN["now"] == 0, 15)
    check("a Sonarr message still lists its series by the id it sends", ran and SEEN["listed"] == [[("sonarr", 7)]] and SEEN["checked"] == [LIB[7][1]["path"]], (SEEN["listed"], SEEN["checked"]))
finally: audit.arr_apps, audit.api, URL = real_apps, real_api, URL_SONARR

# ---- 10. QA r7 L9: the parts of one Sportarr event (pt1, pt2) share one row title. The import re-check matched its findings to the files by that title,
# so a stale "No subtitles" row on pt2 stayed open whenever pt1 had one, and pt2 got an AI-subtitle follow-up it did not need. Matched by file now.
URL = URL.replace("/webhook/sonarr?", "/webhook/sportarr?"); audit.api = fake_api
audit.arr_apps = lambda: {"sonarr": ("http://sonarr.invalid", "k", "series"), "sportarr": ("http://sportarr.invalid", "k", "series")}
audit.setting = lambda name: 5 if name == "AUTO_WHISPER_IMPORT_MINUTES" else real_setting(name)
audit.gate = lambda mode, name: "on" if name == "AUTO_WHISPER" else real_gate(mode, name); audit.threading.Timer = FakeTimer
logged = []; real_log = audit.log; audit.log = lambda *x: (logged.append(" ".join(str(y) for y in x)), real_log(*x))
try:
    pt1, pt2, _ = LIB[LEAGUE]; BARE_PATHS.add(pt1["path"]); stale = "r7l9stalept2"   # pt2 got its subtitles since the last look; pt1 still has none
    conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,0,1,0)",
                 (stale, "sportarr", pt2["fid"], "NO_SUBS", "low", pt2["label"], pt2["path"], "no subtitles", time.time() - 86400, time.time() - 86400)); conn.commit()
    said10 = lambda: [l for l in logged if l.startswith("import hook: Copper Valley League") and ("AI subtitles in" in l or "nightly run covers" in l)]
    reset(); FakeTimer.made.clear(); burst([sport_event(EV_A, pt1["path"]), sport_event(EV_A, pt2["path"])]); ran = wait(lambda: said10(), 15)
    open_ = {r[0]: r[1] for r in conn.execute("SELECT fid, id FROM finding WHERE app='sportarr' AND check_code='NO_SUBS' AND resolved_at IS NULL")}
    check("r7 L9: pt1 and pt2 of one event share a row title: the stale 'No subtitles' row of pt2 closes, the one of pt1 stays", ran and pt1["fid"] in open_ and pt2["fid"] not in open_, (ran, open_))
    check("r7 L9: …and only pt1, the part without subtitles, gets the AI-subtitle follow-up", [a[2] for a in FakeTimer.made] == [pt1["path"]], [a[2] for a in FakeTimer.made])
finally:
    audit.arr_apps, audit.api, URL, audit.log = real_apps, real_api, URL_SONARR, real_log; BARE_PATHS.clear()
    audit.setting, audit.gate, audit.threading.Timer = real_setting, real_gate, real_timer
check("no error was logged on the way", not audit.ERRORS, audit.ERRORS[:2])

bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed", flush=True)
os._exit(1 if bad else 0)
