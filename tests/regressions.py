"""Regression corpus (Q11): one replayable case per real incident. Each function reproduces the exact input that bit us and
asserts the behaviour we fixed. Add a case whenever a bug is fixed; never delete one.
Run: python tests/regressions.py   Exit 1 on failure."""
import datetime, json, os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="auditarr-reg-"); os.environ["CONFIG_DIR"] = TMP; os.environ["REPORT_DIR"] = os.path.join(TMP, "reports"); os.makedirs(os.environ["REPORT_DIR"])
os.environ["LOCK_DIR"] = os.path.join(TMP, "locks")   # never the default beside /data/media (a machine running the stack test has one)
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:200]}]"))
def regrabs_answered(*a):   # QA r4 L11: on these audits the app answered in full and lists no file for the title
    audit.NOFILE.setdefault("sonarr", {}); return audit.check_regrabs(*a)

# 2026-11-10: Bazarr's history 'timestamp' is prose ("7 minutes ago"); comparing it to a float raised TypeError and Whisper jobs never completed
def bazarr_ts(row):
    for v, fmt in ((row.get("parsed_timestamp"), "%m/%d/%y %H:%M:%S"), (row.get("timestamp"), None)):
        if v is None: continue
        try: return datetime.datetime.strptime(str(v), fmt).timestamp() if fmt else float(v)
        except (TypeError, ValueError): continue
    return 0
try:
    t = bazarr_ts({"timestamp": "7 minutes ago", "parsed_timestamp": "11/10/26 18:27:11"}); check("bazarr history: prose timestamp falls back to parsed_timestamp", abs(t - datetime.datetime(2026, 11, 10, 18, 27, 11).timestamp()) < 1, t)
    check("bazarr history: garbage in both fields -> 0, no exception", bazarr_ts({"timestamp": "yesterday", "parsed_timestamp": "n/a"}) == 0)
    src = open(os.path.join(ROOT, "audit.py")).read(); check("whisper worker reads parsed_timestamp, not the prose field", "parsed_timestamp" in src and 'r.get("provider") == "whisperai" and _ts(r)' in src)
except Exception as e: check("bazarr timestamp case runs", False, repr(e))

# 2026-11-10: self-test picked any check starting with MISSING_ (MISSING_FILE has a real file id) and judged re-grab refusal wrongly
st = open(os.path.join(ROOT, "tests", "selftest.py")).read()
check("self-test picks a missing-item finding, never MISSING_FILE", '("MISSING_EPISODE", "MISSING_MOVIE", "MISSING_SCENE")' in st and 'startswith("MISSING_")' not in st)

# 2026-11-10: the verified-content sentence fell through when the verdict carried extra words ("CONTENT MATCHES S01E02 (3/3 samples)")
s1 = audit.plain_sentence("TITLE_MISMATCH", "low", "Show S01E02", "[verified 14:24: CONTENT MATCHES S01E02 (3/3 samples)] || embedded title 'x'", "sonarr")
check("verified verdict with extra words still maps to the plain sentence", s1.startswith("Checked: the dialogue matches"), s1)
s2 = audit.plain_sentence("RUNTIME_LONG", "medium", "Show S01E02", "[verified 15:00: inconclusive (leaning S01E07, arr says S01E09)] || file 48 min", "sonarr")
check("inconclusive verdict gets an honest sentence, not raw text", s2.startswith("Checked, but the result was inconclusive"), s2)

# 2026-11-11: the settings save response and the Actions log echoed API keys in clear
conn = audit.db(); audit.load_settings(conn)
code, obj = audit.ui_settings_post(conn, {"set": {"SONARR_APIKEY": "topsecretvalue99"}}, "test")
acts = [r[0] for r in conn.execute("SELECT result FROM action WHERE kind='settings'")]
check("saving an API key never echoes it", code == 200 and "topsecretvalue99" not in json.dumps(obj) and not any("topsecretvalue99" in a for a in acts), (obj.get("saved"), acts[-1:] ))
check("settings list masks the key", all(not i["value"] or i["value"].startswith("••••") for i in audit.ui_settings_get()["items"] if i["kind"] == "secret"))

# 2026-11-11: staging copies ran the real job queue and the accept-language pass; JOBS=off must make the worker record jobs without running them
os.environ["JOBS"] = "off"
try:
    audit.enqueue(dict(type="verify", finding="x", app="sonarr", fid=1, path="/nope", label="Show S01E01", actor="test")); time.sleep(1.5)
    st_ = conn.execute("SELECT status FROM jobs ORDER BY id DESC LIMIT 1").fetchone(); check("JOBS=off: queued job is recorded as skipped, not run", st_ and st_[0] in ("skipped", "queued"), st_)
finally: os.environ.pop("JOBS", None)

# 2026-11-11: orphan scan flagged a file the arr imported two minutes after the listing; the end-of-run re-check must consult the arr live
check("orphan re-check against the arr exists in the run", "arr_has_now(full)" in open(os.path.join(ROOT, "audit.py")).read())

# 2026-11-11: a deploy swapped the container while a 6-file MP4 rewrite was in flight; /health must expose busy so the deploy script waits
h = audit.health_info(); check("health reports an in-flight counter for the deploy script", "busy" in h and isinstance(h["busy"], int), h.get("busy"))

# 2026-11-11: fuzzer - arr media info with an unparseable runTime crashed the whole check; None episode titles crashed TITLE_MISMATCH
check("hms('abc') is None, not an exception", audit.hms("abc") is None and audit.hms("0:42:00") == 2520)
it = dict(app="sonarr", kind="series", fid=1, parent_id=1, label="S S01E01", path="/data/x.mkv", size=1, orig="eng", intent=audit.intent_from_tags([]), title="Alpha Show Title", season=1, ep_titles=[None], quality={}, mi={}, expected=0, expected_lo=0, date_added=None, ep_ids=[1], n_eps=1, series_type=None, edge=False, slug="s", monitored=True,
          probe={"streams": [{"codec_type": "video", "codec_name": "h264"}, {"codec_type": "audio", "tags": {"language": "eng"}}], "format": {"tags": {"title": "Completely Different Episode Name"}}}, probe_ok=True, disk_size=1, mtime=0)
try: codes = {c for c, _, _ in audit.check(it, set(), set())}; check("None episode title does not crash TITLE_MISMATCH", "TITLE_MISMATCH" in codes, codes)
except Exception as e: check("None episode title does not crash TITLE_MISMATCH", False, repr(e))

# 2026-11-11: a 6-file batch killed mid-way left a .fixtag.tmp file; the MP4 path must verify the swapped file and roll back otherwise (S7)
src = open(os.path.join(ROOT, "audit.py")).read(); check("MP4 rewrite verifies the swapped file against the verified copy (S7)", "sample_hash(path) != sig_tmp" in src and "original put back" in src)

# 2026-11-11: Verify refused movies ("verify supports series episodes only"); S1 compares a movie's dialogue with its synopsis instead
src = open(os.path.join(ROOT, "audit.py")).read(); check("content verification covers movies (S1)", "def verify_movie(" in src and "verify supports series episodes only" not in src)
# 2026-11-11: a viewer cookie must beat the 'container itself is admin' rule, or the viewer gate cannot be tested (and a viewer on the host would be an admin)
check("viewer cookie is checked before the localhost shortcut", src.index('u = session_user(conf, self.headers.get("Cookie"))') < src.index('if ip in ("127.0.0.1", "::1"): return True, "local", "admin"'))

# 2026-11-12: the first audit with Sportarr raised 36 "unknown language, no subtitles" rows for sports events and AUTO_WHISPER would have queued AI subtitles for each
check("sports are skipped by the language checks by default", "sportarr" in audit.SKIP_LANG_APPS and "sportarr" in audit.SKIP_RUNTIME_APPS, audit.SKIP_LANG_APPS)
src_lang = open(os.path.join(ROOT, "audit.py")).read()
check("the language block (NO_SUBS, UND_AUDIO_NO_SUBS, DUB_ONLY) sits behind SKIP_LANG_APPS", src_lang.index("if app not in SKIP_LANG_APPS and (a or mi):") < src_lang.index('F("UND_AUDIO_NO_SUBS"'))

# 2026-11-12: "Download a better copy" on part 3 of a Sportarr event failed with "no episode ids for this file": Sportarr links the event to part 1 only
ev = [{"id": 26, "seasonNumber": 2026, "episodeNumber": 32, "episodeFileId": 34, "hasFile": True}, {"id": 27, "seasonNumber": 2026, "episodeNumber": 33, "episodeFileId": 0, "hasFile": False}]
by_file = {34: [ev[0]]}
check("a Sportarr part file finds its event by season and number", [e["id"] for e in audit.eps_for_file({"id": 36, "seasonNumber": 2026, "episodeNumber": 32}, by_file, ev)] == [26])
check("the linked part still uses the link", [e["id"] for e in audit.eps_for_file({"id": 34, "seasonNumber": 2026, "episodeNumber": 32}, by_file, ev)] == [26])
check("a Sonarr file record (no episodeNumber) never guesses", audit.eps_for_file({"id": 99, "seasonNumber": 2026}, by_file, ev) == [])

# 2026-11-12: Sportarr reported episodeFileCount 0 for a series holding 29 files (145 GB); Auditarr skipped its file list and called all 29 "Unknown file" with Move to trash offered
check("a series with size on disk but a zero file count is still read", audit.series_has_files({"statistics": {"episodeFileCount": 0, "sizeOnDisk": 145170807220}}))
check("a truly empty series is still skipped", not audit.series_has_files({"statistics": {"episodeFileCount": 0, "sizeOnDisk": 0}}) and not audit.series_has_files({}))
# 2026-12-17 (#42): a Whisparr scene has a year for its season and no episode number, so every file was titled 'Site S2024E00' and two scenes of one year looked alike
sc1, sc2 = ({"id": 1, "seasonNumber": 2024, "title": "First Scene", "releaseDate": "2024-03-01"}, {"id": 2, "seasonNumber": 2024, "title": "Second Scene", "releaseDate": "2024-03-08"})
la, lb = audit.file_label("Studio Scenes", [sc1]), audit.file_label("Studio Scenes", [sc2])
check("two Whisparr scenes of the same year get different titles, named like a missing scene (title - scene (date))", la != lb and la == "Studio Scenes - First Scene (2024-03-01)" and "E00" not in la + lb, (la, lb))
check("a Sonarr or Sportarr file keeps its S01E02 title", audit.file_label("Alpha Show", [{"seasonNumber": 1, "episodeNumber": 2}, {"seasonNumber": 1, "episodeNumber": 3}]) == "Alpha Show S01E02/S01E03")

# 2026-11-12: five MP4 files named .mkv failed "set default tracks" every night (mkvpropedit: not a Matroska file) and filled Today's error list
check("an MP4 inside a .mkv name is not sent to mkvpropedit", not audit.is_matroska({"probe": {"format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"}}}))
check("a real MKV, or a file not probed yet, still is", audit.is_matroska({"probe": {"format": {"format_name": "matroska,webm"}}}) and audit.is_matroska({}))
# 2026-11-12: 8 MP4-inside-.mkv episodes whose cached probe had streams but no format: is_matroska trusted the name, mkvpropedit failed,
# and the track-prefs pass retried every pass (88 "errors in 24 h" on the About tab from one season)
mp4 = os.path.join(TMP, "fake-mp4.mkv"); open(mp4, "wb").write(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64)
mkv = os.path.join(TMP, "real.mkv"); open(mkv, "wb").write(b"\x1a\x45\xdf\xa3" + b"\x00" * 64)
check("probe without a format: the file's first bytes decide (MP4 inside .mkv -> not Matroska)", not audit.is_matroska({"path": mp4, "probe": {"streams": []}}))
check("probe without a format: a real MKV header still counts as Matroska", audit.is_matroska({"path": mkv, "probe": {"streams": []}}))
try:
    conn = audit.db(); calls = []
    real_apply, real_setting, real_gate, real_plan = audit.apply_defaults, audit.setting, audit.gate, audit.plan_defaults
    audit.apply_defaults = lambda *a: (calls.append(a[0]), (False, "Error: not a Matroska file"))[1]
    audit.setting = lambda k: {"TRACK_PREFS": "on", "TRACK_PREFS_MAX": "50"}.get(k, real_setting(k)); audit.gate = lambda v, n: v
    audit.plan_defaults = lambda it: (1, 1, "audio default None->1 (eng)")
    item = {"path": mkv, "mtime": 1000.0, "missing": False, "intent": {"ignore": False}, "app": "sonarr", "fid": 1, "label": "Show S01E01", "probe": {"streams": [{"codec_type": "audio", "disposition": {"default": 0}}]}}   # flags known (a probe that reads them)
    audit.do_track_prefs(conn, [item]); audit.do_track_prefs(conn, [item]); audit.do_track_prefs(conn, [item])
    check("a failed default-flags edit is not retried on every pass (one try, then a day's wait)", len(calls) == 1, calls)
    conn.execute("UPDATE fixfail SET last=last-90000 WHERE kind='fixdefaults' AND path=?", (mkv,)); audit.do_track_prefs(conn, [item])
    check("after a day it is tried again", len(calls) == 2, calls)
    audit.do_track_prefs(conn, [dict(item, mtime=2000.0)])
    check("a changed file is tried again at once", len(calls) == 3, calls)
finally:
    audit.apply_defaults, audit.setting, audit.gate, audit.plan_defaults = real_apply, real_setting, real_gate, real_plan

# 2026-11-12: Today said "a self-test is failing / see the History tab" while every self-test passed; the failing part was the public demo canary, which neither the card nor the History tab named
src_t = open(os.path.join(ROOT, "audit.py")).read(); ui_t = open(os.path.join(ROOT, "ui.html")).read()
check("the self-test card names the public demo when that is what failed", "the nightly check of the public demo is failing" in src_t and "public {app_.capitalize()} demo" in src_t)
check("the History tab shows the public demo results", "Public demos (checked through their public addresses" in ui_t)

# 2026-11-12 (#30): Sportarr listed a series but none of its files; all 29 files of that folder became "unknown" with a bulk Move to trash
try:
    fold = {"/data/media/sports/Fight Series": ("sportarr", "Fight Series"), "/data/media/movies/Film (2020)": ("radarr", "Film")}
    sv, dt = audit.gap_detail("ORPHAN_FILE", "medium", "/data/media/sports/Fight Series/Season 2026/Night 1 Part 2.mkv", "2100 MB in sportarr root /data/media/sports - not managed by any arr", fold)
    check("unknown file inside a folder an arr lists -> low, marked as a reading gap", sv == "low" and audit.ARR_GAP in dt and "(/data/media/sports/Fight Series)" in dt, (sv, dt))
    sv2, dt2 = audit.gap_detail("ORPHAN_FILE", "medium", "/data/media/tv/Stray.mkv", "900 MB in sonarr root /data/media/tv - not managed by any arr", fold)
    check("a real stray outside any arr folder stays an ordinary unknown file", sv2 == "medium" and audit.ARR_GAP not in dt2, dt2)
    check("a duplicate is never re-labelled as a gap", audit.gap_detail("DUPLICATE_VIDEO", "medium", "/data/media/movies/Film (2020)/b.mkv", "x", fold) == ("medium", "x"))
    ps = audit.plain_sentence("ORPHAN_FILE", "low", "Night 1 Part 2.mkv", dt, "disk")
    check("gap sentence names the arr and says rescan first", ps.startswith("This file sits in a folder Sportarr lists") and "Rescan the folder" in ps, ps)
    c2 = audit.db(); now = time.time()
    c2.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?)", ("gap1", "disk", 1, "ORPHAN_FILE", "low", "Night 1 Part 2.mkv", "/nonexistent/Fight Series/x.mkv", dt, now, now)); c2.commit()
    src = open(os.path.join(ROOT, "audit.py")).read()
    check("bulk endpoint refuses Move to trash for gap findings", 'body.get("action") == "quarantine" and is_gap(fr)' in src)
    check("is_gap reads the stored finding", audit.is_gap(audit.finding_row(c2, "gap1")))
