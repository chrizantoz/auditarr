"""End-to-end: the real audit.py daemon against a fake Sonarr/Radarr/Bazarr (mock_stack.py) and synthetic media under /data.
Proves the whole chain: listing -> probing -> findings -> API actions move real files -> Undo brings them back -> arr commands go out,
then hands the live page to the real-browser bot (uibot/browser_bot.js) which clicks the real buttons.
Needs: a writable /data (CI: sudo mkdir -p /data && sudo chown $USER /data), ffmpeg, node + playwright in uibot/.  Exit 1 on failure."""
import re, json, os, shutil, subprocess, sys, time, tempfile, urllib.request, urllib.error, socket

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synthlib import make  # noqa: E402
import mock_stack  # noqa: E402

DATA = os.environ.get("E2E_DATA", "/data")
if not (os.path.isdir(DATA) and os.access(DATA, os.W_OK)): print(f"need a writable {DATA} (sudo mkdir -p {DATA} && sudo chown $USER {DATA})"); sys.exit(2)
TV, MOVIES, TRASH = os.path.join(DATA, "tv"), os.path.join(DATA, "movies"), os.path.join(DATA, ".e2e-trash")
for d in (TV, MOVIES, TRASH): shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
CFG = tempfile.mkdtemp(prefix="auditarr-e2e-"); os.makedirs(os.path.join(CFG, "reports"))
results = []
def check(name, cond, info=""): results.append((name, bool(cond), str(info)[:200])); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{info}]"))
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

# ---- world: media files that match the mock's records
W = mock_stack.default_world(TV, MOVIES)
make(W["files"][0]["path"], alang="eng")                      # S01E01 clean
make(W["files"][1]["path"], alang="fre")                      # S01E02 French on an English show -> WRONG_LANGUAGE high
make(W["files"][2]["path"], alang="jpn")                      # S01E03 Japanese, no subs, Bazarr wanted -> NO_SUBS medium
make(W["mfiles"][0]["path"], audio=False)                     # movie with no audio -> NO_AUDIO critical
os.utime(W["mfiles"][0]["path"], (time.time() - 2 * 86400, time.time() - 2 * 86400))   # old enough for the not-in-Plex rule (PLEX_MIN_AGE_HOURS)
season = os.path.dirname(W["files"][0]["path"]); dup = os.path.join(season, "Alpha.Show.S01E01.other-group.mkv"); shutil.copy(W["files"][0]["path"], dup)   # DUPLICATE_VIDEO
dup2 = os.path.join(season, "Alpha.Show.S01E01.third-group.mkv"); shutil.copy(W["files"][0]["path"], dup2)   # Q37: a second duplicate, so the phone persona and the desktop run each have one to move and put back
orphan = os.path.join(TV, "Random.Home.Video.mkv"); shutil.copy(W["files"][0]["path"], orphan)                                                           # ORPHAN_FILE
for f in W["files"] + W["mfiles"]: f["size"] = os.path.getsize(f["path"])
W["plex_missing"] = [W["mfiles"][0]["id"]]   # Plex has not indexed the movie -> PLEX_MISSING
mock_stack.prowlarr_world(W)   # #134: a fake Prowlarr: one indexer backed off, one whose last searches failed, and the one Sonarr warns about too
mock_stack.stuck_world(W)   # F16: Radarr holds a finished download it cannot import (4 days); Sonarr says an indexer keeps failing
mock = mock_stack.start(W); MP = mock.server_address[1]; MURL = f"http://127.0.0.1:{MP}"

# ---- upgrade test (Q13): start on the newest sample database from a previous release; it must migrate and keep its history
import glob
samples = sorted(glob.glob(os.path.join(ROOT, "tests", "db-samples", "*.db")))
if samples: shutil.copy(samples[-1], os.path.join(CFG, "state.db")); print("seeded with", os.path.basename(samples[-1]))
# ---- the real daemon
PORT = free_port()
env = dict(os.environ, CONFIG_DIR=CFG, REPORT_DIR=os.path.join(CFG, "reports"), ARR_CONFIG_DIR=os.path.join(CFG, "no-arr-dir"), HTTP_PORT=str(PORT), HOST_IP="127.0.0.1", TZ="UTC",
           RUN_AT="23:59", RUN_ON_START="1", SONARR_URL=f"{MURL}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{MURL}/radarr", RADARR_APIKEY="test", WHISPARR_APIKEY="",
           BAZARR_URL=f"{MURL}/bazarr", BAZARR_APIKEY="test", PROWLARR_URL=f"{MURL}/prowlarr", PROWLARR_APIKEY="test", PLEX_URL=f"{MURL}/plex", PLEX_TOKEN="test", PLEX_CHECK="on", PLEX_REFRESH="on", PLEX_PATH_MAP=f"{CFG}={CFG}", PAPERCLIP="off", NTFY_URL="", TRASH_DIR=TRASH,
           DEDUPE="off", REMEDIATE="off", SUBTAG="off", AUTO_FIXHEADER="off", AUTO_VERIFY="off", AUTO_WHISPER="off", AUTO_ACCEPTLANG="off", TRACK_PREFS="off", ARR_RESCAN="on",
           MISSING_MIN_DAYS="3", SUBGEN_URLS=f"{MURL}/whisper", DOCKER_API="", PROBE_WORKERS="2", TAUTULLI_INI=os.path.join(CFG, "none.ini"), DISCOVER_EXTRA=f"{MURL}/sonarr,{MURL}/radarr,{MURL}/bazarr")
