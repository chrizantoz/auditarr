"""The answer must not depend on the order the disk lists a folder. ext4, btrfs and XFS hand back the same folder in different orders, so anything
that takes "the first file that fits" is right on one machine and wrong on the next (the sister app Dedupearr had exactly that bug on 2026-11-22).
This builds one small fake library and trash, asks every part of audit.py that lists folders for its answer with each folder listed A to Z,
then Z to A (two child processes), and compares: unmanaged and duplicate files, which subtitle file is "the" subtitle of a video, the subtitle
languages next to a video, which videos had a subtitle change lately, and the Trash list with its totals.
No ffmpeg, no network, a temp folder only. Run: python tests/scan_order.py   Exit 1 on failure."""
import os, sys, json, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 2:   # child: build nothing, read the tree at argv[2] with folders listed in the order argv[1], print the answers as JSON
    rev = sys.argv[1] == "za"; TMP = sys.argv[2]; real_scandir, real_listdir = os.scandir, os.listdir
    class Listed:   # what os.scandir hands back, in a chosen order (os.walk lists through os.scandir)
        def __init__(self, p): self.items = sorted(real_scandir(p), key=lambda e: e.name, reverse=rev); self._it = iter(self.items)
        def __iter__(self): return self._it   # one iterator for both: Python 3.12's os.walk calls next() on it directly, so a fresh iter() per call loops forever
        def __next__(self): return next(self._it)
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def close(self): pass
    os.scandir = lambda p=".": Listed(p)
    os.listdir = lambda p=".": sorted(real_listdir(p), reverse=rev)
    os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), REPORT_DIR=os.path.join(TMP, "config"), TRASH_DIR=os.path.join(TMP, "trash"), PREFERRED_SUBS="eng")
    sys.path.insert(0, os.path.dirname(HERE))
    import audit
    audit.progress = lambda *a, **k: None; audit.log = lambda *a, **k: None
    TV, MOV = os.path.join(TMP, "tv"), os.path.join(TMP, "movies"); rel = lambda p: str(p).replace(TMP, "")
    managed = [os.path.join(TV, "Alpha Show", "Season 01", f"Alpha.Show.S01E0{n}.mkv") for n in (1, 2, 3)] + [os.path.join(MOV, "Beta Movie (2021)", "Beta.Movie.2021.mkv")]
    items = [dict(path=p) for p in managed] + [dict(path=os.path.join(TV, "Alpha Show", "Season 01", "Alpha.Show.S01E04.mkv"), missing=True)]
    out = {"unmanaged files": [[c, s, rel(f), rel(d)] for c, s, f, d in audit.orphan_scan(items, {"sonarr": [TV], "radarr": [MOV]})]}
    for p in managed:
        src = audit.find_subtitle_source(p, {"streams": []})
        out["the subtitle of " + rel(p)] = [src[0], rel(src[1]), src[2]] if src else None
        out["subtitle languages next to " + rel(p)] = sorted(audit.external_subs(p))
    out["videos with a subtitle changed lately"] = sorted(rel(p) for p in audit.recent_subtitle_paths(managed, 7))
    out["trash list"] = [[t["kind"], t["day"], t["name"], rel(t["dest"]), t["size"], t["why"]] for t in audit.trash_list()]
    out["trash totals"] = list(audit.trash_stats())
    sys.stderr.write("ANSWERS " + json.dumps(out) + "\n"); os._exit(0)