except Exception as e: check("arr-gap case runs", False, repr(e))

# 2026-11-12: pressing Re-time / Make AI subtitles queued a job, but the row kept its buttons and looked untouched (owner: "I don't know if the button is doing its job")
try:
    P = "/data/media/anime/Show/Show - S00E30.mkv"
    fs_ = [dict(id="a", check="SUBS_OUT_OF_SYNC", path=P), dict(id="b", check="WRONG_LANGUAGE", path=P), dict(id="c", check="SUBS_OUT_OF_SYNC", path="/data/other.mkv"),
           dict(id="d", check="UND_AUDIO_NO_SUBS", path="/x.mkv"), dict(id="e", check="BAD_DURATION_HEADER", path="/y.mkv")]
    now_ = audit.time.time()
    audit.busy_marks(fs_, [("running", {"type": "whisper", "path": P}, now_ - 130), ("queued", {"type": "langdetect", "finding": "d", "path": "/x.mkv"}, now_)], {"e": ("fixing the time bar", now_)})
    B = {f["id"]: f.get("busy") for f in fs_}
    check("busy: a running AI-subtitles job marks the out-of-sync row of that file, with what and how long", B["a"] and B["a"]["what"] == "making AI subtitles" and B["a"]["state"] == "running" and B["a"]["mins"] == 2, B)
    check("busy: it leaves a different kind of problem on the same file alone", not B["b"], B)
    check("busy: and other files alone", not B["c"], B)
    check("busy: a job that names its finding marks that finding as waiting", B["d"] and B["d"]["state"] == "waiting", B)
    check("busy: a button press still running in the server marks its row", B["e"] and B["e"]["what"] == "fixing the time bar", B)
    seen = {}
    real = audit._ui_act
    audit._ui_act = lambda conn_, body, actor: (seen.setdefault("inflight", dict(audit.PRESSING)), (200, {"ok": True}))[1]
    try: audit.ui_act(audit.db(), {"id": "zz", "action": "subsync_fix"}, "test")
    finally: audit._ui_act = real
    check("busy: while a button press runs, the server lists it as in progress; afterwards it is gone", "zz" in seen.get("inflight", {}) and "zz" not in audit.PRESSING and seen["inflight"]["zz"][0] == "re-timing the subtitles", seen)
    audit.busy_marks([dict(id="q", check="NO_SUBS", path=P)], [("queued", {}, None), ("running", {"type": "nosuch"}, None)])
    check("busy: the deploy's request counter is still its own", audit.INFLIGHT == {"n": 0} or isinstance(audit.INFLIGHT.get("n"), int), audit.INFLIGHT)
    check("busy: odd jobs in the queue do not break the page state", True)
    ui = open(os.path.join(ROOT, "ui.html")).read()
    check("space: an empty entry in the watched-and-cold or never-watched list is dropped before the page draws it (fuzzer, 2026-11-15)", "S.space.watched_cold=rows(S.space.watched_cold);S.space.never_watched=rows(S.space.never_watched)" in ui and "const rows=a=>arr(a).filter(x=>x&&typeof x==='object'" in ui)
    check("busy: the page lists rows being fixed apart and moves a pressed row there before the server answers", "drawBusy(" in ui and "LB[id]=" in ui and "list=all.filter(f=>!busyOf(f))" in ui)
except Exception as e: check("busy case runs", False, repr(e))

# 2026-11-12: AI subtitles landed for an episode whose built-in subtitles drift; the row kept the old verdict because nothing checked the timing again
try:
    c3 = audit.db(); P3 = "/data/media/anime/Show/Show - S00E30.mkv"
    c3.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('sync1','sonarr','77','SUBS_OUT_OF_SYNC','medium','Show S00E30',?,'drift',0,0,NULL,0,1,0)", (P3,)); c3.commit()
    q3 = []; real_enq = audit.enqueue; audit.enqueue = q3.append
    try: n3 = audit.recheck_timing(c3, P3, "re-check after AI subtitles"); n0 = audit.recheck_timing(c3, "/data/other.mkv", "x")
    finally: audit.enqueue = real_enq
    check("AI subtitles landing on an out-of-sync file queue a timing check of it", n3 == 1 and q3 and q3[0]["type"] == "subsync" and str(q3[0]["fid"]) == "77" and q3[0]["path"] == P3, q3)
    check("files with no open timing finding are left alone", n0 == 0 and len(q3) == 1)
    check("the Whisper worker calls it when a subtitle lands", 'recheck_timing(conn, job["path"], "re-check after AI subtitles")' in open(os.path.join(ROOT, "audit.py")).read())
    c3.close()
except Exception as e: check("AI-subtitles re-check case runs", False, repr(e))

# #41 (2026-11-12): 'Ask Plex to rescan' and 'Ask the arr to rescan' ended with "clears on the next audit" - up to a day with no news. A follow-up now looks again.
try:
    c4 = audit.db(); P4 = "/data/media/tv/Show/Season 01/Show - S01E04.mkv"
    def add4(id_, code, app="sonarr"):
        c4.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,'medium','Show S01E04',?,'x',0,0,NULL,0,1,0)", (id_, app, 44, code, P4)); c4.commit()
    add4("pm1", "PLEX_MISSING"); looks = []
    real_inv, real_lists = audit.plex_inventory, audit.arr_lists_path
    audit.plex_inventory = lambda: ({os.path.normpath(P4): 1} if len(looks) >= 2 else {}) if not looks.append(1) else {}
    r4 = audit._followup_job(dict(type="followup", what="plex", finding="pm1", app="sonarr", fid=44, path=P4, label="Show S01E04", after="the Plex rescan", waits=(0, 0, 0)), sleep=lambda s_: None)
    row4 = c4.execute("SELECT resolved_at FROM finding WHERE id='pm1'").fetchone()
    check("follow-up: once Plex lists the file, the row closes and Actions says it was verified", r4 == "verified" and row4[0] is not None and len(looks) == 2, (r4, row4, looks))
    check("follow-up: the proof is in the action log", any(k == "followup" and (res or "").startswith("verified: Plex lists the file now") for k, res in c4.execute("SELECT kind, result FROM action")))
    add4("pm2", "PLEX_MISSING"); audit.plex_inventory = lambda: {}
    r5 = audit._followup_job(dict(type="followup", what="plex", finding="pm2", app="sonarr", fid=44, path=P4, label="Show S01E04", waits=(0, 0)), sleep=lambda s_: None)
    check("follow-up: if Plex never lists it, the row stays and Actions says what is still missing", r5 == "not yet" and c4.execute("SELECT resolved_at FROM finding WHERE id='pm2'").fetchone()[0] is None
          and any(k == "followup" and "not yet: Plex still does not list it" in (res or "") for k, res in c4.execute("SELECT kind, result FROM action")), r5)
    audit.resolve_finding(c4, "pm2"); r6 = audit._followup_job(dict(type="followup", what="plex", finding="pm2", path=P4, waits=(0,)), sleep=lambda s_: None)
    check("follow-up: a row closed meanwhile (the audit, or a person) stops the looks", r6 == "already closed", r6)
    add4("or1", "ORPHAN_FILE", "disk"); audit.arr_lists_path = lambda apps, p_: "sonarr" if p_ == P4 else None; real_apps = audit.arr_apps; audit.arr_apps = lambda: {}
    r7 = audit._followup_job(dict(type="followup", what="arr", finding="or1", app="disk", fid=44, path=P4, waits=(0,)), sleep=lambda s_: None)
    check("follow-up: once the arr lists a rescanned file, its row closes", r7 == "verified" and c4.execute("SELECT resolved_at FROM finding WHERE id='or1'").fetchone()[0] is not None, r7)
    audit.plex_inventory, audit.arr_lists_path, audit.arr_apps = real_inv, real_lists, real_apps
    q4 = []; real_enq, real_px = audit.enqueue, audit.plex_refresh; audit.enqueue = q4.append; audit.plex_refresh = lambda p_: "plex refresh queued"
    try: add4("pm3", "PLEX_MISSING"); code4, obj4 = audit._ui_act(c4, {"id": "pm3", "action": "plexrefresh"}, "test")
    finally: audit.enqueue, audit.plex_refresh = real_enq, real_px
    check("Ask Plex to rescan on a 'not in Plex' row queues the follow-up and says so", code4 == 200 and q4 and q4[0]["type"] == "followup" and q4[0]["what"] == "plex" and q4[0]["finding"] == "pm3" and "looks again" in obj4["note"], (code4, obj4, q4))
    check("the follow-up waits on its own lane, so its pauses hold no subtitle job up", audit._lane({"type": "followup"}) is audit.FOLLOW_Q and audit.FOLLOW_Q is not audit.VERIFY_Q)
    check("while it waits the row shows under Being fixed now", audit.busy_marks([dict(id="pm3", check="PLEX_MISSING", path=P4)], [("queued", q4[0], None)])[0].get("busy", {}).get("what") == "checking that the fix worked")
    c4.close()
except Exception as e: check("follow-up case runs", False, repr(e))

# 2026-11-13: every audit closed every 'Subtitles out of sync' row (One Piece S00E30 closed at the second an audit started, 3.8 s late and unfixed),
# because the audit never makes such a row itself and its clean-up took "not seen this run" for "fixed"
try:
    import tempfile as _tf
    c5 = audit.db(); d5 = _tf.mkdtemp(); P5 = os.path.join(d5, "Show - S00E30.mkv"); open(P5, "wb").write(b"x")
    check("a timing row on the same, still-present file is kept by the audit's clean-up", audit.kept_for_its_job("SUBS_OUT_OF_SYNC", P5, P5))
    check("a timing row whose file was replaced (another path) is not kept", not audit.kept_for_its_job("SUBS_OUT_OF_SYNC", P5, P5 + ".new.mkv"))
    check("a timing row whose file is gone is not kept", not audit.kept_for_its_job("SUBS_OUT_OF_SYNC", P5 + ".gone", P5 + ".gone"))
    check("every other kind of row is cleaned up as before", not audit.kept_for_its_job("NO_SUBS", P5, P5) and not audit.kept_for_its_job("WRONG_LANGUAGE", P5, P5))
    src5 = open(os.path.join(ROOT, "audit.py")).read()
    check("the end-of-audit clean-up and the import re-check both ask who may close the row", 'not sweep_may_close("audit", code, fpath, cur_path.get((app, str(afid))))' in src5 and 'sweep_may_close("import", old_code, old_path, it.get("path"))' in src5 and "return not kept_for_its_job(code, f_path, cur_path)" in src5)
    t_run = 1_900_000_000.25
    c5.execute("INSERT INTO run(started, finished, files) VALUES(?, ?, 1)", (t_run, t_run + 100))
    c5.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('sw1','sonarr',30,'SUBS_OUT_OF_SYNC','medium','Show S00E30',?,'3.8s late',0,0,?,0,1,0)", (P5, t_run))
    c5.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('sw2','sonarr',31,'SUBS_OUT_OF_SYNC','medium','Show S00E31',?,'fixed',0,0,?,0,1,0)", (P5, t_run + 50)); c5.commit()
    q5 = []; real_enq = audit.enqueue; audit.enqueue = q5.append
    try: n5 = audit.recheck_swept_timing(c5, now=t_run + 3600); n6 = audit.recheck_swept_timing(c5, now=t_run + 3600)
    finally: audit.enqueue = real_enq
    check("one-time repair: a timing row closed at the second an audit started gets a fresh timing check", n5 == 1 and q5 and q5[0]["type"] == "subsync" and str(q5[0]["fid"]) == "30", (n5, q5))
    check("a row closed some other way (a fix, its own check) is left alone", all(str(j["fid"]) != "31" for j in q5))
    check("the repair runs only once", n6 == 0 and len(q5) == 1)
    c5.close()
except Exception as e: check("audit clean-up case runs", False, repr(e))

# #40 (lesson of #35): one back-off for every nightly fix - 1 day, 3 days, 7 days, then give up until the file changes, and Today says so
try:
    import tempfile as _tf
    c6 = audit.db(); d6 = _tf.mkdtemp(); P6 = os.path.join(d6, "Show - S01E01.mkv"); open(P6, "wb").write(b"x"); T = 2_000_000_000.0
    check("back-off: a file that never failed goes ahead", audit.fix_wait(c6, "fixheader", P6, now=T) is None)
    audit.fix_failed(c6, "fixheader", P6, "mkvmerge: broken", now=T)
    check("back-off: after the 1st failure it waits a day", audit.fix_wait(c6, "fixheader", P6, now=T + 3600) and audit.fix_wait(c6, "fixheader", P6, now=T + 86400 + 1) is None)
    audit.fix_failed(c6, "fixheader", P6, "mkvmerge: broken", now=T + 86400 + 1)
    check("back-off: after the 2nd it waits 3 days", audit.fix_wait(c6, "fixheader", P6, now=T + 86400 + 2 * 86400) and audit.fix_wait(c6, "fixheader", P6, now=T + 86400 + 3 * 86400 + 2) is None)
    audit.fix_failed(c6, "fixheader", P6, "mkvmerge: broken", now=T + 5 * 86400)
    check("back-off: after the 3rd it gives up, even a month later", (audit.fix_wait(c6, "fixheader", P6, now=T + 40 * 86400) or "").startswith("gave up after 3"))
    check("back-off: Today lists it once given up, with the error", [(k, p_) for k, p_, t, e in audit.gave_up(c6)] == [("fixheader", P6)])
    os.utime(P6, (T + 50 * 86400, T + 50 * 86400))
    check("back-off: a changed file starts over at once", audit.fix_wait(c6, "fixheader", P6, now=T + 50 * 86400) is None and not audit.gave_up(c6))
    audit.fix_failed(c6, "subtag", P6, "x", now=T); audit.fix_ok(c6, "subtag", P6)
    check("back-off: a success clears the record", audit.fix_wait(c6, "subtag", P6, now=T + 1) is None)
    check("back-off: one kind of fix waiting does not hold up another on the same file", (audit.fix_failed(c6, "whisper", P6, "x", now=T), audit.fix_wait(c6, "fixdefaults", P6, now=T + 1))[1] is None)
    for _ in range(3): audit.fix_failed(c6, "dedupe", P6 + ".gone", "x", mtime=1.0, now=T)
    check("back-off: a given-up file that is gone is dropped from Today", all(p_ != P6 + ".gone" for _, p_, _, _ in audit.gave_up(c6)))
    src6 = open(os.path.join(ROOT, "audit.py")).read()
    check("back-off: every nightly fix uses it (time bar, subtitle labels, default tracks, AI subtitles, duplicates)",
          all(f'fix_wait(conn, "{k}"' in src6 and f'fix_failed(conn, "{k}"' in src6 for k in ("fixheader", "subtag", "fixdefaults", "whisper", "dedupe")))
    check("back-off: the nightly time-bar repair skips waiting files instead of taking the 10 oldest every night", 'if not fix_wait(conn, "fixheader", r_[1] or "")]' in src6 and "return [r_ for r_ in rows if r_ not in same][:10]" in src6)
    for _ in range(3): audit.fix_failed(c6, "fixheader", P6, "mkvmerge: broken", now=T + 60 * 86400)
    nd = [n for n in audit.today_summary(c6).get("needs", []) if n.get("check") == "GAVEUP"]
    check("back-off: Today says how many files the night gave up on, names one, and says it retries once the file changes", nd and nd[0]["title"].startswith("1 file(s): the night gave up after 3") and "Show - S01E01.mkv" in nd[0]["why"] and "once the file changes" in nd[0]["why"], nd)
    check("back-off: the Today notice is a Today-only kind, never a finding row", "GAVEUP" in audit.TODAY_ONLY and "GAVEUP" not in audit.ROW_MAKER)
    c6.close()
