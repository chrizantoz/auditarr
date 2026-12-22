"""#139: an episode or movie that had a file on the last run and has none now is its own kind of row ("File gone since last night", medium)
with the old path and when it was last there, not a low "may simply not exist on your indexers". A whole folder gone is ONE row about the
folder. The row stays that kind on the nights after, closes when the file is back, and its search asks the app for every title it speaks for.
Two whole audits against the fake stack (tests/mock_stack.py), in-process; ffprobe is not needed (the files are stand-ins).
Run: python tests/file_gone.py   Exit 1 on failure."""
import os, shutil, sys, tempfile, time, urllib.error
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-gone-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="", TRASH_DIR=os.path.join(T, "trash"))
import mock_stack  # noqa: E402
iso = mock_stack.iso; W = mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies"))
# a second show whose whole second season sits in one folder; it aired over a year ago (the old words for it: "may simply not exist on your indexers")
show2 = os.path.join(T, "tv", "Harbour Lights (2019)"); season2 = os.path.join(show2, "Season 02")
W["series"].append(mock_stack.templated("sonarr/series", dict(id=2, title="Harbour Lights", titleSlug="harbour-lights", path=show2, runtime=1, monitored=True, seriesType="standard", tags=[],
                                                               originalLanguage={"id": 1, "name": "English"}, statistics={"episodeFileCount": 4})))
for n in range(1, 5):
    W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=40 + n, seriesId=2, path=os.path.join(season2, f"Harbour Lights (2019) - S02E0{n} [WEBDL-1080p]-grp.mkv"), size=0, dateAdded=iso(500),
                                                                       quality={"quality": {"name": "Unknown", "resolution": 0}}, mediaInfo={}, languages=[])))
    W["episodes"].append(mock_stack.templated("sonarr/episode", dict(id=200 + n, seriesId=2, seasonNumber=2, episodeNumber=n, title=f"Part {n}", hasFile=True, episodeFileId=40 + n, monitored=True, airDateUtc=iso(500))))
W["movies"][0]["inCinemas"] = iso(500)
for f_ in W["files"] + W["mfiles"]:
    os.makedirs(os.path.dirname(f_["path"]), exist_ok=True); open(f_["path"], "wb").write(b"stand-in " * 64); f_["size"] = os.path.getsize(f_["path"])
srv = mock_stack.start(W); M = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ.update(SONARR_URL=f"{M}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{M}/radarr", RADARR_APIKEY="test", PLEX_CHECK="off", PLEX_REFRESH="off", PAPERCLIP="off", ARR_RESCAN="off", DEDUPE="off",
                  REMEDIATE="off", SUBTAG="off", AUTO_FIXHEADER="off", AUTO_VERIFY="off", AUTO_WHISPER="off", AUTO_ACCEPTLANG="off", AUTO_SUBSYNC="off", AUTO_AUDIO_LANG="off", TRACK_PREFS="off",
                  WATCH_STATS="off", HARDSUB_CHECK="off", WATCH_PRIORITY="off", MISSING_MIN_DAYS="7", STUCK_DOWNLOAD_DAYS="0", STUCK_IMPORT_HOURS="0", INDEXER_CHECK="off", ORPHAN_SCAN="off")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
audit.run_selftest = lambda: None; audit.ffprobe = lambda p: (False, {"error": "a stand-in, not a video"})
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:600]}]"))
MISSING_KINDS = ("MISSING_EPISODE", "MISSING_MOVIE", "FILE_GONE")
def rows():
    c_ = audit.db()
    try: return [dict(zip(("id", "app", "fid", "check", "sev", "label", "path", "detail", "first"), r)) for r in c_.execute("SELECT id, app, fid, check_code, severity, label, path, detail, first_seen FROM finding WHERE resolved_at IS NULL AND check_code IN (?,?,?)", MISSING_KINDS)]
    finally: c_.close()
def of(rs, kind): return [r for r in rs if r["check"] == kind]
def ep(i): return next(e for e in W["episodes"] if e["id"] == i)
def lose(file_id):
    """What the app shows after its rescan found the file missing from disk: no file record, the episode without a file."""
    f_ = next(f for f in W["files"] if f["id"] == file_id); W["files"].remove(f_)
    for e in W["episodes"]:
        if e.get("episodeFileId") == file_id: e.update(hasFile=False, episodeFileId=0)
    for s in W["series"]: s["statistics"] = {"episodeFileCount": sum(1 for x in W["files"] if x["seriesId"] == s["id"])}
    return f_

