"""What the apps delete themselves (the loss guard). One evening Sonarr deleted two whole series with their files (576 episodes); its recycling bin was
off, so they were gone for good, and nothing said so the next morning. Two Today notices, never rows, never a push of their own:
  1. an app whose recycling bin is not set (config/mediamanagement -> recycleBin empty): one low line per app, asked at most once a day, with a
     'Got it' that hides it until the setting changes, never counted in "N need you";
  2. more than NIGHT_LOSS_FILES files gone or no longer listed between two audits: a line per title over the limit (with what the app's History says),
     a line for the app when titles below the limit lose more together (movies), one line when most of a library vanishes at once. Titles are matched
     by their folder first, so a show added again, renumbered ids or a rebuilt app are no loss and never get another title's name (QA r7).
Whole audits against the fake stack (tests/mock_stack.py), in-process; ffprobe is not needed (the files are stand-ins). Made-up titles only.
Run: python tests/loss_guard.py   Exit 1 on failure."""
import datetime, os, shutil, sys, tempfile, time, urllib.error
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-loss-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="", TRASH_DIR=os.path.join(T, "trash"))
import mock_stack  # noqa: E402
iso = mock_stack.iso; W = mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies")); QUAL = {"quality": {"name": "Unknown", "resolution": 0}}
for f_ in W["files"] + W["mfiles"]:
    os.makedirs(os.path.dirname(f_["path"]), exist_ok=True); open(f_["path"], "wb").write(b"stand-in " * 64); f_["size"] = os.path.getsize(f_["path"])
def stand_in(pth): os.makedirs(os.path.dirname(pth), exist_ok=True); open(pth, "wb").write(b"stand-in " * 64); return os.path.getsize(pth)
def show(sid, title, year, n):
    """A show of n episodes in one season folder, every file made on disk. -> {episode id: (file id, path)}"""
    folder = os.path.join(T, "tv", f"{title} ({year})"); out = {}
    W["series"].append(mock_stack.templated("sonarr/series", dict(id=sid, title=title, titleSlug=title.lower().replace(" ", "-"), path=folder, runtime=1, monitored=True, seriesType="standard", tags=[],
                                                                   originalLanguage={"id": 1, "name": "English"}, statistics={"episodeFileCount": n})))
    for e in range(1, n + 1):
        eid, fid = sid * 100 + e, sid * 1000 + e; pth = os.path.join(folder, "Season 01", f"{title} ({year}) - S01E{e:02d} [WEBDL-1080p]-grp.mkv"); out[eid] = (fid, pth)
        W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=fid, seriesId=sid, path=pth, size=stand_in(pth), dateAdded=iso(30), quality=QUAL, mediaInfo={}, languages=[])))
        W["episodes"].append(mock_stack.templated("sonarr/episode", dict(id=eid, seriesId=sid, seasonNumber=1, episodeNumber=e, title=f"Part {e}", hasFile=True, episodeFileId=fid, monitored=True, airDateUtc=iso(300))))
    return out
def movie(mid, title, year):
    """A movie with its one file on disk."""
    folder = os.path.join(T, "movies", f"{title} ({year})"); pth = os.path.join(folder, f"{title} ({year}) [WEBDL-1080p]-grp.mkv")
    W["movies"].append(mock_stack.templated("radarr/movie", dict(id=mid, title=title, year=year, titleSlug=title.lower().replace(" ", "-"), path=folder, runtime=1, monitored=True, hasFile=True, isAvailable=True,
                                                                 tags=[], originalLanguage={"id": 1, "name": "English"}, movieFile={"id": mid * 10})))
    W["mfiles"].append(mock_stack.templated("radarr/moviefile", dict(id=mid * 10, movieId=mid, path=pth, size=stand_in(pth), dateAdded=iso(40), quality=QUAL, mediaInfo={}, languages=[])))
def lose(eid, eps):
    """The file of one episode is gone from disk and from the app's list; the episode stays, without a file."""
    fid, pth = eps[eid]; W["files"][:] = [f for f in W["files"] if f["id"] != fid]
    for e in W["episodes"]:
        if e["id"] == eid: e.update(hasFile=False, episodeFileId=0)
    if os.path.exists(pth): os.remove(pth)
def drop_show(sid, files=True):
    """The show is deleted in Sonarr: no series, no episodes, no files in its list; with files=False the files stay on disk (the box not ticked)."""
    for f in [f for f in W["files"] if f["seriesId"] == sid]:
        if files and os.path.exists(f["path"]): os.remove(f["path"])
    W["series"][:] = [x for x in W["series"] if x["id"] != sid]
    for k in ("episodes", "files"): W[k][:] = [x for x in W[k] if x["seriesId"] != sid]
def renumber(sid, new):
    """The same show under another id (added again, or a rebuilt Sonarr): same folder, same files."""
    for k in ("series", "episodes", "files"):
        for x in W[k]:
            if x.get("seriesId" if k != "series" else "id") == sid: x["seriesId" if k != "series" else "id"] = new
def drop_movie(mid, files=True):
    for f in [f for f in W["mfiles"] if f["movieId"] == mid]:
        if files and os.path.exists(f["path"]): os.remove(f["path"])
    W["movies"][:] = [m for m in W["movies"] if m["id"] != mid]; W["mfiles"][:] = [f for f in W["mfiles"] if f["movieId"] != mid]
def empty_movie(mid):
    """Radarr deleted the movie's file and keeps the movie, without a file."""
    for f in [f for f in W["mfiles"] if f["movieId"] == mid]:
        if os.path.exists(f["path"]): os.remove(f["path"])
    W["mfiles"][:] = [f for f in W["mfiles"] if f["movieId"] != mid]
    for m in W["movies"]:
        if m["id"] == mid: m["hasFile"] = False; m.pop("movieFile", None)
