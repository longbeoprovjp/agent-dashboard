"""The Board: which column each thing lands in, the counts, escaping; worker tasks logged when asked and replaced by
their result; the layout choices read from cookies."""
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
import dash_base  # noqa: E402
import dash_board  # noqa: E402
import dash_pages  # noqa: E402
import room  # noqa: E402

NOW = dt.datetime.now().astimezone()


def ago(**kw):
    return (NOW - dt.timedelta(**kw)).isoformat(timespec="seconds")


class BoardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = agent.open_db(Path(self.tmp.name) / "agent.db") if hasattr(agent, "open_db") else None
        if self.db is None:
            self.db = sqlite3.connect(":memory:")
            self.db.executescript(agent.SCHEMA)
        p = unittest.mock.patch.object(dash_pages, "hidden_problems", lambda: {})
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def log(self, **kw):
        t = {"id": 1, "worker": "codex", "title": "a task", "started": ago(minutes=5), "files": ["a.py"], **kw}
        return agent.log_task(self.db, t)

    def cards(self, machines=None, updates=None, lab=()):
        return dash_board.board_cards(self.db, machines, updates, list(lab), NOW)

    def test_task_moves_across(self):
        rid = self.log(result="running")
        self.assertEqual([c["col"] for c in self.cards()], ["running"])
        self.assertIsNone(self.db.execute("SELECT finished FROM runs WHERE id = ?", (rid,)).fetchone()[0])
        ds = {"files": 1, "added": 3, "removed": 1}
        done = dict(run_id=rid, result="check passed", diff_stat=ds, finished=ago(minutes=3))
        self.assertEqual(self.log(**done), rid)   # the same run, not a second one
        self.assertEqual([c["col"] for c in self.cards()], ["review"])
        self.log(**done, verdict="accepted", verdict_at=ago(minutes=1))
        (c,) = self.cards()
        self.assertEqual((c["col"], c["chips"][0]), ("done", ("accepted", "ok")))

    def test_lost_and_old_tasks(self):
        self.log(result="running", started=ago(hours=3))
        self.log(result="check passed", verdict="accepted", started=ago(hours=60), verdict_at=ago(hours=59))
        (c,) = self.cards()   # the old one has left the board
        self.assertEqual((c["col"], c["chips"]), ("done", [("stopped", "warning")]))
        self.assertEqual(dash_pages.overall_status(self.db)["critical"], 0)   # no "stuck" alarm for it

    def test_no_diff_is_not_for_review(self):
        self.log(result="bad reply")
        self.assertEqual(self.cards()[0]["col"], "done")

    def test_running_is_not_counted_yet(self):
        self.log(result="running")
        self.assertEqual(dash_pages.worker_stats(dash_pages.worker_tasks(self.db)), {})
        self.assertEqual([e[2] for e in room.worker_events(self.db, ago(days=1))], ["task"])

    def test_updates_and_jobs(self):
        ups = {"machines": [{"name": "a", "text": "up to date", "state": "ok"},
                            {"name": "b", "text": "3 updates waiting", "state": "info"},
                            {"name": "c", "text": "up to date · restart needed", "state": "warning"},
                            {"name": "d", "text": "updating now…", "state": "running"}]}
        tiles = {"machines": [{"name": "gpu", "lab_jobs": [
            {"id": "x", "name": "scoring", "state": "running", "done": 50, "total": 200, "started": ago(minutes=9)},
            {"id": "y", "name": "old", "state": "done"}]}, {"name": "off", "up": False}]}
        lab = [{"at": ago(hours=1), "author": "gpu", "kind": "lab", "text": "nightly-train: epochs finished (2 of 2): ok"},
               {"at": ago(hours=1), "author": "you", "kind": "message", "text": "it finished"}]
        cards = self.cards(tiles, ups, lab)
        self.assertEqual([(c["col"], c["who"]) for c in cards],
                         [("waiting", "b"), ("waiting", "c"), ("running", "d"), ("running", "gpu"), ("done", "gpu")])
        self.assertEqual(cards[3]["pct"], 25)
        self.assertEqual(cards[4]["title"], "nightly-train: epochs")
        text = dash_board.pulse(cards, NOW)
        self.assertIn("<b>2</b> running", text)
        self.assertIn("<b>2</b> waiting on you", text)

    def test_escapes(self):
        self.log(result="running", title="<script>x</script>", worker="<b>")
        self.assertNotIn("<script>", dash_board.card_html(self.cards()[0], NOW))


class ChoiceTest(unittest.TestCase):
    def tearDown(self):
        dash_base.read_choices("")

    def test_cookies(self):
        self.assertIn("data-nav='left'", dash_base.page("t", ""))
        dash_base.read_choices("other=1; dash_nav=right; dash_machines=list")
        self.assertIn("data-nav='right'", dash_base.page("t", ""))
        self.assertEqual(dash_base.choice("dash_machines"), "list")
        dash_base.read_choices("dash_nav='><script>; broken")   # only known values get into the page
        self.assertIn("data-nav='left'", dash_base.page("t", ""))


if __name__ == "__main__":
    unittest.main()
