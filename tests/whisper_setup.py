"""#150 Whisper that is not set up is a quiet state, and Settings has a place for its address.
An outside install got "no Whisper endpoint answered (URLError(gaierror ...))" on every spoken-language check and a traceback from every timing
check: the built-in addresses are container names that only resolve on one server, and nothing on the page could change them.
Checked here, with a fake Whisper, a fake Bazarr and a fake Docker log reader on local ports, and a name lookup that only knows what the test says:
  1. where the address comes from, in order: Settings > the container > the usual container names when they resolve here > Bazarr's own Whisper
     provider > not set up. An install that relies on the usual names resolving keeps exactly the addresses it had, in the same order;
  2. the Settings box: one or more addresses, checked like the other settings, with the source said under it; Test answers like the other Tests;
  3. the jobs: not set up -> one plain sentence and status skipped; an address that does not answer -> "Whisper did not answer: ..."; never a traceback;
  4. the presses and the night queue nothing that could only fail; Setup, Settings, About, the jobs list and the rows say it in words;
  5. QA r7: addresses found here once are remembered, so a stopped Whisper container is "did not answer" (the night's checks wait and run again,
     nothing is marked checked), never "not set up"; a content check without Whisper never ends as "gave up" and runs again once Whisper is
     there; a Whisper that is busy past the limit is no failed job on Today; an address needs a host.
Run: python tests/whisper_setup.py   Exit 1 on failure."""
import json, os, socket, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); HERE = os.path.dirname(os.path.abspath(__file__))
T = tempfile.mkdtemp(prefix="auditarr-whisper-")
for k in ("SUBGEN_URLS", "WHISPER_URLS", "WHISPER_CONTAINERS", "DOCKER_API", "WHISPER_GPU_URL", "BAZARR_URL"): os.environ.pop(k, None)   # the defaults are what is tested
os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", BAZARR_APIKEY="", PLEX_TOKEN="", SONARR_APIKEY="", RADARR_APIKEY="")
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import audit, synthlib  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"), flush=True)
conn = audit.db(); audit.load_settings(conn)

# ---- the name lookup: the usual container names resolve only when a check says so; *.invalid never does (as in the issue)
REAL_GAI = socket.getaddrinfo; KNOWN = set()
def fake_gai(host, *a, **k):
    if host in KNOWN: return REAL_GAI("127.0.0.1", *a, **k)
    if host in ("whisper-router", "subgen-verify", "subgen", "dockersocket") or str(host).endswith(".invalid"): raise socket.gaierror(-2, "Name or service not known")
    return REAL_GAI(host, *a, **k)
socket.getaddrinfo = fake_gai
def world(names=(), bazarr=None, keep=False):
    """Which usual names resolve, and what the fake Bazarr says (None = Bazarr not connected). Clears every cache, and the addresses found before unless keep."""
    if audit._WS_MEM.get("saver"): audit._WS_MEM["saver"].join(10)   # the addresses found are written in the background
    if not keep: conn.execute("DELETE FROM kv WHERE k='whisper_seen'"); conn.commit(); audit._WS_MEM.update(loaded=False, urls=[], source="", ts=0.0)
    KNOWN.clear(); KNOWN.update(names); audit._RESOLVES.clear(); audit._BZ_WHISPER.clear(); audit._WL["ts"] = 0; W["bazarr"] = bazarr; W["bazarr_asks"] = 0
    audit.bazarr_conf = (lambda: (BASE + "/bazarr", "bzkey")) if bazarr is not None else (lambda: ("", None))