log = open(os.path.join(CFG, "daemon.log"), "w")
daemon = subprocess.Popen([sys.executable, os.path.join(ROOT, "audit.py"), "--daemon"], env=env, stdout=log, stderr=subprocess.STDOUT)
BASE = f"http://127.0.0.1:{PORT}"
def api(path, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method or ("POST" if data else "GET"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as x: raw = x.read(); return x.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"{}")
        except Exception: return e.code, {}
def tail(n=25):
    log.flush()
    try: return "".join(open(os.path.join(CFG, "daemon.log")).read().splitlines(True)[-n:])
    except Exception: return ""
def finish(code):
    daemon.terminate()
    try: daemon.wait(10)
    except Exception: daemon.kill()
    mock.shutdown(); failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed   (config {CFG}, daemon log {CFG}/daemon.log)")
    if failed: print("--- daemon log tail ---\n" + tail(40))
    for d in (TV, MOVIES, TRASH): shutil.rmtree(d, ignore_errors=True)
    sys.exit(code if code else (1 if failed else 0))

# wait for the first run
t0 = time.time(); up = False
while time.time() - t0 < 60:
    try: api("/health"); up = True; break
    except Exception: time.sleep(1)
check("daemon answers /health", up, tail(5))
if not up: finish(1)
phase = None
while time.time() - t0 < 300:
    s, st = api("/api/state"); phase = (st.get("progress") or {}).get("phase")
    if phase == "done": break
    if phase == "failed": break
    time.sleep(2)
check("first audit run finished", phase == "done", f"phase={phase}\n{tail(15)}")
if samples:
    s, hj = api("/api/history"); check("upgrade: a database from the previous release migrates and keeps its run history", s == 200 and len(hj.get("runs", [])) >= 3, len(hj.get("runs", [])))
s, st = api("/api/state"); F = st.get("findings", []); H = st.get("health", {})
byt = {}
for f in F: byt.setdefault(f["check"], []).append(f)
print("findings:", {k: len(v) for k, v in byt.items()})
check("both arrs and Bazarr were reachable (no degraded services)", not H.get("degraded"), H.get("degraded"))
check("French episode -> WRONG_LANGUAGE high", any("S01E02" in f["title"] and f["severity"] == "high" for f in byt.get("WRONG_LANGUAGE", [])), [(f["title"], f["severity"]) for f in byt.get("WRONG_LANGUAGE", [])])
check("Japanese episode Bazarr is hunting -> NO_SUBS medium", any("S01E03" in f["title"] and f["severity"] == "medium" for f in byt.get("NO_SUBS", [])), [(f["title"], f["severity"]) for f in byt.get("NO_SUBS", [])])
check("movie without audio -> NO_AUDIO critical", any(f["severity"] == "critical" for f in byt.get("NO_AUDIO", [])), byt.get("NO_AUDIO"))
check("missing aired episode -> MISSING_EPISODE", any("S01E04" in f["title"] for f in byt.get("MISSING_EPISODE", [])), [f["title"] for f in byt.get("MISSING_EPISODE", [])])
check("second file for S01E01 -> DUPLICATE_VIDEO", any(os.path.basename(dup) in (f["path"] or "") for f in byt.get("DUPLICATE_VIDEO", [])), byt.get("DUPLICATE_VIDEO"))
check("stray video in the root -> ORPHAN_FILE", any(os.path.basename(orphan) in (f["path"] or "") for f in byt.get("ORPHAN_FILE", [])), byt.get("ORPHAN_FILE"))
check("every finding has a plain sentence and a name", all(f.get("plain") and f.get("name") for f in F))
check("Plex: the movie Plex never indexed is reported as not in Plex", any("Beta Movie" in f["title"] for f in byt.get("PLEX_MISSING", [])), [f["title"] for f in byt.get("PLEX_MISSING", [])])
check("Plex: the episode after the one on someone's Home is flagged next up", any(f.get("upcoming") and "S01E03" in f["title"] for f in F), [f["title"] for f in F if f.get("upcoming")])
W["plex_sessions"] = [dict(app="sonarr", id=101, user="nyx")]   # someone starts watching S01E01 right now
s_wp, j_wp = api("/api/watch_priority", {}); check("watch priority: a Bazarr search is pushed for the no-subtitle episode of the show being watched", s_wp == 200 and j_wp.get("searches", 0) >= 1, (s_wp, j_wp))
time.sleep(2); s_h, hist_ = api("/api/history"); s_st, st_wp = api("/api/state")
check("watch priority: the row is marked watching now", any(f.get("watching") and "S01E03" in f["title"] for f in st_wp.get("findings", [])), [f["title"] for f in st_wp.get("findings", []) if f.get("watching")])
check("watch priority: the push is recorded as an action", any(a.get("kind") == "watch-priority" for a in st_wp.get("actions", [])), [a.get("kind") for a in st_wp.get("actions", [])][:8])
W["plex_sessions"] = []
check("clean episode has no findings", not any("S01E01" in f["title"] and f["app"] == "sonarr" for f in F), [f["check"] for f in F if "S01E01" in f["title"] and f["app"] == "sonarr"])
# ---- F16 stuck downloads (#20): the blocked import becomes a row; 'Take off the queue' drops it from Radarr's queue and never from the client
stk = next((f for f in byt.get("IMPORT_STUCK", []) if f["title"] == "Gamma Movie (2022)"), None)
check("F16: Radarr's finished-but-not-imported download is a 'Download not imported' row, high, in plain words", stk and stk["severity"] == "high" and "stays in your download client" in stk["plain"], stk)
check("F16: …linked to Radarr's queue page", stk and (stk.get("arr") or "").endswith("/radarr/activity/queue"), stk and stk.get("arr"))
check("F16: …and it is in Needs you", stk and any(n.get("id") == stk["id"] for n in (st.get("today") or {}).get("needs", [])), [(n.get("check"), n.get("title")) for n in (st.get("today") or {}).get("needs", [])][:8])
ixr = next((f for f in byt.get("INDEXER_DOWN", []) if f["app"] == "sonarr"), None)
check("F16: Sonarr's failing indexer is an 'Indexer not working' row with no fix button behind it", ixr and "Prowlarr" in ixr["plain"] and (ixr.get("arr") or "").endswith("/settings/indexers"), ixr)
ixp = {f["title"]: f for f in byt.get("INDEXER_DOWN", []) if f["app"] == "prowlarr"}
check("#134: Prowlarr's backed-off indexer and the one whose last searches failed are 'Indexer not working' rows, app Prowlarr, in plain words, linked to Prowlarr",
      sorted(ixp) == ["Backed Off Indexer", "Gap Indexer"] and all("Prowlarr says" in f["plain"] and f.get("arr") == f"{MURL}/prowlarr" and f["name"] == "Indexer not working" for f in ixp.values()), [(f["app"], f["title"]) for f in byt.get("INDEXER_DOWN", [])])
check("#134: the indexer Sonarr and Prowlarr both report is one row, not two", sum("Test Indexer" in f["title"] + f["detail"] for f in byt.get("INDEXER_DOWN", [])) == 1, [(f["app"], f["title"]) for f in byt.get("INDEXER_DOWN", [])])
check("#134: Prowlarr was only read", not [c for c in mock.calls if c["app"] == "prowlarr"], [c for c in mock.calls if c["app"] == "prowlarr"])
if stk:
    mock.calls.clear(); s, j = api("/api/act", {"id": stk["id"], "action": "unqueue"})
    dels = [c for c in mock.calls if c["method"] == "DELETE"]
    check("F16: Take off the queue: one DELETE of that queue entry with removeFromClient=false and blocklist=false, nothing else sent",
          s == 200 and len(mock.calls) == 1 and dels and dels[0]["path"] == "/api/v3/queue/5001" and dels[0]["query"].get("removeFromClient") == ["false"] and dels[0]["query"].get("blocklist") == ["false"], (s, j, mock.calls))
    s, st_q = api("/api/state")
    check("F16: the row closes, Radarr no longer lists the download, and Actions says it was left in the client", not any(f["id"] == stk["id"] for f in st_q.get("findings", [])) and not W["queue"]["radarr"]
          and any(a.get("kind") == "unqueue" and "left untouched" in (a.get("result") or "") for a in st_q.get("actions", [])), [a for a in st_q.get("actions", []) if a.get("kind") == "unqueue"])

# ---- actions move real files, Undo brings them back
dupf = next((f for f in byt.get("DUPLICATE_VIDEO", []) if os.path.basename(dup) in (f["path"] or "")), None)
if dupf:
    s, j = api("/api/act", {"id": dupf["id"], "action": "quarantine"})
    check("Move to trash: file leaves the folder and lands in the trash", s == 200 and not os.path.exists(dup) and j.get("dest") and os.path.exists(j["dest"]), (s, j))
    s2, tr = api("/api/trash"); check("Trash tab lists it with the reason", any(os.path.basename(dup) == t["name"] for t in tr.get("items", [])), [t["name"] for t in tr.get("items", [])])
    s3, rj = api("/api/restore", {"dest": j.get("dest", "")}); check("Undo / Put back: file is back where it was", s3 == 200 and os.path.exists(dup), (s3, rj))
fr = next((f for f in byt.get("WRONG_LANGUAGE", []) if "S01E02" in f["title"]), None)
if fr:
    mock.calls.clear(); s, j = api("/api/act", {"id": fr["id"], "action": "regrab"})
    cmds = [c["body"].get("name") for c in mock.calls if c["path"] == "/api/v3/command"]
    check("Download a better copy: file to trash + RescanSeries + EpisodeSearch sent to Sonarr", s == 200 and not os.path.exists(W["files"][1]["path"]) and "RescanSeries" in cmds and "EpisodeSearch" in cmds, (s, cmds, j.get("error")))
    s, st = api("/api/state"); check("re-grab is tracked as pending", any(r["status"] == "pending" and "S01E02" in r["label"] for r in st.get("regrabs", [])), [(r["label"], r["status"]) for r in st.get("regrabs", [])])
    s, rj = api("/api/restore", {"dest": j.get("dest", "")}); check("restoring the re-grabbed file works", s == 200 and os.path.exists(W["files"][1]["path"]), (s, rj))
# ---- import hook + F14 (moved ahead of the AI-subtitle button so the one-try-a-week guard does not hide the follow-up)
mock.calls.clear(); s, j = api("/api/hook_setup", {"app": "sonarr"})
hooks_posted = [c for c in mock.calls if c["path"] == "/api/v3/notification" and c["method"] == "POST"]
check("import hook: Auditarr registers its webhook in Sonarr", s == 200 and hooks_posted and "/webhook/sonarr" in json.dumps(hooks_posted[0]["body"]), (s, j))
s, j = api("/api/hooks"); check("hook status lists Sonarr as connected with the right address", s == 200 and any(h["app"] == "sonarr" and h.get("connected") and h.get("url_ok") for h in j.get("hooks", [])), j)
tok = json.dumps(hooks_posted[0]["body"]).split("token=")[1].split('"')[0] if hooks_posted else ""
s, j = api("/webhook/sonarr?token=nope", {"eventType": "Test"}); check("webhook rejects a wrong token", s == 403, s)
s, j = api(f"/webhook/sonarr?token={tok}", {"eventType": "Test"}); check("webhook answers Sonarr's Test, naming itself (the Setup check looks for that)", s == 200 and j.get("ok") and j.get("hook") == "auditarr", j)
# 2026-12-16: the hook address led to a sign-in page in front of Auditarr; Setup said "connected" for 17 days while no import message arrived.
# Setup must check the address for real: only Auditarr's own answer counts, never a redirect, a login page or another app.
s, j = api("/api/hooks"); check("hook address: the automatic one (HOST_IP and the port) really reaches Auditarr", s == 200 and (j.get("address") or {}).get("ok") is True and j["address"]["source"] == "HOST_IP", j.get("address"))
for kind, why in (("redirect", "leads to a sign-in page"), ("page", "answers with a web page"), ("other", "Something other than Auditarr answers")):
    s0, _ = api("/api/settings", {"set": {"HOOK_URL": f"{MURL}/signin/{kind}/"}}); s, j = api("/api/hooks"); a_ = j.get("address") or {}
    check(f"hook address behind a sign-in proxy ({kind}): Setup says the messages do not arrive, and why", s0 == 200 and a_.get("ok") is False and why in (a_.get("reason") or "") and a_.get("source") == "HOOK_URL"
          and a_.get("url") == f"{MURL}/signin/{kind}" and all(not h.get("url_ok") and h.get("reach") is False for h in j.get("hooks", [])), (s0, a_, j.get("hooks")))
mock.calls.clear(); s, j = api("/api/hook_setup", {"app": "sonarr"}); put_ = [c for c in mock.calls if c["path"].startswith("/api/v3/notification") and c["method"] in ("PUT", "POST")]
check("Connect uses the hook address from Setup, and warns at once that messages will not arrive", s == 200 and j.get("reach") is False and "will not arrive" in j.get("note", "") and put_ and f"{MURL}/signin/other/webhook/sonarr?token=" in json.dumps(put_[0]["body"]), (s, j, put_[:1]))
s, j = api("/api/settings", {"set": {"HOOK_URL": "auditarr.example.com"}}); check("a hook address without http:// is refused in plain words", s == 400 and "http://" in j.get("error", ""), (s, j))
api("/api/settings", {"reset": ["HOOK_URL"]}); mock.calls.clear(); s, j = api("/api/hook_setup", {"app": "sonarr"})
s2, j2 = api("/api/hooks"); check("hook address cleared: back to the automatic one, connected and arriving", s == 200 and j.get("reach") is True and (j2.get("address") or {}).get("ok") is True
                                  and any(h["app"] == "sonarr" and h.get("url_ok") for h in j2.get("hooks", [])), (j, j2.get("address"), j2.get("hooks")))
make(W["files"][0]["path"], alang="fre")   # S01E01 just got 'upgraded' to a French release
s, j = api(f"/webhook/sonarr?token={tok}", {"eventType": "Download", "series": {"id": 1}, "episodes": [{"id": 101}], "episodeFile": {"id": 11, "path": W["files"][0]["path"]}})
check("webhook accepts an import event", s == 202, (s, j))
# ---- F14: a new download without subtitles gets AI subtitles the same day once Bazarr has had its head start (1 minute here)
api("/api/settings", {"set": {"AUTO_WHISPER": "on", "AUTO_WHISPER_IMPORT_MINUTES": "1"}})
s, j = api(f"/webhook/sonarr?token={tok}", {"eventType": "Download", "series": {"id": 1}, "episodes": [{"id": 103}], "episodeFile": {"id": 13, "path": W["files"][2]["path"]}})
deadline = time.time() + 150; queued = None
while time.time() < deadline and not queued:
    time.sleep(5); s, st_ = api("/api/state"); queued = next((a for a in st_.get("actions", []) if a.get("detail") == "AI subtitles queued after import"), None)
check("import follow-up: AI subtitles are queued when Bazarr still has nothing after the head start", bool(queued), tail(8))
api("/api/settings", {"set": {"AUTO_WHISPER": "off", "AUTO_WHISPER_IMPORT_MINUTES": "0"}})
t3 = time.time(); hit = None
while time.time() - t3 < 60:
    s, st = api("/api/state"); hit = next((f for f in st.get("findings", []) if f["check"] == "WRONG_LANGUAGE" and "S01E01" in f["title"]), None)
    if hit: break
    time.sleep(3)
check("the imported file is checked within a minute and the problem shows up", hit is not None and hit["severity"] == "high", hit)
ns = next((f for f in byt.get("NO_SUBS", []) if "S01E03" in f["title"]), None)
if ns:
    s, j = api("/api/act", {"id": ns["id"], "action": "whisper"}); refused = s == 409 and "already made" in (j.get("error") or "")   # #53: the whole-show AI subtitles above already made this one: a second press is refused at once
    check("Make AI subtitles queues a job, or is refused at once when AI subtitles were just made for the file", (s == 200 and j.get("queued")) or refused, (s, j))
    s, st = api("/api/state"); wf = next((f for f in st.get("findings", []) if f["id"] == ns["id"]), None); t_click = time.time()
    done_fast = any(a.get("kind") == "whisper" and "S01E03" in a.get("title", "") and a.get("ts", "") >= time.strftime("%Y-%m-%d %H:%M", time.localtime(t_click - 60)) for a in st.get("actions", []))
    check("the row is flagged 'working' right away and leaves Needs you", refused or (wf and wf["detail"].startswith("[working:") and not any(n.get("id") == ns["id"] for n in (st.get("today") or {}).get("needs", []))) or done_fast, (wf or {}).get("detail"))
    mock.calls.clear(); s, j = api("/api/act", {"id": ns["id"], "action": "subsearch"}); time.sleep(3)
    check("Find subtitles reaches Bazarr (PATCH subtitles)", s == 200 and any(c["app"] == "bazarr" and c["method"] == "PATCH" for c in mock.calls), [(c["app"], c["method"], c["path"]) for c in mock.calls][:5])
    t4 = time.time(); wf2 = wf
    while time.time() - t4 < 120 and wf2 is not None:   # the fake Bazarr offers a whisperai candidate and writes a real-shaped history row (prose timestamp + parsed_timestamp): the job must see it land
        time.sleep(5); s, st = api("/api/state"); wf2 = next((f for f in st.get("findings", []) if f["id"] == ns["id"]), None)
    side3 = os.path.splitext(W["files"][2]["path"])[0] + ".en.srt"
    check("AI subtitles land: the job reads Bazarr's real-shaped history, the subtitle file appears and the row clears itself", wf2 is None and os.path.exists(side3), (wf2 or {}).get("detail") or ("no sidecar" if not os.path.exists(side3) else ""))
    s, st = api("/api/state"); was = [a for a in st.get("actions", []) if a.get("kind") == "whisper" and "S01E03" in a.get("title", "") and a.get("ts", "") >= time.strftime("%Y-%m-%dT%H", time.localtime(t4 - 3600))]
    check("…and one job says the subtitle landed while a second press for the same title is refused or says it was already made", any("landed" in json.dumps(a) for a in was) and (refused or any("already made" in json.dumps(a) for a in was)), [a.get("result") for a in was])
mock.calls.clear(); s, j = api("/api/search_show", {"show": "Alpha Show"})
check("Search all missing sends one EpisodeSearch with the missing ids", s == 200 and any(c["body"].get("name") == "EpisodeSearch" and 104 in (c["body"].get("episodeIds") or []) for c in mock.calls if c["path"] == "/api/v3/command"), (s, j, [c["body"] for c in mock.calls][:3]))
s, j = api("/api/plan"); check("tonight's plan answers", s == 200 and "regrab" in j, j)
s, j = api("/api/discover"); found = {f["kind"]: f for f in (j.get("found") or [])}
check("discovery finds the fake Sonarr, Radarr and Bazarr by their public pages", s == 200 and {"sonarr", "radarr", "bazarr"} <= set(found), (s, sorted(found)))
s, j = api("/api/test_connection", {"kind": "sonarr", "url": f"{MURL}/sonarr", "key": "wrongkey"}); check("a wrong key gets a plain explanation and a next step", s == 200 and not j.get("ok") and "rejected" in j.get("error", "") and "Settings" in j.get("fix", ""), j)
s, j = api("/api/test_connection", {"kind": "radarr", "url": "http://127.0.0.1:9", "key": "x"}); check("a dead address says nothing is listening and what to check", s == 200 and "listening" in j.get("error", "") and "port" in j.get("fix", "").lower(), j)
s, j = api("/api/about"); check("About reports version, uptime, database size and tools", s == 200 and all(k in j for k in ("version", "uptime_s", "db_mb", "tools", "latest")), j)
s, j = api("/api/update", {}); check("Update without a host hook explains how to update instead", s == 400 and "update" in j.get("error", "").lower(), (s, j))
s, st = api("/api/state"); sc = st.get("scores") or {}
check("library scores computed per library after a run", any(k in sc for k in ("TV", "Movies", "Other")) and all(0 <= v["score"] <= 100 for v in sc.values()), sc)
s, st = api("/api/state"); check("the import check is recorded in Actions", any(a["kind"] == "import-check" for a in st.get("actions", [])), [a["kind"] for a in st.get("actions", [])][:6])
make(W["files"][0]["path"], alang="eng")   # back to clean for the rest of the run: a fixed file re-imported must clear its old findings on the import check
s, j = api(f"/webhook/sonarr?token={tok}", {"eventType": "Download", "series": {"id": 1}, "episodes": [{"id": 101}], "episodeFile": {"id": 11, "path": W["files"][0]["path"]}})
t5 = time.time(); still = True
while time.time() - t5 < 60 and still:
    time.sleep(3); s, st = api("/api/state"); still = any(f["check"] in ("WRONG_LANGUAGE", "NO_SUBS") and "S01E01" in f["title"] for f in st.get("findings", []))
check("a fixed file re-imported clears its old findings on the import check", not still, [f["check"] for f in st.get("findings", []) if "S01E01" in f["title"]])
# F33: an untagged English file shows up as Unknown language; Detect the language labels it and the row clears
make(W["files"][0]["path"], alang="")   # S01E01 re-imported with no language label on the audio
s, j = api(f"/webhook/sonarr?token={tok}", {"eventType": "Download", "series": {"id": 1}, "episodes": [{"id": 101}], "episodeFile": {"id": 11, "path": W["files"][0]["path"]}})
und = None
for _ in range(40):
    time.sleep(3); s, st = api("/api/state"); und = next((f for f in st.get("findings", []) if f["check"] == "UND_AUDIO_NO_SUBS" and "S01E01" in f["title"]), None)
    if und: break
check("an untagged file is reported as Unknown language after import", und is not None, [f["check"] for f in st.get("findings", []) if "S01E01" in f["title"]])
if und:
    s, j = api("/api/act", {"id": und["id"], "action": "langdetect"}); check("Detect the language queues a listen", s == 200 and j.get("queued"), (s, j))
    la = []; still = und
    for _ in range(40):
        time.sleep(3); s, st = api("/api/state"); still = next((f for f in st.get("findings", []) if f["id"] == und["id"]), None)
        la = [a for a in st.get("actions", []) if a.get("kind") == "langdetect" and "S01E01" in a.get("title", "")]
        if la and not still: break
    check("Whisper heard English, the audio got its label and the Unknown-language row cleared", bool(la) and not still and "eng" in json.dumps(la), (la[-1].get("result") if la else "no langdetect action", (still or {}).get("detail")))
    pr_ = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream_tags=language", "-select_streams", "a:0", "-of", "json", W["files"][0]["path"]], capture_output=True, text=True)
    check("the file's audio track now carries the eng label", '"language": "eng"' in pr_.stdout, pr_.stdout[-120:])
s, j = api("/api/test_connection", {"kind": "sonarr", "url": f"{MURL}/sonarr", "key": "test"}); check("setup: connection test to the (fake) Sonarr succeeds and lists its root folder as visible", s == 200 and j.get("ok") and any(r["visible"] for r in j.get("roots", [])), j)
s, j = api("/api/test_connection", {"kind": "sonarr", "url": f"{MURL}/sonarr", "key": "wrong"}); check("setup: a wrong key is reported as such", s == 200 and not j.get("ok") and "key" in (j.get("error") or ""), j)
s, j = api("/api/setup"); check("setup page: both arrs connected, media visible, first run done", s == 200 and j.get("complete") and j.get("first_run_done") and j.get("media_visible"), {k: j.get(k) for k in ("complete", "first_run_done", "media_visible")})
s, j = api("/api/settings", {"set": {"RADARR_APIKEY": "supersecretkey1234"}}); s2, st2 = api("/api/state")
leak = "supersecretkey1234" in json.dumps(j) or "supersecretkey1234" in json.dumps(st2.get("actions", [])) or "supersecretkey1234" in json.dumps(api("/api/settings")[1])
check("a saved API key never appears in a response or the Actions log", s == 200 and not leak, (s, [a for a in st2.get("actions", []) if a["kind"] == "settings"][:1]))
api("/api/settings", {"set": {"RADARR_APIKEY": "test"}})
s, j = api("/api/settings", {"set": {"DEDUPE": "dryrun"}}); s2, g = api("/api/settings")
check("a setting saved in the UI is reported as saved", s == 200 and any(i["name"] == "DEDUPE" and i["value"] == "dryrun" and i["source"] == "saved in UI" for i in g.get("items", [])), (s, j))
orp = next((f for f in byt.get("ORPHAN_FILE", []) if os.path.basename(orphan) in (f["path"] or "")), None)
if orp:
    s, j = api("/api/ignore", {"id": orp["id"]}); s2, st = api("/api/state")
    check("Ignore hides the finding", s == 200 and not any(f["id"] == orp["id"] for f in st.get("findings", [])), (s, j))
s0, st = api("/api/state"); prev_ts = ((st.get("tests") or {}).get("selftest") or {}).get("ts")
s, j = api("/api/selftest"); t1 = time.time(); st_ = {}
while time.time() - t1 < 150:   # the self-test runs in a thread; wait for the result of THIS trigger, not an earlier automatic one
    s2, st = api("/api/state"); st_ = (st.get("tests") or {}).get("selftest") or {}
    if st_.get("total") and st_.get("ts") and st_.get("ts") != prev_ts: break
    time.sleep(3)
print("in-container self-test:", st_.get("passed"), "/", st_.get("total"), st_.get("failed"))
check("the built-in self-test passes inside the fake stack", st_.get("total") and not st_.get("failed"), st_)

# ---- built-in sign-in: the test talks from 127.0.0.1 (always allowed), so prove the gate with a request that pretends to come from elsewhere
import http.client
def raw(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60); c.request(method, path, body=body, headers=headers or {}); r = c.getresponse(); data = r.read(); c.close(); return r.status, dict(r.getheaders()), data
s, j = api("/api/setpassword", {"user": "demo", "password": "secret123"}); check("sign-in: password can be set from the setup page", s == 200 and j.get("ok"), (s, j))
s, j = api("/api/state"); check("sign-in: the container itself (self-test, hooks) is still allowed", s == 200 and (j.get("auth") or {}).get("enabled"), (s, (j.get("auth") if isinstance(j, dict) else None)))
st_, hd, body_ = raw("POST", "/login", "user=demo&password=wrong", {"Content-Type": "application/x-www-form-urlencoded"}); check("sign-in: wrong password is refused", st_ == 401 and b"Wrong user or password" in body_, st_)
st_, hd, body_ = raw("POST", "/login", "user=demo&password=secret123", {"Content-Type": "application/x-www-form-urlencoded"}); cookie = (hd.get("Set-Cookie") or "").split(";")[0]
check("sign-in: right password sets a session cookie and redirects to the page", st_ == 303 and cookie.startswith("auditarr_s="), (st_, hd.get("Set-Cookie")))
st_, hd, body_ = raw("GET", "/api/state", headers={"Cookie": cookie}); check("sign-in: the cookie opens the API", st_ == 200)
st_, hd, body_ = raw("GET", "/login"); check("sign-in page is served without a cookie", st_ == 200 and b"Sign in" in body_)
st_, hd, body_ = raw("POST", "/api/setpassword", json.dumps({"role": "viewer", "user": "guest", "password": "guestguest"}), {"Content-Type": "application/json", "Cookie": cookie}); check("viewer: account can be added by the signed-in admin", st_ == 200, (st_, body_[:120]))
st_, hd, body_ = raw("POST", "/login", "user=guest&password=guestguest", {"Content-Type": "application/x-www-form-urlencoded"}); vcookie = (hd.get("Set-Cookie") or "").split(";")[0]
check("viewer: can sign in", st_ == 303 and vcookie.startswith("auditarr_s="), st_)
st_, hd, body_ = raw("GET", "/api/state", headers={"Cookie": vcookie}); check("viewer: sees the page state with role viewer", st_ == 200 and json.loads(body_).get("auth", {}).get("role") == "viewer", (st_, body_[:80]))
st_, hd, body_ = raw("POST", "/api/run", "{}", {"Content-Type": "application/json", "Cookie": vcookie}); check("viewer: any change is refused with 403", st_ == 403, (st_, body_[:120]))
st_, hd, body_ = raw("POST", "/api/setpassword", json.dumps({"role": "admin", "user": "evil", "password": "evilevil1"}), {"Content-Type": "application/json", "Cookie": vcookie}); check("viewer: cannot take over the main password", st_ == 403, st_)
st_, hd, body_ = raw("POST", "/api/logout", "{}", {"Content-Type": "application/json", "Cookie": vcookie}); check("viewer: can sign out", st_ == 200, st_)
st_, hd, body_ = raw("GET", "/health"); check("health stays open for monitoring", st_ == 200)
st_, hd, body_ = raw("POST", "/api/logout", headers={"Cookie": cookie}); check("sign-out clears the cookie", st_ == 200 and "Max-Age=0" in (hd.get("Set-Cookie") or ""))

# 2026-11-13: an audit run closed every 'Subtitles out of sync' row (the audit never makes one itself). Plant one on a listed, present file before the second run.
import sqlite3 as _sq
_c = _sq.connect(os.path.join(CFG, "state.db"), timeout=60); _r = _c.execute("SELECT app, fid, label, path FROM finding WHERE resolved_at IS NULL AND app='sonarr' AND path IS NOT NULL AND path != '' LIMIT 1").fetchone()
if _r and os.path.exists(_r[3]):
    _c.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('e2e-sync',?,?,'SUBS_OUT_OF_SYNC','medium',?,?,'embedded track 2: subtitles 3.8s late (3/3 samples agree) | fix: shift | lang=en | src=embedded:2',?,?,NULL,0,1,0)", (_r[0], _r[1], _r[2], _r[3], time.time(), time.time())); _c.commit()
_c.close()
IGN = os.path.join(CFG, "ignore.txt"); IGN_BEFORE = open(IGN).read() if os.path.exists(IGN) else ""
open(IGN, "a").write("INDEXER_DOWN   # every title, silenced via UI\n")   # H5: the line the old 'Ignore everywhere' button wrote; it is honoured as the indexer check being off, visibly
# ---- a fresh run so the restored duplicate is a finding again, then the real browser clicks the real page
# Wait for THIS run: its finish time must pass the last run's. The old test took any run that finished in about the last minute, so when the first run
# had just finished it stopped waiting at once and read the first run's rows (indexer rows, duplicate not yet found again): a rare red CI run.
s, st = api("/api/state"); fin1 = (st.get("run") or {}).get("finished", "")
api("/run"); t2 = time.time(); ph = None
while time.time() - t2 < 240:
    s, st = api("/api/state"); ph = (st.get("progress") or {}).get("phase")
    if ph in ("done", "failed") and (st.get("run") or {}).get("finished", "") > fin1: break
    time.sleep(2)
_c = _sq.connect(os.path.join(CFG, "state.db"), timeout=60); _o = _c.execute("SELECT resolved_at FROM finding WHERE id='e2e-sync'").fetchone(); _c.close()
check("an audit run keeps a 'Subtitles out of sync' row on an unchanged file open (only its own check or a fix closes it)", _r is not None and _o is not None and _o[0] is None, (_r, _o))
_c = _sq.connect(os.path.join(CFG, "state.db"), timeout=60); _c.execute("UPDATE finding SET resolved_at=? WHERE id='e2e-sync'", (time.time(),)); _c.commit(); _c.close()   # planted row done; the timing checks further down expect a clean slate
s, st = api("/api/state"); check("second run re-detects the restored duplicate", any(os.path.basename(dup) in (f["path"] or "") for f in st.get("findings", []) if f["check"] == "DUPLICATE_VIDEO"), ph)
check("F16: the download taken off the queue does not come back on the next audit", not st.get("counts", {}).get("IMPORT_STUCK"), st.get("counts"))
check("H5: with the old 'Ignore everywhere' line in ignore.txt the indexer check stays off: no indexer row", not st.get("counts", {}).get("INDEXER_DOWN"), st.get("counts"))
check("H5: the run log says so in plain words and names the setting", "switched off by an earlier 'Ignore everywhere'" in tail(10**6) and "turn INDEXER_CHECK on in Settings" in tail(10**6), tail(5))
s, sg = api("/api/settings"); ic = next((x for x in sg.get("items", []) if x.get("name") == "INDEXER_CHECK"), {})
check("H5: Settings shows the indexer check off, because of the earlier Ignore everywhere", ic.get("value") == "off" and ic.get("source") == "an earlier Ignore everywhere" and any("Ignore everywhere" in n for n in ic.get("notes") or []), ic)
s, sp = api("/api/settings", {"set": {"INDEXER_CHECK": "on"}})
check("H5: turning it on in Settings takes the old line out of ignore.txt and keeps the other rules", s == 200 and open(IGN).read() == IGN_BEFORE + ("\n" if IGN_BEFORE and not IGN_BEFORE.endswith("\n") else ""), (s, sp, open(IGN).read()[-300:]))
fin2 = (st.get("run") or {}).get("finished", ""); api("/run"); t3 = time.time()
while time.time() - t3 < 240:
    s, st = api("/api/state")
    if (st.get("progress") or {}).get("phase") in ("done", "failed") and (st.get("run") or {}).get("finished", "") > fin2: break
    time.sleep(2)
check("H5: …and the next audit has the failing indexer's row again", st.get("counts", {}).get("INDEXER_DOWN"), st.get("counts"))
bot = os.path.join(ROOT, "uibot", "browser_bot.js")
if os.path.exists(os.path.join(ROOT, "uibot", "node_modules", "playwright")):
    p = subprocess.run(["node", bot, os.path.join(ROOT, "ui.html"), BASE], capture_output=True, text=True, timeout=600)
    print(p.stdout[-3000:]); bad = [l for l in p.stdout.splitlines() if l.startswith("FAIL")]
    if "Executable doesn't exist" in (p.stderr + p.stdout): print("SKIP browser bot (Chromium not downloaded here; CI runs it)")
    else: check("real-browser bot passes against the live app", p.returncode == 0, "; ".join(bad)[:200] or p.stderr[-300:])
else: print("SKIP browser bot (uibot/node_modules/playwright missing)")
# Q39: a page left open across two audits started from outside it (like the nightly run): each must show up by itself, memory and page size flat
if os.path.exists(os.path.join(ROOT, "uibot", "node_modules", "jsdom")):
    p = subprocess.run(["node", "--expose-gc", os.path.join(ROOT, "uibot", "soak_bot.js"), BASE, os.path.join(CFG, "soak.json"), "2", "15"], capture_output=True, text=True, timeout=1200)
    print(p.stdout[-2000:]); check("a page left open shows every new audit by itself, with flat memory (Q39)", p.returncode == 0, "; ".join(l for l in p.stdout.splitlines() if l.startswith("FAIL"))[:240] or p.stderr[-300:])
# Q33: a first install, done the way a person does it: blank Auditarr, Setup cards, Test, Save connections, reload, Find my apps, first audit
CFG2 = tempfile.mkdtemp(prefix="auditarr-e2e-fresh-"); os.makedirs(os.path.join(CFG2, "reports")); PORT2 = free_port()
env2 = {k: v for k, v in env.items() if not (k.endswith("_URL") or k.endswith("_APIKEY")) or k in ("NTFY_URL", "SUBGEN_URLS")}
env2.update(CONFIG_DIR=CFG2, REPORT_DIR=os.path.join(CFG2, "reports"), HTTP_PORT=str(PORT2), HOST_IP="", RUN_ON_START="0", DISCOVER_EXTRA=f"{MURL}/sonarr,{MURL}/radarr,{MURL}/bazarr", PLEX_TOKEN="")
log2 = open(os.path.join(CFG2, "daemon.log"), "w"); daemon2 = subprocess.Popen([sys.executable, os.path.join(ROOT, "audit.py"), "--daemon"], env=env2, stdout=log2, stderr=subprocess.STDOUT)
BASE2 = f"http://127.0.0.1:{PORT2}"; up2 = False
for _ in range(40):
    time.sleep(0.5)
    try: urllib.request.urlopen(BASE2 + "/health", timeout=2); up2 = True; break
    except Exception: pass
check("a blank install starts (no connections configured)", up2)
try:
    setup2 = json.loads(urllib.request.urlopen(BASE2 + "/api/setup", timeout=30).read())
    check("a blank install reports nothing configured", all(not x["has_key"] for x in setup2["services"]), [x["kind"] for x in setup2["services"] if x["has_key"]])
except Exception as e: check("a blank install reports nothing configured", False, repr(e))
fr_bot = os.path.join(ROOT, "uibot", "first_run_bot.js")
if up2 and os.path.exists(os.path.join(ROOT, "uibot", "node_modules", "playwright")):
    p2 = subprocess.run(["node", fr_bot, BASE2, MURL], capture_output=True, text=True, timeout=600); print(p2.stdout[-2500:])
    if "Executable doesn't exist" in (p2.stderr + p2.stdout): print("SKIP first-run walkthrough (Chromium not downloaded here; CI runs it)")
    else:
        check("first-run walkthrough in a real browser passes against a blank install", p2.returncode == 0, "; ".join(l for l in p2.stdout.splitlines() if l.startswith("FAIL"))[:200] or p2.stderr[-300:])
        if p2.returncode != 0:
            log2.flush(); print("---- blank install daemon log (tail) ----"); print("".join(open(os.path.join(CFG2, "daemon.log")).read().splitlines(True)[-25:]))
            try: print("---- blank install state ----", json.dumps({k: json.loads(urllib.request.urlopen(BASE2 + "/api/state", timeout=30).read()).get(k) for k in ("run", "progress", "health", "setup")})[:1500])
            except Exception as e: print("state unavailable:", repr(e))
else: print("SKIP first-run walkthrough (playwright missing)")
# Q38: error-path personas on the blank install (its own database, so no earlier AI subtitles or retries get in the way): Find subtitles with
# Bazarr switched off, Make AI subtitles while Bazarr has no speech-to-text provider, Run now twice. Each must end in a plain sentence.
if up2 and os.path.exists(os.path.join(ROOT, "uibot", "node_modules", "playwright")):
    for sfx in (".en.srt",):
        try: os.remove(os.path.splitext(W["files"][2]["path"])[0] + sfx)   # S01E03 back to 'no subtitles' (the main run's AI subtitles made one)
        except FileNotFoundError: pass
    W["bazarr_history"].clear()
    urllib.request.urlopen(urllib.request.Request(BASE2 + "/api/run", data=b"{}", method="POST", headers={"Content-Type": "application/json"}), timeout=30); t6 = time.time(); ns2 = []
    while time.time() - t6 < 180:
        time.sleep(3); st6 = json.loads(urllib.request.urlopen(BASE2 + "/api/state", timeout=60).read()); ns2 = [f for f in st6.get("findings", []) if f["check"] == "NO_SUBS" and "S01E03" in f["title"]]
        if (st6.get("progress") or {}).get("phase") == "done" and ns2: break
    check("error paths: the blank install has a no-subtitles row to work with", bool(ns2), [f["check"] for f in st6.get("findings", [])])
    p4 = subprocess.run(["node", os.path.join(ROOT, "uibot", "error_paths_bot.js"), BASE2, MURL, "S01E03"], capture_output=True, text=True, timeout=900); print(p4.stdout[-2500:])
    check("every error path ends in a plain sentence on the page (Q38)", p4.returncode == 0, "; ".join(l for l in p4.stdout.splitlines() if l.startswith("FAIL"))[:240] or p4.stderr[-300:])
    mock.chaos = None; W["down"] = []; W["no_whisper"] = False
# Q36: sign-in and the read-only account in a real browser, on the blank install (no password yet). The browser must come from a home-network
# address, not 127.0.0.1 (the container itself is always let in), so the page is opened on this machine's own LAN address too.
def lan_ip():
    s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s_.connect(("10.255.255.255", 1)); return s_.getsockname()[0]   # the address of the default route; nothing is sent
    except OSError: return ""
    finally: s_.close()
LAN = lan_ip()
if up2 and os.path.exists(os.path.join(ROOT, "uibot", "node_modules", "playwright")):
    if not LAN or LAN.startswith("127."):
        check("sign-in walkthrough: this machine has a home-network address to test from", not os.environ.get("CI"), "no non-loopback IPv4 address") if os.environ.get("CI") else print("SKIP sign-in walkthrough (no LAN address here)")
    else:
        p3 = subprocess.run(["node", os.path.join(ROOT, "uibot", "signin_bot.js"), BASE2, f"http://{LAN}:{PORT2}"], capture_output=True, text=True, timeout=600); print(p3.stdout[-2500:])
        check("sign-in and the read-only account work in a real browser (Q36)", p3.returncode == 0, "; ".join(l for l in p3.stdout.splitlines() if l.startswith("FAIL"))[:240] or p3.stderr[-300:])
daemon2.terminate()
try: daemon2.wait(10)
except Exception: daemon2.kill()
# F20: subtitle timing. S01E01 gets an English subtitle file whose lines all run 3 s behind the (fake) speech; the check must measure that, the Re-time button must fix it.
SPEECH = [0.4, 1.9, 4.1, 5.0, 7.3, 8.1, 10.6, 12.2, 13.0, 15.5, 17.1, 19.4, 20.2, 22.8, 24.1, 26.6, 27.9, 29.5]   # = mock_stack.SPEECH, relative to each window
def srt_time(t): h = int(t // 3600); m = int(t % 3600 // 60); s_ = int(t % 60); return f"{h:02d}:{m:02d}:{s_:02d},{int(round((t - int(t)) * 1000)):03d}"
windows = [(0.5, 8.0), (11.0, 8.0), (21.5, 8.0)]   # audit.sync_windows(30) - pinned by tests/subsync.py
cues = sorted({round(ws + t + 3.0, 3) for ws, wl in windows for t in SPEECH if t < wl - 0.5})
side = os.path.splitext(W["files"][0]["path"])[0] + ".en.srt"
open(side, "w").write("".join(f"{i+1}\n{srt_time(t)} --> {srt_time(t + 1.0)}\nline {i+1}\n\n" for i, t in enumerate(cues)))
s, j = api("/api/subsync", {"show": "alpha show"}); check("the timing tool queues a check for every file of the show", s == 200 and j.get("queued") == 3, (s, j))
for _ in range(60):
    time.sleep(1); s, st = api("/api/state"); hit = next((f for f in st.get("findings", []) if f["check"] == "SUBS_OUT_OF_SYNC" and "S01E01" in f["title"]), None)
    if hit: break
check("the file with the late subtitles becomes a SUBS_OUT_OF_SYNC finding", hit is not None, [f["check"] for f in st.get("findings", []) if "S01E01" in f["title"]])
check("…measured at about 3 s late, from the external file", hit and re.search(r"\b(2\.[89]|3\.[0-2])s late", hit["detail"]) and "external" in hit["detail"], hit and hit["detail"][:160])
check("…and explained in plain words", hit and "about 3 seconds late" in hit["plain"], hit and hit["plain"])
s, j = api("/api/act", {"id": hit["id"], "action": "subsync_fix"}) if hit else (0, {})
check("Re-time rewrites the subtitle file and clears the finding", s == 200 and os.path.exists(side), (s, j))
import re as _re
t0 = _re.search(r"(\d\d:\d\d:\d\d,\d{3}) -->", open(side).read()).group(1); check("…every line moved 3 s earlier", t0 == srt_time(cues[0] - 3.0), (t0, srt_time(cues[0] - 3.0)))
for _ in range(60):
    time.sleep(1); s, st = api("/api/state"); gone = not any(f["check"] == "SUBS_OUT_OF_SYNC" for f in st.get("findings", []))
    s2, hist = api("/api/history"); rechecked = [a for a in (st.get("jobs", {}).get("recent") or []) if a.get("type") == "subsync" and a.get("status") == "done"]
    if gone and len(rechecked) >= 4: break
check("the re-check after re-timing finds the subtitles in sync and the finding stays cleared", gone, [f["check"] for f in st.get("findings", []) if "S01E01" in f["title"]])
check("the other two files report no text subtitles rather than failing", not any(f["check"] == "SUBS_OUT_OF_SYNC" and "S01E0[23]" in f["title"] for f in st.get("findings", [])))
# Q25: nothing unexpected may have happened during all of the above
errlog = os.path.join(CFG, "reports", "errors.log"); errtxt = open(errlog, encoding="utf-8", errors="replace").read() if os.path.exists(errlog) else ""
check("no unexpected error was recorded during the whole stack test (errors.log empty)", not errtxt.strip(), errtxt[-600:])
if errtxt.strip(): print("---- errors.log ----\n" + errtxt[-4000:])
finish(0)
