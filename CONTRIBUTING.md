# Contributing to Auditarr

Thanks for looking under the hood. Auditarr is small on purpose: one Python file, one HTML page, a SQLite file, and a test harness that is bigger than the app. Here is how to work on it without breaking the promises it makes to the people who run it.

## 🧭 The two rules

1. **Nothing is ever deleted and every button is reversible.** A change that moves or rewrites a file goes through the trash and must verify its result. If you add an action, add its undo.
2. **Plain language first.** Every check gets a name a non-technical person understands, every finding one sentence that says what is wrong and what fixes it, every button a verb. Codes, paths and setting names belong in tooltips or the Advanced view. CI enforces this (`tests/plain_language.py`).

## 🗂️ Where things live

| what | where |
|---|---|
| the whole backend: checks, actions, scheduler, HTTP API | `audit.py` |
| the whole page | `ui.html` |
| plain names and sentences | `CHECK_NAMES`, `SEV_NAMES`, `plain_sentence()` in `audit.py`; button labels in the `BTN` map in `ui.html` |
| tests | `tests/` (see `docs/TESTING.md` for what each one proves) |
| UI bots and fixtures | `uibot/` |
| docs for users | `docs/USER-GUIDE.md`, `docs/INSTALL.md` |
| roadmap | `ROADMAP.md` (pick an unticked item or open an issue first for anything bigger) |

## 🧪 Before you open a pull request

```bash
pip install -r requirements.txt && cd uibot && npm install && cd ..
python tests/synthetic_media.py          # detectors on ffmpeg-made files (needs ffmpeg)
python tests/plain_language.py && python tests/contract.py && python tests/regressions.py
cd uibot && node ui_bot.js ../ui.html fixtures && cd ..
sudo mkdir -p /data && sudo chown $USER /data && python tests/e2e_stack.py   # fake arr stack + real daemon
```

CI runs all of that plus a Playwright browser pass, an accessibility scan, visual regression, a fuzzer and a mutation check. A pull request needs the `test` job green; the maintainer merges with squash or a merge commit.

## ✍️ Adding a check

1. Detect it in `check()` with a code, a severity and a technical detail string.
2. Give it a plain name in `CHECK_NAMES` and a sentence in `plain_sentence()`.
3. Add a synthetic case to `tests/synthetic_media.py` that produces it, and a golden sentence to `tests/plain_language.py`.
4. If it needs a button, add the action to `ui_act()`, the label to `BTN`, the confirm text to the click handler, and a row to the user guide. `tests/contract.py` fails if any of those is missing.
5. Describe it in `FEATURES.md` and `CHANGELOG.md`.
6. If the check will find something on libraries that run today, add its code to `NEW_KINDS` (one code per line) in the same pull request. See below.

## 🆕 A release that adds a kind of finding (`NEW_KINDS`)

Before a new image goes live, the staged update (`docs/auditarr-deploy.sh update`) runs it on a copy of the database and compares its findings with production's. A kind of finding that production never had, appearing 5 or more times (or 20 or more, under the "new noise" rule), holds the release back: usually that is a detector gone wrong, not a library that changed overnight.

When the new kind is the point of the change, say so:

1. Put its code (as in `CHECK_NAMES`) in the `NEW_KINDS` file at the top of the repository, one per line; `#` starts a comment. CI fails if a line is not a code or names a check `CHECK_NAMES` does not have.
2. CI writes the list into the image as the label `io.github.chrizantoz.new-kinds`. The staged update reads that label from the very image it staged, never from a tag or another image, and lets only those kinds appear from nowhere. They are still named in the log and in the update message, with their count and a few of their files, so a person can look. Any other new kind, a kind that vanishes, a check that doubles where production already has it, and a total that swings by more than 20 % still hold the release.
3. Once an update with the new kind is live, production has the kind and the declaration no longer matters: empty `NEW_KINDS` again in the next pull request. Leaving it filled would let the same kind come back unchecked one day, after production had none of it again.

An image without the label (built by hand, or before this rule existed) gets the strict rule for every kind.

## 🐞 When a bug is found

Every bug found in the wild produces three things in the same commit: the fix; a check in the test bots that would have caught it (a bot check, a fuzz or chaos case, a mutant, or a browser persona), so that class of bug cannot come back; and an issue on the board for any feature, wording, design or bot improvement the debugging revealed, even when it is not done now.

## 🐛 Reporting problems

Use the issue templates. For anything security-related, use the private report on the Security tab instead of an issue.

## 📄 Licence

GPL-3.0. By contributing you agree your changes are licensed the same way.

## 🚀 Releasing

`scripts/release.sh vX.Y.Z` runs the whole checklist (checks, notes from the changelog, baselines, tag, GitHub release, boot check). `docs/RELEASING.md` explains each step.
