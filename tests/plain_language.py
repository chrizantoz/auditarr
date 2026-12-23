"""Plain-language guard: the sentences and names people see must stay human.
1. Golden tests: known detail strings produce the pinned sentence (a changed template is a deliberate change, update the table).
2. Lint: every check name, every sentence for every check, and every button label in ui.html is code-free, jargon-free, short, and a sentence.
3. The guided first visit (U11): its three steps are pinned word for word and linted the same way.
Run: python tests/plain_language.py   Exit 1 on failure."""
import os, re, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("CONFIG_DIR", tempfile.mkdtemp()); os.environ.setdefault("REPORT_DIR", os.environ["CONFIG_DIR"])
sys.path.insert(0, ROOT)
import audit  # noqa: E402

results = []
def check(name, cond, info=""): results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:220]}]"))

GOLDEN = [
 ("WRONG_LANGUAGE", "high", "Show S01E02", "audio=['fre'] original=eng wanted=['eng']", "sonarr",
  "The audio is French but this should be English. A re-download usually fixes it."),
 ("WRONG_LANGUAGE", "low", "The Alibi S01E01", "audio=['fil'] original=eng - but 100% of this season's 14 files are ['fil'], so probably intended / metadata wrong. Tag the series audit-lang-fil to accept, or fix its language in the arr", "sonarr",
  "The whole season is in Filipino, so that is probably the show's real language, not a broken file."),
 ("WRONG_LANGUAGE", "low", "X S01E01", "[two releases agree: the re-grabbed replacement has the same WRONG_LANGUAGE - probably not a defect; re-grab hidden, ignore it if you agree] || audio=['fre'] original=eng", "sonarr",
  "Two different downloads look the same here, so this is how the show is, not a broken file. Safe to ignore."),
 ("DUB_ONLY", "medium", "Anime S01E01", "anime with audio=['eng'] and no jpn track - dubbed-only release; re-grab fetches a Japanese-audio or dual-audio release", "sonarr",
  "This anime only has English audio, no Japanese track. A re-download fetches a dual-audio release."),
 ("NO_SUBS", "medium", "Anime S01E03", "audio=['jpn'] embedded_subs=[] external=[] | Bazarr still searching", "sonarr",
  "No subtitles yet. Bazarr is still searching; if it finds nothing for a few days, AI subtitles are made automatically."),
 ("UND_AUDIO_NO_SUBS", "low", "Jersey Shore S01E01", "audio language untagged, no subtitles anywhere | Bazarr searching", "sonarr",
  "The audio has no language label and there are no subtitles, so players cannot tell what it is. 'Detect the language' listens and labels it; English needs no subtitles."),
 ("MISSING_EPISODE", "medium", "Show S01E04", "released 2026-10-12 (30 days ago), monitored, no file | not in queue - press 'search' to look again", "sonarr",
  "Released 30 days ago and not downloaded yet. Nothing found on your indexers so far. 'Search now' tries again."),
 ("NO_AUDIO", "critical", "Beta Movie (2021)", "no audio stream", "radarr", "There is no audio track in this file. It needs re-downloading."),
 ("SAMPLE_FILE", "high", "Show S01E01", "40 MB, 0.3 min where 25 min expected - sample/stub?", "sonarr", "This is a tiny sample, not the real episode. It needs re-downloading."),
 ("RUNTIME_SHORT", "high", "Show S01E01", "file 12 min vs expected 25 min (1 ep) - truncated or wrong content?", "sonarr",
  "The file is 12 minutes but the episode should be about 25. Probably cut off."),
 ("RUNTIME_LONG", "low", "Show S01E01", "file 48 min vs expected 25 min - season premiere/finale, extended episodes are normal there", "sonarr",
  "The file is 48 minutes where about 25 were expected. Premieres and finales are often extended, so this is probably fine."),
 ("TITLE_MISMATCH", "low", "Show S01E02", "embedded title 'Other Episode' does not match 'Show' / Second", "sonarr",
  "The title written inside the file names a different episode. Often harmless (fansub naming), 'Check the episode' settles it."),
 ("DUPLICATE_VIDEO", "medium", "x.mkv", "900 MB in sonarr root /data/tv - not managed by any arr (same episode as a managed file)", "disk",
  "There are two files for this episode in the folder. Only one is in use; the other is wasting space."),
 ("ORPHAN_FILE", "medium", "x.mkv", "900 MB in sonarr root /data/tv - not managed by any arr", "disk",
  "A video file nobody manages: neither Sonarr nor Radarr knows about it, and Plex may not either."),
 ("FILE_GONE", "medium", "Show - Season 02", "8 files gone from this folder since 2026-11-10 02:14 (S02E01, S02E02), none now: /tv/Show/Season 02 | never searched by the arr - Sonarr's History says what removed it (look for 'missing from disk'); a search brings it back", "sonarr",
  "8 files in this folder were in your library on 2026-11-10 and are gone now, so something removed or hid them. Sonarr's History shows what happened (look for 'missing from disk'). 'Search now' downloads them again."),
 ("MISSING_FILE", "high", "Show S01E01", "path not found on disk (arr still lists it)", "sonarr", "Sonarr still lists this file but it is not on disk. A rescan will fix the record."),
 ("BAD_DURATION_HEADER", "medium", "Show S01E01", "container header says 48 min but the streams end at 24 min (expected 24) - the header is wrong", "sonarr",
  "The file claims the wrong length, so players show a wrong time bar and may stop early. 'Fix the time bar' repairs it without re-downloading."),
 ("AUDIO_OFFSET", "low", "Show S01E01", "audio delay 2.10s matches the end of the intro segment at 2.10s - intentional: the source's audio starts after a cold open", "sonarr",
  "The audio starts a moment after the video. That is intentional here (the video is cut at the same spot), nothing to do."),
 ("PLEX_MISSING", "medium", "Show S01E01", "file exists on disk, Plex has not indexed it", "sonarr", "The file is on disk but Plex has not picked it up. 'Refresh in Plex' makes it rescan the folder."),
 ("TITLE_MISMATCH", "low", "Show S01E02", "[verified 14:24: CONTENT MATCHES S01E02 (3/3 samples)] || embedded title 'x'", "sonarr", "Checked: the dialogue matches this episode. Safe to ignore."),
 ("TITLE_MISMATCH", "medium", "Beta Movie (2021)", "[check took too long 03:41] || embedded title 'x' does not match 'Beta Movie'", "radarr",   # #98: out of time is not a verdict
  "The content check took over 30 minutes, so nothing was decided. A GPU or a smaller speech-to-text model makes it quick. The night tries again later, or press 'Check the episode'."),
 ("AV1", "low", "Show S01E01", "AV1 video - PS5 / older Shield / older TVs need a transcode | affects: PlayStation 5", "sonarr", "AV1 video: your PlayStation 5 cannot play it directly, so Plex transcodes for it."),
 ("SUBS_OUT_OF_SYNC", "medium", "Show S01E01", "external 'x.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:/x.en.srt", "sonarr",
  "The subtitles run about 2 seconds late through the whole file. 'Re-time the subtitles' shifts them into place, no re-download."),
 ("SUBS_OUT_OF_SYNC", "medium", "Show S01E01", "external 'x.en.srt': subtitles drift: +0.3s at 15% -> +2.9s at 85% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=sidecar:/x.en.srt", "sonarr",
  "The subtitles start close but slide further out as the file goes on. 'Re-time the subtitles' has Bazarr fit them to the audio again."),
 ("SUBS_OUT_OF_SYNC", "medium", "Chucky S01E02", "embedded track 2: subtitles drift: +9.1s at 6% -> -9.6s at 67% (3/3 samples) | fix: re-time in Bazarr | lang=en | src=embedded:2", "sonarr",
  "The subtitles built into the file start close but slide further out as the file goes on. Bazarr cannot re-time a built-in track: 'Find subtitles' gets a separate file that fits, or 'Make AI subtitles' makes one."),
 ("NO_SUBS", "low", "Anime S01E03", "audio=['jpn'] embedded_subs=[] external=[] | subtitles burned into the picture (language unknown; seen at 40s)", "sonarr",
  "The subtitles are painted into the picture, so no player can switch them and the app cannot read their language. 'Show me a frame' lets you check which language they are."),
 ("NO_SUBS", "medium", "Anime S01E03", "[working: AI subtitles queued 14:02] || audio=['jpn'] embedded_subs=[] external=[]", "sonarr", "AI subtitles queued 14:02. This row clears by itself when it is done; nothing to do."),
 ("DOWNLOAD_STUCK", "medium", "Show S01E04", "queue: not finished - status downloading, downloading/ok, 60% done, grabbed 2026-11-14 10:00 (4 days ago) | client Deluge | release 'x' | queue=1 | download=AB", "sonarr",
  "This download has been in the queue for 4 days without finishing. 'Take off the queue' stops the wait so it can be searched again; the download itself stays in your download client."),
 ("DOWNLOAD_STUCK", "high", "Show S01E04", "queue: stalled - status warning, downloading/warning, 10% done, grabbed 2026-11-14 10:00 (4 days ago) | client Deluge | release 'x' | says: The download is stalled with no connections | queue=1 | download=AB", "sonarr",
  "This download has been in the queue for 4 days without finishing and looks stalled. 'Take off the queue' stops the wait so it can be searched again; the download itself stays in your download client."),
 ("DOWNLOAD_STUCK", "high", "Movie (2020)", "queue: failed in the download client - status failed, failed/error, 0% done, grabbed 2026-11-17 10:00 (26 hours ago) | client SABnzbd | release 'x' | queue=1 | download=AB", "radarr",
  "The download client reports this download as failed. 'Take off the queue' clears it so it can be searched again; the download itself stays in your download client."),
 ("IMPORT_STUCK", "high", "Movie (2020)", "queue: finished, not imported - status completed, importBlocked/warning, 100% done, grabbed 2026-11-14 10:00 (4 days ago) | client Deluge | release 'x' | says: No files found are eligible for import | queue=1 | download=AB", "radarr",
  "The download finished, but 4 days after the grab Radarr has still not brought it into the library (details say why). 'Take off the queue' stops the wait; the download itself stays in your download client."),
 ("INDEXER_DOWN", "medium", "Sonarr indexers", "IndexerLongTermStatusCheck: Indexers unavailable due to failures for more than 6 hours: A | warning", "sonarr",
  "Sonarr stopped using some indexers because they kept failing, so its searches skip them. Check them in its indexer settings, or in Prowlarr if you use it."),
 ("CONTAINER_MISNAMED", "low", "Show S01E01", "container is Matroska under a .mp4 name - some players trust the name and refuse it; the Matroska repairs (default tracks, time bar, sync) skip it; renaming it to .mkv and a rescan in the app fixes it without re-encoding", "sonarr",
  "This video is a Matroska file under an MP4 name. Players that trust the name refuse it; Matroska repairs skip it. Renaming it to the Matroska ending and rescanning in Sonarr fixes it without re-encoding."),
 ("CONTAINER_MISNAMED", "low", "Movie (2020)", "container is MP4 under a .avi name - some players trust the name and refuse it; renaming it to .mp4 and a rescan in the app fixes it without re-encoding", "radarr",
  "This video is an MP4 file under an AVI name. Players that trust the name refuse it. Renaming it to the MP4 ending and rescanning in Radarr fixes it without re-encoding."),
 ("INDEXER_DOWN", "high", "Radarr indexers", "IndexerSearchCheck: No indexers available with Automatic Search enabled | warning", "radarr",
  "Radarr has no indexer it can use right now, so nothing new can be found. Check its indexer settings, or Prowlarr if you use it."),
]
for code, sev, label, detail, app, want in GOLDEN:
    got = audit.plain_sentence(code, sev, label, detail, app); check(f"golden {code}/{sev}", got == want, f"got: {got}")

