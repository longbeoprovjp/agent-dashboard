"""The Backups tab: sizes and durations read from backup log lines, the chart, the activity list, the side list."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "coordinator"))
import dash_backups as B  # noqa: E402

RUNS = [{"date": "2026-12-13", "time": "02:16", "failed": False, "text": "backup ok (1 min), 1.8 GB new, uploaded", "size": 1.8e9},
        {"date": "2026-12-20", "time": "02:16", "failed": True, "text": "FAILED: restic exit 1", "size": None}]


class BackupsPageTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(B.size_bytes("backup ok (0 min), 805.5 KB new, uploaded"), 805.5e3)
        self.assertIsNone(B.size_bytes("copy ok, 634 MB, jobs.db"))
        self.assertEqual(B.took("backup ok (0 min), 1 KB new"), "under a minute")
        self.assertEqual(B.took("backup ok (3 s), 27.7 KB new"), "3 s")
        self.assertEqual(B.human(1.8e9), "1.8 GB")

    def test_activity_newest_first_and_failed_marked(self):
        html = B.activity(RUNS)
        self.assertLess(html.index("Sunday Dec 20"), html.index("Sunday Dec 13"))
        self.assertIn('class="bk-op failed"', html)
        self.assertIn("1.8 GB new · 1 min", html)

    def test_bars_and_dots(self):
        self.assertIn('bk-bbar failed', B.bars(RUNS))
        self.assertIn("1.8 GB", B.bars(RUNS))
        self.assertIn("doesn", B.bars([{"date": "2026-12-20", "failed": False, "size": None}]))
        b = {"machine": "m", "name": "Photos", "state": "ok", "text": "ok", "ago": "3 days ago", "runs": RUNS}
        self.assertEqual(B.dots(b).count('class="bk-bd none"'), 4)
        side = B.side_list([b], "m|Photos")
        self.assertIn("bk-bl-item on", side)
        self.assertIn("/backups?b=m%7CPhotos", side)


if __name__ == "__main__":
    unittest.main()