# ---- one local server: a Whisper (whisper-asr-webservice style), a subgen-style one, a page that is no Whisper, Bazarr, the Docker log reader
W = {"bazarr": None, "bazarr_asks": 0, "asr": 0}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, obj, ctype="application/json"):
        b = (json.dumps(obj) if ctype == "application/json" else obj).encode(); self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/whisper/openapi.json": return self.send(200, {"info": {"title": "Whisper Asr Webservice", "version": "1.9.1"}, "paths": {"/asr": {}, "/detect-language": {}}})
        if p == "/subgen/openapi.json": return self.send(404, {"detail": "Not Found"})
        if p == "/subgen/status": return self.send(200, {"version": "Subgen 2025.4"})
        if p.startswith("/notwhisper/"): return self.send(200, "<html><body>a router login page</body></html>", "text/html")
        if p == "/bazarr/api/system/settings":
            W["bazarr_asks"] += 1
            if self.headers.get("X-API-KEY") != "bzkey": return self.send(401, {})
            return self.send(200, W["bazarr"] or {})
        if p == "/containers/subgen/logs": return self.send(200, "[ Example Show S01E01 ]  42% | 500/1200 s [01:00<02:00, 8.33s/s] Jobs: 1 processing, 0 queued\n", "text/plain")
        return self.send(404, {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); self.rfile.read(n) if n else b""
        if self.path.startswith("/whisper/detect-language"): W["asr"] += 1; return self.send(200, {"detected_language": "japanese", "language_code": "ja"})
        if self.path.startswith("/whisper/asr"): W["asr"] += 1; return self.send(200, {"segments": [{"start": 1.0, "end": 2.0, "text": "hello"}]})
        return self.send(404, {})
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"; WHISPER = BASE + "/whisper"
def bz(endpoint, on=True): return {"general": {"enabled_providers": ["opensubtitlescom"] + (["whisperai"] if on else [])}, "whisperai": {"endpoint": endpoint, "timeout": 3600}}
def save(v):
    code, obj = audit.ui_settings_post(conn, {"set": {"WHISPER_URLS": v}} if v else {"reset": ["WHISPER_URLS"]}, "test"); return code, obj
def no_traceback(n0): return len(audit.ERRORS) == n0 and not os.path.exists(os.path.join(T, "errors.log"))

# ---- 1. where the address comes from
world()
check("nothing set, the usual names unknown here, no Bazarr: Whisper is not set up", audit.whisper_setup() == ([], ""), audit.whisper_setup())
wi = audit.whisper_info()
check("...and the page sentence says so in words", wi["set_up"] is False and wi["say"] == audit.SAY_WHISPER_NOT_SET_UP, wi)
world(names={"whisper-router", "subgen-verify", "subgen"})
check("an install whose usual container names resolve keeps all three addresses, in the same order, with nothing set (#150 compatibility)", audit.whisper_setup() == (audit.SUBGEN_DEFAULT, "names") and audit.SUBGEN_DEFAULT == ["http://whisper-router:9000", "http://subgen-verify:9000", "http://subgen:9000"], audit.whisper_setup())
world(names={"subgen"})
check("only the usual names that resolve are tried (a stopped container is left out)", audit.whisper_setup() == (["http://subgen:9000"], "names"), audit.whisper_setup())
world(names={"subgen"}, bazarr=bz("http://192.168.1.20:9000"))
check("the usual names that resolve come before Bazarr's address, so that install changes nothing", audit.whisper_setup() == (["http://subgen:9000"], "names") and W["bazarr_asks"] == 0, (audit.whisper_setup(), W["bazarr_asks"]))
world(bazarr=bz("http://192.168.1.20:9000/"))
check("no address set and the usual names unknown: Bazarr's own Whisper provider address is used", audit.whisper_setup() == (["http://192.168.1.20:9000"], "bazarr"), audit.whisper_setup())
audit.whisper_setup(); audit.whisper_setup()
check("...Bazarr is asked once, not on every look", W["bazarr_asks"] == 1, W["bazarr_asks"])
check("...and the page says where it came from", audit.whisper_info()["say"] == "Auditarr uses Whisper at http://192.168.1.20:9000, taken from Bazarr's Whisper provider.", audit.whisper_info()["say"])
world(bazarr=bz("http://127.0.0.1:9000"))
check("'localhost' in Bazarr's settings means Bazarr's own machine: its host takes the place", audit.whisper_setup()[0] == ["http://127.0.0.1:9000"], audit.whisper_setup())
check("...with Bazarr on another machine, that machine's address is used", audit.bazarr_side("http://localhost:9000", "http://192.168.1.30:6767/bazarr") == "http://192.168.1.30:9000"
      and audit.bazarr_side("http://whisper:9000", "http://192.168.1.30:6767") == "http://whisper:9000", audit.bazarr_side("http://localhost:9000", "http://192.168.1.30:6767/bazarr"))
world(bazarr=bz("http://192.168.1.20:9000", on=False))
check("Bazarr's Whisper provider switched off: its address is not used, Whisper is not set up", audit.whisper_setup() == ([], ""), audit.whisper_setup())
world(); audit.bazarr_conf = lambda: ("http://127.0.0.1:9/bazarr", "bzkey"); n0 = len(audit.ERRORS)
check("Bazarr down: not set up, no error, no traceback", audit.whisper_setup() == ([], "") and no_traceback(n0), (audit.whisper_setup(), audit.ERRORS[n0:]))
world(names={"subgen"}); real_sub = audit.SUBGEN_URLS; audit.SUBGEN_URLS = ["http://192.168.1.40:9000"]
check("SUBGEN_URLS on the container is used as given, before the usual names", audit.whisper_setup() == (["http://192.168.1.40:9000"], "container"), audit.whisper_setup())
audit.SUBGEN_URLS = real_sub
world(names={"whisper-router", "subgen-verify", "subgen"}, bazarr=bz("http://192.168.1.20:9000"))
code, obj = save("http://192.168.1.50:9000/, http://192.168.1.51:9000")
check("an address saved in Settings comes first, before the usual names and Bazarr", code == 200 and audit.whisper_setup() == (["http://192.168.1.50:9000", "http://192.168.1.51:9000"], "settings"), (code, obj, audit.whisper_setup()))
check("...stored the way the other settings are: one tidy line", audit.SETTINGS.get("WHISPER_URLS") == "http://192.168.1.50:9000,http://192.168.1.51:9000", audit.SETTINGS.get("WHISPER_URLS"))
save("")
check("emptied again: back to the usual names", audit.whisper_setup()[1] == "names" and "WHISPER_URLS" not in audit.SETTINGS, audit.whisper_setup())

# ---- 2. the Settings box and its Test
def refused(v):
    try: audit.validate_setting("WHISPER_URLS", v); return False
    except ValueError as e: return "is not a web address" in str(e)
check("the box takes several addresses, with commas or spaces, and tidies them", audit.validate_setting("WHISPER_URLS", " http://a:9000/ ,http://b:9000  http://a:9000") == "http://a:9000,http://b:9000")
check("...an empty box is fine (it means: use what Bazarr has)", audit.validate_setting("WHISPER_URLS", "  ") == "")
check("...a name without http:// or a file path is refused in words", refused("subgen:9000") and refused("file:///etc/passwd") and refused("http://a:9000,ftp://b"))
check("...and an address with no host, or a port that is no number (QA r7 L8)", refused("http://:9000") and refused("http://a:90x0") and refused("https://:443/x"))
world(bazarr=bz("http://192.168.1.20:9000")); it = next((i for i in audit.ui_settings_get()["items"] if i["name"] == "WHISPER_URLS"), None)
check("Settings lists the Whisper address as a setting of its own kind, empty by default", it is not None and it["kind"] == "urls" and it["value"] == "" and it["default"] == "", it)
check("...with the address in use and where it came from under the box", it is not None and it.get("notes") == ["Auditarr uses Whisper at http://192.168.1.20:9000, taken from Bazarr's Whisper provider."], it and it.get("notes"))
world()
t = audit.test_connection("whisper", WHISPER, "")
check("Test: a Whisper service answers with its name and version", t["ok"] and t["name"] == "Whisper Asr Webservice 1.9.1", t)
t = audit.test_connection("whisper", BASE + "/subgen", "")
check("Test: subgen (no description page, a status page) answers too", t["ok"] and "Subgen" in t["name"], t)
t = audit.test_connection("whisper", BASE + "/notwhisper", "")
check("Test: a page that is not Whisper is not taken for it", not t["ok"] and t["error"] == "The address answers, but not as Whisper.", t)
t = audit.test_connection("whisper", "http://whisper-nowhere.invalid:9000", "")
check("Test: a name that cannot be found says so, in words (the issue's error)", not t["ok"] and t["error"] == "That host name cannot be found." and "Errno" not in json.dumps(t), t)
t = audit.test_connection("whisper", f"http://whisper-nowhere.invalid:9000,{WHISPER}", "")
check("Test: several addresses - ok when one answers, and the one that does not is named", t["ok"] and "whisper-nowhere.invalid" in t.get("note", ""), t)
t = audit.test_connection("whisper", "", "")
check("Test with the box empty and nothing set up: 'not set up' and what to type", not t["ok"] and t.get("unset") and t["error"] == "Whisper is not set up." and t["fix"] == audit.SAY_WHISPER_HOW, t)
save(WHISPER); t = audit.test_connection("whisper", "", "")
check("Test with the box empty tests the address in use", t["ok"] and t["urls"] == [WHISPER], t)
save("")
check("a raw socket error reads the same as through the web (the issue's gaierror)", audit.whisper_why(socket.gaierror(-2, "Name or service not known")) == "That host name cannot be found."
      and str(audit.WhisperDown(socket.gaierror(-2, "Name or service not known"))) == "Whisper did not answer: That host name cannot be found.")
t = audit.test_connection("whisper", "http://:9000", "")
check("Test: an address with no host is no web address (QA r7 L8)", not t["ok"] and t["error"] == "That is not a web address.", t)
world(bazarr=bz("http://:9000"))
check("...nor is it taken from Bazarr", audit.whisper_setup() == ([], ""), audit.whisper_setup())
world()

# ---- 3. the jobs
MEDIA = synthlib.make(os.path.join(T, "tv", "Example Show", "Example Show - S01E01.mkv"), seconds=200, alang="eng")
open(os.path.splitext(MEDIA)[0] + ".en.srt", "w").write("\n\n".join(f"{i + 1}\n00:{(i * 5) // 60:02d}:{(i * 5) % 60:02d},000 --> 00:{(i * 5 + 2) // 60:02d}:{(i * 5 + 2) % 60:02d},000\nline {i}" for i in range(38)) + "\n")
def last(kind): r = conn.execute("SELECT result FROM action WHERE kind=? ORDER BY rowid DESC LIMIT 1", (kind,)).fetchone(); return r[0] if r else ""
JOB = dict(type="subsync", app="sonarr", fid=11, path=MEDIA, label="Example Show S01E01", actor="nightly")
world(); n0 = len(audit.ERRORS)
res = audit._subsync_job(dict(JOB))
check("timing check, Whisper not set up: one plain sentence on the job, nothing else", last("subsync") == audit.SAY_WHISPER_OFF, last("subsync"))
check("...the job ends as skipped, not failed, with no traceback", res == "skipped" and no_traceback(n0), (res, audit.ERRORS[n0:]))
check("...and it is not a failed job anyone is asked to retry", not [j for j in audit.failed_jobs(conn) if j["kind"] == "subsync"], audit.failed_jobs(conn))
save("http://whisper-nowhere.invalid:9000"); n0 = len(audit.ERRORS)
res = audit._subsync_job(dict(JOB))
NOANSWER = "Whisper did not answer: That host name cannot be found. " + audit.SAY_WHISPER_LATER
check("timing check, the address cannot be found (#150 as reported): 'Whisper did not answer' in words", last("subsync") == NOANSWER, last("subsync"))
check("...the job is skipped, with no traceback in Recent errors", res == "skipped" and no_traceback(n0), (res, audit.ERRORS[n0:]))
check("...and no failed job on Today (QA r7 L7: Whisper's trouble, not the file's)", not [j for j in audit.failed_jobs(conn) if j["kind"] == "subsync"], audit.failed_jobs(conn))
for e_, why_ in ((audit.WhisperDown(TimeoutError("timed out")), "That address did not answer in time."), (audit.urllib.error.URLError(TimeoutError("timed out")), "That address did not answer in time.")):
    real_ssc = audit.subtitle_sync_check; audit.subtitle_sync_check = lambda path, e_=e_: (_ for _ in ()).throw(e_); n0 = len(audit.ERRORS)
    try: res = audit._subsync_job(dict(JOB))
    finally: audit.subtitle_sync_check = real_ssc
    check(f"a timing check where Whisper was busy past the limit ({type(e_).__name__}): did not answer in time, runs again later, skipped, not on Today (QA r7 L7)",
          last("subsync") == f"Whisper did not answer: {why_} {audit.SAY_WHISPER_LATER}" and res == "skipped" and no_traceback(n0) and not [j for j in audit.failed_jobs(conn) if j["kind"] == "subsync"], (last("subsync"), res))
res = audit._subsync_job(dict(JOB, actor="test", pressed=True, prio=3))
check("QA r8 N7: a pressed timing check Whisper did not answer says to press again: nothing runs it again by itself", last("subsync") == "Whisper did not answer: That host name cannot be found. " + audit.SAY_WHISPER_PRESS_AGAIN
      and "runs again" not in last("subsync") and res == "skipped", last("subsync"))
LJOB = dict(type="langdetect", finding="nofinding", app="sonarr", fid=11, path=MEDIA, label="Example Show S01E01", actor="nightly")
save(""); n0 = len(audit.ERRORS)
res = audit._langdetect_job(dict(LJOB))
check("spoken-language check, Whisper not set up: the sentence, skipped, no traceback", last("langdetect") == audit.SAY_WHISPER_OFF and res == "skipped" and no_traceback(n0), (last("langdetect"), res))
save("http://whisper-nowhere.invalid:9000"); n0 = len(audit.ERRORS)
res = audit._langdetect_job(dict(LJOB))
check("spoken-language check, the address cannot be found: in words, no Python error, no traceback, skipped", last("langdetect") == NOANSWER and res == "skipped" and no_traceback(n0), (last("langdetect"), res, audit.ERRORS[n0:]))
res = audit._langdetect_job(dict(LJOB, actor="test", pressed=True, prio=3))
check("QA r8 N7: ...a pressed spoken-language check: the same, press again", last("langdetect").endswith(audit.SAY_WHISPER_PRESS_AGAIN) and res == "skipped", last("langdetect"))
save(WHISPER); a0 = W["asr"]
check("an address saved in Settings is the one the checks listen through", audit.detect_audio_language(MEDIA) == ("jpn", "Whisper heard Japanese") and W["asr"] == a0 + 1, W["asr"] - a0)
save("")
check("content check: three samples that stop at Whisper decide nothing, so the check runs again once Whisper is there", audit.no_dialogue([audit.WhisperOff()] * 3) == "inconclusive - Whisper is not set up"
      and audit.no_dialogue([audit.WhisperDown(TimeoutError())] * 3) == "inconclusive - Whisper did not answer" and audit.no_dialogue([audit.WhisperOff()]) == "inconclusive - no usable dialogue"
      and "inconclusive - Whisper is not set up".startswith(audit.NO_VERDICT) and not "inconclusive - no usable dialogue".startswith(audit.NO_VERDICT))
check("...and the row says it in words", audit.plain_sentence("TITLE_MISMATCH", "low", "Example Show S01E01", "[verified 10:00: inconclusive - Whisper is not set up] || embedded title 'x' does not match 'y'", "sonarr") == audit.SAY_VERIFY_NO_WHISPER)

# ---- 4. presses, the night, and what the pages say
world()
conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES('w1','sonarr',11,'UND_AUDIO_NO_SUBS','low','Example Show S01E01',?,?,?,?)",
             (MEDIA, "audio language untagged, no subtitles anywhere", time.time(), time.time()))
conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES('w2','sonarr',11,'SUBS_OUT_OF_SYNC','medium','Example Show S01E01',?,?,?,?)",
             (MEDIA, "external 'x.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:/x.en.srt", time.time(), time.time())); conn.commit()
check("'Detect the language' with no Whisper: refused at once, in words, nothing queued", audit.ui_act(conn, {"id": "w1", "action": "langdetect"}, "test") == (400, {"error": audit.SAY_WHISPER_PRESS}))
check("'Check again' (subtitle timing) with no Whisper: the same", audit.ui_act(conn, {"id": "w2", "action": "subsync"}, "test") == (400, {"error": audit.SAY_WHISPER_PRESS}))
real_apps, real_api = audit.arr_apps, audit.api; q0 = conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
audit.arr_apps = lambda: {"sonarr": ("http://sonarr.invalid", "k", "series")}
audit.api = lambda base, key, path, *a, **k: [dict(id=1, title="Example Show")] if path == "series" else [dict(id=5, episodeFileId=11, seasonNumber=1, episodeNumber=1)] if path.startswith("episode?") else [dict(id=11, path=MEDIA)]
check("timing checks for a whole show with no Whisper: refused in words, nothing queued", audit.ui_subsync(conn, {"show": "Example Show"}, "test") == (400, {"error": audit.SAY_WHISPER_OFF}) and conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == q0)
audit.arr_apps, audit.api = real_apps, real_api
for k in ("AUTO_SUBSYNC", "AUTO_AUDIO_LANG"): audit.SETTINGS[k] = "on"
q0 = conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
n_sync = audit.do_auto_subsync(conn, {}, [dict(app="sonarr", fid=11, path=MEDIA, label="Example Show S01E01")]); n_lang = audit.do_auto_audiolang(conn)
check("the night queues no timing or spoken-language checks while Whisper is not set up", n_sync == 0 and n_lang == 0 and conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == q0, (n_sync, n_lang))
plan = []; audit.do_auto_subsync(conn, {}, None, plan=plan)
check("...and Tonight's plan does not promise them", plan == [], plan)
save(WHISPER); plan = []; audit.do_auto_subsync(conn, {}, None, plan=plan)
check("...with an address, they are planned again", len(plan) == 1, plan)
save("")
eng = (audit.whisper_live(), audit._WL["engine"])[1]
check("jobs list and header: no engine named, the not-set-up sentence instead", eng["set_up"] is False and eng["active"] == "" and eng["note"] == audit.SAY_WHISPER_NOT_SET_UP, eng)
check("...and the usual container names this network does not know show no 'no live info' errors", audit._WL["data"] == [], audit._WL["data"])
real_api = audit.DOCKER_API; audit.DOCKER_API = f"http://dockersocket:{srv.server_address[1]}"; world(names={"dockersocket", "subgen"})
live = audit.whisper_live()
check("where the usual names do resolve, the Whisper containers' progress is read as before (WHISPER_CONTAINERS left unset)", [(x["container"], x.get("pct")) for x in live] == [("subgen", 42)], live)
audit.DOCKER_API = real_api; world()
check("About says it in its table, Setup above the connections", audit.about_info(conn=conn)["whisper"]["say"] == audit.SAY_WHISPER_NOT_SET_UP and audit.ui_setup(conn)["whisper"]["set_up"] is False)
save(WHISPER)
check("...and with an address, which one and where it came from", audit.about_info(conn=conn)["whisper"]["say"] == f"Auditarr uses Whisper at {WHISPER}, saved in Settings.", audit.about_info(conn=conn)["whisper"])
save("")