RAW = re.compile(r"\b[A-Z]{2,}_[A-Z_]{2,}\b")
JARGON = re.compile(r"\b(arr|arrs|regrab|re-grab|remux|ffprobe|ffmpeg|mkvpropedit|mkv|subsearch|fixtag|subtag|acceptlang|plexrefresh|probe|API|JSON|env|stdout)\b", re.I)
def lint(where, text, max_words=36):
    bad = []
    if RAW.search(text): bad.append("raw code")
    if JARGON.search(text): bad.append("jargon: " + JARGON.search(text).group(0))
    if len(text.split()) > max_words: bad.append(f"{len(text.split())} words")
    if not text.rstrip().endswith((".", "!", "?")): bad.append("no full stop")
    check(f"lint {where}", not bad, f"{bad}: {text[:120]}")

# every check: a representative detail per code (the templates must never fall through to the raw detail)
SAMPLE_DETAIL = {"WRONG_LANGUAGE": "audio=['fre'] original=eng wanted=['eng']", "DUB_NOT_WANTED": "tagged audit-lang-fil but audio=['eng']", "DUB_ONLY": "anime with audio=['eng'] and no jpn track",
 "NO_SUBS": "audio=['jpn'] embedded_subs=[] external=[] | not in Bazarr wanted list", "UND_AUDIO_NO_SUBS": "audio language untagged, no subtitles anywhere",
 "MISSING_EPISODE": "released 2026-10-12 (30 days ago), monitored, no file | queued 40%", "MISSING_MOVIE": "released 2026-10-12 (30 days ago), monitored, no file", "MISSING_SCENE": "released 2026-10-12 (30 days ago), monitored, no file",
 "FILE_GONE": "had a file until 2026-11-10 02:14, none now: /tv/Show/Season 01/Show - S01E01.mkv | never searched by the arr - Sonarr's History says what removed it (look for 'missing from disk'); a search brings it back",
 "MISSING_FILE": "path not found on disk", "ZERO_SIZE": "0-byte file", "CORRUPT_HEADER": "ffprobe: x", "NO_AUDIO": "no audio stream", "NO_VIDEO": "no video stream",
 "RUNTIME_SHORT": "file 12 min vs expected 25 min (1 ep)", "RUNTIME_LONG": "file 48 min vs expected 25 min (1 ep) - extended cut", "RUNTIME_DISAGREE": "ffprobe 20 min vs arr mediaInfo 40 min",
 "SAMPLE_FILE": "40 MB", "TITLE_MISMATCH": "embedded title 'x' does not match 'y'", "DUPLICATE_VIDEO": "900 MB", "ORPHAN_FILE": "900 MB", "BAD_DURATION_HEADER": "container header says 48 min",
 "AUDIO_OFFSET": "audio track starts 2.10s after/before video with no matching cut", "PLEX_MISSING": "x", "RES_MISLABELED": "1280x720 but tagged Bluray-1080p", "HI10P": "10-bit H.264 (yuv420p10le)",
 "DOWNLOAD_STUCK": "queue: not finished - status downloading, downloading/ok, 60% done, grabbed 2026-11-14 10:00 (4 days ago) | client Deluge | queue=1 | download=AB",
 "IMPORT_STUCK": "queue: finished, not imported - status completed, importBlocked/warning, 100% done, grabbed 2026-11-14 10:00 (4 days ago) | client Deluge | queue=1 | download=AB",
 "INDEXER_DOWN": "IndexerLongTermStatusCheck: Indexers unavailable due to failures for more than 6 hours: A | warning",
 "CONTAINER_MISNAMED": "container is Matroska under a .avi name - some players trust the name and refuse it; the Matroska repairs (default tracks, time bar, sync) skip it",
 "AV1": "AV1 video", "SUBS_OUT_OF_SYNC": "external 'x.en.srt': subtitles 2.4s late (3/3 samples agree) | fix: shift | lang=en | src=sidecar:/x.en.srt", "INTERLACED": "interlaced video (tt)", "TRUEHD_ONLY": "only lossless audio (TrueHD)", "DV_PROFILE5": "Dolby Vision profile 5", "DV_PROFILE7": "Dolby Vision profile 7 (dual layer, compat id 6)"}