# ---- night 1: everything is there
audit.run_once(); r1 = rows()
check("night 1: nothing is 'gone' on the first run (there is no last night to compare with)", not of(r1, "FILE_GONE"), of(r1, "FILE_GONE"))
check("night 1: the episode that never had a file is an ordinary missing episode", [r["label"] for r in of(r1, "MISSING_EPISODE")] == ["Alpha Show S01E04"], r1)

# ---- the day between: a whole season folder disappears, one single episode, and the movie; one old record says an episode had a file long ago
old_paths = {n: lose(40 + n)["path"] for n in range(1, 5)}; shutil.rmtree(season2)
single = lose(12)["path"]; os.remove(single)
mfile = W["mfiles"].pop(0)["path"]; shutil.rmtree(os.path.dirname(mfile)); W["movies"][0].update(hasFile=False, movieFile=None)
c = audit.db(); long_ago = os.path.join(T, "tv", "Alpha Show (2020)", "Season 01", "Alpha Show (2020) - S01E04 - Fourth [SDTV]-old.mkv")
c.execute("INSERT INTO probe(path,size,mtime,probed_at,ok,data,ver) VALUES(?,?,?,?,?,?,?)", (long_ago, 1, 1.0, time.time() - 9 * 86400, 0, "{}", audit.PROBE_VERSION))
try: c.execute("UPDATE probe SET seen=?, owner=? WHERE path=?", (time.time() - 9 * 86400, "sonarr|104", long_ago))
except Exception as e: check("the file records say when an app last listed each file, and for which episodes", False, repr(e))
c.commit(); c.close()
before = time.strftime("%Y-%m-%d")

# ---- night 2
audit.run_once(); r2 = rows(); gone = of(r2, "FILE_GONE"); folder = [r for r in gone if r["path"] == season2]
check("night 2: the season folder that disappeared is ONE row about the folder", len(folder) == 1 and folder[0]["label"] == "Harbour Lights - Season 02", gone)
fr = folder[0] if folder else dict(detail="", sev="", id="", first=0)
check("night 2: the folder row is medium, counts its files, names the episodes, the folder and when they were last there", fr["sev"] == "medium" and fr["detail"].startswith("4 files gone from this folder since " + before)
      and all(f"S02E0{n}" in fr["detail"] for n in range(1, 5)) and season2 in fr["detail"], fr)
check("night 2: no episode of that season is also an 'Episode missing' row", not [r for r in of(r2, "MISSING_EPISODE") if r["label"].startswith("Harbour Lights")], of(r2, "MISSING_EPISODE"))
check("night 2: nothing says 'may simply not exist on your indexers' about a file that was here last night", not [r for r in r2 if "may simply not exist" in r["detail"] and not r["label"].endswith("S01E04")], r2)
one = [r for r in gone if r["label"] == "Alpha Show S01E02"]
check("night 2: one episode gone is its own row with its old path and when it was last there", len(one) == 1 and one[0]["sev"] == "medium" and one[0]["path"] == single and f"had a file until {before}" in one[0]["detail"] and single in one[0]["detail"] and one[0]["fid"] == -102, gone)
mv = [r for r in gone if r["app"] == "radarr"]
check("night 2: the movie whose folder is gone is a 'file gone' row with its old path, not a 'Movie missing' row", len(mv) == 1 and mv[0]["path"] == mfile and mv[0]["sev"] == "medium" and not of(r2, "MISSING_MOVIE"), r2)
check("night 2: every such row says where to look first and that a search brings it back", gone and all("missing from disk" in r["detail"] and "History" in r["detail"] and "a search brings it back" in r["detail"] for r in gone), gone)
check("night 2: an episode whose last file was listed on an earlier run, not the last one, stays an ordinary missing episode", [r["label"] for r in of(r2, "MISSING_EPISODE")] == ["Alpha Show S01E04"], of(r2, "MISSING_EPISODE"))
check("three rows for six titles", len(gone) == 3, gone)
c_ = audit.db(); lk = {(a, f): ar for a, f, ar in c_.execute("SELECT app, fid, arr FROM links")}; c_.close()
want = {"Harbour Lights": f"{M}/sonarr/series/harbour-lights", "Alpha Show": f"{M}/sonarr/series/alpha-show", "Beta Movie": f"{M}/radarr/movie/beta-movie"}
got = [(r["label"], lk.get((r["app"], r["fid"]))) for r in gone]
check("night 2: every 'file gone' row links to its title's page in the arr (a folder row: its show's page), as the self-test asks of every row (2026-12-22)",
      len(got) == 3 and all(sum(1 for k, u in want.items() if l.startswith(k) and a == u) == 1 for l, a in got), got)

