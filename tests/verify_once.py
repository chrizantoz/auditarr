"""H4: a content check's verdict stays with the file it was made on. Every audit writes each row fresh; that wiped the verdict the check had
put on the row, so the night checked the same unchanged file again, every night (14 of 14 nightly content checks in one week, on a real library).
Here: the night checks a file once; every audit after that puts the verdict back on the row (with its severity), the night does not queue the
check again and Tonight's plan agrees. A changed file is checked again. A check that ran out of time keeps the #98 pauses (1, 3, then 7 days),
a check that could not run waits the same way, and a person's 'Check again' still runs and replaces the verdict.
Rows with verdicts never crowd out an older row that needs its check, and for movies too the plan lists exactly what the night queues.
The content check itself is a stand-in here (tests/verify_budget.py runs the real one); this suite is about when it runs and what the row keeps.
Run: python tests/verify_once.py   Exit 1 on failure."""
import hashlib, inspect, os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-once-")
os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", BAZARR_APIKEY="", PLEX_TOKEN="", DOCKER_API="http://127.0.0.1:9", WHISPER_GPU_URL="")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"), flush=True)
conn = audit.db(); audit.load_settings(conn)

# ---- one episode whose embedded title does not match: the kind of row the night checks by itself
MEDIA = os.path.join(T, "tv", "Alpha Show", "Season 01", "Alpha Show - S01E02.mkv"); os.makedirs(os.path.dirname(MEDIA))
open(MEDIA, "wb").write(os.urandom(256 * 1024)); OLD = time.time() - 40 * 86400; os.utime(MEDIA, (OLD, OLD))
LABEL = "Alpha Show S01E02"; FID = hashlib.sha1(b"sonarr|7|TITLE_MISMATCH").hexdigest()[:16]
CHECK_DETAIL, CHECK_SEV = "embedded title 'Beta Show 1x05' does not match", "medium"   # what the audit's own check says, every night
audit.arr_apps = lambda: {"sonarr": ("http://sonarr.invalid", "k", "series")}
EP_FILE = {"id": 7, "seriesId": 3, "path": MEDIA}
def fake_api(base, key, path, *a, **k):
    if path == "episodefile/7": return dict(EP_FILE)
    if path == "series/3": return {"id": 3, "title": "Alpha Show", "originalLanguage": {"name": "English"}, "monitored": True}
    if path.startswith("episode?seriesId=3"): return [{"id": 11, "episodeFileId": 7, "seasonNumber": 1, "episodeNumber": 2}]
    return []
audit.api = fake_api
ANSWER = {"v": None}; CALLS = []; ARGS = []
def fake_content(app, fid, path, parent_id, ep_ids, apps):   # stands in for the dialogue comparison
    CALLS.append(path); ARGS.append((app, parent_id, list(ep_ids or []))); v = ANSWER["v"]
    if v == "slow": raise audit.TooSlow()
    if v == "crash": raise RuntimeError("speech-to-text engine said 500")
    return v, "15%: best S01E03 | 50%: best S01E03 | 85%: best S01E03"
audit.verify_content = fake_content
QUEUED = []; audit.enqueue = lambda job: QUEUED.append(job)

def items():
    """What the night's listing and probe hand to the night automation: the file's path, size and modified time as they are now."""
    st = os.stat(MEDIA); return [dict(app="sonarr", kind="series", fid=7, parent_id=3, ep_ids=[11], label=LABEL, path=MEDIA, size=st.st_size, disk_size=st.st_size, mtime=st.st_mtime)]
def audit_pass():
    """The nightly audit writing this row, exactly as run_once's upsert() does: the check's fresh words and severity."""
    r = audit.upsert_finding(conn, FID, "sonarr", 7, "TITLE_MISMATCH", CHECK_SEV, LABEL, MEDIA, CHECK_DETAIL, time.time(), count_run=True); conn.commit(); return r
def night():
    """The night automation's content-check step (run_once calls this) -> how many checks it queued."""
    QUEUED.clear(); n = audit.queue_nightly_verify(conn, audit.arr_apps(), items()); conn.commit(); return n
def run_check(answer, job=None):
    ANSWER["v"] = answer
    return audit._verify_job(dict(job or QUEUED[0]) if (job or QUEUED) else dict(type="verify", finding=FID, app="sonarr", fid=7, path=MEDIA, parent_id=3, ep_ids=[11], label=LABEL, actor="nightly"))
