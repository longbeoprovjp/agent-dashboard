"""The weekly backup report: one status per backup log, and a Room message after the server check."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "coordinator"))
import agent  # noqa: E402
import room  # noqa: E402

OK_LINE = ("2026-12-13T10:26:48-06:00 check ok: Immich: 3 snapshots, newest 0.3 days, data 3/12 read ok, "
           "restored immich.sql.gz (443 MB) ok; Book Archive: restored kavita.db ok, gate.db ok")
FACTS = {
    "backupbox": {"backups": [{"name": "Restore test", "age_hours": 1.5, "max_age_hours": 192, "last_line": OK_LINE}]},
    "optiplex": {"backups": [{"name": "Immich (weekly)", "age_hours": 9.2, "last_line": "done"},
                                 {"name": "Book Archive", "age_hours": 300, "max_age_hours": 192, "last_line": "done"}]},
    "inspiron": {"backups": [{"name": "Photos", "age_hours": 3, "failed": True, "last_line": "FAILED: x"}]},
    "supermicro": {"power": "off"},
}


class BackupReportTest(unittest.TestCase):
    def test_lines(self):
        parts, bad = agent.backup_lines(FACTS)
        self.assertTrue(bad)
        self.assertIn("Restore test on backupbox: ok, 2 h ago", parts)
        self.assertIn("Immich (weekly) on optiplex: ok, 9 h ago", parts)
        self.assertIn("Book Archive on optiplex: OVERDUE, 12 days ago", parts)
        self.assertIn("Photos on inspiron: FAILED, 3 h ago", parts)
        self.assertEqual(agent.backup_lines({"backupbox": FACTS["backupbox"]})[1], False)

    def test_report_posts_to_the_room(self):
        with tempfile.TemporaryDirectory() as d:
            def fake_check(cfg):
                agent.LAST_FACTS.clear()
                agent.LAST_FACTS.update({"backupbox": FACTS["backupbox"]})
                return 7, "all good", None
            with mock.patch.object(agent, "DATA", Path(d)), mock.patch.object(agent, "server_check", fake_check):
                self.assertEqual(agent.backup_report({}), (7, "Backups all ok", None))
            msgs = room.messages(room.connect(Path(d) / "room.db"))
            self.assertEqual(msgs[-1]["author"], "backup-report")
            self.assertTrue(msgs[-1]["text"].startswith("Backups all ok (weekly report, server check: all good). "
                                                        "Restore test on backupbox: ok"))


if __name__ == "__main__":
    unittest.main()
