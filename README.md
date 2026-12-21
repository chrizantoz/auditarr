# 🔍 Auditarr

![Auditarr - quality control for your media library](docs/banner.png)

[![CI](https://github.com/chrizantoz/auditarr/actions/workflows/ci.yml/badge.svg)](https://github.com/chrizantoz/auditarr/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/chrizantoz/auditarr?include_prereleases&label=release)](https://github.com/chrizantoz/auditarr/releases) [![licence](https://img.shields.io/badge/licence-GPL--3.0-blue)](LICENSE) [![runs on](https://img.shields.io/badge/runs%20on-Docker%20%7C%20Unraid%20%7C%20compose-2ea44f)](docs/INSTALL.md) [![demo](https://img.shields.io/badge/demo-try%20it-2ea44f)](https://auditarr-demo.chrizantoz.com) [![image](https://img.shields.io/badge/ghcr.io-chrizantoz%2Fauditarr-555)](https://github.com/chrizantoz/auditarr/pkgs/container/auditarr)

**Auditarr is a nightly quality-control bot for a self-hosted media library.** If you run the "arr" apps — **Sonarr** (TV), **Radarr** (movies), **Whisparr** (adult), **Sportarr** (sports), **Bazarr** (subtitles) — alongside **Plex**, Auditarr opens every media file, checks what is *actually* inside it against what those apps *believe* is there, quietly fixes the safe problems on its own, and leaves you one-click, undoable buttons for the rest.

Think of it as a librarian that walks the shelves each night: it finds the mislabeled, the broken, the wrong-language and the missing — then either fixes them or hands you a tidy to-do list.

- 🧪 **Try it in your browser:** **[auditarr-demo.chrizantoz.com](https://auditarr-demo.chrizantoz.com)** is the real app on fake shows and movies with real defects; every button works and it resets on the hour. A static preview with sample data also lives at https://chrizantoz.github.io/auditarr/.
- 📘 **New here? Start with the [User guide](docs/USER-GUIDE.md)** — a plain-language tour of the page and every button.
- 📋 **Everything it checks and every button it has:** [FEATURES.md](FEATURES.md)
- 📰 **What changed and when:** [CHANGELOG.md](CHANGELOG.md)
- 🗺️ **Where it is going:** [ROADMAP.md](ROADMAP.md) · 📦 **Installing step by step:** [docs/INSTALL.md](docs/INSTALL.md)

It is deliberately small: one Python file, one HTML page, a local SQLite file for its state, and no separate database server. It runs as a single Docker container.

## 🚧 Status

Beta. It works together with its companion [Dedupearr](https://github.com/chrizantoz/dedupearr): the two never change one file at the same moment, and one daily phone message covers both. Auditarr was built for one homelab (about 14,000 files across Sonarr, Radarr, Whisparr, Bazarr and Plex on Unraid) and then generalized: the Setup tab, the install docs and the test suites exist so that a second person can run it. Expect rough edges around setups that differ from that one (other players, other path layouts, no Plex). Issues with a copy of the Live tab's log lines are welcome.

## 🖼️ Screenshots

Taken by the test bot in CI from real (sanitised) data, so they are always current.

| Findings, dark | Findings, light |
|---|---|
| ![Findings in dark mode](docs/screenshots/findings-dark.png) | ![Findings in light mode](docs/screenshots/findings-light.png) |

| A small test library with one of each problem | On a phone |
|---|---|
| ![End-to-end test library](docs/screenshots/live-demo-dark.png) | ![Phone layout](docs/screenshots/phone-dark.png) |

## 🧭 How it works

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/how-it-works-1-dark.svg"><img src="docs/how-it-works-1.svg" alt="The nightly loop: Sonarr, Radarr, Bazarr, Plex and the files feed Auditarr, which lists, probes, checks, fixes what is safe and reports to the page and your phone." width="100%"></picture>

Every night it reads what the library *should* be from the arrs, reads what it *is* from the files, and every gap becomes a finding with a plain sentence. Safe fixes run on their own behind switches you control; anything it moves goes to a trash folder with a countdown and one-click Undo.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/how-it-works-2-dark.svg"><img src="docs/how-it-works-2.svg" alt="Every button is reversible: moved files wait in a trash folder with a countdown, can be put back any time, and re-downloads are tracked until a better copy arrives." width="100%"></picture>

The full picture, with the automation switches and where it runs: **[How Auditarr works](https://chrizantoz.github.io/auditarr/how-it-works.html)**.

## 🧰 What you'll need

- The arr apps and/or Plex you already run. You don't need all of them — Auditarr uses whichever it can reach.
- Your media visible to Auditarr at the **same path** the other apps use (mounted at `/data` below). If the paths differ, you can map them — see *Requirements*.
- About five minutes to fill in the `docker run` command below.

### Try it without installing

**[auditarr-demo.chrizantoz.com](https://auditarr-demo.chrizantoz.com)** runs the real app against a fake Sonarr, Radarr, Bazarr, Plex and Whisper on a handful of synthetic files with real defects. Every button works: move to the trash and undo, download a better copy, make AI subtitles, re-time subtitles, detect the language. Nothing is real, and it all resets on the hour.

## How it works in three steps

1. 🔗 **Connect** — start the container, open the page, paste your Sonarr / Radarr / Bazarr / Plex addresses and keys on the **Setup** tab and press *Test*.
2. 🌙 **It audits every night** — opens every file, finds what is wrong, fixes the safe things by itself, and sends you one morning message: *Needs you: …*
3. 🔘 **You press a button** — every problem has one plain-language sentence and one verb button (*Download a better copy*, *Make AI subtitles*, …). Everything is reversible from the **Trash** tab.

### What it runs on

Inside the container: Python 3.12 and its standard library, one Python package (`pyyaml`, to read Bazarr's config), `ffmpeg`/`ffprobe` and `mkvtoolnix`. No database server, no framework. The test bots need Node (CI uses 24) with `jsdom`, `playwright`, `axe-core`, `pixelmatch` and `pngjs` (see `uibot/package.json`); none of that ships in the app image.

## 🚀 Quick start (Docker)

🟧 **On Unraid:** open the **Apps** tab, search **Auditarr** and press **Install**. The template fills in the port, the config folder and the media path. Then open the Web UI and follow the **Setup** tab.

Everywhere else, the short way: run the container with your media mounted, open the page, and follow the **Setup** tab. It asks for the Sonarr, Radarr, Bazarr and Plex addresses and API keys, tests each one, shows which media folders it can see, and starts the first audit.

```bash
docker run -d --name auditarr --restart unless-stopped -p 3091:3091 \
  -e TZ=America/New_York -v /path/to/appdata/auditarr:/config -v /path/to/media:/data/media \
  ghcr.io/chrizantoz/auditarr:latest
```

Step-by-step for Unraid and docker compose, including where to find the keys: [docs/INSTALL.md](docs/INSTALL.md). A compose file is in [docs/docker-compose.yml](docs/docker-compose.yml), an Unraid template in [docs/unraid-template.xml](docs/unraid-template.xml).

The mounts below are the hands-off alternative: keys are read from the apps' own config files and nothing has to be typed.

```bash
docker run -d --name auditarr --restart unless-stopped -p 3091:3091 \
  -e TZ=America/New_York -e HOST_IP=192.168.1.10 -e RUN_AT=05:00 \
  -v /path/to/appdata/auditarr:/config \
  -v /path/to/media:/data \
  -v /path/to/sonarr/config.xml:/arr/sonarr.xml:ro \
  -v /path/to/radarr/config.xml:/arr/radarr.xml:ro \
  -v /path/to/bazarr/config/config.yaml:/arr/bazarr.yaml:ro \
  -v /path/to/plex/Preferences.xml:/arr/plex.xml:ro \
  ghcr.io/chrizantoz/auditarr:latest
```

Open `http://host:3091`. The **first run reads every file once** (roughly 25 minutes per 10,000 files) to learn your library; after that it only re-checks what changed, so nightly runs take a couple of minutes.

📁 **Requirements:** Auditarr, the arrs, Bazarr and Plex must all see the media at the same path (`/data` here). If they don't, add a mapping such as `PLEX_PATH_MAP=/data/media=/data`. API keys are picked up automatically from the read-only config files you mount above; or set them yourself (`SONARR_APIKEY`, etc.).

➕ **Optional extras:** Tautulli for watch stats (`-v /path/to/tautulli/config.ini:/arr/tautulli.ini:ro`, powers the **Space** tab), `NTFY_URL` (+ `NTFY_TOKEN_FILE`) for phone notifications, a Whisper (speech-to-text) server for the spoken-language and subtitle timing checks (**Settings → Whisper address**, or `WHISPER_URLS`; empty = Bazarr's own Whisper provider when it has one), a Docker socket proxy at `DOCKER_API` for live subtitle-generation progress, and `PAPERCLIP_*` to hand findings to an agent. An Unraid template is in `docs/unraid-template.xml`. With [Dedupearr](https://github.com/chrizantoz/dedupearr) next to it, set `DEDUPEARR_URL` and the daily message covers both apps.

## 💬 Help and community

- Unraid users: the [support thread on the Unraid forum](https://forums.unraid.net/topic/201247-support-auditarr-nightly-quality-control-for-your-sonarr-radarr-bazarr-plex-library/).
- Everyone: [GitHub Discussions](https://github.com/chrizantoz/auditarr/discussions) for questions and ideas, [Issues](https://github.com/chrizantoz/auditarr/issues) for bugs.

## 🔒 Who can open the page

Out of the box the page is open to your local network (handy at home). On the **Setup** tab, step 4 turns on a built-in sign-in: a user and password stored hashed in Auditarr's own database, a session cookie, and a plain login page. `/health` and the import webhook (token-protected) stay reachable for monitoring and for Sonarr/Radarr. Want no sign-in at home but one through your domain? Tick **No sign-in on my own network** under the password (or set `LOCAL_NO_LOGIN=1`): a browser on your network or tailnet that opens the address and port directly gets straight in, and anything arriving through a reverse proxy, tunnel or CDN is always asked. Leave it off if your router forwards the port straight to Auditarr: some routers make every outside visitor look like they are at home. If you already protect it with a reverse proxy that sets `Remote-User` (Authelia, Authentik), set `TRUST_PROXY_AUTH=1` and that header counts as a sign-in. Sonarr and Radarr cannot pass a sign-in page, so their import messages go to the address and port directly (`http://HOST_IP:3091`), or to `HOOK_URL` when you set one; Setup step 3 checks that the messages really arrive and says so when they do not. Forgot the password: start once with `AUTH_USER`, `AUTH_PASSWORD` and `AUTH_RESET=1`. A second, **read-only login** for family is one step further down the same page: it sees everything and can change nothing.

## 🛡️ Is it safe? (yes — nothing is deleted outright)

- **It starts cautious.** Every action that writes or deletes is a switch set to `off`, `dryrun` (show me what it *would* do, change nothing) or `on`. Out of the box, the two switches that take a file out of the library (`DEDUPE` and `REMEDIATE`) are `off` (the Unraid template starts `REMEDIATE` at `dryrun`, which only reports). The switches: `ARR_RESCAN`, `DEDUPE`, `REMEDIATE` (deleting re-downloads also needs `REMEDIATE_CONFIRM=I_UNDERSTAND_FILES_WILL_BE_DELETED`), `SUBTAG`, `AUTO_FIXHEADER`, `AUTO_VERIFY`, `TRACK_PREFS`, `PLEX_REFRESH`. (`JOBS=off` lets a container note the jobs it *would* run without running them — used for the staging copy.)
- **Never two hands on one file.** If you also run [Dedupearr](https://github.com/chrizantoz/dedupearr), the two apps share a lock: while one changes a file, the other leaves it alone and says why. It lives in a `.fix-locks` folder beside the trash folder (`LOCK_DIR`; both apps must see the same folder).
- **Nothing is deleted directly.** Files are moved to a Trash folder and only purged after a grace period: duplicates after 3 days (`TRASH_DAYS_DEDUPE`), re-downloads after 14 (`TRASH_DAYS`), archives after 30 (`TRASH_DAYS_ARCHIVE`). The **Trash tab restores anything with one click.**
- **It speaks up when Sonarr or Radarr deletes.** An app whose recycling bin is not set deletes for good; Today says so once a day and where to set it (Settings → Media Management → Recycling Bin). A "Got it" hides that line until the setting changes, and it never counts in "need you". When more than 50 files go between two audits, from one show or movie or from one app's titles together (a hundred movies deleted in Radarr), Today says so first thing the next morning, with the count and what the app's History says (`NIGHT_LOSS_FILES`, 0 = off). A title the app no longer lists is not called gone: its files are gone only if the app deleted them, and files that turned up in its folder since the audit before do not count. When most of a library goes at once (an app rebuilt or answering with an empty list), it is one line for the app, not a line per title. None of this is a row or a push of its own: it rides in one morning message, never at high priority.
- **Repairs are lossless.** When it fixes a broken file header or audio that's out of sync, it rebuilds the file without re-encoding (a "remux") and verifies the new copy before the original is swapped out.
- **Who can press the buttons:** with no password set, the web UI only accepts changes from your home network (10.x, 192.168.x), your tailnet (100.64.0.0/10), the machine itself or the Docker host, or (with `TRUST_PROXY_AUTH=1`) from a user your reverse proxy on a private address has already logged in (Authelia-style `Remote-User`). With a password, from a signed-in main account. `Remote-User` is believed only with `TRUST_PROXY_AUTH=1` and only from a private or loopback address (where your proxy sits), never from the internet; without that setting it counts for nothing (it used to let anyone press the buttons on a page with no password), so set it if you relied on your proxy's logins for that.
- **Only its own page can make changes.** A change sent by another website open in the same browser is refused, and a change must arrive as `Content-Type: application/json`, the way the page sends it (scripts too). If your reverse proxy changes the host name on the way in, set `PUBLIC_URL` to the address you open the page at. A copy started with `READ_ONLY=1` changes nothing, the trash included.

## ⚙️ Settings

The **About** tab shows the version you run, the newest release (checked once a day, chip in the header when there is one), and how to update. With an update hook (`UPDATE_HOOK_URL`, e.g. Watchtower's HTTP API) it also gets an **Update now** button.

Every option has a sensible default and can be changed on the **Settings tab** (saved in the database — no file editing needed). If the same option is set in more than one place, this is the order that wins: a one-off `?KEY=` in the URL → what you saved in the UI → the container's environment variable → the built-in default. The Settings tab shows you where each current value is coming from.

**Unknown files and folders you keep yourself.** Every night Auditarr walks the Sonarr and Radarr root folders and lists video files that no arr manages (*Unknown file*). If you keep a folder of your own inside a root folder (home videos, an anime folder you sort by hand), leave just that folder out instead of switching the check off: press **Skip this folder** on one of its rows, or list it under *Folders the check for unknown files leaves alone* on the Settings tab, or set `ORPHAN_SKIP` in the container's environment (full paths as Auditarr sees them, comma list: `ORPHAN_SKIP=/data/media/tv/Anime,/data/media/tv/Home Videos`). Nothing below a skipped folder is listed, or even walked, and its old rows close; every other folder is still checked. Setup and About say how many folders are skipped, and a folder that is not inside any root folder is flagged. Folders are matched exactly as written (capitals count, links are not followed). `ORPHAN_SCAN=0` (environment only) switches the walk off everywhere.

## 🧑‍💻 For developers

🧪 **Testing** (full write-up: [docs/TESTING.md](docs/TESTING.md))
- `GET /api/selftest` runs the in-container test suite (detector sampling + API checks on a test file it makes itself, never on your library); it also runs automatically after every nightly audit.
- `uibot/` is a headless browser bot (jsdom): `cd uibot && npm install jsdom && node ui_bot.js ../ui.html fixtures`, plus a real-browser run (`browser_bot.js`, Playwright). The published `ghcr.io/chrizantoz/auditarr-uibot` image is that bot packaged to run nightly against your own instance — **optional**; the app itself is `ghcr.io/chrizantoz/auditarr` alone.
- CI runs both on every push and publishes the images. `docs/auditarr-deploy.sh` stages a new image against a *copy* of the database before promoting it.

🗂️ **Project layout**

```
audit.py        the whole backend (checks, actions, scheduler, HTTP API)
ui.html         the whole UI
tests/          self-test, API smoke suites, diagnostics
uibot/          headless UI bot + Dockerfile + fixtures
docs/           install, user and testing guides, Unraid template, deploy/staging script
```

Built for a single homelab; shared as-is. Issues and ideas welcome.

## ☕ Support

Auditarr is free and stays free. If it saved you an evening, a tip helps pay for the GPU time and test hardware behind the next release.

[![GitHub Sponsors](https://img.shields.io/badge/GitHub%20Sponsors-%E2%99%A5%20sponsor-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/chrizantoz) [![Ko-fi](https://img.shields.io/badge/Ko--fi-tip%20the%20project-ff5e5b?logo=ko-fi&logoColor=white)](https://ko-fi.com/chrizantoz)

## 📄 License

GPL-3.0. Use it, change it, share it; anything you distribute based on it must stay open under the same terms. See [LICENSE](LICENSE).
