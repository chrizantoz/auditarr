"""Authorization rules (Q19), tested directly on the request handler's decision functions with fake requests.
Open mode (no password): writes only from the home network, tailnet or docker host, or (only with TRUST_PROXY_AUTH=1) through a proxy on a private address that sets Remote-User.
Sign-in mode: a valid session cookie, the container itself, or (only with TRUST_PROXY_AUTH=1) the proxy header.
Run: python tests/authz.py   Exit 1 on failure."""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["CONFIG_DIR"] = tempfile.mkdtemp(prefix="auditarr-authz-"); os.environ["REPORT_DIR"] = os.environ["CONFIG_DIR"]; os.environ["TRUST_PROXY_AUTH"] = "0"
sys.path.insert(0, ROOT)
import audit  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:160]}]"))

class Fake:
    """Just enough of a BaseHTTPRequestHandler for _actor() and _auth(): a client address and headers."""
    def __init__(self, ip, headers=None): self.client_address = (ip, 12345); self.headers = {k: v for k, v in (headers or {}).items()}
actor = audit.Handler._actor; auth = audit.Handler._auth

# ---- open mode (no password set)
audit.AUTH["loaded"] = True; audit.AUTH["conf"] = None
check("open mode: public address without proxy header cannot write", actor(Fake("8.8.8.8")) is None)
# E (2026-12-16 review): this line used to pin that a public address with a typed-in Remote-User header could write - anyone can send that header
check("open mode: public address with a Remote-User header cannot write (anyone can type that header)", actor(Fake("8.8.8.8", {"Remote-User": "alice"})) is None)
check("open mode: ...not even with TRUST_PROXY_AUTH=1: a reverse proxy sits on a private address", (setattr(audit, "TRUST_PROXY_AUTH", True), actor(Fake("8.8.8.8", {"X-Remote-User": "alice"})))[1] is None); audit.TRUST_PROXY_AUTH = False
check("open mode: a proxy container's address with Remote-User cannot write unless TRUST_PROXY_AUTH=1", actor(Fake("172.25.0.9", {"Remote-User": "alice"})) is None)
audit.TRUST_PROXY_AUTH = True
check("open mode: TRUST_PROXY_AUTH=1 keeps the old way for a proxy on a private address (Authelia behind NPM)", actor(Fake("172.25.0.9", {"Remote-User": "alice"})) == "alice@172.25.0.9"
      and actor(Fake("fd00::9", {"Remote-User": "bob"})) == "bob@fd00::9" and actor(Fake("192.168.1.10", {"Remote-User": "carol"})) == "carol")
audit.TRUST_PROXY_AUTH = False
check("open mode: without TRUST_PROXY_AUTH a LAN writer is named by address, not by a header it typed", actor(Fake("192.168.1.20", {"Remote-User": "admin"})) == "lan:192.168.1.20")
for ip_, want in (("100.0.0.1", None), ("100.63.255.255", None), ("100.64.0.9", "lan:"), ("100.127.255.254", "lan:"), ("100.128.0.1", None), ("100.200.1.2", None),
                  ("10.1.2.3", "lan:"), ("192.168.0.1", "lan:"), ("192.169.0.1", None), ("127.0.0.5", "lan:"), ("::1", "lan:"), ("::ffff:192.168.1.5", "lan:"), ("::ffff:8.8.8.8", None),
                  ("2001:db8::1", None), ("fe80::1%eth0", None), ("10.evil.example", None), ("", None)):
    got_ = actor(Fake(ip_)); check(f"open mode: {ip_ or 'no address'} {'can' if want else 'cannot'} write (exact ranges, the tailnet is 100.64.0.0/10)", (got_ or "").startswith(want) if want else got_ is None, got_)
check("open mode: LAN address can write", (actor(Fake("192.168.1.20")) or "").startswith("lan:"))
check("open mode: tailnet address can write", (actor(Fake("100.64.0.9")) or "").startswith("lan:"))
check("open mode: docker bridge address (not the gateway) cannot write", actor(Fake("172.25.0.7")) is None)
check("open mode: page is readable by anyone (no auth gate)", auth(Fake("8.8.8.8")) == (True, None, "admin"))

