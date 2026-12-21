"""The staged update's new-kind rule, and the kinds a release declares it adds on purpose (#108); the files behind a new kind (#58).

docs/auditarr-deploy.sh holds a release when a kind of finding production never had appears 5 or more times. That caught a real false positive
(#104), but it also held back every release that adds a kind on purpose. Now a build may name the kinds it adds in the NEW_KINDS file; CI bakes
the list into the image as the label io.github.chrizantoz.new-kinds, and the gate lets exactly those kinds through, for that image only, still
naming them with their counts and a few files. Every other new kind still holds the release, and so does any image without the label.

This runs the script's own stage() against a fake docker (images, tags and labels in a JSON file; the staging container "runs" and writes its
self-test) and a fake curl (production's and staging's /api/state), so the label really is read back the way the script reads it.
Run: python tests/deploy_gate.py   (DEPLOY_SCRIPT=path tests another copy of the script)
"""
import atexit, json, os, re, shutil, stat, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SCRIPT = open(os.environ.get("DEPLOY_SCRIPT") or os.path.join(ROOT, "docs", "auditarr-deploy.sh")).read()
KEY = "io.github.chrizantoz.new-kinds"
REPO = "ghcr.io/chrizantoz/auditarr"
TMP = tempfile.mkdtemp(prefix="deploy-gate-"); atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # every fake host lives in here and goes with the test
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += 0 if ok else 1


m = re.search(r"^stage\(\)\{.*?^\}\n", SCRIPT, re.S | re.M)
check(bool(m), "the script defines stage()")
if not m:
    sys.exit(1)

# A fake docker. world.json: tags {name: id}, labels {id: labels or null}, prod = the image id production runs, move = a tag move that happens
# while the staging container runs (someone else pulled a newer :latest). `docker run --name media-audit-staging` records the id it started
# and writes the staged run's self-test into the mounted /config; the UI bot and the long-open page bot report a pass.
FAKE_DOCKER = """#!%s
import json, os, sys
D = os.environ["D"]; a = sys.argv[1:]; W = json.load(open(os.path.join(D, "world.json")))
open(os.path.join(D, "docker.log"), "a").write(" ".join(a) + "\\n")
resolve = lambda r: W["tags"].get(r, r)
def mount(target):
    for i, x in enumerate(a[:-1]):
        if x == "-v" and a[i + 1].split(":")[1] == target: return a[i + 1].split(":")[0]
def put(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True); json.dump(obj, open(path, "w"))
if a[0] == "run":
    name = a[a.index("--name") + 1] if "--name" in a else ""
    if name == "media-audit-staging":
        W["staging"] = resolve(a[-1]); W["tags"].update(W.get("move") or {})
        put(mount("/config") + "/reports/selftest.json", {"passed": 12, "total": 12, "failed": []})
    elif name == "auditarr-soak": put(mount("/out") + "/soak.json", {"passed": 3, "total": 3})
    elif "--rm" in a: put(mount("/out") + "/uibot.json", {"passed": 40, "total": 40})
    json.dump(W, open(os.path.join(D, "world.json"), "w")); sys.exit(0)
if a[0] == "image" and a[1] == "inspect":
    rid = resolve(a[2])
    if rid not in W["labels"]: sys.exit(1)
    fmt = a[a.index("--format") + 1] if "--format" in a else ""
    if ".Config.Labels" in fmt: print(json.dumps(W["labels"][rid]))
    elif ".Id" in fmt: print(rid)
    sys.exit(0)
if a[0] == "inspect":
    fmt = a[a.index("--format") + 1] if "--format" in a else ""
    if a[1] == "media-audit-staging": print(W.get("staging", "")); sys.exit(0)
    if a[1] == "media-audit": print(W["prod"]); sys.exit(0)
    print(resolve(a[1])); sys.exit(0)
sys.exit(0)
""" % sys.executable

FAKE_CURL = """#!%s
import os, sys
D = os.environ["D"]
url = next((x for x in sys.argv[1:] if x.startswith("http")), "")
for key, f in ((":3091/api/state", "prod.json"), (":3093/api/state", "stag.json"), (":3093/health", "health.json")):
    if url.endswith(key): sys.stdout.write(open(os.path.join(D, f)).read())
""" % sys.executable


