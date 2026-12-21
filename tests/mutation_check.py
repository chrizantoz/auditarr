"""Mutation check (Q10): prove the synthetic-media suite has teeth. Copies the repo to a temp dir, breaks one detector on purpose,
runs tests/synthetic_media.py there and demands a FAILURE. If a mutant survives, the suite is decorative for that check.
Run: python tests/mutation_check.py [all | index]   (CI rotates one mutant per day; 'all' runs every mutant, ~1 min each)"""
import datetime, os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTANTS = [   # (name, exact text in audit.py, replacement that silently breaks the detector)
    ("NO_AUDIO never fires", 'if not a: F("NO_AUDIO", "critical", "no audio stream")', 'if False: F("NO_AUDIO", "critical", "no audio stream")'),
    ("HI10P ignores 10-bit", 'if codec == "h264" and "10" in pix: F("HI10P"', 'if codec == "h264" and "99" in pix: F("HI10P"'),
    ("WRONG_LANGUAGE always low", 'F("WRONG_LANGUAGE", "high", f"audio={sorted(real)} original={it[\'orig\'] or \'?\'} wanted={sorted(acceptable)}"', 'F("WRONG_LANGUAGE", "low", f"audio={sorted(real)} original={it[\'orig\'] or \'?\'} wanted={sorted(acceptable)}"'),
    ("SAMPLE_FILE threshold broken", 'if exp > 600 and (dur < 180 or (it.get("disk_size") or it["size"]) < 120e6):', 'if exp > 600 and (dur < 1 or (it.get("disk_size") or it["size"]) < 1):'),
    ("DUB_ONLY disabled", 'if real and not (real & accept_oa):', 'if False and real and not (real & accept_oa):'),
    ("AUDIO_OFFSET threshold too high", "if off > 1.5:", "if off > 1500:"),
    ("duplicate detection off", 'code, sev = "DUPLICATE_VIDEO", "medium"', 'code, sev = "ORPHAN_FILE", "medium"'),
    ("read-only guard disabled", "    if not READ_ONLY: return\n    WRITE_LEDGER.append", "    if True: return\n    WRITE_LEDGER.append"),
    ("a Matroska file under a .mp4/.avi name is never found (#39)", "    if kind_ and kind_ != NAME_CONTAINER[ext_]:", "    if False:"),
    ("track flags not read", '"stream_disposition=default,forced,hearing_impaired,attached_pic,comment,visual_impaired:"', '""'),   # 2026-12-16: every track looked flagless
    ("seeding files not recognised", "try: return os.stat(path).st_nlink > 1", "try: return os.stat(path).st_nlink > 99"),   # 2026-12-16: in-place edits changed torrents
]
MUTANTS += [   # 2026-12-16 review: the trash and the request checks, each caught by its own suite (4th field; the default is synthetic_media.py)
    ("a second trash move lands on the first", 'd = os.path.join(day if n == 1 else os.path.join(day, f"+{n}"), rel_dir)', "d = os.path.join(day, rel_dir)", "regressions.py"),
    ("Put back replaces a newer subtitle in the library", "if os.path.lexists(so): kept.append(os.path.basename(so)); continue", "if False: kept.append(os.path.basename(so)); continue", "regressions.py"),
    ("purge deletes what a waiting re-download needs", "if os.path.normpath(p) in keep: kept += 1; continue", "if False: kept += 1; continue", "regressions.py"),
    ("every Whisparr scene of a year titled S2024E00", 'if all(e.get("episodeNumber") is not None for e in eps)', 'if all(e.get("episodeNumber", 0) is not None for e in eps)', "regressions.py"),
    ("another website may send changes", 'if fs == "cross-site": return True', 'if fs == "cross-site": return False', "authz.py"),
    ("Remote-User believed from any address", "if not TRUST_PROXY_AUTH or not ip_in(ip, PROXY_NETS): return None", "if not TRUST_PROXY_AUTH: return None", "authz.py"),
    ("a read-only account starts runs from the address bar", '            if role_ == "viewer": return self._json(403, {"error": "this account can look but not change anything"})\n            actor_ =', "            actor_ =", "authz.py"),
    ("a content check has no time budget (#98)", "_BUDGET.until = t0 + VERIFY_BUDGET_S", "_BUDGET.until = None", "verify_budget.py"),
    ("a content check's verdict is not kept, so the night checks the same file again (H4)", 'if ident: conn.execute("INSERT OR REPLACE INTO verdict', 'if False: conn.execute("INSERT OR REPLACE INTO verdict', "verify_once.py"),
    ("a kept verdict outlives a changed file (H4)", "return (r[3], r[4]) if now_ and now_[0] == r[1] and abs(now_[1] - (r[2] or 0)) < 1 else None", "return (r[3], r[4])", "verify_once.py"),
    ("the audit wipes the verdict off the row (H4)", "    detail, sev = with_verdict(conn, fidh, code, sev, path, detail)", "    pass", "verify_once.py"),
    ("300 rows with verdicts hide an older row that needs its check (H4)", 'ORDER BY first_seen DESC", VERIFY_CODES).fetchall()', 'ORDER BY first_seen DESC LIMIT 300", VERIFY_CODES).fetchall()', "verify_once.py"),
    ("the night skips movies that Tonight's plan lists (H4)", '(it_.get("kind") == "series" and not it_.get("ep_ids"))', 'not it_.get("ep_ids")', "verify_once.py"),
    ("a forced flag alone makes a dialogue track signs-only (#104)", "    if FULL_SUB_TITLE.search(title): return False\n    pm = sub_lines_per_min(st)", "    return True\n    pm = sub_lines_per_min(st)"),
    ("a skipped folder is walked anyway (#97)", "dirs[:] = [x for x in kept if os.path.join(d, x) not in skip]", "dirs[:] = kept"),   # synthetic_media.py: skipped folders
    ("a trash move resets the file's time, and a seeding hard link's with it (#109)", "            moved.append(n)   # H6:", "            os.utime(dst, None); moved.append(n)   # H6:", "regressions.py"),
    ("Fix the time bar writes its subtitle copies beside the video (#110)", 'srt = os.path.join(work, f"{i_}.srt")', 'srt = f"{tmp}.{i_}.srt"', "remux.py"),
    ("Fix the time bar keeps its temporary folder (#110)", "        finally: shutil.rmtree(work, ignore_errors=True)", "        finally: pass", "remux.py"),
    ("AI subtitles never notice subtitle files that arrived (H8)", "    if before is None or now is None: return []", "    return []", "regressions.py"),
    ("AI subtitles never notice what Bazarr downloaded meanwhile (H8)", 'if act in REAL_SUB_ACTIONS and not lg.get("forced")', 'if False and act in REAL_SUB_ACTIONS and not lg.get("forced")', "regressions.py"),
    ("Auditarr's own AI subtitles replace what arrived while Whisper listened (H8)", "new = arrived() if arrived else []", "new = []", "regressions.py"),
    ("an intentional audio delay is removed anyway (H3: only the self-test's own file checks this)", 'if b is not None and not body.get("force"): return 409', 'if False: return 409', "selftest_safety.py"),
    ("the self-test's own rows stay on the page after it (H3)", "c_ = db(); refresh_reports(c_); c_.close()", "c_ = db(); c_.close()", "selftest_safety.py"),
    ("an earlier 'Ignore everywhere' line switches the indexer check off where Settings cannot see it (H5)", 'if name in CHECK_SWITCH.values() and name in ignore_switched_off(): return "off"', 'if False: return "off"', "stuck_downloads.py"),
    ("turning the indexer check on in Settings leaves the old ignore.txt line hiding it (H5)", "            try: drop_bare_ignore(c)", "            try: pass", "stuck_downloads.py"),
    ("taking the old line out leaves ignore.txt without a last newline (H5)", 'out = b"".join(keep); out += b"\\n" if out and out[-1:] not in (b"\\n", b"\\r") else b""', 'out = b"".join(keep)', "stuck_downloads.py"),
    ("a new ignore rule glues onto a last line saved without a newline", 'with open(IGNORE_FILE, "a") as f: f.write(lead + line.rstrip() + "\\n")', 'with open(IGNORE_FILE, "a") as f: f.write(line.rstrip() + "\\n")', "stuck_downloads.py"),
    ("About blames the self-test when only the public demo failed (#44)", 'if not ts_["bots_ok"] or (bk_ and not bk_.get("ok")): msgs.append', 'if not ts_["ok"]: msgs.append', "status_sentences.py"),
    ("Today blames a self-test on this server when none failed (#44)", 'which = "a self-test on this server is failing" if fails else ""', 'which = "a self-test on this server is failing"', "status_sentences.py"),
    ("an indexer whose last searches failed between two back-offs is missed (#134)", "        elif fails:\n            since = fails[0]", "        elif False:\n            since = fails[0]", "stuck_downloads.py"),
    ("an indexer an arr and Prowlarr both report gives two rows (#134)", "        if name.lower() in arr_named: continue", "        if False: continue", "stuck_downloads.py"),
    ("Prowlarr is asked although the indexer check is switched off (#134)", 'if not p_key or setting("INDEXER_CHECK") != "on": asked.add', 'if not p_key: asked.add', "stuck_downloads.py"),
    ("a switched-off indexer in Prowlarr counts as failing (#134)", 'if not isinstance(i, dict) or not i.get("enable") or not i.get("name"): continue', 'if not isinstance(i, dict) or not i.get("name"): continue', "stuck_downloads.py"),
    ("one silenced indexer warning hides every later one (H5)", "fid = -(INDEXER_FID + int(hashlib.sha1(f\"{src}|{h.get('message') or ''}\".encode()).hexdigest()[:8], 16))", "fid = -(INDEXER_FID + INDEXER_SOURCES.index(src))", "stuck_downloads.py"),
    ("the busy marks take over the deploy's request counter INFLIGHT (#45)", "PRESSING = {}   # finding id ->", "PRESSING = INFLIGHT = {}   # finding id ->", "top_level_names.py"),
    ("a kind of log error seen every night is still called new (#61)", 'new=k not in before and k != LOG_KINDS_FULL', 'new=k != LOG_KINDS_FULL', "log_kinds.py"),
    ("a fix that changed nothing keeps offering its button (#49)", "    fix_looked_again(conn, code, path, detail, started)   # #49", "    pass   # #49", "fix_tries.py"),
    ("a Python warning on stderr is not counted with the log errors (#61)", """    try: count_log_line((f"{getattr(category, '__name__', 'Warning')}: {message}",))   # #61""", "    try: pass   # #61", "log_kinds.py"),
    ("the night repairs a time bar again although the last repair changed nothing (#49)", 'same = [r_ for r_ in rows if fix_retired(conn, finding_row(conn, r_[0])).get("fixheader")]   # #49 night', 'same = []   # #49 night', "fix_tries.py"),
    ("the night sets the default flags again on the very same file (#49)", 'if mode != "dryrun" and auto_no_change(conn, "fixdefaults", pth, why): same += 1; continue', 'if False: same += 1; continue', "fix_tries.py"),
    ("a changed file is never given the night's fix again (#49)", 'if _size_mtime(path) != (r[1], r[2]): conn.execute("DELETE FROM fixtry WHERE kind=? AND path=?", ("auto:" + kind, path)); return False', 'if False: return False', "fix_tries.py"),
    ("a retired fix button stays retired after the file changed (#49)", 'if not said_same(kind, after, tried_said(kind, f.get("detail"))) or _size_mtime(tried_file(kind, f)) != (size, mt): continue', 'if not said_same(kind, after, tried_said(kind, f.get("detail"))): continue', "fix_tries.py"),
    ("a file that was here last night is an ordinary 'missing' row (#139)", 'if mi_["app"] in SKIP_MISSING_APPS or (mi_["app"], mi_["id"]) in gone_ids: continue', 'if mi_["app"] in SKIP_MISSING_APPS: continue', "file_gone.py"),
    ("a file last listed on an earlier run counts as gone since last night (#139)", "    cand = [c for c in cand if c[2] >= latest[c[0]] - 1]", "    cand = list(cand)", "file_gone.py"),
    ("a whole folder gone is one row per episode (#139)", "for grp_ in ([ms] if len(ms) >= FILE_GONE_GROUP else [[x] for x in ms]):", "for grp_ in [[x] for x in ms]:", "file_gone.py"),
    ("a file Auditarr's own re-download took away is 'gone since last night' (#139)", "if n_ not in listed and max(ours.get(n_, 0), archived.get(n_, 0)) < seen - 1: cand.append", "if n_ not in listed: cand.append", "file_gone.py"),
    ("a list or a number as the body of a change reaches the buttons unchecked (QA r4 M1/M2)", "        shape_ = body_shape(p, body)   # QA r4 M1/M2", "        shape_ = None   # QA r4 M1/M2", "input_hardening.py"),
    ("a field of the wrong kind passes the shape check (QA r4 M2)", "        if body.get(field) is not None and not ok[kind](body[field]): return", "        if False: return", "input_hardening.py"),
    ("a press while the app does not answer is a 500 with a Python error (QA r4 M3)", "            if isinstance(e, NO_ANSWER + (http.client.HTTPException,)):   # QA r4 M3", "            if False:   # QA r4 M3", "input_hardening.py"),
    ("an app whose list broke off partway counts as answered (QA r4 M4)", '            items[:] = [i for i in items if i["app"] != app]   # QA r4 M4', "            pass   # QA r4 M4", "file_gone.py"),
    ("only monitored episodes can be 'file gone' (QA r4 M5)", 'if keep_nofile and not e.get("hasFile") and not intent["ignore"]: nofile[e["id"]] =', 'if keep_nofile and not e.get("hasFile") and e.get("monitored") and not intent["ignore"]: nofile[e["id"]] =', "file_gone.py"),
    ("a show with no file left is never asked for its episodes (QA r4 M5)", '        if sid is None or (app, sid) in unsure or not apps or app not in apps: continue', '        if True: continue', "file_gone.py"),
    ("a file Auditarr's own archive took is 'something removed it' (QA r4 M5)", 'archived[os.path.normpath(e["orig"])] = datetime.datetime.fromisoformat(e["ts"]).timestamp()', 'pass', "file_gone.py"),
    ("a re-download from before the app last listed the file hides its loss (QA r4 M6)", "if n_ not in listed and max(ours.get(n_, 0), archived.get(n_, 0)) < seen - 1: cand.append", "if n_ not in listed and n_ not in ours and archived.get(n_, 0) < seen - 1: cand.append", "file_gone.py"),
    ("a number setting far outside its range is saved (QA r4 M7)", '        if n is None or not lo <= n <= hi: raise ValueError(f"{name}: must be between {lo} and {hi}")', "        if False: raise ValueError(name)", "input_hardening.py"),
    ("a bad number that is already saved stops the nightly audit (QA r4 M7)", '    v = saved_setting(name); return usable_number(name, v) if SETTABLE[name][0] in ("int", "num") else v', "    v = saved_setting(name); return v", "input_hardening.py"),
    ("a season pack starts one import check per episode again (#140)", "        if job is not None:   # the same title again before its check started", "        if False:   # the same title again before its check started", "import_queue.py"),
    ("every waiting import check starts at the same moment (#140)", "for _ in range(IMPORT_CHECKS): threading.Thread(target=sub_worker, args=(IMPORT_Q,)", "for _ in range(24): threading.Thread(target=sub_worker, args=(IMPORT_Q,)", "import_queue.py"),
    ("an import whose file is not listed yet queues AI subtitles for every file of the show", '            asked = paths or {os.path.normpath(p_) for p_ in (job or {}).get("paths") or [] if p_}', '            asked = {os.path.normpath(it.get("path") or "") for it in targets}', "import_queue.py"),
    ("a Sportarr import looks for its event among the leagues and finds nothing (#147)", 'if app != "sportarr": return msg_id, None', "if True: return msg_id, None", "import_queue.py"),
    ("a Sportarr import whose file is not listed yet checks the whole league (#147)", 'if event_id is not None: items = [it for it in items if event_id in (it.get("ep_ids") or [])]', "if False: items = []", "import_queue.py"),
    ("an import check that stops the app is tried again at every restart (#140)", 'gave_up = j["restarts"] >= IMPORT_RESTARTS_MAX', "gave_up = False", "import_queue.py"),
    ("a Prowlarr answer that cannot be read closes Prowlarr's open rows (QA r4 L1)", "            ans = prowlarr_answers(p_url, p_key, now)\n", '            ans = prowlarr_answers(p_url, p_key, now); asked.add(("prowlarr", "health"))\n', "stuck_downloads.py"),
    ("Test says ok to any page that answers 200 as Plex (QA r4 L2)", 'if not isinstance(mc, dict) or not mc.get("machineIdentifier"): raise NotThatApp()', "if False: raise NotThatApp()", "input_hardening.py"),
    ("'Move to trash' sent for a row with no file closes the row (QA r4 L3)", '        if f["app"] != "disk":   # QA r4 L3:', "        if False:   # QA r4 L3:", "input_hardening.py"),
    ("a message to the import hook with a series that is no object drops the connection (QA r4 L4)", "if not isinstance(ttl, dict) or not isinstance(fil, dict): return self._json(400", "if False: return self._json(400", "input_hardening.py"),
    ("the archive of a season that does not exist writes to the app (QA r4 L7)", 'if not files and not any(se.get("seasonNumber") == season for se in srs.get("seasons") or []): return 404', "if False: return 404", "input_hardening.py"),
    ("an ignore rule for a check that does not exist is written (QA r4 L8)", '        if body["code"] not in CHECK_NAMES: return 400', "        if False: return 400", "input_hardening.py"),
    ("a frame is asked of a folder (QA r4 L10)", "or not os.path.isfile(row[0]) or os.path.splitext(row[0])[1].lower() not in VIDEO_EXT: return self._json(404", "or not os.path.exists(row[0]): return self._json(404", "input_hardening.py"),
    ("a file that goes later from a folder whose row was ignored lands on the ignored row (QA r4 L5)", """os.path.dirname(g[0]), nights.get(f"{m['app']}|{m['id']}")), [])""", "os.path.dirname(g[0]), None), [])", "file_gone.py"),
    ("Re-time is retired by the video file, so another subtitle file with the same lateness stays 'tried' (QA r4 L6)", "    if m: return m.group(1)   # L6: the subtitle file", "    if False: return m.group(1)   # L6: the subtitle file", "fix_tries.py"),
    ("a re-download whose app did not answer gets its original put back all the same (QA r4 L11)", "and cur is None and app not in NOFILE:   # QA r4 L11", "and False:   # QA r4 L11", "regressions.py"),
    ("a re-download whose app is no longer set up waits for ever (QA r5 L1)", "        if status is None and (started - ts) > wait * 86400 and app not in apps:   # QA r5 L1", "        if False:   # QA r5 L1", "regressions.py"),
    ("a second audit on the same day puts new losses on the folder row ignored that morning (QA r5 L2)", '.hexdigest()[:16] in hidden else night', '.hexdigest()[:16] in set() else night', "file_gone.py"),
    ("Re-time compares latenesses rounded to half seconds, so a tenth keeps the button (QA r5 L3)", "round(abs(float(x[0]) - float(y[0])), 3) < SAME_LATENESS_S", "int(float(x[0]) * 2 + 0.5) == int(float(y[0]) * 2 + 0.5)", "fix_tries.py"),
    ("an import message with no file queues AI subtitles for the first file the show lists (QA r5 L4)", 'later = [it for it in items if os.path.normpath(it.get("path") or "") in asked and it["fid"] in bare] if job is not None else targets[:1]', 'later = [it for it in (named if paths else targets[:1]) if it["fid"] in bare] if job is not None else targets[:1]', "import_queue.py"),
    ("a re-download is given up the first time its app is missing from Setup (QA r7 L5)", "if started - unset.get(app, started) >= REGRAB_UNSET_GIVE_UP_S: return regrab_given_up(", "if True: return regrab_given_up(", "regressions.py"),
    ("the import re-check matches findings to files by row title, so pt2 of a Sportarr event keeps pt1's row open (QA r7 L9)", '            still = {c for f_, c in said_ if f_ == it["fid"]}', '            still = {c for _, c, l, _ in out if l == it["label"]}', "import_queue.py"),
    ("the audit keeps the database locked while it waits for the next file", "    conn.commit(); buf = []; flushed = time.time()", "    conn.execute('DELETE FROM probe WHERE 0'); buf = []; flushed = time.time()", "probe_lock.py"),
    ("the usual Whisper container names are tried where they do not resolve (#150)", "    named = [u for u in SUBGEN_DEFAULT if resolves(u, fresh)]", "    named = list(SUBGEN_DEFAULT)", "whisper_setup.py"),
    ("Bazarr's own Whisper address is never used (#150)", "    bz = bazarr_whisper(fresh)\n", '    bz = ""\n', "whisper_setup.py"),
    ("a timing check with no Whisper, or a Whisper that does not answer, ends in a traceback (#150)", "        except WHISPER_TROUBLE as e:   # #150: Whisper not set up, or it did not answer", "        except ZeroDivisionError as e:   # #150: Whisper not set up, or it did not answer", "whisper_setup.py"),
    ("a Whisper found here before reads 'not set up' while its containers are stopped (QA r7 M4)", '    if m["urls"] and time.time() - m["ts"] < WHISPER_FORGET_DAYS * 86400: return list(m["urls"]), "earlier"', '    if False: return list(m["urls"]), "earlier"', "whisper_setup.py"),
    ("a timing check Whisper did not answer counts as checked for 30 days (QA r7 M4)", "kind='subsync' AND ts > ? AND result NOT LIKE 'Whisper %'", "kind='subsync' AND ts > ?", "whisper_setup.py"),
    ("a content check without Whisper ends as 'gave up' (QA r7 L4)", '        if concl.startswith(WHISPER_WAITS):   # QA r7 L4', '        if False:   # QA r7 L4', "whisper_setup.py"),
    ("an app that broke off partway counts as 'every title emptied' (loss guard)", "full_ = set(roots) & set(apps); night_loss_pass(", "full_ = set(apps); night_loss_pass(", "loss_guard.py"),
    ("files Auditarr's own archive moved count as a loss (loss guard)", "            lost = had - left - ours - kept\n", "            lost = had - left - kept\n", "loss_guard.py"),
    ("an upgrade in the History counts as the app deleting files (loss guard)", "by_app = len(dels) - upg - from_disk", "by_app = len(dels) - from_disk", "loss_guard.py"),
    ("the recycling bin is asked on every audit, not once a day (loss guard)", '    if st.get("day") == day: return bins\n', "    pass\n", "loss_guard.py"),
    ("the many-files-gone line is high and raises the morning message to high (loss guard)", 'out.append(dict(kind="loss", sev="medium", check="NIGHT_LOSS", title=title', 'out.append(dict(kind="loss", sev="high", check="NIGHT_LOSS", title=title', "loss_guard.py"),
    ("titles are not found again by their folder: a show added again or renumbered is a loss (loss guard, QA r7 M1/M2)", "            if nf in at: hit = at[nf]\n", "            if False: hit = at[nf]\n", "loss_guard.py"),
    ("an old id now used by another show counts as the same title, under the new name (loss guard, QA r7 M2)", "(listed[pid_][0] == name or not nf)", "True", "loss_guard.py"),
    ("files still in the folder of a title the app no longer lists count as gone (loss guard, QA r7 M1)", "            lost = had - left - ours - kept\n", "            lost = had - left - ours\n", "loss_guard.py"),
    ("upgrades that left fewer files count as a loss (loss guard, QA r7 L3)", "lost = max(lost - upg, min(lost, by_app + from_disk))", "lost = max(lost, min(lost, by_app + from_disk))", "loss_guard.py"),
    ("most of a library gone at once is said title by title (loss guard, QA r7 M2)", "if not listed or (unmatched >= 3 and 2 * unmatched > old):", "if not listed:", "loss_guard.py"),
    ("titles under the limit never add up to a line for the app: Radarr is never covered (loss guard, QA r7 M3)", "        if n_rest > limit:\n", "        if False:\n", "loss_guard.py"),
    ("an empty list replaces the old counts (loss guard, QA r7 M2)", 'if not titles and isinstance(snap.get(app), dict) and snap[app].get("titles"): continue', "if False: continue", "loss_guard.py"),
    ("the morning message repeats yesterday's losses (loss guard, QA r7 L1)", "loss_since=float(told_) + 1 if isinstance(told_, (int, float)) else None)", "loss_since=None)", "loss_guard.py"),
    ("the recycling-bin line counts in 'need you' (loss guard, QA r7 L6)", 'NOT_COUNTED = {"recycle"}', "NOT_COUNTED = set()", "loss_guard.py"),
    ("'Got it' does not hide the recycling-bin line (loss guard, QA r7 L6)", "if not isinstance(v, str) or v.strip() or ok.get(app): continue", "if not isinstance(v, str) or v.strip(): continue", "loss_guard.py"),
    ("a recycling bin set in the app does not clear 'Got it' (loss guard, QA r7 L6)", 'still = {a: v for a, v in ok.items() if bins.get(a) == "" or (a not in apps and now - away.get(a, now) < UNSET_GONE_S)}', "still = ok", "loss_guard.py"),
    ("the night queues a timing check again for a file whose check already waits for Whisper (QA r8 M1)", '             and ("subsync", it["app"], it["fid"]) not in busy]', "             and True]", "whisper_setup.py"),
    ("the night queues a spoken-language check again for a row whose check already waits (QA r8 M1)", 'if label_ in tried or ("langdetect", fid_) in busy or not path_', "if label_ in tried or not path_", "whisper_setup.py"),
    ("a pile-up of the same checks queued before the update stays after a restart (QA r8 M1)", "        twins = drop_twin_checks(conn); conn.commit()   # QA r8 M1", "        twins = 0; conn.commit()   # QA r8 M1", "whisper_setup.py"),
    ("unknown files that sat in a title's folder before hide the files the app deleted (loss guard, QA r8 M2)", "            elif then is not None: kept = max(0, len(loose_at.get(nf, ())) - then)", "            elif then is not None: kept = len(loose_at.get(nf, ()))", "loss_guard.py"),
    ("after the update (a snapshot with no count), every unknown file in a title's folder hides a loss (loss guard, QA r8 M2)", "            else: kept = len(_loose_new(conn, loose_at.get(nf, []), since))", "            else: kept = len(loose_at.get(nf, ()))", "loss_guard.py"),
    ("Auditarr's own archive is taken off a title's loss on every audit in its window, not once (loss guard, QA r8 N3)", "            ours = len(mine - done) if done is not None else len(mine)", "            ours = len(mine)", "loss_guard.py"),
    ("a show retitled and moved to another root folder is 'no longer listed' (loss guard, QA r8 N4)", "            if pick: r_[5] = [cur.get(pick[0], 0), pick]; taken.add(pick[0])", "            if False: r_[5] = [cur.get(pick[0], 0), pick]; taken.add(pick[0])", "loss_guard.py"),
    ("an app missing from Setup on one audit loses its loss counts (loss guard, QA r8 N5)", "snap = {a: v for a, v in snap.items() if a in apps or started - away.get(a, started) < UNSET_GONE_S}", "snap = {a: v for a, v in snap.items() if a in apps}", "loss_guard.py"),
]
arg = sys.argv[1] if len(sys.argv) > 1 else str(datetime.date.today().timetuple().tm_yday % len(MUTANTS))
todo = MUTANTS if arg == "all" else [] if arg == "anchors" else [MUTANTS[int(arg) % len(MUTANTS)]]
src = open(os.path.join(ROOT, "audit.py")).read(); bad = 0
if arg == "anchors":   # every run: each mutant must still find its line (2026-11-12: Dedupearr lost one to a refactor; the one-a-day rotation would not have said so for weeks)
    miss = [m[0] for m in MUTANTS if m[1] not in src]
    print(f"{len(MUTANTS) - len(miss)} of {len(MUTANTS)} mutant anchors found" + (": missing " + ", ".join(miss) if miss else "")); sys.exit(1 if miss else 0)
