"""Edge-case worlds for the UI bots, derived from the base fixtures: empty library, one show with 2000 findings, every service down,
and API error states. Writes uibot/fixtures-edge/<name>/{state,history,settings,trash}.json plus edge.json naming the case.
Usage: python uibot/edge_fixtures.py"""
import copy, json, os
HERE = os.path.dirname(os.path.abspath(__file__)); SRC = os.path.join(HERE, "fixtures"); DST = os.path.join(HERE, "fixtures-edge")
base = {n: json.load(open(os.path.join(SRC, n + ".json"))) for n in ("state", "history", "settings", "trash")}
def write(name, d):
    os.makedirs(os.path.join(DST, name), exist_ok=True)
    for k, v in d.items(): json.dump(v, open(os.path.join(DST, name, k + ".json"), "w"))
    json.dump({"case": name}, open(os.path.join(DST, name, "edge.json"), "w"))

# 1. empty: a fresh install after its first run found nothing
e = copy.deepcopy(base); s = e["state"]
s.update(findings=[], counts={}, by_severity={k: 0 for k in ("critical", "high", "medium", "low")}, by_library={}, regrabs=[], actions=[], jobs={"active": {}, "recent": []}, whisper_live=[])
s["run"] = dict(s.get("run") or {}, files=0, new=0, resolved=0, files_by_app={"sonarr": 0, "radarr": 0, "whisparr": 0}); s["trash"] = {"files": 0, "gb": 0, "keep": {}}
s["today"] = {"since": "2026-01-01T05:00", "did": {}, "regrab_outcomes": {}, "errors": [], "needs": [], "new": 0, "resolved": 0, "active": 0, "trash": {}}
s["space"] = {"totals": {}, "watched_cold": [], "never_watched": [], "by_show": {}}; s["plan"] = {"gates": {}, "regrab": [], "ai_subtitles": [], "accept_language": [], "fix_headers": [], "verify": []}
e["trash"] = {"items": [], "keep": {}}; e["history"] = {"runs": [], "days": {}, "tests": {}}
write("empty", e)

# 1b. fresh: nothing connected at all - the setup wizard must take over
fr = copy.deepcopy(e); fr["state"]["setup"] = {"arrs": [], "bazarr": False, "plex": False, "first_run_done": False, "degraded": []}; fr["state"]["run"] = {}
write("fresh", fr)

# 1c. tidy: a well-kept library - two kinds of problem, a handful of rows, nothing urgent (this is what success looks like; checks must not assume mess)
t = copy.deepcopy(base); s = t["state"]; keep = [f for f in base["state"]["findings"] if f["check"] == "NO_SUBS"][:3] + [f for f in base["state"]["findings"] if f["check"] == "MISSING_EPISODE"][:3]
for f in keep: f["severity"] = "low" if f["check"] == "NO_SUBS" else "medium"
s["findings"] = keep; s["counts"] = {k: sum(1 for f in keep if f["check"] == k) for k in ("NO_SUBS", "MISSING_EPISODE")}
s["by_severity"] = {"critical": 0, "high": 0, "medium": sum(1 for f in keep if f["severity"] == "medium"), "low": sum(1 for f in keep if f["severity"] == "low")}
s["by_library"] = {}; s["today"] = dict(s.get("today") or {}, needs=[], errors=[])
write("tidy", t)
# livebusy (2026-11-13): the full suite on a library where every row of two kinds is being fixed (8 AI-subtitle redos made the live check count rows that had left the list)
lb = copy.deepcopy(base); kinds_ = sorted({f["check"] for f in lb["state"]["findings"]})[:2]
for f in lb["state"]["findings"]:
    if f["check"] in kinds_: f["busy"] = {"what": "making AI subtitles", "state": "waiting", "mins": 3}
write("livebusy", lb)