def deleted(app, sid, eid, reason, days_ago=0):
    """One history record shaped like the recorded history/since answer: the app deleted an episode's (or movie's) file, and why."""
    h = W.setdefault("history", {}).setdefault(app, [])
    if app == "radarr": h.append(mock_stack.over("radarr/history_since", dict(id=len(h) + 1, movieId=sid, date=iso(days_ago), eventType="movieFileDeleted", data={"reason": reason}, sourceTitle="sourceTitle 1"), (0,)))
    else: h.append(mock_stack.over("sonarr/history_since", dict(id=len(h) + 1, episodeId=eid, seriesId=sid, date=iso(days_ago), eventType="episodeFileDeleted", data={"reason": reason}, sourceTitle="sourceTitle 1"), (0,)))
harbour = show(2, "Harbour Lights", 2019, 12)   # deleted in Sonarr with its files
coast = show(3, "Quiet Coast", 2021, 8)         # emptied by Sonarr itself (History: deleted by hand)
kites = show(4, "Paper Kites", 2015, 7)         # 6 files missing from disk (History: MissingFromDisk), Sonarr upgraded 2 others
orchard = show(5, "Glass Orchard", 2018, 7)     # 6 files gone, the History says nothing (one old deletion from before the last audit)
lantern = show(6, "Lantern Road", 2020, 9)      # 4 files gone: not more than the limit
kitehill = show(7, "Kite Hill", 2017, 8)        # Auditarr's own archive took 7 files
ironbay = show(8, "Iron Bay", 2016, 10)         # loses 7 files on a night Sonarr breaks off partway
amber = show(9, "Amber Field", 2022, 8)         # deleted while the notice is switched off
mossgate = show(10, "Moss Gate", 2014, 7)       # L2: archived just before the first audit, which Sonarr had not caught up with
tidemill = show(11, "Tide Mill", 2013, 9)       # L3: 8 part files upgraded to 2 whole ones
fern = show(12, "Fern Hollow", 2012, 9)         # M1: removed in Sonarr, files kept
birch = show(13, "Birch Lane", 2011, 8)         # M1: deleted and added again under a new id, files imported again
cedar = show(14, "Cedar Row", 2010, 7)          # M1: added again under a new id, files not imported yet
willow = show(15, "Willow Pier", 2009, 9)       # M2: really deleted on the night Sonarr's ids are renumbered, its id going to another show
MOVIES = [(31, "Amber Coast", 2001), (32, "Blue Harbor", 2003), (33, "Cobalt Sky", 2005), (34, "Dune Gate", 2007), (35, "Ember Hall", 2009), (36, "Frost Lane", 2011),   # M3: deleted in Radarr
          (37, "Granite Bay", 2002), (38, "Hollow Pine", 2004), (39, "Ivory Reef", 2006), (40, "Jade River", 2008), (41, "Kestrel Moor", 2010), (42, "Linen Road", 2012),   # M3: emptied by Radarr
          (43, "Maple Ridge", 2013), (44, "North Quay", 2014)]
for m_ in MOVIES: movie(*m_)
W["mediamanagement"] = {"sonarr": dict(mock_stack.MEDIA_MANAGEMENT, recycleBin="")}   # Sonarr's recycling bin is off; Radarr's is set (the fake's default)
srv = mock_stack.start(W); M = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ.update(SONARR_URL=f"{M}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{M}/radarr", RADARR_APIKEY="test", PLEX_CHECK="off", PLEX_REFRESH="off", PAPERCLIP="off", ARR_RESCAN="off", DEDUPE="off",
                  REMEDIATE="off", SUBTAG="off", AUTO_FIXHEADER="off", AUTO_VERIFY="off", AUTO_WHISPER="off", AUTO_ACCEPTLANG="off", AUTO_SUBSYNC="off", AUTO_AUDIO_LANG="off", TRACK_PREFS="off",
                  WATCH_STATS="off", HARDSUB_CHECK="off", WATCH_PRIORITY="off", MISSING_MIN_DAYS="7", STUCK_DOWNLOAD_DAYS="0", STUCK_IMPORT_HOURS="0", INDEXER_CHECK="off", ORPHAN_SCAN="off", NTFY_URL="")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
audit.run_selftest = lambda: None
GOOD = {"format": {"duration": "60.0", "format_name": "matroska,webm", "tags": {}}, "streams": [   # every stand-in reads as a clean file: the night's only news is the losses
    {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "pix_fmt": "yuv420p", "field_order": "progressive", "disposition": {"default": 1}, "tags": {}},
    {"index": 1, "codec_type": "audio", "codec_name": "aac", "start_time": "0.000", "disposition": {"default": 1}, "tags": {"language": "eng"}},
    {"index": 2, "codec_type": "subtitle", "codec_name": "subrip", "disposition": {"default": 0}, "tags": {"language": "eng"}}]}
audit.ffprobe = lambda p: (True, GOOD)
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:700]}]"))
class Clock:   # the audit's clock, days ahead: "once a day" is about real days
    ahead = 0
    def time(self): return time.time() + self.ahead
    def __getattr__(self, n): return getattr(time, n)
clock = Clock(); audit.time = clock
asked = []; real_api = audit.api; behind = set()   # behind: shows whose files Sonarr still lists though they left the disk (it has not rescanned yet)
def spy(base, key, path, *a, **kw):
    if path == "config/mediamanagement": asked.append(base.rsplit("/", 1)[-1])
    if path.startswith("episodefile?seriesId=") and int(path.split("=")[1]) in behind: return [f for f in W["files"] if f["seriesId"] == int(path.split("=")[1])]
    return real_api(base, key, path, *a, **kw)
