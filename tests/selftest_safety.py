"""H3: the nightly self-test touches nothing real. Until 2026-12-16 it silenced a real title and un-silenced it again, asked Plex to rescan that
title's folder, pointed 'Fix the audio delay' at a real file trusting the guard to refuse, and wiped a value the user had saved for STALE_HOURS.
This runs the real self-test the way the nightly run does (audit.run_selftest) against a server on a temp library, then checks: every button press
named a row the self-test made itself, Plex was never asked to rescan, and the library files, rows, ignore.txt and saved settings are exactly as
before, with every real row still on the page. Needs ffmpeg and mkvmerge. Run: python tests/selftest_safety.py   Exit 1 on failure."""
import hashlib, json, os, shutil, sys, tempfile, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="auditarr-h3-"); CFG = os.path.join(TMP, "cfg"); LIB = os.path.join(TMP, "media"); SCRATCH = os.path.join(TMP, "tmp")
for d in (os.path.join(CFG, "reports"), os.path.join(LIB, "movies", "Film (2020)"), os.path.join(LIB, "tv", "Show", "Season 01"), SCRATCH): os.makedirs(d)
os.environ.update(CONFIG_DIR=CFG, REPORT_DIR=os.path.join(CFG, "reports"), TRASH_DIR=os.path.join(LIB, ".trash"), TMPDIR=SCRATCH, UPDATE_CHECK="0", NTFY_URL="",
                  RADARR_URL="http://127.0.0.1:9", RADARR_APIKEY="test", SONARR_URL="http://127.0.0.1:9", SONARR_APIKEY="test", PLEX_URL="http://127.0.0.1:9", PLEX_TOKEN="test")
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tests"))
import audit  # noqa: E402
import synthlib  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
if not (shutil.which("ffmpeg") and shutil.which("mkvmerge")): print("SKIP: needs ffmpeg and mkvmerge"); sys.exit(0)

# a small library: a movie with a low-priority finding (the kind the old self-test silenced and sent to Plex), an episode whose 3 s audio delay
# the row calls intentional but the picture has no cut there (a guard that is wrong on this install would rewrite it), and a missing movie
film = synthlib.make(os.path.join(LIB, "movies", "Film (2020)", "Film (2020).mkv"), seconds=6)
ep = synthlib.make(os.path.join(LIB, "tv", "Show", "Season 01", "Show - S01E01.mkv"), seconds=8, aoffset=3.0)
plex_calls = []   # Plex, faked in-process: one library that covers the whole media folder
def fake_plex_get(path, params=None, timeout=60):
    plex_calls.append((path, dict(params or {})))
    return {"MediaContainer": {"Directory": [{"key": "1", "type": "movie", "title": "Library", "Location": [{"path": LIB}]}]}} if path == "/library/sections" else {}
audit.plex_get = fake_plex_get
pressed = []   # every press the server receives: (kind, action, finding id)
real_act, real_ignore = audit.ui_act, audit.ui_ignore
def spy_act(conn_, body, actor): pressed.append(("act", body.get("action"), body.get("id"))); return real_act(conn_, body, actor)
def spy_ignore(conn_, body, actor): pressed.append(("ignore", None, body.get("id") or body.get("code"))); return real_ignore(conn_, body, actor)
audit.ui_act, audit.ui_ignore = spy_act, spy_ignore

conn = audit.db(); audit.load_settings(conn); old = time.time() - 3600
REAL = {"r-low": ("radarr", 7, "HI10P", "low", "Film (2020)", film, "10-bit H.264 (yuv420p10le)"),
        "r-delay": ("sonarr", 8, "AUDIO_OFFSET", "low", "Show S01E01", ep, "audio delay 3.00s matches a picture cut at 3.00s - intentional: the audio starts after a cold open"),
        "r-missing": ("radarr", -9, "MISSING_MOVIE", "medium", "Other Film (2021)", None, "monitored and released, no file")}
for id_, (app, fid, code, sev, label, path, detail) in REAL.items():
    conn.execute("INSERT INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at) VALUES(?,?,?,?,?,?,?,?,?,?,NULL)", (id_, app, fid, code, sev, label, path, detail, old, old))
conn.commit()
audit.ui_settings_post(conn, {"set": {"STALE_HOURS": "48"}}, "the user")   # a value the user saved in the page
IG = os.path.join(CFG, "ignore.txt"); open(IG, "w").write("HI10P: ^Some Other Show   # mine\nSUBS_OUT_OF_SYNC")   # hand-edited, no newline at the end
audit.refresh_reports(conn)
def rows(): return {r[0]: r[1:] for r in conn.execute("SELECT * FROM finding WHERE id LIKE 'r-%'")}
def sig(p): return (hashlib.sha256(open(p, "rb").read()).hexdigest(), os.stat(p).st_mtime_ns, os.stat(p).st_ino)
def listing(): return sorted(os.path.relpath(os.path.join(d, n), LIB) for d, _, ns in os.walk(LIB) for n in ns)
before = dict(rows=rows(), files={p: sig(p) for p in (film, ep)}, listing=listing(), ignore=open(IG, "rb").read(),
              kinds={r[0]: r[1] for r in conn.execute("SELECT kind, count(*) FROM action GROUP BY kind")})