# ---- the words on the page
s1 = audit.plain_sentence("FILE_GONE", "medium", one[0]["label"], one[0]["detail"], "sonarr") if one else ""; sN = audit.plain_sentence("FILE_GONE", "medium", fr.get("label", ""), fr["detail"], "sonarr")
check("the sentence for one file: was here, gone now, look in the app's History for 'missing from disk', a search downloads it again",
      s1 == f"This was in your library on {before} and is gone now, so something removed or hid it. Sonarr's History shows what happened (look for 'missing from disk'). 'Search now' downloads it again.", s1)
check("the sentence for a folder counts its files", sN.startswith(f"4 files in this folder were in your library on {before} and are gone now") and "downloads them again" in sN, sN)
check("the kind has a name and is one only a whole audit makes", audit.CHECK_NAMES.get("FILE_GONE") == "File gone since last night" and audit.ROW_MAKER.get("FILE_GONE") == "audit")
ui = open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read()
check("the page gives the row a search button and no re-download button (there is no file to replace)", "'MISSING_SCENE','FILE_GONE'].includes(f.check))acts+=B('search','primary')" in ui and "'PLEX_MISSING','FILE_GONE'," in ui)

# ---- the folder row's search asks for every episode it speaks for
sent = []; real_api = audit.api
def spy(base, key, path, method="GET", body=None, **kw):
    if method == "POST" and path == "command": sent.append(body)
    return real_api(base, key, path, method, body, **kw)
audit.api = spy; c = audit.db(); audit.load_settings(c)
code, ans = audit.ui_act(c, {"id": fr["id"], "action": "search"}, "test")
check("search on the folder row: one command for its four episodes", code == 200 and sent == [{"name": "EpisodeSearch", "episodeIds": [201, 202, 203, 204]}], (code, ans, sent))
sent.clear(); code, ans = audit.ui_act(c, {"id": mv[0]["id"] if mv else "", "action": "search"}, "test")
check("search on the movie row: that movie", code == 200 and sent == [{"name": "MoviesSearch", "movieIds": [1]}], (code, ans, sent))
c.close(); audit.api = real_api

# ---- night 3: nothing changed. The rows keep their kind (the files are still not 'unfindable on the indexers').
audit.run_once(); r3 = rows()
check("night 3: the same rows are still 'file gone' rows, the same rows as the night before", {(r["id"], r["first"], r["path"]) for r in of(r3, "FILE_GONE")} == {(r["id"], r["first"], r["path"]) for r in gone}, of(r3, "FILE_GONE"))
check("night 3: and still no 'missing' row for them", [r["label"] for r in of(r3, "MISSING_EPISODE")] == ["Alpha Show S01E04"] and not of(r3, "MISSING_MOVIE"), r3)
check("night 3: the row still says when the file was last there (night 1), not night 3", f"had a file until {before}" in next((r["detail"] for r in of(r3, "FILE_GONE") if r["fid"] == -102), ""), of(r3, "FILE_GONE"))

# ---- the search worked: two episodes of the season and the single one are back
def back(ep_id, file_id, path):
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "wb").write(b"stand-in " * 64)
    W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=file_id, seriesId=ep(ep_id)["seriesId"], path=path, size=os.path.getsize(path), dateAdded=iso(0), quality={"quality": {"name": "Unknown", "resolution": 0}}, mediaInfo={}, languages=[])))
    ep(ep_id).update(hasFile=True, episodeFileId=file_id)
    for s in W["series"]: s["statistics"] = {"episodeFileCount": sum(1 for x in W["files"] if x["seriesId"] == s["id"])}
back(102, 62, single); back(201, 71, old_paths[1]); back(202, 72, old_paths[2])
audit.run_once(); r4 = rows(); g4 = of(r4, "FILE_GONE")
check("night 4: the episode that came back has no row", not [r for r in r4 if r["label"] == "Alpha Show S01E02"], r4)
check("night 4: with two of the season left, the folder row is closed and each has its own row", sorted(r["label"] for r in g4 if r["app"] == "sonarr") == ["Harbour Lights S02E03", "Harbour Lights S02E04"]
      and {r["path"] for r in g4 if r["app"] == "sonarr"} == {old_paths[3], old_paths[4]}, g4)