except Exception as e: check("back-off case runs", False, repr(e))

# 2026-11-13: the person re-timed the same five episodes five times each: Bazarr re-wrote the file, the numbers stayed the same, the button stayed
try:
    import tempfile as _tf
    c7 = audit.db(); T7 = time.time()
    check("re-timed lately: no Bazarr re-time yet -> not tried", not audit.bazarr_tried(c7, "sonarr", 701, T7))
    c7.execute("INSERT INTO action(ts, mode, kind, app, target, label, detail, result) VALUES(?,?,?,?,?,?,?,?)", (T7 - 3600, "on", "subsync-fix", "sonarr", "701", "Show S03E02", "Bazarr sync of x.en.srt by ui", "Bazarr re-timed it against the audio; the timing is checked again now"))
    c7.execute("INSERT INTO action(ts, mode, kind, app, target, label, detail, result) VALUES(?,?,?,?,?,?,?,?)", (T7 - 40 * 86400, "on", "subsync-fix", "sonarr", "702", "Show S03E03", "Bazarr sync of y.en.srt by ui", "asked Bazarr to re-time it"))
    check("re-timed lately: a Bazarr re-time an hour ago counts (number or text id)", audit.bazarr_tried(c7, "sonarr", 701, T7) and audit.bazarr_tried(c7, "sonarr", "701", T7))
    check("re-timed lately: one 40 days ago does not", not audit.bazarr_tried(c7, "sonarr", 702, T7))
    f7 = {"id": "rt1", "app": "sonarr", "fid": 701, "label": "Show S03E02", "path": "/x.mkv"}
    c7.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('rt1','sonarr',701,'SUBS_OUT_OF_SYNC','medium','Show S03E02','/x.mkv',?,0,0,NULL,0,1,0)",
               ("external 'x.en.srt': subtitles drift: +0.4s at 25% -> +3.5s at 73% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=sidecar:/x.en.srt | bazarr=tried",))
    code7, obj7 = audit.subsync_fix(c7, f7, {}, "test", {})
    check("a second Bazarr re-time is refused with the reason and what to do instead", code7 == 409 and "Find subtitles" in obj7.get("error", "") and "Make AI subtitles" in obj7.get("error", ""), (code7, obj7))
    pl7 = audit.plain_sentence("SUBS_OUT_OF_SYNC", "medium", "Show S03E02", c7.execute("SELECT detail FROM finding WHERE id='rt1'").fetchone()[0], "sonarr")
    check("…and the row says so in plain words", "already re-timed" in pl7, pl7)
    src7 = open(os.path.join(ROOT, "audit.py")).read()
    check("the timing check tags a file Bazarr already re-timed", 'bazarr_tried(conn, job["app"], job["fid"], now)' in src7 and '" | bazarr=tried" if tried' in src7)
    check("Bazarr's re-time is a queued job, so a group press never holds the page for minutes", 'enqueue(dict(type="bazarrsync"' in src7 and '"bazarrsync": _bazarrsync_job' in src7 and '"bazarrsync": ("Bazarr is re-timing the subtitles"' in src7)
    check("a drift the second look cannot confirm closes the row", 'resolve_finding(conn, fidh, "drift not confirmed by a second look")' in src7)
    check("AI subtitles for a whole show know each file, so its rows close and its timing is re-checked", 'path=ep_path.get(e["sonarrEpisodeId"])' in src7 and "path=None, actor=actor))" not in src7)
    ui7 = open(os.path.join(ROOT, "ui.html")).read()
    check("a show offers Make AI subtitles, Re-time and Check timing again for all its rows at once", all(f'data-bulk="{a}"' in ui7 for a in ("whisper", "subsync_fix", "subsync")))
    check("rows Bazarr already re-timed offer AI subtitles instead of Re-time", "src=embedded|bazarr=tried" in ui7 and "noRetime(f)?B('subsearch')+B('whisper','primary')" in ui7)
    q7 = []; real7 = audit.enqueue; audit.enqueue = q7.append
    try:
        d7 = _tf.mkdtemp(); P7 = os.path.join(d7, "a.mkv"); open(P7, "wb").write(b"x")
        c7.execute("UPDATE finding SET path=? WHERE id='rt1'", (P7,)); c7.commit()
        n7 = audit.recheck_open_timing(c7); n8 = audit.recheck_open_timing(c7)
    finally: audit.enqueue = real7
    check("one time: every open timing row gets a fresh check with the second look", n7 >= 1 and n8 == 0 and all(j["type"] == "subsync" for j in q7), (n7, n8, q7))
    c7.close()
except Exception as e: check("re-time case runs", False, repr(e))

# 2026-11-13: the startup repair queued 23 timing checks, then requeue_jobs put the same 23 in line again: every file was checked twice
try:
    seen8 = []; real8 = audit._lane
    class _Q8:
        def put(self, x): seen8.append(x[2]["_id"])
    audit._lane = lambda job: _Q8()
    try:
        audit.enqueue(dict(type="subsync", fid=801, app="sonarr", path="/nope.mkv", label="Show S01E01", actor="test", prio=6))
        if audit.E("JOBS", "on") != "off": audit.requeue_jobs()
        else: audit._put(dict(type="subsync", _id=seen8[0]))
    finally: audit._lane = real8
    check("a job already waiting is not put in line twice when the restart re-queue runs after it", len(seen8) == 1 and seen8.count(seen8[0]) == 1, seen8)
except Exception as e: check("double re-queue case runs", False, repr(e))

# #51 (2026-11-13): Bazarr made AI subtitles from the wrong audio track: "translate Portuguese" on a Japanese + Portuguese anime file, and the English dub on Japanese + English ones
try:
    import tempfile as _tf
    d9 = _tf.mkdtemp(); V9 = os.path.join(d9, "Show - S01E13.mkv"); open(V9, "wb").write(b"x")
    A = lambda *langs: {"streams": [{"index": i + 1, "codec_type": "audio", "tags": {"language": l}} for i, l in enumerate(langs)]}
    J9 = dict(type="whisper", kind="series", seriesid=1, episodeid=13, path=V9)
    W9 = lambda info: {"release_info": [info]}
    r9 = audit.whisper_wanted_track(J9, W9("translate Portuguese audio -> English SRT"), A("jpn", "por"), "jpn")
    check("wrong track: Japanese + Portuguese file, Bazarr says Portuguese -> use the Japanese track", r9 == (1, "jpn", "Portuguese"), r9)
    check("wrong track: Bazarr says Japanese -> Bazarr's subtitle is fine", audit.whisper_wanted_track(J9, W9("translate Japanese audio -> English SRT"), A("jpn", "por"), "jpn") is None)
    r9 = audit.whisper_wanted_track(J9, W9("transcribe English audio -> English SRT"), A("eng", "jpn"), "jpn")
    check("wrong track: Japanese + English dub, Bazarr would transcribe the dub -> use the Japanese track (stream 2)", r9 == (2, "jpn", "English"), r9)
    check("wrong track: an English show transcribed from English is fine", audit.whisper_wanted_track(J9, W9("transcribe English audio -> English SRT"), A("eng", "spa"), "eng") is None)
    check("wrong track: no track in the original language -> Bazarr's choice stands", audit.whisper_wanted_track(J9, W9("translate Portuguese audio -> English SRT"), A("por"), "jpn") is None)
    check("wrong track: unknown original language -> Bazarr's choice stands", audit.whisper_wanted_track(J9, W9("translate Portuguese audio -> English SRT"), A("jpn", "por"), "und") is None)
    open(os.path.join(d9, "Show - S01E13.en.srt"), "w").write("1\n00:00:01,000 --> 00:00:02,000\nfrom the dub\n")
    real_trash9 = audit.TRASH_DIR; audit.TRASH_DIR = os.path.join(d9, "trash")   # never the real trash (CI has no /data at this step)
    calls9 = []; real_run, real_post = audit.subprocess.run, audit._asr_post
    class _R: stdout = b"\x00\x00" * 16000
    audit.subprocess.run = lambda cmd, **k: (calls9.append(cmd), _R())[1]
    audit._asr_post = lambda audio, q, timeout=900: (calls9.append(q), "1\n00:00:01,500 --> 00:00:02,500\nfrom the Japanese\n")[1]
    try:
        c9 = audit.db(); res9 = audit.own_ai_subtitle(c9, V9, 1, "jpn", "Bazarr would have used the Portuguese track"); c9.commit()
    finally: audit.subprocess.run, audit._asr_post = real_run, real_post
    check("own AI subtitles: the Japanese track (stream 1) is the one sent, translated from Japanese", any("0:1" in c_ for c_ in calls9 if isinstance(c_, list)) and any("task=translate" in c_ and "language=ja" in c_ for c_ in calls9 if isinstance(c_, str)), calls9)
    trashed9 = [os.path.join(r_, n_) for r_, _, ns_ in os.walk(audit.TRASH_DIR) for n_ in ns_ if n_ == "Show - S01E13.en.srt" and os.path.basename(d9) in r_]
    check("own AI subtitles: the new file replaces the old one, which goes to the trash", "from the Japanese" in open(os.path.join(d9, "Show - S01E13.en.srt")).read()
          and len(trashed9) == 1 and "from the dub" in open(trashed9[0]).read(), trashed9)
    audit.TRASH_DIR = real_trash9
    check("own AI subtitles: the result reads like a landed subtitle, so rows close and timing is re-checked", res9.startswith("whisper subtitle") and "Japanese track" in res9, res9)
    src9 = open(os.path.join(ROOT, "audit.py")).read()
    check("the AI subtitles job checks the track before taking Bazarr's subtitle", "own = whisper_wanted_track(job, w) if w else None" in src9 and "own_ai_subtitle(c_, job[\"path\"]" in src9)
    st9 = src9[src9.index("def _late_repairs"):]; st9 = st9[:st9.index("serve_forever")]
    check("startup never waits on the arr: the one-time redo runs in the background (2026-11-13: 25 s of arr calls made the update look failed)", "threading.Thread(target=_late_repairs" in st9)
    check("one time: wrong-track AI subtitles are made again (redo skips the 24 h rule), never on the staging copy", "redo_wrong_track_subs(c_)" in src9 and 'not job.get("redo") and whisper_done_since' in src9 and "wrong_track_redo_v1" in src9)
    c9.close()
except Exception as e: check("wrong-track case runs", False, repr(e))

# #53 (2026-11-13): 'Make AI subtitles' pressed 4 times on one episode (each refused, each re-checking the timing), and AI subtitles that drift (+5.5 s early, +0.5 s late)
try:
    import tempfile as _tf
    st10 = audit.stitch_pieces([(0.0, "1\n00:00:01,000 --> 00:00:02,000\nA\n\n2\n00:09:59,000 --> 00:10:03,000\nB\n"), (600.0, "1\n00:00:00,500 --> 00:00:01,500\nC\n")])
    cues10 = audit.srt_cues(st10)
    check("pieces: each piece's times move by where it starts, in order, renumbered", [(round(a, 1), t) for a, b, t in cues10] == [(1.0, "A"), (599.0, "B"), (600.5, "C")] and st10.startswith("1\n") and "\n3\n" in st10, st10)
    check("pieces: a line never runs into the next piece", abs(cues10[1][1] - 600.0) < 0.01, cues10[1])
    d10 = _tf.mkdtemp(); V10 = os.path.join(d10, "Show - S02E02.mkv"); open(V10, "wb").write(b"x"); sent10 = []
    real_run, real_post, real_piece, real_trash = audit.subprocess.run, audit._asr_post, audit.PIECE_S, audit.TRASH_DIR
    class _R10: stdout = b"\x00\x00" * 16000 * 5   # 5 s of audio
    audit.subprocess.run = lambda cmd, **k: _R10(); audit.PIECE_S = 2; audit.TRASH_DIR = os.path.join(d10, "trash")
    audit._asr_post = lambda audio, q, timeout=900: (sent10.append(len(audio)), "1\n00:00:00,500 --> 00:00:01,000\nline\n")[1]
    try: c10 = audit.db(); res10 = audit.own_ai_subtitle(c10, V10, 1, "jpn", "test")
    finally: audit.subprocess.run, audit._asr_post, audit.PIECE_S, audit.TRASH_DIR = real_run, real_post, real_piece, real_trash
    got10 = [round(a, 1) for a, b, t in audit.srt_cues(open(os.path.join(d10, "Show - S02E02.en.srt")).read())]
    check("own AI subtitles go in pieces: 5 s of audio in 2 s pieces = 3 requests, the lines put back at 0.5, 2.5 and 4.5 s", sent10 == [64000, 64000, 32000] and got10 == [0.5, 2.5, 4.5] and "3 pieces" in res10, (sent10, got10, res10))
    c10.execute("INSERT INTO action(ts, mode, kind, app, target, label, detail, result) VALUES(?,?,?,?,?,?,?,?)", (time.time() - 600, "on", "whisper", "sonarr", "1", "Show S02E02", "x", "whisper subtitle landed after 4.7 min (translate Japanese audio -> English SRT)"))
    c10.execute("INSERT INTO action(ts, mode, kind, app, target, label, detail, result) VALUES(?,?,?,?,?,?,?,?)", (time.time() - 60, "on", "whisper", "sonarr", "2", "Show S02E03", "x", res10))
    c10.execute("INSERT INTO action(ts, mode, kind, app, target, label, detail, result) VALUES(?,?,?,?,?,?,?,?)", (time.time() - 30, "on", "whisper", "sonarr", "1", "Show S02E04", "x", "skipped - a Whisper subtitle was already made for this in the last 24 h")); c10.commit()
    m10 = audit.ai_made_map(c10)
    check("the page learns which titles had AI subtitles, and which were made in pieces; a refused press counts for nothing", m10.get("Show S02E02") == "made" and m10.get("Show S02E03") == "pieces" and "Show S02E04" not in m10, m10)
    for fid_, code_, lab_ in (("ai1", "SUBS_OUT_OF_SYNC", "Show S02E03"), ("ai2", "NO_SUBS", "Show S02E02")):
        c10.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?, 'sonarr', 9, ?, 'medium', ?, ?, 'x', 0, 0, NULL, 0, 1, 0)", (fid_, code_, lab_, V10))
    c10.commit()
    k1, o1 = audit.ui_act(c10, {"id": "ai1", "action": "whisper"}, "test"); k2, o2 = audit.ui_act(c10, {"id": "ai2", "action": "whisper"}, "test")
    check("a press on a file whose AI subtitles were already made in pieces is refused with what to do instead", k1 == 409 and "Find subtitles" in o1.get("error", ""), (k1, o1))
    check("a press on a no-subtitles row whose AI subtitles were just made is refused (they are on their way)", k2 == 409 and "already made" in o2.get("error", ""), (k2, o2))
    src10 = open(os.path.join(ROOT, "audit.py")).read()
    check("a refused press re-checks nothing; drifting AI subtitles are made again in pieces", 'if result.startswith("whisper subtitle"): recheck_timing(' in src10 and "if made: job.update(pieces=True, redo=True)" in src10 and 'own = whisper_track_for(job)' in src10)
    c10.close()
except Exception as e: check("AI subtitles in pieces case runs", False, repr(e))