# ---- sign-in mode
conn = audit.db(); conf = audit.save_account(conn, "owner", "correct horse battery", persist=True); cookie = "auditarr_s=" + audit.session_cookie(conf)
check("sign-in: public address without cookie is refused", auth(Fake("8.8.8.8")) == (False, None, None))
check("sign-in: LAN address without cookie is refused too", auth(Fake("192.168.1.20")) == (False, None, None))
check("sign-in: valid cookie is accepted and names the user", auth(Fake("8.8.8.8", {"Cookie": cookie})) == (True, "owner", "admin"))
bad = cookie[:-4] + ("0000" if not cookie.endswith("0000") else "1111"); check("sign-in: tampered cookie is refused", auth(Fake("8.8.8.8", {"Cookie": bad})) == (False, None, None))
check("sign-in: container itself (self-test, hooks) is allowed", auth(Fake("127.0.0.1")) == (True, "local", "admin"))
check("sign-in: proxy header is ignored unless TRUST_PROXY_AUTH=1", auth(Fake("10.0.0.5", {"Remote-User": "alice"})) == (False, None, None))
audit.TRUST_PROXY_AUTH = True
check("sign-in: with TRUST_PROXY_AUTH=1 the proxy header counts", auth(Fake("10.0.0.5", {"Remote-User": "alice"})) == (True, "alice", "admin"))
check("sign-in: ...from a proxy container's address too", auth(Fake("172.25.0.9", {"Remote-User": "alice"})) == (True, "alice", "admin"))
check("sign-in: ...but never from a public address (E)", auth(Fake("8.8.8.8", {"Remote-User": "alice"})) == (False, None, None) and auth(Fake("100.1.2.3", {"Remote-User": "alice"})) == (False, None, None))
check("sign-in: an empty header is no sign-in", auth(Fake("10.0.0.5", {"Remote-User": "  "})) == (False, None, None))
audit.TRUST_PROXY_AUTH = False
check("passwords are not stored in clear", "correct horse battery" not in open(os.path.join(os.environ["CONFIG_DIR"], "state.db"), "rb").read().decode("latin1"))
check("wrong password is rejected, right one accepted", not audit.check_password(conf, "owner", "nope") and audit.check_password(conf, "owner", "correct horse battery"))
try: audit.save_account(conn, "x", "short", persist=False); check("short passwords are refused", False)
except ValueError: check("short passwords are refused", True)
expired = audit.session_cookie(conf, days=-1); check("expired cookie is refused", auth(Fake("8.8.8.8", {"Cookie": "auditarr_s=" + expired})) == (False, None, None))
# ---- viewer role (F9): a second, read-only login
conf = audit.save_account(conn, "kid", "lookdonttouch", role="viewer"); vcookie = "auditarr_s=" + audit.session_cookie(conf, role="viewer")
check("viewer: valid viewer cookie is accepted with role viewer", auth(Fake("8.8.8.8", {"Cookie": vcookie})) == (True, "kid", "viewer"))
check("viewer: password check tells the roles apart", audit.check_password(conf, "kid", "lookdonttouch") == "viewer" and audit.check_password(conf, "owner", "correct horse battery") == "admin" and not audit.check_password(conf, "kid", "correct horse battery"))
forged = vcookie.replace("|viewer|", "|admin|"); check("viewer: cookie with the role flipped to admin is refused", auth(Fake("8.8.8.8", {"Cookie": forged})) == (False, None, None))
check("viewer: a viewer cookie is honoured even from the container's own address", auth(Fake("127.0.0.1", {"Cookie": vcookie})) == (True, "kid", "viewer"))
check("viewer: main password still valid after adding a viewer", audit.check_password(conf, "owner", "correct horse battery") == "admin")
conf2 = audit.save_account(conn, "owner", "new horse battery 2"); check("changing the main password keeps the viewer account", conf2.get("viewer", {}).get("user") == "kid")
conf3 = audit.save_account(conn, "kid", "", role="viewer"); check("viewer: empty password removes the account", "viewer" not in conf3 and auth(Fake("8.8.8.8", {"Cookie": vcookie})) == (False, None, None))
try: audit.save_account(conn, "kid", "short", role="viewer"); check("viewer: short passwords are refused", False)
except ValueError: check("viewer: short passwords are refused", True)
try: audit.save_account(conn, "owner", "lookdonttouch", role="viewer"); check("viewer: cannot reuse the main account's name", False)
except ValueError: check("viewer: cannot reuse the main account's name", True)
conf4 = audit.save_account(conn, "kid", "lookdonttouch", role="viewer")
try: audit.save_account(conn, "kid", "new horse battery 3"); check("main account cannot take the viewer's name", False)
except ValueError: check("main account cannot take the viewer's name", True)
check("account_role decides by name alone", audit.account_role(conf4, "owner") == "admin" and audit.account_role(conf4, "kid") == "viewer" and audit.account_role(conf4, "nobody") is None)
# ---- no sign-in on the home network (LOCAL_NO_LOGIN / the Setup checkbox): only a direct, private, header-free request skips it
audit.save_account(conn, "kid", "", role="viewer"); conf = audit.auth_conf(conn)
check("home network: off by default, the LAN still signs in", auth(Fake("192.168.1.20")) == (False, None, None))
conn.execute("INSERT OR REPLACE INTO kv VALUES('local_no_login','1')"); conn.commit()
check("home network on: a direct LAN browser gets in as admin", auth(Fake("192.168.1.20")) == (True, "lan", "admin"))
check("home network on: a tailnet address gets in", auth(Fake("100.101.5.7")) == (True, "lan", "admin"))
check("home network on: an IPv6 ULA address gets in", auth(Fake("fd00::12")) == (True, "lan", "admin"))
check("home network on: a public address still signs in", auth(Fake("8.8.8.8")) == (False, None, None))
for h in ("X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP", "Forwarded", "X-Forwarded-Host", "Tailscale-Funnel-Request"):
    check(f"home network on: through a proxy ({h}) from a private address still signs in", auth(Fake("172.25.0.9", {h: "203.0.113.4"})) == (False, None, None))