audit.api = spy
pushes = []; audit.ntfy = lambda title, body, priority="default", **kw: pushes.append((title, body, priority))
starts = []; real_nlp = audit.night_loss_pass   # when each audit started, as the loss guard got it: the lines name the audit they compare with by that time
def nlp_spy(conn, items, answered, started, *a, **kw): starts.append(started); return real_nlp(conn, items, answered, started, *a, **kw)
audit.night_loss_pass = nlp_spy; started_at = None
def night(days=None, flag=False):
    global started_at
    if days is None: time.sleep(1.2)
    else: clock.ahead = days * 86400
    audit.SCHEDULED_RUN["flag"] = flag; n0 = len(starts); audit.run_once(); started_at = starts[-1] if len(starts) == n0 + 1 else None; c_ = audit.db()
    try: return audit.today_summary(c_), c_.execute("SELECT count(*) FROM finding WHERE check_code IN ('NIGHT_LOSS','RECYCLE_BIN')").fetchone()[0]
    finally: c_.close()
def of(t, code): return [n for n in t["needs"] if n["check"] == code]
def lines(t): return [n["title"] for n in of(t, "NIGHT_LOSS")]
def stamp():
    """The last audit as its lines will name it: by the time it started, not the clock after it (an audit that ran across a minute was a flake)."""
    assert started_at is not None, "the last audit never reached the loss guard"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(started_at))
def today_ago(): return -clock.ahead / 86400   # a History date of "now" on the audit's clock
def kv(k, default):
    c_ = audit.db()
    try: return audit._kv(c_, k, default)
    finally: c_.close()

# ---- the setting: a whole number, 50 by default, 0 = off, saved like the others
c = audit.db(); audit.load_settings(c)
item = next((i for i in audit.ui_settings_get()["items"] if i["name"] == "NIGHT_LOSS_FILES"), None)
check("Settings lists NIGHT_LOSS_FILES as a whole number, 50 by default, with what it does (one title or one app's titles together) and that 0 switches it off",
      item and item["kind"] == "int" and item["default"] == "50" and item["value"] == "50" and "(0 = off)" in item["help"] and "one app's titles together" in item["help"], item)
said = {v: audit.ui_settings_post(c, {"set": {"NIGHT_LOSS_FILES": v}}, "test") for v in ("many", "2.5", "-1", "100001")}
check("...text and a fraction are refused as 'must be a whole number', and nothing is saved", said["many"] == (400, {"error": "NIGHT_LOSS_FILES: must be a whole number"}) and said["2.5"][0] == 400 and "whole number" in said["2.5"][1]["error"]
      and "NIGHT_LOSS_FILES" not in audit.SETTINGS, said)
check("...below 0 or past 100000 is refused with its range", said["-1"] == (400, {"error": "NIGHT_LOSS_FILES: must be between 0 and 100000"}) and said["100001"][0] == 400, said)
code, ans = audit.ui_settings_post(c, {"set": {"NIGHT_LOSS_FILES": " 05 "}}, "test")
check("...a whole number is saved as one (' 05 ' -> 5) and read back as the setting", code == 200 and audit.SETTINGS.get("NIGHT_LOSS_FILES") == "5" and audit.setting("NIGHT_LOSS_FILES") == "5", (code, ans, audit.SETTINGS))
c.close()
ui = open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read()
check("the Settings tab gives it a plain label that names one app as a whole too, in the simple view with the other 'what counts as a problem' settings",
      "NIGHT_LOSS_FILES:'" in ui and "one app as a whole" in ui.split("NIGHT_LOSS_FILES:'")[1].split("'")[0] and "'NIGHT_LOSS_FILES'" in ui.split("const SIMPLE=new Set(")[1].split(")")[0]
      and "NIGHT_LOSS" in ui.split("const grp=")[1].split("What counts as a problem")[0])

# ---- L2: Moss Gate is archived just before the first audit, and Sonarr has not caught up with it yet when that audit lists the show
c = audit.db()
for e in range(1001, 1008): audit.quarantine(c, mossgate[e][1], "archive Moss Gate S01 by test", "archive")
c.commit(); c.close()
log_ = os.path.join(T, "trash", "LOG.txt"); early = (datetime.datetime.now() - datetime.timedelta(hours=2)).isoformat(timespec="seconds")
lines_ = open(log_, encoding="utf-8").readlines(); open(log_, "w", encoding="utf-8").write("".join((early + ln[ln.index("\t"):]) if "Moss Gate" in ln else ln for ln in lines_))   # moved two hours before that audit
behind.add(10)

# ---- night 1: everything is listed. Nothing to compare with yet; the recycling bins are asked once.
t1, rows1 = night()
check("night 1: no 'many files gone' line on the first audit (there is no audit before to compare with)", not of(t1, "NIGHT_LOSS"), of(t1, "NIGHT_LOSS"))
rb = of(t1, "RECYCLE_BIN")
check("night 1: one low line for Sonarr, whose recycling bin is off, and none for Radarr, whose bin is set", [(n["sev"], n["title"]) for n in rb] == [("low", "Sonarr keeps no copy of what it deletes")], rb)
check("...it says in plain words that deleting there removes files for good, and where to set it",
      rb and rb[0]["why"] == "Deleting something in Sonarr removes its files for good. Set a folder under Settings → Media Management → Recycling Bin (Show Advanced), and deleted files wait there first. Auditarr looks again once a day.", rb)
check("...it names the app, for its 'Got it' button", rb and rb[0].get("app") == "sonarr", rb)
check("...each app was asked once", sorted(asked) == ["radarr", "sonarr"], asked)
check("...and neither notice is a row in the finding table", rows1 == 0, rows1)
check("...Sonarr still listed Moss Gate's 7 archived files at that audit (it had not caught up)", kv("loss_snapshot", {}).get("sonarr", {}).get("titles", {}).get("10", [0, 0])[1] == 7, kv("loss_snapshot", {}).get("sonarr", {}).get("titles", {}).get("10"))
night1 = stamp()

