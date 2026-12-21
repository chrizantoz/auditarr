# 📘 Auditarr user guide

A plain-language tour: what the app does, what you see on the page, and what every button does. No coding needed. If you only read one section, read **Your daily routine**.

## 🔍 What Auditarr does

Every night it opens every video file your Sonarr, Radarr and Whisparr manage and checks what is really inside: audio language, subtitles, runtime, picture format, whether Plex can see it, whether the file even exists. Anything that looks wrong becomes a **finding**. Many findings it fixes on its own with safe, reversible steps. The rest wait for you on the Findings tab with one-click buttons.

Nothing is ever deleted. Any file Auditarr moves goes to a **trash folder** first and can be restored with one click for days or weeks.

## ☕ Your daily routine

1. 📱 You get one push notification in the morning: **"Needs you: …"** and **"Night did: …"**. If it says *Needs you: nothing*, you are done.
2. 👀 If something needs you, open the page. The **Today** panel at the top of Findings repeats the push with buttons.
3. 🔘 Click the button the row suggests, or **Ignore** if you do not care. That is all.

## 🚦 Reading a finding

Each row is one file (or one missing episode) with a coloured chip:

| chip | meaning | what to do |
|---|---|---|
| 🔴 **Won't play** (critical) | the file cannot play at all: no audio, no video, unreadable | Download a better copy |
| 🟠 **Wrong** (high) | wrong content or wrong language, you would notice when pressing play | read the sentence, usually Download a better copy or "xxx is correct" |
| 🟡 **Waiting** (medium) | a real gap that is being worked on: no subtitles yet, episode not downloaded yet | normally nothing, it clears by itself |
| 🟢 **FYI** (low) | information, taste, or compatibility notes | Ignore the whole group if you do not care |

Each row has one plain sentence that says what is wrong and what fixes it. A small **details** link underneath opens the technical text and the file path. A sentence starting with "Checked:" is the result of an automatic content check.

Click a title to open its row. The **Plex ▶** link opens the item in Plex so you can test it in a few seconds. The **Sonarr/Radarr** link opens the show in its arr.

## 🔗 The Setup tab (first time only)