check("home network on: the reverse proxy's own LAN address with forwarding headers still signs in", auth(Fake("192.168.1.10", {"X-Forwarded-For": "203.0.113.4", "X-Forwarded-Proto": "https"})) == (False, None, None))
check("home network on: a viewer cookie on the LAN stays a viewer", auth(Fake("192.168.1.20", {"Cookie": "auditarr_s=" + audit.session_cookie(audit.save_account(conn, "kid", "lookdonttouch", role="viewer"), role="viewer")})) == (True, "kid", "viewer"))
audit.LOCAL_NO_LOGIN_ENV = "0"; check("LOCAL_NO_LOGIN=0 on the container beats the checkbox", auth(Fake("192.168.1.20")) == (False, None, None))
conn.execute("INSERT OR REPLACE INTO kv VALUES('local_no_login','0')"); conn.commit()
audit.LOCAL_NO_LOGIN_ENV = "1"; check("LOCAL_NO_LOGIN=1 on the container turns it on", auth(Fake("192.168.1.20")) == (True, "lan", "admin"))
audit.LOCAL_NO_LOGIN_ENV = ""
check("direct_local: a garbage address is not local", not audit.direct_local("not-an-ip", {}))
# Q36 (2026-11-18): after Sign out the browser showed its cached copy of the page instead of the sign-in page - nothing the server sends may be kept
import io
class Wire(audit.Handler):
    def __init__(self): self.wfile = io.BytesIO(); self.request_version = "HTTP/1.1"; self.requestline = "GET / HTTP/1.1"; self.command = "GET"; self.client_address = ("127.0.0.1", 1); self._headers_buffer = []
    def log_message(self, *a): pass
w_ = Wire(); w_.send_response(200); w_.send_header("Content-Type", "text/html"); w_.end_headers(); raw_ = w_.wfile.getvalue().decode()
check("every answer without its own cache rule says no-store (a signed-out browser cannot show a kept page)", "Cache-Control: no-store" in raw_, raw_)
w_ = Wire(); w_.send_response(200); w_.send_header("Cache-Control", "max-age=60"); w_.end_headers(); raw_ = w_.wfile.getvalue().decode()
check("an answer with its own cache rule keeps it, once", raw_.count("Cache-Control") == 1, raw_)
w_ = Wire(); w_._login_page(); raw_ = w_.wfile.getvalue().decode(); check("the sign-in page is never kept either", raw_.count("Cache-Control: no-store") == 1, raw_[:300])

# ---- the real request handler over a socket (2026-12-16 review). AsIP lets each request look as if it came from a chosen address.
import http.client, json, threading
from http.server import ThreadingHTTPServer
class AsIP(ThreadingHTTPServer):
    ip = "127.0.0.1"
    def finish_request(self, request, client_address): self.RequestHandlerClass(request, (self.ip, 1), self)