# 2026-11-13: new AI subtitles the timing check could not measure kept the old file's 'drift +5.5 s' verdict open
try:
    c11 = audit.db(); lab11 = "Show11 S01E01"; P11 = "/nowhere/Show11 - S01E01.mkv"; fh11 = audit.hashlib.sha1(b"sonarr|911|SUBS_OUT_OF_SYNC").hexdigest()[:16]
    c11.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?, 'sonarr', 911, 'SUBS_OUT_OF_SYNC', 'medium', ?, ?, 'drift', 0, 0, NULL, 0, 1, 0)", (fh11, lab11, P11))
    c11.execute("INSERT INTO action(ts, mode, kind, app, target, label, detail, result) VALUES(?,?,?,?,?,?,?,?)", (time.time() - 120, "on", "whisper", "sonarr", "911", lab11, "x", "whisper subtitle made by Auditarr from the Japanese track in 3 pieces, 2.6 min (x)")); c11.commit(); c11.close()
    real11 = audit.subtitle_sync_check
    audit.subtitle_sync_check = lambda path: dict(status="unknown", note="too little speech or subtitle text to judge (1/3 usable samples)", source=("sidecar", P11[:-4] + ".en.srt"), lang2="en")
    try: audit._subsync_job(dict(type="subsync", fid=911, app="sonarr", path=P11, label=lab11, actor="test"))
    finally: audit.subtitle_sync_check = real11
    c11 = audit.db(); st11 = c11.execute("SELECT resolved_at FROM finding WHERE id=?", (fh11,)).fetchone(); c11.close()
    check("new AI subtitles the timing check cannot measure close the old out-of-sync row", st11 and st11[0] is not None, st11)
    check("a drift redo in pieces says so in Actions, not 'Bazarr would have used the own choice track'", "because the last AI subtitles drifted" in open(os.path.join(ROOT, "audit.py")).read())
except Exception as e: check("unmeasurable new AI subtitles case runs", False, repr(e))

# 2026-11-15 (#57): the nightly run put 5 originals back from the trash after its audit pass, so they were missing from the list until the next
# night; a staged update in between found them and was held back as "a new kind of problem". A restored file's rows come back in the same run.
try:
    real_api, real_trash, real_wait = audit.api, audit.TRASH_DIR, audit.RESTORE_SEEN_S
    lib = os.path.join(TMP, "lib57", "Show", "Season 01"); audit.TRASH_DIR = os.path.join(TMP, "trash57"); os.makedirs(lib); os.makedirs(audit.TRASH_DIR); audit.RESTORE_SEEN_S = 0
    def case57(n, listed):
        orig = os.path.join(lib, f"Show - S01E0{n}.mkv"); dest = os.path.join(audit.TRASH_DIR, f"Show - S01E0{n}.mkv"); open(dest, "wb").write(b"x" * 64); ts = time.time() - 5 * 86400; old = 100 + n
        for code, res in (("DUB_ONLY", ts + 2), ("NO_SUBS", ts + 3600), ("MISSING_FILE", ts + 3600), ("INTERLACED", ts - 86400)):   # the last one was fixed before the re-grab and stays closed
            conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,?,?,?,?,?,?,?,1,3,0)",
                         (f"old57{n}{code}"[:16], "sonarr", old, code, "medium", f"Show S01E0{n}", orig, "d", ts - 9e5, ts, res))
        audit.record_regrab(conn, "sonarr", "series", 7, old, [70 + n], f"Show S01E0{n}", orig, dest, "DUB_ONLY", "test"); conn.execute("UPDATE regrab SET ts=? WHERE orig_path=?", (ts, orig)); conn.commit()
        audit.api = lambda base, key, path, *a, **k: ([{"id": 900 + n, "path": orig}] if listed and path.startswith("episodefile") else {"id": 1} if path == "command" else [])
        started = time.time(); out = regrabs_answered(conn, {"sonarr": ("http://x", "k", "series")}, [], {}, started)
        rows = conn.execute("SELECT fid, check_code FROM finding WHERE path=? AND resolved_at IS NULL ORDER BY check_code", (orig,)).fetchall()
        return orig, out, rows
    orig, out, rows = case57(1, True)
    check("a file put back from the trash is on disk again", os.path.exists(orig))
    check("its findings are back on the list in the same run, under the arr's new file id", rows == [(901, "DUB_ONLY"), (901, "NO_SUBS")], rows)
    check("the outcome line says the findings are back", out and "2 finding(s) back on the list" in out[0], out)
    orig, out, rows = case57(2, False)
    check("when the arr has not listed the file yet, the findings still come back (old file id)", rows == [(102, "DUB_ONLY"), (102, "NO_SUBS")], rows)
    audit.api, audit.TRASH_DIR, audit.RESTORE_SEEN_S = real_api, real_trash, real_wait
except Exception as e: check("restored-file case runs", False, repr(e))

# 2026-11-16 (Dedupearr P2.4): Dedupearr called 73 downloads "stored twice, header differs" and could only guess why. Auditarr now keeps the
# list of files it changed itself and serves it, with its trash folder, at /api/changed.
try:
    real_act = audit._ui_act; pth = os.path.join(TMP, "chg", "Show - S01E01.mkv"); os.makedirs(os.path.dirname(pth)); open(pth, "wb").write(b"x")
    conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('chg1','sonarr',501,'NO_SUBS','medium','Show S01E01',?,'d',1,1,NULL,1,1,0)", (pth,)); conn.commit()
    answers = {"subtag": (200, {"ok": True}), "fixtag": (500, {"error": "mkvpropedit failed"}), "remuxmkv": (200, {"ok": True, "already_gone": True}), "regrab": (200, {"ok": True}), "fixsync": (200, {"ok": True, "queued": True})}
    audit._ui_act = lambda c_, body, actor: answers[body["action"]]
    got = lambda: conn.execute("SELECT what FROM changed WHERE path=?", (pth,)).fetchone()
    for a_ in ("fixtag", "remuxmkv", "regrab", "fixsync"): audit.ui_act(conn, {"id": "chg1", "action": a_}, "test")
    check("a failed press, a press that changed nothing, a queued one and a re-download are not listed as a change", got() is None, got())
    audit.ui_act(conn, {"id": "chg1", "action": "subtag"}, "test")
    check("a press that changed the file is remembered, in plain words", got() == ("labelled the subtitles",), got())
    audit._ui_act = real_act
    conn.execute("DELETE FROM changed"); conn.execute("DELETE FROM kv WHERE k='changed_backfill'")
    conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", ("/data/tv/a.mkv", 1, 100, "audio default None->1 (eng), subs default None->2 (eng)")); conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", ("/data/tv/b.mkv", 1, 100, "ok"))
    conn.execute("INSERT OR REPLACE INTO subtag_seen VALUES(?,?,?,?)", ("/data/tv/c.mkv", 1, "s1=eng", 200)); conn.execute("INSERT OR REPLACE INTO subtag_seen VALUES(?,?,?,?)", ("/data/tv/d.mkv", 1, "s1: language unclear, left alone", 200))
    conn.execute("INSERT INTO action VALUES(?,?,?,?,?,?,?,?)", (300, "on", "remuxmkv", "sonarr", "501", "Show S01E01", "x", "original -> /trash/x")); conn.execute("INSERT INTO action VALUES(?,?,?,?,?,?,?,?)", (301, "on", "fixheader", "sonarr", "502", "Show S01E02", "x", "ERROR boom")); conn.commit()
    n_ = audit.backfill_changed(conn); rows = dict((r[0], r[2]) for r in conn.execute("SELECT * FROM changed"))
    check("older records fill the list once: default tracks, subtitle labels and successful rewrites; untouched files stay out",
          n_ == 3 and rows == {"/data/tv/a.mkv": "set the default audio and subtitle tracks", "/data/tv/c.mkv": "labelled the subtitles", pth: "rewrapped the file"}, rows)
    check("the fill runs once", audit.backfill_changed(conn) == 0)
    j_ = audit.ui_changed(conn)
    check("/api/changed carries the trash folder and path, time, words per file", j_["trash_dir"] == audit.TRASH_DIR and ["/data/tv/a.mkv", 100, "set the default audio and subtitle tracks"] in j_["files"] and len(j_["files"]) == 3, j_)
    src57 = open(os.path.join(ROOT, "audit.py")).read()
    check("both nightly writers add to the list", 'note_changed(conn, it["path"], "subtag")' in src57 and 'note_changed(conn, pth, "fixdefaults")' in src57)
except Exception as e: check("changed-files case runs", False, repr(e))

# 2026-11-16 (#59): a drifting built-in subtitle on an up-next episode never got its search: the job's own unsaved finding locked the queue's
# second connection out for the full wait ("database is locked"). (#60): an app without command/history/blocklist logged 3 errors a night.
try:
    c59 = audit.db(); c59.execute("INSERT OR REPLACE INTO upcoming(app, fid, label, ts) VALUES('sonarr', 959, 'Show59 S01E01', 0)"); c59.commit(); c59.close()
    keep59 = (audit.subtitle_sync_check, audit.arr_file_info, audit.arr_apps, audit._put, audit.db); put59 = []
    audit.subtitle_sync_check = lambda path: dict(status="drift", note="drift: +7.2s at 16% -> 0.0s at 68%", source=("embedded", 2), lang2="en")
    audit.arr_file_info = lambda apps, app, fid, path: dict(kind="episode", parent_id=1, ep_ids=[2], path=path)
    audit.arr_apps = lambda: {}; audit._put = put59.append
    def db59():
        c_ = keep59[4](); c_.execute("PRAGMA busy_timeout=1500"); return c_   # a locked queue fails in 1.5 s here, not 60
    audit.db = db59
    try: audit._subsync_job(dict(type="subsync", fid=959, app="sonarr", path="/nowhere/Show59 - S01E01.mkv", label="Show59 S01E01", actor="test"))
    finally: audit.subtitle_sync_check, audit.arr_file_info, audit.arr_apps, audit._put, audit.db = keep59
    check("a drifting built-in subtitle on an up-next episode gets its search queued (the job's own write does not lock the queue)", [j["type"] for j in put59] == ["subsearch"], put59)
    real60 = audit.api; logs60 = []; reallog = audit.log
    def api60(base, key, path, *a, **k):
        if path.startswith("queue"): return {"records": [{"episodeId": 7, "status": "downloading", "size": 10, "sizeleft": 5}]}
        raise audit.json.JSONDecodeError("Expecting value", "<html>", 0)
    audit.api = api60; audit.log = lambda *a: logs60.append(" ".join(str(x) for x in a))
    try: ev60 = audit.search_evidence("http://x", "k", audit.datetime.datetime.now(), "sportsapp")
    finally: audit.api = real60; audit.log = reallog
    check("an app without the command, history, blocklist or health endpoint is skipped in one line that names it, and its queue still counts",
          ev60["queue"] == {7: "downloading 50%"} and len(logs60) == 1 and "sportsapp has no command, health, history, blocklist endpoint" in logs60[0], (ev60, logs60))
except Exception as e: check("locked queue / missing endpoint case runs", False, repr(e))

# 2026-11-18 (Q38 error-path bot): with Bazarr switched off, Find subtitles recorded "no subtitle found yet (Bazarr keeps searching)" and nobody was told;
# a failed job's Needs-you line showed the Python error ("It stopped with: URLError(ConnectionRefusedError(111, ...))"); "no whisperai candidate (is subgen up?)"
# was jargon and never reached Needs you; a second Run now answered "run already in progress".
try:
    for raw_, want_ in (("ERROR URLError(ConnectionRefusedError(111, 'Connection refused'))", "could not be reached"), ("ERROR RemoteDisconnected('Remote end closed connection without response')", "could not be reached"),
                        ("ERROR TimeoutError('timed out')", "did not answer in time"), ("ERROR HTTP 401 bad key", "refused Auditarr's key"), ("ERROR HTTPError 'HTTP Error 500: x'", "problem of its own"),
                        ("ERROR KeyError('x')", "Recent errors"), ("FAILED Bazarr offered nothing.", "Bazarr offered nothing.")):
        got_ = audit.plain_failure("subsearch", raw_)
        check(f"failed job reasons are plain sentences: {raw_[:40]}", want_ in got_ and not any(k in got_ for k in ("Error(", "Errno", "URLError", "HTTP Error")) and got_.endswith("."), got_)
    real_q = audit.enqueue; audit.enqueue = lambda job: None
    audit.bazarr_conf_real = audit.bazarr_conf; audit.bazarr_conf = lambda: ("http://127.0.0.1:9", "k")   # nothing listens on port 9: Bazarr is off
    t_ = time.time()
    audit._subsearch(dict(fid="q38-a", app="sonarr", kind="series", parent_id=1, ep_ids=[5], path="/nope/Q38 Show S01E01.mkv", label="Q38 Show S01E01", actor="test"))
    r_ = conn.execute("SELECT result FROM action WHERE kind='subsearch' AND label='Q38 Show S01E01' AND ts >= ?", (t_ - 1,)).fetchone()
    check("a Bazarr search that never reached Bazarr is recorded as an error, not as 'Bazarr keeps searching'", r_ and r_[0].startswith("ERROR") and "keeps searching" not in r_[0], r_)
    fj_ = [x for x in audit.failed_jobs(conn) if x["label"] == "Q38 Show S01E01"]
    check("…it becomes a Needs-you line that says Bazarr could not be reached, in plain words", fj_ and "could not be reached" in fj_[0]["why"] and "Error" not in fj_[0]["why"], fj_)
    made0_ = audit.today_summary(conn)["did"].get("AI subtitles made", 0)
    audit.record_action(conn, "on", "whisper", "sonarr", 6, "Q38 Show S01E02", "test", "FAILED Bazarr offered no AI subtitles for this file: its speech-to-text provider is off.")
    fj_ = [x for x in audit.failed_jobs(conn) if x["label"] == "Q38 Show S01E02"]
    check("AI subtitles that Bazarr could not offer are a Needs-you line with the plain reason", fj_ and fj_[0]["why"].startswith("Bazarr offered no AI subtitles"), fj_)
    check("…and do not count as AI subtitles made", not audit.ai_made(conn, "Q38 Show S01E02") and audit.today_summary(conn)["did"].get("AI subtitles made", 0) == made0_, audit.today_summary(conn)["did"])
    src_ = open(os.path.join(ROOT, "audit.py")).read()
    check("the whisper job's 'no candidate' result is a plain FAILED sentence, no jargon", "whisperai candidate (is the provider enabled" not in src_ and 'result = "FAILED Bazarr offered no AI subtitles' in src_)
    check("a second Run now answers in a full sentence", '"An audit is already running. It finishes by itself; the Live tab shows how far it is."' in src_ and '"run already in progress"}' not in src_)
    audit.bazarr_conf = audit.bazarr_conf_real; audit.enqueue = real_q
except Exception as e: check("error-path cases run", False, repr(e))
# 2026-11-12 (#25): Find my apps skipped Sportarr: it answers /ping with "pong", its page title is "Sportarr", and a copy whose page says "Sonarr"
# names itself only in initialize.json's instanceName
try:
    import threading as _th
    from http.server import ThreadingHTTPServer as _TS, BaseHTTPRequestHandler as _BH
    def _fake(title, inst, pong):
        class H(_BH):
            def log_message(self, *a): pass
            def do_GET(self):
                b = {"/ping": ('"pong"' if pong else '{"status": "OK"}'), "/": f"<html><head><title>{title}</title></head></html>", "/initialize.json": json.dumps({"apiKey": "secret-not-kept", "instanceName": inst})}.get(self.path.split("?")[0])
                if b is None: self.send_response(404); self.end_headers(); return
                self.send_response(200); self.end_headers(); self.wfile.write(b.encode())
        srv = _TS(("127.0.0.1", 0), H); _th.Thread(target=srv.serve_forever, daemon=True).start(); return srv, f"http://127.0.0.1:{srv.server_address[1]}"
    s1_, u1 = _fake("Sportarr", "Sportarr", True); s2_, u2 = _fake("Sonarr", "Sportarr", False); s3_, u3 = _fake("Sonarr", "Sonarr", False)
    old_hip = audit.HOST_IP; audit.HOST_IP = ""
    d_ = audit.discover_services([u1]); k1 = {f["kind"]: f["url"] for f in d_["found"]}
    check("Find my apps offers a Sportarr that answers 'pong' as Sportarr, not as Sonarr", k1.get("sportarr") == u1 and k1.get("sonarr") != u1, d_["found"])
    d_ = audit.discover_services([u2]); k2 = {f["kind"]: f["url"] for f in d_["found"]}
    check("a Sportarr whose page says Sonarr is told apart by its instance name", k2.get("sportarr") == u2 and k2.get("sonarr") != u2, d_["found"])
    d_ = audit.discover_services([u3]); k3 = {f["kind"]: f["url"] for f in d_["found"]}
    check("a real Sonarr stays Sonarr", k3.get("sonarr") == u3 and "sportarr" not in k3, d_["found"])
    check("the key in initialize.json never reaches the answer", "secret-not-kept" not in json.dumps(d_))
    audit.HOST_IP = old_hip
    for x_ in (s1_, s2_, s3_): x_.shutdown()
