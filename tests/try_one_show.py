"""#19: a new user can have ONE show checked before the first whole audit, and a running audit says how far it is in words:
"checked 1,200 of 14,000 · about 18 minutes left".
Part 1, the words: the time left, and the sentence for a step that is running, has not got a pace yet, or is not running.
Part 2, which show: a typed title wins (exact, then starts-with, then contains); with nothing typed the show closest to twenty episodes.
Part 3, the try itself against the fake stack (tests/mock_stack.py), in-process: only that show is listed and opened, each file is counted,
its findings are stored, nothing about another title changes, no run is recorded (the first audit is still ahead), and a full audit
afterwards still works. ffprobe is not needed (the files are stand-ins).
Run: python tests/try_one_show.py   Exit 1 on failure."""
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-tryone-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="")
import mock_stack  # noqa: E402
iso = mock_stack.iso; W = mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies"))
def add_show(sid, title, n_files):
    folder = os.path.join(T, "tv", f"{title} (2019)", "Season 01")
    W["series"].append(mock_stack.templated("sonarr/series", dict(id=sid, title=title, titleSlug=title.lower().replace(" ", "-"), path=os.path.dirname(folder), runtime=1, monitored=True, seriesType="standard", tags=[],
                                                                   originalLanguage={"id": 1, "name": "English"}, statistics={"episodeFileCount": n_files})))
    for n in range(1, n_files + 1):
        W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=sid * 1000 + n, seriesId=sid, path=os.path.join(folder, f"{title} (2019) - S01E{n:02d} [WEBDL-1080p]-grp.mkv"), size=0, dateAdded=iso(500),
                                                                           quality={"quality": {"name": "Unknown", "resolution": 0}}, mediaInfo={}, languages=[])))
        W["episodes"].append(mock_stack.templated("sonarr/episode", dict(id=sid * 10000 + n, seriesId=sid, seasonNumber=1, episodeNumber=n, title=f"Part {n}", hasFile=True, episodeFileId=sid * 1000 + n, monitored=True, airDateUtc=iso(500))))
add_show(2, "Harbour Lights", 18); add_show(3, "Paper Lanterns", 60); add_show(4, "Harbour Lights Revisited", 6)
W["series"].append(mock_stack.templated("sonarr/series", dict(id=5, title="Quiet Orchard", titleSlug="quiet-orchard", path=os.path.join(T, "tv", "Quiet Orchard (2022)"), runtime=1, monitored=True, seriesType="standard", tags=[],
                                                               originalLanguage={"id": 1, "name": "English"}, statistics={"episodeFileCount": 0})))   # listed, nothing downloaded yet
for f_ in W["files"] + W["mfiles"]:
    os.makedirs(os.path.dirname(f_["path"]), exist_ok=True); open(f_["path"], "wb").write(b"stand-in " * 64); f_["size"] = os.path.getsize(f_["path"])
srv = mock_stack.start(W); M = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ.update(SONARR_URL=f"{M}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{M}/radarr", RADARR_APIKEY="test", PLEX_CHECK="off", PLEX_REFRESH="off", PAPERCLIP="off", ARR_RESCAN="off", DEDUPE="off",
                  REMEDIATE="off", SUBTAG="off", AUTO_FIXHEADER="off", AUTO_VERIFY="off", AUTO_WHISPER="off", AUTO_ACCEPTLANG="off", AUTO_SUBSYNC="off", AUTO_AUDIO_LANG="off", TRACK_PREFS="off",
                  WATCH_STATS="off", HARDSUB_CHECK="off", WATCH_PRIORITY="off", MISSING_MIN_DAYS="7", STUCK_DOWNLOAD_DAYS="0", STUCK_IMPORT_HOURS="0", INDEXER_CHECK="off", ORPHAN_SCAN="off", NTFY_URL="")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
audit.run_selftest = lambda: None
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:600]}]"))
def need(name):
    """The function under test, or None with a FAIL line (old code has none of them)."""
    f = getattr(audit, name, None); check(f"audit.{name} exists", callable(f)); return f

