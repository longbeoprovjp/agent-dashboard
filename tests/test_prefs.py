"""The Settings tab's dashboard-wide choices: name and tabs, Board columns, quiet hours, warning alerts, reports."""
import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import agent  # noqa: E402
import settings  # noqa: E402

TG = {"telegram": {"bot_token": "x", "chat_id": 1}}


class SaveTest(unittest.TestCase):
    def test_look(self):
        cfg = {"dashboard": {"listen": "100.64.0.1", "port": 8790}}
        settings.set_look(cfg, {"name": " Home lab ", "hide_tabs": ["models", "board"]})
        self.assertEqual(cfg["dashboard"], {"listen": "100.64.0.1", "port": 8790, "name": "Home lab",
                                            "hide_tabs": ["board", "models"]})
        settings.set_look(cfg, {"name": "Agent dashboard", "hide_tabs": []})
        self.assertEqual(cfg["dashboard"], {"listen": "100.64.0.1", "port": 8790})
        for bad in ({"hide_tabs": ["settings"]}, {"hide_tabs": ["summary"]}, {"name": "x" * 41}, {"name": "a\nb"}):
            with self.assertRaises(settings.SettingsError):
                settings.set_look(cfg, bad)

    def test_alerts_keep_the_token(self):
        cfg = {"alerts": dict(TG, dashboard_url="http://hub")}
        settings.set_alerts(cfg, {"warnings": True, "quiet_from": "23:00", "quiet_to": "07:00"})
        self.assertEqual(cfg["alerts"], {**TG, "dashboard_url": "http://hub", "warnings": True,
                                         "quiet": {"from": "23:00", "to": "07:00"}})
        settings.set_alerts(cfg, {"warnings": False, "quiet_from": "", "quiet_to": ""})
        self.assertEqual(cfg["alerts"], {**TG, "dashboard_url": "http://hub"})
        for bad in ({"quiet_from": "23:00"}, {"quiet_from": "7am", "quiet_to": "08:00"},
                    {"quiet_from": "07:00", "quiet_to": "07:00"}, {"warnings": "yes"}):
            with self.assertRaises(settings.SettingsError):
                settings.set_alerts(cfg, bad)

    def test_board(self):
        import dash_board
        self.assertEqual(settings.BOARD_COLUMNS, [k for k, _ in dash_board.COLUMNS])
        self.assertEqual(settings.BOARD_DONE_HOURS, dash_board.DONE_HOURS)
        cfg = {}
        settings.set_board(cfg, {"columns": ["done", "waiting"], "done_hours": "24"})
        self.assertEqual(cfg["board"], {"columns": ["waiting", "done"], "done_hours": 24})
        settings.set_board(cfg, {"columns": settings.BOARD_COLUMNS, "done_hours": 48})
        self.assertNotIn("board", cfg)
        for bad in ({"columns": []}, {"columns": ["nope"]}, {"columns": ["done"], "done_hours": 0}):
            with self.assertRaises(settings.SettingsError):
                settings.set_board(cfg, bad)

    def test_board_prefs_read_back(self):
        import dash_board
        d = Path(tempfile.mkdtemp())
        (d / "c.json").write_text(json.dumps({"board": {"columns": ["running", "bogus"], "done_hours": 9999}}))
        self.assertEqual(dash_board.board_prefs(d / "c.json"), (["running"], dash_board.DONE_HOURS))

    def test_reports(self):
        cfg = {}
        settings.set_reports(cfg, {"leftover-report": False, "backup-report": True})
        self.assertEqual(cfg["reports"], {"leftover-report": False})
        self.assertFalse(agent.report_on(cfg, "leftover-report"))
        self.assertTrue(agent.report_on(cfg, "backup-report"))
        settings.set_reports(cfg, {})
        self.assertNotIn("reports", cfg)
        with self.assertRaises(settings.SettingsError):
            settings.set_reports(cfg, {"other": False})


class QuietTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        p = unittest.mock.patch.object(agent, "DATA", self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.sent = []
        n = unittest.mock.patch.object(agent, "notify", lambda a, ch, t, b, u, i, c: self.sent.append((t, b, u)))
        n.start()
        self.addCleanup(n.stop)

    def at(self, hm):
        h, m = map(int, hm.split(":"))
        return dt.datetime(2026, 12, 21, h, m)

    def test_window(self):
        night = {"quiet": {"from": "23:00", "to": "07:00"}}
        day = {"quiet": {"from": "12:00", "to": "13:30"}}
        for hm, want in (("23:00", True), ("02:00", True), ("06:59", True), ("07:00", False), ("22:59", False)):
            self.assertEqual(agent.in_quiet_hours(night, self.at(hm)), want, hm)
        for hm, want in (("12:00", True), ("13:29", True), ("13:30", False), ("11:00", False)):
            self.assertEqual(agent.in_quiet_hours(day, self.at(hm)), want, hm)
        self.assertFalse(agent.in_quiet_hours({}, self.at("02:00")))

    def test_held_then_sent_together(self):
        alerts = {**TG, "quiet": {"from": "23:00", "to": "07:00"}}
        agent.deliver(alerts, [("Home: 1 new problem", "• nas: disk full", True, "🚨")], now=self.at("02:00"))
        agent.deliver(alerts, [("Home: fixed", "• nas: disk full", False, "✅")], now=self.at("03:00"))
        self.assertEqual(self.sent, [])
        agent.deliver(alerts, [], now=self.at("07:15"))           # the first run after: nothing new, held go out
        self.assertEqual(len(self.sent), 1)
        title, body, urgent = self.sent[0]
        self.assertEqual(title, "Home: 2 held during quiet hours")
        self.assertIn("2:00 AM", body)
        self.assertIn("disk full", body)
        self.assertTrue(urgent)
        self.assertFalse((self.dir / "held-alerts.json").exists())
        agent.deliver(alerts, [("Home: x", "y", False, "")], now=self.at("08:00"))
        self.assertEqual(self.sent[-1][0], "Home: x")

    def test_crash_alert_is_held_too(self):
        cfg = {"alerts": {**TG, "quiet": {"from": "00:00", "to": "23:59"}}}
        with unittest.mock.patch.object(agent, "in_quiet_hours", return_value=True):
            agent.alert_crash(cfg, "server-check", "boom")
        self.assertEqual(self.sent, [])
        self.assertIn("crashed", (self.dir / "held-alerts.json").read_text())


class WarningAlertTest(unittest.TestCase):
    def rec(self):
        src = (ROOT / "coordinator" / "agent.py").read_text()
        import re
        con = sqlite3.connect(":memory:")
        con.executescript(re.search(r'(CREATE TABLE IF NOT EXISTS runs.*?)"""', src, re.S).group(1))
        con.execute("INSERT INTO runs(id, job, started, status) VALUES (1, 'server-check', 'x', 'done')")
        con.execute("INSERT INTO runs(id, job, started, status) VALUES (2, 'server-check', 'x', 'running')")
        r = unittest.mock.Mock(db=con, run_id=2)
        return r

    def run_with(self, alerts):
        sent = []
        d = Path(tempfile.mkdtemp())
        with unittest.mock.patch.object(agent, "DATA", d), \
                unittest.mock.patch.object(agent, "notify", lambda a, ch, t, b, u, i, c: sent.append((t, u, i))):
            agent.alert_changes({"alerts": alerts}, self.rec(), "server-check",
                                [{"severity": "warning", "machine": "nas", "what": "disk 88% full", "detail": ""}])
        return sent

    def test_warnings_only_when_asked(self):
        self.assertEqual(self.run_with(dict(TG)), [])
        self.assertEqual(self.run_with({**TG, "warnings": True}), [("Home: 1 new warning", False, "⚠️")])


class PageTest(unittest.TestCase):
    def test_name_and_hidden_tabs(self):
        import dash_base
        d = Path(tempfile.mkdtemp())
        (d / "c.json").write_text(json.dumps({"dashboard": {"name": "Home <lab>", "hide_tabs": ["models", "settings"]}}))
        dash_base.read_look(d / "c.json")
        html = dash_base.page("t", "", "summary")
        self.assertIn("Home &lt;lab&gt;", html)
        self.assertNotIn('href="/models"', html)
        self.assertIn('href="/settings"', html)               # never hidden
        self.assertIn('href="/models"', dash_base.page("t", "", "models"))   # opened by address: still shown
        dash_base.read_look(d / "missing.json")
        self.assertIn("Agent dashboard", dash_base.page("t", "", "summary"))


if __name__ == "__main__":
    unittest.main()