def rows(check_, n, sev="medium"):
    return [{"check": check_, "severity": sev, "title": f"Show {i}", "path": f"/data/media/tv/Show/{check_.lower()}-{i}.mkv"} for i in range(n)]


BASE = rows("DUB_ONLY", 60) + rows("WRONG_LANGUAGE", 40)
CHANGED = time.mktime((2026, 1, 2, 12, 0, 0, 0, 0, -1))   # one of the new-kind files exists on the (fake) media share, last changed that day


LAST = {}
def stage(new=(), prod_rows=None, labels=None, image="sha256:new", move=None, prod_labels=None, media_mount=True):
    """Stage `image` once. new = extra staged findings; labels = the staged image's labels (None = no labels at all); media_mount=False: a
    common_args() without the media share (the staging copy must then refuse to start)."""
    d = tempfile.mkdtemp(dir=TMP); LAST["dir"] = d
    for name, body in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        p = os.path.join(d, name); open(p, "w").write(body); os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    os.makedirs(os.path.join(d, "app", "data")); open(os.path.join(d, "app", "data", "state.db"), "w").close()
    f = os.path.join(d, "media", "media", "tv", "Show", "no_subs-0.mkv"); os.makedirs(os.path.dirname(f)); open(f, "w").close(); os.utime(f, (CHANGED, CHANGED))
    world = {"tags": {REPO + ":latest": "sha256:new", "uibot:test": "sha256:bot"}, "prod": "sha256:old",
             "labels": {"sha256:new": labels, "sha256:newer": {KEY: "NO_SUBS HARDSUB"}, "sha256:old": prod_labels, "sha256:bot": None}, "move": move}
    json.dump(world, open(os.path.join(d, "world.json"), "w"))
    json.dump({"findings": BASE if prod_rows is None else prod_rows, "health": {"status": "ok"}}, open(os.path.join(d, "prod.json"), "w"))
    json.dump({"findings": BASE + list(new), "progress": {"phase": "done"}}, open(os.path.join(d, "stag.json"), "w"))
    json.dump({"status": "ok", "read_only": True, "write_attempts": 0}, open(os.path.join(d, "health.json"), "w"))
    body = f"""set -u
D={d}; L={d}/app; MEDIA={d}/media; IMG_REPO={REPO}; UIBOT_IMG=uibot:test; HOST_IP=127.0.0.1; NETWORK=bridge; EXTRA_MOUNTS=""
log(){{ echo "LOG $*" >> {d}/out; }}
sleep(){{ :; }}
common_args(){{ echo "--network bridge"; {'echo "-v ${MEDIA:-/mnt/user/data}:/data"; ' if media_mount else ''}echo "$EXTRA_MOUNTS"; }}
{m.group(0)}
stage "$1"; echo "RC=$?"; echo "VERDICT=${{STAGE_VERDICT:-}}"
"""
    env = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], D=d)
    p = subprocess.run(["bash", "-c", body, "stage-test", image], capture_output=True, text=True, env=env, timeout=120)
    grab = lambda pat, text: (re.search(pat, text, re.M).group(1) if re.search(pat, text, re.M) else "")
    verdict = grab(r"^VERDICT=(.*)$", p.stdout)
    if not verdict:   # an older copy of the script keeps the verdict local: read it from its log line instead
        verdict = grab(r"-> (.*?) \(prod:", open(os.path.join(d, "out")).read() if os.path.exists(os.path.join(d, "out")) else "")
    return int(grab(r"^RC=(\d+)", p.stdout) or -1), verdict, p.stderr


# 1. nothing new: the usual night
rc, v, err = stage()
check(rc == 0 and v == "PASS", f"no new kind, no label: PASS, nothing to name (rc={rc}, {v[:160]!r} {err.strip()[-200:]})")

