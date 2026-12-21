"""update_ctl.py on Arch (the Precision): status from pacman, buttons through request files for a root path unit."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "updates"))
import update_ctl  # noqa: E402


class ArchUpdatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.req = Path(self.tmp.name) / "requests"
        self.req.mkdir()
        self.state = Path(self.tmp.name) / "state"
        self.state.mkdir()
        p = [mock.patch.object(update_ctl, "REQUESTS", self.req), mock.patch.object(update_ctl, "STATE", self.state),
             mock.patch.object(update_ctl, "ARCH", True), mock.patch.object(update_ctl, "unit_prop", return_value="inactive"),
             mock.patch.object(update_ctl.time, "sleep", lambda s, _real=time.sleep: _real(0.01))]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_status(self):
        (self.state / "last.json").write_text(json.dumps({"finished": "2026-12-10T20:00:00-0600", "ok": True}))
        with mock.patch.object(update_ctl, "run", return_value=(0, "linux 1 -> 2\nmesa 1 -> 2\n", "")):
            s = update_ctl.status_arch()
        self.assertEqual((s["upgradable"], s["security"], s["examples"]), (2, 0, ["linux", "mesa"]))
        self.assertTrue(s["auto"]["manual"])
        self.assertTrue(s["last"]["ok"])

    def test_request_picked_up(self):
        def helper():   # the root path unit: deletes the file once it has acted
            for _ in range(200):
                if (self.req / "update").exists():
                    (self.req / "update").unlink()
                    return
                time.sleep(0.005)
        threading.Thread(target=helper).start()
        self.assertEqual(update_ctl.act("update"), {"done": "update", "restart_at": None})

    def test_request_not_picked_up(self):
        self.assertIn("didn't pick", update_ctl.act("update")["error"])

    def test_cancel_without_restart(self):
        with mock.patch.object(update_ctl, "restart_at", return_value=None):
            self.assertIn("no restart", update_ctl.act("restart-cancel")["error"])


if __name__ == "__main__":
    unittest.main()
