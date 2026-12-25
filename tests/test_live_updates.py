"""The daily check's "updates waiting" gives way to a live update status read after it that finds nothing waiting."""
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import dash_live  # noqa: E402


class LiveUpdateClear(unittest.TestCase):
    def tearDown(self):
        dash_live._updates.clear()

    def put(self, view, wall):
        dash_live._updates["relay"] = (time.monotonic(), view, wall)

    def test_nothing_read(self):
        self.assertFalse(dash_live.live_update_clear("relay", time.time()))

    def test_read_before_the_check(self):
        self.put({"upgradable": 0, "busy": False}, 100.0)
        self.assertFalse(dash_live.live_update_clear("relay", 200.0))

    def test_read_after_nothing_waiting(self):
        self.put({"upgradable": 0, "busy": False}, 300.0)
        self.assertTrue(dash_live.live_update_clear("relay", 200.0))

    def test_read_after_still_waiting(self):
        self.put({"upgradable": 2, "busy": False}, 300.0)
        self.assertFalse(dash_live.live_update_clear("relay", 200.0))

    def test_read_after_but_unreachable(self):
        self.put({"text": "can't check", "state": "down", "busy": False}, 300.0)
        self.assertFalse(dash_live.live_update_clear("relay", 200.0))

    def test_old_two_part_entry(self):
        dash_live._updates["relay"] = (time.monotonic(), {"upgradable": 0, "busy": False})
        self.assertFalse(dash_live.live_update_clear("relay", 0.0))


if __name__ == "__main__":
    unittest.main()
