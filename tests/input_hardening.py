"""QA round 4, M1-M3 and M7: what the page's own API does with input it did not expect.
M1  a JSON body that is not an object (a list, a number, null) is a 400 with a plain sentence on every change endpoint.
M2  a field of the wrong kind inside an object is a 400 with a plain sentence. Never a 500, never a Python error in the answer.
M3  a press that needs Sonarr/Radarr/Bazarr while that app does not answer is a 503 "<App> did not answer; try again when it is back",
    with no traceback in the log.
M7  number settings have a lowest and highest value: outside them, or nan/inf, is a 400 "must be between X and Y"; a bad value that is
    already saved is replaced by a usable one when it is read (one plain log line), so the nightly audit still runs.
The real request handler on a local port, against the fake stack (tests/mock_stack.py). Made-up titles only.
Run: python tests/input_hardening.py   Exit 1 on failure."""
import contextlib, io, json, os, re, shutil, sys, tempfile, threading, urllib.error, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-input-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", PLEX_TOKEN="",
                                                                  TRASH_DIR=os.path.join(T, "trash"))
import mock_stack  # noqa: E402
iso = mock_stack.iso; W = mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies")); W["movies"][0]["inCinemas"] = iso(500)
for f_ in W["files"] + W["mfiles"]:
    os.makedirs(os.path.dirname(f_["path"]), exist_ok=True); open(f_["path"], "wb").write(b"stand-in " * 64); f_["size"] = os.path.getsize(f_["path"])
srv = mock_stack.start(W); M = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ.update(SONARR_URL=f"{M}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{M}/radarr", RADARR_APIKEY="test", BAZARR_URL=f"{M}/bazarr", BAZARR_APIKEY="test", PLEX_CHECK="off", PLEX_REFRESH="off",
                  PAPERCLIP="off", ARR_RESCAN="off", DEDUPE="off", REMEDIATE="off", SUBTAG="off", AUTO_FIXHEADER="off", AUTO_VERIFY="off", AUTO_WHISPER="off", AUTO_ACCEPTLANG="off", AUTO_SUBSYNC="off",
                  AUTO_AUDIO_LANG="off", TRACK_PREFS="off", WATCH_STATS="off", HARDSUB_CHECK="off", WATCH_PRIORITY="off", MISSING_MIN_DAYS="7", STUCK_DOWNLOAD_DAYS="0", STUCK_IMPORT_HOURS="0",
                  INDEXER_CHECK="off", ORPHAN_SCAN="off", JOBS="off", NTFY_URL="")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
audit.run_selftest = lambda: None; audit.ffprobe = lambda p: (False, {"error": "a stand-in, not a video"})
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:700]}]"))
audit.run_once()
web = audit.ThreadingHTTPServer(("127.0.0.1", 0), audit.Handler); threading.Thread(target=web.serve_forever, daemon=True).start(); U = f"http://127.0.0.1:{web.server_address[1]}"
def post(path, body=None, raw=None):
    req = urllib.request.Request(U + path, data=raw if raw is not None else json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"{}")
        except ValueError: return e.code, {}
PYTHON = re.compile(r"[A-Za-z]+(Error|Exception|Disconnected)\(|Traceback|object has no attribute|<class |unhashable|NoneType|not iterable|invalid literal")
def plain(ans): return isinstance(ans, dict) and isinstance(ans.get("error"), str) and len(ans["error"]) > 8 and not PYTHON.search(json.dumps(ans))
def db_rows(sql, *a):
    c_ = audit.db()
    try: return c_.execute(sql, a).fetchall()
    finally: c_.close()
missing = db_rows("SELECT id, app FROM finding WHERE resolved_at IS NULL AND check_code='MISSING_EPISODE'")
check("the fake library gives one open 'Episode missing' row to press on", len(missing) == 1, missing)
row = missing[0][0] if missing else "none"

# ---- M1: a body that is not an object
ENDPOINTS = ("/api/act", "/api/act_bulk", "/api/ignore", "/api/restore", "/api/purge", "/api/settings", "/api/orphan_skip", "/api/whisper", "/api/subsync", "/api/retry_job", "/api/search_show",
             "/api/hook_setup", "/api/test_connection", "/api/archive", "/api/whisper_progress", "/api/local_login", "/api/setpassword", "/api/nope")
bad = []
for ep_ in ENDPOINTS:
    for raw in (b"[]", b"null", b"5", b'"str"', b"true", b"[1,2,3]"):
        code, ans = post(ep_, raw=raw)
        if code != 400 or not plain(ans): bad.append((ep_, raw, code, ans))