# ---- the evening between
drop_show(2)                                                                          # Harbour Lights: deleted in Sonarr, files and all
for e in range(301, 309): lose(e, coast); deleted("sonarr", 3, e, "Manual")           # Quiet Coast: Sonarr deleted every file
for e in range(401, 407): lose(e, kites); deleted("sonarr", 4, e, "MissingFromDisk")  # Paper Kites: 6 found missing from disk ...
for e in (406, 407): deleted("sonarr", 4, e, "Upgrade")                               # ... and 2 upgrades, which are no loss
deleted("sonarr", 5, 501, "Manual", days_ago=3)                                       # Glass Orchard: a deletion from before the last audit ...
for e in range(501, 507): lose(e, orchard)                                            # ... and 6 files gone that the History says nothing about
for e in range(601, 605): lose(e, lantern)                                            # Lantern Road: 4, not more than the limit of 5
c = audit.db()
for e in range(701, 708): audit.quarantine(c, kitehill[e][1], "archive Kite Hill S01 by test", "archive"); lose(e, kitehill)   # Auditarr's own archive took 7
c.commit(); c.close()
for e in range(1001, 1008): lose(e, mossgate)                                         # Sonarr catches up with the archive from before night 1
behind.clear()
for e in range(1101, 1109): lose(e, tidemill); deleted("sonarr", 11, e, "Upgrade")    # Tide Mill: 8 part files upgraded ...
for n_, eps_ in ((1, range(1101, 1105)), (2, range(1105, 1109))):                    # ... to 2 whole files: 9 files became 3
    pth = os.path.join(T, "tv", "Tide Mill (2013)", "Season 01", f"Tide Mill (2013) - Part {n_} [Bluray-1080p]-grp.mkv"); fid = 11100 + n_
    W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=fid, seriesId=11, path=pth, size=stand_in(pth), dateAdded=iso(0), quality=QUAL, mediaInfo={}, languages=[])))
    for e in W["episodes"]:
        if e["id"] in eps_: e.update(hasFile=True, episodeFileId=fid)

# ---- night 2 (the same day): the morning message goes out
t2, rows2 = night(flag=True); nl = of(t2, "NIGHT_LOSS"); by = {n["title"].split(" (Sonarr)")[0]: n for n in nl}
check("night 2: one line per title that lost more than 5 files, biggest first", [n["title"].split(" (Sonarr)")[0] for n in nl] == ["Harbour Lights", "Quiet Coast", "Glass Orchard", "Paper Kites"], lines(t2))
check("...each names the title, the app, how many files went, of how many, and since which audit", by.get("Quiet Coast", {}).get("title") == f"Quiet Coast (Sonarr): 8 of its 8 files gone since the audit on {night1}"
      and by.get("Paper Kites", {}).get("title") == f"Paper Kites (Sonarr): 6 of its 7 files gone since the audit on {night1}", lines(t2))
check("M1: a show Sonarr no longer lists is 'no longer listed', not 'gone'", by.get("Harbour Lights", {}).get("title") == f"Harbour Lights (Sonarr) is no longer listed; it had 12 files at the audit on {night1}", lines(t2))
check("...its files are gone only if Sonarr deleted them, and with the recycling bin off there is no copy then",
      by.get("Harbour Lights", {}).get("why") == "Sonarr no longer lists this title. Its files are gone only if Sonarr deleted them when it was removed. Its recycling bin is off, so if it did, there is no copy.", by.get("Harbour Lights"))
check("...a show Sonarr emptied itself: its History shows Sonarr deleted them",
      by.get("Quiet Coast", {}).get("why") == "Sonarr's History shows that Sonarr deleted 8 of these files. Its recycling bin is off, so deleted files can only come back from a backup.", by.get("Quiet Coast"))
check("...files Sonarr found missing from disk: something outside Sonarr removed them (and upgrades are not counted)",
      by.get("Paper Kites", {}).get("why") == "Sonarr's History says 6 of these files went missing from disk, so something outside Sonarr removed them.", by.get("Paper Kites"))
check("...the History says nothing about this night (a deletion from before the last audit does not count)",
      by.get("Glass Orchard", {}).get("why") == "Sonarr's History does not say what removed them. Its recycling bin is off, so deleted files can only come back from a backup.", by.get("Glass Orchard"))
check("...4 files gone is not more than the limit: no line, and no line for Sonarr as a whole either", "Lantern Road" not in str(nl) and not [n for n in nl if n["title"].startswith("Sonarr")], nl)
check("...files Auditarr's own archive moved to the trash are not a loss", "Kite Hill" not in str(nl), nl)
check("L2: an archive from just before the audit before, which Sonarr had not caught up with then, is not a loss either", "Moss Gate" not in str(nl), nl)
check("L3: 8 part files upgraded to 2 whole ones (9 files became 3) are not a loss", "Tide Mill" not in str(nl), nl)
check("...the lines are medium, never high, and come first on Today", nl and all(n["sev"] == "medium" for n in nl) and t2["needs"][:len(nl)] == nl, [(n["check"], n["sev"]) for n in t2["needs"][:6]])
check("...no row of either kind in the finding table", rows2 == 0, rows2)
check("...the recycling bins were not asked again on the same day", sorted(asked) == ["radarr", "sonarr"], asked)
daily = [p for p in pushes if p[0].startswith("Auditarr daily")]; body2 = daily[0][1] if daily else ""
check("the morning message carries the losses first, counted as 4 that need you", len(daily) == 1 and daily[0][0].startswith("Auditarr daily: 4 need you")
      and body2.startswith("Needs you: 4\n  - Waiting · Many files gone at once: " + by.get("Harbour Lights", {}).get("title", "?")[:60]), body2[:900] or pushes)
check("L6: the recycling-bin line rides along under 'Good to know' and is not counted", "\nGood to know: Sonarr keeps no copy of what it deletes" in body2 and "FYI · No recycling bin" not in body2, body2[:900])
check("...and nothing makes it a high-priority push", daily and daily[0][2] == "default" and [n["check"] for n in t2["needs"]] == ["NIGHT_LOSS"] * 4 + ["RECYCLE_BIN"], (daily[0][2] if daily else None, [n["check"] for n in t2["needs"]]))
check("no other push mentions a loss or a recycling bin", not [p for p in pushes if p not in daily and ("gone from" in p[1] or "recycling" in p[1].lower() or "files gone" in p[1] or "no longer listed" in p[1])], pushes)
kept = kv("night_loss", [])
check("the losses are kept in Auditarr's own state with what was found", sorted((x["title"], x["files"], x["had"], x["left"], x["how"], x["k"]) for x in kept) == sorted([
      ("Harbour Lights", 12, 12, 0, "unlisted", 0), ("Quiet Coast", 8, 8, 0, "deleted", 8), ("Paper Kites", 6, 7, 1, "missing", 6), ("Glass Orchard", 6, 7, 1, "", 0)]), kept)

