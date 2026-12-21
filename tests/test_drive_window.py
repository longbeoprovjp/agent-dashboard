"""A backup drive that is attached only on weekends: no phone alert when backupbox ejects it on schedule or when it is
plugged in late on Saturday; critical only while it must be there; a warning only when it stays past the eject retry."""
import datetime
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import agent  # noqa: E402

BACKUPBOX = {"name": "backupbox", "backup_drives": ["USB 5TB"], "backup_drive_hours": "Sun 01:30 - Sun 15:00",
         "backup_drive_attach_ok": "Sat 12:00 - Sun 18:30"}


def at(day, hm, cfg=BACKUPBOX, connected=False):
    """Findings for backupbox at 2026-12-<day> <hm> (the 26th is a Saturday)."""
    h, m = map(int, hm.split(":"))
    when = datetime.datetime(2026, 12, day, h, m)

    class Fixed(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return when

    facts = {"smart": [{"name": "USB 5TB", "state": "ok" if connected else "not connected", "passed": True}],
             "backups": [], "backup_dirs": [{"name": "Immich (restic)", "ok": connected, "path": "/mnt/x"}]}
    with unittest.mock.patch.object(agent.dt, "datetime", Fixed):
        found = agent.rules({"backupbox": facts}, [], {"machines": [cfg]})
    return [(f["severity"], f["what"]) for f in found if f["machine"] == "backupbox"]


class DriveWindowTest(unittest.TestCase):
    def test_late_plug_in_saturday_is_no_alert(self):
        self.assertEqual(at(26, "20:00"), [("info", "drive USB 5TB is off, as planned")])

    def test_plugged_in_early_is_fine(self):
        self.assertEqual(at(26, "22:00", connected=True), [])

    def test_missing_while_backups_run_is_critical(self):
        found = at(27, "02:00")
        self.assertIn(("critical", "drive USB 5TB not connected"), found)
        self.assertTrue(any(sev == "critical" and "missing or empty" in what for sev, what in found))

    def test_ejected_on_schedule_is_no_alert(self):
        self.assertEqual(at(27, "15:30"), [("info", "drive USB 5TB is off, as planned")])
        self.assertEqual(at(28, "07:01"), [("info", "drive USB 5TB is off, as planned")])

    def test_eject_retry_window_then_warning(self):
        self.assertEqual(at(27, "16:00", connected=True), [])
        self.assertEqual(at(27, "19:00", connected=True), [("warning", "drive USB 5TB is still attached")])

    def test_old_config_without_attach_ok(self):
        old = {k: v for k, v in BACKUPBOX.items() if k != "backup_drive_attach_ok"}
        self.assertEqual(at(27, "16:00", cfg=old, connected=True), [("warning", "drive USB 5TB is still attached")])
        self.assertEqual(at(27, "14:00", cfg=old, connected=True), [])


if __name__ == "__main__":
    unittest.main()