except Exception as e: check("Sportarr discovery case runs", False, repr(e))
# 2026-11-18 (Q39 long-open page bot): a page left open while nothing ran never looked again, so the nightly results needed a reload
ui_ = open(os.path.join(ROOT, "ui.html")).read()
check("the page asks /health once a minute while idle and refreshes when a run started or finished", "++QUIET%6===0" in ui_ and "fetch('health?'" in ui_)
# 2026-11-18 (Q36 sign-in bot): the read-only account form read the main password from the closed 'change the password' box
check("the read-only account form has its own main-password field for a browser let in without signing in", 'id="vw-current"' in ui_ and "$('#vw-current')" in ui_)

# ---- the trash (2026-12-16 review). Files live under a fake media root, so trash paths look like production's.
MEDIA16 = os.path.join(TMP, "data16"); TRASH16 = os.path.join(MEDIA16, "media", ".media-audit-trash")
def trash16():
    """A fresh fake library + trash; returns a function that puts the real settings back."""
    import shutil
    shutil.rmtree(MEDIA16, ignore_errors=True); os.makedirs(TRASH16)
    keep = (getattr(audit, "MEDIA_ROOT", "/data"), audit.TRASH_DIR, dict(audit.TRASH_KEEP), audit.RESTORE_SEEN_S, audit.api)
    audit.MEDIA_ROOT, audit.TRASH_DIR, audit.RESTORE_SEEN_S = MEDIA16, TRASH16, 0
    audit.api = lambda base, key, path, *a, **k: {"id": 1} if path == "command" else []
    conn.execute("DELETE FROM regrab"); conn.commit()
    def back(): audit.MEDIA_ROOT, audit.TRASH_DIR, audit.RESTORE_SEEN_S, audit.api = keep[0], keep[1], keep[3], keep[4]; audit.TRASH_KEEP.clear(); audit.TRASH_KEEP.update(keep[2])
    return back