# ---- L6: 'Got it' on the recycling-bin line
c = audit.db(); got = audit.ui_recycle_ok(c, {"app": "sonarr"}, "test"); no_bin = audit.ui_recycle_ok(c, {"app": "radarr"}, "test"); no_app = audit.ui_recycle_ok(c, {"app": "nope"}, "test")
acted = c.execute("SELECT detail, result FROM action WHERE kind='settings' AND target='recycle_bin'").fetchall(); t2g = audit.today_summary(c); c.close()
check("L6: 'Got it' on Sonarr's line hides it, with a plain note that it comes back if the setting changes",
      got == (200, {"ok": True, "app": "sonarr", "note": "Today no longer says this about Sonarr. If you set its recycling bin and later clear it again, the line comes back."}) and not of(t2g, "RECYCLE_BIN"), (got, of(t2g, "RECYCLE_BIN")))
check("...an app whose bin is set, or no app at all, has no line to hide: a plain 400", no_bin == (400, {"error": "There is no recycling-bin line for that app to hide."}) and no_app == no_bin, (no_bin, no_app))
check("...who pressed it is in Actions", len(acted) == 1 and "'Got it' by test" in acted[0][0], acted)
check("...the page, the push and the API reach it the same way", '"/api/recycle_ok": {"app": "text"}' in open(os.path.join(ROOT, "audit.py"), encoding="utf-8").read() and "post('api/recycle_ok',{app:b.dataset.binok})" in ui)

# ---- night 2b, one day later (inside the 26 h the morning message looks back): the same losses are not sent a second time
t2b, _ = night(1, flag=True); daily = [p for p in pushes if p[0].startswith("Auditarr daily")]; body2b = daily[-1][1] if len(daily) == 2 else ""
check("L1: the next morning message does not repeat yesterday's losses", len(daily) == 2 and "Many files gone" not in body2b and "no longer listed" not in body2b, body2b[:600])
check("...while the Today page still shows them for the day", len(of(t2b, "NIGHT_LOSS")) == 4, lines(t2b))
check("L6: asked again on a new day, Sonarr's bin is still not set and the 'Got it' holds: no line, no 'Good to know', 'Needs you: nothing'",
      sorted(asked) == ["radarr", "radarr", "sonarr", "sonarr"] and not of(t2b, "RECYCLE_BIN") and "Good to know" not in body2b and body2b.startswith("Needs you: nothing") and daily[-1][0].startswith("Auditarr daily: 0 need you"), (asked, body2b[:300]))

# ---- night 3, two days later: the user set Sonarr's bin meanwhile, and Radarr's answer has no such setting
W["mediamanagement"] = {"sonarr": dict(mock_stack.MEDIA_MANAGEMENT, recycleBin="/data/media/.recycle"), "radarr": None}
t3, rows3 = night(2); kept3 = kv("night_loss", [])
check("night 3: no 'many files gone' line any more, and the losses are not noted a second time", not of(t3, "NIGHT_LOSS") and len(kept3) == 4, (of(t3, "NIGHT_LOSS"), len(kept3)))
check("night 3: the recycling bins are asked again on a new day", sorted(asked) == ["radarr"] * 3 + ["sonarr"] * 3, asked)
check("...Sonarr's bin is set now: its line is gone; Radarr has no such setting: no line, no error", not of(t3, "RECYCLE_BIN") and rows3 == 0, of(t3, "RECYCLE_BIN"))
check("L6: the setting changed, so the 'Got it' is cleared", kv("recycle_bin_ok", {"x": 1}) == {}, kv("recycle_bin_ok", {"x": 1}))
night3 = stamp()

# ---- night 4: Iron Bay loses 7 files, but Sonarr breaks off partway that night (skipped in full): nothing is said and its counts stay
for e in range(801, 808): lose(e, ironbay)
def half(base, key, path, *a, **kw):
    if path == "episode?seriesId=9": raise urllib.error.HTTPError(f"{base}/api/v3/{path}", 500, "Internal Server Error", {}, None)
    return spy(base, key, path, *a, **kw)
audit.api = half; t4, _ = night(3); audit.api = spy
check("night 4: Sonarr broke off partway: no line, and Iron Bay is not counted as gone from a half answer", not of(t4, "NIGHT_LOSS") and "sonarr" in audit.degraded(), (of(t4, "NIGHT_LOSS"), audit.degraded()))
t5, _ = night(4); ib = of(t5, "NIGHT_LOSS")
check("night 5: the next full answer compares with the last audit that saw the files (night 3)", [n["title"] for n in ib] == [f"Iron Bay (Sonarr): 7 of its 10 files gone since the audit on {night3}"], [n["title"] for n in ib])
check("...Sonarr's bin is set now, so the line says deleted files wait there", ib and ib[0]["why"] == "Sonarr's History does not say what removed them. Files Sonarr deleted wait in its recycling bin for now.", ib)

