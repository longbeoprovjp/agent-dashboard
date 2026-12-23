"""The dashboard believes Tailscale identity headers only from tailscale serve on this machine, and with "owners"
set, only those logins may press buttons."""
import json, sys, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "coordinator"))
import dashboard  # noqa: E402


class TailscaleUser(unittest.TestCase):
    def start(self, proxy_addrs, owners=()):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.config_path = "/nonexistent/config.json"
        srv.allow_origins, srv.proxy_addrs, srv.owners = set(), set(proxy_addrs), set(owners)
        self.host = f"127.0.0.1:{srv.server_address[1]}"
        srv.hosts = {self.host}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)

    def post(self, login=None):
        h = {"Host": self.host, "Origin": f"http://{self.host}", "Content-Type": "application/json"}
        if login:
            h["Tailscale-User-Login"] = login
        r = urllib.request.Request(f"http://{self.host}/api/hide", data=b"{}", headers=h, method="POST")
        try:
            with urllib.request.urlopen(r) as x:
                return x.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_owner_from_serve_allowed(self):
        self.start({"127.0.0.1"}, {"me@example.com"})
        self.assertNotEqual(self.post("Me@example.com"), 403)

    def test_other_login_refused(self):
        self.start({"127.0.0.1"}, {"me@example.com"})
        self.assertEqual(self.post("someone@example.com"), 403)

    def test_no_identity_refused(self):
        self.start({"127.0.0.1"}, {"me@example.com"})
        self.assertEqual(self.post(), 403)

    def test_headers_from_other_device_ignored(self):
        self.start({"100.1.2.3"}, {"me@example.com"})   # serve isn't where this request came from
        self.assertEqual(self.post("me@example.com"), 403)

    def test_no_owners_unchanged(self):
        self.start({"127.0.0.1"})
        self.assertNotEqual(self.post(), 403)

    def test_name_shown(self):
        from dash_base import page, set_viewer
        set_viewer({"login": "me@example.com", "name": "Me"})
        self.assertIn("Signed in through Tailscale as me@example.com", page("t", "b"))
        set_viewer(None)
        self.assertNotIn("Signed in through Tailscale", page("t", "b"))


if __name__ == "__main__":
    unittest.main()
