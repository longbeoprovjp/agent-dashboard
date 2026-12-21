import sys
import unittest
import datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'coordinator'))
import dashboard

class TestUnloadText(unittest.TestCase):
    def test_none(self):
        self.assertEqual(dashboard.unload_text(None), '')

    def test_three_minutes_ahead(self):
        ts = (dt.datetime.now().astimezone() + dt.timedelta(minutes=3)).isoformat()
        self.assertEqual(dashboard.unload_text(ts), 'unloads in 3 min')

    def test_ten_seconds_ahead(self):
        ts = (dt.datetime.now().astimezone() + dt.timedelta(seconds=10)).isoformat()
        self.assertEqual(dashboard.unload_text(ts), 'unloading')

    def test_one_minute_in_past(self):
        ts = (dt.datetime.now().astimezone() - dt.timedelta(minutes=1)).isoformat()
        self.assertEqual(dashboard.unload_text(ts), 'unloading')

    def test_three_hours_ahead(self):
        ts = (dt.datetime.now().astimezone() + dt.timedelta(hours=3)).isoformat()
        result = dashboard.unload_text(ts)
        self.assertTrue(result.startswith('loaded until'))

if __name__ == '__main__':
    unittest.main()
