"""Closed-beta gateway: session login in front of the built app (127.0.0.1:5173). Standard library only.

Without a session only the static welcome page (PUBLIC) is served; it shows the Viet Equity sign-in form, which posts to
/auth/login. A correct username + password gives an HttpOnly session cookie (in memory here, so a restart signs everyone out).
Everything else (pages, /api) needs that session; the app upstream is reached only with GET / HEAD.

Testers are listed in logs/beta_users.json (git-ignored) with scrypt hashes, never plaintext:
    python scripts/beta_gateway.py add-user anh       (random password written to logs/beta_password_anh.txt, not printed)
    python scripts/beta_gateway.py remove-user anh    |   python scripts/beta_gateway.py list-users
    python scripts/beta_gateway.py                    (listens on 127.0.0.1:5174; point the tunnel here, never at 5173)
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = os.environ.get("BETA_UPSTREAM", "http://127.0.0.1:5173")
PORT = int(os.environ.get("BETA_GATEWAY_PORT", "5174"))
USERS_FILE = Path(os.environ.get("BETA_USERS_FILE", ROOT / "logs" / "beta_users.json"))
UPSTREAM_HOST = urllib.parse.urlsplit(UPSTREAM).netloc
INDEX_HTML = ROOT / "frontend" / "dist" / "index.html"
DIST = INDEX_HTML.parent
# Peers whose CF-Connecting-IP / X-Forwarded-Proto are believed: cloudflared runs on this PC and connects from loopback.
TRUSTED_PROXIES = {p.strip() for p in os.environ.get("BETA_TRUSTED_PROXIES", "127.0.0.1,::1").split(",") if p.strip()}

# The ONLY paths answered without a session: the static welcome page and its files, read from the build on disk and never
# forwarded upstream, so nothing public can reach the API or a database.
PUBLIC = {"/welcome": ("welcome/index.html", "text/html; charset=utf-8"),
          "/welcome/": ("welcome/index.html", "text/html; charset=utf-8"),
          "/welcome/welcome.css": ("welcome/welcome.css", "text/css; charset=utf-8"),
          "/welcome/welcome.js": ("welcome/welcome.js", "text/javascript; charset=utf-8"),
          "/welcome/vn-points.js": ("welcome/vn-points.js", "text/javascript; charset=utf-8"),
          "/fonts/InterVariable.woff2": ("fonts/InterVariable.woff2", "font/woff2")}

COOKIE = "ve_session"
SESSION_IDLE, SESSION_MAX = 8 * 3600, 24 * 3600          # signed out after 8 h without activity, 24 h at most
SESSIONS: dict = {}                                       # sha256(token) -> {"user", "created", "seen"}; shortcut: in memory
# Brute force. A wrong password locks only THAT account (5 in 15 min), so one tester cannot lock the group sharing a network;
# an address is limited much later (20), and all logins together at 100 (existing sessions keep working).
WINDOW = 15 * 60
USER_MAX, IP_MAX, GLOBAL_MAX = 5, 20, 100
FAILS: dict = {}                                          # ("user", name) / ("ip", addr) / ("all",) -> (count, first)
LOCK = threading.Lock()                                   # ThreadingHTTPServer: one thread per request
MAX_BODY = 4096
# The only data POSTs forwarded: stateless valuation calculations (nothing is stored upstream). Signed-in, same-origin, JSON.
STATELESS_POST = frozenset({"/api/v1/valuation/compute", "/api/v1/valuation/export.xlsx"})
MAX_VALUATION_BODY = 32768
NAME = re.compile(r"[a-z0-9._@-]{1,64}")
NEXT = re.compile(r"/(?!/)[A-Za-z0-9/_\-.~%?=&+]*")         # an internal path only: no "//host", scheme or backslash
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}


def security_headers(index_html: Path = INDEX_HTML) -> dict:
    """Sent on EVERY response. The app's inline theme script is allowed by its hash, read from the built index.html at start.
    Same-origin only: no third-party origin, no frames."""
    hashes = ""
    if index_html.exists():
        scripts = re.findall(r"<script>(.*?)</script>", index_html.read_text(encoding="utf-8"), re.S)
        hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'" for s in scripts)
    csp = ("default-src 'self'; script-src 'self' " + hashes + "; style-src 'self'; font-src 'self'; img-src 'self' data:; "
           "connect-src 'self'; frame-src 'none'; object-src 'none'; base-uri 'self'; form-action 'self'; "
           "frame-ancestors 'none'")
    return {"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
            "Cross-Origin-Opener-Policy": "same-origin"}


SECURITY_HEADERS = security_headers()
HSTS = "max-age=31536000"
HIDDEN_UPSTREAM_HEADERS = ({"transfer-encoding", "connection", "content-length", "server", "strict-transport-security",
                            "set-cookie", "cache-control"} | {h.lower() for h in SECURITY_HEADERS})


# --- users -------------------------------------------------------------------------------------------------------------
def hash_password(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT).hex()


def load_users(path: Path = None) -> dict:
    path = path or USERS_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("users", {})
    except (OSError, ValueError):
        return {}


_DUMMY_SALT = secrets.token_bytes(16)


def check_login(users: dict, name: str, password: str) -> bool:
    """Constant work for unknown names too (no user enumeration through timing)."""
    entry = users.get(name)
    salt = bytes.fromhex(entry["salt"]) if entry else _DUMMY_SALT
    candidate = hash_password(password, salt)
    return bool(entry) and hmac.compare_digest(candidate, entry["hash"])


# --- request helpers ---------------------------------------------------------------------------------------------------
def via_https(peer: str, headers) -> bool:
    """True only when a trusted proxy (local cloudflared) says the browser used HTTPS."""
    if peer not in TRUSTED_PROXIES:
        return False
    return (headers.get("X-Forwarded-Proto", "").lower() == "https"
            or '"scheme":"https"' in headers.get("CF-Visitor", "").replace(" ", ""))


def client_key(peer: str, forwarded: Optional[str]) -> str:
    """The forwarded address only from a trusted proxy and only when it is a real IP address; otherwise the socket address."""
    if forwarded and peer in TRUSTED_PROXIES:
        try:
            return str(ipaddress.ip_address(forwarded.strip()))
        except ValueError:
            pass
    return peer


def safe_next(value: Optional[str]) -> str:
    """Where to go after signing in: an internal app path, never /api, /auth, the welcome page or another host."""
    if not value or not NEXT.fullmatch(value) or value.startswith(("/api", "/auth", "/welcome", "/login")):
        return "/"
    return value


def _counted(key, now) -> int:
    count, first = FAILS.get(key, (0, now))
    return 0 if now - first > WINDOW else count


def _fail(key, now):
    count, first = FAILS.get(key, (0, now))
    if now - first > WINDOW:
        count, first = 0, now
    if len(FAILS) > 5000:                                 # many names / addresses must not grow memory without bound
        FAILS.clear()
    FAILS[key] = (count + 1, first)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is handed to the browser, never followed here: the gateway must not fetch a host chosen by a Location header."""
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


