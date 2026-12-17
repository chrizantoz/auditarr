"""Detector regression tests on synthetic media. Generates tiny files with ffmpeg, each with one known defect,
runs audit.check() / audit.orphan_scan() on them and asserts the exact finding codes. No arr, Bazarr or Plex needed.
Run: python tests/synthetic_media.py   (needs ffmpeg + ffprobe; mkvtoolnix optional)   Exit code 1 on any failure."""
import json, os, shutil, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="auditarr-synth-")
os.environ.setdefault("CONFIG_DIR", os.path.join(TMP, "config")); os.environ.setdefault("REPORT_DIR", os.path.join(TMP, "reports"))
os.makedirs(os.environ["CONFIG_DIR"], exist_ok=True); os.makedirs(os.environ["REPORT_DIR"], exist_ok=True)
sys.path.insert(0, ROOT)
import audit  # noqa: E402

MEDIA = os.path.join(TMP, "data", "tv", "Alpha Show (2020)", "Season 01"); os.makedirs(MEDIA, exist_ok=True)
results = []
def check(name, cond, info=""): results.append((name, bool(cond), str(info)[:200])); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{info}]"))

from synthlib import have_encoder, make as _make   # noqa: E402
def make(name, **kw): return _make(os.path.join(MEDIA, name), **kw)

def item(path, expected=30, orig="eng", series_type="standard", title="Alpha Show", ep_titles=("Beta Gamma Delta",), disk_size=None, kind="series", app="sonarr"):
    ok, pr = audit.ffprobe(path); st = os.stat(path)
    return dict(app=app, kind=kind, fid=1, parent_id=1, label=f"{title} S01E01", path=path, size=st.st_size, orig=orig, intent=audit.intent_from_tags([]), title=title, season=1,
                ep_titles=list(ep_titles), quality={}, mi={}, expected=expected, expected_lo=expected, date_added=None, ep_ids=[1], n_eps=1, series_type=series_type, edge=False,
                slug="alpha-show", monitored=True, probe=pr, probe_ok=ok, disk_size=disk_size if disk_size is not None else st.st_size, mtime=st.st_mtime)

def codes(it): return {c for c, _, _ in audit.check(it, set(), set())}
def sev(it, code): return next((s for c, s, _ in audit.check(it, set(), set()) if c == code), None)

# ---- cases ----
ok_path = make("alpha.show.s01e01.ok.mkv")
check("clean file -> no findings", codes(item(ok_path)) == set(), codes(item(ok_path)))

p = make("alpha.show.s01e01.noaudio.mkv", audio=False)
check("no audio stream -> NO_AUDIO critical", sev(item(p), "NO_AUDIO") == "critical", codes(item(p)))

p = make("alpha.show.s01e01.french.mkv", alang="fre")
check("French-only audio on an English show -> WRONG_LANGUAGE high", sev(item(p), "WRONG_LANGUAGE") == "high", codes(item(p)))

p = make("alpha.show.s01e01.icelandic.mkv", alang="isl")
c = codes(item(p)); check("Icelandic-tagged audio (nobody dubs into it) -> WRONG_LANGUAGE low (mis-tag)", sev(item(p), "WRONG_LANGUAGE") == "low", c)

p = make("alpha.show.s01e01.und.mkv", alang=None)
check("untagged audio, no subs -> UND_AUDIO_NO_SUBS low", sev(item(p), "UND_AUDIO_NO_SUBS") == "low", codes(item(p)))

p = make("alpha.show.s01e01.jpn.mkv", alang="jpn")
it = item(p, orig="jpn", series_type="anime"); check("anime, Japanese audio, no subs, Bazarr not hunting -> NO_SUBS high (not DUB_ONLY)", sev(it, "NO_SUBS") == "high" and "DUB_ONLY" not in codes(it), codes(it))

p = make("alpha.show.s01e01.dub.mkv", alang="eng")
it = item(p, orig="jpn", series_type="anime"); check("anime with only an English track -> DUB_ONLY medium", sev(it, "DUB_ONLY") == "medium", codes(it))

