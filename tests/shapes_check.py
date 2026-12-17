"""Q24: the fake stack answers in the shape of the real services, and the recorded shapes carry nothing private.
tests/shapes/ holds sanitised real answers (scripts/record_shapes.py). Run: python tests/shapes_check.py   Exit 1 on failure."""
import os, sys, json, re, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, "tests"))
import mock_stack  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:220]}]"))
SH = mock_stack.SHAPES
files = sorted(os.path.join(r, f) for r, _, fs in os.walk(SH) for f in fs if f.endswith(".json") and f != "MANIFEST.json")
check("shapes are recorded", len(files) >= 40, len(files))
# ---- privacy: nothing that smells like a host, a person, a key or a real title may be in the repository
PRIVATE = re.compile(r"\b(10|127|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(\.\d{1,3})?\b|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}|\.ts\.net|\.local\b|chrizantoz|shinra|capuya|[0-9a-f]{32}|Bearer ", re.I)
ALLOWED = re.compile(r"^(\d{4}-\d\d-\d\d.*|[\d.,:+-]+|\d+(\.\d+)*(-[A-Za-z0-9]+)?|true|false|REDACTED|[A-Za-z_][A-Za-z_0-9]* \d+|/data/.*|/(library|status|system|photo)/.*|[a-z0-9]+://.*|[A-Za-z][A-Za-z0-9_+.-]{0,24}|[A-Za-z0-9_-]+/[A-Za-z0-9_.+-]+|\d+x\d+|[a-z]{2,3}(/[a-z]{2,3})*|EAC3 Atmos|)$")
leaks, odd = [], set()
def walk(v, where):
    if isinstance(v, dict): [walk(x, where) for x in v.values()]
    elif isinstance(v, list): [walk(x, where) for x in v]
    elif isinstance(v, str):
        if PRIVATE.search(v): leaks.append((where, v[:80]))
        if not ALLOWED.match(v) and not re.fullmatch(r"[a-z]{2,3}(/[a-z]{2,3}){0,60}", v): odd.add(v[:60])
for f in files: walk(json.load(open(f))["body"], os.path.relpath(f, SH))
check("no address, host, name, e-mail or key in the recorded shapes", not leaks, leaks[:3])
check("every string is a placeholder, an enum, a date, a number or a path shape", not odd, sorted(odd)[:6])
# 2026-12-17 (#42): real titles, studios and networks had slipped into the page fixtures (folder names, Space's per-show keys) and the shapes (network, studio, title, role)
NEUTRAL = r"\.?(Show|Movie) \d+.*|Season \d+|Specials|_stray_recovered_\d+|\.media-audit-trash|regrab|dedupe|archive|\d{4}-\d\d-\d\d|media|tv|anime|movies|xxx|Street Stories|Sunny Days|Caught Out|Couch Sessions|City Rides|Kitchen Club"
fx = [json.load(open(os.path.join(ROOT, "uibot", "fixtures", n + ".json"))) for n in ("state", "trash")]
named = sorted({seg for v in fx for m in re.finditer(r"/data/media/([^\"|]*)", json.dumps(v, ensure_ascii=False)) for seg in m.group(1).split("/")[1:] if seg and not re.fullmatch(NEUTRAL, seg)})
named += [k for k in fx[0]["space"]["by_show"] if not re.fullmatch(r"(Show|Movie) \d+", k)]
check("the page fixtures name every title with a made-up name (folders, files, Space's per-show list)", not named, named[:4])
made = []
def names(v, key=None):
    if isinstance(v, dict): [names(x, k) for k, x in v.items()]
    elif isinstance(v, list): [names(x, key) for x in v]
    elif key in ("title", "originalTitle", "network", "studio", "role", "seriesTitle", "parentStudio") and isinstance(v, str) and v and not re.fullmatch(r"[A-Za-z_]+ \d+|/data/.*|Movies|Anime|TV", v): made.append((key, v[:30]))
for f in files: names(json.load(open(f))["body"])
check("the recorded shapes carry no real title, studio, network or role, only placeholders", not made, made[:4])
# 2026-12-17: the TMDB/TVDB/IMDb (and TVmaze, TVRage, TPDB) ids still said which real title a shape or a folder was recorded from. Every such id is made up
# now: it starts with 9 (99 from three digits on) and is as long as the one it replaced. OLD_IDS holds the first 10 sha1 hex digits of each replaced id of
# five digits or more, so neither the titles nor their real ids are written here; any number in a shape or page fixture that hashes to one of them fails
# (one replaced id is left out: it equals a Plex view-mode constant that the shapes carry).
import glob, hashlib  # noqa: E402
OLD_IDS = set("02e553047c 0852d52bfe 08812b98ec 0c416f01be 12e67b6837 161dbbdeab 177bd170bd 204a821837 2c001e6050 2e2dee5928 2eeaa6acd2 3020ae2f64 33a50a72bc 37f2e52399 39576f51d1 39a637883f 3c3661911e 413d95fcd8 420ccb0152 479900577c 4a2ceee43a 530cf8549e 580d851049 61dc3d8184 6523b60ddf 65d1fd0ac4 68c324401b 724480a9bf 772b6bc670 77d425036c 7900710add 7f829cd3a1 82dc81719b 85336b16d2 86d7ea1334 876d347916 891e5caeac 907f916b34 9797e7f13c 9eba5a32b4 9f42007e12 b4b83dedf1 b82958cdb2 bb1697c3c1 c157b6cc48 c1ff933a70 d19a26e130 d59acded77 d5d5d22100 d686864864 e18dd1e5e5 eac378a1ae f34dcf1e1f f5a3dbac26".split())
ID_AT = re.compile(r'"(?:tmdbId|tvdbId|imdbId|tvMazeId|tvRageId|tpdbId)":\s*"?(?:tt)?(\d+)|\b(?:tmdb|tvdb|imdb)(?:id)?-(?:tt)?(\d+)|\btt(\d{6,9})\b')
real_ids, old_ids = [], []
for f in files + sorted(glob.glob(os.path.join(ROOT, "uibot", "fixtures", "*.json")) + glob.glob(os.path.join(ROOT, "uibot", "found", "*.json"))):
    txt = open(f, encoding="utf-8").read(); rel = os.path.relpath(f, ROOT)
    real_ids += [(rel, m.group(0)[-24:]) for m in ID_AT.finditer(txt) for n in [m.group(1) or m.group(2) or m.group(3)] if int(n) and not n.startswith("99" if len(n) > 2 else "9")]
    old_ids += [(rel, n) for n in set(re.findall(r"\d{5,}", txt)) if hashlib.sha1(n.encode()).hexdigest()[:10] in OLD_IDS]