# 2. huge: one show with 2000 findings of one kind (row cap, grouping, performance)
h = copy.deepcopy(base); s = h["state"]; tpl = next(f for f in base["state"]["findings"] if f["app"] == "sonarr")
rows = []
for i in range(2000):
    f = dict(tpl); f["id"] = f"huge{i:05d}"; f["title"] = f"Giant Show S{i // 100 + 1:02d}E{i % 100 + 1:02d}"; f["check"] = "NO_SUBS"; f["severity"] = "medium"
    f["path"] = f"/data/media/tv/Giant Show (2020)/Season {i // 100 + 1:02d}/Giant Show - S{i // 100 + 1:02d}E{i % 100 + 1:02d}.mkv"; f["detail"] = "audio=['jpn'] embedded_subs=[] external=[] | Bazarr still searching"; f["plain"] = "No subtitles yet. Bazarr is still searching."; f["name"] = "No subtitles"; rows.append(f)
s["findings"] = rows + base["state"]["findings"][:50]; s["by_severity"] = {"critical": 0, "high": 0, "medium": 2000, "low": 50}; s["counts"] = {"NO_SUBS": 2000}
write("huge", h)

# 3. down: every service unreachable during the last run
d = copy.deepcopy(base); s = d["state"]
s["health"] = dict(s.get("health") or {}, status="ok", degraded=["bazarr", "plex", "whisparr"], deps={"bazarr": {"ok": False, "error": "URLError(ConnectionRefusedError(111))"}, "plex": {"ok": False, "error": "timeout"}, "whisparr": {"ok": False, "error": "HTTP 502"}, "sonarr": {"ok": True, "error": ""}})
s["today"] = dict(s.get("today") or {"did": {}, "needs": [], "errors": []}); s["today"]["needs"] = [dict(kind="health", sev="high", check="HEALTH", name="Service unreachable", title="bazarr, plex, whisparr could not be reached during the last run", why="the checks that need them were skipped")] + list(s["today"].get("needs", []))
s["whisper_live"] = [{"container": "subgen", "engine": "server CPU", "error": "connection refused"}]; s["whisper_engine"] = {"active": "server CPU · small model", "gpu_online": False, "note": "desktop GPU offline"}
write("down", d)

# 4. errors: endpoints that answer with error objects instead of data
x = copy.deepcopy(base); s = x["state"]
s["today"] = {"error": "today_summary failed: OperationalError('database is locked')"}; s["space"] = {"error": "Tautulli unreachable"}; s["plan"] = {"error": "plan failed"}
s["tests"] = {"ok": False, "selftest": {"ts": "2026-01-01T05:10", "passed": 30, "total": 33, "failed": [{"name": "settings save", "info": "HTTP 500"}]}, "uibot": {"ts": "2026-01-01T05:45", "passed": 40, "total": 47, "failed": ["tab trash visible"]}}
s["health"] = dict(s.get("health") or {}, status="stale", age_hours=41); x["history"]["tests"] = s["tests"]
write("errors", x)
# 5. arrgap: an arr lists a series folder but returned none of its files (Sportarr, 2026-11-12). Every file there looks unknown;
#    the page must never offer a bulk Move to trash for them (#30), and must still offer it for real strays elsewhere.
g = copy.deepcopy(base); s = g["state"]; tpl = next(f for f in base["state"]["findings"] if f["check"] == "ORPHAN_FILE"); rows = []
for i in range(6):
    f = dict(tpl); f["id"] = f"gap{i:03d}"; f["title"] = f"Fight Night {i + 1} Part {i % 3 + 1}.mkv"; f["severity"] = "low"; f["library"] = "Sports"
    f["path"] = f"/data/media/sports/Fight Series/Season 2026/Fight Night {i + 1} Part {i % 3 + 1}.mkv"
    f["detail"] = "2100 MB inside sportarr's folder for 'Fight Series' (/data/media/sports/Fight Series) but the arr did not list this file - probably a reading gap: rescan in sportarr first"; rows.append(f)