p = make("alpha.show.s01e01.sample.mkv", seconds=20)
it = item(p, expected=1500); check("20 s file where 25 min expected -> SAMPLE_FILE high", sev(it, "SAMPLE_FILE") == "high", codes(it))

p = make("alpha.show.s01e01.short.mkv", seconds=200)
it = item(p, expected=1500, disk_size=int(300e6)); check("200 s of a 25 min episode (big file) -> RUNTIME_SHORT high", sev(it, "RUNTIME_SHORT") == "high", codes(it))

p = make("alpha.show.s01e01.long.mkv", seconds=620)
it = item(p, expected=60, disk_size=int(300e6)); check("10 min file where 1 min expected -> RUNTIME_LONG medium", sev(it, "RUNTIME_LONG") == "medium", codes(it))
it["edge"] = True; check("same on a season premiere/finale -> RUNTIME_LONG low", sev(it, "RUNTIME_LONG") == "low", codes(it))

p = make("alpha.show.s01e01.title.mkv", title="Completely Unrelated Episode Name")
check("embedded title from another episode -> TITLE_MISMATCH low", sev(item(p), "TITLE_MISMATCH") == "low", codes(item(p)))
p = make("alpha.show.s01e01.goodtitle.mkv", title="Alpha Show - Beta Gamma Delta")
check("embedded title that matches -> no TITLE_MISMATCH", "TITLE_MISMATCH" not in codes(item(p)), codes(item(p)))

p = make("alpha.show.s01e01.hi10p.mkv", vopts=["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le"])
check("10-bit H.264 -> HI10P medium", sev(item(p), "HI10P") == "medium", codes(item(p)))

p = make("alpha.show.s01e01.offset.mkv", aoffset=3.0)
c = codes(item(p)); check("audio starting 3 s late -> AUDIO_OFFSET low", sev(item(p), "AUDIO_OFFSET") == "low", c)

if have_encoder("libsvtav1") or have_encoder("libaom-av1"):
    enc = "libsvtav1" if have_encoder("libsvtav1") else "libaom-av1"
    p = make("alpha.show.s01e01.av1.mkv", seconds=5, vopts=["-c:v", enc, "-pix_fmt", "yuv420p"] + (["-cpu-used", "8"] if enc == "libaom-av1" else ["-preset", "12"]))
    check("AV1 video -> AV1 low", sev(item(p), "AV1") == "low", codes(item(p)))
else: print("SKIP AV1 (no AV1 encoder in this ffmpeg)")

p = make("alpha.show.s01e01.truehd.mkv", seconds=5, aopts=["-c:a", "truehd", "-strict", "-2"]) if have_encoder("truehd") else None
if p: check("TrueHD-only audio -> TRUEHD_ONLY low", sev(item(p), "TRUEHD_ONLY") == "low", codes(item(p)))
else: print("SKIP TRUEHD_ONLY (no truehd encoder)")

# device profiles (F4): compatibility notes follow the players you own
p = make("alpha.show.s01e01.hi10p2.mkv", vopts=["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le"])
os.environ["DEVICES"] = "desktop"; check("players that can play 10-bit -> no HI10P note", "HI10P" not in codes(item(p)), codes(item(p)))
os.environ["DEVICES"] = "ps5,lg-tv"; r = audit.check(item(p), set(), set()); d = next((x[2] for x in r if x[0] == "HI10P"), "")
check("players that cannot -> HI10P note names them", "affects: PlayStation 5, LG TV (webOS app)" in d, d)
check("...and the sentence says so in plain words", "your PlayStation 5, LG TV (webOS app) cannot play it directly" in audit.plain_sentence("HI10P", "low", "x", d, "sonarr"), audit.plain_sentence("HI10P", "low", "x", d, "sonarr"))
os.environ.pop("DEVICES", None)