check(f"M1: a list, a number, null, text or true as the whole body is a 400 with a plain sentence on all {len(ENDPOINTS)} change endpoints", not bad, bad[:4])
code, ans = post("/api/act", raw=b"[]")
check("M1: the sentence says what to send and what arrived", code == 400 and ans.get("error") == 'Send one JSON object, for example {"id": "..."}. This was a list.', (code, ans))

# ---- M2: a field of the wrong kind
CASES = [("/api/act", {"id": ["a"], "action": "search"}), ("/api/act", {"id": row, "action": ["search"]}), ("/api/act", {"id": row, "action": {"a": 1}}), ("/api/act", {"id": row, "action": "fixtag", "lang": 5}),
         ("/api/act", {"id": row, "action": "acceptlang", "lang": ["jpn"]}), ("/api/act", {"id": row, "action": "fixtag", "lang": {"a": 1}}),
         ("/api/act_bulk", {"ids": 5}), ("/api/act_bulk", {"ids": True}), ("/api/act_bulk", {"ids": [["x"]], "action": "search"}), ("/api/act_bulk", {"ids": [{"a": 1}], "action": "search"}),
         ("/api/ignore", {"id": ["x"]}), ("/api/ignore", {"code": 5}), ("/api/ignore", {"code": "AV1", "show": 5}),
         ("/api/restore", {"dest": 5}), ("/api/restore", {"dest": ["x"]}), ("/api/restore", {"dest": {"a": 1}}), ("/api/restore", {"dest": True}), ("/api/restore", {"dest": "\x00"}),
         ("/api/purge", {"kind": ["all"]}), ("/api/purge", {"kind": {"a": 1}}),
         ("/api/settings", {"set": 5}), ("/api/settings", {"set": ["MISSING_MIN_DAYS"]}), ("/api/settings", {"reset": 5}), ("/api/settings", {"reset": [["x"]]}), ("/api/settings", {"set": {"MISSING_MIN_DAYS": [1]}}),
         ("/api/whisper", {"show": 5}), ("/api/whisper", {"movie": 5}), ("/api/subsync", {"show": 5}), ("/api/subsync", {"movie": 5}),
         ("/api/whisper", {"show": "Alpha", "season": "abc"}), ("/api/whisper", {"show": "Alpha", "season": [1]}), ("/api/subsync", {"show": "Alpha", "season": "abc"}), ("/api/subsync", {"show": "Alpha", "season": {"a": 1}}),
         ("/api/retry_job", {"id": "abc"}), ("/api/retry_job", {"id": [1]}), ("/api/retry_job", {"id": {"a": 1}}), ("/api/retry_job", {"id": 99999999999999999999}),
         ("/api/search_show", {"show": 5}), ("/api/test_connection", {"kind": "sonarr", "url": 5}), ("/api/test_connection", {"kind": "sonarr", "url": ["x"]}), ("/api/test_connection", {"kind": "sonarr", "url": {"a": 1}}),
         ("/api/archive", {"id": 5}), ("/api/archive", {"id": "x"}), ("/api/archive", {"id": "a|b"}), ("/api/archive", {"id": "sonarr|1|1|1"}), ("/api/archive", {"id": "sonarr|abc|1"}), ("/api/archive", {"id": "sonarr|1|x"}),
         ("/api/archive", {"id": "sonarr|1|"}), ("/api/whisper_progress", {"lines": 5})]
bad = []
for ep_, body in CASES:
    code, ans = post(ep_, body)
    if code != 400 or not plain(ans): bad.append((ep_, body, code, ans))
check(f"M2: {len(CASES)} bodies with a field of the wrong kind are each a 400 with a plain sentence", not bad, bad[:4])
code, ans = post("/api/act", {"id": ["a"], "action": "search"})
check("M2: the sentence names the field and what it must be", ans.get("error") == '"id" must be text.', ans)
code, ans = post("/api/retry_job", {"id": "abc"})
check("M2: ...a number field says a whole number", ans.get("error") == '"id" must be a whole number.', ans)
calls0 = len(srv.calls); code, ans = post("/api/archive", {"id": "sonarr|1|"})
check("M2: a series sent to the archive without a season is refused before anything is sent to Sonarr", code == 400 and "season" in ans.get("error", "") and len(srv.calls) == calls0, (code, ans, srv.calls[calls0:]))
bad = []
for url_, key_ in (("not a url", "k"), ("http://[::1", "k"), (f"{M}/sonarr", "k\nX-Other: 1"), (f"{M}/sonarr", ["k"])):
    code, ans = post("/api/test_connection", {"kind": "sonarr", "url": url_, "key": key_})
    if code >= 500 or PYTHON.search(json.dumps(ans)) or ans.get("ok"): bad.append((url_, key_, code, ans))