# ---- 5. QA r7 M4: found here once, then stopped (a backup, an update): Whisper did not answer, it is not "not set up"
ITEM = dict(app="sonarr", fid=12, path=MEDIA, label="Example Show S01E02")
world(names={"whisper-router", "subgen-verify", "subgen"}); audit.whisper_setup(); audit._WS_MEM["saver"].join(10)
stored = json.loads((conn.execute("SELECT v FROM kv WHERE k='whisper_seen'").fetchone() or ["{}"])[0])
check("the usual names, once found, are kept in Auditarr's own database", stored.get("urls") == audit.SUBGEN_DEFAULT and stored.get("source") == "names", stored)
world(names={"subgen"}, keep=True); audit.whisper_setup()
check("...one of them stopped: the others are used, and all three are still kept", audit.whisper_setup() == (["http://subgen:9000"], "names") and audit.whisper_seen()["urls"] == audit.SUBGEN_DEFAULT, audit.whisper_seen())
world(keep=True)   # every Whisper container stopped: Docker's name service no longer knows them
check("all of them stopped: the same addresses, Whisper is down for now, not 'not set up'", audit.whisper_setup() == (audit.SUBGEN_DEFAULT, "earlier") and audit.whisper_down(), audit.whisper_setup())
wi = audit.whisper_info()
check("...Setup, Settings and About say it did not answer and that the checks wait", wi["set_up"] and wi["down"] and wi["say"] == audit.SAY_WHISPER_DOWN_NOW.format(urls=", ".join(audit.SUBGEN_DEFAULT)), wi)
eng = (audit.whisper_live(), audit._WL["engine"])[1]
check("...the jobs list too, with no engine named in the header", eng["down"] and eng["set_up"] and eng["active"] == "" and eng["note"] == wi["say"], eng)
audit._WS_MEM["saver"].join(10); audit._WS_MEM.update(loaded=False, urls=[], source="", ts=0.0)   # a restart
check("...also after a restart: read back from the database", audit.whisper_setup() == (audit.SUBGEN_DEFAULT, "earlier"), audit.whisper_setup())
check("...a press is not refused as 'not set up'", audit.ui_act(conn, {"id": "w1", "action": "langdetect"}, "test")[0] == 200)
pressed = conn.execute("SELECT count(*) FROM jobs WHERE status='queued' AND job LIKE '%\"finding\": \"w1\"%'").fetchone()[0]
audit.SETTINGS["AUTO_AUDIO_LANG"] = "on"; pl = []; audit.do_auto_audiolang(conn, plan=pl)
check("QA r8 M1: the press queued a spoken-language check, so the night does not queue a second one for that row (nor plan it)", pressed == 1 and pl == [], (pressed, pl))
conn.execute("UPDATE jobs SET status='skipped' WHERE status='queued'"); conn.commit()   # the press ran (the worker marks it)
q0 = conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
n_sync = audit.do_auto_subsync(conn, {}, [ITEM]); n_lang = audit.do_auto_audiolang(conn)
check("the night still queues its timing and spoken-language checks (the earlier 'Whisper did not answer' and 'not set up' results did not count as checked)",
      n_sync == 1 and n_lang == 1 and conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == q0 + 2, (n_sync, n_lang))