for i in range(3):
    f = dict(tpl); f["id"] = f"stray{i:03d}"; f["title"] = f"Stray Home Video {i + 1}.mkv"; f["path"] = f"/data/media/tv/Stray Home Video {i + 1}.mkv"; f["detail"] = "900 MB in sonarr root /data/media/tv - not managed by any arr"; rows.append(f)
s["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] != "ORPHAN_FILE"][:40]
write("arrgap", g)
# 6. signin: sign-in on, and this browser was let in because it is on the home network (LOCAL_NO_LOGIN). The checkbox must post, Sign out must hide.
g = copy.deepcopy(base); g["state"]["auth"] = {"enabled": True, "user": "owner", "viewer": None, "local_no_login": True, "local_no_login_env": False, "via": "lan", "role": "admin"}
write("signin", g)
# 7. deeplink: the page opens straight on #setup and the state answers late (owner, 2026-11-12: "it doesn't show the players until I press the button")
g = copy.deepcopy(base); g["state"]["devices"] = {"available": {"ps5": "PlayStation 5", "shield": "NVIDIA Shield", "apple-tv": "Apple TV 4K", "plex-web": "Plex Web / browser"}, "chosen": []}
write("deeplink", g)
# 8. mp4mkv: MP4 files saved with a .mkv name (8 episodes of one show, 2026-11-12). Each row offers Rewrap the file and no re-download; the show gets a bulk Rewrap.
g = copy.deepcopy(base); tpl = next(f for f in base["state"]["findings"] if f["app"] == "sonarr"); rows = []
for i in range(4):
    f = dict(tpl); f.update(id=f"mp4{i:03d}", check="MP4_IN_MKV", name="File type does not match its name", severity="low", sev_name="FYI", library="TV", title=f"Glitter Lane S01E0{i + 1}",
             path=f"/data/media/tv/Glitter Lane (2021)/Glitter Lane (2021) - S01E0{i + 1} - Episode {i + 1} [WEBDL-1080p].mkv", show="Glitter Lane",
             detail="container is MP4 under a .mkv name - default tracks cannot be set and some players misread it; 'Rewrap the file' puts it in a real Matroska file without re-encoding",
             plain="This video is an MP4 file under a Matroska name. It plays, but its default audio and subtitles cannot be set and some players misread it. 'Rewrap the file' fixes that without re-encoding."); rows.append(f)
g["state"]["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] != "MP4_IN_MKV"][:30]
write("mp4mkv", g)
# 8b. langgroup (#64): three files of one show whose audio has no language label. Each row offers Set audio language, and the show gets one
# 'Set audio language x3' with a language box (a // comment in the middle of a line had commented the group button out).
g = copy.deepcopy(base); tpl = next(f for f in base["state"]["findings"] if f["app"] == "sonarr"); rows = []
for i in range(3):
    f = dict(tpl); f.update(id=f"lg{i}", check="UND_AUDIO_NO_SUBS", name="Audio language not labelled", severity="low", sev_name="FYI", library="Anime", title=f"Paper Lanterns S01E0{i + 1}",
             path=f"/data/media/anime/Paper Lanterns/Season 01/Paper Lanterns - S01E0{i + 1}.mkv", show="Paper Lanterns", detail="audio=und, no subtitles | original=jpn",
             plain="The audio has no language label and there are no subtitles, so players cannot tell what language it is."); rows.append(f)
g["state"]["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] not in ("UND_AUDIO_NO_SUBS", "WRONG_LANGUAGE")][:30]
write("langgroup", g)
# 9. busy: a fix was queued or is running for some rows (2026-11-12: the rows kept their buttons, so a press looked like it did nothing).
# Rows being worked on leave the list for 'Being fixed now'; a row whose button was just pressed moves there at once.
g = copy.deepcopy(base); tpl = next(f for f in base["state"]["findings"] if f["app"] == "sonarr"); rows = []
for i, (extra, det) in enumerate([({"busy": {"what": "making AI subtitles", "state": "running", "mins": 2}}, "embedded track 3: subtitles drift | lang=en | src=embedded:3"),
                                  ({}, "[working: AI subtitles queued 21:00] || embedded track 3: subtitles drift | lang=en | src=embedded:3"),
                                  ({}, "embedded track 3: subtitles 3.5s late (3/3 samples agree) | fix: shift | lang=en | src=embedded:3")]):
    f = dict(tpl); f.update(id=f"busy{i}", check="SUBS_OUT_OF_SYNC", name="Subtitles out of sync", severity="medium", sev_name="waiting", library="Anime", title=f"Harbor Tales S00E3{i}",
             path=f"/data/media/anime/Harbor Tales/Season 00/Harbor Tales - S00E3{i}.mkv", show="Harbor Tales", detail=det, plain="The subtitles run late through the whole file.", **extra); rows.append(f)
g["state"]["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] != "SUBS_OUT_OF_SYNC"][:30]
# #98: one content check runs (with its timer), one waits because Plex is playing - waiting is never shown as running
g["state"]["jobs"] = {"active": {"verify": {"queued": 0, "running": 1, "waiting": 1, "running_for": 125}}, "held": 1, "quiet": "someone is watching on Plex (1 stream)",
                      "recent": [dict(type="verify", status="running", label="Harbor Tales S00E30", result="", queued="2026-11-18T21:00", done="", running_for=125, waiting=None),
                                 dict(type="verify", status="waiting", label="Harbor Tales S00E31", result="", queued="2026-11-18T21:00", done="", running_for=None, waiting="someone is watching on Plex (1 stream)")] + base["state"]["jobs"]["recent"][:3]}
write("busy", g)
# subsgroup (2026-11-13): a show's subtitle rows get group buttons - AI subtitles, Re-time and Check timing again for all of them at once
g = copy.deepcopy(base); tpl = next(f for f in base["state"]["findings"] if f["app"] == "sonarr"); rows = []
for i, (code, det) in enumerate([("SUBS_OUT_OF_SYNC", "external 'a.en.srt': subtitles drift: +0.4s at 25% -> +3.5s at 73% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=sidecar:/a.en.srt"),
                                 ("SUBS_OUT_OF_SYNC", "external 'b.en.srt': subtitles drift: +0.4s at 25% -> +3.5s at 73% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=sidecar:/b.en.srt | bazarr=tried"),
                                 ("SUBS_OUT_OF_SYNC", "external 'c.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:/c.en.srt"),
                                 ("SUBS_OUT_OF_SYNC", "embedded track 3: subtitles drift: +0.1s at 20% -> +4.0s at 80% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=embedded:3"),
                                 ("NO_SUBS", "audio=['jpn'] embedded_subs=[] external=[] | Bazarr still searching"), ("NO_SUBS", "audio=['jpn'] embedded_subs=[] external=[] | Bazarr still searching"),
                                 ("SUBS_OUT_OF_SYNC", "external 'g.en.srt': subtitles drift: +5.5s at 30% -> +0.5s at 86% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=sidecar:/g.en.srt"),
                                 ("SUBS_OUT_OF_SYNC", "external 'h.en.srt': subtitles drift: +5.5s at 30% -> +0.5s at 86% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=sidecar:/h.en.srt"),
                                 ("NO_SUBS", "audio=['jpn'] embedded_subs=[] external=[] | Bazarr still searching")]):
    f = dict(tpl); f.update(id=f"sg{i}", app="sonarr", check=code, severity="medium", sev_name="waiting", library="Anime", title=f"Tide Runners S01E0{i + 1}", show="Tide Runners",
             path=f"/data/media/anime/Tide Runners/Season 01/Tide Runners - S01E0{i + 1}.mkv", detail=det, plain="Subtitles need work.", ai={6: "made", 7: "pieces", 8: "made"}.get(i, "")); f.pop("busy", None); rows.append(f)   # #53: AI subtitles already made / made in pieces
g["state"]["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] not in ("SUBS_OUT_OF_SYNC", "NO_SUBS")][:30]
write("subsgroup", g)
# stuck (F16, #20): a stuck download, a blocked import and a failing indexer. The two queue rows offer 'Take off the queue' (and no re-download);
# its confirm says nothing is deleted and the download stays in the client; the indexer row has no fix button at all.
g = copy.deepcopy(base); rows = []
for fid_, app_, code_, name_, sev_, title_, det_, plain_ in (
        ("stk1", "sonarr", "DOWNLOAD_STUCK", "Download stuck", "high", "Harbor Tales S02E05", "queue: stalled - status warning, downloading/warning, 12% done, grabbed 2026-11-12 10:00 (6 days ago) | client Deluge | release 'Harbor.Tales.S02E05' | says: The download is stalled with no connections | queue=77 | download=ABC",
         "This download has been in the queue for 6 days without finishing and looks stalled. 'Take off the queue' stops the wait so it can be searched again; the download itself stays in your download client."),
        ("stk2", "radarr", "IMPORT_STUCK", "Download not imported", "high", "Gamma Movie (2022)", "queue: finished, not imported - status completed, importBlocked/warning, 100% done, grabbed 2026-11-14 10:00 (4 days ago) | client Deluge | release 'Gamma.Movie.2022' | says: No files found are eligible for import | queue=78 | download=DEF",
         "The download finished, but 4 days after the grab Radarr has still not brought it into the library (details say why). 'Take off the queue' stops the wait; the download itself stays in your download client."),
        ("stk3", "sonarr", "INDEXER_DOWN", "Indexer not working", "medium", "Sonarr indexers", "IndexerLongTermStatusCheck: Indexers unavailable due to failures for more than 6 hours: Test Indexer | warning",
         "Sonarr stopped using some indexers because they kept failing, so its searches skip them. Check them in its indexer settings, or in Prowlarr if you use it."),
        ("stk4", "prowlarr", "INDEXER_DOWN", "Indexer not working", "medium", "Gap Indexer", "ProwlarrIndexer: Gap Indexer | its last 2 searches failed, last success 2026-11-17 09:00 | failing since 2026-11-17 23:00 (6 hours) | torrent",
         "Prowlarr says this indexer has been failing for 6 hours, so searches skip it or come back empty. Open Prowlarr, press Test on it, and check its address and login.")):
    rows.append(dict(id=fid_, app=app_, check=code_, name=name_, severity=sev_, sev_name=sev_, title=title_, path=None, detail=det_, plain=plain_, first_seen="2026-11-18T05:00", age_days=0.2,
                     library="Movies" if app_ == "radarr" else "TV", upcoming=False, watching=False, plex=None, arr="http://prowlarr.test" if app_ == "prowlarr" else f"http://{app_}.test/{'settings/indexers' if code_ == 'INDEXER_DOWN' else 'activity/queue'}"))
g["state"]["findings"] = rows + base["state"]["findings"][:30]
write("stuck", g)
# agreed (2026-11-24): a movie whose re-grabbed replacement has the same 10-bit video. The page hides the re-grab on that row on purpose, and its code (HI10P)
# has no underscore; a small library puts the row in the first 200. Both tripped the bot on production while the page was right.
g = copy.deepcopy(base); rows = []
for fid_, title_, lib_, det_ in (
        ("agr1", "Harbor Lights (2012)", "Movies", "[two releases agree: the re-grabbed replacement has the same HI10P - probably not a defect; re-grab hidden, ignore it if you agree] || 10-bit H.264 (yuv420p10le) - no hardware decode on any player, Plex software-transcodes"),
        ("agr2", "Second Harbor (2014)", "Movies", "10-bit H.264 (yuv420p10le) - no hardware decode on any player, Plex software-transcodes"),
        ("agr3", "Working Harbor (2016)", "Movies", "[working: re-grab] || 10-bit H.264 (yuv420p10le) - no hardware decode on any player, Plex software-transcodes")):
    rows.append(dict(id=fid_, app="radarr", check="HI10P", name="10-bit video (some players transcode)", severity="medium", sev_name="waiting", title=title_, path=f"/data/media/movies/{title_}/{title_}.mkv", detail=det_,
                     plain="10-bit H.264 video: normal for anime, but TVs and consoles cannot play it directly, so Plex transcodes.", first_seen="2026-11-18T05:00", age_days=6, library=lib_, upcoming=False, watching=False, plex=None, arr="http://radarr.test/movie/1"))
g["state"]["findings"] = rows + base["state"]["findings"][:30]
write("agreed", g)
# hookblocked (2026-12-16): the import hook's address led to a sign-in page in front of Auditarr. The apps showed the hook as fine (their Test got the
# login page's 200), Setup said "connected", and no import message arrived for 17 days. Setup must say they do not arrive, why, and offer the address field.
hb = copy.deepcopy(base); why_ = "That address leads to a sign-in page (or somewhere else), so the apps' messages never arrive. Set the hook address to one they can reach directly."
hb["hooks"] = {"hooks": [dict(app=a, connected=True, url_ok=False, same_address=True, reach=False, url="https://192.0.2.7/webhook/" + a, wants="https://192.0.2.7/webhook/" + a) for a in ("sonarr", "radarr")],
               "address": {"url": "https://192.0.2.7", "source": "PUBLIC_URL", "setting": "", "ok": False, "reason": why_}}
write("hookblocked", hb)
# orphanskip (#97): a folder of your own inside a root folder makes a pile of Unknown file rows. Rows and group headers offer 'Skip this folder' for
# the top folder below the root (never for a file straight in the root, never inside a folder an arr lists); Setup says which folders are skipped.
g = copy.deepcopy(base); tpl = next(f for f in base["state"]["findings"] if f["check"] == "ORPHAN_FILE"); rows = []
def orphan(id_, path, check="ORPHAN_FILE", detail=None, skip_dir=None, sev="medium"):
    f = dict(tpl); f.update(id=id_, check=check, name={"ORPHAN_FILE": "Unknown file", "DUPLICATE_VIDEO": "Duplicate file"}[check], severity=sev, sev_name=sev, title=path.rsplit("/", 1)[1], path=path, library="TV",
                            detail=detail or "900 MB in sonarr root /data/media/tv - not managed by any arr", plex=None, arr=None)
    if skip_dir is not None: f["skip_dir"] = skip_dir
    return f
for i in range(4): rows.append(orphan(f"osk{i}", f"/data/media/tv/Anime/Lantern Tales (2019)/Season 01/Lantern Tales (2019) - S01E0{i + 1} - Episode.mkv", skip_dir="/data/media/tv/Anime"))
for i in range(2): rows.append(orphan(f"osp{i}", f"/data/media/tv/Anime/Paper Moon (2021)/Paper Moon (2021) - S01E0{i + 1} - Episode.mkv", skip_dir="/data/media/tv/Anime"))
rows.append(orphan("osdup", "/data/media/tv/Anime/Paper Moon (2021)/Paper Moon (2021) - S01E01 - Episode.other-group.mkv", check="DUPLICATE_VIDEO", skip_dir="/data/media/tv/Anime",
                   detail="900 MB in sonarr root /data/media/tv - not managed by any arr (same episode as a managed file)"))
for i in range(2): rows.append(orphan(f"oshv{i}", f"/data/media/tv/Home Videos/Birthday {2019 + i}.mkv", skip_dir="/data/media/tv/Home Videos"))
rows.append(orphan("osroot", "/data/media/tv/Loose Clip.mkv", skip_dir=None))   # straight in the root folder: skipping it would skip the whole root
rows.append(orphan("osgap", "/data/media/tv/Harbor Tales/Season 01/Harbor Tales - S01E09.mkv", skip_dir="/data/media/tv/Harbor Tales", sev="low",
                   detail="900 MB inside sonarr's folder for 'Harbor Tales' (/data/media/tv/Harbor Tales) but the arr did not list this file - probably a reading gap: rescan in sonarr first"))
g["state"]["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] not in ("ORPHAN_FILE", "DUPLICATE_VIDEO")][:30]
g["state"]["orphan_skip"] = {"scan": True, "folders": ["/data/media/tv/Downloads", "/srv/elsewhere"], "source": "saved on the page", "left_out": [],
                             "notes": {"/srv/elsewhere": "This folder is not inside any Sonarr or Radarr root folder, so the check never looks there anyway."}}
g["settings"]["items"] = g["settings"]["items"] + [{"name": "ORPHAN_SKIP", "kind": "paths", "default": "", "env": None, "saved": "/data/media/tv/Downloads,/srv/elsewhere", "value": "/data/media/tv/Downloads,/srv/elsewhere",
                                                    "source": "saved in UI", "help": "folders the check for unknown files leaves alone", "notes": ["/srv/elsewhere: This folder is not inside any Sonarr or Radarr root folder, so the check never looks there anyway."]}]
write("orphanskip", g)
# logkinds (#61): last night's log had two kinds of error, one of them never seen in the 7 runs before
lk = copy.deepcopy(base); lk["about"] = json.load(open(os.path.join(SRC, "about.json")))
lk["about"]["log_kinds"] = [{"kind": "track prefs failed: PermissionError(#, '…')", "label": "track prefs failed", "n": 1, "new": True, "sample": "track prefs failed: PermissionError(13, 'Permission denied')"},
                            {"kind": "subsync auto-search: OperationalError('database is locked')", "label": "subsync auto-search", "n": 2, "new": False, "sample": "subsync auto-search: OperationalError('database is locked')"}]
write("logkinds", lk)
# tried (#49): a fix tried on a file whose check said the same afterwards is not offered again for that file; the row says when it was tried and
# what to try next. The same problem on another file keeps its button, and a group button leaves the retired row out.
g = copy.deepcopy(base); tpl = next(f for f in base["state"]["findings"] if f["app"] == "sonarr"); rows = []
HDR_ = "container header says 98 min but the streams end at 24 min (expected 24) - the header is wrong; 'fix header' rewrites it losslessly"
OFF_ = "audio track starts 1.80s after/before video with no matching cut in the picture - 'fix sync' removes the delay losslessly"
for i, (code, det, tried) in enumerate([("BAD_DURATION_HEADER", HDR_, {"fixheader": "Tried on 2026-12-10, no change."}), ("BAD_DURATION_HEADER", HDR_, None),
                                        ("SUBS_OUT_OF_SYNC", "external 'c.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:/c.en.srt",
                                         {"subsync_fix": "Tried on 2026-12-11, no change. Next: 'Find subtitles' gets a different file, or 'Make AI subtitles' makes one from the audio."}),
                                        ("AUDIO_OFFSET", OFF_, {"fixsync": "Tried on 2026-12-12, no change. Next: 'Download a better copy' gets a different release."}), ("AUDIO_OFFSET", OFF_, None), ("AUDIO_OFFSET", OFF_, None)]):
    f = dict(tpl); f.update(id=f"tr{i}", app="sonarr", check=code, name=(base["state"].get("names") or {}).get(code, code), severity="medium", sev_name="waiting", library="TV", title=f"Lantern Bay S01E0{i + 1}", show="Lantern Bay",
             path=f"/data/media/tv/Lantern Bay/Season 01/Lantern Bay - S01E0{i + 1}.mkv", detail=det, plain="Needs a fix.", ai=""); f.pop("busy", None); f.pop("tried", None)
    if tried: f["tried"] = tried
    rows.append(f)
g["state"]["findings"] = rows + [f for f in base["state"]["findings"] if f["check"] not in ("BAD_DURATION_HEADER", "SUBS_OUT_OF_SYNC", "AUDIO_OFFSET")][:30]
write("tried", g)
print("edge fixtures:", ", ".join(sorted(os.listdir(DST))))
