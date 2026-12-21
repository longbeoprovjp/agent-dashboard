"""POST /api/wake: the token-only door Open WebUI's Wake button uses (no page Origin), listed machines only."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import dashboard  # noqa: E402

TOKEN = "t" * 40


class WakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "wake-token").write_text(TOKEN + "\n")
        self.cfg = d / "config.json"
        self.cfg.write_text(json.dumps({
            "wake_api": {"token_file": str(d / "wake-token"), "machines": ["supermicro", "precision"]},
            "machines": [{"name": "supermicro", "power_via": "backupbox"}, {"name": "precision", "wake_via": "backupbox"},
                         {"name": "backupbox"}, {"name": "relay", "power_via": "backupbox"}]}))
        dashboard._woken.clear()
        p = unittest.mock.patch.object(dashboard, "power_action", return_value={"ok": True, "detail": "on"})
        s = unittest.mock.patch.object(dashboard, "power_state", return_value="off")
        self.power, self.state = p.start(), s.start()
        self.addCleanup(p.stop)
        self.addCleanup(s.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, req, auth=f"Bearer {TOKEN}", now=1000.0):
        return dashboard.wake_request(self.cfg, auth, req, now=now)

    def test_token_required(self):
        for auth in ("", "Bearer nope", f"Bearer {TOKEN}x", TOKEN):
            self.assertEqual(self.call({"machine": "supermicro", "action": "on"}, auth=auth)[0], 401)
        self.power.assert_not_called()

    def test_short_or_missing_token_file_turns_it_off(self):
        Path(self.tmp.name, "wake-token").write_text("short")
        self.assertEqual(self.call({"machine": "supermicro"}, auth="Bearer short")[0], 401)
        cfg = json.loads(self.cfg.read_text())
        del cfg["wake_api"]
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.call({"machine": "supermicro"})[0], 404)

    def test_only_listed_machines_that_can_wake(self):
        for name in ("backupbox", "relay", "nope", ""):
            self.assertEqual(self.call({"machine": name, "action": "on"})[0], 400)
        self.power.assert_not_called()

    def test_on_then_limited(self):
        code, out = self.call({"machine": "supermicro", "action": "on"})
        self.assertEqual((code, out["ok"]), (200, True))
        code, out = self.call({"machine": "supermicro", "action": "on"}, now=1060.0)
        self.assertEqual((code, out["sent"]), (200, False))
        self.assertEqual(self.power.call_count, 1)
        self.call({"machine": "precision", "action": "on"}, now=1060.0)   # other machines have their own timer
        self.call({"machine": "supermicro", "action": "on"}, now=1121.0)
        self.assertEqual(self.power.call_count, 3)

    def test_failed_start_can_retry(self):
        self.power.return_value = {"error": "BMC not answering"}
        self.assertIn("error", self.call({"machine": "supermicro", "action": "on"})[1])
        self.call({"machine": "supermicro", "action": "on"}, now=1001.0)
        self.assertEqual(self.power.call_count, 2)

    def test_status(self):
        self.assertEqual(self.call({"machine": "supermicro"})[1]["power"], "off")
        self.assertIsNone(self.call({"machine": "precision", "action": "status"})[1]["power"])   # no IPMI to ask
        self.assertEqual(self.call({"machine": "supermicro", "action": "reboot"})[0], 400)
        self.power.assert_not_called()


if __name__ == "__main__":
    unittest.main()