check("M2: the connection test never shows a Python error as its advice (an address that is not one, a key with a line break)", not bad, bad[:3])
code, ans = post("/api/test_connection", {"kind": "sonarr", "url": f"{M}/sonarr", "key": "test"})
check("...and a good address and key still test fine", code == 200 and ans.get("ok") is True, (code, ans))
code, ans = post("/api/act_bulk", {"ids": [row], "action": "search"})
check("...and the page's own shapes still work: a group search on the missing row", code == 200 and ans.get("done") == 1, (code, ans))
code, ans = post("/api/whisper_progress", {"container": "gpu", "lines": ["one", "two"]})
check("...and the AI-subtitle progress lines", code == 200 and ans.get("ok") is True, (code, ans))

# ---- M3: the app a press needs does not answer
err = io.StringIO(); out = io.StringIO()
with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
    W["down"] = ["sonarr"]
    a1 = post("/api/act", {"id": row, "action": "search"}); a2 = post("/api/search_show", {"show": "Alpha"}); a3 = post("/api/archive", {"id": "sonarr|1|1"}); a4 = post("/api/subsync", {"show": "Alpha"})
    a5 = post("/api/act_bulk", {"ids": [row], "action": "search"})
    W["down"] = ["radarr"]; a6 = post("/api/archive", {"id": "radarr|1|"}); a7 = post("/api/subsync", {"movie": "Beta"})
    W["down"] = ["bazarr"]; a8 = post("/api/whisper", {"show": "Alpha"})
    W["down"] = []
SAY = "{} did not answer; try again when it is back"
check("M3: 'Search now' while Sonarr does not answer is a 503 that says so", a1 == (503, {"error": SAY.format("Sonarr")}), a1)
check("M3: the same for a whole-show search, the archive and a timing check of a show", all(a == (503, {"error": SAY.format("Sonarr")}) for a in (a2, a3, a4)), (a2, a3, a4))
check("M3: a group press while Sonarr is away does not answer 500 either", a5[0] in (200, 503) and not PYTHON.search(json.dumps(a5[1])), a5)
check("M3: Radarr is named when Radarr is the one that is away", a6 == (503, {"error": SAY.format("Radarr")}) and a7 == (503, {"error": SAY.format("Radarr")}), (a6, a7))
check("M3: Bazarr is named when Bazarr is the one that is away", a8 == (503, {"error": SAY.format("Bazarr")}), a8)
check("M3: no traceback in the log for any of them, one plain line each", "Traceback" not in err.getvalue() + out.getvalue() and "Sonarr did not answer" in err.getvalue() + out.getvalue(), (err.getvalue() + out.getvalue())[-600:])
code, ans = post("/api/act", {"id": row, "action": "search"})
check("M3: when Sonarr is back the same press works", code == 200, (code, ans))

# ---- M7: number settings have a lowest and a highest value
def save(name, value): return post("/api/settings", {"set": {name: value}})
bad = []
for name, value, want in (("TRASH_DAYS", "100000000", "TRASH_DAYS: must be between 0 and 3650"), ("TRASH_DAYS", "9" * 30, "TRASH_DAYS: must be between 0 and 3650"), ("TRASH_DAYS", "9" * 5000, "TRASH_DAYS: must be between 0 and 3650"),
                          ("TRASH_DAYS", "-1", "TRASH_DAYS: must be between 0 and 3650"), ("TRASH_DAYS", "abc", "TRASH_DAYS: must be a whole number"), ("TRASH_DAYS", "3.5", "TRASH_DAYS: must be a whole number"),
                          ("STUCK_DOWNLOAD_DAYS", "nan", "STUCK_DOWNLOAD_DAYS: must be between 0 and 3650"), ("STUCK_DOWNLOAD_DAYS", "inf", "STUCK_DOWNLOAD_DAYS: must be between 0 and 3650"),
                          ("STUCK_DOWNLOAD_DAYS", "-inf", "STUCK_DOWNLOAD_DAYS: must be between 0 and 3650"), ("STUCK_DOWNLOAD_DAYS", "1e999", "STUCK_DOWNLOAD_DAYS: must be between 0 and 3650"),
                          ("STUCK_DOWNLOAD_DAYS", "-1", "STUCK_DOWNLOAD_DAYS: must be between 0 and 3650"), ("STUCK_IMPORT_HOURS", "-0.5", "STUCK_IMPORT_HOURS: must be between 0 and 87600"),
                          ("STUCK_IMPORT_HOURS", "soon", "STUCK_IMPORT_HOURS: must be a number"), ("STALE_HOURS", "0", "STALE_HOURS: must be between 1 and 87600"), ("AUTO_VERIFY_MAX", "100001", "AUTO_VERIFY_MAX: must be between 0 and 100000"),
                          ("WATCH_PRIORITY_MINUTES", "10081", "WATCH_PRIORITY_MINUTES: must be between 0 and 10080"), ("MISSING_MIN_DAYS", -5, "MISSING_MIN_DAYS: must be between 0 and 3650")):
    code, ans = save(name, value)
    if code != 400 or ans.get("error") != want: bad.append((name, str(value)[:30], code, ans))
