"""Rewrap the file (MP4_IN_MKV): a real MP4 saved with a .mkv name is rewrapped as Matroska by mkvmerge, nothing re-encoded.
The new file is built beside the old one and checked before the original goes to the trash; a failure leaves the original untouched.
Needs ffmpeg and mkvmerge. Run: python tests/remux.py   Exit 1 on failure."""
import os, sys, shutil, subprocess, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="auditarr-remux-"); os.environ["CONFIG_DIR"] = TMP; os.environ["REPORT_DIR"] = os.path.join(TMP, "reports"); os.makedirs(os.environ["REPORT_DIR"])
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:240]}]"))
if not (shutil.which("ffmpeg") and shutil.which("mkvmerge")): print("SKIP: needs ffmpeg and mkvmerge"); sys.exit(0)

lib = os.path.join(TMP, "media", "Show (2021)"); os.makedirs(lib); trash = os.path.join(TMP, "trash")
def moved_to_trash(conn, path, why, kind="regrab", sidecars=True):   # the real quarantine maps paths under /data; here the trash is a temp folder
    dest = os.path.join(trash, os.path.basename(path)); os.makedirs(trash, exist_ok=True); os.rename(path, dest); return dest, [os.path.basename(path)]
audit.quarantine = moved_to_trash; audit.plex_refresh = lambda p: "plex skipped"
srt = os.path.join(TMP, "s.srt"); open(srt, "w").write("1\n00:00:01,000 --> 00:00:03,000\nhello\n\n2\n00:00:04,000 --> 00:00:06,000\nworld\n")
mp4 = os.path.join(lib, "Show (2021) - S01E01 - Pilot [WEBDL-1080p].mkv")
r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=8", "-f", "lavfi", "-i", "sine=frequency=440:duration=8", "-i", srt,
                    "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "mov_text", "-metadata:s:a:0", "language=eng",
                    "-metadata:s:s:0", "language=eng", "-f", "mp4", mp4], capture_output=True, text=True)
check("test file: an MP4 with a .mkv name was made", r.returncode == 0 and open(mp4, "rb").read(12)[4:8] == b"ftyp", r.stderr[-200:])
conn = audit.db()
check("the file's first bytes say it is not Matroska, even with no format in the probe", not audit.is_matroska({"path": mp4, "probe": {"streams": []}}))
src = open(os.path.join(ROOT, "audit.py")).read(); check("the audit raises MP4_IN_MKV for a .mkv that is not Matroska", 'F("MP4_IN_MKV"' in src and "not is_matroska(it)" in src)

f = {"id": "f1", "path": mp4, "app": "disk", "fid": "1", "label": "Show S01E01", "check": "MP4_IN_MKV"}
ino0 = os.stat(mp4).st_ino; os.chmod(mp4, 0o640)
code, obj = audit.remux_to_mkv(conn, f, {}, "test")
ok, pr = audit.ffprobe(mp4) if os.path.exists(mp4) else (False, {})
kinds = {k: sum(1 for s in pr.get("streams", []) if s.get("codec_type") == k) for k in ("video", "audio", "subtitle")} if ok else {}
check("Rewrap the file: done, the file at the same path is now Matroska", code == 200 and open(mp4, "rb").read(4) == audit.MKV_MAGIC and "matroska" in str(pr.get("format", {}).get("format_name")), (code, obj))
check("every track came along: 1 video, 1 audio, the subtitle as a text track", kinds == {"video": 1, "audio": 1, "subtitle": 1}, kinds)
check("nothing was re-encoded (the video is still the same H.264 stream)", ok and pr["streams"][0].get("codec_name") == "h264")
check("the length is the same", ok and abs(float(pr["format"]["duration"]) - 8.0) < 1.0, pr.get("format", {}).get("duration"))
check("the original waits in the trash, and the new file keeps its permissions", os.path.exists(os.path.join(trash, os.path.basename(mp4))) and os.stat(mp4).st_ino != ino0 and (os.stat(mp4).st_mode & 0o777) == 0o640)
check("no temporary file is left beside it", not [n for n in os.listdir(lib) if ".tmp." in n], os.listdir(lib))
check("the action log names what happened", any(a[0] == "remuxmkv" and "original ->" in (a[1] or "") for a in conn.execute("SELECT kind, result FROM action")))
check("the note says it is now a real Matroska file and where the original went", "trash" in obj.get("note", ""), obj)

code, obj = audit.remux_to_mkv(conn, f, {}, "test")
check("pressing it again on a real Matroska file only clears the finding", code == 200 and obj.get("already_gone"), (code, obj))