# 2. the release declares NO_SUBS and staging finds 9 of them
rc, v, _ = stage(rows("NO_SUBS", 9), labels={KEY: "NO_SUBS", "org.opencontainers.image.source": "https://github.com/chrizantoz/auditarr"})
check(rc == 0 and v.startswith("PASS"), f"declared new kind: the release passes (rc={rc}, {v[:200]!r})")
check("new kinds this image declares: NO_SUBS 9" in v, f"and the kind is still named with its count ({v[:200]!r})")
check("no_subs-0.mkv (changed 2026-01-02)" in v and "no_subs-1.mkv" in v and "no_subs-3.mkv" not in v,
      f"with three of its files and the day each last changed on disk (#58) ({v[:300]!r})")

# 3. the same staged result from an image that declares nothing
rc, v, _ = stage(rows("NO_SUBS", 9), labels={"org.opencontainers.image.source": "https://github.com/chrizantoz/auditarr"})
check(rc == 1 and v.startswith("FAIL") and "NO_SUBS: new kind of problem, 9 findings" in v, f"undeclared new kind: held back (rc={rc}, {v[:200]!r})")
check("no_subs-0.mkv (changed 2026-01-02)" in v, f"and the hold names the files behind it (#58) ({v[:300]!r})")

# 4. an image with no labels at all (built by hand, or before this change): the strict rule
rc, v, _ = stage(rows("NO_SUBS", 9), labels=None)
check(rc == 1 and "NO_SUBS: new kind of problem" in v, f"label missing: strict, held back (rc={rc}, {v[:160]!r})")

# 5. a declared kind next to one the release did not declare
rc, v, _ = stage(rows("NO_SUBS", 9) + rows("HARDSUB", 6), labels={KEY: "NO_SUBS"})
check(rc == 1 and "HARDSUB: new kind of problem, 6 findings" in v, f"an undeclared new kind still holds the release (rc={rc}, {v[:200]!r})")
check("NO_SUBS: new kind" not in v and "declares: NO_SUBS 9" in v, f"while the declared one is only named ({v[:300]!r})")

# 6. the declaration lives on one image only. :latest moves to a newer build that declares NO_SUBS while staging runs, and production's
#    image declares it too; the staged image declares nothing, so its NO_SUBS rows still hold it back.
rc, v, _ = stage(rows("NO_SUBS", 9), labels=None, image=REPO + ":latest", move={REPO + ":latest": "sha256:newer"}, prod_labels={KEY: "NO_SUBS"})
check(rc == 1 and "NO_SUBS: new kind of problem" in v, f"a label on another image (moved :latest, production's) does not leak into this one (rc={rc}, {v[:160]!r})")
rc, v, _ = stage(rows("NO_SUBS", 9), labels={KEY: "NO_SUBS"}, image=REPO + ":latest", move={REPO + ":latest": "sha256:old"})
check(rc == 0 and "declares: NO_SUBS 9" in v, f"and the image that was staged keeps its own declaration even after the tag moved away (rc={rc}, {v[:160]!r})")

# 7. a big declared kind is not 'new noise' either (that rule doubles as a new-kind rule when production has none)
rc, v, _ = stage(rows("NO_SUBS", 25), labels={KEY: "NO_SUBS"})
check(rc == 0 and "declares: NO_SUBS 25" in v, f"declared kind with 25 rows passes the doubling rule too (rc={rc}, {v[:200]!r})")
rc, v, _ = stage(rows("NO_SUBS", 25), labels=None)
check(rc == 1 and "NO_SUBS 0 -> 25 (new noise)" in v, f"undeclared, the same 25 rows fail as before (rc={rc}, {v[:200]!r})")

# 8. once production has the kind, the declaration no longer matters
rc, v, _ = stage(rows("NO_SUBS", 30), prod_rows=BASE + rows("NO_SUBS", 10), labels={KEY: "NO_SUBS"})
check(rc == 1 and "NO_SUBS 10 -> 30 (new noise)" in v, f"a declared kind production already has is judged like any other (rc={rc}, {v[:200]!r})")

