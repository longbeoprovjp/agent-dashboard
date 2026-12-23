"""Beszel numbers on the machine cards: rates, the charts, and that a missing or broken hub changes nothing."""
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "coordinator"))
import beszel  # noqa: E402
import dash_pages  # noqa: E402


class BeszelTest(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(beszel.human_rate(950), "950 B/s")
        self.assertEqual(beszel.human_rate(1500), "1.5 KB/s")
        self.assertEqual(beszel.human_rate(25_000_000), "25 MB/s")
        self.assertIsNone(beszel.human_rate(None))

    def test_not_configured_or_broken_gives_nothing(self):
        self.assertEqual(beszel.machines({"machines": []}), {})
        cfg = {"beszel": {"login_file": "/nonexistent/beszel.json"}, "machines": [{"name": "a"}]}
        self.assertEqual(beszel.machines(cfg), {})

    def test_block(self):
        self.assertEqual(dash_pages.beszel_block({}), "")
        hist = [{"t": "2026-12-23 00:00:00.000Z", "cpu": c, "mem": 30, "net": 1500} for c in (1, 5, 50, 3)]
        html = dash_pages.beszel_block({"hist": hist, "url": "https://hub/system/a"})
        self.assertIn("Graphs ↗", html)
        self.assertIn("peak 50%", html)
        self.assertIn('href="https://hub/system/a"', html)
        self.assertEqual(html.count("<svg"), 3)

    def test_chart_needs_two_points(self):
        self.assertEqual(dash_pages.area_chart([5], "CPU"), "")
        self.assertEqual(dash_pages.area_chart([None, 5], "CPU"), "")


if __name__ == "__main__":
    unittest.main()