for code in audit.CHECK_NAMES:
    if code in audit.TODAY_ONLY: continue   # Today-page notices carry their own sentence (one list in audit.py, #47)
    lint(f"name {code}", audit.CHECK_NAMES[code] + ".", max_words=8)
    sev = "low" if code in ("RUNTIME_LONG", "AUDIO_OFFSET") else "medium"
    txt = audit.plain_sentence(code, sev, "Show S01E01", SAMPLE_DETAIL.get(code, "x"), "sonarr")
    check(f"sentence exists for {code}", txt and txt != SAMPLE_DETAIL.get(code, "x") and len(txt) > 20, txt)
    lint(f"sentence {code}", txt)
for sev, name in audit.SEV_NAMES.items(): lint(f"severity {sev}", name + ".", max_words=3)

# refusals and warnings the page shows as they are (2026-12-16: seeding files, a file replaced while its repaired copy was made, a hook address behind a sign-in page)
for where, text in [("refusal: shared with a download", audit.SHARED_REFUSAL), ("refusal: file changed meanwhile", audit.SWAP_CHANGED)] + [(f"hook address: {k}", v) for k, v in audit.HOOK_WHY.items()]:
    lint(where, text, max_words=40)

# button labels in ui.html (the visible word, not the tooltip)
ui = open(os.path.join(ROOT, "ui.html"), encoding="utf-8").read()
m = re.search(r"const BTN=\{(.*?)\};", ui, re.S); labels = re.findall(r"\w+:\['([^']+)'", m.group(1)) if m else []
check("BTN label table found in ui.html", len(labels) >= 12, len(labels))
for l in labels: lint(f"button '{l}'", l + ".", max_words=5)
for key, title in re.findall(r"(\w+):\['[^']+','([^']*)'", m.group(1) if m else ""):
    check(f"button {key} has a tooltip explaining it", len(title) > 15)

