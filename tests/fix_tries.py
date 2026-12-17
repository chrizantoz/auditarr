"""#49 (lesson of #48: Bazarr's re-time was offered again and again although it never changed the timing). Every fix button notes what its own
check said before and after; when nothing changed, that button retires for that file only, the row says so, and a changed file brings it back.
Run: python tests/fix_tries.py   Exit 1 on failure."""
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="auditarr-tries-"); os.environ["CONFIG_DIR"] = TMP; os.environ["REPORT_DIR"] = os.path.join(TMP, "reports"); os.makedirs(os.environ["REPORT_DIR"])
os.environ["LOCK_DIR"] = os.path.join(TMP, "locks")
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:240]}]"))
conn = audit.db()
def media(name):
    p = os.path.join(TMP, name); open(p, "wb").write(b"\0" * 4096); os.utime(p, (time.time() - 3600, time.time() - 3600)); return p
def finding(fid, code, path, detail, afid):
    conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,0,1,0)",
                 (fid, "sonarr", afid, code, "medium", "Harbor Tales S01E0" + str(afid), path, detail, time.time() - 86400, time.time() - 86400)); conn.commit()
pressed = []
def fake_fix(conn_, body, actor):   # stands in for the real fix: it rewrites the file (as a remux would) and closes the row, like every real fix does
    pressed.append(body["id"]); f = audit.finding_row(conn_, body["id"]); open(f["path"], "ab").write(b"\1" * 16); audit.resolve_finding(conn_, f["id"])
    return 200, ({"ok": True, "queued": True} if body.get("queue") else {"ok": True})
audit._ui_act = fake_fix
def audit_looks(fid, code, path, detail, afid, started=None):   # the next audit (or re-check) writes what its check says now
    audit.upsert_finding(conn, fid, "sonarr", afid, code, "medium", "Harbor Tales S01E0" + str(afid), path, detail, started or time.time() + 1); conn.commit()
def retired(fid): return audit.fix_retired(conn, audit.finding_row(conn, fid))

HDR = "container header says 98 min but the streams end at 24 min (expected 24) - the header is wrong, Plex shows the wrong length and seeking misbehaves; 'fix header' rewrites it losslessly"
a, b = media("a.mkv"), media("b.mkv")
finding("fa", "BAD_DURATION_HEADER", a, HDR, 1); finding("fb", "BAD_DURATION_HEADER", b, HDR, 2)
code, obj = audit.ui_act(conn, {"id": "fa", "action": "fixheader"}, "test")
row = conn.execute("SELECT before, after FROM fixtry WHERE kind='fixheader' AND path=?", (a,)).fetchone()
check("a fix button notes what its check said before the press", code == 200 and row and row[0] == audit.check_said(HDR) and row[1] is None, (code, obj, row))
check("until the check looks again the button stays", retired("fa") == {}, retired("fa"))
audit_looks("fa", "BAD_DURATION_HEADER", a, HDR, 1)
r = retired("fa").get("fixheader", "")
check("the check says the same on the fixed file: Fix the time bar retires for that file", r.startswith("Tried on ") and "no change" in r, retired("fa"))
check("...and only for that file: the same problem on another file keeps its button", retired("fb") == {}, retired("fb"))
n = len(pressed); code, obj = audit.ui_act(conn, {"id": "fa", "action": "fixheader"}, "test")
check("a second press (a group press, an old page) is refused with the sentence, and the file is not touched", code == 409 and "no change" in obj.get("error", "") and len(pressed) == n, (code, obj))
code, obj = audit.ui_act(conn, {"id": "fb", "action": "fixheader"}, "test")
check("the other file can still be fixed", code == 200 and pressed[-1] == "fb", (code, obj))