# ---- a file Auditarr's own re-download took away is not "something removed it"
c = audit.db(); f3 = lose(13)["path"]; os.remove(f3)
c.execute("INSERT INTO regrab(ts, app, kind, parent_id, fid, ep_ids, label, orig_path, status) VALUES(?,?,?,?,?,?,?,?,?)", (time.time(), "sonarr", "series", 1, 13, "[103]", "Alpha Show S01E03", f3, "pending")); c.commit(); c.close()
audit.run_once(); r5 = rows()
check("a file that Auditarr's own re-download replaced is never a 'file gone' row", not [r for r in of(r5, "FILE_GONE") if r["label"] == "Alpha Show S01E03"] and [r for r in of(r5, "MISSING_EPISODE") if r["label"] == "Alpha Show S01E03"], r5)

# ---- QA r4 M4: Sonarr answers for the first show and fails for the second. That is "skipped this run" for all of Sonarr, not "the second show has nothing".
def open_rows(app):
    c_ = audit.db()
    try: return {(r[0], r[1], r[2]) for r in c_.execute("SELECT id, check_code, first_seen FROM finding WHERE resolved_at IS NULL AND app=?", (app,))}
    finally: c_.close()
s_before = open_rows("sonarr"); m_before = open_rows("radarr"); real_api = audit.api
def half(base, key, path, *a, **kw):
    if path == "episode?seriesId=2": raise urllib.error.HTTPError(f"{base}/api/v3/{path}", 500, "Internal Server Error", {}, None)
    return real_api(base, key, path, *a, **kw)
time.sleep(1.2); audit.api = half; audit.run_once(); audit.api = real_api   # (nights are told apart by more than a second)
check("an app that fails partway: none of its open rows is closed (the show it did not reach, and the one it did)", open_rows("sonarr") == s_before and len(s_before) >= 4, (sorted(s_before), sorted(open_rows("sonarr"))))
check("...the other app's rows are untouched, and the page says Sonarr was not heard", open_rows("radarr") == m_before and "sonarr" in audit.degraded(), (audit.degraded(), sorted(open_rows("radarr"))))
again = lose(71)["path"]; os.remove(again)   # the next day one more episode of the show Sonarr had not reached loses its file
time.sleep(1.2)   # a row closed within the last second is left alone (a button pressed mid-run); these nights are that close together
audit.run_once(); r6 = rows(); f6 = [r for r in of(r6, "FILE_GONE") if r["path"] == season2]; f6 = [r for r in of(r6, "FILE_GONE") if r["path"] == season2]
check("...and a file that goes the day after is still a 'file gone' row: the night Sonarr was skipped is not counted as its last run", len(f6) == 1 and f6[0]["detail"].startswith("3 files gone") and "S02E01" in f6[0]["detail"]
      and not [r for r in of(r6, "MISSING_EPISODE") if r["label"] == "Harbour Lights S02E01"], r6)
check("...the rows from before that night are the same rows, not new ones", {(i, f) for i, c_, f in s_before if c_ == "MISSING_EPISODE"} == {(i, f) for i, c_, f in open_rows("sonarr") if c_ == "MISSING_EPISODE"}, sorted(open_rows("sonarr")))

# ---- QA r4 M5: "had a file on the last run, none now" is read from the app's own list - not from the 'missing' check, with its air dates and its monitoring
QUAL = {"quality": {"name": "Unknown", "resolution": 0}}
def show(sid, title, year, monitored, eps):
    """eps: [(episode id, file id, season, number, aired days ago, monitored)] -> {episode id: path}; every file is made on disk."""
    folder = os.path.join(T, "tv", f"{title} ({year})"); out = {}
    W["series"].append(mock_stack.templated("sonarr/series", dict(id=sid, title=title, titleSlug=title.lower().replace(" ", "-"), path=folder, runtime=1, monitored=monitored, seriesType="standard", tags=[],
                                                                   originalLanguage={"id": 1, "name": "English"}, statistics={"episodeFileCount": len(eps)})))
    for eid, fid, sn, en, days, mon in eps:
        pth = os.path.join(folder, f"Season {sn:02d}", f"{title} ({year}) - S{sn:02d}E{en:02d} [WEBDL-1080p]-grp.mkv"); os.makedirs(os.path.dirname(pth), exist_ok=True); open(pth, "wb").write(b"stand-in " * 64); out[eid] = pth
        W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=fid, seriesId=sid, path=pth, size=os.path.getsize(pth), dateAdded=iso(1), quality=QUAL, mediaInfo={}, languages=[])))
        W["episodes"].append(mock_stack.templated("sonarr/episode", dict(id=eid, seriesId=sid, seasonNumber=sn, episodeNumber=en, title=f"Part {en}", hasFile=True, episodeFileId=fid, monitored=mon, airDateUtc=iso(days))))
    return out