def row(): return conn.execute("SELECT detail, severity, resolved_at FROM finding WHERE id=?", (FID,)).fetchone()
def planned(): return LABEL in [x["label"] for x in audit.plan_tonight(conn)["verify"]]
def touch(dt): t = os.stat(MEDIA).st_mtime + dt; os.utime(MEDIA, (t, t))
WRONG = "MISLABELED: dialogue clearly matches S01E03 but the arr has it as S01E02"
RIGHT = "CONTENT MATCHES S01E02 (clear at 3/3 points)"
check("run_once's night automation uses this step", "auto_verified = queue_nightly_verify(conn, apps, items)" in inspect.getsource(audit.run_once))
check("…and Tonight's plan reads the same list of candidates", "verify_candidates(conn)" in inspect.getsource(audit.plan_tonight) and "verify_candidates(conn)" in inspect.getsource(audit.queue_nightly_verify))

# ---- 1. night one: the row is new, the night checks it, the verdict lands on the row
check("night one: the audit makes the row", audit_pass() == "new")
check("…Tonight's plan lists a content check for it", planned())
check("…and the night queues one", night() == 1 and QUEUED[0]["finding"] == FID and QUEUED[0]["actor"] == "nightly", QUEUED)
run_check(WRONG); d, sev, _ = row()
check("…the check's verdict is on the row", d.startswith("[verified") and "MISLABELED" in d and sev == "high", (d[:120], sev))

# ---- 2. the next nights, file unchanged: the verdict stays on the row and the check is not queued again
d0 = row()[0]; rechecks = 0; after_audit = []
for n_ in range(2, 9):
    audit_pass(); after_audit.append(row()[:2]); q = night(); rechecks += q
    if q: run_check(WRONG)   # the worker runs what the night queued
check("a week of nights on the unchanged file: the night queued no new check, so the content check ran once", rechecks == 0 and len(CALLS) == 1, f"{rechecks} re-checks in 7 nights, {len(CALLS)} runs")
check("…every audit put the verdict back on the row, word for word", all(r_[0] == d0 for r_ in after_audit), [r_[0][:60] for r_ in after_audit][:2])
check("…with its severity (the audit's own check says medium)", all(r_[1] == "high" for r_ in after_audit), [r_[1] for r_ in after_audit])
d, sev = after_audit[-1]
check("…so the row still says what the check found", audit.plain_sentence("TITLE_MISMATCH", sev, LABEL, d, "sonarr").startswith("Checked: the dialogue belongs to a different episode"), audit.plain_sentence("TITLE_MISMATCH", sev, LABEL, d, "sonarr"))
check("…and Tonight's plan does not list it", not planned())
conn.execute("UPDATE finding SET resolved_at=? WHERE id=?", (time.time() - 3600, FID)); conn.commit()
check("a row that closed and opens again on the same file gets its verdict back", audit_pass() == "new" and row()[0] == d0 and row()[1] == "high" and night() == 0, row()[:2])

# ---- 3. the file changes: the old verdict no longer counts, the night checks it again
touch(+3600); audit_pass(); d, sev, _ = row()
check("the file changes (new modified time): the row shows the audit's own words again", d == CHECK_DETAIL and sev == CHECK_SEV, (d[:120], sev))
check("…Tonight's plan lists the check again", planned())
check("…and the night queues it again", night() == 1, QUEUED)
run_check(RIGHT); audit_pass(); d, sev, _ = row()
check("…the new verdict is kept for the new file", d.startswith("[verified") and "CONTENT MATCHES" in d and sev == "low" and night() == 0, (d[:120], sev))
mt = os.stat(MEDIA).st_mtime; open(MEDIA, "ab").write(b"\0" * 4096); os.utime(MEDIA, (mt, mt)); audit_pass()
check("a different file with the same modified time (another size) is checked again too", row()[0] == CHECK_DETAIL and night() == 1, row()[0][:120])
run_check(RIGHT); audit_pass()