def waiting(): return sorted((j["type"], j.get("actor")) for j in audit.jobs_waiting(conn, "subsync") + audit.jobs_waiting(conn, "langdetect"))
for night_ in range(3): more_ = (audit.do_auto_subsync(conn, {}, [ITEM]), audit.do_auto_audiolang(conn))
check("QA r8 M1: Whisper stays down three more nights: the checks already waiting are not queued again (was 4 more a night, held for ever)",
      more_ == (0, 0) and conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == q0 + 2 and waiting() == [("langdetect", "nightly"), ("subsync", "nightly")], (more_, waiting()))
conn.execute("UPDATE jobs SET status='running' WHERE status='queued' AND job LIKE '%\"type\": \"subsync\"%'"); conn.commit()
check("...nor while one of them is running", audit.do_auto_subsync(conn, {}, [ITEM]) == 0)
conn.execute("UPDATE jobs SET status='queued' WHERE status='running'"); conn.commit()
pile = [dict(type="subsync", app="sonarr", fid=12, path=MEDIA, label="Example Show S01E02", actor="nightly")] * 3 + [dict(type="langdetect", finding="w1", app="sonarr", fid=11, path=MEDIA, label="Example Show S01E01", actor="nightly")] * 3 \
    + [dict(type="subsync", app="sonarr", fid=12, path=MEDIA, label="Example Show S01E02", actor="test", pressed=True, prio=3), dict(type="subsync", app="sonarr", fid=13, path=MEDIA, label="Example Show S01E03", actor="nightly")]