coast = show(3, "Quiet Coast", 2026, True, [(301, 81, 1, 1, 1, True), (302, 82, 1, 2, 100, False), (303, 83, 0, 1, 100, True), (304, 84, 1, 3, 100, True), (305, 85, 1, 4, 100, True)])
kites = show(4, "Paper Kites", 2015, False, [(401, 91, 1, 1, 900, False), (402, 92, 1, 2, 900, False)])
lantern = show(5, "Lantern Road", 2018, True, [(501, 95, 1, 1, 900, True)])
ddir = os.path.join(T, "movies", "Delta Film (2026)"); dfile = os.path.join(ddir, "Delta Film (2026) [WEBDL-1080p]-grp.mkv"); os.makedirs(ddir); open(dfile, "wb").write(b"stand-in " * 64)
W["movies"].append(mock_stack.templated("radarr/movie", dict(id=2, title="Delta Film", year=2026, titleSlug="delta-film", path=ddir, runtime=1, monitored=False, hasFile=True, isAvailable=False, tags=[], originalLanguage={"id": 1, "name": "English"}, movieFile={"id": 22})))
W["mfiles"].append(mock_stack.templated("radarr/moviefile", dict(id=22, movieId=2, path=dfile, size=os.path.getsize(dfile), dateAdded=iso(1), quality=QUAL, mediaInfo={}, languages=[])))
time.sleep(1.2); audit.run_once(); r7 = rows()
check("the new shows and the new movie are all there: no row about them", not [r for r in r7 if r["label"].startswith(("Quiet Coast", "Paper Kites", "Lantern Road", "Delta Film"))], r7)
# the day between
for fid in (81, 82, 83, 91, 92): os.remove(lose(fid)["path"])                    # aired yesterday; not monitored; a special; a whole show that is not monitored
up = lose(84); os.remove(up["path"]); back(304, 94, up["path"].replace("WEBDL-1080p", "Bluray-1080p"))   # an upgrade: another file id, another name
c = audit.db(); audit.quarantine(c, coast[305], "archive Quiet Coast S01 by test", "archive"); c.commit(); c.close(); lose(85); ep(305)["monitored"] = False   # Auditarr's own archive took this one (the archive also stops monitoring what it takes)
shutil.rmtree(os.path.dirname(os.path.dirname(lantern[501])))                    # this show is deleted from Sonarr altogether, files and all
W["series"][:] = [x for x in W["series"] if x["id"] != 5]; W["episodes"][:] = [x for x in W["episodes"] if x["seriesId"] != 5]; W["files"][:] = [x for x in W["files"] if x["seriesId"] != 5]
W["mfiles"][:] = [x for x in W["mfiles"] if x["id"] != 22]; os.remove(dfile); W["movies"][-1].update(hasFile=False, movieFile=None)
time.sleep(1.2); audit.run_once(); r8 = rows(); g8 = {r["label"]: r for r in of(r8, "FILE_GONE")}; m8 = [r["label"] for r in r8 if r["check"] != "FILE_GONE"]
check("an episode that aired yesterday (too new for the 'missing' check) and lost its file is a 'file gone' row", "Quiet Coast S01E01" in g8 and g8["Quiet Coast S01E01"]["path"] == coast[301] and g8["Quiet Coast S01E01"]["fid"] == -301, sorted(g8))
check("a special (season 0) that lost its file is a 'file gone' row", "Quiet Coast S00E01" in g8 and g8["Quiet Coast S00E01"]["path"] == coast[303], sorted(g8))
check("an episode that is not monitored and lost its file is a 'file gone' row, and the row says the app will not fetch it on its own", "Quiet Coast S01E02" in g8
      and "does not monitor it" in g8["Quiet Coast S01E02"]["detail"] and "does not monitor it" not in g8.get("Quiet Coast S01E01", {}).get("detail", "x"), g8.get("Quiet Coast S01E02"))