# ---- 4. a person presses 'Check again': it runs even though there is a verdict, and its answer replaces the old one
QUEUED.clear(); n_calls = len(CALLS)
st_, res_ = audit.ui_act(conn, {"id": FID, "action": "verify"}, "tester")
check("'Check again' on a row with a verdict still queues the check", st_ == 200 and len(QUEUED) == 1 and QUEUED[0]["actor"] == "tester", (st_, res_, QUEUED))
run_check(WRONG); audit_pass(); d, sev, _ = row()
check("…it runs, and its verdict replaces the old one, also after the next audit", len(CALLS) == n_calls + 1 and "MISLABELED" in d and "CONTENT MATCHES" not in d and sev == "high", (d[:140], sev))
check("…and the night still leaves it alone", night() == 0)

# ---- 5. #98: a check that runs out of time is not a verdict; the night waits 1, then 3, then 7 days, never every night
check("a check that runs out of time ends as 'failed'", run_check("slow") == "failed")
audit_pass()
check("…no older verdict stands in for it after the next audit", not row()[0].startswith("[verified") and row()[1] == CHECK_SEV, row()[:2])
check("…the night does not queue it the next night", night() == 0 and not planned())
conn.execute("UPDATE fixfail SET last = last - 86400 - 60 WHERE kind='verify'"); conn.commit()
check("…a day later it does", night() == 1)
run_check("slow"); conn.execute("UPDATE fixfail SET last = last - 2 * 86400 WHERE kind='verify'"); conn.commit(); audit_pass()
check("…after a second time it still waits after two days", night() == 0)
conn.execute("UPDATE fixfail SET last = last - 86400 - 60 WHERE kind='verify'"); conn.commit()
check("…and goes again after three", night() == 1)
run_check(RIGHT); audit_pass()
check("…a finished check ends the waiting and is kept", audit.fix_wait(conn, "verify", MEDIA) is None and "CONTENT MATCHES" in row()[0] and night() == 0, row()[0][:120])

# ---- 6. a check that could not run, or had nothing to compare with, is not an answer about the file: it waits too, never every night
for answer, what in (("not enough episode descriptions on TVDB to compare against", "nothing to compare with"), ("crash", "an error"), ("episode not found in the arr", "the arr did not know the episode")):
    conn.execute("DELETE FROM fixfail"); conn.commit(); run_check(answer); audit_pass()
    check(f"{what}: no verdict is kept, the row shows the audit's own words", row()[0] == CHECK_DETAIL, row()[0][:120])
    check("…the night waits a day before it asks again, not every night", night() == 0 and (audit.fix_wait(conn, "verify", MEDIA) or "").startswith("waiting"), audit.fix_wait(conn, "verify", MEDIA))
    conn.execute("UPDATE fixfail SET last = last - 86400 - 60 WHERE kind='verify'"); conn.commit()
    check("…and does after it", night() == 1)

# ---- 7. other rows are untouched: a kind of row with no verdict keeps the audit's words and severity
oid = hashlib.sha1(b"sonarr|7|NO_SUBS").hexdigest()[:16]
audit.upsert_finding(conn, oid, "sonarr", 7, "NO_SUBS", "medium", LABEL, MEDIA, "no subtitles", time.time(), count_run=True); conn.commit()
check("a row of another kind on the same file is written as the audit says", conn.execute("SELECT detail, severity FROM finding WHERE id=?", (oid,)).fetchone() == ("no subtitles", "medium"))

# ---- 8. rows with verdicts never hide an older row that still needs its check (the list is cut to 300 only after they are left out)
now = time.time(); conn.execute("UPDATE finding SET resolved_at=? WHERE resolved_at IS NULL", (now,))
SHARED = os.path.join(T, "tv", "Gamma Show", "Gamma Show - S01E01.mkv"); os.makedirs(os.path.dirname(SHARED)); open(SHARED, "wb").write(b"\0" * 4096); sz, mt = os.stat(SHARED).st_size, os.stat(SHARED).st_mtime
for i in range(300):   # 300 newer rows, each already checked, on a file that has not changed
    conn.execute("INSERT INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?)", (f"newer{i}", "sonarr", 1000 + i, "TITLE_MISMATCH", "low", f"Gamma Show S01E{i:03d}", SHARED, "[verified 01:00: NOT A COPY] || x", now - i, now))
    conn.execute("INSERT INTO verdict(finding, path, size, mtime, concl, ts) VALUES(?,?,?,?,?,?)", (f"newer{i}", SHARED, sz, mt, "NOT A COPY of a neighbour", now - 86400))
