"""#98 the content check keeps to a total time budget, and the page never shows waiting time as running time.
A fake speech-to-text engine that never answers, or answers one byte at a time, and a fake ffmpeg that hangs: the check ends within its budget,
its ffmpeg is gone, no temporary audio is left, and the row says the check took too long (not 'mislabeled', not 'inconclusive'). The night
tries it again after a pause that grows, never every night. The same engine answering quickly still gives matches / mislabeled / inconclusive.
A job that waits (Plex is playing, or a restart put it back in line) is shown as waiting with its reason, never as running with a timer.
Run: python tests/verify_budget.py   Exit 1 on failure."""
import json, os, queue, random, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); HERE = os.path.dirname(os.path.abspath(__file__))
T = tempfile.mkdtemp(prefix="auditarr-budget-")
os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", BAZARR_APIKEY="", PLEX_TOKEN="", DOCKER_API="http://127.0.0.1:9", WHISPER_GPU_URL="")
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import audit, synthlib  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:260]}]"), flush=True)
conn = audit.db(); audit.load_settings(conn)

# ---- a small library: one movie, two dozen decoys with their own made-up words, one file with speech but no subtitles
def words(seed, n=16):
    r = random.Random(seed); return [''.join(r.choice("bcdfghjklmnprstvz") + r.choice("aeiou") for _ in range(4)) for _ in range(n)]
ME = dict(id=1, title="Beta Movie", overview="Captain Rowena Thistlewood smuggles a lighthouse keeper's diary across the frozen Varnholm strait while harbour master Oswin Galbraith hunts her through every fogbound village.")
DECOYS = [dict(id=100 + i, title=f"Decoy {i}", overview=" ".join(w.capitalize() if j % 4 == 0 else w for j, w in enumerate(words(i)))) for i in range(24)]
audit.api = lambda base, key, path, *a, **k: ME if path == "movie/1" else [ME] + DECOYS if path == "movie" else None
audit.arr_apps = lambda: {"radarr": ("http://radarr.invalid", "k", "movie")}
MEDIA = synthlib.make(os.path.join(T, "movies", "Beta Movie (2021)", "Beta Movie (2021).mkv"), seconds=200)
conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES('f1','radarr',21,'TITLE_MISMATCH','medium','Beta Movie (2021)',?,?,?,?)",
             (MEDIA, "embedded title 'Other' does not match 'Beta Movie'", time.time(), time.time())); conn.commit()
JOB = dict(type="verify", finding="f1", app="radarr", fid=21, path=MEDIA, parent_id=1, ep_ids=[1], label="Beta Movie (2021)", actor="nightly")