check("a show that is not monitored and lost every file: its episodes are asked for after all, and each is a 'file gone' row", {"Paper Kites S01E01", "Paper Kites S01E02"} <= set(g8) and g8["Paper Kites S01E01"]["path"] == kites[401], sorted(g8))
check("a movie that is not monitored and not out yet, whose file went: a 'file gone' row", "Delta Film (2026)" in g8 and g8["Delta Film (2026)"]["path"] == dfile and g8["Delta Film (2026)"]["app"] == "radarr", sorted(g8))
check("none of these is also a 'missing' row", not [x for x in m8 if x.startswith(("Quiet Coast", "Paper Kites", "Delta Film"))], m8)
check("an upgraded file (new id, new name) is not reported", "Quiet Coast S01E03" not in g8 and not [x for x in m8 if x == "Quiet Coast S01E03"], (sorted(g8), m8))
check("a file Auditarr's own archive moved to the trash is not 'something removed it'", "Quiet Coast S01E04" not in g8, g8.get("Quiet Coast S01E04"))
check("a show deleted from the app altogether is not reported", not [r for r in r8 if r["label"].startswith("Lantern Road")], [r for r in r8 if r["label"].startswith("Lantern Road")])
sent = []; audit.api = spy; c = audit.db(); audit.load_settings(c); code, ans = audit.ui_act(c, {"id": g8.get("Quiet Coast S01E01", {}).get("id", ""), "action": "search"}, "test"); c.close(); audit.api = real_api
check("'Search now' on such a row asks the app for that episode", code == 200 and sent == [{"name": "EpisodeSearch", "episodeIds": [301]}], (code, ans, sent))
time.sleep(1.2); audit.run_once(); r9 = rows()
check("the night after, they are the same rows", {(r["id"], r["first"]) for r in of(r9, "FILE_GONE")} == {(r["id"], r["first"]) for r in of(r8, "FILE_GONE")}, of(r9, "FILE_GONE"))
# the 'missing' check switched off (MISSING_MIN_DAYS = 0) does not switch this off
c = audit.db(); c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('settings', ?)", ('{"MISSING_MIN_DAYS": "0"}',)); c.commit(); c.close()
time.sleep(1.2); audit.run_once(); os.remove(lose(11)["path"]); time.sleep(1.2)
def no_kites(base, key, path, *a, **kw):   # on this night Sonarr also fails when asked for the episodes of the show that has no file left
    if path == "episode?seriesId=4": raise urllib.error.HTTPError(f"{base}/api/v3/{path}", 500, "Internal Server Error", {}, None)
    return real_api(base, key, path, *a, **kw)
audit.api = no_kites; audit.run_once(); audit.api = real_api; r10 = rows()
check("with the 'missing' check off, a file that goes is still a 'file gone' row", [r["path"] for r in of(r10, "FILE_GONE") if r["label"] == "Alpha Show S01E01"] == [os.path.join(os.path.dirname(single), "Alpha Show (2020) - S01E01 - Pilot [WEBDL-1080p]-grp.mkv")], of(r10, "FILE_GONE"))
check("...and the earlier ones stay, also the show whose episodes Sonarr would not list that night", {"Quiet Coast S01E01", "Paper Kites S01E01", "Paper Kites S01E02", "Delta Film (2026)"} <= {r["label"] for r in of(r10, "FILE_GONE")}, sorted(r["label"] for r in of(r10, "FILE_GONE")))
c = audit.db(); c.execute("DELETE FROM kv WHERE k='settings'"); c.commit(); c.close()