check("every TMDB/TVDB/IMDb id in the shapes and page fixtures is a made-up one (starts with 9)", not real_ids, real_ids[:4])
check("none of the replaced real ids is back anywhere in the shapes or page fixtures", not old_ids, old_ids[:4])
# 2026-12-16: the AI-engine chip told every user that jobs fall back to one particular server's CPU, by its private name
SRV = re.compile(r"shinra|capuya|\.ts\.net", re.I)   # the same private names as PRIVATE above
own = [(n, i + 1, l.strip()[:90]) for n in ("audit.py", "ui.html") for i, l in enumerate(open(os.path.join(ROOT, n), encoding="utf-8")) if SRV.search(l)]
check("the app itself names no one's own server, user or network", not own, own[:3])
# ---- the fake stack carries the real fields
import tempfile
T = tempfile.mkdtemp(prefix="auditarr-shapes-"); W = mock_stack.default_world(os.path.join(T, "tv"), os.path.join(T, "movies"))
for f in W["files"] + W["mfiles"]: os.makedirs(os.path.dirname(f["path"]), exist_ok=True); open(f["path"], "wb").close()   # the fake only lists files that exist
srv = mock_stack.start(W); base = f"http://127.0.0.1:{srv.server_address[1]}"
def get(path):
    req = urllib.request.Request(base + path, headers={"X-Api-Key": mock_stack.KEY})
    with urllib.request.urlopen(req, timeout=10) as r: return json.loads(r.read())
def keys_of(x): return set((x[0] if isinstance(x, list) and x else x).keys()) if isinstance(x, (list, dict)) else set()
for app, name, path in (("sonarr", "sonarr/series", "/sonarr/api/v3/series"), ("sonarr", "sonarr/episode", "/sonarr/api/v3/episode?seriesId=1"), ("sonarr", "sonarr/episodefile", "/sonarr/api/v3/episodefile?seriesId=1"),
                        ("radarr", "radarr/movie", "/radarr/api/v3/movie"), ("radarr", "radarr/moviefile", "/radarr/api/v3/moviefile?movieId=1")):
    real = keys_of(mock_stack.shape(name)); fake = keys_of(get(path)); missing = real - fake - mock_stack.DROP.get(name, set())
    check(f"fake {name} has every field the real one has", real and not missing, sorted(missing)[:8])
def getp(path):
    with urllib.request.urlopen(base + path + ("&" if "?" in path else "?") + "X-Plex-Token=" + mock_stack.KEY, timeout=10) as r: return json.loads(r.read())
bz = get("/bazarr/api/episodes?seriesid[]=1")["data"]; real = keys_of(mock_stack.sample("bazarr/episodes")); check("fake Bazarr episode rows have every real field", real and not (real - keys_of(bz)), sorted(real - keys_of(bz))[:8])
pd = getp("/plex/library/sections")["MediaContainer"]["Directory"]; real = keys_of(mock_stack.sample("plex/sections")); check("fake Plex sections have every real field", real and not (real - keys_of(pd)), sorted(real - keys_of(pd))[:8])
pe = getp("/plex/library/sections/1/all?type=4")["MediaContainer"]["Metadata"]; real = keys_of(mock_stack.sample("plex/onDeck")); check("fake Plex episodes have every real field", real and not (real - keys_of(pe)), sorted(real - keys_of(pe))[:8])
po = getp("/plex/library/onDeck")["MediaContainer"]["Metadata"]; check("fake Plex On Deck carries Media/Part/file like the real one", po and po[0]["Media"][0]["Part"][0]["file"], po and list(po[0])[:5])
ef = get("/sonarr/api/v3/episodefile?seriesId=1")[0]; check("our test values still win over the sample (path, size, quality)", ef["size"] == 0 and ef["quality"]["quality"]["name"] == "Unknown" and "Alpha Show" in ef["path"], (ef["size"], ef["path"][-40:]))
check("real-only fields ride along with real-looking values", isinstance(ef.get("releaseType"), str) and isinstance(ef.get("customFormats"), list), (ef.get("releaseType"), ef.get("customFormats")))
mock_stack.stuck_world(W); qr = get("/radarr/api/v3/queue?pageSize=10")["records"]; W["queue"]["sonarr"] = [mock_stack.queue_record("sonarr", id=9, seriesId=1, episodeId=104, downloadId="X")]
for app, recs in (("radarr", qr), ("sonarr", get("/sonarr/api/v3/queue?pageSize=10")["records"])):   # F16: queue entries built over the recorded ones
    real = keys_of(mock_stack.sample(f"{app}/queue", ("records", 0))); check(f"fake {app} queue entries have every real field", not real or not (real - keys_of(recs)), sorted(real - keys_of(recs))[:8])
srv.shutdown(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