OFF = "audio track starts 1.80s after/before video with no matching cut in the picture - spot-check sync on a direct-play device; 'fix sync' removes the delay losslessly"
c = media("c.mkv"); finding("fc", "AUDIO_OFFSET", c, OFF, 3)
audit.ui_act(conn, {"id": "fc", "action": "fixsync"}, "test"); audit_looks("fc", "AUDIO_OFFSET", c, OFF.replace("1.80s", "0.90s"), 3)
check("a fix that changed what the check sees keeps its button", retired("fc") == {}, retired("fc"))
d = media("d.mkv"); finding("fd", "AUDIO_OFFSET", d, OFF, 4); audit.ui_act(conn, {"id": "fd", "action": "fixsync"}, "test")
check("a fix that worked (the check stays quiet afterwards) retires nothing", retired("fd") == {} and audit.fix_retired(conn, dict(audit.finding_row(conn, "fd"), detail=OFF)) == {})

e = media("e.mkv"); finding("fe", "AUDIO_OFFSET", e, OFF, 5); audit.ui_act(conn, {"id": "fe", "action": "fixsync"}, "test")
audit_looks("fe", "AUDIO_OFFSET", e, OFF, 5, started=time.time() - 600)   # an audit that began before the press writes back its older view
check("a look that began before the fix does not count as 'after'", conn.execute("SELECT after FROM fixtry WHERE path=?", (e,)).fetchone()[0] is None)
audit_looks("fe", "AUDIO_OFFSET", e, OFF, 5)
check("the audio-delay row points to the next option", "Next: 'Download a better copy'" in retired("fe").get("fixsync", ""), retired("fe"))
os.utime(e, (time.time(), time.time()))   # Sonarr imports a new copy under the same name (or anything else touches the file)
check("a changed file (mtime) brings the button back", retired("fe") == {}, retired("fe"))
n = len(pressed); code, _ = audit.ui_act(conn, {"id": "fe", "action": "fixsync"}, "test")
check("...and the server lets it run again", code == 200 and len(pressed) == n + 1)

SYNC = "external 'c.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:/c.en.srt"
s_ = media("s.mkv"); finding("fs", "SUBS_OUT_OF_SYNC", s_, SYNC, 6); audit.ui_act(conn, {"id": "fs", "action": "subsync_fix"}, "test")
audit_looks("fs", "SUBS_OUT_OF_SYNC", s_, SYNC.replace("3/3 samples agree", "2/3 samples agree; after a second look"), 6)
r = retired("fs").get("subsync_fix", "")
check("Re-time: the same offset again (other sample count) retires it and names Find subtitles / Make AI subtitles", "no change" in r and "Find subtitles" in r and "Make AI subtitles" in r, retired("fs"))
check("...and a new subtitle file that the check judges differently offers it again", audit.fix_retired(conn, dict(audit.finding_row(conn, "fs"), detail=SYNC.replace("2.4s", "6.0s"))) == {})

q = media("q.mkv"); finding("fq", "SUBS_OUT_OF_SYNC", q, SYNC, 7); audit.ui_act(conn, {"id": "fq", "action": "subsync_fix", "queue": True}, "test")
check("a fix that only queued a job (Bazarr's re-time) is not measured here: behaves as today", not conn.execute("SELECT 1 FROM fixtry WHERE path=?", (q,)).fetchone())
z = media("z.mkv"); finding("fz", "BAD_DURATION_HEADER", z, "", 8); audit.ui_act(conn, {"id": "fz", "action": "fixheader"}, "test")
check("a row with nothing recorded before the press is not measured: behaves as today", not conn.execute("SELECT 1 FROM fixtry WHERE path=?", (z,)).fetchone())
os.remove(b); audit_looks("fb", "BAD_DURATION_HEADER", b, HDR, 2)
check("a file that cannot be read afterwards retires nothing", retired("fb") == {})

audit.refresh_reports(conn); st = audit.ui_state(conn); by = {f["id"]: f for f in st.get("findings") or []}
check("the page gets the sentence on the retired row only", "no change" in (by.get("fa", {}).get("tried") or {}).get("fixheader", "") and not by.get("fb", {}).get("tried") and not by.get("fc", {}).get("tried"), {k: v.get("tried") for k, v in by.items()})
conn.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