def put16(rel, text):
    p = os.path.join(MEDIA16, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(text); return p
def rows16(name): return sorted((t for t in audit.trash_list() if t["name"] == name), key=lambda t: t["dest"])

# A: a second move of the same file on the same day replaced the first one in the trash (two file-rewriting fixes on one file, or a second
# re-grab of a replacement with the same name), and the automatic restore then brought back the replacement: the true original was gone.
try:
    back = trash16()
    p = put16("media/tv/Show/Season 01/Show - S01E01.mkv", "ORIGINAL"); m1 = time.time() - 9 * 86400; os.utime(p, (m1, m1))
    d1, _ = audit.quarantine(conn, p, "ui fixheader by test", "regrab", sidecars=False)
    open(p, "w").write("AFTER THE FIRST FIX"); m2 = time.time() - 3600; os.utime(p, (m2, m2)); d2, _ = audit.quarantine(conn, p, "ui fixtag mp4 remux by test", "regrab", sidecars=False)
    r_ = rows16("Show - S01E01.mkv")
    check("A: two moves of one file on one day keep both versions in the trash", d1 != d2 and sorted(open(x).read() for x in (d1, d2)) == ["AFTER THE FIRST FIX", "ORIGINAL"], (d1, d2))
    check("A: the Trash tab lists both, each with its own reason and the library path", len(r_) == 2 and {x["why"] for x in r_} == {"ui fixheader by test", "ui fixtag mp4 remux by test"} and all(x["original"] == p for x in r_), r_)
    day_ = datetime.date.today().isoformat()
    check("A: the first move keeps the usual place, the second goes into a numbered folder under the same date",
          d1 == os.path.join(TRASH16, "regrab", day_, "media/tv/Show/Season 01/Show - S01E01.mkv") and d2 == os.path.join(TRASH16, "regrab", day_, "+2", "media/tv/Show/Season 01/Show - S01E01.mkv"), (d1, d2))
    check("A: both keep the file's own time, not the time they were moved (H6)", [os.stat(x).st_mtime for x in (d1, d2)] == [m1, m2], [os.stat(x).st_mtime for x in (d1, d2)])
    os.remove(os.path.join(TRASH16, "LOG.txt"))
    check("A: without the log, the library path of the numbered copy is still read from its place", [x["original"] for x in rows16("Show - S01E01.mkv")] == [p, p], rows16("Show - S01E01.mkv"))
    # purge still goes by the date folder, numbered folders included
    old_ = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    os.rename(os.path.join(TRASH16, "regrab", day_), os.path.join(TRASH16, "regrab", old_))
    n_ = audit.purge_trash(conn)
    check("A: past its retention, a numbered copy is purged with its date folder", n_ == 2 and not rows16("Show - S01E01.mkv") and not os.path.exists(os.path.join(TRASH16, "regrab", old_)), (n_, rows16("Show - S01E01.mkv")))
    # a re-grab, the same-named replacement re-grabbed again the same day, nothing arrives: the true original comes back
    p = put16("media/tv/Show/Season 01/Show - S01E02.mkv", "TRUE ORIGINAL"); s_ = put16("media/tv/Show/Season 01/Show - S01E02.en.srt", "ORIGINAL SUBS")
    d1, m1 = audit.quarantine(conn, p, "ui regrab WRONG_LANGUAGE by test", "regrab"); audit.record_regrab(conn, "sonarr", "series", 7, 701, [70], "Show S01E02", p, d1, "WRONG_LANGUAGE", "test")
    put16("media/tv/Show/Season 01/Show - S01E02.mkv", "REPLACEMENT"); put16("media/tv/Show/Season 01/Show - S01E02.en.srt", "REPLACEMENT SUBS")
    d2, m2 = audit.quarantine(conn, p, "ui regrab WRONG_LANGUAGE by test", "regrab"); audit.record_regrab(conn, "sonarr", "series", 7, 702, [70], "Show S01E02", p, d2, "WRONG_LANGUAGE", "test")
    check("A: each re-grab keeps its own file and subtitles in the trash", d1 != d2 and m1 == m2 == ["Show - S01E02.mkv", "Show - S01E02.en.srt"] and open(d1).read() == "TRUE ORIGINAL" and open(d2).read() == "REPLACEMENT", (d1, d2, m1, m2))
    conn.execute("UPDATE regrab SET ts=ts-5*86400"); conn.commit()
    out_ = regrabs_answered(conn, {"sonarr": ("http://x", "k", "series")}, [], {}, time.time())
    st_ = conn.execute("SELECT trash_dest, status, note FROM regrab ORDER BY id").fetchall()
    check("A: nothing imported: the true original comes back, not the replacement", open(p).read() == "TRUE ORIGINAL" and open(s_).read() == "ORIGINAL SUBS", (open(p).read(), open(s_).read(), out_))
    check("A: the later re-grab says the earlier original was put back, and its copy stays in the trash", [x[1] for x in st_] == ["restored", "restored"] and "first re-download was put back" in st_[1][2]
          and open(d2).read() == "REPLACEMENT", st_)
    # quarantine: a shorter name never takes the subtitles of a longer one in the same folder
    a_ = put16("media/movies/Movie (2020)/Movie.2020.mkv", "A"); put16("media/movies/Movie (2020)/Movie.2020.Extended.mkv", "EXT")
    ext_srt = put16("media/movies/Movie (2020)/Movie.2020.Extended.en.srt", "EXT SUBS"); put16("media/movies/Movie (2020)/Movie.2020.en.srt", "A SUBS")
    da_, ma_ = audit.quarantine(conn, a_, "ui regrab by test", "regrab")
    check("A: moving Movie.2020.mkv leaves Movie.2020.Extended's subtitles in the library", ma_ == ["Movie.2020.mkv", "Movie.2020.en.srt"] and os.path.exists(ext_srt), ma_)
    sub_rows = rows16("Movie.2020.en.srt")
    check("A: a sidecar is listed with its exact library path and the reason of its move", len(sub_rows) == 1 and sub_rows[0]["original"] == os.path.join(os.path.dirname(a_), "Movie.2020.en.srt") and sub_rows[0]["why"] == "ui regrab by test", sub_rows)
    # a file outside the media root stays inside its date folder (it used to climb out of it with '..' and was never purged)
    outside = os.path.join(TMP, "elsewhere16", "x.mkv"); os.makedirs(os.path.dirname(outside)); open(outside, "w").write("x")
    do_, _ = audit.quarantine(conn, outside, "test", "dedupe", sidecars=False)
    check("A: a file from outside the media root is kept below the date folder", do_.startswith(os.path.join(TRASH16, "dedupe", day_) + os.sep) and rows16("x.mkv")[0]["original"] == outside, do_)
    back()
except Exception as e:
    import traceback; traceback.print_exc(); check("A: trash case runs", False, repr(e))

# B: Put back on Movie.2020.mkv also brought back a separately trashed Movie.2020.Extended.mkv (anything in that day's folder whose name
# started with 'Movie.2020.'), and replaced a newer .en.srt in the library with the old one.
try:
    back = trash16(); mdir = "media/movies/Movie (2020)"
    a_ = put16(f"{mdir}/Movie.2020.mkv", "A"); s_ = put16(f"{mdir}/Movie.2020.en.srt", "OLD SUBS"); x_ = put16(f"{mdir}/Movie.2020.Extended.mkv", "EXT")
    da_, ma_ = audit.quarantine(conn, a_, "ui regrab by test", "regrab"); dx_, mx_ = audit.quarantine(conn, x_, "ui quarantine by test", "regrab")   # same day, same folder in the trash
    put16(f"{mdir}/Movie.2020.en.srt", "NEW SUBS")   # Bazarr found a newer subtitle meanwhile
    c_, o_ = audit.ui_restore(conn, {"dest": da_}, "test")
    check("B: Put back brings the file back", c_ == 200 and open(a_).read() == "A", (c_, o_))
    check("B: a separately trashed file with a longer name stays in the trash", not os.path.exists(x_) and os.path.exists(dx_), os.listdir(os.path.join(MEDIA16, mdir)))
    check("B: a newer subtitle in the library is kept, the old one stays in the trash and is still listed", open(s_).read() == "NEW SUBS" and len(rows16("Movie.2020.en.srt")) == 1, rows16("Movie.2020.en.srt"))
    check("B: the answer says in plain words what stayed in the trash", "Movie.2020.en.srt stayed in the trash because a newer file of that name is in the library now" == o_.get("note"), o_)
    os.remove(s_); c_, o_ = audit.ui_restore(conn, {"dest": rows16("Movie.2020.en.srt")[0]["dest"]}, "test")
    check("B: the old subtitle can still be put back on its own, and only it comes back", c_ == 200 and open(s_).read() == "OLD SUBS" and os.path.exists(dx_), (c_, o_))
    # a move from before this fix (no move id in LOG.txt): only the subtitles stamped into the trash with it, never those of a longer name
    # or one that went to the trash on its own
    day_ = os.path.join(TRASH16, "regrab", datetime.date.today().isoformat(), "media", "tv", "Old", "Season 01"); os.makedirs(day_); lib_ = os.path.join(MEDIA16, "media", "tv", "Old", "Season 01")
    for n_ in ("Old - S01E01.mkv", "Old - S01E01.en.srt", "Old - S01E01.nfo", "Old - S01E01.Extended.mkv", "Old - S01E01.Extended.en.srt", "Old - S01E01.fr.srt", "Old - S01E01.de.srt"): open(os.path.join(day_, n_), "w").write(n_)
    later = time.time() + 600; os.utime(os.path.join(day_, "Old - S01E01.de.srt"), (later, later))   # moved ten minutes later, on another occasion
    with open(os.path.join(TRASH16, "LOG.txt"), "a") as fh:
        fh.write(f"2026-12-01T05:00:00\tregrab WRONG_LANGUAGE sonarr:Old\t{lib_}/Old - S01E01.mkv\t->\t{day_}/Old - S01E01.mkv\n")
        fh.write(f"2026-12-01T06:00:00\tAI subtitles redone\t{lib_}/Old - S01E01.fr.srt\t->\t{day_}/Old - S01E01.fr.srt\n")
    left_ = audit.restore_file(os.path.join(day_, "Old - S01E01.mkv"), os.path.join(lib_, "Old - S01E01.mkv"))
    check("B: an older move brings back only the subtitles and info file that went with it", sorted(os.listdir(lib_)) == ["Old - S01E01.en.srt", "Old - S01E01.mkv", "Old - S01E01.nfo"] and left_ == "", sorted(os.listdir(lib_)))
    try: audit.restore_file(os.path.join(day_, "Old - S01E01.Extended.mkv"), os.path.join(lib_, "Old - S01E01.mkv")); check("B: a file in the library is never replaced by a restore", False)
    except FileExistsError: check("B: a file in the library is never replaced by a restore", open(os.path.join(lib_, "Old - S01E01.mkv")).read() == "Old - S01E01.mkv")
    back()
except Exception as e:
    import traceback; traceback.print_exc(); check("B: restore case runs", False, repr(e))

# F: the re-grab wait (4 days) and the trash retention are set separately; with a retention shorter than the wait, or 'Delete all now',
# the original of a re-download that was still waiting was deleted, and the re-grab then ended as 'lost'.
try:
    back = trash16(); audit.REGRAB_WAIT_DAYS = 4.0; sdir = "media/tv/Show/Season 01"
    p = put16(f"{sdir}/Show - S01E03.mkv", "ORIGINAL 3"); s_ = put16(f"{sdir}/Show - S01E03.en.srt", "SUBS 3")
    d1, _ = audit.quarantine(conn, p, "regrab WRONG_LANGUAGE sonarr:Show S01E03", "regrab"); audit.record_regrab(conn, "sonarr", "series", 7, 703, [73], "Show S01E03", p, d1, "WRONG_LANGUAGE", "nightly")
    conn.execute("UPDATE regrab SET ts=ts-5*86400"); conn.commit()
    o_ = put16(f"{sdir}/Show - S01E09.mkv", "NO ONE WAITS"); do_, _ = audit.quarantine(conn, o_, "ui fixheader by test", "regrab", sidecars=False)
    audit.TRASH_KEEP["regrab"] = -1   # today's folder is past its retention
    n_ = audit.purge_trash(conn)
    check("F: the nightly purge keeps the original and subtitles a waiting re-download needs, and purges the rest", n_ == 1 and os.path.exists(d1) and len(rows16("Show - S01E03.en.srt")) == 1 and not os.path.exists(do_), (n_, os.path.exists(d1), os.path.exists(do_)))
    out_ = regrabs_answered(conn, {"sonarr": ("http://x", "k", "series")}, [], {}, time.time())
    check("F: nothing imported after the wait: the original comes back instead of being 'lost'", open(p).read() == "ORIGINAL 3" and open(s_).read() == "SUBS 3" and out_ and ": restored - " in out_[0], out_)
    p4 = put16(f"{sdir}/Show - S01E04.mkv", "ORIGINAL 4"); put16(f"{sdir}/Show - S01E04.en.srt", "SUBS 4")
    d4, _ = audit.quarantine(conn, p4, "ui regrab by test", "regrab"); audit.record_regrab(conn, "sonarr", "series", 7, 704, [74], "Show S01E04", p4, d4, "WRONG_LANGUAGE", "test")
    dd_, _ = audit.quarantine(conn, put16(f"{sdir}/Show.S01E04.720p.mkv", "DUP"), "dedupe", "dedupe")
    c_, o_ = audit.ui_purge(conn, {"kind": "all"}, "test")
    check("F: 'Delete all now' keeps what a waiting re-download needs and says so in plain words", c_ == 200 and o_["kept"] == 2 and o_["deleted"] == 1 and os.path.exists(d4) and not os.path.exists(dd_)
          and o_["note"] == audit.SAY_PURGE_KEPT.format(n=2), o_)
    conn.execute("UPDATE regrab SET status='imported' WHERE trash_dest=?", (d4,)); conn.commit()
    c_, o_ = audit.ui_purge(conn, {"kind": "all"}, "test")
    check("F: once the re-download is decided, the trash empties as usual", c_ == 200 and o_["deleted"] == 2 and o_["kept"] == 0 and not audit.trash_list(), o_)
    back()
except Exception as e:
    import traceback; traceback.print_exc(); check("F: purge case runs", False, repr(e))

# QA r4 L11: when the wait was over and the app listed nothing for the title on that audit - because it was down, or its list broke off partway -
# the original was put back from the trash although nobody could ask the app. A new copy imported under another name then sat next to it.
# Now: no answer, nothing done that night; the re-download says "waiting on <App>" where pending ones are shown; put back only when the app answered.
try:
    back = trash16(); audit.REGRAB_WAIT_DAYS = 4.0; sdir = "media/tv/Harbor Tales/Season 01"; apps11 = {"sonarr": ("http://x", "k", "series")}; audit.NOFILE.clear()   # Sonarr is down: it is in no list
    p = put16(f"{sdir}/Harbor Tales - S01E05.mkv", "ORIGINAL 5"); d5, _ = audit.quarantine(conn, p, "regrab WRONG_LANGUAGE sonarr:Harbor Tales S01E05", "regrab")
    audit.record_regrab(conn, "sonarr", "series", 8, 805, [85], "Harbor Tales S01E05", p, d5, "WRONG_LANGUAGE", "nightly")
    p6 = put16(f"{sdir}/Harbor Tales - S01E06.mkv", "ORIGINAL 6"); d6, _ = audit.quarantine(conn, p6, "regrab WRONG_LANGUAGE sonarr:Harbor Tales S01E06", "regrab")
    audit.record_regrab(conn, "sonarr", "series", 8, 806, [86], "Harbor Tales S01E06", p6, d6, "WRONG_LANGUAGE", "nightly")
    conn.execute("UPDATE regrab SET ts=ts-5*86400"); conn.commit(); said = audit.SAY_REGRAB_WAITING.format(app="Sonarr")
    out_ = audit.check_regrabs(conn, apps11, [], {}, time.time()); st_ = conn.execute("SELECT status, note FROM regrab ORDER BY id").fetchall()
    check("L11: the wait is over but the app did not answer: nothing is put back, the re-download stays pending", not os.path.exists(p) and not os.path.exists(p6) and os.path.exists(d5) and [x[0] for x in st_] == ["pending", "pending"] and out_ == [], (out_, st_))
    check("L11: its note says it is waiting on the app", [x[1] for x in st_] == [said, said] and said.startswith("waiting on Sonarr: "), st_)
    audit.TRASH_KEEP["regrab"] = -1; n_ = audit.purge_trash(conn); c_, o_ = audit.ui_purge(conn, {"kind": "all"}, "test")
    check("L11: while it waits on the app, neither the nightly purge nor 'Delete all now' takes the original, however long the app stays away", n_ == 0 and c_ == 200 and o_["kept"] == 2 and o_["deleted"] == 0 and os.path.exists(d5) and os.path.exists(d6), (n_, o_))
    st11 = [r for r in audit.ui_state(conn)["regrabs"] if r["label"] == "Harbor Tales S01E05"]; need11 = [n for n in audit.today_summary(conn)["needs"] if n.get("kind") == "regrab" and n["title"] == "Harbor Tales S01E05"]
    check("L11: the page's list of re-downloads says which app it waits on", len(st11) == 1 and st11[0]["waiting_on"] == "Sonarr" and st11[0]["status"] == "pending" and st11[0]["note"] == said, st11)
    check("L11: ...and so does Today's 'Needs you', instead of 'comes back within a day'", len(need11) == 1 and need11[0]["why"] == "W" + said[1:], need11)
    ui11 = open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read()
    check("L11: the page shows 'waiting on <App>' beside the status, and no 'auto-restore after' promise on such a row", "waiting on ${esc(str(x.waiting_on))}" in ui11 and "x.status==='pending'&&!x.waiting_on?` · auto-restore after" in ui11)
    audit.check_regrabs(conn, apps11, [], {}, time.time())
    check("L11: a second night without an answer: still waiting, and Actions says so once, not every night", [x[0] for x in conn.execute("SELECT status FROM regrab ORDER BY id")] == ["pending", "pending"] and os.path.exists(d5)
          and conn.execute("SELECT COUNT(*) FROM action WHERE label='Harbor Tales S01E05' AND result=?", (said,)).fetchone()[0] == 1, conn.execute("SELECT kind, result FROM action WHERE label='Harbor Tales S01E05'").fetchall())
    # the app is back. For episode 6 it lists a new copy under another name; for episode 5 it lists no file.
    new6 = put16(f"{sdir}/Harbor Tales - S01E06 - Low Tide.mkv", "NEW COPY 6"); audit.NOFILE["sonarr"] = {85: (8, 1, 5, True)}
    out_ = audit.check_regrabs(conn, apps11, [dict(app="sonarr", parent_id=8, fid=906, ep_ids=[86], path=new6, mtime=time.time(), disk_size=os.path.getsize(new6), label="Harbor Tales S01E06")], {}, time.time())
    st_ = conn.execute("SELECT status, note FROM regrab ORDER BY id").fetchall()
    check("L11: the app answers and lists a new copy under another name: that is the outcome, the original is not put back beside it", st_[1][0] == "imported" and not os.path.exists(p6) and os.path.exists(d6), st_)
    check("L11: the app answers and lists no file: now the original comes back", st_[0][0] == "restored" and open(p).read() == "ORIGINAL 5" and not os.path.exists(d5), st_)
    check("L11: nothing says 'waiting on' any more", not [r for r in audit.ui_state(conn)["regrabs"] if r.get("waiting_on")], [r.get("waiting_on") for r in audit.ui_state(conn)["regrabs"]])
    # the app was away on one night only and the wait is not over after all (the setting was raised): an ordinary wait again
    p7 = put16(f"{sdir}/Harbor Tales - S01E07.mkv", "ORIGINAL 7"); d7, _ = audit.quarantine(conn, p7, "regrab WRONG_LANGUAGE sonarr:Harbor Tales S01E07", "regrab")
    audit.record_regrab(conn, "sonarr", "series", 8, 807, [87], "Harbor Tales S01E07", p7, d7, "WRONG_LANGUAGE", "nightly"); conn.execute("UPDATE regrab SET ts=ts-5*86400 WHERE trash_dest=?", (d7,)); conn.commit()
    audit.NOFILE.clear(); audit.check_regrabs(conn, apps11, [], {}, time.time()); audit.REGRAB_WAIT_DAYS = 9.0; audit.NOFILE["sonarr"] = {}; audit.check_regrabs(conn, apps11, [], {}, time.time())
    check("L11: once the app answers and there is still time, the row is an ordinary wait again", conn.execute("SELECT status, note FROM regrab WHERE trash_dest=?", (d7,)).fetchone() == ("pending", audit.REGRAB_PENDING) and os.path.exists(d7))
    # every app is down, so the audit stops before it looks at anything: the row still says whom it waits on
    conn.execute("UPDATE regrab SET ts=ts-9*86400 WHERE trash_dest=?", (d7,)); conn.commit(); real_apps = audit.arr_apps; audit.arr_apps = lambda: apps11; deps11 = dict(audit.DEPS)
    def down(*a, **k): raise OSError("connection refused")
    audit.api = down; audit.run_once(); audit.arr_apps = real_apps; audit.DEPS.clear(); audit.DEPS.update(deps11)
    check("L11: an audit that stops because no app answered still marks the re-download as waiting on its app, and touches nothing", conn.execute("SELECT status, note FROM regrab WHERE trash_dest=?", (d7,)).fetchone() == ("pending", said) and os.path.exists(d7) and not os.path.exists(p7),
          conn.execute("SELECT status, note FROM regrab WHERE trash_dest=?", (d7,)).fetchone())
    back(); audit.NOFILE.clear()
except Exception as e:
    import traceback; traceback.print_exc(); check("L11: waiting-on-the-app case runs", False, repr(e))

# QA r5 L1: a re-download whose app was taken out of Setup waited for ever: "did not answer on the last audit" every night (it was never asked),
# one log line a night, and its original held in the trash for good. Now, once the wait is over, it is given up and says why in plain words; nothing
# is put back or deleted by that step, the original stays in the trash with its usual clean-up date, and Put back still brings it back.
# QA r7 L5: ...but an app can be missing from Setup on one audit only (its key file not readable yet at boot, an address cleared and typed again).
# It is given up only when it is still missing on an audit a day or more after the first one that missed it; until then it waits and says why.
try:
    back = trash16(); audit.REGRAB_WAIT_DAYS = 4.0; sdir = "media/tv/Harbor Tales/Season 02"; audit.NOFILE.clear(); only_sonarr = {"sonarr": ("http://x", "k", "series")}
    with_w = dict(only_sonarr, whisparr=("http://w", "k", "series")); conn.execute("DELETE FROM kv WHERE k='regrab_unset_since'"); conn.commit(); t0 = time.time(); D = 86400
    def gone_app(n_):
        p_ = put16(f"{sdir}/Harbor Tales - S02E0{n_}.mkv", f"ORIGINAL W{n_}"); d_, _ = audit.quarantine(conn, p_, f"regrab WRONG_LANGUAGE whisparr:Harbor Tales S02E0{n_}", "regrab")
        audit.record_regrab(conn, "whisparr", "series", 9, 900 + n_, [90 + n_], f"Harbor Tales S02E0{n_}", p_, d_, "WRONG_LANGUAGE", "nightly")
        conn.execute("UPDATE regrab SET ts=ts-5*86400 WHERE trash_dest=?", (d_,)); conn.commit(); return p_, d_
    def st_of(d_): return conn.execute("SELECT status, note FROM regrab WHERE trash_dest=?", (d_,)).fetchone()
    pw, dw = gone_app(1); said_w = audit.SAY_REGRAB_NOT_SET_UP.format(app="Whisparr"); now_w = audit.SAY_REGRAB_UNSET_NOW.format(app="Whisparr")
    out_ = audit.check_regrabs(conn, only_sonarr, [], {}, t0)   # Whisparr is not among the apps on this audit
    check("r7 L5: missing from Setup on one audit: the re-download waits, and says the app is not set up right now", st_of(dw) == ("pending", now_w) and out_ == [] and os.path.exists(dw) and not os.path.exists(pw), (st_of(dw), out_))
    check("r7 L5: ...in plain words, without 'did not answer', and saying what happens if it stays away", now_w.startswith("waiting on Whisparr: it is not set up in Auditarr right now") and "did not answer" not in now_w and "a day" in now_w and "Put back" in now_w, now_w)
    st0 = [r for r in audit.ui_state(conn)["regrabs"] if r["label"] == "Harbor Tales S02E01"]; need0 = [n for n in audit.today_summary(conn)["needs"] if n.get("kind") == "regrab" and n["title"] == "Harbor Tales S02E01"]
    check("r7 L5: the page shows 'waiting on Whisparr', and Today's 'Needs you' says the same sentence", len(st0) == 1 and st0[0]["waiting_on"] == "Whisparr" and len(need0) == 1 and need0[0]["why"] == "W" + now_w[1:], (st0, need0))
    audit.check_regrabs(conn, only_sonarr, [], {}, t0 + 6 * 3600)
    check("r7 L5: missing again on an audit the same day: still waiting", st_of(dw) == ("pending", now_w), st_of(dw))
    audit.check_regrabs(conn, with_w, [], {}, t0 + 12 * 3600)   # it is back (and did not answer for the title this time)
    audit.check_regrabs(conn, only_sonarr, [], {}, t0 + D + 60)
    check("r7 L5: set up again in between, then missing a day after the first absence: the count starts afresh, still waiting", st_of(dw) == ("pending", now_w), st_of(dw))
    out_ = audit.check_regrabs(conn, only_sonarr, [], {}, t0 + 2 * D + 120)
    st_ = st_of(dw)
    check("r5 L1 / r7 L5: still missing on an audit a day after the first one that missed it: given up, not left waiting for ever", st_ == ("given_up", said_w) and len(out_) == 1 and "given_up" in out_[0], (st_, out_))
    check("r5 L1: it says so in plain words: the app is not set up, and the original is in the trash for Put back", said_w.startswith("Whisparr is no longer set up") and "Put back" in said_w and "did not answer" not in said_w, said_w)
    check("r5 L1: nothing is put back and nothing is deleted: the original stays in the trash", os.path.exists(dw) and not os.path.exists(pw), (os.path.exists(dw), os.path.exists(pw)))
    audit.check_regrabs(conn, only_sonarr, [], {}, t0 + 3 * D)
    check("r5 L1: the next audit leaves it alone: one 'given up' line in Actions, not one a night", conn.execute("SELECT COUNT(*) FROM action WHERE label='Harbor Tales S02E01' AND kind='regrab-check' AND result LIKE 'given_up:%'").fetchone()[0] == 1,
          conn.execute("SELECT result FROM action WHERE label='Harbor Tales S02E01'").fetchall())
    st1 = [r for r in audit.ui_state(conn)["regrabs"] if r["label"] == "Harbor Tales S02E01"]; need1 = [n for n in audit.today_summary(conn)["needs"] if n.get("kind") == "regrab" and n["title"] == "Harbor Tales S02E01"]
    check("r5 L1: the page's list and Today's 'Needs you' say the same sentence, and no 'waiting on' any more", len(st1) == 1 and st1[0]["status"] == "given_up" and not st1[0]["waiting_on"] and len(need1) == 1 and need1[0]["why"] == said_w, (st1, need1))
    c_, o_ = audit.ui_restore(conn, {"dest": dw}, "test")
    check("r5 L1: Put back brings the original back and closes the row", c_ == 200 and open(pw).read() == "ORIGINAL W1" and conn.execute("SELECT status FROM regrab WHERE orig_path=?", (pw,)).fetchone()[0] == "restored"
          and not [n for n in audit.today_summary(conn)["needs"] if n.get("title") == "Harbor Tales S02E01"], (c_, o_))
    conn.execute("DELETE FROM kv WHERE k='regrab_unset_since'"); conn.commit()
    pw2, dw2 = gone_app(2); audit.regrabs_unasked(conn, t0, only_sonarr)   # an audit that stops because no app listed anything
    check("r7 L5: an audit that stops early waits the same way on a first absence, and touches nothing", st_of(dw2) == ("pending", now_w) and os.path.exists(dw2) and not os.path.exists(pw2), st_of(dw2))
    audit.regrabs_unasked(conn, t0 + D, only_sonarr)
    check("r5 L1: ...and gives it up the same way a day later, and touches nothing", st_of(dw2) == ("given_up", said_w) and os.path.exists(dw2) and not os.path.exists(pw2), st_of(dw2))
    conn.execute("DELETE FROM kv WHERE k='regrab_unset_since'"); conn.commit()
    pw3, dw3 = gone_app(3); audit.check_regrabs(conn, only_sonarr, [], {}, t0); audit.check_regrabs(conn, only_sonarr, [], {}, t0 + 19 * 3600)
    check("QA r8 N8: missing again on an audit 19 hours later (the same day's evening): still waiting", st_of(dw3) == ("pending", now_w), st_of(dw3))
    audit.check_regrabs(conn, only_sonarr, [], {}, t0 + D - 0.4)
    check("QA r8 N8: the next nightly audit, which started 0.4 s earlier in the day than the first: given up (24 h to the second missed it half the time)", st_of(dw3) == ("given_up", said_w), st_of(dw3))
    back(); audit.NOFILE.clear()
except Exception as e:
    import traceback; traceback.print_exc(); check("r5 L1 / r7 L5: app-not-set-up case runs", False, repr(e))

# H: the nightly duplicate clean-up trusted the list read at the start of the run: when the managed copy had gone (or broke) since, the
# duplicate - by then the only copy - still went to the trash.
try:
    back = trash16(); real_probe = audit.ffprobe; real_dedupe = audit.DEDUPE; hdir = "media/tv/Other/Season 01"
    probe_ok = {"v": True}; audit.ffprobe = lambda path: (True, {"streams": [{"codec_type": "video"}]}) if probe_ok["v"] else (False, {"error": "x"})
    def dedupe16(case, spoil):
        m_ = put16(f"{hdir}/Other - S01E0{case}.mkv", "MANAGED"); dup_ = put16(f"{hdir}/Other.S01E0{case}.720p.mkv", "DUPLICATE")
        fid_ = f"dup16{case}"; conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,1,5,0)",
                                            (fid_, "disk", case, "DUPLICATE_VIDEO", "medium", os.path.basename(dup_), dup_, "d", 1, 1)); conn.commit()
        items_ = [dict(app="sonarr", fid=800 + case, path=m_, missing=False, probe_ok=True, disk_size=7, label=f"Other S01E0{case}")]
        spoil(m_); audit.DEDUPE = "on"; n_ = audit.do_dedupe(conn, items_, time.time())
        conn.execute("UPDATE finding SET resolved_at=1 WHERE id=?", (fid_,)); conn.commit()
        res_ = (conn.execute("SELECT result FROM action WHERE kind='dedupe' AND target=? ORDER BY rowid DESC LIMIT 1", (fid_,)).fetchone() or [""])[0]
        return n_, os.path.exists(dup_), res_
    n_, there, res_ = dedupe16(1, os.remove)
    check("H: the managed copy vanished since the listing: the duplicate stays, and Actions says why", n_ == 0 and there and "the managed copy is gone now" in res_, (n_, there, res_))
    n_, there, res_ = dedupe16(2, lambda m: open(m, "w").close())
    check("H: the managed copy is empty now: the duplicate stays", n_ == 0 and there and "the managed copy is empty now" in res_, (n_, there, res_))
    probe_ok["v"] = False; n_, there, res_ = dedupe16(3, lambda m: None); probe_ok["v"] = True
    check("H: the managed copy cannot be read now: the duplicate stays", n_ == 0 and there and "cannot be read now" in res_, (n_, there, res_))
    n_, there, res_ = dedupe16(4, lambda m: None)
    check("H: a healthy managed copy: the duplicate goes to the trash as before", n_ == 1 and not there and "moved 1 file(s)" in res_, (n_, there, res_))
    audit.ffprobe = real_probe; audit.DEDUPE = real_dedupe; back()
