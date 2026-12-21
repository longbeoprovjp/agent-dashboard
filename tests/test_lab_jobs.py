"""Long jobs' own progress files: facts.py reads them (only known keys, dead processes shown as stopped, old finished
ones dropped) and the Models tab shows them under "Running now"."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "facts"))
sys.path.insert(0, str(ROOT / "coordinator"))
import facts  # noqa: E402
import dashboard  # noqa: E402


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data, age=0):
        p = self.d / f"{name}.json"
        p.write_text(json.dumps(data) if not isinstance(data, str) else data)
        t = p.stat().st_mtime - age
        os.utime(p, (t, t))

    def test_reads_and_cleans(self):
        self.put("rank", {"name": "scoring", "state": "running", "pid": os.getpid(), "done": 5, "total": 10,
                          "unit": "jobs", "evil": "<script>", "detail": "x" * 500})
        self.put("gone", {"name": "old run", "state": "running", "pid": 999999999})
        self.put("finished", {"name": "yesterday", "state": "done"}, age=2 * 86400)
        self.put("broken", "{not json")
        self.put("list", [1, 2])
        jobs = {j["id"]: j for j in facts.lab_jobs(self.d)}
        self.assertEqual(sorted(jobs), ["gone", "rank"])
        self.assertEqual(jobs["rank"]["state"], "running")
        self.assertNotIn("evil", jobs["rank"])
        self.assertEqual(len(jobs["rank"]["detail"]), 200)
        self.assertEqual(jobs["gone"]["state"], "stopped")

    def test_no_folder(self):
        self.assertEqual(facts.lab_jobs(self.d / "missing"), [])


class PageTest(unittest.TestCase):
    def test_running_now(self):
        tiles = {"supermicro": {"lab_jobs": [{"id": "r", "name": "nightly-train: epochs <1-5>", "state": "running",
                                              "done": 50, "total": 200, "unit": "jobs", "age_s": 5,
                                              "started": "2026-12-12T10:00:00-06:00"}]},
                 "backupbox": {"lab_jobs": []}}
        html = dashboard.running_now(tiles)
        self.assertIn("nightly-train: epochs &lt;1-5&gt;", html)
        self.assertIn("50 of 200 jobs", html)
        self.assertIn("supermicro", html)
        self.assertIn("Nothing running", dashboard.running_now({"backupbox": {}}))

    def test_tile_passes_jobs_through(self):
        t = dashboard.machine_tile("x", {"system": {}, "lab_jobs": [{"id": "a"}]})
        self.assertEqual(t["lab_jobs"], [{"id": "a"}])
        self.assertEqual(dashboard.machine_tile("x", {"system": {}, "lab_jobs": {"error": "x"}})["lab_jobs"], [])


if __name__ == "__main__":
    unittest.main()