# ---- QA r4 M6: only a re-download that is still pending explains a missing file. One that finished long ago (its replacement was imported under the
# same name, which is what a fixed naming scheme gives) or whose original was put back does not: that path is an ordinary library file again.
kept = next(f for f in W["files"] if f["id"] == 62)["path"]; kept2 = next(f for f in W["files"] if f["id"] == 72)["path"]; kept3 = next(f for f in W["files"] if f["id"] == 94)["path"]
c = audit.db()
def regrab_row(path_, st_, ago): c.execute("INSERT INTO regrab(ts, app, kind, parent_id, fid, ep_ids, label, orig_path, status) VALUES(?,?,?,?,?,?,?,?,?)", (time.time() - ago * 86400, "sonarr", "series", 1, 1, "[]", "an earlier re-download", path_, st_))
for path_, st_, ago in ((kept, "imported", 30), (kept2, "restored", 2)): regrab_row(path_, st_, ago)
c.commit(); c.close(); back(101, 63, os.path.join(os.path.dirname(single), "Alpha Show (2020) - S01E01 - Pilot [WEBDL-1080p]-grp.mkv"))   # one file stays: an audit of an empty library stops at once
time.sleep(1.2); audit.run_once()
for fid in (62, 72, 94): os.remove(lose(fid)["path"])
c = audit.db(); regrab_row(kept3, "pending", 30); c.commit(); c.close()   # still marked pending, but from long before the app last listed the file: its replacement was that file
time.sleep(1.2); audit.run_once(); g11 = {r["label"]: r["path"] for r in of(rows(), "FILE_GONE")}
d11 = {r["label"]: r["detail"] for r in of(rows(), "FILE_GONE")}
check("a file re-downloaded a month ago (finished, same name) that goes now is a 'file gone' row", g11.get("Alpha Show S01E02") == kept, g11)
check("a file whose re-download ended with the original put back, and that goes now, is a 'file gone' row (the fourth of its folder)", d11.get("Harbour Lights - Season 02", "").startswith("4 files gone") and "S02E02" in d11.get("Harbour Lights - Season 02", ""), d11)
check("a re-download still marked pending from before the app last listed the file does not hide it either (the third of its folder)", "S01E03" in d11.get("Quiet Coast - Season 01", ""), d11)

# ---- QA r4 L5: the folder row's number was app + folder only, so ignoring it hid every later loss in that folder (and kept those episodes out of
# 'missing' too). The number now also carries the night the loss was first seen: fixed per loss, the same on every later run, another one for a later loss.
class Clock:   # the audit's clock, days ahead: these nights are real nights
    ahead = 0
    def time(self): return time.time() + self.ahead
    def __getattr__(self, n): return getattr(time, n)
clock = Clock(); audit.time = clock
def night(days=None):
    if days is None: time.sleep(1.2)   # again on the same night
    else: clock.ahead = days * 86400
    audit.run_once(); return rows()
orch = show(6, "Glass Orchard", 2021, True, [(600 + n, 110 + n, 1, n, 100, True) for n in range(1, 9)]); ofolder = os.path.dirname(orch[601])
def at_folder(rs): return [r for r in of(rs, "FILE_GONE") if r["path"] == ofolder]
def about(rs, *eps): return [r["label"] for r in rs if r["label"] in [f"Glass Orchard S01E0{n}" for n in eps]] + [r["label"] for r in at_folder(rs) if any(f"S01E0{n}" in r["detail"] for n in eps)]
night()
for n in (1, 2, 3): os.remove(lose(110 + n)["path"])
a1 = at_folder(night()); ida = a1[0]["id"] if a1 else ""
check("L5: three files gone from one folder in one night are one folder row", len(a1) == 1 and a1[0]["detail"].startswith("3 files gone"), a1)
a2 = at_folder(night())
check("L5: the audit run again the same night gives the same row", [(r["id"], r["first"]) for r in a2] == [(r["id"], r["first"]) for r in a1], a2)
a3 = at_folder(night(1))
check("L5: the night after, with the same files still gone, it is still the same row", [(r["id"], r["first"]) for r in a3] == [(r["id"], r["first"]) for r in a1], a3)
c = audit.db(); code, ans = audit.ui_ignore(c, {"id": ida}, "test"); c.close()
for n in (4, 5, 6): os.remove(lose(110 + n)["path"])
r_b = night(2); b1 = at_folder(r_b); idb = b1[0]["id"] if b1 else ""
check("L5: the row was ignored and three more files go on a later night: a new row, about those three", code == 200 and len(b1) == 1 and idb != ida and b1[0]["detail"].startswith("3 files gone")
      and all(f"S01E0{n}" in b1[0]["detail"] for n in (4, 5, 6)) and "S01E01" not in b1[0]["detail"], (code, ans, b1))
