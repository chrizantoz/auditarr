"""F16 stuck downloads (#20): queue entries that sit for days, finished downloads the app cannot import, failed downloads and indexers the app
stopped using become rows; 'Take off the queue' tells the app to forget the download and NEVER deletes it from the download client or
blocklists it (the owner's choice (a), 2026-11-18). Against the fake stack (tests/mock_stack.py), in-process.
Run: python tests/stuck_downloads.py   Exit 1 on failure."""
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
T = tempfile.mkdtemp(prefix="auditarr-stuck-"); os.environ.update(CONFIG_DIR=T, REPORT_DIR=T, ARR_CONFIG_DIR=os.path.join(T, "none"), HOST_IP="", WHISPARR_APIKEY="", SPORTARR_APIKEY="", BAZARR_APIKEY="", PLEX_TOKEN="")
import mock_stack  # noqa: E402
W = mock_stack.stuck_world(mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies")))
srv = mock_stack.start(W); M = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ.update(SONARR_URL=f"{M}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{M}/radarr", RADARR_APIKEY="test")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:240]}]"))
conn = audit.db(); audit.load_settings(conn); now = time.time()
iso = mock_stack.iso; rec = mock_stack.queue_record

# ---- what counts as stuck (pure)
K = audit.queue_kind
check("a download still downloading is a download", K(dict(status="downloading", trackedDownloadState="downloading")) == "download")
check("a finished download waiting its normal turn is not stuck", K(dict(status="completed", trackedDownloadState="importPending", trackedDownloadStatus="ok")) is None)
check("a finished download the app cannot import is an import problem", K(dict(status="completed", trackedDownloadState="importBlocked", trackedDownloadStatus="warning")) == "import"
      and K(dict(status="completed", trackedDownloadState="importPending", trackedDownloadStatus="warning")) == "import")
check("a failed download is failed", K(dict(status="failed", trackedDownloadState="downloading")) == "failed" and K(dict(status="completed", trackedDownloadState="failedPending")) == "failed")
check("delayed, importing, imported and client-unavailable entries are never stuck", all(K(x) is None for x in (dict(status="delay"), dict(status="downloadClientUnavailable"), dict(status="completed", trackedDownloadState="importing"), dict(status="completed", trackedDownloadState="imported"))))

titles = {1: ("Alpha Show", "/data/tv/Alpha Show (2020)")}
recs = [rec("sonarr", id=1, seriesId=1, episodeId=104, downloadId="OLD", added=iso(5), episode={"seasonNumber": 1, "episodeNumber": 4}),   # 5 days, still downloading
        rec("sonarr", id=2, seriesId=1, episodeId=105, downloadId="NEW", added=iso(1)),                                                     # 1 day: not yet
        rec("sonarr", id=3, seriesId=1, episodeId=201, downloadId="PACK", added=iso(2), status="completed", trackedDownloadState="importPending", trackedDownloadStatus="warning", sizeleft=0,
            statusMessages=[{"title": "x", "messages": ["Episode has a TBA title and recently aired"]}], episode={"seasonNumber": 2, "episodeNumber": 1}),
        rec("sonarr", id=4, seriesId=1, episodeId=202, downloadId="PACK", added=iso(2), status="completed", trackedDownloadState="importPending", trackedDownloadStatus="warning", sizeleft=0, episode={"seasonNumber": 2, "episodeNumber": 2}),
        rec("sonarr", id=5, seriesId=1, episodeId=106, downloadId="FRESHIMP", added=iso(0.2), status="completed", trackedDownloadState="importBlocked", trackedDownloadStatus="warning"),   # 5 h: give it a day
        rec("sonarr", id=6, seriesId=1, episodeId=107, downloadId="DEAD", added=iso(4), status="warning", trackedDownloadStatus="warning", statusMessages=[{"title": "x", "messages": ["The download is stalled with no connections"]}])]