class Gateway(BaseHTTPRequestHandler):
    server_version = "beta-gateway"
    sys_version = ""                       # no Python version in the Server header
    timeout = 30                           # a client that stalls mid-request does not hold a thread forever

    def log_message(self, *args):          # no access log
        pass

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        if getattr(self, "headers", None) is not None and via_https(self.client_address[0], self.headers):
            self.send_header("Strict-Transport-Security", HSTS)
        path = getattr(self, "path", "")   # a malformed request line is answered (400) before http.server has set self.path
        if path.startswith(("/api/", "/auth/")) or getattr(self, "_nostore", False):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _send(self, code: int, body: bytes = b"", content_type: str = "text/plain; charset=utf-8", extra: Optional[dict] = None):
        self.send_response(code)
        for name, value in {"Content-Type": content_type, **(extra or {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def _json(self, code: int, data: dict, extra: Optional[dict] = None):
        self._nostore = True
        self._send(code, json.dumps(data).encode(), "application/json", extra)

    def _cookie(self, value: str, max_age: int) -> str:
        secure = "; Secure" if via_https(self.client_address[0], self.headers) else ""
        return f"{COOKIE}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}"

    def _token(self) -> Optional[str]:
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE and value:
                return value
        return None

    def _session(self) -> Optional[dict]:
        token = self._token()
        if not token:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        now = time.time()
        with LOCK:
            s = SESSIONS.get(key)
            if s and (now - s["seen"] > SESSION_IDLE or now - s["created"] > SESSION_MAX):
                SESSIONS.pop(key, None)
                s = None
            if s:
                s["seen"] = now
        return s

    def _same_origin(self) -> bool:
        """CSRF check for the two POST endpoints: the browser's Origin must be this host (SameSite=Lax cookie on top)."""
        origin, host = self.headers.get("Origin"), self.headers.get("Host")
        if not origin or not host or urllib.parse.urlsplit(origin).netloc != host:
            return False
        return self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"

    def _drain(self) -> bytes:
        """Read the request body (refused requests too: an unread body makes the client see a reset instead of the answer).
        More than 64 KB is not read; the connection is closed instead."""
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 65536:
            self.close_connection = True
            return b""
        return self.rfile.read(length) if length else b""

    def _body(self) -> Optional[dict]:
        raw = self._drain()
        if not self.headers.get("Content-Type", "").startswith("application/json") or not 0 < len(raw) <= MAX_BODY:
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # --- /auth ---------------------------------------------------------------------------------------------------------
    def _login(self):
        data = self._body()
        if data is None or not self._same_origin():
            return self._json(400, {"error": "bad_request"})
        name = str(data.get("username", "")).strip().lower()
        password = str(data.get("password", ""))
        ip = client_key(self.client_address[0], self.headers.get("CF-Connecting-IP"))
        now = time.time()
        keys = (("user", name), ("ip", ip), ("all",))
        with LOCK:                                        # check and count in one step: parallel guesses cannot slip through
            locked = (_counted(keys[0], now) >= USER_MAX or _counted(keys[1], now) >= IP_MAX or _counted(keys[2], now) >= GLOBAL_MAX)
            if not locked:
                for key in keys:                          # counted as a failure now, refunded below if the password is right
                    _fail(key, now)
        if locked:                                        # a locked attempt tests nothing and counts nothing
            return self._json(429, {"error": "locked"})
        ok = bool(NAME.fullmatch(name)) and 0 < len(password) <= 256 and check_login(load_users(), name, password)
        with LOCK:
            if not ok:
                return self._json(401, {"error": "invalid"})
            for key in keys[1:]:
                count, first = FAILS.get(key, (1, now))
                FAILS[key] = (max(0, count - 1), first)
            FAILS.pop(("user", name), None)
            if len(SESSIONS) > 500:                       # drop the oldest sessions rather than grow without bound
                for key in sorted(SESSIONS, key=lambda k: SESSIONS[k]["seen"])[:100]:
                    SESSIONS.pop(key)
            token = secrets.token_urlsafe(32)
            SESSIONS[hashlib.sha256(token.encode()).hexdigest()] = {"user": name, "created": now, "seen": now}
        return self._json(200, {"ok": True, "next": safe_next(data.get("next"))},
                          {"Set-Cookie": self._cookie(token, SESSION_MAX)})

    def _logout(self):
        self._drain()
        if not self._same_origin():
            return self._json(400, {"error": "bad_request"})
        token = self._token()
        if token:
            with LOCK:
                SESSIONS.pop(hashlib.sha256(token.encode()).hexdigest(), None)
        return self._json(200, {"ok": True}, {"Set-Cookie": self._cookie("", 0)})

    # --- everything --------------------------------------------------------------------------------------------------
    def _handle(self):
        path = urllib.parse.urlsplit(self.path).path
        if self.command == "POST" and path == "/auth/login":
            return self._login()
        if self.command == "POST" and path == "/auth/logout":
            return self._logout()
        if self.command == "POST" and path in STATELESS_POST:
            return self._stateless_post(path)
        if self.command not in ("GET", "HEAD"):
            self._drain()
            return self._json(405, {"error": "read_only"})
        if path in PUBLIC:
            name, content_type = PUBLIC[path]
            try:
                body = (DIST / name).read_bytes()
            except OSError:
                return self._send(404, b"Not built.")
            return self._send(200, body, content_type, {"Cache-Control": "no-cache"})
        session = self._session()
        if path == "/auth/session":
            return self._json(200, {"user": session["user"]}) if session else self._json(401, {"error": "signed_out"})
        if session is None:
            if path.startswith(("/api/", "/auth/")):
                return self._json(401, {"error": "signed_out"})
            self._nostore = True                          # a page: back to the welcome page, remembering where to return
            target = "/welcome?next=" + urllib.parse.quote(safe_next(self.path), safe="/")
            return self._send(302, extra={"Location": target})
        # Only an origin-form path ("/...") is forwarded: "@host/", "http://host/" or control characters could
        # otherwise change the host that UPSTREAM + path points at.
        url = UPSTREAM + self.path
        if (not self.path.startswith("/") or any(ord(c) < 33 or ord(c) == 127 for c in self.path)
                or urllib.parse.urlsplit(url).netloc != UPSTREAM_HOST):
            return self._send(400, b"Bad request path.")
        self._relay(urllib.request.Request(url, method=self.command), path)

    def _stateless_post(self, path: str):
        raw = self._drain()
        if self._session() is None:
            return self._json(401, {"error": "signed_out"})
        if (not self.headers.get("Content-Type", "").startswith("application/json") or not 0 < len(raw) <= MAX_VALUATION_BODY
                or not self._same_origin()):
            return self._json(400, {"error": "bad_request"})
        self._relay(urllib.request.Request(UPSTREAM + path, data=raw, method="POST",
                                           headers={"Content-Type": "application/json"}), path)

    def _relay(self, request, path: str):
        try:
            response = OPENER.open(request, timeout=60)
        except urllib.error.HTTPError as error:          # includes an unfollowed 3xx: passed to the browser as is
            response = error
        except (OSError, ValueError):
            return self._send(502, b"App is not running.")
        data = response.read() if self.command in ("GET", "POST") else b""
        self.send_response(response.status if hasattr(response, "status") else response.code)
        for name, value in response.headers.items():
            if name.lower() not in HIDDEN_UPSTREAM_HEADERS:
                self.send_header(name, value)
        if not path.startswith("/api/"):                  # /api gets no-store in end_headers; nothing goes to a shared cache
            self.send_header("Cache-Control", "private, no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle


# --- user management CLI (no password is ever printed) -------------------------------------------------------------------
def _save_users(users: dict):
    USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = USERS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"users": users}, indent=1), encoding="utf-8")
    tmp.replace(USERS_FILE)


def main(argv) -> int:
    if len(argv) >= 2 and argv[0] == "add-user":
        name = argv[1].strip().lower()
        if not NAME.fullmatch(name):
            print("name: 1-64 of a-z 0-9 . _ @ -")
            return 2
        password = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
        salt = secrets.token_bytes(16)
        users = load_users()
        users[name] = {"salt": salt.hex(), "hash": hash_password(password, salt)}
        _save_users(users)
        secret_file = USERS_FILE.parent / f"beta_password_{name}.txt"   # matches *password*.txt in .gitignore
        secret_file.write_text(password + "\n", encoding="utf-8")
        print(f"user {name} saved; password written to {secret_file} (not printed). Send it privately, then delete the file.")
        return 0
    if len(argv) >= 2 and argv[0] == "remove-user":
        users = load_users()
        removed = users.pop(argv[1].strip().lower(), None)
        _save_users(users)
        print("removed" if removed else "no such user")
        return 0
    if argv[:1] == ["list-users"]:
        print("\n".join(sorted(load_users())) or "(no users)")
        return 0
    if argv:
        print(__doc__)
        return 2
    if not load_users():
        sys.exit(f"No testers in {USERS_FILE}: run  python scripts/beta_gateway.py add-user <name>  first.")
    ThreadingHTTPServer(("127.0.0.1", PORT), Gateway).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
