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

srt_ = media("s.en.srt"); SYNC = f"external 's.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:{srt_}"
s_ = media("s.mkv"); finding("fs", "SUBS_OUT_OF_SYNC", s_, SYNC, 6); audit.ui_act(conn, {"id": "fs", "action": "subsync_fix"}, "test")
audit_looks("fs", "SUBS_OUT_OF_SYNC", s_, SYNC.replace("3/3 samples agree", "2/3 samples agree; after a second look"), 6)
r = retired("fs").get("subsync_fix", "")
check("Re-time: the same offset again (other sample count) retires it and names Find subtitles / Make AI subtitles", "no change" in r and "Find subtitles" in r and "Make AI subtitles" in r, retired("fs"))
check("...and a new subtitle file that the check judges differently offers it again", audit.fix_retired(conn, dict(audit.finding_row(conn, "fs"), detail=SYNC.replace("2.4s", "6.0s"))) == {})

q = media("q.mkv"); finding("fq", "SUBS_OUT_OF_SYNC", q, SYNC, 7); audit.ui_act(conn, {"id": "fq", "action": "subsync_fix", "queue": True}, "test")
check("a fix that only queued a job (Bazarr's re-time) is not measured here: behaves as today", not conn.execute("SELECT 1 FROM fixtry WHERE path=?", (q,)).fetchone())
# QA r4 L6: Re-time was retired by the video file and the exact seconds. A tenth of a second of difference between two measurements kept the button
# for ever; another subtitle file with the same lateness was "tried" although nothing was tried on it. Now: the subtitle file the row names, and the
# lateness compared within half a second (QA r5 L3, below).
def late(sub, secs, src=None): return f"external '{os.path.basename(sub)}': subtitles {secs}s late (3/3 samples agree) | fix: shift | lang=en | src={src or 'sidecar:' + sub}"
v6 = media("l6.mkv"); sub6 = media("l6.en.srt"); finding("f6", "SUBS_OUT_OF_SYNC", v6, late(sub6, "3.1"), 31)
audit.ui_act(conn, {"id": "f6", "action": "subsync_fix"}, "test"); audit_looks("f6", "SUBS_OUT_OF_SYNC", v6, late(sub6, "3.2"), 31)
check("L6 Re-time: 3.1 s before and 3.2 s after are the same answer (a tenth apart): retired", "no change" in retired("f6").get("subsync_fix", ""), retired("f6"))
# QA r5 L3: the latenesses were rounded to half seconds before they were compared, so 3.2 s and 3.3 s (3.0 and 3.5) still kept the button. Now the
# difference is compared: under half a second is the same answer, whichever half-second steps the two values sit in.
same = lambda x, y: audit.said_same("subsync_fix", audit.tried_said("subsync_fix", late(sub6, x)), audit.tried_said("subsync_fix", late(sub6, y)))
check("r5 L3 Re-time: a tenth of a second apart is always the same answer (3.1/3.2, 3.2/3.3, 3.7/3.8, 3.24/3.26), and so is under half a second", all(same(x, y) for x, y in (("3.1", "3.2"), ("3.2", "3.3"), ("3.7", "3.8"), ("3.24", "3.26"), ("2.8", "3.2"))),
      [(x, y) for x, y in (("3.1", "3.2"), ("3.2", "3.3"), ("3.7", "3.8"), ("3.24", "3.26"), ("2.8", "3.2")) if not same(x, y)])
check("r5 L3 Re-time: half a second or more apart is another answer, and so is late against early", not same("3.2", "3.7") and not same("3.0", "3.5") and not same("1.2", "2.4")
      and not audit.said_same("subsync_fix", audit.tried_said("subsync_fix", late(sub6, "3.2")), audit.tried_said("subsync_fix", late(sub6, "3.2").replace("s late", "s early"))) and "1.80s" in audit.tried_said("fixsync", OFF))