check("L5: the ignored night's three episodes stay quiet, and the new three are no 'missing' rows either", not about(r_b, 1, 2, 3) and not [r for r in of(r_b, "MISSING_EPISODE") if r["label"].startswith("Glass Orchard")], [r["label"] for r in r_b])
sent = []; audit.api = spy; c = audit.db(); audit.load_settings(c); code, ans = audit.ui_act(c, {"id": idb, "action": "search"}, "test"); c.close(); audit.api = real_api
check("L5: 'Search now' on the new row asks for the episodes of its night only", code == 200 and sent == [{"name": "EpisodeSearch", "episodeIds": [604, 605, 606]}], (code, ans, sent))
os.remove(lose(117)["path"]); r_c = night(3); b2 = at_folder(r_c)
check("L5: one more file gone on a third night is a row of its own; the second night's row is the same row", b2 and [(r["id"], r["first"]) for r in b2] == [(r["id"], r["first"]) for r in b1] and b2[0]["detail"].startswith("3 files gone")
      and [r["fid"] for r in of(r_c, "FILE_GONE") if r["label"] == "Glass Orchard S01E07"] == [-607] and not about(r_c, 1, 2, 3), [(r["label"], r["fid"]) for r in of(r_c, "FILE_GONE")])
# a library whose losses were noted before nights were kept (the upgrade): the folder row keeps the number it had, open or ignored
import hashlib  # noqa: E402
old_fid = -(2_000_000_000 + int(hashlib.sha1(f"sonarr|{ofolder}".encode()).hexdigest()[:7], 16))
c = audit.db(); c.execute("DELETE FROM kv WHERE k='file_gone_night'"); c.commit(); c.close()
u1 = at_folder(night())
check("L5: after the upgrade, losses noted before it are one folder row under the number it always had", len(u1) == 1 and u1[0]["fid"] == old_fid and u1[0]["detail"].startswith("7 files gone"), u1)
u2 = at_folder(night(4))
check("L5: ...and the nights after do not raise it again under a new number", [(r["id"], r["fid"], r["first"]) for r in u2] == [(r["id"], r["fid"], r["first"]) for r in u1], u2)
c = audit.db(); audit.ui_ignore(c, {"id": u1[0]["id"] if u1 else ""}, "test"); c.close()
os.remove(lose(118)["path"]); r_u = night(5)
check("L5: ignored under its old number it stays ignored, and a file that goes later still gets its row", not at_folder(r_u) and not about(r_u, 1, 2, 3, 4, 5, 6, 7)
      and [r["fid"] for r in of(r_u, "FILE_GONE") if r["label"] == "Glass Orchard S01E08"] == [-608], [(r["label"], r["fid"]) for r in of(r_u, "FILE_GONE")])
# ---- QA r5 L2: the "night" was the audit's date, so a second audit on the same day (a manual one, a staged update) put the files that went in
# between on the folder row that had been ignored that morning: nothing new was shown. The row now belongs to the audit that first saw the loss.
salt = show(7, "Salt Meadow", 2022, True, [(700 + n, 130 + n, 1, n, 100, True) for n in range(1, 7)]); sfolder = os.path.dirname(salt[701])
def at_salt(rs): return [r for r in of(rs, "FILE_GONE") if r["path"] == sfolder]
night(6)
for n in (1, 2, 3): os.remove(lose(130 + n)["path"])
s1 = at_salt(night()); c = audit.db(); code, _ = audit.ui_ignore(c, {"id": s1[0]["id"] if s1 else ""}, "test"); c.close()
for n in (4, 5, 6): os.remove(lose(130 + n)["path"])
s2 = at_salt(night())   # the same day, a few hours later
check("r5 L2: the folder row was ignored and three more files go the same day: the next audit that day shows a new row, about those three", code == 200 and len(s1) == 1 and len(s2) == 1 and s2[0]["id"] != s1[0]["id"]
      and s2[0]["detail"].startswith("3 files gone") and all(f"S01E0{n}" in s2[0]["detail"] for n in (4, 5, 6)) and "S01E01" not in s2[0]["detail"], (code, s1, s2))
s3 = at_salt(night(7))
check("r5 L2: the day after, it is the same row, and the ignored one stays ignored", [(r["id"], r["first"]) for r in s3] == [(r["id"], r["first"]) for r in s2], s3)
audit.time = time

srv.shutdown(); shutil.rmtree(T, ignore_errors=True)
bad = results.count(False); print(f"\n{len(results) - bad}/{len(results)} passed"); sys.exit(1 if bad else 0)