# ---- part 1: the words
left_say, progress_say = need("left_say"), need("progress_say")
if left_say:
    got = [left_say(s) for s in (0, 40, 70, 18 * 60, 59 * 60 + 40, 70 * 60, 120 * 60, 3 * 3600 + 22 * 60)]
    check("time left: said the way a person would, never in seconds or decimals", got == ["less than a minute left", "less than a minute left", "about 1 minute left", "about 18 minutes left",
          "about 1 hour left", "about 1 hour 10 minutes left", "about 2 hours left", "about 3 hours 20 minutes left"], got)
if progress_say:
    P = lambda **k: dict(dict(phase="checking", done=1200, total=14000, phase_started=1000.0), **k)
    # 1,200 files took 101.25 s; 12,800 are left -> 1,080 s = 18 minutes
    check("progress: 'checked 1,200 of 14,000 · about 18 minutes left'", progress_say(P(), now=1101.25) == "checked 1,200 of 14,000 · about 18 minutes left", progress_say(P(), now=1101.25))
    check("progress: the step that opens files says 'opened'", progress_say(P(phase="ffprobe"), now=1101.25).startswith("opened 1,200 of 14,000 · about "), progress_say(P(phase="ffprobe"), now=1101.25))
    check("progress: no guess at the time before there is a pace (nothing done yet, or the step began seconds ago)", progress_say(P(done=0), now=1500) == "checked 0 of 14,000" and progress_say(P(), now=1002) == "checked 1,200 of 14,000",
          (progress_say(P(done=0), now=1500), progress_say(P(), now=1002)))
    check("progress: no time left once everything is counted, and a count past the total is not shown", progress_say(P(done=14000), now=1500) == "checked 14,000 of 14,000" and progress_say(P(done=15000), now=1500) == "checked 14,000 of 14,000")
    check("progress: nothing to say when idle, finished, failed, or the step has nothing to count", [progress_say(P(phase=x), now=1500) for x in ("idle", "done", "failed", "")] + [progress_say(P(total=0), now=1500), progress_say({})] == [""] * 6)
    check("progress: a step without a start time still gets its count", progress_say(P(phase_started=None), now=1500) == "checked 1,200 of 14,000")
    audit.progress("idle", "", 0, 0); t0 = time.time(); audit.progress("ffprobe", "x", 0, 10); a = audit.PROGRESS.get("phase_started"); audit.progress(done=5); audit.progress("ffprobe", done=6)
    check("progress: each step remembers when it began, and stays put while the same step goes on", a is not None and t0 - 1 <= a <= time.time() and audit.PROGRESS.get("phase_started") == a, (a, audit.PROGRESS.get("phase_started")))
    audit.progress("checking", "y", 0, 10); check("progress: the next step starts its own clock", audit.PROGRESS["phase_started"] >= a and audit.PROGRESS["phase"] == "checking"); audit.progress("idle", "", 0, 0)

# ---- part 2: which show
pick = need("pick_trial_show")
if pick:
    S = [("sonarr", 1, "Alpha Show", 3), ("sonarr", 2, "Harbour Lights", 18), ("sonarr", 3, "Paper Lanterns", 60), ("sonarr", 4, "Harbour Lights Revisited", 6), ("sonarr", 5, "Quiet Orchard", 0)]
    check("pick: nothing typed -> the show closest to twenty episodes", pick(S) == S[1] and pick(S, "   ") == S[1], pick(S))
    check("pick: the typed title wins, whatever its size; case and extra spaces do not matter", pick(S, "paper  LANTERNS ") == S[2] and pick(S, "Alpha Show") == S[0], pick(S, "paper  LANTERNS "))
    check("pick: an exact title beats a longer title that starts the same", pick(S, "harbour lights") == S[1], pick(S, "harbour lights"))
    check("pick: part of a title is enough (starts with it, else contains it)", pick(S, "paper") == S[2] and pick(S, "revisited") == S[3] and pick(S, "harbour") == S[1], (pick(S, "paper"), pick(S, "revisited"), pick(S, "harbour")))
    check("pick: a show with no files is never picked, typed or not", pick(S, "Quiet Orchard") is None and pick([S[4]]) is None and pick([]) is None, pick(S, "Quiet Orchard"))
    check("pick: an unknown title picks nothing rather than something else", pick(S, "Northern Ferry") is None, pick(S, "Northern Ferry"))