# ---- the fake speech-to-text engine
MODE = {"m": "never"}; ANSWER = {"match": ME["overview"] + " " + ME["overview"].lower(), "wrong": DECOYS[3]["overview"] + " " + DECOYS[3]["overview"].lower(), "quiet": "la la la"}
class Engine(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); self.rfile.read(n) if n else b""
        m = MODE["m"]
        if m == "never": time.sleep(3600); return   # busy forever: never a byte
        if m == "error": self.send_response(500); self.send_header("Content-Length", "0"); self.end_headers(); return
        if m == "drip":   # keeps the connection busy: one byte every 0.2 s, never done - urllib's per-read timeout never fires
            self.send_response(200); self.send_header("Content-Type", "text/plain"); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
            try:
                while True: self.wfile.write(b"1\r\n \r\n"); self.wfile.flush(); time.sleep(0.2)
            except OSError: return
        body = ANSWER[m].encode(); self.send_response(200); self.send_header("Content-Type", "text/plain"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
srv = ThreadingHTTPServer(("127.0.0.1", 0), Engine); threading.Thread(target=srv.serve_forever, daemon=True).start()
ENGINE = f"http://127.0.0.1:{srv.server_address[1]}"; audit.SUBGEN_URLS = [ENGINE]

def children():
    """Processes this test started that are still there (zombies included)."""
    out = []
    for p in os.listdir("/proc"):
        if not p.isdigit(): continue
        try: st = open(f"/proc/{p}/stat").read(); ppid = int(st.rsplit(")", 1)[1].split()[1]); comm = st.split("(", 1)[1].rsplit(")", 1)[0]
        except (OSError, IndexError, ValueError): continue
        if ppid == os.getpid(): out.append((int(p), comm))
    return out
def temp_audio(): return sorted(f for f in os.listdir(T) if f.startswith("verify-") and f.endswith(".wav"))
def run_job(limit):
    """_verify_job in a thread, as the worker runs it -> (seconds, return value or exception, finished?). A job still running after `limit` s fails the check."""
    out = {}
    def go():
        t0 = time.time()
        try: out["r"] = audit._verify_job(dict(JOB))
        except BaseException as e: out["r"] = e
        out["t"] = time.time() - t0
    th = threading.Thread(target=go, daemon=True); th.start(); th.join(limit)
    return out.get("t", limit), out.get("r"), not th.is_alive()
def finding(): return conn.execute("SELECT detail, severity FROM finding WHERE id='f1'").fetchone()
def last_verify(): return (conn.execute("SELECT result FROM action WHERE kind='verify' ORDER BY rowid DESC LIMIT 1").fetchone() or [""])[0]
def reset():
    conn.execute("UPDATE finding SET detail=?, severity='medium' WHERE id='f1'", ("embedded title 'Other' does not match 'Beta Movie'",)); conn.execute("DELETE FROM fixfail"); conn.commit()

# ---- 1. the request can no longer outlast the budget
audit.VERIFY_BUDGET_S = 3
for mode, what in (("never", "an engine that never answers"), ("drip", "an engine that answers one byte at a time")):
    reset(); MODE["m"] = mode
    secs, res, done = run_job(audit.VERIFY_BUDGET_S + 15)
    d, sev = finding(); conn.commit()
    check(f"{what}: the check ends within its budget", done and secs <= audit.VERIFY_BUDGET_S + 2, (secs, res))
    check(f"{what}: it ends as 'took too long', not as a verdict", res == "failed" and d.startswith(audit.VERIFY_SLOW_MARK) and "MISLABELED" not in d and "[verified" not in d, (res, d[:120]))
    check(f"{what}: the severity is left alone", sev == "medium", sev)
    check(f"{what}: Actions says it in a sentence", last_verify().startswith("FAILED The content check took over"), last_verify())
    check(f"{what}: no temporary audio is left", not temp_audio(), temp_audio())
    check(f"{what}: no ffmpeg is left running", not children(), children())
plain = audit.plain_sentence("TITLE_MISMATCH", "medium", "Beta Movie (2021)", finding()[0], "radarr")
check("the row's sentence says the check took too long, not that it was checked", plain.startswith("The content check took over") and "Checked" not in plain and "inconclusive" not in plain, plain)
check("the jobs list shows the sentence, not an error code", audit.plain_failure("verify", last_verify().split(" | ")[0]).startswith("The content check took over"), audit.plain_failure("verify", last_verify()))

# ---- 2. a hanging ffmpeg is stopped, and its half-written audio removed
reset(); MODE["m"] = "never"; fake = os.path.join(T, "fakebin"); os.makedirs(fake, exist_ok=True); pidfile = os.path.join(T, "ffmpeg.pid")
open(os.path.join(fake, "ffmpeg"), "w").write(f"#!/bin/sh\necho $$ > {pidfile}\nfor a; do last=$a; done\nhead -c 4096 /dev/zero > \"$last\"\nexec sleep 60\n"); os.chmod(os.path.join(fake, "ffmpeg"), 0o755)
real_path = os.environ["PATH"]; os.environ["PATH"] = fake + os.pathsep + real_path
try: secs, res, done = run_job(audit.VERIFY_BUDGET_S + 15)
finally: os.environ["PATH"] = real_path
pid = int(open(pidfile).read().strip()) if os.path.exists(pidfile) else 0
check("a hanging ffmpeg: the check ends within its budget", done and secs <= audit.VERIFY_BUDGET_S + 2, (secs, res))
check("…its ffmpeg is gone", pid and not os.path.exists(f"/proc/{pid}") and not children(), (pid, children()))
check("…the half-written audio is removed", not temp_audio(), temp_audio())
check("…and it is 'took too long' too", res == "failed" and finding()[0].startswith(audit.VERIFY_SLOW_MARK), (res, finding()[0][:80]))

# ---- 3. the night tries again later, with a pause that grows, never every night
reset(); MODE["m"] = "never"; run_job(audit.VERIFY_BUDGET_S + 15)
check("after a check ran out of time, tonight's plan skips it", audit.fix_wait(conn, "verify", MEDIA) and "Beta Movie (2021)" not in [x["label"] for x in audit.plan_tonight(conn)["verify"]], audit.fix_wait(conn, "verify", MEDIA))
check("…a day later it is due again", audit.fix_wait(conn, "verify", MEDIA, now=time.time() + 86400 + 60) is None)
run_job(audit.VERIFY_BUDGET_S + 15)
check("…after a second time it waits three days", audit.fix_wait(conn, "verify", MEDIA, now=time.time() + 2 * 86400) and audit.fix_wait(conn, "verify", MEDIA, now=time.time() + 3 * 86400 + 60) is None)
run_job(audit.VERIFY_BUDGET_S + 15)
check("…and after three times the night stops and says so", (audit.fix_wait(conn, "verify", MEDIA, now=time.time() + 30 * 86400) or "").startswith("gave up") and any(k == "verify" for k, *_ in audit.gave_up(conn)))
src = open(os.path.join(ROOT, "audit.py")).read()
check("the nightly content checks ask the same pause first", 'if fix_wait(conn, "verify", it_["path"], it_.get("mtime")): continue' in src)

# ---- 4. a quick engine: the verdicts are what they were
audit.VERIFY_BUDGET_S = 1800
for mode, want in (("match", "CONTENT MATCHES Beta Movie"), ("wrong", "MISLABELED: the dialogue matches 'Decoy 3'"), ("quiet", "inconclusive - no usable dialogue")):
    reset(); MODE["m"] = mode; conn.execute("INSERT INTO fixfail VALUES('verify', ?, ?, 1, ?, 'x')", (MEDIA, os.stat(MEDIA).st_mtime, time.time())); conn.commit()
    secs, res, done = run_job(120); d = finding()[0]
    check(f"a quick engine, {mode}: the verdict is '{want.split(':')[0]}'", done and d.startswith("[verified") and want in d, d[:160])
    check("…a finished check clears the wait", audit.fix_wait(conn, "verify", MEDIA) is None)
MODE["m"] = "error"; reset(); secs, res, done = run_job(60)
check("an engine that refuses: answered at once as before (each clip failed), not 'took too long'", done and secs < 30 and res != "failed" and audit.VERIFY_SLOW_MARK not in finding()[0] and "sample failed" in last_verify(), (secs, res, last_verify()[:160]))

# ---- 5. the request helper on its own: its total limit, the budget, a normal answer
MODE["m"] = "drip"; t0 = time.time()
try: audit.post_within(ENGINE + "/asr", b"x", {}, 1); got = "answer"
except audit.TooSlow: got = "TooSlow"
except TimeoutError: got = "TimeoutError"
check("a dripping answer is cut at the request's own limit (a timeout, so the next engine may try)", got == "TimeoutError" and time.time() - t0 < 2.5, (got, time.time() - t0))
audit._BUDGET.until = time.time() + 1; t0 = time.time()
try: audit.post_within(ENGINE + "/asr", b"x", {}, 900); got = "answer"
except audit.TooSlow: got = "TooSlow"
except TimeoutError: got = "TimeoutError"
finally: audit._BUDGET.until = None
check("…and at the end of the check's budget (no other engine is tried then)", got == "TooSlow" and time.time() - t0 < 2.5, (got, time.time() - t0))
MODE["m"] = "match"; check("a normal answer comes back whole", audit.post_within(ENGINE + "/asr", b"x", {}, 10) == ANSWER["match"])

# ---- 6. waiting is shown as waiting, running as running
real_lane = audit._lane; wq = queue.PriorityQueue(); audit._lane = lambda job: wq
def jobs_row(label):
    st = audit.ui_state(conn); return next((j for j in st["jobs"]["recent"] if j["label"] == label), {}), st["jobs"]["active"]
# a restart: the job that was running goes back in line as queued, without its old start time
conn.execute("INSERT INTO jobs(ts, job, status, started_at) VALUES(?,?,'running',?)", (time.time() - 21700, json.dumps(dict(JOB, label="Restarted (2020)")), time.time() - 21655)); conn.commit()
audit.requeue_jobs()
rid = conn.execute("SELECT id FROM jobs WHERE job LIKE '%Restarted (2020)%'").fetchone()[0]
check("after a restart, a job that was running is queued again, not left 'running' with its old start", conn.execute("SELECT status, started_at FROM jobs WHERE id=?", (rid,)).fetchone() == ("queued", None))
audit.HELD[rid] = "someone is watching on Plex (1 stream)"
row, act = jobs_row("Restarted (2020)")
check("a job on hold is shown as waiting, with the reason", row.get("status") == "waiting" and "watching on Plex" in (row.get("waiting") or ""), row)
check("…with no running timer", row.get("running_for") is None and act.get("verify", {}).get("running") == 0 and act.get("verify", {}).get("waiting") == 1, (row, act))
audit.HELD.pop(rid, None); conn.execute("UPDATE jobs SET status='running', started_at=? WHERE id=?", (time.time() - 21655, rid)); conn.commit()
row, act = jobs_row("Restarted (2020)")
check("a job the database calls running but no worker runs has no timer", row.get("status") == "queued" and row.get("running_for") is None, row)
conn.execute("UPDATE jobs SET status='done', done_at=? WHERE id=?", (time.time(), rid)); conn.commit()
while not wq.empty(): wq.get_nowait()
# the real worker: held while Plex plays, then running with a timer from its real start, then done
STREAMS = [1]; audit.plex_streams = lambda max_age=60: STREAMS[0]; audit.QUIET_RECHECK_S = 0.2
audit.ui_settings_post(conn, {"set": {"QUIET_HOURS": "", "QUIET_WHEN_STREAMING": "on"}}, "test")
go = threading.Event(); real_verify = audit._verify_job; audit._verify_job = lambda job: go.wait(20)
threading.Thread(target=audit.sub_worker, args=(wq,), daemon=True).start()
audit.enqueue(dict(JOB, label="Held (2022)")); time.sleep(0.8)
row, act = jobs_row("Held (2022)")
check("while Plex plays, the nightly check is waiting: Plex is playing", row.get("status") == "waiting" and "watching on Plex" in (row.get("waiting") or "") and row.get("running_for") is None, row)
STREAMS[0] = 0; time.sleep(1.5)
row, act = jobs_row("Held (2022)")
check("once the stream ends it runs, timed from when it started", row.get("status") == "running" and row.get("running_for") is not None and row["running_for"] < 5 and act["verify"]["running_for"] < 5, (row, act))
go.set(); time.sleep(0.5)
row, act = jobs_row("Held (2022)")
check("…and is done after", row.get("status") == "done" and not audit.RUNNING, (row, audit.RUNNING))

# ---- 7. a busy database never ends the worker
real_db = audit.db; fails = {"n": 1}
class Locked:
    def __init__(self, c): self.c = c
    def execute(self, q, *a):
        if "UPDATE jobs SET" in q and "done_at" in q and fails["n"] > 0: fails["n"] -= 1; raise audit.sqlite3.OperationalError("database is locked")
        return self.c.execute(q, *a)
    def __getattr__(self, k): return getattr(self.c, k)
audit.db = lambda: Locked(real_db()); ran = []; audit._verify_job = lambda job: ran.append(job["label"])
try:
    audit.enqueue(dict(JOB, label="Locked (2023)", pressed=True)); time.sleep(4)
    audit.enqueue(dict(JOB, label="After (2023)", pressed=True)); time.sleep(1)
finally: audit.db = real_db
st_l = conn.execute("SELECT status FROM jobs WHERE job LIKE '%Locked (2023)%'").fetchone()
check("a locked database when a job ends: its status is saved on the next try", st_l and st_l[0] == "done", st_l)
check("…and the worker goes on with the next job", ran == ["Locked (2023)", "After (2023)"], ran)
audit._verify_job = real_verify; audit._lane = real_lane

bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed", flush=True)
os._exit(1 if bad else 0)   # the fake engine still holds a never-answered request open; do not wait for it
