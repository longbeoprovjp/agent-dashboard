"""The UI pass: planned notes on the machine cards instead of the notes table, the History views, the page headers."""
import datetime as dt
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import agent  # noqa: E402
import dash_base  # noqa: E402
import dash_pages  # noqa: E402

NOW = dt.datetime.now().astimezone()


def ago(**kw):
    return (NOW - dt.timedelta(**kw)).isoformat(timespec="seconds")


class NotesTest(unittest.TestCase):
    def setUp(self):
        st = {"state": "ok", "title": "All good", "critical": 1, "warnings": 0, "hidden": [], "server_check": None,
              "problems": [("critical", "hub", "disk full", "99%", 2, ago(hours=3)),
                           ("info", "nas", "on demand", None, 4, ago(days=1)),
                           ("info", "nas", "backup drive disconnected", None, 1, ago(hours=1)),
                           ("info", "ghost", "backup drive disconnected", None, 1, ago(hours=1))]}
        for name, fake in (("overall_status", lambda con, jobs=None: st), ("hidden_problems", lambda: {})):
            p = unittest.mock.patch.object(dash_pages, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def test_planned_notes_go_on_the_cards(self):
        top = "".join(dash_pages.status_top(None, ["server-check"], {"hub", "nas"}))
        self.assertIn("disk full", top)                       # a real problem stays in the table
        self.assertNotIn("on demand", top)                    # nas is on the page: its card says it
        self.assertIn("ghost", top)                           # ghost has no card here: kept in the table
        notes = dash_pages.planned_notes(None, {"hub", "nas"})
        self.assertEqual(list(notes), ["nas"])
        html = dash_pages.plan_block(notes["nas"])
        self.assertNotIn("on demand", html)                   # the badge says "on demand"; no extra line
        self.assertIn("backup drive disconnected</span>", html)   # short, no schedule after it


class HistoryTest(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        con = sqlite3.connect(d / "agent.db")
        con.executescript(agent.SCHEMA)
        rows = [("server-check", ago(hours=5), "done", "all good"),
                ("power", ago(hours=4), "done", "ok"), ("power", ago(hours=3), "done", "ok"),
                ("wake", ago(hours=2), "done", "ok"),
                ("security-check", ago(hours=1), "done", "all good"),
                ("security-check", ago(minutes=30), "done", "1 warning")]
        for job, started, status, summary in rows:
            con.execute("INSERT INTO runs(job, started, finished, status, summary) VALUES (?, ?, ?, ?, ?)",
                        (job, started, started, status, summary))
        con.commit()
        con.close()
        p = unittest.mock.patch.object(dash_pages, "db", lambda: sqlite3.connect(d / "agent.db"))
        p.start()
        self.addCleanup(p.stop)
        c = unittest.mock.patch.object(dash_pages, "chart", lambda con: "")
        c.start()
        self.addCleanup(c.stop)

    def jobs(self, html):
        import re
        return re.findall(r"</a></td><td>([a-z-]+)</td>", html)

    def test_default_hides_actions_behind_one_line(self):
        html = dash_pages.history_page({})
        self.assertEqual(self.jobs(html), ["security-check", "server-check"])   # the quiet security check isn't here
        self.assertIn("+ 3 power and wake actions in this stretch", html)
        self.assertIn('class="ph"', html)

    def test_other_views(self):
        self.assertEqual(self.jobs(dash_pages.history_page({"job": ["actions"]})), ["wake", "power", "power"])
        self.assertEqual(self.jobs(dash_pages.history_page({"job": ["all"]})),
                         ["security-check", "wake", "power", "power", "server-check"])
        self.assertEqual(len(self.jobs(dash_pages.history_page({"job": ["security-check"]}))), 2)
        self.assertEqual(self.jobs(dash_pages.history_page({"job": ["bogus"]})), ["security-check", "server-check"])


class HeadTest(unittest.TestCase):
    def test_page_head_escapes_the_title(self):
        h = dash_base.page_head("A <b>", "lead", "<button>x</button>")
        self.assertIn("<h1>A &lt;b&gt;</h1>", h)
        self.assertIn("<button>x</button>", h)


if __name__ == "__main__":
    unittest.main()