bad = os.path.join(lib, "Show (2021) - S01E02 - Cut short.mkv")   # index first (faststart), then cut the media: the header still says 8 s, the rewrap comes out short
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", os.path.join(trash, os.path.basename(mp4)), "-map", "0:v", "-map", "0:a", "-c", "copy", "-movflags", "+faststart", "-f", "mp4", bad], check=True)
with open(bad, "r+b") as fh: fh.truncate(os.path.getsize(bad) // 3)
before = open(bad, "rb").read()
code, obj = audit.remux_to_mkv(conn, dict(f, path=bad, fid="2"), {}, "test")
check("a rewrap that does not match the original (shorter, or failed) is thrown away and the original stays exactly as it was", code == 500 and "original untouched" in obj.get("error", "") and open(bad, "rb").read() == before, (code, obj))
junk = os.path.join(lib, "Show (2021) - S01E03 - Junk.mkv"); open(junk, "wb").write(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 4000); j0 = open(junk, "rb").read()
code, obj = audit.remux_to_mkv(conn, dict(f, path=junk, fid="3"), {}, "test")
check("an unreadable file is refused before anything is written", code == 500 and open(junk, "rb").read() == j0, (code, obj))
check("and no temporary file is left behind", not [n for n in os.listdir(lib) if ".tmp." in n], os.listdir(lib))
check("the failure is in the action log", any(a[0] == "remuxmkv" and (a[1] or "").startswith("ERROR") for a in conn.execute("SELECT kind, result FROM action")))
code, obj = audit.remux_to_mkv(conn, dict(f, path=os.path.join(lib, "gone.mkv")), {}, "test"); check("a file that is gone is refused", code == 404)
code, obj = audit.remux_to_mkv(conn, dict(f, path=os.path.join(lib, "x.mp4")), {}, "test"); check("a file without a .mkv name is refused", code == 400)

# ---- 2026-12-16: every fix that builds a new copy (up to an hour) and swaps it in must check, right before the swap, that the file at the path is
#      still the one it started from. Sonarr or Radarr may import an upgrade under the same name meanwhile; the swap would put that new download
#      in the trash and the stale copy in its place. Each fix runs twice: once with an 'import' while its copy is made (refused, the new file stays),
#      once without (it still works - the check must not trip on its own).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synthlib import make as synth  # noqa: E402
import hashlib  # noqa: E402
def digest(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()
upgrade = synth(os.path.join(TMP, "upgrade.mkv"), seconds=6, alang="eng"); up_digest = digest(upgrade)
real_run = subprocess.run
def importing_while_copying(path):
    """subprocess.run as the fixes call it, except that right after the first command that writes a temporary copy, a new file is imported under the same name."""
    state = {"done": False}
    def run(cmd, *a, **k):
        r = real_run(cmd, *a, **k)
        if not state["done"] and isinstance(cmd, list) and cmd and cmd[0] in ("mkvmerge", "ffmpeg") and any(".tmp" in str(c) for c in cmd[1:]):
            shutil.copy(upgrade, path + ".incoming"); os.replace(path + ".incoming", path); state["done"] = True   # how an arr imports: a new file, then a rename over the old name
        return r
    return run
def race(name, path, press):
    trash_before = len(os.listdir(trash)) if os.path.isdir(trash) else 0; acts_before = conn.execute("SELECT COUNT(*) FROM action WHERE result LIKE 'REFUSED: the file changed%'").fetchone()[0]
    subprocess.run = importing_while_copying(path)
    try: code_, obj_ = press()
    finally: subprocess.run = real_run
    left = [n for n in os.listdir(os.path.dirname(path)) if ".tmp" in n]
    check(f"{name}: a new download arriving meanwhile stops the swap with a plain message", code_ == 409 and obj_.get("error") == audit.SWAP_CHANGED, (code_, obj_))
    check(f"{name}: the new download stays where it is, untouched; nothing went to the trash; no copy left behind",
          digest(path) == up_digest and (len(os.listdir(trash)) if os.path.isdir(trash) else 0) == trash_before and not left, (left, os.listdir(trash) if os.path.isdir(trash) else []))
    check(f"{name}: Actions says it was refused", conn.execute("SELECT COUNT(*) FROM action WHERE result LIKE 'REFUSED: the file changed%'").fetchone()[0] == acts_before + 1)
def finding(fid_, check_, path_, detail_="x"):
    conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,'sonarr',?,?,'medium','Show S01E01',?,?,0,0,NULL,0,1,0)",
                 (fid_, fid_, check_, path_, detail_)); conn.commit(); return audit.finding_row(conn, fid_)

src_mp4 = os.path.join(trash, os.path.basename(mp4))   # the MP4 from the first test, now in the trash
for i, tag in ((5, "race"), (6, "ok")):   # Rewrap the file
    p_ = os.path.join(lib, f"Show (2021) - S01E0{i} - Rewrap {tag}.mkv"); shutil.copy(src_mp4, p_); f_ = dict(f, path=p_, fid=str(i), id=f"rw{i}")
    if tag == "race": race("Rewrap the file", p_, lambda: audit.remux_to_mkv(conn, f_, {}, "test"))
    else: code, obj = audit.remux_to_mkv(conn, f_, {}, "test"); check("Rewrap the file: without an import meanwhile it still swaps", code == 200 and open(p_, "rb").read(4) == audit.MKV_MAGIC, (code, obj))
