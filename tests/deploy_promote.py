"""The deploy script promotes the image that passed staging, and no other (#106).

docs/auditarr-deploy.sh `update` pulls :latest, stages it (up to ~75 minutes) and on a pass starts production. It used to start production from
the name :latest. Anything else that pulled meanwhile (a demo refresh, Watchtower) moved that name to a newer build, so production started an
image that had never been staged. This runs the script's own `update` step against a fake docker in which :latest moves during staging.
Run: python tests/deploy_promote.py   (DEPLOY_SCRIPT=path tests another copy of the script)
"""
import os, re, stat, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = open(os.environ.get("DEPLOY_SCRIPT") or os.path.join(HERE, "..", "docs", "auditarr-deploy.sh")).read()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += 0 if ok else 1


upd = re.search(r"^\s*update\)\n(.*?);;", SCRIPT, re.S | re.M)
check(bool(upd), "the script has an update step")
if not upd:
    sys.exit(1)

# A fake docker keeping its state in files: `latest` = the id the :latest tag points at, `prod` = the id production runs.
# `docker tag <id> repo:latest` moves the tag; `docker inspect repo:latest` answers the tag's id at that moment.
FAKE = r"""#!/bin/bash
echo "$*" >> "$D/docker.log"
case "$1" in
  pull) exit 0 ;;
  tag) [ "$3" = "$IMG_REPO:latest" ] && echo "$2" > "$D/latest"; exit 0 ;;
  inspect|image)
    [ "$1" = image ] && shift
    what="$2"; fmt="$*"
    if [ "$what" = media-audit ]; then cat "$D/prod"; exit 0; fi
    id=$(cat "$D/latest")
    case "$fmt" in *RepoDigests*) echo "$IMG_REPO@sha256:${id#sha256:}" ;; *) echo "$id" ;; esac; exit 0 ;;
esac
exit 0
"""


def run(stage_passes=True, moves=True, prod="sha256:0ld"):
    d = tempfile.mkdtemp(prefix="deploy-promote-")
    fake = os.path.join(d, "docker")
    open(fake, "w").write(FAKE)
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
    open(os.path.join(d, "latest"), "w").write("sha256:new\n")
    open(os.path.join(d, "prod"), "w").write(prod + "\n")
    # stage: remember what it was given; while it "runs", someone pulls a newer :latest. run_prod: production starts from whatever its
    # argument names at that moment (a name is resolved by docker run, an id is itself).
    body = f"""set -u
D={d}; IMG_REPO=ghcr.io/chrizantoz/auditarr; UIBOT_IMG=ghcr.io/chrizantoz/auditarr-uibot:latest; STATE={d}/state
log(){{ echo "LOG $*" >> {d}/out; }}
notify(){{ echo "NOTIFY $1" >> {d}/out; }}
record_previous(){{ echo "PREVIOUS $1" >> {d}/out; }}
stage(){{ echo "$1" > {d}/staged; {"echo sha256:newer > " + d + "/latest;" if moves else ""} return {0 if stage_passes else 1}; }}
run_prod(){{ case "$1" in sha256:*) echo "$1" > {d}/started ;; *) cat {d}/latest > {d}/started ;; esac; }}
{upd.group(1)}
"""
    env = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], D=d, IMG_REPO="ghcr.io/chrizantoz/auditarr")
    p = subprocess.run(["bash", "-c", body], capture_output=True, text=True, env=env)
    rd = lambda n: open(os.path.join(d, n)).read().strip() if os.path.exists(os.path.join(d, n)) else ""
    return p, rd("staged"), rd("started"), rd("out")


# 1. a newer build is pulled by someone else while staging runs
p, staged, started, out = run(moves=True)
check(p.returncode == 0, f"the update step runs cleanly ({p.stderr.strip()[:120]})")
check(staged == "sha256:new", f"staging gets the exact image pulled, by id (got {staged!r})")
check(started == "sha256:new", f"production starts the image that passed staging, not the newer :latest (got {started!r})")
check("moved while staging" in out, "the log says :latest moved and the newer build waits for the next update")
check("PREVIOUS sha256:0ld" in out, "the rollback target is still recorded")
check("NOTIFY Auditarr updated" in out, "the update is reported as live")

# 2. nothing else pulled: the usual night
p, staged, started, out = run(moves=False)
check(started == "sha256:new" and "moved while staging" not in out, f"unchanged :latest: production starts it, no note (got {started!r})")

# 3. staging fails: production is left alone
p, staged, started, out = run(stage_passes=False)
check(started == "" and "PREVIOUS" not in out, "staging failed: production is not touched and no rollback target is written")
check("held back" in out, "and the hold is reported")

# 4. production already runs the newest image: nothing is staged
p, staged, started, out = run(prod="sha256:new")
check(staged == "" and started == "", "no new image: nothing staged, nothing started")

print(f"\n{'all passed' if not fails else str(fails) + ' failed'}")
sys.exit(1 if fails else 0)