# the trash's own sentences (2026-12-16 review): what stayed behind after Put back, a later copy, what Delete all now kept
lint("trash: a sidecar stayed in the trash", audit.SAY_RESTORE_KEPT.format(names="Show - S01E01.en.srt") + ".")
lint("trash: a later copy of a re-downloaded file", audit.SAY_LATER_COPY[0].upper() + audit.SAY_LATER_COPY[1:] + ".")
lint("trash: Delete all now kept files", audit.SAY_PURGE_KEPT.format(n=2))
w_ = audit.SAY_REGRAB_WAITING.format(app="Sonarr")   # QA r4 L11: a re-download whose app did not answer when its wait was over
check("re-download waiting on an app: the sentence is the pinned one", w_ == "waiting on Sonarr: it did not answer on the last audit, so nobody could ask whether a new copy arrived. The original stays safe in the trash, and the next audit asks again.", w_)
lint("re-download waiting on an app", w_[0].upper() + w_[1:])
# #98: a content check that ran out of time, as Actions and the failed-jobs list say it
check("content check out of time: the sentence is the pinned one", audit.say_verify_slow() == "The content check took over 30 minutes, so nothing was decided. A GPU or a smaller speech-to-text model makes it quick.", audit.say_verify_slow())
lint("content check out of time (Actions)", audit.say_verify_slow()); lint("content check out of time (failed jobs)", audit.plain_failure("verify", "FAILED " + audit.say_verify_slow()) + " Retry runs it again once that is sorted.")
lint("refused: sent from another website", audit.SAY_OTHER_SITE); lint("refused: not sent the way the page sends it", audit.SAY_SEND_AS_PAGE); lint("refused: read-only copy", audit.SAY_READ_ONLY)

