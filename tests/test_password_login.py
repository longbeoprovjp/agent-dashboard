"""The dashboard password: signs in only through the https address (tailscale serve on this machine), unlocks the
buttons and the sign-in-only shortcuts, pauses after 5 wrong tries, and Sign out ends it."""
import json, sys, tempfile, threading, unittest, urllib.error, urllib.parse, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "coordinator"))
import dash_login  # noqa: E402
import dashboard  # noqa: E402

PASSWORD = "correct horse battery"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPEN = urllib.request.build_opener(NoRedirect)


class PasswordLogin(unittest.TestCase):
    def setUp(self):
        dash_login._sessions.clear()
        dash_login._fails.clear()
        self.cfg = Path(tempfile.mkdtemp()) / "config.json"
        self.cfg.write_text(json.dumps({
            "dashboard": {"password_hash": dash_login.make_hash(PASSWORD, iterations=1000)},
            "machines": [],
            "shortcuts": [{"name": "Open app", "url": "https://open.example"},
                          {"name": "Secret app", "url": "https://secret.example", "private": True}],
        }))

    def start(self, proxy_addrs=("127.0.0.1",), owners=("me@example.com",)):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.config_path = str(self.cfg)
        srv.allow_origins, srv.proxy_addrs, srv.owners = set(), set(proxy_addrs), set(owners)
        self.host = f"127.0.0.1:{srv.server_address[1]}"
        srv.hosts = {self.host}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)

    def req(self, path, data=None, cookie=None, ctype="application/x-www-form-urlencoded", origin=True):
        h = {"Host": self.host}
        if data is not None:
            h["Content-Type"] = ctype
            if origin:
                h["Origin"] = f"http://{self.host}"
        if cookie:
            h["Cookie"] = cookie
        body = None if data is None else (data if isinstance(data, bytes) else urllib.parse.urlencode(data).encode())
        r = urllib.request.Request(f"http://{self.host}{path}", data=body, headers=h, method="POST" if body is not None else "GET")
        try:
            with OPEN.open(r) as x:
                return x.status, dict(x.headers), x.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode()

    def sign_in(self, password=PASSWORD):
        code, headers, _ = self.req("/login", {"password": password, "next": "/shortcuts"})
        return code, headers.get("Set-Cookie", "").split(";")[0], headers.get("Location")

    def press(self, cookie=None):
        return self.req("/api/hide", b"{}", cookie, "application/json")[0]

    def test_right_password_unlocks_buttons(self):
        self.start()
        self.assertEqual(self.press(), 403)
        code, cookie, where = self.sign_in()
        self.assertEqual((code, where), (303, "/shortcuts"))
        self.assertTrue(cookie.startswith("dash_session="))
        self.assertNotEqual(self.press(cookie), 403)

    def test_cookie_is_locked_down(self):
        self.start()
        _, headers, _ = self.req("/login", {"password": PASSWORD})
        for part in ("HttpOnly", "Secure", "SameSite=Lax"):
            self.assertIn(part, headers["Set-Cookie"])

    def test_wrong_password(self):
        self.start()
        code, cookie, _ = self.sign_in("nope nope nope")
        self.assertEqual((code, cookie), (401, ""))

    def test_paused_after_five_wrong(self):
        self.start()
        for _ in range(5):
            self.sign_in("nope nope nope")
        self.assertEqual(self.sign_in()[0], 429)   # even the right one waits

    def test_not_through_https_address_refused(self):
        self.start(proxy_addrs=("100.1.2.3",))
        self.assertEqual(self.sign_in()[0], 403)

    def test_session_ignored_off_https_address(self):
        self.start()
        _, cookie, _ = self.sign_in()
        self.start(proxy_addrs=("100.1.2.3",))   # the same cookie sent to the plain-http address unlocks nothing
        self.assertEqual(self.press(cookie), 403)

    def test_made_up_cookie_refused(self):
        self.start()
        self.assertEqual(self.press("dash_session=made-up"), 403)

    def test_other_site_form_refused(self):
        self.start()
        code, _, _ = self.req("/login", {"password": PASSWORD}, origin=False)
        self.assertEqual(code, 403)

    def test_sign_out(self):
        self.start()
        _, cookie, _ = self.sign_in()
        code, headers, _ = self.req("/logout", {}, cookie)
        self.assertEqual(code, 303)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.press(cookie), 403)

    def test_next_stays_on_this_dashboard(self):
        for bad in ("https://evil.example/", "//evil.example", "/\\evil.example"):
            self.assertEqual(dash_login.safe_next(bad), "/")
        self.assertEqual(dash_login.safe_next("/shortcuts"), "/shortcuts")

    def test_private_shortcut_only_after_sign_in(self):
        self.start()
        _, _, before = self.req("/shortcuts")
        self.assertIn("Open app", before)
        self.assertNotIn("secret.example", before)
        self.assertIn("Sign in", before)
        _, cookie, _ = self.sign_in()
        _, _, after = self.req("/shortcuts", cookie=cookie)
        self.assertIn("secret.example", after)
        self.assertIn("Sign out", after)

    def test_private_shortcut_hidden_from_settings_data(self):
        self.start()
        _, _, body = self.req("/api/settings/data")
        self.assertNotIn("secret.example", body)
        _, _, settings = self.req("/settings/shortcuts")
        self.assertNotIn("secret.example", settings)

    def test_tailscale_owner_sees_private_without_password(self):
        self.start()
        r = urllib.request.Request(f"http://{self.host}/shortcuts", headers={"Tailscale-User-Login": "me@example.com"})
        with urllib.request.urlopen(r) as x:
            self.assertIn("secret.example", x.read().decode())

    def test_hash_round_trip(self):
        h = dash_login.make_hash("pw-12345678", iterations=1000)
        self.assertTrue(dash_login.check_hash("pw-12345678", h))
        self.assertFalse(dash_login.check_hash("pw-12345679", h))
        self.assertFalse(dash_login.check_hash("x", "garbage"))

    def test_session_expires(self):
        token, _ = dash_login.sign_in(PASSWORD, dash_login.make_hash(PASSWORD, iterations=1000), now=1000)
        self.assertTrue(dash_login.session_ok(f"dash_session={token}", now=1000 + 60))
        self.assertFalse(dash_login.session_ok(f"dash_session={token}", now=1000 + dash_login.SESSION_SECONDS + 1))


if __name__ == "__main__":
    unittest.main()
