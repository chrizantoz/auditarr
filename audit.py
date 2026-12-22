#!/usr/bin/env python3
"""media-audit v2: finds library problems Healarr does not look for, and (optionally, gated) fixes them.

Sources: Sonarr / Radarr / Whisparr v3 APIs, ffprobe (incremental header read), sidecar subtitle files,
Bazarr wanted list, a walk of the arr root folders for orphans.

Write actions, each independently gated (off|dryrun|on):
  ARR_RESCAN   (default on)  ask the arr to rescan ONE series/movie whose stored media info is stale. Harmless.
  REMEDIATE    (default off) delete a bad file and ask the arr to search again. Also needs REMEDIATE_CONFIRM.
  PAPERCLIP    (default on if token mounted) file one issue per run with the new high findings for the media agent.

Checks (code -> meaning):
  MISSING_FILE, ZERO_SIZE, CORRUPT_HEADER, NO_AUDIO, NO_VIDEO
  WRONG_LANGUAGE    audio is neither the title's original language nor a preferred one
  DUB_NOT_WANTED    title tagged audit-lang-xxx in the arr but file has no xxx audio
  NO_SUBS           no preferred audio AND no preferred subtitle (embedded or sidecar)
  UND_AUDIO_NO_SUBS audio untagged and no subtitles anywhere (low)
  RUNTIME_SHORT / RUNTIME_LONG   vs expected runtime (multi-episode files summed)
  BAD_DURATION_HEADER  container says one length, the streams end at another (Plex shows the wrong runtime) -> 'fix header' remux
  RUNTIME_DISAGREE  ffprobe vs arr media info (stale scan)  -> triggers ARR_RESCAN
  RES_MISLABELED    picture smaller than the quality tag says
  AUDIO_OFFSET      audio start_time >0.3s from video
  SAMPLE_FILE       tiny file where a full episode/movie is expected
  TITLE_MISMATCH    embedded title tag looks like a different episode/movie (low)
  DV_PROFILE5       Dolby Vision profile 5, no HDR10 fallback -> green/purple on non-DV players
  DV_PROFILE7       Dolby Vision profile 7 (dual layer) -> most players fall back to HDR10 (low)
  HI10P             10-bit H.264 -> no hardware decode, Plex software-transcodes
  AV1               AV1 video (low)
  INTERLACED        interlaced video (low)
  MP4_IN_MKV        an MP4 file with a .mkv name: default tracks cannot be set, some players misread it -> 'Rewrap the file' (low)
  CONTAINER_MISNAMED  #39: the other way round - Matroska under a .mp4/.m4v/.avi name, or MP4 and AVI swapped -> rename to the real ending (low)
  TRUEHD_ONLY       only TrueHD/DTS-HD audio, no lossy fallback track (low)
  DUB_ONLY          anime whose file has no Japanese / original-language audio track (dub-only release)
  MISSING_EPISODE / MISSING_MOVIE   monitored, released >= MISSING_MIN_DAYS ago, no file (medium within a year, low if older)
  FILE_GONE         #139: an episode/movie the arr listed a file for on the last run has none now (medium; a whole folder is one row)
  ORPHAN_FILE       video file on disk that no arr knows about (folders listed in ORPHAN_SKIP are not walked)
  DUPLICATE_VIDEO   orphan whose SxxEyy matches a managed file in the same folder
  PLEX_MISSING      the arr has the file but Plex never indexed it (folder refresh is triggered automatically)
  DOWNLOAD_STUCK / IMPORT_STUCK   F16: a queue entry not finished after STUCK_DOWNLOAD_DAYS, failed/stalled, or finished but not imported after STUCK_IMPORT_HOURS
                                  -> 'Take off the queue' (arr queue only: removeFromClient=false, blocklist=false; the download stays in the client)
  INDEXER_DOWN      F16: the arr's own health warning that indexers keep failing or none can search

Today-page notices (never rows): NIGHT_LOSS: more than NIGHT_LOSS_FILES files gone or no longer listed between two audits, from one title
(with what the app's History says) or from one app's titles together, or most of an app's library gone at once (one line, no names);
RECYCLE_BIN: an app whose recycling bin is not set, asked at most once a day, with a 'Got it' per app and never counted in "N need you".

v2.3 additions: Plex folder refresh after every action, Plex-vs-arr reconciliation, tracked re-grabs (verify the replacement,
auto-restore the original after REGRAB_WAIT_DAYS), Bazarr subtitle search button, UI-saved settings (kv), run history, /health 503 when stale.
"""
import os, re, sys, json, time, sqlite3, hashlib, subprocess, threading, datetime, argparse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

E = os.environ.get
CONFIG_DIR   = E("CONFIG_DIR", "/config"); REPORT_DIR = os.path.join(CONFIG_DIR, "reports")
DB_PATH      = os.path.join(CONFIG_DIR, "state.db"); IGNORE_FILE = os.path.join(CONFIG_DIR, "ignore.txt")
ARR_DIR      = E("ARR_CONFIG_DIR", "/arr")
HOST_IP      = E("HOST_IP", "")   # the docker host where the arrs answer; blank = every address must be given explicitly (Setup tab or *_URL env)
PREF_AUDIO   = set(E("PREFERRED_AUDIO", "eng").split(",")); PREF_SUBS = set(E("PREFERRED_SUBS", "eng").split(","))
PROBE_WORKERS= int(E("PROBE_WORKERS", "4")); PROBE_MAX = int(E("PROBE_MAX", "20000")); PROBE_VERSION = 4   # 3: the track flags (default, forced, cover picture) are really read; 4: subtitle line counts (a forced flag on a dialogue track)
RUN_AT       = E("RUN_AT", "05:00"); HTTP_PORT = int(E("HTTP_PORT", "3091"))
NTFY_URL     = E("NTFY_URL", ""); NTFY_TOKEN_FILE = E("NTFY_TOKEN_FILE", ""); NTFY_MIN_SEV = E("NTFY_MIN_SEVERITY", "medium")
REPORT_URL   = E("REPORT_URL", f"http://{HOST_IP}:{HTTP_PORT}/latest.html")
SKIP_RUNTIME_APPS = set(E("SKIP_RUNTIME_APPS", "whisparr,sportarr").split(",")); SKIP_LANG_APPS = set(E("SKIP_LANG_APPS", "whisparr,sportarr").split(","))   # sports broadcasts carry no subtitles and rarely a language tag; the first Sportarr audit raised 36 language findings and would have queued AI subtitles for each   # sports events have no reliable expected runtime
SKIP_TITLE_APPS = set(E("SKIP_TITLE_APPS", "whisparr,sportarr").split(","))
SKIP_MISSING_APPS = set(E("SKIP_MISSING_APPS", "sportarr").split(","))   # a sports guide lists every game; "not downloaded" there is a choice, not a gap   # scene releases there carry site/ad titles
PLAYER_CHECKS = E("PLAYER_CHECKS", "1") == "1"; ORPHAN_SCAN = E("ORPHAN_SCAN", "1") == "1"
# --- write gates ---
ARR_RESCAN   = E("ARR_RESCAN", "on"); ARR_RESCAN_MAX = int(E("ARR_RESCAN_MAX", "40")); RESCAN_COOLDOWN_DAYS = 7
REMEDIATE    = E("REMEDIATE", "off"); REMEDIATE_CONFIRM = E("REMEDIATE_CONFIRM", "")
READ_ONLY    = E("READ_ONLY", "0") == "1"; WRITE_LEDGER = []   # staging: every attempt to change an arr, Bazarr, Plex or a media file is refused and counted
class ReadOnly(RuntimeError): pass
def guard_write(what):
    """Hard stop in READ_ONLY mode - independent of the per-feature gates, so a new nightly feature cannot leak writes from staging."""
    if not READ_ONLY: return
    WRITE_LEDGER.append((time.time(), str(what)[:160])); log(f"READ_ONLY: refused {what}")
    raise ReadOnly(f"read-only mode: {what}")
INFLIGHT = {"n": 0}   # UI actions being executed right now (a deploy waits for 0 so a remux is never killed half-way)
DEPS = {}   # service -> {"ok": bool, "error": str, "ts": float}; filled during a run, shown in /health and the Today panel
def note_flake(service, what, error):
    """Q21 flakiness ledger: a call that failed and then worked, or a service that was down and came back. Shown on the History tab."""
    try:
        c = sqlite3.connect(DB_PATH, timeout=30); c.execute("CREATE TABLE IF NOT EXISTS flake(ts REAL, service TEXT, what TEXT, error TEXT)")
        c.execute("INSERT INTO flake VALUES(?,?,?,?)", (time.time(), str(service)[:60], str(what)[:120], str(error)[:160])); c.execute("DELETE FROM flake WHERE ts < ?", (time.time() - 30 * 86400,)); c.commit(); c.close()
    except Exception as e: log("flake ledger:", repr(e))
def dep_status(name, ok, error=""):
    was = DEPS.get(name)
    DEPS[name] = {"ok": bool(ok), "error": str(error)[:160], "ts": time.time()}
    if not ok: log(f"DEPENDENCY DOWN: {name} - {str(error)[:120]}")
    elif was and not was["ok"]: note_flake(name, "was unreachable, answers again", was.get("error", ""))
def degraded(): return sorted(k for k, v in DEPS.items() if not v["ok"])
TRUST_PROXY_AUTH = E("TRUST_PROXY_AUTH", "0") == "1"   # 1 = a Remote-User header from your reverse proxy (Authelia etc.) counts as a login
AUTH = {"loaded": False, "conf": None}
LOCAL_NO_LOGIN_ENV = E("LOCAL_NO_LOGIN", "")   # 1 = no sign-in for a browser on your own network that talks to the port directly; 0 = always sign in; empty = the Setup checkbox decides
PROXY_HEADERS = ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP", "Forwarded", "CF-Connecting-IP", "CF-Ray", "True-Client-IP", "Via", "Tailscale-Funnel-Request")
def local_no_login(conn=None):
    """Is 'no sign-in on my own network' on? The env wins; otherwise the Setup checkbox (kv local_no_login)."""
    if LOCAL_NO_LOGIN_ENV in ("0", "1"): return LOCAL_NO_LOGIN_ENV == "1"
    c = conn or db()
    try: r = c.execute("SELECT v FROM kv WHERE k='local_no_login'").fetchone(); return bool(r and r[0] == "1")
    finally:
        if conn is None: c.close()
def direct_local(ip, headers):
    """A browser on your own network talking to the port itself: a private or tailnet address AND no header any reverse proxy, tunnel
    or CDN adds. Through a domain (NPM, Traefik, Caddy, Cloudflare, Tailscale Funnel) one of those headers is always there, so the
    domain keeps asking for the sign-in even though the proxy itself sits on a private address."""
    import ipaddress
    if any(headers.get(h) for h in PROXY_HEADERS): return False
    try: a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError: return False
    if getattr(a, "ipv4_mapped", None): a = a.ipv4_mapped
    return a.is_private or a.is_loopback or (a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"))
SAY_OTHER_SITE = "Auditarr takes changes only from its own page, not from another website."   # plain sentences of the request checks, linted in tests/plain_language.py
SAY_SEND_AS_PAGE = "Auditarr takes changes only in the form its own page sends them."
SAY_READ_ONLY = "This copy of Auditarr is set to read-only, so it changes nothing."
def _site(netloc):
    """'Box.lan:3091' -> 'box.lan:3091', 'example.com:443' -> 'example.com' (the usual web ports are left out on both sides); None if unreadable."""
    from urllib.parse import urlsplit
    try: u = urlsplit("//" + (netloc or "").strip()); host, port = (u.hostname or ""), u.port
    except ValueError: return None
    return (host + (f":{port}" if port not in (None, 80, 443) else "")) if host else None
def cross_site(headers):
    """#D: True when the browser says another website's page sent this request (a hidden form or script on a page you visit). Browsers say
    so in Sec-Fetch-Site; older ones only in Origin/Referer, which must then name this page's own address (the Host the browser used, the
    host a reverse proxy passes on, or PUBLIC_URL). A request without any of these browser headers (a script, curl, the stack test) is not
    refused here: the sign-in and the content-type rule still apply to it."""
    fs = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if fs in ("same-origin", "none"): return False   # the page itself, or an address typed or bookmarked in the browser
    if fs == "cross-site": return True
    src = (headers.get("Origin") or "").strip() or (headers.get("Referer") or "").strip()
    if not src: return bool(fs)   # 'same-site' (another page of the same domain) must show where it came from
    from urllib.parse import urlsplit
    try: u = urlsplit(src)
    except ValueError: return True
    if u.scheme not in ("http", "https") or not u.netloc: return True   # includes Origin: null (a sandboxed frame, a file, a redirect)
    ours = {_site(headers.get("Host"))} | {_site(h) for h in (headers.get("X-Forwarded-Host") or "").split(",")} | {_site(urlsplit(E("PUBLIC_URL") or "").netloc)}
    ours.discard(None); return _site(u.netloc) not in ours
def sent_as_json(headers):
    """#D: the page sends every change as application/json. A plain form or text body is what another site can send without asking the
    browser first, so a change in any other form is refused."""
    return (headers.get("Content-Type") or "").split(";")[0].strip().lower() == "application/json"
BODY_SHAPE = {   # QA r4 M1/M2: what each change may carry. One check where the request comes in (body_shape), instead of one per button.
    "/api/act": {"id": "text", "action": "text", "lang": "text"}, "/api/act_bulk": {"ids": "texts", "action": "text", "lang": "text"},
    "/api/ignore": {"id": "text", "code": "text", "show": "text"}, "/api/restore": {"dest": "text"}, "/api/purge": {"kind": "text"},
    "/api/settings": {"set": "values", "reset": "all-or-texts"}, "/api/orphan_skip": {"folder": "text"},
    "/api/whisper": {"show": "text", "movie": "text", "season": "whole"}, "/api/subsync": {"show": "text", "movie": "text", "season": "whole"},
    "/api/retry_job": {"id": "whole"}, "/api/search_show": {"show": "text"}, "/api/hook_setup": {"app": "text"},
    "/api/test_connection": {"kind": "text", "url": "text", "key": "text"}, "/api/archive": {"id": "text"}, "/api/whisper_progress": {"lines": "list", "container": "text"},
    "/api/recycle_ok": {"app": "text"}}
SHAPE_WORDS = {"text": "text", "whole": "a whole number", "texts": "a list of texts", "values": "a group of settings, each with one text or number as its value", "all-or-texts": 'a list of setting names, or "all"', "list": "a list"}
def body_shape(path, body):
    """-> None when the body of a change is usable, else one plain sentence for a 400. An object is required everywhere; the fields named in
    BODY_SHAPE must have their kind when they are sent at all (a missing or empty one is each button's own business)."""
    if not isinstance(body, dict): return 'Send one JSON object, for example {"id": "..."}. This was ' + ("nothing" if body is None else "a list" if isinstance(body, list) else "a single value") + "."
    text = lambda v: isinstance(v, str) and "\x00" not in v
    ok = {"text": text, "whole": lambda v: (isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2 ** 31) or (isinstance(v, str) and re.fullmatch(r"[0-9]{0,9}", v) is not None),
          "texts": lambda v: isinstance(v, list) and all(text(x) for x in v), "list": lambda v: isinstance(v, list),
          "values": lambda v: isinstance(v, dict) and all(isinstance(x, (str, int, float)) for x in v.values()),
          "all-or-texts": lambda v: v == "all" or (isinstance(v, list) and all(text(x) for x in v))}
    for field, kind in BODY_SHAPE.get(path, {}).items():
        if body.get(field) is not None and not ok[kind](body[field]): return f'"{field}" must be {SHAPE_WORDS[kind]}.'
    return None
HOME_NETS = ("10.0.0.0/8", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "::1/128")   # #E: may change things with no password set (plus the docker host, GATEWAY_IP).
# 172.16.0.0/12 is left out on purpose: in Docker that is where other containers come from, a reverse proxy that forwards outside visitors included.
PROXY_NETS = HOME_NETS + ("172.16.0.0/12", "fc00::/7")   # #E: private and loopback addresses, where a reverse proxy can sit: the only places a Remote-User header is believed from
def _ip(ip):
    """'192.168.1.5', '::ffff:192.168.1.5', 'fe80::1%eth0' -> an ipaddress object (IPv4 for a mapped address); None for anything else."""
    import ipaddress
    try: a = ipaddress.ip_address(str(ip or "").split("%")[0])
    except ValueError: return None
    return getattr(a, "ipv4_mapped", None) or a
def ip_in(ip, nets):
    import ipaddress
    a = _ip(ip); return bool(a) and any(a.version == n.version and a in n for n in map(ipaddress.ip_network, nets))
def home_writer(ip):
    """#E: an address that may make changes on an open page (no password): home network, tailnet (100.64.0.0/10, not all of 100/8), this machine, the docker host."""
    a = _ip(ip); return bool(a) and (ip_in(a, HOME_NETS) or bool(GATEWAY_IP and str(a) == GATEWAY_IP))
def proxy_user(ip, headers):
    """#E: the user a reverse proxy says it signed in (Remote-User, as Authelia or Authentik set it). Believed only with TRUST_PROXY_AUTH=1 and only from
    a private or loopback address, where such a proxy sits: from anywhere else anyone can type that header."""
    if not TRUST_PROXY_AUTH or not ip_in(ip, PROXY_NETS): return None
    return (headers.get("Remote-User") or headers.get("X-Remote-User") or "").strip()[:80] or None
def auth_conf(conn=None):
    """{"user","salt","hash","secret"} once a password is set (Setup page or AUTH_USER/AUTH_PASSWORD env); None = open page (LAN model)."""
    if AUTH["loaded"]: return AUTH["conf"]
    c = conn or db()
    try:
        r = c.execute("SELECT v FROM kv WHERE k='auth'").fetchone(); conf = json.loads(r[0]) if r else None
        if conf is None and E("AUTH_USER") and E("AUTH_PASSWORD"): conf = save_account(c, E("AUTH_USER"), E("AUTH_PASSWORD"), persist=True)
    finally:
        if conn is None: c.close()
    AUTH["loaded"] = True; AUTH["conf"] = conf; return conf
def save_account(conn, user, password, persist=True, role="admin"):
    """Store an account (name, salt, password hash) and return the auth record. Named for what it returns: the record, never the password.
    role 'admin' sets the main account; role 'viewer' sets (or with an empty password removes) a read-only account (F9)."""
    import secrets
    old = AUTH.get("conf") or {}
    if role == "viewer":
        if not old: raise ValueError("set the main password first")
        conf = dict(old)
        if not password: conf.pop("viewer", None)
        else:
            if len(password) < 8: raise ValueError("password must be at least 8 characters")
            if (user or "viewer").strip()[:64] == old.get("user"): raise ValueError("the read-only account needs a different name from the main account")
            salt = secrets.token_hex(16); conf["viewer"] = {"user": (user or "viewer").strip()[:64], "salt": salt, "hash": hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()}
    else:
        if len(password or "") < 8: raise ValueError("password must be at least 8 characters")
        if old.get("viewer") and (user or "admin").strip()[:64] == old["viewer"].get("user"): raise ValueError("the main account needs a different name from the read-only account")
        salt = secrets.token_hex(16); h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
        conf = {"user": (user or "admin").strip()[:64], "salt": salt, "hash": h, "secret": old.get("secret") or secrets.token_hex(32), **({"viewer": old["viewer"]} if old.get("viewer") else {})}
    if persist: conn.execute("INSERT OR REPLACE INTO kv VALUES('auth',?)", (json.dumps(conf),)); conn.commit()
    AUTH["loaded"] = True; AUTH["conf"] = conf; return conf
def account_role(conf, user):
    """Which account a username names: 'admin', 'viewer' or None. Decided by the name alone, never by the password."""
    if not conf or not user: return None
    if user == conf.get("user"): return "admin"
    if user == (conf.get("viewer") or {}).get("user"): return "viewer"
    return None
def check_password(conf, user, password):
    """-> 'admin', 'viewer' or None."""
    import hmac
    for role, c in (("admin", conf), ("viewer", conf.get("viewer") or None)):
        if not c: continue
        h = hashlib.pbkdf2_hmac("sha256", (password or "").encode(), c["salt"].encode(), 200_000).hex()
        if user == c["user"] and hmac.compare_digest(h, c["hash"]): return role
    return None
def session_cookie(conf, days=30, role="admin"):
    import hmac; exp = int(time.time()) + days * 86400; user = conf["user"] if role == "admin" else (conf.get("viewer") or {}).get("user", "viewer"); msg = f"{user}|{exp}|{role}"
    return f"{msg}|{hmac.new(conf['secret'].encode(), msg.encode(), 'sha256').hexdigest()}"
def session_user(conf, cookie_header):
    """-> (user, role) or None."""
    import hmac
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k != "auditarr_s" or v.count("|") != 3: continue
        user, exp, role, sig = v.split("|")
        if not hmac.compare_digest(sig, hmac.new(conf["secret"].encode(), f"{user}|{exp}|{role}".encode(), "sha256").hexdigest()) or int(exp) <= time.time(): continue
        if role == "admin" and user == conf["user"]: return user, "admin"
        if role == "viewer" and user == (conf.get("viewer") or {}).get("user"): return user, "viewer"
    return None
LOGIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Auditarr - sign in</title>
<style>:root{--bg:#0e1412;--panel:#151d1a;--line:#243029;--fg:#e1e9e4;--mut:#8fa39a;--acc:#3dd6b4;--acc-ink:#062a22}@media (prefers-color-scheme: light){:root{--bg:#f3f6f4;--panel:#fff;--line:#d5e0da;--fg:#16211c;--mut:#4f6159;--acc:#0a6b56;--acc-ink:#fff}}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}form{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:26px 28px;width:min(360px,92vw)}
h1{font-size:20px;margin:0 0 14px;display:flex;gap:8px;align-items:center}h1 em{font-style:normal;color:var(--acc)}label{display:block;color:var(--mut);font-size:12px;margin:10px 0 3px}input{width:100%;box-sizing:border-box;background:var(--bg);border:1px solid var(--line);color:var(--fg);padding:9px 10px;border-radius:8px;font-size:15px}
button{margin-top:16px;width:100%;background:var(--acc);color:var(--acc-ink);border:0;border-radius:8px;padding:10px;font-size:15px;font-weight:600;cursor:pointer}.err{color:#ff6f6f;margin:8px 0 0;font-size:13px}p.hint{color:var(--mut);font-size:12px;margin:12px 0 0}</style></head>
<body><form method="post" action="/login"><h1>&#128269; Audit<em>arr</em></h1><label>User</label><input name="user" autocomplete="username" autofocus><label>Password</label><input name="password" type="password" autocomplete="current-password">__ERR__<button>Sign in</button>
<p class="hint">Forgot it? Set a new one from the Docker host: <code>AUTH_USER</code> / <code>AUTH_PASSWORD</code> env plus <code>AUTH_RESET=1</code> once.</p></form></body></html>"""
def ledger_only(what):
    """Soft variant for best-effort side effects (pushes, Plex refresh): count it and let the caller return quietly."""
    if READ_ONLY: WRITE_LEDGER.append((time.time(), str(what)[:160])); log(f"READ_ONLY: skipped {what}")
    return READ_ONLY
REMEDIATE_CHECKS = set(E("REMEDIATE_CHECKS", "WRONG_LANGUAGE,RUNTIME_SHORT").split(","))
REMEDIATE_APPS = set(E("REMEDIATE_APPS", "sonarr,radarr").split(",")); REMEDIATE_MAX = int(E("REMEDIATE_MAX", "5"))
REMEDIATE_MIN_AGE_H = float(E("REMEDIATE_MIN_AGE_HOURS", "20")); REMEDIATE_FILE_MIN_AGE_H = float(E("REMEDIATE_FILE_MIN_AGE_HOURS", "24"))
PAPERCLIP    = E("PAPERCLIP", "off"); PAPERCLIP_URL = E("PAPERCLIP_URL", "http://paperclip:3100"); PAPERCLIP_TOKEN_FILE = E("PAPERCLIP_TOKEN_FILE", "/run/secrets/paperclip")
PAPERCLIP_COMPANY = E("PAPERCLIP_COMPANY", ""); PAPERCLIP_AGENT = E("PAPERCLIP_AGENT", ""); PAPERCLIP_MIN_SEV = E("PAPERCLIP_MIN_SEVERITY", "high")
PAPERCLIP_MAX_PER_DAY = 1
TRASH_DIR    = E("TRASH_DIR", "/data/media/.media-audit-trash"); TRASH_DAYS = int(E("TRASH_DAYS", "14"))   # re-grabbed files
TRASH_DAYS_DEDUPE = int(E("TRASH_DAYS_DEDUPE", "3"))                                                        # duplicates: the managed twin still exists
TRASH_DAYS_ARCHIVE = int(E("TRASH_DAYS_ARCHIVE", "30"))                                                      # archived (watched & cold) seasons
TRASH_KEEP = {"dedupe": TRASH_DAYS_DEDUPE, "regrab": TRASH_DAYS, "archive": TRASH_DAYS_ARCHIVE}

# ---------- the lock shared with Dedupearr: one marker per file, in a folder both apps can see ----------
LOCK_DIR = E("LOCK_DIR", os.path.join(os.path.dirname(TRASH_DIR.rstrip("/")), ".fix-locks")); LOCK_STALE_H = float(E("LOCK_STALE_H", "6")); LOCK_APP = "Auditarr"
_LOCKS = {}; _LOCKS_GUARD = threading.Lock()   # marker -> how many times this app holds it right now
class FileBusy(RuntimeError): pass
def _lock_marker(path):
    """The marker is named after the file's number on the disk (its inode), not its name: two names of one file share one lock, and the two
    apps need not see the media under the same folder names."""
    try: return os.path.join(LOCK_DIR, f"{os.stat(path).st_ino}.lock")
    except (OSError, TypeError): return None
def _lock_read(marker):
    """(what the marker says, its age in seconds), or (None, 0) when there is no marker. A marker still being written reads as {}."""
    try: age = time.time() - os.stat(marker).st_mtime
    except OSError: return None, 0
    try:
        with open(marker) as fh: info = json.load(fh)
    except (OSError, ValueError): info = {}
    return (info if isinstance(info, dict) else {}), age
def _lock_theirs(info, age): return info is not None and age <= LOCK_STALE_H * 3600 and info.get("app") != LOCK_APP
def _lock_sentence(info): return f"{info.get('app') or 'Another app'} is working on this file right now ({info.get('what') or 'changing it'}), so nothing was changed; try again in a few minutes"
def lock_holder(path):
    """A sentence naming the other app that is changing this file right now, or '' when nobody is."""
    marker = _lock_marker(path)
    if not marker: return ""
    info, age = _lock_read(marker)
    return _lock_sentence(info) if _lock_theirs(info, age) else ""
def lock_take(path, what):
    """Mark the file as being changed by this app. Returns a token for lock_drop; raises FileBusy when the other app holds it.
    No lock folder (or a read-only one) means no lock: the fix runs as it did before."""
    marker = _lock_marker(path)
    if not marker or READ_ONLY: return None
    with _LOCKS_GUARD:
        if _LOCKS.get(marker): _LOCKS[marker] += 1; return marker
        for _ in (0, 1):
            try:
                if not os.path.isdir(LOCK_DIR): os.mkdir(LOCK_DIR)
                fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                info, age = _lock_read(marker)
                if _lock_theirs(info, age): raise FileBusy(_lock_sentence(info)) from None
                try: os.remove(marker)   # older than LOCK_STALE_H hours, or left behind by this app before a restart
                except OSError: pass
                continue
            except OSError: return None
            with os.fdopen(fd, "w") as fh: json.dump(dict(app=LOCK_APP, what=what, path=path, since=time.time()), fh)
            _LOCKS[marker] = 1; return marker
    raise FileBusy("Another app took this file at the same moment, so nothing was changed; try again in a minute")
def lock_drop(marker):
    if not marker: return
    with _LOCKS_GUARD:
        n = _LOCKS.get(marker, 0) - 1
        if n > 0: _LOCKS[marker] = n; return
        _LOCKS.pop(marker, None)
        try: os.remove(marker)
        except OSError: pass
def lock_sweep():
    """At start-up: markers this app left behind when it was stopped mean nothing any more. A read-only copy (a staged update) never takes a
    marker, and the folder it sees may be the running copy's (same name beside its own trash folder): it clears nothing."""
    if READ_ONLY: return 0
    try: names = os.listdir(LOCK_DIR)
    except OSError: return 0
    n = 0
    for name in names:
        m = os.path.join(LOCK_DIR, name); info, age = _lock_read(m)
        if name.endswith(".lock") and info is not None and (info.get("app") == LOCK_APP or age > LOCK_STALE_H * 3600):
            try: os.remove(m); n += 1
            except OSError: pass
    return n
TAUTULLI_URL = E("TAUTULLI_URL", f"http://{HOST_IP}:8181" if HOST_IP else ""); TAUTULLI_INI = E("TAUTULLI_INI", os.path.join(ARR_DIR, "tautulli.ini"))
DEDUPE       = E("DEDUPE", "off"); DEDUPE_MAX = int(E("DEDUPE_MAX", "50")); DEDUPE_MIN_RUNS = int(E("DEDUPE_MIN_RUNS", "2"))
REMEDIATE_MIN_RUNS = int(E("REMEDIATE_MIN_RUNS", "2"))
# --- Plex ---
PLEX_URL = E("PLEX_URL", f"http://{HOST_IP}:32400" if HOST_IP else ""); PLEX_TOKEN_FILE = E("PLEX_TOKEN_FILE", os.path.join(ARR_DIR, "plex.xml"))
PLEX_PATH_MAP = E("PLEX_PATH_MAP", "/data/media=/data")   # audit-side prefix = plex-side prefix, comma-separated pairs
PLEX_REFRESH = E("PLEX_REFRESH", "on"); PLEX_CHECK = E("PLEX_CHECK", "on"); PLEX_MIN_AGE_H = float(E("PLEX_MIN_AGE_HOURS", "12")); PLEX_REFRESH_MAX = int(E("PLEX_REFRESH_MAX", "25"))
REGRAB_WAIT_DAYS = float(E("REGRAB_WAIT_DAYS", "4")); STALE_HOURS = float(E("STALE_HOURS", "30"))
SUBGEN_DEFAULT = [u for u in "http://whisper-router:9000,http://subgen-verify:9000,http://subgen:9000".split(",") if u]   # #150: the usual container names; used only when they resolve here (whisper_setup)
SUBGEN_URLS = [u for u in E("SUBGEN_URLS", ",".join(SUBGEN_DEFAULT)).split(",") if u]   # router = a GPU box first, the server's CPU as backup
WHISPER_GPU_URL = E("WHISPER_GPU_URL", ""); WHISPER_GPU_NAME = E("WHISPER_GPU_NAME", "GPU transcriber"); WHISPER_CPU_NAME = E("WHISPER_CPU_NAME", "CPU transcriber")   # optional: a faster-whisper/subgen endpoint on a GPU box
ENGINE_NAMES = {"subgen": WHISPER_CPU_NAME, "subgen-verify": "CPU · content-check clips", "subgen-gpu (desktop)": WHISPER_GPU_NAME}
DOCKER_API = E("DOCKER_API", "http://dockersocket:2375")                      # wollomatic socket-proxy: GET /containers/(subgen|subgen-verify)/logs only
WHISPER_CONTAINERS = [c for c in E("WHISPER_CONTAINERS", "subgen,subgen-verify").split(",") if c]   # Whisper endpoints for 'verify content' (first reachable wins; the -verify one is a small dedicated instance)
PLEX_WEB = E("PLEX_WEB", "https://app.plex.tv/desktop/#!/server/{mid}/details?key=%2Flibrary%2Fmetadata%2F{rk}")   # or http://HOST:32400/web/index.html#!/server/{mid}/details?key=...
ARR_APPS = (("sonarr", 8989, "series"), ("radarr", 7878, "movie"), ("whisparr", 6969, "series"), ("sportarr", 1867, "series"))   # every arr-shaped app: name, default port, what it manages (Sportarr is a Sonarr build for sports)
ARR_KINDS = tuple(a[0] for a in ARR_APPS); OPTIONAL_ARRS = {"whisparr", "sportarr"}
ARR_LINK = {a: E(f"{a.upper()}_LINK_BASE") for a in ARR_KINDS}   # public URLs for the arr links, default = the API base
ALLOW_RUN_OVERRIDES = E("ALLOW_RUN_OVERRIDES", "1") == "1"   # GET /run?DEDUPE=on&DEDUPE_MAX=3 for one supervised run
OVERRIDABLE = {"REMEDIATE_CHECKS","DEDUPE","DEDUPE_MAX","DEDUPE_MIN_RUNS","REMEDIATE","REMEDIATE_MAX","REMEDIATE_MIN_RUNS","REMEDIATE_MIN_AGE_HOURS","REMEDIATE_FILE_MIN_AGE_HOURS","ARR_RESCAN","PAPERCLIP"}
# settings the UI may change persistently (stored in the kv table). Precedence: per-run /run?KEY= override > UI-saved > container env > default.
SETTABLE = {   # env name: (kind, default, help)
 "SONARR_URL": ("url", "", "Sonarr address, e.g. http://192.168.1.10:8989 (blank = SONARR_URL env or http://HOST_IP:8989)"), "SONARR_APIKEY": ("secret", "", "Sonarr API key (Settings > General); blank = env or the mounted config.xml"),
 "RADARR_URL": ("url", "", "Radarr address, e.g. http://192.168.1.10:7878"), "RADARR_APIKEY": ("secret", "", "Radarr API key; blank = env or the mounted config.xml"),
 "WHISPARR_URL": ("url", "", "Whisparr address (optional)"), "WHISPARR_APIKEY": ("secret", "", "Whisparr API key (optional)"),
 "SPORTARR_URL": ("url", "", "Sportarr address (optional)"), "SPORTARR_APIKEY": ("secret", "", "Sportarr API key (optional)"),
 "BAZARR_URL": ("url", "", "Bazarr address, e.g. http://192.168.1.10:6767"), "BAZARR_APIKEY": ("secret", "", "Bazarr API key (Settings > General); blank = env or the mounted config.yaml"),
 "PROWLARR_URL": ("url", "", "Prowlarr address, e.g. http://192.168.1.10:9696 (optional): the indexers Prowlarr reports as failing join the indexer check"), "PROWLARR_APIKEY": ("secret", "", "Prowlarr API key (optional; Settings > General); blank = env or the mounted config.xml"),
 "DEDUPEARR_URL": ("url", "", "Dedupearr address, e.g. http://192.168.1.10:3092 (optional): its summary of the disk joins the daily phone message"), "DEDUPEARR_KEY": ("secret", "", "Dedupearr key (optional): only when Dedupearr asks for a sign-in. The same text as DIGEST_KEY on its container"),
 "PLEX_URL": ("url", "", "Plex address, e.g. http://192.168.1.10:32400"), "PLEX_TOKEN": ("secret", "", "Plex token (X-Plex-Token); blank = env or the mounted Preferences.xml"),
 "HOOK_URL": ("url", "", "the address Sonarr and Radarr use to reach Auditarr for the import hook, e.g. http://192.168.1.10:3091 - one they can open directly, with no sign-in page in front (blank = http://HOST_IP:HTTP_PORT, else PUBLIC_URL)"),
 "WHISPER_URLS": ("urls", "", "Whisper (speech-to-text) address for the subtitle timing check, the spoken-language check and the content check of files without subtitles, e.g. http://192.168.1.10:9000 (whisper-asr-webservice or subgen); several = comma list, the first that answers is used. Blank = SUBGEN_URLS on the container, else the usual container names when they resolve here, else Bazarr's own Whisper provider; none of these = Whisper is not set up and those checks are skipped"),
 "DEVICES": ("csv", "", "players you own, comma list of keys (ps5, shield, lg-tv, ...): compatibility notes then name the affected player or disappear; blank = generic notes"),
 "DEDUPE": ("mode", "off", "quarantine unmanaged duplicate files next to the arr-managed copy"),
 "DEDUPE_MAX": ("int", "50", "max duplicates quarantined per run"), "DEDUPE_MIN_RUNS": ("int", "2", "a duplicate must be seen this many runs first"),
 "REMEDIATE": ("mode", "off", "quarantine a bad file and have the arr search again (needs REMEDIATE_CONFIRM in the container env for 'on')"),
 "REMEDIATE_CHECKS": ("csv", "WRONG_LANGUAGE,RUNTIME_SHORT", "which high/critical checks remediation acts on"),
 "REMEDIATE_MAX": ("int", "5", "max files re-grabbed per run"), "REMEDIATE_MIN_RUNS": ("int", "2", "finding must persist this many runs"),
 "REMEDIATE_MIN_AGE_HOURS": ("num", "20", "finding must be at least this old"), "REMEDIATE_FILE_MIN_AGE_HOURS": ("num", "24", "file must have been imported at least this long ago"),
 "REGRAB_WAIT_DAYS": ("num", "4", "if nothing is imported this many days after a re-grab, restore the original from the trash"),
 "ARR_RESCAN": ("mode", "on", "ask the arr to rescan a series/movie whose media info is stale"),
 "PAPERCLIP": ("mode", "off", "file one read-only Paperclip issue per day with new high findings (needs a Paperclip instance; off by default)"), "PAPERCLIP_MIN_SEVERITY": ("sev", "high", "minimum severity handed to Paperclip"),
 "PLEX_REFRESH": ("onoff", "on", "tell Plex to rescan the folder after every file action"), "PLEX_CHECK": ("onoff", "on", "flag arr files that Plex has not indexed (PLEX_MISSING)"),
 "PLEX_MIN_AGE_HOURS": ("num", "12", "ignore files newer than this for PLEX_MISSING"),
 "MISSING_MIN_DAYS": ("int", "3", "flag monitored episodes/movies released at least this many days ago that still have no file (0 = off)"),
 "NIGHT_LOSS_FILES": ("int", "50", "when one audit finds more than this many files gone or no longer listed since the audit before, from one show or movie or from all of one app's titles together, Today says so with the count and what the app's History says; most of a library gone at once is one line for the app. Never a row, never a push of its own (0 = off)"),
 "ORPHAN_SKIP": ("paths", "", "folders the check for unknown files leaves alone, as full paths the way Auditarr sees them (comma list, e.g. /data/media/tv/Anime): files below them never become an Unknown file or Duplicate file row and the walk does not go into them; every other folder is still checked. A comma inside a folder name is fine (a new folder starts only where ',/' follows)"),
 "STUCK_DOWNLOAD_DAYS": ("num", "3", "F16: a download still not finished this many days after it was grabbed becomes a finding with a 'Take off the queue' button (0 = off)"),
 "STUCK_IMPORT_HOURS": ("num", "24", "F16: a finished download the app could not bring into the library, or one the download client reports as failed, becomes a finding this many hours after it was grabbed (0 = off)"),
 "INDEXER_CHECK": ("onoff", "on", "F16: the apps' own warnings about indexers that keep failing, or none left to search with, become findings"),
 "ANIME_ORIGINAL_AUDIO": ("onoff", "on", "flag anime files that have no Japanese (original-language) audio track as DUB_ONLY"),
 "AUTO_VERIFY": ("mode", "on", "nightly: run the content check on new runtime/title findings (max AUTO_VERIFY_MAX per night)"),
 "AUTO_VERIFY_MAX": ("int", "10", "max content checks queued per night"),
 "AUTO_WHISPER": ("mode", "on", "nightly: queue AI subtitles for files Bazarr has found nothing for in AUTO_WHISPER_DAYS days (NO_SUBS / UND_AUDIO_NO_SUBS; max AUTO_WHISPER_MAX per night)"),
 "AUTO_WHISPER_MAX": ("int", "10", "max AI-subtitle jobs queued per night"), "AUTO_WHISPER_DAYS": ("int", "3", "days a no-subtitles finding must stay open before AI subtitles are queued"),
 "AUTO_WHISPER_IMPORT_MINUTES": ("int", "0", "after a new download (import hook): if Bazarr still has no subtitles this many minutes later, make AI subtitles right away (0 = only the nightly AUTO_WHISPER_DAYS rule)"),
 "WATCH_PRIORITY": ("mode", "on", "every 5 minutes: whatever someone is watching in Plex right now, or has next up on their Home, gets its missing subtitles first - a Bazarr search straight away, then AI subtitles if Bazarr still has nothing WATCH_PRIORITY_MINUTES later, both ahead of every other job"),
 "WATCH_PRIORITY_MINUTES": ("int", "20", "how long Bazarr gets to find subtitles for something being watched before AI subtitles are made"),
 "AUTO_SUBSYNC": ("mode", "on", "nightly: check subtitle timing on files whose external subtitles changed in the last AUTO_SUBSYNC_DAYS days and on what people are watching - Whisper listens to three short samples and compares them with the subtitle times; out-of-sync files become findings with a Re-time button"),
 "AUTO_SUBSYNC_MAX": ("int", "6", "max subtitle timing checks per night (about a minute each on the GPU)"),
 "AUTO_AUDIO_LANG": ("mode", "on", "nightly: for files whose audio carries no language label (Unknown language rows), Whisper listens to a short sample and the audio is labelled with the language it hears - English means no subtitles are needed and the row clears; other languages get subtitles the usual way"),
 "AUTO_AUDIO_LANG_MAX": ("int", "10", "max spoken-language detections per night (about 20 seconds each on the GPU)"),
 "HARDSUB_CHECK": ("onoff", "on", "for files reported without subtitles: look at eight frames from the lower part of the picture for lettering painted into the video (burned-in subtitles); when found, the row says so instead of 'no subtitles' and offers a frame to look at"),
 "HARDSUB_MAX": ("int", "150", "max files whose frames are inspected per night (a few seconds each)"), "AUTO_SUBSYNC_DAYS": ("int", "7", "external subtitles newer than this many days get their timing checked"),
 "AUTO_ACCEPTLANG": ("mode", "on", "nightly: when every file of a season is in one language the arr did not expect, tag the title audit-lang-xxx (same as the accept-language button)"),
 "AUTO_ACCEPTLANG_MIN_FILES": ("int", "3", "a season needs at least this many files, all in the same language, before it is accepted automatically"),
 "QUIET_HOURS": ("window", "", "F21: heavy background work (AI subtitles, speech checks, the nightly time-bar repairs) waits inside this daily window, e.g. 18:00-23:00 (may cross midnight); empty = never. Presses on the page and subtitles for what someone is watching never wait"),
 "QUIET_WHEN_STREAMING": ("onoff", "on", "F21: heavy background work waits while Plex is playing something, so a stream never stutters; it starts again within a minute or two of the stream ending"),
 "AUTO_FIXHEADER": ("mode", "on", "nightly: repair files whose container length lies (lossless remux, original to trash; max 10 per night)"),
 "SUBTAG": ("mode", "on", "nightly: sniff untagged embedded subtitle tracks and write the language tag (mkv only, English/Japanese/Russian detected from the text)"),
 "SUBTAG_MAX": ("int", "100", "max files sub-tagged per run"),
 "TRASH_DAYS": ("int", "14", "keep re-grabbed/orphan files in the trash this many days"), "TRASH_DAYS_ARCHIVE": ("int", "30", "keep archived (watched & cold) seasons in the trash this many days"),
 "TRACK_PREFS": ("mode", "on", "nightly: set the default audio/subtitle flags in MKVs and Plex's remembered selection to what PREFER_DUBS, PREFERRED_AUDIO and PREFERRED_SUBS say"),
 "TRACK_PREFS_MAX": ("int", "1000", "max files whose MKV default flags are rewritten per night"),
 "PLEX_SELECT_MAX": ("int", "2000", "max Plex items whose selected audio/subtitle stream is set per night"),
 "WATCH_STATS": ("onoff", "on", "nightly: combine Tautulli plays, Plex watched counts and file sizes into the Space tab"),
 "COLD_DAYS": ("int", "180", "a fully watched season counts as cold when nobody played it for this many days"),
 "NEVER_WATCHED_DAYS": ("int", "365", "never-played titles are listed once they are this old"),
 "SPACE_MIN_GB": ("num", "3", "ignore seasons/movies smaller than this in the Space tab"), "TRASH_DAYS_DEDUPE": ("int", "3", "keep duplicates in the trash this many days"),
 "PREFERRED_AUDIO": ("csv", "eng", "your language(s) for audio, ISO 639-2 (first one = the one the night picks when PREFER_DUBS is on)"), "PREFERRED_SUBS": ("csv", "eng", "your language(s) for subtitles, ISO 639-2 (first one = the one the night picks)"),
 "PREFER_DUBS": ("onoff", "off", "how the night picks the default audio: off = every title in its original language with subtitles in your language (anime in Japanese, Korean drama in Korean); on = dubbed in your language whenever the file has it, original language only when it does not"),
 "NTFY_MIN_SEVERITY": ("sev", "medium", "push a notification for new findings at or above this severity"),
 "STALE_HOURS": ("num", "30", "/health reports 503 when the last run is older than this"),
}
_NAME_MAP = {"REMEDIATE_MIN_AGE_HOURS": "REMEDIATE_MIN_AGE_H", "REMEDIATE_FILE_MIN_AGE_HOURS": "REMEDIATE_FILE_MIN_AGE_H", "NTFY_MIN_SEVERITY": "NTFY_MIN_SEV",
             "PAPERCLIP_MIN_SEVERITY": "PAPERCLIP_MIN_SEV", "PLEX_MIN_AGE_HOURS": "PLEX_MIN_AGE_H"}
SETTINGS = {}   # UI-saved overrides (kv 'settings')
OVR = {}        # per-run overrides, set by /run?KEY=VAL, cleared after the run
CHECK_SWITCH = {"INDEXER_DOWN": "INDEXER_CHECK"}   # H5: checks about an app, not a title -> the setting that switches them off. 'Ignore everywhere' turns that setting off (shown on Settings, one click to undo)
NUMBER_RANGE = {"STALE_HOURS": (1, 87600), "AUTO_ACCEPTLANG_MIN_FILES": (1, 100000)}   # QA r4 M7: the settings whose lowest/highest value is not the one their name gives (number_range)
def number_range(name):
    """M7: (lowest, highest) value of a number setting. Days up to ten years, hours the same, minutes up to a week, counts up to 100000; never below 0."""
    return NUMBER_RANGE.get(name) or ((0, 3650) if "DAYS" in name else (0, 87600) if "HOURS" in name else (0, 10080) if "MINUTES" in name else (0, 100000))
_NUMBER_SAID = set()
def usable_number(name, raw):
    """M7: a number setting as it is used. A value outside its range (saved by an older build, typed into the container's settings, or sent with /run)
    must not stop the nightly audit: it is pulled to the nearest end of the range - or, when it is no number at all (nan, text), to the container's value or the default -
    and the log says so once, in one line."""
    kind, default = SETTABLE[name][:2]; lo, hi = number_range(name); txt = str(raw).strip()
    def num(t):
        try: return int(t) if kind == "int" else float(t)
        except (ValueError, OverflowError, TypeError): return None
    n = num(txt); env = (E(name) or "").strip()
    if n is not None and lo <= n <= hi: return txt
    use = (env if num(env) is not None and lo <= num(env) <= hi else default) if n is None or n != n else str(lo if n < lo else hi)
    if (name, txt) not in _NUMBER_SAID: _NUMBER_SAID.add((name, txt)); log(f"setting {name}: the saved value {txt[:40]!r} cannot be used (it must be between {lo} and {hi}) - using {use} until it is changed in Settings")
    return use
def setting(name):
    """Effective string value of a settable knob; a number setting always within its range (M7)."""
    v = saved_setting(name); return usable_number(name, v) if SETTABLE[name][0] in ("int", "num") else v
def saved_setting(name):
    """Effective raw string value of a settable knob."""
    if name in OVR: return str(OVR[name])
    if name in CHECK_SWITCH.values() and name in ignore_switched_off(): return "off"   # H5: an earlier 'Ignore everywhere' line in ignore.txt is that check's setting being off, until Settings turns it on
    if name in SETTINGS: return str(SETTINGS[name])
    v = E(name); return v if v is not None else SETTABLE[name][1]
def validate_setting(name, value):
    kind = SETTABLE[name][0]; value = str(value).strip()
    if kind == "mode" and value not in ("off", "dryrun", "on"): raise ValueError(f"{name}: must be off, dryrun or on")
    if kind == "onoff" and value not in ("off", "on"): raise ValueError(f"{name}: must be on or off")
    if kind == "sev" and value not in SEV_RANK: raise ValueError(f"{name}: must be low, medium, high or critical")
    if kind in ("int", "num"):   # QA r4 M7: a number has a lowest and a highest value; nan and inf are no numbers here
        if kind == "int" and not re.fullmatch(r"-?\d+", value): raise ValueError(f"{name}: must be a whole number")
        try: n = int(value) if kind == "int" else float(value)
        except ValueError: n = None
        if kind == "num" and n is None: raise ValueError(f"{name}: must be a number")
        lo, hi = number_range(name)
        if n is None or not lo <= n <= hi: raise ValueError(f"{name}: must be between {lo} and {hi}")   # n None: more digits than a number can have; nan compares false
        if kind == "int": value = str(n)
    if kind == "csv": value = ",".join(p.strip() for p in value.split(",") if p.strip()) or SETTABLE[name][1]
    if name == "HOOK_URL":
        value = value.rstrip("/")
        if value and not re.fullmatch(r"https?://[^/\s?#]+(/[^\s?#]*)?", value): raise ValueError("HOOK_URL: an address like http://192.168.1.10:3091 (starting with http:// or https://)")
    if name == "DEVICES":
        unknown = [d for d in value.split(",") if d and d not in DEVICE_PROFILES]
        if unknown: raise ValueError(f"DEVICES: unknown player key(s) {unknown}; choose from {', '.join(DEVICE_PROFILES)}")
    if kind == "window" and value and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d\s*-\s*([01]?\d|2[0-3]):[0-5]\d", value): raise ValueError(f"{name}: write it as start-end, for example 18:00-23:00")
    if kind == "window": value = re.sub(r"\s+", "", value)
    if kind == "url" and value and not re.match(r"^https?://[^\s/]+", value): raise ValueError(f"{name}: must start with http:// or https:// and name a host")
    if kind == "url": value = value.rstrip("/")
    if kind == "urls":   # #150: one or more web addresses, comma list (spaces between them are fine)
        urls = split_urls(value); bad = [u for u in urls if not web_address(u)]
        if bad: raise ValueError(f"{name}: {bad[0][:80]} is not a web address; write it like http://192.168.1.10:9000 (several: separate them with commas)")
        value = ",".join(dict.fromkeys(urls))
    if kind == "paths":
        folders, bad = parse_skip(value)
        if bad: raise ValueError(f"{name}: {bad[0]}")
        value = ",".join(folders)
    return value
def web_address(u):
    """#150: http(s)://host[:port][/path] with a real host (QA r7 L8: 'http://:9000' is no address) and a port that is a number."""
    if not re.fullmatch(r"https?://[^\s/?#,]+(/[^\s?#,]*)?", str(u or "")): return False
    try: sp = urllib.parse.urlsplit(u); sp.port
    except ValueError: return False
    return bool(sp.hostname)
def split_urls(value):
    """'http://a:9000, http://b:9000/' -> ['http://a:9000', 'http://b:9000']: a comma or a space between addresses, no slash at the end."""
    return [u.strip().rstrip("/") for u in re.split(r"[,\s]+", str(value or "")) if u.strip().rstrip("/")]
# ORPHAN_SKIP (#97): folders the walk for unknown files leaves alone. Plain sentences, linted and pinned in tests/plain_language.py.
SAY_SKIP_ONE_FOLDER = "Send one folder at a time, on one line. A folder name with a line break, or with a comma right before a /, cannot be on this list."
SAY_SKIP_FULL_PATH = "Write each folder as a full path that starts with /, for example /data/media/tv/Anime."
SAY_SKIP_NO_UP = "A folder may not contain .. (one level up); write the full path to it instead."
SAY_SKIP_NOT_ALL = "Skipping / would leave nothing to check; to stop looking for unknown files everywhere, switch the check off on the container."
SAY_SKIP_OUTSIDE = "This folder is not inside any Sonarr or Radarr root folder, so the check never looks there anyway."
SAY_SKIP_WHOLE_ROOT = "This folder holds the whole root folder {root}, so nothing in it is checked for unknown files."
SAY_SKIP_ADDED = "{folder} is skipped from now on: {rows} left the list, and every other folder is still checked."
SAY_SKIP_REMOVED = "{folder} is checked for unknown files again: {rows} came back, and the next audit finds any new ones."
SAY_SKIP_ALREADY = "{folder} was already skipped, so nothing changed."
SAY_SKIP_NOT_LISTED = "{folder} was not skipped, so nothing changed."
SAY_SKIP_SAVED = "The check for unknown files now skips {folders}: {closed} left the list and {back} came back."
def count_of(n, one, many=None): return f"{n} {one if n == 1 else (many or one + 's')}"
def split_paths(value):
    """'/a/Anime,/b/Love, Death & Robots' -> ['/a/Anime', '/b/Love, Death & Robots']. Comma-separated like every other list setting; a comma
    starts a new folder only when a / follows it (every folder is a full path), so a comma inside a folder name stays where it is."""
    return [p.strip() for p in re.split(r",\s*(?=/)", str(value or "")) if p.strip()]
def norm_skip(p):
    """One folder of ORPHAN_SKIP, checked and tidied: a full path, no '..', no doubled, '.' or trailing slash. Raises ValueError in plain words."""
    p = str(p or "").strip()
    if not p.startswith("/"): raise ValueError(SAY_SKIP_FULL_PATH)
    if ".." in p.split("/"): raise ValueError(SAY_SKIP_NO_UP)
    p = "/" + os.path.normpath(p).lstrip("/")   # '/a//b/./c/' -> '/a/b/c' (normpath keeps a leading '//', POSIX allows it)
    if p == "/": raise ValueError(SAY_SKIP_NOT_ALL)
    return p
def parse_skip(value):
    """-> (folders, problems): every valid folder once, in the order given, and '<entry>: <why>' for each entry that had to be left out."""
    out, bad = [], []
    for p in split_paths(value):
        try: n = norm_skip(p)
        except ValueError as e: bad.append(f"{p}: {e}"); continue
        if n not in out: out.append(n)
    return out, bad
def under(path, folder):
    """Is `path` the folder itself or anything below it? Plain text, case-sensitive, like the paths the walk produces (no symlinks resolved)."""
    return path == folder or path.startswith(folder.rstrip("/") + "/")
ORPHAN_SKIP = parse_skip(E("ORPHAN_SKIP", ""))[0]   # refresh_globals() keeps it in step with Settings
def refresh_globals():
    """Re-derive the module globals the checks/actions read from the effective settings."""
    g = globals()
    for name, (kind, default, _) in SETTABLE.items():
        v = setting(name); tgt = _NAME_MAP.get(name, name)
        if name in ("PREFERRED_AUDIO", "PREFERRED_SUBS"): g["PREF_AUDIO" if name == "PREFERRED_AUDIO" else "PREF_SUBS"] = set(v.split(","))
        elif kind == "csv": g[tgt] = set(v.split(","))
        elif kind == "paths": g[tgt] = parse_skip(v)[0]   # an env entry that is not a full path is left out (and named on Setup), never guessed at
        elif kind == "int": g[tgt] = int(v)
        elif kind == "num": g[tgt] = float(v)
        elif kind in ("url", "secret"):
            if v: g[tgt] = v   # saved connection details override the env; blank keeps the env / mounted-file fallback
        else: g[tgt] = v
    g["TRASH_KEEP"] = {"dedupe": g["TRASH_DAYS_DEDUPE"], "regrab": g["TRASH_DAYS"], "archive": g["TRASH_DAYS_ARCHIVE"]}
def load_settings(conn):
    row = conn.execute("SELECT v FROM kv WHERE k='settings'").fetchone(); SETTINGS.clear()
    try: SETTINGS.update(json.loads(row[0]) if row else {})
    except Exception as e: log("settings: bad json in kv, ignoring", e)
    refresh_globals()
def cfg(name, default):
    v = OVR.get(name, globals().get(name, default)); return v

SEV_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}
# languages a release is realistically dubbed into; anything else on a single track is almost always a mis-tag by the release group
DUB_LANGS = {"eng","ger","fre","spa","por","ita","rus","ara","hin","chi","kor","jpn","fil","tha","vie","ind","tur","pol","dut","cze","hun","may","ukr"}
SUB_EXT = {".srt", ".ass", ".ssa", ".sub", ".vtt", ".sup", ".idx"}
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".wmv", ".mov", ".webm", ".mpg", ".mpeg", ".flv", ".m2ts"}
EXTRAS_DIRS = {"extras", "featurettes", "behind the scenes", "deleted scenes", "interviews", "scenes", "shorts", "trailers", "other", "specials-extras"}
LANG_NAME = {"English":"eng","Japanese":"jpn","Korean":"kor","Chinese":"chi","Mandarin":"chi","Cantonese":"chi","Thai":"tha","French":"fre","German":"ger",
 "Russian":"rus","Arabic":"ara","Spanish":"spa","Italian":"ita","Portuguese":"por","Hindi":"hin","Turkish":"tur","Polish":"pol","Dutch":"dut","Swedish":"swe",
 "Danish":"dan","Norwegian":"nor","Finnish":"fin","Hebrew":"heb","Filipino":"fil","Tagalog":"tgl","Vietnamese":"vie","Indonesian":"ind","Czech":"cze",
 "Hungarian":"hun","Greek":"gre","Ukrainian":"ukr","Persian":"per","Catalan":"cat","Icelandic":"ice","Malayalam":"mal","Tamil":"tam","Telugu":"tel","Bengali":"ben",
 "Romanian":"rum","Bulgarian":"bul","Croatian":"hrv","Serbian":"srp","Slovak":"slo","Slovenian":"slv","Lithuanian":"lit","Latvian":"lav","Estonian":"est","Malay":"may","Flemish":"dut"}
SYN = [("fre","fra"),("ger","deu"),("chi","zho"),("dut","nld"),("cze","ces"),("gre","ell"),("per","fas"),("ice","isl"),("rum","ron"),("slo","slk"),("may","msa"),
       ("fil","tgl"),("eng","en"),("jpn","ja"),("spa","es"),("fre","fr"),("ger","de"),("kor","ko"),("chi","zh")]
CHECK_NAMES = {"WRONG_LANGUAGE": "Wrong language", "DUB_NOT_WANTED": "Not the language you chose", "DUB_ONLY": "English dub only", "NO_SUBS": "No subtitles",
 "UND_AUDIO_NO_SUBS": "Unknown language, no subtitles", "MISSING_EPISODE": "Episode missing", "MISSING_MOVIE": "Movie missing", "MISSING_SCENE": "Scene missing",
 "MISSING_FILE": "File vanished", "FILE_GONE": "File gone since last night", "ZERO_SIZE": "Empty file", "CORRUPT_HEADER": "Unreadable file", "NO_AUDIO": "No audio", "NO_VIDEO": "No video",
 "RUNTIME_SHORT": "Too short", "RUNTIME_LONG": "Too long", "RUNTIME_DISAGREE": "Length changed", "SAMPLE_FILE": "Sample, not the episode", "TITLE_MISMATCH": "Title names another episode",
 "DUPLICATE_VIDEO": "Duplicate file", "ORPHAN_FILE": "Unknown file", "BAD_DURATION_HEADER": "Wrong time bar", "AUDIO_OFFSET": "Audio starts late", "SUBS_OUT_OF_SYNC": "Subtitles out of sync", "JOBFAIL": "A job failed", "PLEX_MISSING": "Not in Plex",
 "RES_MISLABELED": "Lower resolution than labelled", "HI10P": "10-bit video (some players transcode)", "AV1": "AV1 video (some players transcode)", "INTERLACED": "Interlaced video", "MP4_IN_MKV": "File type does not match its name", "CONTAINER_MISNAMED": "File name hides its real type",
 "TRUEHD_ONLY": "Lossless-only audio", "DV_PROFILE5": "Dolby Vision without fallback", "DV_PROFILE7": "Dolby Vision dual layer", "SPACE": "Space to free", "GAVEUP": "The night gave up on a fix", "UNFOUND": "Nothing found for weeks",
 "TRASH": "Trash purges soon", "SELFTEST": "Self-test failing", "HEALTH": "Audit not running", "NIGHT_LOSS": "Many files gone at once", "RECYCLE_BIN": "No recycling bin",
 "DOWNLOAD_STUCK": "Download stuck", "IMPORT_STUCK": "Download not imported", "INDEXER_DOWN": "Indexer not working"}
SEV_NAMES = {"critical": "Won't play", "high": "Wrong", "medium": "Waiting", "low": "FYI"}
# F4: what common players can direct-play. True = plays as-is, False = Plex has to transcode (or it fails). Edit freely; this is a best-effort table.
DEVICE_PROFILES = {   # key: (name, {capability: ok})
 "ps5":        ("PlayStation 5",          {"h264_10bit": False, "av1": False, "dv_p5": False, "dv_p7": False, "lossless_audio": False, "interlaced": True}),
 "xbox":       ("Xbox Series",            {"h264_10bit": False, "av1": False, "dv_p5": False, "dv_p7": False, "lossless_audio": False, "interlaced": True}),
 "shield":     ("NVIDIA Shield",          {"h264_10bit": False, "av1": False, "dv_p5": True,  "dv_p7": True,  "lossless_audio": True,  "interlaced": True}),
 "apple-tv":   ("Apple TV 4K",            {"h264_10bit": False, "av1": False, "dv_p5": True,  "dv_p7": True,  "lossless_audio": True,  "interlaced": True}),
 "google-tv":  ("Chromecast / Google TV", {"h264_10bit": False, "av1": True,  "dv_p5": True,  "dv_p7": True,  "lossless_audio": False, "interlaced": True}),
 "fire-tv":    ("Fire TV 4K",             {"h264_10bit": False, "av1": True,  "dv_p5": True,  "dv_p7": True,  "lossless_audio": False, "interlaced": True}),
 "roku":       ("Roku",                   {"h264_10bit": False, "av1": False, "dv_p5": False, "dv_p7": False, "lossless_audio": False, "interlaced": True}),
 "lg-tv":      ("LG TV (webOS app)",      {"h264_10bit": False, "av1": True,  "dv_p5": True,  "dv_p7": True,  "lossless_audio": False, "interlaced": True}),
 "samsung-tv": ("Samsung TV (Tizen app)", {"h264_10bit": False, "av1": True,  "dv_p5": False, "dv_p7": False, "lossless_audio": False, "interlaced": True}),
 "plex-web":   ("Plex Web / browser",     {"h264_10bit": False, "av1": True,  "dv_p5": False, "dv_p7": False, "lossless_audio": False, "interlaced": True}),
 "desktop":    ("Plex Desktop / HTPC",    {"h264_10bit": True,  "av1": True,  "dv_p5": False, "dv_p7": True,  "lossless_audio": True,  "interlaced": True}),
 "phone":      ("Phone / tablet apps",    {"h264_10bit": False, "av1": False, "dv_p5": False, "dv_p7": False, "lossless_audio": False, "interlaced": True}),
}
COMPAT_CAP = {"HI10P": "h264_10bit", "AV1": "av1", "DV_PROFILE5": "dv_p5", "DV_PROFILE7": "dv_p7", "TRUEHD_ONLY": "lossless_audio", "INTERLACED": "interlaced"}
def devices_chosen():
    try: return [d for d in str(setting("DEVICES") or "").split(",") if d.strip() in DEVICE_PROFILES]
    except Exception: return []
def apply_device_profiles(out):
    """With players declared, a compatibility note is kept only if one of them cannot direct-play the file, and it names them; otherwise it is dropped."""
    devs = devices_chosen()
    if not devs: return out
    res = []
    for code, sev, detail in out:
        cap = COMPAT_CAP.get(code)
        if not cap: res.append((code, sev, detail)); continue
        hit = [DEVICE_PROFILES[d][0] for d in devs if not DEVICE_PROFILES[d][1].get(cap, True)]
        if not hit: continue
        res.append((code, "high" if code == "DV_PROFILE5" else "low", f"{detail} | affects: {', '.join(hit)}"))
    return res
def check_name(code): return CHECK_NAMES.get(code) or code.replace("_", " ").capitalize()
def canon(code):
    code = (code or "").strip().lower()
    for a, b in SYN:
        if code == b: return a
    return code
LANG_WORD = {}
for _n, _c in LANG_NAME.items(): LANG_WORD.setdefault(_c, _n)
LANG_WORD.update({"und": "an unknown language", "fil": "Filipino", "zxx": "no language"})
def lang_word(code): return LANG_WORD.get(code or "", code or "?")
def plain_sentence(code, sev, label, detail, app=None):
    """One sentence a person who has never heard of Sonarr can act on. The technical detail stays available underneath."""
    d = detail or ""
    def langs(key):
        m = re.search(key + r"=\[([^\]]*)\]", d)
        return [lang_word(x.strip("' ")) for x in m.group(1).split(",") if x.strip("' ")] if m else []
    au = ", ".join(langs("audio")); orig = (re.search(r"original=(\w{3})", d) or [None, None])[1]; want = lang_word(orig) if orig and orig != "eng" else "English"
    mins = re.search(r"file (\d+) min vs expected (\d+) min", d)
    if "two releases agree" in d: return "Two different downloads look the same here, so this is how the show is, not a broken file. Safe to ignore."
    if d.startswith("[working:"):
        what = d[9:d.find("]")].strip() if "]" in d else "work"
        return f"{what[0].upper()}{what[1:]}. This row clears by itself when it is done; nothing to do."
    if d.startswith(VERIFY_SLOW_MARK):   # #98: the content check ran out of time - not a verdict
        return say_verify_slow() + (" The night tries again later, or press 'Check the episode'." if setting("AUTO_VERIFY") == "on" else " 'Check the episode' tries again.")
    if d.startswith("[verified"):
        v = d.split("]")[0][1:]; verdicts = (("CONTENT MATCHES", "Checked: the dialogue matches this episode. Safe to ignore."), ("CONSISTENT", "Checked: the dialogue fits this episode."),
            ("NOT A COPY", "Checked: this is not a copy of another episode."), ("PROBABLY CORRECT", "Checked: probably the right episode."), ("DUPLICATE CONTENT", "Checked: this file has the same dialogue as another episode. One of them is the wrong file."),
            ("MULTI-EPISODE", "Checked: the dialogue matches two different episodes, so this file is probably a double episode or mislabelled."), ("MISLABELED", "Checked: the dialogue belongs to a different episode than the name says."),
            ("inconclusive - Whisper is not set up", SAY_VERIFY_NO_WHISPER), ("inconclusive - Whisper did not answer", SAY_VERIFY_WHISPER_DOWN))   # #150
        return next((txt for key, txt in verdicts if key in v), "Checked, but the result was inconclusive. Open details for what was compared.")
    if code == "WRONG_LANGUAGE":
        if "100%" in d or "probably intended" in d: return f"The whole season is in {au or 'this language'}, so that is probably the show's real language, not a broken file."
        if "mis-tag" in d or "not a language anyone dubs" in d: return f"The audio is labelled {au}, which is almost certainly a wrong label, not a wrong language. 'Set audio language' fixes the label."
        return f"The audio is {au or 'in another language'} but this should be {want}. A re-download usually fixes it."
    if code == "DUB_NOT_WANTED":
        tagged = lang_word((re.search(r'audit-lang-(\w{3})', d) or [None, ''])[1])
        return f"This show is marked as {tagged}, but this whole season is in {au}. Probably fine, the show just switches language between seasons." if "simply in a different language" in d else f"You marked this show as {tagged} audio and this file has {au}."
    if code == "DUB_ONLY": return f"This anime only has {au or 'an English'} audio, no Japanese track. A re-download fetches a dual-audio release."
    if code in ("NO_SUBS", "UND_AUDIO_NO_SUBS") and "burned into the picture" in d: return "The subtitles are painted into the picture, so no player can switch them and the app cannot read their language. 'Show me a frame' lets you check which language they are."
    if code == "NO_SUBS": return ("No subtitles yet. Bazarr is still searching; if it finds nothing for a few days, AI subtitles are made automatically." if "still searching" in d
                                  else "No subtitles and Bazarr is not looking for any. 'Find subtitles' asks it to.") + (" There is an unlabelled subtitle track inside - 'Label subtitle tracks' may be all it needs." if "untagged text" in d else "")
    if code == "UND_AUDIO_NO_SUBS": return "The audio has no language label and there are no subtitles, so players cannot tell what it is. 'Detect the language' listens and labels it; English needs no subtitles."
    if code in ("MISSING_EPISODE", "MISSING_MOVIE", "MISSING_SCENE"):
        rel = re.search(r"released (\S+) \((\d+) days ago\)", d); q = "queued" in d.lower() or "downloading" in d.lower()
        return (f"Released {rel.group(2)} days ago and not downloaded yet. " if rel else "Released but not downloaded yet. ") + ("It is in the download queue now." if q else "Nothing found on your indexers so far. 'Search now' tries again.")
    who = (app or "").capitalize() or "The library manager"
    if code == "FILE_GONE":   # #139: it had a file on the last run; say where to look first and that a search brings it back
        n = re.search(r"^(\d+) files gone", d); when = re.search(r"(?:until|since) (\d{4}-\d\d-\d\d)", d); it_ = "them" if n else "it"
        return ((f"{n.group(1)} files in this folder were" if n else "This was") + f" in your library {'on ' + when.group(1) if when else 'last night'} and {'are' if n else 'is'} gone now, so something removed or hid {it_}. "
                + ("A new download is on its way." if "downloading now" in d else f"{who}'s History shows what happened (look for 'missing from disk'). 'Search now' downloads {it_} again."))
    if code in QUEUE_CODES:   # F16: the button takes it off the app's queue only; the download stays in the client (owner's choice (a), #20)
        ago = (re.search(r"\((\d+ (?:days?|hours?)) ago\)", d) or [None, "a while"])[1]; keep = "the download itself stays in your download client."
        if code == "IMPORT_STUCK": return f"The download finished, but {ago} after the grab {who} has still not brought it into the library (details say why). 'Take off the queue' stops the wait; {keep}"
        if "failed" in d.split(" | ")[0]: return f"The download client reports this download as failed. 'Take off the queue' clears it so it can be searched again; {keep}"
        return f"This download has been in the queue for {ago} without finishing{' and looks stalled' if 'stalled' in d.split(' | ')[0] else ''}. 'Take off the queue' stops the wait so it can be searched again; {keep}"
    if code == "INDEXER_DOWN":
        if d.startswith("ProwlarrIndexer:"):
            since = (re.search(r"failing since [^(|]*\(([^)]*)\)", d) or [None, "a while"])[1]
            return f"Prowlarr says this indexer has been failing for {since}, so searches skip it or come back empty. Open Prowlarr, press Test on it, and check its address and login."
        if "IndexerSearchCheck" in d or "IndexerRssCheck" in d: return f"{who} has no indexer it can use right now, so nothing new can be found. Check its indexer settings, or Prowlarr if you use it."
        return f"{who} stopped using some indexers because they kept failing, so its searches skip them. Check them in its indexer settings, or in Prowlarr if you use it."
    if code == "MISSING_FILE": return f"{who} still lists this file but it is not on disk." + (" A re-download is in progress." if "re-grab" in d else " A rescan will fix the record.")
    if code == "ZERO_SIZE": return "The file is empty (0 bytes). It needs re-downloading."
    if code == "CORRUPT_HEADER": return "The file cannot be read at all. It needs re-downloading."
    if code == "NO_AUDIO": return "There is no audio track in this file. It needs re-downloading."
    if code == "NO_VIDEO": return "There is no video track in this file. It needs re-downloading."
    if code == "SAMPLE_FILE": return "This is a tiny sample, not the real episode. It needs re-downloading."
    if code == "RUNTIME_SHORT": return (f"The file is {mins.group(1)} minutes but the episode should be about {mins.group(2)}. " if mins else "The file is much shorter than the episode should be. ") + ("Probably cut off." if sev != "low" else "The whole season is like this, so the listed length is probably wrong.")
    if code == "RUNTIME_LONG": return (f"The file is {mins.group(1)} minutes where about {mins.group(2)} were expected. " if mins else "The file is much longer than expected. ") + ("Premieres and finales are often extended, so this is probably fine." if sev == "low" else "Could be an extended cut, a double episode or the wrong content. 'Check the episode' tells you which.")
    if code == "RUNTIME_DISAGREE": return f"The file changed since {who} last looked at it. A rescan updates the record."
    if code == "TITLE_MISMATCH": return "The title written inside the file names a different episode. Often harmless (fansub naming), 'Check the episode' settles it."
    if code == "DUPLICATE_VIDEO": return "There are two files for this episode in the folder. Only one is in use; the other is wasting space."
    if code == "ORPHAN_FILE" and ARR_GAP in d:
        who_ = (re.search(r"inside (\w+)'s folder", d) or [None, "the arr"])[1]; who_ = who_[:1].upper() + who_[1:]
        return f"This file sits in a folder {who_} lists, but {who_} did not list the file itself. That is usually a reading gap, not a stray file: 'Rescan the folder' first. Move it to the trash only if the rescan does not adopt it."
    if code == "ORPHAN_FILE": return "A video file nobody manages: neither Sonarr nor Radarr knows about it, and Plex may not either."
    if code == "BAD_DURATION_HEADER": return "The file claims the wrong length, so players show a wrong time bar and may stop early. 'Fix the time bar' repairs it without re-downloading."
    if code == "SUBS_OUT_OF_SYNC":
        if "bazarr=tried" in d: return "The subtitles slide out of step during the file, and Bazarr already re-timed them without a change: its re-time moves the whole file by one amount. 'Find subtitles' gets a different file; 'Make AI subtitles' makes one from the audio."
        if "drift:" in d and "src=embedded" in d: return "The subtitles built into the file start close but slide further out as the file goes on. Bazarr cannot re-time a built-in track: 'Find subtitles' gets a separate file that fits, or 'Make AI subtitles' makes one."
        if "drift:" in d: return "The subtitles start close but slide further out as the file goes on. 'Re-time the subtitles' has Bazarr fit them to the audio again."
        m_ = re.search(r"(\d+(?:\.\d+)?)s (late|early)", d); secs = f"about {round(float(m_.group(1)))} second{'s' if round(float(m_.group(1))) != 1 else ''} {m_.group(2)}" if m_ else "out of step"
        return f"The subtitles run {secs} through the whole file. 'Re-time the subtitles' shifts them into place, no re-download."
    if code == "AUDIO_OFFSET": return "The audio starts a moment after the video." + (" That is intentional here (the video is cut at the same spot), nothing to do." if "intentional" in d else " 'Fix audio delay' lines it up without re-downloading.")
    if code == "PLEX_MISSING": return "The file is on disk but Plex has not picked it up. 'Refresh in Plex' makes it rescan the folder."
    if code == "RES_MISLABELED": return "The picture is lower resolution than the release claims."
    aff = (re.search(r"\| affects: (.+)$", d) or [None, None])[1]
    if aff and code in COMPAT_CAP:
        what = {"HI10P": "10-bit H.264 video", "AV1": "AV1 video", "DV_PROFILE5": "Dolby Vision without a normal fallback", "DV_PROFILE7": "dual-layer Dolby Vision", "TRUEHD_ONLY": "lossless-only audio", "INTERLACED": "interlaced video"}[code]
        return f"{what}: your {aff} cannot play it directly, so Plex transcodes for {'it' if ',' not in aff else 'them'}." + (" Re-download or expect green/purple colours there." if code == "DV_PROFILE5" else "")
    if code == "HI10P": return "10-bit H.264 video: normal for anime, but TVs and consoles cannot play it directly, so Plex transcodes."
    if code == "AV1": return "AV1 video: the PS5 and older TVs cannot play it directly, so Plex transcodes."
    if code == "MP4_IN_MKV": return "This video is an MP4 file under a Matroska name. It plays, but its default audio and subtitles cannot be set and some players misread it. 'Rewrap the file' fixes that without re-encoding."
    if code == "CONTAINER_MISNAMED":
        m_ = re.search(r"container is (\w+) under an? (\.\w+) name", d); real, ext_ = (m_.group(1), m_.group(2)) if m_ else ("another type", "")
        named = {".mp4": "an MP4", ".m4v": "an MP4", ".avi": "an AVI"}.get(ext_.lower(), "another")
        return (f"This video is {({'MP4': 'an MP4', 'AVI': 'an AVI'}.get(real, 'a ' + real)) if m_ else 'another type of'} file under {named} name. Players that trust the name refuse it"
                + ("; Matroska repairs skip it" if real == "Matroska" else "") + f". Renaming it to the {real if m_ else 'right'} ending and rescanning in {who} fixes it without re-encoding.")
    if code == "INTERLACED": return "Old-style interlaced video (TV broadcast). Plays fine; some players show comb lines."
    if code == "TRUEHD_ONLY": return "Only lossless audio tracks. Some players cannot play those and need a transcode."
    if code == "DV_PROFILE5": return "Dolby Vision without a normal fallback: looks green and purple on most players. Re-download."
    if code == "DV_PROFILE7": return "Dolby Vision dual layer: plays, most players just fall back to HDR10."
    return d[:160]
def canon_set(codes): return {canon(c) for c in codes if c and canon(c) not in ("", "zxx")}
def log(*a): print(datetime.datetime.now().strftime("%H:%M:%S"), *a, flush=True); count_log_line(a)
ERRORS = []   # Q25: last 50 unexpected errors in memory (time, where, text, traceback); the full record is REPORT_DIR/errors.log
def note_error(*a, where=None):
    """Like log(), but when called inside an except block the full traceback is kept: appended to errors.log and to the About tab's Recent errors.
    Use it for failures that should not happen (a job crashing, a hook failing), not for expected conditions like a service being switched off."""
    log(*a); import traceback, sys as _sys
    et, ev, tb = _sys.exc_info(); text = " ".join(str(x) for x in a)
    trace = "".join(traceback.format_exception(et, ev, tb)) if ev else ""
    if where is None:
        try: where = _sys._getframe(1).f_code.co_name
        except Exception: where = ""
    ERRORS.append(dict(ts=time.time(), where=where, text=text[:300], trace=trace[-4000:])); del ERRORS[:-50]
    try:
        os.makedirs(REPORT_DIR, exist_ok=True); path = os.path.join(REPORT_DIR, "errors.log")
        if os.path.exists(path) and os.path.getsize(path) > 2_000_000: os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f: f.write(f"=== {datetime.datetime.now().isoformat(timespec='seconds')} {where}: {text}\n{trace}\n")
    except Exception: pass
def err_result(e):
    """Inside `except Exception as e:` - record the traceback and return the 'ERROR …' text an action result expects."""
    import sys as _sys
    try: where = _sys._getframe(1).f_code.co_name
    except Exception: where = ""
    note_error(f"{where}: {e!r}", where=where); return f"ERROR {e!r}"
def errors_recent(hours=24, limit=20):
    """What went wrong lately: in-memory tracebacks plus the tail of errors.log (survives restarts), newest first."""
    out = list(ERRORS)
    try:
        path = os.path.join(REPORT_DIR, "errors.log")
        if os.path.exists(path):
            raw = open(path, encoding="utf-8", errors="replace").read()[-200_000:]
            seen = {(int(e["ts"]), e["text"]) for e in out}
            for block in ("\n" + raw).split("\n=== ")[1:]:
                head, _, trace = block.partition("\n"); ts_s, _, rest = head.partition(" "); where, _, text = rest.partition(": ")
                try: ts_ = datetime.datetime.fromisoformat(ts_s).timestamp()
                except Exception: continue
                if (int(ts_), text[:300]) in seen: continue
                out.append(dict(ts=ts_, where=where, text=text[:300], trace=trace[-4000:]))
    except Exception: pass
    cut = time.time() - hours * 3600
    out = [e for e in out if e["ts"] >= cut]; out.sort(key=lambda e: -e["ts"])
    return [dict(e, when=datetime.datetime.fromtimestamp(e["ts"]).isoformat(timespec="seconds")) for e in out[:limit]]

# #61: every run counts its own error and warning lines by kind, so a kind never seen before stands out (About + the morning message)
LOG_KINDS = {"run": None, "kinds": {}}   # run = start time of the run whose window is open (it stays open until the next run starts, so the jobs a run queued count for it)
LOG_KINDS_LOCK = threading.Lock(); LOG_KINDS_MAX = 40; LOG_KINDS_FULL = "other kinds (the list for this run is full)"
_ERRLINE = re.compile(r"(?i:\b(?:errors?|failed|failure|warnings?|traceback)\b)|[a-z](?:Error|Exception|Warning)\b")
_NOT_ERR = re.compile(r"(?i)\b(?:0|no) (?:errors?|failed|failures?|warnings?)\b")
def log_kind(text):
    """The kind of a log line: the message with links, paths, quoted text, numbers, ids and names (runs of Capitalised words) taken out,
    so the same error on 40 files is one kind."""
    s = str(text)[:400]
    s = re.sub(r"\b[A-Za-z][A-Za-z0-9+.-]{0,15}://\S+", "<link>", s)   # bounded scheme: linear on any line
    s = re.sub(r"(?:[A-Za-z]:)?[\\/][^\n'\":;<>]*[\\/](?:[^\n'\":;<>\\/]*?\.[A-Za-z0-9]{2,4}\b|[^\s'\":;,()\[\]<>]*)", "<path>", s)   # up to the last slash and the file's extension, so names with spaces go too
    s = re.sub(r"'[^']*'|\"[^\"]*\"", lambda m: m.group(0) if re.fullmatch(r".[a-z][^\d<]{0,38}.", m.group(0)) else "'…'", s)   # short plain words stay ('database is locked'), names and numbers go
    s = re.sub(r"\b(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{6,}\b", "#", s)   # hashes and ids
    s = re.sub(r"\d+(?:\.\d+)?", "#", s)
    s = re.sub(r"(?<![\w(])[A-Z][a-z']+(?:[ .,&-]+[A-Z][a-z']+)+", "…", s)
    return re.sub(r"\s+", " ", s).strip()[:120]
def count_log_line(parts):
    """Called by log() for every line: an error or warning line adds one to its kind in the open run's window. Never raises, never logs."""
    try:
        if LOG_KINDS["run"] is None: return
        text = " ".join(str(x) for x in parts)[:2000]
        if not _ERRLINE.search(_NOT_ERR.sub("", text)): return
        k = log_kind(text)
        with LOG_KINDS_LOCK:
            ks = LOG_KINDS["kinds"]
            if k not in ks and len(ks) >= LOG_KINDS_MAX: k = LOG_KINDS_FULL
            e = ks.setdefault(k, {"n": 0, "sample": text[:200]}); e["n"] += 1
    except Exception: pass
def _count_warning(message, category, filename, lineno, file=None, line=None):
    """#61: a Python warning (a DeprecationWarning, say) goes straight to stderr, not through log(): count it like a log line, then show it as before."""
    try: count_log_line((f"{getattr(category, '__name__', 'Warning')}: {message}",))   # #61
    except Exception: pass
    try: _SHOWWARNING(message, category, filename, lineno, file, line)
    except Exception: pass
import warnings; _SHOWWARNING = warnings.showwarning; warnings.showwarning = _count_warning
def log_kinds_begin(conn, started):
    """At a run's start: the previous run's window closes (its row gets the final count) and a new one opens. Never breaks the run."""
    try:
        with LOG_KINDS_LOCK: prev, kinds = LOG_KINDS["run"], LOG_KINDS["kinds"]; LOG_KINDS.update(run=started, kinds={})
        row = conn.execute("SELECT rowid, extra FROM run WHERE started=?", (prev,)).fetchone() if prev is not None else None
        if row:
            ex = json.loads(row[1] or "{}"); ex["log_kinds"] = kinds
            conn.execute("UPDATE run SET extra=? WHERE rowid=?", (json.dumps(ex), row[0])); conn.commit()
    except Exception: pass
def log_kinds_snapshot():
    try:
        with LOG_KINDS_LOCK: return {k: dict(v) for k, v in LOG_KINDS["kinds"].items()}
    except Exception: return {}
def log_kinds_view(conn):
    """The last run's error and warning lines by kind, new ones first. new = not seen in the 7 runs before. [] when there were none."""
    try:
        rows = [(r[0], json.loads(r[1] or "{}")) for r in conn.execute("SELECT started, extra FROM run ORDER BY started DESC LIMIT 8")]
        if not rows: return []
        last = log_kinds_snapshot() if LOG_KINDS["run"] == rows[0][0] else (rows[0][1].get("log_kinds") or {})
        before = {k for _, ex in rows[1:] for k in (ex.get("log_kinds") or {})}
        out = [dict(kind=k, label=(k.split(": ")[0] if ": " in k else k)[:60], n=int(v.get("n") or 0), new=k not in before and k != LOG_KINDS_FULL, sample=str(v.get("sample") or "")[:200]) for k, v in last.items()]
        return sorted(out, key=lambda x: (not x["new"], -x["n"], x["kind"]))[:20]
    except Exception: return []
def log_kinds_line(kinds):
    """One line for the morning message, only when last night had a kind of error the 7 runs before did not."""
    try: new = [k for k in kinds if k.get("new")]
    except Exception: return ""
    if not new: return ""
    return f"{len(new)} new kind{'s' if len(new) != 1 else ''} of error last night: " + "; ".join(f"{k['label']} ({k['n']} time{'s' if k['n'] != 1 else ''})" for k in new[:3]) + (f"; and {len(new) - 3} more (About)" if len(new) > 3 else "")

PROGRESS = {"phase": "idle", "detail": "", "done": 0, "total": 0, "started": None, "updated": None, "recent": [], "actions": [], "phase_started": None, "trial": None}
def progress(phase=None, detail=None, done=None, total=None, recent=None, action=None):
    if phase is not None:
        if phase != PROGRESS["phase"]: PROGRESS["phase_started"] = time.time()   # #19: the time left is worked out per step
        PROGRESS["phase"] = phase
    if detail is not None: PROGRESS["detail"] = detail
    if done is not None: PROGRESS["done"] = done
    if total is not None: PROGRESS["total"] = total
    if recent is not None: PROGRESS["recent"] = (recent + PROGRESS["recent"])[:15]
    if action is not None: PROGRESS["actions"] = ([action] + PROGRESS["actions"])[:15]
    PROGRESS["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    try:
        os.makedirs(REPORT_DIR, exist_ok=True); tmp = os.path.join(REPORT_DIR, "progress.json.tmp")
        json.dump(PROGRESS, open(tmp, "w")); os.replace(tmp, os.path.join(REPORT_DIR, "progress.json"))
    except Exception: pass

# ---------- arr clients ----------
PHASE_COUNT = {"ffprobe": "opened", "checking": "checked"}
def left_say(secs):
    """Seconds still to go -> 'about 18 minutes left', rounded the way a person would say it."""
    m = max(0, secs) / 60
    if m < 1: return "less than a minute left"
    if m < 1.5: return "about 1 minute left"
    if round(m) < 60: return f"about {round(m)} minutes left"
    h, r = divmod(int(round(m / 5) * 5), 60)
    return f"about {h} hour{'s' if h > 1 else ''}" + (f" {r} minutes" if r else "") + " left"
def progress_say(p, now=None):
    """#19: the running step in words anyone can read: 'checked 1,200 of 14,000 · about 18 minutes left'. The time left is this step's own
    pace so far (time since it began, per file done) times the files still to go; it is left out until there is a pace to go by.
    '' when nothing is running or the step has nothing to count."""
    try: done, total = int(p.get("done") or 0), int(p.get("total") or 0)
    except (TypeError, ValueError): return ""
    phase = p.get("phase")
    if phase in (None, "", "idle", "done", "failed") or total <= 0: return ""
    done = max(0, min(done, total)); s = f"{PHASE_COUNT.get(phase, 'checked')} {done:,} of {total:,}"
    t0 = p.get("phase_started"); spent = ((now if now is not None else time.time()) - t0) if t0 else 0
    if done <= 0 or done >= total or spent < 5: return s
    return f"{s} · {left_say(spent * (total - done) / done)}"
def read_key(path):
    m = re.search(r"<ApiKey>([^<]+)</ApiKey>", open(path).read()); return m.group(1) if m else None
def conn_value(name):
    """Connection detail: saved in the UI (setup wizard) > container env > None."""
    v = SETTINGS.get(name) if name in SETTABLE else None
    return str(v) if v else E(name)
def arr_apps():
    apps = {}
    for name, port, kind in ARR_APPS:
        url = conn_value(f"{name.upper()}_URL") or (f"http://{HOST_IP}:{port}" if HOST_IP else ""); key = conn_value(f"{name.upper()}_APIKEY")
        xml = os.path.join(ARR_DIR, f"{name}.xml")
        if not key and os.path.exists(xml): key = read_key(xml)
        if key and url: apps[name] = (url.rstrip("/"), key, kind)
        elif key: log(f"{name}: no address - set {name.upper()}_URL or HOST_IP, or use the Setup page")
    return apps
NO_ANSWER = (urllib.error.URLError, TimeoutError, ConnectionError)   # QA r4 M3: the app is not there (down, restarting, wrong address). An HTTP error answer is handled on its own.
def names_who(who=None):
    """M3: when the app a request went to does not answer, the error carries which app that was, so a button press can say
    "Sonarr did not answer" instead of a Python error. who=None: the first argument is the app's address."""
    def deco(fn):
        def inner(*a, **kw):
            try: return fn(*a, **kw)
            except Exception as e:
                if isinstance(e, NO_ANSWER + (http.client.HTTPException,)) and not isinstance(e, urllib.error.HTTPError) and not getattr(e, "asked", None): e.asked = who or (a[0] if a else kw.get("base"))
                raise
        return inner
    return deco
def who_did_not_answer(e):
    """The name to say for an error marked by names_who: 'Sonarr', 'Bazarr', 'Plex'; 'The app' when it cannot be told."""
    asked = str(getattr(e, "asked", "") or "").rstrip("/")
    if asked in SERVICE_NAMES.values(): return asked
    try: return next((SERVICE_NAMES.get(n, n.capitalize()) for n, v in arr_apps().items() if asked and v[0].rstrip("/") == asked), "Prowlarr" if asked and asked == prowlarr_conf()[0] else "The app")
    except Exception: return "The app"
@names_who()
def api(base, key, path, method="GET", body=None, timeout=180):
    timeout = budget_left(timeout)   # #98: inside a content check, never past its budget
    data = json.dumps(body).encode() if body is not None else None
    if (method or "GET").upper() not in ("GET", "HEAD") or data is not None: guard_write(f"{method or 'POST'} {base}/api/v3/{path}")
    req = urllib.request.Request(f"{base}/api/v3/{path}", data=data, method=method, headers={"X-Api-Key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(); return json.loads(raw) if raw.strip() else None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:   # includes HTTPError; one retry for reads only - a write is never repeated blindly
        transient = (not isinstance(e, urllib.error.HTTPError)) or e.code >= 500
        if data is not None or (method or "GET").upper() not in ("GET", "HEAD") or not transient: raise
        time.sleep(2)
        with urllib.request.urlopen(req, timeout=timeout) as r: raw = r.read()
        note_flake(base.rstrip("/").rsplit("/", 1)[-1] if base.count("/") > 2 else base, path.split("?")[0], repr(e)); return json.loads(raw) if raw.strip() else None
def bazarr_conf():
    yml = os.path.join(ARR_DIR, "bazarr.yaml"); key = conn_value("BAZARR_APIKEY")
    if not key and os.path.exists(yml):
        try:
            import yaml; key = (yaml.safe_load(open(yml)).get("auth") or {}).get("apikey")
        except Exception as e: log("bazarr yaml:", e)
    return (conn_value("BAZARR_URL") or (f"http://{HOST_IP}:6767" if HOST_IP else "")).rstrip("/"), key
def prowlarr_conf():
    """#134: (address, key) of Prowlarr, or ("", None) when it is not set up - then nothing asks it."""
    key = conn_value("PROWLARR_APIKEY"); xml = os.path.join(ARR_DIR, "prowlarr.xml")
    if not key and os.path.exists(xml): key = read_key(xml)
    url = (conn_value("PROWLARR_URL") or (f"http://{HOST_IP}:9696" if HOST_IP else "")).rstrip("/")
    return (url, key) if url and key else ("", None)
TWO_LETTER = {"eng":"en","jpn":"ja","spa":"es","fre":"fr","ger":"de","kor":"ko","chi":"zh","por":"pt","ita":"it","rus":"ru","ara":"ar","hin":"hi","dut":"nl","pol":"pl","tur":"tr",
              "swe":"sv","nor":"no","dan":"da","fin":"fi","heb":"he","tha":"th","vie":"vi","ind":"id","cze":"cs","hun":"hu","gre":"el","ukr":"uk","rum":"ro","bul":"bg","fil":"tl","may":"ms"}
def bazarr_wanted():
    base, key = bazarr_conf()
    if not key: return set(), set()
    eps, movs = set(), set()
    try:
        for path, out, k in (("episodes", eps, "sonarrEpisodeId"), ("movies", movs, "radarrId")):
            req = urllib.request.Request(f"{base}/api/{path}/wanted?start=0&length=-1", headers={"X-API-KEY": key})
            with urllib.request.urlopen(req, timeout=120) as r:
                for row in json.load(r).get("data", []): out.add(row.get(k))
        dep_status("bazarr", True)
    except Exception as e: log("bazarr wanted:", e); dep_status("bazarr", False, repr(e))
    return eps, movs
def hms(s):
    """'0:42:00' / '42:00' / '2520' -> seconds; anything unparseable -> None (arr media info is not always clean)."""
    if not s: return None
    try: p = [int(float(x)) for x in str(s).split(":")]
    except (TypeError, ValueError): return None
    while len(p) < 3: p.insert(0, 0)
    return p[0]*3600 + p[1]*60 + p[2]

# ---------- Plex ----------
_PLEX = {"sections": None, "ts": 0}; PLEX_PENDING = set(); PLEX_KEYS = {}   # path -> (ratingKey, seasonKey, showKey, sectionKey)
def plex_token():
    t = conn_value("PLEX_TOKEN")
    if t: return t
    if os.path.exists(PLEX_TOKEN_FILE):
        m = re.search(r'PlexOnlineToken="([^"]+)"', open(PLEX_TOKEN_FILE).read()); return m.group(1) if m else None
    return None
@names_who("Plex")
def plex_get(path, params=None, timeout=60):
    tok = plex_token()
    if not tok: raise RuntimeError("no Plex token (mount Preferences.xml at /arr/plex.xml or set PLEX_TOKEN)")
    from urllib.parse import urlencode
    q = dict(params or {}); q["X-Plex-Token"] = tok
    req = urllib.request.Request(f"{PLEX_URL}{path}?{urlencode(q)}", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(); return json.loads(raw) if raw.strip() else {}
def _plex_maps(): return [(a.rstrip("/"), b.rstrip("/")) for a, b in (p.split("=", 1) for p in PLEX_PATH_MAP.split(",") if "=" in p)]
def to_plex(p):
    for a, b in _plex_maps():
        if p == a or p.startswith(a + "/"): return b + p[len(a):]
    return p
def from_plex(p):
    for a, b in _plex_maps():
        if p == b or p.startswith(b + "/"): return a + p[len(b):]
    return p
def plex_sections(force=False):
    if _PLEX["sections"] is None or force or time.time() - _PLEX["ts"] > 3600:
        d = plex_get("/library/sections").get("MediaContainer", {}).get("Directory", []) or []
        _PLEX["sections"] = [dict(key=s["key"], type=s["type"], title=s["title"], locations=[os.path.normpath(l["path"]) for l in s.get("Location", [])]) for s in d]; _PLEX["ts"] = time.time()
    return _PLEX["sections"]
def plex_sections_for(path):
    pp = os.path.normpath(to_plex(path)); return [s for s in plex_sections() if any(pp == l or pp.startswith(l + os.sep) for l in s["locations"])]
def compute_upcoming(conn, items, ahead=6):
    """F2: files people are about to watch. Plex On Deck gives the next episode per show; the following `ahead` episodes of that show (and the deck item itself) are 'upcoming'."""
    try: deck = plex_get("/library/onDeck").get("MediaContainer", {}).get("Metadata", []) or []
    except Exception as e: log("on deck:", repr(e)); return 0
    pos = {}; movies = set()
    for m in deck:
        if m.get("type") == "episode" and m.get("grandparentRatingKey"): pos[str(m["grandparentRatingKey"])] = (int(m.get("parentIndex") or 0), int(m.get("index") or 0))
        elif m.get("type") == "movie": movies.add(str(m.get("ratingKey")))
    rows = []
    for it in items:
        k = PLEX_KEYS.get(os.path.normpath(it.get("path") or "")) if it.get("path") else None
        if not k: continue
        rk, _, show_rk, _ = k
        if it["kind"] == "movie" and str(rk) in movies: rows.append((it["app"], it["fid"], it["label"], time.time())); continue
        if str(show_rk) not in pos: continue
        m = re.search(r"S(\d+)E(\d+)", it["label"] or "")
        if not m: continue
        s_, e_ = int(m.group(1)), int(m.group(2)); ds, de = pos[str(show_rk)]
        if (s_ == ds and de <= e_ <= de + ahead) or (s_ == ds + 1 and e_ <= 3): rows.append((it["app"], it["fid"], it["label"], time.time()))
    conn.execute("DELETE FROM upcoming WHERE why IS NULL OR why='next up'"); conn.executemany("INSERT OR REPLACE INTO upcoming(app,fid,label,ts,why) VALUES(?,?,?,?,'next up')", rows); conn.commit()
    log(f"up next: {len(pos)} shows on deck in Plex, {len(rows)} files flagged as upcoming"); return len(rows)
def upcoming_map(conn):
    """(app, fid) -> 'watching' (playing in Plex right now) or 'next up' (On Deck)."""
    try: return {(a, f): (w or "next up") for a, f, w in conn.execute("SELECT app, fid, why FROM upcoming")}
    except Exception: return {}
def upcoming_set(conn):
    try: return {(a, f) for a, f in conn.execute("SELECT app, fid FROM upcoming")}
    except Exception: return set()
SCORE_W = {"critical": 10.0, "high": 4.0, "medium": 1.0, "low": 0.1}
def library_scores(conn):
    """F3: one number per library: 100 minus the weighted open findings per 100 files. 100 = nothing open; a critical costs 10 points per 100 files."""
    try: files = json.loads((conn.execute("SELECT v FROM kv WHERE k='files_by_lib'").fetchone() or ["{}"])[0])
    except Exception: files = {}
    out = {}
    for app, path, sev in conn.execute("SELECT app, path, severity FROM finding WHERE resolved_at IS NULL"):
        lib = lib_of(path, app); e = out.setdefault(lib, {"open": {k: 0 for k in SCORE_W}, "weighted": 0.0}); e["open"][sev] = e["open"].get(sev, 0) + 1; e["weighted"] += SCORE_W.get(sev, 0)
    res = {}
    for lib, n in files.items():
        e = out.get(lib, {"open": {k: 0 for k in SCORE_W}, "weighted": 0.0}); n = n or 1
        res[lib] = dict(files=n, open=e["open"], score=round(max(0.0, 100 - e["weighted"] * 100 / n), 1))
    return res
def plex_refresh(path):
    """Partial scan of the folder holding `path` in every Plex section that covers it. Returns a one-line description."""
    if setting("PLEX_REFRESH") != "on": return "plex refresh off"
    if ledger_only(f"plex refresh {path}"): return "read-only: plex refresh skipped"
    if not plex_token(): return "plex: no token"
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    try: secs = plex_sections_for(folder)
    except Exception as e: return f"plex: ERROR {e!r}"
    if not secs: return "plex: no section covers this folder"
    out = []
    for s in secs:
        try: plex_get(f"/library/sections/{s['key']}/refresh", {"path": to_plex(folder)}, timeout=30); out.append(s["title"])
        except Exception as e: out.append(f"{s['title']} ERROR {e!r}"); log("plex refresh:", repr(e))
    return "plex refresh: " + ", ".join(out)
def queue_plex(path):
    """Collect folders touched during a run; flushed once at the end so a 50-file dedupe is 1 scan per folder, not 50."""
    if path: PLEX_PENDING.add(path if os.path.isdir(path) else os.path.dirname(path))
def flush_plex(conn):
    if not PLEX_PENDING: return 0
    folders = sorted(PLEX_PENDING)[:PLEX_REFRESH_MAX]; res = [plex_refresh(f) for f in folders]
    record_action(conn, "on", "plex-refresh", "plex", len(folders), f"{len(folders)} folder(s)", "; ".join(os.path.basename(f) for f in folders)[:300], "; ".join(sorted(set(res)))[:300])
    PLEX_PENDING.clear(); return len(folders)
def plex_machine_id():
    if not _PLEX.get("mid"): _PLEX["mid"] = plex_get("/identity").get("MediaContainer", {}).get("machineIdentifier", "")
    return _PLEX["mid"]
def plex_link(rk):
    try: return PLEX_WEB.format(mid=plex_machine_id(), rk=rk) if rk else None
    except Exception: return None
def plex_inventory():
    """{audit-side file path: Plex ratingKey} for every file Plex has indexed, across every show/movie section. Raises on failure."""
    paths = {}; PLEX_KEYS.clear()
    for s in plex_sections(force=True):
        typ = 4 if s["type"] == "show" else 1 if s["type"] == "movie" else None
        if typ is None: continue
        start = 0
        while True:
            mc = plex_get(f"/library/sections/{s['key']}/all", {"type": typ, "X-Plex-Container-Start": start, "X-Plex-Container-Size": 3000}, timeout=300).get("MediaContainer", {})
            md = mc.get("Metadata") or []
            for m in md:
                for media in m.get("Media") or []:
                    for part in media.get("Part") or []:
                        if part.get("file"): np_ = os.path.normpath(from_plex(part["file"])); paths[np_] = m.get("ratingKey"); PLEX_KEYS[np_] = (m.get("ratingKey"), m.get("parentRatingKey"), m.get("grandparentRatingKey"), s["key"])
            start += len(md)
            if not md or start >= int(mc.get("totalSize") or 0): break
    return paths

def intent_from_tags(tag_labels):
    """audit-ignore / audit-lang-xxx / audit-nosubs / audit-noremediate set on the series or movie in the arr."""
    it = {"ignore": False, "lang": None, "nosubs": False, "noremediate": False}
    for t in tag_labels:
        t = t.lower().strip()
        if t == "audit-ignore": it["ignore"] = True
        elif t.startswith("audit-lang-"): it["lang"] = canon(t[len("audit-lang-"):])
        elif t == "audit-nosubs": it["nosubs"] = True
        elif t == "audit-noremediate": it["noremediate"] = True
    return it

NOFILE = {}; NOFILE_ASK = {}   # QA r4 M5, filled by collect(): app -> {episode/movie id: (parent id, season, episode, monitored)} for every title the app lists with no file now, whatever its
# air date or monitoring; and app -> {series id: monitored} whose episodes were not asked for (no file at all, nothing to look for) - file_gone_pass asks when one of them had a file on the last run
MISSING = []   # filled by collect(): dicts(app, kind, id, parent_id, label, path(series/movie folder), released, days, last_search)
MISSING_EV = {}   # app -> {"queue": {id: txt}, "grab": {id: date}, "fail": {id: date}, "block": {id: n}}
LAST_SEARCH = {}  # app -> {episode/movie id: 'YYYY-MM-DD'}
ARR_FOLDERS = {}  # series/movie folder an arr lists -> (app, title), files or not; an "unknown file" inside one is more likely a reading gap than an orphan (#30)
def search_evidence(base, key, now, app=""):
    """What the arr has actually done about its missing items: queue, grabs / failed downloads in the last 30 days, blocklist. 3 calls per app.
    An app that answers one of these with something that is not JSON does not have that endpoint: skipped, said once in one line (#60)."""
    ev = {"queue": {}, "grab": {}, "fail": {}, "block": {}, "cmd": {}, "deleted": {}, "records": None, "health": None}; absent = []   # records/health stay None when the app could not be asked (F16: its rows are then kept open, not closed)
    real = globals()["api"]
    def api(b_, k_, path):
        try: return real(b_, k_, path)
        except json.JSONDecodeError: absent.append(path.split("?")[0].split("/")[0]); return None
    try:
        waiting = [c for c in api(base, key, "command") or [] if c.get("status") in ("queued", "started")]
        for pos, c in enumerate(waiting):
            b = c.get("body") or {}; what = ("search" if "Search" in c["name"] else "rescan" if "Rescan" in c["name"] else None)
            if not what: continue
            for k in (b.get("episodeIds") or b.get("movieIds") or []): ev["cmd"].setdefault(k, f"{what} {c['status']} in the arr ({pos} commands ahead)")
    except Exception as e: log("evidence commands:", repr(e))
    try:
        q_ = api(base, key, "queue?pageSize=1000&includeUnknownSeriesItems=false&includeUnknownMovieItems=false&includeEpisode=true")
        if isinstance(q_, dict): ev["records"] = [r for r in q_.get("records") or [] if isinstance(r, dict)]
        for r in ev["records"] or []:
            k = r.get("episodeId") or r.get("movieId"); pct = 100 - round(100 * (r.get("sizeleft") or 0) / (r.get("size") or 1))
            if k: ev["queue"][k] = f"{r.get('status')} {pct}%" + (f" ({r.get('trackedDownloadState')})" if r.get("trackedDownloadState") else "")
    except Exception as e: log("evidence queue:", repr(e)); ev["records"] = None
    try:   # F16: the app's own health warnings (indexers failing for hours, none left to search with)
        h_ = api(base, key, "health"); ev["health"] = [x for x in h_ if isinstance(x, dict)] if isinstance(h_, list) else None
    except Exception as e: log("evidence health:", repr(e))
    try:
        since = (now - datetime.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for r in api(base, key, f"history/since?date={since}") or []:
            k = r.get("episodeId") or r.get("movieId"); d = (r.get("date") or "")[:10]
            if r.get("eventType") in LOSS_EVENTS and (r.get("seriesId") or r.get("movieId")):   # loss guard: which title's files the app itself deleted, when, and why
                ev["deleted"].setdefault(r.get("seriesId") or r.get("movieId"), []).append((_when(r.get("date")) or 0, str((r.get("data") or {}).get("reason") or "")))
            if not k: continue
            if r.get("eventType") == "grabbed": ev["grab"][k] = max(ev["grab"].get(k, ""), d)
            elif r.get("eventType") == "downloadFailed": ev["fail"][k] = max(ev["fail"].get(k, ""), d)
    except Exception as e: log("evidence history:", repr(e))
    try:
        for r in (api(base, key, "blocklist?pageSize=1000") or {}).get("records", []):
            for k in (r.get("episodeIds") or ([r.get("movieId")] if r.get("movieId") else [])): ev["block"][k] = ev["block"].get(k, 0) + 1
    except Exception as e: log("evidence blocklist:", repr(e))
    if absent: log(f"evidence: {app or base} has no {', '.join(absent)} endpoint - skipped")
    return ev
# ---------- F16: stuck downloads and failing indexers (#20) ----------
def stuck_pass(conn, apps, upsert, now=None):
    """Turn each app's queue and health answer (gathered by search_evidence) into rows. Returns {(app, 'queue'|'health')} for the answers that came back."""
    now = now or time.time(); asked = set(); links = []
    try: seen_q = json.loads((conn.execute("SELECT v FROM kv WHERE k='queue_first_seen'").fetchone() or ["{}"])[0])
    except Exception: seen_q = {}
    live = set(); n = 0
    for app, ev in MISSING_EV.items():
        rows = []
        if ev.get("records") is not None:
            asked.add((app, "queue")); live |= {f"{app}|{queue_key(r)}" for r in ev["records"]}
            rows += stuck_downloads(app, ev["records"], now, ARR_TITLES.get(app, {}), seen_q)
        if ev.get("health") is not None:
            asked.add((app, "health"))
            if setting("INDEXER_CHECK") == "on": rows += indexer_rows(app, ev["health"])
        for fid, code, sev, label, folder, detail in rows:
            upsert(app, fid, code, sev, label, folder, detail); links.append((app, fid, None, queue_link(apps, app, code))); n += 1
    p_url, p_key = prowlarr_conf()   # #134: Prowlarr's own view of its indexers, when it is set up
    if not p_key or setting("INDEXER_CHECK") != "on": asked.add(("prowlarr", "health"))   # not asked on purpose: rows from an earlier night close
    else:
        try:
            ans = prowlarr_answers(p_url, p_key, now)
            named = arr_named_indexers([h for ev in MISSING_EV.values() for h in ev.get("health") or []])
            p_rows = prowlarr_rows(*ans, now, named)
            asked.add(("prowlarr", "health")); dep_status("prowlarr", True)   # QA r4 L1: asked only once its answer was read to the end; one that cannot be read keeps the open rows, like a Prowlarr that is down
            for fid, code, sev, label, folder, detail in p_rows:
                upsert("prowlarr", fid, code, sev, label, folder, detail); links.append(("prowlarr", fid, None, p_url)); n += 1
        except Exception as e: log("prowlarr indexers:", repr(e)); dep_status("prowlarr", False, repr(e))
    conn.executemany("INSERT OR REPLACE INTO links VALUES(?,?,?,?)", links)
    conn.execute("INSERT OR REPLACE INTO kv VALUES('queue_first_seen',?)", (json.dumps({k: v for k, v in seen_q.items() if k in live}),)); conn.commit()
    if n: log(f"stuck downloads / indexers: {n} row(s)")
    return asked
# Every arr Auditarr talks to (Sonarr, Radarr, Whisparr, Sportarr) speaks API v3, so queue/{id} and health live under /api/v3 for all of them.
QUEUE_CODES = ("DOWNLOAD_STUCK", "IMPORT_STUCK")
ARR_TITLES = {}   # app -> {series/movie id: (title, folder)}; filled by collect() so a stuck download can say what it is for
ARR_SLUGS = {}    # app -> {series/movie id: ("series"|"movie", titleSlug)}; filled with ARR_TITLES, so a "file gone" row links to its title's page
QUEUE_FID = 10 ** 10; INDEXER_FID = 2 * 10 ** 10   # finding ids (negative, like missing items) that can never meet a file id or an episode id; each adds an 8-hex-digit hash (< 4.3e9), so the two ranges never meet either
INDEXER_SOURCES = ("IndexerLongTermStatusCheck", "IndexerSearchCheck", "IndexerRssCheck")   # failing for 6+ hours / nothing to search with / nothing for RSS
def _ago(h): return f"{h / 24:.0f} days" if h >= 48 else f"{max(h, 1):.0f} hour{'s' if round(h) != 1 else ''}"
def _when(v):
    try: return datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() if v else None
    except ValueError: return None
def queue_kind(r):
    """'failed' | 'import' (finished, the app cannot bring it in) | 'download' (still downloading, queued or paused) | None (normal: delayed, importing, waiting its turn)."""
    st, state, ts = (str(r.get("status") or "")).lower(), (str(r.get("trackedDownloadState") or "")).lower(), (str(r.get("trackedDownloadStatus") or "")).lower()
    if st in ("delay", "downloadclientunavailable") or state in ("imported", "importing", "ignored"): return None
    if state in ("failed", "failedpending") or st == "failed": return "failed"
    if state in ("importblocked", "importfailed") or (st == "completed" and ts in ("warning", "error")) or (state == "importpending" and ts in ("warning", "error")): return "import"
    if st == "completed" or state == "importpending": return None
    return "download"
def queue_key(r): return str(r.get("downloadId") or f"queue-{r.get('id')}")
def stuck_downloads(app, records, now, titles=None, first_seen=None):
    """F16: the app's queue -> [(fid, code, sev, label, folder, detail)], one row per download (a season pack is one row, not one per episode).
    Age = since the app grabbed it ('added'; when an old app does not send it, since Auditarr first saw it in the queue: first_seen)."""
    days = float(setting("STUCK_DOWNLOAD_DAYS") or 0); imp_h = float(setting("STUCK_IMPORT_HOURS") or 0); titles = titles or {}; first_seen = first_seen if first_seen is not None else {}
    groups = {}
    for r in records or []: groups.setdefault(queue_key(r), []).append(r)
    rank = {"failed": 0, "import": 1, "download": 2}; out = []
    for dl, rs in groups.items():
        kinds = [(rank[k], k, r) for r in rs for k in [queue_kind(r)] if k]
        if not kinds: continue
        _, kind, r = min(kinds, key=lambda x: x[0])
        t0 = _when(r.get("added")) or first_seen.setdefault(f"{app}|{dl}", now); age_h = (now - t0) / 3600
        if kind in ("failed", "import") and (not imp_h or age_h < imp_h): continue
        if kind == "download" and (not days or age_h < days * 24): continue
        st, state, ts = r.get("status") or "?", r.get("trackedDownloadState") or "?", (r.get("trackedDownloadStatus") or "").lower()
        stalled = kind == "download" and (ts in ("warning", "error") or str(st).lower() == "warning")
        code = "IMPORT_STUCK" if kind == "import" else "DOWNLOAD_STUCK"
        sev = "high" if kind == "failed" or stalled or (kind == "import" and (ts == "error" or str(state).lower() in ("importblocked", "importfailed"))) else "medium"
        pid = r.get("seriesId") or r.get("movieId"); title, folder = titles.get(pid, (None, None))
        eps = sorted({(e.get("seasonNumber") or 0, e.get("episodeNumber") or 0) for e in (x.get("episode") for x in rs) if isinstance(e, dict) and e.get("episodeNumber") is not None})
        if title and eps: label = f"{title} " + ("/".join(f"S{s_:02d}E{e_:02d}" for s_, e_ in eps) if len(eps) <= 3 else f"S{eps[0][0]:02d} ({len(eps)} episodes)")
        else: label = title or str(r.get("title") or dl)[:120]
        pct = 100 - round(100 * sum(float(x.get("sizeleft") or 0) for x in rs[:1]) / (float(r.get("size") or 0) or 1))
        msgs = "; ".join(m_ for sm in (r.get("statusMessages") or []) if isinstance(sm, dict) for m_ in (sm.get("messages") or []) if isinstance(m_, str))
        why = "; ".join(x for x in dict.fromkeys([msgs, str(r.get("errorMessage") or "")]) if x)[:300]
        what = {"failed": "failed in the download client", "import": "finished, not imported", "download": "stalled" if stalled else "not finished"}[kind]
        detail = (f"queue: {what} - status {st}, {state}/{ts or '?'}, {max(0, min(100, pct))}% done, grabbed {datetime.datetime.fromtimestamp(t0):%Y-%m-%d %H:%M} ({_ago(age_h)} ago)"
                  f" | client {r.get('downloadClient') or '?'} | release '{str(r.get('title') or '')[:120]}'" + (f" | says: {why}" if why else "") + f" | queue={r.get('id')} | download={dl}")
        fid = -(QUEUE_FID + int(hashlib.sha1(f"{app}|{dl}".encode()).hexdigest()[:8], 16))
        out.append((fid, code, sev, label, folder, detail))
    return out
def indexer_rows(app, health):
    """F16: the app's own health warnings about indexers -> [(fid, code, sev, label, folder, detail)].
    One row per warning text (H5): silencing a row hides that warning about those indexers, not every later warning of its kind from the same app."""
    out = []
    for h in health or []:
        src = str(h.get("source") or "")
        if src not in INDEXER_SOURCES: continue
        fid = -(INDEXER_FID + int(hashlib.sha1(f"{src}|{h.get('message') or ''}".encode()).hexdigest()[:8], 16)); sev = "high" if str(h.get("type") or "").lower() == "error" or src != "IndexerLongTermStatusCheck" else "medium"
        out.append((fid, "INDEXER_DOWN", sev, f"{SERVICE_NAMES.get(app, app.capitalize())} indexers", None, f"{src}: {str(h.get('message') or '')[:300]} | {h.get('type') or '?'}"))
    return out
PROWLARR_WINDOW_H = 24   # how far back Prowlarr's history is read for "its last search failed"
def prowlarr_answers(base, key, now):
    """#134: three read-only questions to Prowlarr (API v1): its indexers, the ones it has backed off right now, and the last day of search history."""
    get = lambda path: _probe(f"{base}/api/v1/{path}", {"X-Api-Key": key}, timeout=budget_left(60))
    since = datetime.datetime.fromtimestamp(now - PROWLARR_WINDOW_H * 3600, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ixs, sts = get("indexer"), get("indexerstatus")
    if not isinstance(ixs, list) or not isinstance(sts, list): raise ValueError("unexpected answer from Prowlarr")
    try: hist = get(f"history/since?date={since}")
    except Exception as e: log("prowlarr history:", repr(e)); hist = None   # an older Prowlarr: the backed-off list alone still counts
    return ixs, sts, hist if isinstance(hist, list) else []
def arr_named_indexers(health):
    """Indexer names the arrs' own warnings already name ('...: A (Prowlarr), B'), lower case: those have a row, Prowlarr adds no second one."""
    out = set()
    for h in health or []:
        if str(h.get("source") or "") not in INDEXER_SOURCES or ": " not in str(h.get("message") or ""): continue
        for nm in str(h["message"]).rsplit(": ", 1)[1].split(","): out.add(re.sub(r"\s*\(Prowlarr\)\s*$", "", nm.strip(), flags=re.I).strip().lower())
    return out - {""}
PROWLARR_SEARCH_EVENTS = {"indexerquery", "indexerrss", "indexerauth", "2", "3", "4"}   # a search, an RSS read, a login (a failed grab is about one release, not the indexer)
def prowlarr_rows(indexers, statuses, history, now, arr_named=()):
    """#134: Prowlarr's answers -> [(fid, 'INDEXER_DOWN', sev, label, None, detail)], one row per failing indexer that is switched on.
    Failing = Prowlarr has it backed off right now (indexerstatus), or - an app lists an indexer only while it is backed off, so a night can fall
    between two back-offs - its most recent search in the history failed (most recent failure newer than most recent success)."""
    fmt = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
    blocked = {s.get("indexerId"): s for s in statuses or [] if isinstance(s, dict)}; ev = {}
    for i in indexers or []:   # some versions carry the status on the indexer itself
        if isinstance(i, dict) and isinstance(i.get("status"), dict) and i.get("id") not in blocked: blocked[i.get("id")] = i["status"]
    for h in history or []:
        if isinstance(h, dict) and str(h.get("eventType")).lower() in PROWLARR_SEARCH_EVENTS and _when(h.get("date")): ev.setdefault(h.get("indexerId"), []).append((_when(h["date"]), bool(h.get("successful"))))
    out = []
    for i in indexers or []:
        if not isinstance(i, dict) or not i.get("enable") or not i.get("name"): continue
        name = str(i["name"])[:120]; st = blocked.get(i.get("id")) or {}; evs = sorted(ev.get(i.get("id"), [])); till = _when(st.get("disabledTill"))
        ok = [t for t, good in evs if good]; last_ok = ok[-1] if ok else None; fails = [t for t, good in evs if not good and (last_ok is None or t > last_ok)]
        if till and till > now:
            since = _when(st.get("initialFailure")) or _when(st.get("mostRecentFailure")) or (fails[0] if fails else now)
            why = f"Prowlarr stopped using it until {fmt(till)} after repeated failures" + (f", last failure {fmt(_when(st['mostRecentFailure']))}" if _when(st.get("mostRecentFailure")) else "")
        elif fails:
            since = fails[0]; why = f"its last {len(fails)} search{'es' if len(fails) != 1 else ''} failed" + (f", last success {fmt(last_ok)}" if last_ok else f", no success in the last {PROWLARR_WINDOW_H} hours")
        else: continue
        if name.lower() in arr_named: continue   # an arr's own warning names it: that row stands, no second one
        fid = -(INDEXER_FID + int(hashlib.sha1(f"prowlarr|{name}".encode()).hexdigest()[:8], 16))
        out.append((fid, "INDEXER_DOWN", "medium", name, None, f"ProwlarrIndexer: {name} | {why} | failing since {fmt(since)} ({_ago(max(now - since, 0) / 3600)}) | {i.get('protocol') or '?'}"))
    return out
def queue_link(apps, app, code):
    base = (ARR_LINK.get(app) or apps.get(app, ("",))[0] or "").rstrip("/")
    return f"{base}/{'settings/indexers' if code == 'INDEXER_DOWN' else 'activity/queue'}" if base else None
def arr_status_line(app, ids):
    """One line of evidence for episode/movie ids: queue > last grab (+failed) > last search > never."""
    ev = MISSING_EV.get(app, {}); ls = LAST_SEARCH.get(app, {}); out = []
    for i in ids:
        q = ev.get("queue", {}).get(i); g = ev.get("grab", {}).get(i); f = ev.get("fail", {}).get(i); b = ev.get("block", {}).get(i, 0); c = ev.get("cmd", {}).get(i)
        line = (f"downloading now: {q}" if q else c if c else f"last grab {g}" + (f" FAILED {f}" if f and f >= g else "") if g else f"last searched {ls[i]}, nothing found" if ls.get(i) else "never searched by the arr")
        if b: line += f", {b} blocklisted"
        out.append(line)
    return "; ".join(dict.fromkeys(out)) or "no search evidence"
def collect(apps, only=None):
    """only={(app, parent_id)}: build items for those titles alone (import hook) without touching the run-wide MISSING/LAST_SEARCH state."""
    items = []; roots = {}; now = datetime.datetime.now(datetime.timezone.utc); min_days = 0 if only else int(setting("MISSING_MIN_DAYS") or 0)
    if only is None: MISSING.clear(); MISSING_EV.clear(); LAST_SEARCH.clear(); ARR_FOLDERS.clear(); ARR_TITLES.clear(); ARR_SLUGS.clear(); NOFILE.clear(); NOFILE_ASK.clear()
    for app, (base, key, kind) in apps.items():
        try:
            tags = {t["id"]: t["label"] for t in api(base, key, "tag")}
            nofile = NOFILE.setdefault(app, {}) if only is None else {}; keep_nofile = app not in SKIP_MISSING_APPS   # M5: in NOFILE = this app answered in full (M4 takes it out again)
            roots[app] = [r["path"] for r in api(base, key, "rootfolder")]
            if kind == "series":
                for s in api(base, key, "series"):
                    if only is not None and (app, s["id"]) not in only: continue
                    if s.get("path"): ARR_FOLDERS[os.path.normpath(s["path"])] = (app, s.get("title") or "")
                    ARR_TITLES.setdefault(app, {})[s["id"]] = (s.get("title") or "", s.get("path")); ARR_SLUGS.setdefault(app, {})[s["id"]] = ("series", s.get("titleSlug"))
                    intent = intent_from_tags(tags.get(t, "") for t in s.get("tags", []))
                    has_files = series_has_files(s)
                    if not has_files and not (min_days and s.get("monitored")):
                        if only is None and keep_nofile and not intent["ignore"]: NOFILE_ASK.setdefault(app, {})[s["id"]] = bool(s.get("monitored"))
                        continue
                    files = api(base, key, f"episodefile?seriesId={s['id']}") if has_files else []; eps_by_file = {}; season_last = {}
                    all_eps = api(base, key, f"episode?seriesId={s['id']}")
                    for e in all_eps:
                        sn = e.get("seasonNumber", 0); season_last[sn] = max(season_last.get(sn, 0), e.get("episodeNumber", 0))
                        if e.get("lastSearchTime"): LAST_SEARCH.setdefault(app, {})[e["id"]] = e["lastSearchTime"][:10]
                        if keep_nofile and not e.get("hasFile") and not intent["ignore"]: nofile[e["id"]] = (s["id"], sn, e.get("episodeNumber"), bool(s.get("monitored") and e.get("monitored")))
                        if e.get("hasFile") and e.get("episodeFileId"): eps_by_file.setdefault(e["episodeFileId"], []).append(e)
                        elif min_days and s.get("monitored") and e.get("monitored") and not e.get("hasFile") and sn > 0 and (e.get("airDateUtc") or e.get("releaseDate")) and not intent["ignore"]:
                            try: aired = datetime.datetime.fromisoformat(e["airDateUtc"].replace("Z", "+00:00")) if e.get("airDateUtc") else datetime.datetime.fromisoformat(e["releaseDate"]).replace(tzinfo=datetime.timezone.utc); days = (now - aired).days
                            except ValueError: continue
                            label = f"{s['title']} S{sn:02d}E{e.get('episodeNumber', 0):02d}" if e.get("episodeNumber") is not None else f"{s['title']} - {e.get('title') or '?'} ({aired.date().isoformat()})"
                            if days >= min_days: MISSING.append(dict(app=app, kind="series", id=e["id"], parent_id=s["id"], label=label, path=s.get("path"), released=aired.date().isoformat(), days=days, ep_title=e.get("title") or "", last_search=(e.get("lastSearchTime") or "")[:10], slug=s.get("titleSlug")))
                    if not has_files: continue
                    for f in files:
                        eps = sorted(eps_for_file(f, eps_by_file, all_eps), key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0)))
                        edge = bool(eps) and (eps[0].get("seasonNumber") or 0) > 0 and any(e.get("episodeNumber") in (1, season_last.get(e.get("seasonNumber", 0))) for e in eps)
                        label = file_label(s["title"], eps)
                        srt = s.get("runtime") or 0
                        exp = sum((e.get("runtime") or srt) for e in eps) * 60 if eps else srt * 60
                        exp_lo = sum(min(e.get("runtime") or srt, srt) if srt else (e.get("runtime") or 0) for e in eps) * 60 if eps else srt * 60
                        items.append(dict(app=app, kind=kind, fid=f["id"], parent_id=s["id"], label=label, path=f.get("path"), size=f.get("size") or 0,
                            orig=canon(LANG_NAME.get((s.get("originalLanguage") or {}).get("name"), "")), intent=intent, title=s["title"], season=(eps[0].get("seasonNumber") if eps else None),
                            ep_titles=[e.get("title") or "" for e in eps], quality=f.get("quality", {}).get("quality", {}), mi=f.get("mediaInfo") or {},
                            expected=exp, expected_lo=exp_lo, date_added=f.get("dateAdded"), ep_ids=[e["id"] for e in eps], n_eps=len(eps), series_type=s.get("seriesType"),
                            edge=edge, slug=s.get("titleSlug"), monitored=bool(s.get("monitored")) and all(e.get("monitored") for e in eps)))
            else:
                for m in api(base, key, "movie"):
                    if only is not None and (app, m["id"]) not in only: continue
                    if m.get("path"): ARR_FOLDERS[os.path.normpath(m["path"])] = (app, m.get("title") or "")
                    ARR_TITLES.setdefault(app, {})[m["id"]] = (f"{m.get('title') or ''} ({m.get('year')})", m.get("path")); ARR_SLUGS.setdefault(app, {})[m["id"]] = ("movie", m.get("titleSlug"))
                    intent = intent_from_tags(tags.get(t, "") for t in m.get("tags", []))
                    if m.get("lastSearchTime"): LAST_SEARCH.setdefault(app, {})[m["id"]] = m["lastSearchTime"][:10]
                    if not m.get("hasFile"):
                        if keep_nofile and not intent["ignore"]: nofile[m["id"]] = (m["id"], None, None, bool(m.get("monitored")))
                        if min_days and m.get("monitored") and m.get("isAvailable") and not intent["ignore"]:
                            rel = m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas")
                            try: rd = datetime.datetime.fromisoformat(rel.replace("Z", "+00:00")) if rel else None
                            except ValueError: rd = None
                            if rd and (now - rd).days >= min_days: MISSING.append(dict(app=app, kind="movie", id=m["id"], parent_id=m["id"], label=f"{m['title']} ({m.get('year')})", path=m.get("path"), released=rd.date().isoformat(), days=(now - rd).days, ep_title="", last_search=(m.get("lastSearchTime") or "")[:10], slug=m.get("titleSlug")))
                        continue
                    for f in api(base, key, f"moviefile?movieId={m['id']}"):
                        items.append(dict(app=app, kind=kind, fid=f["id"], parent_id=m["id"], label=f"{m['title']} ({m.get('year')})", path=f.get("path"),
                            size=f.get("size") or 0, orig=canon(LANG_NAME.get((m.get("originalLanguage") or {}).get("name"), "")), intent=intent, title=m["title"], season=None,
                            ep_titles=[], quality=f.get("quality", {}).get("quality", {}), mi=f.get("mediaInfo") or {}, expected=(m.get("runtime") or 0) * 60,
                            date_added=f.get("dateAdded"), ep_ids=[], n_eps=0, slug=m.get("titleSlug"), monitored=bool(m.get("monitored"))))
            n = sum(1 for i in items if i["app"] == app); log(f"{app}: {n} files"); progress(detail=f"{app}: {n} files listed")
            if only is None: MISSING_EV[app] = search_evidence(base, key, now, app)
            dep_status(app, True)
        except Exception as e:
            log(f"{app}: API error {e!r} - skipped this run"); roots.pop(app, None); dep_status(app, False, repr(e))
            items[:] = [i for i in items if i["app"] != app]   # QA r4 M4: skipped means all of it. A list that broke off partway used to count as the app's whole answer,
            if only is None: MISSING[:] = [m for m in MISSING if m["app"] != app]; LAST_SEARCH.pop(app, None); NOFILE.pop(app, None); NOFILE_ASK.pop(app, None)   # and the rows of every title it had not reached were closed, then announced as new the next night
    return items, roots

# ---------- state ----------
def db():
    c = sqlite3.connect(DB_PATH, timeout=60); c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS probe(path TEXT PRIMARY KEY, size INTEGER, mtime REAL, probed_at REAL, ok INTEGER, data TEXT);
    CREATE TABLE IF NOT EXISTS finding(id TEXT PRIMARY KEY, app TEXT, fid INTEGER, check_code TEXT, severity TEXT, label TEXT, path TEXT,
        detail TEXT, first_seen REAL, last_seen REAL, resolved_at REAL, notified INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS run(started REAL, finished REAL, files INTEGER, probed INTEGER, active INTEGER, new INTEGER, resolved INTEGER);
    CREATE TABLE IF NOT EXISTS action(ts REAL, mode TEXT, kind TEXT, app TEXT, target TEXT, label TEXT, detail TEXT, result TEXT);
    CREATE TABLE IF NOT EXISTS rescan_log(app TEXT, parent_id INTEGER, ts REAL, PRIMARY KEY(app, parent_id));
    CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS fixfail(kind TEXT, path TEXT, mtime REAL, tries INTEGER, last REAL, error TEXT, PRIMARY KEY(kind, path));
    CREATE TABLE IF NOT EXISTS upcoming(app TEXT, fid INTEGER, label TEXT, ts REAL, PRIMARY KEY(app, fid));
    CREATE TABLE IF NOT EXISTS flake(ts REAL, service TEXT, what TEXT, error TEXT);
    """)
    cols = [r[1] for r in c.execute("PRAGMA table_info(probe)")]
    if "ver" not in cols: c.execute("ALTER TABLE probe ADD COLUMN ver INTEGER DEFAULT 1")
    if "seen" not in cols: c.execute("ALTER TABLE probe ADD COLUMN seen REAL"); c.execute("ALTER TABLE probe ADD COLUMN owner TEXT")   # #139: the last run an arr listed this file, and for which episodes/movie ("app|id,id")
    fcols = [r[1] for r in c.execute("PRAGMA table_info(finding)")]
    if "seen_runs" not in fcols: c.execute("ALTER TABLE finding ADD COLUMN seen_runs INTEGER DEFAULT 1")
    if "handed_off" not in fcols: c.execute("ALTER TABLE finding ADD COLUMN handed_off INTEGER DEFAULT 0")
    rcols = [r[1] for r in c.execute("PRAGMA table_info(run)")]
    if "extra" not in rcols: c.execute("ALTER TABLE run ADD COLUMN extra TEXT")
    ucols = [r[1] for r in c.execute("PRAGMA table_info(upcoming)")]
    if ucols and "why" not in ucols: c.execute("ALTER TABLE upcoming ADD COLUMN why TEXT DEFAULT 'next up'")
    c.execute("CREATE TABLE IF NOT EXISTS links(app TEXT, fid INTEGER, plex TEXT, arr TEXT, PRIMARY KEY(app, fid))")
    c.execute("CREATE TABLE IF NOT EXISTS subtag_seen(path TEXT PRIMARY KEY, mtime REAL, result TEXT, ts REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, ts REAL, job TEXT, status TEXT, done_at REAL)")
    jcols = [r[1] for r in c.execute("PRAGMA table_info(jobs)")]
    if "started_at" not in jcols: c.execute("ALTER TABLE jobs ADD COLUMN started_at REAL")
    c.execute("CREATE TABLE IF NOT EXISTS realdur(path TEXT PRIMARY KEY, mtime REAL, dur REAL, ts REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS trackprefs(path TEXT PRIMARY KEY, mtime REAL, ts REAL, note TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS fixtry(kind TEXT, path TEXT, check_code TEXT, before TEXT, size INTEGER, mtime REAL, ts REAL, after TEXT, PRIMARY KEY(kind, path))")   # #49: what a fix button's check said before and after
    c.execute("CREATE INDEX IF NOT EXISTS fixtry_path ON fixtry(path)")
    c.execute("CREATE TABLE IF NOT EXISTS changed(path TEXT PRIMARY KEY, ts REAL, what TEXT)")   # every media file Auditarr itself changed: Dedupearr reads it at /api/changed
    c.execute("CREATE TABLE IF NOT EXISTS hardsub(path TEXT PRIMARY KEY, mtime REAL, verdict TEXT, score REAL, best_t REAL, ts REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS verdict(finding TEXT PRIMARY KEY, path TEXT, size INTEGER, mtime REAL, concl TEXT, ts REAL)")   # H4: a content check's verdict and the file it was made on
    c.execute("CREATE TABLE IF NOT EXISTS plexsel(rk TEXT PRIMARY KEY, ts REAL, audio_id TEXT, sub_id TEXT)")
    c.execute("""CREATE TABLE IF NOT EXISTS watch(app TEXT, parent_id INTEGER, season INTEGER, title TEXT, library TEXT, files INTEGER, bytes INTEGER, leaf INTEGER, viewed INTEGER,
        plays INTEGER, last_played REAL, added REAL, status TEXT, show_rk TEXT, item_rk TEXT, updated REAL)""")
    wcols = [r[1] for r in c.execute("PRAGMA table_info(watch)")]
    if "show_last" not in wcols: c.execute("ALTER TABLE watch ADD COLUMN show_last REAL")
    c.execute("""CREATE TABLE IF NOT EXISTS regrab(id INTEGER PRIMARY KEY, ts REAL, app TEXT, kind TEXT, parent_id INTEGER, fid INTEGER, ep_ids TEXT, label TEXT,
        orig_path TEXT, trash_dest TEXT, code TEXT, status TEXT, note TEXT, checked_at REAL, actor TEXT)""")
    c.commit(); return c
REGRAB_PENDING = "waiting for the arr to import a replacement"
# QA r4 L11: the wait is over, but the app did not answer on this audit - nobody could ask it whether a new copy arrived. The re-download stays pending
# (so its original stays in the trash, see regrab_keeps) with this as its note, and the page shows "waiting on <App>" until the app answers.
SAY_REGRAB_WAITING = "waiting on {app}: it did not answer on the last audit, so nobody could ask whether a new copy arrived. The original stays safe in the trash, and the next audit asks again."
# QA r7 L5: an app missing from Setup on one audit may only be missing for a moment (its key file not readable yet at boot, an address cleared and typed
# again). It waits like an app that did not answer; only an app still missing on an audit a day or more after the first one gives the re-download up.
SAY_REGRAB_UNSET_NOW = ("waiting on {app}: it is not set up in Auditarr right now, so nobody could ask whether a new copy arrived. The original stays safe "
                        "in the trash. If {app} is still not set up on an audit a day from now, the re-download is given up and the original stays in the trash for Put back.")
def regrab_waiting_on(app, status, note): return app.capitalize() if status == "pending" and note in (SAY_REGRAB_WAITING.format(app=app.capitalize()), SAY_REGRAB_UNSET_NOW.format(app=app.capitalize())) else ""
UNSET_GONE_S = 20 * 3600   # QA r8 N8: an app missing from Setup on two audits at least this far apart is gone. Not 24 h: two nightly runs start
                           # 86400 s apart give or take a few milliseconds (and 23 h on a daylight-saving night), so "a day" was missed about half the time
REGRAB_UNSET_GIVE_UP_S = UNSET_GONE_S   # QA r7 L5: a re-download whose app is gone that long is given up
def absent_since(conn, k, want, apps, now):
    """{app: when an audit first found it missing from Setup} for the apps in `want` that are missing now, kept in kv `k`. An app that is set up
    again, or no longer in `want`, drops out, so a later absence starts counting afresh (QA r7 L5, QA r8 N5). A time ahead of `now` (a clock
    that was set back) counts from now."""
    try: seen = json.loads((conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone() or ["{}"])[0])
    except (ValueError, TypeError): seen = {}
    seen = seen if isinstance(seen, dict) else {}
    out = {a: (seen[a] if isinstance(seen.get(a), (int, float)) and seen[a] <= now else now) for a in sorted(want) if a not in apps}
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES(?, ?)", (k, json.dumps(out))); return out
# QA r5 L1: the wait is over and the app is no longer in Setup, so it will never be asked. The re-download is given up (no longer pending): nothing is
# put back and nothing is deleted by this step; the original stays in the trash with its usual clean-up date, like any decided re-download.
SAY_REGRAB_NOT_SET_UP = ("{app} is no longer set up in Auditarr, so nobody can ask it whether a new copy arrived. Nothing was put back and nothing was deleted: "
                         "the original stays in the trash until its clean-up date, and Trash → Put back brings it back.")
def record_regrab(conn, app, kind, parent_id, fid, ep_ids, label, orig_path, dest, code, actor):
    conn.execute("INSERT INTO regrab(ts,app,kind,parent_id,fid,ep_ids,label,orig_path,trash_dest,code,status,note,actor) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
                 (time.time(), app, kind, parent_id, fid, json.dumps(ep_ids or []), label, orig_path, dest, code, REGRAB_PENDING, actor)); conn.commit()
def sample_hash(path, chunk=4 << 20):
    """Cheap fingerprint of a large media file: size + sha256 of the first, middle and last 4 MB (the MP4 index lives at one end)."""
    h = hashlib.sha256(); size = os.path.getsize(path); h.update(str(size).encode())
    with open(path, "rb") as fh:
        for off in (0, max(0, size // 2 - chunk // 2), max(0, size - chunk)):
            fh.seek(off); h.update(fh.read(chunk))
    return h.hexdigest()
def moved_with(dest, orig, logmap=None):
    """#B: the sidecars that went to the trash in the same move as `dest`, as [(place in the trash, place in the library)].
    Moves since #A are written in LOG.txt; for an older move: subtitle/info files beside it whose name continues its own (sidecar_names),
    that nothing logged as moved on its own, stamped into the trash within two minutes of it (moves back then set every file's time to the
    time of the move; since H6 a move keeps the file's own times, so only the log ties a move's files together). A sidecar itself comes back alone."""
    logmap = trash_log() if logmap is None else logmap; e = logmap.get(dest)
    if e and e["move"]:
        if e["main"]: return []
        return sorted((p, x["orig"]) for p, x in logmap.items() if x["move"] == e["move"] and x["main"] == dest)
    d = os.path.dirname(dest)
    try: names = os.listdir(d); t0 = os.stat(dest).st_mtime
    except OSError: return []
    out = []
    for n in sidecar_names(names, os.path.basename(dest)):
        p = os.path.join(d, n)
        if p in logmap: continue
        try:
            if abs(os.stat(p).st_mtime - t0) <= 120: out.append((p, os.path.join(os.path.dirname(orig), n)))
        except OSError: pass
    return out
def restore_file(dest, orig):
    """Move a quarantined file back to its original path, with the sidecars that went to the trash in the same move (#B) and nothing else.
    Never replaces a file in the library: the file itself refuses (FileExistsError); a sidecar whose place is taken again (a newer subtitle
    arrived) stays in the trash, where Put back still reaches it. -> a sentence naming what stayed in the trash, '' when everything came back."""
    guard_write(f"restore {dest}")
    with _TRASH_GUARD:
        if os.path.lexists(orig): raise FileExistsError(orig)
        side = moved_with(dest, orig)
        os.makedirs(os.path.dirname(orig), exist_ok=True); os.rename(dest, orig); back = [(dest, orig)]; kept = []
        for sd, so in side:
            if not os.path.isfile(sd): continue
            if os.path.lexists(so): kept.append(os.path.basename(so)); continue
            try: os.rename(sd, so); back.append((sd, so))
            except OSError as e: log(f"restore: {sd} stays in the trash ({e!r})"); kept.append(os.path.basename(so))
        ts = datetime.datetime.now().isoformat(timespec='seconds')
        with open(os.path.join(TRASH_DIR, "LOG.txt"), "a", encoding="utf-8", errors="surrogateescape") as f: f.write("".join(f"{ts}\trestore\t{a}\t->\t{b}\n" for a, b in back))
    return SAY_RESTORE_KEPT.format(names=", ".join(kept)) if kept else ""
CHANGED_WORDS = {"fixdefaults": "set the default audio and subtitle tracks", "subtag": "labelled the subtitles", "fixtag": "labelled the audio", "remuxmkv": "rewrapped the file",
                 "fixheader": "repaired the time bar", "fixsync": "fixed the audio delay"}   # the kinds of change that rewrite bytes of a media file
def note_changed(conn, path, kind, ts=None):
    """Remember that Auditarr changed this media file. A download copy of it is then no longer byte-identical, and Dedupearr (which reads this list
    at /api/changed) can say why instead of guessing."""
    if not path or kind not in CHANGED_WORDS: return
    conn.execute("INSERT OR REPLACE INTO changed VALUES(?,?,?)", (path, ts or time.time(), CHANGED_WORDS[kind]))
def backfill_changed(conn):
    """Once: fill the list from what older builds already recorded (default tracks, subtitle labels, and the Actions log for button presses)."""
    if conn.execute("SELECT 1 FROM kv WHERE k='changed_backfill'").fetchone(): return 0
    n0 = conn.execute("SELECT COUNT(*) FROM changed").fetchone()[0]
    for path, ts in conn.execute("SELECT path, ts FROM trackprefs WHERE note LIKE 'audio default%'").fetchall(): conn.execute("INSERT OR IGNORE INTO changed VALUES(?,?,?)", (path, ts, CHANGED_WORDS["fixdefaults"]))
    for path, ts in conn.execute("SELECT path, ts FROM subtag_seen WHERE result LIKE '%=%'").fetchall(): conn.execute("INSERT OR REPLACE INTO changed VALUES(?,?,?)", (path, ts, CHANGED_WORDS["subtag"]))
    for ts, kind, app, target, result in conn.execute("SELECT ts, kind, app, target, result FROM action WHERE mode='on' AND kind IN ('fixtag','remuxmkv','fixheader','fixsync') ORDER BY ts").fetchall():
        if str(result or "").startswith(("ERROR", "REFUSED", "not done")): continue
        r = conn.execute("SELECT path FROM finding WHERE app=? AND fid=? AND path IS NOT NULL AND path != '' ORDER BY last_seen DESC LIMIT 1", (app, target)).fetchone()
        if r: conn.execute("INSERT OR REPLACE INTO changed VALUES(?,?,?)", (r[0], ts, CHANGED_WORDS[kind]))
    conn.execute("INSERT OR REPLACE INTO kv VALUES('changed_backfill', ?)", (str(time.time()),)); conn.commit()
    return conn.execute("SELECT COUNT(*) FROM changed").fetchone()[0] - n0
def ui_changed(conn):
    """For Dedupearr: the files Auditarr changed (path, when, what in plain words) and where its trash is, so Dedupearr never mistakes the trash for the library."""
    return {"app": "Auditarr", "trash_dir": TRASH_DIR, "trash_days": TRASH_DAYS, "files": [[r[0], int(r[1] or 0), r[2]] for r in conn.execute("SELECT path, ts, what FROM changed ORDER BY path")]}
RESTORE_SEEN_S = float(E("RESTORE_SEEN_S", "60"))
def reopen_restored(conn, apps, app, kind, pid, old_fid, orig, ts, started):
    """#57: a file put back from the trash is back in the library now, so its rows go back on the list in this same run - not a night later, when
    any fresh run in between (a staged update) finds them first and they look like a changed detector. The arr gives the file a new id once its
    rescan has seen it; we wait a short while for that id so tomorrow's audit keeps the same rows. -> rows re-opened"""
    old = [r for r in conn.execute("SELECT check_code, severity, label, detail FROM finding WHERE app=? AND fid=? AND resolved_at IS NOT NULL AND resolved_at>=?", (app, old_fid, ts - 1)).fetchall()
           if ROW_MAKER.get(r[0]) == "check" and r[0] != "MISSING_FILE"]
    conn.commit()   # never hold the write lock while waiting for the arr
    if not old: return 0
    fid = old_fid; end = time.time() + RESTORE_SEEN_S; norm = os.path.normpath(orig)
    while app in apps:
        try:
            base, key, _ = apps[app]; hit = [r for r in (api(base, key, f"episodefile?seriesId={pid}" if kind == "series" else f"moviefile?movieId={pid}") or []) if os.path.normpath(r.get("path") or "") == norm]
            if hit: fid = hit[0]["id"]; break
        except Exception as e: log("reopen_restored:", app, repr(e))
        if time.time() >= end: log(f"restored file not listed by {app} after {RESTORE_SEEN_S:g}s - rows re-opened under the old file id; the next audit re-keys them"); break
        time.sleep(5)
    for code, sev, label, detail in old:
        upsert_finding(conn, hashlib.sha1(f"{app}|{fid}|{code}".encode()).hexdigest()[:16], app, fid, code, sev, label, orig, detail, started)
    conn.commit(); return len(old)
def regrab_waits(conn, rid, app, fid, label, code, note0, started, unset=False):
    """L11: this pending re-download's wait is over and its app did not answer. Say so on the row (once in Actions, one log line a night); it stays pending.
    unset (QA r7 L5): the app is not set up right now, and has not been missing a day yet."""
    waiting = (SAY_REGRAB_UNSET_NOW if unset else SAY_REGRAB_WAITING).format(app=app.capitalize())
    if note0 != waiting:
        conn.execute("UPDATE regrab SET note=?, checked_at=? WHERE id=?", (waiting, started, rid)); record_action(conn, "on", "regrab-check", app, fid, label, f"{code} re-grab outcome", waiting)
    log(f"re-download of {label}: the wait is over, but {app} {'is not set up right now' if unset else 'did not answer'} - nothing is put back tonight, asked again on the next audit")
def regrab_unset_since(conn, apps, started):
    """QA r7 L5: {app: start of the first audit that found it missing from Setup}, kept in kv for the apps of pending re-downloads. An app that is
    set up again, or has nothing pending any more, drops out, so a later absence starts counting afresh."""
    return absent_since(conn, "regrab_unset_since", {a for (a,) in conn.execute("SELECT DISTINCT app FROM regrab WHERE status='pending'")}, apps, started)
def regrab_unset(conn, rid, app, fid, label, code, note0, started, unset):
    """QA r7 L5: the wait is over and the app is not set up. Given up once it was already missing on an audit UNSET_GONE_S or more ago (the day
    before), else it waits. -> line or None"""
    if started - unset.get(app, started) >= REGRAB_UNSET_GIVE_UP_S: return regrab_given_up(conn, rid, app, fid, label, code, started)
    regrab_waits(conn, rid, app, fid, label, code, note0, started, unset=True)
def regrab_given_up(conn, rid, app, fid, label, code, started):
    """QA r5 L1: this re-download's app is no longer set up. Decide it once (Actions, the night's message); the trash copy is left as it is. -> the line"""
    note = SAY_REGRAB_NOT_SET_UP.format(app=app.capitalize())
    conn.execute("UPDATE regrab SET status='given_up', note=?, checked_at=? WHERE id=?", (note, started, rid))
    record_action(conn, "on", "regrab-check", app, fid, label, f"{code} re-grab outcome", f"given_up: {note}"); return f"{label}: given_up - {note}"
def regrabs_unasked(conn, started, apps=None):
    """L11, for an audit that stops because no app listed anything (check_regrabs never runs then): the re-downloads whose wait is over still say whom they wait on.
    QA r5 L1: one whose app is no longer set up (not in apps) is given up instead of waiting for ever (QA r7 L5: once it was missing a day ago too)."""
    wait = float(cfg("REGRAB_WAIT_DAYS", REGRAB_WAIT_DAYS)); unset = regrab_unset_since(conn, apps, started) if apps is not None else {}
    for rid, ts, app, fid, label, code, note0 in conn.execute("SELECT id,ts,app,fid,label,code,note FROM regrab WHERE status='pending' ORDER BY id").fetchall():
        if (started - ts) <= wait * 86400: continue
        if apps is not None and app not in apps: regrab_unset(conn, rid, app, fid, label, code, note0, started, unset)
        elif app not in NOFILE: regrab_waits(conn, rid, app, fid, label, code, note0, started)
    conn.commit()
def check_regrabs(conn, apps, items, found, started):
    """Close the loop on every pending re-grab: did the arr import a replacement, and is it actually better?
    found = {(app, fid): set(check codes)} from this run. Returns human lines for the notification."""
    rows = conn.execute("SELECT id,ts,app,kind,parent_id,fid,ep_ids,label,orig_path,trash_dest,code,note FROM regrab WHERE status='pending' ORDER BY id").fetchall()   # oldest first: the first original of a file wins (#A)
    unset = regrab_unset_since(conn, apps, started)   # QA r7 L5: before the early return, so an absence with nothing pending is not remembered
    if not rows: conn.commit(); return []
    by_parent = {}
    for it in items: by_parent.setdefault((it["app"], it["parent_id"]), []).append(it)
    out = []; wait = float(cfg("REGRAB_WAIT_DAYS", REGRAB_WAIT_DAYS))
    for rid, ts, app, kind, pid, fid, ep_ids, label, orig, dest, code, note0 in rows:
        eps = set(json.loads(ep_ids or "[]")); cur = None
        for it in by_parent.get((app, pid), []):
            if kind == "movie" or (eps & set(it["ep_ids"])): cur = it; break
        status = note = None; norm = os.path.normpath(orig or "")
        if conn.execute("SELECT 1 FROM regrab WHERE orig_path=? AND id<? AND status='restored' AND checked_at>=?", (orig, rid, ts)).fetchone():
            # #A: the same file was re-grabbed twice before anything was decided, and the older original is back already: that one wins
            status, note = "restored", SAY_LATER_COPY
        elif cur and not cur.get("missing") and cur.get("path"):
            same_path = os.path.normpath(cur["path"]) == norm
            trash_exists = bool(dest and os.path.isfile(dest))      # a restore moves the trash copy back, so if it is still there the arr imported something
            try: identical = trash_exists and os.path.getsize(dest) == (cur.get("disk_size") or -1)
            except OSError: identical = False
            replaced = (not same_path) or (cur.get("mtime") or 0) > ts or trash_exists
            if replaced:
                codes = found.get((app, cur["fid"]), set()); same_rel = " (the arr re-downloaded the identical release - block that group or pick another manually)" if identical else ""
                if code in codes: status, note = "same_defect", f"replacement {os.path.basename(cur['path'])} still has {code}{same_rel}; original stays in the trash until purge"
                else: status, note = "imported", f"replacement {os.path.basename(cur['path'])} passes {code}" + (f" (other findings: {', '.join(sorted(codes))})" if codes else " - clean")
            elif same_path and os.path.exists(cur["path"]): status, note = "restored", "original is back in place (restored by hand or via the UI)"
        if status is None and (started - ts) > wait * 86400 and app not in apps:   # QA r5 L1: no longer set up, so the wait below would never end
            line_ = regrab_unset(conn, rid, app, fid, label, code, note0, started, unset)   # QA r7 L5: ...for good only after a day of audits without it
            if line_: out.append(line_)
            continue
        if status is None and (started - ts) > wait * 86400 and cur is None and app not in NOFILE:   # QA r4 L11: the app did not answer for this title
            # (it is down, or its list broke off partway: M4). "It lists no file" was not said by anyone, so nothing is put back tonight: a new copy
            # imported under another name would end up next to the restored original. The next audit asks again.
            regrab_waits(conn, rid, app, fid, label, code, note0, started); continue
        if status is None and regrab_waiting_on(app, "pending", note0): conn.execute("UPDATE regrab SET note=? WHERE id=?", (REGRAB_PENDING, rid))   # the app answers again and there is still time: an ordinary wait
        if status is None and (started - ts) > wait * 86400:
            if dest and os.path.isfile(dest) and not os.path.exists(orig):
                try:
                    left = restore_file(dest, orig); conn.execute("DELETE FROM probe WHERE path=?", (orig,)); resc = rescan_for_path(apps, orig)
                    back = reopen_restored(conn, apps, app, kind, pid, fid, orig, ts, started)
                    status, note = "restored", f"nothing imported in {wait:g} days - original restored from the trash; {resc}" + (f"; {back} finding(s) back on the list" if back else "") + (f"; {left}" if left else "")
                except Exception as e: status, note = "restore_failed", err_result(e)
            elif os.path.exists(orig): status, note = "restored", "original is back in place"
            else: status, note = "lost", "nothing imported and the quarantined copy is gone (purged or moved by hand)"
        if status:
            conn.execute("UPDATE regrab SET status=?, note=?, checked_at=? WHERE id=?", (status, note, started, rid))
            record_action(conn, "on", "regrab-check", app, fid, label, f"{code} re-grab outcome", f"{status}: {note}"); out.append(f"{label}: {status} - {note}")
            queue_plex((cur or {}).get("path") or orig)
    conn.commit(); return out
def record_action(conn, mode, kind, app, target, label, detail, result):
    if str(result).startswith("ERROR") and sys.exc_info()[1] is not None: note_error(f"{kind} {label}: {str(result)[:160]}")
    conn.execute("INSERT INTO action VALUES(?,?,?,?,?,?,?,?)", (time.time(), mode, kind, app, str(target), label, detail, result)); conn.commit()
    msg = f"[{mode}] {kind} {app} {label}: {detail} -> {result}"; log("ACTION", msg); progress(action=msg)

# ---------- ffprobe ----------
PROBE_ENTRIES = ("format=duration,size,format_name:format_tags=title:"
    "stream=index,codec_type,codec_name,profile,pix_fmt,color_transfer,field_order,start_time,width,height,channels:"
    "stream_disposition=default,forced,hearing_impaired,attached_pic,comment,visual_impaired:"   # a section of its own: 'disposition' inside stream= returns no flags at all (ffmpeg 7 and later)
    "stream_tags=language,title,NUMBER_OF_FRAMES,NUMBER_OF_FRAMES-eng,DURATION,DURATION-eng:stream_side_data=side_data_type,dv_profile,dv_bl_signal_compatibility_id")
def ffprobe(path):
    try: p = run_capped(["ffprobe", "-v", "error", "-show_entries", PROBE_ENTRIES, "-of", "json", path], 120, text=True)   # #98: killed and reaped on a timeout; inside a content check, never past its budget
    except subprocess.TimeoutExpired: return False, {"error": "ffprobe timeout"}
    if p.returncode != 0: return False, {"error": (p.stderr or "ffprobe failed").strip()[:300]}
    try: return True, json.loads(p.stdout)
    except Exception as e: return False, {"error": f"bad ffprobe json {e}"}
def probe_all(conn, items):
    todo = []; cache = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT path,size,mtime,ver FROM probe")}
    for it in items:
        p = it["path"]
        if not p: continue
        try: st = os.stat(p)
        except FileNotFoundError: it["missing"] = True; continue
        except OSError as e: it["stat_err"] = str(e); continue
        it["disk_size"] = st.st_size; it["mtime"] = st.st_mtime; c = cache.get(p)
        if c is None or c[0] != st.st_size or abs((c[1] or 0) - st.st_mtime) > 1 or (c[2] or 1) != PROBE_VERSION: todo.append(it)
    todo = todo[:PROBE_MAX]
    log(f"ffprobe: {len(todo)} new/changed files (workers={PROBE_WORKERS})"); progress("ffprobe", f"{len(todo)} new/changed files", 0, len(todo))
    done = 0
    def work(it): ok, data = ffprobe(it["path"]); return it, ok, data
    conn.commit(); buf = []; flushed = time.time()   # the database is never held while waiting for a file: results are collected, then written and committed in one go
    def flush():
        if buf: conn.executemany("INSERT OR REPLACE INTO probe(path,size,mtime,probed_at,ok,data,ver) VALUES(?,?,?,?,?,?,?)", buf); conn.commit(); buf.clear()
    try:
        with ThreadPoolExecutor(PROBE_WORKERS) as ex:
            for it, ok, data in ex.map(work, todo):
                buf.append((it["path"], it["disk_size"], it["mtime"], time.time(), int(ok), json.dumps(data), PROBE_VERSION)); done += 1
                if len(buf) >= 200 or time.time() - flushed > 10: flush(); flushed = time.time()
                if done % 25 == 0 or len(todo) <= 100: progress(done=done, detail=os.path.basename(it["path"]))   # #19: a short list (one show) counts every file
                if done % 200 == 0: log(f"  probed {done}/{len(todo)}")
    finally: flush()
    rows = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT path,ok,data FROM probe")}
    for it in items:
        r = rows.get(it.get("path"))
        if r: it["probe_ok"] = bool(r[0]); it["probe"] = json.loads(r[1])
    return len(todo)
FILE_GONE_GROUP = 3   # #139: this many titles gone from one folder are one row about the folder
def file_gone_fid(app, folder, night=None):
    """The folder row's number, far below any -(episode id). QA r4 L5: it also carries the night the loss was first seen, so a row that was ignored
    stands for that night's loss only; a later loss in the same folder is another row. No night = a loss noted before nights were kept: the old number.
    QA r5 L2: a "night" may also be the start of one audit (see file_gone_pass), for a loss seen later on a day whose folder row was already ignored."""
    return -(2_000_000_000 + int(hashlib.sha1(f"{app}|{folder}|{night}".encode() if night else f"{app}|{folder}".encode()).hexdigest()[:7], 16))
def file_gone_nights(conn):
    """{"app|id": "YYYY-MM-DD"}: the day of the audit that first saw each loss (QA r5 L2: or that audit's start, "YYYY-MM-DDTHH:MM:SS", when the folder
    row of that day was already ignored). Set once, when the title joins the 'file gone' list, and kept as long as it is on it."""
    try: v = json.loads((conn.execute("SELECT v FROM kv WHERE k='file_gone_night'").fetchone() or ["{}"])[0]); return v if isinstance(v, dict) else {}
    except ValueError: return {}
def file_gone_state(conn):
    try: return json.loads((conn.execute("SELECT v FROM kv WHERE k='file_gone'").fetchone() or ["{}"])[0]) or {}
    except ValueError: return {}
def file_gone_pass(conn, items, missing, started, apps=None):
    """#139: which episodes/movies had a file on the last run and have none now. The probe table already has a row per file the arrs listed; each
    run stamps those rows with the run's time and the episode/movie ids the file belongs to. A row that was stamped on the app's latest run, is not
    listed now, and belongs to an id the app still lists WITHOUT a file (NOFILE), is a file that went away since. -> {"app|id": [old path, last seen]},
    kept in kv for as long as the title has no file (so night two still says what happened).
    QA r4 M5: the app's own list decides, not the 'missing' check - so the air date, MISSING_MIN_DAYS, specials and monitoring play no part. A title
    deleted from the app is in no list and is not reported; an upgraded or renamed file belongs to a title that has a file.
    Not one of these: a file Auditarr itself took away since the app last listed it (the archive; a re-download that is still pending)."""
    listed = {os.path.normpath(it["path"]) for it in items if it.get("path")}; answered = set(NOFILE); latest = {}; cand = []; archived = {}
    ours = {os.path.normpath(r[0]): r[1] or 0 for r in conn.execute("SELECT orig_path, ts FROM regrab WHERE status='pending' ORDER BY ts") if r[0]}   # QA r4 M6: only a re-download still waiting for its replacement,
    # and (below) only when it took the file after the app last listed it. A finished or restored one, whatever its age, no longer explains a missing file at that path.
    for dest, e in trash_log().items():   # M5: the archive unmonitors a season and moves its files to the trash - that is not "something removed it"
        if not os.path.normpath(dest).startswith(os.path.join(os.path.normpath(TRASH_DIR), "archive") + os.sep): continue
        try: archived[os.path.normpath(e["orig"])] = datetime.datetime.fromisoformat(e["ts"]).timestamp()
        except ValueError: pass
    for path, seen, owner in conn.execute("SELECT path, seen, owner FROM probe WHERE seen IS NOT NULL AND owner IS NOT NULL"):
        app, _, ids = owner.partition("|"); latest[app] = max(latest.get(app, 0), seen); n_ = os.path.normpath(path)
        if n_ not in listed and max(ours.get(n_, 0), archived.get(n_, 0)) < seen - 1: cand.append((app, path, seen, ids))
    cand = [c for c in cand if c[2] >= latest[c[0]] - 1]   # last listed on an earlier run: gone before last night, not since
    try: carried = [tuple(c) for c in json.loads((conn.execute("SELECT v FROM kv WHERE k='file_gone_ask'").fetchone() or ["[]"])[0]) if os.path.normpath(c[1]) not in listed]   # see 'later' below
    except (ValueError, TypeError, IndexError): carried = []
    cand = list(dict.fromkeys(cand + carried)); later = []; state = file_gone_state(conn); unsure = set()
    # a show with no file left whose episodes collect() did not ask for (not monitored, or the missing check is off): ask now, once per show -
    # for a file that went since the last run, and for one already on the list (its row closes when the app says the file is back)
    for (app, path, seen, ids), key in [(c, None) for c in cand] + [((k.split("|")[0], v[0], v[1], k.split("|")[1]), k) for k, v in state.items()]:
        if app not in answered:
            if key is None and (app, path, seen, ids) in carried: later.append((app, path, seen, ids))
            continue
        if all(int(i) in NOFILE[app] for i in ids.split(",") if i): continue
        sid = next((i for i in NOFILE_ASK.get(app, {}) if (ARR_TITLES.get(app, {}).get(i) or ("", None))[1] and under(os.path.normpath(path), os.path.normpath(ARR_TITLES[app][i][1]))), None)
        if (app, sid) in unsure and key: unsure.add(key)
        if sid is None or (app, sid) in unsure or not apps or app not in apps: continue
        try:
            for e in api(apps[app][0], apps[app][1], f"episode?seriesId={sid}"):
                if not e.get("hasFile"): NOFILE[app][e["id"]] = (sid, e.get("seasonNumber", 0), e.get("episodeNumber"), bool(NOFILE_ASK[app][sid] and e.get("monitored")))
            NOFILE_ASK[app].pop(sid, None)
        except Exception as e_:
            log(f"file gone: {app} did not list the episodes of series {sid} ({e_!r}) - asked again on the next run"); unsure.add((app, sid)); unsure.add(key) if key else later.append((app, path, seen, ids))
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('file_gone_ask', ?)", (json.dumps(later),))   # tonight's stamp moves the app's "last run" on; these are looked at again all the same
    gone = {k: v for k, v in state.items() if int(k.split("|")[1]) in NOFILE.get(k.split("|")[0], {}) or k.split("|")[0] not in answered or k in unsure}   # an app that did not answer keeps its entries
    for app, path, seen, ids in cand:
        for i in ids.split(","):
            if i and int(i) in NOFILE.get(app, {}): gone.setdefault(f"{app}|{i}", [path, seen])
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('file_gone', ?)", (json.dumps(gone),))
    nights = file_gone_nights(conn); night = datetime.datetime.fromtimestamp(started).strftime("%Y-%m-%d")   # L5: fixed per loss, not per run
    # QA r5 L2: a second audit on the same day (a manual one, a staged update) put its new losses on today's folder row although that row was ignored
    # that morning. When it was, a new loss there belongs to this audit instead: its own row. Rows already noted keep their night, ignored or not.
    hidden = {c.lower() for c, pat in load_ignores() if pat is None}; this_run = datetime.datetime.fromtimestamp(started).isoformat(timespec="seconds")
    def night_of(k):
        app_ = k.split("|")[0]; fid_ = file_gone_fid(app_, os.path.dirname(gone[k][0]), night)
        return this_run if hashlib.sha1(f"{app_}|{fid_}|FILE_GONE".encode()).hexdigest()[:16] in hidden else night
    nights = {k: (nights[k] if k in state else night_of(k)) for k in gone if k not in state or k in nights}   # one already on the list without a night (from before the upgrade) stays without
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('file_gone_night', ?)", (json.dumps(nights),))
    stamp = [(started, f"{it['app']}|{','.join(str(i) for i in (it.get('ep_ids') or [])) if it['kind'] == 'series' else it['parent_id']}", it["path"]) for it in items if it.get("path")]
    for n in range(0, len(stamp), 2000): conn.executemany("UPDATE probe SET seen=?, owner=? WHERE path=?", stamp[n:n + 2000]); conn.commit()   # short bursts: a button pressed meanwhile gets through
    conn.commit(); return gone
def file_gone_titles(gone, missing):
    """M5: the titles the 'file gone' rows are about, shaped like MISSING's entries. One that the missing check also lists keeps that entry (same label);
    the others (aired too recently for it, a special, not monitored, the check switched off) are built from the app's own list - and remembered with
    the entry, for a night on which the app does not list that show's episodes."""
    by = {(m["app"], m["id"]): m for m in missing}; out = []
    for k, g in gone.items():
        app, _, i = k.partition("|"); i = int(i); m = by.get((app, i)); nf = NOFILE.get(app, {}).get(i)
        if nf:
            pid, sn, en, mon = nf; title, folder = ARR_TITLES.get(app, {}).get(pid) or ("?", None)
            g[2:] = [pid, title if sn is None else f"{title} S{sn:02d}E{en:02d}" if en is not None else f"{title} (season {sn})", folder, not mon]
        if m is None and len(g) >= 6 and app in NOFILE: m = dict(app=app, id=i, parent_id=g[2], label=g[3], path=g[4], unmonitored=g[5])
        if m: out.append(m)
    return sorted(out, key=lambda m: (m["app"], m["label"]))
def file_gone_rows(gone, missing, nights=None, pids=None):
    """-> ([(app, fid, severity, label, path, detail)], {(app, id)} these rows speak for). FILE_GONE_GROUP or more from one folder are one row about the folder.
    L5: 'from one folder' means lost there on the same night (nights = file_gone_nights). What went on a later night is a loss of its own, with its own row.
    pids, when given, gets {(app, row fid): series/movie id} for file_gone_links."""
    by = {}; nights = nights or {}; rows = []; covered = set(); when = lambda ts: datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    for m in missing:
        g = gone.get(f"{m['app']}|{m['id']}")
        if g and m["app"] not in SKIP_MISSING_APPS: by.setdefault((m["app"], m["parent_id"], os.path.dirname(g[0]), nights.get(f"{m['app']}|{m['id']}")), []).append((m, g)); covered.add((m["app"], m["id"]))
    for (app, pid, folder, night), ms in by.items():
        tail = f"{app.capitalize()}'s History says what removed it (look for 'missing from disk'); a search brings it back"
        own_tail = tail
        for grp_ in ([ms] if len(ms) >= FILE_GONE_GROUP else [[x] for x in ms]):
            tail = own_tail + (f" ({app.capitalize()} does not monitor {'it' if len(grp_) == 1 else 'them'}, so it will not download {'it' if len(grp_) == 1 else 'them'} again on its own)" if all(m.get("unmonitored") for m, _ in grp_) else "")   # M5
            ids = [m["id"] for m, _ in grp_]; queued = all(MISSING_EV.get(app, {}).get("queue", {}).get(i) for i in ids); status = arr_status_line(app, ids)[:300]; seen = max(g[1] for _, g in grp_)
            if pids is not None: pids[(app, -ids[0] if len(grp_) == 1 else file_gone_fid(app, folder, night))] = pid
            if len(grp_) == 1: rows.append((app, -ids[0], "low" if queued else "medium", grp_[0][0]["label"], grp_[0][1][0], f"had a file until {when(seen)}, none now: {grp_[0][1][0]} | {status} - {tail}"))
            else:
                names = [m["label"].split()[-1] for m, _ in grp_]; title = (ARR_TITLES.get(app, {}).get(pid) or [grp_[0][0]["label"].rsplit(" ", 1)[0]])[0]
                rows.append((app, file_gone_fid(app, folder, night), "low" if queued else "medium", f"{title} - {os.path.basename(folder)}", folder,
                             f"{len(grp_)} files gone from this folder since {when(seen)} ({', '.join(names[:8])}{f' and {len(names) - 8} more' if len(names) > 8 else ''}), none now: {folder} | {status} - {tail}"))
    return rows, covered
# ---------- loss guard: what the apps delete themselves ----------
# 2026-12: Sonarr deleted two whole series with their files (576 episodes) in one evening; its recycling bin was off, so they were gone for good,
# and nothing said so the next morning. Two Today notices, read only from the apps' own answers and Auditarr's own state (no other database, no
# new look at the media folders): never a row in the finding table, never a push of their own (the morning message carries them, below high).
LOSS_EVENTS = {"episodeFileDeleted", "movieFileDeleted"}   # history events of a file the app deleted; data.reason says why (Manual, MissingFromDisk, Upgrade, ...)
LOSS_KEEP_DAYS = 14   # how long a noted loss stays in Auditarr's state; Today shows the ones since the last morning, the morning message the ones it has not carried yet
LOSS_OWN_DAYS = 1     # QA r7 L2: Auditarr's own trash moves count from this long before the audit compared with (an archive the app had not caught up with by then)
NOT_COUNTED = {"recycle"}   # QA r7 L6: Today lines that inform and never count in "N need you" (the page's summary and the morning message)
SAY_RECYCLE_TITLE = "{app} keeps no copy of what it deletes"
SAY_RECYCLE_OFF = "Deleting something in {app} removes its files for good. Set a folder under Settings → Media Management → Recycling Bin (Show Advanced), and deleted files wait there first. Auditarr looks again once a day."
SAY_BIN_HIDDEN = "Today no longer says this about {app}. If you set its recycling bin and later clear it again, the line comes back."
SAY_BIN_NOTHING = "There is no recycling-bin line for that app to hide."
SAY_LOSS_TITLE = "{title} ({app}): {n:,} of its {had:,} files gone since the audit on {when}"
SAY_LOSS_UNLISTED = "{title} ({app}) is no longer listed; it had {had:,} files at the audit on {when}"
SAY_LOSS_APP = {"": "{app}: {n:,} files gone or no longer listed since the audit on {when}, across {t:,} titles",
                "other": "{app}: {n:,} more files gone or no longer listed since the audit on {when}, across {t:,} other titles"}
SAY_LOSS_LIBRARY = {"": "{app} no longer lists {n:,} of the {had:,} titles it had at the audit on {when}",
                    "empty": "{app} lists no titles at all; it had {had:,} at the audit on {when}"}
SAY_LOSS_HOW = {"unlisted": "{app} no longer lists this title. Its files are gone only if {app} deleted them when it was removed.",
                "deleted": "{app}'s History shows that {app} deleted {k:,} of these files.",
                "missing": "{app}'s History says {k:,} of these files went missing from disk, so something outside {app} removed them.",
                "": "{app}'s History does not say what removed them."}
SAY_LOSS_EXAMPLES = "Among them: {names}."
SAY_LOSS_SOME_UNLISTED = "{u:,} are no longer listed; their files are gone only if {app} deleted them."
SAY_LOSS_LIBRARY_WHY = {"": "{app} was rebuilt or pointed at another copy, or titles were removed in bulk. Files are gone only if {app} deleted them.",
                        "empty": "A new or restoring copy answers with an empty list. Files are gone only if {app} deleted them. Until {app} lists titles again, Auditarr compares with that audit."}
SAY_LOSS_BIN = {"off": "Its recycling bin is off, so deleted files can only come back from a backup.", "on": "Files {app} deleted wait in its recycling bin for now."}
SAY_LOSS_IF_BIN = {"off": "Its recycling bin is off, so if it did, there is no copy.", "on": "If it did, they wait in its recycling bin for now."}   # for files that are gone only if the app deleted them
def _kv(conn, k, default):
    """A JSON value Auditarr keeps in its kv table, or `default` when it is missing, unreadable or of another kind."""
    try: v = json.loads((conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone() or ["null"])[0])
    except (ValueError, TypeError): return default
    return v if isinstance(v, type(default)) else default
def need_count(needs):
    """How many Today lines need someone: the page's summary and the morning message count the same, informing lines (NOT_COUNTED) left out."""
    return sum(1 for x in needs if x.get("kind") not in NOT_COUNTED)
def recycle_bin_pass(conn, apps, answered, now=None):
    """loss guard: is each connected app's recycling bin set (config/mediamanagement -> recycleBin)? One read-only question per app, at most once a
    day: another audit on the same day reuses that day's answer. -> {app: folder, "" = not set}. An app that could not be asked keeps its last
    answer; one without the setting (another build) and one no longer connected drop out. A 'Got it' (kv recycle_bin_ok) lasts while the answer
    stays "not set": a bin set there, or the app gone, clears it, so a later "not set" is said again. QA r8 N5: gone means missing from Setup on
    audits UNSET_GONE_S apart; missing on one audit only (its key file not readable yet at boot) keeps the 'Got it'."""
    now = now or time.time(); st = _kv(conn, "recycle_bin", {}); day = datetime.date.fromtimestamp(now).isoformat()
    bins = {a: v for a, v in (st.get("apps") if isinstance(st.get("apps"), dict) else {}).items() if a in apps and isinstance(v, str)}
    if st.get("day") == day: return bins
    for app in sorted(set(apps) & set(answered)):
        try: mm = api(apps[app][0], apps[app][1], "config/mediamanagement")
        except (urllib.error.HTTPError, ValueError) as e:
            if isinstance(e, ValueError) or e.code in (404, 405): bins.pop(app, None); log(f"recycling bin: {app} has no such setting - not mentioned"); continue
            log(f"recycling bin: {app} did not say ({e!r}) - its last answer stays, asked again tomorrow"); continue
        except Exception as e: log(f"recycling bin: {app} did not answer ({e!r}) - its last answer stays, asked again tomorrow"); continue
        if isinstance(mm, dict) and "recycleBin" in mm: bins[app] = str(mm.get("recycleBin") or "").strip()
        else: bins.pop(app, None); log(f"recycling bin: {app} has no such setting - not mentioned")
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('recycle_bin', ?)", (json.dumps(dict(day=day, apps=bins)),))
    ok = _kv(conn, "recycle_bin_ok", {}); away = absent_since(conn, "bin_unset_since", set(ok), apps, now)   # QA r8 N5: missing from Setup for one audit keeps it
    still = {a: v for a, v in ok.items() if bins.get(a) == "" or (a not in apps and now - away.get(a, now) < UNSET_GONE_S)}
    if still != ok: conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('recycle_bin_ok', ?)", (json.dumps(still),)); log(f"recycling bin: 'Got it' cleared for {', '.join(sorted(set(ok) - set(still)))} - its setting changed")
    conn.commit()
    off = sorted(a for a, v in bins.items() if not v)
    if off: log(f"recycling bin: not set in {', '.join(off)} - deleting there removes files for good (Today says so" + (", except where someone pressed Got it)" if still else ")"))
    return bins
def recycle_bin_notices(conn):
    """The Today lines for the apps whose recycling bin is not set, from the last daily answer (recycle_bin_pass), less the ones someone hid with
    'Got it' (ui_recycle_ok). Low, and never counted in "N need you" (NOT_COUNTED)."""
    st = _kv(conn, "recycle_bin", {}); bins = st.get("apps") if isinstance(st.get("apps"), dict) else {}; ok = _kv(conn, "recycle_bin_ok", {}); out = []
    for app, v in sorted(bins.items()):
        if not isinstance(v, str) or v.strip() or ok.get(app): continue
        nm = SERVICE_NAMES.get(app, str(app).capitalize()); out.append(dict(kind="recycle", sev="low", check="RECYCLE_BIN", app=app, title=SAY_RECYCLE_TITLE.format(app=nm), why=SAY_RECYCLE_OFF.format(app=nm)))
    return out
def ui_recycle_ok(conn, body, actor):
    """POST /api/recycle_ok {app}: the 'Got it' on a 'No recycling bin' line. Hides that app's line until its answer changes (recycle_bin_pass)."""
    app = str(body.get("app") or "").strip().lower(); st = _kv(conn, "recycle_bin", {}); bins = st.get("apps") if isinstance(st.get("apps"), dict) else {}
    if bins.get(app) != "": return 400, {"error": SAY_BIN_NOTHING}
    guard_write(f"hide the recycling-bin line for {app}")   # a read-only copy changes nothing, this either
    ok = _kv(conn, "recycle_bin_ok", {}); ok[app] = True
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('recycle_bin_ok', ?)", (json.dumps(ok),)); conn.commit()
    nm = SERVICE_NAMES.get(app, app.capitalize())
    record_action(conn, "on", "settings", app, "recycle_bin", f"{nm} recycling bin", f"'Got it' by {actor}: Today stops saying {nm} keeps no copy", "hidden until the setting changes")
    return 200, {"ok": True, "app": app, "note": SAY_BIN_HIDDEN.format(app=nm)}
def _own_moves():
    """Auditarr's own moves of video files to its trash (the archive, a re-download), from its trash log: [(when, library path)]. Sidecars are left out."""
    out = []
    for e in trash_log().values():   # the log file_gone_pass reads on every audit too
        try: t_ = datetime.datetime.fromisoformat(e["ts"]).timestamp()
        except (ValueError, TypeError, KeyError): continue
        o_ = os.path.normpath(e.get("orig") or "")
        if not e.get("main") and os.path.splitext(o_)[1].lower() in VIDEO_EXT: out.append((t_, o_))
    return out
def _and_list(xs):
    xs = [str(x) for x in xs]; return " and ".join(xs) if len(xs) < 3 else ", ".join(xs[:-1]) + " and " + xs[-1]
def _below(paths):
    """{folder: the paths below it} for every folder above each path, so each title's folder is one look, not a pass over every path (QA r8)."""
    out = {}
    for p_ in paths:
        d_ = os.path.dirname(p_)
        while True:
            out.setdefault(d_, []).append(p_); up_ = os.path.dirname(d_)
            if up_ == d_: break
            d_ = up_
    return out
def _loose_new(conn, paths, since):
    """QA r8 M2, for a title whose earlier audit kept no count of the unknown files in its folder (a count from before r8, or that audit did not
    walk the root folders): of these unknown files, the ones that had no Unknown/Duplicate file row yet at that audit (first seen after `since`)."""
    old = set(); q = ",".join("?" * len(WALK_CODES))
    for i in range(0, len(paths), 400):
        part = paths[i:i + 400]
        old.update(p for (p,) in conn.execute(f"SELECT path FROM finding WHERE app='disk' AND check_code IN ({q}) AND first_seen <= ? AND path IN ({','.join('?' * len(part))})", (*WALK_CODES, since + 1, *part)))
    return [p for p in paths if p not in old]
def night_loss_pass(conn, items, answered, started, bins=None, apps=None, unmanaged=None):
    """loss guard: files gone between two audits, from the apps' own lists. Each audit keeps, for every app that answered in full, per title: its
    name, how many files it had, its folder, how many unknown files the walk found below that folder, and Auditarr's own trash moves from there the
    app had already let go of (kv loss_snapshot: {app: {"ts", "titles": {id: [name, files, folder, loose, done]}}}); the next audit compares.
    QA r7 M1/M2: a title is found again by its folder first (any id: deleted and re-added, renumbered, a rebuilt app), else by its id under the same
    name; QA r8 N4: else, once, by the same folder name in another root folder (under its id, or the one title that has it), else the one title of
    the same name. The name said is always the one from that audit. A title the app no longer lists is never called gone: its files are gone only
    if the app deleted them. Not counted: unknown files new below its folder since that audit (QA r8 M2: the ones that were there already are not
    its files; a count from before r8 is taken from the rows the walk made), and for a title no longer listed, files another app lists in its folder;
    files Auditarr itself moved to its trash from LOSS_OWN_DAYS before that audit (L2) that the app no longer lists and had not let go of by then
    (QA r8 N3: counted once); and upgrades that replaced several files with fewer (History: Upgrade), never below the deletions the History gives
    another reason for (L3).
    What is said, per app: one line per title with more than NIGHT_LOSS_FILES files gone; one line for the app when the titles below that lose more
    together (a movie has one file, M3); and when most titles vanish at once (an empty list, a rebuilt or other app at that address) one line that
    the library changed as a whole instead, never a title under another's name (M2). An empty list keeps the old counts for the next audit.
    An app that did not answer in full keeps its old counts too, so the next good audit compares with the last one that saw the files; an app
    taken out of Setup loses them once it is missing on audits UNSET_GONE_S apart (`apps`, QA r8 N5). The losses go to kv night_loss for Today.
    -> the losses this audit noted."""
    snap = _kv(conn, "loss_snapshot", {}); limit = int(setting("NIGHT_LOSS_FILES")); counts = {}; paths = {}; new = []
    if apps is not None:   # QA r8 N5: missing from Setup on one audit (a key file not readable yet at boot) keeps the counts
        away = absent_since(conn, "loss_unset_since", set(snap), apps, started)
        snap = {a: v for a, v in snap.items() if a in apps or started - away.get(a, started) < UNSET_GONE_S}
    walked = unmanaged is not None; loose = [os.path.normpath(p) for p in (unmanaged or ()) if isinstance(p, str)]; loose_at = _below(loose)
    for it in items:
        if it["app"] in answered:
            c_ = counts.setdefault(it["app"], {}); c_[it["parent_id"]] = c_.get(it["parent_id"], 0) + 1
            if it.get("path"): paths.setdefault(it["app"], set()).add(os.path.normpath(it["path"]))
    moves = _own_moves()
    for app in sorted(answered):
        prev = snap.get(app) if isinstance(snap.get(app), dict) else {}; was = prev.get("titles") if isinstance(prev.get("titles"), dict) else {}
        if not limit or not was: continue
        since = float(prev.get("ts") or 0); listed = ARR_TITLES.get(app, {}); cur = counts.get(app, {}); hist = (MISSING_EV.get(app) or {}).get("deleted") or {}
        now_ = paths.get(app, set())
        at = {}   # folder -> [files the app lists there now, the ids that use it]
        for pid_, (_, f_) in listed.items():
            if f_: e_ = at.setdefault(os.path.normpath(f_), [0, []]); e_[0] += cur.get(pid_, 0); e_[1].append(pid_)
        there = {}   # QA r8 N4: folder -> files another app lists there now (a show moved from Sonarr to Sportarr in its folder)
        for a2 in answered:
            if a2 == app: continue
            for pid2, (_, f2) in ARR_TITLES.get(a2, {}).items():
                if f2: k2 = os.path.normpath(f2); there[k2] = there.get(k2, 0) + counts.get(a2, {}).get(pid2, 0)
        recs = []; taken = set()
        for pid, rec in was.items():
            try: name, had, folder, pid_ = str(rec[0]), int(rec[1]), rec[2], int(pid)
            except (TypeError, ValueError, IndexError, KeyError): continue
            nf = os.path.normpath(folder) if isinstance(folder, str) and folder else ""
            if nf in at: hit = at[nf]
            elif pid_ in listed and (listed[pid_][0] == name or not nf): hit = [cur.get(pid_, 0), [pid_]]
            else: hit = None
            if hit: taken.update(hit[1])
            recs.append([pid_, name, had, nf, rec, hit])
        by_dir = {}; by_name = {}   # QA r8 N4: folder name and title -> the listed ids, for the titles not found above
        for i, (t_, f_) in listed.items():
            if f_: by_dir.setdefault(os.path.basename(os.path.normpath(f_)).casefold(), []).append(i)
            by_name.setdefault(str(t_).casefold(), []).append(i)
        for r_ in recs:   # QA r8 N4: moved to another root folder (its title changed too), or added again there under a new id: found by its folder name, else its name
            if r_[5] is not None: continue
            pid_, name, nf = r_[0], r_[1], r_[3]
            same_dir = [i for i in by_dir.get(os.path.basename(nf).casefold(), ()) if i not in taken] if nf else []
            same_name = [i for i in by_name.get(name.casefold(), ()) if i not in taken] if name not in ("", "?") else []
            pick = [pid_] if pid_ in same_dir else same_dir if len(same_dir) == 1 else same_name if not same_dir and len(same_name) == 1 else []
            if pick: r_[5] = [cur.get(pick[0], 0), pick]; taken.add(pick[0])
        losses = []; old = unmatched = 0
        for pid_, name, had, nf, rec, hit in recs:
            old += 1; left, ids = hit if hit else (0, None)
            if ids is None: unmatched += 1
            if had - left <= 0: continue
            done = {x for x in rec[4] if isinstance(x, str)} if len(rec) > 4 and isinstance(rec[4], list) else None   # QA r8 N3: own moves the app had already let go of at that audit
            mine = {o_ for t_, o_ in moves if nf and t_ >= since - LOSS_OWN_DAYS * 86400 and under(o_, nf) and o_ not in now_}   # ...and never one it still lists
            ours = len(mine - done) if done is not None else len(mine)
            then = rec[3] if len(rec) > 3 and type(rec[3]) is int else None   # QA r8 M2: the unknown files below its folder at that audit
            if not walked or not nf: kept = 0
            elif then is not None: kept = max(0, len(loose_at.get(nf, ())) - then)
            else: kept = len(_loose_new(conn, loose_at.get(nf, []), since))   # no count kept then: only the unknown files the walk had not found by then
            if ids is None: kept += there.get(nf, 0)
            lost = had - left - ours - kept
            dels = [r_ for i_ in ids or () for t_, r_ in hist.get(i_, []) if t_ >= since - 60]
            upg = dels.count("Upgrade"); from_disk = dels.count("MissingFromDisk"); by_app = len(dels) - upg - from_disk
            lost = max(lost - upg, min(lost, by_app + from_disk))
            if lost <= 0: continue
            how, k = ("unlisted", 0) if ids is None else ("deleted", by_app) if by_app else ("missing", from_disk) if from_disk else ("", 0)
            losses.append(dict(id=pid_, title=name, files=lost, had=had, left=left, how=how, k=k))
        total = sum(x["files"] for x in losses)
        if total <= limit: continue
        base = dict(ts=started, app=app, since=since, bin="" if not bins or app not in bins else "on" if bins[app] else "off"); when = datetime.datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M")
        if not listed or (unmatched >= 3 and 2 * unmatched > old):
            new.append(dict(base, kind="library", files=total, titles=unmatched, of=old, empty=not listed))
            log(f"night loss: {app} no longer lists {unmatched} of the {old} titles it had at the audit on {when} - Today says the library changed as a whole, not title by title"); continue
        big = [x for x in losses if x["files"] > limit]; rest = sorted((x for x in losses if x["files"] <= limit), key=lambda x: (-x["files"], x["title"]))
        for x in big:
            new.append(dict(base, kind="title", **x))
            log(f"night loss: {x['title']} ({app}) has {x['files']} file(s) fewer than at the audit on {when} ({'no longer listed' if x['how'] == 'unlisted' else x['how'] or 'the history does not say why'}) - Today says so")
        n_rest = sum(x["files"] for x in rest)
        if n_rest > limit:
            new.append(dict(base, kind="app", files=n_rest, titles=len(rest), other=bool(big), examples=[x["title"] for x in rest[:3]], unlisted=sum(1 for x in rest if x["how"] == "unlisted"),
                            deleted=sum(x["k"] for x in rest if x["how"] == "deleted"), missing=sum(x["k"] for x in rest if x["how"] == "missing")))
            log(f"night loss: {app} has {n_rest} file(s) fewer across {len(rest)} title(s) than at the audit on {when}, none over the limit alone - Today says so for the app")
    gone_at = _below([o_ for t_, o_ in moves if t_ >= started - LOSS_OWN_DAYS * 86400])   # QA r8 N3: the own moves the next audit looks at
    for app in answered:
        titles = ARR_TITLES.get(app, {})
        if not titles and isinstance(snap.get(app), dict) and snap[app].get("titles"): continue   # M2: an empty list keeps the old counts, so the next audit compares with the last list that had titles
        now_ = paths.get(app, set()); out_ = {}
        for pid, n in counts.get(app, {}).items():
            t_ = titles.get(pid) or ("", None); f_ = os.path.normpath(t_[1]) if isinstance(t_[1], str) and t_[1] else ""
            out_[str(pid)] = [t_[0] or "?", n, t_[1], len(loose_at.get(f_, ())) if walked and f_ else None,   # QA r8 M2: unknown files below its folder now (None: not walked)
                              sorted({o_ for o_ in gone_at.get(f_, ()) if o_ not in now_}) if f_ else []]   # QA r8 N3: own moves the app no longer lists: in this count already
        snap[app] = {"ts": started, "titles": out_}
    kept_ = [x for x in _kv(conn, "night_loss", []) if isinstance(x, dict) and isinstance(x.get("ts"), (int, float)) and x["ts"] > started - LOSS_KEEP_DAYS * 86400]
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('night_loss', ?)", (json.dumps(kept_ + new),))
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('loss_snapshot', ?)", (json.dumps(snap),)); conn.commit()
    return new
def night_loss_notices(conn, since):
    """The Today lines for the losses audits noted since `since` (night_loss_pass), the biggest first."""
    out = []
    for x in _kv(conn, "night_loss", []):
        try:
            if not isinstance(x, dict) or not isinstance(x.get("ts"), (int, float)) or x["ts"] < since: continue
            nm = SERVICE_NAMES.get(x.get("app"), str(x.get("app") or "").capitalize()); b_ = x.get("bin"); kind = x.get("kind") or "title"
            when = datetime.datetime.fromtimestamp(float(x.get("since") or 0)).strftime("%Y-%m-%d %H:%M"); if_bin = (" " + SAY_LOSS_IF_BIN[b_].format(app=nm)) if b_ in SAY_LOSS_IF_BIN else ""
            if kind == "library":
                e_ = "empty" if x.get("empty") else ""; title = SAY_LOSS_LIBRARY[e_].format(app=nm, n=int(x["titles"]), had=int(x["of"]), when=when)
                why = SAY_LOSS_LIBRARY_WHY[e_].format(app=nm) + ("" if e_ else if_bin)
            elif kind == "app":
                title = SAY_LOSS_APP["other" if x.get("other") else ""].format(app=nm, n=int(x["files"]), t=int(x["titles"]), when=when)
                why = SAY_LOSS_EXAMPLES.format(names=_and_list(x.get("examples") or [])[:300]) + " "
                if int(x.get("unlisted") or 0): why += SAY_LOSS_SOME_UNLISTED.format(u=int(x["unlisted"]), app=nm) + if_bin
                else:
                    how = "deleted" if int(x.get("deleted") or 0) else "missing" if int(x.get("missing") or 0) else ""
                    why += SAY_LOSS_HOW[how].format(app=nm, k=int(x.get(how) or 0) if how else 0) + ("" if how == "missing" or b_ not in SAY_LOSS_BIN else " " + SAY_LOSS_BIN[b_].format(app=nm))
            else:
                how = {"removed": "unlisted"}.get(x.get("how"), x.get("how")); how = how if how in SAY_LOSS_HOW else ""
                title = (SAY_LOSS_UNLISTED if how == "unlisted" else SAY_LOSS_TITLE).format(title=x.get("title") or "?", app=nm, n=int(x["files"]), had=int(x["had"]), when=when)
                why = SAY_LOSS_HOW[how].format(app=nm, k=int(x.get("k") or 0)) + (if_bin if how == "unlisted" else "" if how == "missing" or b_ not in SAY_LOSS_BIN else " " + SAY_LOSS_BIN[b_].format(app=nm))
            out.append(dict(kind="loss", sev="medium", check="NIGHT_LOSS", title=title, why=why, files=int(x["files"])))
        except (TypeError, ValueError, KeyError, OverflowError, OSError, AttributeError): continue   # a damaged entry is skipped, never the Today page
    return sorted(out, key=lambda n: (-n["files"], n["title"]))
def file_gone_links(apps, pids):
    """Each 'file gone' row's link to its title's page in the arr (a folder row: its show's page), keyed (app, row fid) the way the links table is.
    Without it the row had no arr link: the self-test check 'findings carry library + links' failed on the first night one appeared (2026-12-22)."""
    rows = []
    for (app, fid), pid in pids.items():
        base = (ARR_LINK.get(app) or apps.get(app, ("",))[0] or "").rstrip("/"); kind, slug = ARR_SLUGS.get(app, {}).get(pid, (None, None))
        if base and slug: rows.append((app, fid, None, f"{base}/{kind}/{slug}"))
    return rows
def external_subs(path):
    d, base = os.path.split(path); stem = os.path.splitext(base)[0].lower(); out = set()
    try: names = os.listdir(d)
    except OSError: return out
    for n in names:
        ln = n.lower(); ext = os.path.splitext(ln)[1]
        if ext in SUB_EXT and ln.startswith(stem):
            rest = ln[len(stem):-len(ext)].strip(".").split("."); tags = [t for t in rest if t not in ("hi", "sdh", "forced", "cc", "default")]
            out.add(canon(tags[0]) if tags and len(tags[0]) in (2, 3) else "und")
    return out

TEXT_SUB_CODECS = {"subrip", "ass", "ssa", "webvtt", "mov_text", "text"}
EN_WORDS = {"the", "you", "and", "that", "what", "this", "with", "have", "just", "your", "they", "about", "don't", "it's", "i'm", "we're", "going", "right", "know", "there", "think"}
def sniff_sub(path, stream_index, seconds=300):
    """Sample a text subtitle stream and guess (language, cues_per_min). Language from script + English stop-word density."""
    o = subprocess.run(["ffmpeg", "-v", "error", "-t", str(seconds), "-i", path, "-map", f"0:{stream_index}", "-f", "srt", "-"], capture_output=True, text=True, timeout=240).stdout
    cues = [b for b in o.split("\n\n") if "-->" in b]
    text = " ".join(re.sub(r"<[^>]*>|\{[^}]*\}|\\N", " ", "\n".join(b.split("\n")[2:])) for b in cues)
    letters = sum(ch.isalpha() for ch in text) or 1; words = re.findall(r"[A-Za-z']+", text.lower())
    kana = len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", text)); cyr = len(re.findall(r"[\u0400-\u04ff]", text))
    ascii_ratio = sum(ch.isascii() and ch.isalpha() for ch in text) / letters; en = sum(1 for w in words if w in EN_WORDS) / (len(words) or 1)
    if len(cues) < 5: lang = None
    elif kana / letters > 0.2: lang = "jpn"
    elif cyr / letters > 0.3: lang = "rus"
    elif ascii_ratio > 0.9 and en > 0.06: lang = "eng"
    else: lang = None
    return lang, len(cues) / (seconds / 60)
SIGNS_TITLE = re.compile(r"sign|song|forced", re.I)
FULL_SUB_TITLE = re.compile(r"\b(?:sdh|cc|full|dialog(?:ue)?)\b", re.I)
def sub_lines_per_min(st):
    """Lines a minute of one subtitle track, from the statistics mkvmerge writes into the file (NUMBER_OF_FRAMES over DURATION); None when the
    file does not say or the track is under 5 minutes long."""
    t = st.get("tags") or {}
    try:
        n = int(str(t.get("NUMBER_OF_FRAMES") or t.get("NUMBER_OF_FRAMES-eng")).strip())
        h, m, sec = str(t.get("DURATION") or t.get("DURATION-eng")).split(":"); mins = (int(h) * 3600 + int(m) * 60 + float(sec)) / 60
    except (TypeError, ValueError, AttributeError): return None
    return n / mins if mins >= 5 else None
def is_signs(st):
    """Forced / signs & songs tracks are not dialogue subtitles. The track's name decides first: 'Signs & Songs' or 'Forced' is signs, whatever
    the flags say. A forced flag on its own is not enough: release groups set it on whole dialogue tracks (2026-12-16: an 'English (SDH)' track
    with 1,059 lines, flagged forced, made nine episodes look subtitle-less). So a flagged track named as a full one (SDH, CC, Full) or with as many
    lines as dialogue (4 or more a minute, the same line tag_subs draws between sparse and dialogue) counts as dialogue."""
    title = (st.get("tags") or {}).get("title") or ""
    if SIGNS_TITLE.search(title): return True
    if not (st.get("disposition") or {}).get("forced"): return False
    if FULL_SUB_TITLE.search(title): return False
    pm = sub_lines_per_min(st)
    return not (pm is not None and pm >= 4 and st.get("codec_name") in TEXT_SUB_CODECS)
# ---------- files shared with a download (hard links) ----------
SHARED_NOTE = "skipped: shared with a download that is still seeding (hard link) - Plex picks the track instead"
SHARED_REFUSAL = ("This file is also the copy your download client is still sharing, so changing it here would change that download too. "
                  "Nothing was changed. Once the download is removed from your download client, this works again.")
def shared_with_download(path):
    """True when the file has a second name on disk (a hard link). Sonarr and Radarr import torrents that way, so the library file IS the file the
    download client is seeding. An in-place edit (mkvpropedit) changes the torrent's data: the client finds a bad piece, downloads it again, the file's
    time changes and the night edits it once more (one file was edited 35 nights in a row). Fixes that build a new file and swap it in are safe.
    A file that cannot be looked at counts as shared: an in-place edit is never worth that risk. Checked again every time, so a file whose
    download has been removed (one name left) is handled again."""
    try: return os.stat(path).st_nlink > 1
    except OSError: return True
def tag_subs(path, streams=None):
    """Tag every untagged text subtitle track in an mkv with the language sniffed from its text. Returns (changes, note)."""
    if not path.lower().endswith(".mkv"): return [], "not an mkv"
    if shared_with_download(path): return [], SHARED_NOTE
    ok, pr = ffprobe(path)
    if not ok: return [], f"ffprobe failed: {pr}"
    subs = [st for st in pr.get("streams", []) if st.get("codec_type") == "subtitle"]; cmd = ["mkvpropedit", path]; changes = []
    for n_sub, st in enumerate(subs, 1):
        if canon((st.get("tags") or {}).get("language", "und") or "und") not in ("und", "") or st.get("codec_name") not in TEXT_SUB_CODECS: continue
        lang, per_min = sniff_sub(path, st["index"])
        if not lang: changes.append(f"s{n_sub}: language unclear, left alone"); continue
        cmd += ["--edit", f"track:s{n_sub}", "--set", f"language={lang}"]; what = f"s{n_sub}={lang}"
        if per_min < 4 and not is_signs(st): cmd += ["--set", "flag-forced=1"]; what += " (sparse -> forced/signs)"
        changes.append(what)
    if len(cmd) == 2: return [], "; ".join(changes) or "no untagged text subtitle tracks"
    if shared_with_download(path): return [], SHARED_NOTE   # again right before the edit: the sniffing above takes a while
    guard_write(f"{cmd[0]} on a media file"); tok = lock_take(path, "labelling the subtitles")
    try: p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    finally: lock_drop(tok)
    if p.returncode not in (0, 1): return [], f"mkvpropedit failed: {(p.stderr or p.stdout)[-200:]}"
    return [c for c in changes if "=" in c], "; ".join(changes)
REALDUR_CACHE = {}   # path -> (mtime, dur), loaded per run from the realdur table
REALDUR_BUDGET = {"left": 0}   # new end-of-stream probes allowed this run (each costs ~10 s on shfs)
REALDUR_MAX = int(E("REALDUR_MAX", "40"))
# ---------- F32: subtitles painted into the picture ----------
HARDSUB_CACHE = {}; HARDSUB_BUDGET = {"left": 0}
def frame_band(path, t, w=320):
    """The middle 70 % of the lower 28 % of the picture at time t, small and grayscale (raw bytes, width, height). Corner logos fall outside it."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", path, "-frames:v", "1", "-vf", f"crop=iw*0.7:ih*0.28:iw*0.15:ih*0.72,scale={w}:-2,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=60).stdout
    return out, w, (len(out) // w if w else 0)
def text_score(buf, w, h):
    """How much the band looks like subtitle lettering: bright pixels with a dark pixel right beside them (outlined type), dense over a run of rows. -> (density, (top, bottom))"""
    if not h: return 0.0, (0, 0)
    rows = []
    for y in range(h):
        r = buf[y * w:(y + 1) * w]; hits = 0
        for x in range(1, w - 1):
            if r[x] > 190 and (r[x - 1] < 80 or r[x + 1] < 80): hits += 1
        rows.append(hits)
    best = 0.0; where = (0, 0)
    for y0 in range(h):
        acc = 0
        for y1 in range(y0, min(h, y0 + max(6, int(h * 0.5)))):
            acc += rows[y1]
            if y1 - y0 >= 4:
                d = acc / ((y1 - y0 + 1) * w)
                if d > best: best, where = d, (y0, y1)
    return best, where
def hardsub_verdict(path, dur, mtime=None, threshold=0.03, frames=8):
    """Eight frames between 12 % and 88 % of the file: lettering in at least three of them, in about the same rows, means burned-in subtitles.
    -> ('burned' | 'clean' | 'unknown', best score, time of the strongest frame). Cached per file + mtime; budgeted per night."""
    key = os.path.normpath(path); mt = mtime or (os.path.getmtime(path) if os.path.exists(path) else 0)
    hit = HARDSUB_CACHE.get(key)
    if hit and abs(hit[0] - mt) < 1: return hit[1], hit[2], hit[3]
    if HARDSUB_BUDGET["left"] <= 0 or not dur or dur < 20: return "unknown", 0.0, 0.0
    HARDSUB_BUDGET["left"] -= 1; scores = []
    try:
        for i in range(frames):
            t = dur * (0.12 + 0.76 * i / (frames - 1)); b, w, h = frame_band(path, t); sc, where = text_score(b, w, h); scores.append((sc, t, where))
    except Exception as e: log("hardsub:", repr(e)); return "unknown", 0.0, 0.0
    pos = [x for x in scores if x[0] >= threshold]
    same_band = len(pos) >= 3 and (max(p[2][0] for p in pos) - min(p[2][0] for p in pos)) <= 12
    verdict = "burned" if same_band else "clean"; best = max(scores, key=lambda x: x[0])
    HARDSUB_CACHE[key] = (mt, verdict, best[0], best[1]); return verdict, best[0], best[1]
def load_hardsub(conn):
    HARDSUB_CACHE.clear(); HARDSUB_CACHE.update({r[0]: (r[1], r[2], r[3], r[4]) for r in conn.execute("SELECT path, mtime, verdict, score, best_t FROM hardsub")}); HARDSUB_BUDGET["left"] = int(setting("HARDSUB_MAX")) if setting("HARDSUB_CHECK") == "on" else 0
def flush_hardsub(conn):
    conn.executemany("INSERT OR REPLACE INTO hardsub VALUES(?,?,?,?,?,?)", [(p_, v[0], v[1], v[2], v[3], time.time()) for p_, v in HARDSUB_CACHE.items()]); conn.commit()
def real_duration(path, mtime=None, conn=None):
    """Where the streams actually end (last audio/video packet pts), independent of the container's duration field. Seeks to the end; cached per file+mtime."""
    try: mt = mtime if mtime is not None else os.stat(path).st_mtime
    except OSError: mt = 0
    c = REALDUR_CACHE.get(path)
    if c and abs(c[0] - mt) < 1 and c[1]: return c[1]
    if RUN_LOCK.locked():                                  # inside the nightly run: respect the per-run budget (each probe ~10 s)
        if REALDUR_BUDGET["left"] <= 0: return None
        REALDUR_BUDGET["left"] -= 1
    best = 0.0
    for sel in ("a:0", "v:0"):
        try:
            o = run_capped(["ffprobe", "-v", "error", "-select_streams", sel, "-show_entries", "packet=pts_time", "-of", "csv=p=0", "-read_intervals", "99999", path], 120, text=True).stdout.strip().splitlines()
            if o: best = max(best, float(o[-1]))
        except Exception: pass
    REALDUR_CACHE[path] = (mt, best or None)
    if conn is not None:
        try: conn.execute("INSERT OR REPLACE INTO realdur VALUES(?,?,?,?)", (path, mt, best or None, time.time()))
        except Exception: pass
    return best or None
# ---------- checks ----------
def intro_boundary(path, off, window=0.35):
    """Is there a cut to/from black in the picture at ~`off` seconds? If the audio delay equals the length of the opening
    ident/logo segment, the source's audio track simply starts after it and the delay is intentional (seen on HBO Max via AMZN:
    FLUX and Kitsune both carry 4.107 s on The Pitt, video black boundary at 4.004 s). Returns the boundary time or None."""
    try:
        o = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-t", str(off + 3), "-i", path, "-map", "0:v:0", "-vf", "blackdetect=d=0.2:pix_th=0.10", "-f", "null", "-"], capture_output=True, text=True, timeout=120)
        for m in re.finditer(r"black_start:([\d.]+) black_end:([\d.]+)", o.stderr):
            for b in (float(m.group(1)), float(m.group(2))):
                if abs(b - off) <= window: return b
    except Exception as e: log("intro_boundary:", repr(e))
    return None
def quality_floor(res): return {2160: (3000, 2000), 1080: (1800, 1000), 720: (1200, 690)}.get(res)
def norm_tokens(s): return {t for t in re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split() if len(t) > 2 and t not in ("the", "and", "episode", "part")}
def season_runtime_profile(items):
    """(app,parent,season) -> share of files whose ffprobe duration is < 0.6 of expected. High share = TVDB runtime is wrong for that season."""
    import collections; per = collections.defaultdict(list)
    for it in items:
        if it["kind"] != "series" or not it.get("expected_lo"): continue
        pr = it.get("probe") or {}
        try: dur = float((pr.get("format") or {}).get("duration") or 0)
        except (TypeError, ValueError): dur = 0
        if dur: per[(it["app"], it["parent_id"], it.get("season"))].append(dur < it["expected_lo"] * 0.6)
    return {k: (sum(v) / len(v), len(v)) for k, v in per.items()}
def series_has_files(s):
    """Whether to ask for a series' files. Sportarr's summary can say 0 files while it holds them (seen 2026-11-12 on a 145 GB series),
    and skipping the file list then turns every file of that series into an 'unknown file', so any size on disk counts too."""
    st = s.get("statistics") or {}
    return bool(st.get("episodeFileCount") or st.get("sizeOnDisk"))

def eps_for_file(f, eps_by_file, all_eps):
    """The episodes a file holds. Sonarr links each episode to one file; Sportarr splits an event into part files (pt1, pt2, pt3)
    and links the event to the first part only, so the other parts are matched by the season and episode number on the file record."""
    eps = eps_by_file.get(f["id"]) or []
    if not eps and f.get("episodeNumber") is not None:
        eps = [e for e in all_eps if e.get("seasonNumber") == f.get("seasonNumber") and e.get("episodeNumber") == f.get("episodeNumber")]
    return eps

def file_label(title, eps):
    """A file's row title. Sonarr and Sportarr: 'Show S01E02'. A Whisparr scene has a year for its season and no episode number, so it is named
    like a missing scene, 'Site - Scene title (2024-03-01)': 'S2024E00' gave every scene of a year the same title."""
    if not eps: return title
    if all(e.get("episodeNumber") is not None for e in eps): return title + " " + "/".join(f"S{e.get('seasonNumber') or 0:02d}E{e.get('episodeNumber') or 0:02d}" for e in eps)
    return f"{title} - " + " / ".join(f"{e.get('title') or '?'} ({str(e.get('releaseDate') or e.get('airDateUtc') or '?')[:10]})" for e in eps)

def series_language_profile(items):
    """(app,parent_id) -> (dominant audio-language set, share of files having it). Uses ffprobe tags, falls back to arr."""
    import collections; per = collections.defaultdict(list)
    for it in items:
        if it["kind"] != "series": continue
        pr = it.get("probe") or {}; a = [s for s in pr.get("streams", []) if s.get("codec_type") == "audio"] if it.get("probe_ok") else []
        langs = canon_set((s.get("tags") or {}).get("language", "und") or "und" for s in a) if a else canon_set((it["mi"].get("audioLanguages") or "").split("/"))
        per[(it["app"], it["parent_id"])].append(frozenset(langs - {"und"}))
        per[(it["app"], it["parent_id"], it.get("season"))].append(frozenset(langs - {"und"}))
    out = {}
    for k, sets in per.items():
        c = collections.Counter(sets); top, n = c.most_common(1)[0]; out[k] = (set(top), n / len(sets), len(sets))
    return out
def check(it, bz_eps, bz_movs, profile=None, rt_profile=None):
    out = []; F = lambda code, sev, detail: out.append((code, sev, detail))
    app, mi, q, intent = it["app"], it["mi"], it["quality"], it["intent"]
    it["needs_rescan"] = False
    if intent["ignore"]: return out
    if it.get("missing"): F("MISSING_FILE", "high", "path not found on disk (arr still lists it)"); it["needs_rescan"] = True; return out
    if it.get("disk_size") == 0: F("ZERO_SIZE", "critical", "0-byte file"); return out
    pr = it.get("probe"); ok = it.get("probe_ok")
    if pr is not None and not ok: F("CORRUPT_HEADER", "high", f"ffprobe: {pr.get('error','?')} (Healarr should pick this up)"); return out
    streams = (pr or {}).get("streams", []) if ok else []; fmt = (pr or {}).get("format", {}) if ok else {}
    v = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    a = [s for s in streams if s.get("codec_type") == "audio"]; sub_embedded = [s for s in streams if s.get("codec_type") == "subtitle"]
    if ok:
        if not v: F("NO_VIDEO", "critical", "no video stream")
        if not a: F("NO_AUDIO", "critical", "no audio stream")
    elif mi and (mi.get("audioStreamCount") or 0) == 0: F("NO_AUDIO", "critical", "arr mediaInfo: 0 audio streams")
    audio = canon_set((s.get("tags") or {}).get("language", "und") or "und" for s in a) if (ok and a) else canon_set((mi.get("audioLanguages") or "").split("/"))
    subs = canon_set((s.get("tags") or {}).get("language", "und") or "und" for s in sub_embedded if not is_signs(s)) if ok else canon_set((mi.get("subtitles") or "").split("/"))
    und_text = [s for s in sub_embedded if canon((s.get("tags") or {}).get("language", "und") or "und") in ("und", "") and s.get("codec_name") in TEXT_SUB_CODECS and not is_signs(s)] if ok else []
    it["und_subs"] = len(und_text)
    ext = external_subs(it["path"]) if it.get("path") else set(); subs_all = subs | ext
    if ok and a and (not mi or not mi.get("audioLanguages")) and (audio - {"und"}): it["needs_rescan"] = True   # arr never saw the languages
    if app not in SKIP_LANG_APPS and (a or mi):
        real = audio - {"und"}; acceptable = PREF_AUDIO | ({it["orig"]} if it["orig"] else set()) | ({"jpn"} if it.get("series_type") == "anime" else set())
        if intent["lang"]:
            if real and intent["lang"] not in real:
                sdom, sshare, sn = (profile or {}).get((app, it["parent_id"], it.get("season")), (set(), 0, 0))
                if it["kind"] == "series" and sn >= 3 and sshare >= 0.8 and sdom == real: F("DUB_NOT_WANTED", "low", f"tagged audit-lang-{intent['lang']} but audio={sorted(real)} - {sshare:.0%} of this season's {sn} files are {sorted(real)}: this season is simply in a different language than the tag")
                else: F("DUB_NOT_WANTED", "medium", f"tagged audit-lang-{intent['lang']} but audio={sorted(real)}")
        elif real and not (real & acceptable):
            dom, share, n = (profile or {}).get((app, it["parent_id"]), (set(), 0, 0))
            sdom, sshare, sn = (profile or {}).get((app, it["parent_id"], it.get("season")), (set(), 0, 0))
            if it["kind"] == "series" and ((sn >= 3 and sshare >= 0.8 and sdom == real) or (n >= 3 and share >= 0.8 and dom == real)):
                scope = f"this season's {sn}" if (sn >= 3 and sshare >= 0.8 and sdom == real) else f"this series' {n}"
                F("WRONG_LANGUAGE", "low", f"audio={sorted(real)} original={it['orig'] or '?'} - but {max(sshare, share):.0%} of {scope} files are {sorted(real)}, so probably intended / metadata wrong. Tag the series audit-lang-{sorted(real)[0]} to accept, or fix its language in the arr")
            elif not (real & DUB_LANGS):
                F("WRONG_LANGUAGE", "low", f"audio tagged {sorted(real)} (not a language anyone dubs into) with eng subs={bool(subs_all & PREF_SUBS)} - almost certainly a mis-tag by the release group; re-grabbing fetches the same file. Tag the series audit-ignore or fix the tag with mkvpropedit")
            else:
                F("WRONG_LANGUAGE", "high", f"audio={sorted(real)} original={it['orig'] or '?'} wanted={sorted(acceptable)}" + (f" - rest of series is {sorted(dom)}" if dom else ""))
        is_anime = it.get("series_type") == "anime" or lib_of(it.get("path") or "", app) == "Anime"
        if is_anime and setting("ANIME_ORIGINAL_AUDIO") == "on" and not intent["lang"] and it["orig"] != "eng":
            accept_oa = {"jpn"} | ({it["orig"]} if it["orig"] else set())
            if real and not (real & accept_oa):
                F("DUB_ONLY", "medium", f"anime with audio={sorted(real)} and no {'/'.join(sorted(accept_oa))} track - dubbed-only release; re-grab fetches a Japanese-audio or dual-audio copy (Sonarr's profile already scores 'Dubs Only' -10000)")
        hunting = (it["kind"] == "series" and any(e in bz_eps for e in it["ep_ids"])) or (it["kind"] == "movie" and it["parent_id"] in bz_movs)
        if not intent["nosubs"]:
            has_pref_audio = bool(audio & PREF_AUDIO); has_pref_sub = bool(subs_all & PREF_SUBS) or ("und" in ext)
            burned = ""
            if real and not has_pref_audio and not has_pref_sub or (not real and audio and not subs_all):
                try: hv = hardsub_verdict(it["path"], float(((it.get("probe") or {}).get("format") or {}).get("duration") or 0), it.get("mtime")) if it.get("path") and os.path.exists(it["path"]) else ("unknown", 0, 0)
                except Exception: hv = ("unknown", 0, 0)
                if hv[0] == "burned": burned = f" | subtitles burned into the picture (language unknown; seen at {hv[2]:.0f}s)"
            if real and not has_pref_audio and not has_pref_sub:
                F("NO_SUBS", "low" if burned else ("medium" if hunting else "high"), f"audio={sorted(real)} embedded_subs={sorted(subs)[:6]} external={sorted(ext)}" + burned + (f" | {len(und_text)} untagged text subtitle track(s) inside - 'tag subs' reads the text and labels it (nightly SUBTAG does this too)" if und_text else "") + (" | Bazarr still searching" if hunting else " | not in Bazarr wanted list"))
            elif not real and audio and not subs_all:
                F("UND_AUDIO_NO_SUBS", "low", "audio language untagged, no subtitles anywhere" + (" | Bazarr searching" if hunting else "") + burned)
    dur = None
    try: dur = float(fmt["duration"]) if fmt.get("duration") else None
    except (TypeError, ValueError, KeyError): pass
    mi_rt = hms(mi.get("runTime"))
    if dur is None: dur = mi_rt
    exp = it.get("expected") or 0; exp_lo = it.get("expected_lo") or exp
    _share, _n = (rt_profile or {}).get((app, it["parent_id"], it.get("season")), (0, 0))
    _short_hi = dur and exp_lo and dur < exp_lo * (0.6 if it["kind"] == "series" else 0.72) and exp_lo - dur > 240 and not (it["kind"] == "series" and _n >= 3 and _share >= 0.8)
    _long = dur and exp and dur > exp * 1.4 and dur - exp > 480 and not it.get("edge")
    if dur and exp and app not in SKIP_RUNTIME_APPS and it.get("path") and ok and (_long or _short_hi):
        rd = real_duration(it["path"], it.get("mtime"))
        if rd and abs(rd - dur) > 60 and (abs(rd - exp) <= max(240, 0.4 * exp) or abs(rd - dur) > 0.25 * dur):   # only when the header actually misleads
            F("BAD_DURATION_HEADER", "medium", f"container header says {dur/60:.0f} min but the streams end at {rd/60:.0f} min (expected {exp/60:.0f}) - the header is wrong, Plex shows the wrong length and seeking misbehaves; 'fix header' rewrites it losslessly")
            dur = rd; it["real_dur"] = rd; mi_rt = None   # the arr's runtime comes from the same bad header - no separate RUNTIME_DISAGREE
        elif rd and abs(rd - dur) > 60: dur = rd; mi_rt = None   # small header slop: judge the runtime by where the streams really end
    if dur and exp and app not in SKIP_RUNTIME_APPS:
        if exp > 600 and (dur < 180 or (it.get("disk_size") or it["size"]) < 120e6):
            F("SAMPLE_FILE", "high", f"{(it.get('disk_size') or it['size'])/1e6:.0f} MB, {dur/60:.1f} min where {exp/60:.0f} min expected - sample/stub?")
        elif dur < exp_lo * (0.6 if it["kind"] == "series" else 0.72) and exp_lo - dur > 240:
            share, n = (rt_profile or {}).get((app, it["parent_id"], it.get("season")), (0, 0))
            if it["kind"] == "series" and n >= 3 and share >= 0.8:
                F("RUNTIME_SHORT", "low", f"file {dur/60:.0f} min vs expected {exp_lo/60:.0f} min - but {share:.0%} of this season's {n} files are short the same way, so the metadata runtime is wrong, not the files")
            else:
                F("RUNTIME_SHORT", "high", f"file {dur/60:.0f} min vs expected {exp_lo/60:.0f} min ({it['n_eps'] or 1} ep) - truncated or wrong content?" + (" (rest of season is full length)" if n >= 3 else ""))
        elif dur > exp * 1.4 and dur - exp > 480:
            if it.get("edge"): F("RUNTIME_LONG", "low", f"file {dur/60:.0f} min vs expected {exp/60:.0f} min - season premiere/finale, extended episodes are normal there")
            else: F("RUNTIME_LONG", "medium", f"file {dur/60:.0f} min vs expected {exp/60:.0f} min ({it['n_eps'] or 1} ep) - extended cut / double episode / wrong content?")
    if dur and mi_rt and abs(dur - mi_rt) > max(120, 0.1 * dur):
        F("RUNTIME_DISAGREE", "medium", f"ffprobe {dur/60:.0f} min vs arr mediaInfo {mi_rt/60:.0f} min - file changed since arr scanned it"); it["needs_rescan"] = True
    w = h = 0
    if v: w, h = int(v[0].get("width") or 0), int(v[0].get("height") or 0)
    if not w:
        m = re.match(r"(\d+)x(\d+)", mi.get("resolution") or "")
        if m: w, h = int(m.group(1)), int(m.group(2))
    fl = quality_floor(q.get("resolution"))
    if w and fl and w < fl[0] and h < fl[1]: F("RES_MISLABELED", "medium", f"{w}x{h} but tagged {q.get('name')}")
    if ok and v and a:
        try:
            vs = float(v[0].get("start_time") or 0); off = max(abs(float(s.get("start_time") or 0) - vs) for s in a)
            if off > 1.5:
                b = intro_boundary(it["path"], off) if it.get("path") else None
                if b is not None: F("AUDIO_OFFSET", "low", f"audio delay {off:.2f}s matches the end of the intro segment at {b:.2f}s - intentional: the source's audio starts after the logo, players that honour timestamps are in sync. Do not 'fix sync'; if one player is off, it is that player's transcode path")
                else: F("AUDIO_OFFSET", "low", f"audio track starts {off:.2f}s after/before video with no matching cut in the picture - spot-check sync on a direct-play device; 'fix sync' removes the delay losslessly")
        except (TypeError, ValueError): pass
    # embedded title vs expected title
    ttl = ((fmt.get("tags") or {}).get("title") or "").strip()
    if ok and ttl and len(norm_tokens(ttl)) >= 3 and app not in SKIP_TITLE_APPS:
        want = norm_tokens(it["title"]) | set().union(*[norm_tokens(t) for t in it["ep_titles"]]) if it["ep_titles"] else norm_tokens(it["title"])
        got = norm_tokens(ttl); fname = norm_tokens(os.path.basename(it["path"] or ""))
        if want and not (got & want) and len(got & fname) / len(got) < 0.3:
            F("TITLE_MISMATCH", "low", f"embedded title '{ttl[:60]}' does not match '{it['title']}'" + (f" / {(it['ep_titles'][0] or '')[:40]}" if it["ep_titles"] and it["ep_titles"][0] else ""))
    # the container behind the name (2026-11-12: MP4 releases saved as .mkv failed the default-flags edit every pass)
    if ok and (it.get("path") or "").lower().endswith(".mkv") and not is_matroska(it):
        fmt_ = str(((pr or {}).get("format") or {}).get("format_name") or "mov,mp4")
        F("MP4_IN_MKV", "low", f"container is {'MP4' if fmt_.startswith('mov') else fmt_.split(',')[0]} under a .mkv name - default tracks cannot be set and some players misread it; 'Rewrap the file' puts it in a real Matroska file without re-encoding")
    # #39: the other way round - the name says MP4 or AVI, ffprobe's format_name says something else it knows (never a guess: no format, no finding)
    ext_ = os.path.splitext(it.get("path") or "")[1].lower(); kind_ = container_kind(fmt.get("format_name")) if ok and ext_ in NAME_CONTAINER else None
    if kind_ and kind_ != NAME_CONTAINER[ext_]:
        F("CONTAINER_MISNAMED", "low", f"container is {CONTAINER_LABEL[kind_][0]} under a {ext_} name - some players trust the name and refuse it" + ("; the Matroska repairs (default tracks, time bar, sync) skip it" if kind_ == "matroska" else "")
          + f"; renaming it to {CONTAINER_LABEL[kind_][1]} and a rescan in the app fixes it without re-encoding")
    # player compatibility
    if PLAYER_CHECKS and ok and v:
        v0 = v[0]; codec = (v0.get("codec_name") or "").lower(); pix = v0.get("pix_fmt") or ""
        for sd in v0.get("side_data_list") or []:
            if "DOVI" in (sd.get("side_data_type") or "").replace(" ", "").upper():
                prof = sd.get("dv_profile")
                if prof == 5: F("DV_PROFILE5", "high", "Dolby Vision profile 5 (IPT, no HDR10 base layer) - green/purple on non-DV players, Plex cannot tone-map it")
                elif prof == 7: F("DV_PROFILE7", "low", f"Dolby Vision profile 7 (dual layer, compat id {sd.get('dv_bl_signal_compatibility_id')}) - most players fall back to HDR10")
        if codec == "h264" and "10" in pix: F("HI10P", "medium", f"10-bit H.264 ({pix}) - no hardware decode on any player, Plex software-transcodes")
        if codec == "av1": F("AV1", "low", "AV1 video - PS5 / older Shield / older TVs need a transcode")
        if (v0.get("field_order") or "progressive") not in ("progressive", "unknown", ""): F("INTERLACED", "low", f"interlaced video ({v0.get('field_order')})")
        def lossless(st): return (st.get("codec_name") or "") in ("truehd", "mlp") or ((st.get("codec_name") == "dts") and "MA" in (st.get("profile") or ""))
        if a and all(lossless(s) for s in a):
            F("TRUEHD_ONLY", "low", f"only lossless audio ({', '.join(sorted({(s.get('profile') or s.get('codec_name') or '?') for s in a}))}) - no AC3/EAC3 fallback track, PS5/Shield transcode")
    return apply_device_profiles(out)

TMP_KINDS_RE = re.compile(r"\.(?:remux|fixtag|fixheader|fixsync|subsync)\.tmp(\.[A-Za-z0-9]+)$")   # the new copy a repair writes beside the file before the swap
def tmp_original(path):
    """'Show.fixsync.tmp.mkv' -> 'Show.mkv': the file one of Auditarr's own repairs was making a new copy of; None for any other name.
    A rewrap writes an .mkv from another container, so 'Show.remux.tmp.mkv' belongs to the 'Show.mp4' (or .avi ...) that is there."""
    m = TMP_KINDS_RE.search(path or "")
    if not m: return None
    stem = path[:m.start()]; same = stem + m.group(1)
    if m.group(0).startswith(".remux.") and not os.path.exists(same):
        return next((stem + x for x in sorted(VIDEO_EXT) if os.path.exists(stem + x)), same)
    return same
def orphan_scan(items, roots, leftovers=None, skip=None):
    """Walk the arr root folders for video files no arr manages. A half-made copy of one of Auditarr's own repairs that sits beside its
    original is not a video of the library (#J): it is left out and, when `leftovers` is a list, added to it for clean_leftovers().
    #97: a folder in `skip` (default ORPHAN_SKIP) is never entered, so nothing below it becomes a row and its files are not even listed."""
    known = {os.path.normpath(it["path"]) for it in items if it.get("path")}; known_dirs = {}
    for it in items:   # only files that are really there can be a 'twin' - an arr entry whose file is gone is a stale record, not a duplicate
        if it.get("path") and not it.get("missing"): known_dirs.setdefault(os.path.dirname(os.path.normpath(it["path"])), []).append(os.path.basename(it["path"]).lower())
    skip = set(ORPHAN_SKIP if skip is None else skip)
    out = []; seen_roots = set(); n = 0; n_skip = 0
    for app, rs in roots.items():
        for root in rs:
            root = os.path.normpath(root)
            if root in seen_roots or not os.path.isdir(root): continue
            seen_roots.add(root)
            if any(under(root, s) for s in skip): log(f"orphan scan: {root} is a skipped folder (ORPHAN_SKIP) - not walked"); n_skip += 1; continue
            progress("orphans", f"walking {root}")
            for d, dirs, files in os.walk(root):
                kept = [x for x in dirs if x.lower() not in EXTRAS_DIRS and not x.startswith(".")]
                dirs[:] = [x for x in kept if os.path.join(d, x) not in skip]; n_skip += len(kept) - len(dirs)   # os.walk joins without a trailing slash, the same form ORPHAN_SKIP is kept in
                for f in files:
                    ext = os.path.splitext(f)[1].lower()
                    if ext not in VIDEO_EXT or f.startswith("."): continue
                    full = os.path.normpath(os.path.join(d, f)); n += 1
                    if full in known: continue
                    if tmp_original(full) and os.path.exists(tmp_original(full)):
                        if leftovers is not None: leftovers.append(full)
                        continue
                    lf = f.lower()
                    if "-trailer" in lf or re.search(r"\b(trailer|featurette|deleted scene|behind the scenes)\b", lf): continue
                    try: size = os.path.getsize(full)
                    except OSError: size = 0
                    m = re.search(r"s(\d{1,2})e(\d{1,3})", lf); code = "ORPHAN_FILE"; sev = "medium"
                    if m and any(re.search(rf"s0*{int(m.group(1))}e0*{int(m.group(2))}\b", k) for k in known_dirs.get(d, [])): code, sev = "DUPLICATE_VIDEO", "medium"
                    if "sample" in lf or size < 50e6: sev = "low"
                    if code == "ORPHAN_FILE" and m and any(re.search(rf"s0*{int(m.group(1))}e0*{int(m.group(2))}\b", k) for k in {os.path.basename(it["path"]).lower() for it in items if it.get("path") and it.get("missing") and os.path.dirname(os.path.normpath(it["path"])) == d}):
                        out.append((code, "low", full, f"{size/1e6:.0f} MB - the arr's record for this episode points at a file that is gone (re-grab in progress / import not finished); this is probably the replacement - leave it, the arr will adopt it on rescan")); continue
                    out.append((code, sev, full, f"{size/1e6:.0f} MB in {app} root {root} - not managed by any arr" + (" (same episode as a managed file)" if code == "DUPLICATE_VIDEO" else "")))
    log(f"orphan scan: {n} video files on disk, {len(out)} unmanaged" + (f", {n_skip} skipped folder(s) not walked" if n_skip else "")); return out
WALK_CODES = ("ORPHAN_FILE", "DUPLICATE_VIDEO")   # the rows only the walk of the root folders makes: the ones ORPHAN_SKIP takes away
def known_roots(conn):
    """The arr root folders the last audit was told about (kv arr_roots, app -> [folders]); {} before the first audit."""
    try: raw = json.loads((conn.execute("SELECT v FROM kv WHERE k='arr_roots'").fetchone() or ["{}"])[0])
    except Exception: return {}
    return {a: [os.path.normpath(r) for r in rs if isinstance(r, str) and r] for a, rs in (raw.items() if isinstance(raw, dict) else []) if isinstance(rs, list)}
def remember_roots(conn, apps, roots):
    """Keep the root folders each app answered with this run; an app that did not answer keeps last run's list, one no longer set up is dropped."""
    keep = {a: v for a, v in known_roots(conn).items() if a in apps}; keep.update({a: list(v) for a, v in roots.items()})
    conn.execute("INSERT OR REPLACE INTO kv VALUES('arr_roots',?)", (json.dumps(keep),)); conn.commit()
def skip_notes(folders, roots):
    """{folder: plain sentence} for each skipped folder that does not do what its name suggests: it holds a whole root folder (nothing there is
    checked), or it is outside every root folder (the walk never goes there anyway). Nothing is said before the first audit: no roots known yet."""
    flat = sorted({r for rs in roots.values() for r in rs})
    if not flat: return {}
    out = {}
    for f in folders:
        whole = [r for r in flat if under(r, f)]
        if whole: out[f] = SAY_SKIP_WHOLE_ROOT.format(root=whole[0])
        elif not any(under(f, r) for r in flat): out[f] = SAY_SKIP_OUTSIDE
    return out
def skip_target(path, roots, detail=""):
    """The folder 'Skip this folder' suggests for an unknown file: the top folder just below the root folder that holds it (root /data/media/tv,
    file /data/media/tv/Anime/Show/ep.mkv -> /data/media/tv/Anime). The root named in the row's own detail counts too. None for a file that
    sits straight in a root folder: skipping that would skip the whole root."""
    p = os.path.normpath(path or ""); flat = [r for rs in roots.values() for r in rs]
    m = re.search(r" in \w+ root (/.*?) - not managed", detail or "")
    if m: flat.append(os.path.normpath(m.group(1)))
    hits = sorted({r for r in flat if r != "/" and p.startswith(r + "/")}, key=len, reverse=True)
    if not hits: return None
    rest = p[len(hits[0]) + 1:].split("/")
    return os.path.join(hits[0], rest[0]) if len(rest) > 1 else None
def skip_changed(conn, old, new):
    """ORPHAN_SKIP was changed on the page. Rows below a folder just added close at once (the next audit would close them anyway); rows that
    were closed that way come back at once when the folder is taken off the list again, if their file is still there. -> (closed, back)"""
    try: memo = json.loads((conn.execute("SELECT v FROM kv WHERE k='orphan_skip_closed'").fetchone() or ["{}"])[0])
    except Exception: memo = {}
    memo = memo if isinstance(memo, dict) else {}; now = time.time(); closed = back = 0; q = ",".join("?" * len(WALK_CODES))
    for f in [x for x in new if x not in old]:
        ids = [i for i, p in conn.execute(f"SELECT id, path FROM finding WHERE resolved_at IS NULL AND app='disk' AND check_code IN ({q})", WALK_CODES) if p and under(os.path.normpath(p), f)]
        conn.executemany("UPDATE finding SET resolved_at=? WHERE id=?", [(now, i) for i in ids]); closed += len(ids); memo[f] = now   # the time marks exactly the rows this skip closed
    for f in [x for x in old if x not in new]:
        t = memo.pop(f, None)
        if t is None: continue
        ids = [i for i, p in conn.execute(f"SELECT id, path FROM finding WHERE resolved_at=? AND app='disk' AND check_code IN ({q})", (t, *WALK_CODES))
               if p and under(os.path.normpath(p), f) and not any(under(os.path.normpath(p), s) for s in new) and os.path.exists(p)]
        conn.executemany("UPDATE finding SET resolved_at=NULL WHERE id=?", [(i,) for i in ids]); back += len(ids)
    conn.execute("INSERT OR REPLACE INTO kv VALUES('orphan_skip_closed',?)", (json.dumps(memo),)); conn.commit()
    if closed or back: log(f"skipped folders: {closed} unknown-file row(s) closed, {back} back")
    return closed, back
def orphan_skip_info(conn):
    """What Setup, About, Settings and the page say about ORPHAN_SKIP, so a skip is never invisible: the folders, where the list comes from,
    a plain note for a folder that needs one, and env entries that had to be left out."""
    return dict(scan=ORPHAN_SCAN, folders=list(ORPHAN_SKIP), notes=skip_notes(ORPHAN_SKIP, known_roots(conn)), left_out=parse_skip(setting("ORPHAN_SKIP"))[1],
                source="saved on the page" if "ORPHAN_SKIP" in SETTINGS else "container env" if E("ORPHAN_SKIP") is not None else "default")

def clean_leftovers(conn, paths, now=None):
    """#J: half-made copies a repair left behind when it was stopped half-way (a restart during a remux). Only one that is older than
    LOCK_STALE_H hours, whose original is still in place and that nobody is working on goes to the trash (kept like a duplicate, never
    deleted here). A read-only copy leaves them alone. -> how many moved"""
    if READ_ONLY:
        if paths: log(f"read-only: {len(paths)} half-made cop{'y' if len(paths) == 1 else 'ies'} left where they are")
        return 0
    now = now or time.time(); n = 0
    for p in paths:
        orig = tmp_original(p)
        try: age = now - os.stat(p).st_mtime
        except OSError: continue
        if not orig or not os.path.exists(orig) or age < LOCK_STALE_H * 3600: continue   # still being written, or the original is not there
        mk = _lock_marker(orig)
        with _LOCKS_GUARD: mine = bool(mk and _LOCKS.get(mk))
        if mine or lock_holder(orig) or lock_holder(p): continue   # a repair (here or in Dedupearr) is working on that file right now
        why = f"a half-made copy left behind by a repair that was stopped; {os.path.basename(orig)} itself is still in place"
        try:
            dest, moved = quarantine(conn, p, why, "dedupe"); n += 1
            record_action(conn, "on", "leftover", "disk", p, os.path.basename(p), f"half-made copy, untouched for {age / 3600:.0f} hours", f"moved {len(moved)} file(s) to {dest}")
        except Exception as e: record_action(conn, "on", "leftover", "disk", p, os.path.basename(p), "half-made copy", err_result(e))
    if n: log(f"leftovers: {n} half-made cop{'y' if n == 1 else 'ies'} moved to the trash")
    return n

ARR_GAP = "the arr did not list this file"   # marker in the detail: no bulk Move to trash, Rescan in the arr comes first (#30)
def arr_folder_of(path, folders=None):
    """The (folder, app, title) of the series/movie folder an arr lists that holds `path`, or None."""
    folders = ARR_FOLDERS if folders is None else folders; d = os.path.dirname(os.path.normpath(path))
    while d and d != os.path.dirname(d):
        if d in folders: return (d,) + tuple(folders[d])
        d = os.path.dirname(d)
    return None
def gap_detail(code, sev, full, detail, folders=None):
    """An unknown file inside a folder an arr lists as a series or movie: when the arr answers incompletely (Sportarr, 2026-11-12)
    every file of that series looks unmanaged. Say so, and keep the finding low until a rescan settles it."""
    hit = arr_folder_of(full, folders) if code == "ORPHAN_FILE" else None
    if not hit: return sev, detail
    folder, app, title = hit
    return "low", f"{detail.split(' in ')[0]} inside {app}'s folder for '{title}' ({folder}) but {ARR_GAP} - probably a reading gap: rescan in {app} first"
def is_gap(f): return f.get("check") == "ORPHAN_FILE" and ARR_GAP in (f.get("detail") or "")

# ---------- quarantine ----------
def quarantine(conn, path, why, kind="regrab", sidecars=True):
    """Move a file (and its sidecars) into TRASH_DIR/<kind>/<date>/<relative path>. Same share -> rename, no copy. Returns dest.
    Raises FileBusy when Dedupearr is changing the same file at this moment."""
    guard_write(f"move to trash {path}"); tok = lock_take(path, "moving it to the trash")
    try: return _quarantine(conn, path, why, kind, sidecars)
    finally: lock_drop(tok)
SAY_RESTORE_KEPT = "{names} stayed in the trash because a newer file of that name is in the library now"   # plain sentences of the trash, linted in tests/plain_language.py
SAY_LATER_COPY = "the file from before the first re-download was put back; this later copy stays in the trash until it is purged"
SAY_PURGE_KEPT = "{n} file(s) stay in the trash while a re-download is still waiting: they come back if nothing arrives."
MEDIA_ROOT = "/data"   # a trashed file keeps its path below this root, so its place in the library can be read from its place in the trash
SIDECAR_EXT = SUB_EXT | {".nfo", ".jpg", ".png"}
_TRASH_GUARD = threading.RLock()   # one move into or out of the trash at a time, so two moves can never pick the same free place
def trash_rel(path):
    """The path a file keeps inside the trash: below MEDIA_ROOT, or the whole path for a file outside it (never '..', which would leave the date folder)."""
    rel = os.path.relpath(path, MEDIA_ROOT)
    return path.lstrip(os.sep) if rel == os.pardir or rel.startswith(os.pardir + os.sep) else rel
def is_trash_slot(name): return bool(re.fullmatch(r"\+\d+", name or ""))
def _trash_place(kind, rel_dir, names):
    """#A: the folder one move goes into. TRASH/<kind>/<today>/ for the first move of these names today, then TRASH/<kind>/<today>/+2/, +3/ ...
    A move never lands on a file that is already in the trash: two fixes of one file on one day keep both earlier versions."""
    day = os.path.join(TRASH_DIR, kind, datetime.date.today().isoformat())
    for n in range(1, 10000):
        d = os.path.join(day if n == 1 else os.path.join(day, f"+{n}"), rel_dir)
        if not any(os.path.lexists(os.path.join(d, x)) for x in names): return d
    raise RuntimeError("the trash has no free place left for this file today")
def sidecar_names(names, base):
    """The subtitle, info and picture files among `names` (one folder) that belong to the video `base`: their name continues the video's name,
    unless it continues a longer video name in the same folder (Movie.2020.Extended.en.srt belongs to Movie.2020.Extended.mkv, not Movie.2020.mkv)."""
    stem = os.path.splitext(base)[0]
    longer = [os.path.splitext(n)[0] for n in names if n != base and n.startswith(stem + ".") and os.path.splitext(n)[1].lower() in VIDEO_EXT]
    return sorted(n for n in names if n != base and n.startswith(stem + ".") and os.path.splitext(n)[1].lower() in SIDECAR_EXT and not any(n.startswith(v + ".") for v in longer))
def _trash_log_line(ts, why, src, dst, move, main=None):
    why = re.sub(r"[\t\r\n]+", " ", str(why))
    return f"{ts}\t{why}\t{src}\t->\t{dst}\tmove={move}" + (f"\twith={main}" if main else "") + "\n"
def trash_log():
    """What LOG.txt says about each place in the trash: {dest: {ts, why, orig, move, main}}. The last line about a place wins; a restore
    empties the place. 'move' ties the files of one move together; 'main' is set on a sidecar and names the file it went with.
    Lines written before #A have no move id."""
    out = {}
    try: fh = open(os.path.join(TRASH_DIR, "LOG.txt"), encoding="utf-8", errors="surrogateescape")
    except OSError: return out
    with fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 5 or parts[3] != "->": continue
            if parts[1] == "restore": out.pop(parts[2], None); continue   # '<ts> restore <trash place> -> <library path>'
            extra = dict(x.split("=", 1) for x in parts[5:] if "=" in x)
            out[parts[4]] = dict(ts=parts[0], why=parts[1], orig=parts[2], move=extra.get("move", ""), main=extra.get("with", ""))
    return out
def _quarantine(conn, path, why, kind, sidecars):
    d, base = os.path.split(path)
    names = [base] + (sidecar_names(os.listdir(d), base) if sidecars else [])
    with _TRASH_GUARD:
        place = _trash_place(kind, os.path.dirname(trash_rel(path)), names); os.makedirs(place, exist_ok=True)
        dest = os.path.join(place, base); move = os.urandom(6).hex(); moved = []
        for n in names:   # the file itself first: if it cannot move, nothing has
            src = os.path.join(d, n); dst = os.path.join(place, n)
            try:
                if os.path.lexists(dst): raise FileExistsError(dst)   # never replace anything already in the trash
                try: os.rename(src, dst)
                except OSError as e:
                    if isinstance(e, FileNotFoundError) or os.path.lexists(dst): raise
                    import shutil; shutil.move(src, dst)   # another disk: copy, then remove the original
            except OSError as e:
                if n == base: raise
                log(f"trash: {n} stays where it is ({e!r})"); continue
            moved.append(n)   # H6: the file keeps its own times (a hard link shares them with a seeding torrent); when it was moved is in LOG.txt and the date folder
        ts = datetime.datetime.now().isoformat(timespec='seconds')
        with open(os.path.join(TRASH_DIR, "LOG.txt"), "a", encoding="utf-8", errors="surrogateescape") as f:
            f.write("".join(_trash_log_line(ts, why, os.path.join(d, n), os.path.join(place, n), move, None if n == base else dest) for n in moved))
    return dest, moved
def backup_state(conn, keep=14):
    """Consistent nightly snapshot of state.db (+ ignore.txt) into /config/backups so the appdata backup grabs a clean copy."""
    try:
        d = os.path.join(CONFIG_DIR, "backups"); os.makedirs(d, exist_ok=True); stamp = datetime.date.today().isoformat()
        dst = sqlite3.connect(os.path.join(d, f"state-{stamp}.db")); conn.backup(dst); dst.close()
        if os.path.exists(IGNORE_FILE): import shutil; shutil.copy(IGNORE_FILE, os.path.join(d, f"ignore-{stamp}.txt"))
        for f in sorted(x for x in os.listdir(d) if x.startswith("state-"))[:-keep]:
            os.remove(os.path.join(d, f)); ig = os.path.join(d, f.replace("state-", "ignore-").replace(".db", ".txt"))
            if os.path.exists(ig): os.remove(ig)
        return os.path.join(d, f"state-{stamp}.db")
    except Exception as e: log("backup:", repr(e)); return None
def regrab_keeps(conn):
    """#F: what a re-download that is still waiting needs from the trash: its original and the sidecars moved with it (normalised paths).
    Neither the nightly purge nor 'Delete all now' removes these while it waits, whatever the retention says (the wait may be longer
    than the retention); once the re-download is decided (replacement imported, original put back, given up) the retention applies again."""
    keep = set(); logmap = trash_log()
    for dest, orig in conn.execute("SELECT trash_dest, orig_path FROM regrab WHERE status='pending'").fetchall():
        if not dest: continue
        keep.add(os.path.normpath(dest)); keep.update(os.path.normpath(p) for p, _ in moved_with(dest, orig or "", logmap))
        if not (logmap.get(dest) or {}).get("move"):   # a move from before #A: every sidecar beside it that continues its name (keeping too much is the safe side)
            try: keep.update(os.path.normpath(os.path.join(os.path.dirname(dest), n)) for n in sidecar_names(os.listdir(os.path.dirname(dest)), os.path.basename(dest)))
            except OSError: pass
    return keep
def purge_trash(conn):
    if not os.path.isdir(TRASH_DIR): return 0
    today = datetime.date.today(); n = 0; freed = 0; keep = regrab_keeps(conn); kept = 0
    for d, dirs, files in os.walk(TRASH_DIR, topdown=False):
        parts = os.path.relpath(d, TRASH_DIR).split(os.sep)
        kind, day = (parts[0], parts[1]) if len(parts) > 1 and parts[0] in TRASH_KEEP else ("regrab", parts[0])   # legacy <date>/ dirs = 14 days
        cutoff_day = (today - datetime.timedelta(days=TRASH_KEEP.get(kind, TRASH_DAYS))).isoformat()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or day >= cutoff_day: continue      # purge by quarantine date folder only
        for f in files:
            p = os.path.join(d, f)
            if f == "LOG.txt": continue
            if os.path.normpath(p) in keep: kept += 1; continue   # #F: a re-download still waits for it
            try: guard_write(f"purge {p}")   # #D: a read-only copy deletes nothing (and counts the attempt)
            except ReadOnly: return 0
            try:
                st = os.stat(p)
                if os.path.realpath(p).startswith(os.path.realpath(TRASH_DIR) + os.sep): os.remove(p); n += 1; freed += st.st_size
            except OSError as e: log("purge:", p, e)
        if d != TRASH_DIR and not os.listdir(d):
            try: os.rmdir(d)
            except OSError: pass
    if kept: log(f"purge: kept {kept} file(s) a re-download still waits for")
    if n: record_action(conn, "on", "purge", "trash", TRASH_DIR, f"{n} files", f"past retention (dedupe {TRASH_DAYS_DEDUPE} d, regrab {TRASH_DAYS} d)", f"freed {freed/1e9:.1f} GB" + (f"; kept {kept} file(s) a re-download still waits for" if kept else ""))
    return n
def trash_stats():
    tot = 0; n = 0
    for d, _, files in os.walk(TRASH_DIR) if os.path.isdir(TRASH_DIR) else []:
        for f in files:
            try: tot += os.path.getsize(os.path.join(d, f)); n += 1
            except OSError: pass
    return n, tot

# ---------- actions ----------
def gate(mode_env, name):
    m = (mode_env or "off").lower()
    if m not in ("off", "dryrun", "on"): log(f"{name}: bad mode {m!r}, treating as off"); m = "off"
    return m
def do_rescans(conn, apps, items):
    mode = gate(cfg("ARR_RESCAN", ARR_RESCAN), "ARR_RESCAN")
    if mode == "off": return 0
    now = time.time(); recent = {(r[0], r[1]) for r in conn.execute("SELECT app,parent_id FROM rescan_log WHERE ts>?", (now - RESCAN_COOLDOWN_DAYS * 86400,))}
    targets = {}
    for it in items:
        if it.get("needs_rescan") and (it["app"], it["parent_id"]) not in recent and it["app"] in apps: targets.setdefault((it["app"], it["parent_id"]), it)
    done = 0
    for (app, pid), it in list(targets.items())[:ARR_RESCAN_MAX]:
        base, key, kind = apps[app]; cmd = {"name": "RescanSeries", "seriesId": pid} if kind == "series" else {"name": "RescanMovie", "movieId": pid}
        if mode == "dryrun": record_action(conn, "dryrun", "rescan", app, pid, it["title"], json.dumps(cmd), "would POST /command"); continue
        try:
            r = api(base, key, "command", "POST", cmd, timeout=60); record_action(conn, "on", "rescan", app, pid, it["title"], json.dumps(cmd), f"command id {(r or {}).get('id')} {(r or {}).get('status')}")
            conn.execute("INSERT OR REPLACE INTO rescan_log VALUES(?,?,?)", (app, pid, now)); conn.commit(); done += 1
        except Exception as e: record_action(conn, "on", "rescan", app, pid, it["title"], json.dumps(cmd), err_result(e))
    if len(targets) > ARR_RESCAN_MAX: log(f"rescan: {len(targets) - ARR_RESCAN_MAX} more deferred to next run")
    return done
def twin_still_good(path):
    """#H: the managed copy of a duplicate, checked again right before the duplicate goes to the trash (the list was read at the start of
    the run, which can be hours earlier): still there, not empty, and readable with a picture. -> '' when it is, else why not."""
    try: size = os.path.getsize(path)
    except OSError: return "the managed copy is gone now"
    if size <= 0: return "the managed copy is empty now"
    try: ok, pr = ffprobe(path)
    except Exception: ok, pr = False, {}
    if not ok or not any(s.get("codec_type") == "video" for s in (pr or {}).get("streams", [])): return "the managed copy cannot be read now"
    return ""
def do_dedupe(conn, items, run_started):
    """Quarantine unmanaged duplicate video files that sit next to the arr-managed copy of the same episode."""
    mode = gate(cfg("DEDUPE", DEDUPE), "DEDUPE"); mx = int(cfg("DEDUPE_MAX", DEDUPE_MAX)); min_runs = int(cfg("DEDUPE_MIN_RUNS", DEDUPE_MIN_RUNS))
    if mode == "off": return 0
    managed = {}
    for it in items:
        if it.get("path") and not it.get("missing"): managed.setdefault(os.path.dirname(os.path.normpath(it["path"])), []).append(it)
    rows = conn.execute("SELECT id,path,label,seen_runs,detail FROM finding WHERE resolved_at IS NULL AND check_code='DUPLICATE_VIDEO' ORDER BY first_seen").fetchall()
    done = 0; skipped = 0
    for fid, path, label, seen_runs, detail in rows:
        if done >= mx: break
        if (seen_runs or 1) < min_runs: skipped += 1; continue
        if fix_wait(conn, "dedupe", path or ""): skipped += 1; continue
        m = re.search(r"s(\d{1,2})e(\d{1,3})", os.path.basename(path).lower())
        if not m or not os.path.exists(path): skipped += 1; continue
        twins = [it for it in managed.get(os.path.dirname(os.path.normpath(path)), [])
                 if re.search(rf"s0*{int(m.group(1))}e0*{int(m.group(2))}\b", os.path.basename(it["path"]).lower()) and os.path.normpath(it["path"]) != os.path.normpath(path)]
        twin = next((t for t in twins if t.get("probe_ok") and (t.get("disk_size") or 0) > 0), None)
        if not twin: record_action(conn, mode, "dedupe", "disk", fid, label, "no healthy managed twin found - left alone", "skipped"); skipped += 1; continue
        try: dsize = os.path.getsize(path)
        except OSError: dsize = 0
        plan = f"quarantine {os.path.basename(path)} ({dsize/1e6:.0f} MB); keeping managed {os.path.basename(twin['path'])} ({(twin.get('disk_size') or 0)/1e6:.0f} MB, {twin['app']} {twin['label']})"
        if mode == "dryrun": record_action(conn, "dryrun", "dedupe", "disk", fid, label, plan, "would move to trash"); done += 1; continue
        if lock_holder(path): skipped += 1; continue   # Dedupearr has the file right now: tomorrow night
        bad = twin_still_good(twin["path"])
        if bad: record_action(conn, mode, "dedupe", "disk", fid, label, plan, f"skipped: {bad} - the duplicate stays where it is"); skipped += 1; continue
        try:
            dest, moved = quarantine(conn, path, f"dedupe twin={twin['path']}", "dedupe"); queue_plex(path)
            record_action(conn, "on", "dedupe", "disk", fid, label, plan, f"moved {len(moved)} file(s) to {dest}"); done += 1
            conn.execute("UPDATE finding SET resolved_at=? WHERE id=?", (time.time(), fid)); fix_ok(conn, "dedupe", path)
        except Exception as e: record_action(conn, "on", "dedupe", "disk", fid, label, plan, err_result(e)); fix_failed(conn, "dedupe", path, repr(e))
    if skipped: log(f"dedupe: {skipped} duplicates skipped (not seen {min_runs}+ runs, missing, or no healthy twin)")
    return done
# #40 (lesson of #35: one season failed the same nightly fix every pass, 88 errors a day). One back-off for every nightly fix:
# after a failure the file waits 1 day, then 3, then 7; after the 3rd failure the night gives up on it until the file changes, and Today says so.
BACKOFF_DAYS = (1, 3, 7); GIVE_UP_AFTER = 3
FIX_WORDS = {"fixheader": "fix the time bar", "subtag": "label the subtitles", "fixdefaults": "set the default tracks", "whisper": "make AI subtitles", "dedupe": "move the duplicate to the trash", "verify": "check what the file really is"}
def _mt(path, mtime=None):
    if mtime is not None: return float(mtime)
    try: return os.stat(path).st_mtime
    except OSError: return 0.0
WHISPER_WAITS = "inconclusive - Whisper"   # #150 QA r7 L4: a content check that stopped at Whisper: not the file's fault
AFTER_WHISPER_WAIT = "the last try waited for Whisper; the failed tries before it still count"   # QA r8 N6: the reason kept once that wait is over (internal: never shown, the next failure replaces it)
def fix_wait(conn, kind, path, mtime=None, now=None):
    """None = go ahead; else why this file waits. A changed file (other mtime) starts over."""
    r = conn.execute("SELECT mtime, tries, last, error FROM fixfail WHERE kind=? AND path=?", (kind, path)).fetchone()
    if not r: return None
    if abs((r[0] or 0) - _mt(path, mtime)) >= 1: conn.execute("DELETE FROM fixfail WHERE kind=? AND path=?", (kind, path)); return None
    if str(r[3] or "").startswith(WHISPER_WAITS):   # never a give-up: waits until Whisper is set up, or a day after it did not answer
        m_ = re.search(r" @(\d+)$", r[3]); began = float(m_.group(1)) if m_ else (r[2] or 0)   # when the wait began (rows from before r8: the time of the try)
        if not (bool(whisper_setup()[0]) if "not set up" in r[3] else (now or time.time()) >= began + 86400): return "waiting for Whisper"
        if not r[1]: conn.execute("DELETE FROM fixfail WHERE kind=? AND path=?", (kind, path)); return None
        conn.execute("UPDATE fixfail SET error=? WHERE kind=? AND path=?", (AFTER_WHISPER_WAIT, kind, path))   # QA r8 N6: the earlier failed tries and their
        # back-off go on from where they were (a pressed check can meet Whisper down while the file still waits after its failed tries)
    if r[1] >= GIVE_UP_AFTER: return f"gave up after {r[1]} tries"
    due = r[2] + BACKOFF_DAYS[min(r[1], len(BACKOFF_DAYS)) - 1] * 86400
    return None if (now or time.time()) >= due else f"waiting after {r[1]} failed {'try' if r[1] == 1 else 'tries'}"
def fix_failed(conn, kind, path, error, mtime=None, now=None):
    r = conn.execute("SELECT mtime, tries FROM fixfail WHERE kind=? AND path=?", (kind, path)).fetchone(); m = _mt(path, mtime)
    tries = (r[1] if r and abs((r[0] or 0) - m) < 1 else 0) + 1
    conn.execute("INSERT OR REPLACE INTO fixfail VALUES(?,?,?,?,?,?)", (kind, path, m, tries, now or time.time(), str(error)[-200:])); return tries
def fix_ok(conn, kind, path): conn.execute("DELETE FROM fixfail WHERE kind=? AND path=?", (kind, path))
def whisper_wait(conn, kind, path, why, now=None):
    """QA r7 L4: the file waits for Whisper (see fix_wait). QA r8 N6: its count of failed tries and the time of the last one stay as they were, so
    once Whisper is back the back-off goes on from there; when the wait began rides along at the end of the reason (' @<time>')."""
    now = now or time.time(); r = conn.execute("SELECT mtime, tries, last FROM fixfail WHERE kind=? AND path=?", (kind, path)).fetchone(); m = _mt(path)
    same = bool(r) and abs((r[0] or 0) - m) < 1; tries = min(r[1], GIVE_UP_AFTER - 1) if same else 0
    conn.execute("INSERT OR REPLACE INTO fixfail VALUES(?,?,?,?,?,?)", (kind, path, m, tries, r[2] if same and tries else now, f"{str(why)[:180]} @{now:.0f}"))
def gave_up(conn):
    """Files the night stopped trying: [(kind, path, tries, error)], newest first. Rows for files that are gone are dropped."""
    out = []
    for kind, path, tries, err in conn.execute("SELECT kind, path, tries, error FROM fixfail WHERE tries >= ? ORDER BY last DESC", (GIVE_UP_AFTER,)).fetchall():
        if not os.path.exists(path): conn.execute("DELETE FROM fixfail WHERE kind=? AND path=?", (kind, path)); continue
        out.append((kind, path, tries, err))
    return out
# #49 (lesson of #48: Bazarr's re-time was offered again and again although it never changed the timing). A fix button notes what its own check said
# before the press; the first time that check looks at the fixed file again, its answer is noted too. The same answer on the very file the fix left
# (same size and mtime) retires that button for that file: the row says when it was tried and what to try next. A changed file brings it back.
# Whatever cannot be measured (no detail, a file that cannot be read, a fix that only queued a job) changes nothing: the button stays as before.
# QA r4 L6, Re-time: "the very file" is the subtitle file the row names (its size and mtime), not the video - another subtitle file is another try -
# and "the same answer" allows for two measurements of the same subtitles differing by a tenth. A track built into the video is still the video file.
# QA r5 L3: that is the difference between the two latenesses (under half a second: the same), not two values rounded to half seconds - 3.2 s and
# 3.3 s rounded to 3.0 s and 3.5 s, so a tenth still kept the button about one time in five.
RETIRE_NEXT = {"subsync_fix": "'Find subtitles' gets a different file, or 'Make AI subtitles' makes one from the audio.", "fixsync": "'Download a better copy' gets a different release.",
               "subtag": "'Find subtitles' gets a separate subtitle file, or 'Make AI subtitles' makes one.", "fixheader": "", "remuxmkv": "", "fixtag": "",
               ("fixtag", "UND_AUDIO_NO_SUBS"): "'Detect the language' listens to the audio and labels what it hears."}
def check_said(detail):
    """What a check said, without what may differ between two looks at the same file: the row's verdict/working prefix, sample counts in brackets."""
    d = re.sub(r"^\[[^\]]*\] \|\| ", "", str(detail or "")); d = re.sub(r"\s*\([^)]*\)", "", d); d = re.sub(r";[^|;]*second look", "", d)
    return " ".join(d.split())
def tried_file(kind, f):
    """The file a fix button's try is about: the row's file; for Re-time the subtitle file the row names (L6)."""
    m = re.search(r"src=sidecar:(.+?)(?: \||$)", str(f.get("detail") or "")) if kind == "subsync_fix" else None
    if m: return m.group(1)   # L6: the subtitle file
    return f["path"]
LATENESS_RE = re.compile(r"(\d+(?:\.\d+)?)s (late|early)"); SAME_LATENESS_S = 0.5
def tried_said(kind, detail):
    """check_said for a fix button's before/after. Re-time: the lateness to a tenth of a second, as measured (said_same compares them)."""
    d = check_said(detail)
    return LATENESS_RE.sub(lambda m: f"{float(m.group(1)):.1f}s {m.group(2)}", d) if kind == "subsync_fix" else d
def said_same(kind, a, b):
    """Did a fix button's check say the same twice? The same words; for Re-time each lateness may differ from the other by less than half a second
    (QA r5 L3: 3.1 s, 3.2 s and 3.3 s are the same answer; 3.2 s and 3.7 s are not)."""
    if a is None or b is None or kind != "subsync_fix": return a is not None and a == b
    la, lb = LATENESS_RE.findall(a), LATENESS_RE.findall(b)
    return LATENESS_RE.sub("#", a) == LATENESS_RE.sub("#", b) and all(x[1] == y[1] and round(abs(float(x[0]) - float(y[0])), 3) < SAME_LATENESS_S for x, y in zip(la, lb))
def _size_mtime(path):
    try: st = os.stat(path); return (st.st_size, st.st_mtime)
    except OSError: return None
def fix_tried(conn, kind, f, now=None):
    """A fix button finished on this file: note what its check said before the press, and which file (size, mtime) the fix left behind."""
    if kind not in RETIRE_NEXT or not f or not f.get("path") or not check_said(f.get("detail")): return
    sm = _size_mtime(tried_file(kind, f))
    if sm: conn.execute("INSERT OR REPLACE INTO fixtry VALUES(?,?,?,?,?,?,?,NULL)", (kind, f["path"], f.get("check"), tried_said(kind, f["detail"]), sm[0], sm[1], now or time.time()))
def fix_looked_again(conn, code, path, detail, started):
    """A check wrote its finding. Its first look after a fix, at the very file the fix left, is the 'after'. A changed file drops the note."""
    for kind, size, mt, ts, before in conn.execute("SELECT kind, size, mtime, ts, before FROM fixtry WHERE path=? AND check_code=? AND after IS NULL", (path, code)).fetchall():
        if float(started) <= ts: continue   # this look began before the fix was done: it may have read the old file
        if _size_mtime(tried_file(kind, dict(path=path, detail=detail))) != (size, mt): conn.execute("DELETE FROM fixtry WHERE kind=? AND path=?", (kind, path)); continue
        said = tried_said(kind, detail)   # QA r5 L3: the same answer (said_same) is noted as the very text of 'before', so after=before finds it
        conn.execute("UPDATE fixtry SET after=? WHERE kind=? AND path=?", (before if said_same(kind, before, said) else said, kind, path))
def fix_retired(conn, f):
    """{kind: sentence} for the fix buttons this row no longer offers: tried on this very file, and its check said the same afterwards. Reads only."""
    out = {}
    if not f or not f.get("path"): return out
    for kind, size, mt, ts, after in conn.execute("SELECT kind, size, mtime, ts, after FROM fixtry WHERE path=? AND check_code=? AND after IS NOT NULL AND after=before", (f["path"], f.get("check"))).fetchall():
        if not said_same(kind, after, tried_said(kind, f.get("detail"))) or _size_mtime(tried_file(kind, f)) != (size, mt): continue   # the check says something else now, or the file changed: offer it again
        nxt = RETIRE_NEXT.get((kind, f.get("check"))) or RETIRE_NEXT.get(kind)
        out[kind] = f"Tried on {time.strftime('%Y-%m-%d', time.localtime(ts))}, no change." + (f" Next: {nxt}" if nxt else "")
    return out
# The night's own fixes (no button is pressed) use the same notes: kind "auto:<fix>", and the fix's own reason stands in for the check's answer.
def auto_tried(conn, kind, path, said, now=None):
    """A nightly fix finished on this file: note why it ran and which file (size, mtime) it left behind."""
    sm = _size_mtime(path)
    if sm and said: conn.execute("INSERT OR REPLACE INTO fixtry VALUES(?,?,?,?,?,?,?,NULL)", ("auto:" + kind, path, "(night)", str(said), sm[0], sm[1], now or time.time()))
def auto_no_change(conn, kind, path, said):
    """True when the night already ran this fix on this very file (same size and mtime) and it would run for the same reason again: the fix changed
    nothing, so it is not repeated. A changed file drops the note and is tried again; a different reason is a new try."""
    r = conn.execute("SELECT before, size, mtime FROM fixtry WHERE kind=? AND path=?", ("auto:" + kind, path)).fetchone()
    if not r: return False
    if _size_mtime(path) != (r[1], r[2]): conn.execute("DELETE FROM fixtry WHERE kind=? AND path=?", ("auto:" + kind, path)); return False
    if str(said) != r[0]: return False
    conn.execute("UPDATE fixtry SET after=? WHERE kind=? AND path=?", (str(said), "auto:" + kind, path)); return True
def night_fixheader_picks(conn):
    """The time bars the night repairs now: [(finding id, path)], at most 10. Left out: a file that keeps failing (it waits, so it never blocks the rest)
    and one repaired before whose check said the same on the very same file afterwards (#49; one plain log line says how many)."""
    rows = [r_ for r_ in conn.execute("SELECT id, path FROM finding WHERE resolved_at IS NULL AND check_code='BAD_DURATION_HEADER' ORDER BY first_seen").fetchall() if not fix_wait(conn, "fixheader", r_[1] or "")]
    same = [r_ for r_ in rows if fix_retired(conn, finding_row(conn, r_[0])).get("fixheader")]   # #49 night
    if same: log(f"auto fixheader: {len(same)} file(s) left alone: repaired before on the very same file and the check said the same afterwards (tried again when the file changes)")
    return [r_ for r_ in rows if r_ not in same][:10]
def do_subtag(conn, items, found):
    """Label untagged embedded subtitle tracks so Plex/Bazarr/this audit can see them. Only touches metadata, never the streams.
    Only files whose checks complained about subtitles; each file+mtime is judged once (subtag_seen)."""
    mode = gate(setting("SUBTAG"), "SUBTAG"); mx = int(setting("SUBTAG_MAX"))
    if mode == "off": return 0
    seen = {r[0]: r[1] for r in conn.execute("SELECT path, mtime FROM subtag_seen")}; done = 0; looked = 0
    was_shared = {r[0] for r in conn.execute("SELECT path FROM subtag_seen WHERE result LIKE 'skipped: shared%'")}
    for it in items:
        if done >= mx or looked >= mx * 3: break
        if not it.get("und_subs") or not (it.get("path") or "").lower().endswith(".mkv") or it["intent"]["ignore"]: continue
        if not (found.get((it["app"], it["fid"]), set()) & {"NO_SUBS", "UND_AUDIO_NO_SUBS"}): continue
        if abs((seen.get(it["path"]) or 0) - (it.get("mtime") or 0)) < 1 and not (it["path"] in was_shared and not shared_with_download(it["path"])): continue   # already judged this exact file (one skipped as shared: again once the download lets go of it)
        if fix_wait(conn, "subtag", it["path"], it.get("mtime")) or lock_holder(it["path"]): continue   # Dedupearr has the file right now: tomorrow night
        if shared_with_download(it["path"]):   # the download client is still seeding this very file: labelling it in place would change the torrent's data
            conn.execute("INSERT OR REPLACE INTO subtag_seen VALUES(?,?,?,?)", (it["path"], it.get("mtime"), SHARED_NOTE, time.time())); continue
        looked += 1
        if mode == "dryrun": record_action(conn, "dryrun", "subtag", it["app"], it["fid"], it["label"], f"{it['und_subs']} untagged subtitle track(s)", "would sniff + tag"); done += 1; continue
        try:
            changes, note = tag_subs(it["path"])
            if changes:
                conn.execute("DELETE FROM probe WHERE path=?", (it["path"],)); it["needs_rescan"] = True; queue_plex(it["path"]); done += 1; note_changed(conn, it["path"], "subtag")
                conn.execute("UPDATE finding SET resolved_at=? WHERE resolved_at IS NULL AND app=? AND fid=? AND check_code IN ('NO_SUBS','UND_AUDIO_NO_SUBS')", (time.time(), it["app"], it["fid"]))
            record_action(conn, "on", "subtag", it["app"], it["fid"], it["label"], f"{it['und_subs']} untagged subtitle track(s)", note[:200])
            conn.execute("INSERT OR REPLACE INTO subtag_seen VALUES(?,?,?,?)", (it["path"], os.stat(it["path"]).st_mtime if os.path.exists(it["path"]) else it.get("mtime"), note[:200], time.time())); fix_ok(conn, "subtag", it["path"])
        except Exception as e: record_action(conn, "on", "subtag", it["app"], it["fid"], it["label"], "subtitle tagging", err_result(e)); fix_failed(conn, "subtag", it["path"], repr(e), it.get("mtime"))
    conn.commit(); return done
def do_remediation(conn, apps, items, run_started):
    mode = gate(cfg("REMEDIATE", REMEDIATE), "REMEDIATE"); mx = int(cfg("REMEDIATE_MAX", REMEDIATE_MAX))
    min_runs = int(cfg("REMEDIATE_MIN_RUNS", REMEDIATE_MIN_RUNS)); min_age = float(cfg("REMEDIATE_MIN_AGE_HOURS", REMEDIATE_MIN_AGE_H)); file_age = float(cfg("REMEDIATE_FILE_MIN_AGE_HOURS", REMEDIATE_FILE_MIN_AGE_H))
    if mode == "off": return 0
    if mode == "on" and REMEDIATE_CONFIRM != "I_UNDERSTAND_FILES_WILL_BE_DELETED":
        log("REMEDIATE=on but REMEDIATE_CONFIRM not set - downgrading to dryrun"); mode = "dryrun"
    cands = []
    prior = {(a_, l_) for a_, l_ in conn.execute("SELECT app, label FROM regrab WHERE status='same_defect' OR ts > ?", (run_started - 30 * 86400,))}   # one automatic attempt per item, never after two releases agreed
    for fid, app, afid, code, sev, label, path, first_seen, seen_runs in conn.execute(
            "SELECT id,app,fid,check_code,severity,label,path,first_seen,seen_runs FROM finding WHERE resolved_at IS NULL AND severity IN ('high','critical')"):
        allowed = set(str(cfg("REMEDIATE_CHECKS", ",".join(REMEDIATE_CHECKS))).split(",")) if "REMEDIATE_CHECKS" in OVR else REMEDIATE_CHECKS
        if code not in allowed or app not in REMEDIATE_APPS or app not in apps or (app, label) in prior: continue
        if (run_started - first_seen) < min_age * 3600 or (seen_runs or 1) < min_runs: continue        # must persist across runs
        it = next((x for x in items if x["app"] == app and x["fid"] == afid), None)
        if not it or it["intent"]["noremediate"] or not it["monitored"] or it.get("missing"): continue
        try: added = datetime.datetime.fromisoformat((it.get("date_added") or "").replace("Z", "+00:00")).timestamp()
        except ValueError: added = 0
        if added and (run_started - added) < file_age * 3600: continue                      # brand-new import, let Healarr/arr settle
        cands.append((it, code, label, path))
    acted = 0
    for it, code, label, path in cands[:mx]:
        app = it["app"]; base, key, kind = apps[app]
        rescan = {"name": "RescanSeries", "seriesId": it["parent_id"]} if kind == "series" else {"name": "RescanMovie", "movieId": it["parent_id"]}
        search = {"name": "EpisodeSearch", "episodeIds": it["ep_ids"]} if kind == "series" else {"name": "MoviesSearch", "movieIds": [it["parent_id"]]}
        plan = f"quarantine {os.path.basename(path or '')} -> {app} {rescan['name']} -> {search['name']}"
        if mode == "dryrun": record_action(conn, "dryrun", "regrab", app, it["fid"], label, f"{code}: {plan}", "would do"); continue
        if kind == "series" and not it["ep_ids"]: record_action(conn, "on", "regrab", app, it["fid"], label, plan, "SKIPPED: no episode ids"); continue
        if not path or not os.path.exists(path): record_action(conn, "on", "regrab", app, it["fid"], label, plan, "SKIPPED: file not on disk"); continue
        if lock_holder(path): continue   # Dedupearr has the file right now: tomorrow night
        try:
            dest, moved = quarantine(conn, path, f"regrab {code} {app}:{label}", "regrab"); queue_plex(path)
            record_regrab(conn, app, kind, it["parent_id"], it["fid"], it["ep_ids"], label, path, dest, code, "nightly")
            r1 = api(base, key, "command", "POST", rescan, timeout=60)
            r2 = api(base, key, "command", "POST", search, timeout=60)
            record_action(conn, "on", "regrab", app, it["fid"], label, f"{code}: {plan}", f"moved {len(moved)} file(s) to {dest}; rescan cmd {(r1 or {}).get('id')}, search cmd {(r2 or {}).get('id')}"); acted += 1
        except Exception as e: record_action(conn, "on", "regrab", app, it["fid"], label, f"{code}: {plan}", err_result(e))
    if len(cands) > mx: log(f"remediate: {len(cands) - mx} more candidates deferred (REMEDIATE_MAX={mx})")
    return acted
def paperclip_token():
    if not os.path.exists(PAPERCLIP_TOKEN_FILE): return None
    raw = open(PAPERCLIP_TOKEN_FILE).read().strip()
    try: return list(json.loads(raw)["credentials"].values())[0]["token"]
    except Exception: return raw
def do_paperclip(conn, new, actions_summary, active):
    mode = gate(cfg("PAPERCLIP", PAPERCLIP), "PAPERCLIP")
    if mode == "off" or not PAPERCLIP_COMPANY: return None
    tok = paperclip_token()
    if not tok: log("paperclip: no token file - skipped"); return None
    rows = conn.execute("SELECT id,severity,check_code,label,detail FROM finding WHERE resolved_at IS NULL AND handed_off=0").fetchall()
    notable = [(r[1], r[2], r[3], r[4]) for r in rows if SEV_RANK.get(r[1], 0) >= SEV_RANK.get(PAPERCLIP_MIN_SEV, 2)]
    ids = [r[0] for r in rows if SEV_RANK.get(r[1], 0) >= SEV_RANK.get(PAPERCLIP_MIN_SEV, 2)]
    if not notable: return None
    today = datetime.date.today().isoformat(); row = conn.execute("SELECT v FROM kv WHERE k='paperclip_last'").fetchone()
    if row and row[0] == today: log("paperclip: already filed an issue today - skipped"); return None
    notable.sort(key=lambda n: -SEV_RANK.get(n[0], 0))
    import collections; per_check = collections.Counter(c for _, c, _, _ in notable)
    body = [f"media-audit has **{len(notable)} {PAPERCLIP_MIN_SEV}+ finding(s) not yet handed off** from the nightly library audit ({active} findings active in total, most are low/medium FYI).", "",
            f"Full report: {REPORT_URL}  (JSON: {REPORT_URL.rsplit('/',1)[0]}/latest.json - filter `findings[].check`)", "",
            "| check | new | meaning |", "|---|---|---|"]
    meaning = {"WRONG_LANGUAGE": "audio is not the original language nor English", "NO_SUBS": "non-English audio and no English subs anywhere",
               "RUNTIME_SHORT": "file much shorter than the episode/movie runtime (truncated or wrong content)", "RUNTIME_LONG": "file much longer (double episode / extended / wrong content)",
               "SAMPLE_FILE": "tiny file where a full episode is expected", "MISSING_FILE": "arr lists a file that is not on disk", "ZERO_SIZE": "0-byte file",
               "CORRUPT_HEADER": "ffprobe cannot read it", "NO_AUDIO": "no audio stream", "NO_VIDEO": "no video stream", "DV_PROFILE5": "Dolby Vision p5, no HDR10 fallback"}
    body += [f"| {c} | {n} | {meaning.get(c, '')} |" for c, n in per_check.most_common()]
    body += ["", "Examples (first 25, rest in the report):", "", "| severity | check | title | detail |", "|---|---|---|---|"]
    body += [f"| {s} | {c} | {l} | {d.replace('|','/')[:140]} |" for s, c, l, d in notable[:25]]
    if actions_summary: body += ["", "Actions media-audit already took this run:", ""] + [f"- {a}" for a in actions_summary[:20]]
    body += ["", "**What to do (READ-ONLY):** verify each finding (ffprobe the file, compare with the arr's file info) and comment which are real and which "
             "are false positives, with one line of evidence each. Do NOT delete, mark-failed, re-grab or move any file: media-audit does its own "
             "remediation through a quarantine, and a second actor deleting files causes loops (this happened on 2026-11-10). If something needs a "
             "change you cannot make read-only (profile, tag, metadata language), ask the owner in a comment and mark the issue done."]
    payload = {"title": f"media-audit {today}: {len(notable)} new library finding(s)", "description": "\n".join(body), "status": "todo", "priority": "medium"}
    if PAPERCLIP_AGENT: payload["assigneeAgentId"] = PAPERCLIP_AGENT
    if mode == "dryrun": record_action(conn, "dryrun", "paperclip", "paperclip", PAPERCLIP_COMPANY[:8], payload["title"], f"{len(notable)} findings", "would POST issue"); return None
    try:
        guard_write("POST paperclip issue"); req = urllib.request.Request(f"{PAPERCLIP_URL}/api/companies/{PAPERCLIP_COMPANY}/issues", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r: res = json.load(r)
        ident = res.get("identifier") or res.get("id")
        conn.execute("INSERT OR REPLACE INTO kv VALUES('paperclip_last',?)", (today,))
        conn.executemany("UPDATE finding SET handed_off=1 WHERE id=?", [(i,) for i in ids]); conn.commit()
        record_action(conn, "on", "paperclip", "paperclip", PAPERCLIP_COMPANY[:8], payload["title"], f"{len(notable)} findings", f"issue {ident}"); return ident
    except Exception as e:
        body_err = getattr(e, "read", lambda: b"")()[:200]
        record_action(conn, "on", "paperclip", "paperclip", PAPERCLIP_COMPANY[:8], payload["title"], f"{len(notable)} findings", f"ERROR {e!r} {body_err!r}"); return None

# ---------- ignore list ----------
def load_ignores():
    rules = []
    if os.path.exists(IGNORE_FILE):
        for line in open(IGNORE_FILE):
            line = re.split(r"(?:^|\s+)#", line.strip(), maxsplit=1)[0].strip()      # drop trailing "  # comment"
            if not line: continue
            code, _, pat = line.partition(":"); rules.append((code.strip().upper(), re.compile(pat.strip(), re.I) if pat.strip() else None))
    return rules
def ignored(rules, code, label, fid_hash):
    for c, pat in rules:
        if c.lower() == fid_hash: return True
        if c in (code, "*") and (pat is None or pat.search(label)): return True
    return False
def ignore_switched_off():
    """H5: {setting: check} for the checks about apps that an earlier 'Ignore everywhere' switched off with a bare line in ignore.txt.
    That line is honoured as the setting being off, and Settings says so (2026-11-23: one press hid failing indexers for weeks, out of sight)."""
    try: lines = open(IGNORE_FILE, "rb").read().splitlines() if os.path.exists(IGNORE_FILE) else []
    except OSError: return {}
    return {CHECK_SWITCH[c]: c for c in map(bare_ignore_code, lines) if c in CHECK_SWITCH}
def bare_ignore_code(line):
    """The check code when an ignore.txt line is a bare whole-check rule (read the way load_ignores reads it, without compiling any pattern), else ''."""
    rule = re.split(r"(?:^|\s+)#", line.decode("utf-8", "replace").strip(), maxsplit=1)[0].strip(); c, _, pat = rule.partition(":")
    return "" if pat.strip() else c.strip().upper()
def drop_bare_ignore(code):
    """Take the bare whole-check line(s) for `code` out of ignore.txt (read the way load_ignores reads them); every other rule stays byte for byte, and the file ends with a newline."""
    if not os.path.exists(IGNORE_FILE): return 0
    lines = open(IGNORE_FILE, "rb").read().splitlines(keepends=True)
    keep = [l for l in lines if bare_ignore_code(l) != code]
    if len(keep) == len(lines): return 0
    out = b"".join(keep); out += b"\n" if out and out[-1:] not in (b"\n", b"\r") else b""   # the other rules stay byte for byte; the file still ends with a newline
    tmp = IGNORE_FILE + ".tmp"
    with open(tmp, "wb") as f: f.write(out)
    os.chmod(tmp, os.stat(IGNORE_FILE).st_mode & 0o7777); os.replace(tmp, IGNORE_FILE); return len(lines) - len(keep)

def store_links(conn, apps, items, inv):
    """Deep links per file: Plex episode/movie page (by ratingKey) and the title's page in its arr."""
    rows = []
    for it in items:
        base = (ARR_LINK.get(it["app"]) or apps.get(it["app"], ("",))[0] or "").rstrip("/")
        arr = f"{base}/{'series' if it['kind'] == 'series' else 'movie'}/{it['slug']}" if base and it.get("slug") else None
        rows.append((it["app"], it["fid"], plex_link(inv.get(os.path.normpath(it["path"] or ""))) if inv else None, arr))
    for mi_ in MISSING:   # missing items: link to the title's page in its arr (no Plex item exists yet)
        base = (ARR_LINK.get(mi_["app"]) or apps.get(mi_["app"], ("",))[0] or "").rstrip("/")
        if base and mi_.get("slug"): rows.append((mi_["app"], -mi_["id"], None, f"{base}/{'series' if mi_['kind'] == 'series' else 'movie'}/{mi_['slug']}"))
    if inv:   # unmanaged files too (orphans), keyed the same way upsert() keys them
        for path, rk in inv.items(): rows.append(("disk", int(hashlib.sha1(path.encode()).hexdigest()[:8], 16), plex_link(rk), None))
    conn.executemany("INSERT OR REPLACE INTO links VALUES(?,?,?,?)", rows); conn.commit()
# ---------- track preferences (default audio / subtitle) ----------
def wanted_langs(it):
    """(audio languages in order of preference, subtitle language). Rule: a title plays in its ORIGINAL language with English
    subtitles - Korean drama in Korean, Japanese anime in Japanese, Chinese donghua in Chinese (Japanese dub as second choice) -
    and English-original titles in English. An audit-lang-xxx tag on the title overrides everything."""
    orig = it.get("orig") or ""; is_anime = it.get("series_type") == "anime" or lib_of(it.get("path") or "", it["app"]) == "Anime"
    mine = (canon(setting("PREFERRED_AUDIO").split(",")[0].strip()) or "eng"); subs = (canon(setting("PREFERRED_SUBS").split(",")[0].strip()) or "eng")
    tag = (it.get("intent") or {}).get("lang")
    if tag: prefs = [tag]
    elif setting("PREFER_DUBS") == "on": prefs = list(dict.fromkeys([l for l in (mine, orig if orig else None, "jpn" if is_anime else None) if l]))   # my language first, the original as the fallback
    elif is_anime: prefs = list(dict.fromkeys([l for l in (orig if orig not in (mine, "") else None, "jpn") if l]))
    elif orig and orig != mine: prefs = [orig]
    else: prefs = [mine]
    return (prefs, subs)
def _sub_rank(st):
    t = ((st.get("tags") or {}).get("title") or "").lower(); d = st.get("disposition") or {}
    return (1 if (d.get("forced") or "forced" in t or "sign" in t or "song" in t) else 0) + (1 if ("sdh" in t or "cc" in t or d.get("hearing_impaired")) else 0) + (1 if "weeb" in t or "honorific" in t else 0)
def flags_known(streams):
    """True when the probe says, for every one of these tracks, which flags it carries (default, forced...). Until 2026-12-16 the probe asked for them
    the wrong way and every track looked flagless, so the night rewrote thousands of files whose default tracks were already right.
    A track whose flags are unknown must never lead to a write."""
    return all(isinstance(st.get("disposition"), dict) and "default" in st["disposition"] for st in streams)
def plan_defaults(it):
    """Which audio/subtitle track should be default. Returns (audio_pos, sub_pos, reason) with 1-based positions among audio / subtitle tracks, or None.
    None as well when the probe does not say which tracks are default now (an old cached probe): nothing is planned on a guess."""
    pr = it.get("probe") or {}
    if not it.get("probe_ok") or not pr: return None
    a = [st for st in pr.get("streams", []) if st.get("codec_type") == "audio"]; subs = [st for st in pr.get("streams", []) if st.get("codec_type") == "subtitle"]
    if not flags_known(a + subs): return None
    want_a, want_s = wanted_langs(it)
    ap = None
    for w in want_a:
        cands = [i for i, st in enumerate(a, 1) if canon((st.get("tags") or {}).get("language", "und") or "und") == w and not re.search(r"descri|commentary", (st.get("tags") or {}).get("title") or "", re.I)]
        if cands: ap = cands[0]; break
    sp = None
    cands = [(_sub_rank(st), i) for i, st in enumerate(subs, 1) if canon((st.get("tags") or {}).get("language", "und") or "und") == want_s and st.get("codec_name") in TEXT_SUB_CODECS | {"hdmv_pgs_subtitle", "dvd_subtitle"}]
    if cands: sp = sorted(cands)[0][1]
    cur_a = next((i for i, st in enumerate(a, 1) if (st.get("disposition") or {}).get("default")), None); cur_s = next((i for i, st in enumerate(subs, 1) if (st.get("disposition") or {}).get("default")), None)
    if ap is None and sp is None: return None
    if (ap is None or ap == cur_a) and (sp is None or sp == cur_s): return None
    return (ap, sp, f"audio default {cur_a}->{ap} ({want_a[0]}), subs default {cur_s}->{sp} ({want_s})")
NAME_CONTAINER = {".mp4": "mp4", ".m4v": "mp4", ".avi": "avi"}   # #39: endings checked against the container ffprobe reports (.mkv is MP4_IN_MKV's)
CONTAINER_LABEL = {"matroska": ("Matroska", ".mkv"), "mp4": ("MP4", ".mp4"), "avi": ("AVI", ".avi")}
def container_kind(format_name):
    """ffprobe's format_name ('matroska,webm', 'mov,mp4,m4a,3gp,3g2,mj2', 'avi') -> 'matroska' | 'mp4' | 'avi'; None for anything else or nothing."""
    names = set(str(format_name or "").lower().split(","))
    if names & {"matroska", "webm"}: return "matroska"
    if names & {"mov", "mp4"}: return "mp4"
    return "avi" if "avi" in names else None
MKV_MAGIC = b"\x1a\x45\xdf\xa3"   # every Matroska file starts with the EBML header id
def is_matroska(it):
    """True unless the probe or the file's first bytes say the container is something else (a .mkv name is not proof: some releases
    are MP4 inside). The probe's format can be missing (older cached probes keep only the streams), so the file itself decides then;
    with neither (file unreadable, not probed yet) the name is trusted."""
    fmt = str(((it.get("probe") or {}).get("format") or {}).get("format_name") or "")
    if fmt: return "matroska" in fmt
    try:
        with open(it.get("path") or "", "rb") as fh: return fh.read(4) == MKV_MAGIC
    except OSError: return True
def apply_defaults(path, ap, sp, n_audio, n_subs):
    cmd = ["mkvpropedit", path]
    if ap is not None:
        for i in range(1, n_audio + 1): cmd += ["--edit", f"track:a{i}", "--set", f"flag-default={1 if i == ap else 0}"]
    if sp is not None:
        for i in range(1, n_subs + 1): cmd += ["--edit", f"track:s{i}", "--set", f"flag-default={1 if i == sp else 0}"]
    if shared_with_download(path): return False, SHARED_NOTE   # last line of defence; the night skips such files before it gets here
    guard_write(f"{cmd[0]} on a media file"); tok = lock_take(path, "setting the default tracks")
    try: p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    finally: lock_drop(tok)
    return p.returncode in (0, 1), (p.stderr or p.stdout)[-160:]
def do_track_prefs(conn, items):
    mode = gate(setting("TRACK_PREFS"), "TRACK_PREFS")
    if mode == "off": return 0, 0
    mx = int(setting("TRACK_PREFS_MAX")); seen = {r[0]: r[1] for r in conn.execute("SELECT path, mtime FROM trackprefs")}; done = 0; planned = 0; shared = 0; same = 0
    failed = {r[0] for r in conn.execute("SELECT path FROM trackprefs WHERE note LIKE 'failed:%'")}   # a failure follows the shared back-off (#40) instead of the 'seen' rule
    was_shared = {r[0] for r in conn.execute("SELECT path FROM trackprefs WHERE note LIKE 'skipped: shared%'")}
    for it in items:
        if done >= mx: break
        pth = it.get("path") or ""
        if not pth.lower().endswith(".mkv") or it.get("missing") or it["intent"]["ignore"] or it["app"] == "whisparr": continue
        if pth in failed:
            if fix_wait(conn, "fixdefaults", pth, it.get("mtime")): continue
        elif abs((seen.get(pth) or 0) - (it.get("mtime") or 0)) < 1 and not (pth in was_shared and not shared_with_download(pth)): continue   # judged already; one skipped as shared gets another look once the download lets go of it
        if lock_holder(pth): continue   # Dedupearr has the file right now: tomorrow night
        if not is_matroska(it):   # an MP4 saved with a .mkv name: mkvpropedit cannot edit it, so remember and skip instead of failing every night
            conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", (pth, it.get("mtime"), time.time(), "skipped: MP4 inside a .mkv name")); continue
        if not flags_known([st for st in (it.get("probe") or {}).get("streams", []) if st.get("codec_type") in ("audio", "subtitle")]): continue   # probed before the flags were read: decide on a later night, never on a guess
        plan = plan_defaults(it)
        if not plan:
            conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", (pth, it.get("mtime"), time.time(), "ok")); continue
        if shared_with_download(pth):   # the download client is still seeding this very file: an edit would change the torrent's data. Plex's own choice (do_plex_select) still applies
            conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", (pth, it.get("mtime"), time.time(), SHARED_NOTE)); shared += 1; continue
        ap, sp, why = plan
        if mode != "dryrun" and auto_no_change(conn, "fixdefaults", pth, why): same += 1; continue   # #49: set on this very file before, and the flags read the same afterwards
        planned += 1
        if mode == "dryrun": record_action(conn, "dryrun", "fixdefaults", it["app"], it["fid"], it["label"], why, "would set flags"); done += 1; continue
        pr = it.get("probe") or {}; na = sum(1 for st in pr.get("streams", []) if st.get("codec_type") == "audio"); ns = sum(1 for st in pr.get("streams", []) if st.get("codec_type") == "subtitle")
        ok, msg = apply_defaults(pth, ap, sp, na, ns)
        if not ok and msg == SHARED_NOTE:   # it became shared after the check above: same as a skip, not a failure
            conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", (pth, it.get("mtime"), time.time(), SHARED_NOTE)); shared += 1; continue
        if ok:
            try: mt = os.stat(pth).st_mtime
            except OSError: mt = it.get("mtime")
            conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", (pth, mt, time.time(), why)); conn.execute("DELETE FROM probe WHERE path=?", (pth,)); queue_plex(pth); done += 1; fix_ok(conn, "fixdefaults", pth); note_changed(conn, pth, "fixdefaults"); auto_tried(conn, "fixdefaults", pth, why)
            record_action(conn, "on", "fixdefaults", it["app"], it["fid"], it["label"], why, "mkvpropedit ok")
        else:
            record_action(conn, "on", "fixdefaults", it["app"], it["fid"], it["label"], why, f"ERROR {msg}")
            conn.execute("INSERT OR REPLACE INTO trackprefs VALUES(?,?,?,?)", (pth, it.get("mtime"), time.time(), f"failed: {msg[-120:]}")); fix_failed(conn, "fixdefaults", pth, msg, it.get("mtime"))
    conn.commit()
    if done or planned: log(f"track prefs: {done} files' default flags set ({planned} needed it)")
    if same: log(f"track prefs: {same} file(s) left alone: the default flags were set on the very same file before and read the same afterwards (tried again when the file changes)")
    if shared: log(f"track prefs: {shared} file(s) left alone: shared with a download that is still seeding (Plex picks the tracks for them instead)")
    return done, planned
def do_plex_select(conn, items):
    """Make Plex (owner account) pick the wanted audio/subtitle stream per episode/movie. Budgeted; remembered per item."""
    if gate(setting("TRACK_PREFS"), "TRACK_PREFS") != "on" or not PLEX_KEYS or not plex_token(): return 0
    mx = int(setting("PLEX_SELECT_MAX")); seen = {r[0] for r in conn.execute("SELECT rk FROM plexsel")}; looked = 0; changed = 0
    for it in items:
        if looked >= mx: break
        k = PLEX_KEYS.get(os.path.normpath(it.get("path") or "")); rk = k[0] if k else None
        if not rk or rk in seen or it.get("missing") or it["app"] == "whisparr": continue
        looked += 1
        if looked % 50 == 0: progress(detail=f"Plex track selection: {looked} of up to {mx} items checked, {changed} switched"); conn.commit()   # heartbeat + release the write lock
        try:
            md = (plex_get(f"/library/metadata/{rk}").get("MediaContainer", {}).get("Metadata") or [{}])[0]; part = (md.get("Media") or [{}])[0].get("Part", [{}])[0]; streams = part.get("Stream", [])
        except Exception: continue
        want_a, want_s = wanted_langs(it); aud = [st for st in streams if st.get("streamType") == 2]; sub = [st for st in streams if st.get("streamType") == 3]
        pick_a = next((st for w in want_a for st in aud if canon(st.get("languageCode") or "und") == w and not re.search(r"descri|commentary", st.get("displayTitle") or "", re.I)), None)
        def _srank(st): t_ = (st.get("displayTitle") or "").lower(); return (1 if ("forced" in t_ or st.get("forced")) else 0) + (1 if "sdh" in t_ else 0)
        cands = sorted([(_srank(st), st) for st in sub if canon(st.get("languageCode") or "und") == want_s], key=lambda x: x[0])
        pick_s = cands[0][1] if cands else None
        cur_a = next((st for st in aud if st.get("selected")), None); cur_s = next((st for st in sub if st.get("selected")), None)
        need = (pick_a and (not cur_a or cur_a["id"] != pick_a["id"])) or (pick_s and (not cur_s or cur_s["id"] != pick_s["id"]))
        if need and part.get("id"):
            try:
                from urllib.parse import urlencode
                q = {"allParts": 1, "X-Plex-Token": plex_token()}
                if pick_a: q["audioStreamID"] = pick_a["id"]
                if pick_s: q["subtitleStreamID"] = pick_s["id"]
                guard_write("PUT plex track selection"); urllib.request.urlopen(urllib.request.Request(f"{PLEX_URL}/library/parts/{part['id']}?{urlencode(q)}", method="PUT"), timeout=20).read(); changed += 1
            except Exception as e: log("plex select:", repr(e)); continue
        conn.execute("INSERT OR REPLACE INTO plexsel VALUES(?,?,?,?)", (rk, time.time(), str(pick_a["id"]) if pick_a else None, str(pick_s["id"]) if pick_s else None))
    conn.commit()
    if looked: record_action(conn, "on", "plexselect", "plex", looked, f"{changed} items", f"checked {looked} Plex items' selected tracks", f"{changed} switched to the wanted audio/subtitle")
    log(f"plex select: {looked} items checked, {changed} switched"); return changed
# ---------- Tautulli / watch statistics ----------
def tautulli_key():
    k = E("TAUTULLI_APIKEY")
    if k: return k
    try:
        m = re.search(r"^api_key\s*=\s*(\S+)", open(TAUTULLI_INI).read(), re.M); return m.group(1) if m else None
    except OSError: return None
def tautulli(cmd, **params):
    from urllib.parse import urlencode
    k = tautulli_key()
    if not k: raise RuntimeError("no Tautulli api key (mount config.ini at /arr/tautulli.ini or set TAUTULLI_APIKEY)")
    with urllib.request.urlopen(f"{TAUTULLI_URL}/api/v2?{urlencode(dict(apikey=k, cmd=cmd, **params))}", timeout=120) as r:
        j = json.load(r)["response"]
        if j.get("result") != "success": raise RuntimeError(j.get("message") or "tautulli error")
        return j.get("data")
def watch_stats(conn, items, run_started):
    """Per season (series) / per movie: size from our items, owner's watched counts from Plex, everyone's plays from Tautulli."""
    if setting("WATCH_STATS") != "on" or not PLEX_KEYS: return 0
    cold_days = int(setting("COLD_DAYS")); never_days = int(setting("NEVER_WATCHED_DAYS")); now = run_started
    groups = {}
    for it in items:
        if it["app"] not in ("sonarr", "radarr") or not it.get("path") or it.get("missing"): continue
        key = (it["app"], it["parent_id"], it.get("season") if it["kind"] == "series" else None)
        g = groups.setdefault(key, dict(title=it["title"], library=lib_of(it["path"], it["app"]), files=0, bytes=0, added=None, keys=None, kind=it["kind"]))
        g["files"] += 1; g["bytes"] += it.get("disk_size") or it["size"] or 0
        try: ad = datetime.datetime.fromisoformat((it.get("date_added") or "").replace("Z", "+00:00")).timestamp()
        except ValueError: ad = None
        if ad and (g["added"] is None or ad < g["added"]): g["added"] = ad
        if not g["keys"]: g["keys"] = PLEX_KEYS.get(os.path.normpath(it["path"]))
    # Plex: owner's viewed counts per season (one call per show) / per movie
    plex_seasons = {}; show_cache = {}; show_last = {}
    for key, g in groups.items():
        k = g["keys"]
        if not k: continue
        if g["kind"] == "series" and k[2] and k[2] not in show_cache:
            try:
                mc_ = plex_get(f"/library/metadata/{k[2]}/children").get("MediaContainer", {}); show_cache[k[2]] = {c["ratingKey"]: c for c in mc_.get("Metadata", [])}
                show_last[k[2]] = (plex_get(f"/library/metadata/{k[2]}").get("MediaContainer", {}).get("Metadata") or [{}])[0].get("lastViewedAt")
            except Exception: show_cache[k[2]] = {}
        if g["kind"] == "series" and k[1]: plex_seasons[key] = show_cache.get(k[2], {}).get(k[1], {})
        elif g["kind"] == "movie" and k[0]:
            try: plex_seasons[key] = (plex_get(f"/library/metadata/{k[0]}").get("MediaContainer", {}).get("Metadata") or [{}])[0]
            except Exception: plex_seasons[key] = {}
    # Tautulli: plays by everyone, per season (per show call) / per movie (per section call)
    tplays = {}
    try:
        for sec in {g["keys"][3] for g in groups.values() if g["keys"]}:
            typ = next((s_["type"] for s_ in plex_sections() if str(s_["key"]) == str(sec)), "show")
            if typ == "movie":
                for row in (tautulli("get_library_media_info", section_id=sec, length=10000) or {}).get("data", []): tplays[str(row.get("rating_key"))] = (row.get("play_count") or 0, row.get("last_played"))
        for show_rk in {g["keys"][2] for g in groups.values() if g["keys"] and g["kind"] == "series" and g["keys"][2]}:
            sec = next((g["keys"][3] for g in groups.values() if g["keys"] and g["keys"][2] == show_rk), None)
            try:
                for row in (tautulli("get_library_media_info", section_id=sec, rating_key=show_rk, length=500) or {}).get("data", []): tplays[str(row.get("rating_key"))] = (row.get("play_count") or 0, row.get("last_played"))
            except Exception as e: log("tautulli show", show_rk, repr(e)); break
    except Exception as e: log("tautulli:", repr(e))
    rows = []
    for key, g in groups.items():
        k = g["keys"] or (None, None, None, None); pm = plex_seasons.get(key, {}) or {}
        leaf = int(pm.get("leafCount") or (1 if g["kind"] == "movie" else 0)); viewed = int(pm.get("viewedLeafCount") or (pm.get("viewCount") or 0 if g["kind"] == "movie" else 0))
        tp = tplays.get(str(k[1] if g["kind"] == "series" else k[0]), (0, None)); plays, last = tp[0], tp[1]
        last_ts = max([x for x in (last, pm.get("lastViewedAt")) if x] or [0]); last_ts = float(last_ts) if last_ts else None
        watched = leaf > 0 and (viewed >= leaf or plays >= leaf)
        if watched and (last_ts is None or now - last_ts > cold_days * 86400): status = "watched_cold"
        elif not viewed and not plays and g["added"] and now - g["added"] > never_days * 86400: status = "never_watched"
        else: status = "active"
        rows.append((key[0], key[1], key[2], g["title"], g["library"], g["files"], g["bytes"], leaf, viewed, plays, last_ts, g["added"], status, k[2], k[1] if g["kind"] == "series" else k[0], now, float(show_last.get(k[2]) or 0) or None))
    conn.execute("DELETE FROM watch"); conn.executemany("INSERT INTO watch(app,parent_id,season,title,library,files,bytes,leaf,viewed,plays,last_played,added,status,show_rk,item_rk,updated,show_last) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows); conn.commit()
    try:
        h0 = (tautulli("get_history", length=1, order_column="date", order_dir="asc") or {}).get("data") or []
        if h0: conn.execute("INSERT OR REPLACE INTO kv VALUES('tautulli_since',?)", (datetime.datetime.fromtimestamp(h0[0]["date"]).date().isoformat(),)); conn.commit()
    except Exception: pass
    cold = sum(r[6] for r in rows if r[12] == "watched_cold"); never = sum(r[6] for r in rows if r[12] == "never_watched")
    log(f"watch stats: {len(rows)} seasons/movies - watched & cold {cold/1e9:.0f} GB, never watched {never/1e9:.0f} GB"); return len(rows)
def space_view(conn):
    min_b = float(setting("SPACE_MIN_GB")) * 1e9; out = {"watched_cold": [], "never_watched": [], "totals": {}}
    apps = arr_apps()
    row_ = conn.execute("SELECT v FROM kv WHERE k='tautulli_since'").fetchone(); out["tautulli_since"] = row_[0] if row_ else None
    for r in conn.execute("SELECT app,parent_id,season,title,library,files,bytes,leaf,viewed,plays,last_played,added,status,show_rk,item_rk,show_last FROM watch WHERE status IN ('watched_cold','never_watched') ORDER BY bytes DESC"):
        app, pid, season, title, lib, files, b, leaf, viewed, plays, last, added, status, show_rk, item_rk, show_last = r
        if b < min_b: continue
        base = (ARR_LINK.get(app) or apps.get(app, ("",))[0] or "").rstrip("/")
        out[status].append(dict(id=f"{app}|{pid}|{'' if season is None else season}", app=app, parent_id=pid, season=season, title=title, library=lib, files=files, gb=round(b / 1e9, 1), leaf=leaf, viewed=viewed, plays=plays,
                                last_played=datetime.datetime.fromtimestamp(last).date().isoformat() if last else None, added=datetime.datetime.fromtimestamp(added).date().isoformat() if added else None,
                                show_last=datetime.datetime.fromtimestamp(show_last).date().isoformat() if show_last else None,
                                plex=plex_link(item_rk), arr=f"{base}/{'series' if season is not None else 'movie'}/{pid}" if base else None))
    for k in ("watched_cold", "never_watched"): out["totals"][k] = dict(n=len(out[k]), gb=round(sum(x["gb"] for x in out[k]), 1))
    out["by_show"] = {t: dict(last=datetime.datetime.fromtimestamp(l).date().isoformat() if l else None, plays=p_) for t, l, p_ in conn.execute("SELECT title, max(last_played), sum(plays) FROM watch GROUP BY title")}
    return out
def ui_archive(conn, body, actor):
    """{id: 'app|parent|season'} -> unmonitor that season/movie in its arr and move its files to the trash (archive retention)."""
    apps = arr_apps(); parts = (body.get("id") or "||").split("|")   # plain split and digit checks, no regex on what a request sends
    if len(parts) != 3 or not all(len(x) <= 9 and (not x or (x.isascii() and x.isdigit())) for x in parts[1:]): return 400, {"error": "id must look like app|title number|season number, for example sonarr|12|3"}
    app, pid, season = parts; pid = int(pid or 0); season = int(season) if season not in ("", None) else None
    if app not in apps: return 400, {"error": "unknown app"}
    base, key, kind = apps[app]; moved = 0; freed = 0
    if kind == "series" and season is None: return 400, {"error": "which season? The id of a series needs one, for example sonarr|12|3"}   # before anything is sent to the app
    if kind == "series":
        srs = api(base, key, f"series/{pid}")
        files = [f for f in api(base, key, f"episodefile?seriesId={pid}") if f.get("seasonNumber") == season]
        if not files and not any(se.get("seasonNumber") == season for se in srs.get("seasons") or []): return 404, {"error": f"{srs.get('title') or 'That show'} has no season {season}. Nothing was changed."}   # QA r4 L7: before anything is written to the app
        for se in srs.get("seasons", []):
            if se.get("seasonNumber") == season: se["monitored"] = False
        api(base, key, f"series/{pid}", "PUT", srs)
        label = f"{srs['title']} S{season:02d}"
    else:
        mv = api(base, key, f"movie/{pid}"); mv["monitored"] = False; api(base, key, f"movie/{pid}", "PUT", mv)
        files = api(base, key, f"moviefile?movieId={pid}"); label = f"{mv['title']} ({mv.get('year')})"
    for f in files:
        pth = f.get("path")
        if pth and os.path.exists(pth):
            try: freed += os.path.getsize(pth)
            except OSError: pass
            quarantine(conn, pth, f"archive {label} by {actor}", "archive"); moved += 1; queue_plex(pth)
    try: api(base, key, "command", "POST", {"name": "RescanSeries", "seriesId": pid} if kind == "series" else {"name": "RescanMovie", "movieId": pid}, timeout=60)
    except Exception as e: log("archive rescan:", repr(e))
    flush_plex(conn); conn.execute("DELETE FROM watch WHERE app=? AND parent_id=? AND (season IS ? OR season=?)", (app, pid, season, season)); conn.commit()
    record_action(conn, "on", "archive", app, pid, label, f"unmonitored + archived by {actor}", f"{moved} file(s), {freed/1e9:.1f} GB -> trash/archive ({TRASH_DAYS_ARCHIVE} d)")
    refresh_reports(conn); return 200, {"ok": True, "moved": moved, "gb": round(freed / 1e9, 1), "note": f"{label}: unmonitored in {app}, {moved} file(s) / {freed/1e9:.1f} GB in the trash for {TRASH_DAYS_ARCHIVE} days"}
# ---------- reporting ----------
LIBRARY_MAP = [(a.rstrip("/"), b) for a, b in (x.split("=", 1) for x in E("LIBRARY_MAP", "").split(",") if "=" in x)]   # optional "/data/media/kids=Kids,..."
_LIB_NAMES = {"tv": "TV", "xxx": "XXX", "movies": "Movies", "movie": "Movies", "anime": "Anime", "sports": "Sports", "kids": "Kids", "music": "Music"}
def lib_of(path, app=None):
    """Library category from the top folder under the media root: Anime / TV / Movies / XXX / Sports ... (whisparr files land in XXX by path)."""
    for a, b in LIBRARY_MAP:
        if path and (path == a or path.startswith(a + "/")): return b
    m = re.match(r"^/data/(?:media/)?([^/]+)/", path or "")
    if m and m.group(1) and not m.group(1).startswith("."): return _LIB_NAMES.get(m.group(1).lower(), m.group(1).title())
    return {"whisparr": "XXX", "radarr": "Movies", "sonarr": "TV", "sportarr": "Sports"}.get(app or "", "Other")
def write_reports(conn, run_info):
    os.makedirs(REPORT_DIR, exist_ok=True)
    rows = conn.execute("SELECT id,app,check_code,severity,label,path,detail,first_seen,last_seen,fid FROM finding WHERE resolved_at IS NULL ORDER BY "
                        "CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, check_code, label").fetchall()
    acts = conn.execute("SELECT ts,mode,kind,app,label,detail,result FROM action ORDER BY ts DESC LIMIT 100").fetchall()
    now = time.time(); by_code = {}; data = []
    links = {(a, f): (p, ar) for a, f, p, ar in conn.execute("SELECT app,fid,plex,arr FROM links")}; up = upcoming_map(conn); roots_ = known_roots(conn)
    for r in rows:
        d = dict(id=r[0], app=r[1], check=r[2], name=check_name(r[2]), severity=r[3], sev_name=SEV_NAMES.get(r[3], r[3]), plain=plain_sentence(r[2], r[3], r[4], r[6], r[1]), title=r[4], path=r[5], detail=r[6], first_seen=datetime.datetime.fromtimestamp(r[7]).isoformat(timespec="minutes"), age_days=round((now - r[7]) / 86400, 1), library=lib_of(r[5], r[1]), upcoming=(r[1], r[9]) in up, watching=up.get((r[1], r[9])) == "watching", plex=links.get((r[1], r[9]), (None, None))[0], arr=links.get((r[1], r[9]), (None, None))[1])
        if r[1] == "disk" and r[2] in WALK_CODES: d["skip_dir"] = skip_target(r[5], roots_, r[6])   # #97: the folder the page's 'Skip this folder' suggests
        data.append(d); by_code.setdefault(r[2], []).append(d)
    act_list = [dict(ts=datetime.datetime.fromtimestamp(a[0]).isoformat(timespec="minutes"), mode=a[1], kind=a[2], app=a[3], title=a[4], detail=a[5], result=a[6]) for a in acts]
    json.dump(dict(generated=datetime.datetime.now().isoformat(timespec="seconds"), run=run_info, counts={k: len(v) for k, v in by_code.items()},
                   scores=library_scores(conn), by_severity={s: sum(1 for d in data if d["severity"] == s) for s in SEV_RANK}, by_library={l: sum(1 for d in data if d["library"] == l) for l in sorted({d["library"] for d in data})}, findings=data, actions=act_list),
              open(os.path.join(REPORT_DIR, "latest.json"), "w"), indent=1)
    md = [f"# media-audit report - {datetime.datetime.now():%Y-%m-%d %H:%M}", "",
          f"Files checked: {run_info['files']} | ffprobed this run: {run_info['probed']} | active findings: {len(data)} | new: {run_info['new']} | resolved: {run_info['resolved']} | rescans: {run_info.get('rescans',0)} | dedupes: {run_info.get('dedupes',0)} | regrabs: {run_info.get('regrabs',0)} | trash: {run_info.get('trash',{}).get('files',0)} files / {run_info.get('trash',{}).get('gb',0)} GB (kept {run_info.get('trash',{}).get('keep_days','?')} days in {run_info.get('trash',{}).get('dir','')})", "",
          "| check | count |", "|---|---|"] + [f"| {k} | {len(v)} |" for k, v in sorted(by_code.items(), key=lambda kv: -len(kv[1]))] + [""]
    for code, lst in sorted(by_code.items(), key=lambda kv: -SEV_RANK.get(kv[1][0]["severity"], 0)):
        md += [f"## {code} ({lst[0]['severity']}) - {len(lst)}", ""] + [f"- **{d['title']}** [{d['app']}] - {d['detail']}  \n  `{d['path']}` (since {d['first_seen']})" for d in lst] + [""]
    if act_list: md += ["## Actions (latest 100)", ""] + [f"- {a['ts']} [{a['mode']}] {a['kind']} {a['app']} **{a['title']}** - {a['detail']} → {a['result']}" for a in act_list] + [""]
    md += ["Silence a finding: add a line to ignore.txt - `CHECK_CODE`, `CHECK_CODE: title-regex`, or the finding id. Per-title intent via arr tags: audit-ignore, audit-lang-xxx, audit-nosubs, audit-noremediate.", ""]
    open(os.path.join(REPORT_DIR, "latest.md"), "w").write("\n".join(md))
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;")
    html = ["<!doctype html><meta charset=utf-8><title>media-audit report</title><style>body{font:14px system-ui;margin:24px;background:#111;color:#ddd}a{color:#9cf}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #333;padding:4px 8px;text-align:left;vertical-align:top}th{color:#fff}code{color:#9cf;font-size:12px}.critical{color:#f66}.high{color:#fa5}.medium{color:#fd6}.low{color:#9c9}summary{cursor:pointer;font-size:16px;margin:12px 0}</style>",
            f"<h1>media-audit report</h1><p>{esc(run_info.get('finished',''))} - files {run_info['files']}, probed {run_info['probed']}, active {len(data)}, new {run_info['new']}, resolved {run_info['resolved']}, rescans {run_info.get('rescans',0)}, dedupes {run_info.get('dedupes',0)}, regrabs {run_info.get('regrabs',0)}, trash {run_info.get('trash',{}).get('files',0)} files / {run_info.get('trash',{}).get('gb',0)} GB - gates {esc(json.dumps(run_info.get('gates',{})))} - <a href=/>live</a> <a href=latest.json>json</a> <a href=latest.md>markdown</a></p>"]
    for code, lst in sorted(by_code.items(), key=lambda kv: -SEV_RANK.get(kv[1][0]["severity"], 0)):
        html.append(f"<details {'open' if SEV_RANK.get(lst[0]['severity'],0)>=1 else ''}><summary class={lst[0]['severity']}>{code} - {len(lst)} ({lst[0]['severity']})</summary><table><tr><th>title</th><th>app</th><th>detail</th><th>since</th><th>id</th></tr>")
        html += [f"<tr><td>{esc(d['title'])}<br><code>{esc(d['path'])}</code></td><td>{d['app']}</td><td>{esc(d['detail'])}</td><td>{d['first_seen'][:10]}</td><td><code>{d['id'][:10]}</code></td></tr>" for d in lst]
        html.append("</table></details>")
    if act_list:
        html.append(f"<details open><summary>Actions taken - latest {len(act_list)}</summary><table><tr><th>when</th><th>mode</th><th>what</th><th>title</th><th>detail</th><th>result</th></tr>")
        html += [f"<tr><td>{a['ts']}</td><td>{a['mode']}</td><td>{a['kind']} {a['app']}</td><td>{esc(a['title'])}</td><td>{esc(a['detail'])}</td><td>{esc(a['result'])}</td></tr>" for a in act_list]
        html.append("</table></details>")
    open(os.path.join(REPORT_DIR, "latest.html"), "w").write("\n".join(html))
    hist = os.path.join(REPORT_DIR, "history"); os.makedirs(hist, exist_ok=True)
    open(os.path.join(hist, f"{datetime.datetime.now():%Y-%m-%d_%H%M}.md"), "w").write("\n".join(md))
    for old in sorted(os.listdir(hist))[:-60]: os.remove(os.path.join(hist, old))
def page_url(tab=""): return (E("PUBLIC_URL") or REPORT_URL.rsplit("/", 1)[0]).rstrip("/") + "/" + (f"#{tab}" if tab else "")
def ntfy(title, body, priority="default", tags="clapper", click=None):
    if not NTFY_URL: return
    headers = {"Title": title, "Priority": priority, "Tags": tags, "Click": click or page_url("findings")}
    if NTFY_TOKEN_FILE and os.path.exists(NTFY_TOKEN_FILE): headers["Authorization"] = "Bearer " + open(NTFY_TOKEN_FILE).read().strip()
    if ledger_only("ntfy push"): return
    try: urllib.request.urlopen(urllib.request.Request(NTFY_URL, body.encode(), headers), timeout=20).read()
    except Exception as e: log("ntfy error:", e)

# ---------- one run ----------
def run_once():
    started = time.time(); os.makedirs(CONFIG_DIR, exist_ok=True); conn = db(); load_settings(conn)
    log_kinds_begin(conn, started)   # #61: this run's error/warning lines are counted by kind from here
    log(f"run start (ARR_RESCAN={cfg('ARR_RESCAN',ARR_RESCAN)} DEDUPE={cfg('DEDUPE',DEDUPE)} REMEDIATE={cfg('REMEDIATE',REMEDIATE)} PAPERCLIP={cfg('PAPERCLIP',PAPERCLIP)} PLEX={setting('PLEX_CHECK')}/{setting('PLEX_REFRESH')} overrides={OVR} saved={SETTINGS})")
    PROGRESS["actions"] = []; PROGRESS["recent"] = []; PROGRESS["trial"] = None; progress("listing", "asking Sonarr/Radarr/Whisparr for every file", 0, 0); PROGRESS["started"] = datetime.datetime.now().isoformat(timespec="seconds")
    apps = arr_apps(); items, roots = collect(apps); remember_roots(conn, apps, roots)   # #97: Setup and Settings say when a skipped folder lies outside them
    if not items: regrabs_unasked(conn, started, apps); log("nothing collected - aborting run"); progress("failed", "nothing collected"); return
    if ORPHAN_SKIP or parse_skip(setting("ORPHAN_SKIP"))[1]: log(f"orphan scan skips {len(ORPHAN_SKIP)} folder(s): {', '.join(ORPHAN_SKIP)[:300]}" + "".join(f" | left out {b}" for b in parse_skip(setting("ORPHAN_SKIP"))[1]))
    probed = probe_all(conn, items)
    bz_eps, bz_movs = bazarr_wanted(); rules = load_ignores()
    for k_, c_ in sorted(ignore_switched_off().items()): log(f"{CHECK_NAMES.get(c_, c_)}: switched off by an earlier 'Ignore everywhere' (a line in ignore.txt) - turn {k_} on in Settings to see it again")
    seen = set(); new = []
    def upsert(app, fid, code, sev, label, path, detail):
        fidh = hashlib.sha1(f"{app}|{fid}|{code}".encode()).hexdigest()[:16]
        if ignored(rules, code, label, fidh): return
        seen.add(fidh)
        if upsert_finding(conn, fidh, app, fid, code, sev, label, path, detail, started, count_run=True) == "new": new.append((sev, code, label, detail)); progress(recent=[f"[{sev}] {code}: {label} - {detail}"])
    progress("checking", "running checks", 0, len(items)); profile = series_language_profile(items); rt_profile = season_runtime_profile(items)
    found = {}; REALDUR_CACHE.clear(); REALDUR_CACHE.update({r[0]: (r[1], r[2]) for r in conn.execute("SELECT path, mtime, dur FROM realdur")}); REALDUR_BUDGET["left"] = REALDUR_MAX; load_hardsub(conn)
    for n_it, it in enumerate(items):
        if n_it % 500 == 0: progress(done=n_it)
        if n_it % 300 == 0:
            conn.executemany("INSERT OR REPLACE INTO realdur VALUES(?,?,?,?)", [(p_, v[0], v[1], time.time()) for p_, v in REALDUR_CACHE.items()]); conn.commit()   # release the write lock now and then so UI actions can get through
        res = check(it, bz_eps, bz_movs, profile, rt_profile); found[(it["app"], it["fid"])] = {c for c, _, _ in res}
        for code, sev, detail in res: upsert(it["app"], it["fid"], code, sev, it["label"], it["path"], detail)
    pend = {os.path.normpath(r[0]): r for r in conn.execute("SELECT orig_path, ts, code, ep_ids, kind, parent_id, actor FROM regrab WHERE status='pending'")}
    wait_d = float(cfg("REGRAB_WAIT_DAYS", REGRAB_WAIT_DAYS)); n_pend = 0
    for it in items:
        r = pend.get(os.path.normpath(it.get("path") or "")) if it.get("missing") else None
        if not r: continue
        ids = json.loads(r[3] or "[]") if r[4] == "series" else [r[5]]
        detail = (f"quarantined by re-grab on {datetime.datetime.fromtimestamp(r[1]).strftime('%Y-%m-%d %H:%M')} ({r[2]}, {r[6]}) - {it['app']} is replacing it: {arr_status_line(it['app'], ids)}"
                  f" | original auto-restores if nothing imports within {wait_d:g} days")
        fidh = hashlib.sha1(f"{it['app']}|{it['fid']}|MISSING_FILE".encode()).hexdigest()[:16]
        conn.execute("UPDATE finding SET severity='low', detail=? WHERE id=? AND resolved_at IS NULL", (detail, fidh)); n_pend += 1
    if n_pend: conn.commit(); log(f"missing-file: {n_pend} are pending re-grabs (annotated, low)")
    n_sd = 0   # learn from re-grabs: when the replacement shows the same finding, two releases agree -> it is the show, not the file
    for app_, label_, code_ in conn.execute("SELECT DISTINCT app, label, code FROM regrab WHERE status='same_defect'").fetchall():
        n_sd += conn.execute("UPDATE finding SET severity='low', detail=? || ' || ' || detail WHERE app=? AND label=? AND check_code=? AND resolved_at IS NULL AND detail NOT LIKE '[two releases agree%'",
                             (f"[two releases agree: the re-grabbed replacement has the same {code_} - probably not a defect; re-grab hidden, ignore it if you agree]", app_, label_, code_)).rowcount
    if n_sd: conn.commit(); log(f"same-defect: {n_sd} finding(s) downgraded to low (two releases agree)")
    gone_ = file_gone_pass(conn, items, MISSING, started, apps); gone_pids = {}; gone_rows, gone_ids = file_gone_rows(gone_, file_gone_titles(gone_, MISSING), file_gone_nights(conn), gone_pids)
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('file_gone', ?)", (json.dumps(gone_),)); conn.commit()   # M5: with each title's name, as file_gone_titles left it   # #139: a file that was here on the last run is its own kind, not "may not exist on your indexers"
    for app_, fid_, sev_, label_, path_, detail_ in gone_rows: upsert(app_, fid_, "FILE_GONE", sev_, label_, path_, detail_)
    if gone_pids: conn.executemany("INSERT OR REPLACE INTO links VALUES(?,?,?,?)", file_gone_links(apps, gone_pids)); conn.commit()   # the row links to its title like the others
    if gone_rows: log(f"file gone: {len(gone_ids)} title(s) had a file on the last run and have none now ({len(gone_rows)} row(s))")
    for mi_ in MISSING:
        if mi_["app"] in SKIP_MISSING_APPS or (mi_["app"], mi_["id"]) in gone_ids: continue
        code = "MISSING_SCENE" if mi_["app"] == "whisparr" else "MISSING_EPISODE" if mi_["kind"] == "series" else "MISSING_MOVIE"
        q = MISSING_EV.get(mi_["app"], {}).get("queue", {}).get(mi_["id"])
        sev = "low" if (q or mi_["app"] == "whisparr" or mi_["days"] > 365) else "medium"
        status = arr_status_line(mi_["app"], [mi_["id"]])
        hint = "" if q else (" - older than a year, may simply not exist on your indexers" if mi_["days"] > 365 else " - press 'search' to look again (Huntarr/RSS also keep trying)")
        upsert(mi_["app"], -mi_["id"], code, sev, mi_["label"], mi_["path"], f"released {mi_['released']} ({mi_['days']} days ago), monitored, no file | {status}" + (f" - '{mi_['ep_title'][:50]}'" if mi_["ep_title"] and mi_["kind"] == "series" and "S" in mi_["label"].split()[-1] else "") + hint)
    if MISSING: log(f"missing: {len(MISSING)} monitored items released >= {setting('MISSING_MIN_DAYS')} days ago without a file")
    asked = stuck_pass(conn, apps, upsert)   # F16: stuck downloads + failing indexers; asked = {(app, "queue"|"health")} the app answered this run
    unmanaged = None   # loss guard: the video files the walk below finds that no app lists (QA r7 M1: a title removed with its files kept)
    if ORPHAN_SCAN:
        unmanaged = []; folders = {}   # series/movie folder -> (app, kind, parent_id), so an "orphan" can be re-checked live against its arr (imports that landed during this run)
        for it in items:
            if not it.get("path"): continue
            d1_ = os.path.dirname(os.path.normpath(it["path"])); folders.setdefault(d1_, (it["app"], it["kind"], it["parent_id"]))
            if it["kind"] == "series": folders.setdefault(os.path.dirname(d1_), (it["app"], it["kind"], it["parent_id"]))
        fresh = {}
        def arr_has_now(full):
            d1_ = os.path.dirname(full); hit = folders.get(d1_) or folders.get(os.path.dirname(d1_))
            if not hit or hit[0] not in apps: return False
            app_, kind_, pid_ = hit
            if (app_, pid_) not in fresh:
                try:
                    base_, key_, _ = apps[app_]; rows_ = api(base_, key_, f"episodefile?seriesId={pid_}" if kind_ == "series" else f"moviefile?movieId={pid_}") or []
                    fresh[(app_, pid_)] = {os.path.normpath(r_.get("path") or "") for r_ in rows_}
                except Exception: fresh[(app_, pid_)] = set()
            return os.path.normpath(full) in fresh[(app_, pid_)]
        leftovers = []
        for code, sev, full, detail in orphan_scan(items, roots, leftovers):
            unmanaged.append(full)
            if arr_has_now(full): log(f"orphan scan: {os.path.basename(full)[:70]} - the arr imported it while this run was going; not an orphan"); continue
            sev, detail = gap_detail(code, sev, full, detail)
            upsert("disk", int(hashlib.sha1(full.encode()).hexdigest()[:8], 16), code, sev, os.path.basename(full), full, detail)
        try: clean_leftovers(conn, leftovers)
        except Exception as e: note_error("leftover clean-up:", repr(e))
    try:   # loss guard: Today notices, never rows; after the walk, so files still in a folder the app no longer lists are not called gone
        full_ = set(roots) & set(apps); night_loss_pass(conn, items, full_, started, recycle_bin_pass(conn, apps, full_), apps, unmanaged)
    except Exception as e: note_error("loss guard failed:", repr(e))
    # Plex reconciliation: files the arr has but Plex never indexed
    skip_codes = set(); plex_missing_dirs = []
    if setting("PLEX_CHECK") == "on" and plex_token():
        try:
            progress("plex", "reading the Plex library inventory"); inv = plex_inventory(); locs = [l for s in plex_sections() for l in s["locations"]]; min_age = float(cfg("PLEX_MIN_AGE_HOURS", PLEX_MIN_AGE_H)) * 3600
            for it in items:
                p = it.get("path")
                if not p or it.get("missing") or it["intent"]["ignore"] or (started - (it.get("mtime") or started)) < min_age: continue
                pp = os.path.normpath(to_plex(p))
                if not any(pp.startswith(l + os.sep) for l in locs) or os.path.normpath(p) in inv: continue
                upsert(it["app"], it["fid"], "PLEX_MISSING", "medium", it["label"], p, "the arr has this file but Plex has not indexed it - folder refresh is triggered automatically; if it persists, check the Plex scanner log / file name / permissions")
                plex_missing_dirs.append(os.path.dirname(p))
            log(f"plex: {len(inv)} files indexed, {len(plex_missing_dirs)} arr files not in Plex")
            store_links(conn, apps, items, inv); dep_status("plex", True); compute_upcoming(conn, items)
        except Exception as e: log("plex inventory failed - PLEX_MISSING skipped this run:", repr(e)); skip_codes.add("PLEX_MISSING"); dep_status("plex", False, repr(e))
    else: store_links(conn, apps, items, {})
    conn.executemany("INSERT OR REPLACE INTO realdur VALUES(?,?,?,?)", [(p_, v[0], v[1], time.time()) for p_, v in REALDUR_CACHE.items()]); conn.commit()
    answered = {it["app"] for it in items} | ({"disk"} if ORPHAN_SCAN and roots else set()); resolved = 0
    cur_path = {(it["app"], str(it["fid"])): it.get("path") for it in items}
    for fid, app, code, afid, fpath in conn.execute("SELECT id, app, check_code, fid, path FROM finding WHERE resolved_at IS NULL").fetchall():
        q_rows = code in QUEUE_CODES or code == "INDEXER_DOWN"   # F16: closed only when the app answered that question this run (one that could not be asked keeps its rows)
        heard = (app, "queue" if code in QUEUE_CODES else "health") in asked if q_rows else app in answered
        if fid in seen or not heard or code in skip_codes or not sweep_may_close("audit", code, fpath, cur_path.get((app, str(afid)))): continue
        conn.execute("UPDATE finding SET resolved_at=? WHERE id=?", (started, fid)); resolved += 1
    conn.commit()
    progress("actions", "rescans / remediation / handoff")
    regrab_outcomes = check_regrabs(conn, apps, items, found, started); subtags = do_subtag(conn, items, found)
    rescans = do_rescans(conn, apps, items); dedupes = do_dedupe(conn, items, started); regrabs = do_remediation(conn, apps, items, started); purged = purge_trash(conn)
    for d in plex_missing_dirs: queue_plex(d)
    # night automation: fix lying headers (lossless), queue content checks for new runtime/title findings
    auto_fixed = 0
    if gate(setting("AUTO_FIXHEADER"), "AUTO_FIXHEADER") != "off" and quiet_reason():   # F21: a remux reads and writes a whole file; the next night tries again
        log(f"auto fixheader: waits for the next night - {quiet_reason()}")
    elif gate(setting("AUTO_FIXHEADER"), "AUTO_FIXHEADER") != "off":
        picked = night_fixheader_picks(conn)
        for fid_, fpath_ in picked:
            if setting("AUTO_FIXHEADER") == "dryrun": record_action(conn, "dryrun", "fixheader", "nightly", fid_, finding_row(conn, fid_)["label"], "would repair the container header", "dryrun"); continue
            try:
                code_, obj_ = ui_act(conn, {"id": fid_, "action": "fixheader"}, "nightly"); auto_fixed += 1 if code_ == 200 else 0
                if code_ != 200: record_action(conn, "on", "fixheader", "nightly", fid_, finding_row(conn, fid_)["label"], "auto repair", f"not done: {obj_.get('error', '')[:120]}"); fix_failed(conn, "fixheader", fpath_ or "", obj_.get("error", ""))
                else: fix_ok(conn, "fixheader", fpath_ or "")
            except Exception as e: log("auto fixheader:", repr(e)); fix_failed(conn, "fixheader", fpath_ or "", repr(e))
    auto_verified = queue_nightly_verify(conn, apps, items)
    if auto_fixed or auto_verified: log(f"night automation: {auto_fixed} headers repaired, {auto_verified} content checks queued")
    try: auto_sync = do_auto_subsync(conn, apps, items); auto_sync and log(f"night automation: {auto_sync} subtitle timing check(s) queued")
    except Exception as e: note_error("nightly auto (subsync) failed:", repr(e))
    try: auto_al = do_auto_audiolang(conn); auto_al and log(f"night automation: {auto_al} spoken-language detection(s) queued")
    except Exception as e: note_error("nightly auto (audio language) failed:", repr(e))
    try: auto_lang = do_auto_acceptlang(conn, apps); auto_ai = do_auto_whisper(conn, apps); (auto_lang or auto_ai) and log(f"night automation: {auto_lang} language(s) accepted, {auto_ai} AI-subtitle job(s) queued")
    except Exception as e: log("nightly auto (acceptlang/whisper) failed:", repr(e))
    try: progress("tracks", "default audio/subtitle flags + Plex selection"); do_track_prefs(conn, items); do_plex_select(conn, items)
    except Exception as e: log("track prefs failed:", repr(e))
    plex_refreshed = flush_plex(conn)
    try: progress("watch", "Tautulli + Plex watch statistics"); watch_stats(conn, items, started)
    except Exception as e: log("watch stats failed:", repr(e))
    active = conn.execute("SELECT count(*) FROM finding WHERE resolved_at IS NULL").fetchone()[0]
    acts = [f"{r[0]} {r[1]} {r[2]} {r[3]}: {r[4]} -> {r[5]}" for r in conn.execute("SELECT mode,kind,app,label,detail,result FROM action WHERE ts>=?", (started,))]
    issue = do_paperclip(conn, new, acts, active)
    finished = time.time()
    by_sev = {s: n for s, n in conn.execute("SELECT severity, count(*) FROM finding WHERE resolved_at IS NULL GROUP BY severity")}
    t_files, t_bytes = trash_stats()
    extra = dict(by_severity=by_sev, rescans=rescans, dedupes=dedupes, regrabs=regrabs, purged=purged, plex_refreshed=plex_refreshed, trash_gb=round(t_bytes / 1e9, 1), duration_s=round(finished - started),
                 modes=dict(DEDUPE=cfg("DEDUPE", DEDUPE), REMEDIATE=cfg("REMEDIATE", REMEDIATE)), log_kinds=log_kinds_snapshot())
    conn.execute("INSERT INTO run(started,finished,files,probed,active,new,resolved,extra) VALUES(?,?,?,?,?,?,?,?)", (started, finished, len(items), probed, active, len(new), resolved, json.dumps(extra))); conn.commit()
    info = dict(started=datetime.datetime.fromtimestamp(started).isoformat(timespec="seconds"), finished=datetime.datetime.fromtimestamp(finished).isoformat(timespec="seconds"),
                files=len(items), probed=probed, active=active, new=len(new), resolved=resolved, rescans=rescans, dedupes=dedupes, regrabs=regrabs, purged=purged, paperclip_issue=issue, duration_s=round(finished - started),
                plex_refreshed=plex_refreshed, regrab_outcomes=len(regrab_outcomes), files_by_app={a: sum(1 for it in items if it["app"] == a) for a in sorted({it["app"] for it in items})},
                trash=dict(files=t_files, gb=round(t_bytes / 1e9, 1), dir=TRASH_DIR, keep_days=f"dedupe {TRASH_DAYS_DEDUPE} / regrab {TRASH_DAYS}"),
                gates=dict(ARR_RESCAN=cfg("ARR_RESCAN", ARR_RESCAN), DEDUPE=cfg("DEDUPE", DEDUPE), REMEDIATE=cfg("REMEDIATE", REMEDIATE), PAPERCLIP=cfg("PAPERCLIP", PAPERCLIP),
                           PLEX_CHECK=setting("PLEX_CHECK"), PLEX_REFRESH=setting("PLEX_REFRESH"), overrides=dict(OVR), saved=dict(SETTINGS)))
    conn.execute("INSERT OR REPLACE INTO kv VALUES('last_run_info',?)", (json.dumps(info),)); conn.commit()
    fbl = {}
    for it in items: fbl[lib_of(it.get("path") or "", it["app"])] = fbl.get(lib_of(it.get("path") or "", it["app"]), 0) + 1
    conn.execute("INSERT OR REPLACE INTO kv VALUES('files_by_lib',?)", (json.dumps(fbl),)); sc = library_scores(conn)
    try: hist = json.loads((conn.execute("SELECT v FROM kv WHERE k='scores_history'").fetchone() or ["[]"])[0])
    except Exception: hist = []
    hist = (hist + [dict(ts=datetime.datetime.fromtimestamp(finished).isoformat(timespec="minutes"), scores={k: v["score"] for k, v in sc.items()})])[-180:]
    conn.execute("INSERT OR REPLACE INTO kv VALUES('scores_history',?)", (json.dumps(hist),)); conn.commit(); log("library scores: " + ", ".join(f"{k} {v['score']}" for k, v in sorted(sc.items())))
    write_reports(conn, info); bk = backup_state(conn)
    if bk:   # prove the backup is usable: open it read-only, integrity-check it, count what is inside
        try:
            b_ = sqlite3.connect(f"file:{bk}?mode=ro", uri=True); ic_ = b_.execute("PRAGMA integrity_check").fetchone()[0]; nf_ = b_.execute("SELECT count(*) FROM finding").fetchone()[0]; b_.close()
            conn.execute("INSERT OR REPLACE INTO kv(k,v) VALUES('backup_last',?)", (json.dumps(dict(ts=datetime.datetime.now().isoformat(timespec="minutes"), file=os.path.basename(bk), ok=ic_ == "ok", integrity=ic_[:80], findings=nf_, mb=round(os.path.getsize(bk) / 1e6, 1))),)); conn.commit()
            log(f"backup: {os.path.basename(bk)} integrity={ic_} findings={nf_}")
        except Exception as e: log("backup proof:", repr(e))
    if bk: log(f"state backup: {bk}")
    notable = [n for n in new if SEV_RANK.get(n[0], 0) >= SEV_RANK.get(NTFY_MIN_SEV, 1)]
    if SCHEDULED_RUN.get("flag"):
        SCHEDULED_RUN["flag"] = False
        try:
            told_ = _kv(conn, "night_loss_told", {}).get("ts")   # QA r7 L1: a loss goes out in one morning message, not again in the next
            t_ = today_summary(conn, started - 26 * 3600, loss_since=float(told_) + 1 if isinstance(told_, (int, float)) else None); t_["log_line"] = log_kinds_line(log_kinds_view(conn)); dd_ = dedupearr_digest(); body_ = digest_join(digest_text(t_), dd_) + f"\n{REPORT_URL.rsplit('/', 1)[0]}/"
            ntfy(f"Auditarr daily: {need_count(t_['needs'])} need you · {sum(t_['did'].values())} fixes overnight" + (f" · {dd_['reclaim_h']} to get back" if dd_ and dd_["reclaim_h"] else ""), body_,
                 "high" if any(x["sev"] in ("high", "critical") for x in t_["needs"]) or (dd_ and dd_["high"]) else "default")
            conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('night_loss_told', ?)", (json.dumps({"ts": started}),)); conn.commit()
        except Exception as e: log("digest:", repr(e))
    elif notable or regrabs or regrab_outcomes or (dedupes and cfg("DEDUPE", DEDUPE) == "on"):
        notable.sort(key=lambda n: -SEV_RANK.get(n[0], 0)); lines = [f"[{s}] {c}: {l} - {d}"[:160] for s, c, l, d in notable[:12]]
        if len(notable) > 12: lines.append(f"... and {len(notable)-12} more")
        if regrabs: lines.append(f"re-grabbed {regrabs} file(s) - see Actions in the report")
        lines += [f"re-grab result: {o}"[:200] for o in regrab_outcomes[:6]]
        if dedupes and cfg("DEDUPE", DEDUPE) == "on": lines.append(f"quarantined {dedupes} duplicate file(s) - restorable for {TRASH_DAYS_DEDUPE} days")
        if issue: lines.append(f"Paperclip issue {issue} filed")
        lines.append(REPORT_URL)
        ntfy(f"media-audit: {len(notable)} new finding(s), {active} active", "\n".join(lines), "high" if any(n[0] == "critical" for n in notable) else "default")
    log(f"run done in {info['duration_s']}s: files={len(items)} probed={probed} active={active} new={len(new)} resolved={resolved} rescans={rescans} dedupes={dedupes} regrabs={regrabs} regrab_checks={len(regrab_outcomes)} subtags={subtags} plex_refreshed={plex_refreshed} purged={purged} issue={issue}")
    progress("done", f"files={len(items)} probed={probed} active={active} new={len(new)} resolved={resolved} rescans={rescans} dedupes={dedupes} regrabs={regrabs} trash={info['trash']['files']} files/{info['trash']['gb']} GB", len(items), len(items))
    OVR.clear(); refresh_globals()
    conn.close()
    threading.Thread(target=run_selftest, daemon=True).start()   # nightly self-test right after the audit


# ---------- on-demand helpers for the UI API ----------
def last_run_info(conn):
    row = conn.execute("SELECT v FROM kv WHERE k='last_run_info'").fetchone()
    return json.loads(row[0]) if row else dict(files=0, probed=0, new=0, resolved=0, finished="", trash={})
def refresh_reports(conn):
    try: write_reports(conn, last_run_info(conn))
    except Exception as e: log("refresh_reports:", repr(e))
def arr_file_info(apps, app, fid, path=None):
    """Everything an action needs about one arr file, fetched live. Falls back to a path lookup when the file id is stale
    (the arr replaced/re-imported the file since the last audit)."""
    base, key, kind = apps[app]
    def by_id():
        if kind == "series":
            f = api(base, key, f"episodefile/{fid}"); return f, f["seriesId"]
        f = api(base, key, f"moviefile/{fid}"); return f, f["movieId"]
    try: f, pid = by_id()
    except urllib.error.HTTPError as e:
        if e.code != 404 or not path: raise
        f = pid = None; np = os.path.normpath(path)
        if kind == "series":
            for srs in api(base, key, "series"):
                if srs.get("path") and np.startswith(os.path.normpath(srs["path"]) + os.sep):
                    pid = srs["id"]; f = next((x for x in api(base, key, f"episodefile?seriesId={pid}") if os.path.normpath(x.get("path", "")) == np), None); break
        else:
            for mv in api(base, key, "movie"):
                if mv.get("path") and np.startswith(os.path.normpath(mv["path"]) + os.sep):
                    pid = mv["id"]; f = next((x for x in api(base, key, f"moviefile?movieId={pid}") if os.path.normpath(x.get("path", "")) == np), None); break
        if not f: raise LookupError("the arr no longer has this file (replaced or removed since the last audit) - run the audit again to refresh")
    if kind == "series":
        srs = api(base, key, f"series/{pid}"); all_eps = api(base, key, f"episode?seriesId={pid}")
        eps = eps_for_file(f, {f["id"]: [e for e in all_eps if e.get("episodeFileId") == f["id"]]}, all_eps)
        return dict(app=app, kind=kind, fid=f["id"], parent_id=pid, path=f.get("path"), ep_ids=[e["id"] for e in eps], title=srs["title"],
                    orig=canon(LANG_NAME.get((srs.get("originalLanguage") or {}).get("name"), "")), monitored=srs.get("monitored"))
    mv = api(base, key, f"movie/{pid}")
    return dict(app=app, kind=kind, fid=f["id"], parent_id=pid, path=f.get("path"), ep_ids=[], title=mv["title"],
                orig=canon(LANG_NAME.get((mv.get("originalLanguage") or {}).get("name"), "")), monitored=mv.get("monitored"))
def rescan_for_path(apps, path):
    """Find which series/movie owns `path` and ask its arr to rescan it. Returns description."""
    for app, (base, key, kind) in apps.items():
        try:
            if kind == "series":
                for s in api(base, key, "series"):
                    if s.get("path") and os.path.normpath(path).startswith(os.path.normpath(s["path"]) + os.sep):
                        r = api(base, key, "command", "POST", {"name": "RescanSeries", "seriesId": s["id"]}, timeout=60); return f"{app} RescanSeries {s['title']} (cmd {(r or {}).get('id')})"
            else:
                for m in api(base, key, "movie"):
                    if m.get("path") and os.path.normpath(path).startswith(os.path.normpath(m["path"]) + os.sep):
                        r = api(base, key, "command", "POST", {"name": "RescanMovie", "movieId": m["id"]}, timeout=60); return f"{app} RescanMovie {m['title']} (cmd {(r or {}).get('id')})"
        except Exception as e: log("rescan_for_path:", app, repr(e))
    return "no arr owns this path"
def arr_lists_path(apps, path):
    """#41: which arr now lists `path` as one of its files ('sonarr', ...), or None. Asks only the series/movie whose folder holds it."""
    n = os.path.normpath(path)
    for app, (base, key, kind) in apps.items():
        try:
            if kind == "series":
                for s in api(base, key, "series"):
                    if s.get("path") and n.startswith(os.path.normpath(s["path"]) + os.sep):
                        if any(os.path.normpath(f.get("path") or "") == n for f in api(base, key, f"episodefile?seriesId={s['id']}") or []): return app
            else:
                for m in api(base, key, "movie"):
                    if m.get("path") and n.startswith(os.path.normpath(m["path"]) + os.sep):
                        if os.path.normpath(((m.get("movieFile") or {}).get("path")) or "") == n: return app
        except Exception as e: log("arr_lists_path:", app, repr(e))
    return None
def finding_row(conn, fid):
    r = conn.execute("SELECT id,app,fid,check_code,severity,label,path,detail FROM finding WHERE id=?", (fid,)).fetchone()
    return dict(zip(("id", "app", "fid", "check", "severity", "label", "path", "detail"), r)) if r else None
def mark_working(conn, what, path=None, app=None, afid=None, codes=("NO_SUBS", "UND_AUDIO_NO_SUBS")):
    """Flag open findings as 'being worked on' (prefix in detail): they leave Needs-you and lose their buttons until the job reports back."""
    pre = f"[working: {what} {datetime.datetime.now():%H:%M}] || "; q = f"UPDATE finding SET detail = ? || detail WHERE resolved_at IS NULL AND detail NOT LIKE '[working:%' AND check_code IN ({','.join('?' * len(codes))})"; args = [pre, *codes]
    if path: q += " AND path=?"; args.append(path)
    if app is not None: q += " AND app=?"; args.append(app)
    if afid is not None: q += " AND fid=?"; args.append(afid)
    n = conn.execute(q, args).rowcount; conn.commit(); return n
def clear_working(conn, path=None, app=None, afid=None):
    """Remove the 'being worked on' flag (the job failed or gave up); the row returns to normal."""
    q = "SELECT id, detail FROM finding WHERE resolved_at IS NULL AND detail LIKE '[working:%'"; args = []
    if path: q += " AND path=?"; args.append(path)
    if app is not None: q += " AND app=?"; args.append(app)
    if afid is not None: q += " AND fid=?"; args.append(afid)
    rows = conn.execute(q, args).fetchall()
    for fid_, d_ in rows: conn.execute("UPDATE finding SET detail=? WHERE id=?", (d_.split("] || ", 1)[1] if "] || " in d_ else d_, fid_))
    if rows: conn.commit()
    return len(rows)
JOB_MADE = {"SUBS_OUT_OF_SYNC"}   # findings a background check makes (subtitle timing), never the audit's own checks
# Who makes each kind of row, and so which blanket clean-up may close it (2026-11-13, lesson of #46). A fix or the row's own check always may.
#   "check": the per-file checks in check()        -> closed by the end-of-audit clean-up, the import re-check, or the file being gone
#   "audit": made only by a whole audit run         -> the end-of-audit clean-up, or the file being gone (an import re-check never looks at it)
#   "job":   made by a background check (JOB_MADE)  -> only when the file is gone or replaced
ROW_MAKER = {**{c: "check" for c in ("AUDIO_OFFSET", "BAD_DURATION_HEADER", "CORRUPT_HEADER", "DUB_NOT_WANTED", "DUB_ONLY", "INTERLACED", "MISSING_FILE", "NO_AUDIO", "NO_SUBS",
                                     "NO_VIDEO", "RES_MISLABELED", "RUNTIME_DISAGREE", "RUNTIME_LONG", "RUNTIME_SHORT", "SAMPLE_FILE", "TITLE_MISMATCH", "TRUEHD_ONLY",
                                     "UND_AUDIO_NO_SUBS", "WRONG_LANGUAGE", "ZERO_SIZE", "MP4_IN_MKV", "CONTAINER_MISNAMED", "HI10P", "AV1", "DV_PROFILE5", "DV_PROFILE7")},
             **{c: "audit" for c in ("PLEX_MISSING", "FILE_GONE", "MISSING_EPISODE", "MISSING_MOVIE", "MISSING_SCENE", "ORPHAN_FILE", "DUPLICATE_VIDEO", "DOWNLOAD_STUCK", "IMPORT_STUCK", "INDEXER_DOWN")},
             **{c: "job" for c in JOB_MADE}}
TODAY_ONLY = {"HEALTH", "JOBFAIL", "SELFTEST", "SPACE", "TRASH", "UNFOUND", "GAVEUP", "NIGHT_LOSS", "RECYCLE_BIN"}   # notices on the Today page, never rows in the finding table
SWEEPS = {"check": {"audit", "import", "gone"}, "audit": {"audit", "gone"}}
def sweep_may_close(sweep, code, f_path=None, cur_path=None):
    """May the blanket clean-up `sweep` ('audit' | 'import' | 'gone') close an open row of kind `code`? An unknown kind is never closed by a sweep."""
    maker = ROW_MAKER.get(code)
    if maker == "job": return not kept_for_its_job(code, f_path, cur_path)
    return maker is not None and sweep in SWEEPS[maker]
def kept_for_its_job(code, f_path, cur_path):
    """2026-11-13: every audit closed every 'Subtitles out of sync' row, because the audit never makes one itself. Such a row stays open until its
    own check, a fix, or a new file (another path) closes it."""
    return code in JOB_MADE and bool(f_path) and os.path.normpath(f_path) == os.path.normpath(cur_path or "") and os.path.exists(f_path)
def recheck_swept_timing(conn, now=None):
    """One time: the timing rows the audit closed by mistake get a fresh timing check (three short samples, read-only). It reopens the ones
    still out of sync. Returns how many were queued."""
    if conn.execute("SELECT 1 FROM kv WHERE k='swept_timing_recheck_v1'").fetchone(): return 0
    now = now or time.time(); runs = {round(r[0], 3) for r in conn.execute("SELECT started FROM run WHERE started > ?", (now - 14 * 86400,))}; n = 0; done = set()
    for app, afid, label, path, res in conn.execute("SELECT app, fid, label, path, resolved_at FROM finding WHERE check_code='SUBS_OUT_OF_SYNC' AND resolved_at > ? ORDER BY resolved_at DESC", (now - 14 * 86400,)).fetchall():
        if round(res, 3) not in runs or (app, afid) in done or not path or not os.path.exists(path): continue
        if conn.execute("SELECT 1 FROM finding WHERE check_code='SUBS_OUT_OF_SYNC' AND app=? AND fid=? AND resolved_at IS NULL", (app, afid)).fetchone(): continue
        done.add((app, afid)); enqueue(dict(type="subsync", fid=afid, app=app, path=path, label=label, actor="re-check: closed by mistake by an audit", prio=6)); n += 1
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('swept_timing_recheck_v1', ?)", (str(n),)); conn.commit()
    if n: log(f"subtitle timing: {n} row(s) an audit closed by mistake get a fresh check")
    return n
def upsert_finding(conn, fidh, app, fid, code, sev, label, path, detail, started, count_run=False):
    """Write a finding a check just produced. -> 'new' | 'kept' | 'skipped'. A finding resolved at or after `started` was fixed while this check
    was running (a button pressed mid-audit): the check's older view must not re-open it - the next check decides."""
    row = conn.execute("SELECT first_seen, resolved_at FROM finding WHERE id=?", (fidh,)).fetchone()
    if row and row[1] is not None and float(row[1]) >= float(started) - 1: return "skipped"
    detail, sev = with_verdict(conn, fidh, code, sev, path, detail)   # H4: the fresh detail would drop the content check's verdict; it is put back while the file is the same
    fix_looked_again(conn, code, path, detail, started)   # #49: the first look after a fix button
    if row is None or row[1] is not None:
        conn.execute("INSERT OR REPLACE INTO finding(id,app,fid,check_code,severity,label,path,detail,first_seen,last_seen,resolved_at,notified,seen_runs,handed_off) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,0,1,0)", (fidh, app, fid, code, sev, label, path, detail, started, started)); return "new"
    conn.execute(f"UPDATE finding SET last_seen=?, detail=?, severity=?, label=?, path=?{', seen_runs=seen_runs+1' if count_run else ''} WHERE id=?", (started, detail, sev, label, path, fidh)); return "kept"
def resolve_finding(conn, fid, note=None):
    conn.execute("UPDATE finding SET resolved_at=? WHERE id=?", (time.time(), fid)); conn.commit()
IGNORE_SHOW_MAX = 300   # characters of a title in an ignore rule sent by the page
def add_ignore_rule(line):
    line = " ".join(line.splitlines())   # QA r4 L8: one rule is one line, whatever a title or a request carries
    line = line.strip(); cut = line.find(" #"); key = (line[:cut] if cut >= 0 else line).strip()   # comment after the rule; plain split, no regex on user text
    if os.path.exists(IGNORE_FILE) and any(re.split(r"(?:^|\s+)#", l.strip(), maxsplit=1)[0].strip() == key for l in open(IGNORE_FILE)): return   # already there
    lead = "\n" if os.path.exists(IGNORE_FILE) and os.path.getsize(IGNORE_FILE) and open(IGNORE_FILE, "rb").read()[-1:] not in (b"\n", b"\r") else ""   # a file saved without a last newline: the rule must not glue onto its last line
    with open(IGNORE_FILE, "a") as f: f.write(lead + line.rstrip() + "\n")
def ui_ignore(conn, body, actor):
    """{id} -> silence this finding; {code, show} -> silence that check for every title starting with show."""
    if body.get("code") and not body.get("id"):   # QA r4 L8: what is written to ignore.txt is a check that exists and a title on one line
        body = dict(body, code=body["code"].strip().upper())
        if body["code"] not in CHECK_NAMES: return 400, {"error": "There is no check with that code. Nothing was written."}
        show_ = body.get("show") or ""
        if len(show_) > IGNORE_SHOW_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in show_): return 400, {"error": f"The title must be one line of at most {IGNORE_SHOW_MAX} characters. Nothing was written."}
    if body.get("id"):
        f = finding_row(conn, body["id"])
        if not f: return 404, {"error": "finding not found"}
        add_ignore_rule(f"{f['id']}   # {f['check']} {f['label']}"); resolve_finding(conn, f["id"])
        record_action(conn, "on", "ignore", f["app"], f["id"], f["label"], f"{f['check']} silenced by {actor}", "ignore.txt"); n = 1
    elif body.get("code") and body.get("show"):
        pat = "^" + re.escape(body["show"]); add_ignore_rule(f"{body['code'].upper()}: {pat}")
        ids = [r[0] for r in conn.execute("SELECT id FROM finding WHERE resolved_at IS NULL AND check_code=? AND label LIKE ?", (body["code"].upper(), body["show"] + "%"))]
        for i in ids: resolve_finding(conn, i)
        record_action(conn, "on", "ignore", "ui", body["code"], body["show"], f"{body['code']} silenced for show by {actor}", f"{len(ids)} findings"); n = len(ids)
    elif body.get("code") and body["code"].upper() in CHECK_SWITCH:   # H5: a check about apps, not titles: 'everywhere' is its setting, which Settings shows and can turn back on
        code_ = body["code"].upper(); key = CHECK_SWITCH[code_]
        ids = [r[0] for r in conn.execute("SELECT id FROM finding WHERE resolved_at IS NULL AND check_code=?", (code_,))]
        for i in ids: resolve_finding(conn, i)
        record_action(conn, "on", "ignore", "ui", code_, "every app", f"{code_} switched off by {actor} ({key} = off)", f"{len(ids)} findings")
        st, obj = ui_settings_post(conn, {"set": {key: "off"}}, actor)   # also refreshes the reports
        return (200, {"ok": True, "silenced": len(ids), "setting": key, "note": f'The "{CHECK_NAMES.get(code_, code_)}" check is off for every app now. Settings can turn it back on.'}) if st == 200 else (st, obj)
    elif body.get("code"):   # whole check, every title
        add_ignore_rule(f"{body['code'].upper()}   # every title, silenced via UI")
        ids = [r[0] for r in conn.execute("SELECT id FROM finding WHERE resolved_at IS NULL AND check_code=?", (body["code"].upper(),))]
        for i in ids: resolve_finding(conn, i)
        record_action(conn, "on", "ignore", "ui", body["code"], "every title", f"{body['code']} silenced everywhere by {actor}", f"{len(ids)} findings"); n = len(ids)
    else: return 400, {"error": "need id or code+show"}
    refresh_reports(conn); return 200, {"ok": True, "silenced": n}
def accept_language(conn, apps, app, info, lang, label_, actor):
    """Tag the title audit-lang-<lang> in its arr and clear the language findings of that title. Shared by the accept-language button and the nightly pass."""
    base, key, kind = apps[app]; tagl = f"audit-lang-{lang}"
    tag = next((t for t in api(base, key, "tag") if t["label"].lower() == tagl), None) or api(base, key, "tag", "POST", {"label": tagl})
    ed = {"tags": [tag["id"]], "applyTags": "add"}; ed["seriesIds" if kind == "series" else "movieIds"] = [info["parent_id"]]
    api(base, key, "series/editor" if kind == "series" else "movie/editor", "PUT", ed)
    show = label_.rsplit(" S", 1)[0] if kind == "series" else label_
    ids = [r[0] for r in conn.execute("SELECT id FROM finding WHERE resolved_at IS NULL AND app=? AND check_code IN ('WRONG_LANGUAGE','DUB_NOT_WANTED','DUB_ONLY') AND label LIKE ?", (app, show + "%"))]
    for i in ids: resolve_finding(conn, i)
    record_action(conn, "on", "acceptlang", app, info["parent_id"], show, f"tag {tagl} added in {app} by {actor}", f"{len(ids)} finding(s) cleared; future files with {lang} audio are accepted (DUB_NOT_WANTED if a file lacks it)")
    return tagl, show, len(ids)
def do_auto_acceptlang(conn, apps, plan=None):
    """Low WRONG_LANGUAGE where every file of the season agrees on one language: the arr's metadata is wrong, not the files - tag the title like the accept-language button does."""
    mode = gate(setting("AUTO_ACCEPTLANG"), "AUTO_ACCEPTLANG")
    if mode == "off" or not apps: return 0
    done = set(); n = 0; mn = int(setting("AUTO_ACCEPTLANG_MIN_FILES"))
    for fid_, app_, afid_, label_, path_, detail_ in conn.execute("SELECT id, app, fid, label, path, detail FROM finding WHERE resolved_at IS NULL AND check_code='WRONG_LANGUAGE' AND severity='low' AND app IN ('sonarr','radarr') ORDER BY label").fetchall():
        m = re.search(r"audio=\['(\w{3})'\] .*?100% of this season's (\d+) files are \['(\w{3})'\]", detail_ or "")
        if not m or m.group(1) != m.group(3) or int(m.group(2)) < mn or app_ not in apps: continue
        show = label_.rsplit(" S", 1)[0] if apps[app_][2] == "series" else label_
        if (app_, show) in done: continue
        done.add((app_, show))
        if plan is not None: plan.append(dict(label=show, why=f"whole season is {lang_word(m.group(1))} - accept it for the show")); n += 1; continue
        if mode == "dryrun": record_action(conn, "dryrun", "acceptlang", app_, afid_, show, f"would tag audit-lang-{m.group(1)} (the whole season is {m.group(1)})", "dryrun"); n += 1; continue
        try: accept_language(conn, apps, app_, arr_file_info(apps, app_, afid_, path_), m.group(1), label_, "nightly"); n += 1
        except Exception as e: log("auto-acceptlang:", show, repr(e))
    if n and plan is None: log(f"auto-acceptlang: {n} title(s) {'would be ' if mode == 'dryrun' else ''}tagged - whole seasons in one language")
    return n
def do_auto_whisper(conn, apps, plan=None):
    """Bazarr has had its chance: queue AI subtitles for no-subtitle findings older than AUTO_WHISPER_DAYS (same job the per-row button starts)."""
    mode = gate(setting("AUTO_WHISPER"), "AUTO_WHISPER")
    if mode == "off" or not apps or not bazarr_conf()[1]: return 0
    mx = int(setting("AUTO_WHISPER_MAX")); days = float(setting("AUTO_WHISPER_DAYS")); now = time.time(); n = 0
    recent = {l for (l,) in conn.execute("SELECT label FROM action WHERE kind='whisper' AND ts > ?", (now - 86400,))}   # at most one try a day per title; failures follow the shared back-off (#40)
    up_ = upcoming_set(conn); rows_ = conn.execute("SELECT id, app, fid, label, path, detail FROM finding WHERE resolved_at IS NULL AND check_code IN ('NO_SUBS','UND_AUDIO_NO_SUBS') AND app IN ('sonarr','radarr') AND first_seen < ? ORDER BY first_seen", (now - days * 86400,)).fetchall()
    rows_.sort(key=lambda r_: 0 if (r_[1], r_[2]) in up_ else 1)   # F2: subtitles for what is about to be watched come first
    for fid_, app_, afid_, label_, path_, detail_ in rows_:
        if n >= mx: break
        if label_ in recent or app_ not in apps or "not in Bazarr wanted list" in (detail_ or "") or fix_wait(conn, "whisper", path_ or ""): continue   # not wanted = language-profile problem, Whisper cannot land it
        try: info = arr_file_info(apps, app_, afid_, path_)
        except Exception: continue
        if plan is not None: plan.append(dict(label=label_, why="Bazarr found nothing for days - make AI subtitles")); n += 1; continue
        if mode == "dryrun": record_action(conn, "dryrun", "whisper", app_, afid_, label_, "would queue AI subtitles (Bazarr found nothing)", "dryrun"); n += 1; continue
        job = dict(type="whisper", kind=info["kind"], app=app_, label=label_, path=info["path"], actor="nightly", subs0={})   # H8: a no-subtitles row - any subtitles there when it runs arrived since
        if info["kind"] == "series":
            if not info["ep_ids"]: continue
            job.update(seriesid=info["parent_id"], episodeid=info["ep_ids"][0])
        else: job.update(radarrid=info["parent_id"])
        enqueue(job); n += 1
    if n and plan is None: log(f"auto-whisper: {n} AI-subtitle job(s) {'would be ' if mode == 'dryrun' else ''}queued - Bazarr found nothing for {days:g}+ days")
    return n
def queue_nightly_verify(conn, apps, items):
    """Nightly (AUTO_VERIFY): queue content checks for runtime/title rows, at most AUTO_VERIFY_MAX. Returns how many were queued."""
    if gate(setting("AUTO_VERIFY"), "AUTO_VERIFY") != "on" or not apps: return 0
    up_ = upcoming_set(conn); cand_ = verify_candidates(conn); n = 0   # H4: none that already has a verdict on the file that is there now
    cand_.sort(key=lambda r_: 0 if (r_[1], r_[2]) in up_ else 1)   # F2: what is about to be watched gets checked first
    for fid_, app_, afid_, label_, path_, _code in cand_[:int(setting("AUTO_VERIFY_MAX"))]:
        if fid_ in {json.loads(r[0]).get("finding") for r in conn.execute("SELECT job FROM jobs WHERE status IN ('queued','running')")}: continue
        it_ = next((x for x in items if x["app"] == app_ and x["fid"] == afid_), None)
        if not it_ or (it_.get("kind") == "series" and not it_.get("ep_ids")) or not it_.get("path") or it_.get("missing"): continue   # a movie has no episode list; the check reads the movie by its id
        if fix_wait(conn, "verify", it_["path"], it_.get("mtime")): continue   # #98: a check that ran out of time waits 1, then 3, then 7 days; never every night
        enqueue(dict(type="verify", finding=fid_, app=app_, fid=afid_, path=it_["path"], parent_id=it_["parent_id"], ep_ids=it_["ep_ids"], label=label_, actor="nightly")); n += 1
    return n
def plan_tonight(conn):
    """What the next nightly run would do on its own, from the current findings - the same selection code the night uses, nothing executed."""
    apps = arr_apps(); now = time.time(); out = {"gates": {k: setting(k) for k in ("REMEDIATE", "AUTO_WHISPER", "AUTO_ACCEPTLANG", "AUTO_FIXHEADER", "AUTO_VERIFY", "DEDUPE")}}
    w = []; do_auto_whisper(conn, apps, plan=w); out["ai_subtitles"] = w
    sc = []; do_auto_subsync(conn, apps, None, plan=sc); out["sync_checks"] = sc
    al = []; do_auto_audiolang(conn, plan=al); out["audio_lang"] = al
    a = []; do_auto_acceptlang(conn, apps, plan=a); out["accept_language"] = a
    out["fix_headers"] = [dict(label=l, why="repair the wrong time bar") for (l,) in conn.execute("SELECT label FROM finding WHERE resolved_at IS NULL AND check_code='BAD_DURATION_HEADER' ORDER BY first_seen LIMIT 10")] if gate(setting("AUTO_FIXHEADER"), "AUTO_FIXHEADER") != "off" else []
    out["verify"] = [dict(label=l, why=f"check it is the right {'movie' if a_ == 'radarr' else 'episode'} ({check_name(c)})") for _id, a_, _fid, l, p_, c in verify_candidates(conn)
                     if not fix_wait(conn, "verify", p_ or "")][:int(setting("AUTO_VERIFY_MAX"))] if gate(setting("AUTO_VERIFY"), "AUTO_VERIFY") == "on" else []   # #98: a check waiting after running out of time is not planned; H4: nor one with a verdict
    rg = []
    if gate(setting("REMEDIATE"), "REMEDIATE") != "off":
        allowed = set(setting("REMEDIATE_CHECKS").split(",")); min_age = float(setting("REMEDIATE_MIN_AGE_HOURS")); min_runs = int(setting("REMEDIATE_MIN_RUNS"))
        prior = {(a_, l_) for a_, l_ in conn.execute("SELECT app, label FROM regrab WHERE status='same_defect' OR ts > ?", (now - 30 * 86400,))}
        for app_, label_, code_, fs_, runs_ in conn.execute("SELECT app, label, check_code, first_seen, seen_runs FROM finding WHERE resolved_at IS NULL AND severity IN ('high','critical')"):
            if code_ in allowed and app_ in REMEDIATE_APPS and (now - fs_) >= min_age * 3600 and (runs_ or 1) >= min_runs and (app_, label_) not in prior: rg.append(dict(label=label_, why=f"{check_name(code_)} - download a better copy"))
    out["regrab"] = rg[:int(setting("REMEDIATE_MAX"))]; out["regrab_mode"] = setting("REMEDIATE")
    return out
def _probe(url, headers=None, timeout=8):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(); ct = r.headers.get("Content-Type") or ""
        return json.loads(raw) if "json" in ct or raw[:1] in b"{[" else raw.decode("utf-8", "replace")
SERVICE_NAMES = {"sonarr": "Sonarr", "radarr": "Radarr", "whisparr": "Whisparr", "sportarr": "Sportarr", "bazarr": "Bazarr", "plex": "Plex", "prowlarr": "Prowlarr", "whisper": "Whisper"}
KEY_PLACE = {"plex": "Plex Web → open any item → ⋯ → Get info → View XML; the X-Plex-Token is at the end of that page's address.", "bazarr": "Bazarr → Settings → General → Security → API Key."}
def plain_error(kind, e):
    """U15: turn an exception from talking to a service into (what happened, what to do), in plain words."""
    name = SERVICE_NAMES.get(kind, kind); where = KEY_PLACE.get(kind, f"{name} → Settings → General → Security → API Key.")
    if isinstance(e, NotThatApp): return f"The address answers, but not as {name}.", f"Check the port, and whether another app or a sign-in page sits at this address. Open it in your browser: it should show {name}."
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (401, 403): return (f"{name} rejected the key." if kind != "plex" else "Plex rejected the token."), f"Copy it again from {where} Paste it here and press Test."
        if e.code == 404: return f"The address answers, but not as {name}.", f"Check the port, and whether {name} runs under a URL base (for example http://host:8989/sonarr)."
        if e.code >= 500: return f"{name} answered with a server error ({e.code}).", f"Open {name} in your browser. If it works there, try again in a minute."
        return f"{name} answered HTTP {e.code}.", "Check the address and the key."
    if isinstance(e, urllib.error.URLError):
        r = getattr(e, "reason", e); rs = str(r).lower()
        if "refused" in rs: return "Nothing is listening at that address.", "Check host and port. From inside Docker, 'localhost' is the Auditarr container itself: use the server's IP, or the container name when both are on the same Docker network."
        if "name or service" in rs or "nodename" in rs or "getaddrinfo" in rs or "not known" in rs: return "That host name cannot be found.", "Use the IP address, or the container name if both run on the same Docker network."
        if "timed out" in rs or isinstance(r, TimeoutError): return "That address did not answer in time.", "A firewall, a VLAN, or the wrong port. Try opening the address in a browser from this server."
        if "certificate" in rs or "ssl" in rs: return "The https certificate is not trusted here.", "Use http:// on your own network, or the exact https name that is on the certificate."
        if "no route" in rs or "unreachable" in rs: return "No route to that address.", "Is it on another VLAN or a Docker network Auditarr is not part of?"
        return "Cannot connect to that address.", "Check the address, and that the service is running."
    if isinstance(e, TimeoutError) or type(e).__name__ == "timeout": return "That address did not answer in time.", "A firewall, a VLAN, or the wrong port."
    if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError): return "That address or key cannot be used as typed.", "Write the address like http://192.168.1.10:8989, and paste the key as one line with nothing around it."
    return f"Unexpected answer from {name}.", f"Open {name} in your browser at that address. If it works there, check the port and the key, then press Test again."
def discover_services(extra=None):
    """U14 setup auto-discovery: look for Sonarr, Radarr, Whisparr, Bazarr and Plex on the Docker network and the LAN, and say whether a key was found in mounted config files."""
    ports = {"sonarr": 8989, "radarr": 7878, "whisparr": 6969, "sportarr": 1867, "bazarr": 6767, "plex": 32400, "prowlarr": 9696}
    hosts = []
    if HOST_IP: hosts.append(HOST_IP)
    try:   # the container's default gateway is the Docker host on a bridge network
        for line in open("/proc/net/route").read().splitlines()[1:]:
            f = line.split()
            if f[1] == "00000000" and len(f[2]) == 8: hosts.append(".".join(str(int(f[2][i:i + 2], 16)) for i in (6, 4, 2, 0))); break
    except Exception: pass
    hosts += ["host.docker.internal"]
    cands = []
    for h in dict.fromkeys(hosts):
        for k, p in ports.items(): cands.append((k, f"http://{h}:{p}"))
    for k, p in ports.items(): cands.append((k, f"http://{k}:{p}"))   # compose-style container names
    for u in (extra or []):
        u = u.strip().rstrip("/")
        if u: cands += [(k, u) for k in ports]
    for u in (E("DISCOVER_EXTRA") or "").split(","):
        u = u.strip().rstrip("/")
        if u: cands += [(k, u) for k in ports]
    def fetch(u, accept="*/*"):
        req = urllib.request.Request(u, headers={"User-Agent": "auditarr", "Accept": accept})
        with urllib.request.urlopen(req, timeout=2.5) as r: return r.status, r.read(4096).decode("utf-8", "replace")
    def probe(item):
        kind, base = item
        try:
            if kind == "plex":
                st, body = fetch(f"{base}/identity")
                return dict(kind=kind, url=base) if "MediaContainer" in body and "machineIdentifier" in body else None
            if kind == "bazarr":
                st, body = fetch(f"{base}/")
                return dict(kind=kind, url=base) if re.search(r"<title>\s*Bazarr", body, re.I) else None
            st, body = fetch(f"{base}/ping")
            if '"status"' not in body.lower() and "ok" not in body.lower() and "pong" not in body.lower(): return None   # Sportarr answers "pong"
            st2, html = fetch(f"{base}/")
            m = re.search(r"<title>\s*(Sonarr|Radarr|Whisparr|Sportarr|Prowlarr)", html, re.I); found = (m.group(1).lower() if m else None)
            if found == "sonarr":   # #25: Sportarr is a Sonarr build; a copy whose page still says Sonarr names itself in its instance name (the key in that answer is never kept)
                try:
                    _s, ij = fetch(f"{base}/initialize.json", "application/json")
                    if re.search(r'"instanceName"\s*:\s*"[^"]*sportarr', ij, re.I): found = "sportarr"
                except Exception: pass
            if found and found != kind: return None
            return dict(kind=kind, url=base, sure=bool(m))
        except Exception: return None
    found = {}
    with ThreadPoolExecutor(16) as ex:
        for r in ex.map(probe, cands):
            if r and r["kind"] not in found: found[r["kind"]] = r
    out = []
    for kind, r in found.items():
        if kind in ARR_KINDS: key = bool(conn_value(f"{kind.upper()}_APIKEY")) or (os.path.exists(os.path.join(ARR_DIR, f"{kind}.xml")) and bool(read_key(os.path.join(ARR_DIR, f"{kind}.xml"))))
        elif kind == "bazarr": key = bool(bazarr_conf()[1])
        elif kind == "prowlarr": key = bool(conn_value("PROWLARR_APIKEY")) or (os.path.exists(os.path.join(ARR_DIR, "prowlarr.xml")) and bool(read_key(os.path.join(ARR_DIR, "prowlarr.xml"))))
        else: key = bool(plex_token())
        out.append(dict(kind=kind, name=SERVICE_NAMES[kind], url=r["url"], key_found=bool(key)))
    return dict(found=out, scanned=len(cands), hosts=list(dict.fromkeys(hosts)))
class NotThatApp(Exception):
    """QA r4 L2: the address answered, but what came back is not what this app sends."""
def test_connection(kind, url, key):
    """One real request to a service with the given address and key. Returns what a person needs to know: reachable?, version, root folders and whether this container can see them, and on failure what happened and what to do."""
    if kind == "whisper": return test_whisper(url)   # #150: one or more addresses, no key; an empty box tests the address in use
    url = (url or "").rstrip("/"); out = {"kind": kind, "ok": False}
    if url and kind in SERVICE_NAMES and url.split(":", 1)[0].lower() not in ("http", "https"):   # QA r4 L2: a web address only, never a file on this machine
        out["error"] = "That is not a web address."; out["fix"] = f"Type the address you open {SERVICE_NAMES[kind]} at in your browser. It starts with http:// or https://."; return out
    if not url: out["error"] = "No address yet."; out["fix"] = f"Type the address you open {SERVICE_NAMES.get(kind, kind)} at in your browser, for example http://192.168.1.10:{ {'sonarr': 8989, 'radarr': 7878, 'whisparr': 6969, 'bazarr': 6767, 'plex': 32400}.get(kind, 9696) if kind in SERVICE_NAMES else 80}."; return out
    try:
        if kind in ARR_KINDS:
            if not key: out["error"] = "No API key yet."; out["fix"] = f"Copy it from {KEY_PLACE.get(kind, SERVICE_NAMES[kind] + ' → Settings → General → Security → API Key.')}"; return out
            st = _probe(f"{url}/api/v3/system/status", {"X-Api-Key": key})
            if not isinstance(st, dict): raise NotThatApp()
            out.update(ok=True, version=st.get("version"), name=(st.get("instanceName") if kind == "sportarr" else None) or st.get("appName") or kind)   # Sportarr answers "Sonarr" as appName
            roots = [r.get("path") for r in (_probe(f"{url}/api/v3/rootfolder", {"X-Api-Key": key}) or []) if isinstance(r, dict)]
            out["roots"] = [{"path": r, "visible": bool(r) and os.path.isdir(r)} for r in roots]
        elif kind == "bazarr":
            if not key: out["error"] = "No API key yet."; out["fix"] = f"Copy it from {KEY_PLACE['bazarr']}"; return out
            st = _probe(f"{url}/api/system/status", {"X-API-KEY": key}); d = st.get("data", st) if isinstance(st, dict) else {}
            if not isinstance(d, dict) or not (d.get("bazarr_version") or d.get("version")): raise NotThatApp()   # QA r4 L2: any page that answers 200 is not Bazarr
            out.update(ok=True, version=d.get("bazarr_version") or d.get("version"), name="Bazarr")
        elif kind == "prowlarr":
            if not key: out["error"] = "No API key yet."; out["fix"] = "Copy it from Prowlarr → Settings → General → Security → API Key."; return out
            st = _probe(f"{url}/api/v1/system/status", {"X-Api-Key": key})
            if not isinstance(st, dict): raise NotThatApp()
            out.update(ok=True, version=st.get("version"), name="Prowlarr")
        elif kind == "plex":
            if not key: out["error"] = "No token yet."; out["fix"] = KEY_PLACE["plex"]; return out
            idn = _probe(f"{url}/identity?X-Plex-Token={key}", {"Accept": "application/json"}); mc = idn.get("MediaContainer", {}) if isinstance(idn, dict) else {}
            if not isinstance(mc, dict) or not mc.get("machineIdentifier"): raise NotThatApp()   # QA r4 L2: any page that answers 200 is not Plex
            out.update(ok=True, version=mc.get("version"), name="Plex", machine=mc.get("machineIdentifier"))
            secs = _probe(f"{url}/library/sections?X-Plex-Token={key}", {"Accept": "application/json"}); locs = []
            for sct in (secs.get("MediaContainer", {}).get("Directory", []) if isinstance(secs, dict) else []):
                for l in sct.get("Location", []): locs.append({"section": sct.get("title"), "path": l.get("path"), "visible": os.path.isdir(l.get("path") or ""), "mapped": any(os.path.isdir((l.get("path") or "").replace(b_, a_, 1)) for a_, b_ in _plex_maps() if (l.get("path") or "").startswith(b_))})
            out["locations"] = locs
        else: out["error"] = f"unknown service {kind}"
    except Exception as e: out["error"], out["fix"] = plain_error(kind, e)
    return out
def ui_setup(conn):
    """What the setup page shows: per service where its details come from and whether it answers, which media folders are visible, and whether a first run happened."""
    apps = arr_apps(); bz_url, bz_key = bazarr_conf(); services = []
    for kind in ARR_KINDS + ("bazarr", "plex", "prowlarr"):
        if kind == "bazarr": url, key = bz_url, bz_key
        elif kind == "prowlarr": url, key = prowlarr_conf(); url = url or conn_value("PROWLARR_URL") or ""
        elif kind == "plex": url, key = PLEX_URL, plex_token()
        else: url, key = (apps.get(kind) or (None, None, None))[:2]
        src = "saved in the setup page" if SETTINGS.get(f"{kind.upper()}_URL") or SETTINGS.get(f"{kind.upper()}_APIKEY" if kind != "plex" else "PLEX_TOKEN") else ("container env" if E(f"{kind.upper()}_URL") or E(f"{kind.upper()}_APIKEY") or E("PLEX_TOKEN") else ("mounted config file" if key else "not configured"))
        t = test_connection(kind, url, key) if key else {"kind": kind, "ok": False, "error": "not configured" if kind not in OPTIONAL_ARRS and kind != "prowlarr" else "optional, not configured"}
        t.update(url=url or "", has_key=bool(key), source=src, optional=kind in OPTIONAL_ARRS or kind == "prowlarr"); services.append(t)
    runs = conn.execute("SELECT count(*) FROM run WHERE finished IS NOT NULL").fetchone()[0]
    required_ok = all(x["ok"] for x in services if x["kind"] in ("sonarr", "radarr")) and any(x["ok"] for x in services if x["kind"] in ("sonarr", "radarr"))
    roots = [r for x in services for r in x.get("roots", [])]
    return dict(services=services, first_run_done=runs > 0, runs=runs, trial=trial_last(conn), complete=required_ok and all(r["visible"] for r in roots) if roots else required_ok, orphan_skip=orphan_skip_info(conn), whisper=whisper_info(),
                media_visible=all(r["visible"] for r in roots) if roots else None, roots=roots, data_dir="/data", hint="Mount the folder that holds your media at the same path the arrs use (e.g. -v /mnt/user/media:/data/media), or the audit cannot open the files.")
def hook_token(conn):
    r = conn.execute("SELECT v FROM kv WHERE k='webhook_token'").fetchone()
    if r: return r[0]
    import secrets; t = secrets.token_hex(16); conn.execute("INSERT OR REPLACE INTO kv VALUES('webhook_token',?)", (t,)); conn.commit(); return t
def hook_base():
    """The address Sonarr and Radarr use to reach Auditarr, and where it comes from: HOOK_URL (Setup or the container) > http://HOST_IP:HTTP_PORT
    > PUBLIC_URL > as before. PUBLIC_URL comes last: it is the address people open, often behind a sign-in page the apps cannot pass."""
    v = str(conn_value("HOOK_URL") or "").strip().rstrip("/")
    if v: return v, "HOOK_URL"
    if HOST_IP: return f"http://{HOST_IP}:{HTTP_PORT}", "HOST_IP"
    if E("PUBLIC_URL"): return E("PUBLIC_URL").rstrip("/"), "PUBLIC_URL"
    return f"http://{HOST_IP}:{HTTP_PORT}", "default"
def hook_url(app, conn): return f"{hook_base()[0]}/webhook/{app}?token={hook_token(conn)}"
HOOK_MARK = "auditarr"   # Auditarr's answer to a Test event names it, so the address check can tell it from a sign-in page or another app
HOOK_REACH_TTL = 120; _HOOK_REACH = {}   # hook address -> (checked at, ok, reason): the Setup page stays fast
HOOK_WHY = {
    "redirect": "That address leads to a sign-in page (or somewhere else), so the apps' messages never arrive. Set the hook address to one they can reach directly.",
    "page": "That address answers with a web page (probably a sign-in page) instead of Auditarr, so the apps' messages never arrive. Set the hook address to one they can reach directly.",
    "signin": "That address asks for a sign-in, so the apps' messages never arrive. Set the hook address to one they can reach directly.",
    "other": "Something other than Auditarr answers at that address, so the apps' messages never arrive. Set the hook address to Auditarr's own address and port.",
    "unreachable": "Auditarr could not reach that address itself, so the apps probably cannot either. Set the hook address to one they can reach directly.",
}
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None   # a redirect is the answer to look at, not one to follow
def hook_reach(url, timeout=3):
    """Does the address the apps use really reach Auditarr? Sends it a harmless Test event (what Sonarr's own Test button sends) and accepts only
    Auditarr's own answer. A sign-in proxy in front answers with a redirect or a login page instead; Sonarr's Test passes on that (the login page
    says 200), the Setup page said 'connected', and no import message ever arrived. Cached for two minutes per address. -> (ok, reason)"""
    hit = _HOOK_REACH.get(url)
    if hit and time.time() - hit[0] < HOOK_REACH_TTL: return hit[1], hit[2]
    ok, why = _hook_reach(url, timeout); _HOOK_REACH[url] = (time.time(), ok, why); return ok, why
def _hook_reach(url, timeout):
    req = urllib.request.Request(url, data=json.dumps({"eventType": "Test"}).encode(), method="POST", headers={"Content-Type": "application/json", "User-Agent": "Auditarr hook check"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as r: code, ctype, raw = r.status, r.headers.get("Content-Type") or "", r.read(65536)
    except urllib.error.HTTPError as e:
        code, ctype = e.code, (e.headers.get("Content-Type") if e.headers else "") or ""
        try: raw = e.read(65536)
        except Exception: raw = b""
    except Exception: return False, HOOK_WHY["unreachable"]
    try: j = json.loads(raw)
    except Exception: j = None
    if code == 200 and isinstance(j, dict) and j.get("hook") == HOOK_MARK: return True, ""
    if 300 <= code < 400: return False, HOOK_WHY["redirect"]
    if "html" in ctype.lower() or raw.lstrip()[:1] == b"<": return False, HOOK_WHY["page"]
    if code in (401, 403, 407) and not isinstance(j, dict): return False, HOOK_WHY["signin"]
    return False, HOOK_WHY["other"]
def hook_address(conn):
    """The hook address, where it comes from, the saved HOOK_URL (for the Setup field) and whether it really reaches Auditarr (ok None = not checked:
    the playground's hooks are locked)."""
    base, src = hook_base(); ok, why = (None, "") if SANDBOX else hook_reach(hook_url("sonarr", conn))
    return dict(url=base, source=src, setting=str(conn_value("HOOK_URL") or ""), ok=ok, reason=why)
def hook_status(conn, addr=None):
    """Does each arr have the Auditarr webhook connection, pointing at the right address - and does that address really reach Auditarr?"""
    apps = arr_apps(); out = []; reach = (addr or hook_address(conn))["ok"] if apps else None
    for app, (base, key, kind) in apps.items():
        try:
            mine = [n for n in api(base, key, "notification") or [] if (n.get("name") or "").lower() == "auditarr"]
            url = next((f.get("value") for n in mine for f in n.get("fields", []) if f.get("name") == "url"), None); same = url == hook_url(app, conn)
            out.append(dict(app=app, connected=bool(mine), url_ok=same and reach is not False, same_address=same, reach=reach, url=(url or "").split("?")[0] or None, wants=hook_url(app, conn).split("?")[0]))   # the token stays out of the page
        except Exception as e: out.append(dict(app=app, connected=False, error=repr(e)[:120]))
    return out
def ensure_hook(conn, app):
    """Create (or fix) the 'Auditarr' webhook connection in that arr: on import and on upgrade, POST to /webhook/<app>."""
    apps = arr_apps()
    if app not in apps: return 404, {"error": f"{app} is not connected"}
    base, key, kind = apps[app]; url = hook_url(app, conn)
    body = {"name": "Auditarr", "implementation": "Webhook", "configContract": "WebhookSettings", "onGrab": False, "onDownload": True, "onUpgrade": True, "onRename": False,
            "onHealthIssue": False, "onApplicationUpdate": False, "includeHealthWarnings": False, "tags": [], "fields": [{"name": "url", "value": url}, {"name": "method", "value": 1}, {"name": "username", "value": ""}, {"name": "password", "value": ""}]}
    if kind == "series": body.update(onSeriesDelete=False, onEpisodeFileDelete=False, onEpisodeFileDeleteForUpgrade=False)
    else: body.update(onMovieDelete=False, onMovieFileDelete=False, onMovieFileDeleteForUpgrade=False)
    mine = [n for n in api(base, key, "notification") or [] if (n.get("name") or "").lower() == "auditarr"]
    if mine: body["id"] = mine[0]["id"]; r = api(base, key, f"notification/{mine[0]['id']}", "PUT", body); what = "updated"
    else: r = api(base, key, "notification", "POST", body); what = "created"
    record_action(conn, "on", "hook", app, (r or {}).get("id"), app, f"import hook {what}", url.split("?")[0])
    _HOOK_REACH.pop(url, None); ok_, why_ = hook_reach(url)   # connected is not the same as arriving: say so now (freshly checked), not after weeks of silence
    if not ok_: return 200, {"ok": True, "what": what, "url": url.split("?")[0], "reach": False, "note": f"{app.capitalize()} is connected, but its messages will not arrive yet. {why_}"}
    return 200, {"ok": True, "what": what, "url": url.split("?")[0], "reach": True, "note": f"{app.capitalize()} now tells Auditarr about every import and upgrade; the new file is checked within a minute"}
def whisper_followup(app, afid, path, label, minutes, since=0):
    """F14: a new download had no subtitles; Bazarr has had `minutes` to find some. If it still lists the item as wanted, make AI subtitles now instead of waiting for the nightly rule."""
    conn = db()
    try:
        load_settings(conn)
        if gate(setting("AUTO_WHISPER"), "AUTO_WHISPER") != "on" or READ_ONLY: return
        apps = arr_apps()
        if app not in apps: return
        open_ = conn.execute("SELECT 1 FROM finding WHERE resolved_at IS NULL AND app=? AND fid=? AND check_code IN ('NO_SUBS','UND_AUDIO_NO_SUBS')", (app, afid)).fetchone()
        if not open_: log(f"import follow-up: {label} has subtitles now, nothing to do"); return
        if conn.execute("SELECT 1 FROM action WHERE kind='whisper' AND label=? AND ts > ?", (label, since)).fetchone(): log(f"import follow-up: AI subtitles were already tried for {label} since it arrived"); return
        try: info = arr_file_info(apps, app, afid, path)
        except Exception as e: log("import follow-up:", repr(e)); return
        bz_eps, bz_movs = bazarr_wanted()
        wanted = (info["kind"] == "series" and any(e in bz_eps for e in info["ep_ids"])) or (info["kind"] == "movie" and info["parent_id"] in bz_movs)
        if not wanted: log(f"import follow-up: Bazarr does not want subtitles for {label} (language profile) - leaving it"); return
        job = dict(type="whisper", kind=info["kind"], app=app, label=label, path=info["path"], actor="import follow-up", subs0={})
        if info["kind"] == "series":
            if not info["ep_ids"]: return
            job.update(seriesid=info["parent_id"], episodeid=info["ep_ids"][0])
        else: job.update(radarrid=info["parent_id"])
        enqueue(job); record_action(conn, "on", "import-check", app, afid, label, "AI subtitles queued after import", f"Bazarr still had nothing {minutes} min after the download")
        log(f"import follow-up: AI subtitles queued for {label} (Bazarr found nothing in {minutes} min)")
    except Exception as e: note_error("import follow-up failed:", repr(e))
    finally: conn.close()
# ---------- F31: subtitles first for what people are watching ----------
def plex_watch_items(meta, why):
    """Plex metadata rows (sessions or On Deck) -> what matters for matching: title, show key, season/episode, file paths, who."""
    out = []
    for m in meta or []:
        paths = {os.path.normpath(from_plex(p["file"])) for md in (m.get("Media") or []) for p in (md.get("Part") or []) if p.get("file")}
        who = (m.get("User") or {}).get("title", "")
        if m.get("type") == "episode": out.append(dict(why=why, kind="episode", title=m.get("grandparentTitle") or "", show_rk=str(m.get("grandparentRatingKey") or ""), s=int(m.get("parentIndex") or 0), e=int(m.get("index") or 0), paths=paths, who=who))
        elif m.get("type") == "movie": out.append(dict(why=why, kind="movie", title=m.get("title") or "", show_rk="", s=0, e=0, paths=paths, who=who))
    return out
def watch_targets():
    """What is playing in Plex right now (sessions) and what is next up on people's Home (On Deck)."""
    out = []
    for path, why in (("/status/sessions", "watching"), ("/library/onDeck", "next up")):
        try: out += plex_watch_items((plex_get(path, timeout=20).get("MediaContainer") or {}).get("Metadata") or [], why)
        except Exception as e: log(f"watch priority: {path}: {e!r}")
    return out
def _norm_title(t): return re.sub(r"[^a-z0-9]+", "", re.sub(r"\(\d{4}\)", "", (t or "").lower()))
def watch_matches(targets, rows, ahead=6):
    """rows = open no-subtitle findings (id, app, fid, label, path, detail) -> {(app, fid): (why, label, path, finding id)}.
    A hit is the file itself, the next `ahead` episodes of a show someone is in, or the first 3 of its following season. 'watching' beats 'next up'."""
    out = {}
    for t in targets:
        for fid_, app_, afid_, label_, path_, detail_ in rows:
            key = (app_, afid_); hit = os.path.normpath(path_ or "") in t["paths"]
            if not hit and t["kind"] == "episode":
                m = re.search(r"^(.*?)\s+S(\d+)E(\d+)", label_ or "")
                if m and _norm_title(m.group(1)) == _norm_title(t["title"]):
                    s_, e_ = int(m.group(2)), int(m.group(3)); hit = (s_ == t["s"] and t["e"] <= e_ <= t["e"] + ahead) or (s_ == t["s"] + 1 and e_ <= 3)
            if hit and (key not in out or (t["why"] == "watching" and out[key][0] != "watching")): out[key] = (t["why"], label_, path_, fid_)
    return out
def watch_priority_pass(conn, targets=None, now=None, max_searches=10, max_whispers=5):
    """Every few minutes. For no-subtitle files someone is watching or about to watch: a Bazarr search now, then AI subtitles if Bazarr still has
    nothing WATCH_PRIORITY_MINUTES later - both queued ahead of every other job. Returns (searches queued, AI jobs queued)."""
    load_settings(conn); mode = gate(setting("WATCH_PRIORITY"), "WATCH_PRIORITY")
    if mode == "off" or READ_ONLY or E("JOBS", "on") == "off": return (0, 0)
    now = now or time.time(); mins = int(setting("WATCH_PRIORITY_MINUTES") or 0)
    if targets is None:
        if not plex_token(): return (0, 0)
        targets = watch_targets()
    rows = conn.execute("SELECT id, app, fid, label, path, detail FROM finding WHERE resolved_at IS NULL AND check_code IN ('NO_SUBS','UND_AUDIO_NO_SUBS') AND app IN ('sonarr','radarr') AND detail NOT LIKE '%not in Bazarr wanted list%'").fetchall()
    hits = watch_matches(targets, rows) if targets and rows else {}
    try: st = json.loads((conn.execute("SELECT v FROM kv WHERE k='watch_priority'").fetchone() or ["{}"])[0])
    except Exception: st = {}
    st = {k: v for k, v in st.items() if now - float(v.get("ts", 0)) < 86400}   # a title is remembered for a day, then it may be pushed again
    conn.execute("DELETE FROM upcoming WHERE why='watching'")
    for (app_, afid_), (why, label_, path_, fid_) in hits.items(): conn.execute("INSERT OR REPLACE INTO upcoming(app,fid,label,ts,why) VALUES(?,?,?,?,?)", (app_, afid_, label_, now, why))
    conn.commit()
    searches = whispers = 0; apps = arr_apps() if hits else {}; bz_key = bazarr_conf()[1] if hits else None
    order = sorted(hits.items(), key=lambda kv_: 0 if kv_[1][0] == "watching" else 1)
    for (app_, afid_), (why, label_, path_, fid_) in order:
        k = f"{app_}:{afid_}"; e = st.setdefault(k, dict(ts=now, why=why, searched=0, whisper=0, label=label_))
        if app_ not in apps or not bz_key: continue
        try: info = arr_file_info(apps, app_, afid_, path_)
        except Exception: continue
        if not e["searched"]:
            if searches >= max_searches: continue
            if mode == "dryrun": record_action(conn, "dryrun", "watch-priority", app_, afid_, label_, f"{why} in Plex: would ask Bazarr now", "dryrun"); e["searched"] = now; searches += 1; continue
            enqueue(dict(type="subsearch", prio=1, fid=fid_, app=app_, kind=info["kind"], parent_id=info["parent_id"], ep_ids=info["ep_ids"], path=info["path"], label=label_, actor=f"watch priority ({why})"))
            record_action(conn, "on", "watch-priority", app_, afid_, label_, f"{why} in Plex: Bazarr search now, AI subtitles in {mins} min if it finds nothing", "search queued ahead of the line")
            e["searched"] = now; searches += 1
        elif not e["whisper"] and now - float(e["searched"]) >= mins * 60:
            if whispers >= max_whispers or gate(setting("AUTO_WHISPER"), "AUTO_WHISPER") != "on": continue
            if conn.execute("SELECT 1 FROM action WHERE kind='whisper' AND label=? AND ts > ?", (label_, float(e["searched"]) - 60)).fetchone(): e["whisper"] = now; continue
            bz_eps, bz_movs = bazarr_wanted()
            if not ((info["kind"] == "series" and any(x in bz_eps for x in info["ep_ids"])) or (info["kind"] == "movie" and info["parent_id"] in bz_movs)): e["whisper"] = now; continue
            if mode == "dryrun": record_action(conn, "dryrun", "watch-priority", app_, afid_, label_, f"{why} in Plex: would make AI subtitles", "dryrun"); e["whisper"] = now; whispers += 1; continue
            job = dict(type="whisper", prio=1, kind=info["kind"], app=app_, label=label_, path=info["path"], actor=f"watch priority ({why})", subs0={})
            if info["kind"] == "series":
                if not info["ep_ids"]: continue
                job.update(seriesid=info["parent_id"], episodeid=info["ep_ids"][0])
            else: job.update(radarrid=info["parent_id"])
            enqueue(job); record_action(conn, "on", "watch-priority", app_, afid_, label_, f"{why} in Plex: Bazarr found nothing in {mins} min", "AI subtitles queued ahead of the line"); e["whisper"] = now; whispers += 1
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('watch_priority', ?)", (json.dumps(st),)); conn.commit()
    if hits: refresh_reports(conn)
    if searches or whispers: log(f"watch priority: {len(hits)} title(s) being watched or next up without subtitles - {searches} Bazarr search(es), {whispers} AI-subtitle job(s) queued first")
    return (searches, whispers)
def import_title(app, base, key, msg_id):
    """#147: the title an import message is about, as collect() lists it -> (title id or None, Sportarr event id or None).
    Sonarr, Radarr and Whisparr name the series or movie. Sportarr's message names the event: it fills "series" with the event's id and title
    (series.id = the event id, which its API serves as an episode), so its league, the series collect() lists, is asked from that episode."""
    if app != "sportarr": return msg_id, None
    try: ev = api(base, key, f"episode/{msg_id}")
    except urllib.error.HTTPError as e:
        if e.code == 404: return None, msg_id   # the event is gone from Sportarr since the message: nothing to list
        raise
    league = ev.get("seriesId") if isinstance(ev, dict) else None
    return (league if isinstance(league, int) and not isinstance(league, bool) else None), msg_id
def audit_one(app, parent_id, path, reason, job=None):
    """The import hook: list that one title, probe its new file(s), run the checks, store findings, push if something is seriously wrong.
    path: one file, a list of files of that title (#140: a season pack is one check), or None for every file of the title.
    The few seconds the arr needs to finish renaming are waited in the line (import_settle), not here."""
    paths = {os.path.normpath(p_) for p_ in ([path] if isinstance(path, str) else path or []) if p_}
    if RUN_LOCK.locked(): log(f"import hook: nightly run in progress, {app} {parent_id} will be covered by it"); return
    conn = db()
    try:
        apps = arr_apps()
        if app not in apps: return
        title_id, event_id = import_title(app, apps[app][0], apps[app][1], int(parent_id))
        items, _ = collect({app: apps[app]}, only={(app, title_id)}) if title_id is not None else ([], {})
        if event_id is not None: items = [it for it in items if event_id in (it.get("ep_ids") or [])]   # #147: that event's files (pt1, pt2, ...), never the whole league
        if not items:
            why = "" if event_id is None else " - Sportarr no longer has that event" if title_id is None else " - Sportarr lists no file for that event yet"
            log(f"import hook: nothing listed for {app} {parent_id}{why}; the nightly run covers it"); return
        prev = dict(PROGRESS); probe_all(conn, items)
        for k_, v_ in prev.items(): PROGRESS[k_] = v_
        bz_eps, bz_movs = bazarr_wanted(); rules = load_ignores(); load_hardsub(conn); profile = series_language_profile(items); rt_profile = season_runtime_profile(items); started = time.time(); out = []
        said_ = set()   # QA r7 L9: (file id, check) - the parts of one Sportarr event (pt1, pt2) share one row title, so findings are matched to a file by its id
        named = [it for it in items if paths and os.path.normpath(it.get("path") or "") in paths]   # the files the messages named, as the arr lists them now
        targets = named or items
        for it in targets:
            for code, sev, detail in check(it, bz_eps, bz_movs, profile, rt_profile):
                fidh = hashlib.sha1(f"{app}|{it['fid']}|{code}".encode()).hexdigest()[:16]
                if ignored(rules, code, it["label"], fidh): continue
                upsert_finding(conn, fidh, app, it["fid"], code, sev, it["label"], it["path"], detail, started)
                out.append((sev, code, it["label"], detail)); said_.add((it["fid"], code))
        flush_hardsub(conn)
        for it in targets:   # an import re-check also clears this file's earlier findings that are gone now (a replaced or re-tagged file), instead of leaving them until the night
            still = {c for f_, c in said_ if f_ == it["fid"]}
            for old_id, old_code, old_path in conn.execute("SELECT id, check_code, path FROM finding WHERE resolved_at IS NULL AND app=? AND fid=?", (app, it["fid"])).fetchall():
                if old_code not in still and sweep_may_close("import", old_code, old_path, it.get("path")): resolve_finding(conn, old_id, "cleared by the import re-check")
        conn.commit(); label = targets[0]["label"] if targets else str(parent_id)
        if job is not None and len(targets) > 1: label = f"{targets[0].get('title') or job.get('label') or label} ({len(targets)} files)"   # #140: one line in Actions for the whole pack
        bad = [x for x in out if x[0] in ("high", "critical")]
        record_action(conn, "on", "import-check", app, parent_id, label, f"checked right after import ({reason})", (f"{len(out)} finding(s): " + ", ".join(sorted({check_name(c) for _, c, _, _ in out}))) if out else "clean")
        refresh_reports(conn)
        if bad: ntfy("Auditarr: a new download has a problem", "\n".join(f"{l}: {plain_sentence(c, sv, l, d, app)}" for sv, c, l, d in bad[:4]), "high", "warning", click=page_url("findings"))
        log(f"import hook: {label} -> {len(out)} finding(s), {len(bad)} serious")
        mins = int(setting("AUTO_WHISPER_IMPORT_MINUTES") or 0)   # F14: give Bazarr a short head start, then make AI subtitles the same day
        if mins > 0 and gate(setting("AUTO_WHISPER"), "AUTO_WHISPER") == "on" and any(c in ("NO_SUBS", "UND_AUDIO_NO_SUBS") for _, c, _, _ in out):
            bare = {f_ for f_, c in said_ if c in ("NO_SUBS", "UND_AUDIO_NO_SUBS")}   # QA r7 L9: by file, not by row title
            # #140: each file of a pack that has no subtitles, not only the first one listed. Only files a message named: when none of them is listed
            # (the arr still renaming) the check falls back to every file of the title, and a follow-up for each would queue AI subtitles for the whole show.
            # QA r5 L4: a message that named no file makes the check one of the whole title (paths None). The first file listed is not the imported one,
            # so it gets no follow-up; the files the title's other messages named still do.
            asked = paths or {os.path.normpath(p_) for p_ in (job or {}).get("paths") or [] if p_}
            later = [it for it in items if os.path.normpath(it.get("path") or "") in asked and it["fid"] in bare] if job is not None else targets[:1]
            for it0 in later:
                t_ = threading.Timer(mins * 60, whisper_followup, (app, it0["fid"], it0["path"], it0["label"], mins, time.time())); t_.daemon = True; t_.start()
            if later: log(f"import hook: {label} has no subtitles - AI subtitles in {mins} min unless Bazarr finds some")
            elif paths: log(f"import hook: {label} - the imported file is not listed yet, so no AI subtitles are queued from here; the nightly run covers it")
            else: log(f"import hook: {label} - an import message did not say which file it brought, so no AI subtitles are queued from here for the files without subtitles; the nightly run covers them")
        if job is not None: job["label"] = label; _job_save(job)   # the jobs table then names what was checked and finds its outcome
    except Exception as e: note_error("import hook failed:", repr(e)); return "failed"
    finally: conn.close()
# ---------- #19: try it on one show first ----------
# Before the first whole audit (about 25 minutes per 10,000 files) a new user can have ONE show checked: the same listing, file opening and checks,
# for that show only, done in a couple of minutes. It stores the findings and nothing else: no run is recorded (the first audit is still ahead),
# no finding of another title is closed, nothing on disk or in the arrs is touched, no push is sent.
TRIAL_IDEAL = 20   # episodes: long enough to show something, short enough to be done in about two minutes
def pick_trial_show(shows, want=""):
    """shows = [(app, id, title, files)] -> the one to try, or None. A typed title wins: the exact title, else one that starts with it, else one
    that contains it (case and extra spaces ignored; the shortest such title). With nothing typed: the show closest to TRIAL_IDEAL files."""
    have = [s for s in shows if s[3] and s[3] > 0]; norm = lambda t: " ".join(str(t or "").lower().split()); w = norm(want)
    if not w: return min(have, key=lambda s: (abs(s[3] - TRIAL_IDEAL), norm(s[2]), s[0], s[1]), default=None)
    for test in (lambda t: t == w, lambda t: t.startswith(w), lambda t: w in t):
        hit = sorted((s for s in have if test(norm(s[2]))), key=lambda s: (len(norm(s[2])), norm(s[2]), s[0], s[1]))
        if hit: return hit[0]
    return None
def trial_shows(apps):
    """Every show the series apps list -> [(app, id, title, files)]. Sonarr and friends first; Whisparr only when it is the only one."""
    kinds = [a for a, v in apps.items() if v[2] == "series"]; kinds = [a for a in kinds if a != "whisparr"] or kinds; out = []
    for app in sorted(kinds):
        base, key, _ = apps[app]
        out += [(app, s["id"], s.get("title") or "", int((s.get("statistics") or {}).get("episodeFileCount") or 0)) for s in api(base, key, "series")]
    return out
def try_one_show(app, sid, title, actor):
    """List that one show, open its files, run the checks, store what they find. Progress is reported like a whole audit's."""
    started = time.time(); conn = db()
    try:
        PROGRESS["actions"] = []; PROGRESS["recent"] = []; PROGRESS["trial"] = dict(title=title, state="running")
        progress("listing", f"asking {app.capitalize()} for the files of {title}", 0, 0); PROGRESS["started"] = datetime.datetime.now().isoformat(timespec="seconds")
        apps = arr_apps(); items, _ = collect({app: apps[app]}, only={(app, int(sid))}) if app in apps else ([], {})
        if not items: PROGRESS["trial"] = dict(title=title, state="failed"); progress("failed", f"{app.capitalize()} listed no files for {title}"); return
        probe_all(conn, items)
        bz_eps, bz_movs = bazarr_wanted(); rules = load_ignores(); load_hardsub(conn); profile = series_language_profile(items); rt_profile = season_runtime_profile(items); out = []
        progress("checking", f"running the checks on {title}", 0, len(items))
        for n_it, it in enumerate(items):
            for code, sev, detail in check(it, bz_eps, bz_movs, profile, rt_profile):
                fidh = hashlib.sha1(f"{app}|{it['fid']}|{code}".encode()).hexdigest()[:16]
                if ignored(rules, code, it["label"], fidh): continue
                upsert_finding(conn, fidh, app, it["fid"], code, sev, it["label"], it["path"], detail, started); out.append(code)
                progress(recent=[f"[{sev}] {code}: {it['label']} - {detail}"])
            progress(done=n_it + 1)
        flush_hardsub(conn); conn.commit()
        res = dict(title=title, app=app, files=len(items), findings=len(out), seconds=round(time.time() - started), at=datetime.datetime.now().isoformat(timespec="minutes"), state="done")
        conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('trial_run', ?)", (json.dumps(res),)); conn.commit()
        record_action(conn, "on", "try-one", app, sid, title, f"one show checked before the whole library, started by {actor}", f"{len(items)} file(s) checked, {len(out)} finding(s)" if out else f"{len(items)} file(s) checked, clean")
        refresh_reports(conn); log(f"try on one show: {title} -> {len(items)} file(s), {len(out)} finding(s) in {res['seconds']}s")
        PROGRESS["trial"] = res; progress("done", f"tried on {title}: {len(items)} file(s) checked, {len(out)} finding(s)", len(items), len(items))
    finally: conn.close()
def guarded_try(app, sid, title, actor):
    if not RUN_LOCK.acquire(blocking=False): log("try on one show: an audit is already running"); return
    try: try_one_show(app, sid, title, actor)
    except Exception as e:
        note_error("try on one show failed:", repr(e)); PROGRESS["trial"] = dict(title=title, state="failed"); progress("failed", repr(e))
    finally: RUN_LOCK.release()
def trial_last(conn):
    try: return json.loads((conn.execute("SELECT v FROM kv WHERE k='trial_run'").fetchone() or ["null"])[0])
    except Exception: return None
def ui_try_one(conn, body, actor):
    """{show: title or ''} -> starts the one-show check in the background. 202 with the show it picked."""
    want = str(body.get("show") or "").strip()[:200]
    if RUN_LOCK.locked(): return 409, {"error": "An audit is already running. It finishes by itself; Today shows how far it is."}
    try: shows = trial_shows(arr_apps())
    except Exception as e: return 502, {"error": f"Sonarr did not answer when asked for its shows ({str(e)[:120]}). Test the connection on the Setup page, then try again."}
    pick = pick_trial_show(shows, want)
    if not pick:
        return 404, {"error": (f"No show called '{want}' with files was found. Check the spelling (as Sonarr writes it), or leave the box empty and Auditarr picks one." if want
                               else "No show with files was found, so there is nothing to try on. Start the first audit instead.")}
    app, sid, title, files = pick; log(f"try on one show: {title} ({app} {sid}, {files} file(s)) requested by {actor}")
    threading.Thread(target=guarded_try, args=(app, sid, title, actor), daemon=True).start()
    return 202, {"ok": True, "title": title, "files": files}
def ui_search_show(conn, body, actor):
    """{show} -> one search command per arr covering every open missing episode/movie/scene of that title."""
    show = (body.get("show") or "").strip(); apps = arr_apps()
    if not show: return 400, {"error": "need show"}
    rows = [r for r in conn.execute("SELECT app, fid, label FROM finding WHERE resolved_at IS NULL AND check_code IN ('MISSING_EPISODE','MISSING_MOVIE','MISSING_SCENE') AND label LIKE ?", (show + "%",)) if r[0] in apps and int(r[1]) < 0]
    if not rows: return 404, {"error": "no open missing items for that title"}
    out = {}
    for app_ in sorted({r[0] for r in rows}):
        base, key, kind = apps[app_]; ids = [-int(r[1]) for r in rows if r[0] == app_][:100]
        cmd = {"name": "EpisodeSearch", "episodeIds": ids} if kind == "series" else {"name": "MoviesSearch", "movieIds": ids}
        r = api(base, key, "command", "POST", cmd, timeout=60); out[app_] = {"items": len(ids), "command": (r or {}).get("id")}
        record_action(conn, "on", "search", app_, len(ids), show, f"{cmd['name']} for every missing item via UI by {actor}", f"{len(ids)} item(s); command {(r or {}).get('id')} {(r or {}).get('status')}")
    return 200, {"ok": True, "searched": out, "note": f"{sum(v['items'] for v in out.values())} missing item(s) searched - results land in the arr's queue; titles that stay unfound show up in the Today digest"}
# ---------- rewrites that build a new file and swap it in ----------
SWAP_CHANGED = ("The file changed while Auditarr was making the repaired copy (probably a new download arrived under the same name), "
                "so the copy was thrown away and nothing was changed. The next check looks at the new file.")
def file_sig(path):
    """Which file is at this path right now: device, inode, size and modification time. A rewrite notes it when it starts."""
    st = os.stat(path); return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
def changed_since(path, sig):
    """True when the file at path is no longer the one a rewrite started from. A rewrite takes up to an hour; Sonarr or Radarr may import an
    upgrade under the same name meanwhile, and swapping the stale copy in would send that new download to the trash."""
    try: return file_sig(path) != sig
    except OSError: return True
def swap_refused(conn, kind, f, actor, tmps):
    """Throw the new copy away, leave the file at the path alone, say so in Actions and on the page."""
    for t in tmps:
        try: os.remove(t)
        except OSError: pass
    record_action(conn, "on", kind, f["app"], f["fid"], f["label"], f"{kind} via UI by {actor}", "REFUSED: the file changed while the new copy was made (a new download under the same name?) - copy thrown away, nothing swapped")
    return 409, {"error": SWAP_CHANGED}
def remux_to_mkv(conn, f, apps, actor):
    """MP4_IN_MKV: rewrap an MP4 that carries a .mkv name into a real Matroska file with mkvmerge (no re-encode; MP4 text subtitles become
    SRT tracks). The new file is built beside the old one and checked (Matroska, same video and audio tracks, same length) before the
    original moves to the trash; any failure leaves the original untouched."""
    import shutil
    path = f["path"]
    if not path or not path.lower().endswith(".mkv"): return 400, {"error": "Rewrap the file is for files with a .mkv name"}
    if not os.path.exists(path): return 404, {"error": "file not on disk"}
    sig0 = file_sig(path); ok, pr = ffprobe(path)
    if not ok: return 500, {"error": "ffprobe failed", "detail": pr}
    if is_matroska({"path": path, "probe": pr}):
        resolve_finding(conn, f["id"]); refresh_reports(conn); return 200, {"ok": True, "already_gone": True, "note": "already a real MKV; finding cleared"}
    size = os.path.getsize(path)
    if shutil.disk_usage(os.path.dirname(path)).free < size * 1.1 + 2e9: return 507, {"error": f"not enough free space next to the file for a {size / 1e9:.1f} GB copy"}
    kinds = lambda p_: {k: sum(1 for s_ in p_.get("streams", []) if s_.get("codec_type") == k) for k in ("video", "audio", "subtitle")}
    k0 = kinds(pr); dur0 = float((pr.get("format") or {}).get("duration") or 0)
    tmp = path[:-4] + ".remux.tmp.mkv"
    try:
        guard_write("mkvmerge remux"); p = subprocess.run(["mkvmerge", "-o", tmp, path], capture_output=True, text=True, timeout=3600)
        if p.returncode not in (0, 1): raise RuntimeError((p.stderr or p.stdout)[-300:])
        ok2, pr2 = ffprobe(tmp)
        if not ok2 or "matroska" not in str((pr2.get("format") or {}).get("format_name") or ""): raise RuntimeError("the new file is not a Matroska file")
        k1 = kinds(pr2); dur1 = float((pr2.get("format") or {}).get("duration") or 0)
        if (k1["video"], k1["audio"]) != (k0["video"], k0["audio"]): raise RuntimeError(f"tracks changed: {k0['video']} video + {k0['audio']} audio before, {k1['video']} + {k1['audio']} after")
        if dur0 and abs(dur1 - dur0) > 2: raise RuntimeError(f"length changed: {dur0 / 60:.1f} min before, {dur1 / 60:.1f} min after")
    except Exception as e:
        try: os.remove(tmp)
        except OSError: pass
        record_action(conn, "on", "remuxmkv", f["app"], f["fid"], f["label"], f"mkvmerge remux via UI by {actor}", f"ERROR {str(e)[-160:]}")
        return 500, {"error": f"remux failed, original untouched: {e}"}
    lost = k0["subtitle"] - k1["subtitle"]
    if changed_since(path, sig0): return swap_refused(conn, "remuxmkv", f, actor, [tmp])   # a new download arrived under this name meanwhile: never trash it for a stale copy
    dest, moved = quarantine(conn, path, f"ui remuxmkv by {actor}: MP4 inside .mkv rewrapped as Matroska", "regrab", sidecars=False); os.rename(tmp, path)
    try: st0 = os.stat(dest); os.chmod(path, st0.st_mode & 0o777); os.chown(path, st0.st_uid, st0.st_gid)
    except OSError: pass
    conn.execute("DELETE FROM probe WHERE path=?", (path,)); conn.execute("DELETE FROM trackprefs WHERE path=?", (path,)); resolve_finding(conn, f["id"])
    resc = rescan_for_path(apps, path) if f["app"] in apps else ""; plx = plex_refresh(path)
    what = f"{k1['video']} video, {k1['audio']} audio, {k1['subtitle']} subtitle track(s)" + (f"; {lost} subtitle track(s) MKV cannot hold were left out" if lost > 0 else "")
    record_action(conn, "on", "remuxmkv", f["app"], f["fid"], f["label"], f"mkvmerge remux via UI by {actor}: {what}", f"original -> {dest}; {resc}; {plx}")
    refresh_reports(conn)
    return 200, {"ok": True, "note": f"now a real MKV ({what}); default tracks are set on the next audit; original in the trash for {TRASH_DAYS} days"}
def queue_entries(base, key, dl):
    q = api(base, key, "queue?pageSize=1000&includeUnknownSeriesItems=true&includeUnknownMovieItems=true", timeout=60) or {}
    return [r for r in (q.get("records") or []) if isinstance(r, dict) and queue_key(r) == dl]
def unqueue(conn, f, apps, actor):
    """F16 'Take off the queue' (owner's choice (a), #20): the app forgets the download and stops waiting for it. Never removeFromClient, never
    blocklist: the download stays in the client, untouched, and the app can still import it by hand or search again. Proven by asking the queue again."""
    if f["check"] not in QUEUE_CODES or f["app"] not in apps: return 400, {"error": "this button is for downloads stuck in an app's queue"}
    base, key, _ = apps[f["app"]]; who = SERVICE_NAMES.get(f["app"], f["app"].capitalize()); dl = (f["detail"] or "").rsplit("| download=", 1)[-1].strip() if "| download=" in (f["detail"] or "") else ""
    if not dl: return 400, {"error": "this row does not say which download it is; the next audit writes it again"}
    recs = queue_entries(base, key, dl)
    if not recs:
        resolve_finding(conn, f["id"]); refresh_reports(conn); return 200, {"ok": True, "already_gone": True, "note": f"{who} had already let go of it; nothing to do"}
    client = recs[0].get("downloadClient") or "your download client"; done = []
    for _ in range(min(len(recs), 50)):   # one queue entry per episode; the app drops the whole download with the first, the rest are only for an app that does not
        qid = recs[0].get("id"); api(base, key, f"queue/{qid}?removeFromClient=false&blocklist=false", "DELETE", timeout=60); done.append(qid)
        recs = queue_entries(base, key, dl)
        if not recs: break
    if recs:
        record_action(conn, "on", "unqueue", f["app"], f["fid"], f["label"], f"take off the queue by {actor}", f"FAILED {who} still lists the download after it was asked to let go (queue {done})")
        return 502, {"error": f"{who} said yes but still lists the download. Nothing was deleted; try again, or remove it on {who}'s Activity page."}
    resolve_finding(conn, f["id"])
    record_action(conn, "on", "unqueue", f["app"], f["fid"], f["label"], f"{f['check']} via UI by {actor}: taken off {who}'s queue (removeFromClient=false, blocklist=false)", f"queue {done} removed; download {dl} left untouched in {client}")
    refresh_reports(conn)
    return 200, {"ok": True, "note": f"{who} no longer waits for it. Nothing was deleted: the download is still in {client}, so it can still be imported by hand; the next audit lists it as missing so it can be searched again"}
PRESSING = {}   # finding id -> (what, started): a button press the server is still working on (re-time, rewrap, fix the time bar ... run inside the request)
SUB_CODES = ("NO_SUBS", "UND_AUDIO_NO_SUBS", "SUBS_OUT_OF_SYNC")
JOB_BUSY = {"whisper": ("making AI subtitles", SUB_CODES), "subsearch": ("searching for subtitles", SUB_CODES), "subsync": ("checking the subtitle timing", ("SUBS_OUT_OF_SYNC",)), "bazarrsync": ("Bazarr is re-timing the subtitles", ("SUBS_OUT_OF_SYNC",)),
            "langdetect": ("listening to the audio", None), "verify": ("checking what the file really is", None), "followup": ("checking that the fix worked", None)}
def _jload(raw):
    try: v = json.loads(raw); return v if isinstance(v, dict) else {}
    except Exception: return {}
def busy_marks(findings, active_jobs, inflight=None):
    """2026-11-12: a row whose fix was queued kept its buttons, so a press looked like it did nothing. Each finding a job is running or waiting
    for gets busy={what, state, mins}: the page moves it to 'Being fixed now'. A job names its finding (langdetect, verify) or its file plus the kinds
    of problem it can clear (subtitle jobs). active_jobs: [(status, job dict, started_at or ts)]."""
    now = time.time(); by_id = {}; by_path = {}
    for st_, jb, t0 in active_jobs:
        what, codes = JOB_BUSY.get(jb.get("type"), (None, None))
        if not what: continue
        mark = dict(what=what, state="running" if st_ == "running" else "waiting", mins=int((now - (t0 or now)) / 60))
        if jb.get("finding"): by_id.setdefault(jb["finding"], mark)
        elif codes and jb.get("path"):
            prev = by_path.get(os.path.normpath(jb["path"]))
            if not prev or (prev[0]["state"] == "waiting" and mark["state"] == "running"): by_path[os.path.normpath(jb["path"])] = (mark, codes)
    for f in findings:
        m = (inflight or {}).get(f.get("id"))
        if m: f["busy"] = dict(what=m[0], state="running", mins=int((now - m[1]) / 60)); continue
        if f.get("id") in by_id: f["busy"] = by_id[f["id"]]; continue
        pm = by_path.get(os.path.normpath(f.get("path") or "")) if f.get("path") else None
        if pm and f.get("check") in pm[1]: f["busy"] = pm[0]
    return findings
def ui_act(conn, body, actor):
    """Every button press on a row: while it runs, the row shows as 'Being fixed now' for anyone who loads the page."""
    fid = body.get("id"); PRESSING[fid] = (ACT_WORDS.get(body.get("action"), "working on it"), time.time()); tok = None; f = None
    try:
        if body.get("action") in ACT_WORDS:   # a press that changes the file: Dedupearr must not move the same file meanwhile, and the other way round
            f = finding_row(conn, fid) if fid else None
            if f and f.get("path"): tok = lock_take(f["path"], ACT_WORDS[body["action"]])
        why = fix_retired(conn, f).get(body.get("action")) if f else None
        if why: return 409, {"error": why}   # #49: tried on this very file, and its check said the same afterwards (a group press, or a page loaded before)
        code, obj = _ui_act(conn, body, actor)
        if code == 200 and f and not obj.get("already_gone") and not obj.get("queued"): fix_tried(conn, body.get("action"), f); conn.commit()
        if code == 200 and body.get("action") in CHANGED_WORDS and f and f.get("path") and not obj.get("already_gone") and not obj.get("queued"):
            note_changed(conn, f["path"], body["action"]); conn.commit()
        return code, obj
    except FileBusy as e: return 409, {"error": str(e)}
    finally: lock_drop(tok); PRESSING.pop(fid, None)
ACT_WORDS = {"subsync_fix": "re-timing the subtitles", "remuxmkv": "rewrapping the file", "fixheader": "fixing the time bar", "fixsync": "fixing the audio delay",
             "fixtag": "labelling the audio", "regrab": "asking for a better copy", "subtag": "labelling the subtitles", "quarantine": "moving it to the trash"}
def _ui_act(conn, body, actor):
    fid = body.get("id"); action = body.get("action"); f = finding_row(conn, fid) if fid else None
    if not f: return 404, {"error": "finding not found"}
    apps = arr_apps(); path = f["path"]
    if action == "quarantine":
        if f["check"] not in ("DUPLICATE_VIDEO", "ORPHAN_FILE", "SAMPLE_FILE") and f["app"] == "disk": return 400, {"error": "quarantine is for unmanaged files; use regrab for arr files"}
        if f["app"] != "disk":   # QA r4 L3: before the 'already gone' answer below, which closes the row: a row about an indexer, a download or a missing episode has no file to move
            return 400, {"error": "this file is managed by an arr - use regrab so the arr knows" if path and os.path.isfile(path) else "This row is not about a file, so there is nothing to move to the trash."}
        if not path or not os.path.exists(path):
            resolve_finding(conn, fid); refresh_reports(conn); return 200, {"ok": True, "already_gone": True, "note": "file was already moved/removed; finding cleared"}
        if f["check"] == "DUPLICATE_VIDEO":
            m = re.search(r"s(\d{1,2})e(\d{1,3})", os.path.basename(path).lower()); d = os.path.dirname(path)
            twins = [n_ for n_ in os.listdir(d) if n_ != os.path.basename(path) and m and re.search(rf"s0*{int(m.group(1))}e0*{int(m.group(2))}\b", n_.lower()) and os.path.splitext(n_)[1].lower() in VIDEO_EXT] if os.path.isdir(d) else []
            if not twins: resolve_finding(conn, fid); refresh_reports(conn); return 409, {"error": "refusing: no other copy of this episode exists in the folder any more - this file is probably the replacement the arr just imported. Finding cleared; run the audit again."}
        dest, moved = quarantine(conn, path, f"ui {f['check']} by {actor}", "dedupe" if f["check"] == "DUPLICATE_VIDEO" else "regrab"); plx = plex_refresh(path)
        resolve_finding(conn, fid); record_action(conn, "on", "quarantine", "disk", fid, f["label"], f"{f['check']} by {actor}", f"moved {len(moved)} -> {dest}; {plx}")
        refresh_reports(conn); return 200, {"ok": True, "dest": dest, "plex": plx}
    if action == "regrab":
        if f["app"] not in apps: return 400, {"error": f"{f['app']} not an arr"}
        if int(f["fid"]) < 0: return 400, {"error": "nothing to re-grab: this item has no file yet - use search"}
        try: info = arr_file_info(apps, f["app"], f["fid"], f["path"])
        except LookupError as e:
            resolve_finding(conn, fid); refresh_reports(conn); return 409, {"error": str(e)}
        base, key, kind = apps[f["app"]]
        if not info["path"] or not os.path.exists(info["path"]): return 404, {"error": "file not on disk (arr path)"}
        if kind == "series" and not info["ep_ids"]: return 400, {"error": "no episode ids for this file"}
        dest, moved = quarantine(conn, info["path"], f"ui regrab {f['check']} by {actor}", "regrab")
        record_regrab(conn, f["app"], kind, info["parent_id"], info["fid"], info["ep_ids"], f["label"], info["path"], dest, f["check"], actor)
        rescan = {"name": "RescanSeries", "seriesId": info["parent_id"]} if kind == "series" else {"name": "RescanMovie", "movieId": info["parent_id"]}
        search = {"name": "EpisodeSearch", "episodeIds": info["ep_ids"]} if kind == "series" else {"name": "MoviesSearch", "movieIds": [info["parent_id"]]}
        r1 = api(base, key, "command", "POST", rescan, timeout=60); r2 = api(base, key, "command", "POST", search, timeout=60); plx = plex_refresh(info["path"])
        resolve_finding(conn, fid); record_action(conn, "on", "regrab", f["app"], f["fid"], f["label"], f"{f['check']} via UI by {actor}: quarantine -> {rescan['name']} -> {search['name']}", f"moved {len(moved)} -> {dest}; cmds {(r1 or {}).get('id')},{(r2 or {}).get('id')}; {plx}")
        refresh_reports(conn); return 200, {"ok": True, "dest": dest, "plex": plx, "note": f"tracked: if nothing is imported in {cfg('REGRAB_WAIT_DAYS', REGRAB_WAIT_DAYS):g} days the original comes back automatically"}
    if action == "whisper":
        if f["app"] not in ("sonarr", "radarr"): return 400, {"error": "AI subtitles go through Bazarr, which only handles Sonarr and Radarr"}
        made = ai_made(conn, f["label"])   # #53: four presses on one episode in 15 minutes, each refused but each re-checking the timing
        if made == "pieces": return 409, {"error": "AI subtitles were already made for this file in 10-minute pieces, the most careful way. If they still drift, 'Find subtitles' looks for a release that fits."}
        if made and f["check"] != "SUBS_OUT_OF_SYNC": return 409, {"error": "AI subtitles were already made for this file lately; the row closes when Plex and Bazarr see them."}
        if not bazarr_conf()[1]: return 400, {"error": "no Bazarr API key (mount config.yaml at /arr/bazarr.yaml)"}
        try: info = arr_file_info(apps, f["app"], f["fid"], f["path"])
        except LookupError as e:
            resolve_finding(conn, fid); refresh_reports(conn); return 409, {"error": str(e)}
        job = dict(type="whisper", kind=info["kind"], app=f["app"], label=f["label"], path=info["path"], actor=actor)
        if f["check"] in ("NO_SUBS", "UND_AUDIO_NO_SUBS"): job["subs0"] = {}   # H8: the row says no subtitles; any there when the job runs arrived since
        if made: job.update(pieces=True, redo=True)   # AI subtitles that still drift: made again in 10-minute pieces
        if info["kind"] == "series":
            if not info["ep_ids"]: return 400, {"error": "no episode id for this file"}
            job.update(seriesid=info["parent_id"], episodeid=info["ep_ids"][0])
        else: job.update(radarrid=info["parent_id"])
        enqueue(job); return 200, {"ok": True, "queued": True, "note": f"AI subtitles queued ({WHISPER_Q.qsize()} ahead) - progress shows in the header, the result in Actions"}
    if action == "arrrescan":
        if f["app"] != "disk" or not path: return 400, {"error": "rescan in the arr is for unknown files"}
        r = rescan_for_path(apps, path); record_action(conn, "on", "rescan", "disk", fid, f["label"], f"{f['check']} via UI by {actor}", r)
        if r == "no arr owns this path": return 409, {"error": "no arr lists a folder that holds this file any more"}
        enqueue(dict(type="followup", what="arr", finding=fid, app="disk", fid=f["fid"], path=path, label=f["label"], after="the arr rescan", actor=actor))
        return 200, {"ok": True, "queued": True, "note": f"{r} - Auditarr looks again in a minute or two: the row closes once the arr lists the file, or Actions says it did not"}
    if action == "plexrefresh":
        if not path: return 400, {"error": "no path"}
        plx = plex_refresh(path); record_action(conn, "on", "plex-refresh", "plex", fid, f["label"], f"{f['check']} via UI by {actor}", plx)
        if f["check"] == "PLEX_MISSING": enqueue(dict(type="followup", what="plex", finding=fid, app=f["app"], fid=f["fid"], path=path, label=f["label"], after="the Plex rescan", actor=actor))
        return 200, {"ok": True, "plex": plx, "queued": f["check"] == "PLEX_MISSING", "note": "Plex is rescanning that folder; Auditarr looks again in a minute or two: the row closes once Plex lists the file, or Actions says it did not" if f["check"] == "PLEX_MISSING" else "Plex is rescanning that folder"}
    if action == "subsearch":
        if f["app"] not in ("sonarr", "radarr"): return 400, {"error": "Bazarr only handles Sonarr and Radarr"}
        if not bazarr_conf()[1]: return 400, {"error": "no Bazarr API key (mount config.yaml at /arr/bazarr.yaml)"}
        try: info = arr_file_info(apps, f["app"], f["fid"], f["path"])
        except LookupError as e:
            resolve_finding(conn, fid); refresh_reports(conn); return 409, {"error": str(e)}
        enqueue(dict(type="subsearch", fid=fid, app=f["app"], kind=info["kind"], parent_id=info["parent_id"], ep_ids=info["ep_ids"], path=info["path"], label=f["label"], actor=actor))
        return 200, {"ok": True, "queued": True, "note": f"Bazarr is searching ({SUB_Q.qsize()} in queue) - the result shows up in Actions"}
    if action == "fixtag":
        lang = canon(body.get("lang") or "")
        if not re.fullmatch(r"[a-z]{3}", lang or ""): return 400, {"error": "lang must be a 3-letter ISO 639-2 code, e.g. jpn"}
        ext = os.path.splitext(path or "")[1].lower()
        if ext not in (".mkv", ".mp4", ".m4v", ".mov"): return 400, {"error": "tag fixing works on .mkv and .mp4 (AVI has no language field - use ignore)"}
        if not os.path.exists(path): return 404, {"error": "file not on disk"}
        sig0 = file_sig(path); ok, pr = ffprobe(path)
        if not ok: return 500, {"error": "ffprobe failed", "detail": pr}
        audio = [st for st in pr.get("streams", []) if st.get("codec_type") == "audio"]
        if not audio: return 400, {"error": "no audio streams"}
        # only retag tracks whose current tag is missing/und or an implausible dub language; never touch a plausible second language
        targets = [i + 1 for i, st in enumerate(audio) if canon((st.get("tags") or {}).get("language", "und") or "und") in ("und", "") or canon((st.get("tags") or {}).get("language")) not in DUB_LANGS]
        if not targets: return 400, {"error": "every audio track already has a plausible language tag; refusing to overwrite"}
        if ext == ".mkv":
            if shared_with_download(path): return 409, {"error": SHARED_REFUSAL}   # an in-place edit would change the download the client is still seeding
            cmd = ["mkvpropedit", path]
            for t in targets: cmd += ["--edit", f"track:a{t}", "--set", f"language={lang}"]
            guard_write(f"{cmd[0]} on a media file"); p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if p.returncode not in (0, 1): return 500, {"error": "mkvpropedit failed", "detail": (p.stderr or p.stdout)[-400:]}
        else:   # MP4: lossless remux with the language metadata set, swap in, original to the trash
            tmp = path[:-len(ext)] + ".fixtag.tmp" + ext; cmd = ["ffmpeg", "-v", "error", "-y", "-i", path, "-map", "0", "-c", "copy", "-movflags", "+faststart"]
            for t in targets: cmd += [f"-metadata:s:a:{t-1}", f"language={lang}"]
            guard_write(f"{cmd[0]} remux"); p = subprocess.run(cmd + [tmp], capture_output=True, text=True, timeout=3600)
            ok2, pr2 = ffprobe(tmp) if p.returncode == 0 else (False, {})
            if not ok2 or abs(float((pr2.get("format") or {}).get("duration") or 0) - float((pr.get("format") or {}).get("duration") or 0)) > 2:
                try: os.remove(tmp)
                except OSError: pass
                return 500, {"error": "mp4 remux failed, original untouched", "detail": (p.stderr or p.stdout)[-300:]}
            if changed_since(path, sig0): return swap_refused(conn, "fixtag", f, actor, [tmp])   # a new download arrived under this name meanwhile: never trash it for a stale copy
            sig_tmp = sample_hash(tmp); dest, _ = quarantine(conn, path, f"ui fixtag mp4 remux by {actor}", "regrab", sidecars=False); os.rename(tmp, path)
            try: st0 = os.stat(dest); os.chmod(path, st0.st_mode & 0o777); os.chown(path, st0.st_uid, st0.st_gid)
            except OSError: pass
            ok3, pr3 = ffprobe(path); n_streams = len((pr3 or {}).get("streams", [])) if ok3 else 0   # S7: prove the file that now sits at the path is the one we verified
            if not ok3 or n_streams < len(pr.get("streams", [])) or sample_hash(path) != sig_tmp:
                try: restore_file(dest, path) if not os.path.exists(path) else (os.replace(dest, path))
                except Exception as e2: log("fixtag mp4: rollback failed:", repr(e2))
                record_action(conn, "on", "fixtag", f["app"], f["fid"], f["label"], f"mp4 remux by {actor}", f"REFUSED: the swapped file did not match the verified copy (streams {n_streams}, probe ok={ok3}) - original put back")
                return 500, {"error": "the rewritten file did not verify after the swap; the original was put back. Nothing changed. (This protects against a storage hiccup; try again later or report it.)"}
        conn.execute("DELETE FROM probe WHERE path=?", (path,)); resolve_finding(conn, fid)
        resc = rescan_for_path(apps, path) if f["app"] in apps else ""; plx = plex_refresh(path)
        record_action(conn, "on", "fixtag", f["app"], f["fid"], f["label"], f"set audio track(s) {targets} language={lang} via UI by {actor}", f"{'mkvpropedit' if ext == '.mkv' else 'lossless mp4 remux'} rc={p.returncode}; {resc}; {plx}")
        refresh_reports(conn); return 200, {"ok": True, "tracks": targets, "lang": lang, "rescan": f"{resc}; {plx}"}
    if action == "search":
        if f["check"] not in ("MISSING_EPISODE", "MISSING_MOVIE", "MISSING_SCENE", "FILE_GONE") or f["app"] not in apps: return 400, {"error": "search is for missing episodes/movies"}
        base, key, kind = apps[f["app"]]; tids = [-int(f["fid"])]
        if f["check"] == "FILE_GONE" and int(f["fid"]) <= -2_000_000_000:   # #139: a folder row searches every title it speaks for (L5: the ones lost on its night)
            nights_ = file_gone_nights(conn)
            tids = sorted(int(k.split("|")[1]) for k, v in file_gone_state(conn).items() if k.split("|")[0] == f["app"] and os.path.dirname(v[0]) == f["path"] and file_gone_fid(f["app"], f["path"], nights_.get(k)) == int(f["fid"]))[:100]
            if not tids: return 409, {"error": "nothing left to search for in this folder - the next audit closes the row"}
        cmd = {"name": "EpisodeSearch", "episodeIds": tids} if kind == "series" else {"name": "MoviesSearch", "movieIds": tids}
        r = api(base, key, "command", "POST", cmd, timeout=60)
        record_action(conn, "on", "search", f["app"], f["fid"], f["label"], f"{cmd['name']} via UI by {actor}", f"command {(r or {}).get('id')} {(r or {}).get('status')}")
        return 200, {"ok": True, "note": f"{f['app']} is searching now - the finding clears on the next run once a file is imported"}
    if action == "unqueue": return unqueue(conn, f, apps, actor)
    if action == "acceptlang":
        if f["app"] not in apps: return 400, {"error": "accept-language works on arr-managed titles"}
        lang = canon(body.get("lang") or (re.search(r"audio=\['(\w{3})", f["detail"] or "") or [None, ""])[1])
        if not re.fullmatch(r"[a-z]{3}", lang or ""): return 400, {"error": "lang must be a 3-letter ISO 639-2 code, e.g. fil"}
        try: info = arr_file_info(apps, f["app"], f["fid"], f["path"])
        except LookupError as e: return 409, {"error": str(e)}
        label, show, n_ = accept_language(conn, apps, f["app"], info, lang, f["label"], actor)
        refresh_reports(conn); return 200, {"ok": True, "tag": label, "cleared": n_, "note": f"{show}: {lang} audio accepted from now on ({n_} findings cleared)"}
    if action == "verify":
        if f["app"] not in apps: return 400, {"error": "verify works on arr-managed files"}
        try: info = arr_file_info(apps, f["app"], f["fid"], f["path"])
        except LookupError as e: return 409, {"error": str(e)}
        if info["kind"] == "series" and not info["ep_ids"]: return 400, {"error": "verify needs the episode list from the arr"}
        if not info["path"] or not os.path.exists(info["path"]): return 404, {"error": "file not on disk"}
        enqueue(dict(type="verify", finding=fid, app=f["app"], fid=info["fid"], path=info["path"], parent_id=info["parent_id"], ep_ids=info["ep_ids"], label=f["label"], actor=actor))
        return 200, {"ok": True, "queued": True, "note": "verifying: 3 dialogue samples vs the episode descriptions (movies: the synopsis) - seconds with subtitles, ~1-2 min via Whisper; result appears on the row and in Actions"}
    if action == "subtag":
        if not path or not os.path.exists(path): return 404, {"error": "file not on disk"}
        if path.lower().endswith(".mkv") and shared_with_download(path): return 409, {"error": SHARED_REFUSAL}   # labelling edits the file in place
        changes, note = tag_subs(path)
        if not changes: return (409, {"error": SHARED_REFUSAL}) if note == SHARED_NOTE else (400, {"error": note})
        conn.execute("DELETE FROM probe WHERE path=?", (path,)); resolve_finding(conn, fid)
        resc = rescan_for_path(apps, path) if f["app"] in apps else ""; plx = plex_refresh(path)
        record_action(conn, "on", "subtag", f["app"], f["fid"], f["label"], f"tag subs via UI by {actor}", f"{note}; {resc}; {plx}")
        refresh_reports(conn); return 200, {"ok": True, "changes": changes, "note": note}
    if action == "fixheader":
        if not path or not path.lower().endswith(".mkv"): return 400, {"error": "header fixing works on .mkv only"}
        if not os.path.exists(path): return 404, {"error": "file not on disk"}
        sig0 = file_sig(path); ok, pr = ffprobe(path)
        if not ok: return 500, {"error": "ffprobe failed", "detail": pr}
        hdr = float((pr.get("format") or {}).get("duration") or 0); rd = real_duration(path)
        if not rd or abs(rd - hdr) <= 60: return 400, {"error": f"header ({hdr/60:.1f} min) already matches the streams ({(rd or 0)/60:.1f} min) - nothing to fix"}
        tmp = path[:-4] + ".fixheader.tmp.mkv"; dropped = []
        import shutil, tempfile; work = tempfile.mkdtemp(prefix="auditarr-fixheader-")   # H7: subtitle tracks taken out for repair live here, never beside the video
        try:
            # which streams still have packets past the real audio/video end? (one end-window probe covers every stream)
            ends = {}; sub_idx = {st["index"] for st in pr.get("streams", []) if st.get("codec_type") == "subtitle"}
            for i_ in sorted(sub_idx):   # full scan of each subtitle track (small): the culprit is usually one cue with a huge duration, not the last cue
                mx = 0.0
                for line in subprocess.run(["ffprobe", "-v", "error", "-select_streams", str(i_), "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", path], capture_output=True, text=True, timeout=300).stdout.splitlines():
                    try: a_, b_ = (line.split(",") + ["0"])[:2]; mx = max(mx, float(a_ or 0) + float(b_ or 0))
                    except ValueError: pass
                if mx: ends[i_] = mx
            bad_subs = sorted(i_ for i_, t_ in ends.items() if i_ in sub_idx and t_ > rd + 5)
            if bad_subs:   # mkvmerge track ids follow the same order as ffprobe stream indexes for mkv input
                lang_of = {st["index"]: (st.get("tags") or {}).get("language", "und") for st in pr.get("streams", [])}
                name_of = {st["index"]: (st.get("tags") or {}).get("title", "") for st in pr.get("streams", [])}
                codec_of = {st["index"]: st.get("codec_name") for st in pr.get("streams", [])}
                extra = []; repaired = []; really_drop = []
                for i_ in bad_subs:
                    srt = os.path.join(work, f"{i_}.srt"); limit = rd + 5; clamp_to = rd + 2
                    if codec_of.get(i_) in ("ass", "ssa"):
                        try:   # keep the styling: extract the native ASS, fix the Dialogue timing lines, mux back
                            assf = os.path.join(work, f"{i_}.ass")
                            x_ = subprocess.run(["mkvextract", "tracks", path, f"{i_}:{assf}"], capture_output=True, text=True, timeout=600)
                            if x_.returncode not in (0, 1): raise RuntimeError((x_.stderr or x_.stdout)[-200:])
                            def _at(h): hh, mm, ss = h.strip().split(":"); return int(hh) * 3600 + int(mm) * 60 + float(ss)
                            def _fmt(t_): return f"{int(t_)//3600}:{(int(t_)%3600)//60:02d}:{t_%60:05.2f}"
                            out_lines = []; cut = 0
                            for ln in open(assf, encoding="utf-8-sig", errors="replace").read().splitlines():
                                if ln.startswith(("Dialogue:", "Comment:")):
                                    parts = ln.split(",", 9)
                                    if len(parts) >= 3:
                                        try: st_, en_ = _at(parts[1]), _at(parts[2])
                                        except ValueError: out_lines.append(ln); continue
                                        if st_ > limit: cut += 1; continue
                                        if en_ > limit: parts[2] = _fmt(clamp_to); cut += 1; ln = ",".join(parts)
                                out_lines.append(ln)
                            open(assf, "w", encoding="utf-8").write("\n".join(out_lines) + "\n")
                            extra += ["--language", f"0:{lang_of.get(i_, 'und')}"] + (["--track-name", f"0:{name_of[i_]}"] if name_of.get(i_) else []) + [assf]
                            repaired.append(f"{lang_of.get(i_, '?')} ASS track ({cut} cue(s) past the end fixed)")
                        except Exception as e_: really_drop.append(i_); dropped.append(f"{lang_of.get(i_, '?')} ASS track (cues to {ends[i_]/60:.0f} min, could not repair: {e_})")
                    elif codec_of.get(i_) in ("subrip", "webvtt", "mov_text", "text"):
                        try:
                            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-map", f"0:{i_}", "-f", "srt", srt], capture_output=True, text=True, timeout=600)
                            blocks = open(srt, encoding="utf-8", errors="replace").read().split("\n\n"); keep = []; cut = 0
                            def _t(h): hh, mm, rest = h.split(":"); ss, ms = rest.replace(".", ",").split(","); return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(ms) / 1000
                            for b in blocks:
                                m_ = re.search(r"(\d\d:\d\d:\d\d[,.]\d+) --> (\d\d:\d\d:\d\d[,.]\d+)", b)
                                if not m_: continue
                                if _t(m_.group(1)) > rd + 5: cut += 1; continue
                                if _t(m_.group(2)) > rd + 5:   # clamp a cue that runs past the end
                                    e_ = rd + 2; b = b.replace(m_.group(2), f"{int(e_)//3600:02d}:{(int(e_)%3600)//60:02d}:{int(e_)%60:02d},{int((e_%1)*1000):03d}"); cut += 1
                                keep.append(b.strip())
                            if not keep: raise RuntimeError("no cues left")
                            open(srt, "w", encoding="utf-8").write("\n\n".join(f"{k}\n" + (blk.split("\n", 1)[1] if blk.split("\n", 1)[0].strip().isdigit() else blk) for k, blk in enumerate(keep, 1)) + "\n")
                            extra += ["--language", f"0:{lang_of.get(i_, 'und')}"] + (["--track-name", f"0:{name_of[i_]}"] if name_of.get(i_) else []) + [srt]
                            repaired.append(f"{lang_of.get(i_, '?')} subtitle track ({cut} cue(s) past the end fixed)")
                        except Exception as e_: really_drop.append(i_); dropped.append(f"{lang_of.get(i_, '?')} subtitle track (cues up to {ends[i_]/60:.0f} min, could not repair: {e_})")
                    else: really_drop.append(i_); dropped.append(f"{lang_of.get(i_, '?')} {codec_of.get(i_)} subtitle track (cues up to {ends[i_]/60:.0f} min)")
                cmd = ["mkvmerge", "-o", tmp, "--subtitle-tracks", "!" + ",".join(str(i_) for i_ in bad_subs), path] + extra
                dropped = repaired + dropped
            else:          # audio/video themselves overrun: cut the container at the real end (+2 s)
                end = f"{int(rd + 2) // 3600:02d}:{(int(rd + 2) % 3600) // 60:02d}:{int(rd + 2) % 60:02d}"
                cmd = ["mkvmerge", "-o", tmp, "--split", f"parts:-{end}", path]
            guard_write(f"{cmd[0]} remux"); p = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if p.returncode not in (0, 1): raise RuntimeError((p.stderr or p.stdout)[-400:])
            ok2, pr2 = ffprobe(tmp); hdr2 = float((pr2.get("format") or {}).get("duration") or 0) if ok2 else 0
            if not ok2 or abs(hdr2 - rd) > 60: raise RuntimeError(f"remux header is {hdr2/60:.1f} min, streams end at {rd/60:.1f} - still wrong, kept original")
            rd2 = real_duration(tmp, 0)
            if not rd2 or abs(rd2 - rd) > 5: raise RuntimeError(f"trimmed file ends at {(rd2 or 0)/60:.1f} min instead of {rd/60:.1f} - kept original")
            if len([x for x in pr2["streams"] if x.get("codec_type") in ("audio", "video")]) != len([x for x in pr["streams"] if x.get("codec_type") in ("audio", "video")]): raise RuntimeError("stream count changed")
        except Exception as e:
            try: os.remove(tmp)
            except OSError: pass
            return 500, {"error": f"remux failed, original untouched: {e}"}
        finally: shutil.rmtree(work, ignore_errors=True)   # on success and on every failure; only this job's own folder, never a file beside the video
        if changed_since(path, sig0): return swap_refused(conn, "fixheader", f, actor, [tmp])   # a new download arrived under this name meanwhile: never trash it for a stale copy
        dest, moved = quarantine(conn, path, f"ui fixheader by {actor}: header {hdr/60:.1f} min -> {rd/60:.1f} min", "regrab", sidecars=False); os.rename(tmp, path)
        try: st0 = os.stat(dest); os.chmod(path, st0.st_mode & 0o777); os.chown(path, st0.st_uid, st0.st_gid)
        except OSError: pass
        conn.execute("DELETE FROM probe WHERE path=?", (path,)); resolve_finding(conn, fid)
        resc = rescan_for_path(apps, path) if f["app"] in apps else ""; plx = plex_refresh(path)
        what = ("repaired/dropped " + ", ".join(dropped)) if dropped else "trimmed container at the real end"
        record_action(conn, "on", "fixheader", f["app"], f["fid"], f["label"], f"mkvmerge remux: header {hdr/60:.1f} -> {rd/60:.1f} min via UI by {actor} ({what})", f"original -> {dest}; {resc}; {plx}")
        refresh_reports(conn); return 200, {"ok": True, "header_min": round(hdr / 60, 1), "real_min": round(rd / 60, 1), "note": f"header rewritten ({hdr/60:.0f} -> {rd/60:.0f} min, {what}); original in the trash for {TRASH_DAYS} days"}
    if action == "remuxmkv":
        return remux_to_mkv(conn, f, apps, actor)
    if action == "langdetect":
        if not path or not os.path.exists(path): return 404, {"error": "file not on disk"}
        if path.lower().endswith(".mkv") and shared_with_download(path): return 409, {"error": SHARED_REFUSAL}   # the label it ends with is an in-place edit: say so before Whisper listens
        if not whisper_setup()[0]: return 400, {"error": SAY_WHISPER_PRESS}   # #150: in words, before anything is queued
        enqueue(dict(type="langdetect", finding=fid, app=f["app"], fid=f["fid"], path=path, label=f["label"], actor=actor, prio=3))
        return 200, {"ok": True, "queued": True, "note": "listening to a short sample (about 20 seconds on the GPU); the audio is labelled with the language heard, and the row clears if it is English"}
    if action == "subsync":
        if f["app"] not in ARR_KINDS: return 400, {"error": "subtitle timing checks work on arr-managed files"}
        if not path or not os.path.exists(path): return 404, {"error": "file not on disk"}
        if not whisper_setup()[0]: return 400, {"error": SAY_WHISPER_PRESS}   # #150
        enqueue(dict(type="subsync", fid=f["fid"], app=f["app"], path=path, label=f["label"], actor=actor, prio=3))
        return 200, {"ok": True, "queued": True, "note": "checking subtitle timing: three short samples through Whisper, about a minute; the result appears on the row and in Actions"}
    if action == "subsync_fix": return subsync_fix(conn, f, apps, actor, body)
    if action == "fixsync":
        """Lossless mkvmerge remux that removes a container-level audio delay (the AUDIO_OFFSET case). Original goes to the trash."""
        if not path or not path.lower().endswith(".mkv"): return 400, {"error": "sync fixing works on .mkv only"}
        if not os.path.exists(path): return 404, {"error": "file not on disk"}
        sig0 = file_sig(path); ok, pr = ffprobe(path)
        if not ok: return 500, {"error": "ffprobe failed", "detail": pr}
        v = [s for s in pr.get("streams", []) if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
        a = [s for s in pr.get("streams", []) if s.get("codec_type") == "audio"]
        if not v or not a: return 400, {"error": "need a video and an audio stream"}
        try: mk = json.loads(subprocess.run(["mkvmerge", "-J", path], capture_output=True, text=True, timeout=120).stdout); aids = [t["id"] for t in mk.get("tracks", []) if t.get("type") == "audio"]
        except Exception as e: return 500, {"error": f"mkvmerge -J failed: {e!r}"}
        if len(aids) != len(a): return 500, {"error": f"track count mismatch (ffprobe {len(a)} audio, mkvmerge {len(aids)})"}
        vs = float(v[0].get("start_time") or 0); shifts = {}
        for tid, s in zip(aids, a):
            ms = round((float(s.get("start_time") or 0) - vs) * 1000)
            if abs(ms) >= 500: shifts[tid] = ms
        if not shifts: return 400, {"error": "audio and video already start together (offset < 0.5 s) - nothing to fix"}
        b = intro_boundary(path, max(abs(v) for v in shifts.values()) / 1000)
        if b is not None and not body.get("force"): return 409, {"error": f"refusing: the {max(abs(v) for v in shifts.values())/1000:.2f}s delay matches a picture cut at {b:.2f}s, so it is intentional (audio starts after the intro logo). Removing it would put every direct-play device out of sync. If a player is off, fix the player (enable Direct Play / Direct Stream) instead."}
        tmp = path[:-4] + ".fixsync.tmp.mkv"; cmd = ["mkvmerge", "-o", tmp]
        for tid, ms in shifts.items(): cmd += ["--sync", f"{tid}:{-ms}"]
        cmd.append(path)
        try:
            guard_write(f"{cmd[0]} remux"); p = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if p.returncode not in (0, 1): raise RuntimeError((p.stderr or p.stdout)[-400:])
            ok2, pr2 = ffprobe(tmp)
            if not ok2: raise RuntimeError(f"remuxed file unreadable: {pr2}")
            v2 = [s for s in pr2["streams"] if s.get("codec_type") == "video"]; a2 = [s for s in pr2["streams"] if s.get("codec_type") == "audio"]
            vs2 = float(v2[0].get("start_time") or 0); left = max(abs(float(s.get("start_time") or 0) - vs2) for s in a2)
            if left > 0.5 or len(a2) != len(a): raise RuntimeError(f"remux left an offset of {left:.2f}s / track count changed")
            d_old = float((pr.get("format") or {}).get("duration") or 0); d_new = float((pr2.get("format") or {}).get("duration") or 0)
            if d_old and abs(d_new - d_old) > 10: raise RuntimeError(f"duration changed {d_old:.0f}s -> {d_new:.0f}s")
        except Exception as e:
            try: os.remove(tmp)
            except OSError: pass
            return 500, {"error": f"remux failed, original untouched: {e}"}
        if changed_since(path, sig0): return swap_refused(conn, "fixsync", f, actor, [tmp])   # a new download arrived under this name meanwhile: never trash it for a stale copy
        dest, moved = quarantine(conn, path, f"ui fixsync {f['check']} by {actor}: audio shifted {shifts} ms", "regrab", sidecars=False)
        os.rename(tmp, path)
        try: st0 = os.stat(dest); os.chmod(path, st0.st_mode & 0o777); os.chown(path, st0.st_uid, st0.st_gid)   # look exactly like the original to Plex/arr
        except OSError: pass
        conn.execute("DELETE FROM probe WHERE path=?", (path,)); resolve_finding(conn, fid)
        resc = rescan_for_path(apps, path) if f["app"] in apps else ""; plx = plex_refresh(path)
        record_action(conn, "on", "fixsync", f["app"], f["fid"], f["label"], f"mkvmerge remux, audio shifted by {({k: -v for k, v in shifts.items()})} ms via UI by {actor}", f"original -> {dest}; {resc}; {plx}")
        refresh_reports(conn); return 200, {"ok": True, "shifted_ms": {str(k): -v for k, v in shifts.items()}, "dest": dest, "note": f"original kept in the trash for {TRASH_DAYS} days - play it now; if it got worse, restore it from the Trash tab"}
    return 400, {"error": f"unknown action {action}"}
# ---------- Bazarr subtitle search (sequential background queue so a bulk click does not hammer Bazarr) ----------
import queue
SUB_Q = queue.PriorityQueue(); VERIFY_Q = queue.PriorityQueue(); WHISPER_Q = queue.PriorityQueue(); FOLLOW_Q = queue.PriorityQueue()
QUIET_RECHECK_S = 60
HEAVY_JOBS = ("whisper", "verify", "subsync", "langdetect")
_REQ = threading.local()   # set while a page request is being answered: a job queued from there was pressed by a person
_QUIET = {"ts": 0.0, "streams": 0}
def in_window(win, now=None):
    """'18:00-23:00' (may cross midnight) -> is the local time inside it?"""
    m = re.fullmatch(r"(\d{1,2}):(\d\d)-(\d{1,2}):(\d\d)", win or "")
    if not m: return False
    t = (now or datetime.datetime.now()); cur = t.hour * 60 + t.minute; a = int(m[1]) * 60 + int(m[2]); b = int(m[3]) * 60 + int(m[4])
    return a <= cur < b if a <= b else (cur >= a or cur < b)
def plex_streams(max_age=60):
    """How many things Plex is playing right now (cached a minute; 0 when Plex is not set up or does not answer)."""
    if time.time() - _QUIET["ts"] < max_age: return _QUIET["streams"]
    n = 0
    try:
        if plex_token(): n = int((plex_get("/status/sessions", timeout=10).get("MediaContainer") or {}).get("size") or 0)
    except Exception as e: log("quiet hours: Plex sessions:", repr(e))
    _QUIET.update(ts=time.time(), streams=n); return n
def quiet_reason(now=None):
    """F21: '' when heavy work may run, else why it waits, in words."""
    win = setting("QUIET_HOURS")
    if win and in_window(win, now): return f"quiet hours ({win.replace('-', ' to ')})"
    if setting("QUIET_WHEN_STREAMING") == "on":
        n = plex_streams()
        if n: return f"someone is watching on Plex ({n} stream{'s' if n > 1 else ''})"
    return ""
def job_waits(job, now=None):
    """Background heavy work waits in quiet hours or while Plex streams; a press on the page, a retry and subtitles for what someone is watching never wait."""
    if job.get("type") not in HEAVY_JOBS or job.get("pressed") or int(job.get("prio", 5)) <= 2: return ""
    return quiet_reason(now) or (SAY_WHISPER_WAIT if job.get("type") in ("subsync", "langdetect") and whisper_down() else "")   # QA r7 M4: run when Whisper is back
HELD = {}   # job id -> why it is waiting (shown on the Actions tab)
def _lane(job): return {"verify": VERIFY_Q, "whisper": WHISPER_Q, "subsync": VERIFY_Q, "langdetect": VERIFY_Q, "followup": FOLLOW_Q, "import-check": IMPORT_Q}.get(job.get("type"), SUB_Q)   # follow-ups wait on their own lane, so their pauses hold nothing else up   # three lanes: Bazarr searches never wait behind Whisper
import itertools; _SEQ = itertools.count()
_PUT_IDS = set()   # job ids already waiting in a lane in this process (2026-11-13: a startup repair queued 23 checks, then requeue_jobs queued them again)
def _put(job):
    jid = job.get("_id")
    if jid is not None:
        if jid in _PUT_IDS: return False
        _PUT_IDS.add(jid)
    _lane(job).put((int(job.get("prio", 5)), next(_SEQ), job)); return True   # lower runs first: 1 = someone is watching this (F31), 5 = everything else; ties keep arrival order
def _subsearch(job):
    base, key = bazarr_conf(); lang2 = TWO_LETTER.get(sorted(PREF_SUBS)[0], sorted(PREF_SUBS)[0][:2]); results = []
    from urllib.parse import urlencode
    targets = [("episodes", {"seriesid": job["parent_id"], "episodeid": e}) for e in job["ep_ids"]] if job["kind"] == "series" else [("movies", {"radarrid": job["parent_id"]})]
    for ep, ids in targets:
        q = urlencode({**ids, "language": lang2, "forced": "false", "hi": "false"})
        guard_write(f"PATCH bazarr {ep}/subtitles"); req = urllib.request.Request(f"{base}/api/{ep}/subtitles?{q}", method="PATCH", headers={"X-API-KEY": key})
        try:
            with urllib.request.urlopen(req, timeout=300) as r: results.append(f"HTTP {r.status}")
        except urllib.error.HTTPError as e: results.append(f"HTTP {e.code} {e.read()[:80].decode('utf-8','replace')}".strip())
        except Exception as e: results.append(err_result(e))
    conn = db()
    try:
        got = external_subs(job["path"]) if job.get("path") else set(); ok = bool(got & PREF_SUBS) or "und" in got
        plx = ""
        if ok: resolve_finding(conn, job["fid"]); plx = plex_refresh(job["path"])
        # Q38 (2026-11-18): with Bazarr switched off every request failed, yet the result said "Bazarr keeps searching" and nobody was told
        reached = any(r_.startswith("HTTP 2") for r_ in results)
        res_ = (f"subtitle found: {','.join(sorted(got))}; {plx}" if ok else "no subtitle found yet (Bazarr keeps searching on its schedule)" if reached else (results[0] if results and results[0].startswith("ERROR") else "ERROR " + (results[0] if results else "nothing was sent")))
        record_action(conn, "on", "subsearch", job["app"], job["fid"], job["label"], f"Bazarr search ({lang2}) by {job['actor']}", res_ + " | " + "; ".join(results)[:160])
        refresh_reports(conn)
    finally: conn.close()
@names_who("Bazarr")
def bazarr_call(path, data=None, method=None, timeout=900):
    """Bazarr REST helper (form-encoded like its UI). Returns parsed JSON or None."""
    from urllib.parse import urlencode
    base, key = bazarr_conf()
    body = urlencode(data, doseq=True).encode() if data is not None else None
    if body is not None or (method or "GET").upper() not in ("GET", "HEAD"): guard_write(f"{method or 'POST'} bazarr {path.split('?')[0]}")
    req = urllib.request.Request(f"{base}/api/{path}", data=body, method=method or ("POST" if body is not None else "GET"), headers={"X-API-KEY": key, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(); return json.loads(raw) if raw.strip() else None
# 2026-11-13 (#51): Bazarr's AI subtitles used the wrong audio track on files with a dub. Its list of a file's audio languages has no fixed order:
# a Japanese + Portuguese file was "translated from Portuguese" (Bazarr sent the first track, Japanese, and told Whisper it was Portuguese), and on
# Japanese + English files it transcribed the English dub. Auditarr now checks the track first and makes the subtitle itself from the right one.
def whisper_wanted_track(job, w, pr=None, orig=None):
    """Would Bazarr's whisperai candidate `w` use the wrong audio? -> None (fine, or nothing better) or (stream index, wanted code3, Bazarr's word)."""
    path = job.get("path")
    if not path or not os.path.exists(path): return None
    if orig is None: orig = job_original_lang(job)
    if not orig or orig in ("und", ""): return None
    if pr is None:
        ok, pr = ffprobe(path)
        if not ok: return None
    want = [s_ for s_ in pr.get("streams", []) if s_.get("codec_type") == "audio" and canon((s_.get("tags") or {}).get("language", "und") or "und") == orig]
    if not want: return None   # no track in the original language: Bazarr's choice is as good as any
    info = (w.get("release_info") or [""]); info = info[0] if isinstance(info, list) else str(info)
    m = re.search(r"([A-Za-z ]+?) audio ->", info or "")
    if not m: return None
    said = LANG_NAMES.get(m.group(1).strip().split()[-1].lower(), "")
    if said == orig: return None
    return (want[0]["index"], orig, m.group(1).strip().split()[-1])
def whisper_track_for(job):
    """The original-language track of the job's file (or its first audio track): (stream index, code3, 'own choice'), or None."""
    ok, pr = ffprobe(job["path"])
    if not ok: return None
    a = [s_ for s_ in pr.get("streams", []) if s_.get("codec_type") == "audio"]
    if not a: return None
    orig = job_original_lang(job); hit = next((s_ for s_ in a if orig and canon((s_.get("tags") or {}).get("language", "und") or "und") == orig), None) or a[0]
    return (hit["index"], orig or canon((hit.get("tags") or {}).get("language", "und") or "und"), "own choice")
def ai_made(conn, label, days=30, now=None):
    """'' | 'made' | 'pieces': were AI subtitles made for this title lately, and were they made in pieces (#53)?"""
    r = conn.execute("SELECT result FROM action WHERE kind='whisper' AND label=? AND result LIKE 'whisper subtitle%' AND ts > ? ORDER BY ts DESC LIMIT 1", (label, (now or time.time()) - days * 86400)).fetchone()
    return "" if not r else ("pieces" if " pieces," in r[0] else "made")
def ai_made_map(conn, days=30, now=None):
    """{title: 'made' | 'pieces'} for every title with AI subtitles in the last `days` (the newest one counts), in one query."""
    out = {}
    for label, res in conn.execute("SELECT label, result FROM action WHERE kind='whisper' AND result LIKE 'whisper subtitle%' AND ts > ? ORDER BY ts", ((now or time.time()) - days * 86400,)):
        out[label] = "pieces" if " pieces," in res else "made"
    return out
def job_original_lang(job):
    """The original language of the job's show or movie, from the arr (code3), or None."""
    try:
        apps = arr_apps()
        if job.get("kind") == "series" and job.get("seriesid"): base, key, _ = apps["sonarr"]; x = api(base, key, f"series/{job['seriesid']}")
        elif job.get("radarrid"): base, key, _ = apps["radarr"]; x = api(base, key, f"movie/{job['radarrid']}")
        else: return None
        return canon(LANG_NAME.get((x.get("originalLanguage") or {}).get("name"), "")) or None
    except Exception as e: log("original language:", repr(e)); return None
# ---------- #150: where Whisper is, or that it is not set up ----------
# An outside install got "no Whisper endpoint answered (URLError(gaierror ...))" on every spoken-language and timing check, a traceback in Recent
# errors, and Settings had no place for the address: the built-in addresses are container names that only resolve on one server. The order now:
# Settings → Whisper address (WHISPER_URLS, also on the container) > SUBGEN_URLS on the container > the usual container names, when they resolve
# here (an install that relies on them keeps working with nothing set) > Bazarr's own Whisper provider. None of these: Whisper is not set up,
# a quiet state the job, the row, Setup, Settings and About say in words - never an error, never a traceback.
# QA r7 M4: Docker's name service only knows running containers, so the usual names stop resolving while Whisper is stopped for a backup or an
# update. Addresses that were found here once are kept in Auditarr's own database: when they cannot be found later, Whisper "did not answer"
# (down for now: the night's checks wait in line and run when it is back, nothing is marked checked), never "not set up". Only an install that
# never had a working address is "not set up". After WHISPER_FORGET_DAYS without finding them, they are forgotten.
SAY_WHISPER_OFF = "Whisper is not set up, so nothing was listened to. Add its address in Settings, or turn on Whisper in Bazarr's providers."
SAY_WHISPER_PRESS = "Whisper is not set up, so Auditarr cannot listen to this file. Add its address in Settings, or turn on Whisper in Bazarr's providers."
SAY_WHISPER_NOT_SET_UP = "Whisper is not set up. It is optional and checks subtitle timing and the spoken language. Add its address in Settings, or turn on Whisper in Bazarr's providers."
SAY_WHISPER_IN_USE = "Auditarr uses Whisper at {urls}, {source}."
SAY_WHISPER_FROM = {"settings": "saved in Settings", "container": "set on the container", "names": "found on this Docker network under the usual container names", "bazarr": "taken from Bazarr's Whisper provider",
                    "earlier": "found here before"}
SAY_WHISPER_NO_ANSWER = "Whisper did not answer: {why}"
SAY_WHISPER_LATER = "The check runs again later. If this keeps happening, check the Whisper address in Settings and press Test."
SAY_WHISPER_PRESS_AGAIN = "Press the check again once Whisper answers. If this keeps happening, check the Whisper address in Settings and press Test."   # QA r8 N7: nothing asks again by itself
SAY_WHISPER_CHECK = "Check its address in Settings and press Test."
SAY_WHISPER_DOWN_NOW = "Whisper did not answer at {urls} just now. It worked here before, so the checks that need it wait and run when it is back."
SAY_WHISPER_WAIT = "Whisper cannot be reached right now"
SAY_VERIFY_NO_WHISPER = "Not checked: the file has no subtitles to read and Whisper is not set up to listen. Add its address in Settings, then press 'Check the episode'."
SAY_VERIFY_WHISPER_DOWN = "Not checked: Whisper did not answer when the check listened. The night tries again later, or press 'Check the episode'."
SAY_WHISPER_HOW = "Type the address of your Whisper service, for example http://192.168.1.10:9000. Several go on one line with commas; the first that answers is used."
class WhisperOff(RuntimeError):
    """#150: no Whisper address at all. str() is the plain sentence."""
    def __init__(self): super().__init__(SAY_WHISPER_OFF)
class WhisperDown(RuntimeError):
    """#150: every Whisper address was tried and none gave an answer. str() is the plain sentence; the last error is kept on .last (and as the cause)."""
    def __init__(self, last): self.last = last; super().__init__(SAY_WHISPER_NO_ANSWER.format(why=whisper_why(last)))
def whisper_why(e):
    """What went wrong at a Whisper address, as the first half of a sentence (plain_error's words for a network error)."""
    if isinstance(e, (ConnectionError, TimeoutError, socket.gaierror)) and not isinstance(e, urllib.error.URLError): e = urllib.error.URLError(e)   # the same words as through urlopen
    if isinstance(e, (urllib.error.URLError, http.client.HTTPException)): return plain_error("whisper", e)[0]
    if isinstance(e, ValueError): return "it answered something Auditarr cannot read."
    return "it stopped with an unexpected error."
WHISPER_TROUBLE = (WhisperOff, WhisperDown, urllib.error.URLError, ConnectionError, TimeoutError)   # QA r7 L7: Whisper's trouble only; a missing ffmpeg is not one
def trouble_words(e, night=True):
    """#150: Whisper not set up, or not answering (an outage, a wrong address, or busy past the time limit), in words for a job's result: never the Python error.
    night: the night queued the check, so it picks the file again; anything else (a press, a re-check after a fix) is never asked again by itself (QA r8 N7)."""
    if isinstance(e, WhisperOff): return str(e)
    return f"{e if isinstance(e, WhisperDown) else SAY_WHISPER_NO_ANSWER.format(why=whisper_why(e))} {SAY_WHISPER_LATER if night else SAY_WHISPER_PRESS_AGAIN}"
_RESOLVES = {}; _BZ_WHISPER = {}   # #150: host -> (when, resolves?); (Bazarr address, key) -> (when, Whisper address or "", seconds it is kept)
def resolves(url, fresh=False):
    """Does the host in `url` have an address here? A Docker container name only has one on its own network. Kept 10 minutes, 1 when it did not."""
    try: host = urllib.parse.urlsplit(str(url or "")).hostname or ""
    except ValueError: return False
    if not host: return False
    now = time.time(); hit = _RESOLVES.get(host)
    if hit and not fresh and now - hit[0] < (600 if hit[1] else 60): return hit[1]
    try: socket.getaddrinfo(host, None); ok = True
    except (OSError, UnicodeError, ValueError): ok = False
    _RESOLVES[host] = (now, ok); return ok
def bazarr_side(ep, base):
    """Bazarr's Whisper address as Auditarr reaches it: 'localhost' in Bazarr's settings is the machine Bazarr runs on, so Bazarr's own host takes its place."""
    sp = urllib.parse.urlsplit(ep); bh = urllib.parse.urlsplit(base).hostname or ""
    if (sp.hostname or "").lower() not in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or not bh or bh.lower() in ("localhost", "127.0.0.1", "::1"): return ep
    return urllib.parse.urlunsplit((sp.scheme, (f"[{bh}]" if ":" in bh else bh) + (f":{sp.port}" if sp.port else ""), sp.path, "", "")).rstrip("/")
def bazarr_whisper(fresh=False):
    """The Whisper address in Bazarr's own settings (Settings → Providers → Whisper), when Bazarr is connected and that provider is on; else "".
    Asked at most every 10 minutes (5 when Bazarr did not answer), so a page load never waits on it twice."""
    base, key = bazarr_conf()
    if not base or not key: return ""
    now = time.time(); hit = _BZ_WHISPER.get((base, key))
    if hit and not fresh and now - hit[0] < hit[2]: return hit[1]
    url, keep = "", 600
    try:
        s = bazarr_call("system/settings", timeout=5); s = s.get("data") if isinstance(s, dict) and isinstance(s.get("data"), dict) else s
        s = s if isinstance(s, dict) else {}; gen = s.get("general") if isinstance(s.get("general"), dict) else {}; wai = s.get("whisperai") if isinstance(s.get("whisperai"), dict) else {}
        provs = gen.get("enabled_providers") if isinstance(gen.get("enabled_providers"), list) else []; ep = str(wai.get("endpoint") or "").strip().rstrip("/")
        if "whisperai" in provs and web_address(ep): url = bazarr_side(ep, base)
    except Exception as e: keep = 300; log("Bazarr's Whisper address: Bazarr did not answer -", plain_error("bazarr", e)[0])
    _BZ_WHISPER[(base, key)] = (now, url, keep); return url
WHISPER_FORGET_DAYS = 30
_WS_MEM = {"loaded": False, "urls": [], "source": "", "ts": 0.0, "saver": None}   # QA r7 M4: kv 'whisper_seen', read once per process
def whisper_seen():
    """The Whisper addresses last found by themselves (the usual names, Bazarr's provider), and when: {urls, source, ts}. From Auditarr's own database."""
    if not _WS_MEM["loaded"]:
        try:
            c_ = sqlite3.connect(DB_PATH, timeout=5)   # a plain read: no schema work, never waits on a writer (WAL)
            try: r = c_.execute("SELECT v FROM kv WHERE k='whisper_seen'").fetchone()
            finally: c_.close()
            m = json.loads(r[0]) if r else {}; m = m if isinstance(m, dict) else {}
            _WS_MEM.update(urls=[u for u in m.get("urls") or [] if isinstance(u, str) and web_address(u)], source=str(m.get("source") or ""), ts=float(m.get("ts") or 0))
        except Exception as e: log("Whisper addresses found before:", repr(e))
        _WS_MEM["loaded"] = True
    return _WS_MEM
def whisper_found(urls, source):
    """Addresses found by themselves just now: kept (at most one write an hour while nothing changes). The usual names are kept together, in their order."""
    m = whisper_seen(); now = time.time()
    if source == "names" and m["source"] == "names": urls = [u for u in SUBGEN_DEFAULT if u in urls or u in m["urls"]]
    if urls == m["urls"] and source == m["source"] and now - m["ts"] < 3600: return
    m.update(urls=list(urls), source=source, ts=now)
    def save_(v):   # in the background: a caller inside the night's open write never waits on its own lock
        try:
            c_ = db()
            try: c_.execute("INSERT OR REPLACE INTO kv VALUES('whisper_seen', ?)", (v,)); c_.commit()
            finally: c_.close()
        except Exception as e: log("Whisper addresses found before:", repr(e))
    m["saver"] = threading.Thread(target=save_, args=(json.dumps(dict(urls=urls, source=source, ts=now)),), daemon=True); m["saver"].start()
def whisper_setup(fresh=False):
    """#150: the Whisper addresses the speech checks use, and where they come from -> (urls, 'settings' | 'container' | 'names' | 'bazarr' | 'earlier'), or ([], "")."""
    typed = split_urls(setting("WHISPER_URLS"))
    if typed: return typed, ("settings" if SETTINGS.get("WHISPER_URLS") else "container")
    if SUBGEN_URLS and SUBGEN_URLS != SUBGEN_DEFAULT: return list(SUBGEN_URLS), "container"   # set on the container (or by a test): used as given, like before
    named = [u for u in SUBGEN_DEFAULT if resolves(u, fresh)]   # the usual names: only the ones this network knows
    if named: whisper_found(named, "names"); return named, "names"
    bz = bazarr_whisper(fresh)
    if bz: whisper_found([bz], "bazarr"); return [bz], "bazarr"
    m = whisper_seen()   # QA r7 M4: found here before (a stopped container drops out of Docker's names): Whisper is down for now, not "not set up"
    if m["urls"] and time.time() - m["ts"] < WHISPER_FORGET_DAYS * 86400: return list(m["urls"]), "earlier"
    return [], ""
def whisper_down():
    """QA r7 M4: True while the addresses found here before cannot be found now (a Whisper container stopped for a backup or an update)."""
    urls, src = whisper_setup()
    return src == "earlier" and not any(resolves(u) for u in urls)
def whisper_urls():
    """The addresses to try, first one first. Raises WhisperOff when there is none."""
    urls = whisper_setup()[0]
    if not urls: raise WhisperOff()
    return urls
def whisper_info(fresh=False):
    """What Setup, Settings and About say about Whisper: set up or not, the addresses in use, where they come from, and one sentence."""
    urls, src = whisper_setup(fresh); down = src == "earlier" and not any(resolves(u, fresh) for u in urls)
    return dict(set_up=bool(urls), down=down, urls=urls, source=src, said_from=SAY_WHISPER_FROM.get(src, ""),
                say=SAY_WHISPER_DOWN_NOW.format(urls=", ".join(urls)) if down else SAY_WHISPER_IN_USE.format(urls=", ".join(urls), source=SAY_WHISPER_FROM[src]) if urls else SAY_WHISPER_NOT_SET_UP)
def whisper_probe(url):
    """One look at a Whisper address -> its name and version. Raises like _probe; NotThatApp when what answers is not a Whisper service."""
    try: spec = _probe(f"{url}/openapi.json", timeout=8)   # whisper-asr-webservice and subgen both describe themselves here
    except urllib.error.HTTPError as e:
        if e.code != 404: raise
        spec = None
    if isinstance(spec, dict) and any(str(p).rstrip("/").endswith("/asr") for p in (spec.get("paths") or {})):
        info = spec.get("info") if isinstance(spec.get("info"), dict) else {}; return " ".join(str(x) for x in (info.get("title") or "Whisper", info.get("version") or "") if x)[:60]
    if spec is None:
        st = _probe(f"{url}/status", timeout=8)   # subgen's own status page
        if isinstance(st, dict) and st.get("version"): return str(st["version"])[:60]
    raise NotThatApp()
def test_whisper(typed):
    """Test for the Whisper address box: each address typed (or, with the box empty, each one in use) gets one look. ok = at least one answers."""
    typed = str(typed or "").strip(); urls, src = (split_urls(typed), "") if typed else whisper_setup(fresh=True)
    out = {"kind": "whisper", "ok": False, "endpoints": [], "urls": urls, "said_from": SAY_WHISPER_FROM.get(src, "")}
    if not urls: out.update(error="Whisper is not set up.", fix=SAY_WHISPER_HOW, unset=True); return out
    bad = [u for u in urls if not web_address(u)]
    if bad: out.update(error="That is not a web address.", fix=f"{bad[0][:80]}: {SAY_WHISPER_HOW}"); return out
    for u in urls:
        try: out["endpoints"].append(dict(url=u, ok=True, name=whisper_probe(u)))
        except Exception as e: err, fix = plain_error("whisper", e); out["endpoints"].append(dict(url=u, ok=False, error=err, fix=fix))
    good = [x for x in out["endpoints"] if x["ok"]]; down = [x for x in out["endpoints"] if not x["ok"]]
    if good: out.update(ok=True, name=good[0]["name"], note=" ".join(f"{x['url']}: {x['error']}" for x in down))
    else: out.update(error=down[0]["error"], fix=down[0]["fix"] + (f" ({len(down)} addresses tried.)" if len(down) > 1 else ""))
    return out
def _asr_post(audio, query, timeout=900):
    """POST raw 16 kHz mono s16le audio to the Whisper endpoint (the same call Bazarr makes) -> the answer text."""
    import uuid; bnd = uuid.uuid4().hex; last = None
    body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"a.pcm\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode() + audio + f"\r\n--{bnd}--\r\n".encode()
    for base_url in whisper_urls():
        try:
            req = urllib.request.Request(f"{base_url.rstrip('/')}/asr?{query}", data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
            with urllib.request.urlopen(req, timeout=timeout) as r: return r.read().decode("utf-8", "replace")
        except Exception as e: last = e; log("own whisper:", base_url, repr(e))
    raise WhisperDown(last) from last
PIECE_S = 600   # #53: AI subtitles in 10-minute pieces - Whisper's timestamps slide over a long file (seen 2026-11-13: +5.5 s early in an episode, +0.5 s late)
def srt_cues(txt):
    """[(start, end, text)] from SRT text."""
    out = []
    for blk in re.split(r"\n\s*\n", (txt or "").replace("\r", "")):
        m = re.search(r"(\d+:\d\d:\d\d[,.]\d{1,3})\s*-->\s*(\d+:\d\d:\d\d[,.]\d{1,3})[^\n]*\n?(.*)", blk.strip(), re.S)
        if m and m.group(3).strip(): out.append((_ts(m.group(1)), _ts(m.group(2)), m.group(3).strip()))
    return out
def srt_text(cues):
    def f(t): t = max(0.0, t); ms = int(round(t * 1000)); return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "".join(f"{i}\n{f(a)} --> {f(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(cues, 1))
def stitch_pieces(pieces):
    """pieces: [(offset seconds, srt text)] -> one SRT: each piece's times moved by its offset, in order, a cue never running into the next piece."""
    cues = []
    for i, (off, txt) in enumerate(pieces):
        nxt = pieces[i + 1][0] if i + 1 < len(pieces) else None
        for a, b, t in srt_cues(txt):
            a, b = a + off, b + off
            if nxt is not None: b = min(b, nxt)
            if b > a: cues.append((a, b, t))
    return srt_text(sorted(cues))
def own_ai_subtitle(conn, path, stream_index, orig, why, arrived=None):
    """Make English AI subtitles from one chosen audio track, in 10-minute pieces, and save them next to the video (an existing .en.srt goes to the trash first).
    H8: `arrived()` names subtitles that came in while Whisper listened; asked right before the swap, any answer keeps them and drops the AI ones."""
    t0 = time.time(); lang2 = TWO_LETTER.get(orig)
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", f"0:{stream_index}", "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-acodec", "pcm_s16le", "-"], capture_output=True, timeout=1800, check=True).stdout
    q = f"task={'transcribe' if orig == 'eng' else 'translate'}&output=srt&encode=false" + (f"&language={lang2}" if lang2 else "")
    step = PIECE_S * 32000; pieces = []   # 16 kHz, 16-bit mono = 32000 bytes a second
    for i in range(0, max(len(pcm), 1), step):
        part = pcm[i:i + step]
        if len(part) < 32000: continue   # under a second of audio: nothing to say
        pieces.append((i / 32000, _asr_post(part, q, timeout=1800)))
    srt = stitch_pieces(pieces)
    if "-->" not in srt: raise RuntimeError(f"the Whisper endpoint answered without subtitle lines: {(pieces[0][1] if pieces else '')[:80]!r}")
    dest = os.path.splitext(path)[0] + ".en.srt"; tmp = dest + ".tmp"
    open(tmp, "w", encoding="utf-8").write(srt)
    new = arrived() if arrived else []   # the last look before anything in the folder changes: Whisper took minutes, Bazarr may have found subtitles meanwhile
    if new:
        os.remove(tmp); return kept_words(new, "no AI subtitles were added")
    if os.path.exists(dest): quarantine(conn, dest, f"AI subtitles redone from the {lang_word(orig)} track: {why}", "regrab", sidecars=False)
    os.rename(tmp, dest)
    try: st0 = os.stat(path); os.chmod(dest, 0o664); os.chown(dest, st0.st_uid, st0.st_gid)
    except OSError: pass
    return f"whisper subtitle made by Auditarr from the {lang_word(orig)} track in {len(pieces)} pieces, {(time.time() - t0) / 60:.1f} min ({why})"
def redo_wrong_track_subs(conn, now=None):
    """One time (#51): AI subtitles Bazarr made from the wrong audio track are made again from the original-language track. Only the latest AI
    subtitle of each episode or movie counts, and only when the file really has a track in the original language. Returns how many were queued."""
    if conn.execute("SELECT 1 FROM kv WHERE k='wrong_track_redo_v1'").fetchone(): return 0
    apps = arr_apps(); seen = set(); n = 0
    for app, target, label, res in conn.execute("SELECT app, target, label, result FROM action WHERE kind='whisper' AND result LIKE 'whisper subtitle%' ORDER BY ts DESC").fetchall():
        if (app, str(target)) in seen or app not in ("sonarr", "radarr") or app not in apps: continue
        seen.add((app, str(target))); m = re.search(r"\(([^()]*audio -> [^()]*)\)", res or "")
        if not m: continue
        try:
            base, key, _ = apps[app]
            if app == "sonarr":
                ep = api(base, key, f"episode/{target}"); fpath = (api(base, key, f"episodefile/{ep['episodeFileId']}") or {}).get("path") if ep.get("episodeFileId") else None
                job = dict(type="whisper", kind="series", app=app, seriesid=ep["seriesId"], episodeid=int(target), label=label, path=fpath)
            else:
                mv = api(base, key, f"movie/{target}"); job = dict(type="whisper", kind="movie", app=app, radarrid=int(target), label=label, path=(mv.get("movieFile") or {}).get("path"))
            if whisper_wanted_track(job, {"release_info": [m.group(1)]}):
                job.update(redo=True, actor="redo: the AI subtitles were made from the wrong audio track"); enqueue(job); n += 1
        except Exception as e: log("wrong-track redo:", label, repr(e))
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('wrong_track_redo_v1', ?)", (str(n),)); conn.commit()
    if n: log(f"AI subtitles: {n} made from the wrong audio track are made again")
    return n
# H8 (2026-12-16): an AI-subtitle job runs for minutes and may wait in line for hours. Bazarr (or a person) can put real subtitles in place
# meanwhile, and the job's result then wrote over them (Bazarr saves its AI file under the same name), sent them to the trash (Auditarr's own
# AI subtitles replace the .en.srt) or sat next to them as the file players pick. A real subtitle beats an AI one: the job looks at the disk and at
# Bazarr's history when it starts and right before anything is written, and keeps what arrived.
KEPT_NEW_SUBS = "not done: subtitles arrived while the AI ones were being made"   # 'not done' never counts as AI subtitles made, never retires the button
REAL_SUB_ACTIONS = {1, 2, 3, 4, 6, 7}   # Bazarr history: downloaded, manual, upgraded, uploaded, translated, extracted from the file (0 = deleted, 5 = re-timed)
def kept_words(names, then): return f"{KEPT_NEW_SUBS} ({', '.join(names)[:90]}), so they were kept and {then}"
def viewer_subs(path):
    """The video's own subtitle files a viewer would use - a preferred language or no language in the name, never forced: {name: [size, mtime_ns]}.
    No inode: a FUSE share (Unraid's user shares) may number a file anew after a while, and a changed number would look like a new file."""
    if not path: return {}
    d, base = os.path.split(path); stem = os.path.splitext(base)[0]; out = {}
    try: names = os.listdir(d)
    except OSError: return out
    for n in sidecar_names(names, base):
        ext = os.path.splitext(n)[1].lower(); rest = n[len(stem):len(n) - len(ext)].strip(".").lower().split(".")
        if ext not in SUB_EXT or "forced" in rest: continue
        tags = [t for t in rest if t not in ("hi", "sdh", "cc", "default")]; lang = canon(tags[0]) if tags and len(tags[0]) in (2, 3) else "und"
        if lang not in PREF_SUBS and lang != "und": continue
        try: st = os.stat(os.path.join(d, n)); out[n] = [st.st_size, st.st_mtime_ns]
        except OSError: pass
    return out
def subs_changed(now, before):
    """Names in `now` that are new or changed since `before` (two viewer_subs() answers), sorted. None on either side = nothing to compare."""
    if before is None or now is None: return []
    return sorted(n for n, sig in now.items() if list(before.get(n) or []) != list(sig))
def subs_arrived(path, before): return subs_changed(viewer_subs(path) if path else None, before)
def bazarr_real_rows(rows, seen):
    """Bazarr history rows not in `seen` (row identities) that put a subtitle a viewer would use in place, from any source but Whisper."""
    out = []
    for r in rows or []:
        if (r.get("id"), r.get("parsed_timestamp") or r.get("timestamp"), r.get("subtitles_path")) in seen or r.get("provider") == "whisperai": continue
        try: act = int(r.get("action"))
        except (TypeError, ValueError): act = 1
        lg = r.get("language"); lg = lg if isinstance(lg, dict) else {"code2": str(lg or "").split(":")[0], "forced": ":forced" in str(lg or "")}
        code = canon(str(lg.get("code3") or lg.get("code2") or "")) or "und"
        if act in REAL_SUB_ACTIONS and not lg.get("forced") and (code in PREF_SUBS or code == "und"): out.append(r)
    return out
def keep_real_over_ai(conn, path, ai_name, real, caught):
    """H8, Bazarr's AI subtitles landed after real ones arrived during the transcription. `real`: names of those real files; `caught`: the copy of
    each, taken when Bazarr reported it and before the AI file landed. The AI file goes to the trash; a real file it was saved over comes back.
    -> words for Actions, or None when there is nothing to keep (the AI subtitles stand)."""
    d = os.path.dirname(path); ai = os.path.join(d, ai_name) if ai_name else ""
    if not ai or not os.path.isfile(ai): return None
    others = sorted(n for n in real if n != ai_name and os.path.isfile(os.path.join(d, n)))
    if ai_name in real:   # Bazarr saved its AI file under the real one's name
        copy = caught.get(ai_name)
        if copy is not None and open(ai, "rb").read() == copy: return kept_words(sorted(real), "no AI subtitles were added")   # the real one came last: it is what is there
        if copy is None and not others: return None   # nothing to put back: the AI file is the only subtitle there now
        quarantine(conn, ai, "AI subtitles saved over subtitles Bazarr found while they were being made", "regrab", sidecars=False)
        if copy is not None:
            open(ai + ".tmp", "wb").write(copy); os.rename(ai + ".tmp", ai)
            try: st0 = os.stat(path); os.chmod(ai, 0o664); os.chown(ai, st0.st_uid, st0.st_gid)
            except OSError: pass
        return kept_words(sorted(real) if copy is not None else others, "the AI ones went to the trash")   # without a copy the one written over is lost: name only what is there
    if not others: return None
    quarantine(conn, ai, "AI subtitles next to subtitles that arrived while they were being made", "regrab", sidecars=False)   # players would pick the AI file
    return kept_words(others, "the AI ones went to the trash")
def _whisper_job(job):
    """Ask Bazarr for the whisperai candidate of one episode/movie and download it (this is the slow part: Whisper runs on the whole episode)."""
    kind = job["kind"]; t0 = time.time(); path = job.get("path")
    hist_path = f"episodes/history?episodeid={job.get('episodeid')}&start=0&length=20" if kind == "series" else f"movies/history?radarrid={job.get('radarrid')}&start=0&length=20"
    def hist():
        """Bazarr's newest history rows for this episode or movie, or None when Bazarr does not answer."""
        try: return (bazarr_call(hist_path, timeout=60) or {}).get("data", [])
        except Exception: return None
    rid = lambda r: (r.get("id"), r.get("parsed_timestamp") or r.get("timestamp"), r.get("subtitles_path"))
    def whisper_done_since(ts, rows=None):
        rows = hist() if rows is None else rows
        def _ts(r_):   # Bazarr's 'timestamp' is prose ("7 minutes ago"); 'parsed_timestamp' is '%m/%d/%y %H:%M:%S' local time
            for v, fmt in ((r_.get("parsed_timestamp"), "%m/%d/%y %H:%M:%S"), (r_.get("timestamp"), None)):
                if v is None: continue
                try: return datetime.datetime.strptime(str(v), fmt).timestamp() if fmt else float(v)
                except (TypeError, ValueError): continue
            return 0
        return any(r.get("provider") == "whisperai" and _ts(r) >= ts - 5 for r in rows or [])
    def whisper_rows(rows):
        """Identity of every whisperai history row: Bazarr may live in another time zone, so 'landed' means a row that was not there before, not a clock comparison."""
        return None if rows is None else {rid(r) for r in rows if r.get("provider") == "whisperai"}
    subs0 = job.get("subs0")   # H8: the subtitles the job may replace, noted when it was queued
    if subs0 is None and path: subs0 = viewer_subs(path)   # queued by an older build: what arrives from now on still counts
    seen0 = None
    def found(rows, now_subs):
        """Subtitles a viewer would use that arrived since the job was queued: Bazarr's new downloads in `rows`, new or changed files in `now_subs`."""
        got = {os.path.basename(str(r.get("subtitles_path") or "")) or "a subtitle from Bazarr" for r in bazarr_real_rows(rows, seen0)} if rows is not None and seen0 is not None else set()
        return sorted(got | set(subs_changed(now_subs, subs0)))
    def arrived():
        rows = hist() if seen0 is not None else None
        return found(rows, viewer_subs(path) if path else None)   # the disk is looked at last, closest to the write
    try:
        rows0 = hist(); seen0 = None if rows0 is None else {rid(r) for r in rows0}   # what Bazarr had done for this title when the job started
        new = subs_arrived(path, subs0)   # the job may have waited hours in line
        if not job.get("redo") and whisper_done_since(time.time() - 86400, rows0 or []): result = "skipped - a Whisper subtitle was already made for this in the last 24 h"
        elif new: result = kept_words(new, "no AI subtitles were added")
        else:
            rows = bazarr_call(f"providers/episodes?episodeid={job['episodeid']}" if kind == "series" else f"providers/movies?radarrid={job['radarrid']}", timeout=900)
            rows = rows if isinstance(rows, list) else (rows or {}).get("data", [])
            w = next((r for r in rows if r.get("provider") == "whisperai"), None)
            own = whisper_wanted_track(job, w) if w else None
            if w and not own and job.get("pieces") and job.get("path"): own = whisper_track_for(job)   # #53: the AI subtitles drifted - make them again in pieces
            new = arrived() if own else []   # Bazarr's search for candidates can take minutes too: look again before Whisper starts
            if not w: result = "FAILED Bazarr offered no AI subtitles for this file: its speech-to-text provider (Whisper in Bazarr's Settings → Providers) is off or not answering."
            elif new: result = kept_words(new, "no AI subtitles were added")
            elif own:
                c_ = db()
                try: result = own_ai_subtitle(c_, job["path"], own[0], own[1], ("made again in 10-minute pieces because the last AI subtitles drifted" if own[2] == "own choice" else f"Bazarr would have used the {own[2]} track"), arrived=arrived); c_.commit()
                finally: c_.close()
            else:
                form = {"hi": "false", "forced": "false", "original_format": "false", "provider": "whisperai", "subtitle": w["subtitle"]}
                rows1 = hist(); subs1 = viewer_subs(path) if path else None   # the last look before Bazarr is asked, and what the wait compares with
                new = found(rows1, subs1); before = whisper_rows(rows1) or set(); seen1 = {rid(r) for r in rows1} if rows1 is not None else seen0
                if new: result = kept_words(new, "no AI subtitles were added")
                else:
                    if kind == "series": form.update(seriesid=job["seriesid"], episodeid=job["episodeid"]); bazarr_call("providers/episodes", form, "POST", timeout=600)
                    else: form.update(radarrid=job["radarrid"]); bazarr_call("providers/movies", form, "POST", timeout=600)
                    # Bazarr answers immediately and transcribes in the background: wait for the history entry so jobs run one at a time
                    deadline = time.time() + 50 * 60; ok = False; real = set(); caught = {}; ai_row = None
                    while time.time() < deadline:
                        time.sleep(10); rows_ = hist()
                        if rows_ is None: continue
                        landed = [r for r in rows_ if r.get("provider") == "whisperai" and rid(r) not in before]
                        for r in bazarr_real_rows(rows_, seen1) if seen1 is not None else []:   # H8: Bazarr found real subtitles while it transcribes
                            n_ = os.path.basename(str(r.get("subtitles_path") or ""))
                            if not n_ or n_ in real: continue
                            real.add(n_); p_ = os.path.join(os.path.dirname(path), n_) if path else ""
                            if not landed and p_ and os.path.isfile(p_) and os.path.getsize(p_) < 8e6: caught[n_] = open(p_, "rb").read()   # a copy, in case the AI file is saved over it
                        if landed or whisper_done_since(t0, rows_):
                            ok = True; ai_row = (landed or [r for r in rows_ if r.get("provider") == "whisperai"] or [None])[0]; break
                    result = (f"whisper subtitle landed after {(time.time()-t0)/60:.1f} min" if ok else "submitted to Bazarr, still transcribing after 50 min (check Bazarr history later)") + f" ({w.get('release_info', [''])[0] if w.get('release_info') else 'translate/transcribe'})"
                    if ok and path:
                        ai_name = os.path.basename(str((ai_row or {}).get("subtitles_path") or "")) or None
                        real |= {n_ for n_ in subs_arrived(path, subs1) if ai_name and n_ != ai_name}   # a person's file, or Bazarr's under another name
                        if real:
                            c_ = db()
                            try: kept = keep_real_over_ai(c_, path, ai_name, real, caught); c_.commit()
                            finally: c_.close()
                            result = kept or f"whisper subtitle landed after {(time.time()-t0)/60:.1f} min, but subtitles that arrived meanwhile could not be kept ({', '.join(sorted(real))[:80]})"
    except (WhisperOff, WhisperDown) as e: result = f"FAILED {e}" + ("" if isinstance(e, WhisperOff) else f" {SAY_WHISPER_CHECK}")   # #150: Auditarr's own Whisper (the 'in pieces' path) could not be reached: in words, no traceback
    except Exception as e: result = err_result(e)
    conn = db()
    try:
        record_action(conn, "on", "whisper", job["app"], job.get("episodeid") or job.get("radarrid"), job["label"], f"Whisper subtitles via Bazarr by {job['actor']}", result[:200])
        if job.get("path"):
            kept = result.startswith(KEPT_NEW_SUBS)   # H8: real subtitles are there now - the rows close, their timing is checked, and nothing failed
            if kept or result.startswith("whisper subtitle") or result.startswith("skipped - a Whisper subtitle was already made"):
                for (fid_,) in conn.execute("SELECT id FROM finding WHERE resolved_at IS NULL AND path=? AND check_code IN ('NO_SUBS','UND_AUDIO_NO_SUBS')", (job["path"],)).fetchall(): resolve_finding(conn, fid_, "subtitles arrived" if kept else "AI subtitles made")
                if result.startswith("whisper subtitle"): recheck_timing(conn, job["path"], "re-check after AI subtitles")   # #53: a skipped press changed nothing: nothing to re-check
                elif kept: recheck_timing(conn, job["path"], "re-check after new subtitles")   # a verdict belongs to the file it was made on
                fix_ok(conn, "whisper", job["path"])
                conn.execute("DELETE FROM probe WHERE path=?", (job["path"],)); conn.commit(); refresh_reports(conn)
            elif not result.startswith("submitted to Bazarr"): clear_working(conn, path=job["path"]); fix_failed(conn, "whisper", job["path"], result); conn.commit(); refresh_reports(conn)
            plex_refresh(job["path"])
    finally: conn.close()
def recheck_timing(conn, path, why):
    """2026-11-12: AI subtitles landed for a file whose subtitles were out of sync, and the row stayed open with the old verdict. A new external
    subtitle is what the timing check judges first, so check again: the row clears if the new file fits."""
    rows = conn.execute("SELECT app, fid, label FROM finding WHERE resolved_at IS NULL AND path=? AND check_code='SUBS_OUT_OF_SYNC'", (path,)).fetchall()
    for app_, afid_, label_ in rows: enqueue(dict(type="subsync", fid=afid_, app=app_, path=path, label=label_, actor=why, prio=3))
    return len(rows)
def ui_whisper(conn, body, actor):
    """{show, season?} -> queue a Whisper subtitle for every episode of that show (or season); {movie} for a Radarr title."""
    apps = arr_apps(); q = (body.get("show") or body.get("movie") or "").strip().lower(); season = body.get("season")
    if not q: return 400, {"error": "need show or movie"}
    if not bazarr_conf()[1]: return 400, {"error": "no Bazarr API key"}
    jobs = []
    if body.get("movie"):
        base, key, _ = apps["radarr"]; m = next((x for x in api(base, key, "movie") if x["title"].lower().startswith(q)), None)
        if not m: return 404, {"error": f"no Radarr movie starting with {q!r}"}
        jobs.append(dict(type="whisper", kind="movie", app="radarr", radarrid=m["id"], label=f"{m['title']} ({m.get('year')})", path=(m.get("movieFile") or {}).get("path"), actor=actor))
    else:
        base, key, _ = apps["sonarr"]; srs = next((x for x in api(base, key, "series") if x["title"].lower().startswith(q)), None)
        if not srs: return 404, {"error": f"no Sonarr series starting with {q!r}"}
        eps = bazarr_call(f"episodes?seriesid[]={srs['id']}").get("data", [])
        try:   # our path for each episode (Bazarr's own mounts differ), so the job can close the file's rows and re-check its timing
            fpath = {x["id"]: x.get("path") for x in api(base, key, f"episodefile?seriesId={srs['id']}") or []}
            ep_path = {x["id"]: fpath.get(x.get("episodeFileId")) for x in api(base, key, f"episode?seriesId={srs['id']}") or []}
        except Exception as e: log("whisper show paths:", repr(e)); ep_path = {}
        for e in sorted(eps, key=lambda e: (e["season"], e["episode"])):
            if season not in (None, "", 0) and int(e["season"]) != int(season): continue
            if not e.get("path"): continue
            jobs.append(dict(type="whisper", kind="series", app="sonarr", seriesid=srs["id"], episodeid=e["sonarrEpisodeId"], label=f"{srs['title']} S{e['season']:02d}E{e['episode']:02d}", path=ep_path.get(e["sonarrEpisodeId"]), actor=actor))
    if not jobs: return 404, {"error": "nothing matched (no files in Bazarr for that selection)"}
    ahead = SUB_Q.qsize()
    for j in jobs: enqueue(j)
    record_action(conn, "on", "whisper", jobs[0]["app"], len(jobs), jobs[0]["label"].rsplit(" S", 1)[0] if jobs[0]["kind"] == "series" else jobs[0]["label"], f"queued by {actor}", f"{len(jobs)} episode(s)/movie(s) queued; ~12 min each on CPU"); refresh_reports(conn)
    return 200, {"ok": True, "queued": len(jobs), "note": f"{len(jobs)} queued" + (f" behind {ahead} other job(s)" if ahead else "") + "; results appear in Actions as 'whisper'"}
# ---------- #140: import checks wait in one line ----------
# A season pack is one Download message per episode within seconds. Each message used to start its own check at once: dozens of threads, each listing the
# whole series, reading the same files, asking Bazarr and rebuilding the reports - enough to use up the container's memory. Now a message only adds its
# file to the one waiting check of that title, and IMPORT_CHECKS checks run at a time. The line is the jobs table, so it survives a restart.
IMPORT_JOB = "import-check"
IMPORT_Q = queue.PriorityQueue()
def _import_checks():
    try: return max(1, min(4, int(E("IMPORT_CHECKS", "1") or 1)))
    except ValueError: return 1
IMPORT_CHECKS = _import_checks()   # how many import checks run at the same time (1 to 4)
IMPORT_SETTLE_S = 8        # after the last message for a title: let the arr finish renaming / Plex start scanning
IMPORT_SETTLE_MAX_S = 45   # ...but a title whose messages keep coming is checked at most this long after its first one
IMPORT_RESTARTS_MAX = 2    # a check that was running at this many restarts is left to the nightly run (it may be what stops the app)
_IMPORT_LOCK = threading.Lock(); _IMPORT_WAITING = {}   # (app, title id) -> its job that has not started yet
def _import_key(job): return (str(job.get("app")), str(job.get("parent_id")))
def _job_save(job):
    """Write a job's changed details back to its row (an import check gains files while it waits)."""
    jid = job.get("_id")
    if jid is None: return
    try:
        c_ = db()
        try: c_.execute("UPDATE jobs SET job=? WHERE id=?", (json.dumps({k: v for k, v in job.items() if k != "_id"}), jid)); c_.commit()
        finally: c_.close()
    except Exception as e: log(f"job {jid}: could not save its details: {e!r}")
def queue_import_check(app, parent_id, path, reason, title=""):
    """One import message. -> True when it started a new check in the line, False when it joined the check already waiting for that title."""
    now = time.time(); p_ = os.path.normpath(path) if path else None
    with _IMPORT_LOCK:
        job = _IMPORT_WAITING.get((str(app), str(parent_id)))
        if job is not None:   # the same title again before its check started: one more file for that check (the same file twice is one file)
            if p_ is None: job["whole"] = True
            elif p_ not in job["paths"]: job["paths"].append(p_)
            if reason not in job["reasons"]: job["reasons"].append(reason)
            job["events"] = int(job.get("events") or 1) + 1; job["last"] = now; _job_save(job); return False
        job = dict(type=IMPORT_JOB, app=app, parent_id=parent_id, paths=[p_] if p_ else [], whole=p_ is None, reasons=[reason], events=1, first=now, last=now, label=title or f"{app} {parent_id}", actor="import hook")
        _IMPORT_WAITING[_import_key(job)] = job
        try: enqueue(job)
        except Exception: _IMPORT_WAITING.pop(_import_key(job), None); raise
    return True
def import_settle(job, now=None):
    """Seconds an import check still gives the arr before it starts (0 for every other job, and for a check from before a restart)."""
    if job.get("type") != IMPORT_JOB: return 0
    return max(0.0, min(float(job.get("last") or 0) + IMPORT_SETTLE_S, float(job.get("first") or 0) + IMPORT_SETTLE_MAX_S) - (now or time.time()))
def _import_job(job):
    with _IMPORT_LOCK:   # from here on a new message for this title starts a new check: this one has its list of files
        if _IMPORT_WAITING.get(_import_key(job)) is job: _IMPORT_WAITING.pop(_import_key(job))
        paths = None if job.get("whole") else list(job.get("paths") or [])
    return audit_one(job["app"], job["parent_id"], paths, "+".join(job.get("reasons") or ["download"]), job=job)
def start_import_workers():
    for _ in range(IMPORT_CHECKS): threading.Thread(target=sub_worker, args=(IMPORT_Q,), daemon=True).start()
def enqueue(job):
    if getattr(_REQ, "press", False): job.setdefault("pressed", True)   # F21: queued while answering a page request = a person pressed it
    if job.get("type") == "whisper" and job.get("path"):
        job.setdefault("subs0", viewer_subs(job["path"]))   # H8: the subtitles this job may replace; what arrives after this is kept
        try:
            c_ = db()
            if mark_working(c_, "AI subtitles queued", path=job["path"]): refresh_reports(c_)
            c_.close()
        except Exception as e: log("mark working:", repr(e))
    """Persist then queue. Jobs survive restarts (re-queued by requeue_jobs at startup)."""
    conn = db()
    try: cur = conn.execute("INSERT INTO jobs(ts, job, status) VALUES(?,?,'queued')", (time.time(), json.dumps(job))); conn.commit(); job["_id"] = cur.lastrowid
    finally: conn.close()
    _put(job)
def jobs_waiting(conn, type_):
    """QA r8 M1: the jobs of one kind that are queued or running now (Auditarr's jobs table) -> [job dict]."""
    return [j for j in (_jload(raw) for (raw,) in conn.execute("SELECT job FROM jobs WHERE status IN ('queued','running') AND job LIKE ?", (f'%"type": "{type_}"%',))) if j.get("type") == type_]
def check_key(job):
    """QA r8 M1: what a timing or spoken-language check is about: one file (subsync), one row (langdetect)."""
    return (job.get("type"), job.get("app"), job.get("fid")) if job.get("type") == "subsync" else (job.get("type"), job.get("finding"))
def drop_twin_checks(conn):
    """QA r8 M1: while a Whisper that was down held them, every night queued the same timing and spoken-language checks again. Of the queued
    checks for one file (or one row), the most urgent stays (lowest priority number, then the oldest); the night's own copies of it go, never a
    press or a re-check. Run at every start, so a pile-up from before this fix is gone after the update. -> how many went"""
    rows = conn.execute("SELECT id, job FROM jobs WHERE status='queued' AND (job LIKE ? OR job LIKE ?) ORDER BY id", ('%"type": "subsync"%', '%"type": "langdetect"%')).fetchall()
    groups = {}
    for jid, raw in rows:
        j = _jload(raw)
        if j.get("type") not in ("subsync", "langdetect"): continue
        try: pr = int(j.get("prio", 5))
        except (TypeError, ValueError): pr = 5
        groups.setdefault(check_key(j), []).append((pr, jid, j))
    drop = [jid for g in groups.values() for _, jid, j in sorted(g)[1:] if j.get("actor") == "nightly"]
    for i in range(0, len(drop), 400): conn.execute(f"DELETE FROM jobs WHERE status='queued' AND id IN ({','.join('?' * len(drop[i:i + 400]))})", drop[i:i + 400])
    return len(drop)
def requeue_jobs():
    if E("JOBS", "on") == "off": log("JOBS=off: queued subtitle/verify jobs are left for production (staging never talks to Bazarr/Whisper)"); return
    conn = db()
    try:
        # #98: a job that was running when the process stopped did not finish: it waits its turn again. Left 'running' with its old start time,
        # the page counted every minute it then waited (behind other jobs, or while Plex played) as running time.
        for jid, raw in conn.execute("SELECT id, job FROM jobs WHERE status='running' AND job LIKE ?", (f'%"type": "{IMPORT_JOB}"%',)).fetchall():
            # #140: an import check that was running when the app stopped may be why it stopped. It gets one more try, then the nightly run covers the title.
            j = _jload(raw); j["restarts"] = int(j.get("restarts") or 0) + 1; gave_up = j["restarts"] >= IMPORT_RESTARTS_MAX
            conn.execute("UPDATE jobs SET job=?, status=?, done_at=? WHERE id=?", (json.dumps(j), "failed" if gave_up else "running", time.time() if gave_up else None, jid))
            if gave_up: log(f"import hook: the check of {j.get('label')} was running at {j['restarts']} restarts - left to the nightly run")
        conn.execute("UPDATE jobs SET status='queued', started_at=NULL WHERE status='running'"); conn.commit()
        twins = drop_twin_checks(conn); conn.commit()   # QA r8 M1
        if twins: log(f"{twins} timing or spoken-language check(s) the night had queued again for the same file dropped - one of each still waits")
        rows = conn.execute("SELECT id, job FROM jobs WHERE status='queued' ORDER BY id").fetchall()
    finally: conn.close()
    n = 0
    for jid, raw in rows:
        try:
            j = json.loads(raw); j["_id"] = jid
            if j.get("type") == IMPORT_JOB:
                with _IMPORT_LOCK: _IMPORT_WAITING.setdefault(_import_key(j), j)   # messages after the restart join it
            n += 1 if _put(j) else 0
        except Exception: pass
    if n: log(f"re-queued {n} subtitle job(s) from before the restart")
# ---------- #98: a total time budget for the content check ----------
# urllib's timeout counts per read, not per request: a busy speech-to-text engine that keeps the connection open, or answers a little at a
# time, held one content check for hours. Every step of the check now takes its time from one budget, and the check stops when it is spent.
VERIFY_BUDGET_S = 1800   # three 90-second clips = 4.5 minutes of speech; a CPU engine with a large model needs about 10-20 minutes for that. Half an
                         # hour also covers seeks on a slow disk and a short wait behind another job. Slower than that, the engine needs a GPU or a smaller model
VERIFY_SLOW_MARK = "[check took too long"   # the row's detail starts with this after a check ran out of time (never a verdict)
def say_verify_slow():
    """The plain sentence for a content check that ran out of time."""
    return f"The content check took over {VERIFY_BUDGET_S // 60} minutes, so nothing was decided. A GPU or a smaller speech-to-text model makes it quick."
class TooSlow(BaseException):
    """The content check spent its time budget. A BaseException on purpose, like a cancellation: the `except Exception` blocks inside the check
    (a failed clip, an unreadable neighbour file) must not swallow it and go on to a verdict built from half the evidence."""
_BUDGET = threading.local()   # .until = when the running content check must stop (per worker thread; unset outside a content check)
def budget_spent(): u = getattr(_BUDGET, "until", None); return u is not None and time.time() >= u
def budget_left(cap):
    """How long the next step may take: `cap` seconds, or less when the content check's budget ends sooner. Outside a content check: `cap`.
    Raises TooSlow once the budget is spent, so no new step starts."""
    u = getattr(_BUDGET, "until", None)
    if u is None: return cap
    left = u - time.time()
    if left <= 0: raise TooSlow()
    return min(cap, left)
def run_capped(cmd, cap, text=False):
    """subprocess.run(capture_output=True) that keeps to the budget. On a timeout the child is killed and reaped, waiting at most 10 s more:
    a process stuck on a dead network share cannot be reaped, and is left to the system rather than holding the job for good."""
    t = budget_left(cap); p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text)
    try: out, err = p.communicate(timeout=t)
    except BaseException as e:
        p.kill()
        try: p.communicate(timeout=10)
        except Exception: log(f"{os.path.basename(cmd[0])} (pid {p.pid}) did not stop after a kill; left to the system")
        if isinstance(e, subprocess.TimeoutExpired) and budget_spent(): raise TooSlow() from e
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
import http.client, socket
class _WatchedConn:
    """An HTTP(S) connection that hands its socket to a watchdog, so a request can be cut off at a total deadline."""
    def __init__(self, host, box=None, **kw): super().__init__(host, **kw); self._box = box
    def connect(self):
        super().connect()
        if self._box is not None: self._box.append(self.sock)
class _WatchedHTTP(_WatchedConn, http.client.HTTPConnection): pass
class _WatchedHTTPS(_WatchedConn, http.client.HTTPSConnection): pass
class _WatchedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, box): super().__init__(); self.box = box
    def http_open(self, req): return self.do_open(_WatchedHTTP, req, box=self.box)
class _WatchedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, box): super().__init__(); self.box = box
    def https_open(self, req): return self.do_open(_WatchedHTTPS, req, box=self.box, context=self._context)
def post_within(url, body, headers, cap):
    """POST and read the whole answer within `cap` seconds in all (and within the content check's budget) -> the answer text. A timer shuts the
    connection when the time is up, so neither a silent engine nor one that answers a byte at a time can hold the request any longer."""
    t = budget_left(cap); box = []; t0 = time.time()
    def cut():
        for s_ in box:
            try: s_.shutdown(socket.SHUT_RDWR)
            except OSError: pass
    timer = threading.Timer(t, cut); timer.daemon = True; timer.start()
    try:
        opener = urllib.request.build_opener(_WatchedHTTPHandler(box), _WatchedHTTPSHandler(box))
        with opener.open(urllib.request.Request(url, data=body, method="POST", headers=headers), timeout=t) as r: raw = r.read()
        if time.time() - t0 < t - 0.2: return raw.decode("utf-8", "replace")
        err = None   # the answer ended because the time was up: it may be cut short
    except Exception as e: err = e
    finally:
        timer.cancel(); cut()
    if time.time() - t0 < t - 0.2: raise err
    if budget_spent(): raise TooSlow() from err
    raise TimeoutError(f"no full answer within {t:.0f} s") from err
# ---------- verify content: does the dialogue match the episode? ----------
STOP = {"the", "and", "that", "this", "with", "have", "from", "they", "their", "them", "will", "what", "when", "where", "which", "while", "about", "after", "before", "into", "than", "then",
        "there", "here", "been", "being", "were", "was", "are", "his", "her", "she", "him", "you", "your", "but", "not", "for", "who", "how", "all", "one", "two", "out", "has", "had", "can",
        "episode", "part", "season", "series", "anime", "show", "story", "it's", "don't", "i'm", "we're", "that's", "just", "like", "know", "want", "going", "really", "very", "also", "only", "more", "some", "any", "get", "got", "let", "now", "yes", "okay", "right", "well", "come", "back", "take", "make", "made", "think", "thing", "things", "something", "someone", "because", "could", "would", "should", "even", "still", "much", "many", "most", "other", "over", "under", "again", "away", "down", "off", "own", "too", "why", "did", "does", "doing", "done", "say", "said", "tell", "told", "see", "saw", "look", "looks", "looking", "way", "time", "day", "night", "man", "girl", "boy", "people", "life", "world", "new", "old", "good", "bad", "big", "little", "long", "first", "last", "next", "every", "each"}
def _toks(text): return [t for t in re.findall(r"[a-z][a-z'\-]{2,}", (text or "").lower()) if t not in STOP]
def _names(text): return {w.lower() for w in re.findall(r"\b[A-Z][a-z]{2,}\b", text or "")} - STOP
def _dialogue_sample(path, start, dur, sub_stream=None, sidecar=None, lang2="en", translate=False, audio_stream=None):
    """Text spoken between start and start+dur: embedded English subs, else sidecar srt, else Whisper via subgen."""
    if sub_stream is not None:
        o = run_capped(["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", path, "-map", f"0:{sub_stream}", "-f", "srt", "-"], 180, text=True).stdout
        txt = " ".join(re.sub(r"<[^>]*>|\{[^}]*\}|\\N", " ", "\n".join(b.split("\n")[2:])) for b in o.split("\n\n") if "-->" in b)
        if len(txt) > 80: return txt, "subs"
    if sidecar and os.path.exists(sidecar):
        out = []
        for b in open(sidecar, errors="replace").read().split("\n\n"):
            m = re.search(r"(\d\d):(\d\d):(\d\d)[,.]\d+ -->", b)
            if m and start <= int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) <= start + dur: out.append(" ".join(b.split("\n")[2:]))
        txt = re.sub(r"<[^>]*>", " ", " ".join(out))
        if len(txt) > 80: return txt, "sidecar"
    urls = whisper_urls(); wav = os.path.join(CONFIG_DIR, f"verify-{os.getpid()}-{int(start)}.wav")   # #150: no Whisper, no audio cut
    try:
        run_capped(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", str(dur), "-i", path] + (["-map", f"0:{audio_stream}"] if audio_stream is not None else []) + ["-vn", "-ac", "1", "-ar", "16000", wav], 300)
        import uuid; bnd = uuid.uuid4().hex; body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode() + open(wav, "rb").read() + f"\r\n--{bnd}--\r\n".encode()
        q = f"task={'translate' if translate else 'transcribe'}&output=txt&encode=false" + (f"&language={lang2}" if lang2 else "")
        last = None
        for base_url in urls:   # #98: 900 s for the whole answer, never past the check's budget; TooSlow (budget spent) skips the other engines
            try: return post_within(f"{base_url.rstrip('/')}/asr?{q}", body, {"Content-Type": f"multipart/form-data; boundary={bnd}"}, 900), "whisper"
            except Exception as e: last = e; log("verify whisper:", base_url, repr(e))
        raise WhisperDown(last) from last
    finally:
        try: os.remove(wav)
        except OSError: pass
def _shingles(text, k=5):
    w = re.findall(r"[a-z']+", (text or "").lower()); return {" ".join(w[i:i + k]) for i in range(max(0, len(w) - k + 1))}
def _file_sub_text(path):
    """Full English (or untagged) text subtitle of a file as plain text, or '' if none. Picks the dialogue-densest track."""
    ok, pr = ffprobe(path)
    if not ok: return ""
    subs = [st for st in pr.get("streams", []) if st.get("codec_type") == "subtitle" and st.get("codec_name") in TEXT_SUB_CODECS and canon((st.get("tags") or {}).get("language", "und") or "und") in ("eng", "und") and not is_signs(st)]
    best = ""
    for st in subs:
        o = run_capped(["ffmpeg", "-v", "error", "-i", path, "-map", f"0:{st['index']}", "-f", "srt", "-"], 300, text=True).stdout
        if o.count("-->") > best.count("-->"): best = o
    if best:
        o = best
        return " ".join(re.sub(r"<[^>]*>|\{[^}]*\}|\\N", " ", "\n".join(b.split("\n")[2:])) for b in o.split("\n\n") if "-->" in b)
    stem = os.path.splitext(path)[0]; sc = next((c for c in (stem + ".en.srt", stem + ".eng.srt", stem + ".srt") if os.path.exists(c)), None)
    if sc: return re.sub(r"<[^>]*>", " ", " ".join(" ".join(b.split("\n")[2:]) for b in open(sc, errors="replace").read().split("\n\n") if "-->" in b))
    return ""
def sample_failed(frac, e, wt):
    """One details line for a content-check sample that failed. Whisper not set up or not answering is said in words and remembered in `wt` (#150)."""
    if isinstance(e, (WhisperOff, WhisperDown)): wt.append(e); return f"{int(frac*100)}%: sample failed: {e}"
    return f"{int(frac*100)}%: sample failed {e!r}"
def no_dialogue(wt, samples=3):
    """The conclusion when no sample gave usable dialogue. Every sample stopped at Whisper (#150): no verdict is kept, and the night checks again once Whisper is there (fix_wait)."""
    if len(wt) < samples: return "inconclusive - no usable dialogue"
    return "inconclusive - Whisper is not set up" if all(isinstance(e, WhisperOff) for e in wt) else "inconclusive - Whisper did not answer"
def verify_movie(app, fid, path, parent_id, apps):
    """S1: a movie's dialogue against its own synopsis and two dozen decoy synopses from the same library. No neighbours to cross-check, so the verdicts are 'matches', 'mislabeled' or 'inconclusive'."""
    base, key, _ = apps[app]
    try: me = api(base, key, f"movie/{parent_id}"); allm = api(base, key, "movie") or []
    except Exception as e: return "could not read the movie from the arr", repr(e)
    if not (me.get("overview") or "").strip(): return "no synopsis in the arr to compare against", ""
    import random; rnd = random.Random(int(parent_id)); others = [m for m in allm if m.get("id") != me.get("id") and (m.get("overview") or "").strip()]; rnd.shuffle(others)
    cands = [me] + others[:24]; import math
    docs = {m["id"]: (set(_toks(m.get("title", "") + " " + m.get("overview", ""))), _names(m.get("title", "") + " " + m.get("overview", ""))) for m in cands}
    N = len(docs); df = {}
    for toks, names in docs.values():
        for t in toks | names: df[t] = df.get(t, 0) + 1
    idf = {t: math.log((N + 1) / (c + 0.5)) for t, c in df.items()}
    def score(st_, sn, d): hits = (st_ & d[0]) | (sn & d[1]); return sum(idf.get(t, 0) * (2 if t in d[1] else 1) for t in hits) / (len(d[0] | d[1]) ** 0.5 or 1)
    ok, pr = ffprobe(path)
    if not ok: return "ffprobe failed", str(pr)
    dur = float((pr.get("format") or {}).get("duration") or 0); rd = real_duration(path)
    if rd and abs(rd - dur) > 60: dur = rd
    subs = [st for st in pr.get("streams", []) if st.get("codec_type") == "subtitle" and st.get("codec_name") in TEXT_SUB_CODECS and canon((st.get("tags") or {}).get("language", "und") or "und") in ("eng", "und", "")]
    sub_stream = subs[0]["index"] if subs else None; stem = os.path.splitext(path)[0]; sidecar = next((c for c in (stem + ".en.srt", stem + ".eng.srt", stem + ".srt") if os.path.exists(c)), None)
    a = [st for st in pr.get("streams", []) if st.get("codec_type") == "audio"]
    a_pick = next((st for st in a if canon((st.get("tags") or {}).get("language", "und") or "und") == "eng" and not re.search(r"descri|commentary", (st.get("tags") or {}).get("title") or "", re.I)), a[0] if a else None)
    alang = canon((a_pick.get("tags") or {}).get("language", "und") or "und") if a_pick else "und"; audio_stream = a_pick["index"] if a_pick else None
    lang2 = TWO_LETTER.get(alang) if alang not in ("und", "") else None; translate = alang not in ("eng", "und", "")
    lines = []; picks = []; wt = []   # wt (#150): samples that stopped at Whisper
    for frac in (0.15, 0.5, 0.85):
        start = max(0, dur * frac - 45)
        try: txt, how = _dialogue_sample(path, start, 90, sub_stream, sidecar, lang2, translate, audio_stream)
        except Exception as e: lines.append(sample_failed(frac, e, wt)); continue
        if how == "whisper": how = f"whisper on {alang} audio" + (" translated" if translate else "")
        st_, sn = set(_toks(txt)), _names(txt)
        if len(st_) < 15: lines.append(f"{int(frac*100)}%: too little dialogue ({how})"); continue
        scored = sorted([(score(st_, sn, d), mid) for mid, d in docs.items()], key=lambda x: -x[0]); best, second = scored[0], (scored[1] if len(scored) > 1 else (0, None))
        bm = next(m for m in cands if m["id"] == best[1]); conf = best[0] / (second[0] or 0.01); picks.append((bm["id"], conf))
        lines.append(f"{int(frac*100)}% ({how}): best '{bm.get('title','')[:30]}' score {best[0]:.2f}, next {second[0]:.2f}")
    if not picks: return no_dialogue(wt), " | ".join(lines)
    strong = [p_ for p_ in picks if p_[1] >= 2.0]; own = me["id"]
    if strong and all(p_[0] == own for p_ in strong): return f"CONTENT MATCHES {me.get('title')} (clear at {len(strong)}/3 points)", " | ".join(lines)
    wrong = [p_ for p_ in strong if p_[0] != own]
    if len(wrong) >= 2 and len({p_[0] for p_ in wrong}) == 1:
        t_ = next(m.get("title") for m in cands if m["id"] == wrong[0][0]); return f"MISLABELED: the dialogue matches '{t_}', not '{me.get('title')}'", " | ".join(lines)
    lean = max({p_[0] for p_ in picks}, key=lambda i_: sum(1 for p_ in picks if p_[0] == i_))
    if lean == own: return f"CONSISTENT with {me.get('title')}: every sample leans to this movie, by small margins", " | ".join(lines)
    return f"inconclusive - dialogue does not clearly match the synopsis (leaning '{next(m.get('title') for m in cands if m['id'] == lean)}')", " | ".join(lines)
def verify_content(app, fid, path, parent_id, ep_ids, apps):
    """Returns (conclusion, details) - which episode(s) the dialogue in the file matches."""
    base, key, kind = apps[app]
    if kind != "series": return verify_movie(app, fid, path, parent_id, apps)
    eps = sorted(api(base, key, f"episode?seriesId={parent_id}"), key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0)))
    mapped = [e for e in eps if e["id"] in set(ep_ids)]
    if not mapped: return "episode not found in the arr", ""
    idx = [i for i, e in enumerate(eps) if e["id"] in set(ep_ids)]; lo, hi = max(0, min(idx) - 4), min(len(eps), max(idx) + 5)
    cands = [e for e in eps[lo:hi] if (e.get("overview") or "").strip()]
    if len(cands) < 2: return "not enough episode descriptions on TVDB to compare against", ""
    docs = {e["id"]: (set(_toks(e.get("title", "") + " " + e.get("overview", ""))), _names(e.get("title", "") + " " + e.get("overview", ""))) for e in cands}
    import math; N = len(docs); df = {}
    for toks, names in docs.values():
        for t in toks | names: df[t] = df.get(t, 0) + 1
    idf = {t: math.log((N + 1) / (c + 0.5)) for t, c in df.items()}   # a name in every overview of the arc is worth ~0; a unique word is worth a lot
    def score(sample_toks, sample_names, d):
        hits = (sample_toks & d[0]) | (sample_names & d[1]); return sum(idf.get(t, 0) * (2 if t in d[1] else 1) for t in hits) / (len(d[0] | d[1]) ** 0.5 or 1)
    ok, pr = ffprobe(path)
    if not ok: return "ffprobe failed", str(pr)
    dur = float((pr.get("format") or {}).get("duration") or 0); rd = real_duration(path)
    if rd and abs(rd - dur) > 60: dur = rd
    subs = [st for st in pr.get("streams", []) if st.get("codec_type") == "subtitle" and st.get("codec_name") in TEXT_SUB_CODECS and canon((st.get("tags") or {}).get("language", "und") or "und") in ("eng", "und") and not is_signs(st)]
    def _density(st):   # cues in the first 6 minutes: a signs/karaoke track has a handful, dialogue has hundreds
        try: o_ = run_capped(["ffmpeg", "-v", "error", "-t", "360", "-i", path, "-map", f"0:{st['index']}", "-f", "srt", "-"], 120, text=True).stdout; return o_.count("-->")
        except Exception: return 0
    if len(subs) > 1: subs.sort(key=lambda st: -_density(st))
    sub_stream = subs[0]["index"] if subs else None
    stem = os.path.splitext(path)[0]; sidecar = next((c for c in (stem + ".en.srt", stem + ".eng.srt", stem + ".srt") if os.path.exists(c)), None)
    a = [st for st in pr.get("streams", []) if st.get("codec_type") == "audio"]
    a_pick = next((st for st in a if canon((st.get("tags") or {}).get("language", "und") or "und") == "eng" and not re.search(r"descri|commentary", (st.get("tags") or {}).get("title") or "", re.I)), a[0] if a else None)   # English original over a dubbed default track
    alang = canon((a_pick.get("tags") or {}).get("language", "und") or "und") if a_pick else "und"; audio_stream = a_pick["index"] if a_pick else None
    lang2 = TWO_LETTER.get(alang, None) if alang not in ("und", "") else None; translate = alang not in ("eng", "und", "")
    # stage 1: the neighbouring episodes' own files (if they have text subs) are a far better reference than descriptions
    files_by_ep = {}
    try:
        for ef in api(base, key, f"episodefile?seriesId={parent_id}"):
            if ef.get("id") != fid and ef.get("path") and os.path.exists(ef["path"]): files_by_ep[ef["id"]] = ef["path"]
        ep_file = {e["id"]: files_by_ep.get(e.get("episodeFileId")) for e in cands}
    except Exception: ep_file = {}
    ref = {}
    for e in cands:
        fp = ep_file.get(e["id"])
        if fp:
            try:
                sh = _shingles(_file_sub_text(fp))
                if len(sh) > 200: ref[e["id"]] = sh
            except Exception as ex: log("verify xcheck:", repr(ex))
    if len(ref) >= 2:   # drop boilerplate shared by two or more neighbours (opening/ending lyrics, recaps, next-episode previews)
        df_ = {}
        for r_ in ref.values():
            for sh_ in r_: df_[sh_] = df_.get(sh_, 0) + 1
        boiler = {sh_ for sh_, c_ in df_.items() if c_ >= 2}; ref = {eid: r_ - boiler for eid, r_ in ref.items()}
    else: boiler = set()
    xhits = []   # (frac, label, overlap)
    lines = []; picks = []; wt = []   # wt (#150): samples that stopped at Whisper
    for frac in (0.15, 0.5, 0.85):
        start = max(0, dur * frac - 45)
        try: txt, how = _dialogue_sample(path, start, 90, sub_stream, sidecar, lang2, translate, audio_stream)
        except Exception as e: lines.append(sample_failed(frac, e, wt)); continue
        if how == "whisper": how = f"whisper on {alang} audio" + (" translated" if translate else "")
        if ref:
            ssh_ = _shingles(txt) - boiler
            if len(ssh_) >= 20:
                ov = sorted(((len(ssh_ & r_) / len(ssh_), eid) for eid, r_ in ref.items()), reverse=True)
                if ov and ov[0][0] >= 0.25:
                    be_ = next(e for e in cands if e["id"] == ov[0][1]); xl = f"S{be_['seasonNumber']:02d}E{be_['episodeNumber']:02d}"
                    xhits.append((frac, xl, ov[0][0])); lines.append(f"{int(frac*100)}% ({how}): {ov[0][0]:.0%} of this dialogue is word-for-word in the file labelled {xl}")
        st_, sn = set(_toks(txt)), _names(txt)
        if len(st_) < 15: lines.append(f"{int(frac*100)}%: too little dialogue ({how})"); continue
        scored = sorted([(score(st_, sn, d), e) for e, d in docs.items()], key=lambda x: -x[0])
        best, second = scored[0], (scored[1] if len(scored) > 1 else (0, None))
        be = next(e for e in cands if e["id"] == best[1]); lab = f"S{be['seasonNumber']:02d}E{be['episodeNumber']:02d}"
        conf = best[0] / (second[0] or 0.01)
        picks.append((lab, conf, be["id"])); lines.append(f"{int(frac*100)}% ({how}): best {lab} '{be.get('title','')[:28]}' score {best[0]:.2f}, next {second[0]:.2f}")
    mapped_labs = {f"S{e['seasonNumber']:02d}E{e['episodeNumber']:02d}" for e in mapped}
    if xhits:   # word-for-word matches with other files decide outright
        xl = [h[1] for h in xhits]
        if len(set(xl)) >= 2: return f"MULTI-EPISODE FILE: the dialogue is word-for-word the content of the files labelled {', '.join(dict.fromkeys(xl))} (arr says {', '.join(sorted(mapped_labs))})", " | ".join(lines) + f" | compared against {len(ref)} neighbouring files' subtitles"
        if len(xhits) >= 2 or xhits[0][2] >= 0.5: return f"DUPLICATE CONTENT: this file carries the same dialogue as the file labelled {xl[0]} ({max(h[2] for h in xhits):.0%} word-for-word) - one of the two is mislabelled; arr says this one is {', '.join(sorted(mapped_labs))}", " | ".join(lines) + f" | compared against {len(ref)} neighbouring files' subtitles"
    if not picks: return no_dialogue(wt), " | ".join(lines)
    labs = [p_[0] for p_ in picks]; strong = [p_ for p_ in picks if p_[1] >= 2.0]
    slabs = [p_[0] for p_ in strong]
    if len(set(slabs)) >= 2: concl = f"MULTI-EPISODE FILE: dialogue clearly matches {', '.join(dict.fromkeys(slabs))} at different points - the arr thinks it is {', '.join(sorted(mapped_labs))}"
    elif strong and all(l in mapped_labs for l in slabs): concl = f"CONTENT MATCHES {', '.join(sorted(mapped_labs))} (clear at {len(strong)}/3 points)"
    elif len(strong) >= 2 and not any(l in mapped_labs for l in slabs): concl = f"MISLABELED: dialogue clearly matches {slabs[0]} but the arr has it as {', '.join(sorted(mapped_labs))}"
    elif strong: concl = f"probably {slabs[0]} (1 clear point) vs arr {', '.join(sorted(mapped_labs))} - adjacent episodes of one arc share names, treat as a hint"
    else:
        lean = max(set(labs), key=labs.count)
        uniq = f"; no word-for-word overlap with the {len(ref)} neighbouring episode files (only meaningful if they share the same subtitle translation)" if ref else ""
        if lean in mapped_labs and all(l in mapped_labs for l in labs): concl = f"CONSISTENT with {lean}: every sample leans to the episode the arr says, just by small margins (neighbouring episode descriptions are very similar){uniq}"
        elif ref and not xhits: concl = f"NOT A COPY of a neighbour: no word-for-word overlap with the {len(ref)} neighbouring episode files (caveat: a different subtitle translation would not match either); descriptions lean {lean} by small margins, arr says {', '.join(sorted(mapped_labs))} - the extra length is still unexplained, spot-check where the file restarts"
        elif lean in mapped_labs: concl = f"mostly consistent with {lean} ({labs.count(lean)}/{len(labs)} samples lean that way, the other(s) elsewhere) - weak evidence either way"
        else: concl = f"inconclusive - dialogue does not clearly match any single description (leaning {lean}, arr says {', '.join(sorted(mapped_labs))})"
    return concl, " | ".join(lines)
# ---------- F20: subtitle timing (are the subtitles in step with the speech?) ----------
SUBSYNC_MIN_S = 1.0   # smaller offsets are not worth touching
def sync_windows(dur):
    """Three sample windows (start, length) at 15 / 50 / 85 % of the file: 60 s each on a normal file, shorter on tiny ones."""
    wlen = 60.0 if dur >= 600 else max(8.0, dur / 4)
    return [(max(0.0, dur * f - wlen / 2), wlen) for f in (0.15, 0.5, 0.85)]
def pick_windows(dur, cue_starts, wlen=60.0, step=15.0):
    """Three windows, one per third of the file, each where the subtitles are densest: speech-rich samples judge timing best (openings, endings and
    fight scenes have little to compare). Short clips and files without cue information keep the fixed windows."""
    if dur < 600 or not cue_starts: return sync_windows(dur)
    out = []
    for lo, hi in ((0.05 * dur, 0.35 * dur), (0.35 * dur, 0.65 * dur), (0.65 * dur, 0.95 * dur)):
        best = None; t = lo
        while t + wlen <= hi + 1e-6:
            n = sum(1 for c in cue_starts if t <= c <= t + wlen)
            if best is None or n > best[0]: best = (n, t)
            t += step
        if best and best[0] >= 4: out.append((round(best[1], 1), wlen))
    return out if len(out) >= 2 else sync_windows(dur)
_TS = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})")
def _ts(t):
    m = _TS.match(t); h, mi, se, ms = m.groups(); return int(h) * 3600 + int(mi) * 60 + int(se) + int(ms.ljust(3, "0")) / 1000
def parse_sub_cues(text):
    """Cue (start, end) seconds from SRT, VTT or ASS text."""
    out = [(_ts(m.group(1)), _ts(m.group(2))) for m in re.finditer(r"(\d+:\d\d:\d\d[,.]\d{1,3})\s*-->\s*(\d+:\d\d:\d\d[,.]\d{1,3})", text)]
    if not out: out = [(_ts(m.group(1)), _ts(m.group(2))) for m in re.finditer(r"^Dialogue:\s*\d+,(\d+:\d\d:\d\d[.,]\d{1,3}),(\d+:\d\d:\d\d[.,]\d{1,3})", text, re.M)]
    return out
def estimate_offset(sub_starts, asr_starts, max_off=30.0):
    """One window: how late the subtitles run against the speech. -> (offset s, share of speech segments explained, matched count). Positive = subtitles late."""
    if not sub_starts or not asr_starts: return None, 0.0, 0
    cands = [s_ - a_ for a_ in asr_starts for s_ in sub_starts if abs(s_ - a_) <= max_off]
    if not cands: return None, 0.0, 0
    bins = {}
    for d_ in cands: bins[round(d_ / 0.2)] = bins.get(round(d_ / 0.2), 0) + 1
    centre = max(bins, key=bins.get) * 0.2
    near = sorted(d_ for d_ in cands if abs(d_ - centre) <= 0.45); off = near[len(near) // 2]
    matched = sum(1 for a_ in asr_starts if any(abs((s_ - a_) - off) <= 0.45 for s_ in sub_starts))
    return off, matched / len(asr_starts), matched
def decide_sync(windows):
    """windows: [(position 0..1, offset, support, matched)] -> (status, offset, note); status in: in sync | late | early | drift | unknown."""
    good = [w for w in windows if w[1] is not None and w[2] >= 0.5 and w[3] >= 3]
    if len(good) < 2: return "unknown", None, f"too little speech or subtitle text to judge ({len(good)}/{len(windows)} usable samples)"
    offs = [w[1] for w in good]; spread = max(offs) - min(offs); med = sorted(offs)[len(offs) // 2]
    if spread > 0.7:   # name the two samples that set the spread (in file order); first and last alone read like a false alarm ("-0.1s -> +0.1s")
        a_, b_ = sorted((min(good, key=lambda w: w[1]), max(good, key=lambda w: w[1])), key=lambda w: w[0])
        return "drift", med, f"drift: {a_[1]:+.1f}s at {a_[0]:.0%} -> {b_[1]:+.1f}s at {b_[0]:.0%} ({len(good)}/{len(windows)} samples)"
    if abs(med) < SUBSYNC_MIN_S: return "in sync", med, f"within {abs(med):.1f}s ({len(good)}/{len(windows)} samples agree)"
    return ("late" if med > 0 else "early"), med, f"{abs(med):.1f}s {'late' if med > 0 else 'early'} ({len(good)}/{len(windows)} samples agree)"
def _usable(w): return w[1] is not None and w[2] >= 0.5 and w[3] >= 3
def _agreeing(offs, tol=0.7):
    """The largest group of offsets that lie within `tol` seconds of each other."""
    s = sorted(offs); best = []
    for i in range(len(s)):
        grp = [o for o in s[i:] if o - s[i] <= tol]
        if len(grp) > len(best): best = grp
    return best
def decide_sync_looked(windows, more):
    """decide_sync, with a second look when the samples disagree. 2026-11-13: one noisy sample (a song, a loud scene) made a third of the open
    timing rows 'drift'; Bazarr's re-time then changed nothing and the person pressed it five times. A 'drift' verdict now needs to survive this:
    - one sample disagrees with the rest -> listen twice more next to it; if those agree with the rest, the odd one was noise
    - only two usable samples, disagreeing -> listen where the missing one was (and halfway), so a majority decides
    - the samples slide steadily (each one further out) -> real drift, no second look needed
    more(positions) -> extra windows (position 0..1, offset, support, matched) near those positions. -> (status, offset, note, windows)"""
    st, off, note = decide_sync(windows)
    if st != "drift": return st, off, note, windows
    good = sorted((w for w in windows if _usable(w)), key=lambda w: w[0]); agree = _agreeing([w[1] for w in good])
    if len(good) >= 3 and len(agree) == len(good) - 1: near = [next(w[0] for w in good if w[1] not in agree)]
    elif len(good) == 2: near = [w[0] for w in windows if not _usable(w)] + [(good[0][0] + good[1][0]) / 2]
    else: return st, off, note, windows
    extra = [w for w in (more(near) or []) if w]; allw = sorted(windows + extra, key=lambda w: w[0])
    g2 = [w for w in allw if _usable(w)]; agree2 = _agreeing([w[1] for w in g2])
    if not any(_usable(w) for w in extra): return "unknown", None, f"unsure: the samples disagree ({note[len('drift: '):]}) and a second look heard too little speech to settle it", allw
    if len(g2) >= 3 and len(agree2) >= max(3, len(g2) - 1):
        st2, off2, note2 = decide_sync([w for w in g2 if w[1] in agree2]); stray = len(g2) - len(agree2)
        return st2, off2, note2 + (f"; {stray} odd sample ignored after a second look" if stray else "; after a second look"), allw
    st3, off3, note3 = decide_sync(g2)
    return st3, off3, note3 + " (confirmed by a second look)", allw
def asr_segments_from(raw):
    """Speech segments (start, end) from whatever the Whisper endpoint answered: whisper-asr-webservice json, subgen's srt/vtt text, or json lines."""
    txt = (raw or "").strip()
    if not txt: return []
    try:
        j = json.loads(txt)
        if isinstance(j, dict) and "segments" in j: return [(float(x.get("start") or 0), float(x.get("end") or 0)) for x in (j.get("segments") or []) if (x.get("text") or "").strip()]
        if isinstance(j, list): return [(float(x.get("start") or 0), float(x.get("end") or 0)) for x in j if isinstance(x, dict) and (x.get("text") or "").strip()]
    except ValueError: pass
    if "-->" in txt: return parse_sub_cues(txt)
    segs = []
    for line in txt.splitlines():   # json lines: one segment per line
        try: x = json.loads(line); segs.append((float(x.get("start") or 0), float(x.get("end") or 0)))
        except Exception: continue
    if segs: return segs
    raise ValueError(f"Whisper endpoint answered in an unknown format: {txt[:80]!r}")
def _asr_segments(path, start, dur, audio_stream=None, lang2=None):
    """Speech segments (start, end) relative to the window, from the Whisper endpoint's json output."""
    urls = whisper_urls(); wav = os.path.join(CONFIG_DIR, f"sync-{os.getpid()}-{int(start)}.wav")   # #150: no Whisper, no audio cut
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", str(dur), "-i", path] + (["-map", f"0:{audio_stream}"] if audio_stream is not None else []) + ["-vn", "-ac", "1", "-ar", "16000", wav], capture_output=True, timeout=300, check=True)
        import uuid; bnd = uuid.uuid4().hex; body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode() + open(wav, "rb").read() + f"\r\n--{bnd}--\r\n".encode()
        q = "task=transcribe&output=json&encode=false" + (f"&language={lang2}" if lang2 else ""); last = None
        for base_url in urls:
            try:
                req = urllib.request.Request(f"{base_url.rstrip('/')}/asr?{q}", data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
                with urllib.request.urlopen(req, timeout=900) as r: raw = r.read().decode("utf-8", "replace")
                return asr_segments_from(raw)
            except Exception as e: last = e; log("sync whisper:", base_url, repr(e))
        raise WhisperDown(last) from last
    finally:
        try: os.remove(wav)
        except OSError: pass
def find_subtitle_source(path, pr):
    """The subtitles a player would use: an external file in a preferred language first, else the first embedded text track. -> (kind, ref, lang2) or None."""
    d, base = os.path.split(path); stem = os.path.splitext(base)[0].lower(); best = None
    try: names = sorted(os.listdir(d))
    except OSError: names = []
    for n in names:
        ln = n.lower(); ext = os.path.splitext(ln)[1]
        if ext not in (".srt", ".ass", ".ssa", ".vtt") or not ln.startswith(stem): continue
        rest = ln[len(stem):-len(ext)].strip(".").split("."); tags = [t for t in rest if t not in ("hi", "sdh", "forced", "cc", "default")]
        if "forced" in rest: continue
        lang = canon(tags[0]) if tags and len(tags[0]) in (2, 3) else "und"
        score = (0 if lang in PREF_SUBS else 1 if lang == "und" else 2, len(rest))
        if score[0] < 2 and (best is None or score < best[0]): best = (score, os.path.join(d, n), lang)
    if best: return ("sidecar", best[1], TWO_LETTER.get(best[2], "en"))
    subs = [st for st in pr.get("streams", []) if st.get("codec_type") == "subtitle" and st.get("codec_name") in TEXT_SUB_CODECS and canon((st.get("tags") or {}).get("language", "und") or "und") in (PREF_SUBS | {"und"}) and not is_signs(st) and not (st.get("disposition") or {}).get("forced")]
    if subs: return ("embedded", subs[0]["index"], TWO_LETTER.get(canon((subs[0].get("tags") or {}).get("language", "und") or "und"), "en"))
    return None
def subtitle_sync_check(path, pr=None):
    """Listen to three short samples and compare the speech times with the subtitle times. -> dict(status, offset, note, source, windows, lang2)."""
    if pr is None:
        ok, pr = ffprobe(path)
        if not ok: return dict(status="unknown", note=f"ffprobe failed: {pr}", source=None)
    src = find_subtitle_source(path, pr)
    if not src: return dict(status="unknown", note="no text subtitles to check (picture subtitles cannot be timed this way)", source=None)
    kind, ref, lang2 = src
    dur = float((pr.get("format") or {}).get("duration") or 0); rd = real_duration(path) if dur else 0
    if rd and abs(rd - dur) > 60: dur = rd
    if not dur: return dict(status="unknown", note="no duration", source=src)
    a = [st for st in pr.get("streams", []) if st.get("codec_type") == "audio"]
    a_pick = next((st for st in a if canon((st.get("tags") or {}).get("language", "und") or "und") in PREF_AUDIO), a[0] if a else None)
    alang = canon((a_pick.get("tags") or {}).get("language", "und") or "und") if a_pick else "und"; audio_stream = a_pick["index"] if a_pick else None
    asr_lang = TWO_LETTER.get(alang) if alang not in ("und", "") else None
    if kind == "sidecar": all_cues = parse_sub_cues(open(ref, encoding="utf-8-sig", errors="replace").read())
    else: all_cues = parse_sub_cues(subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", f"0:{ref}", "-f", "srt", "-"], capture_output=True, text=True, timeout=600).stdout)   # the whole track once; cue times are absolute
    def sample(start, wlen):
        subs = [s_ - start for s_, e_ in all_cues if start <= s_ <= start + wlen + 5]
        asr = [s_ for s_, e_ in _asr_segments(path, start, wlen, audio_stream, asr_lang)]
        off, support, matched = estimate_offset(subs, asr); return (start / dur, off, support, matched)
    picked = pick_windows(dur, [s_ for s_, e_ in all_cues]); wl = picked[0][1]
    windows = [sample(start, wlen) for start, wlen in picked]
    def more(near):   # two more samples a window and a half either side of each position
        out = []
        for p in near:
            for st_ in (p * dur - 1.5 * wl, p * dur + 1.5 * wl):
                st_ = max(0.0, min(dur - wl, st_))
                if sum(1 for c_, e_ in all_cues if st_ <= c_ <= st_ + wl) >= 4: out.append(sample(st_, wl))
        return out
    status, off, note, windows = decide_sync_looked(windows, more)
    return dict(status=status, offset=off, note=note, source=src, windows=windows, lang2=lang2)
def _subsync_job(job):
    """Background job: check one file; out of sync -> a SUBS_OUT_OF_SYNC finding (or refresh it); in sync -> clear it."""
    t0 = time.time(); conn = db()
    try:
        try: r = subtitle_sync_check(job["path"])
        except WHISPER_TROUBLE as e:   # #150: Whisper not set up, or it did not answer (down, wrong address, busy past the limit): one sentence, skipped, never a traceback;
            log("subtitle timing check:", job["label"], "-", trouble_words(e, job.get("actor") == "nightly"))   # QA r7 L7: not a failed job on Today, and not 'checked': the night picks the file again
            record_action(conn, "on", "subsync", job["app"], job["fid"], job["label"], f"subtitle timing check by {job['actor']} ({time.time() - t0:.0f}s)", trouble_words(e, job.get("actor") == "nightly")[:300])
            conn.commit(); refresh_reports(conn); return "skipped"
        except Exception as e:
            ok_, pr_ = ffprobe(job["path"]); r = dict(status="unknown", note=err_result(e), source=find_subtitle_source(job["path"], pr_) if ok_ else None)
        code = "SUBS_OUT_OF_SYNC"; fidh = hashlib.sha1(f"{job['app']}|{job['fid']}|{code}".encode()).hexdigest()[:16]; src = r.get("source"); now = time.time()
        src_txt = f"external '{os.path.basename(src[1])}'" if src and src[0] == "sidecar" else f"embedded track {src[1]}" if src else "no subtitles"
        if r["status"] in ("late", "early", "drift"):
            tried = r["status"] == "drift" and src and src[0] == "sidecar" and bazarr_tried(conn, job["app"], job["fid"], now)
            detail = f"{src_txt}: subtitles {r['note']} | {'fix: re-time in Bazarr' if r['status'] == 'drift' else 'fix: shift'} | lang={r.get('lang2')} | src={src[0]}:{src[1]}" + (" | bazarr=tried" if tried else "")
            if ignored(load_ignores(), code, job["label"], fidh): res = f"OUT OF SYNC but ignored by rule: {r['note']}"
            else:
                upsert_finding(conn, fidh, job["app"], job["fid"], code, "medium", job["label"], job["path"], detail, now)
                res = f"OUT OF SYNC: {r['note']}"
                if r["status"] == "drift" and src and src[0] == "embedded" and (job["app"], job["fid"]) in upcoming_map(conn):   # nobody can re-time a built-in track: get a separate file before they press play
                    try:
                        info = arr_file_info(arr_apps(), job["app"], job["fid"], job["path"])
                        conn.commit()   # enqueue() writes through its own connection: an unsaved finding here locks it out (#59)
                        enqueue(dict(type="subsearch", prio=1, fid=job["fid"], app=job["app"], kind=info["kind"], parent_id=info["parent_id"], ep_ids=info["ep_ids"], path=info["path"], label=job["label"], actor="built-in subtitles drift, up next in Plex"))
                        res += "; asked Bazarr for a separate subtitle file (up next in Plex)"
                    except Exception as e: log("subsync auto-search:", repr(e))
        elif r["status"] == "in sync":
            if conn.execute("SELECT 1 FROM finding WHERE id=? AND resolved_at IS NULL", (fidh,)).fetchone(): resolve_finding(conn, fidh, "subtitles in sync")
            res = f"in sync: {r['note']}"
        elif str(r.get("note") or "").startswith("unsure:"):   # a 'drift' the second look could not confirm is not a job for anyone
            if conn.execute("SELECT 1 FROM finding WHERE id=? AND resolved_at IS NULL", (fidh,)).fetchone(): resolve_finding(conn, fidh, "drift not confirmed by a second look")
            res = f"not sure, row closed: {r['note']}"
        elif src and src[0] == "sidecar" and ai_made(conn, job["label"], days=1) and conn.execute("SELECT 1 FROM finding WHERE id=? AND resolved_at IS NULL", (fidh,)).fetchone():
            resolve_finding(conn, fidh, "new AI subtitles; the timing could not be measured")   # 2026-11-13: the old verdict was about the old file - keeping it open asks for a fix nobody needs
            res = f"new AI subtitles, row closed (the timing could not be measured: {r['note']})"
        else: res = f"could not judge: {r['note']}"
        record_action(conn, "on", "subsync", job["app"], job["fid"], job["label"], f"subtitle timing check by {job['actor']} ({src_txt}, {time.time() - t0:.0f}s)", res[:300])
        conn.commit(); refresh_reports(conn)
    finally: conn.close()
def bazarr_tried(conn, app, fid, now=None, days=30):
    """Did Bazarr re-time this file's subtitles lately? Its re-time moves the whole file by one amount, so a file still out of sync after it
    will not get better from pressing it again (2026-11-13: five presses on one episode, the same numbers every time)."""
    return bool(conn.execute("SELECT 1 FROM action WHERE kind='subsync-fix' AND app=? AND CAST(target AS TEXT)=? AND ts > ? AND (detail LIKE 'Bazarr sync%' OR result LIKE 'asked Bazarr%')",
                             (app, str(fid), (now or time.time()) - days * 86400)).fetchone())
BAZARR_TRIED_ERR = ("Bazarr already re-timed these subtitles and the timing did not change: its re-time moves the whole file by one amount, which cannot fix "
                    "subtitles that slide. 'Find subtitles' gets a different file; 'Make AI subtitles' makes one from the audio.")
def _bazarrsync_job(job):
    """Background job: Bazarr re-times one external subtitle against the audio (it can take minutes), then the timing is checked again."""
    from urllib.parse import urlencode
    try: bazarr_call(f"subtitles?{urlencode(dict(action='sync', language=job['lang2'], path=job['bpath'], type=job['btype'], id=job['bid']))}", data={}, method="PATCH", timeout=900); res = "Bazarr re-timed it against the audio; the timing is checked again now"
    except Exception as e: res = err_result(e)
    conn = db()
    try:
        record_action(conn, "on", "subsync-fix", job["app"], job["fid"], job["label"], f"Bazarr sync of {os.path.basename(job['bpath'])} by {job['actor']}", res[:300])
        if not res.startswith("ERROR"): enqueue(dict(type="subsync", fid=job["fid"], app=job["app"], path=job["path"], label=job["label"], actor="re-check after Bazarr sync", prio=3))
        else: clear_working(conn, path=job["path"])
        conn.commit(); refresh_reports(conn)
    finally: conn.close()
def recheck_open_timing(conn):
    """One time (2026-11-13): every open timing row gets a fresh check with the second look, so rows made by one noisy sample close by themselves."""
    if conn.execute("SELECT 1 FROM kv WHERE k='timing_second_look_v1'").fetchone(): return 0
    n = 0
    for app, afid, label, path in conn.execute("SELECT app, fid, label, path FROM finding WHERE check_code='SUBS_OUT_OF_SYNC' AND resolved_at IS NULL").fetchall():
        if path and os.path.exists(path): enqueue(dict(type="subsync", fid=afid, app=app, path=path, label=label, actor="re-check: timing check with a second look", prio=6)); n += 1
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES('timing_second_look_v1', ?)", (str(n),)); conn.commit()
    if n: log(f"subtitle timing: {n} open row(s) get a fresh check with the second look")
    return n
def shift_subtitle_file(src, seconds, dst):
    """Rewrite an SRT / VTT / ASS file with every time moved by -seconds (subtitles that run late are pulled earlier)."""
    txt = open(src, encoding="utf-8-sig", errors="replace").read()
    def fmt(t, style):
        t = max(0.0, t); h = int(t // 3600); m = int(t % 3600 // 60); s_ = int(t % 60); ms = int(round((t - int(t)) * 1000))
        if ms == 1000: s_ += 1; ms = 0
        return f"{h:02d}:{m:02d}:{s_:02d}{style}{ms:03d}" if style in (",", ".") else f"{h}:{m:02d}:{s_:02d}.{ms // 10:02d}"
    def cue(m): sep = "," if "," in m.group(1) else "."; return fmt(_ts(m.group(1)) - seconds, sep) + " --> " + fmt(_ts(m.group(2)) - seconds, sep)
    out = re.sub(r"(\d+:\d\d:\d\d[,.]\d{1,3})\s*-->\s*(\d+:\d\d:\d\d[,.]\d{1,3})", cue, txt)
    if out == txt: out = re.sub(r"^(Dialogue:\s*\d+,)(\d+:\d\d:\d\d[.,]\d{1,3}),(\d+:\d\d:\d\d[.,]\d{1,3})", lambda m: m.group(1) + fmt(_ts(m.group(2)) - seconds, "ass") + "," + fmt(_ts(m.group(3)) - seconds, "ass"), txt, flags=re.M)
    open(dst, "w", encoding="utf-8").write(out)
def bazarr_sub_path(kind, id_, lang2):
    """The path Bazarr itself uses for the external subtitle of this episode/movie (its mounts may differ from ours)."""
    try:
        rows = (bazarr_call(f"episodes?episodeid[]={id_}" if kind == "episode" else f"movies?radarrid[]={id_}") or {}).get("data") or []
        for s_ in (rows[0].get("subtitles") or []) if rows else []:
            if s_.get("path") and s_.get("code2") == lang2: return s_["path"]
    except Exception as e: log("bazarr sub path:", repr(e))
    return None
def subsync_fix(conn, f, apps, actor, body):
    """Re-time the subtitles named in a SUBS_OUT_OF_SYNC finding: a constant offset is fixed here (external file rewritten, embedded track remuxed losslessly); drift is handed to Bazarr's sync."""
    d = (conn.execute("SELECT detail FROM finding WHERE id=?", (f["id"],)).fetchone() or [""])[0] or ""
    m = re.search(r"src=(sidecar|embedded):(.+?)(?: \||$)", d); off_m = re.search(r"(\d+(?:\.\d+)?)s (late|early)", d)
    if not m: return 400, {"error": "this finding has no subtitle source recorded - press 'Check subtitle timing' again first"}
    kind, ref = m.group(1), m.group(2); drift = "drift:" in d; path = f["path"]; lang2 = (re.search(r"lang=(\w\w)", d) or [None, "en"])[1]
    if drift or body.get("bazarr"):
        if kind != "sidecar": return 400, {"error": "the drifting subtitles are inside the video file and Bazarr can only re-time an external one - 'Find subtitles' or 'Make AI subtitles' gives you a file that fits"}
        if "bazarr=tried" in d: return 409, {"error": BAZARR_TRIED_ERR}
        if not bazarr_conf()[1]: return 400, {"error": "no Bazarr API key - cannot ask Bazarr to re-time"}
        try: info = arr_file_info(apps, f["app"], f["fid"], path)
        except Exception as e: return 409, {"error": str(e)}
        ids = dict(type="episode", id=info["ep_ids"][0]) if info["kind"] == "series" and info["ep_ids"] else dict(type="movie", id=info["parent_id"])
        bpath = bazarr_sub_path(ids["type"], ids["id"], lang2) or ref
        enqueue(dict(type="bazarrsync", fid=f["fid"], app=f["app"], path=path, label=f["label"], actor=actor, lang2=lang2, bpath=bpath, btype=ids["type"], bid=ids["id"]))   # a queued job: a group press must not hold the page for minutes
        return 200, {"ok": True, "queued": True, "note": "Bazarr re-times the subtitles against the audio in the background; the timing is checked again when it is done"}
    if not off_m: return 400, {"error": "no offset recorded on this finding"}
    seconds = float(off_m.group(1)) * (1 if off_m.group(2) == "late" else -1)
    if kind == "sidecar":
        if not os.path.exists(ref): return 404, {"error": "the subtitle file is gone"}
        sig0 = file_sig(ref); tmp = ref + ".retimed.tmp"; shift_subtitle_file(ref, seconds, tmp)
        if changed_since(ref, sig0): return swap_refused(conn, "subsync-fix", f, actor, [tmp])   # Bazarr wrote a new subtitle file meanwhile: keep it
        dest, _ = quarantine(conn, ref, f"ui subsync_fix by {actor}: moved {-seconds:+.2f}s", "regrab", sidecars=False); os.rename(tmp, ref)
        try: st0 = os.stat(dest); os.chmod(ref, st0.st_mode & 0o777); os.chown(ref, st0.st_uid, st0.st_gid)
        except OSError: pass
        how = f"external file rewritten, every line moved {-seconds:+.2f}s; original -> {dest}"
    else:
        if not path or not path.lower().endswith(".mkv"): return 400, {"error": "embedded subtitles can only be re-timed inside .mkv files"}
        sig0 = file_sig(path); ok, pr = ffprobe(path)
        if not ok: return 500, {"error": "ffprobe failed", "detail": pr}
        try: mk = json.loads(subprocess.run(["mkvmerge", "-J", path], capture_output=True, text=True, timeout=120).stdout)
        except Exception as e: return 500, {"error": f"mkvmerge -J failed: {e!r}"}
        subs_ff = [s_ for s_ in pr.get("streams", []) if s_.get("codec_type") == "subtitle"]; subs_mk = [t for t in mk.get("tracks", []) if t.get("type") == "subtitles"]
        pos = next((i for i, s_ in enumerate(subs_ff) if str(s_["index"]) == str(ref)), None)
        if pos is None or pos >= len(subs_mk): return 500, {"error": "could not map the subtitle track between ffprobe and mkvmerge"}
        tid = subs_mk[pos]["id"]; tmp = path[:-4] + ".subsync.tmp.mkv"; cmd = ["mkvmerge", "-o", tmp, "--sync", f"{tid}:{int(round(-seconds * 1000))}", path]
        try:
            guard_write("mkvmerge remux"); p_ = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if p_.returncode not in (0, 1): raise RuntimeError((p_.stderr or p_.stdout)[-400:])
            ok2, pr2 = ffprobe(tmp)
            if not ok2 or len(pr2.get("streams", [])) != len(pr.get("streams", [])): raise RuntimeError("remuxed file unreadable or track count changed")
        except Exception as e:
            try: os.remove(tmp)
            except OSError: pass
            return 500, {"error": f"remux failed, original untouched: {e}"}
        if changed_since(path, sig0): return swap_refused(conn, "subsync-fix", f, actor, [tmp])   # a new download arrived under this name meanwhile: never trash it for a stale copy
        dest, _ = quarantine(conn, path, f"ui subsync_fix by {actor}: subtitle track {tid} moved {-seconds:+.2f}s", "regrab", sidecars=False); os.rename(tmp, path)
        try: st0 = os.stat(dest); os.chmod(path, st0.st_mode & 0o777); os.chown(path, st0.st_uid, st0.st_gid)
        except OSError: pass
        conn.execute("DELETE FROM probe WHERE path=?", (path,)); how = f"lossless remux, subtitle track moved {-seconds:+.2f}s; original -> {dest}"
    resolve_finding(conn, f["id"], "subtitles re-timed"); plx = plex_refresh(path)
    record_action(conn, "on", "subsync-fix", f["app"], f["fid"], f["label"], f"subtitles re-timed by {actor}", f"{how}; {plx}")
    enqueue(dict(type="subsync", fid=f["fid"], app=f["app"], path=path, label=f["label"], actor="re-check after re-timing", prio=3)); refresh_reports(conn)
    return 200, {"ok": True, "dest": dest, "note": f"subtitles moved {-seconds:+.1f}s; the timing is checked again in a minute, and the original is in the trash for {TRASH_DAYS} days"}
def recent_subtitle_paths(paths, days):
    """Of these video paths, the ones whose external text subtitle changed in the last `days` days (one folder listing per folder)."""
    cut = time.time() - days * 86400; dirs = {}; out = set()
    for path in paths:
        d = os.path.dirname(path)
        if d not in dirs:
            dirs[d] = {}
            try:
                for n in os.listdir(d):   # two names that differ only in upper and lower case: the newer one counts, whichever the disk lists last (tests/scan_order.py)
                    if os.path.splitext(n)[1].lower() in (".srt", ".ass", ".ssa", ".vtt"): dirs[d][n.lower()] = max(dirs[d].get(n.lower(), 0), os.stat(os.path.join(d, n)).st_mtime)
            except OSError: pass
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        if any(n.startswith(stem) and mt >= cut for n, mt in dirs[d].items()): out.add(path)
    return out
def do_auto_subsync(conn, apps, items, plan=None):
    """Nightly: queue subtitle timing checks for files whose external subtitles are new, and for what people are watching. Returns the number queued."""
    mode = gate(setting("AUTO_SUBSYNC"), "AUTO_SUBSYNC")
    if mode == "off": return 0
    if not whisper_setup()[0]:   # #150: no Whisper, no timing checks - one plain line a night, nothing queued that could only fail
        if items is not None and plan is None: log("timing checks skipped tonight: Whisper is not set up (Settings → Whisper address)")
        return 0
    mx = int(setting("AUTO_SUBSYNC_MAX")); days = int(setting("AUTO_SUBSYNC_DAYS"))
    if items is None:
        if plan is not None: plan.append(dict(label=f"up to {mx} files whose subtitles changed in the last {days} days, or are being watched", why="listen to three samples and compare with the subtitle times"))
        return 0
    recent = {l for (l,) in conn.execute("SELECT label FROM action WHERE kind='subsync' AND ts > ? AND result NOT LIKE 'Whisper %'", (time.time() - 30 * 86400,))}   # QA r7 M4: a check Whisper was not there for did not look
    open_ = {(a, f) for a, f in conn.execute("SELECT app, fid FROM finding WHERE resolved_at IS NULL AND check_code='SUBS_OUT_OF_SYNC'")}
    busy = {check_key(j) for j in jobs_waiting(conn, "subsync")}   # QA r8 M1: a check already queued or running (one Whisper being down holds) is not queued again
    cands = [it for it in items if it.get("path") and it["app"] in ("sonarr", "radarr") and not it.get("missing") and it["label"] not in recent and (it["app"], it["fid"]) not in open_
             and ("subsync", it["app"], it["fid"]) not in busy]
    up = upcoming_map(conn); fresh = recent_subtitle_paths([it["path"] for it in cands], days)
    picks = [it for it in cands if (it["app"], it["fid"]) in up] + [it for it in cands if it["path"] in fresh and (it["app"], it["fid"]) not in up]
    n = 0
    for it in picks[:mx]:
        if plan is not None: plan.append(dict(label=it["label"], why="being watched" if (it["app"], it["fid"]) in up else f"subtitles changed in the last {days} days")); n += 1; continue
        if mode == "dryrun": record_action(conn, "dryrun", "subsync", it["app"], it["fid"], it["label"], "would check subtitle timing", "dryrun"); n += 1; continue
        enqueue(dict(type="subsync", fid=it["fid"], app=it["app"], path=it["path"], label=it["label"], actor="nightly")); n += 1
    return n
def ui_subsync(conn, body, actor):
    """{show, season?} or {movie} -> queue a subtitle timing check for every file of that title."""
    apps = arr_apps(); q = (body.get("show") or body.get("movie") or "").strip().lower(); season = body.get("season"); jobs = []
    if not q: return 400, {"error": "need show or movie"}
    if body.get("movie"):
        if "radarr" not in apps: return 400, {"error": "Radarr is not connected"}
        base, key, _ = apps["radarr"]; m = next((x for x in api(base, key, "movie") if x["title"].lower().startswith(q)), None)
        if not m or not (m.get("movieFile") or {}).get("path"): return 404, {"error": f"no Radarr movie with a file starting with {q!r}"}
        jobs.append(dict(type="subsync", app="radarr", fid=m["movieFile"]["id"], path=m["movieFile"]["path"], label=f"{m['title']} ({m.get('year')})", actor=actor, prio=3))
    else:
        if "sonarr" not in apps: return 400, {"error": "Sonarr is not connected"}
        base, key, _ = apps["sonarr"]; srs = next((x for x in api(base, key, "series") if x["title"].lower().startswith(q)), None)
        if not srs: return 404, {"error": f"no Sonarr series starting with {q!r}"}
        eps = {e["episodeFileId"]: e for e in api(base, key, f"episode?seriesId={srs['id']}") if e.get("episodeFileId")}
        for ef in api(base, key, f"episodefile?seriesId={srs['id']}"):
            e = eps.get(ef["id"])
            if not e or not ef.get("path"): continue
            if season not in (None, "", 0) and int(e["seasonNumber"]) != int(season): continue
            jobs.append(dict(type="subsync", app="sonarr", fid=ef["id"], path=ef["path"], label=f"{srs['title']} S{e['seasonNumber']:02d}E{e['episodeNumber']:02d}", actor=actor, prio=3))
        jobs.sort(key=lambda j: j["label"])
    if not jobs: return 404, {"error": "nothing matched (no files for that selection)"}
    if not whisper_setup()[0]: return 400, {"error": SAY_WHISPER_OFF}   # #150: nothing is queued that could only say so later
    jobs = jobs[:40]
    for j in jobs: enqueue(j)
    record_action(conn, "on", "subsync", jobs[0]["app"], len(jobs), jobs[0]["label"].rsplit(" S", 1)[0] if body.get("show") else jobs[0]["label"], f"timing checks queued by {actor}", f"{len(jobs)} file(s) queued; about a minute each"); refresh_reports(conn)
    return 200, {"ok": True, "queued": len(jobs), "note": f"{len(jobs)} timing check(s) queued, about a minute each - files that are out of step show up as findings with a Re-time button"}
# ---------- F33: which language is spoken? (untagged audio) ----------
CODE3 = {v: k for k, v in TWO_LETTER.items()}
LANG_NAMES = {"english": "eng", "japanese": "jpn", "french": "fre", "german": "ger", "spanish": "spa", "korean": "kor", "chinese": "chi", "mandarin": "chi", "portuguese": "por", "italian": "ita", "russian": "rus", "arabic": "ara", "hindi": "hin", "dutch": "dut"}
LANG_WORDS = {"eng": "English", "jpn": "Japanese", "fre": "French", "ger": "German", "spa": "Spanish", "kor": "Korean", "chi": "Chinese", "por": "Portuguese", "ita": "Italian", "rus": "Russian", "ara": "Arabic", "hin": "Hindi", "dut": "Dutch"}
def detect_reply_to_code3(j):
    """Whisper's answer to /detect-language (or an /asr json with a language) -> 3-letter code, or None when it is not a language this app knows."""
    if not isinstance(j, dict): return None
    code = str(j.get("language_code") or j.get("language") or "").lower().split("-")[0]
    if code in CODE3: return CODE3[code]
    name = str(j.get("detected_language") or j.get("language") or "").lower().strip()
    return LANG_NAMES.get(name)
def detect_audio_language(path, audio_stream=None):
    """Listen to about 45 s from a fifth of the way in and ask Whisper which language it hears. -> (code3 or None, note).
    Raises WhisperOff when Whisper is not set up (before any audio is cut) and WhisperDown when no address answered (#150)."""
    urls = whisper_urls(); ok, pr = ffprobe(path)
    if not ok: return None, f"ffprobe failed: {pr}"
    dur = float((pr.get("format") or {}).get("duration") or 0); start = max(0.0, min(dur * 0.2, max(0.0, dur - 50))) if dur else 0.0
    wav = os.path.join(CONFIG_DIR, f"lang-{os.getpid()}-{int(start)}.wav")
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", "45", "-i", path] + (["-map", f"0:{audio_stream}"] if audio_stream is not None else []) + ["-vn", "-ac", "1", "-ar", "16000", wav], capture_output=True, timeout=300, check=True)
        import uuid; bnd = uuid.uuid4().hex; body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode() + open(wav, "rb").read() + f"\r\n--{bnd}--\r\n".encode()
        last = None
        for base_url in urls:
            for q in ("detect-language?encode=false", "asr?task=transcribe&output=json&encode=false"):
                try:
                    req = urllib.request.Request(f"{base_url.rstrip('/')}/{q}", data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
                    with urllib.request.urlopen(req, timeout=600) as r: raw = r.read().decode("utf-8", "replace")
                    try: j = json.loads(raw)
                    except ValueError: continue   # srt text carries no language
                    code = detect_reply_to_code3(j)
                    if code: return code, f"Whisper heard {LANG_WORDS.get(code, code)}"
                    return None, f"Whisper heard a language this app does not label ({j.get('detected_language') or j.get('language_code') or j.get('language')})"
                except Exception as e: last = e
        raise WhisperDown(last) from last
    finally:
        try: os.remove(wav)
        except OSError: pass
def _langdetect_job(job):
    """Background job: detect the spoken language of an untagged file, write the label (the same lossless path as 'Set audio language'), say what that means."""
    t0 = time.time(); conn = db()
    try:
        f = finding_row(conn, job["finding"]); what = f"spoken language check by {job['actor']}"
        try: code, note = detect_audio_language(job["path"])
        except WHISPER_TROUBLE as e:   # #150: not set up, or did not answer: said once on the job, no traceback, skipped; the night asks again (QA r7 M4)
            record_action(conn, "on", "langdetect", job["app"], job["fid"], job["label"], f"{what} ({time.time() - t0:.0f}s)", trouble_words(e, job.get("actor") == "nightly")[:300]); conn.commit(); refresh_reports(conn); return "skipped"
        if not code or not f: record_action(conn, "on", "langdetect", job["app"], job["fid"], job["label"], f"spoken language check by {job['actor']} ({time.time() - t0:.0f}s)", f"could not label it: {note}"); conn.commit(); refresh_reports(conn); return
        st, res = ui_act(conn, {"id": job["finding"], "action": "fixtag", "lang": code}, f"{job['actor']} (Whisper heard {LANG_WORDS.get(code, code)})")
        if st != 200: record_action(conn, "on", "langdetect", job["app"], job["fid"], job["label"], f"spoken language check by {job['actor']}: {note}", f"label not written: {res.get('error', res)}"[:300]); conn.commit(); refresh_reports(conn); return
        why = "English audio needs no subtitles - this row clears on the next check" if code in PREF_AUDIO else f"{LANG_WORDS.get(code, code)} audio - subtitles are searched the usual way"
        record_action(conn, "on", "langdetect", job["app"], job["fid"], job["label"], f"spoken language check by {job['actor']} ({time.time() - t0:.0f}s)", f"{note}; audio labelled {code}; {why}")
        conn.commit(); refresh_reports(conn)
    except Exception as e: note_error("language detection job:", repr(e))
    finally: conn.close()
def do_auto_audiolang(conn, plan=None):
    """Nightly: queue spoken-language detection for Unknown-language rows (untagged audio, no subtitles). Returns the number queued."""
    mode = gate(setting("AUTO_AUDIO_LANG"), "AUTO_AUDIO_LANG")
    if mode == "off": return 0
    if not whisper_setup()[0]:   # #150
        if plan is None: log("spoken-language checks skipped tonight: Whisper is not set up (Settings → Whisper address)")
        return 0
    mx = int(setting("AUTO_AUDIO_LANG_MAX")); tried = {l for (l,) in conn.execute("SELECT label FROM action WHERE kind='langdetect' AND ts > ? AND result NOT LIKE 'Whisper %'", (time.time() - 30 * 86400,))}   # QA r7 M4
    rows = conn.execute("SELECT id, app, fid, label, path FROM finding WHERE resolved_at IS NULL AND check_code='UND_AUDIO_NO_SUBS' AND app IN ('sonarr','radarr','whisparr') AND detail NOT LIKE '[working:%' ORDER BY first_seen").fetchall()
    n = 0
    busy = {check_key(j) for j in jobs_waiting(conn, "langdetect")}   # QA r8 M1: a check already queued or running is not queued again
    for fid_, app_, afid_, label_, path_ in rows:
        if n >= mx: break
        if label_ in tried or ("langdetect", fid_) in busy or not path_ or not os.path.exists(path_): continue
        if path_.lower().endswith(".mkv") and shared_with_download(path_): continue   # the label is an in-place edit of a file the download client still seeds: not tonight (looked at again each night)
        if plan is not None: plan.append(dict(label=label_, why="the audio has no language label - listen and label it")); n += 1; continue
        if mode == "dryrun": record_action(conn, "dryrun", "langdetect", app_, afid_, label_, "would detect the spoken language", "dryrun"); n += 1; continue
        enqueue(dict(type="langdetect", finding=fid_, app=app_, fid=afid_, path=path_, label=label_, actor="nightly")); n += 1
    return n
# ---------- H4: a content check's verdict stays with the file it was made on ----------
# Every audit writes each row's detail fresh, and that wiped the '[verified …]' note the check had put in front. The night then saw a row with
# no verdict and checked the same unchanged file again: 14 of 14 nightly content checks in one week. The verdict is now kept apart, with the
# file's path, size and modified time; every audit puts it back on the row, and the night checks again only once the file is different.
VERIFY_CODES = ("RUNTIME_LONG", "RUNTIME_SHORT", "TITLE_MISMATCH")   # the rows the night gives a content check by itself (AUTO_VERIFY)
NO_VERDICT = ("inconclusive - Whisper", "ERROR", "could not read the movie from the arr", "ffprobe failed", "episode not found in the arr", "not enough episode descriptions", "no synopsis in the arr")
# ^ the check could not run, or had nothing to compare with: no answer about the file. It waits 1, 3, then 7 days, like a check that ran out of time.
def file_ident(path):
    """(size, modified time) of the file at `path`, or None when it is not there."""
    try: st = os.stat(path); return st.st_size, st.st_mtime
    except (OSError, TypeError, ValueError): return None
def kept_verdict(conn, finding, path):
    """(conclusion, when) of the last content check on this row, if it was made on the very file at `path` now (same path, size and modified
    time); else None. Read-only: a verdict for an older file simply no longer counts, and the next finished check replaces it."""
    r = conn.execute("SELECT path, size, mtime, concl, ts FROM verdict WHERE finding=?", (finding,)).fetchone()
    if not r or not path or os.path.normpath(r[0] or "") != os.path.normpath(path): return None
    now_ = file_ident(path)
    return (r[3], r[4]) if now_ and now_[0] == r[1] and abs(now_[1] - (r[2] or 0)) < 1 else None
def verdict_severity(code, concl, sev):
    """The row's severity once the content check has spoken."""
    if concl.startswith(("MISLABELED", "MULTI-EPISODE", "DUPLICATE CONTENT")): return "high"
    if code == "TITLE_MISMATCH" and concl.startswith(("NOT A COPY", "CONTENT MATCHES", "CONSISTENT", "PROBABLY CORRECT")): return "low"   # odd embedded title, right content
    if code in VERIFY_CODES and sev == "high": return "medium"
    return sev
def with_verdict(conn, finding, code, sev, path, detail):
    """(detail, severity) as the audit writes a row: the check's fresh words, with a kept verdict put back in front."""
    v = kept_verdict(conn, finding, path)
    if not v: return detail, sev
    return f"[verified {datetime.datetime.fromtimestamp(v[1]):%H:%M}: {v[0]}] || {detail}", verdict_severity(code, v[0], sev)
def verify_candidates(conn):
    """[(id, app, fid, label, path, code)]: open rows the night may give a content check, newest first. The nightly run and Tonight's plan both
    read this, so the plan says what the night does. A row with a verdict on the file that is there now is not one (H4). Those rows are left out
    before the list is cut to 300, so a long run of newer rows with verdicts never hides an older row that still needs its check."""
    rows = conn.execute(f"SELECT id, app, fid, label, path, check_code FROM finding WHERE resolved_at IS NULL AND check_code IN ({','.join('?' * len(VERIFY_CODES))}) AND app IN ('sonarr','whisparr','radarr') ORDER BY first_seen DESC", VERIFY_CODES).fetchall()
    return [r_ for r_ in rows if not kept_verdict(conn, r_[0], r_[4])][:300]
def _verify_job(job):
    t0 = time.time(); slow = False; ident = file_ident(job["path"]); _BUDGET.until = t0 + VERIFY_BUDGET_S   # #98: the whole check, every clip and every engine, shares one budget
    try:
        try: concl, det = verify_content(job["app"], job["fid"], job["path"], job["parent_id"], job["ep_ids"], arr_apps())
        except TooSlow: slow = True
        except Exception as e: concl, det = err_result(e), ""
        slow = slow or budget_spent()   # a step that swallowed its own timeout returned an answer built from part of the evidence: it does not count
    finally: _BUDGET.until = None
    conn = db()
    try:
        row = conn.execute("SELECT detail FROM finding WHERE id=?", (job["finding"],)).fetchone()
        base_detail = re.sub(r"^(\[(?:verified|check took too long) [^\]]*\]\s*(\|\|\s*)?)+", "", row[0]) if row else ""
        if slow:   # no verdict, no change of severity; the night tries again after a pause that grows each time (1, 3, then 7 days)
            conn.execute("DELETE FROM verdict WHERE finding=?", (job["finding"],))   # H4: this check decided nothing, so no older verdict stands in for it
            conn.execute("UPDATE finding SET detail = ? WHERE id=? AND resolved_at IS NULL", (f"{VERIFY_SLOW_MARK} {datetime.datetime.now():%H:%M}] || {base_detail}", job["finding"]))
            record_action(conn, "on", "verify", job["app"], job["fid"], job["label"], f"content check by {job['actor']} ({(time.time()-t0):.0f}s)", f"FAILED {say_verify_slow()}")
            fix_failed(conn, "verify", job.get("path") or "", f"took over {VERIFY_BUDGET_S // 60} min"); conn.commit(); refresh_reports(conn)
            return "failed"
        t1 = time.time()
        if concl.startswith(WHISPER_WAITS):   # QA r7 L4: no answer because Whisper was not there: the night asks again once it is, and never gives up on the file for it
            conn.execute("DELETE FROM verdict WHERE finding=?", (job["finding"],)); whisper_wait(conn, "verify", job.get("path") or "", concl)
        elif concl.startswith(NO_VERDICT):   # H4: no answer about the file; nothing is kept, and the night waits 1, 3, then 7 days before it asks again
            conn.execute("DELETE FROM verdict WHERE finding=?", (job["finding"],)); fix_failed(conn, "verify", job.get("path") or "", concl)
        else:   # H4: a verdict, kept with the file it was made on: every audit puts it back on the row, and the night does not ask again until the file changes
            fix_ok(conn, "verify", job.get("path") or "")
            if ident: conn.execute("INSERT OR REPLACE INTO verdict(finding, path, size, mtime, concl, ts) VALUES(?,?,?,?,?,?)", (job["finding"], job["path"], ident[0], ident[1], concl, t1))
        conn.execute("UPDATE finding SET detail = ? WHERE id=? AND resolved_at IS NULL", (f"[verified {datetime.datetime.fromtimestamp(t1):%H:%M}: {concl}] || {base_detail}", job["finding"]))
        record_action(conn, "on", "verify", job["app"], job["fid"], job["label"], f"content check by {job['actor']} ({(time.time()-t0):.0f}s)", f"{concl} | {det}"[:400])
        chk, sev0 = conn.execute("SELECT check_code, severity FROM finding WHERE id=?", (job["finding"],)).fetchone() or ("", "")
        if chk in ("RUNTIME_LONG", "RUNTIME_SHORT") and (concl.startswith("CONTENT MATCHES") or concl.startswith("CONSISTENT with")):
            add_ignore_rule(f"{job['finding']}   # verified {chk} {job['label']} - right episode, just a different cut"); resolve_finding(conn, job["finding"])
            record_action(conn, "on", "auto-silence", job["app"], job["fid"], job["label"], f"{chk} verified as the right episode", "silenced - extended/alternate cut, nothing to fix")
        elif chk:   # the same rule the audit uses when it puts a kept verdict back
            conn.execute("UPDATE finding SET severity=? WHERE id=? AND resolved_at IS NULL", (verdict_severity(chk, concl, sev0), job["finding"]))
        conn.commit(); refresh_reports(conn)
    finally: conn.close()
FOLLOW_WAITS = (90, 240, 600)   # seconds before each look: Plex and the arrs take a minute or more to pick a file up
FOLLOW_WHAT = {"plex": ("Plex lists the file now", "Plex still does not list it"), "arr": ("the arr lists the file now", "no arr lists it yet")}
def _followup_job(job, sleep=time.sleep):
    """#41: after 'Ask Plex to rescan' / 'Ask the arr to rescan', look again until the file shows up (the row closes, with proof in Actions)
    or the looks run out (the row stays, and Actions says what is still missing). Never ends silently."""
    what = job.get("what"); path = job.get("path") or ""; yes, no = FOLLOW_WHAT.get(what, ("done", "not yet"))
    for i, wait in enumerate(job.get("waits") or FOLLOW_WAITS):
        sleep(wait)
        conn = db()
        try:
            row = conn.execute("SELECT resolved_at FROM finding WHERE id=?", (job.get("finding"),)).fetchone()
            if not row or row[0] is not None: return "already closed"
        finally: conn.close()
        try: found = (os.path.normpath(path) in plex_inventory()) if what == "plex" else bool(arr_lists_path(arr_apps(), path)) if what == "arr" else False
        except Exception as e: found = False; log("follow-up:", repr(e))
        if found:
            conn = db()
            try: resolve_finding(conn, job["finding"], yes); record_action(conn, "on", "followup", job.get("app", ""), job.get("fid", 0), job.get("label", ""), f"checked after {job.get('after', 'the fix')}", f"verified: {yes} (look {i + 1})"); refresh_reports(conn)
            finally: conn.close()
            return "verified"
    conn = db()
    try: record_action(conn, "on", "followup", job.get("app", ""), job.get("fid", 0), job.get("label", ""), f"checked after {job.get('after', 'the fix')}", f"not yet: {no} after {sum(job.get('waits') or FOLLOW_WAITS) // 60} min - the row stays; the next audit looks again"); refresh_reports(conn)
    finally: conn.close()
    return "not yet"
RUNNING = {}   # job id -> when a worker of this process started it. #98: the page's timer counts only these, so a job nobody runs never looks busy
def _job_status(jid, **cols):
    """Save a job's status. A busy database is tried again and never ends the worker (#98: a failed write ended the thread; its job stayed
    'running' for good and nothing else in that lane ran until a restart). -> saved?"""
    sets = ", ".join(f"{k}=?" for k in cols)
    for i in range(3):
        try:
            conn = db()
            try: conn.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*cols.values(), jid)); conn.commit(); return True
            finally: conn.close()
        except Exception as e: log(f"job {jid}: could not save its status, try {i + 1} of 3: {e!r}"); time.sleep(2 * (i + 1))
    return False
def sub_worker(q=None):
    q = q or SUB_Q; held_run = 0
    while True:
        item = q.get(); job = item[2] if isinstance(item, tuple) else item; jid = job.get("_id")
        settle_ = import_settle(job)
        if settle_ > 0:   # #140: an import check whose arr may still be renaming goes back in line (shown as queued, never as running)
            q.task_done(); q.put((item[0], next(_SEQ), job) if isinstance(item, tuple) else item); time.sleep(min(settle_, 0.25)); continue
        try: why_ = job_waits(job) if E("JOBS", "on") != "off" else ""
        except Exception as e: log("quiet hours:", repr(e)); why_ = ""
        if why_:   # F21: back in line behind everything else waiting; pause only once every waiting job is on hold, then look again
            HELD[jid] = why_; held_run += 1; q.task_done()
            q.put((item[0], next(_SEQ), job) if isinstance(item, tuple) else item)
            if held_run > q.qsize() - 1: time.sleep(QUIET_RECHECK_S); held_run = 0
            continue
        held_run = 0; HELD.pop(jid, None); RUNNING[jid] = time.time(); st = "failed"
        _job_status(jid, status="running", started_at=RUNNING[jid])
        try:
            if E("JOBS", "on") == "off" and job.get("type") != IMPORT_JOB: st = "skipped"   # staging copy: record, never run (would hit the real Bazarr/Whisper); an import check only reads, and ran there before it had a line
            else:
                res = ({IMPORT_JOB: _import_job, "whisper": _whisper_job, "verify": _verify_job, "subsync": _subsync_job, "bazarrsync": _bazarrsync_job, "langdetect": _langdetect_job, "followup": _followup_job}.get(job.get("type"), _subsearch))(job)
                st = res if res in ("failed", "skipped") else "done"   # 'failed': the job ended on purpose without a result (a content check out of time); 'skipped': nothing to do it with (#150: Whisper not set up)
        except Exception as e: note_error("sub worker:", repr(e)); st = "failed"
        finally:
            RUNNING.pop(jid, None); _job_status(jid, status=st, done_at=time.time()); q.task_done()
def trash_list():
    out = []; logmap = trash_log()
    for d, _, files in os.walk(TRASH_DIR) if os.path.isdir(TRASH_DIR) else []:
        for fn in files:
            if fn == "LOG.txt": continue
            p = os.path.join(d, fn); parts = os.path.relpath(p, TRASH_DIR).split(os.sep)
            kind, day = (parts[0], parts[1]) if parts[0] in TRASH_KEEP else ("regrab", parts[0])
            rest = parts[2:] if parts[0] in TRASH_KEEP else parts[1:]
            if len(rest) > 1 and is_trash_slot(rest[0]): rest = rest[1:]   # TRASH/<kind>/<day>/+2/...: a second move of the same name that day (#A)
            e = logmap.get(p); ts, why, orig = (e["ts"], e["why"], e["orig"]) if e else ("", "", os.path.join(MEDIA_ROOT, *rest))
            try: size = os.path.getsize(p)
            except OSError: size = 0
            keep = TRASH_KEEP.get(kind, TRASH_DAYS)
            try: purge_on = (datetime.date.fromisoformat(day) + datetime.timedelta(days=keep)).isoformat()
            except ValueError: purge_on = "?"
            out.append(dict(dest=p, kind=kind, day=day, name=fn, size=size, original=orig, why=why, quarantined=ts, purge_on=purge_on, original_exists=os.path.exists(orig)))
    out.sort(key=lambda x: (x["kind"], x["day"], x["name"], x["dest"])); return out   # dest last: the same file name from two folders keeps one order, however the disk lists them (tests/scan_order.py)
def ui_restore(conn, body, actor):
    dest = body.get("dest") or ""
    dest = os.path.realpath(dest); root_ = os.path.realpath(TRASH_DIR)   # normalise first, then check, then use only the normalised path
    if not dest.startswith(root_ + os.sep) or not os.path.isfile(dest): return 400, {"error": "not a quarantined file"}
    entry = next((t for t in trash_list() if t["dest"] == dest), None)
    if not entry: return 404, {"error": "not in trash listing"}
    orig = entry["original"]
    if os.path.exists(orig): return 409, {"error": "a file already exists at the original path", "original": orig}
    left = restore_file(dest, orig)
    conn.execute("DELETE FROM probe WHERE path=?", (orig,))
    conn.execute("UPDATE regrab SET status='restored', note=?, checked_at=? WHERE trash_dest=? AND status IN ('pending','given_up')", (f"restored via UI by {actor}", time.time(), dest))
    resc = rescan_for_path(arr_apps(), orig) if entry["kind"] == "regrab" else "duplicate restored (arr not involved)"; plx = plex_refresh(orig)
    record_action(conn, "on", "restore", entry["kind"], dest, os.path.basename(orig), f"restored by {actor}", f"{resc}; {plx}" + (f"; {left}" if left else "")); refresh_reports(conn)
    return 200, {"ok": True, "original": orig, "rescan": f"{resc}; {plx}", "note": left}
def ui_purge(conn, body, actor):
    kind = body.get("kind"); n = 0; freed = 0
    if kind not in TRASH_KEEP and kind != "all": return 400, {"error": "kind must be dedupe, regrab or all"}
    guard_write(f"purge trash ({kind})")   # #D: a read-only copy never deletes from the trash
    keep = regrab_keeps(conn); kept = 0
    for t in trash_list():
        if kind != "all" and t["kind"] != kind: continue
        if os.path.normpath(t["dest"]) in keep: kept += 1; continue   # #F: a re-download still waits for it
        try: os.remove(t["dest"]); n += 1; freed += t["size"]
        except OSError as e: log("purge:", e)
    for d, dirs, files in os.walk(TRASH_DIR, topdown=False):
        if d != TRASH_DIR and not os.listdir(d):
            try: os.rmdir(d)
            except OSError: pass
    note = SAY_PURGE_KEPT.format(n=kept) if kept else ""
    record_action(conn, "on", "purge", "trash", kind, f"{n} files", f"purge-now ({kind}) by {actor}", f"freed {freed/1e9:.1f} GB" + (f"; kept {kept} file(s) a re-download still waits for" if kept else "")); refresh_reports(conn)
    return 200, {"ok": True, "deleted": n, "freed_gb": round(freed / 1e9, 1), "kept": kept, "note": note}
def reconcile_disk_findings(conn):
    n = 0
    for fid, path, code in conn.execute("SELECT id, path, check_code FROM finding WHERE resolved_at IS NULL AND app='disk'").fetchall():
        if path and not os.path.exists(path) and sweep_may_close("gone", code, path, path): conn.execute("UPDATE finding SET resolved_at=? WHERE id=?", (time.time(), fid)); n += 1
    if n: conn.commit(); log(f"reconcile: cleared {n} disk findings whose file is gone"); refresh_reports(conn)
    return n
def ui_state(conn):
    try: latest = json.load(open(os.path.join(REPORT_DIR, "latest.json")))
    except Exception: latest = {"findings": [], "actions": [], "counts": {}, "by_severity": {}, "run": {}}
    n, tot = trash_stats(); latest["trash"] = dict(files=n, gb=round(tot / 1e9, 1), keep=TRASH_KEEP, dir=TRASH_DIR)
    latest["progress"] = dict(PROGRESS, say=progress_say(PROGRESS)); latest["gates"] = dict(ARR_RESCAN=ARR_RESCAN, DEDUPE=DEDUPE, REMEDIATE=REMEDIATE, PAPERCLIP=PAPERCLIP, PLEX_CHECK=PLEX_CHECK, PLEX_REFRESH=PLEX_REFRESH)
    latest["ignore_rules"] = open(IGNORE_FILE).read() if os.path.exists(IGNORE_FILE) else ""
    latest["regrabs"] = [dict(ts=datetime.datetime.fromtimestamp(r[0]).isoformat(timespec="minutes"), app=r[1], label=r[2], code=r[3], status=r[4], note=r[5], actor=r[6], waiting_on=regrab_waiting_on(r[1], r[4], r[5]),
                              checked=datetime.datetime.fromtimestamp(r[7]).isoformat(timespec="minutes") if r[7] else "", orig=r[8], wait_days=float(cfg("REGRAB_WAIT_DAYS", REGRAB_WAIT_DAYS)))
                         for r in conn.execute("SELECT ts,app,label,code,status,note,actor,checked_at,orig_path FROM regrab ORDER BY ts DESC LIMIT 100")]
    latest["health"] = health_info(); latest["sub_queue"] = SUB_Q.qsize()
    act = {}; recent = []; active_ = []; now_ = time.time()
    rows_ = conn.execute("SELECT id, status, job, ts, done_at, started_at FROM jobs WHERE status IN ('queued','running') ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, id").fetchall() \
          + conn.execute("SELECT id, status, job, ts, done_at, started_at FROM jobs WHERE status NOT IN ('queued','running') AND done_at > ? ORDER BY done_at DESC LIMIT 12", (now_ - 6 * 3600,)).fetchall()
    for jid_, st_, raw, ts_, done_, started_ in rows_:   # active jobs first (all of them), then the last 12 finished
        jb = _jload(raw)
        if not jb: continue
        kind = jb.get("type", "subsearch"); live = st_ in ("queued", "running"); waiting = run_for = None
        if live:   # #98: 'running' is what a worker of this process runs right now, timed from when it started; a job on hold says why it waits
            if jid_ in HELD: st_, waiting = "waiting", HELD[jid_]
            elif jid_ in RUNNING: st_, run_for = "running", int(now_ - RUNNING[jid_])
            else: st_ = "queued"
            e_ = act.setdefault(kind, {"queued": 0, "running": 0, "waiting": 0, "running_for": 0}); e_[st_] += 1
            if run_for is not None: e_["running_for"] = max(e_["running_for"], run_for)
            active_.append((st_, jb, RUNNING.get(jid_) or ts_))
        res_ = conn.execute("SELECT result FROM action WHERE kind=? AND label=? AND ts>=? ORDER BY ts DESC LIMIT 1", (kind, jb.get("label", ""), (started_ or ts_) - 1)).fetchone() if not live else None   # the outcome, so the jobs table does not say only DONE
        recent.append(dict(type=kind, status=st_, label=jb.get("label", ""), result=(res_[0] if res_ else ""), queued=datetime.datetime.fromtimestamp(ts_).isoformat(timespec="minutes"), done=datetime.datetime.fromtimestamp(done_).isoformat(timespec="minutes") if done_ else "", running_for=run_for, waiting=waiting))
    busy_marks(latest.get("findings") or [], active_, PRESSING)
    aim = ai_made_map(conn)   # #53: the page offers 'Make AI subtitles' once, then 'again in pieces' once, then neither
    for f_ in latest.get("findings") or []:
        if f_.get("check") in SUB_CODES: f_["ai"] = aim.get(f_.get("title") or f_.get("label") or "", "")
    retired_ = {p_ for (p_,) in conn.execute("SELECT path FROM fixtry WHERE after=before")}   # #49
    for f_ in latest.get("findings") or []:
        if f_.get("path") in retired_: f_["tried"] = fix_retired(conn, f_)
    latest["jobs"] = {"active": act, "recent": recent, "held": len(HELD), "quiet": (sorted(set(HELD.values())) or [""])[0]}; latest["whisper_live"] = whisper_live(); latest["whisper_engine"] = _WL.get("engine", {}); latest["tests"] = tests_status()
    latest["devices"] = {"available": {k: v[0] for k, v in DEVICE_PROFILES.items()}, "chosen": devices_chosen()}; latest["names"] = CHECK_NAMES; latest["switches"] = CHECK_SWITCH; latest["sev_names"] = SEV_NAMES; latest["auth"] = {"enabled": bool(auth_conf(conn)), "user": (auth_conf(conn) or {}).get("user"), "viewer": ((auth_conf(conn) or {}).get("viewer") or {}).get("user"), "local_no_login": local_no_login(conn), "local_no_login_env": LOCAL_NO_LOGIN_ENV in ("0", "1")}
    latest["sandbox"] = SANDBOX; latest["orphan_skip"] = orphan_skip_info(conn)
    ab_ = about_info(fetch=False, conn=conn); latest["about"] = {"version": ab_["version"], "update_available": ab_["update_available"], "latest": ab_["latest"]["tag"]}
    try:
        apps_ = arr_apps(); latest["setup"] = dict(arrs=sorted(apps_), bazarr=bool(bazarr_conf()[1]), plex=bool(plex_token()), first_run_done=bool(conn.execute("SELECT 1 FROM run WHERE finished IS NOT NULL LIMIT 1").fetchone()), degraded=degraded())
    except Exception as e: latest["setup"] = {"error": repr(e)}
    try: latest["plan"] = plan_tonight(conn)
    except Exception as e: latest["plan"] = {"error": repr(e)}
    try: latest["today"] = today_summary(conn)
    except Exception as e: latest["today"] = {"error": repr(e)}
    try: latest["space"] = space_view(conn)
    except Exception as e: latest["space"] = {"error": repr(e)}
    return latest
JOB_WORDS = {IMPORT_JOB: "check after import", "whisper": "AI subtitles", "subsearch": "Bazarr search", "verify": "content check", "subsync": "subtitle timing check", "bazarrsync": "Bazarr re-time"}
JOB_SERVICE = {"whisper": "Bazarr", "subsearch": "Bazarr", "bazarrsync": "Bazarr", "verify": "The speech-to-text service", "subsync": "The speech-to-text service", "langdetect": "The speech-to-text service"}
def plain_failure(kind, err):
    """Q38 (2026-11-18): a failed job's reason in one plain sentence, never the Python error. `err` is the action result ('ERROR URLError(...)' or 'FAILED <sentence>')."""
    e_ = str(err or ""); svc = JOB_SERVICE.get(kind, "A service Auditarr needs")
    if e_.startswith("FAILED"): return e_[6:].strip(" :")   # already a sentence written for people
    e_ = re.sub(r"^ERROR\s*", "", e_)
    if re.search(r"refused|RemoteDisconnected|closed connection|Connection reset|No route|unreachable|Name or service not known|name resolution|nodename|gaierror|BrokenPipe", e_, re.I): return f"{svc} could not be reached: nothing answered at its address. Check that it is running."
    if re.search(r"timed? ?out|TimeoutError", e_, re.I): return f"{svc} did not answer in time. It may be busy; try again later."
    m = re.search(r"HTTP(?: Error)? (\d{3})", e_)
    if m and m.group(1) in ("401", "403"): return f"{svc} refused Auditarr's key. Check the key on the Setup page."
    if m and m.group(1) == "404": return f"{svc} does not know this file any more. A new audit tidies this up."
    if m and m.group(1).startswith("5"): return f"{svc} had a problem of its own (error {m.group(1)}). Its own log says why."
    return "Something went wrong inside Auditarr. About → Recent errors has the details for a bug report."
def failed_jobs(conn, hours=24):
    """Background jobs that ended in an error in the last `hours` hours, with no later success or retry for the same title. -> [dict(title, why, job_id, kind, label)]"""
    out = []; seen = set(); cut = time.time() - hours * 3600
    for kind, label, result, ts_ in conn.execute("SELECT kind, label, result, ts FROM action WHERE ts > ? AND (result LIKE 'ERROR%' OR result LIKE 'FAILED%') AND kind IN ('whisper','subsearch','verify','subsync') ORDER BY ts DESC", (cut,)):
        if (kind, label) in seen: continue
        seen.add((kind, label))
        if conn.execute("SELECT 1 FROM action WHERE kind=? AND label=? AND ts > ? AND result NOT LIKE 'ERROR%' AND result NOT LIKE 'FAILED%'", (kind, label, ts_)).fetchone(): continue   # it worked later
        if conn.execute("SELECT 1 FROM action WHERE kind='retry' AND label=? AND ts > ?", (label, ts_)).fetchone(): continue   # already retried, wait for it
        row = conn.execute("SELECT id FROM jobs WHERE job LIKE ? AND job LIKE ? ORDER BY id DESC LIMIT 1", (f'%"type": "{kind}"%', f'%"label": {json.dumps(label)}%')).fetchone()
        why = plain_failure(kind, str(result).split(" | ")[0])
        out.append(dict(kind=kind, label=label, job_id=row[0] if row else None, title=f"{JOB_WORDS.get(kind, kind)} for {label}", why=f"{why} Retry runs it again once that is sorted."))
    return out
def retry_job(conn, job_id, actor):
    """Queue a copy of an earlier job (the Retry button on a failed one)."""
    row = conn.execute("SELECT job FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row: return 404, {"error": "that job is not on record any more"}
    job = json.loads(row[0]); job.pop("_id", None); job["actor"] = f"retry by {actor}"; job["prio"] = 2
    enqueue(job); record_action(conn, "on", "retry", job.get("app", ""), job.get("fid") or job.get("episodeid") or job.get("radarrid") or "", job.get("label", ""), f"{JOB_WORDS.get(job.get('type'), job.get('type'))} queued again by {actor}", "queued ahead of routine jobs")
    refresh_reports(conn); return 200, {"ok": True, "queued": True, "note": f"{JOB_WORDS.get(job.get('type'), job.get('type'))} for {job.get('label', '')} is queued again; the result lands in Actions"}
def today_summary(conn, since=None, loss_since=None):
    """What happened since the last nightly run and what needs a human. Used by the Today panel and the daily digest. loss_since: the morning
    message leaves out the losses an earlier message carried already (QA r7 L1)."""
    now = time.time(); since = since or (now - 26 * 3600)
    raw = conn.execute("SELECT kind, mode, result, label, ts FROM action WHERE ts>=?", (since,)).fetchall(); acts = [a[:4] for a in raw]
    did = {}
    for k, m, r, l in acts:
        if m != "on" or k in ("ui-error", "settings", "ignore"): continue
        key = {"dedupe": "duplicates quarantined", "subtag": "subtitle tracks labelled", "fixheader": "lying headers repaired", "remuxmkv": "MP4 files rewrapped as MKV", "followup": "fixes checked afterwards", "fixtag": "audio tags fixed", "fixsync": "audio delays removed",
               "regrab": "re-grabs started", "whisper": "AI subtitles made", "subsearch": "Bazarr searches", "watch-priority": "subtitle pushes for what people are watching", "subsync": "subtitle timings checked", "subsync-fix": "subtitles re-timed", "retry": "failed jobs retried", "langdetect": "spoken languages detected", "verify": "content checks", "auto-silence": "verified cuts silenced", "plex-refresh": "Plex folder refreshes",
               "acceptlang": "languages accepted", "search": "searches triggered", "unqueue": "stuck downloads taken off the queue", "quarantine": "files quarantined", "restore": "files restored", "purge": "trash purges",
               "fixdefaults": "default audio/subtitle flags set", "plexselect": "Plex track selections checked", "archive": "seasons archived"}.get(k)
        if key and not str(r).startswith(("ERROR", "FAILED", "not done", "no subtitle")): did[key] = did.get(key, 0) + 1
    outcomes = {}
    for (st_,) in conn.execute("SELECT status FROM regrab WHERE checked_at>=?", (since,)): outcomes[st_] = outcomes.get(st_, 0) + 1
    err_rows = [a for a in raw if str(a[2]).startswith("ERROR")][-5:]
    errors = [f"{k}: {l[:40]} - {str(r)[:80]}" for k, m, r, l, ts_ in err_rows]; error_at = [datetime.datetime.fromtimestamp(ts_).strftime("%a %H:%M") for *_, ts_ in err_rows]
    needs = night_loss_notices(conn, since if loss_since is None else max(since, loss_since)); up = upcoming_set(conn); seen_ids = set()   # loss guard: many files gone from one title between two audits comes first, so the morning message always shows it
    if up:   # F2: what someone is about to watch comes first, down to medium
        for sev, code, label, detail, fid, app_, afid_ in conn.execute("SELECT severity, check_code, label, detail, id, app, fid FROM finding WHERE resolved_at IS NULL AND severity IN ('medium','high','critical') AND detail NOT LIKE '[working:%' ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 ELSE 2 END LIMIT 400"):
            if (app_, afid_) in up and len([n for n in needs if n.get("upcoming")]) < 8: needs.append(dict(kind="finding", sev=sev, check=code, name=check_name(code), title=label, why="Up next in Plex. " + plain_sentence(code, sev, label, detail), id=fid, upcoming=True)); seen_ids.add(fid)
    for sev, code, label, detail, fid in conn.execute("SELECT severity, check_code, label, detail, id FROM finding WHERE resolved_at IS NULL AND severity IN ('high','critical') AND detail NOT LIKE '[working:%' ORDER BY first_seen DESC LIMIT 20"):
        if fid not in seen_ids: needs.append(dict(kind="finding", sev=sev, check=code, name=check_name(code), title=label, why=plain_sentence(code, sev, label, detail), id=fid))
    for label, code, note, app_ in conn.execute("SELECT label, code, note, app FROM regrab WHERE status='pending' AND ts < ?", (now - (float(cfg("REGRAB_WAIT_DAYS", REGRAB_WAIT_DAYS)) - 1) * 86400,)):
        needs.append(dict(kind="regrab", sev="medium", check=code, title=label, why=(note[0].upper() + note[1:]) if regrab_waiting_on(app_, "pending", note) else "re-grab has not produced a file; the original comes back automatically within a day"))   # L11: a dead app must not leave the original in the trash silently
    for label, code, note, dest, orig in conn.execute("SELECT label, code, note, trash_dest, orig_path FROM regrab WHERE status='given_up'"):   # QA r5 L1: its app is gone; Put back is up to a person
        if dest and os.path.isfile(dest) and not os.path.exists(orig or ""): needs.append(dict(kind="regrab", sev="medium", check=code, title=label, why=note))
    uf = {}
    for (l,) in conn.execute("SELECT label FROM finding WHERE resolved_at IS NULL AND check_code IN ('MISSING_EPISODE','MISSING_MOVIE') AND severity='medium' AND first_seen < ?", (now - 14 * 86400,)):
        s_ = l.rsplit(" S", 1)[0]; uf[s_] = uf.get(s_, 0) + 1
    if uf:
        top = ", ".join(f"{s_} ({n_})" for s_, n_ in sorted(uf.items(), key=lambda kv: -kv[1])[:3])
        needs.append(dict(kind="unfound", sev="low", check="UNFOUND", title=f"{sum(uf.values())} released item(s) not found in 14+ days", why=f"your indexers have nothing: {top} - 'search all missing' on the show, or check Prowlarr"))
    gu = gave_up(conn)   # #40: files the night stopped trying after 3 failures
    if gu:
        ex = "; ".join(f"{os.path.basename(p_)[:60]} ({FIX_WORDS.get(k_, k_)}: {(e_ or '').strip()[:80]})" for k_, p_, t_, e_ in gu[:3])
        needs.append(dict(kind="gaveup", sev="low", check="GAVEUP", title=f"{len(gu)} file(s): the night gave up after {GIVE_UP_AFTER} failed tries", why=f"{ex}{' …' if len(gu) > 3 else ''}. It tries again by itself once the file changes; Actions has each error"))
    needs += recycle_bin_notices(conn)   # loss guard: deleting in that app removes files for good (informs, never counted: NOT_COUNTED)
    t_soon = [t for t in trash_list() if t["purge_on"] <= (datetime.date.today() + datetime.timedelta(days=1)).isoformat()]
    if t_soon: needs.append(dict(kind="trash", sev="low", check="TRASH", title=f"{len(t_soon)} file(s) purge within 24 h ({sum(t['size'] for t in t_soon)/1e9:.1f} GB)", why="restore anything you still want from the Trash tab"))
    ts_ = tests_status()
    for fj in failed_jobs(conn)[:5]: needs.append(dict(kind="job", sev="medium", check="JOBFAIL", name="A job failed", title=fj["title"], why=fj["why"], job_id=fj["job_id"]))
    if not ts_["ok"]:
        fails = [(f.get("name", "") + (f" ({f['info']})" if f.get("info") else "")) if isinstance(f, dict) else str(f) for f in (ts_["selftest"].get("failed") or []) + (ts_["uibot"].get("failed") or [])]
        which = "a self-test on this server is failing" if fails else ""
        for app_, r_ in sorted(((ts_.get("demo") or {}).get("demos") or {}).items()):   # Q40 canary: say it is the public demo, not this server
            if r_.get("failed") or not r_.get("total"):
                fails.append(f"public {app_.capitalize()} demo {r_.get('passed', 0)}/{r_.get('total', 0)}: " + "; ".join(r_.get("failed") or ["did not answer"])); which = which or "the nightly check of the public demo is failing"
        bk_ = ts_.get("backup") or {}
        if bk_ and not bk_.get("ok"): fails.append(f"backup proof: {bk_.get('integrity') or 'failed'}"); which = which or "the nightly backup proof failed"
        needs.append(dict(kind="tests", sev="high" if "server" in which or "backup" in which else "medium", check="SELFTEST", title=which or "a self-test is failing",
                          why=("; ".join(fails)[:220] + ". It reruns tonight; the History tab shows every result.") if fails else "see the History tab"))
    h = health_info()
    if h["status"] not in ("ok", "running"): needs.append(dict(kind="health", sev="high", check="HEALTH", title=f"audit is {h['status']}", why=f"last run {h.get('last_run')}"))
    if h.get("degraded"): needs.append(dict(kind="health", sev="high", check="HEALTH", name="Service unreachable", title=f"{', '.join(h['degraded'])} could not be reached during the last run", why="the checks that need it were skipped, everything else ran. Check that the service is up and that its address in the container settings is right."))
    run_ = last_run_info(conn)
    try:
        sp = {k: v for k, v in conn.execute("SELECT status, sum(bytes) FROM watch WHERE status IN ('watched_cold','never_watched') GROUP BY status")}
        if sp: needs.append(dict(kind="space", sev="low", check="SPACE", title=f"{(sp.get('watched_cold') or 0)/1e9:.0f} GB watched & cold, {(sp.get('never_watched') or 0)/1e9:.0f} GB never watched", why="candidates to archive - Space tab"))
    except Exception: pass
    return dict(since=datetime.datetime.fromtimestamp(since).isoformat(timespec="minutes"), did=did, regrab_outcomes=outcomes, errors=errors, error_at=error_at, needs=needs, scores=library_scores(conn), upcoming=len(up),
                new=run_.get("new", 0), resolved=run_.get("resolved", 0), active=run_.get("active", 0), trash=run_.get("trash", {}))
def digest_text(t):
    need = [x for x in t["needs"] if x.get("kind") not in NOT_COUNTED]; fyi = [x for x in t["needs"] if x.get("kind") in NOT_COUNTED]   # QA r7 L6: a line that only informs is not a "need you"
    lines = [f"Needs you: {len(need)}" if need else "Needs you: nothing"]
    lines += [f"  - {SEV_NAMES.get(x['sev'], x['sev'])} · {x.get('name') or check_name(x['check'])}: {x['title'][:60]}" for x in need[:6]]
    if len(need) > 6: lines.append(f"  ... and {len(need)-6} more")
    lines += [f"Good to know: {x['title'][:60]}" for x in fyi[:3]]
    lines.append("Night did: " + (", ".join(f"{v} {k}" for k, v in sorted(t["did"].items(), key=lambda kv: -kv[1])) or "nothing to do"))
    if t["regrab_outcomes"]: lines.append("Re-grab results: " + ", ".join(f"{v} {k}" for k, v in t["regrab_outcomes"].items()))
    if t["errors"]: lines.append("Errors: " + "; ".join(t["errors"][:3]))
    if t.get("log_line"): lines.append(t["log_line"])
    if t.get("scores"): lines.append("Library health: " + " · ".join(f"{k} {v['score']:g}" for k, v in sorted(t["scores"].items())))
    lines.append(f"Findings: {t['active']} active ({t['new']} new, {t['resolved']} resolved) · trash {t['trash'].get('files', 0)} files / {t['trash'].get('gb', 0)} GB")
    return "\n".join(lines)
def dedupearr_digest():
    """Dedupearr's own morning summary (its /api/digest), so both apps arrive as one phone message. -> None when no address is set, else
    {"lines": [...], "reclaim_h": str, "high": bool}. What comes back is shown as text and nothing else: lines are cut to length and count."""
    base = (setting("DEDUPEARR_URL") or "").strip().rstrip("/")
    if not base: return None
    try:
        key = (setting("DEDUPEARR_KEY") or "").strip()   # dedupearr #39: with its sign-in on, Dedupearr lets this one call in by the shared key
        j = json.loads(urllib.request.urlopen(urllib.request.Request(base + "/api/digest", headers={"Accept": "application/json", **({"X-Digest-Key": key} if key else {})}), timeout=20).read())
        lines = [re.sub(r"[\x00-\x1f]", " ", str(x))[:160] for x in j["lines"] if isinstance(x, str)][:14]
        if not lines: raise ValueError("no lines")
        dep_status("dedupearr", True)
        return {"lines": lines, "reclaim_h": str(j.get("reclaim_h") or "")[:12] if j.get("reclaim_bytes") else "", "high": j.get("priority") == "high"}
    except Exception as e:
        log("dedupearr digest:", repr(e)[:160]); dep_status("dedupearr", False, repr(e)[:160])
        return {"lines": ["no answer this morning - is it running? If it asks for a sign-in, set the same key in both apps (Dedupearr key here, DIGEST_KEY there)"], "reclaim_h": "", "high": False}
def digest_join(text, dd):
    """Auditarr's lines, then Dedupearr's under its own name."""
    return text if not dd else text + "\n\nDedupearr:\n" + "\n".join(dd["lines"])
def ui_history(conn):
    runs = []
    for r in conn.execute("SELECT started,finished,files,probed,active,new,resolved,extra FROM run ORDER BY started DESC LIMIT 120"):
        try: ex = json.loads(r[7] or "{}")
        except Exception: ex = {}
        runs.append(dict(started=datetime.datetime.fromtimestamp(r[0]).isoformat(timespec="minutes"), duration_s=round((r[1] or r[0]) - r[0]), files=r[2], probed=r[3], active=r[4], new=r[5], resolved=r[6], **{k: ex.get(k) for k in ("by_severity", "dedupes", "regrabs", "purged", "trash_gb", "plex_refreshed")}))
    days = {}
    for ts, kind, mode, result in conn.execute("SELECT ts,kind,mode,result FROM action WHERE ts>?", (time.time() - 90 * 86400,)):
        d = datetime.date.fromtimestamp(ts).isoformat(); e = days.setdefault(d, dict(dedupe=0, regrab=0, quarantine=0, restore=0, ignore=0, fixtag=0, subsearch=0, whisper=0, verify=0, fixdefaults=0, fixheader=0, plexrefresh=0, purge=0, purge_gb=0.0))
        if mode != "on": continue
        kind = "plexrefresh" if kind == "plex-refresh" else kind
        if kind in e and not str(result or "").startswith("ERROR"): e[kind] += 1
        if kind == "purge":
            m = re.search(r"freed ([\d.]+) GB", result or ""); e["purge_gb"] += float(m.group(1)) if m else 0
    try: sh = json.loads((conn.execute("SELECT v FROM kv WHERE k='scores_history'").fetchone() or ["[]"])[0])
    except Exception: sh = []
    flakes = [dict(ts=datetime.datetime.fromtimestamp(t).isoformat(timespec="minutes"), service=s_, what=w_, error=e_) for t, s_, w_, e_ in conn.execute("SELECT ts,service,what,error FROM flake WHERE ts > ? ORDER BY ts DESC LIMIT 200", (time.time() - 30 * 86400,))]
    per = {}
    for f_ in flakes: per[f_["service"]] = per.get(f_["service"], 0) + 1
    return {"runs": runs[::-1], "days": dict(sorted(days.items())), "tests": tests_status(), "scores_history": sh, "flakes": flakes, "flaky_services": per}
def ui_settings_get():
    items = []
    for name, (kind, default, help_) in SETTABLE.items():
        off_by = ignore_switched_off().get(name) if name in CHECK_SWITCH.values() and name not in OVR else None   # H5
        src = "per-run override" if name in OVR else "an earlier Ignore everywhere" if off_by else "saved in UI" if name in SETTINGS else "container env" if E(name) is not None else "default"
        val = setting(name); envv = E(name)
        if kind == "secret": val = ("••••" + val[-4:]) if val else ""; envv = "(set)" if envv else None
        items.append(dict(name=name, kind=kind, default=default, env=envv, saved=bool(SETTINGS.get(name)) if kind == "secret" else SETTINGS.get(name), value=val, source=src, help=help_))
        if name == "ORPHAN_SKIP":   # #97: the same plain notes Setup shows, under the box where the list is edited
            c_ = db()
            try: sk = orphan_skip_info(c_)
            finally: c_.close()
            items[-1]["notes"] = [f"{f}: {n}" for f, n in sk["notes"].items()] + [f"Left out: {b}" for b in sk["left_out"]]
        if off_by: items[-1]["notes"] = [f'Off because "Ignore everywhere" was pressed on "{CHECK_NAMES.get(off_by, off_by)}" earlier. Turn it on to see these again.']
        if name == "WHISPER_URLS": items[-1]["notes"] = [whisper_info()["say"]]   # #150: which address is in use and where it comes from, under the box
    warn = "REMEDIATE=on will be downgraded to dryrun: REMEDIATE_CONFIRM is not set in the container env" if setting("REMEDIATE") == "on" and REMEDIATE_CONFIRM != "I_UNDERSTAND_FILES_WILL_BE_DELETED" else ""
    return {"items": items, "warning": warn, "run_in_progress": RUN_LOCK.locked()}
def ui_settings_post(conn, body, actor):
    changes = body.get("set") or {}; reset = body.get("reset") or []
    if reset == "all": reset = list(SETTINGS)
    bad = [k for k in list(changes) + list(reset) if k not in SETTABLE]
    if bad: return 400, {"error": f"not settable: {bad}"}
    new = dict(SETTINGS)
    try:
        for k, v in changes.items():
            if SETTABLE[k][0] == "secret" and str(v).startswith("••••"): continue   # the masked value came back untouched
            v = validate_setting(k, v)
            if v == (E(k) if E(k) is not None else SETTABLE[k][1]): new.pop(k, None)   # same as env/default -> no override needed
            else: new[k] = v
    except ValueError as e: return 400, {"error": str(e)}
    for k in reset: new.pop(k, None)
    for k, c in ignore_switched_off().items():   # H5: turning a check on undoes the earlier 'Ignore everywhere' that switched it off
        if (k in changes and str(changes[k]).strip().lower() == "on") or (k in reset and body.get("reset") != "all" and SETTABLE[k][1] == "on"):
            try: drop_bare_ignore(c)
            except OSError as e: return 500, {"error": f"could not take the old line out of ignore.txt: {e}"}
            record_action(conn, "on", "ignore", "ui", c, "every app", f"{c} switched back on by {actor}: the earlier 'Ignore everywhere' line left ignore.txt", "ignore.txt")
    old_skip = list(ORPHAN_SKIP)
    conn.execute("INSERT OR REPLACE INTO kv VALUES('settings',?)", (json.dumps(new),)); conn.commit(); load_settings(conn)
    mask = lambda k, v: ("••••" + str(v)[-4:] if v else v) if SETTABLE[k][0] == "secret" else v   # secrets never leave the database in clear
    diff = {k: mask(k, new.get(k, "(env/default)")) for k in set(changes) | set(reset)}
    record_action(conn, "on", "settings", "ui", "kv", f"{len(diff)} setting(s)", f"changed by {actor}", json.dumps(diff)[:300])
    out = {"ok": True, "saved": {k: mask(k, v) for k, v in new.items()}, "applies": "next run (and immediately for trash retention / Plex / notifications)"}
    if ORPHAN_SKIP != old_skip:   # #97: rows below a newly skipped folder leave the list now, not only after the next audit
        closed, back = skip_changed(conn, old_skip, ORPHAN_SKIP)
        out["orphan_skip"] = dict(orphan_skip_info(conn), closed=closed, back=back,
                                  note=SAY_SKIP_SAVED.format(folders=count_of(len(ORPHAN_SKIP), "folder") if ORPHAN_SKIP else "no folder", closed=count_of(closed, "finding"), back=count_of(back, "finding")))
    refresh_reports(conn); return 200, out
def ui_orphan_skip(conn, body, actor):
    """POST /api/orphan_skip {folder, remove}: put one folder on ORPHAN_SKIP (the 'Skip this folder' button) or take it off again (its Undo).
    Saved through ui_settings_post, so it is checked, stored and shown exactly like a change made on the Settings tab."""
    raw = str(body.get("folder") or "").strip(); remove = bool(body.get("remove"))
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw) or len(split_paths(raw)) > 1: return 400, {"error": SAY_SKIP_ONE_FOLDER}   # QA r4 L8: one folder on one line; the saved list is split at ',/' and must read back the same
    guard_write(f"{'unskip' if remove else 'skip'} folder {raw}")   # a read-only copy changes nothing, this list included
    try: folder = norm_skip(raw)
    except ValueError as e: return 400, {"error": str(e)}
    cur = list(ORPHAN_SKIP)
    if (folder in cur) != remove: return 200, {"ok": True, "changed": False, "folders": cur, "note": (SAY_SKIP_NOT_LISTED if remove else SAY_SKIP_ALREADY).format(folder=folder)}
    code, obj = ui_settings_post(conn, {"set": {"ORPHAN_SKIP": ",".join([x for x in cur if x != folder] if remove else cur + [folder])}}, actor)
    if code != 200: return code, obj
    sk = obj.get("orphan_skip") or orphan_skip_info(conn); n = sk.get("back" if remove else "closed", 0)
    record_action(conn, "on", "skipfolder", "disk", folder, os.path.basename(folder) or folder, f"{'taken off' if remove else 'put on'} the skipped folders by {actor}", f"{n} unknown-file row(s) {'back' if remove else 'closed'}")
    note = (SAY_SKIP_REMOVED if remove else SAY_SKIP_ADDED).format(folder=folder, rows=count_of(n, "finding"))
    return 200, {"ok": True, "changed": True, "folder": folder, "folders": sk.get("folders", []), "closed": sk.get("closed", 0), "back": sk.get("back", 0), "note": note, "warning": (sk.get("notes") or {}).get(folder, "")}
START_TS = time.time()
SANDBOX = E("SANDBOX", "0") == "1"   # U10 playground: fake services, fake files, anyone may click; connections, hooks, passwords and updates stay locked
SANDBOX_NOTE = {"error": "this is the playground: its connections are fixed and it resets on the hour - install Auditarr to point it at your own apps"}
_RATE = {}   # sandbox: per-address write budget
def sandbox_rate_ok(ip, limit=120):
    now = time.time(); hits = [t for t in _RATE.get(ip, []) if now - t < 60]; hits.append(now); _RATE[ip] = hits; return len(hits) <= limit
APP_VERSION = E("APP_VERSION", "dev"); APP_REVISION = E("APP_REVISION", ""); APP_REPO = "chrizantoz/auditarr"
LATEST = {"ts": 0.0, "tag": "", "url": "", "name": "", "error": "", "releases": []}
def latest_release(fetch=True, refresh=False):
    """Newest GitHub releases (cached 6 h; pre-releases count, there may be nothing else yet). fetch=False never touches the network (page loads); UPDATE_CHECK=0 disables the check entirely."""
    if E("UPDATE_CHECK", "1") != "1": return LATEST
    if not fetch or (not refresh and LATEST["ts"] and time.time() - LATEST["ts"] < 6 * 3600): return LATEST
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{APP_REPO}/releases?per_page=6", headers={"User-Agent": "auditarr", "Accept": "application/vnd.github+json"})
        rel = [r for r in json.load(urllib.request.urlopen(req, timeout=8)) if not r.get("draft")]
        rels = [dict(tag=r.get("tag_name") or "", name=r.get("name") or r.get("tag_name") or "", url=r.get("html_url") or "", published=(r.get("published_at") or "")[:10], prerelease=bool(r.get("prerelease")), summary=((r.get("body") or "").strip().splitlines() or [""])[0][:140]) for r in rel]
        top = rels[0] if rels else {}; LATEST.update(ts=time.time(), tag=top.get("tag", ""), url=top.get("url", ""), name=top.get("name", ""), error="", releases=rels)
    except Exception as e: LATEST.update(ts=time.time(), error=str(e)[:120])
    return LATEST
def _vtuple(v):
    n = re.findall(r"\d+", v or ""); return tuple(int(x) for x in n[:3]) if n else None
def about_info(fetch=False, refresh=False, conn=None):
    """Settings → About: what is running, where, for how long, library totals, health messages, links, and whether a newer release exists."""
    import platform, shutil
    lr = latest_release(fetch, refresh); cur, new = _vtuple(APP_VERSION), _vtuple(lr["tag"])
    c_ = conn or db(); stats = {}; lk_ = []; skip_ = dict(scan=ORPHAN_SCAN, folders=list(ORPHAN_SKIP), notes={}, left_out=[])
    try:
        lk_ = log_kinds_view(c_)   # #61: last night's error and warning lines by kind
        skip_ = orphan_skip_info(c_)   # #97: About says how many folders the check for unknown files leaves alone
        ri = last_run_info(c_); stats = dict(files=ri.get("files", 0), open_findings=c_.execute("SELECT count(*) FROM finding WHERE resolved_at IS NULL").fetchone()[0], runs=c_.execute("SELECT count(*) FROM run").fetchone()[0],
                                             actions=c_.execute("SELECT count(*) FROM action").fetchone()[0], last_run=ri.get("finished", ""))
    except Exception: pass
    finally:
        if conn is None: c_.close()
    h = health_info(); msgs = []
    if cur and new and new > cur: msgs.append(dict(level="warn", text=f"A new version is available: {lr['tag']} (you run {APP_VERSION})", link=lr["url"]))
    for d in h.get("degraded") or []: msgs.append(dict(level="error", text=f"{d} could not be reached during the last run", link=""))
    if h.get("status") == "stale": msgs.append(dict(level="warn", text="The last audit is older than expected - the nightly run may not be happening", link=""))
    ts_ = tests_status(); bk_ = ts_.get("backup") or {}   # #44: each line reads the result it talks about (tests.ok is also False when only the public demo failed, and health_info() carries no demo results)
    if not ts_["bots_ok"] or (bk_ and not bk_.get("ok")): msgs.append(dict(level="warn", text="The built-in self-test did not pass last time (History tab)", link=""))
    dm = (ts_.get("demo") or {}).get("demos") or {}
    if dm:
        bad = {k: v for k, v in dm.items() if v.get("failed") or not v.get("total")}
        if bad: msgs.append(dict(level="warn", text="The public demo did not pass last night's check: " + "; ".join(f"{k} {v.get('passed', 0)}/{v.get('total', 0)} ({', '.join(v.get('failed') or [])[:160]})" for k, v in bad.items()) + " - visitors may be seeing a broken page (DNS, tunnel, proxy or the container)."))
        else: msgs.append(dict(level="ok", text="Public demos checked through their public addresses at " + str(ts_["demo"].get("ts", ""))[:16].replace("T", " ") + ": " + ", ".join(f"{k} {v['passed']}/{v['total']}" for k, v in dm.items()) + "."))
    if (h.get("tests") or {}).get("uibot_drift"): msgs.append(dict(level="warn", text=f"The nightly page check used a UI bot from another build ({h['tests']['uibot_drift']}) - pull both images together so the check matches this version", link=""))
    errs = errors_recent()
    if errs: msgs.append(dict(level="warn", text=f"{max(h.get('errors_24h', 0), len(errs))} error(s) in the last 24 hours - see Recent errors below", link=""))
    elif h.get("errors_24h"): msgs.append(dict(level="warn", text=f"{h['errors_24h']} failed action(s) in the last 24 hours - the Actions tab lists them; from this version on the exact cause is kept too", link=""))
    else: msgs.append(dict(level="ok", text="No errors in the last 24 hours", link=""))
    for t in ("ffmpeg", "ffprobe", "mkvpropedit"):
        if not shutil.which(t): msgs.append(dict(level="error", text=f"{t} is missing from the container - checks that need it are skipped", link=""))
    links = dict(forum="https://forums.unraid.net/topic/201247-support-auditarr-nightly-quality-control-for-your-sonarr-radarr-bazarr-plex-library/", demo="https://auditarr-demo.chrizantoz.com", docs=f"https://github.com/{APP_REPO}/blob/main/docs/USER-GUIDE.md", discussions=f"https://github.com/{APP_REPO}/discussions", issues=f"https://github.com/{APP_REPO}/issues",
                 source=f"https://github.com/{APP_REPO}", sponsors="https://github.com/sponsors/chrizantoz", kofi="https://ko-fi.com/chrizantoz")
    return dict(version=APP_VERSION, stats=stats, orphan_skip=skip_, health=msgs, errors=errs, log_kinds=lk_, links=links, whisper=whisper_info(), releases=lr.get("releases", []), revision=(APP_REVISION or "")[:12], dev_build=cur is None, docker=os.path.exists("/.dockerenv"), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                db_mb=round((os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0) / 1e6, 1), config_dir=CONFIG_DIR, media_dir="/data" if os.path.isdir("/data") else "", timezone=E("TZ", "UTC"),
                uptime_s=int(time.time() - START_TS), tools={t: bool(shutil.which(t)) for t in ("ffmpeg", "ffprobe", "mkvpropedit", "mkvmerge")},
                latest=dict(tag=lr["tag"], url=lr["url"], name=lr["name"], checked=datetime.datetime.fromtimestamp(lr["ts"]).isoformat(timespec="minutes") if lr["ts"] else "", error=lr["error"]),
                update_available=bool(cur and new and new > cur), update_hook=bool(E("UPDATE_HOOK_URL")), check_enabled=E("UPDATE_CHECK", "1") == "1", license="GPL-3.0", repo=f"https://github.com/{APP_REPO}")
def ui_update(conn, actor):
    """POST /api/update: ask the host to update this container through a webhook (Watchtower's HTTP API or anything that pulls and recreates). The app cannot replace itself from inside."""
    url = E("UPDATE_HOOK_URL")
    if not url: return 400, {"error": "no update hook configured - update from the host (Unraid Docker tab, docker compose pull, or the deploy script); see the About tab"}
    if READ_ONLY: return 409, {"error": "read-only copy"}
    hdr = {"User-Agent": "auditarr"}; tok = E("UPDATE_HOOK_TOKEN")
    if tok: hdr["Authorization"] = "Bearer " + tok
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=b"{}", method="POST", headers=hdr), timeout=30) as r: code_ = r.status
    except urllib.error.HTTPError as e: code_ = e.code
    except Exception as e: record_action(conn, "on", "update", "ui", "", "Auditarr", f"update requested by {actor}", f"hook failed: {e!r}"[:160]); return 502, {"error": f"the update hook did not answer: {e!r}"[:160]}
    record_action(conn, "on", "update", "ui", "", "Auditarr", f"update requested by {actor}", f"hook answered HTTP {code_}")
    return 200, {"ok": True, "note": "Update requested. The host pulls the new image and restarts Auditarr; this page comes back by itself in a minute or two."}
def run_selftest():
    """Run tests/selftest.py against ourselves (detector sampling + every endpoint, buttons only on rows and a file it makes itself); results land in reports/selftest.json."""
    try:
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests", "selftest.py")], capture_output=True, text=True, timeout=1800,
                       env={**os.environ, "SELFTEST_BASE": f"http://127.0.0.1:{HTTP_PORT}", "CONFIG_DIR": CONFIG_DIR})
        r = tests_status(); log(f"selftest: {r['selftest'].get('passed')}/{r['selftest'].get('total')} passed" + (f" - FAILED: {r['selftest'].get('failed')}" if r['selftest'].get('failed') else ""))
        if r["selftest"].get("failed"): ntfy("media-audit self-test FAILED", "\n".join(f"- {f['name']}: {f['info']}" for f in r["selftest"]["failed"][:8]), "high", "x")
    except Exception as e: log("selftest:", repr(e))
    finally:   # H3: the self-test removes its own test rows straight from the database, and the page shows the reports: rebuild them, so none of it stays there
        try:
            c_ = db(); refresh_reports(c_); c_.close()
        except Exception as e: log("selftest: reports:", repr(e))
def tests_status():
    out = {}
    for name in ("selftest", "uibot"):
        try: out[name] = json.load(open(os.path.join(REPORT_DIR, name + ".json")))
        except Exception: out[name] = {}
    hist = []
    try: hist = [json.loads(l) for l in open(os.path.join(REPORT_DIR, "selftest-history.jsonl")).read().splitlines()[-30:] if l.strip()]
    except Exception: pass
    out["history"] = hist; out["ok"] = out["bots_ok"] = all(not v.get("failed") and v.get("total") for v in (out["selftest"], out["uibot"]) if v) or (not out["selftest"] and not out["uibot"])
    br, pr_ = str((out["uibot"] or {}).get("revision") or ""), str((out["uibot"] or {}).get("page_revision") or APP_REVISION or "")   # Q27: the bot and the page it tested must be the same build
    out["uibot_drift"] = f"bot build {br[:7]} checked page build {pr_[:7]}" if br and pr_ and br[:7] != pr_[:7] else ""
    try: out["demo"] = json.load(open(os.path.join(REPORT_DIR, "demo-canary.json")))   # Q40: the public demos, checked nightly through their public addresses
    except Exception: out["demo"] = {}
    if any(v.get("failed") or not v.get("total") for v in (out["demo"].get("demos") or {}).values()): out["ok"] = False
    try:
        c_ = sqlite3.connect(DB_PATH, timeout=10); r_ = c_.execute("SELECT v FROM kv WHERE k='backup_last'").fetchone(); c_.close(); out["backup"] = json.loads(r_[0]) if r_ else {}
        if out["backup"] and not out["backup"].get("ok"): out["ok"] = False
    except Exception: out["backup"] = {}
    return out
_WL = {"ts": 0, "data": []}; GPU_PROGRESS = {}   # container -> {"line": ..., "ts": ...} posted by remote Whisper hosts (/api/whisper_progress)
def _parse_progress(c, lines):
    ip = next((i for i in range(len(lines) - 1, -1, -1) if re.search(r"\]\s+\d+% \|", lines[i])), None)
    ifin = next((i for i in range(len(lines) - 1, -1, -1) if "WORKER FINISH" in lines[i] or "Model unloaded" in lines[i]), None)
    if ip is not None and (ifin is None or ip > ifin):
        m = re.search(r"\[ (.+?)\s*\]\s+(\d+)% \|\s*(\d+)/(\d+) s \[(\d+:\d+)<(\d+:\d+)[^\]]*\].*?Jobs: (\d+) processing, (\d+) queued", lines[ip])
        if m: return dict(container=c, title=m.group(1).strip(), pct=int(m.group(2)), done_s=int(m.group(3)), total_s=int(m.group(4)), elapsed=m.group(5), eta=m.group(6), processing=int(m.group(7)), queued=int(m.group(8)))
        return dict(container=c, title="transcribing", pct=None)
    m2 = re.search(r"Jobs: (\d+) processing, (\d+) queued", lines[-1] if lines else "")
    if m2 and int(m2.group(2)): return dict(container=c, title="(starting next)", pct=None, processing=int(m2.group(1)), queued=int(m2.group(2)))
    return None
def whisper_live():
    """What the Whisper containers are doing right now, parsed from their last log lines (via the socket proxy). Cached 5 s."""
    if time.time() - _WL["ts"] < 5: return _WL["data"]
    out = []; named = E("WHISPER_CONTAINERS") is not None   # #150: the default names are one server's; where they are not, that is no news
    for c in WHISPER_CONTAINERS if named or resolves(DOCKER_API) else []:
        try:
            raw = urllib.request.urlopen(f"{DOCKER_API}/containers/{c}/logs?stdout=1&stderr=1&tail=60", timeout=4).read()
            txt = re.sub(rb"[\x00-\x02]\x00\x00\x00.{4}", b"", raw, flags=re.S).decode("utf-8", "replace")   # strip docker stream frame headers
            r_ = _parse_progress(c, [l for l in txt.splitlines() if l.strip()])
            if r_: out.append(r_)
        except Exception as e:
            if named or not (isinstance(e, urllib.error.HTTPError) and e.code == 404): out.append(dict(container=c, error=str(e)[:80]))   # a default name this Docker host has no container for: quiet
    for c, rec in list(GPU_PROGRESS.items()):   # remote hosts (the desktop GPU) push their last log lines; stale after 90 s
        if time.time() - rec["ts"] > 90: continue
        r_ = _parse_progress(c, rec["lines"])
        if r_: out.append(r_)
    for r_ in out: r_["engine"] = ENGINE_NAMES.get(r_.get("container"), r_.get("container"))
    gpu_ok = False
    if WHISPER_GPU_URL:
        try: urllib.request.urlopen(f"{WHISPER_GPU_URL.rstrip('/')}/status", timeout=2).read(); gpu_ok = True
        except Exception: gpu_ok = False
    note = ((f"{WHISPER_GPU_NAME} is online - new AI-subtitle jobs go there" if gpu_ok else f"{WHISPER_GPU_NAME} is offline - jobs fall back to {WHISPER_CPU_NAME} (about 5x slower)")
            if WHISPER_GPU_URL else f"AI subtitles are made by {WHISPER_CPU_NAME}")   # names come from the settings: never one person's server
    ws = whisper_info(); ok_ = ws["set_up"] and not ws["down"] or gpu_ok   # #150: no Whisper (or, QA r7 M4, not reachable now): no engine name (so no engine chip in the header), the sentence instead (the jobs list shows it)
    _WL["engine"] = dict(gpu_online=gpu_ok, gpu_configured=bool(WHISPER_GPU_URL), gpu_name=WHISPER_GPU_NAME, cpu_name=WHISPER_CPU_NAME, active=(WHISPER_GPU_NAME if gpu_ok else WHISPER_CPU_NAME) if ok_ else "",
                         note=note if ok_ else ws["say"], set_up=ws["set_up"], down=ws["down"], said_from=ws["said_from"])
    _WL.update(ts=time.time(), data=out); return out
def health_info():
    """ok | running | stale | failed. Stale = last finished run older than STALE_HOURS (fresh containers get STALE_HOURS of grace)."""
    last = None
    try:
        c = sqlite3.connect(DB_PATH, timeout=10); row = c.execute("SELECT max(finished) FROM run").fetchone(); c.close(); last = row[0] if row else None
    except Exception: pass
    age_h = (time.time() - last) / 3600 if last else None
    if RUN_LOCK.locked(): st = "running"
    elif PROGRESS.get("phase") == "failed": st = "failed"
    elif age_h is None: st = "ok" if (time.time() - START_TS) / 3600 < STALE_HOURS else "stale"
    else: st = "stale" if age_h > STALE_HOURS else "ok"
    ts_ = tests_status(); err24 = 0
    try:
        c = sqlite3.connect(DB_PATH, timeout=10); err24 = c.execute("SELECT count(*) FROM action WHERE result LIKE 'ERROR%' AND ts > ?", (time.time() - 86400,)).fetchone()[0]; c.close()
    except Exception: pass
    return dict(status=st, errors_24h=err24 + len([e for e in ERRORS if e["ts"] > time.time() - 86400]), read_only=READ_ONLY, write_attempts=len(WRITE_LEDGER), write_log=[w for _, w in WRITE_LEDGER[-10:]], degraded=degraded(), busy=INFLIGHT["n"] + (1 if RUN_LOCK.locked() else 0), deps={k: dict(ok=v["ok"], error=v["error"]) for k, v in DEPS.items()},
                last_run=datetime.datetime.fromtimestamp(last).isoformat(timespec="seconds") if last else None, age_hours=round(age_h, 1) if age_h is not None else None,
                stale_after_hours=STALE_HOURS, phase=PROGRESS.get("phase"), sub_queue=SUB_Q.qsize(),
                tests=dict(ok=ts_["ok"], uibot_drift=ts_.get("uibot_drift", ""), selftest=f"{ts_['selftest'].get('passed', '?')}/{ts_['selftest'].get('total', '?')} @ {str(ts_['selftest'].get('ts', ''))[:16]}" if ts_["selftest"] else "never", uibot=f"{ts_['uibot'].get('passed', '?')}/{ts_['uibot'].get('total', '?')} @ {str(ts_['uibot'].get('ts', ''))[:16]}" if ts_["uibot"] else "never"))

# ---------- daemon ----------
LIVE_HTML = r"""<!doctype html><meta charset=utf-8><title>media-audit</title>
<style>body{font:14px system-ui;margin:24px;background:#111;color:#ddd}a{color:#9cf}.bar{background:#333;height:18px;border-radius:9px;overflow:hidden;margin:8px 0}.bar div{background:#4a8;height:100%;transition:width .5s}
pre{background:#1a1a1a;padding:10px;border-radius:6px;white-space:pre-wrap}.critical{color:#f66}.high{color:#fa5}.medium{color:#fd6}.low{color:#9c9}.dryrun{color:#9cf}.on{color:#fa5}</style>
<h1>media-audit</h1><p id=st>loading...</p><div class=bar><div id=b style="width:0%"></div></div><p id=det></p>
<h3>New findings this run</h3><pre id=rec></pre><h3>Actions this run</h3><pre id=act></pre>
<p><a href=latest.html>Full report (latest run)</a> - <a href=latest.json>json</a> - <a href=latest.md>markdown</a> - <a href=history/>history</a> - <a href="#" onclick="fetch('/run');this.textContent='run requested';return false">run now</a></p>
<script>
const esc=s=>s.replace(/</g,'&lt;');
async function tick(){try{const r=await fetch('progress.json?'+Date.now());const p=await r.json();
document.getElementById('st').textContent=`phase: ${p.phase}  (started ${p.started||'-'}, updated ${p.updated||'-'})`;
const pct=p.total?Math.round(100*p.done/p.total):(p.phase==='done'?100:0);document.getElementById('b').style.width=pct+'%';
document.getElementById('det').textContent=(p.total?`${p.done} / ${p.total}  (${pct}%) - `:'')+(p.detail||'');
document.getElementById('rec').innerHTML=(p.recent||[]).map(l=>{const m=l.match(/^\[(\w+)\]/);return `<span class="${m?m[1]:''}">${esc(l)}</span>`}).join('\n')||'(none yet)';
document.getElementById('act').innerHTML=(p.actions||[]).map(l=>{const m=l.match(/^\[(\w+)\]/);return `<span class="${m?m[1]:''}">${esc(l)}</span>`}).join('\n')||'(none)';
}catch(e){document.getElementById('st').textContent='no run yet - progress.json missing';}}
tick();setInterval(tick,3000);</script>"""
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k): super().__init__(*a, directory=REPORT_DIR, **k)
    def send_header(self, k, v):
        if k.lower() == "cache-control": self._cc = True
        super().send_header(k, v)
    def end_headers(self):
        # Q36 (2026-11-18): the page itself was served with Last-Modified and no Cache-Control, so after Sign out the browser showed its cached
        # copy of the page (with no data) instead of the sign-in page; it could also keep an old page after an update. Never keep pages or data.
        if not getattr(self, "_cc", False): super().send_header("Cache-Control", "no-store")
        self._cc = False; super().end_headers()
    def _json(self, code, obj):
        body = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def _actor(self):
        """Who makes a change on an open page (no password): the home network, tailnet or docker host by address, or - with TRUST_PROXY_AUTH=1 - a user
        a reverse proxy on a private address has signed in (Remote-User). None = not allowed. (#E: the header used to count from any address.)"""
        ip = self.client_address[0]
        if SANDBOX: return f"visitor:{(self.headers.get('X-Forwarded-For') or ip).split(',')[0].strip()}"   # the playground: anyone may click; its locks and write budget do the guarding
        user = proxy_user(ip, self.headers)
        if home_writer(ip): return user or f"lan:{ip}"
        if user: return f"{user}@{ip}"
        return None
    def _auth(self):
        """(allowed, user, role). Open page when no password is set (LAN model); otherwise a session cookie, the container itself, or (if TRUST_PROXY_AUTH) a proxy header."""
        conf = auth_conf()
        if not conf: return True, None, "admin"
        ip = self.client_address[0]
        u = session_user(conf, self.headers.get("Cookie"))
        if u: return True, u[0], u[1]
        if ip in ("127.0.0.1", "::1"): return True, "local", "admin"
        if direct_local(ip, self.headers) and local_no_login(): return True, "lan", "admin"
        user = proxy_user(ip, self.headers)   # #E: TRUST_PROXY_AUTH=1 and a private address only
        if user: return True, user, "admin"
        return False, None, None
    def _login_page(self, bad=False):
        body = LOGIN_HTML.replace("__ERR__", '<p class="err">Wrong user or password.</p>' if bad else "").encode()
        self.send_response(401 if bad else 200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"): self.path = "/ui.html"
        if p == "/health":
            h = health_info(); return self._json(200 if h["status"] in ("ok", "running") else 503, h)
        if p == "/login": return self._login_page("bad" in self.path)
        ok_, _u, role_ = self._auth()
        if not ok_: return self._json(401, {"error": "sign in first"}) if p.startswith("/api/") or p.endswith((".json", ".md")) else self._login_page()
        if p == "/api/state":
            conn = db()
            try: j_ = ui_state(conn); j_.setdefault("auth", {})["role"] = role_; j_["auth"]["via"] = _u if _u in ("lan", "local") else ""; return self._json(200, j_)
            finally: conn.close()
        if p == "/api/history":
            conn = db()
            try: return self._json(200, ui_history(conn))
            finally: conn.close()
        if p == "/api/settings": return self._json(200, ui_settings_get())
        if p == "/api/changed":
            conn = db()
            try: return self._json(200, ui_changed(conn))
            finally: conn.close()
        if p == "/api/setup":
            c_ = db()
            try: return self._json(200, ui_setup(c_))
            finally: c_.close()
        if p == "/api/hooks":
            c_ = db()
            try: addr_ = hook_address(c_); return self._json(200, {"hooks": hook_status(c_, addr_), "address": addr_})
            finally: c_.close()
        if p == "/api/plan":
            c_ = db()
            try: return self._json(200, plan_tonight(c_))
            finally: c_.close()
        if p == "/api/discover": return self._json(403, SANDBOX_NOTE) if SANDBOX else self._json(200, discover_services())
        if p == "/api/frame":   # one frame from the lower part of the picture, at the moment the painted text was seen (F32)
            m_ = re.search(r"[?&]id=([0-9a-f]{8,20})", self.path); c_ = db()
            try: row = c_.execute("SELECT path, detail FROM finding WHERE id=?", (m_.group(1) if m_ else "",)).fetchone()
            finally: c_.close()
            if not row or not row[0] or not os.path.isfile(row[0]) or os.path.splitext(row[0])[1].lower() not in VIDEO_EXT: return self._json(404, {"error": "no file for that row"})   # QA r4 L10: a folder or another kind of file has no picture to show
            t_ = re.search(r"seen at (\d+)s", row[1] or ""); at = t_.group(1) if t_ else "60"
            jpg = subprocess.run(["ffmpeg", "-v", "error", "-ss", at, "-i", row[0], "-frames:v", "1", "-vf", "crop=iw:ih*0.34:0:ih*0.66,scale=min(960\\,iw):-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "4", "-"], capture_output=True, timeout=60).stdout
            if not jpg: return self._json(500, {"error": "could not read a frame from the file"})
            self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.send_header("Content-Length", str(len(jpg))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(jpg); return
        if p == "/api/errors":
            m_ = re.search(r"[?&]hours=(\d+)", self.path); return self._json(200, dict(errors=errors_recent(hours=int(m_.group(1)) if m_ else 24)))
        if p == "/api/about":
            c_ = db()
            try: return self._json(200, about_info(fetch="refresh=1" in self.path, refresh="refresh=1" in self.path, conn=c_))
            finally: c_.close()
        if p in ("/run", "/api/selftest"):   # #C: these two start something that changes things (a run with its nightly fixes, the self-test's reversible writes): a change's rights, as POST
            if cross_site(self.headers): log(f"refused {p} sent from another website ({self.headers.get('Origin') or self.headers.get('Referer') or self.headers.get('Sec-Fetch-Site')})"); return self._json(403, {"error": SAY_OTHER_SITE})
            if role_ == "viewer": return self._json(403, {"error": "this account can look but not change anything"})
            actor_ = (_u if _u not in (None, "local") else None) or self._actor()
            if not actor_: return self._json(403, {"error": "writes allowed only from the LAN/tailnet or through the Authelia-protected hostname"})
            if p == "/run": return self._run(role_, actor_)
        if p == "/api/selftest":
            threading.Thread(target=run_selftest, daemon=True).start(); return self._json(202, {"ok": True, "note": "self-test started; results in the header chip / History tab in ~1-2 min"})
        if p == "/api/trash": return self._json(200, {"items": trash_list(), "keep": TRASH_KEEP})
        return super().do_GET()
    def _run(self, role="admin", actor=None):
        from urllib.parse import urlparse, parse_qs
        q = {k.upper(): v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        bad = [k for k in q if k not in OVERRIDABLE]
        if q and not ALLOW_RUN_OVERRIDES: return self._json(403, {"error": "overrides disabled"})
        if bad: return self._json(400, {"error": f"not overridable: {bad}", "allowed": sorted(OVERRIDABLE)})
        if q and role != "admin": return self._json(403, {"error": "Only the main account can change the switches for one run."})   # #C
        if RUN_LOCK.locked(): return self._json(409, {"error": "An audit is already running. It finishes by itself; the Live tab shows how far it is."})
        actor = actor or self._actor()
        if q and not actor: return self._json(403, {"error": "not allowed from here"})
        OVR.clear(); OVR.update(q); log("run requested via /run with overrides", q, "by", actor)
        threading.Thread(target=guarded_run, daemon=True).start(); return self._json(202, {"ok": True, "overrides": q})
    def do_POST(self):
        _REQ.press = True
        try: return self._do_POST()
        finally: _REQ.press = False
    def _do_POST(self):
        p = self.path.split("?")[0]
        if p.startswith("/webhook/"):
            from urllib.parse import urlparse, parse_qs
            tok = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]; conn = db()
            try: ok_tok = tok and tok == hook_token(conn)
            finally: conn.close()
            if not ok_tok: return self._json(403, {"error": "bad or missing token - connect the hook from the Setup page"})
            try: body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except Exception: return self._json(400, {"error": "bad json"})
            if not isinstance(body, dict): return self._json(400, {"error": "Send one JSON object, the way Sonarr and Radarr do. This was something else."})   # QA r4 L4
            app = p.split("/")[2] if len(p.split("/")) > 2 else "sonarr"; ev = body.get("eventType") or ""
            if not isinstance(ev, str): return self._json(400, {"error": '"eventType" must be text.'})
            if ev == "Test": return self._json(200, {"ok": True, "hook": HOOK_MARK, "note": "Auditarr hears you"})   # the marker lets the Setup page tell Auditarr from a sign-in page
            if ev not in ("Download", "Upgrade"): return self._json(200, {"ok": True, "ignored": ev})
            ttl = body.get("series") or body.get("movie") or {}; fil = body.get("episodeFile") or body.get("movieFile") or {}
            if not isinstance(ttl, dict) or not isinstance(fil, dict): return self._json(400, {"error": "The series, movie and file parts of the message must each be a JSON object."})   # QA r4 L4: an answer, never a dropped connection
            pid = ttl.get("id"); path = fil.get("path")
            if not pid: return self._json(400, {"error": "no series/movie id in the payload"})
            if isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid < 2 ** 31: return self._json(400, {"error": "The series or movie id in the message must be a whole number."})   # QA r4 L4: checked here, not found out later inside the check
            if path is not None and not isinstance(path, str): return self._json(400, {"error": "The file path in the message must be text."})
            try: new_ = queue_import_check(app, pid, path, ev.lower(), str(ttl.get("title") or ""))   # #140: into the line, never a thread per message
            except Exception as e: note_error("import hook: could not queue the check:", repr(e)); return self._json(503, {"error": "could not queue the check - the nightly run covers this file"})
            return self._json(202, {"ok": True, "joined": not new_, "note": "checking the new file in a few seconds"})
        if cross_site(self.headers):   # #D: a hidden form or script on another website the browser visits, sending a change with this browser's sign-in or address
            log(f"refused {p} sent from another website ({self.headers.get('Origin') or self.headers.get('Referer') or self.headers.get('Sec-Fetch-Site')})"); return self._json(403, {"error": SAY_OTHER_SITE})
        if p not in ("/login", "/api/logout") and not sent_as_json(self.headers): return self._json(415, {"error": SAY_SEND_AS_PAGE})   # #D: the sign-in form is a form; Sign out has no body
        if p == "/login":
            from urllib.parse import parse_qs
            form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")); conf = auth_conf()
            user = (form.get("user") or [""])[0].strip(); pw = (form.get("password") or [""])[0]
            # the role written into the cookie comes from the username only; the password check is just the gate (CodeQL #9)
            role_ = account_role(conf, user)
            if role_ and check_password(conf, user, pw) == role_:
                secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
                self.send_response(303); self.send_header("Set-Cookie", f"auditarr_s={session_cookie(conf, role=role_)}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{secure}"); self.send_header("Location", "/"); self.end_headers(); return
            time.sleep(1.5); log(f"login failed for {user!r} from {self.client_address[0]}"); return self._login_page(bad=True)
        ok_, auth_user, role_ = self._auth()
        if not ok_: return self._json(401, {"error": "sign in first"})
        if role_ == "viewer" and p != "/api/logout": return self._json(403, {"error": "this account can look but not change anything"})
        if p == "/api/logout":
            self.send_response(200); self.send_header("Set-Cookie", "auditarr_s=; Path=/; Max-Age=0"); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b'{"ok": true}'); return
        actor = (auth_user if auth_user not in (None, "local") else None) or self._actor()
        if not actor: return self._json(403, {"error": "writes allowed only from the LAN/tailnet or through the Authelia-protected hostname"})
        if SANDBOX and not sandbox_rate_ok(self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()): return self._json(429, {"error": "slow down - the playground allows 120 changes a minute per visitor"})
        try: body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except Exception: return self._json(400, {"error": "bad json"})
        shape_ = body_shape(p, body)   # QA r4 M1/M2 - a list, a number, or a field of the wrong kind is a plain 400 here, never a Python error further down
        if shape_: return self._json(400, {"error": shape_})
        if p == "/run" or p == "/api/run": return self._run(role_, actor)
        conn = db()
        try:
            INFLIGHT["n"] += 1
            if p == "/api/ignore": code, obj = ui_ignore(conn, body, actor)
            elif p == "/api/act": code, obj = ui_act(conn, body, actor)
            elif p == "/api/tryone": code, obj = ui_try_one(conn, body, actor)
            elif p == "/api/act_bulk":
                ids = body.get("ids") or []; ok = 0; errs = []
                if len(ids) > 500: code, obj = 400, {"error": "max 500 per call"}
                else:
                    rescanned = set()
                    for i in ids:
                        fr = finding_row(conn, i) or {}
                        if body.get("action") == "quarantine" and is_gap(fr): errs.append({"id": i, "error": "refused: inside a folder an arr lists - rescan in the arr, then decide one file at a time"}); continue
                        if body.get("action") == "arrrescan":
                            hit = (re.search(r"\((/.*?)\) but ", fr.get("detail") or "") or [None, fr.get("path")])[1]
                            if hit in rescanned: ok += 1; continue
                            rescanned.add(hit)
                        c, o = ui_act(conn, {"id": i, "action": body.get("action"), "lang": body.get("lang")}, actor)
                        if c == 200 and o.get("already_gone"): gone = locals().get("gone", 0) + 1
                        elif c == 200: ok += 1
                        else: errs.append({"id": i, "error": o.get("error")})
                    code, obj = 200, {"ok": True, "done": ok, "already_gone": locals().get("gone", 0), "failed": errs[:20], "failed_count": len(errs)}
            elif p == "/api/restore": code, obj = ui_restore(conn, body, actor)
            elif p == "/api/purge": code, obj = ui_purge(conn, body, actor)
            elif p == "/api/settings":
                locked = [k for k in list((body.get("set") or {})) + ([] if (body.get("reset") or []) == "all" else list(body.get("reset") or [])) if k in SETTABLE and SETTABLE[k][0] in ("url", "secret")]
                code, obj = (403, SANDBOX_NOTE) if SANDBOX and (locked or body.get("reset") == "all") else ui_settings_post(conn, body, actor)
            elif p == "/api/orphan_skip": code, obj = ui_orphan_skip(conn, body, actor)   # #97: behind the same checks as every change above (same site, JSON, signed in, not a viewer, home network) + read-only refusal inside
            elif p == "/api/whisper": code, obj = ui_whisper(conn, body, actor)
            elif p == "/api/subsync": code, obj = ui_subsync(conn, body, actor)
            elif p == "/api/retry_job": code, obj = retry_job(conn, int(body.get("id") or 0), actor)
            elif p == "/api/recycle_ok": code, obj = ui_recycle_ok(conn, body, actor)   # loss guard: 'Got it' on a 'No recycling bin' line
            elif p == "/api/setpassword" and SANDBOX: code, obj = 403, SANDBOX_NOTE
            elif p == "/api/watch_priority":   # run the watch-priority pass now (tests, curl); the daemon does it every 5 minutes on its own
                s_, w_ = watch_priority_pass(conn); code, obj = 200, {"ok": True, "searches": s_, "ai_subtitles": w_, "note": f"{s_} Bazarr search(es) and {w_} AI-subtitle job(s) queued for what people are watching"}
            elif p == "/api/search_show": code, obj = ui_search_show(conn, body, actor)
            elif p == "/api/hook_setup": code, obj = (403, SANDBOX_NOTE) if SANDBOX else ensure_hook(conn, str(body.get("app") or ""))
            elif p == "/api/update": code, obj = (403, SANDBOX_NOTE) if SANDBOX else ui_update(conn, actor)
            elif p == "/api/local_login":
                on_ = bool(body.get("on"))
                if LOCAL_NO_LOGIN_ENV in ("0", "1"): code, obj = 409, {"error": f"LOCAL_NO_LOGIN={LOCAL_NO_LOGIN_ENV} is set on the container; change it there"}
                else:
                    conn.execute("INSERT OR REPLACE INTO kv VALUES('local_no_login',?)", ("1" if on_ else "0",)); conn.commit()
                    record_action(conn, "on", "settings", "ui", "auth", "local_login", f"set by {actor}", "no sign-in on the home network" if on_ else "sign-in everywhere")
                    code, obj = 200, {"ok": True, "note": "On your own network the page opens without a sign-in; through your domain it still asks." if on_ else "The page asks for a sign-in everywhere, your own network too."}
            elif p == "/api/setpassword":
                conf = auth_conf(conn)
                if conf and not (auth_user and auth_user not in ("local", "lan")) and check_password(conf, str(body.get("current_user") or conf["user"]), str(body.get("current") or "")) != "admin": code, obj = 403, {"error": "Type the main password first: it is needed to add or change the read-only account." if body.get("role") == "viewer" else "Type the current password first: it is needed to change it."}
                else:
                    role_set = "viewer" if body.get("role") == "viewer" else "admin"
                    try:
                        save_account(conn, str(body.get("user") or ("viewer" if role_set == "viewer" else "admin")), str(body.get("password") or ""), role=role_set)
                        record_action(conn, "on", "settings", "ui", "auth", "login", f"{role_set} password set by {actor}", "page requires sign-in" if role_set == "admin" else ("viewer account set" if body.get("password") else "viewer account removed"))
                        code, obj = 200, {"ok": True, "note": "From now on the page asks for a sign-in. You are signed in on this browser after the next page load." if role_set == "admin" else ("Viewer account ready: that login sees everything and can change nothing." if body.get("password") else "Viewer account removed.")}
                    except ValueError as e: code, obj = 400, {"error": str(e)}
            elif p == "/api/test_connection":
                from urllib.parse import urlparse as _up
                known = {_up(u).netloc for u in [conn_value(f"{k}_URL") or "" for k in ("SONARR", "RADARR", "WHISPARR", "BAZARR", "PROWLARR")] + [PLEX_URL or ""] + (whisper_setup()[0] if SANDBOX else []) if u}
                k_ = str(body.get("kind") or ""); key_ = body.get("key") or ""
                asked = split_urls(body.get("url")) if k_ == "whisper" else [str(body.get("url") or "")]   # #150: the Whisper box may hold several addresses, or none (= the one in use)
                if SANDBOX and any(_up(u).netloc not in known for u in asked): code, obj = 403, SANDBOX_NOTE   # the playground tests only its own fake hosts
                else:
                    if k_ != "whisper" and (str(key_).startswith("••••") or not key_): key_ = conn_value(f"{k_.upper()}_APIKEY" if k_ != "plex" else "PLEX_TOKEN") or ((arr_apps().get(k_) or (None, None))[1] if k_ in ARR_KINDS else bazarr_conf()[1] if k_ == "bazarr" else prowlarr_conf()[1] if k_ == "prowlarr" else plex_token())
                    code, obj = 200, test_connection(k_, body.get("url") or "", key_)
            elif p == "/api/archive":
                try: code, obj = ui_archive(conn, body, actor)
                except FileBusy as e: code, obj = 409, {"error": str(e) + ". Files moved before this one stay in the trash; press again to finish."}
            elif p == "/api/whisper_progress":
                GPU_PROGRESS[str(body.get("container") or "remote")[:40]] = {"lines": [str(l)[:400] for l in (body.get("lines") or [])][-10:], "ts": time.time()}; _WL["ts"] = 0; code, obj = 200, {"ok": True}
            else: code, obj = 404, {"error": "unknown endpoint"}
        except ReadOnly: code, obj = 403, {"error": SAY_READ_ONLY}   # #D: was a 500 with the exception text
        except urllib.error.HTTPError as e:
            code, obj = 502, {"error": f"the arr answered HTTP {e.code} for {e.url.split('/api/v3/')[-1][:60]} - the file/episode may have changed since the last audit; run the audit again"}
            try: record_action(conn, "on", "ui-error", "api", p, body.get("id") or body.get("dest") or "", f"{body.get('action') or p} by {actor}", obj["error"])
            except Exception: pass
        except Exception as e:
            if isinstance(e, NO_ANSWER + (http.client.HTTPException,)):   # QA r4 M3: the app is down or restarting - say which one, in a sentence, and leave the log one plain line
                code, obj = 503, {"error": f"{who_did_not_answer(e)} did not answer; try again when it is back"}; log(f"{p}: {obj['error']} ({type(e).__name__})")
            else:
                import traceback; traceback.print_exc(); code, obj = 500, {"error": repr(e)}
        finally: conn.close(); INFLIGHT["n"] = max(0, INFLIGHT["n"] - 1)
        return self._json(code, obj)
    def log_message(self, *a): pass
LAST_RUN = None; RUN_LOCK = threading.Lock(); SCHEDULED_RUN = {"flag": False}
def _gateway_ip():
    """The container's default gateway = the docker host; host-local requests (docker-proxy) arrive from it."""
    try:
        for line in open("/proc/net/route").readlines()[1:]:
            f = line.split()
            if f[1] == "00000000": return ".".join(str(int(f[2][i:i+2], 16)) for i in (6, 4, 2, 0))
    except Exception: pass
    return ""
GATEWAY_IP = _gateway_ip()
def guarded_run():
    global LAST_RUN
    if not RUN_LOCK.acquire(blocking=False): log("run already in progress"); return
    try: run_once(); LAST_RUN = datetime.datetime.now().isoformat(timespec="seconds")
    except Exception as e:
        note_error("run failed:", repr(e)); progress("failed", repr(e))
    finally: RUN_LOCK.release()
def daemon():
    os.makedirs(REPORT_DIR, exist_ok=True); open(os.path.join(REPORT_DIR, "live.html"), "w").write(LIVE_HTML)
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui.html")
    if os.path.exists(src):
        import shutil; shutil.copy(src, os.path.join(REPORT_DIR, "ui.html"))
    lock_sweep()   # markers left from before a restart mean nothing now; cleared before any worker, page press or run can take a fresh one (#I)
    try:
        c0 = db(); load_settings(c0); reconcile_disk_findings(c0); c0.close()
    except Exception as e: log("startup:", repr(e))
    if SETTINGS: log("UI-saved settings:", SETTINGS)
    if E("AUTH_RESET") == "1" and E("AUTH_USER") and E("AUTH_PASSWORD"):
        c1 = db(); save_account(c1, E("AUTH_USER"), E("AUTH_PASSWORD")); c1.close(); log("AUTH_RESET: password replaced from env - remove AUTH_RESET now")
    try:
        c_ = db(); recheck_swept_timing(c_); recheck_open_timing(c_); c_.close()
    except Exception as e: log("timing re-check:", repr(e))
    try: requeue_jobs()
    except Exception as e: log("requeue:", repr(e))
    def _late_repairs():   # 2026-11-13: run after the page is up - the redo asks the arr about every title (25 s), and the update script waits for the page
        try: c_ = db(); redo_wrong_track_subs(c_); c_.close()
        except Exception as e: log("wrong-track redo:", repr(e))
    if E("JOBS", "on") != "off": threading.Thread(target=_late_repairs, daemon=True).start()   # the staging copy never queues real work
    for q_ in (SUB_Q, VERIFY_Q, WHISPER_Q, FOLLOW_Q): threading.Thread(target=sub_worker, args=(q_,), daemon=True).start()
    start_import_workers()
    threading.Thread(target=lambda: ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), Handler).serve_forever(), daemon=True).start()
    try:
        c_ = db(); n_ = backfill_changed(c_); c_.close()
        if n_: log(f"changed-files list: {n_} files filled in from earlier records")
    except Exception as e: log("changed-files backfill:", repr(e))
    log(f"http on :{HTTP_PORT}; daily run at {RUN_AT} ({E('TZ','UTC')}); GET /run to start one now")
    if E("RUN_ON_START", "1") == "1": threading.Thread(target=guarded_run, daemon=True).start()
    def _update_checker():
        while True:
            try: latest_release(True)
            except Exception: pass
            time.sleep(86400)
    threading.Thread(target=_update_checker, daemon=True).start()
    def _watch_loop():   # F31: subtitles first for what people are watching
        time.sleep(90)
        while True:
            try:
                c_ = db()
                try: watch_priority_pass(c_)
                finally: c_.close()
            except Exception as e: note_error("watch priority:", repr(e))
            time.sleep(300)
    threading.Thread(target=_watch_loop, daemon=True).start()
    hh, mm = [int(x) for x in RUN_AT.split(":")]
    while True:
        now = datetime.datetime.now(); nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now: nxt += datetime.timedelta(days=1)
        time.sleep((nxt - now).total_seconds()); SCHEDULED_RUN["flag"] = True; guarded_run()

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--daemon", action="store_true"); a = ap.parse_args()
    daemon() if a.daemon else run_once()