check("M7: a number setting outside its range, or nan/inf, is refused with 'must be between X and Y'", not bad, bad[:4])
check("M7: nothing of that was saved", audit.SETTINGS == {} and not db_rows("SELECT 1 FROM kv WHERE k='settings' AND v != '{}'"), (audit.SETTINGS, db_rows("SELECT v FROM kv WHERE k='settings'")))
ok_ = [save("TRASH_DAYS", "3650"), save("TRASH_DAYS", "0"), save("STUCK_DOWNLOAD_DAYS", "2.5"), save("STUCK_DOWNLOAD_DAYS", 0), save("TRASH_DAYS", "007"), save("AUTO_VERIFY_MAX", 12)]
check("M7: both ends of the range and ordinary values are saved (007 as 7)", all(c == 200 for c, _ in ok_) and audit.SETTINGS.get("TRASH_DAYS") == "7" and audit.TRASH_DAYS == 7 and audit.AUTO_VERIFY_MAX == 12, (ok_, audit.SETTINGS))
# a bad value that is already in the database (saved by an older build): the night still runs
c = audit.db(); c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('settings', ?)", (json.dumps({"TRASH_DAYS": "100000000", "TRASH_DAYS_ARCHIVE": "9" * 30, "STUCK_DOWNLOAD_DAYS": "nan", "STUCK_IMPORT_HOURS": "-1", "REGRAB_WAIT_DAYS": "inf", "MISSING_MIN_DAYS": "many"}),)); c.commit(); c.close()
runs0 = len(db_rows("SELECT 1 FROM run WHERE finished IS NOT NULL")); out = io.StringIO(); err = io.StringIO(); failed = None
with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
    try: audit.run_once(); audit.run_once()
    except Exception as e: failed = repr(e)
said = (out.getvalue() + err.getvalue()).splitlines()
check("M7: with such values already saved, the nightly audit still runs to its end (twice)", failed is None and len(db_rows("SELECT 1 FROM run WHERE finished IS NOT NULL")) == runs0 + 2, (failed, said[-3:]))
check("M7: each is used as the nearest end of its range, or - when it is no number - as the container's own value (here 0 and 7)", (audit.TRASH_DAYS, audit.TRASH_DAYS_ARCHIVE, audit.setting("STUCK_DOWNLOAD_DAYS"), audit.setting("STUCK_IMPORT_HOURS"), audit.REGRAB_WAIT_DAYS, audit.setting("MISSING_MIN_DAYS"))
      == (3650, 3650, "0", "0", 3650.0, "7"), (audit.TRASH_DAYS, audit.TRASH_DAYS_ARCHIVE, audit.setting("STUCK_DOWNLOAD_DAYS"), audit.setting("STUCK_IMPORT_HOURS"), audit.REGRAB_WAIT_DAYS, audit.setting("MISSING_MIN_DAYS")))
lines = [l for l in said if "setting TRASH_DAYS:" in l]
check("M7: the log says so once per setting, in one plain line", len(lines) == 1 and lines[0].endswith("setting TRASH_DAYS: the saved value '100000000' cannot be used (it must be between 0 and 3650) - using 3650 until it is changed in Settings")
      and len([l for l in said if "setting STUCK_DOWNLOAD_DAYS:" in l]) == 1 and "Traceback" not in "".join(said), lines or said[:5])
code, ans = post("/api/settings", {"reset": "all"})
check("M7: 'reset all' clears them", code == 200 and audit.SETTINGS == {} and audit.TRASH_DAYS == 14, (code, ans))

web.shutdown(); srv.shutdown(); shutil.rmtree(T, ignore_errors=True)
bad = results.count(False); print(f"\n{len(results) - bad}/{len(results)} passed"); sys.exit(1 if bad else 0)