rows = {r[5].rsplit("download=", 1)[1]: r for r in audit.stuck_downloads("sonarr", recs, now, titles, {})}
check("a download not finished after 3 days is a row, one a day old is not", "OLD" in rows and "NEW" not in rows, sorted(rows))
check("…named after the show and episode, kept as Download stuck (medium)", rows.get("OLD", [0, "", "", ""])[1:4] == ("DOWNLOAD_STUCK", "medium", "Alpha Show S01E04"), rows.get("OLD"))
check("a season pack the app cannot import is ONE row naming both episodes", rows.get("PACK", [0, "", "", ""])[1:4] == ("IMPORT_STUCK", "medium", "Alpha Show S02E01/S02E02"), rows.get("PACK"))
check("an import problem only 5 hours old waits for the 24-hour mark", "FRESHIMP" not in rows)
check("a stalled download is high and says stalled", rows.get("DEAD", [0, "", ""])[2] == "high" and "stalled" in rows["DEAD"][5].split(" | ")[0], rows.get("DEAD"))
check("the app's own reason is kept in the details", "TBA title" in rows["PACK"][5], rows["PACK"][5][:200])
check("row ids are negative and stable, and never meet an episode or file id", all(r[0] < -audit.QUEUE_FID for r in rows.values()) and audit.stuck_downloads("sonarr", recs, now + 60, titles, {})[0][0] == rows["OLD"][0])
seen = {}; legacy = [dict(recs[0], added=None, downloadId="LEGACY")]
check("an app that sends no grab time is timed from the first audit that saw it", not audit.stuck_downloads("sonarr", legacy, now, titles, seen) and seen.get("sonarr|LEGACY") == now
      and audit.stuck_downloads("sonarr", legacy, now + 4 * 86400, titles, seen))
audit.ui_settings_post(conn, {"set": {"STUCK_DOWNLOAD_DAYS": "0", "STUCK_IMPORT_HOURS": "0"}}, "test")
check("0 turns each rule off", not audit.stuck_downloads("sonarr", recs, now, titles, {}))
audit.ui_settings_post(conn, {"set": {"STUCK_DOWNLOAD_DAYS": "7"}}, "test")
check("the day limit is a setting (7 days: the 5-day download is not stuck yet)", not audit.stuck_downloads("sonarr", recs, now, titles, {}))
audit.ui_settings_post(conn, {"reset": ["STUCK_DOWNLOAD_DAYS", "STUCK_IMPORT_HOURS"]}, "test")
ix = audit.indexer_rows("sonarr", [{"source": "IndexerLongTermStatusCheck", "type": "warning", "message": "Indexers unavailable due to failures for more than 6 hours: A, B"},
                                   {"source": "IndexerSearchCheck", "type": "warning", "message": "No indexers available with Automatic Search enabled"}, {"source": "UpdateCheck", "type": "warning", "message": "update"}])
check("indexer warnings become rows; other health warnings do not", [r[1:3] for r in ix] == [("INDEXER_DOWN", "medium"), ("INDEXER_DOWN", "high")], ix)
for code, det in (("DOWNLOAD_STUCK", rows["OLD"][5]), ("DOWNLOAD_STUCK", rows["DEAD"][5]), ("IMPORT_STUCK", rows["PACK"][5]), ("INDEXER_DOWN", ix[0][5]), ("INDEXER_DOWN", ix[1][5])):
    txt = audit.plain_sentence(code, "medium", "x", det, "sonarr")
    check(f"plain sentence for {code} says the download is kept and names no code", ("stays in your download client" in txt or code == "INDEXER_DOWN") and "_" not in txt and txt.endswith("."), txt)

# ---- a whole collect -> rows pass against the fake stack
apps = audit.arr_apps(); audit.collect(apps); got = []
asked = audit.stuck_pass(conn, apps, lambda *a: got.append(a))
check("the fake Radarr's blocked import becomes a 'Download not imported' row named after the movie", any(a[0] == "radarr" and a[2] == "IMPORT_STUCK" and a[4] == "Gamma Movie (2022)" for a in got), got)
check("the fake Sonarr's failing indexer becomes a row", any(a[0] == "sonarr" and a[2] == "INDEXER_DOWN" for a in got), got)
check("both apps answered both questions", {("sonarr", "queue"), ("radarr", "queue"), ("sonarr", "health"), ("radarr", "health")} <= asked, asked)
lk = dict(((a, f), ar) for a, f, p, ar in conn.execute("SELECT app, fid, plex, arr FROM links"))
check("each row links to the app's queue or indexer page", all((lk.get((a[0], a[1])) or "").endswith(("/activity/queue", "/settings/indexers")) for a in got), lk)

