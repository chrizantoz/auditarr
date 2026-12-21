"""What the apps delete themselves (the loss guard). One evening Sonarr deleted two whole series with their files (576 episodes); its recycling bin was
off, so they were gone for good, and nothing said so the next morning. Two Today notices, never rows, never a push of their own:
  1. an app whose recycling bin is not set (config/mediamanagement -> recycleBin empty): one low line per app, asked at most once a day;
  2. more than NIGHT_LOSS_FILES files gone from ONE series or movie between two audits: a line with the title, the count and what the app's
     History says (removed in the app / the app deleted them / missing from disk / it does not say).
Whole audits against the fake stack (tests/mock_stack.py), in-process; ffprobe is not needed (the files are stand-ins). Made-up titles only.
Run: python tests/loss_guard.py   Exit 1 on failure."""
import os, shutil, sys, tempfile, time, urllib.error
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-loss-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="", TRASH_DIR=os.path.join(T, "trash"))
import mock_stack  # noqa: E402
iso = mock_stack.iso; W = mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies")); QUAL = {"quality": {"name": "Unknown", "resolution": 0}}
for f_ in W["files"] + W["mfiles"]:
    os.makedirs(os.path.dirname(f_["path"]), exist_ok=True); open(f_["path"], "wb").write(b"stand-in " * 64); f_["size"] = os.path.getsize(f_["path"])
def show(sid, title, year, n):
    """A show of n episodes in one season folder, every file made on disk. -> {episode id: (file id, path)}"""
    folder = os.path.join(T, "tv", f"{title} ({year})"); out = {}
    W["series"].append(mock_stack.templated("sonarr/series", dict(id=sid, title=title, titleSlug=title.lower().replace(" ", "-"), path=folder, runtime=1, monitored=True, seriesType="standard", tags=[],
                                                                   originalLanguage={"id": 1, "name": "English"}, statistics={"episodeFileCount": n})))
    for e in range(1, n + 1):
        eid, fid = sid * 100 + e, sid * 1000 + e; pth = os.path.join(folder, "Season 01", f"{title} ({year}) - S01E{e:02d} [WEBDL-1080p]-grp.mkv")
        os.makedirs(os.path.dirname(pth), exist_ok=True); open(pth, "wb").write(b"stand-in " * 64); out[eid] = (fid, pth)
        W["files"].append(mock_stack.templated("sonarr/episodefile", dict(id=fid, seriesId=sid, path=pth, size=os.path.getsize(pth), dateAdded=iso(30), quality=QUAL, mediaInfo={}, languages=[])))
        W["episodes"].append(mock_stack.templated("sonarr/episode", dict(id=eid, seriesId=sid, seasonNumber=1, episodeNumber=e, title=f"Part {e}", hasFile=True, episodeFileId=fid, monitored=True, airDateUtc=iso(300))))
    return out
def lose(eid, eps):
    """The file of one episode is gone from disk and from the app's list; the episode stays, without a file."""
    fid, pth = eps[eid]; W["files"][:] = [f for f in W["files"] if f["id"] != fid]
    for e in W["episodes"]:
        if e["id"] == eid: e.update(hasFile=False, episodeFileId=0)
    if os.path.exists(pth): os.remove(pth)
def drop_show(sid):
    """The show is deleted in Sonarr, files and all: no series, no episodes, no files."""
    for f in [f for f in W["files"] if f["seriesId"] == sid]:
        if os.path.exists(f["path"]): os.remove(f["path"])
    for k in ("series",): W[k][:] = [x for x in W[k] if x["id"] != sid]
    for k in ("episodes", "files"): W[k][:] = [x for x in W[k] if x["seriesId"] != sid]
def deleted(app, sid, eid, reason, days_ago=0):
    """One history record shaped like the recorded history/since answer: the app deleted an episode's file, and why."""
    W.setdefault("history", {}).setdefault(app, []).append(mock_stack.over("sonarr/history_since", dict(id=len(W.get("history", {}).get(app, [])) + 1, episodeId=eid, seriesId=sid, date=iso(days_ago),
                                                                                                         eventType="episodeFileDeleted", data={"reason": reason}, sourceTitle="sourceTitle 1"), (0,)))
harbour = show(2, "Harbour Lights", 2019, 12)   # deleted in Sonarr with its files
coast = show(3, "Quiet Coast", 2021, 8)         # emptied by Sonarr itself (History: deleted by hand)
kites = show(4, "Paper Kites", 2015, 7)         # 6 files missing from disk (History: MissingFromDisk), Sonarr upgraded 2 others
orchard = show(5, "Glass Orchard", 2018, 7)     # 6 files gone, the History says nothing (one old deletion from before the last audit)
lantern = show(6, "Lantern Road", 2020, 9)      # 4 files gone: not more than the limit
kitehill = show(7, "Kite Hill", 2017, 8)        # Auditarr's own archive took 7 files
ironbay = show(8, "Iron Bay", 2016, 10)         # loses 7 files on a night Sonarr breaks off partway
amber = show(9, "Amber Field", 2022, 8)         # deleted while the notice is switched off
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
asked = []; real_api = audit.api
def spy(base, key, path, *a, **kw):
    if path == "config/mediamanagement": asked.append(base.rsplit("/", 1)[-1])
    return real_api(base, key, path, *a, **kw)