# ---- 0 switches it off; the counts still move on, so switching it back on raises nothing old
c = audit.db(); audit.ui_settings_post(c, {"set": {"NIGHT_LOSS_FILES": "0"}}, "test"); c.close()
drop_show(9); t6, _ = night(6)
check("NIGHT_LOSS_FILES = 0: a whole show deleted says nothing", not of(t6, "NIGHT_LOSS"), of(t6, "NIGHT_LOSS"))
c = audit.db(); audit.ui_settings_post(c, {"set": {"NIGHT_LOSS_FILES": "5"}}, "test"); c.close()
W["mediamanagement"]["sonarr"] = dict(mock_stack.MEDIA_MANAGEMENT, recycleBin="")   # ... and the user clears Sonarr's bin again
t7, rows7 = night(8)
check("...switched back on, the next audit raises nothing from the night it was off", not of(t7, "NIGHT_LOSS") and rows7 == 0, of(t7, "NIGHT_LOSS"))
check("L6: Sonarr's bin cleared again after its 'Got it' was cleared: the line is back", [n["title"] for n in of(t7, "RECYCLE_BIN")] == ["Sonarr keeps no copy of what it deletes"], of(t7, "RECYCLE_BIN"))

# ---- M1: a show removed in Sonarr with its files kept, found by the audit's own walk of the root folders
audit.ORPHAN_SCAN = True
drop_show(12, files=False); t10, _ = night(10)
check("M1: Fern Hollow removed in Sonarr, its 9 files still in its folder (unknown files now): not a loss", not of(t10, "NIGHT_LOSS"), lines(t10))
renumber(13, 113)                                                                     # Birch Lane: deleted and added again, files imported again
renumber(14, 114); W["files"][:] = [f for f in W["files"] if f["seriesId"] != 114]   # Cedar Row: added again, files not imported yet (still on disk)
for x in W["episodes"]:
    if x["seriesId"] == 114: x.update(hasFile=False, episodeFileId=0)
for x in W["series"]:
    if x["id"] == 114: x["statistics"] = dict(x.get("statistics") or {}, episodeFileCount=0)
t12, _ = night(12)
check("M1: a show deleted and added again under a new id in the same folder is no loss, its files imported again or still in the folder", not of(t12, "NIGHT_LOSS"), lines(t12))
audit.ORPHAN_SCAN = False; night12 = stamp()

# ---- M2: Sonarr's ids are renumbered (a rebuilt database); the same night Willow Pier is really deleted and its id goes to Iron Bay
drop_show(15)
for sid in sorted({x["id"] for x in W["series"]}): renumber(sid, sid + 200)
renumber(208, 15)                                                                     # Iron Bay (3 files) now answers to Willow Pier's old id
t14, _ = night(14)
check("M2: renumbered ids are no loss; the one title really gone is named by its own name, not the name its id has now",
      lines(t14) == [f"Willow Pier (Sonarr) is no longer listed; it had 9 files at the audit on {night12}"], lines(t14))
night14 = stamp(); snap14 = kv("loss_snapshot", {}).get("sonarr", {}); had14 = len(snap14.get("titles", {}))
saved = list(W["series"]); W["series"][:] = []                                       # Sonarr answers with an empty list (a fresh or restoring copy)
t16, _ = night(16)
check("M2: an empty list is one line for the app, never a line per title", lines(t16) == [f"Sonarr lists no titles at all; it had {had14} at the audit on {night14}"], lines(t16))
check("...it says what an empty list usually is, and that files are gone only if Sonarr deleted them", [n["why"] for n in of(t16, "NIGHT_LOSS")] == [
      "A new or restoring copy answers with an empty list. Files are gone only if Sonarr deleted them. Until Sonarr lists titles again, Auditarr compares with that audit."], of(t16, "NIGHT_LOSS"))
check("...and the old counts stay, so the next audit compares with the last list that had titles", kv("loss_snapshot", {}).get("sonarr", {}).get("ts") == snap14.get("ts"), kv("loss_snapshot", {}).get("sonarr", {}).get("ts"))
W["series"][:] = saved; t18, _ = night(18)
check("...the list is back the next night: nothing is said", not of(t18, "NIGHT_LOSS"), lines(t18))
night18 = stamp(); snap18 = kv("loss_snapshot", {}).get("sonarr", {}).get("titles", {}); keep_ = sorted(snap18, key=lambda k: -snap18[k][1])[:2]
W["series"][:] = [s for s in saved if str(s["id"]) in keep_]                          # another Sonarr at the same address: 2 of its titles are there
t20, _ = night(20)
check("M2: most titles gone at once is one line that the library changed as a whole", lines(t20) == [f"Sonarr no longer lists {len(snap18) - 2} of the {len(snap18)} titles it had at the audit on {night18}"], lines(t20))
check("...it says what that usually is, that files are gone only if Sonarr deleted them, and what its recycling bin means then", [n["why"] for n in of(t20, "NIGHT_LOSS")] == [
      "Sonarr was rebuilt or pointed at another copy, or titles were removed in bulk. Files are gone only if Sonarr deleted them. Its recycling bin is off, so if it did, there is no copy."], of(t20, "NIGHT_LOSS"))
W["series"][:] = saved; night(22); night22 = stamp()

# ---- M3: Radarr, one file per movie. Six movies deleted, then six emptied: each loses 1 file, together more than 5
W["mediamanagement"]["radarr"] = dict(mock_stack.MEDIA_MANAGEMENT, recycleBin="")
for mid, *_ in MOVIES[:6]: drop_movie(mid)
t24, _ = night(24); r24 = of(t24, "NIGHT_LOSS")
check("M3: six movies deleted in Radarr are one line for Radarr with the count", lines(t24) == [f"Radarr: 6 files gone or no longer listed since the audit on {night22}, across 6 titles"], lines(t24))
check("...naming a few, saying they are no longer listed, and what Radarr's recycling bin means then", [n["why"] for n in r24] == [
      "Among them: Amber Coast (2001), Blue Harbor (2003) and Cobalt Sky (2005). 6 are no longer listed; their files are gone only if Radarr deleted them. Its recycling bin is off, so if it did, there is no copy."], r24)