# #97 skipped folders (ORPHAN_SKIP): what the server and the page say about them, pinned word for word with sample values filled in, and linted
A_ = "/data/media/tv/Anime"
SKIP_GOLDEN = [
 ("not a full path", audit.SAY_SKIP_FULL_PATH, "Write each folder as a full path that starts with /, for example /data/media/tv/Anime."),
 ("contains ..", audit.SAY_SKIP_NO_UP, "A folder may not contain .. (one level up); write the full path to it instead."),
 ("skips /", audit.SAY_SKIP_NOT_ALL, "Skipping / would leave nothing to check; to stop looking for unknown files everywhere, switch the check off on the container."),
 ("outside every root folder", audit.SAY_SKIP_OUTSIDE, "This folder is not inside any Sonarr or Radarr root folder, so the check never looks there anyway."),
 ("holds a whole root folder", audit.SAY_SKIP_WHOLE_ROOT.format(root="/data/media/tv"), "This folder holds the whole root folder /data/media/tv, so nothing in it is checked for unknown files."),
 ("skipped", audit.SAY_SKIP_ADDED.format(folder=A_, rows="7 findings"), "/data/media/tv/Anime is skipped from now on: 7 findings left the list, and every other folder is still checked."),
 ("checked again", audit.SAY_SKIP_REMOVED.format(folder=A_, rows="1 finding"), "/data/media/tv/Anime is checked for unknown files again: 1 finding came back, and the next audit finds any new ones."),
 ("already skipped", audit.SAY_SKIP_ALREADY.format(folder=A_), "/data/media/tv/Anime was already skipped, so nothing changed."),
 ("was not skipped", audit.SAY_SKIP_NOT_LISTED.format(folder=A_), "/data/media/tv/Anime was not skipped, so nothing changed."),
 ("saved on Settings", audit.SAY_SKIP_SAVED.format(folders="2 folders", closed="7 findings", back="0 findings"), "The check for unknown files now skips 2 folders: 7 findings left the list and 0 findings came back."),
]
for where, got, want in SKIP_GOLDEN: check(f"golden skipped folders: {where}", got == want, f"got: {got}"); lint(f"skipped folders: {where}", got)
SKIP_SAY_GOLDEN = {"ask": "Stop looking for unknown files in {dir}? {rows} leave the list now, and every other folder is still checked.",
                   "none": "The check for unknown files looks in every root folder.", "some": "The check for unknown files skips {folders}; change the list in Settings.",
                   "off": "The check for unknown files is switched off on the container."}
