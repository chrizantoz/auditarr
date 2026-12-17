"""Nightly self-test, run INSIDE the container after the audit (or on demand via GET /api/selftest):
1) re-probe a sample of findings per check and assert the claimed condition (detector truth),
2) exercise every API endpoint and every guard (API health). Buttons are only ever pressed on rows the self-test makes itself, for a small
   video it makes itself in a temp folder; a setting it changes is put back as it was (H3: it used to silence a real title and ask Plex to rescan it).
Writes /config/reports/selftest.json (+ appends a line to selftest-history.jsonl). Exit code 1 on any failure."""
import json, os, random, shutil, sqlite3, subprocess, sys, tempfile, time, urllib.request, urllib.error, uuid, datetime
BASE = os.environ.get("SELFTEST_BASE", "http://127.0.0.1:3091"); CONFIG = os.environ.get("CONFIG_DIR", "/config"); N = int(os.environ.get("SELFTEST_SAMPLE", "2"))
results = []
def check(name, cond, info=""): results.append({"name": name, "ok": bool(cond), "info": str(info)[:160]})
def req(path, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method or ("POST" if data else "GET"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as x:
            raw = x.read(); ct = x.headers.get("Content-Type") or ""
            return x.status, (json.loads(raw or b"{}") if "json" in ct or path.endswith(".json") else raw[:100])
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"{}")
        except Exception: return e.code, {}
def make_test_video(path):
    """8 s of video whose audio starts 3 s late, right where the picture cuts from black: an intentional delay that 'Fix the audio delay' must refuse."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=3", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=5",
           "-itsoffset", "3", "-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a"]
    err = ""
    for vc in (["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"], ["-c:v", "mpeg4"]):   # mpeg4 is built into every ffmpeg
        try:
            p = subprocess.run(cmd + vc + ["-c:a", "aac", "-b:a", "32k", path], capture_output=True, text=True, timeout=120)
            if p.returncode == 0 and os.path.exists(path): return True, ""
            err = (p.stderr or "").strip()[-150:]
        except Exception as e: err = repr(e)[:150]
    return False, err
def read_bytes(p):
    try: return open(p, "rb").read()
    except FileNotFoundError: return None
def put_back_ignore(ig, before, rule):
    """Take the self-test's own line out of ignore.txt again. When nothing else changed meanwhile the file gets back its exact old bytes
    (or goes away again if there was none); otherwise only lines carrying the self-test's rule are dropped."""
    now = read_bytes(ig)
    if now is None or rule.encode() not in now: return
    added = now[len(before):] if before is not None and now.startswith(before) else None
    if added is not None and all(l.split(b"#", 1)[0].strip() in (b"", rule.encode()) for l in added.splitlines()): new = before
    elif before is None and all(l.split(b"#", 1)[0].strip() in (b"", rule.encode()) for l in now.splitlines()): os.remove(ig); return
    else: new = b"".join(l for l in now.splitlines(keepends=True) if rule.encode() not in l)
    tmp = ig + ".selftest.tmp"; open(tmp, "wb").write(new); st = os.stat(ig)
    try: os.chmod(tmp, st.st_mode & 0o7777); os.chown(tmp, st.st_uid, st.st_gid)
    except OSError: pass
    os.replace(tmp, ig)
t0 = time.time()
# ---- 1. detector truth (sample) ----
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import verify_checks_lib as V
except ImportError:
    V = None
c = sqlite3.connect(os.path.join(CONFIG, "state.db"), timeout=30)
rows = c.execute("SELECT check_code, severity, label, path, detail FROM finding WHERE resolved_at IS NULL AND path IS NOT NULL").fetchall()
by = {}
for r in rows: by.setdefault(r[0], []).append(r)
def probe(p):
    o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=title:stream=index,codec_type,codec_name,profile,pix_fmt,field_order,start_time:stream_tags=language", "-of", "json", p], capture_output=True, text=True, timeout=120)
    return json.loads(o.stdout or "{}")
lang = lambda s: ((s.get("tags") or {}).get("language") or "und").lower()
def verify(code, pr):
    a = [s for s in pr.get("streams", []) if s.get("codec_type") == "audio"]; v = [s for s in pr.get("streams", []) if s.get("codec_type") == "video"]
    if code == "HI10P": return bool(v) and v[0]["codec_name"] == "h264" and "10" in (v[0].get("pix_fmt") or "")
    if code == "INTERLACED": return bool(v) and (v[0].get("field_order") or "progressive") not in ("progressive", "unknown", "")
    if code == "AV1": return bool(v) and v[0]["codec_name"] == "av1"
    if code == "TRUEHD_ONLY": return bool(a) and all(s["codec_name"] in ("truehd", "mlp") or (s["codec_name"] == "dts" and "MA" in (s.get("profile") or "")) for s in a)
    if code == "UND_AUDIO_NO_SUBS": return bool(a) and all(lang(s) in ("und", "") for s in a)
    if code == "WRONG_LANGUAGE": return bool(a) and not any(lang(s) in ("eng", "en") for s in a)
    if code == "DUB_ONLY": return bool(a) and not any(lang(s) in ("jpn", "ja") for s in a)
    if code == "AUDIO_OFFSET":
        vs = float(v[0].get("start_time") or 0) if v else 0; return bool(a) and max(abs(float(s.get("start_time") or 0) - vs) for s in a) > 1.5
    return None
random.seed(int(time.time()) // 86400)
for code in sorted(by):
    for _, sev, label, path, detail in random.sample(by[code], min(N, len(by[code]))):
        if not os.path.exists(path): continue
        try:   # a file rewritten after it was flagged (a label set, a remux) is not a detector failure: the next check decides, this one skips
            seen_at = next((r[0] for r in c.execute("SELECT last_seen FROM finding WHERE path=? AND check_code=? AND resolved_at IS NULL", (path, code))), None)
            if seen_at and os.path.getmtime(path) > float(seen_at) + 1: print(f"skip detector {code}: {label[:40]} (file changed after it was flagged)"); continue
        except Exception: pass
        try:
            pr = probe(path)
            if not pr.get("streams"): time.sleep(3); pr = probe(path)   # a file being moved/rewritten at this very second is not a detector failure
            if not pr.get("streams"): print(f"skip detector {code}: {label[:40]} (file unreadable right now)"); continue
            res = verify(code, pr); info = "audio=" + ",".join(lang(s_) for s_ in pr.get("streams", []) if s_.get("codec_type") == "audio") + " video=" + ",".join(s_.get("codec_name", "?") for s_ in pr.get("streams", []) if s_.get("codec_type") == "video")
        except Exception as e: res = False; info = repr(e)[:120]
        if res is not None: check(f"detector {code}: {label[:40]}", res, info)
# ---- 2. API health (reversible) ----
for p in ("/health", "/api/state", "/api/history", "/api/settings", "/api/trash", "/latest.json", "/latest.html", "/", "/progress.json"):
    s, _ = req(p); check(f"GET {p}", s in (200, 503) if p == "/health" else s == 200, f"HTTP {s}")
st = req("/api/state")[1]; F = st.get("findings", [])
SANDBOX = st.get("sandbox") is True or os.environ.get("SANDBOX") == "1"   # the public playground: connections are locked, so some checks meet the lock instead
check("state has required keys", all(k in st for k in ("findings", "regrabs", "health", "jobs", "by_library", "trash")))
check("findings carry library + links", all(f.get("library") for f in F) and all(f.get("arr") for f in F if f["app"] != "disk"))
check("per-app file counts present", bool((st.get("run") or {}).get("files_by_app")))
def stale_saved():   # the STALE_HOURS row of the settings list: what the user saved in the page (None = nothing saved)
    s_, j_ = req("/api/settings"); return next((i for i in j_.get("items", []) if i.get("name") == "STALE_HOURS"), {}) if s_ == 200 else {}
it0 = stale_saved(); was = it0.get("saved")   # H3: the reset below used to wipe a value the user had saved for this setting, every night
tv = next(v for v in ("31", "32", "33") if v not in {str(it0.get(k)) for k in ("value", "env", "default")})   # differs from what is in force, or the save is a no-op
s, j = req("/api/settings", {"set": {"STALE_HOURS": tv}}); check("settings save", s == 200 and j.get("saved", {}).get("STALE_HOURS") == tv)
s, j = req("/api/settings", {"set": {"DEDUPE": "banana"}}); check("settings reject bad value", s == 400)
s, j = req("/api/settings", {"reset": ["STALE_HOURS"]}); check("settings reset", s == 200 and "STALE_HOURS" not in j.get("saved", {}))
if was is not None: req("/api/settings", {"set": {"STALE_HOURS": was}})
check("settings put back as they were", stale_saved().get("saved") == was, was)
# H3 (2026-12-16): every press below used to go to a real row - each night one real title was silenced and un-silenced, Plex was asked to rescan
# its folder, and 'Fix the audio delay' was pointed at a real file trusting its guard to refuse. Now each press names a row made here, closed from
# the start (it never shows on the page), for a small video made here in a temp folder that no Plex library covers. All of it goes again below.
tmpd = tempfile.mkdtemp(prefix="auditarr-selftest-"); tag = uuid.uuid4().hex[:12]; vid = os.path.join(tmpd, f"auditarr-selftest-{tag}.mkv")
fx_a, fx_m = f"selftest-{tag}-a", f"selftest-{tag}-m"; fx_label = f"Auditarr self-test file {tag}"; fx_ids = (fx_a, fx_m, fx_label, f"Auditarr self-test item {tag}")
ig = os.path.join(CONFIG, "ignore.txt"); ig_before = read_bytes(ig)
arr_app = next((f["app"] for f in F if f["check"] in ("MISSING_EPISODE", "MISSING_MOVIE", "MISSING_SCENE")), None) or next((f["app"] for f in F if f["app"] != "disk"), "sonarr")   # not MISSING_FILE: that one has a real file id
try:
    made, why = make_test_video(vid); check("the self-test can make its own test video (ffmpeg works)", made, why)
    now_ = time.time()
    c.executemany("INSERT INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", [
        (fx_a, "disk", 0, "AUDIO_OFFSET", "low", fx_label, vid, "audio delay 3.00s matches a picture cut at 3.00s - intentional (self-test file)", now_, now_, now_),
        (fx_m, arr_app, -1, "MISSING_EPISODE", "low", fx_ids[3], None, "self-test row, not a real episode", now_, now_, now_)])
    c.commit()   # #59: save this before the server writes through its own connection
    s, j = req("/api/ignore", {"id": fx_a}); check("ignore by id", s == 200 and j.get("silenced") == 1, (s, j))
    put_back_ignore(ig, ig_before, fx_a)
    s, j = req("/api/act", {"id": fx_a, "action": "plexrefresh"})   # a folder no Plex library covers: Plex is asked about its libraries, never to rescan
    check("plex refresh action", s == 200 and "plex" in j and not str(j.get("plex")).startswith("plex refresh:"), (s, j))
    if made:
        s, j = req("/api/act", {"id": fx_a, "action": "fixsync"}); check("fix-sync guard (intentional delay)", s == 409 and "intentional" in str(j.get("error")), (s, j))
        dest = str(j.get("dest") or "") if s == 200 else ""   # the guard failed: only the self-test's own file was rewritten; its old copy leaves the trash again
        if tag in os.path.basename(dest) and os.path.isfile(dest): os.remove(dest)
    s, j = req("/api/act", {"id": fx_m, "action": "regrab"}); check("regrab refused for a missing item", s == 400, (s, j))
    s, j = req("/api/act", {"id": fx_m, "action": "unqueue"}); check("Take off the queue refused on a row that is not a stuck download (F16)", s == 400, (s, j))
except Exception as e: check("the button checks could set up their own rows", False, repr(e))   # a locked database, say: still write the report
finally:   # everything the presses wrote is about rows and a file that are gone now; the server rebuilds its reports once the self-test ends
    left = []
    try:
        put_back_ignore(ig, ig_before, fx_a)
        c.execute("DELETE FROM finding WHERE id IN (?,?)", fx_ids[:2]); c.execute("DELETE FROM action WHERE target IN (?,?) OR label IN (?,?,?,?)", fx_ids[:2] + fx_ids)
        try: c.execute("DELETE FROM changed WHERE path LIKE ?", (tmpd + os.sep + "%",))   # only if the guard failed and the file was rewritten
        except sqlite3.OperationalError: pass
        c.commit()
        left += [f"finding {r[0]}" for r in c.execute("SELECT id FROM finding WHERE id IN (?,?)", fx_ids[:2])] + [f"action {r[0]}" for r in c.execute("SELECT kind FROM action WHERE target IN (?,?) OR label IN (?,?,?,?)", fx_ids[:2] + fx_ids)]
    except Exception as e: left.append(repr(e)[:100])
    shutil.rmtree(tmpd, ignore_errors=True)
    if tag.encode() in (read_bytes(ig) or b""): left.append("ignore.txt line")
    if os.path.exists(tmpd): left.append("temp folder")
    check("the self-test left nothing behind (its rows, its ignore line, its files)", not left, left)
s, j = req("/api/ignore", {"id": "nope"}); check("ignore unknown -> 404", s == 404)
s, j = req("/api/act", {"id": "nope", "action": "regrab"}); check("act unknown -> 404", s == 404)
s, j = req("/api/restore", {"dest": "/etc/passwd"}); check("restore outside trash -> 400", s == 400)
s, j = req("/api/whisper", {"show": "zzz-no-such-show"}); check("AI-subs tool rejects unknown show", s == 404)
s, j = req("/api/act", {"id": "nope", "action": "unqueue"}); check("Take off the queue on an unknown finding -> 404", s == 404)
s, j = req("/api/search_show", {"show": "zzz-no-such-show"}); check("search-all-missing rejects unknown title", s == 404)
s, j = req("/api/settings"); check("nightly AI-subtitle + accept-language gates exist", s == 200 and {"AUTO_WHISPER", "AUTO_ACCEPTLANG"} <= {i["name"] for i in j.get("items", [])}, str(j)[:80])
s, j = req("/api/plan"); check("tonight's plan endpoint", s == 200 and {"regrab", "ai_subtitles", "accept_language", "fix_headers", "verify", "gates"} <= set(j), str(j)[:100])
check("findings carry a plain-language name and sentence", all(f.get("plain") and f.get("name") for f in F[:50]), [f.get("check") for f in F[:50] if not (f.get("plain") and f.get("name"))][:5])
s, j = req("/api/act", {"id": "nope", "action": "whisper"}); check("AI-subtitles action on unknown finding -> 404", s == 404)
s, j = req("/api/setup"); check("setup status endpoint", s == 200 and {"services", "first_run_done", "roots"} <= set(j) and any(x_["kind"] == "sonarr" for x_ in j["services"]), str(j)[:100])
s, j = req("/api/test_connection", {"kind": "sonarr", "url": "http://127.0.0.1:9", "key": "x"})
if SANDBOX: check("connection test of a host that is not one of the playground's fakes is refused (the lock holds)", s == 403 and j.get("error"), (s, j))   # the public demo showed "TESTS FAILING" every hour: there this test can only meet the lock
else: check("connection test reports an unreachable service without crashing", s == 200 and j.get("ok") is False and j.get("error"), j)
s, j = req("/api/settings"); check("secrets are masked in the settings list", all(not i["value"] or i["value"].startswith("••••") for i in j.get("items", []) if i["kind"] == "secret"))
s, j = req("/api/hooks"); check("import-hook status endpoint", s == 200 and "hooks" in j, str(j)[:80])
s, j = req("/webhook/sonarr?token=wrong", {"eventType": "Test"}); check("webhook without a valid token is refused", s == 403)
s, j = req("/api/state"); check("library scores present in state", s == 200 and isinstance(j.get("scores"), dict), str(j.get("scores"))[:80])
s, j = req("/api/history"); check("history carries the score series", s == 200 and "scores_history" in j)
h = req("/health")[1]; check("health ok", isinstance(h, dict) and h.get("status") in ("ok", "running"), str(h)[:80])
# ---- write results ----
passed = sum(1 for r in results if r["ok"]); failed = [r for r in results if not r["ok"]]
out = dict(ts=datetime.datetime.now().isoformat(timespec="seconds"), passed=passed, total=len(results), failed=[dict(name=r["name"], info=r["info"]) for r in failed], duration_s=round(time.time() - t0))
os.makedirs(os.path.join(CONFIG, "reports"), exist_ok=True)
json.dump(out, open(os.path.join(CONFIG, "reports", "selftest.json"), "w"), indent=1)
with open(os.path.join(CONFIG, "reports", "selftest-history.jsonl"), "a") as fh: fh.write(json.dumps({k: out[k] for k in ("ts", "passed", "total", "duration_s")} | {"failed": [r["name"] for r in failed]}) + "\n")
print(f"selftest: {passed}/{len(results)} passed in {out['duration_s']}s" + (": FAILED " + "; ".join(r["name"] for r in failed) if failed else ""))
sys.exit(1 if failed else 0)