def plant(app, fid, code, label, detail, fid_h="stuck1"):
    conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,'high',?,NULL,?,?,?,NULL,0,1,0)",
                 (fid_h, app, fid, code, label, detail, now, now)); conn.commit()
# ---- H5 (2026-12-16): an indexer failed for days and no row came. A Radarr 7 answered /api/v3/health with the warning below (indexer name changed);
# the nightly run made the row and then dropped it, because one press of "Ignore 'Indexer not working' everywhere" on 2026-11-23 had written this
# line to ignore.txt. A check about apps has no titles: that line switched it off for every app, and nothing on the page said so. The press was a
# choice, so the line stays honoured, but as the check's setting being off: Settings shows it with the reason, and turning it on takes the line out.
REAL_HEALTH = [{"source": "IndexerLongTermStatusCheck", "type": "warning", "message": "Indexers unavailable due to failures for more than 6 hours: Public Tracker (Prowlarr)",
                "wikiUrl": "https://wiki.servarr.com/radarr/system#indexers-are-unavailable-due-to-failures"}]
OLD_UI_LINE = "INDEXER_DOWN   # every title, silenced via UI"   # exactly what the old 'Ignore everywhere' button wrote
W["health"]["radarr"] = REAL_HEALTH
def fid_hash(app, fid, code): return audit.hashlib.sha1(f"{app}|{fid}|{code}".encode()).hexdigest()[:16]
def night():
    """The rows a nightly run keeps: run_once's upsert drops a row when ignored(load_ignores(), code, label, id) says so."""
    rules = audit.load_ignores(); out = []; audit.collect(apps)
    audit.stuck_pass(conn, apps, lambda app, fid, code, sev, label, folder, detail: None if audit.ignored(rules, code, label, fid_hash(app, fid, code)) else out.append((app, fid, code, label, detail)))
    return [r for r in out if r[2] == "INDEXER_DOWN"]
ix_r = [r for r in night() if r[0] == "radarr"]
check("H5: Radarr's real health answer becomes an 'Indexer not working' row", len(ix_r) == 1 and "Public Tracker (Prowlarr)" in ix_r[0][4], ix_r)
def shown(): return next(x for x in audit.ui_settings_get()["items"] if x["name"] == "INDEXER_CHECK")
BEFORE, AFTER = "HI10P: ^Some Show\nINDEXER_DOWN: ^Sonarr indexers   # one app, by pattern: stays\n", "0123456789abcdef   # NO_SUBS Some Show S01E01"   # the last line has no newline
open(audit.IGNORE_FILE, "w").write(BEFORE + OLD_UI_LINE + "\n" + AFTER)
check("H5: the line an earlier 'Ignore everywhere' wrote is still honoured: no indexer row on the first night", not night(), night())
s_ = shown()
check("…as the check switched off, and Settings says so with the reason", audit.setting("INDEXER_CHECK") == "off" and s_["value"] == "off" and s_["source"] == "an earlier Ignore everywhere"
      and any("Ignore everywhere" in n and "Turn it on" in n for n in s_.get("notes") or []), s_)
code, obj = audit.ui_settings_post(conn, {"set": {"INDEXER_CHECK": "on"}}, "test")
check("H5: turning it on in Settings takes that line out, keeps every other rule byte for byte and ends the file with a newline", code == 200 and open(audit.IGNORE_FILE).read() == BEFORE + AFTER + "\n", (code, open(audit.IGNORE_FILE).read()))
check("…the next night has the row again, and Settings no longer gives the reason", [r for r in night() if r[0] == "radarr"] == ix_r and shown()["value"] == "on" and not shown().get("notes"), (night(), shown()))
open(audit.IGNORE_FILE, "w").write("HI10P: ^Some Show\r\n" + OLD_UI_LINE)   # Windows line ends, and the old line last with no newline after it
audit.ui_settings_post(conn, {"set": {"INDEXER_CHECK": "on"}}, "test")
check("…also when the old line is the last one with no newline after it", open(audit.IGNORE_FILE, newline="").read() == "HI10P: ^Some Show\r\n" and audit.setting("INDEXER_CHECK") == "on", repr(open(audit.IGNORE_FILE, newline="").read()))
open(audit.IGNORE_FILE, "w").write(BEFORE + AFTER)
rid = fid_hash("radarr", ix_r[0][1], "INDEXER_DOWN"); plant("radarr", ix_r[0][1], "INDEXER_DOWN", ix_r[0][3], ix_r[0][4], rid)
code, obj = audit.ui_ignore(conn, {"code": "INDEXER_DOWN", "show": ""}, "test")
check("H5: 'Ignore everywhere' on it now turns the check's setting off, where Settings shows it", code == 200 and audit.setting("INDEXER_CHECK") == "off" and obj.get("setting") == "INDEXER_CHECK", (code, obj, audit.setting("INDEXER_CHECK")))
check("…closes the open row, says how to undo it in plain words, and adds nothing to ignore.txt",
      conn.execute("SELECT resolved_at FROM finding WHERE id=?", (rid,)).fetchone()[0] is not None and "Settings" in obj.get("note", "") and "_" not in obj.get("note", "")
      and open(audit.IGNORE_FILE).read() == BEFORE + AFTER, (obj, open(audit.IGNORE_FILE).read()[-200:]))