for j_ in pile: conn.execute("INSERT INTO jobs(ts, job, status) VALUES(?,?,'queued')", (time.time(), json.dumps(j_)))
conn.execute("INSERT INTO jobs(ts, job, status) VALUES(?,?,'done')", (time.time(), json.dumps(pile[0]))); conn.commit()
audit.requeue_jobs(); left_ = conn.execute("SELECT job FROM jobs WHERE status='queued' ORDER BY id").fetchall()
left_ = sorted((j["type"], j.get("fid"), j.get("actor"), j.get("prio", 5)) for j in (json.loads(r[0]) for r in left_))
check("QA r8 M1: on start, a pile-up the night queued before the update shrinks to one check per file (the press kept as the most urgent), other files untouched",
      left_ == [("langdetect", 11, "nightly", 5), ("subsync", 12, "test", 3), ("subsync", 13, "nightly", 5)], left_)
check("...done jobs and their history are left alone", conn.execute("SELECT count(*) FROM jobs WHERE status='done'").fetchone()[0] >= 1)
check("...and a second start changes nothing", (audit.requeue_jobs(), conn.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0])[1] == 3)
conn.execute("UPDATE jobs SET status='skipped' WHERE status='queued'"); conn.commit()   # as if the worker had run them all (Whisper down: skipped)
check("...and they wait in line until Whisper is back; a press, a content check and a retry do not wait", audit.job_waits(dict(type="subsync")) == audit.SAY_WHISPER_WAIT and audit.job_waits(dict(type="langdetect", prio=5)) == audit.SAY_WHISPER_WAIT
      and audit.job_waits(dict(type="subsync", pressed=True)) == "" and audit.job_waits(dict(type="verify")) == "" and audit.job_waits(dict(type="langdetect", prio=2)) == "")
