"""The Sunday phone digest: one line per topic, a warning title when anything needs a look."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "coordinator"))
from agent import digest_text  # noqa: E402

OK_LOG = {"name": "Photos", "last_line": "backup ok", "age_hours": 20, "max_age_hours": 192}


def facts(**over):
    f = {"a": {"backups": [OK_LOG], "disks": [{"mount": "/", "used_pct": 40}], "updates": {"upgradable": 0}},
         "b": {"power": "off"}}
    f.update(over)
    return f


class Digest(unittest.TestCase):
    def test_all_good(self):
        title, body = digest_text({}, facts(), "all good", [])
        self.assertTrue(title.endswith("all good"))
        self.assertIn("✅ Backups: all 1 ok", body)
        self.assertIn("off or asleep: b", body)
        self.assertIn("fullest is a / at 40%", body)

    def test_problems_show(self):
        late = {**OK_LOG, "age_hours": 300}
        f = facts(a={"backups": [late], "disks": [{"mount": "/srv", "used_pct": 91}], "updates": {"upgradable": 4}})
        drive = {"machine": "a", "model": "Disk", "type": "sat", "state": "FAILED", "temp": 30, "attrs": {}}
        title, body = digest_text({}, f, "1 warning", [drive])
        self.assertIn("needs a look", title)
        for bit in ("Backups: 1 of 1 need a look: Photos (a)", "Disk says it is failing", "Problems: 1 warning",
                    "Space getting tight: a /srv 91%", "Updates waiting: a 4"):
            self.assertIn(bit, body)

    def test_drives_unknown(self):
        self.assertIn("health not read", digest_text({}, facts(), "all good", None)[1])


if __name__ == "__main__":
    unittest.main()