check("…and the next night makes no indexer rows", not night())
audit.ui_settings_post(conn, {"reset": ["INDEXER_CHECK"]}, "test")
plant("radarr", ix_r[0][1], "INDEXER_DOWN", ix_r[0][3], ix_r[0][4], rid)
code, obj = audit.ui_ignore(conn, {"id": rid}, "test")
check("H5: Ignore on the row hides that warning the next night", code == 200 and not [r for r in night() if r[0] == "radarr"], night())
check("…and its rule gets a line of its own although ignore.txt had no newline at the end", open(audit.IGNORE_FILE).read().startswith(BEFORE + AFTER + "\n" + rid), open(audit.IGNORE_FILE).read()[-160:])

W["health"]["radarr"] = [dict(REAL_HEALTH[0], message="Indexers unavailable due to failures for more than 6 hours: Paid Indexer (Prowlarr), Public Tracker (Prowlarr)")]
later = [r for r in night() if r[0] == "radarr"]
check("…but not a later warning that names another indexer", len(later) == 1 and "Paid Indexer" in later[0][4], later)
W["health"]["radarr"] = []
# ---- every write to ignore.txt keeps the person's rules whole (2026-12-16): a file saved without a last newline glued the next Ignore onto its last rule, and both broke
open(audit.IGNORE_FILE, "w").write("HI10P: ^Some Show")   # a hand-written rule, no newline after it
plant("sonarr", 4242, "NO_SUBS", "Other Show S01E02", "no subtitles", "abcdef0123456789")
code, obj = audit.ui_ignore(conn, {"id": "abcdef0123456789"}, "test"); rules = audit.load_ignores()
check("Ignore on a row of a file with no last newline: the old rule and the new one both work",
      code == 200 and audit.ignored(rules, "HI10P", "Some Show S02E03", "0" * 16) and audit.ignored(rules, "NO_SUBS", "Other Show S01E02", "abcdef0123456789"), (code, open(audit.IGNORE_FILE).read()))
code, obj = audit.ui_ignore(conn, {"code": "HI10P", "show": "Third Show"}, "test"); rules = audit.load_ignores()
check("…and so do later presses; the file always ends with a newline", code == 200 and audit.ignored(rules, "HI10P", "Third Show S01E01", "0" * 16) and audit.ignored(rules, "HI10P", "Some Show S01E01", "0" * 16)
      and audit.ignored(rules, "NO_SUBS", "x", "abcdef0123456789") and open(audit.IGNORE_FILE).read().endswith("\n"), open(audit.IGNORE_FILE).read())
open(audit.IGNORE_FILE, "w").write("")