# 9. several kinds in one label, and a declared kind under the threshold
rc, v, _ = stage(rows("NO_SUBS", 9) + rows("HARDSUB", 3), labels={KEY: "HARDSUB, NO_SUBS"})
check(rc == 0 and "HARDSUB 3" in v and "NO_SUBS 9" in v, f"a label naming two kinds lets both through and names both, even one under the threshold (rc={rc}, {v[:200]!r})")

# 9b. staging gets the media share read-only (the kernel's word, not only READ_ONLY=1); production's mount is not touched; no media mount, no staging
rc, v, _ = stage(); runs = [ln for ln in open(os.path.join(LAST["dir"], "docker.log")).read().splitlines() if ln.startswith("run ") and "media-audit-staging" in ln]
media = os.path.join(LAST["dir"], "media")
check(rc == 0 and len(runs) == 1 and f" {media}:/data:ro " in runs[0] + " " and f" {media}:/data " not in runs[0] + " ", f"the staging container mounts the media share read-only (rc={rc}, {runs})")
check("\n-v ${MEDIA:-/mnt/user/data}:/data\n" in SCRIPT.split("common_args(){", 1)[-1].split("\n}", 1)[0] + "\n", "production's common_args() still mounts the media share read-write")
rc, v, _ = stage(media_mount=False); runs = [ln for ln in open(os.path.join(LAST["dir"], "docker.log")).read().splitlines() if ln.startswith("run ") and "media-audit-staging" in ln] if os.path.exists(os.path.join(LAST["dir"], "docker.log")) else []
check(rc != 0 and not runs and "could not make the media mount read-only" in open(os.path.join(LAST["dir"], "out")).read(), f"a media mount it cannot make read-only: staging is not started and the stage fails (rc={rc}, {runs})")

# 10. the label the script reads is the label the build writes, and the build fills it from NEW_KINDS
docker_file = open(os.path.join(ROOT, "Dockerfile")).read(); ci = open(os.path.join(ROOT, ".github", "workflows", "ci.yml")).read()
check(f'LABEL {KEY}="$NEW_KINDS"' in docker_file and "ARG NEW_KINDS=" in docker_file, "the Dockerfile writes the NEW_KINDS build argument into the label")
check(f"NEW_KINDS_LABEL:-{KEY}" in SCRIPT, "the deploy script reads that same label")
check("NEW_KINDS=${{ steps.ver.outputs.kinds }}" in ci and "kinds=$k" in ci and "scripts/new-kinds.sh" in ci, "CI passes the NEW_KINDS file to the published image")

# 11. the NEW_KINDS file: comments, blank lines and commas are fine, anything that is not a code fails the build, and every kind is a real check
nk = os.path.join(ROOT, "scripts", "new-kinds.sh")
def kinds(text):
    f = os.path.join(TMP, "NEW_KINDS.test"); open(f, "w").write(text)
    return subprocess.run(["bash", nk, f], capture_output=True, text=True)
r = kinds("# a comment\n\nNO_SUBS\nHARDSUB, DUB_ONLY  # why\nNO_SUBS\n")
check(r.returncode == 0 and r.stdout.strip() == "DUB_ONLY HARDSUB NO_SUBS", f"NEW_KINDS is read as one sorted line ({r.stdout.strip()!r})")
r = kinds("no_subs\n")
check(r.returncode == 1 and "no_subs" in r.stderr, "a line that is not a check code fails instead of declaring nothing")
r = kinds("# only comments\n")
check(r.returncode == 0 and r.stdout.strip() == "", "an empty NEW_KINDS declares nothing")
r = subprocess.run(["bash", nk], capture_output=True, text=True)
src = open(os.path.join(ROOT, "audit.py")).read()
names = set(re.findall(r'"([A-Z][A-Z0-9_]*)":', re.search(r"^CHECK_NAMES = \{.*?\}\n", src, re.S | re.M).group(0)))
unknown = set(r.stdout.split()) - names
check(r.returncode == 0 and not unknown, f"the repository's NEW_KINDS parses and names only checks in CHECK_NAMES (unknown: {sorted(unknown)})")

print(f"\n{'all passed' if not fails else str(fails) + ' failed'}")
sys.exit(1 if fails else 0)