for tag in ("race", "ok"):   # Fix the audio delay: audio 3 s late, no picture cut there
    p_ = synth(os.path.join(lib, f"Show (2021) - S01E07 - Delay {tag}.mkv"), seconds=12, aoffset=3.0); finding(f"fs{tag}", "AUDIO_OFFSET", p_)
    if tag == "race": race("Fix the audio delay", p_, lambda: audit.ui_act(conn, {"id": "fsrace", "action": "fixsync"}, "test"))
    else: code, obj = audit.ui_act(conn, {"id": "fsok", "action": "fixsync"}, "test"); check("Fix the audio delay: without an import meanwhile it still swaps", code == 200, (code, obj))
real_rd = audit.real_duration; audit.real_duration = lambda p_, *a, **k: 30.0   # the streams 'end' at 30 s while the header says 100 s
for tag in ("race", "ok"):   # Fix the time bar
    p_ = synth(os.path.join(lib, f"Show (2021) - S01E08 - Header {tag}.mkv"), seconds=100); finding(f"fh{tag}", "BAD_DURATION_HEADER", p_)
    if tag == "race": race("Fix the time bar", p_, lambda: audit.ui_act(conn, {"id": "fhrace", "action": "fixheader"}, "test"))
    else: code, obj = audit.ui_act(conn, {"id": "fhok", "action": "fixheader"}, "test"); check("Fix the time bar: without an import meanwhile it still swaps", code == 200, (code, obj))
audit.real_duration = real_rd
for tag in ("race", "ok"):   # Set audio language on an MP4 (a lossless copy, not an edit in place)
    p_ = os.path.join(lib, f"Show (2021) - S01E09 - Label {tag}.mp4")
    real_run(["ffmpeg", "-v", "error", "-y", "-i", src_mp4, "-map", "0:v", "-map", "0:a", "-c", "copy", "-metadata:s:a:0", "language=und", p_], check=True); finding(f"ft{tag}", "UND_AUDIO_NO_SUBS", p_)
    if tag == "race": race("Set audio language (MP4)", p_, lambda: audit.ui_act(conn, {"id": "ftrace", "action": "fixtag", "lang": "jpn"}, "test"))
    else: code, obj = audit.ui_act(conn, {"id": "ftok", "action": "fixtag", "lang": "jpn"}, "test"); check("Set audio language (MP4): without an import meanwhile it still swaps", code == 200, (code, obj))
for tag in ("race", "ok"):   # Re-time the subtitles inside the file
    a_ = synth(os.path.join(TMP, f"sub-{tag}.mkv"), seconds=8); p_ = os.path.join(lib, f"Show (2021) - S01E10 - Subs {tag}.mkv")
    real_run(["mkvmerge", "-q", "-o", p_, a_, "--language", "0:eng", srt], check=True)
    st_idx = next(s_["index"] for s_ in audit.ffprobe(p_)[1]["streams"] if s_["codec_type"] == "subtitle")
    f_ = finding(f"ss{tag}", "SUBS_OUT_OF_SYNC", p_, f"embedded track {st_idx}: subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=embedded:{st_idx}")
    if tag == "race": race("Re-time the subtitles (built in)", p_, lambda: audit.subsync_fix(conn, f_, {}, "test", {}))
    else: code, obj = audit.subsync_fix(conn, f_, {}, "test", {}); check("Re-time the subtitles (built in): without an import meanwhile it still swaps", code == 200, (code, obj))
# Re-time a subtitle file next to the video: Bazarr writes a new one while it is being shifted
p_ = synth(os.path.join(lib, "Show (2021) - S01E11 - Side.mkv"), seconds=8); side = os.path.splitext(p_)[0] + ".en.srt"; shutil.copy(srt, side)
f_ = finding("sd1", "SUBS_OUT_OF_SYNC", p_, f"external 'x.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:{side}")
real_shift = audit.shift_subtitle_file; bazarr_text = "1\n00:00:01,000 --> 00:00:02,000\nfrom Bazarr\n"
def shift_then_bazarr(src_, seconds_, dst_): real_shift(src_, seconds_, dst_); open(side + ".new", "w").write(bazarr_text); os.replace(side + ".new", side)
audit.shift_subtitle_file = shift_then_bazarr
try: code, obj = audit.subsync_fix(conn, f_, {}, "test", {})
finally: audit.shift_subtitle_file = real_shift
check("Re-time a subtitle file: a new one written meanwhile is kept, the shifted copy thrown away", code == 409 and open(side).read() == bazarr_text and not os.path.exists(side + ".retimed.tmp"), (code, obj))
code, obj = audit.subsync_fix(conn, f_, {}, "test", {}); check("Re-time a subtitle file: without a change meanwhile it still swaps", code == 200 and open(side).read() != bazarr_text, (code, obj))
conn.close(); bad_n = results.count(False); print(f"\n{len(results) - bad_n} passed, {bad_n} failed"); sys.exit(1 if bad_n else 0)
