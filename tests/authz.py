"""Authorization rules (Q19), tested directly on the request handler's decision functions with fake requests.
Open mode (no password): writes only from private networks or through a proxy that sets Remote-User.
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
check("open mode: public address with a proxy Remote-User header can write", actor(Fake("8.8.8.8", {"Remote-User": "alice"})) == "alice@8.8.8.8")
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

audit.guarded_run, audit.run_selftest = real_run, real_selftest; srv.shutdown()
conn.close(); bad_n = results.count(False); print(f"\n{len(results) - bad_n} passed, {bad_n} failed"); sys.exit(1 if bad_n else 0)