# ---- Take off the queue
row = next(a for a in got if a[0] == "radarr")
plant("radarr", row[1], row[2], row[4], row[6])
audit.READ_ONLY = True; srv.calls.clear()
try: code, obj = audit.ui_act(conn, {"id": "stuck1", "action": "unqueue"}, "test")
except audit.ReadOnly: code, obj = "refused", {}
check("read-only mode refuses it and sends nothing (a staged update cannot press it)", code == "refused" and not srv.calls and W["queue"]["radarr"], (code, obj, srv.calls))
audit.READ_ONLY = False
srv.calls.clear(); code, obj = audit.ui_act(conn, {"id": "stuck1", "action": "unqueue"}, "test")
dels = [c for c in srv.calls if c["method"] == "DELETE"]
check("Take off the queue sends one DELETE for that queue entry", code == 200 and len(dels) == 1 and dels[0]["app"] == "radarr" and dels[0]["path"] == "/api/v3/queue/5001", (code, obj, dels))
check("…with removeFromClient=false and blocklist=false: the download stays in the client", dels and dels[0]["query"].get("removeFromClient") == ["false"] and dels[0]["query"].get("blocklist") == ["false"], dels and dels[0]["query"])
check("no other write went out (no search, no blocklist, no client call)", len(srv.calls) == 1, srv.calls)
check("the app no longer lists it and the row is closed", not W["queue"]["radarr"] and conn.execute("SELECT resolved_at FROM finding WHERE id='stuck1'").fetchone()[0] is not None)
check("the answer says nothing was deleted and the download is still in the client", "Nothing was deleted" in obj.get("note", "") and "Deluge" in obj.get("note", ""), obj)
a_ = conn.execute("SELECT kind, result FROM action WHERE kind='unqueue' ORDER BY ts DESC LIMIT 1").fetchone()
check("Actions records it with the download left untouched", a_ and "left untouched in Deluge" in a_[1], a_)
check("Today counts it under what was done", audit.today_summary(conn)["did"].get("stuck downloads taken off the queue") == 1, audit.today_summary(conn)["did"])
plant("radarr", row[1], row[2], row[4], row[6], "stuck2"); srv.calls.clear()
code, obj = audit.ui_act(conn, {"id": "stuck2", "action": "unqueue"}, "test")
check("pressed again after it left the queue: nothing is sent, the row just closes", code == 200 and obj.get("already_gone") and not [c for c in srv.calls if c["method"] == "DELETE"], (code, obj))
W["queue"]["sonarr"] = [rec("sonarr", id=11, seriesId=1, episodeId=201, downloadId="PACK2", added=iso(5)), rec("sonarr", id=12, seriesId=1, episodeId=202, downloadId="PACK2", added=iso(5))]
plant("sonarr", -1, "DOWNLOAD_STUCK", "Alpha Show S02", "queue: not finished | queue=11 | download=PACK2", "stuck3"); srv.calls.clear()
code, obj = audit.ui_act(conn, {"id": "stuck3", "action": "unqueue"}, "test")
check("a season pack leaves the queue with one press (one DELETE drops every episode)", code == 200 and not W["queue"]["sonarr"] and len([c for c in srv.calls if c["method"] == "DELETE"]) == 1, (code, obj, srv.calls))
plant("sonarr", -5, "MISSING_EPISODE", "Alpha Show S01E04", "released 2026-10-12", "miss1")
code, obj = audit.ui_act(conn, {"id": "miss1", "action": "unqueue"}, "test")
check("the button is refused on any other kind of row", code == 400, (code, obj))
plant("sonarr", -1, "DOWNLOAD_STUCK", "x", "queue: not finished", "stuck4")
code, obj = audit.ui_act(conn, {"id": "stuck4", "action": "unqueue"}, "test")
check("a row that does not name its download is refused, nothing sent", code == 400, (code, obj))
src = open(os.path.join(ROOT, "audit.py")).read()
check("nothing in Auditarr ever asks an app to delete from the download client or to blocklist", "removeFromClient=true" not in src and "blocklist=true" not in src)
# ---- #134: Prowlarr's own view of its indexers. An arr lists a failing indexer only while it is backed off, so a night can fall between two
# back-offs; Prowlarr is asked too (read-only), and an indexer whose most recent search failed counts although nothing is backed off right now.
PR = audit.prowlarr_rows; t0 = now
ixs = [dict(id=1, name="Alpha Indexer", enable=True, protocol="torrent"), dict(id=2, name="Beta Indexer", enable=True, protocol="usenet"), dict(id=3, name="Off Indexer", enable=False)]
hev = lambda i, h, ok, kind="indexerQuery": dict(indexerId=i, date=iso(h / 24), successful=ok, eventType=kind)
r_ = PR(ixs, [dict(indexerId=1, disabledTill=iso(-0.2), mostRecentFailure=iso(0.1), initialFailure=iso(2.2)), dict(indexerId=3, disabledTill=iso(-0.2), initialFailure=iso(2))], [], t0)
check("#134: an indexer Prowlarr has backed off is one row named after it, with why and since when; a switched-off one is not",
      [(x[1], x[2], x[3]) for x in r_] == [("INDEXER_DOWN", "medium", "Alpha Indexer")] and "stopped using it until" in r_[0][5] and "failing since" in r_[0][5] and "(2 days)" in r_[0][5], r_)
