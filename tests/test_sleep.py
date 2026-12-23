"""The Sleep button (Ki: its USB network adapter wakes it from sleep, not from a shutdown): update_ctl.py's sleep word
and the dashboard button for machines with "sleep": true."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "updates"))
sys.path.insert(0, str(ROOT / "coordinator"))
import update_ctl  # noqa: E402
import agent  # noqa: E402
import dashboard  # noqa: E402


class SleepWordTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        def fake_run(cmd, timeout=60):
            self.calls.append(cmd)
            return 0, "", ""
        self.p = [mock.patch.object(update_ctl, "run", fake_run),
                  mock.patch.object(update_ctl, "unit_prop", lambda u, p: "inactive"),
                  mock.patch.object(update_ctl, "ARCH", False)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_sleeps_through_the_sudo_rule(self):
        with mock.patch.object(update_ctl, "running_work", lambda: []):
            self.assertEqual(update_ctl.act("sleep"), {"done": "sleep", "restart_at": None})
        self.assertEqual(self.calls, [["sudo", "-n", "/usr/bin/systemctl", "--no-block", "suspend"]])

    def test_refuses_while_work_runs_unless_forced(self):
        with mock.patch.object(update_ctl, "running_work", lambda: ["train.py (pid 9, 2 min of CPU)"]):
            out = update_ctl.act("sleep")
            self.assertIn("still working", out["error"])
            self.assertEqual(self.calls, [])
            self.assertEqual(update_ctl.act("sleep-force")["done"], "sleep")

    def test_not_on_arch(self):
        with mock.patch.object(update_ctl, "ARCH", True):
            self.assertIn("isn't set up", update_ctl.act("sleep")["error"])

    def test_refuses_while_updating(self):
        with mock.patch.object(update_ctl, "unit_prop", lambda u, p: "active"):
            self.assertIn("update is running", update_ctl.act("sleep")["error"])


class SleepButtonTest(unittest.TestCase):
    def test_button_only_with_sleep(self):
        self.assertIn('data-act="sleep"', dashboard.update_block({"name": "Ki", "updates": True, "sleep": True}))
        self.assertNotIn('data-act="sleep"', dashboard.update_block({"name": "optiplex", "updates": True}))

    def test_words_known(self):
        self.assertIn("sleep", agent.UPDATE_WORDS)
        self.assertIn("sleep-force", agent.UPDATE_WORDS)


if __name__ == "__main__":
    unittest.main()