for name, old, new, *suite in todo:
    suite = suite[0] if suite else "synthetic_media.py"
    if old not in src: print(f"FAIL mutant '{name}': anchor text not found in audit.py (update the mutant)"); bad += 1; continue
    tmp = tempfile.mkdtemp(prefix="auditarr-mut-")
    for f in ("audit.py", "ui.html"): shutil.copy(os.path.join(ROOT, f), tmp)
    shutil.copytree(os.path.join(ROOT, "tests"), os.path.join(tmp, "tests"), ignore=shutil.ignore_patterns("__pycache__", "homelab"))
    open(os.path.join(tmp, "audit.py"), "w").write(src.replace(old, new, 1))
    p = subprocess.run([sys.executable, os.path.join(tmp, "tests", suite)], capture_output=True, text=True, timeout=1200, env={**os.environ, "CONFIG_DIR": os.path.join(tmp, "cfg"), "REPORT_DIR": os.path.join(tmp, "cfg")})
    caught = p.returncode != 0
    print(f"{'PASS' if caught else 'FAIL'} mutant '{name}': {'caught by the suite' if caught else 'SURVIVED - the suite did not notice'}  ({[l for l in p.stdout.splitlines() if l.startswith('FAIL')][:2]})")
    bad += 0 if caught else 1; shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(todo) - bad} of {len(todo)} mutants caught"); sys.exit(1 if bad else 0)
