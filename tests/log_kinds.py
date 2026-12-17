"""#61: every run counts its own error and warning lines by kind; About lists last night's kinds (new ones marked) and the morning
message gets one line only when a kind is new. Run: python tests/log_kinds.py   Exit 1 on failure."""
import json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["CONFIG_DIR"] = tempfile.mkdtemp(prefix="auditarr-logkinds-"); os.environ["REPORT_DIR"] = os.environ["CONFIG_DIR"]
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
K = audit.log_kind

# normalisation: the same error on different files is one kind, different errors are different kinds
same = ["auto fixheader: /data/tv/Show Name/Season 1/Show Name S01E02.mkv failed: TimeoutError()",
        "auto fixheader: /data/movies/Other Film (2001)/Other Film.mkv failed: TimeoutError()",
        "auto fixheader: /data/tv/x/y.mkv failed: TimeoutError()"]
check("the same error on three different files is one kind", len({K(x) for x in same}) == 1, [K(x) for x in same])
check("…and the kind keeps what went wrong, not the file", K(same[0]) == "auto fixheader: <path> failed: TimeoutError()", K(same[0]))
check("names and episode numbers are taken out", K("whisper The Big Show S01E01: ERROR ValueError('bazarr said no')") == K("whisper Another Title S02E05: ERROR ValueError('bazarr said no')"),
      K("whisper The Big Show S01E01: ERROR ValueError('bazarr said no')"))
check("ids, links and numbers are taken out", K("job 3fa9c2b1e0 failed at http://a.test/x?y=1 after 12.5 s") == K("job 9bc0d1e2f3 failed at http://b.test/z after 3 s"), K("job 3fa9c2b1e0 failed at http://a.test/x?y=1 after 12.5 s"))
check("different errors are different kinds", len({K("subsync auto-search: OperationalError('database is locked')"), K("evidence commands: JSONDecodeError('Expecting value: line 1 column 1 (char 0)')"),
                                                  K("evidence history: JSONDecodeError('Expecting value: line 1 column 1 (char 0)')"), K("subsync auto-search: OperationalError('disk I/O error')")}) == 4)
check("a very long line gives a short kind", len(K("x failed " + "word " * 500)) <= 120)

def fake_run(conn, started, lines):   # what run_once does: open the window at the start, log, store the snapshot in the run row
    audit.log_kinds_begin(conn, started)
    for ln in lines: audit.log(*ln)
    conn.execute("INSERT INTO run(started,finished,files,probed,active,new,resolved,extra) VALUES(?,?,?,?,?,?,?,?)", (started, started + 60, 1, 0, 0, 0, 0, json.dumps(dict(log_kinds=audit.log_kinds_snapshot())))); conn.commit()
def about(conn): return audit.about_info(conn=conn)["log_kinds"]
conn = audit.db()
audit.log("subsync auto-search:", "OperationalError('database is locked')")
check("nothing is counted before a run has started", audit.LOG_KINDS["kinds"] == {}, audit.LOG_KINDS)
check("About shows nothing before the first run", about(conn) == [])

# an empty night: ordinary lines only
fake_run(conn, 1000.0, [("run start",), ("library scores: tv 97",), ("selftest: 46 passed, 0 failed",), ("No errors in the last 24 hours",)])
check("ordinary lines (and '0 failed') are not errors", audit.log_kinds_snapshot() == {}, audit.log_kinds_snapshot())
check("an empty night shows nothing on About", about(conn) == [], about(conn))
check("…and adds no line to the morning message", audit.log_kinds_line(about(conn)) == "")

# a night with errors
night = [("subsync auto-search:", "OperationalError('database is locked')")] * 2 + [(f"evidence commands: JSONDecodeError('Expecting value: line 1 column 1 (char 0)') on /data/tv/Show {i}/e{i}.mkv",) for i in range(40)]
fake_run(conn, 2000.0, night)
lk = about(conn); by = {k["kind"]: k for k in lk}
check("a run with errors shows each kind once on About, with its count", len(lk) == 2 and by.get("subsync auto-search: OperationalError('database is locked')", {}).get("n") == 2 and sorted(k["n"] for k in lk) == [2, 40], lk)
check("both are new (not seen in the 7 runs before)", all(k["new"] for k in lk), lk)
line = audit.log_kinds_line(lk)
check("the morning message gets one plain line naming them", line.startswith("2 new kinds of error last night: ") and "subsync auto-search (2 times)" in line and "(40 times)" in line, line)