ms = re.search(r"^const SKIP_SAY=\{(.*)\};$", ui, re.M); skip_say = dict(re.findall(r"(\w+):'([^']*)'", ms.group(1))) if ms else {}
check("skipped folders: the page's own sentences are the pinned ones", skip_say == SKIP_SAY_GOLDEN, skip_say)
for k, v in skip_say.items(): lint(f"skipped folders: page sentence {k}", v.replace("{dir}", A_).replace("{rows}", "7 current findings").replace("{folders}", "2 folders"))

# U11 the guided first visit: its sentences are pinned word for word, and held to the same rules (two short sentences per step, no codes, no jargon, no setting names)
TOUR_GOLDEN = [
 ("today", "Start with Today", "Auditarr checks your shows and movies every night and lists what it found on this page.",
  "“Needs you” means the few things only you can decide; everything else can wait."),
 ("row", "One row is one problem", "Each row is one file with a problem, or one episode that is missing.",
  "The coloured word says how bad it is, and the sentence says what is wrong and what fixes it."),
 ("buttons", "These buttons are safe to press", "Each button says what it does and asks “sure?” before anything happens.",
  "Nothing is ever deleted: a file that is moved waits in the Trash tab, and every button can be undone."),
]
TOUR_EMPTY_GOLDEN = "Nothing is listed right now; when a problem is found, it shows up below as a row with buttons to fix it."
mt = re.search(r"const TOUR=\[(.*?)\]\];", ui, re.S); tour = [tuple(re.findall(r'"([^"]*)"', part)) for part in mt.group(1).split("],")] if mt else []
me = re.search(r'const TOUR_EMPTY="([^"]*)";', ui)
check("tour: the three steps in ui.html are the pinned ones, in order", tour == TOUR_GOLDEN, tour)
check("tour: the nothing-listed sentence is the pinned one", bool(me) and me.group(1) == TOUR_EMPTY_GOLDEN, me.group(1) if me else "not found")
for key, head, one, two in tour:
    lint(f"tour {key} heading", head + ".", max_words=7)
    for i, sentence in enumerate((one, two), 1):
        lint(f"tour {key} sentence {i}", sentence, max_words=22)
        check(f"tour {key} sentence {i} is one sentence", len(re.findall(r"[.!?](?:\s|$)", sentence)) == 1 and not re.search(r"[a-z]+_[a-z]+|[A-Z]{3,}", sentence), sentence)
if me: lint("tour nothing-listed sentence", me.group(1), max_words=22)
for b in re.findall(r'<button class="tb[^"]*" id="tour-[a-z]+">([^<]+)</button>', ui): lint(f"tour button '{b}'", b + ".", max_words=5)
check("tour: Skip, Back, Next and Show the tour again are on the page", set(re.findall(r'<button class="tb[^"]*" id="(tour-[a-z]+)">', ui)) == {"tour-skip", "tour-back", "tour-next", "tour-again"})