except Exception as e:
    import traceback; traceback.print_exc(); check("H: dedupe case runs", False, repr(e))

# J: a restart in the middle of a remux left 'Show.fixsync.tmp.mkv' beside the file; the scan reported it as an unknown or duplicate video
# (with a Move to trash button, even while a repair was still writing it) and nothing ever cleaned it up.
try:
    back = trash16(); jdir = "media/tv/Third/Season 01"; root_ = os.path.join(MEDIA16, "media", "tv")
    mj = put16(f"{jdir}/Third - S01E01.mkv", "MANAGED"); tj = put16(f"{jdir}/Third - S01E01.fixsync.tmp.mkv", "HALF MADE")
    tj_sub = put16(f"{jdir}/Third - S01E01.fixheader.tmp.mkv", "HALF MADE 2"); tj_srt = put16(f"{jdir}/Third - S01E01.fixheader.tmp.mkv.eng.srt", "1")
    orphan_tmp = put16(f"{jdir}/Gone - S01E02.subsync.tmp.mkv", "ORIGINAL IS GONE")
    mp4_ = put16(f"{jdir}/Third - S01E05.mp4", "MANAGED MP4"); rw_ = put16(f"{jdir}/Third - S01E05.remux.tmp.mkv", "HALF REWRAP")
    left_ = []; found_ = audit.orphan_scan([dict(app="sonarr", path=mj, missing=False), dict(app="sonarr", path=mp4_, missing=False)], {"sonarr": [root_]}, left_)
    check("J: a half-made copy beside its original is not reported as a video of the library", not [f for _, _, f, _ in found_ if f in (tj, tj_sub, rw_)] and sorted(left_) == sorted([tj, tj_sub, rw_]), (found_, left_))
    check("J: a half-made rewrap (.mkv) belongs to the .mp4 it was made from", audit.tmp_original(rw_) == mp4_, audit.tmp_original(rw_))
    check("J: one whose original is gone is still reported (nothing is hidden that someone must look at)", [c for c, _, f, _ in found_ if f == orphan_tmp] == ["ORPHAN_FILE"], found_)
    check("J: the tmp names of every repair map back to the file they copy", audit.tmp_original("/x/A.remux.tmp.mkv") == "/x/A.mkv" and audit.tmp_original("/x/A.fixtag.tmp.mp4") == "/x/A.mp4"
          and audit.tmp_original("/x/A.subsync.tmp.mkv") == "/x/A.mkv" and audit.tmp_original("/x/A.tmp.mkv") is None and audit.tmp_original("/x/A.mkv") is None)
    check("J: fresh half-made copies stay (a repair may still be writing them)", audit.clean_leftovers(conn, left_) == 0 and os.path.exists(tj) and os.path.exists(tj_sub))
    old_ = time.time() - 7 * 3600
    for f_ in (tj, tj_sub, tj_srt): os.utime(f_, (old_, old_))
    tok_ = audit.lock_take(mj, "fixing the audio delay")
    check("J: not while this app is working on the original", audit.clean_leftovers(conn, left_) == 0 and os.path.exists(tj)); audit.lock_drop(tok_)
    os.makedirs(audit.LOCK_DIR, exist_ok=True); mk_ = os.path.join(audit.LOCK_DIR, f"{os.stat(mj).st_ino}.lock"); json.dump(dict(app="Dedupearr", what="x", path=mj, since=time.time()), open(mk_, "w"))
    check("J: not while Dedupearr is working on the original", audit.clean_leftovers(conn, left_) == 0 and os.path.exists(tj)); os.remove(mk_)
    audit.READ_ONLY = True; audit.WRITE_LEDGER.clear()
    check("J: a read-only copy leaves them alone and tries no write", audit.clean_leftovers(conn, left_) == 0 and os.path.exists(tj) and not audit.WRITE_LEDGER, audit.WRITE_LEDGER); audit.READ_ONLY = False
    os.utime(rw_, (old_, old_)); n_ = audit.clean_leftovers(conn, left_); r_ = rows16("Third - S01E01.fixsync.tmp.mkv")
    check("J: stale ones go to the trash (kept like duplicates), never deleted", n_ == 3 and not os.path.exists(rw_) and open(mp4_).read() == "MANAGED MP4" and not os.path.exists(tj) and not os.path.exists(tj_sub) and r_ and r_[0]["kind"] == "dedupe" and "half-made copy" in r_[0]["why"], (n_, r_))
    check("J: the subtitles a stopped time-bar repair left go with its copy", not os.path.exists(tj_srt) and len(rows16(os.path.basename(tj_srt))) == 1)
    check("J: the original is untouched", open(mj).read() == "MANAGED")
    check("J: the nightly run cleans up what its scan found", "clean_leftovers(conn, leftovers)" in open(os.path.join(ROOT, "audit.py")).read())
    back()
except Exception as e:
    import traceback; traceback.print_exc(); check("J: leftover case runs", False, repr(e))

# H6 (2026-12-16): a move to the trash set the moved file's time to 'now'. A library file is often a hard link of a torrent download: one file
# with two names, so the seeding copy's time changed too (a torrent client may then re-check or re-download it). The file keeps its own times
# now; when it went to the trash is read from the log and its date folder, so the Trash tab, purge and Put back work as before.
try:
    back = trash16(); hdir6 = "media/tv/Linked/Season 01"
    v6 = put16(f"{hdir6}/Linked - S01E01.mkv", "SEEDING"); s6 = put16(f"{hdir6}/Linked - S01E01.en.srt", "SUBS")
    seed6 = os.path.join(MEDIA16, "torrents", "Linked.S01E01.mkv"); os.makedirs(os.path.dirname(seed6)); os.link(v6, seed6)   # the torrent client's name for the same file
    vt6 = (1_700_000_000_123_456_789, 1_700_000_100_987_654_321); st6 = (1_765_000_000_111_111_111, 1_765_000_000_222_222_222)   # a month-old video, a newer subtitle (atime, mtime in ns)
    os.utime(v6, ns=vt6); os.utime(s6, ns=st6)
    def times6(p_): st_ = os.stat(p_); return (st_.st_atime_ns, st_.st_mtime_ns)
    d6, m6 = audit.quarantine(conn, v6, "ui regrab by test", "regrab")
    sd6 = os.path.join(os.path.dirname(d6), os.path.basename(s6))
    check("H6: the seeding copy keeps its times when its library name goes to the trash", times6(seed6) == vt6, (times6(seed6), vt6))
    check("H6: in the trash, the file and its subtitle keep their own times, and the file is still the torrent's (same file, two names)",
          m6 == [os.path.basename(v6), os.path.basename(s6)] and times6(d6) == vt6 and times6(sd6) == st6 and os.stat(d6).st_ino == os.stat(seed6).st_ino, (m6, times6(d6), times6(sd6)))
    r6 = rows16(os.path.basename(v6)); today6 = datetime.date.today()
    check("H6: the Trash tab still knows when it was moved and when it is purged", len(r6) == 1 and r6[0]["quarantined"][:10] == today6.isoformat() and r6[0]["day"] == today6.isoformat()
          and r6[0]["purge_on"] == (today6 + datetime.timedelta(days=audit.TRASH_KEEP["regrab"])).isoformat(), r6)
    check("H6: a month-old file moved today is not purged early (purge goes by the day it was moved)", audit.purge_trash(conn) == 0 and os.path.exists(d6) and os.path.exists(sd6))
    c6_, o6_ = audit.ui_restore(conn, {"dest": d6}, "test")
    check("H6: Put back brings the file back with exactly its own times, still the torrent's file", c6_ == 200 and times6(v6) == vt6 and times6(seed6) == vt6 and os.stat(v6).st_ino == os.stat(seed6).st_ino, (c6_, o6_, times6(v6)))
    check("H6: the subtitle comes back with it (the log ties them together, not their times), with its own time", times6(s6) == st6 and open(s6).read() == "SUBS", times6(s6) if os.path.exists(s6) else "missing")
    # the trash on another disk: the file is copied, then its library name removed; the copy keeps the times, the torrent's file is left alone
    real_rename6 = os.rename
    def other_disk6(a_, b_):
        if os.path.realpath(str(b_)).startswith(os.path.realpath(TRASH16) + os.sep): raise OSError(18, "Invalid cross-device link")
        return real_rename6(a_, b_)
    os.rename = other_disk6
    try: d6b, _ = audit.quarantine(conn, v6, "ui regrab by test", "regrab", sidecars=False)
    finally: os.rename = real_rename6
    check("H6: moved to a trash on another disk, the copy keeps the time and the seeding copy is untouched",   # modified time only: the copy reads the file, which may update its last-read time, as any reader does
          times6(d6b)[1] == vt6[1] and times6(seed6)[1] == vt6[1] and open(seed6).read() == "SEEDING" and not os.path.exists(v6) and os.stat(d6b).st_ino != os.stat(seed6).st_ino, (times6(d6b), times6(seed6)))
    back()
except Exception as e:
    import traceback; traceback.print_exc(); check("H6: trash time case runs", False, repr(e))