srv = AsIP(("127.0.0.1", 0), audit.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
started = []; real_run, real_selftest = audit.guarded_run, audit.run_selftest
audit.guarded_run = lambda: started.append(dict(audit.OVR)); audit.run_selftest = lambda: started.append("selftest")
def call(method, path, body=None, headers=None, ip="127.0.0.1"):
    """-> (status, json answer, what was started). Waits a moment for a started run/self-test thread to report."""
    srv.ip = ip; n0 = len(started); c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=30); c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse(); raw = r.read(); c.close()
    for _ in range(40):
        if len(started) > n0 or r.status != 202: break
        time.sleep(0.05)
    try: j = json.loads(raw or b"{}")
    except ValueError: j = {}
    audit.OVR.clear(); return r.status, j, started[n0:]
import time
JSON = {"Content-Type": "application/json"}
conf = audit.save_account(conn, "kid", "lookdonttouch", role="viewer"); admin_c = "auditarr_s=" + audit.session_cookie(conf); viewer_c = "auditarr_s=" + audit.session_cookie(conf, role="viewer")
# C: a read-only account could start a run - with changed switches (DEDUPE=on) - through GET /run, which skipped the checks POST /api/run has
st_, j_, go_ = call("GET", "/run?DEDUPE=on&DEDUPE_MIN_RUNS=1", headers={"Cookie": viewer_c})
check("C: a read-only account cannot start a run with changed switches through the address bar", st_ == 403 and not go_ and "look but not change" in j_.get("error", ""), (st_, j_, go_))
st_, j_, go_ = call("GET", "/run", headers={"Cookie": viewer_c}); check("C: ...nor a plain run", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("GET", "/api/selftest", headers={"Cookie": viewer_c}); check("C: ...nor the self-test, which writes and undoes a few things", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("POST", "/api/run?DEDUPE=on", "{}", {**JSON, "Cookie": viewer_c}); check("C: ...nor through POST with switches in the address", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("GET", "/run?DEDUPE=on", headers={"Cookie": admin_c}, ip="8.8.8.8")
check("C: the signed-in main account may start a run with changed switches, from anywhere", st_ == 202 and go_ == [{"DEDUPE": "on"}], (st_, j_, go_))
st_, j_, go_ = call("GET", "/api/selftest", headers={"Cookie": admin_c}, ip="8.8.8.8"); check("C: ...and the self-test", st_ == 202 and go_ == ["selftest"], (st_, j_, go_))
st_, j_, go_ = call("GET", "/run"); check("C: the container itself still starts a run (the stack test, the live page's link)", st_ == 202 and go_ == [{}], (st_, j_, go_))
audit.AUTH["conf"] = None   # open mode: no password
st_, j_, go_ = call("GET", "/run", ip="8.8.8.8"); check("C: open page: a public address cannot start a run (POST /api/run never could)", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("GET", "/api/selftest", ip="8.8.8.8"); check("C: open page: ...nor the self-test", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("GET", "/run?DEDUPE=dryrun", ip="192.168.1.20"); check("C: open page: the home network still may, switches included", st_ == 202 and go_ == [{"DEDUPE": "dryrun"}], (st_, j_, go_))
audit.AUTH["conf"] = conf

# D: no protection against another website: on a read-only copy with no password, a text/plain POST to /api/purge sent by a page on
# evil.example (Origin: http://evil.example) answered 200 and deleted a file from the trash; the purge never asked guard_write.
TR = os.path.join(os.environ["CONFIG_DIR"], "trash"); real_trash = audit.TRASH_DIR; audit.TRASH_DIR = TR
def trashed(name="Old.Movie.2019.mkv"):
    d_ = os.path.join(TR, "dedupe", "2026-01-01", "media", "movies"); os.makedirs(d_, exist_ok=True); f_ = os.path.join(d_, name)
    open(f_, "w").write("x"); return f_
audit.AUTH["conf"] = None; audit.READ_ONLY = True; audit.WRITE_LEDGER.clear(); t1 = trashed()
EVIL = {"Origin": "http://evil.example"}; host_ = f"127.0.0.1:{srv.server_address[1]}"
st_, j_, _ = call("POST", "/api/purge", '{"kind": "all"}', {"Content-Type": "text/plain", **EVIL})
check("D: the reviewer's request (text/plain from another website, read-only, no password) is refused and deletes nothing", st_ == 403 and os.path.exists(t1) and j_.get("error") == audit.SAY_OTHER_SITE, (st_, j_))
st_, j_, _ = call("POST", "/api/purge", '{"kind": "all"}', {"Content-Type": "text/plain"})
check("D: a change not sent the way the page sends it (text/plain) is refused", st_ == 415 and os.path.exists(t1) and j_.get("error") == audit.SAY_SEND_AS_PAGE, (st_, j_))
st_, j_, _ = call("POST", "/api/purge", '{"kind": "all"}', {"Content-Type": "application/x-www-form-urlencoded"})
check("D: ...and so is a plain form", st_ == 415 and os.path.exists(t1), (st_, j_))
st_, j_, _ = call("POST", "/api/purge", '{"kind": "all"}', JSON)
check("D: read-only: even the page's own Delete all now deletes nothing, says so plainly, and counts the attempt", st_ == 403 and os.path.exists(t1) and j_.get("error") == audit.SAY_READ_ONLY
      and any("purge trash" in w for _, w in audit.WRITE_LEDGER), (st_, j_, audit.WRITE_LEDGER))
audit.WRITE_LEDGER.clear(); real_keep = dict(audit.TRASH_KEEP); audit.TRASH_KEEP.update({k: 0 for k in audit.TRASH_KEEP})
check("D: read-only: the nightly purge deletes nothing either, and counts the attempt", audit.purge_trash(conn) == 0 and os.path.exists(t1) and len(audit.WRITE_LEDGER) == 1, audit.WRITE_LEDGER)
audit.READ_ONLY = False; audit.TRASH_KEEP.clear(); audit.TRASH_KEEP.update(real_keep)
for name_, hdr_ in (("a website (Origin)", EVIL), ("a website (only a Referer)", {"Referer": "http://evil.example/page.html"}), ("a browser that says cross-site", {"Sec-Fetch-Site": "cross-site", "Origin": f"http://{host_}"}),
                    ("a sandboxed frame or a file (Origin: null)", {"Origin": "null"}), ("the same machine on another port", {"Origin": "http://127.0.0.1:1"}),
                    ("another page of the same domain that hides where it came from", {"Sec-Fetch-Site": "same-site"})):
    st_, j_, _ = call("POST", "/api/purge", '{"kind": "all"}', {**JSON, **hdr_})
    check(f"D: a change sent by {name_} is refused, even as JSON", st_ == 403 and os.path.exists(t1) and j_.get("error") == audit.SAY_OTHER_SITE, (st_, j_))
os.environ["PUBLIC_URL"] = "https://audit.example.org"
for name_, hdr_ in (("the page itself (the browser says same-origin)", {"Sec-Fetch-Site": "same-origin", "Origin": f"http://{host_}"}), ("the page, older browser (Origin is this address)", {"Origin": f"http://{host_}"}),
                    ("the page, older browser (only a Referer)", {"Referer": f"http://{host_}/"}), ("the page behind a proxy that passes the host on", {"Origin": "https://audit.example.net", "X-Forwarded-Host": "audit.example.net"}),
                    ("the page behind a proxy that rewrites the host (PUBLIC_URL)", {"Origin": "https://audit.example.org"}), ("a script or curl (no browser headers)", {})):
    t_ = trashed(); st_, j_, _ = call("POST", "/api/purge", '{"kind": "dedupe"}', {**JSON, **hdr_})
    check(f"D: {name_} still empties the trash", st_ == 200 and j_.get("deleted") and not os.path.exists(t_), (st_, j_))
os.environ.pop("PUBLIC_URL")
st_, j_, _ = call("POST", "/api/logout", None, {}); check("D: Sign out still works with no body", st_ == 200, (st_, j_))
st_, j_, _ = call("POST", "/login", "user=a&password=b", {"Content-Type": "application/x-www-form-urlencoded", **EVIL}); check("D: another website cannot sign this browser in to an account of its choosing", st_ == 403, st_)
st_, j_, _ = call("POST", "/webhook/sonarr?token=wrong", "{}", {}); check("D: the arrs' import hook is judged by its token, as before", st_ == 403 and "token" in j_.get("error", ""), (st_, j_))
st_, j_, go_ = call("GET", "/run?DEDUPE=on", headers={"Sec-Fetch-Site": "cross-site"}); check("D: another website cannot start a run (an image or link pointing at /run)", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("GET", "/api/selftest", headers={"Referer": "http://evil.example/"}); check("D: ...nor the self-test", st_ == 403 and not go_, (st_, j_, go_))
st_, j_, go_ = call("GET", "/run", headers={"Sec-Fetch-Site": "none"}); check("D: /run typed into the address bar still starts a run", st_ == 202 and go_ == [{}], (st_, j_, go_))
audit.TRASH_DIR = real_trash; audit.AUTH["conf"] = conf

# E (#97): 'Skip this folder' changes a setting (ORPHAN_SKIP), so POST /api/orphan_skip stands behind every check a Settings change does
SK = '{"folder": "/data/media/tv/Anime"}'; skip_now = lambda: list(audit.ORPHAN_SKIP); audit.load_settings(conn)
st_, j_, _ = call("POST", "/api/orphan_skip", SK, JSON, ip="8.8.8.8"); check("E: skip a folder: not signed in -> refused", st_ == 401 and skip_now() == [], (st_, j_))
st_, j_, _ = call("POST", "/api/orphan_skip", SK, {**JSON, "Cookie": viewer_c})
check("E: skip a folder: a look-only account is refused and the list stays as it was", st_ == 403 and "look but not change" in j_.get("error", "") and skip_now() == [], (st_, j_, skip_now()))
st_, j_, _ = call("POST", "/api/orphan_skip", SK, {**JSON, "Cookie": admin_c, **EVIL})
check("E: skip a folder: sent by another website -> refused, even signed in", st_ == 403 and j_.get("error") == audit.SAY_OTHER_SITE and skip_now() == [], (st_, j_))
st_, j_, _ = call("POST", "/api/orphan_skip", SK, {"Content-Type": "text/plain", "Cookie": admin_c})
check("E: skip a folder: not sent as JSON the way the page sends it -> refused", st_ == 415 and j_.get("error") == audit.SAY_SEND_AS_PAGE and skip_now() == [], (st_, j_))
audit.READ_ONLY = True; audit.WRITE_LEDGER.clear(); st_, j_, _ = call("POST", "/api/orphan_skip", SK, {**JSON, "Cookie": admin_c})
check("E: skip a folder: a read-only copy changes nothing, says so plainly, and counts the attempt", st_ == 403 and j_.get("error") == audit.SAY_READ_ONLY and skip_now() == []
      and audit.setting("ORPHAN_SKIP") == "" and any("skip folder /data/media/tv/Anime" in w for _, w in audit.WRITE_LEDGER), (st_, j_, audit.WRITE_LEDGER))
st_, j_, _ = call("POST", "/api/orphan_skip", '{"folder": "/data/media/tv/Anime", "remove": true}', {**JSON, "Cookie": admin_c})
check("E: ...and nor does taking a folder off the list", st_ == 403 and j_.get("error") == audit.SAY_READ_ONLY, (st_, j_)); audit.READ_ONLY = False
audit.AUTH["conf"] = None; st_, j_, _ = call("POST", "/api/orphan_skip", SK, JSON, ip="8.8.8.8")
check("E: open page: a public address cannot skip a folder", st_ == 403 and skip_now() == [], (st_, j_)); audit.AUTH["conf"] = conf
st_, j_, _ = call("POST", "/api/orphan_skip", SK, {**JSON, "Cookie": admin_c})
check("E: the signed-in main account skips the folder; it is saved like any setting", st_ == 200 and j_.get("changed") and skip_now() == ["/data/media/tv/Anime"] and audit.SETTINGS.get("ORPHAN_SKIP") == "/data/media/tv/Anime", (st_, j_))
st_, j_, _ = call("POST", "/api/orphan_skip", '{"folder": "/data/media/tv/Anime", "remove": true}', {**JSON, "Cookie": viewer_c})
check("E: a look-only account cannot take it off again either", st_ == 403 and skip_now() == ["/data/media/tv/Anime"], (st_, j_))
st_, j_, _ = call("POST", "/api/orphan_skip", '{"folder": "/data/media/tv/Anime/", "remove": true}', {**JSON, "Cookie": admin_c})
check("E: Undo by the main account takes it off (a trailing slash is the same folder)", st_ == 200 and j_.get("changed") and skip_now() == [], (st_, j_))
audit.ui_settings_post(conn, {"reset": ["ORPHAN_SKIP"]}, "test")

audit.guarded_run, audit.run_selftest = real_run, real_selftest; srv.shutdown()
conn.close(); bad_n = results.count(False); print(f"\n{len(results) - bad_n} passed, {bad_n} failed"); sys.exit(1 if bad_n else 0)