# #150 Whisper not set up, or not answering: what the jobs, the rows, the presses, Setup, Settings and About say, pinned word for word and linted
WHISPER_GOLDEN = [
 ("a job with no Whisper", audit.SAY_WHISPER_OFF, "Whisper is not set up, so nothing was listened to. Add its address in Settings, or turn on Whisper in Bazarr's providers."),
 ("a press with no Whisper", audit.SAY_WHISPER_PRESS, "Whisper is not set up, so Auditarr cannot listen to this file. Add its address in Settings, or turn on Whisper in Bazarr's providers."),
 ("Setup, Settings and About", audit.SAY_WHISPER_NOT_SET_UP, "Whisper is not set up. It is optional and checks subtitle timing and the spoken language. Add its address in Settings, or turn on Whisper in Bazarr's providers."),
 ("the address in use", audit.SAY_WHISPER_IN_USE.format(urls="http://192.168.1.10:9000", source=audit.SAY_WHISPER_FROM["bazarr"]), "Auditarr uses Whisper at http://192.168.1.10:9000, taken from Bazarr's Whisper provider."),
 ("an address that does not answer", audit.trouble_words(audit.WhisperDown(audit.urllib.error.URLError(OSError("Name or service not known")))), "Whisper did not answer: That host name cannot be found. The check runs again later. If this keeps happening, check the Whisper address in Settings and press Test."),
 ("Whisper busy past the limit", audit.trouble_words(audit.WhisperDown(TimeoutError("timed out"))), "Whisper did not answer: That address did not answer in time. The check runs again later. If this keeps happening, check the Whisper address in Settings and press Test."),
 ("a pressed check Whisper did not answer (QA r8 N7: nothing runs it again by itself)", audit.trouble_words(audit.WhisperDown(TimeoutError("timed out")), night=False), "Whisper did not answer: That address did not answer in time. Press the check again once Whisper answers. If this keeps happening, check the Whisper address in Settings and press Test."),
 ("an AI-subtitle job whose Whisper does not answer", str(audit.WhisperDown(TimeoutError("timed out"))) + " " + audit.SAY_WHISPER_CHECK, "Whisper did not answer: That address did not answer in time. Check its address in Settings and press Test."),
 ("found before, not reachable now (QA r7 M4)", audit.SAY_WHISPER_DOWN_NOW.format(urls="http://192.168.1.10:9000"), "Whisper did not answer at http://192.168.1.10:9000 just now. It worked here before, so the checks that need it wait and run when it is back."),
 ("why the night's checks wait", audit.SAY_WHISPER_WAIT + ".", "Whisper cannot be reached right now."),
 ("Test with nothing typed", audit.SAY_WHISPER_HOW, "Type the address of your Whisper service, for example http://192.168.1.10:9000. Several go on one line with commas; the first that answers is used."),
 ("content check row, no Whisper", audit.SAY_VERIFY_NO_WHISPER, "Not checked: the file has no subtitles to read and Whisper is not set up to listen. Add its address in Settings, then press 'Check the episode'."),
 ("content check row, Whisper silent", audit.SAY_VERIFY_WHISPER_DOWN, "Not checked: Whisper did not answer when the check listened. The night tries again later, or press 'Check the episode'."),
]
for where, got, want in WHISPER_GOLDEN: check(f"golden Whisper: {where}", got == want, f"got: {got}"); lint(f"Whisper: {where}", got)
for k, v in audit.SAY_WHISPER_FROM.items(): lint(f"Whisper: where the address came from ({k})", audit.SAY_WHISPER_IN_USE.format(urls="http://192.168.1.10:9000", source=v))
# loss guard: the two Today notices about what the apps delete themselves, pinned word for word with sample values filled in, and linted
LOSS_GOLDEN = [
 ("recycling bin off: title", audit.SAY_RECYCLE_TITLE.format(app="Sonarr"), "Sonarr keeps no copy of what it deletes"),
 ("recycling bin off", audit.SAY_RECYCLE_OFF.format(app="Radarr"), "Deleting something in Radarr removes its files for good. Set a folder under Settings → Media Management → Recycling Bin (Show Advanced), and deleted files wait there first. Auditarr looks again once a day."),
 ("recycling bin: Got it", audit.SAY_BIN_HIDDEN.format(app="Sonarr"), "Today no longer says this about Sonarr. If you set its recycling bin and later clear it again, the line comes back."),
 ("recycling bin: nothing to hide", audit.SAY_BIN_NOTHING, "There is no recycling-bin line for that app to hide."),
 ("many files gone: title", audit.SAY_LOSS_TITLE.format(title="Harbour Lights", app="Sonarr", n=576, had=576, when="2026-12-20 05:00"), "Harbour Lights (Sonarr): 576 of its 576 files gone since the audit on 2026-12-20 05:00"),
 ("many files gone: no longer listed, title", audit.SAY_LOSS_UNLISTED.format(title="Harbour Lights", app="Sonarr", had=576, when="2026-12-20 05:00"), "Harbour Lights (Sonarr) is no longer listed; it had 576 files at the audit on 2026-12-20 05:00"),
 ("many files gone: no longer listed", audit.SAY_LOSS_HOW["unlisted"].format(app="Sonarr", k=0), "Sonarr no longer lists this title. Its files are gone only if Sonarr deleted them when it was removed."),
 ("many files gone: the app deleted them", audit.SAY_LOSS_HOW["deleted"].format(app="Sonarr", k=1200), "Sonarr's History shows that Sonarr deleted 1,200 of these files."),
 ("many files gone: missing from disk", audit.SAY_LOSS_HOW["missing"].format(app="Radarr", k=60), "Radarr's History says 60 of these files went missing from disk, so something outside Radarr removed them."),
 ("many files gone: the History does not say", audit.SAY_LOSS_HOW[""].format(app="Sonarr", k=0), "Sonarr's History does not say what removed them."),
 ("many files gone: recycling bin off", audit.SAY_LOSS_BIN["off"].format(app="Sonarr"), "Its recycling bin is off, so deleted files can only come back from a backup."),
 ("many files gone: recycling bin set", audit.SAY_LOSS_BIN["on"].format(app="Sonarr"), "Files Sonarr deleted wait in its recycling bin for now."),
 ("many files gone: if deleted, bin off", audit.SAY_LOSS_IF_BIN["off"].format(app="Sonarr"), "Its recycling bin is off, so if it did, there is no copy."),
 ("many files gone: if deleted, bin set", audit.SAY_LOSS_IF_BIN["on"].format(app="Sonarr"), "If it did, they wait in its recycling bin for now."),
 ("one app: title", audit.SAY_LOSS_APP[""].format(app="Radarr", n=140, t=140, when="2026-12-20 05:00"), "Radarr: 140 files gone or no longer listed since the audit on 2026-12-20 05:00, across 140 titles"),
 ("one app: title, after lines of their own", audit.SAY_LOSS_APP["other"].format(app="Sonarr", n=48, t=16, when="2026-12-20 05:00"), "Sonarr: 48 more files gone or no longer listed since the audit on 2026-12-20 05:00, across 16 other titles"),
 ("one app: examples", audit.SAY_LOSS_EXAMPLES.format(names="Amber Coast (2001), Blue Harbor (2003) and Cobalt Sky (2005)"), "Among them: Amber Coast (2001), Blue Harbor (2003) and Cobalt Sky (2005)."),
 ("one app: some no longer listed", audit.SAY_LOSS_SOME_UNLISTED.format(app="Radarr", u=140), "140 are no longer listed; their files are gone only if Radarr deleted them."),
 ("whole library: title", audit.SAY_LOSS_LIBRARY[""].format(app="Sonarr", n=310, had=320, when="2026-12-20 05:00"), "Sonarr no longer lists 310 of the 320 titles it had at the audit on 2026-12-20 05:00"),
 ("whole library: empty list, title", audit.SAY_LOSS_LIBRARY["empty"].format(app="Sonarr", had=320, when="2026-12-20 05:00"), "Sonarr lists no titles at all; it had 320 at the audit on 2026-12-20 05:00"),
 ("whole library", audit.SAY_LOSS_LIBRARY_WHY[""].format(app="Sonarr"), "Sonarr was rebuilt or pointed at another copy, or titles were removed in bulk. Files are gone only if Sonarr deleted them."),
 ("whole library: empty list", audit.SAY_LOSS_LIBRARY_WHY["empty"].format(app="Sonarr"), "A new or restoring copy answers with an empty list. Files are gone only if Sonarr deleted them. Until Sonarr lists titles again, Auditarr compares with that audit."),
]
for where, got, want in LOSS_GOLDEN:
    check(f"golden {where}", got == want, f"got: {got}"); lint(where, got if got.endswith(".") else got + ".")