# ---- part 3: the try itself
def open_rows():
    c_ = audit.db()
    try: return [dict(zip(("app", "fid", "check", "label", "path"), r)) for r in c_.execute("SELECT app, fid, check_code, label, path FROM finding WHERE resolved_at IS NULL")]
    finally: c_.close()
def n_runs():
    c_ = audit.db()
    try: return c_.execute("SELECT count(*) FROM run").fetchone()[0]
    finally: c_.close()
def wait_done(secs=60):
    t_ = time.time() + secs
    while time.time() < t_ and (audit.RUN_LOCK.locked() or audit.PROGRESS.get("phase") not in ("done", "failed")): time.sleep(0.05)
    return audit.PROGRESS.get("phase")
ui_try = need("ui_try_one"); asked = []; seen = []
real_api = audit.api
def spy_api(base, key, path, *a, **k): asked.append(path); return real_api(base, key, path, *a, **k)
def fake_ffprobe(p): seen.append((p, audit.PROGRESS.get("phase"), audit.PROGRESS.get("done"), audit.PROGRESS.get("total"))); time.sleep(0.01); return False, {"error": "a stand-in, not a video"}
real_progress = audit.progress; told = []   # every count the step hands to the page, in order, as the app reports it
def spy_progress(*a, **k):
    real_progress(*a, **k)
    d = k.get("done", a[2] if len(a) > 2 else None)   # the step starts with progress("ffprobe", detail, 0, total): its 0 comes by position
    if audit.PROGRESS.get("phase") == "ffprobe" and d is not None: told.append(d)
