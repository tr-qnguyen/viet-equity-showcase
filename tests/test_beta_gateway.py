"""Closed-beta gateway: session sign-in, CSRF, brute force, logout / expiry, read-only proxy, public welcome page, headers.
Fake upstream and a temporary users file on localhost only (no real app, no network, no real tester data)."""
import base64
import hashlib
import importlib
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
PASSWORD = "correct-horse-battery-1"


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    redirect_to = None
    paths: list = []
    headers_seen: list = []

    def do_GET(self):
        Upstream.paths.append(self.path)
        Upstream.headers_seen.append(dict(self.headers))
        if self.path == "/redirect" and Upstream.redirect_to:
            self.send_response(302)
            self.send_header("Location", Upstream.redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"app page"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Set-Cookie", "upstream=1")
        self.send_header("Cache-Control", "public, max-age=99")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _upstream_post(self):
    length = int(self.headers.get("Content-Length", "0") or 0)
    Upstream.paths.append(("POST", self.path, self.rfile.read(length)))
    body = b'{"ok": true}'
    self.send_response(200)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(body)))
    self.end_headers()
    self.wfile.write(body)


Upstream.do_POST = _upstream_post


class NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoFollow)


class TestGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()
        os.environ["BETA_UPSTREAM"] = f"http://127.0.0.1:{cls.upstream.server_address[1]}"
        os.environ["BETA_USERS_FILE"] = str(tmp / "users.json")
        sys.modules.pop("beta_gateway", None)
        cls.gw = importlib.import_module("beta_gateway")
        users = {}
        for name in ("anh", "binh"):
            salt = os.urandom(16)
            users[name] = {"salt": salt.hex(), "hash": cls.gw.hash_password(PASSWORD, salt)}
        (tmp / "users.json").write_text(json.dumps({"users": users}), encoding="utf-8")
        dist = tmp / "dist"
        (dist / "welcome").mkdir(parents=True)
        (dist / "fonts").mkdir()
        for name, text in (("index.html", "welcome page"), ("welcome.css", "css"), ("welcome.js", "js"), ("vn-points.js", "points")):
            (dist / "welcome" / name).write_text(text, encoding="utf-8")
        (dist / "fonts" / "InterVariable.woff2").write_bytes(b"font")
        (dist / "secret.json").write_text("not public", encoding="utf-8")
        cls.gw.DIST = dist
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.gw.Gateway)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.host = f"127.0.0.1:{cls.server.server_address[1]}"
        cls.base = "http://" + cls.host

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.upstream.shutdown()
        cls.tmp.cleanup()

    def setUp(self):
        self.gw.FAILS.clear()
        self.gw.SESSIONS.clear()
        Upstream.paths, Upstream.headers_seen = [], []

    # --- helpers -----------------------------------------------------------------------------------------------------
    def req(self, path, method="GET", headers=None, body=None):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, method=method, headers=headers or {}, data=data)
        try:
            with OPENER.open(request, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def login(self, user="anh", password=PASSWORD, next_="/", origin=None, ip=None, content_type="application/json"):
        headers = {"Origin": origin or self.base, "Content-Type": content_type}
        if ip:
            headers["CF-Connecting-IP"] = ip
        return self.req("/auth/login", "POST", headers, {"username": user, "password": password, "next": next_})

    def cookie(self, headers) -> dict:
        value = headers["Set-Cookie"].split(";")[0]
        return {"Cookie": value}

    # --- sign-in -----------------------------------------------------------------------------------------------------
    def test_signed_out_visitors_get_the_welcome_page_and_no_app_or_api(self):
        for path in ("/", "/company/VNM", "/screener?x=1", "/secret.json", "/assets/index.js", "/welcome/../api/v1/x"):
            code, headers, body = self.req(path)
            self.assertEqual(code, 302, path)
            self.assertTrue(headers["Location"].startswith("/welcome?next="), path)
            self.assertEqual(body, b"")
        for path in ("/api/v1/health", "/api/v1/companies", "/auth/session"):
            code, _, body = self.req(path)
            self.assertEqual((code, json.loads(body)["error"]), (401, "signed_out"), path)
        self.assertEqual(Upstream.paths, [])

    def test_public_files_are_served_from_disk_and_never_forwarded(self):
        for path, body in (("/welcome", b"welcome page"), ("/welcome/?next=/x", b"welcome page"), ("/welcome/welcome.css", b"css"),
                           ("/welcome/welcome.js", b"js"), ("/welcome/vn-points.js", b"points"), ("/fonts/InterVariable.woff2", b"font")):
            self.assertEqual(self.req(path)[::2], (200, body), path)
        self.assertEqual((Upstream.paths, self.gw.FAILS), ([], {}))

    def test_login_sets_a_secure_session_cookie_and_opens_pages_and_api(self):
        code, headers, body = self.login(next_="/screener")
        self.assertEqual((code, json.loads(body)), (200, {"ok": True, "next": "/screener"}))
        cookie = headers["Set-Cookie"]
        self.assertRegex(cookie, r"^ve_session=[A-Za-z0-9_\-]{40,}; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400$")
        self.assertNotIn(PASSWORD, cookie + body.decode())
        self.assertEqual(headers["Cache-Control"], "no-store")
        jar = self.cookie(headers)
        code, headers, body = self.req("/company/FPT", headers=jar)
        self.assertEqual((code, body), (200, b"app page"))
        self.assertEqual(headers["Cache-Control"], "private, no-cache")                 # upstream "public" never passes
        self.assertIsNone(headers["Set-Cookie"])                                         # upstream cookies are not passed on
        self.assertEqual(self.req("/api/v1/health", headers=jar)[0], 200)
        self.assertEqual(json.loads(self.req("/auth/session", headers=jar)[2]), {"user": "anh"})
        for seen in Upstream.headers_seen:                                               # the session never reaches the app
            self.assertNotIn("Cookie", seen)

    def test_secure_flag_only_behind_a_trusted_https_proxy(self):
        _, headers, _ = self.req("/auth/login", "POST", {"Origin": self.base, "Content-Type": "application/json", "X-Forwarded-Proto": "https"},
                                 {"username": "anh", "password": PASSWORD})
        self.assertTrue(headers["Set-Cookie"].endswith("; Secure"))
        self.assertEqual(headers["Strict-Transport-Security"], "max-age=31536000")

    def test_wrong_or_unknown_credentials_get_one_generic_answer(self):
        for user, password in (("anh", "wrong"), ("nobody", PASSWORD), ("ANH ", "x"), ("", "")):
            code, headers, body = self.login(user, password)
            self.assertEqual((code, json.loads(body)), (401, {"error": "invalid"}), user)
            self.assertIsNone(headers["Set-Cookie"])
        self.assertEqual(self.login("ANH")[0], 200)                                        # names are case-insensitive

    def test_csrf_login_and_logout_need_this_origin_and_json(self):
        self.assertEqual(self.login(origin="https://evil.example")[0], 400)
        self.assertEqual(self.req("/auth/login", "POST", {"Content-Type": "application/json"}, {"username": "anh", "password": PASSWORD})[0], 400)
        self.assertEqual(self.login(content_type="application/x-www-form-urlencoded")[0], 400)
        self.assertEqual(self.req("/auth/login", "POST", {"Origin": self.base, "Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
                                  {"username": "anh", "password": PASSWORD})[0], 400)
        jar = self.cookie(self.login()[1])
        self.assertEqual(self.req("/auth/logout", "POST", {**jar, "Origin": "https://evil.example"})[0], 400)
        self.assertEqual(self.req("/api/v1/health", headers=jar)[0], 200)               # still signed in

    def test_next_is_an_internal_page_only(self):
        for given, expected in (("/screener", "/screener"), ("/company/FPT?tab=chart", "/company/FPT?tab=chart"), ("//evil.example/", "/"),
                                ("https://evil.example/", "/"), ("/\\evil", "/"), ("/api/v1/x", "/"), ("/auth/logout", "/"),
                                ("/welcome", "/"), (None, "/"), ("/a b", "/")):
            self.assertEqual(self.gw.safe_next(given), expected, given)

    def test_oversized_or_broken_bodies_are_refused(self):
        headers = {"Origin": self.base, "Content-Type": "application/json"}
        self.assertEqual(self.req("/auth/login", "POST", headers, b"x" * 5000)[0], 400)
        self.assertEqual(self.req("/auth/login", "POST", headers, b"{not json")[0], 400)
        self.assertEqual(self.req("/auth/login", "POST", headers, b"[1, 2]")[0], 400)

    # --- logout / expiry -----------------------------------------------------------------------------------------------
    def test_logout_ends_the_session_on_the_server(self):
        jar = self.cookie(self.login()[1])
        code, headers, _ = self.req("/auth/logout", "POST", {**jar, "Origin": self.base})
        self.assertEqual(code, 200)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.req("/api/v1/health", headers=jar)[0], 401)                # the old cookie is dead
        self.assertEqual(self.req("/", headers=jar)[0], 302)

    def test_sessions_expire_after_idle_time_and_absolute_time(self):
        import time as time_module
        for field, age in (("seen", self.gw.SESSION_IDLE + 1), ("created", self.gw.SESSION_MAX + 1)):
            jar = self.cookie(self.login()[1])
            for s in self.gw.SESSIONS.values():
                s[field] = time_module.time() - age
            self.assertEqual(self.req("/api/v1/health", headers=jar)[0], 401, field)

    def test_forged_or_guessed_session_cookies_open_nothing(self):
        for value in ("x", "a" * 43, base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")):
            self.assertEqual(self.req("/api/v1/health", headers={"Cookie": f"ve_session={value}"})[0], 401)
        self.assertEqual(Upstream.paths, [])

    def test_the_server_keeps_only_a_hash_of_each_token(self):
        headers = self.login()[1]
        token = headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
        self.assertNotIn(token, self.gw.SESSIONS)
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(), self.gw.SESSIONS)

    # --- brute force -------------------------------------------------------------------------------------------------
    def test_wrong_passwords_lock_that_account_not_the_shared_network(self):
        for _ in range(self.gw.USER_MAX):
            self.login("anh", "wrong")
        self.assertEqual(self.login("anh")[0], 429)                                         # anh is locked, even with the right password
        self.assertEqual(self.login("binh")[0], 200)                                        # binh on the same address is not

    def test_an_address_and_all_logins_are_limited_too(self):
        for i in range(self.gw.IP_MAX):
            self.login(f"guess{i}", "wrong", ip="198.51.100.9")
        self.assertEqual(self.login("binh", ip="198.51.100.9")[0], 429)
        self.assertEqual(self.login("binh", ip="198.51.100.10")[0], 200)
        jar = self.cookie(self.login("anh", ip="198.51.100.11")[1])
        for i in range(self.gw.GLOBAL_MAX):
            self.login(f"flood{i}", "wrong", ip=f"10.0.{i // 250}.{i % 250}")
        self.assertEqual(self.login("binh", ip="203.0.113.5")[0], 429)                      # new sign-ins pause for everyone...
        self.assertEqual(self.req("/api/v1/health", headers=jar)[0], 200)                   # ...existing sessions keep working

    def test_parallel_wrong_passwords_cannot_exceed_the_account_limit(self):
        codes = []
        threads = [threading.Thread(target=lambda: codes.append(self.login("anh", "wrong")[0])) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(codes.count(401), self.gw.USER_MAX)                              # exactly 5 guesses were tested
        self.assertEqual(codes.count(429), 20 - self.gw.USER_MAX)
        self.assertEqual(self.login("anh")[0], 429)

    def test_a_successful_login_does_not_use_up_the_shared_limits(self):
        for _ in range(self.gw.IP_MAX + 5):
            self.assertEqual(self.login("binh")[0], 200)

    def test_forwarded_address_is_believed_only_from_a_trusted_proxy(self):
        self.assertEqual(self.gw.client_key("127.0.0.1", "not-an-ip"), "127.0.0.1")
        self.assertEqual(self.gw.client_key("127.0.0.1", " 198.51.100.3 "), "198.51.100.3")
        self.assertEqual(self.gw.client_key("192.0.2.5", "198.51.100.3"), "192.0.2.5")
        self.assertFalse(self.gw.via_https("192.0.2.9", {"X-Forwarded-Proto": "https"}))

    # --- read-only proxy ---------------------------------------------------------------------------------------------
    def test_writes_are_refused_even_when_signed_in(self):
        jar = self.cookie(self.login()[1])
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req("/api/v1/health", method, jar, b"x")[0], 405, method)
        self.assertEqual(Upstream.paths, [])

    def test_only_the_stateless_valuation_posts_are_forwarded(self):
        jar = self.cookie(self.login()[1])
        good = dict(jar, **{"Origin": self.base, "Content-Type": "application/json"})
        status, _, body = self.req("/api/v1/valuation/compute", "POST", good, {"ticker": "HPG"})
        self.assertEqual((status, body), (200, b'{"ok": true}'))
        self.assertEqual(Upstream.paths, [("POST", "/api/v1/valuation/compute", b'{"ticker": "HPG"}')])
        self.assertEqual(self.req("/api/v1/valuation/compute", "POST", {"Origin": self.base, "Content-Type": "application/json"},
                                  {"ticker": "HPG"})[0], 401)                                   # signed out
        self.assertEqual(self.req("/api/v1/valuation/compute", "POST", dict(good, Origin="https://evil.example"),
                                  {"ticker": "HPG"})[0], 400)                                   # cross-site
        self.assertEqual(self.req("/api/v1/valuation/compute", "POST", dict(good, **{"Content-Type": "text/plain"}),
                                  b"x")[0], 400)
        self.assertEqual(self.req("/api/v1/valuation/compute", "POST", good, b"x" * 40000)[0], 400)   # too large
        self.assertEqual(self.req("/api/v1/valuation/other", "POST", good, {"a": 1})[0], 405)
        self.assertEqual(len(Upstream.paths), 1)

    def test_upstream_redirects_are_passed_on_not_followed(self):
        hits = []

        class Evil(Upstream):
            def do_GET(self):
                hits.append(self.path)
                super().do_GET()
        evil = ThreadingHTTPServer(("127.0.0.1", 0), Evil)
        threading.Thread(target=evil.serve_forever, daemon=True).start()
        self.addCleanup(evil.shutdown)
        Upstream.redirect_to = f"http://127.0.0.1:{evil.server_address[1]}/secret"
        self.addCleanup(setattr, Upstream, "redirect_to", None)
        self.assertEqual(self.req("/redirect", headers=self.cookie(self.login()[1]))[0], 302)
        self.assertEqual(hits, [])

    def test_paths_that_change_the_upstream_host_are_refused(self):
        jar = self.cookie(self.login()[1])["Cookie"]
        port = self.server.server_address[1]
        for target in ("@127.0.0.1:1/", "http://127.0.0.1:1/", "x/y", "/a b"):
            with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
                s.sendall(f"GET {target} HTTP/1.1\r\nHost: x\r\nConnection: close\r\nCookie: {jar}\r\n\r\n".encode())
                reply = b""
                while chunk := s.recv(4096):
                    reply += chunk
            self.assertNotIn(b" 200 ", reply.split(b"\r\n", 1)[0], target)

    # --- headers -----------------------------------------------------------------------------------------------------
    def test_security_headers_on_every_response_and_no_python_version(self):
        jar = self.cookie(self.login()[1])
        for headers in (self.req("/", headers=jar)[1], self.req("/api/v1/x")[1], self.req("/welcome")[1], self.login("anh", "wrong")[1]):
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["X-Frame-Options"], "DENY")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertNotIn("Python", headers["Server"])

    def test_csp_allows_exactly_the_inline_scripts_of_the_built_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "index.html"
            page.write_text("<html><script>var a = 1;</script><script type=module src=/x.js></script></html>", encoding="utf-8")
            csp = self.gw.security_headers(page)["Content-Security-Policy"]
        self.assertIn("'sha256-" + base64.b64encode(hashlib.sha256(b"var a = 1;").digest()).decode() + "'", csp)
        self.assertNotRegex(csp, "unsafe-inline|unsafe-eval|unsafe-hashes|\\*")
        self.assertEqual(re.findall(r"https?://[^ ;]+", csp), [])
        self.assertIn("frame-src 'none'", csp)

    def test_cli_writes_hashes_only_and_never_prints_the_password(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            saved = self.gw.USERS_FILE
            self.gw.USERS_FILE = Path(tmp) / "users.json"
            self.addCleanup(setattr, self.gw, "USERS_FILE", saved)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(self.gw.main(["add-user", "chi"]), 0)
            password = (Path(tmp) / "beta_password_chi.txt").read_text(encoding="utf-8").strip()
            self.assertGreaterEqual(len(password), 20)
            self.assertNotIn(password, out.getvalue())
            stored = (Path(tmp) / "users.json").read_text(encoding="utf-8")
            self.assertNotIn(password, stored)
            self.assertTrue(self.gw.check_login(self.gw.load_users(), "chi", password))
            self.assertFalse(self.gw.check_login(self.gw.load_users(), "chi", password + "x"))


class TestWelcomeSource(unittest.TestCase):
    """The real public files: no data request except the sign-in POST, no inline script / style, no stored password."""
    ROOT = Path(__file__).resolve().parents[1] / "frontend" / "public" / "welcome"

    def test_public_files_do_not_touch_the_api_or_store_secrets(self):
        for name in ("index.html", "welcome.js", "welcome.css", "vn-points.js"):
            text = (self.ROOT / name).read_text(encoding="utf-8")
            for needle in ("/api", "XMLHttpRequest", "http://", "https://", "sessionStorage", 'setItem("ve.p', "?password"):
                self.assertNotIn(needle, text, f"{name}: {needle}")
        js = (self.ROOT / "welcome.js").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'fetch\("([^"]+)"', js), ["/auth/login"])
        self.assertEqual(re.findall(r'localStorage\.setItem\("([^"]+)"', js), ["ve.theme"])

    def test_no_inline_script_or_style(self):
        html = (self.ROOT / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"<script>", html), [])
        self.assertNotRegex(html, r"style=|<style")

    def test_sign_in_form_and_honest_status(self):
        html = (self.ROOT / "index.html").read_text(encoding="utf-8")
        for needle in ('autocomplete="current-password"', 'type="password"', 'role="dialog"', "chờ duyệt", "Closed Beta", "mức xác minh khác nhau"):
            self.assertIn(needle, html)
        self.assertNotIn("/login", html)


if __name__ == "__main__":
    unittest.main()
