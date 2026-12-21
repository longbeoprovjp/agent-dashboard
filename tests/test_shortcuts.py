"""The Shortcuts tab: one card per app from config.json "shortcuts", with the machines it runs on and their state."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import dash_pages  # noqa: E402

TILES = {"machines": [{"name": "backupbox", "up": True}, {"name": "supermicro", "up": False, "off": True},
                      {"name": "optiplex", "up": False}]}


class ShortcutsTest(unittest.TestCase):
    def page(self, cfg):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps(cfg))
            with unittest.mock.patch.object(dash_pages, "machines_summary", return_value=TILES) as ms:
                return dash_pages.shortcuts_page(p), ms

    def test_cards_and_machine_states(self):
        html, _ = self.page({"shortcuts": [
            {"name": "Lab chat", "url": "http://100.64.0.1:8180", "machines": ["backupbox", "supermicro"],
             "about": "Open WebUI <b>"},
            {"name": "Forgejo", "url": "http://100.64.0.2:3010", "machines": ["optiplex", "ghost"]}]})
        self.assertIn('href="http://100.64.0.1:8180"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn("Open WebUI &lt;b&gt;", html)
        self.assertIn('class="badge up" title="backupbox: up"', html)
        self.assertIn('title="supermicro: off"', html)
        self.assertIn('class="badge down" title="optiplex: down"', html)
        self.assertIn('title="ghost: not checked"', html)
        self.assertIn('href="/shortcuts" class="on"', html)

    def test_only_web_links(self):
        html, _ = self.page({"shortcuts": [{"name": "bad", "url": "javascript:alert(1)", "machines": ["backupbox"]},
                                           "not a dict"]})
        self.assertNotIn("javascript", html)
        self.assertIn("No shortcuts yet", html)

    def test_empty_config_asks_nothing_live(self):
        html, ms = self.page({})
        self.assertIn("No shortcuts yet", html)
        ms.assert_not_called()


if __name__ == "__main__":
    unittest.main()