audit.api = spy_api; audit.ffprobe = fake_ffprobe; audit.progress = spy_progress; audit.PROBE_WORKERS = 1
if ui_try:
    c = audit.db(); audit.load_settings(c)
    # a row about another title that is already open: the try must leave it alone
    audit.upsert_finding(c, "feedfeedfeedfeed", "sonarr", 3001, "NO_SUBS", "low", "Paper Lanterns S01E01", "/x/Paper Lanterns S01E01.mkv", "no subtitles", time.time() - 3600); c.commit()
    code, obj = ui_try(c, {"show": "Northern Ferry"}, "tester")
    check("try: an unknown title is refused in plain words, and nothing starts", code == 404 and "Northern Ferry" in obj.get("error", "") and "leave the box empty" in obj.get("error", "") and not audit.RUN_LOCK.locked(), (code, obj))
    audit.RUN_LOCK.acquire(); code, obj = ui_try(c, {}, "tester"); audit.RUN_LOCK.release()
    check("try: refused while an audit is running", code == 409 and "already running" in obj.get("error", ""), (code, obj))
    asked.clear(); code, obj = ui_try(c, {"show": ""}, "tester")
    check("try: with nothing typed it starts on the show closest to twenty episodes and says which", code == 202 and obj.get("title") == "Harbour Lights" and obj.get("files") == 18, (code, obj))
    phase = wait_done(); r = open_rows(); mine = [x for x in r if x["label"].startswith("Harbour Lights S01")]
    check("try: it finishes", phase == "done", (phase, audit.PROGRESS.get("detail")))
    check("try: only that show's files were asked for (not the 60-episode show, not the movies)", "episodefile?seriesId=2" in asked and not [p for p in asked if p.startswith(("episodefile?seriesId=", "episode?seriesId=", "moviefile")) and not p.endswith("seriesId=2")], asked)
    check("try: every file of the show was opened, and no other file", sorted(p for p, *_ in seen) == sorted(f["path"] for f in W["files"] if f["seriesId"] == 2), len(seen))
    counted = [d for _, ph, d, tot in seen if ph == "ffprobe" and tot == 18]
    # The count is read from what the step reports (told), not from inside the file being opened: that runs on the worker thread, which starts the
    # next file while the main thread is still writing the last count down, so a sample taken there lagged by one or two now and then on a busy CI runner.
    check("try: every file was opened during the file-opening step of this one show", len(counted) == len(seen) == 18, (len(counted), len(seen)))
    check("try: the count moves file by file while they are opened (a short list is not counted in steps of 25)", told[1:] == list(range(1, 19)) and told[:1] == [0], told)   # 0 when the step starts, then one per file finished
    check("try: what it found is stored as findings about that show", len({x["fid"] for x in mine}) == 18 and all(x["app"] == "sonarr" for x in mine), [x["label"] for x in r][:8])
    check("try: no finding about any other title appeared, and the one already open is still open", {x["label"] for x in r} - {x["label"] for x in mine} == {"Paper Lanterns S01E01"}, sorted({x["label"] for x in r} - {x["label"] for x in mine}))
    check("try: no run is recorded - the first whole audit is still ahead", n_runs() == 0 and audit.ui_setup(c)["first_run_done"] is False, n_runs())
    t = audit.ui_setup(c).get("trial") or {}
    check("try: Setup can say what was tried and what came of it", t.get("title") == "Harbour Lights" and t.get("files") == 18 and t.get("findings") == len(mine) and t.get("state") == "done", t)
    st = audit.ui_state(c); pr = st.get("progress") or {}
    check("try: the page state carries the result and the findings", (pr.get("trial") or {}).get("title") == "Harbour Lights" and pr.get("phase") == "done" and pr.get("say") == "" and len([f for f in st.get("findings", []) if f["title"].startswith("Harbour Lights S01")]) == len(mine), (pr, len(st.get("findings", []))))
    acts = [a for a in c.execute("SELECT kind, label, detail, result FROM action").fetchall() if a[0] == "try-one"]
    check("try: it is written in Actions, with who started it", len(acts) == 1 and acts[0][1] == "Harbour Lights" and "tester" in acts[0][2] and "18 file(s) checked" in acts[0][3], acts)
    # a running step, as the page gets it
    audit.PROGRESS.update(phase="checking", done=30, total=120, phase_started=time.time() - 60)
    say = (audit.ui_state(c).get("progress") or {}).get("say")
    check("state: while a step runs the page gets the sentence ready-made", say == "checked 30 of 120 · about 3 minutes left", say)
    audit.progress("done", "", 0, 0)
    # the same through the page's own door: POST /api/tryone, as the button sends it
    import json, threading, urllib.request, urllib.error
    from http.server import ThreadingHTTPServer
    web = ThreadingHTTPServer(("127.0.0.1", 0), audit.Handler); threading.Thread(target=web.serve_forever, daemon=True).start()
    def post(path, body):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{web.server_address[1]}{path}", data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"}), timeout=30) as r_: return r_.status, json.loads(r_.read() or b"{}")
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
    seen.clear(); asked.clear(); code, obj = post("/api/tryone", {"show": "revisited"}); phase = wait_done()
    check("try: the page's request starts it, and a typed title is the one tried", code == 202 and obj.get("title") == "Harbour Lights Revisited" and obj.get("files") == 6 and phase == "done" and len(seen) == 6 and all("Revisited" in p for p, *_ in seen), (code, obj, phase, len(seen)))
    code, obj = post("/api/tryone", {"show": "Northern Ferry"}); check("try: the page's request for an unknown title gets the plain refusal", code == 404 and "Northern Ferry" in obj.get("error", ""), (code, obj))
    web.shutdown()
    # the whole audit afterwards: everything is listed, the tried show's rows carry over, the run is recorded, the try is no longer 'the latest'
    before = {(x["fid"], x["check"]) for x in open_rows() if x["label"].startswith("Harbour Lights S01")}; seen.clear()
    audit.guarded_run(); r2 = open_rows(); after = {(x["fid"], x["check"]) for x in r2 if x["label"].startswith("Harbour Lights S01")}
    check("afterwards: the first whole audit runs, is recorded, and covers the other titles too", n_runs() == 1 and audit.ui_setup(c)["first_run_done"] is True and any(x["label"].startswith("Paper Lanterns") and x["fid"] != 3001 for x in r2) and any(x["app"] == "radarr" for x in r2), (n_runs(), len(r2)))
    check("afterwards: the tried show's findings are the same rows, and its files were not opened a second time", before <= after and not [p for p, *_ in seen if "Harbour Lights (2019)" in p], (len(before), len(after), len(seen)))
    check("afterwards: a whole audit is not reported as a try", audit.PROGRESS.get("trial") is None, audit.PROGRESS.get("trial"))
    c.close()

srv.shutdown(); bad = results.count(False)
print(f"\n{bad} failure(s) of {len(results)}"); sys.exit(1 if bad else 0)