check("set-up: the page lists the three real rows before the self-test", {f["id"] for f in audit.ui_state(conn)["findings"]} >= set(REAL), [f["id"] for f in audit.ui_state(conn)["findings"]])

from http.server import ThreadingHTTPServer  # noqa: E402
srv = ThreadingHTTPServer(("127.0.0.1", 0), audit.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start(); audit.HTTP_PORT = srv.server_address[1]
audit.run_selftest()   # what the nightly run starts right after the audit: the self-test, then the server rebuilds its reports
srv.shutdown()

try: st = json.load(open(os.path.join(CFG, "reports", "selftest.json")))
except Exception as e: st = {"error": repr(e)}
by = {r["name"]: r for r in st.get("failed", [])}
print("self-test:", st.get("passed"), "/", st.get("total"), "- failing here (no arrs or Plex in this test):", sorted(by))
check("the report keeps its shape: passed, total > 0, failed", isinstance(st.get("passed"), int) and st.get("total", 0) > 0 and isinstance(st.get("failed"), list), st)
for name in ("ignore by id", "plex refresh action", "fix-sync guard (intentional delay)", "regrab refused for a missing item", "Take off the queue refused on a row that is not a stuck download (F16)",
             "settings save", "settings reset", "settings put back as they were", "the self-test can make its own test video (ffmpeg works)", "the self-test left nothing behind (its rows, its ignore line, its files)"):
    check(f"self-test check did not fail: {name}", name not in by and st.get("total", 0) > 0, by.get(name))
mine = [p for p in pressed if p[2] not in ("nope",)]
check("every button press named a row the self-test made itself", mine and all(str(p[2]).startswith("selftest-") for p in mine), pressed)
check("no press ever named a real row", not [p for p in pressed if p[2] in REAL], [p for p in pressed if p[2] in REAL])
check("Plex was never asked to rescan anything", not [c for c in plex_calls if c[0].endswith("/refresh")], [c for c in plex_calls if c[0].endswith("/refresh")])
check("the library files are untouched (same bytes, same time, same file)", {p: sig(p) for p in (film, ep)} == before["files"])
check("nothing was added to or moved out of the library, and nothing went to the trash", listing() == before["listing"], sorted(set(listing()) ^ set(before["listing"])))
check("ignore.txt has exactly its old bytes", open(IG, "rb").read() == before["ignore"], open(IG, "rb").read()[-160:])
check("the real rows are exactly as before (none closed, none reopened, none changed)", rows() == before["rows"], {k: v for k, v in rows().items() if before["rows"].get(k) != v})
check("the value the user saved for STALE_HOURS is still saved", (audit.SETTINGS.get("STALE_HOURS"), json.loads(conn.execute("SELECT v FROM kv WHERE k='settings'").fetchone()[0]).get("STALE_HOURS")) == ("48", "48"), audit.SETTINGS)
page = audit.ui_state(conn); txt = json.dumps([page.get("findings"), page.get("actions"), page.get("ignore_rules")])   # (the Live tab's running log may name it, like the container log)
check("the page still lists every real row after the self-test", {f["id"] for f in page["findings"]} >= set(REAL), [f["id"] for f in page["findings"]])
check("nothing of the self-test's own rows is on the page (findings, Actions, ignore rules)", "selftest-" not in txt and "self-test file" not in txt, [a for a in page.get("actions", []) if "self-test" in json.dumps(a)][:2])
left = conn.execute("SELECT count(*) FROM finding WHERE id LIKE 'selftest-%'").fetchone()[0] + conn.execute("SELECT count(*) FROM action WHERE target LIKE 'selftest-%' OR label LIKE 'selftest-%' OR label LIKE 'Auditarr self-test%'").fetchone()[0]
check("no row of the self-test is left in the database", left == 0, left)
new_kinds = {k: n - before["kinds"].get(k, 0) for k, n in conn.execute("SELECT kind, count(*) FROM action GROUP BY kind") if n != before["kinds"].get(k, 0)}
check("the only Actions it leaves are the setting it changed and put back", set(new_kinds) <= {"settings"}, new_kinds)
check("its temp folder is gone", not [n for n in os.listdir(SCRATCH) if n.startswith("auditarr-selftest-")], os.listdir(SCRATCH))
conn.close(); shutil.rmtree(TMP, ignore_errors=True)
bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