n0 = len(audit.ERRORS); res = audit._subsync_job(dict(JOB, fid=12, label="Example Show S01E02"))
check("a timing check that runs while it is down: 'did not answer' in words, skipped, no failed job, no traceback", last("subsync") == NOANSWER and res == "skipped" and no_traceback(n0)
      and not [j for j in audit.failed_jobs(conn) if j["kind"] == "subsync"], (last("subsync"), res))
pl = []; audit.do_auto_subsync(conn, {}, [ITEM], plan=pl)
check("...nothing was marked checked: the night picks the file again", [x["label"] for x in pl] == ["Example Show S01E02"], pl)
res = audit._langdetect_job(dict(LJOB, finding="w1"))
pl = []; audit.do_auto_audiolang(conn, plan=pl)
check("a spoken-language check that runs while it is down: the same words, skipped, and not 30 days without a retry", last("langdetect") == NOANSWER and res == "skipped" and [x["label"] for x in pl] == ["Example Show S01E01"], (last("langdetect"), res, pl))
world(names={"whisper-router", "subgen-verify", "subgen"}, keep=True)
check("back again: in use, nothing waits", audit.whisper_setup() == (audit.SUBGEN_DEFAULT, "names") and not audit.whisper_info()["down"] and audit.job_waits(dict(type="subsync")) == "")
world(keep=True); conn.execute("UPDATE kv SET v=? WHERE k='whisper_seen'", (json.dumps(dict(urls=audit.SUBGEN_DEFAULT, source="names", ts=time.time() - 31 * 86400)),)); conn.commit(); audit._WS_MEM["loaded"] = False
check(f"not found for {audit.WHISPER_FORGET_DAYS} days: forgotten, Whisper is not set up", audit.whisper_setup() == ([], "") and audit.whisper_info()["say"] == audit.SAY_WHISPER_NOT_SET_UP, audit.whisper_setup())
world(bazarr=bz("http://192.168.1.20:9000")); audit.whisper_setup(); world(keep=True)
wi = audit.whisper_info()
check("Bazarr's Whisper address, once found, is still used while Bazarr does not answer", audit.whisper_setup() == (["http://192.168.1.20:9000"], "earlier") and not wi["down"]
      and wi["say"] == "Auditarr uses Whisper at http://192.168.1.20:9000, found here before.", wi)
world()
check("an install that never had a working address is the only one that is 'not set up'", audit.whisper_setup() == ([], "") and not audit.whisper_down())

# ---- QA r7 L4: a content check that stopped at Whisper waits for it, never ends as 'gave up', and runs again once Whisper is there
conn.execute("DELETE FROM fixfail"); conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES('w3','sonarr',11,'TITLE_MISMATCH','low','Example Show S01E01',?,?,?,?)",
             (MEDIA, "embedded title 'x' does not match 'y'", time.time(), time.time())); conn.commit()
VJOB = dict(type="verify", finding="w3", app="sonarr", fid=11, path=MEDIA, parent_id=1, ep_ids=[5], label="Example Show S01E01", actor="nightly")
real_vc = audit.verify_content; audit.verify_content = lambda *a: ("inconclusive - Whisper is not set up", "15%: sample failed: " + audit.SAY_WHISPER_OFF)
try:
    for _ in range(audit.GIVE_UP_AFTER + 2): audit._verify_job(dict(VJOB))
