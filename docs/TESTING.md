# How Auditarr tests itself

A one-person project that moves other people's files has to be paranoid. This is the harness, in the order a change passes through it. Copy whatever is useful; everything here is plain Python, Node and shell.

- 🌐 **Public demo canary** (nightly on the owner's server): the page bot runs against both public demos through their public addresses and writes `demo-canary.json`; About shows the result.

## 1. On every push (GitHub Actions, `.github/workflows/ci.yml`)

| step | what it proves | file |
|---|---|---|
| compile + pyflakes | no syntax errors, no undefined names | `audit.py`, `tests/*.py` |
| synthetic media | 26 ffmpeg-generated files, each with one known defect (French audio, no audio, 10-bit, wrong length, duplicate, orphan…), must produce exactly the expected finding and severity | `tests/synthetic_media.py` |
| slow-service drill (host, weekly rotation) | Sonarr behind a 200 s latency proxy: the staged read-only run must finish within 25 minutes, report Sonarr as degraded and write nothing, proving the client timeouts work | `docs/auditarr-deploy.sh drill 4` |
| restore drill (host, weekly) | the newest nightly state backup is integrity-checked and booted in a throwaway container; the page must come up with its open findings and run history; a backup older than 48 h fails | `docs/auditarr-deploy.sh restore` |
| persona tasks (live browser) | three tasks a non-technical person would try, done only through the page against the live fake stack and judged by outcome: find out why an episode is missing, make AI subtitles for a whole show, ignore a finding; plus trash → Undo | `uibot/browser_bot.js` (LIVE mode, run by `tests/e2e_stack.py`) |
| performance budget | 10,000 files, 5,000 open findings, 2,000 actions seeded; report build, page state, Today, scores, plan and history must each finish within a fixed budget, the state payload under 12 MB, peak memory under 900 MB | `tests/perf_budget.py` |
| fake arr stack | `tests/mock_stack.py` is also published on its own as [arr-mock](https://github.com/chrizantoz/arr-mock) for other arr companion apps; keep the two in sync when the mock changes | `tests/mock_stack.py` |
| chaos in the fake stack | random 500s, slow answers and Radarr dropping connections mid-run: the audit ends degraded (not crashed), keeps the vanished app's findings open, makes no writes, and the next run is clean again | `tests/e2e_chaos.py` |
| golden digest | the morning push pinned word for word from a fixed world, delivered to a mock ntfy with title, priority and a link into the page; a 'working' row must stay out of Needs you | `tests/golden_digest.py` (`--update` re-pins) |
| plain-language guard | 19 pinned sentences; every check name, sentence and button label is code-free, jargon-free, short, and ends in a full stop; the guided first visit's three steps are pinned word for word and held to the same rules, two sentences each | `tests/plain_language.py` |
| stuck downloads (F16) | which queue entries count as stuck (days, failed, stalled, not imported; a season pack is one row), indexer warnings, plain sentences, and **Take off the queue**: one DELETE with `removeFromClient=false&blocklist=false`, nothing else sent, refused in read-only mode, the row closes only once the app no longer lists the download | `tests/stuck_downloads.py` |
| folder order | one fake library and trash, read twice: every folder listed A to Z, then Z to A (ext4, btrfs and XFS list the same folder in different orders). Unmanaged and duplicate files, which subtitle file is "the" subtitle of a video, the subtitle languages next to it, which videos had a subtitle change lately, and the Trash list with its totals must come out the same | `tests/scan_order.py` |
| contract | every action the page can send exists in the backend, has a confirm sentence and a label; every API path the page calls exists | `tests/contract.py` |
| jsdom bot | 46 checks against sanitized fixtures from a real library, plus five edge worlds (empty, 2000-finding show, every service down, API errors, fresh install) | `uibot/ui_bot.js`, `uibot/fixtures/`, `uibot/edge_fixtures.py` |
| real browser (Playwright) | phone and desktop: no horizontal scroll, controls on screen, plain words only, help opens, confirm before every write, accessibility scan (axe, serious/critical fail), 60-click seeded monkey, screenshots | `uibot/browser_bot.js` |
| visual regression | every tab (Findings, Trash, Actions, Space, Settings, Setup, About, History, Live) at phone and desktop width, clock pinned, motion off, vs committed baselines; >1 % pixel change, a missing picture or a missing baseline fails | `uibot/visual_diff.js`, `uibot/shots.js`, `uibot/baseline/` |
| phone persona (live browser) | on a 390 px touch screen in the simple view: search, Move to trash, yes, Undo; every control fully on screen and big enough for a thumb, no sideways scrolling | `uibot/browser_bot.js` (LIVE mode) |
| sign-in (real browser) | turn sign-in on and add a read-only account from Setup, then from a home-network address: wrong and right password, reload, Sign out, read-only login sees no action buttons and every change is refused in a plain sentence | `uibot/signin_bot.js` (run by `tests/e2e_stack.py`) |
| error-path personas (real browser) | Find subtitles with Bazarr switched off, Make AI subtitles with no speech-to-text provider, Run now twice: each must end in a plain sentence on the page; the fake stack's `/__world` switches services off | `uibot/error_paths_bot.js` (run by `tests/e2e_stack.py`) |
| guided first visit (U11) | a browser that has never seen the page gets the tour: three steps, each pointing at the real element (Today, one row, that row's buttons); Skip on every step; finished or skipped it stays away on the next load and, where storage is refused, for as long as the page is open; Show the tour again brings it back; Escape closes it and focus returns; it stays away during setup and the first audit, with an empty list, in the playground and the static demo, and gives a view-only account two steps. In a real browser at phone and desktop width: the ring sits on the element, the card is on screen and clear of it, the page behind cannot be pressed, Tab stays in the card, the ring's two lines contrast at least 3 to 1 in light and dark, and seen survives a real reload | `tourPersona()` in `uibot/ui_bot.js` and `uibot/browser_bot.js`; `uibot/first_run_bot.js` (after setup, never on top of it) |
| long-open page | the real page in jsdom with real timers, open across audits started from outside it: each shows up by itself, nothing waits for a click, memory and element count stay flat (also in every staged update) | `uibot/soak_bot.js` |
| end to end | a fake Sonarr/Radarr/Bazarr + synthetic media under `/data` + the real daemon: findings appear, Move to trash moves the file, Undo restores it, re-download sends the arr its commands, the import webhook flags a bad file within seconds, sign-in gates the page, secrets never leak, the built-in self-test passes, and the browser bot clicks the real page | `tests/e2e_stack.py`, `tests/mock_stack.py` |

Only after all of that does CI publish the image.

## 2. Before production (on the Docker host, `docs/auditarr-deploy.sh update`)

1. Pull `:latest`; stop if the digest is unchanged.
2. Start the candidate as a **staging** container on another port with a copy of the real database and `READ_ONLY=1`: every write to an arr, Bazarr, Plex or a media file is refused and counted (`guard_write` in `audit.py`), independent of the per-feature gates. Staging also runs with every nightly automation gate off and `JOBS=off`.
3. Let it run a full audit and its self-test.
4. Meanwhile a page stays open in the bot image (`soak_bot.js`, host network) through the staged audit and one more it starts from outside the page; a failure holds the release.
5. Judge: self-test green, run finished, total findings within 20 % of production, no check more than doubled (medium and above), no kind of finding appearing from nowhere or vanishing, zero write attempts. The one exception: kinds the image's `io.github.chrizantoz.new-kinds` label declares (from the `NEW_KINDS` file, see `CONTRIBUTING.md`) may appear, for that image only, and are named with their counts and a few files in the log and the update message. A held-back release names the files behind each new kind too. `tests/deploy_gate.py` runs this step against a fake docker.
6. **Promote** only then: wait until production is idle (`/health` reports `busy: 0`), recreate the container, remember the previous image for `rollback`.

## 3. Every night, in production

- `/api/selftest` after each run: API and detector checks. Buttons are only pressed on rows and a small test video the self-test makes itself in a temp folder (no Plex library covers it), and all of it is removed again; a setting it changes is put back as it was. `tests/selftest_safety.py` runs it on a temp library and fails if any press names a real row, Plex is asked to rescan, or a library file, row, `ignore.txt` or saved setting changes.
- `uibot/fuzz_ui.js`: hundreds of mangled API answers (missing fields, nulls, wrong types, huge strings) through the page with no JavaScript error allowed; a new seed every CI run.
- `uibot/first_run_bot.js` (run by `tests/e2e_stack.py` against a second, blank daemon): a real browser does a first install end to end - Setup cards, Test, Save connections, reload, Find my apps, first audit.
- `uibot/lint_buttons.py` + the bot's final sweep: every button id and click hook on the page must be referenced by a bot, and the jsdom bot presses one button of each kind on every tab (confirms accepted, no JavaScript error allowed). Born from the Save-connections bug.
- The tour and the other bots: every other bot opens the page as a browser that has already seen the guided first visit (one line each that sets `auditarr.tour` in the browser's storage before the page loads), so the tour never covers what they test or photograph and no visual baseline changed. Two exceptions on purpose: the fuzzer leaves the tour open through every mangled state, and the first-install bot checks that the tour starts only after setup and the first audit.
- `uibot/lint_checks.py`: a bot check that compares a count with a fixed number fails CI unless the line says `// fixed:` and why; the `tidy` fixture (a clean library) runs the full check suite so nothing assumes mess.
- `tests/hardsub.py`: painted-subtitle detection on synthetic clips (lettering, nothing, a corner logo), verdict, cache and budget.
- `tests/fix_during_run.py`: a finding resolved while an audit runs stays resolved when the audit writes back (the self-test false alarm of 2026-11-11).
- `tests/sandbox_mode.py`: the playground locks (connections, hooks, update, passwords refused; Test only for the fake hosts; per-visitor write budget; the page is told it is a playground).
- `tests/lang_rule.py`: the default-track rule under both audio choices, other languages than English, and the per-title tag.
- `tests/settings_types.py`: every setting saved as text (as the UI does) must not break a planner, selector or summary; numeric settings may only be read through int()/float().
- The fake stack includes a Plex (`/plex/...`, token `test`): sections, a library built from the world's files, On Deck (`world["plex_ondeck"]`), sessions (`world["plex_sessions"]`), metadata and refresh; and Bazarr answers (episodes, history, providers) in the recorded shapes.
- `tests/shapes/` + `tests/shapes_check.py`: sanitised real answers (recorded with `scripts/record_shapes.py` inside a running container: `docker exec -i media-audit python3 - /config/shapes < scripts/record_shapes.py`, then copied into the repo). The fake arr objects are laid over these samples, so CI sees real field sets; the test fails if a recording carries an address, host, name or key, or if the fake loses a real field.
- `tests/subsync.py`: subtitle timing maths (cue parsing, offset estimate, verdict, file shift, which subtitle gets checked); the stack test runs a fake Whisper and a 3 s-late subtitle file through detection and Re-time.
- `tests/errors_log.py`: a crash inside a job keeps its traceback (errors.log, About → Recent errors, health count); the stack test fails if errors.log is not empty at the end.
- `tests/watch_priority.py`: what someone is watching in Plex gets its subtitles first (Bazarr now, AI later, both at the head of the queue).
- The nightly bot report carries the bot's build and the page's build; About warns when the two differ (pull both images together).
- The jsdom bot against the live page (the `auditarr-uibot` image; it fetches the page from the running app unless one is mounted at `/app/ui.html`), result shown in the header chip and the History tab.
- Backup proof: the nightly SQLite backup is reopened and integrity-checked.
- Before any promotion, `auditarr-deploy.sh update` stages the new image read-only on a copy of the real database: its run must finish, the self-test and the UI bot must pass against the staged page, errors.log must be empty, nothing may be written, and no kind of problem may appear from nowhere or vanish compared with production.
- Every Sunday a **fault drill**: the production image is staged with Bazarr, Plex or Whisparr pointed at a dead port (rotating); the run must finish, report the outage as degraded, and write nothing.

## 4. Rules that made the difference

- **Tests must bite.** When CI's accessibility scan rejected a new theme twice, that was the harness doing its job. Assertions that cannot fail are decoration.
- **Prove writes, do not list them.** A read-only mode that counts attempts beats a checklist of feature gates: the next feature cannot forget to be on the list.
- **Compare per check, fail on increases.** Totals hide a detector that silently vanished or doubled; drops are usually fixes landing, so they are notes, not failures.
- **Real files, fake services.** ffmpeg can make a 30-second file with any defect you like in a second; a fake arr is a 150-line HTTP server. Together they let the whole pipeline run on a CI runner.
- **Sanitize fixtures, then use them everywhere.** The same scrubbed snapshot feeds the bots, the edge worlds and the public demo.

## Running it locally

```bash
python tests/synthetic_media.py            # needs ffmpeg
python tests/plain_language.py && python tests/contract.py
cd uibot && npm install jsdom@24.1.3 && node ui_bot.js ../ui.html fixtures && cd ..
cd uibot && npm install playwright@1.49.1 axe-core@4.10.2 && npx playwright install chromium-headless-shell && node browser_bot.js ../ui.html fixtures && cd ..
sudo mkdir -p /data && sudo chown $USER /data && python tests/e2e_stack.py   # fake stack + real daemon + browser bot
```

CI installs ffmpeg and mkvtoolnix with `scripts/ci-media-tools.sh` (static ffmpeg from GitHub releases, mkvtoolnix copied out of the Debian image the container is built on) instead of Ubuntu's package mirrors, which stalled CI for an hour on 2026-11-11. Run it with `sudo` on any Debian or Ubuntu box that lacks the tools.
