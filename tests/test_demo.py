"""demo.py: the made-up lab runs the real daily check without touching the network."""
import subprocess
import sys
import unittest
from pathlib import Path

COORD = Path(__file__).resolve().parent.parent / "coordinator"


class DemoTest(unittest.TestCase):
    def test_history_runs(self):
        code = ("import sqlite3, shutil, demo; demo.history(); db = sqlite3.connect(demo.TMP / 'data' / 'agent.db');"
                "print(db.execute(\"select count(*) from runs where job='server-check' and status='done'\").fetchone()[0],"
                " db.execute('select count(*) from findings').fetchone()[0] > 0); shutil.rmtree(demo.TMP)")
        out = subprocess.run([sys.executable, "-c", code], cwd=COORD, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.split(), ["5", "True"], out.stderr)


if __name__ == "__main__":
    unittest.main()