# every line Today can show, as night_loss_notices puts it together: each kind with each answer about the recycling bin, long names and big numbers
import json, sqlite3  # noqa: E402
kc = sqlite3.connect(":memory:"); kc.execute("CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT)"); base_ = dict(ts=1.0, app="whisparr", since=1797000000.0)
ex_ = ["Alpha (2004)", "Beta (2003)", "Gamma (2005)"]; combos = []   # titles are the library's own words: one word each here, so the lint weighs the wording around them
for b_ in ("off", "on", ""):
    combos += [dict(base_, bin=b_, kind="title", title="Harbour Lights", files=99999, had=99999, left=0, how=h_, k=99999) for h_ in ("unlisted", "deleted", "missing", "")]
    combos += [dict(base_, bin=b_, kind="app", files=99999, titles=99999, other=o_, examples=ex_, unlisted=u_, deleted=d_, missing=m_) for o_ in (False, True) for u_, d_, m_ in ((99999, 0, 0), (0, 99999, 0), (0, 0, 99999), (0, 0, 0))]
    combos += [dict(base_, bin=b_, kind="library", files=99999, titles=99999, of=99999, empty=e_) for e_ in (False, True)]
kc.execute("INSERT INTO kv VALUES('night_loss', ?)", (json.dumps(combos),)); said_ = audit.night_loss_notices(kc, 0)
check(f"every combination of a loss line renders ({len(combos)})", len(said_) == len(combos), len(said_))
for n_ in said_: lint(f"loss line: {n_['title'][:50]}", n_["title"] + "."); lint(f"loss line why: {n_['why'][:50]}", n_["why"])
check("no loss line says files are gone for a title the app no longer lists", not [n_ for n_ in said_ if "no longer list" in n_["why"] and "gone for good" in n_["why"]])
for code in ("NIGHT_LOSS", "RECYCLE_BIN"): lint(f"name {code}", audit.CHECK_NAMES[code] + ".", max_words=8)

failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed"); sys.exit(1 if failed else 0)