finally: audit.verify_content = real_vc
check("content check, Whisper not set up, five nights running: never 'gave up', no failed job, it waits for Whisper", not audit.gave_up(conn) and audit.fix_wait(conn, "verify", MEDIA) == "waiting for Whisper"
      and not [j for j in audit.failed_jobs(conn) if j["kind"] == "verify"] and not conn.execute("SELECT 1 FROM verdict WHERE finding='w3'").fetchone(), conn.execute("SELECT * FROM fixfail").fetchall())
save(WHISPER)
check("...once Whisper is set up, the night checks it again", audit.fix_wait(conn, "verify", MEDIA) is None)
save(""); audit.whisper_wait(conn, "verify", MEDIA, "inconclusive - Whisper did not answer")
check("...when Whisper did not answer, it waits a day and then runs again, still never 'gave up'", audit.fix_wait(conn, "verify", MEDIA) == "waiting for Whisper"
      and audit.fix_wait(conn, "verify", MEDIA, now=time.time() + 86401) is None and not audit.gave_up(conn))
t1 = time.time(); audit.fix_failed(conn, "verify", MEDIA, "ERROR x", now=t1 - 3 * 86400); audit.fix_failed(conn, "verify", MEDIA, "ERROR x", now=t1 - 86400); audit.whisper_wait(conn, "verify", MEDIA, "inconclusive - Whisper did not answer", now=t1)
check("...and its earlier failed tries are kept as they were", conn.execute("SELECT tries FROM fixfail WHERE kind='verify' AND path=?", (MEDIA,)).fetchone()[0] == 2)
w1_, w2_ = audit.fix_wait(conn, "verify", MEDIA, now=t1 + 3600), audit.fix_wait(conn, "verify", MEDIA, now=t1 + 86401)
r_ = conn.execute("SELECT tries, last, error FROM fixfail WHERE kind='verify' AND path=?", (MEDIA,)).fetchone()
check("QA r8 N6: the Whisper day is over: the two failed tries and their back-off go on (3 days after the second one), not a fresh start at 0",
      w1_ == "waiting for Whisper" and w2_ == "waiting after 2 failed tries" and r_ and r_[0] == 2 and abs(r_[1] - (t1 - 86400)) < 1 and r_[2] == audit.AFTER_WHISPER_WAIT, (w1_, w2_, r_))
check("...it runs once that back-off is over, and one more failure is the third: gave up", audit.fix_wait(conn, "verify", MEDIA, now=t1 + 2 * 86400 + 1) is None
      and audit.fix_failed(conn, "verify", MEDIA, "ERROR x", now=t1 + 2 * 86400) == audit.GIVE_UP_AFTER and [g[0] for g in audit.gave_up(conn)] == ["verify"], audit.gave_up(conn))
conn.execute("DELETE FROM fixfail"); audit.fix_failed(conn, "verify", MEDIA, "ERROR x", now=t1 - 2 * 86400)
audit.whisper_wait(conn, "verify", MEDIA, "inconclusive - Whisper did not answer", now=t1); audit.whisper_wait(conn, "verify", MEDIA, "inconclusive - Whisper did not answer", now=t1 + 86401)
check("...a second wait keeps the time of the real try too (not the time of the wait)", conn.execute("SELECT tries, last FROM fixfail WHERE kind='verify' AND path=?", (MEDIA,)).fetchone() == (1, t1 - 2 * 86400))
conn.execute("UPDATE fixfail SET error='inconclusive - Whisper did not answer', tries=0, last=?", (t1,))   # a row from before r8: no ' @time', no failed tries
check("...a waiting row written before this update still waits its day from the time it was written, then goes", audit.fix_wait(conn, "verify", MEDIA, now=t1 + 3600) == "waiting for Whisper"
      and audit.fix_wait(conn, "verify", MEDIA, now=t1 + 86401) is None and not conn.execute("SELECT 1 FROM fixfail").fetchone())
conn.execute("DELETE FROM fixfail"); conn.commit()
check("nothing in this test wrote a traceback", no_traceback(0), audit.ERRORS[:2])
# last, because it writes to Recent errors on purpose: QA r7 L7 - a missing ffmpeg is not "the file could not be read", nor Whisper's fault
real_ssc = audit.subtitle_sync_check; audit.subtitle_sync_check = lambda path: (_ for _ in ()).throw(FileNotFoundError(2, "No such file or directory", "ffmpeg"))
try: audit._subsync_job(dict(JOB))
finally: audit.subtitle_sync_check = real_ssc
check("a timing check that cannot start ffmpeg is not reported as Whisper's trouble or as an unreadable file", not last("subsync").startswith("Whisper") and "could not be read" not in last("subsync"), last("subsync"))

srv.shutdown(); conn.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
