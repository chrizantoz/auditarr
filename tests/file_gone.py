"""#139: an episode or movie that had a file on the last run and has none now is its own kind of row ("File gone since last night", medium)
with the old path and when it was last there, not a low "may simply not exist on your indexers". A whole folder gone is ONE row about the
folder. The row stays that kind on the nights after, closes when the file is back, and its search asks the app for every title it speaks for.
Two whole audits against the fake stack (tests/mock_stack.py), in-process; ffprobe is not needed (the files are stand-ins).
Run: python tests/file_gone.py   Exit 1 on failure."""
import os, shutil, sys, tempfile, time, urllib.error
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-gone-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="")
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
c.execute("INSERT INTO regrab(ts, app, kind, parent_id, fid, ep_ids, label, orig_path, status) VALUES(?,?,?,?,?,?,?,?,?)", (time.time(), "sonarr", "series", 1, 13, "[103]", "Alpha Show S01E03", f3, "done")); c.commit(); c.close()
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

srv.shutdown(); shutil.rmtree(T, ignore_errors=True)
bad = results.count(False); print(f"\n{len(results) - bad}/{len(results)} passed"); sys.exit(1 if bad else 0)