# a stale arr record: the path is gone
it = item(ok_path); it["path"] = os.path.join(MEDIA, "gone.mkv"); it["missing"] = True
check("arr lists a file that is not on disk -> MISSING_FILE high + rescan", sev(it, "MISSING_FILE") == "high" and it.get("needs_rescan"), codes(it))

# arr says there are no audio streams and ffprobe could not run (mediaInfo path)
it = item(ok_path); it["probe"] = None; it["probe_ok"] = False; it["mi"] = {"audioStreamCount": 0, "audioLanguages": ""}
check("arr mediaInfo with 0 audio streams -> NO_AUDIO critical", sev(it, "NO_AUDIO") == "critical", codes(it))

# audit-ignore tag silences everything
it = item(make("alpha.show.s01e01.ignored.mkv", audio=False)); it["intent"] = audit.intent_from_tags(["audit-ignore"])
check("audit-ignore tag -> no findings at all", codes(it) == set(), codes(it))

# ---- orphan / duplicate scan on a folder ----
managed = ok_path; twin = os.path.join(MEDIA, "Alpha.Show.S01E01.other-group.mkv"); shutil.copy(managed, twin)
orphan = os.path.join(MEDIA, "Some.Random.Movie.2019.mkv"); shutil.copy(managed, orphan)
items = [item(managed)]
found = {(code, os.path.basename(path)): sev_ for code, sev_, path, _ in audit.orphan_scan(items, {"sonarr": [os.path.dirname(os.path.dirname(MEDIA))]})}
check("second file for the same episode -> DUPLICATE_VIDEO", any(k == ("DUPLICATE_VIDEO", os.path.basename(twin)) for k in found), found)
check("unknown video in the root -> ORPHAN_FILE", any(k == ("ORPHAN_FILE", os.path.basename(orphan)) for k in found), found)
check("the managed file itself is not an orphan", not any(k[1] == os.path.basename(managed) for k in found), found)
check("tiny files are low severity", all(v == "low" for v in found.values()), found)

# ---- read-only mode: every write path refuses and is counted ----
audit.READ_ONLY = True; audit.WRITE_LEDGER.clear(); refused = 0
for fn in (lambda: audit.guard_write("test"), lambda: audit.quarantine(None, ok_path, "test"), lambda: audit.restore_file(ok_path, ok_path + ".x"),
           lambda: audit.api("http://127.0.0.1:1", "k", "command", "POST", {"name": "x"}), lambda: audit.bazarr_call("system/settings", {"a": 1})):
    try: fn()
    except audit.ReadOnly: refused += 1
    except Exception as e: print("  (unexpected non-ReadOnly error:", repr(e)[:80], ")")
check("READ_ONLY refuses trash moves, restores, arr POSTs and Bazarr POSTs", refused == 5 and len(audit.WRITE_LEDGER) == 5, (refused, len(audit.WRITE_LEDGER)))
try: audit.api("http://127.0.0.1:1", "k", "series")   # a GET must still try (and fail to connect, which is fine here)
except audit.ReadOnly: check("READ_ONLY still allows GET", False, "GET refused")
except Exception: check("READ_ONLY still allows GET", True)
audit.READ_ONLY = False

# ---- default tracks (2026-12-16): the probe must read each track's flags. It asked for them the wrong way, every track looked flagless,
#      and the night rewrote thousands of files whose defaults were already right - including files a download client was still seeding.
pr0 = audit.ffprobe(ok_path)[1]
check("the probe reads every track's flags (default, forced, cover picture)", bool(pr0.get("streams")) and all(isinstance(s.get("disposition"), dict) and {"default", "forced", "attached_pic"} <= set(s["disposition"]) for s in pr0["streams"]),
      [s.get("disposition") for s in pr0.get("streams", [])])
