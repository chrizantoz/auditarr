"""#42: every arr Auditarr supports, connected at once. The real daemon audits a fake Sonarr, Radarr, Whisparr and Sportarr (mock_stack.every_arr_world:
each with a small library of its own in the shapes audit.py reads from it), then the jsdom page bot (uibot/ui_bot.js, world 'everyarr') opens the page on
what that audit produced. Lesson of #27/#28/#29: each arr has its own shapes, and the bugs came from shapes no test had seen.
Needs ffmpeg and node with uibot/node_modules (npm install in uibot). No /data needed: the media lives in a temp folder.  Exit 1 on failure."""
import json, os, shutil, subprocess, sys, time, tempfile, urllib.request, socket
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synthlib import make  # noqa: E402
import mock_stack  # noqa: E402
TMP = tempfile.mkdtemp(prefix="auditarr-everyarr-"); MEDIA = os.path.join(TMP, "media"); CFG = os.path.join(TMP, "config"); os.makedirs(os.path.join(CFG, "reports"))
ARRS = ("sonarr", "radarr", "whisparr", "sportarr")   # every arr audit.py supports (ARR_APPS); Lidarr is not one of them
TV, MOVIES, XXX, SPORTS, TRASH = (os.path.join(MEDIA, x) for x in ("tv", "movies", "xxx", "sports", ".trash"))
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
W = mock_stack.every_arr_world(mock_stack.default_world(TV, MOVIES), XXX, SPORTS); A = W["apps"]
make(W["files"][0]["path"]); make(W["files"][1]["path"], alang="fre"); make(W["files"][2]["path"]); make(W["mfiles"][0]["path"], audio=False)
make(A["whisparr"]["files"][0]["path"], alang="und"); make(A["whisparr"]["files"][1]["path"], audio=False)   # Whisparr: .mp4, audio not labelled (like the recorded shape), the second has no sound
make(A["sportarr"]["files"][0]["path"], alang="und"); make(A["sportarr"]["files"][1]["path"], audio=False)   # Sportarr: part 1 fine, part 2 has no sound
for f in W["files"] + W["mfiles"] + A["whisparr"]["files"] + A["sportarr"]["files"]: f["size"] = os.path.getsize(f["path"])
os.makedirs(TRASH)
mock = mock_stack.start(W); MURL = f"http://127.0.0.1:{mock.server_address[1]}"; PORT = free_port(); BASE = f"http://127.0.0.1:{PORT}"
env = dict(os.environ, CONFIG_DIR=CFG, REPORT_DIR=os.path.join(CFG, "reports"), ARR_CONFIG_DIR=os.path.join(CFG, "no-arr-dir"), HTTP_PORT=str(PORT), HOST_IP="127.0.0.1", TZ="UTC", RUN_AT="23:59", RUN_ON_START="1",
           **{f"{a.upper()}_URL": f"{MURL}/{a}" for a in ARRS}, **{f"{a.upper()}_APIKEY": "test" for a in ARRS},
           BAZARR_URL="", BAZARR_APIKEY="", PLEX_CHECK="off", PLEX_REFRESH="off", PLEX_TOKEN="", PAPERCLIP="off", NTFY_URL="", TRASH_DIR=TRASH, DEDUPE="off", REMEDIATE="off", SUBTAG="off",
           AUTO_FIXHEADER="off", AUTO_VERIFY="off", AUTO_WHISPER="off", AUTO_ACCEPTLANG="off", TRACK_PREFS="off", ARR_RESCAN="off", MISSING_MIN_DAYS="3", SUBGEN_URLS="", DOCKER_API="", PROBE_WORKERS="2",
           TAUTULLI_INI=os.path.join(CFG, "none.ini"))
log = open(os.path.join(CFG, "daemon.log"), "w")
daemon = subprocess.Popen([sys.executable, os.path.join(ROOT, "audit.py"), "--daemon"], env=env, stdout=log, stderr=subprocess.STDOUT)
def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as r: return json.loads(r.read() or b"{}")
def finish():
    daemon.terminate()
    try: daemon.wait(10)
    except Exception: daemon.kill()
    mock.shutdown(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed   (daemon log {CFG}/daemon.log)")
    if bad: log.flush(); print("--- daemon log tail ---\n" + "".join(open(os.path.join(CFG, "daemon.log")).readlines()[-30:]))
    else: shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1 if bad or not results else 0)
t0, phase = time.time(), None
while time.time() - t0 < 300:
    try: phase = (get("/api/state").get("progress") or {}).get("phase")
    except Exception: pass
    if phase in ("done", "failed"): break
    time.sleep(2)