night24 = stamp()
for mid, *_ in MOVIES[6:12]: empty_movie(mid); deleted("radarr", mid, None, "Manual", days_ago=today_ago() - 1)
t26, _ = night(26); r26 = of(t26, "NIGHT_LOSS")
check("M3: six movies Radarr emptied itself: one line for Radarr, with what its History shows", lines(t26) == [f"Radarr: 6 files gone or no longer listed since the audit on {night24}, across 6 titles"]
      and [n["why"] for n in r26] == ["Among them: Granite Bay (2002), Hollow Pine (2004) and Ivory Reef (2006). Radarr's History shows that Radarr deleted 6 of these files. Its recycling bin is off, so deleted files can only come back from a backup."],
      [(n["title"], n["why"]) for n in r26])

# ---- QA r8: what a real library does between two audits. The walk of the root folders is on from here.
def noted(after): return sorted((x["title"], x["files"], x["how"]) for x in kv("night_loss", []) if x.get("ts", 0) > after and x.get("kind") == "title")
def trash_at(name, days):   # Auditarr's own trash log, as if the move was made `days` into the audit clock (the log is written on the real clock)
    lines_ = open(log_, encoding="utf-8").readlines(); at = (datetime.datetime.now() + datetime.timedelta(days=days)).isoformat(timespec="seconds")
    open(log_, "w", encoding="utf-8").write("".join((at + ln[ln.index("\t"):]) if name in ln else ln for ln in lines_))
audit.ORPHAN_SCAN = True
alder = show(16, "Alder Bank", 2010, 24)   # M2: 6 unknown files sat in its folder long before; Sonarr deletes 8 episodes
for i in range(6): stand_in(os.path.join(T, "tv", "Alder Bank (2010)", "Season 01", f"Alder Bank (2010) - S01E{i + 1:02d} [HDTV-720p]-old.mkv"))
brook = show(17, "Brook Hall", 2011, 24)   # N3: 8 archived while Sonarr has not caught up, 8 others go missing from disk the same evening
cove = show(18, "Cove Street", 2012, 9)    # N4: retitled and moved to another root folder on the same evening
t28, _ = night(28); night28 = stamp(); s28 = kv("loss_snapshot", {}).get("sonarr", {}).get("titles", {})
check("QA r8 M2: each title's snapshot keeps how many unknown files the walk found in its folder (Alder Bank: 6, Brook Hall: 0)", s28.get("16", [])[3:4] == [6] and s28.get("17", [])[3:4] == [0], (s28.get("16"), s28.get("17")))
c = audit.db()
for e in range(1701, 1709): audit.quarantine(c, brook[e][1], "archive Brook Hall S01 by test", "archive")
c.commit(); c.close(); trash_at("Brook Hall", 28.6); behind.add(17)
for e in range(1601, 1609): lose(e, alder); deleted("sonarr", 16, e, "Manual", days_ago=today_ago() - 0.5)
for e in range(1709, 1717): lose(e, brook); deleted("sonarr", 17, e, "MissingFromDisk", days_ago=today_ago() - 0.5)
W["files"][:] = [f for f in W["files"] if f["seriesId"] != 17 or f["id"] not in {brook[e][0] for e in range(1709, 1717)}]
for x in W["series"]:
    if x["id"] == 18:
        nf_ = os.path.join(T, "tv2", "Cove Street (2012)"); os.makedirs(os.path.dirname(nf_), exist_ok=True); os.rename(x["path"], nf_); x.update(title="Cove Street (US)", path=nf_)
        for f in W["files"]:
            if f["seriesId"] == 18: f["path"] = f["path"].replace(os.path.join(T, "tv", "Cove Street (2012)"), nf_)
a29 = clock.time() + 86400 - 60; t29, _ = night(29); n29 = noted(a29)
check("QA r8 M2: Sonarr deleted 8 of Alder Bank's files: said, though 6 unknown files sit in its folder from before (they were there at the audit before too)",
      ("Alder Bank", 8, "deleted") in n29, n29)
check("QA r8 N3: Brook Hall lost 8 files from disk the evening 8 others were archived, which Sonarr still lists: the 8 are said, the archive hides nothing",
      ("Brook Hall", 8, "missing") in n29, n29)
check("QA r8 N4: Cove Street, retitled 'Cove Street (US)' and moved to another root folder, is found by its folder name: not 'no longer listed'", "Cove Street" not in str(n29), n29)
check("...and the next snapshot keeps it under its new name and folder", kv("loss_snapshot", {}).get("sonarr", {}).get("titles", {}).get("18", [None])[0] == "Cove Street (US)")
behind.discard(17); W["files"][:] = [f for f in W["files"] if f["id"] not in {brook[e][0] for e in range(1701, 1709)}]   # Sonarr catches up with the archive
a295 = clock.time() + 43200 - 60; night(29.5); n295 = noted(a295)
check("QA r8 N3: Sonarr catches up with the archive: no loss (Auditarr moved those 8)", n295 == [], n295)
for e in range(1717, 1723): lose(e, brook); deleted("sonarr", 17, e, "Manual", days_ago=today_ago() - 0.25)
a30 = clock.time() + 43200 - 60; night(30); n30 = noted(a30)
check("QA r8 N3: Sonarr then deletes 6 more of Brook Hall: said; the archive was taken off once already, not again (was hidden for a day)", n30 == [("Brook Hall", 6, "deleted")], n30)
for e in range(1609, 1615): lose(e, alder); deleted("sonarr", 16, e, "Manual", days_ago=today_ago() - 0.5)
c = audit.db(); sn_ = audit._kv(c, "loss_snapshot", {})
for rec_ in sn_["sonarr"]["titles"].values(): del rec_[3:]   # a snapshot written before r8: no count of unknown files, no archive list
c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (audit.json.dumps(sn_),)); c.commit(); c.close()
a31 = clock.time() + 86400 - 60; night(31); n31 = noted(a31)
check("QA r8 M2: after the update (a snapshot with no count): the 6 unknown files the walk already knew are still not taken for Alder Bank's, so its 6 deleted files are said",
      n31 == [("Alder Bank", 6, "deleted")], n31)
