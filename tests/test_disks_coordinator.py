"""The Disks tab's coordinator side (disks.py)."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "coordinator")]
import disks  # noqa: E402

GB = 10 ** 9
H = "/home/u"


class DisksStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = disks.connect(Path(self.tmp.name) / "disk.db")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def scan(self, tree, used=100 * GB):
        return {"tree": tree, "drives": [{"used": used, "total": 500 * GB}], "findings": [], "roots": [H]}

    def test_changes_name_the_deepest_culprit(self):
        old = [[H, 50 * GB], [f"{H}/p", 20 * GB], [f"{H}/p/target", 10 * GB], [f"{H}/p/target/debug", 9 * GB],
               [f"{H}/a/b/c/deep", 2 * GB], [f"{H}/gone", 3 * GB]]
        new = [[H, 60 * GB], [f"{H}/p", 31 * GB], [f"{H}/p/target", 21 * GB], [f"{H}/p/target/debug", 20 * GB],
               [f"{H}/new", 1 * GB]]
        grew, shrank = disks.changes(new, old, [H])
        self.assertEqual([g[0] for g in grew], [f"{H}/p/target/debug", f"{H}/new"])   # p, target: only because of debug
        self.assertEqual([s[0] for s in shrank], [f"{H}/gone"])   # a/b/c/deep: deep and missing, so small, not gone

    def test_history_and_baseline(self):
        now = time.time()
        for days in (60, 45, 44, 40, 10, 1, 0):
            disks.save_scan(self.con, "m", self.scan([[H, int((100 - days) * GB)]]), now=now - days * 86400)
        ats = [round((now - t) / 86400) for t, _, _ in disks.totals(self.con, "m")]
        self.assertEqual(ats[-3:], [10, 1, 0])           # every scan of the last 35 days
        self.assertIn(60, ats)
        self.assertEqual(len(set(ats) & {45, 44}), 1 if (now - 45 * 86400) // 604800 == (now - 44 * 86400) // 604800
                         else 2)                         # older: the first of each week
        new, old, _ = disks.baseline(self.con, "m", "7d")
        self.assertEqual(round((now - old[0]) / 86400), 10)
        new, old, _ = disks.baseline(self.con, "m", "prev")
        self.assertEqual(round((now - old[0]) / 86400), 1)

    def test_children_and_rest(self):
        kids, rest = disks.children([[H, 10 * GB], [f"{H}/a", 6 * GB], [f"{H}/a/x", 5 * GB], [f"{H}/b", 1 * GB]], H)
        self.assertEqual((kids, rest), ([(f"{H}/a", 6 * GB), (f"{H}/b", 1 * GB)], 3 * GB))

    def test_action_passes_only_ids(self):
        cfg = Path(self.tmp.name) / "config.json"
        cfg.write_text('{"machines": [{"name": "m", "ssh": "x@y"}]}')
        disks.save_scan(self.con, "m", self.scan([[H, GB]]) | {"findings": [{"id": "aaaaaaaaaaaa", "ok": True, "size": 5}]})
        seen = []

        def collect(m, c, word=None, timeout=None):
            seen.append(word)
            return {"disk": {"results": [{"id": "aaaaaaaaaaaa", "ok": True, "did": "deleted", "size": 5}], "held": []}}

        with mock.patch.object(disks, "connect", lambda: disks.sqlite3.connect(Path(self.tmp.name) / "disk.db")), \
                mock.patch.object(disks.agent, "collect", collect), \
                mock.patch.object(disks.agent, "Recorder", mock.MagicMock()):
            out = disks.action(str(cfg), "m", "clean", ["aaaaaaaaaaaa", "../etc; rm -rf /", 5])
            self.assertEqual(seen, ["disk clean aaaaaaaaaaaa"])
            self.assertIn("cleaned 1 of 1", out["summary"])
            self.assertEqual(disks.latest(self.con, "m")[0]["findings"], [])
            self.assertIn("error", disks.action(str(cfg), "m", "format", ["aaaaaaaaaaaa"]))
            self.assertIn("error", disks.action(str(cfg), "nobody", "clean", ["aaaaaaaaaaaa"]))


class TailcatWordsTest(unittest.TestCase):
    def test_only_known_shapes_reach_a_tailcat_machine(self):
        m = {"tailcat": {"forward": 1}}
        for ok in ("disk scan", "disk settings", "disk clean ab-1 cd", "disk set eyJjbGVhbiI6dHJ1ZX0"):
            self.assertEqual(disks.word_for(m, ok), ok)
        for bad in ("disk clean", "disk clean a;b", "disk set a b", "disk set a=b", "disk delete x", "facts"):
            with self.assertRaises(RuntimeError):
                disks.word_for(m, bad)