Three steps. **1 Connect your apps**: press **Find my apps** and Auditarr looks for Sonarr, Radarr, Whisparr, Bazarr and Plex on your server's Docker network and LAN; press **Use this** next to what it found. Or paste each app's address and API key (Sonarr and Radarr: Settings → General; Plex: the X-Plex-Token from any item's XML) and press **Test**; green means Auditarr can talk to it. Keys are kept in Auditarr's own database and shown masked afterwards. **2 Media folders**: the folders your apps use must be visible inside the Auditarr container at the same path; the page tells you which are and which are not. **3 Instant checks on import** (optional): press **Connect** per app and Sonarr/Radarr will tell Auditarr about every import, so a bad download is flagged within a minute instead of at night. The page also checks that those messages really arrive. If the address leads to a sign-in page (a reverse proxy with a login in front of Auditarr), it says **messages do not arrive** and why: type an address the apps can open directly into **Hook address**, such as your server's own address and port (`http://192.168.1.10:3091`), press **Save address**, then **Connect** again for each app. **4 Your players**: tick what you watch on; compatibility notes then say which player needs a transcode, or vanish. **5 Protect the page**: set a user and password and the page asks for a sign-in from then on (a **Sign out** button appears in the top bar). Tick **No sign-in on my own network** and only visits through your domain or a reverse proxy are asked; at home, on the address and port, the page just opens. Leave it off if your router forwards the port straight to Auditarr instead of going through a reverse proxy or tunnel: some routers make every outside visitor look like they are at home. **5 First audit**: one button; the page follows it phase by phase, and **Today** says how far it is in words ("checked 1,200 of 14,000 · about 18 minutes left"). Not sure yet? **Try one show** checks a single show first, in about two minutes: type its title as Sonarr writes it, or leave the box empty and Auditarr picks one of about twenty episodes. What it finds is listed on Findings; nothing in your library is changed and the first audit is still yours to start. After that the audit runs nightly on its own and you live on the Findings tab.

## 🗂️ The tabs

- 🩺 **Findings**: everything open, grouped by show or by kind of problem. The Today panel (Needs you · Done overnight · Tonight's plan) and the AI-subtitles tool live here.
- 🗑️ **Trash**: files Auditarr moved aside, with a **restore** button each and the date they purge for good.
- 📜 **Actions**: a log of everything done, by Auditarr or by you, plus the **Background jobs** list (what is being searched, transcribed or verified right now) and the **re-grab tracker** (did the replacement arrive, and was it better).
- 💽 **Space**: seasons everyone has finished watching and nobody has touched in months, with their size, and seasons nobody has ever watched. **archive** unmonitors them in the arr and moves the files to the trash with a 30-day grace period.
- 📈 **History**: one line per nightly run, the self-test results, library health over time, and **Flaky connections**: services that failed once and recovered. A few is normal; the same one every night is worth a look.
- ⚙️ **Settings**: switches for what Auditarr may do by itself, in plain words (Off / Only report / On). Change, **Save changes**, done. Advanced view shows every knob with its environment name.
- 📡 **Live**: the running audit's progress and the last log lines.
- ℹ️ **About**: version and build, newest release, what it runs in, tools found, database size, uptime, and **Check for updates**. An **Update now** button appears when the host offers an update hook; otherwise it tells you how to update where you installed it.

## 🏷️ The chips in the header

- 💚 **health**: green when the last run finished recently and worked.
- 🧪 **tests**: green when the built-in self-test and the browser bot passed last night.
- ⏳ **working …**: how many background jobs are running and for how long.
- 🤖 **AI subtitles now**: which episode is being transcribed, percent done and the estimated time left.
- 🖥️ **AI engine**: which machine is doing the transcribing. "desktop GPU" is fast (a minute an episode), "server CPU" is the fallback (about twelve minutes an episode).

## 🔎 Filters above the list

**group by** check or show · **library** Anime / TV / Movies / XXX · **check** one kind of finding · **app** Sonarr, Radarr, Whisparr, disk · **search** title, detail or path. Groups you open stay open while the page refreshes.

## 🔘 Buttons on a row

| button | what it does | undo |
|---|---|---|
| 🙈 **Ignore** | hides this one finding for good | delete its line in `ignore.txt` |
| 🔁 **Download a better copy** | moves the file to the trash and tells the arr to download a replacement. Tracked: if nothing arrives in 4 days the original comes back by itself. If the app does not answer on the night the 4 days are over, nothing is put back that night: the Actions tab and Today say "waiting on Sonarr" (or whichever app), the original stays in the trash however long that takes, and the next audit asks again. If the app is not set up in Auditarr on that audit, nobody can ask it: the row says "waiting on Whisparr: it is not set up in Auditarr right now" (or whichever app). If it is still not set up on an audit the next day (20 hours or more after the first audit that missed it), the re-download is given up and says so, nothing is put back or deleted, and the original stays in the trash until its clean-up date | **Undo** in the toast, or Trash → Put back |
| 🗑️ **Move to trash** | same, for files no arr manages (duplicates, unknown files, samples) | Undo, or Trash → Put back |
| 📁 **Skip this folder** | on an unknown file inside a folder of your own (home videos, an anime folder you sort by hand): asks first, naming the exact folder (the top folder just below the root folder) and how many rows it takes away, then the check for unknown files stops looking there. Those rows leave the list at once; every other folder is still checked. Not offered for a file straight in a root folder, or inside a folder an arr lists | **Undo** in the message, or take the folder off *Folders the check for unknown files leaves alone* in Settings |
| 🏷️ **Set audio language** | the audio really is English (or whatever) but the file says "unknown": writes the correct label. No re-download | the old label is in the Actions log |
| 💬 **Label subtitle tracks** | reads an unlabelled subtitle track, works out its language and labels it | same |
| ✅ **xxx is correct** | tells Auditarr this show is supposed to be in that language (a Filipino drama, a Korean show). Clears every language finding for the show and stops future ones | remove the `audit-lang-xxx` tag on the show in Sonarr/Radarr |
| 🔎 **Find subtitles** | asks Bazarr to search for subtitles right now | — |
| 🤖 **Make AI subtitles** | Whisper listens to the audio and writes English subtitles. About a minute on the GPU; progress shows in the header | delete the `.en.srt` next to the file |
| 📦 **Rewrap the file** | the video is an MP4 file under a .mkv name, so its default audio and subtitles cannot be set and some players misread it. Puts the same video, audio and subtitles in a real Matroska file, nothing re-encoded | Trash → Put back |
| ⏱️ **Fix the time bar** | the file claims the wrong length, so players show a wrong time bar. Rewrites the container losslessly | Undo, or Trash → Put back |
| 🎚️ **Fix audio delay** | audio starts late: removes the delay losslessly. Hidden when the delay is intentional | Undo, or Trash → Put back |
| ⏳ **Being fixed now** *(box above the findings)* | files a button was pressed for, or a job is running or waiting for (AI subtitles, a subtitle search, a timing or content check). They leave the list at once, show what is happening and since when, and leave the box by themselves when the job lands - fixed, or back in the list with what is left. If the job gives up, the row comes back. | — |
| 🧐 **Check the episode** / **Check the movie** | compares the dialogue with the neighbouring episodes and the TVDB descriptions (for a movie: with its synopsis) and says whether this really is what it claims to be. The result replaces the sentence on the row | **Check again** runs it again |
| 🔍 **Search now** | for a missing episode or movie: asks the arr to search right now | — |
| 📥 **Take off the queue** | for a download stuck in Sonarr's or Radarr's queue (not finishing for days, failed, or finished but never brought into the library): the app stops waiting for it and forgets it. **Nothing is deleted**: the download stays in your download client, untouched and not blocklisted. The next audit lists the episode or movie as missing, with **Search now** | the files are still in the download client: the app's Manual Import can bring them in, or remove them in the client yourself if you do not want them |
| 📺 **Refresh in Plex** | asks Plex to rescan that folder. On a "not in Plex" row, Auditarr then looks again after about 1½, 4 and 10 minutes: the row closes once Plex lists the file, or Actions says it still does not. **Rescan the folder** does the same with the arr | — |
| 📦 **Archive** (Space tab) | unmonitor the season and move it to the trash with a 30-day grace period | Trash → Put back within 30 days |

Every button asks **"sure?"** inline before it does anything. Hover a button to see the technical name it had before (re-grab, fix tag, ...).

## 🎛️ Simple and Advanced view

The page starts in **Simple** view: plain names, one sentence per finding, the technical tabs (History, Live) hidden, and only the settings most people touch. The **Advanced** button in the top bar shows everything: check codes, file paths, every setting with its environment name, and the "Tonight's plan" gate list. The choice is remembered per browser.

## ❓ Help inside the page

Every section has a **?** button that explains it in a few sentences and links here.

👋 **The guided first visit.** The first time you open the page in a browser (after setup, once the first audit has listed something), three short steps show you the **Today** panel, one row and its buttons. **Skip the tour** or Escape closes it, and it does not come back by itself. To see it again, press any **?** and then **Show the tour again**.

## 🧰 Buttons on a group header

- **Ignore "…" everywhere ×N**: silence that kind of finding for every title. One line in `ignore.txt`, easy to undo. Use it for FYI groups you do not care about.
- **Ignore "…" here ×N** (grouped by show): silence that kind of finding for this show only.
- **Search all missing ×N** (grouped by show): one search command to the arr for every missing episode or movie of that title.
- **Skip "…" ×N** (Unknown file rows): when several unknown files sit in the same folder of your own, skips that folder in one press. Same question and same undo as **Skip this folder** on a row.
- The other group buttons are the row buttons applied to every matching file in the group (Download a better copy ×12, Find subtitles ×5, ...).

## 🛠️ The Tools box

- **AI subs for a show / season / movie**: type the title as it appears in Sonarr or Radarr, optionally a season, press **queue**. Every episode goes through Whisper, one after another. Watch progress in the header or on the Actions tab.
- **Run now**: start a full audit immediately instead of waiting for tonight.
- **run API self-test now**: checks that every button and API still works. Takes about a minute.

## 🩺 What the common checks mean

| check | plain words |
|---|---|
| WRONG_LANGUAGE | the audio is not in the language the arr expects. Low when the whole season agrees (the show is simply in that language) |
| DUB_ONLY | an anime with only the English dub, no Japanese track |
| NO_SUBS | no subtitles anywhere, and Bazarr is still looking |
| UND_AUDIO_NO_SUBS | the audio has no language label and there are no subtitles, so nothing can tell what it is |
| FILE_GONE | it had a file on the last run and has none now. Something removed or hid it: the app's History says what ("missing from disk"), and **Search now** downloads it again. A whole folder gone is one row, for the files that went on the same night: files that go from that folder on a later night get a row of their own, also when you ignored the first one. So do files found gone by a second audit on the same day, once you ignored that day's row |
| MISSING_EPISODE / MOVIE / SCENE | released a while ago, monitored, but no file yet. The detail shows what the arr has tried |
| RUNTIME_SHORT / RUNTIME_LONG | much shorter or longer than TVDB says. Short usually means a truncated file, long is usually an extended cut or ads |
| TITLE_MISMATCH | the title embedded in the file is a different episode's name |
| DUPLICATE_VIDEO | two files for the same episode in one folder |
| ORPHAN_FILE | a video on disk that no arr knows about. If it sits inside a folder an arr lists, the row says so, offers **Rescan the folder** first and never joins a group-wide Move to trash. A folder of your own inside a root folder can be left out with **Skip this folder** (setting `ORPHAN_SKIP`) |
| BAD_DURATION_HEADER | the file claims a wrong length, players show the wrong time bar |
| AUDIO_OFFSET | the audio starts late; often intentional (a cold open), then fix sync is hidden |
| PLEX_MISSING | the file exists but Plex does not list it |
| HI10P / AV1 / INTERLACED / TRUEHD_ONLY / DV_PROFILE5 | compatibility notes: 10-bit H.264 (anime standard), AV1 video, interlaced video, lossless-only audio, Dolby Vision without a fallback. Some players need a transcode |

## 🌙 What runs by itself every night

- Re-checks every file that changed and every open finding.
- Repairs lying headers, labels unlabelled subtitle tracks, sets the default audio and subtitle tracks (anime: Japanese audio with English subs; everything else: English audio) in the files and in Plex.
- Runs the content check on new runtime and title findings and silences the ones that turn out fine.
- When Bazarr has found no subtitles for 3 days, queues AI subtitles (up to 10 a night).
- When a whole season is consistently in one language, accepts that language for the show.
- Re-grabs files that are truly broken, if **REMEDIATE** is on: only high findings of the kinds listed in `REMEDIATE_CHECKS`, only after the finding has survived two nights, at most 5 a night, and each item only once. The file goes to the trash first.
- Learns from re-grabs: if the replacement shows the same finding, two releases agree and the finding drops to low.
- Moves a half-made copy that a stopped repair left beside a file (a restart in the middle of a fix) to the trash, once nothing has touched it for 6 hours.
- Reconciles with Plex, checks that tracked re-grabs arrived, backs up its own database, runs its self-test, sends the digest.

## 💬 Frequently asked

**I ignored something and it is back.** Ignore hides the exact finding. If the file was replaced, the new file is a new finding. Use **ignore CHECK everywhere** or the per-show ignore if you never want to see that kind.

**How do I know AI subtitles are working?** The header chip shows the current episode and percent. The Actions tab shows the queue under Background jobs and the result ("subtitle landed after 1.8 min") when it finishes.

**What if Bazarr finds real subtitles while AI ones are being made?** The real ones win. Right before AI subtitles are written, Auditarr looks at the folder and at Bazarr's history. If subtitles arrived since the job was queued, it keeps them and adds no AI ones. If Bazarr's AI file lands on top of them anyway, the AI file goes to the trash and the real one is put back. Actions then says "subtitles arrived while the AI ones were being made".

**A re-grab came back the same.** The tracker says "same defect". Two releases agree, so the finding drops to low and the re-grab button disappears. Ignore it, or block that release group in the arr.

**How long before AI subtitles are made?** By default a file must sit without subtitles for 3 days (Settings → "days a no-subtitles finding must stay open"). Set it to 1 for the night after. For the same day, turn on the import hook (Setup step 3) and set "after a new download … this many minutes" to, say, 120: Bazarr gets two hours, then Whisper runs.

**Will AI subtitles slow down a movie someone is watching?** No. While Plex is playing something, AI subtitles and the other heavy checks wait and start by themselves when the stream ends (Settings → Quiet hours for heavy work). You can also give a daily window, for example 18:00-23:00. What you press on the page still runs at once, and subtitles for the episode someone is watching right now are never held back. The Actions tab says how many jobs wait and why.

**A content check says it took too long. What now?** The check listens to three short clips, four and a half minutes of speech in all, and stops after 30 minutes. A speech-to-text service on a CPU with a large model can need longer, more so while it is busy with other work. A GPU, or a smaller model, makes it quick. Nothing is decided from a check that did not finish: the row keeps its problem and says the check took too long. The night tries again after a day, then after three days, then after a week, and then stops and says so on Today. On the Actions tab a job that waits, for example while someone watches on Plex, shows **waiting** and why; that time is not counted as running.

**Do I need to reload the page after the nightly run?** No. A page left open checks once a minute whether a run started or finished and redraws by itself when you are not using it; if you are in the middle of something, a small refresh button appears instead.

**Can my family open the page without breaking anything?** Yes. Once sign-in is on, Setup → Protect the page has a **read-only account**: give them that user and password. They see everything, every button is hidden, and even a hand-written request to change something is refused by the server.

**The phone push: can it take me straight to the problem?** Tap it. It opens the page on the Findings tab (or the Trash tab when files were moved). If you reach the page through a public address, set `PUBLIC_URL` to it so the link works away from home.

**Thousands of Unknown file rows come from one folder I keep myself.** That folder sits inside a Sonarr or Radarr root folder but no arr manages it, so every video in it is listed. Press **Skip this folder** on one of its rows (or on the group header): the page names the folder and how many rows go, and after you say yes they leave the list and the folder is no longer walked. Every other folder is still checked. Setup step 2 and About say how many folders are skipped; Settings → *Folders the check for unknown files leaves alone* holds the list (full paths as Auditarr sees them, matched exactly: capitals count and links are not followed). A folder outside every root folder is accepted but flagged, because the check never looks there anyway. To stop looking for unknown files everywhere, set `ORPHAN_SCAN=0` on the container.

**Is anything deleted?** No. Moved files sit in the trash for 3 days (duplicates), 14 days (re-grabs) or 30 days (archive) and purge after that. The Trash tab shows the countdown. A file moved twice on one day (two repairs of the same file) keeps both earlier copies. **Put back** brings back the file with the subtitles that were moved with it, never over a newer file in the library. While a better copy is still being downloaded, its original stays in the trash, even past the countdown or after **Delete all now**, so it can come back if nothing arrives.

## FAQ

**Something failed. Where do I see why?** About tab → Recent errors. Each entry shows when and exactly where in the code it happened, with the full trace, so you can paste it into a bug report. When nothing has gone wrong, About shows a green "No errors in the last 24 hours" and Today shows ✓ no errors.

**The night keeps failing on one file. Will it keep trying forever?** No. Every nightly fix (time bar, subtitle labels, default tracks, AI subtitles, duplicates) waits after a failure: 1 day, then 3, then 7. After the 3rd failure it stops trying that file and Today says "the night gave up after 3 failed tries", with the error. Once the file changes (a new download, or you fix it by hand) it tries again by itself.

**A job failed. What now?** It shows up under Needs you on the Findings tab as "A job failed" with the reason in one sentence (for example "Bazarr could not be reached: nothing answered at its address") and a Retry button. Sort out the reason first (start Bazarr, turn on its speech-to-text provider), then Retry queues it again ahead of routine work. If it fails the same way twice, open About → Recent errors and paste that entry into a bug report.

**Today says "No recycling bin" for Sonarr. What does that mean?** Deleting a show or a file in Sonarr (or Radarr, Whisparr) removes the files for good when its recycling bin is not set. Set a folder in that app under **Settings → Media Management → Recycling Bin** (press **Show Advanced** to see it), and deleted files wait there first. Auditarr asks each app once a day, so the line goes away the morning after you set it. If you keep it off on purpose, press **Got it** on the line: it stays hidden until that app's setting changes. The line never counts in the "need you" number of the page or the morning message.

**Today says "Many files gone at once".** One audit found more than 50 files gone or no longer listed since the audit before. There are three kinds of line. *One title*: a show or movie lost that many files; the line says what the app's History shows (the app deleted them, it found them missing from disk so something else removed them, or nothing). If the app no longer lists the title, the line says so instead of "gone": the files are gone only if the app deleted them when the title was removed, and files Auditarr finds in its folder that were not there at the audit before are not counted (unknown files that sat there already never hide a loss). *One app*: many titles lost a few files each, together more than 50 (a hundred movies deleted in Radarr); the line gives the count and names a few. *The whole library*: most titles vanished at once, or the app answered with an empty list. That usually means the app was rebuilt or points at another copy, so no title is named one by one; after an empty list Auditarr keeps comparing with the last full list. A title found again in the same folder under any id, or moved to another root folder in a folder of the same name (even under a new title), or now listed by another app in its folder, is not a loss. Files Auditarr's own archive moved are taken off once. An app missing from Setup on one audit keeps its counts for the next one. With the recycling bin off, only a backup brings deleted files back. Each line goes out in one morning message, not again the next day. Change the number with *Say so on Today when more than this many files go…* on the Settings tab (`NIGHT_LOSS_FILES`; 0 = never). It is a line on Today and in the morning message, never a row and never a push of its own.

**Which audio and subtitles does it pick?** By default every title plays in its original language with subtitles in your language: Japanese anime in Japanese, Korean drama in Korean, English titles in English. If your household prefers dubs, set PREFER_DUBS to on and titles play dubbed in your language whenever the file has that track, falling back to the original when it does not. Your language comes from PREFERRED_AUDIO and PREFERRED_SUBS (first entry counts). A tag on a show or movie in Sonarr or Radarr, such as audit-lang-fre, overrides the rule for that title. This is applied inside MKV files (default track flags) and to your own account's selection in Plex; other Plex accounts follow their own Plex language preference.

**A row says "Unknown language, no subtitles" but the file plays fine in English.** The audio track has no language label, so the app cannot know it is English. Press **Detect the language**: Whisper listens to a short sample and the audio is labelled with the language it hears. English audio needs no subtitles, so the row clears on the next check. If it hears Japanese or another language, the file gets subtitles the usual way. The nightly run does this by itself for up to ten files (setting AUTO_AUDIO_LANG). Some releases have subtitles painted into the picture. The app looks for that lettering in a few frames of the lower band; when it finds it, the row says "painted into the picture" at low severity and offers **Show me a frame** so you can see which language it is. Such text is not a subtitle track: no player can switch it, and AI subtitles will show on top of it.

**Can it tell when subtitles are out of sync?** Yes. If the drifting subtitles are a track built into the video file, Bazarr cannot re-time them, so the row offers **Find subtitles** (a separate file that fits) and **Make AI subtitles** instead; for something up next in Plex the night asks Bazarr on its own. Press **Check subtitle timing** in the Tools box for a show or a movie, or wait for the nightly check, which looks at files whose subtitles changed in the last week and at what people are watching. The app listens to three short samples with Whisper and compares the speech with the subtitle times. If the subtitles run a second or more early or late, the file shows up as "Subtitles out of sync" with a **Re-time the subtitles** button. A constant offset is fixed on the spot: an external subtitle file is rewritten, an embedded track is remuxed losslessly, and the original goes to the trash. Subtitles that drift further out as the file goes on are handed to Bazarr, which re-times them against the audio. Either way the timing is checked again afterwards. Bazarr's re-time moves the whole file by one amount, so it can't fix subtitles that slide; if the timing is still off after one re-time, the row offers **Make AI subtitles** and **Find subtitles** instead, and doesn't offer Re-time again. The same goes for a re-time done on the spot: when the check afterwards finds the same subtitle file as late as before, give or take less than half a second (3.2 s and 3.3 s count as the same; 3.2 s and 3.7 s do not), the row says "Tried on <date>, no change" and the button is gone for that subtitle file. A different subtitle file gets the button back. When one of the three samples disagrees with the others (a song or a loud scene can confuse it), the check listens twice more next to it before it calls the subtitles out of step. If it still can't tell, the row closes as "not sure".

**A row or a job says "Whisper is not set up".** Whisper (speech-to-text) is optional. Without it Auditarr cannot listen to a file, so the spoken-language check, the subtitle timing check and the content check of files without subtitles are skipped, and those rows say so instead of offering a button. Everything else works as usual. To use it, type the address of your Whisper service in **Settings → Whisper address** (for example `http://192.168.1.10:9000`; several go on one line with commas) and press **Test**. If Bazarr already uses a Whisper provider, leave the box empty: Auditarr takes Bazarr's address. Settings, Setup and About say which address is in use and where it came from. If it says "Whisper did not answer", Auditarr knows a Whisper address but nothing answered there just now, for example while its container is stopped for a backup or an update. The checks that need it wait and run again later; if it keeps saying so, check the address and press **Test**.

**Which audio are AI subtitles made from?** From the track in the show's original language: Japanese for anime, even when the file also has an English or Portuguese dub. Bazarr sometimes picks a dub track, so Auditarr checks first. When Bazarr would pick the wrong one, Auditarr makes the subtitle itself from the right track. Actions then says "made by Auditarr from the Japanese track".

**Can I do a whole show at once?** Yes. Group the findings by show: a show with several subtitle rows gets **Make AI subtitles ×N**, **Re-time ×N** and **Check timing again ×N** in its header. They run one at a time in the background, and each row moves to *Being fixed now* until its job is done.

**Which files get subtitles first?** Whatever someone is watching right now in Plex, and whatever is next up on their Home. Every 5 minutes the app checks, and for those shows (the next six episodes and the start of the following season) and movies it asks Bazarr to search straight away. If Bazarr still has nothing 20 minutes later, AI subtitles are made. Both jump ahead of every other job. Rows show ▶ watching now or 📺 next up. Settings: WATCH_PRIORITY (on, dryrun, off) and WATCH_PRIORITY_MINUTES.

**Why is a button showing a spinner, and what is the moving bar at the top?** The page is waiting on the app. The spinner sits in the button you pressed until the app answers; the thin bar under the top edge runs while any request is in flight. A pulsing chip means work is going on in the background: a running audit, a row with a job queued, or a title someone is watching.
