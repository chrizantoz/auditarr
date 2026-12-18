# How Auditarr tests itself

A one-person project that moves other people's files has to be paranoid. This is the harness, in the order a change passes through it. Copy whatever is useful; everything here is plain Python, Node and shell.

- 🌐 **Public demo canary** (nightly on the owner's server): the page bot runs against both public demos through their public addresses and writes `demo-canary.json`; About shows the result.

## 1. On every push (GitHub Actions, `.github/workflows/ci.yml`)

| step | what it proves | file |
|---|---|---|
| compile + pyflakes | no syntax errors, no undefined names; every top-level name in `audit.py` is bound once (assignment, def, class, import), so a new variable cannot silently replace an old one of the same name, and an intentional second binding is listed with its reason | `audit.py`, `tests/*.py`, `tests/top_level_names.py` |
| synthetic media | small ffmpeg-generated files, each with one known defect (French audio, no audio, 10-bit, wrong length, duplicate, orphan…), must produce exactly the expected finding and severity | `tests/synthetic_media.py` |
| persona tasks (live browser) | three tasks a non-technical person would try, done only through the page against the live fake stack and judged by outcome: find out why an episode is missing, make AI subtitles for a whole show, ignore a finding; plus trash → Undo | `uibot/browser_bot.js` (LIVE mode, run by `tests/e2e_stack.py`) |
| performance budget | 10,000 files, 5,000 open findings, 2,000 actions seeded; report build, page state, Today, scores, plan and history must each finish within a fixed budget, the state payload under 12 MB, peak memory under 900 MB | `tests/perf_budget.py` |
| fake arr stack | `tests/mock_stack.py` is also published on its own as [arr-mock](https://github.com/chrizantoz/arr-mock) for other arr companion apps; keep the two in sync when the mock changes | `tests/mock_stack.py` |
| chaos in the fake stack | random 500s, slow answers and Radarr dropping connections mid-run: the audit ends degraded (not crashed), keeps the vanished app's findings open, makes no writes, and the next run is clean again | `tests/e2e_chaos.py` |
| every arr at once (#42) | Sonarr, Radarr, Whisparr and Sportarr connected together, each with a small library of its own in the shapes Auditarr reads from it (Whisparr scenes have a year for a season and no episode number; Sportarr's summary says 0 files and only part 1 of an event is linked): each app's files are listed, its findings carry its name, library and a link to its own title page, and the jsdom bot then opens the page on that audit and finds every row under the right app and library, with nothing reading undefined or NaN | `tests/e2e_every_arr.py`, `every_arr_world()` in `tests/mock_stack.py`, world `everyarr` in `uibot/ui_bot.js` |
| golden digest | the morning push pinned word for word from a fixed world, delivered to a mock ntfy with title, priority and a link into the page; a 'working' row must stay out of Needs you | `tests/golden_digest.py` (`--update` re-pins) |
| plain-language guard | sentences for known findings pinned word for word; every check name, sentence and button label is code-free, jargon-free, short, and ends in a full stop; the guided first visit's three steps are pinned word for word and held to the same rules, two sentences each | `tests/plain_language.py` |
| stuck downloads (F16) | which queue entries count as stuck (days, failed, stalled, not imported; a season pack is one row), indexer warnings, plain sentences, and **Take off the queue**: one DELETE with `removeFromClient=false&blocklist=false`, nothing else sent, refused in read-only mode, the row closes only once the app no longer lists the download | `tests/stuck_downloads.py` |
| folder order | one fake library and trash, read twice: every folder listed A to Z, then Z to A (ext4, btrfs and XFS list the same folder in different orders). Unmanaged and duplicate files, which subtitle file is "the" subtitle of a video, the subtitle languages next to it, which videos had a subtitle change lately, and the Trash list with its totals must come out the same | `tests/scan_order.py` |
| contract | every action the page can send exists in the backend, has a confirm sentence and a label; every API path the page calls exists | `tests/contract.py` |
| jsdom bot | every tab and button against sanitized fixtures from a real library, then again in each edge world from `uibot/edge_fixtures.py` (an empty library, a tidy one, a 2,000-finding show, every service down, API errors and more; CI lists the worlds it runs); in the `deeplink` world every tab in the page's menu is opened straight from its link on a fresh load while the state answers late, and must show what pressing that tab after loading shows, with no error message, no JavaScript error, nothing still loading and no undefined or NaN | `uibot/ui_bot.js`, `uibot/fixtures/`, `uibot/edge_fixtures.py` |
| real browser (Playwright) | phone and desktop: no horizontal scroll, controls on screen, plain words only, help opens, confirm before every write, accessibility scan (axe, serious/critical fail), 60-click seeded monkey, screenshots | `uibot/browser_bot.js` |
| visual regression | every tab (Findings, Trash, Actions, Space, Settings, Setup, About, History, Live) at phone and desktop width, clock pinned, motion off, vs committed baselines; >1 % pixel change, a missing picture or a missing baseline fails | `uibot/visual_diff.js`, `uibot/shots.js`, `uibot/baseline/` |
| phone persona (live browser) | on a 390 px touch screen in the simple view: search, Move to trash, yes, Undo; every control fully on screen and big enough for a thumb, no sideways scrolling | `uibot/browser_bot.js` (LIVE mode) |
| sign-in (real browser) | turn sign-in on and add a read-only account from Setup, then from a home-network address: wrong and right password, reload, Sign out, read-only login sees no action buttons and every change is refused in a plain sentence | `uibot/signin_bot.js` (run by `tests/e2e_stack.py`) |
| error-path personas (real browser) | Find subtitles with Bazarr switched off, Make AI subtitles with no speech-to-text provider, Run now twice: each must end in a plain sentence on the page; the fake stack's `/__world` switches services off | `uibot/error_paths_bot.js` (run by `tests/e2e_stack.py`) |
| guided first visit (U11) | a browser that has never seen the page gets the tour: three steps, each pointing at the real element (Today, one row, that row's buttons); Skip on every step; finished or skipped it stays away on the next load and, where storage is refused, for as long as the page is open; Show the tour again brings it back; Escape closes it and focus returns; it stays away during setup and the first audit, with an empty list, in the playground and the static demo, and gives a view-only account two steps. In a real browser at phone and desktop width: the ring sits on the element, the card is on screen and clear of it, the page behind cannot be pressed, Tab stays in the card, the ring's two lines contrast at least 3 to 1 in light and dark, and seen survives a real reload | `tourPersona()` in `uibot/ui_bot.js` and `uibot/browser_bot.js`; `uibot/first_run_bot.js` (after setup, never on top of it) |
| long-open page | the real page in jsdom with real timers, open across audits started from outside it: each shows up by itself, nothing waits for a click, memory and element count stay flat (also in every staged update) | `uibot/soak_bot.js` |
| sign-in rules | who may change things: with no password, only the home network, the tailnet or the Docker host (or, with `TRUST_PROXY_AUTH=1`, a proxy on a private address that sets `Remote-User`); with a password, a valid session, the container itself, or that proxy header | `tests/authz.py` |
| regressions | one replayable case per real incident, each asserting the fixed behaviour; every bug fix adds a case and none is ever deleted | `tests/regressions.py` |
| who may close a row | every kind of row has a maker, every place in `audit.py` that closes rows is listed with its reason, and a fix closes only the row it handled | `tests/row_owners.py` |
| rewrap | an MP4 saved with a .mkv name is rewrapped as Matroska by mkvmerge, nothing re-encoded; the new file is checked before the original goes to the trash, and a failure leaves the original untouched | `tests/remux.py` |
| shared lock | while Auditarr or Dedupearr changes a file, the other leaves it alone; the marker format is a contract, checked here and by Dedupearr's own tests | `tests/lock.py` |
| quiet hours | AI subtitles and speech checks wait inside `QUIET_HOURS` and while Plex is playing; a press on the page, a retry and subtitles for what someone is watching never wait; a held job runs by itself once the reason is gone | `tests/quiet_hours.py` |
| content check budget | a speech-to-text engine that never answers and an ffmpeg that hangs: the check ends within its budget, leaves nothing behind and says it took too long; a job that waits is shown as waiting, never as running | `tests/verify_budget.py` |
| status sentences | every status line on Today and About is in a table with the field it is derived from; each field is put in its other state and the line must show there and nowhere else, a new line in `audit.py` without a row fails, and the page's two all-clear sentences cannot show while something they speak about is wrong | `tests/status_sentences.py` |
| content check once per file | a file's content check runs once: every audit after that puts the verdict back on the row, the night does not queue it again and Tonight's plan agrees; a changed file is checked again, and a check that ran out of time waits 1, 3, then 7 days | `tests/verify_once.py` |
| deploy script | `rollback` finds the previous image, and `update` promotes the image that passed staging even when `:latest` moved meanwhile; both run the script's own lines against a fake docker | `tests/deploy_rollback.py`, `tests/deploy_promote.py` |
| detector fuzzing | thousands of random but plausible ffprobe results and arr records: no exception, only known check codes and severities, a plain sentence for every finding; one fixed seed and a new one every run | `tests/fuzz_detectors.py` |
| mutation check | breaks one detector on purpose and demands that the synthetic-media suite fails; every run checks that each mutant's line still exists, and one mutant runs per day (`all` runs every one) | `tests/mutation_check.py` |
| docs and demo site | every relative link in the README and the docs points at a file and heading that exist; this page names every test CI runs and no file that is gone, and quotes no counts that go stale; the static demo answers every request the page makes and has no link that only the running app can answer | `tests/docs_check.py` |
| end to end | a fake Sonarr/Radarr/Bazarr + synthetic media under `/data` + the real daemon: findings appear, Move to trash moves the file, Undo restores it, re-download sends the arr its commands, the import webhook flags a bad file within seconds, sign-in gates the page, secrets never leak, the built-in self-test passes, and the browser bot clicks the real page | `tests/e2e_stack.py`, `tests/mock_stack.py` |

Also on every push:

- `uibot/fuzz_ui.js`: hundreds of mangled API answers (missing fields, nulls, wrong types, huge strings) through the page with no JavaScript error allowed; a new seed every CI run.
- `uibot/found/`: states that broke the page once. When the fuzzer finds one, it saves that exact state there as a small JSON file (which answer, the changes made to the sample data, the error, the seed and mutations) and prints the `git add` line; CI uploads it as the `fuzz-found-cases` artifact. Every fuzzer run replays every saved case first and fails if one breaks the page again, so a find stays a permanent check even though the next run's seed fuzzes something else. `node fuzz_ui.js ../ui.html fixtures 0` replays only.
- `uibot/first_run_bot.js` (run by `tests/e2e_stack.py` against a second, blank daemon): a real browser does a first install end to end - Setup cards, Test, Save connections, reload, Find my apps, first audit.
- `uibot/lint_buttons.py` + the bot's final sweep: every button id and click hook on the page must be referenced by a bot, and the jsdom bot presses one button of each kind on every tab (confirms accepted, no JavaScript error allowed). Born from the Save-connections bug.
- The tour and the other bots: every other bot opens the page as a browser that has already seen the guided first visit (one line each that sets `auditarr.tour` in the browser's storage before the page loads), so the tour never covers what they test or photograph and no visual baseline changed. Two exceptions on purpose: the fuzzer leaves the tour open through every mangled state, and the first-install bot checks that the tour starts only after setup and the first audit.
- `uibot/lint_checks.py`: a bot check that compares a count with a fixed number fails CI unless the line says `// fixed:` and why; the `tidy` fixture (a clean library) runs the full check suite so nothing assumes mess.
- `tests/hardsub.py`: painted-subtitle detection on synthetic clips (lettering, nothing, a corner logo), verdict, cache and budget.
- `tests/fix_during_run.py`: a finding resolved while an audit runs stays resolved when the audit writes back (the self-test false alarm of 2026-11-11).
- `tests/fix_tries.py`: a fix button whose own check says the same afterwards is retired for that file only, the row says when it was tried and what to try next, and a changed file brings the button back (#49, the lesson of #48).
- `tests/sandbox_mode.py`: the playground locks (connections, hooks, update, passwords refused; Test only for the fake hosts; per-visitor write budget; the page is told it is a playground).
- `tests/lang_rule.py`: the default-track rule under both audio choices, other languages than English, and the per-title tag.
- `tests/settings_types.py`: every setting saved as text (as the UI does) must not break a planner, selector or summary; numeric settings may only be read through int()/float().
- The fake stack includes a Plex (`/plex/...`, token `test`): sections, a library built from the world's files, On Deck (`world["plex_ondeck"]`), sessions (`world["plex_sessions"]`), metadata and refresh; and Bazarr answers (episodes, history, providers) in the recorded shapes.
- `tests/shapes/` + `tests/shapes_check.py`: sanitised real answers (recorded with `scripts/record_shapes.py` inside a running container: `docker exec -i auditarr python3 - /config/shapes < scripts/record_shapes.py`, then copied into the repo). The fake arr objects are laid over these samples, so CI sees real field sets; the test fails if a recording carries an address, host, name or key, or if the fake loses a real field.
- `tests/subsync.py`: subtitle timing maths (cue parsing, offset estimate, verdict, file shift, which subtitle gets checked); the stack test runs a fake Whisper and a 3 s-late subtitle file through detection and Re-time.
- `tests/errors_log.py`: a crash inside a job keeps its traceback (errors.log, About → Recent errors, health count); the stack test fails if errors.log is not empty at the end.
- `tests/probe_lock.py`: while the audit reads files with ffprobe, the rest of the app can still write to the database; what was read before a stop is kept.
- `tests/log_kinds.py`: every run counts its own error and warning lines by kind (the same error on 40 files is one kind); About lists last night's kinds with the new ones marked, the morning message gets one line only for a new kind, and a crash inside the counting never reaches the run.
- `tests/watch_priority.py`: what someone is watching in Plex gets its subtitles first (Bazarr now, AI later, both at the head of the queue).

CI builds the image with the kinds the `NEW_KINDS` file declares baked into its `io.github.chrizantoz.new-kinds` label (`scripts/new-kinds.sh` reads the file and fails the build on anything that is not a kind code), and checks the label is there. Only after all of that does CI publish the image.

## 2. Before production (on the Docker host, `docs/auditarr-deploy.sh update`)

1. Pull `:latest`; stop if the digest is unchanged.
2. Start the candidate as a **staging** container on another port with a copy of the real database and `READ_ONLY=1`: every write to an arr, Bazarr, Plex or a media file is refused and counted (`guard_write` in `audit.py`), independent of the per-feature gates. Staging also runs with every nightly automation gate off and `JOBS=off`.
3. Let it run a full audit and its self-test.
4. Meanwhile a page stays open in the bot image (`soak_bot.js`, host network) through the staged audit and one more it starts from outside the page; a failure holds the release.
5. Judge: self-test green, run finished, total findings within 20 % of production, no check more than doubled (medium and above), no kind of finding appearing from nowhere or vanishing, zero write attempts. The one exception: kinds the image's `io.github.chrizantoz.new-kinds` label declares (from the `NEW_KINDS` file, see `CONTRIBUTING.md`) may appear, for that image only, and are named with their counts and a few files in the log and the update message. A held-back release names the files behind each new kind too. `tests/deploy_gate.py` runs this step against a fake docker.
6. **Promote** only then, the exact image that passed staging even if `:latest` moved meanwhile: wait until production is idle (`/health` reports `busy: 0`), recreate the container, remember the previous image for `rollback`.

## 3. Every night, in production

- `/api/selftest` after each run: API and detector checks. Buttons are only pressed on rows and a small test video the self-test makes itself in a temp folder (no Plex library covers it), and all of it is removed again; a setting it changes is put back as it was. `tests/selftest_safety.py` runs it on a temp library and fails if any press names a real row, Plex is asked to rescan, or a library file, row, `ignore.txt` or saved setting changes.
- The nightly bot report carries the bot's build and the page's build; About warns when the two differ (pull both images together).
- The jsdom bot against the live page (the `auditarr-uibot` image; it fetches the page from the running app unless one is mounted at `/app/ui.html`), result shown in the header chip and the History tab.
- Backup proof: the nightly SQLite backup is reopened and integrity-checked.
- Before any promotion, `auditarr-deploy.sh update` stages the new image read-only on a copy of the real database: its run must finish, the self-test and the UI bot must pass against the staged page, errors.log must be empty, nothing may be written, and no kind of problem may appear from nowhere or vanish compared with production.
- Every Sunday a **fault drill**: the production image is staged with Bazarr, Plex or Whisparr pointed at a dead port (rotating); the run must finish, report the outage as degraded, and write nothing. One week in five it is the **slow-service drill** instead: Sonarr behind a proxy that answers only after 200 s, so the run must give up on it in time (`docs/auditarr-deploy.sh drill 4`).
- A weekly **restore drill**: the newest nightly state backup is integrity-checked and booted in a throwaway container; the page must come up with its open findings and run history; a backup older than 48 h fails (`docs/auditarr-deploy.sh restore`).

## 4. Rules that made the difference

- **Tests must bite.** When CI's accessibility scan rejected a new theme twice, that was the harness doing its job. Assertions that cannot fail are decoration.
- **Prove writes, do not list them.** A read-only mode that counts attempts beats a checklist of feature gates: the next feature cannot forget to be on the list.
- **Compare per check, fail on increases.** Totals hide a detector that silently vanished or doubled; drops are usually fixes landing, so they are notes, not failures.
- **Real files, fake services.** ffmpeg can make a 30-second file with any defect you like in a second; a fake arr is a small HTTP server. Together they let the whole pipeline run on a CI runner.
- **Sanitize fixtures, then use them everywhere.** The same scrubbed snapshot feeds the bots, the edge worlds and the public demo.

## Running it locally

```bash
python tests/synthetic_media.py            # needs ffmpeg
python tests/plain_language.py && python tests/contract.py
python tests/docs_check.py                 # links, this page, the static demo
cd uibot && npm install && node ui_bot.js ../ui.html fixtures && cd ..   # versions pinned in uibot/package.json
cd uibot && npx playwright install chromium-headless-shell && node browser_bot.js ../ui.html fixtures && cd ..
sudo mkdir -p /data && sudo chown $USER /data && python tests/e2e_stack.py   # fake stack + real daemon + browser bot
```

CI installs ffmpeg and mkvtoolnix with `scripts/ci-media-tools.sh` (static ffmpeg from GitHub releases, mkvtoolnix copied out of the Debian image the container is built on) instead of Ubuntu's package mirrors, which stalled CI for an hour on 2026-11-11. Run it with `sudo` on any Debian or Ubuntu box that lacks the tools.