check("the first audit with all four arrs connected finished", phase == "done", phase)
if phase != "done": finish()
S = get("/api/state"); F = S.get("findings", []); run = S.get("run") or {}
print("findings:", sorted((f["app"], f["check"], f["title"]) for f in F))
check("no arr was degraded", not (S.get("health") or {}).get("degraded"), (S.get("health") or {}).get("degraded"))
want = {"sonarr": len(W["files"]), "radarr": len(W["mfiles"]), "whisparr": len(A["whisparr"]["files"]), "sportarr": len(A["sportarr"]["files"])}
check("the run lists every arr's own files, no more and no fewer", {a: (run.get("files_by_app") or {}).get(a) for a in ARRS} == want, (run.get("files_by_app"), want))
LIB = {"sonarr": "TV", "radarr": "Movies", "whisparr": "XXX", "sportarr": "Sports"}; PAGE = {"radarr": "movie"}
for a, slug in (("sonarr", "alpha-show"), ("radarr", "beta-movie"), ("whisparr", "studio-scenes"), ("sportarr", "fight-league")):
    mine = [f for f in F if f["app"] == a]
    check(f"{a}: its findings carry its name, its library and a link to its own page for the title", mine and all(f.get("library") == LIB[a] and f.get("arr") == f"{MURL}/{a}/{PAGE.get(a, 'series')}/{slug}" for f in mine),
          [(f["check"], f.get("library"), f.get("arr")) for f in mine])
rows = lambda a, code: [f for f in F if f["app"] == a and f["check"] == code]
w_na, s_na = rows("whisparr", "NO_AUDIO"), rows("sportarr", "NO_AUDIO")
check("whisparr: the silent scene is a NO_AUDIO row on that file", len(w_na) == 1 and w_na[0]["path"] == A["whisparr"]["files"][1]["path"], w_na)
check("whisparr: a scene released 40 days ago and not downloaded is 'Scene missing', named by its title and date (Whisparr scenes have no episode number)",
      any(f["title"].startswith("Studio Scenes - Third Scene (") for f in rows("whisparr", "MISSING_SCENE")), [f["title"] for f in rows("whisparr", "MISSING_SCENE")])
check("whisparr and sportarr raise no language rows (SKIP_LANG_APPS), though their audio is not labelled", not [f for f in F if f["app"] in ("whisparr", "sportarr") and ("LANG" in f["check"] or "SUBS" in f["check"])],
      [(f["app"], f["check"]) for f in F if f["app"] in ("whisparr", "sportarr")])
check("sportarr: a series whose summary says 0 files is still read: no unknown-file rows in its folder (#29)", not [f for f in F if f["check"] == "ORPHAN_FILE" and (f.get("path") or "").startswith(SPORTS)],
      [f["path"] for f in F if f["check"] == "ORPHAN_FILE"])
check("sportarr: part 2, which the event does not link, is matched to its event by season and episode on the file record (#28)", len(s_na) == 1 and s_na[0]["title"] == "Fight League S2026E01" and s_na[0]["path"] == A["sportarr"]["files"][1]["path"], s_na)
check("sportarr: an event not downloaded is not a missing-episode row (SKIP_MISSING_APPS)", not [f for f in F if f["app"] == "sportarr" and f["check"].startswith("MISSING")], [f["check"] for f in F if f["app"] == "sportarr"])
check("sonarr and radarr still find what they found alone (French episode, silent movie)", rows("sonarr", "WRONG_LANGUAGE") and rows("radarr", "NO_AUDIO"), [(f["app"], f["check"]) for f in F if f["app"] in ("sonarr", "radarr")])
odd = [(f["app"], k, f.get(k)) for f in F for k in ("title", "plain", "detail", "name", "library") if any(x in str(f.get(k)) for x in ("None", "undefined", "NaN", "[object"))]
check("no finding says None, undefined or NaN in its title, sentence, detail, name or library", not odd, odd[:4])
# ---- the page on this audit: the jsdom bot in world 'everyarr'
PG = os.path.join(TMP, "page"); os.makedirs(PG)
for n in ("state", "history", "settings", "trash"): json.dump(get(f"/api/{n}"), open(os.path.join(PG, n + ".json"), "w"))
json.dump({"case": "everyarr"}, open(os.path.join(PG, "edge.json"), "w"))
p = subprocess.run(["node", "ui_bot.js", os.path.join(ROOT, "ui.html"), PG], cwd=os.path.join(ROOT, "uibot"), capture_output=True, text=True, timeout=300)
print("\n".join("  bot: " + l for l in p.stdout.splitlines() if l.startswith("FAIL") or "everyarr" in l))
check("the page bot passes on this audit (world everyarr)", p.returncode == 0, "; ".join(l for l in p.stdout.splitlines() if l.startswith("FAIL"))[:300] or p.stderr[-300:])
finish()