if shutil.which("mkvmerge") and shutil.which("mkvpropedit"):
    import hashlib, subprocess
    def digest(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()
    srt = os.path.join(TMP, "talk.srt"); open(srt, "w").write("".join(f"{i}\n00:00:{2 * i:02d},000 --> 00:00:{2 * i + 1:02d},500\nyou know what I think about that, and it's right there\n\n" for i in range(1, 12)))
    def two_audio(name, sub_lang="eng"):   # an English show: English + French audio and one text subtitle track
        a_ = _make(os.path.join(TMP, name + ".a.mkv"), alang="eng"); b_ = _make(os.path.join(TMP, name + ".b.mkv"), alang="fre"); out = os.path.join(MEDIA, name)
        subprocess.run(["mkvmerge", "-q", "-o", out, a_, "-D", b_, "--language", f"0:{sub_lang}", srt], check=True, capture_output=True); os.remove(a_); os.remove(b_); return out
    def set_flags(p, a1, a2, s1): subprocess.run(["mkvpropedit", "-q", p, "--edit", "track:a1", "--set", f"flag-default={a1}", "--edit", "track:a2", "--set", f"flag-default={a2}", "--edit", "track:s1", "--set", f"flag-default={s1}"], check=True, capture_output=True)
    def flags(p): return [(s["codec_type"][0], s["disposition"]["default"]) for s in audit.ffprobe(p)[1]["streams"] if s["codec_type"] in ("audio", "subtitle")]
    conn = audit.db(); audit.SETTINGS.update(TRACK_PREFS="on", SUBTAG="on")
    def note_of(p): return (conn.execute("SELECT note FROM trackprefs WHERE path=?", (p,)).fetchone() or [None])[0]

    right = two_audio("alpha.show.s01e01.defaults-right.mkv"); set_flags(right, 1, 0, 1); d0 = digest(right); it = item(right)
    check("default tracks already right: nothing is planned", audit.plan_defaults(it) is None, audit.plan_defaults(it))
    audit.do_track_prefs(conn, [it]); check("default tracks already right: the night writes nothing", digest(right) == d0 and note_of(right) == "ok", note_of(right))
    wrong = two_audio("alpha.show.s01e01.defaults-wrong.mkv"); set_flags(wrong, 0, 1, 0); it = item(wrong)
    check("French marked default on an English show: the plan says English", (audit.plan_defaults(it) or (None, None))[:2] == (1, 1), audit.plan_defaults(it))
    audit.do_track_prefs(conn, [it]); check("...and the night sets it", flags(wrong) == [("a", 1), ("a", 0), ("s", 1)], flags(wrong))
    blind = two_audio("alpha.show.s01e01.defaults-unknown.mkv"); set_flags(blind, 0, 1, 0); it = item(blind); d0 = digest(blind)
    for s in it["probe"]["streams"]: s.pop("disposition", None)   # a probe from before the flags were read
    check("flags unknown (an old probe): nothing is planned", audit.plan_defaults(it) is None, audit.plan_defaults(it))
    audit.do_track_prefs(conn, [it]); check("flags unknown: no write, and the file is not marked done (decided once the probe is fresh)", digest(blind) == d0 and note_of(blind) is None, note_of(blind))

    # a file the download client is still seeding (Sonarr and Radarr import torrents as hard links: one file, two names)
    seed_dir = os.path.join(TMP, "downloads"); os.makedirs(seed_dir, exist_ok=True)
    lib = two_audio("alpha.show.s01e01.seeding.mkv"); set_flags(lib, 0, 1, 0); torrent = os.path.join(seed_dir, "Alpha.Show.S01E01.mkv"); os.link(lib, torrent)
    t0, m0 = digest(torrent), os.stat(lib).st_mtime; it = item(lib)
    check("a hard-linked file counts as shared with a download", audit.shared_with_download(lib) and not audit.shared_with_download(right))
    audit.do_track_prefs(conn, [it])
    check("seeding: the night leaves the file alone and says why", digest(torrent) == t0 and os.stat(lib).st_mtime == m0 and (note_of(lib) or "").startswith("skipped: shared with a download that is still seeding"), note_of(lib))
    audit.do_track_prefs(conn, [it]); check("seeding: the next night does not try again", digest(torrent) == t0 and (note_of(lib) or "").startswith("skipped: shared"))
    check("seeding: the writer itself refuses too (last line of defence)", audit.apply_defaults(lib, 1, 1, 2, 1) == (False, audit.SHARED_NOTE) and digest(torrent) == t0)
    os.remove(torrent); audit.do_track_prefs(conn, [it])
    check("seeding over (one name left): the next night sets the defaults, though the file's time never changed", flags(lib) == [("a", 1), ("a", 0), ("s", 1)] and not (note_of(lib) or "").startswith("skipped"), (flags(lib), note_of(lib)))

    und = two_audio("alpha.show.s01e01.subs-unlabelled.mkv", sub_lang="und"); torrent2 = os.path.join(seed_dir, "Alpha.Show.S01E01.subs.mkv"); os.link(und, torrent2); t2 = digest(torrent2)
    it = item(und); it["und_subs"] = 1; found = {(it["app"], it["fid"]): {"NO_SUBS"}}
    check("seeding: subtitle labelling refuses in the writer", audit.tag_subs(und) == ([], audit.SHARED_NOTE) and digest(torrent2) == t2)
    n_ = audit.do_subtag(conn, [it], found); seen_ = (conn.execute("SELECT result FROM subtag_seen WHERE path=?", (und,)).fetchone() or [""])[0]
    check("seeding: the night does not label the subtitles and remembers why", n_ == 0 and digest(torrent2) == t2 and seen_.startswith("skipped: shared"), (n_, seen_))
    lang_of = lambda p: [(s.get("tags") or {}).get("language") for s in audit.ffprobe(p)[1]["streams"] if s["codec_type"] == "subtitle"]
    os.remove(torrent2); n_ = audit.do_subtag(conn, [it], found)
    check("seeding over: the next night labels them (the test bites: English is heard)", n_ == 1 and lang_of(und) == ["eng"], (n_, lang_of(und)))

    # the buttons: a plain refusal, nothing changed
    fx = two_audio("alpha.show.s01e01.audio-unlabelled.mkv"); subprocess.run(["mkvpropedit", "-q", fx, "--edit", "track:a1", "--set", "language=und", "--edit", "track:a2", "--set", "language=und"], check=True, capture_output=True)
    torrent3 = os.path.join(seed_dir, "Alpha.Show.S01E01.audio.mkv"); os.link(fx, torrent3); t3 = digest(torrent3)
    conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES('seed1','sonarr',1,'UND_AUDIO_NO_SUBS','low','Alpha Show S01E01',?,'audio language untagged',0,0,NULL,0,1,0)", (fx,)); conn.commit()
    for act in ("fixtag", "subtag", "langdetect"):
        code_, obj_ = audit.ui_act(conn, {"id": "seed1", "action": act, "lang": "jpn"}, "test")
        check(f"seeding: the '{act}' button is refused in plain words, nothing changed", code_ == 409 and obj_.get("error") == audit.SHARED_REFUSAL and "download" in obj_["error"] and digest(torrent3) == t3, (code_, obj_))
    os.remove(torrent3); code_, obj_ = audit.ui_act(conn, {"id": "seed1", "action": "fixtag", "lang": "jpn"}, "test")
    check("seeding over: Set audio language works again", code_ == 200 and [(s.get("tags") or {}).get("language") for s in audit.ffprobe(fx)[1]["streams"] if s["codec_type"] == "audio"] == ["jpn", "jpn"], (code_, obj_))
    conn.close()
else: print("SKIP default tracks / seeding (no mkvtoolnix)")

# ---- #104 (2026-12-16): a forced flag on a whole dialogue track. Release groups set it wrongly; the name, then the line count decide.
check("is_signs: a track named 'Signs & Songs' is signs, whatever its flags", audit.is_signs({"tags": {"title": "Signs & Songs"}, "disposition": {"forced": 0}}))
check("is_signs: forced flag + 'English (SDH)' name is dialogue", not audit.is_signs({"codec_name": "subrip", "tags": {"title": "English (SDH)"}, "disposition": {"forced": 1}}))
check("is_signs: forced flag, 1059 lines in 69 min is dialogue", not audit.is_signs({"codec_name": "subrip", "tags": {"NUMBER_OF_FRAMES": "1059", "DURATION": "01:09:00.177000000"}, "disposition": {"forced": 1}}))
check("is_signs: forced flag, 41 lines in 49 min is signs", audit.is_signs({"codec_name": "subrip", "tags": {"NUMBER_OF_FRAMES": "41", "DURATION": "00:49:19.998000000"}, "disposition": {"forced": 1}}))
check("is_signs: forced flag and no line count is still signs", audit.is_signs({"codec_name": "subrip", "tags": {}, "disposition": {"forced": 1}}))
check("is_signs: an image track (PGS) keeps its forced flag however many frames", audit.is_signs({"codec_name": "hdmv_pgs_subtitle", "tags": {"NUMBER_OF_FRAMES": "2000", "DURATION": "01:00:00.000"}, "disposition": {"forced": 1}}))
if shutil.which("mkvmerge"):
    import subprocess as _sp
    def _ts(t): return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(t * 1000 % 1000):03d}"
    def _srt(name, lines, span):
        f = os.path.join(TMP, name); step = span / lines
        open(f, "w").write("".join(f"{i + 1}\n{_ts(i * step)} --> {_ts(i * step + 1)}\nline {i} of what they say\n\n" for i in range(lines))); return f
    kor = _make(os.path.join(TMP, "kor-base.mkv"), alang="kor", seconds=360)   # 6 minutes: line counts only count from 5 minutes on
    dense, sparse = _srt("dense.srt", 120, 350), _srt("sparse.srt", 6, 350)   # about 20 lines a minute (dialogue) / 1 a minute (signs)
    def with_sub(name, srt_, title=None, forced=True):
        out = os.path.join(MEDIA, name)
        _sp.run(["mkvmerge", "-q", "-o", out, kor, "--language", "0:eng"] + (["--track-name", f"0:{title}"] if title else []) + ["--forced-display-flag", f"0:{'yes' if forced else 'no'}", srt_], check=True, capture_output=True)
        return out
    sdh = with_sub("alpha.show.s01e01.sdh-forced.mkv", dense, "English (SDH)")
    tags0 = next((s_.get("tags") or {} for s_ in audit.ffprobe(sdh)[1]["streams"] if s_["codec_type"] == "subtitle"), {})
    check("the probe keeps each subtitle track's line count and length", tags0.get("NUMBER_OF_FRAMES") == "120" and bool(tags0.get("DURATION")), tags0)
    for what, path_, signs_only in (("forced flag + 'English (SDH)' name", sdh, False),
                                    ("forced flag, no name, dialogue-dense", with_sub("alpha.show.s01e01.dense-forced.mkv", dense), False),
                                    ("forced flag, no name, sparse", with_sub("alpha.show.s01e01.sparse-forced.mkv", sparse), True),
                                    ("named 'Signs & Songs', dense, flag set", with_sub("alpha.show.s01e01.signs.mkv", dense, "Signs & Songs"), True),
                                    ("named 'English (Forced)', no flag", with_sub("alpha.show.s01e01.forced-name.mkv", sparse, "English (Forced)", forced=False), True)):
        c_ = codes(item(path_, orig="kor"))
        check(f"Korean audio, {what} -> {'NO_SUBS (signs only)' if signs_only else 'counts as English subtitles'}", ("NO_SUBS" in c_) == signs_only, c_)
failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed  ({TMP})")
json.dump([dict(name=n, ok=o, info=i) for n, o, i in results], open(os.path.join(TMP, "synthetic.json"), "w"), indent=1)
shutil.rmtree(TMP, ignore_errors=True) if not failed else None
sys.exit(1 if failed else 0)