check("#134: a back-off that already ended, with no failed search since, is no row", PR(ixs, [dict(indexerId=1, disabledTill=iso(0.1), initialFailure=iso(2))], [], t0) == [])
r_ = PR(ixs, [], [hev(2, 20, True), hev(2, 6, False), hev(2, 3, False, "indexerRss"), hev(1, 9, False), hev(1, 2, True), hev(1, 1, False, "releaseGrabbed")], t0)
check("#134: the missed night: not backed off, but the most recent search failed after the last one that worked -> a row, since the first failure after that success",
      [x[3] for x in r_] == ["Beta Indexer"] and "its last 2 searches failed" in r_[0][5] and "(6 hours)" in r_[0][5], r_)
check("#134: a failure followed by a success is no row, and one failed grab is about a release, not the indexer", not any(x[3] == "Alpha Indexer" for x in r_), r_)
check("#134: no success at all in the window says so", "no success in the last 24 hours" in PR(ixs, [], [hev(2, 6, False)], t0)[0][5])
check("#134: an indexer an arr's own warning already names gives no second row", PR(ixs, [], [hev(2, 6, False)], t0, {"beta indexer"}) == []
      and audit.arr_named_indexers([dict(source="IndexerLongTermStatusCheck", message="Indexers unavailable due to failures for more than 6 hours: Beta Indexer (Prowlarr), Other One"), dict(source="UpdateCheck", message="x: Alpha Indexer")]) == {"beta indexer", "other one"})
check("#134: answers of the wrong shape make no row and no crash", PR([None, 3, {"name": "x"}], [None, "x"], [None, {"indexerId": 1}, {"date": "nonsense", "indexerId": 1}], t0) == [] and PR(None, None, None, t0) == [])
check("#134: the plain sentence names Prowlarr, how long, and what to do; no code words", (lambda s_: "Prowlarr" in s_ and "6 hours" in s_ and "Test" in s_ and "_" not in s_ and "ProwlarrIndexer" not in s_)(audit.plain_sentence("INDEXER_DOWN", "medium", "Beta Indexer", r_[0][5], "prowlarr")), audit.plain_sentence("INDEXER_DOWN", "medium", "Beta Indexer", r_[0][5], "prowlarr"))
# the fake stack: Sonarr warns about 'Test Indexer' (stuck_world); Prowlarr is not set up yet
mock_stack.prowlarr_world(W); asked_p = []; real_answers = audit.prowlarr_answers
audit.prowlarr_answers = lambda *a: (asked_p.append(a[0]), real_answers(*a))[1]
before = night()
check("#134: without Prowlarr set up nothing changes: the same rows as before, and Prowlarr is never asked", not asked_p and [r[0] for r in before] == ["sonarr"] and audit.prowlarr_conf() == ("", None), (asked_p, before))
os.environ.update(PROWLARR_URL=f"{M}/prowlarr", PROWLARR_APIKEY="test"); srv.calls.clear()
rows_p = night(); by_app = {}
for r in rows_p: by_app.setdefault(r[0], []).append(r[3])
check("#134: with Prowlarr set up, its backed-off indexer and its missed-night indexer are rows with the app shown as Prowlarr", sorted(by_app.get("prowlarr", [])) == ["Backed Off Indexer", "Gap Indexer"], by_app)
check("#134: the indexer Sonarr and Prowlarr both report is one row (Sonarr's), not two", by_app.get("sonarr") == ["Sonarr indexers"] and sum("Test Indexer" in r[4] or r[3] == "Test Indexer" for r in rows_p) == 1, rows_p)
check("#134: Prowlarr was only read: no write was sent to it", asked_p and not [c for c in srv.calls if c["app"] == "prowlarr"], srv.calls)
lk = dict(((a, f), ar) for a, f, p, ar in conn.execute("SELECT app, fid, plex, arr FROM links"))
check("#134: each Prowlarr row links to Prowlarr", all(lk.get((r[0], r[1])) == f"{M}/prowlarr" for r in rows_p if r[0] == "prowlarr"), [lk.get((r[0], r[1])) for r in rows_p])
W["health"]["sonarr"] = []; alone = night()
check("#134: once Sonarr stops warning, that indexer is Prowlarr's row", sorted(r[3] for r in alone) == ["Backed Off Indexer", "Gap Indexer", "Test Indexer"] and {r[0] for r in alone} == {"prowlarr"}, alone)
gap = next(r for r in alone if r[3] == "Gap Indexer"); gid = fid_hash("prowlarr", gap[1], "INDEXER_DOWN"); plant("prowlarr", gap[1], "INDEXER_DOWN", gap[3], gap[4], gid)
code, obj = audit.ui_ignore(conn, {"id": gid}, "test")
check("#134: Ignore on one Prowlarr row hides that indexer the next night and no other", code == 200 and sorted(r[3] for r in night()) == ["Backed Off Indexer", "Test Indexer"], (code, obj, night()))
asked_p.clear(); audit.ui_settings_post(conn, {"set": {"INDEXER_CHECK": "off"}}, "test"); got_off = []; a_off = audit.stuck_pass(conn, apps, lambda *a: got_off.append(a))
check("#134: with the indexer check switched off Prowlarr is not asked and makes no row; rows from before may close", not asked_p and not [a for a in got_off if a[2] == "INDEXER_DOWN"] and ("prowlarr", "health") in a_off, (asked_p, got_off))
audit.ui_settings_post(conn, {"reset": ["INDEXER_CHECK"]}, "test")
W["down"] = ["prowlarr"]; got_dn = []; a_dn = audit.stuck_pass(conn, apps, lambda *a: got_dn.append(a)); W["down"] = []
check("#134: a Prowlarr that does not answer costs nothing else: the apps are still asked, its own rows are kept open (not asked), and it shows as unreachable",
      ("prowlarr", "health") not in a_dn and ("radarr", "queue") in a_dn and not [a for a in got_dn if a[0] == "prowlarr"] and "prowlarr" in audit.degraded(), (a_dn, audit.degraded()))