drop_show(16, files=False); c = audit.db(); sn_ = audit._kv(c, "loss_snapshot", {})
for rec_ in sn_["sonarr"]["titles"].values(): del rec_[3:]
c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (audit.json.dumps(sn_),)); c.commit(); c.close()
a32 = clock.time() + 86400 - 60; night(32); n32 = noted(a32)
check("...and a title removed with its files kept is still no loss then (its files are new unknown files)", n32 == [], n32)
audit.ORPHAN_SCAN = False

# ---- QA r8 N4: a show moved from Sonarr to another app in its own folder is no loss; a moved show is found once, never two by one
c = audit.db(); keep_ = (dict(audit.ARR_TITLES), audit._kv(c, "loss_snapshot", {})); s_ = clock.time() + 40 * 86400; fold = os.path.join(T, "sports", "Motor Weekly")
c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (audit.json.dumps({"sonarr": {"ts": s_ - 86400, "titles": {"77": ["Motor Weekly", 9, fold, 0, []]}}}),))
audit.ARR_TITLES = {"sonarr": {}, "sportarr": {5: ("Motor Weekly", fold)}}
its = [dict(app="sportarr", parent_id=5, path=os.path.join(fold, f"Motor Weekly - {i}.mkv")) for i in range(9)]
moved = audit.night_loss_pass(c, its, {"sonarr", "sportarr"}, s_, None, None, None)
check("QA r8 N4: a show Sonarr no longer lists whose folder Sportarr lists with its files now: not a loss", moved == [], moved)
c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (audit.json.dumps({"sonarr": {"ts": s_ - 86400, "titles": {"81": ["Pine Hill", 9, "/tv/Pine Hill (2001)", 0, []], "82": ["Pine Hill", 9, "/tv/Pine Hill (2002)", 0, []]}}}),))
audit.ARR_TITLES = {"sonarr": {90: ("Pine Hill", "/tv2/Pine Hill (2001)"), 91: ("Pine Hill (2002)", "/tv3/Other Name")}}
its = [dict(app="sonarr", parent_id=90, path=f"/tv2/Pine Hill (2001)/e{i}.mkv") for i in range(9)] + [dict(app="sonarr", parent_id=91, path=f"/tv3/Other Name/e{i}.mkv") for i in range(9)]
one = audit.night_loss_pass(c, its, {"sonarr"}, s_ + 86400, None, None, None)
check("...two old titles of one name, one moved under a new id: the folder name finds it; the other is not matched to the same show twice", [(x["title"], x["how"]) for x in one] == [("Pine Hill", "unlisted")], one)
c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (audit.json.dumps({"sonarr": {"ts": s_, "titles": {"60": ["Reed Isle", 9, "/tv/Reed Isle", 0, []], "61": ["Reed Isle (Anime)", 9, "/anime/Reed Isle", 0, []]}}}),))
audit.ARR_TITLES = {"sonarr": {70: ("Reed Isle", "/tv/Reed Isle"), 71: ("Reed Isle (Anime)", "/anime/Reed Isle")}}
its = [dict(app="sonarr", parent_id=p_, path=f"{d_}/e{i}.mkv") for p_, d_ in ((70, "/tv/Reed Isle"), (71, "/anime/Reed Isle")) for i in range(9)]
two = audit.night_loss_pass(c, its, {"sonarr"}, s_ + 2 * 86400, None, None, None)
check("...two shows with one folder name in two root folders, both added again under new ids: each is found by its own folder, no loss", two == [], two)
audit.ARR_TITLES = keep_[0]; c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (audit.json.dumps(keep_[1]),)); c.execute("DELETE FROM kv WHERE k='night_loss'"); c.commit(); c.close()

# ---- an app taken out of Setup leaves no old counts behind; a damaged entry in the state never breaks Today
c = audit.db(); now_ = clock.time(); audit.night_loss_pass(c, [], set(), now_, None, {"sonarr": None}, None); first_ = sorted(audit._kv(c, "loss_snapshot", {}))
audit.night_loss_pass(c, [], set(), now_ + audit.UNSET_GONE_S, None, {"sonarr": None}, None); left_ = sorted(audit._kv(c, "loss_snapshot", {})); c.close()
check("QA r8 N5: an app missing from Setup on one audit (its key file not readable yet at boot) keeps its counts", first_ == ["radarr", "sonarr"], first_)
check("M2: an app no longer in Setup on the next day's audit loses its old counts, so adding one again later never compares with them", left_ == ["sonarr"], left_)
c = audit.db(); c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('recycle_bin_ok', ?)", ('{"radarr": "test"}',)); c.execute("DELETE FROM kv WHERE k='bin_unset_since'")
d0 = clock.time() + 3 * 86400; audit.recycle_bin_pass(c, {"sonarr": None}, set(), now=d0); ok1 = audit._kv(c, "recycle_bin_ok", {})
audit.recycle_bin_pass(c, {"sonarr": None}, set(), now=d0 + 86400 - 3); ok2 = audit._kv(c, "recycle_bin_ok", {}); c.close()
check("QA r8 N5: Radarr missing from Setup on one audit keeps its recycling-bin 'Got it'; still missing on the next day's audit, it is cleared", ok1 == {"radarr": "test"} and ok2 == {}, (ok1, ok2))
c = audit.db(); c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('night_loss', ?)", ('[{"ts": %f, "app": "sonarr", "title": "X", "files": "many"}, {"ts": %f, "kind": "app", "app": "radarr", "files": 9}, 7, null]' % (clock.time(), clock.time()),)); c.commit()
try: t8 = audit.today_summary(c); ok8 = not of(t8, "NIGHT_LOSS")
except Exception as e: ok8 = repr(e)
c.close()
check("a damaged night-loss entry is skipped, the Today page still answers", ok8 is True, ok8)
audit.time = time; audit.api = real_api
srv.shutdown(); shutil.rmtree(T, ignore_errors=True)
bad = results.count(False); print(f"\n{len(results) - bad}/{len(results)} passed"); sys.exit(1 if bad else 0)
