"""The deploy script's rollback target (docs/auditarr-deploy.sh).

The update step used to ask the *container* for its RepoDigests. A container has none (only its image does): docker printed an empty line and
failed, so the state file read "previous=" with the old image id on a line of its own, and `rollback` said "no previous image recorded".
This runs the script's own record_previous and rollback lines against a fake docker that behaves like the real one on that point.
"""
import os, re, stat, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = open(os.path.join(HERE, "..", "docs", "auditarr-deploy.sh")).read()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += 0 if ok else 1


m = re.search(r"^record_previous\(\)\{.*?^\}\n", SCRIPT, re.S | re.M)
check(bool(m), "the script defines record_previous")
rb = re.search(r"^\s*rollback\)\s*prev=(\$\(grep '\^previous=' \$STATE[^)]*\))", SCRIPT, re.M)
check(bool(rb), "the script's rollback reads previous= from the state file")
upd = re.search(r"^\s*update\)(.*?);;", SCRIPT, re.S | re.M)
check(bool(upd) and "record_previous" in upd.group(1), "update records the rollback target through record_previous")
check(bool(upd) and "docker inspect media-audit --format '{{index .RepoDigests" not in upd.group(1),
      "update never asks the container for RepoDigests (containers have none)")
if not (m and rb):
    sys.exit(1)

# A fake docker: `docker inspect <container> --format '{{index .RepoDigests 0}}'` fails the way the real one does (blank line + error),
# `docker image inspect <id>` answers from $FAKE_DIGEST (empty = an image built here, never pulled), `docker tag` is logged.
FAKE = r"""#!/bin/bash
echo "$*" >> "$FAKE_LOG"
if [ "$1" = image ] && [ "$2" = inspect ]; then
  [ -n "$FAKE_DIGEST" ] && { echo "$FAKE_DIGEST"; exit 0; }
  echo ""; echo "template parsing error: index of untyped nil" >&2; exit 1
fi
if [ "$1" = inspect ]; then echo ""; echo "template: :1:2: executing \"\" at <index .RepoDigests 0>: map has no entry for key \"RepoDigests\"" >&2; exit 1; fi
if [ "$1" = tag ]; then exit 0; fi
exit 0
"""


def run(digest):
    d = tempfile.mkdtemp(prefix="deploy-rb-")
    fake = os.path.join(d, "docker")
    open(fake, "w").write(FAKE)
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
    state, log, notes = (os.path.join(d, n) for n in ("state", "docker.log", "notes"))
    open(log, "w").close()
    body = f"""set -u
IMG_REPO=ghcr.io/chrizantoz/auditarr; STATE={state}
notify(){{ echo "$1" >> {notes}; }}
{m.group(0)}
record_previous sha256:0ld1mage
prev={rb.group(1)}
echo "PREV=$prev"
"""
    env = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], FAKE_LOG=log, FAKE_DIGEST=digest)
    out = subprocess.run(["bash", "-c", body], capture_output=True, text=True, env=env)
    lines = open(state).read().splitlines() if os.path.exists(state) else []
    prev = next((x[5:] for x in out.stdout.splitlines() if x.startswith("PREV=")), "")
    return out, lines, prev, open(log).read(), (open(notes).read() if os.path.exists(notes) else "")


# 1. the usual case: production runs an image pulled from the registry
dig = "ghcr.io/chrizantoz/auditarr@sha256:" + "5a4b" * 16
out, lines, prev, log, notes = run(dig)
check(out.returncode == 0, "record_previous runs cleanly")
check(lines == ["previous=" + dig], f"state is one line with the registry digest (got {lines})")
check(prev == dig, "rollback reads that digest back")
check("tag sha256:0ld1mage ghcr.io/chrizantoz/auditarr:previous" in log, "the old image also gets a local :previous tag")
check("image inspect sha256:0ld1mage" in log, "it asks the image, not the container")
check(notes == "", "no warning when the target is recorded")

# 2. an image built on this host (no registry digest): fall back to the local tag, never an empty target
out, lines, prev, log, notes = run("")
check(lines == ["previous=ghcr.io/chrizantoz/auditarr:previous"], f"no digest: state names the local :previous tag (got {lines})")
check(prev == "ghcr.io/chrizantoz/auditarr:previous", "rollback reads the local tag back")
check(notes == "", "no warning: the local tag is a real target")

print(f"\n{'all passed' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