# H8 (2026-12-16): AI subtitles take minutes and a job can wait hours in line. A real subtitle that Bazarr (or a person) put in place meanwhile was
# written over (Bazarr saves its AI file under the same name), sent to the trash (Auditarr's own AI subtitles replace the .en.srt) or left under an AI
# file that players pick first. A real subtitle beats an AI one. These cases run the real job against a fake Bazarr whose files land on a schedule.
try:
    import tempfile as _tf
    d8 = _tf.mkdtemp(prefix="auditarr-h8-"); real_trash8 = audit.TRASH_DIR; audit.TRASH_DIR = os.path.join(d8, "trash")
    REAL8, AI8, OLD8 = "1\n00:00:01,000 --> 00:00:02,000\nfrom a real release, by people\n", "1\n00:00:01,000 --> 00:00:02,000\n(whisper)\n", "1\n00:00:01,000 --> 00:00:02,000\nold AI\n"
    saved8 = (audit.bazarr_call, audit.bazarr_conf, audit.whisper_wanted_track, audit.plex_refresh, audit._put, audit.arr_file_info, audit.subprocess.run, audit._asr_post, time.sleep)
    queued8 = []; audit._put = queued8.append; audit.plex_refresh = lambda p: ""; audit.bazarr_conf = lambda: ("http://bazarr.invalid", "k")
    audit.whisper_wanted_track = lambda job, w, *a: None   # Bazarr's track choice is fine: Bazarr makes the AI subtitles
    def put8(p, txt, later=0):
        open(p, "w").write(txt)
        if later: t_ = time.time() + later; os.utime(p, (t_, t_))   # the clock of a later download, never the same tick as the file it replaces
    def world8(name):
        d_ = _tf.mkdtemp(dir=d8); v_ = os.path.join(d_, f"{name} - S01E01.mkv"); open(v_, "wb").write(b"x"); return v_, os.path.splitext(v_)[0] + ".en.srt"
    def trashed8(name): return [open(os.path.join(r_, n_)).read() for r_, _, ns_ in os.walk(audit.TRASH_DIR) for n_ in ns_ if n_ == name]
    class Bz8:
        """A fake Bazarr: history rows newest first, one whisperai candidate, and a download that lands later (it answers at once, like Bazarr 1.6).
        `events`: what happens at each look at the history after the download was asked for (Bazarr's own search, a person, the AI file)."""
        def __init__(s, events=()): s.hist = []; s.calls = []; s.events = list(events); s.posted = False
        def row(s, provider, sub, action, lang="en"):
            s.hist.append(dict(id=len(s.hist) + 1, action=action, provider=provider, timestamp="just now", parsed_timestamp=datetime.datetime.now().strftime("%m/%d/%y %H:%M:%S"),
                               language={"name": "English", "code2": lang, "code3": {"en": "eng", "fr": "fra"}[lang], "forced": False, "hi": False}, subtitles_path="/bazarr-sees/tv/Show/" + os.path.basename(sub)))
        def __call__(s, path, data=None, method=None, timeout=900):
            m_ = method or ("POST" if data is not None else "GET"); s.calls.append((m_, path.split("?")[0]))
            if "history" in path:
                if s.posted: (s.events.pop(0) if s.events else (lambda b: (_ for _ in ()).throw(RuntimeError("the fake Bazarr never landed"))))(s)
                return {"data": sorted(s.hist, key=lambda r: -r["id"])}
            if path.startswith("providers/") and m_ == "GET": return {"data": [dict(provider="whisperai", subtitle="whisperai-1", release_info=["transcribe English audio -> English SRT"])]}
            if path.startswith("providers/"): s.posted = True; return None
            return None
    def ai_lands(sub): return lambda b: (put8(sub, AI8, later=60), b.row("whisperai", sub, 2))
    def find8(fid, v_):
        c_ = audit.db(); c_.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,'NO_SUBS','high',?,?,'audio=[\"jpn\"] embedded_subs=[] external=[] | Bazarr still searching',?,?,NULL,0,1,0)",
                                    (fid, "sonarr", int(fid[-1]), os.path.basename(v_)[:-4], v_, time.time() - 5 * 86400, time.time())); c_.commit(); c_.close()
    def open8(fid): c_ = audit.db(); r_ = c_.execute("SELECT resolved_at FROM finding WHERE id=?", (fid,)).fetchone(); c_.close(); return r_ and r_[0] is None
    def last8(label): c_ = audit.db(); r_ = c_.execute("SELECT result FROM action WHERE kind='whisper' AND label=? ORDER BY rowid DESC LIMIT 1", (label,)).fetchone(); c_.close(); return (r_ or [""])[0]
    def job8(v_, **k):
        audit.enqueue(dict(type="whisper", kind="series", app="sonarr", seriesid=1, episodeid=1, label=os.path.basename(v_)[:-4], path=v_, actor="test", **k)); return queued8.pop()
    time.sleep = lambda s: None   # the job looks at Bazarr every 10 s; here the fake's clock is its list of events
    # 1. The nightly rule queues AI subtitles; while the job waits its turn, Bazarr's own search finds real ones. The job must not ask for AI subtitles.
    V1, S1 = world8("Race One"); find8("h8r1", V1)
    audit.arr_file_info = lambda apps, app, fid, path=None: dict(kind="series", path=V1, parent_id=1, ep_ids=[1], fid=fid) if path == V1 else (_ for _ in ()).throw(LookupError("not this test"))
    c8 = audit.db(); n8 = audit.do_auto_whisper(c8, {"sonarr": ("http://sonarr.invalid", "k", "series")}); c8.close()
    j1 = next((j for j in queued8 if j.get("path") == V1), None); queued8.clear()
    bz = Bz8([ai_lands(S1)]); audit.bazarr_call = bz; put8(S1, REAL8, later=30); bz.row("opensubtitles", S1, 1)   # Bazarr found them while the job waited
    audit._whisper_job(j1) if j1 else None
    check("H8: the night queued the AI subtitles", n8 >= 1 and j1 is not None, (n8, j1))
    check("H8: subtitles that arrived while the job waited in line: no AI subtitles are asked for", not any(c_[0] == "POST" for c_ in bz.calls), bz.calls)
    check("H8: ...the real subtitles stay as they are", os.path.exists(S1) and open(S1).read() == REAL8)
    check("H8: ...Actions says they were kept, never that AI subtitles were made", last8("Race One - S01E01").startswith("not done: subtitles arrived") and "kept" in last8("Race One - S01E01"), last8("Race One - S01E01"))
    check("H8: ...and the no-subtitles row closes, with no failure counted", not open8("h8r1") and not audit.fix_wait(audit.db(), "whisper", V1))
    # 1b. Make AI subtitles pressed on last night's "No subtitles" row, but Bazarr found real ones this afternoon: the row was stale, the subtitles win.
    V0, S0 = world8("Race Zero"); find8("h8r0", V0); put8(S0, REAL8)
    audit.arr_file_info = lambda apps, app, fid, path=None: dict(kind="series", path=V0, parent_id=1, ep_ids=[1], fid=fid)
    c8 = audit.db(); st0, ob0 = audit.ui_act(c8, {"id": "h8r0", "action": "whisper"}, "test"); c8.close()
    j0 = next((j for j in queued8 if j.get("path") == V0), None); queued8.clear()
    bz = Bz8([ai_lands(S0)]); audit.bazarr_call = bz
    if j0: audit._whisper_job(j0)
    check("H8: a press on a stale no-subtitles row keeps the subtitles the file has by now", st0 == 200 and j0 and not any(c_[0] == "POST" for c_ in bz.calls) and open(S0).read() == REAL8 and not open8("h8r0"), (st0, ob0, bz.calls, last8("Race Zero - S01E01")))
    # 2. Bazarr is transcribing when its own search downloads real subtitles; then the AI file lands under the same name and writes over them.
    V2, S2 = world8("Race Two"); find8("h8r2", V2); j2 = job8(V2)
    def real_arrives(sub, name=None): return lambda b: (put8(sub, REAL8, later=30), b.row("opensubtitles", sub, 1))
    bz = Bz8([real_arrives(S2), ai_lands(S2)]); audit.bazarr_call = bz; audit._whisper_job(j2)
    check("H8: real subtitles that arrived while Bazarr transcribed are back in place after the AI file landed on them", open(S2).read() == REAL8, open(S2).read())
    check("H8: ...the AI file waits in the trash", trashed8(os.path.basename(S2)) == [AI8], trashed8(os.path.basename(S2)))
    check("H8: ...Actions says the real ones were kept", last8("Race Two - S01E01").startswith("not done: subtitles arrived") and "trash" in last8("Race Two - S01E01"), last8("Race Two - S01E01"))
    check("H8: ...the row closes", not open8("h8r2"))
    # 3. A person drops subtitles under another name while Bazarr transcribes: the AI file next to them would be the one players pick.
    V3, S3 = world8("Race Three"); find8("h8r3", V3); j3 = job8(V3); P3 = os.path.splitext(V3)[0] + ".eng.srt"
    bz = Bz8([lambda b: put8(P3, REAL8, later=30), ai_lands(S3)]); audit.bazarr_call = bz; audit._whisper_job(j3)
    check("H8: a person's subtitles under another name stay, and the AI file that would hide them goes to the trash", open(P3).read() == REAL8 and not os.path.exists(S3) and trashed8(os.path.basename(S3)) == [AI8], (os.listdir(os.path.dirname(V3)), trashed8(os.path.basename(S3))))
    # 4. Auditarr makes the AI subtitles itself (Bazarr would use a dub track). While Whisper listens, Bazarr upgrades the old AI file to a real one.
    V4, S4 = world8("Race Four"); put8(S4, OLD8); j4 = job8(V4, redo=True)
    audit.whisper_wanted_track = lambda job, w, *a: (1, "jpn", "Portuguese")
    class _R4: stdout = b"\x00\x00" * 16000
    audit.subprocess.run = lambda cmd, **k: _R4()
    audit._asr_post = lambda audio, q, timeout=900: (put8(S4, REAL8, later=30), bz.row("opensubtitles", S4, 3), "1\n00:00:01,500 --> 00:00:02,500\nfrom the Japanese\n")[2]
    bz = Bz8(); audit.bazarr_call = bz; audit._whisper_job(j4)
    check("H8: subtitles that arrived while Auditarr's own Whisper listened stay in place, not in the trash", open(S4).read() == REAL8 and not trashed8(os.path.basename(S4)), (open(S4).read(), trashed8(os.path.basename(S4))))
    check("H8: ...no half-written AI file is left behind", not os.path.exists(S4 + ".tmp"))
    check("H8: ...Actions says they were kept", last8("Race Four - S01E01").startswith("not done: subtitles arrived"), last8("Race Four - S01E01"))
    # 5. Nothing arrives: the AI subtitles land as before, and a redo replaces the old AI file as before (no false alarm on either).
    audit.whisper_wanted_track = lambda job, w, *a: None
    V5, S5 = world8("Race Five"); find8("h8r5", V5); j5 = job8(V5)
    bz = Bz8([lambda b: None, ai_lands(S5)]); audit.bazarr_call = bz; audit._whisper_job(j5)
    check("H8: with nothing new, Bazarr's AI subtitles land and stay", open(S5).read() == AI8 and last8("Race Five - S01E01").startswith("whisper subtitle landed") and not open8("h8r5"), last8("Race Five - S01E01"))
    V6, S6 = world8("Race Six"); put8(S6, OLD8); j6 = job8(V6, redo=True)
    bz = Bz8([ai_lands(S6)]); audit.bazarr_call = bz; audit._whisper_job(j6)
    check("H8: a redo still replaces the AI file that was there when it was queued", open(S6).read() == AI8 and last8("Race Six - S01E01").startswith("whisper subtitle landed"), last8("Race Six - S01E01"))
    src8 = open(os.path.join(ROOT, "audit.py")).read()
    check("H8: every path that queues AI subtitles for a no-subtitles row says the file had none (import follow-up, watch priority, the button)",
          'actor="import follow-up", subs0={})' in src8 and 'actor=f"watch priority ({why})", subs0={})' in src8 and 'if f["check"] in ("NO_SUBS", "UND_AUDIO_NO_SUBS"): job["subs0"] = {}' in src8)
except Exception as e:
    import traceback; traceback.print_exc(); check("H8: arriving-subtitles case runs", False, repr(e))
finally:
    try: audit.bazarr_call, audit.bazarr_conf, audit.whisper_wanted_track, audit.plex_refresh, audit._put, audit.arr_file_info, audit.subprocess.run, audit._asr_post, time.sleep = saved8; audit.TRASH_DIR = real_trash8
    except NameError: pass
try:   # the pieces the job decides with
    vs_ = os.path.join(d8, "Pieces - S01E01.mkv"); open(vs_, "wb").write(b"x")
    for n_ in ("Pieces - S01E01.en.forced.srt", "Pieces - S01E01.fr.srt", "Pieces - S01E01.en.hi.srt", "Pieces - S01E01.srt", "Pieces - S01E01.en.srt.tmp"): open(os.path.join(d8, n_), "w").write("1")
    check("H8: the subtitles a viewer would use: preferred language or unlabelled; forced, other languages and temp files do not count", sorted(audit.viewer_subs(vs_)) == ["Pieces - S01E01.en.hi.srt", "Pieces - S01E01.srt"], sorted(audit.viewer_subs(vs_)))
    b0 = audit.viewer_subs(vs_); open(os.path.join(d8, "Pieces - S01E01.en.hi.srt"), "w").write("a longer file now")
    check("H8: a changed file counts as arrived, an untouched one does not", audit.subs_arrived(vs_, b0) == ["Pieces - S01E01.en.hi.srt"] and audit.subs_arrived(vs_, None) == [])
    R_ = lambda **k: {"id": 9, "action": 1, "provider": "opensubtitles", "subtitles_path": "/x/a.en.srt", "language": {"code2": "en", "code3": "eng", "forced": False}, **k}
    rr_ = [R_(id=1, provider="whisperai"), R_(id=2, action=5), R_(id=3, action=0), R_(id=4, language={"code2": "fr", "code3": "fra"}), R_(id=5, language={"code2": "en", "code3": "eng", "forced": True}), R_(id=6, action=3), R_(id=7, language="en:hi"), R_(id=8)]
    seen_ = {(8, None, "/x/a.en.srt")}
    check("H8: Bazarr's history: downloads and upgrades from any source but Whisper count; re-timing, deletions, forced, other languages and rows seen before do not",
          [r["id"] for r in audit.bazarr_real_rows(rr_, seen_)] == [6, 7], [r["id"] for r in audit.bazarr_real_rows(rr_, seen_)])
except Exception as e:
    import traceback; traceback.print_exc(); check("H8: helper case runs", False, repr(e))

# #39 (lesson of #32/#35, a name can lie): a Matroska file under a .mp4/.m4v/.avi name, or MP4 and AVI swapped, is CONTAINER_MISNAMED (low);
#      a correctly named file never is, whatever list of names ffprobe gives for the container, and no format at all is never a guess
def _box(path, fmt):
    it_ = dict(app="sonarr", kind="series", fid=39, parent_id=39, label="Show S01E01", path=path, size=1, orig="eng", intent=audit.intent_from_tags([]), title="Alpha Show", season=1, ep_titles=[], quality={}, mi={},
               expected=0, expected_lo=0, date_added=None, ep_ids=[39], n_eps=1, series_type="standard", edge=False, slug="s", monitored=True, probe_ok=True, disk_size=1, mtime=0,
               probe={"streams": [{"codec_type": "video", "codec_name": "h264"}, {"codec_type": "audio", "tags": {"language": "eng"}}], "format": {"format_name": fmt} if fmt is not None else {}})
    return {c: (s_, d_) for c, s_, d_ in audit.check(it_, set(), set()) if c in ("CONTAINER_MISNAMED", "MP4_IN_MKV")}
MKVF, MP4F = "matroska,webm", "mov,mp4,m4a,3gp,3g2,mj2"
wrong39 = [("/data/tv/A - S01E01.mp4", MKVF, ".mkv"), ("/data/tv/A - S01E01.M4V", MKVF, ".mkv"), ("/data/tv/A - S01E01.avi", MKVF, ".mkv"), ("/data/tv/A - S01E01.avi", "webm", ".mkv"),
           ("/data/tv/A - S01E01.avi", MP4F, ".mp4"), ("/data/tv/A - S01E01.mp4", "avi", ".avi"), ("/data/tv/A - S01E01.m4v", "AVI", ".avi")]
got39 = {(p_, f_): _box(p_, f_) for p_, f_, _ in wrong39}
check("#39: Matroska under .mp4/.m4v/.avi, MP4 under .avi, AVI under .mp4/.m4v -> CONTAINER_MISNAMED low, never MP4_IN_MKV as well",
      all(set(g_) == {"CONTAINER_MISNAMED"} and g_["CONTAINER_MISNAMED"][0] == "low" for g_ in got39.values()), got39)
check("#39: the detail names the real container and the ending to rename to",
      all(f"under a {os.path.splitext(p_)[1].lower()} name" in got39[(p_, f_)].get("CONTAINER_MISNAMED", ("", ""))[1] and f"renaming it to {r_} " in got39[(p_, f_)].get("CONTAINER_MISNAMED", ("", ""))[1] for p_, f_, r_ in wrong39), got39)
right39 = [("/data/tv/A - S01E01.mkv", MKVF), ("/data/tv/A - S01E01.mp4", MP4F), ("/data/tv/A - S01E01.MP4", "mov,mp4"), ("/data/tv/A - S01E01.m4v", MP4F), ("/data/tv/A - S01E01.avi", "avi"),
           ("/data/tv/A - S01E01.webm", MKVF), ("/data/tv/A - S01E01.mov", MP4F), ("/data/tv/A - S01E01.ts", "mpegts"), ("/data/tv/A - S01E01.mp4", None), ("/data/tv/A - S01E01.mp4", ""),
           ("/data/tv/A - S01E01.mp4", "mpegts"), ("/data/tv/A - S01E01.avi", "asf"), ("/data/tv/A - S01E01", MKVF), ("/data/tv/A.mp4 - S01E01.mkv", MKVF)]
check("#39: a correctly named file (or an unknown or missing format) never gets a container finding", not any(_box(p_, f_) for p_, f_ in right39), {(p_, f_): _box(p_, f_) for p_, f_ in right39 if _box(p_, f_)})
check("#39: an MP4 under a .mkv name is still MP4_IN_MKV alone (Rewrap the file), not both", set(_box("/data/tv/A - S01E01.mkv", MP4F)) == {"MP4_IN_MKV"}, _box("/data/tv/A - S01E01.mkv", MP4F))

conn.close(); failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed"); sys.exit(1 if failed else 0)
