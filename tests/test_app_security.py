"""App security: which holes count as urgent, version comparison, and the table on the Details page."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "coordinator"), str(ROOT / "appscan"), str(ROOT / "facts")]
import json  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import app_scan  # noqa: E402
import app_security as sec  # noqa: E402
import dash_pages  # noqa: E402


def match(cve, pkg="lib", severity="High", score=8.0, epss=0.01, kev=False, fix="2", ns="debian:13", kind="deb"):
    return {"vulnerability": {"id": cve, "severity": severity, "namespace": ns, "cvss": [{"metrics": {"baseScore": score}}],
                              "epss": [{"epss": epss}], "knownExploited": [{"cve": cve}] if kev else [],
                              "fix": {"state": "fixed" if fix else "not-fixed", "versions": [fix] if fix else []}},
            "relatedVulnerabilities": [], "artifact": {"name": pkg, "version": "1", "type": kind}}


class Holes(unittest.TestCase):
    def test_urgent_first_and_counted(self):
        s = app_scan.summary(app_scan.holes({"matches": [
            match("CVE-1"), match("CVE-2", epss=0.5), match("CVE-3", kev=True, severity="Medium", score=5.0),
            match("CVE-4", epss=0.5, score=5.0, severity="Medium"), match("CVE-5", fix=None)]}))
        self.assertEqual((s["exploited"], s["likely"], s["serious"], s["serious_fixable"], s["all"]), (1, 1, 3, 2, 5))
        self.assertEqual([h["id"] for h in s["top"]], ["CVE-3", "CVE-2", "CVE-1", "CVE-5"])

    def test_same_hole_in_two_packages_counts_once_and_keeps_the_fix(self):
        found = app_scan.holes({"matches": [match("CVE-1", "a", fix=None), match("CVE-1", "b", kev=True, fix="3")]})
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["exploited"])
        self.assertEqual(found[0]["fixed_in"], "3")

    def test_name_only_match_on_a_system_package_is_dropped(self):
        self.assertEqual(app_scan.holes({"matches": [match("CVE-1", ns="nvd:cpe")]}), [])
        self.assertEqual(len(app_scan.holes({"matches": [match("CVE-1", ns="nvd:cpe", kind="binary")]})), 1)


class Versions(unittest.TestCase):
    def test_split_image(self):
        self.assertEqual(sec.split_image("ghcr.io/a/b:v1.2@sha256:00"), ("a/b", "v1.2"))
        self.assertEqual(sec.split_image("docker.io/library/caddy:2"), ("caddy", "2"))
        self.assertEqual(sec.split_image("localhost:5000/x"), ("x", ""))

    def test_states(self):
        rel = {"caddyserver/caddy": {"tag": "v2.11.9", "date": "2026-11-05"}}
        state = lambda image: sec.version_state(image, rel)[0]
        self.assertEqual(state("caddy:2.11.9-alpine"), "latest")
        self.assertEqual(state("caddy:2.12.0"), "latest")
        self.assertEqual(state("caddy:2.11.8"), "behind")
        self.assertEqual(state("caddy:1.9.9"), "major")
        self.assertEqual(state("caddy:latest"), "floating")
        self.assertEqual(state("caddy:2"), "floating")
        self.assertEqual(state("myapp:latest"), "unknown")
        self.assertEqual(sec.version_state("caddy:2.1.1", {"caddyserver/caddy": {"error": "x"}})[0], "unknown")

    def test_no_answer_keeps_the_last_one(self):
        with mock.patch.object(sec, "newest", return_value={"error": "limit"}):
            out = sec.fetch_versions(before={"caddyserver/caddy": {"tag": "v2.11.9", "date": "2026-11-05"}})["releases"]
        self.assertEqual(out["caddyserver/caddy"]["tag"], "v2.11.9")
        self.assertNotIn("tag", out["glanceapp/glance"])

    def test_exploited_first(self):
        scan = lambda n: {"exploited": n, "likely": 0, "serious_fixable": 0}
        rows = sec.app_rows([("m", "a", "a:1"), ("m", "b", "b:1"), ("m", "b2", "b:1"), ("n", "c", "b:1")], {},
                            {"m": {"a:1": scan(0), "b:1": scan(1)}, "n": {"error": "no scan yet"}})
        self.assertEqual([r["names"] for r in rows], [["b", "b2"], ["a"], ["c"]])
        self.assertIsNone(rows[2]["scan"])   # the same image on another machine isn't that machine's scan


class Report(unittest.TestCase):
    def test_message(self):
        top = {"id": "CVE-9", "package": "brotli", "fixed_in": "1.1"}
        rows = sec.app_rows([("backupbox", "jellyfin", "jellyfin/jellyfin:10.10.7"), ("backupbox", "glance", "glanceapp/glance:v0.8.8"),
                             ("optiplex", "x", "caddy:2.11.8")],
                            {"jellyfin/jellyfin": {"tag": "v12.4", "date": "d"}, "glanceapp/glance": {"tag": "v0.8.8", "date": "d"},
                             "caddyserver/caddy": {"tag": "v2.11.9", "date": "d"}},
                            {"backupbox": {"jellyfin/jellyfin:10.10.7": {"exploited": 1, "likely": 2, "top": [top]},
                                       "glanceapp/glance:v0.8.8": {"exploited": 0, "likely": 1, "top": [top]}},
                             "optiplex": {"error": "no scan yet"}})
        head, text = sec.report(rows, {"backupbox": {}, "optiplex": {"error": "no scan yet"}})
        self.assertEqual(head, "2 apps need a look")
        self.assertIn("jellyfin on backupbox: 1 used in attacks and 2 likely to be attacked (worst: CVE-9 in brotli, "
                      "fixed in 1.1); newer version v12.4 (big update)", text)
        self.assertIn("glance on backupbox: 1 likely to be attacked (worst: CVE-9 in brotli, fixed in 1.1); already the newest", text)
        self.assertIn("Newer versions out for: x on optiplex (2.11.8 → v2.11.9)", text)
        self.assertIn("Not scanned: 1 images (no scan from optiplex)", text)
        self.assertEqual(sec.report([], {})[0], "No app has an urgent security hole")
        own = sec.app_rows([("o", "cinny", "server-cinny:latest")], {}, {"o": {"server-cinny:latest": {"exploited": 1, "likely": 0, "top": []}}})
        self.assertIn("cinny on o: 1 used in attacks\n", sec.report(own, {})[1] + "\n")   # own build: no version claim


class Running(unittest.TestCase):
    def test_pinned_images_are_scanned_by_id(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            out = ("c1 valkey/valkey:9\nc2 gotenberg/gotenberg:8.38\n" if cmd[:2] == ["docker", "ps"]
                   else "c1ffff sha256:aa\nc2ffff sha256:bb\n")
            return mock.Mock(returncode=0, stdout=out, stderr="")
        with mock.patch.object(app_scan.subprocess, "run", side_effect=run):
            self.assertEqual(app_scan.running_images(), {"valkey/valkey:9": "sha256:aa", "gotenberg/gotenberg:8.38": "sha256:bb"})
        self.assertEqual(calls[1][-2:], ["c1", "c2"])

    def test_running_containers_newest_answer_per_machine(self):
        con = sqlite3.connect(":memory:")
        con.executescript("CREATE TABLE runs (id, job, status); CREATE TABLE steps (run_id, kind, target, ok, output);")
        con.executemany("INSERT INTO runs VALUES (?, 'server-check', 'done')", [(1,), (2,)])
        d = lambda *cs: json.dumps({"docker": [{"name": n, "image": i, "state": st} for n, i, st in cs]})
        con.executemany("INSERT INTO steps VALUES (?, 'collect', ?, ?, ?)", [
            (1, "a", 1, d(("old", "x:1", "running"))), (2, "a", 1, d(("new", "x:2", "running"), ("off", "y", "exited"))),
            (1, "b", 1, d(("kept", "z:1", "running"))), (2, "b", 0, "timeout")])
        self.assertEqual(sorted(sec.running_containers(con)), [("a", "new", "x:2"), ("b", "kept", "z:1")])


class FactsWord(unittest.TestCase):
    def test_reads_the_scan_file(self):
        import facts
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "scans.json"
            self.assertEqual(facts.app_scans(f), {"error": "no scan yet"})
            f.write_text('{"a:1": {"exploited": 1}}')
            self.assertEqual(facts.app_scans(f)["a:1"]["exploited"], 1)
            f.write_text("[]")
            self.assertEqual(facts.app_scans(f), {"error": "not a scan result"})


class Job(unittest.TestCase):
    def test_collects_keeps_last_week_and_posts(self):
        import agent
        import room
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            (data / "app-scans.json").write_text(json.dumps({"backupbox": {"j:1": {"exploited": 1, "likely": 0, "top": []}}}))
            con = sqlite3.connect(data / "agent.db")
            con.executescript(agent.SCHEMA)
            con.execute("INSERT INTO runs (id, job, started, status) VALUES (1, 'server-check', '2026-12-20T07:00:00+00:00', 'done')")
            con.execute("INSERT INTO steps (run_id, seq, kind, target, started, ms, ok, output) VALUES "
                        "(1, 1, 'collect', 'backupbox', '', 0, 1, ?)", (json.dumps({"docker": [{"name": "j", "image": "j:1", "state": "running"}]}),))
            con.commit()

            def collect(m, cfg, word=None):
                self.assertEqual(word, "app-scans")
                if m["name"] == "backupbox":
                    raise TimeoutError("off")
                return {"app_scans": {"c:1": {"exploited": 0, "likely": 0, "top": []}}}

            cfg = {"machines": [{"name": "backupbox"}, {"name": "optiplex"}, {"name": "relay", "no_docker": True}]}
            with mock.patch.object(agent, "DATA", data), mock.patch.object(sec, "DATA", data), \
                    mock.patch.object(agent, "collect", side_effect=collect), \
                    mock.patch.object(sec, "fetch_versions", return_value={"at": "x", "releases": {}}):
                _, head, _ = agent.app_security_report(cfg)
            self.assertEqual(head, "1 app needs a look")
            scans = json.loads((data / "app-scans.json").read_text())
            self.assertEqual(sorted(scans), ["backupbox", "optiplex"])   # backupbox was off: last week's results stay
            self.assertIn("j on backupbox: 1 used in attacks", room.messages(room.connect(data / "room.db"))[-1]["text"])


class Page(unittest.TestCase):
    def test_hole_text_is_escaped(self):
        h = {"id": "CVE-1", "exploited": True, "likely": False, "severity": "high", "package": "<b>", "version": "1", "fixed_in": None}
        out = dash_pages.hole_rows({"top": [h]})
        self.assertIn("&lt;b&gt;", out)
        self.assertNotIn("<b>", out)


if __name__ == "__main__":
    unittest.main()