def build(tmp):
    """One library where order could matter: several subtitle files that fit one video equally well, two stray copies of one episode,
    names that differ only in upper and lower case, the same file name in two trash folders, a replacement for a file that is gone."""
    import datetime, time
    def f(*parts, size=0, age_days=0):
        p = os.path.join(tmp, *parts); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as h: h.truncate(size)   # sparse: a size without the bytes
        if age_days: t = time.time() - age_days * 86400; os.utime(p, (t, t))
        return p
    s1 = ("tv", "Alpha Show", "Season 01"); big = 60_000_000
    for n in (1, 2, 3): f(*s1, f"Alpha.Show.S01E0{n}.mkv", size=big)
    for name in ("Alpha.Show.S01E01.en.srt", "Alpha.Show.S01E01.eng.srt", "Alpha.Show.S01E01.EN.ass", "Alpha.Show.S01E01.srt", "Alpha.Show.S01E01.fr.srt", "Alpha.Show.S01E01.en.forced.srt"): f(*s1, name, size=10, age_days=30)
    for name in ("Alpha.Show.S01E02.eng.hi.srt", "Alpha.Show.S01E02.eng.sdh.srt", "Alpha.Show.S01E02.und.vtt"): f(*s1, name, size=10, age_days=30)
    f(*s1, "Alpha.Show.S01E03.en.srt", size=10, age_days=30); f(*s1, "Alpha.Show.S01E03.EN.SRT", size=10, age_days=1)   # same name but for its case: one old, one changed yesterday
    for name in ("Alpha.Show.S01E01.other-group.mkv", "Alpha.Show.S01E01.third-group.mkv", "alpha.show.s01e02.REPACK.mkv", "Alpha.Show.S01E04.new.mkv", "Alpha.Show.S01E09.sample.mkv"): f(*s1, name, size=big)
    f(*s1, "Alpha.Show.S01E01-trailer.mkv", size=big); f(*s1, ".hidden.mkv", size=big); f("tv", "Alpha Show", "Extras", "Making.Of.mkv", size=big); f("tv", "Alpha Show", ".partial", "x.mkv", size=big)
    for name in ("Random.Home.Video.mkv", "random.home.video.MKV", "Tiny.Clip.mp4"): f("tv", name, size=big if "Tiny" not in name else 1000)
    for d in ("Zeta Show", "Eta Show", "Theta Show"): f("tv", d, "Season 02", "Episode.S02E01.mkv", size=big)   # the same file name in three folders
    f("movies", "Beta Movie (2021)", "Beta.Movie.2021.mkv", size=big)
    for name in ("Beta.Movie.2021.en.srt", "Beta.Movie.2021.eng.ass", "Beta.Movie.2021.extended.cut.mkv"): f("movies", "Beta Movie (2021)", name, size=big if name.endswith("mkv") else 10, age_days=3)
    f("movies", "Gamma Movie (2019)", "Gamma.Movie.2019.mkv", size=big); f("movies", "Gamma Movie (2019)", "Gamma.Movie.2019.mkv.part.mkv", size=10)
    day = (datetime.date.today() - datetime.timedelta(days=1)).isoformat(); log = []
    for kind, folder in (("dedupe", "Zeta Show"), ("dedupe", "Eta Show"), ("regrab", "Zeta Show"), ("regrab", "Theta Show")):
        for name in ("Episode.S02E01.mkv", "poster.jpg"):   # the same name, the same day, different folders
            p = f("trash", kind, day, "tv", folder, name, size=1234 if name.endswith("mkv") else 7); log.append(f"{day}T03:00:00\tui test\t/data/tv/{folder}/{name}\t->\t{p}")
    f("trash", "2026-01-02", "tv", "Old Show", "Old.S01E01.mkv", size=99)   # a trash folder from before kinds existed
    with open(os.path.join(tmp, "trash", "LOG.txt"), "w") as h: h.write("\n".join(log) + "\n")
    os.makedirs(os.path.join(tmp, "config"), exist_ok=True)
def run(order, tmp):
    r = subprocess.run([sys.executable, os.path.abspath(__file__), order, tmp], capture_output=True, text=True, timeout=300)
    line = [x for x in r.stderr.splitlines() if x.startswith("ANSWERS ")]
    if not line: print(r.stdout[-1500:], r.stderr[-1500:]); sys.exit(1)
    return json.loads(line[-1][8:])
if __name__ == "__main__":
    import tempfile, shutil
    tmp = tempfile.mkdtemp(prefix="auditarr-order-")
    try:
        build(tmp); az, za = run("az", tmp), run("za", tmp)
    finally: shutil.rmtree(tmp, ignore_errors=True)
    as_set = {"unmanaged files"}   # a list every entry of which is its own finding (stored by path): compared as a set, the order they were met in means nothing
    norm = lambda k, v: sorted(v) if k in as_set else v
    bad = [k for k in sorted(set(az) | set(za)) if norm(k, az.get(k)) != norm(k, za.get(k))]
    for k in bad: print(f"FAIL {k}\n   A to Z: {json.dumps(az.get(k))[:600]}\n   Z to A: {json.dumps(za.get(k))[:600]}")
    found = len(az["unmanaged files"]), sum(1 for k in az if k.startswith("the subtitle of ") and az[k]), len(az["trash list"])
    if min(found) == 0: print(f"FAIL the fake library produced nothing to compare: {found}"); bad.append("empty")
    print(f"{len(az) - len([b for b in bad if b != 'empty'])} answers the same in both orders, {len(bad)} not ({found[0]} unmanaged files, {found[1]} subtitle choices, {found[2]} trash rows compared)"); sys.exit(1 if bad else 0)