audit.api = spy
pushes = []; audit.ntfy = lambda title, body, priority="default", **kw: pushes.append((title, body, priority))
def night(days=None, flag=False):
    if days is None: time.sleep(1.2)
    else: clock.ahead = days * 86400
    audit.SCHEDULED_RUN["flag"] = flag; audit.run_once(); c_ = audit.db()
    try: return audit.today_summary(c_), c_.execute("SELECT count(*) FROM finding WHERE check_code IN ('NIGHT_LOSS','RECYCLE_BIN')").fetchone()[0]
    finally: c_.close()
def of(t, code): return [n for n in t["needs"] if n["check"] == code]
def stamp(): return time.strftime("%Y-%m-%d %H:%M", time.localtime(clock.time()))

# ---- the setting: a whole number, 50 by default, 0 = off, saved like the others
c = audit.db(); audit.load_settings(c)
item = next((i for i in audit.ui_settings_get()["items"] if i["name"] == "NIGHT_LOSS_FILES"), None)
check("Settings lists NIGHT_LOSS_FILES as a whole number, 50 by default, with what it does and that 0 switches it off", item and item["kind"] == "int" and item["default"] == "50" and item["value"] == "50" and "(0 = off)" in item["help"], item)
said = {v: audit.ui_settings_post(c, {"set": {"NIGHT_LOSS_FILES": v}}, "test") for v in ("many", "2.5", "-1", "100001")}
check("...text and a fraction are refused as 'must be a whole number', and nothing is saved", said["many"] == (400, {"error": "NIGHT_LOSS_FILES: must be a whole number"}) and said["2.5"][0] == 400 and "whole number" in said["2.5"][1]["error"]
      and "NIGHT_LOSS_FILES" not in audit.SETTINGS, said)
check("...below 0 or past 100000 is refused with its range", said["-1"] == (400, {"error": "NIGHT_LOSS_FILES: must be between 0 and 100000"}) and said["100001"][0] == 400, said)
code, ans = audit.ui_settings_post(c, {"set": {"NIGHT_LOSS_FILES": " 05 "}}, "test")
check("...a whole number is saved as one (' 05 ' -> 5) and read back as the setting", code == 200 and audit.SETTINGS.get("NIGHT_LOSS_FILES") == "5" and audit.setting("NIGHT_LOSS_FILES") == "5", (code, ans, audit.SETTINGS))
c.close()
ui = open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read()
check("the Settings tab gives it a plain label and shows it in the simple view, with the other 'what counts as a problem' settings",
      "NIGHT_LOSS_FILES:'" in ui and "'NIGHT_LOSS_FILES'" in ui.split("const SIMPLE=new Set(")[1].split(")")[0] and "NIGHT_LOSS" in ui.split("const grp=")[1].split("What counts as a problem")[0])

# ---- night 1: everything is there. Nothing to compare with yet; the recycling bins are asked once.
t1, rows1 = night()
check("night 1: no 'many files gone' line on the first audit (there is no audit before to compare with)", not of(t1, "NIGHT_LOSS"), of(t1, "NIGHT_LOSS"))
rb = of(t1, "RECYCLE_BIN")
check("night 1: one low line for Sonarr, whose recycling bin is off, and none for Radarr, whose bin is set", [(n["sev"], n["title"]) for n in rb] == [("low", "Sonarr keeps no copy of what it deletes")], rb)
check("...it says in plain words that deleting there removes files for good, and where to set it",
      rb and rb[0]["why"] == "Deleting something in Sonarr removes its files for good. Set a folder under Settings → Media Management → Recycling Bin (Show Advanced), and deleted files wait there first. Auditarr looks again once a day.", rb)
check("...each app was asked once", sorted(asked) == ["radarr", "sonarr"], asked)
check("...and neither notice is a row in the finding table", rows1 == 0, rows1)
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

# ---- night 2 (the same day): the morning message goes out
t2, rows2 = night(flag=True); nl = of(t2, "NIGHT_LOSS"); by = {n["title"].split(" (Sonarr)")[0]: n for n in nl}
check("night 2: one line per title that lost more than 5 files, biggest first", [n["title"].split(" (Sonarr)")[0] for n in nl] == ["Harbour Lights", "Quiet Coast", "Glass Orchard", "Paper Kites"], [n["title"] for n in nl])
check("...each names the title, the app, how many files went, of how many, and since which audit", by.get("Harbour Lights", {}).get("title") == f"Harbour Lights (Sonarr): 12 of its 12 files gone since the audit on {night1}"
      and by.get("Paper Kites", {}).get("title") == f"Paper Kites (Sonarr): 6 of its 7 files gone since the audit on {night1}", [n["title"] for n in nl])