check("r5 L3 Re-time: a re-check a tenth of a second away from the last one keeps the button retired", "no change" in audit.fix_retired(conn, dict(audit.finding_row(conn, "f6"), detail=late(sub6, "3.3"))).get("subsync_fix", ""))
check("r5 L3 Re-time: a lateness half a second or more away offers the button again", audit.fix_retired(conn, dict(audit.finding_row(conn, "f6"), detail=late(sub6, "3.7"))) == {})
for n_, (b_, a_) in enumerate((("3.2", "3.3"), ("3.7", "3.8"))):   # the two pairs the QA round measured: they sit in two half-second steps
    v_ = media(f"r5l3-{n_}.mkv"); s_r5 = media(f"r5l3-{n_}.en.srt"); finding(f"r5{n_}", "SUBS_OUT_OF_SYNC", v_, late(s_r5, b_), 40 + n_)
    audit.ui_act(conn, {"id": f"r5{n_}", "action": "subsync_fix"}, "test"); audit_looks(f"r5{n_}", "SUBS_OUT_OF_SYNC", v_, late(s_r5, a_), 40 + n_)
    check(f"r5 L3 Re-time: {b_} s before and {a_} s after is no change: the button is retired", "no change" in retired(f"r5{n_}").get("subsync_fix", ""), retired(f"r5{n_}"))
os.utime(v6, (time.time(), time.time()))
check("L6 Re-time: the video file changing does not bring the button back (the try was about the subtitle file)", "no change" in retired("f6").get("subsync_fix", ""), retired("f6"))
open(sub6, "wb").write(b"another subtitle file under the same name")
check("L6 Re-time: another subtitle file with the same lateness is not 'tried': the button is back", retired("f6") == {}, retired("f6"))
n = len(pressed); code, _ = audit.ui_act(conn, {"id": "f6", "action": "subsync_fix"}, "test")
check("L6 Re-time: ...and the server lets it run on that file", code == 200 and len(pressed) == n + 1, code)
v7 = media("l7.mkv"); finding("f7", "SUBS_OUT_OF_SYNC", v7, late(v7, "3.1", "embedded:2"), 32)
audit.ui_act(conn, {"id": "f7", "action": "subsync_fix"}, "test"); audit_looks("f7", "SUBS_OUT_OF_SYNC", v7, late(v7, "3.2", "embedded:2"), 32)
check("L6 Re-time: a track built into the video is retired the same way", "no change" in retired("f7").get("subsync_fix", ""), retired("f7"))
os.utime(v7, (time.time(), time.time()))
check("L6 Re-time: ...and there the video is the subtitle file: a changed video brings the button back", retired("f7") == {}, retired("f7"))
v8 = media("l8.mkv"); sub8 = media("l8.en.srt"); open(sub8, "ab").write(b"x"); finding("f8", "SUBS_OUT_OF_SYNC", v8, late(sub8, "3.0"), 33); sm8 = audit._size_mtime(v8)
conn.execute("INSERT OR REPLACE INTO fixtry VALUES(?,?,?,?,?,?,?,?)", ("subsync_fix", v8, "SUBS_OUT_OF_SYNC", audit.check_said(late(sub8, "3.0")), sm8[0], sm8[1], time.time() - 60, audit.check_said(late(sub8, "3.0")))); conn.commit()
check("L6 Re-time: a 'tried' note saved before this change (by the video file) no longer matches: the button comes back once", retired("f8") == {}, retired("f8"))
z = media("z.mkv"); finding("fz", "BAD_DURATION_HEADER", z, "", 8); audit.ui_act(conn, {"id": "fz", "action": "fixheader"}, "test")
check("a row with nothing recorded before the press is not measured: behaves as today", not conn.execute("SELECT 1 FROM fixtry WHERE path=?", (z,)).fetchone())
os.remove(b); audit_looks("fb", "BAD_DURATION_HEADER", b, HDR, 2)
check("a file that cannot be read afterwards retires nothing", retired("fb") == {})

audit.refresh_reports(conn); st = audit.ui_state(conn); by = {f["id"]: f for f in st.get("findings") or []}
check("the page gets the sentence on the retired row only", "no change" in (by.get("fa", {}).get("tried") or {}).get("fixheader", "") and not by.get("fb", {}).get("tried") and not by.get("fc", {}).get("tried"), {k: v.get("tried") for k, v in by.items()})