audit.stuck_pass(conn, apps, lambda *a: None); check("…and it counts as reachable again on the next answer", "prowlarr" not in audit.degraded(), audit.degraded())
# QA r4 L1: Prowlarr answers, but one entry of its history cannot be read (an id that is a list). That is a failed look, not "no indexer is failing"
W["prowlarr"]["history"].append(dict(W["prowlarr"]["history"][0], indexerId=[1])); got_bad = []; a_bad = audit.stuck_pass(conn, apps, lambda *a: got_bad.append(a)); W["prowlarr"]["history"].pop()
check("L1: a Prowlarr answer that cannot be read keeps Prowlarr's open rows (not asked) and shows it as unreachable, and the apps are still asked",
      ("prowlarr", "health") not in a_bad and ("radarr", "queue") in a_bad and not [a for a in got_bad if a[0] == "prowlarr"] and "prowlarr" in audit.degraded(), (a_bad, got_bad, audit.degraded()))
a_good = audit.stuck_pass(conn, apps, lambda *a: None); check("L1: …and the next readable answer counts again", ("prowlarr", "health") in a_good and "prowlarr" not in audit.degraded(), (a_good, audit.degraded()))
su = {x["kind"]: x for x in audit.ui_setup(conn)["services"]}.get("prowlarr") or {}
check("#134: Setup shows Prowlarr as an optional app, connected, with its version", su.get("ok") and su.get("optional") and su.get("version") and su.get("url") == f"{M}/prowlarr" and su.get("has_key"), su)
tc = audit.test_connection("prowlarr", f"{M}/prowlarr", "wrong")
check("#134: Test with a wrong key says the key was rejected, in plain words", not tc["ok"] and "Prowlarr rejected the key" in tc.get("error", ""), tc)
os.environ.update(DISCOVER_EXTRA=f"{M}/prowlarr"); audit_E = audit.E("DISCOVER_EXTRA"); found = {x["kind"]: x for x in audit.discover_services()["found"]} if audit_E else {}
check("#134: Find my apps finds Prowlarr", found.get("prowlarr", {}).get("url") == f"{M}/prowlarr" and found["prowlarr"]["name"] == "Prowlarr" and found["prowlarr"]["key_found"], found)
os.environ.update(PROWLARR_URL="", PROWLARR_APIKEY="", DISCOVER_EXTRA=""); audit.prowlarr_answers = real_answers
srv.shutdown()
bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