check("...a show Sonarr no longer lists: it was removed there, and with its recycling bin off only a backup brings the files back",
      by.get("Harbour Lights", {}).get("why") == "Sonarr no longer lists this title, so it was removed there after that audit. Its recycling bin is off, so deleted files can only come back from a backup.", by.get("Harbour Lights"))
check("...a show Sonarr emptied itself: its History shows Sonarr deleted them",
      by.get("Quiet Coast", {}).get("why") == "Sonarr's History shows that Sonarr deleted 8 of these files. Its recycling bin is off, so deleted files can only come back from a backup.", by.get("Quiet Coast"))
check("...files Sonarr found missing from disk: something outside Sonarr removed them (and upgrades are not counted)",
      by.get("Paper Kites", {}).get("why") == "Sonarr's History says 6 of these files went missing from disk, so something outside Sonarr removed them.", by.get("Paper Kites"))
check("...the History says nothing about this night (a deletion from before the last audit does not count)",
      by.get("Glass Orchard", {}).get("why") == "Sonarr's History does not say what removed them. Its recycling bin is off, so deleted files can only come back from a backup.", by.get("Glass Orchard"))
check("...4 files gone is not more than the limit: no line", "Lantern Road" not in str(nl), nl)
check("...files Auditarr's own archive moved to the trash are not a loss", "Kite Hill" not in str(nl), nl)
check("...the lines are medium, never high, and come first on Today", nl and all(n["sev"] == "medium" for n in nl) and t2["needs"][:len(nl)] == nl, [(n["check"], n["sev"]) for n in t2["needs"][:6]])
check("...no row of either kind in the finding table", rows2 == 0, rows2)
check("...the recycling bins were not asked again on the same day", sorted(asked) == ["radarr", "sonarr"], asked)
daily = [p for p in pushes if p[0].startswith("Auditarr daily")]
check("the morning message carries the lines: the losses first, the recycling bin too", len(daily) == 1 and daily[0][1].startswith("Needs you: 5\n  - Waiting · Many files gone at once: Harbour Lights (Sonarr): 12 of its 12 files gone")
      and "FYI · No recycling bin: Sonarr keeps no copy of what it deletes" in daily[0][1], daily[0][1][:900] if daily else pushes)
check("...and they do not make it a high-priority push", daily and daily[0][2] == "default" and [n["check"] for n in t2["needs"]] == ["NIGHT_LOSS"] * 4 + ["RECYCLE_BIN"], (daily[0][2] if daily else None, [n["check"] for n in t2["needs"]]))
check("no other push mentions a loss or a recycling bin", not [p for p in pushes if p not in daily and ("gone from" in p[1] or "recycling" in p[1].lower() or "files gone" in p[1])], pushes)
c = audit.db(); kept = audit._kv(c, "night_loss", []); c.close()
check("the losses are kept in Auditarr's own state with what was found", sorted((x["title"], x["files"], x["had"], x["left"], x["how"], x["k"]) for x in kept) == sorted([
      ("Harbour Lights", 12, 12, 0, "removed", 0), ("Quiet Coast", 8, 8, 0, "deleted", 8), ("Paper Kites", 6, 7, 1, "missing", 6), ("Glass Orchard", 6, 7, 1, "", 0)]), kept)

# ---- night 3, two days later: the line was about that one audit; the user set Sonarr's bin meanwhile, and Radarr's answer has no such setting
W["mediamanagement"] = {"sonarr": dict(mock_stack.MEDIA_MANAGEMENT, recycleBin="/data/media/.recycle"), "radarr": None}
t3, rows3 = night(2); c = audit.db(); kept3 = audit._kv(c, "night_loss", []); c.close()
check("night 3: no 'many files gone' line any more, and the losses are not noted a second time", not of(t3, "NIGHT_LOSS") and len(kept3) == 4, (of(t3, "NIGHT_LOSS"), len(kept3)))
check("night 3: the recycling bins are asked again on a new day", sorted(asked) == ["radarr", "radarr", "sonarr", "sonarr"], asked)
check("...Sonarr's bin is set now: its line is gone; Radarr has no such setting: no line, no error", not of(t3, "RECYCLE_BIN") and rows3 == 0, of(t3, "RECYCLE_BIN"))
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
t7, rows7 = night(8)
check("...switched back on, the next audit raises nothing from the night it was off", not of(t7, "NIGHT_LOSS") and rows7 == 0, of(t7, "NIGHT_LOSS"))

# ---- a damaged entry in the state never breaks Today
c = audit.db(); c.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('night_loss', ?)", ('[{"ts": %f, "app": "sonarr", "title": "X", "files": "many"}, 7, null]' % clock.time(),)); c.commit()
try: t8 = audit.today_summary(c); ok8 = not of(t8, "NIGHT_LOSS")
except Exception as e: ok8 = repr(e)
c.close()
check("a damaged night-loss entry is skipped, the Today page still answers", ok8 is True, ok8)
audit.time = time; audit.api = real_api
srv.shutdown(); shutil.rmtree(T, ignore_errors=True)
bad = results.count(False); print(f"\n{len(results) - bad}/{len(results)} passed"); sys.exit(1 if bad else 0)
