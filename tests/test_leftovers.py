"""The quarterly leftover report: sizes from docker, old copies, and one Room message that only lists."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "coordinator"), str(ROOT / "facts")]
import agent  # noqa: E402
import facts  # noqa: E402
import leftovers  # noqa: E402
import room  # noqa: E402

DF = {"Images": [{"Repository": "a", "Tag": "old", "Containers": "0", "UniqueSize": "2.5GB"},
                 {"Repository": "restic/restic", "Tag": "0.18.1", "Containers": "0", "UniqueSize": "66.5MB"},
                 {"Repository": "b", "Tag": "latest", "Containers": "1", "UniqueSize": "1GB"}],
      "Volumes": [{"Name": "v", "Links": "0", "Size": "1.739GB"}, {"Name": "used", "Links": "1", "Size": "5GB"}],
      "BuildCache": [{"Size": "118MB", "Shared": "true"}, {"Size": "30GB", "Shared": "false"}]}


class LeftoversTest(unittest.TestCase):
    def test_docker(self):
        d = facts.docker_leftovers(json.dumps(DF))
        self.assertEqual(d["build_cache_gb"], 30.0)   # shared cache frees nothing while its image stays
        self.assertEqual([i["name"] for i in d["unused_images"]], ["a:old", "restic/restic:0.18.1"])
        self.assertEqual(d["unused_volumes"], [{"name": "v", "gb": 1.739}])

    def test_old_copies(self):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "node_modules").mkdir()
            for f in ("a.py.before-x", "b.bak", "keep.py", "node_modules/c.bak"):
                Path(t, f).write_text("x")
            os.utime(Path(t, "b.bak"), (1e9, 1e9))
            with mock.patch.object(facts.Path, "home", return_value=Path(t)):
                c = facts.leftovers()["old_copies"]
        self.assertEqual((c["count"], c["older_than_90_days"]), (2, 1))

    def test_report(self):
        left = {"docker": facts.docker_leftovers(json.dumps(DF)), "logs_gb": 3.6, "apt_cache_gb": 0.2,
                "old_copies": {"count": 112, "older_than_90_days": 3, "gb": 0.008}}
        head, text = leftovers.report({"optiplex": left, "relay": {"docker": None, "logs_gb": {"error": "x"}, "old_copies":
                                       {"count": 2, "older_than_90_days": 0, "gb": 0}}, "supermicro": "off or not answering"})
        self.assertEqual(head, "About 37 GB of leftovers")
        self.assertIn("nothing was deleted", text)
        self.assertIn("1 unused Docker image (a:old): 2.5 GB", text)
        self.assertNotIn("restic", text)
        self.assertIn("system logs beyond the newest 0.5 GB: 3.1 GB", text)
        self.assertNotIn("update packages", text)
        self.assertIn("112 old copies (.before-*, .bak), 3 older than 90 days", text)
        self.assertIn("relay: nothing worth deleting (couldn't read: logs)", text)
        self.assertIn("Not checked: supermicro (off or not answering)", text)

    def test_job_posts_to_the_room(self):
        def fake(m, cfg, word=None):
            if m["name"] == "off":
                raise RuntimeError("no route to host")
            return {"leftovers": {"docker": None}} if m["name"] == "new" else {"system": {}}
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(agent, "DATA", Path(d)), mock.patch.object(agent, "collect", fake):
                _, head, _ = agent.JOBS["leftover-report"]({"machines": [{"name": n} for n in ("new", "old", "off")]})
            msg = room.messages(room.connect(Path(d) / "room.db"))[-1]
        self.assertEqual((head, msg["author"]), ("No leftovers worth deleting", "leftover-report"))
        self.assertIn("old (its facts program doesn't know this yet), off (off or not answering)", msg["text"])


if __name__ == "__main__":
    unittest.main()
