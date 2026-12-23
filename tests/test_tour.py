"""The Settings tour (dash_tour.py): served, on the Settings pages, pointing at parts that are really there, and
driver.js vendored unchanged."""
import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import dash_tour  # noqa: E402
import dash_settings  # noqa: E402

CFG = {"machines": [{"name": "hub", "local": True}, {"name": "box", "ssh": "alice@100.64.0.4", "updates": True}],
       "dashboard": {"listen": "100.64.0.1"}}


class TourTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.tmp.name) / "config.json"
        self.cfg.write_text(json.dumps(CFG))

    def tearDown(self):
        self.tmp.cleanup()

    def test_on_every_settings_page(self):
        for sub in ("shortcuts", "machines", "limits"):
            html = dash_settings.settings_page(self.cfg, sub)
            self.assertIn('src="/static/vendor/driver.js"', html)
            self.assertIn('src="/static/tour.js"', html)
            self.assertIn('href="/settings/machines#tour" data-tour', html)
            self.assertIn(".driver-popover", html)   # the CSS is inline (the CSP allows inline styles only)

    def test_steps_point_at_the_machines_page(self):
        html = dash_settings.settings_page(self.cfg, "machines")
        sels = re.findall(r'at: "([^"]+)"', dash_tour.TOUR_JS)
        self.assertGreaterEqual(len(sels), 5)
        probes = {".smenu": 'class="smenu"', "table.slist": '<table class="slist"', "[data-edit-m]": "data-edit-m=",
                  "[data-add-m]": "data-add-m", "header nav a[href='/']": 'href="/"', "[data-tour]": "data-tour"}
        for s in sels:
            self.assertIn(s, probes, s)
            self.assertIn(probes[s], html, s)

    def test_never_starts_by_itself(self):
        self.assertIn('location.hash !== "#tour"', dash_tour.TOUR_JS)
        self.assertNotIn(".drive();\n})", dash_tour.TOUR_JS)

    def test_driver_vendored_unchanged(self):
        v = ROOT / "coordinator" / "vendor" / "driver.js"
        self.assertIn("1.14.0", (v / "VERSION").read_text())
        self.assertIn("MIT", (v / "LICENSE").read_text())
        for other in ROOT.parent.glob("*/*/static/vendor/driver.js/driver.js"):   # the same file sibling apps use
            self.assertEqual(hashlib.sha256((v / "driver.js").read_bytes()).hexdigest(),
                             hashlib.sha256(other.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