# the night's own fixes (no button): the automatic time-bar repair goes through the same door, so its try is noted and a no-change file is left alone
logged = []; real_log = audit.log; audit.log = lambda *x: logged.append(" ".join(str(y) for y in x))
n1, n2 = media("n1.mkv"), media("n2.mkv"); finding("fn1", "BAD_DURATION_HEADER", n1, HDR, 11); finding("fn2", "BAD_DURATION_HEADER", n2, HDR, 12)
ids = lambda: [r[0] for r in audit.night_fixheader_picks(conn)]
check("night: both new files are picked for the automatic time-bar repair", {"fn1", "fn2"} <= set(ids()) and "fa" not in ids(), ids())
code, obj = audit.ui_act(conn, {"id": "fn1", "action": "fixheader"}, "nightly")
check("night: the automatic repair notes its try like a button press does", code == 200 and conn.execute("SELECT 1 FROM fixtry WHERE kind='fixheader' AND path=? AND after IS NULL", (n1,)).fetchone(), (code, obj))
audit_looks("fn1", "BAD_DURATION_HEADER", n1, HDR, 11); logged.clear(); got = ids()
check("night: a file repaired before whose check says the same afterwards is not repaired again; the other one still is", "fn1" not in got and "fn2" in got, got)
check("night: one plain line says so", len([x for x in logged if "left alone" in x]) == 1 and not audit._ERRLINE.search(" ".join(logged)), logged)
open(n1, "ab").write(b"\2" * 8)
check("night: a changed file is tried again", "fn1" in ids(), ids())
# fix defaults has no button and no finding: its own reason stands in for the check's answer
real = (audit.apply_defaults, audit.setting, audit.gate, audit.plan_defaults, audit.is_matroska, audit.shared_with_download, audit.queue_plex); calls = []; real_setting = audit.setting
audit.apply_defaults = lambda *a_: (calls.append(a_[0]), (True, "ok"))[1]   # mkvpropedit "works" every time, yet the file reads the same afterwards
audit.setting = lambda k: {"TRACK_PREFS": "on", "TRACK_PREFS_MAX": "50"}.get(k, real_setting(k)); audit.gate = lambda v, n_: v
audit.plan_defaults = lambda it: (1, 1, "audio default None->1 (eng)"); audit.is_matroska = lambda it: True; audit.shared_with_download = lambda p_: False; audit.queue_plex = lambda p_: None
t = media("t.mkv"); item = lambda: {"path": t, "mtime": os.stat(t).st_mtime, "missing": False, "intent": {"ignore": False}, "app": "sonarr", "fid": 21, "label": "Harbor Tales S01E21", "probe": {"streams": [{"codec_type": "audio", "disposition": {"default": 0}}]}}
def forget(): conn.execute("DELETE FROM trackprefs WHERE path=?", (t,)); conn.commit()   # whatever made the night look again (the real case: 14 nights in a row)
audit.do_track_prefs(conn, [item()])
row = conn.execute("SELECT before, size, after FROM fixtry WHERE kind='auto:fixdefaults' AND path=?", (t,)).fetchone()
check("night: fix defaults notes its try (why it ran, and the file it left)", calls == [t] and row and row[0] == "audio default None->1 (eng)" and row[1] == os.path.getsize(t) and row[2] is None, (calls, row))
forget(); logged.clear(); audit.do_track_prefs(conn, [item()]); forget(); audit.do_track_prefs(conn, [item()])
check("night: the very same file with the very same reason is not edited again, night after night", calls == [t], calls)
check("night: each night says so in one plain line", len([x for x in logged if "left alone" in x]) == 2 and not audit._ERRLINE.search(" ".join(logged)), logged)
audit.plan_defaults = lambda it: (2, 1, "audio default 1->2 (jpn)"); forget(); audit.do_track_prefs(conn, [item()])
check("night: a different reason is a new try", calls == [t, t], calls)
open(t, "ab").write(b"\3" * 8); forget(); audit.do_track_prefs(conn, [item()])
check("night: a changed file is tried again", calls == [t, t, t], calls)
audit.apply_defaults, audit.setting, audit.gate, audit.plan_defaults, audit.is_matroska, audit.shared_with_download, audit.queue_plex = real; audit.log = real_log
conn.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