# the next night: the same kind again is not new, a different one is
fake_run(conn, 3000.0, [("subsync auto-search:", "OperationalError('database is locked')"), ("track prefs failed:", "PermissionError(13, 'Permission denied')")])
lk = about(conn); by = {k["kind"]: k for k in lk}
check("a kind seen in the runs before is not marked new", by.get("subsync auto-search: OperationalError('database is locked')", {}).get("new") is False, lk)
check("a kind not seen before is marked new and listed first", lk and lk[0]["new"] and lk[0]["kind"].startswith("track prefs failed"), lk)
line = audit.log_kinds_line(lk)
check("the morning line names only the new kind", line == "1 new kind of error last night: track prefs failed (1 time)", line)
t = dict(needs=[], did={}, regrab_outcomes={}, errors=[], active=0, new=0, resolved=0, trash={})
check("the morning message carries that line", line in audit.digest_text(dict(t, log_line=line)).splitlines())
check("…and is unchanged when there is no new kind", audit.digest_text(dict(t, log_line="")) == audit.digest_text(t))
fake_run(conn, 4000.0, [("subsync auto-search:", "OperationalError('database is locked')")])
check("a night with only known kinds adds no morning line", audit.log_kinds_line(about(conn)) == "" and len(about(conn)) == 1, about(conn))

# lines after the run ended (the jobs it queued) count for that run; the next run's start closes its window
audit.log("subsync auto-search:", "OperationalError('database is locked')")
check("About counts lines from jobs still running after the run", about(conn)[0]["n"] == 2, about(conn))
audit.log_kinds_begin(conn, 5000.0)
ex = json.loads(conn.execute("SELECT extra FROM run WHERE started=4000.0").fetchone()[0])
check("the next run's start stores the final count in the earlier run's row", ex["log_kinds"]["subsync auto-search: OperationalError('database is locked')"]["n"] == 2, ex)

# caps and guards: many kinds, long lines, a broken database, broken state - the run never notices
for i in range(200): audit.log(f"check{chr(97 + i % 26)}{chr(97 + i // 26)} failed: " + "x" * 5000)
snap = audit.log_kinds_snapshot()
check("many kinds are capped, the rest counted as one 'other' row", len(snap) <= audit.LOG_KINDS_MAX + 1 and snap.get(audit.LOG_KINDS_FULL, {}).get("n", 0) >= 200 - audit.LOG_KINDS_MAX, len(snap))
check("very long lines are cut", all(len(k) <= 120 and len(v["sample"]) <= 200 for k, v in snap.items()))
class Broken:
    def execute(self, *a): raise RuntimeError("database gone")
    def commit(self): raise RuntimeError("database gone")
try: audit.log_kinds_begin(Broken(), 6000.0); ok = True
except Exception as e: ok = repr(e)
check("a broken database inside the counting never breaks the run", ok is True, ok)
check("…and About just shows nothing", audit.log_kinds_view(Broken()) == [])
saved = audit.LOG_KINDS["kinds"]; audit.LOG_KINDS["kinds"] = None   # a crash inside the counter itself
try: audit.log("sub worker:", "RuntimeError('boom')"); ok = True
except Exception as e: ok = repr(e)
audit.LOG_KINDS["kinds"] = saved
check("a crash inside the counter never breaks log()", ok is True, ok)

# a Python warning is printed to stderr without passing log(): it is counted as well, and still shown
import warnings, io, contextlib  # noqa: E402
c3 = audit.db(); audit.log_kinds_begin(c3, 9000.0); err = io.StringIO()
with warnings.catch_warnings(), contextlib.redirect_stderr(err):
    warnings.simplefilter("always"); warnings.showwarning = audit._count_warning   # catch_warnings() puts the hook back afterwards
    warnings.warn("datetime.datetime.utcnow() is deprecated and scheduled for removal", DeprecationWarning)
    warnings.warn("datetime.datetime.utcnow() is deprecated and scheduled for removal", DeprecationWarning)
ks = audit.log_kinds_snapshot(); k = [x for x in ks if x.startswith("DeprecationWarning: ")]
check("the hook is in place from the start", warnings.showwarning is audit._count_warning, warnings.showwarning)
check("a Python warning on stderr is counted by kind", len(k) == 1 and ks[k[0]]["n"] == 2, ks)
check("…and is still shown as before", err.getvalue().count("DeprecationWarning: datetime") == 2, err.getvalue())
saved = audit.LOG_KINDS["kinds"]; audit.LOG_KINDS["kinds"] = None; real_show = audit._SHOWWARNING
def boom(*a_, **k_): raise RuntimeError("no stderr")
audit._SHOWWARNING = boom
try: audit._count_warning("x is deprecated", DeprecationWarning, "f.py", 1); audit._count_warning(object(), None, None, None); ok = True
except Exception as e: ok = repr(e)
audit.LOG_KINDS["kinds"] = saved; audit._SHOWWARNING = real_show; c3.close()
check("a crash inside the warning hook never breaks the run", ok is True, ok)
conn.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