OLDER = os.path.join(T, "tv", "Delta Show", "Delta Show - S01E04.mkv"); os.makedirs(os.path.dirname(OLDER)); open(OLDER, "wb").write(b"\1" * 4096)
conn.execute("INSERT INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES('older','sonarr',8,'RUNTIME_LONG','medium','Delta Show S01E04',?,'file 60 min vs expected 24 min',?,?)", (OLDER, now - 10 * 86400, now)); conn.commit()
OLDER_IT = dict(app="sonarr", kind="series", fid=8, parent_id=4, ep_ids=[12], label="Delta Show S01E04", path=OLDER, size=4096, disk_size=4096, mtime=os.stat(OLDER).st_mtime)
check("300 newer rows with verdicts on unchanged files: an older row without one is still a candidate", "older" in [r_[0] for r_ in audit.verify_candidates(conn)], len(audit.verify_candidates(conn)))
check("…Tonight's plan lists it", "Delta Show S01E04" in [x["label"] for x in audit.plan_tonight(conn)["verify"]], audit.plan_tonight(conn)["verify"])
QUEUED.clear(); audit.queue_nightly_verify(conn, audit.arr_apps(), [OLDER_IT]); conn.commit()
check("…and the night queues it", [j["finding"] for j in QUEUED] == ["older"], QUEUED)
conn.execute("UPDATE finding SET resolved_at=? WHERE id LIKE 'newer%'", (now,)); conn.commit()

# ---- 9. movies: what Tonight's plan lists is what the night queues (the check reads a movie by its id; a movie has no episode list)
audit.arr_apps = lambda: {"sonarr": ("http://sonarr.invalid", "k", "series"), "radarr": ("http://radarr.invalid", "k", "movie")}
MOVIE = os.path.join(T, "movies", "Beta Movie (2021)", "Beta Movie (2021).mkv"); os.makedirs(os.path.dirname(MOVIE)); open(MOVIE, "wb").write(b"\2" * 8192)
MID = hashlib.sha1(b"radarr|21|TITLE_MISMATCH").hexdigest()[:16]; MLABEL = "Beta Movie (2021)"
def movie_audit(): audit.upsert_finding(conn, MID, "radarr", 21, "TITLE_MISMATCH", "medium", MLABEL, MOVIE, "embedded title 'Other' does not match 'Beta Movie'", time.time(), count_run=True); conn.commit()
MOVIE_IT = dict(app="radarr", kind="movie", fid=21, parent_id=5, ep_ids=[], label=MLABEL, path=MOVIE, size=8192, disk_size=8192, mtime=os.stat(MOVIE).st_mtime)
movie_audit(); plan_l = sorted(x["label"] for x in audit.plan_tonight(conn)["verify"])
QUEUED.clear(); audit.queue_nightly_verify(conn, audit.arr_apps(), [OLDER_IT, MOVIE_IT]); conn.commit(); night_l = sorted(j["label"] for j in QUEUED)
check("a movie row: Tonight's plan lists a content check for it", MLABEL in plan_l, plan_l)
check("…and the night queues it, by the movie's id", any(j["finding"] == MID and j["parent_id"] == 5 for j in QUEUED), QUEUED)
check("…what the plan lists is exactly what the night queues", plan_l == night_l, (plan_l, night_l))
mj = next((j for j in QUEUED if j["finding"] == MID), None); n_args = len(ARGS)
if mj: run_check("CONTENT MATCHES Beta Movie", mj)
check("…the check runs on the movie (its id, no episode list)", ARGS[n_args:] == [("radarr", 5, [])], ARGS[n_args:])
movie_audit(); md = conn.execute("SELECT detail, severity FROM finding WHERE id=?", (MID,)).fetchone()
QUEUED.clear(); audit.queue_nightly_verify(conn, audit.arr_apps(), [MOVIE_IT]); conn.commit()
check("…its verdict is kept like an episode's, and the night does not check it again", md[0].startswith("[verified") and "CONTENT MATCHES" in md[0] and md[1] == "low" and not QUEUED, (md, QUEUED))

bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed", flush=True)
sys.exit(1 if bad else 0)
