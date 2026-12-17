"""The audit reads thousands of files with ffprobe. It must not keep the database locked while it waits for the next file: the import hook, the Plex
watch check and every button write to the same database. (2026-12-17: a full re-read held the lock for over a minute and those writes failed with
"database is locked".) Run: python tests/probe_lock.py   Exit 1 on failure."""
import os, sqlite3, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["CONFIG_DIR"] = tempfile.mkdtemp(prefix="auditarr-probelock-"); os.environ["REPORT_DIR"] = os.environ["CONFIG_DIR"]
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
conn = audit.db(); conn.execute("CREATE TABLE other(v INTEGER)"); conn.commit()
d = tempfile.mkdtemp(prefix="auditarr-probelock-files-"); items = []
for i in range(6):
    p = os.path.join(d, f"f{i}.mkv"); open(p, "wb").write(b"x" * (i + 1)); items.append(dict(path=p, app="sonarr", fid=i))
audit.PROBE_WORKERS = 1; seen = []
def slow_probe(path):
    """Files 1-5: the results before this one are in; another part of the app writes now, with little patience."""
    if not path.endswith("f0.mkv"):
        time.sleep(0.2); o = sqlite3.connect(audit.DB_PATH, timeout=0.2)
        try: o.execute("INSERT INTO other VALUES(1)"); o.commit(); seen.append("ok")
        except sqlite3.OperationalError as e: seen.append(str(e))
        finally: o.close()
    return True, {"n": os.path.basename(path)}
audit.ffprobe = slow_probe
conn.execute("INSERT INTO other VALUES(0)")   # a write the run had not committed yet when the reading starts
audit.probe_all(conn, items)
check("other writes go through while files are being read", seen == ["ok"] * 5, seen)
r = sqlite3.connect(audit.DB_PATH); rows = dict(r.execute("SELECT path, ok FROM probe")); r.close()
check("every file read is stored", len(rows) == 6 and all(rows.values()), rows)
check("every item carries its own result", [i["probe"]["n"] for i in items] == [f"f{i}.mkv" for i in range(6)], items)
def interrupted(path):
    if path.endswith("f3.mkv"): raise KeyboardInterrupt("stopped")
    return True, {"n": "second"}
audit.ffprobe = interrupted; conn.execute("DELETE FROM probe"); conn.commit()
try: audit.probe_all(conn, [dict(path=i["path"], app="sonarr", fid=i["fid"]) for i in items])
except BaseException: pass
r = sqlite3.connect(audit.DB_PATH); n = r.execute("SELECT count(*) FROM probe").fetchone()[0]; r.close()
check("what was read before a stop is kept", n == 3, n)
conn.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
